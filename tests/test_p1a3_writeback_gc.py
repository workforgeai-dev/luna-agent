"""P1-A.3: write-back confinado e garbage collection de workspaces."""
import fcntl
import json
import os
import shutil
import stat
import tempfile
import threading
import time
from pathlib import Path

import pytest

from agent.mcp import safefs
from agent.mcp.workspace import (LOCK, MARKER, PREFIX, WorkspaceSandbox,
                                 gc_workspaces)


def _source(tmp):
    ws = tmp / "ws"; ws.mkdir()
    (ws / "a").write_text("base")
    sub = ws / "sub"; sub.mkdir(); (sub / "f").write_text("sub")
    return ws


def _sandbox(tmp):
    return WorkspaceSandbox.create(_source(tmp), "rw")


def test_writeback_symlink_parent_nao_escapa(tmp_path):
    ws = _source(tmp_path)
    sandbox = WorkspaceSandbox.create(ws, "rw")
    outside = tmp_path / "outside"; outside.mkdir(); canary = outside / "f"; canary.write_text("INTACTO")
    # substituir o directório parent no source por symlink externo
    shutil.rmtree(ws / "sub")
    (ws / "sub").symlink_to(outside / "f")
    (sandbox.root / "sub" / "f").write_text("MODIFICADO")
    conflicts = sandbox.sync()
    assert conflicts
    assert canary.read_text() == "INTACTO"
    sandbox.close(sync=False)


def test_writeback_hardlink_introduzido_nao_escreve_externo(tmp_path):
    ws = _source(tmp_path)
    sandbox = WorkspaceSandbox.create(ws, "rw")
    outside = tmp_path / "outside"
    os.link(ws / "a", outside)          # inode externo partilhado: "base"
    (sandbox.root / "a").write_text("SERVIDOR")
    conflicts = sandbox.sync()
    assert conflicts
    assert outside.read_text() == "base"
    sandbox.close(sync=False)


def test_writeback_sem_openat2_usa_dirfd(tmp_path, monkeypatch):
    ws = _source(tmp_path)
    sandbox = WorkspaceSandbox.create(ws, "rw")
    monkeypatch.setattr(safefs, "_OPENAT2", False)
    (sandbox.root / "a").write_text("novo")
    assert sandbox.sync() == []
    assert (ws / "a").read_text() == "novo"
    sandbox.close(sync=False)


def test_writeback_symlink_file_nao_escreve_externo(tmp_path):
    ws = _source(tmp_path)
    sandbox = WorkspaceSandbox.create(ws, "rw")
    outside = tmp_path / "out"; outside.write_text("INTACTO")
    (ws / "a").unlink(); (ws / "a").symlink_to(outside)
    (sandbox.root / "a").write_text("SERVIDOR")
    assert sandbox.sync()
    assert outside.read_text() == "INTACTO"
    sandbox.close(sync=False)


def test_writeback_falha_atomica_nao_altera_original(tmp_path, monkeypatch):
    ws = _source(tmp_path)
    sandbox = WorkspaceSandbox.create(ws, "rw")
    (sandbox.root / "a").write_text("novo")
    def boom(*a, **k):
        raise OSError("falha simulada")
    monkeypatch.setattr(safefs, "_renameat2", boom)
    assert sandbox.sync()
    assert (ws / "a").read_text() == "base"
    # o temporário não pode ficar no source
    assert not list(ws.glob(".luna-sync-*"))
    sandbox.close(sync=False)


def _orphan(base: Path, name="luna-mcp-ws-x", *, lock=True, marker=True):
    root = base / name; root.mkdir(mode=0o700)
    if marker:
        (root / MARKER).write_text(json.dumps({
            "tool": PREFIX, "version": 1, "pid": 999999,
            "started": 1, "nonce": "a" * 32, "mode": "rw"}))
    if lock:
        fd = os.open(root / LOCK, os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o600)
        os.close(fd)
    return root


def test_gc_active_workspace_nao_e_removido(tmp_path):
    sandbox = _sandbox(tmp_path)
    try:
        removed = gc_workspaces(tempdir=sandbox.root.parent)
        assert sandbox.root.name not in removed
        assert sandbox.root.exists()
    finally:
        sandbox.close(sync=False)


def test_gc_orphan_com_lock_livre_e_removido(tmp_path):
    root = _orphan(tmp_path)
    assert gc_workspaces(tempdir=tmp_path) == [root.name]
    assert not root.exists()


def test_gc_marker_corrupto_ou_ausente_nao_remove(tmp_path):
    bad = _orphan(tmp_path, "luna-mcp-ws-bad")
    (bad / MARKER).write_text("{corrupto")
    no = _orphan(tmp_path, "luna-mcp-ws-no", marker=False)
    assert gc_workspaces(tempdir=tmp_path) == []
    assert bad.exists() and no.exists()
    shutil.rmtree(bad); shutil.rmtree(no)


def test_gc_symlink_com_prefixo_nao_e_seguido(tmp_path):
    target = tmp_path / "target"; target.mkdir(); (target / "x").write_text("x")
    (tmp_path / "luna-mcp-ws-link").symlink_to(target)
    assert gc_workspaces(tempdir=tmp_path) == []
    assert target.exists()
    (tmp_path / "luna-mcp-ws-link").unlink()


def test_gc_dir_com_prefixo_mas_sem_marker_nao_e_removido(tmp_path):
    d = tmp_path / "luna-mcp-ws-fake"; d.mkdir()
    assert gc_workspaces(tempdir=tmp_path) == []
    assert d.exists()


def test_gc_0500_e_removido(tmp_path):
    root = _orphan(tmp_path)
    os.chmod(root, 0o500)
    assert gc_workspaces(tempdir=tmp_path) == [root.name]
    assert not root.exists()


def test_gc_concorrente_nao_remove_duas_vezes(tmp_path):
    roots = [_orphan(tmp_path, f"luna-mcp-ws-{i}") for i in range(8)]
    out = []
    def run():
        try: out.append(gc_workspaces(tempdir=tmp_path))
        except Exception as e: out.append(e)
    ts = [threading.Thread(target=run) for _ in range(4)]
    for t in ts: t.start()
    for t in ts: t.join()
    assert all(not r.exists() for r in roots)
    assert all(isinstance(x, list) for x in out)


def test_cleanup_nao_faz_chmod_atraves_de_symlink(tmp_path):
    ws = _source(tmp_path)
    sandbox = WorkspaceSandbox.create(ws, "rw")
    outside = tmp_path / "outside"; outside.write_text("x"); outside.chmod(0o644)
    (sandbox.root / "evil").symlink_to(outside)
    sandbox.close(sync=False)
    assert stat.S_IMODE(outside.stat().st_mode) == 0o644
    assert not sandbox.root.exists()


def test_sync_muitos_ficheiros_nao_vaza_fds(tmp_path):
    ws = _source(tmp_path)
    for i in range(120):
        d = ws / f"d{i}" / "b"; d.mkdir(parents=True)
        (d / "f").write_text("x")
    sandbox = WorkspaceSandbox.create(ws, "rw")
    for i in range(120):
        (sandbox.root / f"d{i}" / "b" / "f").write_text("y")
    before = len(os.listdir("/proc/self/fd"))
    conflicts = sandbox.sync()
    after = len(os.listdir("/proc/self/fd"))
    assert not conflicts
    assert after - before < 10, (before, after, conflicts)
    sandbox.close(sync=False)


def test_race_externa_antes_do_exchange_nao_e_perdida(tmp_path, monkeypatch):
    ws = _source(tmp_path)
    sandbox = WorkspaceSandbox.create(ws, "rw")
    (sandbox.root / "a").write_text("SERVIDOR")
    real = safefs._renameat2
    state = {"done": False}
    def hook(src_fd, src, dst_fd, dst, flags):
        if flags == safefs._RENAME_EXCHANGE and not state["done"]:
            state["done"] = True
            (ws / "a").write_text("EXTERNO-ANTES")
        return real(src_fd, src, dst_fd, dst, flags)
    monkeypatch.setattr(safefs, "_renameat2", hook)
    conflicts = sandbox.sync()
    assert conflicts
    assert (ws / "a").read_text() == "EXTERNO-ANTES"
    sandbox.close(sync=False)


def test_race_externa_depois_do_exchange_nao_e_perdida(tmp_path, monkeypatch):
    ws = _source(tmp_path)
    sandbox = WorkspaceSandbox.create(ws, "rw")
    (sandbox.root / "a").write_text("SERVIDOR")
    real = safefs._renameat2
    state = {"done": False}
    def hook(src_fd, src, dst_fd, dst, flags):
        r = real(src_fd, src, dst_fd, dst, flags)
        if flags == safefs._RENAME_EXCHANGE and not state["done"]:
            state["done"] = True
            (ws / "a").write_text("EXTERNO-DEPOIS")
        return r
    monkeypatch.setattr(safefs, "_renameat2", hook)
    conflicts = sandbox.sync()
    assert conflicts
    assert (ws / "a").read_text() == "EXTERNO-DEPOIS"
    sandbox.close(sync=False)


def test_sem_renameat2_falha_fechado(tmp_path, monkeypatch):
    ws = _source(tmp_path)
    sandbox = WorkspaceSandbox.create(ws, "rw")
    (sandbox.root / "a").write_text("SERVIDOR")
    monkeypatch.setattr(safefs, "renameat2_supported", lambda: False)
    conflicts = sandbox.sync()
    assert conflicts
    assert (ws / "a").read_text() == "base"
    sandbox.close(sync=False)


def test_delete_race_por_fd_do_inode_antigo_preserva_externo(tmp_path, monkeypatch):
    ws = _source(tmp_path)
    sandbox = WorkspaceSandbox.create(ws, "rw")
    old = os.open(ws / "a", os.O_RDWR)
    (sandbox.root / "a").unlink()
    real = safefs._renameat2
    state = {"done": False}
    def hook(src_fd, src, dst_fd, dst, flags):
        r = real(src_fd, src, dst_fd, dst, flags)
        if flags == safefs._RENAME_NOREPLACE and not state["done"]:
            state["done"] = True
            os.write(old, b"FD-EXTERNO")
        return r
    monkeypatch.setattr(safefs, "_renameat2", hook)
    try:
        conflicts = sandbox.sync()
    finally:
        os.close(old)
    assert conflicts
    sandbox.close(sync=False)


def test_nome_nao_utf8_no_sync(tmp_path):
    ws = _source(tmp_path)
    raw = os.fsencode(ws / "caf") + b"\xe9.txt"
    fd = os.open(raw, os.O_WRONLY | os.O_CREAT, 0o600)
    os.write(fd, b"original"); os.close(fd)
    sandbox = WorkspaceSandbox.create(ws, "rw")
    # localizar a cópia pelo nome com surrogate
    import glob
    cand = [p for p in sandbox.root.iterdir() if "caf" in p.name]
    assert cand
    os.unlink(cand[0]); open(cand[0], "wb").write(b"novo")
    assert sandbox.sync() == []
    fd = os.open(raw, os.O_RDONLY); assert os.read(fd, 100) == b"novo"; os.close(fd)
    sandbox.close(sync=False)


def test_conflito_preserva_artefacto_em_vez_de_apagar(tmp_path, monkeypatch):
    ws = _source(tmp_path)
    sandbox = WorkspaceSandbox.create(ws, "rw")
    (sandbox.root / "a").write_text("SERVIDOR")
    real = safefs._renameat2
    state = {"done": False}
    def hook(src_fd, src, dst_fd, dst, flags):
        r = real(src_fd, src, dst_fd, dst, flags)
        if flags == safefs._RENAME_EXCHANGE and not state["done"]:
            state["done"] = True
            (ws / "a").write_text("EXTERNO")
        return r
    monkeypatch.setattr(safefs, "_renameat2", hook)
    assert sandbox.sync()
    leftovers = list(ws.glob(".luna-sync-*"))
    assert leftovers, "dados de conflito deviam ser preservados"
    sandbox.close(sync=False)


def _artifact(d: Path, nonce: str, temp: str, *, age=0, valid=True):
    marker = d / f".luna-artifact-{nonce}.json"
    payload = (json.dumps({"tool": "luna-mcp-artifact", "version": 1,
                           "kind": "sync", "temp": temp, "target": "a",
                           "created": 1})
               if valid else "{invalido")
    marker.write_text(payload)
    if age:
        old = time.time() - age
        os.utime(marker, (old, old))
    return marker


def test_gc_artefacto_valido_antigo_sem_temp_e_removido(tmp_path):
    m = _artifact(tmp_path, "a" * 16, ".luna-sync-x", age=31 * 86400)
    removed, retained = safefs.gc_artifacts(tmp_path, min_age=30 * 86400)
    assert m.name in [Path(x).name for x in removed]
    assert not m.exists()


def test_gc_artefacto_com_temp_e_retido(tmp_path):
    (tmp_path / ".luna-sync-x").write_text("dados")
    m = _artifact(tmp_path, "b" * 16, ".luna-sync-x", age=31 * 86400)
    removed, retained = safefs.gc_artifacts(tmp_path, min_age=0)
    assert m.exists() and not removed
    assert any("recuperáveis" in r for r in retained)


def test_gc_artefacto_recente_invalido_symlink_e_hardlink_retidos(tmp_path):
    recent = _artifact(tmp_path, "c" * 16, ".luna-sync-x")
    invalid = _artifact(tmp_path, "d" * 16, ".luna-sync-x", valid=False)
    target = tmp_path / "target"; target.write_text("x")
    link = tmp_path / (".luna-artifact-" + "e" * 16 + ".json"); link.symlink_to(target)
    hard = _artifact(tmp_path, "f" * 16, ".luna-sync-x")
    os.link(hard, tmp_path / "hardcopy")
    removed, retained = safefs.gc_artifacts(tmp_path, min_age=3600)
    assert recent.exists() and invalid.exists() and link.exists() and hard.exists()
    assert not removed


def test_gc_nao_remove_nomes_parecidos_sem_marker(tmp_path):
    (tmp_path / ".luna-sync-arbitrario").write_text("dados")
    (tmp_path / ".luna-delete-arbitrario").write_text("dados")
    d = tmp_path / ".luna-artifact-fake.json"; d.mkdir()
    removed, retained = safefs.gc_artifacts(tmp_path, min_age=0)
    assert not removed
    assert (tmp_path / ".luna-sync-arbitrario").exists()
    assert d.exists()


def test_gc_concorrente_de_markers(tmp_path):
    ms = [_artifact(tmp_path, f"{i:016x}", ".luna-sync-x", age=31 * 86400) for i in range(8)]
    out = []
    def run():
        out.append(safefs.gc_artifacts(tmp_path, min_age=0))
    ts = [threading.Thread(target=run) for _ in range(4)]
    for t in ts: t.start()
    for t in ts: t.join()
    assert all(not m.exists() for m in ms)
    assert len(out) == 4


def test_conflito_cria_marker_e_gc_so_remove_apos_temp_sair(tmp_path, monkeypatch):
    ws = _source(tmp_path)
    sandbox = WorkspaceSandbox.create(ws, "rw")
    (sandbox.root / "a").write_text("SERVIDOR")
    real = safefs._renameat2
    state = {"done": False}
    def hook(src_fd, src, dst_fd, dst, flags):
        r = real(src_fd, src, dst_fd, dst, flags)
        if flags == safefs._RENAME_EXCHANGE and not state["done"]:
            state["done"] = True
            (ws / "a").write_text("EXTERNO")
        return r
    monkeypatch.setattr(safefs, "_renameat2", hook)
    assert sandbox.sync()
    markers = list(ws.glob(".luna-artifact-*.json"))
    temps = list(ws.glob(".luna-sync-*"))
    assert markers and temps
    removed, retained = safefs.gc_artifacts(ws, min_age=0)
    assert markers[0].exists() and not removed
    temps[0].unlink()
    removed, _ = safefs.gc_artifacts(ws, min_age=0)
    assert not markers[0].exists()
    sandbox.close(sync=False)

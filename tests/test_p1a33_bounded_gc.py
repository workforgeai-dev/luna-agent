"""P1-A.3.3: GC limitado, retenção de conflitos e retoma."""
import json
import os
import threading

from agent.mcp import safefs


def _marker(d, nonce, temp=".luna-sync-x", *, age=31 * 86400, **over):
    p = d / f".luna-artifact-{nonce}.json"
    data = {"tool": "luna-mcp-artifact", "version": 1, "kind": "sync",
            "temp": temp, "target": "a", "created": 1}
    data.update(over)
    p.write_text(json.dumps(data))
    if age:
        old = __import__("time").time() - age
        os.utime(p, (old, old))
    return p


class Clock:
    def __init__(self, step=0.001):
        self.t = 0.0
        self.step = step

    def __call__(self):
        self.t += self.step
        return self.t


def test_deadline_imediato_nao_remove_nem_reporta_completo(tmp_path):
    m = _marker(tmp_path, "a" * 16)
    r = safefs.gc_artifacts(tmp_path, min_age=0, max_seconds=0.0001,
                            clock=Clock())
    assert not r.complete and r.reason == "deadline" and r.unexamined
    assert m.exists() and not r.removed


def test_deadline_durante_travessia_preserva_tudo(tmp_path):
    for i in range(30):
        (tmp_path / f"f{i}").write_text("x")
    ms = [_marker(tmp_path, f"{i:016x}") for i in range(5)]
    r = safefs.gc_artifacts(tmp_path, min_age=0, max_seconds=0.002,
                            clock=Clock(0.0005))
    assert not r.complete and r.reason == "deadline"
    assert all(m.exists() for m in ms)


def test_limite_entradas_sem_remocoes(tmp_path):
    ms = [_marker(tmp_path, f"{i:016x}") for i in range(5)]
    r = safefs.gc_artifacts(tmp_path, min_age=0, max_entries=1)
    assert not r.complete and r.reason == "max_entries"
    assert r.examined == 1 and not r.removed
    assert all(m.exists() for m in ms)


def test_limite_remocoes_e_incompleto(tmp_path):
    ms = [_marker(tmp_path, f"{i:016x}") for i in range(3)]
    r = safefs.gc_artifacts(tmp_path, min_age=0, limit=1)
    assert not r.complete and r.reason == "max_removals"
    assert len(r.removed) == 1
    assert sum(m.exists() for m in ms) == 2


def test_cancelamento_limpo_e_retoma(tmp_path):
    ms = [_marker(tmp_path, f"{i:016x}") for i in range(4)]
    calls = {"n": 0}

    def cancel():
        calls["n"] += 1
        return calls["n"] >= 2

    r = safefs.gc_artifacts(tmp_path, min_age=0, cancel=cancel)
    assert not r.complete and r.reason == "cancelled"
    assert all(m.exists() for m in ms)
    r2 = safefs.gc_artifacts(tmp_path, min_age=0)
    assert r2.complete and len(r2.removed) == 4
    assert not any(m.exists() for m in ms)


def test_retoma_apos_limite_de_entradas(tmp_path):
    ms = [_marker(tmp_path, f"{i:016x}") for i in range(4)]
    r = safefs.gc_artifacts(tmp_path, min_age=0, max_entries=1)
    assert not r.complete and all(m.exists() for m in ms)
    r2 = safefs.gc_artifacts(tmp_path, min_age=0)
    assert r2.complete and len(r2.removed) == 4
    assert not any(m.exists() for m in ms)


def test_conflito_recuperavel_antigo_e_preservado(tmp_path):
    (tmp_path / ".luna-sync-x").write_text("DADOS")
    m = _marker(tmp_path, "b" * 16, temp=".luna-sync-x")
    r = safefs.gc_artifacts(tmp_path, min_age=0)
    assert r.complete and m.exists()
    assert (tmp_path / ".luna-sync-x").read_text() == "DADOS"
    assert any(f["state"] == "conflict_recoverable" for f in r.findings)


def test_dados_sem_marker_e_preservado(tmp_path):
    p = tmp_path / ".luna-sync-orfao"
    p.write_text("DADOS")
    r = safefs.gc_artifacts(tmp_path, min_age=0)
    assert r.complete and p.exists() and p.read_text() == "DADOS"
    assert any(f["state"] == "unmarked_data" for f in r.findings)


def test_marker_adulterado_e_preservado(tmp_path):
    p = tmp_path / (".luna-artifact-" + "c" * 16 + ".json")
    p.write_text("{invalido")
    r = safefs.gc_artifacts(tmp_path, min_age=0)
    assert r.complete and p.exists()
    assert any(f["state"] == "invalid_marker" for f in r.findings)


def test_symlink_hardlink_ficheiro_especial_e_diretorio(tmp_path):
    target = tmp_path / "target"; target.write_text("X")
    link = tmp_path / (".luna-artifact-" + "d" * 16 + ".json")
    link.symlink_to(target)
    hard = _marker(tmp_path, "e" * 16)
    os.link(hard, tmp_path / "hardcopy")
    fifo = tmp_path / (".luna-artifact-" + "f" * 16 + ".json")
    os.mkfifo(fifo)
    directory = tmp_path / (".luna-artifact-" + "0" * 16 + ".json")
    directory.mkdir()
    r = safefs.gc_artifacts(tmp_path, min_age=0)
    assert link.exists() and hard.exists() and fifo.exists() and directory.exists()
    assert target.read_text() == "X"
    assert {"symlink", "invalid_identity", "special_file",
            "unexpected_directory"} <= {f["state"] for f in r.findings}


def test_pathname_replacement_nao_apaga_alvo(tmp_path, monkeypatch):
    target = tmp_path / "target"; target.write_text("INTACTO")
    m = _marker(tmp_path, "1" * 16)
    real_unlink = os.unlink

    def hook(path, *args, **kwargs):
        if path == m.name:
            real_unlink(m)
            os.symlink(target, m)
        return real_unlink(path, *args, **kwargs)

    monkeypatch.setattr(os, "unlink", hook)
    r = safefs.gc_artifacts(tmp_path, min_age=0)
    assert target.read_text() == "INTACTO"
    assert not m.exists()  # o symlink foi removido, nunca o alvo
    assert r.complete


def test_max_dirs_e_max_depth_marcam_incompleto(tmp_path):
    d = tmp_path / "sub"; d.mkdir()
    m = _marker(tmp_path, "2" * 16)
    r = safefs.gc_artifacts(tmp_path, min_age=0, max_dirs=1)
    assert not r.complete and r.reason == "max_dirs"
    assert m.exists()
    r2 = safefs.gc_artifacts(tmp_path, min_age=0, max_depth=0)
    assert not r2.complete and r2.reason == "max_depth"


def test_source_grande_limitado_sem_remover_dados(tmp_path):
    for i in range(300):
        (tmp_path / f"f{i}").write_text("x")
    ms = [_marker(tmp_path, f"{i:016x}") for i in range(4)]
    r = safefs.gc_artifacts(tmp_path, min_age=0, max_entries=25)
    assert not r.complete and r.reason == "max_entries"
    assert r.examined == 25
    assert all(m.exists() for m in ms)


def test_metricas_e_dois_gc_concorrentes(tmp_path):
    ms = [_marker(tmp_path, f"{i:016x}") for i in range(8)]
    out = []
    def run():
        out.append(safefs.gc_artifacts(tmp_path, min_age=0))
    ts = [threading.Thread(target=run) for _ in range(3)]
    for t in ts: t.start()
    for t in ts: t.join()
    assert all(not m.exists() for m in ms)
    assert len(out) == 3
    assert all(r.duration >= 0 and r.examined >= 0 for r in out)
    final = safefs.gc_artifacts(tmp_path, min_age=0)
    assert final.complete and not final.removed and final.unexamined_count == 0


def test_marker_recente_e_retido_como_ativo(tmp_path):
    m = _marker(tmp_path, "3" * 16, age=0)
    r = safefs.gc_artifacts(tmp_path, min_age=3600)
    assert r.complete and m.exists()
    assert any(f["state"] == "active_or_recent" for f in r.findings)


def test_marker_antigo_sem_dados_e_removido(tmp_path):
    m = _marker(tmp_path, "4" * 16)
    r = safefs.gc_artifacts(tmp_path, min_age=0)
    assert r.complete and not m.exists() and len(r.removed) == 1
    assert r.findings[0]["state"] == "orphan_marker"


def test_workspace_create_expoe_resultado_gc(tmp_path):
    from agent.mcp.workspace import WorkspaceSandbox
    ws = tmp_path / "ws"; ws.mkdir(); (ws / "a").write_text("x")
    m = _marker(ws, "5" * 16)
    sandbox = WorkspaceSandbox.create(ws, "ro")
    try:
        assert sandbox.gc_result is not None and sandbox.gc_result.complete
        assert not m.exists()
    finally:
        sandbox.close(sync=False)


def test_idade_desconhecida_futura_e_retida(tmp_path):
    import time
    m = _marker(tmp_path, "6" * 16, age=0)
    future = time.time() + 3600
    os.utime(m, (future, future))
    r = safefs.gc_artifacts(tmp_path, min_age=0)
    assert r.complete and m.exists()
    assert any(f["state"] == "unknown_age" for f in r.findings)


def test_revalidacao_detecta_swap_antes_do_unlink(tmp_path, monkeypatch):
    target = tmp_path / "replacement.json"
    target.write_text(json.dumps({"tool": "luna-mcp-artifact", "version": 1,
                                  "kind": "sync", "temp": ".luna-sync-x",
                                  "target": "a", "created": 1}))
    m = _marker(tmp_path, "7" * 16)
    real_stat = os.stat
    state = {"n": 0}

    def hook(path, *args, **kwargs):
        result = real_stat(path, *args, **kwargs)
        if path == m.name and kwargs.get("dir_fd") is not None:
            state["n"] += 1
            if state["n"] == 1:
                os.replace(target, m)
                old = __import__("time").time() - 31 * 86400
                os.utime(m, (old, old))
        return result

    monkeypatch.setattr(os, "stat", hook)
    r = safefs.gc_artifacts(tmp_path, min_age=0)
    assert m.exists()
    assert any(f["state"] == "replaced" for f in r.findings)

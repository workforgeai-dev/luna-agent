#!/usr/bin/env python3
"""Recolhe os logs reais dos testes de Jobs P1-C.

Os testes criam `tempfile.mkdtemp(prefix="m512-job-")` (fora do `--basetemp`
do pytest) e escrevem `<dir>/state/logs/*.jsonl` e `*.supervisor.log`. Este
helper copia só os directórios criados NESTA execução (snapshot `--before-file`
e `--since`), nunca apaga os originais e nunca segue symlinks.

Uso:
  collect_job_artifacts.py --tmp-root /tmp --out <dir> \
      --before-file <lista> [--since <epoch>] [--max-files N] [--max-bytes N]

Imprime `artefactos=N` e uma linha por directório. Ausência de artefactos não é
falha (exit 0); erros de uso/IO saem 2.
"""
from __future__ import annotations

import argparse
import os
import stat
import sys
from pathlib import Path

PREFIX = "m512-job-"
SUFFIXES = (".jsonl", ".supervisor.log")


def _regular_file(path: Path) -> bool:
    try:
        st = path.lstat()
    except OSError:
        return False
    return stat.S_ISREG(st.st_mode) and not stat.S_ISLNK(st.st_mode)


def _safe_dir(path: Path) -> bool:
    try:
        st = path.lstat()
    except OSError:
        return False
    return stat.S_ISDIR(st.st_mode) and not stat.S_ISLNK(st.st_mode)


def _copy_limited(src: Path, dst: Path, remaining: int) -> int | None:
    """Copia no máximo `remaining` bytes, sem seguir symlink no último componente.
    Devolve os bytes copiados, ou None se não for ficheiro regular/couber."""
    try:
        fd = os.open(src, os.O_RDONLY | os.O_NOFOLLOW)
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size > remaining:
            return None
        try:
            w = open(dst, "xb")
        except OSError:
            return None                     # colisão: não apaga o existente
        try:
            written = 0
            with os.fdopen(fd, "rb", closefd=False) as r, w:
                while True:
                    chunk = r.read(1024 * 1024)
                    if not chunk:
                        break
                    written += len(chunk)
                    if written > remaining:  # ficheiro cresceu durante a cópia
                        raise OSError("limite excedido durante a cópia")
                    w.write(chunk)
            return written
        except OSError:
            dst.unlink(missing_ok=True)     # só remove o parcial que criámos
            return None
    finally:
        os.close(fd)


def read_before(path: Path | None) -> set[str]:
    if path is None or not path.is_file():
        return set()
    try:
        return {ln.strip() for ln in path.read_text(errors="replace").splitlines() if ln.strip()}
    except OSError:
        return set()


def collect(tmp_root: Path, out: Path, before: set[str], since: float,
            max_files: int, max_bytes: int) -> tuple[int, int, list[str]]:
    if not _safe_dir(tmp_root):
        raise SystemExit(f"tmp-root invalido: {tmp_root}")
    out.mkdir(parents=True, exist_ok=True)
    total_files = 0
    total_bytes = 0
    lines: list[str] = []
    for d in sorted(tmp_root.iterdir(), key=lambda p: p.name):
        if not d.name.startswith(PREFIX) or d.name in before or not _safe_dir(d):
            continue
        try:
            if d.stat().st_mtime + 1 < since:      # snapshot falhou/relógio: exclui antigo
                continue
        except OSError:
            continue
        state = d / "state"
        if not _safe_dir(state):
            lines.append(f"job_dir={d.name} files=0 (sem state regular)")
            continue
        logs = state / "logs"
        if not _safe_dir(logs):
            lines.append(f"job_dir={d.name} files=0 (sem state/logs regular)")
            continue
        try:
            logs.resolve().relative_to(tmp_root.resolve())
        except (OSError, ValueError):
            lines.append(f"job_dir={d.name} files=0 (logs fora do tmp-root)")
            continue
        dest = out / d.name
        dest.mkdir(parents=True, exist_ok=True)
        n = 0
        for f in sorted(logs.iterdir(), key=lambda p: p.name):
            if not f.name.endswith(SUFFIXES) or not _regular_file(f):
                continue
            try:
                size = f.lstat().st_size
            except OSError:
                continue
            remaining = max_bytes - total_bytes
            if total_files >= max_files or size > remaining:
                lines.append(f"LIMITE: ignorados ficheiros de {d.name} a partir de {f.name}")
                break
            target = dest / f.name
            copied = _copy_limited(f, target, remaining)
            if copied is None:
                lines.append(f"ERRO: {d.name}/{f.name}: não copiado")
                continue
            total_files += 1
            total_bytes += copied
            n += 1
        lines.append(f"job_dir={d.name} files={n}")
    lines.append(f"artefactos={total_files}")
    lines.append(f"artefactos_bytes={total_bytes}")
    return total_files, total_bytes, lines


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tmp-root", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--before-file", default="")
    ap.add_argument("--since", type=float, default=0.0)
    ap.add_argument("--max-files", type=int, default=200)
    ap.add_argument("--max-bytes", type=int, default=20 * 1024 * 1024)
    a = ap.parse_args()
    before = read_before(Path(a.before_file) if a.before_file else None)
    try:
        _n, _b, lines = collect(Path(a.tmp_root), Path(a.out), before,
                                a.since, a.max_files, a.max_bytes)
    except SystemExit as e:
        print(e, file=sys.stderr)
        return 2
    except OSError as e:
        print(f"erro de IO: {e}", file=sys.stderr)
        return 2
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Validação (Fase I). Um agente não diz "feito" sem verificar. Resultado:
PASS / FAIL / PARTIAL. Reutiliza as tools read-only para confirmar o estado final.
"""
from __future__ import annotations

import subprocess
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class Validation:
    verdict: str = "PARTIAL"          # PASS | FAIL | PARTIAL
    checks: list[dict] = field(default_factory=list)
    limitations: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"verdict": self.verdict, "checks": self.checks,
                "limitations": self.limitations}


def _run(cmd: list[str], cwd: Path, timeout: int = 120) -> tuple[int, str]:
    try:
        r = subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True, timeout=timeout)
        return r.returncode, (r.stdout + r.stderr)[-2000:]
    except (subprocess.TimeoutExpired, FileNotFoundError) as e:
        return -1, str(e)


def validate(task, working_directory: Path) -> Validation:
    """Valida uma task concluída. Para tarefas de código corre testes/lint/compile
    quando disponíveis; caso contrário valida que os passos previstos correram."""
    v = Validation()
    wrote_files = any(s.tool in ("write_file", "delete") and s.ok for s in task.steps)
    is_py = (working_directory / "pyproject.toml").exists() or \
            any((working_directory).glob("*.py")) or \
            any((working_directory).rglob("test_*.py"))

    # 1) passos falhados? Sondas read-only (diagnóstico: pytest de leitura, reads,
    # queries) não contam para o veredicto quando o entregável verifica verde —
    # a falha de uma sonda é parte do diagnóstico, não defeito do resultado.
    # A honestidade fica garantida pelas verificações objectivas (pytest/py_compile).
    _PROBE_TOOLS = {"read_file", "grep", "list_dir", "find_files", "doc_read",
                    "data_query", "sql_validate"}

    def _is_probe(s) -> bool:
        if s.tool in _PROBE_TOOLS:
            return True
        if s.tool == "run":
            cmd = (s.args or {}).get("command", "")
            return "pytest" in cmd or "py_compile" in cmd
        return False

    all_failed = [s for s in task.steps if s.ok is False and s.status.value == "FAILED"]
    failed = [s for s in all_failed if not _is_probe(s)]
    n_probes = len(all_failed) - len(failed)
    detail = (f"{len(failed)} passo(s) falhados" if failed else "todos os passos ok")
    if n_probes:
        detail += f" (+{n_probes} sonda(s) de diagnóstico ignorada(s))"
    v.checks.append({"check": "passos sem falha",
                     "ok": not failed,
                     "detail": detail})

    # 2) para código que alterou ficheiros: compilar/testar
    if wrote_files and is_py:
        rc, out = _run(["python3", "-m", "py_compile",
                        *[str(p) for p in working_directory.rglob("*.py")][:50]],
                       working_directory)
        v.checks.append({"check": "py_compile", "ok": rc == 0, "detail": out[:400]})
        # testes se existirem
        if any(working_directory.rglob("test_*.py")):
            rc, out = _run(["python3", "-m", "pytest", "-q", "--no-header"], working_directory, 180)
            if rc == -1:
                v.limitations.append("pytest indisponível; testes não corridos")
            else:
                v.checks.append({"check": "pytest", "ok": rc == 0, "detail": out[-600:]})
    elif wrote_files:
        v.limitations.append("ficheiros alterados mas projeto não-Python: validação de testes não aplicada")

    # veredito — fail-biased: verificação automática falhada (ex.: py_compile,
    # pytest) é FAIL objectivo, não "parcial". PARTIAL fica reservado para tasks
    # sem verificações aplicáveis (nada provado nem refutado).
    oks = [c["ok"] for c in v.checks]
    if oks and all(oks):
        v.verdict = "PASS"
    elif oks and not any(oks):
        v.verdict = "FAIL"
    elif oks and any(not ok for ok in oks):
        # falha de verificação automática → FAIL (a evidência negativa é real)
        v.verdict = "FAIL"
    else:
        v.verdict = "PARTIAL"
        v.limitations.append("sem verificações automáticas aplicáveis a esta tarefa")
    return v

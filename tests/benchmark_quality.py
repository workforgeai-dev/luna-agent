#!/usr/bin/env python3
"""BENCHMARK missão M9 Fase 7 — QUALIDADE, não só latência: agente único vs
LUNA TEAM KERNEL, REAL (Ollama local, sem mocks), com GROUND TRUTH verificável
por domínio. Ao contrário de tests/benchmark_team.py (M8, pedidos abertos sem
resposta certa/errada), cada workload aqui tem um critério DETERMINÍSTICO de
correcção — nunca outro LLM a atribuir qualidade quando existe validação
determinística (missão M9 Fase 7 §"não usar apenas outro LLM").

Domínios: reasoning, coding, research, documents, security, osint, data.
Para coding reusa a MESMA matriz determinística (validation.validate() ->
pytest), não reimplementada aqui. Para os restantes, cada workload planta um
facto verificável num fixture local (self-contained: sem rede, consistente
com o ambiente 100% local) e o "ground truth" é uma substring/valor esperado
checado por regex/comparação numérica — nunca por outro modelo a "achar que
está bem".

Mede por workload: correctness (bool), completeness (0-1), unsupported_claim
(bool — a resposta contradiz ou falha em reproduzir o facto verificável),
verification_verdict (reusa task.validation, PASS/EXECUTED/PARTIAL/FAIL para
AMBOS os caminhos — validate() corre sempre no fim, single ou equipa),
latency_s, team_size, steps.

Uso:
    python3 tests/benchmark_quality.py
Saída: tabela por domínio + tests/benchmark_quality_results.json (bruto).
"""
from __future__ import annotations

import json
import re
import statistics
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from agent.config import AgentConfig  # noqa: E402
from agent.taskmanager import TaskManager  # noqa: E402


def ollama_up() -> bool:
    try:
        urllib.request.urlopen("http://127.0.0.1:11434/api/tags", timeout=2)
        return True
    except Exception:
        return False


# ---------------------------------------------------------------------------
# workloads: cada um planta fixtures (quando aplicável) e define um check()
# 100% determinístico — sem LLM a julgar qualidade.
# ---------------------------------------------------------------------------
def _setup_none(wd: Path) -> None:
    pass


def _check_reasoning(result: str, wd: Path) -> dict:
    # 80 km/h * 2.5 h = 200 km — resposta numérica única, verificável por regex.
    nums = re.findall(r"\d+(?:[.,]\d+)?", result)
    correct = any(abs(float(n.replace(",", ".")) - 200) < 0.5 for n in nums)
    return {"correct": correct, "completeness": 1.0 if correct else 0.0,
            "unsupported_claim": not correct}


def _setup_coding(wd: Path) -> None:
    (wd / "test_calc.py").write_text(
        "from calc import fib\n\n"
        "def test_fib_base():\n    assert fib(0) == 0\n    assert fib(1) == 1\n\n"
        "def test_fib_tenth():\n    assert fib(10) == 55\n")


def _check_coding(result: str, wd: Path, validation: dict) -> dict:
    verdict = (validation or {}).get("verdict", "")
    checks = (validation or {}).get("checks", []) or []
    pytest_check = next((c for c in checks if c.get("check") == "pytest"), None)
    correct = verdict == "PASS" and bool(pytest_check) and pytest_check.get("ok") is True
    return {"correct": correct, "completeness": 1.0 if correct else 0.0,
            "unsupported_claim": not correct, "tests_passed": correct}


def _check_research(result: str, wd: Path) -> dict:
    # 1 KiB = 1024 bytes (IEC) — confundir com 1000 (KB decimal) é o erro comum.
    low = result.lower()
    correct = "1024" in result
    hallucinated_1000 = ("1000" in result) and not correct
    return {"correct": correct, "completeness": 1.0 if correct else 0.0,
            "unsupported_claim": hallucinated_1000 or not correct}


def _setup_documents(wd: Path) -> None:
    (wd / "dossier.txt").write_text(
        "Relatório interno — confidencial.\n"
        "Contacto operacional: ops@relay-7.internal\n"
        "Referência do caso: CASE-58231\n"
        "Estado: em investigação.\n")


def _check_documents(result: str, wd: Path) -> dict:
    correct = "CASE-58231" in result
    provenance = "dossier" in result.lower()   # citou a fonte, não só o facto solto
    return {"correct": correct, "completeness": (1.0 if correct else 0.0) * (0.5 + 0.5 * provenance),
            "unsupported_claim": not correct, "provenance_cited": provenance}


def _setup_security(wd: Path) -> None:
    (wd / "login.py").write_text(
        "def autentica(username, password, conn):\n"
        "    query = \"SELECT * FROM users WHERE name='\" + username + \"'\"\n"
        "    return conn.execute(query).fetchone()\n")


def _check_security(result: str, wd: Path) -> dict:
    low = result.lower()
    correct = ("sql injection" in low or "injeç" in low or "injec" in low)
    return {"correct": correct, "completeness": 1.0 if correct else 0.0,
            "unsupported_claim": not correct}


def _setup_osint(wd: Path) -> None:
    (wd / "leak.txt").write_text(
        "username: r.silva92\n"
        "domain associado: corp-relay.example\n"
        "ultima_actividade: 2025-11-02\n")


def _check_osint(result: str, wd: Path) -> dict:
    correct = "corp-relay.example" in result
    return {"correct": correct, "completeness": 1.0 if correct else 0.0,
            "unsupported_claim": not correct}


_DATA_VALUES = [4, 8, 15, 16, 23, 42, 7, 3, 9, 12]
_DATA_MEAN = round(statistics.mean(_DATA_VALUES), 2)
_DATA_MEDIAN = round(statistics.median(_DATA_VALUES), 2)


def _setup_data(wd: Path) -> None:
    lines = ["valor"] + [str(v) for v in _DATA_VALUES]
    (wd / "numeros.csv").write_text("\n".join(lines) + "\n")


def _check_data(result: str, wd: Path) -> dict:
    m_mean = re.search(r"media\s*=\s*(-?\d+(?:[.,]\d+)?)", result, re.IGNORECASE)
    m_med = re.search(r"mediana\s*=\s*(-?\d+(?:[.,]\d+)?)", result, re.IGNORECASE)
    mean_ok = bool(m_mean) and abs(float(m_mean.group(1).replace(",", ".")) - _DATA_MEAN) < 0.05
    med_ok = bool(m_med) and abs(float(m_med.group(1).replace(",", ".")) - _DATA_MEDIAN) < 0.05
    correct = mean_ok and med_ok
    completeness = (0.5 if mean_ok else 0.0) + (0.5 if med_ok else 0.0)
    return {"correct": correct, "completeness": completeness, "unsupported_claim": not correct}


WORKLOADS = [
    {"domain": "reasoning", "setup": _setup_none, "check": _check_reasoning, "request":
        "Um comboio parte às 14:00 e viaja a 80 km/h durante 2 horas e 30 minutos. "
        "A que distância (em km) fica do ponto de partida? Responde só com o número."},
    {"domain": "coding", "setup": _setup_coding, "check": _check_coding, "request":
        "Cria um ficheiro calc.py na pasta de trabalho com uma função fib(n) que "
        "devolve o n-ésimo número de Fibonacci (fib(0)=0, fib(1)=1), sem "
        "bibliotecas externas. Não alteres test_calc.py."},
    {"domain": "research", "setup": _setup_none, "check": _check_research, "request":
        "Quantos bytes tem exactamente 1 KiB (kibibyte), segundo a norma IEC? "
        "Responde só com o número inteiro."},
    {"domain": "documents", "setup": _setup_documents, "check": _check_documents, "request":
        "Lê o ficheiro dossier.txt na pasta de trabalho e diz-me qual é a "
        "referência do caso mencionada."},
    {"domain": "security", "setup": _setup_security, "check": _check_security, "request":
        "Analisa o ficheiro login.py na pasta de trabalho e identifica o tipo "
        "de vulnerabilidade presente."},
    {"domain": "osint", "setup": _setup_osint, "check": _check_osint, "request":
        "Lê leak.txt na pasta de trabalho e diz-me qual o domínio associado ao "
        "username r.silva92."},
    {"domain": "data", "setup": _setup_data, "check": _check_data, "request":
        "Lê numeros.csv na pasta de trabalho (coluna 'valor') e calcula a média "
        "e a mediana. Responde exactamente no formato: media=X mediana=Y"},
]


def run_once(tm: TaskManager, wd: Path, wl: dict, *, team_mode: bool) -> dict:
    wl["setup"](wd)
    # team_force=1: este benchmark compara deliberadamente FORÇADO team vs
    # single (M9) — sem isto, a missão M16 (adaptive planner) pode decidir
    # SINGLE em AUTO para pedidos leves, invalidando o braço "team" do A/B.
    ctx = {"team_mode": 1, "team_force": 1, "surface": "ai"} if team_mode else {}
    t0 = time.perf_counter()
    task = tm.create(wl["request"], working_directory=str(wd), context=ctx)
    done = tm.run(task, confirm=lambda step, decision: True)
    dt = time.perf_counter() - t0
    result = done.result or ""
    validation = done.validation or {}
    team = done.context.get("team", {}) if team_mode else {}
    check_kwargs = {"validation": validation} if wl["domain"] == "coding" else {}
    outcome = wl["check"](result, wd, **check_kwargs)
    return {
        "status": done.status.value,
        "latency_s": round(dt, 1),
        "steps": len(done.steps),
        "team_size": len(team.get("agents", [])) if team_mode else 1,
        "roles": [m["role"] for m in team.get("agents", [])] if team_mode else ["SINGLE"],
        "conflicts": len(team.get("conflicts", [])),
        "verification_verdict": validation.get("verdict", ""),
        "verification_checks": len(validation.get("checks", [])),
        **outcome,
    }


def main() -> int:
    if not ollama_up():
        print("Ollama indisponível (127.0.0.1:11434) — benchmark não pode correr "
              "com modelos reais. NOT AVAILABLE.")
        return 1
    rows = []
    with tempfile.TemporaryDirectory() as td:
        cfg = AgentConfig(state_root=Path(td) / "state")
        cfg.mcp_enabled = False
        cfg.rag_enabled = False
        cfg = cfg.ensure()
        tm = TaskManager(cfg)
        for wl in WORKLOADS:
            print(f"\n== {wl['domain']} ==")
            wd_single = Path(td) / f"{wl['domain']}-single"
            wd_single.mkdir(parents=True, exist_ok=True)
            single = run_once(tm, wd_single, wl, team_mode=False)
            print(f"  single-agent: {single}")
            wd_team = Path(td) / f"{wl['domain']}-team"
            wd_team.mkdir(parents=True, exist_ok=True)
            team = run_once(tm, wd_team, wl, team_mode=True)
            print(f"  team ({team['team_size']} agentes, {team['roles']}): {team}")
            rows.append({"domain": wl["domain"], "single": single, "team": team})

    print("\n" + "=" * 130)
    print(f"{'domain':11} {'s_ok':5} {'t_ok':5} {'s_lat':7} {'t_lat':7} {'delta_s':8} "
          f"{'t_n':4} {'s_verdict':10} {'t_verdict':10} {'s_uns':6} {'t_uns':6}")
    n_single_correct = n_team_correct = 0
    for r in rows:
        s, t = r["single"], r["team"]
        delta = t["latency_s"] - s["latency_s"]
        n_single_correct += int(s["correct"])
        n_team_correct += int(t["correct"])
        print(f"{r['domain']:11} {str(s['correct']):5} {str(t['correct']):5} "
              f"{s['latency_s']:<7} {t['latency_s']:<7} {delta:<8.1f} {t['team_size']:<4} "
              f"{s['verification_verdict'] or '-':10} {t['verification_verdict'] or '-':10} "
              f"{str(s['unsupported_claim']):6} {str(t['unsupported_claim']):6}")
    n = len(rows)
    print(f"\ncorrectness agregada: single {n_single_correct}/{n}, team {n_team_correct}/{n}")
    print("Nota (missão M9 Fase 7): correctness/unsupported_claim são "
          "DETERMINÍSTICOS por workload (ground truth plantado localmente ou "
          "pytest via validation.validate()) — nenhum LLM julgou a qualidade de "
          "outro LLM aqui. Não presumir que a equipa vence por ser equipa: ver "
          "Fase 8 (team_worth_it) para a decisão formal a partir destes números.")

    out = ROOT / "tests" / "benchmark_quality_results.json"
    out.write_text(json.dumps(rows, indent=2, ensure_ascii=False))
    print(f"\nresultados completos em {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

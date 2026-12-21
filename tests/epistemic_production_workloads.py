#!/usr/bin/env python3
"""LUNA EPISTEMIC PRODUCTION — 8 workloads reais (missão M13 Fase 13).
Diferença para tests/epistemic_workloads.py (M12): aquele chamava os
adaptadores (claim_from_*) directamente; este corre o runtime REAL
(TaskManager.run() -> AgentRuntime._plan/_execute/_validate, contra o mock
LLM de tests/e2e/mock_llm.py, mesma infra de tests/executive_workloads.py) e
confirma que task.context['epistemic'] fica populado por ISSO, não por uma
chamada directa de teste.

"research/OSINT com fontes em conflito" (2/8) precisam de DUAS claims
distintas com o MESMO subject — register_answer_claim() (Fase 3/4) cria UMA
claim por task (subject=task.request, Fase 15: evitar claim explosion), por
desenho não extrai múltiplos factos distintos de uma única pesquisa (isso
exigiria extracção NLP dedicada, fora do âmbito da M13). Por isso estes 2
workloads exercitam o motor de contradição directamente com register_claim()
— a MESMA função de produção, só que a demonstrar o cenário multi-fonte que
a wiring actual ainda não automatiza (ver LIMITATIONS no relatório)."""
import sys
import tempfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from agent.contracts import Autonomy, TaskState                     # noqa: E402
from agent.epistemic import register_claim, state as epi_state      # noqa: E402
from agent.taskmanager import TaskManager                            # noqa: E402
from tests.e2e_e2e import make_cfg, start_mock                       # noqa: E402

FAILURES = []


def check(name, cond, detail=""):
    mark = "PASS" if cond else "FAIL"
    print(f"  [{mark}] {name}" + (f" — {detail}" if detail and not cond else ""))
    if not cond:
        FAILURES.append(f"{name}: {detail}")


def _run(cfg, wd, request, *, context=None, gather_patch=None):
    tm = TaskManager(cfg)
    task = tm.create(request, working_directory=str(wd), autonomy=Autonomy.STANDARD,
                     context=context or {})
    if gather_patch is not None:
        with mock.patch("agent.context.ContextProvider.gather", return_value=gather_patch):
            task = tm.run(task, lambda s, d: True, lambda *a, **k: None)
    else:
        task = tm.run(task, lambda s, d: True, lambda *a, **k: None)
    return tm, task


def _epi(task):
    return epi_state(task)


def workload_research_two_supporting_sources(tmp):
    print("\n== 1/8 RESEARCH: pesquisa real com 2 fontes a corroborar ==")
    wd = tmp / "research"; wd.mkdir()
    scenario = {"plan": ["1. pesquisa e responde"],
               "actions": [{"done": True, "result": "Lisboa é a capital de Portugal"}]}
    gather_result = {"project_tree": "", "knowledge_block": "", "context_meta": {},
                     "retrieved_sources": [
                         {"collection": "docs", "chunk_id": "c1", "confidence": "CONFIRMED"},
                         {"collection": "docs", "chunk_id": "c2", "confidence": "USER_STATED"}],
                     "tiered": []}
    p = start_mock(scenario)
    try:
        cfg = make_cfg(tmp)
        tm, task = _run(cfg, wd, "pesquisa sobre a capital de Portugal", gather_patch=gather_result)
        answer = [c for c in _epi(task)["claims"].values() if c["subject"] == task.request]
        check("claim de resposta criada em PRODUÇÃO (não chamada directa)", len(answer) == 1,
             [c["subject"] for c in _epi(task)["claims"].values()])
        if answer:
            check("status sobe além de INFERENCE com fontes reais", answer[0]["status"] == "EVIDENCE_SUPPORTED",
                 answer[0]["status"])
            check("evidência inclui RAG/memória real do gather()",
                 any(state["type"] in ("MEMORY", "RAG_RESULT")
                     for state in _epi(task)["evidence"].values()))
    finally:
        p.terminate()


def workload_research_conflicting_sources():
    print("\n== 2/8 RESEARCH: fontes em conflito (motor de contradição, register_claim real) ==")
    from agent.contracts import Task
    t = Task(request="qual é a versão estável do runtime?", working_directory="/tmp")
    register_claim(t, subject=t.request, value="1.2")
    register_claim(t, subject=t.request, value="2.0")
    claims = list(epi_state(t)["claims"].values())
    check("2 claims distintas, ambas preservadas (nunca apagadas)", len(claims) == 2)
    check("ambas ficam CONFLICTING, nunca resolvido por votação",
         all(c["status"] == "CONFLICTING" for c in claims))


def workload_osint_conflicting_public_info():
    print("\n== 3/8 OSINT: informação pública em conflito (register_claim real) ==")
    from agent.contracts import Task
    t = Task(request="onde fica a sede da empresa X?", working_directory="/tmp")
    register_claim(t, subject=t.request, value="Lisboa")
    register_claim(t, subject=t.request, value="Porto")
    claims = list(epi_state(t)["claims"].values())
    check("OSINT contraditório nunca resolve para um único vencedor",
         all(c["status"] == "CONFLICTING" for c in claims))


def workload_document_analysis(tmp):
    print("\n== 4/8 DOCUMENT: análise de documento real (source_path real) ==")
    wd = tmp / "doc"; wd.mkdir()
    scenario = {"plan": ["1. lê o documento e responde"],
               "actions": [{"done": True, "result": "fundada em 2019"}]}
    gather_result = {"project_tree": "", "knowledge_block": "", "context_meta": {},
                     "retrieved_sources": [{"collection": "docs", "source_path": str(wd / "empresa.txt")}],
                     "tiered": []}
    p = start_mock(scenario)
    try:
        cfg = make_cfg(tmp)
        tm, task = _run(cfg, wd, "quando foi fundada a empresa, segundo o documento?", gather_patch=gather_result)
        answer = [c for c in _epi(task)["claims"].values() if c["subject"] == task.request]
        check("claim criada a partir de análise de documento real", len(answer) == 1)
        if answer:
            check("documento único (SECONDARY) não promove sozinho além de INFERENCE",
                 answer[0]["status"] == "INFERENCE", answer[0]["status"])
    finally:
        p.terminate()


def workload_data_computation(tmp):
    print("\n== 5/8 DATA: computação de dados real (ficheiro escrito + validação) ==")
    wd = tmp / "data"; wd.mkdir()
    scenario = {"plan": ["1. escreve resultado.json"],
               "actions": [{"tool": "write_file",
                            "args": {"path": "resultado.json", "content": '{"total": 42}'},
                            "thought": "grava o resultado"},
                           {"done": True, "result": "total calculado: 42"}]}
    p = start_mock(scenario)
    try:
        cfg = make_cfg(tmp)
        tm, task = _run(cfg, wd, "calcula o total e grava em resultado.json")
        checks = [c for c in _epi(task)["claims"].values() if "passos sem falha" in c["subject"]]
        check("validação real (passos sem falha) virou claim epistémica", len(checks) == 1)
        if checks:
            check("execução real sem falhas -> EVIDENCE_SUPPORTED", checks[0]["status"] == "EVIDENCE_SUPPORTED",
                 checks[0]["status"])
    finally:
        p.terminate()


def workload_coding_validation(tmp):
    print("\n== 6/8 CODING: validação real (py_compile via task real) ==")
    wd = tmp / "code"; wd.mkdir()
    scenario = {"plan": ["1. escreve ok.py"],
               "actions": [{"tool": "write_file", "args": {"path": "ok.py", "content": "x = 1\n"},
                            "thought": "escreve o ficheiro"},
                           {"done": True, "result": "ficheiro escrito"}]}
    p = start_mock(scenario)
    try:
        cfg = make_cfg(tmp)
        tm, task = _run(cfg, wd, "escreve ok.py com x = 1")
        py_claims = [c for c in _epi(task)["claims"].values() if "py_compile" in c["subject"]]
        check("py_compile real (via validate() em produção) virou claim", len(py_claims) == 1)
        if py_claims:
            check("sintaxe válida -> FACT", py_claims[0]["status"] == "FACT", py_claims[0]["status"])
    finally:
        p.terminate()


def workload_security_lab_analysis(tmp):
    print("\n== 7/8 SECURITY: análise de segurança real (capability SECURITY) ==")
    wd = tmp / "sec"; wd.mkdir()
    scenario = {"plan": ["1. analisa e responde"],
               "actions": [{"done": True, "result": "porta 22 aberta, sem outras exposições"}]}
    p = start_mock(scenario)
    try:
        cfg = make_cfg(tmp)
        tm, task = _run(cfg, wd, "faz uma análise de segurança rápida deste host")
        claims = list(_epi(task)["claims"].values())
        answer = [c for c in claims if c["subject"] == task.request]
        check("resposta de segurança entra como claim epistémica", len(answer) == 1)
        if answer:
            check("sem evidência real além do LLM -> INFERENCE, nunca FACT",
                 answer[0]["status"] == "INFERENCE", answer[0]["status"])
    finally:
        p.terminate()


def workload_tool_based_filesystem(tmp):
    print("\n== 8/8 FILESYSTEM: tarefa baseada em tool real (read_file) ==")
    wd = tmp / "fs"; wd.mkdir()
    (wd / "config.json").write_text('{"ok": true}')
    scenario = {"plan": ["1. lê config.json e responde"],
               "actions": [{"tool": "read_file", "args": {"path": "config.json"},
                            "thought": "lê o ficheiro"},
                           {"done": True, "result": "o ficheiro contém {\"ok\": true}"}]}
    p = start_mock(scenario)
    try:
        cfg = make_cfg(tmp)
        tm, task = _run(cfg, wd, "investiga o conteúdo do ficheiro config.json")
        answer = [c for c in _epi(task)["claims"].values() if c["subject"] == task.request]
        check("resposta baseada em tool real vira claim", len(answer) == 1)
        if answer:
            evs = [_epi(task)["evidence"][eid] for eid in answer[0]["evidence_ids"]]
            check("evidência TOOL_RESULT do read_file real presente",
                 any(e["type"] == "TOOL_RESULT" for e in evs))
    finally:
        p.terminate()


def main():
    print("LUNA EPISTEMIC PRODUCTION — real workloads (M13 Fase 13)")
    with tempfile.TemporaryDirectory() as tmp_s:
        tmp = Path(tmp_s)
        workload_research_two_supporting_sources(tmp)
        workload_research_conflicting_sources()
        workload_osint_conflicting_public_info()
        workload_document_analysis(tmp)
        workload_data_computation(tmp)
        workload_coding_validation(tmp)
        workload_security_lab_analysis(tmp)
        workload_tool_based_filesystem(tmp)
    print(f"\n{len(FAILURES)} falha(s)")
    for f in FAILURES:
        print(f"  FAIL: {f}")
    return 1 if FAILURES else 0


if __name__ == "__main__":
    sys.exit(main())

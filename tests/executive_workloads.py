#!/usr/bin/env python3
"""LUNA EXECUTIVE — 10 workloads reais (missão M10 Fase 20), contra o mock LLM
determinístico de tests/e2e/mock_llm.py (mesma infra de tests/e2e_e2e.py —
reutilizada, não duplicada). Sem GPU, sem rede, reprodutível.

Não mede só "resposta correcta" — mede propriedades do Executive: goal
preservado, estado coerente, orçamento de contexto respeitado, completion/
uncertainty honestos, resume correcto."""
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from agent.contracts import Autonomy, TaskState                     # noqa: E402
from agent.executive import plan_progress                            # noqa: E402
from agent.taskmanager import TaskManager                            # noqa: E402
from tests.e2e_e2e import make_cfg, start_mock                       # noqa: E402

FAILURES = []


def check(name, cond, detail=""):
    mark = "PASS" if cond else "FAIL"
    print(f"  [{mark}] {name}" + (f" — {detail}" if detail and not cond else ""))
    if not cond:
        FAILURES.append(f"{name}: {detail}")


def _run(cfg, wd, request, *, context=None):
    tm = TaskManager(cfg)
    task = tm.create(request, working_directory=str(wd), autonomy=Autonomy.STANDARD,
                     context=context or {})
    task = tm.run(task, lambda s, d: True, lambda *a, **k: None)
    return tm, task


def _exec(task):
    return task.context.get("executive", {})


def workload_simple(tmp):
    print("\n== 1/10 SIMPLE: pedido trivial sem sinal de domínio ==")
    wd = tmp / "simple"; wd.mkdir()
    scenario = {"plan": ["1. responde directamente"],
               "actions": [{"done": True, "result": "feito"}]}
    p = start_mock(scenario)
    try:
        cfg = make_cfg(tmp)
        tm, task = _run(cfg, wd, "faz uma coisa qualquer por mim")
        st = _exec(task)
        check("goal preservado verbatim", st.get("goal") == "faz uma coisa qualquer por mim")
        check("ambiguidade marcada, nunca escondida", bool(st.get("open_questions")))
        check("completion nunca COMPLETE com ambiguidade por resolver",
              st.get("completion_state") != "COMPLETE", st.get("completion_state"))
    finally:
        p.terminate()


def workload_coding(tmp):
    print("\n== 2/10 CODING ==")
    wd = tmp / "coding"; wd.mkdir()
    scenario = {"plan": ["1. escreve app.py", "2. testa"],
               "actions": [
                   {"thought": "criar", "tool": "write_file",
                    "args": {"path": "app.py", "content": "def soma(a,b):\n    return a+b\n"}},
                   {"done": True, "result": "app criada"}]}
    p = start_mock(scenario)
    try:
        cfg = make_cfg(tmp)
        tm, task = _run(cfg, wd, "corrige o bug no módulo de login")
        st = _exec(task)
        check("goal KNOWN (sinal textual 'bug')", st.get("goal_confidence") == "KNOWN")
        check("success_criteria de coding", "testes automatizados passam" in st.get("success_criteria", []))
        check("completion COMPLETE", st.get("completion_state") == "COMPLETE", st.get("completion_state"))
        budget = st.get("context_budget", {})
        check("orçamento de contexto respeitado (não excedeu)",
              budget.get("est_tokens", 0) <= budget.get("budget_tokens", 0))
    finally:
        p.terminate()


def workload_research(tmp):
    print("\n== 3/10 RESEARCH ==")
    wd = tmp / "research"; wd.mkdir()
    scenario = {"plan": ["1. investiga"], "actions": [{"done": True, "result": "resumo"}]}
    p = start_mock(scenario)
    try:
        cfg = make_cfg(tmp)
        tm, task = _run(cfg, wd, "pesquisa artigos recentes sobre X")
        st = _exec(task)
        check("goal KNOWN", st.get("goal_confidence") == "KNOWN")
        check("success_criteria menciona fontes",
              any("fontes" in c for c in st.get("success_criteria", [])))
    finally:
        p.terminate()


def workload_document(tmp):
    print("\n== 4/10 DOCUMENT ==")
    wd = tmp / "document"; wd.mkdir()
    scenario = {"plan": ["1. formata"],
               "actions": [{"thought": "escreve", "tool": "write_file",
                            "args": {"path": "relatorio.md", "content": "# Relatório\n"}},
                           {"done": True, "result": "relatório formatado"}]}
    p = start_mock(scenario)
    try:
        cfg = make_cfg(tmp)
        tm, task = _run(cfg, wd, "formata este relatório em markdown")
        st = _exec(task)
        check("goal KNOWN", st.get("goal_confidence") == "KNOWN")
        check("success_criteria de documento",
              any("artefacto existe" in c for c in st.get("success_criteria", [])))
    finally:
        p.terminate()


def workload_data(tmp):
    print("\n== 5/10 DATA ==")
    wd = tmp / "data"; wd.mkdir()
    scenario = {"plan": ["1. analisa"], "actions": [{"done": True, "result": "média calculada"}]}
    p = start_mock(scenario)
    try:
        cfg = make_cfg(tmp)
        tm, task = _run(cfg, wd, "analisa os dados de vendas.csv")
        st = _exec(task)
        check("goal KNOWN", st.get("goal_confidence") == "KNOWN")
        check("success_criteria de dados",
              any("independente" in c for c in st.get("success_criteria", [])))
    finally:
        p.terminate()


def workload_security(tmp):
    print("\n== 6/10 SECURITY (forced cap, lab autorizado) ==")
    wd = tmp / "security"; wd.mkdir()
    scenario = {"plan": ["1. audita"], "actions": [{"done": True, "result": "achado de segurança"}]}
    p = start_mock(scenario)
    try:
        cfg = make_cfg(tmp)
        tm, task = _run(cfg, wd, "audita este projecto", context={"forced_cap": "security"})
        st = _exec(task)
        check("goal KNOWN (forced=True, sem sinal textual necessário)",
              st.get("goal_confidence") == "KNOWN")
        check("completion COMPLETE", st.get("completion_state") == "COMPLETE", st.get("completion_state"))
    finally:
        p.terminate()


def workload_osint(tmp):
    print("\n== 7/10 OSINT (forced cap) ==")
    wd = tmp / "osint"; wd.mkdir()
    scenario = {"plan": ["1. investiga alvo"], "actions": [{"done": True, "result": "achados OSINT"}]}
    p = start_mock(scenario)
    try:
        cfg = make_cfg(tmp)
        tm, task = _run(cfg, wd, "investiga esta empresa", context={"forced_cap": "osint"})
        st = _exec(task)
        check("goal KNOWN (forced)", st.get("goal_confidence") == "KNOWN")
        check("success_criteria de OSINT",
              any("proveniência" in c for c in st.get("success_criteria", [])))
    finally:
        p.terminate()


def workload_long_running(tmp):
    print("\n== 8/10 LONG-RUNNING (vários passos) ==")
    wd = tmp / "long"; wd.mkdir()
    actions = [{"thought": f"passo {i}", "tool": "write_file",
               "args": {"path": f"f{i}.txt", "content": str(i)}} for i in range(5)]
    actions.append({"done": True, "result": "5 ficheiros escritos"})
    scenario = {"plan": [f"{i}. escreve f{i}.txt" for i in range(5)], "actions": actions}
    p = start_mock(scenario)
    try:
        cfg = make_cfg(tmp)
        tm, task = _run(cfg, wd, "corrige o bug e escreve 5 ficheiros de log")
        st = _exec(task)
        prog = plan_progress(task)
        check("pelo menos 5 passos reais", prog["steps_total"] >= 5, str(prog))
        check("goal continua o mesmo pedido original (não deriva)",
              st.get("goal") == "corrige o bug e escreve 5 ficheiros de log")
        check("completion COMPLETE", st.get("completion_state") == "COMPLETE", st.get("completion_state"))
    finally:
        p.terminate()


def workload_interrupted_resumed(tmp):
    print("\n== 9/10 INTERRUPTED/RESUMED (WAITING_CONFIRMATION real, sem crash genérico) ==")
    wd = tmp / "resume"; wd.mkdir()
    (wd / "alvo.txt").write_text("conteúdo")
    # a tentativa QUE PEDE confirmação nunca chega a entrar em task.steps
    # (agent/runtime.py::_execute() só faz append DEPOIS da decisão de
    # confirmação) — por isso o resume pede uma NOVA decisão a next_action(),
    # não repete automaticamente a acção pendente. A mesma acção aparece
    # duas vezes no guião: uma para o pedido inicial, outra para o resume
    # (o mesmo que um LLM real decidiria ao ver que o ficheiro ainda existe).
    delete_action = {"thought": "apagar", "tool": "delete", "args": {"path": "alvo.txt"}}
    scenario = {"plan": ["1. apaga alvo.txt"],
               "actions": [delete_action, delete_action, {"done": True, "result": "ficheiro apagado"}]}
    p = start_mock(scenario)
    try:
        cfg = make_cfg(tmp)
        tm = TaskManager(cfg)
        request = "apaga o ficheiro alvo.txt"
        from agent.runtime import ConfirmationDeferred

        def confirm_deferred(step, decision):
            raise ConfirmationDeferred()

        task = tm.create(request, working_directory=str(wd), autonomy=Autonomy.STANDARD)
        task = tm.run(task, confirm_deferred, lambda *a, **k: None)
        check("interrupção real deixa WAITING_CONFIRMATION, não crash genérico",
              task.status == TaskState.WAITING_CONFIRMATION, task.status.value)
        goal_before = _exec(task).get("goal")
        check("goal já presente antes de qualquer passo de ferramenta",
              goal_before == request, repr(goal_before))

        resumed = tm.resume(task.id, lambda step, decision: True)
        check("resume corre até terminal",
              resumed is not None and resumed.status.terminal, str(resumed.status if resumed else None))
        check("delete só acontece DEPOIS da confirmação (nunca antes)", not (wd / "alvo.txt").exists())
        goal_after = _exec(resumed).get("goal") if resumed else None
        check("goal preservado através do resume (nunca perdido/reinterpretado)",
              goal_before == goal_after == request, f"{goal_before!r} vs {goal_after!r}")
    finally:
        p.terminate()


def workload_conflicting_evidence(tmp):
    print("\n== 10/10 CONFLICTING EVIDENCE (equipa, CRITIC levanta CONTRADICTION) ==")
    wd = tmp / "conflict"; wd.mkdir()
    contradiction = json.dumps([{"message_type": "CONTRADICTION",
                                 "content": "achado do SPECIALIST contradiz a política declarada",
                                 "confidence": 0.5, "target_role": "SPECIALIST"}])
    scenario = {"plan": ["1. audita"],
               "actions": [{"done": True, "result": "achado de segurança"}],
               "chat_reply": contradiction}
    p = start_mock(scenario)
    try:
        cfg = make_cfg(tmp)
        tm, task = _run(cfg, wd, "audita este projecto",
                        context={"forced_cap": "security", "team_mode": 1, "team_force": 1})
        st = _exec(task)
        conflicts = task.context.get("team", {}).get("conflicts", [])
        check("CONTRADICTION virou conflito real", len(conflicts) >= 1, str(conflicts))
        check("sem VERIFIER na equipa, conflito fica OPEN (nunca resolvido por consenso)",
              conflicts and conflicts[0]["status"] == "OPEN", str(conflicts))
        check("uncertainty reflecte o conflito (CONFLICTING)",
              st.get("uncertainty") == "CONFLICTING", st.get("uncertainty"))
        check("completion nunca COMPLETE em silêncio com evidência conflituante",
              st.get("completion_state") != "COMPLETE", st.get("completion_state"))
    finally:
        p.terminate()


def main():
    with tempfile.TemporaryDirectory(prefix="ai-exec-workloads-") as td:
        tmp = Path(td)
        workload_simple(tmp)
        workload_coding(tmp)
        workload_research(tmp)
        workload_document(tmp)
        workload_data(tmp)
        workload_security(tmp)
        workload_osint(tmp)
        workload_long_running(tmp)
        workload_interrupted_resumed(tmp)
        workload_conflicting_evidence(tmp)
    print("\n" + "=" * 60)
    if FAILURES:
        print(f"EXECUTIVE WORKLOADS: {len(FAILURES)} FALHAS")
        for f in FAILURES:
            print(" -", f)
        return 1
    print("EXECUTIVE WORKLOADS: TODOS OS 10 CENÁRIOS PASSARAM")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

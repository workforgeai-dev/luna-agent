#!/usr/bin/env python3
"""LUNA PROCEDURAL SKILL SYSTEM — workloads reais (missão M15 Fase 27/28).

Workloads 1/2 correm o TaskManager REAL (mock LLM, mesma infra de
tests/e2e_e2e.py) contra o Qdrant REAL (`ai_skills`, sem monkeypatch de
build_skill_registry) — confirma que a criação/reforço acontece pelo fio de
PRODUÇÃO (runtime.py::run() -> skill_governance.py::consider_skill_outcome()),
nunca por uma chamada directa de teste. agent.runtime.build_memory_store É
monkeypatched para um FakeMemoryStore, para isolar o efeito desta corrida à
colecção `ai_skills` (memória não é o alvo aqui).

Workloads 3-10 chamam as MESMAS funções de produção
(skill_candidate_from_task/evaluate_skill_candidate/apply_skill_decision/
recommend_skill) directamente sobre uma Task construída à mão, contra o
MESMO SkillRegistry real — reproduzir cada domínio via mock LLM completo
seria desproporcionado para o que está a ser demonstrado (mesma disciplina
de tests/memory_governance_workloads.py, secção 4/6/7/8/9/10 desse
ficheiro faz a mesma escolha).

Cada workload usa um project_id próprio (`m15-wl-*`) e a colecção é purgada
NO INÍCIO e NO FIM para esses project_ids — idempotente, não deixa lixo no
Qdrant real do utilizador."""
import sys
import tempfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from agent.config import AgentConfig                                       # noqa: E402
from agent.contracts import Step, StepStatus, Task, TaskState              # noqa: E402
from agent.epistemic import register_claim, register_evidence              # noqa: E402
from agent.routing import Route                                            # noqa: E402
from agent.skills import build_skill_registry                              # noqa: E402
from agent.skill_governance import (                                        # noqa: E402
    apply_skill_decision, consider_skill_outcome, evaluate_skill_candidate,
    recommend_skill, skill_candidate_from_task,
)
from agent.taskmanager import TaskManager                                  # noqa: E402
from tests.e2e_e2e import make_cfg, start_mock                             # noqa: E402
from tests.test_memory_governance import FakeMemoryStore                   # noqa: E402

FAILURES = []
PROJECT_IDS = [f"m15-wl-{d}" for d in
              ("coding", "research", "docs", "data", "security", "proj-a", "proj-b",
               "candidate-only", "rejected", "learning")]


def check(name, cond, detail=""):
    mark = "PASS" if cond else "FAIL"
    print(f"  [{mark}] {name}" + (f" — {detail}" if detail and not cond else ""))
    if not cond:
        FAILURES.append(f"{name}: {detail}")


def real_registry():
    return build_skill_registry(AgentConfig())


def purge_all(reg):
    for pid in PROJECT_IDS:
        reg.purge(pid)


def route_for(intent):
    return Route(intent=intent, capabilities=[intent])


def validated_task(request, project, *, steps, checks, status=TaskState.COMPLETED,
                   verdict="PASS"):
    t = Task(request=request, working_directory="/tmp")
    t.project = project
    t.status = status
    t.steps = steps
    t.validation = {"verdict": verdict, "checks": checks}
    t.context = {}
    return t


def workload_1_coding_first_completion(tmp):
    print("\n== 1/10 CODING: primeira conclusão validada -> CANDIDATE (fio de produção real) ==")
    wd = tmp / "w1"; wd.mkdir()
    scenario = {"plan": ["1. escreve app.py", "2. escreve teste", "3. compila"],
               "actions": [
                   {"thought": "criar app", "tool": "write_file",
                    "args": {"path": "app.py", "content": "def soma(a, b):\n    return a + b\n"}},
                   {"thought": "criar teste", "tool": "write_file",
                    "args": {"path": "test_app.py",
                             "content": "from app import soma\n\ndef test_soma():\n"
                                       "    assert soma(2, 3) == 5\n"}},
                   {"thought": "compilar", "tool": "run",
                    "args": {"command": "python3 -m py_compile app.py test_app.py"}},
                   {"done": True, "result": "aplicação criada e compilada"},
               ]}
    p = start_mock(scenario)
    reg = real_registry()
    try:
        cfg = make_cfg(tmp)
        tm = TaskManager(cfg)
        task = tm.create("cria uma função soma em Python e testa-a",
                         working_directory=str(wd), context={})
        with mock.patch("agent.runtime.build_memory_store", return_value=FakeMemoryStore()):
            task = tm.run(task, lambda s, d: True, lambda *a, **k: None)
        check("task COMPLETED", task.status == TaskState.COMPLETED, task.status.value)
        rows = reg.list(task.project, status="CANDIDATE")
        check("skill CANDIDATE criada pelo fio de produção", len(rows) == 1, len(rows))
        return task.project, rows[0]["skill_id"] if rows else None
    finally:
        p.terminate()


def workload_2_coding_reinforced_to_active(tmp, project_id, skill_id):
    print("\n== 2/10 CODING: mesmo pedido reutilizado -> REINFORCE -> ACTIVE ==")
    if skill_id is None:
        check("workload 2 saltada (workload 1 falhou)", False)
        return
    wd = tmp / "w2"; wd.mkdir()
    scenario = {"plan": ["1. escreve app.py", "2. escreve teste", "3. compila"],
               "actions": [
                   {"thought": "criar app", "tool": "write_file",
                    "args": {"path": "app.py", "content": "def soma(a, b):\n    return a + b\n"}},
                   {"thought": "criar teste", "tool": "write_file",
                    "args": {"path": "test_app.py",
                             "content": "from app import soma\n\ndef test_soma():\n"
                                       "    assert soma(2, 3) == 5\n"}},
                   {"thought": "compilar", "tool": "run",
                    "args": {"command": "python3 -m py_compile app.py test_app.py"}},
                   {"done": True, "result": "aplicação criada e compilada"},
               ]}
    p = start_mock(scenario)
    reg = real_registry()
    try:
        cfg = make_cfg(tmp)
        tm = TaskManager(cfg)
        # project_id forçado ao MESMO da workload 1 (working_directory é
        # diferente, default_project_id() derivaria outro) — _plan() usa
        # `task.project or default_project_id(...)`, e task.project já não
        # está vazio, por isso a derivação automática nunca corre.
        task = tm.create("cria uma função soma em Python e testa-a",
                         working_directory=str(wd), context={})
        task.project = project_id
        with mock.patch("agent.runtime.build_memory_store", return_value=FakeMemoryStore()):
            task = tm.run(task, lambda s, d: True, lambda *a, **k: None)
        got = reg.inspect(skill_id, project_id=project_id)
        check("skill reforçada (success_count >= 2)",
             got is not None and got.get("success_count", 0) >= 2,
             got.get("success_count") if got else None)
        check("skill promovida a ACTIVE", got is not None and got.get("status") == "ACTIVE",
             got.get("status") if got else None)
    finally:
        p.terminate()


def workload_3_research_strong_evidence_to_active():
    print("\n== 3/10 RESEARCH: claim epistémica forte (2 fontes PRIMARY_SOURCE) -> ACTIVE ==")
    reg = real_registry()
    project = "m15-wl-research"
    route = route_for("RESEARCH")
    skill_id = None
    for i in range(2):
        t = validated_task("pesquisa qual é a versão estável do runtime local", project,
                           steps=[Step(n=1, description="pesquisa fontes oficiais",
                                      tool="web_search", status=StepStatus.DONE)],
                           checks=[{"check": "passos sem falha", "level": "execution", "ok": True}])
        ev1 = register_evidence(t, type="RAG_RESULT", source="doc1", source_quality="PRIMARY_SOURCE")
        ev2 = register_evidence(t, type="RAG_RESULT", source="doc2", source_quality="PRIMARY_SOURCE")
        register_claim(t, subject=t.request, value="2.0", evidence_ids=[ev1["id"], ev2["id"]])
        out = consider_skill_outcome(t, reg, route=route)
        if i == 0:
            check("candidato de pesquisa criado via claim epistémica (sem check de conteúdo)",
                 out is not None and out.get("status") == "CANDIDATE")
            skill_id = out.get("skill_id") if out else None
        else:
            check("2ª reutilização válida promove a ACTIVE",
                 out is not None and out.get("status") == "ACTIVE",
                 out.get("status") if out else None)


def workload_4_docs_with_media_check_to_active():
    print("\n== 4/10 DOCS: check de conteúdo tipo media -> CANDIDATE -> ACTIVE ==")
    reg = real_registry()
    project = "m15-wl-docs"
    route = route_for("DOCS")
    skill_id = None
    for i in range(2):
        t = validated_task("gera um relatório PDF resumindo os logs da semana", project,
                           steps=[Step(n=1, description="extrai secções relevantes",
                                      tool="read_file", status=StepStatus.DONE),
                                 Step(n=2, description="escreve relatório", tool="write_file",
                                     status=StepStatus.DONE)],
                           checks=[{"check": "media produzido: relatorio.pdf", "level": "content",
                                    "ok": True}])
        out = consider_skill_outcome(t, reg, route=route)
        if i == 0:
            check("candidato DOCS criado", out is not None and out.get("status") == "CANDIDATE")
            skill_id = out.get("skill_id") if out else None
        else:
            check("DOCS promovido a ACTIVE", out is not None and out.get("status") == "ACTIVE",
                 out.get("status") if out else None)


def workload_5_data_pipeline_to_active():
    print("\n== 5/10 DATA: pipeline validado por pytest -> CANDIDATE -> ACTIVE ==")
    reg = real_registry()
    project = "m15-wl-data"
    route = route_for("DATA")
    for i in range(2):
        t = validated_task("normaliza o CSV de vendas e valida os totais", project,
                           steps=[Step(n=1, description="escreve script de normalização",
                                      tool="write_file", status=StepStatus.DONE),
                                 Step(n=2, description="corre verificação numérica",
                                     tool="run", status=StepStatus.DONE)],
                           checks=[{"check": "pytest", "level": "content", "ok": True}])
        out = consider_skill_outcome(t, reg, route=route)
        if i == 1:
            check("DATA promovido a ACTIVE", out is not None and out.get("status") == "ACTIVE",
                 out.get("status") if out else None)


def workload_6_security_lab_to_active():
    print("\n== 6/10 SECURITY (lab): procedimento de hardening validado -> ACTIVE ==")
    reg = real_registry()
    project = "m15-wl-security"
    route = route_for("SECURITY")
    for i in range(2):
        t = validated_task("audita permissões do serviço e corrige o ficheiro exposto", project,
                           steps=[Step(n=1, description="lista permissões", tool="run",
                                      status=StepStatus.DONE),
                                 Step(n=2, description="corrige ficheiro exposto",
                                     tool="write_file", status=StepStatus.DONE)],
                           checks=[{"check": "pytest", "level": "content", "ok": True}])
        out = consider_skill_outcome(t, reg, route=route)
        if i == 1:
            check("SECURITY promovido a ACTIVE", out is not None and out.get("status") == "ACTIVE",
                 out.get("status") if out else None)


def workload_7_project_specific_isolation():
    print("\n== 7/10 project-specific: mesmo pedido, projectos DIFERENTES nunca se cruzam ==")
    reg = real_registry()
    route = route_for("CODING")
    request = "corrige o teste que falha no módulo de facturação"

    def run_once(project):
        t = validated_task(request, project,
                           steps=[Step(n=1, description="corrige asserção", tool="write_file",
                                      status=StepStatus.DONE)],
                           checks=[{"check": "pytest", "level": "content", "ok": True}])
        return consider_skill_outcome(t, reg, route=route)

    out_a = run_once("m15-wl-proj-a")
    out_b = run_once("m15-wl-proj-b")
    check("skill de proj-a criada", out_a is not None and out_a.get("project_id") == "m15-wl-proj-a")
    check("skill de proj-b criada SEPARADAMENTE (não reforçou a de proj-a)",
         out_b is not None and out_b.get("project_id") == "m15-wl-proj-b"
         and out_b.get("success_count") == 1)
    check("list(proj-a) não inclui skill de proj-b",
         all(r.get("project_id") == "m15-wl-proj-a" for r in reg.list("m15-wl-proj-a")))


def workload_8_stays_candidate_without_reuse():
    print("\n== 8/10 fica CANDIDATE: validada uma vez, nunca reutilizada ==")
    reg = real_registry()
    project = "m15-wl-candidate-only"
    route = route_for("CODING")
    t = validated_task("corrige typo isolado no README de um script", project,
                       steps=[Step(n=1, description="corrige typo", tool="write_file",
                                  status=StepStatus.DONE)],
                       checks=[{"check": "pytest", "level": "content", "ok": True}])
    out = consider_skill_outcome(t, reg, route=route)
    check("candidato criado", out is not None)
    check("status fica CANDIDATE (nunca ACTIVE de uma única ocorrência — Fase 5)",
         out is not None and out.get("status") == "CANDIDATE",
         out.get("status") if out else None)


def workload_9_rejected_insufficient_evidence():
    print("\n== 9/10 rejeitado: evidência insuficiente (claim fraca, sem check de conteúdo) ==")
    from agent.epistemic import claim_from_llm
    project = "m15-wl-rejected"
    t = validated_task("qual destas duas fontes está certa sobre a versão do runtime?", project,
                       steps=[Step(n=1, description="lê fontes", tool="web_search",
                                  status=StepStatus.DONE)],
                       checks=[{"check": "passos sem falha", "level": "execution", "ok": True}])
    claim_from_llm(t, subject=t.request, value="talvez 2.0", basis="INFERRED")
    s = skill_candidate_from_task(t, route=route_for("RESEARCH"))
    check("nenhum candidato nasce de evidência insuficiente (INFERENCE, sem check de conteúdo)",
         s is None, s)


def workload_10_real_learning_loop():
    print("\n== 10/10 LOOP DE APRENDIZAGEM REAL (Fase 28): 3 tasks, a 3ª beneficia das 2 primeiras ==")
    reg = real_registry()
    project = "m15-wl-learning"
    route = route_for("CODING")
    request = "corrige o parser que rebenta com datas em formato ISO"
    steps = [Step(n=1, description="corrige normalização de datas", tool="write_file",
                 status=StepStatus.DONE), Step(n=2, description="corre suite", tool="run",
                 status=StepStatus.DONE)]
    checks = [{"check": "pytest", "level": "content", "ok": True}]

    task1 = Task(request=request, working_directory="/tmp", project=project)
    before = recommend_skill(task1, reg, route=route)
    check("ANTES de qualquer execução: nenhuma skill ACTIVE para recomendar",
         before is None, before)

    t1 = validated_task(request, project, steps=steps, checks=checks)
    consider_skill_outcome(t1, reg, route=route)
    t2 = validated_task(request, project, steps=steps, checks=checks)
    consider_skill_outcome(t2, reg, route=route)

    task3 = Task(request=request, working_directory="/tmp", project=project)
    after = recommend_skill(task3, reg, route=route)
    check("DEPOIS de 2 reutilizações validadas: task3 recebe o procedimento ANTES de executar",
         after is not None and after.get("status") == "ACTIVE", after)
    if after:
        check("o procedimento recomendado é o mesmo das tasks 1/2 (não inventado)",
             after.get("procedure") == extract_procedure_of(t1))


def extract_procedure_of(task):
    from agent.skill_governance import extract_procedure
    return extract_procedure(task)


def main():
    reg = real_registry()
    print(f"Qdrant real: {reg.health()}")
    purge_all(reg)
    with tempfile.TemporaryDirectory() as tmp_s:
        tmp = Path(tmp_s)
        project_1, skill_id_1 = workload_1_coding_first_completion(tmp)
        workload_2_coding_reinforced_to_active(tmp, project_1, skill_id_1)
    workload_3_research_strong_evidence_to_active()
    workload_4_docs_with_media_check_to_active()
    workload_5_data_pipeline_to_active()
    workload_6_security_lab_to_active()
    workload_7_project_specific_isolation()
    workload_8_stays_candidate_without_reuse()
    workload_9_rejected_insufficient_evidence()
    workload_10_real_learning_loop()
    purge_all(reg)
    if project_1:
        reg.purge(project_1)   # id derivado de default_project_id(wd), fora de PROJECT_IDS
    print(f"\n{'='*60}")
    if FAILURES:
        print(f"FALHAS ({len(FAILURES)}):")
        for f in FAILURES:
            print(f"  - {f}")
        sys.exit(1)
    print("TODOS OS WORKLOADS PASSARAM")


if __name__ == "__main__":
    main()

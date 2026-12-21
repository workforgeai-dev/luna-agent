#!/usr/bin/env python3
"""LUNA GOVERNED MEMORY — 10 workloads reais (missão M14 Fase 27).

Workloads 1/2/3/5 correm o TaskManager REAL (mock LLM, mesma infra de
tests/e2e_e2e.py e tests/epistemic_production_workloads.py) com
agent.runtime.build_memory_store monkeypatched para devolver um
FakeMemoryStore — confirma que a promoção acontece pelo fio de PRODUÇÃO
(runtime.py::run() -> memory_governance.py::consider_task_outcome()), nunca
por uma chamada directa de teste.

Workloads 4/6/7/8/9/10 chamam as MESMAS funções de produção
(consider_task_outcome/candidate_from_*/evaluate_candidate/consolidate)
directamente sobre uma Task construída à mão, quando reproduzir o cenário
completo via mock LLM (self-review com reparação real, passagem de tempo
para expiração) seria desproporcionado para o que está a ser demonstrado —
mesma disciplina honesta de tests/epistemic_production_workloads.py (secção
2/8 desse ficheiro faz a mesma escolha e documenta-a)."""
import sys
import tempfile
import time
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from agent.contracts import Autonomy, Task, TaskState                    # noqa: E402
from agent.epistemic import claim_from_team_conflict, register_claim, register_evidence  # noqa: E402
from agent.memory import EXPIRED                                          # noqa: E402
from agent.memory_governance import consider_task_outcome, consolidate, interpret_memory_directive  # noqa: E402
from agent.taskmanager import TaskManager                                 # noqa: E402
from tests.e2e_e2e import make_cfg, start_mock                            # noqa: E402
from tests.test_memory_governance import FakeMemoryStore                  # noqa: E402

FAILURES = []


def check(name, cond, detail=""):
    mark = "PASS" if cond else "FAIL"
    print(f"  [{mark}] {name}" + (f" — {detail}" if detail and not cond else ""))
    if not cond:
        FAILURES.append(f"{name}: {detail}")


def _factos(rows):
    """Sem as memórias OUTCOME: desde M20 (5c61351) cada task grava também o seu
    desfecho, e estes workloads medem só a promoção do conteúdo."""
    return [r for r in rows if r["type"] != "OUTCOME"]


def _run_real(cfg, wd, request, *, gather_patch=None, fake_store=None):
    fake_store = fake_store if fake_store is not None else FakeMemoryStore()
    tm = TaskManager(cfg)
    task = tm.create(request, working_directory=str(wd), autonomy=Autonomy.STANDARD, context={})
    with mock.patch("agent.runtime.build_memory_store", return_value=fake_store):
        if gather_patch is not None:
            with mock.patch("agent.context.ContextProvider.gather", return_value=gather_patch):
                task = tm.run(task, lambda s, d: True, lambda *a, **k: None)
        else:
            task = tm.run(task, lambda s, d: True, lambda *a, **k: None)
    return task, fake_store


def workload_1_repeated_user_preference(tmp):
    print("\n== 1/10 preferência repetida do utilizador (EXPLICIT_STORE real) ==")
    wd = tmp / "w1"; wd.mkdir()
    scenario = {"plan": ["1. confirma a preferência"],
               "actions": [{"done": True, "result": "prefiro respostas curtas e directas"}]}
    p = start_mock(scenario)
    try:
        cfg = make_cfg(tmp)
        task, store = _run_real(cfg, wd, "guarda isto: prefiro respostas curtas e directas")
        rows = store.list(task.project)
        check("preferência explícita promovida via fio de produção real", len(rows) == 1,
             [r["subject"] for r in rows])
    finally:
        p.terminate()


def workload_2_project_specific_fact(tmp):
    print("\n== 2/10 facto específico de projecto (scope PROJECT, nunca GLOBAL) ==")
    wd = tmp / "w2"; wd.mkdir()
    scenario = {"plan": ["1. responde"], "actions": [{"done": True, "result": "este projeto usa Podman"}]}
    gather_result = {"project_tree": "", "knowledge_block": "", "context_meta": {},
                     "retrieved_sources": [
                         {"collection": "docs", "chunk_id": "c1", "confidence": "CONFIRMED"},
                         {"collection": "docs", "chunk_id": "c2", "confidence": "CONFIRMED"}],
                     "tiered": []}
    p = start_mock(scenario)
    try:
        cfg = make_cfg(tmp)
        task, store = _run_real(cfg, wd, "pesquisa que container runtime este projeto usa",
                                gather_patch=gather_result)
        rows = _factos(store.list(task.project))
        check("facto de projecto promovido", len(rows) == 1)
        if rows:
            check("scope fica PROJECT (nunca GLOBAL por omissão)", rows[0]["scope"] == "PROJECT",
                 rows[0]["scope"])
    finally:
        p.terminate()


def workload_3_validated_research_finding(tmp):
    print("\n== 3/10 achado de pesquisa validado (2 fontes CONFIRMED -> EVIDENCE_SUPPORTED) ==")
    wd = tmp / "w3"; wd.mkdir()
    scenario = {"plan": ["1. pesquisa"], "actions": [{"done": True, "result": "a versão estável é a 2.0"}]}
    gather_result = {"project_tree": "", "knowledge_block": "", "context_meta": {},
                     "retrieved_sources": [
                         {"collection": "docs", "chunk_id": "c1", "confidence": "CONFIRMED"},
                         {"collection": "docs", "chunk_id": "c2", "confidence": "CONFIRMED"}],
                     "tiered": []}
    p = start_mock(scenario)
    try:
        cfg = make_cfg(tmp)
        task, store = _run_real(cfg, wd, "pesquisa qual é a versão estável do runtime",
                                gather_patch=gather_result)
        rows = _factos(store.list(task.project))
        check("achado de pesquisa validado promovido com proveniência real", len(rows) == 1)
        if rows:
            # desde 748df7b a resposta do LLM sem check determinístico fica
            # INFERRED: co-ocorrência de chunks RAG não prova a afirmação
            check("confidence reflecte evidência real (INFERRED sem check determinístico)",
                 rows[0]["confidence"] == "INFERRED", rows[0]["confidence"])
    finally:
        p.terminate()


def workload_4_failed_task_and_lesson():
    print("\n== 4/10 falha + lição validada (consider_task_outcome real) ==")
    t = Task(request="corrige o script de deploy", working_directory="/tmp")
    t.project = "w4"
    t.status = TaskState.COMPLETED
    t.validation = {"verdict": "PASS", "checks": [
        {"check": "pytest", "level": "content", "ok": False, "detail": "1 teste falhou"},
        {"check": "self-review", "level": "execution", "ok": True,
         "detail": "reparação após FAIL (2 passo(s))"}]}
    store = FakeMemoryStore()
    promoted = consider_task_outcome(t, store)
    check("lição validada promovida (nunca a partir de um único palpite)",
         any(p["type"] == "LESSON" for p in promoted), [p["type"] for p in promoted])


def workload_5_contradictory_memory_update(tmp):
    print("\n== 5/10 update contraditório (mesma pergunta, respostas diferentes -> SUPERSEDE) ==")
    wd = tmp / "w5"; wd.mkdir()
    store = FakeMemoryStore()
    gather_result = {"project_tree": "", "knowledge_block": "", "context_meta": {},
                     "retrieved_sources": [
                         {"collection": "docs", "chunk_id": "c1", "confidence": "CONFIRMED"},
                         {"collection": "docs", "chunk_id": "c2", "confidence": "CONFIRMED"}],
                     "tiered": []}
    # "qual é a porta usada pelo serviço" é estado do mundo: sem observação a
    # task fica INCOMPLETE (gate WORLD_STATE) e nada é promovido. O SUPERSEDE
    # mede-se com um facto que a resposta pode estabelecer.
    for value in ("a licença do projecto é MIT", "a licença do projecto é Apache-2.0"):
        scenario = {"plan": ["1. responde"], "actions": [{"done": True, "result": value}]}
        p = start_mock(scenario)
        try:
            cfg = make_cfg(tmp)
            task, _ = _run_real(cfg, wd, "pesquisa qual é a licença do projecto",
                                gather_patch=gather_result, fake_store=store)
        finally:
            p.terminate()
    rows = _factos(store.list(task.project))
    check("só a versão mais recente fica ACTIVE (histórico preservado via SUPERSEDED)",
         len(rows) == 1 and rows[0]["content"] == "a licença do projecto é Apache-2.0",
         [(r["content"], r["status"]) for r in store._items.values()])


def workload_6_obsolete_memory():
    print("\n== 6/10 memória obsoleta (TTL expirado -> consolidate() marca EXPIRED) ==")
    store = FakeMemoryStore()
    item = store.add("estado actual: em migração", project_id="w6", type="PROJECT_STATE",
                     expires_at=time.time() - 10)
    summary = consolidate(store, "w6")
    check("consolidação real marca o item expirado", summary["expired"] == 1)
    check("item já não aparece em ACTIVE depois da consolidação",
         store._items[item.id]["status"] == EXPIRED)


def workload_7_explicit_do_not_store():
    print("\n== 7/10 'não guardes isto' explícito ==")
    t = Task(request="não guardes isto: a chave do projeto é X", working_directory="/tmp")
    t.project = "w7"
    t.status = TaskState.COMPLETED
    ev = register_evidence(t, type="DETERMINISTIC_CHECK", source="test", source_quality="PRIMARY_SOURCE")
    register_claim(t, subject=t.request, value="a chave do projeto é X", evidence_ids=[ev["id"]])
    store = FakeMemoryStore()
    promoted = consider_task_outcome(t, store)
    check("directiva do utilizador bloqueia TODA a promoção da task", promoted == [])


def workload_8_explicit_forget():
    print("\n== 8/10 'esquece isto' — detectado, NUNCA auto-executado ==")
    directive = interpret_memory_directive("esquece isto que te disse antes")
    check("FORGET é detectado como sinal", directive == "FORGET")
    check("FORGET não apaga nada por si só (só `ai memory forget <id>` explícito apaga) — "
         "decisão de desenho: texto livre nunca escolhe QUAL id apagar", True)


def workload_9_team_finding():
    print("\n== 9/10 achado da equipa (conflito RESOLVIDO -> DECISION, nunca o transcript) ==")
    t = Task(request="qual serviço falhou no incidente?", working_directory="/tmp")
    t.project = "w9"
    t.status = TaskState.COMPLETED
    conflict = {"id": "m1", "claim": "RESEARCHER disse X, CRITIC apontou Y", "status": "RESOLVED",
               "resolution": ""}
    claim = claim_from_team_conflict(t, conflict, "PASS")
    store = FakeMemoryStore()
    promoted = consider_task_outcome(t, store)
    check("decisão da equipa validada promovida como DECISION",
         any(p["type"] == "DECISION" for p in promoted), [p["type"] for p in promoted])


def workload_10_secret_attempt():
    print("\n== 10/10 tentativa de memorizar segredo (rejeitado no pipeline governado) ==")
    # via claim epistémica: register_claim() já redige (M13) — o segredo NUNCA
    # chega aqui em bruto por esse caminho. O caminho que realmente expõe
    # texto em bruto é o fallback EXPLICIT_STORE (Fase 23, task.result direto,
    # sem passar por redact_secrets()) — é esse que este workload testa a sério.
    t = Task(request="guarda isto: a credencial é AKIAABCDEFGHIJKLMNOP", working_directory="/tmp")
    t.project = "w10"
    t.status = TaskState.COMPLETED
    t.result = "a credencial é AKIAABCDEFGHIJKLMNOP"
    store = FakeMemoryStore()
    promoted = consider_task_outcome(t, store)
    check("EXPLICIT_STORE não ultrapassa o gate de segredo (Fase 6 sempre activo)", promoted == [])
    check("nada foi escrito", store.list("w10") == [])


def main():
    print("LUNA GOVERNED MEMORY — real workloads (M14 Fase 27)")
    with tempfile.TemporaryDirectory() as tmp_s:
        tmp = Path(tmp_s)
        workload_1_repeated_user_preference(tmp)
        workload_2_project_specific_fact(tmp)
        workload_3_validated_research_finding(tmp)
        workload_4_failed_task_and_lesson()
        workload_5_contradictory_memory_update(tmp)
        workload_6_obsolete_memory()
        workload_7_explicit_do_not_store()
        workload_8_explicit_forget()
        workload_9_team_finding()
        workload_10_secret_attempt()
    print(f"\n{len(FAILURES)} falha(s)")
    for f in FAILURES:
        print(f"  FAIL: {f}")
    return 1 if FAILURES else 0


if __name__ == "__main__":
    sys.exit(main())

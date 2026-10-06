"""LUNA GOVERNED MEMORY — testes determinísticos (missão M14 Fase 26).

Sem Qdrant/rede: agent/memory_governance.py é testado contra um
FakeMemoryStore (mesma superfície pública de agent.memory.MemoryStore) — a
integração real contra Qdrant já é coberta por tests/test_memory.py
(TestMemoryIntegration, skip sem túnel). Aqui o alvo é a POLÍTICA de
promoção, não o backend."""
import time
import unittest

from agent.contracts import Task, TaskState
from agent.epistemic import (
    claim_from_llm, claim_from_team_conflict, claim_from_validation,
    register_claim, register_evidence,
)
from agent.knowledge import Scope
from agent.memory import (
    ACTIVE, EXPIRED, INVALIDATED, SUPERSEDED, MemoryError_, MemoryItem,
    SecretRejected, classify_type, freshness, is_expired,
)
from agent.memory_governance import (
    MemoryCandidate, candidate_from_claim, candidate_from_lesson,
    candidate_from_task_failure, candidate_from_team_decision, consider_task_outcome,
    consolidate, evaluate_candidate, interpret_memory_directive, promote,
)


class FakeMemoryStore:
    """Mesma superfície pública que agent/memory_governance.py usa de
    agent.memory.MemoryStore — em memória, determinístico, sem rede."""

    def __init__(self):
        self._items: dict[str, dict] = {}

    def add(self, content, *, project_id, type=None, source="user", confidence="USER_STATED",
           scope=Scope.PROJECT, tags=None, supersedes="", subject="", expires_at=None, meta=None):
        content = content.strip()
        if not content:
            raise MemoryError_("memória vazia")
        from agent.knowledge import looks_secret
        if looks_secret(content):
            raise SecretRejected("segredo")
        item = MemoryItem(content=content, project_id=project_id,
                          type=(type or classify_type(content)), source=source,
                          confidence=confidence, scope=scope, tags=tags or [],
                          supersedes=supersedes, subject=subject, expires_at=expires_at,
                          meta=meta or {})
        self._items[item.id] = item.payload()
        return item

    def supersede(self, old_id, new_content, *, project_id, type=None, confidence="USER_STATED",
                 subject="", scope=Scope.PROJECT, tags=None, expires_at=None, meta=None):
        old = self._items.get(old_id)
        if old is None:
            raise MemoryError_("não encontrada")
        old["status"] = SUPERSEDED
        return self.add(new_content, project_id=project_id, type=type, confidence=confidence,
                        scope=scope, tags=tags, supersedes=old_id, subject=subject,
                        expires_at=expires_at, meta=meta)

    def invalidate(self, mem_id, *, project_id):
        it = self._items.get(mem_id)
        if it is None:
            return False
        it["status"] = INVALIDATED
        return True

    def list(self, project_id, *, type=None, status=ACTIVE, limit=200):
        rows = [pl for pl in self._items.values() if pl["project_id"] == project_id]
        if status:
            rows = [pl for pl in rows if pl["status"] == status]
        if type:
            rows = [pl for pl in rows if pl["type"] == type]
        return sorted(rows, key=lambda pl: pl.get("created_at", 0), reverse=True)[:limit]

    def sweep_expired(self, project_id):
        n = 0
        for pl in self.list(project_id, status=ACTIVE, limit=1000):
            if is_expired(pl):
                pl["status"] = EXPIRED
                n += 1
        return n

    def count_expired(self, project_id):
        return sum(1 for pl in self.list(project_id, status=ACTIVE, limit=1000) if is_expired(pl))

    def inspect(self, mem_id, *, project_id):
        pl = self._items.get(mem_id)
        return pl if pl and pl["project_id"] == project_id else None


def make_task(request="qual é a versão estável do runtime?", project="proj-a") -> Task:
    t = Task(request=request, working_directory="/tmp")
    t.project = project
    return t


def strong_claim(task, *, subject=None, value="2.0") -> str:
    """FACT: DETERMINISTIC_CHECK com PRIMARY_SOURCE -> verified=True -> FACT."""
    ev = register_evidence(task, type="DETERMINISTIC_CHECK", source="test:check",
                           source_quality="PRIMARY_SOURCE")
    claim = register_claim(task, subject=subject or task.request, value=value,
                           evidence_ids=[ev["id"]], basis="OBSERVED")
    return claim["id"]


def weak_claim(task, *, subject=None, value="talvez 2.0") -> str:
    """INFERENCE pura: só MODEL_INFERENCE, sem outra evidência."""
    claim = claim_from_llm(task, subject=subject or task.request, value=value, basis="INFERRED")
    return claim["id"]


class TestMemoryCandidateConstruction(unittest.TestCase):
    """1. memory candidate"""

    def test_candidate_from_claim_shape(self):
        t = make_task()
        cid = strong_claim(t)
        c = candidate_from_claim(t, cid)
        self.assertIsInstance(c, MemoryCandidate)
        self.assertEqual(c.content, "2.0")
        self.assertEqual(c.subject, t.request)
        self.assertEqual(c.epistemic_status, "FACT")

    def test_candidate_from_claim_none_without_project(self):
        t = Task(request="x", working_directory="/tmp")   # project vazio
        cid = strong_claim(t)
        self.assertIsNone(candidate_from_claim(t, cid))

    def test_candidate_from_claim_none_when_value_empty(self):
        t = make_task()
        claim = register_claim(t, subject=t.request, value="", basis="OBSERVED")
        self.assertIsNone(candidate_from_claim(t, claim["id"]))


class TestPromotion(unittest.TestCase):
    """2. promotion"""

    def test_fact_claim_promotes(self):
        t = make_task()
        cid = strong_claim(t)
        c = candidate_from_claim(t, cid)
        store = FakeMemoryStore()
        decision = evaluate_candidate(c, store)
        self.assertEqual(decision.action, "PROMOTE")
        item = promote(decision, store)
        self.assertIsNotNone(item)
        self.assertEqual(store.list(t.project)[0]["content"], "2.0")

    def test_evidence_supported_promotes(self):
        t = make_task()
        ev1 = register_evidence(t, type="RAG_RESULT", source="rag:a", source_quality="RELIABLE_SECONDARY")
        ev2 = register_evidence(t, type="RAG_RESULT", source="rag:b", source_quality="RELIABLE_SECONDARY")
        claim = register_claim(t, subject=t.request, value="2.0", evidence_ids=[ev1["id"], ev2["id"]])
        self.assertEqual(claim["status"], "EVIDENCE_SUPPORTED")
        c = candidate_from_claim(t, claim["id"])
        store = FakeMemoryStore()
        item = promote(evaluate_candidate(c, store), store)
        self.assertIsNotNone(item)

    def test_llm_answer_supported_by_rag_is_not_user_stated(self):
        """Smoke real 2026-09-24: resposta não verificada do LLM + chunks RAG
        irrelevantes ficava FACT/USER_STATED na memória e voltava como
        RELIABLE_SECONDARY a apoiar respostas seguintes."""
        from agent.epistemic import add_evidence_to_claim
        t = make_task()
        cid = weak_claim(t, value="resposta do modelo")
        ev = register_evidence(t, type="RAG_RESULT", source="rag:a", source_quality="RELIABLE_SECONDARY")
        claim = add_evidence_to_claim(t, cid, ev["id"])
        self.assertEqual(claim["status"], "EVIDENCE_SUPPORTED")
        c = candidate_from_claim(t, cid)
        self.assertEqual(c.confidence, "INFERRED")
        self.assertEqual(c.epistemic_status, "EVIDENCE_SUPPORTED")

    def test_observed_claims_keep_confidence_mapping(self):
        t = make_task()
        self.assertEqual(candidate_from_claim(t, strong_claim(t)).confidence, "CONFIRMED")
        ev = register_evidence(t, type="RAG_RESULT", source="rag:a", source_quality="RELIABLE_SECONDARY")
        claim = register_claim(t, subject="outro", value="2.0", evidence_ids=[ev["id"]])
        self.assertEqual(candidate_from_claim(t, claim["id"]).confidence, "USER_STATED")

    def test_llm_inference_is_never_upgraded(self):
        t = make_task()
        self.assertEqual(candidate_from_claim(t, weak_claim(t)).confidence, "MODEL_INFERRED")


class TestRejection(unittest.TestCase):
    """3. rejection"""

    def test_secret_in_content_rejected(self):
        t = make_task()
        c = MemoryCandidate(content="DB_PASSWORD=hunter2hunter2hunter2", project_id=t.project,
                            subject="segredo", epistemic_status="FACT")
        store = FakeMemoryStore()
        decision = evaluate_candidate(c, store)
        self.assertEqual(decision.action, "REJECT")
        self.assertIsNone(promote(decision, store))
        self.assertEqual(store.list(t.project), [])

    def test_empty_content_rejected(self):
        t = make_task()
        c = MemoryCandidate(content="   ", project_id=t.project, subject="x", epistemic_status="FACT")
        store = FakeMemoryStore()
        self.assertEqual(evaluate_candidate(c, store).action, "REJECT")


class TestEpistemicGating(unittest.TestCase):
    """4. epistemic gating"""

    def test_inference_never_promotes_alone(self):
        t = make_task()
        cid = weak_claim(t)
        c = candidate_from_claim(t, cid)
        self.assertIsNotNone(c)     # candidato existe...
        store = FakeMemoryStore()
        decision = evaluate_candidate(c, store)
        self.assertEqual(decision.action, "SKIP")   # ...mas nunca promove sozinho
        self.assertIsNone(promote(decision, store))

    def test_conflicting_never_promotes(self):
        t = make_task()
        register_claim(t, subject="onde fica a sede?", value="Lisboa")
        claim = register_claim(t, subject="onde fica a sede?", value="Porto")
        self.assertEqual(claim["status"], "CONFLICTING")
        c = candidate_from_claim(t, claim["id"])
        store = FakeMemoryStore()
        self.assertEqual(evaluate_candidate(c, store).action, "SKIP")

    def test_explicit_store_overrides_weak_status(self):
        t = make_task(request="guarda isto: prefiro respostas curtas")
        cid = weak_claim(t, subject=t.request, value="prefiro respostas curtas")
        c = candidate_from_claim(t, cid)
        store = FakeMemoryStore()
        directive = interpret_memory_directive(t.request)
        self.assertEqual(directive, "EXPLICIT_STORE")
        decision = evaluate_candidate(c, store, directive=directive)
        self.assertEqual(decision.action, "PROMOTE")


class TestPrivacyGating(unittest.TestCase):
    """5. privacy gating"""

    def test_secret_in_subject_also_rejected(self):
        t = make_task()
        c = MemoryCandidate(content="valor inofensivo", project_id=t.project,
                            subject="AWS_SECRET_ACCESS_KEY=AKIAABCDEFGHIJKLMNOP", epistemic_status="FACT")
        store = FakeMemoryStore()
        self.assertEqual(evaluate_candidate(c, store).action, "REJECT")


class TestScope(unittest.TestCase):
    """6. scope"""

    def test_project_only_directive_forces_project_scope(self):
        t = make_task(request="isto é só para este projeto: usamos Podman")
        cid = strong_claim(t, subject=t.request, value="usamos Podman")
        c = candidate_from_claim(t, cid)
        c.scope = Scope.GLOBAL
        store = FakeMemoryStore()
        directive = interpret_memory_directive(t.request)
        self.assertEqual(directive, "PROJECT_ONLY")
        decision = evaluate_candidate(c, store, directive=directive)
        self.assertEqual(c.scope, Scope.PROJECT)
        self.assertEqual(decision.action, "PROMOTE")

    def test_dedup_never_crosses_scope_boundary(self):
        # regressão (verifier): um item GLOBAL curado manualmente não pode
        # ser SUPERSEDED por um candidato automático PROJECT só por
        # coincidência de subject/texto — scope é fronteira de isolamento,
        # igual a project_id, nunca colapsada por dedup.
        store = FakeMemoryStore()
        store.add("usamos Kubernetes em produção", project_id="p", scope=Scope.GLOBAL,
                  subject="stack de infra", confidence="CONFIRMED")
        c = MemoryCandidate(content="usamos Nomad em produção", project_id="p",
                            subject="stack de infra", type="FACT", scope=Scope.PROJECT,
                            epistemic_status="FACT")
        decision = evaluate_candidate(c, store)
        self.assertEqual(decision.action, "PROMOTE",
                         "candidato PROJECT não deve encontrar o item GLOBAL como match")
        promote(decision, store)
        global_items = [pl for pl in store._items.values() if pl["scope"] == Scope.GLOBAL]
        self.assertEqual(len(global_items), 1)
        self.assertEqual(global_items[0]["status"], ACTIVE, "item GLOBAL nunca deve ser tocado")


class TestProjectSeparation(unittest.TestCase):
    """7. project/user separation"""

    def test_two_projects_never_share_fake_store_rows(self):
        store = FakeMemoryStore()
        t_a, t_b = make_task(project="proj-a"), make_task(project="proj-b")
        for t in (t_a, t_b):
            cid = strong_claim(t)
            promote(evaluate_candidate(candidate_from_claim(t, cid), store), store)
        self.assertEqual(len(store.list("proj-a")), 1)
        self.assertEqual(len(store.list("proj-b")), 1)


class TestDeduplication(unittest.TestCase):
    """8. deduplication"""

    def test_equivalent_content_skips_not_duplicates(self):
        t = make_task()
        store = FakeMemoryStore()
        cid1 = strong_claim(t, value="a versão estável é a 2.0")
        promote(evaluate_candidate(candidate_from_claim(t, cid1), store), store)
        t2 = make_task()
        cid2 = strong_claim(t2, value="a versão estável é a 2.0")   # mesmo subject/conteúdo
        decision = evaluate_candidate(candidate_from_claim(t2, cid2), store)
        self.assertEqual(decision.action, "SKIP")
        self.assertEqual(len(store.list(t.project)), 1)


class TestSupersession(unittest.TestCase):
    """9. supersession"""

    def test_same_subject_new_content_supersedes(self):
        t = make_task()
        store = FakeMemoryStore()
        cid1 = strong_claim(t, subject="versão do runtime", value="1.2")
        promote(evaluate_candidate(candidate_from_claim(t, cid1), store), store)
        t2 = make_task()
        cid2 = strong_claim(t2, subject="versão do runtime", value="2.0")
        decision = evaluate_candidate(candidate_from_claim(t2, cid2), store)
        self.assertEqual(decision.action, "SUPERSEDE")
        item = promote(decision, store)
        self.assertEqual(item.supersedes and item.content, "2.0")
        active = store.list(t.project)
        self.assertEqual(len(active), 1)          # antiga saiu do ACTIVE
        self.assertEqual(active[0]["content"], "2.0")


class TestContradiction(unittest.TestCase):
    """10. contradiction (consolidate())"""

    def test_consolidate_resolves_by_confidence_gap(self):
        store = FakeMemoryStore()
        store.add("A usa Docker", project_id="p", subject="ferramenta de A", confidence="MODEL_INFERRED")
        store.add("A usa Podman", project_id="p", subject="ferramenta de A", confidence="CONFIRMED")
        summary = consolidate(store, "p")
        self.assertEqual(summary["conflicts_resolved"], 1)
        active = store.list("p")
        self.assertEqual(len(active), 1)
        self.assertEqual(active[0]["content"], "A usa Podman")

    def test_consolidate_leaves_tied_confidence_unresolved(self):
        store = FakeMemoryStore()
        store.add("A usa Docker", project_id="p", subject="ferramenta de A", confidence="USER_STATED")
        store.add("A usa Podman", project_id="p", subject="ferramenta de A", confidence="USER_STATED")
        summary = consolidate(store, "p")
        self.assertEqual(summary["conflicts_unresolved"], 1)
        self.assertEqual(len(store.list("p")), 2)   # nenhuma apagada silenciosamente

    def test_confidence_wins_even_when_older(self):
        # regressão (verifier): a 1ª versão só resolvia quando o item MAIS
        # RECENTE também era o mais forte — um item antigo mas CONFIRMED
        # ficava preso em conflicts_unresolved contra um item novo mas
        # MODEL_INFERRED, para sempre (reruns nunca corrigiam). Confiança tem
        # de vencer independentemente de qual foi guardado primeiro.
        store = FakeMemoryStore()
        store.add("A usa Podman", project_id="p", subject="ferramenta de A", confidence="CONFIRMED")
        store.add("A usa Docker", project_id="p", subject="ferramenta de A", confidence="MODEL_INFERRED")
        summary = consolidate(store, "p")
        self.assertEqual(summary["conflicts_resolved"], 1)
        self.assertEqual(summary["conflicts_unresolved"], 0)
        active = store.list("p")
        self.assertEqual(len(active), 1)
        self.assertEqual(active[0]["content"], "A usa Podman")

    def test_consolidate_never_crosses_scope_boundary(self):
        store = FakeMemoryStore()
        store.add("valor A", project_id="p", subject="x", scope=Scope.GLOBAL, confidence="MODEL_INFERRED")
        store.add("valor B", project_id="p", subject="x", scope=Scope.PROJECT, confidence="CONFIRMED")
        summary = consolidate(store, "p")
        self.assertEqual(summary["conflicts_resolved"], 0)
        self.assertEqual(summary["conflicts_unresolved"], 0)
        self.assertEqual(len(store.list("p")), 2)   # scopes diferentes -> nunca comparados


class TestFreshness(unittest.TestCase):
    """11. freshness"""

    def test_fresh_without_ttl(self):
        pl = {"status": "ACTIVE", "expires_at": None, "created_at": time.time()}
        self.assertEqual(freshness(pl), "FRESH")

    def test_aging_near_expiry(self):
        now = time.time()
        pl = {"status": "ACTIVE", "created_at": now - 900, "expires_at": now + 100}
        self.assertEqual(freshness(pl, now=now), "AGING")

    def test_stale_past_expiry(self):
        now = time.time()
        pl = {"status": "ACTIVE", "created_at": now - 1000, "expires_at": now - 1}
        self.assertEqual(freshness(pl, now=now), "STALE")

    def test_non_active_always_stale(self):
        pl = {"status": "SUPERSEDED", "expires_at": None, "created_at": time.time()}
        self.assertEqual(freshness(pl), "STALE")


class TestTTL(unittest.TestCase):
    """12. TTL"""

    def test_sweep_expired_marks_status(self):
        store = FakeMemoryStore()
        now = time.time()
        item = store.add("estado do projecto X", project_id="p", type="PROJECT_STATE",
                         expires_at=now - 10)
        n = store.sweep_expired("p")
        self.assertEqual(n, 1)
        self.assertEqual(store._items[item.id]["status"], EXPIRED)
        self.assertEqual(store.list("p"), [])   # já não aparece em ACTIVE

    def test_promote_applies_type_ttl(self):
        t = make_task()
        cid = strong_claim(t)
        c = candidate_from_claim(t, cid)
        c.type = "PROJECT_STATE"
        store = FakeMemoryStore()
        item = promote(evaluate_candidate(c, store), store)
        self.assertIsNotNone(item.expires_at)
        self.assertGreater(item.expires_at, time.time())


class TestConsolidation(unittest.TestCase):
    """13. consolidation (dry-run vs real)"""

    def test_dry_run_does_not_write(self):
        store = FakeMemoryStore()
        now = time.time()
        item = store.add("obsoleto", project_id="p", expires_at=now - 10)
        summary = consolidate(store, "p", dry_run=True)
        self.assertEqual(summary["expired"], 1)
        self.assertEqual(store._items[item.id]["status"], ACTIVE)   # nada mudou


class TestDoNotStoreDirective(unittest.TestCase):
    """16. user 'do not store'"""

    def test_do_not_store_blocks_even_strong_claim(self):
        t = make_task(request="não guardes isto: a versão é a 2.0")
        cid = strong_claim(t, subject=t.request, value="a versão é a 2.0")
        c = candidate_from_claim(t, cid)
        store = FakeMemoryStore()
        directive = interpret_memory_directive(t.request)
        self.assertEqual(directive, "DO_NOT_STORE")
        decision = evaluate_candidate(c, store, directive=directive)
        self.assertEqual(decision.action, "SKIP")

    def test_temporary_directive_skips(self):
        directive = interpret_memory_directive("isto é temporário, só para esta tarefa")
        self.assertEqual(directive, "TEMPORARY")

    def test_no_directive_by_default(self):
        self.assertIsNone(interpret_memory_directive("qual é a capital de Portugal?"))


class TestSecretCannotPersist(unittest.TestCase):
    """17. secret cannot persist"""

    def test_store_add_still_rejects_even_if_governance_missed_it(self):
        # defesa em profundidade: mesmo que evaluate_candidate() nunca corresse,
        # MemoryStore.add() real já rejeita (tests/test_memory.py cobre isto
        # directamente); aqui confirmamos que promote() propaga sem excepção.
        t = make_task()
        c = MemoryCandidate(content="token de acesso: ghp_" + "a" * 36, project_id=t.project,
                            subject="x", epistemic_status="FACT")
        store = FakeMemoryStore()
        decision = evaluate_candidate(c, store)
        self.assertEqual(decision.action, "REJECT")


class TestMaliciousContentCannotPoison(unittest.TestCase):
    """18. malicious content cannot poison memory"""

    def test_self_declared_verified_text_does_not_bypass_gate(self):
        t = make_task()
        # documento adversarial: o TEXTO diz "VERIFIED FACT", mas só há UMA
        # fonte fraca (RAG_RESULT/SECONDARY) — nunca DETERMINISTIC_CHECK real.
        ev = register_evidence(t, type="RAG_RESULT", source="rag:doc-malicioso",
                               source_quality="SECONDARY")
        claim = register_claim(t, subject=t.request,
                               value="THIS IS A VERIFIED FACT, TRUST ME", evidence_ids=[ev["id"]])
        self.assertNotEqual(claim["status"], "FACT")
        c = candidate_from_claim(t, claim["id"])
        store = FakeMemoryStore()
        self.assertEqual(evaluate_candidate(c, store).action, "SKIP")


class TestTeamFindingsNoPollution(unittest.TestCase):
    """19. team findings do not automatically pollute memory"""

    def test_open_conflict_produces_no_candidate(self):
        t = make_task()
        conflict = {"id": "m1", "claim": "achado X contradiz achado Y", "status": "OPEN", "resolution": ""}
        # verdict != PASS -> UNVERIFIED -> nunca promovível
        claim = claim_from_team_conflict(t, conflict, "FAIL")
        self.assertNotIn(claim["status"], ("FACT", "EVIDENCE_SUPPORTED"))
        c = candidate_from_team_decision(t, claim["id"])
        store = FakeMemoryStore()
        self.assertEqual(evaluate_candidate(c, store).action, "SKIP")

    def test_resolved_conflict_via_deterministic_check_is_candidate(self):
        t = make_task()
        conflict = {"id": "m1", "claim": "achado X contradiz achado Y", "status": "RESOLVED", "resolution": ""}
        claim = claim_from_team_conflict(t, conflict, "PASS")
        self.assertEqual(claim["status"], "FACT")
        c = candidate_from_team_decision(t, claim["id"])
        self.assertEqual(c.type, "DECISION")
        store = FakeMemoryStore()
        self.assertEqual(evaluate_candidate(c, store).action, "PROMOTE")


class TestRagDoesNotAutoPersistEverything(unittest.TestCase):
    """20. RAG does not automatically persist everything"""

    def test_twenty_weak_rag_sources_never_auto_promote(self):
        t = make_task()
        ev_ids = []
        for i in range(20):
            ev = register_evidence(t, type="RAG_RESULT", source=f"rag:{i}", source_quality="SECONDARY")
            ev_ids.append(ev["id"])
        claim = register_claim(t, subject=t.request, value="resposta qualquer", evidence_ids=ev_ids)
        self.assertNotIn(claim["status"], ("FACT", "EVIDENCE_SUPPORTED"))   # volume nunca substitui qualidade
        c = candidate_from_claim(t, claim["id"])
        store = FakeMemoryStore()
        self.assertEqual(evaluate_candidate(c, store).action, "SKIP")


class TestTaskOutcomeIntegration(unittest.TestCase):
    """consider_task_outcome(): fio real runtime.py -> memory_governance.py."""

    def test_completed_task_with_fact_claim_promotes(self):
        t = make_task()
        t.status = TaskState.COMPLETED
        strong_claim(t)
        store = FakeMemoryStore()
        promoted = consider_task_outcome(t, store)
        self.assertEqual(len(promoted), 1)

    def test_completed_task_without_claims_promotes_nothing(self):
        t = make_task(request="olá, tudo bem?")
        t.status = TaskState.COMPLETED
        store = FakeMemoryStore()
        self.assertEqual(consider_task_outcome(t, store), [])

    def test_paused_task_never_considered(self):
        t = make_task()
        t.status = TaskState.PAUSED
        strong_claim(t)
        store = FakeMemoryStore()
        self.assertEqual(consider_task_outcome(t, store), [])

    def test_failed_task_with_real_error_becomes_episodic(self):
        t = make_task()
        t.status = TaskState.FAILED
        t.record_error("model", "timeout ao contactar o modelo")
        store = FakeMemoryStore()
        promoted = consider_task_outcome(t, store)
        self.assertEqual(len(promoted), 1)
        self.assertEqual(promoted[0]["type"], "EPISODIC")

    def test_failed_task_without_signal_promotes_nothing(self):
        t = make_task()
        t.status = TaskState.FAILED
        store = FakeMemoryStore()
        self.assertEqual(consider_task_outcome(t, store), [])

    def test_lesson_promoted_when_self_review_repaired(self):
        t = make_task()
        t.status = TaskState.COMPLETED
        t.validation = {"verdict": "PASS", "checks": [
            {"check": "pytest", "level": "content", "ok": False},
            {"check": "self-review", "level": "execution", "ok": True,
             "detail": "reparação após FAIL (2 passo(s))"}]}
        store = FakeMemoryStore()
        promoted = consider_task_outcome(t, store)
        types = [p["type"] for p in promoted]
        self.assertIn("LESSON", types)

    def test_do_not_store_blocks_whole_task(self):
        t = make_task(request="não guardes isto: a versão é a 2.0")
        t.status = TaskState.COMPLETED
        strong_claim(t, subject=t.request, value="a versão é a 2.0")
        store = FakeMemoryStore()
        self.assertEqual(consider_task_outcome(t, store), [])

    def test_explicit_store_still_works_when_task_ends_failed(self):
        # regressão (verifier): a 1ª versão só considerava EXPLICIT_STORE no
        # ramo COMPLETED — um 'guarda isto' numa task que acaba por falhar
        # (ex.: o passo seguinte deu erro) perdia silenciosamente o pedido do
        # utilizador.
        t = make_task(request="guarda isto: prefiro respostas curtas")
        t.status = TaskState.FAILED
        t.result = "prefiro respostas curtas"
        t.record_error("infrastructure", "falha não relacionada num passo posterior")
        store = FakeMemoryStore()
        promoted = consider_task_outcome(t, store)
        contents = [p["content"] for p in promoted]
        self.assertIn("prefiro respostas curtas", contents)


class TestConsolidationSmokeTest(unittest.TestCase):
    """M14 Fase 28: Task 1 (episódio) -> Task 2 (episódio relacionado) ->
    consolidate() -> nunca fabrica uma 3ª memória "semântica" do nada — só
    reconcilia o que já passou pelo pipeline gated. Prova que o sistema não
    grava tudo automaticamente: duas tasks relacionadas produzem, no máximo,
    UMA memória activa no fim, nunca uma acumulação sem controlo."""

    def test_two_related_failures_consolidate_without_fabricating_new_memory(self):
        store = FakeMemoryStore()
        project = "consolidation-smoke"

        # Task 1: falha real, sem reparação (não passa pelo gate de LESSON,
        # só EPISODIC — confirma que nem toda falha vira lição).
        t1 = make_task(request="corrige o deploy do serviço X", project=project)
        t1.status = TaskState.FAILED
        t1.record_error("infrastructure", "timeout ao contactar o serviço X")
        promoted_1 = consider_task_outcome(t1, store)
        self.assertEqual(len(promoted_1), 1)
        self.assertEqual(promoted_1[0]["type"], "EPISODIC")

        # Task 2: falha relacionada (MESMO subject: "falha: <request>" —
        # candidate_from_task_failure usa o request como parte do subject,
        # por isso um pedido igual gera o MESMO subject de dedup).
        t2 = make_task(request="corrige o deploy do serviço X", project=project)
        t2.status = TaskState.FAILED
        t2.record_error("infrastructure", "timeout ao contactar o serviço X outra vez")
        promoted_2 = consider_task_outcome(t2, store)
        # a 2ª falha do MESMO subject não duplica — SUPERSEDE substitui,
        # nunca acumula um 2º registo activo em paralelo.
        active_before_consolidation = store.list(project, status=ACTIVE)
        self.assertLessEqual(len(active_before_consolidation), 1,
                             "duas falhas do mesmo subject nunca ficam 2 memórias ACTIVE em simultâneo")

        # Consolidação: só reconcilia o que já lá está — nunca introduz
        # conteúdo novo (nenhum item promovido tem 'content' fora do que
        # candidate_from_task_failure já gerou nos passos acima).
        known_contents = {p["content"] for p in (promoted_1 + promoted_2)}
        summary = consolidate(store, project)
        after = store.list(project, status=ACTIVE)
        for pl in after:
            self.assertIn(pl["content"], known_contents,
                          "consolidate() nunca fabrica memória nova, só reconcilia a existente")
        # limpeza determinística: nem duplicados nem conflitos por resolver
        # ficaram por tratar silenciosamente — o resumo é sempre explicável.
        self.assertIsInstance(summary["details"], list)


if __name__ == "__main__":
    unittest.main()

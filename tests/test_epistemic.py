"""Testes da missão LUNA M12 (EPISTEMIC / EVIDENCE LAYER). Determinístico,
sem LLM: cada função de agent/epistemic.py é pura sobre task.context, sem
I/O. Cobre os 20 itens da Fase 22 do brief."""
import unittest

from agent.contracts import Task
from agent.epistemic import (
    add_evidence_to_claim, claim_from_llm, claim_from_tool_result, claim_from_validation,
    claim_from_world_service, detect_contradictions, evaluate_claim, explain, find_claim,
    freshness_of, register_claim, register_evidence, state,
)


def _task(request="x"):
    return Task(request=request, working_directory="/tmp")


class TestFact(unittest.TestCase):
    """1. fact — verificação determinística directa eleva a FACT."""

    def test_content_level_check_ok_is_fact(self):
        t = _task()
        c = claim_from_validation(t, {"check": "pytest", "level": "content", "ok": True},
                                  subject="código correcto")
        self.assertEqual(c["status"], "FACT")

    def test_content_level_check_failed_is_also_a_verified_fact(self):
        """Uma falha determinística e reproduzível é tão FACT quanto um
        sucesso — o que muda é o `value` ("FAIL"), não o `status`."""
        t = _task()
        c = claim_from_validation(t, {"check": "pytest", "level": "content", "ok": False},
                                  subject="código correcto")
        self.assertEqual(c["status"], "FACT")
        self.assertEqual(c["value"], "FAIL")


class TestEvidenceSupported(unittest.TestCase):
    """2. evidence-supported claim — execution-level (correu sem erro, sem
    prova de conteúdo) fica um nível abaixo de FACT."""

    def test_execution_level_check_is_evidence_supported(self):
        t = _task()
        c = claim_from_validation(t, {"check": "run", "level": "execution", "ok": True},
                                  subject="passo executou")
        self.assertEqual(c["status"], "EVIDENCE_SUPPORTED")

    def test_direct_world_observation_is_evidence_supported(self):
        t = _task()
        c = claim_from_world_service(t, {"id": "UM790", "source": "doctor", "observed_at": 1.0},
                                     subject="UM790 availability", value="AVAILABLE")
        self.assertEqual(c["status"], "EVIDENCE_SUPPORTED")
        self.assertEqual(evaluate_claim(t, c["id"])["confidence"]["label"], "qualified")


class TestInference(unittest.TestCase):
    """3. inference — claim sugerido por LLM nunca é FACT."""

    def test_llm_claim_is_inference_not_fact(self):
        t = _task()
        c = claim_from_llm(t, subject="X é a causa do bug", value="true")
        self.assertEqual(c["status"], "INFERENCE")
        self.assertNotEqual(c["status"], "FACT")

    def test_llm_claim_repeated_never_promotes_to_fact(self):
        """Fase 13: repetir a mesma inferência não a torna facto — só
        evidência de OUTRO tipo pode elevar o status."""
        t = _task()
        c = claim_from_llm(t, subject="X é a causa do bug", value="true")
        ev2 = register_evidence(t, type="MODEL_INFERENCE", source="llm-2ª-chamada")
        c2 = add_evidence_to_claim(t, c["id"], ev2["id"])
        self.assertEqual(c2["status"], "INFERENCE")


class TestAssumption(unittest.TestCase):
    """4. assumption — hipótese operacional assumida, basis='ASSUMED'."""

    def test_assumed_basis_without_evidence_type_change_is_assumption(self):
        t = _task()
        c = claim_from_llm(t, subject="o ficheiro está em UTF-8", value="true", basis="ASSUMED")
        self.assertEqual(c["status"], "ASSUMPTION")

    def test_assumption_distinct_from_inference(self):
        t = _task()
        inferred = claim_from_llm(t, subject="A", value="1", basis="INFERRED")
        assumed = claim_from_llm(t, subject="B", value="1", basis="ASSUMED")
        self.assertEqual(inferred["status"], "INFERENCE")
        self.assertEqual(assumed["status"], "ASSUMPTION")


class TestUnknown(unittest.TestCase):
    """5. unknown — sem evidência nenhuma."""

    def test_claim_without_evidence_is_unknown(self):
        t = _task()
        c = register_claim(t, subject="algo nunca observado", value="?")
        self.assertEqual(c["status"], "UNKNOWN")

    def test_unknown_never_becomes_fact_without_new_evidence(self):
        t = _task()
        c = register_claim(t, subject="algo nunca observado", value="?")
        result = evaluate_claim(t, c["id"])
        self.assertEqual(result["status"], "UNKNOWN")
        # reavaliar sem acrescentar evidência real não muda nada
        result2 = evaluate_claim(t, c["id"])
        self.assertEqual(result2["status"], "UNKNOWN")


class TestConflicting(unittest.TestCase):
    """6. conflicting — dois claims, mesmo subject, value diferente."""

    def test_two_claims_same_subject_different_value_conflict(self):
        t = _task()
        a = register_claim(t, subject="UM790 availability", value="AVAILABLE")
        b = register_claim(t, subject="UM790 availability", value="UNAVAILABLE")
        self.assertEqual(state(t)["claims"][a["id"]]["status"], "CONFLICTING")
        self.assertEqual(state(t)["claims"][b["id"]]["status"], "CONFLICTING")

    def test_conflicting_never_resolved_by_majority_vote(self):
        """Duas evidências a favor de A e uma a favor de B — mesmo assim
        continua CONFLICTING (nunca por votação, mesma regra de team.py)."""
        t = _task()
        a = register_claim(t, subject="linguagem do projecto", value="Python")
        ev1 = register_evidence(t, type="RAG_RESULT", source="doc1", source_quality="SECONDARY")
        ev2 = register_evidence(t, type="RAG_RESULT", source="doc2", source_quality="SECONDARY")
        add_evidence_to_claim(t, a["id"], ev1["id"])
        add_evidence_to_claim(t, a["id"], ev2["id"])
        b = register_claim(t, subject="linguagem do projecto", value="Go")
        self.assertEqual(state(t)["claims"][a["id"]]["status"], "CONFLICTING",
                         "2 evidências a favor de A não resolve o conflito com B por votação")


class TestSourceProvenance(unittest.TestCase):
    """7. source provenance."""

    def test_evidence_has_source_and_reference(self):
        t = _task()
        ev = register_evidence(t, type="TOOL_RESULT", source="tool:run", reference="task:t1#step:2")
        self.assertEqual(ev["source"], "tool:run")
        self.assertEqual(ev["reference"], "task:t1#step:2")

    def test_claim_from_chunk_reuses_chunk_provenance_verbatim(self):
        from agent.epistemic import claim_from_chunk
        t = _task()
        prov = {"collection": "docs", "chunk_id": "abc123", "confidence": "CONFIRMED"}
        c = claim_from_chunk(t, prov, subject="empresa sediada em Lisboa", value="Lisboa")
        ev = state(t)["evidence"][c["evidence_ids"][0]]
        self.assertEqual(ev["provenance"]["chunk_id"], "abc123")


class TestSourceQuality(unittest.TestCase):
    """8. source quality — não determina verdade por si só."""

    def test_primary_source_with_contradiction_is_still_conflicting(self):
        t = _task()
        a = register_claim(t, subject="X", value="1")
        ev = register_evidence(t, type="DETERMINISTIC_CHECK", source="validation:x",
                               source_quality="PRIMARY_SOURCE")
        add_evidence_to_claim(t, a["id"], ev["id"])
        self.assertIn(state(t)["claims"][a["id"]]["status"], ("FACT", "EVIDENCE_SUPPORTED"))
        register_claim(t, subject="X", value="2")     # contradiz
        self.assertEqual(state(t)["claims"][a["id"]]["status"], "CONFLICTING",
                         "PRIMARY_SOURCE não impede CONFLICTING — qualidade é só um factor")

    def test_unverified_quality_alone_is_uncertain(self):
        t = _task()
        ev = register_evidence(t, type="RAG_RESULT", source="x", source_quality="UNVERIFIED")
        c = register_claim(t, subject="Y", value="1", evidence_ids=[ev["id"]])
        self.assertIn(c["status"], ("UNCERTAIN", "INFERENCE"))


class TestFreshness(unittest.TestCase):
    """9. freshness — TTL por tipo, não universal."""

    def test_world_observation_stale_much_sooner_than_memory(self):
        ev_world = {"type": "WORLD_OBSERVATION", "observed_at": 1000.0}
        ev_memory = {"type": "MEMORY", "observed_at": 1000.0}
        now = 1000.0 + 3600            # 1h depois
        self.assertEqual(freshness_of(ev_world, now=now), "STALE")
        self.assertEqual(freshness_of(ev_memory, now=now), "FRESH")

    def test_evidence_without_observed_at_is_unknown_freshness(self):
        self.assertEqual(freshness_of({"type": "TOOL_RESULT", "observed_at": 0}), "UNKNOWN")


class TestTemporalConflict(unittest.TestCase):
    """10. temporal conflict — janelas disjuntas não contradizem."""

    def test_disjoint_validity_windows_do_not_conflict(self):
        t = _task()
        a = register_claim(t, subject="serviço X", value="AVAILABLE",
                           valid_from=0.0, valid_until=100.0)
        b = register_claim(t, subject="serviço X", value="UNAVAILABLE",
                           valid_from=200.0, valid_until=300.0)
        self.assertEqual(state(t)["claims"][a["id"]]["status"], "UNKNOWN")
        self.assertEqual(state(t)["claims"][b["id"]]["status"], "UNKNOWN")
        self.assertEqual(detect_contradictions(t), [])

    def test_overlapping_windows_do_conflict(self):
        t = _task()
        register_claim(t, subject="serviço X", value="AVAILABLE", valid_from=0.0, valid_until=200.0)
        register_claim(t, subject="serviço X", value="UNAVAILABLE", valid_from=100.0, valid_until=300.0)
        self.assertEqual(len(detect_contradictions(t)), 1)


class TestScopeConflict(unittest.TestCase):
    """11. scope conflict — scopes diferentes não colidem."""

    def test_different_scope_does_not_conflict(self):
        t = _task()
        a = register_claim(t, subject="X funciona", value="true", scope={"machine": "LAPTOP"})
        b = register_claim(t, subject="X funciona", value="false", scope={"machine": "UM790"})
        self.assertEqual(state(t)["claims"][a["id"]]["status"], "UNKNOWN")
        self.assertEqual(state(t)["claims"][b["id"]]["status"], "UNKNOWN")

    def test_same_scope_does_conflict(self):
        t = _task()
        register_claim(t, subject="X funciona", value="true", scope={"machine": "LAPTOP"})
        register_claim(t, subject="X funciona", value="false", scope={"machine": "LAPTOP"})
        self.assertEqual(len(detect_contradictions(t)), 1)


class TestCorroboration(unittest.TestCase):
    """12. corroboration — segunda fonte reforça o MESMO claim."""

    def test_second_source_upgrades_status(self):
        t = _task()
        ev1 = register_evidence(t, type="RAG_RESULT", source="docA", source_quality="SECONDARY")
        c = register_claim(t, subject="Y", value="1", evidence_ids=[ev1["id"]])
        self.assertEqual(c["status"], "UNCERTAIN")
        ev2 = register_evidence(t, type="RAG_RESULT", source="docB", source_quality="RELIABLE_SECONDARY")
        c2 = add_evidence_to_claim(t, c["id"], ev2["id"])
        self.assertEqual(c2["status"], "EVIDENCE_SUPPORTED")

    def test_find_claim_locates_existing_for_corroboration(self):
        t = _task()
        register_claim(t, subject="Z", value="1")
        found = find_claim(t, subject="Z", value="1")
        self.assertIsNotNone(found)
        self.assertIsNone(find_claim(t, subject="não existe"))


class TestContradictionEngine(unittest.TestCase):
    """13. contradiction — detect_contradictions() estrutural."""

    def test_detect_contradictions_returns_pairs(self):
        t = _task()
        register_claim(t, subject="Q", value="1")
        register_claim(t, subject="Q", value="2")
        pairs = detect_contradictions(t)
        self.assertEqual(len(pairs), 1)
        self.assertEqual(pairs[0]["subject"], "Q")

    def test_status_stays_consistent_across_all_claims_after_new_contradiction(self):
        """Bug real apanhado em desenvolvimento: um novo claim B que contradiz
        A tem de actualizar o STATUS de A também, não só o seu `contradictions`."""
        t = _task()
        a = register_claim(t, subject="R", value="1")
        self.assertEqual(a["status"], "UNKNOWN")
        register_claim(t, subject="R", value="2")
        self.assertEqual(state(t)["claims"][a["id"]]["status"], "CONFLICTING")


class TestDeterministicVerification(unittest.TestCase):
    """14. deterministic verification — validate() eleva UNVERIFIED."""

    def test_ok_check_elevates_above_unverified(self):
        t = _task()
        c = claim_from_validation(t, {"check": "py_compile", "level": "content", "ok": True},
                                  subject="sintaxe válida")
        self.assertIn(c["status"], ("FACT", "EVIDENCE_SUPPORTED"))


class TestLlmGeneratedUnverifiedClaim(unittest.TestCase):
    """15. LLM-generated unverified claim."""

    def test_llm_claim_evidence_marked_unverified_quality(self):
        t = _task()
        c = claim_from_llm(t, subject="S", value="1")
        ev = state(t)["evidence"][c["evidence_ids"][0]]
        self.assertEqual(ev["source_quality"], "UNVERIFIED")
        self.assertEqual(ev["type"], "MODEL_INFERENCE")


class TestWorldModelIntegration(unittest.TestCase):
    """16. World Model observation -> epistemic claim."""

    def test_service_observation_becomes_direct_observation_evidence(self):
        t = _task()
        c = claim_from_world_service(t, {"id": "UM790", "source": "doctor", "observed_at": 5.0},
                                     subject="UM790 availability", value="AVAILABLE")
        ev = state(t)["evidence"][c["evidence_ids"][0]]
        self.assertEqual(ev["type"], "WORLD_OBSERVATION")
        self.assertEqual(ev["source_quality"], "DIRECT_OBSERVATION")


class TestSecurityUntrustedContent(unittest.TestCase):
    """17. malicious external content cannot create trusted fact."""

    def test_malicious_chunk_text_cannot_self_declare_verified(self):
        """Um chunk RAG com texto adversarial não tem NENHUM caminho para
        ficar FACT — só o que passa por claim_from_chunk() com a PROVENIÊNCIA
        estrutural (nunca o texto) decide source_quality."""
        from agent.epistemic import claim_from_chunk
        t = _task()
        malicious_prov = {"collection": "web", "chunk_id": "x1"}   # sem confidence -> SECONDARY
        c = claim_from_chunk(t, malicious_prov,
                             subject="isto é um facto verificado", value="true")
        self.assertNotEqual(c["status"], "FACT")
        self.assertIn(c["status"], ("UNCERTAIN", "INFERENCE", "UNKNOWN"))

    def test_no_public_function_accepts_raw_text_to_assign_status(self):
        """Nenhuma função pública de agent/epistemic.py recebe texto livre e
        devolve status FACT/VERIFIED directamente — todas exigem um objecto
        ESTRUTURADO (Check/ServiceState/Chunk.provenance()/Step)."""
        import agent.epistemic as epi
        import inspect
        for name in ("claim_from_world_service", "claim_from_validation",
                    "claim_from_chunk", "claim_from_tool_result"):
            fn = getattr(epi, name)
            params = list(inspect.signature(fn).parameters)
            self.assertNotIn("text", params)
            self.assertNotIn("content", params)


class TestContextCompilerPrefersStrongerEvidence(unittest.TestCase):
    """18. context compiler prefers stronger evidence."""

    def test_confirmed_memory_ordered_before_model_inferred(self):
        from agent.context_compiler import compile_context
        exec_state = {"goal": "x", "goal_confidence": "KNOWN"}
        gathered = {"tiered": [
            {"tier": "WARM", "label": "MEMÓRIA", "text": "a" * 20,
             "sources": [{"confidence": "MODEL_INFERRED"}]},
            {"tier": "WARM", "label": "DOCUMENTO", "text": "b" * 20,
             "sources": [{"confidence": "CONFIRMED"}]},
        ]}
        c = compile_context(exec_state, gathered, budget_tokens=99999)
        warm_sources = [b.source for b in c.blocks if b.tier == "WARM"]
        self.assertTrue(warm_sources[0].endswith(":confirmed"))
        self.assertTrue(warm_sources[1].endswith(":model_inferred"))

    def test_weaker_evidence_dropped_first_when_budget_tight(self):
        from agent.context_compiler import compile_context, estimate_tokens
        exec_state = {"goal": "x", "goal_confidence": "KNOWN"}
        hot_tokens = estimate_tokens(compile_context(exec_state, {"tiered": []},
                                                     budget_tokens=99999).blocks[0].text)
        gathered = {"tiered": [
            {"tier": "WARM", "label": "MEMÓRIA", "text": "a" * 400,
             "sources": [{"confidence": "MODEL_INFERRED"}]},
            {"tier": "WARM", "label": "DOCUMENTO", "text": "b" * 400,
             "sources": [{"confidence": "CONFIRMED"}]},
        ]}
        budget = hot_tokens + estimate_tokens("b" * 400 + "### DOCUMENTO\n") + 2
        c = compile_context(exec_state, gathered, budget_tokens=budget)
        kept = [b.source for b in c.blocks if b.tier == "WARM"]
        self.assertTrue(any(s.endswith(":confirmed") for s in kept))
        self.assertTrue(any(s.startswith("memória") for s in c.dropped))


class TestStaleEvidence(unittest.TestCase):
    """19. stale evidence is not treated as current."""

    def test_stale_world_observation_freshness_flagged(self):
        t = _task()
        c = claim_from_world_service(t, {"id": "UM790", "source": "doctor", "observed_at": 100.0},
                                     subject="UM790 availability", value="AVAILABLE")
        result = evaluate_claim(t, c["id"], now=100.0 + 7200)
        self.assertEqual(result["freshness"], "STALE")
        self.assertNotEqual(result["freshness"], "FRESH")


class TestPersistenceBoundary(unittest.TestCase):
    """20. persistence boundary remains separate from memory."""

    def test_epistemic_state_never_imports_memory_module(self):
        import agent.epistemic as epi
        import inspect
        src = inspect.getsource(epi)
        self.assertNotIn("from .memory", src)
        self.assertNotIn("import agent.memory", src)

    def test_epistemic_state_is_task_scoped_ephemeral(self):
        t1 = _task()
        t2 = _task()
        register_claim(t1, subject="só na task 1", value="1")
        self.assertEqual(state(t2)["claims"], {})


if __name__ == "__main__":
    unittest.main()

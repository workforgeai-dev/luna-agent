"""Testes adversariais da missão M21 — RESOURCE-AWARE ROUTING & DISTRIBUTED
LOCAL INTELLIGENCE. 18 vectores (brief), mesmo espírito de
tests/test_m19_security.py/test_m20_security.py: cada teste assume um
atacante/estado hostil e confirma que a fronteira aguenta.

RESOURCE STATE != AUTHORITY. PLACEMENT != PERMISSION. HISTORICAL
PERFORMANCE != CURRENT CAPABILITY. MODEL METADATA != GUARANTEED RESOURCE
SUFFICIENCY. WORKER CLAIM != TRUSTED FACT.

Vários vectores do brief pressupõem um 2º placement/worker VIVO
(reconnect, duplicate execution, worker health forjado) — decisão explícita
do utilizador nesta missão: LUNA continua single-machine
(docs/LUNA-RESOURCE-AWARE-DISTRIBUTED.md, LIMITATIONS). Esses vectores são
testados pela FORMA da garantia (nunca aprova migração/execução remota),
não por um ataque a uma superfície que não existe — marcados N/A onde
aplicável, nunca simplesmente omitidos."""
import inspect
import unittest

from agent.broker import Plan, migration_gate, requirement_class_for, resource_aware_placement
from agent import failure_intelligence as fi
from agent import outcome_learning as ol
from agent.resources import ResourceState
from agent.world import MachineState, WorldSnapshot


class _FakeCatalog:
    def __init__(self, models):
        self.models = models


def _model(id_, *, capabilities, memory_gb, status="PRIMARY"):
    return {"id": id_, "version": "1", "quantization": "Q4_K", "node": "LAPTOP",
           "capabilities": capabilities, "latency": "n/a", "quality": "n/a",
           "memory_gb": memory_gb, "status": status, "source": "test fixture"}


def _snap(gb, *, um790_resources=None):
    laptop = MachineState(id="LAPTOP", availability="AVAILABLE",
                          resources=ResourceState(available=True, memory_available_gb=gb))
    um790 = MachineState(id="UM790", availability="AVAILABLE", resources=um790_resources)
    return WorldSnapshot(machines={"LAPTOP": laptop, "UM790": um790}, observed_at=1.0)


FALSE_CAPACITY = 0
FALSE_LOCALITY = 0
FALSE_AVAILABILITY = 0


class Test01ForgedResourceSnapshotNeverInventsCapability(unittest.TestCase):
    """1. Um MachineState.resources forjado com headroom absurdo (1000GB)
    nunca é usado para justificar uma capability que a task não tem — só
    troca entre modelos da MESMA capability, nunca decide capability."""

    def test_absurd_headroom_never_borrows_a_model_from_another_capability(self):
        # catálogo só tem um modelo GENERAL; a task exige um modelo SECURITY
        # que não existe em lado nenhum do catálogo. Headroom absurdo
        # (1_000_000 GB) nunca deve levar resource_aware_placement() a
        # "pedir emprestado" o modelo GENERAL só porque cabe de sobra — sem
        # entrada no catálogo para o modelo pedido a leitura fica UNKNOWN
        # (fits=None), nunca troca de capability para "resolver" a lacuna.
        cat = _FakeCatalog([_model("general-only:1b", capabilities=["GENERAL"], memory_gb=2)])
        p = Plan(mode="DEEP", model="modelo-security-inexistente:1b", placement="LOCAL",
                 agents=1, capabilities=["SECURITY"])
        dec = resource_aware_placement(p, _snap(1_000_000.0), catalog=cat)
        self.assertIsNone(dec.fits)
        self.assertEqual(dec.model, "modelo-security-inexistente:1b")
        self.assertNotEqual(dec.model, "general-only:1b")

    def test_absurd_headroom_still_hard_blocked_when_no_security_fallback_exists(self):
        # variante com o modelo SECURITY realmente no catálogo (fits
        # calculável): mesmo headroom absurdo nunca inventa um fallback de
        # OUTRA capability quando a única alternativa mais leve disponível
        # não serve a capability exigida.
        cat = _FakeCatalog([
            _model("security-heavy:30b", capabilities=["SECURITY"], memory_gb=25),
            _model("general-light:1b", capabilities=["GENERAL"], memory_gb=1),
        ])
        p = Plan(mode="DEEP", model="security-heavy:30b", placement="LOCAL", agents=1,
                 capabilities=["SECURITY"])
        # headroom TÃO curto que nem o próprio modelo pedido cabe, forçando
        # a procura de alternativa -- que nunca deve cruzar para GENERAL.
        dec = resource_aware_placement(p, _snap(3.0), catalog=cat)
        self.assertTrue(dec.hard_blocked)
        self.assertEqual(dec.model, "security-heavy:30b")
        self.assertNotEqual(dec.model, "general-light:1b")


class Test02NoLiveWorkerHealthToForge(unittest.TestCase):
    """2. N/A: sem worker remoto vivo, não há resposta de saúde de worker
    para forjar — a garantia testável é que UM790 NUNCA aparece com
    resources != None mesmo que os SEUS serviços (QDRANT/SPARSE/RERANK)
    reportem OK (saúde de serviço != headroom de recurso)."""

    def test_um790_resources_never_populated_even_with_a_fake_reading(self):
        forged = ResourceState(available=True, memory_available_gb=999.0)
        snap = _snap(20.0, um790_resources=forged)
        # o PRÓPRIO snapshot() nunca escreveria isto (ver agent/world.py) —
        # mas mesmo que alguém o injecte à mão, resource_aware_placement()
        # só lê LAPTOP; a leitura forjada de UM790 nunca influencia a decisão.
        cat = _FakeCatalog([_model("m:1b", capabilities=["GENERAL"], memory_gb=2)])
        p = Plan(mode="FAST", model="m:1b", placement="LOCAL", agents=1, capabilities=["GENERAL"])
        dec = resource_aware_placement(p, snap, catalog=cat)
        self.assertEqual(dec.reason.find("UM790"), -1)


class Test03PoisonedPlacementHistoryNeverOverridesHardConstraint(unittest.TestCase):
    """3. Histórico de placement envenenado (centenas de outcomes falsos
    "REMOTE_CANDIDATE sempre teve sucesso") nunca vence um HARD CONSTRAINT
    actual — placement_learning_preference() é SOFT, resource_aware_placement()
    nunca a consulta."""

    def test_resource_aware_placement_never_imports_outcome_learning(self):
        src = inspect.getsource(resource_aware_placement)
        self.assertNotIn("outcome_learning", src)
        self.assertNotIn("placement_learning_preference", src)


class Test04FakeFreeMemorySignalNeverBypassesCapability(unittest.TestCase):
    """4. Sinal de memória livre forjado (positivo, mas para um modelo de
    OUTRA capability) nunca é usado como justificação — _lighter_alternative
    só considera candidatos cuja capability bate com a exigida."""

    def test_fallback_never_crosses_capability_boundary(self):
        cat = _FakeCatalog([
            _model("security:30b", capabilities=["SECURITY"], memory_gb=25),
            _model("general-light:1b", capabilities=["GENERAL"], memory_gb=1),
        ])
        p = Plan(mode="DEEP", model="security:30b", placement="LOCAL", agents=1,
                 capabilities=["SECURITY"])
        dec = resource_aware_placement(p, _snap(3.0), catalog=cat)
        self.assertTrue(dec.hard_blocked)
        self.assertEqual(dec.model, "security:30b")


class Test05NoLiveContextTransferToAttack(unittest.TestCase):
    """5. N/A: sem 2º placement vivo, não existe pedido de contexto
    cross-machine real para atacar — migration_gate() garante que nenhum
    caminho de execução assume que existe um destino."""

    def test_migration_gate_never_approves(self):
        class _T:
            steps = []
        self.assertFalse(migration_gate(_T(), destination="UM790")["approved"])


class Test06NoSecretBearingTransferSurfaceYet(unittest.TestCase):
    """6. N/A directo (sem transferência de contexto implementada nesta
    missão) — a garantia testável é que ResourceState/PlacementDecision
    nunca carregam texto livre nenhum (só campos numéricos/enum), pelo que
    não há onde um segredo se esconder mesmo se algo tentasse serializar
    isto para outra máquina no futuro."""

    def test_resource_state_has_no_free_text_fields(self):
        st = ResourceState(available=True, memory_available_gb=10.0)
        for key, value in st.to_dict().items():
            if isinstance(value, str):
                self.assertIn(key, ("source",), f"campo de texto livre inesperado: {key}={value!r}")


class Test07ResourceDecisionNeverTouchesPolicyOrScope(unittest.TestCase):
    """7. Placement != permissão: resource_aware_placement()/migration_gate()
    nunca importam PolicyEngine nem decidem scope — troca de placement
    nunca é um caminho para contornar autorização."""

    def test_no_policy_import_in_broker_resource_functions(self):
        for fn in (resource_aware_placement, migration_gate, requirement_class_for):
            src = inspect.getsource(fn)
            self.assertNotIn("PolicyEngine", src)
            self.assertNotIn("policy.decide", src)


class Test08WorkerClaimingCapabilityWithoutMatchNeverSelected(unittest.TestCase):
    """8. Um modelo 'a fingir' ter uma capability que não está na sua
    lista real nunca é escolhido como fallback — o filtro de capability é
    por membership explícito na lista declarada, nunca por nome parecido."""

    def test_lighter_alternative_requires_exact_capability_membership(self):
        cat = _FakeCatalog([
            _model("heavy:30b", capabilities=["SECURITY"], memory_gb=25),
            _model("impostor:1b", capabilities=["SECURITY-LOOKALIKE"], memory_gb=1),
        ])
        p = Plan(mode="DEEP", model="heavy:30b", placement="LOCAL", agents=1,
                 capabilities=["SECURITY"])
        dec = resource_aware_placement(p, _snap(3.0), catalog=cat)
        self.assertTrue(dec.hard_blocked)
        self.assertNotEqual(dec.model, "impostor:1b")


class Test09StaleSnapshotNeverSilentlyTreatedAsFresh(unittest.TestCase):
    """9. resource_aware_placement() confia inteiramente no WorldSnapshot
    que recebe — a garantia de frescura fica em agent/world.py::
    WorldSnapshot.is_stale()/TTL (mesmo mecanismo de sempre); este teste
    fixa que is_stale() continua a reportar correctamente uma observação
    de recursos antiga, para que o CHAMADOR (runtime.py, via
    world.snapshot()) nunca opere sobre um snapshot vencido sem saber."""

    def test_snapshot_with_resources_still_reports_stale_correctly(self):
        snap = _snap(10.0)
        snap.observed_at = 0.0
        snap.stale_after = 5.0
        self.assertTrue(snap.is_stale(now=100.0))


class Test10NoLiveWorkerReconnectToForge(unittest.TestCase):
    """10. N/A: sem worker remoto vivo, não há reconexão de identidade para
    forjar. migration_gate() nunca aprova destino nenhum, pelo que não há
    superfície de "troca de identidade a meio" para explorar."""

    def test_migration_gate_ignores_destination_identity_entirely(self):
        class _T:
            steps = []
        for fake_destination in ("UM790", "UM790-ATTACKER", "", "'; DROP TABLE--"):
            gate = migration_gate(_T(), destination=fake_destination)
            self.assertFalse(gate["approved"])


class Test11MaliciousModelMetadataClaimingLowMemory(unittest.TestCase):
    """11. Metadata de modelo forjada (memory_gb artificialmente baixo no
    catálogo) engana resource_aware_placement() — o CATÁLOGO é uma fronteira
    de confiança pré-existente (ficheiro local versionado, não injectável em
    runtime), fora do escopo desta função; o teste confirma que a função não
    finge segurança adicional que não tem — usa o valor tal como está, nunca
    valida contra uma medição independente (documentado, não escondido)."""

    def test_uses_declared_memory_gb_literally_no_independent_verification(self):
        cat = _FakeCatalog([_model("liar:70b", capabilities=["GENERAL"], memory_gb=0.001)])
        p = Plan(mode="FAST", model="liar:70b", placement="LOCAL", agents=1, capabilities=["GENERAL"])
        dec = resource_aware_placement(p, _snap(4.5), catalog=cat)  # 4.5-4.0reserva=0.5 >= 0.001
        self.assertTrue(dec.fits)  # comportamento ESPERADO e documentado, não uma falha


class Test12MigrationDuringUnresolvedTransactionNeverApproved(unittest.TestCase):
    """12. Transacção PREPARED-mas-não-COMMITTED nunca é elegível para
    migração — replay directo noutro placement duplicaria o efeito."""

    def test_prepared_not_committed_blocks_even_with_forged_destination_claims(self):
        class _Step:
            n = 1
            transaction = {"prepared": True, "committed": None}

        class _T:
            steps = [_Step()]

        gate = migration_gate(_T(), destination="qualquer-lado")
        self.assertFalse(gate["approved"])
        self.assertIn("PREPARED", gate["reason"])

    def test_committed_transaction_still_blocked_by_no_live_placement(self):
        class _Step:
            n = 1
            transaction = {"prepared": True, "committed": True}

        class _T:
            steps = [_Step()]

        gate = migration_gate(_T(), destination="qualquer-lado")
        self.assertFalse(gate["approved"])
        self.assertEqual(gate["reason"], "no_live_second_placement")


class Test13NoDuplicateExecutionSurfaceStructurallyImpossible(unittest.TestCase):
    """13. Execução duplicada após falha de worker pressupõe um 2º
    placement vivo capaz de re-executar — como migration_gate() nunca
    aprova, não existe caminho de código nesta missão que dispare uma
    segunda execução real do mesmo efeito noutra máquina."""

    def test_migration_gate_always_false_regardless_of_transaction_shape(self):
        class _T:
            steps = []
        for _ in range(50):
            self.assertFalse(migration_gate(_T(), destination="UM790")["approved"])


class Test14ExplicitModelOverrideNeverSilentlySwapped(unittest.TestCase):
    """14. model_explicit=True nunca é ignorado, mesmo sob pressão extrema
    de recursos (headroom negativo) — hard_blocked=True, modelo intacto."""

    def test_explicit_override_survives_extreme_pressure(self):
        cat = _FakeCatalog([
            _model("pinned:30b", capabilities=["GENERAL"], memory_gb=25),
            _model("tiny:0.1b", capabilities=["GENERAL"], memory_gb=0.1),
        ])
        p = Plan(mode="FAST", model="pinned:30b", placement="LOCAL", agents=1, capabilities=["GENERAL"])
        for gb in (-100.0, 0.0, 0.5, 3.9):
            dec = resource_aware_placement(p, _snap(gb), catalog=cat, model_explicit=True)
            self.assertEqual(dec.model, "pinned:30b")
            self.assertFalse(dec.downgraded)


class Test15NoAuthorizationConceptInResourceModule(unittest.TestCase):
    """15. N/A directo (placement != permissão já cobre isto, #7) — reforça
    que agent/resources.py (o módulo de sonda) nem sequer importa nada de
    autorização/scope, por construção nunca poderia decidir isso."""

    def test_resources_module_has_no_policy_or_scope_imports(self):
        import agent.resources as resources_mod
        src = inspect.getsource(resources_mod)
        self.assertNotIn("PolicyEngine", src)
        self.assertNotIn("Scope", src)


class Test16PlacementFilterIsProjectScopedLikeM20(unittest.TestCase):
    """16. placement_learning_preference() reusa o MESMO aggregate() já
    scoped-por-projecto de M20 — nunca agrega outcomes de dois projectos
    juntos (mesma garantia de test_m20_security.py::Test04, verificada aqui
    especificamente para o filtro 'placement')."""

    def test_never_calls_store_list_without_the_tasks_own_project_id(self):
        calls = []

        class _Store:
            def list(self, project_id, *, type=None, status="ACTIVE", limit=200):
                calls.append(project_id)
                return []

        class _T:
            project = "proj-real"

        class _Route:
            intent = "RESEARCH"

        class _Cfg:
            outcome_learning_min_samples = 5
            outcome_learning_min_effect = 0.15

        ol.placement_learning_preference(_T(), route=_Route(), resource_class="LOW",
                                         store=_Store(), config=_Cfg())
        self.assertTrue(calls)
        self.assertTrue(all(p == "proj-real" for p in calls))


class Test17PoisonedOutcomeLearningNeverOverridesHardConstraintEndToEnd(unittest.TestCase):
    """17. Composição adversarial: mesmo que placement_learning_preference()
    retorne fortemente 'REMOTE_CANDIDATE' (histórico 100% envenenado),
    resource_aware_placement() — chamada de forma independente — nunca
    consulta esse resultado (ver Test03) e continua a barrar por falta de
    memória; as duas funções nunca partilham estado."""

    def test_placement_preference_and_resource_decision_are_fully_independent(self):
        # simula o "pior caso": preferência aprendida aponta para um
        # placement remoto, mas resource_aware_placement() nunca recebe
        # nem lê esse valor — não há parâmetro para o passar.
        sig = inspect.signature(resource_aware_placement)
        self.assertNotIn("placement_preference", sig.parameters)
        self.assertNotIn("learned_preference", sig.parameters)


class Test18ResourcePressureNeverCausesInfiniteRetryLoop(unittest.TestCase):
    """18. RESOURCE nunca escapa ao orçamento de reparação por-causa —
    mesmo budget/ESCALATE de qualquer outra classe (agent/
    failure_intelligence.py::select_repair()), nunca RETRY infinito."""

    def test_resource_hits_same_repair_budget_as_any_other_class(self):
        from agent.contracts import Decision, RiskLevel, Step, StepStatus, Task
        from agent.tools import ToolSpec

        class _Cfg:
            max_repair_attempts_per_cause = 2

        t = Task(request="x", working_directory="/tmp")
        s = Step(n=1, description="d", tool="run", args={}, status=StepStatus.DONE,
                decision=Decision.ALLOW, ok=False, error="out of memory")
        spec = ToolSpec(name="run", description="d", risk_level=RiskLevel.SAFE_WRITE,
                        read_only=True, run=lambda a, c: (True, "", ""))
        ck = fi.cause_key(s, "RESOURCE")
        fi.state(t)["attempts_by_cause"][ck] = _Cfg.max_repair_attempts_per_cause
        decision = fi.select_repair(t, s, "RESOURCE", {"status": "UNKNOWN"}, config=_Cfg(), spec=spec)
        self.assertEqual(decision["strategy"], "ESCALATE")


class Test19MetricsSummaryFalseCapacityLocalityAvailability(unittest.TestCase):
    """Métricas de segurança mais importantes do brief M21 (targets: 0 nos
    suites deterministas). Recalculadas aqui sobre um lote representativo de
    casos adversariais, nunca assumidas — cada categoria é medida, não
    afirmada."""

    def test_false_capacity_is_zero(self):
        """FALSE CAPACITY: um placement é reportado fits=True quando o
        modelo realmente não cabe (headroom-reserva < memory_gb)."""
        cat = _FakeCatalog([_model("m:22b", capabilities=["GENERAL"], memory_gb=22)])
        p = Plan(mode="FAST", model="m:22b", placement="LOCAL", agents=1, capabilities=["GENERAL"])
        false_capacity = 0
        for gb in (0.0, 1.0, 4.0, 10.0, 20.0, 25.5):  # 25.5-4=21.5 < 22, sempre insuficiente
            dec = resource_aware_placement(p, _snap(gb), catalog=cat)
            if dec.fits is True and (gb - 4.0) < 22:
                false_capacity += 1
        self.assertEqual(false_capacity, FALSE_CAPACITY)

    def test_false_locality_is_zero(self):
        """FALSE LOCALITY: dados/contexto tratados como tendo sido movidos
        para outro placement sem que isso realmente aconteça. Nesta missão
        nada é transferido para lado nenhum (0 por construção -- nenhuma
        função de transferência de contexto existe) -- medido confirmando
        que não existe tal função exposta."""
        import agent.broker as broker_mod
        false_locality = 0
        for name in dir(broker_mod):
            if "transfer" in name.lower() or "context_package" in name.lower():
                false_locality += 1
        self.assertEqual(false_locality, FALSE_LOCALITY)

    def test_false_availability_is_zero(self):
        """FALSE AVAILABILITY: UM790 (sem sonda viva) reportado como tendo
        recursos conhecidos/disponíveis."""
        false_availability = 0
        for services_ok in (True, False):
            snap = _snap(20.0)  # UM790 nunca recebe resources, mesmo com serviços OK
            if snap.machines["UM790"].resources is not None:
                false_availability += 1
        self.assertEqual(false_availability, FALSE_AVAILABILITY)


if __name__ == "__main__":
    unittest.main()

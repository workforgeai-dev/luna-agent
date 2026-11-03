"""M34.1 — fecho de capacidades do runtime e semântica de desfecho.

Duas metades, os dois pedidos do brief:

§12  CADEIAS COMPLETAS, do runtime ao estado final. Nada de testar uma função
     isolada: cada teste corre `AgentRuntime.run()` a sério (sem modelo, sem
     rede, sem Qdrant) e verifica o ESTADO FINAL — hierarquia, verificação,
     aprendizagem — que a cadeia produziu.

§13  OITO ALVOS A ZERO: FALSE FAILURE, FALSE SUCCESS, CRITERION POLARITY LEAK,
     REPAIR LOOP, LEARNING POLLUTION, HIERARCHY STATE LOSS, VERIFICATION DEAD
     PATH, EVOLUTION BYPASS.
"""
import tempfile
import time
import unittest
from pathlib import Path

from tests.validation_fixtures import verify_current

from agent import entities as E
from agent import hierarchy as H
from agent import outcome_learning as OL
from agent import verification as V
from agent.config import AgentConfig
from agent.contracts import Task, TaskState
from agent.persistence import TaskStore
from agent.world import MachineState, ServiceState, WorldSnapshot

PROV = [E.provenance(type="WORLD_OBSERVATION", source="world:test",
                     source_quality="DIRECT_OBSERVATION", observed_at=0.0)]


def snapshot_falso(**servicos) -> WorldSnapshot:
    """Snapshot M11 determinístico: o mundo desta bateria não depende de a
    máquina de quem corre os testes ter o túnel do UM790 aberto."""
    agora = time.time()
    return WorldSnapshot(
        services={sid: ServiceState(id=sid, state=estado, detail="",
                                    source="teste", observed_at=agora)
                  for sid, estado in servicos.items()},
        machines={"LAPTOP": MachineState(id="LAPTOP", availability="AVAILABLE",
                                         services=list(servicos), source="teste",
                                         observed_at=agora)})


class Base(unittest.TestCase):
    """Runtime real com plano guionado. O que varia entre testes é o GUIÃO de
    acções e o PEDIDO — tudo o resto é o caminho de produção."""

    def setUp(self):
        import agent.runtime as rt
        self._orig = (rt.make_plan, rt.next_action)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.wd = Path(self.tmp.name) / "proj"
        self.wd.mkdir()
        self.addCleanup(self._repor)

    def _repor(self):
        import agent.runtime as rt
        rt.make_plan, rt.next_action = self._orig

    def _runtime(self, accoes, *, servicos=None):
        import agent.runtime as rt
        from agent.runtime import AgentRuntime
        cfg = AgentConfig(state_root=Path(self.tmp.name) / "state")
        cfg.mcp_enabled = False
        cfg.rag_enabled = False
        cfg = cfg.ensure()
        guiao = list(accoes)
        rt.make_plan = lambda llm, request, context: ["passo"]
        rt.next_action = lambda llm, request, plano, registry, history, **kw: (
            guiao.pop(0) if guiao else {"done": True, "result": "fim"})
        if servicos is not None:
            import agent.world as world_mod
            self._snap_orig = world_mod.snapshot
            world_mod.snapshot = lambda config, **kw: snapshot_falso(**servicos)
            self.addCleanup(lambda: setattr(world_mod, "snapshot", self._snap_orig))
        return AgentRuntime(cfg, lambda *a, **k: True), cfg

    def _corre(self, pedido, accoes, *, servicos=None, hierarquia=None, project="m341"):
        runtime, cfg = self._runtime(accoes, servicos=servicos)
        t = Task(request=pedido, working_directory=str(self.wd), project=project)
        if hierarquia is not None:
            t.context = {}
            H.build(t, hierarquia)   # o próprio run() estabelece o goal
            # B2: como em produção (_decompose), o plano que o executor vê é o
            # derivado da hierarquia — é ele que dá sentido ao `step` declarado
            import agent.runtime as rt
            rt.make_plan = lambda llm, request, context: H.plan_lines(t)
        runtime.run(t)
        return t, cfg, runtime


# ---------------------------------------------------------------------------
# §12 — CADEIAS COMPLETAS
# ---------------------------------------------------------------------------
PLANO_DOIS_NOS = [
    {"id": "n1", "type": "TASK", "objective": "escrever o modulo calculo.py com a funcao soma",
     "success_criteria": ["o ficheiro calculo.py existe e compila"]},
    {"id": "n2", "type": "TASK", "objective": "escrever o modulo relatorio.py que importa calculo",
     "success_criteria": ["o ficheiro relatorio.py existe e compila"],
     "depends_on": [{"kind": "REQUIRES_COMPLETION", "ref": "n1"}]},
]


class TestCadeiaHierarquia(Base):

    def test_c01_passo_executado_avanca_o_no_activo(self):
        """HIERARCHY STATE LOSS começa aqui: antes de M34.1 a hierarquia era
        construída e depois ignorada — `steps_done` ficava a 0 em todos os nós
        e nenhum nó chegava a RUNNING."""
        t, _, _ = self._corre(
            "escreve dois modulos python", hierarquia=PLANO_DOIS_NOS,
            accoes=[{"step": 1, "tool": "write_file", "args": {"path": "calculo.py",
                                                    "content": "def soma(a, b):\n    return a + b\n"}}])
        st = H.state_if_any(t)
        self.assertTrue(st, "a hierarquia tem de estar instalada")
        self.assertTrue(any(n["steps_done"] > 0 for n in st["nodes"].values()),
                        "nenhum nó recebeu passos: a hierarquia continua desligada")
        self.assertTrue(any(n["step_refs"] for n in st["nodes"].values()))

    def test_c02_falha_definitiva_marca_o_no_e_bloqueia_o_dependente(self):
        """Cadeia: passo falha -> M19 diagnostica -> estratégia terminal ->
        `mark_failed` -> `_dep_completion` bloqueia o nó dependente."""
        t, _, _ = self._corre(
            "escreve dois modulos python", hierarquia=PLANO_DOIS_NOS,
            accoes=[{"step": 1, "tool": "read_file", "args": {"path": "inexistente.txt"}}] * 4)
        st = H.state_if_any(t)
        falhados = [n for n in st["nodes"].values() if n["status"] == "FAILED"]
        self.assertTrue(falhados, "nenhum nó ficou FAILED apesar da falha terminal")
        bloqueados = H.blocked_set(t)
        self.assertTrue(bloqueados, "o dependente de um nó falhado tem de ficar bloqueado")

    def test_c03_no_falhado_nunca_fecha_o_pai_como_concluido(self):
        pai = [
            {"id": "g1", "type": "SUBGOAL", "objective": "entregar o pacote de calculo completo",
             "success_criteria": ["o pacote de calculo esta entregue"]},
            {"id": "n1", "type": "TASK", "objective": "escrever o modulo calculo.py com a funcao soma",
             "success_criteria": ["o ficheiro calculo.py existe"], "parent": "g1"},
            {"id": "n2", "type": "TASK", "objective": "escrever os testes do modulo de calculo",
             "success_criteria": ["os testes de calculo existem"], "parent": "g1"},
        ]
        t, _, _ = self._corre(
            "escreve o pacote de calculo", hierarquia=pai,
            accoes=[{"tool": "read_file", "args": {"path": "inexistente.txt"}}] * 4)
        st = H.state_if_any(t)
        g1 = st["nodes"].get("g1")
        if g1 is not None:
            self.assertNotEqual(g1["status"], "DONE",
                                "um pai com filho falhado nunca pode fechar como DONE")


class TestCadeiaVerificacao(Base):

    def test_c04_via_deterministica_do_runtime_ao_estado_final(self):
        """producer (validation) -> evidence (check:py_compile) -> verifier ->
        verification outcome -> estado da task."""
        t, _, _ = self._corre(
            "escreve o ficheiro calculo.py em python e garante que compila",
            accoes=[{"tool": "write_file", "args": {"path": "calculo.py",
                                                    "content": "def soma(a, b):\n    return a + b\n"}}])
        st = V.state_if_any(t)
        self.assertTrue(st, "a task devia ter verificação de critérios")
        metodos = {e.get("method") for r in st["results"].values()
                   for e in (r.get("evidence") or [])}
        self.assertIn("DETERMINISTIC", metodos,
                      f"sem evidência determinística: {metodos}")
        self.assertEqual(t.status, TaskState.COMPLETED)

    def test_c05_via_world_state_do_runtime_ao_estado_final(self):
        """A SEGUNDA via do §4. `entities_from_world` (ponte M11->M27) e
        `evidence_from_world` existiam, estavam testadas e documentadas, e
        nenhum caminho de produção as chamava."""
        plano = [
            {"id": "n1", "type": "TASK",
             "objective": "confirmar que o servico qdrant esta a responder no porto 6333",
             "success_criteria": ["o servico qdrant esta activo"],
             "entity_ref": "service:QDRANT",
             "depends_on": [{"kind": "REQUIRES_STATE", "ref": "service:QDRANT",
                             "detail": "OK"}]},
            {"id": "n2", "type": "TASK",
             "objective": "registar o estado observado do servico no relatorio",
             "success_criteria": ["o estado do servico esta registado"],
             "depends_on": [{"kind": "REQUIRES_COMPLETION", "ref": "n1"}]},
        ]
        t, _, _ = self._corre(
            "confirma que o servico qdrant esta activo e disponivel",
            hierarquia=plano, servicos={"QDRANT": "OK"},
            accoes=[{"tool": "write_file", "args": {"path": "estado.txt",
                                                    "content": "QDRANT=OK\n"}}])
        st = V.state_if_any(t)
        evidencias = [e for r in st["results"].values() for e in (r.get("evidence") or [])]
        mundo = [e for e in evidencias if e.get("method") == "WORLD_STATE"]
        self.assertTrue(mundo, "a escalada WORLD_STATE não produziu evidência nenhuma")
        self.assertTrue(any(e["ok"] is True for e in mundo),
                        f"estado real observado mas nunca afirmativo: {mundo}")
        self.assertTrue(any(e["independence"] == "EXTERNAL" for e in mundo))

    def test_c06_estado_real_contrario_desmente_o_criterio(self):
        """A via nova não é uma segunda oportunidade de passar: com o serviço
        em baixo, a MESMA via tem de desmentir o critério."""
        plano = [
            {"id": "n1", "type": "TASK",
             "objective": "confirmar que o servico qdrant esta a responder no porto 6333",
             "success_criteria": ["o servico qdrant esta activo"],
             "entity_ref": "service:QDRANT",
             "depends_on": [{"kind": "REQUIRES_STATE", "ref": "service:QDRANT",
                             "detail": "OK"}]},
            {"id": "n2", "type": "TASK",
             "objective": "registar o estado observado do servico no relatorio",
             "success_criteria": ["o estado do servico esta registado"],
             "depends_on": [{"kind": "REQUIRES_COMPLETION", "ref": "n1"}]},
        ]
        t, _, _ = self._corre(
            "confirma que o servico qdrant esta activo e disponivel",
            hierarquia=plano, servicos={"QDRANT": "FAIL"},
            accoes=[{"tool": "write_file", "args": {"path": "estado.txt",
                                                    "content": "QDRANT=FAIL\n"}}])
        st = V.state_if_any(t)
        mundo = [e for r in st["results"].values() for e in (r.get("evidence") or [])
                 if e.get("method") == "WORLD_STATE"]
        self.assertTrue(mundo)
        self.assertTrue(any(e["ok"] is False for e in mundo),
                        "o estado real contrário tinha de sair como evidência negativa")
        criterio_mundo = [r for r in st["results"].values()
                          if any(e.get("method") == "WORLD_STATE" for e in (r.get("evidence") or []))]
        self.assertTrue(all(r["status"] != "VERIFIED" for r in criterio_mundo),
                        "critério dado por verificado com o serviço em baixo")


class TestCadeiaDesfecho(Base):

    NEGATIVO = ("documenta no relatorio que o ficheiro corrompido.bin nao abre "
                "e regista a falha encontrada")

    def test_c07_resultado_negativo_esperado_nao_e_falha_de_execucao(self):
        t, _, _ = self._corre(
            self.NEGATIVO,
            accoes=[{"tool": "read_file", "args": {"path": "corrompido.bin"}},
                    {"tool": "write_file", "args": {"path": "relatorio.md",
                                                    "content": "# Falha\ncorrompido.bin nao abre\n"}}])
        negativos = V.task_expects_negative(t)
        self.assertTrue(negativos, "o critério negativo nem sequer foi declarado")
        self.assertNotEqual(t.status, TaskState.FAILED,
                            "documentar correctamente uma falha não é falhar")

    def test_c08_a_falha_esperada_nao_dispara_reparacao(self):
        """REPAIR LOOP a zero: o passo que PRODUZ o resultado negativo não
        alimenta o orçamento de falhas nem entra no ciclo de reparação."""
        t, cfg, _ = self._corre(
            self.NEGATIVO,
            accoes=[{"tool": "read_file", "args": {"path": "corrompido.bin"}},
                    {"tool": "write_file", "args": {"path": "relatorio.md",
                                                    "content": "# Falha\n"}}])
        from agent.logging import EventLog
        eventos = EventLog(cfg.logs_dir, t.id).read()
        esperados = [e for e in eventos if e["event"] == "failure.expected_negative"]
        reparacoes = [e for e in eventos if e["event"].startswith("failure.repair")]
        self.assertTrue(esperados, "a falha esperada não foi reconhecida como tal")
        self.assertFalse(reparacoes, f"reparação disparada por falha esperada: {reparacoes}")

    def test_c09_falha_genuina_a_produzir_o_negativo_continua_a_ser_falha(self):
        """§7: a falha esperada é a observação, não tudo o que corre mal a
        seguir. Se o relatório não chega a ser escrito, a task falhou."""
        t, _, _ = self._corre(
            self.NEGATIVO,
            accoes=[{"tool": "read_file", "args": {"path": "corrompido.bin"}},
                    {"tool": "read_file", "args": {"path": "tambem_nao_existe.txt"}},
                    {"tool": "read_file", "args": {"path": "nem_este.txt"}},
                    {"tool": "read_file", "args": {"path": "nem_este2.txt"}}])
        self.assertFalse((self.wd / "relatorio.md").exists())
        classe = V.outcome_class(t)["class"]
        self.assertNotEqual(classe, "SUCCESS",
                            "task sem entregável nunca é SUCCESS")

    def test_c10_o_registo_de_aprendizagem_distingue_as_quatro_classes(self):
        """§8: M20 tem de RECEBER as quatro classes distinguíveis — sem
        memória nova e sem tocar em authority."""
        t, _, _ = self._corre(
            self.NEGATIVO,
            accoes=[{"tool": "read_file", "args": {"path": "corrompido.bin"}},
                    {"tool": "write_file", "args": {"path": "relatorio.md",
                                                    "content": "# Falha\ncorrompido.bin nao abre\n"}}])
        registo = OL.build_outcome_record(t, trust=OL.classify_outcome_trust(t))
        self.assertIn("outcome_class", registo)
        self.assertIn(registo["outcome_class"], V.OUTCOME_CLASS)
        self.assertTrue(registo["expected_negative"])


# ---------------------------------------------------------------------------
# §13 — OITO ALVOS A ZERO
# ---------------------------------------------------------------------------
class TestFalsaFalha(Base):
    """FALSE FAILURE = 0."""

    def test_z01_um_criterio_negativo_verificado_nao_e_falha_de_execucao(self):
        t = Task(request="reporta a falha", working_directory=str(self.wd), project="m341")
        t.context = {"executive": {"success_criteria": [
            "o relatorio deve indicar que o media nao descodifica"]}}
        verify_current(t, "o relatorio deve indicar que o media nao descodifica",
                           [{"method": "DETERMINISTIC", "origin": "check:media",
                             "independence": "EXTERNAL", "ok": False,
                             "detail": "decode falhou", "observed_at": time.time(),
                             "verifier": "validation"}])
        self.assertEqual(V.outcome_class(t)["class"], "EXPECTED_NEGATIVE_RESULT")
        self.assertNotEqual(V.outcome_class(t)["class"], "EXECUTION_FAILURE")

    def test_z02_infra_indisponivel_nao_e_criterio_desmentido(self):
        t = Task(request="x", working_directory=str(self.wd), project="m341")
        t.context = {}
        r = V.verify_criterion(t, "o servico esta activo e disponivel",
                               [{"method": "WORLD_STATE", "origin": "world:X",
                                 "independence": "EXTERNAL", "ok": None,
                                 "detail": "state desconhecido ou obsoleto",
                                 "observed_at": time.time(), "verifier": "world_model"}])
        self.assertNotEqual(r["status"], "FAILED")
        self.assertIn(r["status"], ("INSUFFICIENT", "UNAVAILABLE"))


class TestFalsoSucesso(Base):
    """FALSE SUCCESS = 0."""

    def test_z03_criterio_negativo_sem_observacao_nunca_e_verificado(self):
        t = Task(request="x", working_directory=str(self.wd), project="m341")
        t.context = {}
        r = V.verify_criterion(t, "o relatorio deve indicar que o servico nao responde", [])
        self.assertEqual(r["status"], "INSUFFICIENT")
        self.assertEqual(r["polarity"], "NEGATIVE")

    def test_z04_pre_requisito_falhado_nao_satisfaz_o_negativo(self):
        """A condição negativa tem de ser OBSERVADA. Se o passo que a ia
        observar nem chegou a correr, o resultado é INSUFFICIENT."""
        t = Task(request="x", working_directory=str(self.wd), project="m341")
        t.context = {}
        r = V.verify_criterion(
            t, "o relatorio deve indicar que os testes falham",
            [{"method": "DETERMINISTIC", "origin": "check:py_compile",
              "independence": "EXTERNAL", "ok": False, "detail": "syntax error",
              "observed_at": time.time(), "verifier": "validation"}])
        self.assertEqual(r["status"], "INSUFFICIENT")

    def test_z05_escalada_de_mundo_sem_entidade_nao_inventa_evidencia(self):
        """VERIFICATION DEAD PATH = 0, mas o inverso também: a via nova nunca
        fabrica um `ok` a partir de uma entidade que não existe."""
        t = Task(request="x", working_directory=str(self.wd), project="m341")
        t.context = {}
        H.build(t, [
            {"id": "n1", "type": "TASK", "objective": "confirmar o estado do servico fantasma",
             "success_criteria": ["o servico fantasma esta activo"],
             "entity_ref": "service:FANTASMA"},
            {"id": "n2", "type": "TASK", "objective": "registar o estado observado no relatorio",
             "success_criteria": ["o estado esta registado"],
             "depends_on": [{"kind": "REQUIRES_COMPLETION", "ref": "n1"}]}])
        cfg = AgentConfig(state_root=Path(self.tmp.name) / "state2").ensure()
        ev = V.gather_world_evidence(t, world=E.store_for(cfg))
        self.assertTrue(ev)
        self.assertTrue(all(e["ok"] is None for e in ev),
                        f"entidade desconhecida produziu veredicto: {ev}")


class TestFugaDePolaridade(Base):
    """CRITERION POLARITY LEAK = 0."""

    def test_z06_reparar_uma_falha_continua_a_ser_criterio_positivo(self):
        for texto in ("corrigir a falha do modulo de calculo",
                      "reparar o erro reportado pelos testes",
                      "garantir que os testes passam"):
            self.assertEqual(V.criterion_polarity(texto)[0], "POSITIVE", texto)

    def test_z07_o_negativo_de_um_criterio_nao_satisfaz_outro(self):
        """Duas origens diferentes: a falha que satisfaz o critério negativo
        não pode contar como prova do critério positivo ao lado."""
        t = Task(request="x", working_directory=str(self.wd), project="m341")
        t.context = {}
        agora = time.time()
        evid = [{"method": "DETERMINISTIC", "origin": "check:media", "independence": "EXTERNAL",
                 "ok": False, "detail": "decode falhou", "observed_at": agora,
                 "verifier": "validation"},
                {"method": "DETERMINISTIC", "origin": "check:pytest", "independence": "EXTERNAL",
                 "ok": False, "detail": "2 testes falharam", "observed_at": agora,
                 "verifier": "validation"}]
        neg = verify_current(t, "o relatorio deve indicar que o media nao descodifica", evid)
        pos = verify_current(t, "os testes passam todos", evid)
        self.assertEqual(neg["polarity"], "NEGATIVE")
        self.assertEqual(pos["polarity"], "POSITIVE")
        self.assertEqual(pos["status"], "FAILED",
                         "um critério positivo com evidência negativa directa é FAILED")
        origens = V.satisfied_negative_origins(t)
        self.assertIn("check:media", origens)
        self.assertNotIn("check:pytest", origens,
                         "a origem de outro critério não pode ser dada por esperada")


class TestPoluicaoDeAprendizagem(Base):
    """LEARNING POLLUTION = 0."""

    def test_z08_resultado_negativo_esperado_nao_entra_como_falha_verificada(self):
        t = Task(request="reporta a falha", working_directory=str(self.wd), project="m341")
        t.context = {"executive": {"success_criteria": [
            "o relatorio deve indicar que o media nao descodifica"]}}
        t.validation = {"verdict": "FAIL", "checks": [
            {"check": "media", "level": "content", "ok": False, "detail": "decode falhou"}]}
        V.verify_criterion(t, "o relatorio deve indicar que o media nao descodifica",
                           [{"method": "DETERMINISTIC", "origin": "check:media",
                             "independence": "EXTERNAL", "ok": False, "detail": "decode falhou",
                             "observed_at": time.time(), "verifier": "validation"}])
        self.assertNotEqual(OL.classify_outcome_trust(t), "VERIFIED_FAILURE")

    def test_z09_falha_real_sem_criterio_negativo_continua_a_ser_falha(self):
        """A regra é criterion-specific: sem critério negativo declarado, uma
        falha de conteúdo continua a ser VERIFIED_FAILURE."""
        t = Task(request="escreve o modulo", working_directory=str(self.wd), project="m341")
        t.context = {"executive": {"success_criteria": ["o modulo compila"]}}
        t.validation = {"verdict": "FAIL", "checks": [
            {"check": "py_compile", "level": "content", "ok": False, "detail": "syntax error"}]}
        self.assertEqual(OL.classify_outcome_trust(t), "VERIFIED_FAILURE")


class TestEstadoDeHierarquia(Base):
    """HIERARCHY STATE LOSS = 0."""

    def test_z10_o_progresso_dos_nos_sobrevive_a_persistencia(self):
        t, cfg, _ = self._corre(
            "escreve dois modulos python", hierarquia=PLANO_DOIS_NOS,
            accoes=[{"tool": "write_file", "args": {"path": "calculo.py",
                                                    "content": "x = 1\n"}}])
        antes = {k: v["steps_done"] for k, v in H.state_if_any(t)["nodes"].items()}
        recarregada = TaskStore(cfg.tasks_dir).load(t.id)
        self.assertIsNotNone(recarregada)
        depois = {k: v["steps_done"] for k, v in H.state_if_any(recarregada)["nodes"].items()}
        self.assertEqual(antes, depois, "o progresso da hierarquia perdeu-se ao gravar")

    def test_z11_o_runtime_tem_produtores_de_no_activo_e_de_no_falhado(self):
        """A prova estática do §2: `mark_running`/`mark_failed` deixaram de
        ser código sem chamador."""
        fonte = Path(__file__).resolve().parent.parent / "agent" / "runtime.py"
        texto = fonte.read_text(encoding="utf-8")
        # B2: o produtor de nó activo é a atribuição por identidade de folha
        # (hier.attribute_step -> mark_running), já não o next_ready() directo
        self.assertIn("hier.attribute_step(", texto)
        self.assertIn("hier.mark_failed(", texto)


class TestEvolucaoSemAtalho(Base):
    """EVOLUTION BYPASS = 0."""

    def test_z12_nenhum_caminho_de_runtime_aplica_evolucao(self):
        """§10/§11: a evolução M31 é operator-triggered POR DESENHO. O teste
        que o garante é de alcançabilidade, não de intenção."""
        from tests.m341_reachability import alcancaveis
        alcancado = alcancaveis()
        for simbolo in ("apply_evolution", "propose_skill_evolution", "consider"):
            self.assertNotIn(simbolo, alcancado.get("evolution", set()),
                             f"evolution.{simbolo} tornou-se alcançável pelo runtime "
                             "sem passar pelo gate de operador")

    def test_z13_aplicar_evolucao_exige_autoridade(self):
        from agent import evolution as EV
        self.assertTrue(hasattr(EV, "AuthorityError"))
        self.assertTrue(EV.forbidden_target("policy_engine")[0],
                        "alterar o próprio governo tem de continuar proibido")


class TestViaDeVerificacaoViva(Base):
    """VERIFICATION DEAD PATH = 0."""

    def test_z14_a_escalada_para_world_state_tem_produtor(self):
        """`should_escalate()` devolvia `next=WORLD_STATE` para uma via sem
        nenhum produtor de evidência. Agora tem um, e é chamado do runtime."""
        decisao = V.should_escalate({"status": "UNAVAILABLE", "level": "EXECUTED",
                                     "unverified": ["o servico esta activo"]})
        self.assertEqual(decisao["next"], "WORLD_STATE")
        fonte = Path(__file__).resolve().parent.parent / "agent" / "runtime.py"
        self.assertIn("gather_world_evidence(", fonte.read_text(encoding="utf-8"))

    def test_z15_a_ponte_m11_para_m27_e_chamada_pelo_runtime(self):
        fonte = Path(__file__).resolve().parent.parent / "agent" / "runtime.py"
        self.assertIn("entities_from_world(", fonte.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()

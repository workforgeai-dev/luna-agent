"""M36.3b — RECOVERY INTELLIGENCE: RESEARCH + EMPTY ACTION.

DOIS DEFEITOS PROVADOS, corrigidos em conjunto porque partilham a mesma raiz
(uma deliberação registada como se fosse acção), mas mantidos SEPARADOS no
código e aqui:

  A. RESEARCH era no-op. UNKNOWN -> RESEARCH -> build_repair_action() devolve
     None -> nenhum ramo no runtime -> uma tentativa do orçamento gasta -> a
     segunda ocorrência da mesma causa escalava. Contrato novo: RESEARCH só
     pode ser escolhido se existir investigação determinística aplicável, e
     essa investigação corre mesmo, ali, produzindo OBSERVAÇÃO.

  B. Acção vazia do planeador era tratada como tool desconhecida (Step FAILED
     com tool "") ou, no caso de erro de parsing, como `{"done": True}` — ou
     seja, um erro de formato acabava a task COMPLETED com resultado vazio.
     Contrato novo: o output mínimo válido é `{"done": true, ...}` ou
     `{"tool": "<nome>", ...}`; tudo o resto é violação de contrato do
     PLANEADOR, sem Step, sem `n`, sem failure intelligence de passo.

PROPRIEDADES DEMONSTRADAS (referidas por letra em cada teste):
  A. RESEARCH => existe acção de investigação determinística
  B. sem investigação => UNKNOWN não gasta orçamento de reparação
  C. acção vazia != falha de ferramenta
  D. acção vazia != conclusão bem sucedida
  E. erro de parsing != done
  F. done explícito => caminho de conclusão inalterado
  G. evidência de research != evidência de verificação (M29/M36)
"""
import os
import tempfile
import threading
import unittest
from pathlib import Path

os.environ.setdefault("AI_MEMORY", "0")
os.environ.setdefault("AI_DOCUMENTS", "0")
os.environ.setdefault("AI_RAG", "0")

import agent.runtime as rt_mod                                  # noqa: E402
import agent.team as team_mod                                   # noqa: E402
from agent import epistemic                                     # noqa: E402
from agent import failure_intelligence as fi                    # noqa: E402
from agent import planner as planner_mod                        # noqa: E402
from agent import verification                                  # noqa: E402
from agent.broker import Plan                                   # noqa: E402
from agent.config import AgentConfig                            # noqa: E402
from agent.contracts import (Autonomy, Decision, RiskLevel, Step,  # noqa: E402
                             StepStatus, Task, TaskState)
from agent.logging import EventLog                              # noqa: E402
from agent.planner import PARSE_ERROR_KEY, validate_action      # noqa: E402
from agent.routing import Route                                 # noqa: E402
from agent.runtime import AgentRuntime                          # noqa: E402
from agent.team import TeamCoordinator                          # noqa: E402
from agent.tools import ToolContext, ToolSpec                   # noqa: E402

_ORIG = (rt_mod.make_plan, rt_mod.next_action, team_mod.next_action)


def tearDownModule():
    # o monkeypatch de módulo sobrevive ao ficheiro e contamina os seguintes
    # em ordem alfabética (mesma nota de test_agent.py/test_team.py).
    rt_mod.make_plan, rt_mod.next_action, team_mod.next_action = _ORIG


def _task(wd="/tmp"):
    return Task(request="corrige o bug", working_directory=wd)


def _step(n=1, tool="run", args=None, ok=False, error="", output="", exit_code=None,
          status=StepStatus.FAILED, decision=Decision.ALLOW):
    s = Step(n=n, description="d", tool=tool, args=args if args is not None else {"command": "x"},
             status=status, decision=decision, ok=ok, error=error, exit_code=exit_code)
    s.output = output
    return s


def _spec(name="run", read_only=False, idempotent=None):
    return ToolSpec(name=name, description="d", risk_level=RiskLevel.SAFE_WRITE,
                    read_only=read_only, run=lambda a, c: (True, "", ""), idempotent=idempotent)


class _Cfg:
    max_repair_attempts_per_cause = 2


# as seis formas EXIGIDAS pelo brief como violação de contrato, e as duas
# formas mínimas que TÊM de continuar válidas.
ACCOES_VAZIAS = ({}, {"tool": None}, {"tool": ""}, {"done": False},
                 {"tool": None, "args": {}}, {"done": False, "tool": None})
ACCOES_VALIDAS = ({"done": True}, {"tool": "run"})


def _runtime(tmp, actions, *, confirm=True, max_violations=None, max_steps=None):
    """AgentRuntime real com make_plan/next_action mockados (mesmo padrão de
    tests/test_m19_exit_code.py::TestCadeiaReal)."""
    cfg = AgentConfig(state_root=Path(tmp) / "state")
    cfg.mcp_enabled = False
    cfg.rag_enabled = False
    cfg = cfg.ensure()
    if max_violations is not None:
        cfg.max_planner_violations = max_violations
    if max_steps is not None:
        cfg.max_steps = max_steps
    seq = list(actions)
    rt_mod.make_plan = lambda llm, request, context: ["passo"]

    def fake_next(llm, request, plan_, registry, history, knowledge="", task_type="planning"):
        return seq.pop(0) if seq else {"done": True, "result": "fim"}

    rt_mod.next_action = fake_next
    return AgentRuntime(cfg, lambda step, decision: confirm)


def _corre(tmp, actions, **kw):
    runtime = _runtime(tmp, actions, **kw)
    eventos = []
    runtime.progress = lambda ev, **f: eventos.append((ev, f))
    task = runtime.run(Task(request="corrige o bug", working_directory=tmp))
    return task, eventos


# ===========================================================================
# PARTE A — RESEARCH (9 casos)
# ===========================================================================
class TestResearchContract(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.tctx = ToolContext(working_directory=Path(self.tmp.name))
        self.cfg = _Cfg()

    def tearDown(self):
        self.tmp.cleanup()

    def _after(self, task, step, spec=None):
        return fi.after_step_failure(task, step, spec=spec or _spec(), tctx=self.tctx,
                                     config=self.cfg)

    # -- R1..R3: a porta de entrada ----------------------------------------
    def test_r1_unknown_sem_sonda_escala_a_primeira_ocorrencia(self):
        """[A][B] Sem canal por ler e sem caminho a observar, não há
        investigação possível: ESCALATE já na primeira ocorrência, com razão
        explícita, e o orçamento de reparação fica intacto."""
        t = _task()
        s = _step(error="rebentou e não digo porquê")
        out = self._after(t, s)
        self.assertEqual(out["strategy"], "ESCALATE")
        self.assertIn("sem investigação determinística", out["reason"])
        self.assertIsNone(out["research"])
        self.assertEqual(fi.state(t)["attempts_by_cause"], {})
        self.assertEqual(fi.state(t).get("research_by_cause", {}), {})

    def test_r2_path_por_observar_torna_research_legitimo(self):
        """[A] `path_exists` é observação do MUNDO — informação que
        classify_failure(), que só lê texto de erro, nunca teve."""
        t = _task()
        s = _step(tool="read_file", args={"path": "nao_existe.txt"})
        self.assertEqual(fi.available_investigations(t, s, tctx=self.tctx), ["path_exists"])
        d = fi.select_repair(t, s, "UNKNOWN", {"status": "UNKNOWN"}, config=self.cfg,
                             spec=_spec("read_file", read_only=True), tctx=self.tctx)
        self.assertEqual(d["strategy"], "RESEARCH")
        self.assertIn("path_exists", d["reason"])

    def test_r3_stdout_nao_e_sonda_nenhuma(self):
        """[A][H] stdout é um canal SEM contrato (eco de configuração,
        documentação, diagnóstico, tudo misturado). Depois da auditoria não
        oferece investigação nenhuma: sem caminho a observar, UNKNOWN escala."""
        t = _task()
        s = _step(output="algo correu mal, ver acima")
        self.assertEqual(fi.available_investigations(t, s, tctx=self.tctx), [])
        d = fi.select_repair(t, s, "UNKNOWN", {"status": "UNKNOWN"}, config=self.cfg,
                             spec=_spec(), tctx=self.tctx)
        self.assertEqual(d["strategy"], "ESCALATE")

    # -- R4..R5: a investigação produz MESMO informação nova ----------------
    def test_r4_investigacao_reclassifica_para_precondition_e_repara(self):
        """[A] evidence-first completo: UNKNOWN -> observar -> reclassificar
        -> escolher reparação outra vez, tudo na MESMA ocorrência. RESEARCH
        nunca sai de after_step_failure() como desfecho."""
        t = _task()
        s = _step(tool="read_file", args={"path": "nao_existe.txt"})
        out = self._after(t, s, spec=_spec("read_file", read_only=True))
        self.assertNotEqual(out["strategy"], "RESEARCH")
        self.assertEqual(out["failure_class"], "PRECONDITION")
        self.assertIn("path_exists(nao_existe.txt)=False", out["research"]["findings"])

    def test_r5_a_reclassificacao_vem_da_cascata_do_stderr(self):
        """[A] a única reclassificação automática que sobrevive vem de
        observar o MUNDO (path_exists); o texto continua a ser classificado
        pela cascata de classify_failure(), mas só sobre step.error, o canal que a tool
        reserva para diagnóstico."""
        t = _task()
        s = _step(tool="read_file", args={"path": "existe.txt"},
                  error="Traceback...\nMemoryError: out of memory\n")
        Path(self.tmp.name, "existe.txt").write_text("x", encoding="utf-8")
        out = self._after(t, s, spec=_spec("read_file", read_only=True))
        self.assertEqual(out["failure_class"], "RESOURCE")
        self.assertEqual(out["strategy"], "REFRESH_STATE")
        self.assertIsNone(out["research"], "classe já nomeada: nada a investigar")

    # -- R6..R8: semântica do orçamento ------------------------------------
    def test_r6_investigar_nao_gasta_orcamento_de_reparacao(self):
        """[B] attempts_by_cause conta ACÇÕES DE REPARAÇÃO EXECUTADAS. Uma
        investigação read-only não reparou nada e tem contador próprio."""
        t = _task()
        Path(self.tmp.name, "existe.txt").write_text("x", encoding="utf-8")
        s = _step(tool="read_file", args={"path": "existe.txt"},
                  error="rebentou e não digo porquê")
        out = self._after(t, s, spec=_spec("read_file", read_only=True))
        self.assertEqual(out["research"]["findings"], ["path_exists(existe.txt)=True"])
        self.assertEqual(out["strategy"], "ESCALATE", "observou, não encontrou causa: escala")
        self.assertEqual(fi.state(t)["attempts_by_cause"], {})
        self.assertEqual(fi.state(t)["research_by_cause"], {"read_file:UNKNOWN:": 1})

    def test_r7_reparacao_concreta_continua_a_gastar_orcamento(self):
        """[B] o outro lado: a acção de reparação REAL (a que produz uma tool
        call) continua a contar — senão não havia protecção de ciclo nenhuma."""
        t = _task()
        p = Path(self.tmp.name) / "existe.txt"
        p.write_text("x", encoding="utf-8")
        s = _step(tool="read_file", args={"path": "existe.txt"},
                  error="connection refused ao ler")
        out = self._after(t, s, spec=_spec("read_file", read_only=True))
        self.assertEqual(out["failure_class"], "INFRASTRUCTURE")
        self.assertEqual(out["strategy"], "RETRY")
        self.assertIsNotNone(out["action"])
        self.assertEqual(fi.state(t)["attempts_by_cause"], {"read_file:INFRASTRUCTURE:": 1})

    def test_r8_a_mesma_causa_nao_e_investigada_duas_vezes(self):
        """[A][B] sem este contador, deixar de gastar orçamento abria um ciclo
        infinito de investigar a mesma causa sem nunca reparar nada."""
        t = _task()
        Path(self.tmp.name, "existe.txt").write_text("x", encoding="utf-8")
        sp = _spec("read_file", read_only=True)
        args = {"path": "existe.txt"}
        primeiro = self._after(t, _step(n=1, tool="read_file", args=args, error="?"), spec=sp)
        segundo = self._after(t, _step(n=2, tool="read_file", args=args, error="?"), spec=sp)
        self.assertEqual(primeiro["strategy"], "ESCALATE")
        self.assertEqual(segundo["strategy"], "ESCALATE")
        self.assertIsNone(segundo["research"], "a segunda ocorrência não volta a investigar")
        self.assertEqual(fi.state(t)["research_by_cause"]["read_file:UNKNOWN:"], 1)

    # -- R9: fronteira epistémica ------------------------------------------
    def test_r9_evidencia_de_research_nunca_e_evidencia_de_verificacao(self):
        """[G] investigar porque é que um passo falhou não pode, por nenhum
        caminho, tornar um requisito VERIFIED."""
        t = _task()
        s = _step(tool="read_file", args={"path": "nao_existe.txt"}, output="e mais isto")
        out = self._after(t, s, spec=_spec("read_file", read_only=True))
        evs = [epistemic.state(t)["evidence"][i] for i in out["research"]["evidence_ids"]]
        self.assertTrue(evs)
        for ev in evs:
            self.assertEqual(ev["type"], "DETERMINISTIC_CHECK")
            self.assertEqual(ev["source_quality"], "DIRECT_OBSERVATION")
            self.assertTrue(ev["source"].startswith("failure_intelligence:research:"))
        self.assertEqual(verification.state_if_any(t), {},
                         "research não abre, não toca e não preenche estado de verificação")
        self.assertNotIn("verification", t.context)


# ===========================================================================
# PARTE B — EMPTY ACTION (12 casos)
# ===========================================================================
class TestEmptyActionContract(unittest.TestCase):
    """O contrato ao nível da função de validação: puro, determinístico, uma
    única definição partilhada pelas duas portas (runtime e team)."""

    def test_e1_objeto_vazio_e_violacao(self):
        v = validate_action({})
        self.assertEqual(v["kind"], "EMPTY_ACTION")
        self.assertIn("sem chave 'tool'", v["reason"])

    def test_e2_tool_null_e_violacao(self):
        self.assertEqual(validate_action({"tool": None})["kind"], "EMPTY_ACTION")

    def test_e3_tool_vazia_ou_so_espacos_e_violacao(self):
        for a in ({"tool": ""}, {"tool": "   "}, {"tool": "\n"}):
            with self.subTest(a=a):
                self.assertEqual(validate_action(a)["kind"], "EMPTY_ACTION")

    def test_e4_done_false_sozinho_e_violacao(self):
        v = validate_action({"done": False})
        self.assertEqual(v["kind"], "EMPTY_ACTION")
        self.assertIn("'done': false", v["reason"])

    def test_e5_tool_null_com_args_e_violacao(self):
        # args preenchidos não salvam uma acção que não nomeia ferramenta
        # nenhuma: continua a não haver nada para executar.
        self.assertEqual(validate_action({"tool": None, "args": {"path": "x"}})["kind"],
                         "EMPTY_ACTION")

    def test_e6_done_false_com_tool_null_e_violacao(self):
        self.assertEqual(validate_action({"done": False, "tool": None})["kind"], "EMPTY_ACTION")

    def test_e7_as_duas_formas_minimas_validas_passam(self):
        """[F] o contrato é sobre o MÍNIMO válido, não sobre riqueza: nenhum
        campo extra é exigido a quem respeita uma das duas formas."""
        for a in ACCOES_VALIDAS + ({"done": True, "result": "feito"},
                                   {"thought": "t", "tool": "run", "args": {"command": "ls"}}):
            with self.subTest(a=a):
                self.assertIsNone(validate_action(a))

    def test_e8_tipos_impossiveis_nao_rebentam_a_porta(self):
        for a in (None, [], "done", 7, {"tool": ["run"]}, {"tool": 3}):
            with self.subTest(a=a):
                v = validate_action(a)
                self.assertEqual(v["kind"], "EMPTY_ACTION")
                self.assertTrue(v["reason"])

    def test_e9_acao_vazia_nao_cria_step_nem_gasta_numero_de_passo(self):
        """[C] a violação não cria Step de execução, não incrementa `n` e o
        passo seguinte é o número 1 — o ledger não fica com um buraco."""
        with tempfile.TemporaryDirectory() as tmp:
            task, _ = _corre(tmp, [{"tool": None}, {"tool": "run", "args": {"command": "true"}}])
            self.assertEqual([s.n for s in task.steps], [1])
            self.assertEqual(task.steps[0].tool, "run")

    def test_e10_acao_vazia_nao_entra_como_falha_de_ferramenta(self):
        """[C] não é um Step FAILED, não passa por failure intelligence de
        passo, não gasta orçamento de causa nenhuma."""
        with tempfile.TemporaryDirectory() as tmp:
            task, _ = _corre(tmp, [{}, {"done": True, "result": "ok"}])
            self.assertEqual(task.steps, [])
            st = task.context.get("failure", {})
            self.assertEqual(st.get("attempts_by_cause", {}), {})
            self.assertEqual(st.get("repairs", []), [])

    def test_e11_acao_vazia_produz_diagnostico_explicito(self):
        """[C] observável em três sítios: estado persistido, evento de
        progresso, e o history que o próprio planeador vê a seguir."""
        with tempfile.TemporaryDirectory() as tmp:
            task, eventos = _corre(tmp, [{"done": False}, {"done": True, "result": "ok"}])
            pv = task.context["failure"]["planner_violations"]
            self.assertEqual(pv["total"], 1)
            self.assertEqual(pv["consecutive"], 0, "a acção válida seguinte fecha a série")
            self.assertEqual(pv["last"]["kind"], "EMPTY_ACTION")
            self.assertIn("planner_invalid", [e for e, _ in eventos])

    def test_e12_violacoes_consecutivas_falham_a_task_sem_fingir_conclusao(self):
        """[D] o corte existe e é explícito: nem loop infinito, nem
        `COMPLETED` com resultado vazio."""
        with tempfile.TemporaryDirectory() as tmp:
            task, _ = _corre(tmp, [{"tool": ""}] * 6, max_violations=3)
            self.assertEqual(task.status, TaskState.FAILED)
            self.assertEqual(task.steps, [])
            self.assertEqual(task.result, "")
            self.assertTrue(any("fora de contrato" in e for e in task.errors), task.errors)
            self.assertEqual([e["kind"] for e in task.error_records], ["planner"])

    def test_e13_tool_desconhecida_continua_a_ser_falha_de_passo(self):
        """[C] a fronteira do outro lado: uma tool com NOME que não existe no
        registry continua a produzir Step FAILED e failure intelligence — o
        contrato novo não a engole. São defeitos diferentes: escolher mal uma
        ferramenta, e não nomear ferramenta nenhuma."""
        with tempfile.TemporaryDirectory() as tmp:
            task, _ = _corre(tmp, [{"tool": "ferramenta_que_nao_existe", "args": {}},
                                   {"done": True, "result": "ok"}])
            self.assertEqual(len(task.steps), 1)
            self.assertEqual(task.steps[0].status, StepStatus.FAILED)
            self.assertIn("tool desconhecida", task.steps[0].error)
            self.assertEqual(task.context["failure"].get("planner_violations",
                                                         {"total": 0})["total"], 0)


class TestParseErrorContract(unittest.TestCase):

    def test_p1_parse_falhado_nunca_devolve_done(self):
        """[E] `{"done": True, "result": "(planner não devolveu ação válida)"}`
        transformava um erro de FORMATO numa conclusão deliberada."""
        class _LLM:
            def complete(self, messages, task="planning", temperature=0.1, **kw):
                return "não sei fazer isso, desculpa"

            def complete_resilient(self, messages, task="general", **kw):
                return self.complete(messages, task=task, **kw)

        a = planner_mod.next_action(_LLM(), "pedido", ["passo"], {}, [])
        self.assertNotIn("done", a)
        self.assertIn(PARSE_ERROR_KEY, a)
        self.assertIn("desculpa", a[PARSE_ERROR_KEY])

    def test_p2_parse_error_e_uma_categoria_distinta_de_acao_vazia(self):
        """[E] a distinção é observável de propósito: só PARSE_ERROR diz que o
        problema está no FORMATO da resposta, não na escolha."""
        v = validate_action({PARSE_ERROR_KEY: "texto solto"})
        self.assertEqual(v["kind"], "PARSE_ERROR")
        self.assertIn("JSON válido", v["reason"])
        self.assertIn("PARSE_ERROR", planner_mod.ACTION_VIOLATION_KIND)

    def test_p3_parse_error_no_loop_real_nao_completa_a_task(self):
        """[D][E] fim-a-fim: o planeador devolve prosa, a task não fica
        COMPLETED com resultado vazio nem inventa um passo."""
        with tempfile.TemporaryDirectory() as tmp:
            task, _ = _corre(tmp, [{PARSE_ERROR_KEY: "isto não era JSON"}] * 4,
                             max_violations=2)
            self.assertEqual(task.status, TaskState.FAILED)
            self.assertEqual(task.result, "")
            self.assertEqual(task.steps, [])
            self.assertEqual(task.context["failure"]["planner_violations"]["last"]["kind"],
                             "PARSE_ERROR")

    def test_p4_done_explicito_continua_a_completar_normalmente(self):
        """[F] o caminho de conclusão fica byte-a-byte como estava: quem diz
        done=true termina, com o seu resultado."""
        with tempfile.TemporaryDirectory() as tmp:
            task, _ = _corre(tmp, [{"done": True, "result": "trabalho feito"}])
            self.assertEqual(task.result, "trabalho feito")
            self.assertNotEqual(task.status, TaskState.FAILED)
            self.assertNotIn("planner_violations", task.context.get("failure", {}))


class TestRuntimeTeamParity(unittest.TestCase):
    """As duas portas usam a MESMA função de validação. Um papel de equipa não
    pode ter um contrato de planeador mais permissivo do que o agente sozinho."""

    def _team(self, tmp, actions):
        runtime = _runtime(tmp, [])
        seq = list(actions)

        def fake_next(llm, request, plan_, registry, history, knowledge="", task_type="planning"):
            return seq.pop(0) if seq else {"done": True, "result": "fim"}

        team_mod.next_action = fake_next
        runtime._exec_route = Route(intent="CODING", capabilities=["CODING"], matched=[], forced=False)
        runtime._broker_plan = Plan(mode="FAST", model="m-test", placement="LOCAL",
                                    agents=1, capabilities=["CODING"])
        task = Task(request="corrige o bug", working_directory=tmp, autonomy=Autonomy.STANDARD)
        task.context = {"team_mode": 1, "surface": "ai"}
        task.plan = ["passo"]
        coord = TeamCoordinator(runtime, EventLog(Path(tmp) / "logs", task.id))
        hist, cancelled, completed = coord._run_role(
            task, coord.log, role="SPECIALIST", capability="CODING",
            focus="f", history=[], budget=4)
        return task, hist, completed

    def test_t1_mesma_validacao_semantica_nas_duas_portas(self):
        for a in ACCOES_VAZIAS:
            with self.subTest(a=a):
                self.assertIsNotNone(validate_action(a))
        with tempfile.TemporaryDirectory() as tmp:
            task, hist, _ = self._team(tmp, [{"tool": None}, {"done": True}])
            self.assertEqual(task.steps, [], "[C] também aqui: sem Step, sem número de passo")
            self.assertEqual(task.context["failure"]["planner_violations"]["last"]["kind"],
                             "EMPTY_ACTION")
            self.assertEqual([h["tool"] for h in hist], ["(planner)"])

    def test_t2_papel_desiste_sem_fingir_que_terminou(self):
        """[D] esgotado o limite, o papel devolve completed=False — o
        coordenador publica REQUEST_TOOL em vez de dar a missão por feita."""
        with tempfile.TemporaryDirectory() as tmp:
            task, hist, completed = self._team(tmp, [{}, {}, {}, {}])
            self.assertFalse(completed)
            self.assertEqual(task.steps, [])
            self.assertGreaterEqual(task.context["failure"]["planner_violations"]["total"], 3)


# ===========================================================================
# PARTE C + PARTE E — ADVERSARIAL (4 casos)
# ===========================================================================
class TestAdversarial(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.tctx = ToolContext(working_directory=Path(self.tmp.name))
        self.cfg = _Cfg()

    def tearDown(self):
        self.tmp.cleanup()

    def test_a1_false_research_nenhuma_classe_escolhe_research_sem_sonda(self):
        """[A] varredura sobre TODA a taxonomia, com e sem sonda disponível:
        RESEARCH só aparece quando available_investigations() não é vazio."""
        for cls in fi.FAILURE_CLASS:
            for s in (_step(), _step(output="há aqui texto por ler")):
                with self.subTest(cls=cls, sonda=bool(s.output)):
                    t = _task()
                    d = fi.select_repair(t, s, cls, {"status": "UNKNOWN"}, config=self.cfg,
                                         spec=_spec(), tctx=self.tctx)
                    if d["strategy"] == "RESEARCH":
                        self.assertTrue(fi.available_investigations(t, s, tctx=self.tctx))
        # e no pipeline completo RESEARCH nunca é sequer um desfecho
        for s in (_step(), _step(output="há aqui texto por ler")):
            out = fi.after_step_failure(_task(), s, spec=_spec(), tctx=self.tctx, config=self.cfg)
            self.assertNotEqual(out["strategy"], "RESEARCH")

    def test_a2_false_failure_acao_vazia_nao_conta_como_falha_de_execucao(self):
        """[C] PARTE C: uma acção vazia NÃO entra no caminho UNKNOWN ->
        RESEARCH. São problemas diferentes — um é do planeador, o outro é de
        um passo que executou e falhou."""
        with tempfile.TemporaryDirectory() as tmp:
            task, _ = _corre(tmp, [{"tool": ""}, {"done": True, "result": "ok"}])
            st = task.context["failure"]
            self.assertEqual(st.get("research_by_cause", {}), {})
            self.assertEqual(st.get("diagnoses", {}), {})
            self.assertEqual(st.get("attempts_by_cause", {}), {})
            self.assertEqual(st["planner_violations"]["total"], 1)
            execstate = task.context.get("execution", {})
            self.assertEqual(execstate.get("consecutive_failures", 0), 0,
                             "não é uma falha de execução e não alimenta detect_stagnation")

    def test_a3_false_completion_nem_parse_error_nem_acao_vazia_completam(self):
        """[D][E][F] as três formas lado a lado, no MESMO loop real."""
        casos = (({PARSE_ERROR_KEY: "prosa"}, TaskState.FAILED, ""),
                 ({"done": False}, TaskState.FAILED, ""),
                 ({"done": True, "result": "feito"}, None, "feito"))
        for accao, estado, result in casos:
            with self.subTest(accao=accao), tempfile.TemporaryDirectory() as tmp:
                task, _ = _corre(tmp, [accao] * 3, max_violations=2)
                self.assertEqual(task.result, result)
                if estado is not None:
                    self.assertEqual(task.status, estado)
                else:
                    self.assertNotEqual(task.status, TaskState.FAILED)

    def test_a4_research_nunca_executa_nada_nem_contorna_policy(self):
        """[A][G] a investigação é SÓ leitura: nunca reexecuta a tool, nunca
        chama o modelo, nunca escreve no mundo. E um passo recusado pela
        policy (DENY) não ganha investigação nenhuma por esta via — continua
        a não ter call site de failure intelligence."""
        t = _task()
        chamou = []
        spec = ToolSpec(name="read_file", description="d", risk_level=RiskLevel.SAFE_WRITE,
                        read_only=True, run=lambda a, c: chamou.append(a) or (True, "", ""))
        s = _step(tool="read_file", args={"path": "nao_existe.txt"},
                  output="out of memory algures")
        antes = sorted(p.name for p in Path(self.tmp.name).iterdir())
        fi.investigate_unknown(t, s, spec=spec, tctx=self.tctx)
        self.assertEqual(chamou, [], "investigar não reexecuta a ferramenta")
        self.assertEqual(sorted(p.name for p in Path(self.tmp.name).iterdir()), antes)
        negado = _step(tool="read_file", args={"path": "nao_existe.txt"},
                       status=StepStatus.SKIPPED, decision=Decision.DENY)
        out = fi.after_step_failure(_task(), negado, spec=spec, tctx=self.tctx, config=self.cfg)
        self.assertEqual(out["failure_class"], "AUTHORIZATION")
        self.assertEqual(out["strategy"], "STOP", "policy recusou: pára, não investiga à volta")
        self.assertIsNone(out["research"])


# ===========================================================================
# PARTE F — CORRECÇÃO DOS 3 MAJORS DA AUDITORIA DE M36.3b
#
#   M1. stdout_scan convertia texto INCIDENTAL (configuração ecoada, uma
#       linha de documentação, um stack trace antigo) em causa de falha forte
#       o suficiente para escolher reparação. Corrigido por REMOÇÃO: stdout
#       não tem contrato, e não existe no sistema nenhuma fonte estruturada
#       que distinga stdout diagnóstico de stdout funcional (_is_red_test_
#       result() reconhece um RESULTADO DE TESTES, não uma causa). Fica só a
#       sonda path_exists, que lê o sistema de ficheiros, não prosa.
#   M2. {"done": true, "tool": "x"} passava a porta e o loop deixava `done`
#       ganhar em silêncio. Agora é AMBIGUOUS_ACTION: sem precedência, sem
#       execução. `done` FALSY continua normalizado como ausência de done.
#   M3. O Team usava o contador PARTILHADO de task.context['failure'] como
#       orçamento e gastava orçamento de ACÇÕES com violações. Agora cada
#       papel tem contador próprio, separado do orçamento de acções, e o
#       limite vem do ponto único fi.planner_violation_limit().
#
# PROPRIEDADES (referidas por letra em cada teste):
#   A. stdout incidental => nenhuma mudança de estratégia de reparação
#   B. done + tool => violação de contrato do planeador
#   C. planner violation != execution step
#   D. planner violation != consumo de max_steps
#   E. orçamento de planner é local à unidade de deliberação
#   F. violação do papel A != orçamento do papel B
#   G. resume começa com orçamento de planner limpo
#   H. o mesmo contrato lógico no runtime e no Team
# ===========================================================================

TOOL_VALIDA = {"tool": "list_dir", "args": {"path": "."}}


def _coord(tmp, por_papel, *, max_violations=None, gate=None):
    """TeamCoordinator real com next_action mockado POR PAPEL — é o papel que
    escolhe a sequência, extraído do prefixo que _run_role() põe no request.
    Sem isto não há forma de provar isolamento entre papéis: um mock global
    devolve a mesma fila aos dois e o contador partilhado passava despercebido."""
    runtime = _runtime(tmp, [], max_violations=max_violations)
    seqs = {papel: list(accoes) for papel, accoes in por_papel.items()}

    def fake_next(llm, request, plan_, registry, history, knowledge="", task_type="planning"):
        papel = request.split("[PAPEL: ", 1)[1].split(" —", 1)[0]
        if gate is not None:
            gate(papel)
        seq = seqs[papel]
        return seq.pop(0) if seq else {"done": True, "result": "fim"}

    team_mod.next_action = fake_next
    runtime._exec_route = Route(intent="CODING", capabilities=["CODING"], matched=[], forced=False)
    runtime._broker_plan = Plan(mode="FAST", model="m-test", placement="LOCAL",
                                agents=1, capabilities=["CODING"])
    task = Task(request="corrige o bug", working_directory=tmp, autonomy=Autonomy.STANDARD)
    task.context = {"team_mode": 1, "surface": "ai"}
    task.plan = ["passo"]
    return TeamCoordinator(runtime, EventLog(Path(tmp) / "logs", task.id)), task


def _papel(coord, task, papel, budget=4):
    return coord._run_role(task, coord.log, role=papel, capability="CODING",
                           focus="f", history=[], budget=budget)


# --- M1 ---------------------------------------------------------------------
class TestM1StdoutIncidental(unittest.TestCase):
    """stdout é um canal SEM contrato: contém o que a ferramenta quis escrever,
    incluindo prosa sobre falhas que NÃO aconteceram neste passo."""

    # cada um destes é um contra-exemplo reproduzível da auditoria: texto que
    # a cascata de padrões reconheceria como causa se lhe fosse aplicado.
    INCIDENTAIS = {
        "config_ecoada": "Config aplicada: timeout=30s, retries=3\nservidor pronto",
        "documentacao": "NOTA: se vir 'connection refused', verifique se o serviço está a correr",
        "stacktrace_antigo": ('Traceback (most recent call last):\n'
                              '  File "run.py", line 12, in <module>\n'
                              'MemoryError: out of memory (corrida de ontem, já resolvida)'),
        "varias_causas": ("connection refused\nout of memory\n"
                          "no route to host\nquota exceeded"),
        "stdout_grande": ("linha de log irrelevante\n" * 4000) + "connection refused",
    }

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.tctx = ToolContext(working_directory=Path(self.tmp.name))
        self.cfg = _Cfg()

    def tearDown(self):
        self.tmp.cleanup()

    def _desfecho(self, **kw):
        """after_step_failure() num Task LIMPO — o desfecho não pode depender
        de estado acumulado por uma corrida anterior."""
        s = _step(**kw)
        out = fi.after_step_failure(_task(), s, spec=_spec(), tctx=self.tctx, config=self.cfg)
        return {k: out[k] for k in ("strategy", "failure_class", "research")}

    def test_stdout_incidental_does_not_reclassify(self):
        """[A] um timeout LEGÍTIMO (stderr) com stdout incidental tem de dar
        exactamente o mesmo desfecho que o mesmo timeout sem stdout nenhum.
        Igualdade, não semelhança: se o stdout mudasse um único campo, tinha
        voltado a ser uma fonte de causa."""
        erro = "Command timed out after 30s"
        base = self._desfecho(error=erro)
        for nome, texto in self.INCIDENTAIS.items():
            with self.subTest(stdout=nome):
                self.assertEqual(self._desfecho(error=erro, output=texto), base)
                self.assertIsNone(base["research"], "sem sonda estruturada não há investigação")

    def test_stdout_documentation_does_not_reclassify(self):
        """[A] o caso que a auditoria usou como prova: uma linha de
        DOCUMENTAÇÃO que menciona 'connection refused' virava INFRASTRUCTURE e
        escolhia REFRESH_STATE. Agora fica UNKNOWN e escala — e a falha
        continua a ser vista por um humano, que é o desfecho honesto."""
        d = self._desfecho(output=self.INCIDENTAIS["documentacao"])
        self.assertEqual(d["failure_class"], "UNKNOWN")
        self.assertEqual(d["strategy"], "ESCALATE")
        self.assertIsNone(d["research"])
        # e a cascata continua a reconhecer o MESMO texto quando vem do canal
        # que TEM contrato — não foi o reconhecedor que se estragou.
        self.assertEqual(self._desfecho(error="connection refused")["failure_class"],
                         "INFRASTRUCTURE")

    def test_stdout_stacktrace_does_not_reclassify(self):
        """[A] um stack trace ANTIGO impresso pela ferramenta não é a causa do
        passo de agora: 'MemoryError: out of memory' no stdout não pode gerar
        RESOURCE nem uma reparação de recurso."""
        d = self._desfecho(output=self.INCIDENTAIS["stacktrace_antigo"])
        self.assertEqual(d["failure_class"], "UNKNOWN")
        self.assertNotIn(d["strategy"], ("RETRY", "REFRESH_STATE", "CORRECT_ARGUMENTS",
                                         "REVALIDATE", "ALTERNATIVE_TOOL"),
                         "stdout incidental => no new repair strategy")
        self.assertIsNone(d["research"])

    def test_stdout_no_research_without_structured_probe(self):
        """[A] varredura: sem sonda estruturada aplicável, available_
        investigations() é vazio, RESEARCH nunca é escolhido e nenhuma causa
        entra em research_by_cause — inclusive com stdout vazio e stderr cheio
        (onde a classificação continua a funcionar) e com stdout enorme."""
        casos = [("stdout vazio, stderr cheio", {"error": "connection refused em 127.0.0.1:5432"},
                  "INFRASTRUCTURE"),
                 ("várias causas no stdout", {"output": self.INCIDENTAIS["varias_causas"]},
                  "UNKNOWN"),
                 ("stdout grande", {"output": self.INCIDENTAIS["stdout_grande"]}, "UNKNOWN"),
                 ("tudo vazio", {}, "UNKNOWN")]
        for nome, kw, classe in casos:
            with self.subTest(caso=nome):
                t, s = _task(), _step(**kw)
                self.assertEqual(fi.available_investigations(t, s, tctx=self.tctx), [])
                out = fi.after_step_failure(t, s, spec=_spec(), tctx=self.tctx, config=self.cfg)
                self.assertEqual(out["failure_class"], classe)
                self.assertNotEqual(out["strategy"], "RESEARCH")
                self.assertIsNone(out["research"])
                self.assertEqual(fi.state(t)["research_by_cause"], {})

    def test_path_exists_still_researches(self):
        """[A] a remoção foi cirúrgica: a sonda que lê o SISTEMA DE FICHEIROS
        continua a investigar, a reclassificar e a não gastar orçamento de
        reparação. E um UNKNOWN sem path nenhum escala em vez de inventar."""
        Path(self.tmp.name, "existe.txt").write_text("x", encoding="utf-8")
        t = _task()
        s = _step(tool="read_file", args={"path": "existe.txt"},
                  output=self.INCIDENTAIS["documentacao"])
        self.assertEqual(fi.available_investigations(t, s, tctx=self.tctx), ["path_exists"])
        out = fi.after_step_failure(t, s, spec=_spec("read_file", read_only=True),
                                    tctx=self.tctx, config=self.cfg)
        self.assertEqual(out["research"]["findings"], ["path_exists(existe.txt)=True"])
        self.assertIsNone(out["research"]["reclassified"], "o ficheiro existe: nada a reclassificar")
        self.assertEqual(out["strategy"], "ESCALATE")
        self.assertEqual(fi.state(t)["research_by_cause"], {"read_file:UNKNOWN:": 1})
        self.assertEqual(fi.state(t)["attempts_by_cause"], {}, "investigar não é reparar")
        # e quando o ficheiro NÃO existe a sonda produz causa a sério
        t2 = _task()
        out2 = fi.after_step_failure(t2, _step(tool="read_file", args={"path": "nao_existe.txt"}),
                                     spec=_spec("read_file", read_only=True),
                                     tctx=self.tctx, config=self.cfg)
        self.assertEqual(out2["research"]["reclassified"], "PRECONDITION")
        self.assertEqual(out2["failure_class"], "PRECONDITION")
        # UNKNOWN sem path: nada a investigar -> ESCALATE
        t3 = _task()
        out3 = fi.after_step_failure(t3, _step(tool="read_file", args={}),
                                     spec=_spec("read_file", read_only=True),
                                     tctx=self.tctx, config=self.cfg)
        self.assertEqual(out3["strategy"], "ESCALATE")
        self.assertIsNone(out3["research"])


# --- M2 ---------------------------------------------------------------------
class TestM2DoneToolAmbiguity(unittest.TestCase):
    """As duas formas do contrato são mutuamente exclusivas. Pedir as duas não
    é uma acção com precedência — é uma contradição, e não se executa."""

    def test_done_and_tool_is_invalid(self):
        """[B] done truthy + tool utilizável = AMBIGUOUS_ACTION, em qualquer
        ordem de chaves e com ou sem args. done truthy com tool INUTILIZÁVEL
        não é contradição nenhuma: não há ferramenta nomeada."""
        invalidos = ({"done": True, "tool": "run"},
                     {"done": True, "tool": "run", "args": {"command": "ls"}},
                     {"tool": "run", "done": True},
                     {"done": 1, "tool": "run"},
                     {"done": "sim", "tool": " run "})
        for a in invalidos:
            with self.subTest(accao=a):
                v = validate_action(a)
                self.assertIsNotNone(v)
                self.assertEqual(v["kind"], "AMBIGUOUS_ACTION")
                self.assertIn("run", v["reason"])
        for a in ({"done": True}, {"done": True, "tool": None}, {"done": True, "tool": ""},
                  {"done": True, "tool": "   "}, {"done": True, "result": "feito"}):
            with self.subTest(valida=a):
                self.assertIsNone(validate_action(a), "done sem ferramenta nomeada continua válido")
        self.assertIn("AMBIGUOUS_ACTION", planner_mod.ACTION_VIOLATION_KIND)

    def test_invalid_done_tool_never_executes(self):
        """[B][C] nos DOIS caminhos reais: a ferramenta não corre, não há Step,
        não há efeito no mundo, e a task não termina por causa do `done` que
        vinha agarrado. Sonda com efeito observável — um ficheiro que só
        existiria se a ferramenta tivesse corrido."""
        ambigua = {"done": True, "tool": "write_file",
                   "args": {"path": "prova.txt", "content": "nunca"}}
        with tempfile.TemporaryDirectory() as tmp:
            task, _ = _corre(tmp, [ambigua, {"done": True, "result": "ok"}])
            self.assertFalse(Path(tmp, "prova.txt").exists(), "a ferramenta NÃO pode ter corrido")
            self.assertEqual(task.steps, [], "[C] sem execução não há passo")
            pv = task.context["failure"]["planner_violations"]
            self.assertEqual(pv["last"]["kind"], "AMBIGUOUS_ACTION")
            self.assertEqual(task.result, "ok", "o done SEGUINTE, esse sim, termina")
        with tempfile.TemporaryDirectory() as tmp:
            coord, task = _coord(tmp, {"SPECIALIST": [ambigua, {"done": True, "result": "ok"}]})
            _, _, completed = _papel(coord, task, "SPECIALIST")
            self.assertFalse(Path(tmp, "prova.txt").exists())
            self.assertEqual(task.steps, [])
            self.assertTrue(completed)
            self.assertEqual(task.context["failure"]["planner_violations"]["last"]["kind"],
                             "AMBIGUOUS_ACTION")

    def test_done_false_tool_contract(self):
        """[B] NORMALIZAÇÃO EXPLÍCITA, decidida e documentada em
        agent/planner.py: `done` falsy é AUSÊNCIA de done, logo
        {"done": false, "tool": "x"} é uma acção de ferramenta válida — é o
        que a gramática de ACTION_SYSTEM já implica e o que o loop sempre
        fez. Só a COEXISTÊNCIA com done TRUTHY é recusada."""
        for a in ({"done": False, "tool": "run"}, {"tool": "run", "done": False},
                  {"done": None, "tool": "run"}, {"done": 0, "tool": "run"},
                  {"done": "", "tool": "run"}, {"done": False, "tool": "run", "args": {}}):
            with self.subTest(accao=a):
                self.assertIsNone(validate_action(a))
        # e sem ferramenta nomeada, done falsy continua a ser acção vazia
        self.assertEqual(validate_action({"done": False})["kind"], "EMPTY_ACTION")
        self.assertEqual(validate_action({"done": False, "tool": None})["kind"], "EMPTY_ACTION")
        # no loop real a ferramenta corre mesmo, sem violação nenhuma
        with tempfile.TemporaryDirectory() as tmp:
            task, _ = _corre(tmp, [dict(TOOL_VALIDA, done=False), {"done": True, "result": "ok"}])
            self.assertEqual([s.tool for s in task.steps], ["list_dir"])
            self.assertEqual(fi.state(task).get("planner_violations", {}).get("total", 0), 0,
                             "uma acção válida não regista violação nenhuma")

    def test_parse_error_precedence(self):
        """[B] a ordem dos kinds é determinística e observável: PARSE_ERROR
        (não houve JSON) vem ANTES de tudo, mesmo que o objecto sintético
        trouxesse done e tool; AMBIGUOUS_ACTION (houve acção a mais) vem antes
        de EMPTY_ACTION (não houve acção nenhuma)."""
        casos = (({PARSE_ERROR_KEY: "prosa"}, "PARSE_ERROR"),
                 ({PARSE_ERROR_KEY: "prosa", "done": True}, "PARSE_ERROR"),
                 ({PARSE_ERROR_KEY: "prosa", "done": True, "tool": "run"}, "PARSE_ERROR"),
                 ({PARSE_ERROR_KEY: "prosa", "tool": "run"}, "PARSE_ERROR"),
                 ({"done": True, "tool": "run"}, "AMBIGUOUS_ACTION"),
                 ({"done": False, "tool": None}, "EMPTY_ACTION"),
                 ("já não é um objecto", "EMPTY_ACTION"),
                 (None, "EMPTY_ACTION"))
        for a, kind in casos:
            with self.subTest(accao=a):
                self.assertEqual(validate_action(a)["kind"], kind)
        # no loop real: um parse error com done agarrado não completa a task
        with tempfile.TemporaryDirectory() as tmp:
            task, _ = _corre(tmp, [{PARSE_ERROR_KEY: "prosa", "done": True, "result": "mentira"}] * 3,
                             max_violations=2)
            self.assertEqual(task.status, TaskState.FAILED)
            self.assertEqual(task.result, "")
            self.assertEqual(task.steps, [])


# --- M3 ---------------------------------------------------------------------
class TestM3PlannerBudgetParity(unittest.TestCase):
    """Uma violação de contrato do planeador não é um passo de execução, não
    gasta max_steps, e o seu orçamento é LOCAL à unidade de deliberação (uma
    corrida do runtime, um papel do Team) — nunca herdado nem partilhado."""

    def test_runtime_planner_budget_does_not_consume_steps(self):
        """[C][D] max_steps=2 e QUATRO violações antes de trabalhar: se as
        violações gastassem passos, a task morria sem executar nada. Tem de
        executar a ferramenta e terminar normalmente."""
        with tempfile.TemporaryDirectory() as tmp:
            accoes = [{}, {"tool": None}, {PARSE_ERROR_KEY: "prosa"}, {"tool": "  "},
                      TOOL_VALIDA, {"done": True, "result": "ok"}]
            task, _ = _corre(tmp, accoes, max_violations=5, max_steps=2)
            self.assertEqual(task.result, "ok")
            self.assertNotEqual(task.status, TaskState.FAILED)
            self.assertEqual([s.tool for s in task.steps], ["list_dir"],
                             "[D] 4 violações + 1 passo com max_steps=2")
            self.assertEqual(task.context["failure"]["planner_violations"]["total"], 4)
            self.assertEqual(task.context.get("execution", {}).get("consecutive_failures", 0), 0,
                             "[C] violação não alimenta o controlador de execução")

    def test_team_planner_budget_does_not_consume_action_budget(self):
        """[C] o orçamento do papel conta ACÇÕES emitidas, não deliberações
        falhadas. Com budget=2 e uma violação pelo meio, o papel continua a ter
        as suas duas acções — antes desta correcção o `for _ in range(budget)`
        gastava um passo de investigação que o papel nunca chegou a fazer."""
        with tempfile.TemporaryDirectory() as tmp:
            coord, task = _coord(tmp, {"SPECIALIST": [{}, TOOL_VALIDA, {},
                                                      {"done": True, "result": "ok"}]})
            _, cancelled, completed = _papel(coord, task, "SPECIALIST", budget=2)
            self.assertFalse(cancelled)
            self.assertTrue(completed, "o papel chegou ao seu done")
            self.assertEqual([s.tool for s in task.steps], ["list_dir"])
            self.assertEqual(task.context["failure"]["planner_violations"]["total"], 2)

    def test_team_role_budgets_are_isolated(self):
        """[F] max_planner_violations=2. O papel B queima o SEU orçamento
        inteiro primeiro; o papel A, a seguir, tem o seu orçamento intacto e
        termina. Antes, o corte vinha do contador partilhado em
        task.context['failure'] e A morria pelas violações de B."""
        with tempfile.TemporaryDirectory() as tmp:
            coord, task = _coord(tmp, {"B": [{}, {}],
                                       "A": [{}, TOOL_VALIDA, {"done": True, "result": "ok"}]},
                                 max_violations=2)
            _, _, completed_b = _papel(coord, task, "B")
            self.assertFalse(completed_b, "B atinge o próprio limite e desiste honestamente")
            self.assertEqual(task.context["failure"]["planner_violations"]["consecutive"], 2)
            _, _, completed_a = _papel(coord, task, "A")
            self.assertTrue(completed_a, "[F] A não foi esgotado por B")
            self.assertEqual([s.tool for s in task.steps], ["list_dir"])
            self.assertEqual(task.context["failure"]["planner_violations"]["total"], 3)

    def test_interleaved_roles_do_not_share_violation_counter(self):
        """[F] os dois papéis em PARALELO, com as vezes forçadas na ordem
        exigida: A violation / B violation / A tool / B violation / A done.
        B chega ao seu limite (2) e A continua — o entrelaçado é o caso em que
        um contador partilhado falha de forma mais difícil de ver."""
        turnos = ["A", "B", "A", "B", "A"]
        idx = [0]
        cond = threading.Condition()

        def gate(papel):
            with cond:
                if not cond.wait_for(lambda: idx[0] < len(turnos) and turnos[idx[0]] == papel,
                                     timeout=10):
                    raise AssertionError(f"impasse à espera da vez de {papel} (turno {idx[0]})")
                idx[0] += 1
                cond.notify_all()

        with tempfile.TemporaryDirectory() as tmp:
            coord, task = _coord(tmp, {"A": [{}, TOOL_VALIDA, {"done": True, "result": "ok"}],
                                       "B": [{}, {}]},
                                 max_violations=2, gate=gate)
            res = {}

            def corre(papel):
                try:
                    res[papel] = _papel(coord, task, papel)
                except BaseException as exc:                      # noqa: BLE001
                    res[papel] = exc

            fios = [threading.Thread(target=corre, args=(p,), daemon=True) for p in ("A", "B")]
            for f in fios:
                f.start()
            for f in fios:
                f.join(timeout=30)
                self.assertFalse(f.is_alive(), "papel bloqueado: contrato de orçamento partilhado?")
            for papel, r in res.items():
                if isinstance(r, BaseException):
                    self.fail(f"papel {papel} rebentou: {r!r}")
            self.assertTrue(res["A"][2], "[F] A termina apesar das violações de B")
            self.assertFalse(res["B"][2], "B atinge o SEU limite")
            self.assertEqual([s.tool for s in task.steps], ["list_dir"])
            self.assertEqual(task.context["failure"]["planner_violations"]["total"], 3)

    def test_resume_does_not_inherit_planner_budget(self):
        """[E][G] estado histórico com o limite JÁ excedido: uma nova unidade
        de deliberação (uma corrida do runtime, um papel do Team) começa com
        orçamento limpo. O estado continua a registar tudo — para diagnóstico,
        nunca como orçamento activo. É por isto que o módulo deixou de
        exportar um predicado 'esgotado?' sobre o estado."""
        self.assertFalse(hasattr(fi, "planner_violations_exhausted"),
                         "o estado persistido não pode voltar a ser lido como orçamento")
        with tempfile.TemporaryDirectory() as tmp:
            runtime = _runtime(tmp, [TOOL_VALIDA, {"done": True, "result": "ok"}], max_violations=2)
            task = Task(request="corrige o bug", working_directory=tmp)
            for _ in range(5):
                fi.record_planner_violation(task, kind="EMPTY_ACTION", reason="corrida anterior")
            self.assertGreaterEqual(fi.state(task)["planner_violations"]["consecutive"], 2)
            task = runtime.run(task)
            self.assertEqual(task.result, "ok")
            self.assertEqual([s.tool for s in task.steps], ["list_dir"])
        with tempfile.TemporaryDirectory() as tmp:
            coord, task = _coord(tmp, {"SPECIALIST": [TOOL_VALIDA, {"done": True, "result": "ok"}]},
                                 max_violations=2)
            for _ in range(5):
                fi.record_planner_violation(task, kind="EMPTY_ACTION", reason="papel anterior")
            _, _, completed = _papel(coord, task, "SPECIALIST")
            self.assertTrue(completed)
            self.assertEqual([s.tool for s in task.steps], ["list_dir"])

    def test_team_and_runtime_have_same_contract(self):
        """[H] a MESMA sequência nos dois caminhos produz o mesmo contrato
        observável: mesmos passos executados, mesma contagem de violações,
        mesmo kind registado, e conclusão nos dois casos."""
        accoes = [{}, TOOL_VALIDA, {"done": True, "tool": "write_file"},
                  {"done": True, "result": "ok"}]

        def observavel(task):
            pv = task.context["failure"]["planner_violations"]
            return ([s.tool for s in task.steps], pv["total"], pv["last"]["kind"],
                    pv["consecutive"])

        with tempfile.TemporaryDirectory() as tmp:
            task_rt, _ = _corre(tmp, list(accoes), max_violations=3)
            self.assertEqual(task_rt.result, "ok")
        with tempfile.TemporaryDirectory() as tmp:
            coord, task_tm = _coord(tmp, {"SPECIALIST": list(accoes)}, max_violations=3)
            _, _, completed = _papel(coord, task_tm, "SPECIALIST")
            self.assertTrue(completed)
        self.assertEqual(observavel(task_rt), observavel(task_tm))
        self.assertEqual(observavel(task_rt)[1:3], (2, "AMBIGUOUS_ACTION"))
        # e o limite é lido do MESMO ponto único nos dois caminhos
        self.assertEqual(fi.planner_violation_limit(coord.rt.config), 3)


if __name__ == "__main__":
    unittest.main()

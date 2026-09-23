"""M36.1 — o contrato de conclusão, mecanicamente observável.

Três proposições, e cada estado terminal afirma exactamente uma:

    COMPLETED   prova TOTAL      toda a obrigação declarada tem via de prova
                                 conhecida E prova positiva, directa,
                                 não-stale e suficiente
    INCOMPLETE  prova EM FALTA   a execução acabou sem prova bastante, e nada
                                 foi refutado
    FAILED      REFUTAÇÃO        há evidência directa negativa sobre uma
                                 obrigação relevante

E as duas distinções que o contrato existe para não deixar colapsar:

    INCOMPLETE ≠ FAILED     ausência de prova não é prova de ausência
    UNPROVEN ≠ UNPROVABLE   ter via de prova e não a ter corrido pede uma
                            execução; não ter via nenhuma pede CÓDIGO. A
                            projecção grosseira é a mesma, a acção é oposta

Os testes chamam as funções de produção — `gate_completion`,
`AgentRuntime._estado_terminal`, `sync_completion_from_task` — pela ordem real
do runtime (verificação → estado terminal → sincronização). Nenhum reimplementa
a regra que está a verificar.
"""
import tempfile
import unittest
from pathlib import Path

from agent.contracts import Task, TaskState
from agent.executive import (_PROVA_POR_REQUISITO, establish_goal,
                             requirement_covered, requirement_criterion,
                             sync_completion_from_task)
from agent.logging import EventLog
from agent.routing import Route
from agent.verification import (completion_gaps, gate_completion,
                                uncovered_requirements)

# Um entregável e nada mais: o requisito que o sistema SABE provar, sem
# cláusula de conteúdo a arrastar uma segunda obrigação para o meio.
PEDIDO_PROVAVEL = "analisa o projeto e escreve RELATORIO.md com o resumo"
CRIT_RELATORIO = "entregável RELATORIO.md existe"
# Dois entregáveis, cada um com cláusula de formato: 2 requisitos cobertos
# (existência) e 2 por cobrir (conteúdo), que é a mistura do piloto M35.
PEDIDO_MISTO = (
    "corrige o que estiver errado e no fim escreve dois ficheiros: "
    "RELATORIO.md com uma linha por problema encontrado no formato "
    "`ficheiro: problema -> correccao`, e INVENTARIO.md com uma linha por "
    "modulo do pacote no formato `modulo: N funcoes`.")
CRIT_INVENTARIO = "entregável INVENTARIO.md existe"


def _task(request: str) -> Task:
    t = Task(request=request, working_directory="/tmp")
    establish_goal(t, Route(intent="CODING", capabilities=["CODING"],
                            matched=["projeto"], forced=False))
    return t


def _task_geral(request: str) -> Task:
    """O caminho legado: sem domínio a atribuir critérios verificáveis, o
    estado executivo fica sem `success_criteria` e o gate cala-se — que é
    exactamente onde as duas sondas do auditor entraram."""
    t = Task(request=request, working_directory="/tmp")
    establish_goal(t, Route(intent="GENERAL", capabilities=["GENERAL"],
                            matched=["projeto"], forced=False))
    return t


def _r(criterio: str, status: str, **extra) -> dict:
    return {"criterion": criterio, "status": status, "evidence": [],
            "reason": "teste", **extra}


def _resultados(task: Task, *resultados: dict) -> Task:
    """A verificação CORREU e produziu estes resultados. Keyed pelo critério,
    como em tests/test_m35_requirements.py — o gate itera `.values()` e casa
    por `r["criterion"]`, nunca pela chave."""
    task.context["verification"] = {"results": {r["criterion"]: r for r in resultados}}
    return task


def _gaps(task: Task, classe: str) -> list[dict]:
    return [g for g in completion_gaps(task) if g["gap_class"] == classe]


class _ComRuntime(unittest.TestCase):
    """Um AgentRuntime real, partilhado: `_estado_terminal` é a função de
    produção e é ela que tem de ser exercitada, não uma cópia da sua tabela."""

    @classmethod
    def setUpClass(cls):
        from agent.config import AgentConfig
        from agent.runtime import AgentRuntime
        cls._tmp = tempfile.TemporaryDirectory()
        cfg = AgentConfig(state_root=Path(cls._tmp.name) / "state")
        cfg.mcp_enabled = False
        cfg.rag_enabled = False
        cls.runtime = AgentRuntime(cfg.ensure(), lambda *a, **k: True)
        cls.logs = Path(cls._tmp.name) / "logs"

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def _terminal(self, task: Task) -> TaskState:
        return self.runtime._estado_terminal(task, EventLog(self.logs, task.id))

    def _eventos(self, task: Task) -> list[dict]:
        log = EventLog(self.logs, task.id)
        estado = self.runtime._estado_terminal(task, log)
        return [estado, log.read()]


class TestProvaTotal(_ComRuntime):
    """1. PROVEN → COMPLETED. A obrigação tem via de prova e a prova está
    feita: é o único caminho para o sucesso, e continua aberto."""

    def test_obrigacao_verificada_conclui(self):
        t = _resultados(_task(PEDIDO_PROVAVEL), _r(CRIT_RELATORIO, "VERIFIED"))
        v = gate_completion(t)
        self.assertEqual("COMPLETE", v["completion_state"])
        self.assertEqual(TaskState.COMPLETED, self._terminal(t))

    def test_sem_lacuna_nao_fica_gap_class_residual(self):
        """5. Prova total não deixa lacuna nenhuma para trás — nem a chave."""
        t = _resultados(_task(PEDIDO_PROVAVEL), _r(CRIT_RELATORIO, "VERIFIED"))
        self.assertEqual([], completion_gaps(t))
        self.assertNotIn("completion_gaps", gate_completion(t))
        self.assertNotIn("uncovered_requirements", gate_completion(t))


class TestUnproven(_ComRuntime):
    """2. UNPROVEN → INCOMPLETE. Existe via de prova; a prova não está feita."""

    def test_prova_insuficiente_nao_conclui_e_e_unproven(self):
        t = _resultados(_task(PEDIDO_PROVAVEL), _r(CRIT_RELATORIO, "INSUFFICIENT"))
        v = gate_completion(t)
        self.assertEqual("UNCERTAIN", v["completion_state"])
        self.assertEqual(TaskState.INCOMPLETE, self._terminal(t))
        gaps = v["completion_gaps"]
        self.assertEqual(["UNPROVEN"], [g["gap_class"] for g in gaps])
        self.assertEqual(CRIT_RELATORIO, gaps[0]["criterion"])
        self.assertIn("INSUFFICIENT", gaps[0]["reason"])

    def test_prova_stale_e_unproven_nao_refutacao(self):
        """STALE é prova que EXPIROU, não prova contrária. A via existe."""
        t = _resultados(_task(PEDIDO_PROVAVEL), _r(CRIT_RELATORIO, "STALE"))
        self.assertEqual(TaskState.INCOMPLETE, self._terminal(t))
        self.assertEqual(["UNPROVEN"], [g["gap_class"] for g in completion_gaps(t)])

    def test_criterio_declarado_sem_resultado_nenhum_nao_conclui(self):
        """O caso que a agregação não via: um critério declarado ausente dos
        resultados não entra na conta, e "não existe" lia-se "não se opõe".
        Verificar um dos dois entregáveis não prova o outro."""
        t = _task(PEDIDO_MISTO)
        _resultados(t, _r(CRIT_RELATORIO, "VERIFIED"))
        v = gate_completion(t)
        self.assertEqual("UNCERTAIN", v["completion_state"])
        self.assertIn("sem resultado de verificação", v["reason"])
        self.assertIn(CRIT_INVENTARIO,
                      [g["criterion"] for g in _gaps(t, "UNPROVEN")])
        self.assertEqual(TaskState.INCOMPLETE, self._terminal(t))


class TestUnprovable(_ComRuntime):
    """3. UNPROVABLE → INCOMPLETE. Não há via de prova nenhuma: nenhuma
    execução resolve isto, falta código. Continua a não ser fracasso."""

    def test_requisito_sem_via_de_prova_e_unprovable(self):
        t = _task(PEDIDO_MISTO)
        gaps = _gaps(t, "UNPROVABLE")
        self.assertEqual({"content"}, {g["kind"] for g in gaps})
        self.assertEqual({"RELATORIO.md", "INVENTARIO.md"}, {g["target"] for g in gaps})
        self.assertEqual([""], list({g["criterion"] for g in gaps}))

    def test_a_classe_e_deterministica_a_partir_do_registo_de_provas(self):
        """UNPROVABLE ⇔ requirement_criterion(req) == "". Sem terceira via."""
        for req in (t := _task(PEDIDO_MISTO)).context["executive"]["declared_requirements"]:
            esperada = "UNPROVABLE" if requirement_criterion(req) == "" else None
            achadas = [g["gap_class"] for g in completion_gaps(t)
                       if g["target"] == req["target"] and g["kind"] == req["kind"]]
            self.assertEqual([esperada] if esperada else [], achadas, req)

    def test_conteudo_sem_via_continua_unprovable_nunca_verified(self):
        """14. Nada nesta missão dá a `content` uma via de prova. Verificar a
        EXISTÊNCIA dos dois ficheiros não prova o FORMATO de nenhum deles."""
        t = _resultados(_task(PEDIDO_MISTO), _r(CRIT_RELATORIO, "VERIFIED"),
                        _r(CRIT_INVENTARIO, "VERIFIED"))
        v = gate_completion(t)
        self.assertEqual("UNCERTAIN", v["completion_state"])
        self.assertEqual(2, len(_gaps(t, "UNPROVABLE")))
        self.assertNotEqual(TaskState.COMPLETED, self._terminal(t))


class TestMistura(_ComRuntime):
    """4. As duas classes coexistem sem se contaminarem."""

    def test_unproven_e_unprovable_preservados_lado_a_lado(self):
        t = _resultados(_task(PEDIDO_MISTO), _r(CRIT_RELATORIO, "INSUFFICIENT"),
                        _r(CRIT_INVENTARIO, "VERIFIED"))
        classes = [g["gap_class"] for g in completion_gaps(t)]
        self.assertEqual(2, classes.count("UNPROVABLE"))
        self.assertEqual(1, classes.count("UNPROVEN"))
        self.assertEqual(TaskState.INCOMPLETE, self._terminal(t))

    def test_o_evento_terminal_conta_as_duas_classes_a_parte(self):
        """Um INCOMPLETE com `unprovable>0` não pede nova tentativa: pede
        código. Se as duas classes saíssem somadas, ninguém saberia qual."""
        t = _resultados(_task(PEDIDO_MISTO), _r(CRIT_RELATORIO, "INSUFFICIENT"),
                        _r(CRIT_INVENTARIO, "VERIFIED"))
        estado, eventos = self._eventos(t)
        self.assertEqual(TaskState.INCOMPLETE, estado)
        ev = [e for e in eventos if e["event"] == "task.incomplete"][-1]
        self.assertEqual((1, 2), (ev["unproven"], ev["unprovable"]))


class TestCoberturaActual(unittest.TestCase):
    """6/7/8 — C3: a cobertura é o registo ACTUAL de vias de prova, não uma
    fotografia tirada em `establish_goal()`."""

    def test_registar_uma_via_de_prova_muda_unprovable_para_coberto(self):
        """6. O requisito não mudou; o que o sistema sabe provar mudou."""
        t = _task(PEDIDO_MISTO)
        self.assertEqual(2, len(_gaps(t, "UNPROVABLE")))
        original = _PROVA_POR_REQUISITO["content"]
        _PROVA_POR_REQUISITO["content"] = "entregável {alvo} existe"
        try:
            self.assertEqual([], _gaps(t, "UNPROVABLE"))
            self.assertEqual([], uncovered_requirements(t))
        finally:
            _PROVA_POR_REQUISITO["content"] = original
        self.assertEqual(2, len(_gaps(t, "UNPROVABLE")),
                         "remover a via volta a pôr o requisito por cobrir")

    def test_rehidratar_reavalia_a_cobertura_com_o_registo_actual(self):
        """7. Um checkpoint gravado quando não havia via de prova não pode
        ficar preso a essa fotografia — nem no sentido de ficar bloqueado para
        sempre, nem no de trazer um `covered=True` que já não é verdade."""
        t = _task(PEDIDO_MISTO)
        gravado = t.to_dict()
        self.assertEqual([False, False],
                         [requirement_covered(r) for r in t.context["executive"]
                          ["declared_requirements"] if r["kind"] == "content"])
        original = _PROVA_POR_REQUISITO["content"]
        _PROVA_POR_REQUISITO["content"] = "entregável {alvo} existe"
        try:
            revivida = Task.from_dict(gravado)
            conteudo = [r for r in revivida.context["executive"]
                        ["declared_requirements"] if r["kind"] == "content"]
            self.assertEqual([True, True], [requirement_covered(r) for r in conteudo])
            self.assertEqual(["entregável RELATORIO.md existe",
                              "entregável INVENTARIO.md existe"],
                             [r["criterion"] for r in conteudo])
            self.assertEqual([], uncovered_requirements(revivida))
        finally:
            _PROVA_POR_REQUISITO["content"] = original
        outra = Task.from_dict(gravado)
        self.assertEqual([False, False],
                         [requirement_covered(r) for r in outra.context["executive"]
                          ["declared_requirements"] if r["kind"] == "content"])

    def test_cobertura_nunca_promove(self):
        """8. Cobrir é ter via de prova, não ter prova. Um requisito coberto
        cujo critério ficou INSUFFICIENT continua a bloquear a conclusão."""
        t = _resultados(_task(PEDIDO_PROVAVEL), _r(CRIT_RELATORIO, "INSUFFICIENT"))
        v = gate_completion(t)
        self.assertEqual([], uncovered_requirements(t))
        self.assertNotIn("uncovered_requirements", v)
        self.assertNotEqual("COMPLETE", v["completion_state"])


class TestConflitoNaoCoexisteComCompleted(_ComRuntime):
    """9/10/11 — C1: `task.status == COMPLETED ⇒ completion_state ∉ {FAILED,
    CONFLICTING}`, e continua verdadeiro DEPOIS da sincronização."""

    def _sincroniza(self, task: Task) -> str:
        """A ordem real do runtime: verificação → estado terminal → sync."""
        task.status = self._terminal(task)
        sync_completion_from_task(task)
        return task.context["executive"]["completion_state"]

    def test_c1_conflito_de_equipa_aberto_nao_deixa_concluir(self):
        """A REPRODUÇÃO EXACTA do C1 encontrado por inspecção: sem verificação
        nenhuma o gate calava-se, `_estado_terminal` escrevia COMPLETED, e
        `sync_completion_from_task` punha CONFLICTING no mesmo objecto — dois
        campos a dizer o contrário um do outro, nenhum dos dois a ganhar."""
        t = _task(PEDIDO_PROVAVEL)
        t.context["team"] = {"conflicts": [
            {"id": "critic", "claim": "o relatório contradiz o inventário",
             "status": "OPEN", "resolution": "", "target_role": "writer"}]}
        estado = self._sincroniza(t)
        self.assertEqual(TaskState.INCOMPLETE, t.status)
        self.assertEqual("CONFLICTING", estado)

    def test_conflito_de_equipa_rebaixa_verificacao_completa(self):
        """11. O mesmo com a verificação toda verde: o conflito pesa mais."""
        t = _resultados(_task(PEDIDO_PROVAVEL), _r(CRIT_RELATORIO, "VERIFIED"))
        t.context["team"] = {"conflicts": [{"id": "critic", "claim": "x",
                                            "status": "OPEN"}]}
        self.assertEqual("CONFLICTING", gate_completion(t)["completion_state"])
        self.assertEqual("CONFLICTING", self._sincroniza(t))
        self.assertEqual(TaskState.INCOMPLETE, t.status)

    def test_conflito_resolvido_deixa_de_bloquear(self):
        """O simétrico, que é o que impede a regra de ser um bloqueio cego."""
        t = _resultados(_task(PEDIDO_PROVAVEL), _r(CRIT_RELATORIO, "VERIFIED"))
        t.context["team"] = {"conflicts": [{"id": "critic", "claim": "x",
                                            "status": "RESOLVED"}]}
        self.assertEqual(TaskState.COMPLETED, self._terminal(t))

    def test_claim_epistemica_conflituosa_nao_coexiste_com_completed(self):
        """10. A claim sobre a resposta final: duas evidências directas que se
        contradizem sobre o MESMO assunto (o pedido)."""
        from agent import epistemic
        t = _resultados(_task(PEDIDO_PROVAVEL), _r(CRIT_RELATORIO, "VERIFIED"))
        a = epistemic.register_evidence(t, type="TOOL_OUTPUT", source="check:a",
                                        reference="ok", source_quality="HIGH")
        b = epistemic.register_evidence(t, type="TOOL_OUTPUT", source="check:b",
                                        reference="ko", source_quality="HIGH")
        epistemic.register_claim(t, subject=t.request, value="sim",
                                 evidence_ids=[a["id"]])
        epistemic.register_claim(t, subject=t.request, value="nao",
                                 evidence_ids=[b["id"]])
        self.assertEqual("CONFLICTING",
                         epistemic.find_claim(t, subject=t.request)["status"])
        self.assertEqual("CONFLICTING", self._sincroniza(t))
        self.assertEqual(TaskState.INCOMPLETE, t.status)

    def test_o_invariante_sobrevive_a_sincronizacao_em_todos_os_casos(self):
        """A forma geral: varre as combinações e exige o invariante em todas.
        É o teste que falharia outra vez se alguém voltasse a escrever o
        estado terminal antes de ler a informação conflituosa."""
        for nome, monta in (
            ("sem verificação", lambda t: t),
            ("verificado", lambda t: _resultados(t, _r(CRIT_RELATORIO, "VERIFIED"))),
            ("insuficiente", lambda t: _resultados(t, _r(CRIT_RELATORIO, "INSUFFICIENT"))),
            ("refutado", lambda t: _resultados(t, _r(CRIT_RELATORIO, "FAILED"))),
        ):
            for conflito in (True, False):
                with self.subTest(verificacao=nome, conflito=conflito):
                    t = monta(_task(PEDIDO_PROVAVEL))
                    if conflito:
                        t.context["team"] = {"conflicts": [
                            {"id": "c", "claim": "x", "status": "OPEN"}]}
                    estado = self._sincroniza(t)
                    if t.status == TaskState.COMPLETED:
                        self.assertNotIn(estado, ("FAILED", "CONFLICTING"))


class TestRefutacaoContinuaAEstarReservada(_ComRuntime):
    """12/13 — FAILED é uma afirmação sobre o mundo, não um lugar onde se põe
    tudo o que não correu bem."""

    def test_evidencia_directa_negativa_produz_failed(self):
        t = _resultados(_task(PEDIDO_PROVAVEL), _r(CRIT_RELATORIO, "FAILED"))
        v = gate_completion(t)
        self.assertEqual("FAILED", v["completion_state"])
        self.assertEqual(TaskState.FAILED, self._terminal(t))

    def test_ausencia_de_prova_nunca_produz_failed(self):
        """13. Em nenhuma das formas de não provar: sem via, sem resultado,
        com resultado insuficiente, com prova expirada, ou com conflito."""
        casos = {
            "sem via de prova": lambda t: t,
            "sem resultado": lambda t: _resultados(t, _r("outro critério", "VERIFIED")),
            "insuficiente": lambda t: _resultados(t, _r(CRIT_RELATORIO, "INSUFFICIENT")),
            "expirada": lambda t: _resultados(t, _r(CRIT_RELATORIO, "STALE")),
            "indisponível": lambda t: _resultados(t, _r(CRIT_RELATORIO, "UNAVAILABLE")),
        }
        for nome, monta in casos.items():
            with self.subTest(caso=nome):
                t = monta(_task(PEDIDO_MISTO))
                self.assertNotEqual(TaskState.FAILED, self._terminal(t))
                v = gate_completion(t)
                self.assertNotEqual("FAILED", (v or {}).get("completion_state"))

    def test_refutacao_nao_e_lacuna(self):
        """Uma refutação é a informação mais FORTE que a verificação produz.
        Contá-la como lacuna trocava-a por "não sei" e perdia a razão real."""
        t = _resultados(_task(PEDIDO_PROVAVEL), _r(CRIT_RELATORIO, "FAILED"))
        self.assertEqual([], completion_gaps(t))


class TestGapClassNaoEDoAgente(unittest.TestCase):
    """A classe é DERIVADA a cada leitura. Se viesse persistida, bastava a um
    agente escrever `gap_class: UNPROVEN` num requisito para comprar a própria
    conclusão — e é exactamente o campo em que valeria a pena mentir."""

    def test_gap_class_escrito_no_estado_e_ignorado(self):
        t = _task(PEDIDO_MISTO)
        for req in t.context["executive"]["declared_requirements"]:
            req["gap_class"] = "UNPROVEN"
            req["covered"] = True
            req["criterion"] = "entregável inventado existe"
        # W4: `gap_class` fora do esquema fechado torna CADA requisito
        # inválido, também os entregáveis: UNPROVABLE com a razão, nunca coberto.
        self.assertEqual(4, len(_gaps(t, "UNPROVABLE")),
                         "a cobertura vem do registo de vias de prova, "
                         "nunca do que está escrito no requisito")
        self.assertTrue(all(g["reason"].startswith("requisito inválido")
                            for g in _gaps(t, "UNPROVABLE")))

    def test_gap_class_so_tem_dois_valores(self):
        t = _resultados(_task(PEDIDO_MISTO), _r(CRIT_RELATORIO, "INSUFFICIENT"))
        self.assertEqual({"UNPROVEN", "UNPROVABLE"},
                         {g["gap_class"] for g in completion_gaps(t)})


class TestVeredictoDeValidacaoNaoRefuta(_ComRuntime):
    """B1 — `task.status == COMPLETED ⇒ completion_state != FAILED`.

    `validate()` verifica a EXECUÇÃO. Um `verdict == "FAIL"` de nível
    `execution` diz que um passo correu mal; não diz que a obrigação declarada
    ficou provada falsa. Projectado sobre um COMPLETED já escrito, punha
    `status=COMPLETED` e `completion_state=FAILED` no mesmo objecto."""

    def _sincroniza(self, task: Task) -> str:
        task.status = self._terminal(task)
        sync_completion_from_task(task)
        return task.context["executive"]["completion_state"]

    def test_b1_verdict_fail_de_execucao_nao_produz_completed_com_failed(self):
        """A REPRODUÇÃO EXACTA da sonda B1 do auditor: pedido sem critério
        declarado nenhum (o gate cala-se, e bem), veredicto de validação FAIL
        vindo de um check de execução. Antes: COMPLETED + FAILED."""
        t = _task_geral("explica o que este projeto faz")
        self.assertIsNone(gate_completion(t), "a sonda exige o caminho legado")
        t.validation = {"verdict": "FAIL", "checks": [
            {"check": "shell", "level": "execution", "ok": False}]}
        estado = self._sincroniza(t)
        self.assertEqual(TaskState.COMPLETED, t.status)
        self.assertNotEqual("FAILED", estado)
        self.assertEqual("UNCERTAIN", estado)

    def test_ausencia_de_prova_projectada_diz_incerteza_nao_fracasso(self):
        """E a razão gravada di-lo, para ninguém ler o UNCERTAIN como um
        fracasso silencioso."""
        t = _task_geral("explica o que este projeto faz")
        t.validation = {"verdict": "FAIL", "checks": []}
        self._sincroniza(t)
        self.assertIn("ausência de prova",
                      t.context["executive"]["verification_reason"])

    def test_completed_nunca_coexiste_com_failed(self):
        """A forma geral: todo o verdict contra todo o estado de verificação.
        FAILED só aparece onde houve refutação — e aí o estado terminal já não
        é COMPLETED."""
        for verdict in ("PASS", "EXECUTED", "PARTIAL", "FAIL", "DESCONHECIDO"):
            for nome, monta in (
                ("sem verificação", lambda t: t),
                ("verificado", lambda t: _resultados(t, _r(CRIT_RELATORIO, "VERIFIED"))),
                ("insuficiente", lambda t: _resultados(t, _r(CRIT_RELATORIO, "INSUFFICIENT"))),
                ("refutado", lambda t: _resultados(t, _r(CRIT_RELATORIO, "FAILED"))),
            ):
                with self.subTest(verdict=verdict, verificacao=nome):
                    t = monta(_task(PEDIDO_PROVAVEL))
                    t.validation = {"verdict": verdict, "checks": []}
                    estado = self._sincroniza(t)
                    if t.status == TaskState.COMPLETED:
                        self.assertNotEqual("FAILED", estado)

    def test_refutacao_real_continua_a_dar_failed(self):
        """O simétrico obrigatório: tirar o verdict da decisão não tirou o
        FAILED a quem tem evidência negativa directa."""
        t = _resultados(_task(PEDIDO_PROVAVEL), _r(CRIT_RELATORIO, "FAILED"))
        t.validation = {"verdict": "FAIL", "checks": []}
        self.assertEqual("FAILED", self._sincroniza(t))
        self.assertEqual(TaskState.FAILED, t.status)


class TestGateEGapsNaoDivergem(_ComRuntime):
    """B2 — `completion_gaps(task) != [] ⇒ gate_completion(task) is not None`.

    Eram dois leitores do mesmo facto com condições diferentes: os gaps
    reportavam UNPROVEN sempre, o gate só quando a verificação tinha corrido.
    No meio ficava o caminho legado, a concluir com a obrigação por provar."""

    def _sincroniza(self, task: Task) -> str:
        task.status = self._terminal(task)
        sync_completion_from_task(task)
        return task.context["executive"]["completion_state"]

    def test_b2_criterio_declarado_sem_verificacao_nenhuma_nao_conclui(self):
        """A REPRODUÇÃO EXACTA da sonda B2 do auditor: um entregável cujo nome
        faz `sanitise_criterion` recusar o critério, `verify_goal` devolver
        INSUFFICIENT no `if not limpos` e não registar resultado NENHUM. Antes:
        gate None, COMPLETED, e um gap UNPROVEN activo ao lado."""
        from agent.verification import state_if_any, verify_goal
        alvo = "R" * 320 + ".md"
        t = _task_geral(f"escreve {alvo}")
        ex = t.context["executive"]
        self.assertEqual(1, len(ex["declared_criteria"]), "a sonda exige o critério")
        r = verify_goal(t, ex["success_criteria"], [])
        self.assertEqual("INSUFFICIENT", r["status"])
        self.assertFalse((state_if_any(t) or {}).get("results"),
                         "a sonda exige ZERO resultados registados")
        v = gate_completion(t)
        self.assertIsNotNone(v, "há uma lacuna: o gate não se pode calar")
        self.assertEqual("UNCERTAIN", v["completion_state"])
        self.assertEqual(["UNPROVEN"], [g["gap_class"] for g in v["completion_gaps"]])
        self.assertEqual(TaskState.INCOMPLETE, self._terminal(t))
        self.assertNotEqual("COMPLETE", self._sincroniza(t))

    def test_gate_nunca_se_cala_quando_ha_lacuna(self):
        """A propriedade, varrida sobre as formas de ter uma lacuna — com e sem
        verificação, com UNPROVEN, com UNPROVABLE, com as duas."""
        casos = {
            "sem verificação, entregável declarado": lambda: _task(PEDIDO_PROVAVEL),
            "sem verificação, conteúdo sem via": lambda: _task(PEDIDO_MISTO),
            "verificação sem resultado útil": lambda: _resultados(
                _task(PEDIDO_PROVAVEL), _r("critério de outra task", "VERIFIED")),
            "um verificado, outro por verificar": lambda: _resultados(
                _task(PEDIDO_MISTO), _r(CRIT_RELATORIO, "VERIFIED")),
            "prova insuficiente": lambda: _resultados(
                _task(PEDIDO_PROVAVEL), _r(CRIT_RELATORIO, "INSUFFICIENT")),
            "prova expirada": lambda: _resultados(
                _task(PEDIDO_PROVAVEL), _r(CRIT_RELATORIO, "STALE")),
        }
        for nome, monta in casos.items():
            with self.subTest(caso=nome):
                t = monta()
                self.assertNotEqual([], completion_gaps(t), "o caso exige lacuna")
                v = gate_completion(t)
                self.assertIsNotNone(v)
                self.assertNotEqual("COMPLETE", v["completion_state"])
                self.assertNotEqual("FAILED", v["completion_state"])
                self.assertEqual(TaskState.INCOMPLETE, self._terminal(t))
                self.assertEqual(completion_gaps(t), v["completion_gaps"])

    def test_o_caminho_legado_sobrevive_quando_nao_ha_lacuna(self):
        """O que NÃO se fechou, e não se devia fechar: sem verificação, sem
        requisito por cobrir e sem critério declarado, o gate continua a
        calar-se e a task continua a concluir. Bloquear aqui seria inventar um
        motivo de fracasso, que é o defeito simétrico."""
        t = _task_geral("explica o que este projeto faz")
        self.assertEqual([], completion_gaps(t))
        self.assertIsNone(gate_completion(t))
        t.status = self._terminal(t)
        self.assertEqual(TaskState.COMPLETED, t.status)
        sync_completion_from_task(t)
        self.assertEqual("COMPLETE", t.context["executive"]["completion_state"])

    def test_mistura_de_situacoes_produz_estados_coerentes(self):
        """5. As cinco situações lado a lado, cada uma com o estado que o
        contrato lhe atribui — e nenhuma a contaminar a seguinte."""
        esperado = (
            # monta, estado terminal, completion_state, classes de lacuna
            ("legado sem lacuna", lambda: _task_geral("explica o que isto faz"),
             TaskState.COMPLETED, "COMPLETE", set()),
            ("verificação sem resultado para o critério",
             lambda: _resultados(_task(PEDIDO_PROVAVEL), _r("outro", "VERIFIED")),
             TaskState.INCOMPLETE, "UNCERTAIN", {"UNPROVEN"}),
            ("verificado, mas com requisito sem via",
             lambda: _resultados(_task(PEDIDO_MISTO), _r(CRIT_RELATORIO, "VERIFIED"),
                                 _r(CRIT_INVENTARIO, "VERIFIED")),
             TaskState.INCOMPLETE, "UNCERTAIN", {"UNPROVABLE"}),
            ("tudo provado", lambda: _resultados(_task(PEDIDO_PROVAVEL),
                                                 _r(CRIT_RELATORIO, "VERIFIED")),
             TaskState.COMPLETED, "COMPLETE", set()),
            ("refutado", lambda: _resultados(_task(PEDIDO_PROVAVEL),
                                             _r(CRIT_RELATORIO, "FAILED")),
             TaskState.FAILED, "FAILED", set()),
        )
        for nome, monta, terminal, completion, classes in esperado:
            for verdict in ("PASS", "FAIL"):
                with self.subTest(caso=nome, verdict=verdict):
                    t = monta()
                    t.validation = {"verdict": verdict, "checks": [
                        {"check": "shell", "level": "execution",
                         "ok": verdict == "PASS"}]}
                    t.status = self._terminal(t)
                    sync_completion_from_task(t)
                    estado = t.context["executive"]["completion_state"]
                    self.assertEqual(terminal, t.status)
                    self.assertEqual(classes,
                                     {g["gap_class"] for g in completion_gaps(t)})
                    if verdict == "PASS":
                        self.assertEqual(completion, estado)
                    if t.status == TaskState.COMPLETED:
                        self.assertNotEqual("FAILED", estado)


class TestIdentidadeDeCriterioNaoEUmPrefixo(_ComRuntime):
    """B2-a — a identidade de um critério é o TEXTO INTEIRO, nunca o prefixo.

    O gate casava resultados com lacunas por `criterio[:160]`. Dois entregáveis
    na mesma directoria funda geram critérios longos com o mesmo início, e o
    resultado VERIFIED do primeiro dava o segundo por satisfeito: gaps a dizer
    UNPROVEN e o gate a dizer COMPLETE sobre o mesmo objecto. O corte a 160
    continua onde sempre esteve — em `target` e `text`, que são o que se lê num
    log — e saiu de onde nunca devia ter entrado."""

    def _sincroniza(self, task: Task) -> str:
        task.status = self._terminal(task)
        sync_completion_from_task(task)
        return task.context["executive"]["completion_state"]

    @staticmethod
    def _dois_entregaveis(n: int) -> tuple:
        """Dois ficheiros na MESMA directoria: só o comprimento do caminho
        decide se os critérios partilham os primeiros 160 caracteres."""
        d = "docs/" + "a" * n
        t = _task(f"escreve {d}/um.md e escreve {d}/dois.md")
        a, b = t.context["executive"]["declared_criteria"]
        return t, a, b

    def _nao_conclui(self, t: Task, ausente: str) -> None:
        gaps = completion_gaps(t)
        self.assertEqual([ausente], [g["criterion"] for g in gaps
                                     if g["gap_class"] == "UNPROVEN"],
                         "a lacuna é do critério SEM resultado, inteiro")
        v = gate_completion(t)
        self.assertIsNotNone(v, "há lacuna: o gate não se pode calar")
        self.assertNotEqual("COMPLETE", v["completion_state"])
        self.assertNotEqual("FAILED", v["completion_state"],
                            "ausência de prova não é refutação")
        self.assertEqual(TaskState.INCOMPLETE, self._terminal(t))
        self.assertEqual("UNCERTAIN", self._sincroniza(t))

    def test_b2a_prefixo_comum_nao_deixa_um_criterio_satisfazer_o_outro(self):
        """A REPRODUÇÃO EXACTA da sonda B2-a: dois critérios com mais de 160
        caracteres e os primeiros 160 iguais, um VERIFIED e o outro sem
        resultado nenhum. Antes: gate COMPLETE, status COMPLETED, e a lacuna
        UNPROVEN do segundo activa ao lado."""
        t, a, b = self._dois_entregaveis(150)
        self.assertGreater(min(len(a), len(b)), 160)
        self.assertEqual(a[:160], b[:160], "a sonda exige a colisão de prefixo")
        self.assertNotEqual(a, b)
        self._nao_conclui(_resultados(t, _r(a, "VERIFIED")), b)

    def test_controlo_caminhos_curtos_dao_o_mesmo_resultado(self):
        """O CONTROLO da auditoria: o mesmo cenário com caminhos curtos, onde o
        corte a 160 não chegava a colidir e o gate já bloqueava. A diferença
        observada entre os dois — COMPLETED contra INCOMPLETE, decidida pelo
        comprimento de um caminho — deixa de existir."""
        t, a, b = self._dois_entregaveis(40)
        self.assertLess(max(len(a), len(b)), 160)
        self.assertNotEqual(a[:160], b[:160])
        self._nao_conclui(_resultados(t, _r(a, "VERIFIED")), b)

    def test_dois_criterios_longos_ambos_verificados_concluem(self):
        """A metade que não pode ficar quebrada: com prova dos DOIS, não há
        lacuna nenhuma e a task conclui. Uma correcção que bloqueasse aqui
        trocava o falso sucesso pelo falso fracasso."""
        t, a, b = self._dois_entregaveis(150)
        _resultados(t, _r(a, "VERIFIED"), _r(b, "VERIFIED"))
        self.assertEqual([], completion_gaps(t))
        self.assertEqual("COMPLETE", gate_completion(t)["completion_state"])
        self.assertEqual("COMPLETE", self._sincroniza(t))
        self.assertEqual(TaskState.COMPLETED, t.status)

    def test_a_diferenca_depois_do_carater_160_conta_nos_dois_sentidos(self):
        """Simétrico: A não prova B e B não prova A. A distinção entre os dois
        critérios vive inteira depois do carácter 160, que é precisamente onde
        a comparação deixava de olhar."""
        for provado, ausente in (("a", "b"), ("b", "a")):
            with self.subTest(verificado=provado):
                t, a, b = self._dois_entregaveis(150)
                pares = {"a": a, "b": b}
                self.assertEqual(a[:160], b[:160])
                self._nao_conclui(_resultados(t, _r(pares[provado], "VERIFIED")),
                                  pares[ausente])

    def test_criterio_exactamente_repetido_continua_determinista(self):
        """Regressão de identidade: o MESMO critério declarado duas vezes (uma
        task rehidratada de um estado com repetição) não inventa uma lacuna que
        a prova já fechou, e duas leituras seguidas dizem o mesmo."""
        t, a, b = self._dois_entregaveis(150)
        # W4: `b` continua exigido pelo seu requisito mesmo fora da lista.
        t.context["executive"]["declared_criteria"] = [a, a]
        self.assertEqual([a, a, b], [g["criterion"] for g in completion_gaps(t)],
                         "sem prova, cada declaração é uma lacuna")
        self.assertEqual(completion_gaps(t), completion_gaps(t))
        self.assertEqual("UNCERTAIN", gate_completion(t)["completion_state"])
        _resultados(t, _r(a, "VERIFIED"), _r(b, "VERIFIED"))
        self.assertEqual([], completion_gaps(t), "uma prova fecha as duas")
        self.assertEqual("COMPLETE", gate_completion(t)["completion_state"])
        self.assertEqual(TaskState.COMPLETED, self._terminal(t))


if __name__ == "__main__":
    unittest.main()

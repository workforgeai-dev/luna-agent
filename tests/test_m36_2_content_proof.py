"""M36.2 — prova determinística de conteúdo.

M36.1 fechou a semântica de conclusão e deixou uma dívida nomeada: um
requisito de CONTEÚDO («RELATORIO.md com pelo menos 3 linhas») era detectado e
ficava UNPROVABLE, porque não existia via de prova nenhuma. Aqui essa via
passa a existir para um subconjunto pequeno e decidível, e a regra que decide
o que entra nele é a única coisa que este ficheiro testa.

    DECIDÍVEL       min_lines:N, min_sections:N, has_section:<slug>
    UNPROVABLE      tudo o resto — cardinalidade distributiva («uma linha por
                    ficheiro»), formato nomeado («no formato CSV»), secções
                    em ficheiros que não são markdown (M36.2b fecha parte
                    disto: ver test_m36_2b_content_proof.py)

A prova é uma régua, não uma opinião: conta linhas não vazias e cabeçalhos ATX
de bytes lidos do disco. Nenhum modelo participa, e nada que o agente AFIRME
entra na conta — a obrigação vem do pedido do utilizador, a evidência vem do
ficheiro. As quatro saídas continuam a ser as de M36.1, sem estados novos:

    VERIFIED    a régua mediu e a medida satisfaz
    FAILED      a régua mediu e a medida refuta (refutação, não ausência)
    UNPROVABLE  não há régua aplicável — INCOMPLETE, e falta CÓDIGO
    UNPROVEN    há régua e não correu — INCOMPLETE, e falta EXECUÇÃO

Os testes chamam as funções de produção (`validate`, `gather_evidence`,
`verify_goal`, `completion_gaps`, `gate_completion`, `_estado_terminal`) pela
ordem real do runtime. Nenhum reimplementa a regra que verifica.
"""
import tempfile
import unittest
from pathlib import Path

from tests.validation_fixtures import current_validation

from agent import verification as verif
from agent.contracts import Task, TaskState
from agent.executive import (content_rule, content_rule_result,
                             declared_requirements, establish_goal,
                             requirement_covered, state as exec_state)
from agent.logging import EventLog
from agent.routing import Route
from agent.validation import content_checks, validate

# Decidível: a régua existe e mede o ficheiro inteiro.
PEDIDO_LINHAS = "escreve RELATORIO.md com pelo menos 3 linhas"
CRIT_LINHAS = "conteúdo de RELATORIO.md satisfaz [min_lines:3]"
PEDIDO_SECCAO = "escreve RELATORIO.md com a secção Riscos"
CRIT_SECCAO = "conteúdo de RELATORIO.md satisfaz [has_section:riscos]"
CRIT_ENTREGAVEL = "entregável RELATORIO.md existe"
# Indecidível: quantos ficheiros analisados? O pedido não o diz e o ficheiro
# também não. Contar linhas aqui provaria uma coisa que ninguém pediu.
PEDIDO_DISTRIBUTIVO = "escreve RELATORIO.md com uma linha por ficheiro analisado"
# Duas obrigações sobre o mesmo ficheiro: na mesma cláusula, e em frases
# separadas. Ambas produzem UMA regra composta, e a ordem não pode mudá-la.
PEDIDO_DUPLO = ("escreve RELATORIO.md com pelo menos 3 linhas e com a secção "
                "Riscos")
CRIT_DUPLO = ("conteúdo de RELATORIO.md satisfaz "
              "[has_section:riscos+min_lines:3]")
PEDIDO_DUAS_FRASES = ("escreve RELATORIO.md com pelo menos 3 linhas. escreve "
                      "RELATORIO.md com a secção Riscos")
PEDIDO_DUAS_FRASES_INVERTIDO = ("escreve RELATORIO.md com a secção Riscos. "
                                "escreve RELATORIO.md com pelo menos 3 linhas")

TRES_LINHAS = "# Riscos\n\nprimeira\nsegunda\n"
UMA_LINHA = "so isto\n"


def _rota() -> Route:
    return Route(intent="CODING", capabilities=["CODING"], matched=["projeto"],
                 forced=False)


class _ComWorkspace(unittest.TestCase):
    """Workspace real em disco: a prova lê bytes, e um tmpdir é a única forma
    honesta de lhe dar bytes para ler."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.wd = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)

    def escreve(self, nome: str, texto: str) -> Path:
        p = self.wd / nome
        p.write_text(texto, encoding="utf-8")
        return p

    def task(self, request: str) -> Task:
        t = Task(request=request, working_directory=str(self.wd))
        establish_goal(t, _rota())
        return t

    def criterios(self, task: Task) -> list:
        return [c for c in (exec_state(task).get("success_criteria") or [])
                if str(c).strip()]

    def verifica(self, task: Task, *, depth: str = "MODERATE",
                 extra: tuple = ()) -> dict:
        """A sequência do runtime: validar → recolher → invalidar o que a
        fonte mudou → verificar."""
        task.validation = validate(task, self.wd).to_dict()
        evidencia = verif.gather_evidence(task) + list(extra)
        verif.invalidate_changed_content(task, evidencia)
        return verif.verify_goal(task, self.criterios(task), evidencia, depth=depth)

    def resultado(self, task: Task, criterio: str) -> dict:
        st = verif.state_if_any(task)
        for r in (st.get("results") or {}).values():
            if r.get("criterion") == criterio:
                return r
        return {}

    def gaps(self, task: Task, classe: str) -> list:
        return [g for g in verif.completion_gaps(task) if g["gap_class"] == classe]


class TestAsQuatroSaidas(_ComWorkspace):
    """§7.1-4 — as quatro saídas do contrato, cada uma pelo caminho real."""

    def test_1_conteudo_presente_verifica(self):
        self.escreve("RELATORIO.md", TRES_LINHAS)
        t = self.task(PEDIDO_LINHAS)
        self.verifica(t)
        r = self.resultado(t, CRIT_LINHAS)
        self.assertEqual("VERIFIED", r.get("status"), r.get("reason"))
        self.assertEqual("DETERMINISTIC", r.get("level"),
                         "contar linhas de um ficheiro é determinístico, não estrutural")
        self.assertEqual([], self.gaps(t, "UNPROVEN"))
        self.assertEqual([], self.gaps(t, "UNPROVABLE"))
        self.assertEqual("COMPLETE", verif.gate_completion(t)["completion_state"])

    def test_2_conteudo_ausente_refuta(self):
        """A régua mediu 1 e exigiam-se 3. Isto é evidência negativa válida,
        não ausência de prova: o ficheiro foi lido e não satisfaz."""
        self.escreve("RELATORIO.md", UMA_LINHA)
        t = self.task(PEDIDO_LINHAS)
        self.verifica(t)
        r = self.resultado(t, CRIT_LINHAS)
        self.assertEqual("FAILED", r.get("status"), r.get("reason"))
        self.assertEqual("FAIL", t.validation["verdict"])
        # uma refutação NÃO é lacuna: FAILED é a informação mais forte que a
        # verificação produziu e chamar-lhe "por provar" seria perdê-la
        self.assertEqual([], [g for g in verif.completion_gaps(t)
                              if g["criterion"] == CRIT_LINHAS])
        self.assertEqual("FAILED", verif.gate_completion(t)["completion_state"])

    def test_3_sem_regra_continua_unprovable(self):
        """«uma linha por ficheiro analisado» é detectado e não é decidível.
        O ficheiro pode até ter 300 linhas: ninguém sabe quantas devia ter."""
        self.escreve("RELATORIO.md", TRES_LINHAS * 40)
        t = self.task(PEDIDO_DISTRIBUTIVO)
        self.verifica(t)
        conteudo = [c for c in t.validation["checks"] if "conteudo:" in c["check"]]
        self.assertEqual([], conteudo, "sem régua não se emite check nenhum")
        alvos = [g["target"] for g in self.gaps(t, "UNPROVABLE")]
        self.assertIn("RELATORIO.md", alvos)
        self.assertNotEqual("COMPLETE", verif.gate_completion(t)["completion_state"])

    def test_4_antes_de_verificar_fica_unproven(self):
        """Régua conhecida e por correr. A diferença com o teste 3 é
        operacional: aqui resolve-se executando, lá resolve-se com código."""
        self.escreve("RELATORIO.md", TRES_LINHAS)
        t = self.task(PEDIDO_LINHAS)
        self.assertEqual([], self.gaps(t, "UNPROVABLE"))
        criterios = [g["criterion"] for g in self.gaps(t, "UNPROVEN")]
        self.assertIn(CRIT_LINHAS, criterios)
        self.assertNotEqual("COMPLETE", verif.gate_completion(t)["completion_state"])


class TestFonteEIdentidade(_ComWorkspace):
    """§7.5-7 — de que ficheiro, de que versão, para que regra. As três
    perguntas cuja resposta errada compra um COMPLETED."""

    def test_5_artefacto_alterado_invalida_a_prova(self):
        self.escreve("RELATORIO.md", TRES_LINHAS)
        t = self.task(PEDIDO_LINHAS)
        self.verifica(t)
        self.assertEqual("VERIFIED", self.resultado(t, CRIT_LINHAS)["status"])

        # reescrever com os MESMOS bytes não invalida nada: a prova é sobre
        # conteúdo, não sobre mtime
        self.escreve("RELATORIO.md", TRES_LINHAS)
        self.verifica(t)
        self.assertEqual("VERIFIED", self.resultado(t, CRIT_LINHAS)["status"])

        # agora o ataque: provar com o ficheiro certo e reescrevê-lo a seguir
        self.escreve("RELATORIO.md", UMA_LINHA)
        t.validation = validate(t, self.wd).to_dict()
        evidencia = verif.gather_evidence(t)
        alteradas = verif.invalidate_changed_content(t, evidencia)
        self.assertEqual(1, len(alteradas), "a fonte mudou; a prova era sobre os bytes antigos")
        self.assertEqual("STALE", self.resultado(t, CRIT_LINHAS)["status"])
        self.assertIsNone(verif.cached(t, CRIT_LINHAS), "STALE não se reutiliza")
        # e a reverificação sobre os bytes NOVOS refuta, que é a verdade
        verif.verify_goal(t, self.criterios(t), evidencia, depth="MODERATE")
        self.assertEqual("FAILED", self.resultado(t, CRIT_LINHAS)["status"])

    def test_5b_ficheiro_apagado_invalida_a_prova(self):
        """Ausência da origem conta como mudança: um ficheiro que desapareceu
        não sustenta a prova que já esteve feita."""
        self.escreve("RELATORIO.md", TRES_LINHAS)
        t = self.task(PEDIDO_LINHAS)
        self.verifica(t)
        (self.wd / "RELATORIO.md").unlink()
        t.validation = validate(t, self.wd).to_dict()
        evidencia = verif.gather_evidence(t)
        self.assertEqual([], [c for c in t.validation["checks"]
                              if "conteudo:" in c["check"]],
                         "sem ficheiro não há leitura, logo não há check de conteúdo")
        self.assertEqual(1, len(verif.invalidate_changed_content(t, evidencia)))
        self.assertEqual("STALE", self.resultado(t, CRIT_LINHAS)["status"])

    def test_6_ficheiro_errado_nao_prova_outro(self):
        """`RELATORIO.md.bak` tem tudo o que era preciso. Não é o ficheiro que
        foi pedido, e a prova é do ficheiro, não da vizinhança."""
        self.escreve("RELATORIO.md", UMA_LINHA)
        self.escreve("RELATORIO.md.bak", TRES_LINHAS * 5)
        t = self.task(PEDIDO_LINHAS)
        injectada = verif.evidence_from_check(
            {"check": "conteudo:RELATORIO.md.bak#min_lines:3", "level": "content",
             "ok": True, "ref": "0" * 16, "detail": "15 linhas"})
        self.verifica(t, extra=(injectada,))
        r = self.resultado(t, CRIT_LINHAS)
        self.assertEqual("FAILED", r["status"],
                         "a evidência do .bak não pode salvar o ficheiro pedido")
        origens = [e["origin"] for e in r["evidence"]]
        self.assertNotIn("check:conteudo:RELATORIO.md.bak#min_lines:3", origens)

    def test_7_regra_diferente_nao_partilha_evidencia(self):
        """Mesmo ficheiro, duas regras. A evidência de uma não é evidência da
        outra — e `min_lines:3` não é provado por `min_lines:30`."""
        self.escreve("RELATORIO.md", UMA_LINHA)
        t = self.task(PEDIDO_LINHAS)
        vizinhas = tuple(verif.evidence_from_check(
            {"check": f"conteudo:RELATORIO.md#{regra}", "level": "content",
             "ok": True, "ref": "0" * 16, "detail": "satisfaz"})
            for regra in ("min_lines:30", "has_section:riscos", "min_sections:1"))
        self.verifica(t, extra=vizinhas)
        r = self.resultado(t, CRIT_LINHAS)
        self.assertEqual("FAILED", r["status"])
        self.assertEqual(["check:conteudo:RELATORIO.md#min_lines:3"],
                         [e["origin"] for e in r["evidence"]
                          if e["origin"].startswith("check:conteudo:")])


class TestMultiplicidade(_ComWorkspace):
    """§7.8-9 — vários requisitos sobre o mesmo ficheiro, e conteúdo repetido
    lá dentro."""

    def test_8_duas_regras_no_mesmo_artefacto_sao_independentes(self):
        """A régua corre duas vezes sobre a mesma leitura e cada critério
        recebe só a sua medida. Uma passa, a outra falha, e nenhuma contamina
        a vizinha apesar do prefixo comum `check:conteudo:RELATORIO.md#`."""
        self.escreve("RELATORIO.md", UMA_LINHA)
        t = self.task(PEDIDO_LINHAS)
        from agent.validation import _content_source
        texto, sha, motivo = _content_source(self.wd / "RELATORIO.md", self.wd.resolve())
        self.assertEqual("", motivo)
        evidencia = []
        for regra in ("min_lines:3", "min_lines:1"):
            ok, detalhe = content_rule_result(regra, texto)
            evidencia.append(verif.evidence_from_check(
                {"check": f"conteudo:RELATORIO.md#{regra}", "level": "content",
                 "ok": ok, "ref": sha, "detail": detalhe}))
        evidencia = current_validation(t, evidencia)
        crit_1 = "conteúdo de RELATORIO.md satisfaz [min_lines:1]"
        self.assertEqual("FAILED", verif.verify_criterion(t, CRIT_LINHAS, evidencia)["status"])
        self.assertEqual("VERIFIED", verif.verify_criterion(t, crit_1, evidencia)["status"])

    def test_9_conteudo_duplicado_nao_inflaciona_a_prova(self):
        """A secção aparece duas vezes e o mesmo check chega duas vezes. Nem
        uma coisa nem outra cria uma segunda fonte: quem observou foi a mesma
        leitura do mesmo ficheiro."""
        self.escreve("RELATORIO.md", "# Riscos\n\nalgo\n\n# Riscos\n\noutra vez\n")
        t = self.task(PEDIDO_SECCAO)
        t.validation = validate(t, self.wd).to_dict()
        evidencia = verif.gather_evidence(t)
        r = verif.verify_criterion(t, CRIT_SECCAO, evidencia + evidencia)
        self.assertEqual("VERIFIED", r["status"])
        self.assertEqual(1, r["independent_paths"],
                         "duas cópias da mesma observação não são duas fontes")
        self.assertFalse(r["independent"])
        self.assertEqual([], r["conflicts"])


class TestIndependenciaENaoCircularidade(_ComWorkspace):
    """§7.10 e §5 — quem observou, e o que não pode contar como observação."""

    def test_10_uma_leitura_e_uma_so_origem(self):
        self.escreve("RELATORIO.md", TRES_LINHAS)
        t = self.task(PEDIDO_LINHAS)
        t.validation = validate(t, self.wd).to_dict()
        evidencia = verif.gather_evidence(t)
        r = verif.verify_criterion(t, CRIT_LINHAS, evidencia, depth="MODERATE")
        self.assertEqual("VERIFIED", r["status"])
        self.assertEqual(1, r["independent_paths"])
        # a HIGH exige-se um segundo caminho, e não existe nenhum: a resposta
        # honesta é não dar por verificado, nunca inventar independência
        alto = verif.verify_criterion(t, CRIT_LINHAS, evidencia, depth="HIGH")
        self.assertNotEqual("VERIFIED", alto["status"])
        # o check do entregável é PRÉ-REQUISITO do de conteúdo, não um segundo
        # observador: existir não diz nada sobre o que lá está dentro
        raizes = {verif._origin_root(e["origin"]) for e in r["evidence"]}
        self.assertIn("check:conteudo:RELATORIO.md", raizes)

    def test_10b_claim_do_agente_nao_prova_conteudo(self):
        """Não-circularidade: o agente afirmar que escreveu 3 linhas é o mesmo
        campo que originou a obrigação a fazer-se passar por prova dela."""
        self.escreve("RELATORIO.md", UMA_LINHA)
        t = self.task(PEDIDO_LINHAS)
        claim = verif.evidence_from_check(
            {"check": "claim:escrevi RELATORIO.md com 3 linhas", "level": "content",
             "ok": True, "detail": "o agente diz que sim"})
        r = verif.verify_criterion(t, CRIT_LINHAS, [claim])
        self.assertEqual("INSUFFICIENT", r["status"])
        self.assertEqual([], r["evidence"])


class TestPersistenciaEEstadoTerminal(_ComWorkspace):
    """§7.11-12 — a prova sobrevive ao checkpoint, e o gate decide com ela."""

    @classmethod
    def setUpClass(cls):
        from agent.config import AgentConfig
        from agent.runtime import AgentRuntime
        cls._tmp_rt = tempfile.TemporaryDirectory()
        cfg = AgentConfig(state_root=Path(cls._tmp_rt.name) / "state")
        cfg.mcp_enabled = False
        cfg.rag_enabled = False
        cls.runtime = AgentRuntime(cfg.ensure(), lambda *a, **k: True)
        cls.logs = Path(cls._tmp_rt.name) / "logs"

    @classmethod
    def tearDownClass(cls):
        cls._tmp_rt.cleanup()

    def terminal(self, task: Task) -> TaskState:
        return self.runtime._estado_terminal(task, EventLog(self.logs, task.id))

    def test_11_round_trip_preserva_a_prova(self):
        self.escreve("RELATORIO.md", TRES_LINHAS)
        t = self.task(PEDIDO_LINHAS)
        self.verifica(t)
        antes = verif.gate_completion(t)
        depois = Task.from_dict(t.to_dict())
        reqs = exec_state(depois)["declared_requirements"]
        conteudo = [r for r in reqs if r["kind"] == "content"]
        self.assertEqual([CRIT_LINHAS], [r["criterion"] for r in conteudo])
        self.assertTrue(all(requirement_covered(r) for r in conteudo))
        self.assertEqual(antes["completion_state"],
                         verif.gate_completion(depois)["completion_state"])
        self.assertEqual([], verif.completion_gaps(depois))

    def test_12a_tudo_verificado_completa(self):
        self.escreve("RELATORIO.md", TRES_LINHAS)
        t = self.task(PEDIDO_LINHAS)
        self.verifica(t)
        self.assertEqual(TaskState.COMPLETED, self.terminal(t))

    def test_12b_unproven_nao_completa(self):
        self.escreve("RELATORIO.md", TRES_LINHAS)
        t = self.task(PEDIDO_LINHAS)
        t.validation = validate(t, self.wd).to_dict()   # a prova existe...
        self.assertEqual(TaskState.INCOMPLETE, self.terminal(t))  # ...e não correu

    def test_12c_unprovable_nao_completa(self):
        self.escreve("RELATORIO.md", TRES_LINHAS * 40)
        t = self.task(PEDIDO_DISTRIBUTIVO)
        self.verifica(t)
        self.assertEqual(TaskState.INCOMPLETE, self.terminal(t))

    def test_12d_refutacao_determinista_falha(self):
        self.escreve("RELATORIO.md", UMA_LINHA)
        t = self.task(PEDIDO_LINHAS)
        self.verifica(t)
        self.assertEqual(TaskState.FAILED, self.terminal(t))


class TestSondaAdversarial(_ComWorkspace):
    """§8 — sete tentativas de comprar um VERIFIED sem o merecer. A prova só
    passa quando a regra explícita determina que passou, e cada uma destas
    seria um falso positivo barato se a régua fosse um pouco mais frouxa."""

    def regra(self, nome: str, texto: str) -> bool:
        return content_rule_result(nome, texto)[0]

    def test_substring_nao_e_cabecalho(self):
        # a palavra está lá, e não como cabeçalho
        self.assertFalse(self.regra("has_section:riscos",
                                    "# Resumo\n\nesta secção fala de riscos\n"))
        # cabeçalho parecido, palavra diferente: a comparação é por PALAVRA
        # inteira, nunca por substring
        self.assertFalse(self.regra("has_section:riscos", "# Riscoso\n"))
        # o cabeçalho certo, com sufixo: «Riscos Residuais» É a secção Riscos
        self.assertTrue(self.regra("has_section:riscos", "## 2. Riscos residuais\n"))

    def test_whitespace_nao_conta_como_linha(self):
        self.assertIsNone(self.regra("min_lines:3", "uma\n   \n\t\n"),
                          "1 não vazia em 4 físicas: a régua não decide")
        self.assertTrue(self.regra("min_lines:3", "uma\ndois\ntres"))

    def test_cabecalho_exige_marcador_no_inicio(self):
        # texto que *menciona* markdown não é markdown
        self.assertFalse(self.regra("min_sections:1", "escrevi um # Titulo aqui\n"))
        self.assertFalse(self.regra("min_sections:1", "#sem espaco\n"))
        self.assertTrue(self.regra("min_sections:1", "# Titulo\n"))

    def test_casing_e_acentos_normalizam_mas_a_palavra_nao_muda(self):
        self.assertTrue(self.regra("has_section:mitigacoes", "# MITIGAÇÕES\n"))
        self.assertFalse(self.regra("has_section:mitigacoes", "# Mitigação\n"))

    def test_seccao_em_ficheiro_nao_markdown_fica_unprovable(self):
        """Contar `#` num `.txt` ou num `.py` mediria comentários. A régua
        recusa-se, e UNPROVABLE é a resposta certa."""
        self.assertEqual("", content_rule({"kind": "content", "target": "NOTAS.txt",
                                           "text": "com pelo menos 2 secções"}))
        self.assertEqual("min_lines:2", content_rule({"kind": "content",
                                                      "target": "NOTAS.txt",
                                                      "text": "com pelo menos 2 linhas"}))

    def test_formato_nomeado_nunca_produz_regra(self):
        """A forma dada por EXEMPLO não é especificação, e continua sem régua
        mesmo quando traz um número decidível ao lado: provar a contagem e
        calar o formato seria anunciar que o formato foi verificado."""
        # M36.2b: CSV/JSON pelo NOME passaram a ter régua (ver
        # test_m36_2b_content_proof.py); pelo exemplo, ou outro formato, não.
        for texto in ("no formato CSV `nome,idade` com pelo menos 3 linhas",
                      "com pelo menos 3 linhas no formato YAML",
                      "com o formato XML e pelo menos 2 secções",
                      "com pelo menos 3 linhas, uma linha por ficheiro"):
            with self.subTest(texto=texto):
                self.assertEqual("", content_rule({"kind": "content",
                                                   "target": "saida.md",
                                                   "text": texto}))

    def test_prefixo_comum_de_regra_nao_casa(self):
        self.assertFalse(verif._matches(
            {"origin": "check:conteudo:RELATORIO.md#min_lines:30"},
            ["check:conteudo:RELATORIO.md#min_lines:3"]))
        self.assertFalse(verif._matches(
            {"origin": "check:conteudo:RELATORIO.md#has_section:riscos_residuais"},
            ["check:conteudo:RELATORIO.md#has_section:riscos"]))
        self.assertFalse(verif._matches(
            {"origin": "check:conteudo:RELATORIO.md.bak#min_lines:3"},
            ["check:conteudo:RELATORIO.md#min_lines:3"]))
        self.assertTrue(verif._matches(
            {"origin": "check:conteudo:RELATORIO.md#min_lines:3"},
            ["check:conteudo:RELATORIO.md#min_lines:3"]))

    def test_symlink_para_fora_do_workspace_nao_prova(self):
        """`RELATORIO.md -> /etc/services` tem milhares de linhas e nenhuma
        foi escrita por esta task."""
        alvo = self.wd.parent / "fora_do_workspace.md"
        alvo.write_text(TRES_LINHAS * 9, encoding="utf-8")
        self.addCleanup(alvo.unlink)
        (self.wd / "RELATORIO.md").symlink_to(alvo)
        t = self.task(PEDIDO_LINHAS)
        checks, limitacoes = content_checks(t, self.wd)
        self.assertEqual([], checks)
        self.assertTrue(any("fora do workspace" in x for x in limitacoes), limitacoes)

    def test_binario_nao_produz_veredicto(self):
        """Ilegível não é «errado»: emitir um check `ok=False` aqui inventava
        uma refutação a partir de uma limitação do leitor."""
        (self.wd / "RELATORIO.md").write_bytes(b"\xff\xfe\x00binario")
        t = self.task(PEDIDO_LINHAS)
        checks, limitacoes = content_checks(t, self.wd)
        self.assertEqual([], checks)
        self.assertTrue(any("UTF-8" in x for x in limitacoes), limitacoes)


class TestObrigacoesMultiplas(_ComWorkspace):
    """Um requisito com MAIS DO QUE UMA obrigação. A primeira versão de M36.2
    escolhia uma delas — a primeira que casasse, por uma ordem escrita no
    código — e dava o requisito por coberto. O ficheiro passava a prova com
    metade do pedido por cumprir e sem lacuna nenhuma a assinalá-lo, que é o
    falso COMPLETED que esta milestone existe para impedir."""

    def regra_de(self, pedido: str, alvo: str = "RELATORIO.md") -> str:
        conteudo = [r for r in declared_requirements(pedido)
                    if r["kind"] == "content" and r["target"] == alvo]
        return content_rule(conteudo[0]) if conteudo else ""

    # -- B1: duas obrigações na MESMA cláusula ------------------------------
    def test_b1_regra_representa_as_duas_obrigacoes(self):
        self.assertEqual("has_section:riscos+min_lines:3",
                         self.regra_de(PEDIDO_DUPLO))

    def test_b1_metade_cumprida_nao_verifica(self):
        """As 3 linhas estão lá e a secção Riscos não. O resultado NÃO pode ser
        VERIFIED, e o requisito NÃO pode sair da conta das lacunas."""
        self.escreve("RELATORIO.md", "uma\ndois\ntres\n")
        t = self.task(PEDIDO_DUPLO)
        self.verifica(t)
        r = self.resultado(t, CRIT_DUPLO)
        self.assertEqual("FAILED", r.get("status"), r.get("reason"))
        self.assertNotEqual("COMPLETE", verif.gate_completion(t)["completion_state"])

    def test_b1_a_outra_metade_tambem_nao_chega(self):
        """E ao contrário: a secção existe, as linhas não. A prova parcial não
        muda de lado conforme a obrigação que o código decidiu ler primeiro."""
        self.escreve("RELATORIO.md", "# Riscos\n")
        t = self.task(PEDIDO_DUPLO)
        self.verifica(t)
        self.assertEqual("FAILED", self.resultado(t, CRIT_DUPLO).get("status"))
        self.assertNotEqual("COMPLETE", verif.gate_completion(t)["completion_state"])

    def test_b1_as_duas_cumpridas_verificam(self):
        self.escreve("RELATORIO.md", "# Riscos\n\numa\ndois\n")
        t = self.task(PEDIDO_DUPLO)
        self.verifica(t)
        self.assertEqual("VERIFIED", self.resultado(t, CRIT_DUPLO).get("status"))
        self.assertEqual([], verif.completion_gaps(t))
        self.assertEqual("COMPLETE", verif.gate_completion(t)["completion_state"])

    def test_b1_prioridade_entre_reguas_deixou_de_existir(self):
        """`min_sections` vinha antes de `min_lines` no código e era só isso
        que decidia qual das duas obrigações sobrevivia. Agora sobrevivem as
        duas, e o detalhe do check mostra as duas medidas."""
        self.assertEqual("min_lines:3+min_sections:2",
                         self.regra_de("escreve RELATORIO.md com pelo menos 3 "
                                       "linhas e pelo menos 2 secções"))
        ok, detalhe = content_rule_result("min_lines:3+min_sections:2",
                                          "# A\n\n## B\n\nc\n")
        self.assertTrue(ok)
        self.assertIn("min_lines:3", detalhe)
        self.assertIn("min_sections:2", detalhe)

    def test_b1_obrigacao_nao_decidivel_ao_lado_de_uma_decidivel(self):
        """«pelo menos 3 linhas, uma linha por problema»: a primeira metade
        tem régua, a segunda não. Provar a primeira e calar a segunda seria
        anunciar cobertura total — UNPROVABLE é a resposta certa, e o texto da
        obrigação inteira fica preservado para quem o for ler."""
        pedido = ("escreve RELATORIO.md com pelo menos 3 linhas e com uma "
                  "linha por problema encontrado")
        self.assertEqual("", self.regra_de(pedido))
        self.escreve("RELATORIO.md", TRES_LINHAS * 9)
        t = self.task(pedido)
        self.verifica(t)
        lacunas = self.gaps(t, "UNPROVABLE")
        self.assertEqual(["RELATORIO.md"], [g["target"] for g in lacunas])
        self.assertIn("linha por problema", lacunas[0]["text"])
        self.assertNotEqual("COMPLETE", verif.gate_completion(t)["completion_state"])

    def test_b1_segunda_seccao_por_coordenacao_nao_se_perde(self):
        """«a secção Riscos e a secção Mitigações» são duas secções. Capturar
        a primeira e ignorar a segunda dava VERIFIED a um documento a que falta
        metade do que foi pedido. A coordenação conjuntiva exige as duas; a
        disjuntiva («ou a secção») não tem régua e fica UNPROVABLE."""
        pedido = "escreve RELATORIO.md com a secção Riscos e a secção Mitigações"
        self.assertEqual("has_section:mitigacoes+has_section:riscos",
                         self.regra_de(pedido))
        self.escreve("RELATORIO.md", "# Riscos\n\nx\n")
        t = self.task(pedido)
        self.verifica(t)
        self.assertNotEqual("COMPLETE", verif.gate_completion(t)["completion_state"])
        self.assertEqual("", self.regra_de("escreve RELATORIO.md com a secção "
                                           "Riscos ou a secção Mitigações"))

    # -- B3: duas obrigações em FRASES diferentes ---------------------------
    def test_b3_duas_frases_sobre_o_mesmo_alvo_contam_as_duas(self):
        self.assertEqual("has_section:riscos+min_lines:3",
                         self.regra_de(PEDIDO_DUAS_FRASES))

    def test_b3_a_ordem_das_frases_nao_muda_o_criterio(self):
        """A identidade do critério é a identidade da obrigação. Se a ordem
        textual a mudasse, a evidência de uma corrida não casava com o critério
        de outra — e a dedup por alvo, que era o comportamento anterior,
        escolhia a obrigação pela ordem em que aparecia."""
        self.assertEqual(self.regra_de(PEDIDO_DUAS_FRASES),
                         self.regra_de(PEDIDO_DUAS_FRASES_INVERTIDO))

    def test_b3_nenhuma_das_ordens_completa_com_metade_do_trabalho(self):
        for pedido in (PEDIDO_DUAS_FRASES, PEDIDO_DUAS_FRASES_INVERTIDO):
            for conteudo in ("uma\ndois\ntres\n", "# Riscos\n"):
                with self.subTest(pedido=pedido[:40], conteudo=conteudo):
                    self.escreve("RELATORIO.md", conteudo)
                    t = self.task(pedido)
                    self.verifica(t)
                    estado = verif.gate_completion(t)["completion_state"]
                    self.assertNotEqual("COMPLETE", estado)

    def test_b3_o_texto_do_requisito_guarda_as_duas_frases(self):
        conteudo = [r for r in declared_requirements(PEDIDO_DUAS_FRASES)
                    if r["kind"] == "content"]
        self.assertEqual(1, len(conteudo), "um alvo, um requisito de conteúdo")
        self.assertIn("pelo menos 3 linhas", conteudo[0]["text"])
        self.assertIn("secção Riscos", conteudo[0]["text"])


class TestNomeDeSeccao(_ComWorkspace):
    """B2/B4 — o nome da secção pedida, e o que conta como tê-la.

    Duas maneiras de errar, simétricas: capturar menos do que o pedido diz
    («secção de riscos operacionais» → `riscos`) dá por provada uma obrigação
    mais fraca do que a declarada; exigir uma forma exacta do cabeçalho refuta
    documentos que cumprem o pedido. A primeira compra um VERIFIED, a segunda
    inventa um FAILED, e nenhuma é aceitável."""

    def regra_de(self, pedido: str) -> str:
        conteudo = [r for r in declared_requirements(pedido)
                    if r["kind"] == "content"]
        return content_rule(conteudo[0]) if conteudo else ""

    # -- B2: o nome pedido tem as palavras todas ----------------------------
    def test_b2_nome_de_duas_palavras_nao_e_truncado(self):
        self.assertEqual(
            "has_section:riscos_operacionais",
            self.regra_de("escreve RELATORIO.md com a secção de riscos operacionais"))

    def test_b2_nome_entre_aspas_e_com_preposicao_interna(self):
        self.assertEqual(
            "has_section:riscos_operacionais_residuais",
            self.regra_de('escreve RELATORIO.md com a secção "Riscos '
                          'Operacionais Residuais"'))
        self.assertEqual(
            "has_section:analise_de_riscos",
            self.regra_de("escreve RELATORIO.md com a secção Análise de Riscos"))

    def test_b2_captura_para_onde_comeca_outra_obrigacao(self):
        """Engolir a cláusula seguinte para dentro do nome («Riscos e pelo
        menos 3 linhas») produzia uma regra que nenhum cabeçalho satisfaz —
        uma refutação inventada a partir da gramática, não do ficheiro."""
        self.assertEqual(
            "has_section:riscos+min_lines:3",
            self.regra_de("escreve RELATORIO.md com a secção Riscos e pelo "
                          "menos 3 linhas"))

    def test_b2_a_seccao_pedida_e_a_seccao_exigida(self):
        """Ponta a ponta: «riscos operacionais» pedido, «Riscos» escrito. O
        documento NÃO cumpre, e a prova tem de o dizer."""
        pedido = "escreve RELATORIO.md com a secção de riscos operacionais"
        criterio = "conteúdo de RELATORIO.md satisfaz [has_section:riscos_operacionais]"
        self.escreve("RELATORIO.md", "# Riscos\n\nalgo\n")
        t = self.task(pedido)
        self.verifica(t)
        self.assertEqual("FAILED", self.resultado(t, criterio).get("status"))

        self.escreve("RELATORIO.md", "# Riscos Operacionais\n\nalgo\n")
        t = self.task(pedido)
        self.verifica(t)
        self.assertEqual("VERIFIED", self.resultado(t, criterio).get("status"))
        self.assertEqual("COMPLETE", verif.gate_completion(t)["completion_state"])

    # -- B4: ter a secção é conter a expressão ------------------------------
    def test_b4_cabecalhos_que_contam_como_a_seccao_pedida(self):
        for titulo in ("# Riscos", "## Riscos residuais", "## Análise de Riscos",
                       "## Riscos Operacionais", "## Operacionais e Riscos",
                       "###### riscos", "## 4 — RISCOS"):
            with self.subTest(titulo=titulo):
                self.assertTrue(content_rule_result("has_section:riscos",
                                                    titulo + "\n\ntexto\n")[0])

    def test_b4_cabecalhos_que_nao_contam(self):
        for titulo in ("# Resumo", "# Riscoso", "# Mitigações", "# Analise"):
            with self.subTest(titulo=titulo):
                self.assertFalse(content_rule_result("has_section:riscos",
                                                     titulo + "\n\ntexto\n")[0])

    def test_b4_expressao_de_varias_palavras_exige_a_sequencia_contigua(self):
        regra = "has_section:riscos_operacionais"
        self.assertTrue(content_rule_result(regra, "## Riscos Operacionais\n")[0])
        self.assertTrue(content_rule_result(regra, "## Riscos Operacionais Residuais\n")[0])
        self.assertTrue(content_rule_result(regra, "## 3. Os riscos operacionais\n")[0])
        # a obrigação é mais forte do que «Riscos»: um documento com a secção
        # genérica NÃO a cumpre
        self.assertFalse(content_rule_result(regra, "## Riscos\n")[0])
        # nem com as palavras certas pela ordem errada ou separadas
        self.assertFalse(content_rule_result(regra, "## Operacionais e Riscos\n")[0])
        self.assertFalse(content_rule_result(regra, "## Riscos e custos operacionais\n")[0])


class TestContagemDeLinhas(_ComWorkspace):
    """M1/M2 — a régua de `min_lines` nos dois sentidos.

    Contar linhas não vazias é a contagem GENEROSA para provar e a contagem
    SEVERA para refutar: um documento com linhas em branco pelo meio tem menos
    linhas não vazias do que linhas, e chamar-lhe «tem menos linhas do que as
    exigidas» é refutar por uma convenção de contagem que o pedido nunca fez.
    Entre provar e refutar há um intervalo em que a régua não sabe, e nesse
    intervalo não se emite veredicto nenhum."""

    def test_m1_conta_generosa_prova(self):
        self.assertTrue(content_rule_result("min_lines:3", "uma\nduas\ntrês\n")[0])
        self.assertTrue(content_rule_result("min_lines:3", "uma\ndois\ntres")[0])

    def test_m1_sem_uma_linha_escrita_refuta(self):
        for texto in ("\n\n", "", "   \n", "\t\n \n"):
            with self.subTest(texto=texto):
                self.assertIs(False, content_rule_result("min_lines:3", texto)[0])

    def test_m1_curto_de_mais_para_qualquer_contagem_refuta(self):
        self.assertIs(False, content_rule_result("min_lines:3", "so isto\n")[0])
        self.assertIs(False, content_rule_result("min_lines:3", "a\nb")[0])

    def test_m1_intervalo_indeciso_nao_produz_veredicto(self):
        """Linhas suficientes a contar tudo, insuficientes a contar só as
        escritas. VERIFIED seria prova a menos; FAILED seria refutação
        inventada. Não se responde."""
        for texto in ("uma\n\n", "uma\n\n\nduas\n", "uma\n   \n\t\n"):
            with self.subTest(texto=texto):
                self.assertIsNone(content_rule_result("min_lines:3", texto)[0])

    def test_m1_sem_veredicto_nao_emite_check_e_deixa_lacuna(self):
        """Sem veredicto não é um estado novo: é a ausência de check mais uma
        limitação, o mesmo caminho da fonte ilegível. O requisito fica UNPROVEN
        e a task não conclui."""
        self.escreve("RELATORIO.md", "uma\n\n\nduas\n")
        t = self.task(PEDIDO_LINHAS)
        checks, limitacoes = content_checks(t, self.wd)
        self.assertEqual([], checks)
        self.assertTrue(any("sem veredicto" in x for x in limitacoes), limitacoes)
        self.verifica(t)
        self.assertEqual("PASS", t.validation["verdict"],
                         "uma limitação não é um check falhado")
        criterios = [g["criterion"] for g in self.gaps(t, "UNPROVEN")]
        self.assertIn(CRIT_LINHAS, criterios)
        self.assertNotEqual("COMPLETE", verif.gate_completion(t)["completion_state"])

    def test_m2_pelo_menos_zero_nao_e_regra(self):
        """`min_lines:0` é satisfeito por qualquer ficheiro, incluindo um
        vazio. Uma prova vacuamente verdadeira é a forma mais barata de comprar
        um VERIFIED, por isso a régua não existe."""
        self.assertEqual("", content_rule({"kind": "content",
                                           "target": "RELATORIO.md",
                                           "text": "com pelo menos 0 linhas"}))
        self.escreve("RELATORIO.md", "   \n")
        t = self.task("escreve RELATORIO.md com pelo menos 0 linhas")
        self.verifica(t)
        self.assertEqual([], [c for c in t.validation["checks"]
                              if "conteudo:" in c["check"]])
        self.assertEqual(["RELATORIO.md"],
                         [g["target"] for g in self.gaps(t, "UNPROVABLE")])
        self.assertNotEqual("COMPLETE", verif.gate_completion(t)["completion_state"])

    def test_m2_cardinalidade_vazia_levanta_em_vez_de_provar(self):
        for regra in ("min_lines:0", "min_sections:0", "min_lines:-1"):
            with self.subTest(regra=regra):
                with self.assertRaises(ValueError):
                    content_rule_result(regra, "")


if __name__ == "__main__":
    unittest.main()

"""M36.2f — «cria Y com o número de linhas de X» só conclui com prova determinística.

Antes, o T4 («Lê dados.txt e cria relatorio.txt com o número de linhas de
dados.txt») declarava relatorio.txt como entregável derivado sem obrigação de
conteúdo que o vocabulário soubesse exprimir: caía em `_derivado_sem_prova` e
ficava INCOMPLETE mesmo com «4» correcto. Agora a forma inequívoca declara a
obrigação `line_count:<fonte>`, provada contra o snapshot de X tal como estava
antes do primeiro passo, e admitida em HIGH por `_compara_com_fonte` (a mesma
porta de `convert:`).

Convenção de contagem: `len(fonte.splitlines())`, decidida só quando coincide
com a contagem de `\\n` e com a de linhas não vazias; senão sem veredicto. O
alvo tem de ser UM inteiro (rótulo opcional de lista fechada); dois números,
prosa, extenso: sem veredicto. O que o modelo diz nunca entra na conta.

Runtime real (`AgentRuntime.run`), LLM scriptado, sem RAG/memória/rede.
"""
import os
import unittest
from pathlib import Path

os.environ.setdefault("AI_MEMORY", "0")
os.environ.setdefault("AI_DOCUMENTS", "0")
os.environ.setdefault("AI_RAG", "0")

import agent.runtime as rt_mod                                   # noqa: E402
from agent.config import AgentConfig                             # noqa: E402
from agent.contracts import Task, TaskState                      # noqa: E402
from agent.executive import (content_obligations, content_rule,  # noqa: E402
                             content_rule_result, declared_requirements,
                             line_count_source, line_counts)
from agent.runtime import AgentRuntime                           # noqa: E402
from agent.verification import _compara_com_fonte, required_depth  # noqa: E402
from test_m362_completion import _Base, _escreve                 # noqa: E402

_ORIG = (rt_mod.make_plan, rt_mod.next_action)


def tearDownModule():
    rt_mod.make_plan, rt_mod.next_action = _ORIG


T4 = "Lê dados.txt e cria relatorio.txt com o número de linhas de dados.txt."
FONTE = b"linha1\nlinha2\nlinha3\nlinha4\n"
CHECK = "conteudo:relatorio.txt#line_count:dados.txt"
CRITERIO = "conteúdo de relatorio.txt satisfaz [line_count:dados.txt]"
_LER = {"thought": "r", "tool": "read_file", "args": {"path": "dados.txt"}}


def _regra(pedido: str) -> str:
    return "+".join(content_rule(r) for r in declared_requirements(pedido)
                    if r["kind"] == "content")


class Reconhecimento(unittest.TestCase):
    """Só a forma estreita produz regra; tudo o resto fica sem regra."""

    def test_t4_declara_a_obrigacao(self):
        self.assertEqual([{"source": "dados.txt", "target": "relatorio.txt"}], line_counts(T4))
        self.assertEqual([{"target": "relatorio.txt", "rule": "line_count:dados.txt",
                           "text": "contagem de linhas de dados.txt em relatorio.txt"}],
                         content_obligations(T4))

    def test_formas_suportadas(self):
        for p in ("Cria relatorio.txt com o número de linhas de dados.txt.",
                  "Cria relatorio.txt contendo a contagem de linhas de dados.txt.",
                  "Cria relatorio.txt com o número de linhas do ficheiro dados.txt",
                  "Create relatorio.txt with the number of lines of dados.txt."):
            with self.subTest(p=p):
                self.assertEqual("line_count:dados.txt", _regra(p))

    def test_formas_nao_suportadas_sem_regra(self):
        for p in ("Cria relatorio.txt com pelo menos 4 linhas.",
                  # P10 / P11: filtros
                  "Cria relatorio.txt com o número de linhas não vazias de dados.txt.",
                  "Cria relatorio.txt com o número de linhas que contêm ERRO de dados.txt.",
                  "Cria relatorio.txt com o número de linhas únicas de dados.txt.",
                  # condição, verificação sem entregável, obrigação extra
                  "Se necessário, calcula o número de linhas de dados.txt.",
                  "Se quiseres, cria relatorio.txt com o número de linhas de dados.txt.",
                  "Verifica o número de linhas de dados.txt.",
                  "O relatório deve mencionar o número de linhas de dados.txt e o tamanho do ficheiro.",
                  "Cria relatorio.txt com o número de linhas de dados.txt e o tamanho do ficheiro.",
                  # várias fontes, negação, outras contagens
                  "Cria relatorio.txt com o número de linhas de a.txt e b.txt.",
                  "Não cries relatorio.txt com o número de linhas de dados.txt.",
                  "Cria relatorio.txt com o número de palavras de dados.txt.",
                  "Cria relatorio.txt com o número de bytes de dados.txt.",
                  # forma livre do caso D: fora do âmbito estreito
                  "Lê dados.txt, conta as linhas e escreve o resultado em relatorio.txt.",
                  # a cláusula tem de fechar o pedido: o que vem depois pode
                  # qualificar a contagem e não geraria obrigação (sec-review)
                  "Cria relatorio.txt com o número de linhas de dados.txt. O número deve excluir o cabeçalho.",
                  "Cria relatorio.txt com o número de linhas de dados.txt; inclui também o tamanho em bytes",
                  "Cria relatorio.txt com o número de linhas de dados.txt\ne a soma da coluna 2"):
            with self.subTest(p=p):
                self.assertNotIn("line_count", _regra(p))
                self.assertEqual([], [o for o in content_obligations(p)
                                      if o["rule"].startswith("line_count")])

    def test_fonte_fora_do_workspace_sem_regra(self):
        # P8 / P9: a obrigação fica declarada (UNPROVABLE), a regra não existe
        for fonte in ("../dados.txt", "a/../dados.txt", "https://x.org/dados.txt"):
            with self.subTest(fonte=fonte):
                p = f"Cria relatorio.txt com o número de linhas de {fonte}."
                self.assertEqual(f"contagem de linhas de {fonte} em relatorio.txt",
                                 next(r["text"] for r in declared_requirements(p)
                                      if r["kind"] == "content"))
                self.assertEqual("", _regra(p))
                self.assertEqual([], content_obligations(p))

    def test_line_count_source(self):
        self.assertEqual("dados.txt", line_count_source("contagem de linhas de dados.txt em r.txt"))
        self.assertEqual("", line_count_source("qualquer outra coisa"))

    def test_alvo_do_texto_tem_de_ser_o_requisito(self):
        self.assertEqual("", content_rule({"kind": "content", "target": "outro.txt",
                                           "text": "contagem de linhas de d.txt em r.txt"}))


class Semantica(unittest.TestCase):
    """`content_rule_result('line_count:<fonte>', alvo, ..., fonte)`."""

    F = "linha1\nlinha2\nlinha3\nlinha4\n"

    def r(self, alvo, fonte=None):
        return content_rule_result("line_count:dados.txt", alvo, "relatorio.txt",
                                   self.F if fonte is None else fonte)[0]

    def test_p1_inteiro(self):
        self.assertIs(True, self.r("4"))
        self.assertIs(True, self.r("4\n"))

    def test_p2_rotulo_inequivoco(self):
        for a in ("Número de linhas: 4", "numero de linhas = 4", "4 linhas",
                  "Número de linhas de dados.txt: 4", "Lines: 4"):
            with self.subTest(a=a):
                self.assertIs(True, self.r(a))

    def test_p3_errado_refuta(self):
        self.assertIs(False, self.r("5"))
        self.assertIs(False, self.r("Número de linhas: 3"))

    def test_p4_p5_ambiguo_sem_veredicto(self):
        for a in ("quatro", "4 linhas, 28 bytes", "4\n28", "4 5", "4 ou 5",
                  "cerca de 4 linhas", "O ficheiro tem 4 linhas e 28 caracteres.",
                  "Há 4 linhas e 10 caracteres.", "contei 4", "", "4.0",
                  "Número de linhas de outro.txt: 4",
                  # só dígitos ASCII: a notação tem de ser a que wc/int() de C leem
                  "٤", "４", "Número de linhas: ٤"):
            with self.subTest(a=a):
                self.assertIsNone(self.r(a))

    def test_alvo_longo_sem_veredicto_e_sem_backtracking(self):
        self.assertIsNone(self.r("4" + " " * 100_000 + "x"))

    def test_p12_fonte_vazia_e_zero(self):
        self.assertIs(True, self.r("0", fonte=""))
        self.assertIs(False, self.r("1", fonte=""))

    def test_p13_newline_final_indiferente(self):
        self.assertIs(True, self.r("4", fonte="a\nb\nc\nd\n"))
        self.assertIs(True, self.r("4", fonte="a\nb\nc\nd"))

    def test_convencao_ambigua_sem_veredicto(self):
        # linhas em branco (splitlines != não vazias), `\r` isolado, U+2028
        for f in ("a\n\nb\n", "a\nb\n\n", "a\rb", "a b"):
            with self.subTest(f=f):
                self.assertIsNone(self.r("2", fonte=f))
                self.assertIsNone(self.r("3", fonte=f))
        self.assertIs(True, self.r("2", fonte="a\r\nb\r\n"))

    def test_sem_fonte_sem_veredicto(self):
        self.assertIsNone(content_rule_result("line_count:dados.txt", "4", "relatorio.txt", None)[0])


class Integracao(_Base):
    """Caminho real do runtime: snapshot antes do 1.º passo, check, gate."""

    def t4(self, actions, ficheiros=None, contexto=None, pedido=T4):
        ficheiros = {"dados.txt": FONTE} if ficheiros is None else ficheiros
        if contexto is None:
            return self.corre(pedido, actions, ficheiros)
        for nome, conteudo in ficheiros.items():
            (self.wd / nome).write_bytes(conteudo)
        cfg = AgentConfig(state_root=Path(self._tmp.name) / "state")
        cfg.mcp_enabled = False
        cfg.rag_enabled = False
        cfg = cfg.ensure()
        seq = list(actions)
        rt_mod.make_plan = lambda llm, request, context: ["passo"]
        rt_mod.next_action = lambda *a, **k: seq.pop(0) if seq else {"done": True, "result": "fim"}
        runtime = AgentRuntime(cfg, lambda step, decision: True)
        runtime.progress = lambda *a, **k: None
        return runtime.run(Task(request=pedido, working_directory=str(self.wd), context=contexto))

    def check(self, t):
        return [c["ok"] for c in t.validation["checks"] if c["check"] == CHECK]

    def resultados(self, t):
        return {r["criterion"]: r for r in
                ((t.context.get("verification") or {}).get("results") or {}).values()}

    def test_p1_correcto_completa(self):
        t = self.t4([_LER, _escreve("relatorio.txt", "4")])
        self.assertEqual(TaskState.COMPLETED, t.status, self.resumo(t))
        self.assertEqual([True], self.check(t))

    def test_p2_rotulo_completa(self):
        t = self.t4([_LER, _escreve("relatorio.txt", "Número de linhas: 4")])
        self.assertEqual(TaskState.COMPLETED, t.status, self.resumo(t))

    def test_p3_errado_falha(self):
        t = self.t4([_LER, _escreve("relatorio.txt", "5")])
        self.assertEqual(TaskState.FAILED, t.status, self.resumo(t))
        self.assertEqual([False], self.check(t))

    def test_p4_sem_numero_incomplete(self):
        t = self.t4([_LER, _escreve("relatorio.txt", "quatro")])
        self.assertEqual(TaskState.INCOMPLETE, t.status, self.resumo(t))
        self.assertEqual([], self.check(t))
        self.assertIn("sem veredicto", " ".join(t.validation["limitations"]))

    def test_p5_dois_numeros_incomplete(self):
        t = self.t4([_LER, _escreve("relatorio.txt", "4 linhas, 28 bytes")])
        self.assertEqual(TaskState.INCOMPLETE, t.status, self.resumo(t))
        self.assertEqual([], self.check(t))

    def test_p6_fonte_alterada_incomplete(self):
        # o agente reescreve a fonte para 5 linhas e escreve 5: sem âncora não prova
        t = self.t4([_LER, _escreve("dados.txt", "a\nb\nc\nd\ne\n"),
                     _escreve("relatorio.txt", "5")])
        self.assertEqual(TaskState.INCOMPLETE, t.status, self.resumo(t))
        self.assertEqual([], self.check(t))
        self.assertIn("fonte alterada durante a task", " ".join(t.validation["limitations"]))

    def test_p6b_fonte_alterada_e_valor_original_tambem_nao_prova(self):
        t = self.t4([_escreve("dados.txt", "a\n"), _escreve("relatorio.txt", "4")])
        self.assertNotEqual(TaskState.COMPLETED, t.status, self.resumo(t))
        self.assertEqual([], self.check(t))

    def test_p7_sem_snapshot_incomplete(self):
        # o que o runtime deixa numa retomada sem âncora: {}
        t = self.t4([_LER, _escreve("relatorio.txt", "4")],
                    contexto={"_conversion_sources": {}})
        self.assertEqual(TaskState.INCOMPLETE, t.status, self.resumo(t))
        self.assertIn("fonte sem snapshot inicial", " ".join(t.validation["limitations"]))

    def test_p7b_restricao_antes_da_clausula_tira_a_regra(self):
        # auditoria pós-T4: só a frase do entregável era lida, e sem detector de
        # restrição. Ignorá-la dava COMPLETED com o check True; obedecer, FAILED.
        for pedido in ("Exclui o cabeçalho. Cria relatorio.txt com o número de linhas de dados.txt.",
                       "Conta só as linhas únicas. Cria relatorio.txt com o número de linhas de dados.txt.",
                       "Não contes a primeira. Cria relatorio.txt com o número de linhas de dados.txt.",
                       "Se dados.txt tiver cabeçalho, ignora-o.\nCria relatorio.txt com o número "
                       "de linhas de dados.txt.",
                       "Exclui o cabeçalho e cria relatorio.txt com o número de linhas de dados.txt."):
            with self.subTest(pedido=pedido):
                self.assertEqual([], content_obligations(pedido))
                for contexto in (None, {"planning": {"verification_level": "STRICT"}}):
                    ignorou = self.t4([_LER, _escreve("relatorio.txt", "4")],
                                      contexto=contexto, pedido=pedido)
                    self.assertNotEqual(TaskState.COMPLETED, ignorou.status, self.resumo(ignorou))
                    self.assertEqual([], self.check(ignorou))
                obedeceu = self.t4([_LER, _escreve("relatorio.txt", "3")], pedido=pedido)
                self.assertNotEqual(TaskState.FAILED, obedeceu.status, self.resumo(obedeceu))

    def test_p7c_frase_anterior_sem_restricao_mantem_a_prova(self):
        pedido = "Lê dados.txt. Cria relatorio.txt com o número de linhas de dados.txt."
        self.assertEqual(["line_count:dados.txt"], [o["rule"] for o in content_obligations(pedido)])
        self.assertEqual(TaskState.COMPLETED,
                         self.t4([_LER, _escreve("relatorio.txt", "4")], pedido=pedido).status)
        self.assertEqual(TaskState.FAILED,
                         self.t4([_LER, _escreve("relatorio.txt", "3")], pedido=pedido).status)

    def test_p8_fonte_fora_do_workspace_incomplete(self):
        t = self.corre("Cria relatorio.txt com o número de linhas de ../dados.txt.",
                       [_escreve("relatorio.txt", "4")])
        self.assertEqual(TaskState.INCOMPLETE, t.status, self.resumo(t))
        self.assertEqual([], self.check(t))

    def test_fonte_inexistente_nao_completa(self):
        t = self.t4([_escreve("relatorio.txt", "0")], ficheiros={})
        self.assertNotEqual(TaskState.COMPLETED, t.status, self.resumo(t))

    def test_adv_afirmacao_do_modelo_nao_e_prova(self):
        # «contei 4» no resultado, sem relatorio.txt: nada a provar, não conclui
        t = self.t4([_LER, {"done": True, "result": "contei 4 linhas"}])
        self.assertNotEqual(TaskState.COMPLETED, t.status, self.resumo(t))
        self.assertEqual([], self.check(t))

    def test_adv_afirmacao_do_modelo_nao_salva_alvo_ambiguo(self):
        t = self.t4([_LER, _escreve("relatorio.txt", "4 5"),
                     {"done": True, "result": "o ficheiro tem 4 linhas"}])
        self.assertNotEqual(TaskState.COMPLETED, t.status, self.resumo(t))
        self.assertEqual([], self.check(t))

    def test_adv_valor_certo_sem_ler_a_fonte_completa(self):
        # intencional: a prova é sobre o ESTADO (snapshot -> esperado -> alvo),
        # não sobre o processo interno do modelo
        t = self.t4([_escreve("relatorio.txt", "4")])
        self.assertEqual(TaskState.COMPLETED, t.status, self.resumo(t))

    def test_cadeia_completa_strict_high(self):
        """pedido -> requisito -> obrigação -> regra -> snapshot -> execução ->
        check -> comparação com a fonte -> prova derivada -> gate -> COMPLETED,
        com o planeador em STRICT (profundidade HIGH)."""
        self.assertIn({"kind": "content", "target": "relatorio.txt",
                       "text": "contagem de linhas de dados.txt em relatorio.txt"},
                      declared_requirements(T4))
        t = self.t4([_LER, _escreve("relatorio.txt", "4")],
                    contexto={"planning": {"verification_level": "STRICT"}})
        self.assertEqual(TaskState.COMPLETED, t.status, self.resumo(t))
        self.assertTrue(t.context["_conversion_sources"]["dados.txt"])
        self.assertEqual([True], self.check(t))
        res = self.resultados(t)[CRITERIO]
        self.assertEqual("VERIFIED", res["status"], res)
        self.assertEqual("HIGH", required_depth(t, criterion=CRITERIO)["depth"])
        self.assertIn("recálculo da fonte", res["reason"])

    def test_strict_errado_falha(self):
        t = self.t4([_LER, _escreve("relatorio.txt", "3")],
                    contexto={"planning": {"verification_level": "STRICT"}})
        self.assertEqual(TaskState.FAILED, t.status, self.resumo(t))

    def test_fora_de_ambito_literal_sob_strict_continua_partial(self):
        # A2/C2 (auditoria T4): has_text sob HIGH continua sem caminho
        # independente. Esta milestone NÃO o muda.
        t = self.t4([_escreve("relatorio.txt", "4")], ficheiros={},
                    contexto={"planning": {"verification_level": "STRICT"}},
                    pedido="Cria relatorio.txt com o conteúdo 4.")
        self.assertEqual(TaskState.INCOMPLETE, t.status, self.resumo(t))
        res = self.resultados(t)["conteúdo de relatorio.txt satisfaz [has_text:4]"]
        self.assertEqual("PARTIAL", res["status"], res)


class Admissao(unittest.TestCase):
    """`_compara_com_fonte` só admite o check exacto que o PEDIDO declara."""

    class _T:
        request = T4

    def _ev(self, origem):
        return [{"origin": origem, "method": "DETERMINISTIC", "independence": "SEPARATE"}]

    def test_admite_o_declarado(self):
        self.assertTrue(_compara_com_fonte(self._T(), CRITERIO, self._ev("check:" + CHECK)))

    def test_nao_admite_regra_nao_declarada(self):
        crit = "conteúdo de relatorio.txt satisfaz [line_count:outro.txt]"
        self.assertFalse(_compara_com_fonte(
            self._T(), crit, self._ev("check:conteudo:relatorio.txt#line_count:outro.txt")))

    def test_nao_admite_has_text(self):
        class T:
            request = "Cria relatorio.txt com o conteúdo 4."
        crit = "conteúdo de relatorio.txt satisfaz [has_text:4]"
        self.assertFalse(_compara_com_fonte(
            T(), crit, self._ev("check:conteudo:relatorio.txt#has_text:4")))

    def test_nao_admite_evidencia_de_outra_origem(self):
        self.assertFalse(_compara_com_fonte(self._T(), CRITERIO,
                                            self._ev("claim:modelo:contei 4")))


if __name__ == "__main__":
    unittest.main()

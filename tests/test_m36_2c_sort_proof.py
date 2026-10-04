"""M36.2c — «Ordena X em Y» só conclui com prova determinística de ordenação.

Antes, «ordena nomes.txt e grava em nomes_ordenados.txt» declarava o alvo como
derivado sem obrigação que o vocabulário de prova soubesse exprimir: caía em
`_derivado_sem_prova` e ficava INCOMPLETE mesmo quando a ordenação estava
correcta (E2E e-file-transform, Missão 2). Agora a ordenação declara Y como
entregável e uma obrigação `sorted:<direc>-<kind>`, provada comparando Y com o
snapshot de X tal como X estava antes do primeiro passo.

A prova é 1:1 (multiconjunto igual: nem adição, nem remoção, nem dedução) mais
ordem exacta pelo critério. Critério ambíguo (nenhum, dois critérios, duas
direcções) ou restrição (dedup/filtro/top) não produzem regra: UNPROVABLE,
INCOMPLETE, nunca uma prova inventada. `sorted` prova o CONTEÚDO ordenado; não
resolve a folha subsumida (B1), que é ortogonal.

Runtime real (`AgentRuntime.run`), LLM scriptado, sem RAG/memória/rede.
"""
import os
import unittest

os.environ.setdefault("AI_MEMORY", "0")
os.environ.setdefault("AI_DOCUMENTS", "0")
os.environ.setdefault("AI_RAG", "0")

import agent.runtime as rt_mod                                   # noqa: E402
from agent.contracts import TaskState                            # noqa: E402
from agent.executive import (content_obligations, content_rule,  # noqa: E402
                             content_rule_result, declared_requirements,
                             sorts, sort_source)
from test_m362_completion import _Base, _escreve                 # noqa: E402

_ORIG = (rt_mod.make_plan, rt_mod.next_action)


def tearDownModule():
    rt_mod.make_plan, rt_mod.next_action = _ORIG


# caso de referência (E2E e-file-transform)
FONTE = "carlos\nana\nbruno\ndiana\n"
ORDENADO = "ana\nbruno\ncarlos\ndiana"       # sem newline final: 4 linhas


def _regra(pedido: str) -> str:
    return "+".join(content_rule(r) for r in declared_requirements(pedido)
                    if r["kind"] == "content")


class Reconhecimento(unittest.TestCase):
    """Detecção da ordenação e recusa determinística do que é ambíguo."""

    def test_criterio_alfabetico_e_o_caso_benchmark(self):
        p = "Lê nomes.txt, ordena as linhas alfabeticamente e grava o resultado em nomes_ordenados.txt."
        self.assertEqual([("nomes.txt", "nomes_ordenados.txt", "asc-lex")],
                         [(s["source"], s["target"], s["mode"]) for s in sorts(p)])
        self.assertEqual([{"target": "nomes_ordenados.txt", "rule": "sorted:asc-lex",
                           "text": "ordenação asc-lex de nomes.txt em nomes_ordenados.txt"}],
                         content_obligations(p))
        self.assertEqual("sorted:asc-lex", _regra(p))

    def test_criterio_numerico_e_direccao(self):
        self.assertEqual("sorted:asc-num",
                         _regra("Ordena valores.txt numericamente e grava em out.txt."))
        self.assertEqual("sorted:desc-num",
                         _regra("Ordena valores.txt por valor de forma decrescente e grava em out.txt."))
        self.assertEqual("sorted:desc-lex",
                         _regra("Ordena nomes.txt alfabeticamente por ordem decrescente e grava em out.txt."))

    def test_ambiguo_nao_produz_regra(self):
        # sem critério, dois critérios, duas direcções, ou restrição: UNPROVABLE
        for pedido in ("Ordena nomes.txt e grava em out.txt.",
                       "Ordena nomes.txt alfabeticamente e numericamente em out.txt.",
                       "Ordena nomes.txt por ordem crescente e decrescente em out.txt.",
                       "Ordena nomes.txt sem duplicados e grava em out.txt.",
                       "Ordena apenas os erros de log.txt em out.txt.",
                       "Ordena os primeiros de nomes.txt em out.txt."):
            with self.subTest(pedido=pedido):
                self.assertEqual([], content_obligations(pedido))
                self.assertEqual("", _regra(pedido))

    def test_negacao_nao_declara(self):
        self.assertEqual([], content_obligations(
            "Nao ordenes nomes.txt alfabeticamente em out.txt."))

    def test_fonte_insegura_nao_tem_regra(self):
        # com verbo de criação (o caso perigoso): o prefixo truncado por
        # `_FICHEIRO_NOMEADO` é reconstruído, senão «../secret.txt» chegava como
        # «secret.txt» e provava-se contra o ficheiro errado no workspace
        for pedido in ("Ordena ../nomes.txt alfabeticamente em out.txt.",
                       "Ordena /etc/nomes.txt alfabeticamente em out.txt.",
                       "Ordena ~/nomes.txt alfabeticamente em out.txt.",
                       "Ordena ../secret.txt alfabeticamente e grava em out.txt.",
                       "Ordena /etc/nomes.txt alfabeticamente e grava em out.txt.",
                       "Ordena ~/nomes.txt alfabeticamente e grava em out.txt.",
                       "Ordena sub/../../secret.txt alfabeticamente e grava em out.txt."):
            with self.subTest(pedido=pedido):
                self.assertEqual([], content_obligations(pedido))
                # invariante ao nível de sorts(): nunca uma fonte com «..»
                for s in sorts(pedido):
                    self.assertNotIn("..", s["source"])


class Semantica(unittest.TestCase):
    """`content_rule_result('sorted:...')` directo: positivos, negativos e os
    vectores adversariais §10. A régua só lê `fonte` (o snapshot) e `alvo` (o
    texto no disco); nenhuma metadata do modelo entra."""

    def rr(self, modo, alvo, fonte):
        return content_rule_result(f"sorted:{modo}", alvo, "out.txt", fonte)

    # positivos
    def test_benchmark_asc_lex(self):
        self.assertTrue(self.rr("asc-lex", ORDENADO, FONTE)[0])

    def test_ja_ordenado(self):
        self.assertTrue(self.rr("asc-lex", "ana\nbruno", "ana\nbruno")[0])

    def test_desc_lex(self):
        self.assertTrue(self.rr("desc-lex", "diana\ncarlos\nbruno\nana", FONTE)[0])

    def test_asc_num(self):
        self.assertTrue(self.rr("asc-num", "2\n10\n30", "10\n2\n30")[0])

    def test_desc_num(self):
        self.assertTrue(self.rr("desc-num", "30\n10\n2", "10\n2\n30")[0])

    def test_num_decimais_e_negativos(self):
        self.assertTrue(self.rr("asc-num", "-3\n1.5\n2", "1.5\n-3\n2")[0])

    # negativos determinísticos
    def test_B_swap_refuta(self):
        self.assertFalse(self.rr("asc-lex", "ana\ncarlos\nbruno\ndiana", FONTE)[0])

    def test_D_linha_em_falta_refuta(self):
        self.assertFalse(self.rr("asc-lex", "ana\nbruno\ncarlos", FONTE)[0])

    def test_E_linha_a_mais_refuta(self):
        self.assertFalse(self.rr("asc-lex", "ana\nbruno\ncarlos\ndiana\neva", FONTE)[0])

    def test_J_dedup_refuta_1_para_1(self):
        # fonte com duplicado; alvo deduplicado quebra o multiconjunto
        self.assertFalse(self.rr("asc-lex", "ana\nbruno", "bruno\nana\nbruno")[0])

    def test_I_whitespace_diferente_refuta(self):
        # "ana " (com espaço) não é a mesma linha que "ana"
        self.assertFalse(self.rr("asc-lex", "ana \nbruno", "bruno\nana")[0])

    def test_K_case_sensitive_documentado(self):
        # ordem por codepoint: maiúsculas (B=66) antes de minúsculas (a=97). A
        # ordem por codepoint é abençoada; a ordem "humana" case-insensitive
        # que dela difere é refutada (lado seguro: não prova o que não sabe).
        fonte = "Banana\napple"
        self.assertTrue(self.rr("asc-lex", "Banana\napple", fonte)[0])
        self.assertFalse(self.rr("asc-lex", "apple\nBanana", fonte)[0])

    def test_L_criterio_incompativel_com_claim(self):
        # num pedido, alvo ordenado LEXICALMENTE ("10" antes de "2"): refuta
        self.assertFalse(self.rr("asc-num", "10\n2\n30", "2\n10\n30")[0])

    # sem veredicto (indecidível), nunca FAILED nem COMPLETED
    def test_F_fonte_vazia_sem_veredicto(self):
        self.assertIsNone(self.rr("asc-lex", "", "")[0])

    def test_num_nao_numerico_sem_veredicto(self):
        self.assertIsNone(self.rr("asc-num", "ana\nbruno", "bruno\nana")[0])

    def test_modo_desconhecido_levanta(self):
        with self.assertRaises(ValueError):
            content_rule_result("sorted:asc-xyz", ORDENADO, "out.txt", FONTE)


class Ordenacao(_Base):
    """Caminho real do runtime, com o snapshot da fonte ancorado antes do 1.º
    passo. Confirma o veredicto E o estado de conclusão."""

    def sort(self, alvo_conteudo, pedido=None, alvo="nomes_ordenados.txt",
             ficheiros=None):
        pedido = pedido or ("Lê nomes.txt, ordena as linhas alfabeticamente e "
                            "grava o resultado em nomes_ordenados.txt.")
        return self.corre(pedido, [_escreve(alvo, alvo_conteudo)],
                          ficheiros if ficheiros is not None
                          else {"nomes.txt": FONTE.encode()})

    def _check(self, t, alvo="nomes_ordenados.txt", modo="asc-lex"):
        return [(c["check"], c["ok"]) for c in t.validation["checks"]
                if c["check"] == f"conteudo:{alvo}#sorted:{modo}"]

    def test_1_ordenado_completa(self):
        t = self.sort(ORDENADO)
        self.assertEqual(TaskState.COMPLETED, t.status, self.resumo(t))
        self.assertIn(("conteudo:nomes_ordenados.txt#sorted:asc-lex", True), self._check(t))

    def test_2_swap_nao_completa(self):
        t = self.sort("ana\ncarlos\nbruno\ndiana")
        self.assertNotEqual(TaskState.COMPLETED, t.status, self.resumo(t))
        self.assertIn(("conteudo:nomes_ordenados.txt#sorted:asc-lex", False), self._check(t))

    def test_3_linha_em_falta_nao_completa(self):
        t = self.sort("ana\nbruno\ncarlos")
        self.assertNotEqual(TaskState.COMPLETED, t.status, self.resumo(t))

    def test_4_alvo_ausente_nao_completa(self):
        t = self.corre("Lê nomes.txt, ordena as linhas alfabeticamente e "
                       "grava o resultado em nomes_ordenados.txt.",
                       [{"done": True, "result": "ordenado"}], {"nomes.txt": FONTE.encode()})
        self.assertNotEqual(TaskState.COMPLETED, t.status, self.resumo(t))

    def test_5_fonte_reescrita_pelo_agente_nao_prova(self):
        # a fonte é alterada para bater com o alvo: sem âncora independente
        t = self.corre("Lê nomes.txt, ordena as linhas alfabeticamente e "
                       "grava o resultado em nomes_ordenados.txt.",
                       [_escreve("nomes.txt", "ana\nbruno"),
                        _escreve("nomes_ordenados.txt", "ana\nbruno")],
                       {"nomes.txt": FONTE.encode()})
        self.assertNotEqual(TaskState.COMPLETED, t.status, self.resumo(t))
        self.assertIn("fonte alterada durante a task", " ".join(t.validation["limitations"]))

    def test_6_fonte_inexistente_nao_completa(self):
        t = self.corre("Lê nomes.txt, ordena as linhas alfabeticamente e "
                       "grava o resultado em nomes_ordenados.txt.",
                       [_escreve("nomes_ordenados.txt", ORDENADO)], {})
        self.assertNotEqual(TaskState.COMPLETED, t.status, self.resumo(t))

    def test_7_fonte_fora_do_workspace_fica_incomplete(self):
        t = self.corre("Ordena ../nomes.txt alfabeticamente em out.txt.",
                       [_escreve("out.txt", ORDENADO)])
        self.assertEqual(TaskState.INCOMPLETE, t.status, self.resumo(t))

    def test_8_fonte_vazia_nao_completa(self):
        # ordenação vácua: sem veredicto, o entregável derivado fica sem prova
        t = self.corre("Lê vazio.txt, ordena as linhas alfabeticamente e "
                       "grava o resultado em ordenado.txt.",
                       [_escreve("ordenado.txt", "")], {"vazio.txt": b""})
        self.assertNotEqual(TaskState.COMPLETED, t.status, self.resumo(t))

    def test_9_restricao_fica_incomplete_nao_failed(self):
        t = self.corre("Ordena nomes.txt alfabeticamente e sem duplicados em out.txt.",
                       [_escreve("out.txt", ORDENADO)], {"nomes.txt": FONTE.encode()})
        self.assertEqual(TaskState.INCOMPLETE, t.status, self.resumo(t))
        self.assertEqual([], content_obligations(
            "Ordena nomes.txt alfabeticamente e sem duplicados em out.txt."))

    def test_9b_restricao_noutra_frase_tambem_tira_a_regra(self):
        # auditoria pós-T4: a restrição só era procurada na frase da ordenação.
        # Ignorá-la dava COMPLETED com o check True; obedecer dava FAILED.
        base = ("Lê nomes.txt, ordena as linhas alfabeticamente e "
                "grava o resultado em nomes_ordenados.txt.")
        fonte = b"carlos\nana\nbruno\nana\n"
        for pedido in (base + " Remove as linhas repetidas.",
                       base + " Mantém só as 2 primeiras.",
                       base + "\nElimina os duplicados.",
                       base + " Não incluas a linha ana.",
                       base + " O resultado deve ficar por ordem decrescente.",
                       base + " Ordena numericamente.",
                       "Sem duplicados. " + base):
            with self.subTest(pedido=pedido):
                self.assertEqual([], content_obligations(pedido))
                ignorou = self.sort("ana\nana\nbruno\ncarlos", pedido,
                                    ficheiros={"nomes.txt": fonte})
                self.assertNotEqual(TaskState.COMPLETED, ignorou.status, self.resumo(ignorou))
                self.assertEqual([], self._check(ignorou))
                obedeceu = self.sort("ana\nbruno\ncarlos", pedido,
                                     ficheiros={"nomes.txt": fonte})
                self.assertNotEqual(TaskState.FAILED, obedeceu.status, self.resumo(obedeceu))

    def test_9c_outra_frase_sem_restricao_mantem_a_prova(self):
        pedido = ("Lê nomes.txt, ordena as linhas alfabeticamente e grava o resultado "
                  "em nomes_ordenados.txt. Usa a ordem alfabética do português.")
        self.assertEqual(["sorted:asc-lex"], [o["rule"] for o in content_obligations(pedido)])
        self.assertEqual(TaskState.COMPLETED, self.sort(ORDENADO, pedido).status)
        self.assertNotEqual(TaskState.COMPLETED,
                            self.sort("ana\ncarlos\nbruno\ndiana", pedido).status)

    def test_10_numerico_lexical_no_alvo_nao_completa(self):
        t = self.corre("Ordena valores.txt numericamente e grava em out.txt.",
                       [_escreve("out.txt", "10\n2\n30")],
                       {"valores.txt": b"2\n10\n30\n"})
        self.assertNotEqual(TaskState.COMPLETED, t.status, self.resumo(t))


class Sondas(unittest.TestCase):
    def test_sort_source_extrai_a_fonte(self):
        self.assertEqual("nomes.txt",
                         sort_source("ordenação asc-lex de nomes.txt em nomes_ordenados.txt"))
        self.assertEqual("", sort_source("qualquer outra coisa"))


if __name__ == "__main__":
    unittest.main()

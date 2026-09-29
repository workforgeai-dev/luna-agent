"""M36.2d — critério de sucesso em linguagem natural → prova determinística.

A ordenação (M36.2c) provava o CONTEÚDO (`sorted:<dir>-<kind>`), mas a folha do
planeador que AFIRMA a ordenação ("A lista de linhas está ordenada.") não tinha
step atribuível (transformação em memória) e ficava PENDING — B1 bloqueava a
conclusão mesmo com a obrigação declarada já VERIFIED (E2E e-file-transform).

Aqui, essa folha fecha quando — e SÓ quando — a propriedade que afirma é
IMPLICADA por uma obrigação de conteúdo declarada e verificada. Não é "foi
executada, logo confio" (proibido): é "o resultado está provado, logo a folha
está satisfeita". Ambiguidade, propriedade-extra, direcção/tipo em conflito,
ficheiro errado ou prova múltipla → None → a folha continua a bloquear.

O modelo nunca ganha autoridade: a obrigação candidata é a que o PEDIDO deriva
deterministicamente, e o critério em linguagem natural só pode ser satisfeito
por ela, nunca fabricá-la.
"""
import os
import unittest
from types import SimpleNamespace

os.environ.setdefault("AI_MEMORY", "0")
os.environ.setdefault("AI_DOCUMENTS", "0")
os.environ.setdefault("AI_RAG", "0")

from agent import executive as E                       # noqa: E402
from agent import hierarchy as H                        # noqa: E402
from agent import verification as V                     # noqa: E402


def _task(results, nodes=None):
    """Task mínima: só contexto de verificação (e opcionalmente hierarquia).

    `results`: lista de (criterio, status). `nodes`: lista de dicts de nó."""
    res = {V.criterion_key(c): {"criterion": c, "status": s, "evidence": [],
                                "plan_version": 1}
           for c, s in results}
    ctx = {"verification": {"results": res}}
    if nodes is not None:
        st = {"version": 1, "order": [n["node_id"] for n in nodes],
              "nodes": {n["node_id"]: n for n in nodes}, "unattributed": []}
        ctx["hierarchy"] = st
    return SimpleNamespace(id="t", context=ctx, validation=None)


def _no(node_id, tipo, status, sc, verified=False):
    return {"node_id": node_id, "type": tipo, "status": status, "verified": verified,
            "success_criteria": sc, "objective": "", "role": "", "parent": "",
            "depends_on": [], "reason": "", "evidence": [], "step_refs": None}


_PROVA_ASC_LEX = [("entregável nomes_ordenados.txt existe", "VERIFIED"),
                  ("conteúdo de nomes_ordenados.txt satisfaz [sorted:asc-lex]", "VERIFIED")]


class SortClaim(unittest.TestCase):
    """Normalização determinística de uma afirmação de ordenação. Sem LLM."""

    def test_afirmacao_sem_direccao_nem_tipo(self):
        self.assertEqual({"kind": None, "dir": None, "both": False, "extra": False},
                         E.sort_claim("A lista de linhas está ordenada."))

    def test_alfabetico_e_lex(self):
        self.assertEqual("lex", E.sort_claim("ordenada por ordem alfabética")["kind"])

    def test_numerico_e_num(self):
        self.assertEqual("num", E.sort_claim("ordena numericamente")["kind"])

    def test_crescente_e_decrescente(self):
        self.assertEqual("asc", E.sort_claim("ordena de forma crescente")["dir"])
        self.assertEqual("desc", E.sort_claim("ordena por ordem decrescente")["dir"])

    def test_alfabetico_crescente_fixa_os_dois(self):
        c = E.sort_claim("ordenada por ordem alfabética crescente")
        self.assertEqual(("lex", "asc", False, False),
                         (c["kind"], c["dir"], c["both"], c["extra"]))

    def test_dois_tipos_e_contradicao(self):
        self.assertTrue(E.sort_claim("ordena alfabética e numericamente")["both"])

    def test_duas_direccoes_e_contradicao(self):
        self.assertTrue(E.sort_claim("ordena crescente e decrescente")["both"])

    def test_restricao_e_extra(self):
        self.assertTrue(E.sort_claim("ordena e remove duplicados")["extra"])
        self.assertTrue(E.sort_claim("ordena e fica só com os primeiros")["extra"])

    def test_negacao_e_extra(self):
        self.assertTrue(E.sort_claim("ordena sem repetir linhas")["extra"])

    def test_texto_sem_ordenacao_e_none(self):
        self.assertIsNone(E.sort_claim("o ficheiro foi lido com sucesso"))
        self.assertIsNone(E.sort_claim(""))


class NamedFiles(unittest.TestCase):
    """Proveniência: ficheiros nomeados no critério."""

    def test_nome_com_extensao(self):
        self.assertEqual(["nomes_ordenados.txt"],
                         E.named_files("o ficheiro nomes_ordenados.txt está ordenado"))

    def test_sem_ficheiro(self):
        self.assertEqual([], E.named_files("a lista de linhas está ordenada"))


class Entailment(unittest.TestCase):
    """`reasoning_sort_proof`: liga só quando a prova IMPLICA a afirmação."""

    def test_positivo_afirmacao_generica(self):
        t = _task(_PROVA_ASC_LEX)
        r = V.reasoning_sort_proof(t, "A lista de linhas está ordenada.")
        self.assertEqual("check:conteudo:nomes_ordenados.txt#sorted:asc-lex", r["origin"])

    def test_positivo_lex_explicito(self):
        t = _task(_PROVA_ASC_LEX)
        self.assertIsNotNone(V.reasoning_sort_proof(t, "ordenada por ordem alfabética"))

    def test_positivo_asc_lex_explicito(self):
        t = _task(_PROVA_ASC_LEX)
        self.assertIsNotNone(
            V.reasoning_sort_proof(t, "está ordenada por ordem alfabética crescente"))

    def test_positivo_ficheiro_certo_nomeado(self):
        t = _task(_PROVA_ASC_LEX)
        self.assertIsNotNone(
            V.reasoning_sort_proof(t, "o ficheiro nomes_ordenados.txt está ordenado"))

    def test_negativo_tipo_em_conflito(self):
        t = _task(_PROVA_ASC_LEX)
        self.assertIsNone(V.reasoning_sort_proof(t, "a lista está ordenada numericamente"))

    def test_negativo_direccao_em_conflito(self):
        t = _task(_PROVA_ASC_LEX)
        self.assertIsNone(
            V.reasoning_sort_proof(t, "a lista está ordenada por ordem decrescente"))

    def test_negativo_propriedade_extra(self):
        t = _task(_PROVA_ASC_LEX)
        self.assertIsNone(V.reasoning_sort_proof(t, "a lista está ordenada e sem duplicados"))

    def test_negativo_contradicao(self):
        t = _task(_PROVA_ASC_LEX)
        self.assertIsNone(V.reasoning_sort_proof(t, "ordenada alfabética e numericamente"))

    def test_negativo_ficheiro_errado(self):
        t = _task(_PROVA_ASC_LEX)
        self.assertIsNone(V.reasoning_sort_proof(t, "o ficheiro outro.txt está ordenado"))

    def test_negativo_criterio_nao_e_ordenacao(self):
        t = _task(_PROVA_ASC_LEX)
        self.assertIsNone(V.reasoning_sort_proof(t, "o ficheiro foi lido com sucesso"))

    def test_negativo_sem_prova_nenhuma(self):
        t = _task([("entregável x.txt existe", "VERIFIED")])
        self.assertIsNone(V.reasoning_sort_proof(t, "a lista está ordenada"))

    def test_negativo_obrigacao_nao_verificada(self):
        t = _task([("conteúdo de nomes_ordenados.txt satisfaz [sorted:asc-lex]", "INSUFFICIENT")])
        self.assertIsNone(V.reasoning_sort_proof(t, "a lista está ordenada"))

    def test_negativo_prova_falhada_nunca_implica(self):
        t = _task([("conteúdo de nomes_ordenados.txt satisfaz [sorted:asc-lex]", "FAILED")])
        self.assertIsNone(V.reasoning_sort_proof(t, "a lista está ordenada"))

    def test_negativo_duas_provas_e_ambiguo(self):
        t = _task([("conteúdo de a.txt satisfaz [sorted:asc-lex]", "VERIFIED"),
                   ("conteúdo de b.txt satisfaz [sorted:asc-lex]", "VERIFIED")])
        # afirmação genérica sem nomear ficheiro: proveniência ambígua
        self.assertIsNone(V.reasoning_sort_proof(t, "a lista está ordenada"))
        # nomear o alvo desfaz a ambiguidade
        self.assertIsNotNone(V.reasoning_sort_proof(t, "o ficheiro a.txt está ordenado"))

    def test_negativo_path_traversal_no_criterio(self):
        # nome com caminho de fuga não casa nenhum alvo de obrigação (que é
        # sempre relativo ao workspace): filtra tudo, devolve None. Nunca forja.
        t = _task(_PROVA_ASC_LEX)
        self.assertIsNone(
            V.reasoning_sort_proof(t, "ordena ../../segredos/x.txt alfabeticamente"))

    def test_afirmacao_generica_implicada_por_desc_num(self):
        # sem direcção/tipo fixos, uma prova desc-num também implica "ordenada"
        t = _task([("conteúdo de v.txt satisfaz [sorted:desc-num]", "VERIFIED")])
        r = V.reasoning_sort_proof(t, "os valores ficam ordenados")
        self.assertEqual("desc-num", r["mode"])


class FolhaSubsumida(unittest.TestCase):
    """Integração: a folha de raciocínio fecha o gate só com prova que a implica."""

    def _hier(self, sc):
        return [_no("sg", "SUBGOAL", "PENDING", ["Existe lista ordenada."]),
                _no("t2", "TASK", "PENDING", sc)]

    def test_folha_ordenacao_com_prova_nao_bloqueia(self):
        t = _task(_PROVA_ASC_LEX, self._hier(["A lista de linhas está ordenada."]))
        self.assertEqual([], H.goal_progress(t)["open_leaves"])

    def test_folha_ordenacao_sem_prova_bloqueia(self):
        t = _task([("entregável x.txt existe", "VERIFIED")],
                  self._hier(["A lista de linhas está ordenada."]))
        self.assertEqual([{"node_id": "t2", "status": "PENDING"}],
                         H.goal_progress(t)["open_leaves"])

    def test_folha_com_propriedade_extra_bloqueia(self):
        t = _task(_PROVA_ASC_LEX, self._hier(["A lista está ordenada e sem duplicados."]))
        self.assertEqual([{"node_id": "t2", "status": "PENDING"}],
                         H.goal_progress(t)["open_leaves"])

    def test_folha_nao_ordenacao_bloqueia_como_antes(self):
        t = _task(_PROVA_ASC_LEX, self._hier(["O cálculo foi feito."]))
        self.assertEqual([{"node_id": "t2", "status": "PENDING"}],
                         H.goal_progress(t)["open_leaves"])

    def test_folha_multicriterio_com_prova_parcial_bloqueia(self):
        # sec-review M36.2d: uma folha com ordenação PROVADA co-localizada com
        # outra propriedade não-provável não pode fechar por prova parcial.
        t = _task(_PROVA_ASC_LEX,
                  self._hier(["A lista de linhas está ordenada.",
                              "O relatório foi enviado por email."]))
        self.assertEqual([{"node_id": "t2", "status": "PENDING"}],
                         H.goal_progress(t)["open_leaves"])

    def test_folha_multicriterio_toda_ordenacao_nao_bloqueia(self):
        t = _task(_PROVA_ASC_LEX,
                  self._hier(["A lista de linhas está ordenada.",
                              "o ficheiro nomes_ordenados.txt está ordenado"]))
        self.assertEqual([], H.goal_progress(t)["open_leaves"])


if __name__ == "__main__":
    unittest.main()

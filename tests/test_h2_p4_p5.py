"""H2 — cobertura semântica da hierarquia (P4 + P5).

P4: uma acção declara `"step": [4,5,6]` e cobre as três folhas (um `wc -m` dos
três ficheiros). Tudo ou nada: um item que não resolve pelo mapa estrutural do
plano não atribui nenhum. O mesmo `step.n` entra uma vez em cada folha coberta
(`st["step_cover"]`), idempotente como `attribute_step` sempre foi.

P5: `done: [7]` declara uma folha de SÍNTESE. Fica satisfeita sem passo próprio
só com dependências de conclusão todas READY (DONE e verificadas), sem passos
seus e sem papel de verificação; é reavaliada no gate, nunca fixada na
declaração. Antes: H2b ficava com t5/t6/t7 PENDING apesar do trabalho feito.

Runtime real (`AgentRuntime.run`), LLM scriptado, sem RAG/memória/rede.
"""
import os
import unittest

os.environ.setdefault("AI_MEMORY", "0")
os.environ.setdefault("AI_DOCUMENTS", "0")
os.environ.setdefault("AI_RAG", "0")

import agent.runtime as rt_mod                                   # noqa: E402
from agent import hierarchy as hier                              # noqa: E402
from agent.contracts import Step, StepStatus, Task, TaskState    # noqa: E402
from agent.executive import plan_progress                        # noqa: E402
from test_closeout_b1 import _razao                              # noqa: E402
from test_closeout_b2 import (_B2, _ORIG, _corre_cmd, _folhas,   # noqa: E402,F401
                              _item, _ler, _no, tearDownModule)
from test_m362_completion import _escreve                        # noqa: E402

FOLHAS = "folhas da hierarquia por concluir"
H2B = ("Lê os ficheiros um.txt, dois.txt e tres.txt do diretório. Conta quantos caracteres "
       "tem cada um. Compara e diz qual tem o maior número de caracteres.")
FICHEIROS = {"um.txt": b"alfa\n", "dois.txt": b"beta-beta-beta\n", "tres.txt": b"gama-gama\n"}
ARVORE_H2B = [_no("t1", "Ler um.txt"), _no("t2", "Ler dois.txt"), _no("t3", "Ler tres.txt"),
              _no("t4", "Contar os caracteres de um.txt", ["t1"]),
              _no("t5", "Contar os caracteres de dois.txt", ["t2"]),
              _no("t6", "Contar os caracteres de tres.txt", ["t3"]),
              _no("t7", "Comparar as contagens e dizer qual é o maior", ["t4", "t5", "t6"])]
WC = _corre_cmd("wc -m um.txt dois.txt tres.txt")
LEITURAS = [_item(_ler("um.txt"), 1), _item(_ler("dois.txt"), 2), _item(_ler("tres.txt"), 3)]
# pedido com entregável: o gate decide só pelo ficheiro e pelas folhas
SAUDACAO = "Cria saudacao.txt com o texto ola mundo."
ESCREVE = _escreve("saudacao.txt", "ola mundo\n")
H2 = ("Cria ficheiros um.txt, dois.txt, tres.txt com «alfa», «beta-beta-beta», «gama-gama»; "
      "depois soma o nº de caracteres de cada um e escreve o resultado em soma.txt.")
ARVORE_H2 = [_no("t1", "Escrever alfa em um.txt"), _no("t2", "Escrever beta-beta-beta em dois.txt"),
             _no("t3", "Escrever gama-gama em tres.txt"),
             _no("t4", "Somar os caracteres e escrever soma.txt", ["t1", "t2", "t3"])]


def _fim(itens=True, r="dois.txt tem o maior número de caracteres (15)"):
    return {"done": itens, "result": r}


def _abertas(t):
    return {a["node_id"] for a in hier.goal_progress(t)["open_leaves"]}


class _Unidade(unittest.TestCase):
    def setUp(self):
        self.t = Task(request="x", working_directory=".")
        self.t.context = {}
        hier.build(self.t, ARVORE_H2B)
        self.plano = hier.plan_lines(self.t)

    def passo(self, n, item, ok=True):
        s = Step(n=n, description="", tool="run", status=StepStatus.DONE, ok=ok)
        ids = hier.resolve_plan_items(self.t, self.plano, item)
        s.node_id = ids[0] if ids else ""
        hier.declare_cover(self.t, n, ids)
        return s

    def fecha(self, *nids, verificado=True):
        for nid in nids:
            hier.verify_node(self.t, nid, evidence=["c"] if verificado else [],
                             verifier="validation")
            hier.get(self.t, nid)["verified"] = verificado


# ---------------------------------------------------------------------------
# P4
# ---------------------------------------------------------------------------
class P4Atribuicao(_B2):

    def test_1_step_inteiro_continua_igual(self):
        t = self.corre_com(ARVORE_H2B, H2B, LEITURAS + [_item(WC, 4), _fim()], FICHEIROS)
        f = _folhas(t)
        self.assertEqual(("DONE", 1, [4]), f["t4"])
        self.assertEqual(("PENDING", 0, []), f["t5"])
        self.assertNotIn("step_cover", hier.state_if_any(t))
        self.assertEqual({"t5", "t6", "t7"}, _abertas(t))
        self.assertIn(FOLHAS, _razao(t))

    def test_2_lista_fecha_as_tres_folhas(self):
        t = self.corre_com(ARVORE_H2B, H2B, LEITURAS + [_item(WC, [4, 5, 6]), _fim()], FICHEIROS)
        f = _folhas(t)
        for nid in ("t4", "t5", "t6"):
            self.assertEqual(("DONE", 1, [4]), f[nid])
            self.assertTrue(hier.get(t, nid)["verified"])
        self.assertEqual({"4": ["t4", "t5", "t6"]}, hier.state_if_any(t)["step_cover"])
        self.assertEqual("t4", t.steps[3].node_id)
        self.assertEqual({"t7"}, _abertas(t))      # sem `done: [7]` a síntese fica aberta

    def test_3_lista_com_item_invalido_nao_atribui_nada(self):
        for item in ([4, 99], [4, "5"], [4, True], [4, None], [], [4, 4], [[4]]):
            with self.subTest(item=item):
                t = self.corre_com(ARVORE_H2B, H2B, LEITURAS + [_item(WC, item), _fim()],
                                   FICHEIROS)
                f = _folhas(t)
                for nid in ("t4", "t5", "t6"):
                    self.assertEqual(("PENDING", 0, []), f[nid])
                self.assertEqual([4], hier.state_if_any(t)["unattributed"])
                self.assertNotIn("step_cover", hier.state_if_any(t))
                self.assertEqual(TaskState.INCOMPLETE, t.status, self.resumo(t))


class P4Contagem(_Unidade):

    def test_4_idempotente(self):
        s = self.passo(4, [4, 5, 6])
        self.assertEqual({"node_id": "t4", "started": True,
                          "started_nodes": ["t4", "t5", "t6"]}, hier.attribute_step(self.t, s))
        for _ in range(3):
            self.assertIsNone(hier.attribute_step(self.t, s))
        for nid in ("t4", "t5", "t6"):
            no = hier.get(self.t, nid)
            self.assertEqual((1, [4], "RUNNING"), (no["steps_done"], no["step_refs"], no["status"]))
        self.assertEqual("t4", hier.state_if_any(self.t)["active"])

    def test_5_mesma_accao_em_folhas_diferentes_sem_duplicar(self):
        hier.attribute_step(self.t, self.passo(4, [4, 5, 6]))
        hier.attribute_step(self.t, self.passo(5, 5))
        refs = {nid: hier.get(self.t, nid)["step_refs"] for nid in ("t4", "t5", "t6")}
        self.assertEqual({"t4": [4], "t5": [4, 5], "t6": [4]}, refs)
        self.assertEqual(2, hier.get(self.t, "t5")["steps_done"])
        self.assertEqual([], hier.state_if_any(self.t)["unattributed"])
        # `step_cover` só guarda passos com mais de uma folha
        self.assertEqual({"4": ["t4", "t5", "t6"]}, hier.state_if_any(self.t)["step_cover"])

    def test_activa_e_a_primeira_folha_coberta_em_curso(self):
        hier.attribute_step(self.t, self.passo(3, 4))
        self.fecha("t1", "t2", "t3", "t4")
        r = hier.attribute_step(self.t, self.passo(4, [4, 5]))
        self.assertEqual(("t4", False, ["t5"]), (r["node_id"], r["started"], r["started_nodes"]))
        self.assertEqual("DONE", hier.get(self.t, "t4")["status"])
        self.assertEqual("t5", hier.state_if_any(self.t)["active"])

    def test_cobertura_com_folha_desaparecida_nao_atribui(self):
        s = self.passo(4, [4, 5, 6])
        del hier.state(self.t)["nodes"]["t6"]
        self.assertIsNone(hier.attribute_step(self.t, s))
        self.assertEqual([], hier.get(self.t, "t4").get("step_refs") or [])
        self.assertEqual([4], hier.state_if_any(self.t)["unattributed"])

    def test_plano_diferente_do_mapa_nao_resolve_lista(self):
        self.assertEqual([], hier.resolve_plan_items(self.t, ["outro"] * 7, [4, 5, 6]))
        self.assertEqual(["t4", "t5", "t6"], hier.resolve_plan_items(self.t, self.plano, [4, 5, 6]))
        self.assertEqual(["t4"], hier.resolve_plan_items(self.t, self.plano, 4))


class P4SemHierarquia(_B2):

    def test_6_sem_hierarquia_mantem_a_semantica_antiga(self):
        estados = []
        for passo, fim in ((1, True), ([1, 2, 3], [7])):
            with self.subTest(step=passo):
                t = self.corre(SAUDACAO, [_item(ESCREVE, passo), _fim(fim, "feito")])
                self.assertNotIn("hierarchy", t.context)
                estados.append((t.status, plan_progress(t)))
        self.assertEqual(estados[0], estados[1])
        self.assertEqual(TaskState.COMPLETED, estados[0][0])
        self.assertEqual(1, estados[0][1]["plan_items"])
        self.assertEqual(1, estados[0][1]["steps_done"])


# ---------------------------------------------------------------------------
# P5
# ---------------------------------------------------------------------------
class P5Sintese(_B2):

    def test_7_dependencias_done_fecham_por_done(self):
        t = self.corre_com(ARVORE_H2B, H2B, LEITURAS + [_item(WC, [4, 5, 6]), _fim([7])],
                           FICHEIROS)
        self.assertEqual(set(), _abertas(t))
        self.assertNotIn(FOLHAS, _razao(t))
        no = hier.get(t, "t7")
        # satisfeita, não DONE: `done` não passa a ser uma prova do nó
        self.assertEqual(("PENDING", False, []), (no["status"], no["verified"],
                                                  no.get("step_refs") or []))
        self.assertEqual("done", no["synthesis"]["declared_by"])
        self.assertTrue(no["synthesis"]["satisfied"])
        self.assertEqual({"t4": "DONE", "t5": "DONE", "t6": "DONE"}, no["synthesis"]["deps"])

    def test_8_dependencia_pending_mantem_aberta(self):
        t = self.corre_com(ARVORE_H2B, H2B, LEITURAS + [_item(WC, [4, 5]), _fim([7])], FICHEIROS)
        self.assertEqual({"t6", "t7"}, _abertas(t))
        self.assertFalse(hier.get(t, "t7")["synthesis"]["satisfied"])
        self.assertIn("t6", hier.get(t, "t7")["synthesis"]["reason"])
        self.assertEqual(TaskState.INCOMPLETE, t.status, self.resumo(t))
        self.assertIn(FOLHAS, _razao(t))

    def test_10_done_sem_declaracao_nao_fecha_folha(self):
        for fim in (True, [7, 99], [3], ["7"]):
            with self.subTest(done=fim):
                t = self.corre_com(ARVORE_H2B, H2B,
                                   LEITURAS[:2] + [_item(WC, [4, 5, 6]), _fim(fim)], FICHEIROS)
                self.assertIn("t7", _abertas(t))
                self.assertIn("t3", _abertas(t))
                self.assertIn(FOLHAS, _razao(t))
                self.assertEqual(TaskState.INCOMPLETE, t.status, self.resumo(t))


class P5Unidade(_Unidade):

    def declara(self, *itens):
        hier.declare_synthesis(self.t, hier.resolve_plan_items(self.t, self.plano, list(itens)),
                               after_step=9)

    def test_9_dependencia_blocked_ou_falhada_mantem_aberta(self):
        self.fecha("t1", "t2", "t3", "t4", "t5")
        self.fecha("t6", verificado=False)        # DONE sem verificação -> BLOCKED
        self.declara(7)
        self.assertIn("t7", _abertas(self.t))
        self.assertIn("não verificado", hier.synthesis_ready(self.t, hier.get(self.t, "t7"))[1])
        hier.mark_failed(self.t, "t6", reason="x")
        self.assertIn("t7", _abertas(self.t))
        self.fecha("t6")
        self.assertNotIn("t7", _abertas(self.t))

    def test_11_evidencia_global_sem_dependencias_nao_fecha(self):
        self.t.artifact_ids = ["a1"]
        self.declara(1)
        self.assertEqual((False, "sem dependências de conclusão"),
                         hier.synthesis_ready(self.t, hier.get(self.t, "t1")))
        self.assertIn("t1", _abertas(self.t))

    def test_folha_com_passo_proprio_ou_papel_nao_e_sintese(self):
        self.fecha("t1", "t2", "t3", "t4", "t5", "t6")
        self.declara(7)
        self.assertNotIn("t7", _abertas(self.t))
        hier.get(self.t, "t7")["role"] = "verification"
        self.assertIn("t7", _abertas(self.t))
        hier.get(self.t, "t7")["role"] = ""
        hier.attribute_step(self.t, self.passo(8, 7, ok=False))   # tentou e falhou
        self.assertIn("t7", _abertas(self.t))

    def test_redeclarar_nao_apaga_o_registo(self):
        # o `done` da revisão volta a declarar depois do fecho já registado
        self.fecha("t1", "t2", "t3", "t4", "t5", "t6")
        self.declara(7)
        hier.record_synthesis(self.t)
        hier.declare_synthesis(self.t, ["t7"], after_step=12)
        reg = hier.get(self.t, "t7")["synthesis"]
        self.assertEqual((True, 9), (reg["satisfied"], reg["after_step"]))
        self.assertNotIn("t7", _abertas(self.t))

    def test_12_replan_e_obsolete_continuam(self):
        self.fecha("t1", "t2", "t3", "t4", "t5", "t6")
        self.declara(7)
        self.assertNotIn("t7", _abertas(self.t))
        # dependência invalidada: a síntese reabre (STALE), não fica fixada
        hier.invalidate(self.t, "t6", reason="tres.txt mudou")
        self.assertEqual("STALE", hier.get(self.t, "t7")["status"])
        self.assertIn("t7", _abertas(self.t))
        # replan do nó: OBSOLETE sai das abertas como sempre, a nova folha entra
        # (a proposta só pode depender de nós dela própria: validate_proposal)
        r = hier.replan_subtree(self.t, "t7", level="NODE", trigger="t", reason="r",
                                proposal=[_no("t8", "Comparar de novo")])
        self.assertEqual("OBSOLETE", hier.get(self.t, "t7")["status"])
        self.assertTrue(r["replanned"])
        self.assertNotIn("t7", _abertas(self.t))
        self.assertIn("t8", _abertas(self.t))


# ---------------------------------------------------------------------------
# Integração
# ---------------------------------------------------------------------------
class Integracao(_B2):

    def test_13_h2_execucao_agregada(self):
        cria = _corre_cmd("printf alfa > um.txt; printf beta-beta-beta > dois.txt; "
                          "printf gama-gama > tres.txt")
        soma = _corre_cmd("cat um.txt dois.txt tres.txt | wc -m > soma.txt")
        antes = self.corre_com(ARVORE_H2, H2, [_item(cria, 1), _item(soma, 4), _fim(True, "27")])
        self.assertEqual({"t2", "t3"}, _abertas(antes))
        self.assertIn(FOLHAS, _razao(antes))
        self.assertNotEqual(TaskState.COMPLETED, antes.status)
        depois = self.corre_com(ARVORE_H2, H2, [_item(cria, [1, 2, 3]), _item(soma, 4),
                                                _fim(True, "27")])
        self.assertEqual(set(), _abertas(depois))
        self.assertNotIn(FOLHAS, _razao(depois))
        self.assertEqual("27", (self.wd / "soma.txt").read_text().strip())

    def test_14_h2b_antes_e_depois(self):
        antes = self.corre_com(ARVORE_H2B, H2B, LEITURAS + [_item(WC, 4), _fim(True)], FICHEIROS)
        self.assertEqual({"t5", "t6", "t7"}, _abertas(antes))
        depois = self.corre_com(ARVORE_H2B, H2B, LEITURAS + [_item(WC, [4, 5, 6]), _fim([7])],
                                FICHEIROS)
        self.assertEqual(set(), _abertas(depois))
        self.assertNotIn(FOLHAS, _razao(depois))

    def test_15_execucao_agregada_equivalente_completa(self):
        # um só comando faz o trabalho das seis folhas e escreve o entregável
        cmd = _corre_cmd("wc -m um.txt dois.txt tres.txt; printf 'ola mundo\\n' > saudacao.txt")
        t = self.corre_com(ARVORE_H2B, SAUDACAO, [_item(cmd, [1, 2, 3, 4, 5, 6]), _fim([7])],
                           FICHEIROS)
        self.assertEqual(set(), _abertas(t))
        self.assertEqual(TaskState.COMPLETED, t.status, self.resumo(t))
        # a mesma execução sem as declarações continua bloqueada pelas folhas
        t = self.corre_com(ARVORE_H2B, SAUDACAO, [_item(cmd, 1), _fim(True)], FICHEIROS)
        self.assertEqual({"t2", "t3", "t4", "t5", "t6", "t7"}, _abertas(t))
        self.assertEqual(TaskState.INCOMPLETE, t.status, self.resumo(t))

    def test_16_execucao_granular(self):
        conta = [_item(_corre_cmd(f"wc -m {f}"), i)
                 for i, f in ((4, "um.txt"), (5, "dois.txt"), (6, "tres.txt"))]
        t = self.corre_com(ARVORE_H2B, SAUDACAO, LEITURAS + conta + [_item(ESCREVE, 7),
                                                                    _fim(True)], FICHEIROS)
        self.assertEqual(set(), _abertas(t))
        self.assertNotIn("step_cover", hier.state_if_any(t))
        self.assertEqual("DONE", hier.get(t, "t7")["status"])
        self.assertNotIn("synthesis", hier.get(t, "t7"))
        self.assertEqual(TaskState.COMPLETED, t.status, self.resumo(t))

    def test_omissao_real_continua_incomplete(self):
        # tres.txt nunca é lido nem contado; `done: [7]` não o tapa
        t = self.corre_com(ARVORE_H2B, SAUDACAO,
                           LEITURAS[:2] + [_item(_corre_cmd("wc -m um.txt dois.txt"), [4, 5]),
                                           _item(ESCREVE, None), _fim([7])], FICHEIROS)
        self.assertIn("t3", _abertas(t))
        self.assertIn("t7", _abertas(t))
        self.assertEqual(TaskState.INCOMPLETE, t.status, self.resumo(t))


class IntegracaoReplan(_Unidade):

    def test_17_replan_renumera_e_a_lista_segue_o_mapa_novo(self):
        hier.attribute_step(self.t, self.passo(1, [1, 2, 3]))
        self.fecha("t1", "t2", "t3")
        hier.replan_subtree(self.t, "t4", level="NODE", trigger="t", reason="r",
                            proposal=[_no("t4b", "Contar um.txt de outra forma")])
        plano_velho, self.plano = self.plano, hier.plan_lines(self.t)
        self.assertNotIn("Contar os caracteres de um.txt", " ".join(self.plano))
        # o plano velho deixou de corresponder ao mapa: nada resolve
        self.assertEqual([], hier.resolve_plan_items(self.t, plano_velho, [4, 5, 6]))
        mapa = hier.state(self.t)["plan_map"]["nodes"]
        itens = [mapa.index(nid) + 1 for nid in ("t5", "t6", "t4b")]
        hier.attribute_step(self.t, self.passo(2, itens))
        self.assertEqual({"t5": [2], "t6": [2], "t4b": [2]},
                         {nid: hier.get(self.t, nid)["step_refs"] for nid in ("t5", "t6", "t4b")})
        self.assertEqual("OBSOLETE", hier.get(self.t, "t4")["status"])
        self.assertNotIn("t4", _abertas(self.t))


if __name__ == "__main__":
    unittest.main()

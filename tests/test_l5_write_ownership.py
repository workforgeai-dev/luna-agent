"""Regressão da run live-1 (2026-11-15): a folha agregadora (`sub-t4`, summary.md)
recebeu as frases "Cria report_X.md" dos irmãos e reescreveu os três relatórios
(8 acções, oráculo: 2 escritas por relatório).

Dois níveis: (1) o contexto da folha não pode conter instruções dos irmãos;
(2) mesmo que o worker tente, a propriedade de escrita é imposta pelo
coordenador, não pelo prompt. Verifica efeitos reais (steps e ficheiros)."""
import sys
import unittest
from unittest import mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from test_l5_delegation import (_L5, _Sub, _no, W, DONE, dlg)   # noqa: E402

from agent.contracts import StepStatus, TaskState              # noqa: E402
from agent.team import TeamCoordinator                         # noqa: E402

NONCE = "b4844a3c"
PEDIDO_LIVE = (
    f'Cria report_a.md com o texto "alpha=11 nonce={NONCE}". '
    f'Cria report_b.md com o texto "beta=22 nonce={NONCE}". '
    f'Cria report_c.md com o texto "gamma=33 nonce={NONCE}". '
    "As três análises são independentes. Depois de os três relatórios existirem, "
    f'cria summary.md com o texto "total=66 proof=independent nonce={NONCE}". '
    "O summary.md deve conter literalmente os nomes report_a.md, report_b.md e "
    "report_c.md; não uses nomes alternativos. Não executes shell nem Python. "
    "Cada subtarefa deve terminar imediatamente após escrever o seu ficheiro.")
OBJ_SUMMARY = (f'Escrever o ficheiro summary.md com o texto "total=66 proof=independent '
               f'nonce={NONCE}" incluindo os nomes literais report_a.md, report_b.md e report_c.md.')

ARVORE = [
    _no("g1", "Criar os três relatórios independentes", tipo="SUBGOAL"),
    _no("t1", f'Escrever o ficheiro report_a.md com o texto "alpha=11 nonce={NONCE}".', parent="g1"),
    _no("t2", f'Escrever o ficheiro report_b.md com o texto "beta=22 nonce={NONCE}".', parent="g1"),
    _no("t3", f'Escrever o ficheiro report_c.md com o texto "gamma=33 nonce={NONCE}".', parent="g1"),
    _no("g2", "Criar summary.md", tipo="SUBGOAL", deps=("g1",)),
    _no("t4", OBJ_SUMMARY, parent="g2", deps=("g1",)),
]
A, B, C = (f"alpha=11 nonce={NONCE}", f"beta=22 nonce={NONCE}", f"gamma=33 nonce={NONCE}")
SUM = f"total=66 proof=independent nonce={NONCE} report_a.md report_b.md report_c.md"
SIBLING = ("report_a.md", "report_b.md", "report_c.md")


class Contexto(unittest.TestCase):
    hint = staticmethod(TeamCoordinator._subtask_scope_hint)

    def test_agregadora_nao_recebe_instrucoes_de_criar_irmaos(self):
        h = self.hint(PEDIDO_LIVE, OBJ_SUMMARY)
        self.assertIn("summary.md", h)
        for nome in SIBLING:                       # nomes literais podem aparecer...
            self.assertNotIn(f"Cria {nome}", h)    # ...mas não a ordem de os criar
        self.assertNotIn("alpha=11", h)
        self.assertNotIn("beta=22", h)
        self.assertNotIn("gamma=33", h)

    def test_agregadora_mantem_o_necessario(self):
        h = self.hint(PEDIDO_LIVE, OBJ_SUMMARY)
        self.assertIn("total=66", h)
        for nome in SIBLING:
            self.assertIn(nome, h)                 # "deve conter literalmente os nomes"

    def test_folha_normal_inalterada(self):
        h = self.hint(PEDIDO_LIVE, ARVORE[1]["objective"])
        self.assertEqual(h, f'Cria report_a.md com o texto "alpha=11 nonce={NONCE}".')

    def test_agregadora_com_ficheiros_dos_irmaos_primeiro_no_objetivo(self):
        """names[0] não é o artefacto próprio: o alvo é 'summary.md' (após 'em')."""
        obj = "Agregar report_a.md, report_b.md e report_c.md em summary.md."
        h = self.hint(PEDIDO_LIVE, obj)
        for nome in SIBLING:
            self.assertNotIn(f"Cria {nome}", h)
        self.assertNotIn("alpha=11", h)
        self.assertIn("total=66", h)

    def test_agregadora_sem_palavra_chave_nao_recebe_ordens_dos_irmaos(self):
        pedido = (f'Cria report_a.md com o texto "{A}". Cria report_b.md com o texto "{B}". '
                  f'Depois cria final.md com o texto "ok", contendo report_a.md e report_b.md.')
        h = self.hint(pedido, "Juntar report_a.md e report_b.md em final.md.")
        self.assertNotIn("Cria report_a.md", h)
        self.assertNotIn("Cria report_b.md", h)
        self.assertIn("final.md", h)

    def test_artefacto_proprio_depois_de_em(self):
        self.assertEqual(TeamCoordinator._own_artifact(
            "Juntar a.md e b.md em final.md.", ["a.md", "b.md", "final.md"]), "final.md")
        self.assertEqual(TeamCoordinator._own_artifact(
            "Escrever summary.md incluindo report_a.md", ["summary.md", "report_a.md"]), "summary.md")
        self.assertEqual(TeamCoordinator._own_artifact(
            "Escrever report_a.md", ["report_a.md"]), "report_a.md")

    def test_hint_nao_confunde_nomes_por_substring(self):
        """'a.md' não pode apanhar a frase de 'data.md' (match por nome inteiro)."""
        pedido = 'Cria data.md com o texto "x". Cria a.md com o texto "y".'
        h = self.hint(pedido, "Escrever o ficheiro a.md.")
        self.assertIn("Cria a.md", h)
        self.assertNotIn("data.md", h)

    def test_sem_ficheiro_no_objetivo_sem_hint(self):
        self.assertEqual(self.hint(PEDIDO_LIVE, "Fazer algo"), "")


class Propriedade(_L5):
    def setUp(self):
        super().setUp()
        self.arvore = ARVORE

    def _escritas(self, out, nome):
        return [(s.node_id, s.status) for s in out.steps
                if s.tool == "write_file" and str(s.args.get("path", "")).endswith(nome)]

    def test_caminho_feliz_uma_escrita_por_ficheiro(self):
        script = _Sub({"sub-t1": [W("report_a.md", A)], "sub-t2": [W("report_b.md", B)],
                       "sub-t3": [W("report_c.md", C)],
                       "sub-t4": [W("summary.md", SUM)]})
        out = self._run(self._task(PEDIDO_LIVE), script)
        self.assertEqual(self.st(out), {f"sub-t{i}": "COMPLETED" for i in (1, 2, 3, 4)})
        for n, dono in (("report_a.md", "t1"), ("report_b.md", "t2"), ("report_c.md", "t3"),
                        ("summary.md", "t4")):
            self.assertEqual([x[0] for x in self._escritas(out, n)], [dono])
        self.assertEqual(len(out.steps), 4)

    def test_agregadora_nao_reescreve_ficheiros_dos_irmaos(self):
        """Padrão da live-1: sub-t4 tenta reescrever os 3 relatórios + summary."""
        script = _Sub({"sub-t1": [W("report_a.md", A)], "sub-t2": [W("report_b.md", B)],
                       "sub-t3": [W("report_c.md", C)],
                       "sub-t4": [W("report_a.md", "REESCRITO"), W("report_b.md", "REESCRITO"),
                                  W("report_c.md", "REESCRITO"),
                                  W("summary.md", SUM)]})
        out = self._run(self._task(PEDIDO_LIVE), script)
        for n, dono in (("report_a.md", "t1"), ("report_b.md", "t2"), ("report_c.md", "t3")):
            efetivas = [x for x in self._escritas(out, n) if x[1] == StepStatus.DONE]
            self.assertEqual([x[0] for x in efetivas], [dono], n)
            self.assertNotIn("REESCRITO", (self.ws / n).read_text())
        self.assertTrue((self.ws / "summary.md").exists())
        # as tentativas ficam registadas como bloqueadas, não escondidas
        bloqueadas = [s for s in out.steps if s.node_id == "t4" and s.status == StepStatus.BLOCKED]
        self.assertEqual(len(bloqueadas), 3)

    def test_tentativas_bloqueadas_ficam_registadas(self):
        """Bloquear não é invisível: cada tentativa vira um step BLOCKED com evento
        e erro com o dono, e `n` é único em task.steps."""
        script = _Sub({"sub-t1": [W("report_a.md", A)], "sub-t2": [W("report_b.md", B)], "sub-t3": [W("report_c.md", C)],
                       "sub-t4": [W("report_a.md", "R")] * 3 + [W("summary.md", SUM)]})
        out = self._run(self._task(PEDIDO_LIVE), script)
        bloq = [s for s in out.steps if s.status == StepStatus.BLOCKED]
        self.assertEqual(len(bloq), 3)
        self.assertTrue(all("pertence à folha t1" in s.error for s in bloq))
        ev = self.ev(out, "delegation.write_ownership_refused")
        self.assertEqual([(e["node"], e["owner"], e["path"]) for e in ev],
                         [("t4", "t1", "report_a.md")] * 3)
        self.assertEqual(self.subs(out)["sub-t4"]["executed"].__len__(), 1)  # só summary.md executou
        ns = [s.n for s in out.steps]
        self.assertEqual(len(ns), len(set(ns)), ns)
        self.assertEqual(len([s for s in out.steps if s.node_id == "t4"]), 4)   # 3 bloqueios + 1 escrita

    def test_recheck_sob_lock_de_registo_bloqueia_mesmo_se_o_primeiro_check_falhar(self):
        """Simula a corrida: o 1.º check não vê o dono; o 2.º (sob o lock de
        registo) tem de o bloquear. Sem o re-check, o relatório seria reescrito."""
        orig = TeamCoordinator._foreign_writer
        vistos = {}

        def so_a_partir_da_2a_chamada(self_, task, nid, spec, args, tctx):
            vistos[nid] = vistos.get(nid, 0) + 1
            if nid == "t4" and args.get("path") == "report_a.md" and vistos[nid] == 1:
                return "", ""
            return orig(self_, task, nid, spec, args, tctx)

        script = _Sub({"sub-t1": [W("report_a.md", A)], "sub-t2": [W("report_b.md", B)],
                       "sub-t3": [W("report_c.md", C)],
                       "sub-t4": [W("report_a.md", "REESCRITO"), W("summary.md", SUM)]})
        with mock.patch.object(TeamCoordinator, "_foreign_writer", so_a_partir_da_2a_chamada):
            out = self._run(self._task(PEDIDO_LIVE), script)
        self.assertNotIn("REESCRITO", (self.ws / "report_a.md").read_text())
        self.assertEqual([s.status for s in out.steps if s.node_id == "t4" and s.args.get("path") == "report_a.md"],
                         [StepStatus.BLOCKED])
        ns = [s.n for s in out.steps]
        self.assertEqual(len(ns), len(set(ns)), ns)

    def test_portao_atomico_no_registo(self):
        """Corrida: o dono só aparece em task.steps como RUNNING; o 2.º escritor
        tem de ser recusado pelo re-check sob o lock de registo."""
        from types import SimpleNamespace
        from agent.contracts import Step
        from agent.tools import ToolContext
        out = self._run(self._task(PEDIDO_LIVE), _Sub({}))
        spec = SimpleNamespace(read_only=False)
        rt = SimpleNamespace(registry={"write_file": spec})
        rt.registry = type("R", (), {"get": lambda _s, n: spec})()
        coord = TeamCoordinator.__new__(TeamCoordinator)
        coord.rt = rt
        tctx = ToolContext(self.ws, 5)
        dono = Step(n=1, description="d", tool="write_file", args={"path": "x.md"})
        dono.node_id, dono.status = "t1", StepStatus.RUNNING
        out.steps = [dono]
        self.assertEqual(coord._foreign_writer(out, "t4", spec, {"path": "x.md"}, tctx)[0], "t1")
        self.assertEqual(coord._foreign_writer(out, "t1", spec, {"path": "x.md"}, tctx), ("", ""))
        self.assertEqual(coord._foreign_writer(out, "t4", spec, {"path": "y.md"}, tctx), ("", ""))
        # caminho com NUL: o portão não levanta (a tool/policy tratam-no a seguir)
        self.assertEqual(coord._foreign_writer(out, "t4", spec, {"path": "a\x00b.md"}, tctx), ("", ""))
        # args persistidos redigidos não escondem o dono: vale o _raw_args
        dono._raw_args = {"path": "x.md"}
        dono.args = {"path": "[REDACTED]"}
        self.assertEqual(coord._foreign_writer(out, "t4", spec, {"path": "x.md"}, tctx)[0], "t1")

    def test_dono_e_o_artefacto_declarado_nao_o_primeiro_a_escrever(self):
        """Pedido com 2 ordens na mesma frase: ambas as folhas veem a frase toda.
        t1 tenta escrever o ficheiro de t2 PRIMEIRO; o portão tem de o recusar
        porque é o artefacto declarado de t2, não por ordem de chegada."""
        import time
        self.arvore = [_no("g", "Produzir os relatórios", tipo="SUBGOAL"),
                       _no("t1", "Escrever o ficheiro report_a.md.", parent="g"),
                       _no("t2", "Escrever o ficheiro report_b.md.", parent="g")]
        pedido = f'Cria report_a.md com o texto "{A}" e report_b.md com o texto "{B}".'
        script = _Sub({"sub-t1": [W("report_b.md", "DE-T1"), W("report_a.md", A)],
                       "sub-t2": [W("report_b.md", B)]},
                      before={"sub-t2": lambda k: time.sleep(1.5) if k == 1 else None})
        out = self._run(self._task(pedido), script)
        self.assertEqual((self.ws / "report_b.md").read_text(), B)
        self.assertEqual((self.ws / "report_a.md").read_text(), A)
        bloq = [s for s in out.steps if s.status == StepStatus.BLOCKED]
        self.assertEqual([(s.node_id, s.args["path"]) for s in bloq], [("t1", "report_b.md")])
        self.assertIn("pertence à folha t2", bloq[0].error)

    def test_escrita_tentada_que_falhou_continua_a_ter_dono(self):
        from types import SimpleNamespace
        from agent.contracts import Step
        from agent.tools import ToolContext
        out = self._run(self._task(PEDIDO_LIVE), _Sub({}))
        spec = SimpleNamespace(read_only=False)
        coord = TeamCoordinator.__new__(TeamCoordinator)
        coord.rt = SimpleNamespace(registry=type("R", (), {"get": lambda _s, n: spec})())
        tctx = ToolContext(self.ws, 5)
        dono = Step(n=1, description="d", tool="write_file", args={"path": "x.md"})
        dono.node_id, dono.status, dono.attempted = "t1", StepStatus.FAILED, True
        out.steps = [dono]
        self.assertEqual(coord._foreign_writer(out, "t4", spec, {"path": "x.md"}, tctx)[0], "t1")
        dono.attempted = False        # nunca chegou a correr: não deixou ficheiro
        self.assertEqual(coord._foreign_writer(out, "t4", spec, {"path": "x.md"}, tctx), ("", ""))



if __name__ == "__main__":
    unittest.main()

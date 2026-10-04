"""PHASE E — smoke da camada CLI `ai research` (research_cli.py, 2026-09-30).

A lógica de investigação (agent/research.py) está congelada por ~97 testes em
test_m25_research.py. O que nunca tinha teste era a FINA camada CLI por cima:
dispatch de argparse, códigos de saída dos handlers, o caminho de erro
"objectivo desconhecido" e o `run --dry-run` que promete não recolher nada. É um
comando de produção real (`ai research`, provado E2E) — estes testes travam o
contrato do CLI sem re-testar R.

Determinístico e sem rede: estado isolado em AI_STATE (tmp), e RAG/memória/
documentos desligados para que `run --dry-run` corra em LOCAL_ONLY sem tocar em
Qdrant nem no LLM.
"""
from __future__ import annotations

import io
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from agent import research_cli


def _run(argv: list[str], state: str) -> tuple[int, str]:
    """Corre research_cli.main com estado isolado; devolve (rc, stdout+stderr)."""
    env = {"AI_STATE": state, "AI_RAG": "0", "AI_MEMORY": "0", "AI_DOCUMENTS": "0"}
    out = io.StringIO()
    with mock.patch.dict(os.environ, env), redirect_stdout(out), redirect_stderr(out):
        rc = research_cli.main(argv)
    return rc, out.getvalue()


class ResearchCliSmoke(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.state = str(Path(self._td.name) / "state")

    def tearDown(self):
        self._td.cleanup()

    def r(self, argv):
        return _run(argv, self.state)

    def test_list_vazio_devolve_zero(self):
        rc, txt = self.r(["list"])
        self.assertEqual(rc, 0)
        self.assertIn("sem objectivos", txt)

    def test_due_vazio_devolve_zero(self):
        rc, txt = self.r(["due"])
        self.assertEqual(rc, 0)
        self.assertIn("nada a revalidar", txt)

    def test_why_vazio_devolve_zero(self):
        rc, txt = self.r(["why"])
        self.assertEqual(rc, 0)
        self.assertIn("sem histórico", txt)

    def test_add_valido_e_roundtrip(self):
        rc, txt = self.r(["add", "kube_policy", "--project", "demo",
                          "--question", "que politicas de admissao usa o cluster"])
        self.assertEqual(rc, 0)
        self.assertIn("criado", txt)

        rc, txt = self.r(["list"])
        self.assertEqual(rc, 0)
        self.assertIn("kube_policy", txt)

        rc, txt = self.r(["show", "kube_policy"])
        self.assertEqual(rc, 0)
        self.assertIn("que politicas de admissao usa o cluster", txt)

    def test_add_id_invalido_recusa_com_rc2(self):
        rc, txt = self.r(["add", "ab", "--project", "demo",
                          "--question", "pergunta suficientemente longa"])
        self.assertEqual(rc, 2)
        self.assertIn("recusado", txt)

    def test_add_duplicado_recusa_com_rc2(self):
        argv = ["add", "kube_policy", "--project", "demo",
                "--question", "que politicas de admissao usa o cluster"]
        self.assertEqual(self.r(argv)[0], 0)
        rc, txt = self.r(argv)
        self.assertEqual(rc, 2)
        self.assertIn("já existe", txt)

    def test_show_desconhecido_rc2(self):
        rc, txt = self.r(["show", "inexistente"])
        self.assertEqual(rc, 2)
        self.assertIn("desconhecido", txt)

    def test_rm_desconhecido_rc2(self):
        rc, txt = self.r(["rm", "inexistente"])
        self.assertEqual(rc, 2)
        self.assertIn("desconhecido", txt)

    def test_rm_conhecido_remove(self):
        self.assertEqual(self.r(["add", "kube_policy", "--project", "demo",
                                 "--question", "que politicas usa o cluster"])[0], 0)
        rc, txt = self.r(["rm", "kube_policy"])
        self.assertEqual(rc, 0)
        self.assertIn("removido", txt)
        # já não está lá
        self.assertEqual(self.r(["show", "kube_policy"])[0], 2)

    def test_sources_sem_fontes(self):
        self.assertEqual(self.r(["add", "kube_policy", "--project", "demo",
                                 "--question", "que politicas usa o cluster"])[0], 0)
        rc, txt = self.r(["sources", "kube_policy"])
        self.assertEqual(rc, 0)
        self.assertIn("nenhuma fonte", txt)

    def test_run_dry_run_local_only_nao_recolhe(self):
        self.assertEqual(self.r(["add", "kube_policy", "--project", "demo",
                                 "--question", "que politicas usa o cluster"])[0], 0)
        rc, txt = self.r(["run", "kube_policy", "--dry-run"])
        self.assertEqual(rc, 0)
        self.assertIn("LOCAL_ONLY", txt)
        self.assertIn("nada foi recolhido", txt)

    def test_sem_subcomando_falha_argparse(self):
        with self.assertRaises(SystemExit):
            self.r([])

    def test_run_segura_o_run_lock_durante_o_ciclo(self):
        """H: `research run` não pode ter a task fora do .run.lock durante o ciclo
        longo; senão um cancel/--resume concorrente é apagado pelo save final."""
        from agent import research as R
        from agent.config import AgentConfig
        from agent.taskmanager import TaskBusy, TaskManager
        self.assertEqual(self.r(["add", "kube_policy", "--project", "demo",
                                 "--question", "que politicas usa o cluster"])[0], 0)
        visto = {}

        def ciclo(o, cfg, *, task, providers=None, store=None, **k):
            outro = TaskManager(AgentConfig(state_root=Path(self.state)).ensure())
            try:
                with outro._exclusive(task.id):
                    visto["lock"] = "livre"
            except TaskBusy:
                visto["lock"] = "ocupado"
            return R.ResearchReport(research_id=o.research_id, question=o.question,
                                    mode="LOCAL_ONLY", status="DONE",
                                    spend={"rounds": 0, "llm_calls": 0})

        with mock.patch.object(R, "run_cycle", ciclo), \
                mock.patch.object(R, "build_providers", lambda *a, **k: []):
            rc, _ = self.r(["run", "kube_policy", "--no-promote"])
        self.assertEqual(rc, 0)
        self.assertEqual(visto.get("lock"), "ocupado")



if __name__ == "__main__":
    unittest.main()

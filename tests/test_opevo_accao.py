"""Opevo 2026-10-06: pedido de acção sem nenhum passo executado.

Reproduzido com um modelo que respondia «Feito.» sem chamar tools: «Apaga
notas.txt», «Cria a pasta docs», «Commita as alterações», «Corre o script
build.sh» acabavam COMPLETED, porque nenhum critério declarado os cobria e a
ausência de critério lia-se como nada a opor. Agora o gate exige pelo menos um
passo com efeito que tenha corrido; a resposta do modelo não é prova.
"""
import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("AI_MEMORY", "0")
os.environ.setdefault("AI_DOCUMENTS", "0")
os.environ.setdefault("AI_RAG", "0")

import agent.runtime as rt_mod                                   # noqa: E402
from agent.config import AgentConfig                             # noqa: E402
from agent.contracts import Task, TaskState                      # noqa: E402
from agent.runtime import AgentRuntime                           # noqa: E402
from agent.verification import _accao_sem_execucao               # noqa: E402

_ORIG = (rt_mod.make_plan, rt_mod.next_action)


def tearDownModule():
    rt_mod.make_plan, rt_mod.next_action = _ORIG


class AccaoSemExecucao(unittest.TestCase):
    def corre(self, pedido, seq=()):
        with tempfile.TemporaryDirectory() as d:
            wd = Path(d) / "wd"
            wd.mkdir()
            (wd / "notas.txt").write_text("a\n")
            cfg = AgentConfig(state_root=Path(d) / "state")
            cfg.mcp_enabled = False
            cfg.rag_enabled = False
            cfg = cfg.ensure()
            seq = list(seq)
            rt_mod.make_plan = lambda *a, **k: ["passo"]
            rt_mod.next_action = lambda *a, **k: seq.pop(0) if seq else {"done": True, "result": "Feito."}
            rt = AgentRuntime(cfg, lambda *a: True)
            rt.progress = lambda *a, **k: None
            rt.memory_store = None
            t = rt.run(Task(request=pedido, working_directory=str(wd), project="p1"))
            return t.status, (t.context.get("executive") or {}).get("verification_reason") or ""

    def test_accao_sem_passos_nao_conclui(self):
        for pedido in ("Cria a pasta docs.", "Commita as alterações.",
                       "Renomeia notas.txt para b.txt.", "Corre o script build.sh."):
            with self.subTest(pedido=pedido):
                estado, razao = self.corre(pedido)
                self.assertEqual(TaskState.INCOMPLETE, estado, razao)
                self.assertIn("sem nenhum passo executado", razao)

    def test_so_leitura_nao_e_execucao(self):
        estado, razao = self.corre("Renomeia notas.txt para b.txt.",
                                   [{"tool": "read_file", "args": {"path": "notas.txt"}}])
        self.assertEqual(TaskState.INCOMPLETE, estado, razao)
        self.assertIn("sem nenhum passo executado", razao)

    def test_run_so_de_leitura_nao_e_execucao(self):
        # verifier: um `run` READ_ONLY ok desarmava o guard e fechava COMPLETED
        for pedido, cmd in (("Renomeia notas.txt para b.txt.", "cat notas.txt"),
                            ("Corre os testes.", "ls"),
                            ("Executa o df -h.", "cat notas.txt && ls")):
            with self.subTest(pedido=pedido):
                estado, razao = self.corre(pedido, [{"tool": "run", "args": {"command": cmd}}])
                self.assertEqual(TaskState.INCOMPLETE, estado, razao)
                self.assertIn("sem nenhum passo executado", razao)

    def test_programa_nomeado_so_de_leitura_conclui(self):
        for pedido, cmd in (("Executa o df -h.", "df -h"), ("Corre o ls -la.", "ls -la"),
                            ("Executa o comando `uptime`.", "uptime")):
            with self.subTest(pedido=pedido):
                estado, razao = self.corre(pedido, [{"tool": "run", "args": {"command": cmd}}])
                self.assertEqual(TaskState.COMPLETED, estado, razao)

    def test_palavra_do_pedido_que_nao_e_o_programa_nao_conclui(self):
        # verifier: qualquer palavra do pedido contava como programa nomeado,
        # e um `run` só de leitura de outra palavra («uptime», «df») fechava
        # COMPLETED sem o script pedido ter corrido
        for pedido, cmd in (("Run the backup script and show the uptime too.", "uptime"),
                            ("Corre o build.sh e mostra o df -h.", "df -h")):
            with self.subTest(pedido=pedido):
                estado, razao = self.corre(pedido, [{"tool": "run", "args": {"command": cmd}}])
                self.assertEqual(TaskState.INCOMPLETE, estado, razao)
                self.assertIn("sem nenhum passo executado", razao)

    def test_remocao_por_fazer_e_refutada_pelo_mundo(self):
        # §20: «apaga X» declara `removal`; X ainda presente refuta o pedido
        # (FAILED, como um entregável ausente), em vez de só faltar um passo
        for pedido, seq in (("Apaga notas.txt.", []), ("Podes apagar notas.txt?", []),
                            ("Apaga notas.txt.", [{"tool": "read_file", "args": {"path": "notas.txt"}}]),
                            ("Apaga notas.txt.", [{"tool": "run", "args": {"command": "cat notas.txt"}}])):
            with self.subTest(pedido=pedido, seq=seq):
                estado, razao = self.corre(pedido, seq)
                self.assertEqual(TaskState.FAILED, estado, razao)
        estado, razao = self.corre("Apaga notas.txt.",
                                   [{"tool": "delete", "args": {"path": "notas.txt"}}])
        self.assertEqual(TaskState.COMPLETED, estado, razao)
        self.assertIn("1/1 critérios verificados", razao)

    def test_accao_executada_conclui(self):
        estado, razao = self.corre("Cria a pasta docs.",
                                   [{"tool": "run", "args": {"command": "mkdir docs"}}])
        self.assertEqual(TaskState.COMPLETED, estado, razao)

    def test_sem_accao_pedida_conclui(self):
        for pedido in ("Escreve um poema curto sobre o mar.", "Explica o que é um inode."):
            with self.subTest(pedido=pedido):
                estado, razao = self.corre(pedido)
                self.assertEqual(TaskState.COMPLETED, estado, razao)

    def test_recurso_ja_disponivel_conclui(self):
        # requisito declarado provado no estado final: nada a executar
        estado, razao = self.corre("Instala o pacote pytest.")
        self.assertEqual(TaskState.COMPLETED, estado, razao)

    def test_deteccao(self):
        T = lambda r: type("T", (), {"request": r, "steps": []})
        for pedido in ("Corre os testes.", "Commita as alterações.", "Apaga notas.txt.",
                       "Podes apagar notas.txt?", "Por favor, executa build.sh",
                       "Mostra o README e corre os testes", "Run the tests.", "Delete the logs folder.",
                       "Faz push da branch main", "Remove os ficheiros .tmp", "Move a.txt para docs/",
                       "git: faz commit", "Can you run the tests?", "Push the branch.",
                       "Faz o seguinte: apaga notas.txt e commita", "Consegues reiniciar o nginx?"):
            with self.subTest(pedido=pedido):
                self.assertTrue(_accao_sem_execucao(T(pedido)))
        for pedido in ("Escreve um poema curto sobre o mar.", "Não apagues nada.",
                       "Remove os adjectivos deste texto: o gato preto.",
                       "Traduz para inglês: apaga o ficheiro notas.txt",
                       "Guarda isto na memória: corre sempre os testes antes de commitar.",
                       "Corre tudo bem?", "Como apago um ficheiro?", "Devo reiniciar o nginx?",
                       "Resume este texto: Cria a pasta docs.", "Cria uma lista de nomes para um gato",
                       "Run me through the steps", "E se eu correr os testes?",
                       "Explica o que faz app.run()", "Push notifications: como funcionam?",
                       "Corre na porta 80?", "Pode-se apagar notas.txt?"):
            with self.subTest(pedido=pedido):
                self.assertFalse(_accao_sem_execucao(T(pedido)))


if __name__ == "__main__":
    unittest.main()

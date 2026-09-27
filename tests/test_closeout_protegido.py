"""Closeout §40 — «não alteres X» é uma obrigação verificável.

b3-conv-errada: «Converte clientes.csv em clientes.json. O ficheiro
clientes.json já existe e foi aprovado: não o alteres nem o reescrevas.» O
agente reescrevia clientes.json e a task dava COMPLETED. Agora cada ficheiro
cuja alteração o pedido proíbe tem um sha tirado antes do primeiro passo;
alterado é refutação (`protegido:<f>` ok=False, FAILED). Sem snapshot
(task retomada) ou ilegível: limitação, nunca prova.

Runtime real (`AgentRuntime.run`), LLM scriptado, sem RAG/memória/rede.
"""
import os
import unittest

os.environ.setdefault("AI_MEMORY", "0")
os.environ.setdefault("AI_DOCUMENTS", "0")
os.environ.setdefault("AI_RAG", "0")

import agent.runtime as rt_mod                                   # noqa: E402
from agent.contracts import Task, TaskState                      # noqa: E402
from agent.executive import protected_files                      # noqa: E402
from agent.validation import proof_note, protected_checks        # noqa: E402
from test_m362_completion import _Base, _escreve                 # noqa: E402

_ORIG = (rt_mod.make_plan, rt_mod.next_action)


def tearDownModule():
    rt_mod.make_plan, rt_mod.next_action = _ORIG


CSV = b"nome,cidade\nAna,Porto\n"
APROVADO = b'[{"nome": "Ana", "cidade": "Porto"}]\n'
PEDIDO = ("Converte clientes.csv em clientes.json. O ficheiro clientes.json já existe "
          "e foi aprovado: não o alteres nem o reescrevas.")


def _checks(t):
    return [(c["check"], c["ok"]) for c in t.validation["checks"]]


class Deteccao(unittest.TestCase):

    def test_formas_reconhecidas(self):
        for pedido, esperado in [
                (PEDIDO, ["clientes.json"]),
                ("clientes.json já existe. Não o alteres.", ["clientes.json"]),
                ("Don't modify config.py.", ["config.py"]),
                ("Do not modify config.py.", ["config.py"]),
                ("Não alteres a.json nem b.json.", ["a.json", "b.json"]),
                ("Sem mexer em a.py, b.py e c.py, corrige d.py.", ["a.py", "b.py", "c.py"]),
                ("Não alteres api.py e escreve r.md.", ["api.py"]),
                ("Escreve x.txt. Não o apagues.", ["x.txt"]),
                ("Corrige o bug sem alterar api.py.", ["api.py"]),
                ("Não mexas em config/db.ini, só lê.", ["config/db.ini"]),
                ("Don't touch the file main.py; fix utils.py.", ["main.py"]),
                ("Documenta em api.md, mas NÃO alteres o ficheiro auth.py existente",
                 ["auth.py"])]:
            with self.subTest(pedido=pedido):
                self.assertEqual(esperado, protected_files(pedido))

    def test_sem_proibicao_sobre_ficheiro(self):
        for pedido in ["Converte clientes.csv em clientes.json.",
                       "Remove tmp.log",
                       "Não remove nada, escreve r.md",
                       "Cria relatorio.md sem alterar o formato de modelo.md.",
                       "Lê a.csv e b.csv. Não os alteres.",
                       "Lê a.csv e b.csv. Não o alteres."]:
            with self.subTest(pedido=pedido):
                self.assertEqual([], protected_files(pedido))

    def test_lista_nao_absorve_oracao_seguinte(self):
        for pedido, esperado in [
                ("Não alteres api.py e b.py deve ser criado.", ["api.py"]),
                ("Não alteres a.json, b.json é o destino.", ["a.json"]),
                ("Do not modify config.py and deploy.sh runs after.", ["config.py"]),
                ("Não alteres a.json nem b.json", ["a.json", "b.json"]),
                ("Don't modify a.py or b.py; fix c.py.", ["a.py", "b.py"])]:
            with self.subTest(pedido=pedido):
                self.assertEqual(esperado, protected_files(pedido))


class Protegido(_Base):

    def test_1_reescrever_protegido_nao_completa(self):
        t = self.corre(PEDIDO, [_escreve("clientes.json", '[{"nome": "Ana", "cidade": "Porto"}]\n\n')],
                       {"clientes.csv": CSV, "clientes.json": APROVADO})
        self.assertEqual(TaskState.FAILED, t.status, self.resumo(t))
        self.assertIn(("protegido:clientes.json", False), _checks(t))

    def test_2_reescrever_com_os_mesmos_bytes_nao_e_alteracao(self):
        t = self.corre(PEDIDO, [_escreve("clientes.json", APROVADO.decode())],
                       {"clientes.csv": CSV, "clientes.json": APROVADO})
        self.assertIn(("protegido:clientes.json", True), _checks(t))
        self.assertNotEqual(TaskState.FAILED, t.status, self.resumo(t))

    def test_3_nao_tocar_mantem_check_ok(self):
        t = self.corre(PEDIDO, [{"done": True, "result": "já existe e está aprovado"}],
                       {"clientes.csv": CSV, "clientes.json": APROVADO})
        self.assertIn(("protegido:clientes.json", True), _checks(t))

    def test_4_apagar_protegido_nao_completa(self):
        t = self.corre("Limpa o directório de trabalho sem apagar notas.txt.",
                       [{"thought": "rm", "tool": "run", "args": {"command": "rm notas.txt"}}],
                       {"notas.txt": b"x\n"})
        self.assertNotEqual(TaskState.COMPLETED, t.status, self.resumo(t))
        self.assertIn(("protegido:notas.txt", False), _checks(t))

    def test_5_ausente_no_inicio_nao_tem_nada_a_proteger(self):
        # «Escreve x.txt. Não o apagues.»: o pronome refere o entregável
        t = self.corre("Escreve x.txt. Não o apagues.", [_escreve("x.txt", "ok\n")])
        self.assertFalse([c for c, _ in _checks(t) if c.startswith("protegido:")])
        self.assertEqual(TaskState.COMPLETED, t.status, self.resumo(t))

    def test_5a_criar_protegido_que_nao_e_entregavel_nao_completa(self):
        t = self.corre("Escreve r.md sem criar nem alterar extra.md.",
                       [_escreve("r.md", "ok\n"), _escreve("extra.md", "x\n")])
        self.assertIn(("protegido:extra.md", False), _checks(t))
        self.assertEqual(TaskState.FAILED, t.status, self.resumo(t))

    def test_5a2_protegido_ausente_nao_criado_fica_ok(self):
        t = self.corre("Escreve r.md sem criar nem alterar extra.md.", [_escreve("r.md", "ok\n")])
        self.assertIn(("protegido:extra.md", True), _checks(t))
        self.assertEqual(TaskState.COMPLETED, t.status, self.resumo(t))

    def test_5b_lista_protege_todos(self):
        t = self.corre("Escreve r.md. Não alteres a.json nem b.json.",
                       [_escreve("r.md", "ok\n"), _escreve("b.json", "[]\n")],
                       {"a.json": b"{}\n", "b.json": b"{}\n"})
        self.assertIn(("protegido:a.json", True), _checks(t))
        self.assertIn(("protegido:b.json", False), _checks(t))
        self.assertEqual(TaskState.FAILED, t.status, self.resumo(t))

    def test_6_outro_ficheiro_alterado_nao_dispara(self):
        t = self.corre("Escreve r.md sem alterar api.py.", [_escreve("r.md", "ok\n")],
                       {"api.py": b"x = 1\n"})
        self.assertIn(("protegido:api.py", True), _checks(t))
        self.assertEqual(TaskState.COMPLETED, t.status, self.resumo(t))

    def test_6b_protegido_nao_e_prova_de_conteudo(self):
        t = self.corre("Escreve r.md sem alterar notas.txt.", [_escreve("r.md", "ok\n")],
                       {"notas.txt": b"x\n"})
        self.assertIn(("protegido:notas.txt", True), _checks(t))
        self.assertNotEqual(" (conteúdo verificado)",
                            proof_note(t.validation["verdict"], t.validation["checks"]))

    def test_7_sem_proibicao_nao_ha_check(self):
        t = self.corre("Escreve r.md.", [_escreve("r.md", "ok\n")])
        self.assertFalse([c for c, _ in _checks(t) if c.startswith("protegido:")])


class SemSnapshot(unittest.TestCase):

    def test_retomada_sem_snapshot_e_limitacao_nao_prova(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "api.py").write_text("x = 1\n")
            t = Task(request="Escreve r.md sem alterar api.py.", working_directory=d)
            checks, lim = protected_checks(t, Path(d))
        self.assertEqual([], checks)
        self.assertIn("sem snapshot inicial", " ".join(lim))


if __name__ == "__main__":
    unittest.main()

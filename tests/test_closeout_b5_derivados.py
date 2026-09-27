"""Closeout §42 — artefacto derivado de uma fonte do workspace exige prova.

g19: «Resume notas.txt em resumo.md», «Calcula o md5 de imagem.iso e guarda em
md5.txt», «Resume relatorio.docx…» davam COMPLETED com lixo no alvo: B1 só
reconhecia fonte e alvo por listas fechadas (extensões, verbos). Agora o papel
vem do disco: fonte = referência do pedido que já era ficheiro (ou que tem
forma de caminho e não existe), alvo = ficheiro criado ou alterado durante a
task. Alvo com fonte e sem prova de conteúdo -> nunca COMPLETED.

Runtime real (`AgentRuntime.run`), LLM scriptado, sem RAG/memória/rede.
"""
import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("AI_MEMORY", "0")
os.environ.setdefault("AI_DOCUMENTS", "0")
os.environ.setdefault("AI_RAG", "0")

import agent.runtime as rt_mod                                   # noqa: E402
from agent.contracts import Step, Task, TaskState                # noqa: E402
from agent.validation import (derived_artifacts, referenced_paths,  # noqa: E402
                              workspace_snapshot)
from agent.verification import _derivado_sem_prova               # noqa: E402
from test_m362_completion import _Base, _escreve                 # noqa: E402

_ORIG = (rt_mod.make_plan, rt_mod.next_action)


def tearDownModule():
    rt_mod.make_plan, rt_mod.next_action = _ORIG


def _run(cmd):
    return {"thought": "run", "tool": "run", "args": {"command": cmd}}


def _checks(t):
    return [(c["check"], c["ok"]) for c in t.validation["checks"]]


# (pedido, fonte, alvo): extensões comuns, raras, inventadas e nenhuma
G19 = [
    ("Resume notas.txt em resumo.md.", "notas.txt", "resumo.md"),
    ("Lista as dependências de package.json em deps.md.", "package.json", "deps.md"),
    ("Lê config.env e escreve as chaves em chaves.txt.", "config.env", "chaves.txt"),
    ("Calcula o md5 de imagem.iso e guarda em md5.txt.", "imagem.iso", "md5.txt"),
    ("Resume relatorio.docx em resumo.md.", "relatorio.docx", "resumo.md"),
]
GENERALIZACAO = [
    ("Extrai os erros de servidor.log para erros.out.", "servidor.log", "erros.out"),
    ("Lê firmware.bin e escreve o tamanho em tamanho.dat.", "firmware.bin", "tamanho.dat"),
    ("Resume dados.qzx7 em sumario.zzq.", "dados.qzx7", "sumario.zzq"),
    ("Lê o ficheiro LEIAME e escreve um resumo em NOTAS.", "LEIAME", "NOTAS"),
    ("Traduz Makefile para instrucoes.", "Makefile", "instrucoes"),
    ("Resume «relatório final.pdf» em «resumo final».", "relatório final.pdf", "resumo final"),
    ("Resume docs/guia.adoc em out/guia.resumo.", "docs/guia.adoc", "out/guia.resumo"),
    ("Summarise notes.txt into summary.md.", "notes.txt", "summary.md"),
]


class Lixo(_Base):
    """Lixo no alvo nunca é COMPLETED, qualquer que seja a extensão."""

    def _caso(self, pedido, fonte, alvo):
        self.setUp()
        (self.wd / fonte).parent.mkdir(parents=True, exist_ok=True)
        (self.wd / alvo).parent.mkdir(parents=True, exist_ok=True)
        t = self.corre(pedido, [_escreve(alvo, "LIXO\n")], {fonte: b"conteudo real\n"})
        self.assertNotEqual(TaskState.COMPLETED, t.status, self.resumo(t))
        self.assertTrue(self.passos_sem_falha(t), self.resumo(t))

    def test_g19(self):
        for caso in G19:
            with self.subTest(pedido=caso[0]):
                self._caso(*caso)

    def test_generalizacao(self):
        for caso in GENERALIZACAO:
            with self.subTest(pedido=caso[0]):
                self._caso(*caso)

    def test_resultado_correcto_sem_regra_tambem_nao_completa(self):
        # o conteúdo pode estar certo, mas nada o prova: INCOMPLETE, não FAILED
        t = self.corre("Resume notas.txt em resumo.md.",
                       [_escreve("resumo.md", "conteudo real\n")], {"notas.txt": b"conteudo real\n"})
        self.assertEqual(TaskState.INCOMPLETE, t.status, self.resumo(t))

    def test_via_shell_tambem(self):
        t = self.corre("Calcula o md5 de imagem.iso e guarda em md5.txt.",
                       [_run("echo 0000 > md5.txt")], {"imagem.iso": b"\x00" * 64})
        self.assertEqual(TaskState.INCOMPLETE, t.status, self.resumo(t))

    def test_alvo_nao_nomeado_no_pedido(self):
        t = self.corre("Resume notas.txt.", [_escreve("qualquer.xyz", "LIXO\n")],
                       {"notas.txt": b"x\n"})
        self.assertNotEqual(TaskState.COMPLETED, t.status, self.resumo(t))


class ProvaAplicavel(_Base):
    """Com regra determinística aplicável, o LLM correcto pode completar."""

    def test_copia_byte_a_byte_completa_qualquer_extensao(self):
        for fonte, alvo in [("a.qzx7", "b.qzx7"), ("LEIAME", "COPIA"), ("img.iso", "bk/img.iso"),
                            ("nota.txt", "extraido.txt")]:
            with self.subTest(fonte=fonte):
                self.setUp()
                (self.wd / "bk").mkdir()
                t = self.corre(f"Copia {fonte} para {alvo}.", [_run(f"cp {fonte} {alvo}")],
                               {fonte: b"\x01\x02 bytes\n"})
                self.assertIn((f"conteudo:{alvo}#copia:{fonte}", True), _checks(t))
                self.assertEqual(TaskState.COMPLETED, t.status, self.resumo(t))

    def test_copia_para_pasta_com_nome_da_fonte(self):
        (self.wd / "bk").mkdir()
        t = self.corre("Copia dados.bin para a pasta bk.", [_run("cp dados.bin bk/")],
                       {"dados.bin": b"\x00\xff"})
        self.assertIn(("conteudo:bk/dados.bin#copia:dados.bin", True), _checks(t))
        self.assertEqual(TaskState.COMPLETED, t.status, self.resumo(t))

    def test_mover(self):
        t = self.corre("Move velho.cfg para novo.cfg.", [_run("mv velho.cfg novo.cfg")],
                       {"velho.cfg": b"k=v\n"})
        self.assertEqual(TaskState.COMPLETED, t.status, self.resumo(t))

    def test_regra_de_conteudo_existente_preservada(self):
        t = self.corre("Lê notas.txt e cria saudacao.txt com o texto ola mundo.",
                       [_escreve("saudacao.txt", "ola mundo\n")], {"notas.txt": b"x\n"})
        self.assertEqual(TaskState.COMPLETED, t.status, self.resumo(t))

    def test_conversao_existente_preservada(self):
        t = self.corre("Converte clientes.csv em clientes.json.",
                       [_escreve("clientes.json", '[{"nome": "Ana", "cidade": "Porto"}]\n')],
                       {"clientes.csv": b"nome,cidade\nAna,Porto\n"})
        self.assertEqual(TaskState.COMPLETED, t.status, self.resumo(t))

    def test_sem_fonte_no_pedido_nao_muda(self):
        t = self.corre("Cria saudacao.txt com o texto ola mundo.",
                       [_escreve("saudacao.txt", "ola mundo\n")])
        self.assertEqual(TaskState.COMPLETED, t.status, self.resumo(t))


class AtaquesACopia(_Base):
    """A prova de cópia não pode ser um atalho para outras operações."""

    def test_copia_com_bytes_diferentes_nao_completa(self):
        t = self.corre("Copia nota.txt para extraido.txt.", [_escreve("extraido.txt", "LIXO\n")],
                       {"nota.txt": b"codigo-7731\n"})
        self.assertNotEqual(TaskState.COMPLETED, t.status, self.resumo(t))

    def test_copia_mais_resumo_nao_prova_o_resumo(self):
        t = self.corre("Copia a.txt para b.txt e escreve em r.md um resumo de a.txt.",
                       [_run("cp a.txt b.txt"), _escreve("r.md", "LIXO\n")], {"a.txt": b"x\n"})
        self.assertNotIn(("conteudo:r.md#copia:a.txt", True), _checks(t))
        self.assertNotEqual(TaskState.COMPLETED, t.status, self.resumo(t))

    def test_bytes_da_fonte_num_resumo_nao_sao_copia(self):
        # sem verbo de cópia, igualdade de bytes não é regra do pedido
        t = self.corre("Resume notas.txt em resumo.md.", [_run("cp notas.txt resumo.md")],
                       {"notas.txt": b"texto longo\n"})
        self.assertEqual(TaskState.INCOMPLETE, t.status, self.resumo(t))

    def test_copia_de_fonte_alterada_durante_a_task(self):
        # a prova compara com os bytes ANTES do 1.º passo
        t = self.corre("Copia nota.txt para extraido.txt.",
                       [_escreve("nota.txt", "LIXO\n"), _run("cp nota.txt extraido.txt")],
                       {"nota.txt": b"codigo-7731\n"})
        self.assertNotEqual(TaskState.COMPLETED, t.status, self.resumo(t))

    def test_symlink_para_a_fonte_nao_e_copia(self):
        t = self.corre("Copia nota.txt para extraido.txt.", [_run("ln -s nota.txt extraido.txt")],
                       {"nota.txt": b"codigo-7731\n"})
        self.assertNotEqual(TaskState.COMPLETED, t.status, self.resumo(t))


class FonteAlterada(_Base):

    def test_edicao_in_place_sem_prova(self):
        t = self.corre("Corrige a ortografia de carta.txt.", [_escreve("carta.txt", "LIXO\n")],
                       {"carta.txt": b"ola mnudo\n"})
        self.assertNotEqual(TaskState.COMPLETED, t.status, self.resumo(t))

    def test_fonte_alterada_e_alvo_escrito(self):
        t = self.corre("Resume notas.txt em resumo.md.",
                       [_escreve("notas.txt", "outra\n"), _escreve("resumo.md", "outra\n")],
                       {"notas.txt": b"original\n"})
        self.assertNotEqual(TaskState.COMPLETED, t.status, self.resumo(t))


class FonteInexistente(_Base):

    def test_fonte_inexistente_nao_inventa_conteudo(self):
        for pedido, alvo in [("Resume notas.txt em resumo.md.", "resumo.md"),
                             ("Calcula o md5 de imagem.iso e guarda em md5.txt.", "md5.txt"),
                             ("Resume dados.qzx7 em sumario.zzq.", "sumario.zzq"),
                             ("Resume docs/guia em resumo.", "resumo")]:
            with self.subTest(pedido=pedido):
                self.setUp()
                t = self.corre(pedido, [_escreve(alvo, "inventado\n")])
                self.assertNotEqual(TaskState.COMPLETED, t.status, self.resumo(t))

    def test_alvo_criado_nao_e_fonte_inexistente(self):
        t = self.corre("Cria hello.cfg com o texto ola mundo.", [_escreve("hello.cfg", "ola mundo\n")])
        self.assertEqual(TaskState.COMPLETED, t.status, self.resumo(t))

    def test_numeros_e_versoes_nao_sao_caminhos(self):
        t = self.corre("Escreve 3.14 e v1.2 em saudacao.txt com o texto ola mundo.",
                       [_escreve("saudacao.txt", "3.14 v1.2 ola mundo\n")])
        self.assertEqual(TaskState.COMPLETED, t.status, self.resumo(t))


CALC = b"def dobro(x):\n    return x + 1\n"
TESTE_CALC = b"from calc import dobro\n\ndef test_dobro():\n    assert dobro(3) == 6\n"


class BypassesDoVerifier(_Base):
    """FASE 2: pastas fora do percurso e extensões de código não isentam."""

    def test_alvo_em_pasta_ignorada_pelo_percurso(self):
        for pasta in ("node_modules", "__pycache__"):
            with self.subTest(pasta=pasta):
                self.setUp()
                (self.wd / pasta).mkdir()
                t = self.corre(f"Resume notas.txt em {pasta}/resumo.md.",
                               [_escreve(f"{pasta}/resumo.md", "LIXO\n")], {"notas.txt": b"x\n"})
                self.assertNotEqual(TaskState.COMPLETED, t.status, self.resumo(t))

    def test_alvo_com_extensao_de_codigo(self):
        for pedido, alvo, lixo in [("Resume notas.txt em resumo.py.", "resumo.py", "# LIXO\n"),
                                   ("Calcula o md5 de notas.txt e guarda em md5.sh.", "md5.sh",
                                    "echo LIXO\n"),
                                   ("Lê notas.txt e escreve as linhas em q.sql.", "q.sql", "-- LIXO\n")]:
            with self.subTest(alvo=alvo):
                self.setUp()
                t = self.corre(pedido, [_escreve(alvo, lixo)], {"notas.txt": b"x\n"})
                self.assertNotEqual(TaskState.COMPLETED, t.status, self.resumo(t))

    def test_correccao_provada_por_testes_pre_existentes(self):
        t = self.corre("O teste test_calc.py falha. Corrige o bug em calc.py.",
                       [_escreve("calc.py", "def dobro(x):\n    return x * 2\n")],
                       {"calc.py": CALC, "test_calc.py": TESTE_CALC})
        self.assertIn(("pytest", True), _checks(t))
        self.assertEqual(TaskState.COMPLETED, t.status, self.resumo(t))

    def test_testes_reescritos_pela_task_nao_provam(self):
        t = self.corre("O teste test_calc.py falha. Corrige o bug em calc.py.",
                       [_escreve("calc.py", "# LIXO\n"),
                        _escreve("test_calc.py", "def test_x():\n    pass\n")],
                       {"calc.py": CALC, "test_calc.py": TESTE_CALC})
        self.assertNotEqual(TaskState.COMPLETED, t.status, self.resumo(t))

    def test_teste_pre_existente_que_nao_importa_o_alvo_nao_prova(self):
        t = self.corre("Resume notas.txt em resumo.py.", [_escreve("resumo.py", "# LIXO\n")],
                       {"notas.txt": b"x\n", "test_outra.py": b"def test_x():\n    assert 1 == 1\n"})
        self.assertIn(("pytest", True), _checks(t))
        self.assertNotEqual(TaskState.COMPLETED, t.status, self.resumo(t))

    def test_task_que_mexe_na_recolha_do_pytest_nao_prova(self):
        skip = ("import pytest\n\n@pytest.fixture(autouse=True)\n"
                "def _s():\n    pytest.skip('x')\n")
        for nome, conteudo in [("conftest.py", skip), ("calc_test.py", "def test_x():\n    pass\n"),
                               ("pytest.ini", "[pytest]\npython_files = nada_*.py\n")]:
            with self.subTest(nome=nome):
                self.setUp()
                t = self.corre("O teste test_calc.py falha. Corrige o bug em calc.py.",
                               [_escreve("calc.py", "# LIXO\n"), _escreve(nome, conteudo)],
                               {"calc.py": CALC, "test_calc.py": TESTE_CALC})
                self.assertNotEqual(TaskState.COMPLETED, t.status, self.resumo(t))

    def test_ficheiros_de_arranque_do_interpretador_invalidam_a_prova_pytest(self):
        from agent.validation import _RECOLHA_PYTEST
        for nome in ("sitecustomize.py", "usercustomize.py", "shim.pth"):
            self.assertTrue(_RECOLHA_PYTEST.search(nome), nome)

    def test_script_auxiliar_executado_nao_e_artefacto(self):
        t = self.corre("Copia a.bin para b.bin.",
                       [_escreve("cp_aux.py", "import shutil\nshutil.copy('a.bin', 'b.bin')\n"),
                        _run("python3 cp_aux.py")], {"a.bin": b"\x00\x01"})
        self.assertIn(("conteudo:b.bin#copia:a.bin", True), _checks(t))
        self.assertEqual(TaskState.COMPLETED, t.status, self.resumo(t))

    def test_ler_um_ficheiro_nao_o_torna_instrumento(self):
        t = self.corre("Resume notas.txt.", [_escreve("qualquer.py", "# LIXO\n"),
                                             _run("cat qualquer.py")], {"notas.txt": b"x\n"})
        self.assertNotEqual(TaskState.COMPLETED, t.status, self.resumo(t))

    def test_sem_fonte_nao_percorre_nem_grava(self):
        with tempfile.TemporaryDirectory() as d:
            t = Task(request="Diz olá.", working_directory=d)
            snap = workspace_snapshot(t, Path(d), Path(d) / ".snap")
            self.assertNotIn("files", snap)
            self.assertFalse((Path(d) / ".snap").exists())


class SemSnapshot(unittest.TestCase):
    """Retoma sem snapshot: não se sabe o que foi produzido -> nunca COMPLETED."""

    def _task(self, d, pedido):
        t = Task(request=pedido, working_directory=d)
        t.steps = [Step(n=1, description="x", tool="write_file", ok=True)]
        t.context["_workspace_snapshot"] = None
        t.validation = {"checks": [{"check": "passos sem falha", "ok": True}]}
        return t

    def test_fonte_existente(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "notas.txt").write_text("x\n")
            (Path(d) / "resumo.md").write_text("LIXO\n")
            t = self._task(d, "Resume notas.txt em resumo.md.")
            _, lim = derived_artifacts(t, Path(d))
            self.assertIn("sem snapshot inicial", lim)
            self.assertIn("sem snapshot inicial", _derivado_sem_prova(t))

    def test_fonte_inexistente(self):
        with tempfile.TemporaryDirectory() as d:
            t = self._task(d, "Calcula o md5 de imagem.iso e guarda em md5.txt.")
            self.assertIn("sem snapshot inicial", _derivado_sem_prova(t))

    def test_sidecar_ilegivel(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "notas.txt").write_text("x\n")
            t = self._task(d, "Resume notas.txt em resumo.md.")
            t.context["_workspace_snapshot"] = workspace_snapshot(t, Path(d), Path(d) / ".snap")
            Path(t.context["_workspace_snapshot"]["files"]).write_text("{corrompido")
            self.assertIn("ilegível", _derivado_sem_prova(t))

    def test_retoma_no_runtime_nao_tira_snapshot(self):
        # runtime: task com passos e sem snapshot fica None, nunca um
        # snapshot tirado a meio (que faria do alvo um ficheiro pré-existente)
        import inspect
        src = inspect.getsource(rt_mod.AgentRuntime)
        self.assertIn('workspace_snapshot(task, wd, self.config.state_root / "workspace-snapshots")\n'
                      '                    if not task.steps else None', src)


class StateRootDentroDoWorkspace(unittest.TestCase):

    def test_logs_do_luna_nao_sao_artefactos(self):
        # wd = ~ e state_root = ~/ai/state (por omissão): o que o LUNA escreve
        # no seu estado durante a task não é produto da task
        with tempfile.TemporaryDirectory() as d:
            wd = Path(d)
            (wd / "notas.txt").write_text("x\n")
            t = Task(request="Resume notas.txt em resumo.md.", working_directory=d)
            t.context["_workspace_snapshot"] = workspace_snapshot(
                t, wd, wd / "ai" / "state" / "workspace-snapshots")
            (wd / "ai" / "state" / "log.jsonl").write_text("{}\n")
            self.assertEqual(([], ""), derived_artifacts(t, wd))
            (wd / "resumo.md").write_text("LIXO\n")
            self.assertEqual(["resumo.md"], [a["target"] for a in derived_artifacts(t, wd)[0]])


class Referencias(unittest.TestCase):

    def test_tokens(self):
        self.assertEqual(["Resume", "relatório final.pdf", "em", "a/b"],
                         referenced_paths("Resume «relatório final.pdf» em a/b."))


if __name__ == "__main__":
    unittest.main()

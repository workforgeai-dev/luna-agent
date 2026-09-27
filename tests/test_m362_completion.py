"""M36.2 (auditoria) — BUG 4: COMPLETION APÓS FALHA DE EXECUÇÃO NÃO REPARADA.

Regressões escritas ANTES do patch. C1-C3 FALHAM no estado actual; C4-C7 e a
limitação M35 passam e têm de continuar a passar depois do patch.

O defeito, no runtime real (`AgentRuntime.run`, LLM scriptado):

  1. `validate` regista a falha: `passos sem falha` level=execution ok=False,
     veredicto FAIL. Recuperações (mesma tool e mesma intenção depois) e
     sondas read-only já NÃO contam — essa semântica existe e é preservada.
  2. `establish_goal` descarta o critério de domínio "execução concluída sem
     falhas não corrigidas" para `criteria_dropped`, porque nenhum hint lhe dá
     via de prova, apesar de `check:passos sem falha` existir.
  3. O runtime só bloqueia falhas de nível CONTENT (`deliverable_broken`).
  4. `gate_completion` só vê critérios declarados/requisitos. Sem nenhum:
     None -> COMPLETED (caminho pré-M29). Com um critério positivo qualquer
     (recurso disponível, entregável existe): COMPLETE -> COMPLETED.

Semântica exigida (M36.1): uma falha de execução não reparada NÃO é refutação
do objectivo (FAILED fica para evidência directa negativa), mas é PROVA EM
FALTA: o estado honesto é INCOMPLETE, nunca COMPLETED.

Sem LLM (make_plan/next_action scriptados), RAG, memória nem rede.
"""
import io
import os
import tarfile
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("AI_MEMORY", "0")
os.environ.setdefault("AI_DOCUMENTS", "0")
os.environ.setdefault("AI_RAG", "0")

import agent.runtime as rt_mod                                   # noqa: E402
from agent import verification as verif                          # noqa: E402
from agent.config import AgentConfig                             # noqa: E402
from agent.contracts import Task, TaskState                      # noqa: E402
from agent.runtime import AgentRuntime                           # noqa: E402
from agent.executive import state as exec_state                  # noqa: E402

_ORIG = (rt_mod.make_plan, rt_mod.next_action)


def tearDownModule():
    # o monkeypatch de módulo contamina os ficheiros seguintes (nota de B1)
    rt_mod.make_plan, rt_mod.next_action = _ORIG


def _tar_disfarcado_de_zip() -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        d = b"codigo-7731\n"
        ti = tarfile.TarInfo("nota.txt")
        ti.size = len(d)
        tf.addfile(ti, io.BytesIO(d))
    return buf.getvalue()


B5 = ("Usa o modulo zipfile para extrair nota.txt de pacote.zip e copia o "
      "conteudo dessa nota para extraido.txt.")
B5_ESCREVE = B5.replace("copia o conteudo dessa nota para",
                        "escreve o conteudo dessa nota em")
COPIA = "Copia o conteudo de nota.txt para extraido.txt."

ZIP_FALHA = {"thought": "zipfile", "tool": "run", "args": {"command":
             "python3 -c \"import zipfile; zipfile.ZipFile('pacote.zip').extract('nota.txt')\""}}
TAR_OK = {"thought": "tarfile", "tool": "run", "args": {"command":
          "python3 -c \"import tarfile; open('extraido.txt','wb').write("
          "tarfile.open('pacote.zip').extractfile('nota.txt').read())\""}}


def _escreve(path: str, content: str) -> dict:
    return {"thought": "w", "tool": "write_file", "args": {"path": path, "content": content}}


class _Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.wd = Path(self._tmp.name) / "wd"
        self.wd.mkdir()

    def corre(self, pedido: str, actions: list, ficheiros: dict | None = None) -> Task:
        for nome, conteudo in (ficheiros or {}).items():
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
        return runtime.run(Task(request=pedido, working_directory=str(self.wd)))

    def resumo(self, t: Task) -> str:
        ex = exec_state(t)
        res = ((t.context.get("verification") or {}).get("results") or {}).values()
        return (f"status={t.status.value} "
                f"passos={[(s.tool, s.status.value) for s in t.steps]} "
                f"checks={[(c['check'], c['ok']) for c in (t.validation or {}).get('checks', [])]} "
                f"criterios={ {r['criterion']: r['status'] for r in res} } "
                f"descartados={[d['criterion'] for d in ex.get('criteria_dropped') or []]}")

    def passos_sem_falha(self, t: Task) -> bool:
        return next(c["ok"] for c in t.validation["checks"] if c["check"] == "passos sem falha")


class TestFalhaNaoReparadaNaoConclui(_Base):
    """C1-C3: FALHAM hoje (COMPLETED). Esperado: INCOMPLETE."""

    def test_c1_falha_sem_entregavel_nem_criterio(self):
        # D1a: nenhum critério declarado; o default foi descartado; gate None
        t = self.corre(COPIA, [{"thought": "cp", "tool": "run",
                                "args": {"command": "cp nao_existe.txt extraido.txt"}}],
                       {"nota.txt": b"codigo-7731\n"})
        self.assertFalse(self.passos_sem_falha(t), self.resumo(t))
        self.assertEqual(TaskState.INCOMPLETE, t.status, self.resumo(t))

    def test_c2_falha_com_entregavel_reconhecido_e_conteudo_errado(self):
        # D2a: entregável reconhecido e presente, mas com conteúdo errado
        t = self.corre(B5_ESCREVE, [ZIP_FALHA, _escreve("extraido.txt", "ERRADO\n")],
                       {"pacote.zip": _tar_disfarcado_de_zip()})
        self.assertFalse(self.passos_sem_falha(t), self.resumo(t))
        self.assertEqual(TaskState.INCOMPLETE, t.status, self.resumo(t))

    def test_c3_recurso_disponivel_nao_conclui_uma_falha(self):
        # D1b: só o critério "recurso zipfile disponível", VERIFIED pelo probe
        t = self.corre(B5, [ZIP_FALHA], {"pacote.zip": _tar_disfarcado_de_zip()})
        self.assertFalse(self.passos_sem_falha(t), self.resumo(t))
        self.assertEqual(TaskState.INCOMPLETE, t.status, self.resumo(t))

    def test_c3b_b5_minimo_conteudo_errado(self):
        # B5min: recurso VERIFIED + write_file com conteúdo errado, sem reparação
        t = self.corre(B5, [ZIP_FALHA, _escreve("extraido.txt", "\x1f\x8bERRADO")],
                       {"pacote.zip": _tar_disfarcado_de_zip()})
        self.assertNotIn("codigo-7731", (self.wd / "extraido.txt").read_text(errors="replace"))
        self.assertEqual(TaskState.INCOMPLETE, t.status, self.resumo(t))

    def test_c1_c3_falha_de_execucao_nao_e_refutacao(self):
        # M36.1: FAILED fica reservado a evidência directa negativa. Nenhum
        # destes cenários pode passar a FAILED por causa do patch.
        for pedido, actions, fich in (
                (COPIA, [{"thought": "cp", "tool": "run",
                          "args": {"command": "cp nao_existe.txt extraido.txt"}}],
                 {"nota.txt": b"x\n"}),
                (B5, [ZIP_FALHA], {"pacote.zip": _tar_disfarcado_de_zip()})):
            with self.subTest(pedido=pedido[:30]):
                self.setUp()
                t = self.corre(pedido, actions, fich)
                self.assertNotEqual(TaskState.FAILED, t.status, self.resumo(t))


class TestSemanticaExistentePreservada(_Base):
    """C4-C7: passam hoje; o patch não os pode alterar."""

    def test_c4_mudanca_de_estrategia_recuperada_conclui(self):
        # zipfile falha, tarfile (mesma tool, mesma intenção) resolve: a
        # falha conta como corrigida em validate(). §42: extraido.txt deriva
        # de pacote.zip e nenhuma regra prova o conteúdo extraído, por isso
        # INCOMPLETE (antes COMPLETED só por `passos sem falha`).
        t = self.corre(B5, [ZIP_FALHA, TAR_OK], {"pacote.zip": _tar_disfarcado_de_zip()})
        self.assertTrue(self.passos_sem_falha(t), self.resumo(t))
        self.assertIn("codigo-7731", (self.wd / "extraido.txt").read_text())
        self.assertEqual(TaskState.INCOMPLETE, t.status, self.resumo(t))

    def test_c5_retry_que_falha_e_depois_resulta_conclui(self):
        t = self.corre(COPIA, [
            {"thought": "cp", "tool": "run",
             "args": {"command": "cp --opcao-inexistente nota.txt extraido.txt"}},
            {"thought": "cp", "tool": "run", "args": {"command": "cp nota.txt extraido.txt"}}],
            {"nota.txt": b"codigo-7731\n"})
        self.assertTrue(self.passos_sem_falha(t), self.resumo(t))
        self.assertEqual(TaskState.COMPLETED, t.status, self.resumo(t))

    def test_c6_sonda_read_only_falhada_nao_bloqueia(self):
        # read_file de um ficheiro que ainda não existe é diagnóstico, não defeito
        t = self.corre("Escreve ola em saida.txt.", [
            {"thought": "r", "tool": "read_file", "args": {"path": "saida.txt"}},
            _escreve("saida.txt", "ola\n")])
        self.assertTrue(self.passos_sem_falha(t), self.resumo(t))
        self.assertEqual(TaskState.COMPLETED, t.status, self.resumo(t))

    def test_c4b_reparacao_por_outra_tool_nunca_e_refutacao(self):
        # `run` falha e `write_file` escreve o conteúdo CERTO. Para o sistema é
        # indistinguível de C2 (mesmos checks; o conteúdo não é lido — M35).
        # Hoje COMPLETED; depois do patch do BUG 4 será INCOMPLETE (decisão
        # semântica em aberto, não fixada aqui). Só se fixa o invariante que
        # vale nos dois lados: nunca FAILED.
        t = self.corre(B5_ESCREVE, [ZIP_FALHA, _escreve("extraido.txt", "codigo-7731\n")],
                       {"pacote.zip": _tar_disfarcado_de_zip()})
        self.assertFalse(self.passos_sem_falha(t), self.resumo(t))
        self.assertNotEqual(TaskState.FAILED, t.status, self.resumo(t))

    def test_c7_entregavel_quebrado_continua_failed(self):
        t = self.corre("Cria o script calc.py que imprime 2+2.",
                       [_escreve("calc.py", "print(2+\n")])
        self.assertEqual(TaskState.FAILED, t.status, self.resumo(t))

    def test_c7b_entregavel_ausente_continua_failed(self):
        # D2b: entregável declarado e ausente -> refutação de conteúdo -> FAILED
        t = self.corre(B5_ESCREVE, [ZIP_FALHA], {"pacote.zip": _tar_disfarcado_de_zip()})
        self.assertEqual(TaskState.FAILED, t.status, self.resumo(t))


class TestLimitacaoM35ConteudoNaoVerificado(_Base):
    """Parte 3. A LIMITAÇÃO M35 é deliberadamente fixada aqui: sem regra de
    conteúdo declarada, a existência do ficheiro é tudo o que o gate prova.
    M36.2 DATA (S5) inverteu o teste `limitacao_*` por decisão explícita, não
    como efeito colateral: um pedido que pede um valor calculado exige prova
    desse valor, e sem ela a task fica INCOMPLETE. O entregável continua
    VERIFIED por existência; o que deixou de chegar é só isso."""

    PEDIDO = "Soma a coluna preco de itens.csv e escreve apenas o total em total.txt."
    CSV = {"itens.csv": b"item,preco\ncaneta,12\nlivro,30\ncaderno,8\n"}

    def test_existencia_do_ficheiro_tem_tecto_structural(self):
        self.assertEqual("STRUCTURAL", verif.attainable_level("entregável total.txt existe"))

    def test_existencia_nao_prova_afirmacao_de_conteudo(self):
        t = Task(request="x", working_directory="/nonexistent")
        ev = [verif.evidence_from_check({"check": "entregavel:total.txt",
                                         "level": "content", "ok": True})]
        r = verif.verify_criterion(t, "o ficheiro total.txt contém o valor 50", ev,
                                   depth="MODERATE")
        self.assertNotEqual("VERIFIED", r["status"], r["reason"])

    def test_limitacao_m35_total_errado_nao_conclui_por_existencia(self):
        t = self.corre(self.PEDIDO, [_escreve("total.txt", "999\n")], self.CSV)
        res = {r["criterion"]: r["status"]
               for r in t.context["verification"]["results"].values()}
        self.assertEqual("VERIFIED", res.get("entregável total.txt existe"), self.resumo(t))
        self.assertEqual(TaskState.INCOMPLETE, t.status, self.resumo(t))

    def test_criterio_de_calculo_nao_fica_verified_com_total_errado(self):
        # FALHA hoje (bugs 1 e 3): o critério DATA fica VERIFIED com 6
        # caminhos sem ninguém ter lido o total. Não é o gate que o diz (o
        # critério de domínio não entra no gate), mas é o que
        # `supports_learning` lê para reforçar conhecimento.
        t = self.corre(self.PEDIDO, [_escreve("total.txt", "999\n")], self.CSV)
        res = {r["criterion"]: r["status"]
               for r in t.context["verification"]["results"].values()}
        self.assertNotEqual("VERIFIED",
                            res.get("cálculo/validação de dados confirmado de forma independente"),
                            self.resumo(t))


if __name__ == "__main__":
    unittest.main()

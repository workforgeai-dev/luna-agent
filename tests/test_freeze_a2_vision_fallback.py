"""Freeze A2: fallback de visão PRIMARY (qwen3-vl:30b-a3b) -> SECONDARY
(qwen3-vl:8b), só dentro da capability VISION e só quando o modelo não serve.
Endpoint em baixo, pedido recusado ou resposta inválida falham honestamente."""
from __future__ import annotations

import io
import os
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

from agent import catalog, llm as llm_mod
from agent import runtime as rt_mod
from agent.catalog import ModelCatalog
from agent.config import AgentConfig
from agent.llm import LLM, LLMError
from agent.mediatools import _image_describe
from agent.contracts import Task, TaskState
from agent.tools import ToolContext

P30, P8 = "qwen3-vl:30b-a3b", "qwen3-vl:8b"
# PNG 1x1 válido
PNG = bytes.fromhex("89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
                    "0000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082")


def _http(code):
    return urllib.error.HTTPError("http://127.0.0.1:11434/v1/chat/completions", code,
                                  "x", {}, io.BytesIO(b"{}"))


class _Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.wd = Path(tmp.name)
        (self.wd / "foto.png").write_bytes(PNG)
        env = {k: v for k, v in os.environ.items()
               if k not in ("AI_MODEL_VISION", "AI_MODEL_CATALOG", "AI_LLM_ENDPOINT")}
        p = mock.patch.dict(os.environ, env, clear=True)
        p.start()
        self.addCleanup(p.stop)
        self.chamados: list[str] = []

    def instalados(self, *ids):
        p = mock.patch.object(catalog, "installed_for_routing", lambda cfg: list(ids))
        p.start()
        self.addCleanup(p.stop)

    def respostas(self, por_modelo: dict):
        """por_modelo[nome] = texto | LLMError | excepção a levantar."""
        def fake(llm, messages, task="general", **kw):
            assert task == "vision"
            nome = llm.model_for("vision")
            self.chamados.append(nome)
            r = por_modelo[nome]
            if isinstance(r, BaseException):
                raise r
            return r
        p = mock.patch.object(llm_mod.LLM, "complete", fake)
        p.start()
        self.addCleanup(p.stop)

    def descreve(self):
        ctx = ToolContext(self.wd, 30)
        ok, out, err = _image_describe({"path": "foto.png"}, ctx)
        return ok, out, err, [(e["kind"], e) for e in ctx.take_structured()]


class CadeiaDeVisao(_Base):
    def test_1_primario_disponivel_usa_30b(self):
        self.instalados(P30, P8)
        self.respostas({P30: "um gato"})
        ok, out, _, ev = self.descreve()
        self.assertTrue(ok)
        self.assertIn("um gato", out)
        self.assertEqual(self.chamados, [P30])
        self.assertEqual(ev[-1][1]["model"], P30)

    def test_2_primario_nao_instalado_usa_8b(self):
        self.instalados(P8, "qwen3.6:35b-a3b")
        self.respostas({P8: "um cão"})
        ok, out, _, ev = self.descreve()
        self.assertTrue(ok, out)
        self.assertEqual(self.chamados, [P8])
        self.assertEqual(ev[-1][1]["model"], P8)
        self.assertIn(f"{P30}: não instalado", ev[-1][1]["fallback"])

    def test_3_nenhum_de_visao_instalado_degrada_honestamente(self):
        # modelos de TEXTO instalados não entram na cadeia
        self.instalados("qwen3.6:35b-a3b", "cy4k:latest")
        self.respostas({})
        ok, out, err, _ = self.descreve()
        self.assertFalse(ok)
        self.assertEqual(self.chamados, [])
        self.assertIn("nenhum modelo de visão utilizável", err)

    def test_4_falhas_recuperaveis_passam_ao_8b(self):
        for erro in (LLMError("404", kind="missing", status=404),
                     LLMError("500", kind="server", status=500),
                     LLMError("t", kind="timeout"), TimeoutError("read")):
            with self.subTest(erro=repr(erro)):
                self.chamados.clear()
                self.instalados(P30, P8)
                self.respostas({P30: erro, P8: "texto lido"})
                ok, out, _, ev = self.descreve()
                self.assertTrue(ok, out)
                self.assertEqual(self.chamados, [P30, P8])
                self.assertEqual(ev[-1][1]["model"], P8)

    def test_4b_falhas_nao_recuperaveis_nao_mascaram(self):
        for erro in (LLMError("down", kind="unreachable"),
                     LLMError("400", kind="rejected", status=400),
                     LLMError("sem conteúdo", kind="invalid")):
            with self.subTest(kind=erro.kind):
                self.chamados.clear()
                self.instalados(P30, P8)
                self.respostas({P30: erro, P8: "nunca"})
                ok, _, err, _ = self.descreve()
                self.assertFalse(ok)
                self.assertEqual(self.chamados, [P30])
                self.assertIn(erro.kind, err)

    def test_4c_resposta_vazia_nao_faz_fallback(self):
        self.instalados(P30, P8)
        self.respostas({P30: "  ", P8: "nunca"})
        ok, _, err, _ = self.descreve()
        self.assertFalse(ok)
        self.assertEqual(self.chamados, [P30])
        self.assertIn("vazia", err)

    def test_ollama_sem_lista_tenta_pela_ordem_e_para_se_em_baixo(self):
        self.instalados()                         # [] = Ollama não respondeu
        self.respostas({P30: LLMError("down", kind="unreachable"), P8: "nunca"})
        ok, _, _, _ = self.descreve()
        self.assertFalse(ok)
        self.assertEqual(self.chamados, [P30])

    def test_cadeia_so_tem_modelos_vision(self):
        cat = ModelCatalog()
        for nome in cat.names_for("VISION"):
            m = next(x for x in cat.models if x["id"] == nome)
            self.assertIn("VISION", m["capabilities"])
            self.assertNotIn(m["status"], ("RETIRED", "EXPERIMENTAL"))
        self.assertEqual(cat.names_for("VISION")[:2], [P30, P8])


class ClassificacaoLLMError(unittest.TestCase):
    def _falha(self, exc):
        cfg = AgentConfig()
        with mock.patch.object(llm_mod.urllib.request, "urlopen", side_effect=exc):
            with self.assertRaises(LLMError) as cm:
                LLM(cfg).complete([{"role": "user", "content": "x"}], task="vision")
        return cm.exception

    def test_http_e_rede(self):
        self.assertEqual((self._falha(_http(404)).kind, self._falha(_http(404)).status),
                         ("missing", 404))
        self.assertEqual(self._falha(_http(500)).kind, "server")
        self.assertEqual(self._falha(_http(400)).kind, "rejected")
        self.assertEqual(self._falha(urllib.error.URLError(ConnectionRefusedError())).kind,
                         "unreachable")
        self.assertEqual(self._falha(urllib.error.URLError(TimeoutError())).kind, "timeout")
        # timeout de LEITURA sai de urlopen como TimeoutError NU (fora de URLError):
        # tem de ser classificado na mesma, não escapar do contrato .kind
        self.assertEqual(self._falha(TimeoutError("read timed out")).kind, "timeout")


class SemFalsoCompleted(_Base):
    def test_5_sem_visao_a_task_nao_conclui_com_resposta_textual(self):
        self.instalados("qwen3.6:35b-a3b")
        self.respostas({})
        cfg = AgentConfig(state_root=self.wd / "state")
        cfg.mcp_enabled = False
        cfg.rag_enabled = False
        cfg = cfg.ensure()
        seq = [{"thought": "ver", "tool": "image_describe", "args": {"path": "foto.png"}},
               {"done": True, "result": "A imagem mostra um gato laranja."}]
        with mock.patch.object(rt_mod, "make_plan", lambda llm, request, context: ["ver imagem"]), \
             mock.patch.object(rt_mod, "next_action",
                               lambda *a, **k: seq.pop(0) if seq else {"done": True, "result": "fim"}):
            runtime = rt_mod.AgentRuntime(cfg, lambda step, decision: True)
            runtime.progress = lambda *a, **k: None
            t = runtime.run(Task(request="descreve a imagem foto.png", working_directory=str(self.wd)))
        self.assertNotEqual(t.status, TaskState.COMPLETED, t.status)
        self.assertEqual(t.steps[0].tool, "image_describe")
        self.assertIs(t.steps[0].ok, False)

    def test_5b_entregavel_escrito_sem_visao_tambem_nao_conclui(self):
        """Com verificação a provar o ficheiro, o conteúdo sobre a imagem continua
        sem observação: o chão de percepção só tira."""
        self.instalados("qwen3.6:35b-a3b")
        self.respostas({})
        cfg = AgentConfig(state_root=self.wd / "state")
        cfg.mcp_enabled = False
        cfg.rag_enabled = False
        cfg = cfg.ensure()
        seq = [{"thought": "ver", "tool": "image_describe", "args": {"path": "foto.png"}},
               {"thought": "gravar", "tool": "write_file",
                "args": {"path": "descricao.txt", "content": "Um gato laranja.\n"}},
               {"done": True, "result": "Descrição gravada em descricao.txt."}]
        with mock.patch.object(rt_mod, "make_plan", lambda llm, request, context: ["ver", "gravar"]), \
             mock.patch.object(rt_mod, "next_action",
                               lambda *a, **k: seq.pop(0) if seq else {"done": True, "result": "fim"}):
            runtime = rt_mod.AgentRuntime(cfg, lambda step, decision: True)
            runtime.progress = lambda *a, **k: None
            t = runtime.run(Task(request="descreve a imagem foto.png e grava a descrição em descricao.txt",
                                 working_directory=str(self.wd)))
        self.assertNotEqual(t.status, TaskState.COMPLETED, t.status)

    def test_5c_falha_compensada_pela_mesma_modalidade_conclui(self):
        from agent.contracts import Step, StepStatus
        t = Task(request="descreve a imagem foto.png", working_directory=str(self.wd))
        falha = Step(1, "ver", tool="image_describe")
        falha.status, falha.ok = StepStatus.FAILED, False
        ok = Step(2, "ler", tool="image_ocr")
        ok.status, ok.ok = StepStatus.DONE, True
        audio = Step(3, "ouvir", tool="media_transcribe")
        audio.status, audio.ok = StepStatus.FAILED, False
        t.steps = [falha]
        self.assertTrue(rt_mod.AgentRuntime._percepcao_por_compensar(t))
        t.steps = [falha, ok]
        self.assertFalse(rt_mod.AgentRuntime._percepcao_por_compensar(t))
        t.steps = [falha, ok, audio]          # outra modalidade não compensa
        self.assertTrue(rt_mod.AgentRuntime._percepcao_por_compensar(t))
        t.steps = [ok, falha]                 # sucesso ANTES da falha não compensa
        self.assertTrue(rt_mod.AgentRuntime._percepcao_por_compensar(t))


if __name__ == "__main__":
    unittest.main()

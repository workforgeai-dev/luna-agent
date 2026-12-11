"""Testes da missão NEXT GENERATION (2026-09-18): superfícies code/content/
data/docs/research/ops, exec_class INTERACTIVE|BATCH|MEDIA, tools de media,
fila de background jobs, MODEL-CATALOG. Sem rede, sem LLM. stdlib/tempdirs.
"""
import json
import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from agent.routing import route, aliases, CAPABILITIES, CAPABILITY_ALIASES
from agent.broker import decide, exec_class_for

GEN, SEC = "qwen3.6:35b-a3b", "cy4k:latest"


def _plan(text, surface="ai", **kw):
    return decide(route(text), general=GEN, security=SEC, surface=surface, text=text, **kw)


# ---------------------------------------------------------------------------
# Router: capabilities novas + disambiguation (missão §2/§3/§4/§7)
# ---------------------------------------------------------------------------
class TestRouterNextGen(unittest.TestCase):
    def test_content_signals(self):
        for q in ("gera um vídeo de apresentação",
                  "cria uma imagem com o logótipo",
                  "transcreve o áudio desta reunião",
                  "gera um modelo 3D desta foto",
                  "faz text-to-speech deste texto",
                  "edita o vídeo e adiciona legendas"):
            self.assertEqual(route(q).intent, "CONTENT", q)

    def test_ops_signals(self):
        for q in ("o serviço systemd falhou no boot, diagnostica",
                  "lista os containers docker a correr",
                  "verifica as portas abertas em escuta",
                  "o disco está cheio, limpa os caches"):
            self.assertEqual(route(q).intent, "OPS", q)

    def test_site_is_coding(self):
        for q in ("cria um site portfólio", "faz uma landing page",
                  "cria uma aplicação web"):
            self.assertEqual(route(q).intent, "CODING", q)

    def test_excel_disambiguation(self):
        self.assertEqual(route("analisa este XLSX e produz conclusões").intent, "DATA")
        self.assertEqual(route("analisa o excel de vendas por região").intent, "DATA")
        self.assertEqual(route("formata esta planilha de custos").intent, "DOCS")
        self.assertEqual(route("cria um Excel com a formatação da fatura").intent, "DOCS")

    def test_aliases_resolve(self):
        self.assertEqual(aliases("WEB"), "CODING")
        self.assertEqual(aliases("LINUX"), "OPS")
        self.assertEqual(aliases("OFFICE"), "DOCS")
        self.assertEqual(aliases("DOCUMENTS"), "DOCS")
        self.assertEqual(aliases("DATA"), "DATA")       # identidade
        for legacy, new in CAPABILITY_ALIASES.items():
            self.assertIn(new, CAPABILITIES)

    def test_forced_alias(self):
        self.assertEqual(route("x", forced="web").intent, "CODING")
        self.assertEqual(route("x", forced="linux").intent, "OPS")
        with self.assertRaises(ValueError):
            route("x", forced="banana")

    def test_hybrid_chains_nextgen(self):
        # missão §11/§27: encadeamento automático, sem instrução manual
        r = route("analisa este PDF e pesquisa informação adicional")
        self.assertEqual(r.intent, "DOCS")
        self.assertIn("RESEARCH", r.capabilities)
        r2 = route("usa este relatório para criar um site e um vídeo")
        self.assertIn("CODING", r2.capabilities)
        self.assertIn("CONTENT", r2.capabilities)


# ---------------------------------------------------------------------------
# Broker: exec_class (missão §22)
# ---------------------------------------------------------------------------
class TestBrokerExecClass(unittest.TestCase):
    def test_media_class(self):
        self.assertEqual(_plan("gera um vídeo de apresentação").exec_class, "MEDIA")
        self.assertEqual(exec_class_for("GENERAL", "FAST", "content"), "MEDIA")

    def test_batch_class(self):
        self.assertEqual(_plan("pesquisa estado da arte sobre RAG e sintetiza").exec_class, "BATCH")

    def test_interactive_default(self):
        self.assertEqual(_plan("corrige o bug do calc.py").exec_class, "INTERACTIVE")
        self.assertEqual(exec_class_for("GENERAL", "FAST", "osint"), "INTERACTIVE")

    def test_plan_carries_exec_class(self):
        d = _plan("gera um vídeo").to_dict()
        self.assertIn("exec_class", d)
        self.assertEqual(d["exec_class"], "MEDIA")


# ---------------------------------------------------------------------------
# Media tools (missão §3/§16/§17)
# ---------------------------------------------------------------------------
def _has_faster_whisper() -> bool:
    venv = Path("/home/elromeu/ai/.venv/bin/python")
    if not venv.is_file():
        return False
    r = subprocess.run([str(venv), "-c", "import faster_whisper"],
                       capture_output=True, text=True)
    return r.returncode == 0


class TestMediaTools(unittest.TestCase):
    def setUp(self):
        from agent.tools import build_registry, ToolContext
        from agent.mediatools import register_media_tools
        self.reg = build_registry()
        register_media_tools(self.reg)
        self.td = tempfile.TemporaryDirectory()
        self.wd = Path(self.td.name)
        self.wav = self.wd / "teste.wav"
        subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi",
                        "-i", "sine=frequency=440:duration=2", str(self.wav)], check=True)
        self.ctx = ToolContext(self.wd, timeout=120)

    def tearDown(self):
        self.td.cleanup()

    def test_registered(self):
        for t in ("media_probe", "media_convert", "media_transcribe",
                  "media_frames", "image_describe"):
            self.assertIn(t, self.reg)

    def test_probe(self):
        ok, out, err = self.reg["media_probe"].run({"path": "teste.wav"}, self.ctx)
        self.assertTrue(ok, err)
        self.assertIn("container=wav", out)

    def test_convert_and_overwrite_guard(self):
        ok, out, err = self.reg["media_convert"].run({"path": "teste.wav", "out": "t.mp3"}, self.ctx)
        self.assertTrue(ok, err)
        self.assertTrue((self.wd / "t.mp3").is_file())
        ok, _, err = self.reg["media_convert"].run({"path": "teste.wav", "out": "t.mp3"}, self.ctx)
        self.assertFalse(ok)                      # sem overwrite: recusa (idempotência)
        self.assertIn("overwrite=1", err)

    def test_transcribe_real_or_graceful(self):
        """Com faster-whisper instalado: transcrição REAL e sem alucinação (tom puro
        não gera texto). Sem o pacote: erro CLARO. Nunca crash, nunca invenção."""
        ok, out, err = self.reg["media_transcribe"].run({"path": "teste.wav", "model": "tiny"}, self.ctx)
        if _has_faster_whisper():
            self.assertTrue(ok, err)
            self.assertIn("duração=", out)
            self.assertIn("segmentos=0", out)     # sine 440Hz não é fala: 0 segmentos
        else:
            self.assertFalse(ok)
            self.assertTrue("faster-whisper" in err or "venv" in err, err)

    def test_frames_and_escape(self):
        """media_frames: amostragem determinística dentro do workspace."""
        mp4 = self.wd / "v.mp4"
        subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi",
                        "-i", "color=c=blue:s=160x120:d=3", "-r", "5", "-pix_fmt",
                        "yuv420p", str(mp4)], check=True)
        ok, out, err = self.reg["media_frames"].run({"path": "v.mp4", "n": "3"}, self.ctx)
        self.assertTrue(ok, err)
        for i in (1, 2, 3):
            self.assertTrue((self.wd / "frames" / f"frame_{i:02d}.png").is_file())
        ok, _, err = self.reg["media_frames"].run({"path": "v.mp4", "n": "3"}, self.ctx)
        self.assertFalse(ok)                       # sem overwrite: não sobrescreve
        self.assertIn("overwrite=1", err)
        ok, _, err = self.reg["media_frames"].run({"path": "v.mp4", "n": "99"}, self.ctx)
        self.assertFalse(ok)
        ok, _, err = self.reg["media_frames"].run({"path": "v.mp4", "outdir": "/tmp/fuga"}, self.ctx)
        self.assertFalse(ok)
        self.assertIn("fora do projeto", err)

    def test_image_describe_guards(self):
        """image_describe valida extensão, existência e workspace ANTES de chamar o
        modelo (sem LLM não há falso positivo nestes casos)."""
        for args, frag in (({"path": "teste.wav"}, "não suportada"),
                           ({"path": "../fora.png"}, "fora do projeto"),
                           ({"path": "inexistente.png"}, "não é ficheiro")):
            ok, _, err = self.reg["image_describe"].run(args, self.ctx)
            self.assertFalse(ok)
            self.assertIn(frag, err)

    def test_workspace_escape_blocked(self):
        for tool, args in (("media_convert", {"path": "teste.wav", "out": "/etc/x.mp3"}),
                           ("media_probe", {"path": "../fora.wav"}),
                           ("media_transcribe", {"path": "../../etc/passwd"})):
            ok, _, err = self.reg[tool].run(args, self.ctx)
            self.assertFalse(ok, tool)
            self.assertIn("fora do projeto", err)

    def test_bad_format_blocked(self):
        ok, _, err = self.reg["media_convert"].run({"path": "teste.wav", "out": "x.exe"}, self.ctx)
        self.assertFalse(ok)
        self.assertIn("não suportado", err)

    def test_risks(self):
        from agent.tools import effective_risk
        self.assertEqual(effective_risk(self.reg["media_probe"], {}).value, "READ_ONLY")
        self.assertEqual(effective_risk(self.reg["image_describe"], {}).value, "READ_ONLY")
        self.assertEqual(effective_risk(self.reg["media_frames"], {}).value, "SAFE_WRITE")
        self.assertEqual(effective_risk(self.reg["media_convert"], {}).value, "SAFE_WRITE")
        # transcrever não escreve nada no workspace: READ_ONLY, sem fricção
        self.assertEqual(effective_risk(self.reg["media_transcribe"], {}).value, "READ_ONLY")


# ---------------------------------------------------------------------------
# Fila de background jobs (missão §23/§24) — sobre o TaskManager, sem duplicar
# ---------------------------------------------------------------------------
class TestJobs(unittest.TestCase):
    def setUp(self):
        from agent.config import AgentConfig
        from agent.jobs import JobManager
        self.td = tempfile.TemporaryDirectory()
        self.cfg = AgentConfig(state_root=Path(self.td.name) / "state")
        self.cfg.rag_enabled = False
        self.jm = JobManager(self.cfg)
        self.ws = Path(self.td.name) / "workspace"
        self.ws.mkdir()

    def tearDown(self):
        self.td.cleanup()

    def _mk_job(self, text="gera um vídeo longo"):
        return self.jm.tm.create(text, working_directory=self.ws,
                                 context={"surface": "content", "job": 1})

    def test_job_metadata_distinguishes(self):
        j = self._mk_job()
        self.jm.tm.create("task normal", working_directory=self.ws)
        ids = [t.id for t in self.jm.list()]
        self.assertIn(j.id, ids)
        self.assertEqual(len(ids), 1)             # só jobs, não tasks normais

    def test_show_progress_and_cancel(self):
        j = self._mk_job()
        s = self.jm.show(j.id)
        self.assertEqual(s["status"], "QUEUED")
        self.assertIn("0/", s["progress"])
        self.assertEqual(self.jm.cancel(j.id).status.value, "CANCELLED")
        self.assertEqual(self.jm.show(j.id)["status"], "CANCELLED")

    def test_pause_resume_cycle(self):
        """§21: pause -> resume. O resume relança o worker e o worker entra pelo
        TaskManager.resume() (sinal de pausa limpo, confirmação revalidada)."""
        import agent.runtime as rt_mod
        j = self._mk_job("tarefa pausável")
        self.assertEqual(self.jm.pause(j.id).status.value, "PAUSED")
        lancados = []
        with mock.patch.object(type(self.jm), "_spawn_worker",
                               lambda self_, tid, env=None: lancados.append(tid)):
            t = self.jm.resume(j.id)
        self.assertEqual(lancados, [j.id])             # worker relançado
        self.assertEqual(t.status.value, "PAUSED")     # só o worker transita
        # worker: PAUSED entra pelo resume do TaskManager e conclui
        actions = iter([{"thought": "fim", "done": True, "result": "retomado"}])
        orig = (rt_mod.make_plan, rt_mod.next_action)
        rt_mod.make_plan = lambda llm, request, context: ["passo"]
        rt_mod.next_action = lambda llm, request, plan, registry, history, **kw: next(actions)
        try:
            self.assertEqual(self.jm.run_worker(j.id), 0)
        finally:
            rt_mod.make_plan, rt_mod.next_action = orig
        self.assertEqual(self.jm.tm.get(j.id).status.value, "COMPLETED")

    def test_resume_ignores_non_paused(self):
        j = self._mk_job()
        self.jm.cancel(j.id)
        lancados = []
        with mock.patch.object(type(self.jm), "_spawn_worker",
                               lambda self_, tid, env=None: lancados.append(tid)):
            self.jm.resume(j.id)
        self.assertEqual(lancados, [])                 # job terminal não se retoma

    def test_only_one_worker_per_job(self):
        """Dois `ai job resume` seguidos não podem pôr dois runtimes na mesma task
        (efeitos laterais duplicados). Lock com PID, reclamável se o dono morreu."""
        import threading
        import agent.runtime as rt_mod
        from agent.jobs import _acquire_worker_lock
        j = self._mk_job("tarefa concorrente")
        execucoes = []
        entrou = threading.Event()
        libertar = threading.Event()

        def acao(llm, request, plan, registry, history, **kw):
            execucoes.append(1)
            entrou.set()                    # o primeiro worker está DENTRO da task
            libertar.wait(timeout=5)        # e fica lá enquanto o segundo tenta
            return {"thought": "fim", "done": True, "result": "ok"}

        orig = (rt_mod.make_plan, rt_mod.next_action)
        rt_mod.make_plan = lambda llm, request, context: ["passo"]
        rt_mod.next_action = acao
        try:
            t1 = threading.Thread(target=lambda: self.jm.run_worker(j.id))
            t1.start()
            self.assertTrue(entrou.wait(timeout=10), "o primeiro worker não arrancou")
            # segundo worker COM o primeiro ainda a correr: tem de desistir já
            self.assertEqual(self.jm.run_worker(j.id), 0)
            libertar.set()
            t1.join(timeout=10)
        finally:
            libertar.set()
            rt_mod.make_plan, rt_mod.next_action = orig
        self.assertEqual(len(execucoes), 1)                       # só um worker executou
        self.assertFalse((self.cfg.tasks_dir / f"{j.id}.worker").exists())   # lock libertado
        orfao = self.cfg.tasks_dir / "orfao.worker"
        orfao.write_text("999999")                                # PID inexistente
        self.assertTrue(_acquire_worker_lock(orfao))              # não prende o job para sempre

    def test_approval_is_single_use_and_scoped(self):
        """`ai job approve` aprova UMA acção: a que o dono viu. O passo seguinte
        volta a exigir confirmação em vez de herdar carta-branca."""
        import agent.runtime as rt_mod
        from agent.runtime import AgentRuntime
        j = self._mk_job("tarefa com confirmação")
        wd = Path(self.td.name).resolve()
        pend_args = {"path": "alvo.txt"}
        j.pending_confirmation = {"n": 1, "tool": "delete", "args": pend_args,
                                  "risk": "DESTRUCTIVE", "reason": "apagar",
                                  "fingerprint": AgentRuntime._confirm_fingerprint(
                                      wd, "delete", pend_args)}
        j.status = j.status.__class__("WAITING_CONFIRMATION")
        j.working_directory = str(wd)
        self.jm.tm.store.save(j)
        pedidos = []

        def acao(llm, request, plan, registry, history, **kw):
            pedidos.append(1)                                     # outra acção destrutiva
            return {"thought": "limpar", "tool": "run",
                    "args": {"command": "rm -rf /tmp/naoexiste-teste"}}

        orig = (rt_mod.make_plan, rt_mod.next_action)
        rt_mod.make_plan = lambda llm, request, context: ["passo"]
        rt_mod.next_action = acao
        os.environ["AI_JOB_APPROVE"] = "1"
        try:
            self.jm.run_worker(j.id)
        finally:
            rt_mod.make_plan, rt_mod.next_action = orig
            os.environ.pop("AI_JOB_APPROVE", None)
        self.assertTrue(pedidos, "o worker nem chegou a pedir a acção: teste inútil")
        t = self.jm.tm.get(j.id)
        self.assertEqual(t.status.value, "WAITING_CONFIRMATION")  # não executou às cegas
        executados = [s for s in t.steps if s.status.value == "DONE"]
        self.assertEqual(executados, [])

    def test_approve_flag_not_inherited(self):
        """A flag de aprovação não pode viajar no ambiente para o que o job lança."""
        os.environ["AI_JOB_APPROVE"] = "1"
        try:
            with mock.patch.object(type(self.jm), "_spawn_worker", lambda self_, tid, env=None: None):
                self.jm.submit("tarefa", working_directory=self.ws, surface="content")
            capturado = {}

            def fake_popen(cmd, env=None, **kw):
                capturado.update(env or {})
                raise OSError("não lançar de verdade")

            with mock.patch("subprocess.Popen", fake_popen):
                self.jm._spawn_worker_env("x", {})
            self.assertNotIn("AI_JOB_APPROVE", capturado)
        finally:
            os.environ.pop("AI_JOB_APPROVE", None)

    def test_worker_survives_missing_task(self):
        self.assertEqual(self.jm.run_worker("naoexiste123"), 1)

    def test_worker_runs_frozen_runtime(self):
        """O worker reutiliza o AgentRuntime (LLM com stub, como nos testes
        existentes do broker): job termina COMPLETED sem lógica duplicada."""
        import agent.runtime as rt_mod
        from agent.jobs import JobManager as JM
        actions = iter([{"thought": "fim", "done": True, "result": "ok"}])
        orig = (rt_mod.make_plan, rt_mod.next_action)
        rt_mod.make_plan = lambda llm, request, context: ["passo único"]
        rt_mod.next_action = lambda llm, request, plan, registry, history, **kw: next(actions)
        try:
            j = self._mk_job("tarefa simples de job")
            with mock.patch.object(JM, "_spawn_worker", lambda self_, tid: None):
                pass
            rc = self.jm.run_worker(j.id)
            self.assertEqual(rc, 0)
            t = self.jm.tm.get(j.id)
            self.assertEqual(t.status.value, "COMPLETED")
            self.assertEqual(t.result, "ok")
        finally:
            rt_mod.make_plan, rt_mod.next_action = orig

    def test_submit_defers_execution(self):
        """submit cria o job e NÃO corre inline (worker desanexado)."""
        with mock.patch.object(type(self.jm), "_spawn_worker", lambda self_, tid, env=None: None):
            t = self.jm.submit("gera vídeo", working_directory=self.ws, surface="content")
        self.assertEqual(t.status.value, "QUEUED")     # devolve já; chat livre
        self.assertEqual(t.context.get("surface"), "content")
        self.assertEqual(t.context.get("job"), 1)

    def test_cli_list(self):
        from agent.jobs import main
        with mock.patch.dict(os.environ, {"AI_STATE": str(Path(self.td.name) / "state")}):
            self.assertEqual(main(["list"]), 0)


# ---------------------------------------------------------------------------
# MODEL CATALOG (missão §21/§38)
# ---------------------------------------------------------------------------
class TestCatalog(unittest.TestCase):
    def test_real_catalog_loads(self):
        from agent.catalog import ModelCatalog
        cat = ModelCatalog()                      # MODEL-CATALOG.json do repo
        self.assertTrue(cat.models)
        self.assertEqual(cat.model_name_for("GENERAL"), "qwen4:35b-a3b")
        self.assertEqual(cat.model_name_for("SECURITY"), "cy4k:latest")

    def test_experimental_gate(self):
        # CONTENT-TTS (piper) é o veículo desde a M23.2: CONTENT-VIDEO deixou de
        # ser EXPERIMENTAL e passou a RETIRED com a retirada da geração de media,
        # e RETIRED nunca é servido — nem com allow_experimental. A propriedade
        # testada é a mesma de sempre: EXPERIMENTAL só sai com a flag explícita.
        from agent.catalog import ModelCatalog
        cat = ModelCatalog()
        self.assertIsNone(cat.model_name_for("CONTENT-TTS"))         # EXPERIMENTAL não serve
        m = cat.for_capability("CONTENT-TTS", allow_experimental=True)
        self.assertIsNotNone(m)
        self.assertEqual(m["status"], "EXPERIMENTAL")

    def test_retired_generation_never_served_even_with_flag(self):
        # M23.2: RETIRED é mais forte que EXPERIMENTAL — a flag de escape não o
        # ressuscita. É isto que impede o catálogo de reactivar geração sozinho.
        from agent.catalog import ModelCatalog
        cat = ModelCatalog()
        for cap in ("CONTENT-IMAGE", "CONTENT-VIDEO", "IMAGE-EDIT"):
            self.assertIsNone(cat.model_name_for(cap), f"cap={cap}")
            self.assertIsNone(cat.for_capability(cap, allow_experimental=True), f"cap={cap}")

    def test_corrupt_catalog_degrades(self):
        from agent.catalog import ModelCatalog
        with tempfile.TemporaryDirectory() as td:
            p = Path(td, "cat.json")
            p.write_text("{quebrado")
            self.assertEqual(ModelCatalog(p).models, [])

    def test_missing_fields_rejected(self):
        from agent.catalog import ModelCatalog
        with tempfile.TemporaryDirectory() as td:
            p = Path(td, "cat.json")
            p.write_text(json.dumps({"version": 1, "models": [
                {"id": "x", "status": "PRIMARY"}]}))       # faltam campos
            self.assertEqual(ModelCatalog(p).models, [])

    def test_matrix_shape(self):
        from agent.catalog import ModelCatalog
        row = ModelCatalog().to_matrix()[0]
        for k in ("capability", "model", "node", "quant", "latency", "memory_gb",
                  "quality", "use", "status", "source"):
            self.assertIn(k, row)

    # -- fecho de dívida técnica (verifier 2026-09-18, Finding 2): CONTENT vs
    # CONTENT-STT/IMAGE/VIDEO/TTS/3D. Nenhum fallback silencioso para "CONTENT". --
    def test_content_kind_resolves_stt_to_real_model(self):
        from agent.catalog import ModelCatalog
        self.assertEqual(ModelCatalog().model_name_for_content("stt"), "faster-whisper")

    def test_content_kind_experimental_returns_none_not_wrong_guess(self):
        # tts/3d são EXPERIMENTAL (sem backend) e image/video são RETIRED desde
        # a M23.2 -- None é o estado honesto nos dois casos, não um bug a esconder.
        from agent.catalog import ModelCatalog
        cat = ModelCatalog()
        for kind in ("image", "video", "tts", "3d"):
            self.assertIsNone(cat.model_name_for_content(kind), f"kind={kind}")

    def test_content_kind_unknown_raises_not_silent(self):
        from agent.catalog import ModelCatalog
        with self.assertRaises(ValueError):
            ModelCatalog().model_name_for_content("holograma")

    def test_no_bare_content_capability_in_real_catalog(self):
        # regressão: "CONTENT" nu nunca é uma capability válida de um modelo --
        # se voltar a aparecer, o slot media do model_overrides_from_catalog
        # (agora removido) fazia sentido de novo por engano.
        from agent.catalog import ModelCatalog
        for m in ModelCatalog().models:
            caps_upper = [c.upper() for c in m["capabilities"]]
            self.assertNotIn("CONTENT", caps_upper, f"{m['id']} tem capability CONTENT nua")

    # -- fecho de dívida técnica (Finding 1): catalog -> broker realmente ligado. --
    def _env_sem_overrides_de_modelo(self):
        env = dict(os.environ)
        env.pop("AI_MODEL_GENERAL", None)
        env.pop("AI_MODEL_SECURITY", None)
        return env

    def test_model_overrides_from_catalog_matches_real_primaries(self):
        from agent.catalog import model_overrides_from_catalog
        from agent.config import AgentConfig
        with tempfile.TemporaryDirectory() as td, \
                mock.patch.dict(os.environ, self._env_sem_overrides_de_modelo(), clear=True):
            cfg = AgentConfig(state_root=Path(td) / "state")
            overrides = model_overrides_from_catalog(cfg)
        # 2026-12-11: qwen4:35b-a3b é o PRIMARY GENERAL deste host (live strict
        # 2026-12-09 + bench host 2026-12-11); qwen3.6 não está instalado.
        self.assertEqual(overrides.get("general"), "qwen4:35b-a3b")
        self.assertEqual(overrides.get("security"), "cy4k:latest")
        self.assertNotIn("media", overrides)  # CONTENT não é um slot único (Finding 2)

    def test_resolve_models_applies_catalog_overrides(self):
        from agent.catalog import resolve_models
        from agent.config import AgentConfig
        with tempfile.TemporaryDirectory() as td, \
                mock.patch.dict(os.environ, self._env_sem_overrides_de_modelo(), clear=True):
            cfg = AgentConfig(state_root=Path(td) / "state")
            general_m, security_m = resolve_models(cfg)
        self.assertEqual(general_m, "qwen4:35b-a3b")
        self.assertEqual(security_m, "cy4k:latest")


# ---------------------------------------------------------------------------
# Superfícies (missão §10: superfícies, não sistemas) — bin/ existe e despacha
# ---------------------------------------------------------------------------
class TestSurfaces(unittest.TestCase):
    SURFACES = {"code": "coding", "content": "content", "data": "data",
                "docs": "docs", "research": "research", "ops": "ops"}

    def test_surface_binaries_exist(self):
        base = Path(__file__).resolve().parent.parent / "bin"
        for s in self.SURFACES:
            p = base / s
            self.assertTrue(p.is_symlink() or p.is_file(), s)
            self.assertTrue(os.access(p, os.X_OK), s)

    def test_template_maps_all_surfaces(self):
        import re
        tpl = (Path(__file__).resolve().parent.parent / "bin" / "_surface.sh").read_text()
        for s in self.SURFACES:
            self.assertTrue(re.search(rf"\b{s}\)\s+CAP={self.SURFACES[s]}", tpl), s)

    def test_forced_route_per_surface(self):
        for s, cap in self.SURFACES.items():
            self.assertEqual(route("qualquer coisa", forced=cap).intent, cap.upper())

    def test_ai_still_auto_routes(self):
        # `ai` sem --cap continua a descobrir sozinho (missão §43)
        self.assertEqual(route("gera um vídeo").intent, "CONTENT")
        self.assertEqual(route("analisa este CSV").intent, "DATA")


if __name__ == "__main__":
    unittest.main(verbosity=2)

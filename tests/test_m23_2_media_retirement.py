"""M23.2 — a retirada da geração de media como INVARIANTE, não como ausência.

Apagar código prova que ele não está lá hoje. Estes testes provam que não volta
sozinho: que o registo de tools não tem gerador, que nenhum caminho do runtime
abre SSH, que as variáveis de ambiente da era M22/M23 (AI_REMOTE_EXECUTION e
companhia) deixaram de ter efeito, e que o catálogo não serve modelos de geração
nem com a flag de escape. O complemento obrigatório é a outra metade: a VISÃO
continua registada e funcional — retirar `prompt -> imagem` nunca podia custar
`imagem -> inteligência`.

Implementação histórica: commit 518a00c + archive/legacy-media-generation/.
Racional completo: docs/LUNA-MEDIA-GENERATION-RETIREMENT.md.
"""
from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from agent.config import AgentConfig
from agent.runtime import AgentRuntime

REPO = Path(__file__).resolve().parent.parent
# env vars da era do Remote Worker Plane: definidas hoje não podem fazer nada.
RETIRED_ENV = ("AI_REMOTE_EXECUTION", "AI_REMOTE_WORKER_REGISTRY",
               "AI_REMOTE_CONNECT_TIMEOUT", "AI_REMOTE_DISPATCH_TIMEOUT",
               "AI_REMOTE_LEDGER", "AI_REMOTE_GC_MAX_AGE_S",
               "AI_REMOTE_CANCEL_GRACE_S", "AI_MODEL_MEDIA")
GENERATION_TOOLS = ("image_generate", "video_generate", "image_edit")


def _runtime(**env) -> AgentRuntime:
    with mock.patch.dict(os.environ, env, clear=False):
        return AgentRuntime(AgentConfig(), lambda *a, **k: True)


class TestNoGenerationTool(unittest.TestCase):
    """1. nenhuma tool de geração existe no registo normal."""

    def test_registry_has_no_generation_tool(self):
        reg = _runtime().local_registry
        for name in GENERATION_TOOLS:
            self.assertNotIn(name, reg)

    def test_registry_has_no_tool_that_generates_media(self):
        # rede de segurança para um nome futuro que não esteja em GENERATION_TOOLS:
        # nenhuma descrição de tool registada pode prometer CRIAR media.
        reg = _runtime().local_registry
        for name, spec in reg.items():
            d = spec.description.lower()
            self.assertFalse(("gera uma imagem" in d) or ("gera um vídeo" in d)
                             or ("stable diffusion" in d) or ("sd.cpp" in d),
                             f"tool {name!r} descreve geração de media: {spec.description[:120]!r}")

    def test_retired_env_cannot_resurrect_the_tool(self):
        # 6. configuração estagnada não reactiva a funcionalidade: mesmo com
        # TODAS as variáveis da era M22/M23 postas a valores "ligados".
        env = {k: "1" for k in RETIRED_ENV}
        env["AI_REMOTE_WORKER_REGISTRY"] = str(REPO / "archive" / "legacy-media-generation"
                                               / "remote_workers" / "registry.json")
        reg = _runtime(**env).local_registry
        for name in GENERATION_TOOLS:
            self.assertNotIn(name, reg)

    def test_retired_config_fields_are_gone_not_deprecated(self):
        cfg = AgentConfig()
        for attr in ("remote_execution_enabled", "remote_worker_registry_path",
                     "remote_connect_timeout", "remote_dispatch_timeout",
                     "remote_ledger_path", "remote_gc_max_age_s",
                     "remote_cancel_grace_s", "model_media"):
            self.assertFalse(hasattr(cfg, attr),
                             f"AgentConfig ainda expõe {attr!r} — flag morta é o caminho de volta")


class TestNoRemoteWorkerPlane(unittest.TestCase):
    """2/3. o worker remoto não é invocado e nenhum SSH é tentado."""

    def test_remote_worker_modules_are_not_importable(self):
        for mod in ("agent.remote_worker", "agent.remote_media_tools"):
            with self.assertRaises(ImportError, msg=f"{mod} ainda é importável"):
                __import__(mod)

    def test_active_agent_package_has_no_reference_to_the_retired_plane(self):
        # o archive/ está fora do pacote activo de propósito: grep ao agent/.
        hits = subprocess.run(
            ["grep", "-rlE", "--include=*.py",
             r"remote_worker|remote_media_tools|image_generate|sd\.cpp",
             str(REPO / "agent")],
            capture_output=True, text=True).stdout.split()
        self.assertEqual(hits, [], f"agent/ ainda refere o plano retirado: {hits}")

    def test_building_the_runtime_and_planning_never_spawns_ssh(self):
        # 3. prova de comportamento, não de texto: construir o runtime e planear
        # um pedido de media com subprocess espiado — zero ssh/scp/sftp. Antes da
        # M23.2 este caminho podia abrir SSH (health+compliance do worker) só
        # para decidir a LABEL de placement, ainda antes de qualquer dispatch.
        from agent.broker import decide
        from agent.routing import route
        seen: list[str] = []

        def _spy(cmd, *a, **k):
            argv0 = cmd[0] if isinstance(cmd, (list, tuple)) and cmd else str(cmd)
            seen.append(os.path.basename(str(argv0)))
            raise AssertionError(f"subprocess inesperado no caminho de planeamento: {argv0!r}")

        with mock.patch("subprocess.run", side_effect=_spy), \
             mock.patch("subprocess.Popen", side_effect=_spy):
            rt = _runtime(**{k: "1" for k in RETIRED_ENV})
            self.assertNotIn("image_generate", rt.local_registry)
            decide(route("gera uma imagem de um gato"), general="g", security="s",
                   surface="content", text="gera uma imagem de um gato")
        self.assertEqual(seen, [], f"caminho de planeamento tocou em subprocessos: {seen}")


class TestBrokerHasNoDeadGenerationPath(unittest.TestCase):
    """10. o broker não encaminha para uma capacidade morta."""

    def test_content_is_local_not_remote_candidate(self):
        from agent.broker import decide
        from agent.routing import route
        for txt in ("gera um vídeo de apresentação", "escreve um guião para o episódio"):
            p = decide(route(txt), general="g", security="s", surface="content", text=txt)
            self.assertEqual(p.placement, "LOCAL", f"{txt!r} -> {p.placement}")

    def test_exec_class_media_survives_for_real_media_work(self):
        # MEDIA continua a existir: transcodificar/transcrever é job longo. O
        # que morreu foi a geração, não a classe de execução.
        from agent.broker import exec_class_for
        self.assertEqual(exec_class_for("CONTENT", "FAST", "content"), "MEDIA")

    def test_remote_effective_placement_is_gone(self):
        import agent.broker as b
        self.assertFalse(hasattr(b, "remote_effective_placement"))

    def test_no_plan_is_ever_promoted_to_remote(self):
        from agent.broker import decide
        from agent.routing import route
        for txt in ("gera uma imagem de um gato", "analisa esta imagem",
                    "pesquisa exaustiva sobre o tema X com cross-check"):
            p = decide(route(txt), general="g", security="s", text=txt)
            self.assertNotEqual(p.placement, "REMOTE", f"{txt!r} -> REMOTE")


class TestNoGenerationModelIsLoaded(unittest.TestCase):
    """4. nenhum modelo de geração entra no caminho de selecção."""

    def test_catalog_never_serves_generation_capabilities(self):
        from agent.catalog import ModelCatalog
        cat = ModelCatalog()
        for cap in ("CONTENT-IMAGE", "CONTENT-VIDEO", "IMAGE-EDIT"):
            self.assertIsNone(cat.model_name_for(cap))
            self.assertIsNone(cat.for_capability(cap, allow_experimental=True))

    def test_catalog_experimental_escape_flag_does_not_help_either(self):
        from agent.catalog import ModelCatalog
        with mock.patch.dict(os.environ, {"AI_CATALOG_ALLOW_EXPERIMENTAL": "1"}):
            cat = ModelCatalog()
            self.assertIsNone(cat.model_name_for_content("image"))
            self.assertIsNone(cat.model_name_for_content("video"))

    def test_model_for_has_no_media_slot(self):
        import inspect

        from agent.broker import decide, model_for
        self.assertNotIn("media", inspect.signature(model_for).parameters)
        self.assertNotIn("media", inspect.signature(decide).parameters)


class TestVisionSurvives(unittest.TestCase):
    """8/9. o outro lado do invariante: LUNA continua a VER."""

    def test_perception_tools_still_registered(self):
        reg = _runtime().local_registry
        for name in ("image_describe", "media_probe", "media_convert",
                     "media_transcribe", "media_frames"):
            self.assertIn(name, reg, f"tool de percepção {name!r} desapareceu")

    def test_vision_model_still_primary_in_catalog(self):
        from agent.catalog import ModelCatalog
        self.assertEqual(ModelCatalog().model_name_for("VISION"), "qwen3-vl:30b-a3b")

    def test_stt_backend_still_served(self):
        from agent.catalog import ModelCatalog
        self.assertEqual(ModelCatalog().model_name_for_content("stt"), "faster-whisper")

    def test_vision_routing_still_reaches_vision(self):
        from agent.routing import route
        r = route("analisa esta imagem e lê o texto do screenshot")
        self.assertIn("VISION", [r.intent] + list(r.capabilities))

    def test_perception_pipeline_is_local_only(self):
        # a visão que fica não pode ter herdado o caminho remoto: as tools de
        # percepção correm ffmpeg/whisper/modelo local, nunca um worker SSH.
        from agent import mediatools
        src = Path(mediatools.__file__).read_text().lower()
        for token in ("ssh", "scp ", "um790", "remote_worker"):
            self.assertNotIn(token, src, f"mediatools refere {token!r}")


if __name__ == "__main__":
    unittest.main()

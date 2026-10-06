"""Freeze A3: filtro determinístico do registry por capability da rota. O LLM
só vê tools universais (core, MCP sem metadata) e as que declaram uma
capability da rota; a PolicyEngine continua a decidir por passo, intacta."""
from __future__ import annotations

import unittest

from agent.contracts import Autonomy, RiskLevel
from agent.mediatools import register_media_tools
from agent.modality import required_modalities
from agent.routing import route
from agent.sectools import register_sectools
from agent.tools import ToolSpec, build_registry, select_tools

CORE = {"read_file", "list_dir", "grep", "find_files", "run",
        "write_file", "delete", "sql_validate", "doc_read", "data_query",
        "doc_write", "sheet_write"}
MEDIA = {"media_probe", "media_convert", "media_transcribe",
         "media_frames", "image_describe", "image_ocr"}


def _registry_completo():
    r = build_registry()
    register_media_tools(r)
    register_sectools(r)
    return r


def _sel(registry, pedido):
    rt = route(pedido)
    sel, omit = select_tools(registry, rt.capabilities or [rt.intent],
                             modalities=required_modalities(pedido))
    return set(sel), set(omit), rt


class FiltroDeterministico(unittest.TestCase):
    def setUp(self):
        self.reg = _registry_completo()
        self.sect = set(register_sectools({}))

    def test_core_e_universal_em_qualquer_rota(self):
        for pedido in ("qual é a capital de Portugal?", "corrige o bug em app.py",
                       "faz um scan de portas a 10.0.0.5", "descreve a imagem foto.png"):
            with self.subTest(pedido=pedido):
                sel, _, _ = _sel(self.reg, pedido)
                self.assertTrue(CORE <= sel, f"core em falta: {CORE - sel}")

    def test_pedido_simples_conjunto_pequeno(self):
        sel, omit, _ = _sel(self.reg, "qual é a capital de Portugal?")
        self.assertEqual(sel, CORE)
        self.assertTrue(MEDIA <= omit and self.sect <= omit)

    def test_coding_nao_traz_media_nem_security(self):
        sel, omit, rt = _sel(self.reg, "corrige o off-by-one no loop de app.py")
        self.assertEqual(rt.intent, "CODING")
        self.assertEqual(sel, CORE)
        self.assertTrue(MEDIA <= omit and self.sect <= omit)

    def test_security_traz_sectools_e_nao_media(self):
        sel, omit, rt = _sel(self.reg, "verifica vulnerabilidades no servidor 10.0.0.5")
        self.assertIn("SECURITY", rt.capabilities)
        self.assertTrue(self.sect <= sel, f"sectools em falta: {self.sect - sel}")
        self.assertTrue(MEDIA <= omit)
        self.assertTrue(CORE <= sel)

    def test_osint_traz_sectools(self):
        sel, _, rt = _sel(self.reg, "faz whois de example.com e descobre subdomínios")
        self.assertEqual(rt.intent, "OSINT")
        self.assertTrue(self.sect <= sel)

    def test_vision_traz_media_e_nao_sectools(self):
        sel, omit, rt = _sel(self.reg, "descreve a imagem foto.png")
        self.assertEqual(rt.intent, "VISION")
        self.assertTrue(MEDIA <= sel)
        self.assertTrue(self.sect <= omit)

    def test_modalidade_do_ficheiro_traz_media_em_rota_generica(self):
        """«o que diz foto.png?» é GENERAL, mas a extensão exige visão."""
        sel, _, rt = _sel(self.reg, "o que contém o anexo x.png?")
        self.assertEqual(rt.intent, "GENERAL")
        self.assertTrue(MEDIA <= sel)

    def test_audio_mencionado_traz_media(self):
        sel, _, _ = _sel(self.reg, "transcreve o áudio reuniao.mp3")
        self.assertIn("media_transcribe", sel)

    def test_fallback_seguro_sem_capability(self):
        """Uma tool sem capabilities é sempre incluída (fail-safe)."""
        reg = {"minha_tool": ToolSpec("minha_tool", "x", RiskLevel.READ_ONLY, True,
                                      lambda a, c: (True, "", ""))}
        sel, omit = select_tools(reg, ["SECURITY"])
        self.assertEqual((set(sel), omit), ({"minha_tool"}, []))

    def test_mede_before_after(self):
        antes = len(self.reg)
        sel, omit, _ = _sel(self.reg, "qual é a capital de Portugal?")
        self.assertEqual(antes, len(sel) + len(omit))
        self.assertLess(len(sel), antes)

    def test_registry_de_origem_intacto(self):
        antes = set(self.reg)
        select_tools(self.reg, ["GENERAL"])
        self.assertEqual(set(self.reg), antes)

    def test_toda_a_sectool_declara_capability(self):
        r = {}
        register_sectools(r)
        for n in self.sect:
            self.assertIn("SECURITY", r[n].capabilities)


class PolicyContinuaAValer(unittest.TestCase):
    def test_filtrar_nao_altera_a_policy(self):
        """O filtro é sobre o que o LLM VÊ; a PolicyEngine nega na mesma."""
        from agent.policy import PolicyEngine
        reg = _registry_completo()
        sel, _ = select_tools(reg, ["OPS"])
        self.assertIn("delete", sel)          # core, sempre visível
        pol = PolicyEngine(allow_external=False)
        d = pol.decide(reg["delete"], {"path": "/etc/passwd"}, Autonomy.STANDARD, wd=None)
        self.assertNotEqual(getattr(d, "decision", d), "ALLOW")


if __name__ == "__main__":
    unittest.main()

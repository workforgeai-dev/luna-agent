"""Quality gates: separar SUCESSO DE EXECUÇÃO de SUCESSO DE CONTEÚDO.

O defeito que estes testes travam é concreto e aconteceu: um job de transcrição
terminou COMPLETED com validação PASS enquanto o texto produzido estava errado.
Correr sem erro não é produzir o resultado certo.
"""
from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path

from agent.contracts import Step, StepStatus, Task
from agent.mediatools import _word_match, register_media_tools
from agent.tools import ToolContext, build_registry
from agent.validation import media_content_checks, validate

FONTE = "/usr/share/fonts/TTF/DejaVuSans.ttf"


def _tem(binario: str) -> bool:
    return subprocess.run(["which", binario], capture_output=True).returncode == 0


def _step(n, tool, args, ok=True):
    return Step(n=n, description=tool, tool=tool, args=args,
                status=StepStatus.DONE if ok else StepStatus.FAILED, ok=ok)


class TestVeredicto(unittest.TestCase):
    """O veredicto tem de distinguir 'correu' de 'está certo'."""

    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.wd = Path(self.td.name)

    def tearDown(self):
        self.td.cleanup()

    def _task(self, steps):
        t = Task(request="x", working_directory=str(self.wd))
        t.steps = steps
        return t

    def test_execucao_limpa_sem_conteudo_e_executed(self):
        v = validate(self._task([_step(1, "list_dir", {})]), self.wd)
        self.assertEqual(v.verdict, "EXECUTED")
        self.assertTrue(any("conteúdo NÃO verificado" in l for l in v.limitations))
        self.assertTrue(all(c.get("level") == "execution" for c in v.checks))

    def test_passo_falhado_e_fail(self):
        v = validate(self._task([_step(1, "media_convert", {"out": "x.mp3"}, ok=False)]), self.wd)
        self.assertEqual(v.verdict, "FAIL")

    @unittest.skipUnless(_tem("ffmpeg"), "NOT AVAILABLE: ffmpeg não instalado")
    def test_media_verificado_e_pass(self):
        """Com ficheiro de media que decodifica, há check de CONTEÚDO -> PASS."""
        subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi",
                        "-i", "sine=frequency=440:duration=1", str(self.wd / "a.wav")], check=True)
        v = validate(self._task([_step(1, "media_convert", {"out": "a.wav"})]), self.wd)
        self.assertEqual(v.verdict, "PASS")
        self.assertTrue(any(c.get("level") == "content" for c in v.checks))

    @unittest.skipUnless(_tem("ffmpeg"), "NOT AVAILABLE: ffmpeg não instalado")
    def test_metadados_grandes_nao_sao_confundidos_com_ficheiro_partido(self):
        """Regressão real: o helper de ffprobe truncava a saída a 2000 chars, e um
        mp3 com metadados normais passava a 'não decodifica' -> task FAILED."""
        wav = self.wd / "a.wav"
        subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi",
                        "-i", "sine=frequency=440:duration=2", str(wav)], check=True)
        mp3 = self.wd / "a.mp3"
        subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-i", str(wav),
                        "-c:a", "libmp3lame", "-metadata", "comment=" + "x" * 1500,
                        str(mp3), "-y"], check=True)
        v = validate(self._task([_step(1, "media_convert", {"out": "a.mp3"})]), self.wd)
        self.assertEqual(v.verdict, "PASS", [c for c in v.checks if not c["ok"]])

    def test_media_que_nao_decodifica_e_fail(self):
        """Ficheiro criado com o nome certo e lixo dentro: existir não é produzir."""
        (self.wd / "falso.mp3").write_text("isto não é áudio")
        v = validate(self._task([_step(1, "media_convert", {"out": "falso.mp3"})]), self.wd)
        self.assertEqual(v.verdict, "FAIL")
        mau = [c for c in v.checks if not c["ok"]]
        self.assertTrue(mau and mau[0]["level"] == "content")

    @unittest.skipUnless(_tem("ffmpeg"), "NOT AVAILABLE: ffmpeg não instalado")
    def test_media_feito_por_run_tambem_e_verificado(self):
        """O agente pode chamar ffmpeg pela tool `run` em vez de media_convert
        (aconteceu num job real). O conteúdo tem de ser verificado à mesma."""
        t = self._task([_step(1, "run", {"command": "ffmpeg -i a.wav b.mp3"})])
        (self.wd / "partido.mp3").write_text("nao e audio")
        v = validate(t, self.wd)
        mau = [c for c in v.checks if not c["ok"] and c.get("level") == "content"]
        self.assertTrue(mau, "media produzido por `run` passou sem verificação")
        self.assertEqual(v.verdict, "FAIL")

    def test_sem_media_na_task_nao_varre_o_workspace(self):
        """Custo proporcional: numa task sem media, nada é sondado."""
        (self.wd / "antigo.mp3").write_text("nao e audio")
        v = validate(self._task([_step(1, "read_file", {"path": "x"})]), self.wd)
        self.assertEqual(v.verdict, "EXECUTED")
        self.assertFalse([c for c in v.checks if c.get("level") == "content"])

    def test_transcricao_com_referencia_conta_como_conteudo(self):
        t = self._task([_step(1, "media_transcribe",
                              {"path": "a.wav", "expect": "olá mundo bonito"})])
        checks = media_content_checks(t, self.wd)
        self.assertTrue(any(c["level"] == "content" and c["ok"] for c in checks))

    def test_referencia_inutil_nao_conta_como_conteudo(self):
        """Referência vazia, só pontuação ou curta de mais não prova nada: se
        contasse, bastava passar expect="..." para fabricar um PASS."""
        for ref in ("", "   ", "...", "the"):
            t = self._task([_step(1, "media_transcribe", {"path": "a.wav", "expect": ref})])
            checks = media_content_checks(t, self.wd)
            self.assertFalse([c for c in checks if c["level"] == "content"],
                             f"referência {ref!r} não devia contar como conteúdo")

    def test_conteudo_falhado_faz_a_task_falhar(self):
        """O estado da task tem de acompanhar o veredicto: COMPLETED com FAIL era
        exactamente o falso sucesso que esta missão veio fechar."""
        import agent.runtime as rt_mod
        from agent.config import AgentConfig
        from agent.taskmanager import TaskManager
        from unittest import mock
        ws = self.wd / "workspace"; ws.mkdir(exist_ok=True)
        (ws / "falso.mp3").write_text("nao e audio")
        cfg = AgentConfig(state_root=self.wd / "state")
        cfg.rag_enabled = False
        tm = TaskManager(cfg)
        t = tm.create("converte", working_directory=str(ws))
        pendentes = [{"thought": "converter", "tool": "media_convert",
                      "args": {"path": "x.wav", "out": "falso.mp3"}}]

        def acao(*a, **k):
            # depois do passo de conversão, o agente desiste: a ronda de
            # self-review não pode salvar um conteúdo que continua errado.
            return pendentes.pop(0) if pendentes else {"thought": "fim", "done": True,
                                                       "result": "convertido"}

        orig = (rt_mod.make_plan, rt_mod.next_action)
        rt_mod.make_plan = lambda llm, request, context: ["converter"]
        rt_mod.next_action = acao
        try:
            with mock.patch("agent.validation.media_content_checks",
                            lambda task, wd: [{"check": "media decodifica: falso.mp3",
                                               "level": "content", "ok": False,
                                               "detail": "não decodifica"}]):
                t = tm.run(t, confirm=lambda *a, **k: True, progress=lambda *a, **k: None)
        finally:
            rt_mod.make_plan, rt_mod.next_action = orig
        self.assertEqual((t.validation or {}).get("verdict"), "FAIL")
        self.assertEqual(t.status.value, "FAILED")


class TestSondaNaoDesculpaConteudo(unittest.TestCase):
    """Um comando falhado qualquer não pode servir de desculpa para um conteúdo
    quebrado: era isso que tratava QUALQUER `run` falhado como sonda."""

    def test_run_falhado_generico_nao_e_sonda(self):
        from agent.validation import is_probe_step
        self.assertFalse(is_probe_step(_step(1, "run", {"command": "false"}, ok=False)))
        self.assertTrue(is_probe_step(_step(1, "run", {"command": "pytest -q"}, ok=False)))
        self.assertTrue(is_probe_step(_step(1, "grep", {"pattern": "x"}, ok=False)))

    # -- missão M9: achado real do benchmark de qualidade (Fase 7) — o Specialist
    # de uma equipa tentou pandas 2x (1x errado, 1x certo) para o mesmo cálculo;
    # a 1ª tentativa falhou mas a 2ª (MESMA tool) teve sucesso — o veredicto não
    # se pode distinguir de "nunca detectou o erro" (isso seria esconder que a
    # correcção aconteceu), nem pode deixar de registar que a falha existiu.
    def test_passo_falhado_e_corrigido_pela_mesma_tool_nao_forca_fail_sozinho(self):
        with tempfile.TemporaryDirectory() as td:
            wd = Path(td)
            t = Task(request="x", working_directory=str(wd))
            t.steps = [
                _step(1, "read_file", {"path": "numeros.csv"}),
                _step(2, "run", {"command": "python3 calcula_media.py numeros.csv"}, ok=False),
                _step(3, "run", {"command": "python3 calcula_media.py numeros.csv --skip-header"}),
            ]
            v = validate(t, wd)
        self.assertEqual(v.verdict, "EXECUTED")   # sem check de conteúdo aplicável, mas não FAIL
        check = next(c for c in v.checks if c["check"] == "passos sem falha")
        self.assertTrue(check["ok"])
        self.assertIn("corrigida", check["detail"])
        self.assertTrue(any("corrigidos" in l for l in v.limitations),
                        "a falha corrigida tem de continuar visível, nunca escondida")

    def test_passo_falhado_sem_correcao_posterior_continua_fail(self):
        # a MESMA tool nunca volta a ter sucesso -> continua sem correcção real,
        # continua FAIL (nada de "recovered" por defeito/optimismo).
        with tempfile.TemporaryDirectory() as td:
            wd = Path(td)
            t = Task(request="x", working_directory=str(wd))
            t.steps = [
                _step(1, "read_file", {"path": "numeros.csv"}),
                _step(2, "run", {"command": "python3 -c 'quebra'"}, ok=False),
            ]
            v = validate(t, wd)
        self.assertEqual(v.verdict, "FAIL")
        check = next(c for c in v.checks if c["check"] == "passos sem falha")
        self.assertFalse(check["ok"])

    def test_sucesso_da_mesma_tool_com_alvo_nao_relacionado_nao_mascara_falha(self):
        """Achado do `verifier` (missão M9): a correspondência de "recovered"
        era só por nome de tool, sem olhar aos args — um sucesso NÃO relacionado
        (mesma tool, alvo diferente) mascarava uma falha genuína. Agora exige
        sobreposição de tokens entre os args da falha e do sucesso posterior."""
        with tempfile.TemporaryDirectory() as td:
            wd = Path(td)
            t = Task(request="x", working_directory=str(wd))
            t.steps = [
                _step(1, "run", {"command": "python3 processa_relatorio.py"}, ok=False),
                _step(2, "run", {"command": "python3 lista_ficheiros_temp.py"}),   # alvo diferente
            ]
            v = validate(t, wd)
        self.assertEqual(v.verdict, "FAIL")
        check = next(c for c in v.checks if c["check"] == "passos sem falha")
        self.assertFalse(check["ok"])
        self.assertFalse(v.limitations, "sucesso não relacionado não pode ser tratado como correcção")

    def test_task_falha_mesmo_com_run_falhado_a_meio(self):
        import agent.runtime as rt_mod
        from unittest import mock

        from agent.config import AgentConfig
        from agent.taskmanager import TaskManager
        with tempfile.TemporaryDirectory() as td:
            wd = Path(td)
            ws = wd / "workspace"; ws.mkdir()
            cfg = AgentConfig(state_root=wd / "state")
            cfg.rag_enabled = False
            tm = TaskManager(cfg)
            t = tm.create("converte", working_directory=str(ws))
            pendentes = [{"thought": "tenta", "tool": "run", "args": {"command": "false"}},
                         {"thought": "converte", "tool": "media_convert",
                          "args": {"path": "x.wav", "out": "falso.mp3"}}]

            def acao(*a, **k):
                return pendentes.pop(0) if pendentes else {"thought": "fim", "done": True,
                                                           "result": "feito"}

            orig = (rt_mod.make_plan, rt_mod.next_action)
            rt_mod.make_plan = lambda llm, request, context: ["passo"]
            rt_mod.next_action = acao
            try:
                with mock.patch("agent.validation.media_content_checks",
                                lambda task, w: [{"check": "media decodifica: falso.mp3",
                                                  "level": "content", "ok": False,
                                                  "detail": "não decodifica"}]):
                    t = tm.run(t, confirm=lambda *a, **k: True, progress=lambda *a, **k: None)
            finally:
                rt_mod.make_plan, rt_mod.next_action = orig
            self.assertEqual((t.validation or {}).get("verdict"), "FAIL")
            self.assertEqual(t.status.value, "FAILED")


class TestComparacaoDeTexto(unittest.TestCase):
    def test_match_ignora_acentos_pontuacao_e_maiusculas(self):
        taxa, faltam = _word_match("Olá, Mundo!", "ola mundo")
        self.assertEqual(taxa, 1.0)
        self.assertEqual(faltam, [])

    def test_match_detecta_palavra_trocada(self):
        taxa, faltam = _word_match("the quick brown fox jumps", "the quick brown fox dumps")
        self.assertLess(taxa, 1.0)
        self.assertIn("jumps", faltam)

    def test_match_nao_premeia_texto_inventado(self):
        taxa, _ = _word_match("alpha bravo charlie", "isto não tem nada a ver")
        self.assertEqual(taxa, 0.0)


@unittest.skipUnless(_tem("ffmpeg"), "NOT AVAILABLE: ffmpeg não instalado")
class TestMediaConvertConteudo(unittest.TestCase):
    """media_convert: 'success' passa a exigir que a saída decodifique."""

    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.wd = Path(self.td.name)
        self.reg = build_registry()
        register_media_tools(self.reg)
        self.ctx = ToolContext(self.wd, timeout=120)
        subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi",
                        "-i", "sine=frequency=440:duration=3", str(self.wd / "a.wav")], check=True)

    def tearDown(self):
        self.td.cleanup()

    def test_conversao_valida_reporta_decode(self):
        ok, out, err = self.reg["media_convert"].run({"path": "a.wav", "out": "a.mp3"}, self.ctx)
        self.assertTrue(ok, err)
        self.assertIn("decodifica:", out)
        self.assertIn("stream(s)", out)

    def test_saida_sem_stream_util_falha_e_nao_deixa_lixo(self):
        """Extrair áudio de um vídeo mudo: ffmpeg não produz stream nenhum."""
        mudo = self.wd / "mudo.mp4"
        subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi",
                        "-i", "color=c=black:s=64x64:d=1", "-pix_fmt", "yuv420p",
                        str(mudo)], check=True)
        ok, _, err = self.reg["media_convert"].run({"path": "mudo.mp4", "out": "x.mp3"}, self.ctx)
        self.assertFalse(ok)
        self.assertFalse((self.wd / "x.mp3").exists())

    def test_extrair_audio_de_video_nao_da_falso_aviso(self):
        """O áudio de um mp4 pode ser mais curto que o vídeo: não é truncagem."""
        v = self.wd / "v.mp4"
        subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi",
                        "-i", "color=c=blue:s=64x64:d=6", "-i", str(self.wd / "a.wav"),
                        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
                        str(v), "-y"], check=True)
        ok, out, err = self.reg["media_convert"].run({"path": "v.mp4", "out": "so_audio.mp3"}, self.ctx)
        self.assertTrue(ok, err)
        self.assertNotIn("truncada", out)

    def test_ficheiro_demasiado_grande_e_recusado(self):
        """Achado da sec-review (missão overnight R&D 2026-09-19): só image_describe
        tinha limite de tamanho; media_convert/media_transcribe confiavam só no
        timeout, o que permite saturar CPU/RAM/disco com um ficheiro enorme sem sair
        do workspace. MEDIA_MAX_BYTES fecha essa lacuna."""
        from unittest import mock
        import agent.mediatools as mt
        with mock.patch.object(mt, "MEDIA_MAX_BYTES", 100):
            ok, _, err = self.reg["media_convert"].run({"path": "a.wav", "out": "a.mp3"}, self.ctx)
        self.assertFalse(ok)
        self.assertIn("demasiado grande", err)


class TestTranscricaoRecusaFicheiroGrande(unittest.TestCase):
    """Mesma lacuna que TestMediaConvertConteudo.test_ficheiro_demasiado_grande_e_recusado,
    mas em media_transcribe. Não depende de faster-whisper: o guard de tamanho corre
    ANTES do subprocesso do venv ser sequer localizado."""

    def test_ficheiro_demasiado_grande_e_recusado(self):
        from unittest import mock
        import agent.mediatools as mt
        with tempfile.TemporaryDirectory() as tmp:
            wd = Path(tmp)
            reg = build_registry()
            register_media_tools(reg)
            ctx = ToolContext(wd, timeout=30)
            subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi",
                            "-i", "sine=frequency=440:duration=1", str(wd / "a.wav")], check=True)
            with mock.patch.object(mt, "MEDIA_MAX_BYTES", 100):
                ok, _, err = reg["media_transcribe"].run({"path": "a.wav"}, ctx)
        self.assertFalse(ok)
        self.assertIn("demasiado grande", err)


@unittest.skipUnless(_tem("espeak-ng"), "NOT AVAILABLE: espeak-ng (fonte de fala determinística)")
class TestTranscricaoConteudo(unittest.TestCase):
    """faster-whisper: áudio conhecido, áudio sem fala, referência certa e errada."""

    FRASE = "The quick brown fox jumps over the lazy dog."

    @classmethod
    def setUpClass(cls):
        cls.disponivel = subprocess.run(
            ["/home/elromeu/ai/.venv/bin/python", "-c", "import faster_whisper"],
            capture_output=True).returncode == 0

    def setUp(self):
        if not self.disponivel:
            self.skipTest("NOT AVAILABLE: faster-whisper não instalado no ~/ai/.venv")
        self.td = tempfile.TemporaryDirectory()
        self.wd = Path(self.td.name)
        self.reg = build_registry()
        register_media_tools(self.reg)
        self.ctx = ToolContext(self.wd, timeout=600)
        subprocess.run(["espeak-ng", "-v", "en", "-s", "150", "-w",
                        str(self.wd / "fala.wav"), self.FRASE], check=True)
        subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi",
                        "-i", "anullsrc=r=22050:cl=mono:d=3", str(self.wd / "silencio.wav")],
                       check=True)

    def tearDown(self):
        self.td.cleanup()

    def test_audio_conhecido_com_referencia_certa(self):
        ok, out, err = self.reg["media_transcribe"].run(
            {"path": "fala.wav", "model": "small", "expect": self.FRASE}, self.ctx)
        self.assertTrue(ok, err)
        self.assertIn("CONTEÚDO VERIFICADO", out)

    def test_referencia_que_nao_bate_falha(self):
        """Prova do finding: conteúdo errado tem de dar erro, não sucesso."""
        ok, out, err = self.reg["media_transcribe"].run(
            {"path": "fala.wav", "model": "small",
             "expect": "relatório trimestral de vendas em Lisboa"}, self.ctx)
        self.assertFalse(ok)
        self.assertIn("CONTEÚDO ERRADO", err)
        self.assertIn("transcrito:", err)        # mostra o que saiu, não esconde

    def test_sem_referencia_declara_nao_verificado(self):
        ok, out, err = self.reg["media_transcribe"].run(
            {"path": "fala.wav", "model": "small"}, self.ctx)
        self.assertTrue(ok, err)
        self.assertIn("NÃO verificado", out)
        self.assertNotIn("CONTEÚDO VERIFICADO", out)

    def test_silencio_nao_e_transcricao(self):
        ok, out, err = self.reg["media_transcribe"].run(
            {"path": "silencio.wav", "model": "tiny"}, self.ctx)
        self.assertTrue(ok, err)
        self.assertIn("segmentos=0", out)
        self.assertIn("sem fala detectada", out)

    def test_timestamps_e_idioma_presentes(self):
        ok, out, err = self.reg["media_transcribe"].run(
            {"path": "fala.wav", "model": "small"}, self.ctx)
        self.assertTrue(ok, err)
        self.assertIn("idioma=en(", out)
        self.assertRegex(out, r"\[\s*\d+\.\d+ ->\s*\d+\.\d+\]")


if __name__ == "__main__":
    unittest.main()


@unittest.skipUnless(_tem("ffmpeg"), "NOT AVAILABLE: ffmpeg não instalado")
class TestConversaoNaoDestroiDestino(unittest.TestCase):
    """Uma conversão falhada não pode apagar o ficheiro que estava no destino."""

    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.wd = Path(self.td.name)
        self.reg = build_registry()
        register_media_tools(self.reg)
        self.ctx = ToolContext(self.wd, timeout=60)

    def tearDown(self):
        self.td.cleanup()

    def test_destino_sobrevive_a_conversao_falhada(self):
        subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi",
                        "-i", "sine=frequency=440:duration=2",
                        str(self.wd / "importante.mp3")], check=True)
        antes = (self.wd / "importante.mp3").read_bytes()
        (self.wd / "lixo.wav").write_text("isto não é áudio nenhum")
        ok, _, err = self.reg["media_convert"].run(
            {"path": "lixo.wav", "out": "importante.mp3", "overwrite": "1"}, self.ctx)
        self.assertFalse(ok)
        self.assertTrue((self.wd / "importante.mp3").is_file(), "destino foi destruído")
        self.assertEqual((self.wd / "importante.mp3").read_bytes(), antes)
        self.assertFalse(list(self.wd.glob(".*parcial*")), "ficheiro temporário deixado")

    def test_conversao_nao_pisa_ficheiros_vizinhos(self):
        """O temporário tem nome único: nenhum ficheiro do utilizador desaparece."""
        subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi",
                        "-i", "sine=frequency=300:duration=1", str(self.wd / "a.wav")],
                       check=True)
        vizinho = self.wd / ".saida.mp3.parcial.mp3"      # nome do esquema antigo
        vizinho.write_text("dados do utilizador")
        ok, _, err = self.reg["media_convert"].run({"path": "a.wav", "out": "saida.mp3"}, self.ctx)
        self.assertTrue(ok, err)
        self.assertTrue(vizinho.is_file(), "ficheiro vizinho foi destruído")
        self.assertEqual(vizinho.read_text(), "dados do utilizador")

    def test_conversao_boa_substitui_destino(self):
        subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi",
                        "-i", "sine=frequency=200:duration=1",
                        str(self.wd / "a.wav")], check=True)
        (self.wd / "saida.mp3").write_bytes(b"antigo")
        ok, out, err = self.reg["media_convert"].run(
            {"path": "a.wav", "out": "saida.mp3", "overwrite": "1"}, self.ctx)
        self.assertTrue(ok, err)
        self.assertNotEqual((self.wd / "saida.mp3").read_bytes(), b"antigo")
        self.assertIn("decodifica:", out)


class TestReferenciaInutilNaTool(unittest.TestCase):
    """expect="" ou "..." não pode valer como prova: tem de ser recusado."""

    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.wd = Path(self.td.name)
        self.reg = build_registry()
        register_media_tools(self.reg)
        self.ctx = ToolContext(self.wd, timeout=60)
        (self.wd / "a.wav").write_bytes(b"x")

    def tearDown(self):
        self.td.cleanup()

    def test_expect_sem_palavras_e_recusado(self):
        for ref in ("...", "?!", "the", "the the the", "a a a a a"):
            ok, _, err = self.reg["media_transcribe"].run(
                {"path": "a.wav", "expect": ref}, self.ctx)
            self.assertFalse(ok)
            self.assertIn("expect inútil", err)

"""PHASE B.7 — fallback de falha de modelo no caminho planner/executor (2026-09-30).

VISION já caía para o próximo modelo LOCAL da mesma capability quando o escolhido
falhava de forma transitória (mediatools._read_image, congelado em
test_freeze_a2_vision_fallback). O caminho principal (planner make_plan/next_action,
síntese/crítica da equipa) não o fazia: uma falha transitória do modelo primário
(5xx a carregar para VRAM, timeout, modelo não instalado) matava a task inteira,
apesar de existirem SECONDARY locais reais para GENERAL/CODING/SECURITY.

`LLM.complete_resilient` fecha essa assimetria com o MESMO critério de VISION:
troca só em falha transitória (missing/server/timeout), nunca em unreachable/
rejected/invalid, nunca sai da capability nem da máquina local, e a troca fica
visível em telemetria (self._fallbacks). Estes testes travam a lógica de controlo
e a resolução da cadeia contra o catálogo real.

L4.4 (2026-10-02): a cadeia fixa (_fallback_chain) deixou de existir. O próximo
modelo vem sempre de um gate que consulta o placement L4.2 com os falhados
excluídos (LLM._placement_gate fora do runtime, AgentRuntime._fallback_gate
dentro). Sem candidato: LLMError kind="no_fallback_available", com o último
erro real em __cause__. Aqui o gate local é substituído por uma cadeia fake para
travar o controlo; CadeiaContraCatalogo exercita o gate real contra o catálogo.
"""
import os
import types
import unittest

os.environ.setdefault("AI_MEMORY", "0")
os.environ.setdefault("AI_DOCUMENTS", "0")
os.environ.setdefault("AI_RAG", "0")

from agent.llm import LLM, LLMError  # noqa: E402


def _llm_com_cadeia(cadeia: list[str]) -> LLM:
    """LLM real, sem catálogo: cadeia[0] configurado em todos os slots, gate local
    que devolve o primeiro da cadeia ainda não falhado (como o placement com
    exclude) e um `complete` que responde conforme o modelo pedido."""
    llm = LLM.__new__(LLM)
    llm._overrides = {}
    llm._telemetry = []
    llm._fallbacks = []
    llm.fallback_gate = None
    llm.config = types.SimpleNamespace(**{f"model_{s}": cadeia[0] for s in (
        "general", "planner", "coding", "vision", "security", "heavy")})

    def fabrica():
        falhados: set[str] = set()

        def gate(task, model, err):
            falhados.add(model)
            for m in cadeia:
                if m not in falhados:
                    return m
            raise LLMError("NO_FALLBACK_AVAILABLE: cadeia esgotada",
                           kind="no_fallback_available") from err
        return gate
    llm._placement_gate = fabrica
    return llm


class ControloDoFallback(unittest.TestCase):
    def _instala_complete(self, llm, comportamento: dict):
        """comportamento[model] = "ok" | LLMError(...) — chamado com o modelo que
        complete_resilient seleccionou via override."""
        chamados: list[str] = []

        def fake_complete(messages, task="general", **kw):
            model = llm.model_for(task)
            chamados.append(model)
            r = comportamento[model]
            if isinstance(r, LLMError):
                raise r
            return r

        llm.complete = fake_complete
        return chamados

    def test_transitorio_cai_para_o_seguinte(self):
        llm = _llm_com_cadeia(["primary", "secondary", "terciario"])
        chamados = self._instala_complete(llm, {
            "primary": LLMError("a carregar", kind="server"),
            "secondary": "PLANO",
            "terciario": "nunca",
        })
        out = llm.complete_resilient([{"role": "user", "content": "x"}], task="planning")
        self.assertEqual(out, "PLANO")
        self.assertEqual(chamados, ["primary", "secondary"])
        self.assertEqual(llm._fallbacks, [{"task": "planning", "from": "primary", "to": "secondary"}])

    def test_missing_e_transitorio_salta_candidato_nao_instalado(self):
        # um candidato do catálogo que não foi `ollama pull` devolve 404 ->
        # kind="missing"; a cadeia avança para o próximo LOCAL em vez de morrer.
        llm = _llm_com_cadeia(["nao-instalado", "instalado"])
        chamados = self._instala_complete(llm, {
            "nao-instalado": LLMError("model not found", kind="missing", status=404),
            "instalado": "OK",
        })
        out = llm.complete_resilient([{"role": "user", "content": "x"}], task="planning")
        self.assertEqual(out, "OK")
        self.assertEqual(chamados, ["nao-instalado", "instalado"])
        self.assertEqual(llm._fallbacks, [{"task": "planning", "from": "nao-instalado", "to": "instalado"}])

    def test_nao_transitorio_falha_ja_sem_trocar(self):
        for kind in ("unreachable", "rejected", "invalid"):
            with self.subTest(kind=kind):
                llm = _llm_com_cadeia(["primary", "secondary"])
                chamados = self._instala_complete(llm, {
                    "primary": LLMError("morto", kind=kind),
                    "secondary": "nunca",
                })
                with self.assertRaises(LLMError) as cm:
                    llm.complete_resilient([{"role": "user", "content": "x"}], task="planning")
                self.assertEqual(cm.exception.kind, kind)
                self.assertEqual(chamados, ["primary"])   # não tentou o seguinte
                self.assertEqual(llm._fallbacks, [])

    def test_cadeia_esgotada_no_fallback_available_com_ultimo_erro(self):
        llm = _llm_com_cadeia(["primary", "secondary"])
        chamados = self._instala_complete(llm, {
            "primary": LLMError("t1", kind="server"),
            "secondary": LLMError("t2", kind="timeout"),
        })
        with self.assertRaises(LLMError) as cm:
            llm.complete_resilient([{"role": "user", "content": "x"}], task="planning")
        self.assertEqual(cm.exception.kind, "no_fallback_available")
        self.assertEqual(cm.exception.__cause__.kind, "timeout")   # o último, não mascarado
        self.assertEqual(chamados, ["primary", "secondary"])
        self.assertEqual(llm._fallbacks, [])             # nenhuma troca teve sucesso

    def test_sucesso_no_primario_nao_regista_fallback(self):
        llm = _llm_com_cadeia(["primary", "secondary"])
        self._instala_complete(llm, {"primary": "OK", "secondary": "nunca"})
        out = llm.complete_resilient([{"role": "user", "content": "x"}], task="planning")
        self.assertEqual(out, "OK")
        self.assertEqual(llm._fallbacks, [])

    def test_cadeia_de_um_nao_faz_fallback(self):
        # sem alternativa -> transitório falha já, sem repetir o mesmo modelo.
        llm = _llm_com_cadeia(["so-este"])
        chamados = self._instala_complete(llm, {"so-este": LLMError("t", kind="server")})
        with self.assertRaises(LLMError) as cm:
            llm.complete_resilient([{"role": "user", "content": "x"}], task="whatever")
        self.assertEqual(cm.exception.kind, "no_fallback_available")
        self.assertEqual(chamados, ["so-este"])

    def test_override_restaurado_quando_nao_existia(self):
        llm = _llm_com_cadeia(["primary", "secondary"])
        self._instala_complete(llm, {"primary": LLMError("t", kind="server"), "secondary": "OK"})
        llm.complete_resilient([{"role": "user", "content": "x"}], task="planning")
        self.assertNotIn("planning", llm._overrides)   # limpo, não ficou "secondary"

    def test_override_previo_restaurado(self):
        llm = _llm_com_cadeia(["primary", "secondary"])
        llm._overrides["planning"] = "modelo-do-operador"
        self._instala_complete(llm, {"modelo-do-operador": LLMError("t", kind="server"),
                                     "primary": "OK"})
        llm.complete_resilient([{"role": "user", "content": "x"}], task="planning")
        self.assertEqual(llm._overrides["planning"], "modelo-do-operador")

    def test_override_restaurado_mesmo_em_erro(self):
        llm = _llm_com_cadeia(["primary"])
        llm._overrides["planning"] = "op"
        self._instala_complete(llm, {"op": LLMError("t", kind="unreachable")})
        with self.assertRaises(LLMError):
            llm.complete_resilient([{"role": "user", "content": "x"}], task="planning")
        self.assertEqual(llm._overrides["planning"], "op")

    def test_fallbacks_entram_na_telemetria(self):
        llm = _llm_com_cadeia(["primary", "secondary"])
        self._instala_complete(llm, {"primary": LLMError("t", kind="server"), "secondary": "OK"})
        llm.complete_resilient([{"role": "user", "content": "x"}], task="planning")
        self.assertEqual(llm.telemetry_summary()["fallbacks"], 1)


class CadeiaContraCatalogo(unittest.TestCase):
    """LLM._placement_gate (fora do runtime): o próximo modelo vem do placement
    L4.2 contra o catálogo real, com os falhados excluídos."""

    def _llm(self, **models) -> LLM:
        llm = LLM.__new__(LLM)
        llm._overrides = {}
        base = {"model_general": "qwen3.6:35b-a3b", "model_planner": "qwen3.6:35b-a3b",
                "model_coding": "qwen3.6:35b-a3b", "model_vision": "qwen3-vl:30b-a3b",
                "model_security": "cy4k:latest", "model_heavy": "qwen3.6:35b-a3b"}
        base.update(models)
        llm.config = types.SimpleNamespace(**base)
        return llm

    def test_general_tem_secondary_como_fallback(self):
        gate = self._llm()._placement_gate()
        nxt = gate("planning", "qwen3.6:35b-a3b", LLMError("t", kind="server"))
        # alternativa real do catálogo GENERAL (ordem: residente > cold_ttft > catálogo).
        # 2026-12-11: qwen4 entrou como PRIMARY GENERAL antes do qwen3.6 no catálogo.
        self.assertIn(nxt, ("qwen4:35b-a3b", "gpt-oss:20b", "qwen3:4b"))

    def test_falhado_nunca_volta(self):
        gate = self._llm()._placement_gate()
        vistos = ["qwen3.6:35b-a3b"]
        try:
            while True:
                vistos.append(gate("planning", vistos[-1], LLMError("t", kind="server")))
        except LLMError as e:
            self.assertEqual(e.kind, "no_fallback_available")
        self.assertEqual(len(vistos), len(set(vistos)))     # A->B->A impossível
        self.assertGreater(len(vistos), 1)

    def test_slot_sem_capability_sem_fallback(self):
        gate = self._llm()._placement_gate()
        with self.assertRaises(LLMError) as cm:
            gate("slot-inexistente", "qwen3.6:35b-a3b", LLMError("t", kind="server"))
        self.assertEqual(cm.exception.kind, "no_fallback_available")

    def test_fora_do_catalogo_sem_fallback(self):
        # pin do operador fora do catálogo: o placement não tem alternativa que
        # o operador tenha autorizado -> NO_FALLBACK_AVAILABLE (antes da L4.4 a
        # cadeia caía para o catálogo à revelia do pin).
        gate = self._llm(model_general="modelo-pinado")._placement_gate()
        with self.assertRaises(LLMError) as cm:
            gate("general", "modelo-pinado", LLMError("t", kind="server"))
        self.assertEqual(cm.exception.kind, "no_fallback_available")


if __name__ == "__main__":
    unittest.main()

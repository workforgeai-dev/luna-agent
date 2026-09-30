"""X2 — Briefing por Complexidade (apresentação adaptada à complexidade real).

O briefing é APRESENTAÇÃO pura (agent/cli._x2_briefing), ligado ao evento de
progresso "planned" que já transporta o plano REAL (task.plan) e, a partir de
X2, a complexidade REAL decidida por agent/adaptive_planner.assess_complexity
(guardada em task.context['planning']). Não é autoridade: não pede confirmação,
não lê input, não bloqueia e não toca na PolicyEngine. Uma task COMPLEX mostra o
preview e continua automaticamente — complexidade não é aprovação.

Determinístico e sem LLM: o plano é passado como dados; a complexidade real é
derivada com assess_complexity (determinística) para provar que o briefing
consome o sinal verdadeiro e não texto inventado.
"""
from __future__ import annotations

import builtins
import io
import unittest
from contextlib import redirect_stdout
from unittest import mock

from agent import cli
from agent.adaptive_planner import assess_complexity
from agent.broker import Plan
from agent.contracts import Task
from agent.routing import Route


def _brief(plan, complexity):
    buf = io.StringIO()
    with redirect_stdout(buf):
        cli._x2_briefing(plan, complexity)
    return buf.getvalue()


def _route(intent="GENERAL", caps=None):
    return Route(intent=intent, capabilities=caps or [intent], matched=[], forced=False)


def _plan(mode="FAST", exec_class="INTERACTIVE"):
    return Plan(mode=mode, model="qwen3.6:35b-a3b", placement="LOCAL", agents=1,
                capabilities=["GENERAL"], exec_class=exec_class)


_STEPS = ["analisar o estado actual", "aplicar as alterações", "executar os testes"]


class BriefingByComplexity(unittest.TestCase):
    """Regras 1-5: cada nível de complexidade tem a apresentação certa."""

    def test_1_light_nao_apresenta_briefing(self):
        self.assertEqual(_brief(_STEPS, "LIGHT"), "")

    def test_2_moderate_contexto_curto_sem_bloquear(self):
        out = _brief(_STEPS, "MODERATE")
        self.assertIn("moderada", out.lower())
        # contexto curto: não despeja o plano numerado completo
        self.assertNotIn("3. ", out)
        self.assertNotIn(_STEPS[2], out)     # terceiro passo não aparece

    def test_3_complex_apresenta_preview(self):
        out = _brief(_STEPS, "COMPLEX")
        self.assertIn("complexa", out.lower())
        self.assertIn("Plano:", out)
        for i, s in enumerate(_STEPS, 1):
            self.assertIn(f"{i}. {s}", out)   # preview do plano real, numerado

    def test_4_complex_nao_pede_sim_nao(self):
        # briefing é print puro; não há prompt de confirmação nem input
        with mock.patch.object(builtins, "input",
                               side_effect=AssertionError("briefing nunca lê input")):
            out = _brief(_STEPS, "COMPLEX")
        self.assertNotIn("?", out)            # sem pergunta de aprovação
        self.assertNotIn("sim/não", out.lower())

    def test_5_complexidade_desconhecida_mantem_preview_completo(self):
        # paths sem planning/retoma: comportamento pré-X2 (plano completo)
        out = _brief(_STEPS, "")
        self.assertIn("Plano:", out)
        self.assertNotIn("complexa", out.lower())
        for i, s in enumerate(_STEPS, 1):
            self.assertIn(f"{i}. {s}", out)


class BriefingIsPresentationOnly(unittest.TestCase):
    """Regras de contrato: não bloqueia, não invoca LLM, não muta o plano."""

    def test_nunca_bloqueia_nem_le_input_em_nenhum_nivel(self):
        with mock.patch.object(builtins, "input",
                               side_effect=AssertionError("briefing nunca lê input")):
            for cx in ("LIGHT", "MODERATE", "COMPLEX", ""):
                self.assertIsNone(cli._x2_briefing(_STEPS, cx))

    def test_7_nao_ha_segunda_chamada_llm_para_o_briefing(self):
        with mock.patch("agent.llm.LLM") as m_llm:
            for cx in ("LIGHT", "MODERATE", "COMPLEX"):
                _brief(_STEPS, cx)
        self.assertFalse(m_llm.called)

    def test_16_nao_altera_o_plano_recebido(self):
        original = list(_STEPS)
        passed = list(_STEPS)
        _brief(passed, "COMPLEX")
        self.assertEqual(passed, original)    # sem mutação do resultado operacional

    def test_6_preview_so_usa_passos_do_plano_real(self):
        # cada linha "N. ..." do preview corresponde a um passo dado; nada inventado
        out = _brief(_STEPS, "COMPLEX")
        numeradas = [ln.strip() for ln in out.splitlines()
                     if ln.strip()[:2] in ("1.", "2.", "3.")]
        self.assertEqual(len(numeradas), len(_STEPS))
        for ln, s in zip(numeradas, _STEPS):
            self.assertTrue(ln.endswith(s))


class BriefingWiringThroughProgress(unittest.TestCase):
    """O evento de progresso 'planned' (a ponte runtime->UI) passa a complexidade
    e o briefing reage a ela — sem que o handler de progresso peça confirmação."""

    def test_progress_planned_respeita_a_complexidade(self):
        progress = cli._make_progress(verbose=False)
        for cx, esperado in (("LIGHT", ""), ("COMPLEX", "complexa")):
            buf = io.StringIO()
            with redirect_stdout(buf):
                progress("planned", plan=_STEPS, complexity=cx)
            if esperado:
                self.assertIn(esperado, buf.getvalue().lower())
            else:
                self.assertEqual(buf.getvalue(), "")

    def test_progress_planned_sem_complexidade_e_retrocompativel(self):
        # evento antigo sem o campo complexity -> preview completo de sempre
        progress = cli._make_progress(verbose=False)
        buf = io.StringIO()
        with redirect_stdout(buf):
            progress("planned", plan=_STEPS)
        self.assertIn("Plano:", buf.getvalue())


class BriefingUsesRealComplexitySignal(unittest.TestCase):
    """Prova que o nível que alimenta o briefing é o REAL de assess_complexity,
    não um cálculo paralelo: mesmos inputs do planner -> mesmo tier no briefing."""

    def _real_complexity(self, request, route, plan):
        from agent.config import AgentConfig
        t = Task(request=request, working_directory="/tmp")
        t.context = {}
        with mock.patch("agent.executive.capability_readiness",
                        return_value={"all_ready": True, "missing": []}):
            c, _ = assess_complexity(t, route=route, broker_plan=plan, config=AgentConfig())
        return c

    def test_pedido_trivial_e_light_logo_sem_briefing(self):
        c = self._real_complexity("olá", _route("GENERAL"), _plan())
        self.assertEqual(c, "LIGHT")
        self.assertEqual(_brief(_STEPS, c), "")

    def test_pedido_multi_capability_deep_sobe_e_gera_preview(self):
        c = self._real_complexity(
            "analisa o ficheiro, corrige o bug e documenta a alteração",
            _route("CODING", ["CODING", "DOCS"]), _plan(mode="DEEP"))
        self.assertIn(c, ("MODERATE", "COMPLEX"))
        out = _brief(_STEPS, c)
        self.assertTrue(out)                  # há briefing (não é LIGHT)


class BriefingDoesNotTouchAuthority(unittest.TestCase):
    """Regras 10-12/14-15: o briefing não conhece policy, --yes, human_only,
    surface (hack/osint) nem confirmação — por construção não os pode afectar."""

    def test_assinatura_nao_expoe_autoridade_nem_surface(self):
        import inspect
        params = list(inspect.signature(cli._x2_briefing).parameters)
        self.assertEqual(params, ["plan", "complexity"])

    def test_briefing_nao_importa_nem_invoca_policyengine(self):
        with mock.patch("agent.policy.PolicyEngine") as m_policy:
            for cx in ("LIGHT", "MODERATE", "COMPLEX"):
                _brief(_STEPS, cx)
        self.assertFalse(m_policy.called)


if __name__ == "__main__":
    unittest.main()

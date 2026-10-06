"""X1 — Material Ambiguity Clarification (intake da entrada universal `ia`).

O mecanismo é puro e determinístico (agent/executive.py): `intake_signals` deriva
goal_confidence + open_questions só do routing/texto (sem LLM, sem Task, sem
runtime) e `clarifying_question` devolve UMA pergunta apenas quando o objetivo é
materialmente ambíguo E há perguntas em aberto. O ponto de chamada é o intake do
CLI (agent/cli._maybe_clarify), que só pergunta com TTY e incorpora a resposta no
pedido, sem tocar em PolicyEngine, verificação nem memória.

Sem LLM e sem rede: routing real (determinístico) e input/TTY mockados.
"""
from __future__ import annotations

import sys
import unittest
from unittest import mock

from agent.executive import clarifying_question, intake_signals
from agent.routing import Route, route


def _r(intent, matched=None, forced=False):
    return Route(intent=intent, capabilities=[intent], matched=matched or [], forced=forced)


class ClarifyingQuestionMechanism(unittest.TestCase):
    """As 6 regras de X1, testadas no mecanismo puro (independente do I/O)."""

    def test_1_pedido_claro_nenhuma_pergunta(self):
        # KNOWN (sinal de domínio) e INFERRED nunca perguntam
        self.assertEqual(clarifying_question("KNOWN", ["seja o que for"]), "")
        self.assertEqual(clarifying_question("INFERRED", ["seja o que for"]), "")

    def test_2_ambiguous_com_open_questions_uma_pergunta(self):
        q = clarifying_question("AMBIGUOUS", ["não sei qual artefacto preparar"])
        self.assertTrue(q)
        self.assertIn("não sei qual artefacto preparar", q)

    def test_3_unknown_com_open_questions_uma_pergunta(self):
        q = clarifying_question("UNKNOWN", ["pedido vazio"])
        self.assertTrue(q)

    def test_4_ambiguous_sem_open_questions_nenhuma_pergunta(self):
        self.assertEqual(clarifying_question("AMBIGUOUS", []), "")

    def test_5_open_questions_sem_ambiguidade_nenhuma_pergunta(self):
        # há perguntas em aberto, mas o objetivo é KNOWN/INFERRED: não perguntar
        self.assertEqual(clarifying_question("KNOWN", ["uma pergunta qualquer"]), "")
        self.assertEqual(clarifying_question("INFERRED", ["uma pergunta qualquer"]), "")

    def test_6_multiplas_open_questions_apenas_uma_pergunta(self):
        q = clarifying_question("AMBIGUOUS", ["primeira dúvida", "segunda", "terceira"])
        self.assertIsInstance(q, str)
        self.assertIn("primeira dúvida", q)     # usa só a primeira
        self.assertNotIn("segunda", q)
        self.assertNotIn("terceira", q)

    def test_open_question_vazia_ou_branca_nao_gera_pergunta(self):
        self.assertEqual(clarifying_question("AMBIGUOUS", ["   "]), "")


class IntakeSignalsDeterministic(unittest.TestCase):
    """intake_signals classifica exactamente como establish_goal, sem runtime."""

    def test_pedido_ambiguo_general_produz_ambiguous_e_open_question(self):
        req = "prepara isto para entregar ao cliente"
        conf, questions = intake_signals(req, route(req))
        self.assertEqual(conf, "AMBIGUOUS")
        self.assertTrue(questions)

    def test_general_claro_nao_e_ambiguo(self):
        # opevo 2026-10-06: GENERAL era sempre AMBIGUOUS e estes pediam
        # clarificação genérica em TTY e subiam a MODERATE/PLAN
        for req in ("Apaga notas.txt.", "Cria a pasta docs.", "Escreve um poema curto sobre o mar.",
                    "Por favor, apaga notas.txt.",
                    "guarda isto na memória: o meu fuso horário é Europe/Lisbon",
                    "O meu editor é o Helix. Lembra-te disto.", "Resume isto: o gato subiu ao telhado."):
            with self.subTest(req=req):
                conf, questions = intake_signals(req, route(req))
                self.assertEqual(conf, "INFERRED")
                self.assertEqual(questions, [])

    def test_deictico_sem_referente_e_nomeado(self):
        for req, deictico in (("prepara isto para entregar ao cliente", "isto"), ("trata disto", "disto"),
                              ("Lembra-te disto.", "disto"), ("Prepare this for the client.", "this")):
            with self.subTest(req=req):
                conf, questions = intake_signals(req, route(req))
                self.assertEqual(conf, "AMBIGUOUS")
                self.assertIn(f"«{deictico}» sem referente", questions[0])
        # sem verbo de acção continua em aberto; um substantivo em -a/-e/-i à
        # cabeça («Festa», «Chuva») não é ordem (verifier 2026-10-06)
        for req in ("mercado IA", "Faz o que achares melhor.", "Festa hoje.", "Chuva forte no Porto.",
                    "Pizza para o jantar.", "Greve geral na sexta."):
            with self.subTest(req=req):
                self.assertEqual(intake_signals(req, route(req))[0], "AMBIGUOUS")

    def test_pedido_forcado_e_known_sem_open_questions(self):
        conf, questions = intake_signals("qualquer coisa", _r("SECURITY", forced=True))
        self.assertEqual(conf, "KNOWN")
        self.assertEqual(questions, [])

    def test_pedido_com_sinal_de_dominio_e_known(self):
        req = "corrige o bug na função add do calc.py"
        conf, questions = intake_signals(req, route(req))
        self.assertEqual(conf, "KNOWN")
        self.assertEqual(questions, [])

    def test_pedido_vazio_e_unknown(self):
        conf, questions = intake_signals("", _r("GENERAL"))
        self.assertEqual(conf, "UNKNOWN")
        self.assertEqual(questions, [])  # nota de ambiguidade exige texto não-vazio

    def test_intake_signals_e_idempotente_e_sem_efeitos(self):
        req = "trata disto"
        a = intake_signals(req, route(req))
        b = intake_signals(req, route(req))
        self.assertEqual(a, b)


class MaybeClarifyIntake(unittest.TestCase):
    """O ponto de chamada no CLI: TTY, incorporação da resposta, e o contrato
    de nunca bloquear sem TTY nem tocar em autoridade de segurança."""

    def _clarify(self, request, forced="", tty=True, answer="relatório.pdf"):
        from agent import cli
        with mock.patch.object(sys.stdin, "isatty", return_value=tty), \
             mock.patch.object(sys.stdout, "isatty", return_value=tty), \
             mock.patch("builtins.input", return_value=answer) as m_input:
            out = cli._maybe_clarify(request, forced=forced)
        return out, m_input

    def test_7_resposta_incorporada_e_execucao_continua(self):
        req = "prepara isto para entregar ao cliente"
        out, m_input = self._clarify(req, answer="o relatório.pdf")
        self.assertTrue(m_input.called)          # perguntou
        self.assertTrue(out.startswith(req))     # pedido original preservado
        self.assertIn("o relatório.pdf", out)    # resposta incorporada no pedido
        self.assertNotEqual(out, req)            # foi enriquecido

    def test_8_nao_tty_nunca_bloqueia_nem_pergunta(self):
        req = "prepara isto para entregar ao cliente"  # ambíguo de propósito
        out, m_input = self._clarify(req, tty=False)
        self.assertFalse(m_input.called)         # sem TTY, input() nunca é chamado
        self.assertEqual(out, req)               # pedido segue inalterado (autónomo)

    def test_pedido_claro_com_tty_nao_pergunta(self):
        req = "corrige o bug na função add do calc.py"
        out, m_input = self._clarify(req)
        self.assertFalse(m_input.called)
        self.assertEqual(out, req)

    def test_resposta_vazia_nao_altera_pedido(self):
        req = "prepara isto para entregar ao cliente"
        out, m_input = self._clarify(req, answer="")
        self.assertTrue(m_input.called)
        self.assertEqual(out, req)

    def test_12_13_hack_osint_forcados_nunca_perguntam(self):
        # `hack` força --cap security e `osint` força --cap osint: route.forced
        # -> KNOWN -> clarificação nunca dispara, mesmo com TTY
        for cap in ("security", "osint"):
            out, m_input = self._clarify("trata disto", forced=cap)
            self.assertFalse(m_input.called, cap)
            self.assertEqual(out, "trata disto")

    def test_9_10_clarification_nao_toca_policy_nem_verification(self):
        # A resposta vive só no texto do pedido; _maybe_clarify não importa nem
        # invoca PolicyEngine/verification. Prova estrutural: capturar qualquer
        # uso e garantir que não acontece.
        from agent import cli
        req = "prepara isto para entregar ao cliente"
        with mock.patch.object(sys.stdin, "isatty", return_value=True), \
             mock.patch.object(sys.stdout, "isatty", return_value=True), \
             mock.patch("builtins.input", return_value="o relatório.pdf"), \
             mock.patch("agent.policy.PolicyEngine") as m_policy:
            out = cli._maybe_clarify(req, forced="")
        self.assertFalse(m_policy.called)
        # a única mudança é a anotação de contexto no próprio pedido
        self.assertIn("[clarificação do utilizador] o relatório.pdf", out)


if __name__ == "__main__":
    unittest.main()

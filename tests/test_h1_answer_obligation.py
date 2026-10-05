"""H1 — «REQUEST -> zero obrigações -> zero prova -> COMPLETED».

Medido em runtime real (caso A, SSH): um intent SECURITY/OSINT sem entregável
perdia todos os critérios de domínio por não terem via de prova (M35) e saía
COMPLETED sem prova nenhuma. E no caso B2 o claim da resposta era "apoiado"
pelo `write_file` do próprio agente.

  P1  só OBSERVAÇÃO (Step.risk READ_ONLY/EXTERNAL) apoia a resposta factual;
      sem apoio decidível não há `answer_claim_id`, e a falta de prova fica
      UNCERTAIN, nunca FAILED.
  P2  um intent factual sem entregável ganha a obrigação de resposta do D2
      (`claim:answer`), com as exclusões de sempre mais cópia/movimento e
      pedido informativo (conversa, sem Task no CLI).
"""
import unittest

from agent.contracts import RiskLevel, Step
from agent.epistemic import evaluate_claim, find_claim, state as epi_state
from agent.executive import state as exec_state
from agent.routing import route

from tests.test_d1d2_answer_verification import _Base

A = ("Analisa os riscos de segurança de manter o SSH exposto à Internet com "
     "autenticação por password activa num servidor Linux.")
B2 = ("Analisa, sem fazer consultas externas, que técnicas e fontes OSINT passivas "
      "permitem mapear a infraestrutura exposta de uma organização a partir do seu domínio.")
C = "Conta quantos ficheiros .txt existem neste diretório."
C2 = "Quantos ficheiros .txt existem neste diretório?"
D = ("Cria o ficheiro relatorio.md com uma secção Riscos sobre a exposição de SSH "
     "com autenticação por password.")
RESPOSTA_A = "Password + SSH exposto permite brute force; usar chaves e fail2ban."


def _passo(tool: str, risk, n: int = 1, output: str = "conteúdo observado") -> Step:
    s = Step(n=n, description=f"{tool} ok", tool=tool, args={"path": "x"}, risk=risk)
    s.ok = True
    s.output = output
    return s


class _H1(_Base):
    def corre_real(self, pedido: str, **kw):
        # routing REAL: o intent é o que o CLI daria ao pedido
        return self.corre(pedido, rota=route(pedido), **kw)

    def tipos(self, t) -> set:
        c = find_claim(t, subject=t.request)
        return {epi_state(t)["evidence"][e]["type"] for e in (c or {}).get("evidence_ids", [])}


class TestP1Proveniencia(_H1):
    def test_b2_write_file_do_agente_nao_apoia_a_resposta(self):
        t = self.corre_real(A, result=RESPOSTA_A,
                            steps=[_passo("write_file", RiskLevel.SAFE_WRITE)])
        self.assertNotIn("TOOL_RESULT", self.tipos(t))
        self.assertIsNone(t.context.get("answer_claim_id"))
        self.assertEqual("UNCERTAIN", self.estado(t))

    def test_observacao_read_only_apoia_a_resposta(self):
        t = self.corre_real(A, result=RESPOSTA_A,
                            steps=[_passo("read_file", RiskLevel.READ_ONLY)])
        self.assertIn("TOOL_RESULT", self.tipos(t))
        self.assertIsNotNone(t.context.get("answer_claim_id"))
        self.assertNotEqual("FAILED", self.estado(t))

    def test_observacao_external_apoia_a_resposta(self):
        # sectools (nmap, subfinder, …) são EXTERNAL: observação de rede
        t = self.corre_real(B2, steps=[_passo("subfinder", RiskLevel.EXTERNAL)])
        self.assertIn("TOOL_RESULT", self.tipos(t))
        self.assertIsNotNone(t.context.get("answer_claim_id"))

    def test_observacao_sem_output_nao_apoia(self):
        # B2 real: list_dir de um workspace vazio "apoiava" a análise OSINT
        t = self.corre_real(B2, steps=[_passo("list_dir", RiskLevel.READ_ONLY, output="")])
        self.assertNotIn("TOOL_RESULT", self.tipos(t))
        self.assertIsNone(t.context.get("answer_claim_id"))
        self.assertNotEqual("FAILED", self.estado(t))

    def test_so_inferencia_do_modelo_nao_e_resposta_verificada(self):
        t = self.corre_real(A, result=RESPOSTA_A)
        c = find_claim(t, subject=t.request)
        if c is not None:
            self.assertNotIn(evaluate_claim(t, c["id"])["status"],
                             ("FACT", "EVIDENCE_SUPPORTED"))
        self.assertIsNone(t.context.get("answer_claim_id"))
        # falta de prova não é refutação
        self.assertEqual("UNCERTAIN", self.estado(t))


class TestP2Obrigacao(_H1):
    def test_security_a_cria_obrigacao(self):
        t = self.corre_real(A, result=RESPOSTA_A)
        self.assertEqual("SECURITY", route(A).intent)
        self.assertIsNotNone(self.criterio_resposta(t))

    def test_osint_b2_cria_obrigacao_e_mantem_criterio_de_dominio(self):
        t = self.corre_real(B2)
        self.assertEqual("OSINT", route(B2).intent)
        self.assertIsNotNone(self.criterio_resposta(t))
        self.assertIn("achados verificáveis, com proveniência",
                      exec_state(t)["success_criteria"])

    def test_c_contagem_nao_entra_neste_caminho(self):
        # valor decidível é P6; «Conta…» não é factual nem pergunta
        self.assertIsNone(self.criterio_resposta(self.corre_real(C, result="3")))

    def test_c2_pergunta_passa_a_valor_decidivel_p6(self):
        # P6: a pergunta tem valor decidível (contagem de directório); a prova
        # é o critério DATA, não o D2 (que exigiria um 2.º caminho independente)
        t = self.corre_real(C2, result="3")
        self.assertIsNone(self.criterio_resposta(t))
        self.assertIn("cálculo/validação de dados confirmado de forma independente",
                      exec_state(t)["success_criteria"])

    def test_conversa_continua_sem_obrigacao(self):
        for pedido in ("Olá, tudo bem?",
                       "Explica em 2 frases o que é uma SQL injection e como a mitigar."):
            with self.subTest(pedido=pedido):
                self.assertIsNone(self.criterio_resposta(self.corre_real(pedido)))

    def test_d_entregavel_sem_obrigacao_redundante(self):
        t = self.corre_real(D)
        self.assertIsNone(self.criterio_resposta(t))
        self.assertEqual(2, len(exec_state(t)["declared_criteria"]))

    def test_copia_e_operacao_nao_resposta(self):
        pedido = "Copia dados.bin para a pasta bk."
        self.assertEqual("DATA", route(pedido).intent)
        self.assertIsNone(self.criterio_resposta(self.corre_real(pedido)))

    def test_leitura_docs_data_nao_ganha_obrigacao(self):
        # o produto é o conteúdo lido; a obrigação exigia caminho independente
        for pedido, intent in (("lê o relatório", "DOCS"), ("lê os dados", "DATA")):
            with self.subTest(pedido=pedido):
                self.assertEqual(intent, route(pedido).intent)
                self.assertIsNone(self.criterio_resposta(self.corre_real(pedido)))


class TestP3PartialDeDominio(unittest.TestCase):
    """P3: o resultado por critério do B2 real era `achados verificáveis, com
    proveniência` PARTIAL, não declarado, e a task saiu COMPLETED."""

    RESPOSTA = "resposta fundamentada em evidência: " + B2[:160]
    OSINT = "achados verificáveis, com proveniência"

    def _gate(self, resultados: dict, declarados: list):
        from agent.contracts import Task
        from agent.verification import Verification, _store, gate_completion
        t = Task(request=B2, working_directory="/tmp")
        st = exec_state(t)
        st["success_criteria"] = list(resultados)
        st["declared_criteria"] = declarados
        for c, status in resultados.items():
            _store(t, Verification(criterion=c, status=status, task_id=t.id))
        v = gate_completion(t)
        return None if v is None else v["completion_state"]

    def test_b2_partial_osint_nao_declarado_nao_completa(self):
        self.assertEqual("PARTIAL", self._gate({self.OSINT: "PARTIAL"}, []))

    def test_b2_resposta_verificada_nao_esconde_o_partial_de_dominio(self):
        self.assertEqual("PARTIAL", self._gate(
            {self.RESPOSTA: "VERIFIED", self.OSINT: "PARTIAL"}, [self.RESPOSTA]))

    def test_partial_nunca_vira_failed(self):
        self.assertNotEqual("FAILED", self._gate({self.OSINT: "PARTIAL"}, []))

    def test_dominio_verificado_completa(self):
        self.assertEqual("COMPLETE", self._gate(
            {self.RESPOSTA: "VERIFIED", self.OSINT: "VERIFIED"}, [self.RESPOSTA]))

    def test_m35_dominio_insufficient_continua_fora(self):
        self.assertIsNone(self._gate({self.OSINT: "INSUFFICIENT"}, []))
        self.assertEqual("COMPLETE", self._gate(
            {self.RESPOSTA: "VERIFIED", self.OSINT: "INSUFFICIENT"}, [self.RESPOSTA]))

    def test_partial_de_criterio_livre_do_planeador_nao_e_material(self):
        livre = "O conteúdo de um.txt foi exibido ao utilizador."
        self.assertIsNone(self._gate({livre: "PARTIAL"}, []))


if __name__ == "__main__":
    unittest.main()

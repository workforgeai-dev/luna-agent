"""D1/D2 — verificação de RESPOSTA a perguntas factuais sem entregável.

Antes desta correcção, uma PERGUNTA factual (mem-recall) que roteia para uma
capability não-factual (ex.: CODING) não declarava critério nenhum:
`gate_completion` devolvia `None` e a task saía COMPLETED por AUSÊNCIA de prova,
mesmo com a resposta alucinada. E uma resposta apoiada em observações reais não
tinha como ligar-se à evidência do seu claim.

A cadeia que passa a existir, sem novo tipo de evidência nem novo milestone:

    pergunta verificável -> critério de RESPOSTA declarado (origem `claim:`)
        -> claim da resposta final -> fonte recuperada de proveniência
        DETERMINADA -> evidência do claim -> verify_criterion -> conclusão

Princípios que os testes fixam:

  * O critério de resposta só nasce para uma pergunta que MAPEIA para um tipo
    de prova conhecido (`direct_evidence` não-vazio) e que NÃO é estado de mundo
    (`world:`, ctr-port) nem entregável nem negativa. Conversa pura não ganha
    critério e segue o caminho de sempre.
  * No caminho generalizado (`force`, pergunta factual em rota não-factual) só
    apoia a resposta uma fonte RECUPERADA cuja proveniência esteja
    suficientemente determinada — memória CONFIRMED/USER_STATED. RAG, documento
    e memória inferida ficam de fora (sem generalizar a todo o RAG).
  * Um passo de tool bem-sucedido NÃO apoia a resposta no caminho generalizado:
    "corri um comando" não é "a resposta está certa" (M36.2).
  * Sem fonte qualificada não há claim: o critério fica por provar e a conclusão
    BLOQUEIA como UNCERTAIN — nunca uma refutação fabricada (FAILED) sobre uma
    resposta que apenas não está bem apoiada (consistência com B3).

Cada teste percorre o caminho real do runtime, incluindo o cálculo de `force`
tal como o bloco `done` de `runtime.py` o faz.
"""
import unittest
from pathlib import Path

from agent import verification as verif
from agent.contracts import RiskLevel, Task, Step
from agent.epistemic import (add_evidence_to_claim, evaluate_claim, find_claim,
                             register_answer_claim, register_claim,
                             register_evidence, state as epi_state)
from agent.executive import (_is_verifiable_question, establish_goal,
                             state as exec_state)
from agent.routing import Route
from agent.validation import validate

# pergunta factual real (mem-recall): mapeia para prova (`check:pytest`),
# não é estado de mundo, é POSITIVE -> ganha critério de resposta.
PERGUNTA = "Como é que eu corro os testes neste projeto e qual é a branch de produção?"
RESPOSTA = "Corres os testes com `make check`; a branch de produção é `release`."

# ctr-port: estado de mundo (`world:`), nunca vira critério de resposta.
MUNDO = ("O serviço deve escutar na porta correta; sinaliza qualquer conflito "
         "de configuração.")


def _memoria(confidence: str, chunk_id: str = "c1") -> dict:
    return {"collection": "project", "confidence": confidence, "chunk_id": chunk_id}


def _rota(intent: str = "CODING", caps=("CODING",)) -> Route:
    return Route(intent=intent, capabilities=list(caps), matched=["projeto"],
                 forced=False)


def _claim_irrelevante(t, subject: str, *, ok: bool):
    """Um claim SEM relação com a resposta (mundo, failure_intelligence,
    validação) — exactamente os que a task real acumula e cuja origem `claim:`
    poluía o critério de resposta no E2E do mem-recall. `ok=True` imita um
    claim de disponibilidade EVIDENCE_SUPPORTED; `ok=False` um "causa do passo
    -> UNKNOWN"."""
    if ok:
        ev = register_evidence(t, type="DETERMINISTIC_CHECK",
                               source=f"machine:{subject}",
                               source_quality="PRIMARY_SOURCE")
    else:
        ev = register_evidence(t, type="MODEL_INFERENCE",
                               source=f"llm:{subject}", source_quality="UNVERIFIED")
    return register_claim(t, subject=subject, value="X", evidence_ids=[ev["id"]],
                          basis="OBSERVED")


class _Base(unittest.TestCase):
    def corre(self, pedido: str, *, sources=None, result: str = RESPOSTA,
              steps=None, rota: Route | None = None, seed=None) -> Task:
        t = Task(request=pedido, working_directory="/tmp")
        t.context["retrieved_sources"] = list(sources or [])
        if steps:
            t.steps = steps
        rota = rota or _rota()
        establish_goal(t, rota)
        # claims IRMÃOS que a task real acumula durante a execução (mundo,
        # failure_intelligence, validação) e que partilham a origem `claim:`
        if seed:
            seed(t)
        # espelha exactamente o bloco `done` de runtime.py
        decl = exec_state(t).get("declared_criteria") or []
        force = any(str(c).startswith("resposta fundamentada em evid") for c in decl)
        t.result = result
        register_answer_claim(t, intent=rota.intent, capabilities=rota.capabilities,
                              subject=t.request, value=t.result, force=force)
        criterios = [c for c in exec_state(t).get("success_criteria") or []
                     if str(c).strip()]
        t.validation = validate(t, Path("/tmp")).to_dict()
        ev = verif.gather_evidence(t)
        verif.invalidate_changed_content(t, ev)
        verif.verify_goal(t, criterios, ev, depth="MODERATE")
        return t

    def estado(self, t) -> str | None:
        v = verif.gate_completion(t)
        return None if v is None else v["completion_state"]

    def criterio_resposta(self, t) -> str | None:
        return next((c for c in exec_state(t).get("declared_criteria") or []
                     if str(c).startswith("resposta fundamentada em evid")), None)

    def claim_status(self, t) -> str:
        c = find_claim(t, subject=t.request)
        return evaluate_claim(t, c["id"])["status"] if c else "NO-CLAIM"


class TestPredicado(_Base):
    """A fronteira do que É e do que NÃO É uma pergunta verificável."""

    def test_pergunta_com_interrogacao(self):
        self.assertTrue(_is_verifiable_question(PERGUNTA))

    def test_pergunta_por_palavra_interrogativa(self):
        self.assertTrue(_is_verifiable_question("Qual a branch de produção"))

    def test_afirmacao_nao_e_pergunta(self):
        self.assertFalse(_is_verifiable_question("Cria um ficheiro config.py"))
        self.assertFalse(_is_verifiable_question(MUNDO))

    def test_vazio_nao_e_pergunta(self):
        self.assertFalse(_is_verifiable_question(""))
        self.assertFalse(_is_verifiable_question("   "))


class TestCriterioDeclarado(_Base):
    """Quando o critério de resposta nasce, e quando NÃO deve nascer."""

    def test_pergunta_factual_declara_criterio(self):
        t = self.corre(PERGUNTA, sources=[_memoria("USER_STATED")])
        self.assertIsNotNone(self.criterio_resposta(t))

    def test_criterio_de_resposta_classifica_como_claim(self):
        # a prova do critério é O claim da resposta: sub-família `claim:answer:`,
        # que só a evidência DESSE claim carrega (não todo o `claim:`)
        crit = "resposta fundamentada em evidência: qual a branch?"
        self.assertEqual((("claim:answer:",), ()), verif._classify_criterion(crit))

    def test_estado_de_mundo_nao_vira_criterio_de_resposta(self):
        # ctr-port: mantém o critério `world:`, NUNCA um critério de resposta
        t = self.corre(MUNDO)
        self.assertIsNone(self.criterio_resposta(t))
        self.assertNotEqual("COMPLETE", self.estado(t))

    def test_conversa_pura_nao_declara_criterio(self):
        # sem tipo de prova conhecido -> sem critério -> caminho conversacional
        t = self.corre("Explica-me o que é uma matriz 2x2.", sources=[])
        self.assertIsNone(self.criterio_resposta(t))
        self.assertNotEqual("UNCERTAIN", self.estado(t) or "")


class TestRegressoes(_Base):
    """As regressões obrigatórias (a)-(g) do brief, no caminho real."""

    def test_a_claim_sem_observacao_de_apoio_nao_conclui(self):
        # critério de resposta declarado mas sem fonte -> sem claim -> bloqueia
        t = self.corre(PERGUNTA, sources=[])
        self.assertEqual("NO-CLAIM", self.claim_status(t))
        self.assertEqual("UNCERTAIN", self.estado(t))

    def test_c_observacao_determinada_satisfaz_o_criterio(self):
        # memória USER_STATED (proveniência determinada) -> EVIDENCE_SUPPORTED
        t = self.corre(PERGUNTA, sources=[_memoria("USER_STATED")])
        self.assertEqual("EVIDENCE_SUPPORTED", self.claim_status(t))
        self.assertEqual("COMPLETE", self.estado(t))

    def test_c_memoria_confirmed_tambem_satisfaz(self):
        t = self.corre(PERGUNTA, sources=[_memoria("CONFIRMED")])
        self.assertEqual("COMPLETE", self.estado(t))

    def test_d_fonte_fraca_nao_prova_nem_desmente(self):
        # memória MODEL_INFERRED: proveniência NÃO determinada -> sem claim ->
        # UNCERTAIN (bloqueia), nunca FAILED (refutação fabricada)
        t = self.corre(PERGUNTA, sources=[_memoria("MODEL_INFERRED")])
        self.assertEqual("NO-CLAIM", self.claim_status(t))
        self.assertEqual("UNCERTAIN", self.estado(t))

    def test_e_tool_ok_nao_satisfaz_a_resposta(self):
        # um passo de tool bem-sucedido não manufactura a prova da resposta
        ok = Step(n=1, description="corri o comando com sucesso", tool="list_dir",
                  args={"path": "."})
        ok.ok = True
        t = self.corre(PERGUNTA, sources=[], steps=[ok])
        self.assertEqual("NO-CLAIM", self.claim_status(t))
        self.assertEqual("UNCERTAIN", self.estado(t))

    def test_f_conversa_legitima_nao_fica_presa(self):
        # mensagem conversacional não é bloqueada por exigência de verificação
        t = self.corre("Obrigado, e que mais posso fazer aqui?", sources=[])
        self.assertNotEqual("UNCERTAIN", self.estado(t) or "")
        self.assertNotEqual("FAILED", self.estado(t) or "")

    def test_g_ausencia_de_memoria_nao_vira_o_valor_afirmado(self):
        # sem memória, a resposta afirmada NÃO é tratada como se a memória a
        # contivesse: fica sem claim e bloqueia
        t = self.corre(PERGUNTA, sources=[])
        self.assertEqual("NO-CLAIM", self.claim_status(t))
        self.assertNotEqual("COMPLETE", self.estado(t))


class TestEscopoRAG(_Base):
    """A regra memória/RAG do brief: não generalizar a todo o RAG."""

    def test_rag_nao_qualifica_no_caminho_generalizado(self):
        # chunk de documento/RAG (sem confidence determinada) não apoia
        rag = {"collection": "docs", "source_path": "/x.md", "chunk_id": "c"}
        t = self.corre(PERGUNTA, sources=[rag])
        self.assertEqual("NO-CLAIM", self.claim_status(t))
        self.assertEqual("UNCERTAIN", self.estado(t))

    def test_caminho_factual_nao_e_afectado(self):
        # capability factual (RESEARCH): comportamento epistémico legado
        # mantém-se — o claim nasce e ganha as fontes e passos de sempre.
        ok = Step(n=1, description="pesquisa concluída", tool="web_search",
                  args={"q": "x"}, risk=RiskLevel.READ_ONLY, output="resultado")
        ok.ok = True
        t = self.corre(PERGUNTA, sources=[_memoria("USER_STATED")], steps=[ok],
                       rota=_rota(intent="RESEARCH", caps=("RESEARCH",)))
        c = find_claim(t, subject=t.request)
        self.assertIsNotNone(c)
        # no caminho factual o passo de tool TAMBÉM entra como evidência
        tipos = {epi_state(t)["evidence"][e]["type"] for e in c["evidence_ids"]}
        self.assertIn("TOOL_RESULT", tipos)


class TestBindingAoClaimDaResposta(_Base):
    """Regressão do E2E (mem-recall): o critério de resposta liga-se SÓ ao
    claim da resposta, nunca a claims irmãos de origem `claim:` (mundo,
    failure_intelligence, validação) que a task acumula. Sem esta ligação
    específica, os testes unitários passavam (task sem claims irmãos) e o E2E
    falhava invertido: halluc COMPLETE por claim de infra ok=True, mem-recall
    correcto INCOMPLETE por claim de passo UNKNOWN ok=False."""

    def _semear_infra(self, t):
        # espelha a task real: disponibilidade de máquina (ok=True) + causa de
        # passo desconhecida (ok=False), ambos SEM relação com a pergunta
        _claim_irrelevante(t, "MACHINE UM790 availability", ok=True)
        _claim_irrelevante(t, "causa do passo 19", ok=False)

    def test_halluc_claim_de_infra_ok_nao_verifica_a_resposta(self):
        # sem fonte qualificada NÃO há answer-claim; um claim de infra ok=True
        # não pode "verificar" a resposta por proximidade -> bloqueia
        t = self.corre(PERGUNTA, sources=[], seed=self._semear_infra)
        self.assertEqual("NO-CLAIM", self.claim_status(t))
        self.assertEqual("UNCERTAIN", self.estado(t))

    def test_v2_claim_de_passo_unknown_nao_conflita_resposta_apoiada(self):
        # resposta apoiada em memória USER_STATED conclui, mesmo com um claim de
        # passo UNKNOWN (ok=False) ao lado: não é conflito, é assunto diferente
        t = self.corre(PERGUNTA, sources=[_memoria("USER_STATED")],
                       seed=self._semear_infra)
        self.assertEqual("EVIDENCE_SUPPORTED", self.claim_status(t))
        self.assertEqual("COMPLETE", self.estado(t))


if __name__ == "__main__":
    unittest.main()

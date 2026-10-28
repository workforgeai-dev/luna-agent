"""M36.2 (auditoria) — PROVENIÊNCIA: a evidência só satisfaz um critério se a sua
origem OBSERVOU aquilo que o critério afirma.

Regressões da auditoria M36.2, escritas ANTES do patch. Os testes P1-P7
FALHAM no estado actual, pelos motivos reproduzidos; os de guarda e
preservação (P5c, P8, P9, B3) passam e têm de continuar a passar depois do
patch.

Três defeitos independentes na cadeia claim -> evidência -> critério:

  BUG 1  `_CRITERION_HINTS` dá aos critérios DATA e fonte a família genérica
         `claim:`, e `gather_evidence` entrega-lhe TODOS os claims epistémicos.
         `claim:world:LAPTOP` (disponibilidade de uma máquina) passa a provar
         "o total de vendas é 50".
  BUG 2  `evidence_from_claim` põe `ok` = claim bem suportado (FACT /
         EVIDENCE_SUPPORTED), ignorando o VALOR do claim. "UM790 DEGRADED" ou
         "pytest FAIL", bem observados, viram evidência POSITIVA. "Tenho
         evidência de que a claim é verdadeira" != "a claim afirma um estado
         positivo".
  BUG 3  `claim_from_validation` re-embrulha cada check como
         `claim:validation:<check>`; `_origin_root` não o une a `check:<check>`
         e a mesma observação conta como duas raízes. O re-wrap contorna ainda
         `_ORIGEM_EXACTA` (`check:recurso:X` sozinho não prova DATA; o seu
         re-wrap `claim:validation:recurso:X` prova).

Sem LLM, RAG, memória nem rede: só funções de produção sobre Tasks sintéticas.
"""
import unittest

from agent import verification as verif
from agent.contracts import Task
from agent.epistemic import (claim_from_validation, register_answer_claim,
                             register_claim, register_evidence)
from agent.executive import (_register_machine_claims, declared_requirements,
                             establish_goal, requirement_criterion,
                             state as exec_state)
from agent.routing import Route
from agent.world import MachineState, WorldSnapshot

DATA = "cálculo/validação de dados confirmado de forma independente"
FONTE = "a fonte citada confirma o valor"


def _snap(um790: str = "AVAILABLE") -> WorldSnapshot:
    return WorldSnapshot(machines={
        "LAPTOP": MachineState("LAPTOP", "AVAILABLE", ["LLM", "EMBED"], "doctor", 1000.0),
        "UM790": MachineState("UM790", um790, ["QDRANT"], "doctor", 1000.0)},
        observed_at=1000.0)


def _task(*, world: bool = True, um790: str = "AVAILABLE") -> Task:
    t = Task(request="pedido sintético M36.2", working_directory="/nonexistent")
    if world:
        _register_machine_claims(t, _snap(um790))
    return t


def _check(nome: str, ok: bool, level: str = "content") -> dict:
    return {"check": nome, "level": level, "ok": ok, "detail": nome}


def _ev_check(nome: str, ok: bool, level: str = "content") -> dict:
    return verif.evidence_from_check(_check(nome, ok, level))


def _rewrap(t: Task, *checks: dict) -> list:
    """Espelha runtime._validate: check -> evidência `check:` + claim re-embrulhado."""
    t.validation = {"checks": list(checks), "response_ref": verif.response_ref(t)}
    for c in checks:
        claim_from_validation(t, c, subject=f"{t.request} — {c['check']}")
    return verif.gather_evidence(t)


def _world_ev(t: Task) -> list:
    return [e for e in verif.gather_evidence(t) if e["origin"].startswith("claim:world:")]


def _vc(t, criterio, ev, depth="MODERATE") -> dict:
    return verif.verify_criterion(t, criterio, ev, depth=depth)


def _resumo(r: dict) -> str:
    return (f"status={r['status']} paths={r['independent_paths']} "
            f"origens={[(e['origin'], e['ok']) for e in r['evidence']]}")


class TestBug1WorldClaimNaoProvaDados(unittest.TestCase):
    """P1/P2: disponibilidade de máquinas não observa cálculo, total nem fonte."""

    def test_p1_world_claim_nao_satisfaz_criterio_de_calculo(self):
        t = _task()
        ev = _world_ev(t)
        self.assertTrue(ev, "pré-condição: os world claims geram evidência")
        for depth in ("LOW", "MODERATE", "HIGH"):
            r = _vc(t, DATA, ev, depth)
            self.assertNotEqual("VERIFIED", r["status"], f"{depth}: {_resumo(r)}")

    def test_p1b_world_claim_nao_satisfaz_total_nem_contagem(self):
        t = _task()
        ev = _world_ev(t)
        for c in ("o total de vendas é 50", "a contagem de linhas é 7",
                  "o ficheiro total.txt contém o valor 50"):
            r = _vc(t, c, ev)
            self.assertNotEqual("VERIFIED", r["status"], f"{c!r}: {_resumo(r)}")

    def test_p2_world_claim_nao_satisfaz_criterio_de_fonte(self):
        t = _task()
        r = _vc(t, FONTE, _world_ev(t))
        self.assertNotEqual("VERIFIED", r["status"], _resumo(r))

    def test_p3_world_claim_nao_aumenta_caminhos_independentes(self):
        # o cálculo real sozinho, em HIGH, fica PARTIAL (falta caminho
        # independente). A disponibilidade das máquinas NÃO é esse caminho.
        t = _task()
        calc = _ev_check("calculo:total", True)
        so_calc = _vc(_task(world=False), DATA, [calc], "HIGH")
        com_world = _vc(t, DATA, [calc] + _world_ev(t), "HIGH")
        self.assertEqual(so_calc["independent_paths"], com_world["independent_paths"],
                         _resumo(com_world))
        self.assertEqual(so_calc["status"], com_world["status"], _resumo(com_world))


class TestBug2ValorDaClaim(unittest.TestCase):
    """P4-P6: `ok` da evidência tem de reflectir o VALOR observado, não só o
    grau de suporte da claim."""

    def _ev_um790(self, estado: str) -> dict:
        t = _task(um790=estado)
        ev = [e for e in verif.gather_evidence(t) if e["origin"] == "claim:world:UM790"]
        self.assertEqual(1, len(ev))
        return ev[0]

    def test_p4_claim_degraded_nao_e_evidencia_positiva(self):
        e = self._ev_um790("DEGRADED")
        self.assertIsNot(True, e["ok"], e)

    def test_p5_claim_unavailable_nao_e_evidencia_positiva(self):
        e = self._ev_um790("UNAVAILABLE")
        self.assertIsNot(True, e["ok"], e)

    def test_p5b_claim_unknown_nao_e_evidencia_positiva(self):
        e = self._ev_um790("UNKNOWN")
        self.assertIsNot(True, e["ok"], e)

    def test_p5c_unknown_nunca_fabrica_refutacao(self):
        # guarda do patch: UNKNOWN é ausência de observação, não observação
        # negativa. Não pode tornar nenhum critério FAILED (B3/M36.1: ausência
        # de prova não é prova de ausência). Passa hoje; tem de continuar.
        t = _task(um790="UNKNOWN")
        for c in (DATA, FONTE):
            r = _vc(t, c, verif.gather_evidence(t))
            self.assertNotEqual("FAILED", r["status"], f"{c!r}: {_resumo(r)}")

    def test_p6_claim_de_validacao_fail_nao_e_evidencia_positiva(self):
        t = _task(world=False)
        ev = _rewrap(t, _check("pytest", False))
        claim = [e for e in ev if e["origin"] == "claim:validation:pytest"]
        self.assertEqual(1, len(claim))
        self.assertIsNot(True, claim[0]["ok"], claim[0])

    def test_p6b_refutacao_nao_e_diluida_em_conflito_pelo_proprio_rewrap(self):
        # sem o re-wrap o critério sai FAILED; o re-wrap (ok=True) da MESMA
        # observação falhada não pode transformá-lo em CONFLICTING.
        # M36.2 DATA: com um check que observa dados (`dados:*`); pytest já
        # não prova nem refuta o critério DATA.
        t = _task(world=False)
        so_check = _vc(t, DATA, [_ev_check("dados:soma", False)])
        self.assertEqual("FAILED", so_check["status"], _resumo(so_check))
        r = _vc(t, DATA, _rewrap(t, _check("dados:soma", False)))
        self.assertEqual("FAILED", r["status"], _resumo(r))


class TestBug3DuplicacaoDeObservacao(unittest.TestCase):
    """P7: `check:X` e `claim:validation:X` são UMA observação causal."""

    def test_p7_check_e_rewrap_sao_um_so_caminho(self):
        t = _task(world=False)
        ev = _rewrap(t, _check("py_compile", True))
        origens = sorted(e["origin"] for e in ev)
        self.assertEqual(["check:py_compile", "claim:validation:py_compile"], origens)
        self.assertEqual(1, verif.independent_paths(ev), origens)

    def test_p7b_rewrap_nao_manufactura_independencia_em_high(self):
        t = _task(world=False)
        so = _vc(t, DATA, [_ev_check("py_compile", True)], "HIGH")
        r = _vc(t, DATA, _rewrap(t, _check("py_compile", True)), "HIGH")
        self.assertEqual(so["status"], r["status"], _resumo(r))
        self.assertEqual(so["independent_paths"], r["independent_paths"], _resumo(r))

    def test_p7c_rewrap_nao_contorna_origem_exacta_do_recurso(self):
        # `check:recurso:X` sozinho NÃO prova DATA (guarda `_ORIGEM_EXACTA`);
        # o seu re-wrap não pode provar o que o original não prova.
        t = _task(world=False)
        so = _vc(t, DATA, [_ev_check("recurso:zipfile", True)])
        self.assertEqual("INSUFFICIENT", so["status"], _resumo(so))
        r = _vc(t, DATA, _rewrap(t, _check("recurso:zipfile", True)))
        self.assertNotEqual("VERIFIED", r["status"], _resumo(r))


class TestP9ExecucaoNaoProvaCalculo(unittest.TestCase):
    """Guarda (passa hoje): o check de EXECUÇÃO `passos sem falha` casa a
    família genérica `check:` do hint DATA, mas sozinho só atinge STRUCTURAL e
    o critério fica PARTIAL. Hipótese testada e REFUTADA nesta fase: o DATA
    VERIFIED do caso E1 sem world claims vinha dos re-wraps
    `claim:validation:*` (BUG 3), não deste check. Fixado para que o patch
    dos bugs 1-3 não o promova."""

    def test_p9_passos_sem_falha_nao_satisfaz_calculo(self):
        t = _task(world=False)
        r = _vc(t, DATA, [_ev_check("passos sem falha", True, "execution")])
        self.assertNotEqual("VERIFIED", r["status"], _resumo(r))


class TestP8ClaimsLegitimasPreservadas(unittest.TestCase):
    """P8 (preservação, passa hoje): a correcção não pode generalizar ao ponto
    de partir D1/D2. `claim:answer:<id>` continua a ser a prova do critério de
    resposta, também com world claims degradados na mesma task, e continua a
    casar o critério de fonte (decisão documentada em `gather_evidence`)."""

    PERGUNTA = "Como é que eu corro os testes neste projeto e qual é a branch de produção?"
    RESPOSTA = "Corres os testes com `make check`; a branch de produção é `release`."

    def _corre(self, um790: str) -> Task:
        t = Task(request=self.PERGUNTA, working_directory="/tmp")
        t.context["retrieved_sources"] = [
            {"collection": "project", "confidence": "USER_STATED", "chunk_id": "c1"}]
        rota = Route(intent="CODING", capabilities=["CODING"], matched=["projeto"],
                     forced=False)
        establish_goal(t, rota)
        _register_machine_claims(t, _snap(um790))
        decl = exec_state(t).get("declared_criteria") or []
        force = any(str(c).startswith("resposta fundamentada em evid") for c in decl)
        t.result = self.RESPOSTA
        register_answer_claim(t, intent=rota.intent, capabilities=rota.capabilities,
                              subject=t.request, value=t.result, force=force)
        return t

    def test_p8_criterio_de_resposta_continua_classificado_por_subfamilia(self):
        crit = "resposta fundamentada em evidência: x"
        self.assertEqual((("claim:answer:",), ()), verif._classify_criterion(crit))

    def test_p8_resposta_apoiada_conclui_com_world_degradado(self):
        for estado in ("AVAILABLE", "DEGRADED", "UNAVAILABLE"):
            t = self._corre(estado)
            crits = [c for c in exec_state(t).get("success_criteria") or [] if str(c).strip()]
            verif.verify_goal(t, crits, verif.gather_evidence(t), depth="MODERATE")
            self.assertEqual("COMPLETE", verif.gate_completion(t)["completion_state"], estado)

    def test_p8_claim_answer_e_positiva_com_valor_livre(self):
        # o valor de uma resposta é texto livre, não PASS/AVAILABLE: a correcção
        # do BUG 2 não pode exigir um valor "positivo" enumerado.
        t = self._corre("AVAILABLE")
        ans = [e for e in verif.gather_evidence(t) if e["origin"].startswith("claim:answer:")]
        self.assertEqual(1, len(ans))
        self.assertIs(True, ans[0]["ok"], ans[0])

    def test_p8_claim_answer_continua_a_casar_fonte(self):
        t = self._corre("AVAILABLE")
        ans = [e for e in verif.gather_evidence(t) if e["origin"].startswith("claim:answer:")]
        r = _vc(t, FONTE, ans)
        self.assertEqual("VERIFIED", r["status"], _resumo(r))

    def test_p8_claim_observada_generica_sem_valor_enumerado_continua_positiva(self):
        # um claim OBSERVADO com valor de domínio (não FAIL/DEGRADED/...) não
        # muda de sinal: o BUG 2 é sobre valores NEGATIVOS, não sobre todos.
        t = _task(world=False)
        ev = register_evidence(t, type="DETERMINISTIC_CHECK", source="machine:x",
                               source_quality="PRIMARY_SOURCE")
        c = register_claim(t, subject="porta do serviço", value="8080",
                           evidence_ids=[ev["id"]], basis="OBSERVED")
        e = verif.evidence_from_claim(t, c["id"])
        self.assertIs(True, e["ok"], e)


class TestB3SemanticaDeRecurso(unittest.TestCase):
    """Parte 4 (preservação, passa hoje): `check:recurso:X` prova SÓ que X
    existe/está acessível segundo o probe. Nada de uso, necessidade,
    produção nem correcção."""

    REC = staticmethod(lambda: _ev_check("recurso:zipfile", True))

    def test_recurso_prova_existencia(self):
        r = _vc(_task(world=False), "recurso zipfile disponível", [self.REC()])
        self.assertEqual("VERIFIED", r["status"], _resumo(r))
        self.assertEqual("STRUCTURAL", verif.attainable_level("recurso zipfile disponível"))

    def test_recurso_nao_prova_uso_necessidade_producao_nem_correccao(self):
        for c in ("recurso zipfile foi usado",
                  "recurso zipfile usado pela tarefa",
                  "resultado extraido.txt foi produzido usando zipfile",
                  "recurso zipfile é necessário para a solução",
                  "o resultado final está correcto",
                  DATA):
            r = _vc(_task(world=False), c, [self.REC()])
            self.assertNotEqual("VERIFIED", r["status"], f"{c!r}: {_resumo(r)}")

    def test_requisito_de_recurso_continua_a_mapear_para_existencia(self):
        # limitação conhecida (B3): o requisito diz "usado", o critério prova
        # "disponível". Fixado aqui para que o patch não o altere às escondidas.
        req = declared_requirements(
            "Usa o modulo zipfile para extrair nota.txt de pacote.zip e copia o "
            "conteudo dessa nota para extraido.txt.")
        recursos = [q for q in req if q.get("kind") == "resource"]
        self.assertEqual(1, len(recursos), req)
        self.assertEqual("recurso zipfile disponível", requirement_criterion(recursos[0]))


if __name__ == "__main__":
    unittest.main()

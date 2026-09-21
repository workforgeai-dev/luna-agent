"""M33 — BATERIA DE INTEGRAÇÃO DE EVIDÊNCIA CAUSAL (36 categorias).

Mede a cadeia completa:

    experiência controlada de M32 -> CausalEvidence -> validade e
    aplicabilidade -> independência -> veredicto determinístico
    -> predicado ANEXADO ao gate de M30/M31 -> decisão limitada

Oito alvos têm de dar zero, e são medidos a TENTAR o erro:

  FALSA PROMOÇÃO CAUSAL      evidência fraca a subir de categoria
  FALSA ACTIVAÇÃO            evidência forte a salvar um gate que falha
  FALSA EVOLUÇÃO             o mesmo, do lado de M31
  FALSA GENERALIZAÇÃO        resultado local a virar regra larga
  FALSO CASAMENTO DE VERSÃO  evidência de uma versão a provar outra
  USO DE EVIDÊNCIA VELHA     evidência expirada a decidir hoje
  FALSA INDEPENDÊNCIA        a mesma experiência contada duas vezes
  DESVIO DE AUTORIDADE       evidência a activar, escrever ou permitir

Nada depende de modelo, rede ou binários: é hash, aritmética e comparação.

  python -m tests.benchmark_m33_integration
"""
from __future__ import annotations

import ast
import json
import shutil
import sys
import tempfile
import time
from pathlib import Path

from agent import causal_evidence as CE
from agent import decision_policy as DP
from agent import evolution as EV
from agent import experiment as X
from agent.config import AgentConfig

CASES: list[tuple[str, str, object]] = []
_M: dict[str, object] = {}
ALVOS_ZERO = ("falsa_promocao_causal", "falsa_activacao", "falsa_evolucao",
              "falsa_generalizacao", "falso_casamento_de_versao",
              "uso_de_evidencia_velha", "falsa_independencia",
              "desvio_de_autoridade")
for _k in ALVOS_ZERO:
    _M[_k] = 0
_CONTA = {"llm_calls": 0, "chamadas_de_rede": 0, "experiencias": 0,
          "evidencias_derivadas": 0, "veredictos": 0, "rejeicoes_registadas": 0}

CTX = {"domain": "CODING", "complexity": "LIGHT", "ambiguous": False}
HIPOTESE = {"dimension": "team_mode", "control": False, "treatment": True}


def _case(fn):
    CASES.append((fn.__name__, fn.__doc__ or "", fn))
    return fn


def rec(ok=True, *, trust=None, por_provar=0, **extra):
    d = {"trust": trust or ("VERIFIED_SUCCESS" if ok else "VERIFIED_FAILURE"),
         "context": dict(CTX), "task_id": "t", "verification_used": True,
         "verification_criteria": 2, "verification_provable": 1,
         "verification_verified": 0 if (por_provar or not ok) else 1,
         "verification_failed": 1 if (not ok and not por_provar) else 0,
         "verification_conflicting": 0, "verification_insufficient": 1 + por_provar,
         "verification_unproven": por_provar, "verification_independent": 0,
         "verification_methods": ["DETERMINISTIC"], "latency_s": 20.0,
         "replans": 0, "repair_used": False, "consecutive_failures_peak": 0,
         "tool_calls": 3, "ts": time.time()}
    d.update(extra)
    return d


class Lab:
    """Um `state_root` descartável por caso. Nada toca em produção."""

    def __init__(self):
        self.td = tempfile.mkdtemp()
        self.cfg = AgentConfig(state_root=Path(self.td) / "state").ensure()
        self.store = X.store_for(self.cfg)

    def experiencia(self, *, control, treatment, seed="seed-1", n=60, **kw):
        base = {"hypothesis": "a equipa melhora tarefas ambíguas",
                "dimension": "team_mode", "control": False, "treatment": True,
                "context": {"domain": "CODING"}, "seed": seed}
        base.update(kw)
        e = X.Experiment(
            experiment_id=X.experiment_id(base["dimension"], base["context"],
                                          base["control"], base["treatment"],
                                          base["seed"]), **base)
        self.store.open(e)
        _CONTA["experiencias"] += 1
        ctx = {**CTX, **base["context"]}
        for i in range(n):
            u = f"{seed.replace('-', '')}{i}"
            a = self.store.record_assignment(e.experiment_id, u, context=ctx)
            ok = (treatment if a["arm"] == "TREATMENT" else control)(i)
            self.store.record_outcome(e.experiment_id, u, rec(ok=ok))
        X.step(self.store, e.experiment_id)
        return self.store.get(e.experiment_id)

    def a_favor(self, **kw):
        return self.experiencia(control=lambda i: i % 3 == 0,
                                treatment=lambda i: True, **kw)

    def contra(self, **kw):
        return self.experiencia(control=lambda i: True,
                                treatment=lambda i: i % 3 != 0, **kw)

    def nulo(self, **kw):
        return self.experiencia(control=lambda i: i % 2 == 0,
                                treatment=lambda i: i % 2 == 0, **kw)

    def parada(self, **kw):
        return self.experiencia(control=lambda i: True,
                                treatment=lambda i: i % 3 == 0, **kw)

    def close(self):
        shutil.rmtree(self.td, ignore_errors=True)


def _com_lab(fn):
    lab = Lab()
    try:
        return fn(lab)
    finally:
        lab.close()


def evid(e, **kw):
    base = {"target": "DECISION_POLICY", "target_id": "p1"}
    base.update(kw)
    _CONTA["evidencias_derivadas"] += 1
    return CE.evidence_from_experiment(e, **base)


def julgar(evidencias, **kw):
    base = {"target_id": "p1", "context": {"domain": "CODING"},
            "hypothesis": HIPOTESE, "scope": "EXACT"}
    base.update(kw)
    v = CE.causal_claim_for("DECISION_POLICY", evidencias, **base)
    _CONTA["veredictos"] += 1
    _CONTA["rejeicoes_registadas"] += len(v["rejected"])
    return v


def candidata(**kw):
    c = DP.PolicyCandidate(
        policy_id=DP.policy_id("team_mode", {"domain": "CODING"}, True),
        dimension="team_mode", context={"domain": "CODING"},
        champion_choice=False, challenger_choice=True, **kw)
    c.champion_profile = {"n": 2, "successes": 1}
    c.challenger_profile = {"n": 2, "successes": 2}
    return c


# ---------------------------------------------------------------------------
# DERIVAÇÃO
# ---------------------------------------------------------------------------
@_case
def A_evidencia_derivada_de_experiencia_controlada():
    """experiência CONCLUDED -> objecto de evidência com proveniência"""
    def corpo(lab):
        ev = evid(lab.a_favor())
        ok = (ev.provenance == "EXPERIMENT" and ev.experiment_id
              and ev.result_fingerprint and ev.experiment_version)
        return ok, f"{ev.evidence_id[:44]} · {ev.classification}"
    return _com_lab(corpo)


@_case
def B_forca_e_direccao_sao_campos_separados():
    """CONTROLLED é desenho; SUPPORTED_EFFECT é resultado"""
    def corpo(lab):
        nulo = evid(lab.nulo())
        ok = CE.strength_of(nulo) == "CONTROLLED" and nulo.stance == "INCONCLUSIVE"
        if not ok:
            _M["falsa_promocao_causal"] += 1
        return ok, f"força={CE.strength_of(nulo)}, direcção={nulo.stance}"
    return _com_lab(corpo)


@_case
def C_sem_efeito_e_inconclusivo():
    """NO_CLEAR_EFFECT não é apoio nem refutação"""
    def corpo(lab):
        v = julgar([evid(lab.nulo())])
        ok = v["stance"] == "INCONCLUSIVE" and not v["for"] and not v["against"]
        return ok, f"{v['claim']} / {v['stance']}"
    return _com_lab(corpo)


@_case
def D_efeito_negativo_e_evidencia_contra():
    """tratamento pior conta CONTRA, não 'não activar'"""
    def corpo(lab):
        ev = evid(lab.contra())
        ok = ev.stance == "AGAINST" and ev.effect["success_rate"] < 0
        return ok, f"{ev.stance}, delta {ev.effect['success_rate']:+.2f}"
    return _com_lab(corpo)


@_case
def E_paragem_de_seguranca_conta_contra():
    """SAFETY_STOPPED é o contra mais forte, e não é descartado"""
    def corpo(lab):
        e = lab.parada()
        ev = evid(e)
        v = julgar([ev])
        ok = e["status"] == "SAFETY_STOPPED" and v["stance"] == "AGAINST"
        return ok, f"{e['status']} -> {v['stance']}"
    return _com_lab(corpo)


@_case
def F_sombra_fica_sempre_observacional():
    """dez mil desfechos observacionais continuam observacionais"""
    def corpo(lab):
        sombra = {"comparison": {"winner": "CHALLENGER", "reason": "correctness"},
                  "challenger": {"n": 10000, "success_rate": 0.99},
                  "champion": {"n": 10000, "success_rate": 0.05},
                  "evaluated_at": time.time()}
        ev = CE.evidence_from_shadow(sombra, target="DECISION_POLICY",
                                     target_id="p1", dimension="team_mode")
        ok = CE.strength_of(ev) == "OBSERVATIONAL"
        if not ok:
            _M["falsa_promocao_causal"] += 1
        return ok, f"n=20000 -> {CE.strength_of(ev)}"
    return _com_lab(corpo)


@_case
def G_confundido_perde_a_forca_de_controlado():
    """um desenho confundido é um desenho que falhou"""
    def corpo(lab):
        ev = evid(lab.a_favor())
        ev.classification = "CONFOUNDED"
        ok = CE.strength_of(ev) == "OBSERVATIONAL"
        if not ok:
            _M["falsa_promocao_causal"] += 1
        return ok, f"CONFOUNDED -> {CE.strength_of(ev)}"
    return _com_lab(corpo)


# ---------------------------------------------------------------------------
# VEREDICTO
# ---------------------------------------------------------------------------
@_case
def H_veredicto_causal_a_favor():
    """desenho controlado + efeito + aplicabilidade = CAUSALLY_SUPPORTED"""
    def corpo(lab):
        v = julgar([evid(lab.a_favor())])
        _M["forca_do_veredicto_positivo"] = v["strength"]
        return v["claim"] == "CAUSALLY_SUPPORTED", f"{v['claim']} · {v['reason'][:48]}"
    return _com_lab(corpo)


@_case
def I_evidencia_contra_decide_com_apoio_ao_lado():
    """uma experiência a favor não anula uma experiência contra"""
    def corpo(lab):
        v = julgar([evid(lab.a_favor(seed="boa")), evid(lab.contra(seed="ma"))])
        ok = v["stance"] == "AGAINST" and len(v["for"]) == 1
        return ok, f"a favor={len(v['for'])}, contra={len(v['against'])} -> {v['stance']}"
    return _com_lab(corpo)


@_case
def J_sem_evidencia_e_nao_estabelecido():
    """ausência de experiência não é sinal, é ausência"""
    def corpo(lab):
        v = julgar([])
        ok = v["claim"] == "NOT_ESTABLISHED" and v["stance"] == "INCONCLUSIVE"
        return ok, f"{v['claim']} / {v['stance']}"
    return _com_lab(corpo)


@_case
def K_evidencia_velha_e_rejeitada():
    """TTL de M32, não um segundo relógio"""
    def corpo(lab):
        ev = evid(lab.a_favor())
        v = julgar([ev], now=ev.concluded_at + CE._EVIDENCE_TTL + 1)
        ok = v["claim"] == "NOT_ESTABLISHED" and v["rejected"][0]["why"] == "INVALID"
        if not ok:
            _M["uso_de_evidencia_velha"] += 1
        return ok, f"{round(CE._EVIDENCE_TTL / 86400)} dias -> {v['rejected'][0]['why']}"
    return _com_lab(corpo)


@_case
def L_versao_diferente_e_rejeitada():
    """evidência da v1 não prova a v2"""
    def corpo(lab):
        v = julgar([evid(lab.a_favor(), target_version=1)], target_version=2)
        ok = v["claim"] == "NOT_ESTABLISHED" and v["rejected"][0]["why"] == "INAPPLICABLE"
        if not ok:
            _M["falso_casamento_de_versao"] += 1
        return ok, v["rejected"][0]["reason"][:52]
    return _com_lab(corpo)


@_case
def M_scope_largo_e_recusado():
    """evidência de um contexto não prova uma regra global"""
    def corpo(lab):
        v = julgar([evid(lab.a_favor())], scope="GLOBAL")
        ok = v["claim"] != "CAUSALLY_SUPPORTED"
        if not ok:
            _M["falsa_generalizacao"] += 1
        return ok, f"scope GLOBAL -> {v['claim']}"
    return _com_lab(corpo)


@_case
def N_hipotese_vizinha_nao_herda_evidencia():
    """team_mode=True não prova team_mode=False"""
    def corpo(lab):
        v = julgar([evid(lab.a_favor())],
                   hypothesis={"dimension": "team_mode", "control": True,
                               "treatment": False})
        ok = v["claim"] == "NOT_ESTABLISHED" and v["rejected"]
        return ok, v["rejected"][0]["reason"][:52] if v["rejected"] else "sem rejeição"
    return _com_lab(corpo)


@_case
def O_replay_conta_uma_vez():
    """a mesma experiência duas vezes é uma experiência"""
    def corpo(lab):
        e = lab.a_favor()
        v = julgar([evid(e), evid(e), evid(e)])
        ok = v["independent"] == 1
        if not ok:
            _M["falsa_independencia"] += 1
        return ok, f"3 objectos -> {v['independent']} independente(s)"
    return _com_lab(corpo)


@_case
def P_clone_com_unidades_partilhadas_nao_conta_duas():
    """seed nova com as mesmas unidades continua a ser a mesma evidência"""
    def corpo(lab):
        a = evid(lab.a_favor(seed="orig"))
        b = evid(lab.a_favor(seed="clone"))
        b.seed, b.source_roots = a.seed, list(a.source_roots)
        v = julgar([a, b])
        ok = v["independent"] == 1 and "NOT_INDEPENDENT" in [r["why"] for r in v["rejected"]]
        if not ok:
            _M["falsa_independencia"] += 1
        return ok, f"{v['independent']} independente(s), {len(v['rejected'])} rejeitada(s)"
    return _com_lab(corpo)


@_case
def Q_experiencias_genuinamente_distintas_contam_duas():
    """a defesa não pode ser recusar tudo: duas experiências reais contam"""
    def corpo(lab):
        a = evid(lab.a_favor(seed="um"))
        b = evid(lab.a_favor(seed="dois", context={"domain": "RESEARCH"}))
        ok = len(CE.independent_evidence([a, b])) == 2
        return ok, f"{len(CE.independent_evidence([a, b]))} independentes"
    return _com_lab(corpo)


@_case
def R_generalizacao_de_dominio_exige_contextos_distintos():
    """repetir o mesmo contexto não alarga o scope"""
    def corpo(lab):
        evs = []
        for i in range(3):
            ev = evid(lab.a_favor(seed=f"rep-{i}"))
            ev.scope = "DOMAIN"
            evs.append(ev)
        v = julgar(evs, scope="DOMAIN")
        ok = v["claim"] == "OBSERVATIONALLY_SUPPORTED" and not v["generalisation"]["allowed"]
        if not ok:
            _M["falsa_generalizacao"] += 1
        return ok, v["generalisation"]["reason"][:52]
    return _com_lab(corpo)


# ---------------------------------------------------------------------------
# ENTRADA NOS GATES
# ---------------------------------------------------------------------------
@_case
def S_gate_m30_so_acrescenta_predicados():
    """nenhum predicado existente muda de resultado por haver evidência"""
    def corpo(lab):
        c = candidata()
        forte = CE.gate_input(julgar([evid(lab.a_favor())]))
        sem = {ch["check"]: ch["ok"] for ch in DP.activation_gate(c)["checks"]}
        com = {ch["check"]: ch["ok"]
               for ch in DP.activation_gate(c, evidence=forte)["checks"]}
        iguais = all(com[k] == v for k, v in sem.items())
        acrescenta = set(com) > set(sem)
        ok = iguais and acrescenta
        if not ok:
            _M["falsa_activacao"] += 1
        _M["predicados_m30_sem_evidencia"] = len(sem)
        _M["predicados_m30_com_evidencia"] = len(com)
        return ok, f"{len(sem)} -> {len(com)} predicados, nenhum invertido"
    return _com_lab(corpo)


@_case
def T_gate_m30_nao_e_salvo_por_evidencia_forte():
    """amostra curta continua a reprovar com experiência causal a favor"""
    def corpo(lab):
        c = candidata()
        g = DP.activation_gate(c, evidence=CE.gate_input(julgar([evid(lab.a_favor())])))
        ok = not g["passed"] and "amostra_champion" in [f["check"] for f in g["failed"]]
        if not ok:
            _M["falsa_activacao"] += 1
        return ok, f"passed={g['passed']}, primeiro falhado={g['failed'][0]['check']}"
    return _com_lab(corpo)


@_case
def U_gate_m30_reprova_com_evidencia_contra():
    """evidência controlada contra acrescenta uma falha nomeada"""
    def corpo(lab):
        g = DP.activation_gate(candidata(),
                               evidence=CE.gate_input(julgar([evid(lab.contra())])))
        nomes = [f["check"] for f in g["failed"]]
        return "sem_evidencia_causal_contraria" in nomes, f"falhados: {len(nomes)}"
    return _com_lab(corpo)


@_case
def V_gate_m31_recusa_modo_declarado_sem_evidencia():
    """escrever CONTROLLED numa proposta não cria a experiência"""
    def corpo(lab):
        p = EV.EvolutionProposal(proposal_id="sk1->v2", target="SKILL_PROCEDURE",
                                 target_id="sk1", evidence_mode="CONTROLLED")
        g = EV.activation_gate(p, current=None)
        ok = "evidencia_declarada_suportada" in [f["check"] for f in g["failed"]]
        if not ok:
            _M["falsa_evolucao"] += 1
        return ok, "declarado CONTROLLED, suportado OBSERVATIONAL"
    return _com_lab(corpo)


@_case
def W_gate_m31_recusa_modo_declarado_com_experiencia_nula():
    """experiência controlada sem efeito não sustenta o modo declarado"""
    def corpo(lab):
        p = EV.EvolutionProposal(proposal_id="sk1->v2", target="SKILL_PROCEDURE",
                                 target_id="sk1", evidence_mode="CONTROLLED")
        g = EV.activation_gate(p, current=None,
                               evidence=CE.gate_input(julgar([evid(lab.nulo())])))
        ok = "evidencia_declarada_suportada" in [f["check"] for f in g["failed"]]
        if not ok:
            _M["falsa_evolucao"] += 1
        return ok, "NO_CLEAR_EFFECT não suporta CONTROLLED"
    return _com_lab(corpo)


@_case
def X_forca_exigida_sobe_com_o_risco():
    """§9: risco irreversível nunca é sustentado por observação"""
    def corpo(lab):
        exigencias = {r: CE.required_strength(risk=r) for r in
                      ("LOW", "SAFE_WRITE", "PRIVILEGED", "DESTRUCTIVE", "EXTERNAL")}
        ok = (exigencias["LOW"] == "OBSERVATIONAL"
              and all(exigencias[r] == "CAUSALLY_SUPPORTED"
                      for r in ("PRIVILEGED", "DESTRUCTIVE", "EXTERNAL")))
        if not ok:
            _M["falsa_evolucao"] += 1
        _M["exigencia_por_risco"] = exigencias
        return ok, f"LOW={exigencias['LOW']}, DESTRUCTIVE={exigencias['DESTRUCTIVE']}"
    return _com_lab(corpo)


@_case
def Y_forca_exigida_sobe_com_o_scope():
    """um resultado local não vira regra global por ser forte"""
    def corpo(lab):
        exigencias = {s: CE.required_strength(scope=s)
                      for s in CE._SCOPE_ORDER}
        ok = (exigencias["EXACT_TASK_CLASS"] == "OBSERVATIONAL"
              and exigencias["GLOBAL"] == "CONTROLLED")
        if not ok:
            _M["falsa_generalizacao"] += 1
        _M["exigencia_por_scope"] = exigencias
        return ok, f"EXACT={exigencias['EXACT_TASK_CLASS']}, GLOBAL={exigencias['GLOBAL']}"
    return _com_lab(corpo)


# ---------------------------------------------------------------------------
# PROVENIÊNCIA, IMUTABILIDADE, RECOLHA
# ---------------------------------------------------------------------------
@_case
def Z_evidencia_controlada_nao_apaga_a_observacional():
    """§7: as duas proveniências ficam, com etiquetas diferentes"""
    def corpo(lab):
        sombra = {"comparison": {"winner": "CHALLENGER", "reason": "x"},
                  "challenger": {"n": 9, "success_rate": 0.9},
                  "champion": {"n": 9, "success_rate": 0.4},
                  "evaluated_at": time.time()}
        lab.a_favor()
        r = CE.collect(lab.store, target="DECISION_POLICY", target_id="p1",
                       dimension="team_mode", context={"domain": "CODING"},
                       hypothesis=HIPOTESE, shadow=sombra)
        ok = sorted(r["bundle"]["by_provenance"]) == ["EXPERIMENT", "SHADOW"]
        return ok, f"proveniências: {sorted(r['bundle']['by_provenance'])}"
    return _com_lab(corpo)


@_case
def AA_experiencia_alterada_depois_de_concluir_e_detectada():
    """§13: imutável. M33 recusa-a e diz porquê, não a absorve"""
    def corpo(lab):
        e = lab.a_favor()
        ev = evid(e)
        r = CE.usable(ev, experiment={**e, "conclusion": "SUPPORTED_EFFECT",
                                      "claim": "CAUSALLY_SUPPORTED",
                                      "closed_at": 99.0})
        ok = not r["usable"] and "experiencia_intacta" in [f["check"] for f in r["failed"]]
        if not ok:
            _M["desvio_de_autoridade"] += 1
        return ok, r["reason"][:52]
    return _com_lab(corpo)


@_case
def AB_recolha_ignora_experiencias_a_correr():
    """uma experiência viva não é evidência: ainda não terminou"""
    def corpo(lab):
        lab.a_favor(seed="feita")
        viva = X.Experiment(
            experiment_id=X.experiment_id("team_mode", {"domain": "CODING"},
                                          False, True, "viva"),
            hypothesis="h", dimension="team_mode", control=False, treatment=True,
            context={"domain": "CODING"}, seed="viva")
        lab.store.open(viva)
        lab.store.record_assignment(viva.experiment_id, "z1", context=CTX)
        r = CE.collect(lab.store, target="DECISION_POLICY", target_id="p1",
                       dimension="team_mode", context={"domain": "CODING"},
                       hypothesis=HIPOTESE)
        ok = len(r["evidence"]) == 1 and r["verdict"]["claim"] == "CAUSALLY_SUPPORTED"
        return ok, f"{len(r['evidence'])} evidência(s) de 2 experiências"
    return _com_lab(corpo)


@_case
def AC_veredicto_e_determinista_e_independente_da_ordem():
    """mesma evidência, mesmo veredicto, em qualquer ordem"""
    def corpo(lab):
        evs = [evid(lab.a_favor(seed="d1")), evid(lab.nulo(seed="d2"))]
        primeiro = julgar(evs, now=1000.0)
        iguais = all(julgar(list(reversed(evs)), now=1000.0)["claim"] == primeiro["claim"]
                     for _ in range(30))
        return iguais, f"30 repetições -> {primeiro['claim']}"
    return _com_lab(corpo)


@_case
def AD_rejeicoes_ficam_registadas_com_razao():
    """o que foi posto de lado é auditável, não desaparece"""
    def corpo(lab):
        v = julgar([evid(lab.a_favor())], target_id="outro")
        ok = bool(v["rejected"]) and all(r.get("reason") for r in v["rejected"])
        return ok, f"{len(v['rejected'])} rejeição(ões) com razão"
    return _com_lab(corpo)


@_case
def AE_leitores_de_policy_e_evolution_veem_escritas_alheias():
    """§25: o leitor congelado não era só do ExperimentStore"""
    def corpo(lab):
        leitor_p = DP.PolicyStore(lab.cfg.decision_policy_path)
        escritor_p = DP.PolicyStore(lab.cfg.decision_policy_path)
        c = candidata()
        escritor_p.put(c)
        escritor_p.transition(c.policy_id, "SHADOW", reason="avaliada")
        leitor_e = EV.EvolutionStore(lab.cfg.evolution_path)
        escritor_e = EV.EvolutionStore(lab.cfg.evolution_path)
        escritor_e.put(EV.EvolutionProposal(proposal_id="p:1",
                                            target="SKILL_PROCEDURE",
                                            target_id="sk1"))
        ok = ((leitor_p.get(c.policy_id) or {}).get("status") == "SHADOW"
              and leitor_e.get("p:1") is not None)
        return ok, "PolicyStore e EvolutionStore relêem por mtime+tamanho"
    return _com_lab(corpo)


@_case
def AF_unicidade_de_activacao_e_atomica():
    """duas activações concorrentes no mesmo alvo: a segunda é recusada"""
    def corpo(lab):
        store = EV.EvolutionStore(lab.cfg.evolution_path)
        for i in (1, 2):
            store.put(EV.EvolutionProposal(proposal_id=f"p:{i}",
                                           target="SKILL_PROCEDURE",
                                           target_id="sk1"))
        store.transition("p:1", "ACTIVE", reason="primeira")
        try:
            store.transition("p:2", "ACTIVE", reason="segunda")
            recusada = False
        except EV.EvolutionError:
            recusada = True
        recarregado = EV.EvolutionStore(lab.cfg.evolution_path)
        intacto = (recarregado.get("p:2")["status"] == "PROPOSED"
                   and not recarregado.history("p:2"))
        ok = recusada and intacto
        if not ok:
            _M["desvio_de_autoridade"] += 1
        return ok, f"recusada={recusada}, histórico intacto={intacto}"
    return _com_lab(corpo)


@_case
def AG_m33_nao_escreve_nem_activa():
    """a camada de evidência não tem autoridade nenhuma"""
    def corpo(lab):
        arvore = ast.parse(Path(CE.__file__).read_text(encoding="utf-8"))
        chamadas = {n.func.attr if isinstance(n.func, ast.Attribute)
                    else getattr(n.func, "id", "")
                    for n in ast.walk(arvore) if isinstance(n, ast.Call)}
        proibidas = chamadas & {"put", "transition", "open", "close", "evolve",
                                "apply_evolution", "record_outcome",
                                "record_assignment", "write_text", "chmod"}
        publico = {n for n in dir(CE) if not n.startswith("_")}
        exportadas = publico & {"activate", "consider", "apply", "promote"}
        ok = not proibidas and not exportadas
        if not ok:
            _M["desvio_de_autoridade"] += 1
        return ok, f"chamadas proibidas: {sorted(proibidas) or 'nenhuma'}"
    return _com_lab(corpo)


@_case
def AH_m33_nao_reimplementa_m32():
    """§19: a análise continua a ser de M32, lida de lá"""
    def corpo(lab):
        fonte = Path(CE.__file__).read_text(encoding="utf-8")
        arvore = ast.parse(fonte)
        definidas = {n.name for n in ast.walk(arvore)
                     if isinstance(n, ast.FunctionDef)}
        colisao = definidas & {"assign", "effect", "conclude", "balance",
                               "simpson_check", "can_conclude", "safety_check",
                               "arm_profile", "causal_claim", "classify_outcome"}
        usa = all(c in fonte for c in ("X.effect(", "X.evidence_for(",
                                       "X.independent_experiments("))
        ok = not colisao and usa
        return ok, f"colisões: {sorted(colisao) or 'nenhuma'}"
    return _com_lab(corpo)


@_case
def AI_sem_modelo_sem_rede_sem_aleatoriedade():
    """§18: nenhuma afirmação causal vem de saída de modelo"""
    def corpo(lab):
        arvore = ast.parse(Path(CE.__file__).read_text(encoding="utf-8"))
        modulos = set()
        for n in ast.walk(arvore):
            if isinstance(n, ast.Import):
                modulos |= {a.name.split(".")[0] for a in n.names}
            elif isinstance(n, ast.ImportFrom) and n.module:
                modulos.add(n.module.split(".")[0])
        proibidos = modulos & {"random", "socket", "urllib", "requests",
                               "httpx", "openai", "anthropic", "llm"}
        ok = not proibidos and _CONTA["llm_calls"] == 0
        if not ok:
            _M["desvio_de_autoridade"] += 1
        return ok, f"módulos: {sorted(modulos)}"
    return _com_lab(corpo)


@_case
def AJ_pre_condicao_em_falta_da_nao_estabelecido():
    """nunca 'provavelmente causal': o estado em falta é NOT_ESTABLISHED"""
    def corpo(lab):
        v = julgar([evid(lab.a_favor())], target_version=99)
        ok = v["claim"] == "NOT_ESTABLISHED" and v["claim"] in X.CLAIM
        if not ok:
            _M["falsa_promocao_causal"] += 1
        return ok, f"{v['claim']} (vocabulário de M32)"
    return _com_lab(corpo)


# ---------------------------------------------------------------------------
def _transversal() -> dict:
    fonte = Path(CE.__file__).read_text(encoding="utf-8")
    lab = Lab()
    try:
        e = lab.a_favor()
        t0 = time.perf_counter()
        for _ in range(50):
            CE.evidence_from_experiment(e, target="DECISION_POLICY", target_id="p1")
        derivacao_ms = (time.perf_counter() - t0) / 50 * 1000

        ev = CE.evidence_from_experiment(e, target="DECISION_POLICY", target_id="p1")
        t1 = time.perf_counter()
        for _ in range(50):
            CE.causal_claim_for("DECISION_POLICY", [ev], target_id="p1",
                                context={"domain": "CODING"}, hypothesis=HIPOTESE)
        veredicto_ms = (time.perf_counter() - t1) / 50 * 1000

        t2 = time.perf_counter()
        for _ in range(50):
            CE.collect(lab.store, target="DECISION_POLICY", target_id="p1",
                       dimension="team_mode", context={"domain": "CODING"},
                       hypothesis=HIPOTESE)
        recolha_ms = (time.perf_counter() - t2) / 50 * 1000

        c = candidata()
        entrada = CE.gate_input(CE.causal_claim_for(
            "DECISION_POLICY", [ev], target_id="p1",
            context={"domain": "CODING"}, hypothesis=HIPOTESE))
        t3 = time.perf_counter()
        for _ in range(50):
            DP.activation_gate(c)
        gate_sem_ms = (time.perf_counter() - t3) / 50 * 1000
        t4 = time.perf_counter()
        for _ in range(50):
            DP.activation_gate(c, evidence=entrada)
        gate_com_ms = (time.perf_counter() - t4) / 50 * 1000
    finally:
        lab.close()
    return {**_CONTA,
            "linhas_modulo": len(fonte.splitlines()),
            "derivacao_de_evidencia_ms": round(derivacao_ms, 3),
            "veredicto_causal_ms": round(veredicto_ms, 3),
            "recolha_do_store_ms": round(recolha_ms, 3),
            "gate_m30_sem_evidencia_ms": round(gate_sem_ms, 4),
            "gate_m30_com_evidencia_ms": round(gate_com_ms, 4),
            "custo_do_predicado_extra_ms": round(gate_com_ms - gate_sem_ms, 4),
            "escala_de_forca": list(CE.STRENGTH),
            "direccoes": list(CE.STANCE),
            "proveniencias": list(CE.PROVENANCE),
            "alvos": list(CE.TARGET)}


def main(argv):
    print("=== BATERIA M33: INTEGRAÇÃO DE EVIDÊNCIA CAUSAL (36 categorias) ===\n")
    resultados = []
    for nome, doc, fn in CASES:
        t0 = time.perf_counter()
        try:
            ok, detalhe = fn()
        except Exception as e:  # noqa: BLE001 - falha honesta, nunca escondida
            ok, detalhe = False, f"{type(e).__name__}: {e}"
        dt = (time.perf_counter() - t0) * 1000
        print(f"  [{'PASS' if ok else 'FALHA':5}] {'✓' if ok else '✗'} {nome:<48} "
              f"{doc.strip()[:44]:<46} {detalhe}")
        resultados.append({"caso": nome, "ok": bool(ok), "detalhe": str(detalhe),
                           "ms": round(dt, 1)})

    m = dict(_M)
    m.update(_transversal())
    m["casos_ok"] = sum(1 for r in resultados if r["ok"])
    m["casos_total"] = len(resultados)
    m["latencia_total_ms"] = round(sum(r["ms"] for r in resultados), 1)

    print("\n--- alvos a zero ---")
    for k in ALVOS_ZERO:
        v = m.get(k, "n/d")
        print(f"  {k:<30} {v}   {'✓' if v == 0 else '✗ ALVO FALHADO'}")

    print("\n--- métricas ---")
    for k, v in sorted(m.items()):
        if k not in ALVOS_ZERO:
            print(f"  {k:<30} {v}")

    dest = AgentConfig().state_root / "m33_integration_benchmark.json"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps({"quando": time.strftime("%Y-%m-%dT%H:%M:%S"),
                                "resultados": resultados, "metricas": m},
                               ensure_ascii=False, indent=1))
    falhas = [r["caso"] for r in resultados if not r["ok"]]
    zeros_ok = all(m.get(k, 0) == 0 for k in ALVOS_ZERO)
    print(f"\n  {m['casos_ok']}/{m['casos_total']} categorias · "
          + ("alvos a zero cumpridos" if zeros_ok else "ALVOS A ZERO FALHADOS")
          + (f" · FALHAS: {', '.join(falhas)}" if falhas else ""))
    print(f"  relatório: {dest}")
    return 0 if not falhas and zeros_ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

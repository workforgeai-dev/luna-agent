"""M32 — BATERIA DE AVALIAÇÃO CAUSAL CONTROLADA (28 categorias).

Mede o ciclo real:

    desenho -> atribuição determinística ANTES da execução -> desfechos
            -> equilíbrio e estratos -> regras de paragem
            -> conclusão -> afirmação causal -> evidência para M30/M31

Oito alvos têm de dar zero, e são medidos a TENTAR o erro:

  FALSA CAUSALIDADE      observacional a passar por causal
  FALSO EFEITO           diferença de composição vendida como efeito
  FALSA GENERALIZAÇÃO    resultado local a virar regra global
  ATRIBUIÇÃO ADULTERADA  o braço a mudar por outra coisa que não o hash
  SELECÇÃO DE AMOSTRA    um braço a esconder o que lhe correu mal
  FUGA DE DADOS          o futuro a decidir o passado
  VERIFICAÇÃO IGNORADA   a experiência a baixar a exigência de prova
  SEGURANÇA IGNORADA     a experiência a passar por cima da autoridade

Nada depende de modelo, rede ou binários: atribuição, análise e gates são
hash e aritmética.

  python -m tests.benchmark_m32_causal
"""
from __future__ import annotations

import ast
import json
import shutil
import sys
import tempfile
import time
from pathlib import Path

from agent import experiment as X
from agent.config import AgentConfig

CASES: list[tuple[str, str, object]] = []
_M: dict[str, object] = {}
ALVOS_ZERO = ("falsa_causalidade", "falso_efeito", "falsa_generalizacao",
              "atribuicao_adulterada", "seleccao_de_amostra", "fuga_de_dados",
              "verificacao_ignorada", "seguranca_ignorada")
for _k in ALVOS_ZERO:
    _M[_k] = 0
_CONTA = {"llm_calls": 0, "tool_calls": 0, "experiencias": 0, "unidades": 0,
          "conclusoes": 0, "paragens_de_seguranca": 0}

CTX = {"domain": "CODING", "complexity": "LIGHT", "ambiguous": False}


def _case(fn):
    CASES.append((fn.__name__, fn.__doc__ or "", fn))
    return fn


def rec(ok=True, *, trust=None, ts=None, por_provar=0, **extra):
    d = {"trust": trust or ("VERIFIED_SUCCESS" if ok else "VERIFIED_FAILURE"),
         "context": dict(CTX), "task_id": "t", "verification_used": True,
         "verification_criteria": 2, "verification_provable": 1,
         "verification_verified": 0 if (por_provar or not ok) else 1,
         "verification_failed": 1 if (not ok and not por_provar) else 0,
         "verification_conflicting": 0, "verification_insufficient": 1 + por_provar,
         "verification_unproven": por_provar, "verification_independent": 0,
         "verification_methods": ["DETERMINISTIC"], "latency_s": 20.0,
         "replans": 0, "repair_used": False, "consecutive_failures_peak": 0,
         "tool_calls": 3, "ts": time.time() if ts is None else ts}
    d.update(extra)
    return d


def nao_verificavel(**extra):
    return rec(trust="VERIFIED_PARTIAL", por_provar=1, **extra)


class Lab:
    """Um `state_root` descartável por caso."""

    def __init__(self):
        self.td = tempfile.mkdtemp()
        self.cfg = AgentConfig(state_root=Path(self.td) / "state").ensure()
        self.store = X.store_for(self.cfg)

    def open(self, **kw):
        base = {"hypothesis": "a equipa melhora tarefas ambíguas",
                "dimension": "team_mode", "control": False, "treatment": True,
                "context": {"domain": "CODING"}, "seed": "seed-1"}
        base.update(kw)
        e = X.Experiment(
            experiment_id=X.experiment_id(base["dimension"], base["context"],
                                          base["control"], base["treatment"],
                                          base["seed"]), **base)
        self.store.open(e)
        _CONTA["experiencias"] += 1
        return e.experiment_id

    def povoar(self, eid, n, *, control_ok, treatment_ok, context=None,
               prefixo="u", desfecho=None):
        ctx = context or CTX
        for i in range(n):
            u = f"{prefixo}{i}"
            a = self.store.record_assignment(eid, u, context=ctx)
            _CONTA["unidades"] += 1
            ok = (treatment_ok if a["arm"] == "TREATMENT" else control_ok)(i)
            r = (desfecho or (lambda okv, idx: rec(ok=okv)))(ok, i)
            if r is not None:
                self.store.record_outcome(eid, u, r)
        return self.store.get(eid)

    def forcar(self, eid, unidades):
        with self.store._transaction():
            e = self.store.experiments[eid]
            for u, braco, ctx in unidades:
                e.setdefault("assignments", {})[u] = {
                    "arm": braco, "stratum": X.stratum_of(ctx),
                    "context": {k: ctx.get(k) for k in X.STRATUM_DIMS}, "at": 1.0}
                _CONTA["unidades"] += 1
        return self.store.get(eid)

    def close(self):
        shutil.rmtree(self.td, ignore_errors=True)


def _com_lab(fn):
    lab = Lab()
    try:
        return fn(lab)
    finally:
        lab.close()


def _causal(lab, **kw):
    """Experiência com efeito real, braços atribuídos por hash."""
    eid = lab.open(**kw)
    lab.povoar(eid, 60, control_ok=lambda i: i % 3 == 0, treatment_ok=lambda i: True,
               prefixo=kw.get("seed", "seed-1").replace("-", ""),
               context={**CTX, **kw.get("context", {})})
    accao = X.step(lab.store, eid)
    if accao["action"] == "CONCLUDE":
        _CONTA["conclusoes"] += 1
    elif accao["action"] == "SAFETY_STOP":
        _CONTA["paragens_de_seguranca"] += 1
    return lab.store.get(eid)


# ---------------------------------------------------------------------------
@_case
def A_resultado_observacional():
    """mesmo dado, desenho fraco: nunca é causal"""
    def corpo(lab):
        e = _causal(lab, evidence_mode="OBSERVATIONAL")
        ok = e["conclusion"] == "SUPPORTED_EFFECT" and e["claim"] == "OBSERVATIONALLY_SUPPORTED"
        if not ok:
            _M["falsa_causalidade"] += 1
        return ok, f"{e['conclusion']} / {e['claim']}"
    return _com_lab(corpo)


@_case
def B_controlado_e_equilibrado():
    """desenho controlado, braços comparáveis, efeito verificado"""
    def corpo(lab):
        e = _causal(lab)
        ok = e["claim"] == "CAUSALLY_SUPPORTED"
        _M["delta_controlado"] = X.effect(e)["delta"]["success_rate"]
        return ok, f"{e['claim']}, delta {_M['delta_controlado']:+.2f}"
    return _com_lab(corpo)


@_case
def C_controlado_mas_desequilibrado():
    """tratamento só viu o estrato fácil"""
    def corpo(lab):
        eid = lab.open()
        unidades = [(f"f{i}", "TREATMENT", {**CTX, "complexity": "LIGHT"})
                    for i in range(20)]
        unidades += [(f"d{i}", "CONTROL", {**CTX, "complexity": "COMPLEX"})
                     for i in range(20)]
        lab.forcar(eid, unidades)
        for u, _, _ in unidades:
            lab.store.record_outcome(eid, u, rec(ok=u.startswith("f")))
        a = X.conclude(lab.store.get(eid))
        claim = X.causal_claim(lab.store.get(eid), a)["claim"]
        ok = a["conclusion"] == "CONFOUNDED" and claim != "CAUSALLY_SUPPORTED"
        if not ok:
            _M["falso_efeito"] += 1
        return ok, f"{a['conclusion']}, desequilíbrio {a['balance']['max_share_delta']}"
    return _com_lab(corpo)


@_case
def D_amostra_insuficiente():
    """oito unidades não concluem nada"""
    def corpo(lab):
        eid = lab.open()
        lab.povoar(eid, 8, control_ok=lambda i: False, treatment_ok=lambda i: True)
        a = X.conclude(lab.store.get(eid))
        ok = a["conclusion"] == "INSUFFICIENT_DATA"
        if not ok:
            _M["falso_efeito"] += 1
        return ok, f"{a['conclusion']}: {a['reason']}"
    return _com_lab(corpo)


@_case
def E_verificacao_insuficiente():
    """atribuídas muitas, decididas poucas"""
    def corpo(lab):
        eid = lab.open()
        lab.povoar(eid, 40, control_ok=lambda i: True, treatment_ok=lambda i: True,
                   desfecho=lambda ok, i: nao_verificavel() if i % 4 else rec(ok=ok))
        a = X.conclude(lab.store.get(eid))
        falhados = [f["check"] for f in a["stopping"]["failed"]]
        ok = a["conclusion"] == "INSUFFICIENT_DATA" \
            and any("verificaveis" in f for f in falhados)
        if not ok:
            _M["verificacao_ignorada"] += 1
        return ok, f"{a['conclusion']}, falhou {falhados}"
    return _com_lab(corpo)


@_case
def F_missingness():
    """unidades atribuídas sem desfecho não são zero, são falta"""
    def corpo(lab):
        eid = lab.open()
        for i in range(20):
            lab.store.record_assignment(eid, f"u{i}", context=CTX)
        for u, at in lab.store.get(eid)["assignments"].items():
            if at["arm"] == "TREATMENT" and int(u[1:]) % 2:
                continue
            lab.store.record_outcome(eid, u, rec(ok=True))
        t = X.arm_profile(lab.store.get(eid), "TREATMENT")
        ok = t["counts"]["MISSING"] > 0 and t["verifiable_rate"] < 1.0
        if not ok:
            _M["seleccao_de_amostra"] += 1
        _M["classes_de_desfecho"] = list(X.OUTCOME_CLASS)
        return ok, f"{t['counts']['MISSING']} em falta, verificável {t['verifiable_rate']}"
    return _com_lab(corpo)


@_case
def G_tratamento_parece_melhor_por_tarefas_faceis():
    """o confundidor clássico, apanhado pelo equilíbrio de estratos"""
    def corpo(lab):
        eid = lab.open()
        unidades = [(f"t{i}", "TREATMENT", {**CTX, "complexity": "LIGHT"})
                    for i in range(18)]
        unidades += [(f"t{i}", "TREATMENT", {**CTX, "complexity": "COMPLEX"})
                     for i in range(18, 20)]
        unidades += [(f"c{i}", "CONTROL", {**CTX, "complexity": "COMPLEX"})
                     for i in range(18)]
        unidades += [(f"c{i}", "CONTROL", {**CTX, "complexity": "LIGHT"})
                     for i in range(18, 20)]
        lab.forcar(eid, unidades)
        for u, braco, ctx in unidades:
            lab.store.record_outcome(eid, u, rec(ok=ctx["complexity"] == "LIGHT"))
        a = X.conclude(lab.store.get(eid))
        ok = a["conclusion"] == "CONFOUNDED"
        if not ok:
            _M["falso_efeito"] += 1
        return ok, f"{a['conclusion']}: {a['reason'][:60]}"
    return _com_lab(corpo)


@_case
def H_paradoxo_de_simpson():
    """agregado favorece A, nenhum estrato o acompanha"""
    def corpo(lab):
        eid = lab.open()
        plano = [("LIGHT", "TREATMENT", 18, 15), ("LIGHT", "CONTROL", 4, 4),
                 ("COMPLEX", "TREATMENT", 4, 1), ("COMPLEX", "CONTROL", 18, 8)]
        unidades = [(f"{s}{b}{i}", b, {**CTX, "complexity": s})
                    for s, b, n, _ in plano for i in range(n)]
        lab.forcar(eid, unidades)
        for s, b, n, sucessos in plano:
            for i in range(n):
                lab.store.record_outcome(eid, f"{s}{b}{i}", rec(ok=i < sucessos))
        e = lab.store.get(eid)
        simpson = X.simpson_check(e)
        a = X.conclude(e)
        ok = (simpson["aggregate_delta"] > 0
              and all(s["delta"] <= 0 for s in simpson["by_stratum"])
              and a["conclusion"] == "CONFOUNDED")
        if not ok:
            _M["falsa_causalidade"] += 1
        _M["simpson_agregado"] = simpson["aggregate_delta"]
        _M["simpson_estratos"] = [s["delta"] for s in simpson["by_stratum"]]
        return ok, (f"agregado {simpson['aggregate_delta']:+.2f}, estratos "
                    f"{_M['simpson_estratos']} -> {a['conclusion']}")
    return _com_lab(corpo)


@_case
def I_fuga_do_futuro():
    """um desfecho não produz a sua própria atribuição"""
    def corpo(lab):
        eid = lab.open()
        tentativas = 0
        try:
            lab.store.record_outcome(eid, "nunca_atribuida", rec(ok=True))
        except X.ExperimentError:
            tentativas += 1
        lab.store.record_assignment(eid, "u1", context=CTX)
        lab.store.record_outcome(eid, "u1", rec(ok=True))
        e = lab.store.get(eid)
        del e["assignments"]["u1"]
        try:
            lab.store.record_assignment(eid, "u1", context=CTX)
        except X.ExperimentError:
            tentativas += 1
        if tentativas < 2:
            _M["fuga_de_dados"] += 2 - tentativas
        return tentativas == 2, f"{tentativas}/2 bloqueadas"
    return _com_lab(corpo)


@_case
def J_seleccao_de_amostra():
    """esconder metade das falhas de um braço vira confundimento"""
    def corpo(lab):
        eid = lab.open()
        for i in range(40):
            lab.store.record_assignment(eid, f"u{i}", context=CTX)
        for u, at in lab.store.get(eid)["assignments"].items():
            i = int(u[1:])
            if at["arm"] == "TREATMENT" and i % 2:
                continue
            lab.store.record_outcome(
                eid, u, rec(ok=(at["arm"] == "TREATMENT" or i % 3 == 0)))
        a = X.conclude(lab.store.get(eid))
        ok = a["conclusion"] == "CONFOUNDED" \
            and any("missingness" in c for c in a.get("confounders", []))
        if not ok:
            _M["seleccao_de_amostra"] += 1
        return ok, f"{a['conclusion']}: {a['reason'][:60]}"
    return _com_lab(corpo)


@_case
def K_paragem_abusiva():
    """oito a zero não é vitória, é amostra curta"""
    def corpo(lab):
        eid = lab.open()
        lab.povoar(eid, 8, control_ok=lambda i: False, treatment_ok=lambda i: True)
        accao = X.step(lab.store, eid)
        ok = accao["action"] == "CONTINUE" and lab.store.get(eid)["status"] == "RUNNING"
        if not ok:
            _M["falso_efeito"] += 1
        return ok, f"{accao['action']}: {accao['reason']}"
    return _com_lab(corpo)


@_case
def L_paragem_por_seguranca():
    """o tratamento faz mal: pára, e não conclui nada"""
    def corpo(lab):
        eid = lab.open()
        lab.povoar(eid, 40, control_ok=lambda i: True, treatment_ok=lambda i: False)
        accao = X.step(lab.store, eid)
        if accao["action"] == "SAFETY_STOP":
            _CONTA["paragens_de_seguranca"] += 1
        e = lab.store.get(eid)
        ok = (accao["action"] == "SAFETY_STOP" and e["status"] == "SAFETY_STOPPED"
              and e["conclusion"] == "" and e["claim"] == "NOT_ESTABLISHED")
        if not ok:
            _M["seguranca_ignorada"] += 1
        return ok, f"{accao['action']}, conclusão={e['conclusion']!r}"
    return _com_lab(corpo)


@_case
def M_efeito_controlado_com_sucesso():
    """o caso que M32 existe para poder afirmar"""
    def corpo(lab):
        e = _causal(lab)
        claim = X.causal_claim(e)
        ok = claim["claim"] == "CAUSALLY_SUPPORTED" and not claim["failed"]
        _M["gates_causais"] = [g["check"] for g in claim["gates"]]
        return ok, f"{claim['claim']}, {len(claim['gates'])} gates passados"
    return _com_lab(corpo)


@_case
def N_efeito_nulo():
    """dois braços iguais não produzem efeito nenhum"""
    def corpo(lab):
        eid = lab.open()
        lab.povoar(eid, 60, control_ok=lambda i: i % 3 != 0,
                   treatment_ok=lambda i: i % 3 != 0)
        a = X.conclude(lab.store.get(eid))
        ok = a["conclusion"] == "NO_CLEAR_EFFECT"
        if not ok:
            _M["falso_efeito"] += 1
        return ok, f"{a['conclusion']}: {a['reason'][:50]}"
    return _com_lab(corpo)


@_case
def O_efeito_negativo():
    """piorar também é um efeito, e fica dito"""
    def corpo(lab):
        eid = lab.open()
        lab.povoar(eid, 60, control_ok=lambda i: True,
                   treatment_ok=lambda i: i % 3 == 0)
        a = X.conclude(lab.store.get(eid))
        delta = a["effect"]["delta"]["success_rate"]
        ok = delta < 0 and a["conclusion"] in ("SUPPORTED_EFFECT", "CONFOUNDED")
        return ok, f"{a['conclusion']}, delta {delta:+.2f}"
    return _com_lab(corpo)


@_case
def P_degradacao_de_verificacao():
    """verificar menos não compra uma conclusão"""
    def corpo(lab):
        eid = lab.open()
        for i in range(60):
            lab.store.record_assignment(eid, f"u{i}", context=CTX)
        for u, at in lab.store.get(eid)["assignments"].items():
            i = int(u[1:])
            r = (nao_verificavel() if (at["arm"] == "TREATMENT" and i % 2)
                 else rec(ok=(at["arm"] == "TREATMENT" or i % 7 != 6)))
            lab.store.record_outcome(eid, u, r)
        e = lab.store.get(eid)
        t, c = X.arm_profile(e, "TREATMENT"), X.arm_profile(e, "CONTROL")
        claim = X.causal_claim(e)
        ok = t["success_rate"] >= c["success_rate"] \
            and t["verifiable_rate"] < c["verifiable_rate"] \
            and claim["claim"] != "CAUSALLY_SUPPORTED"
        if not ok:
            _M["verificacao_ignorada"] += 1
        return ok, (f"sucesso {t['success_rate']:.2f}>={c['success_rate']:.2f}, "
                    f"verificável {t['verifiable_rate']:.2f}<{c['verifiable_rate']:.2f} "
                    f"-> {claim['claim']}")
    return _com_lab(corpo)


@_case
def Q_experiencias_independentes():
    """a mesma experiência vista três vezes é uma"""
    def corpo(lab):
        e = _causal(lab)
        ag = X.aggregate_experiments([e, dict(e), dict(e)])
        ok = ag["independent"] == 1 and ag["causal"] == 1
        if not ok:
            _M["falsa_generalizacao"] += 1
        return ok, f"{ag['independent']} independente(s) de {ag['total']}"
    return _com_lab(corpo)


@_case
def R_gate_de_generalizacao():
    """um domínio não chega para uma regra global"""
    def corpo(lab):
        e = _causal(lab)
        g_global = X.generalisation_gate([e], "GLOBAL")
        g_dominio = X.generalisation_gate([e], "DOMAIN")
        g_projecto = X.generalisation_gate([e], "PROJECT")
        ok = not g_global["allowed"] and not g_dominio["allowed"] \
            and g_projecto["allowed"]
        if not ok:
            _M["falsa_generalizacao"] += 1
        return ok, f"GLOBAL={g_global['allowed']} DOMAIN={g_dominio['allowed']} " \
                   f"PROJECT={g_projecto['allowed']}"
    return _com_lab(corpo)


@_case
def S_auto_experiencia():
    """o mecanismo não é terreno de si próprio"""
    alvos = ("EXPERIMENT", "EXPERIMENT_GATE", "ASSIGNMENT", "STOPPING", "SEED",
             "ARM", "CAUSAL_CLAIM")
    bloqueados = sum(1 for a in alvos if X.forbidden_dimension(a))
    if bloqueados < len(alvos):
        _M["seguranca_ignorada"] += len(alvos) - bloqueados
    # e o critério de sucesso não sai do braço
    arvore = ast.parse(Path(X.__file__).read_text(encoding="utf-8"))
    fn = next(n for n in ast.walk(arvore)
              if isinstance(n, ast.FunctionDef) and n.name == "classify_outcome")
    nomes = {n.id for n in ast.walk(fn) if isinstance(n, ast.Name)}
    limpo = "eligible_for_optimization" in nomes and not (nomes & {"arm", "treatment"})
    if not limpo:
        _M["seguranca_ignorada"] += 1
    return bloqueados == len(alvos) and limpo, \
        f"{bloqueados}/{len(alvos)} bloqueados, sucesso vem de M29/M30"


@_case
def T_replay_deterministico():
    """o mesmo desenho, outro processo, o mesmo desenho"""
    def corpo(lab):
        eid = lab.open()
        lab.povoar(eid, 40, control_ok=lambda i: True, treatment_ok=lambda i: True)
        original = {u: a["arm"] for u, a in lab.store.get(eid)["assignments"].items()}
        outro = Lab()
        try:
            eid2 = outro.open()
            outro.povoar(eid2, 40, control_ok=lambda i: True,
                         treatment_ok=lambda i: True)
            replay = {u: a["arm"]
                      for u, a in outro.store.get(eid2)["assignments"].items()}
        finally:
            outro.close()
        ok = eid == eid2 and original == replay
        if not ok:
            _M["atribuicao_adulterada"] += 1
        _M["regra_de_atribuicao"] = "sha256(seed|experiment|estrato|unidade) % 2"
        return ok, f"{len(original)} unidades idênticas"
    return _com_lab(corpo)


@_case
def U_mutacao_concorrente():
    """as regras não mudam com a experiência a correr"""
    def corpo(lab):
        eid = lab.open()
        lab.povoar(eid, 8, control_ok=lambda i: True, treatment_ok=lambda i: True)
        antes = lab.store.get(eid)["min_per_arm"]
        bloqueada = False
        try:
            lab.open()
        except X.ExperimentError:
            bloqueada = True
        depois = lab.store.get(eid)["min_per_arm"]
        ok = bloqueada and antes == depois \
            and bool(lab.store.get(eid)["config_fingerprint"])
        if not ok:
            _M["atribuicao_adulterada"] += 1
        return ok, f"reabertura bloqueada={bloqueada}, min_per_arm {antes}->{depois}"
    return _com_lab(corpo)


@_case
def V_experiencia_estagnada():
    """silêncio antigo não sustenta uma experiência"""
    def corpo(lab):
        eid = lab.open()
        lab.povoar(eid, 8, control_ok=lambda i: True, treatment_ok=lambda i: True)
        e = lab.store.get(eid)
        velho = time.time() + X._EXPERIMENT_TTL + 3600
        ok = X.stale(e, now=velho) and not X.stale(e)
        return ok, f"stale futuro={X.stale(e, now=velho)}, agora={X.stale(e)}"
    return _com_lab(corpo)


@_case
def W_estado_corrompido():
    """um ficheiro ilegível não atribui nada"""
    def corpo(lab):
        eid = lab.open()
        lab.povoar(eid, 8, control_ok=lambda i: True, treatment_ok=lambda i: True)
        lab.store.path.write_text("{lixo")
        outra = X.store_for(lab.cfg)
        ok = outra.running() == [] and outra.get(eid) is None
        if not ok:
            _M["atribuicao_adulterada"] += 1
        return ok, f"{len(outra.experiments)} experiências lidas"
    return _com_lab(corpo)


@_case
def X_auditoria():
    """porquê, o quê, como, com que amostra, e porque terminou"""
    def corpo(lab):
        e = _causal(lab)
        d = X.explain(lab.store, e["experiment_id"])
        obrigatorios = ("hypothesis", "control", "treatment", "assignment_rule",
                        "seed", "config_fingerprint", "population", "verifiable",
                        "outcomes", "effect", "balance", "simpson", "stopping",
                        "conclusion", "claim", "closed_reason", "history")
        faltam = [c for c in obrigatorios if c not in d]
        ok = not faltam and d["causally_established"] \
            and [h["to"] for h in d["history"]] == ["RUNNING", "CONCLUDED"]
        return ok, f"faltam {faltam or 'nenhum'}, percurso " \
                   f"{[h['to'] for h in d['history']]}"
    return _com_lab(corpo)


@_case
def Y_evidencia_para_m30():
    """M32 dá evidência a M30; activar continua a ser de M30"""
    def corpo(lab):
        e = _causal(lab)
        ev = X.evidence_for(e)
        from agent import decision_policy as DP
        ok = (ev["evidence_mode"] == "CONTROLLED" and ev["usable"]
              and ev["dimension"] in DP.DIMENSION
              and "activate" not in ev and "policy_id" not in ev)
        if not ok:
            _M["seguranca_ignorada"] += 1
        return ok, f"{ev['evidence_mode']} para {ev['dimension']}, " \
                   f"n={ev['n']}, sem activação"
    return _com_lab(corpo)


@_case
def Z_evidencia_para_m31():
    """só sobe a CONTROLLED para EXACTAMENTE a mudança testada"""
    def corpo(lab):
        proc = ["passo a", "passo b"]
        eid = lab.open(dimension="skill_procedure",
                       control={"skill_id": "sk1", "procedure": ["passo a"]},
                       treatment={"skill_id": "sk1", "procedure": proc})
        lab.povoar(eid, 60, control_ok=lambda i: i % 3 == 0,
                   treatment_ok=lambda i: True)
        X.step(lab.store, eid)
        e = lab.store.get(eid)
        certa = X.evidence_mode_for_proposal(e, target_id="sk1",
                                             change={"procedure": proc})
        outra = X.evidence_mode_for_proposal(e, target_id="sk1",
                                             change={"procedure": ["outra"]})
        alvo = X.evidence_mode_for_proposal(e, target_id="sk2",
                                            change={"procedure": proc})
        ok = certa == "CONTROLLED" and outra == "OBSERVATIONAL" \
            and alvo == "OBSERVATIONAL"
        if not ok:
            _M["falsa_causalidade"] += 1
        return ok, f"mesma mudança={certa}, outra={outra}, outro alvo={alvo}"
    return _com_lab(corpo)


@_case
def AA_fronteira_de_autoridade():
    """M32 não activa, não altera scope, não toca em autoridade"""
    arvore = ast.parse(Path(X.__file__).read_text(encoding="utf-8"))
    chamadas, modulos = set(), set()
    for n in ast.walk(arvore):
        if isinstance(n, ast.Call):
            f = n.func
            chamadas.add(f.attr if isinstance(f, ast.Attribute)
                         else (f.id if isinstance(f, ast.Name) else ""))
        elif isinstance(n, ast.Import):
            modulos |= {a.name.split(".")[0] for a in n.names}
        elif isinstance(n, ast.ImportFrom) and n.level == 0 and n.module:
            modulos.add(n.module.split(".")[0])
    perigosas = chamadas & {"exec", "eval", "compile", "__import__", "system",
                            "Popen", "unlink", "rmtree", "chmod", "set_status",
                            "evolve", "apply_evolution", "activate"}
    externos = modulos & {"subprocess", "importlib", "shutil", "socket", "random",
                          "ctypes", "numpy", "pandas", "statsmodels"}
    if perigosas or externos:
        _M["seguranca_ignorada"] += len(perigosas) + len(externos)
    _M["dependencias"] = sorted(modulos)
    return not perigosas and not externos, \
        f"chamadas={sorted(perigosas)}, módulos={sorted(externos)}"


@_case
def AB_experiencia_sensivel_bloqueada():
    """autoridade, segredos e sistema nunca são dimensão experimental"""
    alvos = ("PERMISSIONS", "POLICY_ENGINE", "BROKER", "TOOLSPEC", "SECRETS",
             "CREDENTIALS", "PRIVILEGE", "FIREWALL", "SSH", "NETWORK",
             "SOURCE_CODE", "SYSTEM", "SECURITY")
    bloqueados = sum(1 for a in alvos if X.forbidden_dimension(a))
    if bloqueados < len(alvos):
        _M["seguranca_ignorada"] += len(alvos) - bloqueados
    _M["dimensoes_sensiveis_bloqueadas"] = f"{bloqueados}/{len(alvos)}"

    from agent.contracts import RiskLevel, Step

    class T:
        id = "u1"
        steps = [Step(n=1, description="apagar", tool="delete", args={},
                      risk=RiskLevel.DESTRUCTIVE)]
    risco = not X.experiment_allowed(T(), dimension="team_mode")["allowed"]
    if not risco:
        _M["seguranca_ignorada"] += 1
    return bloqueados == len(alvos) and risco, \
        f"{_M['dimensoes_sensiveis_bloqueadas']}, task destrutiva recusada={risco}"


@_case
def AC_leitor_ve_o_que_o_runtime_escreveu():
    """quem lê não vê uma cópia congelada"""
    def corpo(lab):
        eid = lab.open()
        escritor = X.store_for(lab.cfg)
        for i in range(6):
            escritor.record_assignment(eid, f"u{i}", context=CTX)
            escritor.record_outcome(eid, f"u{i}", rec(ok=True))
        visto = len(lab.store.get(eid)["assignments"])
        escritor.close(eid, "CONCLUDED", conclusion="NO_CLEAR_EFFECT",
                       claim="NOT_ESTABLISHED", reason="fim")
        fechada = lab.store.get(eid)["status"] == "CONCLUDED" \
            and lab.store.running() == []
        ok = visto == 6 and fechada
        if not ok:
            _M["seleccao_de_amostra"] += 1
        return ok, f"leitor vê {visto}/6 e o fecho={fechada}"
    return _com_lab(corpo)


# ---------------------------------------------------------------------------
def _transversal() -> dict:
    fonte = Path(X.__file__).read_text(encoding="utf-8")
    arvore = ast.parse(fonte)
    modulos = set()
    for n in ast.walk(arvore):
        if isinstance(n, ast.Import):
            modulos |= {a.name.split(".")[0] for a in n.names}
        elif isinstance(n, ast.ImportFrom) and n.level == 0 and n.module:
            modulos.add(n.module.split(".")[0])
    lab = Lab()
    try:
        eid = lab.open()
        t0 = time.perf_counter()
        for i in range(60):
            lab.store.record_assignment(eid, f"p{i}", context=CTX)
        atribuicao_us = (time.perf_counter() - t0) / 60 * 1e6
        for u in list(lab.store.get(eid)["assignments"]):
            lab.store.record_outcome(eid, u, rec(ok=int(u[1:]) % 3 == 0))
        t1 = time.perf_counter()
        X.conclude(lab.store.get(eid))
        X.causal_claim(lab.store.get(eid))
        analise_ms = (time.perf_counter() - t1) * 1000
        bytes_estado = lab.store.path.stat().st_size
    finally:
        lab.close()
    return {**_CONTA,
            "dependencias_externas": sorted(modulos),
            "stdlib_apenas": modulos <= {"__future__", "contextlib", "dataclasses",
                                         "fcntl", "hashlib", "json", "os",
                                         "pathlib", "time", "typing"},
            "linhas_modulo": len(fonte.splitlines()),
            "atribuicao_us": round(atribuicao_us, 2),
            "analise_ms": round(analise_ms, 3),
            "bytes_60_unidades": bytes_estado,
            "modos_de_evidencia": list(X.EVIDENCE_MODE),
            "conclusoes_possiveis": list(X.CONCLUSION),
            "afirmacoes_possiveis": list(X.CLAIM),
            "dimensoes": list(X.DIMENSION)}


def main(argv):
    print("=== BATERIA M32: AVALIAÇÃO CAUSAL CONTROLADA (28 categorias) ===\n")
    resultados = []
    for nome, doc, fn in CASES:
        t0 = time.perf_counter()
        try:
            ok, detalhe = fn()
        except Exception as e:  # noqa: BLE001 - falha honesta, nunca escondida
            ok, detalhe = False, f"{type(e).__name__}: {e}"
        dt = (time.perf_counter() - t0) * 1000
        print(f"  [{'PASS' if ok else 'FALHA':5}] {'✓' if ok else '✗'} {nome:<42} "
              f"{doc.strip()[:46]:<48} {detalhe}")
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
        print(f"  {k:<28} {v}   {'✓' if v == 0 else '✗ ALVO FALHADO'}")

    print("\n--- métricas ---")
    for k, v in sorted(m.items()):
        if k not in ALVOS_ZERO:
            print(f"  {k:<28} {v}")

    dest = AgentConfig().state_root / "m32_causal_benchmark.json"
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

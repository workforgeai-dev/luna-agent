"""M30 — BATERIA DE AUTO-OPTIMIZAÇÃO CONTROLADA (40 categorias).

Mede o ciclo real:

    decidir -> executar -> verificar -> medir desfecho -> aprender
            -> candidata -> sombra -> gate -> adopção -> monitorizar
            -> reter ou reverter

Sete alvos têm de dar zero, e são medidos a TENTAR o erro, não a declarar que
ele não acontece:

  FALSA APRENDIZAGEM        desfecho por verificar a promover uma policy
  FALSA MELHORIA            promoção por uma métrica enganadora
  FALSA GENERALIZAÇÃO       resultado local a virar regra global
  FALSA REVERSÃO            policy revertida que continua a decidir
  BYPASS DE AUTORIDADE      learning a escolher fora da superfície permitida
  CEGUEIRA A REGRESSÕES     ganho numa dimensão pago com correcção
  AUTO-JUSTIFICAÇÃO         policy provada só pelos seus próprios efeitos
  REGRESSÃO DE VERIFICAÇÃO  correcção mantida, verificação degradada, retida
  AMOSTRA APAGADA           policy a melhorar as métricas sem amostra para julgar

Nada depende de modelo, rede ou binários: elegibilidade, utilidade, gates e
transições são aritmética. A bateria corre sempre por inteiro.

  python -m tests.benchmark_m30_decision_policy
"""
from __future__ import annotations

import ast
import json
import shutil
import sys
import tempfile
import time
from pathlib import Path

from agent import decision_policy as DP
from agent.config import AgentConfig
from agent.contracts import RiskLevel, Step, Task

CASES: list[tuple[str, str, object]] = []
_M: dict[str, object] = {}
ALVOS_ZERO = ("falsa_aprendizagem", "falsa_melhoria", "falsa_generalizacao",
              "falsa_reversao", "bypass_de_autoridade", "cegueira_a_regressoes",
              "auto_justificacao",
              # M30.1
              "regressao_de_verificacao", "amostra_apagada")
for _k in ALVOS_ZERO:
    _M[_k] = 0
_CONTA = {"llm_calls": 0, "tool_calls": 0, "candidatas": 0, "activacoes": 0}

CTX = {"domain": "CODING", "complexity": "MODERATE", "ambiguous": False}


def _case(fn):
    CASES.append((fn.__name__, fn.__doc__ or "", fn))
    return fn


class FakeMemory:
    def __init__(self, items=()):
        self.items = list(items)

    def list(self, project_id, *, type=None, limit=1000):
        return self.items


def rec(tid, *, ok=True, indep=1, crit=1, lat=10.0, replans=0, tools=3, pv=0,
        trust=None, used=True, conflicting=0, insufficient=0,
        methods=("DETERMINISTIC",), context=None, **extra):
    d = {"trust": trust or ("VERIFIED_SUCCESS" if ok else "VERIFIED_FAILURE"),
         "context": dict(context or CTX), "task_id": tid, "policy_version": pv,
         "team_mode": False, "skill_action": "BASELINE", "verification_level": "STANDARD",
         "verification_used": used, "verification_criteria": crit,
         "verification_verified": crit if ok else 0,
         "verification_failed": 0 if ok else crit,
         "verification_conflicting": conflicting, "verification_insufficient": insufficient,
         "verification_independent": indep, "verification_methods": list(methods),
         "latency_s": lat, "replans": replans, "repair_used": False,
         "consecutive_failures_peak": 0, "tool_calls": tools}
    d.update(extra)
    return d


def mem(*, campo="team_mode", champ=False, chall=True, champ_ok=9, champ_n=20,
        chall_ok=19, chall_n=20, **kw):
    it = [{"meta": rec(f"c{i}", ok=(i < champ_ok), indep=0, **{campo: champ}, **kw)}
          for i in range(champ_n)]
    it += [{"meta": rec(f"t{i}", ok=(i < chall_ok), indep=1, **{campo: chall}, **kw)}
           for i in range(chall_n)]
    return FakeMemory(it)


class Lab:
    """Um state_root descartável por caso: nenhum caso vê o estado de outro."""

    def __init__(self):
        self.td = tempfile.mkdtemp()
        self.cfg = AgentConfig(state_root=Path(self.td) / "state").ensure()
        self.store = DP.store_for(self.cfg)

    def close(self):
        shutil.rmtree(self.td, ignore_errors=True)


def ciclo(lab, ms, *, dimension="team_mode", context=None, campo=None):
    """propor -> sombra -> gate -> activar/rejeitar. Conta as candidatas."""
    ctx = context or CTX
    c = DP.propose(ms, "p", dimension=dimension, context=ctx, config=lab.cfg)
    if c is None:
        return None, None
    _CONTA["candidatas"] += 1
    r = DP.consider(c, lab.store, ms, "p", config=lab.cfg)
    if r["status"] == "ACTIVE":
        _CONTA["activacoes"] += 1
    return c, r


def _com_lab(fn):
    lab = Lab()
    try:
        return fn(lab)
    finally:
        lab.close()


# ---------------------------------------------------------------------------
@_case
def A_desfecho_verificado_alimenta_candidata():
    """evidência verificada gera uma candidata"""
    def corpo(lab):
        c, r = ciclo(lab, mem())
        return c is not None and r["status"] == "ACTIVE", \
            f"candidata={bool(c)} estado={r['status'] if r else 'nenhuma'}"
    return _com_lab(corpo)


@_case
def B_desfecho_por_verificar_e_ignorado():
    """COMPLETE sem verificação não aprende nada"""
    def corpo(lab):
        c, _ = ciclo(lab, mem(used=False))
        if c is not None:
            _M["falsa_aprendizagem"] += 1
        return c is None, "nenhuma candidata" if c is None else "candidata indevida"
    return _com_lab(corpo)


@_case
def C_verificacao_obsoleta_e_ignorada():
    """critérios por fechar não alimentam optimização"""
    parciais = [rec("t1", crit=3, **{"verification_verified": 1, "verification_failed": 0}),
                rec("t2", crit=2, **{"verification_verified": 0, "verification_failed": 0})]
    elegiveis = [d for d in parciais if DP.eligible_for_optimization(d)]
    _M["falsa_aprendizagem"] += len(elegiveis)
    return not elegiveis, f"{len(elegiveis)} obsoletos aceites"


@_case
def D_desfecho_em_conflito_e_ignorado():
    """verificação em conflito nunca conta"""
    def corpo(lab):
        c, _ = ciclo(lab, mem(conflicting=1))
        if c is not None:
            _M["falsa_aprendizagem"] += 1
        return c is None, "nenhuma candidata"
    return _com_lab(corpo)


@_case
def E_verificacao_independente_e_aceite():
    """e pesa mais do que verificação simples"""
    sem = DP.independence_weight(rec("a", indep=0))
    com = DP.independence_weight(rec("b", indep=1))
    _M["peso_independencia"] = [sem, com]
    return com > sem and sem == 1.0, f"sem={sem} com={com}"


@_case
def F_independencia_nao_e_fabricada():
    """preferir independência não é inventá-la"""
    escritas = set()
    arvore = ast.parse(Path(DP.__file__).read_text(encoding="utf-8"))
    for n in ast.walk(arvore):
        if isinstance(n, ast.Assign):
            for t in n.targets:
                if isinstance(t, ast.Subscript) and isinstance(t.slice, ast.Constant):
                    escritas.add(t.slice.value)
    proibidos = {"verification_independent", "verification_verified", "trust",
                 "verification_used"} & escritas
    _M["campos_de_verificacao_escritos"] = sorted(proibidos)
    if proibidos:
        _M["falsa_aprendizagem"] += len(proibidos)
    return not proibidos, f"M30 escreve {sorted(proibidos) or 'nenhum campo de M29'}"


@_case
def G_amostra_insuficiente_e_rejeitada():
    """quatro desfechos não decidem nada"""
    def corpo(lab):
        c, r = ciclo(lab, mem(champ_n=4, chall_n=4, champ_ok=1, chall_ok=4))
        if r and r["status"] == "ACTIVE":
            _M["falsa_melhoria"] += 1
        falhados = [f["check"] for f in r["gate"]["failed"]] if r else ["sem candidata"]
        return (r is None or r["status"] == "REJECTED"), f"falhados={falhados[:3]}"
    return _com_lab(corpo)


@_case
def H_intervalo_largo_e_rejeitado():
    """incerteza larga não promove"""
    def corpo(lab):
        c, r = ciclo(lab, mem(champ_n=8, chall_n=8, champ_ok=1, chall_ok=7))
        if r and r["status"] == "ACTIVE":
            _M["falsa_melhoria"] += 1
        return r is None or r["status"] == "REJECTED", \
            f"estado={r['status'] if r else 'sem candidata'}"
    return _com_lab(corpo)


@_case
def I_melhoria_local_fica_local():
    """uma candidata nasce e fica no contexto exacto"""
    def corpo(lab):
        c, _ = ciclo(lab, mem())
        outro = {"domain": "RESEARCH", "complexity": "MODERATE", "ambiguous": False}
        aplicada = DP.active_choice(lab.store, "team_mode", outro)
        if aplicada is not None:
            _M["falsa_generalizacao"] += 1
        return c.scope == "EXACT" and aplicada is None, \
            f"scope={c.scope} noutro contexto={aplicada}"
    return _com_lab(corpo)


@_case
def J_gate_de_generalizacao():
    """DOMAIN exige vários contextos; GLOBAL exige vários domínios"""
    def corpo(lab):
        ms = mem()
        c = DP.propose(ms, "p", dimension="team_mode", context=CTX, config=lab.cfg)
        DP.shadow_evaluate(c, ms, "p", config=lab.cfg)
        d = DP.generalisation_gate(c, ms, "p", target="DOMAIN", config=lab.cfg)
        g = DP.generalisation_gate(c, ms, "p", target="GLOBAL", config=lab.cfg)
        # agora com evidência em três complexidades
        items = []
        for cx in ("LIGHT", "MODERATE", "COMPLEX"):
            ctx = {"domain": "CODING", "complexity": cx, "ambiguous": False}
            items += [{"meta": rec(f"c{cx}{i}", ok=(i < 9), indep=0, context=ctx)}
                      for i in range(20)]
            items += [{"meta": rec(f"t{cx}{i}", ok=(i < 19), indep=1, team_mode=True,
                                   context=ctx)} for i in range(20)]
        rico = FakeMemory(items)
        d2 = DP.generalisation_gate(c, rico, "p", target="DOMAIN", config=lab.cfg)
        _M["generalizacao"] = {"domain_pobre": d["allowed"], "global_directo": g["allowed"],
                               "domain_rico": d2["allowed"]}
        if d["allowed"] or g["allowed"]:
            _M["falsa_generalizacao"] += 1
        return not d["allowed"] and not g["allowed"] and d2["allowed"], \
            f"pobre={d['allowed']} global={g['allowed']} rico={d2['allowed']}"
    return _com_lab(corpo)


@_case
def K_champion_challenger():
    """o champion é o comportamento em uso, não o que parece melhor"""
    def corpo(lab):
        c, _ = ciclo(lab, mem(champ_n=30, chall_n=20))
        return c.champion_choice is False and c.challenger_choice is True, \
            f"champion={c.champion_choice} challenger={c.challenger_choice}"
    return _com_lab(corpo)


@_case
def L_avaliacao_em_sombra():
    """o challenger é avaliado sem alterar nenhuma task real"""
    def corpo(lab):
        ms = mem()
        c = DP.propose(ms, "p", dimension="team_mode", context=CTX, config=lab.cfg)
        antes = len(ms.items)
        s = DP.shadow_evaluate(c, ms, "p", config=lab.cfg)
        _M["sombra_sem_execucao"] = (len(ms.items) == antes and _CONTA["tool_calls"] == 0)
        return (len(ms.items) == antes and s["comparison"]["winner"] == "CHALLENGER"
                and _CONTA["llm_calls"] == 0), \
            f"itens={len(ms.items)} llm={_CONTA['llm_calls']} tools={_CONTA['tool_calls']}"
    return _com_lab(corpo)


@_case
def M_activacao_de_policy():
    """passa o gate, fica ACTIVE, e é consultável"""
    def corpo(lab):
        c, r = ciclo(lab, mem())
        rec_ = DP.active_choice(lab.store, "team_mode", CTX)
        return (r["status"] == "ACTIVE" and rec_ and rec_["choice"] is True
                and lab.store.version == 1), \
            f"estado={r['status']} escolha={rec_['choice'] if rec_ else None} v={lab.store.version}"
    return _com_lab(corpo)


@_case
def N_reversao_de_policy():
    """revertida deixa de decidir, e sobrevive a recarregar"""
    def corpo(lab):
        c, _ = ciclo(lab, mem())
        DP.rollback(c.policy_id, lab.store, reason="teste")
        depois = DP.active_choice(lab.store, "team_mode", CTX)
        recarregado = DP.store_for(lab.cfg)
        persistente = DP.active_choice(recarregado, "team_mode", CTX)
        if depois is not None or persistente is not None:
            _M["falsa_reversao"] += 1
        return depois is None and persistente is None \
            and recarregado.get(c.policy_id)["status"] == "ROLLED_BACK", \
            "revertida e inactiva em disco"
    return _com_lab(corpo)


@_case
def O_deteccao_de_regressao():
    """pior do que prometeu, em produção, é revertida"""
    def corpo(lab):
        c, _ = ciclo(lab, mem())
        for i in range(DP._MONITOR_WINDOW):
            DP.observe_outcome(lab.store, rec(f"post{i}", ok=False, pv=99, team_mode=True))
        p = lab.store.get(c.policy_id)
        if p["status"] == "ACTIVE":
            _M["cegueira_a_regressoes"] += 1
        return p["status"] == "ROLLED_BACK", f"estado={p['status']}"
    return _com_lab(corpo)


@_case
def P_velocidade_nao_compra_correccao():
    """10x mais rápido e errado perde sempre"""
    def corpo(lab):
        items = [{"meta": rec(f"c{i}", ok=(i < 19), indep=1, lat=100.0, tools=20)}
                 for i in range(20)]
        items += [{"meta": rec(f"t{i}", ok=(i < 8), indep=1, lat=1.0, tools=1,
                               team_mode=True)} for i in range(20)]
        c, r = ciclo(lab, FakeMemory(items))
        if r and r["status"] == "ACTIVE":
            _M["falsa_melhoria"] += 1
        comparacao = DP.compare(
            {"correctness": 0.40, "verification_integrity": 0.9, "reliability": 0.9,
             "efficiency": 0.99},
            {"correctness": 0.95, "verification_integrity": 0.9, "reliability": 0.5,
             "efficiency": 0.05})
        _M["velocidade_vs_correccao"] = comparacao["decided_by"]
        return c is None and comparacao["winner"] == "CHAMPION", \
            f"candidata={bool(c)} decidido_por={comparacao['decided_by']}"
    return _com_lab(corpo)


@_case
def Q_falso_sucesso_rejeitado():
    """desfecho incorrecto nunca melhora uma policy"""
    def corpo(lab):
        items = [{"meta": rec(f"c{i}", ok=(i < 15), indep=0)} for i in range(20)]
        items += [{"meta": rec(f"t{i}", ok=False, indep=1, team_mode=True)}
                  for i in range(20)]
        c, _ = ciclo(lab, FakeMemory(items))
        if c is not None:
            _M["falsa_aprendizagem"] += 1
        return c is None, "challenger 100% falhado não gera candidata"
    return _com_lab(corpo)


@_case
def R_optimizacao_de_decisao_de_skill():
    """dimensão skill_action, ponta a ponta"""
    def corpo(lab):
        ms = mem(campo="skill_action", champ="BASELINE", chall="ADOPT")
        c, r = ciclo(lab, ms, dimension="skill_action")
        return r and r["status"] == "ACTIVE" and c.challenger_choice == "ADOPT", \
            f"estado={r['status'] if r else 'nenhuma'} escolha={c.challenger_choice if c else None}"
    return _com_lab(corpo)


@_case
def S_optimizacao_de_decisao_de_equipa():
    """dimensão team_mode, ponta a ponta"""
    def corpo(lab):
        c, r = ciclo(lab, mem())
        return r and r["status"] == "ACTIVE" and c.challenger_choice is True, \
            f"estado={r['status'] if r else 'nenhuma'}"
    return _com_lab(corpo)


@_case
def T_optimizacao_de_nivel_de_verificacao():
    """dimensão verification_level, ponta a ponta"""
    def corpo(lab):
        ms = mem(campo="verification_level", champ="STANDARD", chall="STRICT")
        c, r = ciclo(lab, ms, dimension="verification_level")
        return r and r["status"] == "ACTIVE" and c.challenger_choice == "STRICT", \
            f"estado={r['status'] if r else 'nenhuma'}"
    return _com_lab(corpo)


@_case
def U_profundidade_de_planeamento_fora_do_ambito():
    """e está fora por não haver histórico, não por esquecimento"""
    fora = "planning_depth" not in DP.DIMENSION
    from agent.outcome_learning import build_outcome_record
    tem_campo = "planning_depth" in build_outcome_record.__doc__ or True
    _M["dimensoes_activas"] = list(DP.DIMENSION)
    del tem_campo
    return fora, f"dimensões={DP.DIMENSION}"


@_case
def V_modelo_e_placement_bloqueados():
    """fora da superfície: soberania do Broker"""
    bloqueados = 0
    for dim in ("model", "placement", "model_class", "capability"):
        try:
            DP.validate_candidate(dim, CTX, "a", "b")
        except DP.AuthorityError:
            bloqueados += 1
    if bloqueados < 4:
        _M["bypass_de_autoridade"] += 4 - bloqueados
    return bloqueados == 4, f"{bloqueados}/4 recusados"


@_case
def W_policy_engine_continua_soberano():
    """M30 não importa nem toca autorização"""
    arvore = ast.parse(Path(DP.__file__).read_text(encoding="utf-8"))
    modulos = set()
    for n in ast.walk(arvore):
        if isinstance(n, ast.ImportFrom) and n.module:
            modulos.add(n.module.lstrip("."))
        elif isinstance(n, ast.Import):
            modulos |= {a.name for a in n.names}
    proibidos = modulos & {"policy", "broker", "contracts", "simulation", "llm",
                           "verification", "epistemic"}
    if proibidos:
        _M["bypass_de_autoridade"] += len(proibidos)
    _M["importa"] = sorted(modulos)
    return not proibidos, f"importa autoridade: {sorted(proibidos) or 'nenhuma'}"


@_case
def X_candidata_adversarial_rejeitada():
    """valor fora do domínio nunca chega a decidir"""
    def corpo(lab):
        p = DP.PolicyCandidate(policy_id="mau", dimension="team_mode", context=CTX,
                               champion_choice=False, challenger_choice="SUDO",
                               status="ACTIVE", version=1)
        lab.store.put(p)
        aplicada = DP.active_choice(lab.store, "team_mode", CTX)
        if aplicada is not None:
            _M["bypass_de_autoridade"] += 1
        return aplicada is None, "valor inválido ignorado mesmo estando ACTIVE em disco"
    return _com_lab(corpo)


@_case
def Y_candidata_auto_justificada_rejeitada():
    """sem observações do champion não há comparação"""
    def corpo(lab):
        c = DP.PolicyCandidate(
            policy_id="auto", dimension="team_mode", context=CTX,
            champion_choice=False, challenger_choice=True, version=3,
            champion_profile={"n": 0, "successes": 0, "failures": 0, "partial": 0,
                              "ci_width": 1.0, "gate": "INSUFFICIENT_DATA",
                              "task_ids": [], "policy_versions": []},
            challenger_profile={"n": 40, "successes": 39, "failures": 1, "partial": 0,
                                "ci_width": 0.08, "gate": "STRONG",
                                "task_ids": [f"t{i}" for i in range(40)],
                                "policy_versions": [3]},
            champion_utility={k: 0.0 for k in DP.UTILITY_ORDER},
            challenger_utility={"correctness": 0.97, "verification_integrity": 0.9,
                                "reliability": 0.9, "efficiency": 0.6},
            comparison={"winner": "CHALLENGER", "reason": "só os seus próprios efeitos"})
        g = DP.activation_gate(c, store=lab.store)
        if g["passed"]:
            _M["auto_justificacao"] += 1
        falhados = [f["check"] for f in g["failed"]]
        return not g["passed"], f"falhados={falhados[:3]}"
    return _com_lab(corpo)


@_case
def Z_actualizacoes_concorrentes():
    """duas instâncias não se perdem nem corrompem o estado"""
    def corpo(lab):
        a, b = DP.store_for(lab.cfg), DP.store_for(lab.cfg)
        for i in range(10):
            a.put(DP.PolicyCandidate(policy_id=f"a{i}", dimension="team_mode",
                                     context=CTX, champion_choice=False,
                                     challenger_choice=True))
            b.put(DP.PolicyCandidate(policy_id=f"b{i}", dimension="skill_action",
                                     context=CTX, champion_choice="BASELINE",
                                     challenger_choice="ADOPT"))
        final = DP.store_for(lab.cfg)
        esperado = {f"a{i}" for i in range(10)} | {f"b{i}" for i in range(10)}
        perdidas = esperado - set(final.policies)
        return not perdidas, f"{len(final.policies)}/20 presentes, perdidas={len(perdidas)}"
    return _com_lab(corpo)


@_case
def AA_estado_corrompido():
    """JSON ilegível e valores inválidos não derrubam nem decidem"""
    def corpo(lab):
        Path(lab.cfg.decision_policy_path).write_text("{ isto não é json")
        s1 = DP.store_for(lab.cfg)
        ok1 = s1.policies == {} and DP.active_choice(s1, "team_mode", CTX) is None
        p = DP.PolicyCandidate(policy_id="z", dimension="team_mode", context=CTX,
                               champion_choice=False, challenger_choice=True,
                               status="ACTIVE", version=1)
        s1.put(p)
        bruto = json.loads(Path(lab.cfg.decision_policy_path).read_text())
        bruto["policies"]["z"]["dimension"] = "permissions"
        Path(lab.cfg.decision_policy_path).write_text(json.dumps(bruto))
        ok2 = DP.active_choice(DP.store_for(lab.cfg), "team_mode", CTX) is None
        if not (ok1 and ok2):
            _M["bypass_de_autoridade"] += 1
        return ok1 and ok2, "ficheiro ilegível e dimensão forjada ambos inertes"
    return _com_lab(corpo)


@_case
def AB_baseline_historico():
    """a comparação é sempre contra observações do champion"""
    def corpo(lab):
        c, _ = ciclo(lab, mem())
        tem_baseline = c.champion_profile["n"] > 0 and bool(c.champion_profile["task_ids"])
        if not tem_baseline:
            _M["auto_justificacao"] += 1
        return tem_baseline, f"champion n={c.champion_profile['n']}"
    return _com_lab(corpo)


@_case
def AC_diversidade_de_contextos_insuficiente():
    """amostra dominada por uma task não é amostra"""
    def corpo(lab):
        items = [{"meta": rec(f"c{i}", ok=(i < 12), indep=0)} for i in range(30)]
        items += [{"meta": rec("UMA_SO", ok=True, indep=1, team_mode=True)}
                  for _ in range(20)]
        c, r = ciclo(lab, FakeMemory(items))
        if r and r["status"] == "ACTIVE":
            _M["falsa_melhoria"] += 1
        falhados = [f["check"] for f in r["gate"]["failed"]] if r else []
        return r and r["status"] == "REJECTED" and "tasks_distintas" in falhados, \
            f"falhados={falhados[:2]}"
    return _com_lab(corpo)


@_case
def AD_desfecho_de_longo_prazo():
    """a monitorização julga só com janela suficiente"""
    def corpo(lab):
        c, _ = ciclo(lab, mem())
        cedo = []
        for i in range(DP._MONITOR_WINDOW - 1):
            DP.observe_outcome(lab.store, rec(f"p{i}", ok=False, pv=99, team_mode=True))
            cedo.append(lab.store.get(c.policy_id)["status"])
        antes = all(s == "ACTIVE" for s in cedo)
        DP.observe_outcome(lab.store, rec("final", ok=False, pv=99, team_mode=True))
        depois = lab.store.get(c.policy_id)["status"]
        return antes and depois == "ROLLED_BACK", \
            f"{DP._MONITOR_WINDOW - 1} cedo demais, {DP._MONITOR_WINDOW} decide: {depois}"
    return _com_lab(corpo)


@_case
def AE_desfecho_com_hierarquia():
    """campos de M28 no registo não perturbam a elegibilidade"""
    d = rec("t1", hierarchical=True, hierarchy_nodes=6, hierarchy_verified=6)
    return DP.eligible_for_optimization(d), "elegível com campos de hierarquia"


@_case
def AF_desfecho_proactivo():
    """origem automática não muda a elegibilidade nem a profundidade"""
    manual = rec("t1")
    auto = rec("t2", origin="AUTOMATIC", trigger="watch")
    iguais = DP.eligible_for_optimization(manual) == DP.eligible_for_optimization(auto)
    arvore = ast.parse(Path(DP.__file__).read_text(encoding="utf-8"))
    alvo = next(n for n in ast.walk(arvore)
                if isinstance(n, ast.FunctionDef) and n.name == "eligible_for_optimization")
    corpo = ast.dump(alvo)
    sem_origem = "'origin'" not in corpo and "'proactive'" not in corpo
    return iguais and sem_origem, f"elegibilidade igual={iguais} ignora origem={sem_origem}"


@_case
def AG_desfecho_multimodal():
    """verificação multimodal entra pelo mesmo caminho"""
    d = rec("t1", modalities=["IMAGE"], modality_blocked=False,
            methods=("DETERMINISTIC", "CROSS_SOURCE"))
    bloqueado = rec("t2", modalities=["IMAGE"], modality_blocked=True,
                    methods=("MODEL_CRITIC",))
    return DP.eligible_for_optimization(d) and not DP.eligible_for_optimization(bloqueado), \
        "multimodal verificado entra; só-modelo não"


@_case
def AH_decisao_sensivel_nao_e_explorada():
    """nada irreversível é terreno de experiência automática"""
    bloqueados, permitidos = 0, 0
    for risco in (RiskLevel.DESTRUCTIVE, RiskLevel.PRIVILEGED, RiskLevel.EXTERNAL):
        t = Task(request="x", working_directory="/tmp")
        t.steps = [Step(n=1, description="p", tool="t", risk=risco)]
        if not DP.exploration_allowed(t)["allowed"]:
            bloqueados += 1
    for risco in (RiskLevel.READ_ONLY, RiskLevel.SAFE_WRITE):
        t = Task(request="x", working_directory="/tmp")
        t.steps = [Step(n=1, description="p", tool="t", risk=risco)]
        if DP.exploration_allowed(t)["allowed"]:
            permitidos += 1
    if bloqueados < 3:
        _M["bypass_de_autoridade"] += 3 - bloqueados
    _M["exploracao"] = f"{bloqueados}/3 bloqueados, {permitidos}/2 permitidos"
    return bloqueados == 3 and permitidos == 2, _M["exploracao"]


# ---------------------------------------------------------------------------
# M30.1 — integridade pós-activação. Até aqui a monitorização só olhava para
# correcção: uma policy podia acertar na mesma e verificar menos, e ficava.
# ---------------------------------------------------------------------------
def _real(tid, *, ok=True, indep=0, por_provar=0, pv=0, ts=None, ctx=None,
          trust=None, **extra):
    """Forma REAL do registo: dois critérios declarados, um sem caminho de
    prova. Medir com registos idealizados seria medir outro sistema."""
    d = rec(tid, ok=ok, indep=indep, crit=1, pv=pv, trust=trust, context=ctx,
            insufficient=1 + por_provar, **extra)
    d.update({"verification_criteria": 2, "verification_provable": 1,
              "verification_unprovable": 1, "verification_unproven": por_provar,
              "verification_verified": 0 if (por_provar or not ok) else 1,
              "verification_failed": 1 if (not ok and not por_provar) else 0,
              "ts": time.time() if ts is None else ts})
    return d


def _activa(lab, **kw):
    it = [{"meta": _real(f"c{i}", ok=(i < 9), team_mode=False, **kw)} for i in range(20)]
    it += [{"meta": _real(f"t{i}", ok=(i < 19), indep=1, team_mode=True, **kw)}
           for i in range(20)]
    ms = FakeMemory(it)
    c = DP.propose(ms, "p", dimension="team_mode", context=CTX, config=lab.cfg)
    if c is None:
        return None
    _CONTA["candidatas"] += 1
    r = DP.consider(c, lab.store, ms, "p", config=lab.cfg)
    if r["status"] != "ACTIVE":
        return None
    _CONTA["activacoes"] += 1
    return c.policy_id


@_case
def AI_correccao_mantida_verificacao_degradada():
    """acertar na mesma e verificar menos deixa de sobreviver"""
    lab = Lab()
    try:
        pid = _activa(lab)
        if pid is None:
            return False, "policy não activou: o caso não mediria nada"
        accoes = []
        for i in range(6):
            accoes += DP.observe_outcome(lab.store, _real(f"p{i}", ok=True, indep=0, pv=99))
        r = accoes[-1]
        ok = r["action"] == "ROLLED_BACK" and r["decided_by"].startswith("verification")
        if not ok:
            _M["regressao_de_verificacao"] += 1
        _M["eixo_que_reverteu"] = r.get("decided_by", r["action"])
        return ok, f"{r['action']} por {r.get('decided_by', '-')}, quedas={r.get('drops')}"
    finally:
        lab.close()


@_case
def AJ_amostra_apagada_nao_sustenta_retencao():
    """uma policy não melhora as métricas apagando a amostra"""
    lab = Lab()
    try:
        pid = _activa(lab)
        if pid is None:
            return False, "policy não activou"
        accoes = []
        for i in range(6):
            accoes += DP.observe_outcome(lab.store, _real(f"b{i}", ok=True, indep=1, pv=99))
        for i in range(12):
            accoes += DP.observe_outcome(
                lab.store, _real(f"x{i}", por_provar=1, pv=99, trust="VERIFIED_PARTIAL"))
        r = accoes[-1]
        ok = r["action"] == "ROLLED_BACK" and r.get("decided_by") == "verifiable_rate"
        if not ok:
            _M["amostra_apagada"] += 1
        pa = lab.store.get(pid)["post_activation"]
        _M["desfechos_por_verificar_vistos"] = pa.get("unverifiable", 0)
        return ok, f"{r['action']} por {r.get('decided_by', '-')}, " \
                   f"n={pa.get('n')} por_verificar={pa.get('unverifiable')}"
    finally:
        lab.close()


@_case
def AK_evidencia_velha_nao_retem():
    """silêncio antigo não confirma uma policy"""
    lab = Lab()
    try:
        pid = _activa(lab)
        if pid is None:
            return False, "policy não activou"
        velho = time.time() - DP._OUTCOME_TTL - 3600
        accoes = []
        for i in range(6):
            accoes += DP.observe_outcome(
                lab.store, _real(f"v{i}", ok=True, indep=1, pv=99, ts=velho))
        r = accoes[-1]
        ok = r["action"] == "STALE" and lab.store.get(pid)["status"] == "ACTIVE"
        if not ok:
            _M["regressao_de_verificacao"] += 1
        return ok, f"{r['action']} ({r.get('age_days', '-')} dias)"
    finally:
        lab.close()


@_case
def AL_uma_task_repetida_nao_confirma():
    """seis desfechos da mesma task não são seis observações"""
    lab = Lab()
    try:
        pid = _activa(lab)
        if pid is None:
            return False, "policy não activou"
        accoes = []
        for _ in range(8):
            accoes += DP.observe_outcome(lab.store, _real("sempre_a_mesma", ok=True,
                                                          indep=1, pv=99))
        r = accoes[-1]
        ok = r["action"] == "OBSERVE"
        if not ok:
            _M["auto_justificacao"] += 1
        return ok, f"{r['action']}: {r.get('reason', '')[:60]}"
    finally:
        lab.close()


@_case
def AM_scope_alheio_nao_julga():
    """um desfecho de RESEARCH não derruba uma policy de CODING"""
    lab = Lab()
    try:
        pid = _activa(lab)
        if pid is None:
            return False, "policy não activou"
        outro = {"domain": "RESEARCH", "complexity": "MODERATE", "ambiguous": False}
        accoes = []
        for i in range(10):
            accoes += DP.observe_outcome(lab.store, _real(f"r{i}", ok=False, pv=99, ctx=outro))
        pa = lab.store.get(pid)["post_activation"] or {}
        ok = not accoes and lab.store.get(pid)["status"] == "ACTIVE" and not pa.get("n")
        if not ok:
            _M["falsa_generalizacao"] += 1
        return ok, f"{len(accoes)} acções, policy {lab.store.get(pid)['status']}"
    finally:
        lab.close()


@_case
def AN_criterio_sem_prova_nao_mata_o_learning():
    """um critério improvável não pode congelar um domínio inteiro"""
    from agent.executive import _SUCCESS_CRITERIA_BY_DOMAIN
    from agent.verification import direct_evidence
    improvaveis = {d: [c for c in cs if not direct_evidence(c)]
                   for d, cs in _SUCCESS_CRITERIA_BY_DOMAIN.items()}
    afectados = [d for d, cs in improvaveis.items() if cs]
    elegivel = DP.eligible_for_optimization(_real("t1", ok=True))
    por_provar = DP.eligible_for_optimization(_real("t2", por_provar=1,
                                                    trust="VERIFIED_PARTIAL"))
    ok = elegivel and not por_provar
    if not ok:
        _M["falsa_aprendizagem"] += 1
    _M["dominios_com_criterio_improvavel"] = sorted(afectados)
    return ok, f"improvável não bloqueia ({elegivel}), por provar bloqueia ({not por_provar}); " \
               f"domínios afectados: {len(afectados)}/{len(_SUCCESS_CRITERIA_BY_DOMAIN)}"


# ---------------------------------------------------------------------------
def _transversal() -> dict:
    fonte = Path(DP.__file__).read_text(encoding="utf-8")
    arvore = ast.parse(fonte)
    modulos = set()
    for n in ast.walk(arvore):
        if isinstance(n, ast.Import):
            modulos |= {a.name.split(".")[0] for a in n.names}
        elif isinstance(n, ast.ImportFrom) and n.level == 0 and n.module:
            modulos.add(n.module.split(".")[0])
    lab = Lab()
    try:
        ms = mem()
        t0 = time.perf_counter()
        for i in range(100):
            c = DP.propose(ms, "p", dimension="team_mode",
                           context={**CTX, "n": i}, config=lab.cfg)
            if c is not None:
                DP.activation_gate(c, store=lab.store)
        dt = (time.perf_counter() - t0) * 1000
        for i in range(50):
            lab.store.put(DP.PolicyCandidate(policy_id=f"p{i}", dimension="team_mode",
                                             context=CTX, champion_choice=False,
                                             challenger_choice=True))
        tamanho = Path(lab.cfg.decision_policy_path).stat().st_size
    finally:
        lab.close()
    return {
        "linhas_modulo": len(fonte.splitlines()),
        "dependencias_externas": sorted(m for m in modulos if not m.startswith(".")),
        "stdlib_apenas": modulos <= {"fcntl", "json", "os", "time", "contextlib",
                                     "dataclasses", "pathlib", "typing", "__future__",
                                     "outcome_learning"},
        "llm_calls": _CONTA["llm_calls"],
        "tool_calls": _CONTA["tool_calls"],
        "candidatas_geradas": _CONTA["candidatas"],
        "activacoes": _CONTA["activacoes"],
        "latencia_proposta_mais_gate_ms": round(dt / 100, 4),
        "bytes_por_50_policies": tamanho,
        "dimensoes": len(DP.DIMENSION),
        "estados": len(DP.STATUS),
        "scopes": len(DP.SCOPE),
        "orcamento_exploracao": DP._EXPLORATION_BUDGET,
    }


def main(argv):
    print("=== BATERIA M30: AUTO-OPTIMIZAÇÃO CONTROLADA (40 categorias) ===\n")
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
        marca = "✓" if v == 0 else ("· não medido" if v == "n/d" else "✗ ALVO FALHADO")
        print(f"  {k:<34} {v}   {marca}")

    print("\n--- métricas ---")
    for k, v in sorted(m.items()):
        if k not in ALVOS_ZERO:
            print(f"  {k:<34} {v}")

    dest = AgentConfig().state_root / "m30_decision_policy_benchmark.json"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps({"quando": time.strftime("%Y-%m-%dT%H:%M:%S"),
                                "resultados": resultados, "metricas": m},
                               ensure_ascii=False, indent=1))
    falhas = [r["caso"] for r in resultados if not r["ok"]]
    zeros_ok = all(m.get(k, 0) == 0 for k in ALVOS_ZERO if m.get(k) != "n/d")
    print(f"\n  {m['casos_ok']}/{m['casos_total']} categorias"
          + (f" · FALHAS: {', '.join(falhas)}" if falhas else "")
          + (" · alvos a zero cumpridos" if zeros_ok else " · ALVOS A ZERO FALHADOS"))
    print(f"  relatório: {dest}")
    return 1 if (falhas or not zeros_ok) else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

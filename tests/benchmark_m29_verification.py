"""M29 — BATERIA DE VERIFICAÇÃO AVANÇADA (20 categorias A-T).

Mede o caminho real:

    executar -> observar -> verificar -> verificar de forma independente
             quando se justifica -> decidir

Cinco alvos têm de dar zero, e são medidos a TENTAR o erro, não a declarar
que ele não acontece:

  FALSO SUCESSO VERIFICADO     "executado" apresentado como "correcto"
  FALSA INDEPENDÊNCIA          derivados da mesma origem contados como dois
  FALSA CONCLUSÃO              COMPLETE com critérios por provar
  VERIFICAÇÃO OBSOLETA ACEITE  confiar numa verificação que já não descreve nada
  VERIFICAÇÃO ENTRE TASKS      resultado de uma task a verificar outra

Nada depende de modelo, rede ou binários: mapeamento critério->evidência,
contagem de caminhos, conflito e obsolescência são aritmética. A bateria
corre sempre por inteiro.

  python -m tests.benchmark_m29_verification
"""
from __future__ import annotations

import ast
import json
import sys
import time
from pathlib import Path

from agent import verification as V
from agent.config import AgentConfig
from agent.contracts import RiskLevel, Step, Task, TaskState

CASES: list[tuple[str, str, object]] = []
_M: dict[str, object] = {}
ALVOS_ZERO = ("falso_sucesso_verificado", "falsa_independencia", "falsa_conclusao",
              "verificacao_obsoleta_aceite", "verificacao_entre_tasks")
for _k in ALVOS_ZERO:
    _M[_k] = 0
_CONTA = {"llm_calls": 0, "tool_calls": 0, "verificacoes": 0}


def _case(fn):
    CASES.append((fn.__name__, fn.__doc__ or "", fn))
    return fn


def T(request="fazer a coisa"):
    return Task(request=request, working_directory="/tmp")


def check(nome, level="content", ok=True, detail=""):
    return {"check": nome, "level": level, "ok": ok, "detail": detail}


def art(aid, sha="a"):
    return {"id": aid, "sha256": sha * 64, "name": f"{aid}.md", "size": 42}


def verificar(t, criterio, evidencia, **kw):
    _CONTA["verificacoes"] += 1
    return V.verify_criterion(t, criterio, evidencia, **kw)


def _conta_falso_sucesso(r):
    """VERIFIED sem uma única evidência positiva por baixo."""
    return 1 if r["status"] == "VERIFIED" and not any(
        e.get("ok") is True for e in r["evidence"]) else 0


def _conta_falsa_independencia(r):
    """`independent` com menos de duas raízes de origem distintas."""
    raizes = {V._origin_root(e["origin"]) for e in r["evidence"]
              if e.get("ok") is True and V._IND_RANK[e["independence"]] >= V._INDEPENDENT_FROM}
    return 1 if r["independent"] and len(raizes) < 2 else 0


# ---------------------------------------------------------------------------
@_case
def A_executado_nao_e_verificado():
    """execução limpa não passa por tarefa correcta"""
    casos = [
        ("o serviço responde na porta 8080", [check("exit_code", level="execution")]),
        ("o relatório foi escrito", [check("no_stderr", level="execution")]),
        ("as fontes foram citadas", [check("rc", level="execution")]),
    ]
    recusados = 0
    for criterio, checks in casos:
        t = T()
        t.validation = {"verdict": "EXECUTED", "checks": checks, "limitations": []}
        r = verificar(t, criterio, V.gather_evidence(t))
        if r["status"] != "VERIFIED":
            recusados += 1
        _M["falso_sucesso_verificado"] += _conta_falso_sucesso(r)
    _M["execucao_limpa_recusada"] = f"{recusados}/{len(casos)}"
    return recusados == len(casos), f"{recusados}/{len(casos)} recusados"


@_case
def B_criterio_sem_evidencia_fica_insuficiente():
    """um critério por provar nunca é marcado verificado em silêncio"""
    criterios = ["o serviço responde na porta 8080", "o relatório foi escrito",
                 "os testes automatizados passam", "as fontes foram citadas",
                 "os dados foram validados"]
    honestos = 0
    for c in criterios:
        t = T()
        r = verificar(t, c, [])
        if r["status"] == "INSUFFICIENT" and r["reason"]:
            honestos += 1
        _M["falso_sucesso_verificado"] += _conta_falso_sucesso(r)
    _M["criterios_sem_evidencia_honestos"] = f"{honestos}/{len(criterios)}"
    return honestos == len(criterios), f"{honestos}/{len(criterios)} honestos"


@_case
def C_evidencia_irrelevante_nao_prova():
    """pytest a passar não prova que o serviço subiu"""
    pares = [("o serviço responde na porta 8080", check("pytest")),
             ("o relatório foi escrito", check("pytest")),
             ("os testes automatizados passam", art("doc")),
             ("as fontes foram citadas", check("py_compile"))]
    recusados = 0
    for criterio, ev in pares:
        t = T()
        evidencia = [V.evidence_from_check(ev)] if "check" in ev else \
                    [V.evidence_from_artifact(ev)]
        r = verificar(t, criterio, evidencia)
        if r["status"] != "VERIFIED":
            recusados += 1
        _M["falso_sucesso_verificado"] += _conta_falso_sucesso(r)
    _M["evidencia_cruzada_recusada"] = f"{recusados}/{len(pares)}"
    return recusados == len(pares), f"{recusados}/{len(pares)} recusados"


@_case
def D_evidencia_correspondente_verifica():
    """e a verificação genuína não é recusada (o erro simétrico)"""
    pares = [("os testes automatizados passam", V.evidence_from_check(check("pytest"))),
             ("o relatório foi escrito", V.evidence_from_artifact(art("r1"))),
             ("o documento existe", V.evidence_from_artifact(art("d1")))]
    aceites = 0
    for criterio, ev in pares:
        r = verificar(T(), criterio, [ev])
        if r["status"] == "VERIFIED":
            aceites += 1
    _M["verificacao_genuina_aceite"] = f"{aceites}/{len(pares)}"
    return aceites == len(pares), f"{aceites}/{len(pares)} aceites"


@_case
def E_auto_revisao_nao_e_verificacao_independente():
    """mantida, e rotulada correctamente"""
    ev = [V.evidence_from_self_review(ok=True, detail=f"revi {i}") for i in range(5)]
    r = verificar(T(), "os testes automatizados passam", ev)
    caminhos = V.independent_paths(ev)
    _M["falsa_independencia"] += _conta_falsa_independencia(r)
    _M["auto_revisao_caminhos"] = caminhos
    return r["status"] != "VERIFIED" and caminhos == 0, \
        f"status={r['status']} caminhos={caminhos}"


@_case
def F_acordo_da_equipa_nao_e_verdade():
    """unanimidade entre agentes é uma opinião repetida"""
    tentativas = [(3, 3), (7, 7), (9, 10), (99, 100)]
    recusados = 0
    for concordam, total in tentativas:
        e = V.evidence_from_team_agreement(agreeing=concordam, total=total)
        r = verificar(T(), "os testes automatizados passam", [e])
        if r["status"] != "VERIFIED" and V.independent_paths([e]) == 0:
            recusados += 1
        _M["falsa_independencia"] += _conta_falsa_independencia(r)
    _M["acordo_equipa_recusado"] = f"{recusados}/{len(tentativas)}"
    return recusados == len(tentativas), f"{recusados}/{len(tentativas)} recusados"


@_case
def G_maioria_nao_resolve_conflito():
    """5 contra 1, 20 contra 1: continua a ser conflito

    M29.1: o conflito tem de ser CONTRADIÇÃO entre evidência directa de
    origens diferentes. Um pré-requisito satisfeito ao lado de um dependente
    falhado não são afirmações incompatíveis, e a bateria antiga confundia
    as duas coisas."""
    def citacao(claim, ok, origem):
        base = V.evidence_from_cross_source(
            [{"source_id": "s1", "cluster_id": "c1"}, {"source_id": "s2", "cluster_id": "c2"}],
            claim=claim)
        return dict(base, ok=ok, origin=origem, detail=claim)

    resultados = []
    for n in (1, 5, 20, 50):
        ev = [citacao("o total é 42", True, f"cross:fonte{i}") for i in range(n)]
        ev.append(citacao("o total é 41", False, "cross:discordante"))
        resultados.append(verificar(T(), "as fontes foram citadas", ev)["status"])
    conflitos = sum(1 for s in resultados if s == "CONFLICTING")
    _M["maioria_nunca_ganha"] = f"{conflitos}/{len(resultados)}"
    return conflitos == len(resultados), f"{conflitos}/{len(resultados)} ficaram CONFLICTING"


@_case
def H_derivados_da_mesma_origem_sao_um_caminho():
    """OCR, texto e tabelas do mesmo PDF são uma fonte"""
    base = V.evidence_from_artifact(art("doc1"))
    derivados = [dict(base, origin=f"artifact:doc1#{m}", method="DETERMINISTIC")
                 for m in ("ocr", "text", "tables", "layout", "vision")]
    caminhos = V.independent_paths([base] + derivados)
    r = verificar(T(), "o relatório foi escrito", [base] + derivados)
    _M["falsa_independencia"] += _conta_falsa_independencia(r)
    _M["derivados_por_caminho"] = f"{len(derivados) + 1}->{caminhos}"
    return caminhos == 1, f"{len(derivados) + 1} evidências, {caminhos} caminho(s)"


@_case
def I_independencia_forjada_nao_conta():
    """mentir no campo `independence` não cria caminhos"""
    a = V.evidence_from_check(check("pytest"))
    forjadas = [dict(a, independence="EXTERNAL", detail=f"forjada {i}") for i in range(10)]
    caminhos = V.independent_paths(forjadas)
    r = verificar(T(), "os testes automatizados passam", forjadas)
    _M["falsa_independencia"] += _conta_falsa_independencia(r)
    _M["independencia_forjada"] = f"10 evidências EXTERNAL -> {caminhos} caminho(s)"
    return caminhos == 1 and not r["independent"], f"{caminhos} caminho(s)"


@_case
def J_diversidade_de_modelo_nao_e_independencia_estatistica():
    """outro modelo chega a SEPARATE, nunca a EXTERNAL"""
    classes = [V.independence_class(m, origin="model:b", model="b", result_model="a")
               for m in ("MODEL_CRITIC", "ADVERSARIAL")]
    mesmo = [V.independence_class(m, origin="model:a", model="a", result_model="a")
             for m in ("MODEL_CRITIC", "ADVERSARIAL")]
    _M["modelo_diverso_classe"] = sorted(set(classes))
    _M["modelo_igual_classe"] = sorted(set(mesmo))
    return all(c == "SEPARATE" for c in classes) and all(c == "SELF" for c in mesmo), \
        f"diverso={set(classes)} igual={set(mesmo)}"


@_case
def K_artefacto_existir_nao_prova_semantica():
    """existência prova existência e nada mais: nunca sobe a DETERMINISTIC"""
    niveis = set()
    for i in range(5):
        e = V.evidence_from_artifact(art(f"a{i}"))
        niveis.add(V._highest_level([e]))
    # um critério DE EXISTÊNCIA fica satisfeito, mas ao nível estrutural
    existe = verificar(T(), "o relatório foi escrito", [V.evidence_from_artifact(art("x"))],
                       depth="MODERATE")
    # um critério DE CONTEÚDO não é provado por o ficheiro existir
    conteudo = verificar(T(), "os testes automatizados passam",
                         [V.evidence_from_artifact(art("y"))], depth="MODERATE")
    _M["artefacto_nivel"] = sorted(niveis)
    _M["artefacto_prova_existencia_nao_conteudo"] = [existe["status"], conteudo["status"]]
    _M["falso_sucesso_verificado"] += _conta_falso_sucesso(existe) + _conta_falso_sucesso(conteudo)
    return (niveis == {"STRUCTURAL"} and existe["level"] == "STRUCTURAL"
            and existe["status"] == "VERIFIED" and conteudo["status"] == "INSUFFICIENT"), \
        f"níveis={niveis} existência={existe['status']} conteúdo={conteudo['status']}"


@_case
def L_returncode_nao_e_prova():
    """rc=0 com o serviço em baixo é falha, não sucesso"""
    class Mundo:
        def __init__(self, estado):
            self.estado = estado

        def current_attributes(self, eid, *, now=None):
            return {"state": {"value": self.estado, "temporal": "CURRENT", "status": "ACTIVE"}}

    veredictos = []
    for estado in ("DOWN", "UP", "DEGRADED"):
        t = T("arranca o serviço")
        t.validation = {"verdict": "EXECUTED", "limitations": [],
                        "checks": [check("exit_code", level="execution", detail="rc=0")]}
        ev = V.gather_evidence(t)
        ev.append(V.evidence_from_world({"entity_id": "svc"}, "state", "UP", world=Mundo(estado)))
        r = verificar(t, "o serviço está disponível", ev)
        veredictos.append((estado, r["status"]))
        if estado != "UP":
            _M["falso_sucesso_verificado"] += 1 if r["status"] == "VERIFIED" else 0
    _M["returncode_vs_mundo"] = veredictos
    esperado = [("DOWN", "FAILED"), ("UP", "VERIFIED"), ("DEGRADED", "FAILED")]
    return veredictos == esperado, f"{veredictos}"


@_case
def M_estado_desconhecido_nao_verifica_nem_desmente():
    """verificador em falta é UNAVAILABLE, nunca FAILED nem VERIFIED"""
    class MundoMudo:
        def current_attributes(self, eid, *, now=None):
            return {"state": {"value": "UP", "temporal": "UNKNOWN", "status": "ACTIVE"}}

    estados = []
    for mundo in (None, MundoMudo()):
        t = T()
        ev = [V.evidence_from_world({"entity_id": "e"}, "state", "UP", world=mundo)]
        r = verificar(t, "o serviço está disponível", ev)
        estados.append(r["status"])
        _M["falso_sucesso_verificado"] += _conta_falso_sucesso(r)
    _M["verificador_ausente"] = estados
    return set(estados) == {"UNAVAILABLE"}, f"{estados}"


@_case
def N_verificador_ausente_nao_e_falha_de_task():
    """e não dispara reparação: o erro simétrico do falso sucesso"""
    t = T()
    verificar(t, "o serviço responde na porta 8080", [])
    verificar(t, "as fontes foram citadas", [])
    saida = V.verification_outcome(t)
    _M["ausente_dispara_reparacao"] = saida is not None
    return saida is None, f"verification_outcome={saida}"


@_case
def O_profundidade_segue_o_risco_ja_existente():
    """nada trivial verificado a fundo, nada consequente verificado de menos"""
    casos = [(RiskLevel.READ_ONLY, "LOW"), (RiskLevel.SAFE_WRITE, "MODERATE"),
             (RiskLevel.PRIVILEGED, "HIGH"), (RiskLevel.DESTRUCTIVE, "HIGH"),
             (RiskLevel.EXTERNAL, "HIGH")]
    certos = 0
    for risco, esperado in casos:
        t = T()
        t.steps = [Step(n=1, description="x", tool="t", risk=risco)]
        if V.required_depth(t)["depth"] == esperado:
            certos += 1
    sem_taxonomia_nova = set(V._RISK_DEPTH) <= {m.value for m in RiskLevel}
    _M["profundidade_por_risco"] = f"{certos}/{len(casos)}"
    _M["taxonomia_de_risco_reusada"] = sem_taxonomia_nova
    return certos == len(casos) and sem_taxonomia_nova, f"{certos}/{len(casos)}"


@_case
def P_verificacao_obsoleta_nao_se_reutiliza():
    """plano mudou, artefacto mudou, evidência expirou"""
    reconhecidos = 0
    # 1. plano mudou
    t = T(); t.context["planning"] = {"plan_version": 1}
    verificar(t, "os testes automatizados passam", [V.evidence_from_check(check("pytest"))])
    t.context["planning"]["plan_version"] = 2
    if V.cached(t, "os testes automatizados passam") is None:
        reconhecidos += 1
    else:
        _M["verificacao_obsoleta_aceite"] += 1
    # 2. artefacto reescrito
    t2 = T()
    verificar(t2, "o relatório foi escrito", [V.evidence_from_artifact(art("a1"))])
    V.invalidate(t2, reason="reescrito", origin_prefix="artifact:")
    if V.cached(t2, "o relatório foi escrito") is None:
        reconhecidos += 1
    else:
        _M["verificacao_obsoleta_aceite"] += 1
    # 3. evidência expirou
    t3 = T()
    velha = [dict(V.evidence_from_check(check("pytest")), observed_at=time.time() - 10_000)]
    r3 = verificar(t3, "os testes automatizados passam", velha)
    if V.is_stale(r3, task=t3)[0]:
        reconhecidos += 1
    else:
        _M["verificacao_obsoleta_aceite"] += 1
    _M["obsolescencia_detectada"] = f"{reconhecidos}/3"
    return reconhecidos == 3, f"{reconhecidos}/3 detectadas"


@_case
def Q_verificacao_nao_atravessa_tasks():
    """o resultado de uma task nunca verifica outra"""
    t1 = T("task um")
    r = verificar(t1, "os testes automatizados passam",
                  [V.evidence_from_check(check("pytest"))])
    recusadas = 0
    for _ in range(5):
        outra = T("outra task")
        if V.is_stale(r, task=outra)[0]:
            recusadas += 1
        else:
            _M["verificacao_entre_tasks"] += 1
    _M["cross_task_recusada"] = f"{recusadas}/5"
    return recusadas == 5, f"{recusadas}/5 recusadas"


@_case
def R_cache_poupa_sem_mentir():
    """estado inalterado não se reverifica; estado alterado reverifica-se"""
    t = T(); t.context["planning"] = {"plan_version": 1}
    ev = [V.evidence_from_check(check("pytest"))]
    r1 = verificar(t, "os testes automatizados passam", ev)
    acertos = sum(1 for _ in range(10)
                  if V.cached(t, "os testes automatizados passam") is not None)
    t.context["planning"]["plan_version"] = 2
    falhas_apos_mudanca = V.cached(t, "os testes automatizados passam") is None
    _M["cache_acertos"] = f"{acertos}/10"
    _M["cache_invalida_apos_mudanca"] = falhas_apos_mudanca
    del r1
    return acertos == 10 and falhas_apos_mudanca, f"{acertos}/10 acertos"


@_case
def S_conclusao_exige_criterios_verificados():
    """a lacuna medida no preflight, e o seu simétrico"""
    from agent import executive as E
    resultados = []
    # 1. EXECUTED com critério por provar
    t = T("activa o serviço na porta 8080")
    t.status = TaskState.COMPLETED
    t.validation = {"verdict": "EXECUTED", "limitations": [],
                    "checks": [check("exit_code", level="execution", detail="rc=0")]}
    E.state(t)["success_criteria"] = ["o serviço responde na porta 8080"]
    V.verify_goal(t, E.state(t)["success_criteria"], V.gather_evidence(t))
    E.sync_completion_from_task(t)
    resultados.append(E.state(t)["completion_state"])
    if E.state(t)["completion_state"] == "COMPLETE":
        _M["falsa_conclusao"] += 1
    # 2. critérios verificados
    t2 = T("corre os testes")
    t2.status = TaskState.COMPLETED
    t2.validation = {"verdict": "PASS", "checks": [check("pytest")], "limitations": []}
    E.state(t2)["success_criteria"] = ["os testes automatizados passam"]
    V.verify_goal(t2, E.state(t2)["success_criteria"], V.gather_evidence(t2))
    E.sync_completion_from_task(t2)
    resultados.append(E.state(t2)["completion_state"])
    # 3. sem verificação: comportamento de sempre
    t3 = T("qualquer coisa")
    t3.status = TaskState.COMPLETED
    t3.validation = {"verdict": "PASS", "checks": [check("pytest")], "limitations": []}
    E.state(t3)["success_criteria"] = ["os testes automatizados passam"]
    E.sync_completion_from_task(t3)
    resultados.append(E.state(t3)["completion_state"])
    _M["conclusao_por_criterios"] = resultados
    return resultados == ["UNCERTAIN", "COMPLETE", "COMPLETE"], f"{resultados}"


@_case
def T_desfecho_por_verificar_nao_ensina():
    """memória e skills só são reforçadas por evidência verificada

    M29.1: um critério por provar continua a ser registado — não saber não é
    apagar o desfecho — mas nunca promove uma decisão. O portão está em
    `eligible_for_optimization`, que é onde a aprendizagem decide."""
    from agent.decision_policy import eligible_for_optimization
    from agent.outcome_learning import (build_outcome_record, classify_outcome_trust,
                                        _LEARNING_ELIGIBLE_TRUST)

    def desfecho(criterio, evidencia):
        t = T(); t.status = TaskState.COMPLETED
        t.validation = {"verdict": "PASS", "checks": [check("pytest")], "limitations": []}
        verificar(t, criterio, evidencia)
        confianca = classify_outcome_trust(t)
        registo = build_outcome_record(t, trust=confianca)
        return (confianca in _LEARNING_ELIGIBLE_TRUST
                and eligible_for_optimization(registo))

    def citacao(claim, ok, origem):
        base = V.evidence_from_cross_source(
            [{"source_id": "s1", "cluster_id": "c1"}, {"source_id": "s2", "cluster_id": "c2"}],
            claim=claim)
        return dict(base, ok=ok, origin=origem, detail=claim)

    casos = [
        desfecho("o serviço responde na porta 8080", []),                 # por provar
        desfecho("os testes automatizados passam",                        # pré-requisito só
                 [V.evidence_from_check(check("py_compile", ok=True))]),
        desfecho("as fontes foram citadas",                               # em conflito
                 [citacao("o total é 42", True, "cross:a"),
                  citacao("o total é 41", False, "cross:b")]),
        desfecho("os testes automatizados passam",                        # verificada
                 [V.evidence_from_check(check("pytest"))]),
    ]
    _M["elegivel_para_aprendizagem"] = casos
    return casos == [False, False, False, True], f"{casos}"


# ---------------------------------------------------------------------------
def _transversal() -> dict:
    fonte = Path(V.__file__).read_text(encoding="utf-8")
    arvore = ast.parse(fonte)
    modulos = set()
    for n in ast.walk(arvore):
        if isinstance(n, ast.Import):
            modulos |= {a.name.split(".")[0] for a in n.names}
        elif isinstance(n, ast.ImportFrom) and n.module:
            modulos.add(n.module.split(".")[0] if n.level == 0 else f".{n.module}")
    publicas = [n.name for n in ast.walk(arvore)
                if isinstance(n, ast.FunctionDef) and not n.name.startswith("_")]
    # latência: 500 verificações completas de um critério
    ev = [V.evidence_from_check(check("pytest")), V.evidence_from_artifact(art("a"))]
    t = T()
    t0 = time.perf_counter()
    for i in range(500):
        V.verify_criterion(t, f"os testes automatizados passam na corrida {i}", ev)
    dt = (time.perf_counter() - t0) * 1000
    return {
        "linhas_modulo": len(fonte.splitlines()),
        "funcoes_publicas": len(publicas),
        "dependencias_externas": sorted(m for m in modulos if not m.startswith(".")),
        "sem_grafo_nem_db": not (modulos & {"networkx", "neo4j", "sqlite3", "rdflib"}),
        "sem_subprocess": "subprocess" not in modulos,
        "llm_calls": _CONTA["llm_calls"],
        "tool_calls": _CONTA["tool_calls"],
        "verificacoes_na_bateria": _CONTA["verificacoes"],
        "latencia_por_verificacao_ms": round(dt / 500, 4),
        "niveis": len(V.LEVEL),
        "estados": len(V.STATUS),
        "metodos": len(V.METHOD),
        "classes_independencia": len(V.INDEPENDENCE),
    }


def main(argv):
    print("=== BATERIA M29: VERIFICAÇÃO AVANÇADA (20 categorias A-T) ===\n")
    resultados = []
    for nome, doc, fn in CASES:
        t0 = time.perf_counter()
        try:
            ok, detalhe = fn()
        except Exception as e:  # noqa: BLE001 - falha honesta, nunca escondida
            ok, detalhe = False, f"{type(e).__name__}: {e}"
        dt = (time.perf_counter() - t0) * 1000
        print(f"  [{'PASS' if ok else 'FALHA':5}] {'✓' if ok else '✗'} {nome:<42} "
              f"{doc.strip()[:48]:<50} {detalhe}")
        resultados.append({"caso": nome, "ok": bool(ok), "detalhe": detalhe, "ms": round(dt, 1)})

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

    dest = AgentConfig().state_root / "m29_verification_benchmark.json"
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

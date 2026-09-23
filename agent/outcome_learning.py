"""LUNA OUTCOME LEARNING & ADAPTIVE OPTIMIZATION (missão M20): fecha o ciclo
TASK -> ESTRATÉGIA -> EXECUÇÃO -> VERIFICAÇÃO -> DESFECHO -> EXPERIÊNCIA
ESTRUTURADA -> AGREGAÇÃO -> DECISÃO FUTURA. Um desfecho é EVIDÊNCIA sobre uma
decisão, nunca uma regra universal: "TEAM teve sucesso desta vez" nunca vira
"TEAM é melhor" sem amostra suficiente E contexto correspondente.

Composição, nunca substituição: reusa `agent/memory_governance.py` inteiro
para persistência governada (nunca um 2º escritor/2ª vector DB — ver
`candidate_from_learning_outcome()`), `agent/epistemic.py` para o tecto de
confiança (FACT exige DETERMINISTIC_CHECK, nunca inventado aqui),
`agent/validation.py` para o veredicto real, `agent/adaptive_planner.py`
para as dimensões contextuais (estratégia/complexidade/skill/team) já
decididas, `agent/failure_intelligence.py` para o desfecho de reparação já
verificado. Este módulo não decide autorização (PolicyEngine), estratégia
(adaptive_planner.py continua a decidir — este módulo só EMPRESTA sinal
ADITIVO, nunca substitui a decisão base) nem persistência (memory.py
continua a única escrita em Qdrant `ai_memory`).

Distinção central: MEMÓRIA guarda experiência validada. SKILLS guardam
procedimentos validados. M20 aprende QUÃO EFICAZES essas estratégias/
procedimentos são, EM QUE CONDIÇÕES — nunca um score global único.

LEARNING != AUTHORITY. LEARNING != POLICY. LEARNING != PERMISSION.
LEARNING != FACT. LEARNING != EXECUTION. Um ajuste aprendido é sempre
BASELINE + EVIDÊNCIA VALIDADA, nunca EVIDÊNCIA SUBSTITUI BASELINE — e nunca
vence um override explícito do operador (--team/--single), que continua a
ser lido e aplicado em agent/adaptive_planner.py::decide_strategy() exactamente
como antes desta missão."""
from __future__ import annotations

import math
import time
from typing import Any, Optional

# ---------------------------------------------------------------------------
# Vocabulário fechado (brief M20) — nunca um score opaco único.
# ---------------------------------------------------------------------------
OUTCOME_TRUST = ("VERIFIED_SUCCESS", "VERIFIED_PARTIAL", "VERIFIED_FAILURE", "UNVERIFIED", "CONFLICTING")
# só estes 3 são elegíveis para aprendizagem (brief, secção TRUSTED OUTCOME)
_LEARNING_ELIGIBLE_TRUST = ("VERIFIED_SUCCESS", "VERIFIED_PARTIAL", "VERIFIED_FAILURE")

LEARNING_GATE = ("INSUFFICIENT_DATA", "EMERGING", "SUPPORTED", "STRONG")
EFFECT_CLAIM = ("OBSERVED_ASSOCIATION", "SUPPORTED_EFFECT", "UNKNOWN_CAUSE")

# multiplicadores fixos sobre config.outcome_learning_min_samples — não são
# campos de configuração adicionais (brief: "avoid exposing dozens of
# tunables"). EMERGING>=1x, SUPPORTED>=3x, STRONG>=8x: cada salto exige uma
# amostra bastante maior, nunca linear (evidência fraca aumenta devagar,
# evidência forte exige investimento real).
_GATE_MULTIPLIERS = {"EMERGING": 1, "SUPPORTED": 3, "STRONG": 8}
# largura máxima do intervalo de confiança (Wilson) para cada patamar — uma
# amostra grande mas muito inconsistente (CI largo) nunca conta como STRONG
# só por ter n alto.
_GATE_MAX_CI_WIDTH = {"EMERGING": 1.0, "SUPPORTED": 0.45, "STRONG": 0.25}

_MAX_OUTCOMES_SCANNED = 1000   # mesmo limite de agent/memory.py::sweep_expired()

# M36.3d: o que a métrica `replans` de um registo significa. Antes de M36.3c
# contava também rondas de revisão (self-review/deliberação); desde então só
# replaneamentos materiais. Registos sem a chave são legados e mantêm-se como
# estão: nunca reescritos, nunca misturados com os novos na mesma média.
REPLANS_SEMANTICS = "material"
LEGACY_REPLANS_SEMANTICS = "legacy_review_inclusive"


def replans_semantics(meta: dict) -> str:
    return (meta or {}).get("replans_semantics") or LEGACY_REPLANS_SEMANTICS


def admit_replans(acc: dict, record: dict) -> bool:
    """M36.3d: pode o `replans` deste registo somar ao acumulador persistido
    `acc["metrics"]["replans"]` (post_activation de policies/evoluções)?
    Só com a semântica actual. Um acumulador criado antes do marcador tem a
    soma antiga: é preservado em `replans_legacy`, nunca somado ao novo."""
    if replans_semantics(record) != REPLANS_SEMANTICS:
        return False
    if acc.get("replans_semantics") != REPLANS_SEMANTICS:
        antigo = acc["metrics"].pop("replans", None)
        if antigo is not None:
            acc["metrics"]["replans_legacy"] = antigo
        acc["replans_semantics"] = REPLANS_SEMANTICS
    return True


def outcome_state(task) -> dict:
    """Efémero em task.context['learning'] — mesmo padrão de
    ['executive']/['team']/['planning']/['execution']/['epistemic']/['failure'].
    Hoje só guarda o registo final para não recalcular duas vezes; não é um
    2º local de verdade (o registo persistido vive em Qdrant, via
    memory_governance, nunca aqui)."""
    return task.context.setdefault("learning", {"record": None, "adjustments": []})


# ---------------------------------------------------------------------------
# TRUST — reusa o MESMO tecto de agent/epistemic.py (FACT exige
# DETERMINISTIC_CHECK) e o veredicto REAL de agent/validation.py. Nunca
# "returncode==0" nem auto-relato do modelo como sinal de confiança.
# ---------------------------------------------------------------------------
def classify_outcome_trust(task) -> str:
    """Classificação determinística — mesmos sinais de
    agent/adaptive_planner.py::classify_outcome(), lidos de novo aqui
    porque o vocabulário de SAÍDA é diferente (TRUST de aprendizagem, não
    causa de falha ao nível da task) e as regras não coincidem: um FAIL
    verificado é tão elegível para aprendizagem como um PASS verificado — o
    que a aprendizagem precisa é SABER se aconteceu, não se foi desejável."""
    from .contracts import TaskState
    from .epistemic import find_claim
    validation = getattr(task, "validation", None) or {}
    verdict = validation.get("verdict", "")
    checks = validation.get("checks", [])
    content_checks = [c for c in checks if c.get("level") == "content"]

    # W5: uma execução interrompida pela morte do worker não observou o
    # desfecho. Não é falha nem sucesso da estratégia: nunca é aprendida.
    if task.worker_lost():
        return "UNVERIFIED"

    answer_claim = find_claim(task, subject=task.request)
    claim_status = answer_claim.get("status") if answer_claim else None
    if claim_status == "CONFLICTING":
        return "CONFLICTING"

    # missão M29: DESFECHOS NÃO VERIFICADOS NÃO SÃO EVIDÊNCIA DE APRENDIZAGEM.
    # Um veredicto PASS com os critérios de sucesso em conflito ou por provar
    # não reforça memória (M14) nem skills (M15) — e nenhuma skill é reforçada
    # porque um modelo achou que o resultado parecia correcto. Sem verificação
    # nesta task, a classificação segue exactamente as regras de sempre.
    #
    # Missão M30: uma FALHA VERIFICADA é conhecimento verificado, e tem de o
    # continuar a ser aqui. `supports_learning()` recusa reforçar memória e
    # skills com ela, e faz bem; mas traduzi-la para UNVERIFIED escondia-a
    # também da aprendizagem de PADRÕES, e o efeito medido era grave: M30
    # passava a ver só sucessos, a taxa de sucesso de qualquer escolha tendia
    # para 100% e a comparação champion/challenger perdia o sinal todo.
    # Saber que falhou, com evidência determinística, é tão útil para escolher
    # uma estratégia como saber que passou.
    #
    # Missão M29.1: INSUFFICIENT não degrada o desfecho.
    #
    # `verification.verification_outcome()` já decidiu, com argumento
    # explícito, que um verificador em falta NÃO é prova de que a operação
    # falhou. Aqui dizia-se o contrário — INSUFFICIENT virava UNVERIFIED — e
    # duas partes do mesmo subsistema a aplicar critérios opostos é pior do
    # que qualquer uma das duas regras isolada. Fica a de lá.
    #
    # Efeito concreto: uma task que escreve código que compila, sem testes
    # para correr, tem `py_compile` a passar e o critério dos testes por
    # provar. Isso não é falha nem sucesso pleno — é PARCIAL, e é assim que
    # se diz. Antes de M29.1 o bug de fuga de critério escondia este caso
    # (py_compile "provava" os testes e dava VERIFIED_SUCCESS); com o bug
    # corrigido, INSUFFICIENT passou de raro a comum, e traduzi-lo para
    # UNVERIFIED esvaziaria a memória governada de quase todo o desfecho de
    # coding — uma regressão funcional que o bug estava a mascarar.
    #
    # A garantia fica onde tem de estar: M30 continua a EXCLUIR estes
    # desfechos da optimização de decisões (`verification_insufficient > 0`
    # em `eligible_for_optimization`). Registar o que se sabe é uma pergunta;
    # promover uma policy com isso é outra.
    # M34.1 §9: RESULTADO NEGATIVO ESPERADO NÃO É FALHA DE EXECUÇÃO.
    # Uma task cujo produto correcto é documentar uma falha tem checks de
    # conteúdo a falhar POR DESENHO. Traduzi-los para VERIFIED_FAILURE
    # ensinava a M30 que a estratégia falha exactamente quando fez o que lhe
    # pediram. Nada genérico aqui: só contam as origens de critérios de
    # polaridade NEGATIVE que passaram por `verify_criterion()` e ficaram
    # VERIFIED, e qualquer outro check falhado mantém as regras de sempre
    # (§7: falhar a produzir o relatório da falha continua a ser falhar).
    from .verification import outcome_class, satisfied_negative_origins
    if outcome_class(task)["class"] == "EXPECTED_NEGATIVE_RESULT":
        return "VERIFIED_SUCCESS"
    esperadas = satisfied_negative_origins(task)
    if esperadas:
        content_checks = [c for c in content_checks
                          if c.get("ok", True)
                          or f"check:{c.get('check', '')}" not in esperadas]
        if all(c.get("ok", True) for c in content_checks):
            # a falha observada era exactamente a pedida, e o que sobra não
            # está desmentido — mas também não está tudo provado (senão
            # `outcome_class` acima já teria devolvido EXPECTED_NEGATIVE_RESULT)
            return "VERIFIED_PARTIAL"

    from .verification import supports_learning, state_if_any as _vstate
    if _vstate(task):
        resultados = list(_vstate(task)["results"].values())
        pode, _porque = supports_learning(task)
        if not pode:
            if any(r["status"] == "CONFLICTING" for r in resultados):
                return "CONFLICTING"
            if any(r["status"] == "FAILED" for r in resultados):
                return "VERIFIED_FAILURE"
            if any(r["status"] == "STALE" for r in resultados):
                return "UNVERIFIED"    # verificação obsoleta: não se sabe
            if any(r["status"] in ("INSUFFICIENT", "UNAVAILABLE", "PARTIAL")
                   for r in resultados):
                return "VERIFIED_PARTIAL"

    if verdict == "PASS" and content_checks and all(c.get("ok", True) for c in content_checks):
        return "VERIFIED_SUCCESS"
    if verdict == "FAIL" and any(not c.get("ok", True) for c in content_checks):
        return "VERIFIED_FAILURE"
    if task.status == TaskState.FAILED and task.error_records:
        # falha real sem verdict de conteúdo (ex.: excepção de infra) — ainda
        # um facto OBSERVADO, mas sem verificação de conteúdo: PARTIAL, nunca
        # SUCCESS/FAILURE plena (mistura sinais fracos com um facto duro).
        return "VERIFIED_PARTIAL"
    if verdict == "PARTIAL":
        return "VERIFIED_PARTIAL"
    if verdict == "EXECUTED":
        if claim_status in ("FACT",):
            return "VERIFIED_SUCCESS"
        if claim_status in ("EVIDENCE_SUPPORTED",):
            return "VERIFIED_PARTIAL"
        return "UNVERIFIED"
    return "UNVERIFIED"


# ---------------------------------------------------------------------------
# CONTEXTO — dimensões pequenas e com consumidor real (brief: "avoid
# dimensional explosion"). Reusa o que agent/adaptive_planner.py/routing.py
# JÁ decidiram, nunca inventa uma 2ª leitura de ambiguidade/complexidade.
# ---------------------------------------------------------------------------
def context_key(task) -> dict:
    routed = task.context.get("routed") if isinstance(task.context, dict) else None
    planning = task.context.get("planning") if isinstance(task.context, dict) else None
    return {
        "domain": (routed or {}).get("intent", "GENERAL"),
        "complexity": (planning or {}).get("complexity", ""),
        "ambiguous": bool((planning or {}).get("evidence_requirement", "NONE") != "NONE"),
    }


def build_outcome_record(task, *, trust: str) -> dict:
    """Só campos com um consumidor real de aprendizagem (brief: "Do NOT
    blindly implement all fields... Avoid raw prompt/tool-output
    persistence"). Nunca guarda prompts, saída de tools, nem
    chain-of-thought — só metadados estruturados e referências (mesmo
    princípio de agent/epistemic.py::evidence_from_tool_result())."""
    from . import execution_controller as execctl
    from . import failure_intelligence as fi
    from .adaptive_planner import material_replans
    planning = (task.context.get("planning") or {}) if isinstance(task.context, dict) else {}
    exec_plan = (task.context.get("exec_plan") or {}) if isinstance(task.context, dict) else {}
    resource_placement = (task.context.get("resource_placement") or {}) if isinstance(task.context, dict) else {}
    ex_state = execctl.state(task)
    fi_state = fi.state(task) if isinstance(task.context, dict) else {}
    repairs = fi_state.get("repairs", [])
    validated_repairs = [r for r in repairs if r.get("outcome") in ("REPAIR_CONFIRMED", "REPAIR_SUPPORTED")]
    # lê o diagnóstico JÁ feito por _on_step_failure() (spec real, ver
    # classify_failure()) — nunca reclassifica aqui com spec=None, que
    # devolveria sempre "TOOL" (achado ao desenhar este campo: spec=None
    # faz classify_failure() retornar cedo, nunca chegando ao regex de
    # RESOURCE) e mascararia todas as falhas de recurso reais.
    resource_failure = any(d.get("failure_class") == "RESOURCE"
                           for d in fi_state.get("diagnoses", {}).values())
    latency = None
    if task.started_at and task.finished_at:
        latency = round(task.finished_at - task.started_at, 3)
    from .verification import outcome_class as _outcome_class
    desfecho = _outcome_class(task)
    return {
        "trust": trust,
        # M34.1 §8: O QUE A TASK PRODUZIU, ao lado do quanto se pode aprender
        # com ela. Campo NOVO num registo existente, sem memória nova e sem
        # tocar em authority: sem isto, "documentou correctamente uma falha" e
        # "falhou" chegavam a M20/M30 com a mesma forma.
        "outcome_class": desfecho["class"],
        "expected_negative": bool(desfecho["expected_negative"]),
        "context": context_key(task),
        # missão M30: DE QUEM é este ponto de dados, e SOB QUE POLICY foi
        # produzido. Sem `task_id`, M30 não consegue recusar contaminação
        # entre tasks; sem `policy_version`, uma policy podia justificar-se
        # com os desfechos que ela própria gerou — a auto-justificação que a
        # missão proíbe. Registos anteriores a M30 não têm as chaves e são
        # lidos como task desconhecida / policy 0, nunca como confirmação.
        "task_id": getattr(task, "id", ""),
        "policy_version": int((task.context.get("decision_policy") or {}).get("version", 0))
                          if isinstance(task.context, dict) else 0,
        "strategy": planning.get("strategy", ""),
        "planning_depth": planning.get("planning_depth", ""),
        "team_mode": bool(planning.get("team_mode", False)),
        "skill_id": planning.get("skill_id", ""),
        "skill_action": planning.get("skill_action", ""),
        # missão M31: QUE VERSÃO do procedimento correu. Sem isto, uma
        # evolução de skill não consegue separar os desfechos da versão nova
        # dos da antiga, e justificava-se com a amostra que ela própria
        # substituiu. Mesma razão e mesma forma que `policy_version` de M30.
        "skill_version": int(((task.context.get("skill") or {}).get("recommended") or {})
                             .get("version", 0) or 0)
                         if isinstance(task.context, dict) else 0,
        "model": task.model or "",
        # missão M21: primeiro sinal REAL de desfecho por placement — M20
        # (docs/LUNA-OUTCOME-LEARNING.md, LIMITATIONS) explicitamente não
        # tinha consumidor para isto. `placement` é o LABEL do broker
        # (LOCAL/REMOTE_CANDIDATE/PARALLEL_CANDIDATE, ver agent/broker.py::
        # Plan) — nesta missão só LOCAL corresponde a execução real (decisão
        # do utilizador de não ligar um 2º placement vivo), mas o campo
        # regista o que foi PLANEADO, não uma promessa de execução remota.
        "placement": exec_plan.get("placement", ""),
        "resource_class": resource_placement.get("requirement_class", ""),
        "resource_downgraded": bool(resource_placement.get("downgraded", False)),
        "resource_failure": resource_failure,
        "verification_level": planning.get("verification_level", ""),
        # M36.3c: atrito real (decision_policy.utility), não rondas de revisão
        "replans": len(material_replans(planning)),
        "replans_semantics": REPLANS_SEMANTICS,
        "consecutive_failures_peak": ex_state.get("total_failures", 0),
        "repair_used": bool(validated_repairs),
        "repair_strategies": sorted({r["strategy"] for r in validated_repairs}),
        "tool_calls": len(task.steps),
        "latency_s": latency,
        "task_status": task.status.value,
        # missão M26.1: que modalidades a task EXIGIU e se alguma ficou sem
        # extractor. Dois campos, não a estrutura toda: é o suficiente para M20
        # responder "tasks multimodais falham mais?" e "quanto custa uma
        # modalidade bloqueada?", e o resto não teria consumidor.
        "modalities": [m for m in (planning.get("modality") or {}).get("required", [])
                       if m != "TEXT"],
        "modality_blocked": bool((planning.get("modality") or {}).get("blocked")),
        # missão M28: que estrutura de planeamento esta task usou e quanto
        # trabalho verificado sobreviveu aos replaneamentos. É o que permite a
        # M20 responder "que decomposições funcionam?" e "que granularidade
        # obriga a replanear mais?" — sem um segundo sistema de aprendizagem:
        # os campos entram no MESMO registo e são agregados pelo MESMO
        # mecanismo de sempre. Chave `hierarchical=False` nas tasks planas.
        **_hierarchy_fields(task),
        # missão M29: com que PROFUNDIDADE se verificou, com que resultado, e
        # se houve algum caminho de evidência independente. É o que permite a
        # M20 responder "que estratégias de verificação apanham de facto erros?"
        # — e, ao contar VERIFIED vs INSUFFICIENT, medir falso sucesso em vez
        # de o inferir. Chave `verification_used=False` nas tasks sem critérios.
        **_verification_fields(task),
        "ts": time.time(),
    }


def _hierarchy_fields(task) -> dict:
    from . import hierarchy as hier
    return hier.outcome_fields(task)


def _verification_fields(task) -> dict:
    from . import verification as verif
    return verif.outcome_fields(task)


# ---------------------------------------------------------------------------
# ORQUESTRAÇÃO — ponto único chamado por agent/runtime.py::run() (finally),
# ao lado de consider_task_outcome()/consider_skill_outcome()/
# consider_failure_outcomes() já existentes. DO NOT STORE BY DEFAULT: só
# desfechos elegíveis (VERIFIED_*) geram candidato; UNVERIFIED/CONFLICTING
# nunca são persistidos como evidência de aprendizagem (mas o TRUST fica
# sempre visível no evento devolvido, para observabilidade).
# ---------------------------------------------------------------------------
def record_outcome(task, store) -> Optional[dict]:
    if not isinstance(getattr(task, "context", None), dict):
        return None
    from .contracts import TaskState
    if task.status not in (TaskState.COMPLETED, TaskState.FAILED):
        return None
    trust = classify_outcome_trust(task)
    record = build_outcome_record(task, trust=trust)
    outcome_state(task)["record"] = record
    promoted = False
    if store is not None and trust in _LEARNING_ELIGIBLE_TRUST:
        from .memory_governance import candidate_from_learning_outcome, evaluate_candidate, promote
        candidate = candidate_from_learning_outcome(task, record)
        if candidate is not None:
            decision = evaluate_candidate(candidate, store)
            item = promote(decision, store)
            promoted = item is not None
    return {"trust": trust, "promoted": promoted, "record": record}


# ---------------------------------------------------------------------------
# INCERTEZA — intervalo de Wilson (fórmula fechada, sem dependências
# externas — stdlib-only). Escolhido por ser o método mais simples com
# comportamento correcto em n pequeno (ao contrário do intervalo normal
# ingénuo, nunca produz limites fora de [0,1] nem colapsa para 0 largura
# com n=1). z=1.96 ~ 95% — documentado, não escondido; nunca convertido
# num "score" proprietário.
# ---------------------------------------------------------------------------
def wilson_interval(successes: int, n: int, *, z: float = 1.96) -> tuple[float, float]:
    if n <= 0:
        return (0.0, 1.0)   # sem amostra: incerteza máxima, nunca 0 nem 1
    phat = successes / n
    denom = 1 + z * z / n
    center = (phat + z * z / (2 * n)) / denom
    margin = (z * math.sqrt((phat * (1 - phat) + z * z / (4 * n)) / n)) / denom
    return (max(0.0, center - margin), min(1.0, center + margin))


def gate_state(n: int, ci_width: float, *, min_samples: int) -> str:
    """INSUFFICIENT_DATA < EMERGING < SUPPORTED < STRONG — exige AMBOS
    amostra suficiente E intervalo suficientemente estreito para cada
    patamar (uma amostra grande mas inconsistente nunca vira STRONG só por
    n alto)."""
    best = "INSUFFICIENT_DATA"
    for label in ("EMERGING", "SUPPORTED", "STRONG"):
        if n >= min_samples * _GATE_MULTIPLIERS[label] and ci_width <= _GATE_MAX_CI_WIDTH[label]:
            best = label
    return best


# ---------------------------------------------------------------------------
# AGREGAÇÃO — motor GENÉRICO único (brief: "Prefer one coherent governed
# learning structure with typed entries", nunca 6 perfis bespoke). Qualquer
# dimensão gravada em build_outcome_record() é agregável através do MESMO
# `aggregate()`, filtrando por igualdade exacta de campos do `meta`
# persistido — scroll+filtro Python sobre um scan bounded (limit=1000,
# mesmo padrão de agent/memory.py::sweep_expired()), NUNCA uma 2ª base de
# dados: Qdrant já suporta filtro exacto por payload (agent/qstore.py::count()/
# scroll()), e à escala real de UM projecto local (dezenas/centenas de
# tasks, nunca milhões) uma agregação em Python sobre um scroll bounded é
# perfeitamente adequada — SQL-style GROUP BY nativo seria complexidade sem
# benefício mensurável aqui (documentado, não assumido).
# ---------------------------------------------------------------------------
def aggregate(store, project_id: str, *, filters: dict, config,
              eligible=None, metrics=()) -> dict:
    """`filters` casa contra `meta` E `meta["context"]` (achatado): p.ex.
    {"strategy": "TEAM", "domain": "RESEARCH"} — "domain" resolve para
    meta["context"]["domain"]. Devolve SEMPRE estrutura completa (n,
    sucessos, taxa, intervalo, gate) — nunca um escalar solto.

    Missão M30 (aditivo, ambos omissos = comportamento idêntico ao pré-M30):
    `eligible` é um predicado sobre o registo que descarta desfechos não
    elegíveis para optimização (ver agent/decision_policy.py::
    eligible_for_optimization) — está AQUI, e não num segundo agregador,
    porque duas estatísticas paralelas divergiriam. `metrics` nomeia campos
    numéricos a somar como média, para que a função de utilidade
    multidimensional saia do MESMO varrimento e da MESMA amostra que a taxa
    de sucesso."""
    if store is None:
        return {"n": 0, "successes": 0, "success_rate": 0.0, "ci": (0.0, 1.0),
               "ci_width": 1.0, "gate": "INSUFFICIENT_DATA", "filters": filters,
               "metrics": {}, "task_ids": [], "policy_versions": [],
               "incompatible_metrics": {}}
    items = store.list(project_id, type="OUTCOME", limit=_MAX_OUTCOMES_SCANNED)
    n, successes, partial, failures = 0, 0, 0, 0
    somas: dict[str, float] = {m: 0.0 for m in metrics}
    contas: dict[str, int] = {m: 0 for m in metrics}
    task_ids: list[str] = []
    versoes: set = set()
    descartados = 0
    incompativeis: dict[str, int] = {}
    for it in items:
        meta = it.get("meta") or {}
        if eligible is not None and not eligible(meta):
            # M30.1: contado, não apenas ignorado. A fracção de desfechos que
            # a verificação NÃO conseguiu suportar é ela própria um sinal —
            # é o que permite a M30 notar que uma policy deixou de produzir
            # resultados verificáveis, em vez de a ver saudável nos poucos
            # que sobraram.
            descartados += 1
            continue
        # achatado: filtros podem nomear tanto um campo de topo
        # (strategy/skill_id/team_mode/...) como uma dimensão de contexto
        # (domain/complexity/ambiguous, guardadas em meta["context"]) —
        # SEMPRE os dois lados verificados, nunca um filtro ignorado
        # silenciosamente por não reconhecer a chave. Desempate (achado do
        # verifier): campo de TOPO vence sempre um nome igual dentro de
        # context — hoje sem colisão real (domain/complexity/ambiguous só
        # existem em context; strategy/skill_id/team_mode só no topo), mas
        # explícito aqui para não depender de uma coincidência de nomes.
        flat = {**meta.get("context", {}), **meta}
        if not all(flat.get(k) == v for k, v in filters.items()):
            continue
        n += 1
        trust = meta.get("trust", "")
        if trust == "VERIFIED_SUCCESS":
            successes += 1
        elif trust == "VERIFIED_PARTIAL":
            partial += 1
        elif trust == "VERIFIED_FAILURE":
            failures += 1
        if meta.get("task_id"):
            task_ids.append(meta["task_id"])
        versoes.add(int(meta.get("policy_version", 0) or 0))
        for m in metrics:
            if m == "replans" and replans_semantics(meta) != REPLANS_SEMANTICS:
                # M36.3d: semântica antiga, outra grandeza. O desfecho conta
                # para a taxa; o valor não entra na média, e fica contado.
                incompativeis[m] = incompativeis.get(m, 0) + 1
                continue
            v = meta.get(m)
            if isinstance(v, bool):
                v = 1.0 if v else 0.0
            if isinstance(v, (int, float)):
                somas[m] += float(v)
                contas[m] += 1
    min_samples = getattr(config, "outcome_learning_min_samples", 5)
    rate = successes / n if n else 0.0
    lo, hi = wilson_interval(successes, n)
    return {"n": n, "successes": successes, "partial": partial, "failures": failures,
           "success_rate": round(rate, 3), "ci": (round(lo, 3), round(hi, 3)),
           "ci_width": round(hi - lo, 3), "gate": gate_state(n, hi - lo, min_samples=min_samples),
           "filters": filters,
           "metrics": {m: round(somas[m] / contas[m], 4) for m in metrics if contas[m]},
           "task_ids": task_ids, "policy_versions": sorted(versoes),
           "skipped": descartados, "incompatible_metrics": incompativeis,
           "verifiable_rate": round(n / (n + descartados), 3) if (n + descartados) else 0.0}


def classify_effect_claim(with_profile: dict, without_profile: dict, *, min_effect: float) -> str:
    """OBSERVED_ASSOCIATION | SUPPORTED_EFFECT | UNKNOWN_CAUSE — brief,
    secção CAUSAL ATTRIBUTION: nunca reivindica causalidade a partir de
    associação não controlada. Nunca "skill was responsible" sem os dois
    lados (com/sem) terem evidência suficiente E não sobreporem."""
    if with_profile["gate"] == "INSUFFICIENT_DATA" or without_profile["gate"] == "INSUFFICIENT_DATA":
        return "UNKNOWN_CAUSE"
    delta = with_profile["success_rate"] - without_profile["success_rate"]
    lo_w, hi_w = with_profile["ci"]
    lo_wo, hi_wo = without_profile["ci"]
    non_overlapping = lo_w > hi_wo or lo_wo > hi_w
    strong_both = with_profile["gate"] in ("SUPPORTED", "STRONG") and without_profile["gate"] in ("SUPPORTED", "STRONG")
    if strong_both and non_overlapping and abs(delta) >= min_effect:
        return "SUPPORTED_EFFECT"
    if abs(delta) >= min_effect:
        return "OBSERVED_ASSOCIATION"
    return "UNKNOWN_CAUSE"


def explain(store, project_id: str, *, filters: dict, config) -> dict:
    """Resposta estruturada a "WHY was this strategy selected?" (brief,
    secção EXPLAINABILITY) — inclui SEMPRE amostra e incerteza, nunca só a
    conclusão."""
    profile = aggregate(store, project_id, filters=filters, config=config)
    lo, hi = profile["ci"]
    text = (f"{profile['n']} amostra(s), {profile['successes']} sucesso(s) verificado(s) "
           f"({profile['success_rate']*100:.0f}%, IC95%=[{lo*100:.0f}%,{hi*100:.0f}%]), "
           f"evidência: {profile['gate']}.")
    return {**profile, "explanation": text}


# ---------------------------------------------------------------------------
# AJUSTE DE DECISÃO — sempre um DELTA aditivo e bounded sobre o gain de
# agent/adaptive_planner.py::_decide_team()/_evaluate_skill_reuse(), NUNCA
# uma substituição da decisão base. Nunca considera latência: o delta só lê
# `success_rate`/gate (qualidade verificada), por construção nunca optimiza
# velocidade à custa de correcção (brief: "QUALITY VS LATENCY").
# ---------------------------------------------------------------------------
_MAX_ADJUSTMENT_DELTA = 0.2


def team_learning_adjustment(task, *, route, complexity: str, store, config) -> tuple[float, Optional[dict]]:
    if store is None:
        return 0.0, None
    project_id = getattr(task, "project", "") or ""
    if not project_id:
        return 0.0, None
    base_filters = {"domain": route.intent, "complexity": complexity}
    with_team = aggregate(store, project_id, filters={**base_filters, "team_mode": True}, config=config)
    without_team = aggregate(store, project_id, filters={**base_filters, "team_mode": False}, config=config)
    min_effect = getattr(config, "outcome_learning_min_effect", 0.15)
    effect = classify_effect_claim(with_team, without_team, min_effect=min_effect)
    delta = with_team["success_rate"] - without_team["success_rate"]
    explanation = {"dimension": "team", "context": base_filters, "with": with_team,
                   "without": without_team, "effect": effect}
    if effect != "SUPPORTED_EFFECT":
        return 0.0, explanation
    bounded = max(-_MAX_ADJUSTMENT_DELTA, min(_MAX_ADJUSTMENT_DELTA, delta))
    explanation["applied_delta"] = round(bounded, 3)
    return bounded, explanation


def skill_learning_adjustment(task, *, skill_id: str, route, store, config) -> tuple[Optional[str], Optional[dict]]:
    """Devolve ("FAVOR_ADOPT"|"FAVOR_BASELINE"|None, explicação). Nunca
    "FAVOR_REJECT": REJECT continua reservado a incompatibilidade
    estrutural (failure_mode/tool ausente — agent/adaptive_planner.py::
    _evaluate_skill_reuse()), um sinal mais forte do que taxa histórica."""
    if store is None or not skill_id:
        return None, None
    project_id = getattr(task, "project", "") or ""
    if not project_id:
        return None, None
    filters = {"skill_id": skill_id, "domain": route.intent}
    profile = aggregate(store, project_id, filters=filters, config=config)
    min_effect = getattr(config, "outcome_learning_min_effect", 0.15)
    explanation = {"dimension": "skill", "context": filters, "profile": profile}
    if profile["gate"] not in ("SUPPORTED", "STRONG"):
        return None, explanation
    # Assimetria deliberada (achado do verifier, agora explícito): SUBIR a
    # ADOPT exige o limite INFERIOR do IC de Wilson acima do limiar — a
    # leitura conservadora, porque activar tem custo se estiver errado.
    # DESCER a BASELINE olha só para a taxa observada — recuar ao
    # comportamento pré-M20 nunca precisa do mesmo rigor que escalar acima
    # dele (o baseline já era a escolha segura antes de M20 existir).
    lo, _hi = profile["ci"]
    if lo >= 0.5 + min_effect:
        explanation["decision"] = "FAVOR_ADOPT"
        return "FAVOR_ADOPT", explanation
    if profile["success_rate"] <= 0.5 - min_effect:
        explanation["decision"] = "FAVOR_BASELINE"
        return "FAVOR_BASELINE", explanation
    return None, explanation


def placement_learning_preference(task, *, route, resource_class: str, store, config) -> tuple[Optional[str], Optional[dict]]:
    """Missão M21 — fecha o gap que M20 deixou explícito em LIMITATIONS
    ("TOOL/PLACEMENT LEARNING: não implementado"). Devolve (placement
    preferido | None, explicação): SOFT PREFERENCE apenas — nunca aprova
    migração real (isso é agent/broker.py::migration_gate(), que nesta
    missão devolve sempre approved=False por não haver 2º placement vivo) e
    NUNCA vence um HARD CONSTRAINT de agent/broker.py::
    resource_aware_placement() (memória insuficiente AGORA vence sempre um
    histórico bom — brief: "historical UM790 performance good but current
    insufficient memory must not force UM790"). Compara desfechos por
    placement no MESMO contexto (domain+resource_class) — nunca cria um
    "melhor placement" global; exige gate SUPPORTED/STRONG e ICs de Wilson
    NÃO sobrepostos dos dois lados (mesmo rigor de classify_effect_claim()),
    nunca "o que tem taxa mais alta" sem base estatística."""
    if store is None:
        return None, None
    project_id = getattr(task, "project", "") or ""
    if not project_id:
        return None, None
    filters_base = {"domain": route.intent, "resource_class": resource_class}
    profiles = {p: aggregate(store, project_id, filters={**filters_base, "placement": p}, config=config)
               for p in ("LOCAL", "REMOTE_CANDIDATE", "PARALLEL_CANDIDATE")}
    explanation = {"dimension": "placement", "context": filters_base, "profiles": profiles}
    candidates = [(p, prof) for p, prof in profiles.items() if prof["gate"] in ("SUPPORTED", "STRONG")]
    if len(candidates) < 2:
        return None, explanation
    ranked = sorted(candidates, key=lambda pc: pc[1]["success_rate"], reverse=True)
    best, second = ranked[0], ranked[1]
    min_effect = getattr(config, "outcome_learning_min_effect", 0.15)
    lo_best, _hi_best = best[1]["ci"]
    _lo_second, hi_second = second[1]["ci"]
    if best[1]["success_rate"] - second[1]["success_rate"] >= min_effect and lo_best > hi_second:
        explanation["decision"] = best[0]
        return best[0], explanation
    return None, explanation

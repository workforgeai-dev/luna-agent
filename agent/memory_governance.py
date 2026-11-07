"""LUNA GOVERNED MEMORY (missão M14): a ponte entre trabalho real de uma task
(claims epistémicos M13, resultado de validação, conflitos da equipa) e
`agent/memory.py` (persistência). Princípio fundamental do brief:

    DO NOT STORE BY DEFAULT

Nada entra em memória persistente sem passar por este pipeline. O LLM NUNCA
escreve directamente em MemoryStore — só produz claims (M13), e claims só se
tornam MemoryCandidate aqui, sujeitos a gate epistémico + privacidade +
dedup/conflito + autorização explícita quando necessário.

    CLAIM / TASK OUTCOME
     -> MemoryCandidate
     -> gate de directiva do utilizador (Fase 23)
     -> gate de segredo (Fase 6/7)
     -> gate epistémico (Fase 4)
     -> dedup / conflito (Fase 10/11)
     -> PROMOTE | SUPERSEDE | REJECT | SKIP
     -> agent/memory.py::MemoryStore (só aqui se escreve, nunca antes)

NÃO duplica `agent/epistemic.py` (claims continuam efémeros, este módulo só
lê-os) nem `agent/memory.py` (MemoryStore continua a única forma de tocar no
Qdrant `ai_memory`) — este módulo é só a política de promoção entre os dois,
que antes da M14 não existia (auditoria Fase 0: memória só era escrita
manualmente via `ai memory add`)."""
from __future__ import annotations

import difflib
import re
import time
from dataclasses import dataclass, field
from typing import Optional

from .knowledge import Scope, looks_secret
from .memory import ACTIVE, MemoryError_, MemoryItem, MemoryStore, SecretRejected

# Fase 4: só claims nestes estados podem gerar candidato PERMANENTE.
# CONFLICTING/UNKNOWN/INFERENCE/ASSUMPTION/UNCERTAIN nunca promovem sozinhos —
# ver tabela do brief. A ÚNICA excepção é autorização explícita do utilizador
# (directive == EXPLICIT_STORE, Fase 23), tratada em evaluate_candidate().
_PROMOTABLE_EPISTEMIC_STATUS = {"FACT", "EVIDENCE_SUPPORTED"}

# Fase 12: TTL por tipo, aplicado SÓ à promoção automática (nunca a
# `ai memory add` manual — comportamento existente não muda). None = sem TTL
# (facto/decisão/constraint/preferência tendem a ser duradouros; estado de
# projecto e lições episódicas são mais voláteis).
_DEFAULT_TTL_SECONDS = {
    "PROJECT_STATE": 30 * 86400,
    "TODO": 14 * 86400,
    "EPISODIC": 90 * 86400,
    "LESSON": None,
    "FACT": None,
    "DECISION": None,
    "CONSTRAINT": None,
    "PREFERENCE": None,
    "REFERENCE": None,
    # M20: 180 dias — mais longo que EPISODIC (evento pontual) porque um
    # desfecho contribui para uma ESTATÍSTICA agregada que só faz sentido
    # com uma janela mais larga, mas ainda finito: ambiente/tools/modelos
    # mudam, e um outcome de há 2 anos não deve pesar indefinidamente
    # (brief M20, secção FORGETTING/DECAY e vector de segurança "stale
    # environment outcome being applied to current environment").
    "OUTCOME": 180 * 86400,
}

_DUP_RATIO = 0.92   # difflib.SequenceMatcher: >=92% -> mesmo facto, não dois
_CONFIDENCE_RANK = {"CONFIRMED": 0, "USER_STATED": 1, "INFERRED": 2, "MODEL_INFERRED": 3}


def _observe_store(store, event: str, **fields) -> None:
    """Best-effort; um store fake/sem observer continua exactamente igual."""
    obs = getattr(store, "observer", None)
    if obs is None:
        return
    try:
        obs.record(event, project_id=fields.pop("project_id", ""), **fields)
    except Exception:
        pass

# Fase 23: directivas explícitas do utilizador sobre memória — interpretação
# determinística (sem LLM), só frases inequívocas. "FORGET" é detectado mas
# NUNCA executado automaticamente por texto livre (apagar o item errado é
# irreversível); fica como sinal para o utilizador usar `ai memory forget
# <id>` explicitamente — mesma cautela do resto do sistema com acções
# destrutivas.
_DO_NOT_STORE_PHRASES = ("não guardes", "nao guardes", "não guardar isto", "nao guardar isto",
                         "não memorizes", "nao memorizes", "não gravar isto", "nao gravar isto",
                         "não quero que guardes", "nao quero que guardes")
_FORGET_PHRASES = ("esquece isto", "esquece-te disto", "apaga da memória", "apaga da memoria")
_PROJECT_ONLY_PHRASES = ("só para este projeto", "so para este projeto", "apenas este projeto",
                         "só neste projeto", "so neste projeto")
_TEMPORARY_PHRASES = ("isto é temporário", "isto e temporario", "só para esta tarefa",
                      "so para esta tarefa", "não precisa de ficar guardado", "nao precisa de ficar guardado")
# «Lembra-te que X» / «Guarda na memória que X»: com «que» o resto é uma
# proposição, não um objecto a ler («guarda na memória o conteúdo de a.txt»)
_EXPLICIT_STORE_PHRASES = ("guarda isto", "lembra-te disto", "memoriza isto", "grava isto na memória",
                           "lembra-te disso", "lembra-te que", "memoriza que",
                           "guarda na memória que", "grava na memória que")
# «guarda isto na memória: X» gravava «na memória: X» (opevo 2026-10-06)
_DIRECTIVA_EXPLICITA = re.compile(
    "(?:" + "|".join(map(re.escape, _EXPLICIT_STORE_PHRASES)) + r")"
    r"(?:\s+n[ao]\s+(?:tua\s+|minha\s+)?mem[óo]ria)?\s*[:;,.-]?\s*", re.I)
# Directiva PURA: só guardar, nada para executar. Um segundo verbo de acção
# ou um destino que não é a memória («guarda isto em fuso.txt») tira-a daqui
# e o pedido segue para o agente («Guarda isto: X. Escreve-o em fuso.txt.»).
_POR_FAVOR = re.compile(r"^\s*(?:por\s+favor\s*,?\s*)", re.I)
_DESTINO = re.compile(r"(?:(?:tamb[ée]m|s[óo]|ainda)\s+)?(?:em|no|na|nos|nas|num|numa|para|dentro)\b", re.I)
# «X em notas.txt»: destino ficheiro no fim da declaração
_DESTINO_FICHEIRO = re.compile(r"\s(?:em|no|na|para)\s+(?:[oa]\s+)?[\w./-]*\w\.[A-Za-z]\w{0,7}$", re.I)
_OUTRA_ACCAO = re.compile(
    r"(?:^|[.;!?:]\s*|\be\s+|,\s*)(?:(?:depois|a\s+seguir|em\s+seguida|tamb[ée]m|logo|ainda)\s*,?\s+)?"
    r"(?:cria|escreve|corre|executa|apaga|remove|elimina|instala|abre|envia|commita|adiciona"
    r"|acrescenta|insere|faz|gera|mostra|pesquisa|procura|lista|actualiza|atualiza|edita|altera"
    r"|muda|copia|move|descarrega|configura|diz|explica|responde|resume|verifica|confirma|testa"
    r"|calcula|traduz|p[õo]e|quero\s+que|preciso\s+que|podes|consegues)\b", re.I)
# segunda frase («X. Commita.», «X; a seguir corre os testes»): a lista de verbos
# nunca é completa; mais do que uma frase não é directiva pura. Abreviaturas
# («Dr. Silva») caem do lado seguro: seguem para o agente, como na base.
_OUTRA_FRASE = re.compile(r"[.;!?]\s+\S")
# «guarda isto: X\nrm -rf docs», «X && commita»: a segunda ordem perdia-se e a
# task fechava COMPLETED só com a gravação (sec-review 2026-10-06)
_OUTRA_LINHA = re.compile(r"\n\s*\S|&&|\|\|")


def interpret_memory_directive(text: str) -> Optional[str]:
    """Fase 23: devolve DO_NOT_STORE|FORGET|PROJECT_ONLY|TEMPORARY|
    EXPLICIT_STORE ou None. Verificação por frase literal (PT-PT), nunca por
    classificação probabilística — uma directiva sobre memória tem de ser
    previsível."""
    t = (text or "").lower()
    if any(p in t for p in _DO_NOT_STORE_PHRASES):
        return "DO_NOT_STORE"
    if any(p in t for p in _FORGET_PHRASES):
        return "FORGET"
    if any(p in t for p in _EXPLICIT_STORE_PHRASES):
        return "EXPLICIT_STORE"
    if any(p in t for p in _PROJECT_ONLY_PHRASES):
        return "PROJECT_ONLY"
    if any(p in t for p in _TEMPORARY_PHRASES):
        return "TEMPORARY"
    return None


def pure_store_declaration(text: str) -> str:
    """A declaração a guardar quando o pedido é SÓ uma directiva EXPLICIT_STORE
    («guarda isto na memória: X», «X. Lembra-te disto.»); "" caso contrário.
    Pedido puro não precisa de planeador nem de tools: escrever .env ou
    config.json no cwd não é guardar na memória (opevo 2026-10-06)."""
    t = _POR_FAVOR.sub("", text or "").strip()
    if interpret_memory_directive(t) != "EXPLICIT_STORE":
        return ""
    inicio = _DIRECTIVA_EXPLICITA.match(t)
    fim = t.rstrip(" \t\n.!")
    no_fim = [m for m in _DIRECTIVA_EXPLICITA.finditer(fim)
              if m.end() == len(fim) and fim[:m.start()].rstrip()[-1:] in tuple(".;!?,:")]
    if inicio and _DESTINO.match(t, inicio.end()) or not (inicio or no_fim):
        return ""
    declaracao = _DIRECTIVA_EXPLICITA.sub("", t).strip(" \t\n:;,.-")
    if (not declaracao or _OUTRA_ACCAO.search(declaracao) or _OUTRA_FRASE.search(declaracao)
            or _OUTRA_LINHA.search(declaracao) or _DESTINO_FICHEIRO.search(declaracao)):
        return ""
    return declaracao


@dataclass
class MemoryCandidate:
    """Fase 5: nunca é memória — é uma PROPOSTA sujeita ao pipeline abaixo."""
    content: str
    project_id: str
    subject: str = ""
    type: str = "FACT"
    source: str = "system"
    confidence: str = "MODEL_INFERRED"
    scope: str = Scope.PROJECT
    tags: list = field(default_factory=list)
    rationale: str = ""             # porque é candidato — auditoria, nunca chain-of-thought
    epistemic_status: str = ""      # "" quando não vem de uma claim (ex.: episódio de falha)
    meta: dict = field(default_factory=dict)   # M20: ver MemoryItem.meta — vazio para todos os outros tipos
    valid_from: Optional[float] = None          # 5D: validade herdada de uma claim
    valid_until: Optional[float] = None


@dataclass
class PromotionDecision:
    action: str                     # PROMOTE | SUPERSEDE | REJECT | SKIP
    reason: str
    candidate: MemoryCandidate
    existing_id: str = ""


def _normalize(s: str) -> str:
    return " ".join((s or "").lower().split())


def _texts_equivalent(a: str, b: str) -> bool:
    an, bn = _normalize(a), _normalize(b)
    if not an or not bn:
        return False
    if an == bn:
        return True
    return difflib.SequenceMatcher(None, an, bn).ratio() >= _DUP_RATIO


def _find_match(candidate: MemoryCandidate, existing_items: list[dict]) -> Optional[dict]:
    """Semelhança textual (`_texts_equivalent`) assume semântica de CRENÇA —
    dois textos parecidos são a MESMA afirmação reexpressa, logo um
    dedup/SUPERSEDE correcto. type="OUTCOME" (M20) é estruturalmente
    diferente: cada item é um PONTO DE DADOS independente de uma amostra
    estatística, e o template curto e fixo de
    `candidate_from_learning_outcome()` faz com que dois outcomes de tasks
    DIFERENTES mas com o mesmo padrão (esperado, até desejável, para
    agregação) possam ultrapassar o limiar de semelhança só por coincidência
    de dígitos no id embutido (medido em teste: ids aleatórios de 12 hex
    produziram >=92% de semelhança) — entropia no texto é probabilística,
    não uma garantia. Por isso OUTCOME nunca cai no fallback textual: só o
    `subject` (sempre único por task.id, ver candidate_from_learning_outcome)
    decide dedup, o que é determinístico e correcto para amostras."""
    for it in existing_items:
        if candidate.subject and it.get("subject") == candidate.subject:
            return it
        if candidate.type == "OUTCOME":
            continue
        if _texts_equivalent(candidate.content, it.get("content", "")):
            return it
    return None


def evaluate_candidate(candidate: MemoryCandidate, store: MemoryStore, *,
                       directive: Optional[str] = None, world=None) -> PromotionDecision:
    """Fase 5: pipeline completo. NUNCA chama store.add()/supersede() — só
    decide. `promote()` é quem executa a decisão.

    M27: `world` (um entities.WorldModelStore) é opcional e serve a separação
    de posse — estrutura é do World Model, texto é da memória. Sem ele, o
    comportamento é exactamente o de sempre."""
    if directive == "DO_NOT_STORE":
        return PromotionDecision("SKIP", "utilizador pediu para não guardar (Fase 23)", candidate)
    if directive == "TEMPORARY":
        return PromotionDecision("SKIP", "utilizador marcou como temporário/task-only (Fase 23)", candidate)

    # Fase 6/7: segredo nunca passa, mesmo com autorização explícita — 'guarda
    # isto' autoriza PERSISTÊNCIA, não anula a proibição de guardar segredos.
    if looks_secret(candidate.content) or looks_secret(candidate.subject):
        return PromotionDecision("REJECT", "conteúdo contém padrão de segredo (Fase 6)", candidate)

    # Fase 4: gate epistémico. 'guarda isto' explícito (Fase 23) é a ÚNICA
    # forma de ultrapassar um status fraco — o utilizador está a assumir
    # autoridade directa sobre o que fica guardado, o mesmo princípio que já
    # eleva CONFIDENCE a USER_STATED em agent/memory.py.
    if (directive != "EXPLICIT_STORE" and candidate.epistemic_status
            and candidate.epistemic_status not in _PROMOTABLE_EPISTEMIC_STATUS):
        return PromotionDecision(
            "SKIP", f"epistemic status {candidate.epistemic_status} não promove sozinho (Fase 4)", candidate)

    if directive == "PROJECT_ONLY":
        candidate.scope = Scope.PROJECT

    if not candidate.content.strip():
        return PromotionDecision("REJECT", "conteúdo vazio", candidate)

    # M27: se o candidato é só "existe uma entidade com este nome", isso já
    # está representado no World Model com proveniência e validade temporal.
    # Guardá-lo outra vez como texto cria duas verdades que divergem, e é a
    # de texto que fica sem saber quando deixou de ser verdade.
    if world is not None and directive != "EXPLICIT_STORE":
        from .entities import duplicate_of_world_model
        dono = duplicate_of_world_model(world, subject=candidate.subject,
                                        project_id=candidate.project_id,
                                        type=candidate.type)
        if dono is not None:
            return PromotionDecision(
                "SKIP", f"estrutura pertence ao World Model ({dono['type']} {dono['entity_id']})",
                candidate)

    # Fase 10/11: dedup/conflito contra o que já está ACTIVE no mesmo tipo E
    # no MESMO scope — scope é uma fronteira de isolamento (agent/knowledge.py
    # Scope.GLOBAL vs PROJECT), nunca colapsada por dedup (achado do
    # `verifier`: sem este filtro, um item GLOBAL curado manualmente podia
    # ser SUPERSEDED por um candidato automático PROJECT só por coincidência
    # de subject/texto).
    existing_items = [it for it in store.list(candidate.project_id, type=candidate.type,
                                              status=ACTIVE, limit=200)
                      if it.get("scope", Scope.PROJECT) == candidate.scope]
    match = _find_match(candidate, existing_items)
    if match is not None:
        if _texts_equivalent(candidate.content, match.get("content", "")):
            return PromotionDecision("SKIP", "duplicado — memória equivalente já activa", candidate,
                                     existing_id=match.get("mem_id", ""))
        # 5D: uma candidato automático mais fraco nunca faz downgrade de uma
        # crença mais forte. `EXPLICIT_STORE` é autoridade directa do
        # utilizador e não é silencioso; continua a poder substituir.
        cand_rank = _CONFIDENCE_RANK.get(candidate.confidence, 3)
        old_rank = _CONFIDENCE_RANK.get(match.get("confidence", ""), 3)
        if directive != "EXPLICIT_STORE" and cand_rank > old_rank:
            _observe_store(store, "knowledge.memory.downgrade_blocked",
                           project_id=candidate.project_id, outcome="SKIP",
                           reason_code="downgrade",
                           confidence=candidate.confidence)
            return PromotionDecision(
                "SKIP",
                f"candidato {candidate.confidence} não substitui memória "
                f"{match.get('confidence')} (sem downgrade silencioso)",
                candidate, existing_id=match.get("mem_id", ""))
        return PromotionDecision(
            "SUPERSEDE", "mesmo subject, conteúdo mudou — substitui em vez de duplicar",
            candidate, existing_id=match.get("mem_id", ""))

    return PromotionDecision("PROMOTE", "passou dedup/conflito/privacidade/epistémico/directiva", candidate)


def promote(decision: PromotionDecision, store: MemoryStore) -> Optional[MemoryItem]:
    """Único ponto de escrita automática em MemoryStore. REJECT/SKIP nunca
    tocam o store."""
    if decision.action in ("REJECT", "SKIP"):
        return None
    c = decision.candidate
    ttl = _DEFAULT_TTL_SECONDS.get(c.type)
    expires_at = (time.time() + ttl) if ttl else None
    validity = {}
    if c.valid_from is not None:
        validity["valid_from"] = c.valid_from
    if c.valid_until is not None:
        validity["valid_until"] = c.valid_until
    try:
        if decision.action == "SUPERSEDE":
            # meta segue mesmo em SUPERSEDE (achado do verifier M20): hoje
            # nenhum candidato type="OUTCOME" atinge este ramo (subject
            # único por task.id, ver candidate_from_learning_outcome()),
            # mas se algum dia atingir, meta={} silencioso apagaria a
            # amostra de aggregate() sem erro nem log — nunca aceitável.
            return store.supersede(decision.existing_id, c.content, project_id=c.project_id,
                                   type=c.type, confidence=c.confidence,
                                   subject=c.subject, scope=c.scope, tags=c.tags,
                                   expires_at=expires_at, meta=c.meta, **validity)
        return store.add(c.content, project_id=c.project_id, type=c.type, source=c.source,
                         confidence=c.confidence, scope=c.scope, tags=c.tags,
                         subject=c.subject, expires_at=expires_at, meta=c.meta,
                         **validity)
    except (SecretRejected, MemoryError_):
        return None


# ---------------------------------------------------------------------------
# Construtores de candidato (Fase 5): a ÚNICA forma de gerar um MemoryCandidate
# a partir de trabalho real da task. Nada mais no codebase deve construir um
# MemoryCandidate directamente com dados de produção.
# ---------------------------------------------------------------------------

_EPISTEMIC_TO_MEMORY_CONFIDENCE = {
    "FACT": "CONFIRMED", "EVIDENCE_SUPPORTED": "USER_STATED",
    "INFERENCE": "MODEL_INFERRED", "ASSUMPTION": "MODEL_INFERRED",
    "UNCERTAIN": "MODEL_INFERRED", "UNKNOWN": "MODEL_INFERRED", "CONFLICTING": "MODEL_INFERRED",
}


def candidate_from_claim(task, claim_id: str, *, type: str = "FACT",
                         source: str = "system") -> Optional[MemoryCandidate]:
    """Fase 4/5/19: claim epistémica (M13) -> candidato. Nunca promove uma
    claim STALE como se fosse conhecimento actual (Fase 9/12) — quem chama
    ainda passa pelo gate epistémico de evaluate_candidate()."""
    from .epistemic import explain, state as epi_state
    ex = explain(task, claim_id)
    if not ex or not ex.get("value", "").strip():
        return None
    project_id = getattr(task, "project", "") or ""
    if not project_id:
        return None
    if ex["freshness"] == "STALE":
        return None
    confidence = _EPISTEMIC_TO_MEMORY_CONFIDENCE.get(ex["status"], "MODEL_INFERRED")
    # Uma resposta do LLM (basis INFERRED/ASSUMED) sobe a EVIDENCE_SUPPORTED só
    # por co-ocorrência de chunks RAG/passos ok, sem prova de relevância. Gravá-la
    # como USER_STATED inventava proveniência e, ao ser recuperada, voltava como
    # RELIABLE_SECONDARY a apoiar a resposta seguinte (ciclo auto-reforçado).
    # Sem check determinístico (FACT) fica INFERRED, que é o que ela é.
    claim = epi_state(task)["claims"][claim_id]
    basis = claim.get("basis")
    if basis in ("INFERRED", "ASSUMED") and confidence == "USER_STATED":
        confidence = "INFERRED"
    return MemoryCandidate(
        content=ex["value"], project_id=project_id, subject=ex["subject"], type=type,
        source=source, confidence=confidence,
        scope=Scope.PROJECT, tags=[], rationale=f"claim {claim_id} status={ex['status']}",
        epistemic_status=ex["status"],
        valid_from=claim.get("valid_from"), valid_until=claim.get("valid_until"))


def candidate_from_task_failure(task, *, summary: str, source: str = "system") -> Optional[MemoryCandidate]:
    """Fase 16: 'important failure' -> EPISODIC. Observado directamente (a
    task falhou de facto), por isso confidence=CONFIRMED apesar de não ter
    claim epistémica — não é uma afirmação sobre o mundo, é um registo do que
    aconteceu nesta task."""
    project_id = getattr(task, "project", "") or ""
    summary = (summary or "").strip()
    if not project_id or not summary:
        return None
    return MemoryCandidate(
        content=summary, project_id=project_id, subject=f"falha: {task.request[:120]}",
        type="EPISODIC", source=source, confidence="CONFIRMED", scope=Scope.PROJECT,
        rationale="task terminou FAILED — registo do que foi tentado")


def candidate_from_lesson(task, *, failure: str, recovery: str, source: str = "system") -> Optional[MemoryCandidate]:
    """Fase 17: prepara infra para aprendizagem procedural futura — NÃO cria
    Skill System nesta milestone. Só gera candidato quando há falha REAL
    seguida de reparação VALIDADA (self-review corrigiu e revalidou com
    sucesso), nunca por um palpite único de o que poderia funcionar."""
    project_id = getattr(task, "project", "") or ""
    failure, recovery = (failure or "").strip(), (recovery or "").strip()
    if not project_id or not failure or not recovery:
        return None
    content = f"Falha: {failure}\nRecuperação validada: {recovery}"
    return MemoryCandidate(
        content=content, project_id=project_id, subject=f"lição: {task.request[:120]}",
        type="LESSON", source=source, confidence="CONFIRMED", scope=Scope.PROJECT,
        rationale="self-review reparou e revalidou com sucesso (verdict PASS/EXECUTED)")


def candidate_from_repair_outcome(task, *, failure_class: str, strategy: str, outcome: str,
                                  step_n: int, source: str = "system") -> Optional[MemoryCandidate]:
    """Missão M19: ponte entre agent/failure_intelligence.py e a memória
    governada — o MESMO gate (dedup/segredo/scope) de qualquer outro
    candidato, nunca um caminho de escrita paralelo. Só chamado pelo
    chamador (failure_intelligence.consider_failure_outcomes()) para
    reparações já REPAIR_CONFIRMED/REPAIR_SUPPORTED — confidence reflecte
    directamente essa força (nunca CONFIRMED para um outcome só SUPPORTED).
    Scope de projecto: uma lição de reparação é específica ao comportamento
    OBSERVADO desta tool+causa neste projecto, nunca generalizada
    globalmente a partir de uma única instância (brief: "avoid
    overgeneralisation")."""
    project_id = getattr(task, "project", "") or ""
    if not project_id:
        return None
    confidence = "CONFIRMED" if outcome == "REPAIR_CONFIRMED" else "USER_STATED"
    content = (f"Falha '{failure_class}' no passo {step_n} (tool associada) reparada com "
              f"estratégia '{strategy}'; verificação: {outcome}.")
    return MemoryCandidate(
        content=content, project_id=project_id, subject=f"reparação: {failure_class}:{strategy}",
        type="EPISODIC", source=source, confidence=confidence, scope=Scope.PROJECT,
        rationale=f"m19 repair outcome={outcome}")


def candidate_from_learning_outcome(task, record: dict, *, source: str = "system") -> Optional[MemoryCandidate]:
    """Missão M20: ponte entre agent/outcome_learning.py e a memória
    governada — o MESMO gate (dedup/segredo/scope/epistémico) de qualquer
    outro candidato, nunca um caminho de escrita paralelo. `subject` inclui
    SEMPRE o task.id: ao contrário de todos os outros candidatos (que
    representam uma CRENÇA a substituir quando muda), um outcome é um PONTO
    DE DADOS — dois outcomes da MESMA estratégia no MESMO contexto NUNCA se
    devem SUPERSEDE um ao outro (destruiria a contagem de amostra que a
    agregação precisa); um subject único por task garante que
    `evaluate_candidate()`'s dedup/conflito (Fase 10/11, achado do
    `verifier` sobre scope) nunca colide dois outcomes distintos.
    `record["trust"]` já foi decidido por `outcome_learning.classify_outcome_trust()`
    (VERIFIED_SUCCESS/PARTIAL/FAILURE) — só chamado pelo chamador
    (`outcome_learning.record_outcome()`) para esses 3 valores; nunca para
    UNVERIFIED/CONFLICTING (brief: "weak model self-report should
    contribute little or nothing")."""
    project_id = getattr(task, "project", "") or ""
    trust = record.get("trust", "")
    if not project_id or trust not in ("VERIFIED_SUCCESS", "VERIFIED_PARTIAL", "VERIFIED_FAILURE"):
        return None
    epistemic_status = "FACT" if trust in ("VERIFIED_SUCCESS", "VERIFIED_FAILURE") else "EVIDENCE_SUPPORTED"
    confidence = "CONFIRMED" if trust in ("VERIFIED_SUCCESS", "VERIFIED_FAILURE") else "USER_STATED"
    ctx = record.get("context", {})
    # task.id entra no TEXTO (não só no subject) por legibilidade — mas a
    # unicidade da amostra NUNCA depende deste texto: `_find_match()` trata
    # type="OUTCOME" à parte, ignorando a heurística de semelhança textual
    # (ver comentário lá). Embutir só o id aqui não seria suficiente por si
    # só (medido: dois ids de 12 hex aleatórios podem, por coincidência,
    # produzir >=92% de semelhança contra um template curto e fixo) — a
    # garantia real vem da estrutura do dedup, não de entropia no texto.
    content = (f"Desfecho '{trust}' (task {task.id}) para estratégia '{record.get('strategy','')}' "
              f"(domínio={ctx.get('domain','')}, skill={record.get('skill_id','') or 'nenhuma'}, "
              f"team={record.get('team_mode', False)}).")
    return MemoryCandidate(
        content=content, project_id=project_id, subject=f"outcome:{task.id}",
        type="OUTCOME", source=source, confidence=confidence, scope=Scope.PROJECT,
        rationale=f"m20 outcome trust={trust}", epistemic_status=epistemic_status,
        meta=record)


def candidate_from_team_decision(task, claim_id: str, *, source: str = "system") -> Optional[MemoryCandidate]:
    """Fase 18: conflito da equipa RESOLVIDO (claim_from_team_conflict, M13)
    -> candidato DECISION, nunca o transcript da equipa inteiro."""
    return candidate_from_claim(task, claim_id, type="DECISION", source=source)


# ---------------------------------------------------------------------------
# Ponto de integração único chamado por agent/runtime.py::run() (Fase 20/21)
# ---------------------------------------------------------------------------

def consider_task_outcome(task, store: Optional[MemoryStore]) -> list[dict]:
    """Chamado UMA vez por task (finally block de AgentRuntime.run(), depois
    de sync_completion_from_task — mesmo caminho para single-agent E team,
    Fase 18). DO NOT STORE BY DEFAULT: a maioria das tasks não produz
    NENHUMA promoção — só quando há uma claim epistémica FACT/
    EVIDENCE_SUPPORTED fresca, uma decisão de equipa resolvida, ou uma lição
    validada. Devolve os MemoryItem.payload() efectivamente promovidos
    (lista vazia é o caso normal)."""
    if store is None or not isinstance(getattr(task, "context", None), dict):
        return []
    from .contracts import TaskState
    if task.status not in (TaskState.COMPLETED, TaskState.FAILED, TaskState.INCOMPLETE):
        return []
    directive = interpret_memory_directive(task.request)
    if directive == "DO_NOT_STORE" or "memory_directive" in task.context:
        # directiva pura: o runtime já a gravou e releu (_memoriza)
        return []
    promoted = []

    if task.status == TaskState.COMPLETED:
        for candidate in _promotable_candidates_on_success(task, directive=directive):
            decision = evaluate_candidate(candidate, store, directive=directive)
            item = promote(decision, store)
            if item is not None:
                promoted.append(item.payload())
        from .epistemic import find_claim
        if directive == "EXPLICIT_STORE" and find_claim(task, subject=task.request) is None:
            registo, item = store_explicit(task, store)
            task.context["memory_directive"] = registo
            if item is not None:
                promoted.append(item.payload())
        lesson = _lesson_candidate_if_repaired(task)
        if lesson is not None:
            decision = evaluate_candidate(lesson, store, directive=directive)
            item = promote(decision, store)
            if item is not None:
                promoted.append(item.payload())
    elif task.status == TaskState.FAILED:
        if directive == "EXPLICIT_STORE":
            registo, item = store_explicit(task, store)
            task.context["memory_directive"] = registo
            if item is not None:
                promoted.append(item.payload())
        if _failure_worth_remembering(task):
            summary = "; ".join(task.errors[-2:]) if task.errors else "validação FAIL sem recuperação"
            candidate = candidate_from_task_failure(task, summary=summary)
            if candidate is not None:
                decision = evaluate_candidate(candidate, store, directive=directive)
                item = promote(decision, store)
                if item is not None:
                    promoted.append(item.payload())
    elif directive == "EXPLICIT_STORE":
        # INCOMPLETE: a declaração é do utilizador e não depende do resto da
        # task (Fase 23). Ficava por gravar, com o modelo a dizer «guardado»
        # (opevo 2026-10-06: «cria fuso.txt … e guarda isto», conteúdo
        # derivado por verificar → INCOMPLETE → memória vazia)
        registo, item = store_explicit(task, store)
        task.context["memory_directive"] = registo
        if item is not None:
            promoted.append(item.payload())

    return promoted


def _explicit_store_candidate(task) -> Optional[MemoryCandidate]:
    """Fase 23: 'guarda isto' não pode depender de a capability ser factual
    (register_answer_claim só cria claim para RESEARCH/OSINT/SECURITY/DATA/
    DOCS/STUDY, M13) nem de a task ter terminado COMPLETED — autorização
    explícita do utilizador é o próprio gate aqui, por isso vai directo ao
    task.result sem exigir uma claim epistémica primeiro. Ainda assim passa
    pelos gates de segredo/dedup/scope normais em evaluate_candidate() — só o
    gate epistémico (Fase 4) é ultrapassado. Chamado tanto no ramo COMPLETED
    como no ramo FAILED de consider_task_outcome() (achado do `verifier`: a
    1ª versão só chamava isto em COMPLETED, perdendo silenciosamente um
    'guarda isto' numa task que acaba por falhar).

    O conteúdo é a DECLARAÇÃO do utilizador (o pedido sem a frase-directiva),
    nunca o `task.result`: o resumo do modelo gravado como USER_STATED perdia
    o facto («o prazo é 45 dias» virava «prazo.txt criado com '45 dias'») e
    rotulava texto do modelo como dito pelo utilizador (closeout f-mem-cross)."""
    project_id = getattr(task, "project", "") or ""
    t = _POR_FAVOR.sub("", task.request or "").strip()
    inicio = _DIRECTIVA_EXPLICITA.match(t)
    meio = _DIRECTIVA_EXPLICITA.search(t)
    if not inicio and meio and re.search(r"(?:que|:)\s*$", meio.group(0), re.I):
        # «Commita e lembra-te que o prazo é 45 dias»: a declaração é o que
        # vem depois; guardava-se «Commita e o prazo é 45 dias» como dito pelo
        # utilizador. «X e guarda isto.» continua a guardar X
        inicio = meio
    if inicio:
        # «guarda isto[ também em notas.txt]: X. Commita.»: o «isto» é X, até à
        # primeira outra frase ou acção; o resto é trabalho para o agente e não
        # entra na memória como facto dito pelo utilizador (verifier 2026-10-06)
        # «Guarda isto: A. Guarda isto: B.»: a frase que abre com outra directiva
        # também é declaração
        partes, resto = [], t[inicio.end():]
        while True:
            if _DESTINO.match(resto) and ":" in resto:
                resto = resto.split(":", 1)[1]
            cortes = [m.start() for m in (_OUTRA_FRASE.search(resto), _OUTRA_ACCAO.search(resto)) if m]
            fim = min(cortes, default=len(resto))
            partes.append(resto[:fim].strip(" \t\n:;,.-"))
            seguinte = _DIRECTIVA_EXPLICITA.search(resto, fim)
            if not seguinte or resto[fim:seguinte.start()].strip(" \t\n.;!?,:"):
                break
            resto = resto[seguinte.end():]
        declaracao = ". ".join(p for p in partes if p)
    else:
        declaracao = _DIRECTIVA_EXPLICITA.sub("", t).strip(" \t\n:;,.-")
    # «cria fuso.txt … e guarda isto» deixava «… e» pendurado na memória
    declaracao = re.sub(r"[\s,;]+(?:e|and)$", "", declaracao, flags=re.I)
    if not project_id or not declaracao:
        return None
    return MemoryCandidate(
        content=declaracao, project_id=project_id, subject=task.request,
        type="FACT", source="system", confidence="USER_STATED",
        rationale="utilizador pediu explicitamente para guardar (Fase 23)")


def store_explicit(task, store: MemoryStore) -> tuple[dict, Optional[MemoryItem]]:
    """Fase 23 com desfecho: grava a declaração de um pedido EXPLICIT_STORE pelo
    pipeline governado e RELÊ o item. O registo vai para
    task.context["memory_directive"] e é o que impede o runtime de concluir
    «guardado» sem prova: um REJECT por segredo devolvia [] como o caso normal
    e a task saía COMPLETED (opevo 2026-10-06). Erros da store sobem."""
    candidate = _explicit_store_candidate(task)
    if candidate is None:
        return {"ok": False, "action": "NONE", "id": "", "content": "",
                "reason": "o pedido não diz o que guardar"}, None
    decision = evaluate_candidate(candidate, store, directive="EXPLICIT_STORE")
    registo = {"ok": False, "action": decision.action, "id": decision.existing_id,
               "content": candidate.content, "reason": decision.reason}
    if decision.action == "SKIP":
        # com EXPLICIT_STORE só o dedup dá SKIP: a cópia activa acabou de ser lida
        registo["ok"] = bool(decision.existing_id)
        return registo, None
    if decision.action == "REJECT":
        # o registo é persistido no task.context: uma declaração recusada
        # (segredo) não vai para lá (sec-review 2026-10-06, caminho composto)
        registo["content"] = ""
        return registo, None
    item = promote(decision, store)
    if item is None:
        registo["reason"] = "a store recusou a escrita"
        return registo, None
    registo["id"] = item.id
    registo["ok"] = store.inspect(item.id, project_id=candidate.project_id) is not None
    if not registo["ok"]:
        registo["reason"] = "escrita sem confirmação na releitura"
    return registo, item


def _promotable_candidates_on_success(task, *, directive: Optional[str] = None) -> list[MemoryCandidate]:
    from .epistemic import find_claim, state as epi_state
    out = []
    answer = find_claim(task, subject=task.request)
    if answer is not None:
        c = candidate_from_claim(task, answer["id"])
        if c is not None:
            out.append(c)
    for claim in epi_state(task)["claims"].values():
        if claim["subject"].startswith("conflito: ") and claim["status"] in _PROMOTABLE_EPISTEMIC_STATUS:
            c = candidate_from_team_decision(task, claim["id"])
            if c is not None:
                out.append(c)
    return out


def _lesson_candidate_if_repaired(task) -> Optional[MemoryCandidate]:
    """Fase 17: só existe lição quando self_review() (agent/runtime.py) de
    facto reparou algo — sinal real: um check 'self-review' com ok=True nos
    checks de validação (nunca inventado a partir de sucesso comum)."""
    checks = (task.validation or {}).get("checks", [])
    repair = next((c for c in checks if c.get("check") == "self-review" and c.get("ok")), None)
    if repair is None:
        return None
    failing = [c for c in checks if c.get("check") != "self-review" and not c.get("ok")]
    failure_desc = "; ".join(c.get("check", "") for c in failing) or "validação inicial falhou"
    return candidate_from_lesson(task, failure=failure_desc, recovery=repair.get("detail", ""))


def _failure_worth_remembering(task) -> bool:
    """Fase 16: 'important failure', não qualquer falha (evita ruído de
    infra/cancelamento). Só quando há erro real registado ou veredicto FAIL
    de validação de conteúdo."""
    if task.errors:
        return True
    checks = (task.validation or {}).get("checks", [])
    return any(not c.get("ok", True) and c.get("level") == "content" for c in checks)


# ---------------------------------------------------------------------------
# Consolidação determinística (Fase 14) — invocação EXPLÍCITA (CLI `ai memory
# consolidate`), nunca agendada automaticamente em background nesta
# milestone: correr uma limpeza de memória sem o utilizador saber vai contra
# o mesmo espírito de "DO NOT STORE BY DEFAULT" aplicado a escrita.
# ---------------------------------------------------------------------------

def consolidate(store: MemoryStore, project_id: str, *, dry_run: bool = False) -> dict:
    """Fase 14: dedup determinístico + resolução de conflito por confiança +
    expiração — SEM LLM (Fase 15: só quando o determinístico não resolve, o
    que esta milestone não implementa ainda — ver Limitações). `dry_run`
    calcula tudo sem tocar no store."""
    summary = {"expired": 0, "duplicates_invalidated": 0, "conflicts_resolved": 0,
              "conflicts_unresolved": 0, "details": []}
    if not dry_run:
        summary["expired"] = store.sweep_expired(project_id)
    else:
        summary["expired"] = store.count_expired(project_id)

    items = store.list(project_id, type=None, status=ACTIVE, limit=1000)
    groups: dict[tuple, list[dict]] = {}
    for it in items:
        # scope entra na chave de agrupamento pela MESMA razão do fix em
        # evaluate_candidate(): scope é fronteira de isolamento, nunca
        # colapsada por reconciliação de duplicados/conflitos.
        key = (it.get("type", ""), it.get("scope", Scope.PROJECT),
              it.get("subject") or _normalize(it.get("content", ""))[:80])
        groups.setdefault(key, []).append(it)

    for key, group in groups.items():
        if len(group) < 2:
            continue
        # vencedor: melhor confiança primeiro (nunca a recência a decidir
        # contra a confiança — achado do `verifier`: a versão anterior só
        # resolvia quando o item MAIS RECENTE também era o mais forte;
        # confiança mais forte MAS mais antiga ficava presa em
        # conflicts_unresolved para sempre). Empate de confiança desempata
        # por mais recente.
        group.sort(key=lambda pl: (_CONFIDENCE_RANK.get(pl.get("confidence", ""), 3), -(pl.get("created_at", 0) or 0)))
        winner, rest = group[0], group[1:]
        for other in rest:
            if _texts_equivalent(other.get("content", ""), winner.get("content", "")):
                summary["duplicates_invalidated"] += 1
                summary["details"].append({"action": "duplicate", "kept": winner.get("mem_id", ""),
                                          "dropped": other.get("mem_id", "")})
                if not dry_run:
                    store.invalidate(other.get("mem_id", ""), project_id=project_id)
                continue
            r_winner = _CONFIDENCE_RANK.get(winner.get("confidence", ""), 3)
            r_other = _CONFIDENCE_RANK.get(other.get("confidence", ""), 3)
            if r_winner < r_other:
                summary["conflicts_resolved"] += 1
                summary["details"].append({"action": "superseded_by_confidence",
                                          "kept": winner.get("mem_id", ""), "dropped": other.get("mem_id", "")})
                if not dry_run:
                    store.invalidate(other.get("mem_id", ""), project_id=project_id)
                    if hasattr(store, "record_conflict"):
                        store.record_conflict(
                            project_id=project_id, a_id=winner.get("mem_id", ""),
                            b_id=other.get("mem_id", ""), reason="confidence_gap",
                            resolved=True, winner=winner.get("mem_id", ""))
            else:
                summary["conflicts_unresolved"] += 1
                summary["details"].append({"action": "conflicting_unresolved",
                                          "a": winner.get("mem_id", ""), "b": other.get("mem_id", "")})
                if not dry_run and hasattr(store, "record_conflict"):
                    store.record_conflict(
                        project_id=project_id, a_id=winner.get("mem_id", ""),
                        b_id=other.get("mem_id", ""), reason="tied_confidence",
                        resolved=False)
    if not dry_run:
        _observe_store(store, "knowledge.memory.consolidate", project_id=project_id,
                       outcome="OK", expired=summary["expired"],
                       conflicts_detected=(summary["conflicts_resolved"]
                                           + summary["conflicts_unresolved"]),
                       conflicts_resolved=summary["conflicts_resolved"],
                       conflicts_pending=summary["conflicts_unresolved"])
    return summary

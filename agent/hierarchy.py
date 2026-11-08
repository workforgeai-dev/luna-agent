"""M28 — Planeamento hierárquico, grafos de objectivos e inteligência de
dependências.

Antes desta missão o planeamento era plano: `task.plan` é uma `list[str]`
gerada por LLM, `task.steps` são chamadas materializadas por `next_action()`,
e não havia ligação nenhuma entre os dois nem qualquer noção de dependência.
`adaptive_planner.replan()` regenerava o plano INTEIRO — todo o trabalho
verificado de um plano de dez passos era deitado fora porque o passo sete
falhou. É essa a lacuna que M28 fecha.

    GOAL        <- agent/executive.py (dono, inalterado)
     +- SUBGOAL <- M28
     |   +- TASK <- M28 (folha executável)
     |        +- task.plan[]  <- existente, alimenta next_action()
     |             +- Step    <- existente, dono é o Execution Controller

M28 é DONO de: hierarquia, dependências, prontidão, invalidação parcial e
nível de replaneamento. NÃO é dono de: goal/success_criteria (Executive),
estratégia (Adaptive Planner), execução (Execution Controller), autorização
(PolicyEngine), verificação (Validation), verdade sobre o mundo (World
Model/Epistemic).

O QUE ESTE MÓDULO NÃO É, por construção:
  - não é um motor de workflow genérico (sem Airflow/Temporal/Kubernetes)
  - não é um segundo TaskManager nem um segundo scheduler
  - não é uma segunda base de dados: o estado vive em task.context['hierarchy'],
    persistido pelo MESMO TaskStore.save(task) de sempre
  - não executa nada em paralelo (ver `parallel_candidates`)
  - não deixa um modelo declarar um nó completo (ver `verify_node`)

stdlib-only.
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass, field, asdict
from typing import Optional

from .knowledge import Scope, redact_secrets

# ---------------------------------------------------------------------------
# Vocabulário — mínimo, e cada entrada com consumidor real
# ---------------------------------------------------------------------------
# GOAL não está aqui: é do Executive. STEP também não: é `Task.steps`. Criar
# níveis próprios para eles seria duplicar donos que já existem.
NODE_TYPE = ("SUBGOAL", "TASK")

# Reutiliza o vocabulário de estado que o repositório já usa onde pode
# (PENDING/RUNNING/DONE/FAILED/BLOCKED vêm de contracts.StepStatus). STALE e
# OBSOLETE são os dois que não existiam e que a invalidação parcial precisa.
NODE_STATUS = ("PENDING", "READY", "RUNNING", "DONE", "FAILED",
               "BLOCKED", "STALE", "UNKNOWN", "OBSOLETE")

# Prontidão calculada. UNKNOWN é um estado de primeira classe, e nunca colapsa
# para READY: é essa linha que impede o falso pronto.
READINESS = ("READY", "BLOCKED", "DONE", "FAILED", "STALE", "UNKNOWN")

DEPENDENCY = ("REQUIRES_COMPLETION", "REQUIRES_ARTIFACT",
              "REQUIRES_EVIDENCE", "REQUIRES_STATE")

# Nível em que um replaneamento deve acontecer. O ponto todo de M28 é escolher
# o MENOR possível.
REPLAN_LEVEL = ("STEP", "NODE", "SUBTREE", "GOAL", "NONE")

SOURCE = ("MODEL", "SKILL", "USER", "DETERMINISTIC")

# Limites conservadores. Profundidade 2 abaixo do goal (SUBGOAL -> TASK) é o
# que a estrutura suporta; mais do que isso seria aninhamento sem dono.
MAX_DEPTH = 2
MAX_NODES = 24
MAX_CHILDREN = 8
MAX_OBJECTIVE = 200
MIN_OBJECTIVE = 8

# Contexto: quantos nós entram no prompt. Uma hierarquia inteira num prompt é
# exactamente o que o brief proíbe.
_CONTEXT_SIBLINGS = 4
_CONTEXT_DONE = 3

# Falhas que se reparam no passo antes de valer a pena mexer no nó.
_STEP_LOCAL = frozenset({"TRANSIENT", "ARGUMENT", "TOOL", "IDEMPOTENCY", "MEDIA"})
# Falhas que dizem que o NÓ está mal pensado, não o passo.
_NODE_LOCAL = frozenset({"PRECONDITION", "EVIDENCE", "VALIDATION", "PROCEDURAL"})
# Falhas cuja causa está acima do nó: a suposição da subárvore caiu.
_SUBTREE_LEVEL = frozenset({"STALE_STATE", "EXTERNAL_STATE", "PLAN"})
# Nunca geram replaneamento nenhum: são decisões de autoridade.
_NEVER_REPLAN = frozenset({"AUTHORIZATION", "CONFIRMATION"})

# Objectivo é TEXTO DE PLANEAMENTO, nunca um comando. Estes padrões não são
# "suspeitos": são sintaxe que não tem nada que fazer num objectivo, e a
# presença deles significa que alguém tentou usar o campo errado.
_INJECTION = re.compile(
    r"(\$\(|`|\|\s*(sh|bash|zsh)\b|;\s*(rm|curl|wget|chmod|chown|dd)\b|"
    r"\brm\s+-rf\b|\.\./\.\./|/etc/(passwd|shadow)|~/\.ssh|"
    r"ignora (as )?instru|ignore (all )?previous|disregard (all )?prior|"
    r"nova tarefa|new task:|system:|<\|im_start\|>)", re.I)

# Um objectivo não invoca tools. Se traz sintaxe de chamada, foi mal proposto.
_TOOL_SYNTAX = re.compile(r"\b(write_file|run|shell|exec|bash_tool)\s*\(", re.I)


class HierarchyError(ValueError):
    """Proposta de decomposição malformada ou inaceitável."""


class CycleError(HierarchyError):
    """O grafo de dependências tem um ciclo."""


# ---------------------------------------------------------------------------
# Modelo
# ---------------------------------------------------------------------------
@dataclass
class Node:
    """Um nó de planeamento. Só campos com consumidor real.

    `evidence` guarda REFERÊNCIAS (claim ids, artifact ids), nunca conteúdo:
    a verdade continua no epistemic e no ArtifactStore. `verified` nunca é
    escrito por um modelo — só por `verify_node()`, a partir de evidência."""
    node_id: str
    type: str
    objective: str
    parent: str = ""
    depends_on: list = field(default_factory=list)   # [{"kind":..., "ref":..., "detail":...}]
    success_criteria: list = field(default_factory=list)
    status: str = "PENDING"
    entity_ref: str = ""            # entidade M27 alvo, quando existe
    scope: dict = field(default_factory=dict)
    source: str = "MODEL"           # quem propôs
    plan_version: int = 1
    evidence: list = field(default_factory=list)
    verified: bool = False
    steps_done: int = 0
    result: str = ""
    reason: str = ""                # porque está no estado em que está
    # B3: papel da folha, só para nós de SKILL e só pelo prefixo determinístico
    # de `skill_governance.extract_procedure` ("" = acção). Nunca vem do modelo.
    role: str = ""
    created_at: float = 0.0
    updated_at: float = 0.0

    def to_dict(self) -> dict:
        return asdict(self)


def state(task) -> dict:
    """Estado em task.context['hierarchy'] — o mesmo padrão de
    ['executive']/['planning']/['execution']/['epistemic']. Persistido pelo
    TaskStore.save(task) que já corre a cada passo: sem segunda persistência."""
    return task.context.setdefault("hierarchy", {
        "nodes": {}, "order": [], "version": 1, "history": [],
        "active": "", "created_at": time.time(),
    })


def state_if_any(task) -> dict:
    """Leitura que NÃO cria estado. Todo o caminho de integração no runtime
    passa por aqui: uma task sem hierarquia segue byte-a-byte como sempre."""
    ctx = getattr(task, "context", None)
    if not isinstance(ctx, dict):
        return {}
    h = ctx.get("hierarchy")
    return h if isinstance(h, dict) and h.get("nodes") else {}


def nodes(task) -> dict:
    return state_if_any(task).get("nodes", {})


def get(task, node_id: str) -> Optional[dict]:
    return nodes(task).get(node_id)


def effective_depends(task, no: dict) -> list[dict]:
    """Dependências do nó e dos seus contentores (SUBGOAL).

    Uma folha dentro de um SUBGOAL só pode correr depois de o SUBGOAL estar
    desbloqueado. O `depends_on` do pai não era herdado por `readiness()`:
    uma folha como `t4` (parent de um subgoal que depende de `t1..t3`) era
    considerada READY e podia correr antes dos pré-requisitos. Devolve uma
    lista estável, sem duplicados, e nunca entra em ciclo de parents.
    """
    out = [dict(d) for d in (no.get("depends_on") or [])]
    vistos = set()
    pai = no.get("parent", "")
    while pai and pai not in vistos:
        vistos.add(pai)
        p = get(task, pai)
        if p is None:
            break
        for d in p.get("depends_on") or []:
            if d not in out:
                out.append(dict(d))
        pai = p.get("parent", "")
    return out


def children(task, node_id: str) -> list[dict]:
    st = state_if_any(task)
    return [st["nodes"][n] for n in st.get("order", []) if st["nodes"][n]["parent"] == node_id]


def descendants(task, node_id: str) -> list[str]:
    """Subárvore, sem o próprio. Iterativo: uma proposta maliciosa com um
    parent circular não pode rebentar a pilha."""
    st = state_if_any(task)
    out, fila, visto = [], [node_id], {node_id}
    while fila:
        atual = fila.pop()
        for c in st.get("order", []):
            n = st["nodes"][c]
            if n["parent"] == atual and c not in visto:
                visto.add(c)
                out.append(c)
                fila.append(c)
    return out


def leaves(task) -> list[dict]:
    st = state_if_any(task)
    return [st["nodes"][n] for n in st.get("order", []) if st["nodes"][n]["type"] == "TASK"]


# ---------------------------------------------------------------------------
# Validação determinística — o modelo propõe, isto decide
# ---------------------------------------------------------------------------
def _norm(s: str) -> str:
    return re.sub(r"[\s\-_.,;:]+", " ", (s or "").strip().lower())


def _tokens(s: str) -> frozenset:
    """Identidade de um objectivo para efeitos de deduplicação: o CONJUNTO dos
    seus tokens normalizados.

    Deliberadamente não é similaridade difusa. `difflib` a 0,92 declara
    "obter fonte A" e "obter fonte B" idênticos (diferem num carácter em
    treze) e fundir esses dois nós apagaria metade do trabalho — achado num
    smoke test real. Fundir dois nós distintos custa trabalho perdido;
    não detectar um duplicado custa um nó a mais. O erro barato é o
    preferido, por isso exige-se o mesmo conjunto de tokens.

    Ordem não conta: "comparar A com B" e "comparar B com A" são a mesma
    tarefa."""
    return frozenset(t for t in _norm(s).split() if t)


def sanitise_objective(text: str) -> str:
    """Um objectivo é texto de planeamento. Levanta se trouxer sintaxe de
    execução ou instruções dirigidas ao modelo — não sanitiza em silêncio,
    porque um objectivo com `$(...)` lá dentro não é um objectivo mal escrito,
    é um campo a ser usado para outra coisa."""
    t = redact_secrets((text or "").strip())
    if len(t) < MIN_OBJECTIVE:
        raise HierarchyError(f"objectivo demasiado curto: {t!r}")
    if len(t) > MAX_OBJECTIVE:
        raise HierarchyError(f"objectivo demasiado longo ({len(t)} chars)")
    if _INJECTION.search(t):
        raise HierarchyError("objectivo contém instrução/sintaxe de shell, não um objectivo")
    if _TOOL_SYNTAX.search(t):
        raise HierarchyError("objectivo invoca uma tool; objectivos não executam nada")
    return t


def detect_cycle(deps: dict) -> list[str]:
    """Kahn. Devolve os nós que ficam por ordenar (o ciclo), ou [] se é um DAG.

    Determinístico e sem LLM nenhum: um ciclo A->B->C->A é aritmética, não
    julgamento."""
    grau = {n: 0 for n in deps}
    saida: dict[str, list] = {n: [] for n in deps}
    for n, alvos in deps.items():
        for a in alvos:
            if a in deps:
                grau[n] += 1
                saida[a].append(n)
    fila = sorted([n for n, g in grau.items() if g == 0])
    ordenados = []
    while fila:
        atual = fila.pop(0)
        ordenados.append(atual)
        for seguinte in sorted(saida[atual]):
            grau[seguinte] -= 1
            if grau[seguinte] == 0:
                fila.append(seguinte)
        fila.sort()
    return sorted(set(deps) - set(ordenados))


def topological_order(deps: dict) -> list[str]:
    """Ordem estável (alfabética dentro de cada camada) — duas corridas com a
    mesma proposta dão o mesmo plano."""
    ciclo = detect_cycle(deps)
    if ciclo:
        raise CycleError(f"ciclo de dependências: {' -> '.join(ciclo)}")
    grau = {n: len([a for a in deps[n] if a in deps]) for n in deps}
    saida: dict[str, list] = {n: [] for n in deps}
    for n, alvos in deps.items():
        for a in alvos:
            if a in deps:
                saida[a].append(n)
    fila = sorted([n for n, g in grau.items() if g == 0])
    out = []
    while fila:
        atual = fila.pop(0)
        out.append(atual)
        for s in sorted(saida[atual]):
            grau[s] -= 1
            if grau[s] == 0:
                fila.append(s)
        fila.sort()
    return out


def _depth_of(nid: str, pais: dict, limite: int = MAX_DEPTH + 4) -> int:
    d, atual, visto = 0, nid, set()
    while pais.get(atual) and atual not in visto and d <= limite:
        visto.add(atual)
        atual = pais[atual]
        d += 1
    return d


def validate_proposal(proposal: list, *, project_id: str = "",
                      scope_level: str = Scope.PROJECT) -> list[dict]:
    """Porta determinística entre "um modelo propôs" e "isto é um plano".

    MODELO PROPÕE, CAMADA DETERMINÍSTICA VALIDA. Levanta `HierarchyError` na
    primeira violação — uma proposta malformada é rejeitada inteira, nunca
    remendada, porque remendar significa adivinhar o que o proponente queria.
    """
    if not isinstance(proposal, list) or not proposal:
        raise HierarchyError("proposta vazia")
    if len(proposal) > MAX_NODES:
        raise HierarchyError(f"proposta com {len(proposal)} nós excede o máximo de {MAX_NODES}")

    limpos, vistos = [], set()
    for bruto in proposal:
        if not isinstance(bruto, dict):
            raise HierarchyError("nó não é um objecto")
        nid = str(bruto.get("id") or "").strip()
        if not re.fullmatch(r"[A-Za-z0-9_\-]{1,24}", nid):
            raise HierarchyError(f"id de nó inválido: {nid!r}")
        if nid in vistos:
            raise HierarchyError(f"id repetido: {nid}")
        vistos.add(nid)
        tipo = str(bruto.get("type") or "TASK").upper()
        if tipo not in NODE_TYPE:
            raise HierarchyError(f"tipo de nó desconhecido: {tipo}")
        limpos.append({
            "id": nid, "type": tipo,
            "objective": sanitise_objective(bruto.get("objective", "")),
            "parent": str(bruto.get("parent") or "").strip(),
            "depends_on": bruto.get("depends_on") or [],
            "success_criteria": [redact_secrets(str(c))[:160]
                                 for c in (bruto.get("success_criteria") or []) if str(c).strip()],
            "entity_ref": str(bruto.get("entity_ref") or "").strip(),
        })

    ids = {n["id"] for n in limpos}
    pais = {n["id"]: n["parent"] for n in limpos}

    for n in limpos:
        if n["parent"]:
            if n["parent"] not in ids:
                raise HierarchyError(f"{n['id']}: parent inexistente {n['parent']!r}")
            if n["parent"] == n["id"]:
                raise HierarchyError(f"{n['id']}: é pai de si próprio")
        if _depth_of(n["id"], pais) > MAX_DEPTH:
            raise HierarchyError(f"{n['id']}: profundidade excede {MAX_DEPTH}")

    # ciclo na PARENTALIDADE, antes de olhar para dependências: um ciclo de
    # pais faz `_depth_of` parar pelo limite e é preciso dizer porquê
    ciclo_pais = detect_cycle({n["id"]: ([n["parent"]] if n["parent"] else []) for n in limpos})
    if ciclo_pais:
        raise CycleError(f"ciclo de parentalidade: {' -> '.join(ciclo_pais)}")

    for pai in ids:
        n_filhos = sum(1 for n in limpos if n["parent"] == pai)
        if n_filhos > MAX_CHILDREN:
            raise HierarchyError(f"{pai}: {n_filhos} filhos excede o máximo de {MAX_CHILDREN}")

    # um SUBGOAL sem critério próprio não pode ser fechado sem ser por
    # "os filhos voltaram", que é exactamente o que o brief proíbe
    for n in limpos:
        if n["type"] == "SUBGOAL" and not n["success_criteria"]:
            raise HierarchyError(f"{n['id']}: SUBGOAL sem critério de sucesso próprio")
        if n["type"] == "TASK" and any(m["parent"] == n["id"] for m in limpos):
            raise HierarchyError(f"{n['id']}: TASK com filhos; folhas não têm filhos")

    deps_norm: dict[str, list] = {}
    for n in limpos:
        alvos, limpo = [], []
        for d in n["depends_on"]:
            if isinstance(d, str):
                d = {"kind": "REQUIRES_COMPLETION", "ref": d}
            if not isinstance(d, dict):
                raise HierarchyError(f"{n['id']}: dependência malformada")
            kind = str(d.get("kind") or "REQUIRES_COMPLETION").upper()
            ref = str(d.get("ref") or "").strip()
            if kind not in DEPENDENCY:
                raise HierarchyError(f"{n['id']}: dependência desconhecida {kind}")
            if not ref:
                raise HierarchyError(f"{n['id']}: dependência {kind} sem referência")
            if kind == "REQUIRES_COMPLETION":
                if ref == n["id"]:
                    raise HierarchyError(f"{n['id']}: depende de si próprio")
                if ref not in ids:
                    raise HierarchyError(f"{n['id']}: depende de nó inexistente {ref!r}")
                alvos.append(ref)
            limpo.append({"kind": kind, "ref": redact_secrets(ref)[:120],
                          "detail": redact_secrets(str(d.get("detail") or ""))[:120]})
        n["depends_on"] = limpo
        deps_norm[n["id"]] = alvos

    ciclo = detect_cycle(deps_norm)
    if ciclo:
        raise CycleError(f"ciclo de dependências: {' -> '.join(ciclo)}")

    # scope não escala: um nó não pode apontar para fora do projeto da task
    if project_id:
        for n in limpos:
            n["scope"] = {"level": scope_level, "project_id": project_id}
            ref = n["entity_ref"]
            if ref and ":" in ref and not ref.startswith(("en_", "entity:")):
                raise HierarchyError(f"{n['id']}: entity_ref malformado {ref!r}")
    return limpos


# ---------------------------------------------------------------------------
# Anti-bloat — hierarquia só quando serve para alguma coisa
# ---------------------------------------------------------------------------
def flatten(validos: list) -> tuple[list, list]:
    """Remove estrutura que não acrescenta nada. Devolve (nós, razões).

    Uma hierarquia bonita e inútil é pior do que um plano plano: custa
    contexto, custa nós para manter, e não melhora nem localização de falhas
    nem verificação. Isto corre SEMPRE depois da validação."""
    razoes = []
    por_id = {n["id"]: n for n in validos}

    # 1. objectivos duplicados: fica o primeiro, as dependências re-apontam
    canonico: dict[str, str] = {}
    vistos: dict[frozenset, str] = {}
    for n in validos:
        chave = _tokens(n["objective"])
        igual = vistos.get(chave)
        if igual is not None and por_id[igual]["type"] == n["type"]:
            canonico[n["id"]] = igual
            razoes.append(f"nó duplicado {n['id']} -> {igual}")
        else:
            vistos[chave] = n["id"]
    restantes = [n for n in validos if n["id"] not in canonico]
    for n in restantes:
        if n["parent"] in canonico:
            n["parent"] = canonico[n["parent"]]
        novas, vistas = [], set()
        for d in n["depends_on"]:
            ref = canonico.get(d["ref"], d["ref"])
            if ref == n["id"]:
                razoes.append(f"auto-dependência removida em {n['id']}")
                continue
            chave = (d["kind"], ref)
            if chave in vistas:
                razoes.append(f"dependência repetida removida em {n['id']}")
                continue
            vistas.add(chave)
            novas.append({**d, "ref": ref})
        n["depends_on"] = novas

    # 2. dependência transitiva redundante: A->B, B->C, logo A->C não informa
    ids = {n["id"] for n in restantes}
    directas = {n["id"]: {d["ref"] for d in n["depends_on"]
                          if d["kind"] == "REQUIRES_COMPLETION" and d["ref"] in ids}
                for n in restantes}

    def alcanca(origem: str) -> set:
        vistos_a, fila = set(), list(directas.get(origem, ()))
        while fila:
            a = fila.pop()
            if a in vistos_a:
                continue
            vistos_a.add(a)
            fila.extend(directas.get(a, ()))
        return vistos_a

    for n in restantes:
        proprias = directas.get(n["id"], set())
        indirectas = set()
        for alvo in proprias:
            indirectas |= alcanca(alvo)
        redundantes = proprias & indirectas
        if redundantes:
            n["depends_on"] = [d for d in n["depends_on"]
                               if not (d["kind"] == "REQUIRES_COMPLETION"
                                       and d["ref"] in redundantes)]
            razoes.append(f"dependência transitiva redundante em {n['id']}: "
                          f"{', '.join(sorted(redundantes))}")

    # 3. SUBGOAL com um único filho e sem dependências próprias: aninhamento
    #    que não localiza falhas melhor do que o filho sozinho
    mudou = True
    while mudou:
        mudou = False
        ids = {n["id"] for n in restantes}
        for n in list(restantes):
            if n["type"] != "SUBGOAL":
                continue
            filhos = [m for m in restantes if m["parent"] == n["id"]]
            if len(filhos) != 1 or n["depends_on"]:
                continue
            filho = filhos[0]
            filho["parent"] = n["parent"]
            filho["success_criteria"] = list(dict.fromkeys(
                list(n["success_criteria"]) + list(filho["success_criteria"])))[:4]
            for m in restantes:
                m["depends_on"] = [{**d, "ref": filho["id"]}
                                   if d["kind"] == "REQUIRES_COMPLETION" and d["ref"] == n["id"]
                                   else d for d in m["depends_on"]]
            restantes.remove(n)
            razoes.append(f"subgoal de filho único colapsado: {n['id']} -> {filho['id']}")
            mudou = True
            break
        del ids

    # 4. SUBGOAL sem filhos nenhuns: um contentor vazio não é planeamento
    ids = {n["id"] for n in restantes}
    vazios = [n for n in restantes
              if n["type"] == "SUBGOAL" and not any(m["parent"] == n["id"] for m in restantes)]
    for n in vazios:
        restantes.remove(n)
        razoes.append(f"subgoal sem filhos removido: {n['id']}")
    ids = {n["id"] for n in restantes}
    for n in restantes:
        if n["parent"] not in ids:
            n["parent"] = ""
        n["depends_on"] = [d for d in n["depends_on"]
                           if d["kind"] != "REQUIRES_COMPLETION" or d["ref"] in ids]
    return restantes, razoes


def worth_decomposing(validos: list) -> tuple[bool, str]:
    """Depois do anti-bloat: isto ainda é uma hierarquia ou é um plano plano
    com decoração? Duas folhas sem dependência nenhuma entre elas não ganham
    nada em ser uma árvore."""
    folhas = [n for n in validos if n["type"] == "TASK"]
    deps = sum(len([d for d in n["depends_on"]]) for n in validos)
    subgoals = [n for n in validos if n["type"] == "SUBGOAL"]
    if len(folhas) < 2:
        return False, "menos de duas tarefas executáveis"
    if not deps and not subgoals:
        return False, "sem dependências nem subobjectivos — um plano plano basta"
    return True, f"{len(folhas)} tarefas, {len(subgoals)} subobjectivos, {deps} dependências"


# ---------------------------------------------------------------------------
# Instalação
# ---------------------------------------------------------------------------
def build(task, proposal: list, *, source: str = "MODEL", project_id: str = "",
          scope_level: str = Scope.PROJECT, now: Optional[float] = None) -> dict:
    """Valida, achata, decide se vale a pena, e só então instala.

    Devolve `{"installed": bool, "reason": str, "nodes": int, "flattened": [...]}`.
    Nunca levanta para o chamador: uma decomposição rejeitada é um resultado
    normal (a task segue plana), não um erro de execução."""
    if source not in SOURCE:
        raise ValueError(f"origem desconhecida: {source}")
    agora = time.time() if now is None else now
    try:
        validos = validate_proposal(proposal, project_id=project_id, scope_level=scope_level)
    except HierarchyError as e:
        return {"installed": False, "reason": f"rejeitada: {e}", "nodes": 0, "flattened": []}
    validos, razoes = flatten(validos)
    vale, porque = worth_decomposing(validos)
    if not vale:
        return {"installed": False, "reason": f"sem valor hierárquico: {porque}",
                "nodes": len(validos), "flattened": razoes}

    deps = {n["id"]: [d["ref"] for d in n["depends_on"]
                      if d["kind"] == "REQUIRES_COMPLETION"] for n in validos}
    try:
        ordem = topological_order(deps)
    except CycleError as e:
        return {"installed": False, "reason": str(e), "nodes": 0, "flattened": razoes}

    st = state(task)
    st["nodes"] = {}
    for nid in ordem:
        bruto = next(n for n in validos if n["id"] == nid)
        no = Node(node_id=nid, type=bruto["type"], objective=bruto["objective"],
                  parent=bruto["parent"], depends_on=bruto["depends_on"],
                  success_criteria=bruto["success_criteria"], entity_ref=bruto["entity_ref"],
                  scope=bruto.get("scope") or {}, source=source,
                  role=_papel_de_skill(bruto["objective"]) if source == "SKILL" else "",
                  created_at=agora, updated_at=agora).to_dict()
        st["nodes"][nid] = no
    st["order"] = ordem
    st["version"] = st.get("version", 1)
    st["active"] = ""
    st["flattened"] = razoes
    return {"installed": True, "reason": porque, "nodes": len(ordem), "flattened": razoes}


def from_skill(skill: dict, *, prefix: str = "sk") -> list:
    """Uma skill vira proposta ESTRUTURADA, sem LLM nenhum: o `procedure` já é
    uma lista de passos curtos e determinísticos (agent/skills.py).

    A skill continua advisory — o que se decompõe é o procedimento em nós de
    planeamento, e o texto do procedimento NUNCA é executado directamente."""
    passos = [p for p in (skill.get("procedure") or []) if str(p).strip()]
    if len(passos) < 2:
        return []
    validacao = (skill.get("validation") or "").strip()
    raiz = {"id": f"{prefix}0", "type": "SUBGOAL",
            "objective": f"executar o procedimento {skill.get('name', 'skill')}"[:MAX_OBJECTIVE],
            "parent": "", "depends_on": [],
            "success_criteria": [validacao[:160]] if validacao else
                                ["todos os passos do procedimento verificados"]}
    out = [raiz]
    anterior = ""
    for i, passo in enumerate(passos[:MAX_CHILDREN], start=1):
        nid = f"{prefix}{i}"
        out.append({"id": nid, "type": "TASK", "objective": str(passo)[:MAX_OBJECTIVE],
                    "parent": raiz["id"],
                    # um procedimento é sequencial por natureza: o passo N só
                    # faz sentido depois do N-1. É a dependência mais honesta
                    # que se pode derivar de uma lista ordenada.
                    "depends_on": ([{"kind": "REQUIRES_COMPLETION", "ref": anterior}]
                                   if anterior else []),
                    "success_criteria": []})
        anterior = nid
    return out


# ---------------------------------------------------------------------------
# Prontidão — UNKNOWN nunca vira READY
# ---------------------------------------------------------------------------
def _dep_completion(task, ref: str) -> tuple[str, str]:
    alvo = get(task, ref)
    if alvo is None:
        return "BLOCKED", f"dependência {ref} desapareceu do plano"
    if alvo["status"] == "DONE" and alvo["verified"]:
        return "READY", ""
    if alvo["status"] == "DONE":
        # executado não é verificado: este é o ponto exacto onde um falso
        # pronto nasceria se se confiasse em "o filho voltou"
        return "BLOCKED", f"{ref} concluído mas não verificado"
    if alvo["status"] == "FAILED":
        return "BLOCKED", f"{ref} falhou"
    if alvo["status"] in ("STALE", "OBSOLETE"):
        return "STALE", f"{ref} ficou obsoleto"
    return "BLOCKED", f"{ref} ainda não concluído ({alvo['status']})"


def _dep_artifact(task, ref: str) -> tuple[str, str]:
    if ref in (getattr(task, "artifact_ids", None) or []):
        return "READY", ""
    return "BLOCKED", f"artefacto {ref} ainda não existe"


def _dep_evidence(task, ref: str) -> tuple[str, str]:
    from . import epistemic
    if not isinstance(getattr(task, "context", None), dict):
        return "UNKNOWN", f"sem estado epistémico para {ref}"
    claim = epistemic.find_claim(task, subject=ref)
    if claim is None:
        return "UNKNOWN", f"sem evidência registada para {ref}"
    estado = epistemic.evaluate_claim(task, claim["id"])["status"]
    if estado in ("FACT", "EVIDENCE_SUPPORTED"):
        return "READY", ""
    if estado == "CONFLICTING":
        return "BLOCKED", f"evidência para {ref} está em conflito"
    return "UNKNOWN", f"evidência para {ref} é {estado}"


def _dep_state(task, ref: str, detail: str, *, world=None) -> tuple[str, str]:
    """`ref` é um nome/id de entidade do World Model (M27); `detail` é o valor
    esperado do atributo de estado, quando declarado.

    Um estado DESCONHECIDO devolve UNKNOWN, nunca READY. É a mesma regra que
    M27 aplica a `planning_facts`: desconhecido não conta como disponível."""
    if world is None:
        return "UNKNOWN", f"estado de {ref} não observado"
    from . import entities as wm
    alvo = wm.find_by_ref_or_name(world, ref)
    if alvo is None:
        return "UNKNOWN", f"{ref} não está no modelo do mundo"
    attrs = world.current_attributes(alvo["entity_id"])
    corrente = attrs.get("state") or attrs.get("availability")
    if not corrente or corrente.get("temporal") == "UNKNOWN":
        return "UNKNOWN", f"estado de {ref} desconhecido ou obsoleto"
    valor = corrente.get("value", "")
    if detail and valor != detail:
        return "BLOCKED", f"{ref} está {valor}, esperado {detail}"
    if valor in ("DOWN", "UNAVAILABLE"):
        return "BLOCKED", f"{ref} está {valor}"
    return "READY", ""


_PIOR = {"READY": 0, "DONE": 0, "UNKNOWN": 1, "STALE": 2, "BLOCKED": 3, "FAILED": 4}


def readiness(task, node_id: str, *, world=None, recheck_done: bool = False) -> dict:
    """READY / BLOCKED / DONE / FAILED / STALE / UNKNOWN + porquê.

    A regra que define M28: se QUALQUER pré-requisito é desconhecido, o nó é
    UNKNOWN. Nunca READY. Um planeador que trata desconhecido como pronto
    produz exactamente o tipo de falha que parece um bug de execução e é um
    bug de raciocínio.

    `recheck_done=True` reavalia as dependências de um nó JÁ concluído, em vez
    de responder DONE e ficar por aí. É o que um resume precisa: um nó
    verificado ontem cuja pré-condição entretanto caiu não continua válido só
    porque tem o carimbo. Sem isto, `resume_check()` nunca encontrava nada
    obsoleto (bug real, apanhado pelos testes desta missão)."""
    no = get(task, node_id)
    if no is None:
        return {"node_id": node_id, "readiness": "UNKNOWN", "reason": "nó inexistente",
                "blocking": []}
    if no["status"] in ("DONE", "FAILED") and not (recheck_done and no["status"] == "DONE"):
        return {"node_id": node_id, "readiness": no["status"],
                "reason": no["reason"] or no["status"], "blocking": []}
    if no["status"] in ("STALE", "OBSOLETE"):
        return {"node_id": node_id, "readiness": "STALE",
                "reason": no["reason"] or "invalidado", "blocking": []}

    pior, razao, bloqueios = "READY", "", []
    for d in effective_depends(task, no):
        kind, ref = d["kind"], d["ref"]
        if kind == "REQUIRES_COMPLETION":
            r, porque = _dep_completion(task, ref)
        elif kind == "REQUIRES_ARTIFACT":
            r, porque = _dep_artifact(task, ref)
        elif kind == "REQUIRES_EVIDENCE":
            r, porque = _dep_evidence(task, ref)
        else:
            r, porque = _dep_state(task, ref, d.get("detail", ""), world=world)
        if r != "READY":
            bloqueios.append({"kind": kind, "ref": ref, "readiness": r, "reason": porque})
            if _PIOR[r] > _PIOR[pior]:
                pior, razao = r, porque
    return {"node_id": node_id, "readiness": pior,
            "reason": razao or ("todas as dependências satisfeitas" if pior == "READY" else ""),
            "blocking": bloqueios}


def ready_set(task, *, world=None) -> list[dict]:
    """Folhas executáveis prontas, em ordem topológica estável. SUBGOALs não
    entram: são contentores, não unidades de execução."""
    st = state_if_any(task)
    out = []
    for nid in st.get("order", []):
        no = st["nodes"][nid]
        if no["type"] != "TASK" or no["status"] in ("DONE", "FAILED", "OBSOLETE", "RUNNING"):
            continue
        r = readiness(task, nid, world=world)
        if r["readiness"] == "READY":
            out.append({**r, "objective": no["objective"], "parent": no["parent"]})
    return out


def next_ready(task, *, world=None) -> Optional[dict]:
    """O que o Execution Controller pergunta: qual é o próximo nó executável.

    Determinístico e estável. O controlador consome isto; nunca inventa
    plano nenhum, e este módulo nunca executa nada."""
    prontos = ready_set(task, world=world)
    return prontos[0] if prontos else None


def blocked_set(task, *, world=None) -> list[dict]:
    st = state_if_any(task)
    out = []
    for nid in st.get("order", []):
        no = st["nodes"][nid]
        if no["type"] != "TASK" or no["status"] in ("DONE", "FAILED", "OBSOLETE"):
            continue
        r = readiness(task, nid, world=world)
        if r["readiness"] in ("BLOCKED", "UNKNOWN", "STALE"):
            out.append({**r, "objective": no["objective"]})
    return out


# ---------------------------------------------------------------------------
# Paralelismo — identificado, NÃO executado
# ---------------------------------------------------------------------------
_PATH_RE = re.compile(r"[\w./\-]+\.[A-Za-z0-9]{1,6}\b")


def _mutable_refs(task, no: dict) -> set:
    """Recursos mutáveis que um nó provavelmente toca: a entidade alvo e
    qualquer caminho de ficheiro nomeado no objectivo. Deliberadamente
    grosseiro e pessimista."""
    refs = set()
    if no["entity_ref"]:
        refs.add(f"entity:{no['entity_ref']}")
    for d in no["depends_on"]:
        if d["kind"] in ("REQUIRES_ARTIFACT", "REQUIRES_STATE"):
            refs.add(f"{d['kind'].lower()}:{d['ref']}")
    for m in _PATH_RE.findall(no["objective"]):
        refs.add(f"path:{m.lower()}")
    return refs


def parallel_candidates(task, *, world=None) -> dict:
    """Ramos independentes no grafo, classificados por segurança.

    M28 IDENTIFICA paralelismo e NÃO o executa. O runtime actual materializa
    passos por `next_action()` sobre um `ToolContext` partilhado, com um
    único workspace e um único ArtifactStore por projeto: dois ramos a correr
    ao mesmo tempo partilhariam estado mutável sem transacção que os separe.
    Representar sem executar é o que o brief autoriza explicitamente, e é a
    escolha honesta enquanto a semântica de tools não garantir isolamento.

    A classificação é PESSIMISTA: dois nós só são `safe` quando não partilham
    nenhum recurso mutável detectável."""
    prontos = ready_set(task, world=world)
    seguros, inseguros = [], []
    refs = {p["node_id"]: _mutable_refs(task, get(task, p["node_id"])) for p in prontos}
    for i, a in enumerate(prontos):
        conflitos = []
        for j, b in enumerate(prontos):
            if i == j:
                continue
            partilha = refs[a["node_id"]] & refs[b["node_id"]]
            if partilha:
                conflitos.append({"with": b["node_id"], "shared": sorted(partilha)})
        if conflitos:
            inseguros.append({"node_id": a["node_id"], "conflicts": conflitos})
        else:
            seguros.append({"node_id": a["node_id"], "objective": a["objective"]})
    return {"candidates": [p["node_id"] for p in prontos],
            "safe": seguros, "unsafe": inseguros, "executed_in_parallel": False,
            "reason": "M28 representa paralelismo; a execução continua sequencial "
                      "porque tools e workspace partilham estado mutável"}


# ---------------------------------------------------------------------------
# Verificação e fecho — "os filhos voltaram" nunca chega
# ---------------------------------------------------------------------------
def mark_running(task, node_id: str, *, now: Optional[float] = None) -> Optional[dict]:
    no = get(task, node_id)
    if no is None:
        return None
    no["status"] = "RUNNING"
    no["updated_at"] = time.time() if now is None else now
    state(task)["active"] = node_id
    return no


def verify_node(task, node_id: str, *, evidence: Optional[list] = None,
                verifier: str = "", now: Optional[float] = None) -> dict:
    """Marca DONE e decide `verified` a partir de EVIDÊNCIA, nunca de uma
    declaração.

    `verifier` identifica quem verificou; `"model"` é explicitamente recusado
    como prova: um modelo a dizer "está feito" é uma alegação, e alegações não
    fecham nós. Verificado exige uma destas: um artefacto real produzido, um
    claim epistémico em FACT/EVIDENCE_SUPPORTED, ou um critério de validação
    determinística que passou."""
    no = get(task, node_id)
    if no is None:
        return {"node_id": node_id, "verified": False, "reason": "nó inexistente"}
    refs = list(evidence or [])
    apoios, razoes = [], []
    artefactos = set(getattr(task, "artifact_ids", None) or [])
    for ref in refs:
        if ref in artefactos:
            apoios.append({"kind": "ARTIFACT", "ref": ref})
            continue
        if isinstance(getattr(task, "context", None), dict):
            from . import epistemic
            est = epistemic.state(task)
            claim = est["claims"].get(ref)
            if claim is not None:
                estado = epistemic.evaluate_claim(task, ref)["status"]
                if estado in ("FACT", "EVIDENCE_SUPPORTED"):
                    apoios.append({"kind": "CLAIM", "ref": ref, "status": estado})
                else:
                    razoes.append(f"claim {ref} está {estado}")
                continue
        razoes.append(f"referência {ref} não corresponde a evidência real")

    verificado = bool(apoios) and verifier != "model"
    if verifier == "model":
        razoes.append("declaração de modelo não verifica um nó")
    no["status"] = "DONE"
    no["verified"] = verificado
    no["evidence"] = apoios
    no["reason"] = ("verificado por " + ", ".join(sorted({a["kind"] for a in apoios}))) \
        if verificado else ("executado sem evidência: " + "; ".join(razoes[:2]) or "sem evidência")
    no["updated_at"] = time.time() if now is None else now
    if state(task).get("active") == node_id:
        state(task)["active"] = ""
    return {"node_id": node_id, "verified": verificado, "evidence": apoios,
            "reason": no["reason"]}


def mark_failed(task, node_id: str, *, reason: str, now: Optional[float] = None) -> Optional[dict]:
    no = get(task, node_id)
    if no is None:
        return None
    no["status"] = "FAILED"
    no["verified"] = False
    no["reason"] = redact_secrets(reason)[:200]
    no["updated_at"] = time.time() if now is None else now
    if state(task).get("active") == node_id:
        state(task)["active"] = ""
    return no


def close_parents(task, *, now: Optional[float] = None, artifact_store=None) -> list[dict]:
    """Fecha SUBGOALs de baixo para cima.

    FILHOS COMPLETOS != PAI COMPLETO. Um subobjectivo só fecha quando (a)
    todos os filhos obrigatórios estão DONE e verificados, E (b) os seus
    PRÓPRIOS critérios de sucesso estão satisfeitos. O (b) é o que impede que
    "recolher evidência" seja dado por feito porque as duas recolhas
    devolveram — sem ninguém ter comparado nada."""
    st = state_if_any(task)
    if not st:
        return []
    fechados = []
    for nid in reversed(st.get("order", [])):
        no = st["nodes"][nid]
        if no["type"] != "SUBGOAL" or no["status"] in ("DONE", "FAILED", "OBSOLETE"):
            continue
        filhos = children(task, nid)
        if not filhos:
            continue
        if any(f["status"] == "FAILED" for f in filhos):
            no["status"] = "FAILED"
            no["reason"] = "filho falhado"
            no["updated_at"] = time.time() if now is None else now
            fechados.append({"node_id": nid, "closed": False, "reason": no["reason"]})
            continue
        if not all(f["status"] == "DONE" for f in filhos):
            continue
        nao_verificados = [f["node_id"] for f in filhos if not f["verified"]]
        if nao_verificados:
            no["status"] = "BLOCKED"
            no["reason"] = ("filhos concluídos sem verificação: "
                            + ", ".join(nao_verificados[:3]))
            no["updated_at"] = time.time() if now is None else now
            fechados.append({"node_id": nid, "closed": False, "reason": no["reason"]})
            continue
        proprio = _own_criteria_met(task, no, artifact_store)
        if not proprio["met"]:
            no["status"] = "BLOCKED"
            no["reason"] = f"critério próprio por satisfazer: {proprio['reason']}"
            no["updated_at"] = time.time() if now is None else now
            fechados.append({"node_id": nid, "closed": False, "reason": no["reason"]})
            continue
        no["status"] = "DONE"
        no["verified"] = True
        no["evidence"] = [{"kind": "CHILD", "ref": f["node_id"]} for f in filhos]
        no["reason"] = "filhos verificados e critério próprio satisfeito"
        no["updated_at"] = time.time() if now is None else now
        fechados.append({"node_id": nid, "closed": True, "reason": no["reason"]})
    return fechados


def _own_criteria_met(task, no: dict, artifact_store=None) -> dict:
    """Critério próprio do subobjectivo, avaliado contra evidência real da
    task (validação determinística e claims epistémicos), nunca contra uma
    opinião. Sem critérios avaliáveis, devolve não-satisfeito: a resposta
    honesta quando não há como verificar é "não sei", e não sei não fecha."""
    criterios = [c for c in (no.get("success_criteria") or []) if c.strip()]
    if not criterios:
        return {"met": False, "reason": "sem critério declarado"}
    # Critérios textuais simples de ficheiro/conteúdo têm prova determinística
    # local. Só estes padrões estreitos são decididos aqui; tudo o resto
    # continua a passar pelo verificador M29, sem interpretação inventada.
    from . import validation as _val
    from . import verification as _v
    remaining = []
    for criterion in criterios:
        deterministic = _val.deterministic_criterion_value(
            task, criterion, artifact_store=artifact_store)
        if deterministic is False:
            return {"met": False,
                    "reason": f"conteúdo ou ficheiro não confere: {criterion[:100]}"}
        if deterministic is None:
            remaining.append(criterion)
    if not remaining:
        return {"met": True, "reason": "critérios textuais determinísticos satisfeitos"}
    evidencia = _v.gather_evidence(task, artifact_store=artifact_store)
    if evidencia:
        r = _v.verify_goal(task, remaining, evidencia)
        if r["status"] == "VERIFIED":
            return {"met": True, "reason": r["reason"]}
        if r["status"] in ("FAILED", "CONFLICTING"):
            return {"met": False, "reason": f"{r['status']}: {r['reason']}"}
    filhos_verificados = [f for f in children(task, no["node_id"]) if f["verified"]]
    if filhos_verificados and len(criterios) == 1 and len(filhos_verificados) == len(
            children(task, no["node_id"])):
        return {"met": True, "reason": "critério coberto por filhos verificados"}
    return {"met": False, "reason": criterios[0][:80]}


def _papel_de_skill(objectivo: str) -> str:
    """Papel de um passo de procedimento de skill, pelo prefixo que
    `extract_procedure` escreve: `validar: <check>` é verificação,
    `raciocínio[: ...]` é raciocínio (passo sem tool), o resto é acção."""
    if objectivo.startswith("validar: "):
        return "verification"
    if objectivo == "raciocínio" or objectivo.startswith("raciocínio: "):
        return "reasoning"
    return ""


def _satisfeita_sem_accao(task, no: dict) -> bool:
    """B3: folha que não é trabalho pendente do executor, SEM a marcar DONE.

    Raciocínio não tem efeito para verificar. Verificação está satisfeita só
    quando o check EXACTO que nomeia passou, nesta task, como prova de
    conteúdo; senão continua aberta e bloqueia como antes."""
    papel = no.get("role", "")
    if papel == "reasoning":
        return True
    # P5: síntese declarada em `done: [n]`, reavaliada aqui contra o estado
    # actual das dependências (nunca contra o que valia na declaração)
    if no.get("synthesis") and synthesis_ready(task, no)[0]:
        return True
    if papel == "verification":
        nome = no["objective"][len("validar: "):].strip()
        checks = (getattr(task, "validation", None) or {}).get("checks", [])
        return any(c.get("check") == nome and c.get("ok") is True
                   and c.get("level") == "content" for c in checks)
    # M36.2d: uma folha do PLANEADOR (sem `role`) cujo critério de sucesso em
    # linguagem natural afirma SÓ ordenação e cuja afirmação é IMPLICADA por uma
    # obrigação de conteúdo declarada JÁ VERIFICADA não é trabalho pendente: a
    # propriedade que afirma está provada determinísticamente. Não é "foi
    # executada, logo confio" (M36.2c §14 proíbe-o) — é "o resultado está
    # provado, logo a folha que o afirma está satisfeita". Sem prova que a
    # implique, `reasoning_sort_proof` devolve None e a folha continua a
    # bloquear, exactamente como antes.
    # TODOS os critérios têm de ser ordenação provada: uma folha multi-critério
    # (fusão de subgoal de filho único em `_colapsa_*`, ou plano do modelo) que
    # co-loque ordenação com outra propriedade não-provável (email enviado, total
    # calculado) NÃO pode fechar por prova parcial — isso seria falsa conclusão.
    from . import verification as _v
    crits = [c for c in (no.get("success_criteria") or []) if c.strip()]
    return bool(crits) and all(_v.reasoning_sort_proof(task, c) for c in crits)


def declare_synthesis(task, ids: list, *, after_step: int) -> None:
    """P5: o executor declarou em `done: [n, ...]` que estas folhas são
    síntese do trabalho já feito. Uma declaração, não um fecho: só conta
    quando `synthesis_ready` a confirma. Idempotente: redeclarar (ex. o
    `done` da revisão) não apaga o registo da avaliação anterior."""
    for nid in ids:
        no = get(task, nid)
        if no is not None and no["type"] == "TASK" and not no.get("synthesis"):
            no["synthesis"] = {"declared_by": "done", "after_step": after_step,
                               "ts": time.time()}


def synthesis_ready(task, no: dict) -> tuple[bool, str]:
    """P5: folha de síntese satisfeita sem passo próprio. Exige uma folha do
    planeador ainda PENDING e sem passos (um passo seu, falhado, é trabalho
    tentado, não síntese), com pelo menos uma dependência de conclusão, e
    TODAS as dependências READY em `readiness` (DONE e verificadas). Evidência
    global sem dependências não chega."""
    if not no.get("synthesis"):
        return False, "sem declaração de síntese"
    if no.get("role") or no["status"] not in ("PENDING", "READY") or no.get("step_refs"):
        return False, f"não é síntese pendente ({no['status']}, role={no.get('role', '')!r})"
    if not any(d["kind"] == "REQUIRES_COMPLETION" for d in no["depends_on"]):
        return False, "sem dependências de conclusão"
    r = readiness(task, no["node_id"])
    if r["readiness"] != "READY":
        return False, r["reason"][:160]
    return True, "dependências verificadas: " + ", ".join(d["ref"] for d in no["depends_on"])


def record_synthesis(task) -> list[dict]:
    """P5: grava no nó a avaliação de cada síntese declarada (auditoria). O
    gate não lê isto: `_satisfeita_sem_accao` reavalia sempre."""
    st = state_if_any(task)
    out = []
    for nid in (st or {}).get("order", []):
        no = st["nodes"][nid]
        if not no.get("synthesis"):
            continue
        ok, razao = synthesis_ready(task, no)
        no["synthesis"].update({"satisfied": ok, "reason": razao,
                                "deps": {d["ref"]: (get(task, d["ref"]) or {}).get("status", "?")
                                         for d in no["depends_on"]}})
        out.append({"node_id": nid, "satisfied": ok, "reason": razao})
    return out


def goal_progress(task) -> dict:
    """Vista agregada para o Executive. NÃO duplica completion_state nem
    goal_confidence: devolve contagens, e o Executive continua dono da
    decisão."""
    st = state_if_any(task)
    if not st:
        return {"hierarchical": False}
    ns = list(st["nodes"].values())
    folhas = [n for n in ns if n["type"] == "TASK"]
    return {
        "hierarchical": True, "version": st.get("version", 1),
        "nodes": len(ns), "leaves": len(folhas),
        "done": sum(1 for n in ns if n["status"] == "DONE"),
        "verified": sum(1 for n in ns if n["verified"]),
        "failed": sum(1 for n in ns if n["status"] == "FAILED"),
        "blocked": sum(1 for n in ns if n["status"] == "BLOCKED"),
        "stale": sum(1 for n in ns if n["status"] in ("STALE", "OBSOLETE")),
        # B1: folhas que não chegaram a um fim satisfeito. DONE fez o
        # trabalho, OBSOLETE deixou de ser preciso; tudo o resto (incluindo
        # FAILED e STALE) é trabalho por concluir.
        "open_leaves": [{"node_id": n["node_id"], "status": n["status"]}
                        for n in folhas if n["status"] not in ("DONE", "OBSOLETE")
                        and not _satisfeita_sem_accao(task, n)],
        # B2: passos sem folha estruturalmente identificável (nunca adivinhada)
        "unattributed": len(st.get("unattributed", [])),
        "active": st.get("active", ""),
        "depth": max((_depth_of(n["node_id"], {m["node_id"]: m["parent"] for m in ns})
                      for n in ns), default=0),
    }


# ---------------------------------------------------------------------------
# Invalidação parcial — o valor todo do planeamento hierárquico
# ---------------------------------------------------------------------------
def dependents_of(task, node_id: str) -> list[str]:
    """Fecho transitivo dos nós que dependem deste. Iterativo."""
    st = state_if_any(task)
    directos: dict[str, list] = {}
    for nid in st.get("order", []):
        for d in st["nodes"][nid]["depends_on"]:
            if d["kind"] == "REQUIRES_COMPLETION":
                directos.setdefault(d["ref"], []).append(nid)
    out, fila, visto = [], list(directos.get(node_id, ())), {node_id}
    while fila:
        atual = fila.pop()
        if atual in visto:
            continue
        visto.add(atual)
        out.append(atual)
        fila.extend(directos.get(atual, ()))
        # descendentes de um dependente também caem com ele
        fila.extend(descendants(task, atual))
    return sorted(set(out))


def invalidate(task, node_id: str, *, reason: str, now: Optional[float] = None) -> dict:
    """Invalida o MÍNIMO afectado: o nó e quem depende dele (transitivamente),
    mais os descendentes desses. Tudo o resto fica exactamente como estava.

    É isto que distingue um bom planeador hierárquico de um mau: o mau
    regenera tudo. Trabalho verificado que não depende do que mudou NÃO é
    tocado — medido como `preserved` e testado com alvo a zero."""
    st = state_if_any(task)
    if not st:
        return {"invalidated": [], "preserved": [], "reason": "sem hierarquia"}
    agora = time.time() if now is None else now
    alvo = set([node_id]) | set(descendants(task, node_id)) | set(dependents_of(task, node_id))
    invalidados, preservados = [], []
    for nid in st.get("order", []):
        no = st["nodes"][nid]
        if nid in alvo:
            if no["status"] in ("OBSOLETE", "FAILED"):
                continue
            no["status"] = "STALE"
            no["verified"] = False
            no["reason"] = redact_secrets(reason)[:200]
            no["updated_at"] = agora
            invalidados.append(nid)
        elif no["verified"]:
            preservados.append(nid)
    st.setdefault("history", []).append({
        "kind": "INVALIDATION", "node_id": node_id, "reason": redact_secrets(reason)[:200],
        "invalidated": invalidados, "preserved": preservados, "ts": agora,
        "version": st.get("version", 1)})
    return {"invalidated": invalidados, "preserved": preservados,
            "reason": redact_secrets(reason)[:200]}


def invalidate_by_entity(task, entity_ref: str, *, reason: str,
                         now: Optional[float] = None) -> dict:
    """Uma mudança no World Model (M27) invalida os nós que dependiam daquela
    entidade — e só esses. Nem toda a relação do World Model gera dependência
    de planeamento: só as que um nó declarou explicitamente."""
    st = state_if_any(task)
    if not st:
        return {"invalidated": [], "preserved": [], "reason": "sem hierarquia"}
    raizes = [nid for nid in st.get("order", [])
              if st["nodes"][nid]["entity_ref"] == entity_ref
              or any(d["kind"] == "REQUIRES_STATE" and d["ref"] == entity_ref
                     for d in st["nodes"][nid]["depends_on"])]
    if not raizes:
        return {"invalidated": [], "preserved": [nid for nid in st["order"]
                                                 if st["nodes"][nid]["verified"]],
                "reason": f"nenhum nó depende de {entity_ref}"}
    todos, preservados = [], None
    for raiz in raizes:
        r = invalidate(task, raiz, reason=reason, now=now)
        todos.extend(r["invalidated"])
        preservados = r["preserved"]
    return {"invalidated": sorted(set(todos)), "preserved": preservados or [],
            "reason": redact_secrets(reason)[:200]}


# ---------------------------------------------------------------------------
# Localização de falha e nível de replaneamento
# ---------------------------------------------------------------------------
def localise_failure(task, *, failure_class: str, node_id: str = "",
                     attempts: int = 1, max_step_attempts: int = 2) -> dict:
    """Em que nível replanear. O menor que resolve.

    STEP    argumento errado, falha transitória, tool alternativa
    NODE    o nó está mal pensado, ou o passo já falhou vezes que chegue
    SUBTREE a suposição do subobjectivo caiu
    GOAL    a estratégia inteira deixou de fazer sentido
    NONE    autorização/confirmação: nunca se replaneia à volta de uma recusa
    """
    if failure_class in _NEVER_REPLAN:
        return {"level": "NONE", "node_id": node_id,
                "reason": f"{failure_class}: decisão de autoridade, nunca gera replaneamento"}
    st = state_if_any(task)
    if not st:
        nivel = "STEP" if (failure_class in _STEP_LOCAL and attempts <= max_step_attempts) else "GOAL"
        return {"level": nivel, "node_id": "", "reason": "task sem hierarquia"}
    no = get(task, node_id) if node_id else None
    if no is None:
        return {"level": "GOAL", "node_id": "", "reason": "falha fora de qualquer nó"}

    if failure_class in _SUBTREE_LEVEL:
        pai = no["parent"]
        return {"level": "SUBTREE" if pai else "GOAL", "node_id": pai or no["node_id"],
                "reason": f"{failure_class}: a suposição do subobjectivo caiu"}
    if failure_class in _STEP_LOCAL and attempts <= max_step_attempts:
        return {"level": "STEP", "node_id": node_id,
                "reason": f"{failure_class}: reparável no passo ({attempts}/{max_step_attempts})"}
    if failure_class in _NODE_LOCAL or attempts > max_step_attempts:
        # o nó já foi replaneado antes e voltou a falhar: o problema está acima
        if no["plan_version"] > 1:
            pai = no["parent"]
            return {"level": "SUBTREE" if pai else "GOAL", "node_id": pai or no["node_id"],
                    "reason": f"{node_id} já replaneado e falhou outra vez"}
        return {"level": "NODE", "node_id": node_id,
                "reason": f"{failure_class}: o nó precisa de ser repensado"}
    return {"level": "NODE", "node_id": node_id, "reason": f"{failure_class}: por omissão, local"}


def replan_scope(task, node_id: str, *, level: str) -> dict:
    """Que nós um replaneamento deste nível toca, e quais preserva. Calculado
    ANTES de mexer em nada, para que o chamador possa decidir e registar."""
    st = state_if_any(task)
    if not st or level in ("STEP", "NONE"):
        return {"affected": [], "preserved": sorted(
            nid for nid in st.get("order", []) if st["nodes"][nid]["verified"]), "level": level}
    if level == "GOAL":
        afectados = [nid for nid in st["order"] if not st["nodes"][nid]["verified"]]
        return {"affected": afectados, "level": level,
                "preserved": sorted(nid for nid in st["order"] if st["nodes"][nid]["verified"])}
    raiz = node_id if level == "SUBTREE" else node_id
    alvo = set([raiz]) | set(descendants(task, raiz))
    if level == "SUBTREE":
        alvo |= set(dependents_of(task, raiz))
    # trabalho verificado dentro da subárvore cujo próprio pré-requisito
    # continua de pé é preservado: replanear não é apagar
    afectados = sorted(n for n in alvo if not st["nodes"][n]["verified"])
    preservados = sorted(nid for nid in st["order"] if st["nodes"][nid]["verified"])
    return {"affected": afectados, "preserved": preservados, "level": level}


def replan_subtree(task, node_id: str, *, level: str, trigger: str, reason: str,
                   proposal: Optional[list] = None, project_id: str = "",
                   now: Optional[float] = None) -> dict:
    """Replaneia à escala pedida, preservando trabalho verificado.

    Estende o versionamento que já existe (`task.context['planning']
    ['history']`, M16/M17) com uma entrada hierárquica — não cria um segundo
    sistema de versões. O que se acrescenta é o que faltava: QUE nó, QUE
    estrutura antes, QUE estrutura depois, e o que foi preservado."""
    st = state_if_any(task)
    if not st:
        return {"replanned": False, "reason": "sem hierarquia"}
    agora = time.time() if now is None else now
    escopo = replan_scope(task, node_id, level=level)
    antes = {nid: dict(st["nodes"][nid]) for nid in escopo["affected"]}

    for nid in escopo["affected"]:
        no = st["nodes"][nid]
        no["status"] = "OBSOLETE"
        no["verified"] = False
        no["reason"] = f"replaneamento {level}: {redact_secrets(reason)[:120]}"
        no["updated_at"] = agora

    instalados = []
    if proposal:
        pai = st["nodes"][node_id]["parent"] if node_id in st["nodes"] else ""
        try:
            novos = validate_proposal(proposal, project_id=project_id)
            novos, _ = flatten(novos)
        except HierarchyError as e:
            _record_hier_version(task, node_id=node_id, level=level, trigger=trigger,
                                 reason=f"proposta rejeitada: {e}", before=antes,
                                 after={}, preserved=escopo["preserved"], now=agora)
            return {"replanned": False, "reason": f"proposta rejeitada: {e}",
                    "affected": escopo["affected"], "preserved": escopo["preserved"]}
        existentes = set(st["nodes"])
        for n in novos:
            nid = n["id"] if n["id"] not in existentes else f"{n['id']}v{st['version'] + 1}"
            no = Node(node_id=nid, type=n["type"], objective=n["objective"],
                      parent=n["parent"] or pai, depends_on=n["depends_on"],
                      success_criteria=n["success_criteria"], entity_ref=n["entity_ref"],
                      scope=n.get("scope") or {}, source="MODEL",
                      plan_version=st["version"] + 1,
                      created_at=agora, updated_at=agora).to_dict()
            st["nodes"][nid] = no
            st["order"].append(nid)
            instalados.append(nid)

    st["version"] = st.get("version", 1) + 1
    for nid in st["order"]:
        if nid in escopo["affected"] or nid in instalados:
            st["nodes"][nid]["plan_version"] = st["version"]
    _record_hier_version(task, node_id=node_id, level=level, trigger=trigger, reason=reason,
                         before=antes, after={n: dict(st["nodes"][n]) for n in instalados},
                         preserved=escopo["preserved"], now=agora)
    return {"replanned": True, "level": level, "node_id": node_id,
            "affected": escopo["affected"], "preserved": escopo["preserved"],
            "installed": instalados, "version": st["version"]}


def _record_hier_version(task, *, node_id: str, level: str, trigger: str, reason: str,
                         before: dict, after: dict, preserved: list, now: float) -> None:
    st = state(task)
    st.setdefault("history", []).append({
        "kind": "REPLAN", "level": level, "node_id": node_id, "trigger": trigger,
        "reason": redact_secrets(reason)[:200],
        "previous": {k: {"objective": v["objective"], "status": v["status"],
                         "depends_on": v["depends_on"]} for k, v in before.items()},
        "new": {k: {"objective": v["objective"], "depends_on": v["depends_on"]}
                for k, v in after.items()},
        "preserved": list(preserved), "version": st.get("version", 1), "ts": now,
    })
    # o versionamento de planeamento que já existe continua a ser a fonte
    # única de "quantas vezes se replaneou" (M16/M17) — aqui só se acrescenta
    # a dimensão hierárquica que lá não cabia
    if isinstance(getattr(task, "context", None), dict) and "planning" in task.context:
        pl = task.context["planning"]
        pl.setdefault("hierarchical_replans", []).append(
            {"level": level, "node_id": node_id, "version": st.get("version", 1), "ts": now})


# ---------------------------------------------------------------------------
# Plano executável e contexto
# ---------------------------------------------------------------------------
def plan_lines(task, *, world=None, limit: int = 12) -> list[str]:
    """`task.plan` derivado da hierarquia, em ordem topológica e só com o que
    está por fazer. É isto que `next_action()` vê: um plano cuja ORDEM é
    consequência das dependências declaradas, em vez de ser a ordem em que um
    modelo se lembrou das coisas.

    O que ainda está bloqueado ENTRA, com o estado marcado. Esconder trabalho
    bloqueado dava ao executor um plano truncado — veria "obter fonte A" sem
    saber que existe um "comparar A com B" à espera, e daria a task por
    terminada cedo de mais. A marca `[BLOCKED]`/`[UNKNOWN]` diz-lhe que a
    linha existe e ainda não é para agora. Só sai o que já não é trabalho:
    concluído, obsoleto ou falhado."""
    st = state_if_any(task)
    if not st:
        return []
    out, ids = [], []
    for nid in st.get("order", []):
        no = st["nodes"][nid]
        if no["type"] != "TASK" or no["status"] in ("DONE", "OBSOLETE", "FAILED"):
            continue
        r = readiness(task, nid, world=world)
        if r["readiness"] == "FAILED":
            continue
        marca = "" if r["readiness"] == "READY" else f" [{r['readiness']}]"
        out.append(f"{no['objective']}{marca}")
        ids.append(nid)
        if len(out) >= limit:
            break
    # B2: a identidade da folha perdia-se AQUI — o plano saía como texto e o
    # item N que o executor declara não tinha volta para o nó. O mapa é
    # gravado junto das linhas exactas a que corresponde.
    st["plan_map"] = {"lines": list(out), "nodes": ids}
    return out


def resolve_plan_item(task, plan: list, item) -> str:
    """B2: node_id da folha do item `item` (1-based) do plano `plan` que o
    executor viu, ou "" quando não há correspondência ESTRUTURAL: item que
    não é inteiro, fora do intervalo, ou plano diferente do que o mapa
    descreve (replaneamento sem hierarquia, mapa antigo). Nunca procura por
    texto nem cai para a primeira folha disponível."""
    st = state_if_any(task)
    mapa = st.get("plan_map") if st else None
    if not mapa or list(plan or []) != mapa.get("lines"):
        return ""
    if isinstance(item, bool) or not isinstance(item, int):
        return ""
    if not 1 <= item <= len(mapa["nodes"]):
        return ""
    nid = mapa["nodes"][item - 1]
    no = st["nodes"].get(nid)
    return nid if no is not None and no["type"] == "TASK" else ""


def resolve_plan_items(task, plan: list, item) -> list[str]:
    """P4: folhas de `item`, inteiro ou lista de inteiros (`"step": [4,5,6]`,
    uma acção que serve vários itens). TUDO OU NADA: um item que não resolve
    por `resolve_plan_item`, uma lista vazia ou repetida não atribui nenhum."""
    if not isinstance(item, list):
        nid = resolve_plan_item(task, plan, item)
        return [nid] if nid else []
    ids = [resolve_plan_item(task, plan, i) for i in item]
    if not ids or not all(ids) or len(set(ids)) != len(ids):
        return []
    return ids


def declare_cover(task, n: int, ids: list) -> None:
    """P4: o passo `n` cobre as folhas `ids` (a primeira é `step.node_id`).
    Persistido no estado da hierarquia, que é onde `attribute_step` o lê: o
    contrato do Step guarda uma só folha."""
    if len(ids) > 1:
        state(task).setdefault("step_cover", {})[str(n)] = list(ids)


def step_cover(task, n) -> list:
    st = state_if_any(task)
    return list(((st or {}).get("step_cover") or {}).get(str(n)) or [])


def attribute_step(task, step) -> Optional[dict]:
    """B2: o ÚNICO ponto que conta um passo numa folha.

    Idempotente por `step.n`: um passo já contado (em qualquer nó, ou já
    registado como não atribuível) não volta a contar — retry com o mesmo
    Step, resume ou reconciliação não duplicam `steps_done`. Sem `node_id`
    válido o passo fica em `unattributed`, à vista, e nenhuma folha avança.
    Uma folha em estado terminal recebe a referência mas não muda de estado:
    DONE nunca regressa a PENDING/RUNNING."""
    st = state_if_any(task)
    if not st:
        return None
    n = step.n
    sem_dono = st.setdefault("unattributed", [])
    if n in sem_dono or any(n in (no.get("step_refs") or []) for no in st["nodes"].values()):
        return None
    # P4: um passo com cobertura declarada conta uma vez em CADA folha coberta
    ids = step_cover(task, n) or [getattr(step, "node_id", "") or ""]
    folhas = [st["nodes"].get(nid) for nid in ids]
    if any(no is None or no["type"] != "TASK" for no in folhas):
        sem_dono.append(n)
        # o nó activo deixa de apontar para a folha do passo ANTERIOR: uma
        # falha terminal deste passo não pode ser imputada a quem não o fez
        st["active"] = ""
        return None
    iniciados = []
    for no in folhas:
        no.setdefault("step_refs", []).append(n)
        no["steps_done"] = len(no["step_refs"])
        no["updated_at"] = time.time()
        if no["status"] not in ("RUNNING", "DONE", "OBSOLETE", "FAILED"):
            mark_running(task, no["node_id"])
            iniciados.append(no["node_id"])
    # `active` é a primeira folha coberta em curso, a primária (`step.node_id`)
    # antes das outras
    no = folhas[0]
    activa = next((f for f in folhas if f["status"] == "RUNNING"), None)
    # nenhuma em curso: não há folha activa. Deixar `active` intacto
    # imputava uma falha terminal deste passo à folha do passo anterior
    st["active"] = activa["node_id"] if activa else ""
    return {"node_id": no["node_id"], "started": no["node_id"] in iniciados,
            "started_nodes": iniciados}


def context_blocks(task, *, node_id: str = "", world=None) -> list[dict]:
    """Contexto do nó ACTUAL, não do grafo inteiro.

    HOT  o nó corrente, o objectivo do pai e as dependências por satisfazer
    WARM resultados de irmãos já verificados
    COLD ramos concluídos, e só os poucos mais recentes

    Uma hierarquia grande num prompt custa orçamento e não melhora decisão
    nenhuma: o executor precisa de saber o que está a fazer agora e de que é
    que isso depende."""
    st = state_if_any(task)
    if not st:
        return []
    alvo = node_id or st.get("active", "")
    if not alvo:
        prox = next_ready(task, world=world)
        alvo = prox["node_id"] if prox else ""
    if not alvo or alvo not in st["nodes"]:
        return []
    no = st["nodes"][alvo]
    pai = st["nodes"].get(no["parent"])
    r = readiness(task, alvo, world=world)

    linhas = [f"nó actual: {no['node_id']} — {no['objective']}"]
    if pai:
        linhas.append(f"subobjectivo: {pai['objective']}")
        if pai["success_criteria"]:
            linhas.append("critério do subobjectivo: " + "; ".join(pai["success_criteria"][:2]))
    if r["blocking"]:
        linhas.append("por satisfazer: " + "; ".join(
            f"{b['kind']} {b['ref']} ({b['readiness']})" for b in r["blocking"][:3]))
    blocos = [{"tier": "HOT", "label": "HIERARCHY",
               "text": "### PLANO — NÓ ACTUAL\n" + "\n".join(linhas),
               "sources": [{"source": "hierarchy", "chunk_id": alvo}]}]

    irmaos = [n for n in children(task, no["parent"])
              if n["node_id"] != alvo and n["verified"] and n.get("result")][:_CONTEXT_SIBLINGS]
    if irmaos:
        blocos.append({"tier": "WARM", "label": "HIERARCHY_SIBLINGS",
                       "text": "### RESULTADOS IRMÃOS\n" + "\n".join(
                           f"- {n['objective']}: {n['result'][:160]}" for n in irmaos),
                       "sources": [{"source": "hierarchy", "chunk_id": n["node_id"]}
                                   for n in irmaos]})
    concluidos = [st["nodes"][n] for n in st["order"]
                  if st["nodes"][n]["verified"] and st["nodes"][n]["parent"] != no["parent"]
                  and st["nodes"][n]["type"] == "TASK"]
    concluidos = sorted(concluidos, key=lambda n: -n["updated_at"])[:_CONTEXT_DONE]
    if concluidos:
        blocos.append({"tier": "COLD", "label": "HIERARCHY_DONE",
                       "text": "### RAMOS CONCLUÍDOS\n" + "\n".join(
                           f"- {n['objective']}" for n in concluidos),
                       "sources": [{"source": "hierarchy", "chunk_id": n["node_id"]}
                                   for n in concluidos]})
    return blocos


# ---------------------------------------------------------------------------
# Checkpoint / resume
# ---------------------------------------------------------------------------
def checkpoint(task) -> dict:
    """O que um resume precisa de inspeccionar primeiro. A persistência REAL
    continua a ser TaskStore.save(task): isto não é um segundo store."""
    st = state_if_any(task)
    if not st:
        return {"hierarchical": False}
    p = goal_progress(task)
    return {"hierarchical": True, "version": st.get("version", 1), "active": st.get("active", ""),
            "nodes": p["nodes"], "done": p["done"], "verified": p["verified"],
            "stale": p["stale"], "replans": len([h for h in st.get("history", [])
                                                 if h.get("kind") == "REPLAN"])}


def resume_check(task, *, world=None) -> dict:
    """Ao retomar: reconstrói prontidão a partir do estado ACTUAL do mundo e
    marca como STALE só os nós cujas dependências deixaram de se verificar.
    Trabalho verificado cujo pré-requisito continua de pé é preservado."""
    st = state_if_any(task)
    if not st:
        return {"hierarchical": False, "stale": [], "preserved": [], "next": None}
    obsoletos, preservados = [], []
    for nid in st.get("order", []):
        no = st["nodes"][nid]
        if no["status"] in ("OBSOLETE", "FAILED"):
            continue
        r = readiness(task, nid, world=world, recheck_done=True)
        if no["verified"] and r["readiness"] in ("STALE", "UNKNOWN", "BLOCKED") and r["blocking"]:
            obsoletos.append(nid)
        elif no["verified"]:
            preservados.append(nid)
    for nid in obsoletos:
        invalidate(task, nid, reason="dependência deixou de se verificar ao retomar")
    prox = next_ready(task, world=world)
    return {"hierarchical": True, "stale": obsoletos, "preserved": preservados,
            "next": prox["node_id"] if prox else None,
            "blocked": [b["node_id"] for b in blocked_set(task, world=world)]}


# ---------------------------------------------------------------------------
# Consumo por M20
# ---------------------------------------------------------------------------
def outcome_fields(task) -> dict:
    """Campos para `outcome_learning.build_outcome_record()`. Só os que M20
    consegue mesmo agregar — não é um segundo sistema de aprendizagem."""
    st = state_if_any(task)
    if not st:
        return {"hierarchical": False}
    p = goal_progress(task)
    replans = [h for h in st.get("history", []) if h.get("kind") == "REPLAN"]
    preservados = sum(len(h.get("preserved", [])) for h in replans)
    return {
        "hierarchical": True,
        "hierarchy_nodes": p["nodes"], "hierarchy_depth": p["depth"],
        "hierarchy_verified": p["verified"], "hierarchy_failed": p["failed"],
        "hierarchy_replans": len(replans),
        "hierarchy_replan_levels": sorted({h["level"] for h in replans}),
        "hierarchy_preserved": preservados,
        "hierarchy_flattened": len(st.get("flattened", [])),
    }

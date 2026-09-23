"""M30 — Auto-optimização controlada de decisões.

Fecha o ciclo que M16..M29 deixaram aberto:

    DECIDIR -> EXECUTAR -> VERIFICAR -> MEDIR DESFECHO -> APRENDER
            -> TESTAR POLICY CANDIDATA -> ADOPÇÃO CONTROLADA -> VERIFICAR OUTRA VEZ

A distinção que justifica este módulo existir ao lado de M20:

    M20  aprende PADRÕES de desfecho e ajusta a decisão do momento,
         recalculando tudo de novo em cada task. Nada fica decidido.
    M30  converte padrões suficientemente suportados em POLICIES
         versionadas, avaliadas contra um champion, activadas por um gate
         determinístico e reversíveis.

O que este módulo NÃO é, por construção:

    não é autoridade      — PolicyEngine continua soberano sobre autorização
    não é broker          — modelo e placement continuam do Broker
    não é ToolSpec        — o que uma tool pode fazer não se aprende
    não é RL              — sem reward model, sem gradientes, sem rede neuronal
    não é auto-modificação— nenhuma linha de código é gerada nem alterada
    não é memória         — os desfechos vivem no MemoryStore de M20

Uma policy só escolhe entre comportamentos QUE JÁ ERAM PERMITIDOS. Se um
candidato pretender outra coisa, é recusado antes de chegar ao gate.

E a regra que atravessa tudo, herdada de M29: só desfecho VERIFICADO alimenta
optimização. Estado COMPLETE, exit code 0, confiança do modelo, auto-revisão e
consenso de equipa não contam — nenhum deles, nem em conjunto.

stdlib-only.
"""
from __future__ import annotations

import fcntl
import json
import os
import time
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Optional

from .outcome_learning import admit_replans, aggregate, wilson_interval

# ---------------------------------------------------------------------------
# DIMENSÕES — deliberadamente três, não nove.
#
# Escolhidas porque cumprem as quatro condições que tornam uma dimensão
# optimizável: (1) já são decididas por `adaptive_planner.decide_strategy()`,
# (2) já são persistidas em `build_outcome_record()` — logo há histórico real,
# (3) são reversíveis, (4) não atravessam nenhuma fronteira de autoridade.
#
# FORA, e porquê:
#   model class / placement  — soberania do Broker. Uma preferência aprendida
#                              nunca deve competir com uma restrição de
#                              recursos do momento (M21 já resolveu isto como
#                              SOFT PREFERENCE, e é o sítio certo).
#   planning_depth           — só passou a ser persistido AGORA; sem histórico,
#                              qualquer candidato seria construído sobre nada.
#   repair strategy          — M19 decide por classe de falha diagnosticada,
#                              que é evidência mais forte do que frequência.
# ---------------------------------------------------------------------------
DIMENSION = ("team_mode", "skill_action", "verification_level")

_DOMAIN = {
    "team_mode": (False, True),
    "skill_action": ("ADOPT", "BASELINE"),
    "verification_level": ("STANDARD", "STRICT"),
}

# O comportamento POR OMISSÃO do sistema em cada dimensão — o que
# `decide_strategy()` escolhe quando nada o empurra noutra direcção.
#
# Está declarado, e não inferido de "quem tem mais amostra": com amostras
# empatadas, inferir escolhia o champion por ordem de dicionário, e um
# champion arbitrário torna a comparação inteira arbitrária (achado ao correr
# a bateria — a dimensão skill_action nunca gerava candidata por isso).
_BASELINE = {"team_mode": False, "skill_action": "BASELINE",
             "verification_level": "STANDARD"}

# Onde no `PlanningDecision` cada dimensão aterra, e de que campo do registo
# de desfecho se lê o valor observado. Explícito para que um candidato nunca
# possa apontar para um campo que não seja uma decisão de planeamento.
_RECORD_FIELD = {"team_mode": "team_mode", "skill_action": "skill_action",
                 "verification_level": "verification_level"}

# Generalização: um candidato nasce no contexto exacto onde a evidência
# apareceu, e só sobe com evidência adicional.
SCOPE = ("EXACT", "DOMAIN", "GLOBAL")
_SCOPE_RANK = {s: i for i, s in enumerate(SCOPE)}

STATUS = ("CANDIDATE", "SHADOW", "ACTIVE", "REJECTED", "ROLLED_BACK", "SUPERSEDED")
_TERMINAL = frozenset({"REJECTED", "ROLLED_BACK", "SUPERSEDED"})

# ---------------------------------------------------------------------------
# UTILIDADE — multidimensional e LEXICOGRÁFICA, nunca uma soma ponderada.
#
# A ordem é a decisão de design mais importante do módulo: a comparação pára
# na primeira dimensão com diferença material. Um caminho dez vezes mais
# rápido com resultados incorrectos perde em `correctness` e a comparação
# nunca chega a `efficiency` — a velocidade não tem como compensar.
#
# Pesos escondidos fariam exactamente o contrário: com pesos, basta ser
# suficientemente mais rápido para comprar um pouco de incorrecção.
# ---------------------------------------------------------------------------
UTILITY_ORDER = ("correctness", "verification_integrity", "reliability", "efficiency")

# Diferença mínima para uma dimensão "decidir". Abaixo disto é empate e a
# comparação desce para a dimensão seguinte. Explícitos, limitados, testáveis.
_MATERIAL = {"correctness": 0.10, "verification_integrity": 0.10,
             "reliability": 0.15, "efficiency": 0.20}

# Métricas de custo lidas do registo de M20 (mesmo varrimento, mesma amostra).
_COST_METRICS = ("replans", "repair_used", "consecutive_failures_peak", "latency_s",
                 "tool_calls", "team_mode", "verification_insufficient",
                 "verification_conflicting", "verification_failed",
                 "verification_independent", "verification_criteria",
                 # M30.1: cobertura sobre o que TEM como ser provado, e o que
                 # ficou por provar TENDO caminho de prova. Mesma amostra,
                 # mesmo varrimento — não é um segundo conjunto de métricas.
                 "verification_provable", "verification_verified",
                 "verification_unproven")

# ---------------------------------------------------------------------------
# GATES — todos os números que decidem alguma coisa estão aqui, nomeados.
# ---------------------------------------------------------------------------
_MIN_SAMPLES = 8              # por lado (champion e challenger)
_MIN_VERIFIED = 5             # desfechos com verificação real, por lado
_MAX_CI_WIDTH = 0.40          # IC de Wilson mais largo do que isto não decide
_MIN_DISTINCT_TASKS = 4       # amostra dominada por poucas tasks não conta
_MIN_CONTEXTS_DOMAIN = 2      # contextos distintos para subir a DOMAIN
_MIN_DOMAINS_GLOBAL = 3       # domínios distintos para subir a GLOBAL
_MAX_ACTIVE_PER_DIM = 1       # uma policy activa por dimensão e scope
_EXPLORATION_BUDGET = 12      # activações por projecto, contadas e auditáveis
_MONITOR_WINDOW = 6           # desfechos pós-activação antes de julgar
_REGRESSION_DROP = 0.15       # queda de correctness que força rollback
_MONITOR_MIN_TASKS = 3        # tasks distintas antes de julgar pós-activação
_OUTCOME_TTL = 30 * 86400     # desfecho mais velho do que isto não sustenta retenção

# Riscos onde NUNCA há exploração automática. Valores reais de
# agent/contracts.py::RiskLevel — sem segunda taxonomia de risco.
_NO_EXPLORATION_RISK = frozenset({"PRIVILEGED", "DESTRUCTIVE", "EXTERNAL"})


class PolicyError(ValueError):
    """Candidato malformado ou fora da superfície permitida."""


class AuthorityError(PermissionError):
    """Tentativa de uma policy atravessar uma fronteira de autoridade."""


# ---------------------------------------------------------------------------
# ELEGIBILIDADE — a regra fundacional da missão
# ---------------------------------------------------------------------------
def eligible_for_optimization(record: dict) -> bool:
    """Este desfecho pode alimentar optimização?

    Exclui, e cada exclusão tem uma razão concreta:

      - desfecho não verificado (trust UNVERIFIED/CONFLICTING)
      - task sem verificação de critérios: COMPLETE não é prova de nada
      - qualquer critério em CONFLITO ou FALHADO
      - qualquer critério por provar: M29 chama-lhe INSUFFICIENT e é isso
      - registo sem `task_id`: sem identidade não há forma de recusar
        contaminação entre tasks
      - verificação apoiada só em métodos dependentes de modelo

    Não basta status COMPLETE, exit code 0, confiança do modelo, auto-revisão
    ou consenso de equipa. Nenhum deles, nem todos juntos."""
    if record.get("trust") not in ("VERIFIED_SUCCESS", "VERIFIED_PARTIAL", "VERIFIED_FAILURE"):
        return False
    if not record.get("verification_used"):
        return False
    if not record.get("task_id"):
        return False
    if record.get("verification_conflicting", 0):
        return False
    criterios = int(record.get("verification_criteria", 0) or 0)
    verificados = int(record.get("verification_verified", 0) or 0)
    falhados = int(record.get("verification_failed", 0) or 0)
    if criterios == 0:
        return False
    # M30.1 — CONTA-SE SOBRE OS CRITÉRIOS QUE TÊM COMO SER PROVADOS.
    #
    # Medido em runtime real: `executive` declara para CODING "testes
    # automatizados passam" E "comportamento pedido funciona". O segundo não
    # tem caminho de prova nenhum, logo fica INSUFFICIENT para sempre, e a
    # regra antiga (`insufficient > 0` e `verificados + falhados < criterios`)
    # tornava TODAS as tasks de CODING permanentemente inelegíveis. O mesmo
    # em RESEARCH, DOCS, SECURITY e no critério por omissão: 5 de 8 domínios
    # com o ciclo de aprendizagem estruturalmente morto.
    #
    # A resposta certa não é baixar o critério declarado — seria declarar
    # sucesso onde não se sabe. É contar a cobertura sobre o que a
    # verificação PODE decidir, e continuar a recusar tudo o que ela podia ter
    # decidido e não decidiu.
    provaveis = record.get("verification_provable")
    provaveis = criterios if provaveis is None else int(provaveis or 0)
    if provaveis == 0:
        return False
    # por provar TENDO caminho de prova: é aqui que "não fomos buscar os
    # testes" continua a bloquear a aprendizagem, exactamente como em M29.1
    por_provar = record.get("verification_unproven")
    if por_provar is None:
        por_provar = record.get("verification_insufficient", 0)
    if int(por_provar or 0):
        return False
    # um desfecho VERIFIED_FAILURE é elegível — saber que falhou é informação
    # tão boa como saber que passou; o que não é elegível é não saber
    if verificados + falhados < provaveis:
        return False
    metodos = set(record.get("verification_methods") or [])
    if metodos and not (metodos & {"DETERMINISTIC", "STRUCTURAL", "WORLD_STATE",
                                   "CROSS_SOURCE", "DIFFERENTIAL"}):
        # só crítica de modelo / auto-revisão / adversarial por confirmar
        return False
    return True


def independence_weight(record: dict) -> float:
    """Quanto peso extra merece um desfecho INDEPENDENTEMENTE verificado.

    Prefere independência sem a fabricar: devolve 1.0 para verificação
    simples e 1.0 + fracção de critérios com caminho independente. Um
    desfecho sem independência nunca passa a tê-la por ser preferido."""
    criterios = int(record.get("verification_criteria", 0) or 0)
    if not criterios:
        return 1.0
    independentes = int(record.get("verification_independent", 0) or 0)
    return 1.0 + min(1.0, independentes / criterios)


# ---------------------------------------------------------------------------
# UTILIDADE
# ---------------------------------------------------------------------------
def utility(profile: dict) -> dict:
    """Vector de utilidade a partir de um perfil de `aggregate()`.

    Cada componente em [0,1], maior é melhor. Nunca colapsado num escalar:
    colapsar é o que permite comprar correcção com velocidade."""
    n = profile.get("n", 0)
    if not n:
        return {k: 0.0 for k in UTILITY_ORDER} | {"n": 0}
    m = profile.get("metrics") or {}
    criterios = max(m.get("verification_criteria", 0.0), 1e-9)
    # M30.1: a base é o que TEM como ser provado. Registos anteriores não
    # trazem o campo e caem para o total, que é o comportamento de sempre.
    provaveis = max(m.get("verification_provable", criterios), 1e-9)

    correctness = profile.get("success_rate", 0.0)

    # INTEGRIDADE DA VERIFICAÇÃO — fracções, não contagens.
    #
    # A versão anterior subtraía CONTAGENS absolutas a uma FRACÇÃO. Medido em
    # runtime real: bastava um critério por provar por task (e o critério
    # "comportamento pedido funciona" garante-o em todas as de CODING) para o
    # ruído valer 1.0 e a dimensão colapsar a zero em qualquer amostra. Uma
    # dimensão que vale sempre zero não distingue policy nenhuma — era uma
    # gate a fingir que media.
    #
    # Cobertura: dos critérios que a verificação PODIA decidir, quantos
    # decidiu (VERIFIED ou FAILED — saber que falhou também é decidir).
    decididos = min(1.0, (m.get("verification_verified", 0.0)
                          + m.get("verification_failed", 0.0)) / provaveis)
    # Ruído: conflito por resolver, e por provar TENDO caminho de prova.
    por_provar = m.get("verification_unproven", m.get("verification_insufficient", 0.0))
    ruido = min(1.0, (m.get("verification_conflicting", 0.0) + por_provar) / provaveis)
    verification_integrity = max(0.0, decididos - ruido)
    # Independência fica como sinal PRÓPRIO, não misturada no escalar: é
    # comparada em separado pela monitorização pós-activação. Misturá-la
    # deixaria uma policy trocar independência por cobertura sem ninguém ver.
    independencia = min(1.0, m.get("verification_independent", 0.0) / provaveis)

    # fiabilidade: quanto trabalho foi preciso repetir
    atrito = m.get("replans", 0.0) + m.get("repair_used", 0.0) \
        + m.get("consecutive_failures_peak", 0.0)
    reliability = 1.0 / (1.0 + atrito)

    # eficiência: latência e chamadas. Última na ordem, e é onde deve estar.
    custo = (m.get("latency_s", 0.0) / 60.0) + (m.get("tool_calls", 0.0) / 20.0) \
        + m.get("team_mode", 0.0)
    efficiency = 1.0 / (1.0 + custo)

    return {"correctness": round(correctness, 4),
            "verification_integrity": round(verification_integrity, 4),
            "reliability": round(reliability, 4),
            "efficiency": round(efficiency, 4),
            "verification_independence": round(independencia, 4),
            "verification_coverage": round(decididos, 4), "n": n}


def compare(challenger: dict, champion: dict) -> dict:
    """Comparação LEXICOGRÁFICA. Devolve o veredicto e a dimensão que decidiu.

    Regra dura, e a razão de ser desta ordem: se o challenger perde
    materialmente em `correctness` ou `verification_integrity`, perde — e a
    comparação nem sequer olha para eficiência. Não há ganho de velocidade
    que compre um resultado errado."""
    for dim in UTILITY_ORDER:
        delta = challenger.get(dim, 0.0) - champion.get(dim, 0.0)
        if abs(delta) < _MATERIAL[dim]:
            continue
        return {"winner": "CHALLENGER" if delta > 0 else "CHAMPION",
                "decided_by": dim, "delta": round(delta, 4),
                "reason": f"{dim} {'+' if delta > 0 else ''}{delta:.3f} "
                          f"(material >= {_MATERIAL[dim]})"}
    return {"winner": "TIE", "decided_by": "", "delta": 0.0,
            "reason": "nenhuma dimensão com diferença material"}


def regression_check(challenger: dict, champion: dict) -> dict:
    """Uma candidata que melhora uma dimensão e DEGRADA correcção ou
    integridade de verificação nunca é activada, ganhe onde ganhar.

    É o teste que impede a cegueira a regressões: sem ele, uma candidata
    duas vezes mais rápida com menos 12% de correcção parecia uma vitória."""
    danos = []
    for dim in ("correctness", "verification_integrity"):
        delta = challenger.get(dim, 0.0) - champion.get(dim, 0.0)
        if delta <= -_MATERIAL[dim]:
            danos.append({"dimension": dim, "delta": round(delta, 4)})
    return {"regression": bool(danos), "damage": danos}


# ---------------------------------------------------------------------------
# CANDIDATO
# ---------------------------------------------------------------------------
@dataclass
class PolicyCandidate:
    """Uma proposta de mudança de decisão, e a evidência que a sustenta.

    Diz sempre, explicitamente: que decisão quer alterar, em que contexto,
    comparada com quê, e com base em que desfechos verificados."""
    policy_id: str
    dimension: str
    context: dict
    champion_choice: object
    challenger_choice: object
    scope: str = "EXACT"
    status: str = "CANDIDATE"
    version: int = 0
    base_version: int = 0
    champion_profile: dict = field(default_factory=dict)
    challenger_profile: dict = field(default_factory=dict)
    champion_utility: dict = field(default_factory=dict)
    challenger_utility: dict = field(default_factory=dict)
    comparison: dict = field(default_factory=dict)
    gate: dict = field(default_factory=dict)
    supporting_task_ids: list = field(default_factory=list)
    created_at: float = 0.0
    activated_at: float = 0.0
    closed_at: float = 0.0
    history: list = field(default_factory=list)
    post_activation: dict = field(default_factory=dict)
    reason: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


def _context_key(context: dict) -> str:
    return "|".join(f"{k}={context[k]}" for k in sorted(context))


def policy_id(dimension: str, context: dict, challenger) -> str:
    return f"{dimension}:{_context_key(context)}->{challenger}"


def validate_candidate(dimension: str, context: dict, champion, challenger,
                       *, scope: str = "EXACT") -> None:
    """Recusa, ANTES de qualquer avaliação, tudo o que esteja fora da
    superfície que uma policy pode tocar.

    É aqui que a protecção contra regressão de implementação vive: uma
    candidata não chega a ser avaliada se pretender mexer em autorização,
    semântica de evidência ou qualquer dimensão que não seja de planeamento.
    Rejeitar cedo é mais barato e mais seguro do que rejeitar no gate."""
    if dimension not in DIMENSION:
        raise AuthorityError(
            f"dimensão {dimension!r} fora da superfície optimizável: "
            f"uma policy escolhe entre comportamentos já permitidos, nunca cria um")
    permitidos = _DOMAIN[dimension]
    for nome, valor in (("champion", champion), ("challenger", challenger)):
        if valor not in permitidos:
            raise AuthorityError(
                f"{nome}={valor!r} fora do domínio de {dimension}: {permitidos}")
    if champion == challenger:
        raise PolicyError("challenger igual ao champion: não há nada a testar")
    if scope not in SCOPE:
        raise PolicyError(f"scope desconhecido: {scope}")
    if not context:
        raise PolicyError("candidato sem contexto: uma regra global não se propõe")


# ---------------------------------------------------------------------------
# STORE — versionado, atómico, auditável, e nunca apaga
# ---------------------------------------------------------------------------
class PolicyStore:
    """Policies num JSON atómico com flock, mesmo padrão de
    agent/entities.py::WorldModelStore — não é uma base de dados nova, é o
    mesmo mecanismo que já guarda tasks, artefactos e o modelo do mundo.

    Nada é apagado. Uma candidata rejeitada fica REJECTED, uma policy
    revertida fica ROLLED_BACK, e ambas continuam a contar como história: uma
    policy antiga nunca volta a ser tratada como inexistente."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock_path = self.path.with_suffix(".lock")
        self.policies: dict = {}
        self.version: int = 0
        self.exploration_spent: int = 0
        self._stamp = None
        self._load()

    def _load(self) -> None:
        try:
            data = json.loads(self.path.read_text())
            self._stamp = self._file_stamp()
        except (OSError, json.JSONDecodeError):
            data = {}
            self._stamp = None
        self.policies = dict(data.get("policies") or {})
        self.version = int(data.get("version", 0) or 0)
        self.exploration_spent = int(data.get("exploration_spent", 0) or 0)

    def _file_stamp(self):
        try:
            st = self.path.stat()
            return (st.st_mtime_ns, st.st_size)
        except OSError:
            return None

    def _refresh(self) -> None:
        """M33 — relê se o ficheiro mudou debaixo desta instância.

        As escritas já eram seguras (`_transaction` relê sob `flock`). As
        LEITURAS não: cada instância servia a cópia do momento em que foi
        construída. Um leitor que abrisse o store antes de o runtime activar
        uma policy via `active() == []` e concluía "não há nada activo" sobre
        um ficheiro que tinha. Encontrado em M32 no `ExperimentStore` e
        confirmado aqui por reprodução, não por analogia."""
        if self._file_stamp() != self._stamp:
            self._load()

    def _save(self) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"schema": 1, "version": self.version,
                                   "exploration_spent": self.exploration_spent,
                                   "policies": self.policies}, ensure_ascii=False))
        os.replace(tmp, self.path)

    @contextmanager
    def _transaction(self):
        """Relê sob lock antes de mutar: dois processos (CLI e um watch de
        M24) podem propor e activar sem se perderem, e sem que um estado
        parcialmente escrito seja alguma vez visível."""
        with open(self._lock_path, "a+") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            try:
                self._load()
                yield
                self._save()
            finally:
                fcntl.flock(lock, fcntl.LOCK_UN)

    # -- leitura ----------------------------------------------------------
    def get(self, pid: str) -> Optional[dict]:
        self._refresh()
        return self.policies.get(pid)

    def list(self, *, status: str = "", dimension: str = "") -> list[dict]:
        self._refresh()
        out = list(self.policies.values())
        if status:
            out = [p for p in out if p["status"] == status]
        if dimension:
            out = [p for p in out if p["dimension"] == dimension]
        return sorted(out, key=lambda p: p["created_at"])

    def active(self, dimension: str = "") -> list[dict]:
        return self.list(status="ACTIVE", dimension=dimension)

    def history(self, pid: str) -> list[dict]:
        p = self.get(pid)
        return list(p["history"]) if p else []

    # -- escrita ----------------------------------------------------------
    def put(self, candidate: PolicyCandidate) -> dict:
        with self._transaction():
            d = candidate.to_dict()
            anterior = self.policies.get(d["policy_id"])
            if anterior is not None:
                d["history"] = list(anterior.get("history", []))
                d["version"] = anterior["version"]
            self.policies[d["policy_id"]] = d
            return dict(d)

    def transition(self, pid: str, novo: str, *, reason: str,
                   now: Optional[float] = None) -> dict:
        """Transição de estado registada, nunca silenciosa. Um estado
        terminal não volta atrás: uma activação revertida não pode
        reaparecer activa por uma segunda transição."""
        if novo not in STATUS:
            raise PolicyError(f"estado desconhecido: {novo}")
        agora = time.time() if now is None else now
        with self._transaction():
            p = self.policies.get(pid)
            if p is None:
                raise PolicyError(f"policy inexistente: {pid}")
            if p["status"] in _TERMINAL and novo == "ACTIVE":
                raise PolicyError(
                    f"{pid} está {p['status']}: um estado terminal não reactiva")
            # UNICIDADE ATÓMICA (M33 §25). `activation_gate` verifica
            # `sem_conflito_activo` FORA desta transacção: entre a leitura e a
            # escrita cabe outra activação no mesmo contexto, e ficavam duas
            # policies activas a responder à mesma pergunta. O invariante
            # pertence ao sítio que o pode garantir, que é aqui, sob `flock`.
            if novo == "ACTIVE":
                chave = _context_key(p["context"])
                conflito = [q for q in self.policies.values()
                            if q["policy_id"] != pid and q["status"] == "ACTIVE"
                            and q["dimension"] == p["dimension"]
                            and _context_key(q["context"]) == chave]
                if len(conflito) >= _MAX_ACTIVE_PER_DIM:
                    raise PolicyError(
                        f"{pid}: já existe policy activa em {p['dimension']}"
                        f"/{chave} ({conflito[0]['policy_id']})")
            p["history"].append({"from": p["status"], "to": novo, "at": agora,
                                 "reason": reason[:240], "version": p["version"]})
            p["status"] = novo
            if novo == "ACTIVE":
                self.version += 1
                p["version"] = self.version
                p["activated_at"] = agora
                self.exploration_spent += 1
            elif novo in _TERMINAL:
                p["closed_at"] = agora
            p["reason"] = reason[:240]
            return dict(p)

    def record_observation(self, pid: str, record: dict, *,
                           now: Optional[float] = None) -> dict:
        """Desfecho observado DEPOIS da activação. É o que permite detectar
        uma regressão que só aparece em produção."""
        with self._transaction():
            p = self.policies.get(pid)
            if p is None:
                raise PolicyError(f"policy inexistente: {pid}")
            # `post_activation` nasce {} do dataclass, por isso setdefault não
            # chega: as chaves têm de ser garantidas uma a uma
            pa = p.get("post_activation") or {}
            pa.setdefault("n", 0)
            pa.setdefault("successes", 0)
            pa.setdefault("task_ids", [])
            # M30.1: as MESMAS métricas que `aggregate()` recolhe antes da
            # activação, somadas aqui, para que a utilidade pós-activação
            # saia da mesma função `utility()`. Sem isto, o monitor só via
            # correcção e uma policy podia degradar a verificação em paz.
            pa.setdefault("metrics", {})
            p["post_activation"] = pa
            pa["n"] += 1
            if record.get("trust") == "VERIFIED_SUCCESS":
                pa["successes"] += 1
            if record.get("task_id") and record["task_id"] not in pa["task_ids"]:
                pa["task_ids"].append(record["task_id"])
            for chave in _COST_METRICS:
                if chave == "replans" and not admit_replans(pa, record):
                    continue
                v = record.get(chave)
                if isinstance(v, bool):
                    v = 1.0 if v else 0.0
                if isinstance(v, (int, float)):
                    acc = pa["metrics"].setdefault(chave, {"sum": 0.0, "n": 0})
                    acc["sum"] += float(v)
                    acc["n"] += 1
            agora = time.time() if now is None else now
            pa["last_at"] = agora
            # instante do DESFECHO, não da observação: é o que permite recusar
            # reter uma policy com base em evidência velha
            ts = record.get("ts")
            pa["latest_outcome_ts"] = max(float(ts) if isinstance(ts, (int, float)) else agora,
                                          float(pa.get("latest_outcome_ts", 0.0)))
            return dict(p)

    def record_unverifiable(self, pid: str, record: dict, *,
                            now: Optional[float] = None) -> dict:
        """Desfecho NO SCOPE da policy que a verificação não conseguiu
        suportar.

        M30.1, achado na demonstração do ciclo: uma policy que faz a
        verificação deixar de acontecer produz registos inelegíveis, que o
        monitor descartava — e depois via-se saudável nos poucos que
        sobravam. Contar aqui é o que impede uma policy de melhorar as suas
        próprias métricas apagando a amostra."""
        with self._transaction():
            p = self.policies.get(pid)
            if p is None:
                raise PolicyError(f"policy inexistente: {pid}")
            pa = p.get("post_activation") or {}
            pa.setdefault("n", 0)
            pa.setdefault("successes", 0)
            pa.setdefault("task_ids", [])
            pa.setdefault("metrics", {})
            pa["unverifiable"] = int(pa.get("unverifiable", 0) or 0) + 1
            p["post_activation"] = pa
            agora = time.time() if now is None else now
            pa["last_at"] = agora
            ts = record.get("ts")
            pa["latest_outcome_ts"] = max(float(ts) if isinstance(ts, (int, float)) else agora,
                                          float(pa.get("latest_outcome_ts", 0.0)))
            return dict(p)


def store_for(config) -> PolicyStore:
    return PolicyStore(config.decision_policy_path)


# ---------------------------------------------------------------------------
# GERAÇÃO DE CANDIDATOS
# ---------------------------------------------------------------------------
def _profile(store, project_id, *, filters, config):
    return aggregate(store, project_id, filters=filters, config=config,
                     eligible=eligible_for_optimization, metrics=_COST_METRICS)


def propose(memory_store, project_id: str, *, dimension: str, context: dict,
            config, store: Optional["PolicyStore"] = None,
            now: Optional[float] = None) -> Optional[PolicyCandidate]:
    """Gera uma candidata para uma dimensão num contexto, a partir dos
    desfechos VERIFICADOS que já existem.

    Devolve None quando não há nada a propor — que é o caso normal e deve
    continuar a ser. Propor sem evidência é o começo de todo o falso
    aprendizado."""
    if dimension not in DIMENSION:
        raise AuthorityError(f"dimensão {dimension!r} fora da superfície optimizável")
    agora = time.time() if now is None else now
    campo = _RECORD_FIELD[dimension]
    perfis = {}
    for valor in _DOMAIN[dimension]:
        perfis[valor] = _profile(memory_store, project_id,
                                 filters={**context, campo: valor}, config=config)
    utilidades = {v: utility(p) for v, p in perfis.items()}
    # champion = o comportamento EM USO: a policy activa se houver uma, senão
    # o baseline declarado do sistema. Nunca "o que parece melhor" — isso é
    # o que o challenger tem de provar.
    activa = active_choice(store, dimension, context) if store is not None else None
    champion = activa["choice"] if activa else _BASELINE[dimension]
    challengers = [v for v in _DOMAIN[dimension] if v != champion]
    if not challengers or not perfis[champion]["n"]:
        return None
    challenger = max(challengers, key=lambda v: perfis[v]["n"])
    if not perfis[challenger]["n"]:
        return None
    validate_candidate(dimension, context, champion, challenger)
    comparacao = compare(utilidades[challenger], utilidades[champion])
    if comparacao["winner"] != "CHALLENGER":
        return None
    apoio = sorted(set(perfis[challenger]["task_ids"]))
    return PolicyCandidate(
        policy_id=policy_id(dimension, context, challenger), dimension=dimension,
        context=dict(context), champion_choice=champion, challenger_choice=challenger,
        champion_profile=perfis[champion], challenger_profile=perfis[challenger],
        champion_utility=utilidades[champion], challenger_utility=utilidades[challenger],
        comparison=comparacao, supporting_task_ids=apoio, created_at=agora,
        reason=comparacao["reason"])


def propose_all(memory_store, project_id: str, *, contexts: list, config,
                store: Optional["PolicyStore"] = None,
                now: Optional[float] = None) -> list[PolicyCandidate]:
    """Varre dimensões x contextos. Determinística e sem chamadas de modelo:
    decidir se uma policy pode ser activada nunca precisa de um LLM."""
    out = []
    for dim in DIMENSION:
        for ctx in contexts:
            c = propose(memory_store, project_id, dimension=dim, context=ctx,
                        config=config, store=store, now=now)
            if c is not None:
                out.append(c)
    return out


# ---------------------------------------------------------------------------
# AVALIAÇÃO EM SOMBRA
# ---------------------------------------------------------------------------
def shadow_evaluate(candidate: PolicyCandidate, memory_store, project_id: str, *,
                    config, now: Optional[float] = None) -> dict:
    """Avalia o challenger contra o histórico existente, sem alterar o
    resultado de nenhuma task real.

    É contrafactual sobre desfechos JÁ observados, não uma segunda execução:
    correr duas estratégias reais só para comparar gastaria trabalho e, em
    dimensões com efeito lateral, seria perigoso. A pergunta que responde é
    "o que teria acontecido se esta escolha estivesse activa nos contextos em
    que já temos evidência verificada?"."""
    campo = _RECORD_FIELD[candidate.dimension]
    champ = _profile(memory_store, project_id,
                     filters={**candidate.context, campo: candidate.champion_choice},
                     config=config)
    chall = _profile(memory_store, project_id,
                     filters={**candidate.context, campo: candidate.challenger_choice},
                     config=config)
    u_champ, u_chall = utility(champ), utility(chall)
    resultado = {
        "champion_profile": champ, "challenger_profile": chall,
        "champion_utility": u_champ, "challenger_utility": u_chall,
        "comparison": compare(u_chall, u_champ),
        "regression": regression_check(u_chall, u_champ),
        "evaluated_at": time.time() if now is None else now,
    }
    candidate.champion_profile, candidate.challenger_profile = champ, chall
    candidate.champion_utility, candidate.challenger_utility = u_champ, u_chall
    candidate.comparison = resultado["comparison"]
    candidate.supporting_task_ids = sorted(set(chall["task_ids"]))
    return resultado


# ---------------------------------------------------------------------------
# GATE DE ACTIVAÇÃO — predicados determinísticos, nunca "é melhor"
# ---------------------------------------------------------------------------
def activation_gate(candidate: PolicyCandidate, *, store: Optional[PolicyStore] = None,
                    exploration_budget: int = _EXPLORATION_BUDGET,
                    evidence: Optional[dict] = None) -> dict:
    """Cada predicado tem nome, resultado e razão. Passa quando TODOS passam.

    Não existe um critério qualitativo "é melhor" em lado nenhum: o que
    decide é a lista abaixo, e ela é inteiramente legível.

    `evidence` é o `gate_input()` de M33 (evidência causal), e entra aqui
    como PREDICADO ANEXADO. É uma conjunção: acrescentar termos só pode
    reprovar mais. Nenhum predicado existente é lido, relaxado ou substituído
    a partir da evidência — uma experiência controlada a favor não compensa
    amostra curta, intervalo largo, regressão nem conflito de activação. O que
    ela pode fazer é impedir uma activação que de outra forma passaria."""
    champ, chall = candidate.champion_profile, candidate.challenger_profile
    u_champ, u_chall = candidate.champion_utility, candidate.challenger_utility
    verificados_champ = champ.get("successes", 0) + champ.get("failures", 0) \
        + champ.get("partial", 0)
    verificados_chall = chall.get("successes", 0) + chall.get("failures", 0) \
        + chall.get("partial", 0)
    tasks_chall = set(chall.get("task_ids") or [])
    tasks_champ = set(champ.get("task_ids") or [])
    versoes_chall = set(chall.get("policy_versions") or [])
    reg = regression_check(u_chall, u_champ)

    checks = [
        ("amostra_champion", champ.get("n", 0) >= _MIN_SAMPLES,
         f"{champ.get('n', 0)}/{_MIN_SAMPLES} desfechos elegíveis no champion"),
        ("amostra_challenger", chall.get("n", 0) >= _MIN_SAMPLES,
         f"{chall.get('n', 0)}/{_MIN_SAMPLES} desfechos elegíveis no challenger"),
        ("verificados_champion", verificados_champ >= _MIN_VERIFIED,
         f"{verificados_champ}/{_MIN_VERIFIED} verificados"),
        ("verificados_challenger", verificados_chall >= _MIN_VERIFIED,
         f"{verificados_chall}/{_MIN_VERIFIED} verificados"),
        ("intervalo_estreito", chall.get("ci_width", 1.0) <= _MAX_CI_WIDTH,
         f"IC={chall.get('ci_width', 1.0):.2f} <= {_MAX_CI_WIDTH}"),
        ("gate_estatistico", chall.get("gate") in ("SUPPORTED", "STRONG"),
         f"gate={chall.get('gate')}"),
        ("tasks_distintas", len(tasks_chall) >= _MIN_DISTINCT_TASKS,
         f"{len(tasks_chall)}/{_MIN_DISTINCT_TASKS} tasks distintas"),
        ("nao_autojustificada", bool(tasks_champ) and versoes_chall != {candidate.version}
         if candidate.version else bool(tasks_champ),
         "há observações de champion para comparar"),
        ("efeito_material", candidate.comparison.get("winner") == "CHALLENGER",
         candidate.comparison.get("reason", "sem comparação")),
        ("sem_regressao", not reg["regression"],
         f"danos={reg['damage']}" if reg["regression"] else "sem degradação material"),
        ("scope_valido", candidate.scope in SCOPE and bool(candidate.context),
         f"scope={candidate.scope}"),
        ("dominio_permitido",
         candidate.dimension in DIMENSION
         and candidate.challenger_choice in _DOMAIN.get(candidate.dimension, ()),
         f"{candidate.dimension}={candidate.challenger_choice!r}"),
        ("orcamento_exploracao",
         (store.exploration_spent if store else 0) < exploration_budget,
         f"{store.exploration_spent if store else 0}/{exploration_budget} activações gastas"),
    ]
    if store is not None:
        activas = [p for p in store.active(candidate.dimension)
                   if p["policy_id"] != candidate.policy_id
                   and _context_key(p["context"]) == _context_key(candidate.context)]
        checks.append(("sem_conflito_activo", len(activas) < _MAX_ACTIVE_PER_DIM,
                       f"{len(activas)} policy(ies) activa(s) no mesmo contexto"))
    if evidence is not None:
        # M33 §10: evidência controlada CONTRA não é "não activar por agora",
        # é um motivo registado contra esta hipótese.
        checks.append(("sem_evidencia_causal_contraria",
                       evidence.get("stance") != "AGAINST",
                       evidence.get("reason", "")))
        # M33 §5: a força informa o gate. Aqui exige-se, nunca se dispensa.
        checks.append(("evidencia_suficiente_para_o_scope",
                       bool(evidence.get("sufficient", True)),
                       f"{evidence.get('strength')} < "
                       f"{evidence.get('required_strength')} para scope "
                       f"{candidate.scope}"))

    falhados = [{"check": n, "reason": r} for n, ok, r in checks if not ok]
    return {"passed": not falhados,
            "checks": [{"check": n, "ok": bool(ok), "reason": r} for n, ok, r in checks],
            "failed": falhados,
            "reason": "; ".join(f["reason"] for f in falhados[:3]) if falhados
                      else candidate.comparison.get("reason", "todos os predicados passaram")}


# ---------------------------------------------------------------------------
# GENERALIZAÇÃO — bounded, nunca "1 sucesso local -> regra global"
# ---------------------------------------------------------------------------
def generalisation_gate(candidate: PolicyCandidate, memory_store, project_id: str, *,
                        target: str, config) -> dict:
    """Subir de EXACT para DOMAIN ou GLOBAL exige evidência ADICIONAL, não a
    mesma evidência vista com mais optimismo.

    DOMAIN pede o mesmo efeito em >=2 contextos distintos do domínio; GLOBAL
    pede >=3 domínios. A passagem é sempre de um degrau de cada vez: saltar
    EXACT->GLOBAL não é uma generalização, é uma extrapolação."""
    if target not in SCOPE:
        raise PolicyError(f"scope alvo desconhecido: {target}")
    if _SCOPE_RANK[target] <= _SCOPE_RANK[candidate.scope]:
        return {"allowed": False, "reason": "alvo não é uma generalização"}
    if _SCOPE_RANK[target] - _SCOPE_RANK[candidate.scope] > 1:
        return {"allowed": False,
                "reason": f"salto {candidate.scope}->{target} é extrapolação, não generalização"}
    campo = _RECORD_FIELD[candidate.dimension]
    if target == "DOMAIN":
        dominio = candidate.context.get("domain", "")
        if not dominio:
            return {"allowed": False, "reason": "contexto sem domínio"}
        complexidades = ("LIGHT", "MODERATE", "COMPLEX")
        consistentes = []
        for c in complexidades:
            ctx = {"domain": dominio, "complexity": c}
            champ = _profile(memory_store, project_id,
                             filters={**ctx, campo: candidate.champion_choice}, config=config)
            chall = _profile(memory_store, project_id,
                             filters={**ctx, campo: candidate.challenger_choice}, config=config)
            if champ["n"] and chall["n"] and \
                    compare(utility(chall), utility(champ))["winner"] == "CHALLENGER":
                consistentes.append(c)
        ok = len(consistentes) >= _MIN_CONTEXTS_DOMAIN
        return {"allowed": ok, "evidence": consistentes,
                "reason": f"{len(consistentes)}/{_MIN_CONTEXTS_DOMAIN} contextos consistentes"}
    # GLOBAL
    dominios = set()
    for it in memory_store.list(project_id, type="OUTCOME", limit=1000) \
            if memory_store else []:
        meta = it.get("meta") or {}
        if eligible_for_optimization(meta) and meta.get(campo) == candidate.challenger_choice:
            d = (meta.get("context") or {}).get("domain")
            if d:
                dominios.add(d)
    ok = len(dominios) >= _MIN_DOMAINS_GLOBAL
    return {"allowed": ok, "evidence": sorted(dominios),
            "reason": f"{len(dominios)}/{_MIN_DOMAINS_GLOBAL} domínios distintos"}


# ---------------------------------------------------------------------------
# EXPLORAÇÃO
# ---------------------------------------------------------------------------
def exploration_allowed(task, *, dimension: str = "") -> dict:
    """Uma task com um passo privilegiado, destrutivo ou externo nunca é
    terreno de exploração automática.

    Lê o `RiskLevel` que o PolicyEngine já atribuiu — não reclassifica risco
    nem cria uma segunda taxonomia. Sem confirmação explícita, uma operação
    irreversível não serve para testar uma hipótese."""
    riscos = {getattr(getattr(s, "risk", None), "value", "") or ""
              for s in (getattr(task, "steps", None) or [])}
    bloqueio = sorted(riscos & _NO_EXPLORATION_RISK)
    if bloqueio:
        return {"allowed": False, "reason": f"passo(s) de risco {', '.join(bloqueio)}",
                "risks": bloqueio}
    if dimension and dimension not in DIMENSION:
        return {"allowed": False, "reason": f"dimensão {dimension} fora da superfície"}
    return {"allowed": True, "reason": "sem passos irreversíveis", "risks": []}


# ---------------------------------------------------------------------------
# CICLO DE VIDA
# ---------------------------------------------------------------------------
def consider(candidate: PolicyCandidate, store: PolicyStore, memory_store,
             project_id: str, *, config, evidence: Optional[dict] = None,
             now: Optional[float] = None) -> dict:
    """Candidata -> sombra -> gate -> ACTIVE ou REJECTED. Uma passagem, todas
    as decisões registadas, nenhuma chamada de modelo.

    `propose()` devolve None quando não há nada a propor, que é o caso normal;
    passar esse None para aqui é erro do chamador e é dito como tal, em vez de
    rebentar dez linhas abaixo com um AttributeError."""
    if candidate is None:
        raise PolicyError("consider() sem candidata: propose() não encontrou nada a propor")
    sombra = shadow_evaluate(candidate, memory_store, project_id, config=config, now=now)
    candidate.status = "SHADOW"
    store.put(candidate)
    portao = activation_gate(candidate, store=store, evidence=evidence)
    candidate.gate = portao
    store.put(candidate)
    novo = "ACTIVE" if portao["passed"] else "REJECTED"
    p = store.transition(candidate.policy_id, novo, reason=portao["reason"], now=now)
    return {"policy_id": candidate.policy_id, "status": novo, "gate": portao,
            "shadow": sombra, "policy": p}


def post_activation_profile(policy: dict) -> dict:
    """Perfil pós-activação no MESMO formato que `aggregate()` devolve, para
    que `utility()` o leia sem uma segunda função de utilidade."""
    pa = policy.get("post_activation") or {}
    n = int(pa.get("n", 0) or 0)
    metricas = {k: v["sum"] / v["n"]
                for k, v in (pa.get("metrics") or {}).items() if v.get("n")}
    descartados = int(pa.get("unverifiable", 0) or 0)
    return {"n": n, "successes": int(pa.get("successes", 0) or 0),
            "success_rate": (pa.get("successes", 0) / n) if n else 0.0,
            "metrics": metricas, "skipped": descartados,
            "verifiable_rate": round(n / (n + descartados), 3) if (n + descartados) else 0.0}


MONITOR_AXES = ("correctness", "verifiable_rate", "verification_integrity",
                "verification_independence")


def regression_axes(drops: dict) -> list[tuple]:
    """Eixos em regressão material, pela ordem em que decidem.

    Público e partilhado: M31 monitoriza evoluções com EXACTAMENTE estes
    limiares. Dois conjuntos de limiares divergiriam, e a divergência
    apareceria como "a evolução foi retida mas a policy equivalente foi
    revertida" — o tipo de incoerência que é impossível de explicar depois.

    `verifiable_rate` vem primeiro dentro do eixo de verificação: quem faz a
    verificação deixar de acontecer não tem boas métricas, tem uma amostra
    apagada, e silêncio não é aprovação."""
    limites = {"correctness": _REGRESSION_DROP,
               "verifiable_rate": _MATERIAL["verification_integrity"],
               "verification_integrity": _MATERIAL["verification_integrity"],
               "verification_independence": _MATERIAL["verification_integrity"]}
    return [(eixo, drops[eixo], limites[eixo]) for eixo in MONITOR_AXES
            if drops.get(eixo, 0.0) >= limites[eixo]]


def monitor(policy: dict, store: PolicyStore, *, now: Optional[float] = None) -> dict:
    """Depois de activa, uma policy continua sob observação.

    DOIS EIXOS INDEPENDENTES, na ordem lexicográfica de `UTILITY_ORDER`:
    correcção e integridade da verificação. Os dois são avaliados sempre —
    correcção a melhorar NÃO salta o segundo eixo. Uma policy que acerta mais
    e verifica menos deixa de sobreviver: correcção não compra degradação
    epistemológica, aqui pelas mesmas razões que não a compra no gate de
    activação.

    Regressão pós-activação força ROLLBACK. Uma policy que passou o gate com
    evidência histórica e depois se porta pior no mundo real não fica activa
    porque "já tinha sido aprovada": a evidência que conta é sempre a mais
    recente."""
    if policy["status"] != "ACTIVE":
        return {"action": "NONE", "reason": f"policy em {policy['status']}"}
    pa = policy.get("post_activation") or {}
    n = int(pa.get("n", 0) or 0)
    descartados = int(pa.get("unverifiable", 0) or 0)
    if n + descartados < _MONITOR_WINDOW:
        return {"action": "OBSERVE",
                "reason": f"{n + descartados}/{_MONITOR_WINDOW} desfechos pós-activação"}
    # AUTO-REFORÇO: seis desfechos da mesma task não são seis observações.
    tasks = len(pa.get("task_ids") or [])
    if tasks < _MONITOR_MIN_TASKS:
        return {"action": "OBSERVE",
                "reason": f"amostra dominada por {tasks} task(s) distinta(s), "
                          f"mínimo {_MONITOR_MIN_TASKS}"}
    # EVIDÊNCIA VELHA NÃO RETÉM: o mais recente que se observou já não diz
    # nada sobre o estado actual, e o silêncio não confirma uma policy.
    agora = time.time() if now is None else now
    ultimo = float(pa.get("latest_outcome_ts", 0.0) or 0.0)
    if ultimo and (agora - ultimo) > _OUTCOME_TTL:
        return {"action": "STALE", "age_days": round((agora - ultimo) / 86400.0, 1),
                "reason": "desfecho mais recente fora do TTL: não sustenta retenção"}

    perfil = post_activation_profile(policy)
    observado = utility(perfil)
    prometido = policy["challenger_utility"]
    # taxa de desfechos que a verificação conseguiu suportar, prometida pela
    # amostra pré-activação e observada depois
    observado["verifiable_rate"] = perfil["verifiable_rate"]
    prometida_verificavel = float(
        (policy.get("challenger_profile") or {}).get("verifiable_rate", 1.0) or 0.0)
    quedas = {
        "correctness": prometido.get("correctness", 0.0) - observado["correctness"],
        "verification_integrity": prometido.get("verification_integrity", 0.0)
                                  - observado["verification_integrity"],
        "verification_independence": prometido.get("verification_independence", 0.0)
                                     - observado["verification_independence"],
        "verifiable_rate": prometida_verificavel - observado["verifiable_rate"],
    }
    base = {"observed": {k: observado[k] for k in
                         ("correctness", "verification_integrity",
                          "verification_independence", "verification_coverage",
                          "verifiable_rate")},
            "expected": {**{k: round(prometido.get(k, 0.0), 3) for k in
                            ("correctness", "verification_integrity",
                             "verification_independence")},
                         "verifiable_rate": round(prometida_verificavel, 3)},
            "drops": {k: round(v, 3) for k, v in quedas.items()}}

    danos = regression_axes(quedas)
    if danos:
        eixo, queda, limite = danos[0]      # ordem lexicográfica: o primeiro manda
        razao = (f"regressão pós-activação em {eixo}: "
                 f"{base['observed'][eixo]:.2f} observado vs "
                 f"{base['expected'][eixo]:.2f} esperado (queda {queda:.2f} >= {limite})")
        store.transition(policy["policy_id"], "ROLLED_BACK", reason=razao, now=now)
        return {"action": "ROLLED_BACK", "decided_by": eixo, "drop": round(queda, 3),
                "damage": [d[0] for d in danos], "reason": razao, **base}
    return {"action": "RETAIN", "reason": f"{n} desfechos em {tasks} tasks, "
                                          f"correcção {observado['correctness']:.2f}, "
                                          f"integridade {observado['verification_integrity']:.2f}",
            **base}


def rollback(policy_id_: str, store: PolicyStore, *, reason: str,
             now: Optional[float] = None) -> dict:
    """Reversão explícita. O histórico fica; a policy deixa de decidir."""
    return store.transition(policy_id_, "ROLLED_BACK", reason=reason, now=now)


# ---------------------------------------------------------------------------
# CONSUMO — o que o Adaptive Planner consulta
# ---------------------------------------------------------------------------
def active_choice(store: Optional[PolicyStore], dimension: str, context: dict) -> Optional[dict]:
    """A recomendação activa para esta dimensão neste contexto, ou None.

    Devolve uma RECOMENDAÇÃO, nunca uma ordem: quem decide continua a ser
    `decide_strategy()`, e o que ela produzir continua sujeito a PolicyEngine,
    Broker e ToolSpec. O valor devolvido é sempre do domínio permitido —
    verificado aqui outra vez, porque um ficheiro de estado corrompido não
    pode tornar-se um caminho para injectar uma escolha inválida."""
    if store is None or dimension not in DIMENSION:
        return None
    melhor = None
    for p in store.active(dimension):
        if p["challenger_choice"] not in _DOMAIN[dimension]:
            continue        # estado corrompido: ignorado, nunca aplicado
        if not _context_matches(p, context):
            continue
        # scope mais específico vence: uma regra de domínio não sobrepõe uma
        # regra do contexto exacto onde a evidência foi observada
        if melhor is None or _SCOPE_RANK[p["scope"]] < _SCOPE_RANK[melhor["scope"]]:
            melhor = p
    if melhor is None:
        return None
    return {"dimension": dimension, "choice": melhor["challenger_choice"],
            "baseline": melhor["champion_choice"], "policy_id": melhor["policy_id"],
            "version": melhor["version"], "scope": melhor["scope"],
            "n": melhor["challenger_profile"].get("n", 0),
            "reason": melhor["reason"]}


def _context_matches(policy: dict, context: dict) -> bool:
    if policy["scope"] == "GLOBAL":
        return True
    alvo = policy["context"]
    if policy["scope"] == "DOMAIN":
        return alvo.get("domain") == context.get("domain")
    return all(context.get(k) == v for k, v in alvo.items())


def consult(store: Optional[PolicyStore], task, *, context: dict) -> dict:
    """Todas as recomendações activas aplicáveis a esta task.

    Não aplica nada: devolve o que existe, com a evidência por trás, para que
    o planeador decida e para que a decisão seja explicável depois."""
    if store is None:
        return {}
    permitido = exploration_allowed(task)
    out = {}
    for dim in DIMENSION:
        rec = active_choice(store, dim, context)
        if rec is None:
            continue
        rec["applied"] = permitido["allowed"]
        if not permitido["allowed"]:
            rec["blocked_reason"] = permitido["reason"]
        out[dim] = rec
    return out


def observe_outcome(store: Optional[PolicyStore], record: dict, *,
                    now: Optional[float] = None) -> list[dict]:
    """Encaminha um desfecho verificado para as policies que o influenciaram,
    e corre a monitorização. Desfechos não elegíveis são ignorados: uma
    policy nunca é confirmada nem derrubada por evidência que não conta."""
    if store is None:
        return []
    elegivel = eligible_for_optimization(record)
    accoes = []
    contexto = record.get("context") or {}
    for p in store.active():
        # M30.1 — CONTAMINAÇÃO ENTRE SCOPES: um desfecho de RESEARCH não
        # confirma nem derruba uma policy de CODING. `active_choice()` já
        # respeitava o scope ao APLICAR; ao OBSERVAR não respeitava, e uma
        # policy era julgada por tasks onde nunca decidiu nada.
        if not _context_matches(p, contexto):
            continue
        if p["version"] and p["version"] <= int(record.get("policy_version", 0) or 0):
            # elegível alimenta as métricas; inelegível conta como desfecho
            # que a verificação não suportou. Nunca o contrário: um desfecho
            # por verificar não confirma nem reforça nada.
            actualizada = (store.record_observation(p["policy_id"], record, now=now)
                           if elegivel
                           else store.record_unverifiable(p["policy_id"], record, now=now))
            accoes.append({"policy_id": p["policy_id"],
                           **monitor(actualizada, store, now=now)})
    return accoes


# ---------------------------------------------------------------------------
# OBSERVABILIDADE
# ---------------------------------------------------------------------------
def explain(store: Optional[PolicyStore], policy_id_: str) -> dict:
    """Porque é que esta policy está activa, com que evidência, desde quando,
    em que scope, e o que aconteceu depois. Estruturado, a partir do estado
    real — nunca prosa gerada por um modelo."""
    p = store.get(policy_id_) if store else None
    if p is None:
        return {"policy_id": policy_id_, "known": False}
    return {
        "policy_id": policy_id_, "known": True, "status": p["status"],
        "dimension": p["dimension"], "context": p["context"], "scope": p["scope"],
        "baseline": p["champion_choice"], "choice": p["challenger_choice"],
        "version": p["version"], "activated_at": p["activated_at"],
        "supporting_outcomes": len(p["supporting_task_ids"]),
        "supporting_task_ids": p["supporting_task_ids"][:12],
        "champion": p["champion_utility"], "challenger": p["challenger_utility"],
        "comparison": p["comparison"],
        "gate": [c for c in (p.get("gate") or {}).get("checks", [])],
        "post_activation": p.get("post_activation") or {},
        # M30.1: o que as observações pós-activação DÃO, não só o que contam.
        # Sem isto, responder "porque é que está retida?" obrigava a refazer
        # a aritmética à mão a partir das somas.
        "post_activation_utility": utility(post_activation_profile(p)),
        "history": p["history"], "reason": p["reason"],
    }


def summary(store: Optional[PolicyStore]) -> dict:
    if store is None:
        return {"policies": 0, "active": 0}
    todas = store.list()
    por_estado: dict[str, int] = {}
    for p in todas:
        por_estado[p["status"]] = por_estado.get(p["status"], 0) + 1
    return {"policies": len(todas), "version": store.version,
            "exploration_spent": store.exploration_spent,
            "exploration_budget": _EXPLORATION_BUDGET,
            "by_status": por_estado,
            "active": [{"policy_id": p["policy_id"], "dimension": p["dimension"],
                        "choice": p["challenger_choice"], "scope": p["scope"],
                        "version": p["version"]} for p in store.active()]}

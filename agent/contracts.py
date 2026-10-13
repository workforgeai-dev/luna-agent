"""Contratos estáveis, serializáveis e auditáveis do backend `ai agent`.

Adaptado do núcleo portável do workbench fase4b (contracts.py/autoplanner.py),
mas reescrito para a plataforma geral: sem OSINT, sem Tails, stdlib-only.
"""
from __future__ import annotations

import copy
import hashlib
import json
import re
import time
import uuid
from dataclasses import dataclass, field, asdict
from enum import Enum
from typing import Any, Optional

# id de task/artefacto seguro para compor caminhos: sem barras, sem '.'/'..', sem
# absolutos. Bloqueia `task_id` malicioso (ex.: "/etc/x" ou "../../y") vindo da CLI.
_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")


def valid_task_id(task_id: str) -> str:
    if not isinstance(task_id, str) or not _ID_RE.match(task_id):
        raise ValueError(f"id inválido (não pode compor um caminho): {task_id!r}")
    return task_id


def is_valid_task_id(task_id: str) -> bool:
    return isinstance(task_id, str) and bool(_ID_RE.match(task_id))


# Tecto do comprimento do pedido (2026-10-13), verificado ANTES de qualquer
# parsing: à entrada (`TaskManager.create`, CLI, watch) e no `AgentRuntime.run`
# (task construída à mão ou checkpoint antigo). O pedido é lido por centenas de
# regexes, e várias são O(n²) em sequências longas sem espaços: sem tecto, 20 KB
# de «X.X.…» trancavam a task. Com 8192 caracteres o pior caso medido é ~1,4 s
# (experiments/recursos-2026-10-13/bench_pedido.py). Os pedidos guardados têm no
# máximo 265 caracteres (p99 237), e 8192 é ~2,5k tokens, dentro do prompt do
# modelo local (32k de contexto, prompts de 3–5k). Conteúdo maior vai num
# ficheiro do workspace que o pedido refere. Excedido: erro explícito, a task
# nunca é criada (ou fecha FAILED no runtime), nunca uma conclusão.
MAX_REQUEST_CHARS = 8192


class RequestTooLarge(ValueError):
    pass


def check_request_size(request: str) -> None:
    if len(request or "") > MAX_REQUEST_CHARS:
        raise RequestTooLarge(
            f"pedido com {len(request)} caracteres excede o máximo de {MAX_REQUEST_CHARS}: "
            f"guarda o conteúdo num ficheiro do workspace e refere-o no pedido")


# ---------------------------------------------------------------------------
# Enums
# ---------------------------------------------------------------------------
class TaskState(str, Enum):
    QUEUED = "QUEUED"
    PLANNING = "PLANNING"
    RUNNING = "RUNNING"
    WAITING_CONFIRMATION = "WAITING_CONFIRMATION"
    PAUSED = "PAUSED"                              # suspensa por pedido; retomável
    VALIDATING = "VALIDATING"
    COMPLETED = "COMPLETED"
    # M35: a execução acabou, mas o objectivo NÃO ficou provado. Não é sucesso
    # e não é fracasso — é ausência de prova, e tem de ser dizível. Sem este
    # estado, um critério que a verificação não consegue provar só podia sair
    # como COMPLETED (falso sucesso, medido 3 vezes em 3 no piloto M35) ou como
    # FAILED (fracasso inventado). INCOMPLETE nunca é sinónimo de FAILED: quem
    # aprende, promove skills ou conta amostras trata-o como "não conclusivo",
    # e é por isso que os consumidores que testam `== COMPLETED` ou
    # `in (COMPLETED, FAILED)` o excluem naturalmente.
    INCOMPLETE = "INCOMPLETE"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"

    @property
    def terminal(self) -> bool:
        return self in (TaskState.COMPLETED, TaskState.INCOMPLETE,
                        TaskState.FAILED, TaskState.CANCELLED)


class RiskLevel(str, Enum):
    READ_ONLY = "READ_ONLY"      # não altera nada (ler, listar, procurar)
    SAFE_WRITE = "SAFE_WRITE"    # escreve dentro do projeto, não destrutivo
    PRIVILEGED = "PRIVILEGED"    # sudo / root / serviços de sistema
    DESTRUCTIVE = "DESTRUCTIVE"  # apaga/sobrescreve, irreversível
    EXTERNAL = "EXTERNAL"        # rede/exfil: envia dados para fora

    @property
    def rank(self) -> int:
        return {"READ_ONLY": 0, "SAFE_WRITE": 1, "PRIVILEGED": 2,
                "DESTRUCTIVE": 3, "EXTERNAL": 3}[self.value]


class Decision(str, Enum):
    ALLOW = "ALLOW"
    CONFIRM = "CONFIRM"
    DENY = "DENY"


class StepStatus(str, Enum):
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    DONE = "DONE"
    FAILED = "FAILED"
    SKIPPED = "SKIPPED"
    BLOCKED = "BLOCKED"   # negado por policy


class Autonomy(str, Enum):
    # read-only encadeia; passos locais não-destrutivos correm; intrusivo confirma
    STANDARD = "standard"
    # pede confirmação antes de QUALQUER passo com efeito
    CAUTIOUS = "cautious"
    # corre tudo sem parar (opt-in explícito por tarefa; alto risco)
    AUTONOMOUS = "autonomous"


# ---------------------------------------------------------------------------
# Passo do plano
# ---------------------------------------------------------------------------
@dataclass
class Step:
    n: int
    description: str
    tool: Optional[str] = None
    args: dict[str, Any] = field(default_factory=dict)
    status: StepStatus = StepStatus.PENDING
    risk: Optional[RiskLevel] = None
    decision: Optional[Decision] = None
    reason: str = ""
    ok: Optional[bool] = None
    output: str = ""
    error: str = ""
    # Código de saída do processo, quando o passo executou mesmo um processo
    # (só `run` o produz hoje, via o canal estruturado). None significa "não
    # houve processo" ou "não se sabe" — nunca 0, que significa sucesso. É o
    # que distingue um `pytest` vermelho (rc=1, resultado de validação) de um
    # `pytest` que nem chegou a correr (rc=2/4/5), indistinguíveis por stderr.
    exit_code: Optional[int] = None
    # O passo chegou a ser despachado para uma tool? `False` SÓ nos três sítios
    # que rejeitam um nome de tool inexistente ANTES de executar (runtime.py:1622,
    # team.py:423/1087) — efeito ZERO garantido. Nenhuma tool real lhe toca, por
    # isso é o único sinal estrutural fiável de "nunca correu"; `exit_code` não
    # serve (fica `None` por desenho em toda a família de tools que não é `run`).
    attempted: bool = True
    started_at: Optional[float] = None
    finished_at: Optional[float] = None
    # missão M18: resultado de simulação (agent/simulation.py::SimulationResult
    # .to_dict()) e bookkeeping de transação — vazios ({}) para qualquer passo
    # não simulado/não transacional, nunca um campo obrigatório novo.
    simulation: dict[str, Any] = field(default_factory=dict)
    transaction: dict[str, Any] = field(default_factory=dict)
    # missão M36.3a: veredicto sobre um passo que ficou persistido em RUNNING
    # (o processo morreu entre o write-ahead e o registo do resultado).
    # {"inflight": True, "effect": APPLIED|NOT_APPLIED|PARTIAL|UNKNOWN,
    #  "detail": str, "verified_by": str} — vazio ({}) para todos os outros
    # passos, nunca um campo obrigatório novo. É o único sítio onde fica
    # escrito que o efeito é indeterminado: o status é FAILED (terminal e
    # nunca sucesso) e não distingue "falhou" de "não se sabe".
    recovery: dict[str, Any] = field(default_factory=dict)
    # B2: folha da hierarquia a que este passo pertence, resolvida pelo
    # runtime a partir do item do plano que o executor declarou (`step`) e do
    # mapa determinístico linha->nó gravado por hierarchy.plan_lines(). Vazio
    # = não atribuível (sem hierarquia, sem item declarado, ou mapa que não
    # corresponde ao plano visto) — nunca adivinhado.
    node_id: str = ""

    def to_dict(self) -> dict:
        d = asdict(self)
        for k in ("status", "risk", "decision"):
            v = getattr(self, k)
            d[k] = v.value if isinstance(v, Enum) else v
        return d


# ---------------------------------------------------------------------------
# Task — a unidade de trabalho do agente
# ---------------------------------------------------------------------------
@dataclass
class Task:
    request: str
    working_directory: str
    project: str = ""
    workspace_id: str = ""                     # workspace do projeto (== project por omissão)
    title: str = ""                            # título curto legível (derivado do request)
    mode: str = "agent"                       # agent | chat | code | osint (rota de origem)
    autonomy: Autonomy = Autonomy.STANDARD
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    status: TaskState = TaskState.QUEUED
    plan: list[str] = field(default_factory=list)
    steps: list[Step] = field(default_factory=list)
    current_step: int = 0                      # nº de passos já materializados (checkpoint)
    agents: list[str] = field(default_factory=list)
    model: str = ""
    tools: list[str] = field(default_factory=list)
    mcp: list[str] = field(default_factory=list)
    context: dict[str, Any] = field(default_factory=dict)
    artifacts: list[str] = field(default_factory=list)      # legado: caminhos escritos
    artifact_ids: list[str] = field(default_factory=list)   # ids de Artifact (índice separado)
    events: list[dict] = field(default_factory=list)
    result: str = ""
    errors: list[str] = field(default_factory=list)
    error_records: list[dict] = field(default_factory=list)  # erros estruturados {kind,message,step}
    pending_confirmation: Optional[dict] = None              # acção suspensa + fingerprint p/ staleness
    validation: Optional[dict] = None
    created_at: float = field(default_factory=time.time)
    started_at: Optional[float] = None
    updated_at: Optional[float] = None
    finished_at: Optional[float] = None

    def record_error(self, kind: str, message: str, step: Optional[int] = None) -> None:
        """Modelo de erro estruturado: tool|model|policy|validation|infrastructure."""
        self.error_records.append({"kind": kind, "message": message[:500],
                                   "step": step, "ts": round(time.time(), 3)})
        self.errors.append(f"[{kind}] {message[:200]}")

    def worker_lost(self) -> bool:
        """W5: a execução foi interrompida pela morte do worker e o seu
        desfecho é DESCONHECIDO. O marcador estruturado é
        `context['execution_outcome']`; tasks anteriores só têm o registo de
        erro `infrastructure` que começa por `worker_lost:`."""
        ctx = self.context if isinstance(self.context, dict) else {}
        eo = ctx.get("execution_outcome")
        if isinstance(eo, dict) and eo.get("cause") == "worker_lost":
            return True
        return any(isinstance(r, dict) and r.get("kind") == "infrastructure"
                   and str(r.get("message", "")).startswith("worker_lost:")
                   for r in self.error_records)

    def fingerprint(self) -> str:
        payload = json.dumps({"request": self.request, "wd": self.working_directory,
                              "created": self.created_at}, sort_keys=True)
        return hashlib.sha256(payload.encode()).hexdigest()[:16]

    def to_dict(self) -> dict:
        d = asdict(self)
        d["autonomy"] = self.autonomy.value
        d["status"] = self.status.value
        d["steps"] = [s.to_dict() for s in self.steps]
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "Task":
        # W2: cópia PROFUNDA. Com `dict(d)` o `context` da task era o mesmo
        # objecto do dict do chamador, e a normalização de requisitos abaixo
        # reescrevia o estado de quem só pediu para ler.
        d = copy.deepcopy(d)
        d["autonomy"] = Autonomy(d.get("autonomy", "standard"))
        d["status"] = TaskState(d.get("status", "QUEUED"))
        steps = []
        for s in d.get("steps", []):
            s = dict(s)
            s["status"] = StepStatus(s.get("status", "PENDING"))
            if s.get("risk"):
                s["risk"] = RiskLevel(s["risk"])
            if s.get("decision"):
                s["decision"] = Decision(s["decision"])
            steps.append(Step(**s))
        d["steps"] = steps
        known = {f for f in cls.__dataclass_fields__}
        task = cls(**{k: v for k, v in d.items() if k in known})
        # M36.1: a cobertura dos requisitos declarados é recalculada à entrada,
        # contra o registo ACTUAL de vias de prova. O campo `covered` gravado
        # no checkpoint diz o que era verdade quando a task foi criada, e uma
        # task retomada ficava presa a essa fotografia nos dois sentidos:
        # registar o produtor de evidência não a desbloqueava, removê-lo não a
        # voltava a bloquear. Import deferido: executive não é dependência de
        # módulo de contracts, é o contrário.
        from .executive import refresh_requirement_coverage
        refresh_requirement_coverage(task.context)
        return task

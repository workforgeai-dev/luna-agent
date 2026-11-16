"""LUNA TEAM KERNEL (missão M8): coordena vários AGENTES LOCAIS ESPECIALIZADOS
(papéis) sobre a infraestrutura JÁ EXISTENTE — nenhuma segunda arquitectura:

  - Task/TaskManager/JobManager: uma equipa é um Task com context['team_mode']=1;
    um Job de equipa é um Job NORMAL (JobManager) cuja task tem team_mode=1 —
    reutiliza cancel/worker-identity/recovery da missão M7 sem alteração.
  - PolicyEngine/ToolSpec/registry: CADA papel passa pela MESMA policy, tool a
    tool. Multi-agent não concede permissões novas (background != elevated).
  - Broker/routing: a mesma decisão de capability/modelo/placement de sempre;
    o papel escolhe a CAPABILITY, o Broker escolhe o modelo (nunca hardcoded).
  - planner.next_action(): o MESMO loop de ferramentas, por papel, com history
    própria (independência entre papéis até publicarem um FINDING).
  - validation.validate(): a MESMA matriz de verificação determinística
    (pytest/py_compile/media checks) é a primeira preferência do Verifier.

Estado partilhado da equipa vive em context['team'] (mission/plan/agents/
messages/findings/evidence/conflicts/decisions/verification/synthesis) — não
uma base de dados paralela. Mensagens entre papéis são estruturadas
(AgentMessage) e NUNCA incluem chain-of-thought privado, só resultado +
proveniência (nada disto é escrito em LONG_TERM memory).
"""
from __future__ import annotations

import json
import re
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from . import authorization, missions
from .contracts import Decision, Step, StepStatus, Task, TaskState
from .effect_lock import effect_lock, lock_dir as effect_lock_dir
from .knowledge import redact_secrets
from .llm import LLMError
from .planner import next_action, validate_action
from .tools import ToolContext, ToolError, network_para_passo, egress_para_passo
from .validation import validate
from .verification import request_asserts

# runtime.py só importa team.py dentro de run() (lazy, quando team_mode está
# activo), nunca ao carregar o módulo — por isso este import não fecha ciclo.
from .runtime import ConfirmationDeferred

ROLES = ("PLANNER", "SPECIALIST", "RESEARCHER", "OPERATOR", "CRITIC",
         "VERIFIER", "SYNTHESIZER")

MESSAGE_TYPES = ("FINDING", "EVIDENCE", "QUESTION", "WARNING", "CONTRADICTION",
                 "REQUEST_REVIEW", "REQUEST_TOOL", "DECISION", "VALIDATION", "STATUS")

# orçamento de passos de ferramentas por papel especialista/pesquisador — a
# equipa tem de caber no max_steps da task partilhada (é o MESMO Task.steps).
_ROLE_STEP_BUDGET = 6

# orçamento da ronda de deliberação (missão M9 Fase 6) — mais curto que o
# normal: é uma resposta FOCADA a uma questão/contradição concreta, não um
# reinício do trabalho do papel.
_DELIBERATION_BUDGET = 3

# §26: FINDING/EVIDENCE levam a observação de cada passo do papel (até ~950
# chars por passo em `_hist`); com o tecto geral de 2000 os últimos passos
# de um papel de 6 passos não chegavam ao sintetizador.
_EVIDENCE_CAP = _ROLE_STEP_BUDGET * 1000

# capability (routing.py) -> papel humano-legível para o SPECIALIST
_CAP_LABEL = {"CODING": "Engenharia de Código", "DATA": "Análise de Dados",
             "CONTENT": "Media", "DOCS": "Documentos", "RESEARCH": "Investigação",
             "OPS": "Operações/DevOps", "OSINT": "OSINT", "SECURITY": "Segurança",
             "STUDY": "Estudo", "PM": "Gestão de Projecto", "VISION": "Visão",
             "GENERAL": "Generalista"}


@dataclass
class AgentMessage:
    """Comunicação estruturada entre papéis (missão M8). Nunca chain-of-thought
    privado — só resultado + proveniência necessária à equipa."""
    role: str
    message_type: str
    content: str
    agent_id: str = field(default_factory=lambda: uuid.uuid4().hex[:8])
    confidence: Optional[float] = None
    evidence_refs: list[str] = field(default_factory=list)
    ts: float = field(default_factory=time.time)

    def __post_init__(self):
        if self.message_type not in MESSAGE_TYPES:
            raise ValueError(f"message_type inválido: {self.message_type}")

    def to_dict(self) -> dict:
        cap = _EVIDENCE_CAP if self.message_type in ("FINDING", "EVIDENCE") else 2000
        return {"agent_id": self.agent_id, "role": self.role, "ts": round(self.ts, 3),
                "message_type": self.message_type, "content": redact_secrets(self.content)[:cap],
                "confidence": self.confidence, "evidence_refs": list(self.evidence_refs)}


# capabilities com verificação DETERMINÍSTICA disponível em validation.validate()
# (pytest/py_compile/media checks) — a ÚNICA justificação aceite para o VERIFIER
# entrar na equipa (missão M9 Fase 2: "6+ só com benefício mensurável", nunca
# "a equipa já é grande").
_DETERMINISTIC_CAPS = ("CODING", "DATA", "CONTENT")

# capabilities cujo trabalho é fundamentalmente evidência/investigação (RAG,
# fontes, tools de recon) — usam o papel RESEARCHER em vez de SPECIALIST. Nunca
# os dois papéis para a MESMA capability (isso era cobertura duplicada, não
# trabalho complementar: achado da auditoria M9 Fase 1, benchmark M8
# reasoning/osint a 6-7 agentes sem benefício real).
_RESEARCH_LIKE_CAPS = ("RESEARCH", "OSINT")


def decide_team(route, plan, *, force: bool = False) -> list[dict]:
    """Composição da equipa — DETERMINÍSTICA (sem LLM), a partir da MESMA Route/
    Plan que o Broker já decidiu (missão M8 §TEAM SIZE, corrigida na M9 Fase 2).
    Devolve [{"role","capability"}], sempre PLANNER primeiro e SYNTHESIZER
    último.

    `force=True` (missão M9 Fase 10, `--team`/`team_force`): pede uma equipa
    "a sério" mesmo quando o pedido cairia no ramo trivial — nunca colapsa
    para 3 papéis; útil para debug/teste da colaboração num pedido qualquer.
    AUTO (`force=False`, omissão desde a Fase 9) deixa o routing decidir.

    Regra: mínimo 2 agentes para uma task real; 2-3 NORMAL; 3-5 COMPLEX (>=2
    capabilities OU DEEP); VERIFIER só entra quando ALGUMA capability da
    equipa (não só a primária) tem verificação determinística disponível —
    nunca só porque a equipa já atingiu um certo tamanho (esse era o bug: o
    tamanho é CONSEQUÊNCIA da complexidade, não justificação por si só).

    Pedidos TRIVIAIS (missão M9 Fase 11 — "olá", "quanto é 20*30?": nenhum
    sinal de domínio detectado pelo routing, FAST) colapsam para 3 papéis
    leves (PLANNER + SPECIALIST + SYNTHESIZER, sem CRITIC/VERIFIER) — nunca
    para 2 sem SPECIALIST: "route.matched vazio" só significa que nenhuma
    palavra-chave de domínio bateu, NÃO significa "não precisa de tools" —
    um pedido como "lê ficheiro.txt e diz-me X" também cai em GENERAL/[] mas
    exige o loop de ferramentas do SPECIALIST para ler o ficheiro; sem ele o
    SYNTHESIZER (só LLM, sem tools) responderia às cegas a partir do texto da
    missão — alucinação por construção (achado real do benchmark M9 Fase 7:
    o pedido "documents" caiu neste ramo e o par PLANNER+SYNTHESIZER errou
    porque nunca leu o ficheiro). Team-first não é maximum-agents-always,
    mas também nunca é "menos trabalho do que o pedido precisa"."""
    caps = list(dict.fromkeys(route.capabilities or ["GENERAL"]))   # ordem preservada, sem duplicados
    if not force and plan.mode == "FAST" and route.intent == "GENERAL" and not route.matched:
        return [{"role": "PLANNER", "capability": caps[0]},
                {"role": "SPECIALIST", "capability": caps[0]},
                {"role": "SYNTHESIZER", "capability": caps[0]}]
    complex_ = plan.mode == "DEEP" or len(caps) >= 2
    team = [{"role": "PLANNER", "capability": caps[0]}]
    for cap in caps[:3]:                       # nunca mais de 3 papéis de execução distintos
        role = "RESEARCHER" if cap in _RESEARCH_LIKE_CAPS else "SPECIALIST"
        team.append({"role": role, "capability": cap})
    team.append({"role": "CRITIC", "capability": caps[0]})
    deterministic_cap = next((c for c in caps if c in _DETERMINISTIC_CAPS), "")
    if complex_ and deterministic_cap:
        team.append({"role": "VERIFIER", "capability": deterministic_cap})
    team.append({"role": "SYNTHESIZER", "capability": caps[0]})
    if len(team) < 2:                          # invariante: nunca menos de 2 para uma task real
        team.append({"role": "CRITIC", "capability": caps[0]})
    return team


# -- TEAM WORTH IT? (missão M9 Fase 8) --------------------------------------
# ranking determinístico dos veredictos de validation.validate() — MESMA escala
# usada em _round_verifier() para confidence, reutilizada aqui para computar um
# "verification_gain" comparável entre single-agent e equipa.
_VERDICT_RANK = {"PASS": 1.0, "EXECUTED": 0.6, "PARTIAL": 0.3, "FAIL": 0.0, "": 0.0}


def team_worth_it(*, quality_gain: float, verification_gain: float, completeness_gain: float,
                   latency_penalty_s: float, resource_cost: float = 0.0) -> dict:
    """Decisão determinística "TEAM WORTH IT?" (missão M9 Fase 8) — nunca
    assume que mais agentes = melhor; só compara ganho medido contra custo
    medido. Fórmula simples e DELIBERADAMENTE explícita (não escondida):

        benefit = quality_gain + verification_gain + completeness_gain
        cost    = (latency_penalty_s / 10.0) + resource_cost
        worth_it = benefit > cost

    Cada `*_gain` é uma diferença (equipa - single-agent) numa escala [-1, 1]
    (ex.: correctness 0/1, verdict rank 0-1, completeness 0-1) — quem chama
    calcula os deltas a partir de execuções reais (ver
    `team_worth_it_from_runs`), nunca este função a inventar números.
    `resource_cost` é tipicamente `team_size - 1` (agentes extra face a
    single-agent) — proxy directo do custo de RAM/CPU/model-load adicional,
    não medido aqui porque esta função é pura/sem I/O."""
    benefit = quality_gain + verification_gain + completeness_gain
    cost = (latency_penalty_s / 10.0) + resource_cost
    return {"worth_it": benefit > cost, "benefit": round(benefit, 3), "cost": round(cost, 3),
            "quality_gain": quality_gain, "verification_gain": verification_gain,
            "completeness_gain": completeness_gain, "latency_penalty_s": latency_penalty_s,
            "resource_cost": resource_cost}


def team_worth_it_from_runs(single: dict, team: dict) -> dict:
    """Wrapper de `team_worth_it()` a partir de dois resumos de execução real
    (mesma forma que `tests/benchmark_quality.py::run_once` devolve:
    `correct`/`completeness`/`verification_verdict`/`latency_s`/`team_size`) —
    computa os deltas em vez de exigir que quem chama o faça à mão."""
    quality_gain = float(team.get("correct", False)) - float(single.get("correct", False))
    verification_gain = (_VERDICT_RANK.get(team.get("verification_verdict", ""), 0.0)
                         - _VERDICT_RANK.get(single.get("verification_verdict", ""), 0.0))
    completeness_gain = float(team.get("completeness", 0.0)) - float(single.get("completeness", 0.0))
    latency_penalty_s = float(team.get("latency_s", 0.0)) - float(single.get("latency_s", 0.0))
    resource_cost = max(0, team.get("team_size", 1) - 1)
    return team_worth_it(quality_gain=quality_gain, verification_gain=verification_gain,
                         completeness_gain=completeness_gain, latency_penalty_s=latency_penalty_s,
                         resource_cost=resource_cost)


_CRITIC_SYSTEM = (
    "És o CRÍTICO de uma equipa de agentes locais. A tua função é procurar "
    "problemas nos achados dos outros: erros, afirmações sem evidência, "
    "contradições, suposições fracas, alucinação, saída de âmbito. NÃO "
    "concordes por defeito — se não encontrares problemas reais, di-lo "
    "explicitamente em vez de inventar um.\n"
    "Responde SÓ com um array JSON de objectos "
    '{"message_type":"WARNING"|"CONTRADICTION"|"QUESTION","content":"...",'
    '"target_role":"SPECIALIST"|"RESEARCHER"|"OPERATOR"|null,"confidence":0-1}. '
    "Usa CONTRADICTION só quando dois achados se contradizem de facto (inclui "
    "os dois lados no content, e define target_role com o papel que pode "
    "resolver). Usa QUESTION quando falta evidência concreta que um papel "
    "específico poderia fornecer (define target_role) — isso pode abrir uma "
    "nova ronda de trabalho focada nesse papel, não é retórico. Array vazio "
    "[] se não houver problemas.")

_SYNTH_SYSTEM = (
    "És o SINTETIZADOR de uma equipa de agentes locais. Produz UMA resposta "
    "final coerente a partir da missão, achados, evidência, críticas e "
    "verificação — nunca concatenes respostas nem escolhas um lado de um "
    "conflito por consenso (3 concordarem não é evidência). Distingue "
    "explicitamente o que está VERIFICADO, o que é INFERIDO, e o que "
    "permanece DESCONHECIDO/insuficiente. Se um conflito não tiver evidência "
    "que o resolva, diz isso — não escondas a incerteza. Não repitas os dados "
    "brutos dos achados nem cálculos intermédios, e não numeres secções ou listas.")


def _extract_json_array(text: str) -> list:
    start = text.find("[")
    end = text.rfind("]")
    if start == -1 or end == -1 or end <= start:
        return []
    try:
        val = json.loads(text[start:end + 1])
        return val if isinstance(val, list) else []
    except json.JSONDecodeError:
        return []


class TeamCoordinator:
    """Orquestra os papéis de uma equipa DENTRO da execução de UM Task — mesmo
    registry/policy/tctx do caminho single-agent (agent/runtime.py). Chamado
    por AgentRuntime.run() quando task.context['team_mode'] está activo; o
    caminho single-agent existente permanece byte-a-byte inalterado."""

    def __init__(self, runtime, log):
        self.rt = runtime                      # AgentRuntime — reuso, não recriação
        self.log = log
        # protege o ÚNICO ledger partilhado (task.steps/task.status/store.save)
        # quando papéis independentes correm em paralelo (missão M9 Fase 4) —
        # a chamada LENTA (next_action/spec.run) fica FORA do lock, só a
        # reserva/confirmação/gravação do passo fica dentro.
        # L5: reentrante, porque uma subtarefa delegada corre a failure
        # intelligence/replan sob este lock e o replan pode passar pelo
        # gate de fallback, que o runtime serializa neste mesmo lock.
        self._lock = threading.RLock()
        # L5: sinal de controlo (cancel/pause) visto por uma subtarefa; o
        # `control()` pode consumi-lo, por isso fica guardado para as outras.
        self._stop_signal: Optional[str] = None
        # L5: scope-filho assinado por subtarefa (derivado do pai, nunca mais
        # largo) e ck de verificação de reparação M19 por subtarefa (memória).
        self._child_scopes: dict = {}
        self._repair_cks: dict = {}
        # missão M36.3a: o que o ledger PERSISTIDO já contém quando a equipa
        # arranca. Vazio numa task nova; numa retoma traz DONE/FAILED/BLOCKED/
        # SKIPPED e o veredicto dos passos em voo já reconciliados. Preenchido
        # uma única vez em `run()`, depois de `_reconcile_inflight()` — a ordem
        # é reconcile -> rebuild -> trabalho novo, nunca ao contrário.
        self._history_base: list[dict] = []

    # -- estado partilhado ----------------------------------------------------
    def _team_state(self, task: Task) -> dict:
        team = task.context.setdefault("team", {})
        team.setdefault("mission", task.request)
        team.setdefault("success_criteria", [])
        team.setdefault("plan", [])
        team.setdefault("agents", [])
        team.setdefault("assignments", {})
        team.setdefault("messages", [])
        team.setdefault("conflicts", [])
        team.setdefault("decisions", [])
        team.setdefault("verification", {})
        team.setdefault("synthesis", "")
        return team

    def _publish(self, task: Task, msg: AgentMessage) -> None:
        team = self._team_state(task)
        team["messages"].append(msg.to_dict())
        self.log.emit("team.message", role=msg.role, message_type=msg.message_type,
                      agent_id=msg.agent_id, confidence=msg.confidence)

    def _findings_text(self, task: Task, *, types=("FINDING", "EVIDENCE")) -> str:
        team = self._team_state(task)
        lines = []
        for m in team["messages"]:
            if m["message_type"] in types:
                lines.append(f"[{m['role']}] {m['content']}")
        return "\n".join(lines) or "(sem achados ainda)"

    def _role_observations(self, history: list[dict]) -> str:
        # §26: a observação de CADA passo do papel (o mesmo `_hist` que o
        # single-agent vê), não só a do último cortada a 600 — com só a última,
        # o sintetizador não via a 1.ª de duas leituras e concluía sem ela.
        # Os passos herdados de `_history_base` (retoma) não são deste papel.
        own = history[len(self._history_base):]
        return "\n".join(f"({h['tool']} {'ok' if h['ok'] else 'falhou'}) {h['summary']}" for h in own)

    def _cancelled(self, task: Task) -> bool:
        sig = self.rt.control(task.id)
        if sig == "cancel":
            task.status = TaskState.CANCELLED
            self.log.emit("task.cancelled", after_steps=len(task.steps))
            self.rt.progress("cancelled")
            self.rt.store.save(task)
            return True
        return False

    # -- papel: loop de ferramentas partilhado (reusa next_action/policy) -----
    def _run_role(self, task: Task, log, *, role: str, capability: str,
                  focus: str, history: list[dict], budget: int) -> tuple[list[dict], bool, bool]:
        """Um papel corre até `budget` passos do MESMO loop de ferramentas do
        caminho single-agent (next_action + PolicyEngine.decide + spec.run),
        contra o MESMO Task.steps partilhado — não um ledger paralelo. History
        é PRIVADA ao papel até este publicar um FINDING (independência entre
        papéis: B não vê o raciocínio de A, só o resultado final publicado).
        Devolve (history, cancelled, completed) — `completed=False` quando o
        orçamento esgotou sem o papel dizer "done" (o chamador pode publicar
        REQUEST_TOOL em vez de fingir que terminou, missão M9 Fase 3).

        Pode correr em paralelo com outros papéis independentes (missão M9
        Fase 4, `_round_workers`): a chamada LENTA (`next_action`/`spec.run`,
        I/O de LLM/tool) corre FORA do `self._lock`; só a reserva do número
        de passo, a decisão CONFIRM e a gravação em `task.steps`/`store.save`
        ficam dentro — é aí que está o ÚNICO estado mutável partilhado entre
        threads. Se outro papel já estiver `WAITING_CONFIRMATION`, este papel
        recua no início da iteração seguinte em vez de arriscar sobrepor
        `task.pending_confirmation` (só cabe UM pedido de confirmação de
        cada vez; um segundo fica para a ronda seguinte)."""
        request = f"[PAPEL: {role} — foco: {focus}] {task.request}"
        wd = Path(task.working_directory).resolve()
        completed = False
        from . import failure_intelligence as fi
        # Dois orçamentos SEPARADOS, ambos locais a este papel (auditoria de
        # M36.3b): `budget` conta trabalho deliberativo mesmo — acções de
        # ferramenta emitidas — e `planner_violations` conta contradições do
        # planeador, que não são trabalho nenhum. Antes eram o mesmo `for _ in
        # range(budget)`: uma acção vazia gastava um passo de investigação que
        # o papel nunca chegou a fazer. E o corte vinha do contador PARTILHADO
        # em task.context['failure'], pelo que o papel B era morto por
        # violações do papel A. Agora nenhum papel toca no orçamento do outro;
        # o estado continua a registar tudo, mas só para diagnóstico.
        planner_violations = 0
        max_planner_violations = fi.planner_violation_limit(self.rt.config)
        actions_emitted = 0
        while actions_emitted < budget:
            with self._lock:
                if self._cancelled(task):
                    return history, True, False
                if task.status == TaskState.WAITING_CONFIRMATION:
                    return history, False, False
                # L4.1: o MESMO orçamento cumulativo da task (a equipa corre
                # dentro de UMA task, logo partilha self.rt._budget_tracker por
                # construção — contadores cumulativos, nunca um ledger paralelo).
                # Verificado no topo da iteração, sob o lock (fold idempotente,
                # seguro entre papéis paralelos): esgotado -> nenhuma ação nova,
                # o papel desiste (completed=False) e o coordenador para.
                if self.rt._budget_tracker is not None:
                    # §23: outro papel esgotou um eixo de efeito -> este também pára
                    # (fold_and_check salta writes/network_requests)
                    if task.context.get("_budget_exhausted"):
                        return history, False, False
                    _bdim = self.rt._budget_tracker.fold_and_check(task, self.rt.llm)
                    if _bdim is not None:
                        detail = self.rt._budget_tracker.exhaustion_detail(task, self.rt.llm, _bdim)
                        if isinstance(task.context, dict):
                            task.context["_budget_exhausted"] = detail
                        log.emit("budget.exhausted", team_role=role, **detail)
                        self.rt.store.save(task)
                        return history, False, False
            action = next_action(self.rt.llm, request, task.plan, self.rt.registry,
                                 history, knowledge=self.rt._executor_context(),
                                 task_type=("security" if capability == "SECURITY" else "planning"))
            # M36.3b: MESMA porta de contrato do caminho single-agent
            # (agent/runtime.py::_execute), mesma função de validação — um
            # papel de equipa não pode ter um contrato de planeador mais
            # permissivo do que o agente sozinho. Sem Step, sem número de
            # passo, sem failure intelligence: não houve execução de nada.
            violation = validate_action(action)
            if violation is not None:
                planner_violations += 1
                with self._lock:
                    fi.record_planner_violation(task, kind=violation["kind"],
                                                reason=violation["reason"], after_steps=len(task.steps))
                    self.rt.store.save(task)
                log.emit("planner.contract_violated", kind=violation["kind"],
                         reason=violation["reason"][:200], team_role=role,
                         consecutive=planner_violations)
                history.append({"n": len(task.steps), "tool": "(planner)", "args": {}, "ok": False,
                                "summary": f"acção inválida ({violation['kind']}): "
                                           f"{violation['reason']}"[:300]})
                if planner_violations >= max_planner_violations:
                    # o papel desiste com completed=False — o coordenador
                    # publica REQUEST_TOOL em vez de fingir que terminou.
                    break
                continue
            planner_violations = 0
            with self._lock:
                fi.clear_planner_violations(task)
            if action.get("done"):
                completed = True
                # P5: `done: [n]` declara folhas de síntese, como no single-agent
                # (runtime.py::_execute); quem decide é `synthesis_ready`
                if isinstance(action["done"], list) and task.context.get("hierarchy"):
                    from . import hierarchy as hier
                    with self._lock:
                        hier.declare_synthesis(task, hier.resolve_plan_items(task, task.plan, action["done"]),
                                               after_step=len(task.steps))
                break
            actions_emitted += 1
            tool_name = action.get("tool", "")
            args = action.get("args", {}) or {}
            safe_args = self.rt._safe_args(args)
            spec = self.rt.registry.get(tool_name)
            tctx = ToolContext(wd, self.rt.config.tool_timeout, state_roots=(self.rt.config.state_root,), run_mark=task.id,
                               afirmacao=request_asserts(task.request), task_id=task.id)
            from . import simulation as sim
            # M37.3: policy e confirmação só sob `self._lock` (uma confirmação de
            # cada vez), NUNCA sob o lock do alvo: um humano a decidir não segura
            # o alvo de outro papel. `n` aqui é provisório.
            with self._lock:
                # o lock foi largado durante next_action: outro papel pode ter
                # parado a task (OUT_OF_SCOPE/OUT_OF_MISSION/CONFIRM); uma
                # aprovação aqui escreveria RUNNING por cima dessa paragem
                if task.status == TaskState.WAITING_CONFIRMATION:
                    return history, False, False
                n = len(task.steps) + 1
                step = Step(n=n, description=f"[{role}] {action.get('thought','')[:180]}",
                           tool=tool_name, args=safe_args)
                # mesma identidade de acção que o caminho single-agent: hash dos
                # args CRUS. Sem isto a aprovação de um job em modo team nunca
                # casava (`args_sha` em falta no pending) e o resume difere sempre.
                step._raw_args = args
                step.args_sha = self.rt._args_sha(args)
                # B2: a folha vem do item do plano que o papel declarou, pelo
                # mesmo mapa do single-agent. Sem isto os passos da equipa
                # ficavam sem folha e o B1 deixava a task INCOMPLETE
                folhas = []
                if task.context.get("hierarchy"):
                    from . import hierarchy as hier
                    folhas = hier.resolve_plan_items(task, task.plan, action.get("step"))
                    step.node_id = folhas[0] if folhas else ""
                if spec is None:
                    step.status = StepStatus.FAILED
                    step.ok = False
                    step.attempted = False
                    step.error = f"tool desconhecida: {tool_name}"
                    task.steps.append(step)
                    history.append(self.rt._hist(step))
                    self.rt.store.save(task)
                    continue
                decision = self.rt.policy.decide(spec, args, task.autonomy, wd, task=task)
                # L3: MESMO gate de scope do caminho single-agent. A equipa corre
                # dentro da mesma task, logo herda o mesmo scope (self.rt._scope) por
                # construção — monotonicidade garantida, nunca alargada. Fora do
                # scope: PARA (WAITING_CONFIRMATION), exige nova autorização humana.
                sg = authorization.scope_gate(self.rt._scope, decision, spec, args, wd, task)
                if sg.status == authorization.OUT_OF_SCOPE:
                    task.status = TaskState.WAITING_CONFIRMATION
                    task.current_step = n - 1
                    if isinstance(task.context, dict):
                        task.context["scope_block"] = {
                            "code": "OUT_OF_SCOPE", "n": n, "tool": tool_name,
                            "reason": sg.reason, "team_role": role}
                    log.emit("authorization.out_of_scope", n=n, tool=tool_name,
                             reason=sg.reason, team_role=role, **sg.detail)
                    self.rt.store.save(task)
                    return history, False, False
                decision = sg.decision
                # MESMO mission gate do caminho single-agent (runtime.py:1714): sem
                # isto, uma task com Mission activa que fosse para team_mode corria
                # tools fora da allow-list (§34, 2026-10-08)
                mg = missions.mission_gate(self.rt._mission, decision, spec, args)
                if mg.status == missions.OUT_OF_MISSION:
                    task.status = TaskState.WAITING_CONFIRMATION
                    task.current_step = n - 1
                    task.context["mission_block"] = {
                        "code": mg.detail.get("code", "OUT_OF_MISSION"), "n": n,
                        "tool": tool_name, "reason": mg.reason, "team_role": role}
                    log.emit("mission.out_of_mission",
                             **{**mg.detail, "n": n, "tool": tool_name, "reason": mg.reason,
                                "team_role": role})
                    self.rt.store.save(task)
                    return history, False, False
                decision = mg.decision
                # §23: portão antecipado, antes do CONFIRM: nunca pedir ao humano
                # uma acção que o budget vai recusar (o da reserva fica para corridas)
                if self.rt._budget_tracker is not None and decision.decision != Decision.DENY:
                    _edim = self.rt._budget_tracker.effect_refused(task, decision.risk, tool_name)
                    if _edim is not None:
                        detail = self.rt._budget_tracker.exhaustion_detail(task, self.rt.llm, _edim)
                        task.context["_budget_exhausted"] = detail
                        log.emit("budget.exhausted", team_role=role, tool=tool_name, **detail)
                        self.rt.store.save(task)
                        return history, False, False
                step.risk, step.decision, step.reason = decision.risk, decision.decision, decision.reason
                log.emit("tool.requested", n=n, tool=tool_name, risk=decision.risk.value,
                         decision=decision.decision.value, team_role=role)
                self.rt.progress("step", n=n, tool=tool_name, risk=decision.risk.value,
                                 decision=decision.decision.value, thought=step.description,
                                 team_role=role)
                if decision.decision == Decision.DENY:
                    step.status, step.ok = StepStatus.BLOCKED, False
                    step.error = "negado pela policy: " + decision.reason
                    task.steps.append(step); history.append(self.rt._hist(step)); self.rt.store.save(task)
                    continue
                if decision.decision == Decision.CONFIRM:
                    # MESMA semântica do caminho single-agent (_execute()): sem TTY/
                    # background, ConfirmationDeferred é apanhada AQUI (não propaga
                    # para fora do papel) — a task fica WAITING_CONFIRMATION e
                    # sobrevive; `ai job approve <id>` retoma depois (missão M7 intacta).
                    # A chamada a self.rt.confirm() bloqueia DENTRO de `self._lock` (mas
                    # fora de qualquer lock de alvo) — serializa de propósito outros
                    # papéis a pedir confirmação ao mesmo tempo (evita prompts
                    # intercalados no mesmo terminal).
                    task.status = TaskState.WAITING_CONFIRMATION
                    task.pending_confirmation = {
                        "n": n, "tool": tool_name, "args": safe_args, "risk": decision.risk.value,
                        "reason": decision.reason, "args_sha": step.args_sha,
                        "fingerprint": self.rt._confirm_fingerprint(wd, tool_name, safe_args)}
                    self.rt.store.save(task)
                    try:
                        approved = self.rt.confirm(step, decision)
                    except ConfirmationDeferred:
                        task.current_step = n - 1
                        log.emit("task.confirmation_deferred", n=n, tool=tool_name, team_role=role)
                        self.rt.store.save(task)
                        return history, False, False   # não é cancel; o chamador vê status WAITING_CONFIRMATION
                    task.pending_confirmation = None
                    task.status = TaskState.RUNNING
                    if not approved:
                        step.status, step.ok = StepStatus.SKIPPED, False
                        step.error = "não confirmado pelo utilizador"
                        task.steps.append(step); history.append(self.rt._hist(step)); self.rt.store.save(task)
                        continue
            # M37.2 (CE-1): lock do alvo ANTES de `self._lock` (ordem fixa, sem
            # deadlock) e mantido até ao commit: dois papéis no mesmo alvo nunca
            # preparam a partir do mesmo `previous_sha256`. Alvos diferentes não
            # se esperam. M37.3: só depois da aprovação.
            with effect_lock(effect_lock_dir(self.rt.config), tool_name, args, tctx):
                with self._lock:
                    # §23: writes/network_requests sob o MESMO lock da reserva: dois
                    # papéis paralelos nunca passam ambos o último lugar do eixo
                    if self.rt._budget_tracker is not None:
                        _edim = self.rt._budget_tracker.effect_refused(task, step.risk, tool_name)
                        if _edim is not None:
                            detail = self.rt._budget_tracker.exhaustion_detail(task, self.rt.llm, _edim)
                            task.context["_budget_exhausted"] = detail
                            log.emit("budget.exhausted", team_role=role, tool=tool_name, **detail)
                            self.rt.store.save(task)
                            return history, False, False
                    # outro papel pode ter gravado passos entre soltar self._lock e adquirir o alvo
                    n = step.n = len(task.steps) + 1
                    # reserva o slot ANTES de largar o lock: nenhum outro papel pode
                    # reutilizar este `n` enquanto a tool (potencialmente lenta) corre.
                    #
                    # missão M36.3a (write-ahead): reservar o slot em memória não
                    # chegava. O `store.save` só acontecia DEPOIS de `spec.run()`,
                    # por isso um SIGKILL entre o efeito e esse save deixava o
                    # ficheiro escrito e o store sem rasto nenhum do passo — nem
                    # `revalidate_before_resume()` nem o papel retomado tinham como
                    # saber que a operação existiu, e o trabalho recomeçava do zero
                    # sobre um efeito já aplicado. Mesma sequência de
                    # `AgentRuntime._execute()`: transação preparada, RUNNING,
                    # append, save, e SÓ ENTÃO largar o lock e executar.
                    #
                    # A transação vem do MESMO mecanismo de M18 que o caminho
                    # single-agent usa (nenhum formato novo): é dela que sai o
                    # `previous_content_hash` sem o qual `classify_inflight_effect()`
                    # não distingue um `write_file` que não chegou a correr de um
                    # que correu, quando o ficheiro já existia antes.
                    txn_cls = sim.classify_transaction(spec, args, tctx)
                    if txn_cls in (sim.TransactionClass.REVERSIBLE, sim.TransactionClass.COMPENSATABLE):
                        step.transaction = sim.prepare_transaction(
                            step, sim.SimulationResult(operation=tool_name), txn_cls,
                            spec=spec, args=args, ctx=tctx)
                    if folhas:
                        hier.declare_cover(task, n, folhas)   # `n` final, o da reserva
                    step.status = StepStatus.RUNNING
                    step.started_at = time.time()
                    task.steps.append(step)
                    # `save(task)` serializa a task INTEIRA a partir do objecto
                    # partilhado: os RUNNING dos outros papéis vão no mesmo
                    # snapshot, nunca são apagados por este.
                    self.rt.store.save(task)
                tctx.network = network_para_passo(spec, args, decision.risk)
                _eg = egress_para_passo(spec, args, decision.risk)
                if _eg:
                    tctx.egress_hosts, tctx.egress_ports, tctx.allow_loopback = _eg
                from . import runtime_exec as _rex
                _ahash = _rex.args_hash(args)
                _lease = _rex.issue_lease(
                    task_id=task.id, tool=tool_name,
                    network=("proxy" if _eg else ("loopback" if tctx.network else "none")),
                    privileged=bool(_eg or tctx.network), ttl=300, max_uses=64,
                    args_hash=_ahash, workspace=str(Path(tctx.working_directory).resolve()),
                    egress_hosts=tctx.egress_hosts, egress_ports=tctx.egress_ports,
                    allow_loopback=tctx.allow_loopback)
                tctx.lease_id = _lease
                tctx.args_hash = _ahash
                tctx.tool_name = tool_name
                try:
                    with _rex.lease_context(_lease, task_id=task.id, tool=tool_name):
                        ok, out, err = spec.run(args, tctx)
                except Exception as e:  # noqa: BLE001 - falha de tool nunca derruba o papel
                    ok, out, err = False, "", f"{type(e).__name__}: {e}"
                finally:
                    tctx.network = False
                    _rex.revoke_lease(_lease)
                with self._lock:
                    step.finished_at = time.time()
                    step.ok = ok
                    step.output, step.error = redact_secrets(out[:8000]), redact_secrets(err[:2000])
                    step.status = StepStatus.DONE if ok else StepStatus.FAILED
                    # o rc do processo, como em `_execute()` e no caminho paralelo:
                    # sem isto os `run` da equipa ficavam com exit_code None
                    for ev in tctx.take_structured():
                        if ev.get("kind") == "process_result":
                            step.exit_code = ev.get("returncode")
                            log.emit("tool.isolation", n=n, tool=tool_name,
                                     mechanism=ev.get("isolation"), network=ev.get("network"),
                                     probe=ev.get("probe"), limits=ev.get("limits"),
                                     team_role=role)
                        elif ev.get("kind") == "sandbox_refused":
                            log.emit("tool.sandbox_refused", n=n, tool=tool_name,
                                     reason=ev.get("reason"), network=ev.get("network"),
                                     team_role=role)
                    # M18: uma transação preparada TEM de ser fechada aqui. Sem
                    # isto, `revalidate_before_resume()` via PREPARE sem COMMIT e
                    # declarava obsoleto um passo de equipa que terminou bem.
                    if step.transaction:
                        sim.mark_committed(step, spec, args, tctx, executed_ok=ok)
                        # CE-5: mesmo evento e mesma condição de `_execute()`.
                        verification = step.transaction.get("verification") or {}
                        if ok and not verification.get("ok", True):
                            log.emit("transaction.verification_failed", n=n, tool=tool_name,
                                     detail=redact_secrets(str(verification.get("detail", "")))[:200])
                    # Mesmo registo de `_execute()`: sem o artefacto, os critérios
                    # `artifact:` ficavam INSUFFICIENT em team (opevo doc_summary)
                    if ok and tool_name == "write_file" and out:
                        path = args.get("path") or ""
                        safe_path = redact_secrets(path)
                        task.artifacts.append(safe_path)
                        if self.rt.on_artifact and path:
                            try:
                                aid = self.rt.on_artifact(path, task)
                                if aid:
                                    task.artifact_ids.append(aid)
                                    log.emit("artifact.created", artifact_id=aid, path=safe_path)
                            except Exception as e:  # noqa: BLE001 - registo de artefacto nunca derruba a task
                                log.emit("artifact.failed", path=path, error=str(e)[:200])
                    task.current_step = len(task.steps)
                    history.append(self.rt._hist(step))
                    self.rt._hierarchy_track(task, step, log)
                    self.rt.store.save(task)
            self.rt.progress("result", n=n, ok=ok, summary=(step.output or step.error)[:120],
                             team_role=role)
        return history, False, completed

    # -- rondas -----------------------------------------------------------------
    def _round_planner(self, task: Task, log, team: list[dict]) -> None:
        state = self._team_state(task)
        state["agents"] = team
        if not task.plan:
            self.rt._plan(task, log)           # reusa o planner existente (mesmo make_plan)
        state["plan"] = list(task.plan)
        state["success_criteria"] = [f"responder a: {task.request}",
                                     "toda a afirmação factual tem evidência ou é marcada INFERIDO",
                                     "conflitos sem evidência ficam DESCONHECIDO, não escondidos"]
        self._publish(task, AgentMessage(role="PLANNER", message_type="STATUS",
                     content=f"plano com {len(task.plan)} passos; equipa: "
                             f"{', '.join(m['role'] for m in team)}"))
        self.rt.progress("team_round", round="planning", status="done")

    def _round_workers(self, task: Task, log, team: list[dict]) -> bool:
        """SPECIALIST/RESEARCHER/OPERATOR: cada um com history PRIVADA (não
        contamina os outros) — publica UM FINDING no fim (independência, §M8).
        Se o orçamento esgotar sem o papel terminar, publica também um
        REQUEST_TOOL honesto (nunca finge que concluiu, missão M9 Fase 3).

        Papéis independentes correm em PARALELO (missão M9 Fase 4) via
        `ThreadPoolExecutor` DENTRO deste processo — não é um segundo
        scheduler, é o MESMO Task/worker já em execução (interactive ou
        JobManager) a usar threads para trabalho I/O-bound (chamadas LLM/
        tool). O número de threads simultâneas é limitado por
        `AgentConfig.team_parallel_workers` (RAM/CPU/UM790). Os FINDINGs só
        são publicados depois de TODOS terminarem, para preservar a
        independência (nenhum papel vê o achado de outro a meio do trabalho).

        Se um papel pedir confirmação a meio da ronda paralela, os OUTROS
        podem já ter terminado com sucesso — o achado deles é sempre
        publicado (não se perde só porque outro papel ficou pendente,
        achado real do `verifier` sobre a Fase 4). Numa retoma pós-
        -confirmação, papéis cujo papel+capability já têm um FINDING
        publicado NÃO voltam a correr — evita reexecutar tools não-
        idempotentes (scans, writes) que já tinham terminado com sucesso."""
        independent = [m for m in team if m["role"] in ("SPECIALIST", "RESEARCHER", "OPERATOR")]
        if not independent:
            return False
        state = self._team_state(task)

        def _focus_of(m):
            return _CAP_LABEL.get(m["capability"], m["capability"])

        def _already_reported(role, focus):
            prefix = f"[{focus}]"
            return any(msg["message_type"] == "FINDING" and msg["role"] == role
                      and msg["content"].startswith(prefix) for msg in state["messages"])

        pending = [m for m in independent if not _already_reported(m["role"], _focus_of(m))]
        if not pending:
            return False                       # retoma: todos os papéis independentes já reportaram
        max_workers = max(1, min(len(pending), self.rt.config.team_parallel_workers))
        results: dict[int, tuple[list[dict], bool, bool]] = {}
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            futures = {}
            for idx, member in enumerate(pending):
                cap = member["capability"]
                focus = _CAP_LABEL.get(cap, cap)
                fut = pool.submit(self._run_role, task, log, role=member["role"],
                                  capability=cap, focus=focus, history=list(self._history_base),
                                  budget=_ROLE_STEP_BUDGET)
                futures[fut] = idx
            for fut in as_completed(futures):
                idx = futures[fut]
                try:
                    results[idx] = fut.result()
                except LLMError as e:
                    # Uma falha do MODELO de um papel não é uma falha de
                    # infraestrutura local: tem de chegar ao gate do runtime e
                    # marcar a task FAILED/INCOMPLETE. Engoli-la aqui deixava a
                    # task fechar COMPLETED sem qualquer erro [model].
                    log.emit("team.role_failed", role=pending[idx]["role"],
                             error=str(e), kind=getattr(e, "kind", ""))
                    raise
                except Exception as e:  # noqa: BLE001 - falha de infraestrutura do papel nunca finge sucesso
                    # Substituir por um resultado vazio fazia o papel passar por
                    # "à espera de confirmação" e a task fechava COMPLETED sem
                    # FINDING nem erro. Propaga: o runtime marca FAILED com
                    # [infrastructure].
                    log.emit("team.role_failed", role=pending[idx]["role"], error=str(e))
                    raise
        if any(cancelled for _, cancelled, _ in results.values()):
            return True
        # publica o achado de TODOS os papéis que terminaram, mesmo que outro
        # tenha ficado WAITING_CONFIRMATION — só o papel pendente fica sem
        # FINDING (o seu REQUEST_TOOL/estado incompleto é honesto por si só).
        for idx, member in enumerate(pending):
            history, _, completed = results.get(idx, ([], False, False))
            if not history and not completed:
                continue                       # este é o papel que ficou à espera de confirmação
            focus = _CAP_LABEL.get(member["capability"], member["capability"])
            summary = self._role_observations(history) or "(sem acções de ferramenta necessárias)"
            ok_count = sum(1 for h in history if h["ok"])
            self._publish(task, AgentMessage(
                role=member["role"], message_type="FINDING",
                content=f"[{focus}] {summary}",
                confidence=0.7 if history and ok_count == len(history) else 0.4,
                evidence_refs=[f"step:{h['n']}" for h in history if h["ok"]]))
            if not completed and history:
                self._publish(task, AgentMessage(
                    role=member["role"], message_type="REQUEST_TOOL",
                    content=f"orçamento de {_ROLE_STEP_BUDGET} passos esgotado antes de concluir "
                            f"[{focus}] — pode precisar de mais passos ou de outro especialista."))
        if task.status == TaskState.WAITING_CONFIRMATION:
            return False                       # pára a ronda; run() vê o status e devolve
        self.rt.progress("team_round", round="specialists", status="done")
        return False

    def _round_critic(self, task: Task) -> None:
        findings = self._findings_text(task)
        raw = self.rt.llm.complete_resilient(
            [{"role": "system", "content": _CRITIC_SYSTEM},
             {"role": "user", "content": f"Missão: {task.request}\n\nAchados da equipa:\n{findings}"}],
            task="planning", temperature=0.2)
        for item in _extract_json_array(raw):
            mtype = item.get("message_type")
            if mtype not in ("WARNING", "CONTRADICTION", "QUESTION"):
                continue
            target = item.get("target_role") or ""
            if target not in ("SPECIALIST", "RESEARCHER", "OPERATOR"):
                target = ""
            msg = AgentMessage(role="CRITIC", message_type=mtype,
                               content=str(item.get("content", ""))[:1000],
                               confidence=item.get("confidence"),
                               evidence_refs=[f"target:{target}"] if target else [])
            self._publish(task, msg)
            if mtype == "CONTRADICTION":
                team = self._team_state(task)
                team["conflicts"].append({"id": msg.agent_id, "claim": msg.content,
                                          "status": "OPEN", "resolution": "", "target_role": target})
        self.rt.progress("team_round", round="critic", status="done")

    # -- deliberação (missão M9 Fase 6): nova ronda quando o Critic levanta uma
    # QUESTION/CONTRADICTION accionável — nunca resolve por votação; bounded a
    # UMA ronda extra e a 2 alvos, para não crescer sem limite.
    def _round_deliberation(self, task: Task, log, team: list[dict]) -> bool:
        team_state = self._team_state(task)
        targets: list[tuple[str, str]] = []
        for m in team_state["messages"]:
            if m["message_type"] != "QUESTION":
                continue
            role = next((r.split(":", 1)[1] for r in m["evidence_refs"] if r.startswith("target:")), "")
            if role:
                targets.append((role, m["content"]))
        for c in team_state["conflicts"]:
            if c["status"] == "OPEN" and c.get("target_role"):
                targets.append((c["target_role"], c["claim"]))
        if not targets:
            self.rt.progress("team_round", round="deliberation", status="skipped")
            return False
        targets = targets[:2]                      # latência previsível: no máx. 2 alvos por ronda
        self._publish(task, AgentMessage(
            role="COORDINATOR", message_type="REQUEST_REVIEW",
            content=f"a pedir revisão adicional a {len(targets)} papel(éis) com base em "
                    "questões/conflitos em aberto da ronda de crítica"))
        if isinstance(task.context, dict) and "executive" in task.context:
            from .executive import record_replan
            record_replan(task, reason=f"deliberação: {len(targets)} papel(éis) reabertos")
        from .adaptive_planner import record_plan_version
        record_plan_version(task, trigger="team-deliberation",
                            reason=f"{len(targets)} papel(éis) reabertos por questão/conflito")
        cap_by_role = {m["role"]: m["capability"] for m in team
                      if m["role"] in ("SPECIALIST", "RESEARCHER", "OPERATOR")}
        targets = [(role, question) for role, question in targets if cap_by_role.get(role)]
        if not targets:
            self.rt.progress("team_round", round="deliberation", status="skipped")
            return False
        # os alvos são independentes entre si (papéis distintos ou perguntas
        # distintas) — corre em paralelo pela MESMA razão da Fase 4.
        results: list[tuple[list[dict], bool, bool]] = [None] * len(targets)
        with ThreadPoolExecutor(max_workers=len(targets)) as pool:
            futures = {}
            for idx, (role, question) in enumerate(targets):
                fut = pool.submit(self._run_role, task, log, role=role, capability=cap_by_role[role],
                                  focus=f"responde a esta questão da revisão: {question}",
                                  history=list(self._history_base), budget=_DELIBERATION_BUDGET)
                futures[fut] = idx
            for fut in as_completed(futures):
                idx = futures[fut]
                try:
                    results[idx] = fut.result()
                except LLMError as e:
                    log.emit("team.role_failed", role=targets[idx][0],
                             error=str(e), kind=getattr(e, "kind", ""))
                    raise
                except Exception as e:  # noqa: BLE001
                    log.emit("team.role_failed", role=targets[idx][0], error=str(e))
                    raise
        if any(cancelled for _, cancelled, _ in results):
            return True
        # publica a EVIDENCE de todos os alvos que terminaram, mesmo que outro
        # tenha ficado WAITING_CONFIRMATION — mesma razão do _round_workers.
        for (role, question), (history, _, completed) in zip(targets, results):
            if not history and not completed:
                continue                       # este é o alvo que ficou à espera de confirmação
            summary = self._role_observations(history) or "(sem nova evidência obtida)"
            self._publish(task, AgentMessage(
                role=role, message_type="EVIDENCE",
                content=f"[ronda 2 — em resposta a: {question[:120]}] {summary}",
                confidence=0.6 if history else 0.3,
                evidence_refs=[f"step:{h['n']}" for h in history if h["ok"]]))
        if task.status == TaskState.WAITING_CONFIRMATION:
            return False
        self.rt.progress("team_round", round="deliberation", status="done")
        return False

    def _round_verifier(self, task: Task, log) -> None:
        team = self._team_state(task)
        has_verifier = any(m["role"] == "VERIFIER" for m in team["agents"])
        if not has_verifier:
            self.rt.progress("team_round", round="verification", status="skipped")
            return
        # preferência determinística > verificação de fonte > modelo independente
        # (missão M8): validate() JÁ é a matriz de verificação existente — reusada,
        # não reimplementada.
        from . import runtime_exec as _rex
        _lease = _rex.issue_lease(task_id=task.id, tool="validation",
                                  network="none", privileged=False, ttl=300, max_uses=64)
        try:
            with _rex.lease_context(_lease, task_id=task.id, tool="validation"):
                v = validate(task, Path(task.working_directory).resolve())
        finally:
            _rex.revoke_lease(_lease)
        team["verification"] = v.to_dict()
        self._publish(task, AgentMessage(
            role="VERIFIER", message_type="VALIDATION",
            content=f"verificação determinística: {v.verdict} "
                    f"({len(v.checks)} check(s); {'; '.join(v.limitations) or 'sem limitações'})",
            confidence={"PASS": 0.95, "EXECUTED": 0.6, "PARTIAL": 0.3, "FAIL": 0.1}.get(v.verdict, 0.3)))
        if v.checks:
            # EVIDENCE distinta da VALIDATION: os checks concretos (nome+ok/fail),
            # não só o veredicto agregado — dá ao Critic/Synthesizer algo citável.
            check_summary = "; ".join(
                f"{c.get('check','?')}={'ok' if c.get('ok') else 'fail'}" for c in v.checks[:10])
            self._publish(task, AgentMessage(
                role="VERIFIER", message_type="EVIDENCE",
                content=f"checks determinísticos: {check_summary}", confidence=0.9))
        # resolve conflitos abertos quando a verificação dá fundamento; nunca por consenso
        # (missão M8 ANTI-CONSENSUS) — cada resolução é uma DECISION auditável do
        # Coordinator, não uma mutação silenciosa do dict de conflitos.
        for c in team["conflicts"]:
            if c["status"] != "OPEN":
                continue
            if v.verdict == "PASS":
                c["status"], c["resolution"] = "RESOLVED", f"verificação determinística: {v.verdict}"
            else:
                c["status"], c["resolution"] = "UNKNOWN", "sem evidência suficiente para resolver"
            self._publish(task, AgentMessage(
                role="COORDINATOR", message_type="DECISION",
                content=f"conflito \"{c['claim'][:100]}\" -> {c['status']}: {c['resolution']}",
                confidence=0.9 if c["status"] == "RESOLVED" else 0.3))
            # missão M13 Fase 5: reusa o MESMO conflito do Team Kernel — nunca
            # um segundo evidence board — como claim epistémico explicável.
            if isinstance(task.context, dict):
                from .epistemic import claim_from_team_conflict
                claim_from_team_conflict(task, c, v.verdict)
        self.rt.progress("team_round", round="verification", status="done")

    def _round_synthesizer(self, task: Task, log) -> None:
        team = self._team_state(task)
        findings = self._findings_text(task)
        warnings = self._findings_text(task, types=("WARNING", "CONTRADICTION"))
        conflicts_txt = "\n".join(
            f"- {c['claim']} [{c['status']}] {c.get('resolution','')}" for c in team["conflicts"]) \
            or "(sem conflitos)"
        verif = team.get("verification") or {}
        user = (f"Missão: {task.request}\n\nAchados:\n{findings}\n\n"
               f"Críticas/avisos:\n{warnings}\n\nConflitos:\n{conflicts_txt}\n\n"
               f"Verificação: {verif.get('verdict', 'PARTIAL')} "
               f"({len(verif.get('checks', []))} check(s))\n\n"
               f"Resposta final (sem dados brutos nem contas intermédias):")
        result = self.rt.llm.complete_resilient(
            [{"role": "system", "content": _SYNTH_SYSTEM}, {"role": "user", "content": user}],
            task="planning", temperature=0.2)
        team["synthesis"] = result
        task.result = result
        # missão M13 Fase 3/4/5: mesma ligação do caminho single-agent
        # (runtime.py::_execute), aqui para a síntese final da equipa —
        # subject/value idênticos, gated pela mesma lista de capabilities
        # factuais, sem chamada LLM extra.
        if isinstance(task.context, dict):
            from .epistemic import register_answer_claim
            route = getattr(self.rt, "_exec_route", None)
            if route is not None:
                register_answer_claim(task, intent=route.intent, capabilities=route.capabilities,
                                      subject=task.request, value=result)
        self._publish(task, AgentMessage(role="SYNTHESIZER", message_type="DECISION",
                     content="síntese final produzida", confidence=0.8))
        self.rt.progress("team_round", round="synthesis", status="done")

    # -- entrada --------------------------------------------------------------
    def run(self, task: Task, log) -> None:
        # missão M36.3a: `runtime.run()` escolhe ENTRE `TeamCoordinator.run()` e
        # `_execute()`, nunca os dois — por isso a reconciliação de passos em voo
        # que vive no arranque de `_execute()` era inalcançável em team_mode: uma
        # equipa retomada depois de um SIGKILL recomeçava com o RUNNING antigo
        # ainda aberto no store e a task podia até fechar COMPLETED com ele lá.
        # A MESMA função é reutilizada (não há segunda implementação), e a ordem
        # é a mesma dos passos 766-767 de `_execute`: reconcile -> rebuild ->
        # trabalho novo. Ao contrário, um papel novo escreveria por cima de um
        # efeito em voo ainda por classificar.
        tctx = ToolContext(Path(task.working_directory).resolve(), self.rt.config.tool_timeout, state_roots=(self.rt.config.state_root,))
        self.rt._reconcile_inflight(task, tctx, log)
        # o history que os papéis recebem deixa de ser `[]` numa task retomada:
        # leva DONE/FAILED/BLOCKED/SKIPPED e o veredicto dos passos em voo já
        # reconciliados. Calculado UMA vez, depois do reconcile; cada papel
        # recebe uma CÓPIA (a sua history é privada até publicar um FINDING).
        self._history_base = self.rt._rebuild_history(task)
        route, plan = self.rt._exec_route, self.rt._broker_plan
        # missão M9 Fase 10: AUTO (omissão) deixa decide_team() decidir o
        # tamanho da equipa a partir do routing; FORCE (`--team`/`team_force`)
        # pede uma equipa "a sério" mesmo para pedidos triviais.
        team = decide_team(route, plan, force=bool(task.context.get("team_force")))
        log.emit("team.assembled", size=len(team), roles=[m["role"] for m in team])
        self.rt.progress("team_assembled", size=len(team), roles=[m["role"] for m in team])
        # observabilidade honesta (achado M9 Fase 1 Q9): task.agents ficava só
        # com a string pré-equipa do Broker ("FAST:LOCAL:agents=1") mesmo
        # quando a equipa real tinha 6-7 papéis — aditivo, não substitui.
        task.agents.append(f"team:{len(team)}:roles={'+'.join(m['role'] for m in team)}")
        self._round_planner(task, log, team)
        if self._cancelled(task):
            return
        if self._round_workers(task, log, team):
            return
        if task.status == TaskState.WAITING_CONFIRMATION:
            return                            # confirmação pendente: pára aqui, sobrevive (M7)
        # CRITIC só corre quando está mesmo na equipa (missão M9 Fase 11: a
        # equipa leve de pedidos triviais não tem CRITIC — correr à mesma
        # seria uma ronda de LLM inteira a criticar "(sem achados ainda)").
        if any(m["role"] == "CRITIC" for m in team):
            self._round_critic(task)
            if self._round_deliberation(task, log, team):
                return
            if task.status == TaskState.WAITING_CONFIRMATION:
                return
        self._round_verifier(task, log)
        self._round_synthesizer(task, log)

    # -- L5: delegação dinâmica (subtarefas sobre a hierarquia M28) ------------
    # A delegação é capacidade de execução do runtime, não autoridade: cada
    # subtarefa é uma folha da hierarquia JÁ existente, corre o MESMO loop de
    # ferramentas de `_run_role` (next_action -> validate_action -> policy ->
    # scope -> ToolSpec/sandbox -> effect_lock -> write-ahead) contra o MESMO
    # Task.steps, o MESMO budget cumulativo e o MESMO scope do pai. Nada aqui
    # alarga scope, renova budget, aprova human_only nem declara conclusão: o
    # fecho da task continua no gate de `verification.py`.
    def _headroom(self, task: Task) -> str:
        """Dimensão que impede um passo NOVO, contando os que já estão em voo
        (RUNNING do write-ahead de outras subtarefas). Vazio = há margem."""
        rt = self.rt
        if len(task.steps) >= rt.config.max_steps:
            return "max_steps"
        tr = rt._budget_tracker
        if tr is None:
            return ""
        from . import budget as _budget_mod
        lim = tr.budget.limits()
        if lim.get("steps") is not None and len(task.steps) >= lim["steps"]:
            return "steps"
        if lim.get("tool_executions") is not None:
            em_voo = sum(1 for s in task.steps if s.status == StepStatus.RUNNING)
            if _budget_mod._tool_executions(task) + em_voo >= lim["tool_executions"]:
                return "tool_executions"
        return ""

    def _budget_steps_remaining(self, task: Task) -> int:
        rt = self.rt
        rest = [rt.config.max_steps - len(task.steps)]
        tr = rt._budget_tracker
        if tr is not None:
            from . import budget as _budget_mod
            lim = tr.budget.limits()
            if lim.get("steps") is not None:
                rest.append(lim["steps"] - len(task.steps))
            if lim.get("tool_executions") is not None:
                em_voo = sum(1 for s in task.steps if s.status == StepStatus.RUNNING)
                rest.append(lim["tool_executions"] - _budget_mod._tool_executions(task) - em_voo)
        return max(0, min(rest))

    def _place_subtask(self, task: Task, log, sub: dict, cache: dict) -> dict:
        """L4.2 obrigatória: o modelo de uma subtarefa vem SEMPRE do placement
        (`_place_slot`, a mesma via do início/replan/fallback), nunca do pai nem
        do texto do modelo. Slot da task: a decisão já tomada em run(). Outro
        slot (subtarefa especialista): placement novo com sinais de AGORA e os
        modelos falhados nesta task excluídos. Cache por slot e por vaga."""
        import dataclasses
        from .runtime import _llm_task_for
        rt = self.rt
        slot = _llm_task_for(sub["capability"])
        if slot in cache:
            return cache[slot]
        task_slot = _llm_task_for(rt._exec_route.intent)
        if rt._placement_inputs is None or rt._broker_plan is None:
            dec = {"outcome": "UNAVAILABLE", "model": "", "reason": "placement L4.2 inactivo"}
        elif slot == task_slot:
            rp = task.context.get("resource_placement") or {}
            dec = {"outcome": rp.get("outcome", "UNAVAILABLE"), "model": rp.get("model", ""),
                   "reason": str(rp.get("reason", ""))[:300]}
        else:
            cfg_slot = "general" if slot == "planning" else slot
            failed = (task.context.get("fallback") or {}).get("failed") or {}
            plan = dataclasses.replace(rt._broker_plan, model=rt._placement_inputs[cfg_slot])
            d = rt._place_slot(task, plan, cfg_slot,
                               {m: f"failed_this_task ({k})" for m, k in failed.items()})
            rec = d.to_dict()
            rec["trigger"], rec["slot"] = "delegation", slot
            log.emit("resource.placement_decided", **rec)
            dec = {"outcome": d.outcome, "model": d.model, "reason": d.reason[:300]}
        dec["slot"] = slot
        cache[slot] = dec
        return dec

    def _model_observer(self, task: Task, sub: dict):
        """Proveniência factual do modelo por tentativa (observabilidade, nunca
        autoridade): cada chamada LLM desta thread fica em `sub["model_attempts"]`
        com o placement vigente da subtarefa e o modelo que foi no pedido. Sem
        save próprio (alargava a corrida do fallback entre subtarefas): o
        IN_FLIGHT vai no save do budget_commit antes do HTTP, a falha no do
        gate L4.4. Um worker perdido deixa-o UNKNOWN."""
        def obs(slot, model, outcome, err):
            with self._lock:
                hist = sub.setdefault("model_attempts", [])
                if outcome == "IN_FLIGHT":
                    hist.append({"attempt": len(hist) + 1, "slot": slot,
                                 "placement_model": sub["placement"].get("model", ""),
                                 "model": model, "outcome": outcome})
                    return
                rec = hist[-1]
                rec["model"] = model or rec["model"]
                rec["outcome"] = outcome
                if err is not None:
                    rec["kind"], rec["status"] = err.kind, err.status
        return obs

    def _sub_stop(self, sub: dict, status: str, stop: str = "") -> None:
        from . import delegation as dlg
        dlg.set_status(sub, status, stop=stop)

    @staticmethod
    def _subtask_scope_hint(request: str, objective: str) -> str:
        """Só as frases do pedido que nomeiam o artefacto desta folha.

        O objetivo do nó pode ser genérico; o pedido original contém o valor
        exato que o worker precisa. Passar o pedido inteiro fazia o worker
        executar trabalho dos irmãos; passar só o objetivo removia o valor.
        Esta seleção estreita mantém o mínimo suficiente.
        """
        names = re.findall(r"[A-Za-z0-9_.-]+\.[A-Za-z0-9]{1,8}", objective or "")
        if not names:
            return ""
        frases = re.split(r"(?<=[.!?])\s+", request or "")
        proprio = TeamCoordinator._own_artifact(objective, names)
        inteiro = re.compile(r"(?<![\w.-])" + re.escape(proprio) + r"(?![\w-])")
        proprias = [f.strip() for f in frases if proprio and inteiro.search(f)]
        if not proprias:
            proprias = [f.strip() for f in frases if any(n in f for n in names)]
        if not proprias:
            return ""
        # Só as frases do SEU artefacto: as ordens de criar os ficheiros dos
        # irmãos ficam de fora (live-1, sub-t4). A folha agregadora (palavra-chave
        # ou vários ficheiros no objetivo) recebe todas as frases do seu artefacto,
        # que já citam os nomes a referir; uma folha normal só a primeira.
        agrega = (any(x in (objective or "").lower() for x in ("summary", "agreg", "resumo"))
                  or len(set(names)) > 1)
        return " ".join(proprias) if agrega else proprias[0]

    @staticmethod
    def _input_names(objective: str) -> set:
        """Nomes que o objetivo marca como INPUT ("com base em", "a partir de",
        "lê", "usando", ... e a lista que os continua)."""
        nome = r"([A-Za-z0-9_.-]+\.[A-Za-z0-9]{1,8})"
        artigo = r"(?:(?:o|a|os|as|the)\s+)?(?:ficheiros?\s+|file\s+)?"
        caminho = r"(?:[A-Za-z0-9_.-]+/)*"
        return {n for m in re.finditer(
            r"\b(?:com\s+base\s+(?:em|no|na|nos|nas)|basead[oa]s?\s+(?:em|no|na)"
            r"|a\s+partir\s+(?:de|do|da|dos|das)|partindo\s+de|tendo\s+em\s+conta"
            r"|consult(?:a|ar|ando)|analis(?:a|ar|ando)|abr(?:e|ir|indo)|rev(?:ê|er|endo)"
            r"|us(?:a|ar|ando)|using(?:\s+the\s+data\s+in)?|the\s+data\s+in|from|based\s+on"
            r"|com\s+o\s+(?:texto|conte[uú]do)\s+de|(?:fonte|input|inputs|origem|source)\s*:"
            r"|l[eê]r?|lendo|reading|read)\s+"
            + artigo + caminho + nome
            + r"(?:\s*(?:,|e|and)\s+(?:em\s+|de\s+)?" + artigo + caminho + nome + r")*",
            objective or "", re.IGNORECASE) for n in re.findall(nome, m.group(0))}

    @staticmethod
    def _own_artifact(objective: str, names: list[str]) -> str:
        """O ficheiro que esta folha produz, entre os que o objetivo nomeia:
        1.º o nome de agregação (summary/resumo/agreg); 2.º o único nome que
        não é marcado como INPUT; 3.º o único alvo de "em/para/into <ficheiro>"
        que não é input; senão "" (ambíguo). Nunca escolhe um nome só por ser o
        último. Heurística determinística; a propriedade de escrita é imposta
        por `_foreign_writer`, não por esta."""
        objective = objective or ""
        inputs = TeamCoordinator._input_names(objective)
        for n in names:
            if n not in inputs and any(k in n.lower() for k in ("summary", "resumo", "agreg")):
                return n
        saidas = list(dict.fromkeys(n for n in names if n not in inputs))
        if len(saidas) == 1:
            return saidas[0]
        alvos = list(dict.fromkeys(
            a for a in re.findall(r"\b(?:em|para|into)\s+([A-Za-z0-9_.-]+\.[A-Za-z0-9]{1,8})",
                                  objective) if a not in inputs))
        return alvos[0] if len(alvos) == 1 else ""

    @staticmethod
    def _own_artifacts(objective: str) -> set:
        """Basenames que esta folha reivindica. O artefacto inequívoco, ou, se
        o objetivo é ambíguo, TODOS os seus outputs (fail-closed: ambiguidade
        nunca deixa um output sem dono declarado)."""
        objective = (objective or "")[:4096]        # limita o custo dos regex
        names = re.findall(r"[A-Za-z0-9_.-]+\.[A-Za-z0-9]{1,8}", objective)
        unico = TeamCoordinator._own_artifact(objective, names)
        if unico:
            return {Path(unico).name}
        inputs = TeamCoordinator._input_names(objective)
        saidas = {Path(n).name for n in names if n not in inputs}
        # Se tudo foi lido como input ("Usa out.txt como saída", "Revê README.md"),
        # o marcador não prova que o ficheiro não é output: reivindica-os todos.
        return saidas or {Path(n).name for n in names}

    @staticmethod
    def _declared_owner(task: Task, nid: str, alvo) -> str:
        """Nó cujo artefacto declarado (`_own_artifacts` do objetivo) inclui
        `alvo`, quando não é desta folha. O dono é o declarado no plano, não o
        primeiro a chegar: um pedido com várias ordens na mesma frase mostra
        todas as ordens a todas as folhas."""
        from . import hierarchy as hier
        nos = (hier.state_if_any(task) or {}).get("nodes", {})
        meus = TeamCoordinator._own_artifacts((nos.get(nid) or {}).get("objective", ""))
        base = Path(alvo).name
        for oid, no in nos.items():
            if oid == nid or no.get("type") != "TASK":
                continue
            if base in TeamCoordinator._own_artifacts(no.get("objective", "")) and base not in meus:
                return oid
        return ""

    def _foreign_writer(self, task: Task, nid: str, spec, args: dict, tctx) -> tuple[str, str]:
        """(nó, caminho) se `args` escreve um ficheiro já escrito (ou a ser
        escrito) por OUTRA folha desta task; ("", "") caso contrário.

        Em delegação cada ficheiro tem um único escritor: o primeiro. Imposto
        pelo coordenador, não pelo texto do prompt. Chamado duas vezes, ambas
        sob `self._lock`: antes da policy (recusa barata) e imediatamente antes
        de registar o passo como RUNNING (atómico com o registo, fecha a corrida
        entre folhas paralelas). Só cobre tools com argumento `path`; escritas
        feitas por shell (`run`) não são analisáveis e ficam fora (limitação
        documentada em LUNA-2.0-FINAL-RELIABILITY-QUALIFICATION.md)."""
        if spec is None or spec.read_only or not isinstance(args.get("path"), str):
            return "", ""
        try:
            alvo = tctx.resolve(args["path"])
        except (ToolError, ValueError, OSError):
            return "", ""            # fora do sandbox/inválido: policy e tool recusam-no
        declarado = self._declared_owner(task, nid, alvo)
        if declarado:
            return declarado, str(alvo)
        for st in task.steps:
            # RUNNING/DONE, ou FAILED depois de ter corrido (pode ter deixado o ficheiro)
            ocupa = (st.status in (StepStatus.RUNNING, StepStatus.DONE)
                     or (st.status == StepStatus.FAILED and getattr(st, "attempted", False)))
            if st.node_id in ("", nid) or not ocupa:
                continue
            outro = self.rt.registry.get(st.tool)
            # args CRUS (os persistidos têm segredos redigidos e mudariam o caminho)
            p = (getattr(st, "_raw_args", None) or st.args or {}).get("path")
            if outro is None or outro.read_only or not isinstance(p, str):
                continue
            try:
                if tctx.resolve(p) == alvo:
                    return st.node_id, str(alvo)
            except (ToolError, ValueError, OSError):
                continue
        return "", ""

    def _run_subtask(self, task: Task, log, sub: dict, history: list[dict]) -> None:
        """Uma subtarefa: o loop de `_run_role` sobre a SUA folha. O estado
        final fica em `sub["status"]`; nunca COMPLETED sem a folha DONE e
        verificada por evidência (artefacto próprio), e nunca DONE por o
        worker ter desaparecido (isso é UNKNOWN, no resume)."""
        from . import delegation as dlg
        from . import failure_intelligence as fi
        from . import hierarchy as hier
        from . import simulation as sim
        from . import execution_controller as execctl
        from .llm import LLMError
        rt = self.rt
        sid, nid, slot = sub["subtask_id"], sub["node_id"], sub["slot"]
        placed = sub["placement"].get("model", "")
        hint = self._subtask_scope_hint(task.request, sub["objective"])
        request = (f"[SUBTAREFA {sid} — objectivo: {sub['objective']}] "
                   + (f"Contexto específico: {hint} " if hint else "")
                   + "Executa apenas este objetivo e termina após o teu artefacto. "
                   "Não executes trabalho de outras subtarefas e não escrevas "
                   "ficheiros mencionados no contexto que não sejam o teu artefacto.")
        wd = Path(task.working_directory).resolve()
        tctx = ToolContext(wd, rt.config.tool_timeout, state_roots=(rt.config.state_root,), run_mark=task.id,
                           afirmacao=request_asserts(task.request),
                           task_id=task.id)
        planner_violations = 0
        max_planner_violations = fi.planner_violation_limit(rt.config)
        repair = None
        actions = 0
        rt.llm.set_call_observer(self._model_observer(task, sub))
        try:
            while actions < _ROLE_STEP_BUDGET:
                with self._lock:
                    sig = self._stop_signal or rt.control(task.id)
                    if sig in ("cancel", "pause"):
                        self._stop_signal = sig
                        if sig == "cancel":
                            self._sub_stop(sub, "CANCELLED", "cancelled")
                        else:
                            self._sub_stop(sub, "PENDING", "paused")
                        return
                    if task.status != TaskState.RUNNING:
                        self._sub_stop(sub, "PENDING", f"parent_{task.status.value}")
                        return
                    if task.context.get("_budget_exhausted"):
                        self._sub_stop(sub, "INCOMPLETE", "budget_exhausted")
                        return
                    if rt._budget_tracker is not None:
                        _bdim = rt._budget_tracker.fold_and_check(task, rt.llm)
                        if _bdim is not None:
                            detail = rt._budget_tracker.exhaustion_detail(task, rt.llm, _bdim)
                            task.context["_budget_exhausted"] = detail
                            log.emit("budget.exhausted", subtask=sid, **detail)
                            rt.store.save(task)
                            self._sub_stop(sub, "INCOMPLETE", "budget_exhausted")
                            return
                    falta = self._headroom(task)
                    if falta:
                        self._sub_stop(sub, "INCOMPLETE", f"budget:{falta}")
                        return
                    no = hier.get(task, nid)
                    if no is None or no["status"] in ("FAILED", "OBSOLETE"):
                        self._sub_stop(sub, (no or {}).get("status", "OBSOLETE"), "node_closed")
                        return
                    rt._apply_subtask_placement(task, slot, placed)
                if repair is not None:
                    action, repair = repair, None
                else:
                    kw = {"task_type": slot} if slot != "planning" else {}
                    knowledge = rt._executor_context()
                    if knowledge:
                        kw["knowledge"] = knowledge
                    action = next_action(rt.llm, request, [sub["objective"]], rt.registry,
                                         history, **kw)
                violation = validate_action(action)
                if violation is not None:
                    planner_violations += 1
                    with self._lock:
                        fi.record_planner_violation(task, kind=violation["kind"],
                                                    reason=violation["reason"], after_steps=len(task.steps))
                        rt.store.save(task)
                    log.emit("planner.contract_violated", kind=violation["kind"],
                             reason=violation["reason"][:200], subtask=sid,
                             consecutive=planner_violations)
                    history.append({"n": len(task.steps), "tool": "(planner)", "args": {}, "ok": False,
                                    "summary": f"acção inválida ({violation['kind']}): "
                                               f"{violation['reason']}"[:300]})
                    if planner_violations >= max_planner_violations:
                        with self._lock:
                            self._sub_stop(sub, "INCOMPLETE", "planner_contract")
                        return
                    continue
                planner_violations = 0
                with self._lock:
                    fi.clear_planner_violations(task)
                if action.get("done"):
                    with self._lock:
                        # o texto do modelo é REPORTADO, nunca prova: só um
                        # artefacto desta subtarefa verifica a folha
                        dlg.record_reported(sub, action.get("result", ""))
                        v = hier.verify_node(task, nid, evidence=list(sub["evidence"]),
                                             verifier="delegation")
                        sub["verified"] = bool(v.get("verified"))
                        sub["verification"] = str(v.get("reason", ""))[:300]
                        st_h = hier.state_if_any(task)
                        if st_h.get("active") == nid:
                            st_h["active"] = ""
                        for fecho in hier.close_parents(task, artifact_store=self.rt._artifact_lookup(task)):
                            log.emit("hierarchy.parent_closed", node=fecho["node_id"],
                                     closed=fecho["closed"], reason=fecho["reason"][:160])
                        self._sub_stop(sub, "COMPLETED" if sub["verified"] else "INCOMPLETE",
                                       "" if sub["verified"] else "unverified")
                        rt.store.save(task)
                    return
                actions += 1
                tool_name = action.get("tool", "")
                args = action.get("args", {}) or {}
                safe_args = rt._safe_args(args)
                spec = rt.registry.get(tool_name)
                with self._lock:
                    # idem _run_role: a task pode ter parado durante next_action
                    if task.status != TaskState.RUNNING:
                        self._sub_stop(sub, "PENDING", f"parent_{task.status.value}")
                        return
                    n = len(task.steps) + 1
                    step = Step(n=n, description=f"[{sid}] {action.get('thought', '')[:180]}",
                                tool=tool_name, args=safe_args)
                    step.node_id = nid
                    step._raw_args = args
                    step.args_sha = rt._args_sha(args)
                    if spec is None:
                        step.status, step.ok = StepStatus.FAILED, False
                        step.attempted = False
                        step.error = f"tool desconhecida: {tool_name}"
                        task.steps.append(step)
                        history.append(rt._hist(step))
                        rt.store.save(task)
                        continue
                    dono, alvo = self._foreign_writer(task, nid, spec, args, tctx)
                    if dono:
                        step.status, step.ok = StepStatus.BLOCKED, False
                        step.attempted = False
                        step.error = (f"propriedade de escrita: {Path(alvo).name} pertence à folha "
                                      f"{dono}; esta folha ({nid}) não o pode reescrever")
                        log.emit("delegation.write_ownership_refused", n=n, tool=tool_name,
                                 subtask=sid, node=nid, owner=dono, path=Path(alvo).name)
                        task.steps.append(step); history.append(rt._hist(step)); rt.store.save(task)
                        continue
                    decision = rt.policy.decide(spec, args, task.autonomy, wd, task=task)
                    # scope-filho: derivado do pai, nunca mais largo (L3 monotónico)
                    sg = authorization.scope_gate(self._child_scopes.get(sid) or rt._scope,
                                                  decision, spec, args, wd, task)
                    if sg.status == authorization.OUT_OF_SCOPE:
                        task.status = TaskState.WAITING_CONFIRMATION
                        task.current_step = n - 1
                        task.context["scope_block"] = {
                            "code": "OUT_OF_SCOPE", "n": n, "tool": tool_name,
                            "reason": sg.reason, "delegation": sid}
                        log.emit("authorization.out_of_scope",
                                 **{**sg.detail, "n": n, "tool": tool_name,
                                    "reason": sg.reason, "subtask": sid})
                        self._sub_stop(sub, "OUT_OF_SCOPE", "out_of_scope")
                        rt.store.save(task)
                        return
                    decision = sg.decision
                    mg = missions.mission_gate(rt._mission, decision, spec, args)
                    if mg.status == missions.OUT_OF_MISSION:
                        task.status = TaskState.WAITING_CONFIRMATION
                        task.current_step = n - 1
                        task.context["mission_block"] = {
                            "code": mg.detail.get("code", "OUT_OF_MISSION"), "n": n,
                            "tool": tool_name, "reason": mg.reason, "delegation": sid}
                        log.emit("mission.out_of_mission",
                                 **{**mg.detail, "n": n, "tool": tool_name,
                                    "reason": mg.reason, "subtask": sid})
                        self._sub_stop(sub, "OUT_OF_MISSION", "out_of_mission")
                        rt.store.save(task)
                        return
                    decision = mg.decision
                    # §23: portão antecipado, antes do CONFIRM (o da reserva fica para corridas)
                    if rt._budget_tracker is not None and decision.decision != Decision.DENY:
                        _edim = rt._budget_tracker.effect_refused(task, decision.risk, tool_name)
                        if _edim is not None:
                            detail = rt._budget_tracker.exhaustion_detail(task, rt.llm, _edim)
                            task.context["_budget_exhausted"] = detail
                            log.emit("budget.exhausted", subtask=sid, tool=tool_name, **detail)
                            rt.store.save(task)
                            self._sub_stop(sub, "INCOMPLETE", "budget_exhausted")
                            return
                    step.risk, step.decision, step.reason = decision.risk, decision.decision, decision.reason
                    log.emit("tool.requested", n=n, tool=tool_name, risk=decision.risk.value,
                             decision=decision.decision.value, subtask=sid)
                    rt.progress("step", n=n, tool=tool_name, risk=decision.risk.value,
                                decision=decision.decision.value, thought=step.description,
                                subtask=sid)
                    if decision.decision == Decision.DENY:
                        step.status, step.ok = StepStatus.BLOCKED, False
                        step.error = "negado pela policy: " + decision.reason
                        task.steps.append(step); history.append(rt._hist(step)); rt.store.save(task)
                        continue
                    if decision.decision == Decision.CONFIRM:
                        # MESMA semântica de `_run_role`: uma confirmação de cada
                        # vez; sem TTY fica WAITING_CONFIRMATION e sobrevive
                        task.status = TaskState.WAITING_CONFIRMATION
                        task.pending_confirmation = {
                            "n": n, "tool": tool_name, "args": safe_args, "risk": decision.risk.value,
                            "reason": decision.reason, "args_sha": step.args_sha,
                            "fingerprint": rt._confirm_fingerprint(wd, tool_name, safe_args)}
                        rt.store.save(task)
                        try:
                            approved = rt.confirm(step, decision)
                        except ConfirmationDeferred:
                            task.current_step = n - 1
                            log.emit("task.confirmation_deferred", n=n, tool=tool_name, subtask=sid)
                            self._sub_stop(sub, "WAITING_CONFIRMATION", "confirmation")
                            rt.store.save(task)
                            return
                        task.pending_confirmation = None
                        task.status = TaskState.RUNNING
                        if not approved:
                            step.status, step.ok = StepStatus.SKIPPED, False
                            step.error = "não confirmado pelo utilizador"
                            task.steps.append(step); history.append(rt._hist(step)); rt.store.save(task)
                            continue
                with effect_lock(effect_lock_dir(rt.config), tool_name, args, tctx):
                    with self._lock:
                        falta = self._headroom(task)
                        if falta:
                            self._sub_stop(sub, "INCOMPLETE", f"budget:{falta}")
                            return
                        # §23: mesmo portão por acção do single-agent, sob o lock da reserva
                        _edim = (rt._budget_tracker.effect_refused(task, step.risk, tool_name)
                                 if rt._budget_tracker is not None else None)
                        if _edim is not None:
                            detail = rt._budget_tracker.exhaustion_detail(task, rt.llm, _edim)
                            task.context["_budget_exhausted"] = detail
                            log.emit("budget.exhausted", subtask=sid, tool=tool_name, **detail)
                            rt.store.save(task)
                            self._sub_stop(sub, "INCOMPLETE", "budget_exhausted")
                            return
                        dono, alvo = self._foreign_writer(task, nid, spec, args, tctx)
                        if dono:
                            step.n = len(task.steps) + 1   # o n do 1.º lock pode estar obsoleto
                            step.status, step.ok = StepStatus.BLOCKED, False
                            step.attempted = False
                            step.error = (f"propriedade de escrita: {Path(alvo).name} pertence à folha "
                                          f"{dono}; esta folha ({nid}) não o pode reescrever")
                            log.emit("delegation.write_ownership_refused", n=step.n, tool=tool_name,
                                     subtask=sid, node=nid, owner=dono, path=Path(alvo).name)
                            task.steps.append(step); history.append(rt._hist(step)); rt.store.save(task)
                            continue
                        n = step.n = len(task.steps) + 1
                        txn_cls = sim.classify_transaction(spec, args, tctx)
                        if txn_cls in (sim.TransactionClass.REVERSIBLE, sim.TransactionClass.COMPENSATABLE):
                            step.transaction = sim.prepare_transaction(
                                step, sim.SimulationResult(operation=tool_name), txn_cls,
                                spec=spec, args=args, ctx=tctx)
                        step.status = StepStatus.RUNNING
                        step.started_at = time.time()
                        task.steps.append(step)
                        rt.store.save(task)
                    tctx.network = network_para_passo(spec, args, decision.risk)
                    _eg = egress_para_passo(spec, args, decision.risk)
                    if _eg:
                        tctx.egress_hosts, tctx.egress_ports, tctx.allow_loopback = _eg
                    from . import runtime_exec as _rex
                    _ahash = _rex.args_hash(args)
                    _lease = _rex.issue_lease(
                        task_id=task.id, tool=tool_name,
                        network=("proxy" if _eg else ("loopback" if tctx.network else "none")),
                        privileged=bool(_eg or tctx.network), ttl=300, max_uses=64,
                        args_hash=_ahash, workspace=str(Path(tctx.working_directory).resolve()),
                        egress_hosts=tctx.egress_hosts, egress_ports=tctx.egress_ports,
                        allow_loopback=tctx.allow_loopback)
                    tctx.lease_id = _lease
                    tctx.args_hash = _ahash
                    tctx.tool_name = tool_name
                    try:
                        with _rex.lease_context(_lease, task_id=task.id, tool=tool_name):
                            ok, out, err = spec.run(args, tctx)
                    except Exception as e:  # noqa: BLE001 - falha de tool nunca derruba a subtarefa
                        ok, out, err = False, "", f"{type(e).__name__}: {e}"
                    finally:
                        tctx.network = False
                        _rex.revoke_lease(_lease)
                    with self._lock:
                        step.finished_at = time.time()
                        step.ok = ok
                        step.output, step.error = redact_secrets(out[:8000]), redact_secrets(err[:2000])
                        step.status = StepStatus.DONE if ok else StepStatus.FAILED
                        for ev in tctx.take_structured():
                            if ev.get("kind") == "process_result":
                                step.exit_code = ev.get("returncode")
                                log.emit("tool.isolation", n=n, tool=tool_name,
                                         mechanism=ev.get("isolation"), network=ev.get("network"),
                                         probe=ev.get("probe"), limits=ev.get("limits"),
                                         subtask=sid)
                            elif ev.get("kind") == "sandbox_refused":
                                log.emit("tool.sandbox_refused", n=n, tool=tool_name,
                                         reason=ev.get("reason"), network=ev.get("network"),
                                         subtask=sid)
                        if step.transaction:
                            sim.mark_committed(step, spec, args, tctx, executed_ok=ok)
                            verification = step.transaction.get("verification") or {}
                            if ok and not verification.get("ok", True):
                                log.emit("transaction.verification_failed", n=n, tool=tool_name,
                                         detail=redact_secrets(str(verification.get("detail", "")))[:200])
                        if not ok:
                            if err.strip():
                                task.record_error("tool", redact_secrets(f"{tool_name}: {err[:200]}"), step=n)
                            log.emit("tool.failed", n=n, tool=tool_name, subtask=sid,
                                     error=redact_secrets((err or out)[:300]))
                        else:
                            log.emit("tool.executed", n=n, tool=tool_name, bytes=len(out), subtask=sid)
                            if tool_name == "write_file" and out:
                                path = args.get("path") or ""
                                safe_path = redact_secrets(path)
                                task.artifacts.append(safe_path)
                                if rt.on_artifact and path:
                                    try:
                                        aid = rt.on_artifact(path, task)
                                        if aid:
                                            task.artifact_ids.append(aid)
                                            sub["evidence"].append(aid)
                                            log.emit("artifact.created", artifact_id=aid, path=safe_path)
                                    except Exception as e:  # noqa: BLE001 - registo de artefacto nunca derruba a task
                                        log.emit("artifact.failed", path=path, error=str(e)[:200])
                        task.current_step = len(task.steps)
                        history.append(rt._hist(step))
                        sub["executed"].append(n)
                        execctl.record_step_outcome(task, step)
                        rt._hierarchy_track(task, step, log)
                        # a reparação M19 e a sua verificação são DESTA subtarefa:
                        # repõe-se o ck dela antes de resolver e consome-se o que a
                        # failure intelligence decidir, sem passar a outra
                        fst = fi.state(task)
                        fst["pending_repair_verify_ck"] = self._repair_cks.pop(sid, None)
                        fi.resolve_pending_repair_verification(task, step)
                        if not ok:
                            hier.state(task)["active"] = nid
                            rt._on_step_failure(task, step, spec=spec, tctx=tctx, log=log)
                            hier.state(task)["active"] = ""
                            repair = fi.consume_pending_repair_action(task)
                            self._repair_cks[sid] = fst.get("pending_repair_verify_ck")
                            fst["pending_repair_verify_ck"] = None
                            if task.status == TaskState.PLANNING:
                                task.status = TaskState.RUNNING
                        rt.store.save(task)
                        summary = execctl.record_checkpoint(task)
                        log.emit("execution.checkpoint", **summary)
                        no = hier.get(task, nid)
                        if no is None or no["status"] in ("FAILED", "OBSOLETE"):
                            self._sub_stop(sub, (no or {}).get("status", "OBSOLETE"),
                                           "node_failed" if no and no["status"] == "FAILED" else "node_obsolete")
                            return
                rt.progress("result", n=n, ok=ok, summary=(step.output or step.error)[:120], subtask=sid)
            with self._lock:
                self._sub_stop(sub, "INCOMPLETE", "action_budget")
        except LLMError as e:
            with self._lock:
                if e.kind in ("budget_exhausted", "truncated"):
                    self._sub_stop(sub, "INCOMPLETE", e.kind)
                else:
                    # fallback L4.4 esgotado (ou erro não recuperável): a folha
                    # falha visivelmente; as outras subtarefas continuam
                    self._sub_stop(sub, "FAILED", f"llm:{e.kind}")
                    hier.mark_failed(task, nid, reason=f"LLM indisponível ({e.kind})")
                    log.emit("hierarchy.node_failed", node=nid, reason=f"llm:{e.kind}")
                    for fecho in hier.close_parents(task, artifact_store=self.rt._artifact_lookup(task)):
                        log.emit("hierarchy.parent_closed", node=fecho["node_id"],
                                 closed=fecho["closed"], reason=fecho["reason"][:160])
                rt.store.save(task)
        finally:
            rt.llm.set_call_observer(None)
            with self._lock:
                dlg.close_inflight(sub)

    def run_delegated(self, task: Task, log) -> None:
        """L5: executa as folhas da hierarquia como subtarefas, em vagas.
        Concorrência limitada por workers, memória e budget; uma falha não mata
        as outras; dependentes só avançam com a dependência DONE e verificada
        (`hierarchy._dep_completion`). Sem scheduler novo: um ThreadPoolExecutor
        por vaga, como `_round_workers`. O resultado é um resumo agregado; a
        conclusão é do gate de verificação, nunca deste coordenador."""
        from . import delegation as dlg
        from . import hierarchy as hier
        from .resources import read_local_resources
        rt = self.rt
        route = rt._exec_route
        caps = list(getattr(route, "capabilities", []) or [])
        task.status = TaskState.RUNNING
        tctx = ToolContext(Path(task.working_directory).resolve(), rt.config.tool_timeout, state_roots=(rt.config.state_root,))
        rt._reconcile_inflight(task, tctx, log)
        self._history_base = rt._rebuild_history(task)
        d = dlg.state_if_any(task)
        # resume: um worker que desapareceu a meio NUNCA é DONE nem volta a
        # correr às cegas; fica UNKNOWN e a folha também (bloqueia dependentes)
        for sub in d["subtasks"].values():
            dlg.close_inflight(sub)
            if sub["status"] == "RUNNING":
                dlg.set_status(sub, "UNKNOWN", stop="worker_lost")
                no = hier.get(task, sub["node_id"])
                if no is not None and no["status"] not in ("DONE", "FAILED", "OBSOLETE"):
                    no["status"] = "UNKNOWN"
                    no["reason"] = "subtarefa perdida (worker loss): efeito desconhecido"
                log.emit("delegation.unknown", subtask=sub["subtask_id"], node=sub["node_id"],
                         reason="worker_lost")
            elif sub["status"] == "WAITING_CONFIRMATION":
                dlg.set_status(sub, "PENDING", stop="")
        if hier.state_if_any(task):
            hier.state(task)["active"] = ""
        rt.store.save(task)
        # o fallback L4.4 actualiza o override partilhado do LLM e o estado da
        # task: o runtime serializa-o no lock do ledger (reentrante para a
        # failure intelligence que já o detém). A admissão L4.5 persiste via budget_commit.
        rt._ledger_lock = self._lock
        fp = getattr(rt._scope, "fingerprint", "") if rt._scope is not None else ""
        try:
            while True:
                with self._lock:
                    sig = self._stop_signal or rt.control(task.id)
                    if sig in ("cancel", "pause"):
                        self._stop_signal = sig
                        break
                    if task.status != TaskState.RUNNING or task.context.get("_budget_exhausted"):
                        break
                    if rt._budget_tracker is not None:
                        _bdim = rt._budget_tracker.fold_and_check(task, rt.llm)
                        if _bdim is not None:
                            detail = rt._budget_tracker.exhaustion_detail(task, rt.llm, _bdim)
                            task.context["_budget_exhausted"] = detail
                            log.emit("budget.exhausted", delegation=True, **detail)
                            break
                    for sub in dlg.sync(task, route_intent=route.intent, route_caps=caps,
                                        scope_fingerprint=fp):
                        log.emit("delegation.created", parent_task_id=task.id,
                                 subtask=sub["subtask_id"], node=sub["node_id"],
                                 relation=sub["relation"], capability=sub["capability"],
                                 depends_on=sub["depends_on"], budget=sub["budget"],
                                 scope_parent=(sub.get("scope") or {}).get("parent_fingerprint", ""))
                    prontos_ids = {r["node_id"] for r in hier.ready_set(task, world=rt._world_model())}
                    prontas, refs_usados = [], set()
                    for sid in d["order"]:
                        sub = d["subtasks"][sid]
                        if sub["status"] != "PENDING" or sub["node_id"] not in prontos_ids:
                            continue
                        refs = hier._mutable_refs(task, hier.get(task, sub["node_id"]))
                        if refs & refs_usados:
                            continue          # recurso mutável partilhado: vaga seguinte
                        refs_usados |= refs
                        prontas.append(sub)
                    if not prontas:
                        break
                    if len(task.steps) >= rt.config.max_steps:
                        break
                    cc = dlg.concurrency_limit(
                        rt.config, read_local_resources(working_directory=task.working_directory),
                        ready=len(prontas), budget_remaining=self._budget_steps_remaining(task))
                    vaga, cache = [], {}
                    for sub in prontas[:cc["limit"]]:
                        sid = sub["subtask_id"]
                        dec = self._place_subtask(task, log, sub, cache)
                        sub["placement"], sub["slot"] = dict(dec), dec["slot"]
                        if dec["outcome"] != "SELECTED" or not dec["model"]:
                            # modelo rejeitado pela L4.2 não é chamado
                            dlg.set_status(sub, "BLOCKED", stop="placement_unavailable")
                            log.emit("delegation.failed", subtask=sid, node=sub["node_id"],
                                     status="BLOCKED", stop="placement_unavailable")
                            continue
                        child = rt._scope.derive(child_task_id=f"{task.id}/{sid}",
                                                 key=authorization.scope_key(rt.config)) \
                            if rt._scope is not None else None
                        self._child_scopes[sid] = child
                        if child is not None:
                            sub["scope"] = {"scope_id": child.scope_id,
                                            "fingerprint": child.fingerprint,
                                            "parent_fingerprint": fp}
                        dlg.set_status(sub, "RUNNING")
                        sub["attempts"] += 1
                        hier.mark_running(task, sub["node_id"])
                        hier.state(task)["active"] = ""
                        log.emit("delegation.started", subtask=sid, node=sub["node_id"],
                                 parent_task_id=task.id,
                                 slot=sub["slot"], model=dec["model"], concurrency=cc["limit"],
                                 limited_by=cc["by"], budget=sub["budget"],
                                 scope_id=(child.scope_id if child is not None else ""),
                                 scope_fingerprint=(child.fingerprint if child is not None else ""))
                        vaga.append(sub)
                    rt.store.save(task)
                if not vaga:
                    continue          # só BLOCKED nesta vaga: recalcular prontas
                with ThreadPoolExecutor(max_workers=len(vaga)) as pool:
                    futs = {}
                    for sub in vaga:
                        meus = {st.n for st in task.steps if st.node_id == sub["node_id"]}
                        hist = [h for h in self._history_base if h.get("n") in meus]
                        futs[pool.submit(self._run_subtask, task, log, sub, hist)] = sub
                    for fut in as_completed(futs):
                        sub = futs[fut]
                        try:
                            fut.result()
                        except Exception as e:  # noqa: BLE001 - falha de infraestrutura nunca finge sucesso
                            with self._lock:
                                dlg.set_status(sub, "FAILED", stop=f"infra:{type(e).__name__}")
                                hier.mark_failed(task, sub["node_id"],
                                                 reason=f"falha de infraestrutura: {type(e).__name__}")
                                hier.close_parents(task, artifact_store=self.rt._artifact_lookup(task))
                with self._lock:
                    for sub in vaga:
                        st = sub["status"]
                        ev = {"COMPLETED": "delegation.completed", "CANCELLED": "delegation.cancelled",
                              "PENDING": None, "WAITING_CONFIRMATION": None}.get(st, "delegation.failed")
                        if ev:
                            log.emit(ev, subtask=sub["subtask_id"], node=sub["node_id"], status=st,
                                     parent_task_id=task.id,
                                     verified=sub["verified"], stop=sub["stop"],
                                     steps=len(sub["executed"]),
                                     evidence=len(sub.get("evidence") or []))
                    rt.store.save(task)
                    if all(s["status"] == "PENDING" for s in vaga):
                        break         # nenhuma subtarefa avançou: parar, nunca girar em vazio
        finally:
            rt._ledger_lock = None
        with self._lock:
            if task.context.get("_budget_exhausted") or len(task.steps) >= rt.config.max_steps:
                stop = "budget_exhausted" if task.context.get("_budget_exhausted") else "max_steps"
                for sub in d["subtasks"].values():
                    if sub["status"] == "PENDING":
                        dlg.set_status(sub, "INCOMPLETE", stop=stop)
            for c in dlg.detect_conflicts(task):
                log.emit("delegation.conflict", conflict_id=c["conflict_id"],
                         entity_ref=c["entity_ref"], subtasks=c["subtasks"])
            agg = dlg.aggregate(task)
            log.emit("delegation.aggregated", task_id=task.id, counts=agg["counts"],
                     gaps=len(agg["gaps"]), conflicts=agg["conflicts"])
            task.result = dlg.summary_text(task)
            if self._stop_signal == "cancel":
                for sub in d["subtasks"].values():
                    if sub["status"] == "PENDING":
                        dlg.set_status(sub, "CANCELLED", stop="cancelled")
                        log.emit("delegation.cancelled", subtask=sub["subtask_id"],
                                 node=sub["node_id"], status="CANCELLED", stop="cancelled")
                task.status = TaskState.CANCELLED
                log.emit("task.cancelled", after_steps=len(task.steps))
                rt.progress("cancelled")
            elif self._stop_signal == "pause" and task.status == TaskState.RUNNING:
                task.status = TaskState.PAUSED
                task.current_step = len(task.steps)
                log.emit("task.paused", after_steps=len(task.steps))
                rt.progress("paused")
            rt.store.save(task)

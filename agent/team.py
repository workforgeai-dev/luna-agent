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
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from .contracts import Decision, Step, StepStatus, Task, TaskState
from .knowledge import redact_secrets
from .planner import next_action
from .tools import ToolContext
from .validation import validate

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
        return {"agent_id": self.agent_id, "role": self.role, "ts": round(self.ts, 3),
                "message_type": self.message_type, "content": redact_secrets(self.content)[:2000],
                "confidence": self.confidence, "evidence_refs": list(self.evidence_refs)}


def decide_team(route, plan) -> list[dict]:
    """Composição da equipa — DETERMINÍSTICA (sem LLM), a partir da MESMA Route/
    Plan que o Broker já decidiu (missão M8 §TEAM SIZE). Devolve
    [{"role","capability"}], sempre PLANNER primeiro e SYNTHESIZER último.

    Regra: mínimo 2 agentes para uma task real; 2-3 NORMAL; 3-5 COMPLEX
    (>=2 capabilities OU DEEP); VERIFIER só entra quando há benefício mensurável
    (domínio com verificação determinística disponível, ou equipa >=4)."""
    caps = list(dict.fromkeys(route.capabilities or ["GENERAL"]))   # ordem preservada, sem duplicados
    complex_ = plan.mode == "DEEP" or len(caps) >= 2
    team = [{"role": "PLANNER", "capability": caps[0]}]
    for cap in caps[:3]:                       # nunca mais de 3 specialists distintos por capability
        team.append({"role": "SPECIALIST", "capability": cap})
    if "OSINT" in caps or "RESEARCH" in caps:
        team.append({"role": "RESEARCHER", "capability": "RESEARCH" if "RESEARCH" in caps else "OSINT"})
    team.append({"role": "CRITIC", "capability": caps[0]})
    has_deterministic_check = caps[0] in ("CODING", "DATA", "CONTENT")
    if complex_ and (has_deterministic_check or len(team) >= 4):
        team.append({"role": "VERIFIER", "capability": caps[0]})
    team.append({"role": "SYNTHESIZER", "capability": caps[0]})
    if len(team) < 2:                          # invariante: nunca menos de 2 para uma task real
        team.append({"role": "CRITIC", "capability": caps[0]})
    return team


_CRITIC_SYSTEM = (
    "És o CRÍTICO de uma equipa de agentes locais. A tua função é procurar "
    "problemas nos achados dos outros: erros, afirmações sem evidência, "
    "contradições, suposições fracas, alucinação, saída de âmbito. NÃO "
    "concordes por defeito — se não encontrares problemas reais, di-lo "
    "explicitamente em vez de inventar um.\n"
    "Responde SÓ com um array JSON de objectos "
    '{"message_type":"WARNING"|"CONTRADICTION","content":"...","confidence":0-1}. '
    "Usa CONTRADICTION só quando dois achados se contradizem de facto "
    "(inclui os dois lados no content). Array vazio [] se não houver problemas.")

_SYNTH_SYSTEM = (
    "És o SINTETIZADOR de uma equipa de agentes locais. Produz UMA resposta "
    "final coerente a partir da missão, achados, evidência, críticas e "
    "verificação — nunca concatenes respostas nem escolhas um lado de um "
    "conflito por consenso (3 concordarem não é evidência). Distingue "
    "explicitamente o que está VERIFICADO, o que é INFERIDO, e o que "
    "permanece DESCONHECIDO/insuficiente. Se um conflito não tiver evidência "
    "que o resolva, diz isso — não escondas a incerteza.")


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
                  focus: str, history: list[dict], budget: int) -> tuple[list[dict], bool]:
        """Um papel corre até `budget` passos do MESMO loop de ferramentas do
        caminho single-agent (next_action + PolicyEngine.decide + spec.run),
        contra o MESMO Task.steps partilhado — não um ledger paralelo. History
        é PRIVADA ao papel até este publicar um FINDING (independência entre
        papéis: B não vê o raciocínio de A, só o resultado final publicado)."""
        request = f"[PAPEL: {role} — foco: {focus}] {task.request}"
        wd = Path(task.working_directory).resolve()
        n0 = len(task.steps)
        for _ in range(budget):
            if self._cancelled(task):
                return history, True
            action = next_action(self.rt.llm, request, task.plan, self.rt.registry,
                                 history, knowledge=self.rt._executor_context(),
                                 task_type=("security" if capability == "SECURITY" else "planning"))
            if action.get("done"):
                break
            tool_name = action.get("tool", "")
            args = action.get("args", {}) or {}
            safe_args = self.rt._safe_args(args)
            spec = self.rt.registry.get(tool_name)
            n = len(task.steps) + 1
            step = Step(n=n, description=f"[{role}] {action.get('thought','')[:180]}",
                       tool=tool_name, args=safe_args)
            if spec is None:
                step.status = StepStatus.FAILED
                step.ok = False
                step.error = f"tool desconhecida: {tool_name}"
                task.steps.append(step)
                history.append(self.rt._hist(step))
                self.rt.store.save(task)
                continue
            decision = self.rt.policy.decide(spec, args, task.autonomy, wd, task=task)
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
                task.status = TaskState.WAITING_CONFIRMATION
                task.pending_confirmation = {
                    "n": n, "tool": tool_name, "args": safe_args, "risk": decision.risk.value,
                    "reason": decision.reason,
                    "fingerprint": self.rt._confirm_fingerprint(wd, tool_name, safe_args)}
                self.rt.store.save(task)
                try:
                    approved = self.rt.confirm(step, decision)
                except ConfirmationDeferred:
                    task.current_step = n - 1
                    log.emit("task.confirmation_deferred", n=n, tool=tool_name, team_role=role)
                    self.rt.store.save(task)
                    return history, False       # não é cancel; o chamador vê status WAITING_CONFIRMATION
                task.pending_confirmation = None
                task.status = TaskState.RUNNING
                if not approved:
                    step.status, step.ok = StepStatus.SKIPPED, False
                    step.error = "não confirmado pelo utilizador"
                    task.steps.append(step); history.append(self.rt._hist(step)); self.rt.store.save(task)
                    continue
            step.status = StepStatus.RUNNING
            step.started_at = time.time()
            try:
                ok, out, err = spec.run(args, ToolContext(wd, self.rt.config.tool_timeout))
            except Exception as e:  # noqa: BLE001 - falha de tool nunca derruba o papel
                ok, out, err = False, "", f"{type(e).__name__}: {e}"
            step.finished_at = time.time()
            step.ok = ok
            step.output, step.error = redact_secrets(out[:8000]), redact_secrets(err[:2000])
            step.status = StepStatus.DONE if ok else StepStatus.FAILED
            task.steps.append(step)
            task.current_step = len(task.steps)
            history.append(self.rt._hist(step))
            self.rt.store.save(task)
            self.rt.progress("result", n=n, ok=ok, summary=(step.output or step.error)[:120],
                             team_role=role)
        return history, False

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
        contamina os outros) — publica UM FINDING no fim (independência, §M8)."""
        for member in team:
            if member["role"] not in ("SPECIALIST", "RESEARCHER", "OPERATOR"):
                continue
            cap = member["capability"]
            focus = _CAP_LABEL.get(cap, cap)
            history, cancelled = self._run_role(
                task, log, role=member["role"], capability=cap, focus=focus,
                history=[], budget=_ROLE_STEP_BUDGET)
            if cancelled:
                return True
            if task.status == TaskState.WAITING_CONFIRMATION:
                return False                   # pára a ronda; run() vê o status e devolve
            summary = history[-1]["summary"][:600] if history else "(sem acções de ferramenta necessárias)"
            ok_count = sum(1 for h in history if h["ok"])
            self._publish(task, AgentMessage(
                role=member["role"], message_type="FINDING",
                content=f"[{focus}] {summary}",
                confidence=0.7 if history and ok_count == len(history) else 0.4,
                evidence_refs=[f"step:{h['n']}" for h in history if h["ok"]]))
        self.rt.progress("team_round", round="specialists", status="done")
        return False

    def _round_critic(self, task: Task) -> None:
        findings = self._findings_text(task)
        raw = self.rt.llm.complete(
            [{"role": "system", "content": _CRITIC_SYSTEM},
             {"role": "user", "content": f"Missão: {task.request}\n\nAchados da equipa:\n{findings}"}],
            task="planning", temperature=0.2)
        for item in _extract_json_array(raw):
            mtype = item.get("message_type")
            if mtype not in ("WARNING", "CONTRADICTION"):
                continue
            msg = AgentMessage(role="CRITIC", message_type=mtype,
                               content=str(item.get("content", ""))[:1000],
                               confidence=item.get("confidence"))
            self._publish(task, msg)
            if mtype == "CONTRADICTION":
                team = self._team_state(task)
                team["conflicts"].append({"id": msg.agent_id, "claim": msg.content,
                                          "status": "OPEN", "resolution": ""})
        self.rt.progress("team_round", round="critic", status="done")

    def _round_verifier(self, task: Task, log) -> None:
        team = self._team_state(task)
        has_verifier = any(m["role"] == "VERIFIER" for m in team["agents"])
        if not has_verifier:
            self.rt.progress("team_round", round="verification", status="skipped")
            return
        # preferência determinística > verificação de fonte > modelo independente
        # (missão M8): validate() JÁ é a matriz de verificação existente — reusada,
        # não reimplementada.
        v = validate(task, Path(task.working_directory).resolve())
        team["verification"] = v.to_dict()
        self._publish(task, AgentMessage(
            role="VERIFIER", message_type="VALIDATION",
            content=f"verificação determinística: {v.verdict} "
                    f"({len(v.checks)} check(s); {'; '.join(v.limitations) or 'sem limitações'})",
            confidence={"PASS": 0.95, "EXECUTED": 0.6, "PARTIAL": 0.3, "FAIL": 0.1}.get(v.verdict, 0.3)))
        # resolve conflitos abertos quando a verificação dá fundamento; nunca por consenso
        for c in team["conflicts"]:
            if c["status"] != "OPEN":
                continue
            if v.verdict == "PASS":
                c["status"], c["resolution"] = "RESOLVED", f"verificação determinística: {v.verdict}"
            else:
                c["status"], c["resolution"] = "UNKNOWN", "sem evidência suficiente para resolver"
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
               f"({len(verif.get('checks', []))} check(s))\n\nResposta final:")
        result = self.rt.llm.complete(
            [{"role": "system", "content": _SYNTH_SYSTEM}, {"role": "user", "content": user}],
            task="planning", temperature=0.2)
        team["synthesis"] = result
        task.result = result
        self._publish(task, AgentMessage(role="SYNTHESIZER", message_type="DECISION",
                     content="síntese final produzida", confidence=0.8))
        self.rt.progress("team_round", round="synthesis", status="done")

    # -- entrada --------------------------------------------------------------
    def run(self, task: Task, log) -> None:
        route, plan = self.rt._exec_route, self.rt._broker_plan
        team = decide_team(route, plan)
        log.emit("team.assembled", size=len(team), roles=[m["role"] for m in team])
        self.rt.progress("team_assembled", size=len(team), roles=[m["role"] for m in team])
        self._round_planner(task, log, team)
        if self._cancelled(task):
            return
        if self._round_workers(task, log, team):
            return
        if task.status == TaskState.WAITING_CONFIRMATION:
            return                            # confirmação pendente: pára aqui, sobrevive (M7)
        self._round_critic(task)
        self._round_verifier(task, log)
        self._round_synthesizer(task, log)

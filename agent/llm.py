"""Camada LLM: provider OpenAI-compatible (Ollama local) + seleção de modelo por
tarefa. Adaptado de fase4b/workbench/llm.py::ProviderRouter. stdlib-only.

Não é um router de intenção — é a abstração de SELEÇÃO DE MODELO: escolhe o
modelo certo (geral/coding/visão/segurança/pesado) por task-type. O router de
INTENÇÃO vive em routing.py.

Aliases por tarefa: AI_MODEL_CODING / AI_MODEL_PLANNER caem no modelo geral por
omissão — configurar um modelo diferente por tarefa é opcional, não obrigatório
("um modelo para tudo" continua válido; slots extras quando melhorar o resultado).
"""
from __future__ import annotations

import re as _re

import json
import os
import threading
import time
import urllib.request
import urllib.error
from typing import Optional

from .config import AgentConfig


class LLMError(RuntimeError):
    """`kind` classifica a falha para quem decide fallback (ex.: visão):
    missing (404: modelo inexistente), server (5xx: não carregou/crashou),
    rejected (outro 4xx: pedido incompatível), timeout, unreachable (endpoint
    em baixo), invalid (resposta sem conteúdo utilizável), resource_unavailable
    (governor não admitiu o modelo: nunca cabe ou esperou até ao timeout),
    cancelled (task cancelada enquanto esperava admissão)."""

    def __init__(self, msg: str, *, kind: str = "invalid", status: Optional[int] = None):
        super().__init__(msg)
        self.kind = kind
        self.status = status


# L4.4: as únicas falhas de modelo que o fallback trata. Tudo o resto (endpoint
# em baixo, pedido recusado, resposta inválida) é relançado sem trocar.
# resource_unavailable entra: o modelo não coube agora -> o placement escolhe
# outro (DEGRADE), que volta a passar pelo governor.
RECOVERABLE_KINDS = ("missing", "server", "timeout", "resource_unavailable")

# Slot de task -> capability do catálogo, para a cadeia de fallback LOCAL de
# complete_resilient(). Um slot sem capability conhecida não tem cadeia (só o
# modelo configurado): um task-type novo mantém EXACTAMENTE o comportamento de
# complete(), sem fallback implícito.
_TASK_CAPABILITY = {
    "planning": "GENERAL", "general": "GENERAL", "heavy": "GENERAL",
    "coding": "CODING", "security": "SECURITY", "vision": "VISION",
}


class LLM:
    # L4.5: admissão do budget L4.1 antes de CADA chamada (instalada pelo
    # runtime; None = sem budget). Uma chamada admitida conta já como
    # consumida: `_admitted` sob o lock fecha a corrida entre papéis paralelos
    # da equipa (check-then-call).
    budget_gate = None
    budget_commit = None    # L5: persiste a admissão fora do _admit_lock, antes do HTTP
    cancel_check = None     # governor: () -> bool, interrompe a espera na fila
    _admit_lock = threading.Lock()
    _admitted = 0
    _call_observer = threading.local()

    def __init__(self, config: AgentConfig):
        self.config = config
        self._admit_lock = threading.Lock()   # L4.5: por instância, nunca entre tasks
        self._overrides: dict[str, str] = {}
        # Telemetria por task (achado da auditoria §21.5). A instância do LLM é
        # partilhada entre `run()`s; o runtime chama reset_telemetry() no início
        # de cada task e emite telemetry_summary() no fim. SÓ metadados: modelo,
        # task-type, latência e contagens de tokens do campo `usage` do provider.
        # NUNCA prompts, respostas, mensagens ou segredos — a fronteira de dados
        # do EventLog mantém-se (mesma disciplina de skill.outcome/planning.outcome).
        self._telemetry: list[dict] = []
        # Trocas de modelo feitas por complete_resilient() nesta task (falha
        # transitória do modelo escolhido -> próximo LOCAL da mesma capability).
        # Só metadados (task, from, to); torna o fallback VISÍVEL na telemetria,
        # nunca silencioso — mesma disciplina do fallback de VISION.
        self._fallbacks: list[dict] = []
        # L4.4: gate de fallback do runtime (None = _placement_gate, sem sinais)
        self.fallback_gate = None
        self.fallback_failed = None
        # L5: observador de chamadas DESTA thread (proveniência do modelo por
        # subtarefa). Só metadados; nunca escolhe modelo nem toca no budget.
        self._call_observer = threading.local()

    def reset_telemetry(self) -> None:
        self._telemetry = []
        self._fallbacks = []
        self._admitted = 0

    def _record(self, task: str, model: str, t0: float, *, ok: bool,
                usage: Optional[dict]) -> None:
        rec: dict = {"task": task, "model": model,
                     "latency_ms": int((time.monotonic() - t0) * 1000), "ok": ok}
        # espera na fila do governor (já incluída em latency_ms), desta thread
        waited = getattr(self._call_observer, "gov_wait_s", 0.0)
        self._call_observer.gov_wait_s = 0.0
        if waited:
            rec["governor_wait_ms"] = int(waited * 1000)
        if isinstance(usage, dict):
            for k in ("prompt_tokens", "completion_tokens", "total_tokens"):
                v = usage.get(k)
                if isinstance(v, int):
                    rec[k] = v
        self._telemetry.append(rec)
        self._observe(task, model, "RESPONDED" if ok else "FAILED")

    def set_call_observer(self, obs) -> None:
        """L5: `obs(slot, model, outcome, err)` recebe, nesta thread, IN_FLIGHT
        (admitida, antes do HTTP), o modelo do pedido com RESPONDED/FAILED e o
        kind da falha. None desliga."""
        self._call_observer.obs = obs

    def _observe(self, task: str, model: str, outcome: str,
                 err: Optional["LLMError"] = None) -> None:
        obs = getattr(self._call_observer, "obs", None)
        if obs is not None:
            obs(task, model, outcome, err)

    def telemetry_summary(self) -> dict:
        """Agrega os registos da task corrente para um único evento. Tokens só
        entram no total quando o provider os devolve (Ollama/OpenAI-compat);
        ausência = 0, nunca inventado."""
        recs = self._telemetry
        def _sum(k: str) -> int:
            return sum(r.get(k, 0) for r in recs)
        by_model: dict[str, int] = {}
        for r in recs:
            by_model[r["model"]] = by_model.get(r["model"], 0) + 1
        return {
            "calls": len(recs),
            "errors": sum(1 for r in recs if not r["ok"]),
            "latency_ms": _sum("latency_ms"),
            "prompt_tokens": _sum("prompt_tokens"),
            # maior prompt de UMA chamada: é o que tem de caber no ctx servido (§15)
            "prompt_tokens_max": max((r.get("prompt_tokens", 0) for r in recs), default=0),
            "completion_tokens": _sum("completion_tokens"),
            "total_tokens": _sum("total_tokens"),
            "governor_wait_ms": _sum("governor_wait_ms"),
            "by_model": by_model,
            "fallbacks": len(self._fallbacks),
        }

    def set_model_overrides(self, overrides: dict[str, str]) -> None:
        """Modelo por task-type que vence o AgentConfig (fio catalog -> broker ->
        aqui). Chamado pelo runtime a cada `run()`, nunca muta `self.config` —
        assim resolve_models()/model_overrides_from_catalog() continuam a poder
        distinguir "config default" de "utilizador definiu" entre tasks."""
        self._overrides = dict(overrides)

    def model_for(self, task: str) -> str:
        if task in self._overrides:
            return self._overrides[task]
        return {
            "general": self.config.model_general,
            "planning": self.config.model_planner,
            "coding": self.config.model_coding,
            "vision": self.config.model_vision,
            "security": self.config.model_security,
            "heavy": self.config.model_heavy,
        }.get(task, self.config.model_general)

    def complete(self, messages: list[dict], task: str = "general",
                 temperature: float = 0.2, max_tokens: Optional[int] = None,
                 no_think: bool = True) -> str:
        model = self.model_for(task)
        body: dict = {
            "model": model,
            "messages": messages,
            "stream": False,
            "temperature": temperature,
        }
        if max_tokens:
            body["max_tokens"] = max_tokens
        # limite de contexto por pedido: sem isto, servidores com default alto
        # (ex.: vram-based 262k no Ollama 0.34) alocam KV cache enorme e podem
        # OOM-kilar o serviço. 8192 cobre planner/executor com folga;
        # AI_NUM_CTX permite override explícito.
        # MEDIDO (Ollama 0.35, 2026-09-29 e 2026-10-07): /v1/chat/completions
        # IGNORA options.num_ctx; o ctx servido é OLLAMA_CONTEXT_LENGTH (32768).
        # Só tem efeito noutros servidores OpenAI-compatíveis que o respeitem.
        num_ctx = int(os.environ.get("AI_NUM_CTX", "8192"))
        body["options"] = {"num_ctx": num_ctx}
        # desliga o raciocínio (qwen3.x) -> saída limpa e mais rápida no planner.
        if no_think:
            body["reasoning_effort"] = "none"
        data = json.dumps(body).encode()
        req = urllib.request.Request(
            self.config.llm_endpoint, data=data,
            headers={"Content-Type": "application/json"}, method="POST")
        from . import governor as _gov
        gov = _gov.for_config(self.config)
        t0 = time.monotonic()
        try:
            if gov is None:
                with urllib.request.urlopen(req, timeout=self.config.llm_timeout) as resp:
                    payload = json.loads(resp.read().decode())
            else:
                # Admissão central ANTES do HTTP: reserva o modelo no ledger
                # partilhado entre processos até a resposta chegar. A espera na
                # fila não consome llm_timeout (o relógio HTTP só arranca aqui).
                with gov.admit(model, ctx=num_ctx, priority=self.config.governor_priority,
                               cancel=self.cancel_check) as adm:
                    self._call_observer.gov_wait_s = adm["waited_s"]
                    with urllib.request.urlopen(req, timeout=self.config.llm_timeout) as resp:
                        payload = json.loads(resp.read().decode())
        except _gov.AdmissionError as e:
            self._record(task, model, t0, ok=False, usage=None)
            raise LLMError(str(e), kind="cancelled" if e.kind == "cancelled"
                           else "resource_unavailable") from e
        except urllib.error.HTTPError as e:
            self._record(task, model, t0, ok=False, usage=None)
            kind = "missing" if e.code == 404 else ("server" if e.code >= 500 else "rejected")
            raise LLMError(f"LLM indisponível em {self.config.llm_endpoint}: {e}",
                           kind=kind, status=e.code) from e
        except urllib.error.URLError as e:
            self._record(task, model, t0, ok=False, usage=None)
            kind = "timeout" if isinstance(e.reason, TimeoutError) else "unreachable"
            raise LLMError(f"LLM indisponível em {self.config.llm_endpoint}: {e}",
                           kind=kind) from e
        except TimeoutError as e:
            # Timeout de LEITURA (servidor aceitou a ligação mas demora a
            # responder — ex.: modelo grande a carregar para VRAM) sai de
            # urlopen como TimeoutError nu, fora de URLError. Sem este ramo
            # escapava à classificação .kind que A2 anuncia.
            self._record(task, model, t0, ok=False, usage=None)
            raise LLMError(f"LLM sem resposta (timeout de leitura) em "
                           f"{self.config.llm_endpoint}: {e}", kind="timeout") from e
        except (json.JSONDecodeError, ValueError) as e:
            self._record(task, model, t0, ok=False, usage=None)
            raise LLMError(f"resposta LLM inválida: {e}") from e
        self._record(task, model, t0, ok=True,
                     usage=payload.get("usage") if isinstance(payload, dict) else None)
        try:
            msg = payload["choices"][0]["message"] or {}
        except (KeyError, IndexError, TypeError) as e:
            err = payload.get("error") if isinstance(payload, dict) else payload
            raise LLMError(f"resposta LLM sem conteúdo: {err}") from e
        content = msg.get("content")
        # Ollama pode devolver content=None com tool_calls no mensaje: esse caso
        # NÃO é erro de transporte — é o modelo a pedir uma tool. Sinaliza-se ao
        # planner (que decide como reagir) em vez de falhar a task toda.
        if content is None and msg.get("tool_calls"):
            return json.dumps({"tool_calls": msg["tool_calls"]}, ensure_ascii=False)
        if not isinstance(content, str):
            err = payload.get("error") if isinstance(payload, dict) else payload
            raise LLMError(f"resposta LLM sem conteúdo: {err}")
        # reasoning/"thinking" nunca é conteúdo: modelos tipo qwen3/cy4k podem
        # devolver <think>...</think> no campo content (ou aberto quando o stream
        # é truncado por num_predict). Remove-se sempre — o que chega ao planner,
        # chat, artifacts e memória é apenas a resposta final.
        content = _re.sub(r"<think>.*?</think>", "", content, flags=_re.S)
        content = _re.sub(r"<think>.*\Z", "", content, flags=_re.S)
        return content

    def _placement_gate(self):
        """Gate de fallback por omissão (LLM usado FORA do runtime): o próximo
        modelo vem do placement L4.2 sem sinais (memória/instalados/residentes
        desconhecidos não restringem), com os modelos que já falharam NESTA
        chamada excluídos. Mesma função de selecção que o runtime usa; aqui não
        há task, budget nem estado persistido. O runtime instala o seu próprio
        gate (AgentRuntime._fallback_gate) com sinais frescos e budget."""
        failed: dict[str, str] = {}

        def gate(task: str, model: str, err: "LLMError") -> str:
            failed[model] = f"failed_this_task ({err.kind})"
            cap = _TASK_CAPABILITY.get(task)
            if not cap:
                raise LLMError(f"NO_FALLBACK_AVAILABLE: slot '{task}' sem capability "
                               f"conhecida ({err})", kind="no_fallback_available") from err
            from .broker import Plan, resource_aware_placement
            d = resource_aware_placement(
                Plan(mode="FAST", model=next(iter(failed)),       # a cabeça: 1ª a falhar
                     placement="LOCAL", agents=1, capabilities=[cap]),
                None, capability=cap, exclude=failed)
            if d.outcome != "SELECTED":
                raise LLMError(f"NO_FALLBACK_AVAILABLE: {d.reason}",
                               kind="no_fallback_available") from err
            return d.model
        return gate

    def complete_resilient(self, messages: list[dict], task: str = "general",
                           **kw) -> str:
        """Como complete(), mas numa falha RECUPERÁVEL do modelo (missing/
        server/timeout: modelo não carregado, 5xx a subir para VRAM, timeout de
        leitura) pede o próximo modelo ao gate de fallback. Endpoint em baixo
        (unreachable), pedido recusado (rejected) ou resposta inválida falham já
        — não há por que trocar, e mascará-los esconderia o problema real.

        L4.4: este método já NÃO escolhe modelos. A selecção é sempre do
        placement L4.2 (resource_aware_placement), via `self.fallback_gate`
        (instalado pelo runtime: classifica, verifica o budget, exclui os
        modelos que falharam ou que o placement rejeitou, regista, persiste) ou,
        fora do runtime, via _placement_gate(). O gate devolve o modelo seguinte
        ou levanta LLMError (no_fallback_available/no_fallback_progress/
        budget_exhausted); como os modelos falhados ficam excluídos, a mesma
        tentativa nunca se repete e A->B->A é impossível.

        Com o gate do runtime, um slot cujo modelo já falhou nesta task
        (`self.fallback_failed`, lido do estado persistido) é re-seleccionado
        ANTES da chamada: o modelo falhado nunca é chamado de novo, noutro slot,
        depois de um resume ou de um replan.

        Gate do runtime: a troca é STICKY (o override fica no modelo escolhido
        para o resto da task; voltar ao falhado em cada passo seria repetir a
        mesma tentativa). Gate local: o override anterior é restaurado no fim.
        A troca fica registada em self._fallbacks (telemetria), nunca silenciosa."""
        gate = getattr(self, "fallback_gate", None)
        local = gate is None
        if local:
            gate = self._placement_gate()
        tinha_override = task in self._overrides
        override_guardado = self._overrides.get(task)
        head = model = self.model_for(task)
        try:
            ja_falhou = getattr(self, "fallback_failed", None)
            if not local and ja_falhou is not None and ja_falhou(model):
                model = gate(task, model, None)
                self._overrides[task] = model
            while True:
                with self._admit_lock:
                    if self.budget_gate is not None:
                        self.budget_gate(task)    # levanta LLMError(budget_exhausted)
                    self._admitted += 1
                self._observe(task, self.model_for(task), "IN_FLIGHT")
                if self.budget_commit is not None:
                    self.budget_commit()
                try:
                    out = self.complete(messages, task=task, **kw)
                except LLMError as e:
                    self._observe(task, "", "FAILED", e)
                    if e.kind not in RECOVERABLE_KINDS:
                        raise
                    model = gate(task, model, e)
                    self._overrides[task] = model
                    continue
                if model != head:
                    self._fallbacks.append({"task": task, "from": head, "to": model})
                return out
        finally:
            if local:
                if tinha_override:
                    self._overrides[task] = override_guardado
                else:
                    self._overrides.pop(task, None)

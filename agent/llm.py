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
import time
import urllib.request
import urllib.error
from typing import Optional

from .config import AgentConfig


class LLMError(RuntimeError):
    """`kind` classifica a falha para quem decide fallback (ex.: visão):
    missing (404: modelo inexistente), server (5xx: não carregou/crashou),
    rejected (outro 4xx: pedido incompatível), timeout, unreachable (endpoint
    em baixo), invalid (resposta sem conteúdo utilizável)."""

    def __init__(self, msg: str, *, kind: str = "invalid", status: Optional[int] = None):
        super().__init__(msg)
        self.kind = kind
        self.status = status


class LLM:
    def __init__(self, config: AgentConfig):
        self.config = config
        self._overrides: dict[str, str] = {}
        # Telemetria por task (achado da auditoria §21.5). A instância do LLM é
        # partilhada entre `run()`s; o runtime chama reset_telemetry() no início
        # de cada task e emite telemetry_summary() no fim. SÓ metadados: modelo,
        # task-type, latência e contagens de tokens do campo `usage` do provider.
        # NUNCA prompts, respostas, mensagens ou segredos — a fronteira de dados
        # do EventLog mantém-se (mesma disciplina de skill.outcome/planning.outcome).
        self._telemetry: list[dict] = []

    def reset_telemetry(self) -> None:
        self._telemetry = []

    def _record(self, task: str, model: str, t0: float, *, ok: bool,
                usage: Optional[dict]) -> None:
        rec: dict = {"task": task, "model": model,
                     "latency_ms": int((time.monotonic() - t0) * 1000), "ok": ok}
        if isinstance(usage, dict):
            for k in ("prompt_tokens", "completion_tokens", "total_tokens"):
                v = usage.get(k)
                if isinstance(v, int):
                    rec[k] = v
        self._telemetry.append(rec)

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
            "completion_tokens": _sum("completion_tokens"),
            "total_tokens": _sum("total_tokens"),
            "by_model": by_model,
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
        body["options"] = {"num_ctx": int(os.environ.get("AI_NUM_CTX", "8192"))}
        # desliga o raciocínio (qwen3.x) -> saída limpa e mais rápida no planner.
        if no_think:
            body["reasoning_effort"] = "none"
        data = json.dumps(body).encode()
        req = urllib.request.Request(
            self.config.llm_endpoint, data=data,
            headers={"Content-Type": "application/json"}, method="POST")
        t0 = time.monotonic()
        try:
            with urllib.request.urlopen(req, timeout=self.config.llm_timeout) as resp:
                payload = json.loads(resp.read().decode())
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

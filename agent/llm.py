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
import urllib.request
import urllib.error
from typing import Optional

from .config import AgentConfig


class LLMError(RuntimeError):
    pass


class LLM:
    def __init__(self, config: AgentConfig):
        self.config = config
        self._overrides: dict[str, str] = {}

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
        try:
            with urllib.request.urlopen(req, timeout=self.config.llm_timeout) as resp:
                payload = json.loads(resp.read().decode())
        except urllib.error.URLError as e:
            raise LLMError(f"LLM indisponível em {self.config.llm_endpoint}: {e}") from e
        except (json.JSONDecodeError, ValueError) as e:
            raise LLMError(f"resposta LLM inválida: {e}") from e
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

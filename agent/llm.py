"""Camada LLM: provider OpenAI-compatible (Ollama local) + seleção de modelo por
tarefa. Adaptado de fase4b/workbench/llm.py::ProviderRouter. stdlib-only.

Não é um segundo router de intenção — é a abstração de SELEÇÃO DE MODELO que a
Fase H pediu: escolhe o modelo certo (geral/visão/segurança/pesado) por task-type.
"""
from __future__ import annotations

import json
import urllib.request
import urllib.error
from typing import Optional

from .config import AgentConfig


class LLMError(RuntimeError):
    pass


class LLM:
    def __init__(self, config: AgentConfig):
        self.config = config

    def model_for(self, task: str) -> str:
        return {
            "general": self.config.model_general,
            "planning": self.config.model_general,
            "coding": self.config.model_general,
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
            return payload["choices"][0]["message"]["content"] or ""
        except (KeyError, IndexError, TypeError) as e:
            err = payload.get("error") if isinstance(payload, dict) else payload
            raise LLMError(f"resposta LLM sem conteúdo: {err}") from e

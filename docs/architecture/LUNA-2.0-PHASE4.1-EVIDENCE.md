# LUNA 2.0 — Fase 4.1: evidência de contract hardening

**Base:** `6fe4a05` (Fase 4 aprovada com excepção ambiental)
**Branch:** `evolution/luna-2.0-phase4-model-gateway`
**Âmbito:** fechar os quatro findings residuais do gateway. Sem novos providers,
cloud, streaming, autonomia, alterações de policy/scope/executor/sandbox/MCP.

## 1. Root causes e correcções

| Finding | Causa | Correção |
|---|---|---|
| JSON/tools sem capability | `InferenceRequest.caps()` devolvia apenas `required_capabilities`; `json_schema`/`tools` não exigiam JSON/TOOLS. | `caps()` deriva `JSON` quando `json_schema is not None` e `TOOLS` quando `tools is not None`, num único ponto; `_validate` valida tipos; seleção/evidência corre antes do dispatch. |
| Truncagem silenciosa | `InferenceResult.truncated` era exposto em `last_inference`/evento, mas `LLM.complete` devolvia o texto cortado; além disso o adapter descartava `finish_reason`. | `finish_reason` é lido do payload e propagado no `ProviderResponse`; `LLM.complete` levanta `LLMError(kind="truncated")`; `run()` mapeia para `TaskState.INCOMPLETE` com evento `llm.truncated`; `team` mapeia a INCOMPLETE; `complete_resilient` não faz retry. Regressão com payload real `finish_reason=length` e `completion_tokens < out_max`. |
| `temperature=None` | `float(None)` em `_validate` lançava `TypeError`; `_complete_direct` enviava sempre o campo. | Semântica explícita: `None` omite o campo e usa o default do provider; valores numéricos finitos em `[0,2]`; bool/NaN/±inf/strings rejeitados antes do dispatch. |
| `last_inference` stale | Atributo de instância partilhado, não limpo no reset e sujeito a last-writer-wins entre threads. | `threading.local()` por thread; limpo em `reset_telemetry` e `set_task_id`; resultados falhados/timed-out substituem o anterior; eventos duráveis do gateway não são apagados. |

## 2. Comandos e resultados

| Comando | Resultado | Log |
|---|---|---|
| `pytest tests/test_model_gateway.py -q` | **84 passed** | ver §3 |
| Dirigido gateway/LLM/budget/runtime | **218 passed, 10 subtests**, 12.91 s, EXIT 0 | `/tmp/opencode/phase4.1-directed-2.txt` |
| Planner/Executive/team/missions | **199 passed, 1 skipped**, 38.61 s, EXIT 0 | `/tmp/opencode/phase4.1-planner-2.txt` |
| Suite integral (repetição final) | **8497 passed, 12 failed, 73 skipped, 3473 subtests**, 1001.66 s, **EXIT 1** | `/tmp/opencode/phase4.1-full-3.txt` |

As 12 falhas são exactamente as mesmas da Fase A/4 (m19 venv rc=127, MCP
rede/bwrap, jobs systemd, redteam guard). Nenhuma é regressão da 4.1. A suite
continua **exit 1** e não é verde.

Uma execução intermédia (`phase4.1-full-2.txt`) teve 13 falhas: além das 12,
`test_sqli_qa.py::Ronda4Revisao6::test_chamadas_a_funcao_local_lineares`
excedeu o limite de 4 s (4,59 s) sob carga. O mesmo teste passa isolado
(6,19 s de processo, teste dentro do limite); o ficheiro não foi tocado pela
4.1. É flakiness de timing, não regressão. A repetição final voltou às 12.

## 3. Cobertura dos quatro findings

- **JSON/tools:** derivação sem `required_capabilities`; VERIFIED sucede;
  DECLARED/STALE/UNSUPPORTED/UNKNOWN rejeitados; modelo hint no catálogo e fora
  dele não contornam; fallback só considera modelos com a capability; dispatch
  não é chamado em rejeição.
- **Truncagem:** `finish_reason` do provider é propagado (não descartado); gateway
  distingue completa/truncada/falha/budget/timeout;
  `LLM.complete` levanta `truncated`; planner e next_action não a tratam como
  plano; runtime converte em `INCOMPLETE` com evento; team também; sem retry;
  resultado válido seguinte não herda estado; tool call truncada não é executada.
- **Temperatura:** `None` omite campo no payload; mínimo 0, máximo 2, valor
  típico; negativos/acima/NaN/±inf/bool/string rejeitados sem `TypeError`; LLM e
  API directa cobertos.
- **Estado:** reset limpa `last_inference`; `set_task_id` limpa; falha/timeout não
  expõem sucesso anterior; duas tasks sequenciais não partilham; dois threads
  concorrentes vêem o seu próprio resultado; eventos duráveis do gateway
  permanecem.

## 4. Evidência e limites

- Não há novos providers, egress externo, streaming ou autonomia.
- JSON/TOOLS da `qwen3-vl:8b` continuam **NOT VERIFIED** (provider-reported ou
  ausentes); a 4.1 torna a exigência ainda mais estrita, rejeitando o pedido sem
  evidência VERIFIED.
- Truncagem é fail-closed (INCOMPLETE), não há retry automático.
- `last_inference` é diagnóstico thread-local; a fonte durável continua a ser o
  registry/eventos do gateway.
- A suite integral permanece vermelha com as 12 falhas ambientais pré-existentes.

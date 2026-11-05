# LUNA 2.0 — Fase 4: evidência

**Base:** `19c915c` (Fase A aprovada com excepção ambiental)
**Branch:** `evolution/luna-2.0-phase4-model-gateway`
**Worktree:** `/home/elromeu/ai-worktrees/luna-2.0-phase4`
**Âmbito:** Model Gateway e capabilities explícitas. Sem providers cloud, streaming
real, alteração de policy/scope/executor/sandbox ou merge.

## 1. Comandos e resultados

| Comando | Resultado | Log |
|---|---|---|
| `pytest tests/test_model_gateway.py -q` | **54 passed** | ver §6 |
| `pytest tests/test_llm_contract.py tests/test_llm_telemetry.py tests/test_governor.py tests/test_model_failure_fallback.py tests/test_freeze_a2_vision_fallback.py tests/test_broker.py tests/test_l4_2_placement.py tests/test_l4_3_replanning.py tests/test_l4_4_fallback.py tests/test_l4_5_integrity.py tests/test_runtime_exec.py tests/test_runtime_robustness.py tests/test_team.py tests/test_missions_runtime.py -q` | **374 passed, 1 skipped** | `/tmp/opencode/phase4-directed-2.txt` (SHA-256 `8fa470da...466c`) |
| `pytest tests/test_model_gateway.py tests/test_llm_contract.py tests/test_llm_telemetry.py tests/test_governor.py tests/test_model_failure_fallback.py tests/test_freeze_a2_vision_fallback.py tests/test_l4_budget.py tests/test_budget_effects.py tests/test_runtime_exec.py tests/test_runtime_robustness.py -q` | **188 passed** | `/tmp/opencode/phase4-directed-final.txt` (SHA-256 `b9331874...152a`) |
| `pytest -q` (suite integral, HEAD final) | **8467 passed, 12 failed, 73 skipped, 3473 subtests**, 957.40 s, **EXIT 1** | `/tmp/opencode/phase4-full-3.txt` (SHA-256 `e4d574f604d619841d477a54273995b9f35c1488a952545bf97b1b97a003898f`) |
| Live opt-in `AI_GATEWAY_LIVE=1 ... pytest tests/test_model_gateway_live.py -q -s` | **1 passed** (Ollama CPU-only, `qwen3-vl:8b`) | `/tmp/opencode/phase4-live-ollama.txt` |
| Probe real `python -m agent.model_gateway probe qwen3-vl:8b` | OK; digest/context/capabilities | `/tmp/opencode/phase4-probe-vl8b.json` |
| Seleção real `select TEXT --max-input 1000 --max-output 256` | `qwen3.6:35b-a3b`; rejeições explicadas | `/tmp/opencode/phase4-select-text.json` |
| Benchmark live `benchmarks/model_gateway_benchmark.py --model qwen3-vl:8b --max-tokens 512` | texto/tool COMPLETED; JSON/long-context FAILED por reasoning esgotar output | `/tmp/opencode/phase4-bench-vl8b.json` |

### 12 falhas da suite integral

São exactamente as mesmas 12 da Fase A, já classificadas e reproduzidas na base
`3a070e0`:

- 4 `test_m19_exit_code.py` + 1 `test_cli_guard_survives_unset_inside_the_sandbox`
  — `sys.executable` da venv não montado no sandbox (rc=127);
- 4 `test_p1ab_sandbox.py` + 1 `test_p0b1_mcp_network.py` — rede MCP/bwrap (rc=1);
- 2 `test_p1c_job_egress_e2e.py` — `systemd-run`/scope indisponível (`QUEUED`).

Nenhuma é regressão da Fase 4. A suite continua **exit 1**.

## 2. Arquitectura e integração

- `agent/model_gateway.py`: contratos tipados, catálogo/evidência, seleção,
  budgets, concorrência, timeout/cancel, validação de output, observabilidade.
- `agent/llm.py`: `complete` atravessa o gateway; `_complete_direct` continua o
  adaptador HTTP/governor; erro mantém `LLMError.kind/status`.
- `agent/config.py`: limites do gateway e `llm_allow_external` (default false).
- `agent/runtime.py`: liga `task_id`, limites restantes do `TaskBudget` e emite
  `llm.inference` por task.
- `tests/test_model_gateway.py` (54), `tests/test_model_gateway_live.py` (opt-in),
  `benchmarks/model_gateway_benchmark.py`.
- `docs/architecture/LUNA-2.0-MODEL-GATEWAY.md`.

## 3. Capability evidence

| Modelo | Evidência | Estado |
|---|---|---|
| catálogo (`MODEL-CATALOG.json`) | mapeamento explícito GENERAL/CODING/... -> TEXT, VISION -> VISION, RAG/... -> EMBEDDINGS | DECLARED; JSON/TOOLS/STREAMING/LONG_CONTEXT/DETERMINISTIC só por overlay VERIFIED |
| `qwen3-vl:8b` | `/api/show` + `/api/tags` | TEXT/VISION/TOOLS PROVIDER_REPORTED; JSON não reportado; tools continua a exigir VERIFIED |
| `qwen3-vl:8b` benchmark | JSON e long-context falharam com output esgotado (reasoning) | JSON/long-context **NOT VERIFIED** para este modelo |

Overlay de evidência é digest-bound: um digest diferente marca `VERIFIED`/
`PROVIDER_REPORTED` como `STALE` (teste `test_evidencia_verified_por_overlay_e_version_bound`).

## 4. Integração live e recursos

- Ollama `0.40.13`, endpoint local `127.0.0.1:11435`, CPU-only
  (`OLLAMA_VULKAN=0`, `ROCR_VISIBLE_DEVICES=`, `OLLAMA_LLM_LIBRARY` não definido,
  `/api/show` reportou `library=cpu`), `OLLAMA_CONTEXT_LENGTH=4096`.
- Modelo: `qwen3-vl:8b`, 8.8B, Q4_K_M, digest
  `901cae73216286ea8c5aba8b46d307ff7188f737285ec500c795a12f05225d28`.
- Teste live: resposta não vazia, `summary.by_status["COMPLETED"] >= 1`, todos os
  registos `trusted=False`.
- Benchmark: texto 5.9 s, 138 tokens; tool 21.2 s, 468 tokens; JSON 24.9 s
  terminou `FAILED` (512 completion tokens, conteúdo vazio); long-context 30.6 s
  idem. Não houve GPU; não houve alteração do serviço Ollama do sistema.

## 5. Segurança

- Provider externo: `AI_LLM_ALLOW_EXTERNAL=1` + `privacy=external_allowed` +
  adapter externo; sem adapter, `REJECTED`, sem dispatch local.
- Budget/task: limites não podem ser aumentados pelo pedido; `TaskBudget` reduz
  tokens/calls restantes; gateway ligado a task recusa outro `task_id`.
- Output: JSON/schema/tool_calls validados; vazio/truncado/inválido nunca vira
  sucesso silencioso; `trusted=False`.
- Observabilidade: apenas metadados; teste adversarial verifica que prompt e
  resposta não aparecem nos eventos.
- Autoridade: o gateway não toca Policy/Scope/Mission/Executor/MCP; tool calls
  são propostas, não execução.

## 6. Limitações

- Sem provider cloud implementado; sem streaming incremental; sem contagem exacta
  de tokens; reasoning de alguns modelos consome o orçamento de output e produz
  conteúdo vazio em JSON/long-context (registado, não mascarado).
- O teste live exige Ollama local e modelo instalado; não corre na suite normal.
- A suite integral continua com 12 falhas ambientais pré-existentes; excepção
  carece de auditoria independente.

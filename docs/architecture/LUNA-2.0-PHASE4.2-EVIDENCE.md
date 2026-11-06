# LUNA 2.0 — Fase 4.2: fecho dos LOW do gateway

**Base:** `45b05ea` (Fase 4.1 aprovada)
**Branch:** `evolution/luna-2.0-phase4-model-gateway`
**Âmbito:** apenas os três LOW residuais. Sem novas capabilities, providers,
retries, alterações de autoridade, policy, scope, executor, sandbox ou MCP.

## 1. Root cause e correção

| LOW | Causa | Correção |
|---|---|---|
| LOW-1 | `_dispatch` só normalizava 2-tuplos/`ProviderResponse`; um 3-tuplo cru perdia `finish_reason` (e formatos inválidos eram convertidos em texto com `str`). | Normalização explícita: `ProviderResponse` passa; tuplo/lista de 2 ou 3 elementos exige texto `str`, `usage` dict/None e `finish_reason` string/None; caso contrário `GatewayError` FAILED/invalid_output. `finish_reason` explícito é autoritativo: `length` → truncado; `stop`/`tool_calls`/`content_filter`/outros não inferem truncagem por tokens. Sem `finish_reason`, mantém-se a heurística `completion_tokens >= max_output`. |
| LOW-2 | `LLM.complete` verificava `not res.ok` antes de `res.truncated`; uma resposta truncada + JSON/tools inválida virava FAILED/invalid, perdendo a causa primária. | `truncated` é verificado primeiro; `LLMError(kind="truncated")` inclui a mensagem secundária de validação; `last_inference().error/error_category` mantêm o detalhe; runtime/team continuam a mapear para INCOMPLETE. Nenhuma tool call é executada; sem retry. |
| LOW-3 | Anotação `temperature: float` não refletia `None` suportado. | `temperature: Optional[float] = 0.2`; sem alterar defaults, validação ou payload. |

## 2. Comandos e resultados

| Comando | Resultado | Log |
|---|---|---|
| `pytest tests/test_model_gateway.py -q` | **101 passed** | ver §3 |
| Dirigido gateway/LLM/budget/runtime | **235 passed, 10 subtests**, 12.69 s, EXIT 0 | `/tmp/opencode/phase4.2-directed.txt` |
| Planner/Executive/team/missions | **200 passed**, 70.46 s, EXIT 0 | `/tmp/opencode/phase4.2-planner.txt` |
| Suite integral | **8514 passed, 12 failed, 73 skipped, 3473 subtests**, 952.65 s, **EXIT 1** | `/tmp/opencode/phase4.2-full-1.txt` |

As 12 falhas são exactamente as mesmas da Fase A/4/4.1 (m19 venv rc=127, MCP
rede/bwrap, jobs systemd, redteam guard). Nenhuma regressão da 4.2. A suite
continua **exit 1** e não é verde.

## 3. Cobertura

- **LOW-1:** 2-tuplo legado; 3-tuplo `stop` não trunca apesar de tokens; 3-tuplo
  `length` trunca mesmo com 0 completion; outros finish conhecidos; seis formatos
  inválidos rejeitados com FAILED/invalid_output; `length` real continua a
  produzir LLMError truncated/INCOMPLETE.
- **LOW-2:** JSON válido/não truncado; JSON inválido/não truncado; JSON truncado
  inválido preserva `truncated=True` e `error` de JSON; tool calls truncadas
  marcadas e não executadas; tool calls completas válidas; LLM levanta truncated
  com evidência secundária; runtime INCOMPLETE.
- **LOW-3:** `typing.get_type_hints` confirma `Optional[float]`; testes de None,
  limites, NaN/±inf/bool/string continuam a passar.

## 4. Limitações

- Sem retries automáticos: truncagem continua fail-closed -> INCOMPLETE.
- `_dispatch` aceita 2/3 tuplos por compatibilidade; formatos fora disso são
  rejeitados (não convertidos silenciosamente).
- A suite integral mantém as 12 falhas ambientais; excepção carece de auditoria.

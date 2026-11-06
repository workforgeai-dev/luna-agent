# LUNA 2.0 — Fase 4: Model Gateway e capabilities explícitas

**Estado:** implementado e verificado no âmbito dos testes dirigidos; integração
live local executada em CPU-only. Gate final depende de auditoria independente.
**Base:** Fase A `19c915c` (aprovada com excepção ambiental).
**Branch:** `evolution/luna-2.0-phase4-model-gateway`.

## 1. Arquitectura antes

- `agent/llm.py::LLM.complete` era o único adaptador HTTP (Ollama/OpenAI-compat),
  com seleção por slot (`model_for`), telemetria, governor, budget gate do runtime
  e `complete_resilient` com fallback pelo broker/placement.
- `agent/catalog.py::ModelCatalog` lia `MODEL-CATALOG.json`: capabilities como
  strings (`GENERAL`, `VISION`, ...), status `PRIMARY/SECONDARY/...`, `source`
  declarado, `context_tokens` opcional. Não havia distinção formal entre
  declarado, provider-reported, verificado e desconhecido; `JSON`, `TOOLS`,
  `STREAMING` e `LONG_CONTEXT` não eram modelados.
- `agent/broker.py::resource_aware_placement` selecionava por capability,
  instalados, memória residente e status; `governor.py` limitava slots/memória
  entre processos; `budget.py` aplicava o orçamento assinado da task.
- Não existia um contrato tipado de pedido/resultado, nem validação de schema de
  saída, nem política explícita de provider externo, nem observabilidade
  agregada por inferência.

## 2. Arquitectura depois

```
Policy / Scope / Mission / Runtime  (autoridade — inalterada)
                 |
                 v
            LLM.complete  (compatibilidade e telemetria da task)
                 |
                 v
        ModelGateway  (fronteira de inferência, sem autoridade)
          |     |     |
          |     |     +-- observabilidade: records/summary -> EventLog
          |     +-------- budget duro por task + concorrência + timeout/cancel
          +-------------- catalog/capabilities/seleção determinística
                 |
                 v
        Provider adapter local (Ollama/OpenAI-compat, HTTP)
                 |
                 v
        resultado NÃO CONFIÁVEL (trusted=False)
```

O gateway não decide policy, não executa tools, não escreve no workspace, não
altera scope/mission e não promove resultado a verificação. Um resultado
`COMPLETED` significa apenas que a inferência devolveu uma forma válida.

## 3. Contratos

### 3.1 `InferenceRequest`

Campos: `messages`, `task_id`, `required_capabilities`, `model_hint`,
`max_input_tokens`, `max_output_tokens`, `timeout_s`, `temperature`, `no_think`,
`json_schema`, `tools`, `privacy` (`local_only` default), `allow_fallback`,
`max_fallbacks`, `cancel_check`, `request_id`.

`caps()` é a autoridade única sobre capabilities requeridas: `json_schema`
acrescenta `JSON` e `tools` acrescenta `TOOLS`, mesmo que o caller omita
`required_capabilities`. Não há forma de pedir schema/tools sem passar pelo gate
de evidência. `temperature: Optional[float] = 0.2`; `None` significa **omitir o
campo** e usar o default do provider; valores numéricos têm de ser finitos e
estar em `[0,2]`.

O dispatch normaliza `ProviderResponse` ou tuplos/lista de 2/3 elementos
(`text, usage[, finish_reason]`); qualquer outro formato é FAILED/invalid_output,
nunca convertido em texto. Um `finish_reason` explícito é autoritativo: só
`length` marca truncagem; `stop`/`tool_calls`/`content_filter`/outros não são
truncagem, mesmo que a contagem de tokens atinja o limite. Sem `finish_reason`,
mantém-se a heurística de tokens.

Validação: mensagens não vazias com `role`; temperatura `[0,2]`; limites positivos
e **nunca acima dos limites duros**; capability conhecida; `privacy` conhecida;
`task_id` ligado ao gateway quando aplicável.

### 3.2 `InferenceResult`

`status` (`CREATED/VALIDATING/QUEUED/RUNNING/COMPLETED/FAILED/TIMED_OUT/CANCELLED/
REJECTED/BUDGET_EXCEEDED`), `model`, `provider`, `text`, `tool_calls`, `usage`,
`selection`, `latency_ms`, `attempts`, `fallbacks`, `truncated`, `error`,
`error_category`, `provider_status`, `budget_remaining`, `structured`, `trusted=False`.

### 3.3 Catálogo e evidência

`load_specs()` converte `MODEL-CATALOG.json` em `ModelSpec`:
`id/provider/local/status/version/digest/quantization/context_window/max_output/
memory_gb/capabilities`, com `CapabilityRecord(status, source, checked_at, digest)`.

Mapeamento explícito (não inferência de família):

| Catálogo | Capability |
|---|---|
| GENERAL/PLANNING/CODING/SECURITY/RESEARCH/DATA/DOCS/OPS | TEXT |
| VISION | VISION |
| RAG/MEMORY/DOCUMENTS-INDEX | EMBEDDINGS |
| JSON/TOOLS/STREAMING/LONG_CONTEXT/DETERMINISTIC/MULTILINGUAL | só via evidência explícita |

Estados de evidência: `VERIFIED`, `PROVIDER_REPORTED`, `DECLARED`, `UNKNOWN`,
`STALE`, `UNSUPPORTED`. Unknown/STALE nunca satisfazem seleção. Overlay opcional
(`AI_MODEL_EVIDENCE` ou `<state_root>/model-capabilities.json`) liga evidência ao
`digest`; um digest diferente marca `VERIFIED/PROVIDER_REPORTED` como `STALE`.

### 3.4 Capability contracts

`CAPABILITY_CONTRACT` define descrição, evidência mínima e implicação de segurança:

| Capability | Evidência mínima | Segurança |
|---|---|---|
| TEXT | DECLARED | output não confiável |
| VISION | DECLARED | imagem é input não confiável |
| EMBEDDINGS | DECLARED | não é chat nem autoridade |
| MULTILINGUAL | DECLARED | não altera policy |
| JSON | VERIFIED | schema válido não prova verdade |
| TOOLS | VERIFIED | proposta nunca autoriza execução |
| STREAMING | VERIFIED | parcial nunca é resultado completo |
| LONG_CONTEXT | VERIFIED | contexto desconhecido falha fechado |
| DETERMINISTIC | VERIFIED | determinismo não é correção |

## 4. Seleção

Determinística e explicável: filtra `RETIRED`, `EXPERIMENTAL` (sem opt-in),
provider externo (deny-by-default), privacy, instalados, capability/evidência,
context window (quando exigido), `max_output`; ordena por
`PRIMARY > SECONDARY > SPECIALIST > EXPERIMENTAL` e pela ordem do catálogo, nunca
pelo tamanho. `Selection` regista candidatos, rejeições, razão, evidência e
fingerprint. `model_hint` explícito é validado contra o catálogo quando existe;
fora do catálogo é aceite sem afirmar capability (evidência `UNKNOWN`) e marcado
como tal.

## 5. Budgets, concorrência e falhas

- Limites duros (env/config): input 65536, output 8192, total/task 500000,
  chamadas/task 200, deadline 300 s, concorrência global 8, por modelo 4,
  fallbacks 1. Pedidos não podem subir estes limites.
- O `TaskBudget` assinado, quando existe, impõe limites adicionais (tokens/calls
  restantes) via `LLM.set_task_budget`; o gateway nunca os aumenta.
- Estimativa de tokens explícita (`chars/4`, imagens +1024), nunca apresentada
  como contagem exacta; usage do provider é usado quando existe.
- Concorrência com semáforos global e por modelo; timeout por pedido; cancelamento
  verificado antes/depois do dispatch (não interrompe um `urlopen` em curso).
- Fallback limitado, mesma capability/privacy, modelos já tentados excluídos,
  budget contabilizado por tentativa; sem fallback externo automático.
- Estados de falha explícitos; resposta vazia, JSON inválido, schema falhado ou
  `tool_calls` malformados nunca são `COMPLETED`. `finish_reason=length` marca
  `truncated=True`; `LLM.complete` verifica truncagem **antes** de qualquer
  falha de validação, levanta `LLMError(kind="truncated")` com a validação como
  evidência secundária, e o runtime/team traduzem para `INCOMPLETE`, nunca
  `COMPLETED`. Não há retry automático de truncagem; tool calls truncadas nunca
  são executadas.
- Provider externo: `AI_LLM_ALLOW_EXTERNAL=1` **e** `privacy=external_allowed` **e**
  adapter externo; sem adapter, recusa. Não há fallback local↔cloud silencioso.

## 6. Observabilidade e proteção de dados

Cada inferência emite `model_gateway.inference` (via callback) e o runtime emite
`llm.inference` no fecho da task: request/task id, provider/model, capabilities
requeridas/evidência, razão de seleção, candidatos/rejeições, latência, tokens
(usage e estimativa), tentativas/fallbacks, truncagem, categoria de erro, budget.
**Nunca** inclui prompts, respostas, mensagens, documentos ou segredos. O
resultado continua `trusted=False`; evidência de inferência é distinta da
verificação da task. `last_inference` é thread-local e é limpo no reset/troca de
task; a fonte durável é o registry de eventos do gateway.

## 7. Ameaças e invariantes

| Ameaça | Controlo |
|---|---|
| modelo/provider tenta autorizar tools | gateway não executa tools; pipeline Policy/Scope/executor inalterado |
| capability inventada pela família | mapeamento explícito; JSON/TOOLS exigem VERIFIED |
| catálogo envenenado/versão trocada | validação de campos, status, digest; evidência STALE |
| provider externo silencioso | deny-by-default + privacy + adapter explícito |
| budget reset por retry/fallback | reserva por tentativa, sem refund de output, limites duros |
| cross-task budget | gateway pode ser ligado a `task_id`; pedido com outro id recusado |
| output malformado vira sucesso | validação JSON/schema/tool_calls; falha fechada |
| streaming parcial vira completo | capability STREAMING exige VERIFIED; estado parcial não é resultado |
| logs vazam prompt | só metadados; teste adversarial |
| modelo aumenta o próprio budget | limites imutáveis vindos de config/TaskBudget |
| cancelamento/timeout deixa trabalho | timeout explícito; cancel pré/pós; sem retry infinito |
| resultado de inferência vira verificação | `trusted=False`; verificação continua no Control Plane |

## 8. Não-objectivos desta fase

- Não há providers cloud implementados; apenas a política deny-by-default e o
  ponto de extensão `dispatch_external` (não usado em produção).
- Não há streaming incremental; a capability é modelada, mas o adaptador atual é
  não-streaming e uma resposta parcial nunca é completada artificialmente.
- Não há contagem exacta de tokens para todos os providers; a estimativa é
  explícita.
- Não há substituição automática do modelo default por benchmarks.
- Não há alteração de PolicyEngine, AuthorizationScope, RuntimeExecutor, sandbox,
  MCP ou write-back.

## 9. Integração

`LLM.complete` passa pelo gateway com `model_hint` explícito (modelo do slot),
capability TEXT/VISION derivada do slot e `task_id` definido pelo runtime. O
adaptador continua a ser `_complete_direct` (mesmo HTTP, governor e contratos de
erro), pelo que não há segundo caminho de rede. `complete_resilient` mantém o
fallback do broker/placement; o gateway não duplica fallback nesse caminho.

## 10. Evidência

Ver `docs/architecture/LUNA-2.0-PHASE4-EVIDENCE.md`.

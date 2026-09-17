# RELATÓRIO — MISSÃO DE CONSOLIDAÇÃO E EVOLUÇÃO DO AI UNIVERSAL
Data: 2026-09-17 · Executor: Buffy (Codebuff) · Base: commit `3eadd36` (5 commits da missão 1 validados)

## EXECUTIVE SUMMARY
O `ai` é agora **utilável como entrada universal real**, não só como arquitectura: pedidos em linguagem natural são encaminhados (18/18 casos reais), respondidos directamente quando são conversa (perguntas puras → chat one-shot), e executados como tasks com policy quando têm efeito. Novidades desta missão: self-review delimitado (reparação automática após validação falhada, sem loops infinitos), `ai doctor` (diagnóstico + auto-repair seguro da plataforma), observabilidade de routing persistida (`task.routed` + rota na task), dedupe de contexto entre memória/documentos/RAG, apaga-ficheiros-da-própria-task autónomo, e um bloco adversarial novo (command substitution, process substitution, ofuscação de aspas). Um **bug de produto real** foi apanhado pelo E2E CLI (rota forçada não reflectida no UI) e corrigido. A validação deixou de ser complacente: py_compile falhado é FAIL, não PARTIAL.

Estado final da suite: **165 passed, 20 skipped**. E2E nível CLI real: **32/32**.

## BEFORE / AFTER
| Dimensão | Antes (missão 1) | Depois (esta missão) |
|---|---|---|
| Pedidos reais no router | não testados sistematicamente | 18/18 casos da missão §3/§4 correctos |
| Perguntas com `?` | podiam abrir task agêntica | chat directo (ex.: "o que sabes sobre este projeto?") |
| `faz`/`servidor`/`resolve`/`compara` | não reconhecidos | reconhecidos (faz→AGENT, servidor→LINUX) |
| Bug `findall` multi-grupo | `memória` → sinal vazio {LINUX: ['']} | corrigido (finditer+group(0)) |
| Self-review | validação só detetava | 1 ronda de reparação orçamentada + revalidação; FAIL honesto |
| Observabilidade de routing | nenhuma | `task.routed` no event log + `context.routed` na task |
| Contexto | chunks duplicados entre fontes | dedupe global com precedência |
| Delete | SEMPRE confirmação | ficheiro criado pela própria task → autónomo |
| Command substitution | `cat $(...)` era READ_ONLY | PRIVILEGED (confirma) — vector fechado |
| Ofuscação | `r''m -rf x` passava | aspas normalizadas → DESTRUCTIVE |
| Doctor | inexistente | `ai doctor [--fix] [--json]` com 10 verificações |
| Validation | misto ok+falha = PARTIAL | fail-biased (evidência negativa = FAIL) |
| E2E | 5 cenários de runtime | 32 verificações via CLI real (21 MOCK + 11 REAL) |

## ARCHITECTURE (final, uma só de cada)
`ai` (bin + symlink ~/.local/bin/ai + fish wrapper) → `agent/cli.py`
→ routing único (`routing.py`: route + wants_chat) → chat one-shot OU TaskManager → AgentRuntime
(PLAN com contexto dedup/fenced → EXECUTE com policy por risco → VALIDATE fail-biased → SELF-REVIEW 1×) →
TaskStore/EventLog (com `task.routed`)/ArtifactStore/Workspace por projeto; MCP via ToolSpec comum; `ai doctor` cruza LLM/embeddings/Qdrant/MCP/estado/tasks/workspaces.

## UNIVERSAL AI — como o `ai` decide
- Pergunta pura / `?` / "explica…" sem acção → **chat** (1 chamada LLM, contexto fenced se existir).
- Verbo de acção com sinais de domínio → **task agêntica**; rota mostrada ao utilizador.
- `--cap <domain>` força (e o UI mostra a forçada — bug corrigido).
- Híbridos: rota encadeada visível (ex.: `SECURITY + CODING`); o planner usa a mesma lista.

## ROUTER — regras e resultados
Regras: prioridade SECURITY>OSINT>OFFICE>DOCUMENTS>VISION>RESEARCH>LINUX>CODING; gate chat (acção vs pergunta); 0.077 ms/pedido medido. Resultados: 18/18 pedidos da missão correctos (incl. ambíguos "analisa este servidor e corrige o problema" → LINUX, "abre este PDF e faz um relatório" → DOCUMENTS, "faz isto no meu projeto" → AGENT/GENERAL). Fix de bug real: `findall` devolvia grupos em alternâncias multi-grupo — substituído por `finditer().group(0)`.

## MODELS
Sem alteração de configuração — a GPU não é alcançável do sandbox (ver Remaining Risks). Slots `AI_MODEL_CODING`/`AI_MODEL_PLANNER` prontos para A/B no host real; `ai doctor` já valida que os modelos configurados estão instalados.

## POLICY — autónomo vs confirmação
- **Autónomo**: todo o READ_ONLY; ler/criar/editar/reorganizar DENTRO do workspace; apagar ficheiros criados pela própria task; systemctl status/journalctl/ip/ss/df; py_compile.
- **Confirma**: escrita fora do workspace (symlinks resolvidos); delete de dados do utilizador; root/privileged (pacotes, serviços de escrita, kill, chmod, sysctl); external (curl/ssh/push); intérpretes e substituição de comandos (código arbitrário).

## SECURITY — findings e correcções desta missão
| Severidade | Finding | Estado |
|---|---|---|
| HIGH | `cat $(cmd)`/``cat `cmd` ``/`diff <(a) <(b)` classificados READ_ONLY/SAFE_WRITE (substituição executa código) | CORRIGIDO + testes |
| HIGH | ofuscação por aspas (`r''m -rf x`) evitava o regex DESTRUCTIVE | CORRIGIDO (normalização) + testes |
| MED | `--cap osint` mostrava rota re-classificada no UI (engano do utilizador) | CORRIGIDO + E2E |
| MED | veredicto PARTIAL com py_compile falhado escondia falha objectiva | CORRIGIDO (fail-biased) + testes |
| LOW | `$VAR` sozinho classifica SAFE_WRITE (opaco por natureza) | DOCUMENTADO fail-safe |
| INFO | task-created delete: provado que não abre fuga cross-project (teste dedicado) | COBERTO |

## PROMPT INJECTION
Fence multi-linha com neutralização de marcadores: testado com documentos que tentam fechar a fence cedo e reabri-la; frases maliciosas permanecem DADOS dentro da fence; system prompts (planner + chat) declaram a regra; tool-result injection permanece string no histórico (nunca instrução). Testes: `test_adversarial2.py::TestFenceMultiLine`, `TestToolResultInjection`; E2E cenário 14.

## MCP
Uma só camada (ToolSpec comum — revalidado). E2E cenário 15: registry com servidor inexistente → task conclui com tools locais (MCP nunca derruba o agente). `ai doctor` detecta binários MCP ausentes e `--fix` desactiva-os no registry (sem apagar). health/timeout/isolamento PID pré-existentes verificados por testes da missão 1 (incl. unshare/symlink).

## RAG / MEMORY
Isolamento por scopes re-verificado (suite da missão 1); dedupe global de chunks no `gather` (memória > documentos > RAG) implementado; Qdrant/túnel UM790 inacessíveis no sandbox → 20 testes de integração SKIPPED honestamente; `ai doctor` reporta o estado real do túnel.

## DOCUMENTS
Pipeline Docling pré-existente intacta (colecção própria, dedup, estados atómicos). Sandbox não tem PDF real + Qdrant: E2E usou TXT como proxy de documento (etiquetado MOCK) + INFO explícito para validação no host (`ai documents ingest <pdf>`). Proveniência (página/secção/ficheiro) preservada — nenhum teste a sacrificar.

## TASKS
Estados/controles pré-existentes (pause/cancel/resume/pending-confirmation com fingerprint) re-validados pelos E2E 11 e 13. `ai task list|show|resume|pause|cancel|archive|search` operacionais na CLI real.

## ARTIFACTS
E2E 12: write_file → registo no índice do workspace → listagem no output; índices legíveis verificados por `ai doctor`; confinamento de caminhos re-testado (escape/symlink).

## PERFORMANCE (medido nesta missão)
| Métrica | Valor |
|---|---|
| startup CLI (`ai --help`) | 83.9 ms |
| routing + gate | 0.077 ms/pedido |
| task.create (persist) | 0.18 ms |
| task.list (20 tasks) | 0.8 ms |
| suite completa | ~6.6 s |

Sem gargalos novos; overhead de self-review é apenas para tasks com validação falhada e conta para o orçamento de passos.

## TESTS
| Nível | Total | PASS | SKIPPED | MOCK | Notas |
|---|---|---|---|---|---|
| Unit (incl. adversarial 1+2, self-review, doctor, workstation) | 165 | 165 | 20* | — | *skipped = Qdrant/Docling/real-LLM (hermético) |
| Integration (RAG/memória/documents/MCP isol.) | incluído | 0 | 20 | — | executam no host real com túnel aberto |
| E2E runtime (mock LLM) | 5 cenários | 5 | 0 | 5 | missão 1, mantidos |
| E2E CLI real (`bin/ai`) | 32 checks | 32 | 0 | 21 MOCK + 11 REAL | nova nesta missão |
| Adversarial | 38 | 38 | 2 cond. | — | symlink skip se fs não suportar |

## REMAINING RISKS (reais)
1. **GPU/Ollama inalcançável do sandbox** — qualidade real dos modelos (qwen3.6:35b-a3b, CyberStrike, Qwen3-30B/UM790) não re-avaliada nesta missão; slots de modelo prontos mas não A/B testados.
2. **Qdrant/UM790 sem túnel no sandbox** — RAG/memory/documents reais não exercitados aqui; 20 testes esperam túnel.
3. **Interpreter-gate pode pedir confirmação em scripts legítimos frequentes** (fail-safe deliberado); mitigável com `--autonomy autonomous` por task.
4. **`$VAR` opaco** classifica SAFE_WRITE — mitigado pelo registo total e pela barreira de confirmação do runtime.

## DEFERRED WORK
- Delegação síncrona a subagentes (code/osint) — contrato pronto, execução por ligar.
- A/B de modelos por tarefa (precisa host com GPU).
- Benchmarks de ingestão Docling (precisa Qdrant real).

## FINAL VERDICT
**PARTIALLY READY** — com condições objectivas:
- **READY** para uso como entrada universal em: chat, coding (plan→fix→validate→repair), auditoria local, Linux read-only diagnostics, pesquisa/report local, gestão de tasks/artifacts, diagnóstico da plataforma (`ai doctor`). Evidência: 165 unit + 32 E2E CLI + adversarial 38 verde.
- **BLOQUEADO POR AMBIENTE** (não por código): RAG/memória/documentos reais e avaliação de modelos — requerem túnel UM790 e Ollama alcançável. Comando de validação no host real:
  ```bash
  cd ~/ai && python3 -m pytest tests/ -q && python3 tests/e2e_cli.py && ai doctor
  ```
  Se `ai doctor` mostrar LLM/QDRANT OK e a suite manter 185+ verdes, o veredicto passa a **READY** para a totalidade das capacidades.

# LUNA 2.0 — Matriz de maturidade e execução

**Baseline:** P1-C Fase 2 (`31ec974`, código `74ac16b`).
**Estado:** Fase 1 em curso.

| Subsistema | Estado atual | Evidência | Próximo gate |
|---|---|---|---|
| Task lifecycle / checkpoint | Implementado e testado | `TaskManager`, `TaskStore`, testes | snapshot de controlo |
| AuthorizationScope | Implementado e testado | `authorization.py`, `test_authorization*` | fuzz de scope |
| Mission | Implementado; binding adicionado | `missions.py`, `test_missions*` | auditoria de snapshot |
| Policy | Implementado e testado | `policy.py`, redteam | revisão adversarial |
| Runtime executor / P1-C | Implementado e testado | `runtime_exec.py`, suite P1-C | fallback openat2 |
| Leases / fingerprint | Implementado e testado | `test_execution_lease`, P1-C | MCP path audit |
| Sandbox / network | Implementado e testado | `runtime_exec`, `test_p1ab_sandbox` | cgroups/Landlock conforme host |
| Write-back | Implementado com limites | `test_p1a*` | transação adversarial |
| Verification / false COMPLETED | Implementado e testado | `validation.py`, mercados de estado | benchmark de falsos positivos |
| Team / delegation | Implementado e testado | `team.py`, L5 | avaliação de benefício real |
| Memory / RAG / documents | Implementado; Qdrant externo | `memory*`, `knowledge.py` | proveniência/obsolescência |
| Model gateway | Implementado como `LLM` + catálogo/broker | `llm.py`, L4 | fachada/capabilities explícitas |
| Resource governor | Implementado e testado | `governor.py`, L4.5 | métricas reais |
| Observability | EventLog/stores + snapshot `ai control` read-only | `control.py`, `doctor` | métricas agregadas |
| Session / teardown | Mission begin/end/verify; sem teardown de host | `session_cli.py` | verificação de limpeza sem operações destrutivas |
| Benchmarks L0–L4 | Runner de autonomia em `benchmarks/autonomy/runner.py`; benchmarks por missão continuam separados | `benchmark_m*`, `benchmarks/autonomy` | runner congelado |
| UI/approval surface | CLI + team progress | `cli.py` | estado/evidência unificados |

## Fases

- **Fase 1 (feita):** especificação, ADRs, binding de missão à task e regressões.
- **Fase 2 (parcial, feita):** snapshot de controlo read-only (`task`, missão ligada,
  budget, validação, passos, erros redigidos) e `ai control status|tasks`; sem alterar
  autoridade. Falta métricas agregadas e teardown verificável.
- **Fase 3:** hardening de execução e write-back com testes adversariais.
- **Fase 4:** Model Gateway/capabilities explícitas e métricas.
- **Fase 5:** Knowledge Plane com proveniência e obsolescência.
- **Fase 6:** avaliação de especialistas/delegação com benchmark.
- **Fase 7:** UI/approval, runner L0–L4, auditoria final.

## Regras

1. Nenhuma fase altera P1-C, main ou consolidação.
2. Todo o código novo tem teste que falha no baseline, quando aplicável.
3. A suite limpa é obrigatória; live LLM é uma evidência separada.
4. Nenhuma autonomia nova sem policy/scope/mission e verificação.
5. Um gate falhado bloqueia a fase, não o projeto inteiro.

## Evidência Fase 1 (worktree isolado)

- Suite limpa: `8404 passed, 32 skipped, 3473 subtests, 734.83s, EXIT 0`
  (`/tmp/opencode/luna2-full-clean-1.txt`).
- Testes dirigidos de missão/control/taskmanager/team/runtime/leases/MCP/P1-C: `268 passed`.
- Snapshot: `ai control status <task_id> --json` e `ai control tasks --limit N`;
  não inclui assinaturas, chave HMAC, prompts ou respostas.

## Evidência após correções LOW

- `tests/test_control_plane.py`: budget expõe limites; validation/scope_block são redigidos.
- Grupo dirigido: `269 passed`; log `/tmp/opencode/luna2-targeted-2.txt`, hash
  `80287242c3a7d20a4b79c9385c31a62fd0d69fbca55cd12002199815064a08f2`.
- Suite inicial da Fase 1: `8404 passed, 32 skipped, 3473 subtests, 734.83s, EXIT 0`
  (`/tmp/opencode/luna2-full-clean-1.txt`).
- Reexecução após alterações apenas de observabilidade: `8404 passed, 1 failed` — a
  única falha é `test_p1c_job_egress_e2e` com scopes `luna-job-*` presos no systemd de
  testes; não é uma falha de Control Plane/missão. O e2e já passou na suite inicial.
- Este facto limita o gate de regressão da Fase 1: o código de autoridade está coberto
  pelo grupo dirigido, mas a suite final pós-LOW não é verde. A fase seguinte deve
  estabilizar a limpeza de scopes antes de avançar.

## Job lifecycle stabilization (2026-11-05)

- Causa raiz demonstrada: o `_reaper` do `JobManager` fazia `return` quando o processo
  `systemd-run` terminava mas o scope `luna-job-*` ainda estava activo. O scope ficava
  residual; execuções seguintes podiam ficar `QUEUED`/presas.
- Correção: o reaper mata o scope próprio (`cg.kill`, com evidência `job.scope_cleanup`)
  antes de decidir sobre o lock/task. Não toca em scopes de outros jobs.
- Regressões: e2e de sucesso verifica que a unit real fica inactiva; novo e2e de falha
  do LLM (`test_job_scope_is_cleaned_after_llm_failure`) verifica cleanup após FAILED.
- Repetições do e2e: **5/5 pass** em execução isolada sequencial.
- Suite integral final: `8406 passed, 32 skipped, 3473 subtests, 747.23s, EXIT 0`.

## Gate Fase 2 fechado

- **Causa raiz:** `_reaper` devolvia sem cleanup quando o `systemd-run` terminava mas o
  scope `luna-job-*` ainda estava activo; scopes residuais deixavam jobs seguintes em
  `QUEUED`.
- **Correção:** cleanup explícito do scope próprio com `cg.kill`, evento
  `job.scope_cleanup`; só actua se o lock ainda pertence ao supervisor antigo
  (`supervisor_pid` capturado antes do `wait`), evitando TOCTOU com um resume.
- **Regressões:** e2e de sucesso verifica unit inactiva; novo e2e de falha do LLM
  verifica limpeza após `FAILED`.
- **Repetições:** 5/5 (`2 passed` cada), log `/tmp/opencode/luna2-job-e2e-5x.txt`,
  hash `fc51c1cc9f2fc373be6f3f4928afa5ede01483a1044a47d481110e8a38739597`.
- **Suite final:** `8406 passed, 32 skipped, 3473 subtests, 741.37s, EXIT 0`
  (`/tmp/opencode/luna2-full-clean-5.txt`).
- **Gate Fase 3:** pode fechar; não há scopes residuais após os runs.

- Hash do log da suite final (`/tmp/opencode/luna2-full-clean-5.txt`):
  `1a67e9ed1a91dff9a47e662f262780571fe31639b790fc3ec70dab8dfaf756e3`.
- Resíduo teórico: `owns_lock` compara PID, não starttime; no mesmo job é recuperável
  e não cruza jobs. Fica como hardening opcional da Fase 3.

## Fase A — fecho das lacunas residuais (2026-11-05)

- **Estado:** PARTIAL. Não fecha o gate enquanto WRITE-02 não for resolvido ou aceite.
- **Suite nova:** `tests/test_luna2_phase_a.py`, 14 passed, 0.35 s (fault injection por
  subprocesso com `os._exit`, concorrência/threads, FDs externos, fallback `openat2`
  forçado, fuzzing 300 paths + 120 markers, seeds `20261105`).
- **Fault injection:** crash depois do marker, do temp de dados, do exchange e do
  rename de delete; o source e os artefactos são inspeccionados e o GC repetido sem
  remover dados recuperáveis.
- **Fallback:** com `_OPENAT2=False`, traversal, symlink component e raiz trocada para
  fora das roots são recusados; boundary do source preservada.
- **Findings:** WRITE-02 MEDIUM aberto (crash após exchange aplica conteúdo sem
  checkpoint; sem journal write-ahead); WRITE-03 LOW documentado (escrita por FD antigo
  após exchange perde-se); INFO-01 LOW (cancelamento/timeout a meio do sync sem
  injeção dedicada).
- **Cobertura:** autorização/lease/boundary e integridade de ficheiros/diretórios
  VERIFIED no âmbito testado; atomicidade universal contra escritor não cooperativo
  continua NOT VERIFIED; fuzzing PARTIALLY VERIFIED (campanha curta).
- **Evidência:** `docs/architecture/LUNA-2.0-PHASE3-THREAT-MODEL.md`; log da suite nova
  e da suite integral no relatório da missão.
- **Pós-auditoria independente:** HIGH-01 corrigido (artefactos `.luna-*` excluídos da
  cópia) e MEDIUM-02 corrigido (`ensure_dir` aplica o modo ao diretório novo, não ao
  pai); 4 regressões em `tests/test_luna2_phase_a_findings.py`. Suites A+findings:
  **18 passed**; grupo write-back/GC: **68 passed**, exit 0; ruff verde. Gate continua
  **PARTIAL** (WRITE-02 aberto; suite integral com 24 falhas de ambiente).
- **HIGH-02 corrigido:** `WorkspaceSandbox.sync` revalida `dev/ino` do source root
  contra `fstat(src_fd)` no início e no fim; root renomeado/substituído falha fechado.
  Regressões: `test_sync_refuses_replaced_source_root` e
  `test_sync_detects_root_replaced_during_writeback`. Grupo relevante: **70 passed**.
  MEDIUM-03/MEDIUM-04/EVID-01 permanecem abertos.
- **MEDIUM-03/04 (hardening final):** o manager de runtime nasce ligado à task e às
  roots `(wd,)`; cada servidor tem uma `WorkspaceBinding` imutável (task, roots
  canónicas, `dev/ino`, fingerprint). `invoke` recusa roots diferentes, task diferente,
  workspace substituído ou trocado por symlink, e revalida o inode antes da lease e do
  write-back. `discover_tools`/`health` usam a mesma ligação e deixam de consultar
  `AI_WORKSPACE_ROOTS` quando o manager está ligado. `_drop`/`shutdown_all` preservam
  a identidade autorizada. O write-back MCP continua imediato após cada invoke de
  escrita; conflito devolve falha; `shutdown` não sincroniza se o workspace mudou.
- **WRITE-02 (mitigado, não transacional):** o receipt `.luna-writeback-*` é durável
  antes de qualquer mutação e regista workspace/`dev`/`ino`; a abertura recusa qualquer
  receipt pendente (mesmo de outro workspace) e o GC retém markers/temps enquanto o
  receipt existir. Não há replay/rollback automático; a resolução é manual e
  idempotente.
- **A2/A3/A4:** adicionados crash após marker, durante cleanup pós-exchange, antes do
  fim do receipt, SIGKILL antes do exchange, recuperação idempotente e concorrente;
  fallback `ENOSYS`/`EINVAL` em `open_root_beneath`, `EPERM`, FD fechado, identity
  anchoring e symlink component; timeout MCP sem write-back, lease expirada/de outra
  task, restart concorrente, GC concorrente. Ver matriz em
  `docs/architecture/LUNA-2.0-PHASE3-THREAT-MODEL.md`.
- **LOW-1 da revisão de segurança:** `GuardError` na revalidação de `/proc/self/fd` é
  embrulhado em `WorkspaceError`; regressão em `test_luna2_phase_a_findings.py`.
- **Limites preservados:** não há transação multi-ficheiro, não há atomicidade universal
  contra escritor externo, cancelamento cooperativo dentro de `sync` não existe
  (INFO-01), e a suite integral com exit 1 não é verde.



- **Suite integral (worktree, HEAD final de código):** `8413 passed, 12 failed,
  72 skipped, 3473 subtests, 955.53s, EXIT 1`
  (`/tmp/opencode/luna2-phaseA-full-5.txt`, SHA-256
  `6a0f637154cccc45b8fae8608069847a029fd437f26f506dba4519adad288e92`).
- **Classificação das 12 falhas:** 12/12 falham também na base `3a070e0`, isoladas,
  com a mesma assinatura (`/tmp/opencode/luna2-phaseA-failure-classification.json`).
  São ambiente: 5 por `sys.executable` da venv não montado no sandbox (rc=127),
  5 por rede MCP/bwrap com o mesmo venv no wrapper (rc=1), 2 por `systemd-run`/scope
  indisponível (task `QUEUED`). Nenhuma é regressão da Fase A, mas a suite continua
  **exit 1** e não é verde.
- **Gate:** PARTIAL/IMPLEMENTED_NOT_FULLY_VERIFIED até o auditor independente decidir
  sobre a excepção de ambiente e aprovar o HEAD exato.



## Fase 4 — Model Gateway e capabilities explícitas (2026-11-05)

- **Estado:** implementado; verificação dirigida e integração live local em CPU.
  Gate final sujeito a auditoria independente; suite integral ainda com as 12
  falhas ambientais conhecidas.
- **Fronteira:** `agent/model_gateway.py` (contratos tipados, catálogo/evidência,
  seleção determinística, budgets, concorrência, timeout/cancelamento, validação
  de output e observabilidade). `LLM` continua o adaptador HTTP; `LLM.complete`
  atravessa o gateway sem criar um segundo caminho de rede/autoridade.
- **Capabilities:** TEXT/VISION/EMBEDDINGS/MULTILINGUAL podem ser DECLARED;
  JSON/TOOLS/STREAMING/LONG_CONTEXT/DETERMINISTIC exigem VERIFIED. Unknown/STALE
  nunca são suportados; evidência é ligada a digest e fica STALE se o modelo mudar.
- **Budgets:** limites duros por pedido e por task, integrados com o `TaskBudget`
  assinado; concorrência global/por modelo; fallback limitado; sem reset por
  retry/fallback.
- **Privacidade:** provider externo deny-by-default; exige
  `AI_LLM_ALLOW_EXTERNAL=1`, `privacy=external_allowed` e adapter externo. Não há
  fallback local↔cloud silencioso.
- **Integração live:** Ollama CPU-only em `127.0.0.1:11435`, modelo
  `qwen3-vl:8b` (8.8B, Q4_K_M, digest `901cae73...`), `TEXT`/`VISION` reportados
  por `/api/show`; inferência através do gateway passou. O modelo de reasoning
  esgota o orçamento em prompts JSON/longos com 512 tokens — registado como
  limitação de capability, não como sucesso.
- **Não-objectivos:** providers cloud, streaming real, contagem exacta de tokens
  e troca automática de modelo por benchmark.
- **Docs:** `docs/architecture/LUNA-2.0-MODEL-GATEWAY.md`.

## Fase 4.1 — Model Gateway contract hardening (2026-11-05)

- **JSON/tools:** `InferenceRequest.caps()` deriva `JSON`/`TOOLS` de
  `json_schema`/`tools`; o caller não pode omitir a capability. Evidência
  DECLARED/STALE/UNSUPPORTED/UNKNOWN falha antes do dispatch; fallback respeita.
- **Truncagem:** `LLM.complete` levanta `LLMError(kind="truncated")`; `run()`
  marca `INCOMPLETE` com evento `llm.truncated`; team idem; sem retry; planner e
  next_action não recebem texto cortado como plano.
- **Temperatura:** `None` omite o campo (default do provider); valores finitos
  `[0,2]`; NaN/±inf/bool/string rejeitados sem `TypeError`.
- **Estado:** `last_inference` thread-local, limpo em `reset_telemetry` e
  `set_task_id`; falhas/timeouts substituem o resultado anterior; eventos
  duráveis não são apagados.
- **Testes:** gateway 84; dirigido 218; planner/executive/team 199; suite
  integral `8497 passed, 12 failed, 73 skipped, 3473 subtests`, 1001.66 s,
  EXIT 1 (as mesmas 12 falhas ambientais). Gate sujeito a auditoria independente.
- **Docs:** `docs/architecture/LUNA-2.0-PHASE4.1-EVIDENCE.md`.

## Fase 4.2 — fecho dos LOW do gateway (2026-11-06)

- **LOW-1:** normalização explícita de `ProviderResponse`/2-tuplo/3-tuplo no
  dispatch; `finish_reason` explícito prevalece sobre a heurística de tokens;
  formatos inválidos falham fechado. **LOW-2:** truncagem tem precedência sobre
  falha de validação e preserva a evidência secundária; runtime/team INCOMPLETE.
  **LOW-3:** `temperature: Optional[float]`.
- **Testes:** gateway 101; dirigido 235; planner/executive/team 200; suite
  integral `8514 passed, 12 failed, 73 skipped, 3473 subtests`, 952.65 s,
  EXIT 1 (as mesmas 12 falhas ambientais).
- **Docs:** `docs/architecture/LUNA-2.0-PHASE4.2-EVIDENCE.md`.

## Fase 7 — Interface, aprovação, runner e auditoria final (2026-11-07)

- **Estado:** **PASS — SOFTWARE SCOPE COMPLETE**; produção não demonstrada
  (limitação operacional externa, não defeito de software).
- **Formal:** L0–L4 é o contrato operacional normativo (`benchmarks/autonomy/LEVELS.md`);
  SPEC/MATURITY/GAP/ROADMAP alinhados. Não existe L5 e não foi inventado.
- **Interface:** `ai control status|tasks` expõe aprovação pendente, delegação,
  equipa, evidência, artefactos e resultado redigido, sem autoridade.
- **Aprovação:** fingerprint exacto, revalidação no resume, `human_only` não
  anulável por `--yes`/scope, `ai job approve` de uma ação; validação TTY real.
- **Runner live:** `qwen3.6:35b-a3b`, **9/9 L0–L4**, 25 993 tokens, 150.4 s,
  zero false completion.
- **Suite:** 8851 passed, 0 failed, 1 skipped, 3473 subtests, 806.54 s, exit 0;
  Docling temp-root corrigido sem tornar o mount read-only escrevível.
- **Decisão:** software scope fechado; produção/operação externa pendente.

## Fase 6 — Agentic avançado: especialistas, delegação e replanning (2026-11-07)

- **Estado:** PASS no âmbito formal; componentes existentes reutilizados e
  avaliados com benchmark comparativo determinístico.
- **Decisão:** single agent continua preferível para tarefas simples;
  delegação/especialistas só em ramos independentes; replanning limitado e
  fail-closed.
- **Evidência:** 467 testes adversarial/agentic passaram; benchmark em
  `LUNA-2.0-PHASE6-BENCH.json`; zero scope blocks não intencionais, ciclo
  estrutural detetado e rejeitado.
- **Limitações:** benchmark scripted (sem LLM real), cenário specialist sem o
  entregável `app.py`, suite integral NOT RUN.

## Delegação observável e qualificação final (2026-11-07)

- **Estado:** instrumentação implementada; decisão positiva/negativa e
  hierarquia passam a deixar eventos `delegation.decided` e `hierarchy.*`.
- **Invariante:** observabilidade não altera decisão, thresholds, autorização,
  scope, budget ou efeitos.
- **Evidência:** `LUNA-2.0-DELEGATION-OBSERVABILITY.md`; testes em
  `tests/test_l5_delegation.py::Observabilidade`.
- **Limitação:** o evento prova a decisão do runtime; a prova live end-to-end
  depende de modelo local disponível e é registada separadamente.

## Fase 5E — Observabilidade e avaliação (2026-11-07)

- **Estado:** implementada; G5E PASS no âmbito explícito (eventos, métricas,
  privacidade, ground truth e campanha real pequena), com limitações.
- **Entrega:** `knowledge_observability.py` (catálogo fechado, sink JSONL
  pseudonimizado, agregação e métricas de ranking), projecção read-only do
  AuditLog, CLI `ai knowledge metrics|eval`, datasets sintéticos e campanha
  Qdrant/bge-m3 em colecções temporárias.
- **Evidência:** `LUNA-2.0-PHASE5E-OBSERVABILITY.md` e
  `LUNA-2.0-PHASE5E-EVAL.json`; zero stale/future/cross leaks, conflito
  preservado 1.0, overhead 17.06 µs/evento.
- **Limitações:** corpus sintético pequeno, sem reranker/sparse, sem documentos
  reais, sem teste SIGKILL/rotação sob disco cheio, suite integral NOT RUN.

## Fase 5D — Memória e obsolescência (2026-11-07)

- **Estado:** implementada em worktree isolado a partir de `c812326`;
  **G5D verificado no âmbito explícito**, com limites de cobertura.
- **Entrega:** validade explícita (`valid_from`/`valid_until`), `last_verified_at`
  só com evidência, exclusão de stale/futuro na leitura, tombstone sem conteúdo
  no `forget` com verificação residual, conflitos persistidos no `meta` e
  bloqueio de downgrade automático de confiança.
- **Testes:** 18 novos (17 unitários + 1 integração real Qdrant/bge-m3);
  grupos memory/knowledge 378, epistemic/research 539, publication 95,
  auth/budget 111. Detalhe e limitações em
  `docs/architecture/LUNA-2.0-PHASE5D-EVIDENCE.md`.
- **Limitações:** crash/SIGKILL entre tombstone e delete, concorrência
  multi-processo e suite integral **NOT VERIFIED**; não há audit log central
  de memória nem eliminação física de recibos.

## Fase 5 — Knowledge Plane: desenho (2026-11-06)

- **Estado:** especificação concluída; **sem implementação**. Nenhuma alteração
  a código, serviços, índices ou documentos do utilizador.
- **Base:** `e025244` (Fase 4.2). Branch de desenho:
  `evolution/luna-2.0-phase5-knowledge-plane`.
- **Mapa real:** `knowledge.py` (Qdrant denso+sparse+RRF+rerank, scopes,
  fence), `qstore.py` (escrita/embedding), `memory.py` +
  `memory_governance.py` (tipos/confiança/estado/TTL/dedup/conflito),
  `documents.py` (Docling via executor, hash, manifesto/versão activa),
  `context.py`/`context_compiler.py` (precedência, tiers, orçamento, fence),
  `epistemic.py` (claims/evidência/TTL/contradições), `runtime.py`
  (`gather`/`context.gathered`).
- **Lacunas principais:** proveniência uniforme/linhagem, validade temporal
  explícita, histórico de versões, quarentena/ingestão adversarial, filtros de
  confiança/validade, citações estáveis, contradições no retrieval,
  observabilidade de ingestão/indexação/invalidação, integridade de índice,
  multi-tenant.
- **Decisões propostas:** `ProjectBinding` autoritativo (path+owner+MAC);
  SQLite para metadados/linhagem; Qdrant existente para vetores;
  bge-m3/sparse/rerank existentes; object store no state; trust class separada
  de relevância; contradições preservadas; envelope de contexto estruturado e
  parseable com citações; MAC/hash-chain + AuditLog.
- **Baseline de testes actuais:** 176 passed, 31 skipped (Qdrant/embed/docling
  live indisponíveis), 41 subtests.
- **Entregáveis:** `LUNA-2.0-KNOWLEDGE-PLANE.md`, `...-THREAT-MODEL.md`,
  `...-DATA-MODEL.md`, `...-ACCEPTANCE.md`, ADRs 0005/0006/0007.
- **Security review (desenho):** encontrou HIGH-1 (spoofing de `project_id` via
  `.ai-project`/`--project` sem binding autoritativo) e HIGH-2 (promoção de
  memória podia fazer SUPERSEDE sem comparar confiança), além de inconsistências
  de estados e de integridade de proveniência. O desenho foi corrigido com
  `ProjectBinding` (path+owner+MAC), regra de confiança antes de SUPERSEDE,
  enum único de ingestão, MAC/hash-chain + `AuditLog`, envelope parseable e
  termo canónico `CONTRADICTED`. Nada foi implementado.
- **Gate:** desenho sujeito a re-review de segurança e auditoria independente; a
  implementação só começa após aprovação e com gates 5A–5E.

## Fase 5A — ProjectBinding e proveniência (2026-11-06)

- **Estado:** 5A implementada com feature flag OFF; 5B–5E não iniciadas.
- **ProjectBinding:** identidade derivada de owner+root canónico, scopes/task,
  inode, expiração, key_id e MAC HMAC; chave em
  `state_root/authorization/knowledge.key` (0600), fora da base. `.ai-project`,
  `--project` e payloads são sugestões; verificação falha fechada.
- **Schema:** SQLite WAL em `state/knowledge/knowledge.db` com identidades,
  bindings, sources, documents, versions, chunks, evidence e audit_log;
  migração v1 transaccional, idempotente, não destrutiva.
- **AuditLog:** append-only por API/triggers, hash-chain + MAC + âncora externa
  `knowledge.audit.head`; deteta alteração, remoção, lacuna/reordenação e
  inserção forjada (dentro do limite de confiança da chave local).
- **Flag:** `AI_KNOWLEDGE_PLANE` default 0; nenhum caminho de retrieval/runtime
  importa os novos módulos. Nenhuma ingestão/indexação/embedding.
- **Testes:** 5A 42 + grupo knowledge/memory/documents/epistemic 149 = 191 passed,
  25 skipped (live Qdrant/embed/docling). Suite integral: 8556 passed, 12
  failed, 73 skipped, 3473 subtests, 962.99 s, EXIT 1 (as mesmas 12 falhas
  ambientais). Gate sujeito a auditoria independente.
- **Limite:** chave local no mesmo uid; SQLite não é imutável contra admin/chave.

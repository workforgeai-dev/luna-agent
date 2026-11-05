# LUNA 2.0 — Fase 3: threat model de execução e write-back

**Estado:** Fase A (fecho de lacunas residuais) — PARTIAL, com finding MEDIUM aberto.
**Base:** P1-C `31ec974`/`74ac16b` + LUNA 2.0 `3a070e0` (código `d90c2e4`).
**Data da revisão:** 2026-11-05.

## Ativos

- workspace do projeto e ficheiros originais;
- state root, checkpoints, leases, chaves HMAC;
- credenciais, HOME, documentos e memória;
- resultados e evidência usados para declarar conclusão.

## Fronteiras

- Control Plane: Policy → Scope → Mission → executor.
- `RuntimeExecutor`/`WorkspaceSandbox` são a única via de execução.
- A task nunca recebe mounts do state root; o worker de controlo recebe apenas
  subdiretórios RO/RW justificados.
- O write-back é a única passagem da cópia privada para o workspace original.

## Cenários adversariais

1. symlink trocado entre validação e captura (TOCTOU);
2. hardlink para ficheiro externo;
3. FIFO/device/socket no workspace;
4. ficheiro removido/substituído entre captura e write-back;
5. escritor externo concorrente durante o write-back;
6. crash entre rename e checkpoint;
7. cancelamento/timeout com processos descendentes;
8. lease reutilizada ou request fingerprint alterado;
9. path com `..`, Unicode, case folding ou prefixo enganador;
10. workspace root substituído por symlink;
11. resultado que parece sucesso mas não satisfaz o critério;
12. journal/limpeza que falha parcialmente.

## Invariantes de aceitação

- Nenhum caminho fora do workspace original é escrito.
- O state root e credenciais não são acessíveis pela task.
- Conflitos são detetados e preservados; nunca sobrescritos em silêncio.
- Um crash não deixa efeitos aplicados sem checkpoint verificável.
- Cleanup é idempotente e não termina recursos de outro job.
- Falha de cleanup não é reportada como sucesso.
- `COMPLETED` exige evidência; falhas/limitações ficam explícitas.

## Inventário de write-back (código real)

| Caminho | Autorização | Lease / fingerprint | Boundary | Atomicidade | Concorrência | Evidência |
|---|---|---|---|---|---|---|
| `RuntimeExecutor._finish_workspace` → `WorkspaceSandbox.close/sync` | Policy + scope + mission | lease/request fingerprint | source FD + openat2/dirfd | CAS renameat2; conflito preserva | baseline hash/inode/ctime | P1-C, P1-A3, suites |
| ficheiros regulares na cópia | task workspace | executor | `_parent` + `O_NOFOLLOW` | `atomic_update` | hash/CAS pós-exchange | testes P1-A3 + Fase A |
| diretórios novos | task workspace | executor | `ensure_dir` relativo a FD | mkdir/rmdir | conflito se não vazio | Fase 3 + Fase A |
| diretórios removidos | task workspace | executor | `rmdir_at` relativo a FD | rmdir não recursivo | conteúdo externo -> conflito | WRITE-01 + Fase A |
| symlinks internos | task workspace | executor | `_sync_symlink` + `symlink_at` | sem substituir path existente | alvo externo/absoluto recusado | testes P1-A2/A3 |
| hardlinks | task workspace | executor | copy recusa `nlink>1`; atomic recusa | CAS | inode externo -> conflito | testes P1-A2/A3 |
| FIFO | task workspace | executor | `mkfifo` + `fifo_at` | renameat2 CAS | tipo especial -> conflito | testes P1-A3 |
| deletes | task workspace | executor | `atomic_delete` | rename para trash + CAS | repõe/preserva em conflito | testes P1-A3 + Fase A |
| MCP servers | gestor + policy | lease por invoke | WorkspaceSandbox | mesmo write-back | conflito/no spawn | testes MCP/P1-A |
| Jobs worker | supervisor + lease | `jobs` lease | state RO + subdirs RW | scope cleanup | scopes próprios | e2e Jobs/P1-C |
| checkpoints/stores | TaskManager | task/checkpoint key | state root | atomic write/rename | locks | suite |
| GC markers | operador/GC | n/a | FD traversal, sem symlink | rename/lock | preserva conflitos | P1-A3.3 + Fase A |

## Findings

| ID | Severidade | Estado | Finding | Causa | Correção / tratamento |
|---|---|---|---|---|---|
| WRITE-01 | MEDIUM (integridade) | fechado | diretório removido na cópia continuava no source | `sync` criava diretórios mas não removia baseline ausentes | `rmdir_at` relativo a FD, só vazio; conteúdo externo -> conflito |
| JOB-01 | MEDIUM (cleanup) | fechado | scope Job residual após saída do systemd-run | `_reaper` retornava com scope activo | cleanup `cg.kill` do scope próprio |
| JOB-02 | LOW (TOCTOU) | fechado | reaper podia matar scope novo de resume | lock lido após wait | capture PID/starttime; só limpa se o lock ainda é do supervisor |
| MEDIUM-03 | MEDIUM (autorização) | fechado no âmbito testado | `McpManager._workspace(server)` podia divergir das roots do request; descoberta/health usavam `roots_from_env` | `WorkspaceBinding` liga task, roots canónicas, inode e fingerprint; manager de runtime nasce ligado a `(wd,)`; roots/task/inode diferentes falham fechado; descoberta/health usam a mesma ligação |
| MEDIUM-04 | MEDIUM (durabilidade) | fechado | write-back MCP diferido podia ser descartado em `_drop`/restart após sucesso | sync só no fecho, conflitos só em evento | sync imediato após invoke de escrita; conflito devolve falha; servidor reinicia com baseline fresco; shutdown revalida a identidade antes do sync |
| WRITE-02 | MEDIUM (recuperação) | mitigado, não transacional | crash depois do exchange deixa o conteúdo novo aplicado no source sem checkpoint | o write-back não tem journal write-ahead nem rollback ligado à confirmação do checkpoint | receipt `.luna-writeback-*` durável antes de qualquer mutação, com workspace/dev/ino; abertura recusa receipt pendente; GC retém artefactos enquanto o receipt existe. Sem replay/rollback automático. |
| WRITE-03 | LOW (limitação) | documentado | escrita de um escritor externo por FD antigo, depois do exchange, perde-se no inode desligado | substituição por rename é atómica para o pathname, não para FDs abertos | caracterizado em `test_external_fd_write_after_exchange_is_lost_documented_limitation`; não é conflito detectável. Atomicidade universal contra escritor não cooperativo continua NOT VERIFIED. |
| INFO-01 | LOW | aberto | crash durante remoção de temp/cleanup e cancelamento/timeout a meio do `sync` não têm injeção dedicada | `sync` é síncrono e não aceita cancelamento | coberto apenas por crash nos pontos de commit; documentado como lacuna de teste. |

## Fase A — fault injection e concorrência

Suite `tests/test_luna2_phase_a.py` (14 testes, 0.35 s, `14 passed`):

- **Fault injection real:** o filho corre `WorkspaceSandbox.create` + `sync` reais e
  chama `os._exit(77)` no ponto escolhido, sem `finally`/cleanup. Pontos exercitados:
  depois do marker, depois do temp de dados, depois do exchange, depois do rename de
  delete.
- **Recuperação:** após cada crash, o pai verifica o source, a existência de
  `.luna-sync-*`/`.luna-delete-*`/`.luna-artifact-*`, e corre `gc_artifacts(min_age=0)`
  duas vezes; nenhum dado recuperável é removido e a operação não é repetida.
- **Concorrência:** duas sandboxes no mesmo source (threads, ficheiros distintos) sem
  remoções cruzadas; dois writers no mesmo alvo — o segundo recebe conflito CAS e o
  conteúdo do primeiro é preservado; workspaces distintos não se cruzam.
- **FDs externos:** alteração de hash antes do exchange -> conflito e conteúdo externo
  preservado; rename externo -> conflito; escrita por FD antigo depois do exchange ->
  perda documentada (WRITE-03).
- **Fallback openat2:** `_OPENAT2=False` força a travessia componente-a-componente;
  traversal (`../`, absoluto, `//`, `./`) recusado; componente substituído por symlink
  -> conflito, destino externo intacto; raiz trocada por symlink para fora das roots
  autorizadas -> recusa.
- **Fuzzing determinístico:** 300 paths (seed `20261105`, componentes incluindo `..`,
  vazio, Unicode, 250 chars) — zero escapes; 120 markers aleatórios (seed `20261105`)
  — markers inválidos/foreign retidos, `.luna-sync-*`/`.luna-delete-*` sem marker
  retidos, symlink não seguido, alvo externo intacto.

Limites: não é uma campanha contínua (não há cobertura exaustiva); não houve SIGKILL a
meio de uma syscall; cancelamento/timeout a meio do `sync` não é injetado (INFO-01).

## Testes adversariais existentes

- `tests/test_luna2_writeback_adversarial.py`: diretório removido vazio; conteúdo
  externo preservado; `../` relativo ao FD recusado; symlink externo após captura;
  `close(sync=False)` remove cópia.
- Baseline `31ec974` para WRITE-01: o teste de remoção de diretório falha
  (`dir` continua no source).

## Gate Fase A (estado após hardening MEDIUM-03/A2/A3/A4)

- Autorização/lease/boundary: **VERIFIED** nos caminhos testados. O manager ligado a
  uma task usa uma `WorkspaceBinding` imutável (task, roots, inode, fingerprint); a
  sandbox, a guarda, a lease e o write-back verificam a mesma identidade.
- Integridade de ficheiros/diretórios: **VERIFIED** para os cenários cobertos.
- Crash/recovery: **PARTIALLY VERIFIED**. WRITE-02 está mitigado por receipt durável
  write-ahead com identidade de workspace; a abertura falha fechada e não há replay
  automático. Não é uma transação multi-ficheiro e não há rollback automático.
- Atomicidade universal contra escritor externo não cooperativo: **NOT VERIFIED**;
  CAS limita a janela e preserva conflito, mas não é transação universal.
- `openat2` fallback: **VERIFIED** para `ENOSYS`/`EINVAL`/`E2BIG`, traversal, symlink,
  `EPERM` e descritor inválido nos testes; não é uma prova de equivalência para todos
  os erros de syscall.
- Fuzzing: **PARTIALLY VERIFIED** (campanha determinística curta, não contínua).
- Cleanup: **VERIFIED** para Jobs, cópias privadas e GC concorrente; o GC retém
  artefactos enquanto existe um receipt de write-back pendente.
- Suite integral: ver evidência final. Uma suite com exit 1 não é verde; falhas de
  ambiente têm de ser classificadas e aceites pelo auditor independente.

**Conclusão da fase:** PARTIAL até auditoria independente do HEAD exato. O gate não
fecha por auto-declaração do implementador.

## Adenda pós-auditoria independente (base `b835a5e` → HEAD)

A auditoria independente encontrou dois defeitos não identificados pelo implementador,
ambos corrigidos com regressões próprias em `tests/test_luna2_phase_a_findings.py`:

- **HIGH-01 (corrigido):** `.luna-artifact-*`/`.luna-sync-*`/`.luna-delete-*` do source
  eram copiados para o workspace da task; se a task os apagasse, o `sync` removia-os
  como baseline, destruindo a evidência de recuperação. `WorkspaceSandbox._copy` passou
  a excluí-los. Regressão: `test_recovery_artifacts_are_not_exposed_to_the_task`.
- **MEDIUM-02 (corrigido):** `ensure_dir` fazia `fchmod` no **pai** em vez de aplicar o
  modo ao diretório novo, alterando metadata do workspace original. Agora aplica
  `chmod(name, mode, dir_fd=parent, follow_symlinks=False)` ao novo diretório.
  Regressão: `test_sync_new_directory_preserves_source_parent_mode`.
- **LOW-01 (corrigido):** o texto acima dizia “depois do marker”; a injeção real é
  depois do temp de dados, do exchange e do rename de delete. Crash entre marker e temp
  e antes do exchange não está injetado (permanece em INFO-01).
- **LOW-03 (corrigido):** `test_fallback_actually_traverses_and_refuses_symlink_component`
  exercita `_openat2_dir`/`_parent` com `_OPENAT2=False`, não apenas recusas de
  `_parts`/allowlist.

Estado: suites dirigidas e write-back/GC/MCP = **134 passed** (5 falhas ambientais de
rede MCP). WRITE-02 está **mitigado por fail-closed**: `sync` escreve um receipt
`.luna-writeback-*` durável antes de qualquer mutação e só o remove no fim; após crash,
`WorkspaceSandbox.create` recusa o workspace até resolução manual, sem replay
automático nem falso sucesso. Não há rollback automático multi-ficheiro; a janela entre
o fim do sync e o checkpoint continua coberta pela recuperação de passo RUNNING
(FAILED, nunca COMPLETED). Gate continua **PARTIAL** até auditoria final.

## Matriz de rastreabilidade (Fase A final)

| Requisito / finding | Invariante | Implementação | Teste de regressão / adversariais | Estado |
|---|---|---|---|---|
| HIGH-01 | artefactos de recuperação não chegam à task | `workspace._copy` exclui `.luna-*` | `test_recovery_artifacts_are_not_exposed_to_the_task` | fechado |
| HIGH-02 | root substituído não recebe sucesso | `sync._root_matches` início/fim | `test_sync_refuses_replaced_source_root`, `test_sync_detects_root_replaced_during_writeback` | fechado |
| MEDIUM-02 | criar diretório não altera o pai | `safefs.ensure_dir` chmod no novo dir | `test_sync_new_directory_preserves_source_parent_mode` | fechado |
| MEDIUM-03 | autorização, sandbox e write-back no mesmo workspace/task/inode | `WorkspaceBinding` + manager ligado em `runtime.py`; `_binding` recusa roots/task diferentes; `binding.verify()` antes da lease e do sync | `test_binding_rejeita_root_extra_do_pedido`, `test_binding_rejeita_task_diferente`, `test_binding_rejeita_workspace_substituido`, `test_binding_rejeita_workspace_trocado_por_symlink`, `test_binding_sobrevive_a_drop_e_shutdown`, `test_binding_recusa_workspace_fora_das_roots_no_write`, `test_binding_roots_invalidas_falham_fechado`, `test_discovery_com_manager_ligado_nao_usa_env`, `test_shutdown_nao_faz_writeback_se_workspace_mudou`, `test_roots_do_request_nao_sao_substituidas_pelo_env` | fechado no âmbito testado |
| MEDIUM-04 | write confirmado é durável; conflito falha | sync imediato por invoke; `_drop`/shutdown revalidam binding; conflito devolve falha | `test_rw_escreve_na_copia_e_sincroniza_no_fecho`, `test_conflito_externo_nao_e_sobrescrito`, `test_drop_sem_sync_nao_descarta_write_confirmado`, `test_shutdown_nao_faz_writeback_se_workspace_mudou` | fechado |
| WRITE-02 | crash não é sucesso; recovery fail-closed/idempotente | receipt write-ahead com workspace/dev/ino; abertura recusa pendente; GC retém evidência | `test_crash_after_exchange...`, `test_crash_before_exchange...`, `test_crash_after_marker...`, `test_crash_during_post_exchange_cleanup...`, `test_crash_after_cleanup_before_receipt_end...`, `test_sigkill_during_exchange...`, `test_recovery_after_interrupted_writeback_is_idempotent`, `test_concurrent_recovery_attempts_fail_closed`, `test_receipt_is_bound_to_workspace_identity` | mitigado, não transacional |
| A2 fault injection | crash nos pontos de commit não produz falso sucesso | subprocessos reais (`os._exit`/SIGKILL) e estado do source inspeccionado | testes acima + `test_crash_after_temp...`, `test_crash_after_delete_rename...`, `test_renameat2_unsupported...` | parcial: timeout MCP coberto; cancelamento a meio do `sync` não tem injeção dedicada (INFO-01); terminação de supervisor fica no âmbito Jobs |
| A3 fallback/erros | fallback não enfraquece confinamento e falha fechado | `_openat2_dir` cai para travessia NOFOLLOW em ENOSYS/EINVAL/E2BIG; EPERM/EBADF propagam | `test_open_root_beneath_falls_back_on_enosys_einval`, `test_fallback_eperm_does_not_write_or_leave_artifacts`, `test_fallback_closed_fd_fails_closed`, `test_fallback_descriptor_anchors_identity_after_path_replace`, `test_fallback_symlink_component_cannot_escape`, `test_openat2_syscall_errors_fall_back_or_fail_closed`, testes `_fallback_openat2_*` | verificado nos erros injetados; equivalência total não provada |
| A4 concorrência | overlap real não perde dados nem aceita lease alheia | barrier/threads, sandbox por operação, CAS, binding e lease por invoke | `test_concurrent_same_target_exactly_one_wins`, `test_two_sandboxes_same_target_second_is_conflict`, `test_two_concurrent_sandboxes_do_not_delete_each_other`, `test_distinct_workspaces_do_not_cross_write`, `test_restart_while_another_operation_completed_is_conflict`, `test_competing_cleanup_never_removes_active_sandbox`, `test_concurrent_recovery_attempts_fail_closed`, `test_lease_de_outra_task_e_recusada`, `test_lease_expirada_e_recusada`, `test_timeout_nao_faz_writeback_nem_reporta_sucesso` | verificado nos cenários testados; todas as combinações não estão cobertas |
| WRITE-03 | FD antigo após exchange | limitação de rename | `test_external_fd_write_after_exchange_is_lost_documented_limitation` | documentado |
| LOW-1 | exceção de guarda na reabertura do inode | `GuardError` de `validate_workspace(/proc/self/fd/...)` propagava cru | embrulhado em `WorkspaceError`; manager inclui `GuardError` nos `except` | `test_guard_error_on_reopened_inode_is_wrapped_as_workspace_error` | fechado |
| INFO-01 | cancelamento/timeout a meio do `sync` | não há cancel cooperativo dentro do `sync`; SIGKILL e timeout MCP cobertos | `test_sigkill_during_exchange...`, `test_timeout_nao_faz_writeback...` | parcial/documentado |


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
| MEDIUM-03 | MEDIUM (autorização) | fechado | `McpManager` autorizava em `self.wd` e escrevia em `server.cwd` | duas identidades de workspace | `_workspace(server)` único para lease, guarda, sandbox e write-back; lease de outro workspace é recusada |
| MEDIUM-04 | MEDIUM (durabilidade) | fechado | write-back MCP diferido podia ser descartado em `_drop`/restart após sucesso | sync só no fecho, conflitos só em evento | sync imediato após invoke de escrita; conflito devolve falha; servidor reinicia com baseline fresco |
| WRITE-02 | MEDIUM (recuperação) | **aberto** | crash depois do exchange deixa o conteúdo novo aplicado no source sem checkpoint | o write-back não tem journal write-ahead nem rollback ligado à confirmação do checkpoint | demonstrado por `test_crash_after_exchange_never_reports_success_and_preserves_both`; recuperação posterior não consegue distinguir "task completou a escrita" de "crash a meio". Mitigação atual: o worker que morre não reporta sucesso; o operador vê artefactos `.luna-sync-*`/`.luna-artifact-*` retidos. Não há rollback automático. |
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

## Gate Fase A

- Autorização/lease/boundary: **VERIFIED** nos caminhos testados.
- Integridade de ficheiros/diretórios: **VERIFIED** para os cenários cobertos.
- Crash/recovery: **PARTIALLY VERIFIED**; WRITE-02 aberto (efeito aplicado sem
  checkpoint). Não há journal transacional.
- Atomicidade universal contra escritor externo não cooperativo: **NOT VERIFIED**;
  CAS limita a janela e preserva conflito, mas não é transação universal.
- `openat2` fallback: **VERIFIED** para traversal/symlink/ancestral nos testes; a
  equivalência não cobre todos os erros de syscall.
- Fuzzing: **PARTIALLY VERIFIED** (campanha determinística curta, não contínua).
- Cleanup: **VERIFIED** para Jobs e cópias privadas.

**Conclusão da fase:** PARTIAL. O gate não fecha enquanto WRITE-02 (ou a sua aceitação
explícita como limitação) não for tratado. Não integrar na main.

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

| Requisito / finding | Invariante | Implementação | Teste | Estado |
|---|---|---|---|---|
| HIGH-01 | artefactos de recuperação não chegam à task | `workspace._copy` exclui `.luna-*` | `test_recovery_artifacts_are_not_exposed_to_the_task` | fechado |
| HIGH-02 | root substituído não recebe sucesso | `sync._root_matches` início/fim | `test_sync_refuses_replaced_source_root`, `..._during_writeback` | fechado |
| MEDIUM-02 | criar diretório não altera o pai | `safefs.ensure_dir` chmod no novo dir | `test_sync_new_directory_preserves_source_parent_mode` | fechado |
| MEDIUM-03 | lease/guard/sandbox/write-back na mesma identidade | `_workspace(server)` + `workspace_roots`/`state_roots` do `ToolContext`; roots ausentes/mismatch falham fechado | `test_lease_da_task_nao_autoriza_write_no_server_cwd`, `test_roots_do_request_nao_sao_substituidas_pelo_env` | fechado no âmbito testado |
| MEDIUM-04 | write confirmado é durável; conflito falha | sync imediato por invoke; `_drop` não descarta; conflito devolve falha | `test_rw_..._imediatamente`, `test_drop_sem_sync_nao_descarta_write_confirmado`, `test_conflito_externo...` | fechado |
| WRITE-02 | crash não é sucesso; recovery idempotente/fail-closed | receipt `.luna-writeback-*` write-ahead; abertura recusa receipt pendente | 4 testes de crash + `test_successful_sync_removes_receipt` | mitigado, não transacional |
| A2 fault injection | pontos críticos cobertos | subprocessos reais com `os._exit` | antes/depois do exchange, temp, delete, recovery/GC | parcial (cancel/timeout ausentes) |
| A3 fallback/erros | ENOSYS/EINVAL e concorrência | fallback dirfd + validação de erro | `test_openat2_syscall_errors_fall_back_or_fail_closed`, `test_concurrent_same_target_exactly_one_wins` | parcial (timeout/cancel ausentes) |
| A4 openat2 | fallback não reduz segurança | `_OPENAT2=False` exercita `_open_dir`/`_parent` | testes de fallback e symlink component | parcial (equivalência total não provada) |
| WRITE-03 | FD antigo após exchange | limitação de rename | teste de caracterização | documentado |
| INFO-01 | cancel/timeout a meio do sync | não injetado | — | aberto/documentado |


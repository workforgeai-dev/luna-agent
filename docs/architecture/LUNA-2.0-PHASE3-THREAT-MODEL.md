# LUNA 2.0 — Fase 3: threat model de execução e write-back

**Estado:** preparação, sem implementação de alterações de execução.
**Base:** P1-C `31ec974`/`74ac16b` + LUNA 2.0 `fee5b07`.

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

## Plano incremental

1. inventário dos caminhos de write-back e das garantias atuais;
2. testes adversariais que falhem no baseline;
3. correção mínima por invariante;
4. repetição sob concorrência, timeout e crash;
5. auditoria independente e benchmark de integridade.

Não iniciar alterações enquanto o contrato e os testes de regressão não estiverem
definidos. Não integrar na main.

## Inventário de write-back (código real)

| Caminho | Autorização | Lease / fingerprint | Boundary | Atomicidade | Concorrência | Evidência |
|---|---|---|---|---|---|---|
| `RuntimeExecutor._finish_workspace` → `WorkspaceSandbox.close/sync` | Policy + scope + mission | lease/request fingerprint | source FD + openat2/dirfd | CAS renameat2; conflito preserva | baseline hash/inode/ctime | P1-C, P1-A3, suites |
| ficheiros regulares na cópia | task workspace | executor | `_parent` + `O_NOFOLLOW` | `atomic_update` | hash/CAS pós-exchange | testes P1-A3 |
| diretórios novos | task workspace | executor | `ensure_dir` relativo a FD | mkdir/rmdir | conflito se não vazio | novo teste adversarial |
| diretórios removidos | task workspace | executor | `rmdir_at` relativo a FD | rmdir não recursivo | conteúdo externo -> conflito | novo teste + baseline fail |
| symlinks internos | task workspace | executor | `_sync_symlink` + `symlink_at` | sem substituir path existente | alvo externo/absoluto recusado | testes P1-A2/A3 |
| hardlinks | task workspace | executor | copy recusa `nlink>1`; atomic recusa | CAS | inode externo -> conflito | testes P1-A2/A3 |
| FIFO | task workspace | executor | `mkfifo` + `fifo_at` | renameat2 CAS | tipo especial -> conflito | testes P1-A3 |
| deletes | task workspace | executor | `atomic_delete` | rename para trash + CAS | repõe/preserva em conflito | testes P1-A3 |
| MCP servers | gestor + policy | lease por invoke | WorkspaceSandbox | mesmo write-back | conflito/no spawn | testes MCP/P1-A |
| Jobs worker | supervisor + lease | `jobs` lease | state RO + subdirs RW | scope cleanup | scopes próprios | e2e Jobs/P1-C |
| checkpoints/stores | TaskManager | task/checkpoint key | state root | atomic write/rename | locks | suite |
| GC markers | operador/GC | n/a | FD traversal, sem symlink | rename/lock | preserva conflitos | P1-A3.3 |

## Findings da Fase 3

| ID | Severidade | Finding | Causa | Correção |
|---|---|---|---|---|
| WRITE-01 | MEDIUM (integridade) | diretório removido na cópia continuava no source | `sync` criava diretórios mas não removia baseline ausentes | `rmdir_at` relativo a FD, só vazio; conteúdo externo -> conflito |
| JOB-01 | MEDIUM (cleanup) | scope Job residual após saída do systemd-run | `_reaper` retornava com scope activo | cleanup `cg.kill` do scope próprio |
| JOB-02 | LOW (TOCTOU) | reaper podia matar scope novo de resume | lock lido após wait | captura PID/starttime e só limpa se lock ainda é do supervisor |
| INFO | LOW | `openat2` fallback e crash journal não foram exercitados | ambiente | documentado; fail-closed onde aplicável |

## Testes adversariais

- `tests/test_luna2_writeback_adversarial.py`:
  - diretório removido vazio -> source removido;
  - diretório removido com conteúdo externo -> preservado/conflito;
  - symlink externo criado após captura -> conflito;
  - `../` relativo ao FD -> recusado;
  - `close(sync=False)` remove cópia.
- Baseline `31ec974` para WRITE-01: o teste de remoção de diretório falha
  (`dir` continua no source). Log e hash abaixo.
- Regressões P1-A2/A3/GC, P1-C, leases e full suite verdes.

## Evidência

- Full: `/tmp/opencode/luna2-phase3-full-1.txt` — `8411 passed, 32 skipped,
  3473 subtests, 749.80s, EXIT 0`,
  hash `708dc8696fa3c1e6a18caf3a5ae9fb97aebac962846f42e2eadb8fe010628139`.
- Baseline WRITE-01: `/tmp/opencode/luna2-baseline-dir.txt` — `1 failed`,
  hash `44de175ef0dacefbbcaf15050bd3d375d66cc2609b1a4cfc1d29270581ad63fd`.

## Gate

- Autorização/lease/boundary: **VERIFIED** nos caminhos testados.
- Integridade de ficheiros/diretórios: **VERIFIED** para os cenários cobertos.
- Atomicidade universal contra escritor externo não cooperativo: **NOT VERIFIED**;
  CAS limita a janela e preserva conflito, mas não é transação universal.
- `openat2` fallback: **PARTIALLY VERIFIED**; suite exercita dirfd, não uma falha
  aberta do fallback.
- Cleanup: **VERIFIED** para Jobs e cópias privadas.

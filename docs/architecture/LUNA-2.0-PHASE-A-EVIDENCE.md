# LUNA 2.0 — Fase A: evidência de fecho

**Base:** `3a070e0` (`3a070e02c1cb38454ce86dc44f8704c2a9773b18`)
**Branch:** `evolution/luna-2.0-phaseA-hardening`
**Worktree:** `/home/elromeu/ai-worktrees/luna-2.0-phaseA-verify`
**Âmbito:** apenas Fase A. Sem push, merge, rebase, deploy ou alteração de branches protegidas.

Este documento liga cada requisito ao código, ao teste e ao log. Números de suite e
hashes são preenchidos a partir dos comandos listados; um exit code diferente de 0
não é apresentado como verde.

## 1. Correções desta iteração

| Área | Ficheiro | Alteração |
|---|---|---|
| MEDIUM-03 | `agent/mcp/workspace.py` | `WorkspaceBinding` imutável: task, roots canónicas, `dev/ino` e fingerprint; `verify()` revalida o inode e a allowlist. |
| MEDIUM-03 | `agent/mcp/manager.py` | Manager de runtime ligado a `(wd,)`/task; `invoke` recusa roots/task/inode diferentes; descoberta/health usam a mesma ligação; `_drop`/`shutdown` preservam a identidade e revalidam antes do sync. |
| MEDIUM-03 | `agent/runtime.py` | `McpManager` construído com `workspace_roots=(wd,)`, `state_roots=(config.state_root,)`, `task_id=task.id`. |
| MEDIUM-04 | `agent/mcp/manager.py` | `shutdown_all`/`_drop` não fazem write-back se o workspace mudou; conflito continua a devolver falha. |
| WRITE-02 | `agent/mcp/safefs.py`, `agent/mcp/workspace.py` | Receipt write-ahead com workspace/`dev`/`ino`; abertura recusa receipt pendente ou de outro workspace; GC retém artefactos enquanto o receipt existir. |
| A3 | `agent/mcp/safefs.py` | `_openat2_dir` cai para travessia `O_NOFOLLOW` em `ENOSYS`/`EINVAL`/`E2BIG`; outros erros propagam. |
| Testes | `tests/test_p1ab_sandbox.py`, `tests/test_luna2_phase_a.py`, `tests/test_luna2_phase_a_findings.py` | Regressões de binding, task, inode, symlink, restart, shutdown, leases, timeout, crash/SIGKILL, recuperação concorrente, ENOSYS/EINVAL/EPERM/FD fechado, identity anchoring e LOW-1 (`GuardError` em `/proc/self/fd` embrulhado em `WorkspaceError`). |
| Docs | `docs/architecture/LUNA-2.0-PHASE3-THREAT-MODEL.md`, `LUNA-2.0-MATURITY.md` | Matriz de rastreabilidade, limites e estado do gate. |

## 2. Comandos e resultados

| Comando | Resultado | Log |
|---|---|---|
| `python -m pytest tests/test_luna2_phase_a.py tests/test_luna2_phase_a_findings.py -q` | **40 passed** (33 + 7) | ver §3 |
| `python -m pytest tests/test_p1ab_sandbox.py tests/test_mcp.py tests/test_luna2_phase_a.py tests/test_luna2_phase_a_findings.py tests/test_luna2_writeback_adversarial.py tests/test_p1a3_writeback_gc.py tests/test_p1a33_bounded_gc.py -q` | **163 passed, 4 failed** (rede MCP/bwrap), 22.67 s, **EXIT 1** | `/tmp/opencode/luna2-phaseA-directed-final-2.txt` (SHA-256 `8f642849...db0b`) |
| `python -m pytest tests/test_execution_lease.py tests/test_missions.py tests/test_missions_runtime.py tests/test_p1c_minimal_root.py tests/test_p1c_phase2_remediation.py tests/test_p1c_remediation.py tests/test_runtime_exec.py tests/test_runtime_robustness.py tests/test_job_lifecycle.py tests/test_team.py -q` | **276 passed**, 88.66 s, **EXIT 0** | `/tmp/opencode/luna2-phaseA-regression-final.txt` (SHA-256 `cda8fde7...aef99`) |
| `python -m pytest -q` (suite integral) | **8413 passed, 12 failed, 72 skipped, 3473 subtests**, 955.53 s, **EXIT 1** | `/tmp/opencode/luna2-phaseA-full-5.txt` (SHA-256 `6a0f6371...8e92`) |
| Classificação isolada das 12 falhas (base `3a070e0` vs HEAD) | 12/12 falham em ambos, mesmas assinaturas | `/tmp/opencode/luna2-phaseA-failure-classification.json` (SHA-256 `f70f16d2...fc2b`) |
| 4 testes de rede MCP na base `3a070e0` | 4 failed, mesma assinatura | `/tmp/opencode/luna2-phaseA-base-mcp-network.txt` |
| 5.º teste de rede MCP na base | 1 failed, mesma assinatura | `/tmp/opencode/luna2-phaseA-base-mcp5.txt` |
| Reprodução directa do erro de rede MCP | `McpProcessDied ... rc=1` na base e no HEAD | `/tmp/opencode/repro_net_mcp.py` |
| Stress de concorrência (200 execuções, dois writers sobrepostos) | 189 um vencedor, 11 dois conflitos, 0 dois sucessos, 0 conteúdo inválido | `/tmp/opencode/luna2-concurrency-stress.txt` (SHA-256 `966f3773...729a`) |

### Classificação das 12 falhas da suite integral

Todas falham de forma idêntica na base `3a070e0` e no HEAD, isoladas, com o mesmo
return code e a mesma causa ambiente:

| Grupo | Testes | Causa demonstrada | Classificação |
|---|---|---|---|
| sandbox/venv | 4 `TestCadeiaReal` (`test_m19_exit_code.py`) + `test_cli_guard_survives_unset_inside_the_sandbox` | `sys.executable` é `/home/elromeu/ai/.venv/bin/python`; o sandbox não monta esse path, o comando sai com 127 | pré-existente, ambiente |
| MCP rede | 4 `test_p1ab_sandbox.py` + `test_opt_in_e_por_servidor_e_ledger_regista` (`test_p0b1_mcp_network.py`) | wrapper de rede MCP executa `LUNA_MCP_ARGV` não resolvido (venv python) e o bwrap sai com rc=1 (`McpProcessDied`), idêntico na base | pré-existente, ambiente |
| Jobs/systemd | `test_job_llm_transport_through_p1b_and_cgroup`, `test_job_scope_is_cleaned_after_llm_failure` | `systemd-run`/scope indisponível no ambiente; task fica `QUEUED` até ao deadline | pré-existente, ambiente |

Nenhuma das 12 é uma regressão da Fase A. A suite integral continua com **exit 1**;
não é apresentada como verde.

## 3. Cobertura A2/A3/A4

- **A2:** crash após marker (antes do temp), após temp/fsync, antes e depois do
  exchange, durante o cleanup pós-exchange, antes do fim do receipt, `SIGKILL` antes
  do exchange, rename de delete, recuperação idempotente e recuperação concorrente.
- **A3:** `ENOSYS`/`EINVAL`/`E2BIG` no fallback de `open_root_beneath`; `EPERM`;
  descritor fechado; pathname substituído com FD antigo; componente symlink; traversal;
  `renameat2` indisponível; `_OPENAT2=False`; fuzzing determinístico.
- **A4:** dois writers reais no mesmo alvo com barreira; workspaces distintos;
  restart concorrente; GC concorrente; lease expirada/de outra task; timeout MCP sem
  write-back; recuperação concorrente fail-closed.

## 4. Limitações explícitas

- WRITE-02 está **mitigado**, não é uma transação multi-ficheiro; não há rollback nem
  replay automático. A resolução é manual e o workspace fica fechado até lá.
- Não há cancelamento cooperativo dentro de `sync`; `SIGKILL` e timeout MCP são os
  cenários injetados (INFO-01).
- Conflitos podem deixar efeitos parciais já aplicados; são reportados como falha, não
  como sucesso, mas não há rollback dos ficheiros já escritos.
- No mesmo alvo, dois writers podem terminar ambos em conflito (um conteúdo aplicado e
  depois detetado como externo). O stress de 200 execuções deu 189 vitórias únicas,
  11 casos de dois conflitos, 0 dois sucessos e 0 conteúdo inválido; nenhum sucesso
  falso foi observado. A garantia é "no máximo um sucesso", não "exatamente um vencedor".
- `GuardError` na revalidação de `/proc/self/fd` é agora embrulhado em `WorkspaceError`
  (LOW-1 da revisão de segurança); os `except` do manager incluem `GuardError` como
  defesa em profundidade.
- Uma tool que devolve `isError` depois de ter escrito deixa essas alterações na cópia;
  um invoke RW posterior pode escrevê-las de volta. É uma limitação pré-existente do
  modelo cópia/write-back (não é sucesso falso), documentada para o auditor.
- Atomicidade universal contra escritor externo não cooperativo não é afirmada.
- A suite integral com exit 1 não é uma suite verde; as falhas têm de ser classificadas
  e aceites (ou não) pelo auditor independente.

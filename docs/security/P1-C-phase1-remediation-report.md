# P1-C Fase 1 — Remediação P0 (A1–A7, A9–A10)

**Data:** 2026-11-03
**Estado:** PARTIALLY COMPLETED (P0 A2/A5 ainda parciais); não integrado.
**Branch:** `p1-c/phase1-remediation`
**Base:** `9edfde98f67cbb6e686a639f7646a3e19a53994b`
**Commit de código:** `ca498018046d9b740da991b89c95c3ec3addb89e`
**HEAD inicial da remediação:** `16b830d180fdbe213ee5752ffb4877e5864461d3`

## 1. Causa raiz

A Fase 1 migrou media/docling/jobs para um executor, mas:

- o worker de jobs passou a viver num PID namespace e o lock passou a guardar o PID interno;
- `detached` removeu `--die-with-parent`/PDEATHSIG sem supervisor;
- `runtime_exec` substituiu a marca `LUNA_RUN` por `luna-exec/<uuid>`, perdendo o task id;
- `sectool`/`trusted_worker` continuavam a mapear para o netns do host;
- o executor não tinha lease;
- media/grep/find/duckdb/docling não passavam `protected`;
- READ_ONLY não tinha perfil de filesystem;
- recusas do executor eram descartadas pelos jobs.

## 2. Matriz finding → invariante → correção → teste

| Finding | Invariante violada | Correção | Teste |
|---|---|---|---|
| A1 PID namespace no lock | identidade host verificável | supervisor host grava `PID:starttime:supervisor` | `test_job_supervisor_uses_host_pid_and_cleans_lock` |
| A2 worker sem supervisor | morte do pai não deixa worker sem autoridade | supervisor host, worker bwrap `--die-with-parent`, reaper, cancelamento | `test_job_cancel_terminates_host_worker_and_confirms` |
| A3 marca perdida | resume encontra processos da task | `run_mark`/task id no `LUNA_RUN` | `test_run_mark_preserves_task_identity` |
| A4 egress direto | deny-by-default | `sectool`/`trusted_worker` eliminados; sectools de rede recusadas; jobs sem rede | `test_network_sectool_refused_by_default`, `test_privileged_execution_requires_lease` |
| A5 sem lease | autorização verificável | `ExecutionLease` com task/tool/rede/prazo/revogação; runtime/team/supervisor emitem | `test_privileged_execution_requires_lease`, `test_lease_expiry_and_revocation` |
| A6 protected omitido | state não montado RW | `protected` em media/grep/find/duckdb/docling; executor resolve e recusa cwd/root protegido | `test_protected_state_mount_is_ro` |
| A7 READ_ONLY sem efeito | READ_ONLY impede escrita | `read_only_workspace`; docling usa TMPDIR writable vinculado | `test_read_only_blocks_workspace_write` |
| A9 cancelamento | terminação verificável | supervisor + `_terminate_worker` + estado CANCELLED confirmado | teste de cancelamento |
| A10 recusas ignoradas | erro propagado | `_spawn_worker_env` devolve False; submit marca FAILED; reaper do supervisor | teste de sandbox indisponível |

## 3. Supervisor de Jobs

Arquitetura escolhida: **supervisor host persistente** (`agent/job_supervisor.py`), não systemd por job.

Fluxo:

```text
JobManager.submit
  -> Popen(host): python -m agent.job_supervisor <task_id>
  -> JobManager grava lock PID_HOST:starttime:supervisor
  -> supervisor valida lock/task
  -> supervisor lança worker no RuntimeExecutor (bwrap, sem rede)
  -> worker `agent.cli job _run`
  -> supervisor espera, reaper e lock são limpos no fim
```

O worker continua a sobreviver ao processo que submeteu o job, mas não ao
supervisor: o bwrap tem `--die-with-parent` e o supervisor é a autoridade de
ciclo de vida. O lock é do host; o PID interno do namespace nunca é usado.

O supervisor não usa rede e o worker usa `network="none"`. Isto torna jobs
seguros por omissão, mas **jobs que dependam de LLM remoto não completam** até
à integração P1-B. É uma recusa segura, não uma regressão silenciosa.

## 4. ExecutionLease

`agent/runtime_exec.py` passa a ter:

- `ExecutionLease(lease_id, task_id, tool, network, privileged, expires_at,
  args_hash, workspace, revoked, used)`;
- registry process-local com `issue_lease`/`revoke_lease`;
- verificação de task, tool, rede, workspace, expiração, revogação e perfil;
- perfis `network != none` e `mode in (worker, sectool)` exigem lease.

O runtime/team emitem lease após a decisão de policy e revogam no `finally`;
o supervisor emite para o worker; `ToolContext` tem uma lease interna para
chamadas directas de tools. **Limitação:** execução local não privilegiada
(network none, mode minimal) ainda não exige lease explícita; A5 fica
PARCIALLY VERIFIED. Não há assinatura criptográfica porque não existe
fronteira de processos/serviço separada; a autoridade é o processo LUNA.

## 5. Egress

- `sectool`/`trusted_worker` deixaram de ser perfis de rede; o executor só
  aceita `none` e `loopback`.
- Sectools com capability de rede são **recusadas** antes do spawn.
- Jobs usam `network="none"`.
- `run` externo já era recusado; loopback explícito mantém-se limitado.
- Não há P1-B para sectools/jobs; TLS/UDP/raw continuam fora.

## 6. Filesystem e READ_ONLY

- `protected` é passado em media, grep, find, duckdb e docling.
- O executor resolve `cwd`/writable roots e recusa caminhos protegidos.
- `read_only_workspace=True` monta o workspace read-only; docling usa um
  diretório temporário writable explicitamente vinculado e `TMPDIR` nesse
  diretório. Os testes provam escrita recusada no workspace e no state.
- A escrita dentro do workspace por tools READ_ONLY deixa de ser permitida.

## 7. Jobs, cancelamento e erros

- `run_worker` não adquire lock quando corre sob `LUNA_JOB_SUPERVISOR`.
- O lock tem sufixo `:supervisor`; locks antigos/cooperativos mantêm o
  contrato M7.
- `_worker_alive` rejeita PIDs de outro uid e zombies; locks antigos do PID
  namespace são recuperáveis.
- `cancel` de job supervisionado envia SIGTERM ao supervisor, escala para
  SIGKILL, confirma a morte e marca CANCELLED. Cancelamento cooperativo antigo
  continua intacto.
- `_spawn_worker_env` devolve False em sandbox indisponível/Popen falhado;
  `submit` marca FAILED e emite `job.spawn_failed`; um reaper cobre morte
  precoce do supervisor.

## 8. Testes

**RED:** as sondas da Missão 5.6 reproduziram A1–A5 (lock `2:...`, worker
desanexado vivo, `luna-exec`, sectool com rede, executor sem lease). Após a
primeira implementação, 8 testes falharam (scan, jobs mock, nextgen, sectools
de rede); foram corrigidos ou substituídos por testes de recusa mais fortes.

**GREEN final:**

| Execução | Resultado |
|---|---|
| `tests/test_p1c_remediation.py` | **8 passed** |
| Targeted P0/P1/media/docs/jobs | **225 passed, 11 skipped** (40,25 s) |
| Suite completa | **8266 passed, 31 skipped, 5 warnings, 3473 subtests**, exit 0, 736,58 s |

Log: `/tmp/opencode/m57-full-5.txt`, SHA-256
`8841fc7a53ee3e789f0870b893cff9bf36251261e339524ff331e8e1767032d8`.

As duas falhas temporais SQLi da Missão 5.6 não reapareceram nesta corrida.
Não foram alterados gates, timeouts ou asserções para obter verde; os testes
de sectools de rede foram substituídos por testes locais e por um teste de
recusa explícita.

## 9. Git e evidências

| Item | Valor |
|---|---|
| Main | `96adc57849d6366e22a46db4aec4c23eab5dfc61` |
| Consolidação | `9edfde98f67cbb6e686a639f7646a3e19a53994b` |
| Base | `9edfde9` |
| Commit de código | `ca498018046d9b740da991b89c95c3ec3addb89e` |
| Branch | `p1-c/phase1-remediation` |

Ficheiros principais: `agent/runtime_exec.py`, `agent/job_supervisor.py`,
`agent/jobs.py`, `agent/tools.py`, `agent/mediatools.py`,
`agent/documents.py`, `agent/sectools.py`, `agent/runtime.py`,
`agent/team.py`, `tests/test_p1c_remediation.py`.

Nenhum push, merge, rebase, cherry-pick ou alteração à Fase 1/consolidação.

## 10. Classificação

| Finding | Estado |
|---|---|
| A1 — identidade host do worker | **VERIFIED** |
| A2 — supervisão/cancelamento/rede | **PARTIALLY VERIFIED** (sem cgroup; supervisor host) |
| A3 — marca de recuperação | **VERIFIED** |
| A4 — egress deny-by-default | **VERIFIED** (loopback explícito mantém-se) |
| A5 — ExecutionLease | **PARTIALLY VERIFIED** (privilegiados verificados; locais não) |
| A6 — protected | **VERIFIED** |
| A7 — READ_ONLY | **VERIFIED** |
| A9 — cancelamento | **PARTIALLY VERIFIED** (confirmado por PID; sem cgroup) |
| A10 — erros do executor | **VERIFIED** |
| Fase 1 para integração | **BLOCKED** enquanto A2/A5 forem P0 parciais |

## 11. Riscos residuais

- Supervisor host sem cgroup; descendente que limpe `LUNA_RUN` pode escapar.
- Jobs sem rede não alcançam LLM externo; a integração P1-B fica pendente.
- A5 não exige lease para execução local não privilegiada.
- `/sys` legível, sem seccomp/Landlock/cgroup; P1-C Fases 2-5.
- `ToolContext` interno emite lease, sem assinatura; não é fronteira de
  confiança entre processos.
- P1-C.1 não aplicado.

## 12. Próximo passo

Implementar cgroup/unit por job (Fase 3) e completar A5 com lease em todos os
caminhos; depois Fase 2 (root mínima/Landlock) e Fase 6 (P1-B para sectools e
jobs). Repetir auditoria independente antes de integrar.

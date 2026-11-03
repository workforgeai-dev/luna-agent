# P1-C Fase 3 — Supervisão de Jobs por cgroup/systemd

**Data:** 2026-11-03
**Estado da fase:** VERIFIED para A2/A9; Fase 1 global continua NOT VERIFIED.
**Branch:** `p1-c/phase3-cgroup-supervision`
**Base:** `6c2cbb505a6501df0b7344984c550eee9e95e54a`
**Commit de código:** `d56fd4b0ec24269fab3bdaa5de6a1d85f825e506`

## 1. Ambiente real

| Capacidade | Resultado |
|---|---|
| cgroup v2 | presente (`cgroup2fs`) |
| controllers | `cpuset cpu io memory hugetlb pids rdma misc dmem` |
| systemd | 262.1-1-arch |
| user manager | responde; estado `degraded` (aceitável para scopes) |
| `systemd-run --user --scope` | funciona |
| `cgroup.kill` | presente nos scopes |
| `cgroup.events` / `populated` | presente |
| `memory.max` | aplicado e verificado |
| `pids.max` | aplicado e verificado |
| `cpu.max` | aplicado (`200000 100000`) |
| `memory.oom.group` | ficheiro presente, valor 0; propriedade `MemoryOOMGroup` não aceite pelo systemd 262 |
| `io.max` | não configurado |
| `Delegate` | não necessário para scopes do user manager |
| crash do supervisor | scope desaparece; worker bwrap tem `--die-with-parent` |

Os testes de cgroup criaram scopes transitórios reais, leram os ficheiros
`/sys/fs/cgroup/.../memory.max`, `pids.max`, `cpu.max`, `cgroup.events` e
confirmaram `cgroup.kill`.

## 2. Arquitetura

```text
JobManager.submit
  -> systemd-run --user --scope --unit=luna-job-<task>-<nonce>.scope
       MemoryMax=8G TasksMax=2048 CPUQuota=200% KillMode=control-group
  -> agent.job_supervisor <task_id> <unit>
       lock: <task>.worker = PID_HOST:starttime:supervisor:<unit>
  -> RuntimeExecutor (bwrap, network=none)
       agent.cli job _run <task_id>
```

O scope é a autoridade efetiva. O supervisor host não é o limite de segurança;
o cgroup é. O worker não escolhe o cgroup: recebe a unit do supervisor e não
tem acesso ao cgroupfs (root ro, sem `/sys/fs/cgroup` rw).

O lock guarda o PID do cliente `systemd-run` e a unit. A identidade
autoritativa é a unit/cgroup, não o PID interno do PID namespace.

## 3. Terminação

`agent/cgroup_supervisor.py`:

1. valida a unit e o `ControlGroup`;
2. `systemctl --user kill --kill-whom=all`;
3. escreve `cgroup.kill=1` como backstop;
4. espera `cgroup.events populated=0` ou scope inactivo/removido;
5. devolve evidência (`populated_before`, métodos, `active_after`).

O teste real lança `sh -c 'setsid sleep 30 & sleep 30'`, verifica os PIDs no
`cgroup.procs`, mata o scope e confirma que os processos não continuam
executáveis (zombies reaped são ignorados). `setsid` e process groups próprios
não escapam ao cgroup.

## 4. Recuperação

- `_worker_alive(..., unit=...)` consulta a unit, não apenas o PID.
- Locks antigos de PID namespace são recuperáveis por UID/estado zombie.
- Spawn sem `systemd-run`/cgroup retorna False; `submit` marca FAILED e emite
  `job.spawn_failed`.
- Supervisor sem unit é recusado.
- O reaper do supervisor só limpa o lock se a unit já não estiver activa.
- Scope morto no arranque -> recusa; não há fallback para host.

## 5. Limites

Valores fixos e conservadores, não escolhidos pelo agente:

- `MemoryMax=8G` (real: `8589934592`);
- `TasksMax=2048` (real: `2048`);
- `CPUQuota=200%` (real: `200000 100000`);
- `KillMode=control-group`;
- `TimeoutStopSec=10s`.

`memory.oom.group` não é suportado pela propriedade systemd testada; fica 0.
`io.max` não é aplicado. Não se declara resource accounting completo.

## 6. Testes

Novos testes:

- `tests/test_cgroup_supervision.py` (4):
  - scope real com limites e `setsid`;
  - `cgroup.kill`/populated;
  - validação de unit;
  - cancelamento de job via unit.
- `tests/test_p1c_remediation.py` (8), incluindo supervisor host e cgroup.
- `tests/test_runtime_exec.py` (9), incluindo supervisor/cgroup mock contract.

Resultados:

| Execução | Resultado |
|---|---|
| `tests/test_cgroup_supervision.py` | **4 passed** |
| `tests/test_p1c_remediation.py` | **8 passed** |
| P0/P1/jobs/jobs lifecycle targeted | **50 passed** |
| Suite completa | **8270 passed, 31 skipped, 5 warnings, 3473 subtests**, exit 0, 774,53 s |

Log: `/tmp/opencode/m58-full-3.txt`, SHA-256
`5e6a029fb93438b544a4876ce9ff72e7ccb7c86720b952f699280ee0cb28d685`.

Falhas intermédias: duas execuções completas tiveram falhas ambientais
(`test_l6` e SQLi; passaram isoladamente) e foram reproduzidas; a terceira
suite passou integralmente. Não foram alterados gates/timeouts para verde.

## 7. Critérios

| Critério | Estado |
|---|---|
| Cada job tem unit/cgroup identificável | **VERIFIED** |
| Worker não escapa por `setsid`/process group | **VERIFIED** (cgroup test) |
| Cancelamento termina descendentes abrangidos | **VERIFIED** (cgroup.kill) |
| Cleanup verificado | **VERIFIED** (`populated=0`/scope removido) |
| Recuperação sem confundir PIDs | **VERIFIED** (unit + starttime/UID) |
| Sem workers sem supervisor válido | **VERIFIED** (spawn sem cgroup recusado) |
| Limites aplicados verificados | **VERIFIED** (memory/pids/cpu reais) |
| Falha de preparação impede spawn | **VERIFIED** |
| Autorização existente não enfraquecida | **VERIFIED** (lease/policy intactos) |
| Testes com processos reais | **VERIFIED** |

**Não abrangido nesta missão:** A5 (lease local não privilegiada), A8
(`/sys`, seccomp/Landlock), P1-B para rede de jobs, `io.max`,
`memory.oom.group`, P1-C.1.

## 8. Git

| Item | Valor |
|---|---|
| Main | `96adc57`, inalterada |
| Consolidação | `9edfde9`, inalterada |
| Base | `6c2cbb5` |
| Branch | `p1-c/phase3-cgroup-supervision` |
| Commit de código | `d56fd4b` |

Sem push, merge, rebase, cherry-pick ou alteração à remediação/consolidação.

## 9. Riscos residuais

- Dependência do user manager systemd; se indisponível, jobs são recusados.
- `memory.oom.group` não aplicado; OOM pode não ser atómico no scope.
- `io.max` ausente; sem accounting completo.
- Supervisor host ainda pode ser morto; o scope/cgroup limita descendentes,
  mas não substitui seccomp/Landlock.
- Jobs sem rede; P1-B continua pendente.
- A5 parcial e Fases 2/5/6 abertas.
- `cgroup.kill` foi provado no host; não se declara garantia universal para
  kernels/systemd diferentes.

## 10. Próximo passo

Fase 6: integrar P1-B para jobs/sectools. Em paralelo, completar A5 e Fase 2
(root mínima/Landlock) e Fase 5 (seccomp). Repetir a auditoria independente
antes de qualquer integração.

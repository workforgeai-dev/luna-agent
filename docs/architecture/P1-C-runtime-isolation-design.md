# P1-C — Runtime Isolation & Resource Governance: Design

**Data:** 2026-11-03
**Fase:** 0 (descoberta e desenho; sem implementação)
**Estado:** proposta para revisão; **não implementada**.
**Documento irmão:** `docs/security/P1-C-threat-model.md`
**Roadmap:** `docs/plans/P1-C-implementation-roadmap.md`

Classificação: **[FACTO]** verificado; **[HIPÓTESE]** por demonstrar; **[PROPOSTA]** recomendação; **[LIMITAÇÃO]** conhecida; **[RISCO NÃO MITIGADO]**.

## 1. Objetivo e princípios

Objetivo: garantir que a execução não confiável do LUNA corre num ambiente com:

- isolamento de filesystem, processos, rede e IPC;
- limites de CPU, memória, PIDs, I/O e duração;
- cancelamento e revogação que terminam a árvore de processos;
- limpeza e encerramento verificáveis;
- proveniência auditável do enforcement, não apenas da configuração.

Princípios: deny-by-default; privilégio mínimo; isolamento por execução e por tarefa; policy central como autoridade efetiva; separação planeamento/autorização/execução/verificação; fail-closed; nenhuma autonomia nova sem garantia; configuração declarada não é enforcement; um processo não termina só porque o pai terminou.

## 2. Ambiente real verificado

| Item | Valor observado | Estado |
|---|---|---|
| Distribuição | CachyOS (Arch-like) | [FACTO] |
| Kernel | `7.3.1-1-cachyos`, PREEMPT_DYNAMIC, x86_64 | [FACTO] |
| systemd | 262 (262.1-1-arch) | [FACTO] |
| cgroup | v2 unificado; controladores `cpuset cpu io memory hugetlb pids rdma misc dmem` | [FACTO] |
| User delegation | `user@1000.service`: `Delegate=yes`, `MemoryAccounting=yes`, `TasksAccounting=yes`; subtree `cpuset cpu io memory pids` | [FACTO] |
| Cgroup files | `cgroup.kill`, `cgroup.freeze`, `cgroup.events`, `memory.max/high/peak/events/oom.group`, `pids.max/peak/events`, `cpu.max/stat`, `io.max/stat` presentes | [FACTO] |
| `systemd-run --user --scope` | funciona; `MemoryMax`, `TasksMax`, `RuntimeMaxSec`, `CPUQuota`, `IOWeight`, `MemoryHigh` aceites | [FACTO] |
| Prova de limites | scope real: `memory.max=67108864`, `pids.max=16` (probe com `TasksMax=16` explícito; o protótipo P1-C.1 usa `tarefas_do_utilizador + 1024`); outro: `cpu.max=50000 100000`, `io.weight=default 100`, `memory.high=33554432`; unidade colectada sem resíduo | [FACTO] |
| bwrap | 0.13.1, com `--seccomp`, namespaces, `--die-with-parent`, `--new-session` | [FACTO] |
| libseccomp | `/usr/lib/libseccomp.so.2`; `seccomp_fd()` gera BPF | [FACTO] |
| Landlock | ABI 11; LSM ativo (`capability,landlock,lockdown,yama,bpf`) | [FACTO] |
| User namespaces | `kernel.unprivileged_userns_clone=1`; bwrap funciona | [FACTO] |
| Capabilities | `CapEff=0`, `NoNewPrivs=0` no shell; dentro do sandbox: `CapEff=0`, `NoNewPrivs=1`, `Seccomp=2` (1 filtro) | [FACTO] |
| Filesystem | `/home` btrfs sobre LUKS2, quotas btrfs **desativadas**; `/tmp` tmpfs 31 GiB | [FACTO] |
| Disco | 954 GiB, 458 GiB livres; `~/ai` ~1,8 GiB | [FACTO] |
| Rede | `wlan0` 192.168.1.193/24, `tailscale0` 100.110.93.48, `surfshark` 10.14.0.2/16, `veth-cn` 10.200.0.1/24; default via wlan0 | [FACTO] |
| Serviços | `luna-rag-rerank/sparse` e `ollama` ativos; `systemd-n8n` em podman; user manager `degraded` (1 unidade falhada) | [FACTO] |
| Sandbox do `run` | dentro do bwrap: `/sys/fs/cgroup` read-only; `/home/elromeu` visível read-only; `/root` negado; `/etc/shadow` é `/dev/null` | [FACTO] |

**Nota:** o `systemd-run --user --scope` foi testado com comandos triviais e um `python3 -c` de leitura; a unidade foi colectada e não ficou cgroup residual. O teste de `--slice` criou uma slice transitória, que foi parada e removida no fim da verificação. Nenhum serviço do LUNA foi alterado.

## 3. Arquitetura encontrada

### 3.1 Fluxo de uma tarefa

**[FACTO]** `agent/runtime.py`:

```text
TaskManager/CLI
  -> AgentRuntime.run()
     -> authorization.load_for_run()  (HMAC, task_id, expiry)
     -> budget.load_for_run()         (HMAC, task_id)
     -> missions.load_active()        (overlay que só estreita)
     -> route/broker/planner
     -> _execute()
        -> ToolContext(working_directory, timeout=tool_timeout)
        -> simulação/preview
        -> PolicyEngine.decide()
        -> AuthorizationScope.scope_gate()
        -> Mission.mission_gate()
        -> BudgetTracker.effect_refused()
        -> confirmação (se necessário)
        -> spec.run(args, tctx)
     -> validation / self_review
     -> COMPLETED | INCOMPLETE | FAILED | CANCELLED
```

O `TaskBudget` (`agent/budget.py`) limita passos, tokens, tempo e efeitos lógicos. O `ExecutionController` (`agent/execution_controller.py`) trata estagnação, checkpoints e orçamento de replan. O `Governor` (`agent/governor.py`) é **admissão de modelos** por memória residente, não um resource governor de tarefas.

### 3.2 Caminhos que criam processos

| Caminho | Função | Sandbox atual | cgroup/seccomp | Rede | Autorização |
|---|---|---|---|---|---|
| Tool `run` | `tools._run` / `_confine` | bwrap na principal, com fallback; P1-C.1 fail-closed na linha P1 | P1-C.1: scope + seccomp; principal: só RLIMIT_NPROC | host (sem `--unshare-net`) | policy/scope |
| pytest/py_compile | `validation._run` | bwrap com fallback na principal; P1-C.1 fail-closed | P1-C.1: scope + seccomp | host na principal; P1-C.1 sem net? (não altera) | via tool/validação |
| sectools | `sectools._run_sectool` | `_confine`, com fallback se não há estado protegido | P1-C.1: scope + seccomp | explícita por tool (`_precisa_de_rede`) | policy/scope |
| media | `mediatools` | **nenhum** | nenhum | host | READ_ONLY/SAFE_WRITE auto-permitido |
| documentos | `documents.DoclingParser` (`uvx docling`) | **nenhum** | nenhum | host (download possível) | READ_ONLY auto-permitido |
| MCP | `mcp/client.py` | `unshare` na principal, com fallback; bwrap/P1-A/B na linha P1 | nenhum (P1-C.1 não cobre MCP) | P1-B na linha P1; host/fallback na principal | registry + policy |
| jobs | `jobs._spawn_worker_env` | **nenhum** (`setsid`) | nenhum | herda host | criação de job |
| team | `team.TeamCoordinator` | threads no mesmo processo | não aplicável | via tools | policy/scope |
| launcher/CLI | `launcher.py`, `launcher_cli.py` | **nenhum** | nenhum | host | operador |

### 3.3 Duas linhas

**[FACTO]** A branch principal (`96adc57`) tem F1, mas não tem P0-B/P1-A/B/C. A linha P1 (`cefc6c4`, P1-B.1d) tem P0-B/P1-A/B e o protótipo P1-C.1 não commitado. O merge-base é `f20038c`; a principal tem 5 commits desde então, a linha P1 tem 81; o diff é de 214 ficheiros e 23 871 inserções. O `p1-c` worktree tem alterações não commitadas em `agent/tools.py`, `validation.py`, `sectools.py`, `runtime_guard.py`, testes e docs.

**Consequência de desenho:** o P1-C deve ser construído sobre uma linha que já tenha P0-B/P1-A/B, ou a fase 0 deve consolidar as duas linhas. Caso contrário, os fallbacks da principal tornam o P1-C uma camada parcial.

### 3.4 Controlos existentes e o que provam

- **bwrap no `run`**: mount/PID/IPC ns, root ro, workspace rw, credential blanks, `--die-with-parent`, `--new-session`; **[FACTO]** dentro do sandbox `CapEff=0`, `NoNewPrivs=1`, `Seccomp=2`, `/sys/fs/cgroup` ro.
- **P1-C.1**: `systemd-run --user --scope` com `MemoryMax`/`TasksMax`/`RuntimeMaxSec` + `bwrap --seccomp`; **[FACTO]** os limites reais são observáveis; **[FACTO]** 8 testes passam numa cópia isolada.
- **P1-A/B**: root mínima, workspace privado, write-back, proxy/egress; **[FACTO]** existem na linha P1; **[FACTO]** não estão na principal.
- **P0-B**: fail-closed, env allowlist, limites de kernel, rede negada por omissão, sem fallback; **[FACTO]** na linha P0-B/P1; **[FACTO]** não está na principal.

## 4. Comparação de mecanismos

### 4.1 Filesystem

| Mecanismo | Disponível | Aplicado hoje | Decisão |
|---|---|---|---|
| bwrap root mínima | sim | P1-A (MCP) e não `run` na principal | **[PROPOSTA]** unificar em todos os executores |
| Root ro + workspace rw | sim | `run` na principal | manter, mas com root mínima |
| Workspace privado/cópia | sim | MCP P1-A2; não `run` | **[PROPOSTA]** usar por tarefa/execução |
| Write-back com hash | sim | MCP P1-A2/A3 | **[PROPOSTA]** reutilizar; não duplicar |
| Landlock | ABI 11 | não usado | **[PROPOSTA]** defesa em profundidade |
| `openat2`/`RESOLVE_BENEATH` | kernel 7.3 | não usado no write-back | **[PROPOSTA]** eliminar TOCTOU |
| Credential blanks | sim | `run` e P1-A | manter e estender |
| Quotas de filesystem | btrfs qgroups desativadas | não | **[LIMITAÇÃO]** quota lógica + `RLIMIT_FSIZE`; qgroups exigem root |

### 4.2 Processos

| Mecanismo | Disponível | Aplicado | Decisão |
|---|---|---|---|
| PID namespace | sim | bwrap/P1-A/MCP | manter |
| cgroup pids | sim | P1-C.1 (cap alto) | **[PROPOSTA]** cap fixo por execução/tarefa |
| `RLIMIT_NPROC` | sim | P0-B/P1-C.1 | manter como backstop, não como quota |
| `cgroup.kill` | sim | não | **[PROPOSTA]** usar no cancelamento |
| `cgroup.events` populated | sim | não | **[PROPOSTA]** verificar árvore vazia |
| `PR_SET_CHILD_SUBREAPER` | sim | não | **[PROPOSTA]** avaliar para o executor |
| killpg + `LUNA_RUN` | sim | `run` | manter como defesa secundária |
| `systemd-run --scope` | sim | P1-C.1 | **[PROPOSTA]** scope por execução; slice por tarefa |
| `--collect` | sim | P1-C.1 | manter; limpar slice explicitamente |

### 4.3 CPU, memória, PIDs e I/O

| Mecanismo | Disponível | Aplicado | Decisão |
|---|---|---|---|
| `memory.max` | sim | P1-C.1 (default 8 GiB) | **[PROPOSTA]** por execução + tarefa + global |
| `memory.high` | sim | não | **[PROPOSTA]** throttle antes do OOM |
| `memory.peak`/`events` | sim | não | **[PROPOSTA]** accounting e OOM |
| `memory.oom.group=1` | sim | não | **[PROPOSTA]** matar o grupo |
| `pids.max`/`peak`/`events` | sim | P1-C.1 (cap alto) | **[PROPOSTA]** cap fixo e deteção |
| `cpu.max` | sim | não | **[PROPOSTA]** quota por execução/tarefa |
| `cpu.stat` | sim | não | **[PROPOSTA]** throttling/accounting |
| `io.max`/`io.weight` | sim | não | **[PROPOSTA]** limitar/priorizar I/O |
| `RLIMIT_AS`/`CPU`/`FSIZE` | sim | P0-B/P1-C.1 | manter como backstop |
| `RuntimeMaxSec` | sim | P1-C.1 | manter como segunda barreira |
| OOM/pids states | não | não | **[PROPOSTA]** `ExecutionResult` explícito |

**Facto importante:** `systemd-run --scope -p CPUQuota=50%` produziu `cpu.max=50000 100000`; `IOWeight=100` produziu `io.weight=default 100`; `MemoryHigh` produziu `memory.high=33554432`. O mecanismo está disponível; não está integrado no runtime.

### 4.4 Seccomp e privilégios

| Mecanismo | Disponível | Aplicado | Decisão |
|---|---|---|---|
| libseccomp + `bwrap --seccomp` | sim | P1-C.1 denylist | **[PROPOSTA]** allowlist por perfil |
| `NoNewPrivs` | sim | bwrap (verificado) | manter e verificar |
| userns + cap-drop | sim | bwrap/P1-A | manter |
| `CapEff=0` | sim | verificado | verificar em cada execução |
| Bloquear `mount`/`ptrace`/`unshare` | sim | P1-C.1 | manter |
| `io_uring`/`clone3` | disponível | não filtrado | **[PROPOSTA]** bloquear/avaliar |
| Landlock | sim | não | **[PROPOSTA]** defesa em profundidade |
| Perfis por tool | não | não | **[PROPOSTA]** python/bash/ffmpeg/docling/MCP |

### 4.5 Rede

| Mecanismo | Disponível | Aplicado | Decisão |
|---|---|---|---|
| netns | sim | validação/MCP na linha P1; `run` não | **[PROPOSTA]** netns por execução |
| P1-B proxy HTTP/CONNECT | sim | MCP na linha P1 | **[PROPOSTA]** reutilizar para `run`/media/docling |
| DNS via proxy | sim | P1-B | manter |
| Bloqueio private/loopback/metadata | sim | P1-B | manter; loopback explícito para Ollama/RAG |
| UDP/QUIC | bloqueado por netns | P1-B | manter |
| Ferramentas raw (nmap, ssh, nc) | não há proxy genérico | sectools usam host | **[LIMITAÇÃO]** exigem netns com política privilegiada; negar por omissão |
| Abstract sockets | netns isola | `run` não usa netns | **[PROPOSTA]** netns obrigatório |

### 4.6 Storage

| Mecanismo | Disponível | Aplicado | Decisão |
|---|---|---|---|
| `RLIMIT_FSIZE` | sim | P0-B/P1-C.1 | manter |
| Workspace copy limit (512 MiB) | sim | P1-A2 | reutilizar |
| Quota de diretório/tarefa | lógica | não | **[PROPOSTA]** contabilidade + limite |
| btrfs qgroups | root | desativadas | **[LIMITAÇÃO]** não usar sem autorização |
| `io.max`/`io.weight` | sim | não | **[PROPOSTA]** usar onde delegado |
| Retenção de logs | parcial | `_MAX_OUT`, EventLog | **[PROPOSTA]** quota/rotação |

## 5. Desenho recomendado

### 5.1 Unidade de isolamento

**[PROPOSTA]** A unidade primária é a **execução de processo** (tool/subprocesso), não a thread do agente:

```text
luna.slice (global, limites agregados)
  └── luna-task-<task_id>.slice (por tarefa/agente, limites agregados)
        └── luna-exec-<nonce>.scope (por execução, limites apertados)
              └── bwrap + comando + descendentes
```

- O `luna.slice` é o teto global (memória, CPU, PIDs).
- A `luna-task-<id>.slice` agrega execuções da mesma tarefa/agente.
- O `luna-exec-<nonce>.scope` é o limite apertado por execução.
- Threads do `TeamCoordinator` partilham o processo pai; cada tool que cria processo entra num scope próprio. Isolamento por agente em threads não é possível sem processo por agente; **[LIMITAÇÃO]** documentada.

### 5.2 Executor central

**[PROPOSTA]** Um único `RuntimeExecutor` (nome provisório: `agent/runtime_exec.py`) é o único ponto que pode criar processos não confiáveis. Contrato:

```text
execute(spec: SandboxSpec, lease: ExecutionLease) -> ExecutionResult
```

Responsabilidades:

1. Verificar a lease (task_id, tool, args_hash, risk, network, fs roots, expiry, assinatura).
2. Recusar se `bwrap`, `systemd-run`, `libseccomp` ou o probe de namespaces falharem.
3. Criar o scope/slices e aplicar limites.
4. Construir o bwrap com root mínima, workspace, mounts, env allowlist, seccomp, Landlock.
5. Lançar o processo, monitorizar, aplicar deadline/cancelamento.
6. Recolher `ResourceUsage` e `IsolationEvidence` dos ficheiros reais do cgroup.
7. Matar a árvore (`cgroup.kill` + `systemctl --user stop`), verificar `cgroup.events`, limpar.
8. Devolver um estado explícito e proveniência.

Nenhuma tool pode chamar `subprocess` diretamente. `ToolSpec` ganha metadados: `spawns_process`, `network_policy`, `fs_read_roots`, `fs_write_roots`, `seccomp_profile`, `resource_class`. O `runtime` passa a construir `SandboxSpec` a partir do `ToolSpec`, `ToolContext`, `AuthorizationScope` e `TaskBudget`.

### 5.3 Fail-closed

**[PROPOSTA]** Remover todos os fallbacks:

- `_confine` nunca devolve `(None, "")`; devolve recusa.
- `_run` nunca usa `shell=True` para execução não confiável.
- `validation._run` nunca executa sem bwrap.
- `sectools` nunca executa sem bwrap.
- MCP nunca faz spawn sem isolamento.
- `LUNA_SANDBOX=0` deixa de ser um kill-switch de execução; se existir, é diagnóstico explícito do operador, não um caminho de tarefa.
- Media/docling/jobs são migrados ou **negados** até estarem no executor.

### 5.4 Filesystem

**[PROPOSTA]** Aplicar o modelo P1-A a todos os executores:

- root mínima: runtime ro (`/usr`, `/bin`, `/lib`, `/lib64`), `/etc` mínimo, `/proc` próprio, `/dev` mínimo, `/tmp` e `/run` tmpfs privados;
- workspace explícito em `/workspace`, ro/rw conforme política;
- cópia privada por execução/tarefa para escrita, com write-back selectivo, hash e conflitos (P1-A2/A3);
- Landlock para restringir leituras ao runtime/workspace e negar stores de credenciais;
- `openat2(RESOLVE_BENEATH)` no write-back para reduzir TOCTOU;
- sem `/home` do host, sem sockets do host, sem `/sys/fs/cgroup`;
- quota lógica de workspace + `RLIMIT_FSIZE`; btrfs qgroups apenas com autorização de root.

**[IMPLEMENTADO 5.14]** O `RuntimeExecutor` passou a aplicar a root mínima a
`run`, validação, sectools, media, docling, duckdb, jobs e MCP. O workspace é
bind direto em `/workspace` (não há ainda cópia privada/write-back), os mounts
RW são só o workspace/state explicitamente autorizados, `/tmp` e `/run` são
tmpfs, `/sys` está ausente e `/home` do host não é montado. Landlock,
`openat2` e quota lógica continuam **pendentes**; esta fase não as substitui.

### 5.5 Processos e recursos

**[PROPOSTA]** Por execução:

- `pids.max` fixo (ex.: 64 ou 128) + `pids.events`;
- `memory.max`/`memory.high` por classe de tool (ex.: 256 MiB leve, 2 GiB media, 4 GiB docling), com `memory.oom.group=1`;
- `cpu.max` (ex.: 50% de um CPU) e `cpu.weight` por prioridade;
- `io.weight` e, se delegado, `io.max` por dispositivo;
- `RLIMIT_FSIZE`, `RLIMIT_CORE=0`, `RLIMIT_NOFILE` e, como backstop, `RLIMIT_AS`/`RLIMIT_CPU`;
- `RuntimeMaxSec = timeout + margem`;
- `cgroup.kill` no cancelamento/timeout; `cgroup.events` populated=0 antes de declarar limpo;
- `systemctl --user stop <scope>` + `--collect`; parar a slice da tarefa no fim.

Por tarefa/agente: slice com `memory.max`, `cpu.max`, `pids.max`, `io.weight`; contabilidade via `memory.peak`, `cpu.stat`, `pids.peak`, `io.stat`. Global: `luna.slice` com tetos e admissão.

### 5.6 Seccomp e privilégios

**[PROPOSTA]** Allowlist por perfil, não denylist global:

- `python`, `bash`, `ffmpeg`, `docling`, `tesseract`, `sectools`, `mcp`.
- Baseline: `execve`, `openat`, `read`, `write`, `mmap`, `futex`, `clone`/`clone3` (sem flags de namespace), `socket` (se rede permitida), etc.
- Negar explicitamente: `mount`, `umount2`, `pivot_root`, `chroot`, `setns`, `unshare`, `open_by_handle_at`, `name_to_handle_at`, `ptrace`, `process_vm_*`, `bpf`, `perf_event_open`, `keyctl`, `add_key`, `request_key`, `kexec*`, `reboot`, `swapon/off`, `init_module`, `io_uring_setup` (ou restringir), `clone3` com flags de namespace.
- `NoNewPrivs=1`, `CapEff=0`, cap-drop, userns.
- Landlock como segunda barreira de filesystem.
- Perfis versionados e com hash na evidência; um perfil mais permissivo exige autorização explícita.

### 5.7 Rede

**[PROPOSTA]** Deny-by-default por execução:

- netns próprio, sem rotas, `lo` down por omissão;
- `network=none` para a maioria das tools;
- `network=proxy` para HTTP/HTTPS via P1-B (Unix socket + relay), com allowlist host/porta, DNS no proxy, bloqueio de private/loopback/metadata, sem UDP/QUIC;
- loopback Ollama/RAG apenas por allowlist explícita ou relay local;
- ferramentas raw (`nmap`, `ssh`, `nc`) negadas por omissão; se autorizadas, exigem uma política de rede dedicada e um helper privilegiado (root) ou uma limitação documentada;
- MCP usa P1-B; `run` deixa de ter a rede do host.

### 5.8 Task Governor

**[PROPOSTA]** Criar `agent/runtime_governor.py` (nome distinto de `agent/governor.py`, que é admissão de modelos):

- `admit(request) -> lease` com limites por tarefa/agente/global, prioridade e deadline;
- contabilidade a partir do cgroup, não de estimativas;
- concorrência máxima, fair scheduling (`cpu.weight`, fila por prioridade), prevenção de starvation;
- cancelamento/revogação de leases; `revoke(lease) -> RevocationResult`;
- estados: `ADMITTED`, `RUNNING`, `OOM`, `PIDS_LIMIT`, `TIMEOUT`, `CANCELLED`, `CLEANED`, `FAILED`;
- integração com `TaskBudget` (lógico) e `ExecutionController` (replan), sem duplicar autoridade;
- sem autonomia nova: o governor só restringe.

### 5.9 Separação de responsabilidades

| Fase | Autoridade | Não pode |
|---|---|---|
| Planeamento | planner/LLM | executar |
| Autorização | PolicyEngine + Scope + Mission | executar |
| Admissão de recursos | RuntimeGovernor | autorizar |
| Execução | RuntimeExecutor | alterar policy/scope |
| Verificação | validation/self-review | confiar no executor |
| Cleanup | RuntimeExecutor + Governor | declarar sucesso sem verificar |

## 6. Contratos propostos

Nomes provisórios; reutilizar `ToolSpec`, `ToolContext`, `TaskBudget`, `AuthorizationScope` sempre que possível.

```python
@dataclass(frozen=True)
class ResourceLimits:
    memory_max: int          # bytes
    memory_high: int         # bytes
    pids_max: int
    cpu_quota_us: int        # cpu.max quota
    cpu_period_us: int = 100_000
    io_weight: int = 100
    fsize_max: int           # bytes
    nofile: int = 1024
    wall_timeout: int        # segundos
    cpu_seconds: int         # RLIMIT_CPU backstop

@dataclass(frozen=True)
class SandboxSpec:
    execution_id: str
    task_id: str
    agent_id: str
    tool: str
    argv_hash: str
    fs: FsPolicy             # roots, workspace_mode, mounts, read_only_runtime
    net: NetPolicy           # none | proxy | allowlist
    seccomp_profile: str
    limits: ResourceLimits
    env_allowlist: tuple[str, ...]
    lease_id: str

@dataclass(frozen=True)
class ExecutionLease:
    lease_id: str
    task_id: str
    tool: str
    args_hash: str
    risk: str
    network: str
    fs_roots: tuple[str, ...]
    expires_at: float
    signature: str

@dataclass
class ExecutionResult:
    state: str               # OK | EXIT_NONZERO | TIMEOUT | OOM | PIDS_LIMIT |
                             # SANDBOX_REFUSED | CANCELLED | SPAWN_ERROR
    exit_code: int | None
    signal: int | None
    stdout_tail: str
    stderr_tail: str
    usage: ResourceUsage
    evidence: IsolationEvidence
    started_at: float
    ended_at: float

@dataclass(frozen=True)
class CancellationRequest:
    execution_id: str
    reason: str
    deadline: float
    kill_tree: bool = True

@dataclass
class RevocationResult:
    lease_id: str
    revoked: bool
    cgroups_killed: int
    processes_remaining: int
    cleanup: CleanupResult

@dataclass
class ResourceUsage:
    peak_memory: int
    oom_kills: int
    pids_peak: int
    pids_events: int
    cpu_usage_usec: int
    io_read_bytes: int
    io_write_bytes: int
    wall_seconds: float

@dataclass
class IsolationEvidence:
    cgroup_path: str
    memory_max_observed: int
    pids_max_observed: int
    cpu_max_observed: str
    seccomp_mode: int
    seccomp_filters: int
    seccomp_profile_hash: str
    cap_eff: int
    no_new_privs: bool
    netns: str
    mount_ids: tuple[str, ...]
    bwrap_argv_hash: str
    policy_hash: str
    observed_at: float

@dataclass
class CleanupResult:
    unit_stopped: bool
    cgroup_empty: bool
    workspace_synced: bool
    workspace_dropped: bool
    proxy_stopped: bool
    artifacts: tuple[str, ...]
    errors: tuple[str, ...]
```

## 7. Invariantes e testes

| # | Invariante | Teste | Evidência |
|---|---|---|---|
| I1 | Não há execução sem lease válida | chamar executor sem lease/lease expirada | recusa; nenhum processo |
| I2 | Não há fallback para o host | remover bwrap/systemd/seccomp; tentar executar | recusa; canário inexistente |
| I3 | Limites reais, não configurados | ler `memory.max`/`pids.max`/`cpu.max` dentro do cgroup | valores iguais aos pedidos |
| I4 | Descendentes sob o mesmo cgroup | fork/duplo fork/setsid; ler `cgroup.procs` | todos no cgroup |
| I5 | Timeout/cancelamento mata a árvore | `sleep`, fork, `cgroup.kill` | `cgroup.events` populated=0 |
| I6 | Sem processos órfãos | matar o pai; verificar cgroup/unidade | zero processos, zero unidades |
| I7 | FS só no workspace | canários `/home`, `/etc/shadow`, `.ssh` | leitura/escrita negada |
| I8 | Sem rede não autorizada | socket/curl/UDP/QUIC para destinos | falha; destino autorizado passa |
| I9 | Seccomp herdado | filho tenta `ptrace`/`mount`/`unshare` | EPERM no filho |
| I10 | Sem privilégios | `CapEff`, `NoNewPrivs` | 0 / 1 |
| I11 | OOM/pids/timeout classificados | alocar/acumular/prazo | estado correto no `ExecutionResult` |
| I12 | Cleanup verificado | crash/timeout/cancel | `CleanupResult` completo |
| I13 | Proveniência | cada execução | `IsolationEvidence` no ledger |
| I14 | Sem alteração de policy pelo executor | tentar mudar scope/policy | recusa; autoridade intacta |
| I15 | Quotas agregadas | N tarefas/agentes | limites globais observados |

## 8. Revisão adversarial do desenho

Perguntas da missão e respostas:

1. **Caminho de execução fora do Governor?** Sim, hoje: media, docling, jobs, MCP, launcher, `grep`/`find`. **[RISCO NÃO MITIGADO]** até a fase 1.
2. **Agente pode criar subprocessos fora dos limites?** Sim, através dessas tools e de `subprocess` direto; a fase 1 impõe o executor único.
3. **Pode sobreviver ao cancelamento?** Sim, se limpar `LUNA_RUN` ou usar `setsid`; `cgroup.kill` resolve na fase 3.
4. **Pode aceder a sockets/credenciais do host?** `run` vê `/home` ro e a rede do host; sockets abstractos não estão isolados sem netns. **[RISCO NÃO MITIGADO]**
5. **Pode contornar a política de egress?** Sim: `run`/media/docling não passam pelo P1-B. **[RISCO NÃO MITIGADO]**
6. **Pode escapar ao workspace?** `run` lê `/home`; write fora é bloqueado por mount ns; TOCTOU no write-back. **[RISCO PARCIAL]**
7. **Pode consumir recursos globais sem limite?** Sim; não há slice global/quota por agente. **[RISCO NÃO MITIGADO]**
8. **Erro de configuração desativa silenciosamente o isolamento?** Na principal, sim (`_confine`/`shell=True`, MCP fallback). **[RISCO NÃO MITIGADO]**
9. **Memória/planner contorna a autorização?** A policy/scope é aplicada antes de `spec.run`; mas tools de subprocesso escapam ao scope. **[RISCO NÃO MITIGADO]**
10. **A evidência prova enforcement ou só configuração?** O P1-C.1 prova limites reais para cgroup/seccomp nos três caminhos; não prova para media/docling/jobs/MCP nem para quotas agregadas. **[PARTIALLY VERIFIED]**

Bloqueios materiais: F1 (baseline), F2 (fallback), F3 (subprocessos), F4 (rede), F5 (quotas), F6 (cancelamento), F8 (evidência).

## 9. Limitações

- **[LIMITAÇÃO]** Sem root, não há firewall global nem qgroups btrfs; a quota de disco é lógica + `RLIMIT_FSIZE`.
- **[LIMITAÇÃO]** Ferramentas raw de rede (`nmap`, `ssh`, `nc`) não passam por um proxy HTTP; exigem um helper privilegiado ou ficam negadas.
- **[LIMITAÇÃO]** Team roles são threads no mesmo processo; o isolamento por agente é ao nível da execução/tool, não da memória do processo.
- **[LIMITAÇÃO]** `systemd-run --user` depende do user manager/DBus; falha deve ser fail-closed. O user manager está `degraded` (1 unidade falhada).
- **[LIMITAÇÃO]** `RuntimeMaxSec` é uma segunda barreira, não substitui `cgroup.kill`.
- **[LIMITAÇÃO]** TLS é opaco no proxy P1-B; a allowlist é host/porta.
- **[HIPÓTESE]** Um allowlist seccomp por perfil pode quebrar Python/ffmpeg/docling; precisa de testes de compatibilidade.
- **[PROPOSTA]** Não usar Docker/Podman/Firecracker por popularidade; a arquitetura mais simples que satisfaz os requisitos é bwrap + cgroup v2 + seccomp + netns + proxy P1-B.

## 10. Decisões abertas

1. Slice por tarefa via `systemd-run --slice` + `systemctl --user set-property`, ou cgroupfs direto delegado? Testar ambos e escolher.
2. Perfil seccomp allowlist inicial: gerar por tracing (`strace`) ou allowlist conservadora por interpretador?
3. Política de rede para `run`: negar tudo por omissão (pode quebrar `curl`/`git`) ou `network=proxy` explícito por tool/tarefa?
4. Tratamento de ferramentas raw de sectools: negar, ou helper privilegiado com netns/nftables?
5. Migração de media/docling para o executor: reescrever as tools ou mover para MCP isolado?
6. Quota de disco: contabilidade lógica por tarefa (implementável sem root) ou qgroups btrfs (requer root/autorização)?
7. Nome do novo governor: `RuntimeGovernor` para evitar colisão com `agent/governor.py`.

**Nenhuma destas decisões autoriza implementação.**

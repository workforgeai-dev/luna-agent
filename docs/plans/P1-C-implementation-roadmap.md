# P1-C — Implementation Roadmap: Runtime Isolation & Resource Governance

> **For agentic workers:** REQUIRED SUB-SKILL: use `superpowers:executing-plans` (or `subagent-driven-development` if a review gate per phase is chosen) when this roadmap is authorized. Steps use checkbox syntax. This document is a **roadmap**, not authorization to implement; mission 5.0 ends at Phase 0 planning.

**Goal:** dar ao LUNA uma fronteira de execução não confiável fail-closed, com isolamento de filesystem, processos, rede e recursos, cancelamento/revogação verificáveis e evidência de enforcement.

**Architecture:** um executor central (`RuntimeExecutor`) com bwrap root mínima, cgroup v2 por execução/tarefa, seccomp allowlist, netns/P1-B e um `RuntimeGovernor` com leases e quotas. Nenhuma tool cria processos fora do executor.

**Tech Stack:** Python 3.14 (stdlib), bubblewrap 0.13.1, systemd 262 (`systemd-run --user --scope`), cgroup v2, libseccomp, Landlock ABI 11, P1-A/B existentes, pytest.

**Spec:** `docs/architecture/P1-C-runtime-isolation-design.md` e `docs/security/P1-C-threat-model.md`.

## Global Constraints

- Não integrar em `main` sem uma fase de consolidação P0-B/P1-A/B/F1.
- Nenhuma execução não confiável sem bwrap + cgroup + seccomp + política de rede.
- Nenhum fallback para o host; nenhum `(None, "")`; nenhum `shell=True` em execução não confiável.
- Nenhuma tool pode chamar `subprocess`/`Popen`/`os.exec*` diretamente fora do executor.
- `PolicyEngine` + `AuthorizationScope` continuam a ser a autoridade; o executor não autoriza nem altera scope.
- Limites reais lidos do cgroup, não apenas configurados.
- Cancelamento/timeout só declara concluído depois de `cgroup.events` populated=0.
- Sem alteração de timeouts/asserções/gates para obter verde.
- Evidência com hashes, logs e JUnit; falhas ambientais identificadas, nunca escondidas.
- Não tocar em AICO, D17, `/mnt/cofre`, governador de energia, serviços ou `/mnt/cofre`.

## Review Focus

1. Um erro de configuração (bwrap/systemd/seccomp ausente) não pode resultar em execução no host.
2. Uma tool com subprocesso interno (media/docling/jobs/MCP) não pode escapar ao executor nem ao scope.
3. Um descendente que limpa o ambiente ou faz `setsid` não pode sobreviver ao timeout/cancelamento.
4. Um processo não pode elevar limites do cgroup nem aceder a `/sys/fs/cgroup`, sockets ou credenciais.
5. Uma tarefa/agente não pode esgotar memória/CPU/PIDs/disco globais apesar das quotas por execução.

---

## Fase 0 — Consolidação de baseline e decisão de integração

**Objetivo:** resolver a divergência entre `main` (`96adc57`, com F1) e a linha P1 (`cefc6c4`, com P0-B/P1-A/B e P1-C.1 não commitado), antes de escrever P1-C.

**Dependências:** nenhuma; é pré-requisito de todas.

**Ficheiros prováveis:** nenhum código novo; docs de consolidação e uma branch/worktree de integração.

**Tarefas:**

- [ ] Inventariar commits/branches/worktrees P0-B/P1-A/B/C e confirmar o merge-base `f20038c` (5 vs 81 commits, 214 ficheiros, 23 871 inserções).
- [ ] Decidir a linha de integração: (a) consolidar P0-B/P1-A/B/C numa branch e depois integrar F1/main, ou (b) rebasear P1-C sobre main com P0-B/P1-A/B. Registar a decisão.
- [ ] Preservar o P1-C.1 não commitado (`agent/runtime_guard.py`, diffs em tools/validation/sectools, testes, docs) como protótipo; não o apresentar como garantia.
- [ ] Criar uma branch de integração e correr a suite de base; registar falhas ambientais (SQLi timeouts, live Ollama, user manager degraded).
- [ ] Confirmar que o threat model e o design foram revistos de forma independente.

**Risco:** conflitos em `agent/tools.py`, `agent/validation.py`, `agent/sectools.py`, `agent/runtime.py`, `tests/test_sqli_qa.py`, `.claude/NOTAS.md`; perda de trabalho não commitado.

**Critérios de aceitação:** uma branch de integração contém P0-B/P1-A/B + F1; o protótipo P1-C.1 está preservado/commitado ou explicitamente descartado; suite de base registada; design aprovado.

**Testes/evidência:** `git log`, `git diff`, `pytest` de base, manifesto de hashes, relatório de conflitos.

**Bloqueio:** se a consolidação não for autorizada, P1-C fica **BLOCKED** para implementação na principal.

---

## Fase 1 — Executor central e fail-closed

**Objetivo:** um único ponto de criação de processos não confiáveis, sem fallback, com lease de autorização.

**Dependências:** Fase 0.

**Ficheiros prováveis:** `agent/runtime_exec.py` (novo), `agent/runtime_contracts.py` (novo), `agent/tools.py`, `agent/validation.py`, `agent/sectools.py`, `agent/mcp/client.py`, `agent/runtime.py`, `tests/test_runtime_exec.py`.

**Tarefas:**

- [ ] Definir `SandboxSpec`, `ResourceLimits`, `ExecutionLease`, `ExecutionResult`, `IsolationEvidence` (ver design).
- [ ] Adicionar a `ToolSpec` os metadados `spawns_process`, `network_policy`, `fs_read_roots`, `fs_write_roots`, `seccomp_profile`, `resource_class`.
- [ ] Implementar `RuntimeExecutor.execute()` com recusa explícita se bwrap/systemd/seccomp/probe falharem.
- [ ] Remover `_confine -> (None, "")`, `shell=True`, o fallback de `validation._run`, o fallback de `sectools` e o fallback de MCP.
- [ ] Migrar `run`, validação, sectools e MCP para o executor.
- [ ] Rotear media/docling/jobs para o executor ou negá-los até à fase seguinte.
- [ ] Adicionar um scan/teste que falha se houver `subprocess`/`Popen` fora do executor e dos módulos aprovados.

**Risco:** quebrar compatibilidade de `run`/media/docling; custo de migração; falsos negativos no scan.

**Critérios de aceitação:** nenhuma execução no host com bwrap/systemd/seccomp ausentes; todos os caminhos de processo passam pelo executor; policy/scope continuam a ser a autoridade.

**Testes:** canário com `LUNA_SANDBOX=0`/bwrap removido/systemd removido; MCP sem fallback; `doc_read`/`media_*` recusam sem lease; testes de compatibilidade das tools migradas.

**Evidência:** log de recusa, `strace`/mountinfo, hash do código, testes.

**Bloqueio:** qualquer caminho de execução que não possa ser migrado fica negado por omissão até prova.

---

## Fase 2 — Isolamento de filesystem

**Objetivo:** root mínima, workspace privado, write-back e Landlock em todos os executores.

**Dependências:** Fase 1; P1-A/P1-A2/A3 disponíveis.

**Ficheiros prováveis:** `agent/runtime_exec.py`, `agent/mcp/sandbox.py` (reutilizar), `agent/mcp/workspace.py`, `agent/mcp/safefs.py`, `agent/tools.py`, `tests/test_runtime_fs.py`.

**Tarefas:**

- [x] Aplicar root mínima (runtime ro, `/etc` mínimo, `/proc` próprio, `/dev` mínimo, `/tmp` e `/run` tmpfs) ao `run`/validação/sectools/media/docling/jobs/MCP. **Feito na Missão 5.14**; `RuntimeExecutor` reutiliza `agent.mcp.sandbox.build_argv`, workspace em `/workspace`, mounts RO/RW explícitos e sem `/sys`.
- [x] Workspace privado por tarefa/execução; modo ro/rw; write-back selectivo com hash e conflitos. **Feito na 5.16/5.19:** cópia privada, write-back e conflitos; o source é aberto por FD.
- [x] Bloquear `/home` do host, credential stores, sockets e `/sys/fs/cgroup`. **Feito na 5.14:** `/home` do host não é montado; `/home/luna` é tmpfs privado; sockets de host não são montados; `/sys` ausente; egress só pelo socket P1-B.
- [ ] Aplicar Landlock (runtime + workspace; negar o resto). **Pendente** para a Fase 5; a 5.14 não substitui Landlock/seccomp.
- [x] `openat2(RESOLVE_BENEATH)` no write-back; validar hardlinks/symlinks. **Feito na 5.16/5.19** via `safefs`/`WorkspaceSandbox`; a captura inicial usa `open_root_beneath` e travessia por FD, com validação do inode aberto.
- [ ] Quota lógica de workspace + `RLIMIT_FSIZE`; documentar a ausência de qgroups. **Pendente**; `RLIMIT_FSIZE` já existe no executor, sem quota lógica nova.

**Risco:** incompatibilidade de ferramentas que precisam de caminhos absolutos; custo de cópia; conflitos de write-back.

**Critérios de aceitação:** canários `/home`, `/etc/shadow`, `.ssh`, `/run/user` inacessíveis; workspace só em raiz autorizada; write-back não perde dados externos; conflitos preservados; quota observável.

**Remediação 5.16:** AUD-01 a AUD-07 implementados; rede directa do host removida; `HOME`/`TMPDIR` coerentes; probe usa o `build_argv` real.

**Estado 5.16/5.19:** canários de leitura/escrita, credential stores, `/sys`, `/run`, sockets Unix do host e rede directa recusados; workspace privado P1-A2, write-back, conflitos, captura por FD e allowlist de roots implementados. F1 (state ancestral), R1 (TOCTOU) e R3 (lease/state de Jobs) foram corrigidos e cobertos por testes; Landlock/seccomp e quota lógica continuam **NOT VERIFIED** (Fase 5).

**Testes:** symlink/hardlink, path traversal, TOCTOU, canários de credenciais, cópia/write-back, dois escritores.

**Evidência:** mountinfo, `ls`/`stat` dos canários, hashes, testes.

---

## Fase 3 — Processos, cancelamento e cleanup

**Objetivo:** árvore de processos sob cgroup, morte verificável e limpeza.

**Dependências:** Fases 1-2.

**Ficheiros prováveis:** `agent/runtime_exec.py`, `agent/runtime_guard.py` (evoluir), `agent/tools.py`, `agent/validation.py`, `agent/jobs.py`, `agent/mcp/client.py`, `tests/test_runtime_processes.py`.

**Tarefas:**

- [ ] Criar scope por execução e slice por tarefa; `pids.max` fixo.
- [ ] `cgroup.kill` no timeout/cancelamento; `systemctl --user stop`; `cgroup.events` populated=0; `--collect`.
- [ ] Subreaper/`PR_SET_CHILD_SUBREAPER` no executor ou estratégia equivalente.
- [ ] Substituir a dependência de `LUNA_RUN` por pertença ao cgroup (manter marcadores como defesa secundária).
- [ ] Cleanup idempotente com `CleanupResult`; tratar jobs `setsid` e MCP.
- [ ] Estados explícitos `TIMEOUT`, `CANCELLED`, `PIDS_LIMIT`, `SPAWN_ERROR`.

**Risco:** scope órfão, colisão de nomes, `systemd-run` lento/indisponível, compatibilidade de `killpg`.

**Critérios de aceitação:** fork bomb/setsid/duplo fork morrem; `cgroup.events` vazio; nenhuma unidade residual; cancelamento só depois de cleanup; jobs/MCP sem órfãos.

**Testes:** fork bomb, `setsid`, `env -i`, timeout, cancelamento a meio, matar o pai, dois scopes concorrentes.

**Evidência:** `cgroup.procs`, `cgroup.events`, `systemctl --user list-units`, logs.

---

## Fase 4 — CPU, memória, PIDs e I/O

**Objetivo:** quotas por execução/tarefa/global com accounting e estados.

**Dependências:** Fase 3.

**Ficheiros prováveis:** `agent/runtime_governor.py` (novo), `agent/runtime_exec.py`, `agent/runtime_guard.py`, `agent/tools.py`, `tests/test_runtime_resources.py`.

**Tarefas:**

- [ ] `memory.max`/`memory.high` por classe de tool; `memory.oom.group=1`.
- [ ] `cpu.max`/`cpu.weight`; `io.weight` e `io.max` onde delegado.
- [ ] `pids.max`/`pids.events`; `memory.events`/`peak`; `cpu.stat`; `io.stat`.
- [ ] Slice global `luna.slice` e slice por tarefa com limites agregados.
- [ ] `RuntimeGovernor`: admissão, concorrência, prioridade, deadline, quotas por agente.
- [ ] Estados `OOM`, `PIDS_LIMIT`, `TIMEOUT`; `ResourceUsage` no resultado.

**Risco:** limites demasiado baixos quebram Python/ffmpeg/docling; OOM do modelo; starvation.

**Critérios de aceitação:** limites reais observados; OOM/pids/timeout classificados; N tarefas concorrentes não esgotam o host; prioridades funcionam.

**Testes:** alocador de memória, CPU loop, fork bomb, escritor de disco, 4-8 tarefas concorrentes, OOM controlado.

**Evidência:** ficheiros do cgroup, `memory.events`, `cpu.stat`, `pids.peak`, logs, JUnit.

---

## Fase 5 — Seccomp e redução de privilégios

**Objetivo:** allowlist por perfil, sem regressões nas tools permitidas.

**Dependências:** Fase 4.

**Ficheiros prováveis:** `agent/runtime_guard.py`, `agent/runtime_exec.py`, `tests/test_runtime_seccomp.py`, perfis em `agent/seccomp/` ou dados versionados.

**Tarefas:**

- [ ] Definir perfis allowlist para python/bash/ffmpeg/docling/tesseract/sectools/MCP.
- [ ] Bloquear `mount`, `umount2`, `pivot_root`, `chroot`, `setns`, `unshare`, `ptrace`, `process_vm_*`, `bpf`, `perf_event_open`, `keyctl`, `add_key`, `request_key`, `kexec*`, `reboot`, `swapon/off`, `init_module`, `io_uring_setup` (ou restringir), `clone3` com flags de namespace.
- [ ] `NoNewPrivs=1`, `CapEff=0`, cap-drop; verificar no filho.
- [ ] Landlock como segunda barreira.
- [ ] Testar compatibilidade de cada tool e documentar syscalls permitidas.
- [ ] Hash do perfil na evidência; perfil mais permissivo exige autorização.

**Risco:** allowlist demasiado estrita quebra Python/ffmpeg/docling; manutenção por versão.

**Critérios de aceitação:** syscalls perigosas negadas; filho herda; tools permitidas funcionam; `CapEff=0`/`NoNewPrivs=1`; `io_uring`/clone3 cobertos.

**Testes:** ptrace/mount/unshare/io_uring/clone3; herança; perfis; suite de compatibilidade.

**Evidência:** `/proc/self/status`, logs de EPERM, hashes dos perfis, testes.

---

## Fase 6 — Rede e integração P1-B

**Objetivo:** deny-by-default e egress autorizado em todos os executores.

**Dependências:** Fases 1-3; P1-B disponível.

**Ficheiros prováveis:** `agent/runtime_exec.py`, `agent/mcp/egress.py`, `agent/mcp/sandbox.py`, `agent/tools.py`, `agent/mediatools.py`, `agent/documents.py`, `tests/test_runtime_network.py`.

**Tarefas:**

- [ ] netns por execução; `network=none` por omissão.
- [ ] `network=proxy` via P1-B (Unix socket + relay), allowlist host/porta, DNS no proxy.
- [ ] Bloquear private/loopback/metadata; permitir loopback Ollama/RAG só por allowlist/relay.
- [ ] Bloquear UDP/QUIC; sem IP literal/redirect fora da allowlist.
- [ ] Integrar `run`, media/docling, MCP; sectools raw negadas por omissão (ou helper privilegiado documentado).
- [ ] Revogar ligações/túneis no cancelamento.

**Risco:** quebra de `curl`/`git`/`uvx`/MCP; ferramentas raw sem proxy; TLS opaco.

**Critérios de aceitação:** nenhum egress direto; destino autorizado passa; não autorizado/private/metadata/UDP falha; MCP e `run` coerentes.

**Testes:** sockets reais, DNS, IP literal, redirect, UDP/QUIC, loopback, proxy em baixo, revogação.

**Evidência:** logs `egress_allowed/denied`, netns, `/proc/net/route`, testes.

---

## Fase 7 — Task Governor, leases e revogação

**Objetivo:** governação por tarefa/agente/global, com revogação efetiva.

**Dependências:** Fases 4-6.

**Ficheiros prováveis:** `agent/runtime_governor.py`, `agent/runtime_contracts.py`, `agent/runtime.py`, `agent/budget.py`, `agent/execution_controller.py`, `tests/test_runtime_governor.py`.

**Tarefas:**

- [ ] `ExecutionLease` assinada, com task/tool/args/risk/network/fs/expiry.
- [ ] `admit`, `revoke`, `renew`; fila por prioridade; fair scheduling; prevenção de starvation.
- [ ] Quotas por tarefa/agente/global; accounting a partir do cgroup.
- [ ] Revogação: `cgroup.kill`, stop de scope/slice, parar proxy/túnel, invalidar cache MCP.
- [ ] Integração com `TaskBudget`/`ExecutionController` sem duplicar autoridade.
- [ ] Estados e `RevocationResult`/`CleanupResult`.

**Risco:** starvation, deadlocks de admissão, revogação a meio de uma tool, compatibilidade com budgets existentes.

**Critérios de aceitação:** N tarefas/agentes respeitam limites globais; revogação termina execuções; sem órfãos; prioridades funcionam; sem regressão nos budgets.

**Testes:** concorrência, revogação, expiração, prioridade, OOM, jobs/team.

**Evidência:** ledger de leases, cgroups, logs, JUnit.

---

## Fase 8 — Testes adversariais

**Objetivo:** tentar quebrar o desenho de forma controlada e local.

**Dependências:** Fases 1-7.

**Ficheiros prováveis:** `tests/test_p1c_adversarial.py`, fixtures de media/documentos, scripts de probe.

**Cenários mínimos:** fork bomb; OOM; CPU loop; disco; `setsid`/duplo fork/`env -i`; symlink/hardlink/path traversal; `/run`, D-Bus, sockets abstractos; ptrace/mount/unshare/io_uring/clone3; rede direta/UDP/QUIC/metadata; prompt injection a escolher `doc_read`/`media_*`; tarefas concorrentes; crash/timeout/cancelamento; falha de bwrap/systemd/seccomp.

**Critérios de aceitação:** cada cenário falha fechado; nenhum efeito no host; evidência de enforcement; nenhuma regressão funcional.

**Risco:** testes destrutivos; usar sempre um ambiente isolado e limites pequenos; nunca no host real sem autorização.

**Evidência:** logs, JUnit, hashes, revisão independente.

---

## Fase 9 — Verificação independente

**Objetivo:** um revisor com contexto fresco tenta refutar as garantias.

**Dependências:** Fase 8.

**Tarefas:**

- [ ] Revisão independente do código, do threat model e das evidências.
- [ ] Reproduzir os testes direcionados e a matriz de isolamento.
- [ ] Confirmar hashes, JUnit, manifestos e correspondência com o commit.
- [ ] Procurar caminhos de execução fora do executor (grep/scan).
- [ ] Confirmar que a evidência prova enforcement, não configuração.

**Critérios de aceitação:** sem bloqueios materiais; achados corrigidos ou documentados; evidência reproduzível.

**Bloqueio:** qualquer caminho de execução não coberto impede P1-C de ser declarado VERIFIED.

---

## Fase 10 — Documentação e auditoria final

**Objetivo:** fechar com documentação honesta e sem overclaim.

**Dependências:** Fase 9.

**Ficheiros:** `docs/security/P1-C-threat-model.md`, `docs/architecture/P1-C-runtime-isolation-design.md`, `docs/plans/P1-C-implementation-roadmap.md`, `.claude/NOTAS.md`, relatório de evidência.

**Tarefas:**

- [ ] Atualizar documentos com resultados reais (FACTO/HIPÓTESE/LIMITAÇÃO).
- [ ] Registar riscos residuais e o que não foi demonstrado.
- [ ] Confirmar que nenhuma autonomia nova foi autorizada sem garantia.
- [ ] Criar commit local pequeno e descritivo; não integrar sem aprovação humana.

**Critérios de aceitação:** documentação e hashes correspondem ao código testado; suite/Matriz/mutações com resultados explicados; sem falhas escondidas.

---

## Ordem recomendada e dependências

```text
Fase 0 (consolidação) ──► Fase 1 (executor/fail-closed) ──► Fase 2 (FS)
                                                        ├─► Fase 3 (processos)
                                                        ├─► Fase 4 (recursos)
                                                        ├─► Fase 5 (seccomp)
                                                        └─► Fase 6 (rede)
                                                              └─► Fase 7 (governor/revogação)
                                                                    └─► Fase 8 (adversarial)
                                                                          └─► Fase 9 (verificação)
                                                                                └─► Fase 10 (docs)
```

A ordem pode ser ajustada após a Fase 0; a Fase 1 é sempre primeira. A Fase 6 pode correr em paralelo com 3-5 se a rede for independente, mas a integração final exige todas.

## Estado do protótipo P1-C.1 (não aceite como garantia)

**[FACTO]** Existe um protótipo não commitado na worktree `p1-c-runtime-isolation-20261102`:

- `agent/runtime_guard.py`: `systemd-run --user --scope` com `MemoryMax`/`TasksMax`/`RuntimeMaxSec`; `seccomp_fd()` com denylist; `wrap_systemd`.
- Integração em `run`, `validation._run`, `sectools._run_sectool`.
- 8 testes passam numa cópia isolada; cgroup/seccomp reais.
- Limitações: `TasksMax` alto; memória default 8 GiB; sem `cpu.max`/`io.max`; sem `cgroup.kill`; sem estados OOM/pids; sem media/docling/jobs/MCP; seccomp denylist; testes com `return` silencioso.

**Decisão:** preservar como protótipo; não promover a garantia. A Fase 1 pode reutilizar `runtime_guard` como base, mas deve corrigir as limitações e integrar o executor central.

## Critérios de conclusão da missão 5.0

- Threat model, design e roadmap criados e coerentes.
- Factos do ambiente e do código distinguidos de hipóteses.
- Lacunas críticas e bloqueios identificados.
- Nenhuma implementação, commit, branch ou serviço alterado.
- Próxima missão recomendada: **Fase 0 de consolidação**, não implementação direta de P1-C na principal.

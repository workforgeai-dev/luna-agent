# P1-C Fase 2.3 - F1.1 State Boundary Enforcement

**Data:** 2026-11-04
**Branch efetivo:** `p1-c/phase2-residuals`
**HEAD efetivo:** `0207bbfdcfeb2bf2022e11b45c7b6a3a41fe4dee`
**HEAD esperado no pedido:** `52d6f22cd21067b9d226e880255885c78dfc88e2`
**Base:** `51d06f7de985d371f16b545fceeffaede2280c86`

## 0. Divergência de estado

O worktree não estava no HEAD pedido. O branch esperado era `p1-c/phase2-root-remediation`, mas o branch ativo passou a `p1-c/phase2-residuals` durante a intervenção; os commits
`fbc36ce`, `bb940fa` e `0207bbf` já tinham consolidado a correção F1 anterior,
WIP R1 e WIP R3. O worktree estava limpo, exceto o relatório untracked
`docs/security/P1-C-phase2-f1-remediation.md`.

Não reverti nem reorganizei esses commits. A F1.1 foi aplicada por cima do
estado efetivo, preservando o WIP. A comparação de vulnerabilidade usa
`HEAD` como baseline imediatamente anterior e `52d6f22` como referência
histórica da vulnerabilidade original.

## 1. Resumo executivo

F1.1 centraliza a descoberta e o enforcement do state root. O executor já não
depende de `protected` do chamador para excluir o state da cópia privada.
`build_argv` deixou de aceitar bind direto do CWD sem workspace privado,
`_bwrap_base` deixou de montar `/`, e o caminho legado directo passa pela
mesma fronteira.

Os quatro caminhos da auditoria F1.1 foram cobertos por testes que executam o
mecanismo real. A Fase 2 continua **BLOCKED** para integração: R1, R3 e os
restantes gates continuam por auditar.

## 2. Arquitetura de descoberta e enforcement

### Fonte autoritativa

Novo módulo `agent/state_boundary.py`:

- regista state roots efetivos quando cada `AgentConfig` é construído;
- inclui `AI_STATE` e o default documentado `~/ai/state` para compatibilidade
  de arranque;
- suporta múltiplos roots no mesmo processo;
- falha fechado para roots relativos, irresolúveis, `/` ou HOME;
- permite explicitamente `state/projects/**` e recusa o state root, seus
  ascendentes e restantes descendentes.

`AgentConfig.__post_init__` chama `register_state_root(self.state_root)`. Isto
cobre state roots personalizados que não estejam em `AI_STATE`.

### Aplicação

- `workspace_guard.validate_workspace` usa a fonte central quando não recebe
  roots explícitos; `TaskManager` usa a mesma fronteira.
- `RuntimeExecutor` exclui sempre os state roots centrais da cópia privada,
  mesmo com `protected=()`; a validação do CWD é independente do `protected`.
- `build_argv` exige `workspace_source` privado, verifica CWD e source contra a
  fronteira central e recusa auto-mounts de paths do state root fora do
  workspace corrente.
- `_bwrap_base` foi substituído por uma root mínima sem `--ro-bind / /`.
  `_sandbox_argv` e `_confine` recusam state root/ancestral diretamente.
- O cliente MCP entrega `workspace_source=cwd` (workspace privado preparado
  pelo manager); o manager normal já usava `ws.root`.
- A cópia privada exclui o topo que contém `protected`, mas não exclui um
  projeto legítimo quando o state root é apenas seu ascendente; o write-back
  continua a ignorar caminhos excluídos.

## 3. Quatro caminhos da auditoria

### 3.1 `RuntimeExecutor(protected=())`

State root sintético registado por `AgentConfig`, `AI_STATE` ausente, CWD
ancestral ou igual ao state root. Resultado: `INVALID`/`SANDBOX_REFUSED`, sem
leitura do marcador. O teste também cobre write-back e CWD descendente.

### 3.2 `build_argv` direto sem workspace privado nem protected

A API agora recusa `workspace_source=None` e recusa CWD dentro/acima do state
root. O teste antigo devolvia argv com bind direto; o atual levanta
`SandboxError`. Um caminho legítimo com cópia privada continua a produzir argv
sem `--ro-bind /`.

### 3.3 `_bwrap_base` / `_sandbox_argv` direto

`_bwrap_base` já não contém `--ro-bind / /`; inclui apenas runtime, `/etc`
mínimo, `/proc`, `/dev`, `/tmp` e `/run` privados. `_sandbox_argv` com state
root devolve `None`; `_confine` devolve recusa explícita. O teste direto
corre os pontos de entrada, não apenas `_run`.

### 3.4 State root personalizado fora de `AI_STATE`

`AgentConfig(state_root=...)` regista o root; CWD igual/ancestral é recusado
sem `AI_STATE`. Um projeto `state/projects/p1` continua legítimo, mas
`state/projects/p2` não é legível por caminho relativo nem absoluto.

## 4. Ficheiros alterados nesta fase

F1.1:
- `agent/state_boundary.py` (novo)
- `agent/config.py`
- `agent/workspace_guard.py`
- `agent/runtime_exec.py`
- `agent/taskmanager.py`
- `agent/mcp/sandbox.py`
- `agent/mcp/workspace.py`
- `agent/mcp/client.py`
- `agent/tools.py`
- `tests/test_p1c_f11_state_boundary.py` (novo)
- `docs/security/P1-C-phase2-f1.1-remediation.md` (novo)

WIP preservado, não atribuído a F1.1:
- `agent/job_supervisor.py`, `agent/jobs.py`, `agent/runtime.py`,
  `agent/team.py` (state roots/R3)
- `tests/test_p1c_phase2_remediation.py` (alterações de state roots/lease)
- `tests/test_execution_lease.py`, `.claude/NOTAS.md`,
  `docs/security/P1-C-phase2-audit-remediation.md` (WIP documental/R3)
- `docs/security/P1-C-phase2-f1-remediation.md` (untracked anterior)
- `agent/mcp/safefs.py`, captura por FD e testes de R1

## 5. Testes

Executados com `-p no:cacheprovider` e bytecode em `/tmp/opencode`:

- `tests/test_p1c_f11_state_boundary.py`: **11 passed**
- `tests/test_p1c_phase2_remediation.py` e `test_state_boundary.py` +
  sandbox/runtime/MCP/sectools: **326 passed, 5 subtests passed**
- Jobs/egress/tools: **88 passed**
- Teste F1.1 copiado para o `HEAD` anterior: **9 failed, 2 passed**,
  incluindo leitura do marcador em `RuntimeExecutor`, `build_argv`,
  `_bwrap_base` e `_sandbox_argv`.
- `git diff --check`: OK.

Não executei a suite completa. O ambiente tem processos externos e recursos
partilhados; a bateria relevante foi executada e não houve falhas.

## 6. Verificações estáticas

- `ruff check agent/state_boundary.py tests/test_p1c_f11_state_boundary.py`:
  **passou**.
- `ruff format --check` nos dois ficheiros novos: **passou**.
- `mypy agent/state_boundary.py`: **passou**.
- O repositório contém baseline de erros Ruff/mypy em ficheiros antigos;
  não reformatei esses ficheiros nem alterei thresholds.

## 7. Factos, hipóteses e limitações

**Facto:** o cenário original e os quatro caminhos são recusados nos testes
reais; o marcador não aparece.

**Hipótese:** um state root personalizado que não seja criado por
`AgentConfig`, `AI_STATE` ou default não pode ser descoberto pelo executor.
A política exige que a aplicação registe a configuração efetiva. Isto está
documentado; não se usa heurística pelo nome `state`.

**Limitação:** `ExecutionRequest.state_roots` continua a existir como
compatibilidade/WIP, mas a defesa central não depende dele. O WIP R1/R3 não
foi validado. `_auto_file_mounts` foi endurecido, mas mounts explícitos de
operador continuam a exigir revisão R3.

## 8. Git

- Branch efetivo: `p1-c/phase2-residuals`
- HEAD: `0207bbfdcfeb2bf2022e11b45c7b6a3a41fe4dee`
- Base: `51d06f7de985d371f16b545fceeffaede2280c86`
- Sem commit, push, merge, rebase ou cherry-pick nesta fase.
- Worktree dirty com F1.1 e WIP pré-existente preservado.

## 9. Veredicto

**F1.1: READY_FOR_INDEPENDENT_AUDIT**, com a limitação explícita de que a
localização de um state root tem de chegar por `AgentConfig`, `AI_STATE` ou
default. Um executor invocado sem qualquer configuração não pode descobrir um
state root sintético arbitrário; não se usa heurística pelo nome da pasta.

A Fase 2 global continua **BLOCKED**; este veredicto não aprova R1, R3 nem a
integração.

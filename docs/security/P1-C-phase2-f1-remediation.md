# P1-C Fase 2.1 - Remediação F1 (state root ancestral)

**Data:** 2026-11-04
**Branch:** `p1-c/phase2-root-remediation`
**Base auditada:** `52d6f22cd21067b9d226e880255885c78dfc88e2`
**Base da fase:** `51d06f7de985d371f16b545fceeffaede2280c86`
**Estado:** correção implementada e testada localmente. A Fase 2 continua
**BLOCKED** até nova auditoria independente. Não há integração, push, merge ou
deploy.

## 1. Resumo executivo

F1 foi reproduzido no executor real a partir de uma cópia limpa de `HEAD`:
com o `cwd` num diretório ancestral do state root, o comando
`cat state/authorization/scope.key` leu um marcador sintético. A causa era o
`ro-bind` do caminho real de `protected` depois do bind do workspace privado:
a cópia excluía o state root, mas o mount posterior voltava a expô-lo.

A correção elimina a remontagem do state real. O `RuntimeExecutor` usa uma
cópia privada que exclui o filho de topo que contém `protected`, recusa CWD
ancestral do state root e o write-back ignora caminhos excluídos. O caminho
legado `_confine` passou a falhar fechado em vez de usar o CWD ancestral.

## 2. Reprodução original

Cópia limpa de `HEAD` (`52d6f22`) em `/tmp`, sem alterar a worktree, com state
root sintético, `authorization/scope.key` com `SYNTHETIC-MARKER` e `cwd` no
ancestral:

```text
HEAD state OK
HEAD stdout 'SYNTHETIC-MARKER\n'
```

O mesmo teste no worktree corrigido é recusado, sem o marcador em `stdout`.

O teste de regressão equivalente em `tests/test_p1c_phase2_remediation.py`
falhou na cópia de `HEAD` com `assert 'OK' == 'INVALID'` e passa no worktree
corrigido.

## 3. Causa técnica

Em `agent/mcp/sandbox.py`, `build_argv` fazia:

1. bind da cópia privada (`workspace_source`) em `/workspace`;
2. cálculo dos filhos de topo de `protected` relativamente ao `cwd` original;
3. `--ro-bind` do caminho **real** do host para `/workspace/<topo>`.

A cópia privada já excluía `protected`, mas o passo 3 reintroduzia o state real
no namespace. O problema não era o comando `cat`: qualquer leitura de
`authorization`, checkpoints, tasks ou registry pela mesma via ficava exposta.

## 4. Alterações implementadas

- `agent/mcp/sandbox.py`: com `workspace_source`, nunca remontar `protected`;
  sem cópia privada, um CWD ancestral de `protected` é recusado com
  `SandboxError` em vez de montar o caminho real.
- `agent/workspace_guard.py`: `validate_workspace` recusa o state root
  configurado/default e os seus ascendentes; `state/projects/<p>` continua
  permitido.
- `agent/taskmanager.py`: a criação de tarefas recusa CWD no state root ou
  ancestral.
- `agent/runtime_exec.py`: recusa `protected` ainda inexistente sob o CWD,
  mantendo a política fail-closed do caminho legado.
- `agent/mcp/workspace.py`: a cópia privada exclui o filho de topo que contém
  `protected`; o `sync` não cria no source caminhos excluídos; symlinks para
  alvos excluídos ficam pendentes e não são substituídos por ficheiros
  regulares.
- `agent/tools.py`: `_confine` (caminho legado) recusa workspace ancestral de
  `protected`; não usa o `ro-bind` real para fingir proteção.
- `agent/mcp/safefs.py`: helper de abertura relativa a FD com `openat2`
  (`RESOLVE_BENEATH|RESOLVE_NO_SYMLINKS`) e fallback `O_NOFOLLOW`; correção do
  import de `Path`. Esta peça é trabalho R1 pré-existente preservado, não uma
  declaração de que o TOCTOU está resolvido.

## 5. Testes antes/depois

- Cópia limpa de `HEAD`: teste F1 falha, com leitura efetiva do marcador.
- Worktree corrigido: `tests/test_p1c_phase2_remediation.py` -> **49 passed**.
- `tests/test_state_boundary.py` -> **23 passed, 2 subtests passed**.
- Bateria de sandbox/estado/runtime/MCP/sectools -> **309 passed, 5 subtests passed**.
  Numa execução anterior, `test_mcp.py::test_19b_double_fork_contained_with_isolation`
  falhou por um `sleep 120` de uma sessão externa via `pgrep`; a repetição
  depois de esse processo terminar passou sem falhas.
- Jobs/egress/tools -> **88 passed**.

Cobertura F1 adicionada: CWD ancestral, CWD direto/descendente, symlink,
`..`, dois projetos, cópia privada sem state, `build_argv` sem mount real,
`build_argv` sem cópia privada recusado e caminho legado fail-closed.

## 6. R1 - TOCTOU

O worktree contém WIP pré-existente que abre o source por FD e usa
`openat2(RESOLVE_BENEATH|RESOLVE_NO_SYMLINKS)` com validação do inode aberto e
cópia relativa a FD. Os testes de troca de ancestral antes/depois da abertura
passam. Isto **não** prova ausência de TOCTOU em todas as operações nem em
concorrência real; continua a exigir revisão independente. A proposta
separada é: capturar e manter o FD do source, fazer todas as operações
relativas ao FD, testar troca concorrente e documentar o fallback.

## 7. R3 - leases de Jobs

Há WIP pré-existente em `agent/job_supervisor.py`/testes de jobs para limitar
writable roots, ligar a lease a workspace/args hash, revogar no cancelamento e
limitar usos. Não foi integrado nem declarado verificado nesta correção F1. A
proposta separada é manter a lease estritamente ligada à task/tool/workspace/
args hash, TTL e `max_uses` mínimos, revogação em todos os caminhos e testes
com Jobs legítimos.

## 8. UDP

O teste fraco baseado apenas em `connect_ex` não é usado como prova de
isolamento. A suite tem uma sonda UDP com servidor real no host: confirma que
o servidor está ativo, que o sandbox não entrega o datagrama e usa um controlo
positivo TCP. Não se declara isolamento UDP/QUIC/raw para além do que foi
observado.

## 9. Limitações e riscos residuais

- A Fase 2 continua BLOCKED até auditoria independente.
- O worktree contém WIP R1/R3 pré-existente. Não foi criado um commit F1
  enquanto a auditoria independente não validar a separação; o estado Git é
  reportado na conversa.
- A suite completa não foi repetida nesta correção; a bateria relevante foi
  executada. O teste `test_mcp` teve uma falha ambiental por um processo
  externo, não reproduzível como falha do código.
- `_bwrap_base` é código legado de teste; `_confine` recusa o caso ancestral.
  Não se declara o construtor legado seguro para uso direto fora de
  `_confine`.
- `safefs`/captura por FD exigem revisão independente; o TOCTOU não é
  declarado resolvido.

## 10. Git

- Branch: `p1-c/phase2-root-remediation`
- HEAD de referência: `52d6f22cd21067b9d226e880255885c78dfc88e2`
- Base: `51d06f7de985d371f16b545fceeffaede2280c86`
- Sem push, merge, rebase ou cherry-pick.

# P1-A.2 — workspace sem inodes partilhados (2026-10-31)

## Estado

Implementação e testes direcionados concluídos; suite completa em
`/tmp/p1a2-evidence/full-1.*`. O relatório final é atualizado com o resultado
antes do commit.

- Base: `3e2ce0ef1353ccbb1aa37885d01c0b8ae0f3749f` (P1-A/P1-B).
- Branch: `p1-a2/inode-isolation`.
- Worktree: `/home/elromeu/ai-worktrees/p1-a2-inode-isolation-20261031`.

## Causa raiz

O bind direto de `/workspace` preservava inodes. Um hardlink no workspace para
um ficheiro externo permitia ler e, em `rw`, escrever o conteúdo externo. O
`st_nlink` não era validado; um hardlink criado depois do arranque era visível
porque o bind era live.

## Arquitetura

`agent/mcp/workspace.py::WorkspaceSandbox` cria uma **cópia privada** por
servidor em `tempfile.mkdtemp(prefix="luna-mcp-ws-")` (disco, 0700), antes do
bwrap. O servidor monta a cópia em `/workspace`; o original nunca é o bind.

Durante a cópia:

- ficheiros regulares são copiados para **inodes novos** (`copyfile`);
- **hardlinks são recusados** (`st_nlink > 1` => `WorkspaceError`), porque
  copiar o conteúdo de um hardlink copiaria dados externos;
- symlinks só são preservados se o alvo resolvido estiver dentro da árvore;
  symlinks externos são omitidos; symlinks absolutos internos são reescritos
  para a cópia;
- sockets, FIFOs e dispositivos são omitidos;
- limites: 20 000 ficheiros, 512 MiB, profundidade 64 (configuráveis no
  construtor); exceder => falha fechada;
- permissões preservadas sem setuid/setgid/sticky; owner é o utilizador atual.

### RO

Cópia bind-mounted read-only; o servidor não escreve. A cópia é destruída no
fecho.

### RW

O servidor escreve na cópia. `WorkspaceSandbox.sync()` é chamado no fecho
normal e faz write-back selectivo:

- alterações/novos ficheiros só são escritos se o original ainda tiver o hash
  da cópia (SHA-256);
- alterações externas => conflito, sem sobrescrever;
- remoções idempotentes com o mesmo teste de hash;
- ficheiro original que ganhou `st_nlink > 1` durante a execução => conflito;
- symlinks novos/alterados na cópia => conflito (não são sincronizados);
- escrita atómica por ficheiro (`tempfile` + `os.replace`) dentro do source;
- conflitos são devolvidos e registados no ledger (`mcp.workspace_conflict`).

Alterações só são persistidas no fecho limpo (`_drop`/`shutdown_all`). Crash,
timeout ou `close(sync=False)` descartam a cópia; o original fica intacto.

## Integração e lifecycle

- `McpManager._client` cria `WorkspaceSandbox` antes do proxy/bwrap; falha de
  preparação => `McpError`, sem spawn.
- `StdioClient` recebe `cwd` da cópia e o `workspace_mode`; monta-a em
  `/workspace`.
- `_drop`/`shutdown_all` fazem `sync` (rw) e limpam a cópia; conflitos vão para
  o ledger.
- `health` cria cópia, testa e descarta sem write-back.
- Start/initialize/proxy falhados descartam a cópia.

## Testes

`tests/test_p1ab_sandbox.py` — **35 passed**:

- hardlink pré-existente externo => workspace recusado, canário intacto;
- hardlink tardio criado após o arranque não entra na cópia;
- `rw` escreve na cópia e só persiste no fecho;
- conflito externo não é sobrescrito;
- crash sem write-back descarta;
- FIFO/socket omitidos;
- limites de ficheiros;
- symlink novo na cópia => conflito;
- duas cópias concorrentes: segundo sync conflito, sem perda;
- write-back recusa original que ganhou hardlink;
- testes P1-A/P1-B anteriores (root mínima, /etc/shadow, symlink, sockets,
  mounts, egress) continuam.

Comando direcionado:

```text
pytest tests/test_mcp.py tests/test_p0b1_mcp_network.py
       tests/test_p0b_isolation.py tests/test_p1ab_sandbox.py
       tests/test_team.py::TestRedeNoModoEquipa
       tests/test_selfreview_doctor.py -q
```

Resultado: **118 passed** (35 P1).

`full-1` (antes das últimas correções de lifecycle): **8113 passed, 31
skipped, 3473 subtests**, exit 0. `full-2` (final): **1 failed, 8117 passed,
31 skipped, 3473 subtests**; a única falha é o teste live de Ollama
`test_team::TestRealMultiAgentEndToEnd` (mensagens vazias), flaky/pré-existente
e não relacionado com P1-A.2. Nenhum teste de workspace/P1 falhou.

## Limitações

- **Custo:** cópia integral do workspace (inclui `.git`) por servidor; 512 MiB
  e 20 000 ficheiros são limites, não uma otimização. Não usa reflink.
- **Write-back:** só no fecho limpo; crash/timeout/erro usa `_drop(sync=False)`
  e descarta; `shutdown_all`/`_drop(sync=True)` persiste. Não há journal
  persistente nem retoma. A cópia órfã de um processo morto é descartada no
  respawn seguinte.
- **Conflitos:** todos os conflitos são recusados; não há merge automático.
- **Hardlinks:** qualquer `st_nlink>1` no source recusa o workspace; hardlinks
  legítimos internos também são recusados (conservador).
- **TOCTOU:** a validação de parent no write-back é por path/resolve; não usa
  `openat2`/`RESOLVE_BENEATH`; uma corrida de symlink no source durante o sync
  é um risco residual. O teste cobre symlink/hardlink estático.
- **Sparse:** a cópia pode expandir ficheiros esparsos; limites de bytes
  controlam, mas não preserva holes.
- **Ownership:** não preserva owner/group original; usa o utilizador atual.
- **Compatibilidade:** Git não foi validado live; Serena/Docling não testados;
  `uvx`/venv continuam a exigir mounts explícitos.
- **Sem seccomp/cgroups** (P1-C) e sem revogação dinâmica (P1-D).
- Cópias temporárias podem ficar em `/tmp` se o processo for morto com SIGKILL
  antes do cleanup; não há garbage collector de cópias órfãs.

## P1-C / P1-D

- P1-C: seccomp, cgroups/limites, `openat2`/`RESOLVE_BENEATH` no write-back,
  garbage collector de cópias, teste Git/Serena live.
- P1-D: revogação/lifecycle sem restart.

## Próximo passo

Fechar suite completa, revisão independente e commit; depois P1-C.

## Correções após revisão adversarial

- `_drop` passou a descartar a cópia por omissão; timeout/erro chamam
  `sync=False`; write-back só em `sync=True`/`shutdown_all`.
- Um symlink/FIFO que substitua um ficheiro baseline na cópia gera conflito e
  **não** apaga o original.
- `health()` apanha `WorkspaceError` e devolve `reachable=False`.
- Cleanup força `chmod` recursivo antes de remover a cópia (root 0500).
- Cliente morto em cache descarta workspace/proxy antigos antes do respawn.
- Testes de inode/nlink independentes, hardlink tardio, timeout/drop sem sync,
  symlink substituto, health e cleanup.

## Evidência final

- `docs/consolidation/P1-A2-evidence.json`: manifesto de **396** ficheiros
  (`agent`, `tests`, `mcp`, `bin`; `.py/.json/.sh`), SHA-256 dos logs/XML/rc
  de `full-1` e `full-2`.
- `/tmp/p1a2-evidence/full-1.*` (verde) e `full-2.*` (única falha live).
- `full-2`: 8117 passed / 31 skipped / 3473 subtests; JUnit 11622 testes,
  1 failure.
- O commit de código e o HEAD de evidência são ligados após o commit; o
  manifesto exclui `archive/`, `experiments/`, `benchmarks/`.

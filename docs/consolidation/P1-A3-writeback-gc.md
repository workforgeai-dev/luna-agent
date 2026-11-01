# P1-A.3 — write-back TOCTOU-safe e garbage collection (2026-10-31)

## Estado

Implementação e testes direcionados concluídos; suite completa em
`/tmp/p1a3-evidence/full-1.*`. Relatório final atualizado com o resultado.

- Base: `7980da352eb5481b2fcb48d06299c46c32cfd3e9` (P1-A.2).
- Branch: `p1-a3/writeback-gc`.
- Worktree: `/home/elromeu/ai-worktrees/p1-a3-writeback-gc-20261031`.

## Causa raiz demonstrada

- P1-A.2 fazia write-back com `Path.resolve`/`_under` e depois `os.replace`:
  a validação e a operação usavam o pathname, pelo que uma troca de parent por
  symlink entre as duas podia redirecionar a escrita.
- `shutil.rmtree` não recuperava roots 0500.
- Cópias `luna-mcp-ws-*` de processos mortos ficavam em `/tmp` sem GC.

## Write-back

`agent/mcp/safefs.py`:

- `openat2` (syscall 437) com `RESOLVE_BENEATH|RESOLVE_NO_SYMLINKS` quando o
  kernel suporta; fallback componente-a-componente com
  `os.open(..., dir_fd=, O_NOFOLLOW)`.
- `atomic_update`: abre o parent por directory FD, valida `lstat`, rejeita
  symlink/hardlink, compara SHA-256, escreve temp com `O_EXCL|O_NOFOLLOW`,
  `fsync`, `os.replace` relativo ao dirfd do parent, `fsync` do parent.
- `atomic_delete`: parent por dirfd, valida regular/hash/nlink, `unlink`
  relativo ao dirfd.
- `WorkspaceSandbox` mantém um FD da raiz original durante o sync; trocar o
  pathname original não muda o inode da raiz.

Invariantes:
1. nenhuma escrita fora da raiz (dirfd + BENEATH/NOFOLLOW);
2. pathname não é validado separadamente da abertura;
3. symlinks não redirecionam;
4. hardlinks externos => conflito, sem escrita;
5. parent substituído => `ELOOP`/conflito;
6. conflitos externos continuam a ser detetados por hash;
7. escrita atómica por ficheiro; falha parcial não altera o original;
8. RO/RW e semântica de persistência mantidas.

## Garbage collection

`WorkspaceSandbox` cria:

- `.luna-workspace.lock` — `flock(LOCK_EX|LOCK_NB)` mantido durante toda a vida;
- `.luna-workspace.json` — marker `{tool,version,pid,started,nonce,mode,source}`.

`gc_workspaces()`:

- só considera entradas em `tempfile.gettempdir()` com prefixo
  `luna-mcp-ws-`;
- exige `lstat` directory (não symlink), owner uid atual, marker válido;
- abre o lock com `O_NOFOLLOW`; se `flock` falhar => ativo, não remove;
- com lock adquirido, revalida marker e remove com `_force_rmtree` (chmod
  `follow_symlinks=False`, sem seguir symlinks);
- não remove dirs sem marker, marker corrompido, lock ausente, outro uid,
  symlink com prefixo, ou diretório arbitrário;
- é idempotente e concorrente (lock); limite de 100 remoções por chamada;
- `McpManager.__init__` corre GC(limit=20) e regista `mcp.workspace_gc`.

## Testes

`tests/test_p1a3_writeback_gc.py` — **14 passed**:

- parent substituído por symlink externo; canário intacto;
- ficheiro substituído por symlink; externo intacto;
- hardlink introduzido antes do sync; externo intacto;
- fallback sem `openat2` (dirfd) funciona;
- falha de `os.replace` não altera original e não deixa temp;
- GC: ativo com lock não removido; órfão com lock livre removido; marker
  corrompido/ausente não removido; symlink com prefixo não seguido; dir com
  prefixo sem marker não removido; 0500 removido; GC concorrente;
- cleanup não faz `chmod` através de symlink.

`tests/test_p1ab_sandbox.py` — **35 passed** (P1-A.2).
Comando direcionado: **132 passed**.

## Evidência

- `docs/consolidation/P1-A3-evidence.json` (hashes, logs/XML, commits).
- `/tmp/p1a3-evidence/full-1.*` (8131 passed antes da correção de fds) e
  `full-2.*` (final).
- `full-2` final: **1 failed, 8131 passed, 31 skipped, 3473 subtests**,
  592.23 s; JUnit 11636 testes, 1 failure. A única falha é o teste live de
  Ollama `test_team::TestRealMultiAgentEndToEnd`; nenhum teste P1 falhou.
- Evidência: `P1-A3-evidence.json` com **398** hashes e SHA-256 dos logs/XML/rc.

## Limitações

- `openat2` é usado quando disponível; fallback dirfd é seguro para symlink,
  mas `renameat`/`unlinkat` continuam a ser operações de pathname relativas ao
  dirfd (sem `openat2` para o rename). Não há garantia contra um atacante que
  altere o **conteúdo** de um ficheiro regular entre hash e replace; o replace
  atómico substitui o entry, não escreve no inode antigo, mas perde a versão
  concorrente (conflito não detetado nessa janela).
- GC usa `flock`; NFS/ambientes sem flock fiável não são suportados.
- Marker/lock são removidos com a cópia; não há journal persistente.
- Cópia continua a incluir `.git`; limites 20k/512MiB/64.
- Hardlinks internos legítimos recusados; sparse pode expandir; ownership
  atual.
- Git/Serena/Docling live não testados; `uvx`/venv exigem mounts.
- P1-B (Host header/revogação) não foi alterado.
- P1-C/P1-D continuam por fazer.

## Próximo passo

Fechar suite/revisão/commit; P1-B.1 para Host/protocolo/revogação e P1-C para
seccomp/cgroups. P1-A.3 não deve ser declarado globalmente fechado sem revisão
independente e suite final.

## Revisão independente

A revisão adversarial encontrou uma fuga de file descriptors em
`safefs._parent` (um fd por componente, por operação), que poderia causar
`EMFILE` em write-backs grandes. Corrigido fechando o fd anterior em cada
nível; foi adicionado teste de volume (120 ficheiros aninhados) que verifica
que o número de fds não cresce. A revisão não foi repetida integralmente após
esta correção; a suite final e os testes de volume cobrem o caminho. Esta é
uma limitação de fecho: P1-A.3 fica **VERIFIED no comportamento testado**, mas
não com uma segunda revisão independente completa.

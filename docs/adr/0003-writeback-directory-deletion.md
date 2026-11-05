# ADR 0003 — Remoção de diretórios no write-back

**Estado:** aceite.
**Data:** 2026-11-05.

**Contexto:** `WorkspaceSandbox.sync` criava diretórios novos e removia ficheiros
baseline ausentes, mas não removia diretórios que a task apagava. O source mantinha
diretórios vazios, divergindo do resultado observado na cópia.

**Decisão:** após remover ficheiros, percorrer `baseline_dirs` do mais profundo para o
topo e chamar `safefs.rmdir_at(src_fd, rel)`. Só remove diretório vazio; se houver
conteúdo externo, `rmdir` falha e o original é preservado com conflito. A operação é
relativa ao directory FD e não segue symlinks.

**Consequências:** o write-back representa remoções de diretórios vazios; não faz
remoção recursiva e não mascara conteúdo externo. A janela de corrida é tratada como
conflito, não como sucesso.

# LUNA 2.0 — qualificação final (2026-12-09)

Worktree: `/home/elromeu/ai-worktrees/luna2-master-completion-20261114`
Branch: `evolution/luna2-master-completion-20261114`
HEAD de código: `524db9c`; HEAD de evidência: `6e178d2`; esta fase acrescenta
commits de consolidação (ver Git no relatório da conversa).

## Veredicto executivo

**PARTIALLY VERIFIED**

- **Software completeness:** as alterações de código/testes desta evolução estão
  implementadas, revistas e cobertas por testes focados.
- **Functional qualification:** suite host **8970 passed, 101 skipped, 3494
  subtests, 899,15 s, exit 0**; Jobs e collector VERIFIED; Qdrant BLOCKED.
- **Security assurance:** 170 testes de segurança + 81 subtests; Semgrep 0
  findings; sem alterações globais.
- **Operational readiness:** suite host verde; faltam dependências live
  (Qdrant, `bge-m3`, Docling, `cy4k`).
- **Environmental limitations:** Podman rootless overlay/Btrfs sem
  `fuse-overlayfs`; suite/jobs não correm no sandbox bwrap do harness.

Não se declara `PROJECT_COMPLETE_VERIFIED`.

## O que foi feito

1. **Jobs/collector**: corrigida a recolha de `m512-job-*/state/logs` (fora do
   `--basetemp`), com snapshot antes/depois, rejeição de symlinks, `O_NOFOLLOW`,
   limites e preservação do exit do pytest. Host: 2 passed, 4 artefactos,
   `pytest_rc=0`, `collector_rc=0`.
2. **Qdrant**: gate com storage isolado VFS (`--root/--runroot/
   --storage-driver`), diagnóstico que distingue storage de imagem ausente, e
   tentativa real num store dedicado. Bloqueado antes do storage no sandbox
   (`Error determining cgroups mode`); no host falta `fuse-overlayfs` ou um
   store VFS já com a imagem.
3. **Dependências live**: gates explícitos para `bge-m3`, modelos Docling PDF,
   slot SECURITY (`cy4k`) e cgroups/bwrap; SKIP local com razão, FAIL em
   `LUNA_REQUIRE_SERVICES=1`.
4. **Hierarquia**: critérios de ficheiro do planner decididos no workspace
   (commit `81a8e1c`), com live estrita 4/4 subtarefas.
5. **Evidência**: `evidence/repair-20261209/` e
   `evidence/final-qualification-20261209/`, com manifest e hashes.

## Skips

Os 101 skips da suite host estão classificados em `SKIPS.md`: 85 Qdrant, 11
Qdrant+Ollama, 1 `bge-m3`, 2 Docling PDF, 1 SECURITY e 1 gateway live. Nenhum
é falha de código; todos têm comando e requisito documentados.

## Limitações

- Suite completa no host: não executada (ver `SUITE.txt`).
- Qdrant: sem execução real do contentor; BLOCKED.
- Logs de host dos Jobs: evidência fornecida, não reproduzida nesta sessão.
- Dois modelos (`ornith-1.5:35b`, `qwen4-heretic:smx4_l`) sem benchmark live.

## Próximo passo

No host: correr a suite oficial e, para Qdrant, instalar `fuse-overlayfs` ou
preparar um store VFS com a imagem local; depois
`qualification/run_qualification.sh`.

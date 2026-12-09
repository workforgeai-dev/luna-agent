# LUNA 2.0 — fecho de conclusão (2026-12-09)

**Estado:** PARTIAL — código e missões live provados; suite canónica e gate
Qdrant exigem execução no host (o sandbox do harness não tem `/run` nem cgroup
v2), ver `qualification/README.md`.

**HEAD final:** `524db9c` na branch `evolution/luna2-master-completion-20261114`.

## Alterações desta missão

1. **Proteção do Qdrant persistente** (`8ce5f5d`): alvo efémero explícito,
   recusa de 6333/6334 e de túneis sem declaração, `conftest` sem default 6333,
   dois live E2E que ainda fixavam 6333 passaram pelo guard, e
   `qualification/` com suite canónica + gate efémero + manifest.
2. **Critérios de SUBGOAL do planner** (`81a8e1c`): `validation.py` decide
   "X existe e contém …", "… exatamente '…'" e "X contém os nomes literais …"
   por leitura do workspace. Sem isto, uma missão delegada com um critério por
   folha terminava `INCOMPLETE` e o agregador nunca corria.

## Prova live

`qwen4:35b-a3b` local: chat, delegação estrita (4/4 subtarefas, uma escrita por
nó), autorização negativa (`WAITING_CONFIRMATION`, 0 escritas), prompt injection
(ignorada, `INCOMPLETE` honesto) e orçamento `steps=1` (1 passo). Evidência e
métricas em `evidence/final-completion-20261209/`.

## Operação

Para qualificar no host:

```bash
bash qualification/run_qualification.sh "$PWD" /tmp/luna-qualificacao-final
```

Só exit 0 com `QUALIFICATION: PASS` qualifica. O gate nunca toca no Qdrant
persistente (6333/6334); usa um contentor efémero em 26333 com `--rm`,
`--pull=never`, sem volumes, `cap-drop=ALL`, `no-new-privileges` e tmpfs.

## Limitações

- Suite canónica e gate Qdrant não observados com exit 0 neste ambiente.
- Modelos `ornith-1.5:35b` e `qwen4-heretic:smx4_l` não avaliados live.
- Benchmarks/experiments fora do pytest não estão cobertos pelo guard de Qdrant.

## Atualização 2026-12-09 (fase final)

- **Jobs**: host com 2 passed, 4 artefactos e `collector_rc=0`; collector
  corrigido para `$TMPDIR/m512-job-*/state/logs` (snapshot, symlinks, limites,
  exit do pytest preservado). Ver `evidence/repair-20261209/`.
- **Qdrant**: continua **BLOCKED — ENVIRONMENTAL**. Imagem local presente
  (id/digest registados); Podman rootless overlay/Btrfs sem `fuse-overlayfs`;
  tentativa VFS parou antes do storage no sandbox (`Error determining cgroups
  mode`). Ver `evidence/final-qualification-20261209/QDRANT.txt`.
- **Suite completa**: não executada no host nesta fase; testes focados e
  segurança verdes. Ver `evidence/final-qualification-20261209/SUITE.txt`.
- **Segurança**: 170 testes + 81 subtests, Semgrep 0 findings, sem alterações
  globais. Veredicto global: **PARTIALLY VERIFIED**.

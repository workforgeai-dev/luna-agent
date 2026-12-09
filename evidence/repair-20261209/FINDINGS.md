# Reparação da qualificação — 2026-12-09

Base: HEAD `6e178d2` (código `524db9c`), branch
`evolution/luna2-master-completion-20261114`. Nada commitado nesta fase.

## Causas das 6 falhas do relatório do host

| # | Teste | Causa raiz | Ação |
|---|---|---|---|
| 1 | `test_real_bge_m3_metadata_identity_without_loading_model` | `bge-m3` não está no Ollama; o teste só sondava o endpoint | gate de modelo (`ollama_model`): SKIP local, FAIL estrito |
| 2 | `test_real_docling_formats_through_secure_ingestion[pdf]` | cache HuggingFace sem modelos de layout/tabela do Docling; `HF_HUB_OFFLINE=1` | classificação de erro de cache: SKIP local, FAIL estrito |
| 3 | `test_secure_docling_rejects_injection_and_secret` | mesma causa que #2 (PDF) | idem; erro real de parser continua FAILED |
| 4 | `test_job_llm_transport_through_p1b_and_cgroup` | worker não chega a `job.worker_started`; task fica QUEUED. Sem o log do supervisor não é distinguível infra de código | pré-requisito cgroup/bwrap com SKIP local; evento `job.worker_launching`; `qualification/diagnose_jobs.sh` |
| 5 | `test_job_scope_is_cleaned_after_llm_failure` | mesma causa que #4 | idem |
| 6 | `test_real_user_task_runs_through_full_team_pipeline` | `cy4k:latest` (slot SECURITY) ausente; fallbacks HF ausentes. Com `qwen4:35b-a3b` o pipeline corre mas o oráculo fica INCOMPLETE | gate do modelo SECURITY: SKIP local, FAIL estrito; override registado como não equivalente |

## Evidência local (sandbox)

- `logs/focused-local.log`: 128 passed, 6 skipped (0 failed).
- `logs/focused-strict-a.log`: 3 failed (bge-m3 + 2 jobs) com
  `LUNA_REQUIRE_SERVICES=1`.
- `logs/focused-strict-b.log`: 2 failed (Docling PDF + injection) no estrito.
- `logs/focused-strict-c.log`: 1 failed (team, cy4k) no estrito.
- `logs/focused-strict-down.log`: com Ollama inacessível, bge-m3 e team
  falham no estrito (já não saltam antes do gate).
- `logs/team-pipeline-qwen4.log`: pipeline real com `qwen4:35b-a3b` →
  `INCOMPLETE` (não `COMPLETED`), prova de que o modelo geral não substitui o
  especialista sem baixar o contrato.
- `logs/qdrant-gate-diag.log`: gate BLOQUEADO no sandbox com o erro real do
  podman (`Error determining cgroups mode`), não "imagem ausente".

## Jobs — recolha corrigida (2026-12-09, segunda fase)

Defeito: `diagnose_jobs.sh` procurava em `OUT/basetemp`, mas os testes usam
`tempfile.mkdtemp(prefix="m512-job-")` e escrevem em
`/tmp/m512-job-*/state/logs/`. Resultado: `artefactos=0` com logs reais.

Correção:
- `qualification/collect_job_artifacts.py` (stdlib): descobre só
  `m512-job-*` criados nesta execução (snapshot anterior + mtime), copia
  `*.jsonl`/`*.supervisor.log` de `state/logs`, não segue symlinks, não apaga
  os originais, limita ficheiros/bytes e trata ausência como sucesso.
- `diagnose_jobs.sh`: snapshot antes do pytest; collector depois; regista
  `pytest_rc`, `collector_rc` e `artefactos=N`; o exit é sempre o do pytest.
- `tests/test_diagnose_jobs_collect.py`: 9 regressões (novo vs antigo,
  ausência, symlink de ficheiro/dir/`state`, limite de bytes, `TMPROOT`
  inexistente, exit 7/143 preservados, falha do collector).
- `collect_job_artifacts.py` endurecido após review: `state` e `logs` têm de
  ser directórios regulares (não symlinks), cópia com `O_NOFOLLOW` e limite
  aplicado durante a cópia.

Execução real local (cgroup indisponível): `jobs-diag-local/pytest.log` →
2 skipped, `pytest_rc=0`, `artefactos=0` (correto: não houve logs).

No host (evidência fornecida nesta missão): `tests/test_p1c_job_egress_e2e.py`
**2 passed em 3.26 s**; os logs mostram
`job.worker_launching → job.worker_started → task.completed →
job.worker_finished(COMPLETED) → job.supervisor_finished(OK)` e, no teste
negativo, `FAILED/EXIT_NONZERO` como esperado. As falhas históricas de ~300 s
não são reproduzíveis com esta evidência e ficam registadas como não
demonstradas.

## Verificação no host (segunda fase)

O shell desta sessão é o sandbox bwrap do harness: não tem `/run`,
`/sys/fs/cgroup` nem o `/tmp` do host. Por isso as execuções "no host" pedidas
não podem ser feitas aqui; o que foi possível:

- **Jobs**: a evidência host fornecida diz 2 passed em 3,26 s, com
  `job.worker_launching → job.worker_started → task.completed →
  job.worker_finished(COMPLETED) → job.supervisor_finished(OK)` e o caminho
  negativo `FAILED/EXIT_NONZERO`. No sandbox os 2 testes saltam
  (`cgroup v2 indisponível`).
- **Amostra redigida de logs reais**: `jobs-real-sample/` usa logs reais de
  `~/ai/state/logs` (COMPLETED e FAILED). Como contêm pedidos do utilizador, só
  os eventos `job.*` (ts/event/status/job_id/surface) foram guardados; os
  originais ficaram intactos. O collector copiou 2/2 (sha256 das versões
  redigidas). `jobs-script-redacted-sample/` exercita o `diagnose_jobs.sh`
  completo (snapshot → pytest → collector → exit) com as mesmas fontes
  redigidas: `pytest_rc=0`, `artefactos=2`.
- Isto não substitui o run host do teste; fica BLOCKED nessa parte.

## Qdrant VFS (segunda fase)

- Store dedicado: `/tmp/opencode/luna-qdrant-vfs`, criado vazio (0 entradas),
  sem tocar no store global.
- Gate com `LUNA_QDRANT_GATE_STORAGE_DRIVER=vfs` e
  `LUNA_QDRANT_GATE_PODMAN_ROOT=...`: exit 3,
  `storage do podman indisponivel ou imagem ... ausente`; erro real
  `Error determining cgroups mode` (Podman 6.2.1 não chega ao storage sem
  cgroup v2). Log em `qdrant/qdrant-vfs-gate.log`.
- Store global preservado: `images.json` com mtime `2026-11-25 10:39:40` e hash
  em `qdrant/global-store-images.sha256`; a imagem continua lá.
- Sem root, sem instalação, sem importação: não há forma não privilegiada de
  carregar a imagem no store vfs sem um Podman funcional. **BLOCKED**.

## Qdrant — evidência actual

`qdrant/podman-env.txt`:
- Podman **6.2.1**; crun 1.31; `fuse-overlayfs` **ausente**;
  `~/.config/containers/storage.conf` ausente; `/home` em **Btrfs**.
- Store rootless contém a imagem `docker.io/qdrant/qdrant:latest`,
  id `dd57172b0bbe…`, digest `sha256:12364fe8…` (não é preciso descarregar).
- Bloqueio: driver `overlay` sobre Btrfs; o sandbox não tem cgroup v2/`/run`.

`qdrant/qdrant-diag2.log`: gate BLOQUEADO com o erro real do Podman
(`Error determining cgroups mode` neste sandbox), script sha256
`5f6bafef…`. O gate já distingue storage de imagem ausente e aceita
`LUNA_QDRANT_GATE_PODMAN_ROOT` + `..._STORAGE_DRIVER` (driver exige root
isolado). Continua BLOCKED: falta `fuse-overlayfs` (instalação exige
autorização) ou um store vfs já com a imagem. Não se usou root, não se
instalou nada e não se alterou o store global.

## Hashes

Ver `logs/SHA256SUMS`.

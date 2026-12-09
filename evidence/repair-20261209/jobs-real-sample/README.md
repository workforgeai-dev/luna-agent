# Amostra redigida de logs reais de Jobs (2026-12-09)

## Origem

Logs de Jobs produzidos no **host** em `/home/elromeu/ai/state/logs/` (repo
`~/ai`, versão anterior do LUNA). Os originais **não** foram copiados para a
evidência porque contêm pedidos do utilizador e argumentos de ferramentas.

- `374f83a11dc9.jsonl` → `job.submitted`, `job.worker_started`,
  `job.worker_finished(COMPLETED)`; sha256 original `89406b06…`.
- `12baaf81f8c0.jsonl` → `job.submitted`, `job.worker_started`,
  `job.worker_finished(FAILED)`; sha256 original `1ecd5ea6…`.

## Redação

Só foram mantidos os campos `ts`, `event`, `status`, `job_id` e `surface` das
linhas cujo evento começa por `job.`. Nada de `request`, `title`, `args`,
`wd`, `project`, MCP ou prompts.

- Versão redigida COMPLETED: sha256 `d3d044df…`.
- Versão redigida FAILED: sha256 `9d5e27ac…`.

`events.json` resume apenas eventos/estados.

## Provas

- `collected/` — collector directo sobre a árvore redigida: `artefactos=2`,
  `artefactos_bytes=449`, cópias com o mesmo sha256 das fontes redigidas.
- `jobs-script-redacted-sample/` — execução completa do `diagnose_jobs.sh`
  (snapshot → pytest de teste → collector → exit) com as mesmas fontes
  redigidas: `pytest_rc=0`, `collector_rc=0`, `artefactos=2`.

## Limite

Isto **não** substitui o run host do teste de Jobs com os logs do
`/tmp/m512-job-*` dessa execução. O sandbox do harness não tem cgroup v2 nem
`/tmp` do host; os 2 testes saltam e os directórios não são criados.

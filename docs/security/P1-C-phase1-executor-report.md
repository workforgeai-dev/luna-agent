# P1-C Fase 1 — Executor central fail-closed

**Data:** 2026-11-03
**Estado:** concluído com limitações (Fase 1); Fases 2-10 não implementadas.
**Branch:** `p1-c/phase1-executor-failclosed`
**Base:** `9edfde98f67cbb6e686a639f7646a3e19a53994b`
**Commit:** `8298561e429c1ecc4d4304e7890f7e7a189065cc`
**Tree:** `079500b2bd7b904c5d39052b7598ee0cb406f74b`
**Worktree:** `/home/elromeu/ai-worktrees/p1-c-phase1-executor-failclosed` (limpa)

## 1. Causa raiz

A Missão 5.4 confirmou que os caminhos de media, docling, jobs e alguns
utilitários criavam subprocessos directamente no host, sem bwrap, env
allowlist ou netns. O `run` externo podia receber o netns do host. A Fase 1
fecha esses caminhos com um executor central que recusa antes de qualquer
spawn quando o isolamento não está verificado.

## 2. Inventário de callsites

| Callsite | Autorização | Executor antes | Sandbox | Rede | Estado nesta fase |
|---|---|---|---|---|---|
| `run` | policy/scope | `_confine` + Popen | bwrap | netns, excepção | migrado para `runtime_exec`; externo recusado |
| `validation._run` | runtime | `_confine` + run | bwrap | negada | migrado para `runtime_exec` |
| `sectools._run_sectool` | capability | `_confine` + run | bwrap | capability | migrado; rede explícita `sectool` |
| `mediatools` (probe/convert/frames/transcribe/OCR) | ToolSpec | `subprocess.run` | nenhum | nenhuma | migrado para executor; rede negada |
| `documents.DoclingParser` | ToolSpec | `uvx` directo | nenhum | download | migrado para binário `docling` + executor; sem uvx |
| `jobs._spawn_worker_env` | JobManager | `setsid`/Popen | nenhum | host | migrado para executor `worker` (bwrap, root ro, state/workspace rw) |
| `validation._ffprobe` | validação | `subprocess.run` | nenhum | nenhuma | migrado |
| `tools._grep` / `_find_files` | ToolSpec | `subprocess.run` | nenhum | nenhuma | migrados |
| `tools._data_query` (duckdb) | ToolSpec | `subprocess.run` | nenhum | negada | migrado |
| `tools._probe_isolation` | interno | `subprocess.run` | bwrap | negada | aprovado (probe do próprio mecanismo) |
| `mcp/client` / `mcp/sandbox` | MCP manager | Popen/bwrap | bwrap | proxy P1-B | aprovado; sem fallback |
| `launcher` / `launcher_cli` | operador/CLI | `subprocess` | n/a | n/a | aprovado (plano de controlo, não task) |

O teste `test_scan_subprocess_fora_do_executor` falha se aparecer
`subprocess.run/Popen` ou `os.system/os.execv` fora dos módulos aprovados.

## 3. Contrato implementado

`agent/runtime_exec.py`:

- `ExecutionRequest`: `argv` **ou** `command`; `cwd`; `env`; `env_is_complete`;
  `network` (`none|loopback|trusted_worker|sectool`); `protected`;
  `writable_roots`; `timeout`; `memory_mb`; `mode` (`minimal|worker|sectool`);
  `detached`; `purpose`/`task_id`/`tool`.
- `ExecutionResult`: `OK|EXIT_NONZERO|TIMEOUT|INVALID|SANDBOX_REFUSED|SPAWN_ERROR|STARTED`,
  exit code, stdout/stderr tail, pid, refusal reason, isolation, network, tempos.
- `execute()` valida a spec, constrói bwrap via `tools._confine`/`_bwrap_base`,
  aplica env allowlist e RLIMIT, e recusa sem `_sandbox_disponivel()`.
- Nunca executa no host por fallback. `LUNA_SANDBOX=0` continua a significar
  recusa, não promoção a shell directa.
- `detached` remove `--die-with-parent` e `PDEATHSIG`; é usado só pelo worker
  de jobs, que é código de controlo do LUNA, não uma task arbitrária.

## 4. Ferramentas migradas e recusadas

**Migradas para o executor:**

- `media_probe`, `media_convert`, `media_frames`, `media_transcribe`,
  `image_ocr`, e o `_probe_json` interno.
- `doc_read` para formatos Docling: usa o binário `docling` instalado e
  `--output` num temporário do workspace; não usa `uvx` nem descarrega código.
- `jobs`: worker desanexado via executor, root ro, state/workspace rw.
- `validation`, `sectools`, `grep`, `find`, `duckdb_query`.

**Recusas explícitas:**

- sem bwrap/probe verificado: `SANDBOX_REFUSED` e nenhum processo;
- `network` inválido ou perfil desconhecido: `INVALID`;
- `run` externo com `ctx.network`: recusa antes do spawn (só loopback
  explícito e limitado continua);
- docling sem binário instalado: `DocParseError`;
- subprocesso directo fora dos módulos aprovados: falha o teste de scan.

**Excepções ainda abertas:**

- `sectools` de rede usam `network=sectool` explícito (capacidade declarada);
- worker de jobs usa `network=trusted_worker` explícito para o endpoint LLM;
- loopback explícito do `run` (`curl` local / socket Python de teste);
- TLS opaco, UDP/QUIC e raw networking continuam fora do P1-B.

## 5. Testes RED/GREEN

**RED inicial:** `tests/test_runtime_exec.py` foi criado antes da implementação;
a primeira execução deu **6 failed** (executor ausente, media directo, jobs
directo, rede externa não recusada). Não foi guardado log separado dessa
execução; o resultado está na sessão.

**GREEN:**

- `tests/test_runtime_exec.py`: **9 passed**.
- Conjunto direcionado (executor + P0-B/P0-B.1 + P1-A/P1-B + sectools +
  validação + nextgen + jobs + documents): **331 passed, 11 skipped**,
  173,05 s.
- P0/P1/SQLi: **375 passed, 279 subtests**, 188,04 s.
- Suite completa (1.ª execução, com carga alta): **8253 passed, 3 failed,
  31 skipped, 3473 subtests**, 2335,43 s, exit 1.
- Suite completa (2.ª execução, após a correcção de `localhost`): **8257
  passed, 31 skipped, 5 warnings, 3473 subtests**, 779,36 s, exit 0.

Falhas da primeira suite:

1. `test_sqli_qa.py::Ronda4Revisao6::test_chamadas_a_funcao_local_lineares`:
   tempo 5,19 s > 4 s. Reproduzida na branch de consolidação sem alterações
   (4,87 s > 4 s), com load average > 6 e `llama-server` a 470% CPU. É uma
   falha temporal ambiental, não uma regressão desta fase.
2. `test_team.py::TestRealMultiAgentEndToEnd::test_real_user_task_runs_through_full_team_pipeline`:
   falha intermitente de LLM real (passou 2/3 execuções isoladas; a suite
   falhou com mensagens vazias). Não há alteração de team nesta fase.
3. `test_team.py::TestRedeNoModoEquipa::test_politica_de_rede_chega_ao_executor_e_ao_ledger`:
   falhou porque `curl localhost` era recusado; corrigido o tratamento explícito
   de `localhost` e o teste isolado passa.

A segunda suite completa, já com a correcção e sem a carga de 470% do
`llama-server`, passou integralmente: **8257 passed, 31 skipped, 3473
subtests**, exit 0. As duas falhas restantes da primeira execução eram
ambientais (tempo SQLi e LLM real intermitente), não regressões de código.

Comandos usados: `PYTHONDONTWRITEBYTECODE=1 python3 -m pytest ... -q -p no:cacheprovider`.
Versões: Python 3.14.9, pytest 9.2.0.

## 6. Evidência e hashes

| Artefacto | SHA-256 |
|---|---|
| Commit | `8298561e429c1ecc4d4304e7890f7e7a189065cc` |
| Tree | `079500b2bd7b904c5d39052b7598ee0cb406f74b` |
| Suite completa (1.ª) | `7ae943d89b3a81cab6af0b598df8827ef73a50de0a0a7607ad4ac3c7a1d3fbf3` |
| Suite completa (2.ª, verde) | `4407309be0ae4c3f5926213d3f127f95ec4f8157f8538d44a9e07bd357a3704e` |
| Targeted 331 passed | `36e1840920500f46e6a0735bebfb583025d2f36b345e4765ee9c081c70406162` |

Logs em `/tmp/opencode/m55-full-1.txt`, `/tmp/opencode/m55-full-2.txt` e
`/tmp/opencode/m55-targeted.txt`.

Evidência manual adicional:

- `media_probe` real sobre WAV gerado: OK, container/duração/stream corretos.
- `docling --help` dentro do executor: OK, exit 0.
- `DoclingParser` real sobre PDF de teste: 1 bloco, página 1.
- Com `LUNA_SANDBOX=0`, `run` recusa e não cria canário.

## 7. Critérios de aceitação

| Critério | Estado |
|---|---|
| Executor central com contrato explícito | **VERIFIED** |
| Caminhos F1 sem subprocessos directos no host | **VERIFIED** (media/docling/jobs) |
| Caminhos F2 sem acesso direto à rede do host | **PARTIALLY VERIFIED** (run externo fechado; sectools/jobs têm excepções explícitas; TLS/UDP/raw abertos) |
| Fallbacks fail-open relevantes removidos | **VERIFIED** nos caminhos revistos |
| Ferramentas não suportadas falham de forma segura | **VERIFIED** (sandbox/docling/perfil) |
| Testes de regressão exercitam o código real | **PARTIALLY VERIFIED** (media/docling manuais; jobs sem worker real completo na suite) |
| Testes existentes não enfraquecidos | **VERIFIED** (nenhum gate alterado; falhas ambientais reproduzidas) |
| Diff revisto | **VERIFIED** |
| Documentação corresponde à implementação | **PARTIALLY VERIFIED** (Fase 1 documentada; Fases 2-10 pendentes) |

## 8. Riscos residuais

- `sectools` de rede e worker de jobs mantêm egress directo explícito; precisam
  da integração P1-B/proxy/allowlist na Fase 6.
- Loopback explícito do `run` continua a alcançar serviços locais; é uma
  excepção limitada e testada, não uma garantia de egress.
- As tools READ_ONLY (media/docling/OCR) continuam a montar o workspace como
  rw porque o executor reutiliza o bind do `run`; não escrevem no host, mas
  podem escrever dentro do workspace. A montagem ro selectiva é Fase 2.
- Sem cgroups hierárquicos, quotas por tarefa/agente, `memory.oom.group`,
  `pids.max` agregado ou `cgroup.kill` (Fases 4-5).
- Sem seccomp allowlist nem Landlock (Fases 2 e 5).
- TLS opaco, UDP/QUIC e raw networking continuam fora do P1-B.
- Jobs e media longos ainda não têm governor de recursos por tarefa.
- P1-C.1 não foi aplicado.

## 9. Próximo passo

Fase 2 do roadmap: root mínima e Landlock no executor; depois Fase 3
(cancelamento/cleanup com cgroup) e Fase 6 (egress de sectools/jobs via P1-B).
Não integrar na principal nem na branch de consolidação sem autorização.

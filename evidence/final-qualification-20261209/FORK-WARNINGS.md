# Warnings de `os.fork()` em processo multithreaded

## Contexto

A suite host reporta 5 warnings. Python 3.14 emite
`DeprecationWarning: This process is multi-threaded, use of fork() may lead to
deadlocks in the child` quando `os.fork()` é chamado com threads vivas. A suite
completa corre muitos testes que deixam threads/servidores HTTP; os testes que
fazem fork herdam esse estado.

## Onde há fork

| Local | Uso | Filho faz | Risco |
|---|---|---|---|
| `tests/test_job_lifecycle.py:24` | criar worker vivo/morto determinístico | `sleep(30)` e `_exit` | baixo (não usa locks) |
| `tests/test_m37_2_inflight_concurrency.py:451` | PID morto determinístico | `_exit(0)` | baixo |
| `tests/test_w2_w5_audit.py:199` | PID morto determinístico | `_exit(0)` | baixo |
| `tests/test_team.py:1546` | simular worker perdido | `sleep(30)` e `_exit` | baixo |
| `tests/test_mcp.py:204` | script MCP com duplo-fork+setsid | `execv` | dentro do sandbox, não no pytest |
| `tests/test_redteam_catalog.py:177` | payload de fork ceiling | fork em série | dentro do sandbox |
| `agent/code_behavior_qa.py:462,605` | payloads de QA | fork em série | código executado no sandbox, não runtime |

## Análise

- **Necessidade:** sim, os testes precisam de PIDs reais vivos/mortos e de
  processos que escapem ao grupo para testar liveness, `setsid` e limites de
  fork. Não há mock equivalente.
- **Deadlock:** o risco teórico existe (locks de `logging`/alocador no filho),
  mas os filhos só fazem `sleep`, `_exit` ou `execv`; não adquirem locks do
  processo pai. Não houve deadlock nas execuções focadas.
- **Determinismo:** `tests/test_job_lifecycle.py`,
  `test_m37_2_inflight_concurrency.py` e `test_w2_w5_audit.py` passaram 72/72
  (17 subtests) num run focado; os testes de team/mcp passaram 173/173 no run
  focado. A suite host passou 8970/0 failed com os 5 warnings.
- **Runtime:** o core não faz `os.fork()`; os forks de `agent/code_behavior_qa`
  são payloads executados dentro do sandbox. O impacto é de testes.
- **Alternativa:** trocar por `subprocess.Popen` (spawn) eliminaria o warning,
  mas muda a semântica de alguns testes (PID do filho direto, `setsid`) e não há
  falha demonstrada. Não se alterou nada.

## Recomendação

Manter; reavaliar apenas se um deadlock ou flake for observado. Se se quiser
silenciar, a alteração deve ser test-by-test, com justificação, não um filtro
global de warnings.

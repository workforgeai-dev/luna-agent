# Correções sandbox / MCP rede / Qdrant / `_own_artifact` (2026-11-16)

Base: HEAD `0cb94f09243b` (branch `evolution/luna2-master-completion-20261114`). Modelo: Claude Sonnet 5.5 (`claude-sonnet-5-5`). Revisões independentes por subagentes (verifier, sec-review); o implementador não aprovou o próprio trabalho.

## Causas raiz (demonstradas)
| Grupo | Causa | Evidência |
|---|---|---|
| p1ab x4, p0b1 x1 | Com `network=true`, `client.py` passava ao wrapper de rede o `self.argv` original em `LUNA_MCP_ARGV`; `build_argv` só resolvia o symlink no caminho sem rede. `.venv/bin/python` invisível no root mínimo: `FileNotFoundError` no `execvpe`, rc=1. | `logs/diag-trace_plugin.py` (captura o stderr do bwrap) |
| m19 x4, redteam x1 | O `run` passa pelo executor P1-C (`runtime_exec`, cópia privada em `/workspace`); o texto de shell cita `sys.executable` (path do host sob o venv), inexistente no sandbox: rc=127. | `'rc=2' not found in 'env: ".../.venv/bin/python": ... rc=127'` |
| knowledge_plane_5b_reliability x1 | Teste com `127.0.0.1:6333` fixo, sem `AI_QDRANT_URL` nem skip; sem Qdrant dava `DocError`. | traceback do hook |
| `_own_artifact` | Escolhia o último `em/para/into <ficheiro>`; "Cria report_a.md com base em dados.csv" devolvia `dados.csv`. Finding de fiabilidade/integridade (sec-review), NÃO bypass de autorização demonstrado. | `tests/test_own_artifact_inputs.py`: 11 falhas no HEAD |

## Correções
- `agent/mcp/sandbox.py`: `effective_command()` extraída de `build_argv`; `agent/mcp/client.py` usa-a em `LUNA_MCP_ARGV`. Mesmo executável nos dois caminhos; sem mudança de isolamento de rede.
- `agent/runtime_exec.py`: `_runtime_venv_mounts()`: mount READ-ONLY do venv do próprio LUNA, só `purpose=="run"`, só se estiver sob o repo/`~/.venv`/`~/ai/.venv`, nunca sob `state`, credenciais ou `protected`. Fail-closed: sem correspondência, nada é montado. Não monta o repositório nem a HOME.
- `tests/_env.py` e teste 5b: `service_gate` (SKIP local com razão; FAIL com `LUNA_REQUIRE_SERVICES=1|true|yes|on`); o teste honra `AI_QDRANT_URL` e continua a usar Qdrant real.
- `agent/team.py`: `_input_names`, `_own_artifact` (input não é artefacto; ambíguo devolve ""), `_own_artifacts` (ambíguo reivindica todos os outputs; tudo-input reivindica tudo), `_declared_owner` por conjuntos; truncagem a 4096 em `_own_artifacts`.

## Testes (`.venv/bin/python -m pytest -q -rs -p no:cacheprovider`, Python 3.14.10)
| Execução | Resultado | Notas |
|---|---|---|
| Baseline (hook, HEAD 0cb94f0) | 11 failed, 8792 passed, 98 skipped, ~590 s, exit 1 | |
| Corrida 1 (`logs/canonical-rs-run1-loaded.log`) | 2 failed, 8852 passed, 99 skipped, 637 s | Falhas: 2 limites de tempo de 4 s em `test_sqli_qa.py` (4,007 s e 4,005 s) com revisões concorrentes; isolados passam 3/3 (~11,7 s). Código fora do diff. |
| Corrida final (`logs/canonical-rs.log`) | **0 failed, 8854 passed, 99 skipped, 5 warnings, 3494 subtests, 639,79 s, exit 0** | Ver nota de concorrência. |
| Qdrant efémero (`logs/qdrant-ephemeral-5b.log`) | 31 passed, exit 0 | `AI_QDRANT_URL=http://127.0.0.1:26333`, `LUNA_REQUIRE_SERVICES=1`, `--rm`, sem volume, 0 coleções antes e depois; contentor removido. Não tocou no 6333. |

Nota de concorrência: o hook de fecho lançou a sua suite no mesmo worktree durante a corrida final. A do hook deu 1 failed (`test_cli_guard_survives_unset_inside_the_sandbox`: `write-back interrompido`), porque duas suites concorrentes partilham a cópia e o write-back de `RAIZ`. É colisão de execuções simultâneas e não regressão: o mesmo teste passa isolado e na corrida final. Não ficou marcador residual no worktree. Fica a observação: o hook pode colidir com qualquer suite lançada manualmente no mesmo worktree.

## 99 skips (corrida final)
| Grupo | N | Natureza |
|---|---|---|
| Qdrant ausente | 65 | serviço (127.0.0.1:6333 parado; `luna-qdrant` Exited) |
| Qdrant e Ollama ausentes | 31 | serviço e modelo/endpoint |
| Ollama ausente | 2 | serviço (inclui `TestRealMultiAgentEndToEnd`) |
| `AI_GATEWAY_LIVE=1` não definido | 1 | limitação deliberada (prova live) |

Nenhum é "passed": são capacidades NÃO demonstradas nesta máquina. Só o ficheiro 5b foi exercitado com Qdrant real. Bloqueiam a qualificação completa os 33 que exigem Ollama (jogo aberto, GPU partilhada) e os 65 que exigem Qdrant (têm de correr com Qdrant efémero e `LUNA_REQUIRE_SERVICES=1` no gate de qualificação).

## Auditorias
- Semgrep T3 (5 ficheiros finais): 0 findings, 0 erros.
- sec-review: sem bypass de autorização nem escalada de isolamento. Achados fechados: vocabulário de input fechado e tudo-input a dar `set()` (corrigidos e testados), ReDoS (truncagem), `REQUIRE_SERVICES` estrito. Residual BAIXO: `runtime_exec.py` ainda passa `req.argv` não resolvido em `LUNA_MCP_ARGV` (funcional, não explorável, fora do âmbito pedido); objetivos acima de 4096 caracteres não são alcançáveis (hierarchy limita a 200); um nó só de leitura que reivindica o seu input pode bloquear um escritor legítimo (DoS fail-closed).
- verifier: 4 rondas, a última sem bloqueadores. A última alteração (regra de agregação só para não-inputs) teve verifier e Semgrep, mas não uma nova sec-review (alteração no sentido fail-closed).

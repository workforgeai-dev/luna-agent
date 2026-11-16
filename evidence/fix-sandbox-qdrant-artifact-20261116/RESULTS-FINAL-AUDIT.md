# Auditoria final, suite limpa e gate Qdrant (2026-11-16)

Modelo: Claude Sonnet 5.5. Substitui, para a suite canónica, a evidência "sem outras cargas" do `RESULTS.md` (essa corrida sobrepôs-se a uma suite lançada pelo hook; o `canonical-rs.header` dizia "sem outras cargas", o que estava incorreto).

## Suite canónica limpa (HEAD `744ddc9`)
- Comando: `.venv/bin/python -m pytest -q -rs -p no:cacheprovider` (Python 3.14.10), `AI_QDRANT_URL` e `LUNA_REQUIRE_SERVICES` não definidos.
- Resultado: **0 failed, 8854 passed, 99 skipped, 5 warnings, 3494 subtests, 637,01 s, exit 0** (`logs/canonical-clean.log`, `.exit`, `.header`).
- Isolamento: nenhum pytest nem subagente ativo no arranque; o turno ficou aberto durante a corrida, por isso o Stop hook não pôde lançar uma segunda suite. Limite: o hook e o worktree não foram impedidos tecnicamente de colidir, só evitados por sequência.

## Correção da premissa dos "65 testes só de Qdrant"
Dos 65 skips atribuídos só a Qdrant, 6 (`test_freeze_a4_rag_ghosts.py`) fazem também um POST ao endpoint de embeddings (Ollama) em `_qdrant_ok`: não são só de Qdrant e ficam de fora. Os restantes eram 58 (3 ficheiros de publicação 5b5) mais o teste 5b já qualificado: 59.

## Gate Qdrant (`tools/run_qdrant_gate.sh`, `logs/qdrant-gate-final.log`)
- 3 ficheiros de publicação (58 testes) tinham `127.0.0.1:6333` fixo e `skipif`: com Qdrant real em 26333 e `LUNA_REQUIRE_SERVICES=1` davam **58 skipped** (vermelho demonstrado). Passaram a usar `_env.QDRANT` e `service_gate`.
- Execução: Qdrant efémero (`--rm`, `--pull=never`, sem volumes, só `127.0.0.1:26333`), `AI_QDRANT_URL` para esse porto, `LUNA_REQUIRE_SERVICES=1`, 4 ficheiros (3 de publicação + `knowledge_plane_5b_reliability`): **78 passed, 0 skipped, exit 0, 100,64 s**; 0 coleções antes e depois; contentor removido; 26333 libertado; 6333 não tocado.
- Estrito sem serviço (porto morto 26999): 58 errors (exit ≠ 0). Local sem serviço: 58 skipped com razão.
- O script devolve exit 4 se existirem skips.

## 99 skips restantes (corrida limpa)
| Grupo | N |
|---|---|
| Qdrant ausente, sem corrida em modo normal (59: já qualificados pelo gate acima) | 59 |
| Qdrant e Ollama (26 + 4 + 1) | 31 |
| Qdrant/embed (`freeze_a4`, exige Ollama) | 6 |
| Ollama (metadata 1, endpoint 1) | 2 |
| `AI_GATEWAY_LIVE=1` não definido | 1 |
Total sem Ollama necessário por demonstrar: 0 dos 59; por demonstrar com Ollama: 40 (31 + 6 + 2 + 1 gateway).

## Gates de código sobre o estado final
- Semgrep T3: 10 ficheiros (5 de código, 5 de teste), depois 4 de teste e o script: 0 findings, 0 erros.
- verifier: ronda completa sobre `0cb94f0..e501c14` (mutação: sem a correção falham 13 testes de sandbox e 19 de artefacto), ronda sobre o delta de testes Qdrant. Achados tratados: bug de caminho relativo no script (corrigido), imagem sem `--pull=never` (corrigido), oráculo de rede fraco em `test_run_venv_interpreter` (reforçado; sem o mount falham 7 testes), cabeçalho de evidência incorreto (corrigido neste documento).
- sec-review (estado final + delta): sem achados críticos nem altos; os 3 riscos residuais avaliados como NÃO MATERIAIS (ver relatório final).
- Residuais aceites, documentados e não alterados: (1) `tests/_env.py` usa 6333 por omissão sem `AI_QDRANT_URL`: um `pytest` manual contra o Qdrant persistente poderia criar/apagar coleções com prefixo próprio (`luna_5b5_*`, nomes exatos); o gate só fica seguro através do script; (2) `runtime_exec.py:755/760` `LUNA_MCP_ARGV` não resolvido (já existia, não explorável); (3) nó só de leitura que reivindica o input, DoS fail-closed intra-task; (4) venv só de leitura em `run`; (5) o modo estrito só existe se `LUNA_REQUIRE_SERVICES` for definido, o que o script faz mas nada no repositório impõe.
- Não houve nova sec-review sobre a última alteração do script (skip → exit 4) nem do `test_run_venv_interpreter`; ambas só tornam o gate mais estrito e o script foi exercitado de facto (exit 0, 78 passed).

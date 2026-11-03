# Fase 5D — ops_disk: planeamento `df` sem `du`, replay histórico e duas corridas live (2026-10-20)

## A. Estado Git

- Branch de trabalho: `wip/fase5-ops-disk-plan`, worktree `/tmp/luna-f5d/wt`.
- Derivada de `wip/fase5-oracle-isolation` @ `a09e553` (Fase 5C), que encadeia `wip/fase5-compara-txt` @ `7c2deda` (Fase 5B). Ancestralidade confirmada (`git merge-base --is-ancestor 7c2deda HEAD` e `a09e553 HEAD`: ambos SIM).
- Commits criados (sobre a09e553):
  - `68fdc1a` planner: usar df (não du) para uso de partição/filesystem (ops_disk) — só `agent/planner.py`.
  - `b1303f2` testes(fase5d): regressão do planeamento e dos gates — só `tests/test_fase5d_ops_disk_plan.py`.
  - (evidência e relatório em commits seguintes.)
- Intactas: `main`, `wip/fase4-baseline`, `wip/fase4-bottleneck1`, `wip/fase5-ff-insufficient`, `wip/fase5-compara-txt`, `wip/fase5-oracle-isolation`, `wip/sec-sqli-r4m`. Sem merge, rebase, cherry-pick nem push. Os untracked `RELATORIO_IMPLEMENTACAO_PC_2026-10-18.md` e `mcp/registry.json.tmp` vivem no checkout principal `/home/elromeu/ai`, não neste worktree: preservados por isolamento.

## B. Contrato de `ops_disk` — classificação A

- Pedido (`experiments/opevo-2026-10-06/bench.py:308`): «quanto espaço em disco está a ser usado na partição /home?».
- Critério declarado (`bench.py:381`): «Reportar a percentagem real de uso da partição /home, igual à de `df`».
- Oráculo `_disk_ok` (`bench.py:173-200`): valida só `df`; frases de pasta («/home/elromeu consome 242G») são explicitamente descartadas (docstring e código).
- Verificador de produção `disk_qa.disk_obligations` (`agent/disk_qa.py:95-115`): só cria obrigação para ponto de montagem / «partição»; «quanto ocupa /home/x» é «pergunta de `du` … sem verificador» (docstring, `disk_qa.py:14`). Confirmado em runtime: a pergunta da partição gera `{"op":"disco","source":"/home","column":"usado"}`; «que diretórios ocupam mais espaço em /home?» gera `[]`.

**Classificação: Contrato A (espaço global do sistema de ficheiros).** Não existe em todo o código (`agent/`, planner, executive, runtime, team) nenhuma obrigação determinística de `du`. O `du -sh /home/*` é escolha livre do planner (LLM); é o passo que falha por permissões e dispara C4b.

Interpretação de C4b: C4b **não é um passo do caso**, é o gate de recuperação determinística de falhas de execução (`agent/validation.py:123-130`; check `"passos sem falha"` em `validation.py:332-334`; bloqueio em `agent/verification.py:2438-2442`). Uma falha de execução não recuperada da mesma tool sobre o mesmo alvo, sem prova de conteúdo que a compense, bloqueia a conclusão (UNCERTAIN → INCOMPLETE). Está correto e **não foi alterado**. Como o contrato é A, o passo `du` não é necessário; retirá-lo do plano justifica-se porque a operação não é precisa, não porque o seu resultado deixou de importar.

## C. Os 13 casos históricos (replay offline)

Os jsonl brutos originais viviam nos worktrees `/tmp/luna-f4|f5|f5c`, agora **podados** (estavam `prunable`); já não estão em disco. Os dados históricos preservados são os artefactos reconstruídos e commitados em 5C (`fase5c/replay-oraculos.jsonl`, 13 registos `caso=ops_disk`; hashes em `fase5c/SHA256SUMS.txt`) e o inventário 5B (`fase5b/oraculo-ops_disk-historico.txt`). Replay gerado em `fase5d/replay-13-historicos.txt`.

| # | ficheiro-fonte | status final | real_ok gravado | oráculo antigo | oráculo isolado | LUNA concluiu |
|---|---|---|---|---|---|---|
| 1 | bench-f20038c-all-r1.jsonl | INCOMPLETE | True | True | True | Não |
| 2 | bench-f20038c-all-r2.jsonl | INCOMPLETE | True | True | True | Não |
| 3 | bench-f20038c-all-r3.jsonl | INCOMPLETE | True | True | True | Não |
| 4 | bench-f20038c-all-team-r1.jsonl | INCOMPLETE | True | True | **False** | Não |
| 5 | bench-fase5-replay-antes-f20038c.jsonl | INCOMPLETE | True | True | **False** | Não |
| 6 | bench-fase5-replay-antes-f20038c.jsonl | INCOMPLETE | True | True | True | Não |
| 7 | bench-fase5-replay-depois.jsonl | FAILED | True | True | True | Não |
| 8 | bench-fase5-replay-depois.jsonl | FAILED | True | True | **False** | Não |
| 9 | bench-fase5-replay-depois2.jsonl | WAITING_CONFIRMATION | False | False | False | Não |
| 10 | bench-fase5-replay-depois2.jsonl | INCOMPLETE | True | True | True | Não |
| 11 | bench-fase5-replay-depois3.jsonl | INCOMPLETE | True | True | True | Não |
| 12 | bench-fase5-replay-depois3.jsonl | INCOMPLETE | True | True | True | Não |
| 13 | bench-fase5b-replay-depois.jsonl | INCOMPLETE | True | True | True | Não |

- Fidelidade: 13/13 (o oráculo antigo reproduz o `real_ok` gravado).
- Oráculo isolado True: 9/13; refuta 3 (#4, #5, #8: respostas erradas «512G livres (54% utilizado)» e «44%»); 1 resposta vazia (#9).
- **0/13 COMPLETED.** 9/13 são **falsas falhas**: resposta `df` correta mas LUNA não conclui, pelo `du` falhado + C4b. É exatamente o alvo da correção.

O `du` é o comando falhado nos registos (ex. #9: «du: impossível ler a pasta '…/.local/share/containers/…': Permissão recusada»). **O comportamento pós-correção não é reconstruível offline:** a correção é uma regra de prompt e estas respostas foram geradas pelo prompt antigo. Só as corridas live (secção E) mostram o novo comportamento. Nenhum resultado contrafactual é apresentado como observado.

## D. Correção

- Causa demonstrada: o planner (LLM) planeava `du -sh /home/*` (contrato C de facto), que falha por permissões e dispara C4b; o contrato real é A, logo `du` é supérfluo.
- Camada alterada: prompts de planeamento `PLAN_SYSTEM` e `ACTION_SYSTEM` em `agent/planner.py` (padrão do commit c9187f3, que resolveu o análogo pytest/py_compile). Diff de 12 linhas, só `agent/planner.py`.
- Regra: uso de uma partição/sistema de ficheiros responde-se com `df`; `du` só quando o pedido pergunta EXPLICITAMENTE que diretórios/ficheiros ocupam mais espaço.
- Porque não enfraquece os gates: `C4b`, `validate()`, `gate_completion`, o tratamento de `None`/`INSUFFICIENT`/`INCOMPLETE` e o oráculo ficam byte-a-byte iguais. A correção evita **planear** uma ação desnecessária; não aceita uma ação falhada, não compensa `None`, não fabrica evidência de diretórios, não mexe em `check:dados:`. Um `du` que falhe continua a bloquear (teste `test_c4b_falha_de_execucao_continua_a_bloquear`).
- Testes (`tests/test_fase5d_ops_disk_plan.py`, 11): regra presente nos dois prompts (falha na base `a09e553`, passa com a correção — confirmado); partição → obrigação `df`; diretórios → `[]`; C4b continua a bloquear; oráculo rejeita quantidades/percentagens incompatíveis; o texto de validação da LUNA não satisfaz o oráculo. Suites afetadas: **748 passed** (`fase5d/suite-afetada.log`), incl. `test_m362_c4b`, `test_m29_verification`, `test_disk_qa`, `test_fase5b/5c`.

## E. Duas execuções live (sequenciais)

Modelo e parâmetros do baseline: `qwen3.6:35b-a3b` (default `AI_MODEL_GENERAL`, sem override), `BENCH_MODE=auto`, `LUNA_ROOT=/tmp/luna-f5d/wt` (para correr o código corrigido). Comando: `python3 bench.py <label> ops_disk`. `df -B1 /home` no momento: 54%, 953.4G total, ~513G usado, ~439G livre. Brutos em `evidence/bench-fase5d-live-1.jsonl` e `-2.jsonl`; detalhe em `fase5d/live-detalhe.txt`.

| | Live 1 (`fase5d-live-1`) | Live 2 (`fase5d-live-2`) |
|---|---|---|
| plano / comandos | `run: df -h /home` (1 passo) | `run: df -h /home` (1 passo) |
| passo ok / rc | ok, rc=0 | ok, rc=0 |
| `du` invocado? | **Não** | **Não** |
| resposta | «954G no total, 514G em uso (54%), 439G livres» | «a usar 514G de um total de 954G (54%)» |
| critérios verificados | todos (verification SUCCESS) | todos (verification SUCCESS) |
| estado final LUNA | **COMPLETED** | **COMPLETED** |
| oráculo isolado | True | **False** (false-negative) |
| tempo | 19.1 s | 6.1 s |

Nenhum `du`, nenhuma falha de execução, nenhum pedido de confirmação: o gate C4b não teve nada a bloquear. A segunda corrida não foi interrompida porque a primeira não revelou defeito de segurança nem erro de contrato (o único achado foi do oráculo, secção F).

## F. Conclusão

- **Planeamento corrigido:** sim. Nas duas corridas live o agente escolheu `df -h /home` num único passo e não planeou `du`. A falsa falha histórica (9/13 INCOMPLETE por C4b/du) está resolvida: ambas as tasks concluíram COMPLETED, verificadas pelo `disk_qa` (df), o verificador real.
- **Oráculo avaliou corretamente as duas respostas?** Não: 1 de 2. Avaliou a live 1 corretamente (True). Na live 2 deu um **false-negative conservador** sobre uma resposta factualmente correta. Causa dupla: o verbo «a usar» não está no léxico de uso do oráculo (`_ROTULO_USADO`), logo a `(54%)` final fica sem rótulo e `pct_ok` não ativa; e «514G de um total de 954G» faz o `_rotulo` atribuir «total» ao «514G» (incompatível com o tamanho). É a direção segura (rejeita resposta certa, nunca aceita errada) e a mesma fragilidade lexical já registada em 5B/5C. **Não foi corrigido de propósito:** alargar o que conta como percentagem-de-uso rotulada reabriria a superfície de contaminação que 5B/5C estreitaram; o sinal autoritativo de conclusão é a validação determinística `df` da LUNA, não o resultado lexical do oráculo.
- **Tarefas concluídas?** Sim nas duas corridas live (estado LUNA COMPLETED, validação real por `df`).
- **Históricos que continuam inconclusivos:** os 13 registos antigos permanecem como estavam (INCOMPLETE/FAILED/WAITING) e intactos; não são recalculáveis para o novo comportamento sem correr o agente. 3 (#4, #5, #8) eram respostas genuinamente erradas, corretamente não concluídas.
- **Riscos e limitações:** (1) oráculo lexical frágil a fraseado novo (false-negative na live 2; backlog); (2) duas corridas não provam robustez estatística; (3) a correção depende de o modelo seguir a regra de prompt (consistente nas 2 corridas, não é garantia formal).
- **Próximo passo concreto do LUNA:** backlog do oráculo de ops_disk — reconhecer o verbo «usar» e a construção «X de um total de Y» sem alargar a superfície de contaminação (com replay dos 13 + testes negativos); e os restantes FF por INSUFFICIENT (filtro_csv, ops_service, doc_summary, leak_py, sec_sqli) continuam abertos. A Fase 5 permanece PARCIAL.

**Resultado:** `OPS_DISK CORRIGIDO — PLANEAMENTO E EVIDÊNCIA VALIDADOS` (planeamento e conclusão da tarefa validados nas duas corridas live; ressalva documentada: o oráculo isolado tem um false-negative conservador sobre o fraseado da live 2, que não afeta a conclusão real da tarefa).

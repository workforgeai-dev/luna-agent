# Team E2E repair and final qualification

## A. Veredicto executivo

**BLOCKED.**

A correção determinística do teste E2E foi concluída e validada. O finding
MEDIUM foi confirmado, corrigido e revisto de forma independente; um HIGH
introduzido na primeira correção (`done.errors == []`) foi detetado pelo revisor
e removido sem relaxar o critério de sucesso.

O E2E real, a prova live 3/3 e a suite canónica limpa continuam **BLOCKED**:
AICO está ativa e o Ollama tem residente `qwen3.8:27b-opencode`.

## B. Resultados por dimensão

| Dimensão | Estado | Evidência |
|---|---|---|
| E2E test contract | **VERIFIED deterministicamente** | `COMPLETED` obrigatório; 98 testes de equipa sem o E2E real |
| Planner failure | **VERIFIED deterministicamente** | 4 testes; timeout/truncamento/publicação/síntese |
| Mensagens | **PARTIALLY VERIFIED** | vazio no caminho planner antes de publish; preservadas na falha de síntese |
| Causa concreta de `messages=[]` | **PARTIALLY VERIFIED** | mecanismo confirmado; exceção histórica concreta não confirmada |
| Delegação live | **BLOCKED** | AICO ativa; harness exit 2 |
| STRICT 3/3 | **BLOCKED** | sem Task IDs novos |
| Suite canónica | **BLOCKED** | não executada em ambiente limpo |
| Revisão independente | **VERIFIED no diff** | HIGH resolvido; sem findings abertos |
| Segurança | **VERIFIED no estado observado** | sem alterações de runtime, gates ou autorização |

## C. Causas raiz

### Finding MEDIUM no teste E2E

O teste aceitava `COMPLETED`, `FAILED` e `INCOMPLETE` e depois exigia
mensagens, `FINDING/STATUS`, `DECISION` e resultado. Uma falha do planner antes
do primeiro `_publish` deixa `agents` preenchido e `messages` vazio; o teste
aceitava o terminal e falhava nas asserções seguintes.

Correção: o caminho de sucesso exige `TaskState.COMPLETED`; os caminhos
`FAILED`/`INCOMPLETE` ficam nos testes determinísticos próprios.

### HIGH detetado na revisão independente

A primeira versão exigia `done.errors == []`. O runtime regista erros
`[infrastructure]` de pós-processamento sem transformar `COMPLETED` em falha,
especialmente com Qdrant/memória indisponíveis. Isso produzia um falso negativo.

Correção: `done.status == COMPLETED` mantém-se; `done.errors` pode conter erros
de pós-processamento para diagnóstico.

### Planner

A cadeia é factual:

- `_round_planner` preenche `agents`;
- chama `_plan`;
- só depois publica a primeira mensagem.

Uma exceção em `_plan` deixa agentes sem mensagens. O runtime já captura
`LLMError`/exceções em `done.errors` e no event log; não foi necessária uma
alteração de produção.

## D. Git

- Branch: `evolution/luna2-final-reliability`
- Base: `6cc409e170782364954003411824b9d89eb0849b`
- HEAD inicial: `827fa2cc334fadca295fe28626075f60d239b828`
- Commits desta missão:
  - `4216c3f` test(luna2): separate team success from planner failure paths
  - `8033aeb` fix(luna2): allow benign post-processing errors in team E2E
- HEAD final: commit de evidência desta missão, indicado na resposta final.
- Ficheiro de código/teste alterado: `tests/test_team.py`.
- Nenhuma alteração de runtime, autorização ou STRICT.
- Sem push, merge, rebase, cherry-pick ou deploy.

## E. Testes

```
python -m pytest -q tests/test_team.py -k 'not RealMultiAgent'
98 passed, 1 deselected

python -m pytest -q tests/test_team.py::TestPlannerFailureObservability
4 passed

python -m pytest -q tests/test_agent.py tests/test_runtime_exec.py \
  tests/test_m28_hierarchy.py tests/test_m29_verification.py
259 passed
```

O E2E real não foi executado por bloqueio ambiental. A suite canónica não foi
executada. Nenhum teste foi convertido em skip para obter verde.

## F. Segurança

- Teste de sucesso não aceita `FAILED`/`INCOMPLETE`.
- Erros de modelo continuam a impedir `COMPLETED`.
- Erros de infraestrutura de pós-processamento ficam visíveis, sem falso
  negativo.
- Falhas de publicação e síntese não são convertidas em sucesso.
- Nenhuma alteração de autorização, policy, scope, budget, STRICT ou
  verificadores.
- Sem findings CRITICAL/HIGH/MEDIUM abertos no diff revisto.
- AICO, D17, `/mnt/cofre`, Qdrant e coleções persistentes não foram tocados.

## G. Evidências

Diretoria:

`/home/elromeu/ai-worktrees/luna2-final-reliability/evidence/team-e2e-final-qualification-20261108/`

- `REPORT.md`
- `ENVIRONMENT.md`
- `E2E-TEST-ANALYSIS.md`
- `PLANNER-FAILURE-DIAGNOSIS.md`
- `TEAM-E2E-RESULTS.md`
- `LIVE-DELEGATION-3-OF-3.md`
- `SUITE-RESULTS.md`
- `INDEPENDENT-REVIEW.md`
- `logs/team-focused.log`
- `logs/team-planner-observability2.log`
- `logs/runtime-focused.log`
- `logs/live-harness-refusal.log`
- `SHA256SUMS`

## H. Limitações

- E2E real não executado.
- Live 3/3 não executado.
- Suite canónica não executada.
- Causa concreta da exceção histórica do planner não confirmada.
- Revisão independente cobre o diff, não a execução real.
- A correção do teste não prova a integração real; apenas elimina o oráculo
  contraditório.

## I. Próximo passo prioritário

Assim que AICO terminar e `qwen3.8` deixar de estar residente, correr o E2E real
com `qwen3.6:35b-a3b` e capturar `done.errors`/event log; de seguida executar a
prova STRICT 3/3 e, só no fim, a suite canónica limpa.

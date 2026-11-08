# Security and integrity review

## Gates verificados

- Nenhuma alteração de autorização, policy, scope, budget, STRICT,
  verificadores ou gates de conclusão.
- Nenhuma evidência de cross-write foi introduzida.
- Nenhuma coleção persistente, `AI_KNOWLEDGE_PLANE`, AICO, D17 ou `/mnt/cofre`
  foi tocada.
- O harness recusou execução com modelo residente incompatível.
- `AI_KNOWLEDGE_PLANE=0` preservado.
- Testes de segurança/recovery/P1: `116 passed, 16 subtests`.

## Findings

### MEDIUM pré-existente, corrigido

`agent/team.py::_round_workers`/`_round_deliberation` engoliam `LLMError` de
workers. A task podia fechar `COMPLETED` sem erro `[model]`.

Correção `4ef6c9c`: `LLMError` é separada do `except Exception`, registada e
relançada; o runtime marca `FAILED`/`INCOMPLETE`. Regressão determinística
adicionada.

### LOW pré-existente de teste

O E2E exigia apenas `{"FINDING","STATUS"} & msg_types`; `STATUS` sozinho podia
satisfazer a condição. Agora exige `FINDING` e `STATUS` separadamente.

### Riscos residuais

- A prova live e a suite completa não foram executadas por bloqueio ambiental.
- A causa histórica concreta do planner não foi recuperada.
- A validação de symlink/TOCTOU foi testada deterministicamente, não numa
  corrida multi-processo live.
- O oráculo externo não inclui Task ID no JSON; permanece uma limitação formal
  documentada.

Nenhum finding CRITICAL/HIGH/MEDIUM permanece aberto no diff desta missão.

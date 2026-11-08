# Proveniência live

## Resultado

**BLOCKED.** Não foram produzidas evidências live nesta missão.

Não existem vínculos novos entre Task ID, artefacto, referência e oráculo para
avaliar. Não foram reapresentados os resultados históricos como se fossem
novos.

## O que continua válido do histórico

A missão de integridade anterior verificou, no âmbito testado:

- `task_id` do artefacto comparado com a task atual;
- SHA do workspace antes e depois da leitura da cópia;
- SHA dos bytes lidos do ArtifactStore;
- rejeição de referências obsoletas e de artefactos de outra task.

Os 12 testes TOCTOU/STRICT continuam no HEAD, mas não foram repetidos nesta
missão.

## Oráculo externo

O hash histórico dos três `oracle.json` positivos é:

`7585abf88fc54b99ff93e2b267876bf5c41cd5d6b845ef9dfdb8c5ab325ab8a2`

É o hash do output JSON determinístico do oráculo, não do código. Os três runs
históricos têm IDs distintos. O oráculo externo não inclui Task ID nem um
recibo criptográfico da execução; essa limitação formal continua, mas não foi
classificada como defeito sem demonstração de reutilização aceite pelo runtime.

## Vínculo que falta demonstrar nesta missão

Para cada run live futuro, será necessário provar:

- Task ID novo;
- Run ID novo;
- artefactos e hashes associados;
- referências de evidência A e B;
- resultado do oráculo associado ao mesmo workspace e à mesma task;
- impossibilidade de usar uma evidência de outra execução.

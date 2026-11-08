# LUNA 2.0 — Final live delegation proof

**Data:** 2026-11-08
**Branch:** `evolution/luna2-final-reliability`
**Base:** `4f4464bc0193e87beabd3af62c88fc94204ae4a0`
**Modelo:** `qwen3.6:35b-a3b`, digest
`096fdbd02fe620fc10cbeb6537e080f8041aece851e5d696aed024d4f70f2e47`,
Q4_K_M.

## 1. Resultado

A delegação real voltou a ocorrer, mas a prova completa **não** foi atingida.

| Critério | Resultado |
|---|---|
| Decisão positiva de delegação | **VERIFIED** (run 1 e 2) |
| Três folhas independentes | **VERIFIED** |
| Execução das folhas | **VERIFIED** (3/3 e 4/4 completas) |
| Uma ação por folha | **FAILED** |
| Dependência sem execução prematura | **VERIFIED** (run 2) |
| Verificação individual | **VERIFIED** nos artefactos de cada folha |
| Agregação parent | **PARTIALLY VERIFIED** |
| `summary.md` criado e coerente | **VERIFIED** pelo oráculo |
| Parent COMPLETED | **FAILED** (INCOMPLETE) |
| Repetibilidade 3/3 | **NOT VERIFIED** |

## 2. Tentativas

### Run 1, task `c43a7f21211d`

Quatro folhas, quatro subtarefas COMPLETED/verificadas, `summary.md` correto,
oráculo independente aprovado. Parent INCOMPLETE porque o requisito textual
`files=...` foi classificado como ambíguo. O modelo fez 14 ações; cada folha
fez trabalho além da sua.

### Run 2, task `762fe1fc622e`

Quatro folhas. `t1`, `t2` e `t3` COMPLETED/verificadas; `t4` PENDING. O
`SUBGOAL` `sg1` ficou BLOCKED nos seus critérios de conteúdo apesar de os três
artefactos existirem. `sg2` dependia de `sg1`; `t4` herdou a dependência e
nunca ficou READY. `summary.md` foi escrito por workers, mas o parent não o
aceitou. Oráculo independente aprovou os quatro ficheiros.

## 3. Causa raiz

1. O planner cria um `SUBGOAL` agregador com critérios de conteúdo que não
   são fechados pelo gate de evidência; o filho que agrega fica bloqueado.
2. O contexto de `next_action` de cada subtarefa inclui o pedido global; o
   modelo reexecuta trabalho de outras subtarefas, excedendo o requisito de
   uma ação por folha.
3. A formulação com `files=...` introduziu uma ambiguidade de conclusão.

## 4. Oráculo independente

Fora do runtime, verifica exatamente os quatro nomes, os conteúdos esperados,
`total=66` e as referências no summary. Ambos os run retornaram `ok: true`.
O oráculo não usa `COMPLETED`, `verified` ou qualquer estado do agente.

## 5. Testes

Os testes focados da missão anterior continuam a ser a evidência de regressão:
293 passed na delegação/hierarquia/team, 115 passed em segurança/recovery e 23
passed em observabilidade/M28/P1. Não houve alteração de código nesta missão.

Suite integral: não reexecutada. A última execução canónica conhecida continua
com três falhas externas documentadas em
`LUNA-2.0-FINAL-RELIABILITY-QUALIFICATION.md`.

## 6. Segurança e limites

- Operações `SAFE_WRITE` dentro de workspace temporário.
- Sem `run`, shell, Python, `--yes`, `human_only` ou operações externas.
- Sem alteração de thresholds, action budget, scope ou critérios.
- `scope_id` vazio porque não foi usado `--authorize`; não é uma autorização
  explícita e deve ser corrigido numa prova futura.
- Nenhum segredo ou chave foi copiado para a evidência.
- Revisão independente: **NOT VERIFIED**, o provider devolveu saldo
  insuficiente.

## 7. Próxima correção mínima

Sem aumentar autonomia ou budget:

1. Fechar o `SUBGOAL` quando os filhos estiverem DONE/verificados e os
   critérios de conteúdo forem satisfeitos por evidência de artefacto, ou não
   criar critérios de conteúdo num contentor que só agrega filhos.
2. Restringir o contexto de cada subtarefa ao seu objetivo e ao contexto
   estritamente necessário, impedindo que o modelo escreva ficheiros de outras
   folhas.
3. Repetir só depois de uma execução com exatamente uma ação por folha e
   parent COMPLETED, em três workspaces independentes.

Não criar Phase 8.

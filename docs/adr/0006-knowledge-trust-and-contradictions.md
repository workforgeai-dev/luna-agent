# ADR 0006 — Confiança epistémica separada de relevância; contradições preservadas

**Estado:** proposto para a Fase 5; não implementado.
**Data:** 2026-11-06.

## Contexto

O sistema já tem `Chunk.score`/rerank, `MemoryItem.confidence`, estados
epistémicos e `consolidate()` por confiança. O risco é tratar similaridade,
ranking ou repetição de um modelo como prova de verdade, ou resolver
contradições escolhendo silenciosamente a fonte mais conveniente.

## Decisão

1. `retrieval_score`/`rerank_score` são **apenas ranking**; nunca alteram
   `trust_class`.
2. `trust_class` é uma escala ordinal explícita
   (`VERIFIED_FACT`, `CORROBORATED`, `USER_ASSERTED`, `EXTERNAL_DECLARED`,
   `MODEL_INFERENCE`, `HYPOTHESIS`, `UNKNOWN`, `CONTRADICTED`), atribuída por
   regras determinísticas e evidência registada.
3. Um LLM nunca promove uma claim a `FACT`/`VERIFIED_FACT`; repetição do mesmo
   modelo/origem não é corroboração independente.
4. Contradições elegíveis são preservadas e apresentadas em conjunto; resolução
   só com autoridade/independência/evidência/validade. Empate fica
   **`CONTRADICTED`**, nunca escolhido por score/recência.
5. Promoção automática de memória compara confiança/evidência antes de
   `SUPERSEDE`; um candidato mais fraco nunca substitui um item mais forte.
   `CONFLICTING` (epistemic) mapeia para `CONTRADICTED` na fronteira; `CONFLICTED`
   não é termo canónico.
6. A apresentação mostra sempre a classe e a citação; o modelo pode sintetizar,
   mas o resultado é `MODEL_INFERENCE`, não prova.

## Alternativas rejeitadas

- **Score único de verdade:** mistura relevância e confiança; não auditável.
- **LLM como juiz de verdade:** não determinístico, manipulável, sem evidência.
- **Escolher sempre a fonte mais recente:** recência não é autoridade.
- **Colapsar contradições:** perde informação e pode induzir decisões erradas.

## Consequências

- O contexto pode conter duas versões contraditórias; o planner tem de lidar com
  incerteza em vez de receber uma resposta artificialmente limpa.
- Mais metadados e latência de agregação; compensa em auditabilidade.
- Necessidade de calibração de `CORROBORATED` (independência de fontes).

## Critérios de reversão

Se a apresentação de contradições se tornar impraticável, manter a preservação
e resolução explícita, mas limitar a apresentação a um resumo com ambas as
citações; nunca voltar à escolha silenciosa.

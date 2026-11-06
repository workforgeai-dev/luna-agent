# ADR 0007 — Envelope de contexto com citações e fence não confiável

**Estado:** proposto para a Fase 5; não implementado.
**Data:** 2026-11-06.

## Contexto

`ContextProvider` já aplica precedência, dedup, orçamento e fence
`<<<CONTEUDO-NAO-FIAVEL>>>`. O que falta é um envelope estável que permita ao
planner/executor distinguir instruções de dados, citar a origem exacta e auditar
o que foi usado, sem depender de marcadores textuais frágeis.

## Decisão

1. `KnowledgeBundle` é a única entrada de conhecimento no prompt: lista de
   `ContextFragment` com `citation_id`, `entity_id`, `source_id`,
   `document_version`, `chunk_id`, `trust_class`, `validity`, `text_hash` e
   `fence_nonce`.
2. O conteúdo é serializado num envelope **estruturado e parseable** pelo
   runtime (campos separados para dados, citações, validade), obrigatório no
   caminho novo; fence/nonce por run é defesa em profundidade, não a única
   defesa. Marcadores fixos actuais mantêm-se só como compatibilidade.
3. System prompt/políticas/instruções do utilizador ficam fora do envelope; o
   envelope é marcado como dados não confiáveis.
4. Citações no output só podem referenciar `citation_id` fornecidos no bundle;
   IDs inventados são rejeitados.
5. O assembler regista `inserted`/`dropped` com motivo; o orçamento é por
   tokens e tiers actuais (HOT/WARM/COLD).
6. Conteúdo sem proveniência suficiente não entra como facto; pode entrar como
   `UNKNOWN` apenas se o chamador o pedir explicitamente.

## Alternativas rejeitadas

- **Concatenar texto solto com headers:** fácil de forjar/escapar; sem citações
  estáveis.
- **Confiar no modelo para citar:** alucina IDs; exige validação.
- **Guardar todo o contexto em system prompt:** mistura autoridade e dados.
- **Fence apenas por string fixa:** um documento pode conter o marcador; o
  nonce e a validação de output reduzem a evasão, mas não neutralizam
  semanticamente instruções embutidas.
- **“JSON e/ou fence”:** ambíguo; o runtime tem de parsear o envelope para
  distinguir dados de instruções.

## Consequências

- Mais estrutura no prompt e no estado; melhor auditabilidade.
- Necessidade de adaptar planners/executores para ler o envelope.
- Compatibilidade com o formato actual durante a migração.

## Critérios de reversão

Se o envelope aumentar latência/erros de parsing, manter a estrutura de
citações e reduzir a serialização a um formato mais simples, preservando a
separação dados/instruções e a validação de citações.

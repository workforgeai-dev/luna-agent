# Provenance and evidence identity audit

## Contrato atual

O caminho A emite `check:conteudo:<target>#<rule>` com `ref`, um SHA-256
truncado a 16 hex do ficheiro lido. O caminho B emite
`artifact-conteudo:<target>#<rule>` a partir da cópia selada no
`ArtifactStore`.

A correção desta missão acrescenta três verificações ao caminho B:

1. `artifact.task_id == task.id` quando `task_id` existe;
2. o ficheiro atual do workspace tem de ter SHA compatível com o `ref` do
   caminho A;
3. os bytes lidos da cópia selada têm de ter SHA compatível com o mesmo `ref`.

Isto liga a evidência B à task, ao conteúdo atual do workspace, à cópia selada e
à regra/alvo do pedido. O caminho A continua a ser a observação do workspace; o
caminho B é a observação da cópia.

## Testes negativos executados

| Caso | Resultado |
|---|---|
| Evidência de outra Task ID (`task_id="outra"`) | rejeitada |
| Workspace alterado depois do check A | rejeitada |
| Cópia do ArtifactStore alterada | rejeitada |
| Corrida entre `path_of` e a leitura da cópia | rejeitada pelo recheck |
| Alvo em subpasta com o mesmo conteúdo | aceite (controlo positivo) |

Log: `logs/toctou-fixed.log`.

## Hash idêntico do oráculo

Os três `oracle.json` positivos têm o mesmo SHA-256:

`7585abf88fc54b99ff93e2b267876bf5c41cd5d6b845ef9dfdb8c5ab325ab8a2`.

Investigação:

- O hash é do **output JSON do oráculo**, não do código do oráculo.
- O output inclui os SHA-256 dos artefactos, os nomes dos ficheiros e o resultado
  `ok`. Como os três runs produziram exatamente os mesmos bytes e o mesmo
  resultado, o JSON é byte-a-byte igual e o hash é necessariamente igual.
- As três tasks têm IDs distintos no `task.json`: `f2225179cfa7`,
  `2ff873a3022d`, `f5a0c1cb45a9`. O oráculo é externo ao runtime e não inclui o
  Task ID no seu JSON.
- O oráculo não é consumido pelo runtime para decidir COMPLETED; é uma
  verificação post-hoc independente. A reutilização manual de um `oracle.json`
  antigo não é impedida pelo próprio oráculo; a integridade operacional depende
  do `task.json`, dos artefactos e do registo de execução.
- A igualdade dos hashes não é classificada como defeito. É esperada para um
  oráculo determinístico sobre os mesmos bytes.

Limitação: o oráculo não está criptograficamente ligado ao Task ID nem ao
registo de execução. Para uma cadeia de custódia formal, o output deveria ser
selado juntamente com o Task ID ou com um recibo de execução; não foi alterado
nesta missão para não reescrever evidência histórica.

## Riscos residuais

- `ref` é um prefixo de 16 hex (64 bits), herdado do desenho anterior. É
  suficiente para corrupção/escrita acidental, não para um adversário que possa
  forjar colisões de 64 bits.
- O `ArtifactStore` pode conter índices legados sem `task_id`; nesse caso a
  defesa de identidade não pode ser aplicada. O fluxo real
  `TaskManager`/`register_file` fornece sempre `task_id`.
- Regras de conteúdo que dependem de uma fonte (`convert`, `sorted`,
  `line_count`, `summary_of`, `docx_table`) podem não ter caminho B porque o
  caminho B não recebe a fonte; ficam em PARTIAL, nunca falsamente VERIFIED.
- A agregação parent foi validada pelos testes de hierarquia e pela prova live
  histórica; esta missão não repetiu a prova live no novo HEAD por ausência de
  modelo livre, pelo que a classificação é PARTIALLY VERIFIED nessa dimensão.

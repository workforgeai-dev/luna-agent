# TOCTOU adversarial tests

## Escopo

O objetivo é impedir que uma evidência STRICT seja emitida quando o ficheiro do
workspace ou a cópia selada no `ArtifactStore` mudam entre a leitura A
(`validation.content_checks`) e a leitura B
(`validation.artifact_content_evidence`).

## Cenários cobertos

| # | Cenário | Como é exercitado | Resultado |
|---|---|---|---|
| 1 | Alteração do workspace depois do check A | teste sequencial muda `report_a.md` antes de B | B ausente |
| 2 | Substituição atómica do ficheiro | a alteração é feita por `write_text`; o hash deixa de coincidir | B ausente |
| 3 | Eliminação depois do check A | `_workspace_bytes` devolve `None` | B ausente |
| 4 | Recriação com conteúdo diferente | hash atual difere do `ref` | B ausente |
| 5 | Symlink para fora do workspace | `_localizar_alvo` + `realpath` + `commonpath` | B ausente |
| 6 | Alteração do destino de symlink | a resolução atual é rejeitada se sair da raiz | B ausente |
| 7 | Alteração concorrente do ArtifactStore | cópia selada com conteúdo diferente do SHA registado | B ausente |
| 8 | Substituição do artefacto selado | SHA dos bytes lidos é recalculado | B ausente |
| 9 | Referência reutilizada depois de mudar | `ref` antigo vs. SHA atual do workspace | B ausente |
| 10 | Dados de execução anterior | `artifact.task_id` diferente de `task.id` | B ausente |
| 11 | Alvo em subpasta | `_localizar_alvo` resolve o mesmo ficheiro que o caminho A | B presente (positivo) |

Os testes 1–10 são fail-closed: a ausência do caminho B reduz
`independent_paths`; em HIGH o critério não fica VERIFIED. O teste 11 garante
que a correção não transforma um caso positivo legítimo em PARTIAL.

## Correção

Em `agent/validation.py`:

1. `_workspace_bytes` resolve o alvo com `_localizar_alvo`, a mesma função do
   caminho A, e mantém o confinamento por `realpath` + `commonpath`.
2. `artifact_content_evidence` compara o SHA atual do workspace com o `ref` do
   check A antes de ler a cópia.
3. Lê os bytes da cópia selada e recalcula o SHA; não confia apenas no
   `artifact.sha256` do índice.
4. Repete a leitura do workspace depois de ler a cópia, para o intervalo
   `path_of`/`read_bytes`.
5. Rejeita artefactos cujo `task_id` não corresponde à task atual.

## Teste de corrida

`TestStrictTOCTOURace` usa uma cópia selada separada do ficheiro do workspace.
Um callback em `path_of` altera o workspace exatamente entre a primeira leitura
e a leitura da cópia. O teste só passa se o recheck `after` rejeitar a
evidência. Não usa `sleep`; a intercalação é determinística.

## Resultados

```
python -m pytest -q tests/test_strict_independent_evidence.py --disable-warnings
12 passed
```

Logs: `logs/toctou-adversarial.log`, `logs/toctou-fixed.log`.

## Limitação residual

Não existe atomicidade universal contra um escritor externo arbitrário. Uma
escrita no workspace depois do último recheck e antes do consumo da evidência
pelo parent ainda pode ocorrer; o sistema deteta-a na leitura seguinte, mas não
pode impedir que um processo externo escreva. O que está garantido é:

- o caminho B nunca é emitido com uma cópia cujo SHA não coincide;
- o caminho B nunca é emitido se o workspace já divergiu no momento das duas
  leituras;
- uma evidência de outra task não é aceite;
- uma referência obsoleta não produz um novo caminho B.

A garantia não se estende a uma alteração posterior ao último recheck. Isto é
uma limitação estrutural do modelo de ficheiros partilhado, não uma promessa de
atomicidade transacional.

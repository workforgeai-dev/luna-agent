# STRICT negative tests

## Resultado desta missão

```
python -m pytest -q tests/test_strict_independent_evidence.py
12 passed in 0.54 s
```

Log: `logs/strict.log`.

## Cobertura verificada

- ficheiro do workspace alterado depois do check A;
- substituição atómica do ficheiro;
- eliminação após o check A;
- artefacto do ArtifactStore alterado;
- artefacto de outra task;
- symlink para fora do workspace;
- retarget de symlink;
- corrida determinística durante `path_of`;
- alvo em subpasta, como controlo positivo;
- referência obsoleta;
- dois caminhos STRICT no caso positivo.

## Limitação

Estes testes exercitam a validação e o caminho B, mas não substituem a prova
live 3/3 com modelo real. Não foram executados novos runs live nesta missão
porque AICO ocupa o Ollama.

Não foram alterados os verificadores, gates ou critérios STRICT.

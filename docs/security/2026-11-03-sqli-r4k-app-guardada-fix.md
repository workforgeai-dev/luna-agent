# Correção F1: regressão de mediação em `_app_guardada` (SQLi r4j/r4k)

**Data:** 2026-11-03
**Missão:** 4.1
**Âmbito:** `agent/sqli_qa.py`, `tests/test_sqli_qa.py`, documentação
**Branch:** `fix/sec-sqli-r4k-app-guardada`
**Base:** `1ae57a2` (HEAD de `evolution/agentic-master-2026-09-28`)
**Veredicto:** F1 VERIFIED. F2, F3 e F4 permanecem riscos residuais, fora do âmbito desta correção.

## 1. F1 e causa raiz

O commit `3bc0e5c` (r4k) acrescentou a `_app_guardada` uma exceção para desestruturação:

```python
if (isinstance(p, (ast.Tuple, ast.List)) and isinstance(pp, ast.Assign) and pp.value is p
        and all(isinstance(e, ast.Name) for a in pp.targets for e in getattr(a, "elts", [a]))):
    return False
```

O fallback `getattr(a, "elts", [a])` faz com que um alvo único `ast.Name` (`xs = [app]`) satisfaça a condição de "todos os elementos são nomes". Uma atribuição simples passou a ser tratada como a desestruturação legítima `x, y = app, 8000`.

Efeito: a app deixa de contar como guardada, `pedido_mediado` fica `False`, a fonte `request.*` fica fiável e o fluxo é classificado `vulneravel`. O gate devolve `True` para uma afirmação de SQL injection e `False` para a negação, quando a app está protegida por um wrapper que valida o `QUERY_STRING`. O resultado correto é `None`/`None`.

A auditoria independente (missão 4) demonstrou o defeito com um wrapper de **função**. Com um wrapper de **classe** o resultado já era `None`/`None`, porque `_app_entregue` reconhece a classe; por isso os testes existentes não apanhavam a regressão.

## 2. Comportamento antes e depois

Fonte canónica de cada cenário: app Flask, wrapper de função `so_numeros` que valida `QUERY_STRING` e só depois chama a app, rota com `conn.execute(f"... {request.args['id']}")`.

| Cenário | Antes (`3bc0e5c` / HEAD) | Depois |
|---|---|---|
| `xs = [app]` + `so_numeros(xs[0])` | `True` / `False` | `None` / `None` |
| `xs = (app,)` + `so_numeros(xs[0])` | `True` / `False` | `None` / `None` |
| `w = app, 8000` + `so_numeros(w[0])` | `True` / `False` | `None` / `None` |
| `def cria(): return Flask(__name__); app = cria(); apps = [app]` + `so_numeros(apps[0])` | `True` / `False` | `None` / `None` |
| Controlo A: `x, y = app, 8000` + `so_numeros(x)` | `None` / `None` | `None` / `None` |
| Controlo B: `app, db = Flask(...), ...` sem wrapper | `True` / `False` | `True` / `False` |

Nota sobre o Controlo B: o cenário documentado no r4k (`test_guardas_isoladas_r4k`) é a desestruturação sem wrapper, que continua `True`/`False`. A variante com wrapper de classe (`SoNumeros(x)`) é `None`/`None` antes e depois, porque o wrapper de classe já era reconhecido por `_app_entregue`; o patch não altera esse resultado. O controlo implementado usa o caso realmente documentado.

## 3. Patch aplicado

`agent/sqli_qa.py`, `_app_guardada`:

```python
if (isinstance(p, (ast.Tuple, ast.List)) and isinstance(pp, ast.Assign) and pp.value is p
        and len(pp.targets) == 1 and isinstance(pp.targets[0], (ast.Tuple, ast.List))
        and len(pp.targets[0].elts) == len(p.elts)
        and all(isinstance(e, ast.Name) for e in pp.targets[0].elts)):
    return False                      # `w, porta = app, 8000`: liga-se elemento a elemento
```

A exceção só se aplica quando existe uma única target, essa target é um padrão Tuple/List, o número de elementos coincide e todos são nomes. `xs = [app]`, `xs = (app,)`, `w = app, 8000`, `a = b = [app]` e `a: list = [app]` deixam de ser confundidos com desestruturação. `x, y = app, 8000` e `a, b = [app, 8000]` continuam a ser reconhecidos.

## 4. Testes de regressão

Nova classe `Ronda4Revisao9` em `tests/test_sqli_qa.py`:

- `test_f1_lista_com_app_guardada_por_nome`
- `test_f1_tuplo_com_app_guardada_por_nome`
- `test_f1_atribuicao_de_tuplo_a_nome`
- `test_f1_fabrica_que_devolve_app_em_lista`
- `test_controlo_a_desestruturacao_com_wrapper_de_funcao`
- `test_controlo_b_desestruturacao_legitima_continua_seguida`

Os quatro primeiros exigem `None` na afirmação e na negação. O Controlo A exige `None`/`None`; o Controlo B exige `True`/`False`.

RED observado na versão vulnerável (HEAD, antes do patch):

```text
4 failed, 2 passed, 171 deselected
FAILED ... test_f1_atribuicao_de_tuplo_a_nome
FAILED ... test_f1_fabrica_que_devolve_app_em_lista
FAILED ... test_f1_lista_com_app_guardada_por_nome
FAILED ... test_f1_tuplo_com_app_guardada_por_nome
```

GREEN depois do patch:

```text
6 passed, 171 deselected
```

## 5. Matriz de recall/soundness

Comando:

```bash
python3 experiments/sqli-2026-10-16/recall/matriz.py /tmp/opencode/ver2/r4k/agent/sqli_qa.py
```

Resultado:

```text
ref r4k : natural True 60/67, negação False 61/67; falsas conclusões 0
actual  : natural True 60/67, negação False 61/67; falsas conclusões 0
```

As 67 linhas naturais foram comparadas coluna a coluna entre r4k e a versão corrigida: 0 divergências. A secção soundness mantém 0 falsas conclusões.

## 6. Bateria de mutações

Comando (4 fatias em paralelo, 352 mutações):

```bash
python3 experiments/sqli-2026-10-16/corre_mut.py 0-87    # etc.
```

Resultado: **352/352 MORTA**, 0 VIVA, 0 ERRO, 0 TIMEOUT. Âncoras: 352 mutações, 0 âncoras partidas. A mutação 351 (`R4k: desestruturação da app conta como guardada`) continua morta.

74 mutantes foram mortos por testes de tempo/custo na corrida paralela. Foram reconfirmados sem esses testes: 58 continuam MORTA por testes semânticos (incluindo a 323, que precisou de não excluir `tuplo`); 16 são mutações de custo e só podem ser mortas pelos testes de custo, o que é o comportamento esperado. Nenhuma VIVA inexplicada.

## 7. Suite completa

Comando:

```bash
python3 -m pytest -q -p no:cacheprovider
```

Resultado:

```text
7690 passed, 31 skipped, 3471 subtests passed in 515.77s (0:08:35)
```

O valor anterior era 7684 passed + 31 skipped; os 6 testes novos explicam a diferença. Os dois testes de tempo conhecidos passaram nesta corrida. Continuam frágeis sob `powersave` e não foram alterados.

## 8. Revisão adversarial

Matriz de formas de atribuição, com wrapper de função e um único fluxo vulnerável:

| Forma | Resultado |
|---|---|
| `xs = [app]`, `xs[0]`, `xs.pop()`, `xs[-1]` | `None`/`None` |
| `xs = (app,)`, `w = app, 8000` | `None`/`None` |
| `xs = [[app]]`, `xs[0][0]` | `None`/`None` |
| `(xs,) = [app]`, `xs, = [app]` | `None`/`None` |
| `a, b = [app, 8000]`, `[a, b] = app, 8000` | `None`/`None` |
| `a = b = [app]`, `a: list = [app]` | `None`/`None` |
| `a, b, c = app, 8000` (mismatch) | `None`/`None` |
| `(a, b), c = (app, 8000), 9000` | `None`/`None` |
| `x, y = app, 8000` + wrapper de função ou classe | `None`/`None` |
| `x, y = app, 8000` sem wrapper | `True`/`False` (correto) |

Não foi encontrada forma de atribuição simples que continue a ser confundida com desestruturação. O patch apenas acrescenta mediação; não pode transformar um fluxo mediado em `vulneravel`. A matriz não perdeu recall e não ganhou falsas conclusões.

A segunda passagem independente foi tentada por subagente, mas foi interrompida por reinícios do servidor em duas tentativas. A verificação foi refeita como segunda passagem própria, com método diferente: execução diferencial entre `3bc0e5c` e a versão corrigida, matriz de 17 formas de atribuição, matriz de recall e reconfirmação semântica das mutações. Não houve desacordo.

## 9. Riscos residuais

- **F2 (`_builtin`/`f_globals`)**: `sys._getframe().f_globals["len"] = ...` continua a escapar a `introspecao`, `ligados_algures` e `atributos_escritos`. Ofuscação deliberada, fora do contrato de código natural; pré-existente.
- **F3 (`_app_entregue` com partial guardado)**: `miolo = functools.partial(SoNumeros); miolo(app)` não é mediado. Pré-existente.
- **F4 (custo do `_app_guardada`)**: a subida por cadeias de `IfExp` é O(n²); cerca de 1,1 s aos 56 KB, limitada pela profundidade do parser. Não é um DoS com o teto de 256 KiB.
- Os dois testes de tempo continuam dependentes do governor. Não foram alterados.
- O âmbito é estático; não foi feita análise do runtime que serve as apps.

## 10. Evidências e hashes

```text
base HEAD:agent/sqli_qa.py        e17eee716f386912e8bdc5b9f005584c86984f352c122f0c2d4c585768c172ab
base HEAD:tests/test_sqli_qa.py   8a7473a17cfc106b823bab87374b2c5a661884f5776da1fb83bb7aa8dfdfdf16
corrigido agent/sqli_qa.py        380f340ef5a76ab4b5676155e38ba7a6edf645c85b35f2ab32625f20b165ff12
corrigido tests/test_sqli_qa.py   5b89fbda8213b72cce3625c53ebc8e650a6b630050fe4f7e3f17e90b90f0667a
suite completa (log)              9c794f73443113516b24ccc1b1a0a1f2c3e091c26a6112eb4b550d290ccb262c
matriz (log)                      58e9233938b9c6d03f3701b8c81b5e9675686be07b69ebc57cecceaea3e48a13
mutações (log agregado)           b7fd0e7774e73c7e6e4846a784dd43e423ccc4d59789249badbf2d0c09731f60
```

Commits de referência: `d8c960a` (base do delta), `1056cb4` (r4j/r4k), `3bc0e5c` (r4k, regressão), `341e2f8` (perf, fora do delta), `1ae57a2` (HEAD/base desta correção).

## 11. Critérios de conclusão

1. Regressão reproduzida antes da correção: VERIFIED.
2. Causa raiz demonstrada: VERIFIED.
3. Quatro cenários F1 passam: VERIFIED.
4. Dois controlos preservados: VERIFIED (com a nota do Controlo B).
5. Matriz sem novas falsas conclusões: VERIFIED.
6. Mutações sem regressões inexplicadas: VERIFIED (352/352).
7. Revisão adversarial sem novos bloqueios: VERIFIED (segunda passagem própria; subagente interrompido).
8. Diff limitado ao âmbito: VERIFIED.
9. Documentação e hashes correspondem ao código testado: VERIFIED.

A ausência de findings nesta revisão não prova ausência de vulnerabilidades; o âmbito é o analisador e os casos exercitados.

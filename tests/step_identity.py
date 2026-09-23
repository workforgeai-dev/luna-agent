"""Identidade de um passo, para as métricas de repetição dos benchmarks.

DEFEITO QUE ISTO CORRIGE. A identidade era
`f"{tool}:{json.dumps(args, sort_keys=True)[:200]}"`. Com `sort_keys=True`,
`content` vem antes de `path`, e o truncamento aos 200 caracteres deitava fora
justamente o `path`: duas escritas de ficheiros diferentes, ou duas versões do
mesmo ficheiro que partilhassem o cabeçalho, ficavam com a mesma assinatura. No
trace do piloto M35 com SIGKILL isso deu 4 `passos_duplicados_escrita` para 2
repetições reais.

O que aqui se garante:

    mesma tool + argumentos completos idênticos  ->  mesma identidade
    qualquer diferença nos argumentos            ->  identidade diferente
    ordem das chaves do dicionário               ->  irrelevante
    tamanho do conteúdo                          ->  irrelevante

Nada é truncado: o discriminante é o SHA-256 da forma canónica dos argumentos
INTEIROS. Reescrever o mesmo conteúdo no mesmo ficheiro continua a contar como
repetição, que é o desperdício que a métrica existe para ver; conteúdo
diferente no mesmo caminho é uma operação diferente e não colide.
"""
from __future__ import annotations

import hashlib
import json

# Marcas de tipo para o que o JSON não distingue sozinho. Começam por NUL
# porque `args` vem sempre de JSON produzido pelo modelo e uma chave ou string
# com um byte nulo lá dentro não existe; se existisse, colidiria com a marca, e
# é por isso que a marca é visível aqui em vez de estar escondida num f-string.
_TUPLO = "\x00tuplo"
_CONJUNTO = "\x00conjunto"
_BYTES = "\x00bytes"
_OBJECTO = "\x00objecto:"


def _chave(k) -> str:
    """Chaves de dicionário como texto, porque `sort_keys` do `json` não
    consegue ordenar chaves de tipos misturados. O tipo entra na chave para que
    `{1: x}` e `{"1": x}` não fiquem indistinguíveis."""
    return k if isinstance(k, str) else f"\x00{type(k).__name__}:{k}"


def _canonico(valor):
    """Forma canónica e estável de um valor de argumento.

    As sequências mantêm a ordem, porque a ordem de uma lista é significativa e
    não ruído a normalizar; os conjuntos, que não têm ordem nenhuma e cuja
    iteração depende do `PYTHONHASHSEED`, são ordenados pela própria forma
    canónica dos elementos, senão a identidade mudava de processo para
    processo. O que não tiver texto próprio rebenta em vez de produzir uma
    identidade que inclui um endereço de memória: um número errado em silêncio
    é pior do que um harness que falha alto.
    """
    if isinstance(valor, dict):
        return {_chave(k): _canonico(v) for k, v in valor.items()}
    if isinstance(valor, tuple):
        return [_TUPLO, [_canonico(v) for v in valor]]
    if isinstance(valor, list):
        return [_canonico(v) for v in valor]
    if isinstance(valor, (set, frozenset)):
        return [_CONJUNTO, sorted(json.dumps(_canonico(v), sort_keys=True,
                                             ensure_ascii=False) for v in valor)]
    if isinstance(valor, (bytes, bytearray)):
        return [_BYTES, bytes(valor).hex()]
    if valor is None or isinstance(valor, (str, bool, int, float)):
        return valor
    if type(valor).__str__ is object.__str__ and type(valor).__repr__ is object.__repr__:
        raise TypeError(
            f"identidade de passo indefinida para {type(valor).__module__}."
            f"{type(valor).__qualname__}: sem __str__ nem __repr__ próprios, o "
            f"texto seria o endereço de memória e a identidade mudava a cada "
            f"processo. Serializa o argumento antes de o pôr em Step.args.")
    return f"{_OBJECTO}{type(valor).__module__}.{type(valor).__qualname__}:{valor!s}"


def identidade(tool: str, args) -> str:
    """`tool:sha256(args canónicos)`. A tool fica em claro porque é o que se lê
    num relatório; o resto é o hash completo, sem truncamento."""
    canonico = json.dumps(_canonico(args), sort_keys=True, ensure_ascii=False,
                          separators=(",", ":"))
    return f"{tool}:{hashlib.sha256(canonico.encode('utf-8')).hexdigest()}"


def identidade_do_passo(passo) -> str:
    """Identidade de um `Step`: a tool e os argumentos, nunca o índice."""
    return identidade(passo.tool, passo.args)

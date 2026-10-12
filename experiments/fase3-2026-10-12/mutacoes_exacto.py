"""Mutações do item 2 da Fase 3 (contagem exacta com substantivo qualquer).
Corre sozinha: `python3 experiments/fase3-2026-10-12/mutacoes_exacto.py`."""
import sys

from mutacoes import E, main

ANTES = '    _CONTAGEM_EXACTA,\n    _SITIO_DE_ITENS,\n'
MUTACOES = [
    ('contagem exacta sem sítio de obrigação', E, ANTES, '    _SITIO_DE_ITENS,\n'),
    ('qualquer número é contagem exigida', E, '(?:exactamente|exatamente|exactly|precisamente|precisely)\\s+"\n',
     '(?:exactamente|exatamente|exactly|precisamente|precisely)?\\s*"\n'),
    ('sem numeral por extenso', E, 'r"(?:\\d+|" + "|".join(_NUMERAL_POR_EXTENSO) + r")\\s+[^\\W\\d_]"',
     'r"(?:\\d+)\\s+[^\\W\\d_]"'),
    ('contagem depois de literal conta', E, '            if not any(texto.rfind("; ", 0, m.start()) < i < m.start() for i in literais)]',
     '            ]'),
    ('literal noutra cláusula anula a contagem', E, 'texto.rfind("; ", 0, m.start()) < i < m.start()', '-1 < i < m.start()'),
    ('literal entre aspas anula a contagem', E, '    literais = [m.start() for m in _TEXTO_LITERAL[1].finditer(texto)]',
     '    literais = [m.start() for p in _TEXTO_LITERAL for m in p.finditer(texto)]'),
    ('contagem colada à fonte atribuída à fonte', E, '(_REGRA_ITENS_EXACTOS.search(clausula) or _contagem_exacta(clausula))',
     '_REGRA_ITENS_EXACTOS.search(clausula)'),
]

if __name__ == "__main__":
    sys.exit(main(MUTACOES, ["tests/test_contagem_exacta.py"]))

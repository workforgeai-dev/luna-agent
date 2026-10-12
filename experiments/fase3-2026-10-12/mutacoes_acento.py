"""Mutações do item 3 da Fase 3 (nome com 1.ª letra não ASCII).
Corre sozinha: `python3 experiments/fase3-2026-10-12/mutacoes_acento.py`."""
import sys

from mutacoes import E, main

MUTACOES = [
    ('entregável só com inicial ASCII', E, '    rf"\\b(\\w[\\w\\u0300', '    rf"\\b([A-Za-z0-9_][\\w\\u0300'),
    ('entregável sem combinantes', E, '    rf"\\b(\\w[\\w\\u0300-\\u036f.', '    rf"\\b(\\w[\\w.'),
    ('remoção só com inicial ASCII', E, '_NOME_REMOVIVEL = r"\\w[', '_NOME_REMOVIVEL = r"[A-Za-z0-9_]['),
    ('remoção sem combinantes', E, '_NOME_REMOVIVEL = r"\\w[\\w\\u0300-\\u036f.', '_NOME_REMOVIVEL = r"\\w[\\w.'),
    ('fonte só com inicial ASCII', E, '_CAMINHO_DE_FONTE = re.compile(r"\\w[', '_CAMINHO_DE_FONTE = re.compile(r"[A-Za-z0-9_]['),
    ('remoção só pelo nome exacto em bytes', "agent/validation.py",
     'presente = any(os.path.lexists(pai / unicodedata.normalize(f, base)) for f in ("NFC", "NFD"))',
     'presente = os.path.lexists(pai / base)'),
]

if __name__ == "__main__":
    sys.exit(main(MUTACOES, ["tests/test_nome_acentuado.py"]))

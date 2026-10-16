"""Mutações da regra de verificação do executor (2026-10-16). Corre sozinha:
`python3 experiments/confirm-2026-10-16/mutacoes.py`."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fase3-2026-10-12"))
from mutacoes import main  # noqa: E402

P, T = "agent/planner.py", "agent/tools.py"
MUTACOES = [
    ("prompt: regra retirada", P,
     open(Path(__file__).resolve().parents[2] / P, encoding="utf-8").read().split(
         '    "com `localhost` o passo passa a pedir confirmação externa sem necessidade.\\n"\n', 1)[1]
     .split('    "O teu diretório de trabalho atual', 1)[0], ""),
    ("prompt: sem «só para confirmar»", P,
     '"confirmação: não o faças só para confirmar uma alteração já feita.\\n"',
     '"confirmação.\\n"'),
    ("policy: python <ficheiro> deixa de ser PRIVILEGED", T,
     "r'(?:python3?(?!\\s+-m\\s+(py_compile|pytest))|pypy3?|",
     "r'(?:python3?(?!\\s+(?:-m\\s+(?:py_compile|pytest)|\\S+\\.py))|pypy3?|"),
    ("policy: py_compile volta a contar como interpretador", T,
     "r'(?:python3?(?!\\s+-m\\s+(py_compile|pytest))|pypy3?|",
     "r'(?:python3?(?!\\s+-m\\s+(pytest))|pypy3?|"),
]
TESTES = ["tests/test_confirmacao_verificacao.py"]

if __name__ == "__main__":
    sys.exit(main(MUTACOES, TESTES))

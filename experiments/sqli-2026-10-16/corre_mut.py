"""Corre um subconjunto da bateria `mutacoes.py` por índices e regista o teste que
mata cada mutante (para separar mortes por tempo das mortes pela guarda).

Uso: `python3 experiments/sqli-2026-10-16/corre_mut.py 0-49 [60 61 …]` (sem
argumentos: só valida as âncoras). ERRO (âncora partida) e TIMEOUT contam como
NÃO mortas: saída 1 se houver alguma VIVA/ERRO/TIMEOUT."""
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

AQUI = Path(__file__).resolve().parent
RAIZ = AQUI.parents[1]
_spec = __import__("importlib.util").util.spec_from_file_location("mutacoes_sqli", AQUI / "mutacoes.py")
_m = __import__("importlib.util").util.module_from_spec(_spec)
_spec.loader.exec_module(_m)
MUTACOES, TESTES = _m.MUTACOES, _m.TESTES

LIMITE = 300


def trocas(m):
    nome, ficheiro, antes, depois = m
    return antes if isinstance(antes, list) else [(ficheiro, antes, depois)]


def ancoras() -> list:
    erros = []
    for i, m in enumerate(MUTACOES):
        for f, a, _ in trocas(m):
            n = (RAIZ / f).read_text().count(a)
            if n != 1:
                erros.append((i, m[0], n))
    return erros


def indices(args) -> list:
    out = []
    for a in args:
        x, _, y = a.partition("-")
        out += range(int(x), int(y) + 1) if y else [int(x)]
    return out


def main(args) -> int:
    erros = ancoras()
    for i, nome, n in erros:
        print(f"ERRO   {i:3d} {nome}: âncora encontrada {n}x")
    if not args:
        print(f"{len(MUTACOES)} mutações, {len(erros)} âncoras partidas")
        return 1 if erros else 0
    falhas = 0
    alvo = indices(args)
    for i in alvo:
        nome = MUTACOES[i][0]
        if any(e[0] == i for e in erros):
            falhas += 1
            continue
        with tempfile.TemporaryDirectory() as tmp:
            dst = Path(tmp)
            for d in ("agent", "tests"):
                shutil.copytree(RAIZ / d, dst / d, ignore=shutil.ignore_patterns("__pycache__", "luna-*"))
            for f in ("pytest.ini", "conftest.py"):
                if (RAIZ / f).exists():
                    shutil.copy(RAIZ / f, dst / f)
            for f, a, d in trocas(MUTACOES[i]):
                p = dst / f
                p.write_text(p.read_text().replace(a, d))
            try:
                r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-x", "-rf", "-p", "no:cacheprovider", *TESTES],
                                   cwd=dst, capture_output=True, text=True, timeout=LIMITE)
            except subprocess.TimeoutExpired:
                print(f"TIMEOUT {i:3d} {nome} ({LIMITE}s)", flush=True)
                falhas += 1
                continue
            if r.returncode == 0:
                print(f"VIVA   {i:3d} {nome}", flush=True)
                falhas += 1
            elif r.returncode == 1:
                quem = next((x for x in r.stdout.splitlines() if re.match(r"(SUB)?FAILED", x)), "?")
                print(f"MORTA  {i:3d} {nome}  <- {quem[:170]}", flush=True)
            else:                                  # erro de colecção/infra: não é morte pela guarda
                print(f"ERRO   {i:3d} {nome}: pytest rc={r.returncode} {r.stdout[-200:]!r}", flush=True)
                falhas += 1
    print(f"lista {len(alvo)} de {len(MUTACOES)}; não-mortas: {falhas}")
    return 1 if falhas else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

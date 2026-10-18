"""semantica.py I...: aplica cada mutação a uma cópia do worktree e corre os testes SQLi SEM os de tempo."""
import importlib.util, shutil, subprocess, sys, tempfile
from pathlib import Path
WT = Path("/tmp/luna-r4/wt")
spec = importlib.util.spec_from_file_location("mutacoes_sqli", WT / "experiments/sqli-2026-10-16/mutacoes.py")
m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
SEM_TEMPO = "not (custo or quadratico or lineares or tecto or tuplo or profundidade or espacos or literal_grande)"
for i in map(int, sys.argv[1:]):
    with tempfile.TemporaryDirectory(prefix="semantica-") as d:
        dst = Path(d)
        for x in ("agent", "tests"):
            shutil.copytree(WT / x, dst / x, ignore=shutil.ignore_patterns("__pycache__", "luna-*"))
        n, f, a, b = m.MUTACOES[i]
        for ff, aa, bb in (a if isinstance(a, list) else [(f, a, b)]):
            p = dst / ff; s = p.read_text(); assert s.count(aa) == 1; p.write_text(s.replace(aa, bb))
        r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-x", "-rf", "-k", SEM_TEMPO, "tests/test_sqli_qa.py"],
                           cwd=dst, capture_output=True, text=True, timeout=300)
        falha = next((l for l in r.stdout.splitlines() if l.startswith(("FAILED", "SUBFAILED"))), "")
        print(f"{'MORTA' if r.returncode == 1 else 'VIVA' if r.returncode == 0 else 'ERRO'} {i:4d} {n}  <- {falha[:160]}")

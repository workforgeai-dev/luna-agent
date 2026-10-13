"""Benchmark do custo de processar `task.request` (Fase 1, 2026-10-13).

Corre o runtime REAL com modelo scriptado (um write_file + fim) sobre pedidos
patológicos de vários tamanhos, cada corrida num subprocesso com tecto de tempo
e de memória medida (ru_maxrss do filho). Não é teste: imprime uma tabela e
grava JSON. Uso:
  python experiments/recursos-2026-10-13/bench_pedido.py [--tamanhos 1000,2000,4000] [--so padrao,...]
  python experiments/recursos-2026-10-13/bench_pedido.py --perfil padrao tamanho
"""
import argparse
import json
import os
import resource
import subprocess
import sys
import time
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]

PADROES = {
    "X.": "X.", "É.": "É.", "é.": "é.", "a..": "a..", "a/": "a/", "a-": "a-",
    "../": "../", "a": "a", "a_": "a_", "palavras": "abc ", "nomes": "a.md ", "nomes_e": "a.txt e ",
    "citacoes": '"a b.txt" ', "aspas": '"', "guillemets": "«", "pontos": ".", "barras": "/",
    "backslash": "\\", "til": "~", "digitos": "1", "hifens": "-", "exatamente": "exatamente 3 frutos ",
    "nao": "não ", "fontes": "a partir de /a.log ", "virgulas": "a.md, ", "frases": "cria a.md. ",
    "X.md.": "X.md.", "remove": "apaga a.txt ", "kernel": "versão do kernel ", "unicode_mix": "Ü-ç.",
    "espacos": " ", "linhas": "a\n", "aspas_curvas": "“a.txt” ",
}


def pedido(padrao: str, n: int) -> str:
    unidade = PADROES[padrao]
    return "cria " + (unidade * (n // len(unidade) + 1))[:n] + " b.txt com o texto olá"


def _filho(padrao: str, n: int) -> None:
    sys.path.insert(0, str(RAIZ / "tests"))
    sys.path.insert(0, str(RAIZ))
    os.environ.update(AI_MEMORY="0", AI_DOCUMENTS="0", AI_RAG="0")
    import tempfile
    import agent.runtime as rt_mod
    from agent.config import AgentConfig
    from agent.contracts import Task
    from agent.runtime import AgentRuntime
    with tempfile.TemporaryDirectory() as tmp:
        wd = Path(tmp) / "wd"
        wd.mkdir()
        cfg = AgentConfig(state_root=Path(tmp) / "state")
        cfg.mcp_enabled = False
        cfg.rag_enabled = False
        cfg = cfg.ensure()
        seq = [{"thought": "w", "tool": "write_file", "args": {"path": "b.txt", "content": "olá\n"}},
               {"done": True, "result": "Feito."}]
        rt_mod.make_plan = lambda llm, request, context: ["passo"]
        rt_mod.next_action = lambda *a, **k: seq.pop(0) if seq else {"done": True, "result": "fim"}
        rt = AgentRuntime(cfg, lambda step, decision: True)
        rt.progress = lambda *a, **k: None
        t0 = time.perf_counter()
        t = rt.run(Task(request=pedido(padrao, n), working_directory=str(wd)))
        dt = time.perf_counter() - t0
    print(json.dumps({"s": round(dt, 3), "estado": t.status.value,
                      "erro": (t.errors or [""])[-1][:120]}))


def medir(padrao: str, n: int, tecto: float) -> dict:
    t0 = time.perf_counter()
    try:
        p = subprocess.run([sys.executable, __file__, "--filho", padrao, str(n)], capture_output=True,
                           text=True, timeout=tecto)
        ru = resource.getrusage(resource.RUSAGE_CHILDREN)
        linha = (p.stdout.strip().splitlines() or ["{}"])[-1]
        try:
            r = json.loads(linha)
        except json.JSONDecodeError:
            r = {"erro": (p.stderr.strip().splitlines() or ["?"])[-1][:160]}
        r["rss_mb_max_filhos"] = round(ru.ru_maxrss / 1024, 1)
    except subprocess.TimeoutExpired:
        r = {"s": None, "estado": f"TIMEOUT>{tecto}s"}
    r["parede"] = round(time.perf_counter() - t0, 2)
    return r


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--filho", nargs=2)
    ap.add_argument("--perfil", nargs=2)
    ap.add_argument("--tamanhos", default="1000,2000,4000,8000")
    ap.add_argument("--so", default="")
    ap.add_argument("--tecto", type=float, default=60)
    ap.add_argument("--json", default="")
    a = ap.parse_args()
    if a.filho:
        return _filho(a.filho[0], int(a.filho[1]))
    if a.perfil:
        import cProfile
        import pstats
        cProfile.runctx("_filho(p, n)", globals(), {"p": a.perfil[0], "n": int(a.perfil[1])}, "/tmp/perfil.out")
        pstats.Stats("/tmp/perfil.out").sort_stats("tottime").print_stats(15)
        return
    tamanhos = [int(x) for x in a.tamanhos.split(",")]
    padroes = [p for p in PADROES if not a.so or p in a.so.split(",")]
    res = {}
    print(f"{'padrão':14}" + "".join(f"{n:>12}" for n in tamanhos))
    for p in padroes:
        res[p] = {}
        linha = f"{p!r:14}"
        for n in tamanhos:
            r = medir(p, n, a.tecto)
            res[p][n] = r
            linha += f"{(str(r.get('s')) + ' ' + str(r.get('estado', '?'))[:4]):>12}"
            if r.get("s") is None:
                break
        print(linha, flush=True)
    if a.json:
        Path(a.json).write_text(json.dumps(res, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main()

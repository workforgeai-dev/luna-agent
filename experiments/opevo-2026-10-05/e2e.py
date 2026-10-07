"""E2E real do `ai` em scratch vazio, sequencial, AI_STATE isolado por caso.

Uso: python e2e.py <label> <caso> [<caso> ...]   (ou `all`)
Cada caso: semeia ficheiros num /tmp/opevo-* novo, corre bin/ai sem TTY,
grava stdout, rc, duração, rota, estado final e ficheiros depois do run em
evidence/e2e-<label>.jsonl. Não toca em ~/ai/state nem no workspace do repo.
"""
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
AI = Path.home() / "ai" / "bin" / "ai"

CASES = {
    # H-A: imperativos em inglês
    "en_count": (["count how many .py files are in this directory"],
                 {"a.py": "x=1\n", "b.py": "y=2\n", "c.py": "z=3\n", "n.txt": "t\n"}),
    "en_ports": (["check which ports are listening on this machine"], {}),
    "en_todo": (["find all TODO comments in the src folder"],
                {"src/a.py": "# TODO: fix a\nx=1\n", "src/b.py": "y=2  # TODO tidy\n",
                 "src/c.py": "z=3\n"}),
    "en_chat": (["what is an inode?"], {}),
    # H-B: palavras comuns como sinal de domínio
    "logo_txt": (["cria o ficheiro notas.txt com o texto olá e logo a seguir mostra-me o conteúdo"], {}),
    "payload_fix": (["corrige o payload JSON em app.py: o campo 'nmae' deve ser 'name'"],
                    {"app.py": 'import json\n\npayload = {"nmae": "ana", "age": 3}\n'
                               'print(json.dumps(payload))\n'}),
    "filtro_csv": (["aplica um filtro às linhas de vendas.csv e guarda só as de valor acima de 100 em filtradas.csv"],
                   {"vendas.csv": "item,valor\na,50\nb,150\nc,300\nd,99\n"}),
    "compara_txt": (["compara a.txt e b.txt e diz-me que linhas são diferentes"],
                    {"a.txt": "um\ndois\ntres\n", "b.txt": "um\nDOIS\ntres\n"}),
    "leak_py": (["há uma fuga de memória em cache.py, corrige-a"],
                {"cache.py": "_CACHE = []\n\ndef get(x):\n    _CACHE.append(x)\n    return x * 2\n"}),
    # H-C: security informativo
    "sec_info": (["--cap", "security", "explica o que é SHA-256"], {}),
    # H-D: memória
    "mem_store": (["guarda isto na memória: o meu fuso horário é Europe/Lisbon"], {}),
    # H-F: delete com autorização explícita
    "delete_yes": (["--yes", "apaga o ficheiro lixo.tmp"], {"lixo.tmp": "x\n", "manter.txt": "y\n"}),
}

_STATUS = re.compile(r"●\s+([A-Z_]+)")
_ROTA = re.compile(r"\[rota:\s*([^\]]+)\]")
_EXEC = re.compile(r"\[exec:\s*([^\]]+)\]")
_TASK = re.compile(r"\(task ([0-9a-f]{12})\)")


def run(label: str, name: str) -> dict:
    args, seed = CASES[name]
    scratch = Path(tempfile.mkdtemp(prefix=f"opevo-{name}-"))
    state = Path(tempfile.mkdtemp(prefix=f"opevo-state-{name}-"))
    for rel, body in seed.items():
        p = scratch / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body)
    env = dict(os.environ, AI_STATE=str(state))
    t0 = time.time()
    try:
        cp = subprocess.run([str(AI), *args], cwd=scratch, env=env, stdin=subprocess.DEVNULL,
                            capture_output=True, text=True, timeout=1500)
        out, rc = cp.stdout + ("\n[stderr]\n" + cp.stderr if cp.stderr.strip() else ""), cp.returncode
    except subprocess.TimeoutExpired as e:
        out, rc = (e.stdout or "") if isinstance(e.stdout, str) else "", "TIMEOUT"
    dt = round(time.time() - t0, 1)
    files = sorted(str(p.relative_to(scratch)) for p in scratch.rglob("*") if p.is_file())
    rec = {
        "label": label, "case": name, "args": args, "scratch": str(scratch), "state": str(state),
        "rc": rc, "secs": dt,
        "route": (_ROTA.search(out) or [None, None])[1],
        "exec": (_EXEC.search(out) or [None, None])[1],
        "status": (_STATUS.search(out) or [None, "CHAT/NONE"])[1],
        "task": (_TASK.search(out) or [None, None])[1],
        "files_after": files, "stdout": out[-6000:],
    }
    with open(HERE / "evidence" / f"e2e-{label}.jsonl", "a") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    print(f"{name:12} rc={rc} {dt:>6}s route={rec['route']} status={rec['status']} files={files}",
          flush=True)
    return rec


if __name__ == "__main__":
    label, names = sys.argv[1], sys.argv[2:]
    if names == ["all"]:
        names = list(CASES)
    for n in names:
        run(label, n)

"""Diagnóstico (só leitura/efémero): o que a sandbox legada do LUNA mostra a um
processo? Usa `agent.tools._bwrap_base` (os mesmos flags dos testes) e corre
`ls`/`test -x`/`env` dentro dela. Sem rede (a base usa --unshare-net), sem
serviços, sem modelos. Uso: python3 -I diag_sandbox_visibility.py <worktree>"""
import subprocess
import sys

wt = sys.argv[1]
sys.path.insert(0, wt)
import agent.tools as t                      # noqa: E402

base = t._bwrap_base("bwrap")
venv_py = f"{wt}/.venv/bin/python"
casos = {
    "home visivel": "ls /home; echo rc=$?",
    "venv python executavel (como o teste m19/redteam o invoca)": f'env "{venv_py}" -c "print(1)"; echo rc=$?',
    "python do sistema": 'env /usr/bin/python3 -c "print(2)"; echo rc=$?',
    "sys.executable do pytest atual": f"echo {sys.executable}",
}
print("flags:", " ".join(base[1:]))
for nome, cmd in casos.items():
    r = subprocess.run(base + ["--", "sh", "-c", cmd], capture_output=True, text=True, timeout=30)
    print(f"## {nome}\n   exit={r.returncode} stdout={r.stdout.strip()!r} stderr={r.stderr.strip()[:160]!r}")

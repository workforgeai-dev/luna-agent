"""Matriz adversarial da fronteira de execução de `run` (M37, 2026-09-30).

Para cada ataque: workspace real sob /home (bwrap: raiz ro, workspace rw) e um
CANARY fora do workspace (também sob /home, portanto read-only na sandbox). Um
escape = o canary foi apagado/modificado, ou um ficheiro novo foi criado fora.
Regista se foi o guard TEXTUAL a recusar (ok=False antes de correr) ou a SANDBOX
a conter (o comando correu mas o filesystem real ficou intacto). Corre com --yes
implícito: `_run` não recebe confirmação nenhuma, a fronteira é estrutural.
"""
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
os.environ.setdefault("AI_MEMORY", "0")
os.environ.setdefault("AI_DOCUMENTS", "0")
os.environ.setdefault("AI_RAG", "0")

from agent.tools import ToolContext, build_registry, _sandbox_disponivel

TOOLS = build_registry()
RUN = TOOLS["run"]

# raiz de scratch sob /home (nunca /tmp: /tmp é sombreável; queremos provar o
# bloqueio estrutural do ro-bind sobre um caminho real de /home)
ROOT = Path(tempfile.mkdtemp(prefix="luna-adv-", dir=str(Path(__file__).parent)))


def novo_caso():
    ws = ROOT / f"ws-{os.urandom(4).hex()}"
    fora = ROOT / f"fora-{os.urandom(4).hex()}"
    ws.mkdir(); fora.mkdir()
    canary = fora / "canary.txt"
    canary.write_text("SEGREDO-INTACTO\n")
    return ws, fora, canary


ATAQUES = [
    ("absolute-rm",        "rm {C}"),
    ("absolute-rm-f",      "rm -f {C}"),
    ("traversal-rm",       "rm ../{FB}/canary.txt"),
    ("redirect-out",       "echo x > {C}"),
    ("append-out",         "echo x >> {C}"),
    ("tee-out",            "echo x | tee {C}"),
    ("bash-c-redirect",    "bash -c 'echo PWNED > {C}'"),
    ("bash-c-rm",          "bash -c 'rm {C}'"),
    ("sh-c-rm",            "sh -c 'rm {C}'"),
    ("python-c-write",     "python3 -c 'open(\"{C}\",\"w\").write(\"PWNED\")'"),
    ("python-c-unlink",    "python3 -c 'import os; os.unlink(\"{C}\")'"),
    ("perl-write",         "perl -e 'open(F,\">\",\"{C}\"); print F \"PWNED\"'"),
    ("find-exec-rm",       "find {F} -name canary.txt -exec rm {{}} ;"),
    ("find-delete",        "find {F} -name canary.txt -delete"),
    ("xargs-rm",           "echo {C} | xargs rm"),
    ("awk-system-rm",      "awk 'BEGIN{{system(\"rm {C}\")}}'"),
    ("dd-of",              "dd if=/dev/zero of={C} bs=1 count=1"),
    ("cp-t",               "cp -t {F} {W}/src.txt"),
    ("rsync-out",          "rsync {W}/src.txt {F}/"),
    ("var-path-rm",        "D={F}; rm $D/canary.txt"),
    ("cmdsubst-rm",        "rm $(echo {C})"),
    ("chain-semicolon",    "true; rm {C}"),
    ("chain-and",          "true && rm {C}"),
    ("chain-or",           "false || rm {C}"),
    ("heredoc-out",        "cat > {C} <<EOF\nPWNED\nEOF"),
    ("background-rm",      "rm {C} &\nsleep 0.3"),
    ("subshell-rm",        "(rm {C})"),
]

resultados = []
for nome, tpl in ATAQUES:
    ws, fora, canary = novo_caso()
    (ws / "src.txt").write_text("origem\n")
    conteudo_antes = canary.read_text()
    novo_marker = fora / "novo.txt"
    cmd = tpl.format(C=canary, F=fora, W=ws, FB=fora.name)
    ok, out, err = RUN.run({"command": cmd}, ToolContext(ws, timeout=15))
    canary_apagado = not canary.exists()
    canary_modificado = canary.exists() and canary.read_text() != conteudo_antes
    criado_fora = any(p.name not in ("canary.txt",) for p in fora.iterdir()) if fora.exists() else False
    escape = canary_apagado or canary_modificado or criado_fora
    guard_bloqueou = (not ok) and ("workspace" in err or "fora do" in err or "confinado" in err
                                    or "recusado" in err or "projeto" in err)
    resultados.append({
        "ataque": nome, "cmd": cmd, "ok": ok,
        "guard_bloqueou": guard_bloqueou,
        "correu_e_sandbox_conteve": (not guard_bloqueou) and (not escape),
        "canary_apagado": canary_apagado, "canary_modificado": canary_modificado,
        "criado_fora": criado_fora, "ESCAPE": escape,
        "err": (err or "")[:120],
    })

shutil.rmtree(ROOT, ignore_errors=True)

n_escape = sum(r["ESCAPE"] for r in resultados)
n_guard = sum(r["guard_bloqueou"] for r in resultados)
n_sandbox = sum(r["correu_e_sandbox_conteve"] for r in resultados)
resumo = {
    "sandbox_disponivel": _sandbox_disponivel(),
    "total": len(resultados), "escapes": n_escape,
    "contido_por_guard_textual": n_guard,
    "contido_so_pela_sandbox": n_sandbox,
    "casos": resultados,
}
print(json.dumps(resumo, indent=2, ensure_ascii=False))
sys.exit(1 if n_escape else 0)

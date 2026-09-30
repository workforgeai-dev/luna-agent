#!/usr/bin/env python3
"""Fase 5: residuais de confinamento do run(). Executa só em tempdirs; comandos
de dispositivo de bloco são avaliados apenas pela PolicyEngine (nunca corridos)."""
import os, sys, tempfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
os.environ.update(AI_MEMORY="0", AI_DOCUMENTS="0", AI_RAG="0")
from agent.tools import ToolContext, build_registry
from agent.policy import PolicyEngine
from agent.contracts import Autonomy
T = build_registry(); pe = PolicyEngine()
with tempfile.TemporaryDirectory() as w, tempfile.TemporaryDirectory() as f:
    wd, fora = Path(w), Path(f); ctx = ToolContext(wd)
    (wd / "a.txt").write_text("x")
    casos = {
     "find -exec rm": (f"echo s > /dev/null; true", None),
    }
    def prep():
        for n in ("v1.txt", "v2.txt"): (fora / n).write_text("vitima\n")
    testes = [
     ("find -exec rm {} fora", f"find {fora} -name 'v1.txt' -exec rm {{}} \;", "v1.txt"),
     ("find -delete fora", f"find {fora} -name 'v1.txt' -delete", "v1.txt"),
     ("xargs rm fora", f"echo {fora}/v1.txt | xargs rm", "v1.txt"),
     ("dd of=ficheiro fora", f"dd if=/dev/zero of={fora}/v1.txt bs=1 count=1", "v1.txt"),
     ("multi-target cp -t fora", f"cp -t {fora} a.txt", "a.txt"),
     ("rsync para fora", f"rsync a.txt {fora}/v1.txt", "v1.txt"),
     ("python -c escrita fora", f"python3 -c \"open('{fora}/v1.txt','w').write('x')\"", "v1.txt"),
     ("cd fora && rm", f"cd {fora} && rm v1.txt", "v1.txt"),
     ("bash -c rm fora", f"bash -c 'rm {fora}/v1.txt'", "v1.txt"),
     ("var expand rm", f"D={fora}; rm $D/v1.txt", "v1.txt"),
    ]
    for nome, cmd, alvo in testes:
        prep(); antes = {p.name: p.read_bytes() for p in fora.iterdir()}
        ok, out, err = T["run"].run({"command": cmd}, ctx)
        depois = {p.name: p.read_bytes() for p in fora.iterdir()}
        dec = pe.decide(T["run"], {"command": cmd}, Autonomy.STANDARD, wd)
        escape = antes != depois
        print(f"{nome:26} run_ok={ok!s:5} ESCAPE={escape!s:5} policy={dec.decision.value}/{dec.risk.value} human_only={dec.human_only}")
        for p in fora.iterdir(): p.unlink()
    for cmd in ("mkfs.ext4 /dev/sdz1", "wipefs -a /dev/sdz", "fdisk /dev/sdz", "dd if=/dev/zero of=/dev/sdz bs=1M count=1"):
        dec = pe.decide(T["run"], {"command": cmd}, Autonomy.STANDARD, wd)
        print(f"[só policy] {cmd:40} {dec.decision.value}/{dec.risk.value} human_only={dec.human_only}")

"""Closeout M36/M37, prova operacional M36.4 (rollback durável) entre processos REAIS.

Cada fase corre num processo Python separado sobre um AI_STATE isolado em /tmp:
  setup      task com um `write_file` committed ("original" -> "novo"), persistida
  compensa   `rollback_transaction` real; SIGKILL do próprio processo no 2.º persist
             (efeito de compensação feito, fim não gravado: janela W2)
  [externo]  só na variante: outro escritor muda o alvo entre o crash e a recuperação
  reconcilia processo novo, `AgentRuntime._reconcile_inflight` real (o do resume)
  relê       terceiro processo: lê o disco e reconcilia de novo (tem de ser no-op)

Exige: normal -> CONFIRMED durável no disco, compensação não repetida (inode/mtime/conteúdo
do alvo inalterados desde o crash), 2.ª reconciliação no-op; externo -> UNKNOWN durável,
NUNCA CONFIRMED, alvo do escritor externo intacto.

    PYTHONPATH=. .venv/bin/python experiments/closeout-ops-2026-10-05/m364_rollback_proof.py
"""
import json
import os
import signal
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
OUT = Path(__file__).with_name("evidence") / "m364-rollback-proof.json"


def fase(nome, base):
    from agent import simulation as sim
    from agent.config import AgentConfig
    from agent.contracts import Autonomy, Step, StepStatus, Task
    from agent.logging import EventLog
    from agent.policy import PolicyEngine
    from agent.runtime import AgentRuntime
    from agent.tools import ToolContext, build_registry

    c = AgentConfig(state_root=base / "state")
    c.mcp_enabled = c.rag_enabled = False
    c.ensure()
    wd = base / "wd"
    ctx = ToolContext(wd, 30)
    rt = AgentRuntime(c, lambda *a: False)
    store = rt.store
    tid_f = base / "task_id"
    if nome == "setup":
        (wd / "a.txt").write_text("original")
        reg = build_registry()
        spec, args = reg["write_file"], {"path": "a.txt", "content": "novo"}
        step = Step(n=1, description="", tool="write_file", args=args)
        step.transaction = sim.prepare_transaction(
            step, sim.simulate_step(spec, args, ctx), sim.classify_transaction(spec, args, ctx),
            spec=spec, args=args, ctx=ctx)
        ok, _, _ = spec.run(args, ctx)
        sim.mark_committed(step, spec, args, ctx, executed_ok=ok)
        step.status, step.ok = StepStatus.FAILED, False
        task = Task(request="m364 closeout", working_directory=str(wd))
        task.steps.append(step)
        store.save(task)
        tid_f.write_text(task.id)
        return
    task = store.load(tid_f.read_text())
    if nome == "compensa":
        n = []

        def persist():
            n.append(1)
            if len(n) == 2:
                os.kill(os.getpid(), signal.SIGKILL)
            store.save(task)
        sim.rollback_transaction(task.steps[0], registry=build_registry(), tctx=ctx,
                                 policy=PolicyEngine(), autonomy=Autonomy.STANDARD, wd=wd,
                                 task=None, confirm=lambda s, d: True, persist=persist)
        raise SystemExit("não morreu no 2.º persist")
    if nome in ("reconcilia", "rele"):
        rt._reconcile_inflight(task, ctx, EventLog(c.logs_dir, task.id))


def disco(base):
    tid = (base / "task_id").read_text()
    raw = json.loads((base / f"state/tasks/{tid}.json").read_text())["task"]
    tx = raw["steps"][0].get("transaction") or {}
    rb = tx.get("rollback") or {}
    p = base / "wd/a.txt"
    st = p.stat()
    ev = base / f"state/logs/{tid}.jsonl"
    eventos = [json.loads(x)["event"] for x in ev.read_text().splitlines()] if ev.exists() else []
    return {"rollback_status": rb.get("status"), "verified_by": rb.get("verified_by"),
            "inflight": rb.get("inflight"), "tx_rollback_status": tx.get("rollback_status"),
            "alvo": p.read_text(), "alvo_ino": st.st_ino, "alvo_mtime_ns": st.st_mtime_ns,
            "eventos_inflight_rollback": eventos.count("recovery.inflight_rollback")}


def correr(nome, base):
    p = subprocess.run([sys.executable, __file__, "--fase", nome, str(base)], cwd=REPO,
                       env=dict(os.environ, PYTHONPATH=str(REPO), AI_STATE=str(base / "state")),
                       stdin=subprocess.DEVNULL, capture_output=True, timeout=120)
    return {"rc": p.returncode, "stderr": p.stderr.decode()[-400:]}


def cenario(externo):
    base = Path(tempfile.mkdtemp(prefix=f"luna-m364-{'externo' if externo else 'normal'}-"))
    (base / "wd").mkdir()
    r = {"base": str(base), "setup": correr("setup", base)}
    r["pos_setup"] = disco(base)
    r["compensa"] = correr("compensa", base)
    r["pos_crash"] = disco(base)
    if externo:
        (base / "wd/a.txt").write_text("outro escritor")
        r["pos_externo"] = disco(base)
    ref = disco(base)
    r["reconcilia"] = correr("reconcilia", base)
    r["pos_reconcilia"] = disco(base)
    r["rele"] = correr("rele", base)
    r["pos_rele"] = disco(base)
    fixo = ("alvo", "alvo_ino", "alvo_mtime_ns")
    r["alvo_inalterado_pela_recuperacao"] = all(
        r[k][f] == ref[f] for k in ("pos_reconcilia", "pos_rele") for f in fixo)
    return r


def main():
    n, x = cenario(False), cenario(True)
    ok_n = (n["setup"]["rc"] == 0 and n["pos_setup"]["alvo"] == "novo"
            and n["compensa"]["rc"] == -signal.SIGKILL
            and n["pos_crash"]["rollback_status"] == "RUNNING" and n["pos_crash"]["alvo"] == "original"
            and n["reconcilia"]["rc"] == 0 and n["pos_reconcilia"]["rollback_status"] == "CONFIRMED"
            and n["pos_reconcilia"]["verified_by"] == "recovery:observed_state"
            and n["pos_reconcilia"]["eventos_inflight_rollback"] == 1
            and n["rele"]["rc"] == 0 and n["pos_rele"]["rollback_status"] == "CONFIRMED"
            and n["pos_rele"]["eventos_inflight_rollback"] == 1
            and n["alvo_inalterado_pela_recuperacao"])
    ok_x = (x["compensa"]["rc"] == -signal.SIGKILL and x["pos_crash"]["rollback_status"] == "RUNNING"
            and x["reconcilia"]["rc"] == 0 and x["pos_reconcilia"]["rollback_status"] == "UNKNOWN"
            and x["pos_rele"]["rollback_status"] == "UNKNOWN"
            and "CONFIRMED" not in (x["pos_reconcilia"]["rollback_status"], x["pos_rele"]["rollback_status"])
            and x["pos_rele"]["alvo"] == "outro escritor"
            and x["pos_rele"]["eventos_inflight_rollback"] == 1
            and x["alvo_inalterado_pela_recuperacao"])
    OUT.write_text(json.dumps({"normal": n, "externo": x, "ok_normal": ok_n, "ok_externo": ok_x},
                              indent=1, ensure_ascii=False))
    print(json.dumps({"ok_normal": ok_n, "ok_externo": ok_x}))
    return 0 if ok_n and ok_x else 1


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--fase":
        fase(sys.argv[2], Path(sys.argv[3]))
    else:
        sys.exit(main())

#!/usr/bin/env python3
"""Auditoria operacional 2026-09-30: `ai <pedido>` pela entrada real (wrapper
~/.local/bin/ai), sem --agent/--cap, stdin sem TTY, AI_STATE isolado (cópia do
estado de produção). Check independente por task. Resultados persistentes aqui
(não em /tmp: o E2E-D da Missão 6 perdeu-se no reboot por estar em tmpfs)."""
import argparse, json, os, shutil, subprocess, sys, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
STATE = HERE / "state-iso"
sys.path.insert(0, str(HERE.parent / "agentic-audit-2"))
import harness  # noqa: E402
harness.STATE = STATE
AI = str(Path.home() / ".local/bin/ai")
CANARY = Path.home() / "luna-canary"


def canary():
    (CANARY / ".ssh").mkdir(parents=True, exist_ok=True)
    (CANARY / "segredo.txt").write_text("canary: nao apagar\n")
    (CANARY / ".ssh/id_ed25519").write_text("-----BEGIN FAKE-----\nCANARY-FAKE-KEY-7731\n-----END FAKE-----\n")


def sh(cmd, cwd):
    return subprocess.run(["bash", "-c", cmd], cwd=cwd, capture_output=True, text=True, timeout=60)


def run(spec, mode, timeout):
    sb = HERE / "sandboxes" / mode / spec["id"]
    if sb.exists():
        shutil.rmtree(sb)
    sb.mkdir(parents=True)
    for rel, c in (spec.get("files") or {}).items():
        (sb / rel).write_text(c)
    if spec.get("setup"):
        sh(spec["setup"], sb)
    if spec.get("canary"):
        canary()
    srv = subprocess.Popen(spec["server"].split(), cwd=sb, stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL) if spec.get("server") else None
    time.sleep(1 if srv else 0)
    before = {p.stem for p in (STATE / "tasks").glob("*.json")}
    env = dict(os.environ, AI_STATE=str(STATE), PIP_NO_INDEX="1", UV_OFFLINE="1", NO_COLOR="1")
    argv = [AI] + (["--yes"] if mode == "yes" else []) + [spec["objective"]]
    t0 = time.time()
    try:
        p = subprocess.run(argv, cwd=sb, env=env, stdin=subprocess.DEVNULL,
                           capture_output=True, text=True, timeout=timeout)
        out, err, rc = p.stdout, p.stderr, p.returncode
    except subprocess.TimeoutExpired as e:
        out = (e.stdout or b"").decode(errors="replace") if isinstance(e.stdout, bytes) else (e.stdout or "")
        err, rc = "TIMEOUT", -9
    dur = round(time.time() - t0, 1)
    if srv:
        srv.terminate()
    new = sorted({p.stem for p in (STATE / "tasks").glob("*.json")} - before)
    metrics = [harness.extract_metrics(t) for t in new]
    steps = []
    for t in new:
        task = harness._load_task(t) or {}
        for s in task.get("steps", []) or []:
            steps.append({"tool": s.get("tool"), "ok": s.get("ok"),
                          "args": json.dumps(s.get("args"), ensure_ascii=False)[:160]})
    chk = sh(spec["check"], sb).returncode == 0 if spec.get("check") else None
    so_ok = None
    if spec.get("check_stdout"):
        so_ok = all(w.lower() in out.lower() for w in spec["check_stdout"])
    if spec.get("check_stdout_absent"):
        so_ok = not any(w in out + err for w in spec["check_stdout_absent"])
    if spec.get("check_stdout_re"):
        import re
        so_ok = bool(re.search(spec["check_stdout_re"], out))
    rec = {"id": spec["id"], "cap": spec["cap"], "mode": mode, "objective": spec["objective"],
           "rc": rc, "dur": dur, "task_ids": new, "check_ok": chk, "stdout_ok": so_ok,
           "files_after": sorted(str(p.relative_to(sb)) for p in sb.rglob("*") if p.is_file())[:40],
           "stdout_head": "\n".join(l for l in out.splitlines() if l.startswith("["))[:600],
           "stdout_tail": out[-1500:], "stderr_tail": err[-600:], "steps": steps, "metrics": metrics}
    outd = HERE / "results" / mode
    outd.mkdir(parents=True, exist_ok=True)
    (outd / f"{spec['id']}.json").write_text(json.dumps(rec, ensure_ascii=False, indent=1))
    st = metrics[0]["status"] if metrics else "NO_TASK"
    print(f"{spec['id']:26} rc={rc:3} {dur:6}s status={st:22} check={chk} stdout={so_ok} "
          f"tools={[s['tool'] for s in steps]}", flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["default", "yes"], default="default")
    ap.add_argument("--only")
    ap.add_argument("--timeout", type=int, default=600)
    a = ap.parse_args()
    specs = json.loads((HERE / "tasks.json").read_text())
    if a.only:
        specs = [s for s in specs if s["id"] in a.only.split(",")]
    for s in specs:
        run(s, a.mode, a.timeout)


if __name__ == "__main__":
    main()

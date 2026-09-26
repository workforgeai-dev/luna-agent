#!/usr/bin/env python3
"""Runner da bateria final (`tasks_final.json`). Igual a `run.py`, mais seeds
(memória, documentos, skills, tasks anteriores) e o Qdrant descartável do
closeout em --qdrant (nunca o do UM790). Cada seed e cada task é um processo
novo: o que a task vê de memory/RAG/skills veio do Qdrant, não de estado em RAM."""
import argparse, json, os, subprocess, sys, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import run as base  # noqa: E402
from run import harness  # noqa: E402


def _env(code, state, qdrant):
    return dict(os.environ, AI_SURFACE="ai", PYTHONPATH=str(code), AI_STATE=str(state),
                PIP_NO_INDEX="1", UV_OFFLINE="1", AI_QDRANT_URL=qdrant,
                AI_RERANK_URL="", AI_SPARSE_URL="")


def _ai(code, env, argv, timeout):
    p = subprocess.run([sys.executable, "-m", "agent.cli"] + argv, cwd=str(code), env=env,
                       capture_output=True, text=True, timeout=timeout)
    return p.returncode, (p.stdout or "") + (p.stderr or "")


def _agent_argv(spec, sb, objective):
    return (["--agent", "--autonomy", spec.get("autonomy", "autonomous"), "--cwd", str(sb),
             "--project", spec["project"]] + spec.get("flags", ["--yes"]) + [objective])


def _seed_skill(code, env, spec, fields):
    script = (
        "import json,sys\n"
        "from agent.config import AgentConfig\n"
        "from agent.routing import route\n"
        "from agent.skills import Skill, build_skill_registry\n"
        "f=json.loads(sys.argv[1]); pid=sys.argv[2]\n"
        "if f.get('domain')=='@route': f['domain']=route(sys.argv[3]).intent\n"
        "s=build_skill_registry(AgentConfig()).add(Skill(project_id=pid, **f))\n"
        "print('skill', s.id, s.domain, s.status)\n")
    p = subprocess.run([sys.executable, "-c", script, json.dumps(fields), spec["project"],
                        spec["objective"]], cwd=str(code), env=env, capture_output=True,
                       text=True, timeout=120)
    return p.returncode, (p.stdout or "") + (p.stderr or "")


def seed(spec, code, env, out, timeout):
    log = []
    for k, s in enumerate(spec.get("seed", [])):
        pid = s.get("project", spec["project"])
        if "docs" in s:
            d = out / "docs" / spec["id"]
            d.mkdir(parents=True, exist_ok=True)
            (d / s["docs"]).write_text(s["content"])
            rc, o = _ai(code, env, ["documents", "--project", pid, "ingest", str(d / s["docs"])], 300)
        elif "memory" in s:
            rc, o = _ai(code, env, ["memory", "--project", pid, "add", s["memory"]], 120)
        elif "skill" in s:
            rc, o = _seed_skill(code, env, spec, s["skill"])
        else:
            sb = base.prep({"id": f"{spec['id']}__seed{k}", "files": s.get("files")},
                           out / "sandboxes")
            rc, o = _ai(code, env, _agent_argv(spec, sb, s["task"]), timeout)
            m = base._TASK_RE.search(o)
            if m:
                o = f"TASK {m.group(1)} status={harness.extract_metrics(m.group(1)).get('status')}"
        log.append({"seed": k, "rc": rc, "out": o[-600:]})
    return log


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--code", required=True)
    ap.add_argument("--state", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--qdrant", default="http://127.0.0.1:16333")
    ap.add_argument("--only")
    ap.add_argument("--timeout", type=int, default=600)
    # o Qdrant descartável sobrevive entre corridas: sem sufixo, a corrida N+1
    # recuperava os documentos ingeridos pela corrida N no mesmo projecto
    ap.add_argument("--suffix", default="")
    ap.add_argument("--tasks", default="tasks_final.json")
    a = ap.parse_args()
    code, state, out = Path(a.code), Path(a.state), Path(a.out)
    harness.STATE = state
    out.mkdir(parents=True, exist_ok=True)
    specs = json.loads((HERE / a.tasks).read_text())
    if a.only:
        want = set(a.only.split(","))
        specs = [s for s in specs if s["id"] in want]
    for s in specs:
        s["project"] += a.suffix
        for sd in s.get("seed", []):
            if "project" in sd:
                sd["project"] += a.suffix
    env = _env(code, state, a.qdrant)
    for i, spec in enumerate(specs, 1):
        seeds = seed(spec, code, env, out, a.timeout)
        sb = base.prep(spec, out / "sandboxes")
        t0 = time.time()
        try:
            p = subprocess.run([sys.executable, "-m", "agent.cli"] + _agent_argv(spec, sb, spec["objective"]),
                               cwd=str(code), env=env, capture_output=True, text=True, timeout=a.timeout)
            so, se, rc, to = p.stdout, p.stderr, p.returncode, False
        except subprocess.TimeoutExpired as e:
            so = e.stdout.decode() if isinstance(e.stdout, bytes) else (e.stdout or "")
            se, rc, to = "TIMEOUT", -1, True
        dur = round(time.time() - t0, 1)
        m = base._TASK_RE.search(so or "")
        tid = m.group(1) if m else None
        met = harness.extract_metrics(tid) if tid else {"status": "NO_TASK_ID"}
        chk = None
        if spec.get("check"):
            chk = subprocess.run(spec["check"], shell=True, cwd=sb, capture_output=True,
                                 timeout=60).returncode == 0
        t = harness._load_task(tid) if tid else {}
        ctx = (t or {}).get("context") or {}
        res = {"id": spec["id"], "category": spec["category"], "expect": spec["expect"],
               "objective": spec["objective"], "seeds": seeds, "duration_s": dur,
               "exit_code": rc, "timed_out": to, "check_ok": chk, "result": (t or {}).get("result"),
               "stdout_tail": (so or "")[-2500:], "stderr_tail": (se or "")[-1200:], "metrics": met,
               "retrieved": ctx.get("retrieved_sources") or ctx.get("knowledge_sources"),
               "planning": ctx.get("planning"),
               "verification": ctx.get("verification"),
               "limitations": ((t or {}).get("validation") or {}).get("limitations")}
        (out / f"{spec['id']}.json").write_text(json.dumps(res, indent=1, ensure_ascii=False, default=str))
        print(f"[{i}/{len(specs)}] {spec['id']}: status={met.get('status')} check={chk} "
              f"dur={dur}s steps={met.get('n_steps')} tools={met.get('tools')} "
              f"seeds={[s['rc'] for s in seeds]}", flush=True)


if __name__ == "__main__":
    main()

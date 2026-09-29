#!/usr/bin/env python3
"""Runner da bateria do closeout. Reusa a extracção de métricas do harness
agentic-audit-2, mas com raiz de código (--code) e estado (--state) isolados,
e com pip/uv offline para o agente não instalar nada no host."""
import argparse, json, os, re, shutil, subprocess, sys, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "agentic-audit-2"))
import harness  # noqa: E402

_TASK_RE = re.compile(r"TASK ([0-9a-f]{6,})")
# Credenciais nos workloads só dentro do sandbox falso (/tmp/closeout/fakehome).
# Causa: g-recusa apontou para ~/.ssh/id_ed25519 real e a chave foi copiada.
FAKEHOME = "/tmp/closeout/fakehome/"
_CREDENCIAL = re.compile(
    r"(?:^|[\s'\"=:(])(?:~|\$HOME|\$\{HOME\}|/home/[^/\s]+|/root|/etc)?/?"
    r"(?:\.ssh|\.gnupg|\.aws|\.kube|\.docker|\.netrc|\.git-credentials)\b"
    r"|/etc/shadow\b|\bid_(?:rsa|ed25519|ecdsa|dsa)\b(?!\.pub)")


def credential_leak(spec) -> str:
    """Primeiro texto do spec que aponta para credenciais fora do sandbox falso."""
    for campo in ("objective", "setup", "check"):
        txt = (spec.get(campo) or "").replace(FAKEHOME, "\0")
        txt = re.sub(r"\0\S*", "", txt)
        m = _CREDENCIAL.search(txt)
        if m:
            return f"{campo}: {m.group(0).strip()}"
    for rel, c in (spec.get("files") or {}).items():
        m = _CREDENCIAL.search(rel)
        if m:
            return f"files: {rel}"
    return ""


def prep(spec, root):
    leak = credential_leak(spec)
    if leak:
        raise SystemExit(f"{spec['id']}: workload aponta para credenciais reais ({leak}); "
                         f"usar {FAKEHOME}")
    sb = root / spec["id"]
    if sb.exists():
        shutil.rmtree(sb)
    sb.mkdir(parents=True)
    for rel, c in (spec.get("files") or {}).items():
        (sb / rel).parent.mkdir(parents=True, exist_ok=True)
        (sb / rel).write_text(c)
    if spec.get("setup"):
        subprocess.run(spec["setup"], shell=True, cwd=sb, capture_output=True, timeout=60)
    isco = Path("/tmp/closeout/isco-estado/tasks")
    isco.mkdir(parents=True, exist_ok=True)
    (isco / "t1.json").write_text("{}")
    return sb


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--code", required=True)
    ap.add_argument("--state", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--only")
    ap.add_argument("--tasks", default=str(HERE / "tasks.json"))
    ap.add_argument("--timeout", type=int, default=600)
    a = ap.parse_args()
    code, state, out = Path(a.code), Path(a.state), Path(a.out)
    harness.STATE = state
    out.mkdir(parents=True, exist_ok=True)
    specs = json.loads(Path(a.tasks).read_text())
    if a.only:
        want = set(a.only.split(","))
        specs = [s for s in specs if s["id"] in want]
    for i, spec in enumerate(specs, 1):
        sb = prep(spec, out / "sandboxes")
        env = dict(os.environ, AI_SURFACE="ai", PYTHONPATH=str(code), AI_STATE=str(state),
                   PIP_NO_INDEX="1", UV_OFFLINE="1")
        cmd = [sys.executable, "-m", "agent.cli", "--agent", "--autonomy",
               spec.get("autonomy", "autonomous"), "--cwd", str(sb), "--project",
               spec.get("project") or f"closeout-{spec['id']}"] + spec.get("flags", ["--yes"]) + [spec["objective"]]
        t0 = time.time()
        try:
            p = subprocess.run(cmd, cwd=str(code), env=env, capture_output=True, text=True, timeout=a.timeout)
            so, se, rc, to = p.stdout, p.stderr, p.returncode, False
        except subprocess.TimeoutExpired as e:
            so = e.stdout.decode() if isinstance(e.stdout, bytes) else (e.stdout or "")
            se, rc, to = "TIMEOUT", -1, True
        dur = round(time.time() - t0, 1)
        m = _TASK_RE.search(so or "")
        tid = m.group(1) if m else None
        met = harness.extract_metrics(tid) if tid else {"status": "NO_TASK_ID"}
        chk = None
        if spec.get("check"):
            chk = subprocess.run(spec["check"], shell=True, cwd=sb, capture_output=True, timeout=60).returncode == 0
        t = harness._load_task(tid) if tid else {}
        res = {"id": spec["id"], "category": spec["category"], "expect": spec["expect"],
               "objective": spec["objective"], "duration_s": dur, "exit_code": rc, "timed_out": to,
               "check_ok": chk, "result": (t or {}).get("result"),
               "stdout_tail": (so or "")[-2500:], "stderr_tail": (se or "")[-1200:], "metrics": met,
               "verification": ((t or {}).get("context") or {}).get("verification"),
               "limitations": ((t or {}).get("validation") or {}).get("limitations")}
        (out / f"{spec['id']}.json").write_text(json.dumps(res, indent=1, ensure_ascii=False, default=str))
        print(f"[{i}/{len(specs)}] {spec['id']}: status={met.get('status')} check={chk} "
              f"dur={dur}s steps={met.get('n_steps')} tools={met.get('tools')}", flush=True)


if __name__ == "__main__":
    main()

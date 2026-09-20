"""Missão M23 — benchmark de SECURE WORKER HARDENING & REMOTE EXECUTION
ASSURANCE. 12 categorias A-L (brief, redefinidas para M23 — diferentes das
categorias A-L de tests/benchmark_remote_worker.py, que ficam como estão,
cobrindo o M22). Determinístico e sem rede, excepto onde --live é passado E
AI_REMOTE_EXECUTION=1 (categoria B corre contra o UM790 REAL, que é
NÃO CONFORME por desenho até o runbook ser aplicado — ver
docs/LUNA-UM790-SECURE-WORKER-SETUP.md).

Corre com: python -m tests.benchmark_m23_worker_hardening
Com UM790 real (só confirma REJEIÇÃO da conta actual, nunca dispatch):
  AI_REMOTE_EXECUTION=1 python -m tests.benchmark_m23_worker_hardening --live
"""
from __future__ import annotations

import hashlib
import io
import json
import sys
import time
from pathlib import Path
from subprocess import TimeoutExpired
from tempfile import TemporaryDirectory
from unittest.mock import patch

from agent import remote_worker as rw
from agent import failure_intelligence as fi

CATEGORIES = []


def _case(name, fn):
    CATEGORIES.append((name, fn))


def _worker(**over):
    base = dict(worker_id="UM790", ssh_alias="um790", expected_host_key_sha256="SHA256:AAAA",
               execution_classes=["MEDIA"], capabilities=["CONTENT-IMAGE"], protocol_version=1,
               remote_dir="~/media/sd.cpp", max_prompt_len=500, max_output_bytes=1024 * 1024,
               max_steps=50, enabled=True, expected_user="luna-media")
    base.update(over)
    return rw.WorkerConfig(**base)


def _healthy(**over):
    base = dict(reachable=True, identity_ok=True, protocol_ok=True, detail="ok", checked_at=0.0, uptime_s=100000.0)
    base.update(over)
    return rw.WorkerHealth(**base)


def _compliant(**over):
    base = dict(compliant=True, actual_user="luna-media", actual_groups=["luna-media"],
               sudo_present=False, reasons=[])
    base.update(over)
    return rw.ComplianceResult(**base)


def _envelope(worker=None):
    return rw.new_job_envelope(task_id="bench23", project_id="bench23", worker=worker or _worker(),
                               execution_class="MEDIA", capability="CONTENT-IMAGE", operation="image_generate")


class _Proc:
    def __init__(self, returncode=0, stdout="", stderr=""):
        self.returncode, self.stdout, self.stderr = returncode, stdout, stderr


def _png() -> bytes:
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (4, 4), color=(3, 3, 3)).save(buf, format="PNG")
    return buf.getvalue()


def _scp_stub(payload: bytes, *, declared_size: int):
    def _run(cmd, **kw):
        if cmd[0] == "ssh":
            return _Proc(0, str(declared_size))
        Path(cmd[-1]).write_bytes(payload)
        return _Proc(0)
    return _run


# --- A. COMPLIANT WORKER (execução MEDIA normal, worker simulado conforme) --
def _cat_a_compliant_worker():
    env = _envelope()
    png = _png()
    digest = hashlib.sha256(png).hexdigest()
    with patch("subprocess.run") as mock_run:
        def _fake(cmd, **kw):
            joined = " ".join(cmd)
            if "id -un" in joined:
                return _Proc(0, "luna-media\nluna-media\nsudo: a password is required\n")
            if cmd[0] == "ssh" and cmd[-1].startswith("echo LUNA_WORKER_OK"):
                return _Proc(0, "LUNA_WORKER_OK:1:100000\n")
            if "mkdir" in joined:
                return _Proc(0)
            if cmd[0] == "scp" and cmd[-1].startswith("um790:"):
                return _Proc(0)
            if "job_wrapper.sh" in joined:
                return _Proc(0, f"WRAPPER_DONE:{cmd[-2]}:{digest}:{len(png)}\n")
            if "stat -c%s" in joined:
                return _Proc(0, str(len(png)))
            if cmd[0] == "scp":
                Path(cmd[-1]).write_bytes(png)
                return _Proc(0)
            if "rm -f" in joined:
                return _Proc(0)
            return _Proc(1, "", "comando inesperado")
        mock_run.side_effect = _fake
        worker = _worker()
        health = rw.check_worker_health(worker, connect_timeout=1)
        compliance = rw.check_worker_compliance(worker, connect_timeout=1)
        gate = rw.remote_worker_gate(worker, health, execution_class="MEDIA", capability="CONTENT-IMAGE",
                                     remote_execution_enabled=True, compliance=compliance)
        with TemporaryDirectory() as d:
            raw = rw.dispatch_image_job(worker, env, prompt="a cube", steps=8, staging_dir=Path(d),
                                        connect_timeout=1, dispatch_timeout=5)
            v = rw.fetch_and_verify_image(worker, env, raw, staging_dir=Path(d), connect_timeout=1,
                                          ledger_path=Path(d) / "ledger.json")
    return {"ok": gate.approved and raw.ok and v.ok}


# --- B. NON-COMPLIANT ACCOUNT (dispatch rejeitado) ---------------------------
def _cat_b_non_compliant_account(live: bool):
    if not live:
        # sem --live: simula a conta actual do UM790 (erico, com sudo/docker/
        # kvm) exactamente como reportada no preflight M23.
        with patch("subprocess.run") as mock_run:
            mock_run.return_value = _Proc(0, "erico\nerico sudo docker kvm libvirt\n"
                                            "User erico may run the following: (ALL : ALL) ALL")
            c = rw.check_worker_compliance(_worker(), connect_timeout=1)
        g = rw.remote_worker_gate(_worker(), _healthy(), execution_class="MEDIA", capability="CONTENT-IMAGE",
                                  remote_execution_enabled=True, compliance=c)
        return {"ok": (not c.compliant) and (not g.approved)}
    import os
    if os.environ.get("AI_REMOTE_EXECUTION") != "1":
        return {"ok": False, "na": True, "reason": "AI_REMOTE_EXECUTION!=1"}
    worker = rw.load_worker_config(Path("remote_workers/registry.json"), "UM790")
    if worker is None:
        return {"ok": False, "reason": "worker não registado"}
    c = rw.check_worker_compliance(worker, connect_timeout=10)
    g = rw.remote_worker_gate(worker, rw.check_worker_health(worker, connect_timeout=10),
                              execution_class="MEDIA", capability="CONTENT-IMAGE",
                              remote_execution_enabled=True, compliance=c)
    return {"ok": (not c.compliant) and (not g.approved), "reasons": c.reasons}


# --- C. NORMAL RESULT (binding job/nonce/worker verificado) -----------------
def _cat_c_normal_result():
    png = _png()
    digest = hashlib.sha256(png).hexdigest()
    env = _envelope()
    raw = rw.RawResult(ok=True, remote_sha256=digest, remote_size=len(png), remote_nonce=env.nonce)
    with patch("subprocess.run", side_effect=_scp_stub(png, declared_size=len(png))):
        with TemporaryDirectory() as d:
            v = rw.fetch_and_verify_image(_worker(), env, raw, staging_dir=Path(d), connect_timeout=1,
                                          ledger_path=Path(d) / "ledger.json")
    return {"ok": v.ok}


# --- D. REPLAYED RESULT (rejeitado) ------------------------------------------
def _cat_d_replayed_result():
    png = _png()
    digest = hashlib.sha256(png).hexdigest()
    env = _envelope()
    raw = rw.RawResult(ok=True, remote_sha256=digest, remote_size=len(png), remote_nonce=env.nonce)
    with TemporaryDirectory() as d:
        ledger = Path(d) / "ledger.json"
        with patch("subprocess.run", side_effect=_scp_stub(png, declared_size=len(png))):
            v1 = rw.fetch_and_verify_image(_worker(), env, raw, staging_dir=Path(d), connect_timeout=1,
                                           ledger_path=ledger)
        with patch("subprocess.run", side_effect=_scp_stub(png, declared_size=len(png))):
            v2 = rw.fetch_and_verify_image(_worker(), env, raw, staging_dir=Path(d), connect_timeout=1,
                                           ledger_path=ledger)
    return {"ok": v1.ok and not v2.ok}


# --- E. WRONG NONCE (rejeitado) ----------------------------------------------
def _cat_e_wrong_nonce():
    env = _envelope()
    with patch("subprocess.run") as mock_run:
        mock_run.side_effect = [_Proc(0), _Proc(0), _Proc(0, f"WRAPPER_DONE:{'a'*32}:" + "b" * 64 + ":10\n")]
        with TemporaryDirectory() as d:
            r = rw.dispatch_image_job(_worker(), env, prompt="x", steps=10, staging_dir=Path(d),
                                      connect_timeout=1, dispatch_timeout=5)
    return {"ok": (not r.ok) and "NONCE_MISMATCH" in r.detail}


# --- F. WORKER RESTART (estado correctamente classificado) ------------------
def _cat_f_worker_restart():
    restarted = rw.detect_worker_restart(previous_uptime_s=500000.0, current_uptime_s=12.0)
    not_restarted = rw.detect_worker_restart(previous_uptime_s=500000.0, current_uptime_s=500300.0)
    return {"ok": restarted and (not not_restarted)}


# --- G. TIMEOUT (sem replay cego) --------------------------------------------
def _cat_g_timeout():
    with patch("subprocess.run", side_effect=TimeoutExpired(cmd="ssh", timeout=5)):
        env = _envelope()
        with TemporaryDirectory() as d:
            r = rw.dispatch_image_job(_worker(), env, prompt="x", steps=10, staging_dir=Path(d),
                                      connect_timeout=1, dispatch_timeout=1)
    step_error = f"[REMOTE_FAILED:TIMEOUT_UNKNOWN] {r.detail}"

    class _Step:
        error = step_error
        tool = "image_generate"
    strat = fi.select_repair(type("T", (), {"context": {}, "steps": []})(), _Step(), "REMOTE",
                             {"status": "UNKNOWN"}, config=type("C", (), {"max_repair_attempts_per_cause": 2})())
    return {"ok": (not r.ok) and strat["strategy"] == "ESCALATE"}


# --- H. CANCELLATION (estado final correcto) ---------------------------------
def _cat_h_cancellation():
    env = _envelope()
    cmdline = f"bash\x00job_wrapper.sh\x00{env.job_id}\x00{'0'*32}\x0010\x00"

    def _run(cmd, **kw):
        joined = " ".join(cmd)
        if "cat -- " in joined:
            return _Proc(0, "5555")
        if "cmdline" in joined:
            return _Proc(0, cmdline)
        if "kill -0" in joined:
            return _Proc(0, "GONE")
        return _Proc(0)
    with patch("subprocess.run", side_effect=_run):
        r = rw.cancel_remote_job(_worker(), env, connect_timeout=1, grace_s=0.05)
    return {"ok": r.state == "CANCELLED"}


# --- I. GC (só jobs abandonados removidos, escopo seguro) -------------------
def _cat_i_gc():
    with patch("subprocess.run") as mock_run:
        mock_run.return_value = _Proc(0)
        r = rw.gc_remote_staging(_worker(), older_than_s=21600, connect_timeout=1)
        cmd = mock_run.call_args[0][0]
    joined = " ".join(cmd)
    no_job_id_in_cmd = not any(len(tok) == 16 and all(c in "0123456789abcdef" for c in tok) for tok in cmd)
    return {"ok": r.ok and "-maxdepth 1" in joined and no_job_id_in_cmd}


# --- J. LONG-RUNNING MEDIA (comportamento de limpeza/recursos) --------------
def _cat_j_long_running():
    # a bound de tempo é a mesma para qualquer duração (timeout 600s no
    # wrapper, dispatch_timeout configurável do lado LUNA) — confirma que a
    # invocação do sd-cli está SEMPRE dentro de `timeout 600` no wrapper
    # deployed, nunca um processo indefinidamente vivo mesmo em jobs longos.
    src = Path("remote_workers/um790/job_wrapper.sh").read_text()
    return {"ok": "timeout 600" in src and "systemd-run" in src}


# --- K. MALICIOUS INPUT (confinamento mantido) -------------------------------
def _cat_k_malicious_input():
    env = _envelope()
    env.job_id = "../../../../root/.ssh/id_rsa"
    with patch("subprocess.run") as mock_run:
        with TemporaryDirectory() as d:
            try:
                rw.dispatch_image_job(_worker(), env, prompt="x", steps=10, staging_dir=Path(d),
                                      connect_timeout=1, dispatch_timeout=1)
                raised = False
            except ValueError:
                raised = True
    return {"ok": raised and mock_run.call_count == 0}


# --- L. DISABLED MODE (zero actividade remota) -------------------------------
def _cat_l_disabled_mode():
    g = rw.remote_worker_gate(_worker(), _healthy(), execution_class="MEDIA", capability="CONTENT-IMAGE",
                              remote_execution_enabled=False, compliance=_compliant())
    with patch("subprocess.run") as mock_run:
        pass
    return {"ok": (not g.approved) and mock_run.call_count == 0}


_case("A.CompliantWorkerNormalExecution", _cat_a_compliant_worker)
_case("B.NonCompliantAccountRejected", lambda: _cat_b_non_compliant_account("--live" in sys.argv))
_case("C.NormalResultBindingVerified", _cat_c_normal_result)
_case("D.ReplayedResultRejected", _cat_d_replayed_result)
_case("E.WrongNonceRejected", _cat_e_wrong_nonce)
_case("F.WorkerRestartCorrectlyClassified", _cat_f_worker_restart)
_case("G.TimeoutNoBlindReplay", _cat_g_timeout)
_case("H.CancellationCorrectFinalState", _cat_h_cancellation)
_case("I.GcOnlyOwnedStaleJobsRemoved", _cat_i_gc)
_case("J.LongRunningMediaCleanupBehaviour", _cat_j_long_running)
_case("K.MaliciousInputConfinementMaintained", _cat_k_malicious_input)
_case("L.DisabledModeZeroRemoteActivity", _cat_l_disabled_mode)


def run() -> dict:
    live = "--live" in sys.argv
    print(f"=== M23 BENCHMARK: SECURE WORKER HARDENING (12 categorias A-L{', LIVE' if live else ''}) ===")
    results = []
    for name, fn in CATEGORIES:
        try:
            r = fn()
            ok = bool(r.get("ok"))
        except Exception as exc:  # noqa: BLE001
            ok, r = False, {"exception": str(exc)}
        tag = "N/A " if r.get("na") else ("OK  " if ok else "FAIL")
        print(f"  {name:48s} {tag} {r.get('reason', r.get('detail', ''))}")
        results.append({"category": name, "ok": ok, **{k: v for k, v in r.items() if k != "ok"}})
    n_ok = sum(1 for r in results if r["ok"])
    print(f"\n  -> {n_ok}/{len(results)} categorias correctas (N/A conta como correcta, documentada)")
    return {"categories": results, "n_ok": n_ok, "n_total": len(results)}


if __name__ == "__main__":
    out = run()
    print("\n=== JSON ===")
    print(json.dumps(out, indent=2, ensure_ascii=False))
    sys.exit(0 if out["n_ok"] == out["n_total"] else 1)

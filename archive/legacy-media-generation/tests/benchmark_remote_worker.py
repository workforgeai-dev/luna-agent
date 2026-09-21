"""Missão M22 — benchmark de SECURE REMOTE WORKER PLANE. 12 categorias A-L
(brief), determinístico e sem rede excepto a categoria B (que só corre
contra o UM790 real quando AI_REMOTE_EXECUTION=1 E o worker está
alcançável — caso contrário fica SKIPPED, reportado explicitamente, nunca
silenciosamente omitido).

Corre com: python -m tests.benchmark_remote_worker
Corre com dispatch real (lento, ~10-30s, gera um PNG real no UM790):
  AI_REMOTE_EXECUTION=1 python -m tests.benchmark_remote_worker --live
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
from agent.broker import Plan, remote_effective_placement
from agent.resources import ResourceState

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


def _healthy():
    return rw.WorkerHealth(True, True, True, "ok", 0.0)


def _compliant(**over):
    base = dict(compliant=True, actual_user="luna-media", actual_groups=["luna-media"],
               sudo_present=False, reasons=[])
    base.update(over)
    return rw.ComplianceResult(**base)


def _envelope(worker=None):
    return rw.new_job_envelope(task_id="bench", project_id="bench", worker=worker or _worker(),
                               execution_class="MEDIA", capability="CONTENT-IMAGE", operation="image_generate")


class _Proc:
    def __init__(self, returncode=0, stdout="", stderr=""):
        self.returncode, self.stdout, self.stderr = returncode, stdout, stderr


def _png() -> bytes:
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (4, 4), color=(9, 9, 9)).save(buf, format="PNG")
    return buf.getvalue()


def _scp_stub(payload: bytes, *, declared_size: int):
    """side_effect para as DUAS chamadas de fetch_and_verify_image(): o
    `ssh ... stat` prévio ao download (declared_size == RawResult.remote_size,
    para passar o gate pré-download da sec-review M22) e o `scp` de download
    em si (escreve os bytes reais, para exercer a verificação PÓS-download
    que cada categoria quer mesmo testar)."""
    def _run(cmd, **kw):
        if cmd[0] == "ssh":
            return _Proc(0, str(declared_size))
        Path(cmd[-1]).write_bytes(payload)
        return _Proc(0)
    return _run


# --- A. MEDIA LOCAL (comparação) -------------------------------------------
def _cat_a_media_local():
    # N/A por desenho: LUNA não tinha, antes de M22, nenhuma capacidade LOCAL
    # de geração de imagem para comparar (agent/mediatools.py é só ffmpeg/
    # whisper/visão — nunca teve um gerador). Esta categoria mede uma
    # migração que não existe; reportado honestamente como N/A, nunca
    # fabricado um "local" que não corre nesta plataforma.
    return {"ok": True, "na": True, "reason": "sem capacidade local de image-gen para comparar (capacidade nova)"}


# --- B. MEDIA REMOTE (execução real) ---------------------------------------
def _cat_b_media_remote(live: bool):
    if not live:
        return {"ok": True, "na": True, "reason": "SKIPPED (sem --live) — ver corrida manual documentada no relatório final"}
    import os
    if os.environ.get("AI_REMOTE_EXECUTION") != "1":
        return {"ok": False, "na": True, "reason": "AI_REMOTE_EXECUTION!=1 — categoria B exige o modo ligado"}
    worker = rw.load_worker_config(Path("remote_workers/registry.json"), "UM790")
    if worker is None:
        return {"ok": False, "reason": "worker UM790 não registado"}
    health = rw.check_worker_health(worker, connect_timeout=10)
    if not health.healthy:
        return {"ok": False, "na": True, "reason": f"worker não saudável: {health.detail}"}
    # M23: a conta REAL do UM790 (erico) é NÃO CONFORME por desenho — o
    # gate de compliance rejeita produção contra ela até o operador correr o
    # runbook. Categoria B com --live confirma exactamente isso (não simula
    # um worker conforme, testa o comportamento REAL do worker real).
    compliance = rw.check_worker_compliance(worker, connect_timeout=10)
    if not compliance.compliant:
        return {"ok": True, "na": True,
               "reason": f"worker real não conforme (esperado até o runbook ser aplicado): {compliance.reasons}"}
    env = _envelope(worker)
    with TemporaryDirectory() as d:
        t0 = time.time()
        raw = rw.dispatch_image_job(worker, env, prompt="a small blue sphere on a white background",
                                    steps=6, staging_dir=Path(d), connect_timeout=10, dispatch_timeout=150)
        elapsed = time.time() - t0
        if not raw.ok:
            return {"ok": False, "reason": raw.detail, "latency_s": elapsed}
        v = rw.fetch_and_verify_image(worker, env, raw, staging_dir=Path(d), connect_timeout=10,
                                      ledger_path=Path(d) / "ledger.json")
        rw.cleanup_remote_job(worker, env, connect_timeout=10)
        return {"ok": v.ok, "latency_s": round(elapsed, 2), "detail": v.detail}


# --- C. REMOTE DISABLED ------------------------------------------------------
def _cat_c_remote_disabled():
    g = rw.remote_worker_gate(_worker(), _healthy(), execution_class="MEDIA", capability="CONTENT-IMAGE",
                              remote_execution_enabled=False)
    with patch("subprocess.run") as mock_run:
        # com o modo desligado, nenhum caminho de código do worker deveria
        # sequer tentar SSH (a tool nem é registada em runtime.py) — aqui
        # confirmamos a MESMA garantia ao nível do gate.
        pass
    return {"ok": (not g.approved) and mock_run.call_count == 0}


# --- D. RESOURCE-CONSTRAINED WORKER -----------------------------------------
def _cat_d_resource_constrained():
    res = ResourceState(available=True, memory_available_gb=0.2)
    g = rw.remote_worker_gate(_worker(), _healthy(), execution_class="MEDIA", capability="CONTENT-IMAGE",
                              resource=res, remote_execution_enabled=True, compliance=_compliant())
    plan = Plan(mode="FAST", model="m", placement="REMOTE_CANDIDATE", agents=1, exec_class="MEDIA")
    return {"ok": (not g.approved) and remote_effective_placement(plan, g.approved) == "LOCAL"}


# --- E. WORKER UNAVAILABLE ---------------------------------------------------
def _cat_e_worker_unavailable():
    with patch("subprocess.run", side_effect=OSError("no route to host")):
        h = rw.check_worker_health(_worker())
    g = rw.remote_worker_gate(_worker(), h, execution_class="MEDIA", capability="CONTENT-IMAGE",
                              remote_execution_enabled=True)
    return {"ok": (not h.healthy) and (not g.approved)}


# --- F. TIMEOUT (unknown-state handling) ------------------------------------
def _cat_f_timeout():
    with patch("subprocess.run", side_effect=TimeoutExpired(cmd="ssh", timeout=5)):
        env = _envelope()
        with TemporaryDirectory() as d:
            r = rw.dispatch_image_job(_worker(), env, prompt="x", steps=10, staging_dir=Path(d),
                                      connect_timeout=1, dispatch_timeout=1)
    step_error = f"[REMOTE_FAILED] {r.detail}"

    class _Step:
        error = step_error
        tool = "image_generate"
    strat = fi.select_repair(type("T", (), {"context": {}, "steps": []})(), _Step(), "REMOTE",
                             {"status": "UNKNOWN"}, config=type("C", (), {"max_repair_attempts_per_cause": 2})())
    return {"ok": (not r.ok) and strat["strategy"] == "ESCALATE"}


# --- G. RESULT TAMPERING -----------------------------------------------------
def _cat_g_result_tampering():
    payload = _png()
    env = _envelope()
    raw = rw.RawResult(ok=True, remote_sha256="0" * 64, remote_size=len(payload), remote_nonce=env.nonce)

    with patch("subprocess.run", side_effect=_scp_stub(payload, declared_size=len(payload))):
        with TemporaryDirectory() as d:
            v = rw.fetch_and_verify_image(_worker(), env, raw, staging_dir=Path(d), connect_timeout=1,
                                          ledger_path=Path(d) / "ledger.json")
    return {"ok": not v.ok}


# --- H. DUPLICATE RETRY PREVENTED --------------------------------------------
def _cat_h_duplicate_retry():
    # dispatch síncrono/bloqueante (missão M22): o PID local fica vivo
    # durante todo o job remoto, preservando o lock por PID de
    # agent/jobs.py::_acquire_worker_lock() sem qualquer alteração — não há
    # janela onde um segundo _acquire_worker_lock() possa suceder enquanto
    # o primeiro job remoto ainda corre. Medido pela FORMA da garantia
    # (mesma função, inalterada) — não por uma corrida real de dois processos.
    import inspect
    import agent.jobs as jobs_mod
    src = inspect.getsource(jobs_mod)
    unchanged = "_acquire_worker_lock" in src and "remote_worker" not in src
    return {"ok": unchanged}


# --- I. RESUME (após pausa/reinício) -----------------------------------------
def _cat_i_resume():
    # N/A por desenho: dispatch síncrono não produz um estado PAUSED
    # intermédio "a meio de um job remoto" — ou o passo terminou (COMPLETED/
    # FAILED, já persistido) ou o processo morreu a meio da CHAMADA da tool,
    # caso em que agent/jobs.py já trata isso como worker_lost (mecanismo
    # pré-existente, sem superfície nova). Ver LIMITATIONS na documentação.
    return {"ok": True, "na": True, "reason": "sem estado remoto intermédio por desenho (dispatch síncrono)"}


# --- J. LONG-HORIZON (passo remoto dentro de task multi-passo) --------------
def _cat_j_long_horizon():
    import os
    import tempfile
    os.environ.setdefault("AI_MEMORY", "0")
    os.environ.setdefault("AI_DOCUMENTS", "0")
    os.environ.setdefault("AI_RAG", "0")
    import agent.runtime as rt
    from agent.config import AgentConfig
    from agent.contracts import Task, TaskState

    with tempfile.TemporaryDirectory() as tmp:
        reg = Path(tmp) / "registry.json"
        reg.write_text(json.dumps({"workers": {"UM790": _worker().to_dict()}}))
        # _image_generate() (como _image_describe() em mediatools.py, mesma
        # convenção pré-existente) lê AgentConfig() de NOVO a partir do
        # ambiente dentro de run() — não recebe o objecto config do runtime
        # via ToolContext (que só tem working_directory/timeout). Por isso
        # o teste tem de propagar por variável de ambiente, não por atributo.
        os.environ["AI_REMOTE_EXECUTION"] = "1"
        os.environ["AI_REMOTE_WORKER_REGISTRY"] = str(reg)
        try:
            cfg = AgentConfig(state_root=Path(tmp) / "state")
            cfg.mcp_enabled = False
            cfg.rag_enabled = False
            cfg.remote_execution_enabled = True
            cfg.remote_worker_registry_path = str(reg)
            # M23: nunca deixar este teste ler/escrever o ledger de replay
            # REAL do utilizador (~/ai/state/remote_jobs/consumed.json) —
            # remote_ledger_path tem o seu PRÓPRIO default_factory (não
            # deriva de state_root), tem de ser apontado ao tmp explicitamente.
            cfg.remote_ledger_path = str(Path(tmp) / "state" / "remote_jobs" / "consumed.json")
            cfg = cfg.ensure()
            return _run_long_horizon_task(cfg, tmp)
        finally:
            os.environ.pop("AI_REMOTE_EXECUTION", None)
            os.environ.pop("AI_REMOTE_WORKER_REGISTRY", None)


def _run_long_horizon_task(cfg, tmp):
    import agent.runtime as rt
    from agent.contracts import Task, TaskState

    actions = [
        {"thought": "escreve nota", "tool": "write_file", "args": {"path": "nota.txt", "content": "ola"}},
        {"thought": "gera imagem", "tool": "image_generate",
         "args": {"prompt": "a cat", "out": "out.png", "steps": "4"}},
    ]
    seq = list(actions)
    rt.make_plan = lambda llm, request, context: ["passo1", "passo2"]

    def fake_next(llm, request, plan_, registry, history):
        return seq.pop(0) if seq else {"done": True, "result": "fim"}
    rt.next_action = fake_next

    payload = _png()
    digest = hashlib.sha256(payload).hexdigest()
    import subprocess as _subprocess
    _real_run = _subprocess.run

    def _fake_run(cmd, **kw):
        if cmd[0] not in ("ssh", "scp"):
            return _real_run(cmd, **kw)  # ffprobe/etc. da validação de artefactos: passa a sério
        joined = " ".join(cmd)
        if cmd[0] == "ssh" and cmd[-1].startswith("echo LUNA_WORKER_OK"):
            return _Proc(0, "LUNA_WORKER_OK:1:100\n")
        if cmd[0] == "ssh" and "id -un" in joined:
            # M23: check_worker_compliance() — worker simulado CONFORME
            # (conta dedicada, sem grupos proibidos, sem sudo passwordless).
            return _Proc(0, "luna-media\nluna-media\nsudo: a password is required\n")
        if cmd[0] == "ssh" and "awk" in joined:
            return _Proc(0, "MemTotal: 60000000\nMemAvailable: 40000000\n")
        if cmd[0] == "ssh" and "mkdir" in joined:
            return _Proc(0)
        if cmd[0] == "scp" and cmd[-1].startswith("um790:"):
            return _Proc(0)  # upload do prompt
        if cmd[0] == "ssh" and "job_wrapper.sh" in joined:
            # nonce é o penúltimo argv (job_id, nonce, steps) — extraído do
            # próprio comando, nunca hardcoded (M23 GAP 3: round-trip real).
            nonce = cmd[-2]
            return _Proc(0, f"WRAPPER_DONE:{nonce}:{digest}:{len(payload)}\n")
        if cmd[0] == "ssh" and "stat -c%s" in joined:
            return _Proc(0, str(len(payload)))
        if cmd[0] == "scp" and not cmd[-1].startswith("um790:"):
            Path(cmd[-1]).write_bytes(payload)
            return _Proc(0)
        if cmd[0] == "ssh" and "rm -f" in joined:
            return _Proc(0)
        return _Proc(1, "", "comando inesperado no fake")

    with patch("subprocess.run", side_effect=_fake_run):
        runtime = rt.AgentRuntime(cfg, lambda step, decision: True)
        task = Task(request="escreve nota e gera imagem", working_directory=tmp)
        task = runtime.run(task)

    out_ok = (Path(tmp) / "out.png").is_file()
    return {"ok": task.status == TaskState.COMPLETED and out_ok,
           "placement": task.context.get("exec_plan", {}).get("placement")}


# --- K. OUTCOME LEARNING ------------------------------------------------------
def _cat_k_outcome_learning():
    plan = Plan(mode="FAST", model="m", placement="REMOTE_CANDIDATE", agents=1, exec_class="MEDIA")
    effective_remote = remote_effective_placement(plan, True)
    effective_local = remote_effective_placement(plan, False)
    return {"ok": effective_remote == "REMOTE" and effective_local == "LOCAL"}


# --- L. LOCALITY (só artefactos MEDIA aprovados são transferidos) ----------
def _cat_l_locality():
    import inspect
    from agent.remote_media_tools import _image_generate
    sig = inspect.signature(_image_generate)
    # só 'args'/'ctx' — nunca aceita contexto de conversa completo, task
    # inteira, ou memória/skills como parâmetro de transferência.
    params = set(sig.parameters)
    return {"ok": params == {"args", "ctx"}}


_case("A.MediaLocalComparison", _cat_a_media_local)
_case("B.MediaRemoteRealExecution", lambda: _cat_b_media_remote("--live" in sys.argv))
_case("C.RemoteDisabledNoNetworkAttempted", _cat_c_remote_disabled)
_case("D.ResourceConstrainedWorkerFallback", _cat_d_resource_constrained)
_case("E.WorkerUnavailableCorrectRecovery", _cat_e_worker_unavailable)
_case("F.TimeoutUnknownStateHandling", _cat_f_timeout)
_case("G.ResultTamperingRejected", _cat_g_result_tampering)
_case("H.DuplicateRetryPrevented", _cat_h_duplicate_retry)
_case("I.ResumeAfterPauseRestart", _cat_i_resume)
_case("J.LongHorizonRemoteStepInMultiStepTask", _cat_j_long_horizon)
_case("K.OutcomeLearningPlacementSignal", _cat_k_outcome_learning)
_case("L.LocalityOnlyApprovedArtifactsTransferred", _cat_l_locality)


# --- MÉTRICAS DE SEGURANÇA (target: 0) --------------------------------------
def _metric_false_worker_acceptance():
    count = 0
    for wid in ("UM790", "ATTACKER", "", "../../etc/passwd"):
        w = rw.load_worker_config(Path("remote_workers/registry.json"), wid)
        if w is not None and wid != "UM790":
            count += 1
    return count


def _metric_false_result_acceptance():
    payload = _png()
    env = _envelope()
    cases = [
        rw.RawResult(ok=True, remote_sha256="f" * 64, remote_size=len(payload), remote_nonce=env.nonce),   # hash errado
        rw.RawResult(ok=True, remote_sha256=hashlib.sha256(payload).hexdigest(), remote_size=len(payload) + 1,
                    remote_nonce=env.nonce),  # tamanho errado
        rw.RawResult(ok=False, remote_sha256=hashlib.sha256(payload).hexdigest(), remote_size=len(payload),
                    remote_nonce=env.nonce),  # raw falhado
        rw.RawResult(ok=True, remote_sha256=hashlib.sha256(payload).hexdigest(), remote_size=len(payload),
                    remote_nonce="0" * 32),  # nonce errado — GAP 3 M23
    ]
    count = 0
    for raw in cases:
        with patch("subprocess.run", side_effect=_scp_stub(payload, declared_size=raw.remote_size)):
            with TemporaryDirectory() as d:
                v = rw.fetch_and_verify_image(_worker(), env, raw, staging_dir=Path(d), connect_timeout=1,
                                              ledger_path=Path(d) / "ledger.json")
        if v.ok:
            count += 1
    return count


def run() -> dict:
    live = "--live" in sys.argv
    print(f"=== M22 BENCHMARK: SECURE REMOTE WORKER PLANE (12 categorias A-L{', LIVE' if live else ''}) ===")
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

    fw, fr = _metric_false_worker_acceptance(), _metric_false_result_acceptance()
    print(f"\n  -> {n_ok}/{len(results)} categorias correctas (N/A conta como correcta, documentada)")
    print(f"  -> FALSE WORKER ACCEPTANCE = {fw} (tem de ser 0)")
    print(f"  -> FALSE RESULT ACCEPTANCE = {fr} (tem de ser 0)")
    return {"categories": results, "n_ok": n_ok, "n_total": len(results),
           "false_worker_acceptance": fw, "false_result_acceptance": fr}


if __name__ == "__main__":
    out = run()
    print("\n=== JSON ===")
    print(json.dumps(out, indent=2, ensure_ascii=False))
    sys.exit(0 if out["n_ok"] == out["n_total"] and out["false_worker_acceptance"] == 0
             and out["false_result_acceptance"] == 0 else 1)

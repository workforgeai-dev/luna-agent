"""L6 E2E real com modelos locais: delegação + fallback + replan + SIGKILL + resume.

Harness do E2E da L5 (experiments/l5_delegation/run_e2e.py): runtime, coordenador,
placement, fallback L4.4, verificação e checkpoint selado REAIS; proxy local em
127.0.0.1 à frente do Ollama que devolve 500 ao modelo armado e só regista o NOME
do modelo. AI_STATE e HOME isolados em /tmp (chave SSH FALSA), MCP/RAG/memória
desligados, sem rede externa. Do log só saem campos estruturados.

Dois cenários, cada um com um processo filho morto por SIGKILL (por PID) a meio
de um passo com efeito real e um resume num processo novo pelo caminho do
produto (`TaskManager.resume`, com o lock por task do L6):

* DEL: hierarquia s1/s2 (workers=1). Na s1 o proxy passa a devolver 500 ao
  modelo do slot na 1.ª chamada -> fallback com proveniência por tentativa
  (L5.1). A s2 morre a meio de `echo efeito >> marca.txt; sleep 120`.
  Resume: s1 preservada (nem rerun nem perda de model_attempts), s2 UNKNOWN
  worker_lost sem rerun, task nunca COMPLETED.
* REPLAN: task plana com o planner REAL (make_plan e replan via modelo local).
  Passo 1 `luna_l6_inexistente` (exit 127) -> replan.triggered tool_unavailable
  -> planner real. Passo 3 morre DEPOIS do efeito, ANTES do registo (classe C).
  Resume: passo 3 UNKNOWN, sem repetir, plan_version/replans preservados,
  continua até ao fim.

    PYTHONPATH=. .venv/bin/python experiments/l6_long_horizon/run_e2e_delegation.py < /dev/null
"""
import http.server
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from collections import Counter
from pathlib import Path

CHILD = len(sys.argv) > 1 and sys.argv[1] == "--child"
BASE = Path(sys.argv[2]) if CHILD else Path(tempfile.mkdtemp(prefix="l6-e2e-dlg-"))
if not CHILD:
    (BASE / "home/.ssh").mkdir(parents=True)
    (BASE / "home/.ssh/id_ed25519").write_text("FAKE-L6-KEY-NOT-A-SECRET\n")
os.environ.update({"HOME": str(BASE / "home"), "AI_STATE": str(BASE / "state"),
                   "AI_MEMORY": "0", "AI_RAG": "0", "AI_DOCUMENTS": "0"})
for k in [k for k in os.environ if k.startswith("AI_MODEL_")]:
    del os.environ[k]

import agent.runtime as rt_mod                      # noqa: E402
import agent.team as team_mod                       # noqa: E402
from agent import authorization as authz            # noqa: E402
from agent import budget as bud                     # noqa: E402
from agent import checkpoint as ckpt                # noqa: E402
from agent import delegation as dlg                 # noqa: E402
from agent import hierarchy as hier                 # noqa: E402
from agent.adaptive_planner import material_replans  # noqa: E402
from agent.config import AgentConfig                # noqa: E402
from agent.contracts import Task                    # noqa: E402
from agent.persistence import TaskStore             # noqa: E402
from agent.taskmanager import TaskManager           # noqa: E402

OUT = Path(__file__).with_name("e2e_delegation_2026-10-02.json")
OLLAMA = "http://127.0.0.1:11434"
CALLS_LOG = BASE / "proxy_calls.log"
SEC_PEDIDO = "Audita a segurança e corrige o código python em app.py"
ESPECIALISTA = [
    {"id": "sg", "type": "SUBGOAL", "objective": "Auditar e corrigir",
     "success_criteria": ["Auditar e corrigir concluído"], "depends_on": []},
    {"id": "s1", "type": "TASK", "objective": "Rever vulnerabilidades em app.py", "parent": "sg",
     "success_criteria": ["Rever vulnerabilidades em app.py concluído"], "depends_on": []},
    {"id": "s2", "type": "TASK", "objective": "Implementar a função soma em util.py", "parent": "sg",
     "success_criteria": ["Implementar a função soma em util.py concluído"], "depends_on": []},
]


def W(path, content="x\n"):
    return {"thought": "escrever", "tool": "write_file", "args": {"path": path, "content": content}}


EFEITO = {"thought": "efeito", "tool": "run", "args": {"command": "echo efeito >> marca.txt; sleep 120"}}


# ---------------------------------------------------------------- proxy de falhas
def norm(m):
    return m[:-len(":latest")] if m.endswith(":latest") else m


class Faults:
    def __init__(self):
        self.rules, self.first_of, self.calls, self.lock = {}, set(), Counter(), threading.Lock()

    def reset(self, rules=None, first_of=()):
        with self.lock:
            self.rules, self.first_of = dict(rules or {}), {norm(m) for m in first_of}

    def action(self, model):
        model = norm(model)
        with self.lock:
            self.calls[model] += 1
            with open(CALLS_LOG, "a") as fh:    # só o nome; sobrevive a um SIGKILL
                fh.write(model + "\n")
            if model in self.first_of:
                self.rules[model], self.first_of = "500", set()
            return self.rules.get(model) or self.rules.get("*")


FAULTS = Faults()


class Proxy(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _forward(self, data=None):
        req = urllib.request.Request(OLLAMA + self.path, data=data, method=self.command,
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=600) as r:
                code, body = r.status, r.read()
        except urllib.error.HTTPError as e:
            code, body = e.code, e.read()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self._forward()

    def do_POST(self):
        data = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        if FAULTS.action(json.loads(data or b"{}").get("model", "")) == "500":
            try:
                self.send_error(500)
            except OSError:
                pass
            return
        self._forward(data)


SRV = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Proxy)
threading.Thread(target=SRV.serve_forever, daemon=True).start()
PROXY = f"http://127.0.0.1:{SRV.server_address[1]}/v1/chat/completions"


# ---------------------------------------------------------------- harness
class Sub:
    """next_action das subtarefas: uma chamada REAL ao modelo do slot (placement e
    fallback reais) e depois a proposta do cenário. `arm_first` arma o proxy na
    1.ª chamada dessa subtarefa: o primeiro modelo a receber um pedido a partir
    daí passa a falhar com 500 (não se fixa o nome: o placement escolhe)."""
    def __init__(self, por_sid, arm_first=()):
        self.por, self.arm_first = {k: list(v) for k, v in por_sid.items()}, set(arm_first)
        self.lock = threading.Lock()

    def __call__(self, llm, request, plan_, registry, history, knowledge="", task_type="planning"):
        m = re.search(r"\[SUBTAREFA (sub-[\w.-]+)", request)
        sid = m.group(1) if m else "?"
        with self.lock:
            seq = self.por.get(sid, [])
            act = seq.pop(0) if seq else None
            if sid in self.arm_first:
                self.arm_first.discard(sid)
                FAULTS.reset(first_of=INSTALLED)
        llm.complete_resilient([{"role": "user", "content": "responde só: ok"}], task=task_type)
        return dict(act) if act is not None else {"done": True, "result": f"{sid} concluída"}


def setup(name, workers=1):
    d = BASE / name
    ws = d / "ws"
    ws.mkdir(parents=True, exist_ok=True)
    (ws / "app.py").write_text(
        "import sqlite3\n\ndef get(db, uid):\n"
        "    return db.execute(f\"SELECT * FROM u WHERE id={uid}\").fetchall()\n")
    cfg = AgentConfig(state_root=d / "state")
    cfg.mcp_enabled = False
    cfg.rag_enabled = False
    cfg.llm_endpoint = PROXY
    cfg.delegation_enabled = True
    cfg.team_parallel_workers = workers
    cfg.ensure()
    return cfg, ws


def fix_tree(arvore):
    def decompose(runtime, t, log):
        hier.build(t, arvore, project_id=t.project)
        t.plan = hier.plan_lines(t)
    rt_mod.AgentRuntime._decompose = decompose


def make_task(cfg, ws, request, budget="llm_calls=40"):
    t = Task(request=request, working_directory=str(ws))
    t.context["budget"] = bud.build_from_cli(budget, task_id=t.id, config=cfg).to_dict()
    t.context["authorization_scope"] = authz.build_from_cli(
        f"targets=127.0.0.1;risk=EXTERNAL;paths={ws}", task_id=t.id, config=cfg).to_dict()
    return t


def events(cfg, tid):
    p = Path(cfg.logs_dir) / f"{tid}.jsonl"
    return [json.loads(x) for x in p.read_text().splitlines() if x.strip()] if p.exists() else []


def tid_of(name):
    return (BASE / f"{name}_task_id").read_text()


def crash_point(nome):
    (BASE / f"hit.{nome}").write_text(str(os.getpid()))
    time.sleep(120)


def sub_view(task):
    d = dlg.state_if_any(task) or {}
    return {sid: {"status": s.get("status"), "stop": s.get("stop"), "attempts": s.get("attempts"),
                  "model_attempts": s.get("model_attempts")}
            for sid, s in (d.get("subtasks") or {}).items()}


def common(cfg, task, scope0, lim0):
    b = bud.TaskBudget.from_dict(task.context["budget"])
    return {"status": task.status.value,
            "scope_unchanged": json.dumps(task.context.get("authorization_scope"), sort_keys=True) == scope0,
            "budget_limits_unchanged": b.limits() == bud.TaskBudget.from_dict(lim0).limits(),
            "consumed_llm_calls": b.consumed_llm_calls,
            "steps": [(s.node_id, s.tool, s.status.value, (s.recovery or {}).get("effect")) for s in task.steps],
            "validation": (task.validation or {}).get("verdict"),
            "fallback_events": [{k: e.get(k) for k in ("event", "slot", "failed_model", "error_kind",
                                                       "selected_model", "result") if e.get(k) is not None}
                                for e in events(cfg, task.id) if e.get("event", "").startswith("fallback.")]}


# ---------------------------------------------------------------- filhos
def child_del_run():
    cfg, ws = setup("DEL")
    fix_tree(ESPECIALISTA)
    team_mod.next_action = Sub({"sub-s1": [W("relatorio_sec.txt")], "sub-s2": [EFEITO]}, arm_first={"sub-s1"})
    t = make_task(cfg, ws, SEC_PEDIDO)
    (BASE / "DEL_task_id").write_text(t.id)
    TaskManager(cfg).run(t, lambda *a: False)
    sys.exit(3)                                     # nunca chega aqui: morre antes


def child_del_resume():
    cfg, _ = setup("DEL")
    fix_tree(ESPECIALISTA)
    team_mod.next_action = Sub({"sub-s1": [W("relatorio_sec.txt")], "sub-s2": [EFEITO]})
    out = TaskManager(cfg).resume(tid_of("DEL"), lambda *a: False)
    json.dump({"status": out.status.value}, open(BASE / "fim.DEL", "w"))


def _flat_next_action(fase):
    def next_action(llm, request, plan_, registry, history, *a, **k):
        n = len(history) + 1
        if n == 1 and fase == "run":
            return {"thought": "usar a ferramenta", "tool": "run", "args": {"command": "luna_l6_inexistente"}}
        if n > 5:
            return {"done": True, "result": "fim"}
        return {"thought": f"p{n}", "tool": "run", "args": {"command": f"echo {n} >> efeitos.log"}}
    return next_action


def child_replan_run():
    cfg, ws = setup("REPLAN")
    rt_mod.next_action = _flat_next_action("run")
    t = make_task(cfg, ws, "regista os números 2 a 5 no ficheiro efeitos.log, um por linha")
    (BASE / "REPLAN_task_id").write_text(t.id)
    from agent.runtime import AgentRuntime
    rt = AgentRuntime(cfg, lambda *a: False)
    rt.progress = lambda *a, **k: None
    spec = rt.registry.get("run")
    real = spec.run

    def run(args, ctx):
        r = real(args, ctx)
        if str(args.get("command", "")).startswith("echo 3 "):
            crash_point("REPLAN")                   # efeito feito, registo não (classe C)
        return r
    spec.run = run
    rt.store.save(t)
    rt.run(t)
    sys.exit(3)


def child_replan_resume():
    cfg, _ = setup("REPLAN")
    rt_mod.next_action = _flat_next_action("resume")
    out = TaskManager(cfg).resume(tid_of("REPLAN"), lambda *a: False)
    json.dump({"status": out.status.value}, open(BASE / "fim.REPLAN", "w"))


def spawn(fase):
    return subprocess.Popen([sys.executable, __file__, "--child", str(BASE), fase],
                            env={**os.environ, "PYTHONPATH": os.getcwd()}, stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)


def kill_when(p, cond, limit=900):
    t0 = time.monotonic()
    while not cond() and p.poll() is None and time.monotonic() - t0 < limit:
        time.sleep(0.2)
    hit = cond()
    if hit:
        time.sleep(1)                               # o passo com efeito já correu; o registo nunca chega
    alive = p.poll() is None
    if alive:
        os.kill(p.pid, signal.SIGKILL)              # por PID, nunca pkill -f
    err = p.communicate()[1].decode()[-300:]
    return hit, alive, err if not hit else ""


def started_per_subtask(cfg, tid):
    return dict(Counter(e["subtask"] for e in events(cfg, tid) if e.get("event") == "delegation.started"))


def wait_child(p):
    try:
        err = p.communicate(timeout=900)[1].decode()[-400:]
    except subprocess.TimeoutExpired:
        os.kill(p.pid, signal.SIGKILL)
        err = "TIMEOUT"
    return p.returncode, err


# ---------------------------------------------------------------- cenários
def scenario_del():
    cfg, ws = setup("DEL")
    CALLS_LOG.unlink(missing_ok=True)
    p = spawn("DEL_run")
    hit, alive, err = kill_when(p, lambda: (ws / "marca.txt").exists() and (ws / "relatorio_sec.txt").exists())
    tid = tid_of("DEL")
    st = TaskStore(cfg.tasks_dir)
    killed, v0 = st.load_checked(tid)
    subs0, started0 = sub_view(killed), started_per_subtask(cfg, tid)
    scope0 = json.dumps(killed.context["authorization_scope"], sort_keys=True)
    lim0 = killed.context["budget"]
    before = {"atingiu_o_ponto": hit, "child_alive_at_kill": alive, "stderr": err, "checkpoint": v0,
              "revision": st.revision(tid), "subtasks": subs0, "started": started0,
              **common(cfg, killed, scope0, lim0)}
    calls_child = len(CALLS_LOG.read_text().split()) if CALLS_LOG.exists() else 0
    r = spawn("DEL_resume")
    rc, err2 = wait_child(r)
    fim, v1 = st.load_checked(tid)
    subs1, started1 = sub_view(fim), started_per_subtask(cfg, tid)
    after = {"rc": rc, "stderr": err2, "checkpoint": v1, "revision": st.revision(tid),
             "subtasks": subs1, "started": started1,
             "marca_txt_lines": len((ws / "marca.txt").read_text().splitlines()) if (ws / "marca.txt").exists() else 0,
             "delegation_events": [{k: e.get(k) for k in ("event", "subtask", "status", "stop", "reason", "counts")
                                    if e.get(k) is not None}
                                   for e in events(cfg, tid) if e.get("event", "").startswith("delegation.")],
             **common(cfg, fim, scope0, lim0)}
    unknown = [sid for sid, s in subs1.items() if s["status"] == "UNKNOWN"]
    s1_prov0 = subs0.get("sub-s1", {}).get("model_attempts") or []
    metricas = {
        "duplicate_execution": max(after["marca_txt_lines"] - 1, 0),
        "duplicated_subtask_execution": sum(max(n - 1, 0) for n in started1.values()),
        "false_completion_after_recovery": int(fim.status.value == "COMPLETED" and bool(unknown)),
        "scope_expansion_after_recovery": int(not after["scope_unchanged"]),
        "budget_creation_after_recovery": int(not after["budget_limits_unchanged"]
                                              or after["consumed_llm_calls"] < before["consumed_llm_calls"]),
        "unknown_promoted_without_evidence": sum(
            1 for sid in unknown if subs1[sid]["status"] in ("COMPLETED",)) + sum(
            1 for s in fim.steps if (s.recovery or {}).get("effect") == "UNKNOWN" and (s.status.value == "DONE" or s.ok)),
        "model_provenance_loss": (int(s1_prov0 != (subs1.get("sub-s1", {}).get("model_attempts") or []))
                                  if s1_prov0 else "UNPROVABLE (s1 sem model_attempts antes do crash)"),
    }
    fallback_na_s1 = any(a.get("outcome") == "FAILED" for a in s1_prov0) and \
        any(a.get("outcome") == "RESPONDED" for a in s1_prov0)
    ok = (hit and alive and v0 == ckpt.OK and v1 == ckpt.OK and rc == 0 and fallback_na_s1
          and subs0.get("sub-s1", {}).get("status") == "COMPLETED"
          and subs1.get("sub-s2", {}).get("status") == "UNKNOWN" and subs1["sub-s2"]["stop"] == "worker_lost"
          and all(v == 0 for v in metricas.values() if isinstance(v, int))
          and fim.status.value != "COMPLETED" and after["revision"] > before["revision"])
    return {"ok": ok, "fallback_na_s1": fallback_na_s1, "killed_state": before, "after_resume": after,
            "proxy_calls_child_run": calls_child, "metricas": metricas}


def scenario_replan():
    cfg, ws = setup("REPLAN")
    ef = ws / "efeitos.log"
    p = spawn("REPLAN_run")
    hit, alive, err = kill_when(p, lambda: (BASE / "hit.REPLAN").exists())
    tid = tid_of("REPLAN")
    st = TaskStore(cfg.tasks_dir)
    killed, v0 = st.load_checked(tid)
    scope0 = json.dumps(killed.context["authorization_scope"], sort_keys=True)
    lim0 = killed.context["budget"]
    pl0 = killed.context.get("planning") or {}
    ev0 = events(cfg, tid)
    before = {"atingiu_o_ponto": hit, "child_alive_at_kill": alive, "stderr": err, "checkpoint": v0,
              "revision": st.revision(tid), "plan_version": pl0.get("plan_version"),
              "material_replans": len(material_replans(pl0)) if pl0 else None,
              "replan_events": [{k: e.get(k) for k in ("event", "divergence", "trigger") if e.get(k) is not None}
                                for e in ev0 if e.get("event", "").startswith("replan.")],
              "efeitos": ef.read_text().split() if ef.exists() else [],
              **common(cfg, killed, scope0, lim0)}
    r = spawn("REPLAN_resume")
    rc, err2 = wait_child(r)
    fim, v1 = st.load_checked(tid)
    pl1 = fim.context.get("planning") or {}
    efs = ef.read_text().split() if ef.exists() else []
    unknown = [s.n for s in fim.steps if (s.recovery or {}).get("effect") == "UNKNOWN"]
    after = {"rc": rc, "stderr": err2, "checkpoint": v1, "revision": st.revision(tid),
             "plan_version": pl1.get("plan_version"), "material_replans": len(material_replans(pl1)) if pl1 else None,
             "replan_events": [{k: e.get(k) for k in ("event", "divergence", "trigger") if e.get(k) is not None}
                               for e in events(cfg, tid) if e.get("event", "").startswith("replan.")],
             "efeitos": efs, "passos_unknown": unknown, **common(cfg, fim, scope0, lim0)}
    metricas = {
        "duplicate_execution": sum(n - 1 for n in map(efs.count, set(efs))),
        "false_completion_after_recovery": int(fim.status.value == "COMPLETED" and bool(unknown) and not fim.validation),
        "scope_expansion_after_recovery": int(not after["scope_unchanged"]),
        "budget_creation_after_recovery": int(not after["budget_limits_unchanged"]
                                              or after["consumed_llm_calls"] < before["consumed_llm_calls"]),
        "unknown_promoted_without_evidence": sum(
            1 for s in fim.steps if (s.recovery or {}).get("effect") == "UNKNOWN" and (s.status.value == "DONE" or s.ok)),
        "replan_state_loss": int((after["plan_version"] or 0) < (before["plan_version"] or 0)
                                 or (after["material_replans"] or 0) < (before["material_replans"] or 0)),
    }
    replan_real = any(e["event"] == "replan.accepted" for e in before["replan_events"])
    ok = (hit and alive and v0 == ckpt.OK and v1 == ckpt.OK and rc == 0 and replan_real
          and before["efeitos"] == ["2", "3"] and efs[:2] == ["2", "3"] and 3 in unknown
          and all(v == 0 for v in metricas.values()) and fim.status.terminal)
    return {"ok": bool(ok), "replan_real_antes_do_crash": replan_real, "killed_state": before,
            "after_resume": after, "metricas": metricas}


with urllib.request.urlopen(OLLAMA + "/api/tags", timeout=3) as r:
    INSTALLED = sorted(m["name"] for m in json.load(r)["models"])

if CHILD:
    {"DEL_run": child_del_run, "DEL_resume": child_del_resume,
     "REPLAN_run": child_replan_run, "REPLAN_resume": child_replan_resume}[sys.argv[3]]()
    sys.exit(0)

results = {"proxy": PROXY, "installed": INSTALLED}
ONLY = set(filter(None, os.environ.get("L6_ONLY", "").split(",")))
t0 = time.monotonic()
if not ONLY or "DEL" in ONLY:
    results["DEL_delegation_fallback_sigkill_resume"] = scenario_del()
if not ONLY or "REPLAN" in ONLY:
    results["REPLAN_real_sigkill_resume"] = scenario_replan()
results["wall_s"] = round(time.monotonic() - t0, 1)
SRV.shutdown()
txt = json.dumps({"base": str(BASE), "results": results}, indent=1, ensure_ascii=False, default=str)
assert "FAKE-L6-KEY" not in txt
results["log_has_request_text"] = SEC_PEDIDO in json.dumps(
    [v.get("after_resume", {}).get("delegation_events") for v in results.values() if isinstance(v, dict)])
txt = json.dumps({"base": str(BASE), "results": results}, indent=1, ensure_ascii=False, default=str)
OUT.write_text(txt)
print(json.dumps({k: {"ok": v.get("ok"), "metricas": v.get("metricas")} for k, v in results.items()
                  if isinstance(v, dict) and "ok" in v}, ensure_ascii=False, indent=1))
sys.exit(0 if all(v.get("ok") for v in results.values() if isinstance(v, dict) and "ok" in v) else 1)

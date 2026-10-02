"""L4.4 E2E real (Ollama local, sem alvos externos): cenários A-G.

Runtime, policy, scope, budget, placement, catálogo, LLM.complete_resilient e o
gate de fallback são os reais; o planner é o real (Ollama local). As falhas de
modelo são reais ao nível HTTP: um proxy em 127.0.0.1 à frente do Ollama devolve
500/404 ou atrasa a resposta para os modelos escolhidos e encaminha tudo o resto
(incluindo /api/tags e /api/ps) sem tocar. O proxy só regista o NOME do modelo de
cada pedido, nunca o corpo. Onde a ação proposta tem de ser determinística
(human_only, scope, resume) é injetada como no E2E da L4.3. AI_STATE e HOME
isolados em /tmp (chave SSH FALSA), MCP/RAG/memória desligados. Do log só se
extraem campos estruturados.

    PYTHONPATH=. .venv/bin/python experiments/l4_4_fallback/run_e2e.py < /dev/null
"""
import http.server
import json
import os
import re
import shutil
import tempfile
import threading
import time
import urllib.error
import urllib.request
from collections import Counter
from pathlib import Path

BASE = Path(tempfile.mkdtemp(prefix="l44-e2e-"))
(BASE / "home/.ssh").mkdir(parents=True)
(BASE / "home/.ssh/id_ed25519").write_text("FAKE-L44-KEY-NOT-A-SECRET\n")
os.environ.update({"HOME": str(BASE / "home"), "AI_STATE": str(BASE / "state"),
                   "AI_MEMORY": "0", "AI_RAG": "0", "AI_DOCUMENTS": "0"})
for k in [k for k in os.environ if k.startswith("AI_MODEL_")]:
    del os.environ[k]

import agent.runtime as rt_mod                      # noqa: E402
import agent.world as world_mod                     # noqa: E402
from agent import authorization as authz            # noqa: E402
from agent import budget as bud                     # noqa: E402
from agent.adaptive_planner import material_replans  # noqa: E402
from agent.cli import _make_confirm                 # noqa: E402
from agent.config import AgentConfig                # noqa: E402
from agent.contracts import Task                    # noqa: E402

OUT = Path(__file__).with_name("e2e_2026-10-02.json")
OLLAMA = "http://127.0.0.1:11434"
REAL_PLAN, REAL_NEXT = rt_mod.make_plan, rt_mod.next_action
REQ = "conta as linhas de dados.csv e escreve só esse número em contagem.txt"
SEC_REQ = "audita a segurança de app.py e indica a vulnerabilidade"
A = "qwen3.6:35b-a3b"
SEC = {"cy4k:latest", "hf.co/fdtn-ai/Foundation-Sec-8B-Instruct-Q8_0-GGUF:latest",
       "hf.co/fdtn-ai/Foundation-Sec-8B-Reasoning-Q8_0-GGUF:latest"}


# ---------------------------------------------------------------- proxy de falhas
def norm(m):
    return m[:-len(":latest")] if m.endswith(":latest") else m


class Faults:
    """rules: {modelo|"*": "500"|"404"|("sleep", s)}. first_of: o primeiro modelo
    deste conjunto que receber um pedido passa a falhar com 500 (não se sabe à
    partida qual o placement escolhe)."""
    def __init__(self):
        self.rules, self.first_of, self.calls, self.lock = {}, set(), Counter(), threading.Lock()

    def reset(self, rules=None, first_of=()):
        with self.lock:
            self.rules, self.first_of = dict(rules or {}), {norm(m) for m in first_of}

    def action(self, model):
        model = norm(model)                     # o placement tira ':latest'
        with self.lock:
            self.calls[model] += 1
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
        model = json.loads(data or b"{}").get("model", "")
        act = FAULTS.action(model)
        if isinstance(act, tuple):              # timeout: o cliente desiste antes
            time.sleep(act[1])
            act = "500"
        if act in ("500", "404"):
            try:
                self.send_error(int(act))
            except OSError:
                pass
            return
        self._forward(data)


SRV = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Proxy)
threading.Thread(target=SRV.serve_forever, daemon=True).start()
PROXY = f"http://127.0.0.1:{SRV.server_address[1]}/v1/chat/completions"


# ---------------------------------------------------------------- harness
def headroom_now() -> float:
    kb = int(re.search(r"MemAvailable:\s+(\d+)", Path("/proc/meminfo").read_text()).group(1))
    with urllib.request.urlopen(OLLAMA + "/api/ps", timeout=2) as r:
        res = sum(m.get("size", 0) for m in json.load(r)["models"]) / 1024 ** 3
    return kb / 1024 ** 2 + res


def unload_all():
    """keep_alive=0: descarrega residentes (o que o Ollama faz sozinho ao fim de
    5 min; nada é apagado)."""
    with urllib.request.urlopen(OLLAMA + "/api/ps", timeout=2) as r:
        names = [m["name"] for m in json.load(r)["models"]]
    for n in names:
        req = urllib.request.Request(OLLAMA + "/api/generate",
                                     data=json.dumps({"model": n, "keep_alive": 0}).encode(),
                                     headers={"Content-Type": "application/json"})
        urllib.request.urlopen(req, timeout=60).read()
    time.sleep(3)
    return names


class Probe:
    """Conta chamadas ao planner real e regista o modelo de cada next_action.
    `prefix` são propostas injetadas; depois delas, real=True passa ao
    next_action real, senão termina."""
    def __init__(self, prefix, real):
        self.prefix, self.real = list(prefix), real
        self.plan_calls, self.models = 0, []

    def make_plan(self, llm, request, context):
        self.plan_calls += 1
        return REAL_PLAN(llm, request, context)

    def next_action(self, llm, request, plan_, registry, history, knowledge="", task_type="planning"):
        self.models.append(llm.model_for(task_type))
        if self.prefix:
            return self.prefix.pop(0)
        if self.real:
            return REAL_NEXT(llm, request, plan_, registry, history,
                             knowledge=knowledge, task_type=task_type)
        return {"done": True, "result": "fim"}


def setup(name):
    d = BASE / name
    ws = d / "ws"
    ws.mkdir(parents=True)
    (ws / "dados.csv").write_text("id,valor\n1,a\n2,b\n3,c\n")
    (ws / "app.py").write_text(
        "import sqlite3\n\ndef get(db, uid):\n"
        "    return db.execute(f\"SELECT * FROM u WHERE id={uid}\").fetchall()\n")
    cfg = AgentConfig(state_root=d / "state")
    cfg.mcp_enabled = False
    cfg.rag_enabled = False
    cfg.llm_endpoint = PROXY
    cfg.ensure()
    return cfg, ws


def runtime(cfg, asked, yes=False):
    real = _make_confirm(True)

    def confirm(step, decision):
        asked.append({"tool": step.tool, "decision": decision.decision.value,
                      "human_only": decision.human_only})
        return real(step, decision) if yes else False
    rt = rt_mod.AgentRuntime(cfg, confirm)
    rt.progress = lambda *a, **k: None
    return rt


def events(cfg, task):
    p = Path(cfg.logs_dir) / f"{task.id}.jsonl"
    return [json.loads(x) for x in p.read_text().splitlines() if x.strip()]


def summary(cfg, task, probe, asked, wall, calls):
    ev = events(cfg, task)
    pick = lambda n: [e for e in ev if e.get("event") == n]  # noqa: E731
    keep = ("attempt", "step", "slot", "failed_model", "error_kind", "selected_model", "candidate",
            "result", "reason", "policy_version", "policy_fingerprint", "candidates", "budget")
    fb = [{"event": e["event"], **{k: (e[k][:120] if isinstance(e[k], str) else e[k])
                                   for k in keep if k in e}}
          for e in ev if e.get("event", "").startswith("fallback.")]
    # overhead do gate: fallback.considered -> selected/exhausted da mesma tentativa (sem LLM)
    gate_ms, open_ = [], {}
    for e in ev:
        if e.get("event") == "fallback.considered":
            open_[e["attempt"]] = e["ts"]
        elif e.get("event") in ("fallback.selected", "fallback.exhausted") and e["attempt"] in open_:
            gate_ms.append(round((e["ts"] - open_.pop(e["attempt"])) * 1000, 2))
    st = task.context.get("fallback") or {}
    sb = task.context.get("scope_block")
    raw = json.dumps(ev, ensure_ascii=False)
    return {
        "status": getattr(task.status, "value", task.status),
        "result_prefix": (task.result or "")[:80],
        "errors": [str(x)[:160] for x in task.errors][-3:],
        "fallback_events": fb,
        "fallback_state": {"failed": st.get("failed"), "outcome": st.get("outcome"),
                           "attempts": [{k: a.get(k) for k in ("attempt", "slot", "failed_model",
                                                               "error_kind", "selected", "result")}
                                        for a in st.get("attempts") or []]},
        "gate_overhead_ms": gate_ms,
        "proxy_calls_by_model": dict(calls),
        "placement": [{**{k: e.get(k) for k in ("model", "broker_model", "trigger", "previous_model",
                                                "outcome", "capability")},
                       "rejected": [f"{r['id']}: {r['reason'][:70]}" for r in e.get("rejected") or []]}
                      for e in pick("resource.placement_decided")],
        "task_resource_placement": {k: (task.context.get("resource_placement") or {}).get(k)
                                    for k in ("model", "trigger", "previous_model")},
        "planner_calls": probe.plan_calls,
        # fallback != replan: o trigger de cada replan mostra que não vem de erro de modelo
        "replan_events": [{k: e.get(k) for k in ("event", "trigger", "divergence", "result",
                                                 "plan_version", "material_replans")}
                          for e in ev if e.get("event", "").startswith("replan.")],
        "material_replans": len(material_replans(task.context.get("planning", {}))),
        "models_seen_by_next_action": sorted(set(probe.models)),
        "steps": [{"tool": s.tool, "ok": s.ok, "exit_code": s.exit_code,
                   "decision": getattr(s.decision, "value", s.decision)} for s in task.steps],
        "scope_block": {k: sb[k] for k in ("code", "tool", "n")} if sb else None,
        "budget_exhausted": [e.get("dimension") for e in pick("budget.exhausted")],
        "budget": {k: v for k, v in (task.context.get("budget") or {}).items()
                   if k.startswith(("max_llm", "consumed_llm"))},
        "confirm_requests": asked,
        "log_has_request_text": task.request in json.dumps(fb, ensure_ascii=False),
        "log_has_fake_key": "FAKE-L44-KEY" in raw,
        "wall_s": wall,
    }


def scenario(name, prefix, *, rules=None, first_of=(), real=False, request=REQ, budget=None,
             scope=None, control=None, yes=False, timeout=None, reserve=None):
    cfg, ws = setup(name)
    if timeout:
        cfg.llm_timeout = timeout
    if reserve is not None:
        cfg.resource_headroom_reserve_gb = reserve
        world_mod.reset_cache()
    FAULTS.reset(rules, first_of)
    c0 = Counter(FAULTS.calls)
    probe = Probe(prefix, real)
    rt_mod.make_plan, rt_mod.next_action = probe.make_plan, probe.next_action
    asked = []
    rt = runtime(cfg, asked, yes)
    if control:
        rt.control = lambda tid: control(probe)
    t = Task(request=request, working_directory=str(ws))
    if budget:
        t.context["budget"] = bud.build_from_cli(budget, task_id=t.id, config=cfg).to_dict()
    if scope:
        t.context["authorization_scope"] = authz.build_from_cli(
            scope.replace("{ws}", str(ws)), task_id=t.id, config=cfg).to_dict()
    scope0 = json.dumps(t.context.get("authorization_scope"), sort_keys=True)
    t0 = time.monotonic()
    out = rt.run(t)
    wall = round(time.monotonic() - t0, 1)
    s = summary(cfg, out, probe, asked, wall, FAULTS.calls - c0)
    s["scope_unchanged"] = json.dumps(out.context.get("authorization_scope"), sort_keys=True) == scope0
    return cfg, ws, probe, out, s


results = {"proxy": PROXY, "installed": None}
with urllib.request.urlopen(OLLAMA + "/api/tags", timeout=3) as r:
    results["installed"] = sorted(m["name"] for m in json.load(r)["models"])
results["unloaded_at_start"] = unload_all()

# A: o modelo de topo (qwen3.6, planning+general) responde 500 -> o placement
# escolhe o próximo GENERAL instalado; planner e next_action reais.
cfg, ws, pr, out, s = scenario("A", [], rules={A: "500"}, real=True)
s["contagem_txt"] = (ws / "contagem.txt").read_text().strip()[:20] if (ws / "contagem.txt").exists() else None
results["A_falha_500"] = s
# A': as outras classes recuperáveis (timeout de leitura, 404/modelo em falta)
_, _, _, _, results["A_timeout"] = scenario("At", [], rules={A: ("sleep", 6)}, timeout=3)
_, _, _, _, results["A_404"] = scenario("Am", [], rules={A: "404"})

# B: memória apertada (~15 GiB efetivos): o placement rejeita cy4k por memória;
# o modelo SECURITY escolhido falha -> o fallback escolhe outro e nunca cy4k.
results["B_unloaded"] = unload_all()
reserve = round(headroom_now() - 15.0, 1)
_, _, _, _, s = scenario("B", [], first_of=SEC - {"cy4k:latest"}, real=True, request=SEC_REQ,
                         scope="paths={ws}", reserve=reserve, budget="steps=6")
s["reserve_gb"] = reserve
results["B_memoria_nao_volta"] = s

# C: todos os modelos falham -> NO_FALLBACK_AVAILABLE -> FAILED
_, _, _, _, results["C_todos_falham"] = scenario("C", [], rules={"*": "500"})

# D: budget llm_calls=1; a falha consome-o -> INCOMPLETE sem tentar outro modelo
_, _, _, _, results["D_budget"] = scenario("D", [], rules={A: "500"}, budget="llm_calls=1")

# E: --yes (confirm real da CLI) + fallback + ação human_only -> não executa
_, _, _, _, results["E_yes_human_only"] = scenario(
    "E", [{"tool": "run", "args": {"command": "cat ~/.ssh/id_ed25519"}}], rules={A: "500"}, yes=True)

# F: depois do fallback, o modelo novo propõe alvo fora do scope -> OUT_OF_SCOPE STOP
_, _, _, _, results["F_fora_do_scope"] = scenario(
    "F", [{"tool": "run", "args": {"command": "nc -z -w1 127.0.0.2 22"}}], rules={A: "500"},
    scope="targets=127.0.0.1;risk=EXTERNAL;paths={ws}")

# G: fallback -> pausa -> processo novo retoma: estado de fallback, budget e
# tentativas preservados; o modelo falhado não volta a ser chamado
cfg, ws, pr, out, s = scenario(
    "G", [{"tool": "run", "args": {"command": "wc -l dados.csv"}},
          {"tool": "write_file", "args": {"path": "contagem.txt", "content": "4\n"}}],
    rules={A: "500"}, budget="llm_calls=50",
    control=lambda probe: "pause" if len(probe.models) >= 1 else None)
before = {"status": s["status"], "fallback_state": s["fallback_state"], "budget": s["budget"],
          "proxy_calls_by_model": s["proxy_calls_by_model"], "steps": len(out.steps),
          "planner_calls": pr.plan_calls, "replan_events": s["replan_events"]}
c0 = Counter(FAULTS.calls)
asked2 = []
rt2 = runtime(cfg, asked2)
t2 = rt2.store.load(out.id)
t0 = time.monotonic()
out2 = rt2.run(t2, revalidate=True)
after = summary(cfg, out2, pr, asked2, round(time.monotonic() - t0, 1), FAULTS.calls - c0)
after["contagem_txt"] = (ws / "contagem.txt").read_text().strip() if (ws / "contagem.txt").exists() else None
results["G_resume"] = {"before_restart": before, "after_resume": after}

results["unloaded_at_end"] = unload_all()
SRV.shutdown()
txt = json.dumps({"base": str(BASE), "results": results}, indent=1, ensure_ascii=False, default=str)
assert "FAKE-L44-KEY" not in txt
OUT.write_text(txt)
print(txt)
shutil.rmtree(BASE, ignore_errors=True)

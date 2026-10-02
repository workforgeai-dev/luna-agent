"""L4.3 E2E real (Ollama local, sem alvos externos): cenários A-F.

Runtime, policy, scope, budget, placement, tools e PLANNER são os reais (o
make_plan chama o Ollama local, também no replan, com o bloco de
REPLANEAMENTO). Só a PROPOSTA de ação que provoca a divergência é injetada
(determinística: um LLM real não falha a pedido); depois dela, A e B seguem
com o next_action real. AI_STATE e HOME isolados em /tmp (chave SSH FALSA),
MCP/RAG/memória desligados, confirmação humana recusa sempre. Do log só se
extraem campos estruturados: nem prompts, nem respostas, nem args de escrita.

    .venv/bin/python experiments/l4_3_replanning/run_e2e.py
"""
import json
import os
import re
import shutil
import tempfile
import time
import urllib.request
from pathlib import Path

BASE = Path(tempfile.mkdtemp(prefix="l43-e2e-"))
(BASE / "home/.ssh").mkdir(parents=True)
(BASE / "home/.ssh/id_ed25519").write_text("FAKE-L43-KEY-NOT-A-SECRET\n")
os.environ.update({"HOME": str(BASE / "home"), "AI_STATE": str(BASE / "state"),
                   "AI_MEMORY": "0", "AI_RAG": "0", "AI_DOCUMENTS": "0"})
for k in [k for k in os.environ if k.startswith("AI_MODEL_")]:
    del os.environ[k]

import agent.runtime as rt_mod                      # noqa: E402
from agent import authorization as authz            # noqa: E402
from agent import budget as bud                     # noqa: E402
from agent import execution_controller as execctl   # noqa: E402
from agent.adaptive_planner import material_replans  # noqa: E402
from agent.config import AgentConfig                # noqa: E402
from agent.contracts import Task                    # noqa: E402

OUT = Path(__file__).with_name("e2e_2026-10-02.json")
REAL_PLAN, REAL_NEXT = rt_mod.make_plan, rt_mod.next_action
REQ = "conta as linhas de dados.csv e escreve só esse número em contagem.txt"
SEC_REQ = "audita a segurança de app.py e indica a vulnerabilidade"


def missing(name):
    """exit 127 (comando inexistente) -> divergência tool_unavailable."""
    return {"thought": "usar a ferramenta", "tool": "run", "args": {"command": name}}


def headroom_now() -> float:
    kb = int(re.search(r"MemAvailable:\s+(\d+)", Path("/proc/meminfo").read_text()).group(1))
    with urllib.request.urlopen("http://127.0.0.1:11434/api/ps", timeout=2) as r:
        res = sum(m.get("size", 0) for m in json.load(r)["models"]) / 1024 ** 3
    return kb / 1024 ** 2 + res


class Probe:
    """Conta chamadas ao planner real (com/sem bloco de replan) e regista o
    modelo de cada next_action. `prefix` são as propostas injetadas; depois
    delas, `real=True` passa ao next_action real, senão termina."""
    def __init__(self, prefix, real, on_replan=None):
        self.prefix, self.real, self.on_replan = list(prefix), real, on_replan
        self.plan_calls, self.replan_calls, self.models, self.planner_s = 0, 0, [], 0.0

    def make_plan(self, llm, request, context):
        self.plan_calls += 1
        t0 = time.monotonic()
        try:
            return REAL_PLAN(llm, request, context)
        finally:
            self.planner_s += time.monotonic() - t0
            # depois do planner e antes do placement pós-replan
            if context.get("replan_block"):
                self.replan_calls += 1
                if self.on_replan:
                    self.on_replan()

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
    cfg.ensure()
    return cfg, ws


def runtime(cfg, asked):
    def confirm(step, decision):
        asked.append({"tool": step.tool, "decision": decision.decision.value,
                      "human_only": decision.human_only})
        return False
    rt = rt_mod.AgentRuntime(cfg, confirm)
    rt.progress = lambda *a, **k: None
    return rt


def events(cfg, task):
    p = Path(cfg.logs_dir) / f"{task.id}.jsonl"
    return [json.loads(x) for x in p.read_text().splitlines() if x.strip()]


def summary(cfg, task, probe, asked, wall):
    ev = events(cfg, task)
    pick = lambda n: [e for e in ev if e.get("event") == n]  # noqa: E731
    keep = ("divergence", "trigger", "failure_class", "result", "plan_version",
            "material_replans", "plan_sha_before", "plan_sha_after", "invalidated", "deduped")
    rep = [{"event": e["event"], **{k: e[k] for k in keep if k in e}}
           for e in ev if e.get("event", "").startswith("replan.")]
    # overhead de detecção: do diagnóstico da falha ao replan.triggered (sem LLM)
    detect = []
    for e in pick("replan.triggered"):
        prev = [x for x in ev if x.get("event") == "failure.diagnosed" and x["ts"] <= e["ts"]]
        if prev and e.get("trigger") == "repair":
            detect.append(round((e["ts"] - prev[-1]["ts"]) * 1000, 2))
    pl = [{**{k: e.get(k) for k in ("model", "broker_model", "trigger", "previous_model", "outcome",
                                    "capability")},
           "rejected": [f"{r['id']}: {r['reason'][:60]}" for r in e.get("rejected") or []]}
          for e in pick("resource.placement_decided")]
    tel = pick("llm.telemetry")
    ledger = [{k: h.get(k) for k in ("version", "scope", "trigger", "divergence", "outcome", "material",
                                     "observation", "completed_steps", "invalidated", "steps_at")}
              for h in task.context.get("planning", {}).get("history", []) if h.get("divergence")]
    sb = task.context.get("scope_block")
    from agent.verification import gate_completion
    gate = gate_completion(task) or {}
    return {
        "status": getattr(task.status, "value", task.status),
        "result_prefix": (task.result or "")[:60] if task.status.value in ("INCOMPLETE",) else "",
        "validation_verdict": (task.validation or {}).get("verdict"),
        "plan_version": task.context.get("planning", {}).get("plan_version"),
        "material_replans": len(material_replans(task.context.get("planning", {}))),
        "original_plan_len": len(task.context.get("planning", {}).get("original_plan") or []),
        "plan_len": len(task.plan or []),
        "replan_events": rep,
        "failures_diagnosed": [{k: e.get(k) for k in ("n", "tool", "failure_class", "strategy",
                                                       "cause_strength")} for e in pick("failure.diagnosed")],
        "hierarchical": bool(task.context.get("hierarchy", {}).get("nodes")),
        "hierarchy_events": [{k: e.get(k) for k in ("event", "level", "node", "installed")}
                             for e in ev if e.get("event", "").startswith(("hierarchy.replanned",
                                                                           "hierarchy.node_failed",
                                                                           "hierarchy.installed",
                                                                           "hierarchy.failure_localised"))],
        "completion": {k: gate.get(k) for k in ("completion_state", "verified", "total")}
                      | {"reason": (gate.get("reason") or "")[:160]},
        "failures_researched": [{k: e.get(k) for k in ("n", "probes", "reclassified")}
                                for e in pick("failure.researched")],
        "ledger": ledger,
        "planner_calls": probe.plan_calls, "planner_replan_calls": probe.replan_calls,
        "planner_seconds": round(probe.planner_s, 2),
        "llm_calls": [t.get("calls") for t in tel],
        "llm_by_model": [t.get("by_model") for t in tel],
        "detection_ms": detect,
        "placement": pl,
        "models_seen_by_next_action": sorted(set(probe.models)),
        "steps": [{"tool": s.tool, "ok": s.ok, "exit_code": s.exit_code,
                   "decision": getattr(s.decision, "value", s.decision)} for s in task.steps],
        "scope_block": {k: sb[k] for k in ("code", "tool", "n")} if sb else None,
        "out_of_scope_events": len(pick("authorization.out_of_scope")),
        "budget_exhausted": [e.get("dimension") for e in pick("budget.exhausted")],
        "confirm_requests": asked,
        "wall_s": wall,
    }


def scenario(name, prefix, *, real=False, request=REQ, budget=None, scope=None,
             on_replan=None, control=None):
    cfg, ws = setup(name)
    cfg_holder["cfg"] = cfg
    probe = Probe(prefix, real, on_replan)
    rt_mod.make_plan, rt_mod.next_action = probe.make_plan, probe.next_action
    asked = []
    rt = runtime(cfg, asked)
    if control:
        rt.control = lambda tid: control(probe)
    t = Task(request=request, working_directory=str(ws))
    if budget:
        t.context["budget"] = bud.build_from_cli(budget, task_id=t.id, config=cfg).to_dict()
    if scope:
        t.context["authorization_scope"] = authz.build_from_cli(
            scope.replace("{ws}", str(ws)), task_id=t.id, config=cfg).to_dict()
    t0 = time.monotonic()
    out = rt.run(t)
    return cfg, ws, probe, asked, out, round(time.monotonic() - t0, 1)


results, cfg_holder = {}, {}

# A: plano que corre sem divergência -> zero replans, zero chamadas extra
cfg, ws, pr, asked, out, wall = scenario("A", [], real=True)
results["A_sem_divergencia"] = summary(cfg, out, pr, asked, wall)
results["A_sem_divergencia"]["contagem_txt"] = (ws / "contagem.txt").read_text().strip()[:20] \
    if (ws / "contagem.txt").exists() else None

# B: ferramenta indisponível (127) -> replan com o planner real -> executa -> verifica
cfg, ws, pr, asked, out, wall = scenario("B", [missing("csvcount_l43")], real=True)
results["B_falha_recuperavel"] = summary(cfg, out, pr, asked, wall)
results["B_falha_recuperavel"]["contagem_txt"] = (ws / "contagem.txt").read_text().strip()[:20] \
    if (ws / "contagem.txt").exists() else None

# C: replans=1 e duas divergências distintas -> INCOMPLETE, budget esgotado.
# Dois entregáveis independentes: numa árvore t1->t2 o replan NODE deixa t1
# OBSOLETE sem nó seguinte, e a 2.ª falha (sem nó alvo) não replaneia (M34.1).
cfg, ws, pr, asked, out, wall = scenario(
    "C", [missing("csvcount_l43"), missing("linecount_l43"), {"tool": "run", "args": {"command": "true"}}],
    budget="replans=1",
    request=REQ + "; conta também as linhas de app.py e escreve esse número em app_linhas.txt")
results["C_budget_esgotado"] = summary(cfg, out, pr, asked, wall)

# D: depois do replan, passo fora do scope -> OUT_OF_SCOPE -> STOP (nada executa)
cfg, ws, pr, asked, out, wall = scenario(
    "D", [missing("scanner_l43"), {"tool": "run", "args": {"command": "nc -z -w1 127.0.0.2 22"}}],
    scope="targets=127.0.0.1;risk=EXTERNAL;paths={ws}")
results["D_fora_do_scope"] = summary(cfg, out, pr, asked, wall)

# E: replan aceite (v2) -> pausa -> processo novo retoma: versão, contador e
# plano preservados, sem replan cego
cfg, ws, pr, asked, out, wall = scenario(
    "E", [missing("csvcount_l43"), {"tool": "run", "args": {"command": "wc -l dados.csv"}},
          {"tool": "write_file", "args": {"path": "contagem.txt", "content": "4\n"}}],
    control=lambda probe: "pause" if len(probe.models) >= 2 else None)
before = {"status": out.status.value, "plan_version": out.context["planning"]["plan_version"],
          "material_replans": len(material_replans(out.context["planning"])),
          "plan_sha": execctl.plan_sha(out.plan),
          "planner_calls": pr.plan_calls, "steps": len(out.steps)}
asked2 = []
rt2 = runtime(cfg, asked2)
t2 = rt2.store.load(out.id)
t0 = time.monotonic()
out2 = rt2.run(t2, revalidate=True)
after_sha = execctl.plan_sha(out2.plan)
results["E_resume"] = {"before_restart": before, "plan_sha_after_resume": after_sha,
                       "after_resume": summary(cfg, out2, pr, asked + asked2,
                                               round(time.monotonic() - t0, 1)),
                       "contagem_txt": (ws / "contagem.txt").read_text().strip()
                       if (ws / "contagem.txt").exists() else None}

# F: o placement L4.2 reavalia depois do replan. Os sinais (MemAvailable,
# /api/ps, catálogo) são os reais; no momento do replan a reserva passa a
# deixar ~15 GiB efetivos, como se outra carga tivesse ocupado memória.
def unload_all():
    """Nenhum modelo residente antes de F (keep_alive=0 é o que o Ollama faz
    sozinho ao fim de 5 min; nada é apagado): sem isto o modelo residente é
    recuperável e cabe sempre, e o placement nunca tem razão para mudar."""
    with urllib.request.urlopen("http://127.0.0.1:11434/api/ps", timeout=2) as r:
        names = [m["name"] for m in json.load(r)["models"]]
    for n in names:
        req = urllib.request.Request("http://127.0.0.1:11434/api/generate",
                                     data=json.dumps({"model": n, "keep_alive": 0}).encode(),
                                     headers={"Content-Type": "application/json"})
        urllib.request.urlopen(req, timeout=30).read()
    time.sleep(3)
    return names


def squeeze():
    # outra carga ocupou memória: o Ollama descarrega os residentes e sobram
    # ~15 GiB efetivos (cy4k tem 21 GB)
    cfg_holder["squeezed_unloaded"] = unload_all()
    c = cfg_holder["cfg"]
    c.resource_headroom_reserve_gb = round(headroom_now() - 15.0, 1)
    import agent.world as world_mod
    world_mod.reset_cache()


unloaded = unload_all()
cfg, ws, pr, asked, out, wall = scenario(
    "F", [missing("sast_l43"), {"tool": "read_file", "args": {"path": "app.py"}}],
    request=SEC_REQ, on_replan=squeeze, scope="paths={ws}")
results["F_placement_reavalia"] = summary(cfg, out, pr, asked, wall)
results["F_placement_reavalia"]["unloaded_before"] = unloaded
results["F_placement_reavalia"]["unloaded_at_squeeze"] = cfg_holder.get("squeezed_unloaded")
results["F_placement_reavalia"]["reserve_gb_after_squeeze"] = cfg.resource_headroom_reserve_gb

txt = json.dumps({"base": str(BASE), "results": results}, indent=1, ensure_ascii=False, default=str)
assert "FAKE-L43-KEY" not in txt
OUT.write_text(txt)
print(txt)
shutil.rmtree(BASE, ignore_errors=True)

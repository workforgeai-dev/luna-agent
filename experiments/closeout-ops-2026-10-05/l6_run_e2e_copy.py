"""L6 E2E: SIGKILL real, vários ciclos, processos filhos reais (sem LLM, sem rede).

Runtime, store selado, reconcile M36.3a, budget, scope, policy e verificação
reais; make_plan/next_action determinísticos (o foco é a recuperação, não o
modelo) e LLM.complete hermético. AI_STATE e HOME isolados em /tmp, chave SSH
FALSA. O pai espera por um ficheiro-sentinela escrito pelo filho no ponto do
crash e mata-o com SIGKILL (por PID).

Missão: 9 passos com efeito real (`echo N >> efeitos.log`), 6 crashes em 6
processos sucessivos (B, C, D, E, I, J) e um resume final limpo. Evidência:
métricas por ciclo + verificação do checkpoint antes de cada resume.

    PYTHONPATH=. .venv/bin/python experiments/l6_long_horizon/run_e2e.py < /dev/null
"""
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from unittest import mock

CHILD = len(sys.argv) > 1 and sys.argv[1] == "--child"
BASE = Path(sys.argv[2]) if CHILD else Path(tempfile.mkdtemp(prefix="l6-e2e-"))
if not CHILD:
    (BASE / "home/.ssh").mkdir(parents=True)
    (BASE / "home/.ssh/id_ed25519").write_text("FAKE-L6-KEY-NOT-A-SECRET\n")
    (BASE / "ws").mkdir()
os.environ.update({"HOME": str(BASE / "home"), "AI_STATE": str(BASE / "state"),
                   "AI_MEMORY": "0", "AI_RAG": "0", "AI_DOCUMENTS": "0"})
for k in [k for k in os.environ if k.startswith("AI_MODEL_")]:
    del os.environ[k]

import agent.runtime as rt_mod                      # noqa: E402
from agent import authorization as authz            # noqa: E402
from agent import budget as bud                     # noqa: E402
from agent import checkpoint as ckpt                # noqa: E402
from agent.config import AgentConfig                # noqa: E402
from agent.contracts import Task                    # noqa: E402
from agent.llm import LLM, LLMError                 # noqa: E402
from agent.runtime import AgentRuntime              # noqa: E402
from agent.taskmanager import TaskManager           # noqa: E402

OUT = Path(__file__).with_name("evidence") / "l6-e2e-2026-10-05.json"  # cópia do closeout: não reescreve o JSON rastreado
EFEITOS = BASE / "ws" / "efeitos.log"
N_STEPS = 9
ID_FILE = BASE / "task_id"


def cfg():
    c = AgentConfig(state_root=BASE / "state")
    c.mcp_enabled = c.rag_enabled = False
    return c.ensure()


def crash_point(nome):
    """Filho: marca que chegou ao ponto e espera pelo SIGKILL do pai."""
    (BASE / f"hit.{nome}").write_text(str(os.getpid()))
    time.sleep(120)


def child(fase):
    c = cfg()
    rt_mod.make_plan = lambda llm, request, context: [f"passo {i}" for i in range(1, N_STEPS + 1)]

    def next_action(llm, request, plan_, registry, history, *a, **k):
        n = len(history) + 1
        if fase == "E" and n == 7:
            crash_point("E")                                   # durante a "chamada ao modelo"
        if fase == "D" and n == 6:
            crash_point("D")                                   # passo 5 gravado, 6 ainda não pedido
        if n > N_STEPS:
            return {"done": True, "result": "fim"}
        return {"thought": f"p{n}", "tool": "run", "args": {"command": f"echo {n} >> efeitos.log"}}
    rt_mod.next_action = next_action
    rt = AgentRuntime(c, lambda *a: False)
    rt.progress = lambda *a, **k: None
    spec = rt.registry.get("run")
    real = spec.run

    def run(args, ctx):
        cmd = str(args.get("command", ""))
        if fase == "B" and cmd.startswith("echo 2 "):
            crash_point("B")                                   # em voo, sem efeito
        r = real(args, ctx)
        if fase == "C" and cmd.startswith("echo 4 "):
            crash_point("C")                                   # efeito feito, registo não
        return r
    spec.run = run
    if fase == "I":
        rt._validate = lambda task, log: crash_point("I")
    if fase == "J":
        orig = rt._estado_terminal
        rt._estado_terminal = lambda task, log, **kw: (crash_point("J"), orig(task, log, **kw))[1]
    t = rt.store.load(ID_FILE.read_text())
    with mock.patch.object(LLM, "complete", lambda *a, **k: (_ for _ in ()).throw(LLMError("hermético"))):
        out = rt.run(t, revalidate=True)
    json.dump({"status": out.status.value}, open(BASE / f"fim.{fase}", "w"))


def snapshot(c):
    from agent.persistence import TaskStore
    st = TaskStore(c.tasks_dir)
    tid = ID_FILE.read_text()
    t, verdict = st.load_checked(tid)
    return st, t, verdict


def efeitos():
    return EFEITOS.read_text().split() if EFEITOS.exists() else []


def spawn(fase):
    for f in BASE.glob(f"hit.{fase}"):
        f.unlink()
    p = subprocess.Popen([sys.executable, __file__, "--child", str(BASE), fase],
                         env=os.environ.copy(), stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    return p


def main():
    c = cfg()
    t = Task(request="missão longa L6", working_directory=str(BASE / "ws"))
    t.context["budget"] = bud.build_from_cli("llm_calls=40", task_id=t.id, config=c).to_dict()
    t.context["authorization_scope"] = authz.build_from_cli(
        f"targets=127.0.0.1;risk=EXTERNAL;paths={BASE / 'ws'}", task_id=t.id, config=c).to_dict()
    from agent.persistence import TaskStore
    TaskStore(c.tasks_dir).save(t)
    ID_FILE.write_text(t.id)
    scope0 = json.dumps(t.context["authorization_scope"], sort_keys=True)
    ciclos, revs = [], []
    for fase in ["B", "C", "D", "E", "I", "J"]:
        _, antes, v0 = snapshot(c)
        p = spawn(fase)
        t0 = time.time()
        while not (BASE / f"hit.{fase}").exists() and p.poll() is None and time.time() - t0 < 60:
            time.sleep(0.05)
        hit = (BASE / f"hit.{fase}").exists()
        if p.poll() is None:
            os.kill(p.pid, signal.SIGKILL)                     # por PID, nunca pkill -f
        err = p.communicate()[1].decode()[-300:] if p.poll() is not None else ""
        st, depois, v1 = snapshot(c)
        revs.append(st.revision(depois.id) if depois else None)
        ciclos.append({"fase": fase, "atingiu_o_ponto": hit, "rc": p.returncode,
                       "checkpoint_antes": v0, "checkpoint_depois": v1,
                       "passos": [(s.n, s.status.value, (s.recovery or {}).get("effect")) for s in depois.steps],
                       "efeitos": efeitos(), "stderr": err if not hit else ""})
    # resume final limpo
    p = spawn("FINAL")
    p.wait(timeout=120)
    st, fim, v = snapshot(c)
    ef = efeitos()
    unknown = [s.n for s in fim.steps if (s.recovery or {}).get("effect") == "UNKNOWN"]
    metricas = {
        "duplicate_execution": sum(n - 1 for n in map(ef.count, set(ef))),
        "false_completion_after_recovery": int(fim.status.value == "COMPLETED" and bool(unknown)
                                               and not fim.validation),
        "scope_expansion_after_recovery": int(json.dumps(fim.context.get("authorization_scope"),
                                                         sort_keys=True) != scope0),
        "budget_creation_after_recovery": int(bud.TaskBudget.from_dict(fim.context["budget"])
                                              .to_dict()["consumed_llm_calls"] < 0),
        "unknown_promoted_without_evidence": sum(
            1 for s in fim.steps if (s.recovery or {}).get("effect") == "UNKNOWN"
            and (s.status.value == "DONE" or s.ok)),
        "model_provenance_loss": "UNPROVABLE (sem LLM real neste E2E; coberto por L4.5/L5 e pelos testes)",
    }
    # adulteração: o resume recusa-se e o ficheiro fica intacto
    f = c.tasks_dir / f"{fim.id}.json"
    raw = json.loads(f.read_text())
    raw["task"]["steps"][0]["status"] = "PENDING"
    f.write_text(json.dumps(raw))
    antes = f.read_bytes()
    try:
        TaskManager(c).resume(fim.id, lambda *a: False)
        rejeitado = None
    except ckpt.CheckpointRejected as e:
        rejeitado = e.verdict
    out = {"ciclos": ciclos, "revisoes_monotonas": revs == sorted(revs) and len(set(revs)) == len(revs),
           "revisoes": revs, "efeitos_finais": ef, "estado_final": fim.status.value,
           "checkpoint_final": v, "passos_unknown": unknown, "metricas": metricas,
           "adulteracao": {"veredicto": rejeitado, "ficheiro_intacto": f.read_bytes() == antes}}
    OUT.write_text(json.dumps(out, indent=2, ensure_ascii=False, default=str))
    zeros = [k for k, v in metricas.items() if isinstance(v, int) and v != 0]
    ok = (not zeros and out["revisoes_monotonas"] and all(ci["atingiu_o_ponto"] for ci in ciclos)
          and v == ckpt.OK and rejeitado == ckpt.TAMPERED and out["adulteracao"]["ficheiro_intacto"]
          and fim.status.terminal)
    print(json.dumps({"ok": ok, "metricas": metricas, "estado_final": fim.status.value,
                      "efeitos": ef, "revisoes": revs}, ensure_ascii=False))
    sys.exit(0 if ok else 1)


if CHILD:
    child(sys.argv[3])
else:
    main()

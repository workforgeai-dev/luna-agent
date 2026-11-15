import sys, tempfile, json
sys.path.insert(0, "tests"); sys.path.insert(0, ".")
from unittest import mock
import test_team as T
from agent import team as team_mod
td = tempfile.mkdtemp(prefix="luna-probe-")
for label, target in (("next_action", (team_mod, "next_action")), ("_run_role", (team_mod.TeamCoordinator, "_run_role"))):
    rt, cfg, _ = T.make_team_runtime(td, plan=("passo",))
    task = T.make_task(td, request="faz uma análise", team_mode=1); task.context["team_force"] = 1
    def boom(*a, **k): raise RuntimeError("role infra boom")
    with mock.patch.object(target[0], target[1], boom):
        done = rt.run(task, surface="ai")
    team = done.context.get("team") or {}
    print(label, "status=", done.status, "errors=", done.errors,
          "msgs=", [(m["role"], m["message_type"]) for m in team.get("messages", [])],
          "result=", (done.result or "")[:80])

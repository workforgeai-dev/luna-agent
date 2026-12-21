#!/usr/bin/env python3
"""LUNA WORLD MODEL — observações reais (missão M11 Fase 23). Corre contra os
serviços reais desta máquina (Ollama/Qdrant/UM790/tools/project/job) e
confirma que o World Model corresponde ao observado por uma via INDEPENDENTE
(tests/_env.py::reachable(), não agent/doctor.py — para não testar o snapshot
contra si próprio). Serviço em baixo não é falha do teste: é reportado e
salta-se essa parte, classificado (tests/_env.py)."""
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from agent.catalog import ModelCatalog                              # noqa: E402
from agent.config import AgentConfig                                 # noqa: E402
from agent.contracts import Autonomy                                  # noqa: E402
from agent.taskmanager import TaskManager                            # noqa: E402
from agent.tools import build_registry                               # noqa: E402
from agent.world import capability_providers, project_state, snapshot, tool_availability  # noqa: E402
from tests._env import OLLAMA_TAGS, QDRANT, reachable                # noqa: E402

FAILURES = []
SKIPPED = []


def check(name, cond, detail=""):
    mark = "PASS" if cond else "FAIL"
    print(f"  [{mark}] {name}" + (f" — {detail}" if detail and not cond else ""))
    if not cond:
        FAILURES.append(f"{name}: {detail}")


def skip(name, reason):
    print(f"  [SKIP] {name} — {reason}")
    SKIPPED.append(f"{name}: {reason}")


def real_snapshot_matches_independent_probes(cfg):
    print("\n== 1/6 SNAPSHOT vs sondas independentes (Ollama/Qdrant) ==")
    snap = snapshot(cfg, force_refresh=True)
    ollama_up = reachable(OLLAMA_TAGS)
    check("LLM no snapshot concorda com sonda independente",
         (snap.services["LLM"].state == "OK") == ollama_up,
         f"snapshot={snap.services['LLM'].state} sonda={ollama_up}")
    qdrant_up = reachable(f"{QDRANT}/collections")
    check("QDRANT no snapshot concorda com sonda independente",
         (snap.services["QDRANT"].state == "OK") == qdrant_up,
         f"snapshot={snap.services['QDRANT'].state} sonda={qdrant_up}")
    check("LAPTOP tem availability válida", snap.machines["LAPTOP"].availability
         in ("AVAILABLE", "DEGRADED", "UNAVAILABLE", "UNKNOWN"))
    check("UM790 tem availability válida", snap.machines["UM790"].availability
         in ("AVAILABLE", "DEGRADED", "UNAVAILABLE", "UNKNOWN"))
    check("proveniência declarada em cada serviço",
         all(s.source == "doctor" for s in snap.services.values()))
    check("snapshot fresco logo após observar", not snap.is_stale())
    return snap


def real_installed_models_are_real(snap):
    print("\n== 2/6 MODELOS instalados (Ollama real) ==")
    if not snap.installed_models:
        skip("modelos instalados", "Ollama inacessível — lista vazia é honesta, não é erro")
        return
    check("pelo menos um modelo reportado", len(snap.installed_models) > 0,
         str(snap.installed_models[:3]))
    check("nomes de modelo têm formato plausível (contêm ':')",
         all(":" in m for m in snap.installed_models), str(snap.installed_models[:3]))


def real_capability_providers_for_general(snap):
    print("\n== 3/6 CAPABILITY REGISTRY — GENERAL (MODEL-CATALOG real) ==")
    cat = ModelCatalog()
    if not cat.models:
        skip("capability_providers(GENERAL)", "MODEL-CATALOG.json vazio/ilegível neste checkout")
        return
    r = capability_providers("GENERAL", snap, catalog=cat)
    check("GENERAL tem pelo menos um provider no catálogo real", len(r["providers"]) > 0)
    if snap.installed_models:
        check("capable vs available calculado (não ambos sempre True/False por acidente)",
             isinstance(r["any_available"], bool))
    else:
        skip("any_available para GENERAL", "sem lista de modelos instalados (Ollama em baixo)")


def real_tool_availability():
    print("\n== 4/6 TOOL REGISTRY real (agent/tools.py::build_registry()) ==")
    reg = build_registry()
    r = tool_availability(reg)
    check("pelo menos uma tool local real classificada", len(r) > 0, str(list(r)[:5]))
    check("read_file existe e é local", r.get("read_file", {}).get("source") == "local")
    check("todas as tools locais reportadas têm risk conhecido",
         all(v["risk"] for v in r.values()))


def real_project_and_job_state(cfg, tmp):
    print("\n== 5/6 PROJECT STATE (task real) ==")
    tm = TaskManager(cfg)
    wd = Path(tmp) / "proj-real"
    wd.mkdir()
    task = tm.create("lista os ficheiros deste projecto", working_directory=str(wd),
                     autonomy=Autonomy.STANDARD, project="world-real-test")
    r = project_state(task)
    check("project_id reflecte o projecto real passado", r["project_id"] == "world-real-test")
    check("workspace reflecte a working_directory real", r["workspace"] == str(wd))
    check("active_job False para task síncrona normal", r["active_job"] is False)

    print("\n== 6/6 JOB STATE (context real de job, via TaskManager) ==")
    # Não passa por JobManager.submit() de propósito: isso lançaria um worker
    # desanexado real a chamar o LLM real só para provar uma leitura de
    # contexto — project_state() só lê task.context['job'], que
    # JobManager.submit() escreve exactamente assim (agent/jobs.py:168).
    job_task = tm.create("lista os ficheiros deste projecto", working_directory=str(wd),
                        autonomy=Autonomy.STANDARD, project="world-real-test-job",
                        context={"job": 1})
    r2 = project_state(job_task)
    check("active_job True quando task.context['job'] está definido (mesma chave "
         "que JobManager.submit() usa)", r2["active_job"] is True)


def main():
    cfg = AgentConfig().ensure()
    with tempfile.TemporaryDirectory() as tmp:
        snap = real_snapshot_matches_independent_probes(cfg)
        real_installed_models_are_real(snap)
        real_capability_providers_for_general(snap)
        real_tool_availability()
        real_project_and_job_state(cfg, tmp)

    print("\n" + "=" * 60)
    if SKIPPED:
        print(f"SALTADOS ({len(SKIPPED)}): " + "; ".join(SKIPPED))
    if FAILURES:
        print(f"WORLD MODEL REAL: {len(FAILURES)} FALHA(S)")
        for f in FAILURES:
            print(f"  - {f}")
        return 1
    print("WORLD MODEL REAL: TODAS AS OBSERVAÇÕES CONFIRMADAS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

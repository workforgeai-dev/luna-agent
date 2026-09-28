# CURRENT REPOSITORY MAP — `~/ai` @ 0d800ff (M33), 2026-09-21

## Entrypoints
- `bin/ai` → `python3 -m agent.cli` (AI_STATE=$HOME/ai/state). Superfícies: `ai code content
  data docs research ops ia` via `bin/_surface.sh`; `bin/hack` / `bin/osint` standalone (com
  `job` case — achado do baseline §9 corrigido).
- `agent/cli.py` — dispatcher; `agent/launcher.py`/`launcher_cli.py` — sessão; `agent/doctor.py`
  — 11 checks de saúde; `agent/documents_cli.py`, `agent/memory_cli.py`, `agent/mcp_cli.py`.

## Camadas (agent/, 66 módulos ≈ 28,9k LOC, stdlib-only)
| Camada | Módulos |
|---|---|
| Intent/Routing | routing.py (fonte única), adaptive_planner.py, hierarchy.py (M28, 1365L) |
| Decisão | broker.py (Plan FAST/DEEP + exec_class), catalog.py + MODEL-CATALOG.json, decision_policy.py (M30), resources.py (M21) |
| Modelos | llm.py (OpenAI-compat → Ollama; overrides por task-type), config.py (slots + env) |
| Execução | runtime.py (1567L), execution_controller.py (M17 budgets), jobs.py (bg + confirmação single-use), persistence.py |
| Policy | policy.py (PolicyEngine), contracts.py (RiskLevel/Autonomy/Decision), tools.py (FROZEN core + build_registry) |
| Contexto | context.py (Context Compiler), knowledge.py (RAG provider), memory.py + memory_governance.py, documents.py, skills (M15) |
| Multi-agente | team.py (TeamCoordinator, 701L), executive.py (535L), subagents.py (compat scaffold) |
| Epistémica | epistemic.py (M12: FACT…CONFLICTING, TTL por tipo), causal_evidence.py (M33), world.py (M27), entities.py |
| Investigação | research.py (M25, 1422L), proactive (M24), outcome_learning.py (M20), failure_intelligence.py (M19) |
| Evolução controlada | evolution.py (M31, 1074L), experiment.py (M32, 1124L) |
| Media | mediatools.py (percepção: probe/convert/transcribe/frames/describe), modality.py |
| MCP | mcp/ (client, manager, toolprovider), mcp/registry.json (7 servers, só echo enabled) |
| Observability | logging.py (EventLog), doctor.py |

## Stores (state/, JSONs atómicos — NÃO apagar)
`tasks/` (111), `logs/` (112), `projects/` (92), `control/` (32), `documents/`, `checkpoints/`,
`remote_jobs/` + `research/objectives.json`, `watches/watches.json`, `world/entities.json`,
`policies/decisions.json`, `evolution/proposals.json`, `experiments/experiments.json`.

## Testes
114 ficheiros em `tests/` (unit + golden_workloads + e2e + next_generation_benchmark;
benchmark_* por missão M24–M33). Última corrida desta auditoria (AI_STATE isolado, sem
loopback LLM): 2500 passed / 8 failed (ConnectionRefused — sandbox) / 21 skipped.

## Fora de ~/ai (relacionados)
`~/brain` (journal/plans/inbox), `~/nuclei-templates`, `~/ai/.cache/ollama` (modelos 21 GB),
UM790 (192.168.1.199: Qdrant/sparse/rerank + sd.cpp), USB Tails/arsenal (sda).

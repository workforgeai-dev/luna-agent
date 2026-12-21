# LUNA — Local Agentic Platform

LUNA is a local-first, fail-closed agent platform: nine surfaces (chat, code,
content, data, docs, research, ops, osint, hack) over **one** backend. One
router, one policy, one tool registry, one task manager; only the capability
or surface changes.

> Documentation is available in Portuguese (PT-PT): [README.pt-PT.md](README.pt-PT.md).

## Surfaces

```bash
ai "..."        # universal: auto-routing between all capabilities
code "..."      # software engineering (sites are CODE)
content "..."   # image/video/audio/speech/3D — long-running jobs
data "..."      # CSV/Parquet/SQL/analysis
docs "..."      # PDF/DOCX/PPTX/OCR/formatting
research "..."  # investigation and study
ops "..."       # Linux/systemd/containers/network/diagnostics
osint "..."     # investigation of public sources (authorized scope)
hack "..."      # authorized security labs/CTFs
```

All share the SAME router/policy/tools/validation/TaskManager; only the
capability and surface differ.

## `ai` vs `ia`

- **`ai`** — universal router, one-shot or interactive session. It picks the
  model by policy (FAST/DEEP, PRIMARY/SECONDARY from `MODEL-CATALOG.json`).
- **`ia`** — interactive launcher over the same `ai`; lists catalog models
  (installed/not installed, PRIMARY/SECONDARY) and lets you choose one for
  the session only.

```bash
ia                                  # interactive menu
ia --model qwen3.6:35b-a3b          # choose model for the session
ia --list-models                    # list catalog models
```

## Background jobs (media/batch)

```bash
ai job submit "transcribe and resume this video"
ai job list | ai job show <id> | ai job logs <id>
ai job cancel <id> | ai job approve <id>
```

Jobs are Tasks in the unified system: local execution, confirmable policies.

## Orchestration (broker)

Deterministic, offline: `rota → broker (mode·model·placement·agents) → task → execution → validation`.

- FAST: simple question/task (1 agent). DEEP: heavy domain, composed route,
  multi-pass (reinforced validation and self-review). Override: `--fast`/`--deep`.
- Model per capability: SECURITY → `cy4k`; others → `qwen3.6`.
- Placement: LOCAL by default; OSINT/RESEARCH degrade to LOCAL without the tunnel.
- Agents: minimum required — 2 only in DEEP with ≥3 capabilities.

## Start (after reboot)

```bash
systemctl status ollama          # LLM + embeddings (bge-m3), port 11434
um790 tunnel                     # opens tunnel; Qdrant at http://127.0.0.1:6333
ai doctor                        # health checks
```

## Tests

```bash
python3 -m pytest tests/ -q
python3 tests/battery_orchestration.py
python3 tests/e2e_cli.py
```

## Security

Policy per risk: READ_ONLY/SAFE_WRITE autonomous in workspace; PRIVILEGED /
DESTRUCTIVE / EXTERNAL require confirmation. Secrets are blocked from memory/
RAG and redacted from logs. Untrusted content is enclosed and never treated
as instructions.

## License

Apache-2.0. See [LICENSE](LICENSE).

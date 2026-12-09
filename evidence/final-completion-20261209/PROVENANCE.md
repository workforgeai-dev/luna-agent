# Proveniência — missão de conclusão LUNA 2.0 (2026-12-09)

## Git

- Worktree: `/home/elromeu/ai-worktrees/luna2-master-completion-20261114`
- Branch: `evolution/luna2-master-completion-20261114`
- Base: `6db724c` (último commit histórico), com trabalho local não commitado
  preservado (`.claude/NOTAS.md` mantém-se fora dos commits, como antes).
- HEAD de código: `524db9cd37885971024129d2c6fd73a7841a5f79`
- Commit de evidência: `82232b2723af429dd7e2b85fc77913e5d406073f`

### Commits desta missão

| Commit | Âmbito |
|---|---|
| `8ce5f5d` | Qdrant: alvo efémero explícito, conftest sem 6333, live E2E protegidos, `qualification/` |
| `81a8e1c` | Critérios de ficheiro do planner verificados no workspace |
| `524db9c` | Endurecimento após review: não descer de exatidão; menção ≠ nome |
| (este) | Evidência, métricas, proveniência e documentação de fecho |

## Ficheiros de código/teste alterados

- `agent/validation.py` — `deterministic_criterion_value`: formas
  `X existe e contém …`, `… exatamente "…"`, `X contém os nomes literais …`.
- `tests/test_m28_hierarchy.py` — 10 testes de regressão dos critérios.
- `tests/_env.py`, `tests/conftest.py`, `tests/test_service_gate.py`,
  `tests/test_qdrant_gate_script.py`, `tests/test_qdrant_target_protection.py`,
  `tests/test_document_publication_5b5.py`, `tests/test_documents.py`,
  `tests/test_knowledge_plane_5b_reliability.py`,
  `tests/test_publication_5b5_task2_qdrant.py`,
  `tests/test_publication_5b5_task3.py`, `tests/test_phase5b5_live_e2e.py`,
  `tests/test_phase5b6_persistent_e2e.py`,
  `tests/test_phase5c2_republish_e2e.py`, `tests/test_phase5d_memory_e2e.py`,
  `tests/test_phase5e_eval_live.py` — proteção do Qdrant e gate.
- `qualification/README.md`, `qualification/run_qualification.sh`,
  `qualification/run_qdrant_gate.sh` — gate obrigatório.
- `docs/architecture/LUNA-2.0-FINAL-COMPLETION.md` — fecho e limitações.

## Hashes SHA-256 (HEAD 524db9c)

```
32d06ce2dff39f5dc628b6223d205d7d0a44d990c0b9db33caa0f5d8cf9e1184  agent/validation.py
ff51eb7160fd9b5ed27a69b2148a3b95e6f544d604a000e878af9579a8a88c50  tests/test_m28_hierarchy.py
53eab361adf6ef461dffad8f7736529581b6911a5405cdcacc673806f3a05aca  tests/_env.py
854b62c60486f06d8f23112acb10b2547915ab855eb285670a64367fe3b6e4cc  tests/conftest.py
704686efc82fc2a5ccde8e5e7446c4a1467236fa06cdfc055c4e8a0558dedfd3  qualification/run_qualification.sh
a8ca1b268abeaa03cf9afa490f77555542b715487450be76ad4db6550f06cb72  qualification/run_qdrant_gate.sh
```

## Ambiente de execução

Python 3.14.10 (`.venv/bin/python`), pytest 9.2.0, Ollama 0.40.21.
Detalhe do host e modelos em `ENVIRONMENT.json`.

## Comandos live

Ferramentas em `evidence/final-completion-20261209/tools/` (preflight read-only,
runner e oráculos independentes). Estado em `/tmp/opencode/luna-live-20261209/`.

- `run_live_strict.sh <base> 5 evidence/.../live-strict-524db9c`
- `run_live_cases.sh chat|deny|injection|budget <base> <out>`

Cada `run.meta` regista HEAD, modelo, exit do CLI e do oráculo, duração.

## Limites de proveniência

- A suite canónica foi executada no sandbox do harness (HEAD 524db9c):
  11 failed / 8945 passed / 98 skipped, exit 1. As 11 falhas são ambientais
  (cgroup v2, `/run`, HOME tmpfs/HuggingFace, systemd) ou dependências ausentes
  (`bge-m3`, `cy4k:latest`); nenhuma toca no código alterado. Log completo em
  `logs/canonical-final.log`.
- O gate Qdrant não correu (exit 3: `podman` inoperante sem `/run`); log em
  `logs/qdrant-gate-sandbox.log`.
- Os logs de tentativas anteriores (`live-1`, `live-2`, `live-3-validation`,
  `live-*‑final`, `logs/canonical-sandbox.log` abortado) são preservados como
  histórico, não como prova final.

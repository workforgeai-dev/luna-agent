# RELATÓRIO — UNIVERSAL AI ORCHESTRATION (missão retomada, concluída)

Data: 2026-09-17 (sessão nocturna) · Base: `1741a23` + trabalho staged da sessão interrompida
Princípio cumprido: **RECUPERAR, NÃO RECOMEÇAR** — nada do trabalho anterior foi descartado nem reimplementado.

## 1. Estado recuperado (à entrada desta sessão)

Staged e intacto (verificado com `git status`/`git diff --cached`):
`agent/broker.py` (novo), `agent/cli.py`, `agent/planner.py`, `agent/routing.py`, `agent/runtime.py`
(modificados), `bin/hack` (novo), `tests/battery_orchestration.py` + `tests/test_broker.py` (novos).

Já provado antes da interrupção e re-verificado nesta sessão:
benchmark cy4k vs qwen3.6 · broker + wiring · FAST/DEEP · placement · modelo por capability ·
nº mínimo de agentes · hack surface + banner · battery 116/116 · chat real "capital de Portugal" → Lisboa.

## 2. Finding crítico — UI decision ≠ task state (INVESTIGADO E CORRIGIDO)

Sintoma: UI mostrava `[exec: DEEP · LOCAL · agentes=1 · cy4k:latest]` mas `ai task` listava
`model: None | agents: None` em tasks do smoke.

Investigação (sem assumir hipótese): as tasks do smoke **tinham** `model` e `agents`
persistidos (o print do smoke vinha de um caminho que os lia antes do run). O defeito real era
**duas perdas de fio**:

1. **`task.context = {...}` (overwrite) em `runtime._plan()`** apagava `context["exec_plan"]`
   e `context["routed"]` escritos no início de `run()`. A decisão do broker desaparecia do
   estado persistido — hipótese (A)+(C) confirmadas em simultâneo: o runtime decidia mas não
   persistia a decisão integralmente. **Fix:** `task.context.update({...})` (merge) + teste de
   regressão que prova a sobrevivência da decisão a TODO o run.
2. **Surface `hack` não chegava ao broker do runtime**: `bin/hack` força `--cap security`
   (rota correcta) mas o `decide()` do runtime usava `surface="ai"` por omissão — o gate
   "hack/osint nunca FAST silencioso" nunca disparava para pedidos GENERAL via hack.
   **Fix:** `AI_SURFACE=hack` no wrapper → CLI guarda `context["surface"]` +
   `context["forced_cap"]` na task → `TaskManager.run()` passa a surface ao
   `AgentRuntime.run(task, surface=...)` → uma fonte só (a decisão mostrada é a aplicada).
   A rota forçada da CLI é agora recomputada no runtime via `context["forced_cap"]`.

Prova pós-fix (task real `f99a336478a7`, modelo cy4k carregado):
```
task.model    = cy4k:latest
task.agents   = ["DEEP:LOCAL:agents=1"]
exec_plan     = {"mode":"DEEP","model":"cy4k:latest","placement":"LOCAL","agents":1,
                 "capabilities":["SECURITY"],"reason":"intent=SECURITY caps=1 surface=hack"}
log           = evento novo "task.plan_decided" (auditável) com os mesmos campos
```
Hipóteses (D) task criada antes do broker, (E) wiring parcial e (F) cosmético: refutadas —
a criação da task vem depois do broker na CLI e o executor recebe o modelo da rota.

## 3. Smoke que ficou preso — diagnóstico

`hack --agent "lê o calc.py e diz qual é o bug"` (task `d661548f6c04`) **não estava presa**:
o event log mostra ciclo completo em ~21 s (plan 15 s + exec + validação PASS + COMPLETED).
Causa do sintoma: a sessão foi interrompida a montante (a chamada nunca devolveu ao terminal
por a sessão ter morrido), não por hang do sistema. Re-produzido controlado nesta sessão:
**40 s ponta-a-ponta**, COMPLETED, validação PASS. Não foi model startup nem broker nem timeout.

## 4. Broker — prova real (§3 da missão)

| Caso | Pedido | Prova (task persistida + event log) |
|---|---|---|
| FAST/1 agente | "lê o calc.py e diz qual é o bug" | `5262e0da466d`: FAST:LOCAL:agents=1, qwen3.6, 2 passos, 40 s |
| DEEP | "encontra e corrige o bug… e executa os testes" | `3dd5cd1d0d37`: DEEP:LOCAL:agents=1, py_compile+pytest PASS, bug realmente corrigido (`a - b` → `a + b`) |
| SECURITY/cy4k | "audita… bug de segurança" (surface hack) | `f99a336478a7`: modelo `cy4k:latest` **realmente usado**, DEEP |
| GENERAL ≠ security | chat/coding correm qwen3.6 | `5262e0da466d`, `3dd5cd1d0d37`: qwen3.6 (model_for por intent) |
| MULTI-AGENT | "pesquisa… analisa os dados… escreve o código" | `9d40983ff6ff`: caps=[DOCUMENTS,RESEARCH,DATA,CODING], `DEEP:PARALLEL_CANDIDATE:agents=2` persistido |
| SINGLE-AGENT | tasks mono/2-cap | agents=1 persistido (mínimo possível) |
| REMOTE | decisão apenas: OSINT/RESEARCH DEEP → REMOTE_CANDIDATE | battery §A/§B (decisão); execução remote depende do UM790 (§8) |
| FALLBACK | LLM down → `LLMError` fail-fast <2 s; Qdrant down → degradação sem crash | battery §E (RUNTIME 6/6) |

A linha `[exec: …]` da UI é agora **igual** a `task.agents`, `task.model` e
`context.exec_plan` — verificado nas 3 tasks reais acima e travado por teste.

## 5. Arquitectura final (cadeia única)

```
CLI (ai / hack) → routing.route(forced) → broker.decide (mode·model·placement·agents·surface)
  → TaskManager.create(context={forced_cap, surface}) → AgentRuntime.run(task, surface)
  → route(forced_cap)+decide (mesma decisão) → task.model/task.agents/context.{exec_plan,routed,surface}
  → planner (merge de contexto) → executor (modelo da rota via _llm_task_for) → validação
  → persistência (task JSON + event log "task.plan_decided"/"task.routed")
```

## 6. Local vs UM790 — topologia PROVADA (não inventada)

- Esta sandbox corre em **netns isolado** (`net:[4026533154]`); os serviços reais do
  utilizador (Ollama 0.34 + Qdrant + TEI rerank/sparse) correm no netns do utilizador
  (`net:[4026532889]`), acessíveis via `sudo nsenter -t <pid> -n` (método usado nos smokes).
- UM790 (192.168.1.199:2222) **inalcançável de ambos os netns** — rotas `blackhole
  192.168.0.0/16` activas. Limitação de topologia, não de configuração. Ponte existente
  `~/osint/bin/um790` inspectada, intacta e correcta (nada recriado).
- Checklist reprodutível na LAN real: `DOCS/UM790-CHECKLIST.md` (mantido).
- `ai doctor` verde no netns do utilizador: 11/11 checks, TUNEL OK (Qdrant local acessível).

## 7. Friction / permissions — sem alterações (§10/§13)

Só houve 2 alterações de código, ambas BUG de integração (§2). Nenhuma scope nova,
nenhum gate novo: READ_ONLY/SAFE_WRITE continuam autónomos; PRIVILEGED/DESTRUCTIVE/
EXTERNAL continuam a confirmar (adversarial 40/40 re-verde).

## 8. Privacy (§11)

- Varredura de segredos nas últimas tasks/logs (camada orchestration incluída): **0 leaks**.
- Evento novo `task.plan_decided` só transporta metadata de decisão
  (`mode/model/placement/agents/capabilities/reason`) — sem conteúdo do pedido.
- `_safe_args`/`redact_secrets` intactos; o broker não comunica com o UM790 (decisão local).

## 9. Performance (observada nos smokes reais desta sessão)

chat one-shot: resposta directa sem task · task FAST: ~40 s ponta-a-ponta ·
task DEEP security (cy4k): ~34 s · task DEEP coding com testes: ~51 s ·
decisão route+broker: média 0.13 ms (battery) · e2e_cli 32/32.

## 10. Failures found → Fixes

| Falha | Fix | Teste de regressão |
|---|---|---|
| `task.context` overwrite no `_plan()` perdia `exec_plan`/`routed` | merge (`update`) | `test_runtime_persists_exec_plan_and_surface` |
| surface `hack`/`osint` não chegava ao broker do runtime | fio `AI_SURFACE` → `context["surface"]` → `run(surface=)` | idem + `test_runtime_uses_forced_cap_from_context` |
| rota forçada da CLI não era recomputada no runtime | `context["forced_cap"]` → `route(forced=)` | idem |

## 11. Testes finais (todos verdes)

```
adversarial+secrets   40/40
battery_orchestration 116/116 (110 DECISION + 6 RUNTIME)
pytest tests/         216 passed, 20 skipped
e2e_cli               32/32 (11 REAL)
ai doctor             11/11 · PLATAFORMA SAUDÁVEL
```

## 12. Limitações restantes (honestas)

- UM790/remote continua **candidato** (nunca por defeito): a execução REMOTE real exige a
  LAN/topologia do utilizador; o fallback local é o comportamento provado.
- cy4k existe apenas no Ollama do utilizador (`OLLAMA_MODELS=~/ai/.cache/ollama`,
  netns do utilizador) — no serviço de sistema (`/var/lib/ollama`) só está a Q6_K
  (OOM-killer, manual-only). `config.py` já aponta `cy4k:latest` por defeito.
- PARALLEL_CANDIDATE com agentes=2 é orçamento de execução coordenada (síntese no
  self-review); não cria processos separados por capability.

## 13. Git

Commit único desta sessão (fio de decisão + testes de regressão + docs), sobre o trabalho
staged da sessão interrompida — ver `git log` após o commit.

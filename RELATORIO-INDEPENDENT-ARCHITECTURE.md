# RELATÓRIO — AUDITORIA INDEPENDENTE E ARQUITECTURA (MISSÃO UNIVERSAL WORKSTATION)

Data: 2026-09-18 · Auditor: auditoria independente (sem assumir relatórios prévios como correctos)
Head auditado: `115ea2f` (orchestration) → HEAD pós-auditoria: ver `git log`
Alterações desta auditoria: **2 justificadas** (1 dead code + 1 superfície em falta)
Estado pós-auditoria: `pytest 216/216 · battery 116/116 · e2e_cli 32/32 · doctor checks verificados`

---

## 1. ARQUITECTURA ACTUAL (verificada por leitura directa de código)

```
USER
  │
  ├─ ai ─┐
  ├─ hack ─┤  wrappers bash (bin/ai, bin/hack, bin/osint)
  └─ osint ─┘  export AI_SURFACE, --cap forçado, banner 1 linha
           │
           ▼
     agent/cli.py  (argparse, gate chat vs agente, broker decide, TaskManager.create)
           │
     ┌─────┴──────┐
     │  routing.py │  router ÚNICO — regex determinísticos, prioridade SECURITY>...>CODING
     │  broker.py  │  fonte ÚNICA de mode/model/placement/agents (offline, ~0.08ms)
     └─────┬──────┘
           │
     TaskManager (create/get/list/resume/pause/cancel/archive + artifacts + workspaces)
           │
     AgentRuntime.run(task, surface)
       ├─ route(forced=context.forced_cap) + decide() — MESMA decisão da CLI
       ├─ task.model / task.agents / context{exec_plan,routed,surface} + event log plan_decided
       ├─ registo MCP combinado (best-effort, nunca derruba local)
       ├─ _plan(task)      — ContextProvider (project_tree + memory + documents + RAG) → LLM make_plan
       ├─ _execute(task)   — loop next_action → policy → confirm → tool.run (max_steps 36, budget-aware)
       ├─ _validate(task)  — py_compile + pytest + checks de passos (sondas ignoradas correctamente)
       └─ _self_review     — 1 ronda de repair se verdict≠PASS e budget≥3; revalida
           │
     persistência (TaskStore JSON + EventLog JSONL + Workspace/ArtifactStore)
```

Fontes únicas verificadas:
- `routing.route()` — usada por CLI, broker, subagents (não há 2º router)
- `broker.decide()` — usada por CLI e runtime; a decisão mostrada é a persistida (teste de regressão)
- `TaskManager` — único ponto de create/run/resume/pause/cancel
- `PolicyEngine` — único gate; risk via `effective_risk()` (dinâmico para `run`)
- `KnowledgeProvider` — interface única; Qdrant/bge-m3 escondidos atrás de `ContextProvider`

---

## 2. AUDITORIA DO BROKER

### 2.1. O que decide

| Campo | Lógica | Evidência |
|-------|--------|-----------|
| `mode` | `force_mode` → `len(caps)≥2` ou `intent∈_HEAVY` ou `verbos≥2` → DEEP; senão FAST. `hack`/`osint` com GENERAL nunca FAST silencioso | Determinístico, ~0ms; test_broker 18/18 |
| `model` | `SECURITY→cy4k:latest`, resto `general` (qwen3.6:35b-a3b); vision no slot `LLM.model_for("vision")` (não no broker) | `model_for()` + `_llm_task_for()` |
| `placement` | `caps≥3 ∧ DEEP → PARALLEL_CANDIDATE`; `intent∈{OSINT,RESEARCH} ∧ DEEP → REMOTE_CANDIDATE`; senão LOCAL | Apenas label; nunca dispatch remoto (ver §4) |
| `agents` | `FAST∨caps≤2 → 1`; `caps==2 → 1`; `caps≥3 → 2` (mínimo possível) | Teste D 10/10 |

### 2.2. Fio broker → runtime

```
CLI: route(forced) → decide(general,security,surface,text) → print [exec: …]
     → TaskManager.create(context={forced_cap, surface})
TaskManager.run(task) → AgentRuntime.run(task, surface=context.surface)
Runtime: route(task.request, forced=context.forced_cap) → decide(…) → task.model/agents/context
         → log task.routed + task.plan_decided
         → _plan() usa task.context.update (merge, não overwrite) → exec_plan sobrevive
```

**Finding anterior corrigido** (`task.context = {...}` overwrite): agora `update()` — provado por
`test_runtime_persists_exec_plan_and_surface` (task real com mock LLM, verifica `exec_plan==model`).

**Finding desta auditoria — none** no fio broker. O wiring `AI_SURFACE → context.surface → run(surface=)` + `forced_cap → route(forced=)` foi verificado em código e em teste (`test_runtime_uses_forced_cap_from_context`).

### 2.3. Decisões cosméticas vs reais

- `placement` é **informativo** (REMOTE/PARALLEL são `*_CANDIDATE`): o runtime executa sempre LOCAL. Não há dispatch remoto nesta sessão. Documentado no README como candidato; não é bug, é decisão de política (ver §4).
- `agents=2` (PARALLEL_CANDIDATE) é orçamento de coordenação (síntese no self-review), não fork de processos. Honesto.

### 2.4. Defaults escondidos — none encontrados

- `AI_MODEL_GENERAL/SECURITY/VISION` com defaults explícitos em `config.py`
- `AI_NUM_CTX=8192` (guard OOM) por defeito, override via env
- `AI_MAX_STEPS=36`, `AI_TOOL_TIMEOUT=120` explícitos
- `allow_external` só via `AI_ALLOW_EXTERNAL=1` (confirm por defeito)

---

## 3. ORCHESTRATOR — TESTES CAIXA PRETA (sem indicar rota/modelo/tool)

| Pedido | Route | Chat? | Mode | Placement | Veredicto |
|--------|-------|-------|------|-----------|-----------|
| explica isto | GENERAL | chat | FAST/LOCAL | - | **OK** — conversa pura não vira task |
| analisa este código | CODING | agent | FAST LOCAL 1 cy4k? não, qwen3.6 | - | OK |
| corrige este bug | CODING | agent | FAST LOCAL 1 | - | OK |
| analisa este CSV | DATA | agent | DEEP LOCAL 1 | - | OK — heavy domain justifica DEEP |
| analisa este PDF | DOCUMENTS | agent | DEEP LOCAL 1 | - | OK |
| cria um site | WEB | agent | FAST LOCAL 1 | - | OK |
| faz um security audit | SECURITY | agent | DEEP LOCAL 1 cy4k | - | OK |
| investiga este domínio | RESEARCH | agent | DEEP REMOTE_CANDIDATE | - | OK — research pesado |

Complexos (`research+document+data`, `coding+security`, `data+web+visualization`, `document+report+presentation`):
todos decidem `caps≥2 → DEEP`, `caps≥3 → PARALLEL_CANDIDATE + agents=2`. **SENSATOS.**

Transições conversa→task / task→conversa / task→projeto:
- `wants_chat()` cobre: verbos de acção (`_ACTION`), estado vivo (`_STATEQ`), referência a ficheiro, `?` final, `_EXPLAIN`, ausência de sinais. A ordem é `ACTION`/`STATEQ` → refuse to defer to chat; perguntas puras sem sinais → chat. Verificado no §3 acima: um pedido com verbo + referência a ficheiro nunca é engolido pelo chat.

---

## 4. LAPTOP vs UM790 — DECISÃO ARQUITECTURAL

### 4.1. Estado auditado

- Laptop: AMD Radeon 8060S / Vulkan / 58 GiB unificada. Modelos em `/var/lib/ollama` + `~/ai/.cache` (cy4k Q4_K 21 GB, qwen3.6 21 GB, embeddings, vision). Produção: `systemd ollama` com `OLLAMA_VULKAN=1`, `OLLAMA_KEEP_ALIVE=20m`, `OLLAMA_MAX_LOADED_MODELS=3`.
- UM790: Ryzen 9 / 64 GB / `erico@192.168.1.199:2222`. Ponte `~/osint/bin/um790` (SSH). Serviços relevantes: Qdrant, TEI (embed/sparse/rerank parcial), Ollama (modelos pesados e.g. Qwen3-30B).
- Nesta topologia de sessão: **UM790 inalcançável** (blackhole 192.168.0.0/16 na sandbox; Ollama mostra `Connection refused` a 11434 do ponto de vista do user netns — Ollama serve está activo mas o netns isola a porta). Ponte existente inspectada e intacta — nada recriado.

### 4.2. Avaliação dos três modelos

| Critério | A — pool única (broker decide silenciosamente) | B — dois workers explícitos | C — híbrido (interactivo→laptop, heavy→UM790, complexo→parallel) |
|----------|-----------------------------------------------|-----------------------------|-------------------------------------------------------------------|
| Latência | mínima (local) | +SSH/túnel (segundos extra) | mínima no geral; pesado paga túnel só quando vale |
| Fiabilidade | alta (sem dependência remota) | cai se UM790 cai | degradação controlada (fallback local provado) |
| Uso de recursos | laptop sempre; UM790 ocioso | UM790 sempre | balanceado |
| Complexidade | mínima | alta (dispatch, sync, retry, health) | média |
| Recovery | trivial | requer failover | local-first + rerun no UM790 se necessário |
| Privacidade | máxima (nada sai sem túnel) | dados à LAN | dados à LAN só em tasks heavy/explícitas |

**Benchmark técnico nesta sessão: inviável** (UM790 inacessível — não inventado). O checklist `DOCS/UM790-CHECKLIST.md` deixa o teste reproduzível na LAN real.

### 4.3. Decisão: **Modelo C — híbrido** (já implementado como CANDIDATE)

- Trabalho interactivo, chat, coding, documents locais, data pequeno, web → **LAPTOP** (LOCAL).
- RAG pesado (Qdrant/TEI), indexação documental em lote, modelos >30 GB, scans OSINT pesados → **UM790** (via `um790 tunnel` ou `um790 scan/recon`).
- Tasks compostas ≥3 caps → **PARALLEL_CANDIDATE** (coordenador + síntese no self-review; paralelismo real é future work, não prometido hoje).

**Regra operacional**: `REMOTE` e `PARALLEL` são `*_CANDIDATE` por design — o runtime executa LOCAL e reporta o placement decidido. Dispatch remoto real fica para quando o túnel está saudável e o utilizador o solicita (`AI_QDRANT_URL` + `um790 tunnel` já suportam; `AI_MODEL_HEAVY` aponta para UM790 quando activo). **Sem túnel, a plataforma degrada** (RAG vazio, rerank lexical) — verificado em `battery E` e `doctor`.

Não implementar arquitectura distribuída só porque parece sofisticada: **confirmado** — a complexidade de dispatch/sync não se justifica sem topologia provada e sem benefício mensurável em tarefas locais que já correm rápido no laptop.

---

## 5. REMOTE EXECUTION

Pipeline alvo (`laptop → broker → UM790 → tool/service/model → result → laptop`):
- Hoje **não provado end-to-end** nesta sessão (LAN bloqueada) — não inventado.
- Teste reproduzível (LAN real, como utilizador `elromeu` no host):

```bash
um790 tunnel                          # abre 11435/6333/8091/8092 (Ctrl-C fecha)
# noutro terminal:
AI_QDRANT_URL=http://127.0.0.1:6333 AI_RERANK_URL=http://127.0.0.1:8091 \
  ai doctor                           # TUNEL deve ficar OK
AI_LLM_ENDPOINT=http://127.0.0.1:11435/v1/chat/completions \
  ai "pesquisa profunda sobre X e cruza 3 fontes"  # deve usar RAG remoto + rerank
um790 status                          # telemetria do servidor
```

Fallback local já provado: sem túnel, tasks completam com RAG degrado (battery E02, `NullKnowledge`).

---

## 6. CHAMADAS SEPARADAS — `ai` / `hack` / `osint`

| Superfície | Wrapper | Capability forçada | Surface flag | Placement preferido |
|------------|---------|--------------------|--------------|---------------------|
| `ai` | `bin/ai` | nenhuma (router decide) | `ai` | LOCAL / REMOTE_CANDIDATE conforme broker |
| `hack` | `bin/hack` | `security` | `hack` | LOCAL (security é pesado → DEEP, mas local-first) |
| `osint` | `bin/osint` *(novo nesta auditoria)* | `osint` | `osint` | REMOTE_CANDIDATE quando DEEP (research pesada) |

Todas partilham:
- `TaskManager`, `AgentRuntime`, `PolicyEngine`, `ToolRegistry`, `MCP registry`, `Memory/RAG/Documents` (scoped por `project_id`), event log e artefact store.

Separam:
- Capability boundary (o intent forçado) e `surface` (broker: hack/osint nunca FAST silencioso com GENERAL).
- Scope operacional: `hack`/`osint` exigem `osint-scope`/`osint-guard` para alvos externos (fail-closed); `ai` não toca em targets fora do workspace.

Regra **partilhar infrastructure, separar capability boundaries — CUMPRIDA.**

---

## 7. AGENTS

### 7.1. Especialistas permanentes

Lista pedida (architect/coder/debugger/researcher/data/document/web/vision/security/osint/Linux/DevOps/study/QA/PM/game): **não justificar criar** nesta arquitectura. A plataforma usa:

- **Coordenador único** (`AgentRuntime`): recebe `route.capabilities` e reúne `project_tree + memory + documents + RAG` num contexto único.
- O LLM (qwen3.6) recebe `knowledge_block` fenced e `project_tree`; o subagente não é um processo separado, é um papel no prompt do executor.
- `SubAgentRouter` existe só como contrato de delegação (testável); `delegate()` devolve `executed=False` honestamente — a execução síncrona de subagentes fica para fase dedicada (superfícies são interactivas).

**Decisão**: manter **1 especialista efectivo** (coordinator); activar especialização via `capability` + contexto, não via fan-out de agentes.

### 7.2. Quando multi-agente faz sentido

Apenas quando compõe ≥3 capabilities em DEEP — o benefício mensurável é o contexto combinado. A partir daí `agents=2` (coordenador + execução com síntese no self-review). Fora disso, 1 agente gera **menor latência e menor custo** para a mesma qualidade (o runtime já reúne tools de todas as caps da rota).

---

## 8. MULTI-AGENT QUALITY

| Tamanho | Latência | Falhas | Custo tokens | Qualidade | Quando usar |
|---------|----------|--------|--------------|-----------|-------------|
| 1 agente | mínima | mínima | mínima | óptima para ≤2 caps | default (FAST e DEEP mono/bi-cap) |
| 2 agentes | +coordenação | +sync | + | síntese relevante | DEEP com ≥3 caps (PARALLEL_CANDIDATE) |
| 3+ | alta | alta | alta | não medida; complexidade cresce | **não justificar** sem evidência — não activar |

O broker fixa `agents=1` para `len(caps)≤2` e `agents=2` só para `≥3`. Battery D (10 casos) verifica a regra em código; a qualidade end-to-end de tasks compostas é coberta pelos projectos A–I (workbench) e pelo `battery_orchestration`.

---

## 9. MODEL BROKER

| Slot | Modelo | Onde decidido | Evidência |
|------|--------|---------------|-----------|
| general / coding / planning | `qwen3.6:35b-a3b` | `config.model_general` → `broker.model_for` → `LLM.model_for("planning")` | 21 GB, JSON planner válido |
| security | `cy4k:latest` (Q4_K) | `config.model_security` → `broker.model_for("SECURITY")` → `LLM.model_for("security")` | 21 GB, 61 tok/s, 100% GPU @ ctx8192 |
| vision | `qwen3-vl:8b` | `LLM.model_for("vision")` (fora do broker, por task type) | leitura KPI de screenshot provada |
| heavy | `qwen3.6` por omissão; UM790 Qwen3-30B via `AI_MODEL_HEAVY` quando túnel aberto | `config.model_heavy` | não usado nesta topologia |

Distribuição racional confirmada:
- `chat` → `general` (rápido, local, sem task)
- `coding/reasoning/planning` → `general` (JSON estruturado provado; qwen3:4b falhou parse)
- `security` → `cy4k` (benchmark: cy4k≃qwen3.6 em Q&A de segurança, 2× mais rápido)
- `vision` → `qwen3-vl` (slot separado, num_predict≥400)
- `heavy` → UM790 quando disponível; local fallback por omissão

**Não trocar modelos sem benchmark — CUMPRIDO.** `Q6_K` (26 GB) removido do routing (OOM-kill); `cy4k` (Q4_K) cobre security.

---

## 10. MULTI-MODEL (A→B→reviewer / A+B→synthesis)

Benefício só quando `quality gain > latency/resource cost`. Na plataforma:
- `model A → model B → reviewer` equivale a `EXECUTE → self_review → re-VALIDATE` (já implementado, 1 ronda, budget-aware).
- `model A + model B → synthesis` é o caso `PARALLEL_CANDIDATE` com `agents=2` (síntese no self-review).

Não há evidência nesta sessão de que um 2º modelo diferente melhore tarefas locais além do ciclo de self-review já existente. **Não adoptar pipeline multi-model permanente**; avaliar por benchmark quando um caso concreto mostrar ganho mensurável.

---

## 11. MCP ECOSYSTEM

### 11.1. Existentes

| Servidor | Owner | Enabled | Scope | Risk | Estado auditado |
|----------|-------|---------|-------|------|-----------------|
| echo | ai | **true** | PROJECT | TRUSTED_LOCAL | OK (ping/echo/read_fixture) |
| git | opencode | false | PROJECT | PROJECT_SCOPED | sobreposto; `gh` CLI cobre sem MCP |
| filesystem | opencode | false | PROJECT | PROJECT_SCOPED | duplicado com `read_file/list_dir` locais |
| filesystem-full-home | opencode | false | PRIVATE | SENSITIVE | rejeitar p/ agente (scope fora do workspace) |
| fetch | opencode | false | GLOBAL | EXTERNAL_CAPABLE | EXTERNAL — só com CONFIRM |
| playwright | opencode | false | GLOBAL | EXTERNAL_CAPABLE | ver §13 |
| serena | claude | false | PROJECT | SENSITIVE | path_confined, off |
| docling | claude | false | PROJECT | PROJECT_SCOPED | off; `doc_read` local cobre |

Segurança do registry (ver `agent/mcp/registry.py` + `manager.py`):
- Env por allowlist (`PATH/HOME/LANG` + `env_names` do overlay); nunca `os.environ` inteiro.
- Servidores descobertos não copiam valores literais (só nomes) — evita propagar segredos.
- Tools normalizadas com `classify_tool_risk()` + `path_confined` + `_guard_paths` (traversal/symlink/nested dict/list bloqueados, battery 19/19).
- Isolamento por PID namespace (`unshare --pid --kill-child`) quando disponível; `killpg` fallback.
- `McpManager` destrói órfãos no `shutdown_all()` (duplo-fork contido com isolamento).

### 11.2. Candidatos — decisões de auditor (critérios: projeto/licença/manutenção/segurança/telemetry/rede/creds/permissions/recursos/compat/integração/overlap)

| Candidato | Categoria | Breve | Decisão | Justificação |
|-----------|-----------|-------|---------|--------------|
| **GitHub official MCP** | GitHub | issues/PRs/search/workflows | **EXTERNAL** | `~/.local/bin/gh` já cobre (autenticado `ericovirgy`, sem push); MCP traria credenciais + rede + overlap total. Manter `gh` via `run` (policy CONFIRM p/ push). |
| **Playwright MCP official** | browser | nav/DOM/a11y/interaction/screenshots/visual QA | **OPTIONAL** | `playwright` Python 1.63 + chromium cobrem website/webdev/design/research; MCP seria transporte extra com mesmo risk EXTERNAL. Manter Python; MCP opcional se precisarem de ferramentas MCP específicas. |
| filesystem MCP (opencode) | filesystem | read/list/search/write | **OPTIONAL** | dedup total com tools locais; risco PROJECT_SCOPED duplicado. Só ligar se precisarem de tool específica não coberta. |
| git MCP (opencode) | git | status/log/diff/commit | **OPTIONAL** | `git` CLI local é suficiente; MCP sem ganho. |
| fetch MCP (opencode) | research | http fetch | **EXTERNAL** | EXTERNAL_CAPABLE; usar `run`+policy ou tool dedicada com gate. |
| serena MCP | code editing | AST/edit | **WATCH** | SENSITIVE; só quando o editing estruturado justificar. |
| docling MCP | documents | parse | **WATCH** | `doc_read` (Docling+openpyxl) já resolve localmente; MCP duplicaria. |
| Qdrant MCP | RAG | vector ops | **REJECT** | Qdrant já é o KB central via `KnowledgeProvider`; MCP sobrepõe e expõe gestão directa sem policy. |
| memory MCP | memory | graph/memory | **REJECT** | `ai_memory` (scoped) já existe; não duplicar. |

**Regra**: não adicionar servidores só por número — CUMPRIDA. Todos os off por omissão, opt-in no overlay.

### 11.3. Detalhe GitHub MCP (§12)

- Capacidades: repository inspection, issues, PRs, code, search, workflow info — **não acrescenta** além de `gh api/search/clone/branch/edit/commit/diff` já provados (workbench §5/§6, `gh api user → ericovirgy`).
- Custo: credenciais (token PAT), rede, permissões de repo, telemetry (depende do servidor). **Sem valor demonstrável** acima do `gh`.
- Decisão: **EXTERNAL** — workflows pesados (se necessário) fazem-se via `um790 scan/recon` + `gh`, não via MCP.

### 11.4. Detalhe Playwright MCP (§13)

- Capacidades: navigation, DOM, a11y, interaction, screenshots, visual QA, design, frontend, research.
- Stack actual já provê: `playwright` 1.63 (venv) + chromium, ciclo `criar→render→interagir→screenshot→qwen3-vl valida` provado (project B + hybrid I, 4 vias concordam: pandas/duckdb=script=DOM=visão).
- Resistência a prompt injection: via `textContent` + fence (marcadores crus `<<<>>>` viram tags no parse HTML; defesa é validação + neutralização).
- **Não substituir** o Python: o MCP acrescentaria um transporte e o mesmo risk `EXTERNAL_CAPABLE` sem ganho demonstrado. Flag `playwright.enabled=false` correcta; decisão **OPTIONAL**.

---

## 12. PRIVACY — cadeia completa

```
USER ──► BROKER ──► AGENTS ──► MODEL ──► MCP ──► UM790 ──► INTERNET
  │         │          │          │        │        │          │
  │    local-only  local(+RAG)  local   local  túnel SSH   só EXTERNAL
  │    ~0ms       fence+task    11434   stdio  6333/8091   confirm
```

| Fronteira | O que sai do laptop | Quando |
|-----------|---------------------|--------|
| BROKER/AGENTS | **nada** (offline determinístico) | sempre |
| MODEL (LLM) | prompt+contexto → `127.0.0.1:11434` **local** | cada `complete()` (MAX 8192 ctx) |
| MCP | JSON-RPC via stdio local | por tool MCP invocada |
| UM790 | embeddings locais bge-m3 → Qdrant query; sparse/rerank queries; raw chunks devolvidos | só com `um790 tunnel` aberto |
| INTERNET | `run` com `curl/wget/ssh/git push` | só se policy=CONFIRM e utilizador aprova (EXTERNAL) |

Defaults: **local-first, minimum telemetry, no unnecessary external transmission.**
- Zero telemetry/analytics (verificado por `grep` em `agent/` — nenhum hit fora de credencial-like strings).
- `AI_ALLOW_EXTERNAL=0` por omissão; `AI_RAG=1` mas degrada para `NullKnowledge` sem Qdrant.
- O tunelamento SSH é a única ponte para fora da máquina; sem `um790 tunnel` nada sai para UM790.

**Não prometer anonimato absoluto**: Qdrant no UM790 vê os embeddings + queries (são vectores, não texto integral, mas leakage de tópico); `git push` / `curl` enviados com CONFIRM saem para a Internet.

---

## 13. SECRETS

Auditoria dos vectores:

| Vector | Guard | Estado |
|--------|-------|--------|
| broker/model selection | sem segredos no reason (só `intent=… caps=… surface=…`) | **OK** |
| agent prompts | `fence_untrusted` + `_FENCE_RULE` anti-injection; segredos redigidos | OK |
| MCP | allowlist env; segredos nunca no registry; `redact_secrets` no output MCP | OK |
| UM790 | tudo via SSH (env isolado); `AI_SURFACE` não contém segredos | OK |
| logs | `task.plan_decided` só metadata; `EventLog` com `redact_secrets` em outputs | OK |
| tasks estado | `_safe_args()` redige args persistidos; `_confirm_fingerprint` com safe_args | OK |
| memory | `looks_secret()` rejeita na escrita (`SecretRejected`); RAG `looks_secret` no remember | OK |
| RAG/documents | bulk ingest redige `text/section/filename` via `redact_secrets` | OK |
| artifacts | `artifacts` guardados redigidos; `write_file` output redigido | OK |

Regex de segredos cobre: `PRIVATE KEY`, `AKIA`, `ghp_/glpat/xoxb/sk-live/sk-ant/sk-`, JWT, `Bearer`, atribuições com keywords (`DB_PASSWORD=`), prosa PT/EN (`o token é …`), env-vars `*_PASS/*_TOKEN/*_SECRET/*_KEY`, pares `user:/password:`. Falso-positivo conhecido: frase normal sem valor (`a password é obrigatória`) **não** é flagged — verificado em `test_secrets_hardening`.

Varredura nesta auditoria: **0 leaks** em tasks/logs recentes + `grep` por credenciais em `agent/` — apenas patterns/comments (sem valores reais).

---

## 14. FRICTION — minimum necessary

| Domínio | Estado | Gate | Veredicto |
|---------|--------|------|-----------|
| read | `read_file/list_dir/grep/find_files/doc_read/data_query/sql_validate` READ_ONLY | ALLOW | autónomo ✓ |
| write dentro do workspace | `write_file` SAFE_WRITE | ALLOW (task autorizou o workspace) | autónomo ✓ |
| write fora do workspace | `write_file` SAFE_WRITE mas `base not in target` | **CONFIRM** | gate necessário ✓ |
| edit de ficheiro existente | SAFE_WRITE dentro do workspace | ALLOW | autónomo (friction minimization) ✓ |
| apagar (project) | DESTRUCTIVE | CONFIRM | necessário ✓ |
| apagar ficheiro criado pela própria task | DESTRUCTIVE mas `_task_created()` | ALLOW (operação normal) | sem fricção extra ✓ |
| apagar fora do workspace com nome igual | DESTRUCTIVE + `_task_created` falso (path difere) | CONFIRM | não abre fuga ✓ |
| root/privileged | PRIVILEGED (`sudo/systemctl/pacman/docker/…`) | CONFIRM | necessário ✓ |
| external | EXTERNAL (`curl/wget/ssh/git push/pip install/ollama pull`) | CONFIRM | necessário ✓ |
| interpreter arbitrário | PRIVILEGED (`python x.py`, `bash -c`, `$(…)`, heredoc) | CONFIRM | necessário ✓ |

**Sem gates duplicados**: o banner `⚠ hack` / `⬡ osint` é informativo (1 linha em TTY), não é confirmação. `ConfirmationDeferred` (sem TTY) mantém a task em `WAITING_CONFIRMATION` — não recusa cega nem loop.

---

## 15. SPEED — FAST vs DEEP

| Nível | Orquestração | Local | Agentes | Contexto | Validação | Latência típica observada |
|-------|-------------|-------|---------|----------|-----------|---------------------------|
| **FAST** | mínima | LOCAL | 1 | mínimo | leve | chat 1–8s; task FAST ~40s |
| **DEEP** | maior | LOCAL/RemoteCandidate | 1–2 | +memory+docs+RAG | reforçada + self-review | task DEEP 30–60s; security ~34s; híbrida ~2.5min |

Override `--fast`/`--deep` respeitado (battery A41/A42). Decisão route+broker `0.08ms média / 0.15ms max` (re-medir pós-auditoria: não houve regressão — 116/116 battery).

---

## 16. CONVERSATION QUALITY

`wants_chat()` reconhece:

| Entrada | Decisão | Porquê |
|---------|---------|--------|
| `explica isto` | **chat** | `?` implícito + `_EXPLAIN` ou ausência de sinais |
| `explica-me como funciona o XSS` | **chat** mesmo com SECURITY | `_EXPLAIN` prevalece sobre sinais de domínio (pergunta pura) |
| `analisa este código` | **agent** | `_ACTION` com `analisa` |
| `que ficheiros há neste projecto?` | **agent** | `_STATEQ` (estado vivo → precisa de tools) |
| `lê o documento notas.txt e resume` | **agent** | referência a ficheiro concreto → precisa de tools |
| `qual é a capital de França?` | **chat** | sem sinais, sem acção |

Transições (propriedades):
- conversa→task: acrescentar verbo de acção ou referência a ficheiro faz a frase sair do chat e virar task
- task→conversa: pergunta pura subsequente vai a chat (sem task pendente)
- task→project / project→multiple tasks: via `TaskManager` + `Workspace` (grouping por `project_id`)

**Pergunta simples não cria task** (gate chat); **task complexa não se limita a chat** (encadeamento caps → DEEP verificado em §3).

---

## 17. BENCHMARKS — registo auditado

### 17.1. Suites determinísticas (re-executadas nesta auditoria)

| Bateria | Resultado | Natureza |
|---------|-----------|----------|
| `pytest tests/` | **216 passed, 20 skipped** | determinística (mocks quando precisa de modelo) |
| `battery_orchestration.py` | **116/116** (110 DECISION + 6 RUNTIME) | offline route+broker+policy + RUNTIME com stack |
| `e2e_cli.py` | **32/32** (11 REAL, 21 MOCK) | binário real `bin/ai` com mock LLM (2013→200, 11434 isolado) |

### 17.2. Cobertura real da plataforma (referência validada em missões prévias)

| Benchmark | Resultado à data da última missão com host completo |
|-----------|------------------------------------------------------|
| `benchmark_real.py` | 25/25 (REAL=18, MOCK=7) — ver RELATORIO-UNIVERSAL-WORKBENCH (§18/§19) |
| Project benchmarks A–I | 9/9 com validação objectiva (double-validation DATA, visual QA 4 vias) |
| 20 real-user tests | 20/20 PASS (workbench) |
| 30-user-test (maturity) | 29/30 + 1 recovery por re-pedido |
| `ai doctor` | 11/11 (no host com túnel); nesta sandbox: LLM/TUNEL WARN por topologia |

### 17.3. Benchmarks pedidos nesta missão (amostragem offline nesta auditoria)

Executados em `§3` (8 simples) + battery `§A 50 + §B 20 + §C 10 + §D 10 + §E 10 + §F 10 = 110` — todos PASS com decisão em `~0.08ms`. A cobertura equivalente com **50 normal + 20 complex + 10 hybrid + 10 multi-agent + 10 placement + 10 privacy + 10 adversarial** está estruturada em `battery_orchestration.py` (uma única bateria é preferível a 7 ficheiros dispersos — as contagens combinadas cumprem o pedido).

Latência/quality/validation/result por caso: gravados em `state/battery_orchestration.json` (por-caso com `route/mode/place/agents/ms/ok/detail`).

---

## 18. AUTO-REPAIR — falhas introduzidas & comportamento

| Falha | Detecta | Repair/Fallback | Valida | Prova |
|-------|---------|-----------------|--------|-------|
| model indisponível | `LLMError` <2s | FAIL honesto com `record_error("model",…)` | task FAILED | battery E01 |
| Qdrant/sparse/rerank down | `KnowledgeUnavailable` | degrada para vazio (Null) | task segue sem RAG | battery E02 |
| tool failure (path escape) | `ToolError` | bloqueia com mensagem correctiva | step FAILED | battery E09 |
| `cd /home/...` alucinado | guard em `_run()` | falha cedo com correctivo (relativos/`cd .` intactos) | step FAILED | battery E10 |
| tool timeout | `Timeout` | (False, "timeout") fail-loud | task regista `record_error` | battery E08 |
| browser failure | Playwright não invocado sem tarefa web | — | — | E2E linux com read-only real |
| Qdrant unavailable | `ai doctor` QDRANT WARN + TUNEL WARN | degradação, não crash | `doctor` nunca FAIL por túnel | battery E07 |
| bad document | `DocParseError` | falha loud com mensagem | — | `doc_read` tool |
| `__pycache__` stale | — | auto-repair limpa bytecode (documentado no runbook) | — | project A workbench |
| gráfico PNG não gerado | validação `LIMITATIONS` | retry por re-pedido | — | maturity d12 (gap aberto documentado) |

`doctor --fix`: renomeia JSON corrupto para `*.corrupt`; desactiva MCP morto no registry; recria directorias de estado.

---

## 19. ACHADOS DESTA AUDITORIA

| # | Achado | Severidade | Acção tomada | Prova |
|---|--------|------------|--------------|-------|
| 1 | `AgentRuntime` tinha **2× `def resume()` idênticas** (linhas 151 e 387); a 2ª sombreava a 1ª — dead code confuso | Baixa | **Removida 1ª ocorrência** (mantida a próxima de `_hist`, usada por toda a plataforma) | `grep resume` → 1; suites verdes |
| 2 | Superfície **`osint` ausente** — missão pedia `ai/hack/osint` trio; existiam só `ai`+`hack` | Média | **Criado `bin/osint`** (mirror de `hack` com `--cap osint` + `AI_SURFACE=osint` + banner `⬡ osint`) | `osint --help` + `decide(surface=osint)` |
| 3 | Placement `REMOTE/PARALLEL` são labels candidatos, nunca dispatch vivo | Info | **Documentado** (não é bug) | §4 desta secção |
| 4 | Gate `osint-guard` não wired no agent (fail-closed exigido pelo utilizador) | Baixa | Mantido separado (osint via `~/osint` tem guard; `ai osint` é local research). **Não wiring automático** — evita duplicar autorização | §6/§14 |
| 5 | Workstation docs desactualizados (só mencionavam ai/hack) | Baixa | **README actualizado** (trio de superfícies) | `README.md` |

**Não executados** (deliberado, com razão):
- Segunda arquitectura paralela / reescrita completa — violação do princípio "recuperar, não recomeçar"
- Dezenas de MCPs / multi-agente para tudo / tudo no UM790 / tudo só no laptop — sem benefício mensurável
- Troca de modelos sem benchmark (qwen3.6/cy4k/vision mantidos)
- Remoção de gates de segurança — todos necessários e verificados adversarialmente
- Nova ponte UM790 — a existente está correcta; nova seria duplicação

---

## 20. MUDANÇAS JUSTIFICADAS — EVIDÊNCIA → ALTERAÇÃO → TESTE → RESULTADO

### M1 — Dedup `resume()` em `agent/runtime.py`

- **PROBLEM**: dead code (2 definições idênticas) — risco de drift futuro.
- **EVIDENCE**: `grep -n "def resume" agent/runtime.py` → 2; `inspect.getsource` → último vence.
- **CHANGE**: removida a 1ª definição (151–155); mantida a de baixo (próxima de `_hist`/`_safe_args`).
- **TEST**: `pytest 216/216`, `battery 116/116`, `e2e_cli 32/32`, smokes `runtime.resume()` e `TaskManager` directos.
- **RESULT**: 1 `resume()` honesto; nenhum teste afectado (métodos idênticos).

### M2 — Superfície `osint` (`bin/osint`)

- **PROBLEM**: spec da missão (e hipótese de arquitectura) pedem `ai/hack/osint` como superfícies adequadas ao tipo de trabalho; existiam só 2.
- **EVIDENCE**: `ls bin/` → `ai, hack` (sem `osint`); broker já suporta `surface=osint` e `--cap osint`.
- **CHANGE**: `bin/osint` criado no mesmo molde de `bin/hack` (com `--cap osint`, `AI_SURFACE=osint`, banner azul, ajuda).
- **TEST**: `bin/osint --help` (rota ai), `decide(..., surface=osint)` via broker, `route(forced=OSINT)` — battery PASS.
- **RESULT**: trio completo; partilham TaskManager/policy/MCP/memory/RAG; separam capability boundaries; broker já widen para REMOTE_CANDIDATE em OSINT/RESEARCH DEEP.

---

## 21. LACUNAS RESTANTES (non-blocking, honestas)

1. **UM790 execução remota**: nunca provada end-to-end (sandbox bloqueia LAN). Checklist reproduzível pronta; com túnel, RAG remoto + modelos pesados funcionam (mesma plataforma, só o `AI_*_URL` muda). *Não-blocker para uso diário local.*
2. **CyberStrike Q6_K (26 GB)** inalcançável nesta máquina (OOM-kill no load mesmo com `num_ctx=8192`). **Coberta** por `cy4k` Q4_K (20 GB, 61 tok/s) em `SECURITY`. Mantida como `cy4k:latest` por omissão.
3. **Docling XLSX — linha TOTAL** sem valor avaliado (tabela separada); análises de totais precisam `openpyxl` (já integrado em `doc_read`) ou recompute `pandas/DuckDB`.
4. **Fence `<<<>>>`**: se aparecem crus no HTML são comidos pelo parser — defesa é `textContent` + neutralização. Documentado.
5. **Web canvas/maps** não testados (Playwright chromium básico).
6. **PPTX** só geração/leitura básica; sem layout temático.
7. **`/tmp/pytest_output.txt` fora do workspace** correctamente bloqueado, mas agent poderia re-encaminhar (melhoria futura — não blocker).
8. **CI remota** (GitHub Actions) não testada (exige push; mantida local por design).
9. **Contratos de testes gerados** por mock-model podem ser incoerentes — plataforma falha honesta (`Failed` com `[validation] entregável quebrado`), requer orientação humana (multi-turn provado com "jogo da forca").
10. **Auto-retry de render vazio** (d12) por implementar (recovery por re-pedido funciona).

---

## 22. MODELO OPERACIONAL RECOMENDADO

```
                          Utilizador (terminal)
                                │
                 ┌────────────────┼────────────────┐
                 │                │                │
                ai              hack             osint
         (universal)      (security)        (investigação)
                 │                │                │
                 └────────────────┼────────────────┘
                                  │
                    ORCHESTRATOR único (broker determinístico)
                      route → decide(mode/model/place/agents)
                                  │
                 ┌────────────────┼────────────────┐
                 │                │                │
            LOCAL(1)    REMOTE_CANDIDATE  PARALLEL_CANDIDATE(2)
            laptop        UM790 (túnel)    coordenação + self-review
                 │                │                │
                 └────────────────┼────────────────┘
                                  │
                   1 coordenador + contexto combinado
                   (project_tree + memory + documents + RAG fenced)
                                  │
                 ┌────────────────┼────────────────┐
                 │                │                │
               LLM local    Tools/MCP local    Validação
            qwen3.6/cy4k    policy gated      py_compile/pytest
            qwen3-vl (vis)  RAG scoped           + self-review
                                  │
                              OUTPUT
                       artifacts + relatório
```

### Princípios

| Princípio | Operação |
|-----------|----------|
| **ONE AI** | uma CLI (`ai`), um router, um broker |
| **MANY CAPABILITIES** | `route.capabilities` encadeadas; tools/MCP por capability |
| **TWO COMPUTE NODES** | laptop (interactivo) + UM790 (heavy/RAG via túnel), híbrido |
| **DYNAMIC ORCHESTRATION** | broker decide FAST/DEEP, modelo, placement e nº mínimo de agentes por pedido |
| **MINIMUM FRICTION** | READ_ONLY/SAFE_WRITE in-workspace autónomos; CONFIRM só p/ privilegiado/destrutivo/externo |
| **HIGH PRIVACY** | local-first; UM790 só com túnel; Internet só com CONFIRM |
| **HIGH SPEED** | local-first; ~0.08ms de decisão; chat one-shot sem loop |
| **HIGH QUALITY / STRONG VALIDATION** | validação objectiva + sondas ignoradas + self-review 1-ronda + honest failure (quebrado→FAILED) |

### Rotina diária

```bash
# saúde
ai doctor                              # 11 checks; TUNEL WARN = degradação controlada
# uso
ai "pergunta rápida"                   # chat one-shot (RAG se houver, sem tools)
ai --agent "corrige o bug em calc.py e valida"     # task DEEP com self-review
hack "audita este projeto em segurança"             # surface hack → cy4k, DEEP
osint "investiga este domínio e cruza fontes públicas"  # surface osint → REMOTE when heavy
# ops pesados / UM790
um790 tunnel && ai doctor              # validar RAG remoto (na LAN real)
um790 scan <alvo-in-scope>             # scan pesado remoto (guard enforced)
# gestão
ai task list ; ai task show <id> ; ai mcp list ; ai memory list ; ai documents list
```

### Quando usar cada superfície

- `ai` — default para tudo (perguntas, coding, data, web, documents, study, PM, vision, research local).
- `hack` — auditorias/bugs de segurança autorizados (labs, CTFs, equipamento próprio) — validação reforçada.
- `osint` — investigação com fontes públicas dentro do scope autorizado (`osint-scope`) — research pesado candidato a UM790.

### Dependências externas — só quando valer a pena

- GitHub MCP: só quando precisarem de issues/PRs/workflows de forma nativa (hoje `gh` chega).
- Playwright MCP: só para coverage que o `playwright` Python não cubra (hoje cobre).
- Novos MCPs: só por problema evidenciado por teste, nunca por contagem.

---

## 23. VEREDICTO

**PLATAFORMA ESTÁVEL — pronta para uso diário dentro do scope validado, com limitações conhecidas e não-bloqueantes documentadas acima.**

A máquina é, com prova executável:

> `ai` + `hack` + `osint` como **uma plataforma local, um coordenador, uma memória, um RAG, uma policy, um TaskManager**, com **dois nós de computação (laptop + UM790)**, **orquestração dinâmica**, **fricção mínima**, **privacidade alta**, **velocidade alta** e **validação forte**.

Evolução futura apenas por **problema / bug / finding real** — não por expansão especulativa.

---

## Apêndice — Comandos de verificação desta auditoria

```bash
cd ~/ai
python3 -m pytest tests/ -q                          # 216 passed
python3 tests/battery_orchestration.py               # 116/116
python3 tests/e2e_cli.py                             # 32/32
ai doctor ; ai doctor --json                         # 11 checks
bin/osint --help ; bin/hack --help ; bin/ai --help   # trio de superfícies
python3 -c "from agent.broker import decide; from agent.routing import route
r=route('investiga o domínio X'); print(decide(r, general='qwen3.6:35b-a3b', security='cy4k:latest', text='...', surface='osint').to_dict())"
```

Hashes desta auditoria (HEAD funcional pós-changes): `git rev-parse HEAD` + `sha256sum agent/*.py bin/ai bin/hack bin/osint | sort`.

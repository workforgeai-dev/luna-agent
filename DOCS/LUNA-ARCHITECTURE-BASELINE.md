# LUNA — Architecture Baseline (Fase 0)

Auditoria do estado real de `~/ai` face à missão LUNA. Tudo abaixo é código lido
neste momento (file:line), não a documentação existente (README.md/NOTAS.md),
embora a confirme ou a corrija onde diverge. Data: 2026-09-19.

## 1. O que já existe (não é greenfield)

A maior parte da filosofia LUNA já está implementada sob outros nomes:

| Fase LUNA | Equivalente hoje |
|---|---|
| Kernel / single core | Invariante já declarado em NOTAS.md: router/broker/TaskManager/AgentRuntime/policy/RAG/memória/MCP/validação únicos |
| Security Kernel (risco por acção) | `RiskLevel` READ_ONLY/SAFE_WRITE/PRIVILEGED/DESTRUCTIVE/EXTERNAL (`agent/contracts.py:51-61`), decidido em `effective_risk()` (`agent/tools.py:361-366`) |
| Online/Offline degrade | Túnel UM790 opcional; RAG degrada denso-só, sem crash (`agent/knowledge.py`) |
| Model Broker | `agent/broker.py::decide()` — determinístico, offline |
| Model Catalog + BENCH gate | `MODEL-CATALOG.json`, PRIMARY exige medição no host |
| Memory Governance (parcial) | Tipos/scope/confidence/status em `agent/memory.py`; sem write-path automático do LLM |
| Observability | `ai doctor` (11 checks), event log (`task.routed`, `task.plan_decided`, ...) |
| Tool Orchestrator | `ToolSpec` + `build_registry()` (`agent/tools.py`) |
| Privacy (secrets) | `looks_secret()` bloqueia entrada em memória (`agent/knowledge.py:74-101`, `agent/memory.py:99-103`) |

Conclusão prática: a missão não é "construir a Luna do zero" — é fechar gaps
concretos entre o que já está decidido e o que está realmente aplicado.

## 2. Component graph (real, não o README)

```
texto do utilizador
  → agent/routing.py::route()        [Route(intent, capabilities[])]
  → agent/catalog.py::resolve_models()  → agent/broker.py::decide()
        → Plan(mode, model, placement, agents, exec_class)
        → SÓ ALIMENTA: print "[exec:...]", task.model, event "task.plan_decided"
        → NÃO alimenta a chamada real ao LLM (ver §4)
  → agent/runtime.py::run()
        → _plan()      → planner.py::make_plan()  → LLM.model_for(task_type) [caminho 2, real]
        → _execute()   → tools.py (ToolSpec.handler)
        → policy.py::PolicyEngine.decide()  → ALLOW / CONFIRM  (nunca DENY automático)
        → _validate()  → validation.py (execution vs content-level)
        → _self_review()
  → agent/context.py  → memory.py (read-only) + knowledge.py (RAG read) + documents.py
  → agent/taskmanager.py + persistence.py  (estado da Task, JSON atómico)
```

Jobs em background (`agent/jobs.py`) são Tasks normais + worker desanexado
(`setsid`), com aprovação de confirmação de **uso único e âmbito fixo**
(fingerprint tool+args, `jobs.py:201-226`) — confirmado real.

Superfícies (`ai code content data docs research ops` via `bin/_surface.sh`,
`osint`/`hack` standalone) só mudam a `capability` passada ao mesmo backend.

## 3. Model flow — duplicação real (achado mais grave desta auditoria)

Existem **dois resolvedores de modelo independentes** que partilham o mesmo
`intent` mas não a mesma fonte de dados, e um deles é decorativo:

1. `catalog.resolve_models()` (`agent/catalog.py:139`) → `broker.model_for()`
   (`agent/broker.py:67`) → só escreve `task.model`, o print `[exec:...]` e o
   evento `task.plan_decided`. **Não chega à chamada real ao LLM.**
2. `runtime._llm_task_for(intent)` (`agent/runtime.py:29-32`) →
   `LLM.model_for(task_type)` (`agent/llm.py:33-41`) → lê
   `AgentConfig.model_general/model_security/model_planner/...` **directamente**,
   nunca tocado por `resolve_models()`. Este é o modelo que corre de facto.

`AgentRuntime.llm = LLM(config)` é construído em `runtime.py:57`, **antes** de
`resolve_models()` sequer correr (`runtime.py:90`); nada depois sincroniza
`config.model_general` com o resultado do catálogo.

**Consequência prática**: promover um modelo a PRIMARY no `MODEL-CATALOG.json`
não muda o que corre em produção — só quem ler `env AI_MODEL_*` manualmente
(como o launcher `ia` já faz correctamente) é que tem efeito real. O
`[exec:...]`/`task.model`/`task.plan_decided` **mentem** sobre o modelo
efectivamente usado sempre que catálogo e `AgentConfig` divergem. Isto é uma
instância mais grave do gap já documentado em NOTAS.md (`_SLOT_CAP` sem
vision/coding) — o próprio slot general/security "ligado" ao catálogo não
fecha o circuito.

`config.py` define `model_coding`/`model_planner`/`model_heavy` que também
nunca são tocados pelo catálogo — mesma classe de problema.

## 4. Security boundaries

- Risco decidido **num único sítio** (`effective_risk()`), sem duplicação —
  correcto.
- `requires_confirmation` em `ToolSpec` (`tools.py:30,40`) está morto: definido,
  serializado em `to_dict()`, **nunca lido** por `PolicyEngine`. Confirma
  NOTAS.md. Risco: qualquer consumidor externo (UI futura) que confie neste
  campo em vez de `effective_risk()` fica dessincronizado.
- Confinamento ao workspace está **reimplementado 3 vezes** de forma
  parecida mas não partilhada: `ToolContext.resolve()` (`tools.py:49-55`),
  `PolicyEngine._outside_workspace()` (`policy.py:64-78`),
  `PolicyEngine._task_created()` (`policy.py:43-62`). `_outside_workspace`
  só cobre `write_file` — `delete` (DESTRUCTIVE) e `run` não passam por este
  guard, só pela regex de `classify_command()`, que não valida caminhos.
- Detecção de secrets **existe mas é assimétrica**: `looks_secret()`
  (`knowledge.py:74-101`) bloqueia entrada em memória/RAG
  (`memory.py:99-103`), mas `_write_file`/`_run` (`tools.py:163-197`) não
  passam output/conteúdo por nenhum scan — um comando que imprime uma secret
  para stdout, ou um ficheiro escrito com uma secret, não é bloqueado nem
  redigido pelos ficheiros auditados.
- Barreira UNTRUSTED (conteúdo externo = dados, não instrução): README/NOTAS
  afirmam que existe (ex.: texto de imagem entra como DADOS), mas **não foi
  encontrada** em `policy.py`/`tools.py`/`validation.py`/`contracts.py`. Não
  confirmada nem refutada nesta auditoria — provavelmente vive em
  `context.py`/`mediatools.py`, fora do escopo desta passagem. **Marcar como
  a verificar, não como gap confirmado.**

## 5. Memory flow

- Sem níveis EPHEMERAL/SESSION/PROJECT/LONG_TERM. O que existe é ortogonal:
  `Scope` (GLOBAL/PROJECT/PRIVATE), `TYPES`, `CONFIDENCE`, `STATUS`
  (`memory.py:21-25`). Tudo o que entra é persistente em Qdrant até
  `forget`/`purge` manual — não há um nível "só esta conversa".
- **Sem write-path automático do LLM**: `memory_store.add()` só é chamado por
  `agent/memory_cli.py` (comando humano `ai memory add`). O runtime só lê
  (`context.py`). Isto cumpre "DO NOT STORE BY DEFAULT" por ausência total do
  caminho, não por um gate de aprovação dentro de um fluxo de auto-write —
  esse fluxo simplesmente não existe hoje.
- `MemoryItem.expires_at` (`memory.py:50,58`) é campo morto: nunca lido,
  filtrado ou usado — sem TTL/GC real apesar de estar no schema.
- Sem dedup/conflict-detection automática em `add()` — `supersede()` exige
  `old_id` manual.
- Comandos existentes: `ai memory list|search|add|supersede|inspect|forget|
  invalidate|purge|health` (confirmado em `memory_cli.py`).

## 6. MCP / Network boundaries

- `mcp/registry.json`: 7 servidores, só `echo` (teste local) `enabled:true`.
  `git`/`filesystem`/`filesystem-full-home`/`fetch`/`playwright`/`serena`/
  `docling` todos `enabled:false` — postura default-deny correcta.
- UM790: worker de compute/RAG/rerank/media via túnel SSH; degrada para
  LOCAL/denso-só quando inalcançável. Sem dependência dura da rede para
  funcionalidade local.

## 7. Observability — gaps reais

- `ai doctor --fix` só desactiva MCP servers quebrados
  (`doctor.py:178-189`). O docstring promete mais ("limpar índices .tmp
  órfãos", "recriar directorias") — não implementado.
- `_fix_corrupt()` (`doctor.py:150`, renomeia task JSON corrompida para
  `.corrupt`) está **definida mas nunca chamada** por `main()` — morta.
- `ModelCatalog.load()` (`catalog.py:39-48`) engole JSON malformado/ausente
  silenciosamente, sem log — degrada sem deixar rasto.

## 8. Multi-agent — não existe execução real

`agent/subagents.py::SubAgentRouter.delegate()` devolve sempre
`executed: False` (linha 33-40) e não é chamado por mais nenhum módulo além
de `__init__.py`. A regra "1 default / 2 útil / 3+ só complexo" **está**
implementada, mas noutro sítio: `broker.py:129-137` decide `agents=1|2` como
número no `Plan` — usado só para compor uma string de log
(`runtime.py:94`), nunca spawna um segundo agente/LLM. Não há multi-agent
real no sistema hoje; `subagents.py` é interface aspiracional morta.

## 9. Superfícies — debt confirmado

`bin/hack`/`bin/osint` não usam `bin/_surface.sh` (duplicam a lógica) e o
`case` de passagem directa neles (`hack:24`, `osint:25`) não inclui `job`,
ao contrário de `_surface.sh:30`. Consequência funcional real: `hack job
submit ...` cai no ramo de linguagem natural em vez do ramo de gestão de
jobs.

## 10. Single points of failure conhecidos

- `AgentRuntime.llm` construído antes da resolução do catálogo (§3) — SPOF
  silencioso de coerência, não de disponibilidade.
- `ModelCatalog.load()` sem fallback visível além de engolir o erro (§7).
- Túnel UM790: já com degradação testada (RAG denso-só) — não é SPOF, é
  degradação correcta.

## 11. Resposta directa aos 10 pontos da Fase 0

1. Múltiplos mecanismos de model resolution → **sim, confirmado, §3**.
2. Múltiplos mecanismos de memória → não; um só `MemoryStore`, mas sem
   niveis temporais (§5).
3. Duplicated policy → não; risco decidido num único sítio. Mas
   confinamento-ao-workspace reimplementado 3x (§4).
4. Duplicated safety gates → não encontrado além do ponto 3.
5. Bypasses possíveis → `_outside_workspace` não cobre `delete`/`run` (§4);
   `hack`/`osint` sem `job` caem em NL parsing em vez de gestão estruturada
   (§9, baixo risco).
6. Pontos de prompt injection → não localizados nesta passagem (fora do
   escopo dos ficheiros lidos); barreira UNTRUSTED não confirmada nem
   refutada (§4) — próxima auditoria deve cobrir `context.py`/
   `mediatools.py`/`documents.py`.
7. Dados que podem sair do ambiente local → MCP default-deny (§6); UM790
   é rede local/túnel, não internet pública.
8. Operações que produzem traceback → não avaliado nesta passagem (exigia
   correr a suite, não só ler código).
9. Caminhos sem validation → `_write_file`/`_run` sem scan de secrets (§4).
10. Caminhos sem observability → `catalog.load()` falha silenciosa (§7);
    `plan_decided` regista um modelo que pode não ser o executado (§3).

## 12. Candidatos a M1 (maior impacto, menor risco)

Ordenados por impacto/risco, não por ordem de execução obrigatória:

- **A — Fechar o circuito catálogo→LLM (§3).** Maior impacto real (a
  promoção PRIMARY no catálogo não faz nada hoje), mas toca
  `runtime.py`/`llm.py` — caminho de execução central. Risco médio.
- **B — Secrets scan simétrico em `_write_file`/`_run` (§4).** Impacto
  de segurança real e concreto, risco baixo-médio (toca `tools.py`,
  reutiliza `looks_secret()` já existente).
- **C — `bin/hack`/`bin/osint` ganham o case `job` (§9).** Impacto pequeno
  mas correctivo de um bug funcional já documentado. Risco muito baixo,
  mudança mecânica de poucas linhas.
- **D — Matar `requires_confirmation` morto e/ou `subagents.py` morto
  (§4, §8).** Zero risco, zero impacto funcional — só remove confusão para
  quem lê o código a seguir.
- **E — `doctor.py`: ligar `_fix_corrupt()` a `--fix`, ou corrigir o
  docstring para não prometer o que não faz (§7).** Risco muito baixo.

Não implementado nada ainda desta lista — decisão de M1 fica para o
utilizador (ver mensagem de chat).

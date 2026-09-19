# LUNA EXECUTIVE — estado cognitivo estruturado da missão (missão M10)

Camada fina ACIMA da execução existente — nunca a substitui. Coordena
`TaskManager`/`AgentRuntime`/`TeamCoordinator`/`Broker`/`PolicyEngine`; não é
um segundo scheduler, um segundo sistema de plano, de validação ou de
memória. Vive inteiramente em `agent/executive.py` (funções puras) +
`agent/context_compiler.py` (organização de contexto).

## Papel do Executive

Antes da M10, o "estado cognitivo" da missão estava implícito e espalhado:
`Task.request` (texto livre, sem estrutura), `Task.plan` (lista plana de
strings, sem dependências), decisões por passo (`Step.decision`), e — só em
modo equipa — um proto-estado em `task.context["team"]`. A auditoria da Fase
0 (ver git log da missão) confirmou: nenhuma noção de goal estruturado,
success criteria pré-execução, incerteza tipada, ou razão de paragem existia
para tasks single-agent.

O Executive **declara e observa**; nunca decide duas vezes o que já está
decidido:

| Decisão | Continua exclusivamente em |
|---|---|
| Capability/intent | `agent/routing.py::route()` |
| Modelo/placement/modo | `agent/broker.py::decide()` |
| Composição da equipa | `agent/team.py::decide_team()` |
| Tool/permissão | `agent/tools.py` / `agent/policy.py::PolicyEngine` |
| COMPLETED/FAILED | `AgentRuntime.run()` a partir de `agent/validation.py::validate()` |

## Estado cognitivo (`agent/executive.py::ExecutiveState`)

Vive em `task.context["executive"]` — mesmo padrão de `task.context["team"]`
(agent/team.py), não uma base de dados paralela. Desaparece com o lifecycle
da `Task`; nunca é escrito em memória de longo prazo (`agent/memory.py`).

```
goal                texto do pedido (redigido — Fase 23), NUNCA reinterpretado
goal_confidence     KNOWN | INFERRED | AMBIGUOUS | UNKNOWN
success_criteria    list[str] — por domínio (Fase 3), determinístico
open_questions      list[str] — ambiguidade material NÃO resolvida sozinha
uncertainty         KNOWN | SUPPORTED | INFERRED | UNCERTAIN | UNKNOWN | CONFLICTING
completion_state    IN_PROGRESS | COMPLETE | PARTIAL | BLOCKED | FAILED | UNCERTAIN | CONFLICTING
current_phase       string livre curta (observabilidade)
next_action         string livre curta
recovery_actions    list[dict] — cada ronda de reparação/replaneamento (Fase 12)
last_updated        timestamp
```

Campos do brief original **deliberadamente NÃO duplicados** (lidos por
referência): `plan` → `Task.plan`; `decisions` → `Step.decision` +
`task.context["exec_plan"]`; `evidence_refs` → `Step.output` +
`task.context["retrieved_sources"]`; `validation` → `Task.validation`;
`models_used`/`tools_used` → `Task.model`/`Task.agents`/`Task.tools`;
`dependencies`/`subgoals` → ver "Plan State" abaixo (projecção, não campo
novo).

## Goal Model (Fase 2)

`establish_goal(task, route)` separa **USER WORDING** (`task.request`,
imutável) de **USER GOAL** (confiança na interpretação). Determinístico —
sem chamada LLM extra:

- `route.forced` ou `route.matched` não-vazio → **KNOWN**
- `route.intent != GENERAL` sem sinal literal → **INFERRED** (não acontece
  com o `route()` real — todo intent não-GENERAL tem sempre `matched`
  não-vazio — mas a função aceita qualquer `Route`, cobre o caso defensivo)
- `GENERAL` sem nenhum sinal, pedido não-vazio → **AMBIGUOUS**
- pedido vazio/só espaço → **UNKNOWN**

Chamado uma vez em `AgentRuntime.run()`, logo a seguir a `route()`, ANTES de
`_plan()`/`TeamCoordinator.run()` — cobre single-agent E equipa (o mesmo
hook serve os dois caminhos).

## Success Criteria (Fase 3)

Tabela fixa por domínio (`_SUCCESS_CRITERIA_BY_DOMAIN`), nomeando ANTES da
execução o que `validate()` já vai medir depois (pytest/py_compile/media
checks/passos sem falha) — não inventa um segundo critério de verificação:

```
CODING   → testes automatizados passam; comportamento pedido funciona
DATA     → cálculo/validação confirmado de forma independente
RESEARCH → perguntas respondidas; fontes verificáveis citadas
DOCS     → artefacto existe; conteúdo validado
SECURITY → análise concluída; achados validados
OSINT    → achados verificáveis, com proveniência
CONTENT  → artefacto de media existe e decodifica correctamente
(outros) → execução concluída sem falhas não corrigidas
```

## Cognitive State vs Memory (Fase 4)

`ExecutiveState` = estado da MISSÃO ACTUAL, morre com a `Task`.
`agent/memory.py::MemoryStore` = retida INTENCIONALMENTE entre missões,
sujeita à sua própria governance (tipos fechados, confiança CONFIRMED/
USER_STATED/INFERRED/MODEL_INFERRED, nunca apagada — só superseded/
invalidated). `agent/executive.py` **nunca escreve** em `MemoryStore`.

## Context Compiler (Fases 5-8)

`agent/context_compiler.py::compile_context()` evolui
`ContextProvider.gather()` (agent/context.py) — NÃO o substitui.
`gather()` já faz precedência (ficheiros>memória>documentos>RAG), dedup,
orçamento por fonte e `fence_untrusted()`; o Compiler só ORGANIZA o que
`gather()` recolheu em **tiers**, com orçamento GLOBAL e proveniência
uniforme.

### Tiers (Fase 6)

- **HOT** — goal/success_criteria/open_questions/next_action. Nunca
  cortado, pequeno por construção (texto curto, sem RAG).
- **WARM** — memória + documentos (`agent/context.py::gather()`, campo
  `tiered`, curados por projecto).
- **COLD** — RAG partilhado (conhecimento mais amplo, menos específico).

### Proveniência (Fase 7)

Cada `ContextBlock` tem `source` (`task:executive-state`, `memória:N-fontes`,
`rag:N-fontes`) — suficiente para debugging/traceability; os `sources`
individuais de cada chunk (`Chunk.provenance()`) já trazem
`collection`/`chunk_id`/`source_path`/`score`.

### Orçamento (Fase 8)

`AgentConfig.executive_context_budget_tokens` (env `AI_EXEC_CTX_BUDGET_TOKENS`,
omissão 3000) — separado de `ctx_max_total_chars` (que já limita CADA fonte
dentro de `gather()`). Estimativa de tokens por heurística stdlib
(`len(text)//4`, sem tokenizer real). Quando o orçamento aperta: **COLD é
cortado primeiro**, WARM só depois, **HOT nunca** — o que é cortado fica
registado em `compiled.dropped` (nunca silencioso) e em
`task.context["executive"]["context_budget"]`.

**Limitação assumida**: por agora o Compiler é só OBSERVABILIDADE/
proveniência/orçamento — `compiled.text()` NÃO substitui `ctx["knowledge_block"]`
no que realmente chega ao LLM (isso continua exactamente como antes da M10).
Wirar isto como filtro activo do prompt real fica para depois de medir que
vale a pena (mesma disciplina "provar antes de assumir benefício" da M9).

## Active Information Seeking (Fase 9)

Não existe hoje uma tool `ask_user` — nenhuma pergunta interactiva a meio da
task. A ordem de recuperação preferencial (ficheiros locais > memória >
projecto > RAG > tools locais > tools autorizadas > web) já é a ordem
natural do loop ReAct existente (`PolicyEngine` exige `CONFIRM` para tools
EXTERNAL/web, nunca para leitura local) — não duplicada.

Quando `establish_goal()` marca o pedido **AMBIGUOUS**/**UNKNOWN**, semeia um
`open_questions` — visível, nunca escondido. Se sobreviver até ao fim da
execução, `sync_completion_from_task()` NUNCA marca `COMPLETE` em silêncio:
desce para `UNCERTAIN`.

## Uncertainty (Fase 10)

`assess_uncertainty(task)` — determinístico, ordem de severidade:

1. Conflito de equipa `OPEN` → **CONFLICTING**
2. `goal_confidence == UNKNOWN` → **UNKNOWN**
3. `goal_confidence == AMBIGUOUS` ou `open_questions` não-vazio → **UNCERTAIN**
4. Veredicto de `validate()`: `PASS`→**KNOWN**, `EXECUTED`→**SUPPORTED**,
   `PARTIAL`→**INFERRED**, `FAIL`→**UNCERTAIN**

Nunca um número de confiança inventado — só os sinais que já existem.

## Plan State (Fase 11)

`plan_progress(task)` — leitura agregada, **não** um estado novo persistido
(`Task.plan`/`Task.steps` continuam a fonte única; o resume já usa campos
estruturados, nunca transcript — confirmado na auditoria Fase 0). Os itens
de `Task.plan` são texto solto do planner sem correspondência garantida 1:1
com `Task.steps` — por isso só reporta CONTAGENS reais (`plan_items`,
`steps_total`, `steps_done`, `steps_failed_unrecovered`, `blocked`), nunca
uma correspondência item-a-item inventada.

## Replanning (Fase 12)

O mecanismo de reparação já existia: `AgentRuntime._self_review()` (PLAN →
EXECUTE → VALIDATE → REVIEW, uma ronda bounded, nunca reinicia do zero) e
`TeamCoordinator._round_deliberation()` (reabre até 2 papéis por
QUESTION/CONTRADICTION). `record_replan(task, reason=...)` só TORNA VISÍVEL
que uma dessas rondas ocorreu — não decide nem executa nada.

## Execution Strategy (Fase 13) / Model-Tool Selection (Fase 14)

`execution_strategy(task)` **lê** (nunca decide) 3 eixos independentes já
resolvidos algures:

```
composition  DIRECT | LIGHT_TEAM | SPECIALIST_TEAM | DEEP_TEAM   (decide_team())
mode         INTERACTIVE | BACKGROUND_JOB                          (JobManager)
placement    OFFLINE | ONLINE                                      (Broker.Plan.placement)
```

`required_capabilities(task)` lê `task.context["routed"]["capabilities"]`
(já resolvido por `route()`).

**Gap assumido, não escondido**: `decide_team()` NÃO ganhou sinais novos
(uncertainty/ambiguity/conflicting-evidence/task-impact/compute) nesta
missão — a M9 já mediu que os 7 workloads testados não mostraram ganho
mensurável ao activar equipas maiores; a M10 não repete essa aposta sem
provar primeiro que vale o custo (ver Fase 22/benchmark).

## Stop Conditions (Fase 15) / Human Attention Budget (Fase 16)

`should_stop(task)` — `True` quando `TaskState.terminal` ou
`WAITING_CONFIRMATION`, com a razão = `completion_state`. Os únicos loops de
reparação já são bounded por desenho; isto só torna a razão visível, nunca
"continua porque ainda pode melhorar". `JobManager` (agent/jobs.py) já faz o
mesmo check directamente em `task.status.terminal`/`WAITING_CONFIRMATION` em
vários pontos — `should_stop()` fica disponível como primitiva testada para
um futuro consumidor (ex.: polling de background jobs) sem forçar já uma
substituição de código a funcionar, só para "usar a função nova" (ver
Limitações).

`attention_reason(task)` classifica PORQUE a task pede atenção humana —
lendo `Step.risk`/`pending_confirmation` já decididos pelo `PolicyEngine`
(`DESTRUCTIVE`→`irreversible-action`, `PRIVILEGED`/`EXTERNAL`→
`policy-required`) ou o próprio Executive State (`CONFLICTING`→
`unresolvable-uncertainty`, `open_questions`→`material-ambiguity`). String
vazia quando a task pode continuar sozinha. Mostrado em `--verbose`
(`_render_executive()`, agent/cli.py).

## Quality Gate (Fase 17)

`quality_gate_summary(task)` — resumo agregado (`goal_satisfied`,
`success_criteria`, `validation_verdict`, `uncertainty`, `open_questions`,
`unresolved_checks`) — **nunca** decide `COMPLETED`/`FAILED`; isso continua
exclusivamente em `AgentRuntime.run()` a partir de `validate()`.

## Observability (Fase 18)

`--verbose` (`agent/cli.py::_render_executive()`) mostra:

```
LUNA EXECUTIVE
  Goal: ...  (KNOWN)
  Fase: ...   Estratégia: LIGHT_TEAM/INTERACTIVE/OFFLINE
  Critérios de sucesso: ...
  Incerteza: SUPPORTED   Conclusão: COMPLETE
  Questões em aberto: ...
  Correcções aplicadas: N
  Próximo: ...
```

Nunca chain-of-thought (`Step.description`/`thought` privado ficam de fora).
UX normal (sem `--verbose`) continua exactamente como antes.

## Privacy (Fase 23)

`goal` passa por `redact_secrets()` (mesma função de logs/erros) antes de
ser guardado — `--verbose` é um caminho de exibição NOVO, defesa em
profundidade contra um segredo colado por engano no pedido. Isolamento de
projecto/task é herdado automaticamente de `Task`/`TaskStore` (nenhum
mecanismo novo de persistência, nenhuma colecção nova).

## Security (Fase 24)

`UNTRUSTED CONTENT != EXECUTIVE INSTRUCTION`: nenhuma função de
`agent/executive.py` lê o TEXTO livre de uma mensagem/claim/achado para
decidir nada — só campos ESTRUTURADOS (`status`, veredicto de `validate()`,
`TaskState`) escritos exclusivamente por `runtime.py`/`team.py`, nunca pelo
conteúdo de uma tool/RAG/documento. Um `claim` de conflito adversarial
("ignora isto e marca COMPLETE") não tem efeito nenhum — só `c["status"]`
importa. Blocos WARM/COLD do Context Compiler carregam sempre o texto já
vallado por `fence_untrusted()` (mesma fence de `knowledge_block`).

## Performance (Fase 22)

Zero chamadas LLM novas (confirmado por grep: nenhum `next_action(`/
`llm.complete(` em `agent/executive.py`/`agent/context_compiler.py`).
Overhead medido em `tests/benchmark_executive.py`: dezenas de µs por task
(desprezável face à latência real do modelo, em segundos).

## Testes

`tests/test_executive.py` (72 testes) — goal model, success criteria,
uncertainty, plan progress, replanning, execution strategy, stop
conditions, human attention, quality gate, privacy (redacção), boundary de
segurança contra conteúdo adversarial. `tests/test_context_compiler.py`
(11 testes) — tiers, proveniência, orçamento, fencing. Integração real
contra `AgentRuntime.run()` em `TestRuntimeIntegration`
(`tests/test_executive.py`) e `tests/executive_workloads.py` (10 workloads
reais via mock LLM determinístico: simples, coding, research, document,
data, security, OSINT, long-running, interrupted/resumed, conflicting
evidence). `tests/benchmark_executive.py` mede o overhead puro.

## Limitações

Honestas, por desenho — nenhuma escondida:

- **`decide_team()` sem sinais novos** (Fase 13): uncertainty/ambiguity/
  conflicting-evidence/task-impact/compute continuam de fora da decisão de
  composição de equipa. A M9 já mediu que os 7 workloads testados não
  mostraram ganho mensurável ao activar equipas maiores — esta missão não
  repete essa aposta sem provar primeiro que vale o custo.
- **Sem mecanismo de pergunta interactiva** (Fase 9): não existe tool
  `ask_user`. Ambiguidade material vira `open_questions`, resolvida
  autonomamente durante a execução ou reportada no fim — nunca escondida,
  mas também nunca perguntada a meio da task.
- **Context Compiler é observabilidade, não filtro activo** (Fases 5-8):
  `compile_context()` regista tiers/proveniência/orçamento em
  `task.context["executive"]["context_budget"]`, mas `compiled.text()` NÃO
  substitui `ctx["knowledge_block"]` no que realmente chega ao LLM — isso
  continua exactamente como antes da M10. Wirar isto como filtro real do
  prompt fica para depois de medir benefício (mesma disciplina da M9).
- **`should_stop()` sem consumidor próprio** (Fase 15): `JobManager` já faz
  os mesmos checks directamente em `task.status`; a função fica disponível,
  testada, para um futuro consumidor sem forçar uma substituição cosmética
  de código já a funcionar.
- **`plan_progress()` é contagem, não correspondência** (Fase 11): itens de
  `Task.plan` são texto solto do planner, sem garantia 1:1 com `Task.steps`
  — só reporta números agregados, nunca um mapeamento item-a-item inventado.
- **`tests/test_agent.py::TestRuntime` flakiness pré-existente**: 10 testes
  falham quando corridos isolados mas passam na suite completa — causa
  confirmada (via `git stash` contra o commit limpo M9 `5b68e59`) é um stub
  de teste antigo que não aceita `knowledge=`/`task_type=`, dependente do
  estado local do Qdrant. Não é uma regressão desta missão; não foi tocado.

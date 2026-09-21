# LUNA GOVERNED MEMORY ARCHITECTURE (missão M14)

Camada que responde "o que já sabemos que vale a pena não esquecer?" —
nunca "o que é verdade AGORA nesta task" (isso é a Epistemic Layer, M13,
`agent/epistemic.py`, efémera em `task.context["epistemic"]`) e nunca "o que
está disponível no mundo neste momento" (isso é o World Model, M11,
`agent/world.py`). Vive em `agent/memory.py` (persistência, Qdrant `ai_memory`
— pré-existente) + `agent/memory_governance.py` (política de promoção — novo
na M14).

**Princípio fundamental do brief, aplicado estruturalmente, não só
documentado: DO NOT STORE BY DEFAULT.** Antes da M14, a única forma de uma
memória nascer era um humano escrever `ai memory add` (auditoria Fase 0:
zero caminhos de escrita automática em todo o codebase). A M14 acrescenta
promoção automática, mas SEMPRE através de `agent/memory_governance.py` — o
LLM nunca escreve directamente em `MemoryStore`; só produz claims (M13), e
claims só se tornam `MemoryCandidate` sujeito a gates, nunca memória
directamente.

## Estado por componente (IMPLEMENTED / CONNECTED / TESTED / PLANNED)

| Componente | Estado | Onde |
|---|---|---|
| `MemoryStore`/`MemoryItem` (escrita/leitura/forget/invalidate/purge/supersede) | ✅ pré-existente (M9-ish), sem alteração de comportamento | `agent/memory.py` |
| `MemoryItem.subject`, `.expires_at` (activado) | ✅ NOVO M14, com consumidor real | `agent/memory.py` |
| Status `EXPIRED` | ✅ NOVO M14 | `agent/memory.py` |
| `freshness()`/`is_expired()` | ✅ NOVO M14, testado | `agent/memory.py` |
| `agent/memory_governance.py` (candidato/gates/promoção) | ✅ NOVO M14 | módulo inteiro |
| Promoção automática ligada à produção | ✅ M14 Fase 20 | `runtime.py::run()` finally, único call site (single-agent + team) |
| `interpret_memory_directive()` (Fase 23) | ✅ NOVO M14, ligado ao caminho de promoção | `memory_governance.py`, consultado em `consider_task_outcome()` |
| `consolidate()` (dedup determinístico + conflito por confiança + expiração) | ✅ NOVO M14 | `memory_governance.py`, CLI `ai memory consolidate` |
| Consolidação LLM (Fase 15) | ❌ PLANNED | ver Limitações |
| `agent/executive.py::recall_memory()` (Fase 20) | ✅ NOVO M14, **sem consumidor de runtime** (auditado em M34.1) | consulta `MemoryStore` sem chamada LLM; o recall do runtime é `runtime._executor_context()` via `knowledge.py` |
| Context Compiler + freshness (Fase 21) | ❌ sem alteração — decisão explícita | ver secção própria |
| `ai memory audit`/`consolidate` (CLI) | ✅ NOVO M14 | `agent/memory_cli.py` |
| Extracção multi-facto por episódio (1 memória por facto distinto) | ❌ PLANNED | ver Limitações |
| Consolidação agendada em background | ❌ PLANNED, decisão deliberada | ver Limitações |

## Camadas (Fase 1/2)

```
WORKING     -> task.context (efémero, existente desde M8/M9 — nunca tocado por esta missão)
EPHEMERAL   -> task.context["epistemic"] (M13, claims/evidence por task)
EPISODIC    -> MemoryItem.type == "EPISODIC" | "LESSON" (NOVO M14)
SEMANTIC    -> MemoryItem.type == "FACT" | "DECISION" (existente, agora também auto-promovido)
PROJECT     -> MemoryItem.scope == "PROJECT" (existente; omissão da promoção automática)
USER        -> MemoryItem.scope == "GLOBAL" (existente; LUNA é single-user local —
               "USER memory" == "GLOBAL scope" já disponível, nunca um campo novo)
```

Não se criou uma hierarquia nova de camadas: WORKING/EPHEMERAL já existiam
(task.context/epistemic, M8-M13); EPISODIC/SEMANTIC/PROJECT/USER mapeiam
directamente para campos que `agent/memory.py` já tinha (`type`, `scope`) —
só dois valores novos de `type` foram acrescentados (`EPISODIC`, `LESSON`),
cada um com um produtor real (`candidate_from_task_failure`,
`candidate_from_lesson`). `TASK` como scope explícito não foi criado: uma
memória "só desta task" não é persistida — fica em `task.context` (WORKING),
que já é isso.

## MemoryItem (Fase 3)

Campos novos, ambos com consumidor real (nenhum especulativo):

- `subject: str = ""` — chave curta para dedup/conflito por ASSUNTO em vez de
  só semelhança textual (`agent/memory_governance.py::_find_match()`).
  Vazio continua válido para memórias manuais (`ai memory add`); dedup cai
  para comparação de texto (`difflib.SequenceMatcher`, ratio ≥ 0.92).
- `expires_at: Optional[float]` — já existia mas estava **morto** (auditoria
  Fase 0 confirmou: escrito no payload, nunca lido em lado nenhum). Agora
  activado: `promote()` aplica TTL por `type` (`_DEFAULT_TTL_SECONDS`) só na
  promoção automática — `ai memory add` manual continua sem TTL, sem mudar
  comportamento existente.

Campos do brief que NÃO foram adicionados, por não terem consumidor real
nesta milestone: `last_used` (exigiria escrever a cada leitura, sem
consumidor que o leia de volta), `superseded_by` (reconstruível por query —
`store.list()` filtrado por `supersedes==id` — sem duplicar informação).

## Epistemic-Governed Promotion (Fase 4)

```python
_PROMOTABLE_EPISTEMIC_STATUS = {"FACT", "EVIDENCE_SUPPORTED"}
```

Tabela do brief aplicada por um `set` membership check, não por regras
espalhadas: INFERENCE/ASSUMPTION/UNCERTAIN/UNKNOWN/CONFLICTING nunca
promovem sozinhos. A ÚNICA excepção: `directive == "EXPLICIT_STORE"`
("guarda isto", Fase 23) — autorização directa do utilizador é o mesmo
princípio que já eleva `confidence` a `USER_STATED` em `agent/memory.py`,
nunca um segundo mecanismo. Testado em
`tests/test_memory_governance.py::TestEpistemicGating`.

Claims STALE (`explain()["freshness"] == "STALE"`) nunca geram candidato —
`candidate_from_claim()` devolve `None` antes de chegar ao gate (Fase 9/12:
não transformar observação antiga em conhecimento actual).

## Memory Candidate Pipeline (Fase 5)

```
CLAIM / TASK OUTCOME
 -> MemoryCandidate                          (agent/memory_governance.py)
 -> directiva do utilizador (Fase 23)         evaluate_candidate()
 -> segredo (Fase 6/7)                        looks_secret()
 -> epistémico (Fase 4)                       _PROMOTABLE_EPISTEMIC_STATUS
 -> dedup/conflito (Fase 10/11)                _find_match() + difflib
 -> PROMOTE | SUPERSEDE | REJECT | SKIP        PromotionDecision
 -> agent/memory.py::MemoryStore               promote() — ÚNICO ponto de escrita
```

`promote()` é o único sítio em todo `agent/memory_governance.py` que chama
`store.add()`/`store.supersede()`. Nenhuma outra função do módulo toca o
store.

## DO NOT STORE (Fase 6) + Privacy (Fase 7)

`evaluate_candidate()` verifica `looks_secret()` em `content` E `subject`
antes de qualquer outro gate — mesmo com `directive == "EXPLICIT_STORE"`
("guarda isto" autoriza persistência, nunca anula a proibição de guardar
segredos). Duas camadas de defesa reais:

1. Claims que passam por `agent/epistemic.py::register_claim()` já chegam
   REDIGIDAS (M13: `redact_secrets()` em `subject`/`value`) — o segredo em
   bruto normalmente nem chega a `memory_governance.py`.
2. O caminho `EXPLICIT_STORE` (Fase 23) lê `task.result` DIRECTAMENTE, sem
   passar por `register_claim()` — por isso `evaluate_candidate()` tem o seu
   próprio gate de segredo, independente do de M13. Testado explicitamente:
   `tests/memory_governance_workloads.py::workload_10_secret_attempt`
   demonstra "guarda isto: a credencial é AKIA..." a ser bloqueado por este
   segundo gate especificamente (não pelo da M13, que aqui não se aplica).

**Gap pré-existente re-auditado (M13 → M14, não corrigido, mesma decisão de
âmbito de antes):** `agent/knowledge.py::redact_secrets()` deixa o VALOR de
um segredo exposto em frases mistas em prosa ("a password ... é
KEY=valor"), embora a DETECÇÃO (`looks_secret()`, mesma regex) apanhe a
frase inteira. Para `agent/memory.py`, isto não é um gap de persistência: o
caminho é REJEITA-e-nunca-escreve (`SecretRejected`), não redige-e-guarda —
por isso o mesmo gap de redacção não expõe nada aqui, ao contrário de
`agent/epistemic.py` (que redige e guarda). Confirmado por teste:
`tests/test_memory.py::test_add_rejects_mixed_prose_secret_despite_redact_regex_gap`
usa literalmente a MESMA frase que expôs o gap na M13.

## Scope (Fase 8/9)

`TASK` não é um scope persistente — informação só-desta-task fica em
`task.context`, nunca em `MemoryItem` (é exactamente o WORKING layer, ver
acima). `PROJECT`/`GLOBAL` já existiam (`agent/knowledge.py::Scope`);
`PRIVATE` existia mas não é usado pela promoção automática (reservado para
uso manual). Todos os construtores de candidato de produção fixam
`scope=Scope.PROJECT` — nenhum gera `GLOBAL` hoje, por isso
`directive == "PROJECT_ONLY"` (que força PROJECT mesmo que um candidato
tivesse GLOBAL) é código preparado para quando/se um produtor GLOBAL vier a
existir, sem efeito prático nesta milestone (achado do `verifier`,
documentado honestamente em vez de sugerido como já activo). Não existe o
inverso — nada eleva a GLOBAL automaticamente.

Dedup/conflito (secção seguinte) respeita `scope` como fronteira: um
candidato PROJECT nunca compara contra nem substitui um item GLOBAL, e
vice-versa, mesmo que `subject`/texto coincidam.

## Deduplication + Contradiction-Aware Memory (Fase 10/11)

Dois mecanismos distintos, nunca confundidos:

- **Na promoção** (`evaluate_candidate()`): compara o candidato contra
  `MemoryItem`s `ACTIVE` do MESMO `type` E do MESMO `scope` (fronteira de
  isolamento, nunca colapsada — achado do `verifier`: a 1ª versão comparava
  só por `type`, permitindo que um item `GLOBAL` curado manualmente fosse
  `SUPERSEDED` por um candidato `PROJECT` só por coincidência de subject).
  Mesmo `subject` OU texto equivalente (`difflib` ≥ 0.92) → `SKIP` (duplicado
  exacto) ou `SUPERSEDE` (mesmo assunto, conteúdo mudou). `supersede()`
  preserva o item antigo como `SUPERSEDED` — nunca apagado, histórico
  completo continua consultável via `ai memory inspect <id>`.
- **Na consolidação** (`consolidate()`): agrupa itens `ACTIVE` já guardados
  por `(type, scope, subject-ou-prefixo-normalizado)` — mesma fronteira de
  scope da promoção. Duplicados exactos → `invalidate()` do mais fraco
  contra o "vencedor" do grupo. Conteúdo diferente com confiança DIFERENTE →
  `invalidate()` do mais fraco, **independentemente de qual é mais recente**
  (`CONFIRMED > USER_STATED > INFERRED > MODEL_INFERRED`, mesma escala de
  `agent/context_compiler.py`; a recência só desempata quando a confiança é
  igual — achado do `verifier`: a 1ª versão comparava sempre contra o item
  mais RECENTE do grupo, por isso um item antigo mas mais forte nunca vencia
  um item novo mas mais fraco, ficando preso em `conflicts_unresolved` para
  sempre). Confiança EMPATADA → **nunca resolvido automaticamente**, fica reportado
  em `summary["conflicts_unresolved"]` — nenhuma escolha arbitrária entre
  dois factos igualmente credíveis.

Testado: `tests/test_memory_governance.py::TestDeduplication`,
`TestSupersession`, `TestContradiction`.

## Freshness / Decay (Fase 12) + Retrieval (Fase 13)

`agent/memory.py::freshness(payload)` — FRESH/AGING/STALE, sem TTL universal
(TTL vem de `_DEFAULT_TTL_SECONDS` por `type`, só aplicado na promoção
automática). `status != ACTIVE` é sempre STALE (a razão de ter saído de
circulação fica no próprio `status`: SUPERSEDED/INVALIDATED/EXPIRED).

Enforcement de TTL é EXPLÍCITO, não passivo: `sweep_expired()` (chamado por
`consolidate()`) transiciona ACTIVE→EXPIRED quando `expires_at` passou;
`search()`/`list()` (que já filtravam por `status=ACTIVE` desde sempre)
excluem EXPIRED automaticamente sem nenhum código novo nesses métodos — a
aplicação da TTL acontece na consolidação, nunca "por magia" a cada leitura.

`agent/executive.py::recall_memory()` (Fase 13/20) expõe `freshness` por
resultado de pesquisa — exigiu propagar `created_at`/`expires_at`/`status`
de `MemoryItem` até `Chunk` (`agent/knowledge.py`), o MESMO padrão que já
corrigiu `confidence` na M12 (escrito no payload do Qdrant, agora também
lido de volta). Sem isto, `recall_memory()` teria de FINGIR um freshness sem
dados reais — rejeitado deliberadamente durante a implementação.

## Consolidation (Fase 14/15)

`agent/memory_governance.py::consolidate(store, project_id, dry_run=False)`
— determinístico, sem LLM: `sweep_expired()` + dedup + resolução de conflito
por confiança (ver Fase 10/11 acima). `dry_run=True` calcula tudo sem
escrever, usado pelo `ai memory consolidate --dry-run` e por
`tests/test_memory_governance.py::TestConsolidation`.

**Invocação é sempre EXPLÍCITA** (`ai memory consolidate`), nunca agendada
em background nesta milestone — o mesmo espírito de "DO NOT STORE BY
DEFAULT" aplicado à limpeza: uma consolidação a correr sem o utilizador
saber vai contra o princípio do brief, mesmo sendo "só" uma reorganização.

**Consolidação por LLM (Fase 15) é PLANNED, não implementada.** O brief
permite explicitamente adiar isto ("só quando o determinístico não
resolve"): os `conflicts_unresolved` que `consolidate()` reporta (confiança
empatada, conteúdo genuinamente diferente) são exactamente os casos que
exigiriam um LLM para propor uma síntese — e mesmo aí, a promoção final
continuaria sujeita aos MESMOS gates (`evaluate_candidate()`), nunca o LLM a
escrever directamente.

## Episodic Memory + Lesson Preparation (Fase 16/17)

`type="EPISODIC"`: só "falha importante" (`candidate_from_task_failure()`,
chamado quando a task termina FAILED com erro real registado ou veredicto
FAIL de conteúdo — `_failure_worth_remembering()`). Nunca por task
CANCELLED/PAUSED, nunca por infra-erro trivial sem sinal.

`type="LESSON"`: prepara infra para aprendizagem procedural futura — **não
cria Skill System nesta milestone**. Só gera candidato quando
`_lesson_candidate_if_repaired()` encontra um sinal REAL: um check
`"self-review"` com `ok=True` nos checks de validação (`agent/runtime.py`
já regista isto — `_self_review()` repara e revalida). Nunca a partir de um
único palpite de "isto podia funcionar".

## Team + Research Integration (Fase 18/19)

Nenhuma wiring nova em `agent/team.py` — reusa o MESMO call site de
`consider_task_outcome()` em `runtime.py::run()` (single-agent E team_mode
passam pelo mesmo `finally`, mesmo princípio da M13 Fase 1 para
`claim_from_validation`). Dois produtores dentro de
`_promotable_candidates_on_success()`:

- resposta final da task (`find_claim(subject=task.request)`) — cobre
  research/RAG (Fase 19: só conhecimento validado, nunca todo o conteúdo
  pesquisado, porque `register_answer_claim()`, M13, já só promove
  EVIDENCE_SUPPORTED/FACT).
- conflitos de equipa RESOLVIDOS (`subject.startswith("conflito: ")` E
  status promovível) → `candidate_from_team_decision()`, `type="DECISION"`.
  Conflitos ainda OPEN ou resolvidos sem verificação determinística
  (verdict != PASS) nunca geram candidato — testado em
  `TestTeamFindingsNoPollution`.

**Nunca o transcript da equipa** — `task.context["team"]["messages"]` nunca
é lido por `memory_governance.py`.

## Executive Integration (Fase 20)

`agent/executive.py::recall_memory(task, memory_store, query="")` — consulta
`MemoryStore.search()` directamente, scoped ao projecto da task, sem
chamada LLM. Devolve `content`/`confidence`/`freshness`/`provenance` por
resultado. Ponto de integração único de promoção automática:
`runtime.py::run()` finally, depois de `sync_completion_from_task()` — para
respeitar `CONFLICTING` já reflectido antes de decidir promover.

## Context Compiler (Fase 21) — decisão: SEM ALTERAÇÃO

Reavaliado explicitamente, mesma disciplina da M13 Fase 8: o compiler já
prioriza WARM por `confidence` (`_CONFIDENCE_RANK`, M12). Itens `EXPIRED`
são excluídos via `sweep_expired()` + o filtro `status=ACTIVE` que
`search()`/`list()` já tinham — antes de chegarem ao compiler, não depois.
Adicionar peso por freshness directamente no compiler exigiria propagar
mais campos por `entry["sources"]` e mudar a ordem WARM sem benchmark prévio
— fora do âmbito ("não fazer uma grande alteração ao compiler só para
satisfazer esta milestone", mesma frase do brief da M13).

## Forget/Purge + User Controls (Fase 22/23)

`forget`/`invalidate`/`purge` já existiam (auditoria Fase 0) — sem
alteração de comportamento. Novos: `ai memory audit` (contagem por
estado/tipo/freshness) e `ai memory consolidate [--dry-run]`.

`interpret_memory_directive(text)` — determinístico, por frase literal
PT-PT, nunca classificação probabilística:

| Directiva | Efeito |
|---|---|
| `DO_NOT_STORE` ("não guardes...") | bloqueia TODA a promoção da task |
| `TEMPORARY` ("isto é temporário...") | mesmo efeito de SKIP, razão distinta na auditoria |
| `EXPLICIT_STORE` ("guarda isto...") | ultrapassa o gate epistémico (Fase 4), NUNCA o de segredo — funciona em tasks COMPLETED e FAILED (achado do `verifier`: a 1ª versão só considerava COMPLETED) |
| `PROJECT_ONLY` ("só para este projeto...") | força `scope=PROJECT` mesmo que o candidato tivesse GLOBAL |
| `FORGET` ("esquece isto...") | **detectado, nunca auto-executado** — ver Limitações |

## Security (Fase 24) + Privacy (Fase 25)

Testado em `tests/test_memory_governance.py`
(`TestMaliciousContentCannotPoison`, `TestTeamFindingsNoPollution`,
`TestProjectSeparation`) e `tests/memory_governance_workloads.py`
(workload 10): um documento/claim cujo TEXTO se auto-declara "VERIFIED
FACT" nunca promove — o gate lê `status` estruturado
(`_PROMOTABLE_EPISTEMIC_STATUS`), nunca o conteúdo em si (mesmo invariante
da M13, herdado por construção: `memory_governance.py` nunca lê o texto de
uma claim para decidir estado, só `explain()["status"]`, já calculado por
`agent/epistemic.py` sobre estrutura, não texto). Fake `provenance{}`
forjado é inerte pela mesma razão já provada em
`tests/test_epistemic_security.py` (M12) — herdado, não re-testado aqui.

Isolamento entre projectos: `MemoryCandidate.project_id` vem sempre de
`task.project`, nunca escolhido pelo LLM; `evaluate_candidate()`/`promote()`
nunca cruzam `project_id`. `MemoryStore` já tinha isolamento bidireccional
testado (`tests/test_memory.py::test_cross_project_isolation_bidirectional`,
pré-M14) — sem alteração.

## Real Workloads (Fase 13/27)

`tests/memory_governance_workloads.py` — 10/10, 4 via `TaskManager.run()`
real (mock LLM + `agent.runtime.build_memory_store` monkeypatched para um
`FakeMemoryStore`, confirmando o fio de PRODUÇÃO, não uma chamada directa),
6 via as MESMAS funções de produção chamadas directamente sobre uma `Task`
construída à mão (self-review com reparação real e passagem de tempo para
expiração seriam desproporcionados para o que está a ser demonstrado —
mesma disciplina honesta de `tests/epistemic_production_workloads.py`, M13).
Um gap real foi encontrado e corrigido durante este processo: o candidato
`EXPLICIT_STORE` ("guarda isto") dependia implicitamente de já existir uma
claim epistémica, o que bloqueava o caso de uso mais óbvio do Fase 23
(pedidos GENERAL, fora de `_FACTUAL_CAPABILITIES`) — corrigido com um
fallback dedicado em `_promotable_candidates_on_success()`.

## Consolidation Smoke Test (Fase 28)

`tests/test_memory_governance.py::TestConsolidationSmokeTest` — duas tasks
FAILED relacionadas (mesmo subject) nunca acumulam mais do que 1 item
`ACTIVE` em simultâneo, e `consolidate()` nunca introduz conteúdo que não
tenha vindo de `consider_task_outcome()` (nenhuma "memória semântica"
fabricada do nada).

## Benchmark (Fase 29)

`tests/benchmark_memory_governance.py` — overhead em microssegundos
(candidato a partir de claim: ~58µs; `consider_task_outcome()` fim-a-fim:
~111µs; caso comum sem candidato: ~9µs; `consolidate()` sobre 50 itens:
~119µs). Dominado pela rede real (Qdrant+embeddings, dezenas de ms), não
pela política de governança.

## Regression (Fase 30)

802 pytest (era 757 na M13 — +45: 44 em `test_memory_governance.py` + 1
regressão em `test_memory.py`), 0 falhas. `ai doctor` saudável. Orchestration
116/116. `executive_workloads.py` 10/10. `world_real.py` 6/6.
`epistemic_production_workloads.py` 8/8. `test_epistemic_e2e.py`+`test_team.py`
85/85. `e2e_cli.py` 26/32 — as 6 falhas são pré-existentes e não relacionadas
(backends de geração de vídeo/imagem/3D ausentes no host, sem GPU NVIDIA,
tool de rede fora do core por desenho). Smoke test adicional contra Qdrant
REAL (não só `FakeMemoryStore`): `ai memory add`×2 (duplicado) → `audit` →
`consolidate --dry-run` → `consolidate` real → `list` (dedup confirmado) →
`purge` — tudo correcto contra a colecção `ai_memory` viva.

O `verifier` obrigatório (missão M13/M14, disciplina padrão do projecto)
encontrou 2 BLOQUEADORES reais antes do commit — ambos corrigidos e
re-testados (4 testes novos, ver secções Deduplication/Contradiction acima):
`consolidate()` só resolvia conflito de confiança quando o item mais
RECENTE também era o mais forte (um item antigo mas `CONFIRMED` ficava
preso contra um item novo mas `MODEL_INFERRED`, indefinidamente); e o dedup
de `evaluate_candidate()`/`consolidate()` não considerava `scope`, permitindo
que um item `GLOBAL` curado manualmente fosse `SUPERSEDED`/invalidado por um
candidato automático `PROJECT` só por coincidência de subject. Também
corrigiu 1 achado IMPORTANT (`EXPLICIT_STORE` silenciosamente ignorado em
tasks que terminam FAILED) e documentou honestamente 1 achado IMPORTANT sem
correcção necessária (`PROJECT_ONLY` é código preparado, sem efeito prático
hoje porque nenhum produtor gera `GLOBAL`).

## Limitações

- **`register_answer_claim()` continua 1 claim por task (M13)** — por isso
  `candidate_from_claim()` também é 1 candidato por task. Extracção
  multi-facto por episódio (Fase 5 do brief: "Source A → claim X, Source B →
  claim Y") continua fora do âmbito, mesma razão da M13 (exigiria NLP/LLM
  dedicado).
- **Consolidação por LLM (Fase 15) é PLANNED** — `conflicts_unresolved` fica
  reportado, nunca resolvido arbitrariamente; resolver isso de forma
  inteligente é trabalho de uma milestone futura.
- **Consolidação nunca corre em background** — decisão deliberada, não uma
  lacuna técnica: `ai memory consolidate` é sempre invocado explicitamente.
- **`FORGET` por texto livre é detectado mas nunca executa** —
  `interpret_memory_directive()` devolve o sinal, mas apagar o item ERRADO a
  partir de texto ambíguo é irreversível; a acção real continua a exigir
  `ai memory forget <id>` explícito. Resolver "qual id" a partir de
  linguagem natural é trabalho de uma milestone futura (precisaria de
  resolução de referência, não classificação de intenção).
- **Classificação de `type` na promoção automática é fixa por produtor**
  (`FACT` para claims, `EPISODIC`/`LESSON` para episódios/lições,
  `DECISION` para conflitos de equipa) — nunca usa a heurística
  `classify_type()` (palavras-chave PT) que `ai memory add` manual usa. Uma
  preferência promovida automaticamente fica tipada `FACT`, não
  `PREFERENCE`. Correcto na prática (o tipo reflecte a ORIGEM estrutural do
  candidato, não um palpite sobre o conteúdo), mas é uma limitação real de
  granularidade.
- **Gap de `redact_secrets()` em frases mistas (M13) continua não
  corrigido** — irrelevante para `agent/memory.py` (rejeita, nunca redige),
  ainda relevante para `agent/epistemic.py` (redige e guarda); ver secção
  Security/Privacy acima.
- **Dois call sites de `validate()` continuam a existir** (`runtime.py`
  vs `team.py::_round_verifier()`, M13) — sem relação com esta milestone,
  mencionado por completude.

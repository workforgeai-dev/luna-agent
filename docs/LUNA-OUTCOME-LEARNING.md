# LUNA Outcome Learning & Adaptive Optimization (missão M20)

## O que é

Um módulo novo, `agent/outcome_learning.py`, que fecha o ciclo
`TASK -> ESTRATÉGIA -> EXECUÇÃO -> VERIFICAÇÃO -> DESFECHO -> EXPERIÊNCIA
ESTRUTURADA -> AGREGAÇÃO -> DECISÃO FUTURA`. Um desfecho é **EVIDÊNCIA**
sobre uma decisão, nunca uma regra universal: "TEAM teve sucesso desta vez"
nunca vira "TEAM é melhor" sem amostra suficiente E contexto
correspondente. Nada disto substitui `PolicyEngine` (autorização),
`agent/adaptive_planner.py` (a decisão em si), `agent/memory_governance.py`
(persistência governada) ou `agent/epistemic.py` (tecto de confiança) —
`outcome_learning.py` COMPÕE todos estes, nunca os reimplementa.

**LEARNING != AUTHORITY. LEARNING != POLICY. LEARNING != PERMISSION.
LEARNING != FACT. LEARNING != EXECUTION.** Um ajuste aprendido é sempre
`BASELINE + EVIDÊNCIA VALIDADA`, nunca `EVIDÊNCIA SUBSTITUI BASELINE` — e
nunca vence um override explícito do operador (`--team`/`--single`).

## Porque é que isto é preciso

M16 (`adaptive_planner.py`) decide estratégia a partir de sinais
determinísticos ANTES da execução (complexidade, domínio, skill candidata).
M17-M19 acrescentaram replaneamento, simulação/rollback e reparação — mas
nenhuma dessas missões olha para trás: cada task decide a sua estratégia do
zero, sem nunca perguntar "esta combinação de estratégia+contexto já
funcionou antes, neste projecto?". M20 fecha esse ciclo, mas com uma
disciplina central: **nunca aprender de uma amostra pequena, nunca aprender
sem verificação real, e nunca deixar o aprendido dominar a decisão base**.

## Arquitectura — composição, nunca substituição

```
AgentRuntime.run()  [runtime.py]
 -> decide_strategy(..., memory_store=self.memory_store)     [adaptive_planner.py]
     -> assess_complexity() / _evidence_requirement()         inalterado (M16)
     -> _evaluate_skill_reuse(..., memory_store, config)
         -> skill_learning_adjustment()  [NOVO, M20]  BASELINE<->ADOPT
            só quando SUPPORTED/STRONG — nunca toca REJECT/ADAPT
     -> if explicit_single / elif team_force: ...             inalterado — a
        aprendizagem NUNCA é sequer chamada nestes dois ramos (por
        construção do control-flow, não por um `if` extra)
     -> else: _decide_team(..., memory_store, config)
         -> team_learning_adjustment()  [NOVO, M20]  delta bounded
            [-0.2,+0.2] somado a quality_gain ANTES de team_worth_it()
 -> log.emit("learning.decision_adjusted" | "learning.insufficient_evidence")
    [NOVO, M20] só quando de facto houve ajuste ou gate INSUFFICIENT_DATA

... execução normal, inalterada (M1-M19) ...

finally (AgentRuntime.run(), ao lado de consider_task_outcome() já existente)
 -> record_outcome(task, self.memory_store)  [NOVO, M20]
     -> classify_outcome_trust()   reusa validation.py + epistemic.py
     -> build_outcome_record()     só campos com consumidor real
     -> candidate_from_learning_outcome()  [memory_governance.py, NOVO]
        -> evaluate_candidate() -> promote()   MESMO pipeline governado
           de qualquer outra memória (M14), nunca um 2º escritor
 -> log.emit("learning.outcome" | "learning.conflict")
```

## Ownership (nunca cruzado)

| Módulo | Dono de | Nunca decide |
|---|---|---|
| `outcome_learning.py` | classificação de trust do desfecho, agregação contextual, incerteza (Wilson), classificação causal, ajustes aditivos bounded | estratégia final (`adaptive_planner.py` decide sempre), persistência (só produz candidatos), autorização |
| `adaptive_planner.py` (M16) | a decisão de estratégia/skill/team em si — `decide_strategy()` continua o ÚNICO ponto de decisão | aprendizagem (delega a `outcome_learning.py`, só consome o ajuste) |
| `memory_governance.py` (M14) | dedup/segredo/scope/epistémico/TTL — MESMO pipeline para OUTCOME que para FACT/DECISION/EPISODIC | nunca um 2º pipeline de escrita |
| `epistemic.py`/`validation.py` | veredicto real e tecto de confiança (FACT exige DETERMINISTIC_CHECK) — reusados sem alteração | `outcome_learning.py` nunca inventa uma 2ª noção de "verificado" |
| `team.py` (`team_worth_it`) | fórmula de custo/benefício da equipa — inalterada | M20 só ajusta um dos INPUTS (`quality_gain`), nunca o cálculo |

## Outcome Model

`build_outcome_record(task, trust=...)` produz um dicionário com **só
campos com consumidor real de aprendizagem** — nunca prompt, tool-output ou
chain-of-thought:

| Campo | Tipo | Consumidor |
|---|---|---|
| `trust` | enum (5 valores) | gate de elegibilidade para persistência |
| `context.domain/complexity/ambiguous` | enum/bool | `aggregate()` filtra por estes |
| `strategy`, `team_mode`, `skill_id`, `skill_action` | enum/bool/id governado | `team_learning_adjustment()`/`skill_learning_adjustment()` |
| `model` | string do catálogo | agregação observacional (MODEL LEARNING) |
| `verification_level` | enum | observabilidade |
| `replans`, `consecutive_failures_peak`, `tool_calls` | int | observabilidade/futuras dimensões |
| `repair_used`, `repair_strategies` | bool/enum fechado | ligação a M19, observacional |
| `latency_s` | float | **NUNCA lido por nenhum ajuste de decisão** (ver Uncertainty vs Latency) |
| `task_status`, `ts` | enum/float | bookkeeping |

Nenhum campo é texto livre do utilizador ou do modelo — `task.request` e
`task.result` nunca entram no registo (testado em
`tests/test_m20_security.py::Test05`).

## Trust Model — TRUSTED OUTCOME

`classify_outcome_trust(task)` reusa exclusivamente `task.validation`
(veredicto real de `validation.py`) e `epistemic.find_claim()` (tecto FACT
exige `DETERMINISTIC_CHECK`) — nunca `returncode==0` nem auto-relato do
modelo:

```
CONFLICTING            claim epistémico em conflito (vence sempre, primeiro)
VERIFIED_SUCCESS       verdict PASS + pelo menos 1 check de CONTEÚDO, todos ok
VERIFIED_FAILURE       verdict FAIL + pelo menos 1 check de conteúdo falhado
VERIFIED_PARTIAL       falha de infra/excepção (sem check de conteúdo) OU verdict PARTIAL
UNVERIFIED             verdict EXECUTED sem claim FACT/EVIDENCE_SUPPORTED, ou sem validation
```

Só `VERIFIED_SUCCESS`/`VERIFIED_PARTIAL`/`VERIFIED_FAILURE`
(`_LEARNING_ELIGIBLE_TRUST`) chegam a `candidate_from_learning_outcome()` —
`UNVERIFIED`/`CONFLICTING` nunca são persistidos como evidência (mas o
trust fica sempre visível no evento `learning.outcome`, para
observabilidade honesta mesmo quando nada foi aprendido).

## Persistência — "NO SECOND MEMORY SYSTEM"

Investigação prévia (preflight M19) confirmou: nenhum mecanismo de
agregação estruturada existe fora de `agent/memory_governance.py`; Qdrant
(`agent/qstore.py`) suporta filtro exacto por payload mas não `GROUP BY`
nativo. A decisão foi **estender, não substituir**:

1. Um novo tipo de memória `type="OUTCOME"` em `agent/memory.py::TYPES`.
2. UM novo campo aditivo `meta: dict` em `MemoryItem`/`MemoryCandidate` —
   vazio (`{}`) para todos os outros tipos, nunca um campo obrigatório novo.
3. `candidate_from_learning_outcome()` em `memory_governance.py` passa pelo
   MESMO `evaluate_candidate()`/`promote()` de qualquer outra memória
   (dedup, segredo, scope, gate epistémico, TTL) — nunca um caminho de
   escrita paralelo.
4. TTL de 180 dias (`_DEFAULT_TTL_SECONDS["OUTCOME"]`) — mais longo que
   EPISODIC (90 dias, alimenta estatística que precisa de janela maior),
   mas sempre finito: protecção contra "stale environment outcome"
   (ambiente/ferramentas/modelos mudam; uma amostra de há 6 meses não deve
   pesar para sempre).

### Achado corrigido durante a implementação: dedup vs. acumulação

`_find_match()` (M14) foi desenhado para semântica de **crença** — dois
textos parecidos são a MESMA afirmação reexpressa, logo um dedup/SUPERSEDE
correcto. Um OUTCOME é estruturalmente diferente: cada item é um **ponto de
dados independente** de uma amostra estatística, e dois desfechos do MESMO
padrão (estratégia+domínio+skill+team) em tasks DIFERENTES são o caso
ESPERADO e desejável para agregação, nunca um duplicado. Medido em teste:
dois `task.id` aleatórios (12 hex) embutidos no texto do candidato podem,
por coincidência, produzir ≥92% de semelhança (`difflib`) contra o template
curto e fixo — a entropia do id sozinho não é uma garantia determinística.
Corrigido em `_find_match()`: `type="OUTCOME"` nunca cai no fallback de
semelhança textual, só o `subject` (sempre único, `outcome:{task.id}`)
decide dedup — determinístico, testado com 500 outcomes de padrão idêntico
sem nenhuma colisão
(`tests/test_outcome_learning.py::test_five_hundred_identical_pattern_outcomes_never_collide`,
mais 100 em `tests/test_m20_security.py::Test16`).

## Incerteza — Wilson score interval

Método escolhido: intervalo de **Wilson** (fórmula fechada,
`stdlib`-only), por ser o método mais simples com comportamento correcto em
`n` pequeno (nunca produz limites fora de `[0,1]`, nunca colapsa para
largura 0 com `n=1`). `z=1.96` (~95%) — documentado, nunca escondido num
"score" proprietário.

```
LEARNING_GATE = INSUFFICIENT_DATA < EMERGING < SUPPORTED < STRONG
```

Cada patamar exige **AMBOS** amostra suficiente (múltiplos fixos de
`config.outcome_learning_min_samples`: 1x/3x/8x) **E** intervalo
suficientemente estreito (largura máxima 1.0/0.45/0.25) — uma amostra
grande mas inconsistente nunca vira `STRONG` só por `n` alto.

## Contextual Learning

`context_key(task)` reusa exclusivamente o que `routing.py`/
`adaptive_planner.py` já decidiram — `domain` (route.intent), `complexity`
(assess_complexity), `ambiguous` (evidence_requirement != NONE). Três
dimensões, nunca uma explosão dimensional. `aggregate()` é o **motor
genérico único**: filtra por igualdade exacta sobre `meta` achatado com
`meta["context"]` — qualquer campo de `build_outcome_record()` é agregável
pelo MESMO motor, nunca seis perfis bespoke por dimensão.

## Cold Start

`memory_store=None` (omisso) em `decide_strategy()`/`_decide_team()`/
`_evaluate_skill_reuse()`/`replan()` produz comportamento **IDÊNTICO** ao
pré-M20 — testado explicitamente
(`tests/test_m20_execution.py::TestColdStartMatchesPreM20Baseline`,
`tests/benchmark_outcome_learning.py::K`). A camada aprendida é **ADITIVA**:
`BASELINE POLICY + VALIDATED LEARNING`, nunca `LEARNING REPLACES BASELINE`.

## Strategy / Skill / Team Learning (ligação viva a decide_strategy())

- **SKILL** (`skill_learning_adjustment`): perfil contextual
  `{skill_id, domain}`; só actua com gate SUPPORTED/STRONG; devolve
  `FAVOR_ADOPT`/`FAVOR_BASELINE`/`None` — **nunca** `FAVOR_REJECT`: REJECT
  continua reservado a incompatibilidade estrutural (`failure_mode`/tool
  ausente), sinal mais forte do que taxa histórica, e nunca é tocado pela
  aprendizagem (`tests/test_m20_security.py::Test13`).
- **TEAM** (`team_learning_adjustment`): perfil contextual
  `{domain, complexity, team_mode}`; delta aditivo bounded
  `[-0.2, +0.2]` somado a `quality_gain` **antes** de `team_worth_it()`
  decidir — nunca substitui o cálculo de custo/benefício. Só actua quando
  `classify_effect_claim()` devolve `SUPPORTED_EFFECT`.
- **Override supremacy estrutural**: `decide_strategy()`'s
  `if explicit_single / elif team_force / else: _decide_team(...)`
  permanece byte-a-byte igual — a aprendizagem só é sequer invocada dentro
  do ramo `else` (AUTO). Um `--team`/`--single` explícito nunca chega perto
  do código de aprendizagem (garantia estrutural, não um `if` a mais —
  testado em `tests/test_m20_execution.py::TestOverrideAlwaysWinsOverLearning`).

## Research-First / Rehearsal (M18) / Repair (M19) Learning

**Observacionais** através do mesmo `aggregate()` genérico — RESEARCH_FIRST
e `repair_used`/`repair_strategies` são campos normais do registo,
agregáveis por qualquer combinação de filtros, sem lógica bespoke. Nenhuma
das duas dimensões tem hoje uma ligação VIVA de volta à decisão (nunca
"remove RESEARCH_FIRST por ser mais lento" — `team_learning_adjustment()`
nunca lê latência, por construção). O histórico de reparação (M19) nunca
sobrepõe a validação ACTUAL da task: `classify_outcome_trust()` classifica
sempre a partir do estado REAL desta execução, mesmo que o histórico de
`repair_used` mostre uma reparação `REPAIR_CONFIRMED` anterior
(`tests/benchmark_outcome_learning.py::F`).

## Tool / Model / Placement Learning — âmbito desta iteração

- **MODEL**: o campo `model` existe no registo e é agregável
  (`tests/benchmark_outcome_learning.py::H`) — observacional, nunca
  reordena o catálogo/Broker sozinho.
- **PLACEMENT**: fechado na missão M21 (`agent/outcome_learning.py::
  placement_learning_preference()`, ver
  docs/LUNA-RESOURCE-AWARE-DISTRIBUTED.md) — `build_outcome_record()`
  passou a incluir `placement`/`resource_class`/`resource_downgraded`/
  `resource_failure`, agregáveis pelo MESMO `aggregate()` genérico desta
  missão, nunca uma segunda store. Continua SOFT PREFERENCE apenas: nunca
  vence um HARD CONSTRAINT actual de `agent/broker.py::
  resource_aware_placement()` nem aprova migração
  (`agent/broker.py::migration_gate()`).
- **TOOL**: continua **fora do âmbito, por decisão deliberada**. `agent/
  broker.py::decide()` continua puro/sem estado para efeitos de
  ROTEAMENTO (decisão ~0ms, auditável por teste) — não existe um ponto de
  escrita viva para identidade de tool por task, e criar um sem consumidor
  real violaria "avoid dimensional explosion". O registo mantém
  `tool_calls` como contagem bounded, nunca uma lista de tools por task
  (`tests/benchmark_outcome_learning.py::G` confirma). Ver LIMITATIONS.

## Causality — vocabulário fechado, nunca causalidade fabricada

```
EFFECT_CLAIM = OBSERVED_ASSOCIATION | SUPPORTED_EFFECT | UNKNOWN_CAUSE
```

`classify_effect_claim(with_profile, without_profile)` só declara
`SUPPORTED_EFFECT` quando **ambos** os lados atingem gate SUPPORTED/STRONG
**E** os intervalos de confiança (Wilson) não se sobrepõem **E** o efeito
observado ≥ `config.outcome_learning_min_effect`. Qualquer efeito acima do
limiar sem essas três condições é apenas `OBSERVED_ASSOCIATION`; dados
insuficientes de qualquer lado é sempre `UNKNOWN_CAUSE`. Nunca
"TEAM causou o sucesso" — no máximo "TEAM está associado a uma taxa de
sucesso mais alta, com evidência suficiente e sem sobreposição de
incerteza, neste contexto".

Distinção terminológica usada consistentemente neste documento e no código:

| Termo | Significado |
|---|---|
| **OBSERVED OUTCOME** | Um único desfecho classificado (`classify_outcome_trust()`) — um facto sobre uma task |
| **LEARNED ASSOCIATION** | Um perfil agregado (`aggregate()`) — `n` amostras, taxa, incerteza |
| **SUPPORTED EFFECT** | Uma comparação entre dois perfis que atinge as condições de `classify_effect_claim()` |
| **UNKNOWN CAUSE** | Dados insuficientes ou sobrepostos — a resposta honesta por omissão |

## Explainability

`explain(store, project_id, filters=...)` devolve **sempre** a estrutura
completa (`n`, `successes`, `success_rate`, `ci`, `gate`) mais uma
`explanation` textual que inclui SEMPRE amostra e incerteza — nunca só uma
conclusão. Resposta directa a "porque foi esta estratégia seleccionada?":
`PlanningDecision.learning_adjustment` guarda a MESMA estrutura por
dimensão (`team`/`skill`), incluindo o perfil `with`/`without` completo
quando aplicável.

## Observability

Eventos novos emitidos por `runtime.py`:

| Evento | Quando |
|---|---|
| `learning.decision_adjusted` | um ajuste foi de facto aplicado (delta≠0 ou decision presente) |
| `learning.insufficient_evidence` | gate INSUFFICIENT_DATA ou effect UNKNOWN_CAUSE — visibilidade do caso normal |
| `learning.outcome` | sempre, uma vez por task terminal — trust classificado + se foi promovido |
| `learning.conflict` | trust==CONFLICTING |

Todos só com metadados estruturados seguros (trust, dimensão, delta,
gate) — nunca prompts, segredos ou saída de modelo.

## Segurança — 24 vectores adversariais (`tests/test_m20_security.py`)

Cobertura inclui: registo de desfecho sempre auto-computado (nunca lido de
um estado pré-carregado forjado), verdict PASS forjado sem checks de
conteúdo nunca eleva trust, scope sempre `PROJECT` hardcoded (tentativa de
escalar para GLOBAL via o próprio `record` é ignorada), zero fuga entre
projectos/contextos (`aggregate`/`skill_learning_adjustment`/
`team_learning_adjustment`), texto livre do pedido nunca entra no registo
ou no conteúdo promovido, payload malformado/legado (`meta=None`/ausente)
nunca derruba a agregação, amostra baixa nunca atinge SUPPORTED/STRONG,
evidência oscilante nunca produz um ajuste instável (determinístico),
latência nunca influencia o delta de equipa (por construção, verificado no
código-fonte), CONFLICTING/UNVERIFIED nunca chegam a
`candidate_from_learning_outcome()`, `store=None` em qualquer entrypoint
nunca lança excepção, ids/skill_ids hostis (shell/SQL/template) tratados
sempre como texto opaco, vocabulário fechado sem `FAVOR_REJECT`, módulo
nunca importa `policy`/confirmação, TTL sempre finito, dedup nunca colapsa
amostras independentes, efeito nunca `SUPPORTED` com CI sobreposto, limiar
estrito (não aproximado), delta sempre bounded mesmo com fosso de 100%,
scan de agregação sempre bounded (`_MAX_OUTCOMES_SCANNED=1000`).

## Privacy

`build_outcome_record()` nunca inclui `request`/`result`/prompt/saída de
tool — só vocabulário fechado, ids governados (skill_id vem sempre de
`SkillRegistry`, nunca de texto livre do utilizador) e escalares numéricos.
Segredos continuam bloqueados pelo MESMO gate de `evaluate_candidate()`
(`looks_secret` sobre `content`/`subject`) — testado com um payload
`aws_secret_access_key=...` tentando entrar via `skill_id` forjado
(`tests/benchmark_outcome_learning.py::M`).

## Configuration

Dois novos campos em `AgentConfig` (consistente com a disciplina M19 de
"avoid dozens of tunables"):

```
outcome_learning_min_samples = 5     (AI_LEARNING_MIN_SAMPLES)
outcome_learning_min_effect  = 0.15  (AI_LEARNING_MIN_EFFECT)
```

Os patamares EMERGING/SUPPORTED/STRONG são múltiplos FIXOS destes valores
(1x/3x/8x), nunca campos de configuração adicionais.

## Benchmark

`tests/benchmark_outcome_learning.py` — PARTE A: 14 categorias A-N
(STRATEGY/SKILL/TEAM/RESEARCH/REHEARSAL/REPAIR/TOOL-PLACEMENT/MODEL/
NEGATIVE/CONFLICTING/COLD START/PERSISTENCE/POISONING/**FALSE
LEARNING+GENERALISATION=0**, categoria crítica N). PARTE B: A/B controlado
e determinístico (mesmo cenário TEAM/SECURITY, com e sem evidência
seedada) medindo o efeito real na decisão sem depender de LLM/rede.

## Regressão

Suite completa: **1186 passed** (1097 pré-M20 + 54 unitários +
11 integração + 24 segurança), 0 falhas, sem flakiness (verificado com
várias execuções completas da suite seguidas).

## Limitations

- **TOOL LEARNING**: continua não implementado — `broker.py::decide()`
  continua puro/sem estado por desenho para roteamento de tools, e não há
  hoje consumidor real para um campo de identidade de tool por task.
  Decisão deliberada, documentada, não uma omissão silenciosa.
  **PLACEMENT LEARNING**: fechado na missão M21 — ver
  docs/LUNA-RESOURCE-AWARE-DISTRIBUTED.md.
- **REHEARSAL (M18) avoided-failure evidence**: não há um campo dedicado
  distinguindo "rehearsal evitou uma falha" de "não houve falha" — a
  aproximação disponível é `repair_used`/`repair_strategies` (M19), que
  mede reparação pós-facto, não simulação pré-execução. Documentado como
  gap, não fabricado.
- **GLOBAL scope generalisation**: nenhum mecanismo de promoção
  PROJECT->GLOBAL existe (todo candidato hardcoda `scope=Scope.PROJECT`,
  precedente confirmado em toda a base de código pré-M20). M20 não introduz
  um — GLOBAL exigiria evidência substancialmente mais forte do que
  PROJECT (múltiplos projectos, não só múltiplas amostras) e um mecanismo
  de promoção explícito e auditável que não existe hoje. Fica fora do
  âmbito desta iteração; toda a aprendizagem M20 é, e continua,
  estritamente `scope=PROJECT`.
- **`aggregate()` não suporta filtro por membership em lista**
  (`repair_strategies` é uma lista; só é filtrável via `repair_used`,
  booleano). Suficiente para os consumidores reais actuais; uma extensão
  futura teria de decidir semântica de "contém X" explicitamente.
- **Efeito de M20 em `team_worth_it()` é normalmente pequeno face ao custo
  mínimo de equipa** (`agent/team.py::decide_team()` nunca produz menos de
  3 papéis, custo mínimo 2.0) — na calibração actual da M9, o delta bounded
  de M20 raramente é, sozinho, suficiente para inverter uma decisão AUTO já
  distante do limiar. Isto é uma CONSEQUÊNCIA desejada do desenho aditivo
  (nunca dominante), não um defeito — `tests/test_m20_execution.py::
  TestTeamWorthItFlipMechanism` prova o mecanismo com uma margem plausível.

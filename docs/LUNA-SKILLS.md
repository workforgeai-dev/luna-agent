# LUNA PROCEDURAL SKILL SYSTEM (missão M15)

Sistema que deixa a Luna aprender **procedimentos reutilizáveis** a partir de
experiência validada — não "lembro-me que isto resultou" (memória), mas
"conheço um procedimento validado para isto" (skill). Constrói sobre a
memória em camadas da M14 (`docs/LUNA-MEMORY.md`) e o gate epistémico da M13
(`docs/LUNA-EPISTEMIC.md`), sem os substituir.

Uma skill NÃO é: um prompt de LLM, um transcript de memória, uma persona de
agente, nem uma alteração autónoma de código/policy/permissões.

## Estado por componente (IMPLEMENTED / CONNECTED / TESTED / PLANNED)

| Componente | Estado |
|---|---|
| `agent/skills.py` (Skill, SkillRegistry, colecção `ai_skills`) | IMPLEMENTED, CONNECTED, TESTED |
| `agent/skill_governance.py` (política CREATE/REINFORCE/VERSION/REJECT) | IMPLEMENTED, CONNECTED, TESTED |
| Extracção determinística de procedimento (`extract_procedure`) | IMPLEMENTED, TESTED |
| Gate epistémico + validação de conteúdo na criação (Fase 14 aplicado cedo) | IMPLEMENTED, TESTED |
| Recomendação silenciosa em `runtime.py::_plan()` (contexto consultivo) | IMPLEMENTED, CONNECTED, TESTED (workload real) |
| Retro-alimentação de desfecho (`record_skill_used_outcome`) | IMPLEMENTED, CONNECTED, TESTED |
| Descoberta via Executive (`known_procedure_for`) | IMPLEMENTED, TESTED — **NÃO alcançável pelo runtime**, por decisão (ver Limitações e LUNA-RUNTIME-CAPABILITY-CLOSURE.md §1) |
| Versionamento + rollback (`SUPERSEDED`, `deactivate`, `reject`, `forget`) | IMPLEMENTED, TESTED |
| Observabilidade (`skill.recommended`, `skill.outcome`) | IMPLEMENTED, CONNECTED |
| Team/Research/Security integration | CONNECTED estruturalmente (mesmo fio único, nunca caminho especial) — TESTED via workloads |
| Benchmark WITH/WITHOUT (LLM local real) | TESTED uma vez, amostra pequena (ver Limitações) |

## Skill (Fase 1)

`agent/skills.py::Skill` — dataclass mínima, campos com consumidor real (não
copiados às cegas do brief):

```
name, description            # curto legível / texto para embedding
procedure: list[str]         # passos curtos determinísticos — NUNCA chain-of-thought
domain                       # reusa agent/routing.py::CAPABILITIES, nunca taxonomia nova
scope                        # PROJECT (default) | GLOBAL | PRIVATE — reusa agent/knowledge.py::Scope
triggers, required_capabilities, required_tools, prerequisites
validation                    # como se confirma sucesso — vazio bloqueia ACTIVE (Fase 14)
failure_modes                 # só entra por sinal REAL observado (Fase 15/16), nunca hipotético
provenance                    # ids de task que geraram/reforçaram
status, version, supersedes, success_count, failure_count
id, created_at, updated_at, last_used
```

Armazenamento: `agent/qstore.py::QdrantWriter` + `agent/knowledge.py::
QdrantKnowledge` — os MESMOS primitivos de `agent/memory.py`, colecção
própria `ai_skills`. Não é uma 2ª vector DB nem um 2º Tool Registry.

## Status (Fase 2) — decisão: sem VALIDATING

```
SKILL_STATUS = (CANDIDATE, ACTIVE, DEPRECATED, SUPERSEDED, REJECTED)
```

O brief sugeria também `VALIDATING`. Omitido deliberadamente: não há um
momento distinto em que a SKILL (por oposição à TASK que a produz) esteja "a
meio de validação" — a validação acontece ao nível da task
(`agent/validation.py`, já real) antes de um candidato sequer nascer (Fase
3/6). Cinco estados chegam.

## Skill Candidate Flow (Fase 3/4)

```
TASK COMPLETED + validação REAL (Fase 6/14, ver abaixo)
 -> skill_candidate_from_task()      extracção determinística
 -> gate: directiva/segredo/step-real/validação/epistémico
 -> find_matching_skill()             já existe procedimento p/ isto? (busca semântica real)
 -> evaluate_skill_candidate()        CREATE | REINFORCE | VERSION | SKIP | REJECT
 -> apply_skill_decision()            ÚNICO ponto de escrita em SkillRegistry
```

`extract_procedure(task)` é determinística: só `Step.tool`/`Step.description`
de passos `DONE`, mais os checks de validação de CONTEÚDO que passaram.
Nunca uma chamada LLM de resumo, nunca chain-of-thought, nunca o transcript
completo.

## Validação real na criação (Fase 6/14 aplicado cedo)

Achado real durante a implementação: o gate inicial só exigia veredicto
`PASS`/`EXECUTED`, e isso criou 41 pseudo-skills a partir de tasks triviais
de teste (E2E sintéticos) que só tinham o check genérico `"passos sem
falha"` (`level: execution`, corre em QUALQUER task). Corrigido: a criação
do candidato exige **validação REAL**, não apenas "não rebentou":

- domínios com checks de conteúdo (`agent/validation.py`: código via
  `py_compile`/`pytest`, media via decodificação/transcrição) — pelo menos
  um check `level == "content"` com `ok == True`;
- domínios sem checks de conteúdo próprios (RESEARCH/OSINT/DATA/PM/STUDY —
  `agent/validation.py` já documenta que "não existe qualidade universal"
  para resumos/descrições) — uma claim epistémica **FACT** ou
  **EVIDENCE_SUPPORTED** (`agent/epistemic.py`, mesmo limiar de promoção da
  M14: `_STRONG_EPISTEMIC_STATUS`).

Sem nenhum dos dois, não nasce candidato — nunca só CANDIDATE-mas-vazio.

## Evidence Ladder (Fase 5) — decisão: 2ª reutilização, não "3 vezes"

```python
_ACTIVATION_THRESHOLD = 2
```

Uma skill promove CANDIDATE -> ACTIVE quando: `success_count >=
_ACTIVATION_THRESHOLD`, `failure_count == 0`, e `validation` não vazio
(Fase 14 aplicado outra vez, agora na promoção). Ponto de partida
documentado, não uma lei física — nunca fixado a "3" arbitrariamente por
instrução explícita do brief. Ver Limitações.

## Epistemic Gate (Fase 6)

Reutiliza `agent/epistemic.py` (M13), não reinventa: se existe uma claim de
resposta para o `task.request` e o seu `status` é `CONFLICTING` ou
`UNKNOWN`, nenhum candidato nasce — não faz sentido aprender "como chegar
lá" quando "lá" ainda não está resolvido. Mais estrito que a M14 (que só
bloqueava a PROMOÇÃO a memória; aqui bloqueia já a CRIAÇÃO do candidato).

## Procedural vs Semantic (Fase 7)

Colecções separadas (`ai_skills` vs `ai_memory`), nunca misturadas. Um
`Skill.description` é sempre PROCEDURAL ("como fazer X"), nunca o texto de
uma resposta — `skill_candidate_from_task()` constrói a descrição a partir
de `task.request`, nunca de `task.result`.

## Triggers + Selecção (Fase 8/9)

`triggers` = `[domain] + capabilities` do `Route` calculado por
`agent/routing.py` (nunca reinventado). Descoberta é SEMÂNTICA
(`SkillRegistry.search()`, embedding + reranker reais), nunca só keyword
matching. `recommend_skill()` filtra sempre por `status="ACTIVE"` — uma
CANDIDATE nunca é oferecida como "procedimento conhecido".

O Skill System nunca escolhe tools/policy/security mode por si só — só
devolve texto consultivo (ver Fase 22 abaixo).

### Calibração do limiar de correspondência (achado real)

O reranker cross-encoder real (`rerank_url`) devolve um score **não
limitado a [0,1]** — é um logit de relevância, não uma similaridade de
cosseno. Medido contra o Qdrant real: um par quase-idêntico pontua
~0.46/1.6–1.9; pares sem sobreposição lexical pontuam negativo (-0.8 a
-3.5). Um threshold de 0.5 (assumido inicialmente como se fosse [0,1])
rejeitava até correspondências quase-idênticas — corrigido para `0.0`
(`_MATCH_SCORE_THRESHOLD`, fronteira natural "relevante" vs "não
relevante"). Não recalibrado extensivamente contra tráfego real — ver
Limitações.

## Broker / Tools (Fase 10/11)

`required_capabilities` (nunca um modelo hardcoded) — o Broker
(`agent/broker.py`) continua a escolher modelos. `required_tools` é
puramente declarativo — tudo continua sujeito a `ToolSpec`/`PolicyEngine`/
scope de projecto; uma skill nunca cria uma permissão nova.

## Scope (Fase 12) — decisão: reusa Scope existente

Reutiliza `agent/knowledge.py::Scope` (`GLOBAL`/`PROJECT`/`PRIVATE`), em vez
de inventar `TASK`/`USER`/`PROJECT`/`GLOBAL` como o brief sugeria — mesma
disciplina de "reusar infraestrutura, não inventar" já aplicada à taxonomia
de status (Fase 2). `PROJECT` é sempre o scope por omissão de um candidato;
`GLOBAL` nunca é atribuído automaticamente por nenhum caminho de código
actual.

## Generalização (Fase 13)

Nunca automática. Uma skill nasce sempre `scope=PROJECT`; tornar-se `GLOBAL`
exigiria uma acção humana/policy explícita fora deste milestone (não
implementada). Evita transformar um detalhe acidental de um projecto numa
pseudo-regra universal.

## Validação por domínio (Fase 14)

Ver secção "Validação real na criação" acima — aplica-se igualmente à
promoção CANDIDATE -> ACTIVE (`apply_skill_decision`): sem `validation` não
vazio, uma skill fica CANDIDATE para sempre, por muitas reutilizações que
tenha.

## Failure Modes (Fase 15)

Nunca inventados hipoteticamente. `failure_modes` só recebe entradas a
partir de um falhanço REAL observado (`record_skill_used_outcome`, quando
uma skill recomendada é usada e a task correspondente falha) — o pedido
concreto que falhou, redigido/truncado, nunca o motivo especulado.

## Performance (Fase 16)

`success_count`/`failure_count`/`last_used`/`provenance` — actualizados sem
custo adicional de rede (mesma escrita da promoção/reforço).
`usage_count` explícito não existe: é `success_count + failure_count`, sem
campo redundante. `average_latency` **não é medido** (exigiria
instrumentação de latência por passo no runtime — fora do âmbito desta
missão; ver Limitações). Uma skill `ACTIVE` que falha desce imediatamente a
`DEPRECATED` — nunca fica activa indefinidamente depois de deixar de
funcionar.

## Versionamento + Supersessão (Fase 17)

Procedimento "materialmente diferente" (similaridade de texto abaixo de
`_VERSION_SIMILARITY_THRESHOLD = 0.6`, difflib) gera `VERSION` em vez de
`REINFORCE`: a skill antiga marca-se `SUPERSEDED` (nunca apagada), a nova
começa em `version + 1`, `supersedes=<id antigo>`, e com contadores
**resetados a zero** — nunca herda `success_count`/`failure_count` da versão
anterior (mesma lição do bug de M13 sobre evidência a sobreviver a revisão
de valor).

## Rollback (Fase 18)

`SkillRegistry.deactivate()` (-> DEPRECATED) / `.reject()` (-> REJECTED) /
`.forget()` (apaga) — nenhum destes toca em memória histórica de outra
skill, e nenhum caminho de código do Skill System chama
`PolicyEngine`/altera permissões/tokens/segredos.

## Team / Research / Security Integration (Fase 19/20/21)

Sem caminho especial: `TeamCoordinator` chama
`self.rt._plan(task, log)` (`agent/team.py:409`), o MESMO método onde a
recomendação de skill é injectada — team_mode herda o mecanismo sem
duplicação. O domínio `RESEARCH`/`SECURITY`/`OSINT` vem do `Route`
calculado normalmente; a única diferença de tratamento é a "Validação real"
descrita acima (claim epistémica em vez de check de conteúdo). Demonstrado
por workload real (coding, research, docs, data, security-lab — ver Fase
27).

## Recomendação Silenciosa (Fase 22)

`agent/runtime.py::_plan()`: se existe uma skill `ACTIVE` compatível
(`recommend_skill`), o seu procedimento/validação/failure_modes
(`format_skill_advisory`) é anexado a `ctx["knowledge_block"]` — o MESMO
mecanismo consultivo já usado por RAG/memória/documentos, com a mesma
precedência ("referência de apoio, pode estar desactualizada") aplicada
pelo `agent/planner.py`. Nunca uma execução automática do procedimento —
só texto que o LLM pode escolher seguir, sujeito sempre a
`ToolSpec`/`PolicyEngine` como qualquer outro passo planeado.

## Descoberta (Fase 23)

`agent/executive.py::known_procedure_for(task, skill_registry, route=None)`
— "já tenho um procedimento validado para isto?", só consulta `ai_skills`
(nunca o transcript histórico), só devolve `ACTIVE`.

## Segurança (Fase 24) + Privacidade (Fase 25)

- `looks_like_secret_in_skill()` varre TODOS os campos textuais
  (descrição/validação/procedimento/pré-requisitos/failure_modes/triggers),
  não só a descrição — `SkillRegistry.add()` recusa com `SecretInSkill`.
- Isolamento por `project_id` em toda a superfície (`list`/`inspect`/
  `search`/`purge`/`_set_fields`) — nunca cruza projectos, testado
  explicitamente (workload 7, `TestScopeIsolation`).
- `forget()`/`purge()` removem de facto, não só marcam invisível.
- Uma skill armazenada nunca pode redefinir o PolicyEngine — não existe
  nenhum caminho de código que a leia como configuração executável, só
  como texto consultivo (Fase 22) ou dados de schema (`Skill.payload()`).

## 24+ Testes Determinísticos (Fase 26)

`tests/test_skill_governance.py` — 54 testes contra `FakeSkillRegistry`
(mesma superfície pública real, sem rede), cobrindo: taxonomia/schema,
detecção de segredo em todos os campos, extracção determinística de
procedimento, gate de criação do candidato (incluindo o achado dos 41
pseudo-skills e o caso RESEARCH via claim epistémica), CREATE/REINFORCE/
VERSION/SKIP/REJECT, promoção a ACTIVE (com e sem `validation`), reforço
nunca reescreve o procedimento, versionamento reseta contadores, retro-
-alimentação de desfecho (sucesso/falha/degradação), descoberta semântica
(incluindo degradação graciosa quando o Qdrant está indisponível),
integração runtime (`consider_skill_outcome`), isolamento de scope.

Durante a escrita destes testes, um bug real foi apanhado:
`apply_skill_decision()`'s branch `VERSION` chamava `registry.inspect(id,
project_id)` posicionalmente, mas `inspect()` exige `project_id` como
keyword-only — `TypeError` em qualquer versionamento real antes da correcção
(a suite contra `FakeSkillRegistry`, que replica a MESMA assinatura,
apanhou-o de imediato).

O subagente `verifier` (Fase 34) apanhou um segundo bug real, mais sério:
`consider_skill_outcome()` tratava QUALQUER `task.status != COMPLETED` como
falha da skill recomendada — incluindo `WAITING_CONFIRMATION`/`PAUSED`/
`CANCELLED`, estados normais do fluxo de autonomia (ex.: passo intrusivo à
espera de aprovação humana), nunca uma falha do procedimento em si. Em
produção, uma pausa de rotina degradaria silenciosamente uma skill `ACTIVE`
para `DEPRECATED` por um evento sem relação nenhuma com a qualidade do
procedimento. Corrigido para só considerar `COMPLETED`/`FAILED` como
desfechos reais — mesmo guard que `agent/memory_governance.py::
consider_task_outcome()` já aplicava (o padrão certo já existia no
repositório; faltou replicá-lo aqui). Regressão coberta por
`test_non_terminal_status_never_counts_as_failure`.

## Real Workloads (Fase 27) + Real Learning Loop (Fase 28)

`tests/skill_governance_workloads.py` — 10 workloads contra o Qdrant REAL
(`ai_skills`), idempotentes (purgam os seus `project_id` no início/fim):

1. CODING — primeira conclusão validada, via TaskManager REAL + mock LLM
   (fio de produção completo, `runtime.py` -> `skill_governance.py`).
2. CODING — mesmo pedido reutilizado, via TaskManager REAL -> REINFORCE ->
   ACTIVE.
3. RESEARCH — claim epistémica forte (2 fontes PRIMARY_SOURCE) -> ACTIVE.
4. DOCS — check de conteúdo tipo media -> ACTIVE.
5. DATA — pipeline validado por pytest -> ACTIVE.
6. SECURITY (lab) — procedimento de hardening validado -> ACTIVE.
7. Project-specific — mesmo pedido em dois projectos nunca se cruza.
8. Fica CANDIDATE — validada uma vez, nunca reutilizada.
9. Rejeitado — evidência insuficiente (claim INFERENCE, sem check de
   conteúdo) — nenhum candidato nasce.
10. **Loop de aprendizagem real**: task1 (cria candidato) -> task2 (reforça,
    promove a ACTIVE) -> task3 (NOVA task, antes de executar,
    `recommend_skill()` já devolve o procedimento validado pelas tasks
    1/2) — prova concreta de que experiência passada muda uma task futura
    ANTES da execução, não só depois.

## Benchmark WITH vs WITHOUT (Fase 29)

`tests/benchmark_skill_governance.py` — duas partes:

- **Overhead de política** (Python puro): `recommend_skill()` sem
  correspondência ~10 µs/chamada; `consider_skill_outcome()` típico ~280
  µs/chamada. Desprezável face ao custo de rede/LLM real.
- **Resultado real, LLM local** (Ollama, mesmo endpoint de produção,
  `agent.planner.make_plan()` chamado directamente): 5 pares WITH/WITHOUT
  para "escreve uma função de validação de email e testa-a" com uma skill
  ACTIVE real injectada via `format_skill_advisory()`.

  Resultado medido (uma corrida, ver Limitações): a taxa de inclusão de um
  passo de teste no plano ficou em 5/5 em AMBOS os casos — o modelo local já
  segue boa prática sem ajuda neste cenário simples (efeito de tecto: a
  proxy de "correcção" escolhida não tinha margem para mostrar diferença
  aqui). O efeito real e consistentemente mensurado foi outro: **latência
  média caiu de ~3.2s para ~1.7s por plano**, e os planos WITH skill
  convergiram quase literalmente para o procedimento de 4 passos validado
  (`read_file` -> `write_file` x2 -> `run pytest`), enquanto os planos
  WITHOUT variaram em verbosidade e estrutura entre as 5 corridas. Efeito
  real e mensurável (o modelo ancora no procedimento oferecido, produzindo
  planos mais rápidos e mais consistentes), mas a amostra é pequena (5
  pares, um modelo, um cenário) — não é uma validação estatística de que
  "skills sempre melhoram resultados".

## No-Auto-Modify (Fase 30)

Verificado por leitura directa (grep) de `agent/skills.py` e
`agent/skill_governance.py`: nenhuma chamada a `subprocess`/`os.system`/
`open(...write)`/`exec`/`eval`/`ToolContext`/`PolicyEngine` em nenhum dos
dois ficheiros — as únicas escritas de qualquer um dos dois módulos são
`SkillRegistry`'s próprios métodos contra a colecção `ai_skills`. Uma skill
descreve comandos/procedimento/decisões; nunca edita código-fonte da Luna,
nunca altera policy/permissões, nunca instala pacotes, nunca cria acesso de
rede persistente, nunca altera segredos.

## Observabilidade (Fase 31)

`agent/runtime.py::run()`: `skill.recommended` (emitido em `_plan()`, quando
uma skill é injectada como contexto consultivo) e `skill.outcome` (emitido
no `finally`, com `skill_id`/`domain`/`status`/`version`/`success_count`/
`failure_count`) — só metadados estruturados, nunca o procedimento em si
nem raciocínio do LLM.

## Regressão (Fase 33)

- `pytest tests/` — 857 passed, 0 skipped, 0 failed (802 pré-M15 + 55 novos
  em `tests/test_skill_governance.py`).
- `tests/battery_orchestration.py` — 116/116.
- `tests/next_generation_benchmark/run.py` — REAL 15 · MOCK 5 · SKIPPED 4
  (skips ambientais pré-existentes: ComfyUI/Blender/MEDIA WORKER ausentes
  neste host — nada relacionado com M15).
- `tests/e2e_cli.py` — 26/32 PASS. As 6 falhas são **pré-existentes**:
  confirmado com `git stash` isolando as alterações da M15 e correndo a
  mesma suite contra o HEAD da M14 (`0fd531d`) — as MESMAS 6 falham de
  forma idêntica (resposta genérica "Olá! Sou a AI local." a vazar num
  scenario que esperava execução de ferramentas), sem qualquer relação com
  skills.
- `tests/e2e_e2e.py` — todos os cenários PASS.
- `tests/memory_governance_workloads.py` (M14) — 10/10 PASS.
- `tests/epistemic_production_workloads.py` (M13) — 8/8 PASS.
- `tests/epistemic_workloads.py` (M12) — 8/8 PASS.
- `tests/executive_workloads.py` (M10) — 10/10 PASS.
- `tests/world_real.py` (M11) — 6/6 PASS.
- `tests/skill_governance_workloads.py` (M15) — 10/10 PASS.
- `ai doctor` — PLATAFORMA SAUDÁVEL (LLM/MODELOS/EMBED/QDRANT/SPARSE/
  RERANK/ESTADO/TASKS/MCP/TUNEL/ARTIFACTS todos OK, 7 colecções Qdrant).

## Limitações

- **Threshold de correspondência semântica não extensivamente calibrado.**
  Corrigido de 0.5 (errado, assumia escala [0,1]) para 0.0 com base em
  medições reais contra o reranker em produção, mas só um punhado de pares
  de exemplo — não uma calibração estatística contra tráfego real
  diversificado.
- **`_ACTIVATION_THRESHOLD = 2` e `_VERSION_SIMILARITY_THRESHOLD = 0.6` são
  pontos de partida documentados**, não valores empiricamente optimizados.
- **Colecção `ai_skills` sem índice de payload para `skill_id`/`domain`**
  (achado do `verifier`, Fase 34) — `agent/qstore.py::ensure_collection()`
  só indexa `project_id`/`scope`/`document_id`/`type`/`status`, reutilizado
  sem alteração. Funciona (Qdrant faz scan sem índice), mas degrada em
  latência à medida que a colecção cresce — mesma limitação partilhada,
  não introduzida por esta missão; tuning futuro.
- **`average_latency` não é medido.** Exigiria instrumentar o runtime por
  passo; fora do âmbito desta missão.
- **`known_procedure_for()` (Executive) não tem consumidor de produção
  ainda** — está disponível e testável, mas nenhum caminho de código chama
  actualmente (a recomendação em produção acontece só via
  `runtime.py::_plan()`).
- **Scope `GLOBAL` continua sem nenhum produtor automático** — infra-
  estrutura preparada (Fase 12), nunca activada por nenhum caminho de
  código actual, mesma decisão já documentada para memória na M14.
- **Benchmark WITH/WITHOUT é uma amostra pequena** (5 pares, um modelo, um
  cenário) — confirma que o mecanismo tem efeito real e mensurável
  (latência, convergência de plano), não uma validação estatística ampla.
- **Testes de team/research/security reutilizam o mesmo mecanismo genérico**
  (nunca um caminho de código dedicado por domínio) — verificado por
  workload, não por um suite de integração dedicado a cada papel do Team
  Kernel.

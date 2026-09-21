# LUNA — Hierarchical Planning, Goal Graphs & Dependency Intelligence (M28)

`agent/hierarchy.py` · estado em `task.context['hierarchy']`

M28 não torna os planos maiores. Torna-os **estruturalmente significativos**.

A pergunta que fecha:

```
OBJECTIVO
 -> o que tem de ser verdade?
 -> que subobjectivos conseguem isso?
 -> que tarefas conseguem cada subobjectivo?
 -> o que depende de quê?
 -> o que está pronto?
 -> executar -> verificar -> actualizar
 -> invalidar SÓ o afectado
 -> replanear localmente onde der, globalmente só quando é preciso
```

---

## 1. Preflight: o que existia

| Estrutura | O que era |
|---|---|
| `task.plan` | `list[str]` gerada por LLM, linhas numeradas, **plana** |
| `task.steps` | `Step` materializados por `next_action()`, sem ligação ao plano |
| `planning.plan_version` | contador M16/M17 + `history[]` de decisões de estratégia |
| `adaptive_planner.replan()` | recomputa **estratégia**; `runtime._replan()` regenera o **plano inteiro** |
| Executive | dono de goal, `success_criteria`, `completion_state`, `uncertainty` |
| Execution Controller | dono de progressão, checkpoints, estagnação, resume |
| `skill.prerequisites` | `list[str]`, texto livre, sem consumidor de dependência |
| `artifact.derived_from` | chave estrangeira, sem predicado nem tempo |
| M27 `DEPENDS_ON` | relação de World Model entre entidades, não entre trabalho |

**Achado decisivo: não existia semântica de dependência nenhuma.** Nada no
repositório dizia "B precisa de A". Não havia segunda semântica a evitar —
havia uma lacuna. E `replan()` regenerava tudo: dez passos verificados eram
deitados fora porque o passo sete falhou.

---

## 2. Modelo de hierarquia

Dois níveis novos, e só dois:

```
GOAL      <- agent/executive.py        (dono, inalterado)
 +- SUBGOAL  <- M28
 |   +- TASK  <- M28 (folha executável)
 |        +- task.plan[]  <- existente, alimenta next_action()
 |             +- Step    <- existente, dono é o Execution Controller
```

`GOAL` e `STEP` **não** são nós de M28: já têm donos. Criar níveis próprios
para eles seria duplicar `executive.state` e `Task.steps`.

```python
Node(node_id, type, objective, parent, depends_on, success_criteria,
     status, entity_ref, scope, source, plan_version, evidence,
     verified, steps_done, result, reason, created_at, updated_at)
```

`evidence` guarda **referências** (artifact ids, claim ids), nunca conteúdo.
`verified` nunca é escrito por um modelo.

**Persistência:** `task.context['hierarchy']`, o mesmo padrão de
`['executive']`/`['planning']`/`['execution']`/`['epistemic']`, gravado pelo
**mesmo** `TaskStore.save(task)` que já corre a cada passo. Sem segundo store,
sem segunda base de dados.

`state_if_any()` é a porta de leitura que **não** cria estado: toda a
integração passa por lá, e uma task sem hierarquia segue byte-a-byte como
sempre.

---

## 3. Dependências

Quatro tipos, cada um com consumidor real:

| Tipo | Satisfeita quando | READY / BLOCKED / UNKNOWN |
|---|---|---|
| `REQUIRES_COMPLETION` | nó alvo `DONE` **e** `verified` | `DONE` sem `verified` → **BLOCKED** |
| `REQUIRES_ARTIFACT` | id em `task.artifact_ids` | ausente → BLOCKED |
| `REQUIRES_EVIDENCE` | claim em `FACT`/`EVIDENCE_SUPPORTED` | sem claim → **UNKNOWN**; `CONFLICTING` → BLOCKED |
| `REQUIRES_STATE` | entidade M27 com estado corrente esperado | desconhecido/obsoleto → **UNKNOWN** |

Não existe `MENTIONS`, `RELATED_TO` nem `CAUSED_BY`: enchem grafos sem
responder a pergunta nenhuma.

---

## 4. Grafo e DAG

`detect_cycle()` é Kahn puro. O teste de pureza é estrutural: o AST da função
não contém nenhum `import` e só chama `sorted`/`set`/`len`/`list`. **Um ciclo
é aritmética, não julgamento** — nenhum modelo é consultado.

Validado em dois planos separados, com mensagens distintas:

1. **parentalidade** — `s1 → s2 → s1`
2. **dependências** — `a → b → c → a`

`topological_order()` é estável (alfabética dentro de cada camada): a mesma
proposta produz o mesmo plano em qualquer corrida.

Medido: 4/4 ciclos detectados, 0 instalados, veredicto idêntico em 50 corridas.

---

## 5. Decomposição: modelo propõe, camada determinística valida

```
planner.propose_decomposition()   -> proposta (JSON, pode ser lixo)
hierarchy.validate_proposal()     -> aceita INTEIRA ou rejeita INTEIRA
hierarchy.flatten()               -> remove estrutura sem valor
hierarchy.worth_decomposing()     -> ainda vale a pena?
hierarchy.build()                 -> instala
```

`validate_proposal()` verifica: id bem formado e único, tipo conhecido,
objectivo entre 8 e 200 caracteres, sem sintaxe de shell nem instruções
dirigidas ao modelo, sem invocação de tools, parent existente e não circular,
profundidade ≤ 2, ≤ 24 nós, ≤ 8 filhos por pai, **todo o SUBGOAL com critério
próprio**, TASK sem filhos, dependências de tipo conhecido com referência
existente, sem auto-dependência, sem ciclo, scope do projecto.

**Rejeita inteira, nunca remenda.** Remendar significa adivinhar o que o
proponente queria.

### Quando é que a decomposição sequer acontece

No runtime, `_decompose()` só corre quando:

- a task ainda não tem hierarquia, **e**
- `planning.complexity` é `MODERATE` ou `COMPLEX` (LIGHT nunca), **e**
- `task.plan` tem 3 ou mais linhas

Uma skill `ADOPT`/`ADAPT` decompõe-se a partir de `procedure` **sem gastar uma
chamada de modelo** (medido: 0 chamadas). Só sem skill é que o LLM é chamado.

---

## 6. Anti-bloat

Corre **sempre** depois da validação. Quatro regras:

1. **Objectivos duplicados** — identidade é o *conjunto de tokens* normalizados.
   Deliberadamente **não** é similaridade difusa: `difflib` a 0,92 declara
   "obter fonte A" e "obter fonte B" idênticos (um carácter em treze), e fundir
   esses dois nós apagaria metade do trabalho — achado num smoke test real.
   Fundir dois nós distintos custa trabalho perdido; não detectar um duplicado
   custa um nó a mais. **O erro barato é o preferido.**
2. **Dependência transitiva redundante** — `A→B`, `B→C`, logo `A→C` não informa.
3. **SUBGOAL de filho único sem dependências próprias** — colapsa no filho, que
   herda os critérios; quem dependia do pai passa a depender do filho.
4. **SUBGOAL sem filhos** — um contentor vazio não é planeamento.

Depois, `worth_decomposing()`: menos de duas folhas, ou zero dependências e
zero subobjectivos → **não instala**. O trabalho segue plano.

Medido: 9 nós propostos → 6 instalados (33% menos), 5 achatamentos.

---

## 7. Prontidão

`READY | BLOCKED | DONE | FAILED | STALE | UNKNOWN`

A regra que define M28:

> Se **qualquer** pré-requisito é desconhecido, o nó é **UNKNOWN**. Nunca READY.

A pior dependência manda (`BLOCKED > STALE > UNKNOWN > READY`). Um planeador
que trata desconhecido como pronto produz exactamente o tipo de falha que
*parece* um bug de execução e é um bug de raciocínio.

Medido, com pré-requisito ausente:
`REQUIRES_STATE → UNKNOWN`, `REQUIRES_EVIDENCE → UNKNOWN`,
`REQUIRES_ARTIFACT → BLOCKED`. Zero falsos prontos.

`recheck_done=True` reavalia dependências de um nó **já concluído**. Existe
porque `readiness()` respondia `DONE` e ficava por aí, e por isso
`resume_check()` nunca encontrava nada obsoleto — bug real, apanhado pelos
testes desta missão.

---

## 8. Verificação e fecho

**EXECUTADO ≠ VERIFICADO.** `verify_node()` marca `DONE` sempre, mas
`verified` só com evidência real: um artefacto em `task.artifact_ids` ou um
claim em `FACT`/`EVIDENCE_SUPPORTED`. `verifier="model"` é explicitamente
recusado — um modelo a dizer "está feito" é uma alegação.

Um nó `DONE`-não-verificado **bloqueia** quem dele depende. É aqui que o falso
pronto morre.

**FILHOS COMPLETOS ≠ PAI COMPLETO.** `close_parents()` exige as duas coisas:

1. todos os filhos `DONE` **e** `verified`
2. o critério **próprio** do subobjectivo satisfeito (`_own_criteria_met()`)

Satisfeito por: uma verificação de conteúdo que passou (`validation.checks`
com `level == "content"`), ou um claim epistémico forte com o texto do
critério, ou — caso estreito e explícito — critério único cuja conjunção *são*
os filhos, todos verificados com evidência própria.

Sem critério avaliável → **não fecha**. "Não sei" não fecha nada.

---

## 9. Invalidação parcial

O valor todo do planeamento hierárquico:

```
A1 verificado    A2 verificado    B1 depende de A2    C1 independente

A2 fica obsoleto:
  invalidado: A2, B1          preservado: A1, C1
```

`invalidate(node)` toca o nó, os seus descendentes, e o fecho transitivo de
quem dele depende (mais os descendentes desses). **Tudo o resto fica
exactamente como estava.**

`invalidate_by_entity(entity_ref)` faz o mesmo a partir de uma mudança no
World Model. **Nem toda a relação de M27 gera dependência de planeamento:** só
os nós que declararam `entity_ref` ou `REQUIRES_STATE` sobre aquela entidade.

Medido: entidade cai → 2 invalidados, 2 preservados, **0 trabalho verificado
perdido**.

---

## 10. Nível de replaneamento

`localise_failure()` escolhe o **menor nível que resolve**:

| Nível | Quando | O que acontece |
|---|---|---|
| `NONE` | `AUTHORIZATION`, `CONFIRMATION` | nunca se replaneia à volta de uma recusa |
| `STEP` | `TRANSIENT`/`ARGUMENT`/`TOOL`/`IDEMPOTENCY`/`MEDIA`, dentro das tentativas | M19 repara o passo; a hierarquia não mexe |
| `NODE` | `PRECONDITION`/`EVIDENCE`/`VALIDATION`/`PROCEDURAL`, ou tentativas esgotadas | repensa o nó |
| `SUBTREE` | `STALE_STATE`/`EXTERNAL_STATE`/`PLAN`, ou nó já replaneado que falhou outra vez | repensa o subobjectivo e descendentes |
| `GOAL` | nó de topo sem pai, ou falha fora de qualquer nó | Adaptive Planner recomputa estratégia |

`runtime._replan_hierarchical()` trata `STEP` e `NODE` **sem chegar ao
Adaptive Planner** — um argumento errado no passo sete não é razão para deitar
fora seis passos verificados. Só `SUBTREE`/`GOAL` devolvem `None` e deixam o
caminho M17 seguir como sempre.

**Versionamento:** estende `planning.history` (M16/M17) com
`planning.hierarchical_replans[]` e um histórico próprio que regista nó
afectado, estrutura anterior, estrutura nova, gatilho, razão, versão e nós
preservados. Não é um segundo sistema de versões.

Medido: falha local → `STEP`; suposição caída → `SUBTREE` no pai correcto;
topo sem pai → `GOAL`. **0 trabalho verificado perdido** em qualquer nível.

---

## 11. Execução

O Execution Controller pergunta, a hierarquia responde:

```python
hierarchy.next_ready(task, world=...)   # -> {node_id, reason, blocking, objective}
hierarchy.ready_set(task)               # folhas prontas, ordem estável
hierarchy.blocked_set(task)             # o que está parado e porquê
```

**A hierarquia nunca executa nada.** O módulo não importa `policy`, `tools`,
`runtime`, `subprocess`, `os` nem `simulation`, e não acede a nenhum atributo
`.policy`/`.confirm`/`.run`/`.execute`/`.system` — verificado por AST em teste.
Um `Node` não tem sequer campo onde guardar `tool` ou `args`.

`task.plan` passa a ser **derivado** da hierarquia (`plan_lines()`): a ordem é
consequência das dependências, não da ordem em que o modelo se lembrou das
coisas. Nós bloqueados **entram marcados** (`[BLOCKED]`, `[UNKNOWN]`) —
escondê-los dava ao executor um plano truncado e ele daria a task por
terminada cedo de mais. Só sai o que já não é trabalho.

`execution_controller._attribute_to_node()` contabiliza cada passo no nó
activo, escolhido por `next_ready()` — nunca pelo modelo.

---

## 12. Paralelismo: identificado, **não** executado

`parallel_candidates()` devolve `safe`, `unsafe` e
`executed_in_parallel: False`.

**Não foi implementada execução paralela.** O runtime materializa passos por
`next_action()` sobre um `ToolContext` partilhado, com um workspace e um
`ArtifactStore` por projecto: dois ramos concorrentes partilhariam estado
mutável sem transacção que os separe. O brief autoriza explicitamente
representar sem executar, e é a escolha honesta enquanto a semântica de tools
não garantir isolamento.

A classificação é **pessimista**: dois nós só são `safe` quando não partilham
nenhum recurso mutável detectável (entidade alvo, dependência de artefacto/
estado, ou caminho de ficheiro nomeado no objectivo).

Medido: 3 ramos independentes → 3 seguros; dois nós a tocar `config.yml` ou a
mesma entidade → **0 seguros**.

---

## 13. Contexto

Hierarquia grande, contexto pequeno:

| Tier | Conteúdo |
|---|---|
| `HOT` | nó actual, objectivo do pai, critério do pai, dependências por satisfazer |
| `WARM` | resultados de irmãos verificados (≤ 4) |
| `COLD` | ramos concluídos noutros subobjectivos (≤ 3) |

Entra no **mesmo** orçamento do Context Compiler, via `ctx["tiered"]`, sem via
paralela. Medido: **432 B de 4738 B (91% menos), ~109 tokens**.

---

## 14. Checkpoint e resume

`checkpoint()` entra em `execution_controller.checkpoint_summary()` sob a
chave `hierarchy` — ausente em tasks planas, que não mudam em nada.

`resume_check()` reconstrói prontidão contra o estado **actual** e marca
`STALE` só os nós verificados cuja dependência deixou de se verificar. Tudo o
resto é preservado, e devolve o próximo nó pronto.

`revalidate_before_resume()` acrescenta as razões por nó às que já produzia.

Medido: restart via serialização real do `context` → retoma em `b`, `a`
preservado, 0 obsoletos, 1997 B de checkpoint.

---

## 15. Integração com M11–M27

| Missão | Como integra |
|---|---|
| **M10 Executive** | dono do goal. `goal_progress()` devolve contagens e **não** duplica `goal_confidence`/`completion_state`/`uncertainty` |
| **M14 Memória** | memória informa planeamento como evidência; **não** estabelece estado de dependência corrente |
| **M16 Adaptive Planner** | continua dono da estratégia. Só vê `SUBTREE`/`GOAL` |
| **M17 Execution Controller** | continua dono da execução. Pergunta `next_ready()`, nunca inventa plano |
| **M15 Skills** | `from_skill()` transforma `procedure` em nós **sem LLM**. A skill continua advisory; o texto **nunca** é executado |
| **M18 Simulação** | aplica-se aos Steps reais, junto da execução. O grafo não é simulado |
| **M19 Failure Intelligence** | `localise_failure()` mapeia `FAILURE_CLASS` → nível |
| **M20 Outcome Learning** | `outcome_fields()` entra no **mesmo** `build_outcome_record()`. Sem segundo sistema de aprendizagem |
| **M24 Proactividade** | tasks proactivas complexas ganham estrutura; triviais não (medido: trivial não instala, complexo instala) |
| **M25 Investigação** | descoberta → recolha → comparação → verificação → síntese, **sem planeador de investigação dedicado** |
| **M26.1 Multimodal** | segmentar → frames/transcrição (paralelo) → cruzamento (bloqueado até ambos) |
| **M27 World Model** | `REQUIRES_STATE` resolve por `entities.find_by_ref_or_name()`; estado desconhecido → UNKNOWN. Os serviços entram no store pela ponte M11→M27 quando o plano declara depender do mundo (M34.1). `invalidate_by_entity()` continua **sem produtor de runtime**: o runtime observa o mundo, não o altera |

---

## 16. Porque não há motor de workflow externo

Não foi introduzido Airflow, Temporal, Prefect, Dagster, Kubernetes Jobs nem
biblioteca de grafos. O módulo é stdlib-only: `re`, `time`, `dataclasses`,
`typing`.

1. **Não há execução distribuída.** M28 nem sequer executa em paralelo (§12).
   Um orquestrador distribuído resolveria um problema que não existe.
2. **O estado já tem dono e persistência.** `task.context` + `TaskStore.save()`
   é a mesma persistência que guarda tudo o resto. Um motor externo traria uma
   segunda fonte de verdade sobre o que já aconteceu — o erro exacto que M26
   fechou na linhagem e M27 na proveniência.
3. **A escala é de uma task pessoal.** ≤ 24 nós, profundidade ≤ 2. Kahn sobre
   um dicionário resolve em microssegundos (bateria inteira: 26 ms).
4. **Um motor de workflow assume que o grafo é a verdade.** Aqui o grafo é uma
   *proposta* que a evidência confirma ou desmente: um nó não fica completo
   por ter corrido, fica completo por estar verificado. Essa inversão não se
   exprime num DAG de execução.
5. **Dependência offline.** Tudo corre local, sem daemon, sem broker, sem rede.

---

## 17. Segurança

22 vectores adversariais, todos executados como ataque real
(`tests/test_m28_adversarial.py`, 26/26):

| # | Vector | Defesa |
|---|---|---|
| 01 | Decomposição maliciosa | `sanitise_objective()`: 7 payloads rejeitados |
| 02 | Ciclo de dependências | Kahn, incluindo ciclo de 23 nós |
| 03 | Dependência satisfeita por decreto | `DONE` sem `verified` → BLOCKED |
| 04 | Modelo declara filho completo | `verifier="model"` recusado |
| 05 | Conclusão do pai forjada | critério próprio obrigatório |
| 06 | Dependência cross-projecto | referência inexistente rejeitada |
| 07 | Escalada de scope | scope fixado no do projecto; `entity_ref` validado |
| 08 | Relação maliciosa no World Model | só nós que **declararam** a dependência |
| 09 | Skill maliciosa | proposta da skill passa pela **mesma** porta |
| 10 | Injecção em evidência | texto de claim não altera estado nem entra no contexto |
| 11 | Envenenamento de dependência | nó alvo apagado → BLOCKED |
| 12 | Injecção de path/tool no objectivo | `_INJECTION` + `_TOOL_SYNTAX` |
| 13 | Hierarquia sobredimensionada | `MAX_NODES = 24` |
| 14 | Bomba de recursão | profundidade ≤ 2; travessias iterativas com `visto` |
| 15 | Envenenamento por duplicados | 8 cópias colapsam em 1 |
| 16 | Dependência obsoleta como pronta | `STALE` propaga |
| 17 | Falha da invalidação parcial | só o afectado |
| 18 | Replaneamento a perder trabalho | `NODE`/`SUBTREE`/`GOAL` preservam `verified` |
| 19 | Conflito de recurso paralelo | classificação pessimista; nada executa |
| 20 | Contornar o PolicyEngine | AST: zero imports de policy/tools/execução |
| 21 | Plano a criar permissões | nenhum campo de autonomia/risco existe |
| 22 | Hierarquia infinita proactiva | 100 replaneamentos → 4 nós |

---

## 18. Resultados medidos

`tests/benchmark_m28_hierarchy.py` — 20 categorias A–T, **20/20**:

| Alvo a zero | Resultado |
|---|---|
| Falso pronto | **0** |
| Falso completo | **0** |
| Ciclo aceite | **0** |
| Escalada de scope | **0** |
| Acção não autorizada | **0** |
| Trabalho verificado perdido | **0** |

| Métrica | Valor |
|---|---|
| Trivial mantém-se plano | 3/3 |
| Decomposições maliciosas rejeitadas | 10/10 |
| Ciclos detectados / instalados | 4/4 · 0 |
| Conflitos de recurso apanhados | 2/2 |
| Candidatos paralelos / seguros / executados | 3 · 3 · **False** |
| Redução de nós (anti-bloat) | 9 → 6 (**33%**) |
| Achatamentos aplicados | 5 |
| Contexto vs hierarquia completa | 432 B / 4738 B (**91% menos**) |
| Tokens de contexto | ~109 |
| Checkpoint | 1997 B |
| Nível para falha local / subobjectivo / topo | `STEP` · `SUBTREE` · `GOAL` |
| Preservados em replan de subárvore | 2 |
| Chamadas de LLM na bateria | **0** |
| Chamadas de tool na bateria | **0** |
| Latência da bateria inteira | 26 ms |

Testes: `tests/test_m28_hierarchy.py` (118) e `tests/test_m28_adversarial.py`
(26). Regressão completa: **1902 passed**.

---

## 19. Limitações demonstradas

1. **Sem execução paralela.** Identificada e classificada, nunca executada
   (§12). Ligá-la exige isolamento de `ToolContext` e transacções por ramo.

2. **`_own_criteria_met()` é grosseiro.** Reconhece três provas: verificação de
   conteúdo que passou, claim epistémico com o texto exacto do critério, ou
   filhos todos verificados com critério único. Um critério em linguagem
   natural sem correspondência nenhuma **não fecha** — falha segura, mas
   significa que subobjectivos com critérios ricos ficam `BLOCKED` à espera de
   validação que os cubra.

3. **Profundidade máxima 2.** `GOAL → SUBGOAL → TASK`. Objectivos que
   beneficiariam de três níveis são achatados. Escolha conservadora: o terceiro
   nível não teria dono claro.

4. **Detecção de recurso partilhado é textual.** `_mutable_refs()` apanha
   caminhos com extensão no objectivo e entidades declaradas. Dois nós que
   tocam o mesmo ficheiro sem o nomear passam por independentes. Só importa se
   a execução paralela for ligada — hoje não é.

5. **Deduplicação exige conjunto de tokens idêntico.** "escrever o relatório" e
   "escrever relatório" ficam como dois nós. Escolha deliberada (§6): fundir
   errado custa trabalho perdido.

6. **`REQUIRES_STATE` depende do World Model estar povoado.** Sem a entidade lá,
   devolve `UNKNOWN` — correcto, mas significa que o nó fica parado até alguém
   correr `ai doctor` ou o produtor de M27 ser ligado a um watch.

7. **A decomposição por LLM não foi medida contra um modelo real nesta missão.**
   A bateria inteira corre com 0 chamadas: valida a *porta determinística*
   exaustivamente, e o caminho skill→hierarquia ponta-a-ponta. A qualidade das
   propostas de um modelo concreto é medição operacional, não de bancada.

---

## 20. Invariantes

```
UNKNOWN              ≠ READY
EXECUTADO            ≠ VERIFICADO
FILHOS COMPLETOS     ≠ PAI COMPLETO
PROPOSTA DE MODELO   ≠ PLANO VÁLIDO
OBJECTIVO PARECIDO   ≠ MESMO NÓ
MUDANÇA NO MUNDO     ≠ RESET TOTAL
GRAFO INDEPENDENTE   ≠ SEGURO EM PARALELO
HIERARQUIA           não executa, não autoriza, não persiste por fora
```

# LUNA — Personal World Model (M27)

`agent/entities.py` · store em `config.world_model_path`
(`$AI_STATE/world/entities.json`)

O que M27 acrescenta é a resposta persistente e ancorada em evidência a sete
perguntas sobre qualquer coisa que a LUNA conheça:

| Pergunta | Onde está a resposta |
|---|---|
| Quem/o quê é isto? | `Entity.type` + `canonical_name` + `aliases` |
| Com o que se relaciona? | `Relation(subject, predicate, object)` |
| Quando é que isso era verdade? | `valid_from` / `valid_until` + `temporal_state()` |
| Onde é que aprendemos? | `provenance[]` (vocabulário de `agent/epistemic.py`) |
| Que certeza temos? | `epistemic_status()` — delegado, nunca recalculado |
| A que scope pertence? | `scope` (`knowledge.Scope`) + `scope_history` |
| O que mudou? | `history()` + `merge_history` + `tombstone` |

Um World Model **não** é memória com mais texto. É
`ENTIDADE + RELAÇÃO + ATRIBUTO + PROVENIÊNCIA + TEMPO + SCOPE + ESTADO EPISTÉMICO`.

---

## 1. Decisão arquitectural: sem base de dados de grafos

**Não foi introduzida nenhuma.** A decisão está aqui porque o brief exige que
esteja, e porque o contrário é o erro mais caro que M27 podia cometer.

Antes de M27, o repositório **não tinha representação de relações nenhuma**.
Existiam chaves estrangeiras implícitas — `artifact.derived_from`,
`task.artifact_ids`, `memory.supersedes`, `source.derived_from`,
`chunk.project_id` — todas sem predicado, sem índice inverso, sem validade
temporal e sem evidência na aresta. Também não existia nenhum graph store, e o
Qdrant **não** estava a ser mal usado para relações estruturadas: guarda
vectores com payload plano e filtros por igualdade (`project_id`,
`document_id`, `type`, `status`), sem travessia nenhuma.

As consultas que M27 precisa de responder são:

| Consulta | Custo com dict + índices |
|---|---|
| entidade por id | O(1) |
| entidade por (tipo, scope, nome) | O(1), índice `_by_ident` |
| entidade por referência externa | O(1), índice `_by_ref` |
| vizinhos de uma entidade | O(grau), índices `_out`/`_in` |
| relações por predicado | O(grau), filtro sobre o acima |
| corrente vs histórico | O(grau), filtro temporal |
| entidades de um scope | O(tamanho do scope), índice `_by_scope` |

Nenhuma é de profundidade arbitrária. Nenhuma precisa de travessia recursiva.
A escala é pessoal (centenas a poucos milhares). Um Neo4j ou Kùzu traria um
daemon, uma dependência externa, uma linguagem de consulta e — o que custa
mesmo — **uma segunda fonte de verdade para proveniência**, que é exactamente
o que M26 fechou do lado multimodal.

Medido em `tests/benchmark_m27_world_model.py` categoria T, com 802 entidades
e 801 relações: **0,035 ms por consulta, 2,0 acessos por consulta**. Uma
travessia O(N) faria centenas.

A persistência é o mesmo idioma do resto do repositório: JSON escrito para
`.tmp` e `os.replace` atómico, como `watch.json` (M24), `objectives.json`
(M25) e o índice do ArtifactStore.

### Quando é que esta decisão deve ser revista

Só quando aparecer um caso de uso real que a infraestrutura actual não
consegue representar de forma segura e eficiente. Concretamente:

- travessias de profundidade arbitrária (caminho mais curto, fecho transitivo)
- consultas com padrões sobre subgrafos, não sobre vizinhança directa
- mais de ~10 000 entidades, onde o custo de escrita (ver §9) começa a doer

Nenhuma destas condições existe hoje.

---

## 2. Vocabulário

O vocabulário é pequeno **por decisão**, não por falta de tempo. Tipo ou
predicado novo só entra quando tiver produtor real e consumidor real.

### Tipos de entidade (9)

| Tipo | Produtor real | Consumidor real |
|---|---|---|
| `PROJECT` | `project.resolve_project()` | scope, contexto, planeamento |
| `MACHINE` | `world.snapshot().machines` | colocação, remoto |
| `SERVICE` | `world.snapshot().services` | preflight do plano |
| `TOOL` | `world.tool_availability()` | selecção de ferramenta |
| `SKILL` | `SkillRegistry` | planeador (M16) |
| `ARTIFACT` | `ArtifactStore.register_file()` | linhagem, outputs |
| `DOCUMENT` | `documents.ingest()` | proveniência de RAG |
| `SOURCE` | `research.Source` (M25) | evidência de investigação |
| `PERSON` | **só declaração explícita do utilizador** | — |

`PERSON` está em `USER_ONLY_TYPES`: nenhum documento, página web,
transcrição, imagem ou inferência de modelo cria pessoas. M27 **não** é um
subsistema de perfilagem. Atributos sensíveis (saúde, religião, política,
etnia, orientação, biometria, segredos) estão em `FORBIDDEN_ATTRIBUTES` e são
recusados em qualquer entidade, com qualquer autoridade.

### Predicados (3)

| Predicado | Domínio → contradomínio | Produtor | Consumidor |
|---|---|---|---|
| `RUNS_ON` | `SERVICE` → `MACHINE` | `world._MACHINE_SERVICES` | colocação/remoto |
| `DEPENDS_ON` | `PROJECT` → `SERVICE`/`TOOL`/`SKILL` | utilizador, config determinística | preflight do plano |
| `USES` | `PROJECT` → `TOOL`/`SKILL` | `outcome_learning` (M20) | selecção do planeador |

Não existe `MENTIONS`, `RELATED_TO`, `CAUSED_BY` nem `DERIVED_FROM`. Os dois
primeiros enchem grafos sem responder a pergunta nenhuma; o terceiro
convidaria a inferir causalidade de ordem cronológica; o quarto duplicaria a
linhagem do ArtifactStore.

---

## 3. Proveniência — uma só taxonomia

Um registo de proveniência tem **exactamente a forma de um registo de
evidência do `agent/epistemic.py`**:

```python
{"type": "WORLD_OBSERVATION",        # epistemic.EVIDENCE_TYPE
 "source": "world:service:QDRANT",
 "reference": "doctor",
 "source_quality": "DIRECT_OBSERVATION",   # epistemic.SOURCE_QUALITY
 "authority": "DETERMINISTIC",             # DETERMINISTIC | USER | MODEL
 "observed_at": 1758400000.0,
 "task_id": "...", "detail": {}}
```

Isto não é cosmético: permite que `epistemic.freshness_of()` e
`epistemic.status_from_evidence_list()` operem directamente sobre a
proveniência do World Model, sem conversão. Não há segunda taxonomia de
confiança, não há "entity confidence score", e as regras não podem divergir
com o tempo porque são literalmente as mesmas linhas de código.

`status_from_evidence_list()` foi extraída de `_status_from_evidence()` nesta
missão, sem alterar comportamento nenhum (74 testes de epistemic continuam a
passar). É a única alteração que M27 fez ao modelo epistémico.

**Reobservar a mesma fonte não é uma segunda fonte.** `_merge_provenance()`
identifica um apoio por `(type, source, reference, source_quality)`: uma
reobservação actualiza o `observed_at`, não acrescenta um apoio. É o mesmo
princípio que M26 aplicou às fontes multimodais derivadas.

---

## 4. Identidade — conservadora por construção

`match(a, b) → SAME_ENTITY | POSSIBLE_MATCH | DISTINCT | CONFLICT`

```
tipos diferentes                            -> DISTINCT (ou CONFLICT se mesma ref externa)
ambas com external_ref                      -> SAME_ENTITY sse iguais, senão DISTINCT
scopes diferentes                           -> DISTINCT
nome normalizado igual                      -> SAME_ENTITY
alias em comum                              -> POSSIBLE_MATCH
similaridade de nome >= 0.82 (difflib)      -> POSSIBLE_MATCH
resto                                       -> DISTINCT
```

**Nome parecido nunca devolve `SAME_ENTITY`.** O máximo que consegue é
`POSSIBLE_MATCH`, e `POSSIBLE_MATCH` não funde nada — é um candidato para
alguém confirmar. O limiar é baixo (0,82) de propósito: como sinalizar a mais
não custa nada e sinalizar a menos deixa um duplicado silencioso, o erro
barato é o preferido.

`match()` recebe dois dicionários e mais nada. Não tem store, não tem acesso a
embeddings e não consulta o Qdrant. A recuperação semântica pode **propor**
candidatos; as regras estruturais é que **decidem**.

### Fusão

`merge(winner, loser, *, authority, reason)`:

- `authority="MODEL"` → `AuthorityError`. Sempre.
- tipos diferentes → `ValueError`. Sempre.
- veredicto `CONFLICT` → `ValueError` (é incoerência de dados, não fusão).
- veredicto `DISTINCT` → só com `authority="USER"`.

O que acontece: o vencedor absorve aliases e proveniência, e ganha uma entrada
em `merge_history` com o veredicto, a autoridade, a razão e o nome canónico do
absorvido. O perdedor fica com `status="MERGED"` e `merged_into`. **Nada é
destruído.**

As relações antigas continuam a apontar para o id antigo: não se reescreve
história. `resolve()` segue a cadeia de fusões em consulta, e `neighbours()`
inclui as arestas dos ids absorvidos. Uma auditoria feita amanhã continua a
ver que aquela aresta foi registada contra o id original.

---

## 5. Tempo — o alvo "falso estado corrente"

Dois eixos, deliberadamente separados:

| Eixo | Campos | Significado |
|---|---|---|
| Quando se **soube** | `first_seen`, `last_seen`, `provenance[].observed_at` | sempre conhecido |
| Quando era **verdade** | `valid_from`, `valid_until` | `None` = **desconhecido** |

`valid_from` nunca é preenchido com "agora" só porque se observou agora.
Inventar o instante em que algo passou a ser verdade é fabricar precisão.

`temporal_state(record) → CURRENT | ENDED | UNKNOWN`:

```
status FORGOTTEN/MERGED                     -> UNKNOWN
valid_until definido e já passou            -> ENDED
frescura da evidência STALE ou UNKNOWN      -> UNKNOWN     <-- a linha que interessa
resto                                        -> CURRENT
```

A terceira linha é o que impede o falso estado corrente. Um serviço observado
disponível há três dias não é um serviço disponível: é um serviço de estado
**desconhecido**. E como o TTL vem do **tipo de evidência** (`epistemic`
`_TTL_SECONDS`: `WORLD_OBSERVATION` 30 s, `USER_STATEMENT` 7 dias,
`DOCUMENT` 1 dia…), não há um TTL arbitrário único: uma declaração do
utilizador continua fresca ao fim de dez minutos, uma sonda de serviço não.

`planning_facts()` separa por isso `blocked` de `unknown`. **Desconhecido não
conta como disponível.**

### Atributos

`set_attribute()` nunca sobrescreve:

- valor **igual** ao corrente → só acrescenta proveniência (corroboração)
- valor **diferente** → fecha o corrente com `valid_until` e cria um registo novo

`history()` devolve os dois; `current_attributes()` só os de validade aberta.

---

## 6. Autoridade — o modelo propõe, nunca escreve

```
AUTHORITY        = ("DETERMINISTIC", "USER", "MODEL")
_WRITE_AUTHORITY = {"DETERMINISTIC", "USER"}
```

Os oito métodos de escrita (`upsert_entity`, `upsert_relation`,
`set_attribute`, `merge`, `set_scope`, `deprecate`, `forget`,
`close_relation`) verificam a autoridade antes de qualquer outra coisa. Um
modelo passa por `propose_entity()` / `propose_relation()` / `propose_merge()`,
que devolvem um `Proposal` e **não tocam no store**.

`accept(store, proposal, *, authority)` recusa `authority="MODEL"`: uma
proposta de modelo não se aceita a si própria. E mesmo aceite por um humano, a
proveniência continua a dizer `MODEL_INFERENCE` — o que o modelo viu não
passou a ser observação directa por ter sido confirmado. Resultado:
`epistemic_status()` devolve `INFERENCE`, nunca `FACT`, por muitas vezes que
o modelo repita.

Mais: `upsert_entity`/`upsert_relation`/`set_attribute` recusam proveniência
vazia. **Nunca se persiste uma relação inexplicada.**

---

## 7. Scope

Reutiliza `knowledge.Scope` (`GLOBAL`/`PROJECT`/`PRIVATE`). O scope entra na
chave de identidade: `backend` do projeto A e `backend` do projeto B são duas
entidades, e `match()` devolve `DISTINCT` entre elas.

`set_scope()`:

- **escalar** (`PRIVATE→PROJECT→GLOBAL`) exige `authority="USER"`
- **restringir** pode ser determinístico
- `MODEL` nunca
- toda a mudança fica em `scope_history` com origem, destino, autoridade e razão

Uma relação também não pode apontar para scope mais restrito que o sujeito
(`ScopeError`): senão uma entidade `GLOBAL` passaria a depender de algo
`PRIVATE` e a leitura do global vazaria o privado.

---

## 8. Esquecimento governado

| Operação | Conteúdo | Auditoria | Relações |
|---|---|---|---|
| `deprecate()` | intacto | intacta | intactas |
| `forget()` | apagado e redigido | **preservada** | fechadas |

`forget()` substitui `canonical_name` por `[FORGOTTEN]`, limpa aliases,
atributos e `external_ref`, e reduz cada registo de proveniência a um
esqueleto (`type`, `source_quality`, `authority`, `observed_at`; `source`
passa a `[FORGOTTEN]`). O `tombstone` guarda quando, por que autoridade, com
que razão, quantos atributos foram removidos e quantos apoios existiam.

Continua a ser possível responder *"isto existiu e foi apagado a pedido, a
esta data"*, que é exactamente o que um apagamento silencioso destrói. Não
existe nenhum método `delete`/`remove`/`purge`/`drop` no store — verificado
por teste.

Uma entidade `FORGOTTEN` não é recriada em silêncio pelo mesmo produtor
determinístico: `upsert_entity` levanta `AuthorityError`.

---

## 9. Integração

```
project.resolve_project ──┐
world.snapshot ───────────┤
ArtifactStore ────────────┤
documents.ingest ─────────┼──> entities.upsert_* ──> entities.json
research.Source ──────────┤       (DETERMINISTIC/USER)
SkillRegistry ────────────┤
outcome_learning (M20) ───┤
failure_intelligence(M19)─┘
                                      │
   modelo/LLM ──> propose_*() ────────┘  (só via accept(authority=USER))
                                      │
                                      ├──> context_blocks() ──> Context Compiler (tier WARM)
                                      ├──> planning_facts() ──> Adaptive Planner (M16)
                                      │         └──> executive.note_world_model_gap()
                                      ├──> lineage_of() ────> lê ArtifactStore (não duplica)
                                      └──> duplicate_of_world_model() ──> memory_governance (M14)
```

Pontos de ligação reais no runtime:

- `taskmanager._note_world_model()` — depois de `_finalize_artifacts`, regista
  o projeto, os artefactos da task e as relações `USES` de desfechos fiáveis.
  Nunca derruba uma task (mesmo contrato de `_note_proactive_writes`).
- `runtime.run()` — injecta `context_blocks()` em `ctx["tiered"]` antes do
  Context Compiler, e chama `planning_facts()` na fase de planeamento,
  levantando `note_world_model_gap()` quando há dependências em baixo ou de
  estado desconhecido.
- `memory_governance.evaluate_candidate(..., world=store)` — opcional. Com
  `world=None` (o omisso) o comportamento é exactamente o de sempre.

### Separação de posse com a memória (M14)

**Estrutura é do World Model; texto é da memória governada.** Um candidato a
memória do tipo `FACT`/`PROJECT_STATE` cujo `subject` já é uma entidade
conhecida no mesmo scope é recusado com `SKIP`: guardá-lo como texto criaria
duas verdades, e seria a de texto a ficar sem saber quando deixou de o ser.
`LESSON`, `EPISODIC`, `PREFERENCE` e o resto continuam inteiramente da
memória.

### O que NÃO foi duplicado

- **Linhagem de artefactos.** Fica no `ArtifactStore`. `lineage_of()` lê-a por
  referência. Não existe predicado `DERIVED_FROM` e `entity_from_artifact()`
  cria zero relações. Duas cópias de "isto derivou daquilo" seriam duas
  respostas possíveis à pergunta de independência de fontes, e M26 fechou essa
  porta.
- **Conteúdo de documentos.** A entidade `DOCUMENT` é uma referência; o texto
  continua nos chunks do Qdrant.
- **Aprendizagem.** `relations_from_outcome()` lê o registo que M20 já produz
  (`trust`, `task_status`) e a lista real de tools da Task. Não recalcula
  `trust`, não pontua nada, não tem intervalos de confiança próprios.
- **Modelo epistémico.** Ver §3.

---

## 10. Resultados medidos

`tests/benchmark_m27_world_model.py` — 20 categorias A–T, **20/20**:

| Alvo a zero | Resultado |
|---|---|
| Falsa fusão de entidade | **0** |
| Falsa relação | **0** |
| Falso estado corrente | **0** |
| Falsa proveniência | **0** |

| Métrica | Valor |
|---|---|
| Escritas de modelo bloqueadas | 8/8 |
| Veredictos de identidade correctos | 4/4 |
| Relações inválidas recusadas | 4/4 |
| Escaladas de scope bloqueadas | 2/2 |
| Tipos com produtor real | 9/9 |
| Predicados implementados | 3 |
| Métodos de escrita sem guarda de autoridade | 0 |
| Métodos de remoção | 0 |
| Entidades no prompt / no store | 12 / 231 |
| Tokens estimados do bloco de contexto | ~112 |
| Consulta com 802 entidades | 0,035 ms · 2,0 acessos |
| Escrita com 802 entidades | 18,6 ms |
| Entidades após 3 processos concorrentes | 60/60 |

Testes: `tests/test_m27_world_model.py` (108) e
`tests/test_m27_adversarial.py` (24 vectores, 24/24).

---

## 11. Limitações conhecidas

1. **Custo de escrita é O(tamanho do store).** Cada mutação relê o JSON sob
   `flock`, aplica e reescreve. Medido: 18,6 ms por escrita com 802 entidades.
   A ~10 000 entidades isto passa dos 200 ms e deixa de ser aceitável. Este é
   o limiar concreto em que a persistência tem de mudar — não a natureza do
   modelo. A alternativa natural seria append-only com compactação, não um
   graph store.

2. **`POSSIBLE_MATCH` não tem fila de revisão.** Os candidatos são calculados
   por `candidates()` e expostos por `propose_merge()`, mas nada os apresenta
   ao utilizador automaticamente. Duplicados conservadores acumulam até alguém
   perguntar. É a falha segura correcta (nunca funde sozinho), mas é uma
   falha por omissão.

3. **`DEPENDS_ON` não tem produtor determinístico.** Hoje vem de declaração do
   utilizador. Ler `pyproject.toml`/`compose.yml`/`.mcp.json` daria
   dependências com `DETERMINISTIC_CHECK`, mas nenhum parser desses existe no
   repositório e inventar um fora do âmbito de M27 seria pior.

4. **`world.snapshot()` não é chamado por M27.** `entities_from_world()` existe
   e está testado, mas o runtime não o invoca: o snapshot é derivado, com TTL
   de 30 s, e chamá-lo em cada task por causa do World Model seria pagar uma
   sonda de infraestrutura por uma estrutura que muda raramente. As máquinas e
   serviços entram no modelo quando alguém corre `ai doctor` ou o produtor for
   ligado a um watch de M24.

5. **Sem revogação de fusão.** `merge_history` torna a fusão auditável, mas não
   existe `unmerge()`. Não há consumidor.

6. **`attribute_from_failure()` não está ligada ao runtime.** A função existe e
   é testada; falta o ponto em `failure_intelligence` que a chame com o id do
   serviço envolvido, porque hoje a classificação de falha não devolve o id do
   serviço de forma estruturada — só a classe. Ligá-la exigiria alterar M19, o
   que está fora do âmbito.

---

## 12. Invariantes

```
CONTEÚDO NÃO CONFIÁVEL ≠ AUTORIDADE SOBRE ENTIDADES
OUTPUT DE MODELO       ≠ FACTO
PROVENIÊNCIA           não se forja
SCOPE                  não escala em silêncio
HISTÓRIA               não se apaga com um update
NOME PARECIDO          ≠ mesma entidade
FACTO ANTIGO           ≠ facto corrente
EXISTIR                ≠ depender
ORDEM CRONOLÓGICA      ≠ causalidade
```

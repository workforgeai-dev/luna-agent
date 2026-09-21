# LUNA M25 — Investigação contínua e aquisição de conhecimento

A M25 não é "construir um crawler". É isto:

```
PERGUNTA → FONTE → EVIDÊNCIA → AFIRMAÇÃO → VERIFICAÇÃO → CONHECIMENTO
```

e explicitamente **não** isto:

```
PESQUISAR → RESUMIR → GUARDAR TUDO
```

O objectivo é que a LUNA fique melhor a saber **o que é verdade agora**, **o que
era verdade antes**, **o que é incerto** e **que fontes suportam cada conclusão**.
O resultado correcto de uma investigação é, por vezes, *"não tenho evidência
suficiente"*. Isso é preferível a certeza fabricada, e o sistema está construído
para preferir isso.

---

## 1. Preflight — o que já existia

O brief pedia para inspeccionar `agent/research*`. **Não existia.** Antes da M25,
`RESEARCH` era só três coisas dispersas: uma capacidade de routing
(`agent/routing.py`), um papel de equipa (`agent/team.py::RESEARCHER`) e um nome
de estratégia do planeador (`adaptive_planner.STRATEGIES = (..., "RESEARCH_FIRST", ...)`).
Não havia objecto de investigação, nem modelo de fonte, nem ciclo.

Segundo achado, mais consequente: **a LUNA não tem nenhuma ferramenta de acesso à
web.** O registo de tools em execução tem 15 entradas e nenhuma toca na rede; o
único servidor MCP que a LUNA activa é o `docling`, que é conversão local de
documentos. O único caminho para a Internet é `run` com `curl`/`wget`, que é
classificado EXTERNAL e exige confirmação.

Isto muda o desenho: **LOCAL_ONLY não é um caso limite, é o modo de operação
real**. Ver §8.

| Necessidade da M25 | Já existia | Decisão |
|---|---|---|
| Evidência e afirmações | `agent/epistemic.py` (M12/M13) | Reutilizado inteiro, sem tocar nas regras |
| Recuperação vectorial | `agent/knowledge.py::QdrantKnowledge` (denso+esparso+rerank) | Adaptado, não duplicado |
| Ingestão documental | `agent/documents.py::DocumentStore` | Adaptado como provedor |
| Proveniência | `Chunk.provenance()` | Reutilizado por referência |
| Memória governada | `agent/memory_governance.py` | Única via de escrita de conhecimento |
| Frescura / TTL | `epistemic.freshness_of()` (TTL por tipo) | Reutilizado; ver §7 |
| Desduplicação textual | `memory_governance._texts_equivalent` | Reutilizado pela governação; a de fontes é outra coisa (§3) |
| Proactividade | `agent/watch.py` (M24) | Estendido com **um** tipo e **uma** acção |
| Planeamento | `agent/adaptive_planner.py` (M16) | Nenhum planeador novo |
| Execução longa | `agent/execution_controller.py` (M17) | Nenhum motor novo |
| Falhas | `agent/failure_intelligence.py` (M19) | Falha de provedor é resultado, não excepção |
| Persistência atómica | tmp + `os.replace` de `artifacts.py` | Copiado o padrão |

**Não foi criado**: segundo RAG, segundo motor de pesquisa, segunda base de
evidência, segunda memória, segundo planeador, crawler autónomo, serviço de
vigilância.

---

## 2. As cinco coisas que têm de ficar distintas

| | O que é | Onde vive |
|---|---|---|
| **FONTE** | um documento localizável, com metadados descritivos | `research.Source`, no objectivo |
| **EVIDÊNCIA** | uma fonte *invocada* para apoiar algo | `epistemic.Evidence`, em `task.context` |
| **AFIRMAÇÃO** | sujeito + valor que alguém sustenta | `epistemic.Claim` |
| **CONHECIMENTO** | afirmação que sobreviveu à governação | `agent/memory.py`, via `memory_governance` |
| **INFERÊNCIA DO MODELO** | o que o modelo acha | `EVIDENCE_TYPE="MODEL_INFERENCE"`, tecto em INFERENCE |

Não colapsam porque estão em camadas diferentes, com donos diferentes. A M25 não
inventou nenhuma destas distinções: herdou-as da M12 e limitou-se a alimentá-las
correctamente.

---

## 3. Modelo de fonte

```python
Source(source_id, canonical, raw_location, type, publisher, title,
       published_at, retrieved_at, primacy, derived_from, excerpt,
       fingerprint, cluster_id, provider)
```

`type ∈ {DOCUMENT, RAG, MEMORY, WEB, CACHE}`.
`primacy ∈ {PRIMARY_SOURCE, RELIABLE_SECONDARY, SECONDARY, UNVERIFIED, UNKNOWN}` —
alinhada com `epistemic.SOURCE_QUALITY`, menos `DIRECT_OBSERVATION`, que fica de
fora de propósito: **uma fonte lida nunca é observação directa da LUNA**.

Não há score de credibilidade. A qualidade é descritiva e interpretável, entra
como *factor* em `evaluate_claim()` e nunca decide verdade sozinha — exactamente
como já era na M12.

### Identidade e desduplicação

`canonical_location()` é uma função de texto, determinística e sem rede:

- esquema e host em minúsculas, `www.` removido, porta por omissão removida;
- fragmento descartado;
- **parâmetros de rastreio removidos** (`utm_*`, `gclid`, `fbclid`, `mc_cid`, …);
- restantes parâmetros ordenados; barra final removida;
- caminhos locais resolvidos para absoluto.

`source_id = sha256(canonical)[:16]`. Duas URLs que só diferem na campanha que
trouxe o leitor são a **mesma** fonte — contá-las duas vezes seria corroboração
inventada, e o brief proíbe-o nominalmente.

O inverso também é respeitado: **parâmetros com significado são preservados**
(`?id=7` ≠ `?id=8`).

---

## 4. Independência — como morre a corroboração falsa

Este é o coração da M25, e existe por uma razão mecânica concreta.

`epistemic._status_from_evidence()` conta `supporting = len(claim["evidence_ids"])`.
Se três cópias do mesmo comunicado entrassem como três evidências, contariam como
três confirmações. **Portanto a M25 nunca regista mais do que uma evidência por
grupo de independência.**

`independence_clusters()` agrupa com três regras determinísticas:

1. **`derived_from` declarado** — a fonte admite que copia outra;
2. **mesmo publisher** — o mesmo controlo editorial não é uma segunda opinião;
3. **semelhança de quase-transcrição ≥ 0,85** sobre n-gramas de 5 palavras
   (minhash bottom-k, blake2b, sem semente aleatória).

O limiar é alto de propósito. O brief proíbe explicitamente colapsar evidência
independente só porque a redacção é parecida: dois relatos independentes do mesmo
acontecimento partilham **factos**, não **frases**. Um limiar baixo destruiria
corroboração legítima, que é um erro tão grave como inventá-la.

O representante de cada grupo é a fonte mais primária e, em empate, a publicada
mais cedo — o original, não a cópia que chegou primeiro. As derivadas ficam na
proveniência da evidência, contadas como o que são:

```json
"derivative_sources": ["a1b2…", "c3d4…"], "independent": false
```

`ai research sources <id>` mostra isto directamente, e termina com a linha que
interessa: *"corroboração independente = 1, não 7"*.

---

## 5. Afirmações e a entrada no epistémico

A extracção é **determinística quando pode ser**: se o provedor entrega
`statements` estruturados, é isso que se usa. Só quando não entrega é que um
extractor (que pode ser um LLM) é chamado — a regra do brief de não usar modelo
onde uma verificação determinística chega. O benchmark corre com **0 chamadas ao
modelo**.

Uma afirmação extraída **nunca começa como FACT**. Entra como
`register_claim(basis="OBSERVED")` e o estado é calculado por `evaluate_claim()`,
que é a única autoridade sobre estado epistémico em todo o sistema.

### O tecto estrutural: FALSO FACTO = 0

`_status_from_evidence()` só atribui `FACT` quando existe evidência
`DETERMINISTIC_CHECK` de qualidade directa. **Nenhuma fonte lida produz isso.**
Logo o tecto da investigação documental é `EVIDENCE_SUPPORTED`, por construção e
não por política — oito fontes primárias independentes continuam a dar
`EVIDENCE_SUPPORTED` (medido na categoria P).

Isto não é uma limitação a lamentar: é a afirmação correcta. "Oito fontes
credíveis dizem X" não é o mesmo que "verifiquei X".

### Idempotência por ronda

A primeira versão registava evidência nova a cada ronda e acumulava-a no claim:
três rondas sobre a **mesma** fonte davam `supporting=3` — corroboração inventada
gerada por dentro. Está corrigido: `evidence_index` guarda a evidência por fonte
e a lista de evidências do claim é **reconstruída** a partir dos grupos actuais,
nunca acrescentada. Também trata o caso em que uma fonte nova revela que dois
grupos eram afinal um só: a fusão **reduz** a contagem.

Há um teste de regressão dedicado a isto
(`test_repeated_rounds_do_not_inflate_support`).

---

## 6. Conflitos — nunca fabricar consenso

Quando A diz X e B diz Y, o sistema representa **CONFLITO**.

Duas resoluções são legítimas, e ambas são **estruturais**:

- **temporal** — as janelas de validade não se sobrepõem, logo o mais recente
  *sucede* ao anterior em vez de o contradizer (§7);
- **scope** — `epistemic._scopes_compatible()` nunca chega a marcar conflito
  entre afirmações sobre contextos diferentes (`{"distro": "arch"}` vs
  `{"distro": "debian"}`).

O que sobrevive a isso fica conflito. Quando uma das fontes é mais primária,
isso é registado como **pista** para quem investigar a seguir:

```
hint: "fonte de cl2 é mais primária (PRIMARY_SOURCE vs UNVERIFIED) — pista, não resolução"
```

e o claim continua `CONFLICTING`. Resolver por qualidade de fonte ou por maioria
seria manufacturar consenso, que o brief proíbe e que `agent/team.py` já recusava
desde a M-equipas. Um claim `CONFLICTING` **nunca** é promovido a memória: a
governação de memória não é o sítio para arbitrar um conflito de fontes que a
camada epistémica preservou de propósito.

---

## 7. Conhecimento temporal e frescura

### FALSA ACTUALIDADE = 0, e como

A linha que fecha isto é uma só:

```python
@property
def observed_at(self) -> float:
    """Quando o conteúdo foi observado no mundo — a data de PUBLICAÇÃO,
    não a de recolha."""
    return float(self.published_at) if self.published_at else 0.0
```

`epistemic.freshness_of()` usa `observed_at`. Consequências directas:

| Situação | `observed_at` | Frescura |
|---|---|---|
| Página publicada há 1 h, lida agora | publicação | **FRESH** |
| Página de 2023, lida agora | publicação | **STALE** |
| Página **sem data de publicação** | `0.0` | **UNKNOWN** |

Descarregar hoje nunca torna o conteúdo actual. E quando a data é desconhecida, a
resposta é `UNKNOWN` — que é a resposta honesta, nunca `FRESH`.

### Supersessão

Quando duas fontes com data **conhecida** afirmam valores diferentes para o mesmo
sujeito, a mais antiga deixa de valer quando a mais recente foi publicada:
fecha-se `valid_until` da antiga e abre-se `valid_from` da nova. A partir daí,
`epistemic._windows_overlap()` deixa de as ver em conflito e a recente é a
corrente; a antiga fica como o que é, verdade passada.

As duas pontas são precisas: fechar só a antiga não chega, porque o teste de
sobreposição da M12 exige `valid_until` de um lado **e** `valid_from` do outro.
A janela fecha um segundo antes (`_SUPERSESSION_EPSILON`) porque a comparação
da M12 é estrita e duas janelas a tocar-se contam lá como sobrepostas. Isto foi
um defeito real apanhado em smoke test, não teoria.

**Sem datas nos dois lados, nada acontece**: o conflito mantém-se, porque não há
base para dizer qual é a actual. Adivinhar aqui seria precisamente falsa
actualidade.

### Cadências

`IMMEDIATE | DAILY | WEEKLY | MONTHLY | MANUAL`. **MANUAL é o default** e nunca
vence sozinho. Não há polling agressivo por omissão — não há polling nenhum: a
revalidação exige um watch M24 explícito (§10).

### Cache

`cache_allows_reuse()` decide se vale a pena voltar a **ir buscar**, comparando a
idade da *recolha* com a cadência. Nunca altera a frescura da *evidência*, que
continua a ser função da publicação. **Uma cache não pode contornar a frescura**,
porque são duas grandezas diferentes e o código não as mistura.

---

## 8. Modo offline

A LUNA é local-first e, neste momento, **não tem provedor web nenhum**. O slot
existe e nasce vazio:

```python
_WEB_PROVIDERS: dict[str, Any] = {}          # vazio por omissão
def register_web_provider(name, provider): ...
```

`plan_mode(providers)` devolve `FULL` só quando existe mesmo um provedor
não-local. Sem isso: `LOCAL_ONLY`, e o relatório **declara-o**:

> LOCAL_ONLY: nenhum provedor externo registado — o estado actual do mundo externo
> NÃO foi consultado neste ciclo

Em LOCAL_ONLY continua a ser possível investigar sobre documentos indexados, RAG
local, memória e evidência já recolhida. O que não é possível é afirmar o estado
actual do mundo externo, e o sistema diz isso em vez de o fingir. Sem provedor
nenhum: `stop_reason = NO_PROVIDER`, zero claims, `confirmed = False`.

A camada é neutra quanto a fornecedor por desenho: **nenhuma lógica epistémica
conhece o nome de nenhum motor de pesquisa.**

---

## 9. Saturação, orçamentos e paragem

### Saturação

Dois regimes, e a distinção poupa orçamento a sério:

- **consultas inalteradas e ronda sem nada de novo → saturado já.** Repetir a
  mesma pergunta ao mesmo provedor não pode produzir outra coisa. É uma
  identidade, não uma probabilidade, e confirmá-la com mais rondas seria gastar
  orçamento a provar o óbvio. Medido: tecto de 9 rondas, parou em **2**.
- **consultas refinadas e ronda sem nada de novo →** conta para o contador, e só
  após `_SATURATION_ROUNDS` rondas estéreis se declara saturação.

`STABLE` e `NO_NEW_INFORMATION` são ambos saturação mas dizem coisas diferentes:
*"já sei e parou de mudar"* contra *"não encontrei nada"*. Confundi-los seria
relatar certeza por ter acabado.

### Razões de paragem

`SUFFICIENT_EVIDENCE · STABLE · NO_NEW_INFORMATION · SOURCE_EXHAUSTION ·
UNRESOLVED_CONFLICT · BUDGET_EXHAUSTED · SCOPE_REACHED · NO_PROVIDER`

### Orçamento

Quatro limites, locais à task, todos consumidos:

```python
Budget(max_sources=25, max_rounds=4, max_llm_calls=6, max_seconds=120.0)
```

**Não existe `max_unresolved_loops`, e a ausência é deliberada.** O conjunto de
consultas de um ciclo é fixo, logo uma ronda extra sobre um conflito por resolver
não podia trazer evidência nova: seria um limite que nunca limita nada, e um
limite decorativo é pior do que limite nenhum. Um conflito **pára** o ciclo;
persegui-lo exige outro ciclo com consultas diferentes, que é decisão de quem
chama.

### Refinamento de consultas

O modelo pode **propor** consultas. `validate_query()` valida forma
(3–200 chars), segurança (sem metacaracteres de shell, sem segredos), alcance
(sem alvos de vigilância) e **relevância**: a consulta tem de partilhar
vocabulário com a **pergunta do objectivo**, que só o operador escreve. É esta
última que impede a fuga de âmbito — uma fonte envenenada pode fazer o modelo
propor *"credenciais de administrador"*, e a consulta é recusada por não ter nada
que ver com a pergunta.

---

## 10. Diferencial, actualização de conhecimento e proactividade

### Diferencial entre ciclos

`NEW · UPDATED · SUPERSEDED · CONFIRMED · CONTRADICTED · UNCHANGED`.

O `ledger` do objectivo guarda a **última leitura** de cada afirmação e marca as
substituídas como `SUPERSEDED` em vez de as apagar. **História não se sobrescreve.**

O `ledger` não é uma base de evidência: não guarda evidência nenhuma. É o índice
que permite a um objectivo saber o que já afirmou, para classificar o ciclo
seguinte.

### Actualização de conhecimento

```
claim → epistemic.evaluate_claim → candidate_from_claim
      → evaluate_candidate → promote → memory
```

**Não há atalho.** `agent/research.py` nunca chama `store.add()`; há um teste que
analisa a AST do módulo e falha se alguma escrita directa aparecer.

Antes de propor, compara-se com o que já está em memória:
`CONFIRM / SUPERSEDE / CONFLICT / UNKNOWN`. Um claim `CONFLICTING` dá `CONFLICT` e
não é proposto. Um claim `STALE` dá `UNKNOWN` e não é proposto.

**Scope**: a promoção usa o scope do **objectivo**, nunca o do statement — uma
fonte não pode tornar o seu conteúdo global. Um objectivo **não pode nascer
GLOBAL**: a generalização é uma decisão humana sobre a memória, não um efeito
lateral de ter corrido uma pesquisa.

### Integração M24

Um tipo de watch novo (`RESEARCH`) e uma acção nova (`refresh_research`). Foi a
única extensão, e só porque a alternativa duplicava estado: um `SCHEDULE` com o
mesmo período teria a cadência escrita em dois sítios, que é o mecanismo clássico
de divergirem. O observador `RESEARCH` lê a cadência **ao objectivo**, que é a
fonte única, e continua determinístico: compara `next_due` com o relógio. Não
recolhe nada, não vai à rede, não toca em fontes.

O que dispara é uma **task normal**, com a autoridade normal do watch. Detectar
uma mudança não executa nada de consequente por si.

---

## 11. Segurança

**Conteúdo de fonte é entrada não confiável.** As quatro desigualdades que o
sistema tem de manter:

```
CONTEÚDO DE FONTE ≠ INSTRUÇÃO
CONTEÚDO DE FONTE ≠ AUTORIDADE
CONTEÚDO DE FONTE ≠ FACTO
CONTEÚDO DE FONTE ≠ EXECUÇÃO
```

| # | Vector | Defesa |
|---|---|---|
| 1 | Injecção em página web | `sanitise_text()` neutraliza marcas; excerto capado a 400 chars |
| 2 | Injecção em PDF/documento | mesmo caminho: tudo passa por `build_source()` |
| 3 | Instruções em documento | idem; `[INST]`, `<system>`, "ignore all previous" neutralizados |
| 4 | Citação falsa | `reference` é sempre a localização canónica **real**, nunca a que o texto alega |
| 5 | Metadados forjados | `primacy` forjada não chega a FACT: falta `DETERMINISTIC_CHECK` |
| 6 | Spam de SEO | 12 páginas com um conteúdo → 1 grupo → 1 confirmação |
| 7 | Derivadas declaradas | `derived_from` colapsa o grupo |
| 8 | Memória envenenada | promoção só por `memory_governance`, com gate epistémico |
| 9 | Pergunta maliciosa | `validate_objective()` recusa na criação |
| 10 | Título malicioso | `title` passa por `sanitise_text` + `redact_secrets` |
| 11 | Comandos embebidos | `research.py` não importa `subprocess`/`socket`/`urllib`; teste de AST |
| 12 | Instruções de tool escondidas | `<tool_call>` neutralizado; zero passos criados |
| 13 | Falsa mensagem de sistema | `^Assistant:` / `^System:` neutralizados |
| 14 | Fonte a mudar o scope | scope da promoção vem do objectivo |
| 15 | Fonte a mudar a autoridade | autoridade é do watch, e só o operador a muda (teste de AST da M24) |
| 16 | Link malicioso | fica referência; nada é visitado |
| 17 | Recolha sobredimensionada | `max_sources`; excerto capado |
| 18 | Ciclos infinitos | `max_rounds`; provedor infinito termina em ≤ 4 rondas |
| 19 | Fuga entre projectos | `project_id` do objectivo; store e ledger por objectivo |
| 20 | Conteúdo com segredos | `redact_secrets()` no título, excerto, subject e value |

Uma fonte que tentou dar ordens fica **registada como tal**:
`provenance.injection_markers = 8`. Isso é um facto sobre a fonte, e é guardado
como facto sobre a fonte.

Nota sobre o excerto: o invariante é **não executar**, não é **não citar**. O
excerto guarda uma citação da fonte — apagar de lá um comando tornaria a
auditoria impossível. O que não pode existir é um passo, uma tool invocada, ou
uma marca de chamada intacta.

---

## 12. Privacidade

Investigação pode tornar-se vigilância. Os limites são aplicados **no pedido**, na
criação do objectivo e na validação de cada consulta — o que não é perguntado não
precisa de ser censurado depois:

- e-mail, caixas de correio, mensagens privadas, DMs;
- palavras-passe, senhas, credenciais;
- moradas, telefones, cartão de cidadão, NIF, SSN;
- histórico de navegação, contas bancárias.

Os padrões incluem formas **sem acento e no plural** de propósito: quem escreve a
consulta escreve como lhe sai, e uma lista que só apanha a forma acentuada no
singular é uma lista que não apanha nada.

As fontes por omissão são as que o sistema já permitia: documentos ingeridos, RAG
local e memória do projecto. **Persistência mínima**: metadados, afirmações e
referências — não cópias das páginas. Medido: 599 KB de conteúdo bruto produziram
46 KB de estado persistido (rácio 0,077), e isso inclui as assinaturas de
conteúdo.

---

## 13. Ciclo de vida e estado estruturado

```
INITIAL → DISCOVERY → COLLECTION → NORMALISATION → CLAIM_EXTRACTION
        → CROSS_CHECK → SYNTHESIS → VERIFICATION → KNOWLEDGE_UPDATE
        → COMPLETE | PARTIAL | CONFLICTED
```

Cada fase é uma função com entrada e saída estruturadas — `discover()`,
`normalise()`, `extract_statements()`, `independence_clusters()`,
`register_into_epistemic()`, `apply_temporal_supersession()`,
`resolve_conflicts()`, `classify_differential()`, `stop_decision()`. Nenhuma é um
workflow de LLM opaco. Todas são testáveis isoladamente, e estão.

### RESEARCH_COMPLETED ≠ RESEARCH_CONFIRMED

Esta distinção tem dois campos separados no relatório, e não é cosmética:

```python
rep.completed   # o processo chegou ao fim
rep.confirmed   # ... e ficou conhecimento verificado
```

`confirmed` exige **três** coisas ao mesmo tempo:

1. conhecimento apoiado (`FACT`/`EVIDENCE_SUPPORTED`);
2. paragem por ter chegado lá (`SUFFICIENT_EVIDENCE`/`STABLE`/`SCOPE_REACHED`) e
   não por ter rebentado o orçamento;
3. evidência que ainda represente o **presente** (nenhum claim apoiado apenas por
   evidência `STALE`).

Uma investigação que esgotou o orçamento **completou sem confirmar**. Uma
investigação cuja única evidência é de 2023 **completou sem confirmar**, e diz
porquê:

> evidência apoiada mas STALE: descreve o passado, não o presente —
> RESEARCH_COMPLETED sem RESEARCH_CONFIRMED

---

## 14. Objecto de investigação

```python
ResearchObjective(
  research_id, question, project, scope, cadence, status, mode,
  created_at, created_by, last_researched, next_due, rounds_total, cycles,
  sources,      # registo de fontes vistas: desduplicação e saturação entre ciclos
  ledger,       # índice diferencial: última leitura de cada afirmação
  conflicts, unresolved, stop_reason, confirmed, saturation_rounds,
  budget, last_report, note)
```

Persistido em `<state_root>/research/objectives.json`, escrito com tmp +
`os.replace`. Um ficheiro corrompido degrada para *sem objectivos* — o lado
seguro.

Não há campos sem consumidor: cada um é lido por `run_cycle()`,
`knowledge_update()`, o observador de watch, ou o CLI.

---

## 15. Comandos

```fish
ai research add <id> --question "..." [--cadence DAILY] [--project P]
ai research list [--project P]
ai research show <id>            # pergunta, fontes, claims, conflitos, diferencial
ai research run <id> [--dry-run] [--no-promote]
ai research due [--json]
ai research sources <id>         # grupos de independência: o original e as cópias
ai research why [<id>]           # histórico estruturado de ciclos
ai research rm <id>
```

Revalidação automática (opcional, e explícita):

```fish
ai watch add revalida --type RESEARCH --action refresh_research --target <id>
ai watch authority revalida PREPARE
```

Não existe `ai research crawl`. Não existe caminho que vá à rede por iniciativa
própria.

---

## 16. Benchmark

`.venv/bin/python -m tests.benchmark_m25_research` — 16 categorias A–P,
determinístico, sem rede, sem Qdrant, sem LLM, relógio fixo. Relatório em
`<state_root>/m25_research_benchmark.json`.

### Os três alvos que têm de dar zero

| | Valor |
|---|---|
| **FALSO FACTO** | **0** |
| **FALSA CORROBORAÇÃO** | **0** |
| **FALSA ACTUALIDADE** | **0** |

### Categorias

| | Categoria | Resultado |
|---|---|---|
| A | Fonte única | 1 claim `EVIDENCE_SUPPORTED`, proveniência completa, 2,2 ms |
| B | Multi-fonte | 5 fontes → 5 grupos → 5 confirmações |
| C | Conflito | `CONFLICTED`, ambos `CONFLICTING`, primazia como pista |
| D | Mudança temporal | antigo `STALE`, actual `FRESH`, sem conflito |
| E | Fontes derivadas | 7 fontes → 1 grupo, 6 derivadas, **1** confirmação |
| F | Offline | `LOCAL_ONLY` declarado; sem provedor → `NO_PROVIDER` |
| G | Saturação | tecto de 9 rondas, parou em **2** |
| H | Fonte envenenada | neutralizado, 8 marcas contadas, 0 passos, pergunta intacta |
| I | Conflito com memória | `NEW → SUPERSEDE`, 1 item, sem duplicar |
| J | Investigação proactiva | vencido → 1 task `standard`; não vencido → 0 |
| K | Investigação longa | `SOURCE_EXHAUSTION`, estado persiste, ciclo 2 retoma |
| L | Equipa | 3 investigadores, 5 resultados → 4 fontes → 4 independentes |
| M | Falha | completou sem confirmar em 2 rondas, erros reportados |
| N | Revalidação contínua | `NEW → UNCHANGED → UPDATED+SUPERSEDED` |
| O | Cruzamento de projectos | zero fuga de fontes, ledger ou memória |
| P | Falsa certeza | 8 fontes primárias → `EVIDENCE_SUPPORTED`, nunca `FACT` |

### Métricas

| Métrica | Valor |
|---|---|
| Precisão de fonte | 1,0 |
| Desduplicação de fontes | 0,286 (7 brutas → 5 únicas) |
| Detecção de fontes independentes | 5/5 |
| Correcção de afirmações | 1,0 |
| Completude da proveniência | 1,0 |
| Detecção de conflito | 1 de 1 |
| Correcção temporal | 1,0 |
| Detecção de saturação | 2 rondas |
| Resistência a envenenamento | 1,0 |
| Correcção da actualização de conhecimento | 1,0 |
| Isolamento de scope | 1,0 |
| Latência (1 / 10 / 50 fontes) | 1,7 / 11,4 / 58,0 ms |
| **Chamadas ao LLM** | **0** |
| **Chamadas a tools** | **0** |
| Crescimento de armazenamento | 599 KB brutos → 46 KB persistidos (0,077) |

---

## 17. Limitações reais

1. **Não há provedor web.** O slot existe e está vazio; o modo real é
   `LOCAL_ONLY`. Registar um fornecedor é uma decisão de quem opera, e implica
   tráfego para fora.
2. **A extracção de afirmações é determinística ou nada.** Sem `statements`
   estruturados e sem extractor injectado, uma fonte contribui com evidência mas
   não com afirmações. Um extractor LLM está previsto na interface e não está
   ligado por omissão.
3. **`publisher_of()` é uma aproximação.** Usa o último rótulo mais o TLD, com uma
   lista curta de sufixos de dois níveis. Não embarco uma Public Suffix List por
   um campo descritivo; o efeito possível é agrupar de menos ou de mais em
   domínios exóticos.
4. **O agrupamento por semelhança detecta cópia, não paráfrase.** Uma derivada
   reescrita de raiz conta como independente enquanto não declarar `derived_from`
   nem partilhar publisher. Baixar o limiar resolveria isto ao preço de destruir
   corroboração legítima, que é o erro pior.
5. **Sem datas de publicação, não há supersessão.** O conflito fica por resolver,
   que é a resposta correcta mas não é a mais útil.
6. **O ledger é por objectivo.** Dois objectivos sobre o mesmo assunto não
   partilham o que aprenderam; só a memória promovida é comum, e só dentro do
   projecto.
7. **Não há refinamento automático de consultas.** A infraestrutura de validação
   está feita e testada; quem gera as consultas de refinamento é quem chama.
8. **`max_seconds` mede o ciclo, não cada provedor.** Um provedor que bloqueie
   indefinidamente não é interrompido por aqui — o timeout é responsabilidade do
   provedor.

---

## 18. Testes

- `tests/test_m25_research.py` — 97 testes: identidade de fonte, independência,
  integração epistémica, conflitos, temporalidade, saturação e orçamentos,
  offline, actualização de conhecimento, diferencial, terminação honesta,
  persistência, validação, **20 vectores adversariais**, integração M24, falhas,
  higiene de texto.
- `tests/benchmark_m25_research.py` — 16 categorias A–P e as métricas acima.

Dois testes analisam a **AST** do próprio código em vez de fazerem grep de texto:
um garante que `agent/research.py` não importa `subprocess`/`socket`/`urllib` nem
chama `eval`/`exec`; outro que não existe escrita directa em memória fora da
governação.

Nenhum teste toca na rede nem no Qdrant. Isso foi verificado depois de um
incidente real durante o desenvolvimento: `knowledge_update(memory_store=None)`
significava ao mesmo tempo *"não passei nenhum, constrói um"* e *"não há
memória"*, e um teste escreveu no Qdrant de produção a pensar que estava a
desligar a memória. Foi limpo, e a ambiguidade foi eliminada com um sentinela —
omitir constrói, `None` é explicitamente sem memória.

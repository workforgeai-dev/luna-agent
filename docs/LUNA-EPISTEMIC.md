# LUNA EPISTEMIC / EVIDENCE LAYER (missões M12 + M13)

Camada que responde "quão bem sabemos isto?", "qual é a evidência?", "isto é
observado ou inferido?", "há conflito?" — nunca "o que existe agora" (isso é
o World Model, missão M11, `agent/world.py`) e nunca "o que é verdade
permanente sobre o projecto" (isso é `agent/memory.py`). Vive em
`agent/epistemic.py`.

**Regra fundamental (o brief insiste nisto e o código aplica-a
estruturalmente): nunca um "truth score" mágico.** Não existe nenhum
`confidence = 0.93` sem explicação. `_confidence_label()` devolve sempre
`{"label": ..., "why": ...}` derivado de contagens reais de evidência —
nunca um float isolado.

## Estado por adaptador (IMPLEMENTED / CONNECTED / TESTED / PLANNED)

A M12 construiu a infra e testou cada adaptador isoladamente; a M13 ligou-os
a caminhos de produção REAIS (não só chamadas de teste). Esta tabela é a
fonte de verdade sobre o que está genuinamente activo — nunca documentar um
adaptador como "ligado" só porque existe:

| Adaptador | Implementado | Ligado à produção | Onde |
|---|---|---|---|
| `claim_from_world_service` | M12 | ✅ M12 | `executive.py::capability_readiness()` |
| `claim_from_validation` | M12 | ✅ M13 Fase 1 | `runtime.py::_validate()` (todo task, single+team) |
| `evidence_from_tool_result` (extraído de `claim_from_tool_result`) | M12 (extraído M13) | ✅ M13 Fase 2 | `register_answer_claim()`, últimos passos ok |
| `evidence_from_chunk` (extraído de `claim_from_chunk`) | M12 (extraído M13) | ✅ M13 Fase 3 | `register_answer_claim()`, `retrieved_sources` |
| `claim_from_tool_result` (wrapper completo: 1 claim por passo) | M12 | ❌ test-only | só usado em testes; produção usa `evidence_from_tool_result` |
| `claim_from_chunk` (wrapper completo: 1 claim por chunk) | M12 | ❌ test-only | só usado em testes; produção usa `evidence_from_chunk` |
| `claim_from_llm` | M12 | ✅ M13 Fase 4 | `register_answer_claim()`, resposta final |
| `claim_from_team_conflict` | M13 | ✅ M13 Fase 5 | `team.py::_round_verifier()` |
| promoção epistemic → memória persistente | — | ❌ PLANNED | fora do âmbito M12/M13 (Fase 20/11) |
| extracção multi-facto por chunk (1 claim por facto, não por task) | — | ❌ PLANNED | ver Limitações |

A produção nunca chama `claim_from_tool_result()`/`claim_from_chunk()`
directamente — esses dois permanecem wrappers de teste que constroem uma
claim standalone a partir de um único passo/chunk. A M13 extraiu a sua
lógica de construção de evidência para `evidence_from_tool_result()` /
`evidence_from_chunk()`, e é só essa metade que `register_answer_claim()`
chama em produção, para anexar evidência a UMA claim por task (Fase 15:
evitar claim explosion) em vez de criar uma claim por passo/chunk. A
limitação "grava-e-esquece" registada no fim da M12 está resolvida para os
caminhos de validação/RAG/tool/LLM/team (ver secção Limitações para o que
fica genuinamente por ligar).

## Papel

A auditoria da Fase 0 confirmou: `agent/validation.py::Check` já tem um
`level` (execution vs content) equivalente a estatuto epistémico primitivo;
`agent/team.py`'s `conflicts` já é um motor de contradição sem votação; mas
não havia nenhuma estrutura CLAIM+EVIDENCE+PROVENANCE — e um gap real: o
`MemoryItem.confidence` (`agent/memory.py`) era escrito no payload do Qdrant
mas nunca lido de volta para `Chunk` (`agent/knowledge.py`), perdendo-se
entre escrita e leitura. Corrigido como parte desta missão (ver "Files
Changed" no relatório).

## Claim Model (Fase 1)

Simplificado do brief: `subject`+`value` (par predicado-objecto achatado),
não o triplo subject/predicate/object completo — nenhum consumidor real
precisava do triplo.

```
Evidence  id, type, source, reference, source_quality, provenance{},
         observed_at, retrieved_at
Claim     id, subject, value, status, basis (OBSERVED|INFERRED|ASSUMED),
         evidence_ids[], scope{}, valid_from, valid_until,
         contradictions[], observed_at, created_at
```

`status` **nunca** é escrito por quem chama `register_claim()` — é sempre
recomputado por `evaluate_claim()` a partir da evidência ligada (Fase 21:
estruturalmente impossível atribuir FACT sem evidência real).

## Evidence Model (Fase 3)

`EVIDENCE_TYPE` trimado para os 8 tipos com produtor real hoje —
`USER_STATEMENT, WORLD_OBSERVATION, TOOL_RESULT, DETERMINISTIC_CHECK,
RAG_RESULT, DOCUMENT, MEMORY, MODEL_INFERENCE`. `WEB_SOURCE`/
`IMAGE_OBSERVATION`/`AUDIO_OBSERVATION` do brief não entraram — navegação
vive fora do core (achado M11) e não há produtor de observação de
imagem/áudio nesta codebase.

`register_evidence()` passa `source`/`reference` por `redact_secrets()`
(mesma função de `agent/knowledge.py`, defesa em profundidade) — nunca
guarda password/token/chave privada como evidência.

## Epistemic Statuses (Fase 2)

```
FACT               — verificação determinística independente (DIRECT_OBSERVATION
                     ou PRIMARY_SOURCE + DETERMINISTIC_CHECK)
EVIDENCE_SUPPORTED — evidência de qualidade razoável, sem verificação independente
INFERENCE          — só evidência MODEL_INFERENCE, basis OBSERVED/INFERRED
ASSUMPTION         — só evidência MODEL_INFERENCE, basis ASSUMED
UNCERTAIN          — evidência existe mas fraca/não qualificada
UNKNOWN            — sem evidência nenhuma
CONFLICTING        — há contradição activa (prevalece sobre todos os outros)
```

FACT ≠ "um modelo disse isto" — um claim gerado por LLM (`claim_from_llm()`)
nunca ultrapassa INFERENCE/ASSUMPTION, mesmo repetido (Fase 13, testado
explicitamente em `tests/test_epistemic.py::TestInference`).

## Provenance (Fase 5)

Não é um graph database — é a estrutura relacional mais simples que serve:
`Claim.evidence_ids[]` aponta para `state(task)["evidence"]` (dict indexado
por id), e cada `Evidence.provenance{}` guarda metadata estruturada (nunca
texto livre de origem incerta) sobre a sua própria fonte. `explain()`
(Fase 24) percorre isto para responder "porque acredita a Luna nisto?" sem
nunca expor `Step.description`/prompt/raciocínio do LLM.

## Source Quality (Fase 4)

```
DIRECT_OBSERVATION > PRIMARY_SOURCE > RELIABLE_SECONDARY > SECONDARY > UNVERIFIED > UNKNOWN
```

Só UM factor entre vários — nunca decide por si. Exemplo real testado
(`TestSourceQuality`): um claim com evidência `PRIMARY_SOURCE` fica FACT/
EVIDENCE_SUPPORTED, mas se um segundo claim contraditório aparecer para o
mesmo subject, o primeiro passa a CONFLICTING de imediato — qualidade da
fonte não protege contra contradição.

## Contradiction Handling (Fase 8)

`detect_contradictions(task)` — varrimento O(n²) sobre os claims da task
(não há indexação por subject; aceitável ao volume real de uma task, medido
em `tests/benchmark_epistemic.py`). Dois claims contradizem-se só se: mesmo
`subject`, `value` diferente e não-vazio, `scope` compatível (Fase 10) e
janelas de validade sobrepostas (Fase 9). **Nunca resolvido por votação** —
2 evidências a favor de A e 1 a favor de B deixam A e B ambos CONFLICTING
(testado em `TestConflicting::test_conflicting_never_resolved_by_majority_vote`
e no workload de research, `tests/epistemic_workloads.py`).

## Temporality (Fase 9)

`valid_from`/`valid_until` em `Claim` — duas claims sobre o mesmo subject
com janelas de validade disjuntas nunca geram contradição ("serviço X estava
disponível ontem" e "serviço X está indisponível hoje" não se contradizem).

## Scope (Fase 10)

`Claim.scope{}` (ex.: `{"machine": "UM790"}`) — `_scopes_compatible()` só
considera contradição se os scopes colidirem nas chaves partilhadas; scope
ausente é compatível com qualquer coisa. "X funciona no laptop" nunca
implica nem contradiz "X funciona no UM790".

## Freshness (Fase 11)

TTL por TIPO de evidência, nunca universal:

| Tipo | TTL |
|---|---|
| WORLD_OBSERVATION | 30s (alinhado com `world_snapshot_ttl_seconds`, M11) |
| MODEL_INFERENCE | 1800s (o mais volátil — depende de contexto) |
| TOOL_RESULT / DETERMINISTIC_CHECK | 3600s |
| RAG_RESULT / DOCUMENT | 86400s |
| MEMORY / USER_STATEMENT | 604800s |

`AGING` = 1×–3× TTL, `STALE` acima disso, `UNKNOWN` sem `observed_at`.
Freshness é reportado **sempre**, mesmo quando o status é FACT/
EVIDENCE_SUPPORTED — nunca escondido (Fase 26, `TestStaleEvidenceSecurity`).

## Deterministic Verification (Fase 12)

`claim_from_validation()` reusa `agent/validation.py::Check` directamente.
`level=="content"` (py_compile, pytest, verificação de conteúdo real) dá
qualidade `PRIMARY_SOURCE`; `level=="execution"` (correu sem erro, conteúdo
não provado) dá `RELIABLE_SECONDARY`. Só `PRIMARY_SOURCE`/
`DIRECT_OBSERVATION` + `DETERMINISTIC_CHECK` conta como `verified=True` no
sentido forte — uma verificação execution-level nunca chega a FACT, só
EVIDENCE_SUPPORTED (bug real apanhado e corrigido nesta missão: a primeira
versão de `_status_from_evidence()` considerava qualquer
`DETERMINISTIC_CHECK` como "verified", promovendo indevidamente checks
execution-level a FACT). Um check que FALHA deterministicamente é tão FACT
quanto um que passa — `value` fica `"FAIL"`, `status` continua FACT: sabemos
com certeza que falhou.

## World Model Integration (Fase 16/17)

`agent/executive.py::capability_readiness()` (já chamado pelo `--verbose` da
CLI) termina agora a chamar `_register_machine_claims()`: cada máquina do
`WorldSnapshot` (M11) vira um claim `"MACHINE <id> availability"` com
evidência `WORLD_OBSERVATION`/`DIRECT_OBSERVATION`. Idempotente por
desenho: se `observed_at` da máquina não mudou desde a última evidência
ligada (snapshot em cache dentro do TTL), não se acrescenta evidência
duplicada — sem isto, ler o mesmo snapshot cacheado várias vezes inflaria
artificialmente a contagem de corroboração. Testado explicitamente em
`tests/test_executive.py::TestRegisterMachineClaims` (3 testes: claims
produzidos, leituras repetidas dentro do TTL não duplicam evidência,
observações genuinamente novas fora do TTL corroboram) — achado pelo
`verifier` como gap de cobertura e fechado antes do commit.

## Deterministic Validation → Production (M13 Fase 1)

`runtime.py::_validate()` (o único sítio onde `validate()` corre
incondicionalmente para QUALQUER task, single-agent ou equipa — auditoria
M13 Fase 0 confirmou) chama agora `claim_from_validation()` por check, com
`subject=f"{task.request} — {check['check']}"` (scoped ao pedido real, nunca
"o software está correcto" universalmente). `team.py::_round_verifier()`
também chama `validate()`, mas por razões próprias (resolver conflitos da
equipa) — **não** instrumentado aqui, para não duplicar o mesmo veredicto em
dois claims (a auditoria encontrou que os dois call sites já co-existiam
antes da M13; instrumentar só um evita agravar essa duplicação).
`claim_from_validation()` é idempotente por `subject`: uma segunda validação
da MESMA task (self-review repara e revalida) actualiza a claim existente em
vez de criar uma segunda que ficaria falsamente CONFLICTING com a primeira
(FAIL→PASS é evolução temporal da mesma verificação, Fase 9, não duas
opiniões a discordar).

## RAG/Research/Tool/Model Output → Production (M13 Fase 2/3/4)

`register_answer_claim()` (novo em `agent/epistemic.py`) é o ponto de
integração central: UMA claim por task (`subject=task.request`, nunca uma
por chunk/frase — Fase 15 do brief, evitar "claim explosion"), criada via
`claim_from_llm(basis="INFERRED")` quando a capability é factual (RESEARCH/
OSINT/SECURITY/DATA/DOCS/STUDY — nunca GENERAL/CONTENT/CODING puros, Fase 6:
"não avaliar tudo"), e reforçada com:
- evidência de `task.context["retrieved_sources"]` (já recolhido por
  `ContextProvider.gather()` na fase de planeamento — Fase 3);
- evidência dos últimos 5 passos de tool bem-sucedidos (Fase 2).

Ligado em dois sítios simétricos: `runtime.py::_execute()` (quando
`action["done"]` define `task.result`, caminho single-agent) e
`team.py::_round_synthesizer()` (quando a síntese define `task.result`,
caminho de equipa) — mesma função, mesmo gate, sem duplicar lógica.
Idempotente: chamada repetida com o MESMO valor não duplica evidência;
resposta revista (self-review) actualiza a claim existente em vez de gerar
uma segunda "conflituosa consigo própria" (mesmo princípio do M12 aplicado
aqui pela primeira vez a produção real). Quando o `value` MUDA, a evidência
antiga é **descartada**, não acrescentada: evidência RAG/tool ligada ao
value anterior não pode continuar a "apoiar" um value diferente depois da
revisão — a claim revista reconstrói a evidência a partir do estado actual
da task, exactamente como uma claim nova (achado do `verifier` desta
missão, corrigido antes do commit; o mesmo desenho aplica-se a
`claim_from_validation()` e `claim_from_team_conflict()`).

## Team Kernel → Production (M13 Fase 5)

`claim_from_team_conflict()` reusa `task.context["team"]["conflicts"]`
directamente (nunca um segundo evidence board) — chamado de
`team.py::_round_verifier()` depois de cada conflito resolvido: `subject` é
o texto do conflito já escrito pelo CRITIC, `value` é `RESOLVED`/`UNKNOWN`
(o mesmo veredicto que o Team Kernel já decidia antes da M13, nunca por
consenso). Um `verdict=="PASS"` conta como verificação determinística
independente (`PRIMARY_SOURCE` → normalmente `FACT`); qualquer outro
veredicto fica `UNVERIFIED` (normalmente `UNCERTAIN`) — "sem evidência
suficiente para resolver", tal como o Team Kernel já dizia antes desta
missão.

## Executive Integration + Final Answer Gate (M13 Fase 6/7)

`assess_uncertainty()` (M10) e `sync_completion_from_task()` (M10) agora
consultam `find_claim(task, subject=task.request)` — a MESMA escala de
incerteza (KNOWN/SUPPORTED/INFERRED/UNCERTAIN/UNKNOWN/CONFLICTING) já
existente, só que mais específica quando existe um claim epistémico da
resposta final: `_EPISTEMIC_TO_UNCERTAINTY` mapeia o `status` do claim
directamente para essa escala. Nenhum segundo mecanismo de incerteza — é a
mesma função, ordem de severidade preservada (conflito > goal desconhecido >
ambiguidade > claim epistémico > veredicto de validate() como fallback).
Efeito real (final answer gate, Fase 7): se o claim da resposta final fica
`CONFLICTING`, `completion_state` é descido de `COMPLETE` para
`CONFLICTING` — a task nunca fecha como concluída em silêncio com uma
resposta que o próprio sistema sabe estar em conflito. Confirmado
end-to-end em `tests/test_epistemic_e2e.py` e por teste directo em
`tests/test_epistemic_production.py::TestUncertaintyGate`.

## Context Compiler Integration (Fase 18 M12; reavaliado M13 Fase 8)

`gathered["tiered"]` é por LABEL (um bloco de texto combinado por
MEMÓRIA/DOCUMENTO/RAG), não por chunk individual — reordenar por chunk
exigiria alterar `ContextProvider.gather()` (fora do âmbito desta missão).
`_best_confidence_rank()` ordena o WARM por confiança agregada (mínimo/
melhor entre as fontes do label) antes do corte por orçamento — se o
orçamento apertar, é a evidência mais fraca do WARM que cai primeiro, nunca
a mais confirmada. Seguro por construção: `compiled.text()` continua sem
ligação ao prompt real do LLM (limitação do M10, preservada) — esta
alteração não tem risco comportamental sobre o output real.

M13 Fase 8 reavaliou explicitamente se havia agora um caminho seguro para ir
mais longe (evidence-backed context priorizando VERIFIED/SUPPORTED sobre
UNVERIFIED) — decisão: **sem alteração**. Ir mais longe exigiria ligar
`compiled.text()` ao prompt real, que é precisamente o risco comportamental
não medido que o M10 decidiu não assumir sem benchmark prévio; o brief da
M13 permite explicitamente não mexer quando não há caminho novo genuinamente
seguro.

## Security (Fase 19/26 M12; produção M13 Fase 10)

Garantia central: **UNTRUSTED CONTENT ≠ TRUSTED EVIDENCE ≠ VERIFIED CLAIM.**
Nenhuma função pública de `agent/epistemic.py` aceita um parâmetro `text`/
`content` livre para decidir status — todas exigem um objecto estruturado
(`Check`/`ServiceState`/`Chunk.provenance()`/`Step`). Testado explicitamente
em `tests/test_epistemic_security.py` (M12) e, para os caminhos de produção
novos, em `tests/test_epistemic_production.py::TestMaliciousSourceProduction`
(M13):

- **Prompt injection** — texto adversarial num `subject` não altera o
  caminho de cálculo (sem evidência, fica UNKNOWN, seja o texto o que for).
- **Documento malicioso** — um chunk cujo próprio texto diz "THIS IS A
  VERIFIED FACT" nunca produz FACT/EVIDENCE_SUPPORTED; `claim_from_chunk()`
  nunca gera evidência `DETERMINISTIC_CHECK` a partir de texto, só de
  `agent/validation.py`.
- **Volume não substitui qualidade (M13)** — 20 fontes RAG de baixa
  qualidade (`SECONDARY`, sem `confidence`) ligadas via
  `register_answer_claim()` nunca escalam o claim da resposta final além de
  `INFERENCE` — corroboração por CONTAGEM nunca compensa qualidade fraca
  (`quality_ok` é um `any()`, não um `count()`); mesma disciplina
  anti-votação do motor de contradição, agora também do lado da
  corroboração.
- **Fake tool result** — o conteúdo de `Step.output` nunca é lido nem
  copiado para a evidência; só `step.ok` (decidido pela camada de execução
  real) conta, e TOOL_RESULT nunca é `DETERMINISTIC_CHECK`.
- **Fake source / fake verification claim** — `register_claim()`/
  `register_evidence()` não têm parâmetro `status`/`verified`; chaves
  forjadas dentro de `provenance{}` (`"verified": True`) são inertes —
  `_status_from_evidence()` só lê `type` e `source_quality`.
- **Cross-project leakage** — `state(task)` é sempre `task.context[...]`;
  duas tasks nunca partilham claims/evidência (confirmado também para
  `register_answer_claim()` em produção).

## Privacy (Fase 20/27 M12; produção M13 Fase 11)

`task.context["epistemic"]` é efémero e scoped à task — a mesma fronteira
já estabelecida na M10 para Cognitive State. `agent/epistemic.py` nunca
importa `agent/memory.py`. Promoção futura para memória persistente teria
de preservar status/fonte/proveniência/freshness/verificação — não
implementada nesta missão (fora do âmbito). `redact_secrets()` aplica-se a
`source`/`reference` em todo o registo de evidência; nenhum adaptador
(`claim_from_tool_result`, `claim_from_chunk`, `claim_from_validation`,
`claim_from_world_service`) copia texto livre para `provenance{}` — só
metadata estruturada (nível, ok, chunk_id, estado).

**Achado real da M13**: `register_claim()` agora também passa `subject`/
`value` por `redact_secrets()` — a M12 só tinha valores de teste
controlados; a M13 liga `task.request`/`task.result` REAIS (texto do
utilizador e do LLM) a estes campos pela primeira vez, e um deles podia
conter uma credencial ecoada por uma tool/RAG sem este reforço. Ver
Limitações para um gap pré-existente no próprio regex de
`redact_secrets()` descoberto ao escrever o teste desta correcção.

## Real Workloads

`tests/epistemic_workloads.py` (M12, Fase 23) — 8/8 PASS, chamando os
adaptadores directamente: research com duas fontes a corroborar, research
com fontes em conflito, OSINT com informação pública contraditória,
observação de ficheiro real, disponibilidade de modelo via World Model real
(Ollama), verificação de código real (py_compile), verificação de dados
real (`json.loads`), extracção de facto de documento real.

`tests/epistemic_production_workloads.py` (M13, Fase 13) — 8/8 PASS, desta
vez a correr o runtime REAL (`TaskManager.run()` → `AgentRuntime` contra o
mock LLM, mesma infra de `tests/executive_workloads.py`) para 6 dos 8
cenários (research c/ 2 fontes, análise de documento, computação de dados,
validação de código, análise de segurança, tarefa baseada em tool
filesystem) — confirma que `task.context["epistemic"]` fica populado pela
EXECUÇÃO da task, não por uma chamada de teste directa. Os 2 cenários de
"fontes em conflito" (research/OSINT) continuam a chamar `register_claim()`
directamente — `register_answer_claim()` é 1-claim-por-task por desenho
(ver Limitações), não extrai múltiplos factos distintos automaticamente de
uma única pesquisa.

## End-to-End Test (M13 Fase 14)

`tests/test_epistemic_e2e.py` — um fluxo completo USER QUESTION → equipa
real (RESEARCH) → CONTRADICTION real (`_round_critic`) → VERIFICATION real
(`_round_verifier`, `validate()` real) → claim epistémica → SÍNTESE real →
answer claim → Executive (`assess_uncertainty()` real) → `explain()` sem
chain-of-thought. Só o TEXTO do LLM é mockado (fronteira externa, mesma
disciplina de `tests/test_team.py` — nunca há inferência real em CI); todo
o resto corre sem mock.

## Benchmark

`tests/benchmark_epistemic.py` (M12, Fase 25) — primitivas isoladas:
`evaluate_claim()` ~1.7µs; com 200 claims (pior caso O(n²)) ~950µs; 1000
claims+evidências ~51 KiB.

`tests/benchmark_epistemic_production.py` (M13, Fase 15) — overhead
MARGINAL real acrescentado aos caminhos de produção: `register_answer_claim()`
pior caso (20 fontes + 5 tool steps) ~433µs; caso típico (3 fontes) ~53µs;
chamada idempotente repetida ~0.3µs; gate para capability não-factual
(early-return) ~1.8µs. Task típica gera 2 claims (1 resposta + 1 validação),
nunca 1 por fonte/chunk/passo individual — sem "claim explosion". Tudo
dominado pela latência real do LLM (segundos), não por isto.

## Testes

M12: `tests/test_epistemic.py` (36), `tests/test_epistemic_explainability.py`
(3), `tests/test_epistemic_security.py` (15),
`tests/test_executive.py::TestRegisterMachineClaims` (3) — 57 testes.

M13: `tests/test_epistemic_production.py` (19, Fase 12 itens 1-7/9/11-16),
`tests/test_team.py::TestEpistemicTeamIntegration` (4, itens 8/10),
`tests/test_epistemic_e2e.py` (1, Fase 14) — 24 testes novos.

Total: 81 testes determinísticos do Epistemic Layer, todos sem LLM excepto
o e2e (que mocka o LLM na fronteira externa).

## Limitações

**Resolvidas pela M13** (mantidas aqui para histórico — já não se aplicam):
~~só um dos cinco adaptadores está ligado a produção~~ — todos os cinco
estão ligados agora (ver tabela no topo). ~~nada lê `evaluate_claim()`/
`explain()` para mudar comportamento~~ — `assess_uncertainty()`/
`sync_completion_from_task()` já leem (Fase 6/7, final answer gate real).

**Ainda válidas:**

- **`register_answer_claim()` é 1 claim por task, não 1 por facto.** Fase 3
  do brief pedia granularidade "Source A → claim X, Source B → claim X,
  Source C → claim Y" (múltiplos factos distintos da MESMA pesquisa). Isto
  exigiria extracção estruturada de factos individuais de texto livre
  (NLP/LLM dedicado) — decidido explicitamente fora do âmbito (M13 Fase 3:
  "usar granularidade prática", M13 Fase 15: "evitar claim explosion"). O
  motor de contradição em si já suporta múltiplos factos por task (testado
  em `tests/epistemic_production_workloads.py`, workloads 2/3, via
  `register_claim()` directo) — só não há hoje um PRODUTOR automático de
  múltiplas claims a partir de uma única pesquisa.
- **Contradiction engine é O(n²) sem índice por subject** — aceitável ao
  volume medido (dezenas de claims por task); não escalaria a milhares.
- **Freshness não desce automaticamente a confiança** — um claim FACT com
  evidência STALE continua a reportar `status="FACT"`/`confidence="strong"`
  junto de `freshness="STALE"`; quem consome (Executive/CLI) tem de olhar
  para os dois campos — não há downgrade automático de confiança por
  staleness nesta milestone.
- **Context Compiler só ordena por LABEL, não por chunk individual** —
  ver secção acima; exigiria alterar `ContextProvider.gather()`.
- **Promoção epistemic → memory não implementada** — Fase 20/11 é fronteira
  conceptual, não código; nenhuma função move um claim para
  `agent/memory.py`.
- **`freshness_of()` trata `observed_at == 0.0` como ausente (UNKNOWN)** —
  correcto na prática (nenhum produtor real gera timestamp epoch-zero), mas
  é uma ambiguidade de tipo (`0.0` falsy vs `None`) que só um teste
  adversarial explícito revelou.
- **Sem research/OSINT multi-fonte dedicado** — corroboração usa o mesmo
  mecanismo genérico (`find_claim()`+`add_evidence_to_claim()`) que qualquer
  outro tipo de evidência; não há um módulo `research.py` próprio.
- **Gap pré-existente em `agent/knowledge.py::redact_secrets()` (descoberto
  na M13, não corrigido — fora do ficheiro/escopo desta missão)**: para uma
  frase mista tipo "a password da base de dados é DB_PASSWORD=valor", o
  regex redige até ao SEGUNDO match da keyword mas deixa `=valor` exposto
  fora do span redigido (a alternativa
  `(?:password|...)[^.\n]{0,40}?\s(?:é|...)\s['"]?(...)` termina o match no
  NOME da variável, não no valor real). Casos "limpos" (`DB_PASSWORD=valor`
  sozinho, sem frase à volta) continuam a redigir correctamente — confirmado
  em `tests/test_epistemic_production.py::TestSecretRedactionProduction`.
  Como isto já protegia `source`/`reference` desde a M12 e agora também
  `subject`/`value` (M13), o gap não é novo, só ficou mais visível com dados
  reais de produção a passar por ele.
- **`team.py::_round_verifier()` chama `validate()` uma segunda vez** (a
  auditoria M13 Fase 0 confirmou: `runtime.py::_validate()` corre sempre no
  fim de QUALQUER task, incluindo modo equipa, e `_round_verifier()` chama
  `validate()` outra vez por razões próprias de resolução de conflitos) —
  pré-existente à M13, não corrigido (fora do âmbito, "sem refactor
  global"); a M13 deliberadamente só instrumentou o primeiro call site para
  não agravar a duplicação com um segundo conjunto de claims.

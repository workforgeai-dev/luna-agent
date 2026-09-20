# LUNA EPISTEMIC / EVIDENCE LAYER (missão M12)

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

## Executive Integration (Fase 17)

O Executive consegue perguntar "sei isto? quão bem? há conflito? está
stale?" via `find_claim()`/`explain()`/`evaluate_claim()` — sempre lógica
determinística sobre `task.context["epistemic"]`, nunca uma chamada extra ao
LLM só para consultar o que já se sabe.

## Context Compiler Integration (Fase 18)

`gathered["tiered"]` é por LABEL (um bloco de texto combinado por
MEMÓRIA/DOCUMENTO/RAG), não por chunk individual — reordenar por chunk
exigiria alterar `ContextProvider.gather()` (fora do âmbito desta missão).
`_best_confidence_rank()` ordena o WARM por confiança agregada (mínimo/
melhor entre as fontes do label) antes do corte por orçamento — se o
orçamento apertar, é a evidência mais fraca do WARM que cai primeiro, nunca
a mais confirmada. Seguro por construção: `compiled.text()` continua sem
ligação ao prompt real do LLM (limitação do M10, preservada) — esta
alteração não tem risco comportamental sobre o output real.

## Security (Fase 19/26)

Garantia central: **UNTRUSTED CONTENT ≠ TRUSTED EVIDENCE ≠ VERIFIED CLAIM.**
Nenhuma função pública de `agent/epistemic.py` aceita um parâmetro `text`/
`content` livre para decidir status — todas exigem um objecto estruturado
(`Check`/`ServiceState`/`Chunk.provenance()`/`Step`). Testado explicitamente
em `tests/test_epistemic_security.py`:

- **Prompt injection** — texto adversarial num `subject` não altera o
  caminho de cálculo (sem evidência, fica UNKNOWN, seja o texto o que for).
- **Documento malicioso** — um chunk cujo próprio texto diz "THIS IS A
  VERIFIED FACT" nunca produz FACT/EVIDENCE_SUPPORTED; `claim_from_chunk()`
  nunca gera evidência `DETERMINISTIC_CHECK` a partir de texto, só de
  `agent/validation.py`.
- **Fake tool result** — o conteúdo de `Step.output` nunca é lido nem
  copiado para a evidência; só `step.ok` (decidido pela camada de execução
  real) conta, e TOOL_RESULT nunca é `DETERMINISTIC_CHECK`.
- **Fake source / fake verification claim** — `register_claim()`/
  `register_evidence()` não têm parâmetro `status`/`verified`; chaves
  forjadas dentro de `provenance{}` (`"verified": True`) são inertes —
  `_status_from_evidence()` só lê `type` e `source_quality`.
- **Cross-project leakage** — `state(task)` é sempre `task.context[...]`;
  duas tasks nunca partilham claims/evidência.

## Privacy (Fase 20/27)

`task.context["epistemic"]` é efémero e scoped à task — a mesma fronteira
já estabelecida na M10 para Cognitive State. `agent/epistemic.py` nunca
importa `agent/memory.py`. Promoção futura para memória persistente teria
de preservar status/fonte/proveniência/freshness/verificação — não
implementada nesta missão (fora do âmbito). `redact_secrets()` aplica-se a
`source`/`reference` em todo o registo de evidência; nenhum adaptador
(`claim_from_tool_result`, `claim_from_chunk`, `claim_from_validation`,
`claim_from_world_service`) copia texto livre para `provenance{}` — só
metadata estruturada (nível, ok, chunk_id, estado).

## Real Workloads (Fase 23)

`tests/epistemic_workloads.py` — 8/8 PASS: research com duas fontes a
corroborar, research com fontes em conflito, OSINT com informação pública
contraditória, observação de ficheiro real, disponibilidade de modelo via
World Model real (Ollama), verificação de código real (py_compile sobre
ficheiro válido e inválido), verificação de dados real (`json.loads`),
extracção de facto de documento real.

## Benchmark (Fase 25)

`tests/benchmark_epistemic.py` — tudo Python puro, sem LLM: `evaluate_claim()`
isolado ~1.7µs; com 200 claims na mesma task (pior caso, `detect_contradictions()`
O(n²) incluído) ~950µs; 1000 claims+evidências ocupam ~51 KiB em memória
efémera. Sem gargalo real ao volume esperado por task (dezenas de claims).

## Testes

`tests/test_epistemic.py` (36 testes, os 20 itens da Fase 22 + adversarial),
`tests/test_epistemic_explainability.py` (3 testes, Fase 24),
`tests/test_epistemic_security.py` (15 testes, Fase 26/27),
`tests/test_executive.py::TestRegisterMachineClaims` (3 testes, integração
World Model + guarda de idempotência) — 57 testes novos no total.

## Limitações

- **Só um dos cinco adaptadores está ligado a um caminho de produção real
  hoje.** `claim_from_world_service()` é chamado por
  `_register_machine_claims()` (via `capability_readiness()`, real).
  `claim_from_chunk()`, `claim_from_llm()`, `claim_from_validation()` e
  `claim_from_tool_result()` estão implementados, testados (unitários +
  workloads reais) e correctos, mas **nenhum ainda é chamado por
  `agent/knowledge.py`, `agent/team.py` ou o loop de execução real** — não
  há hoje nenhum ponto do código de produção que gere evidência epistémica a
  partir de uma pesquisa RAG, uma resposta do LLM, uma verificação de
  `validation.py`, ou um resultado de tool. Achado explicitamente pelo
  `verifier` antes do commit: a camada existe e está correcta, mas ainda é
  "grava-e-esquece" — nada no planeamento/routing/execução lê
  `evaluate_claim()`/`explain()` para mudar comportamento com base em
  CONFLICTING/STALE. Ligar os restantes quatro adaptadores exigiria tocar em
  `knowledge.py`/`team.py`/no loop ReAct, fora do âmbito desta missão (que
  pediu "integração segura apenas" nas Fases 15-18).
- **Contradiction engine é O(n²) sem índice por subject** — aceitável ao
  volume medido (dezenas de claims por task); não escalaria a milhares.
- **Freshness não desce automaticamente a confiança** — um claim FACT com
  evidência STALE continua a reportar `status="FACT"`/`confidence="strong"`
  junto de `freshness="STALE"`; quem consome (Executive/CLI) tem de olhar
  para os dois campos — não há downgrade automático de confiança por
  staleness nesta milestone.
- **Context Compiler só ordena por LABEL, não por chunk individual** —
  ver secção acima; exigiria alterar `ContextProvider.gather()`.
- **Promoção epistemic → memory não implementada** — Fase 20 é fronteira
  conceptual, não código; nenhuma função move um claim para
  `agent/memory.py`.
- **`freshness_of()` trata `observed_at == 0.0` como ausente (UNKNOWN)** —
  correcto na prática (nenhum produtor real gera timestamp epoch-zero), mas
  é uma ambiguidade de tipo (`0.0` falsy vs `None`) que só um teste
  adversarial explícito revelou.
- **Sem research/OSINT multi-fonte dedicado** — corroboração usa o mesmo
  mecanismo genérico (`find_claim()`+`add_evidence_to_claim()`) que qualquer
  outro tipo de evidência; não há um módulo `research.py` próprio (não
  existia antes desta missão nem foi pedido).

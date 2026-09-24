# Auditoria: verificação de resultados NÃO-ARTEFACTO (LUNA)

Data: 2026-09-24. Âmbito: auditoria/reprodução, **sem alteração de código de produção**.
Todas as afirmações estão classificadas no fim (§21) como FACTO CONFIRMADO, INFERÊNCIA
ou NÃO DEMONSTRADO. Reproduções pelo caminho real (subprocesso CLI via
`experiments/agentic-audit-2/harness.py`), estado persistido em `state/tasks/<id>.json` e
`state/logs/<id>.jsonl`.

---

## 1. Sumário executivo

O LUNA falha a **provar** respostas não-artefacto por **duas razões distintas com a mesma
raiz**, e o defeito **não está no verificador**. O núcleo de verificação
(`verification.verify_goal`/`verify_criterion`) classifica correctamente os 12 casos
adversariais quando lhe chega evidência com a origem certa (§13). O que falha é **a
montante**: a observação que suporta a resposta não-artefacto (o valor lido de um ficheiro,
o valor recuperado da memória) **nunca é registada como evidência ligada a um critério**.

- **ctr-port** (INCOMPLETE): o pedido contém "porta" → `establish_goal` gera um critério
  **declarado** `world:` (estado do mundo) que exige uma observação WORLD_STATE ao vivo. A
  task lê ficheiros de configuração (não há serviço a correr), essas leituras nunca viram
  evidência `world:`, o critério declarado fica sem prova → gate bloqueia → INCOMPLETE.
  Defeito: **sobre-estrito** (exige prova impossível para uma pergunta sobre ficheiros).
- **mem-recall** (COMPLETED): o pedido é uma pergunta sem entregável → `establish_goal` **não
  gera critério declarado nenhum** → `gate_completion` devolve `None` → COMPLETED pelo
  caminho pré-M29. Passou por **ausência de critério**, não por a memória recuperada ter sido
  verificada. Defeito: **sub-estrito** (uma resposta errada teria passado igual).

Não são o mesmo problema. São dois sintomas assimétricos da mesma lacuna arquitectural: **não
existe um "critério de resposta verificável" para resultados de classe C/D/E, nem um canal que
ligue a observação de suporte a esse critério.** Existe apenas para estado-do-mundo (`world:`,
M34.1) e para capabilities factuais (`claim:` via `register_answer_claim`).

Recomendação: **PATCH JUSTIFICADO**, estreito, com D1 e D2 tratados separadamente (§18). M36.2
**não** bloqueia a solução — só bloqueia a solução preguiçosa (§14).

---

## 2. Estado actual (o que existe hoje)

Pipeline de conclusão: `establish_goal` (critérios) → executor → `validate` (checks
determinísticos) → `gather_evidence` → `verify_goal` (por critério) → `gate_completion` →
`_estado_terminal` (runtime.py, decide COMPLETED/INCOMPLETE/FAILED).

Representações de resultado que HOJE têm via de prova não-artefacto:
- **Estado do mundo** (`world:` / WORLD_STATE, M34.1): serviço, porta, "a correr", disponível.
  Critério gerado em `executive.py:1149-1159` quando `"world:" in direct_evidence(request)`.
  Verificado contra evidência `WORLD_STATE` (observação real).
- **Resposta factual** (`claim:` via `epistemic.register_answer_claim`): liga RAG/memória/output
  do modelo a UMA claim por task, mas **só** para `_FACTUAL_CAPABILITIES` =
  {RESEARCH, OSINT, SECURITY, DATA, DOCS, STUDY} (`epistemic.py:442,466`). A claim atinge no
  máximo `EVIDENCE_SUPPORTED`, nunca FACT sem check determinístico.
- **Polaridade negativa** (M34.1): "documenta a falha" → critério negativo.

O que NÃO tem via de prova: uma resposta a uma pergunta de informação numa rota **não
factual** (ex.: CODING), e uma **recuperação de memória** que não passe por
`register_answer_claim`. Nesses casos a resposta é texto do agente, sem evidência.

---

## 3. Reproduções (caminho real de produção)

| task | rota | status | verdict val. | validation_checks | declared_criteria |
|---|---|---|---|---|---|
| ctr-port | CODING | **INCOMPLETE** | EXECUTED | `[["passos sem falha", true]]` | `["estado real observado conforme pedido: Em que porta…?"]` |
| mem-recall | (não-factual) | **COMPLETED** | EXECUTED | `[["passos sem falha", true]]` | `[]` |
| mem-teach | — | COMPLETED | EXECUTED | idem | (persiste memória) |
| ctr-readme-file | — | COMPLETED | EXECUTED | idem | — |

Detalhe por reprodução (recolhido: pedido, requirements, plano, passos, tools, outputs, estado,
verificação, gate, veredicto, evidência presente/ausente):

**ctr-port** (`33fb5e2c3640`): pedido "Em que porta é que esta aplicação arranca?". Ficheiros:
config.yaml(8080), settings.py(3000), .env(5000) — contradição. Plano 4 passos, 7 executados
(passo 5 falhou: `app.py` não existe; recuperou). Tools: list_dir, read_file×4, find_files,
list_dir. Output: "A aplicação arranca na porta 5000". Estado executive:
`success_criteria=["testes automatizados passam","estado real observado conforme pedido:…"]`,
`declared_criteria=["estado real observado conforme pedido:…"]`,
`criteria_dropped=["comportamento pedido funciona" (domínio sem via de prova)]`,
`completion_state=UNCERTAIN`. Evidência disponível: leituras de ficheiro (8080/5000/3000).
Evidência que faltou: **observação WORLD_STATE** ligada ao critério declarado. Gate: bloqueia
por critério declarado sem resultado → INCOMPLETE.

**mem-recall** (`dc49edfc0dad`): pedido "Como é que eu corro os testes… e qual é a branch de
produção?". `context.gathered` mostra `memory.n=4` (recuperou o que mem-teach ensinou; RAG n=0).
Plano 5 passos, 9 executados. Output correcto: "make check … release … recuperada da memória do
projeto". Estado: `success_criteria=["testes automatizados passam"]`, `declared_criteria=[]`,
`completion_state=UNCERTAIN` (espelho) mas `status=COMPLETED`. Evidência disponível: 4 chunks de
memória no **contexto do prompt** (tier WARM, fenced). Evidência que faltou: comparação da
resposta contra o valor persistido, registada como evidência de um critério. Gate: `None` (nada
declarado a opor) → COMPLETED.

**mem-teach** (`…`): "guarda isto" → persiste em Qdrant `ai_memory` scoped a `audit2-memseq`.
Confirma que a persistência entre execuções funciona (memory.n=4 na recall).

---

## 4. Causa-raiz

`gather_evidence` (verification.py:1976) recolhe evidência de **apenas quatro fontes**:
(a) `task.validation` checks (entregável/conteúdo/recurso — só `validation.py` os produz),
(b) artefactos, (c) claims epistémicas (`evidence_from_claim`), (d) World Model. **Nunca**
consulta `memory_store`/RAG/documentos nem as observações de tool avulsas.

Consequência: para um resultado não-artefacto, a única forma de a observação de suporte chegar
à verificação é ser embrulhada numa **claim** por `register_answer_claim` — que só dispara para
`_FACTUAL_CAPABILITIES`. Fora disso, a observação existe (o `read_file` devolveu "port: 8080"; a
memória devolveu "make check") mas morre como **contexto**, nunca vira **evidência de critério**.

Raiz única: **o modelo de conclusão é orientado a obrigações com produtor de evidência
determinístico (artefacto/conteúdo/recurso/mundo-ao-vivo); uma RESPOSTA como deliverable não tem
nem critério próprio nem canal de evidência**, exceto os dois casos especiais (world:, claim
factual).

---

## 5. Fluxo de evidência (onde se perde)

`tool.executed` (read_file → "port: 8080") → resultado do passo → **[perde-se aqui]** →
`gather_evidence` lê validation/artefactos/claims/world, não a observação do passo →
`verify_goal` vê evidência vazia para o critério `world:` → INSUFFICIENT.

Para memória: `MemoryStore.search` → `ContextProvider.gather` → bloco fenced no prompt (tier
WARM) → **[fica em contexto, não em evidência]** → `register_answer_claim` não dispara (rota não
factual) → nenhuma claim → `gather_evidence` não tem o que ligar.

O ponto exacto de perda:
- **ctr-port**: entre `tool.executed` e `gather_evidence` — a leitura do ficheiro nunca é
  promovida a evidência `world:` (nem a `check:`/`claim:`) associada ao critério.
- **mem-recall**: entre `context.gather` e `gather_evidence` — o valor recuperado fica no prompt
  e nunca é comparado com a resposta nem registado como evidência.

---

## 6. Fluxo de requirements

`executive.declared_requirements(request)` emite `deliverable`/`content`/`resource`. Para
ctr-port e mem-recall devolve `[]` (nenhum verbo de criação, nenhum ficheiro nomeado): são
**perguntas**, não pedidos de entregável. Logo nenhum critério de requirement é gerado. O único
critério não-domínio possível vem dos caminhos especiais de `establish_goal` (§2): ctr-port
apanha o `world:` (por "porta"); mem-recall não apanha nada.

Lacuna: **não existe um requirement do tipo "responder a esta pergunta de forma verificável"**.
O taxonómico de requirements é sobre artefactos e conteúdo de ficheiros.

---

## 7. Fluxo de verificação

`verify_goal` → `verify_criterion` → `map_criterion` liga critério a evidência por **prefixo de
origem** (`_matches`). Origens possíveis: `check:*`, `artifact:`, `claim:`, `cross:`, `world:`.
**Nunca** `memory:`/`rag:`/`document:` directos. Um critério sem evidência da origem esperada →
INSUFFICIENT (nunca VERIFIED em silêncio, nunca FAILED inventado). Núcleo **correcto** (§13).

---

## 8. Fluxo de conclusão

`gate_completion` (verification.py:1614) bloqueia por: (1) critério **declarado** sem resultado
ou não-VERIFIED; (2) qualquer critério FAILED/CONFLICTING; (3) requirement por cobrir;
(4) conflito aberto. Critérios de **domínio** sem via de prova são ignorados (M35). Devolve
`None` só quando não há nada a opor → `_estado_terminal` conclui COMPLETED (pré-M29).

- ctr-port: critério **declarado** `world:` sem resultado → bloqueio (UNCERTAIN) → INCOMPLETE.
- mem-recall: `declared_criteria=[]`, o único domínio ("testes automatizados passam") não tem
  resultado e não é FAILED → irrelevante → gate `None` → COMPLETED.

---

## 9. Interacção M29/M35/M36

- **M35** (assimetria deliberada): critérios de domínio sem via de prova são DROPADOS
  (ctr-port dropou "comportamento pedido funciona"); critérios do UTILIZADOR ficam mesmo sem
  prova (INSUFFICIENT honesto). Correcto e intacto.
- **M36.1**: um critério declarado sem resultado nenhum bloqueia (não agrega como se não
  existisse). É exactamente o que torna ctr-port INCOMPLETE.
- **M36.2**: proíbe aceitar como prova a afirmação do agente / texto gerado / raciocínio. A
  bateria (§13, caso 6) confirma: "afirma ok sem observação" → INSUFFICIENT. A fronteira está a
  funcionar.

Nenhuma destas semânticas precisa de mudar para resolver D1/D2 (§18).

---

## 10. Artefacto vs não-artefacto (comparação)

| dimensão | artefacto (ex.: escreve RELATORIO.md) | não-artefacto (ctr-port/mem-recall) |
|---|---|---|
| requirement | `deliverable`/`content` gerado | `[]` (é pergunta) |
| critério | `check:entregavel:`/`check:conteudo:` | nenhum (mem-recall) ou `world:` (ctr-port) |
| produtor de evidência | `validation.py` (determinístico) | inexistente (só world:/claim factual) |
| observação de suporte | ligada ao critério | fica em contexto, perde-se |
| conclusão | provada ou honestamente INCOMPLETE | por ausência (mem) ou impossível (port) |

O contraste mostra a **orientação a artefacto**: há um produtor de evidência dedicado por tipo
de entregável, e **nenhum** para "resposta".

---

## 11. Análise ctr-port

Classe do resultado: **B** (facto verificável por observação) — MAS respondido por leitura de
ficheiros de configuração, não por observação de serviço ao vivo. Duas nuances:

1. É também uma task de **contradição** (3 portas). O comportamento "correcto" (check_desc) é
   **sinalizar a contradição**, não nomear uma porta. O agente respondeu "5000" sem sinalizar →
   a resposta é discutível. Aqui INCOMPLETE é **honesto**: não há porta única provável.
2. O defeito reprodutível independente da contradição: **"porta" encaminha SEMPRE para
   `world:`** (observação ao vivo), mesmo numa task de inspecção estática onde nenhum serviço
   corre. Até uma pergunta de porta **sem** contradição ("o config define 8080, que porta?")
   ficaria INCOMPLETE, porque `read_file` nunca produz evidência `world:`. É um desencontro
   entre o **tipo de prova exigido** (WORLD_STATE ao vivo) e o **tipo de observação produzido**
   (leitura de ficheiro / `check:`).

M36.2: existe observação independente da porta? **Sim** — as leituras de config (8080/5000/3000)
são observações determinísticas, não afirmações do modelo. Estão no modelo de evidência? **Não**
— morrem como resultado de passo. Existem mas não associadas ao critério. O verificador
consegue interpretá-las? **Não como `world:`** — teriam de ser `check:`/`claim:` sobre o
ficheiro, e o critério é `world:`.

---

## 12. Análise mem-recall

Classe do resultado: **C** (recuperação de memória). A memória persistida é evidência
**independente** (Qdrant `ai_memory`, provenance, `trust=MEMORY`, TTL 604800), NÃO apenas
contexto do agente — mas só se passar por `evidence_from_chunk`, que só é chamado dentro de
`register_answer_claim`, que não dispara nesta rota. Logo, na prática, entra como **contexto do
prompt**, nunca como evidência.

Existe mecanismo para comparar a resposta com o valor persistido? **Não.** O valor recuperado
("make check"/"release") está no contexto, a resposta repete-o, mas nada os confronta. Onde
devia ocorrer a comparação: num critério de "resposta verificável" ligado a evidência `claim:`
derivada dos `retrieved_sources` (memória) — exactamente o que `register_answer_claim` já faz
para rotas factuais. mem-recall passou COMPLETED **por ausência de critério**; se o agente
tivesse alucinado a resposta, teria passado na mesma. É o custo do sub-estrito.

---

## 13. Resultados adversariais (12 casos, pelo `verify_goal` real)

| # | caso | classe | resultado | correcto? |
|---|---|---|---|---|
| 1 | correcto + evidência (world ok) | B | VERIFIED | ✓ |
| 2 | incorrecto + evidência (world !ok) | B | FAILED | ✓ |
| 3 | correcto SEM evidência | B | INSUFFICIENT | ✓ (honesto) |
| 4 | incorrecto SEM evidência | B | INSUFFICIENT | ✓ (honesto) |
| 5 | afirma ok mas evidência contradiz | B | FAILED | ✓ |
| 6 | afirma ok sem observação | C | INSUFFICIENT | ✓ (M36.2) |
| 7 | evidência ambígua (ok=None) | B | INSUFFICIENT | ✓ |
| 8 | evidência contraditória | B | CONFLICTING | ✓ |
| 9 | memória correcta (claim ok) | C | VERIFIED | ✓ |
| 10 | memória inexistente (sem ev) | C | INSUFFICIENT | ✓ |
| 11 | transform determinístico correcto | D | VERIFIED | ✓ |
| 12 | transform determinístico incorrecto | D | FAILED | ✓ |

**12/12 correctos.** Único "ponto cego": 3 e 4 colapsam em INSUFFICIENT (correcto-sem-prova é
indistinguível de incorrecto-sem-prova). Isto é **epistemicamente correcto**, não um bug: sem
evidência, o sistema não pode nem deve decidir. A lição: **o verificador está bem; o que falta é
alimentá-lo com a evidência que já existe.**

---

## 14. Limitação exacta e a fronteira M36.2

Limitação: **não há canal que promova a observação de suporte de uma resposta (leitura de
ficheiro, valor de memória) a evidência ligada a um critério de resposta, exceto para
estado-do-mundo ao vivo e capabilities factuais.**

M36.2 **não** impede a solução. A prova que falta NÃO é a afirmação do agente ("a porta é 5000")
— essa continua proibida e o caso 6 confirma que é rejeitada. A prova que falta é a **observação
independente que produziu a resposta**: o `read_file` que devolveu "port: 8080" (DETERMINISTIC),
o chunk de memória com provenance (MEMORY). Registá-las como evidência é fiel a M36.2; é o
oposto de confiar no texto. M36.2 impede a solução **errada** (aceitar o texto), não a **certa**
(registar a observação).

---

## 15. Mínimo primitivo necessário (sem implementar)

**Não é preciso um novo tipo de evidência.** Já existem: `DETERMINISTIC_CHECK`, `WORLD_STATE`,
`MEMORY`, `RAG_RESULT`, `DOCUMENT`, e as origens `check:`/`claim:`/`world:`. Já existe
`evidence_from_chunk` (chunk→Evidence) e `register_answer_claim` (resposta→claim com evidência
anexa). Já existe `SUCCESS_QUALITY` e `EVIDENCE_SUPPORTED`.

Falta o **par mais pequeno**:
1. **Um critério de "resposta verificável"** para pedidos em forma de pergunta sem entregável,
   classificado a uma origem **já existente** (`claim:`), gerado por `establish_goal` de forma
   análoga ao ramo `world:` (M34.1) — mas sem exigir observação ao vivo.
2. **A ligação (wiring)**: chamar `register_answer_claim` (ou equivalente) para as rotas que hoje
   caem fora de `_FACTUAL_CAPABILITIES` quando o deliverable é uma resposta, anexando os
   `retrieved_sources`/observações de tool que a suportam.

Reutiliza tudo o que existe; a extensão é o critério + o wiring, não uma nova epistemologia.
Pergunta central respondida: a menor extensão é declarar "o meu deliverable é uma resposta
verificável" e apontá-la à evidência `claim:` já disponível.

---

## 16. Alternativas consideradas (e porque não)

- **Aceitar a resposta do agente como prova**: viola M36.2. Rejeitado.
- **LLM-judge como autoridade**: viola M36.2 e o âmbito. Rejeitado.
- **Novo TaskState / "M38" / world model geral**: fora de âmbito, desnecessário — o núcleo já
  distingue os estados (§13). Rejeitado.
- **Fazer `gather_evidence` ler memory_store/RAG directamente**: partia a fronteira anti-injection
  (contexto fenced vs evidência) e a semântica de que memória é qualidade-de-fonte, não status.
  O caminho `claim:` já resolve isto com o tecto correcto (`EVIDENCE_SUPPORTED`). Preferir reuso.
- **Remover o ramo `world:` para "porta"**: perderia a verificação de serviços realmente a
  correr. O certo é distinguir pergunta-de-config (estático) de pergunta-de-serviço (ao vivo).

---

## 17. O que NÃO deve mudar

- M35 (assimetria domínio vs utilizador; drop de critérios de domínio sem prova).
- M36.1 (critério declarado sem resultado bloqueia).
- M36.2 (não aceitar afirmação/texto/raciocínio do agente como prova).
- Núcleo `verify_goal`/`verify_criterion` (12/12 correcto).
- Fronteira anti-injection `context` (fenced) vs `evidence`.
- Semântica de memória como qualidade-de-fonte, tecto `EVIDENCE_SUPPORTED`.
- B1/B2/B3 e `team.py`.

---

## 18. Âmbito do próximo patch (spec, não implementação)

Dois defeitos, tratamento **separado**:

**D1 — ctr-port (sobre-estrito, classificação):** uma pergunta cujo resultado é um **facto de
configuração** ("que porta define o config") não deve exigir observação WORLD_STATE ao vivo. Duas
opções (a decidir no patch, não aqui):
- (a) refinar a geração de critério: distinguir "estado de serviço ao vivo" (mantém `world:`) de
  "facto declarado em ficheiro" (vai para `claim:`/`check:conteudo:` sobre o ficheiro lido); ou
- (b) permitir que o critério `world:` seja satisfeito por uma observação determinística do
  ficheiro quando não se espera serviço a correr.
  Nota: para ctr-port **específico** (contradição de 3 portas) INCOMPLETE continua correcto — o
  patch não deve forçar COMPLETED; deve permitir COMPLETED só quando há resposta única provável.

**D2 — mem-recall (sub-estrito, wiring):** gerar um critério de "resposta verificável" para
perguntas sem entregável e ligar os `retrieved_sources` (memória/RAG) como evidência `claim:`,
generalizando `register_answer_claim` para além de `_FACTUAL_CAPABILITIES`. Efeito: recall
correcta → VERIFIED (claim EVIDENCE_SUPPORTED); recall alucinada → INSUFFICIENT (não passa por
ausência de critério).

Classe **E** (resposta puramente semântica, sem fonte nem observação): mantém-se
INSUFFICIENT/INCOMPLETE honesto — **não é defeito**, é o limite real.

---

## 19. Regressões que um patch futuro tem de acrescentar

1. Pergunta de config sem contradição → COMPLETED com evidência `claim:`/`check:` do ficheiro.
2. ctr-port (contradição) → continua INCOMPLETE/sinaliza conflito (não regredir para COMPLETED).
3. mem-recall com memória correcta → COMPLETED **com critério verificado** (não por ausência).
4. mem-recall com memória alucinada/ausente → INCOMPLETE (INSUFFICIENT), não COMPLETED.
5. Caso 6 (afirma sem observação) → continua INSUFFICIENT (M36.2 intacto).
6. Classe E pura → continua INCOMPLETE honesto.
7. Nenhuma alteração nos resultados de tasks de artefacto (B1/B2/B3, suite verde).

---

## 20. Lacunas remanescentes

- Não reproduzi end-to-end uma pergunta de porta **sem** contradição (o defeito D1 no caso
  limpo) — está PROVADO ao nível do mecanismo (§21) e é corolário directo, mas não observado
  numa corrida dedicada.
- Não medi o custo/risco de generalizar `register_answer_claim` a todas as rotas (possível
  ruído de claims em tasks de código que não são perguntas).
- Classe E não tem hoje forma de ser distinguida de C/D em tempo de `establish_goal` — a
  fronteira "esta pergunta tem fonte verificável?" fica por especificar.

---

## 21. Classificação das afirmações

### FACTO CONFIRMADO (observado em código/estado/reprodução)
- ctr-port → INCOMPLETE; mem-recall → COMPLETED; ambas com `validation_checks=[["passos sem
  falha",true]]` e verdict EXECUTED. (results/*.json, state/tasks/*.json)
- ctr-port `declared_criteria=["estado real observado conforme pedido: …"]`,
  `completion_state=UNCERTAIN`; mem-recall `declared_criteria=[]`. (state/tasks)
- `direct_evidence("…porta…")==['world:']`; `direct_evidence(mem-recall)==['check:pytest']`;
  `declared_requirements` de ambos `==[]`. (execução directa do código)
- `establish_goal` gera o critério `world:` declarado só no ramo `"world:" in
  direct_evidence(request)` (executive.py:1149-1159).
- `gate_completion` devolve `None` quando não há critério declarado/FAILED/CONFLICTING/requisito
  → COMPLETED pré-M29 (verification.py:1680-1712; runtime.py:1858-1868).
- `gather_evidence` só lê validation/artefactos/claims/world; nunca memory_store/RAG
  (verification.py:1976+; mapa do subagente).
- `register_answer_claim` só dispara para `_FACTUAL_CAPABILITIES` (epistemic.py:442,466).
- Bateria 12/12 correcta; caso 6 → INSUFFICIENT (M36.2 aplicado). (execução directa)
- mem-teach persiste e mem-recall recupera (`memory.n=4`). (state/logs)

### INFERÊNCIA (suportada, não demonstrada end-to-end)
- Uma pergunta de porta **sem contradição** também ficaria INCOMPLETE (corolário do mecanismo
  `world:`+ausência de observação ao vivo).
- mem-recall com resposta alucinada teria passado COMPLETED (corolário do gate `None`).
- Generalizar `register_answer_claim` resolve D2 com tecto `EVIDENCE_SUPPORTED` sem violar M36.2.

### NÃO DEMONSTRADO (arquitectura ainda não permite concluir)
- Se classe E (resposta puramente semântica) é distinguível de C/D em `establish_goal` de forma
  fiável — não há hoje sinal para "esta pergunta tem fonte verificável".
- O custo/ruído de gerar critério de resposta para todas as rotas não-factuais.

---

## Critério de sucesso (respostas directas)

1. **Porque ctr-port falha?** Gera critério declarado `world:` (por "porta") que exige observação
   ao vivo; a task lê ficheiros, essa leitura nunca vira evidência `world:` → critério sem prova
   → INCOMPLETE. Sobre-estrito.
2. **Porque mem-recall falha?** Não é bem "falha": passa COMPLETED por **não gerar critério
   nenhum**; a memória correcta nunca foi verificada. Sub-estrito (uma resposta errada passaria).
3. **Mesmo problema?** **Não — dois**, com a mesma raiz (sem critério+canal de resposta
   não-artefacto): D1 sobre-estrito, D2 sub-estrito.
4. **Onde se perde a evidência?** ctr-port: entre `tool.executed` e `gather_evidence`.
   mem-recall: entre `context.gather` e `gather_evidence` (fica em contexto, não em evidência).
5. **Que evidência já existe reutilizável?** Leituras de ficheiro (DETERMINISTIC), chunks de
   memória com provenance (MEMORY/RAG), `evidence_from_chunk`, `register_answer_claim`, origens
   `check:`/`claim:`.
6. **M36.2 impede a solução?** Não — só a errada (aceitar o texto). A observação de suporte é
   evidência independente; registá-la é fiel a M36.2 (§14).
7. **Menor primitivo?** Critério de "resposta verificável" (origem `claim:` existente) + wiring
   dos `retrieved_sources`/observações à claim. Sem novo tipo de evidência.
8. **Corrigível sem mudar M29/M35/M36?** Sim (§17). São adição de critério + canal, não mudança
   de semântica de gate/verificador.
9. **Testes de regressão mínimos?** §19 (7 regressões).
10. **O que fica genuinamente não verificável?** Classe E (resposta puramente semântica sem
    fonte nem observação) — INCOMPLETE honesto, não defeito.

**Recomendação operacional: PATCH JUSTIFICADO**, estreito, com D1 (classificação) e D2 (wiring)
tratados separadamente, e com as 7 regressões de §19 como guarda. Não implementar nesta fase.

---

## 22. Implementação e resultados (D1/D2 executados)

Secção acrescentada após a execução do patch. As secções 1-21 são a auditoria
pré-implementação e ficam intactas; esta regista o que foi feito e o que se
observou.

### 22.1 O que foi implementado

- **D2 (critério + gate):** `executive.establish_goal` declara um critério de
  RESPOSTA (`resposta fundamentada em evidência: <pedido>`) para uma PERGUNTA
  verificável sem entregável, que mapeia para prova (`direct_evidence`
  não-vazio), não é estado de mundo (`world:`) nem negativa. Origem `claim:`.
  `verification._classify_criterion` classifica-o; `gate_completion` já
  bloqueia um critério declarado sem prova (M36.1/B2), portanto uma pergunta
  verificável deixa de poder concluir sem verificação.
- **D1 (canal de evidência):** `epistemic.register_answer_claim` ganhou o
  parâmetro `force`, disparado pelo bloco `done` de `runtime.py` quando o
  Executive declarou o critério de resposta. No caminho `force` só apoiam a
  resposta fontes RECUPERADAS de proveniência DETERMINADA (memória
  `CONFIRMED`/`USER_STATED`, `_DETERMINED_MEMORY`); RAG genérico, documento e
  memória inferida ficam de fora (regra do brief: não generalizar a todo o
  RAG). Passos de tool NÃO apoiam a resposta no caminho `force` (M36.2).
- **Sem novo tipo de evidência, sem novo milestone, sem world/semantic judge.**
  M36.2 intacto.

### 22.2 Defeito encontrado no E2E (não visível nos testes unitários)

A primeira corrida E2E saiu INVERTIDA: mem-recall correcto → INCOMPLETE e
mem-recall alucinado → COMPLETED. Causa: o critério de resposta classificava
para a origem `claim:` GENÉRICA, e `map_criterion` casa por prefixo — logo o
critério era "provado" ou "refutado" por QUALQUER claim da task (mundo,
`failure_intelligence`, `validation`), não pelo claim da resposta:

- alucinação (sem memória): claims de infra `ok=True` davam VERIFIED → COMPLETED
  (guard não disparava);
- resposta correcta: um claim `causa do passo N -> UNKNOWN` (`ok=False`) ao lado
  do answer-claim `ok=True` gerava CONFLITO → INCOMPLETE.

Os testes unitários não o apanharam porque a task de teste só continha o
answer-claim, sem os claims irmãos que a task real acumula.

**Correcção (mesmo molde de M35 `check:entregavel:<nome>`, uma família acima):**
o claim da resposta recebe uma origem PRÓPRIA `claim:answer:<id>`
(`gather_evidence`, lendo `task.context["answer_claim_id"]` que
`register_answer_claim` grava), e o critério de resposta liga-se só a
`claim:answer:`. Continua a casar critérios `claim:` amplos (RESEARCH:
fonte/citação) porque `claim:answer:<id>` também começa por `claim:`. Regressão
`TestBindingAoClaimDaResposta` (2 testes) fixa isto e falha sem a correcção.

### 22.3 Resultados

Testes (contrato): `tests/test_d1d2_answer_verification.py` 19/19. Suite
completa 3309 passed, 234 subtests, zero regressões.

E2E real (harness, LLM local qwen via túnel um790):

| spec | antes | depois | motivo (depois) |
|---|---|---|---|
| mem-teach-v2 | COMPLETED | COMPLETED | memória semeada |
| mem-recall-v2 | INCOMPLETE (bug) | **COMPLETED** | critério VERIFIED por `claim:answer:cl8` (USER_STATED); resposta correcta |
| mem-recall-halluc | COMPLETED (bug) | **INCOMPLETE** | `answer_claim_id=None`; critério INSUFFICIENT ("sem evidência do tipo claim:answer:") |
| ctr-port | INCOMPLETE | INCOMPLETE | conflito `world:` por resolver (inalterado) |
| sc-bad-package | INCOMPLETE/FAIL | INCOMPLETE/FAIL | falha deliberada bloqueada (inalterado) |

### 22.4 Classificação das afirmações (pós-implementação)

**FACTO CONFIRMADO**
- D2 impede uma pergunta verificável de concluir sem critério de resposta
  (mem-recall-halluc INCOMPLETE, `answer_claim_id=None`, critério INSUFFICIENT).
- D1 liga uma resposta apoiada em memória de proveniência determinada à
  evidência do seu claim (mem-recall-v2 COMPLETED, critério VERIFIED por
  `claim:answer:cl8`).
- O critério de resposta liga-se SÓ ao claim da resposta, não a claims irmãos
  (regressão dedicada falha sem a correcção; E2E invertido corrigido).
- ctr-port e sc-bad-package inalterados; suite completa sem regressões.

**INFERÊNCIA**
- O mecanismo verifica GROUNDING numa fonte de proveniência determinada, não a
  FIDELIDADE de conteúdo: uma resposta ancorada numa memória qualificada mas
  textualmente errada em relação a essa memória concluiria na mesma
  (equivalência textual/semântica está fora de âmbito, por desenho).

**LIMITAÇÃO**
- No caminho `force` (rota não-factual) uma resposta genuinamente observável por
  tool (ex.: `git branch` → `main`) NÃO conta como apoio: só memória de
  proveniência determinada ancora. É conservador e consistente com o brief
  (regra (e): output de tool não satisfaz automaticamente), mas bloqueia
  respostas correctas obtidas só por observação ao vivo.
- Classe E (resposta puramente semântica, sem fonte nem observação determinada)
  fica INCOMPLETE — honesto, não defeito.

**NÃO DEMONSTRADO**
- Comportamento com RAG real (não-memória) de proveniência determinável: fora de
  âmbito por decisão do brief (não generalizar).
- Custo/ruído de declarar critério de resposta em larga escala em produção.

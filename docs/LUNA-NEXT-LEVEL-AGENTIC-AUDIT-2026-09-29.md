# LUNA — Next-Level Agentic Audit (2026-09-29)

Ramo: `evolution/agentic-master-2026-09-28`. Baseline congelado `9301021` intacto.
Este documento **não substitui** o levantamento integral de 2026-09-28
(`docs/LUNA-NEXT-LEVEL-STATE-DUMP-2026-09-28.md`), que mantém a matriz de capacidades,
a avaliação de nível e os gaps de arquitectura. Aqui fica o trabalho da sessão:
a auditoria e correcção do problema prioritário da missão — **execution-first** — com
evidência, correcção de causa-raiz, testes e antes/depois.

---

## 1. Executive Summary

A missão prioriza um bug: o LUNA, perante um pedido accionável e autorizado, por vezes
**explica em vez de executar** (EXPLAINED_ONLY). Reproduzi o defeito, localizei a causa
arquitectural, corrigi-a na raiz (não no texto), adicionei bateria de regressão e validei
a suite completa.

**Veredicto:** causa-raiz era o gate lexical de routing (`routing.wants_chat`), que decidia
executar-vs-explicar por uma **whitelist fixa de verbos** (`_ACTION`). Qualquer imperativo
fora da lista, sem nome de ficheiro nem sinal de domínio na frase, caía no chat one-shot
(sem ferramentas) — só explicava. Substituí a dependência da lista por um **detector de modo
imperativo por estrutura** (`_is_imperative`). Resultado medido: **15/26 → 0/26** imperativos
mal encaminhados, com **0 regressões novas** em chat genuíno.

O segundo locus possível (o modelo explicar dentro do loop ReAct) **já está fechado por
contrato**: `planner.validate_action` (M36.3b) só aceita `{"tool":…}` ou `{"done":true}`;
não há forma de "explicar em vez de agir" uma vez dentro do loop.

---

## 29. EXECUTION-FIRST AUDIT

### Problema observado

`bin/ai <pedido>` decide primeiro, em `agent/cli.py:368`, se `wants_chat(request)`. Se sim,
chama `_chat()` (`agent/cli.py:216`): **uma única chamada LLM, sem ferramentas**. É a única
porta por onde um pedido accionável pode tornar-se "só posso explicar" — o modelo, sem tools,
ou recusa ou descreve os comandos.

### Causa (categoria A — routing)

`routing.wants_chat` (`agent/routing.py:312`) classifica com regex. A decisão de agir dependia
de `_ACTION` (`routing.py:276`), uma **lista enumerada de stems de verbos**. O git log confirma
o padrão whack-a-mole: `diagnostica/configura/instala` já tinham sido acrescentados à mão depois
de caírem em chat. A causa não é o texto da resposta; é a arquitectura do gate: **a intenção de
execução é inferida por coincidência de palavra-chave, não por reconhecimento de modo imperativo.**

### Evidência (reprodução, antes)

26 imperativos sem nome de ficheiro e sem sinal de domínio, para isolar o gate do verbo:

- **15/26 caíram em chat** (EXPLAINED_ONLY): `descarrega o modelo devstral`, `empacota tudo
  num arquivo`, `arquiva as tarefas antigas`, `duplica esta entrada`, `sincroniza as duas
  pastas`, `desliga a maquina virtual`, `agenda a tarefa para amanha`, `ordena a lista`,
  `filtra as linhas com erro`, `junta os tres relatorios`, `encripta o segredo`, `mede o
  tempo de arranque`, `regista isto na memoria`, `indexa a base de conhecimento`, `exporta
  a tabela para json`.
- Facto revelador: `_ACTION` deu `False` nos **26** casos. Os 11 que foram ao agente só lá
  chegaram por um sinal de domínio (`_signals`), nunca pelo verbo. E `podes criar o ficheiro?`
  ia a chat pela regra "termina em ? → chat".

### Correcção (causa-raiz, não texto)

`agent/routing.py`: novo detector `_is_imperative(t)`, ligado em `wants_chat` logo a seguir
ao `_ACTION` existente. Reconhece intenção accionável por **estrutura**, não por lista:

1. **Pedido educado explícito** (`_POLITE_ACTION`): `podes/podias/consegues/queres/quero
   que/preciso que/dá-me…` → executa, **mesmo terminando em "?"**.
2. **Frase iniciada por verbo regular PT** (termina em `-a/-e/-i/-ar/-er/-ir`, ≥3 chars),
   com guarda `_NAO_VERBO_INICIAL` contra artigos/pronomes/interrogativos/adjectivos comuns.

Prioridade de chat preservada: `_EXPLAIN` e `_CONVERSATIONAL` cortam antes; pergunta pura
(termina em "?") sem forma educada continua a ir a chat.

### Testes

- Nova bateria dedicada: `tests/test_execution_first_routing.py` (19 accionáveis → agente,
  10 de chat genuíno → chat).
- `tests/golden_workloads/test_golden.py::TestIsolatedVsContextual` **actualizado** para a
  semântica execution-first: imperativos isolados (`calcula/sintetiza/apresenta/cruza`) passam
  a ir ao agente (`test_isolated_imperative_go_agent`); só fragmentos sem verbo imperativo
  (`research mercado IA`) ficam em chat. O teste antigo (`…_fragments_stay_chat`) codificava o
  viés passivo que a missão condena e foi corrigido, não silenciado.

### Antes / Depois (medido)

| Métrica | Antes | Depois |
|---|---|---|
| Imperativos isolados mal encaminhados (EXPLAINED_ONLY) | 15/26 | 0/26 |
| Pedido educado com "?" → agente | não | sim |
| Falsos positivos novos (chat genuíno → agente) | — | 0 |
| Suite completa (`pytest tests/ --ignore=tests/e2e`) | 3789 pass | 3789 pass |

Os únicos dois casos de chat que já iam ao agente no baseline (`resume-me o que é um
transformer` via `_ACTION`, `isto faz sentido para ti?` via `\bfaz\b`) mantêm-se — são
comportamento pré-existente, não regressão desta alteração.

### Limitações remanescentes

- Detector é PT-centrado: verbos imperativos só em inglês (`research`, `download`) não são
  reconhecidos por estrutura. Deliberado — não enumero anglicismos para não abrir falsos
  positivos; ficam em chat quando ambíguos.
- Continua a ser um gate lexical de 1.ª passagem, não um classificador semântico. É a decisão
  de arquitectura existente (fricção mínima, zero custo de modelo no dispatch). A correcção
  remove a dependência da whitelist sem introduzir uma chamada LLM no caminho quente.
- Não altera o comportamento **dentro** do loop, que já é execution-first por contrato (M36.3b).

---

## Autoridades preservadas

Nenhuma alteração toca em PolicyEngine, Broker, ToolSpec, verification (M29–M37.3),
requirements, recovery/resume, supervisor ou least-privilege. A correcção é anterior à Task:
um pedido que passa a ir ao agente continua sujeito a toda a governação de risco (ALLOW/
CONFIRM/DENY) e ao gate de conclusão determinístico. Mais execução ≠ menos controlo.

## Ficheiros tocados

- `agent/routing.py` — `_POLITE_ACTION`, `_NAO_VERBO_INICIAL`, `_PRIMEIRA_PALAVRA`,
  `_is_imperative`; ligação em `wants_chat`.
- `tests/test_execution_first_routing.py` — nova bateria de regressão.
- `tests/golden_workloads/test_golden.py` — semântica execution-first no bloco
  ISOLATED vs CONTEXTUAL.

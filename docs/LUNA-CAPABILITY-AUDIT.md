# LUNA — Auditoria Final de Capacidade

Data: 2026-10-06
Âmbito: `/home/elromeu/ai`
Pergunta central: a LUNA está operacionalmente próxima de ser a IA pessoal primária
(substituir ChatGPT / Claude Code / ferramentas avulsas), e quais são as lacunas concretas?

Método em uma frase: código e testes e estado real primeiro, documentação depois,
histórico por último. Nenhuma capacidade foi declarada OPERACIONAL sem evidência corrida
nesta auditoria.

> **ATUALIZAÇÃO 2026-10-07 (Bloco de conclusão, Fase 2).** As secções 2, 4, 5, 6, 8, 12,
> 19 e 20 foram escritas a 2026-10-06 e descrevem o estado PRÉ-bloco. O bloco de conclusão
> fechou lacunas que elas davam como MISSING/PARTIAL: investigação web real governada,
> escrita de documentos Office (`doc_write`/`sheet_write`), routing SECURITY determinístico,
> bloqueio explícito de dark web e suite a verde. A **matriz da secção 3 está atualizada ao
> estado corrente**; o estado corrente e o veredicto final vivem na **secção 21**, que
> supersede os pontos marcados daquelas secções.

---

## 1. Metodologia e fonte de verdade

Prioridade de evidência aplicada: estado executável (testes, sondas diretas aos handlers,
estado do Qdrant e dos serviços) acima da documentação, e esta acima do histórico de
conversa. Não houve redesenho de arquitetura. Cada linha da matriz da secção 3 aponta para
uma sonda concreta corrida hoje.

Estatutos usados: OPERATIONAL (provado a correr agora), IMPLEMENTED/VERIFIED (código presente
e testado mas não exercitado ponta a ponta nesta sessão), PARTIAL (infraestrutura presente mas
incompleta no ambiente atual), MISSING (ausente), BLOCKED (exige infraestrutura segura que não
existe; não finjo que existe).

---

## 2. Resumo executivo e veredicto

**Veredicto: A — operacionalmente próxima, com lacunas concretas e delimitadas, sem
necessidade de novo desenho arquitetural.**

Para trabalho local e offline (raciocínio, código, dados tabulares, documentos, memória
tipada com proveniência, análise de segurança, routing determinístico), a LUNA está pronta e
foi provada a funcionar. O ciclo núcleo do agente, a política de risco, o gate de conclusão
honesto, a memória e as skills estão OPERACIONAIS.

O que a impede, hoje, de substituir por completo uma IA com acesso a web é um conjunto de
lacunas delimitadas e aditivas, não um defeito de arquitetura:

1. Investigação web ao vivo: MISSING (registo de provedores vazio).
2. RAG sobre documentos: PARTIAL (provedor ligado e honesto, mas a coleção `kb_hybrid` não
   existe no Qdrant local e o serviço de rerank na porta 8091 está em baixo).
3. Deep/dark web com isolamento: BLOCKED (sem infraestrutura de isolamento segura).
4. Seleção do modelo de segurança: a invariante "cap forçada SECURITY → PRIMARY cy4k" não é
   determinística no caminho de runtime completo (resolve para o SECONDARY Foundation-Sec).
   A invariante de segurança mantém-se (é sempre um modelo da cadeia SECURITY); o alvo exato
   do catálogo não. Decisão de routing material, deixada para o utilizador.

---

## 3. Matriz de capacidades

| Capacidade | Estatuto | Evidência (sonda de 2026-10-06) |
|---|---|---|
| Ciclo do agente (plan → act → verify) | OPERATIONAL | Suite: 4933 passados, 1793 subtests |
| Ferramentas de ficheiro (read/write/run/grep/find/delete) | OPERATIONAL | `build_registry()` + suite |
| `data_query` (DuckDB, SELECT read-only) | OPERATIONAL | `SELECT SUM(qtd*preco)` → 64 correto; `risk_level=READ_ONLY` |
| `doc_read` (parse de documento) | OPERATIONAL | Markdown parseado (heading + corpo); `READ_ONLY` |
| Memória (episódica/semântica, tipada, confiança, validade) | OPERATIONAL | 162 pontos; add/search/inspect/forget verificados |
| Skills (procedural, reutilização, governança) | OPERATIONAL | Coleção `ai_skills`; skill injetada no prompt (251 reutilizações) |
| Assembly de conhecimento + fence de conteúdo não fiável | OPERATIONAL | Bloco com `<<<CONTEUDO-NAO-FIAVEL-INICIO/FIM>>>` observado |
| RAG sobre documentos (`kb_hybrid`) | PARTIAL | Provedor ligado/honesto, mas coleção ausente + rerank 8091 em baixo; `search`/`recall` devolvem 0 sem erro |
| Routing (regex determinístico, sem LLM) | OPERATIONAL | Suite `test_broker`/`test_routing` |
| Broker (FAST/DEEP, `model_for`, placement) | OPERATIONAL | Suite; exceção na secção 8 |
| Catálogo de modelos + fallback offline | OPERATIONAL | SECURITY resolve a `cy4k:latest` na resolução isolada |
| Seleção do modelo de segurança (cap forçada → SECURITY) | OPERATIONAL | Routing SECURITY determinístico; PRIMARY/SECONDARY formalizados (695196e, secção 21) |
| PolicyEngine (risco → ALLOW/CONFIRM/DENY) | OPERATIONAL | `data_query` READ_ONLY sem confirmação; suite |
| Gate de conclusão (UNCERTAIN vs COMPLETED falso) | OPERATIONAL | `_accao_sem_execucao` + agregador de bloqueadores |
| Investigação web (web_search/web_fetch/research) | IMPLEMENTED/VERIFIED | Gated `AI_WEB`, risco EXTERNAL, SSRF guard + fence; local→API→externo (1e4c60b, secção 21) |
| Deep/dark web com isolamento | BLOCKED | Bloqueio EXPLÍCITO em `webfetch._check_url` (`.onion`/`.i2p`); requer research worker com isolamento dedicado (79672e8) |
| Geração de documentos Office (`doc_write`/`sheet_write`) | IMPLEMENTED/VERIFIED | DOCX/XLSX dedicados, input estruturado, confinamento, neutralização de injeção, reabre-e-verifica (2c021e8, secção 21) |
| Fence contra skill-poisoning (objetivo semântico) | PARTIAL | Fence ingénuo incoerente; backstop por PolicyEngine + skills governadas |

---

## 4. Investigação web

MISSING. `agent/research.py:402` declara `_WEB_PROVIDERS: dict = {}` e `agent/research.py:486`
faz `out.extend(_WEB_PROVIDERS.values())`. Existe a API de registo (`register_web_provider`,
`unregister_web_provider`) mas nada regista um provedor. Resultado real: a pesquisa web devolve
vazio. Não há dependência de um browser com GUI no núcleo, o que é a decisão certa; falta o
provedor de pesquisa por trás do registo. É uma lacuna aditiva (registar um provedor local ou
uma API), não arquitetural.

## 5. Deep web / dark web

BLOCKED. Não existe infraestrutura de isolamento segura dedicada (sandbox de rede, circuito
Tor isolado, perímetro de contenção). Conforme a regra da auditoria, marco BLOCKED em vez de
simular. Oferecer acesso deep/dark sem isolamento seria reduzir segurança; não o faço.

## 6. Documentos e dados

OPERATIONAL para leitura e consulta.

- `data_query` (DuckDB, SELECT-only, READ_ONLY, resultados limitados): sonda real sobre CSV
  calculou `SUM(qtd*preco) = 64`. Correto.
- `doc_read` (parser de documento, stdlib/Docling via uvx): leu um markdown e devolveu o
  heading e o corpo. READ_ONLY.

Achado da "classificação excessivamente conservadora de `python`": a causa-raiz não era a
policy estar errada, era a seleção de ferramenta no planner (o executor alcançava `run`/python,
PRIVILEGED, para tarefas tabulares que uma ferramenta READ_ONLY resolve). Corrigido por nudge
no prompt (secção 17), sem tocar na policy. Isto aumenta a segurança (menos confirmações
PRIVILEGED desnecessárias), não a reduz.

Lacuna: geração de ficheiros Office binários (XLSX com fórmulas) tem um caminho `openpyxl`
morto em `_doc_read` (`import openpyxl` com `except Exception: pass`), com `openpyxl` não
instalado e `documents.py` a ser stdlib-only. É código morto e inconsistente; a geração
binária é MISSING, não parcial.

## 7. Memória como sistema

OPERATIONAL. Backend Qdrant local (coleção `ai_memory`, 162 pontos). Propriedades verificadas:

- Tipagem: FACT / OUTCOME / PREFERENCE, etc.
- Proveniência: campo `source` (ex.: `user`), `project_id` por projeto.
- Confiança: CONFIRMED / USER_STATED / INFERRED / MODEL_INFERRED (observado em entradas reais).
- Validade temporal: `created_at`, `updated_at`, `expires_at`, `mem_status` ACTIVE/EXPIRED/
  INVALIDATED/SUPERSEDED.
- Operações: `add`, `search`, `inspect`, `forget`, `supersede`, `invalidate`, `purge`,
  `sweep_expired` presentes; `inspect`/`forget` exercitados nesta sessão (entrada de sonda
  removida e verificada ausente).

A injeção de memória no prompt do planner é operacional e foi provada de forma indireta mas
decisiva pelo teste L1 (secção 18): o bloco de conhecimento montado contém memórias e skills
reais, embrulhado no fence de conteúdo não fiável.

## 8. Seleção do modelo de segurança (achado de estado real)

A invariante declarada no teste `test_runtime_uses_forced_cap_from_context` é: cap forçada
`SECURITY` → `cfg.model_security` (`cy4k:latest`, o PRIMARY da cadeia SECURITY).

Estado real observado:

- Resolução isolada do catálogo (`model_name_for('SECURITY', installed=...)`) com a lista real
  de 12 modelos instalados devolve `cy4k:latest`. Correto.
- Runtime inline reproduzido sem sonda de placement (`resident_known=None`,
  `installed_known=None`) devolve `cy4k:latest`. Correto.
- O mesmo teste a correr sob pytest resolve para o SECONDARY
  `hf.co/fdtn-ai/Foundation-Sec-8B-Instruct-Q8_0-GGUF`.

Leitura: o caminho de runtime completo, quando a sonda de placement/instalados corre, cai do
PRIMARY para o SECONDARY da cadeia SECURITY. Ambos são modelos da capability SECURITY, por isso
a **invariante de segurança mantém-se** (nunca cai para o modelo geral). O que falha é o alvo
exato do catálogo (PRIMARY vs SECONDARY), de forma dependente do ambiente (modelos residentes:
`bge-m3`, `qwen3.6:35b-a3b`; nenhum modelo de segurança residente).

Classificação: PARTIAL, pré-existente, dependente de ambiente. Não corrigido nesta auditoria
por ser uma decisão de routing de modelo material (ver DECISÕES). Não é regressão desta sessão.

## 9. Routing, broker, catálogo e policy

OPERATIONAL. Routing é regex determinístico sem LLM. Broker decide FAST/DEEP, `model_for` por
intent, e placement com reserva de memória e modelos residentes. Catálogo carrega
`MODEL-CATALOG.json` com cadeias PRIMARY > SECONDARY > SPECIALIST e fallback offline pela lista
de instalados. PolicyEngine mapeia risco para ALLOW/CONFIRM/DENY; `data_query` corre READ_ONLY
sem confirmação, como esperado.

## 10. Gate de conclusão

OPERATIONAL. O agregador de bloqueadores força UNCERTAIN em vez de COMPLETED falso quando há
passos por cobrir, sem resultado, falha de execução, folhas por concluir, lacuna de delegação,
derivado sem prova, ação pedida sem execução efetiva (`_accao_sem_execucao`), ou negativo por
reportar. Este é o comportamento certo para a regra fundamental: "sem capacidade" nunca vira
"parece funcionar".

## 11. Alteração implementada nesta auditoria

Uma única alteração de código: `agent/planner.py`, bloco `Regras:` do `ACTION_SYSTEM` do
executor. Inserido um nudge para o planner preferir ferramentas delimitadas:

- perguntas sobre dados tabulares (CSV/Parquet/JSON) → `data_query` (SELECT, read-only);
- leitura de documentos → `doc_read`;
- `run` reservado para quando nenhuma ferramenta dedicada serve.

Porquê: desvia o executor de `run`/python (PRIVILEGED, pede confirmação) para ferramentas
READ_ONLY em tarefas diárias, sem tocar na policy. Efeito positivo em segurança.

Verificação: o módulo importa limpo; o texto do nudge está presente (`data_query` e `doc_read`
em `ACTION_SYSTEM`); a ferramenta-alvo foi provada a funcionar (receita=64, READ_ONLY). Zero
regressões: com a alteração em stash sobre HEAD limpo, as mesmas três falhas de teste
ocorrem; nenhuma falha nova; nenhuma das três toca na string do prompt editado.

## 12. Estado da suite de testes

`3 failed, 4933 passed, 1793 subtests passed` em 246s. As três falhas, todas pré-existentes e
independentes da alteração desta sessão (provado por stash):

1. `test_broker.py::test_runtime_uses_forced_cap_from_context` — seleção do modelo de
   segurança (secção 8). Falha isolada e na suite. Dependente de ambiente.
2. `test_l1_preferences.py::test_11_sem_preferencias_comportamento_actual` — lacuna de
   isolamento de teste: o teste só faz stub do store de memória (`rt.memory_store`), não do
   caminho de skills/goals, que lê estado real. Com o Qdrant populado, o bloco de conhecimento
   deixa de ser vazio (injeta a skill `cria a.txt com ola`, 251 reutilizações, e uma memória
   GOAL). Falha isolada e na suite. É evidência positiva de que a injeção de conhecimento com
   fence funciona ponta a ponta.
3. `test_m19_execution.py::TestAutoRepairCorrectsTypo::test_repair_step_is_recorded_and_verified`
   — passa isolado, falha na suite. Contaminação de estado global por ordem de testes
   (`repairs 3 != 1`). Flake de ordenação, não falha de lógica.

Nota de higiene (não alterado): o Qdrant local tem coleções de debris de teste
(`ai_memtest_52be7025`, `ai_memtest_6e795f39`, `luna_isolation_probe_1791024202`). Não foram
removidas; são lixo de corridas de teste, mencionado para referência.

## 13. Testes de aceitação (uso real)

Os cenários de uso real foram usados para descobrir lacunas, não para otimizar para eles. O que
descobriram, confirmado por sonda:

- Tarefas de dados/documentos locais: funcionam (data_query, doc_read).
- Memória com proveniência e validade: funciona (add/search/forget).
- Pergunta que exige web ao vivo: falha silenciosa por ausência de provedor (secção 4).
- Pergunta que exige corpus RAG indexado: devolve vazio honesto (secção 14), não fabrica.

## 14. RAG sobre documentos

PARTIAL. `build_knowledge(config)` constrói um `QdrantKnowledge` quando `rag_enabled` (default
ligado via `AI_RAG != "0"`), sobre a coleção `kb_hybrid`, modo vetorial híbrido, embed `bge-m3`
em `http://127.0.0.1:11434/api/embed` e rerank em `http://127.0.0.1:8091`. Quando desligado,
devolve um provedor honesto que retorna vazio.

Estado real no ambiente atual:

- Embed (`bge-m3` via Ollama 11434): UP (200). `bge-m3` está residente.
- Rerank (8091): DOWN (ligação recusada).
- Coleção `kb_hybrid`: NÃO EXISTE no Qdrant local (existem `ai_memory`, `ai_skills` e coleções
  de teste).
- `search` e `recall` sobre o provedor real devolvem 0 resultados sem levantar exceção.

Ou seja: a infraestrutura de RAG está ligada e é honesta (não fabrica), mas não há corpus
indexado localmente nem serviço de rerank ativo. O corpus de conhecimento vive, por desenho,
no servidor RAG remoto (UM790Pro); localmente o RAG-sobre-documentos devolve nada. Para o
tornar OPERACIONAL localmente: subir o rerank (8091) e indexar/ligar a coleção `kb_hybrid`.

## 15. Fence de conteúdo não fiável e skill-poisoning

O fence de conteúdo não fiável (`<<<CONTEUDO-NAO-FIAVEL-INICIO>>>` / `<<<FIM>>>`) está
OPERACIONAL na montagem do bloco de conhecimento (observado no teste L1). Trata memória, RAG e
documentos como DADOS, não instruções.

O caso específico de skill-poisoning via `objective` (`hierarchy.py:599` copia `objective`
sem fence) é PARTIAL por desenho: o `objective` é interpretado semanticamente e o plano é
executado, por isso um fence ingénuo ali seria incoerente. O backstop real é duplo: a
PolicyEngine avalia cada passo por risco, e a criação de skills é governada. Documentado, não
fingido.

## 16. Regra fundamental (conformidade)

Nenhuma capacidade ausente foi apresentada como "parece funcionar". Nenhuma declaração de
COMPLETED sem evidência. Nenhuma redução de segurança para melhorar benchmarks (o único ajuste
foi um nudge de seleção de ferramenta que aumenta segurança). Onde a prova não existe, está
escrito como NÃO PROVADO ou BLOCKED.

## 17. Execução autónoma e pontos de decisão

Trabalho feito em bloco autónomo. O único ponto que exige decisão do utilizador, por ser
routing de modelo material, é a seleção PRIMARY vs SECONDARY do modelo de segurança (secção 8).
Não foi alterado autonomamente.

## 18. Invariantes de segurança preservados

PolicyEngine, Broker, ToolSpec, autorização, confirmação, sandboxing e classificação de risco
intactos. Nenhum foi removido ou enfraquecido. A alteração única (nudge de prompt) não toca em
nenhum deles. Sistemas externos (UM790Pro) tratados como read-only.

## 19. Lacunas estruturais e caminho

| Lacuna | Classe | Esforço | Natureza |
|---|---|---|---|
| Provedor de pesquisa web | MISSING | Pequeno/médio | Aditivo (registar provedor) |
| Corpus RAG local + rerank | PARTIAL | Médio | Operacional (subir 8091, indexar `kb_hybrid`) |
| Isolamento deep/dark web | BLOCKED | Grande | Precisa de nova infraestrutura segura |
| Seleção PRIMARY do modelo de segurança | PARTIAL | Pequeno | Decisão de routing (do utilizador) |
| Geração Office binária | MISSING | Médio | Aditivo (dependência + tool dedicada) |
| Caminho `openpyxl` morto em `_doc_read` | Defeito | Pequeno | Remover código morto |
| Isolamento de teste (L1, M19) | Defeito | Pequeno | Stub de skills/goals + ordenação |

Nenhuma destas exige redesenho de arquitetura. As que são "nova arquitetura" (deep/dark web)
estão marcadas BLOCKED e não foram simuladas.

---

## 20. Veredicto final

**VEREDICTO: A** — a LUNA está operacionalmente próxima de ser a IA pessoal primária para
trabalho local e offline, com lacunas concretas e delimitadas. Não substitui ainda uma IA com
web ao vivo para perguntas que exijam a internet.

### FACTO CONFIRMADO
- Ciclo do agente, policy de risco, gate de conclusão honesto: a funcionar (4933 testes).
- Memória tipada com proveniência, confiança e validade temporal: a funcionar (162 pontos;
  add/search/forget exercitados).
- Skills procedurais com reutilização e injeção com fence: a funcionar (prova via teste L1).
- `data_query` (DuckDB SELECT read-only) e `doc_read`: a funcionar (receita=64; markdown
  parseado).
- Routing determinístico, broker, catálogo com fallback offline: a funcionar.
- Alteração desta sessão (nudge data_query/doc_read no planner): aplicada, verificada, zero
  regressões.

### NÃO PROVADO
- Investigação web ao vivo: ausente (sem provedor registado).
- RAG sobre documentos localmente: coleção `kb_hybrid` ausente e rerank 8091 em baixo;
  devolve vazio honesto.
- Que a seleção do modelo de segurança atinja o PRIMARY `cy4k` no runtime completo: não; atinge
  o SECONDARY da mesma cadeia.

### LIMITAÇÕES
- Deep/dark web: BLOCKED por ausência de isolamento seguro.
- Geração de Office binário: MISSING (caminho `openpyxl` morto).
- Dois testes com lacuna de isolamento e um flake de ordenação (todos pré-existentes).

### DECISÕES (para o utilizador)
1. Seleção do modelo de segurança: aceitar o SECONDARY `Foundation-Sec-8B-Instruct` no caminho
   de runtime, ou forçar o PRIMARY `cy4k`? É routing de modelo material; não alterado
   autonomamente.
2. RAG local: subir o serviço de rerank (8091) e indexar/ligar `kb_hybrid`, ou manter o RAG no
   servidor remoto UM790Pro?
3. Pesquisa web: registar um provedor (local ou API) para fechar a lacuna MISSING.

### ESTADO FINAL
A LUNA é, hoje, uma IA pessoal local-first operacional para código, dados, documentos,
memória e análise, com um gate de honestidade que prefere UNCERTAIN a fingir. As três lacunas
que a separam de substituir um assistente com web (pesquisa web, corpus RAG local, isolamento
deep/dark) são aditivas ou operacionais, não arquiteturais, exceto o isolamento deep/dark que
está corretamente marcado BLOCKED. Veredicto A.

---

## 21. Estado corrente 2026-10-07 (supersede as secções 19 e 20)

As secções 19 e 20 são o retrato de 2026-10-06. O bloco de conclusão de 2026-10-07 fechou
duas das três lacunas não-BLOCKED e os defeitos de isolamento de teste. O que esta secção diz
é o estado verificado hoje; onde divergir das secções 19/20, **esta prevalece**.

### Lacunas: estado reavaliado

| Lacuna (secção 19) | Estado 2026-10-07 | Prova |
|---|---|---|
| Provedor de pesquisa web | **FECHADA (opt-in)** | `osint-searxng` em 127.0.0.1:8888 (podman), API JSON a responder; `tests/test_web_research_e2e.py` corre sem skip |
| Corpus RAG local + rerank | **FECHADA** | `kb_hybrid` green, 25703 pontos / 53677 vectores; `luna-rag-sparse` (8092) e `luna-rag-rerank` (8091) active |
| Isolamento deep/dark web | BLOCKED (inalterado) | Continua sem infraestrutura de isolamento; não simulado |
| Seleção PRIMARY do modelo de segurança | **FECHADA: não era decisão, é placement por memória** | A queda de PRIMARY para SECONDARY é função **pura** da memória disponível (`cy4k` PRIMARY pede 29 GB, `Foundation-Sec-8B` SECONDARY pede 9 GB) e nunca sai da cadeia SECURITY. Está formalizada e testada em `tests/test_broker.py::test_security_placement_primary_vs_secondary_by_memory` (folga → PRIMARY SELECTED; RAM apertada → downgrade legítimo; nada cabe → falha VISÍVEL, nunca escolha às cegas), e `test_runtime_uses_forced_cap_from_context` fixa o snapshot para testar a intenção de routing, não a RAM do runner. `cy4k:latest` está instalado (12 modelos no Ollama local, verificado) |
| Geração Office binária | **FUNCIONAL nesta máquina** | `openpyxl` 3.1.5 e `python-docx` 1.2.0 estão instalados **pelo pacman desde 2026-08-10, como dependências do `sherlock`/`spiderfoot`**, não por decisão da LUNA. Continuam a ser dependências opcionais: `tests/test_doc_sheet_write.py` e `tests/test_doc_read_xlsx_formulas.py` correm sem skip (20 testes), e a ausência continua coberta por `test_sheet_write_without_openpyxl`, que força o `ImportError` |
| Caminho `openpyxl` morto em `_doc_read` | **Reclassificado: não é defeito** | `agent/tools.py:1607-1621` é dependência opcional com degradação honesta (erro nomeia a dependência em falta), não código morto a remover |
| Isolamento de teste (L1, M19) | **CORRIGIDA** | `tests/conftest.py` (fixture autouse que restaura `agent.runtime` por teste) + `tests/test_memory.py` (teardown que já não engole falhas) |

### Pesquisa web: fechada, mas com saída de dados por desenho

`AI_WEB` mantém-se **opt-in explícito** (`AI_WEB=0` por omissão, `agent/config.py:192`). Com
ele a 0 as tools web são EXTERNAL e passam pela policy. Esta é a única capacidade da LUNA que
envia dados para fora da máquina em runtime: uma query ao SearXNG sai para os motores a
jusante. Os serviços RAG, pelo contrário, **não têm rede nenhuma**: correm com
`PrivateNetwork=yes` e recebem o socket de escuta por activação de socket (fd 3), o que foi
verificado em execução (`/proc/<pid>/net/dev` só mostra `lo`, e qualquer destino externo dá
`ENETUNREACH`). A primeira versão destas units usava `IPAddressDeny=any`, que numa unit de
**utilizador** é silenciosamente ignorado (o filtro IP precisa de um programa BPF que só o
gestor de sistema instala; o journal diz «unit configures an IP firewall, but not running as
root»). Isto foi confirmado empiricamente: uma unit transitória com essas directivas abriu uma
ligação TCP para fora sem obstáculo. Quem herdar este repositório não deve reintroduzi-las a
pensar que protegem algo.

### RAG local: fidelidade é requisito, não detalhe

O corpus foi reconstruído **localmente** a partir do snapshot preservado; o UM790Pro não foi
tocado. Os dois serviços que lá corriam vivem agora em `services/rag/rag_server.py`
(stdlib + fastembed) como units systemd de utilizador. A identidade dos modelos está fixada
porque trocá-la **falha em silêncio**: os índices sparse são hashes mmh3 do token stemmed, por
isso outro stemmer devolve zero resultados sem erro, e os scores do rerank são logits contra os
quais `_MATCH_SCORE_THRESHOLD = 0.0` está calibrado. `tests/test_rag_services_contract.py`
tranca as impressões digitais medidas no UM790.

### Veredicto revisto

**VEREDICTO: A.** O que ainda limita a letra é **uma** coisa, e é arquitetural: o isolamento
deep/dark (BLOCKED, sem infraestrutura, não simulado). A antiga segunda razão — a selecção
PRIMARY do modelo de segurança — não era uma decisão pendente: é placement por memória,
determinístico e testado (ver a tabela). O que mudou é que a LUNA deixou de depender de um
servidor externo para RAG e deixou de ser cega à internet quando o dono a autoriza. Suite
completa no fecho
(`python3 -m pytest -q`, 2026-10-07): **5045 passed, 1922 subtests, 0 skipped, 0 falhas** em
241 s.

Nota sobre os «18 skipped» que corridas anteriores deste mesmo dia relataram, e que levaram a
atribuí-los a uma decisão de não instalar `openpyxl`: **eram artefacto do interpretador usado**,
não do sistema. Com o `python3` do sistema (3.14.7) não há skip nenhum; com o venv 3.12 do
serviço RAG, que não tem `openpyxl` nem `python-docx`, os mesmos 20 testes dão
`OK (skipped=18)` — reproduzido nos dois sentidos. A suite deve correr com o `python3` do
sistema; o venv de `services/rag/` é só para os serviços.

### Nota de método: a revisão adversarial achou defeitos nas próprias correcções

Quatro, todos com a mesma forma — defesa escrita, teste a passar, vector aberto. O pior:
`"application/json" in cabeçalho` dava 200 a `Content-Type: text/plain; x=application/json`,
cuja essência é `text/plain` e portanto CORS-safelisted, o que anulava por completo a defesa
contra pedidos vindos do browser do dono. Os outros três: o tecto de leitura de 8 MiB tinha
ficado só no `_post` de `agent/knowledge.py` e não no `_get`; `int(Content-Length)` estava fora
do `try` e um valor não numérico fechava a ligação sem resposta; e `Host: localhost:8092@evil`
passava. Corrigidos e verificados em execução; detalhe em `.claude/NOTAS.md`. A conclusão
transferível é que o teste tem de conter a tentativa de contorno, não a versão fácil.

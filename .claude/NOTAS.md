# NOTAS — Luna

## 2026-09-23 · M36.2: prova determinística de conteúdo (por committer)

**Dívida fechada.** Requisitos `kind=content` eram detectados e ficavam sempre
UNPROVABLE: não havia produtor de evidência nem padrão correspondente. Passam a
ter via de prova para três regras decidíveis sem LLM — `min_lines:N`,
`min_sections:N` (só markdown), `has_section:<slug>` (só markdown).

**Invariantes não óbvios:**

- **A arquitectura já previa a extensão.** Não foi preciso tocar em
  `completion_gaps()` nem em `gate_completion()`: basta `requirement_criterion`
  devolver critério não vazio e a maquinaria M36.1 trata UNPROVEN/VERIFIED
  sozinha. `_PROVA_POR_REQUISITO` exige as duas pontas — produtor em
  `validation.py` e padrão em `verification._classify_criterion` — e é isso que
  define a cobertura.
- **Paridade de redacção.** `establish_goal` aplica `redact_secrets` ao `text`
  do requisito ANTES de `requirement_criterion`. `content_obligations` tem de
  aplicar o mesmo, senão o id da regra no critério e no check divergem e a
  evidência nunca casa.
- **Ilegível ≠ errado.** Ficheiro ausente, binário, fora do workspace ou grande
  de mais **não emite check nenhum**, só uma limitação: `validate()` transforma
  qualquer `ok=False` em FAIL, e isso inventaria uma refutação a partir de uma
  limitação do leitor. A ausência já é refutada pelo check `entregavel:<alvo>`,
  que é o pré-requisito, e cai no ramo "pré-requisito falhado" → FAILED.
- **`check:conteudo:` entrou em `_ORIGEM_EXACTA`** por duas razões ao mesmo
  tempo: nomeia um ficheiro (`RELATORIO.md` ≠ `RELATORIO.md.bak`) e nomeia uma
  regra depois do `#` (`min_lines:3` não é provado por `min_lines:30` nem por
  `has_section:riscos`). A fronteira `#` é a mesma de `_origin_root`, por isso
  duas regras do mesmo ficheiro continuam a contar como UMA raiz — é a verdade:
  quem as observou foi a mesma leitura.
- **`invalidate_changed_content` compara sha, não tempo.** O TTL de `is_stale()`
  não serve aqui: reescrever um ficheiro demora menos do que qualquer TTL, e sem
  isto bastava provar com o ficheiro certo e reescrevê-lo a seguir. Corre no
  runtime entre `gather_evidence` e `verify_goal`.
- **A regra tem de cobrir a cláusula INTEIRA, e a cobertura é medida.** A
  primeira versão devolvia a primeira regra que casasse («pelo menos 3 linhas e
  a secção Riscos» → `min_lines:3`) e o requisito ficava COVERED com meia
  prova: qual das obrigações sobrevivia era decidido pela ordem das regras
  escrita no código. Agora `_regras_atomicas` devolve todas as regras COM O
  INTERVALO que consomem, e `content_rule` exige que cada SÍTIO de obrigação
  (`_SITIOS_DE_OBRIGACAO`) intersecte o intervalo de alguma. Sobra um sítio por
  cobrir → `""`, UNPROVABLE, com o texto da obrigação inteiro. Cai daqui, sem
  caso especial nenhum: cardinalidade distributiva, formato nomeado,
  `exactamente N`, `pelo menos 0`, segunda secção por coordenação.
- **A regra composta vai por ordem canónica** (`sorted`, separador `+`). A
  identidade do critério é a identidade da obrigação: se a ordem das frases a
  mudasse, a evidência de uma corrida não casava com o critério de outra. `+`
  passa em `[^\]\s]+` de `_CONTEUDO_DECLARADO` e não é tocado por `_INJECTION`.
- **Captura de nome de secção: até 4 palavras, a parar em `_FIM_DE_NOME`.** Um
  só token PROVAVA MENOS do que o pedido declarava — «secção de riscos
  operacionais» virava `has_section:riscos`, satisfeito por «# Riscos». A razão
  original para truncar («Riscos e a secção Mitigações» virar uma regra
  insatisfazível) resolve-se onde pertence: a captura pára na palavra que abre
  outra cláusula, e `_SECCAO_COORDENADA` declara a segunda secção como sítio
  por cobrir, o que torna o requisito UNPROVABLE em vez de meio-provado.
- **`has_section` CONTÉM, não «começa por».** «Riscos» está em «Análise de
  Riscos» e em «Riscos residuais»; responder FAILED a qualquer um deles era
  converter uma limitação do matcher numa refutação. Comparação por sequência
  CONTÍGUA de palavras inteiras normalizadas: «Riscos Operacionais» não é
  satisfeito por «Riscos», nem «Riscos» por «Riscoso».
- **`min_lines` é TRI-ESTADO e assimétrico de propósito.** Contar linhas não
  vazias é a contagem generosa para PROVAR e a severa para REFUTAR: usá-la nos
  dois sentidos refutava um documento completo com linhas em branco pelo meio,
  por uma convenção de contagem que o pedido nunca fez. VERIFIED ⇔ não vazias
  ≥ N; FAILED ⇔ nenhuma linha escrita, ou `len(texto.split("\n")) < N`; entre
  os dois, `None`. `None` **não é um estado novo**: `content_checks` não emite
  check e acrescenta uma limitação — o caminho já usado para a fonte ilegível —
  e o requisito fica UNPROVEN. Nunca `ok=None` num check, que `validate()`
  transformava em FAIL.
- **`min_lines:0` não existe.** É satisfeito por um ficheiro vazio: uma prova
  vacuamente verdadeira. `_regras_atomicas` não a produz (o sítio fica por
  cobrir → UNPROVABLE) e `_cardinal` levanta se um id forjado lá chegar.

**Continua UNPROVABLE (e está certo):** cardinalidade distributiva («uma linha
por ficheiro»), formato nomeado («no formato CSV»), secções em não-markdown.

**Armadilha reparada:** `test_m35_requirements.py` fazia `del
_PROVA_POR_REQUISITO["content"]` num `finally`; agora que a entrada existe por
omissão, isso apagava a via de prova para todos os testes seguintes do processo.

## 2026-09-23 · M19: rc=1 deixa de ser falha do passo

**Problema medido (M35, 3 corridas).** `pytest` vermelho fazia o passo `run`
falhar, entrava na Failure Intelligence como `UNKNOWN`, gastava `RESEARCH` à
primeira ocorrência e `ESCALATE` à segunda, e `ESCALATE` chama
`hierarchy.node_failed`. Um teste vermelho esperado matava o nó.

**Causa raiz.** O contrato `ToolSpec.run -> (ok, out, err)` deita fora o
returncode. Sem ele, rc=1 (testes vermelhos), rc=2 (erro de recolha), rc=4
(usage error) e rc=5 (nenhum teste) são indistinguíveis — o stderr está vazio
em três dos quatro. Consequência: todos colapsavam na mesma `cause_key`
`run:UNKNOWN:` e partilhavam o mesmo orçamento de reparação.

**Decisão.** O returncode viaja pelo canal estruturado de M26.1
(`ctx.emit("process_result", ...)` em `tools.py::_run`), o runtime drena-o em
`runtime.py` para `step.exit_code` **antes** do `if ok`, e o campo é aditivo em
`Step` (checkpoints antigos rehidratam com `None`). O contrato `ToolSpec` não
mudou — foi essa a razão de escolher o canal estruturado em vez de alargar o
tuplo de retorno.

**Invariantes a não partir:**

- `step.exit_code is None` significa "não houve processo" ou "não se sabe".
  **Nunca 0**, que significa sucesso.
- `process_result` é filtrado antes de `_wire_multimodal()`. O pipeline de media
  declara-se ponto único de entrada de media no estado epistémico e um
  returncode não é observação multimodal.
- `cause_key()` calcula o sufixo `exit<N>` **internamente**. Se um dos quatro
  call sites o calculasse por fora, `record_repair_attempt()` gravaria uma chave
  e `select_repair()` leria outra, e `attempts` ficava em zero para sempre.
- A porta de rc=1 (`_is_red_test_result`) exige **quatro** condições:
  `exit_code == 1`, `step.error` vazio, `is_probe_step()`, e `pytest`/`py_compile`
  em **posição de programa** (`_PROBE_INVOCATION`). A quarta existe porque
  `is_probe_step()` casa a substring "pytest" em qualquer posição — sem ela,
  `pip install pytest-xdist` a falhar (o pip escreve erros em stdout, logo rc=1
  com stderr vazio) era engolido para sempre, sem diagnóstico nem escalonamento.
  `is_probe_step()` **não** foi alterada: a condição extra vive só nesta porta.
- A precedência de falhas já classificadas é preservada pela condição
  `step.error` vazio: um pytest morto por `[REMOTE_FAILED]`, RESOURCE ou timeout
  traz texto no stderr e continua REMOTE/RESOURCE/INFRASTRUCTURE.

**Efeito lateral consciente.** `runtime.py:1527` passa `max(attempts_by_cause
.values())` a `localise_failure()`. Com as chaves separadas por exit code, esse
máximo cresce mais devagar, logo a localização de falha sobe de nível mais
tarde. É intencional: causas distintas não devem partilhar orçamento.

**Deliberadamente por corrigir:** `runtime.py:753`; planner a devolver JSON
vazio; replans; verification incremental; semântica de `RESEARCH` (continua a
ser um no-op que só gasta uma tentativa).

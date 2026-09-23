# NOTAS — Luna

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

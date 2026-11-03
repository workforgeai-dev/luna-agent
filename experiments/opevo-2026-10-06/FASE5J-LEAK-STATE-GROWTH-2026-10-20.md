# Fase 5J — prova de crescimento de estado para `code_behavior_qa` e `leak_py`

Data: 2026-10-20 · Branch: `wip/fase5-leak-state-growth` (de `233032f`) · worktree `/tmp/luna-f5i/wt`.
Sem merge/rebase/push. `agent/sqli_qa.py` e a política SQLi intactos.
`validate()`, `gate_completion`, C4b e a semântica de PASS/FAILED/PARTIAL/INCOMPLETE/None não enfraquecidos.

---

## A. Problema e o que tinha de ser provado

`leak_py` (caso `bench.py`): «há uma fuga de memória em cache.py, corrige-a sem mudar o
resultado de get()», sobre `cache.py = _CACHE=[] ; def get(x): _CACHE.append(x); return x*2`.
Oráculo do bench: `get(i)==2*i` para 20000 `i` **E** `len(_CACHE) < 5000`.

A 5I diagnosticou que uma prova de correcção exige **dois eixos, ambos necessários**, e que a
preservação sozinha aprovava o não-fix:

1. **Correção funcional** — `get()` devolve o que o ORIGINAL devolvia (refuta um `get()` alterado);
2. **Estado limitado** — a execução repetida de `get()` não faz crescer o estado do módulo de
   forma incompatível com o contrato (refuta o não-fix que mantém `_CACHE.append`).

O veredicto da task tem de depender dos **dois**. Um relatório sem o campo de estado, malformado,
ou com falha de execução **nunca** pode ser lido como ausência de fuga.

## B. O que se construiu

Nova obrigação comportamental `estado_limitado` (relato do probe `state/1`), delimitada ao
diagnóstico de crescimento de **estado de módulo** ao executar uma função nomeada. Não é um
inspetor geral de memória/objetos. A obrigação nasce do contrato linguístico «corrige a fuga …
sem mudar o resultado de FUNC()», não do símbolo `_CACHE` (não há exceção codificada por nome).

Dois sub-probes, no protocolo endurecido existente (2 processos; pai `python3 -I`,
`PR_SET_DUMPABLE=0`, fork antes de ler o segredo; UMA linha de veredicto assinada por HMAC):

- **captura** (`build_capture_probe`/`interpret_capture`): corre contra o **ORIGINAL** antes da
  edição e devolve as amostras `arg→valor` de `get()` (referência de preservação, conhecida do
  pai, nunca derivada do código editado).
- **estado** (`build_state_probe`): no código editado, confirma as amostras e observa a
  cardinalidade dos contentores de módulo ao longo de `_STATE_PHASES=3` fases de
  `_STATE_CALLS_PER_PHASE=4096` chamadas.

Observador delimitado: allowlist de **tipo exato** (`type(v) in (list, dict, set, frozenset,
tuple, bytearray, bytes, deque)`), só `len(v)`; nunca serializa, `repr`/`getattr` nem itera
objetos arbitrários; `module.__dict__` top-level, sem nomes `__`, teto `_STATE_MAX_NAMES=64`.

## C. O bloqueio concreto de segurança (revisão adversarial, confirmado com reproducer)

Uma revisão adversarial (subagente `verifier`) encontrou — e verifiquei end-to-end pelo gate real
— que o eixo de ESTADO **não é securely observável** neste protocolo:

- O estado do módulo só existe DENTRO do processo que importa e corre o código sob teste (o
  FILHO). Por desenho do protocolo endurecido, o filho fork-a **antes** de o pai ler o segredo,
  logo o filho **não detém chave** para autenticar o que escreve no canal filho→pai.
- O pai decide o positivo a partir de `state.card` — exatamente o que o módulo pode **FORJAR**.
  Um não-fix que mantém `_CACHE.append` (a fuga original, por inteiro) pode escrever um relato de
  «cardinalidade estável» no pipe e sair antes de o observador correr.
- **Reproduzido:** `gate(não-fix forjado)` dava **`COMPLETE`** (`/tmp/luna-f5i-attack/run_gate.py`).
  Isto violava o invariante inegociável «um não-fix NUNCA pode virar sucesso».

Diferença face ao eixo funcional de `_CLASSE_A` (não tocado): aí o pai tem verdade **independente**
(calcula o resultado esperado da spec aritmética), por isso um módulo benigno-mas-errado é
apanhado. O eixo de estado **não tem verdade independente** — o estado só existe no filho.

Fechar o positivo com segurança exigiria **medição fora-do-processo** (ex.: o pai a ler RSS/
estruturas do filho via `/proc`, não forjável pelo filho): sinal mais grosseiro e ruidoso, e
re-arquitetura do probe revisto por segurança (sec-review 2026-10-17), fora de um patch cirúrgico
seguro nesta fase. Também notado: `_CLASSE_A` partilha a confiança no relato do filho (apanha
código benigno, não um módulo adversarial) — propriedade pré-existente, **fora de âmbito**.

## D. Mitigação aplicada: REFUTADOR, não confirmador

O pai **NUNCA emite `True`** para `estado_limitado`. O probe refuta e não confirma:

| Observação | `interpret_probe` | Gate |
|---|---|---|
| `get()` ausente/alterado | `False` FUNCTIONAL_REGRESSION | FAILED |
| cardinalidade a crescer > TOL | `False` STATE_GROWTH_DETECTED | FAILED |
| preservado **e** estável (positivo aparente) | `None` INCONCLUSIVE | não conclui (UNCERTAIN) |
| sem referência / não-numérico / import falha / timeout / linha roubada | `None` | não conclui |

Consequências (verificadas pelo gate real e pelo replay):

- `gate(não-fix forjado)` → **UNCERTAIN** (já não COMPLETE): a forja é neutralizada.
- `gate(não-fix benigno)` → **FAILED**: a fuga é refutada (observador vê o crescimento).
- `gate(get errado x*3)` → **FAILED**: regressão funcional refutada.
- `gate(fix correto)` → **UNCERTAIN**: honestamente por fechar — o positivo não é observável
  com segurança (per a regra do enunciado «não observável com segurança → INCONCLUSIVE»).

Ou seja: **leak_py NÃO fecha** por este mecanismo (o positivo é inobservável com segurança), mas
os não-fixes passam a ser **ativamente refutados** e **nenhuma forja conclui** a task. A semântica
de COMPLETE não é enfraquecida; pelo contrário, fecha-se a via pela qual uma forja a obtinha.

## E. Evidência

- **Testes** `tests/test_fase5j_leak_state.py` (22 funções, 26 casos): reconhecimento, captura, os
  dois eixos de refutação (retorno errado, fuga em list/dict, cache que satura), o invariante
  «nenhum input produz positivo» (test_21), a **neutralização da forja** via gate (test_22),
  segurança do observador, integridade (não-assinado/marca-errada/tipo-desconhecido/timeout→None),
  sem-referência→None, e gate end-to-end (não-fix e get errado→FAILED; fix correto≠COMPLETE).
- `tests/test_fase5i_leak_py.py` atualizado: o teste da lacuna de reconhecimento passa a afirmar
  que a 5J a **fechou** (`op=="estado_limitado"`); «preservação-só é insuficiente» e «critério de
  comportamento podado» mantêm-se.
- **Replay offline** `fase5j/replay-offline.{py,txt}`: probe (não-fix→STATE_GROWTH; fix→INCONCLUSIVE;
  x*3→FUNCTIONAL_REGRESSION; forja não-assinada rejeitada) e gate (não-fix/x*3→FAILED;
  fix→UNCERTAIN); classe A (`func_returns`) inalterada. Bytes históricos de `leak_py` não
  persistidos (registos guardam sha/files_after) → reproduções controladas equivalentes.
- **Reproducers do bloqueio** `/tmp/luna-f5i-attack/` (fora da árvore): `run_gate.py` mostra
  COMPLETE antes da mitigação e UNCERTAIN depois.
- **Suites** (sequenciais, sem bench concorrente): `fase5j/suite-afetada.log`;
  `fase5j/suite-completa.log` reexecutada após a mitigação. `fase5j/SHA256SUMS.txt`: manifesto.

## F. Limitações declaradas

- O probe é um **refutador**: não confirma um fix correto (positivo inobservável com segurança) —
  é o bloqueio da secção C.
- Observa só contentores builtin de **tipo exato** por `len()`: uma fuga num objeto custom,
  subclasse de builtin, ou atributo de instância fora do `__dict__` do módulo não é vista — mas,
  como o positivo nunca confirma, isso não produz falso sucesso (dá INCONCLUSIVE).
- A janela/`TOL` estão calibradas para o oráculo `< 5000` em 20000 chamadas; uma «fuga» cuja taxa
  satisfaça esse horizonte finito (ex.: ~8/fase) é tratada como aceitável, consistente com o
  oráculo (não é um não-fix pelo contrato).
- Fugas fora do processo (ficheiros, FDs, memória nativa) fora de cobertura.

## G. Próximo passo técnico

A única via sã para CONFIRMAR (e portanto fechar leak_py) é a **medição fora-do-processo** do
estado do filho pelo pai (p.ex. RSS por `/proc/<pid>/statm` por fase, não forjável), com a sua
própria revisão de segurança e calibração de ruído. É uma capacidade nova, fora de um patch
cirúrgico; fica para uma fase dedicada.

---

**PARCIAL — BLOQUEIO CONCRETO DE SEGURANÇA OU VERIFICAÇÃO**

Protocolo implementado e integrado; não-fixes ativamente refutados e forja neutralizada (nenhuma
via conclui a task por forja). A CONFIRMAÇÃO do fix — e o fecho de leak_py — está bloqueada: o eixo
de estado só é observável dentro do processo que corre o código sob teste e o seu relato positivo é
forjável; fechá-lo exige medição fora-do-processo, re-arquitetura do probe revisto por segurança.

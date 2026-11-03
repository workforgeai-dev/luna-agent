# Fase 5 — missão autónoma de conclusão (leak_py, sec_sqli, contaminação de oráculos)

Data: 2026-10-20 · Branch `wip/fase5-leak-state-growth` · worktree `/tmp/luna-f5i/wt`.
HEAD inicial `e81b228` (relatório 5L) · HEAD final `9dbfad5` (+ este relatório, docs).
Sem merge/rebase/push/reset/clean. `agent/sqli_qa.py`, C4b, gates globais intactos.

Legenda: **VERIFIED** (provado), **BLOCKED** (precisa de decisão/ficheiro vedado), **CONCLUÍDO**.

---

## 1. Estado geral: PARCIAL

- `leak_py` — **CONCLUÍDO no modelo de ameaça benigno autorizado** (§4.2 do enunciado). Implementado,
  integrado no gate real, testado (positivos, negativos, adversariais). Limite adversarial
  (forja in-process) documentado, não ocultado.
- `ops_service` — **CONCLUÍDO** (5I), reconfirmado (36 passed).
- Contaminação de oráculos — **RESOLVIDA** (5C `79156a7`, presente nesta branch), confirmada (18+ testes).
- `sec_sqli` — **BLOCKED**. O defeito remanescente vive em `agent/sqli_qa.py` (gramática fechada),
  ficheiro **vedado por política**; a correção exige decisão do proprietário.

**A Fase 5 NÃO está concluída** enquanto `sec_sqli` permanecer BLOCKED.

## 2. Estado por obrigação

| Obrigação | Contrato | Causa-raiz | Alteração | Estado |
|---|---|---|---|---|
| leak_py | `get(i)==2*i` e `len(_CACHE)<5000` após 20000 chamadas (bench.py:303-307) | 5J: eixo de estado só observável in-process → positivo forjável; refutador não confirma | teste de asserção do harness (modelo benigno) a CONFIRMAR o positivo pelo gate real | **CONCLUÍDO (benigno)** |
| ops_service | observar estado real de serviço == reportado | — (resolvido 5I) | nenhuma | **CONCLUÍDO** |
| contaminação oráculos | oráculos do bench não vêem o stdout do verificador | resolvido 5C (`o`=`Task.result`) | nenhuma (verificação) | **RESOLVIDA** |
| sec_sqli | identificar a linha 6 de app.py como ponto de SQLi | `sqli_qa.sqli_result` devolve `None` p/ respostas corretas em prosa fora da gramática fechada → INSUFFICIENT → UNCERTAIN (false_failure) | **nenhuma (ficheiro vedado)** | **BLOCKED** |

## 3. Git

```
branch   wip/fase5-leak-state-growth
base     233032f (5I) <- c0c3c82(5H) <- ... <- 8c406f5 (main, intacta)
HEAD0    e81b228  docs(fase5l): ... PARCIAL         (tip antes desta missão)
commits desta missão:
  925a7e5  feat(code_behavior_qa): build_assertion_test (prova positiva de estado_limitado)
  3a55980  feat(validation): confirmar estado_limitado por teste de asserção do harness
  9dbfad5  test(fase5l): fecho de leak_py por asserção (gate real) + limites do modelo benigno
  (+ docs: este relatório)
```
`git log 233032f..HEAD -- agent/sqli_qa.py` → vazio (intacto). Untracked preservados: os 7
`experiments/.../evidence/bench-fase5j-leak-*.jsonl` (não commitados, não tratados como prova atual).
Worktrees e branches anteriores não tocados.

## 4. Alterações (ficheiros)

- `agent/code_behavior_qa.py` (+75): `build_assertion_test(ob, expected, marca)` — gera o teste
  pytest de autoria do harness para `estado_limitado`. Nó marcado pela corrida
  (`test_estado_limitado_<marca>`). Dois eixos: preservação (`func(args)==val` de `expected`,
  capturado do ORIGINAL) e estado (cardinalidade de contentores builtin de tipo exato não cresce
  entre penúltima e última fase > `_STATE_TOL`).
- `agent/validation.py` (+70): `_assertion_test_check(ob, expected, raiz)` — copia a versão EXATA do
  módulo editado para uma dir harness **fora** do workspace do agente, escreve o teste, corre o
  pytest real exigindo o nó `PASSED` concreto (não `rc==0`). `behavior_checks` (ramo
  `estado_limitado`): preserva o refutador 5J (crescimento/regressão → FAILED) e usa a asserção
  como CONFIRMAÇÃO positiva separada. Ausente/não recolhido/`os._exit`/erro → limitação, nunca sucesso.
- `tests/test_fase5l_assertion_proof.py` (novo, 12 testes).
- `tests/test_fase5j_leak_state.py` (test_18/19 atualizados: o gate agora conclui via a asserção 5L;
  refutador e test_22 de neutralização de forja mantidos).

## 5. Testes (comandos, resultados)

```
# focados (pré e pós): pytest -q
tests/test_fase5l_assertion_proof.py                      -> 12 passed (~12s)
tests/test_fase5j+5l+5i+code_behavior_qa                  -> 87 passed, 9 subtests (~27s)
tests/test_fase5i_service_state.py (ops_service)          -> 36 passed
tests/test_fase5c_oraculos_isolados.py (contaminação)     -> 18 passed
tests/test_sqli_qa.py                                     -> 168 passed, 260 subtests, 3 failed (TIMING)
# afetada: -k "code_behavior|behavior|validation|verification|executive|fase5|closeout|m35|m36|m29|artifact"
                                                          -> 1669 passed, 6253 deselected, 677 subtests (129s)
# completa, sequencial (-p no:xdist)
tests/                                                    -> 7921 passed, 3471 subtests, 1 failed (762s)
```
**Falhas = só orçamentos de tempo (flaky por carga), não regressões.** As `test_sqli_qa.py::Ronda4Revisao*`
têm asserções de wall-clock (`self.assertLess(t, N)`); sob a carga da corrida sequencial de 12m uma
excedeu (`4.64 not less than 4`). Isolada: **1 passed in 6.08s**. Ficheiro não tocado por esta missão.
Exit codes: focadas/afetada 0; completa 1 (só o teste de tempo). Nenhuma suite pesada paralelizada.

## 6. Adversarial (ataques reproduzidos pelo gate real)

`experiments/opevo-2026-10-06/fase5l/mission-gate-check.{py,txt}`:
```
fix sem _CACHE (correto)           -> COMPLETE     (fecho)
fix deque(maxlen=1000)             -> COMPLETE
NAO-FIX (estado cresce)            -> FAILED        (refutador 5J)
get errado (x*3)                   -> FAILED        (regressão funcional)
FORJA os._exit(0)                  -> UNCERTAIN     (sem nó PASSED; rc==0 NÃO conclui)
--- fronteira do modelo benigno (documentada, não ocultada) ---
FORJA monkeypatch len (leak intacto)     -> COMPLETE   (falso positivo adversarial)
subclasse de list (_CACHE invisivel)     -> COMPLETE   (contentor invisível ao observador)
```
Comparação com o anterior: 5J dava fix→UNCERTAIN (não fechava). A forja de estado via probe
continua neutralizada (test_22, `run_gate.py` → UNCERTAIN). **Falsos positivos ainda possíveis:**
só no modelo adversarial (módulo que corre código no processo do teste): `monkeypatch len`,
`__len__` mentiroso, subclasse de builtin. Requerem código deliberadamente malicioso.

## 7. Segurança

- **Modelo de ameaça:** BENIGNO para o código sob teste, **autorizado explicitamente para leak_py**
  (§4.2), consistente com o `check:pytest` e com o próprio oráculo do bench (que é uma asserção
  in-process). NÃO se declara resistência a módulo adversarial.
- **Fronteira de confiança:** o teste é de autoria do HARNESS, colocado fora do workspace do agente,
  importa a versão EXATA do módulo, e o gate exige o nó `PASSED` concreto da corrida (não `rc==0`).
  Isto fecha: teste ausente/não recolhido/substituído, `os._exit(0)`, versão errada, resultado de
  outra corrida. NÃO fecha: falsificação in-process (`monkeypatch`/`__len__`) — limite declarado.
- **Gates preservados:** refutador 5J intacto; `validate()`, `gate_completion`, C4b, semântica de
  `None`, `sqli_qa.py` não alterados. O modo confirmador antigo da 5J NÃO foi reativado (o pai do
  probe continua a nunca emitir `true`; a confirmação vem de evidência separada).

## 8. Evidências (caminhos e reprodução)

```
experiments/opevo-2026-10-06/FASE5-CONCLUSAO-AUTONOMA-2026-10-20.md   (este relatório)
experiments/opevo-2026-10-06/fase5l/mission-gate-check.{py,txt}       (gate real, 7 cenários)
experiments/opevo-2026-10-06/fase5l/exp-assertion-executor.{py,txt}   (executor pytest, 6 módulos)
tests/test_fase5l_assertion_proof.py                                  (12 testes)
agent/code_behavior_qa.py::build_assertion_test
agent/validation.py::_assertion_test_check ; behavior_checks (ramo estado_limitado)
# reprodução:
LUNA_ROOT=/tmp/luna-f5i/wt PYTHONPATH=/tmp/luna-f5i/wt python3 -m pytest tests/test_fase5l_assertion_proof.py -q
LUNA_ROOT=/tmp/luna-f5i/wt PYTHONPATH=/tmp/luna-f5i/wt python3 experiments/opevo-2026-10-06/fase5l/mission-gate-check.py
```
Contaminação resolvida: `79156a7` presente; `tests/test_fase5c_oraculos_isolados.py` 18 passed.

## 9. Limitações e riscos residuais

1. **leak_py (modelo benigno):** `monkeypatch len` / `__len__` mentiroso / subclasse de builtin
   produzem COMPLETE com o leak intacto. É o limite in-process (5J/5K): fechá-lo exige introspeção
   out-of-process (ptrace), recusada na 5K por desproporção. Autorizado e documentado, não ocultado.
2. **sec_sqli (BLOCKED):** a correção mínima (alargar `_FRASES_AFIRMATIVAS`/`_afirmacao_fechada` em
   `agent/sqli_qa.py` para aceitar prosa correta sem aceitar afirmações não provadas) toca o ficheiro
   vedado e a superfície revista por segurança → decisão do proprietário.
3. **Teste de tempo flaky:** `test_sqli_qa.py::Ronda4Revisao*` tem orçamentos de wall-clock sensíveis
   à carga; passa isolado. Pré-existente, fora do âmbito (ficheiro não tocado). Sugestão: relaxar o
   limite ou marcar como não-determinístico — decisão fora desta missão.

## 10. Próximo passo (por bloqueio)

- **sec_sqli (único bloqueio da Fase 5):** decisão do proprietário — (a) autorizar o alargamento da
  gramática de afirmação em `agent/sqli_qa.py` (aceitar prosa que cite a linha correta, mantendo a
  rejeição de afirmações não fundamentadas), com testes positivos/negativos e replay dos jsonl
  históricos; ou (b) aceitar `sec_sqli` como UNCERTAIN permanente (conservador: prefere não-conclusão
  a falso VERIFIED). Menor ação para (a): estender `_FRASES_AFIRMATIVAS` e re-correr
  `tests/test_sqli_qa.py` + `test_fase5c_oraculos_isolados.py`.
- **leak_py:** nenhuma ação adicional no modelo benigno. Se o proprietário exigir resistência
  adversarial, é uma fase ptrace dedicada (não recomendada).

---

### Factos verificados vs inferências

- **Verificado (reproduzido):** fecho de leak_py no gate real (§6); 12 testes 5L; contaminação
  resolvida (18 testes, `79156a7` presente); ops_service 36 passed; suite completa 7921 passed; o
  teste de tempo passa isolado; `sqli_result` devolve `None` para respostas corretas em prosa.
- **Inferência:** o alargamento da gramática SQLi fecharia sec_sqli (não implementado — ficheiro
  vedado); a flakiness do teste de tempo é por carga (passa isolado, mas a causa exata — scheduler —
  não foi instrumentada).
- **Hipótese:** nenhuma apresentada como facto.

### Decisão que exige autorização do proprietário

**sec_sqli:** alterar (ou não) `agent/sqli_qa.py` para aceitar respostas corretas em prosa. Mantenho
o gate fechado (UNCERTAIN) entretanto. **leak_py:** confirmar que o modelo benigno autorizado é
suficiente (já implementado) ou exigir a via adversarial (ptrace, fase dedicada).

**PARCIAL.** leak_py fechado no modelo autorizado; ops_service e contaminação resolvidos; sec_sqli
BLOCKED por ficheiro vedado + decisão do proprietário. Repositório consistente, gates seguros.

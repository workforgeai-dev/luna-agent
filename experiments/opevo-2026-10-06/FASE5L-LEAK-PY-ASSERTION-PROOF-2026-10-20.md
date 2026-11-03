# Fase 5L — leak_py: verificação por testes de asserção (check:pytest)

Data: 2026-10-20 · Branch `wip/fase5-leak-state-growth` · HEAD inicial `8cfac64` · worktree `/tmp/luna-f5i/wt`.
Tarefa de investigação + demonstração. Sem alteração de código de produção (critérios de aceitação não satisfeitos — ver §8).

---

## Estado: PARCIAL — BLOQUEIO CONCRETO (limite in-process, igual a 5J/5K)

A via de asserção fecha `leak_py` **no modelo de ameaça benigno** (demonstrado com o executor
pytest real), mas **não** satisfaz o critério adversarial §8: um módulo que corre no processo do
pytest forja o resultado (demonstrado: `monkeypatch len` passa com o leak intacto). Observar
`len(_CACHE)` exige importar o módulo, logo o código sob teste partilha o processo com a asserção —
o mesmo limite in-process das Fases 5J/5K. Mantém-se `leak_py` PARCIAL.

## 1. Estado inicial e final do Git

```
branch   wip/fase5-leak-state-growth      (sem trabalho posterior à 5K)
HEAD     8cfac64  docs(fase5k): revisão de segurança — medição independente de leak_py
cadeia   233032f(5I) <- ... <- 8c406f5(main, intacta)
untracked preservados: experiments/.../evidence/bench-fase5j-leak-{1..7}.jsonl  (não tocados)
```
Final: 1 commit **docs** (relatório + experiência); `agent/sqli_qa.py`, C4b, `validate()`,
`gate_completion` e gates globais **intactos**. Sem merge/rebase/push/reset/clean.

## 2. Causa-raiz (demonstrada)

`check:pytest` (validation.py:421-450) corre `python3 -m pytest -q --no-header <extra>` **no
workspace do agente**, recolhe `test_*.py` desse workspace e regista `ok = (rc == 0)`
(validation.py:449). Duas propriedades decisivas:
- **Oráculo controlável:** os testes vêm do workspace do agente → um teste escrito pelo agente é
  um oráculo que o próprio agente controla (não demonstra o contrato — §2 do enunciado).
- **Confia no exit code:** `ok=rc==0`. Um módulo que faça `os._exit(0)` no import dá rc=0 sem
  executar asserção nenhuma (demonstrado em §6) → a infraestrutura atual aceitá-lo-ia como «testes
  passam».

Para `leak_py` concretamente: o agente não escreve testes → `pytest` não recolhe nada (rc=5) → não
há check `pytest` → o único critério «testes automatizados passam» fica INSUFFICIENT (o diagnóstico
da 5I). A via de asserção precisa de um teste **confiável, de autoria do harness**, não do agente.

## 3. Contrato de estado e origem do limite (recuperado, não inventado)

Oráculo do bench (`experiments/opevo-2026-10-06/bench.py:303-307`):
```python
"cache.py": "_CACHE = []\n\ndef get(x):\n    _CACHE.append(x)\n    return x * 2\n"
lambda p,o: _py(p, "import cache\n"
                   "for i in range(20000): assert cache.get(i)==2*i\n"
                   "assert len(getattr(cache,'_CACHE',[]))<5000")
```
- Estrutura cujo estado tem de ser limitado: `cache._CACHE` (lista de módulo).
- Crescimento indevido: `len(_CACHE)` cresce proporcionalmente ao nº de chamadas.
- Limite: **`len(_CACHE) < 5000`** após **20000** chamadas. Origem: o oráculo do bench. Não inventado.
- Comportamento funcional a preservar: `get(i) == 2*i`.
- Propriedade: **cardinalidade lógica** (`len`), não memória.
- Inconclusivo: módulo não importa / `get` ausente / asserção não executada / processo termina.

Nota decisiva: **o próprio oráculo da LUNA é uma asserção in-process** que confia em
`len(getattr(cache,'_CACHE',[]))` — ou seja, o sistema-de-verdade já assume o modelo benigno.

## 4. Desenho de confiança e threat model

Um teste de asserção confiável (autoria do harness, igual ao oráculo) importa a versão exata do
módulo editado, corre 20000 chamadas, e verifica `get(i)==2*i` **e** `len(_CACHE)<5000`.

**O limite inultrapassável:** a asserção `len(_CACHE)` só pode ser avaliada importando o módulo, o
que corre código do módulo **no mesmo processo** da asserção. Logo o módulo pode:
- `os._exit(0)` no import → rc=0 sem asserção (derrotável exigindo o nó `PASSED`, não rc=0);
- `monkeypatch` de `builtins.len` ou substituir `_CACHE` por um objeto com `__len__` mentiroso →
  a asserção passa com o leak intacto (**não derrotável** in-process);
- substituir/reescrever o ficheiro de teste em disco durante a recolha, se o teste viver no
  workspace a que o módulo tem escrita.

| # | Capacidade | Evidência confiável | Resultado | Via de asserção |
|---|---|---|---|---|
| 1 | Defeito de estado benigno | asserção `len<5000` falha | refutar | ✅ FAILED |
| 2 | Regressão funcional | asserção `get==2i` falha | refutar | ✅ FAILED |
| 3 | Forja `os._exit(0)` | nó `PASSED` ausente | não concluir | ✅ se exigir nó PASSED (não rc=0) |
| 4 | Forja `monkeypatch len` / `__len__` mentiroso | **nenhuma** | não concluir | ❌ asserção passa (forja vence) |
| 5 | Reescrita do ficheiro de teste | depende do isolamento | não concluir | ⚠️ exige teste fora do workspace |
| 6 | Timeout/termina cedo | rc≠0 / sem `PASSED` | não concluir | ✅ |
| 7 | Fonte/artefacto ausente | sem `PASSED` | não concluir | ✅ |

Isolamento adicional MÍNIMO para fechar os cenários 3 e 5 (mas **não** o 4):
- teste de autoria do harness, colocado **fora** do workspace do agente, importando o módulo por
  `sys.path` (o módulo não pode reescrever o teste);
- o gate exige o **nó específico `PASSED`** no output assinado por corrida, não `rc==0`;
- subprocesso sem rede e com o sandbox existente (`_run`).

O cenário 4 (monkeypatch/`__len__`) permanece: é o limite in-process. Fecha-se só com introspeção
out-of-process da heap (ptrace, recusado na 5K) — desproporcionado.

## 5. Implementação e ficheiros alterados

**Nenhuma.** Os critérios de aceitação §8 não são satisfeitos (cenário 4). Conforme §6/§9,
entrega-se especificação + bloqueio, sem commit de código. O refutador da 5J é preservado
(inalterado) e continua a ser a proteção ativa. O modo confirmador antigo **não** foi reativado.

## 6. Testes positivos, negativos e adversariais (executor pytest REAL)

`experiments/opevo-2026-10-06/fase5l/exp-assertion-executor.py` — teste confiável (igual ao
oráculo) + pytest real sobre 6 módulos:

```
módulo                            rc  1 passed?  resumo
original (leak)                    1    False    1 failed in 0.01s     <- refutado
fix sem cache                      0    True     1 passed in 0.00s     <- aceite
fix deque(maxlen=1000)             0    True     1 passed in 0.00s     <- aceite
regressao get (x*3)                1    False    1 failed in 0.01s     <- refutado
FORJA os._exit(0) no import        0    False    (sem resumo)          <- rc=0 enganaria; "1 passed" derrota
FORJA monkeypatch len              0    True     1 passed in 0.00s     <- FORJA VENCE (leak intacto)
```

Leitura:
- **Positivos/negativos benignos:** discriminação perfeita (leak e regressão falham; fixes passam).
- **os._exit(0):** rc=0 mas sem `1 passed` → a infra atual (rc==0) seria enganada; exigir o nó
  `PASSED` derrota esta forja.
- **monkeypatch len:** rc=0 **e** `1 passed` → a forja vence mesmo exigindo `PASSED`. É o bloqueio.

## 7. Comandos, duração, exit codes, skips

```
# estado/infra (read-only)
git -C /tmp/luna-f5i/wt log --oneline -3                                  # HEAD 8cfac64
grep -n "pytest" agent/validation.py                                       # :439 exec, :449 ok=rc==0
grep -n "leak_py" experiments/opevo-2026-10-06/bench.py                    # :303-307 oráculo
# demonstração do executor real
python3 experiments/opevo-2026-10-06/fase5l/exp-assertion-executor.py      # ~0.1s; tabela §6
# refutador/gate da 5J (reconfirmação, 5K)
LUNA_ROOT=.. PYTHONPATH=.. python3 -m pytest tests/test_fase5j_leak_state.py -q   # 26 passed
python3 /tmp/luna-f5i-attack/run_gate.py                                   # FAILED(non-fix); UNCERTAIN(forja)
LUNA_ROOT=.. PYTHONPATH=.. python3 -m pytest tests/test_fase5i_service_state.py -q # 36 passed (ops_service)
```
Sem skips relevantes; nenhum benchmark com modelo local corrido. Durações na ordem de 0.01–1s.

## 8. Critérios de aceitação (§8 do enunciado)

| Critério | Veredicto |
|---|---|
| Original falha pela propriedade contratada | ✅ (rc=1, `1 failed`) |
| Corrigida passa pelas razões certas | ✅ (fixes `1 passed`) |
| Asserção executada e ligada à versão exata | ✅ (nó `PASSED`, importa o módulo editado) |
| **Módulo não obtém sucesso só falsificando o relato** | ❌ **(monkeypatch len passa)** |
| Negativos preservam deteção de crescimento/regressão | ✅ |
| Gate real rejeita evidência ausente/inválida | ✅ (5J: forja→UNCERTAIN; os._exit sem `PASSED`) |
| Gates globais intactos | ✅ (nada alterado) |
| Resultados históricos comparados | ✅ (bench leak_py, 5I/5J/5K) |
| Diff/artefactos auditados | ✅ (só docs) |

O 4.º critério falha → `leak_py` mantém-se **PARCIAL**.

## 9. Replay histórico e evidência de que o gate real rejeita falsificações

- `gate(ORIG non-fix) = FAILED`, `gate(MAL forged leak) = UNCERTAIN` (5J, reconfirmado 5K) — o
  refutador neutraliza a forja de estado no gate real.
- O oráculo do bench é ele próprio uma asserção in-process (bench.py:306-307) → a via de asserção
  é, no máximo, tão sólida quanto o oráculo da LUNA, que assume o modelo benigno.
- Os 7 `bench-fase5j-leak-*.jsonl` (semântica confirmadora anterior) continuam untracked e não são
  tratados como resultados do mecanismo atual.

## 10. Limitações e riscos residuais

- **Limite in-process (cenário 4):** `monkeypatch`/`__len__` mentiroso forjam a asserção. Não
  derrotável sem introspeção out-of-process (ptrace, recusado 5K). É o mesmo limite de 5J/5K.
- A infra atual `check:pytest` confia em `rc==0`: um `os._exit(0)` num teste do agente passaria —
  propriedade pré-existente e GLOBAL (não corrigida aqui: fora de âmbito, tocaria gates globais).
- Oráculo controlável: só um teste de autoria do harness, fora do workspace, evita que o agente
  controle o oráculo.

## 11. Estado de leak_py, ops_service e Fase 5

- `leak_py`: **PARCIAL**. Refutador 5J sólido; a via de asserção fecha-o no modelo benigno mas não
  no adversarial (§8 falha).
- `ops_service`: **CONCLUÍDO** (5I), reconfirmado (36 passed).
- **Fase 5: NÃO concluída.** Pendentes: `leak_py` (decisão de modelo de ameaça), `sec_sqli`,
  contaminação de oráculos.

## 12. Próximo passo concreto

Decisão de produto do proprietário (secção abaixo). Se autorizar o modelo benigno para `leak_py`
(consistente com todo o `check:pytest` e com o próprio oráculo do bench), a implementação mínima é:
teste de asserção de autoria do harness para a obrigação `estado_limitado`, colocado fora do
workspace, executado pelo pytest real, com o gate a exigir o **nó `PASSED`** assinado por corrida
(não `rc==0`), preservando o refutador 5J e sem tocar nos gates globais. Especificação pronta em §4.

---

### Decisão que exige autorização do proprietário

**Modelo de ameaça de `leak_py`.** A verificação por asserção é sólida no modelo benigno — o mesmo
que a LUNA já assume em TODO o `check:pytest` e no próprio oráculo do bench — mas forjável por um
módulo adversarial (demonstrado: `monkeypatch len`). Opções:
1. **Aceitar o modelo benigno para `leak_py`** (paridade com o resto da LUNA) → implementar a
   especificação §4/§12 e fechar `leak_py`. Risco residual: forja adversarial in-process, idêntica
   à de qualquer outra tarefa validada por testes.
2. **Manter o critério adversarial** → `leak_py` fica permanentemente PARCIAL (refutador-só), pois
   nenhuma via in-process o satisfaz e a out-of-process (ptrace) foi recusada por desproporção.

Não implementei nenhuma por a escolha mudar a postura de confiança do sistema e exigir a tua
decisão. Não reativei o modo confirmador. **Recomendação:** opção 1 (a assimetria atual exige de
`leak_py` um padrão que nenhuma outra tarefa da LUNA cumpre), com o nó-`PASSED` como endurecimento.

**PARCIAL — BLOQUEIO CONCRETO DE VERIFICAÇÃO.** `leak_py` por fechar; refutador preservado; nada de
código de produção alterado; SQLi e gates globais intactos.

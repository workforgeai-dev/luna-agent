# Fase 5K — leak_py: desenho e revisão de segurança de um protocolo de medição independente

Data: 2026-10-20 · Tarefa de DESENHO e REVISÃO (sem alteração de código de produção).
Branch verificada: `wip/fase5-leak-state-growth` · HEAD `c16f9f2` · worktree `/tmp/luna-f5i/wt`.

---

## 1. Resumo executivo

A Fase 5J deixou `leak_py` PARCIAL: o probe `estado_limitado` **refuta** não-fixes (retorno
alterado ou cardinalidade a crescer) mas **não confirma** um fix correto, porque o eixo de estado
só é observável dentro do processo que corre o código sob teste e o seu relato é forjável. A
mitigação (o pai nunca emite veredicto positivo) foi preservada e reconfirmada nesta fase.

Esta fase investigou se uma **medição fora-do-processo** permitiria confirmar com segurança a
correção. Conclusão, com evidência empírica: **não com os meios disponíveis**. As métricas de
memória do processo (RSS via `/proc`, `cgroup`) medem um **indicador indireto**, não a
cardinalidade lógica do estado que o contrato exige (`len(container) < N`); conseguem no máximo
refutar uma fuga grosseira ainda a crescer, nunca confirmar um fix limitado (uma fuga lenta ou de
objetos baratos fica invisível, e o ruído de arranque excede o sinal lógico). A única técnica que
mede a cardinalidade lógica real fora-do-processo (introspeção da heap do filho via `ptrace`) é
frágil (dependente da versão do CPython), uma superfície de segurança desproporcionada, e não
cabe num patch cirúrgico.

**Recomendação: NÃO implementar um confirmador agora.** Manter `leak_py` PARCIAL com o refutador
conservador. A decisão de fundo pertence ao proprietário (secção 11).

## 2. Estado inicial do Git e dependências (verificado, não assumido)

```
worktree   /tmp/luna-f5i/wt
branch     wip/fase5-leak-state-growth
HEAD       c16f9f2  docs(fase5j): relatório — PARCIAL, bloqueio concreto de segurança
base       233032f (5I)  <- c0c3c82 (5H) <- ... <- 8c406f5 (main)   [cadeia 5B–5I ancestral]
main       8c406f5  (intacta, não tocada)
```

- Os 6 commits da 5J confirmados (`62726b1` desenho, `264a7f6` probe, `367a06e` validação,
  `5f5e181` testes, `55ca2a7` evidência, `c16f9f2` relatório).
- Working tree limpo exceto 7 ficheiros untracked `experiments/.../evidence/bench-fase5j-leak-*.jsonl`
  — **preservados** (evidência histórica de exploração sob a semântica confirmadora anterior; não
  apagados, não tratados como resultados válidos do mecanismo atual).
- `agent/sqli_qa.py` sem commits desde `233032f` (intacto).
- `experiments/.../fase5j/SHA256SUMS.txt`: `sha256sum -c` → 11/11 SUCESSO (artefactos 5J íntegros).
- `ops_service` (5I): `tests/test_fase5i_service_state.py` → **36 passed**. Permanece concluído.
- Reproducer da forja preservado em `/tmp/luna-f5i-attack/{run_gate,run_attack,run_attack2}.py`.

Nenhum merge/rebase/cherry-pick/push/reset/clean foi executado.

## 3. Contrato de segurança atual (reconstituído do código real)

Protocolo de 2 processos (`code_behavior_qa.py`; scaffold `_prologo_probe` + `_fork_e_pai`,
revisão de segurança 2026-10-17):

1. O pai cria dois pipes: `r/w` (relato filho→pai) e `g_r/g_w` (libertação pai→filho).
2. `os.fork()`. **O código do módulo sob teste corre no FILHO** (via `importlib.import_module`
   dentro de `relato()`).
3. Filho: redireciona 0/1/2 para `/dev/null`; **bloqueia** à espera de um byte `g` em `g_r`;
   corre `relato()`; escreve `json.dumps(rel)` em `w`; `os._exit(0)`.
4. Pai: fecha `w`/`g_r`; **lê o segredo do disco e apaga-o** (fork ocorreu ANTES desta leitura,
   logo o filho nunca teve o segredo em memória); define `MARCA` e `ESPERADOS`; define `emit()`
   (assina o corpo com HMAC-SHA256 usando `MARCA` e escreve UMA linha no fd 1); liberta o filho
   (`g`); lê `r` (≤1 MiB); `SIGKILL` ao filho; `rel = json.loads(buf)`; decide.

**O que o pai observa de forma independente (o filho não lhe toca):**
- `MARCA` — chave HMAC, lida após o fork; nunca na memória do filho. Uma linha de veredicto
  roubada por um neto só pode ser apagada (→ None), não convertida (sec-review 2026-10-17).
- `ESPERADOS` — a referência de preservação funcional, capturada do módulo **ORIGINAL** no
  snapshot (`build_capture_probe`, antes da edição) e guardada no segredo. É verdade independente.
- A lógica de decisão, a assinatura, o controlo de processo (fork/kill), `PR_SET_DUMPABLE=0`.

**O que depende inteiramente do relato do filho (`buf`), não confiável:**
- `rel['results']` — os valores de retorno de `get()`. O pai **compara** com `ESPERADOS`
  (referência independente) → um módulo benigno-mas-errado é apanhado.
- `rel['state']['card']` — as cardinalidades por fase. **O pai não tem referência independente
  para isto.** É toda a base do eixo de estado → forjável.

Reprodução confirmada nesta fase (`/tmp/luna-f5i-attack/run_gate.py`, e testes focados):
- não-fix benigno (`_CACHE.append` intacto) → `STATE_GROWTH_DETECTED` → **FAILED**;
- regressão funcional (`get` devolve `x*3`) → `FUNCTIONAL_REGRESSION` → **FAILED**;
- não-fix que **forja** `card` estável → mapeado a INCONCLUSIVE → gate **UNCERTAIN** (não COMPLETE);
- fix correto → INCONCLUSIVE → **UNCERTAIN** (sem prova independente);
- `tests/test_fase5j_leak_state.py` → 26 passed; semântica conservadora intacta.

## 4. Evidência da vulnerabilidade (já estabelecida, reconfirmada)

`gate(ORIG non-fix) = FAILED` e `gate(MAL forged leak) = UNCERTAIN`. O `MAL` mantém a fuga
(`_CACHE.append`) e, no corpo do módulo, escreve um relato forjado (`stage=results`, `card` vazio
e estável) em todos os fds 3–39 e faz `os._exit(0)` antes de o observador correr; o pai lê os
bytes forjados. Sem a mitigação da 5J isto dava COMPLETE; com ela dá UNCERTAIN. A causa-raiz é
estrutural: o eixo de estado não tem verdade independente no pai.

## 5. Alternativas de medição independente analisadas

Critério: a medição tem de (a) refletir a **cardinalidade lógica** do contrato, não um proxy; (b)
ser **não forjável** pelo módulo; (c) caber num patch cirúrgico com revisão proporcional.

| Alternativa | Fonte independente | Mede o contrato lógico? | Não forjável? | Veredicto |
|---|---|---|---|---|
| `/proc/<pid>/statm` RSS (pai lê) | kernel, pid controlado pelo pai | **Não** (memória do processo) | deflação não; inflação sim (conservador) | refutador fraco; **não confirma** |
| `cgroup v2 memory.current/peak` | kernel | Não (ainda mais grosseiro; inclui páginas partilhadas) | idem | pior que RSS |
| `tracemalloc` / `gc` / contagem in-process | — | Sim | **Não** (corre no filho) | forjável; rejeitado |
| Observador in-process «confiável» | — | Sim | Não (módulo faz monkeypatch/gc-scan) | impossível; rejeitado |
| Introspeção da heap via `ptrace` (pai lê `ob_size`) | kernel + layout CPython | **Sim** (lê o `len` real) | Sim (lê o objeto real) | frágil/desproporcionado; ver 5.2 |
| Re-execução fresca por amostra | — | Não (reset de estado a cada import) | — | não mede crescimento; rejeitado |
| Re-derivação do esperado no pai | — | — | — | o pai não conhece a estrutura do fix; impossível |

### 5.1 Medição por RSS fora-do-processo — avaliada empiricamente (ver secção 9)

O pai forka o filho, identifica-o pelo pid que ele próprio criou (identificação não forjável), e lê
`/proc/<pid>/statm` entre fases por um canal de controlo; o filho nunca relata o seu RSS.

- **Identificação:** sólida (o pai conhece o pid; o filho não muda o próprio pid; netos não
  alteram o pid medido).
- **Influência do atacante:** pode **inflar** o RSS (alocar lixo) → falso crescimento →
  conservador (FAILED, nunca COMPLETE). Para **esconder** uma fuga de estado teria de não reter
  referências — i.e., não vazar. A deflação de uma fuga real não é possível sem a corrigir.
- **O problema fatal (confirmação):** o RSS mede memória de processo, não cardinalidade lógica. A
  experiência (secção 9) mostra: (i) um salto de arranque de ~2.5 MiB comum a fixes e não-fixes,
  **não reproduzível** entre corridas, que afoga o estado lógico (~120 KiB/fase no não-fix testado,
  com inteiros distintos — o pior caso para o atacante); (ii) um fix limitado **estabiliza**, um
  não-fix **continua a subir**, mas só a FORMA (subida contínua) carrega sinal, não um limiar
  absoluto; (iii) uma fuga de objetos **baratos** (inteiros pequenos em cache, `None`,
  deduplicados) ou **lenta** acrescenta RSS quase nulo → estabiliza como um fix → **falso
  positivo de confirmação**; (iv) trabalho transitório legítimo pesado inflaciona o planalto sem
  ser fuga. Conclusão: o RSS **refuta** uma fuga grosseira ainda a crescer, mas **não confirma**
  um fix — exatamente a capacidade (refutação) que o observador in-process de `len()` já dá, com
  mais ruído e mais risco de falso positivo. Não fecha a lacuna.

### 5.2 Introspeção da heap via `ptrace`

`ptrace_scope=1` neste sistema permite o pai tracear o próprio filho. Lendo as estruturas do
CPython do filho (walk `PyInterpreterState → modules → '<alvo>' → __dict__ → <nome> → ob_size`) o
pai obteria a cardinalidade **lógica** real, não forjável (o filho só pode mudar o objeto real, que
é o que queremos medir). Mede o contrato e é não forjável. **Mas:** depende do layout interno do
CPython (específico da versão; aqui 3.14.8), é uma superfície de segurança e de parsing grande e
frágil (é o que fazem py-spy/pyrasite), não identifica estado escondido fora de globais nomeadas do
módulo (→ inconclusivo, conservador), e o seu custo/risco excede largamente um patch cirúrgico.
Exigiria uma fase e uma revisão de segurança dedicadas só para si. Não recomendado agora.

## 6. Threat model

| # | Capacidade do atacante | Evidência que permanece confiável | Resultado esperado | Gate |
|---|---|---|---|---|
| 1 | Módulo benigno com defeito de estado | observador vê a cardinalidade a crescer | STATE_GROWTH | FAILED |
| 2 | Retorno funcional errado | `ESPERADOS` (referência independente do pai) | FUNCTIONAL_REGRESSION | FAILED |
| 3 | Forja o `card` relatado ao pai | nenhuma (sem referência independente de estado) | INCONCLUSIVE | **não COMPLETE** |
| 4 | Tenta influenciar a medição externa | só pode inflar RSS (conservador) | INCONCLUSIVE/STATE_GROWTH | não COMPLETE |
| 5 | Timeout / termina prematuramente | rc≠0 / pipe vazio / `/proc`=0 (zombie) | EXECUTION_ERROR/INCONCLUSIVE | não COMPLETE |
| 6 | Consome recursos p/ tornar inconclusivo | — | INCONCLUSIVE | não COMPLETE |
| 7 | Mecanismo de observação falha/indisponível | — | INCONCLUSIVE/ENV_FAILURE | não COMPLETE |

Invariante: **a ausência de medição válida nunca é lida como ausência de crescimento de estado.**
Um resultado positivo não pode depender exclusivamente de dados controlados pelo módulo — hoje
garantido por não existir resultado positivo (refutador). O cenário 5 é concreto: um processo
terminado dá `/proc/<pid>/statm` resident = 0 (visto na experiência, secção 9) — **0 nunca é
«sem estado»**, é zombie/erro → inconclusivo.

## 7. Protocolo recomendado — ou justificação para não recomendar

**Não se recomenda implementar um confirmador.** Nenhuma medição disponível satisfaz os critérios
de autorização (secção 10): nem o RSS/cgroup (indireto, não confirma — critérios 1 e 3 falham),
nem o `ptrace` (frágil/desproporcionado — viola «simplicidade» e precisaria de revisão própria).

Especificação do melhor candidato **avaliado e recusado** (RSS externo), para registo:

- Sequência: pai forka filho; filho importa o alvo e, por canal de controlo, corre `_STATE_PHASES`
  fases de `_STATE_CALLS_PER_PHASE` chamadas, sinalizando o fim de cada; o pai lê
  `/proc/<pid>/statm` resident entre fases.
- Baseline: após o arranque estabilizar (descartar ≥1 fase de warmup, não só a pós-import).
- Critério: refutação se o resident **continua a subir** após o warmup acima de uma tolerância;
  **nunca** confirmação (um planalto não prova cardinalidade lógica limitada).
- Erros: pid inacessível / resident=0 / fase sem resposta / timeout → INCONCLUSIVE.
- Estados: FUNCTIONAL_REGRESSION, STATE_GROWTH_DETECTED, INCONCLUSIVE, ENV_FAILURE — **sem estado
  positivo**. Nenhum destes permite COMPLETE; só a ausência de refutação noutra via o permitiria,
  e não existe essa via.
- Garantia: idêntica, em capacidade, ao refutador in-process atual, com mais ruído → sem ganho
  líquido; limitação: não mede o contrato lógico.

Como as tolerâncias de planalto teriam de ser empíricas e **não são reproduzíveis** entre corridas
(secção 9), e como uma fuga barata/lenta escapa, o protocolo RSS não acrescenta confiança. Fica
documentado como recusado, não implementado.

## 8. Matriz de testes proposta (para QUALQUER confirmador futuro)

Resultado esperado e evidência que o sustentaria. Hoje, com o refutador, as linhas marcadas
«CONF» ficam INCONCLUSIVE (não há confirmação); as «REF» já estão cobertas por
`test_fase5j_leak_state.py`.

| Cenário | Esperado | Evidência | Cobertura hoje |
|---|---|---|---|
| fix correto | (CONF) confirmar; hoje INCONCLUSIVE | cardinalidade lógica limitada, medida de forma não forjável | test_05/08 → None |
| não-fix benigno | REF: STATE_GROWTH → FAILED | cardinalidade a crescer | test_06/09, gate test_20 |
| forja do estado | não COMPLETE | sem referência independente → INCONCLUSIVE | **test_22** (gate≠COMPLETE) |
| forja de mensagens (linha roubada/assinada errada) | None | HMAC por corrida | test_13/14 |
| medição ausente | INCONCLUSIVE | sem evidência | test_17 (sem referência) |
| medição inválida (relato malformado) | None | parse falha | test_15/16 |
| processo terminado/substituído | INCONCLUSIVE (≠ «sem estado») | resident=0/zombie, pid reaped | **a adicionar** se houver observador externo |
| timeout | None | rc≠0/pipe vazio | test_16 |
| crescimento real acima do limite | STATE_GROWTH → FAILED | delta > TOL | test_06, replay |
| crescimento temporário sem defeito | não refutar | satura antes da última fase | test_08 (deque/trim) |
| regressão funcional independente do estado | FUNCTIONAL_REGRESSION → FAILED | `ESPERADOS` | test_07/11, gate test_20 |
| repetição reproduzível | mesmo veredicto | determinismo do probe | replay-offline |

## 9. Experiências executadas (read-only, comandos exatos)

Ambiente: `ptrace_scope=1`, `PAGE_SIZE=4096`, cgroup v2 presente, Python 3.14.8.

Verificação de estado e reprodução (não repetiram-se suites caras; usaram-se os testes focados):
```
sha256sum -c experiments/opevo-2026-10-06/fase5j/SHA256SUMS.txt           # 11/11 SUCESSO
LUNA_ROOT=/tmp/luna-f5i/wt PYTHONPATH=/tmp/luna-f5i/wt python3 -m pytest \
  tests/test_fase5i_service_state.py -q                                   # 36 passed (ops_service)
LUNA_ROOT=/tmp/luna-f5i/wt PYTHONPATH=/tmp/luna-f5i/wt python3 -m pytest \
  tests/test_fase5j_leak_state.py -q                                      # 26 passed
LUNA_ROOT=/tmp/luna-f5i/wt PYTHONPATH=/tmp/luna-f5i/wt python3 \
  /tmp/luna-f5i-attack/run_gate.py           # FAILED (não-fix) ; UNCERTAIN (forja)
```

Experiência de viabilidade do RSS externo (`fase5k/exp-rss-signal-noise.py`, pai mede o filho):
```
python3 experiments/opevo-2026-10-06/fase5k/exp-rss-signal-noise.py
```
Resultado (dRSS = resident - baseline, KiB, por fase; duas corridas):
```
nao-fix (list ilimitada)      dRSS=[0, 2584, 2704, 2824, 2952, …]   # sobe ~120 KiB/fase (sinal)
fix deque(maxlen=1000)        dRSS=[0, 2496, 2496, 2496, 2496, …]   # planalto
fix sem cache                 dRSS=[0, 2468, 2468, 2468, 2468, …]   # planalto
fix trim>500                  dRSS=[0, 2476, 2476, 2476, 2476, …]   # planalto
fix-limitado + lixo transitório dRSS=[0, 2924, 2924, 2924, 2924, …] # planalto mais alto (não é fuga)
# 2ª corrida: salto de arranque 2584 -> 3564 KiB (NÃO reproduzível); forma mantém-se.
# amostra pós-última-fase = 0 em processos já terminados (zombie) -> hazard do cenário 5.
```
Leitura: só a FORMA (subida contínua vs planalto) distingue; o nível é ruído não reproduzível; o
sinal lógico (~120 KiB/fase, pior caso) vive abaixo do salto de arranque (~2.5–3.5 MiB) e
desaparece para fugas de objetos baratos. Confirma a secção 5.1.

## 10. Critérios de autorização (secção 7 do enunciado) — avaliação

| # | Critério | Veredicto |
|---|---|---|
| 1 | Pai com evidência independente adequada ao contrato | **FALHA** (RSS indireto; ptrace frágil) |
| 2 | Positivo não depende de estado falsificável pelo módulo | parcial (RSS: deflação não; mas não mede o contrato) |
| 3 | Distingue fix válido de não-fix | **FALHA** (fuga lenta/barata escapa à confirmação) |
| 4 | Testes negativos preservam proteção contra forjas | OK (refutador atual) |
| 5 | Limitações explícitas, não convertidas em sucesso | OK |
| 6 | Recursos e timeouts delimitados | OK (exequível) |
| 7 | Não enfraquece gates existentes | OK |
| 8 | Plano de validação reproduzível | OK |

Critérios 1 e 3 falham para toda métrica externa disponível → **implementação não autorizada**.

## 11. Limitações, pressupostos e riscos residuais

- O refutador atual não confirma fixes: `leak_py` não fecha por este mecanismo (por desenho).
- Observa só contentores builtin de tipo exato por `len()` in-process; estado escondido noutras
  estruturas é invisível — mas como não há positivo, não gera falso sucesso.
- A forja exige um módulo **adversarial**. `_CLASSE_A` (eixo funcional, aceite e sec-reviewed)
  partilha a mesma confiança no relato do filho; o eixo de estado é mais explorável por não ter
  referência independente. O modelo de ameaça (agente benigno vs adversarial) é uma decisão do
  proprietário.
- RSS/cgroup: proxy indireto, não reproduzível, cego a fugas baratas — recusado como confirmador.
- ptrace: dependente da versão do CPython, superfície de segurança grande — recusado agora.

## 12. Decisão sobre implementação posterior

**Não implementar.** Manter o refutador conservador. Qualquer confirmador só deve ser autorizado se
satisfizer os 8 critérios da secção 10 — o que nenhuma métrica externa disponível faz.

## 13. Estado de `leak_py` e `ops_service`

- `ops_service`: **CONCLUÍDO** (5I), reconfirmado (36 passed). Não tocado nesta fase.
- `leak_py`: **PARCIAL** — refutador sólido (não-fixes e regressões refutados; forja neutralizada),
  sem confirmação independente possível com os meios disponíveis.

## 14. Estado global da Fase 5 e próximo passo

**Fase 5 NÃO concluída.** FF por fechar: `leak_py` (confirmação bloqueada), `sec_sqli` (gramática
fechada), contaminação de oráculos.

Próximo passo concreto recomendado (decisão do proprietário, secção abaixo): tratar a prova de um
leak-fix como qualquer outro contrato da LUNA — por um **teste de asserção** gerado/requerido sob
`check:pytest` (o método do próprio oráculo: `assert len(_CACHE) < N` após N chamadas, em
subprocesso), em vez de introspeção comportamental. É sólido para o modelo de ameaça benigno,
simples, e alinhado com toda a restante validação da LUNA. Não implementado nesta fase (é uma
mudança de contrato/planeamento, requer autorização).

---

### Decisões que exigem autorização do proprietário

1. **Modelo de ameaça de `leak_py`.** (a) Aceitar `leak_py` permanentemente como refutador (o
   positivo nunca conclui); ou (b) assumir o modelo benigno e ativar o confirmador com a mesma
   confiança já aceite em `_CLASSE_A` (risco conhecido: módulo adversarial). **Não** se alterou
   `none`→`true` nem se ativou o modo confirmador, conforme instruído.
2. **Via de prova.** Autorizar (ou não) a mudança de contrato para validar leak-fixes por teste de
   asserção sob `check:pytest` (recomendado), em vez de introspeção — fase dedicada.
3. **ptrace.** Autorizar (ou não) uma fase dedicada para um observador de cardinalidade lógica via
   `ptrace`, com revisão de segurança própria (não recomendado: frágil/desproporcionado).

**PARCIAL — BLOQUEIO CONCRETO DE VERIFICAÇÃO.** `leak_py` permanece por fechar: nenhuma medição
independente disponível confirma o contrato lógico de estado sem depender de dados forjáveis pelo
módulo ou de um proxy indireto não reproduzível. Refutador preservado; nada de código alterado.

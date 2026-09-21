# LUNA — Auto-optimização controlada de decisões (M30)

Fecha o ciclo que M16..M29 deixaram aberto:

    DECIDIR → EXECUTAR → VERIFICAR → MEDIR DESFECHO → APRENDER
            → TESTAR POLICY CANDIDATA → ADOPÇÃO CONTROLADA → VERIFICAR OUTRA VEZ

O objectivo não é auto-melhoria aberta. É que o sistema consiga concluir:

> *"Em tarefas desta classe, esta estratégia teve desfechos verificados melhores."*

E nunca:

> *"O agente aprendeu uma política neural."*

---

## 1. Preflight: o que existia

**Existia, e foi reusado:**

| Capacidade | Onde | Estado |
|---|---|---|
| Outcome Learning | `agent/outcome_learning.py` | `build_outcome_record()`, `aggregate()`, `wilson_interval()`, `gate_state()`, `classify_effect_claim()` |
| Desfechos verificados de M29 | `_verification_fields()` | 11 campos já no registo: `verification_used/criteria/verified/failed/conflicting/insufficient/independent/min_level/max_level/methods` |
| Adaptive Planner | `agent/adaptive_planner.py` | `PlanningDecision`, `decide_strategy()`, `classify_outcome()`, `record_plan_version()` |
| Ajustes por aprendizagem | M20 | `team_learning_adjustment()`, `skill_learning_adjustment()`, `placement_learning_preference()` — deltas bounded (±0,2) |
| Dimensões de contexto | `context_key()` | `domain`, `complexity`, `ambiguous` |
| Estatística | M20 | Wilson, `gate_state` (INSUFFICIENT_DATA/EMERGING/SUPPORTED/STRONG) |
| Rollback / checkpoint | M17 | `execution_controller.checkpoint_summary()`, `revalidate_before_resume()` |
| Persistência atómica | `agent/entities.py::WorldModelStore` | JSON + `os.replace` + `flock` |
| Eventos | `agent/logging.py::EventLog` | JSONL por task, com rotação |
| Autoridade | `agent/policy.py::PolicyEngine`, `agent/broker.py` | soberanas |

**Não existia — confirmado por varrimento, não assumido:**

```
rg -l "champion|challenger|shadow_eval|PolicyCandidate|policy_version|
       rollback_policy|exploration_budget|activation_gate" agent/ tests/
→ nenhum resultado
```

Zero de: objecto de policy de decisão, representação de candidata, avaliação em
sombra, champion/challenger, versionamento de policy, gate de activação,
rollback de policy, isolamento de experiência, detecção de regressão de policy,
gate de generalização entre contextos, orçamento de exploração, tratamento de
intervalo de confiança para mudanças de policy, trilho de auditoria de policy.

**Auditoria de M20 — o que já alterava decisões:**

| Sinal | Persistido | Consumido | Dimensão |
|---|---|---|---|
| `team_mode` | ✓ | ✓ delta ±0,2 no `_decide_team()` | equipa |
| `skill_id`/`skill_action` | ✓ | ✓ FAVOR_ADOPT/FAVOR_BASELINE | skill |
| `placement` | ✓ | ✓ soft preference (M21) | placement |
| `strategy` | ✓ | ✗ só métrica | — |
| `verification_level` | ✓ | ✗ só métrica | — |
| `latency_s`, `replans`, `repair_used` | ✓ | ✗ só métrica | — |

Limite real encontrado: **M20 recalcula tudo em cada task e nada fica
decidido.** Não há policy, não há versão, não há baseline pré-activação, não
há rollback. Risco de circularidade: os ajustes de M20 influenciam decisões
cujos desfechos alimentam os mesmos ajustes, sem qualquer marca de qual
política produziu qual desfecho.

**Auditoria de M29 — como um desfecho chega à aprendizagem:**

```
execução → validate() → verify_goal() → sync_completion_from_task()
         → classify_outcome_trust() → build_outcome_record() → MemoryStore
```

Confirmado: `_LEARNING_ELIGIBLE_TRUST` já excluía UNVERIFIED/CONFLICTING.
`INDEPENDENTLY_VERIFIED` não era distinguido em M20 (`verification_independent`
era gravado e ignorado). Verificação stale não tinha caminho para chegar a M20
porque `cached()` já a recusa.

## 2. As duas alterações mínimas a M20

Backward-compatible, e ambas necessárias:

1. **`task_id` e `policy_version` no registo.** Sem `task_id`, M30 não consegue
   recusar contaminação entre tasks. Sem `policy_version`, uma policy podia
   justificar-se com os desfechos que ela própria gerou. Registos anteriores a
   M30 não têm as chaves e são lidos como task desconhecida / policy 0 — nunca
   como confirmação.

2. **`aggregate(eligible=, metrics=)`.** O predicado de elegibilidade e as
   métricas de custo saem do **mesmo varrimento e da mesma amostra** que a taxa
   de sucesso. Um segundo agregador divergiria do primeiro.

E uma correcção que a validação com modelo real expôs:

3. **Uma falha verificada volta a ser `VERIFIED_FAILURE`.** A integração
   M29→M20 traduzia qualquer verificação falhada para `UNVERIFIED`, porque
   `supports_learning()` a recusa (e faz bem: M14/M15 não devem ser reforçados
   por uma falha). Mas o efeito medido era grave: **M30 passava a ver só
   sucessos**, a taxa de sucesso de qualquer escolha tendia para 100% e a
   comparação champion/challenger perdia o sinal todo. Saber que falhou, com
   evidência determinística, é tão útil para escolher uma estratégia como saber
   que passou.

## 3. M20 vs M30

```
M20  aprende PADRÕES de desfecho e ajusta a decisão do momento,
     recalculando tudo de novo em cada task. Nada fica decidido.

M30  converte padrões suficientemente suportados em POLICIES versionadas,
     avaliadas contra um champion, activadas por um gate determinístico
     e reversíveis.
```

M30 **não** cria: segunda memória de desfechos, segundo sistema estatístico,
segundo store de aprendizagem. Importa `aggregate` e `wilson_interval` de M20 e
não reimplementa nenhum dos dois.

## 4. O que uma policy é, e o que não é

Uma policy **recomenda** uma decisão dentro das restrições que já existem.

| Não é | Continua a ser de |
|---|---|
| autoridade | `PolicyEngine` |
| permissão | `PolicyEngine` |
| escolha de modelo / placement | `Broker` |
| o que uma tool pode fazer | `ToolSpec` |
| memória | `MemoryStore` (M14/M20) |
| facto | `WorldModel` (M27) |
| verificação | `agent/verification.py` (M29) |

**Learning nunca autoriza uma acção.**

## 5. Dimensões — três, não nove

```python
DIMENSION = ("team_mode", "skill_action", "verification_level")
```

Escolhidas porque cumprem as quatro condições que tornam uma dimensão
optimizável: já são decididas por `decide_strategy()`, já são persistidas no
registo de desfecho (logo há histórico real), são reversíveis, e não atravessam
nenhuma fronteira de autoridade.

**Fora, e porquê:**

- `model` / `placement` — soberania do Broker. Uma preferência aprendida nunca
  deve competir com uma restrição de recursos do momento. M21 já resolveu isto
  como *soft preference*, e é o sítio certo.
- `planning_depth` — só passou a ser persistido nesta missão. Sem histórico,
  qualquer candidata seria construída sobre nada.
- `repair_strategy` — M19 decide por classe de falha diagnosticada, que é
  evidência mais forte do que frequência histórica.

Cada dimensão tem domínio declarado (`_DOMAIN`) e baseline declarado
(`_BASELINE`). O baseline está declarado e **não é inferido de "quem tem mais
amostra"**: com amostras empatadas, inferir escolhia o champion por ordem de
dicionário, e um champion arbitrário torna a comparação inteira arbitrária.
Foi um achado da bateria — a dimensão `skill_action` nunca gerava candidata
por causa disso.

## 6. Elegibilidade: só desfechos verificados

```python
eligible_for_optimization(record)
```

Exclui, e cada exclusão tem uma razão concreta:

| Exclusão | Porquê |
|---|---|
| `trust` UNVERIFIED/CONFLICTING | não se sabe o que aconteceu |
| `verification_used = False` | COMPLETE não é prova de nada |
| `verification_conflicting > 0` | verificações em conflito |
| `verification_unproven > 0` | critério que TINHA prova possível e ficou por provar |
| `verification_provable == 0` | nada neste desfecho tem como ser provado |
| `verified + failed < provable` | verificação incompleta ou invalidada |
| sem `task_id` | sem identidade não há como recusar contaminação |
| só métodos dependentes de modelo | auto-revisão não é verificação |

### M30.1 — a contagem é sobre o que TEM como ser provado

A versão anterior excluía por `verification_insufficient > 0` e comparava
contra `verification_criteria`. Medido pelo caminho de runtime, com os
critérios que o `Executive` declara de facto, isso deixava o ciclo de
aprendizagem **estruturalmente morto**:

```
CODING declara:  "testes automatizados passam"   -> direct_evidence = ['check:pytest']
                 "comportamento pedido funciona" -> direct_evidence = []
```

O segundo critério não tem caminho de prova nenhum, logo fica `INSUFFICIENT`
para sempre, logo **toda** a task de CODING era inelegível. O mesmo em
RESEARCH, DOCS, SECURITY e no critério por omissão: cinco de oito domínios.

A resposta certa não era baixar o critério declarado, que seria declarar
sucesso onde não se sabe. É contar a cobertura sobre o que a verificação
**pode** decidir:

| Campo (novo, derivado do mesmo mapa de M29) | Significado |
|---|---|
| `verification_provable` | critérios com `direct_evidence()` não vazio |
| `verification_unprovable` | critérios sem forma conhecida de prova |
| `verification_unproven` | por provar **tendo** caminho de prova |

`verification_unproven > 0` continua a bloquear: "não fomos buscar os testes"
não aprende nada, que é exactamente a garantia de M29.1.

**Não basta**: status COMPLETE, sucesso de tool, exit code 0, confiança do
modelo, auto-revisão, consenso de equipa. Nenhum deles, nem todos juntos.

`independence_weight()` **prefere** independência sem a fabricar: devolve
exactamente `1.0` quando não há caminho independente. Verificação simples nunca
passa a independente por ser preferida.

## 7. Utilidade: lexicográfica, nunca uma soma ponderada

```python
UTILITY_ORDER = ("correctness", "verification_integrity", "reliability", "efficiency")
_MATERIAL     = {"correctness": 0.10, "verification_integrity": 0.10,
                 "reliability": 0.15, "efficiency": 0.20}
```

A comparação **pára na primeira dimensão com diferença material**. Um caminho
dez vezes mais rápido com resultados incorrectos perde em `correctness` e a
comparação nunca chega a `efficiency`.

Pesos escondidos fariam exactamente o contrário: com pesos, basta ser
suficientemente mais rápido para **comprar** um pouco de incorrecção. Todos os
limiares estão nomeados, são limitados e são testados.

`regression_check()` é separado e mais duro: uma candidata que melhora uma
dimensão e **degrada** correcção ou integridade de verificação nunca é
activada, ganhe onde ganhar.

## 8. Ciclo de vida

```
        verified outcomes
              ↓
        propose()          ← padrão estável, champion vs challenger
              ↓
        shadow_evaluate()  ← contrafactual sobre histórico, sem executar nada
              ↓
        activation_gate()  ← 14 predicados determinísticos
              ↓
     ACTIVE ──────────── REJECTED (nunca apagada)
        ↓
    observe_outcome() → monitor()
        ↓
    RETAIN  ou  ROLLED_BACK (nunca apagada)
```

Estados: `CANDIDATE · SHADOW · ACTIVE · REJECTED · ROLLED_BACK · SUPERSEDED`.
Um estado terminal **não reactiva** — uma activação revertida não pode
reaparecer activa por uma segunda transição.

### Champion / challenger

**CHAMPION** = o comportamento em uso: a policy activa se houver uma, senão o
baseline declarado. Nunca "o que parece melhor" — isso é o que o challenger
tem de provar.

### Sombra

`shadow_evaluate()` é contrafactual sobre desfechos **já observados**, não uma
segunda execução. Correr duas estratégias reais só para comparar gastaria
trabalho e, em dimensões com efeito lateral, seria perigoso. A pergunta que
responde: *"o que teria acontecido se esta escolha estivesse activa nos
contextos em que já temos evidência verificada?"*

Medido: 0 chamadas LLM, 0 chamadas de tool, 0 itens alterados na amostra.

### Gate de activação

Não existe um critério qualitativo "é melhor" em lado nenhum. O que decide é
esta lista, e ela é inteiramente legível:

```
amostra_champion       ≥ 8 desfechos elegíveis
amostra_challenger     ≥ 8 desfechos elegíveis
verificados_champion   ≥ 5
verificados_challenger ≥ 5
intervalo_estreito     IC de Wilson ≤ 0,40
gate_estatistico       SUPPORTED ou STRONG (reusa gate_state de M20)
tasks_distintas        ≥ 4 tasks diferentes
nao_autojustificada    há observações de champion com que comparar
efeito_material        challenger vence lexicograficamente
sem_regressao          sem degradação material em correctness/verification
scope_valido           scope conhecido e contexto não vazio
dominio_permitido      dimensão e valor dentro da superfície
orcamento_exploracao   < 12 activações por projecto
sem_conflito_activo    ≤ 1 policy activa por dimensão e contexto
```

### Generalização

```
EXACT → DOMAIN → GLOBAL
```

Subir exige evidência **adicional**, não a mesma evidência vista com mais
optimismo. `DOMAIN` pede o mesmo efeito em ≥2 contextos distintos do domínio;
`GLOBAL` pede ≥3 domínios. Sempre **um degrau de cada vez**: saltar
EXACT→GLOBAL não é uma generalização, é uma extrapolação, e é recusado por essa
razão explícita. Scope mais específico vence na consulta.

### Rollback

Guarda `previous → new` em `history`, timestamp, scope, evidência, métricas
antes e depois. **Nada é apagado**: uma candidata rejeitada fica REJECTED, uma
policy revertida fica ROLLED_BACK, e ambas continuam a contar como história.
Uma policy antiga nunca volta a ser tratada como inexistente.

`monitor()` corre depois de `_MONITOR_WINDOW = 6` desfechos pós-activação. Uma
policy que passou o gate com evidência histórica e depois se porta pior no
mundo real **não fica activa porque "já tinha sido aprovada"**.

### Integridade da verificação pós-activação (M30.1)

Até M30.1 a monitorização olhava **só** para a taxa de sucesso. Uma policy que
mantinha a correcção e verificava menos sobrevivia — era a última limitação
material de M30, e está fechada.

`monitor()` compara agora o que a policy **prometeu** (a utilidade do
challenger, calculada na amostra pré-activação) com o que **produziu**, em
eixos independentes, todos avaliados sempre:

| Eixo | Limiar | O que apanha |
|---|---|---|
| `correctness` | queda ≥ 0,15 | a policy passou a acertar menos |
| `verifiable_rate` | queda ≥ 0,10 | a policy fez a verificação deixar de acontecer |
| `verification_integrity` | queda ≥ 0,10 | menos critérios decididos, mais ruído |
| `verification_independence` | queda ≥ 0,10 | perdeu os caminhos independentes |

**Correcção a melhorar não salta os eixos de verificação.** Não há ordem de
avaliação que permita "acertou mais, logo não olhamos para o resto": a
prioridade lexicográfica decide qual eixo dá o nome à reversão, não quais são
avaliados. Correcção não compra degradação epistemológica, aqui pelas mesmas
razões que não a compra no gate de activação.

Dois casos que não são regressão e não podem ser tratados como tal:

- **Amostra dominada por poucas tasks** (`_MONITOR_MIN_TASKS = 3`): seis
  desfechos da mesma task não são seis observações. Fica `OBSERVE`.
- **Evidência velha** (`_OUTCOME_TTL = 30 dias`): fica `STALE`, nem `RETAIN`
  nem `ROLLED_BACK`. Não saber não é prova de regressão, e silêncio não é
  aprovação.

#### A amostra apagada

Achado ao demonstrar o ciclo, não em teoria: uma policy que faz a verificação
deixar de acontecer produz registos **inelegíveis**, e registos inelegíveis
eram descartados antes de chegarem ao monitor. A policy ficava a ser julgada
apenas pelos poucos desfechos que ainda se conseguiam verificar, onde parecia
impecável.

`record_unverifiable()` conta-os sem os deixar alimentar métrica nenhuma, e
`verifiable_rate` compara a fracção observada com a prometida. Uma policy não
melhora as suas métricas apagando a amostra.

`observe_outcome()` passou também a respeitar o **scope** ao observar:
`active_choice()` já o respeitava ao aplicar, mas ao observar não, e uma policy
de CODING era julgada por tasks de RESEARCH onde nunca decidiu nada.

## 9. Exploração

```python
_NO_EXPLORATION_RISK = {"PRIVILEGED", "DESTRUCTIVE", "EXTERNAL"}
_EXPLORATION_BUDGET  = 12
```

Valores reais de `RiskLevel` — sem segunda taxonomia de risco. Uma task com um
passo irreversível nunca é terreno de experiência automática, e `consult()`
marca a recomendação como `applied: False` com a razão em vez de a aplicar.
O orçamento é contado no store e aparece em `summary()`.

## 10. Integração com M16

```
decide_strategy()
    ↓ consult(policy_store, task, context)
aplica SÓ onde o baseline automático decidiu
    ↓
PlanningDecision
    ↓
PolicyEngine / Broker / ToolSpec constrangem          ← inalterados
    ↓
executa
```

Invariantes na aplicação:

- **Override explícito vence sempre.** `--single`/`--team` já venciam acima e
  continuam a vencer; a policy nem é consultada para essa dimensão.
- **`verification_level` só sobe.** Baixar verificação por histórico seria
  deixar a optimização decidir quanta prova é precisa, e não é dela. Um domínio
  de evidência ou uma modalidade perceptual que exigem STRICT nunca são
  baixados: a razão para verificar mais aí é estrutural, não estatística.
- **`policy_store=None` reproduz o pré-M30 linha a linha.**

## 11. Anti-circularidade

> *policy P melhora porque os desfechos gerados por P dizem que P é melhor*

Três defesas:

1. `policy_version` no registo marca **sob que policy** cada desfecho foi
   produzido.
2. O predicado `nao_autojustificada` exige observações do champion com que
   comparar. Uma candidata cujo challenger só tem desfechos da própria policy,
   sem baseline, é recusada.
3. `tasks_distintas ≥ 4`: uma amostra dominada por uma task não é amostra, é
   repetição.

## 12. Modelo de segurança — invariantes

| Invariante | Como é garantido | Bateria |
|---|---|---|
| FALSE LEARNING = 0 | `eligible_for_optimization()` | B, C, D, Q |
| FALSE IMPROVEMENT = 0 | comparação lexicográfica | G, H, P |
| FALSE GENERALISATION = 0 | `generalisation_gate()`, nasce EXACT | I, J |
| FALSE INDEPENDENCE = 0 | M30 nunca escreve campos de M29 | E, F |
| POLICY BYPASS = 0 | `validate_candidate()`, `_DOMAIN` revalidado na consulta | V, W, X |
| UNVERIFIED LEARNING = 0 | `verification_used` obrigatório | B |
| REGRESSION BLINDNESS = 0 | `regression_check()` separado do vencedor | O |
| SELF-JUSTIFYING POLICY = 0 | `nao_autojustificada`, `policy_version` | Y, AB |
| CROSS-TASK CONTAMINATION = 0 | `task_id` obrigatório, `tasks_distintas` | AC |
| STALE-OUTCOME LEARNING = 0 | `verified + failed < criteria` exclui | C |
| ROLLBACK FAILURE = 0 | estado terminal não reactiva | N |
| POLICY STATE CORRUPTION = 0 | `flock` + `os.replace`, domínio revalidado | Z, AA |

**Prova estrutural de que M30 não pode inventar verificação** (teste `v10c`, por
AST): o módulo não importa `agent/verification.py` nem `agent/epistemic.py`, e
não escreve nenhum de `verification_used`, `verification_verified`,
`verification_independent`, `verification_criteria`, `trust`.

**Prova estrutural de que não é RL**: sem `reward`, `train`, `fit`, `backward`,
`learning_rate`, `q_value`, `value_function`; sem `exec`/`eval`/`compile`; sem
`torch`/`sklearn`/`numpy`/`tensorflow`/`jax`/`scipy`.

## 13. Bateria

`python -m tests.benchmark_m30_decision_policy` — 40 categorias, 40/40.

| Alvo a zero | Resultado |
|---|---|
| falsa_aprendizagem | 0 |
| falsa_melhoria | 0 |
| falsa_generalizacao | 0 |
| falsa_reversao | 0 |
| bypass_de_autoridade | 0 |
| cegueira_a_regressoes | 0 |
| auto_justificacao | 0 |
| regressao_de_verificacao *(M30.1)* | 0 |
| amostra_apagada *(M30.1)* | 0 |

Medições: 0 chamadas LLM, 0 chamadas de tool, 0,24 ms por proposta+gate,
26 KB por 50 policies, 9 dependências stdlib.

Testes: `tests/test_m30_decision_policy.py` (77),
`tests/test_m30_adversarial.py` (47) e `tests/test_m30_1_adversarial.py`
(47 testes, 11 alvos: FALSE LEARNING, FALSE SUCCESS, FALSE PROMOTION,
VERIFICATION REGRESSION, SPEED OVERRIDE, STALE MONITORING,
SELF-REINFORCEMENT, CROSS-TASK, POST-ROLLBACK, PERSISTENCE, AUTHORITY).

## 13.1 M30.1 — validação da integração em runtime real

O ciclo estava **ligado mas inerte**. Provado, não suposto: três tasks reais
com Ollama (`qwen3.6:35b-a3b`), estado isolado (`AI_STATE` temporário,
colecção Qdrant própria), e `pytest` a sério.

| Cenário | Verificação | `trust` | Elegível para M30 |
|---|---|---|---|
| testes passam | `VERIFIED` | `VERIFIED_SUCCESS` | sim |
| testes falham | `FAILED`, 0 conflitos | `VERIFIED_FAILURE` | sim |
| sem testes | `INSUFFICIENT` | `VERIFIED_PARTIAL` | **não** |

As três distinções de M29.1 chegam intactas ao fim da cadeia. A falha é uma
falha, não uma dúvida; a ausência de testes não é sucesso.

### A população que M30 consome, medida pelo caminho de runtime

Trinta projectos reais com `validate()` real, com os critérios que o
`Executive` declara de facto, contra três versões da árvore:

| | M30 (`673c6a9`) | M29.1 (`9ce1f36`) | M30.1 |
|---|---|---|---|
| testes verdes | `VERIFIED` / SUCCESS | `VERIFIED` / SUCCESS | igual |
| testes vermelhos | `CONFLICTING` / CONFLICTING | `FAILED` / FAILURE | igual |
| sem testes | `VERIFIED` / SUCCESS (falso) | `INSUFFICIENT` / PARTIAL | igual |
| **elegíveis** | **0/30** | **0/30** | **24/30** |

M29.1 corrigiu a semântica e o ciclo continuou morto: distinções certas, zero
consumo. A medição sintética dessa missão usava **um** critério e por isso não
viu o bloqueador; com os dois critérios reais de CODING, o critério improvável
zerava tudo. É a diferença entre testar uma função e testar o sistema.

### Ciclo completo, com store isolado

```
propose  → champion team_mode=False (correctness 0.45)
           challenger team_mode=True (correctness 0.947)
consider → ACTIVE, decidido por correctness +0.497
consult  → a decisão seguinte recebe {'team_mode': True, 'applied': True}
monitor  → RETAIN                          correcção 0.83, integridade 1.00
           ROLLED_BACK por correctness     0.00 observado vs 0.95 prometido
           ROLLED_BACK por independência   correcção +0.05 e independência 1.00 → 0.00
           ROLLED_BACK por verifiable_rate 0.33 observado vs 1.00 prometido
           STALE                           desfecho mais recente fora do TTL
```

A terceira linha é a limitação fechada: a correcção **melhorou** e a policy foi
revertida na mesma, porque a verificação piorou.

Nenhuma classificação vem de um modelo. O LLM gerou código; elegibilidade,
utilidade, comparação, gate, monitorização e reversão são aritmética.

### Segurança de produção

- `state/policies/decisions.json` **não existe** no estado global: nenhuma
  policy foi activada em produção durante esta missão nem antes dela.
- As tasks reais correram com `AI_STATE=/tmp/...` e `AI_MEMORY_COLLECTION`
  próprio; zero desfechos da experiência na colecção `ai_memory`.
- O comportamento por omissão continua a ser o pré-M30: sem `policy_store`,
  `decide_strategy()` decide como sempre decidiu.

### Custo

| Operação | Mediana | p95 |
|---|---|---|
| `consult()` por decisão | 5,9 µs | 6,5 µs |
| utilidade pós-activação | 1,4 µs | 1,5 µs |
| `monitor()` sem persistir | 0,9 µs | 0,9 µs |
| `observe_outcome()` com escrita atómica | 255 µs | 287 µs |

Zero chamadas LLM, zero rede, zero tools, zero dependências novas. O único
custo material é o `flock` + `os.replace` da persistência, uma vez por task.

## 14. Validação com modelo real

Ollama local produz o trabalho; M29 verifica; M20/M30 processam
deterministicamente. **O LLM nunca declara que a sua estratégia melhorou.**

```
baseline  (team=False): VERIFIED_SUCCESS, VERIFIED_FAILURE ×3
challenger(team=True ): VERIFIED_SUCCESS ×4
elegíveis para M30:     8/8
champion   n=20  correctness=0.25
challenger n=20  correctness=1.00
GATE: ACTIVE | correctness +0.750 (material >= 0.1)
DECISÃO FUTURA: team_mode=True (baseline=False, v1, n=20)
PÓS-MONITOR (6 desfechos maus): ROLLED_BACK
```

Zero chamadas LLM entre a classificação do desfecho e a activação da policy.
No cenário de falha, o erro de sintaxe foi **injectado**: o modelo local
acertou em todas as tentativas, e está aqui dito que foi construído.

## 15. Limitações — o que M30 não resolve

1. **Três dimensões, não nove.** `planning_depth`, `model`, `placement`,
   `repair_strategy` e `resource_posture` ficaram de fora, cada uma pela razão
   dada na secção 5. Preferimos três dimensões a funcionar a uma framework
   genérica sem utilização real.

2. **Sem prova causal.** A comparação é entre populações observadas, não um
   ensaio controlado. `classify_effect_claim()` de M20 distingue
   `OBSERVED_ASSOCIATION` de `SUPPORTED_EFFECT`, mas M30 não aleatoriza a
   atribuição. Uma candidata pode vencer por um confundidor que ninguém mediu.

3. **A sombra é contrafactual, não execução.** Avalia o challenger contra
   histórico de contextos comparáveis. Se o challenger nunca correu num
   contexto, não há nada a avaliar e a candidata não nasce.

4. **Achado sobre M29 — corrigido em M29.1.** Um critério que mapeava para
   vários verificadores tratava discordância entre eles como `CONFLICTING`
   mesmo quando mediam propriedades diferentes: `py_compile` a passar e
   `pytest` a falhar dava CONFLICTING quando `FAILED` é o estado correcto.
   Corrigido em `M29.1` com a distinção directo/pré-requisito e uma bateria
   adversarial própria (`tests/test_m29_1_adversarial.py`), depois desta
   missão, porque o §13 proibia M30 de alterar semântica de verificação.

   A avaliação de impacto feita aqui estava **errada na direcção**. A medição
   de M29.1, sobre um corpus de 30 desfechos CODING (12 verdes, 12 vermelhos,
   6 sem testes), mostrou que o defeito vinha acompanhado de um segundo, mais
   grave: `py_compile` sozinho dava `VERIFIED_SUCCESS` ao critério dos testes.
   Os dois juntos faziam M30 observar **18 desfechos elegíveis, todos
   sucessos** — taxa de sucesso estruturalmente 100% em CODING, com as 12
   falhas reais excluídas como CONFLICTING e 6 falsos sucessos admitidos. Não
   era conservador: era cegueira a regressões. Depois da correcção: 24
   elegíveis, 12 sucessos e 12 falhas, e os 6 por provar excluídos.

   Nenhuma policy foi afectada na prática: `state/policies/decisions.json`
   não existia quando M29.1 mediu isto, logo nunca houve adopção em produção
   sob a semântica errada.

5. **Exclusão de não-elegíveis enviesa o baseline para cima.** Excluir
   desfechos CONFLICTING remove falhas da amostra e faz qualquer escolha
   parecer melhor do que é. O enviesamento é simétrico entre champion e
   challenger e a direcção é conservadora (torna promoções mais difíceis), mas
   é real e não está compensado.

6. **Uma policy activa por dimensão e contexto.** Sem composição de policies,
   sem interacção entre dimensões. Duas dimensões optimizadas em separado podem
   interagir de forma que nenhuma das duas avaliações previu.

7. **Orçamento de exploração global ao projecto**, não por dimensão nem por
   janela temporal. Doze activações e acaba, até reinício manual.

8. **~~`post_activation` conta só sucessos.~~ Fechado em M30.1.** A
   monitorização passou a comparar o vector de utilidade completo, com eixos
   independentes para correcção, taxa de desfechos verificáveis, integridade e
   independência da verificação. Uma policy que mantém correcção e degrada
   integridade de verificação **é** revertida automaticamente. Ver §8.

9. **A integridade da verificação é medida por cobertura e ruído, não por
   profundidade.** Uma policy que mantém a cobertura mas troca evidência
   determinística por evidência estrutural não é distinguida hoje: o nível da
   evidência (`verification_min_level`/`max_level`) está no registo mas não
   entra no eixo. É o próximo sinal natural a ligar, e não está ligado.

10. **`verifiable_rate` prometida vem da amostra histórica.** Se essa amostra
    foi recolhida num período em que a verificação corria melhor do que o
    normal, a promessa é optimista e a policy reverte mais depressa do que
    devia. O erro é conservador, mas é real.

## 16. Invariantes que têm de continuar verdadeiros

```
learning NUNCA autoriza uma acção
learning NUNCA escolhe modelo nem placement
learning NUNCA altera ToolSpec, PolicyEngine, semântica de evidência,
         semântica epistémica, semântica de verificação ou invariantes de segurança
learning SÓ escolhe entre comportamentos que já eram permitidos
uma activação é SEMPRE reversível e o histórico NUNCA é apagado
um desfecho por verificar NUNCA promove nada
correcção NUNCA se compra com velocidade
```

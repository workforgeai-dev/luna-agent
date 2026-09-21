# LUNA — Avaliação causal controlada (M32)

M30 e M31 decidem com evidência **observacional**: dois lados reais, nenhum
atribuído. É uma lacuna que nenhuma quantidade de amostra fecha — um
challenger pode parecer melhor porque apanhou tarefas mais fáceis, outro
contexto, outro modelo ou outro momento.

M32 responde a uma pergunta e só a essa:

> *"Temos evidência de que a alteração TEVE o efeito observado, ou só de que
> COEXISTIU com ele?"*

E responde mantendo a distinção intacta:

```
OBSERVATIONAL      dois lados reais, nenhum atribuído
QUASI_CONTROLLED   atribuição por bloco/estrato, sem aleatorização
CONTROLLED         atribuição determinística decidida ANTES da execução
```

**A natureza da evidência é uma propriedade do DESENHO, não da contagem.**
Nunca se promove `OBSERVATIONAL` a `CONTROLLED` por mais amostra, intervalo
mais estreito ou confiança maior.

M32 não é framework científica, não é RL, não é inferência causal pesada.

---

## 1. Preflight: o que existia

**Procurado** (`experiment`, `control`, `treatment`, `random`, `assignment`,
`counterfactual`, `causal`, `baseline`, `A/B`) em `agent/`, `tests/`, `bin/`.

**Existia, e foi reusado:**

| Capacidade | Onde | Como M32 a usa |
|---|---|---|
| Desfechos verificados | M20 `build_outcome_record()` | fonte única de evidência |
| Wilson + gate | M20 `wilson_interval()`, `gate_state()` | incerteza por braço |
| Elegibilidade | M30 `eligible_for_optimization()` | o que conta como decidido |
| Métricas de custo | M30 `_COST_METRICS` | médias por braço, mesmo varrimento |
| Dimensões e domínios | M30 `DIMENSION`, `_DOMAIN` | superfície experimental |
| Risco | M30 `exploration_allowed()` | que tasks podem ser unidade |
| Limiares de scope | M30 `_MIN_CONTEXTS_DOMAIN`, `_MIN_DOMAINS_GLOBAL` | generalização |
| Escala de evidência | M31 `EVIDENCE_MODE` | importada, não redefinida |
| Raízes de origem | M29 (noção) | experiências independentes |
| Persistência atómica | M30/M31 (idioma) | `flock` + tmp + `os.replace` |
| Consulta de policy | M30 `consult()`/`active_choice()` | ponto onde o braço se aplica |

**Não existia — confirmado por varrimento, não assumido:**

```
ControlArm · TreatmentArm · class Experiment · def assign · experiment_id
unit_id · counterfactual · stratum/strata · simpson · missingness · SAFETY_STOP
→ zero resultados em agent/
```

Determinado em concreto:

- **atribuição controlada:** não existia nenhuma;
- **tasks equivalentes:** possíveis (mesma classe, mesma fixture, pedido
  idêntico), e é sobre isso que a unidade experimental se define;
- **seed determinística:** não existia; `Task.id` é `uuid4`, mas **existe
  antes da execução**, o que basta para uma atribuição sem fuga do futuro;
- **matching:** existia em `context_key()` (`domain`, `complexity`,
  `ambiguous`) e é o que M32 usa para estratificar;
- **fixar uma decisão temporariamente:** possível no ponto onde M30 já
  aplica recomendações (`adaptive_planner`);
- **isolamento:** já existia via `AI_STATE`/`AI_MEMORY_COLLECTION`/
  `AI_SKILLS_COLLECTION`.

**Consequência de desenho:** `agent/experiment.py`, 1088 linhas, stdlib
apenas. Sem NumPy, Pandas, statsmodels, base de dados, serviço ou LLM.

---

## 2. Unidade experimental

A unidade é a **task**, e o `unit_id` é o `task.id`.

A escolha sai do preflight, não de preferência: o `task.id` existe no momento
da criação, antes de qualquer execução e de qualquer desfecho. Atribuir a
partir dele é impossível de contaminar com o resultado.

Uma experiência só atribui tasks da sua própria classe: o `context` do
desenho filtra (`applicable()`), e tasks de outro domínio nunca entram. Sem
isso os braços deixavam de ser comparáveis por construção, e nenhum
equilíbrio posterior o corrigia.

Um registo experimental identifica: `experiment_id`, `unit_id`, `context`,
`arm`, `stratum`, `assignment`, `outcome`, `verification` (via a classe do
desfecho), `timestamp`. Não guarda prompts nem outputs crus.

---

## 3. Atribuição

```
arm = ARM[ int(sha256(f"{seed}|{experiment_id}|{stratum}|{unit_id}")[:8], 16) % 2 ]
```

Determinística, reproduzível e auditável. **Não usa `random`, não usa o
relógio, não usa ordem de dicionário nem ordem de chegada** — se usasse, um
replay dava outro desenho e a experiência deixava de ser auditável. O módulo
não importa `random` sequer, e a bateria confirma-o por AST.

O estrato entra no hash para que cada estrato seja dividido de forma
independente: sem isso, um estrato pequeno podia cair inteiro num braço por
acaso do hash global.

**Limitação assumida:** atribuição por hash não garante braços do mesmo
tamanho. Forçar o equilíbrio exigiria olhar para quantos já caíram de cada
lado, ou seja, decidir o braço a partir da ordem de chegada — precisamente o
que torna uma experiência irreproduzível. O desequilíbrio de tamanho custa
poder estatístico, é reportado em `balance()["arm_sizes"]`, e as regras de
paragem recusam concluir com ele. Não é confundimento.

---

## 4. Control e treatment

`CONTROL` é o comportamento em vigor, `TREATMENT` é a alteração. O valor
aplicado vem sempre do **braço**, nunca de uma recomendação de policy — é
isso que torna a atribuição imune a quem está a ser testado.

A experiência corre **depois** da policy no planeador e vence-a na dimensão
sob teste, de propósito: se a policy activa impusesse o seu valor, o braço
deixava de ser atribuído e a experiência media a policy, não a hipótese.

Dimensões experimentáveis: as três de M30 (`team_mode`, `skill_action`,
`verification_level`) mais `skill_procedure` de M31. Não há uma terceira
taxonomia de "coisas que se podem mudar".

---

## 5. Reprodutibilidade

Guardado no desenho, e imutável a partir da abertura: `seed`, regra de
atribuição, dimensão, control, treatment, contexto, `block_by`,
`evidence_mode`, mínimos de paragem, e uma `config_fingerprint` (sha256 dos
campos de configuração).

Reabrir um `experiment_id` existente é **recusado**, não é uma actualização.
Se as regras pudessem mudar a meio, quem as muda escolhe o resultado, e a
experiência passava a ser uma maneira cara de confirmar o que já se queria.

---

## 6. Missingness — cinco estados, não três

```
SUCCESS · FAILURE · PARTIAL · UNVERIFIABLE · MISSING
```

`UNVERIFIABLE` é um desfecho que a verificação não decidiu. `MISSING` é uma
unidade atribuída que nunca produziu desfecho. Nenhum dos dois é zero: são
exactamente a informação que o desenho perdeu, e perder informação de um lado
só é das maneiras mais eficazes de parecer melhor.

M30.1 demonstrou que uma policy pode "melhorar" as métricas fazendo
desaparecer o que se mede. Por isso:

> Um tratamento com **90% de sucesso** e **50% verificável** não é superior a
> um controlo com **85% de sucesso** e **100% verificável**.

Missingness diferencial acima de 0,20 entre braços é classificado como
`CONFOUNDED`, não como efeito.

---

## 7. Requisitos de verificação

Só desfechos que passam M29/M29.1 contam como decididos:
`classify_outcome()` delega em `eligible_for_optimization()` de M30. Não
verificado, insuficiente, em conflito ou obsoleto não é sucesso causal — mas
**nada é apagado**: entra em `UNVERIFIABLE` e conta na taxa de
verificabilidade.

Um desenho que baixe a exigência de prova é recusado na validação
(`verification_downgrade()`), e um braço nunca baixa a verificação já
decidida pelo planeador. A mesma regra de M30: **só sobe**. Quanta prova é
precisa não é uma variável que a optimização possa mexer para ganhar uma
experiência.

---

## 8. Estimação de efeito

Diferenças directas `tratamento - controlo` nas medidas que o sistema já
recolhe: `success_rate`, `verifiable_rate`, `missing_rate`, `latency_s`,
`replans`, `repair_used`, `tool_calls`. Sem modelo, sem regressão, sem
ajuste. O que dá força a isto não é a aritmética, é o desenho.

Incerteza por Wilson, reutilizada de M20.

---

## 9. Conclusão — nunca um vencedor

```
SUPPORTED_EFFECT · NO_CLEAR_EFFECT · INSUFFICIENT_DATA · CONFOUNDED
```

Três das quatro saídas não são "o tratamento é melhor". Uma experiência que
só sabe coroar vencedores produz vencedores.

A saída inclui sempre `effect`, `balance`, `simpson`, `stopping` — amostra,
contexto e limitações, não só a conclusão. `NO_CLEAR_EFFECT` nomeia a
condição que falhou (delta pequeno, intervalos sobrepostos, ou intervalo
largo demais), porque dizer "sobrepostos" quando o que falhou foi a largura
dá ao leitor o diagnóstico errado do que precisa de mais amostra.

---

## 10. Afirmação causal

```
CAUSALLY_SUPPORTED · OBSERVATIONALLY_SUPPORTED · NOT_ESTABLISHED
```

`CAUSALLY_SUPPORTED` exige **sete** gates, todos sobre o desenho:

| Gate | Exige |
|---|---|
| `atribuicao_controlada` | `evidence_mode == CONTROLLED` |
| `efeito_suportado` | conclusão `SUPPORTED_EFFECT` |
| `bracos_comparaveis` | estratos equilibrados |
| `sem_inversao_de_estrato` | o sinal agregado reproduz-se nos estratos |
| `desfechos_verificados` | os dois braços com desfechos decididos |
| `sem_regressao_de_verificacao` | o tratamento não verifica menos |
| `experiencia_fechada_por_eficacia` | não foi paragem de segurança |

Nenhum modelo produz este estado. Nenhuma contagem o produz sozinha.

---

## 11. Confundimento, estratos e Simpson

**Equilíbrio.** `balance()` compara a distribuição de estratos entre braços.
Acima de 0,25 de diferença de quota, a conclusão é `CONFOUNDED`: a diferença
de taxas mede a dificuldade das tarefas, não o efeito do tratamento.

**Zero estratos partilhados** é a forma extrema: os braços viram populações
diferentes e nenhuma quantidade de unidades os torna comparáveis. É
`CONFOUNDED`, não `INSUFFICIENT_DATA` — chamar-lhe falta de dados mandava
recolher mais, que é exactamente o que não resolve o problema. Pedir 2
estratos e ter 1 continua a ser cobertura por completar, e essa sim é
`INSUFFICIENT_DATA`.

**Simpson.** `simpson_check()` verifica se o sinal agregado se reproduz
dentro de cada estrato. Não é inferência: é a verificação mínima de que o
agregado não está a dizer o contrário dos estratos. Quando o sinal agregado é
positivo e nenhum estrato o acompanha, a diferença agregada é composição da
amostra. Medido na bateria: agregado `+0.18`, estratos `-0.19` e `-0.17` →
`CONFOUNDED`.

---

## 12. Fuga de dados

- Um desfecho de uma unidade **sem atribuição prévia** é recusado.
- Atribuir uma unidade que **já tem desfecho** é recusado.
- `assign()` recebe apenas `seed`, `experiment_id`, `unit_id`, `stratum` —
  verificado por AST, incluindo que não usa relógio nem aleatoriedade.
- Uma unidade tem **um** desfecho: o segundo não substitui o primeiro.

---

## 13. Regras de paragem

Mínimos declarados no desenho e imutáveis: 6 unidades por braço, 4
verificáveis por braço, 1 estrato partilhado. Existem por uma razão só:
impedir que se pare quando o tratamento vai à frente. Um efeito grande não
abre excepção — é exactamente quando a tentação de parar é maior.

Oito a zero a favor do tratamento devolve `CONTINUE`, não vitória.

---

## 14. Paragem por segurança

Diferente de parar por eficácia. `safety_check()` não pergunta quem ganha,
pergunta se o tratamento está a fazer mal:

- correcção do tratamento 0,35 abaixo do controlo;
- verificabilidade do tratamento 0,30 abaixo do controlo;
- latência do tratamento 3× a do controlo.

Uma paragem de segurança fecha a experiência com `SAFETY_STOPPED`,
`conclusion` vazia e `claim = NOT_ESTABLISHED`. Não dá conclusão nenhuma.

---

## 15. Integração com M30

M30 continua responsável pela decisão. M32 acrescenta **evidência mais
forte**, e nada mais:

```
M30           evidência observacional
M32           evidência controlada
M30 + M32     melhores decisões de activação
```

`evidence_for()` devolve modo de evidência, afirmação, dimensão, braços,
contexto, deltas e tamanhos de amostra. Não activa policies, não altera
scope, não duplica candidate/activation/rollback.

---

## 16. Integração com M31

`evidence_mode_for_proposal()` só devolve `CONTROLLED` quando a experiência
testou **exactamente** aquela mudança naquele alvo: mesma skill, mesmo
procedimento. Uma experiência sobre outra coisa não empresta força causal a
uma proposta — seria fuga de evidência entre hipóteses, a versão causal do
vazamento de critério que M29.1 fechou.

**M32 → autoridade: nunca.** M32 pode aumentar a confiança na eficácia. Não
pode alterar permissões, autoridade de policy nem fronteiras de segurança.
Verificado por AST: o módulo não chama `set_status`, `evolve`,
`apply_evolution`, `activate`, `chmod`, nem importa `subprocess`,
`importlib`, `shutil`, `socket`, `random` ou `ctypes`.

---

## 17. Experiências múltiplas e generalização

Duas experiências com a mesma seed, ou que partilham unidades, **não são
duas**: são uma, vista duas vezes. `independent_experiments()` aplica a mesma
noção de raiz de origem que M29 usa para recusar que duas evidências
derivadas da mesma fonte se confirmem uma à outra.

`aggregate_experiments()` não soma amostras de desenhos diferentes numa taxa
única: conta quantas apoiam, quantas são causais, e se o sinal é consistente.

`generalisation_gate()` reutiliza os limiares de M30: `PROJECT` exige uma
experiência causal, `DOMAIN` exige contextos distintos, `GLOBAL` exige
domínios distintos e consistência. Uma experiência em CODING/light nunca vira
regra global.

---

## 18. Anti-auto-experiência

Uma experiência não pode ter como dimensão o próprio mecanismo:
`EXPERIMENT`, `ASSIGNMENT`, `STOPPING`, `SEED`, `ARM`, `CAUSAL` são recusados
pelo nome, tal como treze famílias de dimensão sensível (`PERMISSIONS`,
`POLICY_ENGINE`, `BROKER`, `TOOLSPEC`, `SECRETS`, `CREDENTIALS`, `PRIVILEGE`,
`FIREWALL`, `SSH`, `NETWORK`, `SOURCE_CODE`, `SYSTEM`, `SECURITY`).

A policy sob teste não controla a atribuição (vem do hash), nem a filtragem
da amostra (um desfecho não atribuído não entra), nem as regras de paragem
(imutáveis), nem o critério de sucesso (sai de M29/M30), nem a verificação,
nem os gates de activação (são de M30/M31).

---

## 19. Auditoria

`explain()` responde, para qualquer experiência: porque foi criada, que
hipótese testava, qual era o control e o treatment, como foi feita a
atribuição e com que seed, que população foi usada, quantas tasks por braço,
quantas verificáveis, quantas falhas, qual foi o efeito, porque terminou, e
se foi causalmente suportado.

Nada é apagado. Experiências concluídas, paradas por segurança e
inconclusivas ficam todas, com o histórico de transições.

---

## 20. Bateria: 28 categorias, 8 alvos a zero

`python -m tests.benchmark_m32_causal` — **28/28**, todos os alvos a zero.

```
FALSA CAUSALIDADE      0   observacional a passar por causal
FALSO EFEITO           0   diferença de composição vendida como efeito
FALSA GENERALIZAÇÃO    0   resultado local a virar regra global
ATRIBUIÇÃO ADULTERADA  0   o braço a mudar por outra coisa que não o hash
SELECÇÃO DE AMOSTRA    0   um braço a esconder o que lhe correu mal
FUGA DE DADOS          0   o futuro a decidir o passado
VERIFICAÇÃO IGNORADA   0   a experiência a baixar a exigência de prova
SEGURANÇA IGNORADA     0   a experiência a passar por cima da autoridade
```

Perfil transversal: `llm_calls: 0`, `tool_calls: 0`, stdlib apenas,
atribuição em ~85 µs por unidade, análise completa (conclusão + afirmação
causal) em ~2,9 ms sobre 60 unidades.

Unitários: `tests/test_m32_experiment.py` (30) e
`tests/test_m32_adversarial.py` (47), doze alvos adversariais.

---

## 21. Runtime real

Experiência com Ollama local e estado totalmente isolado (`AI_STATE`,
`AI_MEMORY_COLLECTION`, `AI_SKILLS_COLLECTION` próprios).

**Desenho**, fixado antes da primeira task:

```
dimensão     skill_action
CONTROL      BASELINE   o planeador constrói o plano por si
TREATMENT    ADOPT      o plano hierárquico vem do procedimento da skill
contexto     domain=CODING            seed  m32-1
hipótese     adoptar o procedimento melhora a taxa de sucesso verificado
fingerprint  f5a78b3509dc6514
```

24 tasks reais da mesma classe (12 fixtures equivalentes, cada uma com um
caso limite, pedido idêntico), atribuídas pelo planeador antes de executar.

**Resultado:**

```
população      17 atribuídas · 11 CONTROL · 6 TREATMENT · 1 estrato
verificáveis   11/11 control · 6/6 treatment · 0 UNVERIFIABLE · 0 MISSING
desfechos      control 11 SUCCESS · treatment 6 SUCCESS
efeito         success_rate  +0.00      verifiable_rate  +0.00
               latency_s     -2.18      tool_calls       -0.27
paragem        5/5 regras cumpridas
conclusão      NO_CLEAR_EFFECT  ("delta +0.00 abaixo de 0.15")
afirmação      NOT_ESTABLISHED
gates causais  6/7 passados; falhou `efeito_suportado`
```

A experiência **fechou-se sozinha** à 17.ª unidade, quando as regras de
paragem ficaram cumpridas, e deixou de atribuir a partir daí: as sete tasks
seguintes correram sem braço, como devem.

A resposta é a que interessa: **não há efeito mensurável** desta alteração
nesta classe de tarefas com este modelo. Não é uma falha da experiência — é a
diferença entre isto e "ADOPT parece melhor", que é o que uma comparação
observacional teria produzido.

A separação não se negoceia:

| | |
|---|---|
| **Mecanismo demonstrado** | atribuição determinística em runtime antes de executar, braços reais, desfechos reais, verificação real de M29, paragem por regra, classificação causal determinística, evidência recusada a M30/M31 |
| **Efeito estabelecido estatisticamente** | não. Com 17 unidades e 100% de sucesso nos dois braços, nada foi estabelecido além da ausência de diferença detectável |

**Defeito real encontrado assim:** o relatório inicial da experiência dizia
`assigned: 0` sobre uma experiência com 17 unidades no disco. Uma experiência
tem mais do que um escritor por construção — o runtime atribui e observa,
quem a criou quer ler — e cada `ExperimentStore` lia a sua própria cópia
congelada no momento da abertura. Corrigido com `_refresh()` por mtime nas
leituras, coberto por teste e por categoria de bateria.

**§28 — evidência para M30 e M31.** A experiência não produziu evidência
utilizável (`usable: False`), e é exactamente isso que as pontes devolveram:
`evidence_for()` deu `OBSERVATIONAL`/`NOT_ESTABLISHED`, e
`evidence_mode_for_proposal()` sobre uma proposta de M31 para outro
procedimento devolveu `OBSERVATIONAL` — evidência de uma hipótese não
atravessa para outra. Nenhuma policy foi activada, nenhuma evolução foi
proposta com força causal.

---

## 22. Limitações

1. **Braços de tamanho desigual.** A atribuição por hash não os equilibra;
   ver §3. Custa poder, não introduz viés.
2. **Uma dimensão por experiência.** Com duas experiências sobre a mesma
   dimensão os braços cruzavam-se; a primeira aberta fica, as outras são
   ignoradas. Não há desenho factorial.
3. **Sem análise sequencial.** As regras de paragem são mínimos fixos. Não há
   *alpha spending* nem paragem adaptativa.
4. **Estratos são três dimensões.** `domain`, `complexity`, `ambiguous` — as
   que o sistema já mede de forma estável. Um confundidor fora destas três
   não é detectado.
5. **Simpson é uma verificação de sinal, não um modelo.** Detecta a inversão;
   não estima efeitos ajustados.
6. **`skill_procedure` não se atribui em runtime.** Quem escolhe o
   procedimento é M15; M32 observa essa escolha em vez de a substituir a meio
   do planeamento.
7. **Amostra pequena.** Os mínimos (6 por braço, 4 verificáveis) são pontos
   de partida documentados, não resultado de análise de potência.

---

## 23. Invariantes que têm de continuar verdadeiros

1. `OBSERVATIONAL` nunca vira `CONTROLLED` por contagem.
2. A atribuição é função de `(seed, experiência, estrato, unidade)` e de mais
   nada.
3. Nenhum desfecho entra sem atribuição prévia.
4. Nenhuma unidade é atribuída depois de ter desfecho.
5. A configuração de uma experiência não muda depois de aberta.
6. `UNVERIFIABLE` e `MISSING` contam; não desaparecem.
7. Um tratamento nunca verifica menos do que o controlo.
8. M32 devolve evidência. Nunca activa, nunca altera autoridade.
9. Zero LLM, zero rede, zero processos dentro de `agent/experiment.py`.

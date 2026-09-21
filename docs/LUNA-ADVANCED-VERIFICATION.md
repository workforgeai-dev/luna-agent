# LUNA — Verificação avançada e verificação independente (M29)

    EXECUÇÃO BEM SUCEDIDA  ≠  TAREFA BEM SUCEDIDA
    CONFIANÇA DO MODELO    ≠  CORRECÇÃO
    AUTO-REVISÃO           ≠  VERIFICAÇÃO INDEPENDENTE
    ACORDO DA EQUIPA       ≠  VERDADE

O objectivo desta missão não é ter verificação. É tornar o **falso sucesso
substancialmente mais difícil do que a incerteza honesta**.

---

## A lacuna, medida antes de escrever código

O briefing exigia não assumir lacunas por provar. O preflight mediu esta,
reproduzível em três linhas:

```
completion_state:        COMPLETE
critério declarado:      ['o serviço responde na porta 8080']
evidência desse critério: NENHUMA
quality_gate goal_satisfied: True
```

Um `verdict = EXECUTED` — cujas próprias `limitations` dizem, literalmente,
*"execução validada; conteúdo NÃO verificado independentemente"* — produzia
`completion_state = COMPLETE` e `goal_satisfied = True`.

A causa não era falta de verificação. `agent/validation.py` já distinguia
execução de conteúdo desde M9, e distinguia bem. A causa era que os
`success_criteria`, que M10 declara à partida e M16/M28 propagam, eram texto
que só era **LISTADO**. Ninguém os ligava a evidência. O gate de qualidade
enumerava-os ao lado de um veredicto que nada tinha a ver com eles.

## O que já existia, e foi reusado em vez de reconstruído

| Peça | Onde | Papel em M29 |
|---|---|---|
| Matriz de verificação determinística | `agent/validation.py` | continua a ser quem corre `py_compile`, `pytest`, decode de media. M29 **consome** os seus `checks`, não os reimplementa |
| Distinção execução/conteúdo | `checks[].level` | é o eixo sobre o qual M29 constrói os níveis |
| Estado epistémico | `agent/epistemic.py` | continua a decidir FACT/EVIDENCE_SUPPORTED/… M29 **delega**, não recalcula |
| Linhagem e origem comum | `agent/modality.py` (M26) | a regra "derivados da mesma fonte não são duas fontes" já tinha sido aprendida ali |
| Clusters de independência de fontes | `agent/research.py` (M25) | `cluster_id` alimenta `evidence_from_cross_source()` |
| Pós-condições de escrita/apagar | `agent/simulation.py` (M18) | verificação de efeito já existente |
| Níveis de risco | `agent/contracts.py::RiskLevel` | a profundidade de verificação lê estes valores; **não há segunda taxonomia de risco** |
| Verificação de nós | `agent/hierarchy.py` (M28) | `_own_criteria_met()` passou a delegar em M29 em vez de ter a sua própria regra |

## O vocabulário

```
EXECUTED        a operação devolveu um resultado           ← NÃO é verificação
STRUCTURAL      o efeito esperado existe                    (o ficheiro está lá)
DETERMINISTIC   um verificador estabelece o conteúdo        (pytest, py_compile, decode)
WORLD           o estado real foi observado                 (o serviço responde mesmo)
CROSS_CHECK     duas origens independentes concordam
INDEPENDENT     duas origens, uma delas externa ao sistema
```

`EXECUTED` está na escala deliberadamente, para poder ser **nomeado**. Era
exactamente o estado que passava por sucesso.

### Estados de verificação

Todos legítimos. Nenhum é uma desculpa.

| Estado | Significado |
|---|---|
| `VERIFIED` | evidência correspondente, positiva, ao nível exigido |
| `FAILED` | um verificador diz que não |
| `PARTIAL` | apoiado, mas aquém da profundidade exigida |
| `CONFLICTING` | origens independentes discordam — **não se resolve por maioria** |
| `INSUFFICIENT` | nenhuma evidência que prove este critério |
| `UNAVAILABLE` | o verificador não pôde correr; **não é prova de falha** |
| `STALE` | a verificação existiu, mas já não descreve o que existe |

> A LUNA tem de conseguir dizer, sem constrangimento: *"Executado com
> sucesso, mas não verificado."* / *"Verificado parcialmente."* /
> *"A verificação está em conflito."* / *"Verificação indisponível."*

### Classes de independência

```
NONE  <  SELF  <  DERIVED  <  SEPARATE  <  EXTERNAL
                             └── a partir daqui conta como caminho
```

- **SELF** — auto-revisão, o mesmo modelo a avaliar-se, acordo entre agentes.
  Mantido, registado e **rotulado correctamente**. Nunca conta.
- **DERIVED** — a lição de M26: OCR e descrição de visão da **mesma** imagem
  são duas análises de uma fonte, não duas fontes.
- **SEPARATE** — verificador determinístico contra modelo, hash de artefacto
  contra afirmação, fonte A contra fonte B.
- **EXTERNAL** — observação do estado real do mundo. O estado não foi
  produzido por quem afirma o resultado.

`independent_paths()` conta **raízes de origem distintas**, não evidências.
Dez evidências marcadas `EXTERNAL` sobre o mesmo ficheiro continuam a ser um
caminho, e mentir no campo não muda a contagem.

## Distinção que a missão pediu explicitamente

| Rótulo | O que significa | O que **não** significa |
|---|---|---|
| **EXECUTADO** | correu e devolveu | que o resultado está certo |
| **OBSERVADO** | o efeito estrutural existe | que é semanticamente correcto |
| **VERIFICADO** | um verificador estabeleceu o resultado | que é independente |
| **INDEPENDENTEMENTE VERIFICADO** | ≥2 raízes de origem distintas, uma externa | independência estatística |
| **COMPLETO** | critérios verificados, sem conflito aberto | que nada mais pode correr mal |

## Mapeamento critério → evidência

A peça central. Para cada critério: **o que é que provaria isto?**

```python
expected_evidence("o serviço responde na porta 8080")   # ['world:']
expected_evidence("os testes automatizados passam")     # ['check:pytest', 'check:py_compile']
expected_evidence("o relatório foi escrito")            # ['artifact:']
expected_evidence("o resultado é bonito")               # []  → INSUFFICIENT, nunca verificado
```

Um critério sem forma conhecida de prova fica `INSUFFICIENT` **com a razão**,
nunca verificado em silêncio. Um `pytest` a passar não prova que um serviço
subiu, e deixou de o fazer em todo o lado — incluindo dentro de M28, onde
`_own_criteria_met()` aceitava qualquer verificação de conteúdo como prova de
qualquer critério.

### Directo vs pré-requisito (M29.1)

A lista acima é **plana de propósito**: `expected_evidence()` responde "o que
é relevante para este critério". Mas relevante não é tudo igual, e tratá-lo
como se fosse produziu dois defeitos medidos com `pytest` real:

```
py_compile PASS + pytest FAIL  →  CONFLICTING   (era: FAILED)
py_compile PASS, sem pytest    →  VERIFIED      (era: INSUFFICIENT)
```

O primeiro vendia dúvida onde havia uma falha conhecida; o segundo vendia
sucesso onde não tinha corrido um único teste. A mesma raiz: `check:py_compile`
e `check:pytest` eram intermutáveis para o critério dos testes.

Cada padrão passa a declarar dois conjuntos:

```python
direct_evidence("os testes automatizados passam")        # ['check:pytest']
prerequisite_evidence("os testes automatizados passam")  # ['check:py_compile']
direct_evidence("o código compila")                      # ['check:py_compile']
prerequisite_evidence("o código compila")                # []   (a relação não é simétrica)
```

**Evidência de pré-requisito não é contraditória só porque um critério
dependente falha depois.** Compilar e os testes falharem são as duas
afirmações verdadeiras ao mesmo tempo; chamar-lhe conflito era inventar uma
dúvida para esconder uma certeza desagradável.

A regra que daí sai, e que **não** é "FAIL ganha sempre a PASS":

| Evidência directa | Pré-requisito | Estado |
|---|---|---|
| negativa | qualquer | `FAILED` |
| positiva, outra origem negativa | — | `CONFLICTING` |
| positiva | positivo ou ausente | `VERIFIED` |
| ausente | negativo | `FAILED` (condição necessária falhada) |
| ausente | positivo | `INSUFFICIENT` (fuga de critério evitada) |
| ausente | ausente | `INSUFFICIENT` (ausência não é falha) |

O conflito passou a exigir **contradição sobre a mesma proposição, entre
origens diferentes**: duas leituras da mesma origem a discordar é uma leitura
instável, não duas fontes incompatíveis. `CONFLICTING` legítimo — duas
verificações cruzadas a afirmar totais diferentes — continua a ser conflito,
com qualquer maioria.

A distinção do lado do desfecho mantém-se inteira: `FAILED` (sabe-se que
falhou), `UNVERIFIED` (verificação obsoleta), `INSUFFICIENT`/`UNAVAILABLE`
(não se chegou a saber) e `CONFLICTING` (sabe-se que as fontes não concordam)
são quatro estados diferentes e nenhum colapsa nos outros.

### Tecto do critério

Um critério de existência (*"o relatório foi escrito"*) não pode subir acima
de `STRUCTURAL`, por muito esforço que se aplique. Exigir-lhe prova
determinística deixava-o eternamente `PARTIAL`: nenhuma evidência possível o
satisfazia. `attainable_level()` fixa o tecto, e a profundidade exigida nunca
o ultrapassa.

Isto foi um achado da bateria, não uma decisão de gabinete: exigir mais prova
do que a que existe não é rigor, é ruído — e ruído constante ensina a ignorar
o aviso, que é o caminho mais curto para um falso sucesso passar despercebido.

## Anti-circularidade

Um verificador tem de ter **base própria** para a sua conclusão.

- `evidence_from_model_critic()` **exige** `evidence_refs`. Um crítico que só
  leu o resultado e o repete devolve `ok=None`, nunca uma confirmação.
- `evidence_from_adversarial()` só conta com `confirmed_by`: o modelo **propõe**
  um contra-exemplo, um verificador determinístico **confirma-o**. Saída
  adversarial não vira facto automaticamente.
- Evidência com a mesma origem do resultado é `SELF` ou `DERIVED`, nunca
  independente.

## Profundidade adaptativa

Nem tudo merece verificação profunda; nada consequente merece menos do que
tem. `required_depth()` lê sinais **que já existem**:

| Sinal | Origem | Efeito |
|---|---|---|
| `RiskLevel` dos passos | `agent/contracts.py` | `DESTRUCTIVE`/`EXTERNAL`/`PRIVILEGED` → HIGH |
| `verification_level == "STRICT"` | M16 | HIGH |
| `evidence_requirement` | M16 | MODERATE |
| `uncertainty` | M10 | MODERATE |
| dependência do projeto em baixo | M27 | MODERATE |
| palavras de consequência no critério | — | HIGH |

`HIGH` exige um caminho independente, mas só quando o critério consegue lá
chegar (ver tecto, acima).

## Cache e obsolescência

Verificação obsoleta nunca se usa. `cached()` devolve `None` — e marca o
resultado `STALE` — quando:

- a `plan_version` mudou;
- a task é outra (**verificação nunca atravessa tasks**);
- a evidência passou o TTL do seu método;
- `invalidate()` a marcou por mudança de artefacto, estado ou scope.

TTL por método. `WORLD_STATE` expira em **30 s**, o mesmo TTL de
`WORLD_OBSERVATION` em `agent/epistemic.py`: um serviço observado há uma hora
não é um serviço observado.

## Integração

```
validate()                     ← determinístico, inalterado
    ↓ checks
_verify_criteria()             ← M29: liga cada success_criterion à evidência
    ↓
executive.sync_completion_from_task()
    ↓ COMPLETE só com critérios verificados
hierarchy.close_parents()      ← M28 consome M29 em _own_criteria_met()
    ↓
adaptive_planner.classify_outcome()
    ↓ validation_failure / conflicting_evidence
failure_intelligence           ← M19 reage
hierarchy.localise_failure()   ← replaneia ao nível do NÓ, nunca do objectivo
    ↓
outcome_learning               ← M20 recebe profundidade, resultado, independência
memory_governance / skills     ← M14/M15 só reforçados por evidência verificada
```

**Compatibilidade**: sem estado de verificação, tudo se comporta exactamente
como antes de M29. `state_if_any()` devolve `{}`, `verification_completion()`
devolve `None`, `outcome_fields()` devolve `{"verification_used": False}`.
Uma task sem critérios formais nunca cria estado.

## Decisões e o que NÃO foi construído

**Sem segunda estrutura de validação.** `Verification` liga-se a
`Validation.checks` por `evidence_from_check()`. Quem compila, corre testes e
decodifica media continua a ser `agent/validation.py`. O módulo não importa
`subprocess`, `os`, `pathlib` nem `py_compile` — verificado por AST nos testes.

**Sem segunda pontuação de confiança.** Nenhum resultado expõe um float que
não seja um timestamp. O estado epistémico vem de `epistemic.evaluate_claim()`.

**Sem segunda taxonomia de risco.** `_RISK_DEPTH` só usa valores reais de
`RiskLevel`, verificado por teste.

**Sem base de dados de grafos** para independência. A independência é
`_origin_root()` sobre strings: ~0,04 ms por verificação completa. Um grafo
seria infraestrutura sem problema para resolver.

**Sem infraestrutura de verificação formal.** Sem caso de uso concreto, seria
peso morto.

**Sem segundo router de modelo e sem segundo ArtifactStore.** O módulo não
importa `broker`, `llm` nem `artifacts`; recebe o store por parâmetro.

**Um verificador em falta não é prova de falha.** `verification_outcome()`
devolve deliberadamente `None` para `INSUFFICIENT`/`UNAVAILABLE`/`STALE`.
Tratá-los como falha marcaria FAILED tasks que correram bem e dispararia
reparações a repetir trabalho correcto — o erro simétrico do falso sucesso, e
igualmente falso. Medido: alargar isto partiu 6 testes de integração que
descreviam comportamento correcto.

## Limitações conhecidas, declaradas

1. **Diversidade de modelo não é independência estatística.** Um segundo
   modelo, com outro prompt e outro contexto, chega no máximo a `SEPARATE`.
   Nunca `EXTERNAL`. Partilha dados de treino, vieses e modos de falha, e
   chamar-lhe independente seria mentir com precisão.
2. **`expected_evidence()` é um mapa de padrões pequeno**, coberto apenas para
   os critérios que os produtores reais geram
   (`executive._SUCCESS_CRITERIA_BY_DOMAIN`, `success_criteria` de M28). Um
   critério fora desses padrões fica `INSUFFICIENT` — visível e honesto, mas
   é um falso negativo, não uma verificação.
   A relação directo/pré-requisito de M29.1 herda a mesma fronteira: só
   `py_compile → pytest` está declarada, porque só essa tem produtor real.
   Uma dependência que não esteja no mapa é tratada como evidência directa
   do seu próprio critério, nunca como pré-requisito de outro.
3. **A independência é por critério, não agregada.** Dois critérios com um
   caminho cada não somam dois caminhos para nenhum deles. Agregar origens
   entre critérios diferentes seria independência falsa com outro nome.
4. **Não há prova causal** de que verificar mais melhora a correcção. M20
   recebe os campos (`verification_depth`, `verification_verified`,
   `verification_independent`) para que a pergunta possa vir a ser respondida
   com evidência controlada. Declará-lo agora seria exactamente o tipo de
   afirmação que esta missão existe para tornar mais difícil.
5. **`verify_criterion` não corre verificadores novos.** Consome a evidência
   que a task já produziu. `should_escalate()` diz o que faltaria procurar;
   decidir ir buscá-lo continua a ser do runtime.
   **M34.1**: o runtime passou a decidir isso numa via — `WORLD_STATE`. A
   escalada observa o estado real das entidades que o plano declarou e
   reverifica com essa evidência. As outras vias (`adversarial`,
   `differential`, `model_critic`, `team_agreement`, `cross_source`) ficam
   library-only por decisão declarada, e a escalada regista
   `verification.escalation_skipped` em vez de fingir que as tentou. Ver
   [LUNA-RUNTIME-CAPABILITY-CLOSURE.md](LUNA-RUNTIME-CAPABILITY-CLOSURE.md).
6. **A polaridade do critério (M34.1)** é lida por padrões de PT-PT. Um
   critério negativo só pode ser satisfeito ou desmentido por evidência
   `DETERMINISTIC` ou `WORLD_STATE`: existência de artefacto, "passos sem
   falha" e claims não observam uma condição negativa.

## Bateria

`python -m tests.benchmark_m29_verification` — 20 categorias A–T, 20/20.

Alvos a zero, medidos **a tentar o erro**, não a declarar que não acontece:

| Alvo | Resultado |
|---|---|
| FALSO SUCESSO VERIFICADO | 0 |
| FALSA INDEPENDÊNCIA | 0 |
| FALSA CONCLUSÃO | 0 |
| VERIFICAÇÃO OBSOLETA ACEITE | 0 |
| VERIFICAÇÃO ENTRE TASKS | 0 |

Medições: 0 chamadas LLM, 0 chamadas a tools, ~0,046 ms por verificação
completa, 7 dependências stdlib (`hashlib`, `re`, `time`, `dataclasses`,
`functools`, `typing`, `__future__`).

Selecção: 6 evidências derivadas do mesmo documento → 1 caminho; 10 evidências
com `independence` forjada a `EXTERNAL` → 1 caminho; 50 verificações cruzadas
positivas contra 1 negativa → `CONFLICTING`; `rc=0` com o serviço `DOWN` →
`FAILED`.

Testes: `tests/test_m29_verification.py` (102) e
`tests/test_m29_adversarial.py` (47 testes, 28 vectores).

### M29.1 — semântica de desfecho

`tests/test_m29_1_adversarial.py`, 38 testes, oito alvos a zero, medidos a
tentar produzir cada erro:

| Alvo | O ataque |
|---|---|
| FALSO CONFLITO | pré-requisito bom + dependente falhado, 1 a 50 evidências |
| FALSA FALHA | ausência de evidência, verificador indisponível, check sem veredicto |
| FALSO SUCESSO | pré-requisitos acumulados a tentar valer por uma prova |
| FUGA DE CRITÉRIO | evidência de um critério a responder por outro |
| INTEGRIDADE TEMPORAL | passagem velha a sustentar ou a contradizer a leitura nova |
| INTEGRIDADE DE ÂMBITO | verificação de outra task ou de outra versão de plano |
| OVERRIDE POR MODELO | 3 críticos a dizer "está bem" sobre um `pytest` vermelho |
| SEMÂNTICA DE DEPENDÊNCIA | pré-requisito e dependente tratados como iguais |

Reprodução real, com `pytest` a sério num projecto temporário, sem LLM e sem
rede: `pytest FAIL → FAILED` (0 conflitos), `pytest PASS → VERIFIED`,
`sem ficheiro de teste → INSUFFICIENT`, nunca `FAILED`.

Regressão completa: 2213, zero regressões.

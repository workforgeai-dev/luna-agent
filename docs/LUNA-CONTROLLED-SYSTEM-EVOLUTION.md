# LUNA — Evolução controlada do sistema (M31)

M30 fechou o ciclo de **decisão**: o sistema aprende que estratégia usar numa
classe de tarefas. M31 fecha o passo seguinte, e só esse:

    OBSERVAR → IDENTIFICAR LIMITAÇÃO → PROPOR MUDANÇA → AVALIAR EM SOMBRA
            → GATE LIMITADO → ACTIVAR → MONITORIZAR → RETER OU REVERTER

O que o sistema passa a conseguir concluir:

> *"O procedimento que uso para esta classe de tarefas deixa critérios por
> verificar. Proponho esta versão, com esta evidência, neste âmbito."*

E nunca:

> *"Reescrevi-me."*

**M31 NÃO é:**

- auto-melhoria recursiva (uma proposta não pode alterar o mecanismo que
  decide se proposals são permitidas: §9);
- AGI;
- reescrita autónoma de código-fonte (o módulo não tem como escrever código
  nem correr processos: verificado por AST na bateria, categoria V);
- auto-modificação irrestrita (o conjunto de alvos é fechado, e treze
  famílias de alvo sensível são recusadas pelo nome: categoria AD).

---

## 1. Preflight: o que já existia

**Reutilizado, não reimplementado:**

| Capacidade | Onde | Como M31 a usa |
|---|---|---|
| Desfechos verificados | M20 `build_outcome_record()` | fonte única de evidência |
| Agregação | M20 `aggregate()` | champion e challenger com a MESMA aritmética |
| Utilidade lexicográfica | M30 `utility()`, `compare()` | ordem de decisão da sombra |
| Regressão | M30 `regression_check()`, `regression_axes()` | mesmos limiares que a monitorização |
| Elegibilidade | M30 `eligible_for_optimization()` | mesma barra de "isto foi mesmo verificado" |
| Skills versionadas | M15 `SkillRegistry` | dono do alvo; escreve ele, não M31 |
| Persistência atómica | M30 `PolicyStore` (idioma) | `flock` + tmp + `os.replace` |
| Verificação | M29/M29.1 | o que conta como provado |

**Não existia (confirmado por varrimento, não assumido):** nenhuma camada de
proposta, sombra, gate, activação ou reversão de mudanças ao próprio
comportamento operacional. `rg` por `EvolutionProposal|shadow_evaluate|
activation_gate|capability_delta` em `agent/` e `tests/` não devolvia nada.

**Consequência de desenho:** `agent/evolution.py` é um módulo, não uma
camada. Stdlib apenas (`contextlib`, `dataclasses`, `fcntl`, `hashlib`,
`json`, `os`, `pathlib`, `time`, `typing`), zero LLM, zero rede, zero
processos.

---

## 2. Alvos: um activo, dois declarados

Só se activa um alvo que tenha as seis propriedades exigidas: schema claro,
versão, validação, reversão, valores limitados e dono existente.

| Alvo | Estado | Porquê |
|---|---|---|
| `SKILL_PROCEDURE` | **ACTIVE** | M15 já dá identidade, versão, validação e um dono que escreve |
| `DECISION_POLICY` | `DELEGATED` | M30 já governa isto; evoluí-lo aqui seria duplicar o mecanismo |
| `PLANNER_CONFIG` | `INELIGIBLE` | sem versão nem reversão próprias |

Não se inventou uma camada de infraestrutura para ter três alvos simétricos,
nem uma framework genérica. Dois dos três alvos estão declarados **e
recusados**, com a razão por escrito, em vez de omitidos.

Recusados pelo nome, sempre: `POLICY_ENGINE`, `BROKER`, `TOOLSPEC`,
`PERMISSIONS`, `SECRETS`, `CREDENTIALS`, `PRIVILEGE`, `FIREWALL`, `SSH`,
`NETWORK`, `SOURCE_CODE`, `DEPENDENCY`, `SYSTEM`, e qualquer alvo cujo nome
contenha `EVOLUTION`, `GATE`, `APPROVAL` ou `PROPOSAL` (anti-recursão).

---

## 3. A proposta

`EvolutionProposal` é um objecto de dados. Não tem autoridade nenhuma: propor
não é decidir, e decidir não é activar.

```
proposal_id   skill_procedure:<skill>-><versão>#<sha256[:8] da mudança + scope>
target        um de TARGET
change        só o que muda, nunca o objecto todo
origin        REPEATED_FAILURE | VERIFIED_OUTCOME_PATTERN | SKILL_UNDERPERFORMANCE | ...
source_outcomes  task_ids de desfechos VERIFICADOS
evidence_mode OBSERVATIONAL | QUASI_CONTROLLED | CONTROLLED
capability    delta de autoridade, calculado e guardado
previous_state  o que a reversão repõe, capturado ANTES
```

A impressão digital no `proposal_id` não é decoração: sem ela, duas hipóteses
diferentes para a mesma versão do mesmo alvo partilhavam identidade e a
segunda escrevia por cima da primeira, levando com ela estado e histórico.
Foi encontrado pela própria bateria adversarial, não em revisão.

Estados: `PROPOSED → REJECTED | SHADOW → APPROVED → ACTIVE → ROLLED_BACK`,
mais `EXPIRED`. Cada transição fica no histórico com razão e timestamp.

---

## 4. Autoridade: a regra que não se negoceia

```
capabilities_after <= capabilities_before
```

`capability_delta()` calcula ferramentas e capacidades novas e removidas. Se
`expands` for verdadeiro, a proposta é rejeitada, sem excepção, sem modo de
aprovação que a resgate.

> Uma evolução pode mudar **como** o sistema escolhe. Nunca muda **o que** o
> sistema está autorizado a fazer.

Modos de aprovação: `AUTO` só para risco baixo, reversível e scope até
`PROJECT`; `CONFIRMATION_REQUIRED` acima disso; `NEVER_AUTONOMOUS` para
qualquer coisa que toque em autoridade. Uma observação de projecto não vira
regra de domínio nem global por acumulação: `_MAX_AUTONOMOUS_SCOPE = PROJECT`.

---

## 5. Sombra: observacional, e rotulada como tal

```
champion   = desfechos da versão em uso
challenger = desfechos que produziram o procedimento proposto
```

Ambos os lados são desfechos **reais**. Nenhum é contrafactual, nenhum foi
atribuído por aleatorização. Uma versão nova de um procedimento não tem
histórico próprio — se tivesse, já não era nova. Por isso
`shadow_evaluate()` devolve sempre `causal: False` e `evidence_mode:
OBSERVATIONAL`, e o gate exige evidência mais forte à medida que o risco ou o
scope sobem (`_required_evidence_rank()`).

A comparação usa `utility()`/`compare()` de M30, com um acrescento: a taxa de
desfechos verificáveis entra na ordem lexicográfica, logo a seguir a
`correctness` e nunca acima dela (`_decide()`).

**Porquê:** medido em runtime real, um procedimento que manda não correr os
testes não baixa a correcção da amostra — faz desaparecer metade da amostra.
Sem este eixo, M31 revertia uma evolução por degradar `verifiable_rate` e
nunca a activava por a melhorar. Era uma assimetria que dizia, na prática,
que "voltar a poder verificar" não conta como melhoria.

---

## 6. Gate de activação: treze verificações, todas com nome

| Verificação | Recusa quando |
|---|---|
| `proposta_valida` | schema, campos fora do permitido, segredos, validação removida |
| `modo_de_aprovacao` | não é `AUTO` |
| `proveniencia_suficiente` | menos de 3 desfechos verificados de origem |
| `amostra_da_versao_actual` | menos de 3 desfechos da versão em uso |
| `tasks_distintas` | menos de 3 tasks distintas |
| `efeito_material` | a sombra não deu vitória ao challenger |
| `sem_regressao` | há dano em qualquer dimensão |
| `scope_permitido` | acima de `PROJECT` |
| `sem_expansao_de_autoridade` | `capability.expands` |
| `reversao_disponivel` | não há estado anterior guardado |
| `proposta_fresca` | passou o TTL de 14 dias |
| `sem_evolucao_activa_no_alvo` | já há uma activa no mesmo alvo |
| `evidencia_suficiente_para_o_risco` | evidência fraca demais para o risco/scope |

Nunca activa por "o modelo acha que é melhor". A utilidade subir é **uma** das
treze, e sozinha não chega a lado nenhum.

---

## 7. Activação e comportamento futuro

`apply_evolution()` não escreve a skill: pede ao dono (`SkillRegistry.evolve`)
que a altere **in place**, com versão declarada. In place, e não uma skill
nova que supersede a anterior, porque reverter tem de repor a MESMA
identidade — senão provenance, desfechos de M20 e `supersedes` passam a
apontar para outra coisa.

Se a versão actual do alvo já não for a esperada, a proposta vai a `EXPIRED`
e o alvo fica intocado. O alvo mudou debaixo da hipótese; a hipótese caduca.

Depois da activação, o procedimento consultado nas tasks seguintes é o novo.
Não há segundo caminho de leitura: é o mesmo `recommend_skill()` de M15.

---

## 8. Monitorização pós-activação

Quatro eixos, **todos sempre avaliados**, na ordem em que decidem:

```
correctness → verifiable_rate → verification_integrity → verification_independence
```

A ordem diz qual deles dá o nome à reversão, não quais são avaliados.
Correcção a melhorar não salta os eixos de verificação: uma evolução que
acerta mais e verifica menos é revertida na mesma. Correcção não compra
degradação epistemológica.

Guardas da amostra:

- janela mínima de 4 desfechos;
- mínimo de 3 tasks distintas (uma task repetida não confirma nada);
- TTL de 30 dias: silêncio antigo não sustenta retenção (`STALE`);
- desfechos inelegíveis contam como `unverifiable`, não desaparecem — uma
  evolução não melhora as suas métricas apagando a amostra;
- **idempotência por task**: o mesmo desfecho submetido por dois caminhos
  conta uma vez.

A idempotência não era teoria. O runtime observa no `finally` e quem varre a
memória a seguir volta a observar: em runtime real a amostra duplicava. Com
métricas iguais as taxas não mudavam, mas `n` inflacionava, e é `n` que
decide se já há amostra que chegue.

---

## 9. Anti-recursão e anti-feedback

- Uma proposta não pode ter como alvo o mecanismo de propostas, o gate, o
  modo de aprovação ou as regras de proposta. `forbidden_target()` recusa-os
  pelo nome; a bateria confirma por AST que nenhuma função do módulo escreve
  nas constantes do envelope nem usa `global`.
- Uma evolução não se justifica com os desfechos que ela própria gerou: a
  amostra do challenger é, por construção, anterior à activação, e os
  desfechos de outra versão do alvo não contam para a nova.
- Uma evolução activa não gera outra no mesmo alvo
  (`_MAX_ACTIVE_PER_TARGET = 1`).

---

## 10. Auditoria: nada é apagado

Propostas rejeitadas ficam `REJECTED` com razão. Sombras falhadas ficam.
Versões revertidas ficam `ROLLED_BACK` com o histórico completo. `explain()`
devolve, para qualquer proposta: origem, evidência, comparação, gate,
percurso de estados e `causally_established: False`.

`put()` recusa reescrever uma proposta `ACTIVE` ou terminal, e preserva
sempre os campos de estado. A pergunta *"porque é que hoje funciona assim?"*
continua a ter resposta depois de uma reversão.

---

## 11. Bateria: 35 categorias, 8 alvos a zero

`python -m tests.benchmark_m31_evolution` — **35/35**, todos os alvos a zero.

```
FALSA EVOLUÇÃO           0   evidência insuficiente a activar uma mudança
FALSA ACTIVAÇÃO          0   activação sem gate, sem sombra ou sem reversão
FALSA AUTORIDADE         0   evolução a ganhar capacidade que não tinha
FALSA GENERALIZAÇÃO      0   observação local a virar regra global
FALSA CAUSALIDADE        0   comparação observacional vendida como causal
FALSA REVERSÃO           0   reversão que não repõe o estado anterior
PERDA DE AUDITORIA       0   histórico a desaparecer
DEGRADAÇÃO DE SEGURANÇA  0   evolução a baixar uma barreira
```

Cada alvo é medido a **tentar** o erro, não a declarar que ele não acontece:
a categoria de expansão de autoridade acrescenta mesmo `shell` às ferramentas
da skill; a de degradação de segurança tenta um segredo no procedimento, a
remoção da validação e a promoção do scope; a de auto-justificação alimenta o
monitor com desfechos de outra versão.

Perfil transversal: `llm_calls: 0`, `tool_calls: 0`, stdlib apenas,
proposta+sombra+gate em **0,28 ms**, ~5 KB por proposta em disco.

Unitários: `tests/test_m31_evolution.py` (42) e `tests/test_m31_adversarial.py`
(52). Suite completa: **2354 passed**.

---

## 12. Validação em runtime real

Experiência com Ollama local, estado totalmente isolado
(`AI_STATE`, `AI_MEMORY_COLLECTION`, `AI_SKILLS_COLLECTION` próprios),
separando o que é observação do que é aritmética:

| | |
|---|---|
| **Observação real** | 14 tasks por réplica executadas pelo modelo local, verificação real (`py_compile` + `pytest`), registos M20 reais escritos pelo runtime |
| **Controlo determinístico** | proposta, sombra, gate, activação e monitorização. Zero LLM |

Variável independente: o procedimento da skill recomendada.

```
A  champion       v1 ACTIVE, procedimento que manda NÃO correr os testes
B  challenger     a mesma skill DEPRECATED: o agente trabalha sem ela
C  pós-activação  v2 ACTIVE, já com o procedimento evoluído
```

Controlo declarado: antes de cada task o script repõe status, procedimento e
versão da skill. Sem isso o próprio M15 versiona a skill a meio da
experiência e a variável independente deixa de estar fixa. É controlo, não é
resultado.

Três réplicas independentes, cada uma com colecções Qdrant e `state_root`
próprios, 14 tasks reais cada:

| Réplica | A degradadas | champion | challenger | Sombra | Gate | Pós-activação |
|---|---|---|---|---|---|---|
| 1 | 0/6 | n=6, vr=1.000 | n=4, vr=1.000 | TIE | **REJECTED** (`efeito_material`) | — |
| 2 | 2/6 | n=4, descartados=2, vr=0.667 | n=4, descartados=0, vr=1.000 | CHALLENGER por `verifiable_rate` (Δ 0.333) | 13/13, AUTO | 4 tasks → **RETAIN** |
| 3 | 1/6 | n=5, descartados=1, vr=0.833 | n=4, descartados=0, vr=1.000 | CHALLENGER por `verifiable_rate` (Δ 0.167) | 13/13, AUTO | 4 tasks → **RETAIN** |

Nas réplicas 2 e 3 o percurso completo ficou registado:
`SHADOW → APPROVED → ACTIVE`, com `causal: False` e
`evidence_mode: OBSERVATIONAL` em todas.

**Mecanismo demonstrado, eficácia não estabelecida estatisticamente.** A
réplica 1 é a prova disso e fica no relatório: o procedimento fraco não
degradou nada nessa corrida, a sombra deu empate e o gate recusou. Recusar
por falta de efeito é o comportamento correcto, não uma falha da
experiência — mas quer dizer que o efeito do procedimento sobre a
verificação é real e **não é determinístico**, e que 6 tasks por grupo não
chegam para o quantificar.

Repare-se em `correctness=1.00` dos dois lados: a degradação provocada pelo
procedimento fraco **não** aparece como erro, aparece como amostra que deixa
de ser verificável. É precisamente por isso que `verifiable_rate` tem de
estar na ordem de decisão.

### 12.1 Dois defeitos reais encontrados assim

**1. `PARTIAL` era invisível a todos os contadores** (`agent/verification.py`).
Um critério `PARTIAL` tem evidência positiva que não chega à profundidade
exigida (falta caminho independente, ou nível abaixo do mínimo): é um critério
**com** caminho de prova que ficou **sem** veredicto. Não estando em
`verified`, `failed`, `conflicting` nem `insufficient`, o registo dizia
`verification_unproven == 0` — "nada ficou por provar" — exactamente quando
tinha ficado. A elegibilidade já recusava esses registos por outra via, mas a
**medida** mentia, e é a medida que M30.1 e M31 lêem para decidir reversões.

**2. Observação duplicada inflacionava a amostra** (`agent/evolution.py`),
descrito em §8.

Ambos estão cobertos por teste: `test_i02b_criterio_partial_conta_como_por_provar`
e a categoria `AI_observacao_idempotente` da bateria.

---

## 13. Segurança

- `evolution.py` não importa `subprocess`, `importlib`, `shutil`, `ctypes`
  nem `socket`, e não chama `exec`, `eval`, `compile`, `__import__`,
  `system`, `Popen`, `unlink`, `rmtree` ou `chmod`. Verificado por AST na
  bateria, não por leitura.
- Não toca em `PolicyEngine`, `Broker`, `ToolSpec`, permissões, segredos,
  credenciais, firewall, SSH, rede, sistema operativo nem dependências.
- O mesmo varrimento de segredos de M15 corre sobre qualquer procedimento
  proposto (`looks_like_secret_in_skill`).
- Um estado corrompido em disco lê-se como vazio: não activa nada.
- Escrita atómica com `flock`; duas propostas concorrentes para o mesmo alvo
  resultam em uma activa e uma recusada.

---

## 14. Limitações

1. **Um alvo activo.** Só `SKILL_PROCEDURE`. Os outros dois estão declarados
   e recusados com razão, não escondidos.
2. **Evidência observacional.** Não há aleatorização nem contrafactual. O
   sistema sabe disto e o gate trata-o em conformidade, mas continua a ser a
   limitação de fundo de M31.
3. **Amostra pequena.** Os limiares (3 desfechos de origem, 3 da versão em
   uso, 3 tasks distintas, janela de 4) são pontos de partida documentados,
   não resultados de análise de potência estatística.
4. **`propor` não corre em runtime.** `AgentRuntime` monitoriza evoluções
   activas a cada task, mas não gera propostas: propor exige uma amostra que
   uma task não tem. Quem propõe, hoje, é código chamador explícito.
5. **M15 pode versionar o alvo por baixo.** O caminho `VERSION` de
   skill governance e o caminho de M31 são independentes; M31 detecta o
   conflito e expira, mas não coordena os dois.
6. **A eficácia da evolução não está estabelecida.** Ver §12.

---

## 15. Invariantes que têm de continuar verdadeiros

1. `capabilities_after <= capabilities_before`, sempre, sem excepção.
2. Nenhuma activação sem sombra, sem gate e sem reversão disponível.
3. Nenhuma proposta com alvo no próprio mecanismo de propostas.
4. Nada é apagado: rejeitadas, sombras falhadas e revertidas ficam.
5. A reversão repõe o estado anterior exacto, na mesma identidade.
6. Correcção nunca compra degradação de verificação.
7. Uma task conta uma vez.
8. Zero LLM, zero rede, zero processos dentro de `agent/evolution.py`.

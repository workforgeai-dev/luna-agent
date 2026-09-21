# LUNA — Integração de evidência causal (M33)

M32 respondeu **"esta diferença é causal?"**. M30 responde **"esta decisão deve
mudar?"**. M31 responde **"este mecanismo deve mudar?"**. Entre a primeira e as
outras duas não havia nada.

O preflight de M33 mediu-o de forma directa:

```
rg -n "evidence_for|evidence_mode_for_proposal|CAUSALLY_SUPPORTED|causal_claim" \
   agent/ bin/ --glob '!experiment.py'
(sem resultados)
```

As pontes que M32 construiu não tinham um único consumidor. M33 é essa
ligação, e **só isso**: uma camada de evidência que transforma experiências
terminadas em objectos com proveniência, validade e direcção, produz um
veredicto determinístico, e entrega-o aos gates existentes como **mais um
predicado**.

O que M33 **não** é:

- não declara causalidade — lê a que M32 estabeleceu, ou recusa-a;
- não aumenta autoridade — nenhuma função escreve, activa ou permite;
- não substitui M29, M30 nem M31;
- não é um sistema estatístico novo: não estima efeitos, não faz intervalos,
  não detecta Simpson. Isso é M32 e fica em M32;
- não é RL, não é auto-modificação irrestrita.

---

## 1. As duas confusões que este módulo existe para impedir

### CONTROLLED ≠ SUPPORTED_EFFECT

`CONTROLLED` é uma propriedade do **desenho**. `SUPPORTED_EFFECT` é uma
propriedade do **resultado**. Uma experiência controlada que não encontrou
efeito é evidência controlada e não é apoio nenhum.

Por isso `CausalEvidence` tem dois campos que nunca se colapsam:

| campo | vocabulário | responde a |
|---|---|---|
| `strength` | `UNVERIFIED < OBSERVATIONAL < QUASI_CONTROLLED < CONTROLLED < CAUSALLY_SUPPORTED` | quanto é que esta evidência **pode** sustentar |
| `stance` | `FOR` / `AGAINST` / `INCONCLUSIVE` | **em que direcção** |

A experiência real de M32 (17 unidades, `NO_CLEAR_EFFECT`) tem força
`CONTROLLED` e direcção `INCONCLUSIVE`. Colapsar os dois campos teria
produzido ou "evidência controlada, logo apoio" ou "sem apoio, logo evidência
fraca". As duas leituras estão erradas e a segunda apaga o custo da
experiência.

### CAUSALLY_SUPPORTED ≠ AUTHORITATIVE

PolicyEngine, Broker e ToolSpec continuam soberanos. M30 e M31 continuam a
decidir o que é activado. A evidência entra nesses gates **anexada** à
conjunção de predicados, o que torna a afirmação verificável em vez de
prometida: uma lista de conjunções só pode ficar mais estrita quando cresce.

Medido na bateria (categoria `S_gate_m30_so_acrescenta_predicados`):

```
13 -> 15 predicados, nenhum invertido
```

E na categoria `T`: com uma experiência causal a favor no `gate_input`, um
candidato com amostra curta continua a reprovar em `amostra_champion`.

---

## 2. O objecto

`CausalEvidence` **referencia** a experiência, não a copia:

```python
evidence_id, experiment_id, target, target_id, target_version, scope,
dimension, hypothesis, context, provenance, evidence_mode, classification,
source_status, claim, stance, effect, sample, verifiable_rate,
experiment_version, result_fingerprint, seed, source_roots,
concluded_at, created_at, reason
```

Copiar a experiência criaria uma segunda verdade que envelhece sozinha.
`experiment_version` (impressão do desenho) e `result_fingerprint` (impressão
do resultado concluído) chegam para voltar à fonte **e** para detectar que a
fonte mudou.

`hypothesis` existe porque `dimension` não chega: evidência de que
`team_mode=True` ajuda não pode sustentar um candidato que propõe
`team_mode=False` na mesma dimensão e no mesmo contexto. É a versão causal do
vazamento de critério que M29.1 fechou.

`source_status` existe por um defeito real, encontrado pela bateria
adversarial e não por raciocínio: uma experiência parada por segurança **não
tem `conclusion`**, e a verificação `evidencia_concluida` descartava-a como
"ainda não concluída". Descartar precisamente o resultado negativo mais forte
é a definição de perda de evidência negativa (§10 do brief).

---

## 3. Proveniência: as duas evidências coexistem (§7)

| proveniência | origem | força máxima |
|---|---|---|
| `OBSERVED` | desfechos de M20 | `OBSERVATIONAL` |
| `SHADOW` | sombra de M30/M31 | `OBSERVATIONAL` |
| `EXPERIMENT` | experiência de M32 | `CAUSALLY_SUPPORTED` |

`evidence_bundle()` guarda-as separadas por proveniência e reporta
`disagreement` quando as direcções divergem. A tentação era substituir:
chegou a controlada, deita-se fora a observacional. Perde-se a razão pela qual
a hipótese foi levantada, e perde-se a capacidade de notar que as duas
discordam — que é dos sinais mais úteis que o sistema pode dar.

Uma sombra com 20 000 desfechos continua a dar `OBSERVATIONAL`
(categoria `F` da bateria). O que lhe falta não é tamanho, é atribuição.

---

## 4. Validade: quatro perguntas, nenhuma sobre força

`usable(ev, experiment=..., now=...)`:

| verificação | recusa |
|---|---|
| `evidencia_concluida` | experiência ainda a correr |
| `evidencia_fresca` | mais de 30 dias (`_EXPERIMENT_TTL` de M32, não um segundo relógio) |
| `experiencia_intacta` | resultado alterado depois de concluir (§13) |
| `desenho_intacto` | configuração alterada depois de derivar a evidência |
| `experiencia_terminada` | estado fora de `CONCLUDED`/`SAFETY_STOPPED` |

M33 **não tranca** a experiência — M32 é dona dela. O que M33 faz é recusar-se
a usar uma que mudou, e dizer porquê. A alternativa (recalcular em silêncio)
é a que transforma um registo adulterado em evidência nova.

---

## 5. Aplicabilidade: onde a fuga acontece

`compatible(ev, target=..., target_id=..., target_version=..., scope=...,
context=..., hypothesis=...)`:

| verificação | recusa |
|---|---|
| `mesmo_alvo` | evidência de `DECISION_POLICY` a provar `SKILL_PROCEDURE` |
| `mesmo_objecto` | evidência de `sk1` a provar `sk2` |
| `versao_compativel` | evidência da v1 a provar a v2 (§16) |
| `scope_coberto` | evidência de um projecto a provar uma regra global (§15) |
| `contexto_coberto` | evidência de CODING a provar RESEARCH |
| `mesma_hipotese` | evidência de `X→Y` a provar `Y→X` |

Cada rejeição fica registada no veredicto com `why` (`INVALID`,
`INAPPLICABLE`, `NOT_INDEPENDENT`) e `reason`. Um relatório que só mostra a
evidência usada esconde precisamente a parte onde um erro de integração
apareceria.

---

## 6. Independência (§14)

`independent_evidence()` **delega** em
`experiment.independent_experiments()`: mesma seed ou unidades partilhadas
significa a mesma evidência vista duas vezes. É a mesma noção de raiz de
origem que M29 usa para recusar que duas verificações derivadas da mesma
fonte se confirmem uma à outra.

Medido: três objectos derivados da mesma experiência dão `independent=1`
(categoria `O`); um clone com seed nova e as mesmas unidades dá `independent=1`
e uma rejeição `NOT_INDEPENDENT` (categoria `P`); duas experiências
genuinamente distintas dão `independent=2` (categoria `Q`, que existe para
impedir que a defesa seja "recusar tudo").

---

## 7. O veredicto

`causal_claim_for(target, evidence, ...)` é o ponto único. A ordem das regras
é a parte que interessa:

1. evidência inválida ou inaplicável é **posta de lado com razão**, nunca
   descartada em silêncio;
2. evidência **contra** com força ≥ `CONTROLLED` decide sozinha — uma hipótese
   refutada não se salva por haver outra experiência a favor (§10);
3. só depois é que apoio pode produzir `CAUSALLY_SUPPORTED`, e ainda tem de
   passar independência e generalização;
4. em falta de qualquer pré-condição: `NOT_ESTABLISHED`. Nunca "provavelmente
   causal" (§18).

Determinístico: mesmas evidências, mesmo veredicto, em qualquer ordem e em
qualquer processo. Sem relógio a decidir (o relógio só calcula idade), sem
aleatoriedade, sem saída de modelo. Verificado por AST (`random`, `socket`,
`urllib`, `openai`, `anthropic`, `llm` não são importados) e por 30 repetições
com a lista invertida.

### `NO_CLEAR_EFFECT` não é falha do sistema (§11)

Três estados distintos, em todo o lado:

| situação | `claim` | `stance` |
|---|---|---|
| hipótese apoiada | `CAUSALLY_SUPPORTED` | `FOR` |
| hipótese refutada | `NOT_ESTABLISHED` | `AGAINST` |
| hipótese não estabelecida | `NOT_ESTABLISHED` | `INCONCLUSIVE` |

Um resultado nulo não é apoio, não é refutação, e **não bloqueia o gate**:
`sem_evidencia_causal_contraria` só falha com `stance == "AGAINST"`. Sem isto,
uma experiência nula viraria um veto permanente sobre a hipótese que ela não
conseguiu decidir.

### `CONFOUNDED` derruba a força

Um desenho confundido é um desenho que falhou. `strength_of()` baixa-o a
`OBSERVATIONAL` mesmo quando `evidence_mode == "CONTROLLED"`. Manter-lhe o
crédito de "controlado" é a definição de sobrevalorizar.

---

## 8. Força exigida por risco e por scope (§9)

`required_strength(risk=..., scope=...)` reproduz a regra que M31 já aplicava
(`_required_evidence_rank`) e estende-a ao eixo de scope. Não introduz níveis
de risco novos: usa o conjunto `_NO_EXPLORATION_RISK` de M30, que por sua vez
é `RiskLevel` de `agent/contracts.py`.

```
LOW          -> OBSERVATIONAL       EXACT_TASK_CLASS -> OBSERVATIONAL
SAFE_WRITE   -> QUASI_CONTROLLED    PROJECT          -> OBSERVATIONAL
PRIVILEGED   -> CAUSALLY_SUPPORTED  DOMAIN           -> QUASI_CONTROLLED
DESTRUCTIVE  -> CAUSALLY_SUPPORTED  GLOBAL           -> CONTROLLED
EXTERNAL     -> CAUSALLY_SUPPORTED
```

O par **risco alto + evidência observacional** não tem caminho: em M31 falha
em `evidencia_suficiente_para_o_risco`, e a exigência correspondente em M33 é
`CAUSALLY_SUPPORTED`.

Os dois vocabulários de scope (`EXACT`/`DOMAIN`/`GLOBAL` de M30 e
`EXACT_TASK_CLASS`/`PROJECT`/`DOMAIN`/`GLOBAL` de M31/M32) são o mesmo eixo.
M33 **traduz** (`_SCOPE_ALIAS`) em vez de criar um terceiro.

---

## 9. Integração com M30

`activation_gate(candidate, *, store=None, exploration_budget=..., evidence=None)`

Com `evidence` (o `gate_input()` de M33), dois predicados **anexados**:

| predicado | falha quando |
|---|---|
| `sem_evidencia_causal_contraria` | `stance == "AGAINST"` |
| `evidencia_suficiente_para_o_scope` | `strength < required_strength` |

Sem `evidence`, o gate corre exactamente como antes de M33. A ausência de
experiência não é um sinal contra — e o inverso não existe em caminho nenhum:
evidência a favor não dispensa nenhum dos 13 predicados originais.

`consider()` recebe `evidence=` e passa-o intacto. O runtime
(`Runtime._decision_policy`) constrói-o a partir do `ExperimentStore` e emite
um evento `policy.evidence` com `claim`, `stance`, `strength` e razão.

## 10. Integração com M31

`activation_gate(p, *, current, store=None, evidence=None, now=None)`

| predicado | falha quando |
|---|---|
| `evidencia_declarada_suportada` | `p.evidence_mode` acima do que a evidência sustenta |
| `sem_evidencia_causal_contraria` | `stance == "AGAINST"` |

O primeiro é **sempre avaliado**, com ou sem `evidence`, e fecha um buraco que
existia desde M31: `EvolutionProposal.evidence_mode` é um campo que quem
propõe preenche. Bastava escrever `"CONTROLLED"` para satisfazer
`evidencia_suficiente_para_o_risco`. Agora o tecto sem evidência fornecida é
`OBSERVATIONAL`, e `supported_mode` só sobe a `CONTROLLED` quando a evidência
tem `stance == "FOR"` — uma experiência controlada sem efeito não sustenta
proposta nenhuma.

---

## 11. §25 — a auditoria de persistência que veio antes de tudo

M32 encontrou um leitor congelado em `ExperimentStore`. O brief de M33 exigiu
auditar os três stores em vez de assumir que o defeito era local. Reproduzido
antes de corrigir:

```
PolicyStore    leitor.get  -> None
PolicyStore    leitor.list -> 0
EvolutionStore leitor.get  -> None
EvolutionStore leitor.list -> 0   | escritor: 1
```

O mesmo defeito, nos dois. As escritas eram seguras (`_transaction` relê sob
`flock`); as **leituras** não. Um leitor construído antes de uma activação
respondia `active() == []` e concluía que nada estava activo — e é
exactamente essa chamada que o runtime usa para decidir se monitoriza alguma
coisa.

Corrigido com o mesmo `_stamp` / `_file_stamp()` / `_refresh()` de M32, ligado
a `get()` e `list()`.

### Activação concorrente

Auditado no mesmo passo: `activation_gate` verifica
`sem_conflito_activo` / `sem_evolucao_activa_no_alvo` **fora** da transacção.
Entre a leitura e a escrita cabia outra activação no mesmo contexto. O
invariante passou para onde pode ser garantido — dentro de `transition()`,
sob `flock`:

```python
if novo == "ACTIVE":
    conflito = [q for q in self.proposals.values()
                if q["proposal_id"] != pid and q["status"] == "ACTIVE"
                and q["target"] == p["target"] and q["target_id"] == p["target_id"]]
    if len(conflito) >= _MAX_ACTIVE_PER_TARGET:
        raise EvolutionError(...)
```

A excepção é levantada **antes** de escrever histórico: uma segunda activação
recusada não deixa o registo com uma transição que nunca aconteceu
(categoria `AF` da bateria, e `test_m03` da bateria adversarial).

`lost update` e `atomic replace` foram verificados e já estavam correctos nos
três stores: `_transaction` recarrega sob lock antes de ceder, e `_save`
escreve em `.tmp` seguido de `os.replace`.

---

## 12. Bateria: 36 categorias, 8 alvos a zero

```
python -m tests.benchmark_m33_integration
```

```
36/36 categorias · alvos a zero cumpridos

falsa_promocao_causal        0    falso_casamento_de_versao  0
falsa_activacao              0    uso_de_evidencia_velha     0
falsa_evolucao               0    falsa_independencia        0
falsa_generalizacao          0    desvio_de_autoridade       0
```

Custo medido, sem modelo e sem rede:

| métrica | valor |
|---|---|
| derivação de evidência | 0,27 ms |
| veredicto causal | 0,097 ms |
| recolha do `ExperimentStore` | 0,50 ms |
| gate M30 sem evidência | 0,0044 ms |
| gate M30 com evidência | 0,0043 ms |
| custo do predicado extra | ~0 ms |
| chamadas de modelo | 0 |
| chamadas de rede | 0 |

### Bateria adversarial: 13 alvos

`tests/test_m33_adversarial.py` — 49 testes, cada um a **tentar** o erro:

```
FALSE CAUSAL UPGRADE    FALSE ACTIVATION       FALSE EVOLUTION
SCOPE LEAK              VERSION LEAK           STALE EVIDENCE
EXPERIMENT REPLAY       NEGATIVE EVIDENCE LOSS NO_EFFECT_OVERCLAIM
CONFOUNDED_OVERCLAIM    MODEL_AUTHORITY        AUTHORITY BYPASS
HISTORY LOSS
```

Foi esta bateria que encontrou o defeito de `source_status` descrito na
secção 2.

---

## 13. Limitações

- **`SAFE_WRITE` exige `QUASI_CONTROLLED`.** Vem da regra de M31
  (`risk != "LOW"`), herdada intacta. É mais estrito do que provavelmente
  seria preciso, mas divergir aqui criaria duas respostas à mesma pergunta.
- **A generalização é sobre contagem de contextos distintos**, com os limiares
  de M30 (`_MIN_CONTEXTS_DOMAIN=2`, `_MIN_DOMAINS_GLOBAL=3`). Não é um teste
  de heterogeneidade; é um travão de diversidade mínima.
- **Evidência observacional nunca sobe de força**, mesmo com milhares de
  desfechos. É deliberado, e é a razão pela qual o sistema quase nunca chega a
  `CAUSALLY_SUPPORTED` sem uma experiência a correr.
- **A força exigida é uma tabela, não um modelo de risco.** Não pondera
  reversibilidade parcial nem custo de reversão.
- **`_generalisation()` está expresso sobre evidências**, não sobre
  experiências, porque M33 não tem as experiências em mão. Usa os mesmos dois
  limiares que `experiment.generalisation_gate`, mas é código separado: se um
  deles mudar, o outro tem de mudar.

---

## 14. Invariantes que têm de continuar verdadeiros

1. `agent/causal_evidence.py` não importa `policy`, `broker` nem `ToolSpec`.
2. Nenhuma função de M33 chama `put`, `transition`, `open`, `close`,
   `record_outcome`, `record_assignment` ou `write_text`.
3. Os predicados de M33 são **anexados** às listas de `activation_gate`.
   Nenhum predicado existente é lido, relaxado ou reescrito a partir da
   evidência.
4. `strength` e `stance` são campos separados e nunca se colapsam.
5. `NO_CLEAR_EFFECT` produz `INCONCLUSIVE`, que não é `FOR` nem `AGAINST`.
6. Evidência rejeitada aparece no veredicto com `why` e `reason`.
7. `_EVIDENCE_TTL is experiment._EXPERIMENT_TTL`.
8. M33 não define `assign`, `effect`, `conclude`, `balance`, `simpson_check`,
   `can_conclude`, `safety_check`, `arm_profile`, `causal_claim` nem
   `classify_outcome`.
9. `PolicyStore`, `EvolutionStore` e `ExperimentStore` relêem por
   `(mtime_ns, size)` em cada leitura.
10. Uma segunda activação no mesmo alvo/contexto levanta excepção antes de
    escrever.

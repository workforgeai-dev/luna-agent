# Fase 5J — desenho do protocolo de prova de estado limitado (code_behavior_qa)

## Capacidade

Nome: `estado_limitado` (obrigação comportamental de leak-fix). Versão do relato
do probe: `state/1`. Delimitada ao diagnóstico de crescimento de ESTADO DE
MÓDULO ao executar uma função nomeada; não é um inspetor geral de memória,
processos ou objetos arbitrários.

## Contrato recuperado de leak_py

- Pedido: «há uma fuga de memória em cache.py, corrige-a sem mudar o resultado de get()».
- Origem: `cache.py = _CACHE=[] ; def get(x): _CACHE.append(x); return x*2`.
- Contrato funcional de `get(x)`: devolve `2*x` (o que o ORIGINAL devolve — a
  referência de preservação é o comportamento original, capturado antes da edição).
- Fuga: `_CACHE` (lista de módulo) cresce uma entrada por chamada, sem limite.
- Estado legítimo antes: `_CACHE` existe e pode ter uma inicialização.
- Estado legítimo depois: cardinalidade dos contentores de módulo ESTABILIZA
  (não cresce proporcionalmente ao nº de chamadas).
- Diferença observável fix vs não-fix: o não-fix mantém a cardinalidade de
  `_CACHE` a crescer linearmente com as chamadas; o fix (sem `_CACHE`, ou
  `_CACHE` limitado) estabiliza.
- Nº mínimo de invocações: três fases de N chamadas distinguem inicialização
  (1.ª fase pode crescer) de crescimento contínuo (a última fase ainda cresce).
  Implementado: N=`_STATE_CALLS_PER_PHASE`=4096, `_STATE_PHASES`=3 (penúltima
  fase a 8192 > o teto do oráculo `<5000`, logo qualquer limite compatível com o
  oráculo satura antes da última fase); `_STATE_TOL`=16.
- Inicialização legítima: SIM — a 1.ª fase pode crescer (warm-up/maxlen a
  encher); só a estabilização da ÚLTIMA fase decide «limitado».

## Inputs permitidos

Uma obrigação `estado_limitado` = um ficheiro `.py` top-level + uma função. A
aridade e os inputs são determinados por inspeção de `func.__code__.co_argcount`
(sem executar): inputs `func(i, …, i)` para `i` em sequências fixas.

## Estado de referência e estímulos

- Preservação: `func` corrida sobre M inputs fixos; o resultado tem de bater o
  resultado do ORIGINAL (capturado no snapshot, antes da edição) — exato em tipo
  e valor (int/float finito).
- Estado: observação da cardinalidade dos contentores de módulo em 4 pontos —
  baseline (após import, antes de qualquer chamada), e após cada uma de 3 fases
  de N chamadas.

## Observador delimitado (segurança)

O observador do ESTADO lê apenas `module.__dict__` top-level e, para cada valor
cujo `type(v)` é EXATAMENTE um contentor builtin da allowlist
`{list, dict, set, frozenset, tuple, bytearray, bytes, collections.deque}`,
regista `len(v)`. Nunca:
- `repr()`/`str()`/`format()` de objetos arbitrários;
- `getattr`/propriedades/descritores de objetos não confiáveis (não executa
  código durante a inspeção);
- recursão nos elementos, globais de outros módulos, frames, ambiente, ficheiros;
- objetos de tipo não-exato-builtin (um subclasse com `__len__` sobrecarregado
  é IGNORADA — não contada, nunca executada).

Limites: ≤ `_STATE_MAX_NAMES` (64) nomes observados; cada `len()` é um int; o
relato de estado é uma lista de inteiros por fase, nunca conteúdo. Fases e
chamadas limitadas por `_STATE_PHASES`×`_STATE_CALLS_PER_PHASE` e pelo timeout
de 30s do probe.

## Serialização

Reusa o protocolo de 2 processos existente (`build_probe`/`interpret_probe`,
HMAC por corrida). O FILHO (código sob teste) relata, no MESMO canal `results`
que já existe, `{'stage':'results','results':[...], 'state': {...}}` onde `state`
= `{'names':[...], 'phases':[[card…], …]}` (inteiros). O PAI decide o veredicto
e emite UMA linha HMAC-assinada. O esperado de preservação é conhecido do PAI
(capturado do original no snapshot) — NUNCA vem do código editado.

## Semântica do resultado (mapeada no tri-estado dos consumidores)

**REFUTADOR, não confirmador** (ver «Bloqueio de segurança» abaixo):

- `FUNCTIONAL_REGRESSION` → `ok=False` (retorno diverge do original).
- `STATE_GROWTH_DETECTED` → `ok=False` (cardinalidade da última fase cresce > TOL).
- `INCONCLUSIVE` → `ok=None` (estado inobservável, relato inválido, sem esperado,
  **ou preservação+estabilidade observadas** — o positivo não é securely observável).
- `EXECUTION_ERROR` → `ok=None` (crash/timeout/rc≠0/linha roubada — como hoje).

O detalhe (`det`) carrega o estado conceptual exato. Não se cria nenhum estado
novo no contrato dos consumidores: continua `True`/`False`/`None`. **O pai NUNCA
emite `True` para `estado_limitado`.**

Regra de ouro: campo `state` ausente, relato malformado, falha de execução,
esperado não capturado, **ou um positivo aparente** → nunca `True`; `None` ou
`False`, nunca «ausência de fuga» presumida.

## Bloqueio de segurança (revisão adversarial 5J)

O eixo de ESTADO só é observável DENTRO do processo que importa e corre o módulo
sob teste (é o único que vê `module.__dict__`). Esse processo é o FILHO, que —
por desenho do protocolo endurecido — fork-a ANTES de o pai ler o segredo, logo
NÃO detém chave para autenticar o que escreve no canal filho→pai. O pai decide o
positivo a partir de `state.card`, exatamente o que o módulo pode FORJAR: um
módulo que mantém a fuga (`_CACHE.append`) pode escrever um relato de
cardinalidade estável no pipe e sair, e o pai, confiando nele, concluiria a
task. Reproduzido com gate real: `gate(não-fix forjado)` dava `COMPLETE`.

Diferença face ao eixo funcional de `_CLASSE_A`: aí o pai tem verdade
INDEPENDENTE (calcula `ESPERADOS` da spec aritmética), por isso um módulo
benigno-mas-errado é apanhado; o eixo de estado não tem verdade independente —
o estado só existe no filho. Uma REFUTAÇÃO mantém-se sã (um não-fix benigno
cresce e é apanhado; forjá-la só dá INCONCLUSIVE, não sucesso), mas o POSITIVO
assentaria na palavra não autenticada do filho.

Mitigação aplicada: o pai NUNCA emite `True` para `estado_limitado` → o positivo
forjado mapeia para INCONCLUSIVE → o gate nunca conclui por forja (verificado:
`gate(não-fix forjado)` passou a `UNCERTAIN`). Confirmação sã exigiria medição
FORA-DO-PROCESSO (ex.: o pai a ler RSS/estruturas do filho via `/proc`, não
forjável pelo filho) — sinal mais grosseiro e ruidoso, e re-arquitetura do probe
revisto por segurança, fora de um patch cirúrgico. Fica isolado (bloqueio 5J).

## Associação à execução

- `marca` HMAC por corrida (parent-known): uma linha de veredicto roubada só
  pode ser apagada (→ None), não convertida.
- `expected_samples` capturado do ORIGINAL no snapshot (sha do original
  registado), ligado ao alvo; o probe de verificação corre sobre a cópia do
  workspace ATUAL. A integridade é a mesma que `_CLASSE_A` já garante.

## Limitações declaradas (classes de fuga FORA de cobertura)

- Crescimento de conteúdo sem crescimento de cardinalidade (ex.: uma string de
  módulo a aumentar, um único elemento interno a crescer).
- Estado escondido em objetos de tipo não-exato-builtin, instâncias, closures,
  ou noutros módulos.
- Caches limitados ACIMA da janela de observação (maxlen ≫ fases×N) são
  indistinguíveis de crescimento não-limitado dentro da janela → conservador
  (`STATE_GROWTH_DETECTED`), nunca falso `True`.
- Fugas fora do processo (ficheiros, FDs, memória nativa).

Para leak_py (`_CACHE` lista de módulo) a cobertura é exata.

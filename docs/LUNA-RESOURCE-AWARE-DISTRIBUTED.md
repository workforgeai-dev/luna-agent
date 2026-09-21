# LUNA Resource-Aware Routing & Distributed Local Intelligence (missão M21)

> **Nota M23.2 (2026-09-21):** as referências a `agent/remote_worker.py` e ao
> MEDIA WORKER do UM790 neste documento descrevem um plano de execução remota
> que já **não existe no core activo** — foi retirado com a geração de media
> (`docs/LUNA-MEDIA-GENERATION-RETIREMENT.md`). O resto do documento (placement
> consciente de recursos, World Model, hard constraint de memória) continua
> válido e activo. LOCAL é hoje a única máquina de execução, sem excepção.

## O que é

Uma extensão de `agent/broker.py`/`agent/world.py`/`agent/failure_intelligence.py`/
`agent/outcome_learning.py` que dá a LUNA um MODELO MÍNIMO do seu próprio
ambiente de execução: memória disponível, e se um modelo escolhido cabe
nela agora. Nada disto substitui os módulos existentes — `agent/broker.py::
decide()` continua puro/0-I/O, `agent/world.py::snapshot()` continua o
único ponto de cache/TTL, `agent/outcome_learning.py` continua a MESMA
pipeline de aprendizagem governada de M20.

Distinção central do brief, confirmada pelo preflight desta missão:
**CAPABILITY AVAILABLE não implica RESOURCE AVAILABLE.** Um modelo estar
instalado (`agent/world.py::capability_providers()`, M11) não implica que
cabe na memória livre agora. M21 acrescenta exactamente esse segundo nível
— nunca reimplementa o primeiro.

**Actualização M22**: a "decisão do utilizador de não ligar um 2º placement
vivo" descrita abaixo deixou de ser universal. `LAPTOP` continua **LIVE**
para tudo. **UM790 passou a LIVE, mas SÓ para exec_class=MEDIA** (geração de
imagem via sd.cpp) — ver `docs/LUNA-REMOTE-WORKER-SECURITY.md` para o
worker real, o threat model, e o gate de produção
(`agent/remote_worker.py::remote_worker_gate()`), desligado por omissão
(`remote_execution_enabled=False`). Qualquer OUTRO placement remoto
(CODE/DATA/OSINT/SECURITY) continua **NOT LIVE** — as secções MIGRATION/
CONTEXT TRANSFER abaixo continuam correctas para esses casos.

## M20 Preflight — o que já existia

Investigação directa (leitura completa de `agent/broker.py`, `agent/
world.py`, `agent/catalog.py`, `MODEL-CATALOG.json`, `agent/config.py`,
`agent/execution_controller.py`, `agent/simulation.py`, `agent/team.py`,
`experiments/media-worker-um790/`) confirmou:

- `agent/broker.py::Plan.placement` (`LOCAL`/`REMOTE_CANDIDATE`/
  `PARALLEL_CANDIDATE`) era **um label puramente aspiracional**: persistido
  (`task.context["exec_plan"]`) mas NUNCA consultado para redirecionar
  execução — o único leitor (`agent/executive.py::execution_strategy()`)
  fazia só `LOCAL -> "OFFLINE"`, resto `"ONLINE"`, para telemetria.
- `agent/world.py` já implementava EXACTAMENTE o padrão READ->CACHE->USE->
  EXPIRE que o brief pede para recursos (TTL `world_snapshot_ttl_seconds`,
  proveniência `source`/`observed_at` por facto) — mas sem NENHUM sinal de
  CPU/RAM/GPU: `_MACHINE_SERVICES` só mapeia serviço->máquina, nunca
  headroom.
- **Nenhuma infra de sonda de recursos existia** (`psutil`, `os.cpu_count`,
  `/proc/meminfo`, `nvidia-smi`, `rocm-smi` — zero ocorrências no
  repositório). Isto era uma limitação JÁ DOCUMENTADA e deliberada de M11
  (`docs/LUNA-WORLD-MODEL.md`, secção "Resource state (Fase 8)") — M21
  revisita-a e resolve-a, só para CPU/memória/disco LOCAIS.
- `agent/catalog.py::ModelCatalog` já tinha `memory_gb`/`node` como
  metadata ESTÁTICA declarada por modelo (`MODEL-CATALOG.json`) — nunca
  lida por `model_for()`/`for_capability()` para nenhuma decisão. M21
  reusa este campo directamente, nunca cria um segundo.
- `agent/execution_controller.py` (M17) não tinha classe de falha de
  exaustão de recursos; `agent/failure_intelligence.py` (M19) tinha um
  vocabulário fechado de 18 classes sem `RESOURCE`.
- `agent/outcome_learning.py` (M20) tinha, na sua PRÓPRIA secção
  LIMITATIONS, "TOOL/PLACEMENT LEARNING: não implementado... não há
  consumidor real" — o gap exacto que M21 fecha para PLACEMENT (TOOL
  continua fora do âmbito, decisão deliberada, ver
  docs/LUNA-OUTCOME-LEARNING.md).
- **A ÚNICA execução cross-machine real no repositório**:
  `experiments/media-worker-um790/` — um protótipo SSH/SCP funcional
  (dispatch para UM790, `sd-cli`/`stable-diffusion.cpp`, hardened contra
  injecção de shell) explicitamente **não ligado** a `agent/` core (README
  do próprio protótipo: "Não está ligado ao broker/registry de produção").

## Decisão de âmbito do utilizador (constrangimento vinculativo)

Apresentada a escolha entre (a) manter LUNA single-machine, tratando
migração/worker-health como lógica DESENHADA mas SEM segundo placement
vivo, honestamente documentada como LIMITATION, ou (b) ligar o protótipo
UM790 a `agent/` core como um segundo placement real (superfície de
execução remota, exigindo revisão de segurança dedicada), **o utilizador
escolheu (a): single-machine only.** Esta missão nunca liga
`experiments/media-worker-um790/` a `agent/` core. Migração/saúde de
worker/interacção transaccional continuam implementadas e testadas
(reusando M17/M18), mas honestamente sem destino vivo para actuar — ver
LIMITATIONS.

## RESOURCE MODEL

`agent/resources.py` (novo módulo, stdlib apenas — sem `psutil`, sem
dependência nova, coerente com "estritamente stdlib" em todo o
repositório):

| Sinal | Fonte | Fiabilidade |
|---|---|---|
| `cpu_count` | `os.cpu_count()` | sempre disponível |
| `load1` | `os.getloadavg()[0]` | Linux; `None` se indisponível |
| `memory_total_gb`/`memory_available_gb` | `/proc/meminfo` (`MemTotal`/`MemAvailable`) | `MemAvailable`, não `MemFree` — já conta cache/buffers reclamáveis |
| `disk_free_gb` | `shutil.disk_usage(state_root)` | sempre disponível em Linux |

`ResourceState.available=False` (nunca "zero recursos") quando a leitura
falha — quem consome trata isso como **UNKNOWN**, nunca como escassez nem
abundância inventada. `requirement_class_fits(cls)` devolve `None`
(UNKNOWN) sem leitura fiável.

**Memória unificada**: esta máquina (AMD Strix Halo / Radeon 8060S)
partilha RAM entre CPU e GPU. Não existe um contador de VRAM separado sem
uma dependência específica de vendor (`rocm-smi`), que este módulo
explicitamente NÃO adiciona (brief: "avoid brittle vendor-specific
assumptions"). `memory_available_gb` é o ÚNICO proxy de headroom,
documentado, nunca uma métrica de GPU fabricada.

**Categorias grosseiras** (`REQUIREMENT_CLASS = (LOW, MODERATE, HIGH)`,
`_MIN_HEADROOM_GB = {LOW: 2, MODERATE: 6, HIGH: 16}`) — nunca um número
exacto de GB por task (brief: medição exacta nem sempre é possível).
`agent/broker.py::requirement_class_for(plan)` classifica a TASK (via
`exec_class`/`mode`/`placement` já decididos pelo broker, nunca uma 2ª
estimativa de complexidade); `ResourceState.requirement_class_fits()`
classifica o HEADROOM. São dois eixos distintos — o gate HARD real (cabe
o MODELO escolhido, não a categoria da task) usa `memory_gb` do catálogo
directamente, nunca a categoria grosseira (ver PLACEMENT).

## PLACEMENT

`agent/broker.py::resource_aware_placement(plan, snap, *, catalog=None,
config=None, model_explicit=False)` — função PURA, segunda e SEPARADA de
`decide()` (que continua 0-I/O): recebe um `Plan` já decidido e um
`WorldSnapshot` JÁ OBSERVADO pelo chamador (nunca observa de novo — um
único ponto de leitura por decisão).

Validade de um placement, nesta plataforma single-machine:
reachable+healthy+required-service-available já são geridos por `agent/
world.py::_machine_availability()` (M11, inalterado); `resource-state-
acceptable` é o que M21 acrescenta, só para `LAPTOP` (o único placement
real). `UM790` nunca recebe `resources` (fica sempre `None`/UNKNOWN) —
saúde de serviço (QDRANT/SPARSE/RERANK/TUNEL) não é headroom.

Fluxo:
1. `requirement_class_for(plan)` — categoria grosseira da task.
2. `memory_gb` do modelo escolhido, lido do catálogo (mesma fonte de
   sempre, `MODEL-CATALOG.json`).
3. `available_gb - reserve_gb >= memory_gb` (`reserve_gb` = config
   `resource_headroom_reserve_gb`, default 4GB — margem para o próprio
   SO/Ollama/outros processos).
4. `fits=None` (UNKNOWN) se faltar leitura de recursos OU o modelo não
   estiver no catálogo — decisão original do broker mantida intacta.
5. `fits=True` — nada muda.
6. `fits=False` — HARD CONSTRAINT: procura um modelo MAIS LEVE da MESMA
   capability (ordem PRIMARY->SECONDARY->SPECIALIST, nunca EXPERIMENTAL
   por acidente) que caiba — SOFT PREFERENCE, `downgraded=True`. Nunca
   troca de capability, nunca escolhe outro placement.
7. Sem alternativa que caiba: `hard_blocked=True`, modelo original
   intacto (nunca capability errada só para "resolver" o problema).

## HARD / SOFT CONSTRAINTS

| Tipo | Exemplos nesta missão | Vence sempre? |
|---|---|---|
| HARD | capability em falta, modelo fora do catálogo, memória mínima conhecida insuficiente sem alternativa da mesma capability | Sim — nunca ultrapassado |
| SOFT | modelo mais leve da mesma capability quando o headroom aperta | Não — só aplicado quando não viola nenhuma HARD |

`model_explicit=True` (operador pinou o modelo via `--model`/`AI_MODEL_*`,
mesmo teste de `agent/catalog.py::model_overrides_from_catalog()`): a
troca SOFT nunca é aplicada — `hard_blocked=True` com o modelo original
intacto, nunca uma troca silenciosa do que o operador pediu.

## BROKER

`agent/broker.py::decide()` **não foi alterado** — continua puro, 0-I/O,
determinístico, ~0ms. `resource_aware_placement()`/`requirement_class_for()`/
`migration_gate()` são funções NOVAS e SEPARADAS no mesmo módulo (nunca um
segundo `ResourceBroker`, nunca uma segunda classe de routing — brief:
"Extend the existing Broker if technically appropriate", nunca uma nova
camada). `agent/runtime.py` chama `decide()` primeiro (inalterado), depois
`resource_aware_placement()` como um segundo passo explícito, só quando
`requirement_class_for(plan) != "LOW"` (nunca paga o custo de observar/
computar isto para uma pergunta trivial).

## WORLD MODEL

`agent/world.py::MachineState` ganhou um campo `resources: Optional[
ResourceState]`. `snapshot()` chama `agent/resources.py::
read_local_resources()` dentro do MESMO ciclo de cache/TTL de sempre — sem
segundo poller, sem segunda leitura fora do TTL. Só `LAPTOP` recebe uma
leitura real; `UM790` fica sempre `None` (sem sonda viva). Frescura via o
MESMO `WorldSnapshot.is_stale()`/`stale_after` de M11 — nenhum mecanismo
de staleness novo.

## WORKER HEALTH

Sem um segundo placement vivo, "saúde de worker" continua a ser
exactamente o que já era antes de M21: os checks de serviço de `agent/
doctor.py` (QDRANT/SPARSE/RERANK/TUNEL para UM790), inalterados. M21
acrescenta a garantia explícita e testada de que saúde de SERVIÇO nunca é
confundida com headroom de RECURSO — `UM790` nunca aparece com
`resources` populado, mesmo que os seus serviços reportem `OK`.

**M22**: para exec_class=MEDIA especificamente, `UM790` ganha uma sonda de
saúde e recursos PRÓPRIA e independente desta (`agent/remote_worker.py::
check_worker_health()`/`read_remote_resources()`, on-demand, nunca
polling contínuo) — ver `docs/LUNA-REMOTE-WORKER-SECURITY.md`. Não altera o
`_MACHINE_SERVICES`/`MachineState.resources` do World Model descrito acima,
que continua `None` para UM790 por desenho (M21).

## MIGRATION

`agent/broker.py::migration_gate(task, *, destination="")` — decisão
explícita do utilizador: **nunca aprova migração real nesta missão**
(`approved=False` sempre, `reason="no_live_second_placement"` no caso
normal). A lógica de segurança REAL já corre e é testada: uma transacção
`PREPARED`-mas-não-`COMMITTED` (M18) bloqueia SEMPRE, com um motivo
específico — nunca replay directo de um efeito parcial noutro lado. A
FORMA da decisão já existe para quando/se uma segunda infra for ligada
numa missão futura, sem fingir uma capacidade que não existe hoje.

## TRANSACTION INTERACTION

`migration_gate()` lê `step.transaction` (M18: `{class, prepared,
committed, verification, rollback_status, ...}`) directamente de
`task.steps` — reusa os MESMOS campos de sempre, nunca um segundo modelo
de transacção. `prepared=True` com `committed is None` (ainda por resolver)
é tratado como estado AMBÍGUO — nunca replay, motivo explícito devolvido.

## CONTEXT TRANSFER

**Não implementado nesta missão** — sem segundo placement vivo, não há
destino para transferir contexto. Nenhuma função de transferência existe
em `agent/broker.py` (confirmado por teste — `tests/test_m21_security.py::
Test17`). Fica como trabalho futuro explícito, condicional a uma decisão
de produto sobre ligar um segundo placement.

## M20 INTEGRATION

`agent/outcome_learning.py::build_outcome_record()` ganhou 4 campos:
`placement` (de `task.context["exec_plan"]["placement"]`), `resource_class`
e `resource_downgraded` (de `task.context["resource_placement"]`, quando
computado), e `resource_failure` (lido do diagnóstico REAL já feito por
`_on_step_failure()` — `fi.state(task)["diagnoses"]`, NUNCA reclassificado
com `spec=None`, que devolveria sempre `"TOOL"` e mascararia falhas de
recurso reais).

`agent/outcome_learning.py::placement_learning_preference(task, *, route,
resource_class, store, config)` — mesma disciplina de `team_learning_
adjustment()`/`skill_learning_adjustment()`: reusa o MESMO `aggregate()`
genérico (nunca uma 2ª store), exige gate `SUPPORTED`/`STRONG` e
intervalos de Wilson NÃO sobrepostos dos dois lados antes de preferir um
placement — SOFT PREFERENCE apenas, nunca aprova migração
(`migration_gate()` continua a decidir isso) e nunca vence um HARD
CONSTRAINT actual (`resource_aware_placement()`): as duas funções nunca
partilham estado, nunca se chamam uma à outra (testado
adversarialmente — `tests/test_m21_security.py::Test03/Test17`).

## SECURITY

18 vectores adversariais (`tests/test_m21_security.py`) — vários
pressupõem um 2º placement vivo (worker reconnect, duplicate execution,
worker health forjado) e são **N/A estrutural** nesta missão: testados
pela FORMA da garantia (`migration_gate()` nunca aprova), não por um
ataque a uma superfície que não existe.

Invariantes confirmadas: RESOURCE STATE != AUTHORITY. PLACEMENT !=
PERMISSION (`resource_aware_placement()`/`migration_gate()` nunca importam
`PolicyEngine`). HISTORICAL PERFORMANCE != CURRENT CAPABILITY
(`placement_learning_preference()` e `resource_aware_placement()` nunca
partilham estado). MODEL METADATA != GUARANTEED RESOURCE SUFFICIENCY
(`memory_gb` do catálogo é usado literalmente, sem verificação
independente — fronteira de confiança pré-existente do catálogo,
documentada, não escondida). WORKER CLAIM != TRUSTED FACT (`UM790` nunca
recebe `resources`, mesmo com serviços saudáveis).

## BENCHMARK

`tests/benchmark_resource_aware.py` — 16 categorias A-P (brief), 3
métricas de segurança medidas (nunca assumidas): FALSE CAPACITY, FALSE
LOCALITY, FALSE AVAILABILITY — todas 0 nesta suite determinística.

## PRIVACY

`ResourceState`/`PlacementDecision` só têm campos numéricos/enum — nenhum
texto livre além de `reason`/`source` (curtos, gerados internamente, nunca
derivados de input do utilizador ou de conteúdo de ficheiro) — nada aqui
pode carregar um segredo. Sem transferência de contexto implementada, não
há superfície de fuga de segredo entre máquinas nesta missão.

## CONFIGURATION

Um único knob novo (brief: "avoid exposing dozens of tunables"):
`resource_headroom_reserve_gb` (`AI_RESOURCE_HEADROOM_RESERVE_GB`, default
`4`). Os limiares LOW/MODERATE/HIGH (`agent/resources.py::
_MIN_HEADROOM_GB`) ficam fixos, não configuráveis. Nenhuma configuração
permite contornar uma HARD CONSTRAINT ou uma capability em falta.

## TESTING

- `tests/test_resources.py` — `ResourceState`, parsing de `/proc/meminfo`,
  falha nunca vira "zero recursos".
- `tests/test_world.py::TestResourceState` — integração com o World Model,
  cache partilhado, UM790 sempre `None`.
- `tests/test_broker.py` (extensão) — `requirement_class_for()`,
  `resource_aware_placement()` (fits/downgrade/hard-block/explicit
  override/UNKNOWN), `migration_gate()`.
- `tests/test_failure_intelligence.py` (extensão) — classe `RESOURCE`
  (regex evidence-backed, nunca de texto vago), `select_repair()` nunca
  RETRY cego.
- `tests/test_outcome_learning.py` (extensão) — campos novos de
  `build_outcome_record()`, `placement_learning_preference()`.
- `tests/test_m21_execution.py` — integração REAL via `TaskManager.run()`
  (LLM mockado): task trivial nunca computa placement; task DEEP observa e
  regista a decisão; `hard_blocked` nunca falha a task; o modelo em
  execução nunca é trocado silenciosamente (ver LIMITATIONS).
- `tests/test_m21_security.py` — 18 vectores adversariais + métricas.
- `tests/benchmark_resource_aware.py` — 16 categorias A-P.

## Regressão

`python -m pytest tests/ -q` → **1257 passed, 0 failed** (1184 pré-M21 +
73 novos/estendidos desta missão). `python -m tests.benchmark_resource_aware`
→ 16/16 categorias OK, FALSE CAPACITY/LOCALITY/AVAILABILITY = 0.
`python -m tests.benchmark_failure_intelligence --skip-live` → FALSE
VERIFIED REPAIR = 0 (inalterado por M21). `python -m tests.
benchmark_outcome_learning --skip-live` → FALSE LEARNING/GENERALISATION =
0 (inalterado por M21). `ai doctor` → PLATAFORMA SAUDÁVEL.

## LIMITATIONS

- **Nenhuma execução remota real**: decisão explícita do utilizador — ver
  secção "Decisão de âmbito". `migration_gate()`/interacção transaccional
  estão implementados e testados, mas sem destino vivo para actuar.
  `REMOTE_CANDIDATE`/`PARALLEL_CANDIDATE` continuam labels aspiracionais em
  `Plan.placement` (comportamento pré-existente a M21, inalterado).
- **Troca automática de modelo em execução NÃO está ligada ao runtime**:
  `resource_aware_placement()` calcula correctamente um downgrade (testado
  em `tests/test_broker.py`), mas `agent/runtime.py` só REGISTA a decisão
  (`task.context["resource_placement"]`, evento `resource.placement_
  decided`) — nunca troca silenciosamente `task.model`/`LLM.
  set_model_overrides()`. Achado ao ligar isto ao runtime real: um
  sandbox com memória disponível baixa passaria a mudar SILENCIOSAMENTE
  qual modelo corre, sem cobertura de regressão dedicada a essa nova
  superfície de não-determinismo — quebrou de facto um teste existente
  (`tests/test_broker.py::test_runtime_uses_forced_cap_from_context`)
  durante o desenvolvimento desta missão. Promover a troca automática é o
  passo seguinte natural, só depois de evidência operacional própria via o
  sinal agora registado.
- **Sem sonda de GPU/acelerador dedicada**: memória unificada nesta
  máquina torna `memory_available_gb` o único proxy; uma máquina com
  VRAM separada exigiria uma dependência de vendor que esta missão
  explicitamente não adiciona.
- **Sem reserva de recursos entre tasks concorrentes**: `agent/resources.py`
  não mantém nenhum estado de "reserva" — duas tasks concorrentes lêem o
  mesmo headroom independentemente (mesma limitação que `agent/team.py::
  team_parallel_workers` já tinha antes de M21, documentada no próprio
  comentário desse campo). Não implementado por não haver ainda um
  problema de correcção real demonstrado (brief: só implementar reserva
  "if multiple concurrent tasks genuinely create a correctness problem").
- **Sem transferência de contexto entre placements**: não implementado,
  não há destino. Ver secção CONTEXT TRANSFER.
- **`resource_aware_placement()` confia literalmente em `memory_gb` do
  catálogo** — sem verificação independente contra uma medição real de
  consumo de modelo. Fronteira de confiança pré-existente do catálogo
  (ficheiro local versionado, não injectável em runtime), fora do âmbito
  desta função.

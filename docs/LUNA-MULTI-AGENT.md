# LUNA TEAM KERNEL — execução multi-agente colaborativa (missões M8+M9)

Coordena vários papéis locais sobre a MESMA infraestrutura da AI Workstation
(router/broker/PolicyEngine/TaskManager/JobManager) — não é uma segunda
arquitectura. Uma task de equipa é uma `Task` normal com
`context["team_mode"] = 1`; sem essa chave, o caminho single-agent existente
(`AgentRuntime._plan()`/`_execute()`) corre byte-a-byte inalterado.

## Modos: AUTO / FORCE / SINGLE (missão M9 Fase 9/10)

```bash
ai "audita este endpoint em termos de segurança"        # AUTO (omissão): decide_team() decide o tamanho
ai --team "..."                                          # FORCE: equipa completa mesmo em pedidos triviais
ai --single "..."                                        # SINGLE: bypass total, sem Team Kernel
ai --team --verbose-team "..."                            # mostra progresso por papel
hack --team "..." | osint --single "..."                  # superfícies especializadas herdam os 3 modos
ai --team --background "..." | ai job submit --team "..."  # background job
```

**AUTO é o comportamento por omissão desde a M9** (Fase 9): toda a task real
do `ai`/`hack`/`osint` (síncrona ou `job submit`) passa por `context
["team_mode"] = 1`; `decide_team()` é quem decide internamente o tamanho —
de 3 papéis leves (pedido trivial) a 4-6 (complexidade real), nunca "máximo
de agentes sempre" (Fase 11). `--team` acrescenta `context["team_force"] = 1`,
que impede `decide_team()` de colapsar para a equipa leve mesmo num pedido
trivial — para debug/teste da colaboração, não para uso normal. `--single`
desliga `team_mode` por completo (bypass ao Team Kernel, caminho pré-M8). O
one-shot de chat puro (`wants_chat()`, perguntas conversacionais sem verbo de
acção) continua a responder ANTES de qualquer Task/Team Kernel — "olá" nunca
chega aqui. `--team`/`--single` são mutuamente exclusivos (erro explícito,
não silenciosamente um vence o outro).

Esta mudança foi feita só depois de: (1) `tests/benchmark_quality.py` (Fase 7,
ground truth determinístico, 7 domínios) confirmar que nenhum domínio degrada
em modo equipa; (2) dois bugs REAIS encontrados pelo próprio benchmark
corrigidos (ver "Correcção" nas secções de dimensionamento e validação abaixo)
e o benchmark reexecutado a confirmar a correcção; (3) confirmação explícita
do utilizador da direcção "AUTO condicionado a complexidade". Ver LIMITAÇÕES
para o que este benchmark NÃO prova (não generalizar "sem ganho mensurável em
7 workloads gradáveis" para "multi-agente não ajuda em tarefas complexas").

## Ciclo de vida de uma equipa

1. **PLANNER** — reusa `AgentRuntime._plan()` (mesmo `make_plan`), define
   `success_criteria` e publica o plano como `STATUS`.
2. **SPECIALIST/RESEARCHER/OPERATOR** — um por capability da rota (`Route.
   capabilities`), cada um com `history` PRIVADA até publicar um `FINDING`
   (independência: um papel não vê o raciocínio do outro, só o resultado).
3. **CRITIC** — analisa os achados publicados, procura contradições/lacunas;
   nunca concorda por defeito.
4. **VERIFIER** — só entra quando há benefício mensurável (domínio com
   verificação determinística disponível, ou equipa grande); reusa
   `validation.validate()` (pytest/py_compile/media checks) tal como o
   caminho single-agent.
5. **SYNTHESIZER** — produz UMA resposta final a partir de achados + críticas
   + verificação; nunca concatena, nunca resolve um conflito por consenso.

## Papéis

| Papel | Função | Modelo |
|---|---|---|
| PLANNER | decompõe o pedido, define critérios de sucesso | slot `planning`/`security` via Broker |
| SPECIALIST | análise/execução na capability atribuída | idem, por `capability` |
| RESEARCHER/OPERATOR | evidência via RAG/tools existentes | idem |
| CRITIC | procura problemas nos achados; pode discordar | idem |
| VERIFIER | determinístico > fonte > modelo independente | `validate()` (sem LLM) |
| SYNTHESIZER | resposta final coerente | idem |

Nenhum papel escolhe modelo directamente — escolhe a `capability`/`task_type`
(`"security"` para SECURITY, `"planning"` para o resto); o Broker resolve o
modelo real, exactamente como no caminho single-agent (`_llm_task_for`).

**Confirmação M9 Fase 13**: `grep` a `agent/team.py` por nomes de modelo
(`qwen`, `cy4k`, `model_...`) devolve zero resultados — o módulo só passa
strings de `task`/`task_type` a `self.rt.llm.complete()`/`next_action()`.
`LLM.model_for(task)` (`agent/llm.py`) resolve o modelo real a partir de
`set_model_overrides()` (catalog → broker, chamado a cada `run()`) com
fallback em `AgentConfig` — o MESMO caminho do agente single-agent, nunca um
segundo mecanismo de resolução para modo equipa.

## Dimensionamento da equipa (`agent/team.py::decide_team`)

Determinístico, sem LLM, a partir da MESMA `Route`/`Plan` que o Broker já
decide:

- mínimo 2 agentes para qualquer task real (nunca menos);
- 2-3 para pedidos normais (uma capability, modo FAST);
- 3-5 quando `Plan.mode == "DEEP"` ou há ≥2 capabilities envolvidas;
- VERIFIER só entra quando **alguma** capability presente na equipa (não só a
  primária) tem verificação determinística disponível (CODING/DATA/CONTENT) —
  nunca por a equipa já ter atingido um certo tamanho;
- uma capability nunca é coberta por dois papéis de execução em simultâneo
  (RESEARCH/OSINT usam RESEARCHER; as restantes usam SPECIALIST — nunca os
  dois para a mesma capability);
- 6+ só acontece quando o VERIFIER entra por uma capability determinística
  genuína (ex.: `SECURITY + CODING` → o CODING justifica pytest/py_compile
  reais) — nunca como consequência do tamanho da equipa por si só.

**Correcção M9 Fase 2** (auditoria ao M8): o benchmark original mostrava
`reasoning→6, security→6, osint→7` — dois bugs concretos, não "papéis
internos legítimos": (1) OSINT/RESEARCH ganhava um SPECIALIST *e* um
RESEARCHER para a MESMA capability (cobertura duplicada); (2) o VERIFIER
entrava com `len(team) >= 4` como justificação por si só, mesmo sem nenhuma
capability com verificação determinística disponível — o efeito colateral do
bug (1) empurrava quase todo o pedido RESEARCH/OSINT para esse limiar. Depois
da correcção, os mesmos 6 pedidos do benchmark ficam em 4-6, com o único caso
≥6 (`security+coding`) a ter uma razão mensurável e testada
(`test_six_plus_only_with_measurable_deterministic_benefit`).

Tarefas de plumbing (`ai doctor`, `job list/show`, diagnóstico interno) não
passam por aqui — continuam no caminho síncrono simples de sempre.

**Pedidos triviais (missão M9 Fase 11)**: quando o routing não encontra
NENHUM sinal de domínio (`route.matched == []`, cai em `GENERAL`) e o modo é
`FAST` — "olá", "quanto é 20*30?" — a equipa colapsa para 3 papéis leves:
`PLANNER + SPECIALIST + SYNTHESIZER`, sem CRITIC/VERIFIER. `TeamCoordinator.run()`
só invoca a ronda do CRITIC (e a deliberação que dela depende) quando `CRITIC`
está mesmo na composição — team-first não é maximum-agents-always; um
cumprimento não precisa de uma ronda de crítica sobre "(sem achados ainda)".

**Correcção (achado real do benchmark M9 Fase 7)**: a primeira versão deste
colapso removia TAMBÉM o SPECIALIST (2 papéis, `PLANNER + SYNTHESIZER`). O
benchmark de qualidade apanhou a falha: `route.matched == []` só significa
"nenhuma palavra-chave de domínio bateu" — NÃO significa "não precisa de
tools". Um pedido como "lê dossier.txt e diz-me a referência do caso" também
cai em `GENERAL`/`matched=[]`, mas precisa do loop de ferramentas do
SPECIALIST para ler o ficheiro; sem ele o SYNTHESIZER (só LLM, sem acesso a
tools) respondia às cegas a partir do texto da missão — alucinação por
construção. No benchmark isto produziu `correct=False` no domínio
`documents` só em modo equipa (single-agent acertou). O SPECIALIST mantém-se
sempre na equipa leve; só CRITIC/VERIFIER (a ceremónia de revisão cruzada,
não o acesso a ferramentas) são dispensados para pedidos triviais.

## Comunicação: `AgentMessage`

```python
{"agent_id": "...", "role": "SPECIALIST", "ts": 1234.5,
 "message_type": "FINDING", "content": "...", "confidence": 0.7,
 "evidence_refs": ["step:3"]}
```

Tipos: `FINDING, EVIDENCE, QUESTION, WARNING, CONTRADICTION, REQUEST_REVIEW,
REQUEST_TOOL, DECISION, VALIDATION, STATUS`. `content` passa sempre por
`redact_secrets()` e é truncado a 2000 caracteres. **Nunca inclui o campo
`thought` da acção nem a `history` privada do papel** — só o resultado
(`step.output`/`step.error`), nunca o raciocínio que levou lá.

## Estado partilhado

Vive em `task.context["team"]` — não há segunda base de dados:

```python
{"mission": "...", "success_criteria": [...], "plan": [...],
 "agents": [{"role": "SPECIALIST", "capability": "CODING"}, ...],
 "messages": [...], "conflicts": [...], "decisions": [...],
 "verification": {...}, "synthesis": "..."}
```

`task.steps` continua a ser o ÚNICO ledger de passos de ferramentas — cada
papel acrescenta os seus, prefixados `[PAPEL]` na descrição, para rastreio.

## Verificação e conflitos (anti-consenso)

Um `CONTRADICTION` do Critic cria uma entrada em `conflicts` com
`status: "OPEN"`. Só o Verifier (verificação determinística) pode resolver:
`verdict == "PASS"` → `RESOLVED`; qualquer outro veredicto → `UNKNOWN` com
`resolution: "sem evidência suficiente para resolver"`. **Nunca**
`RESOLVED` por três papéis concordarem — consenso não é evidência. Sem
VERIFIER na equipa, conflitos ficam `OPEN` (o Synthesizer reporta a
incerteza em vez de a esconder).

## Falhas e cancelamento

- Falha de uma tool (tool desconhecida, excepção no `spec.run`) marca o passo
  `FAILED` e o papel continua o seu loop `next_action` dentro do orçamento
  (`_ROLE_STEP_BUDGET = 6`) — não há um mecanismo de "substituir agente"
  separado; a recuperação é a continuação natural do loop ReAct existente.
- `ConfirmationDeferred` é apanhada LOCALMENTE dentro do papel (mesma
  semântica do `_execute()` single-agent): a task fica `WAITING_CONFIRMATION`
  e sobrevive; `ai job approve <id>` retoma depois. Nenhuma ronda seguinte
  (Critic/Verifier/Synthesizer) corre enquanto a task estiver à espera.
- Cancelamento cooperativo é o MESMO sinal da missão M7 (`AgentRuntime.
  control()`); verificado antes de cada acção de cada papel.
- Perda de worker (kill -9/crash) é resolvida pela MESMA recuperação M7
  (`JobManager._resolve_if_worker_lost`) — uma task de equipa é só mais uma
  task com `context["job"] = 1`, sem segundo mecanismo de recuperação.

## Policy e privacidade

- Cada papel passa pela MESMA `PolicyEngine.decide()`, tool a tool — nenhum
  papel tem permissões diferentes de um agente single-agent na mesma
  autonomia. O Coordinator não pode conceder ALLOW onde a policy diria
  CONFIRM/DENY.
- Todos os papéis partilham a MESMA privacy boundary da task (mesmo
  `working_directory`/`project`/RAG/memória/artefactos) — não há expansão de
  perímetro por activar `--team`. Nenhum papel decide sozinho enviar dados
  para fora, activar cloud, activar MCP externo, ou fazer upload.

## Memória

A equipa nunca escreve em LONG_TERM memory (`memory_store`) directamente —
só lê (via `AgentRuntime._plan()` → `ContextProvider`, mesmo caminho do
single-agent). Achados/decisões da equipa vivem em `task.context["team"]`,
sujeitos à Memory Governance existente como qualquer outro estado de task.

## Jobs em background

Uma "Team Job" é um Job normal: `JobManager.submit(..., team_mode=True)`
escreve `context["team_mode"] = 1` no mesmo `Task` que já tem
`context["job"] = 1` — hereda cancel/worker-identity/recuperação de órfãos da
missão M7 sem alteração nenhuma a essa infraestrutura.

```bash
ai job submit --team "..."
hack job submit --team "..."     # forced_cap=SECURITY + team_mode=1 coexistem
osint job submit --team "..."    # forced_cap=OSINT + team_mode=1 coexistem
```

## UX

Vista normal (sem `--verbose-team`): checklist simples —

```
LUNA is working...  (equipa: PLANNER, SPECIALIST, CRITIC, SYNTHESIZER)
✓ Planning
✓ Specialist analysis
✓ Independent review
→ Verification (não aplicável a esta equipa)
✓ Synthesis
```

Com `--verbose-team`: mostra também passos/tools por papel — nunca o
raciocínio privado (`thought`), só tool/risco/decisão/resultado.

## Testes

`tests/test_team.py` — 26 categorias (criação/dimensionamento da equipa,
mensagens estruturadas, independência, conflitos, verificação, síntese,
falha/retry, cancelamento, perda de worker, policy, privacidade, isolamento
de projecto, background job, hack/OSINT team, integração com o Broker, sem
fuga para memória de longo prazo, sem persistência de chain-of-thought) mais
`TestRealMultiAgentEndToEnd` — cadeia completa contra o Ollama local real
(sem mocks), sondado via `tests/_env.py` (skip com razão classificada se o
Ollama estiver em baixo, nunca falso positivo).

`tests/benchmark_team.py` — agente único vs equipa, REAL, nos 6 domínios
(reasoning/coding/research/documents/security/osint); mede latência,
tamanho da equipa, veredicto de verificação e conflitos — sem presumir que
uma equipa maior é sempre a escolha certa.

`tests/benchmark_quality.py` (missão M9 Fase 7) — o mesmo tipo de comparação
mas com GROUND TRUTH verificável por workload (7 domínios, incluindo `data`)
e critério determinístico de correcção — nunca outro LLM a julgar qualidade.
Resultado bruto em `tests/benchmark_quality_results.json`.

## Limitações (honestas)

- **AUTO por omissão desde a M9 (Fase 9/10)**, mas `AgentRuntime.run()` em si
  não mudou: a CLI (`agent/cli.py`/`agent/jobs.py`) é que agora escreve
  `context["team_mode"] = 1` sempre (excepto `--single`) em vez de só com
  `--team`. Quem chama `TaskManager`/`AgentRuntime` DIRECTAMENTE (scripts,
  `tests/e2e_e2e.py`, `tests/battery_orchestration.py`) continua no caminho
  single-agent por omissão — a chave `team_mode` continua a ter de ser escrita
  explicitamente nesses casos, exactamente como antes da M9. Sem risco de
  regressão para a suite single-agent existente.
- **O benchmark de qualidade (Fase 7) usou 7 workloads deterministicamente
  gradáveis** (ground truth local, sem rede) — por construção, tendem a ser
  tarefas que um agente único já resolve bem. Não mostrar ganho mensurável
  NESSES 7 casos não é evidência de que multi-agente não ajuda em tarefas
  ambíguas, contraditórias, ou de investigação profunda onde a crítica cruzada
  plausivelmente vale mais — isso fica por medir, não por refutado. A decisão
  "AUTO condicionado a complexidade" reflecte isto: equipa completa só entra
  quando `decide_team()` detecta complexidade real (DEEP/≥2 capabilities), não
  uma generalização de que colaboração nunca ajuda.
- **Dois bugs reais encontrados pelo próprio benchmark, corrigidos na mesma
  missão**: (1) `decide_team()` colapsava pedidos triviais para 2 papéis SEM
  SPECIALIST — um pedido "lê ficheiro.txt e diz-me X" caiu nesse ramo e o
  SYNTHESIZER (só LLM, sem tools) alucinou uma resposta sem nunca ler o
  ficheiro; corrigido para manter sempre o SPECIALIST na equipa leve (só
  CRITIC/VERIFIER são dispensados). (2) `validation.validate()` forçava FAIL
  sempre que um passo não-sonda falhava, mesmo quando a MESMA tool teve
  sucesso num passo posterior dentro da mesma task (auto-correcção normal do
  loop ReAct); corrigido para só forçar FAIL em falhas NUNCA corrigidas — a
  falha continua visível em `limitations`, nunca escondida. Ambos confirmados
  por reprodução directa e por reexecução do benchmark completo (ver
  `tests/benchmark_quality_results.json`).
- **Três bugs adicionais encontrados pela revisão adversarial obrigatória do
  `verifier`** (missão M9, antes de fechar a transição), todos corrigidos:
  (1) `_round_workers`/`_round_deliberation` perdiam o `FINDING`/`EVIDENCE` de
  um papel já terminado quando outro papel IRMÃO ficava `WAITING_CONFIRMATION`
  a meio da mesma ronda — a publicação corre agora para TODOS os resultados já
  recolhidos antes de verificar o estado de confirmação, e uma retoma nunca
  volta a correr um papel cujo `role+capability` já tem `FINDING` publicado
  (evita reexecutar tools não-idempotentes). (2) a detecção de "falha
  corrigida" em `validation.validate()` (bug 2 acima) comparava só o NOME da
  tool — um sucesso NÃO relacionado da mesma tool (alvo diferente) podia
  mascarar uma falha genuína; corrigido com sobreposição de tokens
  significativos entre os `args` da falha e do sucesso posterior
  (`_same_intent()`: ≥2 tokens partilhados e ≥50% de overlap do lado menor)
  antes de considerar "recovered". (3) `bin/hack`/`bin/osint`/`bin/_surface.sh`
  usavam `TEAM_FLAG=(--team)`/`(--single)` (overwrite) em vez de `+=`
  (accumulate) — `hack --team --single "..."` só reencaminhava a ÚLTIMA flag,
  nunca chegando ao erro de mutual-exclusividade de `agent/cli.py::main()`;
  corrigido para `+=` nos 3 scripts. Testes de regressão para os 3 casos em
  `tests/test_team.py::TestParallelWorkers` e `tests/test_quality_gates.py`
  e `tests/test_hack_osint_jobs.py`.
- **Lacuna assumida, não escondida**: o pedido de evoluir `decide_team()` para
  considerar `complexity/uncertainty/ambiguity/need-for-independent-
  verification/conflicting-evidence/task-impact/available-compute` para além
  de DEEP/contagem de capabilities NÃO foi implementado nesta passagem — só se
  manteve o `force` (override explícito de `--team`) e a composição já
  existente das Fases 2/11. Fica como trabalho pendente explícito antes de
  considerar o dimensionamento da equipa "completo" no sentido pedido.
- **Papéis independentes correm em paralelo dentro do MESMO processo/Task**
  (missão M9 Fase 4) — `_round_workers`/`_round_deliberation` usam
  `concurrent.futures.ThreadPoolExecutor`, não um Job por especialista e não
  um segundo scheduler. PLANNER corre primeiro (todos leem `task.plan`);
  SPECIALIST/RESEARCHER/OPERATOR (sem dependências entre si) correm em
  simultâneo; CRITIC/VERIFIER/SYNTHESIZER continuam sequenciais porque cada
  um depende do resultado da ronda anterior. O tecto de threads simultâneas é
  `AgentConfig.team_parallel_workers` (env `AI_TEAM_PARALLEL`, omissão `3`) —
  respeita RAM/VRAM partilhada (Ollama local/UM790), não dispara uma thread
  por papel sem limite. `Task.steps`/`TaskStore.save()` são o ÚNICO estado
  mutável partilhado entre threads; protegidos por um `threading.Lock` por
  `TeamCoordinator` — a chamada LENTA (LLM/tool) corre FORA do lock, só a
  reserva do número de passo e a gravação em disco ficam dentro. Se um papel
  entra em `WAITING_CONFIRMATION` a meio da ronda, os outros recuam
  cooperativamente na iteração seguinte em vez de arriscar sobrepor
  `task.pending_confirmation` (só cabe um pedido de confirmação de cada vez;
  um segundo fica para a ronda seguinte). A equipa COMO UM TODO já corre em
  background via `ai job submit --team` (M7 completo) — este paralelismo é
  interno a essa mesma execução, não um mecanismo novo.
- **`agent/subagents.py` não foi tocado.** Continua o scaffolding fino de
  missões anteriores (M4); `agent/team.py` sucede-o conceptualmente mas não
  o substitui formalmente nem o remove.
- **`validate()` corre duas vezes em modo equipa** quando há VERIFIER: uma
  vez dentro de `_round_verifier` (informa a síntese), outra no
  `AgentRuntime._validate()` pós-síntese (decide COMPLETED/FAILED). É uma
  função pura/idempotente — o custo é desprezável face à latência de LLM,
  não medido separadamente.

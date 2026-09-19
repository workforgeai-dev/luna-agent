# LUNA TEAM KERNEL — execução multi-agente colaborativa (missão M8)

Coordena vários papéis locais sobre a MESMA infraestrutura da AI Workstation
(router/broker/PolicyEngine/TaskManager/JobManager) — não é uma segunda
arquitectura. Uma task de equipa é uma `Task` normal com
`context["team_mode"] = 1`; sem essa chave, o caminho single-agent existente
(`AgentRuntime._plan()`/`_execute()`) corre byte-a-byte inalterado.

## Activação

```bash
ai --team "audita este endpoint em termos de segurança"
ai --team --verbose-team "..."          # mostra progresso por papel
hack --team "..." | osint --team "..."  # superfícies especializadas
ai --team --background "..." | ai job submit --team "..."   # background job
```

Sem `--team`, nada muda: é opt-in, não o comportamento por omissão desta
missão (ver LIMITAÇÕES).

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

## Dimensionamento da equipa (`agent/team.py::decide_team`)

Determinístico, sem LLM, a partir da MESMA `Route`/`Plan` que o Broker já
decide:

- mínimo 2 agentes para qualquer task real (nunca menos);
- 2-3 para pedidos normais (uma capability, modo FAST);
- 3-5 quando `Plan.mode == "DEEP"` ou há ≥2 capabilities envolvidas;
- VERIFIER só entra quando há verificação determinística disponível para a
  capability principal (CODING/DATA/CONTENT) ou a equipa já tem ≥4 membros.

Tarefas de plumbing (`ai doctor`, `job list/show`, diagnóstico interno) não
passam por aqui — continuam no caminho síncrono simples de sempre.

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

## Limitações (honestas)

- **Opt-in, não default.** A missão pede "task real → equipa por omissão";
  esta implementação exige `--team`/`context["team_mode"]`. Trocar o
  comportamento por omissão do `AgentRuntime.run()` tocaria o caminho usado
  por toda a suite de testes single-agent existente (e por quem nunca quis
  multi-agent) — risco de regressão desproporcional para esta missão. Fica
  registado como decisão de âmbito, não como trabalho esquecido.
- **Rondas sequenciais, não paralelas.** Cada papel corre dentro do MESMO
  processo/Task, um a seguir ao outro — não um Job por especialista. A
  missão pede para reusar a infraestrutura de jobs existente sem criar um
  scheduler novo; paralelizar por-papel via Job exigiria mutação concorrente
  de `Task.steps`/`TaskStore` e lógica de polling do Coordinator que não
  coube neste milestone com segurança. A equipa COMO UM TODO já corre em
  background via `ai job submit --team` (M7 completo), só a execução
  INTERNA dos papéis é sequencial.
- **`agent/subagents.py` não foi tocado.** Continua o scaffolding fino de
  missões anteriores (M4); `agent/team.py` sucede-o conceptualmente mas não
  o substitui formalmente nem o remove.
- **`validate()` corre duas vezes em modo equipa** quando há VERIFIER: uma
  vez dentro de `_round_verifier` (informa a síntese), outra no
  `AgentRuntime._validate()` pós-síntese (decide COMPLETED/FAILED). É uma
  função pura/idempotente — o custo é desprezável face à latência de LLM,
  não medido separadamente.

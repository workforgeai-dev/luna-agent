# LUNA — Fecho final de engenharia (M36.1 → M37.3 + supervisor)

Estado actual (closeout operacional 2026-10-05): branch `evolution/agentic-master-2026-09-28`,
HEAD funcional `4d9682f` (validado pela suite), 122 commits à frente de `main` (`8c406f5`),
seguido apenas do commit documental que fixa este texto. Sem remote nem push. Ver secções 4 e 9.

Data de fecho de engenharia: 2026-09-24, com HEAD funcional `163a1bc` nessa data (auditoria de fecho 2026-09-24, secção 4); `163a1bc` é hoje ancestral de `main`. O fecho de engenharia base está em `b951e56`; `ec11cf8` registou esse estado em `main` e `9c00113` corrigiu o isolamento do teste da superfície `hack` descoberto no smoke real. A auditoria final
partiu de `16c6bac` num worktree isolado e foi integrada em `main` por fast-forward;
ver secção 9.

Este documento é o relatório final e o runbook operacional dos ciclos M36 e M37
e do supervisor durável de sessões Claude Code. Serve
para duas coisas: saber o que ficou fechado e com que prova, e saber como pôr a
LUNA a correr e diagnosticá-la sem reabrir trabalho já decidido.

## 1. O que significa "fechado"

**Fechado significa que o âmbito de engenharia e de testes está concluído, com
limitações conhecidas e escritas.** Não significa que todas as dependências
externas estejam online. Em particular, o Qdrant (`localhost:6333`) e o túnel
para o worker UM790 são opcionais: quando não estão disponíveis, o `ai doctor`
reporta WARN e o RAG degrada de forma controlada (resultados vazios ou só
densos) sem falhar a execução. O LLM local funciona sem eles.

As limitações da secção 8 são fronteiras conhecidas da propriedade garantida,
não defeitos por descobrir. Nenhuma produz falso DONE, duplicação automática de
efeito ou reexecução cega.

## 2. Resumo do fecho de arquitectura

O ciclo M36 fechou a semântica de conclusão e de recuperação do runtime:

- **M36.1, semântica de conclusão.** Uma task só fecha COMPLETED quando os
  requisitos do objectivo estão provados pelo completion gate
  (`completion_gaps()` / `gate_completion()`); requisitos sem via de prova ficam
  UNPROVABLE/UNPROVEN, nunca VERIFIED por omissão.
- **M36.2, prova determinística de conteúdo.** Requisitos `kind=content` passam
  a ter via de prova sem LLM para `min_lines:N`, `min_sections:N` e
  `has_section:<slug>` (secções só em markdown). A regra tem de cobrir a
  cláusula inteira; obrigações compostas vão por ordem canónica; `min_lines` é
  tri-estado; fonte ilegível gera limitação, não refutação;
  `invalidate_changed_content` compara sha, não tempo.
- **M36.3a, recuperação consistente com crash.** Write-ahead: o Step entra em
  `task.steps` como RUNNING e é persistido antes de `spec.run()`, tanto em
  `_execute()` como em `TeamCoordinator._run_role`. `_reconcile_inflight()`
  fecha qualquer RUNNING persistido em FAILED com veredicto de efeito em
  `step.recovery` (via `simulation.classify_inflight_effect()`), sem
  reexecutar. `_rebuild_history()` reconstrói DONE + FAILED + BLOCKED + SKIPPED
  com truncagem explícita (`_HISTORY_MAX_NAO_DONE = 5`).
- **M36.3b, inteligência de recuperação.** RESEARCH deixou de ser no-op: só é
  escolhido se `available_investigations()` não for vazio (hoje apenas
  `path_exists`) e corre dentro de `after_step_failure()`. stdout nunca
  reclassifica causa. Acções vazias, ambíguas (`done` + `tool`) ou não
  parseáveis do planeador são planner contract violations, sem Step, com
  orçamento local por unidade de deliberação (`max_planner_violations`,
  default 3).
- **M36.3c, contabilidade de replaneamento e obsolescência.** `plan_version`
  (epoch do plano executável), `material_replans()` (população autoritativa que
  `max_replans`, `checkpoint_summary`, `planning.outcome`, `outcome_learning` e
  `execution.replans` contam) e rondas de revisão (`material: False`) são
  conceitos separados. Um evento material = uma entrada = um incremento. O
  portão de orçamento (`_replan_refused`) corre antes de qualquer mutação,
  incluindo replans de nó.
- **M36.3d, residuais de replaneamento.** Resume com orçamento esgotado é
  recusado sem mutar `planning`; outcomes novos levam
  `replans_semantics: "material"` e os legados não entram na média;
  `hierarchical_replans` sobrevive a replan de estratégia.
- **M36.4, rollback durável.** A compensação é write-ahead em
  `step.transaction["rollback"]` (RUNNING antes do efeito), fecha por
  observação (CONFIRMED/UNVERIFIED/FAILED) e `reconcile_rollback()` fecha um
  rollback em voo sem o repetir. Anterior não capturado nunca é apagado.
- **M37.1, identidade de efeito.** `write_file` em voo guarda
  `intended_sha256` e, quando seguro, `previous_sha256`; a reconciliação
  atribui APPLIED/NOT_APPLIED por identidade de conteúdo e UNKNOWN a qualquer
  outro conteúdo. A existência sozinha deixou de dar APPLIED (fecha CE-2).
- **M37.2, concorrência em voo.** `agent/effect_lock.py` serializa
  `write_file`/`delete` por alvo canónico (mutex em processo + `flock`),
  desde antes da classificação até depois de `mark_committed`, em runtime,
  rollback e equipa (fecha CE-1 para escritores internos). `worker_lost`
  reconcilia a compensação em voo por observação.
- **M37.3, confirmação fora do lock.** Nenhuma espera por humano acontece com
  o `effect_lock` detido; a simulação e a classificação autoritativas são
  recalculadas sob o lock depois da aprovação.
- **Supervisor (`bin/luna-supervisor`).** Corre fases Claude Code em sessões
  background, com estado em `~/.cache/luna/supervisor/`. Conclusão só por
  checkpoint JSON durável (`<phase>.done.json`); sessão desaparecida, terminada
  ou congelada sem checkpoint gera recovery limitada por `--max-restarts`
  (default 2), depois FAILED. Nunca faz `git clean` nem `git add -A`; a
  recovery parte do working tree existente. Ver `docs/LUNA-SUPERVISOR.md`.

O detalhe dos invariantes está em `.claude/NOTAS.md`, que continua a ser a fonte
autoritativa do raciocínio por trás de cada decisão.

## 3. Marcos fechados

| Marco | Commit | Mensagem | Testes focados |
|---|---|---|---|
| M36.1 | `8130546` | feat: close M36.1 completion semantics | `tests/test_m36_completion_contract.py` |
| M36.2 | `778a5cc` | fix: enforce multi-obligation content proof semantics | `tests/test_m36_2_content_proof.py` |
| M36.3a | `4b057de` | fix: make recovery crash-consistent | `tests/test_m36_3a_recovery.py` |
| M36.3b | `7e71ddb` | fix: harden recovery intelligence | `tests/test_m36_3b_recovery_intelligence.py` |
| M36.3c | `1f4408c` | fix: align replan accounting and staleness | `tests/test_m36_3c_replan.py` |
| CE-3 | `d71f2a3` | fix: reconcile inflight before resume validation | `tests/test_ce3_resume_order.py` |
| CE-4 | `5e104f1` | fix: make task persistence power-loss durable | `tests/test_ce4_durable_save.py` |
| CE-5 | `2c138a7` | fix: log team transaction verification failures | `tests/test_ce5_team_verification_event.py` |
| M36.1 W1/W6 | `f55c1eb` | fix: close verification criteria and node failure gaps | `tests/test_m36_1_w1_w6.py` |
| M36.4 | `c97abd3` | fix: make compensation rollback durable in the M18 step ledger | `tests/test_m36_4_rollback_ledger.py` |
| W2-W5 | `0f1abb3` | fix: close requirement and worker outcome invariants | `tests/test_w2_w5_audit.py` |
| M36.2b | `3457681` | fix: close deterministic content proof gaps | `tests/test_m36_2_content_proof.py` |
| M37.1 | `4a9083b` | fix: strengthen inflight effect attribution | `tests/test_m37_effect_attribution.py` |
| M36.3d | `2e4e0c6` | fix: close replan semantic residuals | `tests/test_m36_3d_replan_residuals.py` |
| M37.2 | `1b8d506` | fix: close inflight concurrency and worker recovery gaps | `tests/test_m37_2_inflight_concurrency.py` |
| M37.3 | `3f5721b` | fix: release effect lock before interactive confirmation | `tests/test_m37_3_confirm_lock.py` |
| Supervisor | `fcfe0c3`, `16c6bac`, `b951e56` | feat: add durable Claude Code supervisor; fix: require durable checkpoint for supervisor completion | `tests/test_luna_supervisor.py` |

## 4. Evidência de verificação

Resultados da validação final (2026-09-24, fecho de engenharia `b951e56` + integração documental `ec11cf8` + correcção de isolamento `9c00113` + correcção de identidade RAG em working tree):

- **Suite completa** (`pytest tests/ -q --ignore=tests/e2e`): **3213 passed, 234 subtests passed**, 0 failed.
- **Testes focados**: `tests/test_context_compiler.py` **13 passed**; `tests/test_m35_requirements.py` **45 passed**; M36.3d 15, M36.4 12, M37.1 25, M37.2 21, M37.3 12, supervisor 9; CE-3/CE-4/CE-5: 35 passed.
- **`git diff --check`**: limpo.
- **Smoke reais** (todos com exit code 0):
  - `ai` geral, «2+2»: devolveu `4`.
  - `ai --cap security`: `[rota: SECURITY]`,
    `[exec: DEEP · LOCAL · agentes=1 · cy4k:latest · INTERACTIVE]`.
  - `bin/hack`: `[rota: SECURITY]`,
    `[exec: DEEP · LOCAL · agentes=1 · cy4k:latest · INTERACTIVE]`.
- **`ai doctor`**: `OK` no estado operacional nessa data, com o túnel UM790 aberto.
  - OK: LLM (16 modelos), MODELOS, EMBED (bge-m3), QDRANT (22 colecções),
    SPARSE, RERANK, ESTADO, TASKS, SECTOOLS (26), MCP, TÚNEL e ARTIFACTS.
  - O estado degradado anterior (QDRANT/TÚNEL WARN) foi recuperado nesta
    auditoria com `um790 tunnel`; `um790 status` confirmou o host UP e Qdrant
    no container activo. O túnel é mantido como processo operacional desta sessão.
- **Supervisor em uso real**: esta própria auditoria correu como fase
  `FINAL-CLOSEOUT` sob `bin/luna-supervisor`, terminou com checkpoint DONE e
  `restart_count=0`. A prova de recovery com `SIGSTOP` de 2026-09-23 está em
  `docs/LUNA-SUPERVISOR.md`.
- **Achado adicional pós-auditoria**: o primeiro smoke real de `bin/hack` expôs que
  `AI_SURFACE=hack` contaminava um teste que verificava o default da CLI (`surface=ai`).
  O teste foi tornado hermético em `9c00113`, sem alterar `bin/hack` nem o routing de
  produção; o smoke foi repetido e terminou com exit code 0.
- **Achado funcional orientado ao objectivo final**: com Qdrant activo, o pedido
  «qual é o objetivo principal deste projeto?» recuperava conteúdo GLOBAL do
  `owasp-api` e a resposta identificava erradamente esse projecto. A causa era a
  ausência de contexto local no chat e a impossibilidade de `kb_hybrid` GLOBAL
  distinguir semanticamente projectos. `agent/context.py` passou a detectar pedidos
  explicitamente project-local, bloquear RAG GLOBAL nesse caso e fornecer um bloco
  PROJECT local com identidade, árvore de topo e excerto do README, fenced/redigido.
  A prova real passou a identificar correctamente a AI Workstation/LUNA. Regressões
  em `tests/test_context_compiler.py` e suite final verde: **3213 passed, 234 subtests**.

### Auditoria de fecho 2026-09-24 (HEAD `163a1bc`)

Números re-medidos, não herdados:

- **Suite completa** (`pytest tests/ -q`, Qdrant vivo via túnel UM790):
  **3227 passed, 234 subtests passed, 0 skipped**. Com o túnel em baixo a mesma
  suite dá 20 skipped (testes de integração `skipUnless(RAG_UP)`), nunca falhas.
- **E2E da CLI** 32/32 e **bateria** 116/116. `git diff --check` limpo.
- **`ai doctor`**: PLATAFORMA SAUDÁVEL com o túnel aberto.
- **Smokes reais** num scratch vazio: `ai`, `ai --cap security`, `bin/hack`.
- **Recovery/resume real**: escrita fora do workspace → `WAITING_CONFIRMATION`
  sem TTY → `ai --resume <id> --yes` → `COMPLETED`, ficheiro com o conteúdo pedido.
- **RAG scoped real**: documento e memória ingeridos em `--project
  luna-closeout-smoke`, recuperados por `ai --project luna-closeout-smoke
  "…?"` a partir de outro directório; dados de smoke removidos no fim.

Defeitos concretos encontrados e corrigidos, cada um com regressão:

- `748df7b`: `project_tree` descia em worktrees aninhados; resposta LLM apoiada
  em RAG era gravada como `USER_STATED`.
- `299f747`: um pedido informativo com `--cap security` em `~/ai` sobrescreveu
  `.claude/NOTAS.md` (restaurado de HEAD). Pedido informativo passa a pedir
  CONFIRM antes de sobrescrever ficheiro pré-existente; criar ficheiros novos ou
  reescrever os da própria task continua ALLOW.
- `f291960`: o chat ignorava `--project`/`--cwd` (memória/documentos do
  projecto errado, sem aviso). `ad79699` tornou o teste imune a `AI_RAG=0`
  herdado de outros módulos.
- `05b1d81`: `ai documents inspect/remove` rejeitava o id de 12 caracteres
  mostrado por `list`.
- `163a1bc` (achados do `verifier`): num pedido informativo, `run` com
  redirect/`tee`/`cp`/`mv`/`sed -i` contornava o guard de `write_file`; passa a
  CONFIRM (comandos de análise sem escrita continuam ALLOW; `bin/hack` repetido
  em scratch: exit 0, COMPLETED). `ai documents remove ""` resolvia o prefixo
  vazio para o único documento do projecto; deixou de resolver.

Não foram corridos benchmarks neste fecho.

### Closeout operacional 2026-10-05 (HEAD `4d9682f`)

- **Suite completa** (`pytest -q tests`): **4753 passed, 25 skipped, 1386 subtests
  passed**, rc=0, com o Ollama vazio (só `bge-m3` residente). Corrida sobre a
  árvore idêntica a `4d9682f` (ficheiros rastreados inalterados entre a corrida e
  os commits). Evidência: `experiments/closeout-ops-2026-10-05/evidence/suite-patched-run2*`.
- Base `24b1f03`; commits do closeout na secção 9. Limitações medidas na secção 8,
  "Closeout operacional 2026-10-05".

## 5. Pré-requisitos operacionais

| Componente | Obrigatório | Efeito se indisponível |
|---|---|---|
| LLM local (modelos, embed) | Sim | O `ai` não responde; `ai doctor` falha em LLM/models |
| Directório de estado (`AI_STATE`, default `~/ai/state`) | Sim | Tasks e checkpoints não persistem |
| Qdrant em `localhost:6333` | Não | `ai doctor` WARN; RAG vazio/só denso |
| Túnel UM790 | Não | `ai doctor` WARN; sem worker remoto, execução local |

`bin/ai` exporta `AI_STATE` e `PYTHONPATH=$HOME/ai` e faz `exec python3 -m
agent.cli`. `bin/hack` reutiliza o mesmo backend com a capability SECURITY
forçada; a policy (CONFIRM para privileged/destructive/external) nunca é
relaxada por essa superfície.

## 6. Comandos seguros

A suite corre a partir de `~/ai`. Os smoke checks correm **num directório
scratch vazio, nunca em `~/ai`**: o caminho agêntico (`--cap`, `bin/hack`)
trata o cwd como workspace autorizado e o planner pode propor escrever nele.
Smoke real de 2026-09-24 em `~/ai` sobrescreveu `.claude/NOTAS.md` (715 linhas
para 1); desde `299f747` um pedido informativo já não sobrescreve ficheiros
existentes sem confirmação, mas o scratch continua a ser a regra.

```fish
cd ~/ai

# Ajuda e diagnóstico
ai --help
ai doctor

# Suite completa, sem e2e
pytest tests/ -q --ignore=tests/e2e

# Smoke checks: sempre num scratch vazio
cd (mktemp -d)

# Smoke: rota geral
ai "quanto é 2+2?"

# Smoke: capability de segurança (espera SECURITY/DEEP/LOCAL/agentes=1/cy4k:latest)
ai --cap security "explica o que é SHA-256"

# Smoke: superfície hack (mesma rota de segurança)
bin/hack "explica a diferença entre TCP e UDP"
```

Os três smoke checks devem terminar com exit code 0 (`echo $status` em fish).
Se o planner propuser sobrescrever um ficheiro existente, a task termina em
`WAITING_CONFIRMATION` (sem TTY e sem `--yes`): é o comportamento correcto;
`ai --list` mostra-a e pode ser cancelada ou retomada com `ai --resume <id>`.
Pedidos de chat respeitam `--project` e `--cwd` desde `f291960`.
Um WARN de QDRANT/UM790 no `ai doctor` é esperado quando esses serviços não
estão levantados e não bloqueia os smoke checks.

## 7. Notas de recuperação

- **Um RUNNING persistido nunca é um DONE nem uma reexecução.** No arranque,
  `_reconcile_inflight()` fecha-o em FAILED; o veredicto de efeito (APPLIED /
  NOT_APPLIED / UNKNOWN) fica em `step.recovery`. Com `effect_identity`
  (M37.1) o veredicto vem da identidade de conteúdo; conteúdo que não é nem o
  pretendido nem o anterior é UNKNOWN, nunca NOT_APPLIED.
- **Ordem no arranque**, igual em single-agent e em equipa: reconcile (inclui
  `reconcile_rollback`), revalidação de estado obsoleto (CE-3), rebuild de
  history, trabalho novo.
- **Worker perdido** (`jobs._resolve_if_worker_lost`): task FAILED com
  `execution_outcome.state=UNKNOWN`, passos RUNNING com efeito UNKNOWN,
  compensação em voo reconciliada por observação; nunca reexecuta.
- **A reconciliação não conta como falha**: não chama `record_step_outcome()`
  nem `_on_step_failure()`; ser morto pelo SO não é estagnação.
- **O history reconstruído é contexto, não prova.** Só `next_action()` o
  consome; não entra em `gather_evidence` nem no completion gate.
- **Orçamentos após resume:** o orçamento de planner violations é local e não
  é herdado; `max_replans` conta só replans materiais (ver limitação M36.3c-1).
- **Para inspeccionar uma task retomada**, olhar para `step.recovery` dos
  passos FAILED, para a entrada sintética `n=0` do history (quantas não-DONE
  foram omitidas) e para `task.context['planning']` (`history` com
  `material`).

## 8. Limitações conhecidas

As limitações do fecho de 2026-09-24 estão documentadas em `.claude/NOTAS.md`; as
limitações identificadas no closeout operacional de 2026-10-05 estão registadas
nesta secção e na evidência do closeout. Nenhuma é blocker.

### Auditoria de fecho 2026-09-24

- **Pedido puramente explicativo com `--cap`/`bin/hack`**: a capability força o
  caminho agêntico (cy4k), não o chat. A resposta pode vir como meta-resposta
  sobre os passos executados, sem a explicação pedida. Para perguntas usar `ai`
  sem `--cap`. Não alterado: forçar o caminho agêntico é a semântica de `--cap`.
- **Validação «passos sem falha»** ignora sondas read-only falhadas
  (`is_probe_step`), por desenho; uma sonda falhada não reprova a task.
- **Escrita fora do workspace via `run`**: `_outside_workspace` só analisa
  `write_file`; `run` com redirect para fora do projecto classifica como
  SAFE_WRITE e é ALLOW em STANDARD. Pré-existente (não introduzido nesta
  auditoria); o alvo de um comando shell não é resolúvel de forma fiável. Num
  pedido informativo fica coberto pelo CONFIRM de `163a1bc`.
- **Hermeticidade dos testes RAG**: com Qdrant vivo correm os testes de
  integração `skipUnless(RAG_UP)`; stubs de `next_action` têm de aceitar
  `**kw` (ex.: `knowledge=`), senão só falham com o túnel aberto.

### M36.3a: recuperação (CE-1 a CE-5)

- **CE-1, corrigido para escritores internos (M37.1 + M37.2).** A corrida
  last-writer no mesmo ficheiro deixou de envenenar a atribuição: o
  `effect_lock` serializa escritores LUNA por alvo canónico e a reconciliação
  por identidade dá UNKNOWN (não APPLIED) a conteúdo alheio. Continua aberto
  para escritores externos (ver M37.2 abaixo).
- **CE-2, corrigido (M37.1).** Anterior grande/binário/com segredo fica sem
  hash e já não cai em APPLIED por existência: só o conteúdo pretendido
  atribui APPLIED, o resto é UNKNOWN. Checkpoints antigos sem
  `effect_identity` mantêm o comportamento legado.
- **CE-3, corrigido (`d71f2a3`).** A revalidação de resume corre dentro de
  `AgentRuntime.run()` depois de `_reconcile_inflight()`, por isso já não vê
  passos RUNNING. Testes: `tests/test_ce3_resume_order.py`.
- **CE-4, corrigido.** `persistence.save()` faz flush + `fsync` do tmp antes
  de `os.replace` e `fsync` do directório depois: durável contra falha de
  energia em POSIX com fsync de directório. Erros reais de fsync propagam; um
  FS que recuse fsync de directório (EINVAL/ENOTSUP) degrada para
  durabilidade de processo com aviso `DurabilityUnavailable` e
  `TaskStore.dir_durable = False`. Testes: `tests/test_ce4_durable_save.py`.
- **CE-5, corrigido.** O caminho de equipa emite agora
  `transaction.verification_failed` quando `mark_committed()` deixa
  `verification.ok=False` numa tool que devolveu ok: um evento por passo, com
  `n`, `tool` e `detail` redigido e limitado a 200, paridade exacta com o
  single-agent. Estado da task, rollback, política e conclusão inalterados.
  Testes: `tests/test_ce5_team_verification_event.py`.

A compensação (`rollback_transaction`) passou a ser durável no ledger do
próprio passo em M36.4 (`step.transaction["rollback"]`), sem Step próprio.

### M36.3c/M36.3d: replaneamento

1. **Resume com `max_replans` esgotado** é recusado sem recomputar a
   estratégia nem mutar `planning` (M36.3d R1).
2. **Registos de outcome legados** (sem `replans_semantics`) contam para a
   taxa de desfecho mas não para a média de `replans` até o histórico rodar
   (`_MAX_OUTCOMES_SCANNED`); não há conversão fiável de revisões para
   materiais.
3. **`hierarchical_replans`** é copiado para o novo `planning` quando a
   estratégia muda (M36.3d R3); continua a ser só observacional.

### M37.1/M37.2/M37.3: efeitos em voo

- APPLIED por identidade significa **efeito presente, não prova causal** (outro
  escritor pode ter escrito o mesmo conteúdo; repetir seria nulo).
- O `effect_lock` é advisory: escritores externos à LUNA não o respeitam;
  `state_root` diferentes não se serializam entre si; `delete` de uma
  directoria não serializa com escritas a ficheiros dentro dela.
- A compensação calcula a chave de lock a partir de `step.args` persistidos;
  se o `path` tiver sido redigido, corre sem lock.
- `worker_lost` fecha passos RUNNING com efeito UNKNOWN sem reclassificar por
  identidade; só a compensação em voo é reconciliada por observação.
- Na equipa, a confirmação de um papel segura `self._lock`: outros papéis que
  cheguem à policy esperam pelo humano (semântica de um único
  `pending_confirmation`). O humano aprova a acção, não o estado: se o alvo
  mudar durante a confirmação, a escrita avança sobre o estado novo e a
  transacção regista-o.
- Passos confirmáveis emitem `simulation.performed` duas vezes (`locked=False`
  e `locked=True`).

### Supervisor

- **Corrigido nesta auditoria.** (1) `read_checkpoint` aceitava qualquer
  `status`: um `<phase>.done.json` com `"status":"FAILED"` era lido como
  conclusão DONE (e um `.failed.json` com `DONE` como falha). Agora o `status`
  tem de coincidir com o tipo de checkpoint. (2) `LOCK_PATH` era fixado no
  import a partir do `STATE_DIR` real, por isso os testes que redireccionam
  `STATE_DIR` tentavam o lock global e falhavam (`another luna-supervisor
  instance is running`) sempre que um supervisor real estava activo, ou seja,
  em qualquer fase supervisionada que corresse a suite. O lock segue agora o
  `STATE_DIR`. Regressões: `test_checkpoint_status_must_match_kind`,
  `test_lock_follows_state_dir` (falham os dois no código anterior).
- A detecção de inactividade só dispara com `status == "busy"`; um processo
  congelado (`T`) é detectado em qualquer estado.
- **Corrigido no closeout operacional 2026-10-05.** Com claude 2.1.280,
  `claude agents --json` continua a listar uma sessão terminada (`claude stop`,
  crash) como `{"state": "stopped"|"done"}` sem `status` nem pid. O supervisor
  lia `status` vazio e ficava em ciclo sem DONE nem recovery. Agora `state`
  `done`/`stopped` sem `status` conta como estado terminal e entra no ramo de
  stall → recovery. Só esses dois valores: no arranque a sessão aparece como
  `{"state": "working"}` sem `status`, e tratar isso como stall dava restarts
  espúrios (medido). Regressão: `test_ended_session_without_status_triggers_recovery`
  (falha no código anterior). Prova real: worker morto com `claude stop` a meio
  de uma fase → STALLED → `recovery1` retoma pelo ledger → `--verify` exit 0 →
  DONE (`experiments/closeout-ops-2026-10-05/`).
- `restart_count` é lido do estado anterior da fase: relançar uma fase que já
  gastou o orçamento dá FAILED ao primeiro stall. É deliberadamente limitado,
  não reinicia a zero.
- O checkpoint prova que a sessão declarou conclusão de forma durável; não
  prova por si a qualidade do trabalho. A evidência é a da secção 4.

### M36.1: avisos da auditoria (W1 a W6)

- **W1, critérios acima do limite. RESOLVIDO.** `_MAX_CRITERIA = 12` deixava
  critérios para além do 12.º sem resultado e `total` a contar só a amostra
  (prova total dava PARTIAL; o gate B2 já impedia COMPLETED). O corte foi
  removido: `verify_goal` avalia todos os critérios sanitizados, com a mesma
  sanitização e cache por critério. Testes em `tests/test_m36_1_w1_w6.py`.
- **W2 a W5, RESOLVIDOS (`0f1abb3`).** `Task.from_dict` faz `deepcopy`;
  `covered` deixou de ser escrito e é descartado na rehidratação; esquema
  fechado de requisitos (`requirement_schema_error`), inválidos saem como
  UNPROVABLE; `worker_lost` fica FAILED com `execution_outcome` UNKNOWN e
  `completion_state` UNCERTAIN, nunca aprendido. Testes:
  `tests/test_w2_w5_audit.py`.
- **W6, `node_failed` sem teste directo. RESOLVIDO.** Testes directos do
  produtor `_hierarchy_fail_node`/`mark_failed` em `tests/test_m36_1_w1_w6.py`:
  nó activo FAILED com razão, evento emitido uma vez, dependente BLOCKED, pai
  FAILED, nós terminais intocados, falta de verificação nunca vira FAILED.
  Nenhum bug exposto; semântica inalterada.

### M36.2: limitações de prova determinística de conteúdo

Independentes dos avisos W1 a W6. Três classes de requisito de conteúdo
continuam UNPROVABLE por desenho:

- cardinalidade distributiva («uma linha por ficheiro»);
- formato nomeado («no formato CSV»);
- secções em ficheiros não-markdown.

### Closeout operacional 2026-10-05

Medido com o `ai` real em scratch; nada disto foi corrigido (seria semântica
nova, fora de M36/M37). Evidência em `experiments/closeout-ops-2026-10-05/`.

- **`--cap security` informativo (cy4k):** 3 de 5 corridas em scratch vazio
  terminaram COMPLETED sem responder. O cy4k pede ficheiros que não existem,
  os reads falhados contam como sondas e um pedido sem entregável fica
  EXECUTED. `hack` respondeu 3/3.
- **Delete confirmado** termina INCOMPLETE em 4 de 6 corridas com o ficheiro
  apagado (as outras 2 COMPLETED): o agente verifica com `ls` do alvo apagado,
  que falha. É sub-afirmação, nunca falso sucesso.
- **Nomes-modelo no pedido:** «cada parteN.txt contém…» faz o extractor M35
  tomar `parteN.txt` como entregável e o desfecho é FAILED (falha fechada).
- **«Guarda isto na memória» com o Qdrant em baixo:** termina INCOMPLETE, mas o
  agente escreveu `.env` e `config.json` no workspace em vez de se limitar à
  memória.
- **`tests/luna-l44-*`:** `test_l4_4_fallback` cria o estado em `tests/` e
  limpa-o com `addCleanup`. Um pytest morto por SIGKILL ou SIGTERM deixa a pasta para
  trás (reproduzido); a corrida normal e o SIGINT não deixam. Remover à mão.
- **Teste não hermético:** `test_broker::test_runtime_uses_forced_cap_from_context`
  lê `/api/ps` do Ollama ao vivo. A primeira corrida da suite teve 1 failure por
  causa do estado real do Ollama (`evidence/suite-patched.txt`); a run2 foi feita
  com o Ollama vazio e é a suite final relevante: 4753 passed, 25 skipped, 1386
  subtests, rc=0 (secção 4). O teste não foi alterado.

## 9. Estado Git no fecho

Estado actual (closeout operacional 2026-10-05): branch `evolution/agentic-master-2026-09-28`,
HEAD funcional `4d9682f`, 122 commits à frente de `main` (`8c406f5`); o commit seguinte
só altera este documento. Sem remote nem upstream configurado; nada foi enviado (push).
Base do closeout `24b1f03`; commits do closeout:

```
4d9682f notas: invariantes do closeout operacional M36/M37
1cb37ad docs: closeout operacional M36/M37 de 2026-10-05
5532d2d tests: regressão do supervisor para sessão stopped/done sem status
3c10fe3 luna-supervisor: tratar sessão terminada sem status como stall
```

Fecho de engenharia de 2026-09-24: HEAD funcional `163a1bc` nessa data, hoje
ancestral de `main`. Este relatório é documentação de fecho posterior ao commit funcional. A auditoria final foi feita num worktree
isolado (branch `worktree-final-closeout`, base `16c6bac`) e produziu o fecho de engenharia em
`b951e56`, `fix: validate supervisor checkpoint status and isolate its lock`. `ec11cf8`
registou esse estado em `main`; `9c00113` corrigiu o isolamento do teste da superfície
`hack`; `ce4bf2d` corrigiu a identidade de projecto antes do RAG GLOBAL; `748df7b` a `163a1bc`
são as correcções da auditoria de fecho (secção 4). Sem remote configurado.

```
163a1bc fix: close shell-write and empty-id gaps found in closeout review
ad79699 test: make chat context flag test independent of AI_RAG leaks
05b1d81 fix: accept the displayed id prefix in ai documents inspect/remove
f291960 fix: honour --project and --cwd on the chat path
299f747 fix: require confirmation before informational tasks overwrite files
748df7b fix: skip nested worktrees in project tree and keep LLM claims inferred
7315d54 docs: record project-local RAG isolation
ce4bf2d fix: anchor project-local context before global RAG
9c00113 fix: isolate hack smoke validation environment
b951e56 fix: validate supervisor checkpoint status and isolate its lock
16c6bac fix: require durable checkpoint for supervisor completion
3f5721b fix: release effect lock before interactive confirmation
1b8d506 fix: close inflight concurrency and worker recovery gaps
2e4e0c6 fix: close replan semantic residuals
fcfe0c3 feat: add durable Claude Code supervisor
3457681 fix: close deterministic content proof gaps
adb52fd docs: record M36.4 rollback ledger in session notes
0f1abb3 fix: close requirement and worker outcome invariants
c97abd3 fix: make compensation rollback durable in the M18 step ledger
f1b8f13 test: make bare pytest import the agent package
f55c1eb fix: close verification criteria and node failure gaps
2c138a7 fix: log team transaction verification failures
5e104f1 fix: make task persistence power-loss durable
d71f2a3 fix: reconcile inflight before resume validation
4a9083b fix: strengthen inflight effect attribution
c4f49b7 docs: close LUNA M36 engineering cycle
1f4408c fix: align replan accounting and staleness
7e71ddb fix: harden recovery intelligence
4b057de fix: make recovery crash-consistent
778a5cc fix: enforce multi-obligation content proof semantics
8130546 feat: close M36.1 completion semantics
```

Caminhos não rastreados **permanentemente fora do âmbito**, que não devem ser
adicionados, alterados nem apagados como parte deste trabalho:

```
.claude/test-cmd
experiments/media-worker-um790/artifacts/2165947bfa4eca8a.png
remote_workers/
```

(`docs/STACK-ROUTING.md` e `docs/architecture/` constavam desta lista e estão hoje
rastreados.)

Untracked no closeout operacional 2026-10-05, nenhum apagado:

- evidência do closeout: `experiments/closeout-ops-2026-10-05/`;
- artefactos de pytest morto a meio: `tests/luna-l44-*` (ver secção 8);
- material não aplicado: `patches/`;
- restantes (docs e experiments de auditorias anteriores, `ok.txt`): pré-existentes,
  deixados como estavam.


## 10. Não reabrir, salvo mudança de âmbito

Os pontos seguintes estão decididos. Reabri-los exige uma mudança de âmbito
explícita, não um bug report:

- Write-ahead de Step RUNNING e reconciliação para FAILED + `step.recovery`,
  sem reexecução, em `_execute()` e no Team.
- Política do veredicto de efeito: identidade de conteúdo quando existe
  (M37.1), UNKNOWN na dúvida, nunca NOT_APPLIED sem observação do anterior;
  checkpoints legados mantêm a política conservadora antiga.
- `effect_lock` por alvo canónico, adquirido antes da classificação e solto
  depois de `mark_committed`; ordem effect lock → `self._lock` na equipa;
  nenhuma confirmação humana com o lock detido (M37.2/M37.3).
- Supervisor: conclusão só por checkpoint JSON durável com `status` coerente;
  recovery limitada; nunca `git clean` nem `git add -A`.
- A reconciliação não conta como falha nem como estagnação.
- History reconstruído como contexto, fora da evidência e do completion gate.
- stdout não é fonte de causa; `stdout_scan` foi removido de propósito.
- RESEARCH só com investigação disponível; `research_by_cause` limita a uma
  investigação por causa; `attempts_by_cause` conta só reparações executadas.
- Contrato mínimo do planeador (`{"done": true}` ou `{"tool": ...}`),
  precedência PARSE_ERROR > AMBIGUOUS_ACTION > EMPTY_ACTION, orçamento local.
- Separação `plan_version` / `material_replans()` / rondas de revisão, e o
  portão de orçamento antes de qualquer mutação.
- Via de prova de conteúdo limitada a `min_lines`, `min_sections`,
  `has_section`; as três classes UNPROVABLE da secção 8 continuam UNPROVABLE.
- CE-1 a CE-5 fechados (CE-1 só para escritores internos). As limitações da
  secção 8 (lock advisory, `state_root` distintos, `delete` de directoria,
  M36.3c/M36.3d) são fronteiras aceites; resolvê-las é trabalho novo.
- Qdrant e UM790 opcionais, com degradação controlada do RAG.

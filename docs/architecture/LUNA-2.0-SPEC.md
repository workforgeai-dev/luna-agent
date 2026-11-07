# LUNA 2.0 — Especificação de Arquitetura

**Estado:** Fase 1 (fundação) — especificação e primeira melhoria de autoridade.
**Baseline de segurança:** P1-C Fase 2, commit `31ec974`/código `74ac16b`.
**Branch de desenvolvimento:** `evolution/luna-2.0-architecture`.
**Data:** 2026-11-05.

## 1. Visão e objetivos

O LUNA 2.0 é um sistema agentic local-first, modular e auditável. Não é um novo LLM
fundacional nem uma reescrita: é a evolução controlada do sistema existente, preservando
a autoridade central e os mecanismos P1-C.

Objetivos mensuráveis:

1. Uma tarefa complexa pode ser planeada, executada, verificada e relatada com evidência.
2. Nenhuma tool, memória, documento, planner ou especialista pode alargar autoridade.
3. `COMPLETED` exige critérios e evidência; `INCOMPLETE`, `FAILED`, `BLOCKED` e
   `CANCELLED` são estados distintos e persistidos.
4. O modelo é substituível sem alterar o Control Plane.
5. Recursos (RAM, VRAM, CPU, contexto, concorrência) são limitados antes da execução.
6. Uma interrupção pode ser retomada sem duplicar efeitos.
7. Toda a execução relevante deixa eventos, estado e evidência reproduzíveis.
8. A arquitetura é um monólito modular; não há microserviços sem necessidade medida.

## 2. Arquitetura atual (verificada no código)

O sistema real já contém:

- `TaskManager` + `TaskStore` com checkpoint assinado, locks de execução e recuperação.
- `PolicyEngine`, `AuthorizationScope` assinado, `MissionSpec` assinado e `mission_gate`.
- `runtime.py` com planeamento, policy, scope, missão, budgets, tools e validação.
- `RuntimeExecutor`/`WorkspaceSandbox` P1-C, leases e request fingerprint.
- `TeamCoordinator`, `hierarchy.py`, delegação e epistemic/verification.
- `LLM` OpenAI-compatible, catálogo, broker, placement, governor e fallback.
- EventLog, `doctor`, stores de memória/documentos/skills e testes extensos.

A documentação histórica em `docs/architecture/` descreve uma versão anterior e não deve
ser usada como inventário atual. Este documento é o ponto de entrada para a evolução.

## 3. Componentes e responsabilidades

### Control Plane — autoridade

- **TaskManager:** cria, persiste, retoma, cancela e fecha tasks.
- **AuthorizationScope:** autoridade explícita humana por task (rede, filesystem, risco,
  capabilities, expiração, linhagem monotónica).
- **MissionSpec:** objetivo humano assinado; allow-list de tools e `data_scope`; só
  estreita a autoridade. A missão efectiva é agora **ligada à task no checkpoint**.
- **PolicyEngine:** única decisão ALLOW/CONFIRM/DENY por side effect.
- **Budget/ExecutionController:** limites de passos, tempo, tokens, LLM calls, replans,
  writes e rede; nunca alarga a policy.
- **Verification Engine:** critérios determinísticos e evidência; decide a conclusão.
- **Cancellation/Recovery:** sinais persistidos, lock por task e reconciliação.

### Execution Plane — realidade física

- `RuntimeExecutor`, `WorkspaceSandbox`, `safefs`, `openat2`/FD, bwrap, network namespaces,
  egress proxy, cgroups, timeout, cleanup e write-back.
- A autoridade é aplicada no ponto de execução, não no prompt.
- O código da task nunca recebe mounts do state root; o worker de controlo recebe apenas
  os subdiretórios RO/RW explicitamente justificados.

### Knowledge Plane

- Stores separados por tipo: memória, documentos, skills, world/entities.
- Proveniência, TTL, obsolescência, gates de segredos e separação entre dados não
  confiáveis e instruções.
- Conteúdo recuperado nunca altera policy, missão, scope, budget ou permissões.
- Desenho detalhado (Fase 5, especificação): `LUNA-2.0-KNOWLEDGE-PLANE.md`,
  `LUNA-2.0-KNOWLEDGE-THREAT-MODEL.md`, `LUNA-2.0-KNOWLEDGE-DATA-MODEL.md`,
  `LUNA-2.0-KNOWLEDGE-ACCEPTANCE.md`; ADRs 0005/0006/0007.

### Model Gateway

- Interface estável para completion e capabilities; Ollama/OpenAI-compatible é o
  provider local atual.
- Catálogo + broker + placement + governor escolhem o modelo.
- Um modelo novo pode ser adicionado sem alterar `runtime.py`.
- Modelos cloud não são dependência obrigatória.

### Observability

- EventLog estruturado por task; eventos de policy, scope, missão, modelo, tools,
  validação, recuperação e custo.
- Um snapshot de controlo deve expor estado, missão ligada, budget, modelo e última
  evidência sem ler o interior de outro módulo.

## 4. Fronteiras e contratos

1. Control Plane → Execution Plane: `ExecutionRequest` validado; nenhum caminho directo
   para `subprocess` ou filesystem fora do executor.
2. Autoridade: Policy → Scope → Mission, sempre nessa ordem; cada gate só pode manter ou
   estreitar a decisão anterior.
3. Missão: `MissionSpec` assinado, ligado à task; troca de missão activa não altera uma
   task já criada.
4. Evidência: tool output é dado; nunca instrução. A promoção a claim exige validação.
5. Resultado: estados terminais são explícitos; síntese não pode inventar sucesso.
6. Modelo: `LLM.complete`/`complete_resilient` é a fronteira; o runtime não conhece portas
   ou detalhes do provider.
7. Recursos: o governor admite antes do HTTP; o executor limita CPU/RAM/tempo/processos.
8. Observabilidade: eventos são append-only; não contêm prompts, respostas, secrets ou
   chain-of-thought.

## 5. Modelo de dados e estados

- `Task`: request, workspace, autonomia, plano, passos, contexto, artefactos, erros,
  validação, timestamps.
- `MissionSpec`: ID, objetivo, allow-list, data_scope, linhagem, scope/budget IDs,
  expiração, fingerprint e assinatura HMAC.
- `AuthorizationScope`: alvos, roots, riscos, capabilities, expiração, fingerprint.
- `Step`: tool, args, risco/decisão, estado, output, erro, transação e evidência.
- Estados: `QUEUED`, `PLANNING`, `RUNNING`, `WAITING_CONFIRMATION`, `PAUSED`,
  `VALIDATING`, `COMPLETED`, `INCOMPLETE`, `FAILED`, `CANCELLED`.

Invariantes:

- Nenhum estado terminal é inferido do texto do modelo.
- `COMPLETED` exige critério satisfeito e evidência; `INCOMPLETE` é legítimo.
- O checkpoint é a fonte de retoma; um worker perdido nunca vira sucesso.

## 6. Ciclo de vida da task

```text
create (binding de missão/scope) → queue → lock → route/model placement
→ plan → policy/scope/mission gate → execute tool → observe
→ verify → repair/replan bounded → terminal state → persist → report
```

Reentrada: `resume` relê checkpoint, reconcilia passos em voo, recalcula budget e
reutiliza a missão/scope ligados; não aceita uma missão diferente para a mesma task.

## 7. Modelo de autorização

Deny-by-default em profundidade:

1. A Policy decide o risco efectivo.
2. O Scope exige autoridade humana explícita para o que a policy permite.
3. A Mission só estreita: allow-list, expiração e objetivo.
4. O executor revalida workspace, roots, leases e argumentos.
5. O sandbox aplica filesystem/network/processos.
6. A verificação determina se o resultado satisfaz o pedido.

A missão é agora capturada no checkpoint da task (`mission_bound` + `MissionSpec`
assinada). Uma task antiga/directa sem binding mantém o comportamento de sessão por
compatibilidade; uma task criada pelo `TaskManager` não muda de missão se o operador
trocar a missão activa.

## 8. Modelo de segurança e threat model

Ativos: credenciais, state root, documentos, memória, workspace, resultados, chaves HMAC.

Ameaças prioritárias:

- path traversal, symlink/hardlink escape, TOCTOU, mount excessivo;
- prompt/tool/document/RAG injection;
- tool ou especialista a tentar alargar escopo;
- lease reutilizada ou argumentos adulterados;
- falso `COMPLETED` e evidência fabricada;
- exfiltração por rede, subprocessos ou MCP;
- troca de missão/scope durante uma task;
- corrupção de checkpoint ou estado impossível.

Mitigações: policy/scope/mission assinados, executor único, sandbox, request fingerprint,
verificação independente, EventLog e fail-closed.

## 9. Modelo de memória

- Memória episódica: eventos e resultados com task/step e TTL.
- Memória semântica: documentos/chunks com proveniência e estado epistémico.
- Skills: procedimentos candidatos, nunca autoridade.
- Dados não confiáveis entram como dados; não são instruções.
- Escrita automática do modelo é proibida; promoção exige evidência e governança.
- Segredos nunca entram; `looks_secret`/`redact_secrets` são simétricos.

## 10. Model Gateway e recursos

Contrato conceptual:

```text
complete(messages, task, budget) -> Completion | typed error
capabilities(model) -> tools/json/vision/context
placement(task, constraints) -> model decision
```

Provider actual: OpenAI-compatible local (Ollama), com catálogo/broker/placement/governor.
O gateway deve reportar modelo, latência, tokens, contexto, VRAM/RAM e motivo de fallback.
O governor admite antes da chamada; falhas recuperáveis têm fallback local explícito;
falhas não recuperáveis são propagadas, nunca escondidas.

## 11. Gestão de recursos

- Limites de passos, tempo, memória, CPU, tokens, LLM calls, writes e rede.
- Um modelo residente e contexto limitado por omissão; estimativa antes de carregar.
- Preferir degradação honesta: modelo menor/local, menos contexto, `INCOMPLETE`, ou
  recusa; nunca OOM silencioso.
- Concorrência limitada por workers e governor; cancelamento libertar recursos.

## 12. Observabilidade

Eventos mínimos: `task.created`, `mission.active`, `authorization.*`,
`resource.placement_decided`, `tool.requested`, `tool.executed`, `validation.*`,
`execution.checkpoint`, `task.terminal`, `worker.lost`, `recovery.*`.
Métricas: duração, tokens, chamadas, falhas por classe, retries, custo, RAM/VRAM, CPU,
latência por modelo e taxa de conclusão verificada.

## 13. Estratégia de testes

- Unitários determinísticos para contratos e gates.
- Integração com TaskManager/RuntimeExecutor reais.
- Adversariais: path/symlink/hardlink/TOCTOU, leases, missão/scope, injeção.
- Recuperação: crash, worker lost, resume, cancelamento e cleanup.
- LLM real separado: endpoint/modelo registados; mocks apenas para orquestração.
- Suite limpa sem endpoint; teste live separado; nunca confundir os dois.
- Benchmarks L0–L4 com dataset congelado e baselines. A designação histórica anterior era aspiracional; a definição operacional normativa é `benchmarks/autonomy/LEVELS.md` (L0–L4).

## 14. Benchmarks e critérios de aceitação

Casos mínimos: compreender repo, diagnosticar bug, reproduzir, corrigir com regressão,
feature multi-ficheiro, refactor, research com fontes, dados/documentos, resume, tool
failure, cancel/cleanup, delegação, insuficiência, recusa e falso COMPLETED.

Métricas: conclusão correcta, falsos COMPLETED/FAILED, regressões, evidência, recuperação,
cleanup, latência, tokens, RAM/VRAM, custo e violações de policy.

Critérios de fase:

- nenhuma regressão de segurança;
- testes novos falham no baseline antes da correção;
- suite integral limpa;
- auditoria independente sem findings materiais;
- documentação e commits rastreáveis.

## 15. Riscos e mitigação

| Risco | Mitigação |
|---|---|
| Complexidade excessiva | monólito modular; contratos; sem novos serviços |
| Missão/scope trocados | snapshot assinado no checkpoint |
| Falso sucesso | verificação determinística; estados explícitos |
| Exfiltração | policy/scope/sandbox/egress; conteúdo não confiável sem autoridade |
| Modelo CPU lento/OOM | governor, estimativa, contexto limitado, fallback/degradar |
| Estado corrompido | checkpoint assinado, reconciliação, eventos |
| Testes contaminados | separar unit/integração/live; ambiente hermético |

## 16. Migração incremental

1. **Fase 1 (esta):** contratos/documentação + binding de missão à task + testes.
2. **Fase 2:** snapshot de controlo/observabilidade unificado e sessão de teardown
   verificável (sem operações destrutivas não autorizadas).
3. **Fase 3:** hardening do execution plane que ainda não tenha evidência (openat2
   fallback, write-back adversarial, cgroups/Landlock conforme disponibilidade).
4. **Fase 4:** gateway de modelos explícito, capability registry e métricas de inferência.
5. **Fase 5:** knowledge plane — proveniência/obsolescência e recuperação segura.
6. **Fase 6:** agentic avançado — avaliação de especialistas, delegação e replanning.
7. **Fase 7:** interface, benchmarks L0–L4 e auditoria final.

Cada fase tem commit, testes, evidência e gate próprio. Nenhuma fase integra a main.

## 17. Compatibilidade e rollback

- Aditivo: tasks/direct calls sem `mission_bound` mantêm o comportamento anterior.
- `AI_MISSIONS=0` continua a ser o kill-switch de missão.
- O snapshot é JSON no checkpoint; não altera o schema de tasks antigas.
- Rollback por commit/branch; nunca reset destrutivo.
- P1-C `p1-c/phase2-f12` permanece imutável.

## 18. Decisões (ADRs)

- `docs/adr/0001-mission-snapshot-binding.md`
- `docs/adr/0002-modular-monolith-and-model-gateway.md`

## 19. Estado de maturidade

Ver `docs/architecture/LUNA-2.0-MATURITY.md` para a classificação por subsistema. A
arquitetura alvo não está concluída; esta especificação define os gates para continuar.

## 20. Próximo passo

**Fase 2 implementada parcialmente:** `agent/control.py` + `ai control status|tasks`
expõem um snapshot read-only de task, missão ligada, budget, validação, passos e erros
redigidos. O snapshot não inclui assinaturas, chave HMAC, prompts ou respostas e não
tem autoridade.

Próximo: snapshot agregado de saúde/recursos e teardown verificável, seguido de
benchmarks L0–L4 (ver `benchmarks/autonomy/LEVELS.md`).

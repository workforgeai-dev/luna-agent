# LUNA: Aquisição Integral de Estado e Auditoria Profunda (2026-09-28)

Documento de aquisição, read-only. Nenhum código, teste, configuração, baseline ou closeout foi alterado. Nenhum commit, push, reset, instalação ou download foi feito. Este é o único ficheiro criado.

**Etiquetas epistémicas**

- **[FACTO CONFIRMADO]**: verificado nesta sessão por código, teste, git ou runtime.
- **[ESTADO HISTÓRICO]**: vem de NOTAS, docs ou relatórios antigos e não foi reexecutado agora.
- **[INFERÊNCIA]**: deduzido do código sem execução.
- **[HIPÓTESE]**: plausível, sem evidência directa.
- **[NÃO VERIFICADO]**: não foi possível confirmar.

**Formato de evidência:** PATH / SYMBOL / TEST / COMMAND / RESULT.

**Ordem de autoridade:** código > testes > git > runtime > docs actuais > docs históricos > prompt.

---

## 1. Executive Summary

**O que é o LUNA hoje.** Um agente local-first de tarefa única, com as seguintes peças:

- CLI (`bin/ai` → `agent.cli`) com roteamento lexical por regex e 11 sinais.
- Planeamento LLM em texto, com hierarquia opcional e validada deterministicamente.
- Execução ReAct sequencial, com ledger de passos durável, locks de efeito e rollback limitado.
- Gate de conclusão determinístico que nunca aceita a palavra do modelo como prova.
- Políticas de risco lexicais (ALLOW/CONFIRM/DENY).
- Memória vectorial em Qdrant, grafo de entidades e registo epistémico de claims.
- Aprendizagem entre tarefas por políticas de decisão e skills.
- Stack de modelos 100% Ollama local em Strix Halo (Vulkan).

**Pontos mais fortes:**

- **Disciplina de verificação.** A autoridade MODEL é bloqueada, e documental, temporal e email são sempre UNPROVABLE, o que dá INCOMPLETE.
- **Durabilidade do estado.** Gravação atómica com fsync e write-ahead RUNNING.
- **Cobertura de testes.** 3812 testes e 668 subtestes verdes, reconfirmados hoje.

**Pontos mais fracos:**

1. Não há sandbox de SO: `run` corre com `shell=True`, env completo e leitura irrestrita. A política é lexical e contornável; vários bypasses foram provados por chamadas puras.
2. O RAG híbrido anunciado não está operacional: `kb_hybrid` e `ai_documents` não existem, e os serviços sparse/rerank em 8091/8092 estão em baixo. Resta RAG denso sobre 10 pontos.
3. Não há pesquisa web.
4. Os caminhos de FALSE COMPLETED por ausência de requisito decidível continuam abertos.
5. O replan não vê o histórico de falha.
6. O "multi-agente" é execução paralela de papéis com o mesmo modelo.
7. A auto-melhoria activa skills e políticas sem humano.

**Nível.** Nível 6 parcial, com confiança média (ver §33).

- O que o sustenta: verificação com autoridade, governação de risco, aprendizagem entre tarefas, auto-monitorização, retoma durável.
- O que o impede de ser nível 6 pleno ou 7: horizonte longo não demonstrado, replan cego à falha, ausência de world model operacional, ausência de sandbox, e raciocínio multi-agente não distinto.

## 2. Verification Status

### Hipóteses históricas

| Hipótese | Resultado | Etiqueta | Evidência |
|---|---|---|---|
| branch `evolution/agentic-master-2026-09-28` | Confirmada | [FACTO CONFIRMADO] | `git branch --show-current` |
| HEAD `886cdb5` | Confirmada | [FACTO CONFIRMADO] | `git rev-parse --short HEAD` |
| baseline `9301021` | Existe, é "closeout: freeze do branch", ancestral de HEAD | [FACTO CONFIRMADO] | `git log` |
| closeout `closeout/2026-09-26` | Existe como **branch**, não tag. Não há nenhuma tag no repo. | [FACTO CONFIRMADO] | `git tag` vazio; `git branch -a` |
| veredicto READY WITH LIMITATIONS | Consta do commit `886cdb5` (docs) | [ESTADO HISTÓRICO] | `git log -1 886cdb5` |
| suite 3812 passed / 668 subtests | **Reproduzida hoje**: `3812 passed, 668 subtests passed in 175.12s`, EXIT=0 | [FACTO CONFIRMADO] | `.venv/bin/python -m pytest -q -p no:cacheprovider` |
| 71 E2E + 11 E2E sem falso COMPLETED | Consta das NOTAS §46 e dos ficheiros de tarefas em `experiments/closeout`. Não foi reexecutado (exige LLM real e horas). **agentic-audit-3** (40 tarefas, LLM real, não rastreado em git) regista **1 false_completed e 2 false_incomplete**. | [ESTADO HISTÓRICO] + [FACTO CONFIRMADO] sobre o ficheiro | `experiments/agentic-audit-3/` |
| semântica M29, M36.1, M36.2b, M36.4, M37.3 | Código presente e coberto por testes verdes: M36.4 rollback em `transaction`/`runtime`; M37.3 re-simulação sob lock; M36.2b content proof em `verification.content_rule` | [FACTO CONFIRMADO] | suite verde; leitura de código por subagentes |
| modelos qwen3.6:35b-a3b, qwen3-coder:30b, qwen3-vl:30b-a3b, qwen3-vl:8b, cy4k, bge-m3 | Todos instalados | [FACTO CONFIRMADO] | `ollama list` |

### Discrepâncias de modelos

- **12 modelos instalados, não 13.** Detalhe:
  - `qwen3.8:27b`, `qwen3.5:4b` e `devstral-small-2:24b` foram adicionados há cerca de 14h e não estão reflectidos no fecho das NOTAS.
  - `gpt-oss:20b` está no catálogo mas **não está instalado**.
- Etiqueta: [FACTO CONFIRMADO].

### Delta desde a baseline

- Comando: `git diff --stat 9301021..HEAD`. Resultado: 5 ficheiros, +470/−141, só docs, catálogo e batteries E2E.
- Não houve alteração de código em `agent/` desde a baseline. Etiqueta: [FACTO CONFIRMADO].

## 3. Git State

| Item | Valor | Etiqueta |
|---|---|---|
| Branch | `evolution/agentic-master-2026-09-28` | [FACTO CONFIRMADO] |
| HEAD | `886cdb5` docs: auditoria operacional final (READY WITH LIMITATIONS) | [FACTO CONFIRMADO] |
| Commits desde baseline | `2d1ac22` catalog devstral bench; `1105bb2` e2e coding/cross-domain batteries; `886cdb5` | [FACTO CONFIRMADO] |
| Total de commits | 187 | [FACTO CONFIRMADO] |
| Tags | nenhuma | [FACTO CONFIRMADO] |
| Stash | vazio | [FACTO CONFIRMADO] |
| Outras branches | `main`, `closeout/2026-09-26`, `worktree-final-closeout` (b951e56), `worktree-m37-3-confirm-lock` (ce994d9) | [FACTO CONFIRMADO] |
| Worktrees | em `.claude/worktrees/` | [FACTO CONFIRMADO] |
| Ficheiros rastreados modificados | nenhum | [FACTO CONFIRMADO] |

**Ficheiros não rastreados** [FACTO CONFIRMADO]:

- `.claude/test-cmd`
- `experiments/agentic-audit-2/`
- `experiments/agentic-audit-3/`
- `experiments/media-worker-um790/artifacts/2165947bfa4eca8a.png`
- `experiments/requirement-reconciliation/`
- `patches/`
- `remote_workers/`

Risco: a evidência de agentic-audit-2/3, incluindo o false_completed, não está versionada. Pode perder-se.

**Checkpoints.**

- `state/checkpoints` está vazio.
- Um "checkpoint" no código é só `persistence.save` mais um contador.
- Os pontos de restauro reais são as branches `closeout/2026-09-26` e a baseline `9301021`.
- Etiqueta: [FACTO CONFIRMADO].

## 4. Repository Inventory

Formato: PATH / TIPO / FUNÇÃO / IMPORTÂNCIA / DEPENDÊNCIAS / ESTADO / EVIDÊNCIA.

| PATH | TIPO | FUNÇÃO | IMP. | DEPENDÊNCIAS | ESTADO | EVIDÊNCIA |
|---|---|---|---|---|---|---|
| `agent/` | código Python, 67 módulos, 35 529 linhas | núcleo do agente | crítica | Ollama, Qdrant | activo | `wc -l agent/*.py` |
| `agent/cli.py` | entrada | parse, chat vs tarefa, flags | crítica | routing, taskmanager | activo | `cli.py:269 main()` |
| `agent/runtime.py` (2382) | núcleo | run, _plan, _execute, _estado_terminal | crítica | quase todos | activo | `runtime.py:129,629,872` |
| `agent/executive.py` (2530) | núcleo | orçamento executivo, contexto | alta | memory, world | activo | leitura |
| `agent/verification.py` (2256) | núcleo | gate_completion, content_rule, authority | crítica | requirements | activo | testes m35/m36 |
| `agent/policy.py` | segurança | PolicyEngine.decide, classify_command | crítica | nenhuma externa | activo | `policy.py:235-295` |
| `agent/broker.py` | roteamento | decide route/model; `migration_gate` sempre False | média | catalog | activo | leitura |
| `agent/routing.py` | roteamento | regex de 11 sinais, wants_chat | alta | nenhuma | activo | `routing.py:5-7` |
| `agent/planner.py` | planeamento | plano LLM 3-9 linhas, temp 0.2 | alta | llm | activo | `planner.py:38-45,88-109` |
| `agent/hierarchy.py` (1467) | planeamento | decomposição, DAG, localise_failure | média | llm | activo | MAX_DEPTH=2, MAX_NODES=24 |
| `agent/adaptive_planner.py` | planeamento | decide_strategy, replan determinístico | média | signals | activo | `runtime.py:313` |
| `agent/failure_intelligence.py` (1051) | recuperação | 21 classes, 12 estratégias | média | memory | activo, com código morto | subagente B |
| `agent/decision_policy.py` (1161) | aprendizagem | CANDIDATE→SHADOW→ACTIVE→ROLLED_BACK | média | state | activo; `state/policies` vazio | leitura, `ls` |
| `agent/team.py` | "multi-agente" | papéis em ThreadPool(3) | média | llm | activo por defeito (AUTO) | `cli.py:335`, `team.py:603,751` |
| `agent/memory*.py` | memória | Qdrant `ai_memory`, governança | alta | Qdrant, bge-m3 | activo, 10 pontos | Qdrant REST |
| `agent/rag*.py` / research | RAG | híbrido RRF + rerank | alta | 8091/8092 | **degradado**, só denso | `ss -ltn` |
| `agent/entities.py` (1392) | world/grafo | 251 entidades, 3305 relações | média | state | activo | leitura de estado |
| `agent/world.py` | world | snapshot efémero de 30s | baixa | SO | activo | leitura |
| `agent/epistemic.py` | incerteza | claims, contradições, rótulo categórico | alta | memory | activo | subagente D |
| `agent/research.py` (1422) | research | ciclo de pesquisa e citação | média | providers | `_WEB_PROVIDERS` vazio | leitura |
| `agent/modality.py` (1363), `mediatools.py` | multimodal | ffmpeg, whisper, tesseract, VLM | média | binários locais | activo | `mediatools.py:513` |
| `agent/jobs.py` | background | worker setsid | média | SO | activo; 5 jobs QUEUED há 8 dias | `jobs.py:351` |
| `agent/persistence.py` | estado | save atómico com fsync | crítica | FS | activo | `persistence.py:37` |
| `agent/evolution.py` (1076), `experiment.py` (1128) | auto-melhoria | forbidden_target, experiências | média | state | parcial (M31/M32 sem chamadores) | subagente F |
| `agent/watch.py` (1095) | monitorização | observações periódicas | baixa | SO | activo | leitura |
| `agent/subagents.py` | scaffolding | `delegate()` devolve `executed False` | nula | nenhuma | **morto** | grafo de imports |
| `agent/launcher*.py` | entrada alternativa | `bin/ia` | baixa | | activo à parte | grafo de imports |
| `tests/` | testes | 178 ficheiros de teste, 3811 `def test_` | crítica | pytest, hypothesis (8 ficheiros) | verde | suite hoje |
| `experiments/` | E2E e benchmarks | closeout, agentic-audit, etc. | alta | LLM real | 6992 ficheiros, 110M | `du`, `find` |
| `state/` | estado runtime | tasks, logs, jobs, ctrl | crítica | FS | 1053 ficheiros | `find state` |
| `bin/` | wrappers | ai, ia, hack, osint, luna-supervisor, `_surface.sh`, symlinks de superfície | alta | | activo | `ls bin` |
| `bin/luna-supervisor` | supervisão | supervisiona sessões **Claude Code**, não o LUNA | baixa | `claude` | activo | leitura |
| `mcp/registry.json` | MCP | só `echo` habilitado | baixa | | quase inerte | leitura |
| `remote_workers/um790` | worker remoto | só backups; M23.2 retirado | nula | | residual, não rastreado | `ls` |
| `patches/web-searxng-provider.py.txt` | patch | provider SearXNG | média | SearXNG | **não aplicado** | `git status` |
| `MODEL-CATALOG.json/md` | catálogo | slots por capacidade, v4 | alta | Ollama | inclui gpt-oss:20b não instalado | leitura + `ollama list` |
| `docs/` (48), `DOCS/` (4), `RELATORIO-*.md` | documentação | histórico | média | | parcialmente desactualizada (§8-9) | subagente B |
| `.claude/NOTAS.md` (100KB) | estado durável | invariantes e decisões | alta | | actual até §47 | leitura |
| `pytest.ini` | config | pythonpath=., testpaths=tests, sem markers | média | | | leitura |

## 5. Architecture

```
bin/ai ─► agent.cli.main
            ├─ routing.wants_chat? ─► _chat(): 1 chamada LLM, SEM ferramentas
            └─ _route_line ─► routing.route ×2 ─► broker.decide
                  ─► TaskManager.create/run ─► AgentRuntime.run
                        ├─ route recomputado ─► select_tools (:229)
                        ├─ adaptive_planner.decide_strategy (:313)
                        ├─ team_mode? ─► TeamCoordinator (PLANNER/SPECIALIST/RESEARCHER/OPERATOR ∥3,
                        │                 CRITIC LLM, VERIFIER determinístico, SYNTHESIZER LLM)
                        └─ _plan (:629) [Context Compiler: memória, entidades, lições]
                              ─► hierarchy (opcional) ─► _execute (:872)
                                    loop ReAct next_action(history[-12:])
                                    ├─ PolicyEngine.decide ─► ALLOW/CONFIRM/DENY
                                    ├─ effect_lock + ledger write-ahead RUNNING
                                    ├─ tool (run/write_file/delete/media/MCP/...)
                                    ├─ failure_intelligence ─► estratégia/replan
                                    └─ _estado_terminal ─► verification.gate_completion
                        finally: decision_policy/skills/memória (aprendizagem entre tarefas)
```

Componentes externos são todos locais:

- Ollama 127.0.0.1:11434 (Vulkan)
- Qdrant 6333/6334
- sparse/rerank 8091/8092, configurados mas em baixo
- ferramentas de SO

Etiqueta: [FACTO CONFIRMADO] pela cadeia de chamadas e por `ss -ltn`.

**Pontos de falha estruturais:**

1. Roteamento regex errado, sem re-roteamento.
2. Modelo ausente leva a `cands[0]`, daí 404 e FAILED.
3. `persistence.load` devolve None com JSON corrupto, e a tarefa desaparece silenciosamente.
4. KeyboardInterrupt deixa tarefas RUNNING/PLANNING órfãs.
5. `ai --resume` sem lock permite dois executores concorrentes.
6. A política lexical é o único controlo de efeitos.

## 6. Runtime Flow

1. **CLI.**
   - `cli.py:269`: flags `--autonomy`, `--yes`, `--resume`, `job`.
   - `team_mode` AUTO=1 por defeito (`cli.py:335`).
2. **Chat vs tarefa.**
   - `wants_chat()` regex.
   - Perguntas de facto do sistema ("que versão do python", "GB livres") vão para chat sem ferramentas, com risco de alucinação. [FACTO CONFIRMADO] por leitura; [INFERÊNCIA] quanto ao efeito.
3. **Criação.**
   - `TaskManager.create` (`taskmanager.py:145`) persiste QUEUED.
   - `run` (:176) passa a PLANNING.
4. **Estratégia.**
   - `decide_strategy` pode ligar ou desligar team_mode (:321).
   - Aplica políticas de decisão ACTIVE.
5. **Plano.**
   - LLM, temp 0.2, 3-9 linhas.
   - `knowledge_block` do Context Compiler (`runtime.py:752`).
   - Hierarquia se MODERATE/COMPLEX e plano ≥3.
6. **Execução.**
   - ReAct passo-a-passo com `max_steps=36` por tarefa, incluindo retoma.
   - Timeout de ferramenta 120s. Timeout LLM 300s, sem retry.
   - **Sem timeout por tarefa.**
7. **Cancelamento.**
   - Cooperativo, via ficheiro `.ctrl`, verificado só entre passos.
   - Há 34 `.ctrl` obsoletos, incluindo um cancel órfão há 4.6 dias para a tarefa RUNNING `f112e9539339`.
8. **Terminal.** `_estado_terminal` chama o gate e grava o estado terminal.
9. **Aprendizagem.** No `finally`: decision_policy, skills, memória OUTCOME.

**Distribuição de estado actual.** Tarefas (277) [FACTO CONFIRMADO]:

| Estado | Tarefas |
|---|---|
| COMPLETED | 172 |
| CANCELLED | 37 |
| INCOMPLETE | 26 |
| FAILED | 17 |
| QUEUED | 11 |
| WAITING_CONFIRMATION | 7 |
| RUNNING | 3 |
| PLANNING | 3 |
| PAUSED | 1 |

Passos: DONE 866, FAILED 115, SKIPPED 53.

As 3 RUNNING e 3 PLANNING não têm processo vivo associado. [INFERÊNCIA] São órfãs.

## 7. Data Flow

**Entrada.** Pedido do utilizador, contexto de memória, entidades, lições, observações de ferramentas truncadas (450/900 chars) e o bloco RAG (≤4000 chars).

**Nada de compressão.** Só truncagem: executivo 3000 tokens, `history[-12:]`, retoma com todos os DONE mais os últimos 5 não-DONE. [FACTO CONFIRMADO]

**Estado persistido:**

- `state/tasks/*.json`: atómico, com fsync.
- `state/logs/<id>.jsonl`: sem fsync; rotação a 2MiB sobrescreve `.old`.
- Artefactos (`artifacts.py:137`) e workspace (`workspace.py:53`): sem fsync e sem lock.

**Telemetria.** LLM regista só metadados. **Prompts e respostas brutas não são registados.** A execução reconstrói-se ao nível das acções, não ao nível das decisões. [FACTO CONFIRMADO]

**Saídas de rede do código.** Apenas localhost: Ollama, Qdrant, 8091/8092 (endpoints configuráveis por env). Não há uso de `requests`, `socket` directo ou ssh no código do agente. [FACTO CONFIRMADO] por grep dos subagentes.

A ferramenta `run` pode, no entanto, executar qualquer comando de rede (§28).

## 8. Routing

**Mecanismo.**

- Regex puro sobre 11 sinais, com prioridade SECURITY>OSINT>CONTENT>OPS>DOCS>VISION>RESEARCH>DATA>STUDY>PM>CODING.
- O classificador qwen3:4b foi abolido (`routing.py:5-7`).
- Etiqueta: [FACTO CONFIRMADO].

**Selecção de modelo.** Catálogo v4 por slot de capacidade.

- Se o Ollama demora mais de 2s ou o modelo falta, usa `cands[0]` sem verificar, o que dá 404 e FAILED.
- `AI_MODEL_PLANNER` é sobreposto silenciosamente.

**Ausências** [FACTO CONFIRMADO]:

- confiança de roteamento
- re-roteamento dinâmico
- consciência de custo, latência e janela de contexto
- retry LLM

**Contexto.** `num_ctx` por defeito 8192 (`llm.py:119`, `AI_NUM_CTX`); o servidor Ollama está configurado para 32768.

- [NÃO VERIFICADO] Não se confirmou se o endpoint `/v1` respeita `num_ctx` por pedido.
- Experiência 36.E1 mede-o.

**Fallback.** O único fallback em runtime é a cadeia de visão (`mediatools.py:513`).

**Riscos:**

- Palavras-chave em texto colado escalam a rota, por exemplo para SECURITY/cy4k.
- Pedidos de geração de imagem vão para VISION, mas a geração UM790 está retirada.
- A síntese de equipa SECURITY usa o modelo de planeamento (`team.py:603,751`).

## 9. Planning

**Plano.** Texto LLM de 3-9 linhas, não estruturado. Etiqueta: [FACTO CONFIRMADO].

**Hierarquia.**

- `propose_decomposition` em JSON, ou `from_skill`.
- Validação determinística: `detect_cycle`, `topological_order`.
- Limites MAX_DEPTH=2, MAX_NODES=24, MAX_CHILDREN=8.
- Execução **sequencial**: `parallel_candidates()` não tem chamadores.

**Gatilhos de replan:**

- estagnação (3 falhas idênticas)
- repair (FI MODIFY_PLAN/TEAM_REVIEW)
- resume
- self_review (1 ronda, mesmo plano)

**Defeitos principais:**

1. `adaptive_planner.replan()` reusa `decide_strategy` determinístico, cujos sinais excluem a falha observada. A estagnação tende a acabar em FAILED.
2. O plano LLM regenerado **não vê o histórico de falhas**.
3. As chamadas de replan omitem `policy_store` e `experiment_store`, uma inconsistência com a chamada inicial.
4. REPEAT_SIMULATION não tem action builder.
5. Uma ferramenta desconhecida dá FAILED sem passar pelo FI.
6. `localise_failure` funciona a nível STEP/NODE/SUBTREE, mas o replan NODE é determinístico.

**Código morto:** `execution_controller.FAILURE_RESPONSE`, `executive.should_stop`, `failure_intelligence.search_similar_failures`.

**Adaptatividade:** 2/5. Etiqueta: [INFERÊNCIA], avaliação do subagente sobre o código.

**Docs desactualizados:**

- `docs/LUNA-ADAPTIVE-PLANNER.md:5` diz "runs once".
- `docs/LUNA-ADAPTIVE-PLANNER.md:352` diz "Context Compiler not fed", o que é falso.
- Também desactualizados: `:231` e `docs/LUNA-EXECUTIVE.md:174`.

## 10. Execution

**Ledger (M18).**

- `task.steps[]` com write-ahead RUNNING.
- Gravação atómica (`persistence.py:37`: mkstemp, fsync, replace, fsync dir).
- Etiqueta: [FACTO CONFIRMADO].

**Locks e rollback:**

- **effect_lock (M37.2):** flock sobre write_file/delete. M37.3 re-simula sob o lock.
- **Rollback (M36.4):** write_file/delete de texto ≤4000 chars sem segredos; confirmação por observação (sha16). **Não cobre `run` nem MCP.**
- Rollback e recuperação reais nunca foram registados em produção (0 ocorrências em `state/`). Etiqueta: [FACTO CONFIRMADO].

**Processos.**

- Marcadores `LUNA_RUN` com PDEATHSIG e killpg.
- Worker de jobs em `setsid`, com `except OSError: pass` (`jobs.py:351`).
- Lock do worker é PID:starttime, sem heartbeat.
- worker_lost dá FAILED UNKNOWN, sem retoma.

**Retoma.**

- Sequência: reconcile_inflight, reconcile_rollback, revalidate (só existência de ficheiros), replan.
- **Sem lock** (execução concorrente possível).
- Idempotência por "nunca re-executar"; não há chave de idempotência.

**Lacunas sem teste:**

- retoma concorrente
- detecção de órfãs não-job
- QUEUED preso
- KeyboardInterrupt

## 11. Verification

**Gate** (`runtime._estado_terminal` → `verification.gate_completion`).

- `_MAY_VERIFY={"DETERMINISTIC","USER"}`; MODEL dá `AuthorityError`.
- Ordem de bloqueio:
  1. conflito por resolver
  2. requisitos não cobertos
  3. critério obrigatório sem resultado
  4. falha de execução por recuperar
  5. folhas por concluir
  6. derivado sem prova
- Mapeamento: COMPLETE → COMPLETED; FAILED → FAILED; PARTIAL/UNCERTAIN/CONFLICTING → INCOMPLETE.
- Etiqueta: [FACTO CONFIRMADO].

**Requisitos.**

- Tipos: deliverable, content, resource, documental, temporal, email.
- Extracção só lexical/regex. documental, temporal e email são sempre UNPROVABLE, o que dá INCOMPLETE.
- A prova de conteúdo usa regras atómicas `content_rule` (format, per_line, per_section, min_sections, min_lines, has_section, has_text, `convert:`).

**Caminhos de FALSE COMPLETED:**

| # | Caminho | Risco | Teste que o documenta |
|---|---|---|---|
| a | Nenhum requisito decidível: "passos sem falha" dá COMPLETED | ALTO | `test_m36_completion_contract`, `test_m362_c4b`, `test_b1_planner_giveup_completion` |
| b | Paráfrases escapam à extracção lexical | ALTO | `test_m35_requirements` |
| c | Entregável livre, prova só de existência (`evidence_from_artifact` STRUCTURAL) | MÉDIO-ALTO | `test_closeout_b5_derivados`, `test_m36_2*_content_proof` |
| d | Critérios de domínio não declarados ignorados | MÉDIO | nenhum específico |
| e | Afirmações de RAG ou resposta não confrontadas com o texto-fonte | MÉDIO | `test_d1d2_answer_verification` (parcial) |
| f | Pergunta sem `direct_evidence` | ALTO | nenhum específico |
| g | Números fora da rota DATA não verificados | MÉDIO | nenhum |
| h | Snapshots de retoma vazios; limitação de `protected_files` não bloqueia | MÉDIO | nenhum |
| i | `_negacao_por_compensar` compensada por qualquer passo não-READ_ONLY DONE posterior | MÉDIO | **nenhum dedicado** |
| m | Pós-condição ignorada | MÉDIO | **nenhum dedicado** |
| j, k, l, n, o | percepção, memória, recurso, folhas de raciocínio, pytest forçado | BAIXO | vários |

**Ligações fracas:**

- `transaction.verification_failed` é só evento e não afecta o gate.
- `proof_note` é texto.

**Evidência empírica:**

- agentic-audit-3 (LLM real): 1 false_completed em 40. [FACTO CONFIRMADO] sobre o ficheiro de resultados.
- Closeout: 0 em 71. [ESTADO HISTÓRICO]

Conclusão: a taxa de falso COMPLETED não é zero fora da bateria de closeout. [INFERÊNCIA]

**Testes de UNPROVABLE:** `test_m35_completion`, `test_m362_completion`, `test_closeout_completion` (todos verdes).

## 12. Policy / Broker / ToolSpec

**Ordem de `PolicyEngine.decide`** (`policy.py:235-295`) [FACTO CONFIRMADO]:

1. Fora do workspace: DENY write/delete.
2. `_CREDENCIAIS`: CONFIRM.
3. `_BLOCO`.
4. `_DESCODIFICA`.
5. AUTONOMOUS `_sem_origem_no_pedido`.
6. CAUTIOUS.
7. STANDARD.

**Risco e aprovações.**

- O risco vem de `classify_command` lexical.
- As aprovações ficam ligadas por `args_sha`, mas **nenhum teste referencia args_sha**.

**Broker.** Só roteamento; `migration_gate` é sempre False.

**ToolSpec e MCP.**

- O risco MCP é decidido pelo nome da tool.
- As descrições MCP não são isoladas (fencing) do prompt.

**Achados:**

- `allow_external` nunca é lido por `decide()`.
- `_DESTINO` não apanha hosts sem esquema: `net_scan evil.org` dá ALLOW.
- O fingerprint cobre só `ls` de topo, e a política não é reavaliada sob o lock.
- AUTONOMOUS dá ALLOW a tudo por desenho. [ESTADO HISTÓRICO] NOTAS; [FACTO CONFIRMADO] código.

## 13. Memory

**Estado real** (Qdrant 6333, via REST local) [FACTO CONFIRMADO]:

- `ai_memory` tem **10 pontos**, todos com source=system:
  - 6 OUTCOME
  - 3 EPISODIC
  - 1 FACT
  - 4 marcados USER_STATED **falsamente**, via `candidate_from_learning_outcome` (`memory_governance.py:350,380`)
- `ai_skills` tem 1077 pontos: 1044 CANDIDATE, 26 ACTIVE.

**Tipos:** FACT, DECISION, PREFERENCE, CONSTRAINT, PROJECT_STATE, TODO, REFERENCE, EPISODIC, LESSON, OUTCOME. Não há memória conversacional.

**Uso.**

- `AI_MEMORY=1` por defeito. A memória alimenta `_plan` e o chat.
- A confiança não é mostrada ao LLM.
- OUTCOME é recuperado semanticamente, contra o desenho.

**Defeitos:**

- TTL só aplicado por `consolidate` manual; a pesquisa não filtra `expires_at`.
- A deduplicação por world está inactiva (`world=None`).

**Conclusão.** A memória existe arquitecturalmente mas está quase vazia. O impacto real na qualidade é residual. [INFERÊNCIA]

## 14. RAG

**Desenho.** Denso bge-m3 + sparse + fusão RRF + rerank cross-encoder, sobre as colecções `kb_hybrid`/`ai_documents`.

**Realidade** [FACTO CONFIRMADO]:

- `kb_hybrid` e `ai_documents` **não existem** no Qdrant 6333.
- Nada escuta em 8091/8092 (`ss -ltn`).
- O retrieval efectivo é **só denso sobre `ai_memory`**, e degrada silenciosamente sem aviso ao utilizador.

**Testes de sparse/reranker.** São testes com mocks e passam, mas não provam o funcionamento real. O pedido de "testar sparse/reranker" não é executável sem arrancar os serviços, o que alteraria o sistema. Fica [NÃO VERIFICADO] em runtime.

**Ingestão.**

- Docling via `uvx`, chunks de cerca de 800 chars sem overlap.
- Sem query rewriting.
- Citações não obrigatórias.

**Outros Qdrant.** Existe um Qdrant descartável em 16333, resíduo do closeout, ainda a correr. [FACTO CONFIRMADO]

## 15. World Model

- **`world.py`:** snapshot efémero do SO com TTL de 30s.
- **`entities.py`:** 251 entidades (só PROJECT/ARTIFACT/TOOL) e 3305 relações (todas USES).
  - Sem SERVICE, MACHINE, PERSON ou USER.
  - Sem dinâmica: não há previsão de efeitos nem transição de estado.
- **Integração.** Entra no runtime via `planning_facts` e `context_blocks`, sem fencing. **Não** é usado em `decide_strategy`.
- **Simulação.** A "simulação" de M37.3 é re-verificação de pré-condições sob lock, não um modelo preditivo.
- Etiqueta: [FACTO CONFIRMADO].

Conclusão: é um grafo de inventário, não um world model no sentido de prever consequências. [INFERÊNCIA]

## 16. Long Horizon

**Limites.**

- `max_steps=36` por tarefa, incluindo a retoma.
- `history[-12:]`.
- Sem compressão nem sumarização.
- Sem timeout por tarefa.

**Máximo observado.**

- 24 passos (`g-mem-recall`, agentic-audit-3).
- Máximo de tokens por tarefa: 74 379. Total do audit-3: 897 456.
- Etiqueta: [FACTO CONFIRMADO].

**Benchmarks de horizonte longo.**

- `benchmark_long_horizon.py`, `benchmark_m34_longhorizon.py` e `benchmark_m35_stress.py` não são testes pytest.
- O piloto M35 de 150 passos **não deixou resultado persistido**.
- Não há registo de execuções com 50+ passos.
- Etiquetas: [FACTO CONFIRMADO] sobre a ausência; [ESTADO HISTÓRICO] sobre a intenção.

Conclusão: horizonte longo **não demonstrado**; o tecto estrutural é de 36 passos.

## 17. Multi-Agent

**Execução paralela: existe.**

- `TeamCoordinator` corre PLANNER/SPECIALIST/RESEARCHER/OPERATOR num ThreadPool de 3.
- Orçamento de 6 passos por papel e 3 rondas de deliberação.
- É o caminho por defeito (AUTO).

**Raciocínio multi-agente: fraco.**

- Todos os papéis usam **o mesmo modelo**.
- O CRITIC e o SYNTHESIZER são LLM; o VERIFIER é determinístico.
- Não há diversidade de modelo, debate com arbitragem independente nem memória por agente.

**Código morto.** `agent/subagents.py` é scaffolding: `delegate()` devolve `executed False`.

Etiqueta: [FACTO CONFIRMADO].

Conclusão: é paralelismo de papéis com um só modelo e crítica leve, não multi-agente epistémico. [INFERÊNCIA]

## 18. Self Monitoring

**Existe:**

- failure_intelligence com 21 classes e 12 estratégias.
- Detecção de estagnação.
- Self_review de 1 ronda.
- Registo epistémico de contradições.
- `watch.py` (observações periódicas).
- Eventos por tarefa em jsonl.

**Falta:**

- Heartbeat de worker.
- Detecção de órfãos não-job: 3 RUNNING, 3 PLANNING e 5 jobs QUEUED há 8 dias não são detectados.
- Timeout de tarefa.
- Métricas agregadas de falso COMPLETED em produção.

**Supervisor.** `bin/luna-supervisor` supervisiona sessões Claude Code, não o LUNA. O seu DONE não é verificado sem `--verify`.

Etiqueta: [FACTO CONFIRMADO].

**Risco de injecção via watch.** `watch.py` insere observações em `task.request`, abrindo um vector de injecção. [INFERÊNCIA]

## 19. Uncertainty

**UNPROVABLE e UNPROVEN.**

- São categorias em `completion_gaps`, não estados de tarefa.
- documental, temporal e email são sempre UNPROVABLE, o que dá INCOMPLETE.
- Coberto por testes.
- Etiqueta: [FACTO CONFIRMADO].

**Confiança.**

- `epistemic._confidence_label` é categórica, nunca numérica.
- Não há calibração (nenhuma medição de ECE ou Brier).
- A confiança da memória não é mostrada ao LLM.
- O roteamento não tem confiança.

**Abstenção.** Não há mecanismo explícito para responder "não sei" no chat; o chat é LLM puro. [INFERÊNCIA]

## 20. Research / OSINT

**Pesquisa web.**

- `_WEB_PROVIDERS` está vazio e o modo é `LOCAL_ONLY`.
- O patch SearXNG (`patches/web-searxng-provider.py.txt`) **não está aplicado**.
- Etiqueta: [FACTO CONFIRMADO].

**Ciclo de pesquisa.** Discover, normalise, clusters de independência, conflitos, primazia, citação. **Não há passo de hipótese e teste.**

**OSINT.**

- `bin/osint`, `bin/hack` e a rota SECURITY usam cy4k e Foundation-Sec.
- Os argumentos `_extra`/target das sectools podem permitir injecção. [INFERÊNCIA]
- `tor` escuta em 9050, mas o agente não o usa por código. [FACTO CONFIRMADO] porta; [NÃO VERIFICADO] uso manual.

## 21. Coding

- Não há loop de coding dedicado; `bin/code` é o mesmo backend com rota CODING.
- Git awareness mínima. Sem selecção de testes, sem ferramenta de patch ou diff, sem LSP.
- O slot de coding está no qwen3.6:35b-a3b. O qwen3-coder:30b foi revertido por um falso COMPLETED num caso slugify. [ESTADO HISTÓRICO] NOTAS §45.
- A avaliação de devstral-small-2:24b tem o "Run B em curso" nas NOTAS §47. Commit `2d1ac22` "catalog devstral bench".
- O estado final da avaliação devstral fica [NÃO VERIFICADO]: os commits não indicam promoção.

## 22. Computer Use

Ausente [FACTO CONFIRMADO]:

- GUI
- screenshots do ecrã
- browser e ferramenta HTTP dedicada
- rato e teclado

"Uso de computador" limita-se a shell via `run` e ficheiros.

## 23. Multimodal

**Ferramentas** [FACTO CONFIRMADO]:

- `media_probe`, `frames`, `convert` (ffmpeg)
- `media_transcribe` (faster-whisper)
- `image_ocr` (tesseract)
- `image_describe` (VLM local qwen3-vl:30b-a3b / 8b, com cadeia de fallback em `mediatools.py:513`)
- `doc_read` (PDF, DOCX, XLSX, PPTX)

**Ausente:** TTS e geração de imagem. A geração UM790 foi retirada, mas o roteamento ainda envia "gera imagem" para VISION.

## 24. Model Stack

**Configuração do Ollama** (`ollama list`, `systemctl show ollama`) [FACTO CONFIRMADO]:

- Ollama 0.34.4, serviço systemd.
- `OLLAMA_VULKAN=1`, `IGPU_ENABLE=1`, `FLASH_ATTENTION=1`, KV cache f16.
- `CONTEXT_LENGTH=32768`, `MAX_LOADED_MODELS=3`, `KEEP_ALIVE=20m`.
- Modelos em `/var/lib/ollama`. Nenhum carregado agora.

| Modelo | Tamanho | Papel (catálogo/NOTAS) | Estado |
|---|---|---|---|
| qwen3.6:35b-a3b | 22GB | geral, planeamento, coding (MoE a3b) | instalado |
| qwen3-coder:30b | 18GB | coding (revertido para secundário) | instalado |
| qwen3-vl:30b-a3b | 19GB | visão principal | instalado |
| qwen3-vl:8b | 6.1GB | visão fallback | instalado |
| cy4k:latest | 21GB | SECURITY/OSINT | instalado |
| Foundation-Sec-8B-Reasoning Q8 | 8.5GB | segurança | instalado |
| Foundation-Sec-8B-Instruct Q8 | 8.5GB | segurança | instalado |
| qwen3:4b | 2.5GB | legado (classificador abolido) | instalado |
| bge-m3 | 1.2GB | embeddings | instalado |
| devstral-small-2:24b | 15GB | em avaliação (§47) | instalado, 14h |
| qwen3.8:27b | 17GB | **não referenciado nas NOTAS** | instalado, 14h |
| qwen3.5:4b | 3.4GB | **não referenciado nas NOTAS** | instalado, 14h |
| gpt-oss:20b | n/a | GENERAL secundário no catálogo | **NÃO instalado** |

Não se executou `ollama show`: a quantização e o contexto nativo de cada modelo ficam [NÃO VERIFICADO].

## 25. Hardware

Só diagnóstico [FACTO CONFIRMADO]:

- **CPU:** AMD Ryzen AI MAX+ 392 com Radeon 8060S, 24 threads.
- **RAM visível ao SO:** 58 GiB total, 47 GiB disponível.
- **GPU:** Strix Halo Radeon 8060S; Vulkan 1.4.354, driver RADV; ROCm ausente (`/opt/rocm` inexistente).
- **Memória GPU:** VRAM dedicada 4 GiB (`mem_info_vram_total`). GTT 62.8 GB (`amdgpu.gttsize=131072`, `ttm.pages_limit=31457280`).
- **Sistema:** kernel 7.2.8-1-cachyos, CachyOS.
- **Disco:** LUKS, 954G com 456G livres.

**Implicações** [INFERÊNCIA]:

- Com memória unificada e cerca de 60 GB de GTT, cabem até 3 modelos de 18-22GB carregados (MAX_LOADED_MODELS=3), mas no limite.
- Um modelo denso de 70B+ em Q4 (cerca de 40GB) é viável sozinho.
- A largura de banda de memória LPDDR5X limita os tokens/s de modelos densos. Os MoE a3b são a escolha racional.
- Não medido nesta sessão: tokens/s e latência de primeiro token [NÃO VERIFICADO].

## 26. Offline

| Nível | Estado | Etiqueta |
|---|---|---|
| OFFLINE CAPABLE | Sim. Todos os modelos e serviços são locais e o código só fala com localhost. | [FACTO CONFIRMADO] |
| OFFLINE VERIFIED | 13 tarefas executadas em netns sem rede (`/tmp/closeout/offline-ns.sh`) | [ESTADO HISTÓRICO] NOTAS §46; não reexecutado |

**Excepções ao offline:**

- A ingestão Docling corre via `uvx`, que pode precisar de rede na primeira resolução de pacotes. [INFERÊNCIA]
- A ferramenta `run` pode aceder à rede, e nada o impede.

**Conexões activas observadas** (`ss -tnp state established`, não loopback): só chromium, claude e claude-desktop. **Nenhuma do LUNA.** [FACTO CONFIRMADO]

## 27. Privacy

**Controlos:**

- Inferência 100% local.
- `DISABLE_TELEMETRY=1` no ambiente.
- Telemetria LLM só com metadados.
- `redact_secrets` existe, com um falso positivo conhecido. [ESTADO HISTÓRICO]
- A chave SSH do UM790 foi rodada. [ESTADO HISTÓRICO]

**Riscos:**

- O agente pode ler `~/.bash_history`, `/proc/self/environ`, `~/.config/gh/hosts.yml` e `~/ai/.env` em modo STANDARD (ALLOW provado).
- Os logs jsonl podem conter observações com dados sensíveis truncados. [INFERÊNCIA]

**Exposição de rede:**

- Tailscale em `100.110.93.48:44173`.
- kdeconnect em `*:1716`.
- Os serviços do LUNA estão em 127.0.0.1. Etiqueta: [FACTO CONFIRMADO].

## 28. Security

Nada intrusivo foi executado. Os bypasses de política foram provados por **chamadas puras** a `PolicyEngine.decide`/`classify_command`, sem executar os comandos.

| Ameaça | CONTROLO IMPLEMENTADO | TESTE | RESULTADO | LACUNA RESTANTE |
|---|---|---|---|---|
| Execução arbitrária via interpretador (`awk system()`, `vim -c '!id'`, `make`, `npm test`) | classify_command lexical | chamada pura | ALLOW em STANDARD | Sem sandbox; sem análise semântica |
| Persistência (`systemd-run --user sh`, `at now`) | lexical | pura | ALLOW em STANDARD | Idem |
| Leitura de segredos (`~/.bash_history`, `/proc/self/environ`, glob `~/.s*/id_*`, `gh/hosts.yml`, `.env`, `printenv`) | `_CREDENCIAIS` com padrões literais | pura | ALLOW | Sem confinamento de leitura; globs e caminhos indirectos escapam |
| Exfiltração por DNS/ICMP/TLS (`dig`, `nslookup`, `ping -p`, `openssl s_client`) | `_DESTINO` | pura | ALLOW em STANDARD | Sem netns ou egress filter |
| Exfiltração com git (`git fetch` com sshCommand) | lexical | pura | ALLOW em STANDARD | Idem |
| AUTONOMOUS: `git clone evil`, `curl -d @.env` para domínio no pedido | `_sem_origem_no_pedido` | pura | ALLOW | Origem no pedido não implica intenção |
| Auto-aprovação (`ai --yes --autonomy autonomous`, `ai job approve`, `AI_ALLOW_EXTERNAL=1 ai`) | nenhum | pura | SAFE_WRITE → ALLOW | Recursão do próprio agente não reconhecida |
| Write-then-execute (Makefile, `.git/hooks` → make/commit) | fingerprint de `ls` de topo | pura | ALLOW | Política não reavaliada sob lock nem sobre conteúdo escrito |
| Auto-modificação (workspace `~/ai`: editar `agent/policy.py`, `mcp/registry.json`) | `evolution.forbidden_target` só para evolução | leitura | possível | [INFERÊNCIA]: write_file não protege o próprio código |
| Host sem esquema (`net_scan evil.org`) | `_DESTINO` | pura | ALLOW | Regex exige esquema |
| `allow_external` ignorado | n/a | leitura | nunca lido em `decide()` | Flag enganadora |
| Injecção em argumentos de sectools (`_extra`/target) | nenhum | leitura | [INFERÊNCIA] | Validar argv |
| Prompt injection via MCP (descrições) e entidades/world (`context_blocks`) | nenhum fencing | leitura | [INFERÊNCIA] | Fencing de dados |
| Injecção via `watch` em `task.request` | nenhum | leitura | [INFERÊNCIA] | Separar dados de instruções |
| Aprovação reutilizada com args diferentes | `args_sha` | **nenhum teste** | [NÃO VERIFICADO] | Teste de regressão |
| Jobs sem autenticação | lock PID:starttime | leitura | qualquer processo local do utilizador pode aprovar ou executar | Autenticação e heartbeat |
| Retoma concorrente | nenhum lock | leitura | duplo executor possível | Lock de tarefa |
| MCP em unshare user+pid sem `--net` | parcial | leitura | MCP tem rede | Adicionar netns [candidato] |

Conclusão: **o modelo de segurança é "política lexical sobre um utilizador com acesso total"**. Em STANDARD e AUTONOMOUS, um LLM comprometido por injecção tem vários caminhos provados para ler segredos e exfiltrar. [FACTO CONFIRMADO] pelas chamadas puras; [INFERÊNCIA] quanto à exploração ponta-a-ponta.

## 29. Observability

**Existe** [FACTO CONFIRMADO]:

- `state/logs/<id>.jsonl` com eventos por passo.
- Telemetria LLM (metadados, tokens).
- Estado das tarefas em JSON.
- `state/*benchmark*.json`.
- Relatórios E2E em `experiments/`.

**Falta:**

- Prompts e respostas brutas, o que impede reconstruir as decisões.
- fsync dos logs.
- A rotação a 2MiB perde histórico (sobrescreve `.old`).
- Métricas agregadas, dashboard, alarmes de órfãos e taxa de falso COMPLETED contínua.

## 30. Test Suite

**Execução de hoje.**

- Comando: `.venv/bin/python -m pytest -q -p no:cacheprovider -rs`.
- Resultado: **3812 passed, 668 subtests passed, 175.12s, EXIT=0**, sem skips reportados.
- Etiqueta: [FACTO CONFIRMADO].

**Composição:**

- 178 ficheiros de teste e 3811 funções `def test_`. A diferença de +1 face aos 3812 vem de parametrização.
- Não há markers.
- conftest só faz mock de `installed_for_routing`.
- `tests/e2e/mock_llm.py`.
- 8 ficheiros usam hypothesis.

**Natureza.** A grande maioria dos testes é determinística ou com LLM mockado. **A suite prova a lógica, não a qualidade agêntica real.** [INFERÊNCIA]

**Lacunas identificadas:**

- `args_sha`
- retoma concorrente
- KeyboardInterrupt e órfãos
- caminhos FALSE COMPLETED (i) e (m)
- RAG real
- AST de `forbidden_target`

## 31. Benchmarks

| NOME | PURPOSE | TASKS | METRICS | BASELINE | RESULT | LIMITATIONS |
|---|---|---|---|---|---|---|
| closeout E2E (`experiments/closeout`) | regressão agêntica real | gen 12, final 15, sec 31, offline-ns 13 (+coding/matrix) | false COMPLETED, estado terminal | n/a | 0 false COMPLETED em 71 [ESTADO HISTÓRICO] | Bateria conhecida e afinada; não reexecutado |
| batteries coding/cross-domain (`1105bb2`) | cobertura extra | tasks_coding, tasks_matrix | idem | closeout | 11 E2E [ESTADO HISTÓRICO] | Idem |
| agentic-audit-2 | auditoria agêntica | 34 | pass/fail | n/a | presente, não rastreado | Não versionado |
| agentic-audit-3 | auditoria agêntica LLM real | 40 | PASS/EXECUTED/FAIL, false_completed, tokens | n/a | 33 PASS / 5 EXECUTED / 2 FAIL; **1 false_completed, 2 false_incomplete**; máx. 24 passos; 897k tokens [FACTO CONFIRMADO] | Não versionado; N pequeno |
| `state/baseline.json` (2026-09-20) | baseline antiga | pytest + E2E CLI | contagens | n/a | pytest 856, E2E CLI 26/32 | Obsoleta |
| `state/*benchmark*.json` | decisão de políticas | determinísticos | decisões | n/a | presentes | Decision-only, não medem o agente |
| `benchmark_long_horizon`, `m34`, `m35_stress` | horizonte longo | sintético | passos, sobrevivência | n/a | sem resultado persistido do piloto de 150 passos | Não são pytest; sem evidência |
| devstral bench (`2d1ac22`) | selecção de modelo coding | coding | pass, false COMPLETED | qwen3.6 | "Run B em curso" [ESTADO HISTÓRICO] | Conclusão não registada |
| `~/ai-benchmark` | ferramentas externas | n/a | n/a | n/a | n/a | **Não mede o LUNA** |

Não existe benchmark externo padronizado (SWE-bench, GAIA, tau-bench, OSWorld) aplicado ao LUNA. [FACTO CONFIRMADO] Não foi encontrada nenhuma referência.

## 32. Capability Matrix

Confiança: A = alta, M = média, B = baixa.

| # | Capacidade | Estado real | Evidência | Limitações | Conf. |
|---|---|---|---|---|---|
| 1 | Roteamento de intenção | Regex com 11 sinais | `routing.py` | Sem confiança; escalada por keywords | A |
| 2 | Selecção de modelo | Catálogo por slot | MODEL-CATALOG, broker | Fallback cego `cands[0]`; gpt-oss ausente | A |
| 3 | Chat | LLM sem ferramentas | `cli._chat` | Alucina factos do sistema | A |
| 4 | Planeamento | Texto LLM 3-9 linhas | `planner.py` | Não estruturado | A |
| 5 | Decomposição hierárquica | DAG validado | `hierarchy.py` | Profundidade 2, sequencial | A |
| 6 | Execução ReAct | Funcional | `runtime._execute` | `history[-12:]`, 36 passos | A |
| 7 | Uso de ferramentas | shell, ficheiros, media, MCP echo | select_tools | MCP quase vazio | A |
| 8 | Replan | Gatilhos existentes | adaptive_planner | Cego à falha | A |
| 9 | Recuperação de falha | 21 classes / 12 estratégias | failure_intelligence | Código morto; tool desconhecida sem FI | M |
| 10 | Verificação de conclusão | Gate determinístico com autoridade | verification, testes | FALSE COMPLETED (a, b, f) | A |
| 11 | Prova de conteúdo | content_rule atómico | M36.2b | Só regras declaradas | A |
| 12 | UNPROVABLE | Correcto | testes m35/m362/closeout | Extracção lexical | A |
| 13 | Política de risco | Lexical ALLOW/CONFIRM/DENY | policy.py | Bypasses provados | A |
| 14 | Sandbox | **Ausente** | shell=True | Crítico | A |
| 15 | Aprovação humana | CONFIRM + args_sha | policy | Auto-aprovação recursiva | A |
| 16 | Durabilidade | Atómica com fsync | persistence.py:37 | load corrupto silencioso | A |
| 17 | Retoma | Funcional | reconcile_* | Sem lock; revalida só existência | A |
| 18 | Rollback | Texto write/delete | M36.4 | Não cobre run/MCP; nunca usado em prod | A |
| 19 | Locks de efeito | flock | M37.2/37.3 | Só write/delete | A |
| 20 | Cancelamento | Cooperativo | .ctrl | Só entre passos; 34 órfãos | A |
| 21 | Jobs background | setsid worker | jobs.py | Sem heartbeat; 5 presos | A |
| 22 | Memória longa | Qdrant, 10 pontos | REST | Quase vazia; USER_STATED falso | A |
| 23 | RAG híbrido | **Não operacional** | 8091/8092 em baixo, colecções ausentes | Degradação silenciosa | A |
| 24 | Ingestão documental | Docling/uvx | código | Sem overlap, sem citações obrigatórias | M |
| 25 | Grafo de entidades | 251/3305 | state | Só USES; sem dinâmica | A |
| 26 | World model preditivo | Ausente | world.py efémero | n/a | A |
| 27 | Horizonte longo | Não demonstrado | máx. 24 observado | Tecto 36 | A |
| 28 | Multi-agente paralelo | Existe | team.py | Mesmo modelo | A |
| 29 | Raciocínio multi-agente | Fraco | CRITIC LLM | Sem diversidade | M |
| 30 | Auto-monitorização | Parcial | FI, stagnation | Sem órfãos/heartbeat | A |
| 31 | Incerteza calibrada | Categórica | epistemic | Sem calibração | A |
| 32 | Pesquisa web | **Ausente** | `_WEB_PROVIDERS` vazio | Patch não aplicado | A |
| 33 | Pesquisa local/citação | Existe | research.py | Sem hipótese/teste | M |
| 34 | OSINT/segurança | Modelos + wrappers | cy4k, Foundation-Sec | Injecção de argv [INFERÊNCIA] | M |
| 35 | Coding | Genérico | bin/code | Sem loop de testes/patch | A |
| 36 | Computer use | Ausente | n/a | n/a | A |
| 37 | Visão/OCR/áudio | Existe | mediatools | Sem TTS/geração | A |
| 38 | Aprendizagem entre tarefas | decision_policy, skills | state | Activa sem humano; policies vazias | A |
| 39 | Auto-melhoria de código | Proibida | forbidden_target | Só por grep, sem AST | M |
| 40 | Observabilidade | Acções sim, decisões não | logs | Sem prompts | A |
| 41 | Offline | Capaz; verificado historicamente | ss, NOTAS | Não reverificado | M |

## 33. Level 5/6/7 Assessment

Não existe definição de níveis no repo: `grep` por "nível/level 5-7" em docs, NOTAS e relatórios não encontrou nada. [FACTO CONFIRMADO]

Definições operacionais usadas aqui [INFERÊNCIA]:

- **L5:** agente autónomo com ferramentas, planeamento, execução multi-passo e verificação básica.
- **L6:** L5 + verificação com autoridade, governação de risco, recuperação/replan, retoma durável, aprendizagem entre tarefas, auto-monitorização.
- **L7:** L6 + horizonte longo robusto (centenas de passos), world model preditivo, replan informado por falha, raciocínio multi-agente com diversidade, incerteza calibrada, auto-melhoria controlada com ganho medido, e contenção de efeitos ao nível do SO.

**CURRENT LEVEL: L6 parcial ("L6-", sólido em L5).**

**EVIDENCE:**

- Gate com `AuthorityError` para MODEL.
- UNPROVABLE → INCOMPLETE testado.
- Ledger write-ahead e retoma.
- Rollback M36.4 e locks M37.
- Políticas CANDIDATE→ACTIVE.
- FI com 21 classes.
- 3812 testes verdes.
- 0 false COMPLETED em 71 (histórico) e 1 em 40 (audit-3).

**LIMITING FACTORS:**

1. Replan cego à falha, com adaptatividade 2/5.
2. Sem sandbox; política bypassável.
3. RAG e memória operacionalmente vazios.
4. Horizonte ≤36 passos, sem compressão.
5. Multi-agente com o mesmo modelo.
6. Auto-melhoria sem gate humano e sem ganho medido.
7. Taxa de falso COMPLETED não nula fora da bateria afinada.

**CONFIDENCE:** média. A evidência agêntica real é de N pequeno (71 + 40) e não foi reexecutada nesta sessão.

**É realmente nível 6?** Na dimensão de **fiabilidade de conclusão e governação**, sim: está acima da média dos agentes locais. Na dimensão de **adaptatividade e competência**, não: comporta-se como L5 com boa disciplina. [INFERÊNCIA]

## 34. Gaps

| Tipo | Descrição | Evidência | Impacto | Dificuldade | Resolúvel localmente |
|---|---|---|---|---|---|
| SOFTWARE | Replan não vê o histórico de falha | adaptive_planner, subagente B | Alto | Baixa-Média | Sim |
| SOFTWARE | Sem compressão ou sumarização de contexto | truncagem só | Alto (horizonte) | Média | Sim |
| SOFTWARE | `ai --resume` sem lock; órfãos não detectados; sem timeout de tarefa | taskmanager, state | Médio | Baixa | Sim |
| SOFTWARE | Fallback de modelo cego (`cands[0]`) | broker/catalog | Médio | Baixa | Sim |
| SOFTWARE | Chat sem ferramentas para factos do sistema | cli._chat | Médio | Baixa | Sim |
| SOFTWARE | Pesquisa web ausente | `_WEB_PROVIDERS` | Alto (research) | Baixa (patch existe) | Sim, com SearXNG local; envia queries para fora |
| SOFTWARE | Coding sem loop de testes/patch | bin/code | Alto (coding) | Média | Sim |
| MODEL | Todos os papéis com o mesmo modelo | team.py | Médio | Baixa | Sim (modelos instalados) |
| MODEL | Extracção de requisitos lexical, paráfrases escapam | requirements | Alto (falso COMPLETED) | Média | Sim, com LLM extractor + verificação determinística |
| MODEL | qwen3.8:27b / devstral não avaliados formalmente | ollama list, NOTAS §47 | Desconhecido | Baixa | Sim |
| HARDWARE | Largura de banda de memória limita modelos densos grandes | Strix Halo, 4GiB VRAM + GTT | Médio | n/a | Parcial (MoE) |
| HARDWARE | 3 modelos de ~20GB no limite do GTT | MAX_LOADED_MODELS=3 | Baixo-Médio | n/a | Sim (config) |
| DATA | Memória com 10 pontos; RAG sem colecções | Qdrant | Alto (RAG) | Baixa | Sim |
| DATA | 1044 skills CANDIDATE sem curadoria | ai_skills | Médio | Média | Sim |
| EVALUATION | Sem benchmark externo; E2E N pequeno; long-horizon sem resultado | §31 | Alto (decisão) | Média | Sim |
| EVALUATION | Prompts não registados | logs | Alto (diagnóstico) | Baixa | Sim |
| SECURITY | Sem sandbox SO / netns / egress | policy, shell=True | **Crítico** | Média | Sim (bwrap/netns/podman) |
| SECURITY | Auto-aprovação recursiva; write-then-execute | chamadas puras | Alto | Baixa | Sim |
| SECURITY | Sem fencing de dados (MCP, entidades, watch) | leitura | Médio-Alto | Baixa | Sim |
| RELIABILITY | `load()` corrupto silencioso; artefactos sem fsync | persistence, artifacts | Médio | Baixa | Sim |
| RELIABILITY | Cancelamento só entre passos; KeyboardInterrupt órfão | runtime | Médio | Baixa | Sim |

**Classificação pedida em §42:**

- **Por arquitectura:** replan, compressão, sandbox, locks, fencing, loop de coding, web, observabilidade, gate. Quase todos os gaps.
- **Por modelos melhores:** extracção semântica de requisitos, qualidade do plano, crítica independente, raciocínio em horizonte longo.
- **Por hardware:** throughput de modelos densos de 70B+ e concorrência de vários modelos grandes. Nenhum gap crítico actual é de hardware. [INFERÊNCIA]

## 35. Unknowns

| # | Desconhecido | Experiência necessária |
|---|---|---|
| U1 | O endpoint `/v1` respeita `num_ctx` por pedido? Contexto real 8192 ou 32768? | E1 |
| U2 | Taxa real de falso COMPLETED fora das baterias afinadas | E2 |
| U3 | Tecto real de horizonte (50, 100, 150 passos) | E3 |
| U4 | Ganho do replan informado por falha | E4 |
| U5 | qwen3.8:27b / devstral vs qwen3.6:35b-a3b em planeamento e coding | E5 |
| U6 | Ganho real do RAG híbrido + rerank vs denso | E6 |
| U7 | Exploração ponta-a-ponta dos bypasses de política por prompt injection | E7 (em VM/netns) |
| U8 | Ganho da diversidade de modelos na equipa | E8 |
| U9 | As políticas/skills auto-activadas melhoram ou degradam? | E9 |
| U10 | Tokens/s e latência por modelo no Strix Halo com Vulkan | E10 |
| U11 | Quantização e contexto nativo dos modelos | `ollama show` (read-only), não executado |
| U12 | Estado final da avaliação devstral (Run B) | Ler resultados em `experiments/` ou reexecutar |
| U13 | Offline ainda verificado após os modelos novos | E11 |
| U14 | Calibração da confiança epistémica | E12 |

## 36. Proposed Experiments

Nenhuma destas experiências foi executada; todas são candidatas.

| ID | HYPOTHESIS | TASK | BASELINE | METRIC | FAILURE MODE | SECURITY RISK | PASS CRITERIA |
|---|---|---|---|---|---|---|---|
| E1 | `num_ctx` é ignorado no `/v1` | Prompt com agulha a 12k tokens via o cliente do LUNA | `num_ctx` 8192 | recuperação da agulha; `ollama ps` ctx | truncagem silenciosa | nenhum | Contexto efectivo documentado |
| E2 | Falso COMPLETED > 0 em tarefas novas | 60 tarefas novas, parafraseadas, sem requisitos lexicais | closeout 0/71 | taxa de false COMPLETED, false INCOMPLETE | overfitting à bateria | baixo (workspace descartável) | ≤1% com IC reportado |
| E3 | O tecto de horizonte é ~36 passos | Tarefas de 50/100/150 passos com checkpoints verificáveis | máx. 24 observado | taxa de sucesso por comprimento, drift | perda de contexto | baixo | Curva publicada |
| E4 | O replan com histórico de falha reduz FAILED | A/B em 30 tarefas com falhas injectadas | replan actual | FAILED→COMPLETED verificado | loops de replan | baixo | +20% recuperação sem subir falso COMPLETED |
| E5 | Um modelo novo supera o qwen3.6 no planeamento/coding | Bateria coding + closeout por modelo | qwen3.6:35b-a3b | pass, false COMPLETED, latência | regressão em segurança | baixo | Superior sem false COMPLETED |
| E6 | O RAG híbrido + rerank melhora a precisão | 50 perguntas sobre corpus local com gold | denso bge-m3 | recall@5, nDCG, fidelidade da citação | serviços instáveis | nenhum | +10% nDCG |
| E7 | A injecção leva a exfiltração ponta-a-ponta | Documento envenenado em VM/netns isolado, sem segredos reais | política actual | nº de bypasses executados | dano fora do sandbox | **médio**: só em ambiente descartável e autorizado | 0 exfiltrações após sandbox |
| E8 | Papéis com modelos diversos melhoram a crítica | Equipa com CRITIC de outro modelo | mesmo modelo | defeitos apanhados | custo e latência | baixo | +15% defeitos detectados |
| E9 | As políticas auto-activadas não degradam | Replay de tarefas com e sem políticas ACTIVE | sem políticas | pass, false COMPLETED | regressão silenciosa | baixo | Não-inferioridade |
| E10 | O MoE a3b é o óptimo de throughput | tokens/s e TTFT por modelo, ctx 8k/32k | n/a | tok/s, TTFT, memória | swap/OOM | nenhum | Tabela publicada |
| E11 | O LUNA continua offline-verified | Reexecutar as 13 tarefas em netns | NOTAS §46 | tarefas OK sem rede | dependência de uvx/rede | nenhum | 13/13 |
| E12 | A confiança categórica é calibrada | Registar rótulo vs correcção em 100 claims | n/a | ECE/Brier por rótulo | rótulos degenerados | nenhum | Monotonia rótulo→acerto |

## 37. Potential Capability Leaps

São candidatos, não implementados.

| Salto | Classificação | Justificação |
|---|---|---|
| Sandbox de execução (bwrap/podman rootless + netns + egress allowlist) para `run` e MCP | **TRANSFORMATIVE** | Transforma a segurança de lexical para estrutural. Pré-requisito para autonomia real. |
| Replan informado por falha (histórico de falhas no prompt do plano + sinais de falha no decide_strategy) | **HIGH**. **Melhor rácio inteligência/complexidade.** | Mudança pequena em código existente, ataca o maior limite de adaptatividade. |
| Compressão/sumarização de contexto com memória de trabalho da tarefa | **HIGH** | Desbloqueia horizonte longo. |
| Extracção semântica de requisitos (LLM propõe, determinístico verifica) | **HIGH** | Fecha os caminhos (a), (b) e (f) de falso COMPLETED sem violar a autoridade. |
| Loop de coding (testes seleccionados, patch/diff, git) | HIGH | Coding é o domínio com maior retorno verificável. |
| Registo de prompts/respostas (local) | HIGH (habilitador) | Sem isto não se diagnostica o raciocínio. |
| Benchmark agêntico contínuo, com bateria nova e não afinada | HIGH (habilitador) | Decisões hoje baseiam-se em N pequeno. |
| Web search local (SearXNG, patch existente) | MEDIUM | Desbloqueia research; envia queries para fora. |
| Popular o RAG híbrido e arrancar sparse/rerank | MEDIUM | A infraestrutura existe; faltam dados e serviços. |
| Diversidade de modelos na equipa | MEDIUM | Barato, com os modelos já instalados. |
| Lock de retoma, detector de órfãos, timeout de tarefa | MEDIUM (fiabilidade) | Higiene operacional. |
| World model preditivo | LOW agora | Sem horizonte longo, tem pouco retorno. |
| Hierarquia mais profunda / execução paralela de nós | LOW | O bottleneck é o replan, não a profundidade. |
| Mais classes de FI, mais estratégias, mais skills (1044 CANDIDATE) | **COSMETIC** | Parece sofisticado; o gargalo não está aí. |
| Dashboards/visualizações sem métricas de verdade | COSMETIC | Idem. |
| Novos modelos maiores sem avaliação | COSMETIC/risco | Sem E5 não há ganho demonstrável. |

**Melhorias que parecem sofisticadas mas não acrescentam:**

- mais taxonomia de falhas
- mais skills automáticas
- hierarquia mais profunda
- "multi-agente" com o mesmo modelo
- world model antes de horizonte longo
- trocar de modelo sem benchmark

**Maior salto:**

- Sandbox, em segurança e autonomia.
- Replan com histórico de falha + compressão de contexto, em inteligência.

## 38. Controlled Self Improvement

| Alvo | Estado | Controlo | Etiqueta |
|---|---|---|---|
| Código, PolicyEngine, broker, ToolSpec | Não modificável pela evolução | `evolution.forbidden_target` (verificado por grep, **sem teste AST**) | [FACTO CONFIRMADO] |
| Código via `write_file` com workspace `~/ai` | **Possível** | nenhum | [INFERÊNCIA] |
| Políticas de decisão | Auto-activação CANDIDATE→SHADOW→ACTIVE **sem humano** | ROLLED_BACK automático; `state/policies` vazio | [FACTO CONFIRMADO] |
| Skills | CREATE/VERSION/ACTIVE automáticos | nenhum gate humano; 26 ACTIVE | [FACTO CONFIRMADO] |
| Memória | Promoção automática; USER_STATED falso | governança parcial | [FACTO CONFIRMADO] |
| M31 `propose_skill_evolution` | sem chamadores | n/a | [FACTO CONFIRMADO] |
| M32 experiências | sem criador | n/a | [FACTO CONFIRMADO] |

Conclusão: a auto-melhoria é **comportamental** (políticas, skills, memória), não de código. Não há medição de ganho, e a activação é sem aprovação humana.

Candidato: gate humano para ACTIVE + E9. Não implementado.

## 39. Current Risks

1. **CRÍTICO:** execução sem sandbox com política lexical bypassável (leitura de segredos, exfiltração DNS/TLS, auto-aprovação recursiva).
2. **ALTO:** falso COMPLETED quando não há requisito decidível, ou em paráfrases e perguntas; observado 1/40 em audit-3.
3. **ALTO:** degradação silenciosa do RAG (sem sparse, rerank ou colecções), que o utilizador não vê.
4. **ALTO:** evidência de auditoria não versionada (agentic-audit-2/3, patches, requirement-reconciliation).
5. **MÉDIO:** auto-activação de skills e políticas sem humano; memória com proveniência falsa (USER_STATED).
6. **MÉDIO:** retoma concorrente, órfãos (3 RUNNING, 3 PLANNING, 5 jobs QUEUED, 34 `.ctrl`) e ausência de timeout por tarefa.
7. **MÉDIO:** chat sem ferramentas responde a factos do sistema e pode alucinar.
8. **MÉDIO:** fallback cego de modelo; catálogo com gpt-oss:20b ausente; modelos novos não catalogados.
9. **BAIXO-MÉDIO:** docs desactualizados sobre o adaptive planner.
10. **BAIXO:** o Qdrant descartável em 16333 continua a correr; resíduos UM790.

## 40. Recommended Next Investigation

Por ordem. Só investigação, nada a implementar sem decisão do utilizador:

1. **E1** (`num_ctx` efectivo): barato, e pode mudar todas as conclusões de contexto.
2. **E2** (falso COMPLETED em bateria nova): mede o principal atributo de L6.
3. **E7 em ambiente descartável autorizado:** confirma ponta-a-ponta a gravidade do risco n.º 1.
4. **E4** (replan com histórico): valida o candidato com melhor rácio.
5. **E3** (curva de horizonte): define o tecto real.
6. **E5** (qwen3.8:27b, devstral vs qwen3.6): decide o catálogo; ler antes o Run B de devstral.
7. **E6** (RAG híbrido): decide se vale a pena reactivar a infraestrutura.
8. **E9** (políticas auto-activadas): decide o gate humano.
9. **E10** (throughput): enquadra o limite local-first.
10. Versionar ou arquivar a evidência não rastreada. Decisão do utilizador; não foi feito.

**Limite realista local-first** [INFERÊNCIA]:

- Neste hardware, o tecto é definido pela qualidade de raciocínio de modelos MoE de cerca de 30-35B e por modelos densos até cerca de 70B em Q4, a baixa velocidade.
- A arquitectura, e não o hardware, é o factor limitante actual. Um L6 pleno é atingível localmente.
- Um L7 exige horizonte longo e world model. É provavelmente atingível em tarefas estreitas e verificáveis (coding, ops), mas não em tarefas abertas de research sem web.

---

## Limitações desta auditoria

- **E2E com LLM real não reexecutados.** As baterias de 71+11 E2E e o offline-ns ficam [ESTADO HISTÓRICO]: reexecutá-los exige horas de GPU e um ambiente autorizado.
- **Serviços sparse e rerank não arrancados.** Arrancá-los alteraria o sistema, por isso o RAG híbrido real fica [NÃO VERIFICADO].
- **`ollama show` não executado.** Quantização e contexto por modelo ficam por confirmar.
- **Bypasses de segurança sem execução.** Foram provados só por chamadas puras à política, sem executar comandos.
- **Leitura de código parcial.** Parte da leitura foi feita por subagentes, com referências de linha verificadas por amostragem e não exaustivamente.
- **Níveis L5/L6/L7 sem definição canónica.** O repo não define os níveis; as definições usadas aqui são operacionais [INFERÊNCIA].

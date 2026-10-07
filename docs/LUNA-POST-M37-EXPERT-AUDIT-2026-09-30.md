# LUNA — Auditoria Técnica Independente Pós-M37

**Data:** 2026-09-30
**Âmbito:** `/home/elromeu/ai`, branch `evolution/agentic-master-2026-09-28`
**Mandato:** auditoria adversarial, independente, exclusivamente **read-only**. Nenhum ficheiro de código ou configuração alterado, nenhum commit, nenhuma instalação, nenhuma milestone nova criada. Este documento é o único artefacto produzido.
**Ordem de verdade aplicada:** código > testes > Git > runtime > documentação > histórico. Onde documentação e código divergiram, venceu o código/runtime actual.
**Classificação de cada achado:** `[FACTO CONFIRMADO]` (lido no código ou observado no runtime agora), `[ESTADO HISTÓRICO]` (auto-relato do projecto ou milestone fechada, não re-verificado por execução), `[HIPÓTESE]` (inferência fundamentada, não provada).

Sem score numérico, por decisão de mandato. Sem optimismo: onde uma capacidade não está demonstrada, está marcada como não demonstrada; onde a arquitectura está parcialmente implementada, está indicado exactamente onde a implementação real termina.

---

## 1. Inventário e estado material

- `[FACTO CONFIRMADO]` `/home/elromeu/ai` **é** repositório git, branch `evolution/agentic-master-2026-09-28`. (Um sub-agente afirmou o contrário por o seu `cwd` ter sido reposto em `/home/elromeu`; corrigido por verificação directa. Os hashes de commit citados em `docs/LUNA-FINAL-CLOSEOUT.md` são, portanto, legítimos.)
- `[FACTO CONFIRMADO]` `agent/` ~36k linhas; 185 ficheiros de teste; ~3988 `def test_`.
- `[FACTO CONFIRMADO]` Suite executada nesta auditoria: **3990 passed, 734 subtests passed em 149.75s**, código de saída 0. É a única afirmação de "verde" verificada por execução; contagens citadas em `NOTAS.md` (ex.: "2797 passed") são `[ESTADO HISTÓRICO]`.
- `[FACTO CONFIRMADO]` **Exactamente 3 pontos de chamada a LLM** em todo o loop: `planner.py:99` (`make_plan`), `planner.py:145` (`propose_decomposition`), `planner.py:188` (`next_action`). Tudo o resto (routing, verificação, política, gates) é Python determinístico.
- `[FACTO CONFIRMADO]` 12 entrypoints, todos LIVE, nenhum vestigial: `ai`/`hack`/`osint` (→ `agent.cli` com `--cap` fixa), `research`/`code`/`content`/`data`/`docs`/`ops` (mesmo script físico `bin/_surface.sh`, capability por `basename "$0"`), `ia` (→ `agent.launcher_cli`, escolha interactiva de modelo), `luna-supervisor` (subsistema paralelo de 402 linhas que supervisiona sessões `claude` CLI **sem passar pelo backend LUNA**).

## 2. Ciclo agêntico completo

- `[FACTO CONFIRMADO]` Estado terminal decidido num **único sítio**: `runtime.py::_estado_terminal` (1935), chamado de `run()` (455). Não há outra atribuição de `TaskState.COMPLETED` em `agent/*.py`.
- `[FACTO CONFIRMADO]` Dois caminhos para COMPLETED:
  - **Caminho A** (`runtime.py:2012`): `gate_completion(task)` devolve `None` → COMPLETED **sem prova positiva**. Só três guardas podem retirar (`floor_incomplete`, `_negacao_por_compensar`, `_percepcao_por_compensar`). Comentário literal: "caminho pré-M29, intocado".
  - **Caminho B** (`runtime.py:2021`): `completion_state == "COMPLETE"`, que só sai de `_agregar_completion` quando **todos** os critérios relevantes estão `VERIFIED`.
- `[FACTO CONFIRMADO]` `_verify_criteria` (2071-2088) só corre com `task.context["executive"]` **e** `success_criteria` não vazios. Comentário literal: "uma task sem objectivo formal segue exactamente o caminho de sempre".

## 3. Autonomia real

- `[FACTO CONFIRMADO]` Aprendizagem viva no `finally` de `run()` (556-610): `outcome_learning.record_outcome` (persiste só COMPLETED/FAILED, exclui INCOMPLETE), `skill_governance.consider_skill_outcome`, `_decision_policy`, `_evolution`. Ajuste contextual bounded em `adaptive_planner`; bandit real (`experiment.assign/conclude`) atribuído e observado ao vivo; monitorização + rollback automático de evoluções já activas (`evolution.py:948-1001`).
- `[FACTO CONFIRMADO]` Mutação de skills por evolução é **manual-only por desenho**: `evolution.propose_skill_evolution/apply_evolution/activation_gate` não têm caller fora de `evolution.py` e do script `tests/m34_evolution_drive.py`; auto-documentado em `tests/m341_reachability.py` como `SCRIPT_ONLY_BY_DESIGN`.
- `[FACTO CONFIRMADO]` **Não existe revisão de plano proactiva** (Q5). Todos os triggers de `_replan` são reactivos: `resume`, `stagnation` (N falhas consecutivas com a mesma assinatura, não falta de progresso), `repair`, `self-review`. `plan_progress()` (`executive.py:2561`) calcula contagens brutas mas é **só observabilidade CLI** (`cli.py:122,128`), nunca realimentado no loop.

**Leitura:** a autonomia é real no eixo aprender-com-resultados e adaptar-estratégia dentro de limites; é **ausente** no eixo replanear proactivamente por orçamento/progresso. O sistema reage, não antecipa.

## 4. Modelos e routing

- `[FACTO CONFIRMADO]` Routing é regex pura, sem LLM (`routing.py:5-7` "classificador LLM abolido"): classifica *capability*, não modelo.
- `[FACTO CONFIRMADO]` `broker.model_for()` (87-95) é if/elif de 3 ramos por intent; escolha de modelo é **mapeamento estático**, não scoring.
- `[FACTO CONFIRMADO]` `resource_aware_placement()` (`broker.py:224-290`) é multi-factor genuíno (memória disponível/necessária, pin do operador, fallback dentro da capability) **mas em shadow mode**: resultado fica em `task.context["resource_placement"]` para telemetria; `runtime.py:209` usa o `Plan` original. Comentário próprio: "promovê-la a trocar o modelo activo é o passo seguinte natural".
- `[FACTO CONFIRMADO]` **Sem fallback em erro**: `llm.py:103-174` faz uma única tentativa HTTP; qualquer excepção levanta `LLMError`; `runtime.py` marca a task FAILED, não tenta outro modelo.
- `[FACTO CONFIRMADO]` Estritamente local. Zero referências a Anthropic/OpenAI como provedor ("OpenAI-compatible" é só o protocolo do Ollama).
- `[FACTO CONFIRMADO]` Modelos mortos/retirados: `qwen3.5:4b` (zero referências em código/catálogo); `qwen3.8:27b` e `devstral-small-2:24b` instalados mas `RETIRED` no catálogo.

## 5. Contexto e memória

- `[FACTO CONFIRMADO]` **Não há sumarização semântica** do histórico. Gestão de tamanho por: truncamento posicional (`_hist` 900 chars, 450 início + 450 fim no sucesso; últimos 900 na falha), janela deslizante (`_rebuild_history` mantém todos os DONE + últimos K=5 não-DONE, com placeholder de contagem para os omitidos), e drop de blocos inteiros por prioridade (`context_compiler`: HOT nunca cai, WARM curado por confiança, COLD/RAG cai primeiro; `compiled.dropped` regista tudo).
- `[FACTO CONFIRMADO]` `MemoryStore`: `supersede()` nunca apaga, `forget()` é o único hard-delete explícito, `invalidate()` marca sem apagar. Gate epistémico de promoção `_PROMOTABLE_EPISTEMIC_STATUS = {FACT, EVIDENCE_SUPPORTED}`, só ultrapassável com directiva `EXPLICIT_STORE`. Confiança hierárquica nunca auto-promovida.
- `[FACTO CONFIRMADO]` `consolidate()` (dedup/conflito determinístico) é **CLI-only, nunca agendado** — não há cron/scheduler no código; a consolidação depende de invocação manual.
- `[FACTO CONFIRMADO]` `estimate_tokens()` usa heurística 4 chars/token, não tokenizer real. `[HIPÓTESE]` impacto prático no budget não medido.

## 6. RAG e documentos (runtime observado)

- `[FACTO CONFIRMADO]` Observado agora: Qdrant (6333) UP; rerank (8091) e sparse (8092) **DOWN**. Contagens exactas: `kb_hybrid` 25703, `ai_memory` 625, `ai_skills` 3377, `ai_documents` **0**.
- `[FACTO CONFIRMADO]` Com sparse/rerank em baixo, o RAG corre **denso puro, sem rerank, silenciosamente**: `_sparse()`/`_rerank()` apanham falha e devolvem `None` sem log; `search()` mantém ordem densa. Visibilidade desta degradação existe **só** em `ai doctor`, não no caminho de query ao vivo.
- `[FACTO CONFIRMADO]` `rag_scoped` default `False` (`AI_RAG_SCOPED="0"`) → `kb_hybrid` sem isolamento por projecto, tudo tratado como GLOBAL.
- `[FACTO CONFIRMADO]` `ai_documents` vazia apesar do pipeline de ingestão (Docling → chunk → embed → Qdrant scoped) estar completo e testado. `[HIPÓTESE]` funcionalidade nunca usada em produção neste ambiente, ou usada e limpa — indistinguível pelos dados.
- `[ESTADO HISTÓRICO]` Instância Qdrant partilhada retém dezenas de collections de missões passadas (`m30_1_exp`, `m31_exp*`, `m32_exp*`, `ai_memtest_ad424776`, `buzz_*`, `closeout0927_*`) sem evidência de limpeza. `[HIPÓTESE]` `ai_memtest_*` sugere testes a correr contra Qdrant real, não mock isolado.

## 7. World model

- `[FACTO CONFIRMADO]` Dois módulos distintos: `world.py` (camada fina, efémera, TTL 30s, snapshot de saúde de máquinas/serviços via `doctor`+`resources`, "informa, nunca autoriza") vs `entities.py` (`WorldModelStore` real, persistência JSON, provenance/epistemic_status/temporal_state, `resolve_conflict` por autoridade+qualidade+recência).
- `[FACTO CONFIRMADO]` Leitura wired: `_plan` injecta `context_blocks`/`planning_facts`; `hierarchy` resolve `REQUIRES_STATE`; `verification` usa-o como evidência de objectivo.
- `[FACTO CONFIRMADO]` Escrita em produção via `taskmanager.py:203-220`: `upsert_entity`/`upsert_relation`/`set_attribute` **directos**.
- `[FACTO CONFIRMADO — dormência]` O workflow de proposta com gate de autoridade (`propose_entity`, `propose_relation`, `propose_merge`, `accept()`, `AuthorityError`), desenhado como "a única porta por onde passa output de modelo", **não tem nenhum chamador de produção**. A escrita real contorna-o por completo. Também dormentes (só testes): `entity_from_source`, `entity_from_skill`, `person_from_user`, `attribute_from_failure`, `merge()`, `deprecate()`, `set_scope()`.

## 8. Planeamento

- `[FACTO CONFIRMADO]` Plano gerado por LLM em `make_plan`/`propose_decomposition`; passos executados por pipeline determinístico (`ToolSpec` + `PolicyEngine`). Hierarquia real (`hierarchy.py`: `build`/`readiness`/`ready_set`/`verify_node`/`goal_progress`), bem coberta por `tests/test_m28_hierarchy.py` (118 casos com asserções de valores exactos).
- `[FACTO CONFIRMADO]` `adaptive_planner` distingue replaneamento material (bump de `plan_version`) de não-material, com asserções de estado em `test_adaptive_planner.py::TestReplan`.

## 9. Execução, verificação e gates de conclusão (M29-M37)

- `[FACTO CONFIRMADO]` Teto de autoridade de verificação: `_MAY_VERIFY = {"DETERMINISTIC","USER"}` (`verification.py:81`); `verify_criterion` levanta `AuthorityError` para qualquer outra. **O LLM nunca grava um veredito**; só propõe evidência.
- `[FACTO CONFIRMADO]` Evidência de origem puramente LLM (`self_review`, `team_agreement`, `model_critic`, `adversarial`) mapeia sempre para `level="EXECUTED"`, que está em `_NOT_VERIFICATION` — **nunca chega a `VERIFIED` em nenhuma profundidade**. Comentários literais: "ACORDO DA EQUIPA != VERDADE", "SELF_REVIEW != VERIFICAÇÃO INDEPENDENTE". A separação real não é entre modelos, é entre **execução determinística e julgamento de modelo**, com o segundo incapaz de provar nada sozinho.
- `[FACTO CONFIRMADO]` Tipos de prova: conteúdo (`content_checks`, subprocess real de `py_compile`/`pytest`, hashes SHA, ffprobe), estado (`evidence_from_world`, devolve `ok=None` se mundo indisponível), temporal (`is_stale`/`invalidate_changed_content`), externa (`evidence_from_cross_source`, só sobe a CROSS_CHECK/INDEPENDENT com `independence_class` calculada), multi-obrigação (`uncovered_requirements`/`completion_gaps`).
- `[FACTO CONFIRMADO — defeito de sobre-confiança]` `validation.py:279-281` marca `entregavel:<nome>` com `level="content"` mesmo quando só prova **existência** do ficheiro; a jusante `epistemic.py:554`/`team.py:712` tratam qualquer `PASS` com confiança 0.95/`PRIMARY_SOURCE`, sem distinguir "ficheiro existe" de "pytest passou".
- `[FACTO CONFIRMADO — falso COMPLETED por desenho]` Task sem `executive`/`success_criteria` → `gate_completion` devolve `None` → COMPLETED sem uma única evidência positiva. É o Caminho A. Decisão deliberada ("caminho pré-M29"), não bug oculto, mas é o ponto mais defensável para "falso sucesso by design".
- `[FACTO CONFIRMADO — falso INCOMPLETE]` Verificador indisponível (ex.: `ffprobe` ausente) → `UNAVAILABLE` → `UNCERTAIN` → INCOMPLETE mesmo com trabalho correcto. `_percepcao_por_compensar` força INCOMPLETE se um passo de visão/OCR/transcrição falhou, mesmo irrelevante para o critério final.
- `[ESTADO HISTÓRICO]` M35 classificado em `NOTAS.md` como "CLOSED WITH KNOWN LIMITATIONS"; M36.4 rollback ledger documentado como "não cobre `run` nem MCP; nunca usado em prod". Todas as 9 milestones M29-M37 têm código ligado ao loop e ficheiros de teste dedicados.

## 10. Simulação e epistémica

- `[FACTO CONFIRMADO]` `simulation.py`: `rehearse()` (`runtime.py:1090`) bloqueia a execução real da tool ANTES de `spec.run()` se a simulação falhar ("nunca um tentar e ver"). Usado em compensação/rollback e recuperação de crash.
- `[FACTO CONFIRMADO]` `_reconcile_inflight` (2292-2341): recuperação real, não suposição. Mata processos órfãos ainda vivos; para cada passo RUNNING chama `classify_inflight_effect` que compara hashes de conteúdo gravados na transação com o disco actual (APPLIED/NOT_APPLIED/PARTIAL/UNKNOWN); na dúvida é sempre UNKNOWN (nunca re-executa — re-aplicar efeito já aplicado é o erro mais caro); o passo fecha FAILED terminal, nunca re-executado. **É o achado mais forte a favor de long-horizon genuíno.**
- `[FACTO CONFIRMADO]` `epistemic.py` é o mecanismo de confiança partilhado único: `claim_from_validation` a cada `_validate`; `CONFLICTING` impede retry automático; consumido por `verification`, `memory_governance` (gate de promoção) e resolução de conflitos de equipa.

## 11. Arquitectura de segurança e confiança

- `[FACTO CONFIRMADO]` Sandbox OS bwrap (Fase 1): `--ro-bind / /` (raiz legível read-only), `--bind ws ws --chdir ws` (workspace rw), `--unshare-user --die-with-parent`. **Contém escritas/exfiltração-para-disco, NÃO contém leituras** (raiz ro-bind é legível). Rede **não** isolada (Ollama 127.0.0.1 preservado).
- `[FACTO CONFIRMADO — gap aberto]` **Leitura de credenciais por glob continua aberta.** `policy.py:68` admite literalmente: "Heurístico: globs e expansão do shell (`~/.s*/id*`) não são apanhados." A política deterministica bloqueia padrões de credencial literais, mas globs/expansão de shell escapam, e a sandbox permite a leitura (raiz ro-bind). Vector concreto: `cat ~/.s*/id*` ou equivalente lê chaves privadas sem bloqueio.
- `[FACTO CONFIRMADO — gap fechado]` Auto-aprovação de jobs fechada: `policy.py:88` `_JOB_APROVACAO` + flag `human_only` + `args_sha` exigem aprovação humana; aplicado em `policy.py:275`.
- `[FACTO CONFIRMADO]` `fence_untrusted()` aplicado a RAG, conteúdo web e skill advisory (`runtime.py:681`), com neutralização anti-evasão de marcadores. **Não aplicado** no caminho ADOPT/ADAPT de skills (`hierarchy.from_skill`, ver §12).
- `[FACTO CONFIRMADO]` Gate de autoridade do world model existe mas está **bypassado** em produção (§7). É autoridade desenhada e não imposta.
- `[FACTO CONFIRMADO]` Promoção de skills CANDIDATE→ACTIVE **sem human-in-the-loop** (§12).

## 12. Skills

- `[FACTO CONFIRMADO]` Qdrant `ai_skills` 3377 pontos: **CANDIDATE 3312 (98%)**, ACTIVE 53, DEPRECATED 7, SUPERSEDED 5, REJECTED 0.
- `[FACTO CONFIRMADO]` Promoção 100% automática por contador: `success_count >= 2 and failure_count == 0` (`_ACTIVATION_THRESHOLD = 2`), sem revisão humana. O próprio `docs/LUNA-SKILLS.md` admite que o threshold é "ponto de partida, não optimizado empiricamente".
- `[FACTO CONFIRMADO — gap de poisoning]` Execução estrutural via `hierarchy.from_skill()` copia o texto do procedimento **directamente para `objective` de nós de plano, sem `fence_untrusted()`** — ao contrário do caminho advisory. Um `Step.description` contaminado (ex.: injecção de prompt de conteúdo web processado num passo anterior) entra via `extract_procedure()`, sobrevive ao gate de segredo (que só detecta padrões de credencial, não instruções maliciosas), e precisa de apenas **2 reutilizações "validadas"** para chegar a ACTIVE e moldar planeamento futuro no mesmo `project_id`. `_has_real_validation()` só prova que a task "funcionou tecnicamente", nunca ausência de intenção maliciosa. `[HIPÓTESE]` quanto a exploração real; `[FACTO CONFIRMADO]` quanto ao mecanismo.
- `[FACTO CONFIRMADO]` `SkillRegistry` (storage) **não impõe** o threshold: `set_status()` aceita qualquer string; o gate de 2 reutilizações existe só em `skill_governance.apply_skill_decision()`. É **convenção de chamada**, não barreira estrutural — um terceiro consumidor futuro poderia escrever ACTIVE sem gate.
- `[FACTO CONFIRMADO]` Poluição: `tests/skill_governance_workloads.py` corre contra a colecção de produção `ai_skills` sem isolamento; duplicação massiva por conteúdo (ex.: um procedimento repetido 301×). `project_id` quase 1:1 (3363/3377) faz test-runs sintéticos ficarem CANDIDATE eterno.
- `[FACTO CONFIRMADO]` `known_procedure_for()` (`executive.py:2748`) é órfão (zero callers), auto-admitido em `docs/LUNA-SKILLS.md`.

## 13. Multi-agent

- `[FACTO CONFIRMADO]` `team.py` coordena agentes; acordo de equipa nunca conta como verdade (`evidence_from_team_agreement` fixa `independence="SELF"`, `ok=None`). Multi-agente é para divisão de trabalho e crítica, não para votação como prova.

## 14. Research agent

- `[FACTO CONFIRMADO]` `_WEB_PROVIDERS = {}` por omissão (só populado em testes) → **nunca vai à web apesar do nome**; modo LOCAL_ONLY.
- `[FACTO CONFIRMADO — inoperante em produção]` `extract_statements()` só produz claims se receber um `extractor` LLM, e **nenhum ponto de produção o injecta** (`research_cli.py:169` chama sem extractor). Resultado: em `ai research run`, claims ficam sempre vazios, e todo o cross-check/synthesis/verify corre sobre conjunto vazio.
- `[FACTO CONFIRMADO]` O único caminho semi-automático (`watch.py::refresh_research`) ignora o pipeline e cai no executivo genérico com prompt de texto livre — exactamente o padrão "procurar→resumir" que o módulo alega evitar.
- `[FACTO CONFIRMADO]` `research_cli.py` é o **único dos 14 módulos centrais sem nenhuma referência em `tests/`** (três greps distintos confirmam), e alcançável só por `ai research <sub>` literal. Candidato mais provável a regressão silenciosa.

## 15. Computer-use e multimodal

| Capacidade | Veredicto | Evidência |
|---|---|---|
| OCR | **REAL, testado e2e** `[FACTO CONFIRMADO]` | `mediatools.py:598` subprocess `tesseract`; benchmark gera vídeo real com ffmpeg e lê texto do PNG |
| Vision | **REAL (implementação), ZERO execução em teste** `[FACTO CONFIRMADO]` | `mediatools.py:502-534` base64→HTTP Ollama, `qwen3-vl:30b-a3b` instalado, guard anti-exfiltração real; mas testes só inspeccionam código-fonte estaticamente, nunca chamam |
| Screenshot | **AUSENTE** `[FACTO CONFIRMADO]` | só palavra-chave de intenção em `modality.py:1077` |
| Mouse/Keyboard | **AUSENTE** `[FACTO CONFIRMADO]` | zero xdotool/pyautogui/uinput/ydotool |
| GUI/Browser automation | **AUSENTE** `[FACTO CONFIRMADO]` | única menção é comentário em `mcp/registry.py:32` |

## 16. Long-horizon

- `[FACTO CONFIRMADO]` Checkpoint real: task inteira serializada atomicamente a cada passo (`persistence.py`: `tempfile` + `fsync` do ficheiro + `os.replace` + `fsync` do directório, com `DurabilityUnavailable` warning em FS sem suporte). `state/tasks/` tem 279 ficheiros `<id>.json`.
- `[FACTO CONFIRMADO — vestigial]` `config.checkpoints_dir` (`state/checkpoints/`) está **vazia e nada escreve nela**; o "checkpoint" de facto é `record_checkpoint()` que só incrementa um contador. A pasta dedicada é vestigial.
- `[FACTO CONFIRMADO]` Recuperação de crash real (§10).
- `[FACTO CONFIRMADO]` **Sem orçamento cumulativo de custo/tokens por task.** Só tectos por-evento: `max_replans` (3), `max_consecutive_failures` (3), `executive_context_budget_tokens` (3000, por chamada), timeouts por chamada. `[HIPÓTESE]` não excluí 100% a existência noutro módulo fora do âmbito, mas não há evidência.

## 17. Performance

- `[FACTO CONFIRMADO]` Suite completa 149.75s. `[HIPÓTESE]` Não foi feito profiling de latência por-task; sem orçamento de custo por-task, o sistema não tem sinal próprio de custo acumulado (§16). Não optimizar sem medir — não há medição de latência de produção nesta auditoria.

## 18. Arquitectura morta / duplicada

`[FACTO CONFIRMADO]` para todos:
- `state/checkpoints/` vestigial (§16).
- API de proposta do world model (`propose_*`/`accept`/`AuthorityError`) dormente (§7).
- Ramo `world=` de `memory_governance.evaluate_candidate` (dedup contra world model) dormente: nenhum dos 4 callers reais passa `world=`.
- `known_procedure_for()` órfão (§12).
- `research_cli.py` sem cobertura de testes (§14).
- Collections Qdrant obsoletas (§6).
- Modelos RETIRED ainda instalados (§4).

Nenhum destes é código morto por ausência de importador nos 14 módulos centrais (todos alcançáveis de `runtime.py`/`cli.py`); a dormência é **funcional** (caminho implementado e testado mas sem caller de produção), não órfã.

## 19. Testes

- `[FACTO CONFIRMADO]` 3990 passed (executado). Cobertura forte e com asserções de valor real em: hierarquia (118 casos), adaptive_planner (42), execution_controller (20), taskmanager (25 incl. recuperação pós-crash), epistemic (5 ficheiros), verificação (M29/M35/M36, 36 ficheiros).
- `[FACTO CONFIRMADO — lacunas]` `validation.py` sem teste unitário dedicado (só indirecto). `research_cli.py` zero refs. `propose_decomposition` (`planner.py:145`) sem referência directa em testes. `.rank` (`contracts.py:70`) sem uso directo em testes.
- `[HIPÓTESE]` `benchmark_long_horizon.py`/`benchmark_m34_longhorizon.py` podem ser scripts de timing sem asserções pytest (como `benchmark_m28_hierarchy.py`, que colecta 0 testes) — não confirmado.

## 20. Benchmark

- `[ESTADO HISTÓRICO]` O repo tem numerosos `benchmark_*.py`; alguns são scripts de medição sem asserções. Não foram executados nesta auditoria. Contagens de "passed" em documentos são auto-relato não re-verificado, excepto a suite que corri.

## 21. Comparação com sistemas agênticos modernos

`[HIPÓTESE fundamentada]` Onde a LUNA é **acima da média**: teto de autoridade determinístico que impede auto-certificação por LLM (raro e bem feito); recuperação de crash com verificação de efeito no mundo por hashes; três-estados de conclusão honestos (COMPLETED/INCOMPLETE/FAILED) em vez de binário optimista. Onde está **abaixo**: sem sumarização semântica de contexto (limita horizonte real); sem orçamento de custo por task; routing por recursos desligado; research "web" que não vai à web; vision nunca exercitada. O diferencial da LUNA é a **disciplina epistémica**, não a largura de capacidades.

## 22. O que NÃO construir

`[HIPÓTESE fundamentada]` Computer-use (screenshot/mouse/keyboard/GUI) — alto custo, baixo retorno para um sistema local-first de execução de tarefas em ficheiros; a ausência actual não é dívida, é âmbito. Fallback para modelos cloud — contraria o princípio local-first e o teto de privacidade. Milestone M38 de scaffolding sem medição prévia — o próprio código já pede "medir antes".

## 23. Mapa de evolução (Tier A/B/C/D)

**Tier A — alto valor, arquitectura já suporta, risco baixo:**
- `[FACTO CONFIRMADO como shadow]` Promover `resource_aware_placement` de shadow para activo (o código existe e está correcto; falta só `runtime.py` consumir o resultado).
- Realimentar `plan_progress()` numa revisão de plano proactiva por progresso/orçamento (o cálculo existe, falta o consumidor no loop).
- Adicionar orçamento cumulativo de tokens/custo por task (tectos por-evento já existem; falta o acumulador).

**Tier B — valor real, requer engenharia de fronteira de confiança:**
- Aplicar `fence_untrusted()` no caminho ADOPT/ADAPT de `hierarchy.from_skill` (fecha o gap de poisoning de skills).
- Gate estrutural de promoção de skills (mover o threshold de convenção em `skill_governance` para barreira no `SkillRegistry`, ou revisão humana antes de ACTIVE).
- Ligar o gate de autoridade do world model (`propose_*`/`accept`) ao caminho de escrita de produção, eliminando os `upsert` directos.
- Fechar a leitura de credenciais por glob (deny-by-default de leitura de caminhos de segredo na política, ou restrição de leitura na sandbox para paths sensíveis).

**Tier C — valor plausível, medir antes:**
- Sumarização semântica de contexto (única alavanca real de horizonte longo; custo de mais um ponto de chamada LLM — medir ganho vs. os 3 actuais).
- Injectar o `extractor` no pipeline de research em produção (torna operante o cross-check/verify que hoje corre sobre vazio).
- Cobertura de execução real para vision (hoje só inspecção estática).

**Tier D — não construir / baixo ROI:**
- Computer-use GUI, fallback cloud, M38 de scaffolding (§22).

## 24. Destino arquitectural

`[HIPÓTESE]` O destino coerente com o que já existe é um **executor local-first epistemicamente disciplinado**: forte em provar o que fez, honesto sobre o que não conseguiu, com aprendizagem entre-tasks. O próximo salto não é largura de capacidades, é fechar a distância entre "código existe" e "está a operar" nos três eixos onde a arquitectura já está construída mas desligada (placement, revisão proactiva, orçamento de custo) e nos três gaps de confiança do Tier B.

## 25. Limite teórico

`[HIPÓTESE]` Com hardware local (Strix Halo, sem CUDA) e modelos Ollama actuais, o limite não é computacional, é o **horizonte de contexto sem sumarização**: sem compressão semântica, tasks muito longas degradam por drop de blocos, não por falha de raciocínio. Fechar Tier A + a sumarização do Tier C aproxima o sistema do seu limite realista com a arquitectura existente.

## 26. Desenho local-first limpo

`[FACTO CONFIRMADO]` O sistema já é limpo em local-first: zero egress não sinalizado no caminho auditado, guard anti-exfiltração em vision, redacção de segredos antes de embed/store, PolicyEngine determinístico. O único egress implícito é a rede não isolada na sandbox (Ollama local) — aceitável por desenho.

## 27. Veredicto final de secção

`[HIPÓTESE fundamentada]` A LUNA tem mais engenharia real do que teatro. A sua força distintiva e verificável é a disciplina epistémica: um gate de conclusão central, um teto de autoridade que o LLM não pode transpor, recuperação de crash verificada contra o mundo. As suas três fraquezas mais concretas são todas de "construído mas desligado": routing por recursos em shadow, research inoperante por falta do extractor, vision nunca exercitada. Os seus dois riscos de confiança mais concretos são o gap de leitura de credenciais por glob (aberto e admitido) e o poisoning de skills sem fencing no caminho ADOPT. Nenhum é fatal; todos são endereçáveis sem re-arquitectar.

---

## FACTO CONFIRMADO

- É repositório git, branch `evolution/agentic-master-2026-09-28`; hashes de closeout legítimos.
- Suite: 3990 passed, 734 subtests, 149.75s, exit 0 (executada nesta auditoria).
- Exactamente 3 pontos de chamada a LLM (`planner.py:99/145/188`); tudo o resto determinístico.
- Estado terminal num único sítio (`_estado_terminal`); dois caminhos para COMPLETED, o Caminho A sem prova positiva.
- Teto de autoridade de verificação `_MAY_VERIFY={DETERMINISTIC,USER}`; evidência de LLM nunca ultrapassa `EXECUTED`, nunca chega a `VERIFIED`.
- Recuperação de crash real por hashes de conteúdo (`_reconcile_inflight`/`classify_inflight_effect`), UNKNOWN na dúvida, nunca re-executa.
- Routing regex sem LLM; `model_for` estático; `resource_aware_placement` correcto mas em shadow mode.
- Sem fallback de modelo em erro; estritamente local; `qwen3.5:4b` morto, `qwen3.8:27b`/`devstral-small-2:24b` RETIRED.
- Sem sumarização semântica de contexto; truncamento posicional + janela + drop de blocos.
- RAG denso puro agora (sparse 8092 e rerank 8091 DOWN), degradação silenciosa; `rag_scoped` default False; `ai_documents` vazia.
- Escrita do world model por `upsert` directo; gate de autoridade `propose_*`/`accept` dormente.
- `validation.py:279-281` confunde existência com prova de conteúdo → sobre-confiança 0.95 a jusante.
- `ai_skills`: 98% CANDIDATE; promoção automática por contador (threshold 2), sem human-in-the-loop; storage não impõe o threshold.
- Research: `_WEB_PROVIDERS={}`, extractor nunca injectado em produção → claims sempre vazios; `research_cli.py` sem testes.
- OCR real e testado; vision real mas nunca exercitada; screenshot/mouse/keyboard/GUI ausentes.
- Checkpoint real por task JSON atómico; `state/checkpoints/` vestigial; sem orçamento cumulativo de custo/token por task.
- Sandbox bwrap contém escritas, não leituras; rede não isolada.
- Leitura de credenciais por glob aberta (`policy.py:68`); auto-aprovação de jobs fechada (`policy.py:88`).

## ESTADO HISTÓRICO

- M35 "CLOSED WITH KNOWN LIMITATIONS"; M36.4 rollback ledger "nunca usado em prod".
- `NOTAS.md` documenta caso de `falso_fracasso=1` em `content` sem via de prova dedicada, como limitação conhecida.
- Contagens de "passed" em `NOTAS.md`/docs são auto-relato não re-verificado (excepto a suite corrida).
- Collections Qdrant de missões passadas (`m3x_exp*`, `ai_memtest_*`, `buzz_*`, `closeout0927_*`) retidas sem limpeza.
- `runtime.py::_world_observed` esteve dormente de M11 a M27 até ao gate M34.1.

## HIPÓTESES / INFERÊNCIAS

- `ai_documents` vazia: nunca usada ou usada e limpa, indistinguível pelos dados.
- `ai_memtest_*` sugere testes contra Qdrant real, não mock isolado.
- Poisoning de skills via caminho ADOPT sem fencing: mecanismo confirmado, exploração real não demonstrada.
- `benchmark_long_horizon`/`benchmark_m34_longhorizon` podem ser scripts de timing sem asserções pytest.
- Impacto prático da heurística 4-chars/token no budget não medido.
- Limite realista do sistema é o horizonte de contexto sem sumarização, não computação.

## CAPABILITIES REAIS

- Gate de conclusão determinístico central com três estados honestos (COMPLETED/INCOMPLETE/FAILED).
- Teto de autoridade que impede auto-certificação por LLM (estrutural, em 3 camadas).
- Recuperação de crash verificada contra o mundo (hashes de conteúdo, processos órfãos).
- Aprendizagem entre-tasks viva (outcome_learning, skill_governance, adaptive bandit, evolução com rollback).
- Simulação pré-execução que bloqueia a tool antes de tocar no mundo.
- Memória de longo prazo com gate epistémico e supersede sem apagar.
- World model real (entities.py) consultado em planeamento/hierarquia/verificação.
- OCR real end-to-end; PolicyEngine determinístico; redacção de segredos; sandbox OS para escritas.

## CAPABILITY GAPS

- Sem sumarização semântica de contexto (limita horizonte longo).
- Sem revisão de plano proactiva (só replan reactivo).
- Sem orçamento cumulativo de custo/token por task.
- Routing por recursos desligado (shadow mode).
- Research nunca vai à web e nunca extrai claims em produção.
- Vision nunca exercitada por testes; screenshot/input/GUI ausentes.
- Sem fallback de modelo em erro.

## ARCHITECTURAL DEBT

- `state/checkpoints/` vestigial.
- Gate de autoridade do world model dormente; escrita real contorna-o.
- Ramo `world=` de `memory_governance` dormente.
- `known_procedure_for()` órfão; `research_cli.py` sem testes.
- `validation.py` sem teste unitário dedicado; `propose_decomposition` sem teste directo.
- Collections Qdrant obsoletas e modelos RETIRED ainda presentes.
- Colecção `ai_skills` poluída por test-runs contra produção (98% CANDIDATE, duplicação 301×).
- `consolidate()` de memória nunca agendado.

## SECURITY/TRUST GAPS

- **Leitura de credenciais por glob aberta** (`policy.py:68` + sandbox permite leituras): `cat ~/.s*/id*` escapa.
- **Poisoning de skills**: `hierarchy.from_skill` copia procedimento para `objective` sem `fence_untrusted`; 2 reutilizações bastam para ACTIVE.
- Promoção de skills sem revisão humana; threshold é convenção, não barreira no storage.
- Gate de autoridade do world model bypassado em produção.
- Degradação silenciosa do RAG (sparse/rerank down) sem sinal no caminho de query.

## AGENTIC GAPS

- Reage, não antecipa: nenhuma revisão de plano por progresso/orçamento.
- COMPLETED sem prova para tasks sem objectivo formal (Caminho A, por desenho).
- Falso INCOMPLETE quando verificador indisponível (ffprobe) ou passo de percepção irrelevante falha.
- Sem horizonte longo real por falta de compressão de contexto.
- Pipeline de research sofisticado corre sobre conjunto vazio de claims.

## TOP EVOLUTION DIRECTIONS

1. Promover `resource_aware_placement` de shadow para activo (código pronto).
2. Realimentar `plan_progress()` em revisão de plano proactiva.
3. Orçamento cumulativo de custo/token por task.
4. `fence_untrusted` no caminho ADOPT de skills + gate estrutural de promoção.
5. Ligar o gate de autoridade do world model à escrita de produção.
6. Fechar a leitura de credenciais por glob (deny-by-default de paths de segredo).
7. (Medir antes) Sumarização semântica de contexto; injectar extractor no research.

## RECOMMENDED TARGET ARCHITECTURE

Executor local-first epistemicamente disciplinado, mantendo os invariantes actuais (teto de autoridade, gate de conclusão central, recuperação verificada) e fechando a distância entre "código existe" e "está a operar": placement activo, revisão proactiva, orçamento de custo, fronteira de confiança de skills e world model imposta estruturalmente. Sumarização de contexto como única alavanca real de horizonte longo, adicionada depois de medida. Sem alargar capacidades (computer-use, cloud) que contrariam o eixo local-first.

## WHAT NOT TO BUILD

- Computer-use GUI (screenshot/mouse/keyboard/browser automation): alto custo, baixo retorno para execução local em ficheiros.
- Fallback para modelos cloud: contraria local-first e o teto de privacidade.
- Milestone M38 de scaffolding sem medição prévia.
- Votação multi-agente como prova (já correctamente rejeitada no código).

## FINAL ASSESSMENT

A LUNA é, no estado pós-M37, um sistema com disciplina epistémica genuína e verificável, mais sólido do que a fachada "o LLM diz que acabou" sugeriria. A sua força não é largura de capacidades, é a honestidade estrutural sobre o que foi provado. As suas fraquezas são maioritariamente de "construído mas desligado" (placement, research, vision) e dois gaps de confiança concretos e endereçáveis (leitura de credenciais por glob, poisoning de skills sem fencing). Nenhuma fraqueza exige re-arquitectura; o caminho de maior valor é fechar a distância entre a arquitectura já construída e a que está de facto a operar, não adicionar superfície nova. O único ponto onde a alegação interna de "completion provável" não se sustenta é o Caminho A (tasks sem objectivo formal concluem por ausência de oposição), e está honestamente documentado no próprio código como decisão de desenho.

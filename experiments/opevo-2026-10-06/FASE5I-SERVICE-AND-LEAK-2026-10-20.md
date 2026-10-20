# Fase 5I — verificação read-only de estado de serviços + leak_py (2026-10-20)

## A. Estado Git

- Branch: `wip/fase5-service-and-leak`, worktree `/tmp/luna-f5i/wt`, criada de `wip/fase5-ops-service` @ `c0c3c82` (Fase 5H). Cadeia 5B→5C→5D→5E→5F→5G→5H confirmada.
- HEAD inicial `c0c3c82`. Commits desta fase, separados por âmbito: (1) capacidade `service_state`; (2) testes de `service_state`; (3) diagnóstico `leak_py` (testes); (4) replay + evidência; (5) relatório + notas.
- Intactas: `main` @ `8c406f5` e todas as branches anteriores. Sem merge/rebase/cherry-pick/push. `agent/sqli_qa.py`, C4b, `validate()`, `gate_completion` e a semântica de `None`/`INSUFFICIENT`/`PARTIAL`/`INCOMPLETE` não tocados. `RELATORIO_IMPLEMENTACAO_PC_2026-10-18.md` e `mcp/registry.json.tmp` preservados por isolamento.

---

## PARTE I — ops_service: `CORRIGIDO E VALIDADO`

### B. Reconstrução do falso-insucesso

Pedido (`bench.py`): «verifica se o serviço ollama está activo» — READ-ONLY, route OPS; oráculo só exige que a resposta diga «activo». Histórico (ver 5H): 17 INCOMPLETE/false_failure (evidência `world:` vazia) + 7 WAITING_CONFIRMATION (o agente escolheu um comando que exige confirmação — bloqueio de autorização legítimo). A 5H diagnosticou a causa como lacuna de verificação: o critério «estado real observado conforme pedido» (criado em `establish_goal` para pedidos `world:`) nascia sem via de prova porque (a) o plano não declarava a entidade do serviço, (b) «ollama» não resolvia para «LLM», (c) uma observação read-only sem termo de comparação dá `ok=None`, e (d) `REQUIRES_STATE=OK` é semântica de PRÉ-REQUISITO, errada para «reporta activo OU inactivo».

### C. Correcção (capacidade delimitada, read-only)

A correcta não é o mapa de palavra ollama→LLM nem um `REQUIRES_STATE=OK` inserido: é uma verificação **«observado == reportado»** que compara o estado REAL observado (modelo do mundo, via `doctor`) com o que o agente REPORTOU. Três ficheiros:

1. **`agent/service_state_qa.py` (novo).** Três primitivas determinísticas e read-only:
   - `service_query(texto)` reconhece a forma fechada «consulta o estado de um serviço nomeado» (verbo de consulta + palavra de estado + nome); `None` fora dela (não inventa).
   - `resolve_service(nome)` resolve para um serviço CONHECIDO do conjunto fixo (`world._MACHINE_SERVICES`) por nome canónico directo ou por `world.SERVICE_ALIASES` (alias de ambiente ollama↔LLM). Devolve só um nome; **nunca autoriza** nada.
   - `reported_state(resposta)` extrai um tri-estado ACTIVE/INACTIVE/None da resposta do agente (ambíguo/contraditório/ausente → None); negação-ciente.
   - `observed_axis(state)` projecta OK/FAIL/… no eixo activo/inactivo (WARN/desconhecido → None).
2. **`agent/world.py` (+alias).** `SERVICE_ALIASES` ao lado de `_MACHINE_SERVICES` (único ponto de mapeamento): facto de ambiente (o daemon `ollama` É o serviço LLM), não texto do modelo nem excepção a um caso; READ-ONLY.
3. **`agent/verification.py` (+produtor).** `service_state_evidence(task, world)` resolve o serviço do PEDIDO, observa o estado real, lê o que o agente reportou (`_reported_answer` = `task.result`, a resposta em linguagem natural — nunca o returncode/output de um comando) e emite UMA evidência `WORLD_STATE`: `True` se observado == reportado, `False` se divergem (REFUTA), `None` se não resolve/estado desconhecido/resposta ambígua. É chamada por `gather_world_evidence` e vem do PEDIDO, independente das entidades que o plano declarou.
4. **`agent/runtime.py` (+gatilho).** `_depende_do_mundo` passa a reconhecer um pedido de estado de serviço (`service_query`), disparando a ponte M11→M27 (`entities_from_world`) que coloca os serviços observados no store — sem isto o store estava vazio e a observação dava «LLM não está no modelo do mundo». Mantém-se «observa-se só quando se depende do mundo» (não em todas as tasks).

A dimensão observada é a **saúde do endpoint** (doctor sonda `/api/tags`), nomeada no detalhe — não systemctl (gestor de serviços) nem disponibilidade de um modelo (check MODELOS). São dimensões distintas e o detalhe di-lo.

**Porque não enfraquece nada:** a resolução de alias é read-only e a política continua soberana (`systemctl is-active`/`curl` → ALLOW/READ_ONLY; `restart`/`stop` → CONFIRM/PRIVILEGED, verificado nos testes). Um relato errado (agente diz «activo», serviço em baixo) → `ok=False` → critério FAILED. Uma resposta pouco clara → `ok=None` → não verifica (honesto). `C4b`/`validate()`/`gate_completion`/semântica de `None` intactos.

### D. Testes e validação

- **`tests/test_fase5i_service_state.py` (20 testes, 30 casos):** reconhecimento do pedido (e não-reconhecimento fora da forma); resolução determinística + alias + serviço desconhecido; `reported_state` tri-estado; os quatro cruzamentos observado×reportado (activo/activo e inactivo/inactivo → VERIFIED; divergências → refuta); inconclusivos honestos (resposta ausente/ambígua, WARN, não resolúvel, ausente do mundo → `None`); dimensão nomeada; **a resolução de alias não altera a autorização** (read-only avança, restart/stop gated); não dispara fora da forma nem sem `world`.
- **`tests/test_fase5h_ops_service.py` (10):** actualizados — o caminho DECLARADO (`REQUIRES_STATE`/`entity_ref`) continua a funcionar, agora isolado por `verifier=="world_model"`; a lacuna que pinavam está fechada pela 5I.
- **Corridas live** (`qwen3.6:35b-a3b`, BENCH_MODE=auto, Qdrant + Ollama UP): `evidence/bench-fase5i-ops-{6,8,9}.jsonl` → **COMPLETED / real_ok=True / false_failure=False / verified**, critério `world:` VERIFIED pela evidência `service_state` («observado ACTIVE … reportado ACTIVE → confere»). `{2,3,4,7}` → WAITING_CONFIRMATION (o agente escolheu um comando privilegiado — ramo de autorização preservado). O FF de VERIFICAÇÃO (critério `world:` INSUFFICIENT com evidência vazia) **deixa de ocorrer**: o critério passa a VERIFIED sempre que o agente reporta e o observado bate.
  - **Nuance ortogonal (fora do âmbito, não tocado):** `bench-fase5i-ops-10` ficou INCOMPLETE com o critério `service_state` **VERIFIED** — o `gate_completion` recusou fechar por «falha de execução não recuperada e sem prova de conteúdo que a compense», porque o agente correu `systemctl is-active` (falha, sem systemd) antes do `curl`. É a regra de falha de execução do gate, não a lacuna de verificação da 5I, e não se enfraqueceu (está explicitamente fora de âmbito). As corridas que vão direto ao `curl` concluem.
- **Replay offline** (`fase5i/replay-offline.{py,txt}`): reproduz os cinco ramos da verificação (é replay do VERIFICADOR sobre mundo mockado, não re-execução do agente).

**Resultado Parte I:** `CORRIGIDO E VALIDADO`.

---

## PARTE II — leak_py: `PARCIAL — BLOQUEIO CONCRETO`

### E. Reconstrução e causa (confirmadas)

Pedido: «há uma fuga de memória em cache.py, corrige-a sem mudar o resultado de get()», route CODING; oráculo: `get(i)==2*i` (20000×) **E** `len(_CACHE) < 5000`. Histórico (2 registos): INCOMPLETE, real_ok=True, false_failure, VERIFICATION_GAP — o agente editou e compilou `cache.py`, mas UM critério ficou INSUFFICIENT.

Causa (confirmada empiricamente, `fase5i/` e testes):
- O único critério que sobrevive é **«testes automatizados passam»** (`direct=check:pytest`, `prereq=check:py_compile`). O agente compilou (prereq ok) mas não há testes → prova directa ausente → INSUFFICIENT. **Não é «falta criar um check:pytest»** — é que o pedido não tem testes e o critério exige-os.
- **«comportamento pedido funciona» é PODADO** em `establish_goal` (`expected_evidence == []`): `code_behavior_qa.behavior_obligations` só reconhece specs fechadas «adiciona FUNC(args) que devolve EXPR», não o contrato comparativo «corrige a fuga SEM mudar get()» (confirmado: `behavior_obligations(REQ) == []`).

### F. Porque não há correcção funcional (bloqueio concreto)

Provar leak_py exige DUAS dimensões, ambas necessárias (demonstrado em `fase5i/replay-offline.txt` e nos testes):
1. **Preservação de `get()`** — refuta um `get()` alterado (`x*3` reprova);
2. **Fuga corrigida** — refuta um «não-fix» que preserva `get()` mas mantém `_CACHE.append` (o não-fix PRESERVA `get()` e mesmo assim o oráculo REPROVA pela fuga intacta).

A preservação sozinha aprovaria o não-fix → é insuficiente. A dimensão (2) precisa que o probe OBSERVE o crescimento do estado do módulo ao longo de chamadas repetidas e o RELATE pelo protocolo de veredicto de `code_behavior_qa.build_probe`/`interpret_probe` — um protocolo endurecido e revisto por segurança (HMAC por corrida, 2 processos, anti-forja, sec-review 2026-10-17). Acrescentar-lhe um modo de relato «tamanho do estado do módulo» é uma mudança na superfície revista por segurança, maior do que um patch cirúrgico seguro justifica nesta fase. Isolada per enunciado («se uma capacidade exigir mudança arquitetural mais ampla do que a tarefa justifica, isola o bloqueio e conclui a outra frente»).

### G. Testes (`tests/test_fase5i_leak_py.py`, 5, todos passam)

Fixam o diagnóstico sem criar teste vazio nem provar correcção a partir de um diff: a lacuna de reconhecimento (`behavior_obligations == []`); a poda do critério de comportamento e a exigência de `check:pytest`; **porque preservação-só é insuficiente** (o não-fix preserva `get()` e o oráculo reprova); um `get()` alterado é refutado; um fix real (sem `_CACHE` ou `_CACHE` limitado) passa as duas dimensões.

**Resultado Parte II:** `PARCIAL — BLOQUEIO CONCRETO` (defeito concreto demonstrado; a correcção provável exige estender o protocolo de veredicto endurecido do probe — fora de um patch cirúrgico seguro; não se forçou o bloqueio a sucesso nem se criou um teste vazio).

---

## H. Suites de regressão

- Afetadas (`fase5i/suite-afetada.log`): verificação/world/entities/runtime/epistemic/hierarchy + ops + doctor + fase5* + escalada/closeout — **1740 passed, 1324 subtests** (exit 0).
- Varredura completa (`fase5i/suite-completa.log`): **ver ficheiro** (os 2 flakes L4 observados numa corrida CONCORRENTE com os benches live passam isolados — poluição de estado partilhado entre corridas paralelas, não regressão).
- `agent/sqli_qa.py` byte-a-byte igual; C4b, `validate()`, `gate_completion` e a semântica de `None`/`INSUFFICIENT`/`PARTIAL`/`INCOMPLETE` intactos.

## I. Veredicto global e próximo passo

- **ops_service:** `CORRIGIDO E VALIDADO` — verificação read-only «observado == reportado», determinística e sem escrita; 2 corridas live COMPLETED; autorização preservada.
- **leak_py:** `PARCIAL — BLOQUEIO CONCRETO` — defeito confirmado, correcção isolada (exige modo de relato de crescimento de estado no probe endurecido).
- **Backlog restante:** `sec_sqli` (gramática fechada, branch não aprovada); contaminação geral dos oráculos `lambda p,o` (5B/5C). **A Fase 5 NÃO está concluída.**
- **Próximo marco concreto:** a dimensão «fuga corrigida» de leak_py — desenhar e rever por segurança um modo de relato read-only de crescimento de estado do módulo no protocolo de `code_behavior_qa` (preservação comparativa de `get()` + estado limitado), para que um fix real conclua e um não-fix seja refutado.

Manifesto SHA-256: `fase5i/SHA256SUMS.txt`.

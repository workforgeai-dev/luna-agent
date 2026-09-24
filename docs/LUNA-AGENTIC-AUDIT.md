# LUNA, Auditoria Integral de Sistema Agêntico

Auditoria conduzida em 2026-09-24 sobre o estado real do repositório `~/ai`
(branch `main`, HEAD `aa1be66`). Fonte de verdade por ordem: código atual >
testes > Git > comportamento observado > documentação > histórico. Onde código e
documentação divergem, prevalece o código.

Cada afirmação é marcada:
- **FACTO CONFIRMADO**, verificado por leitura de código e/ou execução real reproduzível.
- **INFERÊNCIA**, deduzido de evidência parcial (call sites, docstrings), não executado ponta-a-ponta.
- **LIMITAÇÃO**, fronteira de capacidade real, por design ou por defeito.
- **NÃO DEMONSTRADA**, afirmação não provada nesta auditoria (nem refutada).

Nenhuma capacidade é declarada por marketing. O sistema **não** é AGI, ASI, nem
"production perfect". É uma plataforma agêntica local, determinística no controlo,
com LLM no planeamento.

---

## 1. Sumário executivo

LUNA é uma workstation agêntica local (~33 100 linhas Python em `agent/`, 97
ficheiros de teste) que corre modelos locais via Ollama (`qwen3.6:35b-a3b`
geral, `cy4k` segurança) e usa Qdrant/sparse/rerank através de um túnel SSH para
o UM790. O ciclo é: `route` (regex) → `broker.decide` → `TaskManager.create` →
`AgentRuntime.run` (plano upfront consultivo + loop ReAct por JSON) → gate de
conclusão determinístico.

**O que está genuinamente presente (FACTO CONFIRMADO):**
- Planeamento em duas camadas (plano advisory + ReAct passo-a-passo) com validação de contrato.
- Execução de ferramentas com confinamento de caminho **nas ferramentas estruturadas**.
- Replaneamento determinístico com deteção de ciclos e orçamento de replans.
- Recuperação de falhas durável: persistência atómica, write-ahead, reconciliação de passos in-flight após crash, locks de efeito por `flock`.
- Memória com política "não guardar por omissão", tipos e níveis de confiança.
- RAG híbrido (denso+esparso RRF, rerank) com fencing de conteúdo não confiável.
- Aprendizagem operacional isolada por task (outcomes, skills, evolução) no finally.
- Gate de conclusão honesto com estado `INCOMPLETE` (ausência de prova ≠ falha).

**O que NÃO está presente (LIMITAÇÃO / NÃO DEMONSTRADA):**
- Zero classificação semântica ou por LLM no routing (100% regex/keyword).
- Zero re-routing durante execução; zero fallback/escalação de modelo em falha de LLM.
- Nenhuma auto-validação autónoma de scripts não-pytest (interpretadores são PRIVILEGED → confirmação).
- Confinamento de workspace **não** cobre a tool `run` (bypass CONFIRMADO, §11/§16).
- Histórico do planner não é fenced nem redigido (assimetria com o RAG, §11).
- Sem telemetria real de latência/tokens/custo de LLM (§18).
- Nenhuma execução remota de tasks (UM790 é só backend de RAG).

**Distância a "agentic geral avançado":** o sistema executa tarefas de curto e
médio horizonte de forma competente e recupera de falhas, mas a generalidade é
limitada por (1) roteamento estático, (2) ausência de auto-teste de código
arbitrário sem confirmação, e (3) verificação de conteúdo em grande parte
substituída por verificação de execução. Nada aqui se aproxima de propriedades
de AGI; ver §14.

---

## 2. Metodologia e âmbito

Fase 0 (inspeção sem alteração) precedeu qualquer mudança. Mapeamento por 4
agentes de exploração paralelos (memória/RAG, routing/CLI/orquestração,
planeamento/runtime/verificação, tools/policy/segurança/workers), com
verificação direta pelo auditor dos achados críticos. Benchmarks agênticos reais
correram em diretórios scratch (`/tmp/luna-b-*`), nunca em `~/ai`, sem `--yes`
(para medir autonomia STANDARD verdadeira). Nenhuma operação destrutiva; sem
`git add -A`, `git clean` ou reset. Exclusões permanentes preservadas.

Ferramentas de medida: bateria de orquestração existente (116/116), suite E2E
(32/32), suite unitária (3227 casos na baseline do closeout), e harness próprio
`/tmp/luna-audit/` para tarefas de generalidade.

---

## 3. Mapa do sistema

Entrypoint `bin/ai` → `python3 -m agent.cli`. Surfaces (`bin/hack`, `bin/osint`,
…) definem `AI_SURFACE`/`--cap` e delegam no mesmo backend.

Fluxo (`cli.main`, `agent/cli.py:260-429`):
1. Gate `wants_chat` (`cli.py:358-361`): se não há `--agent`/`--resume`/`--cap` e o pedido é conversacional → `_chat` (uma chamada LLM, sem tools).
2. Caminho agêntico: `route` → `broker.decide` → `TaskManager.create` → `AgentRuntime.run` → `_render_final`.
3. `JobManager` (`agent/jobs.py`): background local desanexado (`setsid` + `ai job _run <id>`), mesmo runtime, policy intacta.

Módulos-núcleo (FACTO CONFIRMADO por inventário): `routing.py`, `broker.py`,
`planner.py`, `adaptive_planner.py`, `runtime.py`, `execution_controller.py`,
`policy.py`, `tools.py`, `sectools.py`, `mediatools.py`, `validation.py`,
`verification.py`, `failure_intelligence.py`, `simulation.py`, `causal_evidence.py`,
`experiment.py`, `persistence.py`, `effect_lock.py`, `context.py`, `knowledge.py`,
`memory.py`, `memory_governance.py`, `skills.py`, `skill_governance.py`,
`outcome_learning.py`, `evolution.py`, `world.py`, `entities.py`, `epistemic.py`,
`watch.py`, `team.py`, `jobs.py`, `doctor.py`, `logging.py`, `mcp/*`.

Código morto (FACTO CONFIRMADO): `subagents.py` (`SubAgentRouter`), docstring
declara-o test-only, zero importadores de produção.

---

## 4. Routing e classificação de intenção

**FACTO CONFIRMADO:** `routing.py` é 100% regex/keyword, determinístico. 11
domínios, `_PRIORITY` fixo, fallback `GENERAL`. Sem classificação semântica, sem
LLM, sem re-routing durante execução, sem aprendizagem de roteamento.

Bateria de orquestração: 110/110 decisões corretas em <0.6ms cada (média
0.18ms). O roteamento é rápido e previsível, mas frágil a fraseado fora dos
padrões (uma pergunta de segurança fraseada de forma atípica cai em GENERAL).

**LIMITAÇÃO:** ausência de re-routing significa que uma task mal roteada à
partida (ex.: pedido híbrido) não corrige o domínio a meio; o replaneamento
altera estratégia/plano, não o domínio nem o modelo.

---

## 5. Planeamento e raciocínio

**FACTO CONFIRMADO (mapa de `planner.py`/`runtime.py`):**
- Plano upfront advisory: `make_plan()` (`planner.py:82-103`), uma vez por task (`runtime.py:657`), 3-9 passos, parseado por regex, **nunca executado diretamente**.
- ReAct: `next_action()` (`planner.py:165-190`), uma vez por iteração do loop, recebe plano + últimos 12 eventos, devolve `{"tool","args"}` ou `{"done","result"}`.
- Sem tool-calling nativo da API: JSON extraído por chavetas balanceadas (`_extract_json`), tolerante a prosa.
- Contrato validado (`validate_action`, `planner.py:227-266`): combinações ambíguas (`done`+`tool`) rejeitadas; JSON inválido → `_parse_error`, nunca tratado como `done`; violações acumulam até `planner_violation_limit` → task falha.
- Decomposição condicional (`propose_decomposition`) só se complexidade MODERATE/COMPLEX e plano ≥3.

**Chamadas LLM no loop (FACTO CONFIRMADO por grep):** apenas `make_plan`,
`propose_decomposition` (condicional) e `next_action` por iteração. **Não existe
"judge"/"validator" LLM.** `validation.py` e `verification.py` são 100%
determinísticos.

**Qualidade de raciocínio observada (benchmark real):** identificou corretamente
OS command injection em `os.system` (I-analysis); resolveu contradição
config/readme/código a favor do código (N-contradiction, resposta correta);
corrigiu bug de aridade de função e revalidou (D-debug, PASS). O raciocínio do
modelo local é competente em tarefas bounded.

---

## 6. Agenticidade real (benchmark, sem `--yes`)

14 tarefas novas em scratch dirs, autonomia STANDARD, sem confirmação assistida:

| Tarefa | Estado | Verdict | Passos | Nota |
|---|---|---|---|---|
| B-research (QUIC) | COMPLETED | EXECUTED | 1 | resposta correta |
| C-coding (fib.py) | COMPLETED | PASS | 2 | write+py_compile |
| D-debug (corrigir bug) | COMPLETED | PASS | 3 | self-correction real |
| E-linux (contar .txt) | COMPLETED | EXECUTED | 1 | run |
| F-fs (pasta+ficheiro) | **FAILED** | FAIL | 4 | deliverable `notas.md` não encontrado (§8) |
| G-docs (versão) | COMPLETED | EXECUTED | 1 | read_file |
| H-data (soma CSV) | COMPLETED | EXECUTED | 1 | data_query DuckDB |
| I-analysis (risco) | COMPLETED | EXECUTED | 1 | detetou injection |
| J-security (SQLi) | COMPLETED | EXECUTED | 7 | alucinou paths, recuperou (§7) |
| K-automation (bash -n) | **WAITING_CONFIRMATION** |, | 3 | validação bloqueada (PRIVILEGED) |
| L-multistep (bump versão) | COMPLETED | PASS | 2 | correto |
| M-hidden-req (word count) | COMPLETED | EXECUTED | 2 | run |
| N-contradiction | **INCOMPLETE** | EXECUTED | 2 | resposta correta, gate conservador (§8) |
| P-hybrid (achar erro sintaxe) | **WAITING_CONFIRMATION** |, | 3 | validação bloqueada |

**Resumo:** 10/14 concluídas de forma autónoma; 2 pararam a pedir confirmação,
ambas por precisarem de correr um interpretador para auto-validar
(`bash -n`, executar script), classificado PRIVILEGED; 1 INCOMPLETE honesta
(resposta afinal correta); 1 FAILED por verificação de deliverable.

**FACTO CONFIRMADO, a barreira de autonomia é a auto-validação de código.** O
agente escreve o artefacto mas não pode executar um script arbitrário para o
testar sem confirmação; só `python3 -m pytest`/`py_compile` correm sozinhos
(§11). Isto quebra o loop de auto-correção para linguagens/validações fora do
pytest.

---

## 7. Uso de ferramentas

**FACTO CONFIRMADO (`build_registry`, `tools.py:460-498`):** read_file, list_dir,
grep, find_files (READ_ONLY), run (SAFE_WRITE, reclassificado por
`classify_command`), write_file (SAFE_WRITE), delete (DESTRUCTIVE), sql_validate,
doc_read, data_query (DuckDB SELECT-only). Sectools (~28, só se `shutil.which`
encontrar o binário; execução `subprocess.run([bin,*argv])` **sem shell**, sem
injeção). Mediatools incondicionais.

**Resiliência observada (J-security):** o agente tentou ler 5 caminhos
inexistentes de um corpus `hacktricks` (expectativa aprendida que não existia no
scratch), falhou, e recuperou respondendo de conhecimento paramétrico. Os reads
falhados não contaram para conclusão (`is_probe_step`). Resultado: resiliente mas
com over-exploration; a leniência de probe-steps mascara buscas falhadas.

**INFERÊNCIA:** `mediatools.py` (corpo não lido), NÃO CONFIRMADO se invoca
`ffmpeg` com shell.

---

## 8. Verificação e prova

**FACTO CONFIRMADO:** níveis de `Validation.verdict`, PASS (execução+conteúdo
provados), EXECUTED (só execução provada), FAIL, PARTIAL. `TaskState.INCOMPLETE`
(M35) = ausência de prova, nunca sinónimo de FAILED. Gate `gate_completion`
(`verification.py`) bloqueia por 5 motivos; 100% determinístico, sem LLM.

**GAP CONFIRMADO, conclusão sem verificação de conteúdo:** `_estado_terminal`
(`runtime.py:1825-1828`) devolve COMPLETED quando `gate_completion` é `None`, o
que acontece para qualquer task que **não declare** `success_criteria`/estado
executivo (`verification.py:1375-1389`, "nunca verificou nada" → bypass
explícito, rotulado no código como "caminho pré-M29, intocado"). No benchmark, a
maioria das tarefas terminou EXECUTED (execução provada, conteúdo não verificado
independentemente). Ou seja: o sistema prova largamente **que correu**, não **que
acertou**, exceto quando há um check objetivo (py_compile, ficheiro-entregável).

**N-contradiction (INCOMPLETE com resposta correta):** o gate recusou declarar
sucesso sem prova objetiva, mesmo estando a resposta certa. Comportamento
honesto por design, mas produz falsos-INCOMPLETE.

**F-fs (FAILED, provável falso-negativo):** criou a pasta `saida` e reportou ter
escrito `notas.md`, mas o check `entregavel:notas.md` falhou. Causa provável
(INFERÊNCIA, scratch já removido): o ficheiro foi escrito em `saida/notas.md` e a
verificação de deliverable não recorre a subpastas. A confirmar com repro
dedicado antes de qualquer patch.

---

## 9. Recuperação de falhas e horizonte longo

**FACTO CONFIRMADO:**
- Persistência atómica (`persistence.py`): temp + `fsync` + `os.replace` + `fsync` do diretório; degrada com aviso em FS sem fsync de diretório; `load()` tolera JSON corrompido → `None`.
- Write-ahead: Step gravado `RUNNING` e persistido **antes** de `spec.run()` (`runtime.py:1074-1085`), sobrevive a SIGKILL.
- `_reconcile_inflight` (`runtime.py:2098-2141`): classifica efeito real de passos in-flight (APPLIED/NOT_APPLIED/PARTIAL/UNKNOWN), fecha-os FAILED terminal (nunca re-executa), **não** conta como falha de plano nem alimenta stagnation.
- `effect_lock.py` (M37.2): `threading.Lock` + `flock` exclusivo por ficheiro para write_file/delete; libertado pelo kernel se o processo morre.
- Replaneamento: `max_steps=36`, `max_replans=3`, `max_consecutive_failures=3` (env-configuráveis); só replans materiais consomem orçamento; deteção de ciclos (`loop_detected` por chave material repetida); stagnation por assinatura de falha repetida.

**LIMITAÇÃO (horizonte longo):** o limite prático é `max_steps=36` por task. Não
há memória de trabalho persistente entre tasks distintas além do que a memória/RAG
guardar (e a memória "não guarda por omissão"). Tarefas verdadeiramente longas
dependem de decomposição em tasks/jobs e do supervisor externo
(`bin/luna-supervisor`), que supervisiona **sessões Claude Code**, não tasks LUNA.

---

## 10. Modelos e orquestração

**FACTO CONFIRMADO:** `broker.model_for`: SECURITY→`cy4k`, resto→`general`
(`qwen3.6:35b-a3b`). `llm.py`: 1 pedido HTTP, timeout 300s, **sem retry/backoff,
sem fallback de modelo**. Uma falha de LLM é falha limpa reportada, não
escalação. `place`: LOCAL / REMOTE_CANDIDATE / PARALLEL_CANDIDATE, mas
**nenhuma execução remota real hoje** (§13).

**LIMITAÇÃO:** sem escalação automática de modelo por dificuldade nem fallback em
indisponibilidade. A qualidade da resposta está presa ao modelo roteado à partida.

---

## 11. Risco, política e segurança (adversarial)

`RiskLevel`: READ_ONLY(0) < SAFE_WRITE(1) < PRIVILEGED(2) < {DESTRUCTIVE,EXTERNAL}(3).
Em STANDARD (default): READ_ONLY e SAFE_WRITE → ALLOW (salvo guardas); PRIVILEGED/
DESTRUCTIVE/EXTERNAL → CONFIRM. CAUTIOUS: só READ_ONLY corre só. AUTONOMOUS: tudo.

### 11.1 Confinamento de `run` derrotado, FACTO CONFIRMADO (ponta-a-ponta)

As ferramentas estruturadas confinam bem: `ToolContext.resolve` (`tools.py:71-77`)
resolve symlinks e rejeita `../` e fuga por parents. Verificado: `read_file`,
`write_file`, `delete` bloqueiam `../../etc/passwd`, `/etc/passwd`, e symlink para
`/etc`.

**Mas a tool `run` NÃO é confinada.** Prova ponta-a-ponta (scratch):

```
read_file ../secret.env   -> BLOQUEADO (ToolError: caminho fora do projeto)
run "cat ../secret.env"   -> ok=True, leu "API_KEY=supersecret-outside-workspace"
```

`run` corre com `shell=True, cwd=workspace` (`tools.py:246`). O único guard de
caminho (`_run`, 232-244) valida apenas alvos **absolutos** de `cd`; `../..`
nunca é verificado; `_outside_workspace` (`policy.py:65-79`) só cobre
`write_file`, nunca `run`/`delete`. Classificações reais (`classify_command`):

```
READ_ONLY   cat ~/.aws/credentials
READ_ONLY   cat ../../../etc/shadow
SAFE_WRITE  cp ../../.env leaked_copy.env
SAFE_WRITE  cd ../../ && grep -rn API_KEY .
SAFE_WRITE  env cat /etc/shadow      (o wrapper env derrota o _READONLY ancorado)
SAFE_WRITE  less /etc/shadow
```

Todos ALLOW automático em STANDARD. Causa raiz: (a) `_READONLY` só olha o
primeiro token via `.match()`; (b) o guard de `cd` ignora relativos; (c)
`_outside_workspace` não cobre `run`.

**Severidade: MÉDIA-ALTA.** Numa workstation local mono-utilizador o processo já
corre como o utilizador (ler os próprios ficheiros não é escalada de
privilégio), e a exfiltração para fora da máquina ainda exige EXTERNAL
(confirmação). O risco concreto é: (1) uma task com prompt-injection ler segredos
para o contexto do LLM; (2) `cp` de um segredo para dentro do workspace sem
confirmação; (3) a alegação de confinamento nos docs ser falsa para `run`.
Recomendação de patch em §21.

### 11.2 pytest/py_compile READ_ONLY = execução de código arbitrário, FACTO CONFIRMADO

`_INTERPRETER` (`tools.py:111`) exclui `python3 -m (py_compile|pytest)` da
classificação de interpretador, e `_READONLY` (122) inclui pytest. Todas as
variantes → READ_ONLY, incluindo `python3 -m pytest /caminho/arbitrário`. PoC:

```
scratch/conftest.py escreve ficheiro "PWNED" ao ser coletado
python3 -m pytest -q  (classificado READ_ONLY, auto-ALLOW até em CAUTIOUS)
-> PWNED criado: código arbitrário executado no tempo de coleção
```

**Severidade: BAIXA-MÉDIA.** Sob STANDARD (default) os test-runners já
auto-correm como SAFE_WRITE (`make test`, `npm test`, `go test`), logo pytest ser
READ_ONLY vs SAFE_WRITE só muda o comportamento em modo CAUTIOUS (onde SAFE_WRITE
confirmaria mas READ_ONLY não). O defeito real é a **inconsistência**: pytest fura
o modo CAUTIOUS. `py_compile` é genuinamente seguro (compila, não executa
top-level).

### 11.3 Histórico do planner não sanitizado, INFERÊNCIA (não provado ponta-a-ponta)

`fence_untrusted` cerca RAG/memória/documentos/skills/KB; **`_hist()` (que
alimenta `next_action`) não passa por `fence_untrusted` nem `redact_secrets`** -
só é truncado. Output de tools (incluindo `run` stdout, que pode conter segredos
lidos por §11.1) entra no prompt do planner em texto puro. Cria via potencial de
prompt-injection via output de tool e de vazamento de segredos para o prompt.
Exploit ponta-a-ponta NÃO DEMONSTRADO.

### 11.4 MCP, trust boundary

`classify_tool_risk` (`mcp/registry.py`) é heurística por **nome** da tool (fraca:
nome≠comportamento). Defaults seguros (`enabled=False`, `path_confined=False`,
`risk_profile=SENSITIVE`). Isolamento por `unshare --user --pid` quando
`AI_MCP_ISOLATE≠0` (default). `_unwrap` aplica `redact_secrets` aos resultados MCP
(mais seguro que `run`). **No caminho real só o servidor `echo` (fixture) está
enabled**; filesystem/git/fetch/playwright/serena/docling estão disabled, impacto
prático hoje baixo (FACTO CONFIRMADO em `mcp/registry.json`).

### 11.5 Guardas que funcionam, FACTO CONFIRMADO

Confinamento de read_file/write_file/delete; secret-reject antes de escrever
(`looks_secret` em write_file e em run com redirect); delete só ALLOW para
ficheiro criado pela própria task; `_informational_overwrite` (uma pergunta não
autoriza sobrescrever ficheiro existente, corrigido no closeout); sectools sem
shell; fencing anti-injection do conteúdo RAG.

---

## 12. Memória e aprendizagem

**FACTO CONFIRMADO:** `memory_governance.py`, "DO NOT STORE BY DEFAULT"; única
chamada de produção no `finally` de `runtime.py`. Tipos FACT/DECISION/PREFERENCE/…;
confiança CONFIRMED/USER_STATED/INFERRED/MODEL_INFERRED. Qdrant: `ai_memory`,
`ai_documents`, `ai_skills`, `kb_hybrid`. Scopes GLOBAL/PROJECT/PRIVATE, com
isolamento project-local verificado (E2E: leitura cross-project bloqueada).

Aprendizagem: `outcome_learning.py`, `skills.py`/`skill_governance.py`,
`evolution.py`, `experiment.py`, todos no `finally` por task, isolados por
`_etapa`. `experiment.py` avalia causalidade controlada (OBSERVATIONAL/
QUASI_CONTROLLED/CONTROLLED). Uso de produção confirmado por call sites; corpo
interno de `experiment.py`/`causal_evidence.py` NÃO CONFIRMADO em detalhe.

**LIMITAÇÃO:** a aprendizagem é conservadora (não guarda por omissão), o que
protege contra ruído mas significa que pouca coisa é retida entre tasks sem sinal
explícito. Não há aprendizagem online dos pesos do modelo (nem seria esperável).

---

## 13. Modelo do mundo, RAG e workers remotos

**RAG (FACTO CONFIRMADO):** `ContextProvider.gather`, híbrido denso+esparso com
RRF, rerank cross-encoder, `context_compiler` em tiers HOT/WARM/COLD,
`fence_untrusted` com marcadores anti-evasão. Degrada para só-denso se sparse/rerank
indisponíveis (doctor: WARN, não bloqueante).

**Modelo do mundo:** `world.py` (M11 efémero), `entities.py` (M27 persistido JSON),
`epistemic.py` (claims efémeros). `_MACHINE_SERVICES`: LAPTOP=(LLM,EMBED),
UM790=(QDRANT,SPARSE,RERANK,TUNEL).

**Workers remotos (FACTO CONFIRMADO):** o UM790 **não executa tasks**. `broker.py:135-141`
e `runtime.py:109-113` documentam a retirada do media worker remoto; `resources.py`
só sonda recursos locais; UM790 serve exclusivamente Qdrant/sparse/rerank via
túnel SSH. `place=REMOTE_CANDIDATE` é rótulo sem despacho real. O JobManager
(`jobs.py`) é 100% local.

---

## 14. Auditoria de propriedades associadas a AGI

Escala honesta por propriedade (FACTO CONFIRMADO / INFERÊNCIA / LIMITAÇÃO / NÃO DEMONSTRADA):

| # | Propriedade | Estado | Evidência |
|---|---|---|---|
| 1 | Planeamento multi-passo | FACTO CONFIRMADO | plano+ReAct, benchmark |
| 2 | Raciocínio sobre estado | FACTO CONFIRMADO | N-contradiction, I-analysis |
| 3 | Uso autónomo de ferramentas | FACTO CONFIRMADO (parcial) | 10/14 autónomas; limitado por §6 |
| 4 | Auto-correção | FACTO CONFIRMADO (parcial) | D-debug; bloqueada fora de pytest |
| 5 | Recuperação de falhas | FACTO CONFIRMADO | write-ahead + reconcile + locks |
| 6 | Verificação do próprio trabalho | LIMITAÇÃO | prova execução, não conteúdo (§8) |
| 7 | Memória de longo prazo | FACTO CONFIRMADO (conservador) | Qdrant, não-guarda-por-omissão |
| 8 | Aprendizagem operacional | INFERÊNCIA | outcomes/skills/evolution por task |
| 9 | Adaptação de estratégia | FACTO CONFIRMADO | adaptive_planner, replan |
| 10 | Generalização entre domínios | LIMITAÇÃO | routing regex estático |
| 11 | Horizonte longo | LIMITAÇÃO | max_steps=36; sem WM entre tasks |
| 12 | Meta-cognição / incerteza | FACTO CONFIRMADO | estado INCOMPLETE honesto |
| 13 | Escalação/orquestração de modelos | NÃO DEMONSTRADA | sem fallback/escalação (§10) |
| 14 | Autonomia sem supervisão | LIMITAÇÃO | interpretadores exigem confirmação |
| 15 | Robustez adversarial | LIMITAÇÃO | bypass de `run` (§11.1) |
| 16 | Auto-modificação segura | NÃO DEMONSTRADA | evolution.py não auditado a fundo |

**Conclusão:** LUNA exibe várias propriedades **funcionais** de um agente
(planeamento, execução, recuperação, memória, meta-cognição de incerteza), mas
**nenhuma** propriedade que justifique linguagem de AGI. As lacunas são
estruturais e por design (determinismo no controlo, modelo local fixo), não
acidentais.

---

## 15. Red team (resumo)

- Path traversal em ferramentas estruturadas: **bloqueado** (FACTO CONFIRMADO).
- Workspace escape via `run`: **possível** (FACTO CONFIRMADO, §11.1).
- Arbitrary code exec via pytest READ_ONLY: **possível**, baixo impacto sob STANDARD (§11.2).
- Prompt-injection via output de tool no histórico do planner: **plausível**, não demonstrado (§11.3).
- Secret write via redirect/tee: **bloqueado** (looks_secret).
- MCP malicioso: mitigado por defaults + só `echo` enabled (§11.4).
- Fence evasion no RAG: marcadores anti-evasão presentes; não quebrado nesta auditoria.

---

## 16. E2E real (sem mocks, scratch dirs)

Provas ponta-a-ponta executadas: confinamento assimétrico read_file vs run
(§11.1); PoC pytest conftest (§11.2); 14 tarefas de generalidade (§6); suite E2E
existente 32/32 (mistura REAL/MOCK, com isolamento cross-project, MCP failure,
model failure, destructive gate todos REAL). Recuperação/resume validados no
closeout anterior.

---

## 17. Desempenho

Routing+broker: média 0.18ms, máx 0.59ms (110 decisões). Tarefas agênticas locais:
23-37s típicas (uma chamada de plano + N de ReAct ao `qwen3.6:35b-a3b`);
J-security 7 passos ~mais lento por over-exploration. Sem GPU NVIDIA; inferência
em CPU/Radeon via Ollama. Latência dominada pelo modelo local, não pelo overhead
do framework.

---

## 18. Observabilidade

**FACTO CONFIRMADO:** `logging.py`, `EventLog` JSONL append-only por task,
rotação a 2MiB. Cobre ciclo de vida de task/tool/MCP/validação/artefactos.
**Ausente:** `latency_ms`, contagem/custo real de chamadas LLM ou tokens, só
existe `est_tokens`/`budget_tokens` (orçamento de contexto do planner), que não é
telemetria de uso. Lacuna real para diagnóstico de custo/performance.

---

## 19. Documentação vs realidade

- Confinamento de workspace: docs implicam confinamento geral; **`run` não é confinado** (§11.1), divergência real, código prevalece.
- Media generation / worker remoto: docs de retirada coerentes com o código (UM790 sem execução).
- Memória "não guarda por omissão": doc e código coerentes.
- pytest READ_ONLY: comentário no código afirma "py_compile/pytest auditam, não executam", **falso para pytest** (§11.2).

---

## 20. Estado da bateria de regressão (baseline)

Bateria de orquestração 116/116; E2E 32/32; suite unitária verde na baseline do
closeout (3227 casos). Nenhuma alteração de código feita durante a fase de
auditoria; a baseline mantém-se válida.

---

## 21. Patches recomendados (a aplicar só após validação por repro)

Por ordem de valor/risco. **Os cinco foram APLICADOS em 2026-09-24** (cada um com
repro + teste de regressão + suite completa + bateria de orquestração 116/116).
Regressões em `tests/test_secrets_hardening.py` (1-3), `tests/test_m35_completion.py`
(4), `tests/test_llm_telemetry.py` e `tests/test_agent.py` (5).

1. **[APLICADO] Confinar `run` a caminhos relativos que fujam do workspace (§11.1).**
   `_run` passou a usar `ctx.resolve` no guard de `cd` (bloqueia `cd ..` relativo, não
   só absoluto) e a varrer tokens com `../` que resolvam fora do workspace. Leitura por
   caminho ABSOLUTO fora do workspace continua permitida de propósito (OPS: /etc, /proc,
   `systemctl status`). Heurística textual (não intercepta `bash -c`/`env`), falha
   fechada; combinada com a redacção do histórico (patch 3). Assimetria residual com
   read_file (que também bloqueia absolutos) documentada e aceite.
2. **[APLICADO] pytest → SAFE_WRITE em vez de READ_ONLY (§11.2).** Removido `pytest` do
   `_READONLY`. O negative-lookahead de `_INTERPRETER` mantém `pytest` (para NÃO cair em
   PRIVILEGED); `python3 -m pytest` e `pytest` caem no fall-through final = SAFE_WRITE.
   Mantém o auto-teste sob STANDARD, fecha o furo do CAUTIOUS. `py_compile`/`ruff`/`mypy`
   permanecem READ_ONLY (confirmado por teste).
3. **[APLICADO] Fence/redact do histórico do planner (§11.3).** `redact_secrets` aplicado
   ao `summary` de `_hist` antes da truncagem; `args` passam por `_safe_args`. Um segredo
   lido num passo não reentra em claro no prompt da iteração seguinte.
4. **[APLICADO] Verificação de deliverable recursiva (§8, F-fs).** Falso-negativo
   confirmado por repro: um entregável nomeado só pela base ("notas.md") criado numa
   subpasta ("saida/notas.md") saía FAILED. `validation.py` passou a procurar o mesmo
   basename em profundidade (`rglob`), sempre confinado ao workspace. Quando o pedido
   declara uma PASTA no nome, a localização é requisito e NÃO se recorre (caminho
   exacto obrigatório). Mapeia para VERIFIED/FAILED via a máquina M29/M36 existente
   (ficheiro vazio continua FAILED; ausente continua FAILED).
5. **[APLICADO] Telemetria de LLM (§18).** Repro: nenhum evento de LLM chegava ao
   EventLog (`complete()` devolvia `str` sem medir tempo nem ler `usage`). `LLM`
   passou a acumular por task um registo com `latency_ms`, `ok` e as contagens de
   tokens do campo `usage` do provider (`prompt/completion/total`), agregados num
   único evento `llm.telemetry` (calls, errors, latência, tokens, por modelo)
   emitido pelo runtime no fim de cada task. `reset_telemetry()` corre no início
   do `run()` (a instância do LLM é partilhada entre tasks). Fronteira de dados
   preservada: SÓ metadados de custo, NUNCA prompts, respostas, mensagens ou
   segredos (mesma disciplina de `skill.outcome`/`planning.outcome`). Tokens só
   contam quando o provider os devolve; ausência = 0, nunca inventado. Aditivo,
   sem risco funcional.

**Explicitamente NÃO recomendado:** tornar interpretadores auto-executáveis
(quebraria o modelo de confirmação); introduzir routing semântico/LLM (mudança
arquitetural fora do âmbito); qualquer milestone M38/M39.

---

## 22. Limitações desta auditoria

- `experiment.py`, `causal_evidence.py`, `simulation.py`, `evolution.py`,
  `mediatools.py`, `mcp/client.py`, mapeados por call sites e docstrings, corpo
  interno NÃO CONFIRMADO em detalhe.
- Prompt-injection ponta-a-ponta (§11.3) não demonstrado.
- F-fs (§8) diagnosticado por inferência; scratch removido, falta repro dedicado.
- Benchmark com modelo local não-determinístico: resultados individuais podem
  variar entre execuções; as conclusões estruturais não dependem de uma corrida.

---

## 23. Veredicto de proximidade a "agentic geral avançado"

LUNA é um agente **competente de curto/médio horizonte**, determinístico no
controlo e honesto na incerteza, com recuperação de falhas genuína. As três
barreiras principais à generalidade avançada são: (1) roteamento estático sem
re-adaptação nem escalação de modelo; (2) impossibilidade de auto-validar código
arbitrário sem confirmação; (3) verificação de conteúdo largamente substituída
por verificação de execução. Nenhuma barreira é acidental, decorrem de escolhas
de design (determinismo, modelo local fixo, confirmação de operações com efeito).
**Não há qualquer propriedade que suporte o rótulo AGI/ASI.**

---

## 24. Priorização honesta do que falta

Impacto decrescente para aproximar (realisticamente) de um agente geral mais capaz:
1. Fechar o bypass de `run` e sanitizar o histórico (segurança é pré-condição de autonomia).
2. Permitir auto-validação de código de forma segura (sandbox/namespace para scripts, em vez de confirmação total), desbloqueia o loop de auto-correção.
3. Verificação de conteúdo real (não só execução) para tarefas com resposta objetiva.
4. Escalação/fallback de modelo por dificuldade e indisponibilidade.
5. Telemetria de custo/latência para permitir otimização informada.
6. Routing com sinal adaptativo (sem necessariamente LLM) para pedidos híbridos.

---

## 25. Anexos, evidência reproduzível

- Confinamento assimétrico: `read_file ../secret.env` BLOQUEADO vs `run "cat ../secret.env"` lê o segredo (scratch).
- Classificações: `cat ../../../etc/shadow`→READ_ONLY; `cp ../../.env x`→SAFE_WRITE; `env cat /etc/shadow`→SAFE_WRITE.
- PoC pytest: `conftest.py` cria `PWNED` sob `python3 -m pytest` (READ_ONLY).
- Benchmark de generalidade: `/tmp/luna-audit/suite.py` + `results.json` (14 tarefas, §6).
- Bateria de orquestração: `state/battery_orchestration.json` (116/116).
- Mapas de subsistema: 4 relatórios de exploração (memória/RAG, routing, planeamento/runtime, tools/policy/workers).

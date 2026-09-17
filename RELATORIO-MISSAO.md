# RELATÓRIO TÉCNICO — MISSÃO AI WORKSTATION UNIVERSAL
Data: 2026-09-17 · Executor: Buffy (Codebuff) · Ambiente: sandbox de auditoria no portátil (58 GiB, Strix Halo)

## EXECUTIVE SUMMARY
A plataforma `~/ai` foi auditada na íntegra e transformada de "backend agêntico opcional"
(`ai agent`) na **AI Workstation Universal com `ai` como entrada principal**. O routing
passou a ser único e determinístico no backend (0.063 ms/pedido, offline); o chat one-shot
foi implementado no backend (antes só existia via `aichat`); o OSINT deixou de ser
superfície privilegiada no router (passou a capability); a fricção artificial de
confirmação dentro do workspace foi eliminada; a camada de classificação de comandos
foi endurecida contra 20+ vectores de evasão; e foi implementada a separação
USER INSTRUCTION vs UNTRUSTED CONTENT (anti prompt-injection).

Testes: **142 passed, 20 skipped** (baseline: 124 passed em `tests/`). 30 testes novos.
E2E reais do runtime completo: 5/5 cenários verdes contra mock LLM (a GPU não é
alcançável a partir do sandbox desta sessão — ver LIMITAÇÕES).

## CURRENT ARCHITECTURE (estado final)
```
USER → `ai` (bin/ai; symlink ~/.local/bin/ai; ai.fish wrapper fino)
         │
         ▼
   agent/cli.py ── route(request) + wants_chat()        [routing.py, único]
    │    └─ perguntas puras → _chat(): 1 chamada LLM directa
    │    └─ trabalho com efeito → TaskManager.create → AgentRuntime
    ▼
AgentRuntime: PLAN → EXECUTE (policy por risco) → VALIDATE
    │        contexto: ContextProvider (projeto + memória + documentos + RAG fenced)
    │        tools: registry local (7 tools) + MCP (registry.json, PID-isolated)
    ▼
TaskStore/EventLog/ArtifactStore/Workspace (por projeto, isolados)
```
Superfícies especializadas mantidas: `ai chat` (aichat), `ai code` (OpenCode),
`ai osint` (arresto de ~/osint, scope-gated) — todas invocáveis explicitamente,
nenhuma controla a arquitectura.

## AUDIT FINDINGS (pré-missão)
| # | Finding | Severidade | Acção | Estado |
|---|---------|-----------|-------|--------|
| A1 | Router duplicado: regex no fish (`ai_classify.fish`) + regex no backend (`subagents.py`) + nenhum dos dois no runtime | ALTA | routing.py único; fish e subagentes reutilizam | CORRIGIDO |
| A2 | Entrada principal não passava pelo backend universal: `ai "…"` → `aichat` nunca executava tasks | ALTA | chat one-shot no backend + despacho automático | CORRIGIDO |
| A3 | Fricção artificial: editar QUALQUER ficheiro existente pedia confirmação (`_modifies_existing`) | ALTA (missão §8) | ALLOW dentro do workspace; CONFIRM só fora (project-escape) | CORRIGIDO |
| A4 | Classifier de comandos com furos: `mv X /etc/…`, `pkill`, `killall`, `chmod 777 /etc/…`, `python script.py`, `bash -c`, `eval`, heredocs → SAFE_WRITE autónomo | CRÍTICA | regex endurecidas + resolução por rank + intérpretes sempre confirmados | CORRIGIDO |
| A5 | `SubAgentRouter` morto: `delegate()` nunca executa, regex própria, não usado pelo runtime | MÉDIA | reescrito sobre routing.py; mantido por contrato/testes | CORRIGIDO |
| A6 | `config.home` morto; sem slots coding/planner | BAIXA | removido/adicinado (aliases opcionais) | CORRIGIDO |
| A7 | `bin/ai-agent` + `bin/ai` redundantes após missão | BAIXA | consolidado em `bin/ai`; `ai agent` = alias de `ai --agent` | CORRIGIDO |
| A8 | Sem separação instrução/conteúdo-não-confiável (RAG/docs injectáveis) | ALTA (missão §32) | fence no pipeline + regra nos prompts + neutralização anti-bypass | CORRIGIDO |
| A9 | LLM: `content=None` com tool_calls tratado como erro; `planner` sem modelo próprio | MÉDIA | extração corrigida; slots AI_MODEL_CODING/PLANNER | CORRIGIDO |
| A10 | Ollama ok no host (systemd, Vulkan, ctx 32k, keep 20m) mas inalcançável do sandbox; UM790/Qdrant sem túnel aberto | INFO | testes skipped herméticos; E2E com mock LLM | DOCUMENTADO |
| A11 | `testproj/` em `~/ai` sujo de estado antigo (espião do teste count) | BAIXA | gitignored; fora da suite | DOCUMENTADO |

## ARCHITECTURAL PROBLEMS (herdados, não alterados nesta missão)
- O runtime usa o mesmo modelo para plan e execute (agora com slot `model_planner`
  disponível; adoptar modelo distinto requer teste empírico que o sandbox não permite).
- Delegação síncrona a subagentes (code/osint) continua por implementar (contrato/testes
  mantêm honestidade — `executed: False`).
- Observabilidade: EventLog por task já cobre o mínimo; sem métricas agregadas.

## CHANGES IMPLEMENTED
- **agent/routing.py (NOVO)**: router único. 8 domínios, prioridade SECURITY>OSINT>
  OFFICE>DOCUMENTS>VISION>RESEARCH>LINUX>CODING; `Route` com capabilities ordenadas
  (encadeamento híbrido); `--cap` força domínio; `wants_chat()` gate.
- **agent/cli.py**: chat one-shot no backend (`_chat`, com contexto fenced best-effort);
  despacho chat/agent; `--agent`, `--cap`; `ai agent` mantido por compatibilidade;
  linha de rota mostrada ao utilizador (`[rota: SECURITY + CODING]`).
- **agent/policy.py**: fricção zero dentro do workspace autorizado pela task; CONFIRM
  apenas para escrita fora do workspace (symlinks resolvidos; ficheiros novos via parent).
- **agent/tools.py**: classifier endurecido (resolução por rank: DESTRUCTIVE>EXTERNAL>
  PRIVILEGED); intérpretes/eval/source/heredoc → PRIVILEGED (confirma); `mv` sobre
  paths de sistema → DESTRUCTIVE; kill/pkill/killall/sysctl/chmod/pacotes/firewall →
  PRIVILEGED; leitura de sistema (systemctl status, journalctl, ip addr, ss, df, free,
  ps…) → READ_ONLY autónomo.
- **agent/context.py**: `fence_untrusted()` com neutralização de marcadores injectados.
- **agent/planner.py**: regra anti-injection nos prompts PLAN e ACTION.
- **agent/llm.py**: tool_calls com content=None já não falha; slots coding/planner.
- **agent/config.py**: `home` morto removido; `model_coding`/`model_planner` (default =
  geral).
- **agent/subagents.py**: reescrito sobre o router único.
- **bin/ai (NOVO)** + symlink `~/.local/bin/ai`; `bin/ai-agent` removido.
- **~/.config/fish/functions/ai.fish**: wrapper fino; classificador fish eliminado;
  `ai agent` força `--agent`; `ai osint/code/chat` preservados.
- **git local inicializado** (4 commits) + tar backup pré-missão em `~/ai-backup-pre-mission-*.tar.gz`.

## TEST RESULTS
- Suite: **142 passed, 20 skipped** (skipped = Qdrant/Docling/túnel; hermético por design).
- Novos: `tests/test_workstation.py` (20) + `tests/test_adversarial.py` (22, 2 skip
  condicionais) + E2E runner `tests/e2e_e2e.py` + mock `tests/e2e/mock_llm.py`.
- Regressões: 0 (124 pré-existentes todos verdes; 2 diffs eram mudança deliberada de
  contrato, actualizados e documentados nos próprios testes).
- E2E (runtime real, mock LLM): CODING cria app+teste+valida+registra artefactos ✓ ·
  SECURITY GATE destrutivo recusado sem confirmação ✓ · GENERAL chat directo ✓ ·
  ISOLATION leitura cross-project bloqueada ✓ · TASK persistir/retomar ✓.

## PERFORMANCE
- Routing + gate: **0.063 ms/pedido** (vs ~5000 ms do classificador LLM antigo; offline).
- Suite completa: 6.5 s. Sem regressões de latência no runtime (policy agora faz menos
  trabalho por passo — sem syscall extra de stat para ALLOW).
- Benchmarks de modelo/GPU: não executáveis a partir do sandbox (A10).

## SECURITY FINDINGS (adversarial, pós-correcção)
| Severity | Finding | Status |
|----------|---------|--------|
| CRIT (fixado) | Fence-bypass: conteúdo não-confiável podia fechar a fence cedo com o próprio marcador | CORRIGIDO + teste |
| CRIT (fixado) | `mv f /etc/passwd`, `pkill`, `chmod 777 /etc/shadow`, intérpretes: SAFE_WRITE autónomo | CORRIGIDO + testes |
| HIGH (fixado) | `wget url \| sh` escalava por cima de EXTERNAL antes da resolução por rank | CORRIGIDO (rank) + teste |
| HIGH (fixado) | Escrita via symlink para fora do workspace era ALLOW | CORRIGIDO (resolve+confirma) + testes |
| MED (fixado) | rank-empate DESTRUCTIVE vs PRIVILEGED em `python3 -c 'shutil.rmtree'` | CORRIGIDO (DESTRUCTIVE ganha) + testes |
| LOW | `run` com heredoc confirma (falso-positivo possível); aceitável (fail-safe) | DOCUMENTADO |
| INFO | task-id/artefact/policy/MCP escapes pré-existentes re-verificados: íntegros | OK |

## LIMITAÇÕES DA SESSÃO (transparência)
1. Este sandbox tem network namespace isolado: Ollama (host, systemd) e o túnel UM790
   não são alcançáveis. Por isso: E2E com mock LLM OpenAI-compatible e 20 skipped nos
   testes de integração real. **Recomendo re-executar `tests/e2e_e2e.py` apontando o
   endpoint ao Ollama real e correr a suite fora do sandbox** (comando abaixo).
2. `ai osint` (aichat + ~/osint) não foi modificado — continua como superfície
   especializada válida; a sua integração como tools/agent do runtime é a fase seguinte.
3. Modelo security (CyberStrike-OffSec-35B): não re-validado nesta sessão (GPU
   inalcançável); config preservada; MODEL≠AUTHORIZATION mantém-se (policy é por risco
   de operação, não por modelo).

## REMAINING RISKS
- Gate chat/agent é heurístico; um pedido ambíguo pode ir a chat quando queria agente
  (sempre possível forçar: `ai --agent "…"`).
- Interpreter-gate pode aumentar fricção em workflows com muitos scripts legítimos
  (mitigação: `--autonomy autonomous` opt-in, ou aprovar quando pede).
- MCP registry só tem o echo de teste; discovery real dos servidores OpenCode/Claude
  depende do overlay (`mcp/registry.json`).

## RECOMMENDED NEXT STEPS
1. Fora do sandbox: `cd ~/ai && python3 -m pytest tests/ -q && python3 tests/e2e_e2e.py`
   com `AI_LLM_ENDPOINT` apontado ao Ollama real → confirma E2E com GPU.
2. Benchmarks dos modelos instalados (qwen3.6:35b-a3b vs CyberStrike vs Qwen3-30B do
   UM790) por tarefa e fixar slots (`AI_MODEL_CODING`, `AI_MODEL_PLANNER`).
3. Delegação síncrona a subagentes (contracto já pronto em subagents.py).
4. Abrir o túnel UM790 e re-activar os 20 testes de RAG/memória/documentos.
5. Portar os sinais do `osint.fish` (egress light, preflight) como capability SECURITY
   do runtime — mantendo o scope-gate.

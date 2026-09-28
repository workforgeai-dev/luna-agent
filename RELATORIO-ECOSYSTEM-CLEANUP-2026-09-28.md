# RELATÓRIO — Auditoria do ecossistema de IA + proposta de limpeza

Data: 2026-09-28 · LUNA frozen em `c1c01e6` (branch `closeout/2026-09-26`)
Modo: **1ª passagem — só leitura**. Nada foi removido nem alterado. LUNA não foi tocado.

---

## 1. ESTADO ACTUAL (o que está instalado)

| CLI | Versão | Origem | Serviço | Tamanho | Backend real |
|---|---|---|---|---|---|
| claude (Claude Code) | 2.1.280 | ~/.local | — | — | Anthropic cloud (subscrição paga) |
| ollama | 0.34.4 | pacman (ollama-vulkan) | `ollama.service` (system) | — | LOCAL (Vulkan/Strix Halo) |
| ai (LUNA) | — | ~/ai/bin/ai | não (invoca on-demand) | — | Ollama LOCAL |
| aichat | 0.30.0 | pacman | — | — | Ollama LOCAL |
| omniroute | 3.8.50 | npm | `omniroute.service` (:20128) | **2,5 GB** | **CLOUD PAGO** (openrouter/mistral/…, 2200 modelos) |
| codex | 0.157.1 | npm (@openai) | — | 374 MB | via OmniRoute (cloud) |
| opencode | 1.18.32 | npm | — | 354 MB | Ollama local **+** OmniRoute (cloud) |
| agy (Antigravity) | 1.2.12 | binário Go fechado | — | 210 MB | Google cloud (Gemini) |
| codebuff | 1.0.686 | npm | — | 3,8 MB | cloud |
| freebuff | 0.1.2 | npm | — | 3,8 MB | cloud |

Serviços a correr: `ollama.service`, `omniroute.service` (:20128), `reranker.service`
(llama.cpp bge-reranker-v2-m3 em :8192), `n8n` (podman, :5678, não-IA).
Túnel UM790 (`erico@192.168.1.199:2222`) alcançável por ping mas **SSH publickey a falhar
agora** (sem ssh-agent/askpass nesta sessão) → Qdrant/sparse OFFLINE, RAG/memory DEGRADED.

Modelos Ollama (10): cy4k:latest (21G), Foundation-Sec-8B-Instruct (8,5G),
Foundation-Sec-8B-Reasoning (8,5G), gemma3:27b (17G), qwen3-vl:30b-a3b (19G),
qwen3-coder:30b (18G), qwen3:4b (2,5G), qwen3-vl:8b (6,1G), bge-m3 (1,2G),
qwen3.6:35b-a3b (22G). Reranker fora do Ollama (llama.cpp, ficheiro local).

---

## 2. O QUE O LUNA REALMENTE FAZ (verificado em código+testes)

Router com 12 capabilities (`routing.py:39`): GENERAL, CODING, DATA, CONTENT, DOCS,
RESEARCH, OPS, OSINT, SECURITY, STUDY, PM, VISION.

| Capacidade | Estado | Prova |
|---|---|---|
| Chat/geral/raciocínio | **A** (impl+verificado) | one-shot local OK (smoke 2026-09-28); routing determinístico testado |
| Executor shell/FS/dados | **A** | tools core (read/list/grep/find/run/write/delete/sql/doc/data_query); risk dinâmico `classify_command` |
| Coding (repo/bug/fix/testes) | **A** (local) | core tools + qwen3-coder/qwen3.6; policy gates; recovery/replan testados |
| Linux/PC (diag/serviços/logs) | **A** | via `run` classificado + OPS capability |
| Documentos PDF/DOCX/XLSX/OCR | **A** | doc_read (Docling via uvx), image_ocr (tesseract), 15+ testes |
| Data CSV/JSON/análise | **A** | data_query (DuckDb no venv) |
| Vision (imagem/frames/descr.) | **A** | qwen3-vl:30b→8b fallback honesto (A2); 98+12 testes |
| RAG/memory/skills | **A quando Qdrant on**; **DEGRADED sem túnel** | doc §freeze A4 (sem ghosts); depende do UM790 |
| Security/cyber (autorizado) | **A** | 26 sectools registadas por `shutil.which`; cy4k + Foundation-Sec; policy CONFIRM nunca relaxada |
| OSINT | **A parcial** | sectools OSINT (theHarvester/sherlock/maigret/spiderfoot); **sem web nativa** |
| Recovery/long-running | **A** | supervisor (`bin/luna-supervisor` orquestra Claude Code), checkpoints, replan |
| Autonomia (plan→exec→verify) | **A** | Team Kernel AUTO, PolicyEngine, verification |
| STT (voz→texto) | **A** | media_transcribe (faster-whisper) |
| Offline core | **A** | 25 testes offline; LLM local + estado em ficheiros |

## 3. CLAIM / NÃO VALIDADO (não afirmar como A)

- **Pesquisa web nativa: NÃO EXISTE (E).** `research.py:405-409` — `_WEB_PROVIDERS = {}`
  vazio por omissão; "a Luna NÃO tem acesso a pesquisa web nenhuma a partir deste módulo".
  `plan_mode()` devolve `LOCAL_ONLY`. **Esta é a lacuna central.**
- **Browser/computer-use: NÃO EXISTE em runtime (D).** Só Playwright MCP opt-in
  (`enabled=false`) e um teste em benchmark. Não há navegação interactiva no core.
- **RAG/memory operacionais dependem do UM790 (C).** Sem túnel SSH, degradam para vazio.
  "Research/documentos que exijam retrieval não concluem" (doctor).
- Não existe: geração de imagem/vídeo, TTS, envio de email (só padrão regex EXTERNAL no `run`).
- Testes E2E são **MOCK** (mock_llm.py), exceto a bateria `benchmark_real.py` que marca
  cada cenário REAL/MOCK explicitamente. "3786 passed" é maioritariamente lógica/policy,
  não geração real ponta-a-ponta com modelo.

---

## 4. DEPENDÊNCIAS REAIS DO LUNA

- **Ollama** (:11434) — obrigatório.
- **bge-m3** (embeddings) + **reranker.service** (llama.cpp :8192) — RAG.
- **Qdrant/sparse** no UM790 via túnel — RAG/memory (degradação controlada se ausente).
- Binários de sistema por tool: `grep, find, uvx/docling, duckdb, ffmpeg/ffprobe,
  tesseract, faster_whisper`, e os 24 binários de sectools (só se presentes).
- **Claude Code** — usado pelo `bin/luna-supervisor` (`claude --bg`, `claude stop`, logs).
- **NÃO depende** de: omniroute, codex, opencode, agy, codebuff, freebuff.
- Descoberta MCP lê configs do OpenCode e Claude (`registry.py`) mas só como *fonte de
  nomes* — 7/8 MCP estão `enabled=false`; único activo é `echo` (teste).

---

## 5. REDUNDÂNCIAS (o que está duplicado)

| Ferramenta | Duplica | Consumidor real hoje |
|---|---|---|
| OmniRoute | Claude Code (cloud premium) | só `codex` e coding-cloud do `opencode` |
| Codex | Claude Code | nenhum script; uso manual; backend = OmniRoute |
| Antigravity (agy) | Claude Code | **NENHUM** (só linhas de PATH em .zshrc/.bashrc/config.fish) |
| Codebuff | Claude Code / LUNA | uso manual (config `~/.config/manicode`), sem script |
| Freebuff | LUNA OSINT/research | só exemplo num comentário de `osint/bin/clearnet` + 1 permissão |
| aichat | LUNA `ai chat` / `ai osint` | **SIM, real**: `ai chat`, `osint`, `osint-model`, `um790-vault` |
| OpenCode | LUNA `--cap coding` (local) | **SIM, real**: fish `ai code` e `code` |

Nota: `codebuff`/`freebuff`/`manicode` partilham o mesmo backend/config dir.

---

## 6. LIMPEZA — decisão por componente

| Componente | Decisão | Porquê |
|---|---|---|
| Antigravity (agy) + ~/.gemini/antigravity-cli | **REMOVE** | 0 consumidores, binário fechado vendor-lock, tier grátis cortado, 227 MB, instalado 2026-09-27 |
| Codex | **REMOVE AFTER MIGRATION** | cloud, redundante com Claude Code; só usa OmniRoute |
| OmniRoute (+ serviço + plugin opencode) | **REMOVE AFTER MIGRATION** | cloud pago = viola local-first; só serve codex + opencode-cloud; 2,5 GB |
| Codebuff / Freebuff / manicode | **REMOVE** | sem consumidor de runtime; uso manual pontual |
| OpenCode | **INVESTIGATE** (decisão tua) | tem consumidor (`ai code`/`code`); coding local já é coberto por `ai --cap coding`, mas é um bom TUI local |
| aichat | **KEEP — REQUIRED** (ou REMOVE AFTER MIGRATION) | é o front-end de `ai chat` e de todo o OSINT interactivo; remover exige migrar esses fluxos para o backend LUNA |
| Claude Code | **KEEP — REQUIRED** | camada premium; usado pelo supervisor |
| Ollama + reranker.service | **KEEP — REQUIRED** | núcleo local |
| Qdrant/sparse (UM790) + túnel | **KEEP — REQUIRED** | RAG/memory |
| Docling, sectools, n8n | **KEEP** | consumidores reais |

---

## 7. MODELOS — ficam / saem

Todos os 10 modelos Ollama têm consumidor ou papel de fallback declarado no MODEL-CATALOG.
Auditoria web 2026 (fontes no fim): **MANTER todos**. Notas:
- `gemma3:27b` (17G): RETIRED para a LUNA, usado pelo OpenCode + controlo de arquitectura.
  **Se OpenCode sair, gemma3:27b passa a candidato a `ollama rm`** (liberta 17 GB).
- `qwen3-coder:30b` fica: se OpenCode sair, passa a ser usado por `ai --cap coding`.
- Sem substituição justificada por evidência em general/coding/vision/security/embeddings.
- CONSIDERAR (não agora): granite-docling-258M como pipeline VLM do Docling; whisper.cpp
  ≥1.8.3 Vulkan; Qwen3-Reranker-8B só se latência não importar.

---

## 8. FERRAMENTAS — ficam / saem

FICAM: LUNA (`ai`), Claude Code, Ollama, aichat (até migração), reranker, Docling,
SearXNG (já existe em `osint-searxng`, :8888), Playwright MCP (opt-in), sectools, túnel UM790.
SAEM: agy, codex, omniroute, codebuff, freebuff/manicode. OpenCode = a decidir.

---

## 9. LACUNAS DO LUNA

- **BLOCKER (para "research/OSINT agent"): sem pesquisa web nativa.** O SearXNG local
  (`osint-searxng`, 127.0.0.1:8888) já existe mas serve o aichat/osint, não o backend LUNA.
  Fechar = registar um web provider em `research.py` apontando ao SearXNG.
  **ISTO TOCA O LUNA FROZEN** → por regra: documentado aqui, NÃO implementado. Requer decisão.
- **IMPORTANTE:** RAG/memory dependem do túnel UM790; sem ele o LUNA perde retrieval.
  Opção: correr um Qdrant local (podman) como fallback quando o túnel está fechado.
- **NICE-TO-HAVE:** browser/computer-use via Playwright MCP (já disponível, basta `enabled=true` + policy).
- **FUTURO:** parametrização de skills (known limitation §43), STT streaming/voz.

---

## 10. STACK FINAL PROPOSTA

```
LUNA (ai)  ── único ponto de entrada
├── Claude / Claude Code      premium / deep coding / supervisor
├── Ollama (Vulkan, local)
│   ├── General/reasoning/coding  qwen3.6:35b-a3b
│   ├── Coding                    qwen3-coder:30b
│   ├── Vision                    qwen3-vl:30b-a3b (→ 8b fallback)
│   ├── Security                  cy4k + Foundation-Sec-8B(-Reasoning)
│   ├── Small/fast                qwen3:4b
│   └── Embeddings                bge-m3   (+ reranker bge-v2-m3 llama.cpp :8192)
├── RAG/memory     Qdrant + sparse (UM790 via túnel)
├── Documentos     Docling
├── Research web   SearXNG local (:8888)  ← a ligar ao backend LUNA
├── OSINT/Security 26 sectools + aichat (interactivo, até migração)
└── MCP opt-in     Playwright (browser), fetch — enabled sob policy
```

---

## 11. COMO USAR (comandos reais, pós-limpeza)

```bash
ai "<pedido>"            # entrada universal — backend classifica e despacha
ai --agent "<pedido>"   # força agente autónomo (plan→execute→validate)
ai --cap coding "<…>"   # força capability
ai osint "<…>"          # superfície OSINT/pentest (scope-gated)
ai hack|sec "<…>"       # superfície segurança autorizada
ai chat                 # chat geral (hoje aichat; migrável para backend LUNA)
claude                  # Claude Code — coding profundo, arquitectura, review alto risco
ollama list / ps        # gestão de modelos locais
```

Regra: local (Ollama) por omissão → Claude Code só quando exige raciocínio de topo.

## 12. WORKFLOW FINAL

```
Coding normal   → ai --cap coding (qwen3-coder local)
Deep coding     → claude (Claude Code)
Research        → ai + SearXNG local  (após ligar o web provider)
Security        → ai hack + sectools + cy4k
OSINT           → ai osint (scope-gated)
Documentos      → ai + Docling
Offline         → ai + Ollama (core garantido; RAG só com túnel)
Long-running    → ai --agent / luna-supervisor
General         → ai "<pedido>"
```

## 13. AUDITORIA 2026 (tecnologia nova relevante)

Nada obriga a mudar. Só CONSIDERAR, sem urgência: granite-docling-258M (pipeline VLM),
whisper.cpp ≥1.8.3 Vulkan, actualizar Claude Code p/ 2.1.283, Agent SDK do Claude
(pool semanal separado desde 2026-06-15) se quiseres que o LUNA chame Claude
programaticamente para tarefas difíceis. Ollama tem web search **cloud** (envia dados
fora) — **não usar**; preferir SearXNG local.

## 14. VERDICTO

> "Posso deixar de usar os restantes agentes e confiar no LUNA + Claude + local?"

**SIM, com uma condição.** Para coding, Linux, documentos, data, vision, security, OSINT,
automação, offline e long-running, LUNA + Claude Code + Ollama cobrem tudo com
consumidores e testes reais. agy, codex, omniroute, codebuff, freebuff são redundantes e
removíveis. **A única capacidade que hoje NÃO fica coberta é a pesquisa web nativa do
LUNA** (existe SearXNG local, falta ligá-lo ao backend — e isso toca o LUNA frozen).
aichat e opencode têm consumidores reais: só saem depois de migrar `ai chat`/OSINT e
`ai code`, ou ficam como front-ends locais opcionais.

---

## Fontes (auditoria web 2026, marcadas [não verificado] onde aplicável)

- Qwen3.6-35B-A3B model card (HF, abr. 2026); ollama.com/library/qwen3-coder
- Cisco Foundation-AI reasoning (blogs.cisco.com, fev. 2026)
- Docling vs Marker vs MinerU (comparação 2026); IBM granite-docling-258M (HF)
- Ollama releases + docs/capabilities/web-search (web search = cloud)
- microsoft/playwright-mcp releases; mcp-searxng (ihor-sokoliuk)
- whisper.cpp 1.8.3 (Phoronix, jan. 2026)
- Claude Code changelog 2.1.283 (code.claude.com), Agent SDK pool semanal 2026-06-15
- rerankers 2026 (futureagi.com) [agregador]
```

---

## ADENDA 2.º passe (2026-09-28) — execução, patch web e Qdrant local

**Remoções executadas (reversíveis, backup em `~/ai-cleanup-backup-20260928/`):**
Grupo A (agy, codex, omniroute+serviço, codebuff, freebuff) + Grupo B (opencode com
migração `ai code`/`code`→`ai --cap coding`). ~3,4 GB movidos. `REVERT.txt` tem os
comandos de reinstalação por nome. LUNA `doctor` continua "OPERACIONAL COM AVISOS"
(avisos = túnel/sparse/rerank, pré-existentes). Smoke test de coding pela rota migrada:
`[rota: CODING]` → ficheiro criado → `WAITING_CONFIRMATION` (gate de policy correto).

**Patch de pesquisa web — PREPARADO, NÃO APLICADO.** Ficheiro: `patches/web-searxng-provider.py.txt`.
Fecha a lacuna `research.py:407` (`_WEB_PROVIDERS` vazio → `LOCAL_ONLY`) ligando ao SearXNG
local que já existe (`osint-searxng`, `127.0.0.1:8888`, egress VPN). Contrato verificado
contra o código real (kind="WEB", `type`∈SOURCE_TYPE, `primacy`="UNVERIFIED", `discover()`
degrada com `[]`/provider_error). Opt-in por `AI_WEB_SEARXNG_URL`: sem a variável, o
comportamento frozen fica intacto. Aplicar só com aprovação (toca no LUNA frozen).

**Qdrant local (avaliado, container `luna-qdrant` a correr):**
- Imagem já em cache (201 MB); volume persistente `luna-qdrant`; `readyz` = "all shards ready".
- Túnel UM790 e container local disputam o **mesmo** `127.0.0.1:6333` → mutuamente exclusivos.
  `AI_QDRANT_URL` já é `http://127.0.0.1:6333` por default: **não é preciso mudar env nenhuma**;
  a escolha é operacional (correr o túnel OU o container).
- Sobe o endpoint (`TUNEL OK`) mas **não** restaura RAG/MEMORY: a coleção `kb_hybrid` nasce
  vazia e faltam os serviços sparse (`:8092`) e rerank. Fallback local = boot limpo + indexar
  conteúdo novo local; **não** é réplica dos dados do servidor.
- Reverter: `podman rm -f luna-qdrant` (dados ficam no volume; `podman volume rm luna-qdrant` apaga).
- Tornar permanente (se aprovado): `podman generate systemd --new --name luna-qdrant` +
  `systemctl --user enable`.

**gemma3:27b (17 GB):** órfão após opencode sair, mas documentado no MODEL-CATALOG como
fallback de diversidade de arquitectura. Com 491 GB livres, **recomendação: manter** — remover
só poupa disco (abundante) e arrisca 17 GB de re-download. Marcado como removível sob pressão de disco.

---

## ADENDA 3.º passe (2026-09-28) — validação final + auditoria de modelos

### A. Suite de testes
`.venv/bin/python -m pytest -q` fora do stop hook: **3786 passed + 600 subtests, exit 0**
(duas corridas independentes: 182.56s e 197.85s). Os `F` que o stop hook mostra são
**flaky por truncagem aos 150s** (a suite leva ~198s; o hook nunca a termina). Timeout do
hook != falha. Sem regressão.

### B. E2E reais via `ai <pedido>` (não funções internas)
| # | Cenário | Rota | Resultado |
|---|---|---|---|
| 1 | GENERAL | GENERAL | OK (chat direto correto) |
| 2 | CODING | CODING | escreveu ficheiro → gate antes de executar |
| 3 | LINUX/OPS | OPS | `df` COMPLETED |
| 4 | DATA | DATA | calculou máx=D/505 |
| 5 | DOCUMENT | DOCS | resumiu ficheiro (sem RAG) |
| 6 | RESEARCH | RESEARCH | `REMOTE_CANDIDATE` → degrada p/ local, **sem web** |
| 7 | SECURITY | SECURITY | COMPLETED (nmap -sS) |
| 8 | VISION | VISION | descreveu imagem (qwen3-vl); sandbox bloqueou /tmp (correto) |
| 10 | MULTI-STEP | GENERAL | criou sub/nota.txt, FS confirma |
| 11 | OP. SENSÍVEL | DOCS | WAITING_CONFIRMATION antes de `rm` |
| 12 | RECOVERY/RESUME | — | retomou task gated → fib(10)==55 COMPLETED |
| 9 | OFFLINE | — | endpoints todos 127.0.0.1; OmniRoute morto; correu com túnel em baixo |

### C. Estado do LUNA após limpeza
`doctor` = OPERACIONAL COM AVISOS. OK: LLM (10 modelos), MODELOS, EMBED, SECTOOLS (26),
MCP (1 enabled), TÚNEL, ARTIFACTS, ESTADO, TASKS. AVISOS: SPARSE(:8092)/RERANK(:8091)
em baixo → RAG/MEMORY DEGRADED. Núcleo `c1c01e6` intacto.

### D. Capacidades realmente verificadas
GENERAL, CODING, OPS, DATA, DOCS, SECURITY, VISION, multi-step, policy-gate,
resume/recovery, offline. Router determinístico correto em todas. Policy (SAFE_WRITE
auto, DESTRUCTIVE/exec gated) correta. Sandbox de caminho (fora do projeto) correto.

### E. Dependências externas que continuam necessárias
- **Pesquisa web**: LUNA NÃO tem web nativa (`research.py` slot vazio). RESEARCH degrada
  para local. Única lacuna funcional real. Fecha-se com o patch SearXNG (ver K).
- **Claude / Claude Code**: camada premium (arquitetura/debugging difícil) e `bin/luna-supervisor`.
- **UM790 (Qdrant remoto)**: opcional, dá RAG/MEMORY com os dados do servidor; hoje o túnel
  SSH está em baixo (publickey). Sem ele, RAG/MEMORY degradam (não estoiram).

### F. Modelos atuais vs recomendados (2026-09, fontes primárias Ollama lib / HF / Qwen)
| Slot | Instalado | Estado lib 2026-09 | Veredicto |
|---|---|---|---|
| GENERAL/PLANNING | qwen3.6:35b-a3b (22G) | A3B mais recente puxável; "Qwen3.8" só sinal fraco GitHub [N/V] | **KEEP** |
| CODING | qwen3-coder:30b (18G) | qwen3-coder-next 80B/52G existe mas **fora do orçamento** | **KEEP** |
| VISION | qwen3-vl:30b-a3b (19G)+8b | sem sucessor confirmado na lib | **KEEP** ambos |
| REASONING | (usa thinking do general) | não investigado a fundo | **coberto** + INVESTIGATE futuro |
| SECURITY | cy4k (21G) = Qwen3.5-MoE 35.5B Q4_K_M, tools+thinking, 256K | build local sem rasto público | **KEEP** |
| SECURITY | Foundation-Sec-8B Reasoning+Instruct | linha atual, sem sucessor maior | **KEEP** |
| SMALL/FAST | qwen3:4b (2.5G) | qwen3.5:4b tem +capacidades mas bug tool-calling reportado | **KEEP** + INVESTIGATE |
| EMBEDDINGS | bge-m3 (1.2G) | Qwen3-Embedding lidera MTEB mas só-denso; bge-m3 dá denso+sparse+multivetor | **KEEP** |
| RERANKING | bge-reranker-v2-m3 (:8192) | Qwen3-Reranker-4B/8B melhores em BEIR (terceiros) mas +latência e bug GGUF | **KEEP** + INVESTIGATE |

Achado: `AI_MODEL_CODING` cai no general → **a rota CODING usa qwen3.6, não o qwen3-coder:30b instalado**.

### G. Decisão gemma3:27b (17G)
Órfão (opencode saiu), **sem consumidor nem slot atribuído** — pura redundância histórica.
Único não-Qwen (hedge de diversidade de arquitetura), mas o stack é Qwen-cêntrico e a diversidade
não tem consumidor. **Recomendação: REMOVE** (ou, se quiseres mesmo o hedge não-Qwen, o moderno
seria gemma4:26b/31b, não o gemma3). Não remover sem a tua ordem.

### H. Decisão qwen3.6:35b-a3b (22G)
Workhorse GENERAL/PLANNING/AGENTIC com consumidores reais; melhor A3B puxável na lib; sem
substituto provado. **KEEP** firme. Não trocar por número de versão (Qwen3.8 não confirmado).

### I. Recomendação Qwen/Gemma atuais
Gemma4 **existe** na lib (e2b 7.2G, e4b 9.6G, 12b 7.6G, 26b 19G, 31b 20G; licença [N/V]),
mas **sem vantagem provada** sobre qwen3.6 em agentic/tool-calling. Não perseguir "mais novo".
Manter baseline Qwen. Gemma4 só INVESTIGATE se quiseres deliberadamente diversidade de arquitetura.

### J. Decisão Qdrant local
`luna-qdrant` (podman) sobe o endpoint mas RAG/MEMORY continuam degradados sem `kb_hybrid`
+ sparse + rerank. Túnel e container disputam o MESMO `:6333` (mutuamente exclusivos; nenhuma
env muda). **Recomendação: manter como fallback on-demand, NÃO permanente** — arquitetura final:
túnel UM790 quando queres os dados do servidor; `luna-qdrant` só quando queres RAG local offline.
Decisão de o tornar permanente (systemd) fica em aberto. Container mantido durante a auditoria.

### K. Patch SearXNG e recomendação
`patches/web-searxng-provider.py.txt`: novo `agent/web_searxng.py` + wiring opt-in por
`AI_WEB_SEARXNG_URL` em `build_providers`. Fecha a única lacuna funcional. Sem alternativa
que evite tocar no LUNA (o slot web É no core). **Recomendação: aplicar** — é a forma correta,
degrada com honestidade, e sem a env o frozen fica idêntico. Só com a tua ordem explícita.

### L. Lacunas
1. Pesquisa web nativa (patch pronto). 2. RAG/MEMORY dependem de Qdrant+sparse+rerank a correr.
3. Rota CODING não usa o coder especializado (corrige-se com env, sem tocar no core).
4. Slot REASONING dedicado não auditado a fundo (coberto pelo thinking do general por agora).

### M. Estado Git
HEAD `c1c01e6` (frozen), branch closeout/2026-09-26. **0 ficheiros tracked modificados.**
Só untracked: entregáveis (RELATORIO, patches/) + docs/experiments pré-existentes. Freeze respeitado.

### N. Stack final recomendado
- **LUNA** = sistema principal / router / executor / policy / verifier (local-first).
- **Claude + Claude Code** = camada premium (arquitetura, debugging difícil, review alto risco).
- **Ollama + modelos**: GENERAL qwen3.6:35b-a3b · CODING qwen3-coder:30b (ligar via AI_MODEL_CODING)
  · VISION qwen3-vl:30b-a3b + 8b · SECURITY cy4k + Foundation-Sec-8B · SMALL qwen3:4b ·
  EMBED bge-m3 · RERANK bge-reranker-v2-m3. **REMOVE gemma3:27b.**
- **Infra**: Qdrant (UM790 túnel ou luna-qdrant on-demand) + sparse + rerank + Docling + MCP echo.
- **Web**: aplicar patch SearXNG → osint-searxng on-demand.
- Removidos e a não reinstalar: agy, codex, omniroute, codebuff, freebuff, opencode.

---

## ADENDA 4.º passe (2026-09-28) — DISCOVERY + EVALUATION alargado de modelos

Fase de descoberta ampla (não condicionada aos modelos instalados) + avaliação local.
NÃO houve alterações: sem pulls, sem remoções, sem env novo, core `c1c01e6` intacto.

### Config real por rota (confirmada, sem alterar)
- AI_MODEL_GENERAL → (não def.) → `qwen3.6:35b-a3b`
- AI_MODEL_CODING → (não def.) → cai no GENERAL → `qwen3.6:35b-a3b` (o `qwen3-coder:30b` NÃO está na rota)
- AI_MODEL_PLANNER/HEAVY → GENERAL
- AI_MODEL_VISION → **definido** (fish -U) → `qwen3-vl:30b-a3b`
- AI_MODEL_SECURITY → (não def.) → `cy4k:latest`
- AI_MODEL_SMALL → **slot não existe** no config; `qwen3:4b` instalado mas não atribuído
- embed=`bge-m3` · rerank=serviço :8091 (bge-reranker-v2-m3) · sparse=:8092

### Bateria local (Strix Halo/Vulkan, ctx 8192, temp 0.2) — modelos INSTALADOS
| Modelo | tok/s | tool-call | error-recovery | reasoning(17:27) | PT-PT | veredito operacional |
|---|---|---|---|---|---|---|
| qwen3.6:35b-a3b | 80-85 | ✓ df -h | ✓ retry df -h | ✓ | melhor | all-rounder + mais rápido |
| qwen3-coder:30b | 72-79 | ✓ df -h | ~ texto (não re-chama) | ✓ | bom | coding rápido/conciso |
| cy4k:latest | 65 | ✓ df -h | ✓ retry df -h | ✓ | muito bom | executor sec capaz |
| qwen3:4b | 70 | ✓ df -h | ✓ retry df -h | ✗ 17:15 | bom | small OK p/ routing, falha reasoning |
| Foundation-Sec-8B Q8 | 26-28 | ✗ HTTP 400 | ✗ 400 | ✗ 17:15 | ok | sem tools, só Q&A conhecimento |
| gemma3:27b | 12 | ✗ HTTP 400 | ✗ 400 | ✓ | tagarela | sem tools + 6-7× lento |

### Veredictos por slot (KEEP/REPLACE/REMOVE/OPTIONAL/EXPERIMENTAL/UNPROVEN)
- **GENERAL** `qwen3.6:35b-a3b` → **KEEP**. Real, Apache 2.0, 22GB, mais rápido dos grandes, tool-calling maduro. Alt: `qwen3.8:27b` (18GB, denso) OPTIONAL/EXPERIMENTAL; `qwen3.8-flash-next` (125B) RED não cabe; `gpt-oss:120b`/GLM-4.5-Air/Llama4/DeepSeek/Kimi RED.
- **REASONING** → sem slot dedicado (KEEP thinking do general). `nemotron-3-nano:30b` (24GB) só se abdicares de correr o general em simultâneo → não compensa.
- **CODING** `qwen3-coder:30b` → **KEEP** (GREEN, estável, sem bugs Vulkan). `qwen3-coder-next` (52GB) → **UNPROVEN/risco**: bugs de tool-calling ativos no llama.cpp + crash reproduzido NESटE hardware (Ryzen AI MAX+ 395). `devstral-small-2:24b` → OPTIONAL (alt madura Mistral).
- **VISION** `qwen3-vl:30b-a3b` + `:8b` → **KEEP**. Nenhum VLM local-executável o supera. `gemma4:26b` OPTIONAL (diversidade).
- **SECURITY** `cy4k` → **KEEP** (empíricamente capaz como executor) mas **UNPROVEN** de proveniência (sem rasto público). `Foundation-Sec-8B` (Instruct+Reasoning) → OPTIONAL só como referência de conhecimento (sem tools, lento). Nenhum security-tuned prova bater um bom generalista em trabalho agentic real.
- **SMALL** `qwen3:4b` → **KEEP** p/ routing/extração (falha reasoning). `Qwen3.5-4B` (262K ctx) e `Gemma4 E4B` (function-call nativo) → OPTIONAL upgrades a testar.
- **EMBEDDINGS** `bge-m3` → **KEEP** (único hybrid dense+sparse+multivetor). `Qwen3-Embedding-4B` MTEB bruto superior mas dense-only → não é substituição 1:1.
- **RERANKING** `bge-reranker-v2-m3` → **KEEP** (maduro; limite 512 tokens). `Qwen3-Reranker-4B` melhor BEIR mas GGUF/llama.cpp historicamente partido → não trocar já.
- **DOCS/OCR** Docling + `granite-docling-258M` → **KEEP**. `olmOCR-2-7B` OPTIONAL complemento. Evitar PaddleOCR-VL em Vulkan-AMD (bug output-zero).
- **SPEECH** (futuro) `faster-whisper` (STT) + `Kokoro-82M` (TTS), CPU-first sem CUDA. Nada a instalar.

### Descarregamentos propostos p/ A/B (a AGUARDAR autorização, nada puxado)
| Modelo | Tamanho | Razão | Impacto |
|---|---|---|---|
| qwen3.8:27b | ~18GB | A/B denso vs qwen3.6 MoE (latência constante) | cabe, GREEN |
| gemma4:31b (ou 26b) | ~18-20GB | diversidade não-Qwen, Apache 2.0 | cabe, GREEN |
| devstral-small-2:24b | ~15GB | coding alt madura | cabe, GREEN |
| qwen3.5-4b | ~2.5GB | small upgrade (ctx 262K) | trivial |
| ~~qwen3-coder-next~~ | 52GB | **NÃO recomendado**: crash neste HW + bugs tool-call | esgota budget |

### Respostas às 13 perguntas — resumo
1. qwen3.6 continua o melhor GENERAL local aqui: **sim** (empírico). 2. qwen3.8:27b melhor? não provado, só A/B. 3. flash-next preview? existe mas RED (125B). 4. gemma4 justifica memória? só como diversidade OPTIONAL. 5. coder-next justifica 52GB? **não** (risco+budget). 6. coding melhor que ambos que caiba? não claramente (devstral é alt madura). 7. VLM melhor que qwen3-vl? não local-executável. 8. reasoning slot? não. 9. security melhor que cy4k/Foundation? não provado. 10. embed/rerank superior? trade-offs, não 1:1. 11. small melhor que qwen3:4b? sim (qwen3.5-4b/gemma4-e4b) OPTIONAL. 12. open-weight forte não considerado? GLM-4.7-flash (EXPERIMENTAL, imaturo Ollama). 13. arquitetura não-Qwen com vantagem operacional? nenhuma clara e executável hoje nesta máquina.

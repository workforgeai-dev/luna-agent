# RELATORIO — NEXT GENERATION LOCAL AI WORKSTATION

Data: 2026-09-18 · Executor: sessão Codebuff (Buffy) sobre o FROZEN CORE intacto
Missão: universalizar a plataforma em 9 superfícies (`ai code content data docs
research ops osint hack`) com UM cérebro/orquestrador, dois nós de computação e
fila de jobs — **sem reescrever o que já está provado**.

---

## 0. Execução (§42)

```
AUDIT ✓ → DISCOVER ✓ → RESEARCH ✓ → IMPLEMENT ✓ → TEST ✓ → ADVERSARIAL ✓
→ DOCUMENT ✓   (BENCHMARK de modelos novos: pendente hardware real — ver §Gaps)
```

Restrição de ambiente assumida e contornada: **esta sessão correu numa
network namespace sandbox** (só `lo`+veth; 192.168.0.0/16 e 127.0.0.1:11434
inalcançáveis por topologia — o mesmo fenómeno documentado em
`DOCS/UM790-CHECKLIST.md`). Consequência: Ollama host e UM790 não eram
alcançáveis daqui; todos os caminhos dependentes de LLM foram validados com
stubs (padrão já usado pelos testes da plataforma) e os benchmarks reais
ficam em scripts prontos a correr no host.

---

## 1. FINAL ARCHITECTURE

```
                    ┌──────────────────────────────────────────┐
   superfícies      │              FROZEN CORE (agent/)         │
  ┌────────┐        │  routing.py  → 1 router (capabilities)    │
  │ ai     │────────▶│  broker.py   → 1 orquestrador (plan)      │
  │ code   │────────▶│  policy.py   → 1 policy (risco)           │
  │ content│────────▶│  taskmanager.py → 1 task system           │
  │ data   │────────▶│  memory/RAG/documents → 1 mem + 1 RAG     │
  │ docs   │────────▶│  mcp.py      → 1 MCP layer                │
  │ research│───────▶│  validation.py → 1 validação             │
  │ ops    │────────▶│  artifacts.py → 1 artifact system         │
  │ osint  │────────▶│  jobs.py (NOVO) → 1 fila de background    │
  │ hack   │────────▶└───────────────┬──────────────────────────┘
  └────────┘                         │ placement
                          ┌──────────┴──────────┐
                          ▼                     ▼
                    LAPTOP (Strix Halo)    UM790 (ponte existente)
                    chat/reasoning/coding  RAG/rerank/batch/inference
                    vision/latency baixa   MEDIA WORKER (ComfyUI backend)
```

- **NOVO no core**: `agent/jobs.py` (fila), `agent/mediatools.py` (3 tools),
  `agent/catalog.py` (catálogo), `model_media` slot (config), CONTENT+OPS no
  router, `exec_class` no broker, 6 superfícies em `bin/`. Tudo ADITIVO —
  nenhum ficheiro frozen reescrito (routing/broker evoluíram por missão explícita §11/§22).
- **NÃO criado**: nove backends, nove memórias, nove policies, segunda vector DB,
  nova ponte UM790, cloud dependencies.

## 2. SURFACES (§43)

| Comando | Capability | Placement/validação broker | Ficheiro |
|---|---|---|---|
| `ai "..."` | auto-routing entre todas | dinâmico | `bin/ai` (existente) |
| `code "..."` | CODING | LOCAL | `bin/code` (NOVO) |
| `content "..."` | CONTENT | REMOTE_CANDIDATE · **exec_class=MEDIA** | `bin/content` (NOVO) |
| `data "..."` | DATA | LOCAL | `bin/data` (NOVO) |
| `docs "..."` | DOCS | LOCAL | `bin/docs` (NOVO) |
| `research "..."` | RESEARCH | REMOTE_CANDIDATE (DEEP) | `bin/research` (NOVO) |
| `ops "..."` | OPS | LOCAL | `bin/ops` (NOVO) |
| `osint "..."` | OSINT | REMOTE_CANDIDATE · DEEP reforçado | `bin/osint` (existente) |
| `hack "..."` | SECURITY | LOCAL · DEEP reforçado | `bin/hack` (existente) |

Todas partilham o MESMO backend; `*_surface.sh` é um template de 40 linhas.
Subcomandos de gestão (doctor/task/job/memory/documents/mcp) passam por
qualquer superfície.

## 3. ROUTER 2.0 (§1/§2/§4/§5/§7/§11)

Novas capabilities: **CONTENT** (image/video/audio/speech/TTS/STT/3D/design),
**OPS** (Linux/systemd/containers/rede/diagnóstico). Aliases de compatibilidade:
`WEB→CODING`, `LINUX→OPS`, `OFFICE→DOCUMENTS→DOCS`.

Ciclos PROBLEMA→EVIDÊNCIA→MUDANÇA→TESTE→RESULTADO (formato §44):

1. **P**: um site era `WEB`, não CODE (missão §2 diz o contrário).
   **E**: `_WEB` regex com "site/website/landing"; test_golden `GW-01` fixava WEB.
   **M**: sinais web movidos para `_CODING`; WEB fica alias; testes actualizados.
   **T**: pytest test_workstation/test_capabilities/golden; bateria A-section.
   **R**: `ai "cria um site"` → CODING ✓ (0.1ms, determinístico).
2. **P**: Excel tinha rota única OFFICE — missão §4 exige docs|data por intenção.
   **E**: `_OFFICE` apanhava "analisa este XLSX".
   **M**: formato (excel/xlsx/planilha) → DOCS; sinais analíticos (`_DATA_ANALYTIC`)
   promovem a DATA com desempate explícito no `route()`.
   **T**: 4 vectores de disambiguation em test_nextgen + regressões battery.
   **R**: "analisa este Excel"→DATA · "formata esta planilha"→DOCS ·
   "qual é a fórmula do pivot?"→DOCS ✓.
3. **P**: media não tinha domínio — "gera um vídeo" caía em VISION/GENERAL.
   **E**: smoke test: 3 falhas antes da evolução (imagens?, transcri*, \s).
   **M**: `_CONTENT` com media nouns, verbos de criação, TTS/STT, 3D, manequins
   de tool (comfyui/whisper/flux/wan/ltx); menção nua a "vídeo" → CONTENT (§17).
   **T**: 6 vectores content + híbridos (relatório→site+vídeo) ✓.
   **R**: "analisa este vídeo e diz-me o que acontece aos 04:32" → CONTENT.
4. **P**: BUG real de precisão pt: `imagens?` nunca casa "imagem" (-em ≠ -en).
   **E**: `re.search` standalone: False.
   **M**: `imag(?:em|ens)` (e `paisag(?:em|ens)`, `thumbnails?`).
   **T/R**: "cria uma imagem" → CONTENT ✓ (regression test fixado).
5. **P**: "transcreve" não contém "transcri" — sinal morto.
   **E**: regex directa False.
   **M**: `\btranscrev\b` adicionado; "transcrição de áudio" mantido.
   **T/R**: "transcreve o áudio desta reunião" → CONTENT ✓.

## 4. BROKER 2.0 / MODELO DE EXECUÇÃO (§22)

Nova dimensão **exec_class** (além de FAST/DEEP e LOCAL/REMOTE/PARALLEL):

| exec_class | Quando | Efeito |
|---|---|---|
| INTERACTIVE | chat/coding/data/docs/ops; hack/osint (pipeline reforçado inline) | latência mínima |
| BATCH | research/osint em DEEP | pode correr em job background |
| MEDIA | CONTENT (ou superfície content) | job de longa duração por definição; placement REMOTE_CANDIDATE |

P: media bloqueava a plataforma por duração. E: não havia dimensão de
duração; §23 pede job_id+status+artifact com chat livre. M: `exec_class_for()`
determinístico + fila §6. T: 3 testes exec_class + teste submit-deferred.
R: `content "gera vídeo"` devolve JOB id e `ai "capital de Portugal?"` não bloqueia.

## 5. BACKGROUND JOBS (§23/§24)

**Design**: um Job É uma Task (UNA task system) com `context['job']=1` e
execução defida; worker = `ai job _run <id>` desanexado via `setsid` que corre
o MESMO `AgentRuntime` (policy/validação/checkpoints intactos). Progress =
passos DONE/max_steps; logs = event log existente; cancel = sinal cooperativo
existente. Sem TTY no worker, confirmações ficam `WAITING_CONFIRMATION`
(mecanismo já provado) e `ai job approve <id>` retoma com aprovação explícita
(fingerprint anti-staleness intacto).

Ciclo: **P** — duplicar executor seria criar um 2º backend (proibido §40).
**E** — TaskManager/runtime já têm resume/pause/cancel/confirm-deferred.
**M** — `agent/jobs.py` (JobManager + CLI) reutilizando tudo.
**T** — worker com LLM stub → COMPLETED; cancel em QUEUED; list/show isolam jobs
de tasks; submit devolve sem correr; worker morre honestamente com LLM down.
**R** — `ai job submit/list/show/logs/cancel/pause/approve` operacionais.

## 6. MEDIA TOOLS (§16/§17)

`media_probe` (READ_ONLY, ffprobe JSON), `media_convert` (SAFE_WRITE, ffmpeg,
outputs workspace-confined, overwrite explícito, apaga ficheiro truncado),
`media_transcribe` (SAFE_WRITE, faster-whisper com timestamps; erro CLARO se
pacote ausente — nunca crash nem alucinação).

Ciclo: **P** — agente não conseguia inspecionar/transformar media nem transcrever.
**E** — registry sem tools de media; ffmpeg 9.0.1 presente no sistema.
**M** — `agent/mediatools.py` registado aditivamente no runtime.
**T** — probe/convert com WAV real (gerado por ffmpeg lavfi); adversarial:
`/etc/passwd.mp3`, `../fora.wav`, `x.exe`, overwrite sem flag → todos bloqueados.
**R** — pipeline video→áudio→transcript possível hoje no laptop (§17 passo 1-2-3);
passos pesados (geração) ficam na fila/MEDIA WORKER.

## 7. LAPTOP + UM790 / MEDIA NODE (§12/§13)

- **LAPTOP medido** (bench_hw + journal): Strix Halo, 24 CPU, 58GB unificada
  (38GB available), Radeon 8050S/8060S, ffmpeg 9.0.1, Ollama Vulkan+flash-attn,
  qwen3.6:35b-a3b a 60.7 tok/s gen · 480 tok/s prompt (carga real de hoje).
- **UM790**: inalcançável da sandbox por topologia (documentado); ponte
  existente (`~/osint/bin/um790`) mantida INTACTA — nenhum novo túnel criado.
- **MEDIA WORKER**: guia completo em `experiments/MEDIA-WORKER-UM790.md`
  (ComfyUI Podman só-localhost, túnel existente, ordem de benchmark, privacidade).
  ComfyUI = **backend** de media via API mode; o orquestrador continua a ser
  o broker (§13 cumprido à letra).

## 8. IMAGE / VIDEO / AUDIO / SPEECH / 3D (§14–§18) — decisões com evidência

| Área | Integrar agora | Experimentar | Rejeitar/observar |
|---|---|---|---|
| Image | — | Qwen-Image-Edit-2511 GGUF Q4 (~14GB, gen+edit, texto legível) | Qwen-Image-2.0 (**API-only, sem open weights** — REJECT p/ local-first); FLUX.1 (licença) |
| Video | ffmpeg (já integrado) | LTX-2 (áudio+vídeo sync, ComfyUI oficial) | Wan2.2-14B (~65-80GB, REJECT consumer); HunyuanVideo-1.5 WATCH |
| Audio | ffmpeg extraction (integrado) | — | — |
| STT | faster-whisper (**PRIMARY**; tool já integrada) | large-v3 int8 no UM790 p/ batch | — |
| TTS | — | kokoro-82m (leve) | CosyVoice WATCH (peso vs utilidade) |
| 3D | — | Hunyuan3D-2.1 (ComfyUI/Blender API) | — |

Fontes: qwen.ai blog (2.0 API-only, 2026-02), SWE-rebench/unsloth (coder-next),
ltx.io + localaimaster (vídeo 2026), SYSTRAN/faster-whisper, r/LocalLLaMA (kokoro),
Tencent-Hunyuan/Hunyuan3D-2, comfy.org. Detalhe: `experiments/README.md`.

## 9. CODING & GENERAL MODELS (§19/§20)

- **Sem model churn**: qwen3.6:35b-a3b MANTÉM PRIMARY — nenhum candidato tem
  benchmark local que o deponha (missão: "o benchmark actual deve decidir").
- Qwen3-Coder-Next 80B-A3B (SWE-rebench jan-26: 40.0%, líder open-weight; ctx
  256K) → EXPERIMENTAL no UM790 (~48GB: NUNCA no laptop; §37 cumprido).
- GLM/MiniMax/DeepSeek/gpt-oss: WATCH — reavaliar via `bench_model.sh` no host.

## 10. MODEL BROKER 2.0 + CATALOG (§21/§38)

- `MODEL-CATALOG.json` (10 entradas: 5 PRIMARY medidos, 5 EXPERIMENTAL
  prospectados, cada uma com `source` BENCH/PROSPECT) + loader validado
  (`agent/catalog.py`): campos obrigatórios, status enum, gate EXPERIMENTAL
  (`AI_CATALOG_ALLOW_EXPERIMENTAL`), degradação graceful, ENV/Config com
  precedência sobre o catálogo (zero churn acidental).
- `MODEL-CATALOG.md`: matriz CAPABILITY/MODEL/NODE/QUANT/LATENCY/MEMORY/QUALITY/USE.
- Slots: `AI_MODEL_GENERAL/CODING/PLANNER/VISION/SECURITY/HEAVY` + **NOVO
  `AI_MODEL_MEDIA`** (endpoint do MEDIA WORKER).

## 11. HARDWARE BENCHMARK (§37)

`experiments/bench_model.sh` (load/TTFT/tok-s frio+quente por modelo) e
`experiments/bench_hw.sh` (snapshot laptop e UM790 pela ponte existente).
Regra cumprida: nenhum modelo pesado instalado sem medição — os candidatos
pesados ficam em EXPERIMENTAL com memória estimada documentada.

## 12. PRIVACY / SECRETS / FRICTION (§34/§35/§36)

- **Privacy**: media worker só-localhost; inferência local; nada novo transmite
  dados (media tools: argv local, sem rede). Auditoria existente (event log,
  redacção de segredos, UNTRUSTED fence) intocada.
- **Secrets**: nenhum componente novo recebe secrets; jobs herdam redacção do
  runtime; worker corre como o mesmo utilizador sem env adicional.
- **Friction**: zero gates novos; READ_ONLY/SAFE_WRITE continuam autónomos;
  confirmação só privileged/destructive/external (policy intacta). Jobs herdam
  o mecanismo WAITING_CONFIRMATION + approve explícito do dono.

## 13. MULTI-AGENT / MULTI-MODEL / COWORK (§25/§26/§28/§29)

Contrato mantido (agents = mínimo possível; PARALLEL_CANDIDATE só ≥3 caps em
DEEP; self-review como reviewer). `exec_class=BATCH/MEDIA` dá a base para
model A + model B reviewer quando o catálogo ganhar especialistas provados —
nada activado por defeito (missão: "não usar ensemble para tudo"). Cowork
continua apoiado por memória/RAG/git/task-history existentes (`_COWORK` gate intacto).

## 14. EXPERIMENTS (§39)

`~/ai/experiments/`: README (protocolo de promoção + decisões), bench_model.sh,
bench_hw.sh, MEDIA-WORKER-UM790.md. Nada daqui entra no core sem os 5 gates.

## 15. GITHUB ECOSYSTEM (§30/§31) — levantamento e decisão

| Projecto | Licença/actividade | overlap | Decisão | Racional |
|---|---|---|---|---|
| ComfyUI | GPL-3, muito activa | media backend | **INTEGRATE** (backend, sandboxed) | API mode headless; não é orquestrador |
| faster-whisper | MIT, activa | STT | **INTEGRATE** | gold standard local |
| DuckDB/Polars | MIT, activas | data | **INTEGRATE** (já em uso: data_query) | zero custo novo |
| Docling | MIT, activa | docs | **INTEGRATE** (já em uso) | mantido (§5) |
| LTX-2 / Qwen-Image-Edit / Hunyuan3D | open weights | media | **OPTIONAL→EXPERIMENTAL** | bench no UM790 primeiro |
| Qwen3-Coder-Next | open weights | coding | **OPTIONAL→EXPERIMENTAL** | UM790 only |
| CosyVoice | activa | TTS | WATCH | peso vs kokoro |
| OpenHands/Aider/OpenCode | activas | coding agent | WATCH | overlap total com o agente frozen; integração = duplicação |
| Playwright MCP / GitHub MCP | activas | browser/gh | WATCH | activar por superfície quando houver caso real |
| Wan2.2-14B | open weights | vídeo | REJECT (consumer hw) | 65-80GB @720p |

## 16. OUT-OF-THE-BOX já desbloqueado (§32)

Com o que foi implementado: `video → transcript+timestamps` (media_transcribe),
`audio/video → probe/convert` (media_convert), `reunião → transcript → summary`
(transcribe + DOCS), `content → background job` (fila), `Excel → análise OU
documento por intenção` (disambiguation), `site → CODE` com browser/vision QA
do fluxo existente. Os restantes (document→podcast, image→3D, repo→architecture
graph...) ficam mapeados como composições sobre as superfícies + MEDIA WORKER.

## 17. TESTES — RESULTADO CONSOLIDADO

| Suite | Antes | Depois |
|---|---|---|
| pytest (unit+golden+adversarial) | 256 passed, 20 skipped | **292 passed, 20 skipped** (+36: test_nextgen + broker exec_class) |
| bateria_orquestração | 116/116 | **116/116** (com novas semânticas) |
| E2E CLI | 32/32 | **32/32** |
| Latência de decisão route+broker | ~0.13ms | **~0.10ms** |

Adversarial novo: fuga de workspace por media tools (absoluto, traversal,
symlink-path, formato inválido, overwrite), gate EXPERIMENTAL do catálogo,
catálogo corrupto, job inexistente, job cancel em QUEUED, submit sem execução inline.

## 18. REMAINING GAPS (honesto)

1. **Benchmarks reais dos candidatos** (coder-next, image/video/3D) — requerem
   host com Ollama/UM790 acessíveis: scripts prontos (`experiments/`), protocolo
   definido; NADA promovido sem eles (decisão deliberada, §37/§39).
2. **ComfyUI no UM790** — setup documentado mas não executável desta sessão
   (sandbox sem LAN); instalação é uma operação de host com 5 comandos.
3. **faster-whisper não instalado no ~/ai/.venv** — tool devolve erro acionável;
   `pip install faster-whisper` no host activa (benchmark tiny→small→large).
4. **Delegação subagente síncrona** (subagents.py) — mantida a nota existente
   "execução por ligar"; não era escopo desta missão (§28 já servido por caps).
5. **TTS produtivo** — kokoro é EXPERIMENTAL; `text → speech` só após bench.

## 19. Como usar (smoke)

```bash
ai "analisa este Excel e diz-me as vendas por região"   # → DATA
ai "cria um site a partir deste relatório"              # → DOCS+CODING chain
content "gera um vídeo de apresentação do projecto"     # → CONTENT/MEDIA
ai job submit "transcreve reunião.wav e resume"         # → JOB id, chat livre
ai job list && ai job show <id> && ai job cancel <id>
ops "porque é que o serviço ssh caiu?"                  # → OPS
code "corrige o bug e corre os testes"                  # → CODING
~/ai/experiments/bench_hw.sh                            # snapshot hardware
~/ai/experiments/bench_model.sh qwen3.6:35b-a3b         # benchmark modelo (host)
```

---

**Fecho**: a workstation tem agora 9 superfícies sobre UM cérebro, duas classes
novas de execução (BATCH/MEDIA), uma fila de jobs que não bloqueia o chat, um
catálogo de modelos factual e versionado, e um caminho de promoção disciplinado
para os candidatos de media — sem uma única linha do FROZEN CORE reescrita
fora das evoluções explicitamente pedidas (router/broker) e com a suite de
validação mais larga do que antes da missão.

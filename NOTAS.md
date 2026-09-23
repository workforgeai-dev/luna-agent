# NOTAS — ~/ai (estado durável)

## Invariantes (não violar)
- **Um só core.** router, broker, TaskManager, AgentRuntime, policy, RAG, memória,
  MCP e validação são únicos. Capacidades novas entram por **registo aditivo**
  (ver `agent/mediatools.py::register_media_tools`), nunca por camada paralela.
- **Superfícies** (`ai code content data docs research ops osint hack`) são wrappers
  sobre o mesmo backend. `bin/hack` e `bin/osint` continuam standalone (não
  symlinks de `bin/_surface.sh`: precisam de `--cap` sempre forçado e banner
  próprio), mas **[missão LUNA M6, 2026-09-19]** ganharam o mesmo `job
  submit|list|show|logs|cancel|pause|resume|approve` que as outras 6 — job
  submetido por `hack`/`osint` carrega `forced_cap` (SECURITY/OSINT) no
  `context` da Task, a MESMA chave que `AgentRuntime.run()` já lia; sem isto o
  job perdia a capability forçada ao ir para background. `agent/jobs.py::main()`
  ganhou `--cap DOMAIN` (reutilizado por `_surface.sh` também, por simetria) e
  passou a ler `AI_SURFACE` — antes disto TODO `ai job submit` (qualquer
  surface) gravava `surface="ai"` sempre, gap pré-existente, não só de hack/osint.
- **PRIMARY exige BENCH no host.** Candidato sem medição fica EXPERIMENTAL, por mais
  promissor que pareça. `MODEL-CATALOG.md` é gerado a partir do `.json`.
- **Sucesso não é ficheiro criado nem modelo a dizer que sim.** Todo o output de
  benchmark é validado contra conteúdo conhecido.
- **Execução e conteúdo são veredictos diferentes.** `EXECUTED` = correu sem erros e
  não havia verificação de conteúdo aplicável. `PASS` só quando existe pelo menos um
  check de nível conteúdo. Nunca alargar PASS para tapar buracos.
- **Um teste nunca assume que um pacote está ausente.** Sonda-se (`tests/_env.py`) e
  a razão do skip declara a categoria (NOT AVAILABLE, NOT APPLICABLE, ...).
- **[M23.2, 2026-09-21] A LUNA vê media, não a cria.** Não existe tool de geração
  de imagem/vídeo, nem worker remoto, nem SSH a partir do core. Percepção
  (`image_describe`, `media_probe/convert/frames/transcribe`, VISION, STT, RAG
  documental) é core e fica. Reactivar geração é uma decisão explícita que passa
  por `tests/test_m23_2_media_retirement.py` — não acontece por uma env var.
  Ver `docs/LUNA-MEDIA-GENERATION-RETIREMENT.md`.

## Quality gates (2026-09-18, segunda parte)

O que cada tool considera sucesso, e o que fica por provar:

| Tool | Execução | Conteúdo verificável | Fica por provar |
|---|---|---|---|
| `media_probe` | ffprobe devolve JSON | metadados são o próprio conteúdo | nada relevante |
| `media_convert` | ffmpeg rc=0 e ficheiro não-vazio | saída decodifica, tem streams, duração bate com o stream homólogo da origem | se o resultado *soa/parece* bem |
| `media_transcribe` | whisper corre e devolve JSON | só com `expect=<texto conhecido>`: compara palavras e FALHA se não bater | exactidão sem referência: indetectável, e é dito |
| `image_describe` | modelo responde | nada | a descrição pode estar errada |

Sinais do whisper que DETECTAM problema (medidos hoje): idioma com probabilidade
baixa (fala real 0.87-0.94; áudio mau 0.30-0.57), `avg_logprob < -1.0`,
`compression_ratio > 2.4`, `no_speech_prob > 0.6`, zero segmentos.
Sinal que NÃO detecta: palavra trocada com confiança normal (medido: "jumps" lido
como "dumps" com logprob -0.46, indistinguível de uma transcrição correcta).

## UM790 RECOVERY — 2026-09-18 21:00 (missão distributed/media)

- **UM790 recuperado**: corte de energia no quadro eléctrico desligou a máquina; nunca
  mudou de IP (continua `192.168.1.199:2222`). Confirmado por fingerprint SSH
  (ED25519/RSA/ECDSA batem 100% com `known_hosts`) e por dentro: `DESKTOP-8T01J14`,
  Ryzen 9 7940HS, 60GiB RAM livre, Ubuntu 24.04.4 LTS. Ver `DOCS/UM790-CHECKLIST.md`
  secção "RECUPERADO — 2026-09-18 20:50" para o procedimento completo.
- **Armadilha de discovery**: `nmap -p 22,2222 ... --open` SEM `-Pn` deu falso negativo
  ~20 minutos seguidos (host discovery do nmap falha sem CAP_NET_RAW/root neste
  sistema). Usar sempre `-Pn` para varrer este homelab.
- **Bug real corrigido em `agent/doctor.py`**: `rag-rerank`/`rag-sparse` (servidores
  próprios do UM790, não literalmente "TEI") respondem texto simples `"ok"`, não
  JSON. `_http()` fazia `json.loads()` e dava falso WARN com o serviço saudável.
  Novo `_http_ok()` só confirma HTTP 2xx. Teste de regressão em
  `tests/test_selfreview_doctor.py::test_sparse_rerank_plain_text_ok_not_warn`.
- **Serviços reais confirmados no UM790**: `ollama.service` (2 modelos: Qwen3-30B-A3B-
  Instruct Q4_K 18GB, bge-m3), `rag-rerank.service` (fastembed jina-v2-multilingual),
  `rag-sparse.service` (BM25), Docker (`qdrant` com 6 colecções incl. `kb_hybrid` com
  25703 pontos, `prism-review`, `zap`, `mobsf`). **Não há IntelOwl a correr**, apesar
  do comentário na ponte `~/osint/bin/um790` — dívida de documentação da ponte, não
  investigada a fundo (fora do âmbito desta missão).
- **GPU do UM790**: Radeon 780M (gfx1103), `rocminfo` reconhece — ao contrário do
  portátil (Strix Halo, sem ROCm), o UM790 TEM ROCm instalado. Relevante para
  ComfyUI/media backend nas próximas fases, ainda não avaliado a fundo.
- **RAG round-trip real provado** (não só TCP): `build_knowledge(cfg).search(...)`
  com túnel aberto devolveu 6 chunks reais de `kb_hybrid` com sparse+rerank activos.
  Com túnel morto, `KnowledgeUnavailable` é apanhado em `agent/context.py` — a task
  nunca crasha, degrada para RAG vazio (`available=False`), comportamento já correcto
  antes desta missão.
- **1º benchmark LLM (amostra pequena, 2 runs/prompt curto — não promove nada)**:
  laptop `qwen3.6:35b-a3b` ~17-18.5s; UM790 `Qwen3-30B-A3B` via túnel: frio 47.4s
  (carga do modelo), quente 8.3s — mais rápido que o laptop já carregado. Sinal a
  confirmar com bateria maior antes de qualquer mudança ao broker.

## Estado em 2026-09-18 (activação no host real)
- Suites: pytest 296 · orquestração 116/116 · E2E 32/32 · bateria next-gen
  14 REAL / 5 MOCK / 5 SKIPPED / 0 FAIL.
- **UM790 fora da rede** (prova em `DOCS/UM790-CHECKLIST.md`): o IP 192.168.1.199 foi
  reatribuído a um dispositivo LG. Bloqueia media worker, modelos grandes e todo o
  eixo distribuído. A ponte `~/osint/bin/um790` está correcta — não a "arranjar".
- Geração de imagem/vídeo/3D: **sem backend** (ComfyUI ausente, sem torch/ROCm).
  Decisão: não instalar às cegas; benchmark primeiro.
- Compreensão de vídeo **funciona hoje**: `media_frames` + `image_describe` +
  `media_transcribe` (3/3 frames lidos correctamente num clipe de conteúdo conhecido).
- `ai job resume` e `ai job approve` passaram a existir (o `pause` não tinha retorno).
- Baseline reproduzível num comando: `python3 tests/baseline.py` (`--sem-llm` salta a
  bateria que precisa de modelos). Escreve `state/baseline.json`.
- 326 pytest passed · 20 skipped, todos NOT AVAILABLE por falta de Qdrant. Estável em
  5 corridas seguidas.
- Endurecimento da fila de jobs: aprovação de **uso único e âmbito fixo** (tool+args da
  acção pendente, com fingerprint), `AI_JOB_APPROVE` nunca herdada pelo ambiente, e
  **lock por job com PID** (dois `resume` já não põem dois runtimes na mesma task).
- `image_describe` só envia imagens para endpoint LLM local (`AI_ALLOW_EXTERNAL=1` para
  abrir), e o texto lido de imagens entra marcado como DADOS, não instruções.

## OVERNIGHT R&D — 2026-09-19 (media/backend real, TTS PT-PT, worker prototype)

- **Backend de imagem real medido pela primeira vez**: `stable-diffusion.cpp` +
  Vulkan no UM790. SD1.5 512x512: 28s. SDXL 1024x1024: 195s. Edição (img2img):
  fundo muda bem a strength≥0.75; **cor de objeto só muda de forma fiável a
  strength≥0.85** (a 0.5 falhou — ficou azul, não vermelho); texto sobreposto
  sobrevive a strength≤0.25, destruído a ≥0.75. Achado de failure recovery:
  **`sd-cli` devolve exit code 0 mesmo quando falha completamente** (modelo
  inexistente) — nunca confiar no exit code de um backend de geração, só na
  validação do artefacto (PIL.verify + conteúdo). Ver `experiments/README.md`
  e `MODEL-CATALOG.json` (entradas `sd1.5-sdcpp-vulkan`/`sdxl-base-1.0-sdcpp-vulkan`).
- **TTS PT-PT deixa de ser GAP total**: Piper com a voz `pt_PT-tugão-medium`
  (dataset de treino PT-PT genuíno, CC0) produz fala real e inteligível —
  ciclo TTS→STT fechado com whisper a confirmar idioma pt(0.997) e 100% de
  correspondência de palavras numa frase. `espeak-ng` continua confirmado
  inútil para PT-PT (reproduz o achado antigo). Licença da voz é MIT, mas o
  motor novo (`piper1-gpl`) é GPL-3.0 — avaliar antes de produção.
- **Vídeo understanding validado com vídeo de teste sintético e verdade
  conhecida** (3 cenas, 15s): `media_probe`+`media_frames`+`media_transcribe`
  (100% das palavras contra referência)+`image_describe` (6/6 frames correctos)
  + síntese por LLM com timestamps citados correctamente. Corre 100% local no
  portátil, não precisa do UM790.
- **[SUPERADO — M22/M23/M23.1 integraram isto, M23.2 retirou-o. Ver o
  invariante no topo.]** **Protótipo de Media Worker (NÃO produção)**: `content→dispatch→UM790
  (sd.cpp)→artifact→laptop` provado end-to-end (24s round-trip), com defesa
  real contra injecção de shell (prompt hostil testado, não executou no
  remoto). Ver `experiments/media-worker-um790/README.md` para o desenho, a
  prova, e o que falta (ciclo de vida remoto, GC de jobs) antes de integrar
  no `agent/jobs.py` a sério.
- **Correcção real em `agent/mediatools.py`**: só `image_describe` tinha limite
  de tamanho; `media_convert`/`media_transcribe` confiavam só no timeout.
  Adicionado `MEDIA_MAX_BYTES` (2GB) com teste de regressão.
- **`tests/next_generation_benchmark/run.py`**: o default de `UM790_HOST` tinha
  ficado vazio desde o falso alarme de "IP reatribuído" (mission UM790
  RECOVERY já tinha provado que nunca foi reatribuído). Corrigido para
  `192.168.1.199` — o caso `distributed` deixa de ficar SKIPPED por omissão.
- **Modelos de coding/gerais pesquisados e rejeitados com evidência**:
  Qwen3-Coder-30B-A3B (benchmark comunitário pior que qwen3.6), GLM-4.6/4.7/
  5.2 e Kimi K3 (não cabem no hardware). Nenhuma troca justificada — qwen3.6
  mantém-se.
- **Vídeo/3D geração continuam GAP para este hardware** (CUDA-only quase
  total), mas com candidatos WATCH concretos e verificados por pesquisa:
  Wan2.2-5B GGUF (vídeo, licença limpa, Vulkan não confirmado em gfx1103
  especificamente) e `trellis.cpp` (3D, mesma ressalva).
- Relatório completo com todas as secções pedidas pela missão (benchmarks,
  segurança, privacidade, gaps, recomendações): `RELATORIO-OVERNIGHT-RD.md`.

## MODEL REFRESH 2026 — 2026-09-19
- **Achado central desta ronda de testes (amostra pequena — 6 modelos, não lei
  geral)**: nesta iGPU (Vulkan/Mesa RADV, Strix Halo), os modelos densos testados
  (qwen3.8:27b, qwen3-vl:32b, gemma3:27b) geraram a 8-22 tok/s; os MoE de tamanho
  igual ou maior (qwen3.6:35b-a3b, qwen3-vl:30b-a3b, gpt-oss:20b) geraram a
  44-73 tok/s — 3 a 8x mais rápido, com qualidade em paridade nos testes reais
  feitos. Sugere que parâmetros activos por token pesam mais no throughput deste
  hardware do que o benchmark académico do modelo, mas vale a pena confirmar com
  mais pares antes de tratar isto como regra fixa. Prático: ao avaliar um
  candidato novo, vale a pena olhar primeiro para MoE-vs-denso.
- **qwen3.8:27b NÃO substitui qwen3.6** apesar de mais recente: qualidade igual,
  3.5-4x mais lento (denso vs MoE). Confirma explicitamente que "versão maior/mais
  recente" não implica melhor neste hardware.
- **Muse Glimmer 30B (Meta) tem integração QUEBRADA no Ollama 0.34.0**: o stop
  token herdado do GGUF corta a geração a 3 tokens por omissão (content vazio).
  Com workaround (`stop:[]`, `num_predict` alto) funciona mas gasta 250-400 tokens
  de chain-of-thought interno mesmo para "diz olá" — impraticável para uso
  interactivo. Não vale a pena perseguir o formato de tool-call "ATEM" enquanto
  isto não estiver resolvido a montante.
- **`qwen3-vl:30b-a3b` promovido a PRIMARY de VISION**, substituindo `qwen3-vl:8b`:
  2-8x mais rápido, mesma correcção em testes de verdade fundamental (imagens
  com objecto/cor conhecidos).
- **Foundation-Sec-8B-Instruct (Cisco) é um candidato SECONDARY sólido para
  SECURITY**: paridade de acerto com `cy4k` em 2 testes reais (SQLi + discriminação
  de falso-positivo), mas 3.5x mais pequeno e ~4x mais rápido a arrancar frio.
  `WhiteRabbitNeo-V3-7B` era o mais rápido dos 3 candidatos mas **falhou o teste de
  falso-positivo** (marcou uma query e-commerce benigna como SQLi) — REJEITADO por
  risco de fadiga de alertas apesar da velocidade.
- **CODING sem candidato viável**: nenhum modelo de 2026 pesquisado bate os 73.4%
  SWE-bench do baseline dentro do footprint sem CUDA (os que batem exigem
  100-400GB). Baseline mantido sem necessidade de download/teste adicional.
- **Nota de segurança/higiene**: uma busca por GGUF do Muse Glimmer devolveu um
  repositório de terceiros (`kingjones777/...-Strix-Halo-...`) cujo nome coincide
  de forma suspeita com o hardware-alvo exacto desta missão (Radeon 8060S). Não
  usado — preferido sempre o quantizador de reputação estabelecida (unsloth,
  bartowski, ou o publisher oficial do modelo). Vale a pena manter este hábito:
  nunca confiar num GGUF só porque o nome do repo "encaixa perfeitamente".
- **Gap de arquitectura descoberto pelo verifier (não corrigido, fora do âmbito
  "sem nova arquitectura")**: `agent/catalog.py::_SLOT_CAP` só liga `general` e
  `security` ao catálogo (`resolve_models()`); `vision` (e `coding`) ficam
  hardcoded via `AI_MODEL_VISION`/`AI_MODEL_CODING`, nunca lêem o catálogo. Logo
  a promoção de `qwen3-vl:30b-a3b` a PRIMARY nesta sessão **não muda o que corre
  em produção** até alguém definir `AI_MODEL_VISION=qwen3-vl:30b-a3b` no ambiente
  ou decidir estender `_SLOT_CAP` (decisão de arquitectura, não tomada aqui).
  **Activado nesta sessão**: `set -Ux AI_MODEL_VISION qwen3-vl:30b-a3b` (fish,
  universal, persistente) — confirmado `AgentConfig().model_vision` a resolver
  correctamente. `_SLOT_CAP` continua sem `vision`.
- Relatório da missão: `RELATORIO-MODEL-REFRESH-2026.md`.

## Becos e armadilhas
- `espeak-ng` serve para gerar áudio de teste em **inglês**; em PT-PT o whisper não o
  entende. Não usar como TTS de entregável.
- **[corrigido 2026-09-18]** A validação dava PASS a tarefas onde só a execução tinha
  sido verificada. Um job de transcrição ficou COMPLETED/PASS com o texto errado.
  Agora esse caso dá `EXECUTED (correu sem erros; conteúdo não verificado)`.
  O que continua verdade: sem referência conhecida, ninguém consegue provar que uma
  transcrição está certa. O sistema diz isso em vez de fingir.
- O executor escolhe argumentos das tools: a defesa prática é pôr o custo medido na
  **descrição** da tool, não adicionar guardas.
- Testes de segurança valem pouco sem mutação: desligar o fix e confirmar que o teste
  falha (feito para a aprovação de uso único).
- **[removido 2026-09-19, missão LUNA M5]** `requires_confirmation` existia em
  `ToolSpec`/`NormalizedTool` (local + MCP) mas nunca era lido por
  `PolicyEngine` — só `effective_risk()` decide. Confirmado 100% morto
  (nenhum caller de `ToolSpec.to_dict()` sequer existia) e removido dos 3
  pontos de construção (`tools.py`, `mediatools.py`, `mcp/toolprovider.py`) e
  do cálculo derivado em `mcp/manager.py::NormalizedTool`. Fonte única de
  confirmação continua `effective_risk()` + `PolicyEngine.decide()`.
- **Sonda tem uma definição só** (`agent/validation.py::is_probe_step`). Estava
  duplicada no runtime numa versão mais frouxa e isso deixava passar falso sucesso.
  Se precisares dela num terceiro sítio, importa; não reescrevas.
- `_run()` em `validation.py` **trunca a saída** aos últimos 2000 chars. Serve para
  logs, destrói JSON. Não a uses para parse.
- Um agente pode ignorar a tool e fazer o trabalho com `run` + ffmpeg. Qualquer
  verificação que só olhe para os passos da tool tem um buraco por desenho.
- **fish `set -x VAR valor` numa variável que já existe como universal
  ACTUALIZA A UNIVERSAL**, não cria um override local — descoberto ao testar o
  override de sessão do `ia` (ver secção abaixo): quase persisti sem querer o
  AI_MODEL_VISION de teste. Para testar env vars "só desta chamada" em fish, usa
  `env VAR=valor comando` (nunca toca no armazenamento universal) ou
  `set -f`/`-l` explícito — nunca `set -x` nu num nome que já é `-U`.

## LAUNCHER `ia` — 2026-09-19 (Model Refresh Fase 2)
- Novo launcher interactivo `ia` (`bin/ia` → `agent/launcher_cli.py` +
  `agent/launcher.py`) — selector de modelo/contexto sobre o `MODEL-CATALOG.json`
  existente. **Não é um segundo broker**: só decide que `AI_MODEL_{GENERAL,
  SECURITY,VISION}` definir no `env` do sub-processo que chama `bin/ai`; a
  resolução real continua em `resolve_models()`/`broker.decide()`, intactos.
- Override é **só do sub-processo** (`subprocess.run(..., env={**os.environ,
  **overrides})`) — nunca escreve em `os.environ` do processo `ia` nem em
  ficheiro/variável persistente. Confirmado com testes reais: seleccionar VISION
  no menu e descrever uma imagem carrega `qwen3-vl:30b-a3b` nos logs do Ollama
  (`journalctl -u ollama | grep "template selection"`); o universal fish
  `AI_MODEL_VISION` fica em `qwen3-vl:30b-a3b` (o valor promovido no Model
  Refresh) depois de fechar a sessão.
- Menu deriva tudo do catálogo (`agent/launcher.py::CHAT_CAPABILITIES` filtra
  para os 9 capabilities "de sessão de chat", excluindo CONTENT-*/RAG/MEMORY/
  SPEECH_TTS — esses são backends de tool, não "modelo com quem se conversa").
  `pretty_name()` é uma limpeza determinística do id real (strip prefixo hf.co/
  org, sufixo de quant/GGUF, separa letras de dígitos) — nunca uma tabela de
  nomes por modelo.

## HARDENING `ia` — 2026-09-19 (unify explicit model session override)
- **Bug real, corrigido**: `override_env_for()` só definia UM env var (o slot
  "óbvio" da capability principal do modelo — `AI_MODEL_SECURITY` ou
  `AI_MODEL_VISION` ou `AI_MODEL_GENERAL`). Como `_chat()` (chat one-shot em
  `cli.py`) usa sempre `task="general"` fixo (lê só `AI_MODEL_GENERAL`), uma
  escolha explícita de um modelo VISION/SECURITY era **ignorada em silêncio**
  sempre que o pedido caía no fast-path de chat puro (`wants_chat()==True`) —
  só fazia efeito no caminho agêntico (via `broker.decide()`/`_llm_task_for`)
  ou na tool dedicada `_image_describe`.
- **Correcção**: `override_env_for()` agora define `TEXT_MODEL_ENVS`
  (`AI_MODEL_GENERAL/CODING/PLANNER/SECURITY/HEAVY`) TODOS para o MESMO id,
  quando a escolha não é AUTO — estes 5 slots são interpermutáveis (um modelo
  a fazer o trabalho de outro é só "mais/menos especializado", nunca uma
  falha técnica). Não cria nenhum mecanismo de resolução novo — reaproveita o
  contrato já existente em `catalog.py` (`model_overrides_from_catalog`: "ENV
  explícito tem sempre precedência sobre o catálogo"). Zero alterações a
  `cli.py`/`runtime.py`/`broker.py`/`catalog.py`/`routing.py`/`config.py`.
  `AUTO` continua a devolver `{}` — resolução normal intacta.
  - `AI_MODEL_MEDIA` fica de fora de propósito: é o backend de geração de
    conteúdo (imagem/vídeo/áudio), fora do âmbito do "modelo com quem se
    conversa" que este launcher selecciona.
- **`AI_MODEL_VISION` é tratado à parte, de propósito** (achado da revisão
  adversarial, 1ª versão da correcção): ao contrário dos slots de texto, este
  exige um modelo com projector de imagem REAL — sobrepor um modelo
  SECURITY/CODING-only aqui não "degrada", PARTE a tool `_image_describe`
  (envia bytes de imagem a um modelo sem suporte multimodal). Por isso
  `override_env_for()` só acrescenta `AI_MODEL_VISION` ao override quando o
  modelo escolhido TEM mesmo a capability VISION; caso contrário o slot
  mantém-se no valor por omissão/persistente (vision-capable), exactamente
  como antes desta missão. Continua a ser lido directamente por `AgentConfig`
  (não entra em `_SLOT_CAP`/`resolve_models()`) pela mesma razão de sempre: é
  o modelo de UMA tool específica, ortogonal ao modelo de raciocínio da task —
  o broker só decide UM modelo por task (general/security), nunca "qual
  modelo de visão usar nesta chamada de tool".
- Confirmado com testes reais (Ollama): `ia --model qwen3-vl:30b-a3b
  "explica-me o que é visão computacional"` (pedido puramente de chat, sem
  imagem) carrega `qwen3-vl:30b-a3b` — antes da correcção teria ficado no
  `qwen3.6` (`AI_MODEL_GENERAL` inalterado). Mesma confirmação para
  `cy4k:latest` com uma pergunta de security em chat puro. `--auto` e
  `--model qwen3.6:35b-a3b` continuam a carregar `qwen3.6:35b-a3b`, sem
  diferença do comportamento anterior. Universal fish `AI_MODEL_VISION`
  continua em `qwen3-vl:30b-a3b` depois dos testes (session-scoped
  confirmado de novo).

## M26 MULTIMODAL — 2026-09-21 (armadilhas não óbvias)

- `modality.register_observations()` pré-carrega o índice de evidência a
  partir de `epistemic.state(task)["evidence"]` pela proveniência
  `(lineage_root, method, ref_id)`. **Não remover.** Sem isso, observar o
  mesmo material numa segunda passagem cria evidência nova e a afirmação
  passa a ter "N apoios" que são a MESMA leitura repetida. É corroboração
  falsa fabricada internamente, e não aparece em nenhum teste de uma só
  passagem. Mesma classe de bug que apareceu na M25 com rondas repetidas.
- `modality.context_entries()` emite só WARM e COLD, nunca HOT.
  `context_compiler.compile_context()` reserva HOT ao estado executivo e
  trata *tudo o resto* como COLD (`warm if tier == "WARM" else cold`), por
  isso emitir HOT fazia o media em análise cair ANTES das observações
  determinísticas quando o orçamento apertasse. O foco vai na ordenação e na
  etiqueta, não no tier.
- `classify_failure()` tem DOIS pontos de entrada para MEDIA, de propósito:
  cedo (antes de INFRASTRUCTURE) só para sub-tipos reconhecidos em tools de
  media, e tarde (antes de UNKNOWN) para qualquer falha de tool de media sem
  padrão. Palavras genéricas como "timeout" ou "demasiado grande" só contam
  dentro de `MEDIA_TOOLS`; "moov atom not found" conta em qualquer tool.
  Inverter esta ordem faz um `run` com timeout de rede virar MEDIA.
- tesseract nesta máquina tem só `eng` e `osd`. OCR de português exige
  `pacman -S tesseract-data-por`. A tool recusa explicitamente em vez de ler
  mal, e diz o comando.

## M26.1 RUNTIME MULTIMODAL — 2026-09-21 (armadilhas não óbvias)

- **Identidade de artefacto é (caminho de origem, conteúdo), nunca só o hash.**
  `ArtifactStore.find_by_origin(source, sha)`, com `source="media:<rel>"`. Num
  vídeo estático os frames têm bytes IDÊNTICOS: deduplicar por hash atribuía a
  leitura do frame 2 ao instante do frame 1. Proveniência falsa nascida de uma
  optimização de armazenamento.
- **`ToolContext.structured` tem de ser drenado a CADA passo**, inclusive nos
  que falham. O mesmo tctx é criado uma vez em `_execute()` e partilhado por
  toda a task; não drenar faz o passo N+1 herdar as observações do passo N.
- **A regra "uma evidência por raiz" tem de consultar o estado da task, não só
  a lista da chamada.** No runtime o OCR chega num passo e a visão noutro. A
  versão só-dentro-da-chamada da M26 dava dois apoios à mesma imagem. Ver
  `_same_root_evidence()`/`_absorb_method()` em `agent/modality.py`.
  `_absorb_method()` eleva o tipo quando o método forte chega DEPOIS: sem isso,
  a ordem dos passos decidia o estatuto epistémico do mesmo material.
- **Registos `derived` têm `path`=produto e `source`=origem.** Registar o
  `path` primeiro como raiz (que é o que o laço genérico faz para os outros
  kinds) perdia a ligação para sempre. Tratar antes do laço.
- **doc_read só emite estrutura para PDF/DOCX/PPTX/ODT/ODP e CSV.** HTML e
  Markdown não têm página nem secção estável; ligá-los daria proveniência
  documental fabricada. `.tsv` nem sequer está em `documents._TEXT_EXT`.
- `tesseract-data-por` continua por instalar (`sudo pacman -S
  tesseract-data-por`, 5,67 MiB de `extra`). Dois testes de OCR em português
  ficam SKIPPED até lá.

## M27 MODELO DO MUNDO PESSOAL — 2026-09-21 (decisões e armadilhas)

- **Decisão registada: SEM base de dados de grafos.** As consultas reais são de
  1-2 saltos (vizinhos, relações por predicado, corrente vs histórico) sobre
  escala pessoal. Dict + índices invertidos: 0,035 ms e 2,0 acessos por
  consulta com 802 entidades. Um graph store traria daemon, dependência e uma
  SEGUNDA fonte de verdade para proveniência. Rever só com travessias de
  profundidade arbitrária, padrões de subgrafo, ou >10k entidades.
- **`epistemic.status_from_evidence_list()` foi extraída de
  `_status_from_evidence()`** para o World Model (persistente) reutilizar as
  regras do epistemic (efémero por task). Sem isto haveria duas taxonomias de
  confiança a divergir. Comportamento idêntico, 74 testes de epistemic intactos.
- **Proveniência tem a forma EXACTA de uma evidência do epistemic** (`type`,
  `source`, `source_quality`, `observed_at`). É isso que permite chamar
  `freshness_of()` directamente sobre ela, sem conversão.
- **Dois eixos de tempo, nunca confundidos:** `first_seen`/`last_seen` = quando
  se SOUBE (sempre conhecido); `valid_from`/`valid_until` = quando era VERDADE
  (`None` = desconhecido, nunca preenchido com "agora").
- **`temporal_state()` devolve UNKNOWN quando a evidência está STALE.** É a
  linha que mata o falso estado corrente: um serviço visto disponível há três
  dias não é um serviço disponível. E o TTL vem do TIPO DE EVIDÊNCIA
  (WORLD_OBSERVATION 30s vs USER_STATEMENT 7 dias), nunca um TTL universal.
- **Fusão não reescreve arestas.** O perdedor fica MERGED com `merged_into`;
  as relações continuam a apontar para o id antigo e `resolve()` reencaminha em
  consulta. Reescrever as arestas destruiria a auditoria.
- **O bloco de contexto só inclui entidades que trazem informação** (relação,
  atributo, ou estado notável). Uma entidade que só diz "existo" ocupa
  orçamento sem informar — e foi isso que partiu
  `test_task_seguinte_continua_a_funcionar_apos_o_crash`: o bloco vazio fazia
  `next_action` passar a receber `knowledge=`, que o fake do teste não aceitava.
- **Custo de escrita é O(tamanho do store): 18,6 ms com 802 entidades.** Cada
  mutação relê sob flock e reescreve. A ~10k entidades passa dos 200 ms e a
  persistência tem de mudar (append-only + compactação, NÃO um graph store).
- **`attribute_from_failure()` e `entities_from_world()` existem e são testadas
  mas NÃO estão ligadas ao runtime.** A primeira porque `classify_failure()`
  devolve só a classe, sem id de serviço; a segunda porque chamar
  `world.snapshot()` (TTL 30s) por task seria pagar uma sonda por estrutura que
  muda raramente. Documentado em LIMITAÇÕES, não escondido.

## M28 PLANEAMENTO HIERÁRQUICO — 2026-09-21 (decisões e armadilhas)

- **Não existia semântica de dependência nenhuma antes de M28.** `task.plan` é
  `list[str]` de LLM, `task.steps` são materializados por `next_action()`, e
  não havia ligação entre os dois. Não havia segunda semântica a evitar: havia
  uma lacuna. E `replan()` regenerava o plano INTEIRO.
- **Decisão registada: sem motor de workflow externo.** Sem execução
  distribuída (M28 nem executa em paralelo), estado já tem dono e persistência
  (`task.context` + `TaskStore.save`), escala de ≤24 nós e profundidade ≤2, e
  um motor de workflow assume que o GRAFO é a verdade — aqui o grafo é uma
  proposta que a evidência confirma. stdlib-only: re, time, dataclasses, typing.
- **Dedup por CONJUNTO DE TOKENS, nunca por similaridade difusa.** `difflib` a
  0,92 declara "obter fonte A" e "obter fonte B" idênticos (1 char em 13) e
  fundir esses nós apagava metade do trabalho — apanhado num smoke test real.
  Fundir errado custa trabalho perdido; não detectar duplicado custa um nó.
- **`readiness()` respondia DONE e ficava por aí**, por isso `resume_check()`
  nunca encontrava nada obsoleto. Bug real. Corrigido com `recheck_done=True`,
  que reavalia dependências de nós já concluídos — é o que um resume precisa.
- **`plan_lines()` escondia nós BLOCKED e dava ao executor um plano truncado**,
  levando-o a dar a task por terminada cedo. Agora entram marcados
  (`[BLOCKED]`/`[UNKNOWN]`); só sai o que já não é trabalho.
- **DONE-não-verificado BLOQUEIA quem depende.** É a linha que mata o falso
  pronto: `verify_node(verifier="model")` é recusado, e um nó sem evidência
  real (artefacto registado ou claim FACT/EVIDENCE_SUPPORTED) não desbloqueia
  nada.
- **`close_parents()` exige DUAS coisas**: filhos verificados E critério PRÓPRIO
  do subobjectivo satisfeito. "Os filhos voltaram" nunca chega.
- **Decomposição só com complexity MODERATE/COMPLEX e >=3 linhas de plano.**
  Uma skill ADOPT/ADAPT decompõe a partir de `procedure` com ZERO chamadas de
  modelo — mais fiável e mais barato do que perguntar ao LLM.
- **STEP e NODE resolvem-se sem chegar ao Adaptive Planner.** Um argumento
  errado no passo 7 não deita fora 6 passos verificados. Só SUBTREE/GOAL
  devolvem None e deixam o caminho M17 seguir.
- **Paralelismo é representado, nunca executado.** `ToolContext`, workspace e
  ArtifactStore são partilhados; dois ramos concorrentes partilhariam estado
  mutável sem transacção. Classificação pessimista: só `safe` sem NENHUM
  recurso mutável partilhado detectável.

## M29 — Verificação avançada e verificação independente

- **A lacuna foi MEDIDA antes de escrever código**, como o briefing exigia:
  `verdict=EXECUTED` (cujas próprias `limitations` dizem "conteúdo NÃO
  verificado independentemente") produzia `completion_state=COMPLETE` e
  `goal_satisfied=True`, com um critério de sucesso declarado que nada
  verificava. A falta não era de verificação: `validation.py` já distinguia
  execução de conteúdo desde M9. A falta era que `success_criteria` eram texto
  LISTADO e nunca ligado a evidência.
- **`agent/verification.py` (~1100 linhas, stdlib-only).** É dono de:
  mapeamento critério->evidência, classe de independência, profundidade,
  estado de verificação, cache. NÃO é dono de: validação determinística
  (consome `Validation.checks`), estado epistémico (delega em
  `epistemic.evaluate_claim`), completion_state (Executive), risco (Policy).
- **INDEPENDÊNCIA CONTA RAÍZES DE ORIGEM, NUNCA EVIDÊNCIAS.** `artifact:a1#ocr`
  e `artifact:a1#vision` têm a raiz `artifact:a1`: um caminho, não dois. É a
  lição de M26 aplicada a verificação. Mentir no campo `independence` não
  altera a contagem — medido: 10 evidências forjadas a EXTERNAL -> 1 caminho.
- **Diversidade de modelo NÃO é independência estatística.** Outro modelo,
  outro prompt, outro contexto chega no máximo a SEPARATE. Nunca EXTERNAL.
  Partilha treino, vieses e modos de falha; chamar-lhe independente era mentir.
- **ANTI-CIRCULARIDADE: um verificador precisa de base própria.**
  `evidence_from_model_critic()` EXIGE `evidence_refs`; sem elas devolve
  `ok=None`. `evidence_from_adversarial()` só conta com `confirmed_by`: o
  modelo propõe o contra-exemplo, um verificador determinístico confirma-o.
- **TECTO DO CRITÉRIO (`attainable_level`), achado pela bateria.** "o relatório
  foi escrito" não pode subir acima de STRUCTURAL; exigir-lhe prova
  determinística deixava-o PARTIAL para sempre. Exigir mais prova do que a que
  existe não é rigor, é ruído, e ruído constante ensina a ignorar o aviso.
- **UM VERIFICADOR EM FALTA NÃO É PROVA DE FALHA.** `verification_outcome()`
  devolve None para INSUFFICIENT/UNAVAILABLE/STALE, deliberadamente. Alargá-lo
  a esses estados partiu 6 testes de integração que descreviam comportamento
  correcto: marcava FAILED tasks que correram bem e disparava reparações a
  repetir trabalho certo. É o erro simétrico do falso sucesso, e igualmente falso.
- **`hierarchy._own_criteria_met()` tinha a SUA PRÓPRIA regra de verificação**:
  qualquer check de conteúdo a passar satisfazia QUALQUER critério. Um `pytest`
  verde "provava" que as fontes tinham sido comparadas. Passou a delegar em
  M29. Duas lógicas de verificação em dois módulos divergiam; agora é uma.
- **A independência é POR CRITÉRIO, nunca agregada.** Dois critérios com um
  caminho cada não somam dois caminhos para nenhum deles. Agregar origens
  entre critérios diferentes seria independência falsa com outro nome.
- **Bug: `invalidate()` marcava STALE e `cached()` ignorava o campo**, por isso
  invalidar não invalidava nada. Apanhado pelo vector adversarial v22.
- **Compatibilidade por ausência de estado.** Sem critérios declarados nada é
  criado, `verification_completion()` devolve None e tudo se comporta como
  antes de M29. Baseline 1900 -> 2043 testes, zero regressões.

## M30 — Auto-optimização controlada de decisões

- **M20 vs M30, a distinção que justifica o módulo existir:** M20 aprende
  padrões e ajusta a decisão do momento, recalculando tudo em cada task — nada
  fica decidido. M30 converte padrões suficientemente suportados em POLICIES
  versionadas, avaliadas contra um champion, activadas por um gate
  determinístico e reversíveis. Reusa `aggregate()` e `wilson_interval()` de
  M20; não cria segunda memória, segunda estatística nem segundo store.
- **TRÊS DIMENSÕES, não nove:** `team_mode`, `skill_action`,
  `verification_level`. Fora: model/placement (soberania do Broker),
  planning_depth (só agora persistido, sem histórico), repair_strategy (M19
  decide por classe de falha diagnosticada, evidência mais forte que frequência).
- **UTILIDADE LEXICOGRÁFICA, nunca soma ponderada.** A comparação pára na
  primeira dimensão com diferença material, e a ordem é correctness ->
  verification_integrity -> reliability -> efficiency. Com PESOS bastaria ser
  suficientemente mais rápido para COMPRAR um pouco de incorrecção; com ordem
  léxica, um caminho 10x mais rápido e errado perde e a comparação nem chega a
  olhar para a velocidade.
- **BASELINE DECLARADO, nunca inferido de "quem tem mais amostra".** Com
  amostras empatadas, inferir escolhia o champion por ordem de dicionário, e um
  champion arbitrário torna a comparação inteira arbitrária — a dimensão
  skill_action nunca gerava candidata por causa disso (achado da bateria).
- **Correcção a M29/M20 que a validação com modelo real expôs:** a integração
  M29->M20 traduzia QUALQUER verificação falhada para UNVERIFIED, porque
  `supports_learning()` a recusa. Mas o efeito era que M30 só via sucessos, a
  taxa de sucesso de qualquer escolha tendia para 100% e a comparação
  champion/challenger perdia o sinal todo. Uma falha VERIFICADA é conhecimento
  verificado: volta a ser VERIFIED_FAILURE para M20/M30, e continua a NÃO
  reforçar memória nem skills (M14/M15), que é uma pergunta diferente.
- **ANTI-CIRCULARIDADE em três camadas:** `policy_version` no registo marca sob
  que policy cada desfecho nasceu; o predicado `nao_autojustificada` exige
  observações do champion com que comparar; `tasks_distintas >= 4` recusa uma
  amostra que é uma task repetida. Sem isto, uma policy provava-se a si própria.
- **BUG DE M29 CONFIRMADO E NÃO CORRIGIDO AQUI:** um critério que mapeia para
  vários verificadores trata discordância entre eles como CONFLICTING mesmo
  quando medem propriedades diferentes — `py_compile` a passar com `pytest` a
  falhar dá CONFLICTING quando FAILED seria preciso. Não corrigido porque o
  briefing de M30 proíbe alterar semântica de verificação, e mudar a regra de
  conflito sem bateria adversarial dedicada seria a pressa que M29 existe para
  desencorajar. Efeito: reduz a sensibilidade de M30 na direcção conservadora.
  PRIMEIRA PRIORIDADE DA MISSÃO SEGUINTE.
- **Excluir não-elegíveis enviesa o baseline para cima** (remove falhas da
  amostra). Simétrico entre champion e challenger e conservador, mas real e
  não compensado.
- Compatibilidade por ausência: `policy_store=None` reproduz o pré-M30 linha a
  linha. Baseline 1900 -> 2169 testes, zero regressões.

## M29.1 — semântica de desfecho de verificação (reparação)

- **Eram dois bugs, não um.** O reportado no fim de M30 (`py_compile` PASS +
  `pytest` FAIL -> CONFLICTING) trazia um segundo, mais caro e não reportado:
  `py_compile` PASS SOZINHO dava VERIFIED ao critério "os testes automatizados
  passam", sem um único teste ter corrido. Falso sucesso por fuga de critério,
  exactamente o que M29 existe para impedir.
- **Raiz única:** `_CRITERION_HINTS` era uma lista PLANA de prefixos relevantes.
  `check:py_compile` e `check:pytest` eram intermutáveis para o critério dos
  testes, logo um provava-o e o outro contradizia-o.
- **A correcção NÃO é "FAIL ganha a PASS".** Cada padrão declara dois
  conjuntos: `direct_evidence()` (prova ou desmente) e
  `prerequisite_evidence()` (condição necessária, não suficiente). A relação
  não é simétrica: `pytest` não é pré-requisito de "o código compila".
- **INVARIANTE:** evidência de pré-requisito NÃO é contraditória só porque um
  critério dependente falha depois. Conflito passou a exigir contradição sobre
  a MESMA proposição entre ORIGENS DIFERENTES. Duas leituras da mesma origem a
  discordar é leitura instável, não conflito de fontes.
- **Tabela de estados:** directa negativa -> FAILED; directa positiva com outra
  origem directa negativa -> CONFLICTING; directa positiva -> VERIFIED;
  só pré-requisito NEGATIVO -> FAILED (condição necessária falhada); só
  pré-requisito POSITIVO -> INSUFFICIENT (fuga de critério evitada); nada ->
  INSUFFICIENT (ausência nunca é falha).
- **Fronteira M20/M30 movida de propósito:** INSUFFICIENT/UNAVAILABLE/PARTIAL
  passam a `VERIFIED_PARTIAL` em `classify_outcome_trust()`, não a UNVERIFIED.
  Motivo: com UNVERIFIED o registo nem chegava a ser persistido e perdia-se o
  desfecho inteiro. A garantia "não aprender do que não foi verificado"
  pertence a `decision_policy.eligible_for_optimization()`, que continua a
  excluir por `verification_insufficient > 0` — e é lá que está testada.
  Isto alinhou uma INCONSISTÊNCIA INTERNA: `verification_outcome()` já
  documentava que um verificador ausente não é prova de falha, enquanto
  `classify_outcome_trust()` degradava na mesma.
- **Impacto medido em M30, corpus de 30 desfechos CODING (12/12/6):** ANTES,
  18 elegíveis, TODOS sucessos -> taxa de sucesso estruturalmente 100%, 12
  falhas reais excluídas como CONFLICTING e 6 falsos sucessos admitidos. Não
  era conservador como M30 escreveu: era CEGUEIRA A REGRESSÕES. DEPOIS, 24
  elegíveis (12 sucesso + 12 falha), 6 por provar excluídos. Nenhuma policy
  real afectada: `state/policies/decisions.json` não existia.
- **Bug lateral apanhado pela bateria:** `evidence_from_check()` fazia
  `bool(check["ok"])`, logo um check SEM veredicto (`ok=None`) virava falha.
  Ausência de evidência convertida em falha. Corrigido; `validation.py` nunca
  emite None, portanto não era alcançável pelo caminho real.
- **Custo:** separar directo de pré-requisito triplicava `map_criterion`
  (4,2 -> 13,5 us). `lru_cache` no classificador de critério devolve-o a
  3,6 us, abaixo do original. 0 LLM, 0 rede, 0 tools.
- Baseline 2169 -> 2213 testes, zero regressões. Benchmarks 20/20 e 34/34.

## M30.1 — integridade do ciclo de aprendizagem em runtime

- **PREFLIGHT: o ciclo estava LIGADO MAS INERTE.** Todas as transições WIRED
  (runtime chama `_verify_criteria`, `record_outcome`, `_decision_policy`;
  planeador chama `consult()`), e mesmo assim ZERO desfechos reais chegavam a
  M30. Não bastou auditar que as funções existem — foi preciso correr o
  runtime real para ver.
- **CAUSA:** `executive._SUCCESS_CRITERIA_BY_DOMAIN` declara para CODING
  "testes automatizados passam" E "comportamento pedido funciona". O segundo
  não tem `direct_evidence()` nenhum, logo fica INSUFFICIENT para sempre, logo
  `eligible_for_optimization` (que exigia `insufficient == 0` e
  `verificados + falhados >= criterios`) recusava TODAS as tasks de CODING.
  O mesmo em RESEARCH, DOCS, SECURITY e no critério por omissão: 5 de 8
  domínios com o learning estruturalmente morto.
- **INVARIANTE NOVO:** a elegibilidade conta sobre os critérios PROVÁVEIS.
  Campos novos, derivados do MESMO mapa de M29: `verification_provable`,
  `verification_unprovable`, `verification_unproven`. Um critério sem caminho
  de prova não é evidência em falta, está fora do que a verificação sabe dizer.
  `verification_unproven > 0` (por provar TENDO prova possível) continua a
  bloquear: a garantia de M29.1 fica inteira.
- **NÃO se resolveu baixando o critério declarado.** Trocar "comportamento
  pedido funciona" por algo provável seria declarar sucesso onde não se sabe.
- **Medição pelo caminho de runtime, 30 projectos reais com pytest a sério:**
  M30 (673c6a9) 0/30 elegíveis; M29.1 (9ce1f36) 0/30; M30.1 24/30. A medição
  sintética de M29.1 usava UM critério e por isso não viu o bloqueador.
- **`utility()` tinha uma dimensão a fingir que media.** `verification_
  integrity` subtraía CONTAGENS absolutas a uma FRACÇÃO: um critério por provar
  por task (garantido em CODING) punha o ruído a 1.0 e a dimensão a zero em
  qualquer amostra. Agora é cobertura (decididos/prováveis) menos ruído
  (conflito + por provar / prováveis), tudo em fracções.
- **Independência saiu do escalar.** Fica como sinal próprio
  (`verification_independence`), comparado em separado. Misturada, uma policy
  podia trocar independência por cobertura sem ninguém ver.
- **`monitor()` passou a ter eixos independentes, TODOS avaliados sempre:**
  correctness (queda >= 0.15), verifiable_rate, verification_integrity e
  verification_independence (queda >= 0.10). A ordem lexicográfica decide qual
  dá o NOME à reversão, não quais são avaliados. Correcção a melhorar não salta
  os eixos de verificação.
- **ACHADO NA DEMONSTRAÇÃO, não em teoria: A AMOSTRA APAGADA.** Uma policy que
  faz a verificação deixar de acontecer produz registos INELEGÍVEIS, que
  `observe_outcome` descartava — e a policy ficava a ser julgada só pelos
  poucos desfechos ainda verificáveis, onde parecia impecável. Fechado com
  `record_unverifiable()` + `verifiable_rate` prometida vs observada. Uma
  policy não melhora as métricas apagando a amostra.
- **`observe_outcome` não respeitava o scope.** `active_choice()` já o
  respeitava ao APLICAR; ao OBSERVAR não, e uma policy de CODING era julgada
  por tasks de RESEARCH. Corrigido com `_context_matches`.
- **Dois estados que não são regressão:** amostra dominada por menos de 3 tasks
  distintas -> OBSERVE; desfecho mais recente fora de `_OUTCOME_TTL` (30 dias)
  -> STALE. Não saber não é prova de regressão, e silêncio não é aprovação.
- **Runtime real com Ollama, estado isolado:** testes verdes -> VERIFIED /
  VERIFIED_SUCCESS; testes vermelhos -> FAILED / VERIFIED_FAILURE (0 conflitos);
  sem testes -> INSUFFICIENT / VERIFIED_PARTIAL, inelegível. A primeira
  tentativa de failure falhou porque o modelo hackeou a fixture
  (`return a + b + (1 if a == 2 and b == 2 else 0)`); a segunda usou um teste
  LOGICAMENTE INSATISFAZÍVEL e o modelo não lhe tocou.
- **Segurança de produção:** `state/policies/decisions.json` continua a não
  existir. Nenhuma policy activada em produção. Colecção Qdrant `m30_1_exp`
  isolada; `ai_memory` sem desfechos da experiência.
- Baseline 2213 -> 2260 testes, zero regressões. Benchmarks 20/20 e 40/40.

## M31 — Evolução controlada do sistema

- **UM alvo activo, dois declarados e recusados.** `SKILL_PROCEDURE` é o único
  que cumpre as seis propriedades exigidas (schema, versão, validação,
  reversão, valores limitados, dono existente). `DECISION_POLICY` fica
  `DELEGATED` (M30 já governa isso; duplicá-lo seriam duas respostas à mesma
  pergunta) e `PLANNER_CONFIG` fica `INELIGIBLE` (sem versão nem reversão
  próprias). Declarar e recusar, em vez de omitir ou inventar simetria.
- **`agent/evolution.py` é um módulo, não uma camada.** Stdlib apenas, zero
  LLM, zero rede, zero processos. Reusa `aggregate()` de M20 e
  `utility()`/`compare()`/`regression_check()`/`regression_axes()` de M30 em
  vez de reimplementar aritmética.
- **`capabilities_after <= capabilities_before`, sem excepção.** Nenhum modo
  de aprovação resgata uma proposta que expanda autoridade. Evoluir muda COMO
  se escolhe, nunca O QUE se está autorizado a fazer.
- **ARMADILHA: identidade da proposta.** Sem a impressão digital sha256 da
  mudança (e do scope) no `proposal_id`, duas hipóteses diferentes para a mesma
  versão do mesmo alvo colidiam e a segunda escrevia por cima da primeira,
  levando com ela estado e histórico. `put()` também passou a preservar campos
  de estado e a recusar reescrever propostas ACTIVE ou terminais. Encontrado
  pela bateria adversarial, não em revisão.
- **ARMADILHA: `PARTIAL` era invisível.** Em `verification.py::outcome_fields`,
  um critério `PARTIAL` (evidência positiva que não chega à profundidade
  exigida) não entrava em `verified`, `failed`, `conflicting` nem
  `insufficient`. Resultado: `verification_unproven == 0` — "nada ficou por
  provar" — exactamente quando tinha ficado. A elegibilidade já os recusava por
  outra via, mas a MEDIDA mentia, e é a medida que M30.1 e M31 lêem para
  decidir reversões. `PARTIAL` passou a contar em `verification_unproven`, mais
  um contador próprio `verification_partial`.
- **`verifiable_rate` entrou na ordem lexicográfica da sombra**, logo a seguir
  a `correctness` e nunca acima dela (`_decide()`). Sem isso M31 revertia uma
  evolução por degradar a taxa de verificabilidade e nunca a activava por a
  melhorar. Medido em runtime real: um procedimento que manda não correr os
  testes não baixa a correcção da amostra, faz desaparecer metade da amostra
  (`correctness=1.00` nos dois lados, `verifiable_rate` 0.667 vs 1.000).
- **ARMADILHA: observação duplicada.** O runtime observa no `finally` e quem
  varre a memória a seguir volta a observar: a amostra pós-activação duplicava.
  As taxas não mudavam mas `n` inflacionava, e é `n` que decide se já há
  amostra. `record_post_activation` passou a ser idempotente por `task_id`.
- **Sombra é observacional e fica rotulada:** `causal: False`,
  `evidence_mode: OBSERVATIONAL`. Uma versão nova de um procedimento não tem
  histórico próprio — se tivesse, já não era nova.
- **Reversão in place, mesma identidade.** `SkillRegistry.evolve()` altera o
  procedimento da MESMA skill com versão declarada, em vez de criar uma nova
  que supersede. Reverter tem de repor a mesma identidade, senão provenance,
  desfechos de M20 e `supersedes` passam a apontar para outra coisa.
- **Runtime real (Ollama, 3 réplicas com estado e colecções isolados, 14 tasks
  cada):** réplica 1 com 0/6 degradadas -> sombra TIE -> REJECTED por
  `efeito_material`; réplicas 2 e 3 com 2/6 e 1/6 degradadas -> champion
  `verifiable_rate` 0.667 e 0.833 contra 1.000 do challenger -> CHALLENGER por
  `verifiable_rate` -> gate 13/13 -> SHADOW -> APPROVED -> ACTIVE -> 4 tasks
  reais -> RETAIN. **Mecanismo demonstrado, eficácia NÃO estabelecida
  estatisticamente:** o efeito do procedimento fraco sobre a verificação é real
  mas não é determinístico, e 6 tasks por grupo não chegam para o quantificar.
  A réplica 1 fica no relatório precisamente por isso.
- **Armadilha da experiência:** sem fixar status/procedimento/versão da skill
  antes de cada task, o próprio M15 versiona-a a meio (caminho `VERSION`) e a
  variável independente deixa de estar fixa. M31 detecta o conflito e expira,
  mas não coordena os dois caminhos.
- **`AgentRuntime` monitoriza, não propõe.** Propor exige uma amostra que uma
  task não tem.
- **Segurança de produção:** `state/evolution/proposals.json` não existe em
  produção; nenhuma skill activada globalmente; colecções Qdrant da experiência
  isoladas (`m31_exp*`); `ai_memory` e `ai_skills` sem dados da experiência.
- Baseline 2260 -> 2355 testes, zero regressões. Benchmarks 20/20 (M29),
  40/40 (M30) e 35/35 (M31), todos os alvos a zero.

## M32 — Avaliação causal controlada

- **A lacuna que M32 fecha é de DESENHO, não de amostra.** M30/M31 comparam
  dois lados reais sem atribuir nenhum. `OBSERVATIONAL` nunca vira
  `CONTROLLED` por mais dados, intervalo mais estreito ou confiança maior. A
  natureza da evidência é propriedade do desenho.
- **Unidade experimental = task; `unit_id` = `task.id`.** Escolhido porque o id
  existe no momento da criação, ANTES de executar: atribuir a partir dele é
  impossível de contaminar com o resultado. `uuid4` não é reproduzível, mas a
  atribuição é (`sha256(seed|experiência|estrato|unidade) % 2`) e o id fica
  registado, por isso o replay reproduz o desenho.
- **A atribuição corre DEPOIS da policy no planeador e vence-a na dimensão sob
  teste.** Se a policy activa impusesse o seu valor, o braço deixava de ser
  atribuído e a experiência media a policy, não a hipótese. O valor aplicado
  vem do braço, nunca da recomendação.
- **ARMADILHA: braços de tamanho desigual.** O hash não equilibra. Medido: com
  16 unidades saiu 3/13, e as regras de paragem recusaram concluir. Forçar o
  equilíbrio exigiria contar quantos já caíram de cada lado, isto é, decidir o
  braço pela ordem de chegada — que é o que torna a experiência
  irreproduzível. Reporta-se (`balance()["arm_sizes"]`), não se corrige.
- **ARMADILHA: razão errada no diagnóstico.** `conclude()` dizia "intervalos
  sobrepostos" quando o que falhava era a LARGURA do intervalo. Diagnóstico
  errado manda recolher a coisa errada. Agora nomeia a condição que falhou, e
  devolve todas.
- **Zero estratos partilhados é CONFOUNDED, não INSUFFICIENT_DATA.** Os braços
  viram populações diferentes e mais amostra não os torna comparáveis. Pedir 2
  estratos e ter 1 continua a ser cobertura por completar (INSUFFICIENT_DATA).
  A distinção é entre "falta recolher" e "não é comparável".
- **Cinco classes de desfecho, não três:** SUCCESS/FAILURE/PARTIAL/
  UNVERIFIABLE/MISSING. `MISSING` é unidade atribuída sem desfecho.
  Missingness diferencial >= 0.20 entre braços é CONFOUNDED. É a lição de
  M30.1 aplicada ao desenho: não se ganha uma experiência apagando a amostra.
- **`CAUSALLY_SUPPORTED` exige SETE gates, todos sobre o desenho.** Nenhum
  modelo produz este estado, nenhuma contagem o produz sozinha.
- **Conclusão nunca é um `winner`:** SUPPORTED_EFFECT / NO_CLEAR_EFFECT /
  INSUFFICIENT_DATA / CONFOUNDED, sempre com effect+balance+simpson+stopping.
- **Paragem de segurança != conclusão.** SAFETY_STOPPED fecha com `conclusion`
  vazia e `claim=NOT_ESTABLISHED`. Colapso de correcção (0.35), de
  verificabilidade (0.30) ou de latência (3x).
- **M32 dá evidência, nunca autoridade.** `evidence_mode_for_proposal()` só
  sobe a CONTROLLED para EXACTAMENTE a mudança testada naquele alvo: evidência
  não atravessa entre hipóteses (é a versão causal do vazamento de critério de
  M29.1). Confirmado por AST que o módulo não chama `set_status`, `evolve`,
  `apply_evolution`, `activate` nem `chmod`, e não importa `random`.
- **`skill_procedure` é dimensão declarada mas NÃO se atribui em runtime:**
  quem escolhe o procedimento é M15, e substituí-lo a meio do planeamento era
  passar por cima do dono.
- **ARMADILHA: leitura de cópia congelada.** Uma experiência tem mais do que um
  escritor por construção (o runtime atribui e observa; quem a criou quer ler).
  Cada `ExperimentStore` lia a sua cópia do momento da abertura, e o relatório
  da experiência real dizia `assigned: 0` sobre 17 unidades no disco.
  Corrigido com `_refresh()` por mtime nas leituras. O mesmo padrão existe em
  `PolicyStore` (M30) e `EvolutionStore` (M31) e ali não deu por isso porque o
  escritor e o leitor eram o mesmo objecto.
- **Runtime real (Ollama, estado isolado, 24 tasks):** desenho skill_action
  BASELINE vs ADOPT; 17 unidades atribuídas antes de executar (11/6), 100%
  verificáveis nos dois braços, 0 MISSING; delta de success_rate +0.00 ->
  NO_CLEAR_EFFECT -> NOT_ESTABLISHED (6/7 gates causais passados, falhou
  `efeito_suportado`). A experiência fechou-se sozinha na 17.ª unidade e
  deixou de atribuir. **Mecanismo demonstrado; efeito NÃO estabelecido** —
  e é essa a diferença entre isto e "ADOPT parece melhor".
- Stdlib apenas, sem NumPy/Pandas/statsmodels. Atribuição ~85 us/unidade,
  análise completa ~2.9 ms sobre 60 unidades.
- Baseline 2355 -> 2432 testes, zero regressões. Benchmarks 20/20 (M29),
  40/40 (M30), 35/35 (M31) e 29/29 (M32), todos os alvos a zero.

## M33 — Integração de evidência causal

- **A lacuna era de CONSUMO, não de capacidade.** `rg` pelas pontes de M32
  (`evidence_for`, `evidence_mode_for_proposal`, `causal_claim`) fora de
  `agent/experiment.py` devolveu zero resultados: M32 produzia evidência que
  ninguém lia. M33 é a ligação, e só isso.
- **`strength` e `stance` são campos separados e nunca se colapsam.**
  `CONTROLLED` é propriedade do DESENHO; `SUPPORTED_EFFECT` é propriedade do
  RESULTADO. A experiência real de M32 tem força CONTROLLED e direcção
  INCONCLUSIVE ao mesmo tempo. Colapsar produzia "controlada logo apoia" ou
  "não apoia logo é fraca", e as duas estão erradas.
- **Os predicados de M33 são ANEXADOS aos gates, nunca substituem nenhum.**
  É a única forma de a afirmação "a evidência não aumenta autoridade" ser
  verificável em vez de prometida: uma conjunção só fica mais estrita quando
  cresce. Medido: M30 passa de 13 para 15 predicados, nenhum invertido.
- **ARMADILHA REAL: paragem por segurança sem `conclusion`.** SAFETY_STOPPED
  fecha com `conclusion` vazia, e a verificação `evidencia_concluida`
  descartava-a como "ainda a correr". Descartava-se assim exactamente o
  resultado negativo mais forte que existe. Corrigido com `source_status` no
  objecto de evidência. Encontrado pela bateria adversarial, não por leitura.
- **`hypothesis` tem de estar na evidência, não só `dimension`.** Sem isso,
  evidência de que `team_mode=True` ajuda sustentava um candidato que propõe
  `team_mode=False` no mesmo contexto. É a versão causal do vazamento de
  critério que M29.1 fechou.
- **`CONFOUNDED` derruba a força a OBSERVATIONAL** mesmo com desenho
  controlado. Um desenho confundido é um desenho que falhou.
- **`NO_CLEAR_EFFECT` não é apoio, não é refutação e não é veto.**
  `sem_evidencia_causal_contraria` só falha com `stance == "AGAINST"`. Um
  resultado nulo a bloquear o gate viraria um veto permanente sobre a hipótese
  que ele não conseguiu decidir.
- **`EvolutionProposal.evidence_mode` era auto-declarado.** Bastava escrever
  "CONTROLLED" para satisfazer `evidencia_suficiente_para_o_risco`. Novo
  predicado `evidencia_declarada_suportada`: sem evidência fornecida o tecto é
  OBSERVATIONAL, e `supported_mode` só sobe com `stance == "FOR"`.
- **§25 — o leitor congelado NÃO era só do `ExperimentStore`.** Reproduzido
  antes de corrigir: `PolicyStore` e `EvolutionStore` devolviam `None`/`0` para
  dados que outra instância tinha acabado de gravar. As escritas eram seguras
  (`_transaction` relê sob `flock`); as LEITURAS não. Um leitor que responde
  `active() == []` faz o runtime concluir que não há nada a monitorizar.
- **§25 — unicidade de activação era TOCTOU.** `activation_gate` verificava o
  conflito FORA da transacção. O invariante passou para dentro de
  `transition()`, sob `flock`, e levanta a excepção ANTES de escrever
  histórico: uma activação recusada não deixa transição fantasma no registo.
- **Runtime real (8 tasks, estado isolado): M30 propôs ZERO candidatas.**
  `skill_action` tinha ADOPT 21/1.00 e BASELINE 11/1.00 — sem efeito, logo sem
  candidata; `team_mode` e `verification_level` tinham zero amostras de um dos
  lados. O caminho de M33 executa (`_causal_evidence` devolve veredicto
  CONTROLLED/INCONCLUSIVE sobre a experiência real), mas não houve decisão
  para informar. É o comportamento certo, não uma demonstração.
- **O ramo CAUSALLY_SUPPORTED só foi exercitado por FIXTURE DECLARADA.** A
  evidência real do LUNA continua a ser NO_CLEAR_EFFECT. Qualquer número da
  parte B do cenário é do gerador de fixtures, não eficácia medida.

## M34 — Integração de longo horizonte e fiabilidade (2026-09-21)

Ver `docs/LUNA-LONG-HORIZON-INTEGRATION.md`. Sem camada conceptual nova:
cinco tarefas longas em runtime real, ataques cruzados entre camadas, e a
lista do que se partiu.

- **Preflight: 380 símbolos públicos, 305 alcançáveis do runtime.** O que não
  é alcançável muda o que se pode afirmar: `evolution.consider/propose/apply`
  e `activation_gate` **não têm call site no runtime** (o runtime só
  monitoriza), por isso §13 teve de ser conduzido por script. `hierarchy.
  mark_failed` também não é chamado por ninguém — nenhum nó é alguma vez
  marcado FAILED pelo runtime. E seis construtores de evidência independente
  (`adversarial`, `cross_source`, `differential`, `model_critic`,
  `team_agreement`, `world`) não têm consumidor: a verificação real fica quase
  sempre com uma via só.
- **ARMADILHA REAL: um `finally` engole `run()` inteiro.** O pós-processamento
  de aprendizagem vive num `finally`; uma excepção de store externa escapava
  aos dois `except` de `run()`, `self.store.save(task)` nunca corria e o
  REGISTO DA TASK DESAPARECIA. Reproduzido com o túnel do UM790 em baixo.
- **Guarda tudo-ou-nada apaga aprendizagem possível.** A primeira correcção
  envolvia o bloco inteiro num `try`: a store de skills em baixo impedia o
  registo do desfecho na store de memória, que estava boa. Passou a
  `_etapa(nome, fn)` — cada consumidor do desfecho falha sozinho, com `stage=`
  no evento. Foram os testes de M20 que apanharam isto, não a leitura.
- **`INSUFFICIENT_DATA` é sobre o MUNDO; `UNAVAILABLE` é sobre a
  INFRAESTRUTURA.** O planeador dizia a primeira quando devia dizer a segunda.
  Mesma lição de M33, aplicada uma camada abaixo.
- **404 de colecção inexistente NÃO é indisponibilidade.** Projecto novo ->
  colecção que nunca foi escrita -> 404 -> cinco tasks seguidas a registar
  "infraestrutura em baixo" com o Qdrant de pé, e a aprendizagem toda
  descartada. Só se devolve vazio depois de CONFIRMAR que o servidor responde
  e a colecção não existe. Efeito medido: 9 erros de infra -> 0; 2 eventos de
  aprendizagem -> 12; 2/5 conclusões correctas -> 4/5.
- **`media_probe` recusava `.png`** com o ffprobe por baixo a ler PNG desde
  sempre. A restrição era da lista (`MEDIA_IN_EXT`), não da ferramenta.
  Alargado só na INSPECÇÃO; converter/transcrever/extrair frames continuam
  restritos a vídeo e áudio.
- **FALSO FRACASSO 1/5, não corrigido de propósito.** Numa tarefa cujo produto
  É reportar que um ficheiro não abre, a falha de descodificação conta como
  "entregável quebrado" e a task fica FAILED com os cinco critérios
  deterministas VERIFIED. Corrigir isto é mexer no critério de conclusão de
  M29, e M34 não altera M29.
- **Repetir uma LEITURA não é desperdício.** A primeira versão do benchmark
  contava `run pytest` duas vezes como passo duplicado e falhava um alvo a
  zero. Correr a suite outra vez depois de corrigir é o comportamento certo; o
  alvo a zero é sobre ESCRITAS repetidas.
- **Cinco tarefas não fazem amostra, e o gate diz isso.** A proposta de
  evolução real chumbou em `proveniencia_suficiente` (2/3),
  `amostra_da_versao_actual` (0/3) e `tasks_distintas` (2/3), com os
  predicados de M33 todos a passar. Nenhuma policy activou, nenhum rollback
  real aconteceu nesta corrida.
- **RERANK: o aviso era do túnel, não da plataforma.** 8091/8092 chegam pelo
  UM790 como o Qdrant. Com túnel aberto: PLATAFORMA SAUDÁVEL. O
  `reranker.service` local (porta 8192) é outro serviço e não substitui aquele.
- **Veredicto**: ARCHITECTURE INTEGRATION *demonstrada*; LONG-HORIZON
  RELIABILITY *parcial*; SECURITY INTEGRITY *demonstrada*; REAL-WORLD EFFICACY
  **NÃO estabelecida** — o sistema comporta-se bem, não está demonstrado que
  aprende a fazer melhor.

## M34.1 — Fecho de capacidades do runtime e semântica de desfecho (2026-09-21)

Ver `docs/LUNA-RUNTIME-CAPABILITY-CLOSURE.md`. Missão de fecho, não de camada
nova: ligar o que a arquitectura diz estar ligado, DECLARAR o que fica de
fora, e separar falha de execução de resultado negativo esperado.

- **A auditoria de alcançabilidade tem de classificar, não contar.** 281
  símbolos runtime-reachable, 21 script-only por desenho, 17 library-only com
  razão escrita, 2 test-only declarados, **0 DEAD e 0 TEST_ONLY por explicar**.
  A regra que vale: nada fica público + documentado + testado + importante +
  silenciosamente inalcançável. Ou liga, ou declara.
- **A hierarquia era construída e ignorada.** 9–18 nós por task em M34, e
  `steps_done` a 0 em todos, zero nós RUNNING, zero FAILED — `mark_failed` não
  tinha um único chamador. Ligado em `_hierarchy_track` (progresso) e
  `_hierarchy_fail_node` (só onde M19 já classificou a falha como terminal).
  Corrida real: nó FAILED + dependente BLOQUEADO, que nunca tinha acontecido.
- **ARMADILHA REAL: observar o mundo em todas as tasks parte M17.** A ponte
  M11→M27 (`entities_from_world`) enchia o modelo global com 12 serviços por
  execução, mudava a chave material do contexto e a detecção de ciclo do
  execution controller deixava de disparar. Dois testes existentes apanharam-no.
  Passou a correr **só quando o plano declara `entity_ref`/`REQUIRES_STATE`**.
  Observar é um efeito, não uma leitura de conveniência.
- **`gather_evidence(world=...)` fazia `del world`.** Três peças escritas e
  testadas — `evidence_from_world`, a ponte M11→M27 e
  `should_escalate -> WORLD_STATE` — e nenhum produtor entre elas. Sem isso, um
  critério de estado ficava INSUFFICIENT para sempre, por construção.
- **Reverificar com evidência nova exige invalidar primeiro.** O segundo
  `verify_goal()` devolvia o resultado em cache e a evidência nova não mudava
  nada. `invalidate(criteria=[...])` restringe aos critérios por provar, sem
  deitar fora o que já estava verificado.
- **A polaridade é do CRITÉRIO e decide-se ANTES de qualquer saída
  antecipada.** Um critério negativo sem evidência nenhuma era registado como
  POSITIVE, e M20/M30 liam a polaridade errada.
- **ARMADILHA REAL: nem toda a evidência pode observar uma falha.** Medido na
  corrida A: o relatório da falha EXISTIA (`artifact:`) e os passos tinham
  corrido todos bem (`check:passos sem falha`) — as duas STRUCTURAL — e ambas
  foram lidas como "observou-se o contrário do esperado". O critério saiu
  FAILED exactamente quando a task fez o que lhe pediram. Só `DETERMINISTIC` e
  `WORLD_STATE` observam; **`claim:` nunca**, porque `evidence_from_claim` diz
  se o claim está bem suportado e o claim sobre um `pytest` FALHADO vem
  `ok=True`.
- **Nomear o critério com o pedido inteiro arrasta pistas alheias.** Um pedido
  que mencionava `calculo.py` fazia o critério negativo exigir evidência de
  cálculo de dados; veredicto CONFLICTING por causa de palavras sem relação.
  `negative_clause()` usa só a cláusula que declarou a condição negativa.
- **PARTIAL conta para "esta falha era a esperada?".** A profundidade HIGH
  exige caminho independente, e um critério negativo com UMA observação
  determinística fica PARTIAL. Exigir VERIFIED em
  `satisfied_negative_origins()` devolvia `VERIFIED_FAILURE` a M20 — a poluição
  que a missão existe para impedir. São perguntas diferentes: "foi observada" e
  "está provada ao nível exigido".
- **O falso fracasso de M34 fechou.** `E_multimodal` estava COMPLETED com
  `falha_reportada` VERIFIED; re-corrida da bateria M34: **falso_fracasso 0/5**
  (era 1/5). As outras dimensões variam com o modelo, não com esta missão.
- **M31 continua OPERATOR-ONLY, por decisão.** Auditado e deliberadamente NÃO
  ligado; `test_z12` garante-o por alcançabilidade, não por intenção. Isto não
  é runtime autonomous evolution, e o documento di-lo por escrito.
- **`EXPECTED_NEGATIVE_RESULT` quase não aparece em produção**: os critérios
  genéricos do Executive ("conteúdo validado contra o pedido") não têm forma de
  prova, ficam INSUFFICIENT, e a classe exige todos VERIFIED. O efeito de §9
  chega a M20/M30 pelo TRUST (`VERIFIED_PARTIAL`, nunca `VERIFIED_FAILURE`).
  Propriedade pré-existente de M29, não introduzida aqui.
- **Veredicto**: RUNTIME CAPABILITY CLOSURE *demonstrada*; OUTCOME SEMANTICS
  *demonstrada*; LONG-HORIZON *não reavaliado nesta missão* (a bateria M34 foi
  re-corrida, mas o horizonte longo não é o que aqui se mediu); AUTONOMOUS
  EVOLUTION **OPERATOR-ONLY**.

## M35 — PILOTO A (stress de horizonte longo). Em curso, não concluída

Preflight feito antes de escrever código; só o cenário A foi corrido, por
decisão explícita: não construir os restantes cenários antes de saber se uma
tarefa de CODING real passa dos 30 passos.

- **Tecto de passos é real e binário.** `AgentConfig.max_steps` = 36 por
  omissão, contado sobre `task.steps` ACUMULADOS (`runtime.py:753-755`), sem
  reposição na retoma e partilhado por todos os nós da hierarquia. A réplica 3
  do piloto fez **39 passos**: com o default de produção teria sido cortada aos
  36 sem terminar. O piloto corre com `AI_MAX_STEPS=150` por ambiente, no
  harness; `agent/config.py` não foi tocado.
- **A janela do planeador é de 12 acções** (`planner.py:174`, `history[-12:]`),
  sem qualquer sumarização do que veio antes. Ao passo 39 o modelo vê o
  objectivo, o plano e as últimas 12 acções. Não se resolve por configuração.
- **FALSA CONCLUSÃO em 3 de 3 corridas.** Todas terminaram `COMPLETED` com o
  veredicto determinista `FAILED`. Duas causas encadeadas, ambas a montante da
  verificação:
  1. O Executive derivou, nas três, o MESMO critério único e vazio —
     `"execução concluída sem falhas não corrigidas"` — para um pedido com três
     entregáveis nomeados (pytest verde, RELATORIO.md, INVENTARIO.md). Nenhum
     critério refere um artefacto. Verificação nenhuma pode provar entregáveis
     que nunca foram critério.
  2. `task.status` não consulta a verificação. M29 devolveu `INSUFFICIENT`
     (0 de 1 verificado) nas três, e na réplica 3 a própria
     `task.validation.verdict` foi **FAIL** — e o status ficou `COMPLETED` na
     mesma. É exactamente o que M35 proíbe: COMPLETE a surgir de a execução ter
     terminado.
- **A hierarquia sabia.** Réplica 1: 10 nós, por `readiness()` 3 FAILED, 5
  BLOCKED, 2 DONE. Réplica 3: 9 nós, 7 FAILED, 2 BLOCKED, 0 verificados. Com 8
  de 10 nós por fazer, a task fechou como concluída. Nota de medição: `BLOCKED`
  é estado DERIVADO por `hierarchy.readiness()`; contar o campo `status`
  persistido dá 0 e engana.
- **A decomposição é intermitente**: réplica 2 correu com hierarquia de ZERO
  nós (complexidade abaixo de MODERATE), as outras duas com 9-10.
- **Contaminação de produção encontrada no preflight**: 66 pontos de
  `project_id=m341` dentro da colecção de PRODUÇÃO `ai_memory` (63 OUTCOME), e
  7 em `ai_skills`, a par das colecções isoladas `m341_*`. O isolamento é do
  LANÇADOR, não do runtime: um `./bin/ai --project m341` escreve em produção.
  Nada foi apagado. Nenhuma corrida de M35 pode passar por `./bin/ai`.
- Falhas REAIS de modelo/tool ocorreram naturalmente (0, 1 e 4 nas três
  corridas), além das injectadas — o piloto não precisou de fabricar falhas.
- Ainda POR PROVAR nesta missão: checkpoint/resume sob SIGKILL, estado obsoleto,
  verificação intermédia consumida por critério posterior, e os restantes
  cenários. Não afirmar long-horizon reliability com base neste piloto.

## M35 — FASE 1+3: gate de conclusão e critérios ancorados no pedido

- **A contradição tinha duas causas independentes, ambas necessárias.**
  Derivação: `success_criteria` vinha de uma TABELA POR DOMÍNIO
  (`executive._SUCCESS_CRITERIA_BY_DOMAIN`), nunca do pedido — um entregável
  nomeado no texto não tinha como virar critério. Gate: `runtime.py` atribuía
  `COMPLETED` sem ler verificação nenhuma; `verdict=FAIL` só bloqueava se
  `deliverable_broken` (checks de `content`), por isso um FAIL de nível
  `execution` passava.
- **O routing perde informação antes disso.** `route()` devolveu
  `capabilities=[OPS,DOCS,CODING]` e só `intent` (=OPS, por «pacote») é usado.
  OPS é uma das 5 capabilities sem entrada na tabela (com GENERAL/STUDY/PM/
  VISION) → `dict.get` silencioso → default inverificável.
- **O default era estruturalmente inverificável**: "execução concluída sem
  falhas não corrigidas" não casa com nenhum `_CRITERION_HINTS`, logo
  `map_criterion` devolve "não há forma conhecida de provar este critério" e o
  estado é INSUFFICIENT para sempre. Não era um critério fraco: era prosa.
- **`TaskState.INCOMPLETE`** (novo, terminal): execução acabou, objectivo NÃO
  provado. Nunca sinónimo de FAILED — `INSUFFICIENT` chega a `UNCERTAIN` e sai
  INCOMPLETE, nunca FAILED automaticamente. Os consumidores que testam
  `== COMPLETED` ou `in (COMPLETED, FAILED)` excluem-no por construção: uma
  task por provar não entra no learning nem promove skills.
- **`verification.gate_completion()`**: mesmos resultados por critério, mesma
  agregação (`_agregar_completion`, extraída), subconjunto RELEVANTE. Relevante
  = critério DECLARADO pelo pedido (sempre, inclusive INSUFFICIENT) + qualquer
  critério REFUTADO (FAILED/CONFLICTING). Um critério que o sistema inventou e
  sobre o qual não reuniu evidência não bloqueia: bloquear seria inventar um
  fracasso, o espelho exacto do defeito.
- **Assimetria que é o princípio**: o sistema deixa de se atribuir critérios que
  nunca poderá provar (filtrados em `establish_goal`, registados em
  `criteria_dropped`), mas NUNCA remove um critério declarado pelo utilizador
  por não o saber provar — esse fica e fica INSUFFICIENT, honestamente.
- **`executive.declared_deliverables()`**: parsing determinístico, sem LLM.
  Ficheiro nomeado + verbo de criação (PT e EN) na mesma janela, e NEGAÇÃO
  rejeita. Sem a negação, "não escrevas nada em producao.py" gerava o critério
  "producao.py existe" e obedecer à instrução dava FAILED.
- **`_matches()` compara prefixos de origem**, por isso `artifact:` casaria com
  QUALQUER artefacto: o critério do RELATORIO.md ficaria verificado por causa de
  um estatistica.py escrito a meio. Por isso a evidência do entregável é
  `check:entregavel:<nome>`, produzida por `validation.py` ficheiro a ficheiro.
- **Resultado medido (mesmo cenário, mesmo modelo)**: antes 3/3 corridas
  `COMPLETED` com determinista `FAILED` e 0 critérios verificados. Depois: run4
  verificação 2/2 com os dois entregáveis como critério; run5 determinista
  COMPLETE 7/7 e **falsa conclusão 0**.
- **FALSO FRACASSO É AGORA O MODO DE FALHA** (run5): trabalho 7/7 correcto e
  task INCOMPLETE, porque `required_depth()` deu HIGH e HIGH exige caminho
  INDEPENDENTE — a existência de um ficheiro tem uma origem só
  (`independent_paths=1` → PARTIAL). Em run4 o mesmo critério chegou a VERIFIED
  por haver evidência corroborante a mais. Política pré-existente de M29, NÃO
  alterada nesta missão. Correcção conhecida e não aplicada: fazer
  `evidence_from_artifact` casar por NOME, dando ao entregável uma segunda
  origem independente.
- **Fraqueza de M29 tornada user-facing**: uma tool que falha e é reparada por
  outra (`claim:tool:doc_read` ok=False + `claim:tool:read_file` ok=True) conta
  como duas origens independentes em desacordo → CONFLICTING → INCOMPLETE.
  Antes era inofensiva porque ninguém lia o resultado.

## M35 — FASE 16: o falso fracasso. Existência é STRUCTURAL, não DETERMINISTIC

A correcção registada acima como "conhecida e não aplicada" (fazer
`evidence_from_artifact` casar por NOME) foi **rejeitada e não é a que está no
código**. Dois leitores do mesmo ficheiro continuam a ser uma origem só: o
índice do `ArtifactStore` e um `stat()` ao disco são duas observações do mesmo
facto, e contá-las como corroboração independente seria exactamente a falsa
independência que M29 existe para impedir.

- **A causa não era a regra de independência, era a classificação.** M29 já só
  exige caminho independente a critérios cujo `attainable_level()` chega a
  DETERMINISTIC (`precisa_ind` em `verify_criterion`). A existência de um
  ficheiro nunca lá devia ter chegado: prova que o ficheiro está lá, nunca que
  está certo. É a mesma leitura que `evidence_from_artifact` já fazia
  ("existir NÃO prova correcção semântica — por isso isto é STRUCTURAL").
  `_PREFIX_CEILING["check:entregavel:"] = "STRUCTURAL"` é a correcção inteira.
- **INVARIANTE: `attainable_level()` escolhe a família MAIS ESPECÍFICA.**
  Escolhia a primeira que correspondia por ordem de inserção do dict, e
  `"check:entregavel:X".startswith("check:")` parava logo na família genérica.
  A entrada específica nunca era alcançada. Qualquer entrada nova em
  `_PREFIX_CEILING` que seja sub-família de outra depende disto.
- **INVARIANTE: `_ORIGEM_EXACTA` em `_matches()`.** Um prefixo que nomeia o
  recurso inteiro casa na FRONTEIRA (igual, ou seguido de `#`). Sem isto,
  `check:entregavel:RELATORIO.md` casava com
  `check:entregavel:RELATORIO.md.bak` e um ficheiro de backup provava o
  entregável. As famílias genéricas continuam a casar por prefixo, que é o que
  querem dizer (`check:media` cobre "check:media produzido: x.mp4").
- **Segurança do parsing de entregáveis.** `_FICHEIRO_NOMEADO` começa a casar
  no primeiro alfanumérico, por isso "../../segredos/creds.json" era capturado
  como "segredos/creds.json" — um caminho de fuga a passar por relativo e
  limpo. Descartam-se nomes absolutos, com `..`, ou precedidos de `/ \ . ~`.
  `validation.py` exige ainda que o caminho RESOLVIDO fique dentro do
  workspace, o que cobre o symlink para fora.
- **Cadeia real reproduzida sobre o estado gravado do run5** (sem LLM):
  `depth=HIGH` veio de `passo de risco PRIVILEGED` (passo 23, `run python -c`),
  não do `verification_level` (STANDARD). Um único passo privilegiado a meio da
  task levantava a fasquia de TODOS os critérios, incluindo "ficheiro existe".
  Depois: ambos os entregáveis VERIFIED com `independent_paths=1`, gate
  COMPLETE — e `os testes automatizados passam` continua PARTIAL em HIGH,
  prova de que a correcção é específica do critério e não enfraqueceu M29.
- **Impacto medido em M20/M30** (mesmo estado, antes/depois):
  `verification_unproven` 2 → 0, `verification_partial` 2 → 0,
  `verification_verified` 0 → 2, `supports_learning` False → True. Antes, uma
  task de coding correctamente entregue era permanentemente inelegível para a
  optimização de decisões de M30 e excluída do reforço de memória de M20.
- **Achado da revisão adversarial, corrigido: `check:entregavel:` contaminava
  a família genérica.** `_matches()` compara por prefixo, e a origem do
  entregável vive dentro de `check:`. Consequências REAIS, ambas reproduzidas:
  (a) a existência de um ficheiro verificava o critério de domínio DATA
  "cálculo/validação de dados confirmado de forma independente" sem ninguém
  ter lido o conteúdo; (b) `check:entregavel:X` e `artifact:<id>` do MESMO
  ficheiro contavam como duas raízes de origem → VERIFIED em HIGH com
  `independent=True`, falsa independência com outro nome. Regra aplicada: uma
  evidência que nomeia UM ficheiro só é lida por um critério que nomeie o
  mesmo ficheiro. Origens genuinamente distintas (`check:pytest` +
  `artifact:<id>`) continuam a contar duas.
- **`level: "content"` do check de entregável fica como está, de propósito.**
  Seria mais honesto que a existência produzisse método STRUCTURAL, mas
  `level == "content"` é lido por 6 módulos (planner, outcome_learning,
  skill_governance, runtime, memory_governance, validation) e é o que faz um
  entregável em falta dar veredicto FAIL. Mudá-lo enfraquecia o sinal de
  falha para corrigir um problema que se resolve no mapeamento. O tecto do
  critério já faz o trabalho.
- **Parsing: dois falsos apanhados na revisão.** `\b` final casava
  "RELATORIO.md" dentro de "RELATORIO.md.bak" (pedir uma cópia de segurança
  gerava o critério de um ficheiro que ninguém pediu → falso fracasso); e a
  primeira guarda contra travessia rejeitava `./x.md`, que aponta para o mesmo
  sítio que `x.md`. Agora o prefixo truncado é reconstruído e só `./` passa.
- **Limite conhecido, não corrigido**: o check de entregável prova existência
  e não-vazio, nunca PROVENIÊNCIA. Um hardlink (ou um `cp`) de conteúdo
  pré-existente satisfá-lo. O symlink para fora do workspace está fechado
  (`resolve()` + `is_relative_to`); o hardlink não é distinguível de um
  ficheiro escrito, e nunca foi essa a afirmação.
- **A MESMA classe de falsa independência continua ABERTA na família media,
  e é PRÉ-EXISTENTE** (não é de M35, nada aqui lhe tocou). Medido:
  `check:media produzido: x.mp4` e `check:media decodifica: x.mp4` são duas
  checagens do MESMO ficheiro e `_origin_root()` só corta em `#`, por isso
  contam duas raízes. Efeito real com `depth=HIGH`: o critério "artefacto de
  media existe e decodifica correctamente" sai VERIFIED com
  `independent=True` e nível CROSS_CHECK sem qualquer segunda fonte. O mesmo
  vale para `artifact:<id>` + `check:media produzido: <mesmo ficheiro>`.
  Decisão: NÃO corrigido nesta ronda (alterava a semântica de M29 fora do
  âmbito autorizado). Fica identificado com reprodução.
- **Porque `(?!\.\w)` e não `(?!\.(?:extensões)\b)`**: a segunda forma é mais
  "precisa" mas devolve `['RELATORIO.md']` para "escreve RELATORIO.md.bak",
  ou seja, reintroduz o falso entregável. Um nome truncado não é de confiança
  independentemente de o sufixo estar ou não na lista de extensões. Custo
  aceite e medido: "RELATORIO.md.depois" (ponto sem espaço antes da palavra
  seguinte) perde o entregável, falhando para o lado do silêncio.

## M35.2 — REQUIREMENT COVERAGE GATE (2026-09-22)

**A regra.** Um requisito que o pedido declara e que o sistema RECONHECE mas
não sabe provar impede a conclusão. O estado é `INCOMPLETE`, nunca `FAILED`:
ausência de prova não é refutação. A cadeia é
`pedido → declared_requirements → covered/uncovered → criteria → verification`.

**O defeito que fecha.** `declared_deliverables` parava no nome do ficheiro e
descartava em silêncio tudo o que vinha a seguir. "escreve RELATORIO.md" e
"escreve RELATORIO.md com uma linha por problema" eram indistinguíveis, e a
única proposição que alguma vez chegava a ser critério era "o ficheiro
existe". Medido no piloto de M35: relatório com 4 dos 7 problemas dado por
entregue, com 2/2 critérios VERIFIED.

**Dois tipos de requisito, e só dois.** `deliverable` (ficheiro que o pedido
manda criar) e `content` (condição ESTRUTURADA sobre o conteúdo desse
ficheiro). Um requisito de conteúdo é sempre ancorado num entregável
declarado: sem ficheiro nomeado junto de um verbo de criação não sai daqui
requisito nenhum. É essa âncora que impede "usa pytest para validar" — um
MÉTODO — de virar condição de aceitação.

**`_PROVA_POR_REQUISITO` é o invariante central.** Uma entrada é uma afirmação
de capacidade: "o sistema sabe decidir isto". `deliverable` tem
`check:entregavel:<nome>`. `content` NÃO tem entrada, e é por isso que fica
UNCOVERED e bloqueia — não por ser mais importante, por não haver como o
provar. Acrescentar um tipo exige as duas pontas: um produtor de evidência em
`validation.py` e um padrão em `verification._classify_criterion`. Sem as
duas, `requirement_criterion` devolve `""` e o requisito continua, bem, por
cobrir.

**Porque um critério de conteúdo NÃO é inventado em texto livre.** Medido:
`direct_evidence("conteúdo de RELATORIO.md conforme pedido")` devolve
`['artifact:']`, porque `_CRITERION_HINTS` casa `\brelat[óo]rio` com `re.I`.
Um critério assim ficaria dado por provado por QUALQUER artefacto da task —
seria o falso sucesso de volta com outro nome. Daí a dupla condição em
`requirement_criterion`: molde conhecido E `direct_evidence` não vazio.
Fixado em teste; se esse teste mudar, rever o registo antes de assumir que
passou a haver via de prova.

**Só formas estruturadas.** Cardinalidade distributiva ("uma linha por X"),
formato nomeado, secção exigida, contagem mínima. Prosa livre ("com o
resumo") NÃO conta, e é escolha, não descuido: um requisito que nem um humano
decide sem reler o pedido inteiro é descrição, não condição de aceitação.
Detectá-lo tornava INCOMPLETE o estado terminal de quase toda a task que
escreve um documento, e um aviso constante aprende-se a ignorar.

**De quem fala a condição: três tentativas de fronteira de frase, todas
erradas, e a razão pela qual a pergunta estava mal posta.** Ter a forma de um
requisito não chega — "escreve notas.md; o script usa pelo menos 3 threads" tem
a forma toda e fala do SCRIPT. As três versões perseguiram o separador:
- `[.!?](?:\s+[A-ZÀ-Ý]|\s*$)` — só cortava antes de maiúscula, e inventava o
  requisito sobre notas.md a partir da frase que fala do script.
- `[.!?](?=\s|$)` — cortava em qualquer ponto e decapitava a cláusula em
  "i.e.", "p. ex.", "e.g.", "vs.", "secao 1.", "v. 2.".
- `^\s*[.!?]|[.!?](?:\s+[A-ZÀ-Ý]|\s*$)` — fechava a string literal do
  bloqueador e não a classe: o mesmo falso positivo voltava com `;`, `,`, `:`,
  `—`, `\n`, parênteses, aspas ou só a conjunção "e", todos mais comuns num
  pedido real do que um ponto final isolado. **Enumerar pontuação é enumerar
  sintomas**, e foi o segundo ciclo de revisão a mostrá-lo.

**O que ficou (`_LIGACAO`, lista fechada).** O que distingue os dois casos não
é onde a frase acaba, é a ANEXAÇÃO: uma condição sobre o ficheiro liga-se-lhe
directamente ("RELATORIO.md **com** uma linha por problema"), uma condição
sobre outra coisa tem de a nomear primeiro. Entre o nome e a condição só pode
existir ligação de uma lista FECHADA. É a lista ser fechada que mata a classe
inteira: "script", "dashboard", "API", "teste" nunca lá estão, por mais
pontuação que se lhes ponha à volta. Testa-se só a PRIMEIRA condição da janela,
sem perda — a ligação de qualquer condição posterior contém esta inteira.

**A assimetria que justifica a escolha:** um requisito inventado tranca a task
para sempre e nenhum trabalho o desbloqueia (`content` é sempre
`covered=False`); um requisito perdido devolve o comportamento anterior a
M35.2. Dos dois erros só um tem saída. Por isso, em caso de dúvida, não se
detecta.

**Limites aceites, fixados em teste para não serem descobertos por acidente:**
uma cláusula legítima separada do nome por texto fora da lista fechada perde-se
— `"relatorio.md i.e. com pelo menos 3 linhas"`, `"RELATORIO.md (ver seccao
3.1) com uma linha por bug"`, `"manual.md secao 1. com pelo menos 2
exemplos"`. Em contraste, `"escreve RELATORIO.md. deve ter uma linha por bug"`
PASSA a ser detectado: "deve ter" é ligação e não introduz sujeito novo, por
isso a condição continua a ser sobre o ficheiro. O mesmo ponto final que separa
a frase do script não separa nada aqui, e é esse par que mostra que a regra é
sobre ligação e não sobre pontuação.

**Bloqueador de custo, corrigido.** `_PREFIXO_TRUNCADO.search(texto[:m.start()])`
corria sobre o prefixo INTEIRO do pedido. `[\w.\-/\\~]+$` sem âncora inicial
força tentativas a partir de todas as posições: 60 KB de bloco colado antes de
um ficheiro nomeado = **14.709s**, e `task.request` não tem tecto de
comprimento. Atingido DUAS vezes por task (`establish_goal` e
`validation.py:140`). Com a janela de 64: 0.001s a 60 KB, 0.003s a 200 KB.
A janela não afrouxa o anti path-traversal — só pode dar três respostas
(nada, `./`, outra coisa) e um prefixo mais longo do que ela cai sempre na
terceira, que é a que descarta. Confirmado por fuzz diferencial de 200 000
casos contra a versão sem janela: zero divergências.

**O custo real do gate, medido e não escondido.** No piloto A sobre o código
final o agente fez o trabalho TODO certo (avaliador determinista externo
7/7) e a task terminou `INCOMPLETE` na mesma, porque os dois requisitos de
conteúdo não têm via de prova. É o comportamento especificado — o sistema não
SABE que o trabalho está bom — mas significa que **hoje qualquer pedido com
uma cláusula de conteúdo estruturada termina sempre INCOMPLETE**. O
desbloqueio não é afrouxar o gate: é fornecer a via de prova em falta (um
verificador de conteúdo que produza `check:conteudo:<nome>` e a entrada
correspondente em `_PROVA_POR_REQUISITO`). Milestone seguinte.

**Não se criou segunda state machine.** `gate_completion` ganhou a terceira
fonte de bloqueio, que não vem dos resultados mas da AUSÊNCIA deles. A
cobertura só TIRA, nunca dá: rebaixa `COMPLETE` para `UNCERTAIN` e deixa
`FAILED`/`CONFLICTING` como estão, porque uma refutação é informação mais
forte do que uma lacuna e trocá-la por "não sei" perdia a razão real.

**Contradição de estado que quase passou.** O ramo `INCOMPLETE` de
`sync_completion_from_task` usava `verification_completion`, que desconhece
requisitos por cobrir: uma task bloqueada pelo gate gravava
`completion_state="COMPLETE"` com `status=INCOMPLETE`. Passou a chamar
`gate_completion` primeiro. Quem pôs a task em INCOMPLETE foi o gate, e é o
gate que sabe porquê.

**Fronteira entre os dois motivos de bloqueio**, fixada em teste: um ficheiro
pedido e AUSENTE é refutado por evidência real (`check:entregavel:`) e
`FAILED` é a resposta certa. A cobertura não o amacia para "não sei".

**M20/M30 não recebem nada.** `INCOMPLETE` fica excluído por construção,
porque os consumidores testam `== COMPLETED` ou `in (COMPLETED, FAILED)`.
Verificado nas três corridas: 0 ficheiros em `policies/` e `control/`.

**Limitação pré-existente de M35, NÃO corrigida:** "escreve notas.md sobre os
3 bugs encontrados no modulo auth.py" inclui `auth.py` como entregável, porque
o verbo de criação cai dentro da janela de 140 chars. Corrigi-lo exige mexer
em `_JANELA_DE_CRIACAO`, fora do âmbito desta milestone.

### Fecho de M35.2 — a corrida que prova o gate (2026-09-22)

O piloto A voltou a correr sobre o código final, em estado isolado
(`M35_BASE=~/.cache/luna-m35/2e`, fora de `/tmp` — a corrida anterior
perdeu-se toda num reboot, `/tmp` é tmpfs). 29 passos, 27 ok, 2 falhas
injectadas e reparadas, 0 replans, 33 chamadas ao modelo, 190s.

Esta corrida é mais forte do que a descrita acima em "o custo real do gate",
e é a demonstração que faltava. Lá o avaliador determinista externo dava 7/7 e
o `INCOMPLETE` era conservadorismo puro — correcto por desenho, mas sem
provar que o gate apanha alguma coisa. Aqui o externo deu **6/7, com
`relatorio_de_correccoes` FAILED**: o modelo escreveu os dois ficheiros e o
conteúdo do RELATORIO.md não cumpre o formato pedido. O estado interno:

    declared_requirements   deliverable:RELATORIO.md   covered=True
                            content:RELATORIO.md       covered=False
                            deliverable:INVENTARIO.md  covered=True
                            content:INVENTARIO.md      covered=False
    declared_criteria       entregável RELATORIO.md existe
                            entregável INVENTARIO.md existe
    verificação             2/2 VERIFIED
    completion_state        UNCERTAIN
    task.status             INCOMPLETE
    falsa_conclusao 0 · falso_fracasso 0

Ou seja: os dois critérios que o sistema SABE provar estão ambos VERIFIED, e
sem M35.2 isto saía `COMPLETED` — exactamente a falsa conclusão que a
milestone existe para eliminar, com um avaliador independente a confirmar que
o trabalho estava mesmo incompleto. O `INCOMPLETE` não foi cautela: foi
substantivamente certo.

`falso_fracasso=0` porque o determinista também não diz COMPLETE. Registar que
**`falso_fracasso` não está em `ALVOS_ZERO`** e nunca esteve: enquanto
`content` não tiver via de prova, uma corrida em que o modelo acerte no
conteúdo produz `falso_fracasso=1` com `exit 0`. Não é regressão, é o custo já
documentado — mas não se pode ler o exit code como se cobrisse esse alvo.

**Full suite: 2750 passed, 20 skipped, 0 failed**, na working tree completa
(107.9s). `tests/test_m35_requirements.py` isolado: 45 passed.

**A baseline histórica continua NÃO reproduzível, e não se declara como tal.**
`3c98a7a` isolado dá 2470 passed / 168 failed, porque `agent/runtime.py`
referencia `config.sectools_enabled` e `agent/config.py` — que define o
atributo — está fora do commit por decisão explícita. Qualquer comparação
antes/depois desta milestone é feita dentro da mesma working tree, ou não é
feita. Números de corridas anteriores (2661/2659/2723) não são comparáveis
com 2750 e não devem ser usados como referência.

## M35 — FECHO FORMAL: CLOSED WITH KNOWN LIMITATIONS (2026-09-23)

`M35 = CLOSED WITH KNOWN LIMITATIONS`. Não "COMPLETE": neste sistema `COMPLETE`
é um `completion_state` e `COMPLETED` um `TaskState`, e reusar a palavra para a
milestone criava a confusão que ela existe para eliminar.

**Última alteração de produção da milestone: rc=1 deixa de ser falha do passo.**
O returncode viaja pelo canal estruturado de M26.1 para `step.exit_code`; a porta
`_is_red_test_result` exige quatro condições; `cause_key()` ganha sufixo `exit<N>`.
Detalhe e invariantes em `.claude/NOTAS.md`. Medido no run `1d28a8dac566`
(~/.cache/luna-m35/rc1): 2 × rc=1 com zero diagnóstico e zero `node_failed`,
4 × rc=2 diagnosticados sob `run:UNKNOWN:exit2`. Contrafactual: sem o patch
haveria mais 2 `node_failed`.

**O `falso_fracasso=1` desse run foi PREVISTO neste ficheiro a 2026-09-22** (ver
fecho de M35.2): enquanto `content` não tiver via de prova, uma corrida em que o
modelo acerte no conteúdo produz `falso_fracasso=1`. Classificação: *benchmark
semantic mismatch / exposed design limitation*, NÃO bug do runtime. Auditado por
A/B determinístico sobre os dois checkpoints reais: remover os requisitos
`kind == "content"` de `declared_requirements` flipa `gate_completion` de
UNCERTAIN para COMPLETE nos DOIS runs, com `verified` inalterado em 2/2. O gate é
invariante entre baseline e pós-patch; o que mudou foi o trabalho ficar feito.

**Três coisas distintas, a não colapsar:** `TaskState.FAILED` = falha real;
`TaskState.INCOMPLETE` = prova insuficiente; `falso_fracasso` do harness = métrica
externa que hoje agrupa `INCOMPLETE` como fracasso (`benchmark_m35_stress.py:265`,
`diz_feito = status == "COMPLETED"`). Nunca esteve em `ALVOS_ZERO`.

**Passa para M36, lista fechada:** (1) requisitos `content` sem via determinística
de prova; (2) `RESEARCH` para UNKNOWN é no-op; (3) planner devolve JSON válido sem
`tool` nem `done` (passos 24 e 26 do run rc1); (4) `history` reconstruída perde
passos FAILED (run `3c219309da4d`); (5) contadores de replans com semânticas
divergentes; (6) decidir explicitamente a relação entre critérios verificáveis
satisfeitos, requisitos sem via de prova, `INCOMPLETE` e `COMPLETED`.

**Armadilha de commit ainda aberta:** `git show HEAD:agent/runtime.py` referencia
`sectools` em 4 sítios e `HEAD:agent/config.py` não define `sectools_enabled`.
`99880e1` isolado está partido, tal como `3c98a7a`. Qualquer commit que toque em
`agent/runtime.py` tem de levar `agent/config.py` junto.

**Suite: 2797 passed, 20 skipped, 16 subtests** (98.80s, working tree completa).
Referência anterior: 2750 (2026-09-22). Os ficheiros novos somam 49 testes
recolhidos; a diferença de 2 face a 2799 fica registada por explicar.

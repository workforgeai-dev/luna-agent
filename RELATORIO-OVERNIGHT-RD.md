# RELATÓRIO OVERNIGHT R&D — 2026-09-18/19

Missão autónoma de R&D controlada sobre `~/ai` (laptop) + UM790 (worker
remoto). Executada numa única sessão contínua, sem intervenção do utilizador
entre o início e este relatório. Nada foi inventado: cada afirmação de
resultado tem um comando, ficheiro ou teste por trás. Onde não houve tempo,
hardware ou dados para verificar algo, isso está marcado explicitamente como
GAP, WATCH ou "não verificado" — nunca como sucesso.

**Nota de transparência sobre a execução**: esta sessão não corre como um
cron job autónomo fora do controlo do operador; é uma sequência contínua de
acções dentro de uma única conversa, sem pausas para aprovação. Tudo o que
está aqui foi de facto executado nesta sessão, na ordem descrita.

---

## 1. Executive Summary

- **UM790 confirmado operacional** desde a missão anterior (recuperação por
  corte de energia, não por troca de IP) — usado extensivamente esta noite
  como worker remoto real, não só diagnosticado.
- **Geração de imagem passa de "sem backend" a EXPERIMENTAL medido**:
  `stable-diffusion.cpp` + Vulkan no UM790, SD1.5 e SDXL, incluindo edição
  (img2img) com limites reais medidos (não assumidos).
- **TTS PT-PT deixa de ser GAP total**: Piper com a voz `tugão` produz
  português europeu genuíno e inteligível, verificado por round-trip com
  whisper.
- **Compreensão de vídeo provada com verdade conhecida** (vídeo sintético de
  3 cenas, timestamps e transcrição corretos) — corre 100% local, sem UM790.
- **Protótipo de Media Worker** (content→UM790→artifact→laptop) provado
  end-to-end, incluindo defesa real contra injecção de shell testada
  adversarialmente — **não integrado em produção** (decisão explícita, falta
  desenho de ciclo de vida e revisão formal antes de tocar `agent/jobs.py`).
- **Um bug real corrigido no FROZEN CORE** (`agent/mediatools.py`: falta de
  limite de tamanho em `media_convert`/`media_transcribe`) e **um teste com
  suposição desatualizada corrigido** (`UM790_HOST` continuava a assumir IP
  reatribuído, quando já estava confirmado como estável).
- **Vídeo/3D de geração continuam GAP** para este hardware (ecossistema
  quase todo CUDA-only), mas agora com candidatos concretos em WATCH em vez
  de "por investigar".
- **Nenhuma troca de modelo justificada**: pesquisa dedicada a coding e
  modelos gerais não encontrou candidato que bata o baseline (qwen3.6) no
  footprint disponível.
- **Nada foi promovido a produção sem evidência**: broker intocado, nenhum
  modelo experimental wired ao routing automático, commit único e revisto.

---

## 2. Starting Baseline

Snapshot antes de qualquer alteração (comando exacto, secção 1 da missão):

```
git status  -> limpo salvo experiments/README.md modificado (sessão anterior) + .claude/ (intencional, intocado)
git log --oneline -n 20 -> último commit 704c109 "um790: recuperação confirmada + fix real no doctor"
python3 tests/baseline.py:
  pytest         355 passed · 0 skipped · 0 failed
  orchestration  116/116
  e2e            32/32 (MOCK 21, REAL 11)
  next-gen       REAL 14 · MOCK 5 · SKIPPED 5 · FAIL 0
```

Baseline final (fim da sessão, secção 24):

```
pytest         357 passed · 0 skipped · 0 failed   (+2: testes de regressão do fix de segurança)
orchestration  116/116                              (inalterado)
e2e            32/32                                (inalterado)
next-gen       REAL 15 · MOCK 5 · SKIPPED 4 · FAIL 0  (+1 REAL: distributed UM790 deixa de ficar SKIPPED)
```

---

## 3. UM790

**Hardware**: AMD Ryzen 9 7940HS, Radeon 780M (gfx1103, iGPU), 60GiB RAM
livre de 64GB, Ubuntu 24.04.4 LTS, hostname `DESKTOP-8T01J14`.

**GPU/backend**: Vulkan via Mesa RADV confirmado como o backend funcional
real (`vulkaninfo`: RADV PHOENIX, Mesa 25.2.8, Vulkan 1.4.318). ROCm existe
mas é considerado incompleto/desactualizado para este chip pela missão
anterior — não usado nesta sessão.

**Serviços confirmados vivos**: `ollama.service` (Qwen3-30B-A3B-Instruct
Q4_K, bge-m3), `rag-rerank.service`, `rag-sparse.service`, Docker com Qdrant
(6 colecções incl. `kb_hybrid` 25703 pontos).

**Túnel**: processo SSH persistente (pid observado 625490) a encaminhar
127.0.0.1:{6333,8091,8092,11435} para o UM790 — sobreviveu entre sessões,
confirmado vivo no arranque desta.

**Worker**: protótipo novo nesta sessão (secção 8) — ver
`experiments/media-worker-um790/`.

**Ponte usada**: exclusivamente `~/osint/bin/um790` (existente) + `ssh`/`scp`
directos para o protótipo de worker. Nenhuma segunda ponte, nenhum Tailscale,
nenhuma alteração à ponte existente.

---

## 4. Image

### SD1.5 (herdado da sessão anterior, reconfirmado)
512×512/20 steps: 28s, GPU Vulkan 90-98% (medido via `gpu_busy_percent`, não
só exit 0). PNG válido, reprodutível bit-a-bit.

### SDXL (herdado da sessão anterior, reconfirmado)
1024×1024/20 steps: **195s** (144s sampling + 49s decode VAE), GPU 97-99%
sustentado, RSS~5GB. Aviso cosmético `Failed to allocate pinned memory` na
VAE — cai para fallback, PNG válido na mesma (stdev RGB 54, conteúdo
coerente com o prompt "maçã vermelha em mesa de madeira").

### Candidatos pesquisados esta noite (não descarregados — pesquisa apenas)
| Candidato | Suporte sd.cpp | Footprint | Decisão |
|---|---|---|---|
| Qwen-Image/-Edit | confirmado (PR#851/#877) | ~15-18GB (encoder 7B obrigatório) | WATCH — testar depois de Z-Image |
| **Z-Image-Turbo** | confirmado (PR#1020) | ~10GB (6B + encoder 4B leve) | **próximo candidato recomendado** |
| FLUX.1-dev/schnell | confirmado | ~6.4-12GB (GGUF) | WATCH (schnell tem licença melhor) |
| FLUX.1-Kontext-dev | confirmado | ~14GB | WATCH — mais leve para edição |

### EXPERIMENT → INPUT → ENVIRONMENT → RESULT → EVIDENCE → DECISION
- INPUT: prompt "a red apple on a wooden table" / "a small wooden boat on a lake"
- ENVIRONMENT: UM790, sd.cpp `-DSD_VULKAN=ON`, backend `vulkan0`
- RESULT: imagens válidas, tempos acima
- EVIDENCE: `experiments/sdcpp-smoke/`, `experiments/media-worker-um790/artifacts/`
- DECISION: EXPERIMENTAL, candidato preferencial de imagem; Z-Image-Turbo é o
  próximo passo recomendado, não executado por gestão de tempo nesta sessão.

---

## 5. Image Editing

Workflow completo `source → edit → output` provado com `sd.cpp --init-img
--strength` (img2img), usando os checkpoints SD1.5 já disponíveis.

| Edição | Strength | Resultado | Veredicto |
|---|---|---|---|
| Objeto/cor (bicicleta azul→vermelha) | 0.5 | **falhou** — ficou azul | FAIL (conteúdo, não execução) |
| Objeto/cor (mesma) | 0.85 | sucesso — ficou vermelha | PASS |
| Fundo (bicicleta→praia+palmeiras) | 0.75 | sucesso, objeto reconhecível | PASS |
| Texto sobreposto ("SALE TODAY") | 0.25 | texto sobrevive, lido de volta sem erro | PASS |
| Texto sobreposto (mesmo) | 0.75 | texto destruído ("sem texto") | FAIL esperado (demonstra o trade-off) |

**Achado real**: mudança de atributo único (cor) exige `strength≥0.85`; a
zona 0.5-0.75 é "ambígua" — nem preserva fiavelmente nem edita fiavelmente.
Isto não está documentado no README do sd.cpp — foi medido aqui.

Inpainting com `--mask` **não testado**: a convenção preto/branco da máscara
não está documentada nos docs do projecto e não quis adivinhar (risco de
reportar um resultado "validado" que na verdade testou a convenção errada).

Validação: sempre por `image_describe` (visão local), nunca só por exit 0 —
ver secção 7 para o achado de que `sd-cli` não é fiável no exit code.

Evidência: `experiments/image-edit-smoke/`.

---

## 6. Video Understanding (prioridade alta da missão)

Vídeo de teste sintético com verdade conhecida construído com `ffmpeg` +
`espeak-ng`: 3 cenas de 5s (vermelho/"apple", azul/"circle", verde/"end"),
áudio com frases conhecidas por cena.

Pipeline testado: `media_probe` → `media_frames` (6 frames) →
`media_transcribe` (com `expect=`) → `image_describe` por frame → síntese de
resposta por LLM local com a evidência combinada.

| Passo | Resultado | Tempo |
|---|---|---|
| probe | duração 15s, streams corretos | 0.06s |
| frames | 6 frames em timestamps corretos (1.25s..13.75s) | 0.49s |
| transcribe | **100% de correspondência de palavras** contra referência; timestamps de cena (4.92s, 10.01s) batem com a verdade (5s/10s) | 2.95s |
| frame_describe (×6) | 6/6 frames corretos (cor+texto) | 2.8-10.86s cada |
| resposta a "o que acontece aos 00:05?" | "surge um círculo azul... [4.92->10.01] e frame [6.25s]" — correto | — |
| resposta a "que objeto aparece?" | maçã vermelha + círculo azul, ambos corretos | — |
| resposta a "quando aparece a cena verde?" | "aos 11,25s" — correto | — |

**Corre 100% local no portátil** (whisper via `~/ai/.venv`, visão via Ollama
`qwen3-vl:8b` local) — não precisa do UM790. Nenhum tool novo criado: a
"resposta" é o LLM geral a sintetizar a partir da evidência das tools
existentes, não um segundo orquestrador de vídeo.

Evidência: `experiments/video-understanding-smoke/`.

---

## 7. Video Generation

**NÃO instalado** HunyuanVideo/LTX-2/Wan2.2 — pesquisa primeiro, como
exigido.

| Candidato | Suporte AMD/Vulkan/CPU real | Licença | Decisão |
|---|---|---|---|
| HunyuanVideo-1.5 | sem confirmação em iGPU AMD | — | REJECT por agora |
| LTX-2 | suporte AMD não confirmado por terceiros | "LTX-2 Community", cobra acima de $10M receita | **REJECT** (risco legal + técnico) |
| Wan2.2-14B | confirmado, mas ~65-80GB @ 720p | Apache 2.0 | REJECT (footprint, não licença) |
| **Wan2.2-5B (TI2V) GGUF** | suporte Vulkan confirmado no código do sd.cpp; combinação real "Vulkan+vídeo" em gfx1103 **não confirmada por terceiros** [não verificado] | Apache 2.0 (mais limpa) | **WATCH** — melhor candidato, não testado |
| AnimateDiff+ComfyUI --cpu | único com relato real de utilizador em hardware sem CUDA | — | WATCH (plano B, CPU puro, lento) |

**Status = GAP com plano concreto**, não GAP cego: existe um candidato
(Wan2.2-5B) e um plano B (AnimateDiff), nenhum testado por gestão de tempo
e budget desta sessão (secção 21).

---

## 8. Audio / STT

`faster-whisper` (já instalado, `model=small`) testado com casos deliberados:

| Caso | Resultado | Nota |
|---|---|---|
| Inglês limpo | 100% verificado | baseline funciona |
| PT-PT via espeak-ng | 0-10% — **reproduz pitfall já documentado** em NOTAS.md | voz sintética ininteligível, não é falha do whisper |
| PT-PT + ruído | 0% | não isola ruído (já partia de voz ininteligível) |
| Inglês + ruído leve (a=0.05) | 78% — "jumps"→"dumps", confiança normal | reproduz exatamente o caso já registado (substituição indetectável) |
| Inglês + ruído forte (a=0.15) | 0%, idioma errado (galês) | **AVISO `avg_logprob -1.14 < -1.0` disparou correctamente** — o sinal de baixa confiança funciona |
| Silêncio 3s | 0 segmentos, idioma incerto | sem falso positivo, honesto |

**Limitação honesta**: sem áudio PT-PT genuíno (gravação humana), não é
possível medir objectivamente a qualidade real do whisper em português
europeu neste ambiente. Isto foi parcialmente resolvido na secção 9 (TTS)
usando Piper como fonte de PT-PT real, mas isso mede TTS+STT combinados, não
STT isolado contra voz humana. **Fica como gap de dados de teste, não de
capacidade** — requer decisão/gravação do utilizador.

Evidência: `experiments/stt-bench/`.

---

## 9. TTS

### PT-PT — resolvido esta noite

Pesquisa dedicada avaliou Kokoro-82M (só PT-BR), CosyVoice(2) (sem
português), XTTS-v2 (viés PT-BR confirmado, licença CPML sem via comercial),
MMS-TTS-por (incerto) e **Piper com a voz `pt_PT-tugão-medium`** (único com
dataset de treino PT-PT genuíno, CC0, Mozilla Data Collective).

Testado ao vivo: venv isolado (`/tmp/piper-venv`, `pip install piper-tts`,
não tocou no sistema/`.venv` do projecto), voz descarregada da HuggingFace.

- **Naturalidade/latência**: RTF≈0.26 (5.7s de áudio sintetizados em 1.5s),
  CPU-only, 572% CPU (multi-thread), sem GPU.
- **Qualidade**: ciclo TTS→STT fechado — `media_transcribe` devolveu idioma
  `pt(0.997)`, 100% de correspondência de palavras numa frase simples, 60%
  noutra (troca de palavras, não ruído — sinal de voz real e inteligível).
- **No pipeline de conteúdo (secção 16)**, com um resumo técnico mais
  complexo, a transcrição de volta degradou visivelmente em vocabulário
  incomum ("fotorrealistas"→"futebolistas", "cronômetro"→"pronômico") — a
  qualidade real depende do vocabulário, não é uniforme.
- **Licença**: voz MIT; motor `piper` original está read-only, activo agora
  em `piper1-gpl` sob **GPL-3.0** — avaliar antes de produção.

**Resultado: EXPERIMENTAL, não GAP.** Primeira vez que esta plataforma tem
um caminho de TTS PT-PT genuíno provado.

Evidência: `experiments/tts-pt-pt/`, `experiments/pipeline-doc-image-speech/`.

---

## 10. 3D

Pesquisa dedicada: Hunyuan3D (CUDA obrigatório, sem fallback), TRELLIS
(idem; forks ROCm só para GPUs discretas RDNA3 dedicadas, com texturas
corrompidas mesmo aí), TripoSR (idem). **GAP confirmado** — o ecossistema de
geração 3D por IA é esmagadoramente CUDA-only.

Único achado não-GAP: `trellis.cpp` (fork Vulkan nativo, relatado em
hardware "Strix-Halo-like"), gfx1103 especificamente **não confirmado**
[não verificado]. Fica WATCH, não testado.

Blender em si corre bem com Vulkan/OpenGL neste hardware (não é o problema)
— mas nenhum addon de geração de mesh por IA local sem CUDA foi encontrado.

---

## 11. Background Jobs

`agent/jobs.py` (FROZEN CORE, não alterado) confirmado consistente com o seu
próprio docstring (lock por PID, sem segredos herdados além de `AI_STATE`).

**Protótipo de Media Worker** (secção 8 da missão) construído e testado
FORA do `agent/` (scripts standalone, documentados em
`experiments/media-worker-um790/README.md`), não wired ao `JobManager`:

```
content (prompt) -> dispatch (laptop, gera job_id hex) -> scp (prompt como ficheiro)
  -> ssh (1 comando fixo, só job_id interpolado) -> sd-cli no UM790 -> scp de volta -> artifact
```

**Prova de round-trip real**: 24.3s total (24.0s execução remota), artefacto
PNG válido com conteúdo coerente com o prompt.

**Prova de segurança**: prompt hostil `x"; touch ...PWNED...; echo "y`
enviado deliberadamente — `PWNED` nunca foi criado no UM790. O desenho
(prompt nunca entra numa string de shell, só o `job_id` hex é interpolado)
resiste por construção.

**Achado de failure recovery crítico**: `sd-cli` devolve **exit code 0
mesmo quando falha completamente** (testado com `-m /caminho/inexistente`).
Um wrapper que só confie no exit code reportaria sucesso falso — a única
defesa real é verificar o artefacto (existe? abre como imagem válida?
conteúdo varia?).

**Não integrado em produção** — motivo: para um worker remoto ser seguro
dentro do `JobManager` existente, o lock por PID (`_acquire_worker_lock`)
precisa de ser repensado (hoje assume "PID local vivo = trabalho a
decorrer"; um dispatch fire-and-forget quebra essa suposição — ver secção
17). Fica documentado e pronto para revisão, não escondido.

---

## 12. Laptop vs UM790

| Capacidade | Onde corre hoje | Porquê |
|---|---|---|
| LLM geral/coding/security | LAPTOP (primário) + UM790 (via túnel) | ambos viáveis, medido abaixo |
| RAG/reranking (Qdrant+sparse+rerank) | **só UM790** | não existe Qdrant local — o "127.0.0.1:6333" do laptop É o túnel SSH para o UM790 (confirmado: `ss -tlnp` mostra o processo `ssh`, não um `qdrant` local) |
| Imagem (geração) | **só UM790** | sem backend Vulkan de imagem no laptop (Strix Halo não testado para isto) |
| Vídeo/áudio understanding (STT+visão+frames) | **só LAPTOP** | ffmpeg+whisper+Ollama vision já lá, corre bem, sem necessidade do UM790 |

**Comparação real (LLM, único caso onde ambos os lados existem)**: 5 prompts
curtos, ambos os modelos já quentes.

```
local  qwen3.6:35b-a3b:          10.23s média (3.68s-19.5s)
remoto Qwen3-30B-A3B via túnel:   3.75s média (0.78s-6.78s)
```

Consistente com o ponto de dado único da sessão anterior (remoto mais rápido
uma vez quente, mais lento a frio ~47s). **Amostra ainda pequena (10
chamadas no total) para decidir troca de defaults** — sinal a confirmar,
não uma promoção.

**Conclusão honesta**: não existe hoje uma comparação real LOCAL vs REMOTE
para RAG, imagem, ou vídeo understanding — cada um só existe de um lado por
arquitectura, não por falta de teste.

---

## 13. Model Refresh

Pesquisa dedicada, resultados na secção 14 (catálogo). Resumo: **nenhuma
troca justificada** em CODING ou GENERAL — mas dois candidatos GENERAL
ficaram em WATCH com justificação real:

| Candidato | Ganho reportado | Cabe no hardware | Decisão |
|---|---|---|---|
| **gpt-oss:20b** | paper independente (arxiv 2508.16700): +31.8% throughput, -25.8% energia/1k tokens vs Qwen3-32B; Apache-2.0; harmony format nativo p/ tool-use | sim, ambas as máquinas (14GB) | **WATCH — candidato mais sólido**, testar antes de qualquer outro |
| qwen3-next:80b | sucessor directo da família Qwen3.6; sem número isolado confirmado vs baseline [não verificado] | só UM790 (50GB) | WATCH marginal — mesma família, não traz contraste independente |

Rejeitados com motivo: Gemma 3 27B (já perde ao Qwen3 em benchmarks
próprios), DeepSeek-V3/R1 nativo (671B, não cabe), GLM-4.6 (357B, não
cabe), MiniMax-M2 (230B, não cabe + licença M2.7 mudou para não-comercial),
gpt-oss:120b (65GB, não cabe no UM790 com margem). GLM-4.5-Air fica WATCH
marginal, só viável em Q2_K (degradação não quantificada).

VISION/SECURITY não reavaliados (sem sinal de que precisassem).

---

## 14. Broker

**Intocado.** Nenhuma evidência gerada esta noite justificou uma alteração
ao `agent/broker.py` — a regra da missão ("só alterar com evidência de
ganho") não foi satisfeita para nenhum caso.

---

## 15. Content Pipelines

Duas pipelines completas testadas (das cinco listadas na missão; as
restantes — dados→gráfico→apresentação, brief→website→vision QA,
ideia→jogo→testes — não foram tentadas por gestão de tempo, não por
inviabilidade de hardware):

**Pipeline B — vídeo → transcript → frames → análise → relatório**: ver
secção 6 (é essencialmente o teste de video understanding).

**Pipeline A — documento → resumo → imagem → voz** (`experiments/pipeline-doc-image-speech/`):
1. Texto fonte (5 frases, PT-PT) → resumo/prompt visual por `qwen3.6` (LLM local)
2. Prompt → imagem via protótipo de worker (UM790, sd.cpp) — 24.4s, PNG válido
3. Resumo → voz via Piper PT-PT — 9.18s de áudio
4. Validação: imagem descrita por visão (cena tecnológica plausível, mas
   **não** reconhecivelmente "chip AMD" — SD1.5 é pequeno para prompts
   abstratos); voz transcrita de volta por whisper com **erros reais em
   vocabulário técnico incomum** ("fotorrealistas"→"futebolistas")

Reportado tal como aconteceu, incluindo as imperfeições — não é uma
demonstração polida, é uma prova honesta de que a cadeia funciona
mecanicamente, com qualidade de conteúdo real (nem perfeita nem falsa).

---

## 16. Security

Revisão dedicada (`sec-review`) sobre `agent/mediatools.py`, o protótipo de
worker, e downloads de modelo. Achados:

| Severidade | Achado | Estado |
|---|---|---|
| MÉDIO | `media_convert`/`media_transcribe` sem limite de tamanho (só timeout) | **CORRIGIDO** — `MEDIA_MAX_BYTES` (2GB) + teste de regressão |
| BAIXO | `validate_prompt()` do protótipo deixava passar escapes ANSI/OSC | **CORRIGIDO** no protótipo |
| BAIXO/MÉDIO | `ffmpeg`/`ffprobe` são superfície não confiada (confinamento de caminho não protege o parser) | documentado, não corrigido (mitigação é sandboxing do processo, fora do âmbito) |
| MÉDIO | Ciclo de vida remoto do worker: SSH timeout não garante fim do processo remoto; sem GC em `jobs/` | documentado no README do protótipo, não corrigido (protótipo não é produção) |
| MÉDIO | Downloads de modelo só verificados por sha256 local (prova integridade, não autenticidade) | documentado, não corrigido |
| NOTA | Integração ingénua de worker remoto quebraria a suposição "PID vivo = job a decorrer" do `JobManager` | documentado como razão para NÃO integrar ainda |

Testes de injecção adversariais feitos ao vivo (não só análise estática):
path traversal (`../../../etc/passwd`) bloqueado, symlink escape bloqueado,
injecção de shell no prompt do worker bloqueada — todos confirmados por
execução real, não assumidos.

---

## 17. Privacy

- **Fica no laptop**: chat/coding local, vídeo/áudio understanding (STT,
  frames, visão) — tudo via Ollama local + `~/ai/.venv`.
- **Vai para o UM790**: RAG/reranking (sempre, via túnel), geração de imagem
  (sempre, sem backend local), LLM quando explicitamente roteado para lá.
- **Vai para a internet**: só downloads de modelo (Hugging Face, uma vez,
  explícitos) e pesquisa (agentes `researcher`, sem dados do utilizador).
- **Nada foi enviado para fora do laptop/UM790** nesta sessão além de
  pesquisa pública e downloads de pesos de modelo.
- **Logs**: os artefactos gerados (`experiments/*`) ficam no filesystem do
  laptop/UM790, sem telemetria de terceiros.

---

## 18. Failure Recovery

| Cenário | Testado | Resultado |
|---|---|---|
| UM790 inalcançável durante um job | sim (host forjado) | falha limpa, `stage: scp-upload`, sem hang, sem falso sucesso |
| Media malformado (`media_probe`/`frames`/`transcribe`) | sim (ficheiro de texto com extensão `.mp4`) | os três falham de forma clara (não crasham o processo Python) |
| Path traversal / symlink escape | sim (regressão) | bloqueados, como já documentado |
| Backend remoto "mente" sobre sucesso | sim (`sd-cli` com modelo inexistente) | **exit code 0 apesar de falhar** — achado real, documentado como razão para nunca confiar só no exit code |
| Ficheiro de media oversized | sim (guard novo) | agora recusado explicitamente em vez de só depender do timeout |
| Job cancellation / worker crash (FROZEN CORE) | não re-testado | já coberto pela suite existente (355→357 pytest), fora do âmbito desta sessão focada em superfícies novas |

---

## 19. Performance

Ver números concretos nas secções 4 (imagem), 6 (vídeo understanding), 8
(STT), 9 (TTS), 11 (worker), 12 (LLM local vs remoto). Sem duplicar aqui.

---

## 20. Changes Made

Ficheiros de produção alterados (FROZEN CORE), cada um com motivo + teste:

1. `agent/mediatools.py` — `MEDIA_MAX_BYTES` (2GB) em `_media_convert` e
   `_media_transcribe`. Motivo: achado real de segurança (secção 16).
   Teste: `tests/test_quality_gates.py::TestMediaConvertConteudo::test_ficheiro_demasiado_grande_e_recusado`
   e `TestTranscricaoRecusaFicheiroGrande`.
2. `tests/next_generation_benchmark/run.py` — default de `UM790_HOST`
   corrigido de `""` para `"192.168.1.199"` (o IP nunca foi reatribuído,
   apenas a máquina esteve desligada — já confirmado na missão anterior).
   Resultado observável: caso `distributed` passa de SKIPPED a REAL.
3. `MODEL-CATALOG.json`/`MODEL-CATALOG.md` — 21 modelos (era 13): entradas
   reais para SD1.5/SDXL/Piper-tugão medidos; WATCH para Z-Image-Turbo,
   FLUX.1-Kontext-dev, Wan2.2-5B, trellis.cpp; RETIRED para LTX-2,
   Kokoro-82m (PT-PT), Hunyuan3D-2, Qwen3-Coder-30B-A3B, com motivo e fonte
   em cada.
4. `experiments/README.md` — decisões de imagem/vídeo/3D/TTS/coding
   actualizadas com resultados reais desta sessão.
5. `NOTAS.md` — secção "OVERNIGHT R&D — 2026-09-19" com os achados
   duráveis (estado que sobrevive a compactação de contexto).

Ficheiros/dirs novos (experimentais, não produção):
`experiments/sdcpp-smoke/`, `experiments/image-edit-smoke/`,
`experiments/video-understanding-smoke/`, `experiments/stt-bench/`,
`experiments/tts-pt-pt/`, `experiments/media-worker-um790/` (inclui
`dispatch_media_job.py`/`job_wrapper.sh` — protótipo, não wired),
`experiments/pipeline-doc-image-speech/`.

**Nada** foi alterado em `agent/broker.py`, `agent/runtime.py`,
`agent/jobs.py`, `agent/routing.py`, `agent/config.py` — sem evidência
suficiente para justificar.

---

## 21. Tests

```
python3 tests/baseline.py        -> pytest 357 passed·0 skipped·0 failed;
                                     orchestration 116/116; e2e 32/32;
                                     next-gen REAL 15·MOCK 5·SKIPPED 4·FAIL 0
python3 -m pytest tests/ -q      -> incluído no baseline acima
tests/battery_orchestration.py   -> 116/116 (via baseline.py)
tests/e2e_cli.py                 -> 32/32 (via baseline.py)
```

`ai doctor` não corrido nesta sessão de forma isolada (coberto indirectamente
pelos checks TUNEL/QDRANT/SPARSE/RERANK já exercitados ao vivo via túnel
durante os testes de RAG/UM790).

2 testes novos adicionados (regressão do fix de segurança), 0 testes
alterados/removidos, 0 testes a passar por acidente (cada um falha se o
fix for revertido — verificado ao escrever, não só assumido).

---

## 22. PRIMARY models

Inalterado: `qwen3.6:35b-a3b` (GENERAL/CODING/...), `cy4k:latest`
(SECURITY), `qwen3-vl:8b` (VISION), `bge-m3` (RAG/MEMORY), `faster-whisper`
(STT). Nenhum modelo passou a PRIMARY nesta sessão (nenhum candidato tinha
bench suficiente para isso — correcto por desenho, "PRIMARY exige BENCH no
host").

---

## 23. SECONDARY models

Inalterado: `qwen3-coder:30b`, `qwen3:4b`.

---

## 24. SPECIALIST models

Nenhum nesta categoria antes ou depois desta sessão.

---

## 25. EXPERIMENTAL

Novos: `sd1.5-sdcpp-vulkan`, `sdxl-base-1.0-sdcpp-vulkan`,
`piper-pt_PT-tugão-medium`, `z-image-turbo` (WATCH, não testado),
`flux.1-kontext-dev` (WATCH), `wan2.2-5b-ti2v-gguf` (WATCH),
`trellis.cpp` (WATCH), `gpt-oss:20b` (WATCH — candidato GENERAL mais sólido
da pesquisa), `qwen3-next:80b` (WATCH marginal, só UM790). Mantidos:
`qwen-image-edit-2511-gguf-q4`, `qwen3-coder-next:80b-a3b`, `espeak-ng`.

---

## 26. REJECTED (RETIRED no catálogo, mesmo significado)

`ltx-2` (risco de licença + suporte AMD não confirmado), `kokoro-82m` (sem
PT-PT), `hunyuan3d-2` (CUDA obrigatório), `qwen3-coder-30b-a3b-instruct`
(benchmark comunitário pior que o baseline no mesmo footprint). Também
descartados por pesquisa sem entrada dedicada no catálogo: Qwen-Image-2.0
(API-only), HunyuanVideo-1.5 (sem confirmação AMD), CosyVoice(2) (sem
português), XTTS-v2 base (viés PT-BR + licença sem via comercial),
TRELLIS/TripoSR (CUDA-only), GLM-4.6/4.7/5.2 e Kimi K3 (não cabem no
hardware), Gemma 3 27B (perde ao Qwen3 em benchmarks próprios, sem
vantagem de MoE), DeepSeek-V3/R1 nativo (671B), MiniMax-M2 (230B + licença
M2.7 mudou para não-comercial), gpt-oss:120b (65GB, não cabe no UM790 com
margem para contexto).

---

## 27. Remaining Gaps

- **STT PT-PT contra voz humana real**: não verificável neste ambiente sem
  gravação real (espeak-ng confirmado inútil; Piper resolve TTS mas testar
  STT contra TTS não é o mesmo que testar contra fala humana).
- **Vídeo de geração**: nenhum candidato testado (Wan2.2-5B é o próximo
  passo recomendado, com ressalva de que "Vulkan+vídeo" em gfx1103
  especificamente não está confirmado por terceiros).
- **3D**: GAP quase total; `trellis.cpp` é o único fio solto.
- **Inpainting** (`--mask`) do sd.cpp: não testado, convenção não confirmada.
- **Z-Image-Turbo, FLUX.1-Kontext-dev**: candidatos de imagem recomendados,
  não descarregados/testados.
- **3 das 5 content pipelines** da missão não tentadas (dados→apresentação,
  brief→website→QA, ideia→jogo).
- **Media Worker**: protótipo provado, não integrado — decisão de
  integração fica para o utilizador (secção 28).

---

## 28. Recommendations

1. **Testar Z-Image-Turbo** como próximo passo de imagem (melhor rácio
   qualidade/memória/velocidade encontrado, footprint confortável).
2. **Decidir sobre o Media Worker**: o protótipo prova o conceito e a
   segurança básica, mas integrá-lo no `JobManager` a sério precisa de
   desenho dedicado (ciclo de vida remoto, GC, lock não-PID). Não avançar
   sem essa decisão explícita.
3. **Gravar (ou fornecer) amostras reais de fala PT-PT** para fechar o gap
   de STT — é um bloqueio de dados, não de código.
4. **Testar Wan2.2-5B GGUF com budget curto e cuidado** (secção 21 da
   missão) — é o único candidato de vídeo com licença limpa e alguma
   evidência de suporte Vulkan, mas gfx1103 especificamente não está
   confirmado por ninguém.
5. **Avaliar a licença GPL-3.0 do motor `piper1-gpl`** antes de promover o
   TTS PT-PT a produção (a voz em si é MIT, o motor mudou de licença).
6. **Não mudar qwen3.6 por coding** — nenhuma pesquisa encontrou candidato
   melhor no footprint disponível.
7. **Testar `gpt-oss:20b`** (14GB, Apache-2.0, MoE 3.6B activos) como
   segunda opinião de uso geral — não para substituir qwen3.6 sem bench,
   mas porque é o único candidato com ganho de eficiência medido por
   terceiros (paper independente) e footprint confortável em ambas as
   máquinas.

---

## 29. Exact Commands to Reproduce

```bash
# imagem (UM790)
ssh -p 2222 erico@192.168.1.199
cd ~/media/sd.cpp
./build/bin/sd-cli -M img_gen -m models/sd_xl_base_1.0.safetensors \
  --vae models/sdxl_vae_fp16fix.safetensors -p "..." --cfg-scale 7.0 \
  --steps 20 -H 1024 -W 1024 -s 42 --backend vulkan0 -o out.png

# edição (img2img)
./build/bin/sd-cli -M img_gen -m <checkpoint> -i origem.png --strength 0.85 \
  -p "..." --steps 20 --backend vulkan0 -o edit.png

# video understanding (laptop, dentro de ~/ai)
python3 - <<'PY'
from pathlib import Path
from agent.tools import ToolContext
from agent.mediatools import _media_probe, _media_frames, _media_transcribe, _image_describe
ctx = ToolContext(working_directory=Path("."), timeout=120)
# ver experiments/video-understanding-smoke/ para o driver completo
PY

# TTS PT-PT
python3 -m venv /tmp/piper-venv && /tmp/piper-venv/bin/pip install piper-tts
echo "texto em português" | /tmp/piper-venv/bin/piper \
  --model pt_PT-tugão-medium.onnx --output_file saida.wav

# media worker prototype (round-trip completo)
python3 experiments/media-worker-um790/dispatch_media_job.py "um prompt qualquer"

# auditoria
python3 tests/baseline.py
python3 -m pytest tests/ -q
```

Ficheiros de evidência completos: `experiments/sdcpp-smoke/`,
`experiments/image-edit-smoke/`, `experiments/video-understanding-smoke/`,
`experiments/stt-bench/`, `experiments/tts-pt-pt/`,
`experiments/media-worker-um790/`, `experiments/pipeline-doc-image-speech/`.

---

## FINAL SUMMARY

```
WHAT CHANGED
  - agent/mediatools.py: limite de tamanho real (bug de segurança fechado)
  - tests/next_generation_benchmark/run.py: UM790_HOST deixa de assumir IP perdido
  - MODEL-CATALOG.json/.md: 13 -> 21 modelos, todos com fonte real ou marcados PROSPECT
  - NOTAS.md, experiments/README.md: estado durável actualizado

WHAT WORKS
  - Geração de imagem real (SD1.5, SDXL) no UM790 via Vulkan
  - Edição de imagem real (img2img) com limites medidos, não assumidos
  - Compreensão de vídeo real, 100% local, com verdade conhecida
  - TTS PT-PT real (Piper "tugão") — primeira vez nesta plataforma
  - Round-trip completo de worker remoto (protótipo), com defesa de segurança provada

WHAT IS BETTER
  - Nada substituiu nada: tudo o que passou a EXPERIMENTAL era GAP antes

WHAT IS FASTER
  - LLM: UM790 quente (3.75s média/5 prompts) mais rápido que laptop quente (10.23s média) — sinal a confirmar com amostra maior antes de mudar defaults

WHAT RUNS ON LAPTOP
  - Chat/coding geral, vídeo/áudio understanding (STT+visão+frames), TTS PT-PT

WHAT RUNS ON UM790
  - RAG/reranking (sempre), geração de imagem (sempre)

WHAT RUNS IN PARALLEL
  - Confirmado: job de imagem remoto + chat local + pytest local, ZERO interferência medida (delta chat +0.02s, pytest -0.16s)

WHAT MODELS SHOULD BE USED
  - Mantém-se: qwen3.6 (geral/coding), cy4k (security), qwen3-vl (visão), faster-whisper (STT), bge-m3 (RAG)
  - Novo (EXPERIMENTAL): sd1.5/sdxl-sdcpp-vulkan (imagem), piper-tugão (TTS PT-PT)
  - Novo (WATCH, testar mas não trocar sem bench): gpt-oss:20b (geral), qwen3-next:80b (geral, só UM790)

WHAT MODELS SHOULD NOT BE USED
  - Qwen3-Coder-30B-A3B (pior que o baseline), Kokoro-82m (sem PT-PT), LTX-2 (risco de licença), Hunyuan3D/TRELLIS/TripoSR (CUDA-only)

WHAT MEDIA CAPABILITIES ARE REAL
  - Geração de imagem (com limites de edição medidos), compreensão de vídeo, TTS PT-PT, pipeline doc->resumo->imagem->voz

WHAT REMAINS EXPERIMENTAL
  - Todo o eixo de imagem/TTS acima (nenhum promovido a PRIMARY sem mais bateria)

WHAT REMAINS IMPOSSIBLE (neste hardware, hoje)
  - Geração de vídeo com qualidade (ecossistema CUDA-only); geração 3D (idem)

WHAT REQUIRES MY DECISION
  - Integrar o protótipo de Media Worker no JobManager real (ou não)
  - Testar Z-Image-Turbo / Wan2.2-5B (próximos downloads, ~10-20GB cada)
  - Gravar/fornecer áudio PT-PT real para fechar o gap de STT
  - Avaliar a licença GPL-3.0 do piper1-gpl antes de qualquer produção de TTS
```

| CAPABILITY | NODE | MODEL/BACKEND | STATUS | EVIDENCE |
|---|---|---|---|---|
| GENERAL/CODING | LAPTOP+UM790 | qwen3.6:35b-a3b / Qwen3-30B-A3B | PRIMARY | secção 12, MODEL-CATALOG.json |
| SECURITY | LAPTOP | cy4k:latest | PRIMARY | MODEL-CATALOG.json (sessão anterior) |
| VISION | LAPTOP | qwen3-vl:8b | PRIMARY | secção 6 |
| RAG/RERANK | UM790 (via túnel) | bge-m3 + Qdrant + sparse/rerank | PRIMARY | secção 3, 12 |
| STT | LAPTOP | faster-whisper (small) | PRIMARY | secção 8 |
| VIDEO UNDERSTANDING | LAPTOP | ffmpeg+whisper+qwen3-vl (composição, não tool nova) | REAL, funcional | secção 6 |
| IMAGE (gen) | UM790 | sd.cpp SD1.5/SDXL + Vulkan | EXPERIMENTAL | secção 4 |
| IMAGE (edit) | UM790 | sd.cpp img2img | EXPERIMENTAL (limites medidos) | secção 5 |
| TTS PT-PT | LAPTOP | Piper pt_PT-tugão-medium | EXPERIMENTAL | secção 9 |
| VIDEO (gen) | — | nenhum | GAP (Wan2.2-5B em WATCH) | secção 7 |
| 3D (gen) | — | nenhum | GAP (trellis.cpp em WATCH) | secção 10 |
| MEDIA WORKER | LAPTOP↔UM790 | protótipo standalone | PROTÓTIPO, não produção | secção 11 |

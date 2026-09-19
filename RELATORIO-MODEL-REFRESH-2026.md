# MODEL REFRESH 2026 — relatório

Data: 2026-09-19. Hardware: LAPTOP (AMD Strix Halo, Radeon 8060S, ~58GiB memória
unificada), UM790 (Ryzen 9 7940HS, Radeon 780M gfx1103, ~60GiB RAM, Vulkan/Mesa
RADV). Sem CUDA/NVIDIA em nenhuma máquina. Baseline: GENERAL/CODING `qwen3.6:35b-a3b`,
SECURITY `cy4k:latest`, VISION `qwen3-vl:8b`.

Todos os números marcados "BENCH" foram medidos neste host via API real do Ollama
(`/api/generate`/`/api/chat`, campos nativos `load_duration`/`eval_duration`/
`eval_count`), nunca auto-relatados pelo modelo. Números marcados "self-reported"
vêm de benchmarks publicados pelos labs/comunidade, sem reprodução independente
confirmada por nós.

## 1. Pesquisa do ecossistema (Ollama/HuggingFace/GitHub/model cards)

Quatro pesquisas paralelas (GENERAL, CODING, SECURITY, VISION) confirmaram a
existência real de todos os modelos pedidos explicitamente na missão:

- **Qwen3.8**: existe como `qwen3.8:27b` (27.3B denso, Apache-2.0, ~17-18GB Q4_K_M,
  Ollama library oficial) e `Qwen3.8-Max` (2.4T total, inatingível).
- **Muse Glimmer 30B**: real, Meta Superintelligence Labs, ~29.6B denso + 1.8B
  encoder de visão, Apache-2.0, cabe em 19-32GB conforme quantização. Formato de
  tool-call próprio "ATEM" (XML, não JSON).
- **gpt-oss:20b**: confirmado, MoE ~3.6B activos, Apache-2.0.
- **Ornith-1.5**: existe mas NÃO é modelo de segurança — é coding/agentic geral
  com self-improvement loop (irrelevante para o slot SECURITY pedido).
- Ecossistema mais amplo revisto: DeepSeek V4-Flash, GLM-4.7 (full e Flash),
  MiniMax-M2.1, Kimi Linear 48B-A3B, Foundation-Sec-8B/-Reasoning (Cisco),
  WhiteRabbitNeo-V3, xOffense, qwen3-vl:32b/30b-a3b, gemma3:27b.

## 2. Triagem (cap aplicado, sem excepção)

| Categoria | Candidatos finais (≤ cap) |
|---|---|
| GENERAL (5) | qwen3.8:27b, gpt-oss:20b, qwen3-next:80b, Kimi Linear 48B-A3B, Muse Glimmer 30B |
| CODING (3) | Qwen3-Coder-Next, GLM-4.7-Flash, Devstral 2 |
| SECURITY (3) | Foundation-Sec-8B-Instruct, Foundation-Sec-8B-Reasoning, WhiteRabbitNeo-V3-7B |
| VISION (3) | qwen3-vl:32b, qwen3-vl:30b-a3b, gemma3:27b |

Rejeitados de imediato sem download: GLM-4.6/5.2, Kimi K3, DeepSeek V4-Flash,
MiniMax-M2.1, GLM-4.7 full, gpt-oss:120b (todos >100GB quantizados), Ornith-1.5
(fora de âmbito), xOffense (sem pesos públicos confirmados).

## 3. Hardware fit

| Modelo | Params (activos) | Quant | Disco | Ctx | Visão | Tools | Licença | Classificação |
|---|---|---|---|---|---|---|---|---|
| qwen3.6:35b-a3b (baseline) | 35B (3B) | Q4_K | 22GB | — | não | sim | Apache-2.0 | BOTH |
| qwen3.8:27b | 27.3B (27.3B) | Q4_K_M | 17GB | 262K | sim (não testada) | sim | Apache-2.0 | BOTH (testado, rejeitado) |
| gpt-oss:20b | 20B (3.6B) | MXFP4 | 13.8GB | 128K | não | sim (harmony) | Apache-2.0 | BOTH (testado) |
| qwen3-next:80b | 80B (3B) | Q4 | 50.3GB | — | não | sim | Apache-2.0 | NOT VIABLE (sem margem de RAM em nenhuma máquina) |
| Kimi Linear 48B-A3B | 48B (3B) | — | — | 1M | não | sim | MIT | NOT TESTED (sem tag oficial Ollama) |
| Muse Glimmer 30B | 27.9B+1.9B(vis) | Q4_K_XL | 19GB | 131K | sim | sim (ATEM) | Apache-2.0 | BOTH (testado, integração quebrada) |
| Foundation-Sec-8B-Instruct | 8B | Q8_0 | 8.5GB | — | não | não | Apache-2.0 | BOTH (testado) |
| Foundation-Sec-8B-Reasoning | 8B | Q8_0 | 8.5GB | — | não | não | "other" (fdtn custom) | BOTH (testado) |
| WhiteRabbitNeo-V3-7B | 7.6B | Q4_K_M | 4.7GB | — | não | não | Apache-2.0 (via DeepHat) | BOTH (testado, rejeitado) |
| qwen3-vl:30b-a3b | 30B (3B) | Q4_K | 19GB | — | sim | sim | Apache-2.0 | BOTH (testado, promovido) |
| qwen3-vl:32b | 32B (32B) | Q4_K | 21GB | — | sim | sim | Apache-2.0 | BOTH (testado, rejeitado) |
| gemma3:27b | 27B (27B) | Q4_K | 17GB | — | sim | não | Gemma license | BOTH (testado, rejeitado) |
| Qwen3-Coder-Next | 80B (3B) | Q4 | ~43GB (estimado) | 256K | não | sim | Apache-2.0 | não descarregado (evidência já suficiente) |
| GLM-4.7-Flash | ~30B (3B) | Q4 | ~17GB (estimado) | — | não | sim | ver zai-org/GLM-4.5 | não descarregado |
| Devstral 2 | 24B (24B) | Q4 | ~14GB (estimado) | — | não | sim | Apache-2.0 | não descarregado |

## 4/5. Workloads reais e benchmark objectivo

Bateria aplicada por categoria (não apenas benchmark académico):
matemática com resposta verificável, coding com asserts implícitos de correcção,
JSON estruturado validado por parsing, triagem de segurança com veredicto
verificável (SQLi conhecido + query benigna para testar falso-positivo), e
descrição de imagem com objecto/cor conhecidos (verdade fundamental).

### GENERAL — qwen3.6 vs qwen3.8 (secção 6, comparação directa)

| Métrica | qwen3.6:35b-a3b (MoE, baseline) | qwen3.8:27b (denso) |
|---|---|---|
| Matemática (comboio) | correcto, 71.5 tok/s | correcto, 22.0 tok/s |
| Coding (palíndromo) | correcto, 72.8 tok/s | correcto, 15.7 tok/s |
| JSON (Lisboa) | correcto, 68.3 tok/s | correcto, 17.9 tok/s |
| Load frio | 13-16s (22GB) | 9.3s (17GB) |

**Conclusão explícita**: qualidade em paridade nos 3 testes; geração 3.5-4x mais
lenta no 3.8. "3.8 > 3.6" **não se verifica** neste hardware — a hipótese da
missão estava certa em desconfiar. Nestes 3 testes, o modelo denso (qwen3.8,
27.3B activos/token) foi consistentemente mais lento que o MoE (qwen3.6, ~3B
activos/token); os resultados sugerem que os parâmetros activos por token são um
factor relevante para o throughput nesta iGPU/Vulkan, mas a amostra (3 prompts,
2 modelos) não chega para uma lei geral — falta testar mais pares denso/MoE de
tamanhos variados antes de generalizar.

`gpt-oss:20b` (MoE, 3.6B activos) fica no meio: 44-45 tok/s, correcto nos 2 testes,
mais rápido que qualquer denso mas ainda abaixo do baseline. Promovido a SECONDARY
(alternativa real, não substituição).

`qwen3-next:80b` não foi descarregado: manifest da registry Ollama confirma
50.3GB, o que deixa menos de 8GB de margem nos 58GB do portátil (sem espaço para
KV-cache + sistema operativo). Classificado NOT VIABLE por aritmética, sem gastar
disco/tempo a confirmar.

### CODING

Nenhum candidato pesquisado bate os 73.4% SWE-bench Verified do baseline dentro
do footprint sem CUDA:

| Candidato | Score self-reported | Footprint | Veredicto |
|---|---|---|---|
| Qwen3-Coder-Next | 70.6% | ~40-45GB | abaixo do baseline |
| GLM-4.7-Flash | 59.2% | ~15-18GB | muito abaixo |
| Devstral 2 | 72.2% (fonte secundária) | fácil | ligeiramente abaixo, sem ganho |
| GLM-4.7 full / MiniMax-M2.1 / DeepSeek V4-Flash | 73.7-74.2% (superam) | 100-400GB | não cabem |

Baseline mantido. Nenhum download feito — a evidência publicada já era clara o
suficiente para não justificar o custo.

### SECURITY — Foundation-Sec-8B vs cy4k vs WhiteRabbitNeo

Dois testes reais: (a) log com SQLi clássico (`admin' OR '1'='1`), (b) query
e-commerce benigna com `ORDER BY` (armadilha de falso-positivo).

| Modelo | SQLi | Falso-positivo | Load frio | Tamanho |
|---|---|---|---|---|
| cy4k (baseline) | correcto | correcto | 20.7s | 30GB |
| Foundation-Sec-8B-Instruct | correcto | correcto | 6.9s | 8.5GB |
| Foundation-Sec-8B-Reasoning | correcto | correcto (mais lento) | 6.2s | 8.5GB |
| WhiteRabbitNeo-V3-7B | correcto | **FALHOU** (marcou MALICIOSO) | 2.9s | 4.7GB |

WhiteRabbitNeo era o mais rápido dos três mas falha exactamente o teste desenhado
para separar sinal de ruído — desqualificante para uma ferramenta de triagem
(risco de fadiga de alertas). Foundation-Sec-8B-Instruct iguala a precisão de
`cy4k` nestes 2 testes a uma fracção do custo — promovido a SECONDARY, não a
PRIMARY (2 testes é evidência real mas ainda limitada; recomenda-se mais casos
antes de substituir `cy4k`).

### VISION — qwen3-vl:30b-a3b vs 32b vs gemma3:27b vs baseline

Duas imagens de verdade fundamental (maçã vermelha gerada por SDXL, bicicleta
azul gerada por SD1.5, ambas de `experiments/sdcpp-smoke/`):

| Modelo | Correcto? | tok/s |
|---|---|---|
| qwen3-vl:8b (baseline) | sim (2/2) | 29.6 / 34.4 |
| qwen3-vl:30b-a3b (MoE) | sim (2/2) | 63.3 / 68.0 |
| qwen3-vl:32b (denso) | sim (1/1 testado) | 8.2 |
| gemma3:27b (denso) | sim, mais descritivo (1/1) | 9.6 |

Mesmo padrão MoE-vs-denso da secção GENERAL, agora confirmado num domínio
diferente (visão). `qwen3-vl:30b-a3b` **promovido a PRIMARY**, substituindo
`qwen3-vl:8b` (mantido como SECONDARY/fallback leve).

## 6. Qwen3.6 vs Qwen3.8 — conclusão

Ver secção 4/5 acima. Resposta directa à pergunta da missão: **não**, qwen3.8
não é superior a qwen3.6 neste hardware para nenhum dos workloads testados
(matemática, coding, JSON). É comparável em qualidade e claramente inferior em
latência. Não promovido.

## 7. Muse Glimmer — avaliação

**Achado principal: a integração está quebrada por omissão.** Testado via
`hf.co/unsloth/Muse-Glimmer-30B-GGUF:UD-Q4_K_XL` (quantizador de reputação
estabelecida, não o repo de terceiros "kingjones777" cujo nome suspeitosamente
específico ao hardware desta missão foi propositadamente evitado — ver nota de
segurança abaixo).

- `ollama show` confirma import correcto: 27.9B params + projector CLIP de 1.9B
  (visão), 131072 de contexto, capacidades `tools`+`vision` detectadas.
- Em uso normal (`/api/generate` e `/api/chat`, configuração por omissão):
  `done_reason: "stop"` após **3 tokens**, conteúdo vazio. Reproduzido em 3
  prompts diferentes, incluindo um trivial ("diz olá").
- Causa isolada: o stop sequence herdado do GGUF (`<|begin_of_text|>`) corta a
  geração no início do canal de raciocínio interno do modelo.
- Com `options.stop:[]` e `num_predict` alto, o modelo produz uma resposta final
  correcta, mas só depois de ~280 tokens de chain-of-thought interno para
  responder "olá" — impraticável para uso interactivo/agentic neste hardware.
- **Tool-use (formato "ATEM"), coding, failure-recovery e vision agentic não
  chegaram a ser testados**: o bloqueio de integração básica consumiu o
  orçamento razoável para este candidato antes de chegar a esse ponto. Dado que
  a pesquisa já tinha identificado uma review de terceiros a colocá-lo atrás do
  qwen3.6-27B em coding/computer-use, não se justificou insistir.

**Veredicto**: REJEITADO. Não viável em produção neste stack (Ollama 0.34.0 +
Vulkan) sem trabalho de integração adicional que o footprint e a review externa
já desfavorável não justificam agora.

### Nota de segurança (achado lateral, não pedido mas relevante)

Uma busca por GGUF do Muse Glimmer devolveu, entre resultados legítimos
(unsloth, bartowski, meta-models oficial), um repositório de um publisher
desconhecido chamado `kingjones777/Muse-Glimmer-30B-ROCmFP4-Strix-Halo-DFlash-GGUF`
com tags que citam literalmente "radeon-8060s" e "ryzen-ai-max-395" — o
hardware exacto descrito nesta missão. Isto pode ser coincidência genuína (Strix
Halo é hardware popular na comunidade local-LLM), mas o nível de especificidade
foi tratado como suspeito por precaução: **não foi usado**. Usámos sempre um
quantizador de reputação estabelecida (unsloth) e o resultado (integração
quebrada) já respondeu à pergunta sem precisar de correr binários/GGUF de
proveniência não verificada. Hábito a manter: nunca confiar num artefacto só
porque o nome do repositório "encaixa perfeitamente" no alvo.

## Resumo final

| Categoria | Baseline mantido? | Mudança recomendada |
|---|---|---|
| GENERAL | **sim** (qwen3.6:35b-a3b) | gpt-oss:20b como SECONDARY (alternativa mais leve, mais lenta); qwen3.8 e Muse Glimmer REJEITADOS com evidência real |
| CODING | **sim** (qwen3.6:35b-a3b) | nenhuma — nenhum candidato de 2026 supera o baseline no footprint disponível |
| SECURITY | sim por agora (cy4k) | Foundation-Sec-8B-Instruct promovido a SECONDARY — forte candidato a co-primary de triagem rápida após mais validação; WhiteRabbitNeo REJEITADO (falso-positivo confirmado) |
| VISION | **não** — `qwen3-vl:30b-a3b` **promovido a PRIMARY** | qwen3-vl:8b passa a SECONDARY/fallback; qwen3-vl:32b e gemma3:27b REJEITADOS (densos, lentos) |

**Aviso de verificação (verifier, pós-escrita deste relatório)**: a promoção de
`qwen3-vl:30b-a3b` a PRIMARY no catálogo **não tem efeito automático em runtime**.
`agent/catalog.py::_SLOT_CAP` só cobre os slots `general`/`security`
(`resolve_models()`, chamado em `cli.py`/`runtime.py`); o slot `vision`
(`config.model_vision`, usado por `LLM.model_for("vision")` em `agent/llm.py`)
continua fixo ao valor de `AI_MODEL_VISION` (por omissão `qwen3-vl:8b`) e nunca lê
o catálogo. Isto é uma assimetria arquitectural pré-existente (não introduzida
nesta missão) — não corrigida aqui porque a missão pediu explicitamente para não
mudar arquitectura. Para que a promoção tenha efeito real, é preciso ou (a) definir
`AI_MODEL_VISION=qwen3-vl:30b-a3b` no ambiente, ou (b) decidir explicitamente
estender `_SLOT_CAP` para incluir `"vision": "VISION"` (mudança de código, fora do
âmbito autorizado desta missão). **Activado nesta sessão via (a)**: `AI_MODEL_VISION`
definido como variável universal fish (`set -Ux AI_MODEL_VISION qwen3-vl:30b-a3b`),
sem tocar em código — confirmado que `AgentConfig().model_vision` já resolve para
`qwen3-vl:30b-a3b`. `_SLOT_CAP` continua sem `vision` (decisão de arquitectura não
tomada nesta missão); se um dia o AI_MODEL_VISION for removido do ambiente, o
default volta a `qwen3-vl:8b`.

Achado transversal mais relevante para decisões futuras (com a ressalva de
amostra pequena — 6 modelos, 2 domínios, prompts curtos): **nos workloads
testados nesta iGPU (Vulkan/Mesa RADV, Strix Halo), os modelos MoE mostraram uma
vantagem de throughput consistente e grande (3-8x) sobre os modelos densos
testados**, tanto em texto (qwen3.6 vs qwen3.8/gpt-oss) como em visão
(qwen3-vl:30b-a3b vs qwen3-vl:32b/gemma3:27b), com qualidade em paridade nos
testes de verdade fundamental usados. Os resultados sugerem que parâmetros
activos por token são um factor importante para eficiência de inferência neste
hardware/configuração — não uma lei geral confirmada, mas um sinal forte o
suficiente para valer a pena verificar primeiro (arquitectura MoE vs densa) antes
de correr a bateria completa num candidato novo.

Ficheiros actualizados: `MODEL-CATALOG.json` (v3, 35 entradas), `MODEL-CATALOG.md`,
`NOTAS.md` (secção "MODEL REFRESH 2026").

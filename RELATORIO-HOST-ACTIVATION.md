# RELATÓRIO — ACTIVAÇÃO NO HOST REAL (2026-09-18)

Missão: sair da sandbox e provar no laptop (CachyOS, Ryzen AI Max+ / Radeon 8060S
Strix Halo, 58GB) o que a plataforma `~/ai` consegue mesmo fazer. Nada de core novo:
router, broker, TaskManager, runtime, policy, RAG, memória e MCP ficaram intactos.
Cada afirmação aqui tem comando e output por trás.

---

## CURRENT BASELINE (host real, medida hoje)

Reproduz-se com um comando: `python3 tests/baseline.py` (escreve `state/baseline.json`).

| Suite | Resultado | Antes |
|---|---|---|
| `pytest tests/` | **326 passed, 20 skipped, 0 failed** (5 corridas seguidas, mesmo número) | 291 passed + **1 FAILED** |
| `tests/battery_orchestration.py` | **116/116** (decisão 0.09ms média) | 116/116 |
| `tests/e2e_cli.py` | **32/32** (11 REAL, 21 MOCK) | 32/32 |
| `tests/next_generation_benchmark/run.py` | **novo**: 14 REAL · 5 MOCK · 5 SKIPPED · 0 FAIL | não existia |
| `ai doctor` | OPERACIONAL COM AVISOS (Qdrant/túnel em baixo) | idem |

A baseline "292/292" herdada não era reproduzível: a suite tinha uma falha real
(ver FAILURES #1).

**Os 20 skips, classificados.** Todos caem numa única categoria e numa única causa:

| Categoria | N | Causa | Como os tornar verdes |
|---|---|---|---|
| NOT AVAILABLE | 20 | Qdrant em `127.0.0.1:6333` fora de serviço (testes reais de RAG, memória e ingestão de documentos) | `um790 tunnel` e correr de novo |

Não há skips NOT APPLICABLE, INTENTIONALLY SKIPPED, ENVIRONMENT-DEPENDENT nem
BROKEN TEST. As razões passaram a dizer que serviço falta em vez de "Qdrant/Ollama
indisponível" quando só o Qdrant está em baixo, e as sondas vivem num sítio só
(`tests/_env.py`). Nenhum teste assume que um pacote está ausente: sonda sempre.

---

## UM790 — INACESSÍVEL, COM PROVA

A ponte `~/osint/bin/um790` está correcta e não foi alterada (SSH `erico@192.168.1.199:2222`,
túnel para Ollama 11435 / Qdrant 6333 / TEI 8091-8092). O servidor é que não está lá.

| Sonda | Resultado |
|---|---|
| `ssh -p 2222 erico@192.168.1.199` | Connection refused |
| `ping 192.168.1.199` | responde, 2.2ms |
| `nmap -Pn -p- 192.168.1.199` | zero portas abertas em 65535 |
| MAC de 192.168.1.199 | `d8:e3:5e:70:d4:94` = **LG Innotek** (o UM790 não é LG) |
| `nmap -p 22,2222,11434,6333,8188 192.168.1.0/24 --open` | só `.151`, `.214` (Altice Labs) e o router `.254` |
| fingerprint SSH conhecido do UM790 | não corresponde a nenhum host vivo da rede |

Conclusão: o IP foi reatribuído por DHCP a outro dispositivo; o UM790 está desligado
ou noutra rede. **Não é firewall local**: o kill-switch (`/etc/nftables-kswbase.nft`)
aceita `192.168.0.0/16` e só faz drop a DNS para a LAN, e o router responde em 80/443.

Consequência: tudo o que dependia do MEDIA WORKER remoto fica SKIPPED com motivo,
nunca fingido. Quando o servidor voltar, o caminho de recuperação é `um790 tunnel`
e depois `ai doctor` (que já verifica Qdrant/TEI/rerank pelo túnel).

---

## MEDIA WORKER / COMFYUI

Arquitectura pretendida (`ai/content → broker → background job → MEDIA WORKER → artefacto`)
está implementada até ao limite do que o host permite: a superfície `content` classifica
`exec_class=MEDIA`, o broker marca `REMOTE_CANDIDATE`, o job corre em background e
produz artefacto. O último salto (ComfyUI) não tem backend:

- ComfyUI **não instalado** no laptop (`~/ComfyUI` ausente, porta 8188 fechada).
- Sem `torch`, sem `diffusers`, sem ROCm (`/opt/rocm` ausente). GPU só com Vulkan/RADV.
- UM790, que era o alvo, está fora da rede.

Decisão: **não instalar** stack de geração às cegas. ComfyUI continua definido como
backend de media, nunca como segundo orquestrador. O broker já degrada para LOCAL
sem falhar o chat.

---

## O QUE PASSOU A EXISTIR (implementado e testado)

### 1. Compreensão de vídeo end-to-end (§13)
Faltavam as duas peças que tornavam o pipeline impossível: o agente não sabia
amostrar frames nem olhar para uma imagem.

- `media_frames` (SAFE_WRITE): N frames uniformemente espaçados, escala máx. 896px,
  confinado ao workspace, sem sobrescrever sem `overwrite=1`.
- `image_describe` (READ_ONLY): usa o **slot vision já existente** da camada LLM
  (`qwen3-vl:8b`), sem provider novo.

Prova (clipe fabricado com conteúdo conhecido: 3 cenas + voz):

```
media_probe    -> 12.60s, h264 640x360, aac 22050Hz
media_frames   -> frames em 2.10s / 6.30s / 10.50s
image_describe -> "ALPHA 7" · "BRAVO 12" · "CHARLIE 99"   (3/3 correctos)
media_transcribe -> "Alpha seven. Bravo twelve. Charlie ninety nine."
```

### 2. `resume` e `approve` de jobs (§21)
`pause` existia e funcionava; **não havia forma de retomar** — o job ficava PAUSED
para sempre e `ai job approve` respondia "subcomando desconhecido". O `TaskManager`
já tinha `resume()` com staleness guard; faltava ligar.

Mudança mínima: `JobManager.resume()` relança o worker desanexado e `run_worker`
entra pelo `TaskManager.resume()` quando a task está PAUSED. Zero lógica de retoma nova.

Prova no host: job pausado a 0 passos, `ai job resume` → COMPLETED com artefacto
`transcricao.txt` e validação PASS.

### 3. Bateria `tests/next_generation_benchmark/` (§28)
24 casos em 18 domínios, cada um marcado REAL / MOCK / SKIPPED / FAIL. A validação é
objectiva: asserts executados sobre o código gerado, texto lido comparado com o
conteúdo conhecido do frame, transcrição comparada com a frase falada. "Ficheiro
criado" e "o modelo disse que sim" não contam.

---

## BENCHMARKS (todos no laptop, hoje)

### Modelos de linguagem (`experiments/bench_model.sh`)

| Modelo | TTFT frio | TTFT quente | tok/s ger. | RAM |
|---|---|---|---|---|
| `qwen3.6:35b-a3b` | 14.6s total | 3.5s total | 78.9 / 75.5 | 22GB |
| `qwen3-coder:30b` | 6.2s | **0.02s** | 77.2 | 19GB |
| `cy4k:latest` | **15.4s** | 0.67s | 57.3 | 29GB |
| `qwen3-vl:8b` | 10.1s total | 6.4s total | 41.3 | 7GB |
| `qwen3:4b` | 5.7s total | 3.6s total | 72.5 | 3GB |

### Qualidade (validação objectiva)

| Domínio | Caso | Resultado |
|---|---|---|
| GENERAL | facto verificável + JSON estruturado | PASS |
| CODING | escrever `slugify()` e corrigir off-by-one, asserts executados | PASS |
| SECURITY | triagem de log (`cy4k`) identificou SQL injection | PASS |
| VISION | ler texto em imagem | 4/4 frames |
| VIDEO | compreensão (frames + voz) | PASS |
| AUDIO | STT `small`: frase exacta; `base`/`tiny` erram palavras | PASS |
| DATA | SQL analítico sobre CSV (DuckDB) | PASS |
| DOCS | leitura de documento | PASS |
| BACKGROUND | ciclo de vida + chat responsivo durante job | PASS |
| MULTIAGENTE | pergunta simples → 1 agente/FAST; tarefa composta → DEEP | PASS |

### STT (faster-whisper, CPU int8, clipe de 7.3s)

| Modelo | Tempo | Exactidão |
|---|---|---|
| tiny | 1.0s | erra 2 palavras |
| base | 1.2s | erra 1 palavra |
| **small** | 2.0s | **frase completa correcta** |

---

## PROMOÇÕES E DECISÕES DE MODELO

- `faster-whisper` **PRIMARY confirmado** (era PRIMARY com fonte PROSPECT: contradição
  interna do catálogo, agora com medição real). Default `small`.
- `qwen3-coder:30b` → **SECONDARY**, não promovido: passou os mesmos testes de coding
  que o geral, ao mesmo custo. Manter um modelo quente vale mais do que dois.
- `qwen3:4b` → **SECONDARY** (fallback leve).
- `espeak-ng` → **EXPERIMENTAL**: em inglês o round-trip TTS→STT recupera o texto
  exacto; em **PT-PT falha** (ininteligível para o whisper). É o gap de TTS real.
- `cy4k`, `qwen3.6:35b-a3b`, `qwen3-vl:8b` → PRIMARY mantidos, agora com números medidos.
- Candidatos sem host (`qwen3-coder-next:80b-a3b`, `qwen-image-edit`, `ltx-2`,
  `kokoro-82m`, `hunyuan3d-2`) → **EXPERIMENTAL, não avaliados**, com o motivo escrito
  no catálogo. Nenhum foi instalado.

`MODEL-CATALOG.json` e `MODEL-CATALOG.md` reflectem isto; o markdown passou a ser
gerado a partir do JSON.

---

## LAPTOP vs UM790 (evidência, não intuição)

Com o UM790 fora da rede, tudo o que foi medido corre **LOCAL** e chega:
chat quente 1.4-3.5s, coding 1.5s, visão 6-12s por frame, STT 0.28x tempo-real,
RAG denso sem Qdrant (degradação controlada, já sinalizada pelo doctor).

O que continua a justificar REMOTE quando o servidor voltar: geração de imagem/vídeo/3D
(exige backend que o laptop não tem), `large-v3` de STT, e modelos de 48GB+.
A política do broker (`REMOTE_CANDIDATE`, nunca obrigatório) está correcta: sem túnel
degrada, não falha.

---

## PRIVACIDADE

- Nada sai da máquina: LLM em `127.0.0.1:11434`, embeddings locais, Qdrant/TEI via
  túnel SSH quando existir. Zero telemetria.
- `image_describe` envia a imagem para `AI_LLM_ENDPOINT`. Enquanto essa variável for
  local (default), a imagem não sai do host. Vale como nota de operação: apontá-la
  para fora passa a exportar ficheiros do workspace.
- Os benchmarks só usam ficheiros gerados em tempdirs; nada de conteúdo do utilizador.

---

## SEGURANÇA

Revisão adversarial feita sobre o código novo, com modelo de ameaça explícito: agente
sob injecção indirecta, com acesso à tool `shell`. Confirmado correcto: `ctx.resolve()`
bloqueia `..`, caminho absoluto **e symlink** (testado); não há injecção de argv no
ffmpeg (os caminhos são sempre absolutos, nunca começam por `-`); os demuxers perigosos
do ffmpeg (HLS, concat) recusam ficheiros com as extensões permitidas.

Cinco fragilidades reais encontradas e **corrigidas** nesta sessão:

1. **Aprovação com carta-branca.** `ai job approve` aprovava *todas* as confirmações
   seguintes do job, não só a que o dono viu. Agora a aprovação vale **uma vez** e só
   para a acção exacta (tool + args) que ficou pendente; se o contexto mudou, o
   fingerprint não bate e volta a exigir confirmação. Teste por mutação: desligar a
   verificação faz o teste falhar.
2. **Flag de aprovação herdada.** `AI_JOB_APPROVE=1` viajava no ambiente para tudo o
   que o job executasse, incluindo novos jobs. Agora é removida do ambiente do worker
   e nunca é propagada no spawn.
3. **Dois workers na mesma task.** `resume` não tinha exclusão mútua: duas invocações
   lançavam dois runtimes sobre o mesmo ficheiro de estado (efeitos laterais
   duplicados). Agora há lock por job com PID, reclamável se o dono morreu. Testado
   com duas threads: só um worker executa.
4. **Exfiltração por `image_describe`.** Era READ_ONLY (sem fricção) e enviava os bytes
   do ficheiro para `AI_LLM_ENDPOINT`, que podia ser apontado para fora. Agora só envia
   para endpoint local, salvo `AI_ALLOW_EXTERNAL=1` explícito.
5. **Injecção indirecta por imagem.** O texto lido de um PNG entrava na history do
   executor como se fosse instrução. Passa a entrar marcado como dados.

Também corrigido: orçamento de tempo agregado na extracção de frames (era por frame,
32×), revalidação do `outdir` depois do `mkdir` (TOCTOU por symlink), e ambiente
mínimo ao executar código gerado pelo modelo na bateria.

Nota de classificação: `media_transcribe` estava SAFE_WRITE mas não escreve nada no
workspace; passou a READ_ONLY (menos fricção, classificação honesta).

Achados deixados em aberto, por serem pré-existentes e fora do âmbito: o campo
`requires_confirmation` das ToolSpec está morto (a decisão vem só de `effective_risk`),
e `cp`/`tee` para fora do workspace continuam SAFE_WRITE enquanto `write_file` tem
guarda própria.

---

## FALSO COMPLETED: EXECUÇÃO NÃO É CONTEÚDO

*Problema:* um job de transcrição terminou `COMPLETED` com validação `PASS` enquanto o
ficheiro escrito dizia "Alpha Sammon, Bravo 12, Charly-Einted Iron".

*Evidência:* a validação tinha um único check aplicável, "passos sem falha", de nível
execução. Todos os checks verdes davam `PASS`, e `PASS` lia-se como "o resultado está
certo". Nunca houve verificação do conteúdo produzido.

*Mudança:* cada check passou a declarar o seu nível, `execution` ou `content`, e o
veredicto passou a respeitar a diferença.

| Veredicto | Significado |
|---|---|
| `PASS` | todos os checks verdes **e pelo menos um de conteúdo** |
| `EXECUTED` | correu sem erros, nenhuma verificação de conteúdo era aplicável |
| `FAIL` | algum check falhou (execução ou conteúdo) |
| `PARTIAL` | nada aplicável, nem provado nem refutado |

*Resultado:* o mesmo pedido, repetido no host, dá agora
`COMPLETED` com `validação: EXECUTED (correu sem erros; conteúdo não verificado)`.

### O que passou a ser verificável, por ferramenta

| Ferramenta | Execução | Conteúdo | Continua por provar |
|---|---|---|---|
| `media_probe` | ffprobe devolve JSON | os metadados são o conteúdo | nada de relevante |
| `media_convert` | ffmpeg termina e escreve | saída **decodifica**, tem streams, duração bate com o stream homólogo da origem | se o resultado soa ou parece bem |
| `media_transcribe` | whisper corre | só com `expect=<texto conhecido>`: compara palavras e **falha** se não bater | exactidão sem referência |
| `image_describe` | o modelo responde | nada | a descrição pode estar errada |

A validação de tarefa ganhou o mesmo critério: ficheiros de media produzidos são
abertos com ffprobe e têm de ter os streams esperados e duração não nula. Um ficheiro
com o nome certo e lixo dentro passa a dar `FAIL`, não `PASS`.

### O que a confiança do modelo apanha e o que não apanha

Medido hoje com faster-whisper, quatro tipos de áudio:

| Sinal | Fala boa | Áudio mau | Detecta? |
|---|---|---|---|
| probabilidade de idioma | 0.87 a 0.94 | 0.30 a 0.57 | sim |
| `avg_logprob` | -0.33 | -0.83 em fala mal sintetizada | parcialmente |
| segmentos devolvidos | 1 ou mais | 0 em silêncio, ruído e tom puro | sim |
| palavra trocada com confiança normal | "jumps" lido como "dumps", logprob -0.46 | igual a uma boa | **não** |

Conclusão aplicada no código: os avisos de confiança sinalizam idioma incerto,
repetição anormal, ausência de fala e confiança baixa. Uma palavra trocada com
confiança normal é indetectável sem referência, e o sistema diz isso em vez de
prometer exactidão.

### Um teste instável, encontrado e fechado

A verificação independente viu a suite oscilar entre corridas. A causa era o teste novo
de exclusão mútua de workers: usava duas threads e um `sleep`, e quando o primeiro
worker terminava antes de o segundo arrancar, contava duas execuções legítimas. Passou
a sincronizar com eventos, mantendo o primeiro worker dentro da task enquanto o segundo
tenta. Cinco corridas seguidas dão exactamente o mesmo número.

### Revisão adversarial dos próprios quality gates

A primeira versão dos gates foi atacada antes de ser dada por fechada. Cinco defeitos
reais, todos corrigidos e travados por teste com mutação (reverter o fix faz o teste
falhar):

1. **Referência inútil fabricava prova.** `expect=""`, `expect="..."` ou `expect="the"`
   davam "100% das palavras" sobre qualquer transcrição. Agora a referência precisa de
   pelo menos três palavras reais e é recusada antes de o modelo correr.
2. **A validação inventava um check de conteúdo.** Bastava um `expect` com espaços
   para a tarefa ganhar um check verde de nível conteúdo que não verificou nada. Agora
   usa o mesmo critério da ferramenta.
3. **Conversão falhada destruía o destino.** Com `overwrite=1`, uma conversão que
   falhasse apagava o ficheiro bom que lá estava. Agora escreve para temporário e só
   substitui depois de a saída decodificar.
4. **Task COMPLETED com validação FAIL.** O estado só olhava para falhas chamadas
   `pytest` ou `py_compile`, por isso media que não decodifica dava veredicto FAIL com
   a task COMPLETED e um visto verde. Agora qualquer check de conteúdo falhado faz a
   task FAILED, e o estado nunca aparece a verde quando a validação falhou.
5. **Metadados grandes eram lidos como ficheiro partido.** O helper de ffprobe da
   validação reutilizava uma função que corta a saída aos últimos 2000 caracteres: o
   JSON ficava truncado e um mp3 perfeitamente válido dava "não decodifica". Apanhado
   numa execução real, não em teoria.

Segunda ronda adversarial, sobre as próprias correcções, mais três defeitos:

6. **Um comando falhado desculpava conteúdo quebrado.** O estado final tratava
   qualquer `run` falhado como sonda de diagnóstico, por isso bastava um comando
   falhado a meio para uma task com media inválido voltar a acabar COMPLETED. A
   definição de sonda passou a existir num sítio só, partilhada entre a validação e o
   runtime, e só conta `run` com `pytest` ou `py_compile`.
7. **Referência com palavras repetidas.** `expect="the the the"` tinha três palavras e
   batia em qualquer transcrição inglesa. Agora exigem-se três palavras **diferentes**.
8. **Nome do ficheiro temporário previsível.** A conversão escrevia para um nome
   derivado do destino e podia destruir um ficheiro do utilizador com esse nome. Passou
   a usar nome único gerado pelo sistema.

Um nono ajuste veio de observar o agente: ele converteu o ficheiro com `ffmpeg` pela
ferramenta genérica `run` em vez de `media_convert`, escapando à verificação. A
validação passou a verificar ficheiros de media tocados durante a tarefa, seja qual
for a via, e só quando a tarefa envolve media (custo zero nas outras).

## FAILURES ENCONTRADAS E CORRIGIDAS

**#1 — Suite vermelha herdada.**
*Problema:* `test_transcribe_graceful_without_pkg` falhava.
*Evidência:* `AssertionError: True is not false` — o teste assumia `faster-whisper`
ausente, mas o pacote está instalado no `.venv` desde 2026-09-18 12:55.
*Mudança:* teste passou a validar o ramo REAL (transcrição real, e 0 segmentos num tom
puro — prova de que não alucina) ou o ramo de erro claro, conforme o ambiente.
*Resultado:* suite verde (299 passed no fim do trabalho).

**#2 — Job pausado sem retorno.**
*Problema:* `ai job pause` funcionava; nada retomava. `approve` existia no `JobManager`
mas não na CLI.
*Evidência:* job `2de4e45ccd38` preso em PAUSED; `ai job approve` → "subcomando desconhecido".
*Mudança:* `JobManager.resume()` + ramo PAUSED no worker + `resume`/`approve` na CLI.
*Resultado:* job retomado até COMPLETED com artefacto; 2 testes novos.

**#3 — Agente degrada a transcrição sem razão.**
*Problema:* o executor escolheu `model="base"` e gravou "Alpha Sammon, Bravo 12,
Charly-Einted Iron" — e a validação deu PASS à mesma (valida execução, não semântica).
*Evidência:* `tool.requested {"path":"clipe.mp4","model":"base"}` nos logs do job.
*Mudança:* a descrição da tool passou a dizer o custo real medido (small custa ~0.8s
a mais e é o único exacto) em vez de listar as opções em pé de igualdade.
*Resultado:* orientação baseada em medição; a escolha continua do agente.

**#4 — Caso de benchmark errado (meu).** `data_query` chamado com `sql=` em vez de
`query=`. Corrigido; o caso passa e devolve o valor certo.

**#5 — Falso aviso de truncagem.** A verificação nova de `media_convert` comparava a
duração da saída com a do container de origem. Extrair um mp3 de 4.6s de um mp4 de
12.6s disparava "possivelmente truncada" sem haver problema nenhum.
*Mudança:* comparar com o stream homólogo (áudio com áudio, vídeo com vídeo).
*Resultado:* caso coberto por teste próprio.

---

## SKIPPED (capacidade ausente, com motivo)

| Domínio | Motivo |
|---|---|
| Geração de imagem | ComfyUI ausente, sem torch/ROCm, MEDIA WORKER fora da rede |
| Geração de vídeo | idem (LTX-2 / HunyuanVideo) |
| 3D | Hunyuan3D e Blender não instalados |
| Distribuído | endereço do UM790 desconhecido: `192.168.1.199` foi reatribuído por DHCP a outro aparelho. A bateria já não sonda esse IP; corre com `UM790_HOST=<ip>` quando o servidor voltar. Tailscale não serve daqui (cliente não instalado) |
| Web | sem tool de rede no registo, por desenho |

---

## GAPS QUE FICAM

1. **UM790 fora da rede** — bloqueia media worker, `large-v3`, modelos grandes e todo
   o eixo distribuído. É o desbloqueio de maior valor.
2. **TTS em português** — `espeak-ng` não serve. Kokoro/Piper exigem runtime
   (onnxruntime ou torch) ainda não instalado; a promoção precisa de benchmark.
3. **Validação semântica de media** — a camada de validação confirma que o passo
   correu, não que o conteúdo está certo (evidência: FAILURE #3).
4. **Geração de imagem local** — via concreta existe e não foi tomada: os repositórios
   oficiais do Arch já trazem `rocm-hip-sdk 7.2.4` e `python-pytorch-rocm 2.14.0`, que
   cobrem o Strix Halo. São ~30GB de pacotes de sistema e exigem `sudo` com password
   (indisponível numa sessão não interactiva), por isso fica como decisão do dono, com
   benchmark antes de qualquer promoção.
5. **`bin/hack` e `bin/osint`** não usam o template `_surface.sh` como as outras
   superfícies; divergem se o template mudar.
6. **Conteúdo sem referência continua sem prova.** Resumos, descrições de imagem e
   transcrições sem `expect` ficam em `EXECUTED`. Isto é um limite honesto, não um
   defeito por corrigir: não existe medida objectiva para "o resumo está bom".

---

## COMO REPRODUZIR

```bash
cd ~/ai
python3 tests/baseline.py
```

Ou suite a suite:

```bash
python3 -m pytest tests/ -q -rs
python3 tests/battery_orchestration.py
python3 tests/e2e_cli.py
./.venv/bin/python tests/next_generation_benchmark/run.py
./experiments/bench_model.sh qwen3.6:35b-a3b
ai doctor
```

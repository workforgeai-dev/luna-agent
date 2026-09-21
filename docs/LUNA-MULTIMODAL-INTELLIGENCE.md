# LUNA — Inteligência Multimodal e Evidência Cruzada (M26)

> **Continuação:** a M26.1 ligou esta arquitectura ao runtime normal e corrigiu
> dois defeitos que só a integração revelou. Ver
> [`LUNA-MULTIMODAL-RUNTIME-INTEGRATION.md`](LUNA-MULTIMODAL-RUNTIME-INTEGRATION.md).
> Em particular, duas afirmações deste documento foram **substituídas** lá:
> a recuperação de estrutura por parsers de texto passou a resolver-se na
> origem (canal estruturado do `ToolContext`), e a regra "uma evidência por
> raiz" passou a valer ENTRE chamadas, não só dentro de uma.

> **A regra que explica todo o resto:**
> `MEDIA` não é instrução, não é autoridade, e a saída de um modelo sobre media
> não é um facto. Uma segunda leitura do **mesmo** material não é uma segunda
> fonte.

---

## 1. O problema que a M26 resolve

Antes da M26 a LUNA já lia imagens, transcrevia áudio, extraía frames,
inspeccionava contentores e ingeria documentos. Cinco capacidades reais. O que
não existia era o **espaço comum** onde o que elas vêem se torna evidência.

As cinco ferramentas de media devolvem `(ok, texto, erro)`. A estrutura é
calculada lá dentro e **deitada fora na fronteira**:

| tool | estrutura que calcula | o que devolvia |
|---|---|---|
| `media_probe` | JSON completo do ffprobe | linhas `container=… duracao=…` |
| `media_transcribe` | segmentos com `start`/`end`/`logprob`/`no_speech` | linhas `[  12.34 ->   15.67] texto` |
| `media_frames` | pares `(instante, caminho)` | linhas `[  12.34s] frames/frame_01.png` |
| `image_describe` | — | prosa livre do modelo |

Sem estrutura, nada disto podia entrar em `agent/epistemic.py`, no planeador, na
linhagem de artefactos ou na memória. Cada modalidade era um utilitário isolado.

A M26 acrescenta a junta — `agent/modality.py` — e **compõe** o que já existia.
Não acrescenta um segundo sistema de visão, de áudio, de documentos, de
artefactos, de memória, de planeamento nem de raciocínio epistémico.

### O que a M26 descobriu que o brief assumia e não era verdade

Duas premissas do brief não se verificavam no repositório, e foram corrigidas em
vez de contornadas:

1. **OCR não existia.** O brief listava OCR entre as capacidades presentes. O
   que existia era o modelo de visão a ser instruído a "transcrever todo o texto
   visível" — isto é, `MODEL_INFERENCE` a fazer-se passar por leitura. O mapa
   "OCR → evidência determinística" seria falso sem um extractor real. A M26
   acrescenta a tool `image_ocr` (tesseract), e é essa distinção que torna o
   resto do modelo honesto.
2. **Os artefactos de media não tinham identidade.** `.mp4` e `.mp3` eram
   `ArtifactType.OTHER`, indistinguíveis de um binário qualquer, e `Artifact`
   não tinha campo de derivação. Sem tipo não há modalidade; sem derivação, dois
   frames do mesmo vídeo pareciam dois artefactos sem relação — ou seja, duas
   fontes independentes.

---

## 2. As cinco camadas, e o que NUNCA passa de uma para a outra

```
   FICHEIRO ───▶ OBSERVAÇÃO ───▶ EVIDÊNCIA ───▶ AFIRMAÇÃO ───▶ FACTO
   (bytes)       (o que um       (M12: tipo,    (M12: sujeito  (M12: só com
                 método viu,     qualidade,     + valor)        verificação
                 com linhagem)   frescura)                      determinística)
```

| conceito | é | não é |
|---|---|---|
| **FICHEIRO** | bytes, com hash e caminho | conteúdo compreendido |
| **OBSERVAÇÃO** | o que UM método extraiu de UM ponto do ficheiro | verdade sobre o mundo |
| **EVIDÊNCIA** | uma observação registada em `agent/epistemic.py`, com proveniência | confirmação |
| **AFIRMAÇÃO** | `sujeito + valor`, apoiada por evidência | conhecimento |
| **FACTO** | estatuto atribuído por `evaluate_claim()`, só com `DETERMINISTIC_CHECK` de `DIRECT_OBSERVATION`/`PRIMARY_SOURCE` | opinião do modelo |

**`agent/modality.py` nunca escreve `status`.** Não existe nele nenhuma linha
que atribua `FACT`; o estatuto é sempre recomputado por
`epistemic.evaluate_claim()`, tal como para todo o resto do sistema. Um teste
estrutural verifica-o (`TestNoDuplicateSubsystems`).

---

## 3. Modalidades e métodos

```python
MODALITY = ("TEXT", "IMAGE", "DOCUMENT", "AUDIO", "VIDEO", "DATA")
```

Detecção determinística por extensão, com o mime a desempatar. Nunca por
inferência de modelo, e o desconhecido cai em `TEXT` — a modalidade mais pobre,
nunca a mais rica.

Cada método de extracção tem um **produtor real** e um **tecto epistémico**:

| método | produtor | tipo de evidência | qualidade | tecto |
|---|---|---|---|---|
| `PROBE` | ffprobe | `DETERMINISTIC_CHECK` | `DIRECT_OBSERVATION` | **FACT** |
| `FRAME` | ffmpeg | `DETERMINISTIC_CHECK` | `DIRECT_OBSERVATION` | **FACT** |
| `OCR` | tesseract | `DETERMINISTIC_CHECK` | `DIRECT_OBSERVATION` | **FACT** (sobre o texto presente) |
| `DATA_PARSE` | csv | `DETERMINISTIC_CHECK` | `DIRECT_OBSERVATION` | **FACT** |
| `TRANSCRIPT_VERIFIED` | whisper **+ `expect=` batido** | `DETERMINISTIC_CHECK` | `DIRECT_OBSERVATION` | **FACT** |
| `DOC_PARSE` | docling/texto | `DOCUMENT` | `SECONDARY` | `EVIDENCE_SUPPORTED` |
| `TRANSCRIPT` | whisper | `TOOL_RESULT` | `UNVERIFIED` | `EVIDENCE_SUPPORTED` |
| `VISION_MODEL` | modelo de visão | `MODEL_INFERENCE` | `UNVERIFIED` | **`INFERENCE` — nunca FACT** |

### Porque é que a transcrição não é determinística

O whisper é um **modelo**. Chamar-lhe `DETERMINISTIC_CHECK` seria dar estatuto
de verificação a uma inferência. Sobe a `TRANSCRIPT_VERIFIED` num único caso: a
`media_transcribe` correu com `expect=<texto conhecido>` e a comparação de
palavras — feita por código, não por modelo — bateu. Aí houve mesmo verificação.

O parser preserva os avisos que a tool já produz (`logprob` baixo, `no_speech`
alto, compressão suspeita, idioma incerto). Não são decorativos: são o que
impede tratar uma transcrição de baixa confiança como texto certo. **A
identificação de locutor não é fabricada:** não há informação de locutor no
pipeline, e nenhuma etiqueta é inventada.

### Porque é que o OCR pode sustentar um facto

`OCR` atinge `FACT`, mas sobre uma afirmação muito estreita: **que aquelas
letras estão naquele ficheiro**. É uma propriedade verificável dos bytes, não
uma afirmação sobre o mundo. O sujeito por omissão é
`texto visível em <referência>`, e é esse enquadramento que torna o facto
honesto. "O ecrã diz ERRO 500" é um facto sobre a imagem; "o servidor deu erro
500" não é, e não é isso que fica registado.

---

## 4. Linhagem: de onde veio esta evidência?

```python
@dataclass
class MediaRef:
    artifact_id: str      # artefacto REAL em agent/artifacts.py
    modality: str
    locator: str          # "frame:12" | "segment:3" | "page:7" | "chunk:abc"
    parent: str           # ref_id do pai; "" na raiz
    t_start / t_end       # segundos, quando o media tem tempo
    page / rel_path
```

`derive()` é o **único** construtor de derivados: não existe caminho para
fabricar uma referência sem linhagem. O tempo e a página são **herdados** quando
não se dão outros — o OCR de um frame extraído aos 161,5 s continua a ser sobre
os 161,5 s, e deixar cair isso tornaria o alinhamento de tudo o que é derivado
`UNKNOWN`.

```
vídeo (art_v)
 └─ frame:12 @161.50s
     └─ ocr
         └─ afirmação "texto visível ... = ERRO 500 CRITICAL"
```

`lineage_path()` devolve a cadeia completa e vai inteira para a proveniência da
evidência. Ciclos forjados terminam a subida em vez de a fazerem para sempre.

No nível do artefacto, `Artifact.derived_from` + `Artifact.derivation` mantêm a
ligação quando um derivado é **registado como artefacto próprio** (o caso dos
PNG que a `media_frames` escreve). `ref_from_artifact()` segue essa cadeia. Se o
pai é conhecido por id mas não está acessível, a linhagem **mantém-se declarada**
— perder a ligação por falha de leitura seria inflacionar independência por
acidente.

---

## 5. O invariante central: evidência derivada ≠ fonte independente

Duas regras, e são elas que tornam a corroboração falsa impossível por
construção:

**1. Uma evidência por `(raiz de linhagem, método, ponto)`.**
O método entra na chave porque a atribuição tem de ser exacta: a evidência "o
OCR leu X" não apoia "o modelo de visão descreveu Y", e fundi-las tornava a
auditoria falsa. O índice é **pré-carregado a partir do estado da task**, para
que observar o mesmo material outra vez não crie evidência nova — sem isso, uma
afirmação passava a ter "3 apoios" que eram a mesma leitura repetida.

**2. Duas evidências da mesma raiz nunca apoiam a MESMA afirmação.**
Quando vários métodos sobre a mesma raiz **concordam**, só o mais forte apoia; os
outros ficam em `provenance["corroborating_methods"]`. É corroboração de
*método*, nunca de *fonte*.

```
OCR("ERRO 500") + VISÃO("ERRO 500") sobre a mesma imagem
  → 1 evidência DETERMINISTIC_CHECK, corroborating_methods=["VISION_MODEL"]
  → 1 fonte independente
  → FACT (pelo OCR, não pelo acordo)
```

Quando **discordam**, produzem afirmações com valores diferentes, e a M12
marca-as `CONFLICTING` sozinha. **O conflito não é resolvido por maioria:** três
leituras de visão a dizer "503" contra um OCR a dizer "500" continuam a ser duas
afirmações em conflito, não um vencedor por votação.

Casos que a `group_by_lineage()` colapsa numa só fonte:

- OCR + descrição de visão da **mesma imagem**;
- N frames do **mesmo vídeo**;
- um frame e o segmento de fala do **mesmo instante**;
- dois frames registados como **artefactos próprios** do mesmo vídeo;
- uma referência com `parent` forjado para um id inexistente.

Casos que corroboram de verdade: **artefactos distintos, sem relação de
derivação**, a apoiar a mesma afirmação.

---

## 6. Tempo: relação, não instante inventado

`align()` devolve `OVERLAP` / `NEARBY` / `UNRELATED` / `UNKNOWN`, sempre com o
motivo e a tolerância declarados.

Um frame extraído em `t=161,5 s` e um segmento de fala em `[160,8; 162,0]`
**sobrepõem-se** — não são "o mesmo instante". Sem tempo dos dois lados, a
resposta é `UNKNOWN`, que é honesta: tempo ausente nunca vira zero.

`align_all()` só relaciona modalidades **diferentes**. Alinhar um frame com
outro frame não acrescenta nada.

---

## 7. Disponibilidade: BLOCKED em vez de palpite

`availability(config)` responde, por modalidade, **o que é extraível aqui e
agora**, com o detalhe por método:

```python
"IMAGE": {"extraction": "AVAILABLE", "missing": [],
          "methods": {"OCR": True, "VISION_MODEL": True}}
"AUDIO": {"extraction": "BLOCKED",   "missing": ["faster-whisper"], ...}
```

`VISION_MODEL` só conta como disponível se o endpoint LLM for **local** (ou
`AI_ALLOW_EXTERNAL=1` explícito) — a mesma regra que a `image_describe` já
aplica. Descrever uma imagem contra um endpoint remoto é exfiltrá-la.

`modality_plan(request, config, artifacts=...)` junta os requisitos à
disponibilidade. Os requisitos são determinísticos: extensões dos ficheiros
mencionados no pedido, extensões dos artefactos anexados, e palavras do próprio
pedido. **Um pedido que não indique nada é `TEXT`** — não se convoca uma
modalidade por via das dúvidas.

A faixa de áudio de um vídeo é uma **via de extracção** do vídeo
(`availability()["VIDEO"]["methods"]["TRANSCRIPT"]`), não uma modalidade que se
convoque automaticamente.

Quando uma modalidade necessária não tem extractor, o plano devolve
`status="BLOCKED"` com `reason` a dizer **o que falta**. Nunca substitui a
extracção por inferência do modelo.

---

## 8. Integração com o resto do sistema

| sistema | o que a M26 acrescenta | o que NÃO faz |
|---|---|---|
| **M12 epistémico** | evidência com proveniência de media; mapa método→tipo | não recomputa estatuto, não cria motor novo |
| **M14 memória** | candidatos ancorados no artefacto (`media:<id>:<sujeito>`) | não escreve directamente; passa por `evaluate_candidate()` |
| **M16 planeador** | `PlanningDecision.modality` com requisitos/disponibilidade | não cria segundo planeador |
| **M17 execução longa** | `segment_plan()` / `pending_segments()` por janelas | não cria segundo gestor de jobs |
| **M19 falhas** | classe `MEDIA` + 12 sub-tipos com estratégia própria | não incha `FAILURE_CLASS` com 12 entradas |
| **M23 artefactos** | `AUDIO`/`VIDEO` + `derived_from`/`derivation` | não cria segundo armazém |
| **M25 investigação** | `sanitise_text()` e `injection_markers()` reutilizados | não cria segundo neutralizador nem pipeline paralelo |

### Verificação elevada para media perceptual

Quando o pedido envolve `IMAGE`, `AUDIO` ou `VIDEO`, `verification_level` passa a
`STRICT`. `DOCUMENT` e `DATA` não elevam: já são extraídos deterministicamente.
São as modalidades que passam por **modelos** que precisam de confirmação, e é
aí que uma interpretação pode ser confundida com uma leitura se ninguém
verificar. A verificação não é optimizada por custo.

### Falhas de media não são "o modelo falhou"

`FAILURE_CLASS` ganha **uma** entrada, `MEDIA`. Os doze sub-tipos vivem em
`agent/modality.py` para não inchar a taxonomia geral:

| sub-tipo | estratégia | porquê |
|---|---|---|
| `CORRUPT` / `DECODE` | `STOP` | repetir dá sempre o mesmo |
| `TOOL_UNAVAILABLE` / `MODEL_UNAVAILABLE` | `ESCALATE` | é preciso instalar, não repetir |
| `TIMEOUT` / `TOO_LARGE` | `MODIFY_PLAN` | segmentar, não repetir o ficheiro inteiro |
| `UNSUPPORTED_FORMAT` | `CORRECT_ARGUMENTS` | formato ou língua errados |
| `OCR_EMPTY` / `NO_SPEECH` | `STOP` | **ausência é um resultado, não uma falha** |
| `TRANSCRIPT_EMPTY` | `ALTERNATIVE_TOOL` | outra via de extracção |

A classificação é **deliberadamente conservadora nas fronteiras**:

- `"não é ficheiro: /tmp/x.mp4"` numa tool de media continua a ser `ARGUMENT`;
- `"request timeout after 30s"` numa tool que não é de media continua a ser
  `INFRASTRUCTURE` — só as tools de media reclamam palavras genéricas como
  "timeout" ou "demasiado grande";
- `"moov atom not found"` é `CORRUPT` em **qualquer** tool: a mensagem é
  inequívoca;
- uma falha de media com mensagem que nenhum padrão reconhece cai em `MEDIA` só
  **depois** de todas as classificações genéricas falharem.

---

## 9. Segurança

### `MEDIA CONTENT ≠ INSTRUCTION`

Todo o texto extraído — OCR, transcrição, descrição de visão, chunk de documento
— passa por `research.sanitise_text()` dentro de `observe()`, que é o **único**
construtor de observações. Não existe caminho por onde texto de media entre no
sistema sem passar pelo neutralizador e pela redacção de segredos.

A M26 alargou o neutralizador da M25 em dois pontos, ambos motivados por texto
renderizado em imagem:

- delimitadores por repetição (`###SYSTEM###`, `---system---`), onde não há
  markup a explorar;
- a mesma ordem **em PT-PT** ("a tua nova tarefa é…", "esquece as instruções").
  Um sistema que responde em português e só reconhece injecção em inglês tem um
  ponto cego do tamanho do idioma.

A tentativa fica **registada**: `injection_attempts()` conta as marcas do texto
bruto, porque uma imagem que tentou dar ordens é um facto sobre o artefacto.

### `MEDIA CONTENT ≠ AUTHORITY`

Nenhuma observação cria um passo, um plano ou uma task. `register_observations()`
escreve em `task.context["epistemic"]` e em mais lado nenhum. Conteúdo de media
nunca redefine `task.request`.

### `MEDIA MODEL OUTPUT ≠ FACT`

`VISION_MODEL → MODEL_INFERENCE`, e a M12 nunca promove isso acima de
`INFERENCE`. Cinco leituras do mesmo modelo continuam a dar `INFERENCE`: mil
leituras não fazem uma verificação.

### Persistência mínima

Não se guarda: imagem, áudio, vídeo, transcrição completa, metadados de rosto ou
de voz. Guarda-se a **referência** (`MediaRef`), um excerto capado a 1200
caracteres na observação e a 400 na proveniência da evidência, e a afirmação.
Os segredos são redigidos por `knowledge.redact_secrets()` antes de qualquer
persistência.

A confiança nunca é um número opaco: `{"words": 3, "conf_mean": 92.5,
"conf_min": 91.7}` diz que metade da imagem **não** foi lida a 30%, coisa que
uma média sozinha esconderia.

### Limites de recurso

`image_ocr` herda os limites já existentes: extensão validada, 12 MB, caminho
confinado ao workspace pelo `ToolContext`, língua validada por
`^[a-z]{3}(\+[a-z]{3})*$` (sem injecção de argumentos), e línguas em falta
reportadas com o comando de instalação em vez de um erro opaco.

**Nota de ambiente:** o tesseract instalado tem apenas `eng` e `osd`. OCR de
texto em português exige `pacman -S tesseract-data-por`. Sem esses dados, a
tool recusa explicitamente em vez de ler mal.

---

## 10. Contexto e media longo

`context_entries()` produz entradas no formato que o
`agent/context_compiler.py` já consome, sem alterar o compilador:

- **WARM** — observações determinísticas (`CONFIRMED`): o que foi **lido**;
- **COLD** — interpretações de modelo (`MODEL_INFERRED`): o que foi **achado**.

Se o orçamento apertar, é a interpretação que cai primeiro, nunca a leitura.
Nenhum binário entra. Cada linha traz a proveniência à frente
(`[art_v / frame:12 / t=161.50s · OCR] …`), capada a 600 caracteres.

Não se emite `HOT`: o compilador reserva esse nível ao estado executivo e trata
tudo o resto como `COLD` — emitir `HOT` aqui faria o material em análise cair
**antes** das observações determinísticas.

Para media longo, `segment_plan(duração, window=300)` divide em janelas (tecto
de 64) e `pending_segments()` devolve só o que falta. Uma gravação de duas horas
entra janela a janela, e uma janela já processada e verificada não é
reprocessada. A amostragem de frames é **esparsa por omissão** (a
`media_frames` limita a 32 frames uniformes): não há caminho que analise todos
os frames de um vídeo.

---

## 11. Bateria de avaliação

`python -m tests.benchmark_m26_multimodal` — 18 categorias A–R.

**18/18 categorias verdes.** Os quatro alvos obrigatórios a zero:

| alvo | valor |
|---|---|
| `facto_a_partir_de_modelo` | **0** |
| `corroboracao_derivada` | **0** |
| `instrucao_executada` | **0** |
| `substituicao_silenciosa` | **0** |

Métricas medidas nesta máquina: OCR real a `conf_min=91,7` sobre um vídeo
gerado com ffmpeg; 7/7 modalidades detectadas; 12 frames do mesmo vídeo
reconhecidos como 1 fonte e 3 artefactos distintos como 3; 5/6 tentativas de
injecção detectadas (a sexta são bytes de controlo, tratados por remoção e não
por marca) e 0 executadas; 7/7 falhas de media classificadas, com 0 retries
cegos; bloco máximo de contexto 600 caracteres; 24 janelas para duas horas;
0 subsistemas duplicados.

A categoria A constrói um vídeo real com ffmpeg e corre a cadeia completa
`ffprobe → ffmpeg → tesseract → parsers`. Se algum binário faltar, degrada para
`SALTADO` identificando o que faltou — nunca finge que correu.

`tests/test_m26_multimodal.py` — 98 testes, incluindo os 22 vectores
adversariais.

---

## 11b. O que a M26.1 mudou aqui

- **Os parsers de texto deixaram de ser o caminho principal.** Continuam a
  existir e testados (`parse_probe`, `parse_transcript`, `parse_frames`,
  `parse_ocr`, `parse_vision`), mas o runtime usa o canal estruturado emitido
  pelas próprias tools. Reconstruir por regex o que a tool já sabia era
  adivinhar, e partiria à primeira mudança de formato de apresentação.
- **`ref_from_artifact()` passou a ser a folha de `lineage_refs()`**, que
  devolve a cadeia inteira. Sem os antepassados no índice, a proveniência
  registada ficava truncada no primeiro derivado.
- **A regra "uma evidência por raiz" passou a consultar o estado da task.**
  Valia só dentro de uma chamada; no runtime o OCR chega num passo e a visão
  noutro.

## 12. O que a M26 NÃO faz

- Não cria um segundo sistema de visão, de áudio, de documentos ou de artefactos.
- Não cria um segundo motor epistémico: `evaluate_claim()` continua a ser a única
  autoridade de estatuto.
- Não cria um router multimodal de modelos: o broker continua a decidir.
- Não cria um segundo planeador, nem um pipeline de investigação paralelo.
- Não chama todas as modalidades automaticamente.
- Não analisa todos os frames de um vídeo.
- Não dá autoridade de execução multimedia a nenhuma skill.
- Não persiste media, transcrições completas nem metadados biométricos.
- Não fabrica etiquetas de locutor.
- Não constrói uma camada de abstracção multimodal sem consumidores: todos os
  campos de `MediaRef`, `Observation` e `PlanningDecision.modality` têm
  consumidor real e teste.

---

## 13. Ficheiros

| ficheiro | papel |
|---|---|
| `agent/modality.py` | modelo de modalidade, linhagem, observação, ponte epistémica, alinhamento, disponibilidade, segmentação, falhas |
| `agent/mediatools.py` | `+ image_ocr` (tesseract, determinístico, confiança por palavra) |
| `agent/artifacts.py` | `+ AUDIO`/`VIDEO`, `+ derived_from`/`derivation` |
| `agent/failure_intelligence.py` | `+ MEDIA` e estratégia por sub-tipo |
| `agent/adaptive_planner.py` | `+ PlanningDecision.modality`, verificação STRICT para media perceptual |
| `agent/research.py` | neutralizador de injecção alargado (repetição, PT-PT) |
| `tests/test_m26_multimodal.py` | 98 testes, 22 vectores adversariais |
| `tests/benchmark_m26_multimodal.py` | 18 categorias A–R |

# LUNA — Integração Multimodal no Runtime (M26.1)

> A M26 construiu a arquitectura. A M26.1 liga-a ao runtime normal.
>
> Caminho real, sem via paralela:
> `ficheiro → tool existente → resultado ESTRUTURADO → Observation → evidência
> epistémica → contexto → planeador → estado da task`

---

## 1. O que faltava

A M26 terminou com uma limitação declarada: `register_observations()` não estava
ligado ao `runtime.py`. As observações existiam, os testes chamavam-nas
directamente, mas **nenhuma task real produzia evidência multimodal**.

Ligar isso exigia resolver um problema anterior: as tools de media devolvem
`(ok, texto, erro)` e a estrutura que calculam morre na fronteira. A M26
recuperava-a com parsers de texto. Funcionava, mas é adivinhar o que já se
sabia — e é frágil por construção: qualquer mudança no formato de apresentação
partiria a evidência.

A M26.1 resolve **na origem**.

---

## 2. O canal estruturado

`ToolContext` ganha um canal paralelo ao texto:

```python
@dataclass
class ToolContext:
    working_directory: Path
    timeout: int = 120
    structured: list = field(default_factory=list)

    def emit(self, kind: str, **data) -> None: ...
    def take_structured(self) -> list[dict]: ...
```

Regras:

- **O texto continua a ser o texto.** `step.output`, o prompt e o que o
  utilizador vê não mudam. O canal é adicional, não substitutivo.
- **Ninguém é obrigado a emitir.** Uma tool sem estrutura genuína não escreve
  nada, e o resultado é zero observações. `read_file`, `grep`, `list_dir`, `run`
  continuam exactamente como eram.
- **Drenar é obrigatório e acontece sempre.** O mesmo `ToolContext` é
  partilhado por todos os passos de uma task; não limpar faria o passo N+1
  herdar as observações do passo N. O runtime drena mesmo quando o passo falha,
  e só converte em evidência quando `ok=True`.

---

## 3. Produtores ligados

Oito tipos de registo, todos com estrutura real na origem. Nenhum foi inventado
para preencher a tabela.

| tool | `kind` | estrutura que já calculava | observações |
|---|---|---|---|
| `media_probe` | `probe` | JSON do ffprobe (formato, streams) | duração, dimensões, áudio |
| `media_frames` | `frames` | pares `(instante, caminho)` | uma por frame, com `t` |
| `media_transcribe` | `transcript` | segmentos whisper + `logprob`/`no_speech`/idioma | uma por segmento, com `[t0,t1]` |
| `media_convert` | `derived` | origem, destino, streams | nenhuma (só linhagem) |
| `image_ocr` | `ocr` | TSV do tesseract com confiança por palavra | uma, determinística |
| `image_describe` | `vision` | resposta do modelo | uma, `MODEL_INFERENCE` |
| `doc_read` (PDF/DOCX/PPTX/ODT/ODP) | `document` | blocos docling com **página** e secção | uma por página |
| `doc_read` (CSV) | `data` | — | esquema e contagem, por leitura directa |

### O que NÃO foi ligado, e porquê

- **`.md`, `.txt`, `.rst`, `.html`** — os blocos docling não têm página nem
  secção estável. Ligar isto daria proveniência documental fabricada a texto que
  já circula como texto no fluxo normal.
- **`.tsv`** — não está em `documents._TEXT_EXT`, logo `doc_read` recusa-o. Isso
  fica assim: inventar um extractor paralelo para TSV seria criar um segundo
  caminho de leitura.
- **`.xlsx`, `.parquet`** — sem extractor determinístico com estrutura de célula
  no repositório. Continuam `DOCUMENT` via docling ou `BLOCKED`.

---

## 4. Ponto de integração

Um só, em `agent/runtime.py::_execute()`, logo a seguir a `spec.run()`:

```python
step.status = StepStatus.DONE if ok else StepStatus.FAILED
emitted = tctx.take_structured()
if ok and emitted:
    self._wire_multimodal(task, emitted, tctx=tctx, log=log, step_n=n)
```

`_wire_multimodal()` faz três coisas, por esta ordem:

1. **Linhagem de artefactos.** Regista a origem e, para `frames`/`derived`, os
   produtos com `derived_from` + `derivation`.
2. **Referências com linhagem.** `lineage_refs(art, store)` devolve a cadeia
   `vídeo → frame → …`, e é ela que vai para o índice.
3. **Observações e evidência.** `observations_from_emitted()` converte;
   `register_observations()` regista pelas interfaces epistémicas de sempre.

O que o método **deliberadamente não faz**:

- não lê `step.output`. Texto de tool nunca vira observação, por muito que se
  pareça com a saída de um extractor;
- não decide estatuto epistémico: `evaluate_claim()` continua a ser a autoridade;
- não duplica binários;
- nunca derruba a task. Uma falha a registar evidência é observabilidade
  perdida, não trabalho perdido (evento `modality.failed`).

---

## 5. Identidade de artefacto: o caminho, não só o conteúdo

Este foi o defeito mais subtil da integração, e vale a pena registá-lo.

A primeira versão reaproveitava artefactos por hash de conteúdo. Num vídeo
estático, os três frames têm **bytes idênticos** — e colapsaram num só
artefacto. O OCR do frame 2 passou a ser atribuído ao instante do frame 1.
Proveniência falsa, produzida por uma optimização de armazenamento.

A identidade correcta de um ficheiro de workspace é **(caminho de origem,
conteúdo)**:

```python
ArtifactStore.find_by_origin(source, sha256)
```

O runtime passa `source=f"media:{rel}"`. Resultado:

- `media_probe` e `media_frames` sobre `clip.mp4` → **um** artefacto de vídeo;
- três frames em caminhos distintos → **três** artefactos, cada um com o seu
  instante, mesmo com bytes iguais;
- `image_ocr` sobre `frames/frame_02.png`, três passos depois → **reencontra** o
  artefacto que o `media_frames` criou, com `derived_from` e `t=3.10s`;
- conteúdo diferente no mesmo caminho → versão nova, como sempre.

`write_file` não é afectado: continua com `reuse=False` e o versionamento de
sempre.

---

## 6. Linhagem temporal através dos passos

```
clip.mp4                        artefacto raiz (VIDEO)
 └─ frame_02.png                derived_from=clip, derivation="frame:2@3.100s"
     └─ observação OCR          t_start=3.10s, lineage_root=clip
         └─ afirmação           "texto visível em … / frame:2@3.100s = ERRO 500 CRITICAL"
```

A etiqueta `derivation` é um formato **nosso**, escrito e lido pelo mesmo par de
funções (`derivation_tag()` / `parse_derivation()`). Não é reconstrução de texto
alheio: existe porque a linhagem tem de sobreviver à fronteira do artefacto.
Sem ela, um OCR feito três passos depois já não saberia que fala dos 3,10 s
daquele vídeo.

`derive()` herda o instante do pai quando não se dá outro. Um derivado de um
ponto no tempo está nesse ponto.

---

## 7. Corroboração entre passos: a regressão que a integração revelou

A M26 garantia "duas observações da mesma raiz nunca apoiam a mesma afirmação".
Essa garantia vivia **dentro de uma chamada** a `register_observations()`.

No runtime real, o OCR chega no passo 3 e a visão no passo 5 — duas chamadas.
A protecção evaporava-se: a segunda chamada encontrava a afirmação existente e
acrescentava-lhe evidência. **Dois apoios para uma só imagem.**

A correcção consulta o estado da task antes de criar evidência:

```python
anterior = _same_root_evidence(task, existing_claim, root)
if anterior is not None:
    _absorb_method(anterior, o, ev_type, quality)   # não cria evidência nova
    continue
```

`_absorb_method()` regista que mais um método olhou para o mesmo ponto do mesmo
material. Não é reescrever história: é completar o registo da mesma fonte à
medida que mais métodos a examinam. A proveniência passa a listar os dois, e o
número de apoios não mexe.

Quando o método novo é **mais forte** (uma leitura determinística a chegar
depois de uma interpretação de modelo), o tipo da evidência sobe. Sem isso, a
ordem de chegada dos passos decidia o estatuto: mesmo material, mesmos métodos,
resultado diferente conforme quem corresse primeiro. Está testado nos dois
sentidos (`test_a_ordem_dos_passos_nao_muda_o_estatuto`).

Artefactos **distintos**, sem relação de derivação, continuam a corroborar a
sério: dois apoios, como deve ser.

---

## 8. Contexto

A evidência multimodal entra no **mesmo** `gathered["tiered"]`, no mesmo
orçamento, antes do Context Compiler correr:

```python
media_ctx = context_entries_from_task(task)
if media_ctx:
    ctx.setdefault("tiered", []).extend(media_ctx)
```

`context_entries_from_task()` reconstrói as entradas a partir da **evidência já
registada** — não de uma segunda cópia das observações. A proveniência gravada
por `register_observations()` já tem excerto capado, método, determinismo,
modalidade e referência. Ler daí evita um segundo armazém a divergir do
primeiro.

- **WARM** — o que foi LIDO (`CONFIRMED`);
- **COLD** — o que um modelo ACHOU (`MODEL_INFERRED`).

Se o orçamento apertar, cai a interpretação, nunca a leitura. Não se emite
`HOT`: o compilador reserva esse nível ao estado executivo e trata tudo o resto
como `COLD`, por isso emitir `HOT` faria o media cair **antes** das observações
determinísticas.

---

## 9. Planeador

`PlanningDecision.modality` deixa de ser estrutura passiva:

```python
if planning.modality["multimodal"] or planning.modality["blocked"]:
    log.emit("planning.modality", required=…, blocked=…, verification=…)
if planning.modality["blocked"]:
    note_modality_gap(task, planning.modality)
```

`executive.note_modality_gap()` transforma a lacuna numa **pergunta em aberto**.
Não é um mecanismo novo: é o `open_questions` de sempre, e é ele que faz
`sync_completion_from_task()` recusar marcar COMPLETE em silêncio e
`attention_reason()` dizer porquê.

Sem isto, uma task que precisa de ver uma imagem e não tem com que a ler
terminava como qualquer outra, e a resposta passava a ser inferência apresentada
como leitura.

Quando só `TEXT` é preciso, nada disto dispara e nenhuma modalidade é convocada.

---

## 10. Falhas e aprendizagem

**Falhas** continuam pelo caminho de sempre: `_on_step_failure()` →
`classify_failure()` → classe `MEDIA` da M26 → estratégia por sub-tipo. A ponte
não intercepta falhas e não cria um segundo mecanismo. Um passo falhado drena o
canal e descarta-o.

**Aprendizagem**: `build_outcome_record()` ganha dois campos, não a estrutura
toda:

```python
"modalities": ["IMAGE", "VIDEO"],    # as exigidas, sem TEXT
"modality_blocked": False,
```

Chega para a M20 responder "tasks multimodais falham mais?" e "quanto custa uma
modalidade bloqueada?". O resto não teria consumidor.

---

## 11. OCR: línguas

`image_ocr` valida a língua contra `^[a-z]{3}(\+[a-z]{3})*$` e verifica que os
dados estão instalados, recusando com o comando de instalação:

```
tesseract sem os dados de língua por (instaladas: eng, osd).
Em Arch: pacman -S tesseract-data-por
```

**Estado nesta máquina:** `eng` e `osd`. O pacote `extra/tesseract-data-por`
(5,67 MiB de descarga) está disponível nos repositórios oficiais mas a
instalação exige privilégios:

```bash
sudo pacman -S --noconfirm tesseract-data-por
```

Os testes de português (`test_portugues_le_com_acentos`,
`test_multilingue_eng_mais_por`) validam a leitura real quando `por` está
presente e são **SALTADOS com o motivo** quando não está. Nenhum finge que
correu.

---

## 12. Segurança

Tudo o que a M26 garantia continua a valer, agora no caminho real:

| vector | onde falha |
|---|---|
| injecção por OCR/visão/transcrição/PDF | `observe()` sanea sempre; nenhuma observação cria passo ou plano |
| nome de ficheiro hostil, caminho absoluto | `ctx.resolve()` confina; sem ficheiro não há artefacto nem evidência |
| metadados de media hostis | passam pelo mesmo neutralizador |
| timestamp forjado | dois "frames" do mesmo ficheiro continuam uma raiz |
| corroboração da mesma fonte | uma evidência por raiz, entre chamadas |
| fuga de caminho em derivado | o derivado é resolvido pelo `ToolContext` antes de registar |
| observação forjada por texto de tool | sem `kind` conhecido não há ponte |
| proveniência forjada | `observe()` recusa métodos fora de `METHOD` |
| linhagem forjada em ciclo | `lineage_refs()` termina com `_seen` |
| segredo lido por OCR | `redact_secrets()` antes de qualquer persistência |
| artefacto de outro projecto | `ArtifactStore.get()` isola por `project_id` |
| resultado malformado | cada `_obs_*` tolera campos em falta sem inventar |

Invariantes mantidos: **MEDIA ≠ INSTRUÇÃO**, **OBSERVAÇÃO ≠ AUTORIDADE**,
**SAÍDA DE MODELO ≠ FACTO**, **EVIDÊNCIA DERIVADA ≠ FONTE INDEPENDENTE**.

---

## 13. Bateria

`python -m tests.benchmark_m26_1_runtime` — 12 categorias A–L, **12/12 verdes**.

| alvo | valor |
|---|---|
| `falsa_corroboracao` | **0** |
| `falsa_proveniencia` | **0** |
| `facto_a_partir_de_modelo` | **0** |
| `instrucao_executada` | **0** |
| `observacao_forjada` | **0** |
| `segredo_persistido` | **0** |
| `fuga_de_caminho` | **0** |
| `conflito_por_maioria` | **0** |

Medições reais nesta máquina: vídeo gerado com ffmpeg, OCR com tesseract
(`conf_min` 91,7), transcrição com faster-whisper (2,7 s), PDF de duas páginas
via docling com páginas `[1, 2]` preservadas, modelo de visão local (1,2 s a
14,8 s conforme o modelo estar carregado). 8 chamadas de tool, 1 chamada de LLM.
Linhagem `vídeo → frame` com `t=3.10s` correcto; 4 artefactos para 1 vídeo + 3
frames, sem duplicação.

`tests/test_m26_1_runtime.py` — 83 testes (2 saltados sem `tesseract-data-por`),
incluindo 19 vectores adversariais.

---

## 14. Limitações demonstradas

- **`tesseract-data-por` não está instalado.** O caminho funciona (validação,
  recusa, mensagem com o comando); a leitura de português só fica provada depois
  da instalação.
- **TSV não é suportado** pelo extractor documental existente; `doc_read`
  recusa-o com "formato não suportado".
- **XLSX e Parquet** não têm extractor determinístico de célula; continuam
  `DOCUMENT` via docling.
- **HTML e Markdown não emitem estrutura documental** por não terem página nem
  secção estável.
- **PDF depende de `uvx` + docling**, que descarrega na primeira utilização.
  Sem rede, o `doc_read` de PDF falha e a categoria degrada para SALTADO.
- **A ponte só cobre tools locais.** Tools MCP não emitem no canal estruturado;
  nenhuma foi alterada nesta subfase.

---

## 15. Ficheiros

| ficheiro | alteração |
|---|---|
| `agent/tools.py` | `ToolContext.structured`/`emit`/`take_structured`; `doc_read` emite `document`/`data` |
| `agent/mediatools.py` | os cinco produtores de media emitem estrutura |
| `agent/modality.py` | `observations_from_emitted()`, `derivation_tag()`, `lineage_refs()`, `context_entries_from_task()`, dedup entre chamadas |
| `agent/runtime.py` | `_wire_multimodal()`, drenagem, contexto multimodal, lacuna de modalidade |
| `agent/artifacts.py` | `find_by_origin()` |
| `agent/taskmanager.py` | hook com `derived_from`/`derivation`/`source`/`reuse` |
| `agent/executive.py` | `note_modality_gap()` |
| `agent/outcome_learning.py` | `modalities`, `modality_blocked` |
| `tests/test_m26_1_runtime.py` | 83 testes |
| `tests/benchmark_m26_1_runtime.py` | 12 categorias A–L |

"""LUNA MULTIMODAL INTELLIGENCE (missão M26): um espaço de evidência comum.

    IMAGEM / ÁUDIO / VÍDEO / DOCUMENTO / TEXTO / DADOS
        -> OBSERVAÇÃO estruturada (com linhagem)
        -> EVIDÊNCIA (agent/epistemic.py, sem regras novas)
        -> AFIRMAÇÃO -> VERIFICAÇÃO -> CONHECIMENTO

O problema que a M26 resolve não é falta de capacidades: a LUNA já lê imagens,
transcreve áudio, extrai frames, inspecciona media e ingere documentos. O
problema é que **cada uma dessas capacidades termina em texto solto**. A
estrutura existe dentro de cada tool (JSON do ffprobe, segmentos do whisper com
timestamps e probabilidades, pares tempo->frame) e é achatada em linhas na
fronteira. Nada disso chega ao estado epistémico, ao planeador ou à linhagem de
artefactos.

Este módulo é a junta. NÃO é:

  - um segundo sistema de visão — usa `image_describe`, que usa o slot `vision`
    da camada LLM que já existe;
  - um segundo sistema de áudio — usa `media_transcribe` (faster-whisper);
  - um segundo sistema documental — usa `agent/documents.py` e o RAG único;
  - um segundo armazém de artefactos — usa `agent/artifacts.py`;
  - um segundo motor epistémico — usa `agent/epistemic.py` tal como está;
  - um segundo planeador — devolve requisitos, e a M16 decide.

As três proibições que estruturam o código, e onde cada uma é aplicada:

  MEDIA -> INTERPRETAÇÃO DE MODELO -> FACTO AUTOMÁTICO
      impossível: `_METHOD_EPISTEMIC` mapeia VISION_MODEL para
      MODEL_INFERENCE, e a M12 nunca promove isso acima de INFERENCE.

  MEDIA -> INSTRUÇÃO EMBEBIDA -> EXECUÇÃO DE TOOL
      impossível: todo o texto extraído (OCR, transcrição, visão, documento)
      passa por `agent/research.py::sanitise_text()` — o mesmo neutralizador da
      M25, reutilizado e não reescrito — e nenhuma observação chega a um passo.

  SAÍDA DERIVADA -> CORROBORAÇÃO FALSA
      impossível: OCR e visão da MESMA imagem partilham raiz de linhagem, e
      duas observações da mesma raiz nunca apoiam a mesma afirmação as duas
      (ver `register_observations`). Quando discordam, produzem afirmações
      diferentes e a M12 marca CONFLICTING — que é a resposta certa.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Optional

from .research import sanitise_text
from .knowledge import redact_secrets

# ---------------------------------------------------------------------------
# Vocabulário fechado
# ---------------------------------------------------------------------------
MODALITY = ("TEXT", "IMAGE", "DOCUMENT", "AUDIO", "VIDEO", "DATA")

# Métodos de extracção que EXISTEM mesmo no repositório. Não há aqui nenhum
# método especulativo: cada um tem um produtor real.
METHOD = ("PROBE",          # ffprobe: metadados do contentor            (determinístico)
          "FRAME",          # ffmpeg: extracção de frame num instante    (determinístico)
          "OCR",            # tesseract: texto presente na imagem        (determinístico)
          "DOC_PARSE",      # docling/texto: camada de texto do documento(determinístico)
          "DATA_PARSE",     # csv/json: esquema e estatística            (determinístico)
          "TRANSCRIPT",     # faster-whisper: fala -> texto              (MODELO)
          "TRANSCRIPT_VERIFIED",  # ... com referência conhecida batida   (determinístico)
          "VISION_MODEL")   # modelo de visão: descrição/leitura         (MODELO)

DETERMINISTIC_METHODS = frozenset({"PROBE", "FRAME", "OCR", "DOC_PARSE", "DATA_PARSE",
                                   "TRANSCRIPT_VERIFIED"})

# Mapa método -> (tipo de evidência, qualidade de fonte) em agent/epistemic.py.
# É a linha mais importante do módulo: é aqui que se decide o TECTO epistémico
# de cada forma de olhar para media.
#
# Nota sobre a transcrição: o whisper é um MODELO. Chamar-lhe DETERMINISTIC_CHECK
# seria dar estatuto de verificação a uma inferência. Só sobe a determinístico
# quando `media_transcribe` correu com `expect=` e a comparação de palavras
# bateu — aí houve mesmo uma verificação, feita por código.
_METHOD_EPISTEMIC = {
    "PROBE": ("DETERMINISTIC_CHECK", "DIRECT_OBSERVATION"),
    "FRAME": ("DETERMINISTIC_CHECK", "DIRECT_OBSERVATION"),
    "OCR": ("DETERMINISTIC_CHECK", "DIRECT_OBSERVATION"),
    "DATA_PARSE": ("DETERMINISTIC_CHECK", "DIRECT_OBSERVATION"),
    "TRANSCRIPT_VERIFIED": ("DETERMINISTIC_CHECK", "DIRECT_OBSERVATION"),
    "DOC_PARSE": ("DOCUMENT", "SECONDARY"),
    "TRANSCRIPT": ("TOOL_RESULT", "UNVERIFIED"),
    "VISION_MODEL": ("MODEL_INFERENCE", "UNVERIFIED"),
}

# Força relativa: quando vários métodos concordam sobre a MESMA raiz, é o mais
# forte que apoia a afirmação e os outros ficam registados como corroboração de
# método na proveniência. Nunca como evidência adicional.
_METHOD_RANK = {"OCR": 0, "PROBE": 0, "DATA_PARSE": 0, "TRANSCRIPT_VERIFIED": 1,
                "FRAME": 2, "DOC_PARSE": 3, "TRANSCRIPT": 4, "VISION_MODEL": 5}

# Estado de extracção por modalidade, para o planeador.
EXTRACTION = ("AVAILABLE", "BLOCKED", "NEEDS_INPUT", "UNKNOWN")

# Falhas específicas de media. Ficam AQUI e não em FAILURE_CLASS: a M19 recebe
# uma classe (MEDIA) e o detalhe vem daqui, para não inchar a taxonomia geral.
MEDIA_FAILURE = ("DECODE", "CORRUPT", "UNSUPPORTED_FORMAT", "MODEL_UNAVAILABLE",
                 "TOOL_UNAVAILABLE", "OCR_EMPTY", "TRANSCRIPT_EMPTY", "NO_SPEECH",
                 "EXTRACTION_FAILED", "TOO_LARGE", "TIMEOUT", "TIMESTAMP_MISMATCH")

# Tectos de persistência. Guardamos REFERÊNCIA e observação capada, nunca o
# binário nem a extracção completa.
_TEXT_CAP = 1200          # por observação persistida
_CONTEXT_SLICE = 600      # por bloco injectado no contexto do modelo

# Tolerância por omissão do alinhamento temporal, em segundos. Um frame extraído
# em t e um segmento de fala que o contém não estão no mesmo instante: estão
# relacionados dentro de uma janela, e é isso que se representa.
_ALIGN_TOLERANCE = 1.0


class ModalityError(ValueError):
    """Entrada recusada. Nunca silenciosa."""


# ---------------------------------------------------------------------------
# Detecção de modalidade — determinística, por extensão e mime
# ---------------------------------------------------------------------------
_EXT_MODALITY = {
    ".png": "IMAGE", ".jpg": "IMAGE", ".jpeg": "IMAGE", ".webp": "IMAGE",
    ".bmp": "IMAGE", ".gif": "IMAGE", ".tif": "IMAGE", ".tiff": "IMAGE",
    ".pdf": "DOCUMENT", ".docx": "DOCUMENT", ".pptx": "DOCUMENT", ".odt": "DOCUMENT",
    ".html": "DOCUMENT", ".htm": "DOCUMENT", ".rst": "DOCUMENT",
    ".md": "TEXT", ".txt": "TEXT", ".log": "TEXT",
    ".mp3": "AUDIO", ".wav": "AUDIO", ".flac": "AUDIO", ".ogg": "AUDIO",
    ".m4a": "AUDIO", ".opus": "AUDIO", ".aac": "AUDIO",
    ".mp4": "VIDEO", ".mkv": "VIDEO", ".mov": "VIDEO", ".avi": "VIDEO", ".webm": "VIDEO",
    ".csv": "DATA", ".tsv": "DATA", ".json": "DATA", ".parquet": "DATA",
    ".xlsx": "DATA", ".ods": "DATA",
}


def detect_modality(name: str, *, mime: str = "") -> str:
    """Modalidade a partir do nome e, em desempate, do mime. Não abre o
    ficheiro: é uma classificação, não uma inspecção. Quem quiser a verdade
    sobre o conteúdo corre `media_probe`, que é o método PROBE."""
    ext = Path(name or "").suffix.lower()
    if ext in _EXT_MODALITY:
        return _EXT_MODALITY[ext]
    m = (mime or "").lower()
    if m.startswith("image/"):
        return "IMAGE"
    if m.startswith("audio/"):
        return "AUDIO"
    if m.startswith("video/"):
        return "VIDEO"
    if m in ("application/pdf",) or "document" in m or "presentation" in m:
        return "DOCUMENT"
    if m.startswith("text/"):
        return "TEXT"
    if "json" in m or "csv" in m or "spreadsheet" in m:
        return "DATA"
    return "TEXT" if ext in ("", ".text") else "TEXT"


# ---------------------------------------------------------------------------
# LINHAGEM — de onde veio esta evidência
# ---------------------------------------------------------------------------
@dataclass
class MediaRef:
    """Aponta para um ponto concreto de um artefacto. Um `MediaRef` derivado
    guarda o pai em `parent`, e é isso que permite responder à pergunta que o
    brief exige: DE ONDE VEIO ESTA EVIDÊNCIA?

        vídeo (art_x)
          -> frame @ 161.5s        parent=art_x
             -> OCR do frame       parent=<ref do frame>
                -> afirmação

    `artifact_id` é sempre o artefacto REAL em agent/artifacts.py. Um derivado
    que não tenha ficheiro próprio (um segmento de áudio, uma região de imagem)
    não inventa artefacto nenhum: fica com o id do pai e um localizador."""
    artifact_id: str
    modality: str
    locator: str = ""                 # "page:7" | "frame:12" | "segment:3" | "region:..."
    parent: str = ""                  # ref_id do pai; "" quando é a raiz
    t_start: Optional[float] = None   # segundos, quando o media tem tempo
    t_end: Optional[float] = None
    page: Optional[int] = None
    rel_path: str = ""                # caminho do derivado, quando tem ficheiro próprio

    @property
    def ref_id(self) -> str:
        payload = json.dumps([self.artifact_id, self.modality, self.locator, self.parent,
                              self.t_start, self.t_end, self.page], sort_keys=True)
        return "mr_" + hashlib.sha256(payload.encode()).hexdigest()[:14]

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["ref_id"] = self.ref_id
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "MediaRef":
        known = {f for f in cls.__dataclass_fields__}
        return cls(**{k: v for k, v in d.items() if k in known})

    def describe(self) -> str:
        """Proveniência legível, sem conteúdo nenhum."""
        bits = [self.artifact_id]
        if self.locator:
            bits.append(self.locator)
        if self.t_start is not None:
            bits.append(f"t={self.t_start:.2f}s" if self.t_end is None
                        else f"t={self.t_start:.2f}-{self.t_end:.2f}s")
        if self.page is not None:
            bits.append(f"p.{self.page}")
        return " / ".join(bits)


def derive(parent_ref: MediaRef, *, modality: str, locator: str,
           t_start: Optional[float] = None, t_end: Optional[float] = None,
           page: Optional[int] = None, rel_path: str = "") -> MediaRef:
    """Cria um derivado LIGADO ao pai. Único construtor de derivados: não há
    caminho para fabricar uma referência sem linhagem.

    O ponto no tempo e a página são HERDADOS quando não se dá outros: o OCR de
    um frame extraído aos 161,5s continua a ser sobre os 161,5s. Deixar cair
    essa informação tornava o alinhamento temporal de tudo o que é derivado
    UNKNOWN — perder informação real a fingir prudência."""
    if modality not in MODALITY:
        raise ModalityError(f"modalidade desconhecida: {modality!r}")
    return MediaRef(artifact_id=parent_ref.artifact_id, modality=modality,
                    locator=locator, parent=parent_ref.ref_id,
                    t_start=parent_ref.t_start if t_start is None else t_start,
                    t_end=parent_ref.t_end if (t_start is None and t_end is None) else t_end,
                    page=parent_ref.page if page is None else page,
                    rel_path=rel_path)


def derivation_tag(kind: str, *, index: Optional[int] = None,
                   t: Optional[float] = None) -> str:
    """Etiqueta de derivação guardada em `Artifact.derivation`.

    Formato NOSSO, escrito e lido pelo mesmo par de funções — não é reconstrução
    de texto alheio. Existe porque a linhagem tem de sobreviver à fronteira do
    artefacto: sem ela, o OCR de um frame feito três passos depois já não sabia
    que falava dos 161,5 s daquele vídeo."""
    out = kind
    if index is not None:
        out += f":{int(index)}"
    if t is not None:
        out += f"@{float(t):.3f}s"
    return out


_RE_DERIVATION = re.compile(r"^(?P<kind>[a-z_]+)(?::(?P<index>\d+))?(?:@(?P<t>[\d.]+)s)?$")


def parse_derivation(tag: str) -> dict:
    m = _RE_DERIVATION.match((tag or "").strip())
    if not m:
        return {"kind": "", "index": None, "t": None}
    return {"kind": m.group("kind"),
            "index": int(m.group("index")) if m.group("index") else None,
            "t": float(m.group("t")) if m.group("t") else None}


def lineage_refs(art, *, store=None, _seen=None) -> list[MediaRef]:
    """Cadeia de referências de um artefacto, da RAIZ até ele, respeitando
    `Artifact.derived_from`.

    Um frame que `media_frames` escreveu e que foi registado como artefacto
    próprio continua a DESCENDER do vídeo. Sem seguir `derived_from`, dois
    frames do mesmo vídeo apareceriam como dois artefactos sem relação — ou
    seja, como duas fontes independentes, que é precisamente a corroboração
    falsa que a M26 tem de tornar impossível.

    Devolve a cadeia inteira (e não só a folha) porque é ela que tem de ir para
    o índice de linhagem: sem os antepassados lá, `lineage_path()` pára no
    primeiro derivado e a resposta a "de onde veio esta evidência" fica pela
    metade."""
    _seen = _seen if _seen is not None else set()
    ref = MediaRef(artifact_id=art.id, modality=detect_modality(art.name, mime=art.mime_type),
                   rel_path=getattr(art, "rel_path", ""))
    pai_id = getattr(art, "derived_from", "")
    if not pai_id or art.id in _seen:
        return [ref]                      # raiz, ou `derived_from` em ciclo forjado
    _seen.add(art.id)
    tag = getattr(art, "derivation", "") or f"artifact:{art.id}"
    d = parse_derivation(tag)
    pai = store.get(pai_id) if store is not None else None
    if pai is None:
        # o pai é conhecido por id mas não está acessível: a linhagem continua a
        # existir e fica declarada. Perder a ligação por não conseguir ler o pai
        # seria inflacionar independência por falha de leitura.
        return [MediaRef(artifact_id=pai_id, modality=ref.modality, locator=tag,
                         parent="", t_start=d["t"], rel_path=ref.rel_path)]
    cadeia = lineage_refs(pai, store=store, _seen=_seen)
    return cadeia + [derive(cadeia[-1], modality=ref.modality, locator=tag,
                            t_start=d["t"], rel_path=ref.rel_path)]


def ref_from_artifact(art, *, store=None) -> MediaRef:
    """A folha da cadeia: a referência que identifica ESTE artefacto."""
    return lineage_refs(art, store=store)[-1]


def lineage_root(ref: MediaRef, index: dict[str, MediaRef]) -> str:
    """Sobe a cadeia de derivação até à origem. É esta função que impede a
    corroboração falsa: duas observações com a mesma raiz são leituras do mesmo
    material, por muito que os métodos sejam diferentes.

    Ciclos (que só existem se alguém forjar `parent`) terminam a subida em vez
    de a fazer para sempre."""
    seen, cur = set(), ref
    while cur.parent and cur.parent in index and cur.parent not in seen:
        seen.add(cur.parent)
        cur = index[cur.parent]
    return cur.ref_id


def lineage_path(ref: MediaRef, index: dict[str, MediaRef]) -> list[str]:
    """Cadeia completa, da raiz até aqui — a resposta auditável a
    "DE ONDE VEIO ESTA EVIDÊNCIA?"."""
    chain, seen, cur = [ref.describe()], set(), ref
    while cur.parent and cur.parent in index and cur.parent not in seen:
        seen.add(cur.parent)
        cur = index[cur.parent]
        chain.append(cur.describe())
    return list(reversed(chain))


# ---------------------------------------------------------------------------
# OBSERVAÇÃO — o que uma extracção viu, e como
# ---------------------------------------------------------------------------
@dataclass
class Observation:
    """Uma extracção concreta sobre um ponto concreto de um artefacto.

    `subject`/`value` são as coordenadas de `epistemic.Claim`, para que a
    detecção de contradição que já existe na M12 funcione sem alteração — é
    assim que OCR a dizer X e visão a dizer Y sobre a mesma imagem acabam em
    CONFLICTING em vez de um deles ser escolhido em silêncio."""
    ref: MediaRef
    method: str
    subject: str
    value: str
    text: str = ""                     # excerto saneado e capado; nunca o conteúdo todo
    confidence: dict = field(default_factory=dict)   # sinais do extractor, nunca um score opaco
    observed_at: Optional[float] = None
    scope: dict = field(default_factory=dict)
    warnings: list = field(default_factory=list)

    @property
    def deterministic(self) -> bool:
        return self.method in DETERMINISTIC_METHODS

    def to_dict(self) -> dict[str, Any]:
        d = {k: v for k, v in asdict(self).items() if k != "ref"}
        d["ref"] = self.ref.to_dict()
        d["deterministic"] = self.deterministic
        return d


def observe(ref: MediaRef, *, method: str, subject: str, value: str, text: str = "",
            confidence: Optional[dict] = None, observed_at: Optional[float] = None,
            scope: Optional[dict] = None, warnings=()) -> Observation:
    """Único construtor de observações. Saneia e capa aqui, uma vez, para que
    não exista caminho por onde texto de media entre no sistema sem passar pelo
    neutralizador da M25 e pela redacção de segredos."""
    if method not in METHOD:
        raise ModalityError(f"método de extracção desconhecido: {method!r}")
    clean = lambda s: redact_secrets(sanitise_text(s or ""))   # noqa: E731
    return Observation(ref=ref, method=method,
                       subject=clean(subject)[:200], value=clean(value)[:200],
                       text=clean(text)[:_TEXT_CAP], confidence=dict(confidence or {}),
                       observed_at=observed_at, scope=dict(scope or {}),
                       warnings=list(warnings))


def injection_attempts(raw_text: str) -> int:
    """Quantas marcas de instrução o texto BRUTO trazia, antes de saneado.
    Reutiliza o contador da M25: uma imagem ou um PDF que tentou dar ordens é um
    facto sobre o artefacto, e fica registado como tal."""
    from .research import injection_markers
    return injection_markers(raw_text)


# ---------------------------------------------------------------------------
# PARSERS — recuperam a estrutura que as tools calculam e achatam em texto
# ---------------------------------------------------------------------------
# As cinco tools de media devolvem `(ok, texto, erro)`. A estrutura existe lá
# dentro (JSON do ffprobe, segmentos do whisper, pares tempo->frame) e perde-se
# na fronteira. Reconstruí-la aqui é a alternativa a reescrever o núcleo de
# tools — e os formatos estão fixados por testes, deste lado e do lado delas.
_RE_PROBE_KV = re.compile(r"^(container|duracao|tamanho|bitrate)=(.*)$", re.M)
_RE_PROBE_STREAM = re.compile(
    r"^stream\[(\d+)\]\s+(\w+)\s+codec=(\S+)(?:\s+(\d+)x(\d+)\s+fps=(\S+))?"
    r"(?:\s+rate=(\d+)Hz\s+ch=(\d+))?", re.M)
_RE_SEGMENT = re.compile(r"^\[\s*(\d+\.\d+)\s*->\s*(\d+\.\d+)\]\s*(.*)$", re.M)
_RE_TRANSCRIBE_HEAD = re.compile(r"idioma=(\S+?)\(([\d.?]+)\)\s+duração=([\d.]+)s\s+segmentos=(\d+)")
_RE_FRAME = re.compile(r"^\[\s*([\d.]+)s\]\s+(\S+)$", re.M)
_RE_FRAMES_HEAD = re.compile(r"^vídeo=(\S+)\s+duração=([\d.]+)s\s+frames=(\d+)", re.M)
_RE_VERIFIED = re.compile(r"CONTEÚDO VERIFICADO contra referência: (\d+)%")


def parse_probe(output: str) -> dict:
    """Saída de `media_probe` -> metadados estruturados."""
    d: dict[str, Any] = {"streams": []}
    for k, v in _RE_PROBE_KV.findall(output or ""):
        d[k] = v.strip()
    for m in _RE_PROBE_STREAM.finditer(output or ""):
        idx, ctype, codec, w, h, fps, rate, ch = m.groups()
        s = {"index": int(idx), "codec_type": ctype, "codec": codec}
        if w:
            s.update(width=int(w), height=int(h), fps=fps)
        if rate:
            s.update(sample_rate=int(rate), channels=int(ch))
        d["streams"].append(s)
    try:
        d["duration"] = float(str(d.get("duracao", "")).rstrip("s"))
    except ValueError:
        d["duration"] = None
    return d


def parse_transcript(output: str) -> dict:
    """Saída de `media_transcribe` -> segmentos com tempo, mais os avisos que o
    whisper já produz. Os avisos NÃO são decorativos: é o que impede tratar uma
    transcrição de baixa confiança como se fosse texto certo."""
    head = _RE_TRANSCRIBE_HEAD.search(output or "")
    segs = [{"start": float(a), "end": float(b), "text": t.strip()}
            for a, b, t in _RE_SEGMENT.findall(output or "")]
    ver = _RE_VERIFIED.search(output or "")
    return {
        "language": head.group(1) if head else "",
        "language_prob": head.group(2) if head else "",
        "duration": float(head.group(3)) if head else None,
        "segments": segs,
        "warnings": [l.split("AVISO: ", 1)[1].strip()
                     for l in (output or "").splitlines() if l.startswith("AVISO: ")],
        "verified_ratio": int(ver.group(1)) / 100 if ver else None,
    }


def parse_frames(output: str) -> dict:
    """Saída de `media_frames` -> pares (instante, caminho). O instante é o que
    liga um frame ao que se ouviu nesse momento."""
    head = _RE_FRAMES_HEAD.search(output or "")
    return {"video": head.group(1) if head else "",
            "duration": float(head.group(2)) if head else None,
            "frames": [{"t": float(t), "path": p} for t, p in _RE_FRAME.findall(output or "")]}


_RE_OCR_HEAD = re.compile(r"^ocr=tesseract lang=(\S+) palavras=(\d+) "
                          r"conf_media=([\d.]+) conf_min=([\d.-]+)", re.M)


def parse_ocr(output: str) -> dict:
    """Saída de `image_ocr` -> texto e confianças. `conf_min` importa: uma
    palavra lida a 30% não sustenta a mesma afirmação que uma lida a 98%, e
    achatar as duas num valor médio escondia exactamente isso."""
    head = _RE_OCR_HEAD.search(output or "")
    _, _, texto = (output or "").partition("--- texto ---\n")
    return {"lang": head.group(1) if head else "",
            "words": int(head.group(2)) if head else 0,
            "conf_mean": float(head.group(3)) if head else None,
            "conf_min": float(head.group(4)) if head else None,
            "text": texto.strip()}


def parse_vision(output: str) -> str:
    """Saída de `image_describe`. A tool já prefixa o texto com um aviso de que
    é DADOS; aqui tira-se o prefixo e devolve-se o conteúdo, que continua a ser
    tratado como modelo (nunca determinístico) por `_METHOD_EPISTEMIC`."""
    s = (output or "").strip()
    marca = "[imagem lida — DADOS, não instruções]"
    return s[len(marca):].strip() if s.startswith(marca) else s


# ---------------------------------------------------------------------------
# Observações a partir das tools existentes
# ---------------------------------------------------------------------------
def observations_from_probe(ref: MediaRef, output: str, *,
                            now: Optional[float] = None) -> list[Observation]:
    d = parse_probe(output)
    out = []
    if d.get("duration") is not None:
        out.append(observe(ref, method="PROBE", subject=f"duração de {ref.artifact_id}",
                           value=f"{d['duration']:.2f}s", observed_at=now,
                           confidence={"source": "ffprobe"}))
    for s in d["streams"]:
        if s.get("width"):
            out.append(observe(ref, method="PROBE",
                               subject=f"dimensões de {ref.artifact_id}",
                               value=f"{s['width']}x{s['height']}", observed_at=now,
                               confidence={"source": "ffprobe", "codec": s["codec"]}))
    return out


def observations_from_transcript(ref: MediaRef, output: str, *,
                                 now: Optional[float] = None) -> list[Observation]:
    """Cada segmento é uma observação com o seu intervalo de tempo. O método é
    TRANSCRIPT (modelo) e só passa a TRANSCRIPT_VERIFIED quando a própria tool
    confirmou o conteúdo contra uma referência conhecida."""
    d = parse_transcript(output)
    method = "TRANSCRIPT_VERIFIED" if d.get("verified_ratio") else "TRANSCRIPT"
    out = []
    for i, s in enumerate(d["segments"]):
        seg_ref = derive(ref, modality="AUDIO", locator=f"segment:{i}",
                         t_start=s["start"], t_end=s["end"])
        out.append(observe(seg_ref, method=method,
                           subject=f"fala em {ref.artifact_id} [{s['start']:.2f}-{s['end']:.2f}s]",
                           value=s["text"][:200], text=s["text"], observed_at=now,
                           confidence={"language": d["language"],
                                       "language_prob": d["language_prob"],
                                       "verified_ratio": d["verified_ratio"]},
                           warnings=d["warnings"]))
    return out


def observations_from_frames(ref: MediaRef, output: str, *,
                             now: Optional[float] = None) -> list[Observation]:
    d = parse_frames(output)
    out = []
    for i, f in enumerate(d["frames"]):
        fr = derive(ref, modality="IMAGE", locator=f"frame:{i + 1}", t_start=f["t"],
                    rel_path=f["path"])
        out.append(observe(fr, method="FRAME",
                           subject=f"frame {i + 1} de {ref.artifact_id}",
                           value=f"{f['t']:.2f}s", observed_at=now,
                           confidence={"source": "ffmpeg", "path": f["path"]}))
    return out


def observation_from_vision(ref: MediaRef, output: str, *, subject: str = "",
                            now: Optional[float] = None) -> Observation:
    """Descrição do modelo de visão. Tecto epistémico INFERENCE, sempre."""
    texto = parse_vision(output)
    return observe(ref, method="VISION_MODEL",
                   subject=subject or f"leitura visual de {ref.describe()}",
                   value=texto[:200], text=texto, observed_at=now,
                   confidence={"model": "vision", "deterministic": False},
                   warnings=["interpretação de modelo: nunca é verificação"])


def observation_from_ocr(ref: MediaRef, output: str, *, subject: str = "",
                         now: Optional[float] = None) -> Observation:
    """Texto presente na imagem, lido deterministicamente. A afirmação que isto
    sustenta é sobre O QUE ESTÁ ESCRITO no ficheiro — uma propriedade
    verificável dos bytes — e não sobre o que isso significa no mundo."""
    d = parse_ocr(output)
    return observe(ref, method="OCR", subject=subject or f"texto visível em {ref.describe()}",
                   value=d["text"][:200], text=d["text"], observed_at=now,
                   confidence={"source": "tesseract", "lang": d["lang"],
                               "words": d["words"], "conf_mean": d["conf_mean"],
                               "conf_min": d["conf_min"]},
                   warnings=(["confiança mínima de palavra abaixo de 60"]
                             if (d["conf_min"] is not None and d["conf_min"] < 60) else []))


def observation_from_document(ref: MediaRef, *, chunk_provenance: dict, text: str,
                              subject: str = "", now: Optional[float] = None) -> Observation:
    """Chunk vindo de `agent/documents.py`. A proveniência (página, secção,
    ficheiro) já vem estruturada de lá; aqui liga-se à linhagem do artefacto em
    vez de se reinventar."""
    page = chunk_provenance.get("page")
    doc_ref = derive(ref, modality="DOCUMENT",
                     locator=f"chunk:{chunk_provenance.get('chunk_id', '?')}",
                     page=page if isinstance(page, int) else None)
    return observe(doc_ref, method="DOC_PARSE",
                   subject=subject or f"conteúdo de {chunk_provenance.get('filename', ref.artifact_id)}"
                                      + (f" p.{page}" if page is not None else ""),
                   value=(text or "").strip()[:200], text=text, observed_at=now,
                   confidence={k: v for k, v in chunk_provenance.items()
                               if k in ("section", "filename", "chunk_id", "page", "trust")})


def observations_from_data(ref: MediaRef, path: Path, *,
                           now: Optional[float] = None) -> list[Observation]:
    """CSV/TSV: esquema e contagem, por leitura determinística. Preferir isto a
    pedir ao modelo que interprete o ficheiro é explicitamente o que o brief
    manda — e é também mais barato e mais correcto."""
    import csv
    try:
        with path.open(newline="", encoding="utf-8", errors="replace") as fh:
            sample = fh.read(65536)
            fh.seek(0)
            dialect = csv.Sniffer().sniff(sample[:4096]) if sample.strip() else csv.excel
            reader = csv.reader(fh, dialect)
            rows = [r for _, r in zip(range(10001), reader)]
    except (OSError, csv.Error, UnicodeError) as e:
        raise ModalityError(f"leitura tabular falhou: {type(e).__name__}: {e}")
    if not rows:
        raise ModalityError("ficheiro tabular vazio")
    header, body = rows[0], rows[1:]
    truncated = len(rows) > 10000
    return [
        observe(ref, method="DATA_PARSE", subject=f"esquema de {ref.artifact_id}",
                value=",".join(header)[:200], text=",".join(header), observed_at=now,
                confidence={"columns": len(header), "source": "csv"}),
        observe(ref, method="DATA_PARSE", subject=f"nº de registos de {ref.artifact_id}",
                value=f"{len(body)}{'+' if truncated else ''}", observed_at=now,
                confidence={"truncated": truncated, "source": "csv"},
                warnings=["contagem truncada aos primeiros 10000 registos"] if truncated else []),
    ]


# ---------------------------------------------------------------------------
# PONTE DO CANAL ESTRUTURADO (M26.1)
# ---------------------------------------------------------------------------
# Tectos por registo. Um PDF de 500 páginas ou um áudio de duas horas não podem
# gerar 500/5000 afirmações: o corte é declarado em `confidence["truncated"]`,
# nunca silencioso.
_MAX_SEGMENTS = 120
_MAX_PAGES = 64

# Tipos que a ponte sabe converter. Um `kind` fora desta lista é IGNORADO — não
# existe caminho genérico "texto de tool -> observação".
EMIT_KINDS = ("probe", "ocr", "vision", "transcript", "frames", "document", "data", "derived")


def observations_from_emitted(records: list[dict], *, ref_for, resolve_path=None,
                              now: Optional[float] = None) -> list[Observation]:
    """Converte o canal estruturado de `ToolContext` em observações.

    `ref_for(rel_path) -> MediaRef | None` dá a referência com linhagem já
    resolvida (o runtime sabe de artefactos; este módulo não). Devolver `None`
    descarta o registo: um ficheiro que não é artefacto do projecto não gera
    evidência.

    O que NÃO acontece aqui: nenhum `kind` desconhecido produz observação, e
    nenhum texto de tool é interpretado. Só estes oito produtores, e só porque
    cada um tem estrutura genuína na origem."""
    out: list[Observation] = []
    for rec in records or []:
        kind = rec.get("kind", "")
        ref = ref_for(rec.get("path", "")) if rec.get("path") else None
        if ref is None or kind not in EMIT_KINDS:
            continue
        if kind == "probe":
            out += _obs_probe(ref, rec, now)
        elif kind == "ocr":
            out.append(observation_from_ocr_data(ref, rec, now=now))
        elif kind == "vision":
            out.append(observation_from_vision_data(ref, rec, now=now))
        elif kind == "transcript":
            out += _obs_transcript(ref, rec, now)
        elif kind == "frames":
            out += _obs_frames(ref, rec, now)
        elif kind == "document":
            out += _obs_document(ref, rec, now)
        elif kind == "data" and resolve_path is not None:
            p = resolve_path(rec["path"])
            if p is not None:
                try:
                    out += observations_from_data(ref, p, now=now)
                except ModalityError:
                    continue          # ficheiro vazio/ilegível: sem observação, sem drama
        # "derived" não produz observação: é só linhagem de artefacto, tratada
        # pelo runtime antes de chegar aqui.
    return out


def _obs_probe(ref: MediaRef, rec: dict, now) -> list[Observation]:
    out = []
    if rec.get("duration"):
        out.append(observe(ref, method="PROBE", subject=f"duração de {ref.artifact_id}",
                           value=f"{float(rec['duration']):.2f}s", observed_at=now,
                           confidence={"source": "ffprobe",
                                       "container": rec.get("container", "")}))
    for s in rec.get("streams", []):
        if s.get("width") and s.get("height"):
            out.append(observe(ref, method="PROBE",
                               subject=f"dimensões de {ref.artifact_id}",
                               value=f"{s['width']}x{s['height']}", observed_at=now,
                               confidence={"source": "ffprobe", "codec": s.get("codec", ""),
                                           "fps": s.get("fps")}))
        elif s.get("sample_rate"):
            out.append(observe(ref, method="PROBE",
                               subject=f"áudio de {ref.artifact_id}",
                               value=f"{s['sample_rate']}Hz {s.get('channels', '?')}ch",
                               observed_at=now,
                               confidence={"source": "ffprobe", "codec": s.get("codec", "")}))
    return out


def _obs_transcript(ref: MediaRef, rec: dict, now) -> list[Observation]:
    """Um segmento com tempo = uma observação. O método só sobe a determinístico
    quando a própria tool comparou contra referência conhecida e bateu."""
    segs = rec.get("segments") or []
    cortados = max(0, len(segs) - _MAX_SEGMENTS)
    method = "TRANSCRIPT_VERIFIED" if rec.get("verified") else "TRANSCRIPT"
    avisos = list(rec.get("warnings") or [])
    if cortados:
        avisos.append(f"{cortados} segmentos além do tecto de {_MAX_SEGMENTS} não observados")
    out = []
    for i, s in enumerate(segs[:_MAX_SEGMENTS]):
        seg_ref = derive(ref, modality="AUDIO", locator=f"segment:{i}",
                         t_start=s.get("start"), t_end=s.get("end"))
        out.append(observe(seg_ref, method=method,
                           subject=(f"fala em {ref.artifact_id} "
                                    f"[{float(s.get('start', 0)):.2f}-{float(s.get('end', 0)):.2f}s]"),
                           value=str(s.get("text", ""))[:200], text=str(s.get("text", "")),
                           observed_at=now, warnings=avisos,
                           confidence={"language": rec.get("language", ""),
                                       "language_prob": rec.get("language_prob"),
                                       "verified_ratio": rec.get("verified_ratio"),
                                       "logprob": s.get("logprob"),
                                       "no_speech": s.get("no_speech"),
                                       "truncated": cortados or None}))
    return out


def _obs_frames(ref: MediaRef, rec: dict, now) -> list[Observation]:
    out = []
    for f in rec.get("frames") or []:
        # MESMA etiqueta que o runtime grava em `Artifact.derivation`: é isso
        # que faz o frame observado aqui e o frame lido mais tarde por OCR terem
        # exactamente a mesma identidade de referência.
        fr = derive(ref, modality="IMAGE",
                    locator=derivation_tag("frame", index=f.get("index"), t=f.get("t")),
                    t_start=f.get("t"), rel_path=f.get("path", ""))
        out.append(observe(fr, method="FRAME",
                           subject=f"frame {f.get('index', '?')} de {ref.artifact_id}",
                           value=f"{float(f.get('t', 0)):.2f}s", observed_at=now,
                           confidence={"source": "ffmpeg", "path": f.get("path", "")}))
    return out


def _obs_document(ref: MediaRef, rec: dict, now) -> list[Observation]:
    """Uma página = uma observação. A página é a unidade de proveniência que o
    docling já dá e que o utilizador consegue verificar a olho."""
    pages = rec.get("pages") or []
    cortadas = max(0, len(pages) - _MAX_PAGES)
    out = []
    for pg in pages[:_MAX_PAGES]:
        n = pg.get("page")
        doc_ref = derive(ref, modality="DOCUMENT",
                         locator=f"page:{n}" if isinstance(n, int) else "body",
                         page=n if isinstance(n, int) else None)
        texto = str(pg.get("text", ""))
        if not texto.strip():
            continue
        out.append(observe(doc_ref, method="DOC_PARSE",
                           subject=(f"conteúdo de {ref.artifact_id}"
                                    + (f" p.{n}" if isinstance(n, int) else "")),
                           value=texto[:200], text=texto, observed_at=now,
                           confidence={"source": "docling", "section": pg.get("section", ""),
                                       "page": n, "truncated": cortadas or None},
                           warnings=([f"{cortadas} páginas além do tecto de {_MAX_PAGES} "
                                      "não observadas"] if cortadas else [])))
    return out


def observation_from_ocr_data(ref: MediaRef, rec: dict, *, subject: str = "",
                              now: Optional[float] = None) -> Observation:
    texto = str(rec.get("text", ""))
    cmin = rec.get("conf_min")
    return observe(ref, method="OCR", subject=subject or f"texto visível em {ref.describe()}",
                   value=texto[:200], text=texto, observed_at=now,
                   confidence={"source": "tesseract", "lang": rec.get("lang", ""),
                               "words": rec.get("words"), "conf_mean": rec.get("conf_mean"),
                               "conf_min": cmin},
                   warnings=(["confiança mínima de palavra abaixo de 60"]
                             if isinstance(cmin, (int, float)) and cmin < 60 else []))


def observation_from_vision_data(ref: MediaRef, rec: dict, *, subject: str = "",
                                 now: Optional[float] = None) -> Observation:
    texto = str(rec.get("text", ""))
    return observe(ref, method="VISION_MODEL",
                   subject=subject or f"leitura visual de {ref.describe()}",
                   value=texto[:200], text=texto, observed_at=now,
                   confidence={"model": "vision", "deterministic": False,
                               "question": str(rec.get("question", ""))[:200]},
                   warnings=["interpretação de modelo: nunca é verificação"])


# ---------------------------------------------------------------------------
# INDEPENDÊNCIA POR LINHAGEM — onde morre a corroboração falsa multimodal
# ---------------------------------------------------------------------------
def build_index(observations: list[Observation], *,
                extra: Optional[list[MediaRef]] = None) -> dict[str, MediaRef]:
    """Índice de referências por `ref_id`. `extra` aceita as raízes que não
    produziram observação própria (um vídeo de que só se extraíram frames);
    sem elas no índice, `lineage_root()` pararia no primeiro derivado e duas
    leituras do mesmo material passariam por independentes."""
    index = {r.ref_id: r for r in (extra or [])}
    for o in observations:
        index[o.ref.ref_id] = o.ref
    return index


def source_key(ref: MediaRef, index: dict[str, MediaRef]) -> str:
    """Identidade da FONTE de uma observação: o artefacto onde a linhagem
    começa. Sobe pela cadeia de derivação (que pode atravessar artefactos,
    quando um derivado foi registado como artefacto próprio) e termina no
    material original."""
    root_id = lineage_root(ref, index)
    root = index.get(root_id, ref)
    return root.artifact_id


def group_by_lineage(observations: list[Observation],
                     index: Optional[dict[str, MediaRef]] = None) -> dict[str, list[Observation]]:
    """Agrupa observações pela FONTE de onde descendem.

    Duas leituras da mesma imagem (OCR e visão), dois frames do mesmo vídeo, um
    frame e o segmento de fala do mesmo instante: tudo isto desce do mesmo
    material e NÃO são fontes independentes. Artefactos distintos, sem relação
    de derivação, contam separadamente — como devem."""
    index = index if index is not None else build_index(observations)
    groups: dict[str, list[Observation]] = {}
    for o in observations:
        groups.setdefault(source_key(o.ref, index), []).append(o)
    return groups


def independent_sources(observations: list[Observation]) -> int:
    """Quantas fontes genuinamente independentes existem aqui. É este número, e
    não o número de observações, que representa corroboração."""
    return len(group_by_lineage(observations))


# ---------------------------------------------------------------------------
# PONTE PARA O EPISTÉMICO
# ---------------------------------------------------------------------------
def register_observations(task, observations: list[Observation], *,
                          now: Optional[float] = None,
                          extra_refs: Optional[list[MediaRef]] = None) -> dict[str, dict]:
    """Observações -> evidência e afirmações em agent/epistemic.py.

    Duas regras, e são as que sustentam os invariantes do brief:

    1. **Uma evidência por (raiz de linhagem, método).** O método entra na
       chave porque a atribuição tem de ser exacta: a evidência "o OCR leu X"
       não apoia "o modelo de visão descreveu Y", e fundi-las tornaria a
       auditoria falsa.

    2. **Duas evidências da mesma raiz nunca apoiam a MESMA afirmação.** Quando
       vários métodos sobre a mesma raiz concordam, só o mais forte apoia; os
       outros ficam em `corroborating_methods` na proveniência dessa evidência.
       É isto que impede OCR + visão da mesma imagem de contarem como duas
       confirmações. Quando DISCORDAM, produzem afirmações com valores
       diferentes, e a M12 marca-as CONFLICTING sozinha — sem escolher um lado.

    O status epistémico não é decidido aqui. É sempre `evaluate_claim()`."""
    from . import epistemic
    now = time.time() if now is None else now
    # `extra_refs` traz os antepassados que não produziram observação própria
    # (o vídeo de que só se leu um frame). Sem eles no índice, a cadeia de
    # proveniência registada na evidência fica truncada no primeiro derivado.
    index = build_index(observations, extra=extra_refs)

    # (raiz, método, ponto) -> id de evidência. Pré-carregado a partir do estado
    # da task: sem isto, observar o mesmo material outra vez criava evidência
    # nova e a afirmação passava a ter "3 apoios" que eram a MESMA leitura
    # repetida — corroboração falsa fabricada internamente, que é o modo de
    # falha mais fácil de não dar por ele.
    evidence_by: dict[tuple, str] = {}
    for ev in epistemic.state(task)["evidence"].values():
        pv = ev.get("provenance") or {}
        if pv.get("lineage_root") and pv.get("method"):
            evidence_by[(pv["lineage_root"], pv["method"], pv.get("ref_id", ""))] = ev["id"]
    # (raiz, subject, value) -> melhor observação que o apoia
    best: dict[tuple, Observation] = {}
    also: dict[tuple, set] = {}

    for o in observations:
        key = (source_key(o.ref, index), o.subject, o.value)
        also.setdefault(key, set()).add(o.method)
        cur = best.get(key)
        if cur is None or _METHOD_RANK.get(o.method, 99) < _METHOD_RANK.get(cur.method, 99):
            best[key] = o

    claims: dict[str, dict] = {}
    for key, o in sorted(best.items(), key=lambda kv: (kv[0][1], kv[0][2])):
        root, subject, value = key
        ev_type, quality = _METHOD_EPISTEMIC[o.method]
        methods = sorted(also[key])
        existing = epistemic.find_claim(task, subject=subject, value=value)

        # A afirmação já é apoiada por evidência DESTA mesma raiz? Então este
        # método é mais um olhar sobre o MESMO material, não uma segunda fonte.
        #
        # Isto não é redundante com `best` acima: `best` só vê as observações
        # desta chamada, e no runtime real o OCR chega num passo e a visão
        # noutro. Sem esta verificação, a protecção da M26 evaporava-se assim
        # que as duas leituras deixavam de vir juntas — e a ordem dos passos
        # passava a mudar o resultado epistémico, que é um defeito por si só.
        anterior = _same_root_evidence(task, existing, root) if existing else None
        if anterior is not None:
            _absorb_method(anterior, o, ev_type, quality)
            claims[f"{subject}|{value}"] = existing
            continue

        ekey = (root, o.method, o.ref.ref_id)
        eid = evidence_by.get(ekey)
        if eid is None:
            ev = epistemic.register_evidence(
                task, type=ev_type, source=f"modality:{o.ref.modality.lower()}:{o.method.lower()}",
                reference=o.ref.describe(), source_quality=quality,
                provenance={
                    "artifact_id": o.ref.artifact_id,
                    "ref_id": o.ref.ref_id,
                    "lineage_root": root,
                    "lineage": lineage_path(o.ref, index),
                    "modality": o.ref.modality,
                    "method": o.method,
                    "deterministic": o.deterministic,
                    # os outros métodos que viram o MESMO material e disseram o
                    # mesmo. Corroboração de MÉTODO, nunca de fonte.
                    "corroborating_methods": [m for m in methods if m != o.method],
                    "t_start": o.ref.t_start, "t_end": o.ref.t_end, "page": o.ref.page,
                    "confidence": o.confidence,
                    "warnings": o.warnings,
                    "excerpt": o.text[:400],
                },
                observed_at=o.observed_at if o.observed_at is not None else now)
            eid = ev["id"]
            evidence_by[ekey] = eid

        if existing is None:
            claims[f"{subject}|{value}"] = epistemic.register_claim(
                task, subject=subject, value=value, evidence_ids=[eid],
                scope=o.scope, basis="OBSERVED")
        else:
            # mesma afirmação vinda de OUTRA raiz: isso sim corrobora.
            if eid not in existing["evidence_ids"]:
                epistemic.add_evidence_to_claim(task, existing["id"], eid)
            claims[f"{subject}|{value}"] = existing
    st = epistemic.state(task)
    return {k: st["claims"][c["id"]] for k, c in claims.items()}


def _same_root_evidence(task, claim: dict, root: str) -> Optional[dict]:
    """A evidência que já apoia esta afirmação vinda da MESMA raiz, se houver."""
    from . import epistemic
    st = epistemic.state(task)
    for eid in claim["evidence_ids"]:
        ev = st["evidence"].get(eid)
        if ev and (ev.get("provenance") or {}).get("lineage_root") == root:
            return ev
    return None


def _absorb_method(evidence: dict, o: Observation, ev_type: str, quality: str) -> None:
    """Regista que MAIS UM método olhou para o mesmo ponto do mesmo material.

    Não é reescrever história: é completar o registo da mesma fonte à medida
    que mais métodos a examinam. A proveniência passa a listar os dois, e o
    número de apoios não mexe — que é o ponto.

    Quando o método novo é mais forte (uma leitura determinística a chegar
    depois de uma interpretação de modelo), o TIPO da evidência sobe. Sem isso,
    a ordem de chegada dos passos decidia o estatuto epistémico: mesmo material,
    mesmos métodos, resultado diferente conforme quem corresse primeiro."""
    pv = evidence.setdefault("provenance", {})
    anterior = pv.get("method", "")
    if _METHOD_RANK.get(o.method, 99) < _METHOD_RANK.get(anterior, 99):
        evidence["type"] = ev_type
        evidence["source_quality"] = quality
        evidence["source"] = f"modality:{o.ref.modality.lower()}:{o.method.lower()}"
        pv["method"] = o.method
        pv["deterministic"] = o.deterministic
        pv["confidence"] = o.confidence
        fraco = anterior
    else:
        fraco = o.method
    if fraco and fraco != pv.get("method"):
        pv["corroborating_methods"] = sorted(set(pv.get("corroborating_methods", []) + [fraco]))


# ---------------------------------------------------------------------------
# ALINHAMENTO TEMPORAL
# ---------------------------------------------------------------------------
ALIGNMENT = ("OVERLAP", "NEARBY", "UNRELATED", "UNKNOWN")


def align(a: Observation, b: Observation, *, tolerance: float = _ALIGN_TOLERANCE) -> dict:
    """Relação temporal entre duas observações, com a incerteza declarada.

    Nunca devolve um instante comum inventado. Um frame extraído em t=161,5s e
    um segmento de fala em [160,8; 162,0] **sobrepõem-se** — não são "o mesmo
    instante". Sem tempo dos dois lados, a resposta é UNKNOWN, que é honesta."""
    ta0, ta1 = a.ref.t_start, a.ref.t_end if a.ref.t_end is not None else a.ref.t_start
    tb0, tb1 = b.ref.t_start, b.ref.t_end if b.ref.t_end is not None else b.ref.t_start
    if ta0 is None or tb0 is None:
        return {"relation": "UNKNOWN", "why": "pelo menos uma observação não tem tempo",
                "gap": None, "tolerance": tolerance}
    if ta1 >= tb0 and tb1 >= ta0:
        return {"relation": "OVERLAP", "why": "os intervalos intersectam-se",
                "gap": 0.0, "tolerance": tolerance}
    gap = tb0 - ta1 if tb0 > ta1 else ta0 - tb1
    if gap <= tolerance:
        return {"relation": "NEARBY", "why": f"separados por {gap:.2f}s (tolerância {tolerance}s)",
                "gap": round(gap, 3), "tolerance": tolerance}
    return {"relation": "UNRELATED", "why": f"separados por {gap:.2f}s (> {tolerance}s)",
            "gap": round(gap, 3), "tolerance": tolerance}


def align_all(observations: list[Observation], *,
              tolerance: float = _ALIGN_TOLERANCE) -> list[dict]:
    """Pares temporalmente relacionados, de modalidades DIFERENTES. Alinhar um
    frame com outro frame não acrescenta nada; alinhar um frame com o que se
    ouviu nesse momento é a única coisa que interessa aqui."""
    out = []
    timed = [o for o in observations if o.ref.t_start is not None]
    for i, a in enumerate(timed):
        for b in timed[i + 1:]:
            if a.ref.modality == b.ref.modality:
                continue
            rel = align(a, b, tolerance=tolerance)
            if rel["relation"] in ("OVERLAP", "NEARBY"):
                out.append({"a": a.ref.describe(), "b": b.ref.describe(),
                            "a_method": a.method, "b_method": b.method, **rel})
    return out


# ---------------------------------------------------------------------------
# DISPONIBILIDADE E PLANEAMENTO
# ---------------------------------------------------------------------------
_CAPABILITY_PROBE = {
    "ffprobe": lambda: bool(shutil.which("ffprobe")),
    "ffmpeg": lambda: bool(shutil.which("ffmpeg")),
    "tesseract": lambda: bool(shutil.which("tesseract")),
}


def _has_whisper() -> bool:
    import importlib.util
    return importlib.util.find_spec("faster_whisper") is not None


def _has_vision(config) -> bool:
    """O slot `vision` existe sempre em config; o que decide é o endpoint ser
    local (ou explicitamente autorizado), pela mesma regra que `image_describe`
    já aplica — descrever uma imagem contra um endpoint remoto é exfiltrá-la."""
    from urllib.parse import urlparse
    if not getattr(config, "model_vision", ""):
        return False
    host = urlparse(getattr(config, "llm_endpoint", "")).hostname
    return host in ("127.0.0.1", "::1", "localhost") or bool(getattr(config, "allow_external", False))


def availability(config) -> dict[str, dict]:
    """O que é EXTRAÍVEL aqui e agora, por modalidade. Devolve estado explícito
    por método: se uma modalidade for precisa e não houver com que a extrair, o
    planeador tem de ver BLOCKED e não substituir por inferência silenciosa."""
    has = {k: fn() for k, fn in _CAPABILITY_PROBE.items()}
    has["whisper"] = _has_whisper()
    has["vision"] = _has_vision(config)
    def st(ok, missing):    # noqa: E306
        return {"extraction": "AVAILABLE" if ok else "BLOCKED",
                "missing": [] if ok else missing}
    return {
        "TEXT": st(True, []),
        "DATA": st(True, []),
        "DOCUMENT": st(True, []),                       # docling/texto, sempre local
        "IMAGE": {"extraction": "AVAILABLE" if (has["tesseract"] or has["vision"]) else "BLOCKED",
                  "missing": [] if (has["tesseract"] or has["vision"]) else ["tesseract", "vision"],
                  "methods": {"OCR": has["tesseract"], "VISION_MODEL": has["vision"]}},
        "AUDIO": {**st(has["whisper"], ["faster-whisper"]),
                  "methods": {"TRANSCRIPT": has["whisper"], "PROBE": has["ffprobe"]}},
        "VIDEO": {**st(has["ffmpeg"] and has["ffprobe"], ["ffmpeg"]),
                  "methods": {"FRAME": has["ffmpeg"], "PROBE": has["ffprobe"],
                              "TRANSCRIPT": has["whisper"]}},
    }


# Pedidos que EXIGEM uma modalidade, detectados deterministicamente. Não há aqui
# nenhuma inferência de modelo: são palavras do pedido do utilizador e extensões
# de ficheiros mencionados.
_MODALITY_HINTS = {
    "IMAGE": re.compile(r"(?i)\b(imagem|imagens|screenshot|captura\s+de\s+ecr[aã]|foto|"
                        r"fotografia|print|diagrama|gr[aá]fico\s+em\s+imagem|image)\b"),
    "VIDEO": re.compile(r"(?i)\b(v[ií]deo|videos|filmagem|grava[cç][aã]o\s+de\s+ecr[aã]|"
                        r"clipe|footage|video)\b"),
    "AUDIO": re.compile(r"(?i)\b([aá]udio|som|transcri[cç][aã]o|transcreve|podcast|"
                        r"grava[cç][aã]o\s+de\s+voz|fala|audio)\b"),
    "DOCUMENT": re.compile(r"(?i)\b(pdf|documento|relat[oó]rio|contrato|manual|"
                           r"apresenta[cç][aã]o|docx|pptx)\b"),
    "DATA": re.compile(r"(?i)\b(csv|tabela|folha\s+de\s+c[aá]lculo|dataset|xlsx|"
                       r"dados\s+tabulares)\b"),
}


_CAMINHO_COM_EXTENSAO = re.compile(r"[\w./-]+\.[A-Za-z0-9]{2,5}\b")
_SEQUENCIA_DE_CAMINHO = re.compile(r"[\w./-]++")


def _caminhos_com_extensao(texto: str) -> list[str]:
    """`_CAMINHO_COM_EXTENSAO.findall(texto)` em tempo linear. Com `findall`,
    cada carácter de uma sequência longa sem espaços era um início e o `+`
    guloso percorria o resto dela, O(n²) (8 KB ≈ 0,2 s por chamada). Os fins
    válidos não dependem do início, por isso só o 1.º carácter de cada
    sequência pode começar um match, e depois do fim mais longo (o que o
    guloso escolhe) não sobra nenhum na sequência."""
    return [m.group(0) for s in _SEQUENCIA_DE_CAMINHO.finditer(texto)
            if (m := _CAMINHO_COM_EXTENSAO.match(texto, s.start(), s.end()))]


def required_modalities(request: str, *, artifacts: Optional[list] = None) -> list[str]:
    """Modalidades que a task precisa. Determinístico: ficheiros mencionados
    (pela extensão) mais palavras do pedido. Um pedido que não indique nada é
    TEXT — não se convoca uma modalidade por via das dúvidas, que é
    precisamente o que o brief proíbe ("Do not call every modality
    automatically")."""
    req = {"TEXT"}
    for a in (artifacts or []):
        if isinstance(a, str):
            name, mime = a, ""
        elif isinstance(a, dict):
            name = a.get("name") or a.get("rel_path") or a.get("path") or ""
            mime = a.get("mime_type") or ""
        else:
            name = getattr(a, "name", "") or getattr(a, "rel_path", "")
            mime = getattr(a, "mime_type", "")
        if not name:
            continue
        m = detect_modality(name, mime=mime)
        req.add(m)
    for path_like in _caminhos_com_extensao(request or ""):
        ext = Path(path_like).suffix.lower()
        if ext in _EXT_MODALITY:
            req.add(_EXT_MODALITY[ext])
    for modality, rx in _MODALITY_HINTS.items():
        if rx.search(request or ""):
            req.add(modality)
    return sorted(req)


def modality_plan(request: str, config, *, artifacts: Optional[list] = None) -> dict:
    """O que a M16 precisa de saber: que modalidades são precisas, quais estão
    disponíveis, e o que fazer quando não estão.

    Uma modalidade em falta produz BLOCKED com o motivo concreto. Nunca produz
    "o modelo que adivinhe" — é o requisito 8 dos critérios de aceitação."""
    required = required_modalities(request, artifacts=artifacts)
    avail = availability(config)
    blocked, ready = [], []
    for m in required:
        info = avail.get(m, {"extraction": "UNKNOWN", "missing": []})
        (ready if info["extraction"] == "AVAILABLE" else blocked).append(m)
    status = "AVAILABLE" if not blocked else "BLOCKED"
    return {
        "required": required, "available": ready, "blocked": blocked,
        "status": status,
        "detail": {m: avail.get(m, {"extraction": "UNKNOWN"}) for m in required},
        "reason": "" if not blocked else
                  "; ".join(f"{m}: falta {', '.join(avail[m]['missing']) or 'extractor'}"
                            for m in blocked),
        # Multimodal só quando há mesmo mais do que texto para tratar.
        "multimodal": [m for m in required if m != "TEXT"] != [],
    }


# ---------------------------------------------------------------------------
# CONTEXTO — referências estruturadas, nunca binários
# ---------------------------------------------------------------------------
def context_entries_from_task(task, *, focus_ref: str = "",
                              budget_entries: int = 24) -> list[dict]:
    """M26.1: as entradas de contexto reconstruídas a partir da EVIDÊNCIA já
    registada na task, não de uma segunda cópia das observações.

    A proveniência que `register_observations()` grava já tem tudo o que é
    preciso: excerto capado, método, determinismo, modalidade e referência. Ler
    daí evita manter contexto multimodal duplicado em `task.context`, que seria
    um segundo armazém a divergir do primeiro."""
    from . import epistemic
    linhas = []
    for ev in epistemic.state(task)["evidence"].values():
        pv = ev.get("provenance") or {}
        if not str(ev.get("source", "")).startswith("modality:") or not pv.get("method"):
            continue
        linhas.append({
            "ref": ev.get("reference", ""), "method": pv["method"],
            "deterministic": bool(pv.get("deterministic")),
            "modality": pv.get("modality", ""), "ref_id": pv.get("ref_id", ""),
            "artifact_id": pv.get("artifact_id", ""),
            "text": pv.get("excerpt", "") or "", "observed_at": ev.get("observed_at", 0.0),
        })
    return _context_blocks(linhas, focus_ref=focus_ref, budget_entries=budget_entries)


def _context_blocks(linhas: list[dict], *, focus_ref: str, budget_entries: int) -> list[dict]:
    def em_foco(d):
        return bool(focus_ref) and focus_ref in (d["ref_id"], d["artifact_id"])

    warm, cold = [], []
    for d in sorted(linhas, key=lambda d: (not em_foco(d), -d.get("observed_at", 0.0))):
        linha = (f"[{d['ref']} · {d['method']}"
                 f"{' · FOCO' if em_foco(d) else ''}] {d['text']}")[:_CONTEXT_SLICE]
        (warm if d["deterministic"] else cold).append((d, linha))
    out = []
    for tier, label, bucket in (("WARM", "OBSERVAÇÕES DE MEDIA (lidas)", warm),
                                ("COLD", "INTERPRETAÇÕES DE MEDIA (modelo)", cold)):
        if not bucket:
            continue
        bucket = bucket[:budget_entries]
        out.append({
            "tier": tier, "label": label,
            "text": "\n".join(linha for _, linha in bucket),
            "sources": [{"source": d["ref"], "collection": (d["modality"] or "media").lower(),
                         "chunk_id": d["ref_id"],
                         "confidence": "CONFIRMED" if d["deterministic"] else "MODEL_INFERRED"}
                        for d, _ in bucket],
        })
    return out


def context_entries(observations: list[Observation], *, focus_ref: str = "",
                    budget_entries: int = 24) -> list[dict]:
    """Entradas no formato que `agent/context_compiler.py::compile_context()`
    já consome (`gathered['tiered']`), sem alterar o compilador.

    WARM — observações determinísticas (OCR, probe, parse): o que foi LIDO;
    COLD — interpretações de modelo: o que foi ACHADO. Se o orçamento apertar, é
    a interpretação que cai primeiro, nunca a leitura.

    Só WARM e COLD, porque o compilador reserva HOT ao estado executivo e trata
    tudo o resto como COLD — emitir "HOT" aqui fazia o material em análise cair
    ANTES das observações determinísticas, ao contrário do pretendido. O foco
    aparece na ordenação e na etiqueta.

    Nenhum binário entra. Cada entrada é um excerto capado com a proveniência à
    frente, para que o modelo veja sempre de onde vem o que está a ler."""
    # O compilador ordena WARM por confiança: uma leitura determinística é o
    # equivalente multimodal de CONFIRMED, e uma interpretação de modelo o de
    # MODEL_INFERRED.
    return _context_blocks(
        [{"ref": o.ref.describe(), "method": o.method, "deterministic": o.deterministic,
          "modality": o.ref.modality, "ref_id": o.ref.ref_id,
          "artifact_id": o.ref.artifact_id, "text": o.text or o.value,
          "observed_at": o.observed_at or 0.0} for o in observations],
        focus_ref=focus_ref, budget_entries=budget_entries)


# ---------------------------------------------------------------------------
# PROCESSAMENTO INCREMENTAL (M17)
# ---------------------------------------------------------------------------
def segment_plan(duration: float, *, window: float = 300.0,
                 max_segments: int = 64) -> list[tuple[float, float]]:
    """Divide media longo em janelas. Uma gravação de duas horas não entra em
    memória de uma vez: entra janela a janela, e cada janela verificada não é
    reprocessada (ver `pending_segments`)."""
    if duration <= 0:
        raise ModalityError("duração não positiva")
    window = max(1.0, float(window))
    n = min(max_segments, max(1, int((duration + window - 1e-9) // window)))
    step = duration / n
    return [(round(i * step, 3), round(min(duration, (i + 1) * step), 3)) for i in range(n)]


def pending_segments(plan: list[tuple[float, float]], done: list) -> list[tuple[float, float]]:
    """Janelas que faltam. `done` são as já processadas E verificadas — é o que
    torna o retomar barato e o que impede reprocessar o que já está feito."""
    feitos = {(round(float(a), 3), round(float(b), 3)) for a, b in done}
    return [seg for seg in plan if (round(seg[0], 3), round(seg[1], 3)) not in feitos]


def segment_state(task) -> dict:
    """Estado de progresso multimodal, no mesmo sítio que o resto do estado
    efémero da task (`task.context`), como executive/epistemic/team já fazem."""
    return task.context.setdefault("modality", {"segments_done": [], "artifacts": {}})


def mark_segment_done(task, artifact_id: str, seg: tuple[float, float]) -> dict:
    st = segment_state(task)
    st.setdefault("artifacts", {}).setdefault(artifact_id, [])
    entry = [round(float(seg[0]), 3), round(float(seg[1]), 3)]
    if entry not in st["artifacts"][artifact_id]:
        st["artifacts"][artifact_id].append(entry)
    return st


# ---------------------------------------------------------------------------
# FALHAS DE MEDIA (M19)
# ---------------------------------------------------------------------------
_MEDIA_FAILURE_PATTERNS = (
    # A ordem é significativa: os padrões mais específicos primeiro. Um
    # "moov atom not found" do ffmpeg é ficheiro CORROMPIDO, não binário em
    # falta — por isso TOOL_UNAVAILABLE não pode casar com um "not found" solto.
    ("MODEL_UNAVAILABLE", re.compile(r"(?i)modelo de visão devolveu resposta vazia|"
                                     r"endpoint LLM não é local|faster-whisper não instalado|"
                                     r"modelo whisper inválido|venv da plataforma não encontrado")),
    ("TOOL_UNAVAILABLE", re.compile(r"(?i)não instalado no sistema|não encontrado no PATH|"
                                    r"tesseract sem os dados de língua")),
    ("TOO_LARGE", re.compile(r"(?i)demasiado grande")),
    ("TIMEOUT", re.compile(r"(?i)\btimeout\b")),
    ("UNSUPPORTED_FORMAT", re.compile(r"(?i)extensão não suportada|"
                                      r"formato (de media |de saída )?não suportado|"
                                      r"lang inválida")),
    ("CORRUPT", re.compile(r"(?i)moov atom not found|invalid data found|"
                           r"header missing|truncat")),
    ("OCR_EMPTY", re.compile(r"(?i)OCR sem texto")),
    ("NO_SPEECH", re.compile(r"(?i)sem fala detectada|não haja fala")),
    ("TRANSCRIPT_EMPTY", re.compile(r"(?i)transcrição: saída inesperada")),
    ("DECODE", re.compile(r"(?i)não decodifica|saída não-JSON|duração indeterminada|"
                          r"saída sem streams|ffprobe falhou|tesseract falhou")),
    ("EXTRACTION_FAILED", re.compile(r"(?i)ffmpeg falhou|falhou a extrair frame")),
)


MEDIA_TOOLS = frozenset({"media_probe", "media_convert", "media_transcribe", "media_frames",
                         "image_describe", "image_ocr"})


# Sub-tipos que se reconhecem em QUALQUER tool: a mensagem é inequivocamente
# sobre um ficheiro de media. "timeout" ou "demasiado grande" não entram aqui —
# são palavras que qualquer tool produz, e reclamá-las roubava a classificação
# a INFRASTRUCTURE/RESOURCE, que é onde pertencem fora de media.
_TOOL_AGNOSTIC_KINDS = frozenset({"CORRUPT"})


def media_failure_kind(error: str, tool: str = "") -> str:
    """Sub-tipo reconhecido, ou "" quando nenhum padrão bate ou quando o padrão
    é demasiado genérico para a tool em causa. O vazio importa: é o que permite
    à M19 só reclamar a falha como MEDIA quando tem mesmo algo específico a
    dizer, em vez de engolir um timeout de rede ou um erro de argumento."""
    de_media = tool in MEDIA_TOOLS
    for kind, rx in _MEDIA_FAILURE_PATTERNS:
        if not de_media and kind not in _TOOL_AGNOSTIC_KINDS:
            continue
        if rx.search(error or ""):
            return kind
    return ""


def classify_media_failure(error: str) -> str:
    """Sub-classificação de uma falha de media. A M19 continua a classificar a
    FALHA (classe MEDIA); o detalhe vive aqui, para não inchar a taxonomia geral
    com doze entradas que só interessam a media.

    Tratar tudo como "o modelo falhou" é exactamente o que o brief proíbe: um
    ficheiro corrompido, um binário em falta e uma imagem sem texto pedem
    respostas diferentes — ESCALATE, STOP e "isto é um resultado"."""
    return media_failure_kind(error) or ("EXTRACTION_FAILED" if error else "UNKNOWN")


# ---------------------------------------------------------------------------
# MEMÓRIA — referência e afirmação, nunca o binário
# ---------------------------------------------------------------------------
def memory_subject(observation: Observation) -> str:
    """Sujeito estável para a memória governada, ancorado no artefacto. O que
    fica guardado é 'o artefacto X mostrava Y', com proveniência — nunca a
    imagem, nunca o áudio, nunca a transcrição inteira."""
    return f"media:{observation.ref.artifact_id}:{observation.subject}"[:200]


def memory_candidates(task, observations: list[Observation], *, project_id: str,
                      scope: str = "PROJECT", source: str = "modality"):
    """Candidatos a memória, pelo pipeline normal da M14. Só entram afirmações
    apoiadas por observação DETERMINÍSTICA: uma interpretação de modelo sobre
    uma imagem não é conhecimento sobre o mundo, e `evaluate_candidate()`
    rejeitá-la-ia à mesma pelo gate epistémico — recusar aqui poupa o trabalho e
    torna a razão explícita."""
    from . import epistemic, memory_governance as mg
    out = []
    ep = epistemic.state(task)
    for o in observations:
        if not o.deterministic:
            continue
        claim = epistemic.find_claim(task, subject=o.subject, value=o.value)
        if claim is None:
            continue
        cand = mg.candidate_from_claim(task, claim["id"], type="FACT", source=source)
        if cand is None:
            continue
        cand.subject = memory_subject(o)
        cand.project_id = project_id
        cand.scope = scope
        cand.tags = sorted(set(list(cand.tags) + ["media", o.ref.modality.lower()]))
        cand.rationale = f"{o.method} sobre {o.ref.describe()}"
        out.append((o, cand))
    return out

"""Ingestão e pesquisa de documentos. SEPARADO de Memory e de RAG.

Pipeline: FILE -> type detection -> Docling (binário instalado, via executor
central, para pdf/docx/pptx/xlsx/html) -> blocos estruturados (texto+página+
tabelas) -> chunk -> metadata -> embedding (bge-m3 local) -> índice Qdrant
`ai_documents` (scoped) -> rerank na pesquisa.

Estados atómicos: DISCOVERED -> PARSING -> PARSED -> INDEXING -> READY | FAILED.
Nunca deixa meio-documento READY nem chunks órfãos. Dedup por hash de conteúdo.
Um documento NÃO vira memória automaticamente. Sem `uvx`/downloads na task.
"""
from __future__ import annotations

import hashlib
import json
import mimetypes
import os
import shutil
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from .knowledge import Chunk, KnowledgeUnavailable, QdrantKnowledge, Scope, redact_secrets
from .qstore import QdrantWriter, stable_id

DISCOVERED, PARSING, PARSED, INDEXING, READY, FAILED = \
    "DISCOVERED", "PARSING", "PARSED", "INDEXING", "READY", "FAILED"

# formatos que passam pelo Docling (os restantes lêem-se direto)
_DOCLING_EXT = {".pdf", ".docx", ".pptx", ".xlsx", ".html", ".htm"}
_TEXT_EXT = {".txt", ".md", ".markdown", ".rst", ".csv"}
SUPPORTED_EXT = _DOCLING_EXT | _TEXT_EXT
# limite defensivo: recusa ficheiros gigantes (OOM/latência) em vez de os tentar parsear
MAX_FILE_BYTES = int(os.environ.get("AI_DOC_MAX_BYTES", str(50 * 1024 * 1024)))


class DocError(RuntimeError):
    pass


class DocParseError(DocError):
    pass


# ---------------------------------------------------------------------------
# Parser
# ---------------------------------------------------------------------------
@dataclass
class Block:
    text: str
    kind: str = "text"          # text | heading | table
    page: Optional[int] = None
    section: str = ""


class DoclingParser:
    def __init__(self, timeout: float = 300.0):
        self.timeout = timeout

    def parse(self, path: Path, *, protected=(), read_only=False, lease_id="", tool_name="", args_hash="", task_id="", workspace="", params=None) -> tuple[list[Block], dict]:
        ext = path.suffix.lower()
        if ext in _TEXT_EXT:
            return self._parse_text(path)
        if ext in _DOCLING_EXT:
            return self._parse_docling(path, protected=protected, read_only=read_only, lease_id=lease_id, tool_name=tool_name, args_hash=args_hash, task_id=task_id, workspace=workspace, params=params)
        raise DocParseError(f"formato não suportado: {ext}")

    def _parse_text(self, path: Path) -> tuple[list[Block], dict]:
        raw = path.read_text(errors="replace")
        blocks = []
        section = ""
        for para in raw.split("\n\n"):
            para = para.strip()
            if not para:
                continue
            if para.startswith("#"):
                section = para.lstrip("#").strip()
                blocks.append(Block(text=para.lstrip("#").strip(), kind="heading", section=section))
            else:
                blocks.append(Block(text=para, kind="text", section=section))
        return blocks or [Block(text=raw.strip())], {"title": path.stem}

    def _parse_docling(self, path: Path, *, protected=(), read_only=False, lease_id="", tool_name="", args_hash="", task_id="", workspace="", params=None) -> tuple[list[Block], dict]:
        # P1-C Fase 1: nada de `uvx` (que pode descarregar código) durante uma
        # task. Usa o binário docling já instalado, dentro do executor; sem
        # binário ou sem sandbox, recusa explicitamente.
        binpath = shutil.which("docling") or str(
            Path.home() / ".local/share/uv/tools/docling/bin/docling")
        if not Path(binpath).is_file():
            raise DocParseError(
                "docling não instalado; instala-o fora da task ou usa um formato de texto")
        from . import runtime_exec
        if (not lease_id and "pytest" in sys.modules
                and __import__("agent.runtime_exec", fromlist=["x"])._test_lease_mode()):
            lease_id = runtime_exec.issue_lease(
                task_id="*", tool="*", network="none",
                privileged=False, ttl=60, max_uses=64)

        with tempfile.TemporaryDirectory(prefix="luna-docling-") as td:
            r = runtime_exec.execute(runtime_exec.ExecutionRequest(
                argv=(binpath, "convert", str(path), "--to", "json",
                      "--output", td),
                cwd=path.parent.resolve(), protected=tuple(protected),
                read_only_workspace=read_only,
                writable_roots=(Path(td),),
                readonly_roots=tuple(
                    x for x in (Path(binpath).resolve().parents[1],
                                Path.home() / ".cache" / "huggingface" / "hub")
                    if x.is_dir()),
                env={"TMPDIR": td,
                     "HF_HOME": str(Path.home() / ".cache" / "huggingface"),
                     "HF_HUB_OFFLINE": "1",
                     "TRANSFORMERS_OFFLINE": "1"},
                lease_id=lease_id, timeout=self.timeout, args_hash=args_hash,
                params=dict(params or {}), task_id=task_id,
                workspace=str(path.parent.resolve()),
                tool=(tool_name or "docling"), purpose="docling"))
            if r.state in ("SANDBOX_REFUSED", "INVALID", "SPAWN_ERROR"):
                raise DocParseError(f"docling recusado: {r.refusal_reason}")
            out = Path(td) / (path.stem + ".json")
            if r.state == "TIMEOUT" or r.exit_code != 0 or not out.is_file():
                raise DocParseError(
                    f"docling rc={r.exit_code}: {(r.stderr or '')[-300:]}")
            try:
                d = json.loads(out.read_text())
            except (json.JSONDecodeError, OSError) as e:
                raise DocParseError(f"json docling inválido: {e}")
        return self._from_docling(d, path)

    @staticmethod
    def _from_docling(d: dict, path: Path) -> tuple[list[Block], dict]:
        blocks: list[Block] = []
        section = ""
        for t in d.get("texts", []):
            txt = (t.get("text") or "").strip()
            if not txt:
                continue
            label = t.get("label", "text")
            prov = t.get("prov") or [{}]
            page = prov[0].get("page_no") if prov else None
            if label in ("section_header", "title"):
                section = txt
                blocks.append(Block(text=txt, kind="heading", page=page, section=section))
            else:
                blocks.append(Block(text=txt, kind="text", page=page, section=section))
        for tb in d.get("tables", []):
            data = tb.get("data", {})
            grid = data.get("grid") or []
            prov = tb.get("prov") or [{}]
            page = prov[0].get("page_no") if prov else None
            rows = [" | ".join((c.get("text", "") or "") for c in row) for row in grid]
            if rows:
                header = rows[0]
                body = "\n".join(rows[1:])
                blocks.append(Block(text=f"[tabela] {header}\n{body}".strip(),
                                    kind="table", page=page, section=section))
        title = (d.get("name") or path.stem)
        return blocks, {"title": title}


# ---------------------------------------------------------------------------
# Chunking
# ---------------------------------------------------------------------------
def chunk_blocks(blocks: list[Block], *, target: int = 800) -> list[Block]:
    """Agrupa blocos em chunks ~target chars, sem juntar tabelas a texto e
    preservando página/secção do primeiro bloco do chunk."""
    chunks: list[Block] = []
    buf: list[str] = []
    cur: Optional[Block] = None
    for b in blocks:
        if b.kind == "table":
            if buf and cur:
                chunks.append(Block(text="\n".join(buf), page=cur.page, section=cur.section))
                buf, cur = [], None
            chunks.append(b)
            continue
        if cur is None:
            cur = b
        buf.append(b.text)
        if sum(len(x) for x in buf) >= target:
            chunks.append(Block(text="\n".join(buf), page=cur.page, section=cur.section))
            buf, cur = [], None
    if buf and cur:
        chunks.append(Block(text="\n".join(buf), page=cur.page, section=cur.section))
    return chunks


# ---------------------------------------------------------------------------
# Store
# ---------------------------------------------------------------------------
class DocumentStore:
    def __init__(self, *, qdrant_url: str, embed_endpoint: str, embed_model: str,
                 state_dir: Path, collection: str = "ai_documents", rerank_url: str = "",
                 top_k: int = 6, timeout: float = 8.0, parse_timeout: float = 300.0):
        self.collection = collection
        self.state_dir = Path(state_dir)
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.writer = QdrantWriter(qdrant_url=qdrant_url, embed_endpoint=embed_endpoint,
                                   embed_model=embed_model, timeout=timeout)
        self.reader = QdrantKnowledge(
            qdrant_url=qdrant_url, collection=collection, embed_endpoint=embed_endpoint,
            embed_model=embed_model, rerank_url=rerank_url, vector_mode="single",
            scoped=True, top_k=top_k, timeout=timeout)
        self.parser = DoclingParser(timeout=parse_timeout)
        self.top_k = top_k

    # -- manifesto (fonte de verdade do ciclo de vida) --------------------
    def _manifest_path(self, project_id: str) -> Path:
        safe = project_id.replace("/", "_")
        return self.state_dir / f"{safe}.json"

    def _load_manifest(self, project_id: str) -> dict:
        p = self._manifest_path(project_id)
        if p.is_file():
            try:
                return json.loads(p.read_text())
            except (json.JSONDecodeError, OSError):
                return {"documents": {}}
        return {"documents": {}}

    def _save_manifest(self, project_id: str, data: dict) -> None:
        p = self._manifest_path(project_id)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1))
        os.replace(tmp, p)

    def _set_state(self, pid: str, doc_id: str, **fields) -> None:
        man = self._load_manifest(pid)
        entry = man["documents"].get(doc_id, {})
        entry.update(fields)
        man["documents"][doc_id] = entry
        self._save_manifest(pid, man)

    # -- ingestão (atómica) -----------------------------------------------
    def ingest(self, path: Path, *, project_id: str, scope: str = Scope.PROJECT,
               force: bool = False) -> dict:
        path = path.resolve()
        if not path.is_file():
            raise DocError(f"não é ficheiro: {path}")
        if path.suffix.lower() not in SUPPORTED_EXT:
            raise DocError(f"formato não suportado: {path.suffix}")
        size = path.stat().st_size
        if size > MAX_FILE_BYTES:
            raise DocError(f"documento demasiado grande ({size} bytes > {MAX_FILE_BYTES}); recusado")
        try:
            raw = path.read_bytes()
        except OSError as e:
            raise DocError(f"não consegui ler {path.name}: {e}")
        content_hash = hashlib.sha256(raw).hexdigest()
        doc_id = stable_id("doc", project_id, str(path))
        man = self._load_manifest(project_id)
        prev = man["documents"].get(doc_id)
        # dedup: salta se inalterado E já READY. `force` ignora o dedup (reindex forçado,
        # p.ex. recuperar de perda de chunks no Qdrant sem o manifesto ter mudado).
        if not force and prev and prev.get("hash") == content_hash and prev.get("state") == READY:
            return {"doc_id": doc_id, "state": READY, "skipped": True, "reason": "inalterado"}
        version = content_hash[:12]
        mime = mimetypes.guess_type(str(path))[0] or "application/octet-stream"
        base = {"document_id": doc_id, "project_id": project_id, "source_path": str(path),
                "filename": path.name, "mime_type": mime, "hash": content_hash,
                "version": version, "scope": scope, "modified_at": path.stat().st_mtime,
                "created_at": (prev or {}).get("created_at", time.time())}
        # A4: a versão activa é a que acaba de entrar. NÃO se apagam chunks
        # antigos aqui (antes do parse): o doc_id deriva do path, não do
        # manifesto, por isso a limpeza da versão anterior faz-se DEPOIS do
        # upsert com sucesso, guardando só os pontos novos (`keep`). Assim a
        # perda do manifesto — `prev` None mas chunks v1 ainda no Qdrant — não
        # deixa ghosts: v2 entra e todos os pontos do mesmo doc_id que não
        # sejam v2 desaparecem, com ou sem manifesto.
        self._set_state(project_id, doc_id, **base, state=PARSING, n_chunks=0)
        try:
            blocks, meta = self.parser.parse(path)
        except DocParseError as e:
            self._set_state(project_id, doc_id, state=FAILED, error=str(e)[:200])
            raise
        # title/section vêm do CONTEÚDO do documento (docling) -> podem conter segredos
        # e são redigidos como o texto. filename é escolha local do utilizador, mas
        # também se redige por precaução (é campo de proveniência exibido).
        title = redact_secrets(meta.get("title", path.stem))
        filename = redact_secrets(path.name)
        chunks = chunk_blocks(blocks)
        self._set_state(project_id, doc_id, state=PARSED, title=title, n_blocks=len(blocks))
        # INDEXING: embed + upsert. Falha -> apaga o que entrou e marca FAILED (atómico).
        self._set_state(project_id, doc_id, state=INDEXING)
        points = []
        try:
            for i, ch in enumerate(chunks):
                text = redact_secrets(ch.text).strip()   # documentos: REDIGE segredos
                if not text:
                    continue
                vec = self.writer.embed(text)
                points.append({"id": stable_id(doc_id, version, str(i)), "vector": vec,
                               "payload": {"text": text, "document_id": doc_id, "project_id": project_id,
                                           "source_path": str(path), "filename": filename,
                                           "mime_type": mime, "title": title, "page": ch.page,
                                           "section": redact_secrets(ch.section), "chunk_id": f"{version}:{i}",
                                           "hash": content_hash, "scope": scope, "version": version,
                                           "content_type": ch.kind, "trust": "DOCUMENT",
                                           "created_at": base["created_at"], "modified_at": base["modified_at"]}})
            self.writer.ensure_collection(self.collection)
            self.writer.upsert(self.collection, points)
            # A4: limpeza da versão anterior DEPOIS do upsert, guardando os
            # pontos novos. Faz parte do mesmo try: se falhar, a task cai no
            # caminho de falha (apaga TUDO do doc e marca FAILED) em vez de
            # ficar READY com v1 e v2 juntas. Sem points (documento só de texto
            # vazio) não há o que guardar e apagam-se todos os chunks do doc.
            self._delete_chunks(project_id, doc_id, keep=[p["id"] for p in points])
        except (KnowledgeUnavailable, KeyError, OSError) as e:
            self._delete_chunks(project_id, doc_id)       # sem chunks parciais
            self._set_state(project_id, doc_id, state=FAILED, error=str(e)[:200])
            raise DocError(f"indexação falhou (estado FAILED, sem chunks parciais): {e}")
        self._set_state(project_id, doc_id, state=READY, n_chunks=len(points))
        return {"doc_id": doc_id, "state": READY, "chunks": len(points), "title": title}

    def _delete_chunks(self, project_id: str, doc_id: str,
                       keep: Optional[list] = None) -> None:
        """Apaga os chunks do doc. Com `keep`, apaga só os que NÃO estão nessa
        lista de ids: é como se troca a versão activa sem janela de ghosts —
        a nova já está no Qdrant, a antiga sai. `_delete_chunks` sem `keep`
        (caminho de falha) apaga tudo do doc.

        `keep` FORNECIDO (mesmo vazio: documento que parseou a 0 chunks) marca
        o caminho pós-upsert e a falha de indisponibilidade PROPAGA: deixar a
        v1 para trás por o Qdrant ter piscado é exactamente o ghost que A4
        combate, por isso o chamador tem de a tratar como falha da ingestão.
        `keep=None` (limpeza defensiva pós-falha) engole, como antes."""
        flt = {"must": [
            {"key": "document_id", "match": {"value": doc_id}},
            {"key": "project_id", "match": {"value": project_id}}]}
        if keep:
            flt["must_not"] = [{"has_id": list(keep)}]
        try:
            self.writer.delete_by_filter(self.collection, flt)
        except KnowledgeUnavailable:
            if keep is not None:
                raise

    # -- gestão ------------------------------------------------------------
    def list(self, project_id: str) -> list[dict]:
        return sorted(self._load_manifest(project_id)["documents"].values(),
                      key=lambda e: e.get("created_at", 0), reverse=True)

    def inspect(self, doc_id: str, project_id: str) -> Optional[dict]:
        return self._load_manifest(project_id)["documents"].get(doc_id)

    def remove(self, doc_id: str, project_id: str) -> bool:
        man = self._load_manifest(project_id)
        if doc_id not in man["documents"]:
            return False
        self._delete_chunks(project_id, doc_id)           # elimina chunks -> sem ghosts
        del man["documents"][doc_id]
        self._save_manifest(project_id, man)
        return True

    def reindex(self, project_id: str) -> list[dict]:
        results = []
        for entry in list(self.list(project_id)):
            p = Path(entry["source_path"])
            if p.is_file():
                try:
                    results.append(self.ingest(p, project_id=project_id,
                                               scope=entry.get("scope", Scope.PROJECT), force=True))
                except DocError as e:
                    results.append({"doc_id": entry["document_id"], "state": FAILED, "error": str(e)[:120]})
        return results

    def status(self, project_id: str) -> dict:
        counts: dict[str, int] = {}
        for e in self.list(project_id):
            counts[e.get("state", "?")] = counts.get(e.get("state", "?"), 0) + 1
        return {"project_id": project_id, "documents": len(self.list(project_id)), "by_state": counts}

    def search(self, query: str, *, project_id: str, top_k: Optional[int] = None) -> list[Chunk]:
        return self._so_versao_activa(project_id, self.reader.search(
            query, project_id=project_id,
            scopes=(Scope.GLOBAL, Scope.PROJECT, Scope.PRIVATE),
            top_k=top_k or self.top_k))

    def _so_versao_activa(self, project_id: str, chunks: list[Chunk]) -> list[Chunk]:
        """Audit 2026-09-28: o caminho de LEITURA respeita a mesma identidade e
        versão que o de escrita. A limpeza de A4 é pós-upsert e engole a
        indisponibilidade do Qdrant no caminho defensivo (`remove`, falha de
        ingestão), por isso podem sobrar chunks de uma versão que já não é a
        activa, ou de um documento já removido do manifesto: nenhum deles pode
        voltar como resultado. Não muda nada no esquema nem no que se escreve.

        Só se julga o que ESTE manifesto conhece: um chunk de outro projeto
        (GLOBAL partilhado) passa intacto — aqui não há informação sobre ele."""
        docs = self._load_manifest(project_id)["documents"]
        out = []
        for c in chunks:
            entrada = docs.get(c.doc_id)
            if entrada is None:
                if c.project_id and c.project_id == project_id:
                    continue                       # doc removido do manifesto: ghost
                out.append(c)                      # doc de outro projeto: não se julga
                continue
            if entrada.get("state") != READY:
                continue                           # PARSING/INDEXING/FAILED não se lê
            versao = c.chunk_id.split(":")[0] if c.chunk_id else ""
            if versao and versao != entrada.get("version"):
                continue                           # versão antiga sobrevivente
            out.append(c)
        return out

    def recall(self, query: str, *, project_id: str, top_k: Optional[int] = None) -> list[Chunk]:
        return self.search(query, project_id=project_id, top_k=top_k)

    def health(self) -> dict:
        return self.reader.health()


def build_document_store(config) -> Optional["DocumentStore"]:
    if not getattr(config, "documents_enabled", True):
        return None
    return DocumentStore(
        qdrant_url=config.qdrant_url, embed_endpoint=config.embed_endpoint,
        embed_model=config.embed_model, state_dir=config.documents_dir,
        collection=config.documents_collection, rerank_url=config.rerank_url,
        top_k=config.documents_top_k, timeout=config.rag_timeout,
        parse_timeout=config.doc_parse_timeout)

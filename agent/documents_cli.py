"""Subcomando `ai documents`: ingestão e pesquisa documental (Docling -> `ai_documents`).
  ai documents ingest  [--project P] [--scope S] <path>
  ai documents list     [--project P]
  ai documents search   [--project P] <query>
  ai documents inspect  [--project P] <document_id>
  ai documents remove   [--project P] <document_id>
  ai documents reindex  [--project P]
  ai documents status   [--project P]
  ai documents health

Sem watchers: ingestão é sempre explícita. Um documento NÃO vira memória.
"""
from __future__ import annotations

import argparse
import json
import os
import stat
import sys
from pathlib import Path

from .config import AgentConfig
from .context import default_project_id
from .documents import DocError, build_document_store
from .ingestion import AdmissionError
from .knowledge import KnowledgeUnavailable, Scope
from .project_binding import BindingError, ProjectBinding
from .knowledge_governance import (KnowledgeDenied, KnowledgeGovernance,
                                   KnowledgeQuotaExceeded, Operation)
from .knowledge_store import IntegrityError
from .qdrant_documents import QdrantDocumentError, QdrantDocuments

_TTY = sys.stdout.isatty()
def _c(code, s): return f"\033[{code}m{s}\033[0m" if _TTY else s
BOLD = lambda s: _c("1", s); DIM = lambda s: _c("2", s)
GRN = lambda s: _c("32", s); RED = lambda s: _c("31", s); YEL = lambda s: _c("33", s)

_STCOL = {"READY": GRN, "FAILED": RED, "PARSING": YEL, "INDEXING": YEL, "PARSED": YEL, "DISCOVERED": DIM}


def _project(explicit) -> str:
    return explicit if explicit else default_project_id(Path.cwd())


def _store(cfg):
    st = build_document_store(cfg)
    if st is None:
        print(RED("documentos desativados (AI_DOCUMENTS=0)"), file=sys.stderr)
        raise SystemExit(2)
    return st


def _st(state: str) -> str:
    return _STCOL.get(state, lambda s: s)(state)


def _read_binding_file(path) -> str:
    """Read a regular binding file without following symlinks/FIFOs."""
    p = Path(path).expanduser()
    try:
        fd = os.open(str(p), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError as e:
        raise ValueError(f"binding ilegível: {e}") from e
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise ValueError("binding não é ficheiro regular")
        if st.st_size > 65536:
            raise ValueError("binding demasiado grande")
        raw = os.read(fd, 65537)
        if len(raw) > 65536:
            raise ValueError("binding demasiado grande")
    finally:
        os.close(fd)
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError as e:
        raise ValueError(f"binding não é UTF-8: {e}") from e


def main(argv) -> int:
    try:
        return _dispatch(argv)
    except KnowledgeUnavailable as e:
        print(RED(f"documentos indisponível (túnel/Qdrant fechado?): {e}"), file=sys.stderr)
        return 1


def _dispatch(argv) -> int:
    cfg = AgentConfig().ensure()
    ap = argparse.ArgumentParser(prog="ai documents", add_help=True)
    ap.add_argument("--project", default=None)
    sub = ap.add_subparsers(dest="cmd")

    p = sub.add_parser("ingest"); p.add_argument("path")
    p.add_argument("--scope", choices=(Scope.PROJECT, Scope.PRIVATE, Scope.GLOBAL), default=Scope.PROJECT)
    p.add_argument("--binding", default=None,
                   help="ficheiro JSON de ProjectBinding (obrigatório com AI_KNOWLEDGE_PLANE=1)")
    sub.add_parser("list")
    p = sub.add_parser("search"); p.add_argument("query", nargs="+")
    p.add_argument("--binding", default=None,
                   help="ProjectBinding JSON obrigatório com Knowledge Plane ativo")
    p = sub.add_parser("inspect"); p.add_argument("document_id")
    p = sub.add_parser("remove"); p.add_argument("document_id")
    p = sub.add_parser("revoke"); p.add_argument("document_id"); p.add_argument("--binding", required=True)
    p = sub.add_parser("delete"); p.add_argument("document_id"); p.add_argument("--binding", required=True)
    p.add_argument("--physical-content", action="store_true")
    p = sub.add_parser("deletion-status"); p.add_argument("document_id"); p.add_argument("--binding", required=True)
    p = sub.add_parser("operation-status"); p.add_argument("operation_id"); p.add_argument("--binding", required=True)
    p = sub.add_parser("operations-list"); p.add_argument("--binding", required=True)
    p = sub.add_parser("recover"); p.add_argument("mode", choices=("inspect", "apply"))
    p.add_argument("--binding", required=True)
    p = sub.add_parser("reconcile"); p.add_argument("mode", choices=("inspect", "plan", "apply", "republish"))
    p.add_argument("--binding", required=True); p.add_argument("--collection", default="ai_documents")
    p.add_argument("--plan-file", default=None); p.add_argument("--chunks-file", default=None)
    sub.add_parser("reindex")
    sub.add_parser("status")
    sub.add_parser("health")

    args = ap.parse_args(argv)
    if not args.cmd:
        ap.print_help(); return 2
    pid = _project(args.project)

    if args.cmd == "health":
        h = _store(cfg).health(); ok = h.get("available")
        print((GRN("● documentos disponível") if ok else RED("● indisponível")) +
              DIM(f"  colecção={h.get('collection','ai_documents')} pontos={h.get('points','?')}"
                  if ok else f"  {h.get('error','')}"))
        return 0 if ok else 1

    st = _store(cfg)
    if args.cmd == "ingest":
        src = Path(args.path).expanduser()
        if cfg.knowledge_plane_enabled:
            if not args.binding:
                print(RED("AI_KNOWLEDGE_PLANE=1 exige --binding; --project é apenas sugestão"),
                      file=sys.stderr)
                return 2
            try:
                raw = _read_binding_file(args.binding)
                binding = ProjectBinding.from_dict(json.loads(raw))
                r = st.ingest_bound(src, binding=binding, scope=args.scope)
            except (OSError, ValueError, BindingError, AdmissionError, DocError) as e:
                print(RED(f"ingestão segura recusada: {e}"), file=sys.stderr)
                return 1
            if r.get("publication") == "BLOCKED":
                print(GRN(f"{r.get('state')} ") +
                      f"{r.get('document_id')}  {r.get('chunks', 0)} chunks  "
                      f"publicação=BLOCKED (sem Qdrant)")
            else:
                print(GRN(f"{r.get('state')} ") + f"{r.get('document_id')}")
            return 0 if r.get("state") in ("CLASSIFIED", "PARSED_INCOMPLETE") else 1
        if args.binding:
            print(RED("--binding exige AI_KNOWLEDGE_PLANE=1"), file=sys.stderr)
            return 2
        try:
            r = st.ingest(src, project_id=pid, scope=args.scope)
        except DocError as e:
            print(RED(f"ingestão falhou: {e}"), file=sys.stderr); return 1
        if r.get("skipped"):
            print(DIM(f"inalterado (já indexado): {r['doc_id']}")); return 0
        print(GRN("indexado ") + f"{r['doc_id']}  {r.get('chunks')} chunks  «{r.get('title','')}»  projeto={pid}")
        return 0
    if args.cmd == "list":
        docs = st.list(pid)
        if not docs:
            print(DIM(f"(sem documentos em {pid})")); return 0
        for e in docs:
            print(f"  {_st(e.get('state','?')):18} {DIM(e.get('document_id','')[:12]):12} "
                  f"{e.get('n_chunks',0):>3}ch  {BOLD(e.get('filename',''))}  {DIM(e.get('title',''))}")
        print(DIM(f"\n{len(docs)} documentos · projeto={pid}"))
        return 0
    if args.cmd == "search":
        query = " ".join(args.query)
        if args.binding:
            try:
                raw = _read_binding_file(args.binding)
                binding = ProjectBinding.from_dict(json.loads(raw))
                chunks = st.search_bound(query, binding=binding)
            except (OSError, ValueError, BindingError, DocError,
                    KnowledgeDenied, KnowledgeQuotaExceeded) as e:
                print(RED(f"pesquisa segura recusada: {e}"), file=sys.stderr)
                return 1
        elif cfg.knowledge_plane_enabled:
            print(RED("AI_KNOWLEDGE_PLANE=1 exige --binding para pesquisa"),
                  file=sys.stderr)
            return 2
        else:
            chunks = st.search(query, project_id=pid)
        if not chunks:
            print(DIM("(sem resultados)")); return 0
        for c in chunks:
            print(f"  {GRN(f'{c.score:.3f}')}  {BOLD(c.content_type):8} {c.text[:80]}")
            print(DIM(f"        {c.provenance()}"))
        return 0
    if args.cmd in ("revoke", "delete", "deletion-status", "reconcile",
                    "operation-status", "operations-list", "recover"):
        try:
            raw = _read_binding_file(args.binding)
            binding = ProjectBinding.from_dict(json.loads(raw))
            store = st._knowledge_for(binding)
            gov = KnowledgeGovernance(store, qdrant=QdrantDocuments(cfg.qdrant_url,
                                                                   timeout=cfg.rag_timeout))
            if args.cmd == "revoke":
                row = gov.revoke(binding, args.document_id, reason="cli")
                print(json.dumps({"document_id": args.document_id,
                                  "state": row.get("state")}, sort_keys=True))
                return 0
            if args.cmd == "delete":
                row = gov.delete(binding, args.document_id,
                                 reason="cli", physical_content=args.physical_content)
                print(json.dumps(row, sort_keys=True))
                return 0
            if args.cmd == "deletion-status":
                gov.require(binding, Operation.AUDIT_READ,
                            document_id=args.document_id)
                row = store.get_document(binding, args.document_id)
                print(json.dumps({"document_id": args.document_id,
                                  "state": row.get("state"),
                                  "retained_provenance": True}, sort_keys=True))
                return 0
            if args.cmd == "operation-status":
                print(json.dumps(gov.get_operation(binding, args.operation_id),
                                 sort_keys=True))
                return 0
            if args.cmd == "operations-list":
                print(json.dumps(gov.list_operations(binding), sort_keys=True,
                                 indent=2))
                return 0
            if args.cmd == "recover":
                if args.mode == "inspect":
                    print(json.dumps(gov.list_operations(binding), sort_keys=True,
                                     indent=2))
                    return 0
                print(json.dumps(gov.recover_operations(binding, qdrant=gov.qdrant),
                                 sort_keys=True))
                return 0
            if args.cmd == "reconcile" and args.mode in ("inspect", "plan"):
                plan = gov.reconciliation_plan(binding, gov.qdrant,
                                                collection=args.collection)
                print(json.dumps(plan, sort_keys=True, indent=2))
                return 0
            if args.cmd == "reconcile" and args.mode in ("apply", "republish"):
                if not args.plan_file:
                    print(RED(f"reconcile {args.mode} exige --plan-file"), file=sys.stderr)
                    return 2
                pth = Path(args.plan_file).expanduser()
                if pth.stat().st_size > 1_000_000:
                    raise ValueError("plano demasiado grande")
                plan = json.loads(pth.read_text(encoding="utf-8"))
                if args.mode == "apply":
                    out = gov.apply_reconciliation_plan(binding, gov.qdrant, plan)
                else:
                    if not args.chunks_file:
                        print(RED("reconcile republish exige --chunks-file"), file=sys.stderr)
                        return 2
                    cp = Path(args.chunks_file).expanduser()
                    if cp.stat().st_size > 10_000_000:
                        raise ValueError("chunks demasiado grandes")
                    chunks = json.loads(cp.read_text(encoding="utf-8"))
                    from .embeddings import build_ollama_embedding_provider
                    from .publication import PublicationOrchestrator
                    provider = build_ollama_embedding_provider(cfg)
                    orch = PublicationOrchestrator(
                        store, gov.qdrant, embedding_provider=provider,
                        collection=args.collection)
                    out = gov.apply_republish_plan(binding, plan, orch, chunks,
                                                   gov.qdrant)
                print(json.dumps(out, sort_keys=True))
                return 0
        except (OSError, ValueError, BindingError, DocError, KnowledgeDenied,
                KnowledgeQuotaExceeded, QdrantDocumentError, IntegrityError) as e:
            print(RED(f"operação recusada: {e}"), file=sys.stderr)
            return 1
        return 2
    if args.cmd in ("inspect", "remove") and args.document_id:
        # `list` mostra só 12 caracteres do id: aceita um prefixo único
        hits = [e["document_id"] for e in st.list(pid)
                if e.get("document_id", "").startswith(args.document_id)]
        if len(hits) == 1:
            args.document_id = hits[0]
    if args.cmd == "inspect":
        e = st.inspect(args.document_id, pid)
        if not e:
            print(RED(f"documento {args.document_id} não encontrado em {pid}"), file=sys.stderr); return 1
        for k in ("document_id", "filename", "source_path", "mime_type", "state", "hash",
                  "version", "scope", "title", "n_blocks", "n_chunks", "error"):
            if k in e:
                print(f"  {k:12}: {e.get(k)}")
        return 0
    if args.cmd == "remove":
        ok = st.remove(args.document_id, pid)
        print(GRN("removido (chunks eliminados)") if ok else RED("não encontrado")); return 0 if ok else 1
    if args.cmd == "reindex":
        res = st.reindex(pid)
        for r in res:
            print(f"  {_st(r.get('state','?')):18} {DIM(r.get('doc_id','')[:12])}  {r.get('error','')}")
        print(DIM(f"\n{len(res)} documentos reprocessados · projeto={pid}"))
        return 0
    if args.cmd == "status":
        s = st.status(pid)
        print(f"projeto={pid}  documentos={s['documents']}  " +
              "  ".join(f"{_st(k)}={v}" for k, v in s["by_state"].items()))
        return 0
    return 2

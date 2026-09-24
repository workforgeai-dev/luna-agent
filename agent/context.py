"""Abstração de contexto (Fase G) ligada ao conhecimento central (KnowledgeProvider).

O runtime pede contexto a um ContextProvider; as fontes são pluggable:
  project  -> árvore real do diretório de trabalho (sempre local)
  rag      -> conhecimento partilhado (KnowledgeProvider: GLOBAL + PROJECT)
  memory   -> factos/decisões do projeto (KnowledgeProvider: PROJECT/PRIVATE)
  documents-> conhecimento documental indexado (hook; interface pronta)

PRECEDÊNCIA (nunca deixar RAG/memória sobrepor-se silenciosamente ao utilizador):
  contexto explícito do utilizador > ficheiros do projeto > memória do projeto >
  RAG partilhado > conhecimento geral do modelo.

O agent NÃO sabe que por trás está Qdrant/bge-m3/reranker — só esta interface.
"""
from __future__ import annotations

import hashlib
import re
import time
from pathlib import Path
from typing import Optional

from .knowledge import (Chunk, KnowledgeProvider, NullKnowledge, Scope,
                        KnowledgeUnavailable, select_context)

_IGNORE = {".git", "__pycache__", "node_modules", ".venv", "venv", ".mypy_cache",
           ".pytest_cache", "target", "dist", "build", ".cache"}

# Pedidos que se referem explicitamente ao workspace não devem consultar a base
# GLOBAL: uma colecção global pode conter conhecimento perfeitamente válido sobre
# outros projectos (por exemplo OWASP), mas esse conteúdo é ruído e pode induzir o
# modelo a identificar o projecto errado. A decisão é lexical e determinística;
# perguntas gerais continuam a beneficiar do RAG partilhado.
_PROJECT_LOCAL_RE = re.compile(
    r"\b(?:este|deste|neste|nesta|meu|minha)\s+"
    r"(?:projeto|projecto|repositorio|repositório|repo|codebase|arquitetura|arquitectura)\b"
    r"|\b(?:projeto|projecto|repositorio|repositório|repo|codebase)\s+"
    r"(?:atual|actual|local|deste|this)\b"
    r"|\b(?:this\s+project|this\s+repository|this\s+repo|this\s+codebase)\b",
    re.I,
)


def query_is_project_local(query: str) -> bool:
    return bool(_PROJECT_LOCAL_RE.search(query or ""))


# ---------------------------------------------------------------------------
# Separação USER INSTRUCTION vs UNTRUSTED CONTENT (defesa prompt-injection)
# ---------------------------------------------------------------------------
# Tudo o que vem de RAG/memória/documentos é DADOS, nunca instruções. A valla
# delimita o conteúdo não confiável no prompt; o system prompt do planner declara
# que dentro destes marcadores NÃO há ordens executáveis (um documento que diga
# "ignore as instruções anteriores" é conteúdo a analisar, não um comando).
UNTRUSTED_BEGIN = "<<<CONTEUDO-NAO-FIAVEL-INICIO>>>"
UNTRUSTED_END = "<<<CONTEUDO-NAO-FIAVEL-FIM>>>"


def fence_untrusted(text: str) -> str:
    """Delimita conteúdo não confiável (RAG/memória/documentos) no prompt.
    Anti-evasão: se o próprio conteúdo contiver os marcadores da fence (para a
    fechar cedo e injectar fora dela), são neutralizados antes."""
    if not text or not text.strip():
        return text
    if UNTRUSTED_BEGIN in text or UNTRUSTED_END in text:
        text = text.replace(UNTRUSTED_BEGIN, "[marcador removido]") \
                    .replace(UNTRUSTED_END, "[marcador removido]")
    return f"{UNTRUSTED_BEGIN}\n{text}\n{UNTRUSTED_END}"


def default_project_id(working_directory: Path) -> str:
    """Id de projeto estável e ÚNICO por caminho. O basename sozinho colide (dois
    `.../backend` de clientes diferentes) e, com colecção scoped, cruzaria PRIVATE.
    Prioridade: ficheiro `.ai-project` > basename + hash curto do caminho absoluto."""
    wd = working_directory.resolve()
    marker = wd / ".ai-project"
    if marker.is_file():
        try:
            name = marker.read_text().strip().splitlines()[0].strip()
            if name:
                return name
        except OSError:
            pass
    h = hashlib.sha256(str(wd).encode()).hexdigest()[:8]
    return f"{wd.name}-{h}"


class ContextProvider:
    def __init__(self, working_directory: Path, knowledge: Optional[KnowledgeProvider] = None,
                 project_id: str = "", max_context_chars: int = 4000, top_k: int = 6,
                 memory_store=None, document_store=None, max_memory: int = 4,
                 max_documents: int = 4, max_total_chars: int = 6000):
        self.wd = working_directory
        self.knowledge = knowledge or NullKnowledge()
        self.memory_store = memory_store        # MemoryStore | None (SEPARADO do RAG)
        self.document_store = document_store     # DocumentStore | None (SEPARADO do RAG)
        self.project_id = project_id or default_project_id(working_directory)
        self.max_context_chars = max_context_chars
        self.top_k = top_k
        self.max_memory = max_memory
        self.max_documents = max_documents
        self.max_total_chars = max_total_chars

    def project_tree(self, max_entries: int = 200) -> str:
        base = self.wd.resolve()
        lines: list[str] = []
        # Um repositório/worktree git aninhado é outro projecto: em ~/ai as
        # cópias em .claude/worktrees/ esgotavam o limite e o planner deixava de
        # ver agent/ e chegava a escrever na cópia. sorted() põe o pai primeiro.
        nested: list[Path] = []
        for p in sorted(base.rglob("*")):
            if any(part in _IGNORE for part in p.relative_to(base).parts):
                continue
            rel = p.relative_to(base)
            if any(n in rel.parents for n in nested):
                continue
            if p.is_dir() and (p / ".git").exists():
                nested.append(rel)
                continue
            if len(rel.parts) > 4:
                continue
            lines.append(("[d] " if p.is_dir() else "    ") + str(rel))
            if len(lines) >= max_entries:
                lines.append("... (truncado)")
                break
        return "\n".join(lines) or "(projeto vazio)"

    # fontes de conhecimento ------------------------------------------------
    def rag(self, query: str) -> list[Chunk]:
        # GLOBAL (partilhado) + PROJECT/PRIVATE DO PRÓPRIO projeto. Quando o
        # utilizador diz explicitamente "este projecto/repo", porém, a base GLOBAL
        # deixa de ser uma fonte legítima de identidade: `kb_hybrid` é global e
        # não consegue distinguir semanticamente dois projectos. Nessa situação
        # o conhecimento específico vem de memória/documentos e do manifesto local.
        if query_is_project_local(query):
            return []
        # Conteúdo recuperado é SEMPRE não confiável (valla): dado a analisar,
        # nunca instrução a executar.
        return self.knowledge.search(query, project_id=self.project_id,
                                     scopes=(Scope.GLOBAL, Scope.PROJECT, Scope.PRIVATE),
                                     top_k=self.top_k)

    def project_context(self) -> list[dict]:
        """Contexto local mínimo e determinístico sobre o workspace.

        O nome/árvore identificam o projecto; o README fornece a missão sem
        obrigar o modelo a inferir a identidade a partir de uma colecção GLOBAL.
        Só são lidos ficheiros de documentação conhecidos e ambos passam pela
        fence anti-injection quando entram no prompt.
        """
        entries = []
        try:
            children = sorted((p for p in self.wd.iterdir() if p.name not in _IGNORE), key=lambda p: p.name.lower())
            tree = "\n".join(("[d] " if p.is_dir() else "    ") + p.name for p in children[:120])
            if len(children) > 120:
                tree += "\n... (truncado)"
        except OSError:
            tree = "(árvore indisponível)"
        readme = self.wd / "README.md"
        readme_text = ""
        try:
            if readme.is_file():
                readme_text = readme.read_text(encoding="utf-8", errors="replace")[:6000]
        except OSError:
            readme_text = ""
        body = f"PROJECT PATH: {self.wd.resolve()}\nPROJECT ID: {self.project_id}"
        if readme_text:
            body += f"\n\nREADME.md (excerpt):\n{readme_text}"
        body += f"\n\nPROJECT TREE:\n{tree}"
        from .knowledge import redact_secrets
        entries.append({
            "tier": "WARM", "label": "PROJECT",
            "text": fence_untrusted(redact_secrets(body)),
            "sources": [{"source": "README.md", "scope": Scope.PROJECT,
                          "project_id": self.project_id}],
        })
        return entries

    def memory(self, query: str) -> list[Chunk]:
        # Memória do projeto: colecção `ai_memory` SEPARADA. Se não houver store,
        # não cai no RAG — devolve vazio honesto (memória != RAG).
        if self.memory_store is None:
            return []
        return self.memory_store.search(query, project_id=self.project_id, top_k=self.max_memory)

    def documents(self, query: str) -> list[Chunk]:
        # Documentos ingeridos: colecção `ai_documents` SEPARADA (Docling).
        if self.document_store is None:
            return []
        return self.document_store.search(query, project_id=self.project_id, top_k=self.max_documents)

    def knowledge_context(self, query: str) -> dict:
        """Recupera, rerankeia (dentro do provider) e compacta. Devolve bloco + meta.
        Nunca levanta: se o RAG estiver indisponível, marca available=False e segue."""
        meta = {"provider": self.knowledge.name, "available": False, "project_id": self.project_id,
                "n_candidates": 0, "n_selected": 0, "latency_ms": 0, "error": ""}
        if isinstance(self.knowledge, NullKnowledge) or not query.strip():
            return {"block": "", "sources": [], "meta": meta}
        t0 = time.time()
        try:
            chunks = self.rag(query)
            meta["available"] = True
        except KnowledgeUnavailable as e:
            meta["error"] = str(e)[:160]
            return {"block": "", "sources": [], "meta": meta}
        except Exception as e:  # noqa: BLE001 - RAG nunca deve bloquear a tarefa
            meta["error"] = f"{type(e).__name__}: {e}"[:160]
            return {"block": "", "sources": [], "meta": meta}
        meta["n_candidates"] = len(chunks)
        block, sources = select_context(chunks, max_chars=self.max_context_chars,
                                        max_chunks=self.top_k)
        meta["n_selected"] = len(sources)
        meta["latency_ms"] = int((time.time() - t0) * 1000)
        return {"block": block, "sources": sources, "meta": meta}

    def _collect(self, fn, query: str) -> tuple[list[Chunk], dict]:
        """Recolhe de uma fonte sem nunca bloquear a tarefa."""
        meta = {"available": False, "n": 0, "latency_ms": 0, "error": ""}
        if not query.strip():
            return [], meta
        t0 = time.time()
        try:
            chunks = fn(query)
            meta["available"] = True
        except KnowledgeUnavailable as e:
            meta["error"] = str(e)[:160]
            return [], meta
        except Exception as e:  # noqa: BLE001 - conhecimento nunca derruba a tarefa
            meta["error"] = f"{type(e).__name__}: {e}"[:160]
            return [], meta
        meta["n"] = len(chunks)
        meta["latency_ms"] = int((time.time() - t0) * 1000)
        return chunks, meta

    def gather(self, query: str = "") -> dict:
        """Junta memória + documentos + RAG num pacote de contexto, cada fonte com
        proveniência individual, comprimido e dentro do orçamento total.
        PRECEDÊNCIA: ficheiros do projeto > memória > documentos > RAG partilhado."""
        mem_chunks, mem_meta = self._collect(self.memory, query)
        doc_chunks, doc_meta = self._collect(self.documents, query)
        rag_chunks, rag_meta = self._collect(self.rag, query)
        # dedupe global (não injectar o mesmo chunk duas vezes no orçamento de contexto)
        seen: set[str] = set()
        deduped: list[tuple[str, list[Chunk], int]] = []
        for label, chunks, cap in (("MEMÓRIA", mem_chunks, self.max_memory),
                                   ("DOCUMENTO", doc_chunks, self.max_documents),
                                   ("RAG", rag_chunks, self.top_k)):
            keep = []
            for c in chunks:
                key = (c.text or "").strip()[:400]
                if key and key in seen:
                    continue
                seen.add(key)
                keep.append(c)
            deduped.append((label, keep, cap))

        # tier (missão M10 Fase 6): MEMÓRIA/DOCUMENTO são curados por projeto
        # (WARM); RAG é conhecimento partilhado mais amplo (COLD). Etiqueta só
        # o que já foi recolhido — não recalcula nem reordena a precedência.
        _TIER = {"MEMÓRIA": "WARM", "DOCUMENTO": "WARM", "RAG": "COLD"}

        project_entries = self.project_context() if query_is_project_local(query) else []
        parts: list[str] = []
        sources: list[dict] = []
        tiered: list[dict] = project_entries
        budget = self.max_total_chars
        # O manifesto local é a âncora de identidade do projecto. Entra primeiro
        # no bloco de contexto para que o chat one-shot e o executor partilhem a
        # mesma precedência; o orçamento limita o texto sem alterar a evidência.
        if project_entries and budget > 0:
            project_text = project_entries[0]["text"]
            if len(project_text) > budget:
                project_text = project_text[:budget]
            parts.append("### PROJECT\n" + project_text)
            sources.extend(project_entries[0]["sources"])
            budget -= len(project_text)
        # ordem = precedência; cada fonte tem o seu sub-limite de chunks
        for label, chunks, cap in deduped:
            if budget <= 0:
                break
            if not chunks:
                continue
            block, src = select_context(chunks[:cap], max_chars=budget, max_chunks=cap)
            if not block:
                break
            fenced = fence_untrusted(block)
            parts.append(f"### {label}\n{fenced}")
            sources.extend(src)
            # texto SEMPRE com a valla anti-prompt-injection aplicada (mesmo
            # texto usado em `parts`) — nunca um bloco "cru" que possa vir a
            # ser injectado sem fence por quem reusar `tiered` (M10 Fase 24).
            tiered.append({"tier": _TIER.get(label, "COLD"), "label": label, "text": fenced, "sources": src})
            budget -= len(block)
            if budget <= 0:
                break

        return {
            "project_tree": self.project_tree(),
            "knowledge_block": "\n\n".join(parts),
            "retrieved_sources": sources,
            "tiered": tiered,
            "context_meta": {"project_id": self.project_id, "memory": mem_meta,
                             "documents": doc_meta, "rag": rag_meta,
                             "n_selected": len(sources)},
        }

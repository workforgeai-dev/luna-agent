"""LUNA PROCEDURAL SKILL SYSTEM (missão M15): conhecimento REUTILIZÁVEL sobre
COMO fazer algo, separado de `agent/memory.py` (o QUE é verdade — semantic
memory). Reutiliza o MESMO Qdrant + bge-m3 + reranker de memory/RAG/
documents (colecção `ai_skills`, scoped) — NÃO é uma 2ª vector DB nem um 2º
Tool Registry.

Uma skill NÃO é:
  - um prompt de LLM (o `procedure` é uma lista de passos curtos e
    determinísticos, nunca um template de instrução);
  - um transcript de memória (nunca guarda chain-of-thought nem a conversa
    inteira — só a sequência de acções observadas);
  - uma persona de agente;
  - uma alteração autónoma de código/policy/permissões (uma skill DECLARA
    `required_tools`/`required_capabilities`; quem decide se pode correr
    continua a ser SEMPRE `agent/tools.py::ToolSpec` + PolicyEngine, nunca
    a skill em si — Fase 11/18/30).

`agent/skill_governance.py` é quem decide QUANDO uma skill nasce/reforça/
promove/degrada (política) — este módulo é só schema + storage (mesma
separação já estabelecida entre agent/memory.py e
agent/memory_governance.py, M14)."""
from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from typing import Optional

from .knowledge import Chunk, QdrantKnowledge, Scope, looks_secret
from .qstore import QdrantWriter

# Fase 2: taxonomia mínima. VALIDATING foi avaliado e propositadamente NÃO
# incluído — não há um momento distinto em que uma SKILL (por oposição à
# TASK que a produz) esteja "a meio de validação": a validação acontece ao
# nível da task (agent/validation.py, já real) antes de um candidato sequer
# nascer (Fase 3/6). Cinco estados chegam.
SKILL_STATUS = ("CANDIDATE", "ACTIVE", "DEPRECATED", "SUPERSEDED", "REJECTED")

# Limiar de promoção a ACTIVE: 2ª reutilização VALIDADA (success_count chega a
# 2, zero falhas). Fonte única — o skill_governance importa-a daqui, e o gate de
# evidência vive no PONTO DE MUTAÇÃO (set_status), não só no chamador.
ACTIVATION_THRESHOLD = 2

# domínio == capability primária (agent/routing.py::CAPABILITIES) — nunca uma
# taxonomia nova; uma skill é sempre sobre UMA capability dominante.
DOMAINS = ("GENERAL", "CODING", "DATA", "CONTENT", "DOCS", "RESEARCH", "OPS",
          "OSINT", "SECURITY", "STUDY", "PM", "VISION")


class SkillError(RuntimeError):
    pass


class SecretInSkill(SkillError):
    pass


@dataclass
class Skill:
    name: str                                        # curto, legível — nunca o texto completo
    description: str                                  # texto p/ embedding (Fase 23: descoberta semântica)
    procedure: list = field(default_factory=list)      # passos curtos, determinísticos — NUNCA chain-of-thought
    domain: str = "GENERAL"
    project_id: str = ""
    scope: str = Scope.PROJECT                         # Fase 12: GLOBAL raro, nunca automático
    triggers: list = field(default_factory=list)       # Fase 8: condições curtas (capability/padrão/falha)
    required_capabilities: list = field(default_factory=list)   # Fase 10 — nunca um modelo hardcoded
    required_tools: list = field(default_factory=list)          # Fase 11 — nunca cria permissão nova
    prerequisites: list = field(default_factory=list)
    validation: str = ""                                # Fase 14: como se confirma sucesso, nunca vazio em ACTIVE
    failure_modes: list = field(default_factory=list)   # Fase 15: "quando NÃO usar"
    provenance: list = field(default_factory=list)       # ids de task que geraram/reforçaram isto
    status: str = "CANDIDATE"
    version: int = 1
    supersedes: str = ""
    success_count: int = 0
    failure_count: int = 0
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)
    last_used: Optional[float] = None

    def payload(self) -> dict:
        return {"text": self.description, "name": self.name, "description": self.description,
                "procedure": list(self.procedure), "domain": self.domain,
                "project_id": self.project_id, "scope": self.scope,
                "triggers": list(self.triggers), "required_capabilities": list(self.required_capabilities),
                "required_tools": list(self.required_tools), "prerequisites": list(self.prerequisites),
                "validation": self.validation, "failure_modes": list(self.failure_modes),
                "provenance": list(self.provenance), "status": self.status, "version": self.version,
                "supersedes": self.supersedes, "success_count": self.success_count,
                "failure_count": self.failure_count, "skill_id": self.id,
                # chunk_id: reaproveita o campo que Chunk já lê (agent/knowledge.py)
                # para search() devolver o id da skill sem exigir um campo novo em
                # Chunk — mesmo valor de skill_id, chave diferente por compatibilidade.
                "chunk_id": self.id, "trust": "SKILL",
                "content_type": "skill", "created_at": self.created_at, "updated_at": self.updated_at,
                "last_used": self.last_used}


def looks_like_secret_in_skill(skill: Skill) -> bool:
    """Fase 25: segredo em QUALQUER campo textual da skill — nunca só na
    descrição. Um passo de procedimento ou pré-requisito também pode conter
    uma credencial copiada de um output real."""
    fields = [skill.description, skill.validation] + list(skill.procedure) + \
        list(skill.prerequisites) + list(skill.failure_modes) + list(skill.triggers)
    return any(looks_secret(str(f)) for f in fields if f)


class SkillRegistry:
    """Escrita via QdrantWriter; leitura semântica via QdrantKnowledge
    (scoped) — mesma dupla de `agent.memory.MemoryStore`, colecção própria."""

    def __init__(self, *, qdrant_url: str, embed_endpoint: str, embed_model: str,
                collection: str = "ai_skills", rerank_url: str = "",
                top_k: int = 3, timeout: float = 8.0,
                embedding_provider=None):
        self.collection = collection
        self.writer = QdrantWriter(qdrant_url=qdrant_url, embed_endpoint=embed_endpoint,
                                   embed_model=embed_model, timeout=timeout,
                                   embedding_provider=embedding_provider)
        self.reader = QdrantKnowledge(
            qdrant_url=qdrant_url, collection=collection, embed_endpoint=embed_endpoint,
            embed_model=embed_model, rerank_url=rerank_url, vector_mode="single",
            scoped=True, top_k=top_k, timeout=timeout,
            embedding_provider=embedding_provider)
        self.embedding_provider = embedding_provider
        self.top_k = top_k

    def add(self, skill: Skill) -> Skill:
        if not skill.description.strip():
            raise SkillError("skill sem descrição")
        if looks_like_secret_in_skill(skill):
            raise SecretInSkill("skill contém padrão de segredo; recusada")
        self.writer.ensure_collection(self.collection)
        vec = self.writer.embed(skill.description)
        self.writer.upsert(self.collection, [{"id": _uuid(skill.project_id, skill.id), "vector": vec,
                                              "payload": skill.payload()}])
        return skill

    def _set_fields(self, skill_id: str, project_id: str, **fields) -> Optional[dict]:
        pts = self.writer.scroll(self.collection, {"must": [
            {"key": "skill_id", "match": {"value": skill_id}},
            {"key": "project_id", "match": {"value": project_id}}]}, limit=1, with_vector=True)
        if not pts:
            return None
        p = pts[0]
        pl = dict(p.get("payload", {}))
        pl.update(fields)
        pl["updated_at"] = time.time()
        self.writer.upsert(self.collection, [{"id": p["id"], "vector": p.get("vector"), "payload": pl}])
        return pl

    def set_status(self, skill_id: str, project_id: str, status: str) -> Optional[dict]:
        # PHASE A.2 — autoridade no PONTO DE MUTAÇÃO. Promover a ACTIVE exige a
        # MESMA evidência que o skill_governance verifica: reutilização validada
        # (>= ACTIVATION_THRESHOLD sucessos, 0 falhas) e um critério de validação
        # declarado. Sem isto o gate vivia só no chamador e um set_status(ACTIVE)
        # directo — bug, caminho futuro, skill importada não confiável — elevava
        # um CANDIDATE sem prova. A camada de armazenamento recusa.
        if status == "ACTIVE":
            current = self.inspect(skill_id, project_id=project_id)
            if current is None:
                return None
            if current.get("success_count", 0) < ACTIVATION_THRESHOLD \
                    or current.get("failure_count", 0) != 0 \
                    or not str(current.get("validation") or "").strip():
                raise SkillError(
                    "promoção a ACTIVE recusada: exige reutilização validada "
                    f"(>= {ACTIVATION_THRESHOLD} sucessos, 0 falhas) e validação declarada")
        return self._set_fields(skill_id, project_id, status=status)

    def evolve(self, skill_id: str, project_id: str, *, version: int,
               procedure: list, validation: str = "",
               required_tools: Optional[list] = None,
               required_capabilities: Optional[list] = None) -> Optional[dict]:
        """M31: altera o PROCEDIMENTO de uma skill existente, IN PLACE e com
        versão declarada, em vez de criar uma skill nova que supersede a
        anterior.

        Porquê in place, e não o caminho `VERSION` que já existia: reverter
        para o procedimento anterior tem de repor a MESMA identidade, senão
        quem já a referencia (provenance, desfechos de M20, `supersedes`)
        passa a apontar para outra coisa. Reversão exacta significa mesma
        skill, procedimento anterior, versão anterior.

        Recusa segredos pelo MESMO varrimento de sempre e nunca toca em
        `status`, `scope`, `provenance` nem contadores — quem os governa é o
        `skill_governance`, não quem evolui o procedimento."""
        passos = [str(s) for s in (procedure or []) if str(s).strip()]
        if not passos:
            raise SkillError("evolução sem procedimento")
        actual = self.inspect(skill_id, project_id=project_id)
        if actual is None:
            return None
        sonda = Skill(name=str(actual.get("name", "")),
                      description=str(actual.get("description", "")),
                      procedure=passos, validation=str(validation or ""),
                      prerequisites=list(actual.get("prerequisites") or []))
        if looks_like_secret_in_skill(sonda):
            raise SecretInSkill("procedimento evoluído contém padrão de segredo; recusado")
        campos = {"procedure": passos, "version": int(version)}
        if validation:
            campos["validation"] = str(validation)
        if required_tools is not None:
            campos["required_tools"] = list(required_tools)
        if required_capabilities is not None:
            campos["required_capabilities"] = list(required_capabilities)
        return self._set_fields(skill_id, project_id, **campos)

    def reinforce(self, skill_id: str, project_id: str, *, task_id: str) -> Optional[dict]:
        """Fase 5/16: reforço por reutilização validada — nunca reescreve o
        procedimento, só os contadores/provenance/last_used."""
        current = self.inspect(skill_id, project_id=project_id)
        if current is None:
            return None
        provenance = list(current.get("provenance", []))
        if task_id and task_id not in provenance:
            provenance.append(task_id)
        return self._set_fields(skill_id, project_id, success_count=current.get("success_count", 0) + 1,
                                provenance=provenance, last_used=time.time())

    def record_failure(self, skill_id: str, project_id: str, *, note: str = "") -> Optional[dict]:
        """Fase 15/16: incrementa failure_count e, quando `note` é dado
        (sinal real observado, nunca hipotético), acrescenta-o a
        failure_modes — dedup-checked, nunca substitui os existentes."""
        current = self.inspect(skill_id, project_id=project_id)
        if current is None:
            return None
        fields = {"failure_count": current.get("failure_count", 0) + 1, "last_used": time.time()}
        if note:
            modes = list(current.get("failure_modes", []))
            if note not in modes:
                modes.append(note)
            fields["failure_modes"] = modes
        return self._set_fields(skill_id, project_id, **fields)

    def deactivate(self, skill_id: str, project_id: str) -> bool:
        """Fase 18: rollback — nunca apaga, nunca toca em Policy/Tools."""
        if self.inspect(skill_id, project_id=project_id) is None:
            return False
        self.set_status(skill_id, project_id, "DEPRECATED")
        return True

    def reject(self, skill_id: str, project_id: str) -> bool:
        if self.inspect(skill_id, project_id=project_id) is None:
            return False
        self.set_status(skill_id, project_id, "REJECTED")
        return True

    def forget(self, skill_id: str, project_id: str) -> bool:
        if self.inspect(skill_id, project_id=project_id) is None:
            return False
        self.writer.delete_by_filter(self.collection, {"must": [
            {"key": "skill_id", "match": {"value": skill_id}},
            {"key": "project_id", "match": {"value": project_id}}]})
        return True

    def purge(self, project_id: str) -> int:
        flt = {"must": [{"key": "project_id", "match": {"value": project_id}}]}
        n = self.writer.count(self.collection, flt)
        self.writer.delete_by_filter(self.collection, flt)
        return n

    def list(self, project_id: str, *, domain: Optional[str] = None,
            status: Optional[str] = None, limit: int = 200) -> list[dict]:
        must = [{"key": "project_id", "match": {"value": project_id}}]
        if status:
            must.append({"key": "status", "match": {"value": status}})
        if domain:
            must.append({"key": "domain", "match": {"value": domain}})
        pts = self.writer.scroll(self.collection, {"must": must}, limit=limit)
        return sorted((p.get("payload", {}) for p in pts),
                      key=lambda pl: pl.get("created_at", 0), reverse=True)

    def inspect(self, skill_id: str, *, project_id: str) -> Optional[dict]:
        pts = self.writer.scroll(self.collection, {"must": [
            {"key": "skill_id", "match": {"value": skill_id}},
            {"key": "project_id", "match": {"value": project_id}}]}, limit=1)
        return pts[0].get("payload") if pts else None

    def search(self, query: str, *, project_id: str, domain: Optional[str] = None,
              status: Optional[str] = None, top_k: Optional[int] = None) -> list[Chunk]:
        extra = []
        if status:
            extra.append({"key": "status", "match": {"value": status}})
        if domain:
            extra.append({"key": "domain", "match": {"value": domain}})
        return self.reader.search(query, project_id=project_id,
                                  scopes=(Scope.GLOBAL, Scope.PROJECT, Scope.PRIVATE),
                                  top_k=top_k or self.top_k, extra_must=extra or None)

    def health(self) -> dict:
        return self.reader.health()


def _uuid(project_id: str, short: str) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_OID, f"skill::{project_id}::{short}"))


def build_skill_registry(config) -> Optional["SkillRegistry"]:
    if not getattr(config, "skills_enabled", True):
        return None
    from .embeddings import build_ollama_embedding_provider
    return SkillRegistry(
        qdrant_url=config.qdrant_url, embed_endpoint=config.embed_endpoint,
        embed_model=config.embed_model, collection=config.skills_collection,
        rerank_url=config.rerank_url, top_k=config.skills_top_k,
        timeout=config.rag_timeout,
        embedding_provider=build_ollama_embedding_provider(config))

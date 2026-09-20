"""Configuração do backend `ai agent`. Sem exigência de tmpfs (ao contrário do
fase4b/Tails). Tudo overridável por variável de ambiente."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


def _env_path(name: str, default: Path) -> Path:
    v = os.environ.get(name)
    return Path(v).expanduser() if v else default


@dataclass
class AgentConfig:
    # raiz de estado (tasks, logs, checkpoints). NÃO precisa de ser tmpfs.
    state_root: Path = field(default_factory=lambda: _env_path("AI_STATE", Path.home() / "ai" / "state"))
    # endpoint LLM (Ollama OpenAI-compatible, local, estritamente local)
    llm_endpoint: str = field(default_factory=lambda: os.environ.get("AI_LLM_ENDPOINT", "http://127.0.0.1:11434/v1/chat/completions"))
    # modelos por tarefa (camada de modelos da Fase 1). coding/planner caem no
    # geral por omissão — slots opcionais, não obrigatórios.
    model_general: str = field(default_factory=lambda: os.environ.get("AI_MODEL_GENERAL", "qwen3.6:35b-a3b"))
    model_coding: str = field(default_factory=lambda: os.environ.get("AI_MODEL_CODING", os.environ.get("AI_MODEL_GENERAL", "qwen3.6:35b-a3b")))
    model_planner: str = field(default_factory=lambda: os.environ.get("AI_MODEL_PLANNER", os.environ.get("AI_MODEL_GENERAL", "qwen3.6:35b-a3b")))
    model_vision: str = field(default_factory=lambda: os.environ.get("AI_MODEL_VISION", "qwen3-vl:8b"))
    model_security: str = field(default_factory=lambda: os.environ.get("AI_MODEL_SECURITY", "cy4k:latest"))  # CyberStrike Q4_K: 100% GPU, 61 tok/s @ ctx 8192. Q6_K fica manual-only (OOM-kill no load)
    # slot MEDIA (missão §21/§38): endpoint/modelo para geração de media (image/
    # video/audio). Por omissão vazio — media generation não tem modelo local
    # instalado por defeito. CONTENT não tem um único slot de catálogo: cada kind
    # (STT/IMAGE/VIDEO/TTS/3D) usa um backend próprio, ver
    # ModelCatalog.model_name_for_content() em agent/catalog.py. Pode apontar
    # para um backend ComfyUI no UM790 (ex.: http://um790:8188) sem tocar no core.
    model_media: str = field(default_factory=lambda: os.environ.get("AI_MODEL_MEDIA", ""))
    # "heavy" abstrai o raciocínio pesado; por omissão = geral local. Aponta ao
    # Qwen3-30B do UM790 via AI_MODEL_HEAVY quando a ponte estiver aberta.
    model_heavy: str = field(default_factory=lambda: os.environ.get("AI_MODEL_HEAVY", os.environ.get("AI_MODEL_GENERAL", "qwen3.6:35b-a3b")))
    # limites
    tool_timeout: int = int(os.environ.get("AI_TOOL_TIMEOUT", "120"))
    max_steps: int = int(os.environ.get("AI_MAX_STEPS", "36"))
    llm_timeout: int = int(os.environ.get("AI_LLM_TIMEOUT", "300"))
    # missão M17: orçamentos do controlador de execução de longo horizonte —
    # nunca um segundo max_steps, orçamento COMPLEMENTAR (replans/falhas
    # consecutivas), mesma convenção de env var dos limites acima.
    max_replans: int = int(os.environ.get("AI_MAX_REPLANS", "3"))
    max_consecutive_failures: int = int(os.environ.get("AI_MAX_CONSECUTIVE_FAILURES", "3"))
    # missão M19: orçamento de reparação POR CAUSA DIAGNOSTICADA — distinto de
    # max_consecutive_failures (assinatura crua tool:erro[:120]), que nunca
    # detecta reparações que mudam os ARGUMENTOS a cada tentativa (ex.:
    # CORRECT_ARGUMENTS) — duas tentativas com args diferentes da MESMA causa
    # nunca disparariam a estagnação de M17. Ponto de calibração inicial
    # (2), não um valor empiricamente optimizado — ver docs/LUNA-FAILURE-INTELLIGENCE.md.
    max_repair_attempts_per_cause: int = int(os.environ.get("AI_MAX_REPAIR_ATTEMPTS", "2"))
    # missão M20: orçamento de EVIDÊNCIA para aprendizagem de desfecho —
    # abaixo disto um contexto fica INSUFFICIENT_DATA (ver
    # agent/outcome_learning.py). EMERGING/SUPPORTED/STRONG são múltiplos
    # fixos deste valor (3x/8x), não campos de configuração adicionais —
    # "avoid exposing dozens of tunables" (brief). Ponto de calibração
    # inicial, não empiricamente optimizado. Sem validação de limites aqui
    # de propósito: mesmo um valor extremo (ex.: 0 via env) fica neutralizado
    # pelo piso de largura de IC em outcome_learning.py::gate_state() — um
    # gate SUPPORTED continua a exigir um intervalo de Wilson estreito, que
    # só existe com amostra real (~5+), nunca só por min_samples=0.
    outcome_learning_min_samples: int = int(os.environ.get("AI_LEARNING_MIN_SAMPLES", "5"))
    # diferença mínima de taxa de sucesso (0-1) entre "com" e "sem" uma
    # estratégia/skill para justificar QUALQUER ajuste de decisão — sem
    # isto, ruído entre execuções (variação normal de amostra pequena)
    # causaria oscilação de estratégia a cada nova task (brief, vector de
    # segurança "strategy oscillation caused by noisy outcomes").
    outcome_learning_min_effect: float = float(os.environ.get("AI_LEARNING_MIN_EFFECT", "0.15"))
    # tecto de threads concorrentes para papéis independentes de UMA equipa
    # (missão M9 Fase 4: SPECIALIST/RESEARCHER/OPERATOR sem dependências entre
    # si, dentro do MESMO processo/Task — não é um segundo scheduler). Baixo
    # por omissão: são chamadas LLM locais (Ollama) e RAM/VRAM partilhadas
    # (UM790/placement), não há benefício em disparar dezenas em simultâneo.
    team_parallel_workers: int = int(os.environ.get("AI_TEAM_PARALLEL", "3"))
    # rede: por omissão o agente é offline-forçado (não consultivo). Só sai para
    # o endpoint LLM local. Tools EXTERNAL são sempre gated por policy.
    allow_external: bool = field(default_factory=lambda: os.environ.get("AI_ALLOW_EXTERNAL", "0") == "1")

    # --- Conhecimento central (RAG). Estritamente local: embeddings no Ollama do
    # portátil; Qdrant/sparse/rerank no UM790 via túnel SSH. Se o túnel estiver
    # fechado o provider degrada para vazio (o agente continua sem RAG). ---
    rag_enabled: bool = field(default_factory=lambda: os.environ.get("AI_RAG", "1") != "0")
    qdrant_url: str = field(default_factory=lambda: os.environ.get("AI_QDRANT_URL", "http://127.0.0.1:6333"))
    rag_collection: str = field(default_factory=lambda: os.environ.get("AI_RAG_COLLECTION", "kb_hybrid"))
    # kb_hybrid = conhecimento GLOBAL (sem project_id/scope). Uma colecção *scoped*
    # (com project_id/scope no payload) ativa o isolamento por projeto em Qdrant.
    rag_scoped: bool = field(default_factory=lambda: os.environ.get("AI_RAG_SCOPED", "0") == "1")
    rag_vector_mode: str = field(default_factory=lambda: os.environ.get("AI_RAG_VECTOR_MODE", "hybrid"))
    sparse_url: str = field(default_factory=lambda: os.environ.get("AI_SPARSE_URL", "http://127.0.0.1:8092/"))
    rerank_url: str = field(default_factory=lambda: os.environ.get("AI_RERANK_URL", "http://127.0.0.1:8091/"))
    embed_endpoint: str = field(default_factory=lambda: os.environ.get("AI_EMBED_ENDPOINT", "http://127.0.0.1:11434/api/embed"))
    embed_model: str = field(default_factory=lambda: os.environ.get("AI_EMBED_MODEL", "bge-m3"))
    rag_top_k: int = int(os.environ.get("AI_RAG_TOP_K", "6"))
    rag_rerank_k: int = int(os.environ.get("AI_RAG_RERANK_K", "24"))
    rag_max_context_chars: int = int(os.environ.get("AI_RAG_MAX_CHARS", "4000"))
    rag_timeout: float = float(os.environ.get("AI_RAG_TIMEOUT", "8"))

    # --- Memória persistente por projeto (colecção `ai_memory`, scoped). Reutiliza
    # o MESMO Qdrant + bge-m3 + reranker do RAG. NÃO é 2ª vector DB. ---
    memory_enabled: bool = field(default_factory=lambda: os.environ.get("AI_MEMORY", "1") != "0")
    memory_collection: str = field(default_factory=lambda: os.environ.get("AI_MEMORY_COLLECTION", "ai_memory"))
    memory_top_k: int = int(os.environ.get("AI_MEMORY_TOP_K", "6"))

    # --- Ingestão documental (Docling -> colecção `ai_documents`, scoped). Estado
    # local do ciclo de vida em state_root/documents/<project>.json. ---
    documents_enabled: bool = field(default_factory=lambda: os.environ.get("AI_DOCUMENTS", "1") != "0")
    documents_collection: str = field(default_factory=lambda: os.environ.get("AI_DOCUMENTS_COLLECTION", "ai_documents"))
    documents_top_k: int = int(os.environ.get("AI_DOCUMENTS_TOP_K", "6"))
    doc_parse_timeout: float = float(os.environ.get("AI_DOC_PARSE_TIMEOUT", "300"))

    # --- Skills procedurais (missão M15, colecção `ai_skills`, scoped). MESMO
    # Qdrant + bge-m3 + reranker de memory/RAG/documents — não é 2ª vector DB. ---
    skills_enabled: bool = field(default_factory=lambda: os.environ.get("AI_SKILLS", "1") != "0")
    skills_collection: str = field(default_factory=lambda: os.environ.get("AI_SKILLS_COLLECTION", "ai_skills"))
    skills_top_k: int = int(os.environ.get("AI_SKILLS_TOP_K", "3"))

    # --- Orçamento de contexto: memória + documentos + RAG entram com proveniência
    # individual, mas comprimidos e limitados. ---
    ctx_max_memory: int = int(os.environ.get("AI_CTX_MAX_MEMORY", "4"))
    ctx_max_documents: int = int(os.environ.get("AI_CTX_MAX_DOCS", "4"))
    ctx_max_total_chars: int = int(os.environ.get("AI_CTX_MAX_CHARS", "6000"))
    # orçamento GLOBAL do Context Compiler (missão M10 Fase 8), em tokens
    # estimados — separado de ctx_max_total_chars (que já limita CADA fonte
    # dentro de ContextProvider.gather()); este é o corte final por tiers.
    executive_context_budget_tokens: int = int(os.environ.get("AI_EXEC_CTX_BUDGET_TOKENS", "3000"))
    # TTL do snapshot do World Model (missão M11 Fase 3/13/24): evita repetir
    # os health checks de `ai doctor` a cada pergunta ("não fazer polling
    # excessivo"). Passado este tempo, snapshot() refresca antes de devolver.
    world_snapshot_ttl_seconds: float = float(os.environ.get("AI_WORLD_TTL_SECONDS", "30"))
    # missão M21: reserva de memória (GiB) subtraída ao headroom observado
    # (agent/resources.py) antes de comparar com memory_gb do catálogo —
    # nunca decide sozinho tratar "cabe exactamente" como seguro (o próprio
    # SO/Ollama/outros processos também precisam de margem). Único knob
    # novo desta missão ("avoid exposing dozens of tunables", brief) — a
    # reserva é o ÚNICO grau de liberdade; o resto (limiares LOW/MODERATE/
    # HIGH) fica fixo em agent/resources.py, não configurável.
    resource_headroom_reserve_gb: float = float(os.environ.get("AI_RESOURCE_HEADROOM_RESERVE_GB", "4"))

    # --- Remote Worker Plane (missão M22): primeira execução REMOTA real da
    # plataforma (UM790, exec_class=MEDIA). Desligado por omissão — nunca
    # activa sozinho após deploy (brief: "keep defaults REMOTE DISABLED").
    # Desligado: nenhuma ligação SSH, nenhum probing de worker, a tool nem
    # sequer é registada (ver agent/runtime.py). ---
    remote_execution_enabled: bool = field(default_factory=lambda: os.environ.get("AI_REMOTE_EXECUTION", "0") == "1")
    remote_worker_registry_path: str = field(default_factory=lambda: os.environ.get(
        "AI_REMOTE_WORKER_REGISTRY", str(Path.home() / "ai" / "remote_workers" / "registry.json")))
    remote_connect_timeout: float = float(os.environ.get("AI_REMOTE_CONNECT_TIMEOUT", "10"))
    remote_dispatch_timeout: float = float(os.environ.get("AI_REMOTE_DISPATCH_TIMEOUT", "300"))
    # --- M23: endurecimento do worker remoto. Ledger de replay (nunca 2º
    # ArtifactStore — só job_id+nonce+worker_id já consumidos), limiar de GC
    # (bem acima do pior caso possível: dispatch_timeout=300s / timeout do
    # wrapper=600s — 6h dá margem larga sem arriscar apagar um job activo) e
    # graça de cancelamento (SIGTERM -> confirmação -> SIGKILL). ---
    remote_ledger_path: str = field(default_factory=lambda: os.environ.get(
        "AI_REMOTE_LEDGER", str(Path.home() / "ai" / "state" / "remote_jobs" / "consumed.json")))
    remote_gc_max_age_s: float = float(os.environ.get("AI_REMOTE_GC_MAX_AGE_S", "21600"))
    remote_cancel_grace_s: float = float(os.environ.get("AI_REMOTE_CANCEL_GRACE_S", "5"))

    # --- MCP (Model Context Protocol). Transporte stdio real; servidores só são
    # expostos ao agente se `enabled` no overlay. Falha de MCP nunca derruba o agente. ---
    mcp_enabled: bool = field(default_factory=lambda: os.environ.get("AI_MCP", "1") != "0")
    mcp_registry_path: str = field(default_factory=lambda: os.environ.get("AI_MCP_REGISTRY", str(Path.home() / "ai" / "mcp" / "registry.json")))
    # isolamento por namespace PID (unshare --pid --kill-child): contém descendentes
    # que façam setsid/duplo-fork (o killpg sozinho não os apanha). Fallback gracioso
    # se unshare/userns indisponível. Pode ser desligado p/ servidores que não gostem de userns.
    mcp_isolate: bool = field(default_factory=lambda: os.environ.get("AI_MCP_ISOLATE", "1") != "0")

    def __post_init__(self):
        # coerção defensiva: aceitar strings nos campos de caminho
        self.state_root = Path(self.state_root).expanduser()

    def ensure(self) -> "AgentConfig":
        for p in (self.state_root, self.tasks_dir, self.logs_dir, self.checkpoints_dir):
            p.mkdir(parents=True, exist_ok=True)
        return self

    @property
    def tasks_dir(self) -> Path:
        return self.state_root / "tasks"

    @property
    def logs_dir(self) -> Path:
        return self.state_root / "logs"

    @property
    def checkpoints_dir(self) -> Path:
        return self.state_root / "checkpoints"

    @property
    def documents_dir(self) -> Path:
        return self.state_root / "documents"

    @property
    def projects_dir(self) -> Path:
        # raiz dos workspaces por projeto (artefactos + metadata). NÃO duplica
        # tasks/logs (globais por id) nem memória (Qdrant) nem manifestos de documentos.
        return self.state_root / "projects"

    @property
    def archive_dir(self) -> Path:
        return self.state_root / "tasks" / "archive"

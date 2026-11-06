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
    model_vision: str = field(default_factory=lambda: os.environ.get("AI_MODEL_VISION", "qwen3-vl:30b-a3b"))
    model_security: str = field(default_factory=lambda: os.environ.get("AI_MODEL_SECURITY", "cy4k:latest"))  # CyberStrike Q4_K: 100% GPU, 61 tok/s @ ctx 8192. Q6_K fica manual-only (OOM-kill no load)
    # M23.2: o slot MEDIA (AI_MODEL_MEDIA) saiu daqui com a geração de media —
    # era o endpoint do backend gerador (ComfyUI/stable-diffusion) e nenhum call site de
    # broker.decide() chegava a preenchê-lo. O que sobra de CONTENT resolve-se
    # por kind em ModelCatalog.model_name_for_content() (STT local, resto RETIRED).
    # "heavy" abstrai o raciocínio pesado; por omissão = geral local. Aponta ao
    # Qwen3-30B do UM790 via AI_MODEL_HEAVY quando a ponte estiver aberta.
    model_heavy: str = field(default_factory=lambda: os.environ.get("AI_MODEL_HEAVY", os.environ.get("AI_MODEL_GENERAL", "qwen3.6:35b-a3b")))
    # limites
    tool_timeout: int = int(os.environ.get("AI_TOOL_TIMEOUT", "120"))
    max_steps: int = int(os.environ.get("AI_MAX_STEPS", "36"))
    llm_timeout: int = int(os.environ.get("AI_LLM_TIMEOUT", "300"))
    # Fase 4: fronteira de inferência. Externo é deny-by-default; o operador
    # tem de autorizar explicitamente (config E env) e o pedido tem de declarar
    # privacy=external_allowed. O gateway aplica limites duros por pedido/task.
    llm_allow_external: bool = os.environ.get("AI_LLM_ALLOW_EXTERNAL", "0") == "1"
    gateway_max_input_tokens: int = int(os.environ.get("AI_GATEWAY_MAX_INPUT_TOKENS", "65536"))
    gateway_max_output_tokens: int = int(os.environ.get("AI_GATEWAY_MAX_OUTPUT_TOKENS", "8192"))
    gateway_max_total_tokens: int = int(os.environ.get("AI_GATEWAY_MAX_TOTAL_TOKENS", "500000"))
    gateway_max_calls: int = int(os.environ.get("AI_GATEWAY_MAX_CALLS", "200"))
    gateway_deadline_s: float = float(os.environ.get("AI_GATEWAY_DEADLINE_S", "300"))
    gateway_max_concurrency: int = int(os.environ.get("AI_GATEWAY_MAX_CONCURRENCY", "8"))
    gateway_max_per_model: int = int(os.environ.get("AI_GATEWAY_MAX_PER_MODEL", "4"))
    gateway_max_fallbacks: int = int(os.environ.get("AI_GATEWAY_MAX_FALLBACKS", "1"))
    gateway_evidence_path: Path | None = field(
        default_factory=lambda: (
            _env_path("AI_MODEL_EVIDENCE", Path()) if os.environ.get("AI_MODEL_EVIDENCE")
            else None
        )
    )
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
    # L5: delegação de folhas da hierarquia M28 a subtarefas paralelas da MESMA
    # task (agent/delegation.py). Opt-in: desligada, uma task hierárquica segue
    # byte-a-byte pelo _execute de sempre. `delegation_worker_gb` é a memória
    # que se reserva por worker ao limitar a concorrência (heurística: o modelo
    # já está residente e é partilhado; cada worker acrescenta KV cache/contexto).
    delegation_enabled: bool = field(default_factory=lambda: os.environ.get("AI_DELEGATION", "0") == "1")
    delegation_worker_gb: float = float(os.environ.get("AI_DELEGATION_WORKER_GB", "2"))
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

    # --- Resource Governor (agent/governor.py): admissão central entre
    # processos ANTES de cada chamada ao modelo local. AI_GOVERNOR=0 desliga
    # (diagnóstico). Orçamento None = MemTotal - reserva; a verificação viva
    # (MemAvailable, residentes, loads pendentes) aplica-se sempre. Slots = 1
    # medido (Ollama 0.35, n_slots=1 sem OLLAMA_NUM_PARALLEL). Prioridade:
    # critical | interactive | background (jobs desanexados = background).
    governor_enabled: bool = os.environ.get("AI_GOVERNOR", "1") != "0"
    governor_budget_gb: float | None = (float(os.environ["AI_GOV_BUDGET_GB"])
                                        if os.environ.get("AI_GOV_BUDGET_GB") else None)
    governor_model_slots: int = int(os.environ.get("AI_GOV_MODEL_SLOTS", "1"))
    governor_wait_s: float = float(os.environ.get("AI_GOV_WAIT_S", "300"))
    governor_priority: str = os.environ.get("AI_GOV_PRIORITY", "interactive")

    # --- Proactive Intelligence (missão M24). Quatro knobs, de propósito: os
    # limites por watch (cooldown, interval, max_triggers) vivem no próprio
    # watch, onde o operador os vê em `ai watch show`. Aqui ficam só os tectos
    # GLOBAIS, que um watch não pode subir, e o interruptor duro.
    # AI_PROACTIVE=0 é o kill-switch: `tick()` devolve imediatamente e nenhuma
    # observação é feita — mais forte do que a pausa persistida, que o operador
    # controla por `ai watch pause --all`. Com zero watches definidos, todo o
    # subsistema é inerte: não há thread, não há daemon, não há polling. ---
    proactive_enabled: bool = field(default_factory=lambda: os.environ.get("AI_PROACTIVE", "1") != "0")
    proactive_max_tasks_per_tick: int = int(os.environ.get("AI_PROACTIVE_MAX_PER_TICK", "3"))
    proactive_max_tasks_per_day: int = int(os.environ.get("AI_PROACTIVE_MAX_PER_DAY", "20"))

    # --- Remote Worker Plane (M22/M23/M23.1): RETIRADO na M23.2. As sete
    # variáveis AI_REMOTE_* (EXECUTION, WORKER_REGISTRY, CONNECT_TIMEOUT,
    # DISPATCH_TIMEOUT, LEDGER, GC_MAX_AGE_S, CANCEL_GRACE_S) deixaram de
    # existir com a geração de media, o único consumidor que alguma vez
    # tiveram. Não ficam deprecated: uma flag morta que o AgentConfig ainda
    # lê é exactamente o mecanismo por onde uma capacidade retirada volta a
    # aparecer por acidente. Defini-las no ambiente hoje não tem efeito
    # nenhum (tests/test_m23_2_media_retirement.py fixa esse invariante);
    # a implementação está em 518a00c e em archive/legacy-media-generation/. ---

    # --- MCP (Model Context Protocol). Transporte stdio real; servidores só são
    # expostos ao agente se `enabled` no overlay. Falha de MCP nunca derruba o agente. ---
    # Fase 5A: Knowledge Plane desligado por omissão. A flag só é lida da
    # configuração/ambiente; nunca de payloads, model hints ou conteúdo.
    knowledge_plane_enabled: bool = field(
        default_factory=lambda: os.environ.get("AI_KNOWLEDGE_PLANE", "0") == "1")
    mcp_enabled: bool = field(default_factory=lambda: os.environ.get("AI_MCP", "1") != "0")
    mcp_registry_path: str = field(default_factory=lambda: os.environ.get("AI_MCP_REGISTRY", str(Path.home() / "ai" / "mcp" / "registry.json")))
    # isolamento por namespace PID (unshare --pid --kill-child): contém descendentes
    # que façam setsid/duplo-fork (o killpg sozinho não os apanha). P0-B.1: o
    # McpManager exige este isolamento; `AI_MCP_ISOLATE=0` NÃO desliga o
    # isolamento — faz o manager recusar servidores MCP (fail-closed).
    mcp_isolate: bool = field(default_factory=lambda: os.environ.get("AI_MCP_ISOLATE", "1") != "0")

    # --- Ferramentas de segurança do host (missão M-A: bridge capability→tool).
    # Regista como ToolSpecs (risco declarado, argv directo, sem shell) as
    # ferramentas de segurança/OSINT JÁ instaladas no sistema — nunca instala
    # nada. AI_SECTOOLS=0 desliga todo o registo (kill-switch do operador); as
    # ferramentas continuam a existir no PATH como sempre estiveram.
    sectools_enabled: bool = field(default_factory=lambda: os.environ.get("AI_SECTOOLS", "1") != "0")

    # --- Investigação web (Objectivo 3). Preferir local/self-hosted: o motor de
    # pesquisa por omissão é um SearXNG local (o container `osint-searxng` em
    # 127.0.0.1:8888), nunca um fornecedor externo com chave. Desligado por
    # omissão (AI_WEB=0): as tools web são EXTERNAL e ficam na mesma gated pela
    # PolicyEngine via allow_external, mas o interruptor evita até registá-las
    # quando não há motor. O endpoint de pesquisa é CONFIÁVEL (operador define-o);
    # as páginas que ele devolve são CONTEÚDO NÃO CONFIÁVEL e passam todas pela
    # guarda SSRF/timeout/tecto de agent/webfetch.py. Sem chaves aqui: um motor
    # que exija segredo lê-o do ambiente no provider, nunca fica no código/estado.
    web_enabled: bool = field(default_factory=lambda: os.environ.get("AI_WEB", "0") == "1")
    searxng_url: str = field(default_factory=lambda: os.environ.get("AI_SEARXNG_URL", "http://127.0.0.1:8888"))
    web_timeout: float = float(os.environ.get("AI_WEB_TIMEOUT", "15"))
    web_max_bytes: int = int(os.environ.get("AI_WEB_MAX_BYTES", "2000000"))
    web_results: int = int(os.environ.get("AI_WEB_RESULTS", "5"))

    def __setattr__(self, name, value):
        if name == "state_root" and getattr(self, "_state_root_locked", False):
            raise AttributeError("state_root é imutável após a inicialização")
        object.__setattr__(self, name, value)

    def __post_init__(self):
        # coerção defensiva: aceitar strings nos campos de caminho
        self.state_root = Path(self.state_root).expanduser()
        # Fonte central para chamadas directas ao executor/WorkspaceSandbox.
        from .state_boundary import register_state_root
        register_state_root(self.state_root)
        # Impede que a configuração e a política efectiva fiquem divergentes.
        object.__setattr__(self, "_state_root_locked", True)

    def ensure(self) -> "AgentConfig":
        for p in (self.state_root, self.tasks_dir, self.logs_dir, self.checkpoints_dir,
                  self.state_root / "governor"):
            p.mkdir(parents=True, exist_ok=True)
        return self

    @property
    def workspace_roots(self) -> tuple[Path, ...]:
        """Raízes onde uma task pode ter o seu workspace (AUD-01).

        A lista é sempre explícita: `AI_WORKSPACE_ROOTS` ou, na falta dele,
        apenas o projecto `~/ai`. Uma configuração inválida falha fechada.
        """
        from .workspace_guard import roots_from_env
        return roots_from_env()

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
    def authorization_dir(self) -> Path:
        return self.state_root / "authorization"

    @property
    def authorization_key_path(self) -> Path:
        # Chave HMAC por instalação para assinar AuthorizationScope (L3). Fora do
        # JSON da task, 0600, criada à primeira utilização por authorization.scope_key.
        return self.authorization_dir / "scope.key"

    @property
    def documents_dir(self) -> Path:
        return self.state_root / "documents"

    @property
    def research_store_path(self) -> Path:
        """M25: objectivos de investigação contínua + registo de fontes já
        vistas (desduplicação e saturação entre ciclos). Um JSON atómico dentro
        do state_root — evidência e claims continuam onde sempre estiveram, em
        task.context['epistemic'], e o conhecimento validado na memória
        governada. Isto não é uma terceira base de dados: é o índice que faz um
        objectivo saber o que já viu."""
        return self.state_root / "research" / "objectives.json"

    @property
    def watch_store_path(self) -> Path:
        """M24: definições + estado observacional dos watches. Um único JSON
        atómico dentro do state_root já existente — a persistência que faz um
        watch sobreviver a restart é a mesma que guarda tasks e artefactos."""
        return self.state_root / "watches" / "watches.json"

    @property
    def world_model_path(self) -> Path:
        """M27: entidades + relações + atributos, com proveniência e validade
        temporal. Um JSON atómico dentro do state_root, pelas mesmas razões de
        research_store_path/watch_store_path — e explicitamente NÃO uma base de
        dados de grafos: as consultas reais são de 1-2 saltos sobre escala
        pessoal, e índices invertidos em memória resolvem-nas em O(grau).

        Não duplica nada: guarda referências a identidades que já existem
        (project_id, artifact_id, document_id, source_id, skill_id), nunca o
        conteúdo delas."""
        return self.state_root / "world" / "entities.json"

    @property
    def decision_policy_path(self) -> Path:
        """M30: policies de decisão versionadas, com o histórico completo de
        candidatas, activações e reversões. Um JSON atómico dentro do
        state_root, pelas mesmas razões de world_model_path/watch_store_path.

        Não é uma segunda memória de desfechos: os desfechos continuam no
        MemoryStore de M20 e isto guarda apenas as DECISÕES tomadas sobre
        eles, com referência às tasks que as sustentam."""
        return self.state_root / "policies" / "decisions.json"

    @property
    def evolution_path(self) -> Path:
        """M31: propostas de evolução, com o histórico completo de rejeições,
        sombras, activações e reversões. Mesmo JSON atómico dentro do
        state_root, pelas mesmas razões de decision_policy_path.

        Não é uma terceira memória: os desfechos continuam no MemoryStore, as
        decisões em `policies/decisions.json`, e isto guarda apenas as
        ALTERAÇÕES DE MECANISMO propostas sobre uns e outras."""
        return self.state_root / "evolution" / "proposals.json"

    @property
    def experiments_path(self) -> Path:
        """M32: experiências controladas — atribuição, desfechos por braço,
        conclusão e afirmação causal.

        Separado de `evolution_path` de propósito: uma proposta é uma
        hipótese sobre o mecanismo, uma experiência é o desenho que a testa.
        Guardá-las no mesmo ficheiro convidava a que uma se reescrevesse a
        partir da outra, que é exactamente o que §21 proíbe."""
        return self.state_root / "experiments" / "experiments.json"

    @property
    def knowledge_dir(self) -> Path:
        return self.state_root / "knowledge"

    @property
    def knowledge_db_path(self) -> Path:
        return self.knowledge_dir / "knowledge.db"

    @property
    def knowledge_key_path(self) -> Path:
        # Chave HMAC do Knowledge Plane, separada da chave de AuthorizationScope
        # e fora do diretório da base que autentica.
        return self.authorization_dir / "knowledge.key"

    @property
    def knowledge_audit_head_path(self) -> Path:
        # Âncora externa da cauda do AuditLog: detecta remoção dos últimos
        # eventos, que uma hash-chain sozinha não detectaria. Fica no mesmo
        # diretório protegido da chave, não na base.
        return self.authorization_dir / "knowledge.audit.head"

    @property
    def projects_dir(self) -> Path:
        # raiz dos workspaces por projeto (artefactos + metadata). NÃO duplica
        # tasks/logs (globais por id) nem memória (Qdrant) nem manifestos de documentos.
        return self.state_root / "projects"

    @property
    def archive_dir(self) -> Path:
        return self.state_root / "tasks" / "archive"

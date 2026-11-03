"""LUNA WORLD MODEL (missão M11): o que existe, o que pode fazer, onde
existe, o que está disponível agora — para o Executive (agent/executive.py)
raciocinar sobre o ambiente sem depender de texto livre.

Informa, nunca autoriza (Fase 17): PolicyEngine/Broker/TaskManager/Tool
Registry continuam soberanos — nenhuma função aqui decide ALLOW/DENY, escolhe
modelo, ou compõe equipa. É uma camada de LEITURA sobre fontes que já
existem:
  - agent/doctor.py::run_checks()  → health checks reais (LLM/EMBED/QDRANT/
    SPARSE/RERANK/TUNEL), o MESMO mecanismo do `ai doctor`, nunca reimplementado.
  - agent/catalog.py::ModelCatalog → MODEL-CATALOG.json, fonte única de
    metadata de modelos (capabilities/status/node).
  - Tool Registry combinado (agent/tools.py + agent/mcp), já fundido por
    build_combined_registry() em runtime.py — só uma vista de leitura.
  - Task.project/Task.artifact_ids/Task.working_directory — já resolvidos por
    agent/context.py::default_project_id() e agent/artifacts.py::ArtifactStore.

Nunca um segundo catálogo, segundo tool registry, ou segunda base de
conhecimento (auditoria M11 Fase 0). Estado efémero, com proveniência e
frescura em cada facto; NUNCA escreve em agent/memory.py — World State
("UM790 está online") não é Memory ("este projecto usa Python"), mesma
fronteira que a M10 já estabeleceu entre Cognitive State e Memory (Fase 2).

Estado de recursos (missão M21): `MachineState.resources` observa
agent/resources.py::read_local_resources() SÓ para a máquina local
("LAPTOP") — dentro do MESMO ciclo READ→CACHE→USE→EXPIRE desta função
(`snapshot()`), nunca um segundo poller. UM790 não tem sonda viva (nenhuma
infra de execução remota ligada nesta missão — ver
docs/LUNA-RESOURCE-AWARE-DISTRIBUTED.md); o seu `resources` fica None
(UNKNOWN), nunca inferido do estado dos serviços de conhecimento que já
reporta (QDRANT/SPARSE/RERANK são saúde de serviço, não headroom)."""
from __future__ import annotations

import time
from dataclasses import asdict, dataclass, field
from typing import Any

AVAILABILITY = ("AVAILABLE", "DEGRADED", "UNAVAILABLE", "UNKNOWN")

# serviço -> máquina que o hospeda (agent/config.py: LLM/EMBED correm no
# portátil; QDRANT/SPARSE/RERANK no UM790 via túnel SSH — comentário em
# config.py:53). Único ponto de mapeamento; não inferido de outra forma.
_MACHINE_SERVICES = {"LAPTOP": ("LLM", "EMBED"), "UM790": ("QDRANT", "SPARSE", "RERANK", "TUNEL")}

# Aliases de AMBIENTE para os serviços acima (Fase 5I): o nome por que um
# serviço é conhecido no mundo real difere do rótulo interno. O daemon
# `ollama` É o serviço "LLM" (doctor sonda o seu endpoint `/api/tags`); o
# modelo `bge-m3` é o serviço "EMBED". Facto de ambiente, não texto do modelo
# nem excepção a um caso de benchmark; é READ-ONLY (resolve um nome, não
# autoriza nada — ver `agent/service_state_qa.resolve_service`). Único ponto de
# mapeamento alias->serviço, pela mesma razão que `_MACHINE_SERVICES` o é.
SERVICE_ALIASES = {
    "ollama": "LLM", "ollama-server": "LLM", "llama": "LLM",
    "bge-m3": "EMBED", "bge": "EMBED", "embeddings": "EMBED",
    "tunnel": "TUNEL", "túnel": "TUNEL", "tunel": "TUNEL",
}


@dataclass
class ServiceState:
    id: str
    state: str          # OK|WARN|FAIL (agent/doctor.py::Check.state)
    detail: str
    source: str          # proveniência (Fase 4): nunca inferência tratada como facto
    observed_at: float

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class MachineState:
    id: str              # "LAPTOP" | "UM790"
    availability: str     # ver AVAILABILITY — reflecte os serviços que hospeda,
                          # não "a máquina responde a ping" (não verificado aqui)
    services: list[str] = field(default_factory=list)
    source: str = "doctor"
    observed_at: float = 0.0
    # M21: None = UNKNOWN (sem sonda para esta máquina — ver docstring do
    # módulo). Nunca confundido com ResourceState(available=False), que
    # significa "sonda correu mas falhou" — aqui nem sequer há sonda.
    resources: Any = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)  # asdict() já recursa em ResourceState (dataclass)


@dataclass
class WorldSnapshot:
    services: dict[str, ServiceState] = field(default_factory=dict)
    machines: dict[str, MachineState] = field(default_factory=dict)
    installed_models: list[str] = field(default_factory=list)
    observed_at: float = 0.0
    stale_after: float = 30.0

    def is_stale(self, *, now: float | None = None) -> bool:
        """Fase 13: nunca finge que uma observação antiga é garantia actual."""
        now = time.time() if now is None else now
        return (now - self.observed_at) > self.stale_after

    def to_dict(self) -> dict[str, Any]:
        return {
            "services": {k: v.to_dict() for k, v in self.services.items()},
            "machines": {k: v.to_dict() for k, v in self.machines.items()},
            "installed_models": list(self.installed_models),
            "observed_at": self.observed_at,
            "stale_after": self.stale_after,
            "stale": self.is_stale(),
        }


_cache: WorldSnapshot | None = None


def _machine_availability(services: dict[str, ServiceState], service_ids: tuple[str, ...]) -> str:
    present = [s for s in service_ids if s in services]
    if not present:
        return "UNKNOWN"
    if any(services[s].state == "FAIL" for s in present):
        return "UNAVAILABLE"
    if any(services[s].state == "WARN" for s in present):
        return "DEGRADED"
    return "AVAILABLE"


def snapshot(config, *, force_refresh: bool = False) -> WorldSnapshot:
    """Fase 3/8/9/13/24: uma observação do mundo, em cache com TTL
    (`config.world_snapshot_ttl_seconds`) — nunca um health check por
    pergunta ("não fazer polling excessivo", Fase 8/24). Reusa
    agent/doctor.py::run_checks() (health checks) e installed_models()
    (lista de modelos — uma segunda chamada a /api/tags, ver docstring de
    installed_models(), aceite porque é bounded pelo TTL); nunca reimplementa
    HTTP checks próprios."""
    global _cache
    now = time.time()
    if not force_refresh and _cache is not None and not _cache.is_stale(now=now):
        return _cache
    from .doctor import run_checks, installed_models
    from .knowledge import redact_secrets
    from .resources import read_local_resources
    checks = run_checks(config)
    # Fase 21 (privacy): o snapshot fica em cache no processo e pode acabar
    # em --verbose/logs — mesma redacção defensiva que a M10 já aplicou ao
    # goal do Executive, aqui para o detail de cada Check (nunca deveria ter
    # segredos, mas é uma NOVA superfície de exibição/cache; redacção é
    # barata e nunca faz mal).
    services = {c.name: ServiceState(id=c.name, state=c.state, detail=redact_secrets(c.detail),
                                     source="doctor", observed_at=now)
               for c in checks}
    # M21: só a máquina local tem sonda de recursos (agent/resources.py);
    # UM790 fica resources=None (UNKNOWN) — ver docstring do módulo.
    local_resources = read_local_resources(working_directory=str(getattr(config, "state_root", ".")))
    machines = {mid: MachineState(id=mid, availability=_machine_availability(services, svc_ids),
                                  services=[s for s in svc_ids if s in services],
                                  source="doctor", observed_at=now,
                                  resources=local_resources if mid == "LAPTOP" else None)
               for mid, svc_ids in _MACHINE_SERVICES.items()}
    snap = WorldSnapshot(services=services, machines=machines,
                         installed_models=installed_models(config), observed_at=now,
                         stale_after=getattr(config, "world_snapshot_ttl_seconds", 30.0))
    _cache = snap
    return snap


def reset_cache() -> None:
    """Só para testes — força a próxima snapshot() a observar de novo."""
    global _cache
    _cache = None


def capability_providers(capability: str, snap: WorldSnapshot, *, catalog=None) -> dict:
    """Fase 5/7/10: separa CAPABLE (existe no MODEL-CATALOG para esta
    capability) de AVAILABLE (está instalado no Ollama local agora, cruzado
    com `snap.installed_models`) — gap confirmado na auditoria M11 Fase 0:
    o broker nunca faz esta separação, decide só com metadata estática.
    Não decide qual usar (isso continua em agent/broker.py::decide()); só
    informa. `consistent=False` sinaliza uma contradição real (Fase 19): o
    catálogo declara este modelo PRIMARY (deveria ser o escolhido por
    omissão) mas não está instalado — declarado vs observado diverge."""
    from .catalog import ModelCatalog
    cat = catalog or ModelCatalog()
    cap = capability.upper()
    providers = []
    for m in cat.models:
        if cap not in [c.upper() for c in m["capabilities"]]:
            continue
        installed = any(m["id"].split(":")[0] in name for name in snap.installed_models)
        inconsistent = m["status"] == "PRIMARY" and not installed
        providers.append({
            "id": m["id"], "node": m["node"], "status": m["status"],
            "capable": True, "available": installed, "consistent": not inconsistent,
            "source": "MODEL-CATALOG+doctor",
        })
    return {
        "capability": cap, "providers": providers,
        "any_available": any(p["available"] for p in providers),
        "has_contradiction": any(not p["consistent"] for p in providers),
    }


def tool_availability(registry: dict) -> dict:
    """Fase 11: vista de leitura sobre o Tool Registry combinado já existente
    (agent/tools.py::build_registry() + agent/mcp, fundidos por
    build_combined_registry() em runtime.py) — não cria uma segunda
    ToolSpec. Local = sempre disponível (código no próprio processo); MCP =
    'existe no registo combinado' (o registo já fez fallback best-effort se
    o servidor falhou ao descobrir — ver agent/mcp/toolprovider.py); saber
    se um MCP responde MESMO agora é `McpManager.health()`, fora daqui
    (seria I/O por tool a cada pergunta ao World Model)."""
    tools = {}
    for name, spec in registry.items():
        risk = spec.risk_level.value if hasattr(spec.risk_level, "value") else str(spec.risk_level)
        tools[name] = {"risk": risk, "source": "mcp" if spec.mcp_id else "local"}
    return tools


def project_state(task) -> dict:
    """Fase 12: vista de leitura sobre project/artefactos já resolvidos —
    default_project_id() (agent/context.py) e ArtifactStore
    (agent/artifacts.py). Nunca indexa ficheiros novos; só resume o que já
    está no próprio Task."""
    ctx = task.context if isinstance(task.context, dict) else {}
    return {
        "project_id": task.project,
        "workspace": task.working_directory,
        "artifact_ids": list(task.artifact_ids or []),
        "active_job": bool(ctx.get("job")),
    }

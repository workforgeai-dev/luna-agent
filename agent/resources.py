"""LUNA RESOURCE PROBING (missão M21): a MENOR camada possível de observação
de recursos LOCAIS — nunca um scheduler, nunca telemetria contínua, nunca um
segundo cache (agent/world.py reusa o snapshot daqui dentro do MESMO TTL de
`world_snapshot_ttl_seconds`, nunca um novo). stdlib apenas: os.getloadavg()
(Linux), `/proc/meminfo` (parse manual, só os dois campos que interessam),
shutil.disk_usage() — sem psutil, sem dependência nova (revisita a
limitação assumida em docs/LUNA-WORLD-MODEL.md, secção "Resource state
(Fase 8)", mas só resolve CPU/memória/disco LOCAIS; ver LIMITATIONS em
docs/LUNA-RESOURCE-AWARE-DISTRIBUTED.md para o resto).

Memória unificada: esta máquina (AMD Strix Halo / Radeon 8060S) partilha RAM
entre CPU e GPU — não há um contador de VRAM separado a ler sem uma
dependência específica de vendor (rocm-smi), que este módulo explicitamente
NÃO adiciona (brief M21: "avoid brittle vendor-specific assumptions"). Por
isso `memory_available_gb` é headroom PARTILHADO — nunca finge que CPU e GPU
têm memórias independentes.

Só observa quando chamado — READ→CACHE→USE→EXPIRE é responsabilidade de
agent/world.py; este módulo nunca faz polling sozinho."""
from __future__ import annotations

import os
import shutil
from dataclasses import asdict, dataclass
from typing import Optional

# categorias GROSSEIRAS (brief M21: medição exacta de necessidade de recurso
# por task nem sempre é possível — usar categorias, nunca inventar um número
# exacto de GB por task). Consumidas por agent/broker.py.
REQUIREMENT_CLASS = ("LOW", "MODERATE", "HIGH")

# headroom mínimo (GiB de memória DISPONÍVEL, não total) considerado
# suficiente para arrancar uma task dessa classe nesta máquina de memória
# unificada. Conservador de propósito — o objectivo nunca é maximizar
# utilização (brief, CRITICAL CONSTRAINT final).
_MIN_HEADROOM_GB = {"LOW": 2.0, "MODERATE": 6.0, "HIGH": 16.0}


@dataclass
class ResourceState:
    """UMA observação local, nunca uma série temporal. `available=False`
    significa que a leitura falhou (SO sem os.getloadavg, /proc
    inacessível) — nesse caso os campos numéricos ficam None e quem chama
    trata isso como UNKNOWN, nunca como "zero recursos" (inventar escassez
    é tão errado quanto inventar abundância)."""
    available: bool
    cpu_count: Optional[int] = None
    load1: Optional[float] = None
    memory_total_gb: Optional[float] = None
    memory_available_gb: Optional[float] = None
    disk_free_gb: Optional[float] = None
    source: str = "resources:local"

    def to_dict(self) -> dict:
        return asdict(self)

    def requirement_class_fits(self, req_class: str) -> Optional[bool]:
        """None = UNKNOWN (sem leitura fiável de memória) — NUNCA tratado
        como "cabe" nem "não cabe" por quem chama (ver agent/broker.py:
        UNKNOWN nunca vira nem hard-pass nem hard-fail silencioso)."""
        if self.memory_available_gb is None or req_class not in _MIN_HEADROOM_GB:
            return None
        return self.memory_available_gb >= _MIN_HEADROOM_GB[req_class]


def _read_meminfo() -> Optional[tuple[float, float]]:
    """(total_gb, available_gb) a partir de `/proc/meminfo` — usa
    MemAvailable (não MemFree): já contabiliza cache/buffers reclamáveis,
    exactamente para isto (o próprio kernel documenta MemAvailable como a
    estimativa de memória utilizável sem swap), evitando subestimar
    headroom real."""
    try:
        values: dict[str, int] = {}
        with open("/proc/meminfo", "r", encoding="ascii") as fh:
            for line in fh:
                if line.startswith(("MemTotal:", "MemAvailable:")):
                    key, rest = line.split(":", 1)
                    values[key] = int(rest.strip().split()[0])
        if "MemTotal" not in values or "MemAvailable" not in values:
            return None
        return values["MemTotal"] / (1024 ** 2), values["MemAvailable"] / (1024 ** 2)
    except (OSError, ValueError):
        return None


def read_local_resources(*, working_directory: str = ".") -> ResourceState:
    """Única função de I/O deste módulo — chamada por agent/world.py::
    snapshot() dentro do MESMO ciclo de cache TTL. Nunca chamada
    directamente por quem decide placement (isso é sempre via
    WorldSnapshot, para herdar frescura/proveniência/TTL)."""
    cpu_count = os.cpu_count()
    try:
        load1 = os.getloadavg()[0]
    except (OSError, AttributeError):
        load1 = None
    mem = _read_meminfo()
    try:
        disk_free_gb = shutil.disk_usage(working_directory).free / (1024 ** 3)
    except OSError:
        disk_free_gb = None
    if mem is None and load1 is None and disk_free_gb is None:
        return ResourceState(available=False)
    total_gb, avail_gb = mem if mem is not None else (None, None)
    return ResourceState(
        available=True, cpu_count=cpu_count, load1=load1,
        memory_total_gb=total_gb, memory_available_gb=avail_gb,
        disk_free_gb=disk_free_gb,
    )

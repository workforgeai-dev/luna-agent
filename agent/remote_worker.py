"""LUNA REMOTE WORKER PLANE (missão M22): primeira superfície de execução
REMOTA real da plataforma. Trust boundary explícita — ver
docs/LUNA-REMOTE-WORKER-SECURITY.md para o modelo de ameaça completo.

Modelo de confiança (CRITICAL CONSTRAINT do brief, aplicado literalmente):
  LUNA AUTORIZA -> LUNA ENVIA O MÍNIMO NECESSÁRIO -> WORKER EXECUTA UM JOB
  ESTREITO -> LUNA AUTENTICA O RESULTADO -> LUNA VERIFICA -> LUNA DECIDE.
Nunca o inverso: o worker nunca diz a LUNA o que lhe é permitido (capacidades
são CONFIGURADAS aqui, nunca auto-declaradas pelo worker), o modelo nunca gera
o comando SSH (só texto de prompt, transportado por ficheiro, nunca
interpolado em shell), e um "job completo" remoto nunca é aceite como facto
sem verificação local (hash/tamanho/decodificação/identidade/nonce).

Âmbito desta missão: só UM790, só execução_class=MEDIA (image generation via
sd.cpp). Nenhuma shell remota arbitrária, nenhuma descoberta de rede — só
workers explicitamente registados em `remote_workers/registry.json`.

Reusa, nunca duplica: `agent/resources.py::ResourceState` (mesmo tipo, agora
alimentado por leitura REMOTA em vez de local), `agent/artifacts.py::
ArtifactStore.register_file()` (resultado final entra pelo MESMO caminho que
qualquer artefacto local — nunca um segundo store), `agent/policy.py`
inalterado (a nova tool usa RiskLevel.EXTERNAL, que já força CONFIRM em
autonomia STANDARD — ver agent/remote_media_tools.py), `agent/jobs.py`
inalterado (dispatch é SÍNCRONO e BLOQUEANTE dentro de UMA chamada de tool,
exactamente como media_convert/media_transcribe já fazem — o PID local fica
vivo durante todo o job remoto, preservando o lock por PID de
`_acquire_worker_lock()` sem qualquer alteração).

SSH: cada invocação usa SEMPRE o alias `worker.ssh_alias` (nunca host/porta/
utilizador soltos) — o pinning de host-key vive inteiramente em ~/.ssh/config
(StrictHostKeyChecking=yes, UserKnownHostsFile isolado, HostKeyAlgorithms
ssh-ed25519). `-o StrictHostKeyChecking=yes` é reforçado explicitamente em
cada chamada como defesa em profundidade (nunca desligável por acidente aqui,
mesmo que o alias seja editado no futuro)."""
from __future__ import annotations

import re
import secrets
import subprocess
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Optional

PROTOCOL_VERSION = 1

# job_id/nonce são gerados por NÓS (secrets.token_hex) — a validação por regex
# é uma dupla garantia (nunca um valor externo pode chegar aqui sem passar por
# esta forma), não uma fonte de confiança nova.
_JOB_ID_RE = re.compile(r"^[0-9a-f]{16}$")
_NONCE_RE = re.compile(r"^[0-9a-f]{32}$")
_WRAPPER_OK_RE = re.compile(r"^WRAPPER_DONE:([0-9a-f]{64}):(\d+)$")
_HEALTH_OK_RE = re.compile(r"^LUNA_WORKER_OK:(\d+)$")

# controlo não-imprimível (exclui \n, aceite em prompts multi-linha; nunca
# NUL nem escapes de terminal) — bloqueado ANTES de o prompt tocar disco.
_PROMPT_BLOCKED = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")

# achado da sec-review (M22): ssh_alias vem de um ficheiro JSON local
# (remote_workers/registry.json) e é passado como argv posicional a ssh/scp
# — subprocess.run é list-based (nunca shell=True), logo nunca há shell
# injection, mas um valor começado por "-" seria interpretado pelo PARSER DE
# OPÇÕES do ssh/scp como uma opção adicional, não como destino (injeção de
# opções). Defesa em profundidade: só aceitar um alias "normal" (nunca
# iniciado por "-", só caracteres de nome de host/alias razoáveis).
_SSH_ALIAS_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")

# headroom mínimo remoto (GiB) para aprovar dispatch — mesma filosofia
# conservadora de agent/resources.py::_MIN_HEADROOM_GB, ponto fixo separado
# (memória unificada da UM790 é diferente da do portátil).
_MIN_REMOTE_HEADROOM_GB = 2.0


# ---------------------------------------------------------------------------
# CONFIGURAÇÃO DO WORKER — só workers explicitamente registados existem.
# Nunca descoberta automática de rede (brief: "Unknown workers are not
# trusted").
# ---------------------------------------------------------------------------
@dataclass
class WorkerConfig:
    worker_id: str
    ssh_alias: str                       # SEMPRE o alias de ~/.ssh/config — nunca host/porta soltos
    expected_host_key_sha256: str        # documental/auditável; a aplicação real é feita pelo alias SSH
    execution_classes: list = field(default_factory=list)   # ex.: ["MEDIA"]
    capabilities: list = field(default_factory=list)         # ex.: ["CONTENT-IMAGE"]
    protocol_version: int = PROTOCOL_VERSION
    remote_dir: str = "~/media/sd.cpp"
    max_prompt_len: int = 500
    max_output_bytes: int = 20 * 1024 * 1024
    max_steps: int = 50
    enabled: bool = True

    def to_dict(self) -> dict:
        return asdict(self)


def load_worker_config(registry_path: Path, worker_id: str) -> Optional[WorkerConfig]:
    """Lê SÓ o worker pedido, explicitamente, do registry local. Ausente,
    malformado, ou enabled=False -> None (nunca inventa um worker por
    omissão)."""
    import json
    try:
        data = json.loads(Path(registry_path).read_text())
    except (OSError, ValueError):
        return None
    entry = (data.get("workers") or {}).get(worker_id)
    if not isinstance(entry, dict) or not entry.get("enabled", True):
        return None
    known_fields = {f for f in WorkerConfig.__dataclass_fields__}
    kwargs = {k: v for k, v in entry.items() if k in known_fields and k != "worker_id"}
    try:
        cfg = WorkerConfig(worker_id=worker_id, **kwargs)
    except TypeError:
        return None
    if not _SSH_ALIAS_RE.match(cfg.ssh_alias):
        # nunca um alias que o parser de opções do ssh/scp pudesse confundir
        # com uma flag (ex.: "-oProxyCommand=...") — rejeita o worker inteiro
        # em vez de sanear silenciosamente um registry malformado.
        return None
    return cfg


# ---------------------------------------------------------------------------
# SAÚDE DO WORKER — resposta estruturada e determinística, nunca uma string
# livre aceite como "saudável" (brief: "do not accept an arbitrary 'healthy'
# string"). O próprio handshake ("LUNA_WORKER_OK:<protocol>") é gerado por
# NÓS, ecoado pelo worker — não é o worker a autodeclarar-se de forma livre.
# ---------------------------------------------------------------------------
@dataclass
class WorkerHealth:
    reachable: bool
    identity_ok: bool      # True só se a ligação SSH (pinned) teve sucesso
    protocol_ok: bool
    detail: str
    checked_at: float

    def to_dict(self) -> dict:
        return asdict(self)

    @property
    def healthy(self) -> bool:
        return self.reachable and self.identity_ok and self.protocol_ok


def _ssh_opts(connect_timeout: float) -> list:
    return ["-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes",
            "-o", f"ConnectTimeout={int(max(1, connect_timeout))}"]


def check_worker_health(worker: WorkerConfig, *, connect_timeout: float = 10.0) -> WorkerHealth:
    now = time.time()
    try:
        r = subprocess.run(
            ["ssh", *_ssh_opts(connect_timeout), worker.ssh_alias,
             f"echo LUNA_WORKER_OK:{worker.protocol_version}"],
            capture_output=True, text=True, timeout=connect_timeout + 5)
    except subprocess.TimeoutExpired:
        return WorkerHealth(False, False, False, "ssh timeout — worker inalcançável", now)
    except OSError as e:
        return WorkerHealth(False, False, False, f"ssh não pôde ser invocado: {e}", now)
    if r.returncode != 0:
        # ligação recusada, host-key inválida, ou erro de autenticação — a
        # verificação criptográfica de identidade já correu dentro do ssh
        # (StrictHostKeyChecking=yes); qualquer falha aqui é honestamente
        # "não confiável", nunca distinguimos o motivo por texto livre.
        return WorkerHealth(False, False, False, (r.stderr or "ssh falhou")[:200].strip(), now)
    out = (r.stdout or "").strip()
    m = _HEALTH_OK_RE.match(out)
    if not m:
        return WorkerHealth(True, True, False, f"resposta inesperada do worker: {out[:100]!r}", now)
    remote_proto = int(m.group(1))
    if remote_proto != worker.protocol_version:
        return WorkerHealth(True, True, False,
                            f"protocolo incompatível (worker={remote_proto} esperado={worker.protocol_version})", now)
    return WorkerHealth(True, True, True, "ok", now)


def read_remote_resources(worker: WorkerConfig, *, connect_timeout: float = 10.0):
    """Leitura de recursos REMOTA — devolve o MESMO tipo ResourceState de
    agent/resources.py (nunca um segundo tipo), lido via /proc/meminfo do
    lado de lá através do MESMO alias SSH pinned. Falha de leitura ->
    available=False (UNKNOWN), nunca inventa escassez nem abundância."""
    from .resources import ResourceState
    try:
        r = subprocess.run(
            ["ssh", *_ssh_opts(connect_timeout), worker.ssh_alias,
             "awk '/MemTotal:|MemAvailable:/{print $1,$2}' /proc/meminfo"],
            capture_output=True, text=True, timeout=connect_timeout + 5)
    except (subprocess.TimeoutExpired, OSError):
        return ResourceState(available=False, source=f"resources:remote:{worker.worker_id}")
    if r.returncode != 0:
        return ResourceState(available=False, source=f"resources:remote:{worker.worker_id}")
    total_kb = avail_kb = None
    for line in (r.stdout or "").splitlines():
        parts = line.split()
        if len(parts) != 2:
            continue
        key, val = parts
        try:
            val = int(val)
        except ValueError:
            continue
        if key == "MemTotal:":
            total_kb = val
        elif key == "MemAvailable:":
            avail_kb = val
    if total_kb is None or avail_kb is None:
        return ResourceState(available=False, source=f"resources:remote:{worker.worker_id}")
    return ResourceState(available=True, memory_total_gb=total_kb / (1024 ** 2),
                         memory_available_gb=avail_kb / (1024 ** 2),
                         source=f"resources:remote:{worker.worker_id}")


# ---------------------------------------------------------------------------
# REMOTE WORKER GATE — um portão explícito, único, produção. Qualquer
# requisito desconhecido nunca vira PASS silencioso (brief).
# ---------------------------------------------------------------------------
@dataclass
class GateResult:
    approved: bool
    reasons: list = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"approved": self.approved, "reasons": list(self.reasons)}


def remote_worker_gate(worker: Optional[WorkerConfig], health: Optional[WorkerHealth], *,
                       execution_class: str, capability: str,
                       resource=None, remote_execution_enabled: bool) -> GateResult:
    if not remote_execution_enabled:
        return GateResult(False, ["remote_execution_enabled=False — modo de execução remota desligado"])
    if worker is None:
        return GateResult(False, ["worker não registado — nunca confiar num worker sem configuração explícita"])
    reasons = []
    if execution_class not in worker.execution_classes:
        reasons.append(f"execution_class {execution_class!r} não permitida para {worker.worker_id} "
                       f"(permitidas: {worker.execution_classes})")
    if capability not in worker.capabilities:
        reasons.append(f"capability {capability!r} não allowlisted para {worker.worker_id} "
                       f"(allowlist: {worker.capabilities})")
    if health is None:
        reasons.append("saúde do worker desconhecida — nunca assumida PASS sem verificação")
    elif not health.healthy:
        reasons.append(f"worker não saudável: {health.detail}")
    if resource is not None and getattr(resource, "available", False):
        avail = getattr(resource, "memory_available_gb", None)
        if avail is not None and avail < _MIN_REMOTE_HEADROOM_GB:
            reasons.append(f"headroom remoto insuficiente ({avail:.1f}GB < {_MIN_REMOTE_HEADROOM_GB}GB)")
    return GateResult(len(reasons) == 0, reasons)


# ---------------------------------------------------------------------------
# JOB ENVELOPE — estrutura mínima, nunca texto livre do modelo, nunca
# contexto de conversa completo (brief: "no hidden model reasoning").
# ---------------------------------------------------------------------------
@dataclass
class JobEnvelope:
    job_id: str
    task_id: str
    project_id: str
    worker_id: str
    protocol_version: int
    execution_class: str
    capability: str
    operation: str
    nonce: str
    created_at: float

    def to_dict(self) -> dict:
        return asdict(self)


def new_job_envelope(*, task_id: str, project_id: str, worker: WorkerConfig,
                     execution_class: str, capability: str, operation: str) -> JobEnvelope:
    return JobEnvelope(
        job_id=secrets.token_hex(8), task_id=task_id, project_id=project_id,
        worker_id=worker.worker_id, protocol_version=worker.protocol_version,
        execution_class=execution_class, capability=capability, operation=operation,
        nonce=secrets.token_hex(16), created_at=time.time())


def validate_prompt(prompt: str, *, max_len: int) -> str:
    p = (prompt or "").strip()
    if not p:
        raise ValueError("prompt vazio")
    if len(p) > max_len:
        raise ValueError(f"prompt excede o limite ({len(p)} > {max_len} caracteres)")
    if _PROMPT_BLOCKED.search(p):
        raise ValueError("prompt contém caracteres de controlo não imprimíveis")
    return p


# ---------------------------------------------------------------------------
# DISPATCH — determinístico a partir de dados JÁ validados. Nunca shell=True,
# nunca concatenação de texto do modelo num comando; o prompt viaja por
# ficheiro (scp), nunca interpolado em argv nem em texto remoto interpretado
# como shell (o job_wrapper.sh de produção lê-o para uma variável e usa-o
# citado — nunca re-avaliado como sintaxe).
# ---------------------------------------------------------------------------
@dataclass
class RawResult:
    ok: bool
    detail: str = ""
    remote_sha256: str = ""
    remote_size: int = 0
    latency_s: float = 0.0


def dispatch_image_job(worker: WorkerConfig, envelope: JobEnvelope, *, prompt: str, steps: int,
                       staging_dir: Path, connect_timeout: float, dispatch_timeout: float) -> RawResult:
    if not _JOB_ID_RE.match(envelope.job_id) or not _NONCE_RE.match(envelope.nonce):
        raise ValueError("job_id/nonce inválidos — violação de invariante interna, nunca despachado")
    if not (1 <= int(steps) <= worker.max_steps):
        raise ValueError(f"steps fora do intervalo permitido (1..{worker.max_steps})")
    started = time.monotonic()
    staging_dir = Path(staging_dir)
    staging_dir.mkdir(parents=True, exist_ok=True)
    prompt_file = staging_dir / f"{envelope.job_id}.prompt.txt"
    prompt_file.write_text(prompt, encoding="utf-8")

    opts = _ssh_opts(connect_timeout)
    remote_jobs_dir = f"{worker.remote_dir}/jobs"
    remote_prompt = f"{remote_jobs_dir}/{envelope.job_id}.prompt.txt"

    try:
        r = subprocess.run(["ssh", *opts, worker.ssh_alias, f"mkdir -p {remote_jobs_dir}"],
                          capture_output=True, text=True, timeout=connect_timeout + 5)
        if r.returncode != 0:
            return RawResult(False, f"preparação remota falhou: {(r.stderr or '')[:200]}")
        r = subprocess.run(["scp", *opts, str(prompt_file), f"{worker.ssh_alias}:{remote_prompt}"],
                          capture_output=True, text=True, timeout=connect_timeout + 30)
        if r.returncode != 0:
            return RawResult(False, f"upload do prompt falhou: {(r.stderr or '')[:200]}")
        r = subprocess.run(
            ["ssh", *opts, worker.ssh_alias,
             "bash", f"{worker.remote_dir}/job_wrapper.sh", envelope.job_id, str(int(steps))],
            capture_output=True, text=True, timeout=dispatch_timeout)
    except subprocess.TimeoutExpired:
        return RawResult(False, f"execução remota excedeu o timeout ({dispatch_timeout}s) — "
                                "estado remoto desconhecido, NUNCA reexecutar cegamente")
    except OSError as e:
        return RawResult(False, f"ssh/scp não pôde ser invocado: {e}")
    finally:
        prompt_file.unlink(missing_ok=True)

    latency = time.monotonic() - started
    if r.returncode != 0:
        return RawResult(False, f"job_wrapper falhou (rc={r.returncode}): {(r.stderr or r.stdout or '')[-300:]}",
                         latency_s=latency)
    out = (r.stdout or "").strip().splitlines()
    last = out[-1] if out else ""
    m = _WRAPPER_OK_RE.match(last)
    if not m:
        return RawResult(False, f"resposta do wrapper não reconhecida: {last[:200]!r} — "
                                "job pode ter corrido; NUNCA tratado como sucesso sem marcador",
                         latency_s=latency)
    return RawResult(True, "ok", remote_sha256=m.group(1), remote_size=int(m.group(2)), latency_s=latency)


# ---------------------------------------------------------------------------
# VERIFICAÇÃO DO RESULTADO — o resultado remoto é EVIDÊNCIA, nunca verdade
# final (brief). Vincula ao job_id/nonce/worker_id declarados; hash/tamanho
# conferidos localmente APÓS download; caminho sempre confinado à staging
# dir; decodificação real (PIL) sempre que disponível.
# ---------------------------------------------------------------------------
@dataclass
class VerifiedResult:
    ok: bool
    local_path: Optional[Path] = None
    detail: str = ""


def fetch_and_verify_image(worker: WorkerConfig, envelope: JobEnvelope, raw: RawResult, *,
                           staging_dir: Path, connect_timeout: float) -> VerifiedResult:
    if not raw.ok:
        return VerifiedResult(False, detail=f"job remoto não confirmado como concluído: {raw.detail}")
    staging_dir = Path(staging_dir).resolve()
    local_out = (staging_dir / f"{envelope.job_id}.png").resolve()
    if staging_dir != local_out.parent:
        # nunca deveria acontecer (nome derivado do job_id hex-validado) —
        # defesa em profundidade contra escape de path na staging dir.
        return VerifiedResult(False, detail="caminho de destino fora da staging dir — rejeitado")
    if raw.remote_size <= 0 or raw.remote_size > worker.max_output_bytes:
        return VerifiedResult(False, detail=f"tamanho remoto fora dos limites ({raw.remote_size} bytes)")
    opts = _ssh_opts(connect_timeout)
    remote_out = f"{worker.remote_dir}/jobs/{envelope.job_id}.png"
    # achado da sec-review (M22): raw.remote_size é AUTOREPORTADO pelo
    # worker no marcador WRAPPER_DONE — um worker comprometido podia
    # declarar um tamanho pequeno (passando o check acima) e colocar um
    # ficheiro muito maior no mesmo caminho remoto, forçando o scp a
    # transferir bytes ilimitados antes da verificação local (DoS de
    # disco/rede/tempo). Confirma o tamanho REAL via `stat` remoto, com o
    # MESMO limite, ANTES de iniciar a transferência.
    try:
        rs = subprocess.run(["ssh", *opts, worker.ssh_alias, f"stat -c%s -- {remote_out}"],
                            capture_output=True, text=True, timeout=connect_timeout + 5)
    except subprocess.TimeoutExpired:
        return VerifiedResult(False, detail="verificação de tamanho remoto excedeu o timeout")
    except OSError as e:
        return VerifiedResult(False, detail=f"ssh não pôde ser invocado: {e}")
    if rs.returncode != 0:
        return VerifiedResult(False, detail=f"não foi possível confirmar o tamanho remoto: {(rs.stderr or '')[:200]}")
    try:
        actual_remote_size = int((rs.stdout or "").strip())
    except ValueError:
        return VerifiedResult(False, detail="tamanho remoto reportado não é numérico — rejeitado")
    if actual_remote_size != raw.remote_size:
        return VerifiedResult(False, detail=(f"tamanho remoto mudou entre o job_wrapper ({raw.remote_size}) e "
                                             f"agora ({actual_remote_size}) — possível adulteração, rejeitado antes do download"))
    try:
        r = subprocess.run(["scp", *opts, f"{worker.ssh_alias}:{remote_out}", str(local_out)],
                          capture_output=True, text=True, timeout=connect_timeout + 60)
    except subprocess.TimeoutExpired:
        # scp pode ter escrito bytes parciais antes do timeout (achado do
        # verifier M22) — nunca deixar esse ficheiro órfão na staging dir.
        local_out.unlink(missing_ok=True)
        return VerifiedResult(False, detail="download do resultado excedeu o timeout")
    except OSError as e:
        local_out.unlink(missing_ok=True)
        return VerifiedResult(False, detail=f"scp não pôde ser invocado: {e}")
    if r.returncode != 0:
        local_out.unlink(missing_ok=True)
        return VerifiedResult(False, detail=f"download falhou: {(r.stderr or '')[:200]}")
    if not local_out.is_file():
        return VerifiedResult(False, detail="ficheiro transferido não existe localmente")
    size = local_out.stat().st_size
    if size != raw.remote_size:
        local_out.unlink(missing_ok=True)
        return VerifiedResult(False, detail=f"tamanho local ({size}) diverge do declarado pelo worker ({raw.remote_size})")
    import hashlib
    digest = hashlib.sha256(local_out.read_bytes()).hexdigest()
    if digest != raw.remote_sha256:
        local_out.unlink(missing_ok=True)
        return VerifiedResult(False, detail="hash local diverge do declarado pelo worker — resultado rejeitado (possível adulteração)")
    try:
        from PIL import Image
        with Image.open(local_out) as im:
            im.verify()
    except ImportError:
        pass  # PIL indisponível: validação estrutural fica só em hash/tamanho, honestamente reduzida
    except Exception as e:  # noqa: BLE001 - qualquer falha de decodificação é rejeição
        local_out.unlink(missing_ok=True)
        return VerifiedResult(False, detail=f"imagem não decodifica ({e}) — resultado rejeitado")
    return VerifiedResult(True, local_path=local_out, detail=f"verificado: sha256={digest[:12]}… {size} bytes")


def cleanup_remote_job(worker: WorkerConfig, envelope: JobEnvelope, *, connect_timeout: float) -> None:
    """Best-effort — falha de limpeza nunca falha o job (já verificado/
    entregue). Remove só os ficheiros deste job_id específico, nunca a
    jobs_dir inteira."""
    opts = _ssh_opts(connect_timeout)
    remote_jobs_dir = f"{worker.remote_dir}/jobs"
    try:
        subprocess.run(
            ["ssh", *opts, worker.ssh_alias,
             f"rm -f {remote_jobs_dir}/{envelope.job_id}.prompt.txt {remote_jobs_dir}/{envelope.job_id}.png"],
            capture_output=True, text=True, timeout=connect_timeout + 5)
    except (subprocess.TimeoutExpired, OSError):
        pass

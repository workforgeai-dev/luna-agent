"""LUNA M22 — tool `image_generate`: geração de imagem via REMOTE WORKER
MEDIA (UM790, sd.cpp). Registada SÓ quando `config.remote_execution_enabled`
é True (ver agent/runtime.py) — com o modo desligado, esta tool nem existe no
registo, logo nenhum caminho de código de rede é sequer alcançável (brief,
DISABLED MODE: "production code remains single-machine").

`risk_level=RiskLevel.EXTERNAL` (agent/contracts.py) reusa a fronteira de
política JÁ existente: sob autonomia STANDARD (omissão), `PolicyEngine.
decide()` já força SEMPRE `Decision.CONFIRM` para EXTERNAL — sem qualquer
alteração a agent/policy.py (o próprio comentário do enum já diz "rede/exfil:
envia dados para fora", descrição que cobre exactamente este caso). "Remote
placement must never bypass confirmation" fica satisfeito por reutilização,
nunca por uma segunda camada de policy.

Síncrona e bloqueante: dispatch -> espera -> fetch -> verifica tudo dentro de
UMA chamada de tool, exactamente como media_convert/media_transcribe já
fazem — preserva o lock por PID de agent/jobs.py sem qualquer alteração (ver
docs/LUNA-REMOTE-WORKER-SECURITY.md, secção RETRY/RESUME)."""
from __future__ import annotations

import shutil
from pathlib import Path

from .contracts import RiskLevel
from .tools import ToolContext, ToolError, ToolSpec

_STAGING_SUBDIR = Path(".luna") / "remote_jobs"


def _worker_and_health(config):
    from . import remote_worker as rw
    worker = rw.load_worker_config(Path(config.remote_worker_registry_path), "UM790")
    if worker is None:
        return None, None
    health = rw.check_worker_health(worker, connect_timeout=config.remote_connect_timeout)
    return worker, health


def _image_generate(args: dict, ctx: ToolContext) -> tuple[bool, str, str]:
    from . import remote_worker as rw
    from .config import AgentConfig
    config = AgentConfig()

    if not config.remote_execution_enabled:
        return False, "", "execução remota desligada (AI_REMOTE_EXECUTION=0) — image_generate indisponível"

    out_raw = str(args.get("out", ""))
    if not out_raw:
        return False, "", "falta 'out' (caminho .png relativo no workspace)"
    try:
        out_path = ctx.resolve(out_raw)
    except ToolError as e:
        return False, "", str(e)
    if out_path.suffix.lower() != ".png":
        return False, "", "só .png suportado por este worker (sd.cpp)"
    if out_path.exists() and str(args.get("overwrite", "")) not in ("1", "true", "yes"):
        return False, "", f"{out_path.name} já existe (overwrite=1 para substituir)"
    try:
        steps = int(str(args.get("steps", "20") or "20"))
    except (TypeError, ValueError):
        return False, "", "steps inválido"

    worker, health = _worker_and_health(config)
    if worker is None:
        return False, "", "[REMOTE_FAILED] worker UM790 não registado/desligado em remote_workers/registry.json"
    try:
        prompt = rw.validate_prompt(str(args.get("prompt", "")), max_len=worker.max_prompt_len)
    except ValueError as e:
        return False, "", f"[REMOTE_FAILED] prompt inválido: {e}"

    resource = rw.read_remote_resources(worker, connect_timeout=config.remote_connect_timeout)
    # GAP 1 M23: compliance é verificada AGORA, sempre, antes de qualquer
    # decisão de placement/dispatch — histórico de aprendizagem (M20/M21)
    # nunca é sequer consultado até o gate abaixo devolver approved.
    compliance = rw.check_worker_compliance(worker, connect_timeout=config.remote_connect_timeout)
    gate = rw.remote_worker_gate(worker, health, execution_class="MEDIA", capability="CONTENT-IMAGE",
                                 resource=resource, remote_execution_enabled=config.remote_execution_enabled,
                                 compliance=compliance)
    if not gate.approved:
        return False, "", "[REMOTE_FAILED:GATE] gate rejeitou o dispatch: " + "; ".join(gate.reasons)

    envelope = rw.new_job_envelope(
        task_id="", project_id=ctx.working_directory.name, worker=worker,
        execution_class="MEDIA", capability="CONTENT-IMAGE", operation="image_generate")
    staging = ctx.working_directory / _STAGING_SUBDIR
    ledger_path = Path(config.remote_ledger_path)
    raw = rw.dispatch_image_job(
        worker, envelope, prompt=prompt, steps=steps, staging_dir=staging,
        connect_timeout=config.remote_connect_timeout, dispatch_timeout=config.remote_dispatch_timeout)
    verified = rw.fetch_and_verify_image(
        worker, envelope, raw, staging_dir=staging, connect_timeout=config.remote_connect_timeout,
        ledger_path=ledger_path)
    rw.cleanup_remote_job(worker, envelope, connect_timeout=config.remote_connect_timeout)
    if not verified.ok:
        return False, "", "[REMOTE_FAILED] " + verified.detail

    out_path.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(verified.local_path), str(out_path))
    return True, (f"imagem gerada em {out_raw} via {worker.worker_id} "
                  f"(job {envelope.job_id}, {raw.latency_s:.1f}s, {verified.detail})"), ""


def register_remote_media_tools(registry: dict, config) -> None:
    """Registo condicional e ADITIVO — SÓ chamado por runtime.py quando
    config.remote_execution_enabled=True. Desligado, esta tool nem existe no
    registo (brief: modo desligado sem probing/ligação/superfície nova)."""
    registry["image_generate"] = ToolSpec(
        "image_generate",
        "Gera uma imagem a partir de um prompt de texto, executando no worker "
        "MEDIA remoto (UM790, sd.cpp). ENVIA o prompt para uma máquina remota "
        "(risco EXTERNAL) — exige confirmação por omissão em autonomia "
        "standard. Só .png suportado; saída sempre dentro do workspace.",
        RiskLevel.EXTERNAL, False, _image_generate,
        input_schema={"prompt": "str", "out": "str (caminho .png no workspace)",
                     "steps": "str? (1-50, default 20)", "overwrite": "str?"},
        timeout=int(config.remote_dispatch_timeout) + 60, idempotent=False)

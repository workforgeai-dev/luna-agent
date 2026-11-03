"""P1-C Fase 3: supervisão de jobs por cgroup v2/systemd.

Cada job corre num scope transiente `luna-job-<task>-<nonce>.scope` criado
pelo user manager. O scope é a autoridade efetiva de ciclo de vida:
`cgroup.kill`/`systemctl kill` atingem todos os descendentes, mesmo os que
fazem `setsid` ou mudam de process group.

Não há fallback para spawn sem cgroup. Se o user manager, o cgroup ou
`cgroup.kill` não estiverem disponíveis, o job é recusado.
"""
from __future__ import annotations

import os
import re
import secrets
import shutil
import subprocess
import time
from pathlib import Path
from typing import Iterable, Optional

CGROUP_ROOT = Path("/sys/fs/cgroup")
SYSTEMD_RUN = shutil.which("systemd-run") or "/usr/bin/systemd-run"
SYSTEMCTL = shutil.which("systemctl") or "/usr/bin/systemctl"

# Limites fixos e conservadores. Não vêm do agente; uma futura configuração
# pode baixá-los, nunca aumentar sem decisão do operador.
MEMORY_MAX = "8G"
TASKS_MAX = "2048"
CPU_QUOTA = "200%"
STOP_TIMEOUT = "10s"

_UNIT_RE = re.compile(r"^luna-job-[A-Za-z0-9_.:-]{1,120}\.scope$")


class CgroupError(RuntimeError):
    pass


def _systemd_user_ok() -> tuple[bool, str]:
    if not Path("/sys/fs/cgroup/cgroup.controllers").is_file():
        return False, "cgroup v2 indisponível"
    if not Path(SYSTEMD_RUN).is_file() or not Path(SYSTEMCTL).is_file():
        return False, "systemd-run/systemctl indisponível"
    try:
        r = subprocess.run([SYSTEMCTL, "--user", "is-system-running"],
                           capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired) as e:
        return False, f"user manager inacessível: {type(e).__name__}"
    estado = (r.stdout or "").strip()
    if estado in ("offline", "unknown"):
        return False, f"user manager indisponível: {estado or r.returncode}"
    # degraded é aceitável; o que importa é o manager responder.
    return True, estado or "running"


def available() -> tuple[bool, str]:
    ok, detail = _systemd_user_ok()
    if not ok:
        return False, detail
    return True, f"systemd user manager: {detail}"


def unit_for(task_id: str) -> str:
    raw = re.sub(r"[^A-Za-z0-9_.:-]", "-", task_id)[:100]
    nonce = secrets.token_hex(6)
    return f"luna-job-{raw}-{nonce}.scope"


def _valid_unit(unit: str) -> bool:
    return bool(_UNIT_RE.match(unit))


def _show(unit: str, prop: str) -> str:
    if not _valid_unit(unit):
        return ""
    try:
        r = subprocess.run(
            [SYSTEMCTL, "--user", "show", unit, f"-p{prop}", "--value"],
            capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return (r.stdout or "").strip()


def control_group(unit: str) -> Optional[Path]:
    cg = _show(unit, "ControlGroup")
    if not cg:
        return None
    # `ControlGroup` vem sempre como path absoluto DENTRO do cgroupfs
    # (ex.: /user.slice/.../x.scope), não como path do filesystem.
    p = CGROUP_ROOT / Path(cg).relative_to("/")
    try:
        p.relative_to(CGROUP_ROOT)
    except ValueError:
        return None
    # O scope tem de ser o próprio basename do path; evita confundir com um
    # ancestral (app.slice/user@.service) se o systemd devolver algo inesperado.
    if p.name != unit:
        return None
    return p


def active(unit: str) -> bool:
    return _show(unit, "ActiveState") in ("active", "activating", "reloading")


def populated(unit: str) -> Optional[int]:
    cg = control_group(unit)
    if cg is None:
        return None
    try:
        for line in (cg / "cgroup.events").read_text().splitlines():
            k, _, v = line.partition(" ")
            if k == "populated":
                return int(v)
    except (OSError, ValueError):
        return None
    return None


def limits(unit: str) -> dict:
    cg = control_group(unit)
    out = {}
    if cg is None:
        return out
    for name in ("memory.max", "memory.oom.group", "pids.max", "cpu.max"):
        try:
            out[name] = (cg / name).read_text().strip()
        except OSError:
            pass
    return out


def start_supervisor(argv: Iterable[str], *, unit: str, env: dict,
                     cwd: Path, log_path: Path) -> subprocess.Popen:
    """Cria o scope e lança o supervisor dentro dele."""
    ok, motivo = available()
    if not ok:
        raise CgroupError(motivo)
    if not _valid_unit(unit):
        raise CgroupError(f"nome de unit inválido: {unit!r}")
    cmd = [
        SYSTEMD_RUN, "--user", "--scope", f"--unit={unit}",
        f"--property=MemoryMax={MEMORY_MAX}",
        f"--property=TasksMax={TASKS_MAX}",
        f"--property=CPUQuota={CPU_QUOTA}",
        "--property=KillMode=control-group",
        f"--property=TimeoutStopSec={STOP_TIMEOUT}",
        "--",
        *list(argv),
    ]
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with open(log_path, "ab") as logf:
        p = subprocess.Popen(
            cmd, cwd=str(cwd), env=env, stdin=subprocess.DEVNULL,
            stdout=logf, stderr=logf, close_fds=True, start_new_session=True)
    # systemd-run --scope bloqueia até o comando terminar; a unit fica activa.
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        if control_group(unit) is not None and active(unit):
            return p
        if p.poll() is not None:
            raise CgroupError(
                f"scope terminou no arranque (rc={p.returncode})")
        time.sleep(0.05)
    try:
        subprocess.run([SYSTEMCTL, "--user", "kill", "--kill-whom=all", unit],
                       capture_output=True, timeout=5)
    except Exception:
        pass
    raise CgroupError("scope não ficou activo dentro do prazo")


def kill(unit: str, *, timeout: float = 10.0) -> tuple[bool, dict]:
    """Termina toda a árvore do scope e confirma populated=0."""
    if not _valid_unit(unit):
        return False, {"error": "unit inválida"}
    cg = control_group(unit)
    before = populated(unit)
    evidence = {"unit": unit, "control_group": str(cg) if cg else "",
                "populated_before": before, "method": []}
    try:
        r = subprocess.run(
            [SYSTEMCTL, "--user", "kill", "--kill-whom=all", unit],
            capture_output=True, text=True, timeout=timeout)
        evidence["method"].append(f"systemctl-kill rc={r.returncode}")
    except (OSError, subprocess.TimeoutExpired) as e:
        evidence["method"].append(f"systemctl-kill erro={type(e).__name__}")
    # cgroup.kill é o backstop direto quando o scope ainda existe.
    if cg is not None:
        k = cg / "cgroup.kill"
        try:
            k.write_text("1")
            evidence["method"].append("cgroup.kill")
        except OSError as e:
            evidence["method"].append(f"cgroup.kill erro={type(e).__name__}")
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        pop = populated(unit)
        act = active(unit)
        if (pop == 0 or pop is None) and not act:
            evidence["populated_after"] = pop
            evidence["active_after"] = act
            return True, evidence
        time.sleep(0.1)
    evidence["populated_after"] = populated(unit)
    evidence["active_after"] = active(unit)
    return False, evidence

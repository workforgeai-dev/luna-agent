"""Prototipo de Media Worker (missao secao 8) — NAO wired ao broker/registry
producao. Prova: content -> job -> UM790 (backend real) -> artifact -> laptop,
sem shell injection: o prompt nunca entra numa string de comando; viaja como
ficheiro (scp) e o UNICO comando remoto interpolado usa só o job_id (hex fixo,
gerado aqui, nunca texto do utilizador)."""
import re
import secrets
import subprocess
import sys
import time
from pathlib import Path

SSH_HOST = "erico@192.168.1.199"
SSH_PORT = "2222"
REMOTE_DIR = "~/media/sd.cpp/jobs"
LOCAL_ARTIFACTS = Path("/home/elromeu/ai/experiments/media-worker-um790/artifacts")

MAX_PROMPT_LEN = 500


def validate_prompt(p: str) -> str:
    p = p.strip()
    if not p:
        raise ValueError("prompt vazio")
    if len(p) > MAX_PROMPT_LEN:
        raise ValueError(f"prompt excede {MAX_PROMPT_LEN} chars")
    if any(ord(c) < 32 and c not in "\t\n" for c in p):
        raise ValueError("prompt contem bytes de controlo invalidos (inclui escapes ANSI/OSC)")
    return p


def dispatch(prompt: str, steps: int = 16, timeout_s: int = 120) -> dict:
    prompt = validate_prompt(prompt)
    job_id = secrets.token_hex(8)                     # charset fixo [0-9a-f]
    assert re.fullmatch(r"[0-9a-f]{16}", job_id)
    local_prompt_file = Path(f"/tmp/job_{job_id}.prompt.txt")
    local_prompt_file.write_text(prompt)
    out_name = f"{job_id}.png"

    t0 = time.monotonic()
    # 1. transporta o prompt como FICHEIRO (scp copia bytes, nao invoca shell remoto)
    r = subprocess.run(
        ["scp", "-P", SSH_PORT, str(local_prompt_file),
         f"{SSH_HOST}:{REMOTE_DIR}/{job_id}.prompt.txt"],
        capture_output=True, text=True, timeout=30)
    if r.returncode != 0:
        return {"ok": False, "stage": "scp-upload", "err": r.stderr[-400:]}

    # 2. UNICO comando remoto: argv fixo + job_id hex (nunca o prompt em si)
    remote_cmd = (f"~/media/sd.cpp/job_wrapper.sh "
                  f"{REMOTE_DIR}/{job_id}.prompt.txt {out_name} {int(steps)}")
    r = subprocess.run(
        ["ssh", "-p", SSH_PORT, SSH_HOST, remote_cmd],
        capture_output=True, text=True, timeout=timeout_s)
    dt_remote = round(time.monotonic() - t0, 2)
    if r.returncode != 0 or "WRAPPER_DONE" not in r.stdout:
        return {"ok": False, "stage": "remote-exec", "returncode": r.returncode,
                "stdout": r.stdout[-800:], "stderr": r.stderr[-800:], "s": dt_remote}

    # 3. artefacto de volta para o laptop
    LOCAL_ARTIFACTS.mkdir(parents=True, exist_ok=True)
    local_out = LOCAL_ARTIFACTS / out_name
    r = subprocess.run(
        ["scp", "-P", SSH_PORT, f"{SSH_HOST}:{REMOTE_DIR}/{out_name}", str(local_out)],
        capture_output=True, text=True, timeout=30)
    if r.returncode != 0:
        return {"ok": False, "stage": "scp-download", "err": r.stderr[-400:]}

    dt_total = round(time.monotonic() - t0, 2)
    return {"ok": True, "job_id": job_id, "artifact": str(local_out),
            "size_bytes": local_out.stat().st_size,
            "s_remote_exec": dt_remote, "s_total": dt_total}


if __name__ == "__main__":
    prompt = sys.argv[1] if len(sys.argv) > 1 else "a small wooden boat on a lake, watercolor style"
    import json
    print(json.dumps(dispatch(prompt), ensure_ascii=False, indent=1))

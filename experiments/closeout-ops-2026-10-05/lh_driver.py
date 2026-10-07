"""Closeout M36/M37, gate long-horizon (LH-B): driver idempotente sobre o `ai` REAL.

WORK START -> CHECKPOINT -> PROGRESS -> WORKER LOSS (SIGKILL do executor) -> DETECÇÃO
-> RECOVERY (`ai --resume`) -> RESUME -> NO DUPLICATION -> VERIFICAÇÃO -> TERMINAL.

LLM real (Ollama local), CLI real (`bin/ai`), estado ISOLADO em BASE/state (não toca em
~/ai/state), workspace scratch em BASE/ws. Cada etapa é registada no ledger (escrita
atómica) ANTES e DEPOIS do efeito; um driver que morra a meio é retomado pelo seguinte
a partir do ledger, sem relançar a task nem um segundo resume. Corre também sob
`bin/luna-supervisor` (o worker Claude só chama `run`).

    python3 experiments/closeout-ops-2026-10-05/lh_driver.py run      # avança até ao fim
    python3 experiments/closeout-ops-2026-10-05/lh_driver.py status   # só lê o ledger
"""
import fcntl
import hashlib
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
BASE = Path(os.environ.get("LH_BASE", Path.home() / ".cache/luna/closeout-lh-2026-10-05"))
WS, STATE, LEDGER = BASE / "ws", BASE / "state", BASE / "ledger.json"
N = 8
# sem nomes-template ("parteN.txt"): o extractor M35 tomá-los-ia por entregáveis (tentativa 1)
PEDIDO = ("Cria oito ficheiros de texto neste diretório: "
          + ", ".join(f"parte{i}.txt" for i in range(1, N)) + f" e parte{N}.txt, "
          "um write_file por ficheiro. O conteúdo de cada um é uma única linha com a palavra "
          "parte seguida do seu número (por exemplo parte3.txt contém «parte 3»).")
KILL_AFTER_DONE = 2
# hook de harness: o processo que COMPLETA esta etapa pára aqui N s (janela para injectar a
# perda do worker Claude); um driver de recovery salta a etapa já DONE e não pára
HOLD_STAGE = os.environ.get("LH_HOLD_STAGE")
HOLD_SECONDS = int(os.environ.get("LH_HOLD_SECONDS", "0"))


def env():
    e = dict(os.environ, AI_STATE=str(STATE))
    e.pop("AI_SURFACE", None)
    return e


def load():
    return json.loads(LEDGER.read_text()) if LEDGER.exists() else {"stages": {}, "events": []}


def save(led):
    tmp = LEDGER.with_suffix(".tmp")
    with open(tmp, "w") as fh:
        json.dump(led, fh, indent=1, ensure_ascii=False)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, LEDGER)


def mark(led, stage, status, **info):
    led["stages"].setdefault(stage, {}).update(status=status, at=time.time(), **info)
    led["events"].append({"stage": stage, "status": status, "at": time.time(), "pid": os.getpid()})
    save(led)
    print(f"[lh] {stage} {status} {json.dumps(info, ensure_ascii=False)[:300]}", flush=True)


def alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    st = Path(f"/proc/{pid}/stat")
    return not (st.exists() and st.read_text().split(") ")[-1].startswith("Z"))


def task_json(tid):
    return json.loads((STATE / "tasks" / f"{tid}.json").read_text())["task"]


def only_task():
    ids = sorted(p.stem for p in (STATE / "tasks").glob("*.json")) if (STATE / "tasks").is_dir() else []
    return ids


def ws_snapshot():
    out = {}
    for p in sorted(WS.glob("*")):
        if p.is_file():
            st = p.stat()
            out[p.name] = {"sha16": hashlib.sha256(p.read_bytes()).hexdigest()[:16],
                           "ino": st.st_ino, "mtime_ns": st.st_mtime_ns}
    return out


def steps_view(t):
    return [[s["n"], s["tool"], s["status"], (s.get("args") or {}).get("path"),
             (s.get("recovery") or {}).get("effect")] for s in t.get("steps", [])]


def stage_setup(led):
    WS.mkdir(parents=True, exist_ok=True)
    STATE.mkdir(parents=True, exist_ok=True)
    mark(led, "setup", "DONE", ws=str(WS), state=str(STATE), pedido=PEDIDO)


def stage_launch(led):
    st = led["stages"].get("launch", {})
    pid = st.get("pid") if st.get("status") == "RUNNING" else None
    adopted = pid is not None
    if pid is None and not only_task():
        # driver anterior morto entre a intenção e o registo nunca origina 2.ª task:
        # só se lança se não há pid registado E o estado isolado não tem tasks
        mark(led, "launch", "RUNNING")
        log = open(BASE / "run1.log", "ab")
        p = subprocess.Popen([str(REPO / "bin/ai"), "--agent", PEDIDO], cwd=WS, env=env(),
                             stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                             start_new_session=True)
        pid = p.pid
        mark(led, "launch", "RUNNING", pid=pid)
    for _ in range(600):
        ids = only_task()
        if ids:
            mark(led, "launch", "DONE", task_id=ids[0], pid=pid, adopted=adopted)
            return
        time.sleep(0.5)
    raise SystemExit("[lh] task não apareceu em 300 s")


def stage_progress(led):
    tid, pid = led["stages"]["launch"]["task_id"], led["stages"]["launch"]["pid"]
    while True:
        t = task_json(tid)
        done = [s for s in t.get("steps", []) if s["status"] == "DONE" and s["tool"] == "write_file"]
        if t["status"] in ("COMPLETED", "FAILED", "CANCELLED", "INCOMPLETE") or not alive(pid):
            mark(led, "progress", "WINDOW_MISSED", task_status=t["status"], steps=steps_view(t))
            raise SystemExit("[lh] a task terminou antes da perda do worker: tentativa inválida")
        if len(done) >= KILL_AFTER_DONE:
            mark(led, "progress", "DONE", task_status=t["status"], steps=steps_view(t),
                 ws=ws_snapshot())
            return
        time.sleep(0.2)


def stage_kill(led):
    pid = led["stages"]["launch"]["pid"]
    mark(led, "kill", "RUNNING", pid=pid)
    if alive(pid):
        os.killpg(pid, signal.SIGKILL)                # o executor e os filhos (sandbox)
    for _ in range(50):
        if not alive(pid):
            break
        time.sleep(0.1)
    t = task_json(led["stages"]["launch"]["task_id"])
    mark(led, "kill", "DONE", alive_after=alive(pid), task_status=t["status"],
         steps=steps_view(t), ws=ws_snapshot())


def stage_detect(led):
    tid = led["stages"]["launch"]["task_id"]
    t = task_json(tid)
    lock = STATE / "tasks" / f"{tid}.run.lock"
    livre = None
    if lock.exists():
        with open(lock) as fh:
            try:
                fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
                livre = True
                fcntl.flock(fh, fcntl.LOCK_UN)
            except BlockingIOError:
                livre = False
    lst = subprocess.run([str(REPO / "bin/ai"), "--list"], cwd=WS, env=env(), text=True,
                         capture_output=True, timeout=120)
    linha = [x for x in lst.stdout.splitlines() if tid in x]
    mark(led, "detect", "DONE", task_status=t["status"], terminal=t["status"] in
         ("COMPLETED", "FAILED", "CANCELLED", "INCOMPLETE"), run_lock_free=livre,
         list_line=linha[:1], steps=steps_view(t))


def stage_resume(led):
    tid = led["stages"]["launch"]["task_id"]
    st = led["stages"].get("resume", {})
    rc = None
    if st.get("status") == "RUNNING" and st.get("pid") and alive(st["pid"]):
        while alive(st["pid"]):                       # resume vivo de um driver morto: espera,
            time.sleep(1)                             # nunca um 2.º resume concorrente
    t = task_json(tid)
    if st.get("status") != "RUNNING" or t["status"] not in TERMINAL_TASK:
        # 1.ª vez, ou o resume anterior morreu sem a task terminar: (re)lança um, só um
        n = len([e for e in led["events"] if e["stage"] == "resume" and e["status"] == "LAUNCHED"])
        mark(led, "resume", "RUNNING")
        log = open(BASE / f"resume{n + 1}.log", "ab")
        p = subprocess.Popen([str(REPO / "bin/ai"), "--resume", tid], cwd=WS, env=env(),
                             stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                             start_new_session=True)
        led["events"].append({"stage": "resume", "status": "LAUNCHED", "pid": p.pid, "at": time.time()})
        mark(led, "resume", "RUNNING", pid=p.pid)
        p.wait()
        rc = p.returncode
        t = task_json(tid)
    mark(led, "resume", "DONE", rc=rc, task_status=t["status"], steps=steps_view(t))


def stage_verify(led):
    tid = led["stages"]["launch"]["task_id"]
    t = task_json(tid)
    ws_kill, ws_now = led["stages"]["kill"]["ws"], ws_snapshot()
    reescritos = [k for k, v in ws_kill.items() if ws_now.get(k) != v]
    writes = {}
    for s in t["steps"]:
        if s["tool"] == "write_file" and s["status"] == "DONE":
            path = (s.get("args") or {}).get("path")
            writes[path] = writes.get(path, 0) + 1
    esperado = {f"parte{i}.txt": f"parte {i}" for i in range(1, N + 1)}
    conteudo = {k: (WS / k).read_text().strip() if (WS / k).is_file() else None for k in esperado}
    ex = (t.get("context") or {}).get("executive") or {}
    resultado = {
        "task_status": t["status"],
        "completion_state": ex.get("completion_state"),
        "verification_reason": ex.get("verification_reason"),
        "pre_kill_files_rewritten": reescritos,
        "done_writes_per_path": writes,
        "duplicated_paths": [k for k, v in writes.items() if v > 1],
        "content_ok": {k: conteudo[k] == v for k, v in esperado.items()},
        "resume_launches": len([e for e in led["events"] if e["stage"] == "resume" and e["status"] == "LAUNCHED"]),
        "tasks_in_state": only_task(),
    }
    ok = (t["status"] == "COMPLETED" and not reescritos and not resultado["duplicated_paths"]
          and all(resultado["content_ok"].values()) and len(resultado["tasks_in_state"]) == 1)
    mark(led, "verify", "PASS" if ok else "FAIL", **resultado)


ORDER = [("setup", stage_setup), ("launch", stage_launch), ("progress", stage_progress),
         ("kill", stage_kill), ("detect", stage_detect), ("resume", stage_resume),
         ("verify", stage_verify)]
TERMINAL = {"DONE", "PASS", "FAIL", "WINDOW_MISSED"}
TERMINAL_TASK = {"COMPLETED", "FAILED", "CANCELLED", "INCOMPLETE", "WAITING_CONFIRMATION"}


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    BASE.mkdir(parents=True, exist_ok=True)
    if cmd == "status":
        led = load()
        print(json.dumps({k: v.get("status") for k, v in led["stages"].items()}, indent=1))
        return 0
    lockf = open(BASE / "driver.lock", "w")
    try:
        fcntl.flock(lockf, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        print("[lh] outro driver vivo detém o lock; não avanço", flush=True)
        return 3
    led = load()
    for name, fn in ORDER:
        st = led["stages"].get(name, {}).get("status")
        if st in TERMINAL:
            print(f"[lh] {name} já confirmado ({st}); não repito", flush=True)
            if st in ("WINDOW_MISSED", "FAIL"):
                return 2
            continue
        fn(led)
        led = load()
        if name == HOLD_STAGE and HOLD_SECONDS > 0:
            led["events"].append({"stage": name, "status": "HOLD", "seconds": HOLD_SECONDS,
                                  "at": time.time(), "pid": os.getpid()})
            save(led)
            print(f"[lh] HOLD {HOLD_SECONDS}s após {name} (pid {os.getpid()})", flush=True)
            time.sleep(HOLD_SECONDS)
    v = led["stages"]["verify"]["status"]
    print(f"[lh] FIM verify={v}", flush=True)
    return 0 if v == "PASS" else 2


if __name__ == "__main__":
    sys.exit(main())

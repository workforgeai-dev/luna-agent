"""Central Admission / Resource Governor (memória de modelos entre processos).

Separação de responsabilidades (não se sobrepõe a nada existente):
  broker._placement  -> QUE modelo serve/cabe (puro, snapshot)
  governor (aqui)    -> PODE esta chamada entrar AGORA? (reserva partilhada)
  fila/backpressure  -> se não, ESPERA por ordem de prioridade, até ao timeout
  runtime/llm        -> só faz o HTTP depois de admitido; liberta no fim

Porquê: o placement e a delegação decidem cada um sobre um snapshot de
MemAvailable do PRÓPRIO processo. Dois processos (CLI + job worker, ou duas
vagas) vêem a mesma folga e carregam ambos modelos -> OOM (o Ollama tem
OOMScoreAdjust=800, é ele que morre). Aqui a decisão é serializada num ledger
partilhado (`state_root/governor/ledger.json`, sob flock), onde cada chamada
RESERVA o modelo que vai usar até o HTTP acabar.

Factos medidos (2026-10-07, Ollama 0.35, Strix Halo, memória unificada):
  - custo real de um modelo = `size` em /api/ps (qwen3:4b 3.61 GiB @8k e
    7.03 @32k; qwen3.6:35b-a3b 20.53 @8k; cy4k 19.81 @8k vs 29 no catálogo).
    O delta de MemAvailable NÃO serve (pesos mmap ficam em page cache);
  - o Ollama despeja um residente OCIOSO quando o novo não cabe
    (sched.go "predicted to exceed available memory, evicting") -> residentes
    não reservados são recuperáveis; residentes EM USO não são;
  - `n_slots = 1` por modelo (OLLAMA_NUM_PARALLEL não definido): chamadas
    concorrentes ao mesmo modelo serializam dentro do Ollama e a espera conta
    para o timeout HTTP. Aqui esperam na fila do governor, por prioridade.

Custo estimado: tamanho OBSERVADO em /api/ps (aprendido no ledger por
modelo@num_ctx) > memory_gb do catálogo > DEFAULT_GIB. Medido vence declarado.

Só governa endpoints LOCAIS (loopback): um modelo remoto não gasta memória
desta máquina. Nunca promete o que não mede: residência ilegível = nada
recuperável e nada partilhado (conservador).
"""
from __future__ import annotations

import fcntl
import json
import os
import tempfile
import threading
import time
import urllib.parse
import urllib.request
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Callable, Optional

PRIORITIES = {"critical": 0, "interactive": 1, "background": 2}
AGING_S = 30.0          # cada 30 s de espera sobe um nível (sem starvation)
DEFAULT_GIB = 8.0       # modelo sem medida nem catálogo: estimativa conservadora
WAITER_STALE_S = 15.0   # waiter sem refresh há mais disto = thread morta
POLL_S = 0.25
_LOOPBACK = {"127.0.0.1", "localhost", "::1"}


class AdmissionError(RuntimeError):
    """Não admitido: `kind` = 'denied' (nunca cabe), 'timeout' (esperou e não
    coube), 'cancelled'. `reason` é a última razão de recusa."""

    def __init__(self, msg: str, *, kind: str, reason: str):
        super().__init__(msg)
        self.kind = kind
        self.reason = reason


def norm(model: str) -> str:
    return model if ":" in model else model + ":latest"


def _proc_start(pid: int) -> Optional[str]:
    """starttime (campo 22 de /proc/<pid>/stat): distingue PID reutilizado."""
    try:
        raw = Path(f"/proc/{pid}/stat").read_text()
    except OSError:
        return None
    return raw.rsplit(")", 1)[1].split()[19]


def _alive(entry: dict) -> bool:
    return entry["start"] is not None and _proc_start(entry["pid"]) == entry["start"]


def _valid(e, now: float) -> bool:
    """Entrada de ledger bem formada. O ledger é partilhado: uma entrada forjada
    (pid inexistente com start None, gib negativo, t no futuro) daria DoS
    persistente ou bypass do orçamento."""
    return (isinstance(e, dict) and type(e.get("pid")) is int and e["pid"] > 0
            and isinstance(e.get("start"), str) and isinstance(e.get("model"), str)
            and isinstance(e.get("id"), str) and isinstance(e.get("prio"), str)
            and type(e.get("gib")) in (int, float) and e["gib"] > 0
            and type(e.get("t")) in (int, float) and e["t"] <= now)


def read_meminfo() -> dict:
    out = {}
    for line in Path("/proc/meminfo").read_text().splitlines():
        k, v = line.split(":", 1)
        if k in ("MemTotal", "MemAvailable"):
            out[k] = int(v.split()[0]) / 1024 ** 2
    return out


def memory_pressure() -> bool:
    """PSI: stall total de memória nos últimos 10 s acima de 10% = o sistema já
    está a reclamar páginas a sério; não carregar mais nada até acalmar."""
    try:
        for line in Path("/proc/pressure/memory").read_text().splitlines():
            if line.startswith("full"):
                return float(line.split("avg10=")[1].split()[0]) > 10.0
    except (OSError, IndexError, ValueError):
        pass
    return False


def read_resident(endpoint: str, timeout: float = 2.0) -> Optional[dict]:
    """{modelo: (GiB, num_ctx)} via /api/ps; None = ilegível."""
    base = endpoint.split("/v1/")[0]
    try:
        with urllib.request.urlopen(f"{base}/api/ps", timeout=timeout) as r:
            d = json.loads(r.read().decode())
        return {norm(m.get("name", "")): (float(m.get("size", 0) or 0) / 1024 ** 3,
                                          m.get("context_length"))
                for m in d.get("models", [])}
    except Exception:  # noqa: BLE001 — qualquer falha = residência desconhecida
        return None


def is_local(endpoint: str) -> bool:
    return (urllib.parse.urlparse(endpoint).hostname or "") in _LOOPBACK


def _eff_prio(e: dict, now: float) -> float:
    # aging com tecto: anti-starvation até interactive, nunca acima de critical
    base = PRIORITIES.get(e["prio"], 1)
    return max(base - (now - e["t"]) // AGING_S, min(base, PRIORITIES["interactive"]))


def _ahead(w: dict, req: dict, now: float) -> bool:
    a, b = _eff_prio(w, now), _eff_prio(req, now)
    return a < b or (a == b and w["t"] < req["t"])


def _resident_match(resident: Optional[dict], model: str, ctx: int) -> bool:
    # Só presença: o Ollama 0.35 IGNORA options.num_ctx em /v1/chat/completions
    # (medido 2026-10-07: pedido com 8192 serve com 32768 = OLLAMA_CONTEXT_LENGTH).
    # O contexto servido é decisão do servidor, não do pedido.
    return model in (resident or {})


def decide(ledger: dict, req: dict, *, avail_gib: float, total_gib: float,
           resident: Optional[dict], budget_gib: float, reserve_gib: float,
           slots: int, now: float, safe_mode: bool = False,
           pressure: bool = False) -> tuple[bool, str, bool]:
    """Puro. -> (admitido, razão, precisa_de_memória_nova)."""
    holds = ledger["holds"]
    held = {}
    for h in holds:
        held.setdefault(h["model"], h["gib"])
    needs_mem = req["model"] not in held and not _resident_match(
        resident, req["model"], req["ctx"])
    if needs_mem and req["gib"] > min(budget_gib, total_gib - reserve_gib):
        return False, "never_fits", needs_mem
    if safe_mode and holds:
        return False, "safe_mode_serial", needs_mem
    if sum(1 for h in holds if h["model"] == req["model"]) >= slots:
        return False, "model_slots_busy", needs_mem
    for w in ledger["waiters"]:
        if w["id"] == req["id"] or not _ahead(w, req, now):
            continue
        if w["model"] == req["model"]:
            return False, "queued_behind_same_model", needs_mem
        if needs_mem and w["needs_mem"]:
            return False, "queued_behind_memory", needs_mem
    if not needs_mem:
        return True, "shared_or_resident", needs_mem
    if sum(held.values()) + req["gib"] > budget_gib:
        return False, "budget_exceeded", needs_mem
    if pressure:
        return False, "memory_pressure", needs_mem
    res = resident or {}
    pending = sum(g for m, g in held.items() if m not in res)
    reclaim = sum(s for m, (s, _c) in res.items() if m not in held)
    free = avail_gib - pending + reclaim - reserve_gib
    if free < req["gib"]:
        return False, "insufficient_memory", needs_mem
    return True, "fits", needs_mem


class Governor:
    def __init__(self, root: Path, *, endpoint: str, reserve_gib: float,
                 budget_gib: Optional[float] = None, slots: int = 1,
                 wait_s: float = 300.0, catalog_gib: Optional[dict] = None,
                 meminfo: Callable[[], dict] = read_meminfo,
                 resident: Optional[Callable[[], Optional[dict]]] = None,
                 pressure: Callable[[], bool] = memory_pressure):
        self.dir = Path(root) / "governor"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.endpoint = endpoint
        self.reserve_gib = reserve_gib
        self.budget_gib = budget_gib
        self.slots = slots
        self.wait_s = wait_s
        self.catalog_gib = {norm(k): v for k, v in (catalog_gib or {}).items()}
        self.meminfo = meminfo
        self.resident = resident or (lambda: read_resident(endpoint))
        self.pressure = pressure
        self._me = (os.getpid(), _proc_start(os.getpid()))

    # -- ledger --------------------------------------------------------------
    @contextmanager
    def _ledger(self):
        # O_NOFOLLOW + mkstemp: um symlink plantado em governor/ não redirecciona escritas
        fd = os.open(self.dir / "ledger.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "r+") as lk:
            fcntl.flock(lk, fcntl.LOCK_EX)
            p = self.dir / "ledger.json"
            try:
                led = json.loads(p.read_text())
            except (OSError, json.JSONDecodeError):
                led = {}
            if not isinstance(led, dict):
                led = {}
            now = time.time()
            obs = led.get("observed") if isinstance(led.get("observed"), dict) else {}
            # entradas malformadas descartadas; crash depois da reserva: PID morto
            # (ou reutilizado) liberta
            led = {"holds": [h for h in led.get("holds") or [] if _valid(h, now) and _alive(h)],
                   "waiters": [w for w in led.get("waiters") or [] if _valid(w, now)
                               and type(w.get("seen")) in (int, float)
                               and 0 <= now - w["seen"] < WAITER_STALE_S and _alive(w)],
                   "observed": {k: v for k, v in obs.items() if isinstance(k, str)
                                and type(v) in (int, float) and v > 0}}
            try:
                yield led
            finally:
                # também na recusa: a remoção do waiter tem de persistir
                tfd, tmp = tempfile.mkstemp(dir=self.dir, suffix=".tmp")
                with os.fdopen(tfd, "w") as f:
                    f.write(json.dumps(led))
                os.replace(tmp, p)

    def estimate(self, model: str, ctx: int, observed: dict) -> float:
        """Medido no ctx pedido > maior medido a qualquer ctx servido (o servidor
        pode ignorar o pedido) > catálogo > DEFAULT_GIB."""
        if f"{model}@{ctx}" in observed:
            return observed[f"{model}@{ctx}"]
        seen = [v for k, v in observed.items() if k.rsplit("@", 1)[0] == model]
        return max(seen) if seen else (self.catalog_gib.get(model) or DEFAULT_GIB)

    def _budget(self, total: float) -> float:
        return self.budget_gib if self.budget_gib is not None else total - self.reserve_gib

    def snapshot(self) -> dict:
        with self._ledger() as led:
            return json.loads(json.dumps(led))

    # -- admissão ------------------------------------------------------------
    @contextmanager
    def admit(self, model: str, *, ctx: int, priority: str = "interactive",
              cancel: Optional[Callable[[], bool]] = None, safe_mode: bool = False):
        """REQUEST -> ESTIMATE -> ADMIT -> RESERVE -> (yield: EXECUTE) -> RELEASE.
        Devolve um dict com `waited_s` e `reason`. Levanta AdmissionError."""
        model = norm(model)
        pid, start = self._me
        req = {"id": uuid.uuid4().hex, "pid": pid, "start": start, "model": model,
               "ctx": ctx, "prio": priority if priority in PRIORITIES else "interactive",
               "t": time.time(), "tid": threading.get_ident()}
        deadline = req["t"] + self.wait_s
        info = {"waited_s": 0.0, "reason": ""}
        # safe mode do operador: `touch state/governor/SAFE_MODE` -> uma chamada
        # LLM de cada vez em toda a máquina, sem reiniciar nada
        safe_mode = safe_mode or (self.dir / "SAFE_MODE").exists()
        admitted = False
        # try cobre a reserva: uma excepção assíncrona entre o append do hold e o
        # yield não deixa a reserva órfã (o finally remove por id; no-op se não há)
        try:
            while True:
                # leituras (HTTP /api/ps, /proc) FORA do flock global: o lock só
                # cobre a decisão sobre o ledger, nunca uma espera de rede
                mem, resident, pressure = self.meminfo(), self.resident(), self.pressure()
                with self._ledger() as led:
                    now = time.time()
                    req["gib"] = self.estimate(model, ctx, led["observed"])
                    ok, why, needs = decide(
                        led, req, avail_gib=mem["MemAvailable"], total_gib=mem["MemTotal"],
                        resident=resident, budget_gib=self._budget(mem["MemTotal"]),
                        reserve_gib=self.reserve_gib, slots=self.slots, now=now,
                        safe_mode=safe_mode, pressure=pressure)
                    led["waiters"] = [w for w in led["waiters"] if w["id"] != req["id"]]
                    info["reason"] = why
                    if ok:
                        led["holds"].append({k: req[k] for k in
                                             ("id", "pid", "start", "model", "ctx", "gib", "prio", "t")})
                        admitted = True
                    elif why == "never_fits" or now >= deadline or (cancel and cancel()):
                        kind = ("denied" if why == "never_fits" else
                                "timeout" if now >= deadline else "cancelled")
                        raise AdmissionError(
                            f"governor: {model} ({req['gib']:.1f} GiB) não admitido: {why}",
                            kind=kind, reason=why)
                    else:
                        led["waiters"].append(dict(req, needs_mem=needs, seen=now))
                if ok:
                    break
                time.sleep(POLL_S)
            info["waited_s"] = round(time.time() - req["t"], 3)
            yield info
        finally:
            if admitted:
                r, total = self.resident(), self.meminfo()["MemTotal"]
                with self._ledger() as led:
                    led["holds"] = [h for h in led["holds"] if h["id"] != req["id"]]
                    # limitado a MemTotal: um /api/ps envenenado não fixa never_fits
                    if r and model in r and 0 < r[model][0] <= total:
                        # chave = ctx SERVIDO (o que o /api/ps reporta), não o pedido
                        led["observed"][f"{model}@{r[model][1] or ctx}"] = round(r[model][0], 2)


_GOVERNORS: dict = {}
_GLOCK = threading.Lock()


def for_config(config) -> Optional[Governor]:
    """Governor partilhado por (state_root, endpoint) neste processo; None se
    desligado (AI_GOVERNOR=0) ou se o endpoint não for local."""
    if not config.governor_enabled or not is_local(config.llm_endpoint):
        return None
    key = (str(config.state_root), config.llm_endpoint)
    with _GLOCK:
        g = _GOVERNORS.get(key)
        if g is None:
            from .catalog import ModelCatalog
            cat = {m["id"]: float(m["memory_gb"]) for m in ModelCatalog().models
                   if isinstance(m.get("memory_gb"), (int, float))}
            g = Governor(config.state_root, endpoint=config.llm_endpoint,
                         reserve_gib=config.resource_headroom_reserve_gb,
                         budget_gib=config.governor_budget_gb,
                         slots=config.governor_model_slots,
                         wait_s=config.governor_wait_s, catalog_gib=cat)
            _GOVERNORS[key] = g
        return g

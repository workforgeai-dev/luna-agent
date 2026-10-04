"""L3 — AuthorizationScope: autoridade de ESCOPO autorizado explicitamente por um
humano, inserida ENTRE a PolicyEngine e a execução. Não é uma segunda policy: a
PolicyEngine continua a decidir a NATUREZA/risco de cada operação; o scope só
decide se o OPERADOR autorizou AQUELE alvo/risco/capacidade, para que dentro do
scope a LUNA corra sem fricção (CONFIRM->ALLOW) e FORA do scope PARE.

Regra central (o scope REDUZ fricção, NÃO reduz segurança):

    Policy ALLOW            + scope cobre   -> ALLOW (autónomo)
    Policy CONFIRM          + scope cobre   -> ALLOW (fricção removida)
    Policy CONFIRM human_only               -> CONFIRM (soberano; scope NÃO anula)
    Policy DENY                             -> DENY   (soberano; scope NÃO anula)
    qualquer                + scope NÃO cobre-> OUT_OF_SCOPE -> STOP -> nova autorização

Invariantes verificáveis em código:
  - origem SÓ `human_cli`: o único produtor de um scope assinado é
    `build_from_cli()`/`derive()`. Um dict posto no contexto por um modelo,
    planner, skill, memória ou output de tool não tem assinatura HMAC válida
    (a chave vive fora do JSON da task) -> SCOPE_INVALID -> humano.
  - imutável: dataclass frozen; qualquer mutação do conteúdo quebra o
    fingerprint e a assinatura (fail-closed, nunca "deteta e corrige").
  - gate PRÉ-execução: `scope_gate()` é puro e corre ANTES de `spec.run()`.
  - TTL obrigatório: sem expiry eterna, sem auto-renew; expirado -> humano.
  - matching determinístico: SEM LLM, SEM RAG, SEM semântica. Rede por
    `ipaddress` (CIDR/IP/host em fronteira de rótulo); FS por resolução
    canónica (symlink/`..` resolvidos). Reutiliza os extractores de destino
    da própria policy (`_DESTINO`/`_NET_ARG`), não um segundo parser paralelo.
  - herança monotónica: `derive()` só produz um scope IGUAL ou MAIS ESTREITO
    (nunca alarga alvos/risco/capacidades/FS/expiry), religado à task-filha.
"""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import os
import re
import secrets
import stat
import tempfile
import time
import uuid
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Optional

from .contracts import Decision, RiskLevel
from .policy import PolicyResult, _DESTINO, _NET_ARG
from .routing import CAPABILITIES

# Risco que a PolicyEngine já corre sem confirmação (read-only / escrita local
# não destrutiva): o scope nunca PRECISA de o cobrir para reduzir fricção, e um
# read_file local não tem alvo de rede para validar. Rede/destrutivo/privilegiado
# continuam a passar pelas dimensões de risco e alvo abaixo.
_SEM_FRICCAO = frozenset({RiskLevel.READ_ONLY, RiskLevel.SAFE_WRITE})

# TTL: nada de eterno. Default 1h; tecto duro de 30 dias para um scope não se
# tornar permanente por omissão.
DEFAULT_TTL_SECONDS = 3600
MAX_TTL_SECONDS = 30 * 24 * 3600

# veredictos do gate
IN_SCOPE = "IN_SCOPE"
OUT_OF_SCOPE = "OUT_OF_SCOPE"

# URL com esquema -> porta derivada (para a dimensão de porta do matching)
_SCHEME_PORT = {"http": 80, "https": 443, "ssh": 22, "sftp": 22, "ftp": 21,
                "ftps": 990, "smtp": 25, "smtps": 465, "imap": 143, "imaps": 993,
                "pop3": 110, "pop3s": 995, "ldap": 389, "ldaps": 636}
_URL = re.compile(r'([a-z][a-z0-9+.-]*)://([^\s/:?#@]+@)?'
                  r'(\[[0-9a-f:]+\]|[^\s/:?#\'"]+)(?::(\d+))?', re.I)


class ScopeError(ValueError):
    """Scope malformado ou pedido de alargamento numa derivação monotónica."""


# ---------------------------------------------------------------------------
# Normalização e matching de alvos (determinístico, sem rede/DNS)
# ---------------------------------------------------------------------------
def _as_network(s: str):
    try:
        return ipaddress.ip_network(s, strict=False)
    except ValueError:
        return None


def _as_ip(s: str):
    try:
        return ipaddress.ip_address(s)
    except ValueError:
        return None


def _host_port(s: str) -> tuple:
    """(host, port|None). Trata `[ipv6]:porta`, `host:porta` e host nu
    (incl. ipv6 nu, que tem vários ':')."""
    s = s.strip().strip(".").lower()
    if not s:
        return "", None
    if s.startswith("["):
        host, _, rest = s[1:].partition("]")
        port = rest[1:] if rest.startswith(":") else ""
        return host, (int(port) if port.isdigit() else None)
    if s.count(":") == 1:
        host, _, port = s.partition(":")
        return host, (int(port) if port.isdigit() else None)
    return s, None


def _target_spec(t: str) -> tuple:
    """('net'|'ip'|'host', valor, porta|None). CIDR é reconhecido ANTES de
    cortar o caminho (o '/' do CIDR não é um path)."""
    t = t.strip().lower()
    if "/" in t:
        net = _as_network(t)
        if net is not None:
            return ("net", net, None)
    m = re.match(r"^[a-z][a-z0-9+.-]*://", t)
    if m:
        t = t[m.end():]
    if "@" in t:
        t = t.split("@")[-1]
    t = re.split(r"[/?#]", t, maxsplit=1)[0]
    host, port = _host_port(t)
    ip = _as_ip(host)
    if ip is not None:
        return ("ip", ip, port)
    return ("host", host, port)


def _host_matches(target_host: str, cand: str, allow_sub: bool) -> bool:
    """Fronteira de RÓTULO: `example.com` cobre `example.com` e (com
    subdomínios) `api.example.com`, nunca `evil-example.com` nem
    `example.com.evil.com`."""
    t = target_host.strip(".").lower()
    c = cand.strip(".").lower()
    if not t or not c:
        return False
    if c == t:
        return True
    return allow_sub and c.endswith("." + t)


def _covers_one(spec: tuple, cand_host: str, cand_port, allow_sub: bool) -> bool:
    kind, val, tport = spec
    # porta: só rejeita quando AMBOS a conhecem e diferem (não inventa portas)
    if tport is not None and cand_port is not None and tport != cand_port:
        return False
    if kind == "net":
        ip = _as_ip(cand_host)
        return ip is not None and ip.version == val.version and ip in val
    if kind == "ip":
        ip = _as_ip(cand_host)
        return ip is not None and ip == val
    # alvo por nome: um candidato que é IP nunca casa (sem DNS — determinístico)
    if _as_ip(cand_host) is not None:
        return False
    return _host_matches(val, cand_host, allow_sub)


def _escalares(v) -> str:
    if isinstance(v, dict):
        v = list(v.values())
    if isinstance(v, (list, tuple)):
        return " ".join(_escalares(x) for x in v)
    return str(v) if isinstance(v, (str, int, float)) else ""


def _candidates(spec, args: dict) -> list:
    """Destinos de rede (host, porta|None) que a operação quer contactar.
    Reutiliza os extractores de proveniência da policy (_DESTINO/_NET_ARG) e
    acrescenta derivação de porta a partir do esquema da URL."""
    texto = _escalares(args)
    if getattr(spec, "name", "") == "run":
        texto = texto.replace("'", "").replace('"', "")
    out = []
    for m in _URL.finditer(texto):
        host, p = _host_port(m.group(3))
        port = int(m.group(4)) if m.group(4) else (p or _SCHEME_PORT.get(m.group(1).lower()))
        if host:
            out.append((host, port))
    for m in _DESTINO.finditer(texto):
        g = next((x for x in m.groups()[1:] if x), None)
        if g:
            h, p = _host_port(g)
            if h:
                out.append((h, p))
    for m in _NET_ARG.finditer(texto):
        h, p = _host_port(m.group(1).split("@")[-1])
        if h:
            out.append((h, p))
    return out


def _resolve_path(args: dict, wd) -> Optional[Path]:
    raw = str(args.get("path", "") or "")
    if not raw:
        return None
    try:
        base = Path(wd).resolve() if wd else Path.cwd()
        p = (base / raw) if not raw.startswith("/") else Path(raw)
        return p.resolve()      # segue symlinks e normaliza '..'
    except OSError:
        return None


def _under_any(p: Path, roots) -> bool:
    for r in roots:
        try:
            rp = Path(r).resolve()
        except OSError:
            continue
        if p == rp or rp in p.parents:
            return True
    return False


# ---------------------------------------------------------------------------
# AuthorizationScope — imutável e assinado
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class AuthorizationScope:
    scope_id: str
    origin: str                      # SÓ "human_cli" é válido
    task_id: str                     # ligação à task (um scope não migra de task)
    targets: tuple = ()              # alvos de rede (host/ip/cidr/url, opcional porta)
    fs_roots: tuple = ()             # raízes FS adicionais autorizadas (absolutas)
    risk_classes: frozenset = field(default_factory=frozenset)   # frozenset[RiskLevel]
    capabilities: frozenset = field(default_factory=frozenset)   # frozenset[str] (MAIÚSCULAS)
    allow_subdomains: bool = True
    created_at: float = 0.0
    expires_at: float = 0.0
    fingerprint: str = ""
    signature: str = ""

    # -- integridade ----------------------------------------------------
    def _content(self) -> bytes:
        return json.dumps({
            "v": 1,
            "scope_id": self.scope_id,
            "origin": self.origin,
            "task_id": self.task_id,
            "targets": sorted(self.targets),
            "fs_roots": sorted(self.fs_roots),
            "risk_classes": sorted(r.value for r in self.risk_classes),
            "capabilities": sorted(self.capabilities),
            "allow_subdomains": bool(self.allow_subdomains),
            "created_at": self.created_at,
            "expires_at": self.expires_at,
        }, sort_keys=True, separators=(",", ":")).encode()

    def _signed(self, key: bytes) -> "AuthorizationScope":
        canon = self._content()
        return replace(self,
                       fingerprint=hashlib.sha256(canon).hexdigest()[:32],
                       signature=hmac.new(key, canon, hashlib.sha256).hexdigest())

    def verify(self, key: bytes, *, task_id: Optional[str] = None) -> tuple:
        """(ok, motivo). Qualquer mutação do conteúdo, origem não humana, chave
        errada ou religação a outra task falha — fail-closed."""
        if self.origin != "human_cli":
            return False, f"origem não humana: {self.origin!r}"
        canon = self._content()
        if hashlib.sha256(canon).hexdigest()[:32] != self.fingerprint:
            return False, "fingerprint não corresponde ao conteúdo"
        expected = hmac.new(key, canon, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, self.signature or ""):
            return False, "assinatura inválida (conteúdo adulterado ou chave errada)"
        if task_id is not None and self.task_id != task_id:
            return False, f"scope ligado a outra task ({self.task_id!r})"
        return True, ""

    def is_expired(self, now: Optional[float] = None) -> bool:
        return (now if now is not None else time.time()) >= self.expires_at

    # -- serialização ---------------------------------------------------
    def to_dict(self) -> dict:
        return {
            "scope_id": self.scope_id, "origin": self.origin, "task_id": self.task_id,
            "targets": list(self.targets), "fs_roots": list(self.fs_roots),
            "risk_classes": sorted(r.value for r in self.risk_classes),
            "capabilities": sorted(self.capabilities),
            "allow_subdomains": bool(self.allow_subdomains),
            "created_at": self.created_at, "expires_at": self.expires_at,
            "fingerprint": self.fingerprint, "signature": self.signature,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "AuthorizationScope":
        return cls(
            scope_id=str(d["scope_id"]), origin=str(d["origin"]),
            task_id=str(d.get("task_id", "")),
            targets=tuple(str(x) for x in d.get("targets", ())),
            fs_roots=tuple(str(x) for x in d.get("fs_roots", ())),
            risk_classes=frozenset(RiskLevel(r) for r in d.get("risk_classes", ())),
            capabilities=frozenset(str(c).upper() for c in d.get("capabilities", ())),
            allow_subdomains=bool(d.get("allow_subdomains", True)),
            created_at=float(d["created_at"]), expires_at=float(d["expires_at"]),
            fingerprint=str(d.get("fingerprint", "")), signature=str(d.get("signature", "")))

    def audit_fields(self) -> dict:
        """Campos para o event log. NUNCA inclui a chave nem a assinatura
        completa (só um prefixo), para não facilitar oráculos."""
        return {
            "scope_id": self.scope_id, "origin": self.origin, "task_id": self.task_id,
            "fingerprint": self.fingerprint, "targets": list(self.targets),
            "fs_roots": list(self.fs_roots),
            "risk_classes": sorted(r.value for r in self.risk_classes),
            "capabilities": sorted(self.capabilities),
            "allow_subdomains": bool(self.allow_subdomains),
            "expires_at": self.expires_at,
        }

    # -- cobertura ------------------------------------------------------
    def covers(self, spec, args: dict, risk: RiskLevel, wd) -> tuple:
        """(coberto, motivo). Determinístico. Dimensões independentes:
        capacidade, risco, alvo de rede, raiz FS. Qualquer uma falhada -> fora."""
        # 1) capacidade: scope sem capacidades = sem restrição; tool universal
        #    (capabilities vazias) passa sempre.
        spec_caps = {c.upper() for c in (getattr(spec, "capabilities", ()) or ())}
        if self.capabilities and spec_caps and not (self.capabilities & spec_caps):
            return False, f"capacidade {sorted(spec_caps)} fora do scope {sorted(self.capabilities)}"
        # 2) risco: read-only/escrita local não precisam de autorização de risco
        if risk not in _SEM_FRICCAO and risk not in self.risk_classes:
            return False, f"risco {risk.value} fora do scope"
        # 3) alvos de rede: qualquer operação com destino identificável OU
        #    classificada EXTERNAL tem de cair num alvo autorizado
        cands = _candidates(spec, args)
        if risk == RiskLevel.EXTERNAL or cands:
            if not cands:
                return False, "destino externo não identificável (não se prova dentro do scope)"
            for host, port in cands:
                if not any(_covers_one(_target_spec(t), host, port, self.allow_subdomains)
                           for t in self.targets):
                    return False, f"destino {host!r} fora do scope"
        # 4) raízes FS adicionais (só quando declaradas e o caminho é resolúvel)
        if self.fs_roots and getattr(spec, "name", "") in ("write_file", "delete"):
            p = _resolve_path(args, wd)
            if p is not None and not _under_any(p, self.fs_roots):
                return False, f"caminho {str(p)!r} fora das raízes autorizadas"
        return True, ""

    # -- derivação monotónica (herança para sub-tasks/equipa/compensação) --
    def derive(self, *, child_task_id: str, key: bytes, scope_id: Optional[str] = None,
               targets=None, risk_classes=None, capabilities=None, fs_roots=None,
               ttl: Optional[float] = None, now: Optional[float] = None) -> "AuthorizationScope":
        """Scope-filho IGUAL ou MAIS ESTREITO, religado a `child_task_id`. Qualquer
        tentativa de ALARGAR (alvo/risco/capacidade/FS/expiry) levanta ScopeError —
        a monotonicidade é provada, não assumida."""
        now = now if now is not None else time.time()
        c_targets = tuple(targets) if targets is not None else self.targets
        c_risk = frozenset(risk_classes) if risk_classes is not None else self.risk_classes
        c_caps = (frozenset(c.upper() for c in capabilities)
                  if capabilities is not None else self.capabilities)
        c_fs = tuple(fs_roots) if fs_roots is not None else self.fs_roots
        c_expires = round(now, 3) + float(ttl) if ttl is not None else self.expires_at

        # alvos: cada alvo-filho tem de estar DENTRO da cobertura do pai
        for t in c_targets:
            if not self._target_within_parent(t):
                raise ScopeError(f"alvo {t!r} alarga o scope-pai")
        # risco: subconjunto
        if not c_risk <= self.risk_classes:
            raise ScopeError(f"classes de risco {sorted(r.value for r in c_risk - self.risk_classes)} alargam o scope-pai")
        # capacidades: pai vazio = universal (filho pode restringir); pai restrito
        # exige filho subconjunto e não-vazio (vazio = universal = alargar)
        if self.capabilities:
            if not c_caps or not c_caps <= self.capabilities:
                raise ScopeError("capacidades alargam o scope-pai")
        # FS: pai vazio = sem restrição (filho pode restringir); pai restrito
        # exige cada raiz-filha dentro de uma raiz-pai e filho não-vazio
        if self.fs_roots:
            if not c_fs:
                raise ScopeError("remover as raízes FS alarga o scope-pai")
            for r in c_fs:
                try:
                    rp = Path(r).resolve()
                except OSError as e:
                    raise ScopeError(f"raiz FS inválida {r!r}: {e}")
                if not _under_any(rp, self.fs_roots):
                    raise ScopeError(f"raiz FS {r!r} fora das raízes do scope-pai")
        # expiry: nunca mais tarde que o pai
        if c_expires > self.expires_at:
            raise ScopeError("expiry da filha é posterior à do pai")
        child = AuthorizationScope(
            scope_id=scope_id or f"{self.scope_id}~{uuid.uuid4().hex[:6]}",
            origin="human_cli",      # herda a autoridade humana original
            task_id=child_task_id,
            targets=tuple(sorted(c_targets)), fs_roots=tuple(sorted(c_fs)),
            risk_classes=frozenset(c_risk),
            capabilities=frozenset(c_caps),
            allow_subdomains=self.allow_subdomains,
            created_at=round(now, 3), expires_at=c_expires,
            fingerprint="", signature="")
        return child._signed(key)

    def _target_within_parent(self, t: str) -> bool:
        kind, val, _ = _target_spec(t)
        for p in self.targets:
            pk, pv, _ = _target_spec(p)
            if kind == "host" and pk == "host" and _host_matches(pv, val, self.allow_subdomains):
                return True
            if kind == "ip" and pk == "net" and val.version == pv.version and val in pv:
                return True
            if kind == "ip" and pk == "ip" and val == pv:
                return True
            if kind == "net" and pk == "net" and val.version == pv.version and val.subnet_of(pv):
                return True
        return False


# ---------------------------------------------------------------------------
# Chave de assinatura por instalação (fora do JSON da task)
# ---------------------------------------------------------------------------
def scope_key(config) -> bytes:
    """Chave HMAC por instalação em state_root/authorization/scope.key (0600).
    Criada na primeira utilização; nunca sai do disco local nem entra no estado
    da task. É isto que impede que um JSON de scope editado à mão (ou gerado por
    um modelo) seja aceite sem reassinatura."""
    p = Path(config.authorization_key_path)
    if p.parent.is_symlink():
        raise ScopeError("diretório da chave de scope é um symlink: recusado")
    p.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(p.parent, 0o700)
    except OSError:
        pass
    try:
        return _read_scope_key(p)
    except FileNotFoundError:
        pass
    # criação atómica: temporário 0600 completo e fsync'd, depois link() ao nome final.
    # link() nunca substitui nem segue um destino existente (EEXIST), por isso dois
    # processos convergem na mesma chave e ninguém lê uma chave parcial.
    fd, tmp = tempfile.mkstemp(dir=str(p.parent), suffix=".keytmp")
    try:
        with os.fdopen(fd, "wb") as f:
            os.fchmod(f.fileno(), 0o600)
            f.write(secrets.token_bytes(_SCOPE_KEY_LEN))
            f.flush()
            os.fsync(f.fileno())
        try:
            os.link(tmp, str(p))
        except FileExistsError:        # corrida (ou symlink no destino): não substitui
            pass
    finally:
        os.unlink(tmp)
    dfd = os.open(str(p.parent), os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
    try:
        os.fsync(dfd)
    except OSError:
        pass
    finally:
        os.close(dfd)
    return _read_scope_key(p)


_SCOPE_KEY_LEN = 32


def _read_scope_key(p: Path) -> bytes:
    """Lê a chave sem seguir symlinks e exige exatamente 32 bytes (fail-closed)."""
    try:
        fd = os.open(str(p), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)   # FIFO não bloqueia
    except OSError as e:
        if isinstance(e, FileNotFoundError):
            raise
        raise ScopeError(f"chave de scope ilegível ou symlink ({p.name}): recusado") from e
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise ScopeError(f"chave de scope não é um ficheiro regular ({p.name}): recusado")
    with os.fdopen(fd, "rb") as f:
        key = f.read(_SCOPE_KEY_LEN + 1)
    if len(key) != _SCOPE_KEY_LEN:
        raise ScopeError(f"chave de scope inválida (tamanho != {_SCOPE_KEY_LEN}): recusado")
    return key


# ---------------------------------------------------------------------------
# Construção a partir da CLI — a ÚNICA via de criação (origem humana)
# ---------------------------------------------------------------------------
def _parse_ttl(s: str) -> float:
    s = s.strip().lower()
    m = re.fullmatch(r"(\d+)\s*([smhd]?)", s)
    if not m:
        raise ScopeError(f"ttl inválido: {s!r} (usa 3600, 30m, 2h, 1d)")
    n = int(m.group(1))
    mult = {"": 1, "s": 1, "m": 60, "h": 3600, "d": 86400}[m.group(2)]
    secs = n * mult
    if secs <= 0:
        raise ScopeError("ttl tem de ser positivo")
    if secs > MAX_TTL_SECONDS:
        raise ScopeError(f"ttl acima do tecto ({MAX_TTL_SECONDS}s / 30d)")
    return float(secs)


def parse_spec(spec_str: str) -> dict:
    """Gramática explícita e auditável: `chave=val;chave=val`. Chaves:
    targets, paths, risk, caps, ttl, id, subdomains. Determinística, sem LLM."""
    out = {"targets": [], "paths": [], "risk": set(), "caps": set(),
           "ttl": None, "id": "", "subdomains": True}
    known = set(out)
    for part in spec_str.split(";"):
        part = part.strip()
        if not part:
            continue
        if "=" not in part:
            raise ScopeError(f"segmento sem '=': {part!r}")
        k, _, v = part.partition("=")
        k, v = k.strip().lower(), v.strip()
        if k not in known:
            raise ScopeError(f"chave desconhecida: {k!r} (válidas: {sorted(known)})")
        if k == "targets":
            out["targets"] += [x.strip() for x in v.split(",") if x.strip()]
        elif k == "paths":
            out["paths"] += [str(Path(x.strip()).expanduser().resolve())
                             for x in v.split(",") if x.strip()]
        elif k == "risk":
            for r in (x.strip().upper() for x in v.split(",") if x.strip()):
                try:
                    out["risk"].add(RiskLevel(r))
                except ValueError:
                    raise ScopeError(f"risco inválido: {r!r} (válidos: {[e.value for e in RiskLevel]})")
        elif k == "caps":
            for c in (x.strip().upper() for x in v.split(",") if x.strip()):
                if c not in CAPABILITIES:
                    raise ScopeError(f"capacidade inválida: {c!r} (válidas: {list(CAPABILITIES)})")
                out["caps"].add(c)
        elif k == "ttl":
            out["ttl"] = _parse_ttl(v)
        elif k == "id":
            out["id"] = v
        elif k == "subdomains":
            out["subdomains"] = v.lower() in ("1", "yes", "true", "sim", "y", "on")
    # alvos de rede são validados agora (falha cedo, não a meio da execução)
    for t in out["targets"]:
        kind, _, _ = _target_spec(t)
        host = _target_spec(t)[1]
        if kind == "host" and not host:
            raise ScopeError(f"alvo inválido: {t!r}")
    if not (out["targets"] or out["paths"] or out["risk"] or out["caps"]):
        raise ScopeError("scope vazio: declara pelo menos targets, paths, risk ou caps")
    return out


def build_from_cli(spec_str: str, *, task_id: str, config,
                   now: Optional[float] = None) -> AuthorizationScope:
    """Constrói e assina um scope a partir da flag humana `--authorize`. Esta é
    a ÚNICA via de criação (além de `derive()`): origem fixada a `human_cli` e
    assinatura com a chave por instalação."""
    p = parse_spec(spec_str)
    now = now if now is not None else time.time()
    ttl = p["ttl"] if p["ttl"] is not None else DEFAULT_TTL_SECONDS
    scope = AuthorizationScope(
        scope_id=p["id"] or f"auth-{uuid.uuid4().hex[:8]}",
        origin="human_cli", task_id=task_id,
        targets=tuple(sorted(p["targets"])), fs_roots=tuple(sorted(p["paths"])),
        risk_classes=frozenset(p["risk"]), capabilities=frozenset(p["caps"]),
        allow_subdomains=bool(p["subdomains"]),
        created_at=round(now, 3), expires_at=round(now + ttl, 3),
        fingerprint="", signature="")
    return scope._signed(scope_key(config))


# ---------------------------------------------------------------------------
# Pré-flight (uma vez por run) e gate (por operação)
# ---------------------------------------------------------------------------
@dataclass
class LoadResult:
    scope: Optional[AuthorizationScope]
    code: str = ""          # "" | "SCOPE_EXPIRED" | "SCOPE_INVALID"
    reason: str = ""


def load_for_run(task, config) -> LoadResult:
    """Lê e VALIDA o scope da task (assinatura + ligação à task + expiry) uma vez
    à entrada de run()/resume. Sem scope -> LoadResult(None) (comportamento
    atual intacto). Inválido/expirado -> código para a run() parar e pedir humano."""
    ctx = task.context if isinstance(task.context, dict) else {}
    raw = ctx.get("authorization_scope")
    if not raw:
        return LoadResult(None)
    try:
        scope = AuthorizationScope.from_dict(raw)
    except Exception as e:  # noqa: BLE001 - estrutura corrompida é SCOPE_INVALID
        return LoadResult(None, "SCOPE_INVALID", f"estrutura inválida: {type(e).__name__}: {e}")
    ok, why = scope.verify(scope_key(config), task_id=task.id)
    if not ok:
        return LoadResult(None, "SCOPE_INVALID", why)
    if scope.is_expired():
        return LoadResult(None, "SCOPE_EXPIRED", f"expirou em {scope.expires_at}")
    return LoadResult(scope)


@dataclass
class ScopeGate:
    status: str                 # IN_SCOPE | OUT_OF_SCOPE
    decision: PolicyResult      # decisão a aplicar quando IN_SCOPE
    reason: str = ""
    detail: dict = field(default_factory=dict)


def scope_gate(scope: Optional[AuthorizationScope], policy_result: PolicyResult,
               spec, args: dict, wd, task) -> ScopeGate:
    """Autoridade de scope, PURA, a seguir à PolicyEngine. Nunca anula DENY nem
    human_only (soberanos); dentro do scope converte CONFIRM->ALLOW (fricção
    removida); fora do scope devolve OUT_OF_SCOPE (a run() PARA)."""
    if scope is None:
        return ScopeGate(IN_SCOPE, policy_result)          # sem scope: inalterado
    if policy_result.decision == Decision.DENY:
        return ScopeGate(IN_SCOPE, policy_result)          # DENY soberano
    if scope.is_expired():
        # o TTL vale por operação, não só à entrada do run: um run longo não
        # continua a autorizar depois de expires_at (pára e pede humano)
        return ScopeGate(OUT_OF_SCOPE, policy_result, f"SCOPE_EXPIRED: expirou em {scope.expires_at}",
                         {"tool": getattr(spec, "name", ""), "risk": policy_result.risk.value,
                          "scope_id": scope.scope_id, "fingerprint": scope.fingerprint,
                          "code": "SCOPE_EXPIRED"})
    covered, reason = scope.covers(spec, args, policy_result.risk, wd)
    if not covered:
        return ScopeGate(OUT_OF_SCOPE, policy_result, reason,
                         {"tool": getattr(spec, "name", ""), "risk": policy_result.risk.value,
                          "scope_id": scope.scope_id, "fingerprint": scope.fingerprint})
    if policy_result.decision == Decision.CONFIRM and not policy_result.human_only:
        return ScopeGate(IN_SCOPE, PolicyResult(
            Decision.ALLOW, policy_result.risk,
            f"scope {scope.scope_id} autoriza (fp {scope.fingerprint[:12]}): {policy_result.reason}"))
    # ALLOW mantém-se ALLOW; CONFIRM human_only mantém-se CONFIRM (soberano)
    return ScopeGate(IN_SCOPE, policy_result)

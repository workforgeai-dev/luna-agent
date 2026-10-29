"""Ferramentas de segurança/OSINT do HOST (missão M-A: bridge capability→tool).

O agente razoa em CAPACIDADES (RECON, ENUMERATION, WEB, OSINT, FORENSICS, RE,
WIFI, TI) e não em executáveis; este módulo registra como ToolSpecs as
ferramentas JÁ instaladas no sistema, mapeando cada uma à capacidade que serve.
Nada é instalado aqui: binário ausente = ferramenta não registada (ausência
honesta, nunca erro a meio de uma task), e `sectool_status()` dá ao doctor a
lista do que existe e do que falta.

Princípios herdados do core (agent/tools.py) e do precedente mediatools:
- argv directo, SEM shell (sem injecção); caminhos de ficheiros resolvidos pelo
  ToolContext (fuga de workspace bloqueada); wordlists/referências de sistema
  podem ser absolutas porque só são LIDAS.
- Risco por efeito real, não por intenção: falar à rede é EXTERNAL (confirma no
  STANDARD); analisar ficheiro local é READ_ONLY; crack local escreve potfile
  fora do workspace, logo SAFE_WRITE. A decisão é sempre do PolicyEngine — aqui
  só se declara.
- Precisam de root (tcpdump, responder) ou são REPLs interactivos (msfconsole,
  gdb): NÃO são registados — uma ToolSpec é one-shot com timeout. Ficam no
  inventário do doctor como disponíveis-manuais.
- Saída de ferramenta é EVIDÊNCIA, não facto: cabe à camada epistémica
  classificar o que o output prova. Este módulo nunca interpreta.
"""
from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

from .contracts import RiskLevel
from .tools import (ToolContext, ToolError, ToolSpec, _cauda_do_ficheiro, _confine,
                    _limites_do_passo, _preexec_run, _sandbox_env)

# tecto de saída por chamada (mesma ordem de grandeza do _run do core)
_MAX_OUT = 8000

# P0-B: só estas capabilities precisam de egress. Ferramentas forenses,
# malware, cracking local, threat-intel offline e reverse engineering correm
# no netns próprio (rede negada) como qualquer outro código não confiável.
_NETWORK_CAPABILITIES = frozenset({"RECON", "WEB", "ENUMERATION", "OSINT", "IDENTITY"})


def _precisa_de_rede(defn: "SecToolDef") -> bool:
    return str(getattr(defn, "capability", "")) in _NETWORK_CAPABILITIES

_GOBUSTER_MODES = {"dir", "dns", "vhost", "fuzz", "s3", "gcs", "az"}


def _which(name: str) -> Optional[str]:
    return shutil.which(name)


def _req(args: dict, key: str) -> str:
    v = str(args.get(key, "")).strip()
    if not v:
        raise ToolError(f"argumento obrigatório em falta: {key}")
    return v


def _extra(args: dict) -> list[str]:
    """Flags livres adicionais. Sem shell, um elemento = um argv; nunca vira
    injecção — e a chamada em si continua gated pelo risco da ferramenta."""
    raw = args.get("extra")
    if not raw:
        return []
    if isinstance(raw, str):
        import shlex
        return shlex.split(raw)
    return [str(x) for x in raw]


def _ws(ctx: ToolContext, raw: str) -> Path:
    """Resolve caminho DENTRO do workspace (levanta ToolError se fugir)."""
    return ctx.resolve(raw)


@dataclass
class SecToolDef:
    """Definição declarativa de uma ferramenta do host. `build(args, ctx)`
    devolve o argv (sem o binário, que é resolvido por _which na execução)."""
    name: str
    bin: str
    capability: str
    description: str
    risk_level: RiskLevel
    read_only: bool
    timeout: int
    input_schema: dict
    build: Callable[[dict, ToolContext], list]
    exit_ok: tuple = (0,)          # códigos de exit que contam como sucesso
    exit_note: dict = field(default_factory=dict)  # exit -> nota prefixada ao output


# ---------------------------------------------------------------------------
# Construtores de argv por ferramenta (target = string; ficheiros = workspace)
# ---------------------------------------------------------------------------
def _b_nmap(a, ctx):
    return [*_extra(a), _req(a, "target")]


def _b_masscan(a, ctx):
    return ["-p", _req(a, "ports"), *_extra(a), _req(a, "target")]


def _b_httpx(a, ctx):
    return ["-u", _req(a, "target"), *_extra(a)]


def _b_subfinder(a, ctx):
    return ["-d", _req(a, "domain"), *_extra(a)]


def _b_amass(a, ctx):
    return ["enum", "-d", _req(a, "domain"), *_extra(a)]


def _b_theharvester(a, ctx):
    return ["-d", _req(a, "domain"), "-b", str(a.get("source") or "crtsh"), *_extra(a)]


def _b_sherlock(a, ctx):
    return [_req(a, "username"), *_extra(a)]


def _b_maigret(a, ctx):
    return [_req(a, "username"), *_extra(a)]


def _b_spiderfoot(a, ctx):
    return ["-s", _req(a, "target"), *_extra(a)]


def _b_nuclei(a, ctx):
    return ["-u", _req(a, "target"), *_extra(a)]


def _b_whatweb(a, ctx):
    return [*_extra(a), _req(a, "target")]


def _b_nikto(a, ctx):
    return ["-h", _req(a, "target"), *_extra(a)]


def _b_wpscan(a, ctx):
    return ["--url", _req(a, "url"), *_extra(a)]


def _b_gobuster(a, ctx):
    mode = _req(a, "mode").lower()
    if mode not in _GOBUSTER_MODES:
        raise ToolError(f"mode inválido: {mode!r} (válidos: {', '.join(sorted(_GOBUSTER_MODES))})")
    return [mode, "-u", _req(a, "url"), "-w", _req(a, "wordlist"), *_extra(a)]


def _b_ffuf(a, ctx):
    return ["-u", _req(a, "url"), "-w", _req(a, "wordlist"), *_extra(a)]


def _b_ferox(a, ctx):
    argv = ["-u", _req(a, "url"), *_extra(a)]
    if a.get("wordlist"):
        argv += ["-w", str(a["wordlist"])]
    return argv


def _b_sqlmap(a, ctx):
    argv = ["-u", _req(a, "url"), *_extra(a)]
    # sqlmap sem --batch é REPL e morria no timeout; exigir não-interactivo
    if not any(x.startswith("--batch") or x.startswith("--flush-session") for x in argv):
        argv.append("--batch")
    return argv


def _b_hydra(a, ctx):
    # listas de login/password via extra (-l/-L/-p/-P); referências de sistema
    # (wordlists) são só lidas — nunca escritas.
    return [*_extra(a), _req(a, "target"), _req(a, "service")]


def _b_aircrack(a, ctx):
    return [*_extra(a), str(_ws(ctx, _req(a, "capture")))]


def _b_hashcat(a, ctx):
    return ["-m", str(_req(a, "mode")), str(_ws(ctx, _req(a, "hash_file"))), *_extra(a)]


def _b_john(a, ctx):
    return [str(_ws(ctx, _req(a, "hash_file"))), *_extra(a)]


def _b_clamscan(a, ctx):
    return [str(_ws(ctx, _req(a, "path"))), *_extra(a)]


def _b_yara(a, ctx):
    return [*_extra(a), str(_ws(ctx, _req(a, "rule"))), str(_ws(ctx, _req(a, "target")))]


def _b_searchsploit(a, ctx):
    return [*_extra(a), _req(a, "query")]


def _b_file(a, ctx):
    return [str(_ws(ctx, _req(a, "path"))), *_extra(a)]


def _b_objdump(a, ctx):
    return [*_extra(a), str(_ws(ctx, _req(a, "path")))]


# ---------------------------------------------------------------------------
# Catálogo: capacidade -> ferramenta. Nomes verbais (o planner pede CAPACIDADE;
# o binário é detalhe de implementação). Ordem = ordem de apresentação.
# ---------------------------------------------------------------------------
def _defs() -> list[SecToolDef]:
    E, R, S = RiskLevel.EXTERNAL, RiskLevel.READ_ONLY, RiskLevel.SAFE_WRITE
    return [
        SecToolDef("net_scan", "nmap", "RECON",
                   "Scan de portas/serviços a UM alvo (ex.: nmap -sV host). Só para "
                   "alvos autorizados na missão; confirmação obrigatória (EXTERNAL).",
                   E, False, 300, {"target": "str(host/CIDR)", "extra": "list[str]?"}, _b_nmap),
        SecToolDef("mass_scan", "masscan", "RECON",
                   "Scan de portas em larga escala (rápido, sem handshake completo).",
                   E, False, 300, {"target": "str(CIDR)", "ports": "str(ex.: 80,443)",
                                   "extra": "list[str]?"}, _b_masscan),
        SecToolDef("web_probe", "httpx", "WEB",
                   "Sonda HTTP(s): valida hosts vivos, títulos, techs, status codes.",
                   E, False, 180, {"target": "str(url/host)", "extra": "list[str]?"}, _b_httpx),
        SecToolDef("sub_domains", "subfinder", "ENUMERATION",
                   "Descoberta passiva de subdomínios (fontes públicas).",
                   E, False, 180, {"domain": "str", "extra": "list[str]?"}, _b_subfinder),
        SecToolDef("amass_enum", "amass", "ENUMERATION",
                   "Mapeamento de superfície externa (DNS/ASN/subdomínios).",
                   E, False, 300, {"domain": "str", "extra": "list[str]?"}, _b_amass),
        SecToolDef("osint_emails", "theHarvester", "OSINT",
                   "Colheita de emails/nomes/hosts por domínio em fontes públicas.",
                   E, False, 300, {"domain": "str", "source": "str?(ex.: crtsh)",
                                   "extra": "list[str]?"}, _b_theharvester),
        SecToolDef("osint_usernames", "sherlock", "OSINT",
                   "Procura de um username em centenas de plataformas públicas.",
                   E, False, 180, {"username": "str", "extra": "list[str]?"}, _b_sherlock),
        SecToolDef("osint_identity", "maigret", "OSINT",
                   "Pesquisa de identidade por username (perfil mais rico que sherlock).",
                   E, False, 300, {"username": "str", "extra": "list[str]?"}, _b_maigret),
        SecToolDef("osint_spiderfoot", "spiderfoot", "OSINT",
                   "Correlação OSINT automatizada sobre um alvo (scan CLI).",
                   E, False, 600, {"target": "str", "extra": "list[str]?"}, _b_spiderfoot),
        SecToolDef("vuln_scan", "nuclei", "WEB",
                   "Scan de vulnerabilidades por templates (nuclei-templates locais).",
                   E, False, 600, {"target": "str(url)", "extra": "list[str]?"}, _b_nuclei),
        SecToolDef("web_tech", "whatweb", "WEB",
                   "Identificação de tecnologias web de um site.",
                   E, False, 120, {"target": "str(url)", "extra": "list[str]?"}, _b_whatweb),
        SecToolDef("web_nikto", "nikto", "WEB",
                   "Scan clássico de misconfigurations em servidores web.",
                   E, False, 600, {"target": "str(host/url)", "extra": "list[str]?"}, _b_nikto),
        SecToolDef("wpscan_site", "wpscan", "WEB",
                   "Scan a um site WordPress (versões, plugins, users).",
                   E, False, 300, {"url": "str", "extra": "list[str]?"}, _b_wpscan),
        SecToolDef("dir_bruteforce", "gobuster", "ENUMERATION",
                   "Descoberta de directórios/DNS/vhosts por wordlist "
                   "(wordlist de sistema pode ser caminho absoluto — só leitura).",
                   E, False, 300, {"mode": "str(dir|dns|vhost|fuzz|s3|gcs|az)",
                                   "url": "str", "wordlist": "str", "extra": "list[str]?"},
                   _b_gobuster),
        SecToolDef("ffuf_fuzz", "ffuf", "ENUMERATION",
                   "Fuzzing web rápido com wordlist (usar FUZZ no url).",
                   E, False, 300, {"url": "str", "wordlist": "str",
                                   "extra": "list[str]?"}, _b_ffuf),
        SecToolDef("ferox_scan", "feroxbuster", "ENUMERATION",
                   "Descoberta recursiva de conteúdo com wordlist.",
                   E, False, 600, {"url": "str", "wordlist": "str?",
                                   "extra": "list[str]?"}, _b_ferox),
        SecToolDef("sqli_test", "sqlmap", "WEB",
                   "Teste de injecção SQL (não-interactivo: --batch automático).",
                   E, False, 600, {"url": "str", "extra": "list[str]?"}, _b_sqlmap),
        SecToolDef("brute_login", "hydra", "IDENTITY",
                   "Brute-force de login num serviço (credenciais via extra -l/-L/-p/-P). "
                   "Só em laboratório/alvo autorizado.",
                   E, False, 600, {"target": "str(host)", "service": "str(ssh|ftp|http-...)",
                                   "extra": "list[str]?"}, _b_hydra),
        SecToolDef("wifi_crack", "aircrack-ng", "WIFI",
                   "Análise/cracking de captura WPA (ficheiro .cap do workspace) — "
                   "análise local, não escuta.",
                   S, False, 600, {"capture": "str(.cap no workspace)",
                                   "extra": "list[str]?"}, _b_aircrack),
        SecToolDef("hash_crack", "hashcat", "FORENSICS",
                   "Cracking de hashes com GPU/CPU (hash_file no workspace; "
                   "wordlist via extra). Escreve potfile do utilizador.",
                   S, False, 600, {"mode": "int(código hashcat)", "hash_file": "str",
                                   "extra": "list[str]?"}, _b_hashcat),
        SecToolDef("john_crack", "john", "FORENSICS",
                   "Cracking de hashes (John the Ripper; hash_file no workspace).",
                   S, False, 600, {"hash_file": "str", "extra": "list[str]?"}, _b_john),
        SecToolDef("malware_scan", "clamscan", "MALWARE_ANALYSIS",
                   "Antivírus ClamAV sobre ficheiro/pasta do workspace. "
                   "exit 1 = ameaças encontradas (scan bem-sucedido!).",
                   R, True, 600, {"path": "str", "extra": "list[str]?"}, _b_clamscan,
                   exit_ok=(0, 1), exit_note={1: "AMEAÇAS DETECTADAS"}),
        SecToolDef("yara_scan", "yara", "MALWARE_ANALYSIS",
                   "Scan de ficheiro(s) do workspace com regra YARA do workspace.",
                   R, True, 120, {"rule": "str(.yar/.yara)", "target": "str",
                                  "extra": "list[str]?"}, _b_yara),
        SecToolDef("cve_lookup", "searchsploit", "THREAT_INTELLIGENCE",
                   "Procura de exploits/PoCs na base Exploit-DB local (offline).",
                   R, True, 120, {"query": "str", "extra": "list[str]?"}, _b_searchsploit),
        SecToolDef("file_id", "file", "FORENSICS",
                   "Identificação de tipo real de ficheiro (magic bytes).",
                   R, True, 30, {"path": "str", "extra": "list[str]?"}, _b_file),
        SecToolDef("disasm_file", "objdump", "REVERSE_ENGINEERING",
                   "Disassembly de binário do workspace (objdump -d por omissão).",
                   R, True, 120, {"path": "str", "extra": "list[str]?"}, _b_objdump),
    ]


# ---------------------------------------------------------------------------
# Execução genérica (argv, sem shell) + registo
# ---------------------------------------------------------------------------
def _run_sectool(defn: SecToolDef, args: dict, ctx: ToolContext) -> tuple[bool, str, str]:
    try:
        binpath = _which(defn.bin)
    except OSError:  # noqa: BLE001  (defensivo: which não deve falhar, mas falha-cedo)
        binpath = None
    if not binpath:
        return False, "", (f"{defn.bin} não instalado no sistema "
                           f"(capacidade {defn.capability} indisponível)")
    try:
        argv = defn.build(args, ctx)
    except ToolError as e:
        return False, "", str(e)
    # P0-B: a rede é excepção EXPLÍCITA e só para capabilities de rede
    # (RECON/WEB/ENUMERATION/OSINT/IDENTITY). Ferramentas locais (forense,
    # malware, cracking, reverse) correm com rede negada. O isolamento de
    # ficheiros/processos e o ambiente filtrado continuam obrigatórios em
    # ambas; sem sandbox verificado não há execução (fail-closed).
    ws = ctx.working_directory.resolve()
    sbox, recusa = _confine(shlex.join([binpath, *argv]), ws, ctx.protected,
                            network=_precisa_de_rede(defn))
    if recusa:
        return False, "", recusa
    limite = min(ctx.timeout, defn.timeout)
    limites = _limites_do_passo(limite, ctx.memory_mb)
    try:
        with tempfile.TemporaryFile() as fout, tempfile.TemporaryFile() as ferr:
            r = subprocess.run(sbox, stdout=fout, stderr=ferr,
                               timeout=limite, cwd=str(ctx.working_directory),
                               stdin=subprocess.DEVNULL, close_fds=True,
                               preexec_fn=_preexec_run(
                                   limites["nproc"], timeout=limite,
                                   mem_bytes=limites["mem_bytes"],
                                   fsize_bytes=limites["fsize_bytes"],
                                   cpu_seconds=limites["cpu_seconds"]),
                               env=_sandbox_env({**os.environ, "TMPDIR": str(ws)},
                                                minimal=False))
            out = _cauda_do_ficheiro(fout, _MAX_OUT + 2000)
            err = _cauda_do_ficheiro(ferr, 2000)
    except subprocess.TimeoutExpired:
        return False, "", f"{defn.bin}: timeout ({limite}s)"
    except OSError as e:
        return False, "", f"{defn.bin}: {e}"
    ok = r.returncode in defn.exit_ok
    note = defn.exit_note.get(r.returncode, "")
    if note:
        out = f"[{note}]\n{out}"
    ctx.emit("sectool", tool=defn.name, capability=defn.capability, exit=r.returncode)
    if ok:
        return True, (out or err)[-_MAX_OUT:], ""
    return False, out[-_MAX_OUT:], (err or f"exit {r.returncode}")[-2000:]


def _spec(defn: SecToolDef) -> ToolSpec:
    return ToolSpec(
        defn.name,
        f"[{defn.capability}] {defn.description}",
        defn.risk_level,
        defn.read_only,
        lambda args, ctx, _d=defn: _run_sectool(_d, args, ctx),
        timeout=defn.timeout,
        input_schema=defn.input_schema,
        idempotent=defn.read_only,   # análise local é idempotente; rede não se assume
        capabilities=("SECURITY", "OSINT"),
    )


def register_sectools(registry: dict[str, ToolSpec]) -> list[str]:
    """Regista como ToolSpecs as ferramentas PRESENTES no sistema. Nunca
    sobrescreve uma tool existente no registry (o core manda); devolve a lista
    dos nomes efectivamente registados. Idempotente."""
    registered: list[str] = []
    for d in _defs():
        if d.name in registry:
            continue
        try:
            found = _which(d.bin)
        except OSError:
            found = None
        if not found:
            continue
        registry[d.name] = _spec(d)
        registered.append(d.name)
    return registered


def sectool_status() -> tuple[list[dict], list[str]]:
    """(presentes, ausentes) para o doctor / World Model. Não regista nada."""
    present, missing = [], []
    for d in _defs():
        try:
            found = bool(_which(d.bin))
        except OSError:
            found = False
        (present if found else missing).append(
            {"name": d.name, "bin": d.bin, "capability": d.capability,
             "risk": d.risk_level.value, "path": _which(d.bin) or ""} if found
            else d.name)
    return present, missing

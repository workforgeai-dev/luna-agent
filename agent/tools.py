"""Camada uniforme de ferramentas. Cada tool declara risco, se é read-only, se
exige confirmação, timeout e schema. Confinadas ao working_directory do projeto
(padrão FilesystemPolicy do fase4b). stdlib-only.
"""
from __future__ import annotations

import ast
import errno
import ipaddress
import json
import os
import re
import resource
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional
from urllib.parse import urlsplit

from . import state_boundary
from .contracts import RiskLevel
from .documents import Block, DoclingParser, DocParseError
from .knowledge import looks_secret


class ToolError(Exception):
    pass


@dataclass
class ToolSpec:
    name: str
    description: str
    risk_level: RiskLevel
    read_only: bool
    run: Callable[[dict, "ToolContext"], tuple[bool, str, str]]
    timeout: int = 120
    input_schema: dict[str, str] = field(default_factory=dict)
    mcp_id: str = ""          # "" = tool local; senão o id do servidor MCP de origem
    scope: str = ""           # GLOBAL | PROJECT | PRIVATE (só relevante para MCP tools)
    # missão M18: metadados de simulação/transação, aditivos ao contrato
    # existente — nunca um registo paralelo (agent/simulation.py lê estes
    # campos, nunca duplica risk_level/read_only). None/False por omissão:
    # "unsupported" é o estado honesto para qualquer tool que não os declare
    # (MCP, futuras tools locais) — nunca inferido.
    preview: Optional[Callable[[dict, "ToolContext"], Any]] = None
    postcondition_verifier: Optional[Callable[[dict, "ToolContext"], dict]] = None
    idempotent: Optional[bool] = None   # None = desconhecido; nunca assumido True
    # Freeze A3: capabilities de routing em que a tool é relevante. Vazio =
    # universal (core, MCP sem metadata): o filtro nunca esconde o que não sabe
    # classificar. Só decide o que o LLM VÊ; a policy continua por passo.
    capabilities: tuple = ()

    def to_dict(self) -> dict:
        return {"name": self.name, "description": self.description,
                "risk_level": self.risk_level.value, "read_only": self.read_only,
                "input_schema": self.input_schema, "mcp_id": self.mcp_id, "scope": self.scope,
                "supports_preview": self.preview is not None,
                "supports_postcondition_check": self.postcondition_verifier is not None,
                "idempotent": self.idempotent}


def _protected_state_dirs() -> tuple[Path, ...]:
    from .config import AgentConfig
    c = AgentConfig()
    # governor/: ledger de admissão partilhado entre processos (sec-review 2026-10-07:
    # escrevível por uma tool = symlink no .tmp / DoS / bypass da admissão)
    # Os restantes (sec-review 2026-10-08) são autoridade sem HMAC: watches/research criam
    # tasks, policies/experiments/evolution mudam decisões, control pausa/cancela, locks
    # garantem exclusão de efeitos, world entra no planeamento, missions/active.json
    # apagado = corrida sem a allow-list da missão, logs = rasto de auditoria.
    # O overlay MCP define `command` lançado FORA do bwrap e o risk_profile das tools;
    # o mesmo vale para o código dos servidores locais (mcp/servers) e para o .tmp que
    # o `doctor --fix` renomeia por cima do overlay. documents/ é o manifesto que o
    # `documents reindex` ingere no host.
    # edit-snapshots/ é o original de uma edição dirigida (`validation.edit_targets_snapshot`).
    extra = ("governor", "watches", "research", "policies", "experiments", "evolution",
             "control", "locks", "world", "missions", "logs", "documents", "edit-snapshots")
    overlay = Path(c.mcp_registry_path)
    return tuple(p.resolve() for p in (c.tasks_dir, c.checkpoints_dir, c.authorization_dir,
                                       *(c.state_root / d for d in extra),
                                       overlay, overlay.with_name(overlay.name + ".tmp"),
                                       overlay.parent / "servers"))


def _is_protected(p: Path, protected) -> bool:
    return any(p == q or q in p.parents for q in protected)


@dataclass
class ToolContext:
    working_directory: Path
    timeout: int = 120
    # Estado interno da LUNA que NENHUMA tool pode alcançar, mesmo quando o
    # working_directory é `~/ai`, `~/ai/state` ou um ancestral. A fronteira é
    # estrutural: ToolContext.resolve rejeita-os e o bwrap sobrepõe-lhes um
    # ro-bind (ver _sandbox_argv). Por omissão vêm de AI_STATE (AgentConfig).
    protected: tuple = field(default_factory=lambda: _protected_state_dirs())
    state_roots: tuple = ()
    # M26.1: canal ESTRUTURADO de saída, paralelo ao texto de `(ok, out, err)`.
    #
    # As tools de media calculam estrutura real (JSON do ffprobe, segmentos do
    # whisper com tempos e probabilidades, pares instante->frame, blocos de
    # documento com página) e achatam-na em linhas na fronteira. Reconstruí-la
    # do outro lado por regex seria adivinhar o que já se sabia. Este canal
    # resolve na ORIGEM: quem tem a estrutura emite-a, e o runtime lê.
    #
    # Ninguém é obrigado a emitir, e o texto continua a ser o que vai para o
    # modelo e para `step.output`. Só as tools que têm estrutura genuína
    # escrevem aqui, e só o runtime drena (ver AgentRuntime._wire_multimodal).
    structured: list = field(default_factory=list)
    # prefixo da marca LUNA_RUN dos processos do `run` (o id da task): o resume
    # mata o que um agente morto por SIGKILL deixou vivo (ver _mata_marcados)
    run_mark: str = ""
    # o pedido afirma um facto (verification.request_asserts): o rc=1 de um
    # predicado desmente-o e é falha, não resposta (ver _run)
    afirmacao: bool = False
    # P0-B: excepção de rede EXPLÍCITA, por passo. O runtime só a liga quando a
    # policy classificou o comando como EXTERNAL (ou loopback provado) e a
    # decisão foi autorizada; o `run` nega rede em todos os outros casos. Uma
    # tool nunca a liga a partir de argumentos do modelo.
    network: bool = False
    # P0-B: tecto de memória virtual (MiB) para este passo. 0 = usar o valor
    # global (LUNA_RUN_MEM_MB ou 8192). Existe para testes e para tarefas que
    # declarem um orçamento menor; nunca aumenta o limite global.
    memory_mb: int = 0
    lease_id: str = ""
    tool_name: str = ""
    args_hash: str = ""
    task_id: str = ""
    egress_hosts: tuple[str, ...] = ()
    egress_ports: tuple[int, ...] = ()
    allow_loopback: bool = False

    def __post_init__(self):
        # A lease de produção é atribuída pelo runtime/team ANTES de a tool
        # correr. O ramo abaixo só existe para testes directos de tools; em
        # produção um ToolContext sem lease não executa nada.
        if (not self.lease_id and "pytest" in sys.modules
                and __import__("agent.runtime_exec", fromlist=["x"])._test_lease_mode()):
            from . import runtime_exec
            self.lease_id = runtime_exec.issue_lease(
                task_id="*", tool="*", network="none",
                privileged=True, ttl=3600, max_uses=64)

    def resolve(self, path: str) -> Path:
        """Resolve um caminho DENTRO do working_directory. Rejeita fuga (../, symlink)."""
        base = self.working_directory.resolve()
        p = (base / path).resolve() if not os.path.isabs(path) else Path(path).resolve()
        if base != p and base not in p.parents:
            raise ToolError(f"caminho fora do projeto: {path}")
        if _is_protected(p, self.protected):
            raise ToolError(f"caminho protegido (estado interno): {path}")
        return p

    def emit(self, kind: str, **data) -> None:
        """Publica um resultado estruturado desta chamada."""
        self.structured.append({"kind": kind, **data})

    def take_structured(self) -> list[dict]:
        """Drena o que foi emitido. Drenar é obrigatório: o mesmo ToolContext é
        reutilizado em todos os passos de uma task, e não limpar faria o passo
        N+1 herdar as observações do passo N."""
        out = list(self.structured)
        self.structured.clear()
        return out


# ---------------------------------------------------------------------------
# Classificação de risco de um comando shell arbitrário
# ---------------------------------------------------------------------------
_DESTRUCTIVE = re.compile(
    r'\b(rm|rmdir|shred|dd|mkfs\S*|fdisk|wipefs|unlink|truncate|shutil\.rmtree|shutil\.unlink)\b'
    r'|\bmv\s+[^;|&]*?\s/(?:etc|usr|bin|sbin|boot|lib|lib64|var|opt|root|srv|home)\b'  # mv sobre path de sistema
    r'|-delete\b|--delete\b'                          # find -delete / rsync --delete
    r'|-exec\s+\S*\b(rm|shred|dd|mv|unlink)\b'         # find -exec rm ...
    r'|git\s+(?:-\S+(?:\s+[^-\s]\S*)?\s+)*(?:clean\b|reset\b[^;&|]*--hard\b'
    r'|checkout\b[^;&|]*(?:\s--\s|\s\.(?:\s|$)|\s-f\b)|restore\b|stash\s+(?:drop|clear)\b'
    r'|branch\s+-D\b|push\b[^;&|]*(?:--force|\s-f\b))'
    r'|>\s*/(?!dev/null\b)'                           # redirect a sobrescrever path absoluto
    # (2>/dev/null é inofensivo e onipresente — não é destructive)
    r'|os\.remove|os\.unlink|\.unlink\(',               # apagar via python -c
    re.I)
_PRIVILEGED = re.compile(r'\b(sudo|doas|su |pkexec|systemctl\s+(?:start|stop|restart|try-restart|reload|enable|disable|mask|unmask|kill|reset-failed|set-default|isolate)|systemctl\s+--user\s+(?:-\S+\s+)*(?:stop|restart|try-restart|disable|mask|kill)\b|service\s+\S+\s+(?:start|stop|restart)|pacman|yay|paru|apt|apt-get|dnf|podman|docker|mount|umount|chown|chmod|useradd|usermod|passwd|modprobe|iptables|nft|nftables|ufw|firewall-cmd|ip\s+link\s+set|ip\s+route\s+(?:add|del|change)|wg|parted|blkid|swapon|swapoff|sysctl|crontab|kill|killall|pkill)\b', re.I)
_EXTERNAL = re.compile(r'\b(curl|wget|scp|sftp|rsync|nc|ncat|netcat|ssh|telnet|git\s+push|npm\s+publish|pip[\d.]*\s+(?:-\S+\s+)*install|pipx|npm\s+(?:i|install|add|ci)|yarn\s+add|pnpm\s+(?:add|install|i)|uv\s+(?:add|sync|tool\s+install|pip\s+install)|cargo\s+install|gem\s+install|go\s+(?:install|get)|cargo\s+publish|uv\s+publish|ollama\s+pull|helm\s+install|twine\s+upload|(?:docker|podman|buildah)\s+(?:image\s+)?push|gh\s+(?:release|repo|gist|pr|issue)\s+create|(?:aws\s+s3|gsutil|rclone)\s+(?:cp|sync|mv|rsync|copy|move)|az\s+storage)\b', re.I)
# clientes de email só na posição de comando (verifier: `systemctl status sendmail`,
# `tar czf mail-backup@x.tgz` não enviam nada); `mail` só com destinatário.
_MAIL_CLIENT = re.compile(
    r'(?:^|[|;&(`]|\$\(|\b(?:sudo|exec|xargs|env|nohup|timeout\s+\S+))\s*(?:\S+=\S*\s+)*(?:/\S*/)?'
    r'(?:sendmail|msmtp|swaks|(?:neo)?mutt|mailx?\s[^|;&\n]*@)', re.I)

# ---------------------------------------------------------------------------
# Excepção de LOOPBACK para o vector EXTERNAL (decisão 2026-10-07).
#
# Verificar um serviço LOCAL (`curl http://127.0.0.1:11434/api/tags`) é o
# padrão OPS mais comum da LUNA e pagava uma confirmação EXTERNAL sem que
# nada saísse da máquina. A excepção segue o precedente de `_task_created`
# na policy: baseia-se numa propriedade PROVADA do alvo, não no nome da
# ferramenta.
#
# "Provada" é literal: a classificação é estática e corre ANTES da resolução
# de nomes, por isso só um IP de loopback escrito no comando prova o destino.
# Nomes DNS ficam de fora de propósito — `localhost` vem de /etc/hosts e pode
# ser reapontado, e a prova deixaria de estar na string. Quem quiser a
# excepção escreve 127.0.0.1 (ver nudge no ACTION_SYSTEM do planner).
#
# Tudo o que torne a string não-probatória mantém EXTERNAL: allowlist de dois
# clientes, zero flags que reescrevam destino/resolução/interface ou leiam
# URLs de outro sítio, e nenhum token no comando inteiro que possa designar
# outro destino. Qualquer dúvida resolve-se a favor da confirmação.
# ---------------------------------------------------------------------------
_LOOPBACK_CLIENTS = {"curl", "wget"}
# opções que (a) reescrevem para onde a ligação vai de facto, (b) trazem URLs de
# um ficheiro que a string não mostra, ou (c) transformam o comando em escrita ou
# envio de ficheiro. `--location` entra aqui: um redirect leva para um destino
# que o comando não contém.
_LOOPBACK_LONGA_PROIBIDA = frozenset({
    "--resolve", "--connect-to", "--preproxy", "--noproxy", "--proxytunnel",
    "--interface", "--bind-address", "--doh-url", "--unix-socket",
    "--abstract-unix-socket", "--config", "--input-file", "--execute",
    "--output", "--output-dir", "--output-document", "--output-file",
    "--remote-name", "--remote-name-all", "--remote-header-name",
    "--create-dirs", "--directory-prefix", "--upload-file", "--form",
    "--form-string", "--location", "--location-trusted", "--dump-header",
    "--cookie-jar", "--trace", "--trace-ascii", "--trace-config", "--stderr",
    "--etag-save", "--write-out", "--recursive", "--span-hosts", "--mirror",
    "--page-requisites", "--append-output", "--warc-file", "--base",
    "--force-html", "--xattr", "--netrc-file",
    "--data", "--data-raw", "--data-binary", "--data-urlencode", "--data-ascii",
    "--json", "--post-data", "--post-file", "--body-data", "--body-file",
    "--method",
})
_LOOPBACK_LONGA_PREFIXO = ("--proxy", "--socks", "--dns-")
# Curtas: comparação SENSÍVEL A MAIÚSCULAS e por CLIENTE, porque a mesma letra
# quer dizer coisas opostas nos dois — `curl -X POST` é o método HTTP, `curl -x`
# é o proxy; `curl -m 2` é um timeout, `wget -m` é um mirror recursivo. Lidas
# letra a letra: `curl -sLo f` tem de contar como `-L` e `-o` apesar de colado.
_LOOPBACK_CURTA_PROIBIDA = {
    "curl": frozenset("xKoOTFLJDcwpd"),
    "wget": frozenset("ieoOaPrHmpBF"),
}
# Método de escrita: `-X POST` muda o pedido de "ler" para "mandar fazer". O
# `-X` em si continua permitido (`-X GET` é só explicitar o que já é), por isso
# a decisão é pelo MÉTODO, não pela opção. `-XPOST` colado conta.
_LOOPBACK_METODO_ESCRITA = re.compile(
    r'(?:^|\s)(?:-X\s*|--request[\s=]+)(?i:(?!(?:GET|HEAD)\b)[A-Z]+)')


def _flags_mexem_no_destino(probe: str, clientes: set[str]) -> bool:
    """True se algum token do comando for uma opção que invalide a prova: muda
    para onde a ligação vai, traz URLs que a string não mostra, ou troca a
    leitura por escrita/envio."""
    curtas = frozenset().union(*(_LOOPBACK_CURTA_PROIBIDA[c] for c in clientes))
    # O `wget` usa getopt_long, que aceita qualquer prefixo não-ambíguo:
    # `--input-fi` É `--input-file` e `--exec` É `--execute`. O `curl` exige o
    # nome inteiro, logo a comparação por prefixo aplica-se só ao wget — nos
    # dois seria fail-safe, mas pedia confirmações a mais (`--cookie` é prefixo
    # de `--cookie-jar`).
    prefixo_vale = "wget" in clientes
    for tok in probe.split():
        if tok.startswith("--"):
            nome = tok.split("=", 1)[0]
            if (nome in _LOOPBACK_LONGA_PROIBIDA
                    or nome.startswith(_LOOPBACK_LONGA_PREFIXO)
                    or prefixo_vale and len(nome) > 3
                    and any(f.startswith(nome) for f in _LOOPBACK_LONGA_PROIBIDA)):
                return True
        elif tok.startswith("-") and len(tok) > 1 and set(tok[1:]) & curtas:
            return True
    return False
# qualquer nome de domínio ou IPv4 solto. Fora dos URLs já validados, nada no
# comando se pode parecer com um destino (`-H "Host: evil.com"` chega para
# invalidar a prova). Falso positivo => mantém-se a confirmação: fail-safe.
_DOMINIO_OU_IPV4 = re.compile(
    r'(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,}|\d{1,3}(?:\.\d{1,3}){3}', re.I)


def _e_loopback_literal(host: str | None) -> bool:
    """Só um IP literal de loopback conta. Um nome ('localhost'), uma forma
    curta ('127.1'), octal, hex ou decimal ('0177.0.0.1', '0x7f000001',
    '2130706433') devolvem False: o `curl` resolve-os, `ipaddress` não, e o que
    não se prova não passa.

    `::ffff:127.0.0.1` conta — o kernel entrega-o em 127.0.0.1. A conversão é
    feita aqui à mão porque `is_loopback` só a delega para o IPv4 mapeado a
    partir do Python 3.13; sem isto a resposta dependia da versão."""
    if not host:
        return False
    try:
        ip = ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        return False
    return (getattr(ip, "ipv4_mapped", None) or ip).is_loopback


def _so_loopback(probe: str) -> bool:
    """True só quando a string PROVA que o comando é uma CONSULTA a um serviço
    desta máquina: nada sai, e nada manda o serviço local fazer nada.

    Um corpo de pedido não sai da máquina, mas também não é consulta: um
    `curl -d ... 127.0.0.1:11434/api/pull` faz o Ollama local descarregar GB da
    internet, e um POST a um Docker exposto em loopback dá root no host. Esses
    ficam na classificação de sempre (EXTERNAL -> confirmação)."""
    clientes = {m.group(1).split()[0].lower() for m in _EXTERNAL.finditer(probe)}
    if not clientes or not clientes <= _LOOPBACK_CLIENTS:
        return False
    if (_MAIL_CLIENT.search(probe) or _flags_mexem_no_destino(probe, clientes)
            or _LOOPBACK_METODO_ESCRITA.search(probe)):
        return False
    if "@" in probe:            # user@host, `--data @ficheiro`
        return False
    urls = re.findall(r'[a-z][a-z0-9+.\-]*://[^\s;|&<>"\')]+', probe, re.I)
    if not urls:                # `curl` sem URL visível não prova destino nenhum
        return False
    for u in urls:
        s = urlsplit(u)
        # urlsplit isola o userinfo: em `http://127.0.0.1@evil.com/` o hostname
        # é `evil.com`, que é exactamente o que esta verificação tem de ver.
        if s.scheme.lower() not in ("http", "https") or not _e_loopback_literal(s.hostname):
            return False
    resto = probe
    for u in urls:
        resto = resto.replace(u, " ")
    return all(_e_loopback_literal(t) for t in _DOMINIO_OU_IPV4.findall(resto))


def _loopback_leitura(seg: str) -> bool:
    """Segmento que prova LEITURA de um serviço local, e não só ausência de
    saída da máquina. Suprimir EXTERNAL não chega: sem vector nenhum, o comando
    caía no ramo final e o `://` do URL era lido como caminho absoluto por
    _ESCAPE -> DESTRUCTIVE, trocando uma confirmação por outra.

    Só `curl`: o `wget` grava o corpo num ficheiro por omissão, logo é escrita
    (fica em SAFE_WRITE, que em STANDARD já não pede confirmação). Exige também
    `_NOT_READONLY` limpo — `$(...)`, backtick e `--output` não são leitura."""
    return (_so_loopback(seg) and not _NOT_READONLY.search(seg)
            and {m.group(1).split()[0].lower()
                 for m in _EXTERNAL.finditer(seg)} == {"curl"})


def _loopback_explicito(cmd: str) -> bool:
    """Excepção local da P1-C Fase 1: só destinos loopback literais.

    Dois casos, ambos explícitos: o `curl` de leitura já provado e um
    `python -c` de teste que liga a 127.0.0.1. No segundo, qualquer string
    citada com domínio/IP não-loopback invalida a excepção; não é uma
    autorização genérica de rede.
    """
    if _NOT_READONLY.search(cmd):
        return False
    if _loopback_leitura(cmd):
        return True
    # `localhost` é o nome local canónico; a classificação conservadora não o
    # trata como prova, mas o runtime só chega aqui com ctx.network já
    # autorizado. Troca-se o nome pelo literal antes da prova de destino.
    if re.match(r"^\s*curl\b", cmd):
        literal = re.sub(r"://localhost\b", "://127.0.0.1", cmd)
        if literal != cmd and _loopback_leitura(literal):
            return True
    try:
        partes = shlex.split(cmd)
    except ValueError:
        return False
    if len(partes) < 3 or partes[0] not in ("python", "python3") or partes[1] != "-c":
        return False
    codigo = partes[2]
    if "socket" not in codigo or not re.search(r"127\.0\.0\.1|localhost|::1", codigo):
        return False
    if re.search(r"\b(?:subprocess|urllib|http|requests|httpx)\s*\.", codigo):
        return False
    try:
        arvore = ast.parse(codigo)
    except SyntaxError:
        return False
    for no in ast.walk(arvore):
        if isinstance(no, ast.Constant) and isinstance(no.value, str):
            for d in _DOMINIO_OU_IPV4.findall(no.value):
                if not _e_loopback_literal(d):
                    return False
    return True


_HTTP_EGRESS_TOOLS = frozenset({
    "web_probe", "web_tech", "web_nikto", "wpscan_site", "sqli_test",
    "dir_bruteforce", "ffuf_fuzz", "ferox_scan", "vuln_scan",
})


def _loopback_proxy_allowlist(cmd: str) -> tuple[tuple[str, ...], tuple[int, ...], bool] | None:
    """Allowlist HTTP(S) para um `run` loopback mediado por P1-B.

    Só aceita comandos que `_so_loopback` prova como leitura de um serviço
    local e cujos URLs têm host/porta explícitos. Um `python -c`/socket raw
    não é convertível para HTTP_PROXY e fica sem egress.
    """
    if not _loopback_explicito(cmd):
        return None
    urls = re.findall(r'[a-z][a-z0-9+.\-]*://[^\s;|&<>"\')]+', cmd, re.I)
    if not urls:
        return None
    hosts: list[str] = []
    ports: list[int] = []
    for raw in urls:
        try:
            u = urlsplit(raw)
            if u.scheme.lower() not in ("http", "https") or not u.hostname:
                return None
            if not (_e_loopback_literal(u.hostname)
                    or u.hostname.lower() == "localhost"):
                return None
            hosts.append(u.hostname.lower().rstrip("."))
            ports.append(u.port or (443 if u.scheme.lower() == "https" else 80))
        except ValueError:
            return None
    if not hosts or not ports:
        return None
    return tuple(dict.fromkeys(hosts)), tuple(sorted(set(ports))), True


def egress_para_passo(spec, args: dict, risco: RiskLevel) -> tuple[tuple[str, ...], tuple[int, ...], bool] | None:
    """Allowlist P1-B para sectools HTTP capazes de usar HTTP(S)_PROXY.

    Ferramentas raw/DNS (nmap, masscan, etc.) devolvem None e continuam
    recusadas: o P1-B não é um proxy transparente.
    """
    if getattr(spec, "name", "") == "run":
        return _loopback_proxy_allowlist(str((args or {}).get("command", "")))
    if getattr(spec, "name", "") not in _HTTP_EGRESS_TOOLS or risco != RiskLevel.EXTERNAL:
        return None
    raw = str((args or {}).get("url") or (args or {}).get("target") or "").strip()
    try:
        u = urlsplit(raw if "://" in raw else "http://" + raw)
    except ValueError:
        return None
    if u.scheme.lower() not in ("http", "https") or not u.hostname:
        return None
    host = u.hostname.lower().rstrip(".")
    if not host or host.startswith("*") or ".." in host:
        return None
    try:
        port = u.port or (443 if u.scheme.lower() == "https" else 80)
    except ValueError:
        return None
    loop = host in ("localhost", "127.0.0.1", "::1")
    return (host,), (port,), loop


def network_para_passo(spec, args: dict, risco: RiskLevel) -> bool:
    """P0-B: a ÚNICA regra que liga rede a um `run`, partilhada por runtime e
    equipa. Não lê um argumento `network` do modelo; deriva da classificação da
    policy: EXTERNAL (já sujeita a confirmação/allow_external) ou leitura
    loopback provada. O grant não abre o netns do host: o RuntimeExecutor
    executa com `--unshare-net` e, quando há rede, usa o P1-B EgressProxy com
    a allowlist ligada à lease. Continua a ser um grant por COMANDO."""
    return bool(
        getattr(spec, "name", "") == "run"
        and (risco == RiskLevel.EXTERNAL
             or (risco == RiskLevel.READ_ONLY
                 and _so_loopback(str((args or {}).get("command", ""))))))
# intérpretes/avaliação arbitrária: qualquer "python <ficheiro>"/"bash <ficheiro>"/
# "eval"/"bash -c" executa código arbitrário sem classificação estática fiável ->
# risco dinâmico não-fiável -> PRIVILEGED (confirmação). Inclui heredocs (shell
# interpreta o corpo). NB: py_compile/mypy/ruff ficam READ_ONLY (auditam, não executam).
# pytest está no lookahead (não é PRIVILEGED) mas foi removido de _READONLY: corre
# código arbitrário do projecto (conftest.py/plugins) -> SAFE_WRITE, não READ_ONLY.
_INTERPRETER = re.compile(
    r'(?:^|[;&|]\s*|`\s*)'
    r'(?:python3?(?!\s+-m\s+(py_compile|pytest))|pypy3?|node|deno|bun|perl|ruby|php|bash|sh|zsh|fish|dash|ksh)\b'
    r'|\beval\b'
    r'|(?:bash|sh|zsh|python3?)\s+-[a-zA-Z]*c\b'
    r'|\bsource\s+\S+|(?:^|[;&|(){}\n])\s*\.\s+\S+'
    r'|<<-?\s*\w+'
    r'|\bsort\b[^;&|\n]*\s--co'                  # --compress-program=PROG (abreviável)
    r'|\b(?:rg|ripgrep)\b[^;&|\n]*\s--(?:pre|hostname-bin)(?![-\w])'   # corre PROG por ficheiro
    # `git -c` global (antes do subcomando; `git log -c` é o diff combinado)
    r'|\bgit\s+(?:(?-i:-C)\s+\S+\s+|--?[\w-]+(?:=\S+)?\s+)*(?:(?-i:-c)\s*\S|--config-env\b)'  # alias.x=!cmd, core.fsmonitor=PROG
    r'|\bLD_(?:PRELOAD|AUDIT|LIBRARY_PATH)='           # carrega código no processo seguinte
    r'|\$\('                                      # command substitution $(...)
    r'|`[^`]+`'                                   # command substitution `...`
    r'|<\(',                                      # process substitution <(...)
    re.I)
# wrappers que executam o comando seguinte: o primeiro token não diz o que corre
# (`env python3 x`, `timeout 5 sh`, `xargs sh`), e `./x` corre um executável local
_WRAPPER = re.compile(
    r'^\s*(?:env|timeout|nice|ionice|nohup|xargs|stdbuf|setsid|exec|command|time'
    r'|chroot|unshare|flock|parallel|watch)\b', re.I)
_INTERP_WORD = re.compile(r'\b(?:python3?|pypy3?|node|deno|bun|perl|ruby|php|bash|sh|zsh|fish'
                          r'|dash|ksh)\b', re.I)
# `./x` corre um executável local; `$CMD` corre o que a variável contiver
_OPAQUE_EXEC = re.compile(r'(?:^|[;&|]\s*)(?:\./|\$)')
# um comando "read-only-looking" deixa de o ser se encadear outro comando ou se o
# próprio utilitário executar/escrever (find -exec, awk system(), sed w/e, tree -o)
_NOT_READONLY = re.compile(
    r'(?<![>&])&(?!>)|[`\n]|\$\(|-(?:exec|execdir|ok|okdir|fprint\w*|fls|delete)\b|\bsystem\s*\('
    r'|\bgetline\b|--output\b|\btree\b[^;&|]*\s-o\b|--vacuum|--flush|--pre\b'
    r'|\bsed\b[^;&|]*?(?:\d|\$|/|\s|;|\}|_)[ew](?:\s|$|;|\})', re.I)   # `_`: `;`/`$` mascarados
# escrita cujo alvo pode estar FORA do workspace: caminho absoluto, `~`, variável
# de ambiente ou `..`. O guard de `_run` só vê `../` literal; `~`, `$PWD/..` e
# `cp x /abs` passavam como SAFE_WRITE (ALLOW) em STANDARD.
_ESCAPE = re.compile(r'(?:^|[\s=:(<>,])(?:~|\$|/(?!dev/(?:null|stdout|stderr)\b))|\.\.', re.I)
_READONLY = re.compile(r'^\s*(ls|cat|head|tail|grep|rg|find|fd|wc|stat|file|pwd|echo|which|type|tree|git\s+(status|log|diff|show|branch)|python3?\s+-m\s+py_compile|ruff\s+check|mypy|sed\s+-n|awk|du|df|free|ps|id|whoami|hostname|uname|uptime|lscpu|lsblk|ip\s+(addr|a|link|route)\s*$|ss\s+-|journalctl(?!\s+--rotate)|systemctl\s+(status|list-units|list-unit-files|is-active|is-enabled|show)\b'
                       # filtros puros (opevo 2026-10-06: `du | sort -rh | head` pedia
                       # confirmação como DESTRUCTIVE); os que também sabem escrever
                       # ficam presos em _FILTRO_ESCREVE
                       r'|sort|uniq|cut|tr|nl|column|jq|sha\d*sum|md5sum|b2sum|cksum|diff|cmp|comm'
                       r'|basename|dirname|realpath|readlink|nproc|pgrep|paste|join|fold|rev|tac|od'
                       r'|hexdump|strings|seq|test)\b|^\s*\[\s')
# filtros "puros" que também escrevem ou executam: `sort -o f`/`-T dir`/
# `--compress-program=x`, `uniq in out`, e no awk o que as aspas escondem da
# vista de shell (`print > f`, `print | "cmd"`, `-i inplace`, programa ou
# extensão vindos de ficheiro). Sensível a maiúsculas: `sort -t,`/`awk -F,` lêem.
# uniq: o 2.º operando é a saída, em qualquer posição (`uniq in -c out`,
# `uniq - out`); `-f`/`-s`/`-w` levam um número que não é operando
_UNIQ_OPERANDO = (r'(?:\s+(?:-[a-zA-Z]*[fsw]\s+\d+|-(?![a-zA-Z]*[fsw](?:\s|$))\S+))*'
                  r'\s+(?:-(?=\s|$)|[^-\s]\S*)')
_FILTRO_ESCREVE = re.compile(
    # GNU aceita abreviaturas: `--out=f`, `--comp=./x`, `--temp=d`
    r'^\s*sort\b.*?\s(?:-[a-zA-Z]*[oT]|--(?:o|co|t))'
    r'|^\s*uniq\b' + 2 * _UNIQ_OPERANDO +
    r'|^\s*uniq\b.*\s--\s+\S+\s+\S|^\s*uniq\b' + _UNIQ_OPERANDO + r'.*?\s--\s+\S'
    # awk: `>`/`|` em QUALQUER ponto depois de um print (`print "}" > f` escapava
    # a `[^}]`); `print (a>b)` também conta, falso positivo do lado seguro
    r'|^\s*[gmn]?awk\b.*?(?:\bprintf?\b.*?[>|]|\s-i\s*inplace\b|\s-[fEl]\b'
    r'|--(?:file|include|load|exec)\b|@(?:include|load)\b)')
# side-effect de escrita via shell — redirect (>, >>, 2>, 2>>, &>; exclui >&N e
# /dev/null, que não persistem nada) ou `tee`. Procura no comando INTEIRO, não
# ancorado ao início — por isso continua a apanhar o caso depois de `cat`/`echo`/
# `| tee`, e sobrevive a wrappers como `env ...`/`command ...` (o token à frente
# não muda a posição do `>`/`tee` no texto). Usado em dois sítios com
# responsabilidades diferentes (missão M3 §"SECRET/CONTENT BOUNDARY"):
#   classify_command() -> side effect real do comando (WRITE vs READ_ONLY)
#   _run()             -> guard de segredo no PRÓPRIO texto do comando (M2)
# Nenhum dos dois lê ficheiros para decidir; separado de looks_secret()/RAG.
_WRITE_REDIRECT = re.compile(r'>{1,2}\s*(?!&\d\b|\s*/dev/null\b)\S|\btee\b', re.I)
# comandos cujo PROPÓSITO é mutar o filesystem, mas que não aparecem em nenhum
# outro regex (cp/mv/mkdir/touch/ln/install; sed -i — perl -i já cai em
# _INTERPRETER). .search() em vez de .match(): apanha o mesmo bug do redirect
# quando o comando vem encadeado atrás de um token "read-only-looking"
# (ex.: "echo start; cp secret.txt dest.txt" começava por "echo" -> READ_ONLY,
# a escrita do cp ficava invisível ao classificador).
_WRITE_COMMAND = re.compile(r'\b(cp|mv|mkdir|touch|ln|install)\b|\bsed\s+-i\b', re.I)
_SEPARADOR = re.compile(r'&&|\|\||[;|]')


def _sem_aspas(cmd: str) -> str:
    """Anti-ofuscação: em bash, r''m == r\\m == rm."""
    return re.sub(r'\\(.)', r'\1', (cmd or "").replace("'", "").replace('"', ""))


def _vista_shell(cmd: str, compacta: bool = False) -> str | None:
    """`cmd` com o mesmo comprimento, onde só a sintaxe de shell conta: aspas
    -> espaço; dentro delas `<>|;&` -> `_` (entre plicas também `$` e backtick,
    que aí não expandem); fora delas `\\x` com x sintaxe -> ` _`. Sem isto, o
    `>` e o `$2` de `awk 'NR>1 {s+=$2}'` contavam como redirect e expansão
    (opevo 2026-10-06: DESTRUCTIVE para uma soma). None com aspas por fechar
    ou `$'...'`, cujos escapes não se seguem aqui: fica o comportamento antigo.
    `compacta`: sem aspas e sem `\\` como o probe anti-ofuscação (r''m == rm,
    r\\m == rm), mas com a sintaxe entre aspas ou escapada mascarada; não
    mantém o comprimento."""
    out, q, i = [], None, 0
    while i < len(cmd):
        c = cmd[i]
        if q is None and c == "\\" and i + 1 < len(cmd):
            if compacta:
                out.append("_" if cmd[i + 1] in "<>|;&$`'\"\n" else cmd[i + 1])
            else:
                out += [" ", "_" if cmd[i + 1] in "<>|;&$`'\"\n" else cmd[i + 1]]
            i += 2
            continue
        if q is None and c == "$" and cmd[i + 1:i + 2] == "'":
            return None
        if c in "'\"" and q in (None, c):
            q = None if q else c
            if not compacta:
                out.append(" ")
        elif q is None:
            out.append(c)
        elif c in "'\"":
            out.append(" ")
        elif q == '"' and c == "\\" and i + 1 < len(cmd):
            out += ["_", "_" if cmd[i + 1] in "<>|;&$`'\"" else cmd[i + 1]]
            i += 2
            continue
        else:
            out.append("_" if c in ("<>|;&" if q == '"' else "<>|;&$`") else c)
        i += 1
    return None if q else "".join(out)


def _segmentos(cmd: str) -> tuple[str, list[str]]:
    """(vista de shell, segmentos sem aspas). Os segmentos de uma cadeia são
    cortados nos separadores REAIS (`grep 'a|b' f` é um comando, não dois)."""
    cmd = cmd or ""
    vista, base = _vista_shell(cmd), cmd
    if vista is None:
        vista = base = _sem_aspas(cmd)
    cortes = [0] + [p for m in _SEPARADOR.finditer(vista) for p in m.span()] + [len(vista)]
    return vista, [_sem_aspas(base[a:b]).strip() for a, b in zip(cortes[::2], cortes[1::2])]


# palavra de comando literal: o nome tal e qual, ou `[` seguido de espaço
_PALAVRA_LITERAL = re.compile(r'\s*(?:\[|\w+)(?:[ \t]|$)')


def _palavras_literais(cmd: str) -> bool:
    """Cada elo começa pela palavra de comando LITERAL, sem aspas, escapes,
    globs nem `/` colados. `cat?d/x`, `cat.d/x`, `ls{/x,}`, `cat\\ d/x` e
    `[\\ s]cripts/x.sh` executam um ficheiro local e a vista sem aspas lia-os
    como `cat`/`ls`/`[` (verifier 2026-10-06; os quatro primeiros já na base)."""
    vista = _vista_shell(cmd) or cmd
    cortes = [0] + [p for m in _SEPARADOR.finditer(vista) for p in m.span()] + [len(vista)]
    return all(_PALAVRA_LITERAL.match(cmd, a, b) for a, b in zip(cortes[::2], cortes[1::2]))


def _escreve(cmd: str) -> bool:
    """Escrita explícita no texto do comando: redirect REAL, tee, cp/mv/mkdir/
    touch/ln/install, sed -i, e os filtros que escrevem (_FILTRO_ESCREVE).
    Critério único do classificador, da política informativa e do preview."""
    probe = _sem_aspas(cmd)
    vista, segmentos = _segmentos(cmd)
    return bool(_WRITE_REDIRECT.search(vista) or _WRITE_COMMAND.search(probe)
                or re.search(r'\btee\b', probe, re.I)
                or any(_FILTRO_ESCREVE.search(s) for s in segmentos))


def _wrapped_risk(probe: str) -> RiskLevel | None:
    """Risco do comando que um wrapper (`env`, `timeout`, `xargs`, ...) executa.
    O wrapper nunca baixa o risco do que corre. À cabeça, o comando interior é
    classificado como qualquer outro (`timeout 60 python3 -m pytest`); um
    intérprete a meio (`xargs -I{} python3 x`) ou wrapper encadeado é execução
    opaca (PRIVILEGED)."""
    pior = None
    for seg in re.split(r'&&|\|\||[;|]', probe):
        m = _WRAPPER.match(seg)
        if not m:
            continue
        resto = seg[m.end():].split()
        while resto and (resto[0].startswith("-") or "=" in resto[0]
                         or re.fullmatch(r'\d+(?:\.\d+)?[smhd]?|[A-Z]+', resto[0])):
            resto.pop(0)
        dentro = " ".join(resto)
        if not dentro or _INTERP_WORD.search(dentro, 1) or _WRAPPER.match(dentro):
            r = RiskLevel.PRIVILEGED
        else:
            r = max(RiskLevel.SAFE_WRITE, classify_command(dentro), key=lambda x: x.rank)
        if pior is None or r.rank > pior.rank:
            pior = r
    return pior


def _escapa(probe: str, workspace: Path | None) -> bool:
    """_ESCAPE, sem contar o prefixo absoluto do PRÓPRIO workspace (closeout
    final: `cp a.txt /ws/b.txt` pedia confirmação como escrita fora). Só o
    prefixo seguido de `/`, espaço ou fim sai, e só se o caminho RESOLVIDO
    ficar dentro (verifier: `/ws/link_fora/x` por symlink saía como escrita
    local). `..`, symlink para fora ou expansão do shell mantêm o caminho absoluto, que
    continua a escapar."""
    if workspace is not None:
        base = workspace.resolve()

        def _dentro(m: re.Match) -> str:
            caminho = m.group(0)
            if any(c in caminho for c in "*?[{$`\\"):   # expansão do shell: não se resolve
                return caminho
            try:
                p = Path(caminho).resolve()
            except (OSError, RuntimeError):
                return caminho
            return "." + caminho[len(m.group(1)):] if p == base or base in p.parents else caminho

        for raiz in dict.fromkeys((str(workspace), str(base))):
            if raiz != "/":
                probe = re.sub("(" + re.escape(raiz) + r")(?=/|\s|$)[^\s;&|<>'\"()]*",
                               _dentro, probe)
        # caminho relativo que sai por symlink (`cp a link_fora/x`): o texto
        # parece local, o destino real não é
        for tok in re.findall(r"[^\s;&|<>'\"()=]*/[^\s;&|<>'\"()=]*", probe):
            if tok.startswith(("/", "~", "-")) or "://" in tok or any(c in tok for c in "*?[{$`\\"):
                continue
            try:
                r = (base / tok).resolve()
            except (OSError, RuntimeError):
                continue
            if r != base and base not in r.parents:
                return True
    return bool(_ESCAPE.search(probe))


def classify_command(cmd: str, workspace: Path | None = None) -> RiskLevel:
    """Resolução por RANK: um comando que toque vários vectores fica classificado
    pelo mais grave (ex.: 'wget http://x/p | sh' -> EXTERNAL, não PRIVILEGED).
    Empate DESTRUCTIVE/EXTERNAL -> DESTRUCTIVE (verificado primeiro).
    Anti-ofuscação: as aspas são removidas para a análise (em bash, r''m == rm);
    falso-positivos possíveis (ex.: mensagem de commit com a palavra "rm") pedem
    confirmação — fail-safe aceitável."""
    probe = _sem_aspas(cmd)
    # `&& $x`/`| ./x` só são execução fora das aspas: em `awk -F, 'NR>1 && $3>100'`
    # e `jq '.[] | $v'` são o programa do filtro (opevo 2026-10-06: PRIVILEGED).
    # Só numa cadeia de filtros de leitura conhecidos, sem nada que execute
    # (system(), getline, `print | "cmd"`, -exec): `watch 'a; ./x'`, `flock f
    # --command`, `pueue add`, `su -c` correm o que está entre aspas e ficam
    # com o probe, como na base (sec-review 2026-10-06).
    compacta = _vista_shell(cmd, compacta=True)
    literal = _palavras_literais(cmd)
    # `_loopback_leitura` entra na mesma disjunção: um `curl` provadamente
    # loopback é leitura, como qualquer filtro desta lista (ver excepção de
    # LOOPBACK acima). `curl http://127.0.0.1/x | ./y` continua PRIVILEGED —
    # o segmento `./y` não é leitura, logo `filtros` fica falso.
    filtros = literal and compacta is not None and not any(
        _FILTRO_ESCREVE.search(s) for s in _segmentos(cmd)[1]) and all(
        x and (_READONLY.match(x) and not _NOT_READONLY.search(x) or _loopback_leitura(x))
        for x in (y.strip() for y in _SEPARADOR.split(compacta)))
    levels = []
    if _DESTRUCTIVE.search(probe):
        levels.append(RiskLevel.DESTRUCTIVE)
    if (_EXTERNAL.search(probe) or _MAIL_CLIENT.search(probe)) and not _so_loopback(probe):
        levels.append(RiskLevel.EXTERNAL)
    if _INTERPRETER.search(probe):
        levels.append(RiskLevel.PRIVILEGED)
    if _PRIVILEGED.search(probe) or (_OPAQUE_EXEC.search(probe) and not filtros):
        levels.append(RiskLevel.PRIVILEGED)
    embrulhado = _wrapped_risk(probe)
    if embrulhado is not None and embrulhado.rank > RiskLevel.SAFE_WRITE.rank:
        levels.append(embrulhado)
    if levels:
        return max(levels, key=lambda r: r.rank)
    # sem vector de alto risco: side effect de escrita (redirect/tee) vence um
    # token inicial "read-only-looking" — "cat f > f2"/"echo x >> f"/
    # "cat f | tee f2" não são leitura só por começarem por cat/echo (achado
    # da missão LUNA M3: classify_command só olhava ao primeiro token).
    # Redirects e separadores lêem-se na vista de shell: o que está entre aspas é
    # argumento, não sintaxe. Caminhos lêem-se na compacta: `.''./x` é `../x`
    # (a vista partia-o em `. ./x`).
    alvo = probe if compacta is None else compacta
    if _escreve(cmd):
        return RiskLevel.DESTRUCTIVE if _escapa(alvo, workspace) else RiskLevel.SAFE_WRITE
    # cadeia (`a && b`, `a | b`, `a; b`) só é leitura se TODOS os segmentos o forem
    if filtros or literal and compacta is None and all(
            x and _READONLY.match(x) and not _NOT_READONLY.search(x) for x in _segmentos(cmd)[1]):
        return RiskLevel.READ_ONLY
    # efeito desconhecido (tar, unzip, git, ...): com alvo possivelmente fora do
    # workspace não é escrita local
    return RiskLevel.DESTRUCTIVE if _escapa(alvo, workspace) else RiskLevel.SAFE_WRITE


# ---------------------------------------------------------------------------
# Implementações
# ---------------------------------------------------------------------------
def _dir_confinado(ctx: ToolContext, p: Path) -> int:
    """fd do directório de `p`, verificado DEPOIS de aberto. `ctx.resolve()`
    valida o caminho, mas reabri-lo pelo nome deixava uma janela: um componente
    trocado por symlink entre a validação e o open saía do workspace. Tudo o
    que vem a seguir opera relativo a este fd (o inode, não o nome)."""
    fd = os.open(p.parent, os.O_RDONLY | os.O_DIRECTORY)
    real = Path(os.readlink(f"/proc/self/fd/{fd}"))
    base = ctx.working_directory.resolve()
    if real != base and base not in real.parents:
        os.close(fd)
        raise ToolError(f"caminho fora do projeto: {p}")
    # o mesmo symlink trocado por outro worker pode cair DENTRO do workspace mas
    # em estado protegido (sec-review 2026-10-08)
    alvo = real / p.name
    # e um ancestral do estado («a/state» com `a -> .` trocado depois do resolve)
    if (_is_protected(real, ctx.protected) or _is_protected(alvo, ctx.protected)
            or any(alvo in q.parents for q in ctx.protected)):
        os.close(fd)
        raise ToolError(f"caminho protegido (estado interno): {p}")
    return fd


def _alvo_fora_do_workspace(tok: str, ctx: ToolContext) -> bool:
    """Verdadeiro se `tok` resolver para fora do workspace — absoluto, `~`
    (o shell expande-o para $HOME antes de o comando correr), ou relativo que
    atravessa um symlink para fora (`linkfora/x`, sem `..` no texto, não
    apanhado pelo guard de relativos). Reutiliza `ctx.resolve()`, a mesma
    fronteira de read_file/write_file/delete, em vez de reimplementar o
    cálculo. Usado pelo guard de escrita do `run` (secção 9, 2026-09-30;
    alargado 2026-09-30 para cobrir mv/cp/mkdir/touch/ln/install/rm/sed -i e
    symlinks relativos)."""
    t = os.path.expanduser(tok.strip('"\''))
    try:
        ctx.resolve(t)
        return False
    except ToolError:
        return True


# comandos em que TODOS os argumentos posicionais (sem flags) são alvos de
# mutação — rm/rmdir/shred/unlink/truncate apagam ou truncam, mkdir/touch
# criam cada um dos caminhos listados; não há noção de "origem" a preservar
# como leitura.
_MUTA_TODOS_ARGS = re.compile(r'^(rm|rmdir|shred|unlink|truncate|mkdir|touch)$', re.I)
# comandos em que só o ÚLTIMO argumento posicional é o alvo — mv/cp/ln/install
# seguem o padrão `cmd [flags] origem... destino`; a origem pode ser um
# caminho absoluto de leitura legítima (ex.: `cp /etc/hosts local.txt`) e não
# deve ser bloqueada — só o destino está sujeito ao confinamento.
_MUTA_ULTIMO_ARG = re.compile(r'^(mv|cp|ln|install)$', re.I)


def _alvos_de_mutacao(cmd: str) -> list[str]:
    """Extrai os alvos de escrita/mutação de cada segmento do comando (split
    por `;`/`&`/`|`), para o guard de confinamento do `run` (secção 9,
    2026-09-30). Não interpreta o shell por inteiro — heurística textual por
    verbo, como o resto do classificador; falha fechada: um alvo que não
    reconheça fica sujeito só à classificação de risco (confirmação), como
    antes desta alteração. `find -exec`/`dd`/`mkfs` ficam fora de propósito
    (formas de argumento diferentes, não fazem parte da lista pedida)."""
    alvos = []
    for seg in re.split(r'[;&|]', cmd):
        toks = [t for t in seg.split() if t]
        if not toks:
            continue
        verbo = toks[0].rsplit('/', 1)[-1]
        args = [t for t in toks[1:] if not t.startswith('-')]
        if not args:
            continue
        if _MUTA_TODOS_ARGS.match(verbo):
            alvos.extend(args)
        elif _MUTA_ULTIMO_ARG.match(verbo):
            alvos.append(args[-1])
        elif verbo == 'sed' and re.search(r'(?:^|\s)-i\S*', seg):
            alvos.append(args[-1])
    return alvos


def _mkdir_confinado(ctx: ToolContext, p: Path) -> None:
    """Cria os parents de `p` componente a componente a partir do fd do
    workspace, sem seguir symlinks: `mkdir(parents=True)` pelo nome criava
    directórios fora do workspace se um componente fosse trocado a meio."""
    base = ctx.working_directory.resolve()
    fd = os.open(base, os.O_RDONLY | os.O_DIRECTORY)
    try:
        for parte in p.parent.relative_to(base).parts:
            try:
                os.mkdir(parte, dir_fd=fd)
            except FileExistsError:
                pass
            try:
                novo = os.open(parte, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            except OSError as e:
                if e.errno in (errno.ELOOP, errno.ENOTDIR):
                    raise ToolError(f"caminho fora do projeto: {p}") from e
                raise
            os.close(fd)
            fd = novo
    finally:
        os.close(fd)


def _read_file(args: dict, ctx: ToolContext) -> tuple[bool, str, str]:
    p = ctx.resolve(args["path"])
    if not p.is_file():
        return False, "", f"não é ficheiro: {p}"
    try:
        dfd = _dir_confinado(ctx, p)
        try:
            fd = os.open(p.name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=dfd)
        finally:
            os.close(dfd)
        with os.fdopen(fd, errors="replace") as f:
            text = f.read()
    except OSError as e:
        return False, "", str(e)
    limit = int(args.get("max_bytes", 20000))
    return True, text[:limit], ""


def _list_dir(args: dict, ctx: ToolContext) -> tuple[bool, str, str]:
    p = ctx.resolve(args.get("path", "."))
    if not p.is_dir():
        return False, "", f"não é diretório: {p}"
    entries = []
    for e in sorted(p.iterdir()):
        entries.append(e.name + ("/" if e.is_dir() else ""))
    return True, "\n".join(entries), ""


def _desandbox_paths(text: str, ctx: ToolContext) -> str:
    """Traduz cabeçalhos de caminho /workspace de grep/find para o host.

    A root mínima só conhece /workspace; o chamador da tool (runtime,
    recuperação de argumentos) conhece o cwd do host. Só o prefixo de cada
    linha é traduzido, nunca conteúdo arbitrário da saída.
    """
    base = str(ctx.working_directory.resolve())
    out = []
    for line in (text or "").splitlines():
        if line == "/workspace":
            line = base
        elif line.startswith("/workspace/"):
            line = base + line[len("/workspace"):]
        out.append(line)
    return "\n".join(out)


def _grep(args: dict, ctx: ToolContext) -> tuple[bool, str, str]:
    pattern = args["pattern"]
    where = ctx.resolve(args.get("path", "."))
    from . import runtime_exec
    res = runtime_exec.execute(runtime_exec.ExecutionRequest(
        argv=("grep", "-rIn", "--", pattern, str(where)),
        cwd=ctx.working_directory.resolve(), protected=tuple(ctx.protected),
        read_only_workspace=True, timeout=ctx.timeout,
        tool=(ctx.tool_name or "grep"), lease_id=ctx.lease_id, args_hash=ctx.args_hash,
        task_id=ctx.task_id, workspace=str(ctx.working_directory.resolve()), purpose="tool:grep",
        params=dict(args), state_roots=tuple(ctx.state_roots)))
    if res.state in ("SANDBOX_REFUSED", "INVALID", "SPAWN_ERROR"):
        return False, "", res.refusal_reason
    if res.state == "TIMEOUT":
        return False, "", "grep timeout"
    out = "\n".join((res.stdout or "").splitlines()[:200])
    out = _desandbox_paths(out, ctx)
    return True, out or "(sem correspondências)", ""


def _find_files(args: dict, ctx: ToolContext) -> tuple[bool, str, str]:
    where = ctx.resolve(args.get("path", "."))
    name = args.get("name", "*")
    from . import runtime_exec
    res = runtime_exec.execute(runtime_exec.ExecutionRequest(
        argv=("find", str(where), "-name", name, "-type", "f"),
        cwd=ctx.working_directory.resolve(), protected=tuple(ctx.protected),
        read_only_workspace=True, timeout=ctx.timeout,
        tool=(ctx.tool_name or "find"), lease_id=ctx.lease_id, args_hash=ctx.args_hash,
        task_id=ctx.task_id, workspace=str(ctx.working_directory.resolve()), purpose="tool:find",
        params=dict(args), state_roots=tuple(ctx.state_roots)))
    if res.state in ("SANDBOX_REFUSED", "INVALID", "SPAWN_ERROR"):
        return False, "", res.refusal_reason
    if res.state == "TIMEOUT":
        return False, "", "find timeout"
    out = "\n".join((res.stdout or "").splitlines()[:200])
    return True, _desandbox_paths(out, ctx), ""


def _morre_com_o_pai() -> None:
    """No filho, antes do exec: SIGKILL quando o agente morre. Sem isto, um
    `kill -9` ao agente deixava o shell do `run` vivo, e o efeito acontecia
    DEPOIS de o resume ter fechado o passo como interrompido (FAILED)."""
    if sys.platform.startswith("linux"):
        import ctypes
        ctypes.CDLL(None, use_errno=True).prctl(1, signal.SIGKILL)   # PR_SET_PDEATHSIG


# Folga de tarefas (processos+threads) acima das que o utilizador já tem: o
# RLIMIT_NPROC conta TODAS as do uid (medido 2026-10-08: ~1500 em uso, o bwrap
# funciona dentro do limite) e só trava a árvore do run, não as outras apps.
# `:(){ :|:& };:` era SAFE_WRITE/ALLOW e esgotava o uid inteiro (red team §34).
_FOLGA_DE_TAREFAS = 1024


def _tarefas_do_utilizador() -> int:
    # o uid real de `status`, não o dono de /proc/<pid> (root nos não-dumpable)
    uid, n = str(os.getuid()), 0
    for e in os.scandir("/proc"):
        if not e.name.isdigit():
            continue
        try:
            campos = dict(l.split(":", 1) for l in Path(f"/proc/{e.name}/status").read_text().splitlines()
                          if l.startswith(("Uid:", "Threads:")))
            if campos["Uid"].split()[0] == uid:
                n += int(campos["Threads"])
        except (OSError, KeyError, ValueError):   # terminou durante a contagem
            continue
    return n


def _mb_da_env(nome: str, omissao: int) -> int:
    """MiB inteiro positivo de uma variável de ambiente; inválida -> omissão."""
    try:
        n = int(os.environ.get(nome, ""))
    except ValueError:
        return omissao
    return n if n > 0 else omissao


def _limites_do_passo(timeout: int, memory_mb: int = 0) -> dict:
    """Limites de kernel aplicados a cada execução não confiável (P0-B).

    O timeout de parede é do pai; estes são impostos pelo kernel ao processo e
    a todos os descendentes: memória virtual, CPU por processo, tamanho de
    ficheiro (inclui stdout/stderr redireccionados para ficheiro), processos e
    core dumps. Nenhum deles depende do comando cooperar."""
    mem = memory_mb if memory_mb and memory_mb > 0 else _mb_da_env("LUNA_RUN_MEM_MB", 8192)
    fsize = _mb_da_env("LUNA_RUN_FSIZE_MB", 512)
    return {
        "mem_bytes": mem * 1024 * 1024,
        "fsize_bytes": fsize * 1024 * 1024,
        "cpu_seconds": max(5, int(timeout) + 5),
        "nproc": _tarefas_do_utilizador() + _FOLGA_DE_TAREFAS,
    }


def _preexec_run(limite_de_tarefas: int | None = None, *, timeout: int = 120,
                 mem_bytes: int | None = None, fsize_bytes: int | None = None,
                 cpu_seconds: int | None = None, pdeathsig: bool = True):
    """pre-exec do filho: PDEATHSIG + limites de kernel (P0-B).

    `limite_de_tarefas` mantém a assinatura histórica (NPROC); os restantes
    limites vêm de `_limites_do_passo`. Cada setrlimit é tolerante: um recurso
    indisponível no kernel não pode impedir a execução já isolada. Os valores
    pedidos ficam na proveniência do passo; `ulimit` dentro do sandbox é o que
    prova os valores efetivos."""
    nproc = limite_de_tarefas if limite_de_tarefas is not None else \
        _tarefas_do_utilizador() + _FOLGA_DE_TAREFAS

    def preexec():
        if pdeathsig:
            _morre_com_o_pai()
        for recurso, valor in (
                (resource.RLIMIT_NPROC, nproc),
                (resource.RLIMIT_AS, mem_bytes),
                (resource.RLIMIT_CPU, cpu_seconds),
                (resource.RLIMIT_FSIZE, fsize_bytes),
                (resource.RLIMIT_CORE, 0)):
            if valor is None:
                continue
            try:
                resource.setrlimit(recurso, (valor, valor))
            except (OSError, ValueError):
                pass
    return preexec


def _mata_marcados(prefixo: str) -> int:
    """SIGKILL a todo o processo do utilizador cujo ambiente inicial tem
    LUNA_RUN=<prefixo>…. O grupo de processos não apanha `setsid -f` nem
    sobrevive a um `kill -9` ao agente (o PDEATHSIG só chega ao shell); o
    ambiente herda-se por fork/exec em ambos os casos. Escapa quem fizer
    `exec env -i` ou limpar LUNA_RUN. Repete enquanto houver marcados (fork
    entre a leitura e o kill)."""
    alvo = f"LUNA_RUN={prefixo}".encode()
    total = 0
    for _ in range(5):
        mortos = 0
        for d in os.listdir("/proc"):
            if not d.isdigit() or int(d) == os.getpid():
                continue
            try:
                with open(f"/proc/{d}/environ", "rb") as f:
                    env = f.read()
            except OSError:
                continue
            if any(v.startswith(alvo) for v in env.split(b"\0")):
                try:
                    os.kill(int(d), signal.SIGKILL)
                    mortos += 1
                except (ProcessLookupError, PermissionError):
                    pass
        total += mortos
        if not mortos:
            break
        time.sleep(0.05)
    return total


# ---------------------------------------------------------------------------
# Confinamento ESTRUTURAL de `run` (fronteira final de M37, 2026-09-30)
#
# Os guards textuais acima (parts 1-3) são regex sobre a string do comando:
# apanham rm/mv/cp/redirect/tee/`..`, mas NÃO um shell arbitrário (`bash -c`,
# `python -c`, `find -exec rm`, `xargs rm`, `perl`, `awk system()`, `dd of=`).
# A conclusão do closeout foi que parsing textual não é fronteira de segurança
# suficiente. A fronteira real é o SO: o processo iniciado por `run` corre
# dentro de um bubblewrap com a raiz em READ-ONLY e só o workspace read-write,
# pelo que QUALQUER escrita fora do workspace falha ao nível do kernel,
# independentemente do comando, de `--yes`, de subprocessos ou de quoting.
#
# Propriedade herdada por todos os descendentes (mesma mount namespace). Leitura
# absoluta continua permitida (raiz ro-bind: cat /etc/hosts, cp /abs workspace/).
# P0-B (2026-10-29): rede NEGADA por omissão (`--unshare-net`); a excepção é
# explícita, por passo, via `ToolContext.network` (o runtime só a liga para
# comandos classificados EXTERNAL ou loopback provado, depois da policy) e para
# as sectools, cuja função É a rede. /tmp continua ro-bind do host (leitura
# absoluta legítima); a escrita fora do workspace falha no kernel.
#
# P0-B: NÃO HÁ FALLBACK PARA O HOST. Sem bwrap funcional e verificado, `_confine`
# devolve recusa e o `run`/sectools/validação não executam nada. `LUNA_SANDBOX=0`
# desliga o mecanismo e, por consequência, recusa execução — nunca a promove a
# shell directa. A garantia é do SO, não dos guards textuais (que continuam como
# defesa em profundidade).
_SANDBOX_PROBE: Optional[bool] = None
_SANDBOX_PROBE_REASON = "probe ainda não executado"
_SANDBOX_MECHANISM = "bubblewrap"

# Fronteira de LEITURA de credenciais (PHASE A.1 do closeout, 2026-09-30).
# `_CREDENCIAIS` na policy é um parser lexical sobre a string do comando: um glob
# (`cat ~/.s*/id_*`) não contém o token `.ssh`/`id_ed25519`, classifica READ_ONLY
# e corre em silêncio, lendo a chave privada real dentro do sandbox (raiz ro-bind
# é legível). A fronteira estrutural correcta é o SO: sombrear as credential
# stores na mount namespace do `run`, para que a leitura falhe ao nível do kernel
# de forma IDÊNTICA para literal, glob, variável ou subprocesso. Dirs -> tmpfs
# vazio; ficheiros -> /dev/null (leitura devolve EOF). Só se sombreiam caminhos
# EXISTENTES: sob raiz read-only o bwrap não cria o mountpoint de um caminho novo.
# read_file (sem shell, sem glob) continua coberto pelo gate CONFIRM da policy.
_CRED_DIRS = (".ssh", ".gnupg", ".aws", ".azure", ".kube", ".password-store",
              ".config/gh", ".docker", ".codex", ".claude", ".config/gcloud",
              ".config/hub", ".config/sops", ".config/age", ".config/1password",
              ".config/op", ".local/share/keyrings")
_CRED_FILES = (".netrc", ".pgpass", ".git-credentials", ".pypirc", ".npmrc",
               ".yarnrc", ".cargo/credentials", ".gem/credentials",
               ".m2/settings.xml", ".gradle/gradle.properties",
               ".config/pip/pip.conf", ".config/uv/uv.toml",
               ".bash_history", ".zsh_history", ".python_history",
               ".lesshst", ".viminfo")
_CRED_SYS_FILES = ("/etc/shadow", "/etc/gshadow", "/etc/sudoers",
                   "/etc/security/opasswd")
# Chaves privadas de host SSH: a raiz é ro-bind, logo legíveis por qualquer
# processo do sandbox. Não são necessárias a trabalho de projecto.
_CRED_SYS_GLOBS = ("/etc/ssh/ssh_host_*_key",)

# Ponteiros herdados para sockets de IPC do host. O --tmpfs sobre XDG_RUNTIME_DIR
# já apaga os sockets em si; isto remove os endereços órfãos do ambiente para que
# o processo no sandbox nem tente (e para não vazar o caminho real do host).
_IPC_ENV = ("DBUS_SESSION_BUS_ADDRESS", "DBUS_SYSTEM_BUS_ADDRESS", "SSH_AUTH_SOCK",
            "SSH_AGENT_PID", "GPG_AGENT_INFO", "WAYLAND_DISPLAY", "PULSE_SERVER",
            "PIPEWIRE_REMOTE", "XAUTHORITY", "DISPLAY", "SESSION_MANAGER")

# P0-B: ambiente MÍNIMO para código não confiável. NÃO é uma blacklist de
# segredos (que falha por omissão): é uma allowlist. Só o necessário para o
# processo arrancar e encontrar binários; tudo o resto (chaves, tokens, URLs de
# bases de dados, configuração de agentes) fica de fora. `HOME` fica porque as
# stores de credenciais são sombreadas no kernel por `_cred_blanks`; `PYTHONPATH`
# fica porque o código do workspace pode depender dele.
_ENV_ALLOW = frozenset({
    "PATH", "HOME", "USER", "LOGNAME", "SHELL", "TERM", "LANG", "LANGUAGE",
    "TZ", "TMPDIR", "PWD", "SHLVL", "PYTHONPATH", "VIRTUAL_ENV", "CONDA_PREFIX",
    "HF_HOME", "HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE",
})
# Sectools são ferramentas de rede/segurança explicitamente autorizadas: precisam
# do ambiente do operador (configs, chaves próprias) mas não das credenciais do
# agente. Aqui filtra-se por nome de segredo em vez de allowlist, para não
# quebrar bins que dependem de variáveis legítimas.
_SECRET_ENV = re.compile(
    r"KEY|TOKEN|SECRET|PASSWORD|PASSWD|PWD|CREDENTIAL|PRIVATE|AUTH|COOKIE|"
    r"SESSION|(?:^|_)PAT(?:$|_)|KUBECONFIG|DOCKER_CONFIG|DATABASE_URL|"
    r"REDIS_URL|MONGODB_URI|OPENAI|ANTHROPIC|DEEPSEEK|GEMINI|GROQ|"
    r"HUGGINGFACE|HF_TOKEN", re.I)


def _sandbox_env(base: dict, *, minimal: bool = True) -> dict:
    """Ambiente do processo isolado (P0-B).

    minimal=True -> allowlist, para código não confiável (`run`, pytest de
    validação, probe comportamental). minimal=False -> remove IPC do host e
    variáveis com forma de segredo, preservando o resto para sectools.
    Em ambos os casos os ponteiros de IPC do host (_IPC_ENV) nunca passam."""
    out = {}
    for k, v in base.items():
        if k in _IPC_ENV:
            continue
        if minimal:
            if k not in _ENV_ALLOW and not k.startswith("LC_"):
                continue
        elif _SECRET_ENV.search(k):
            continue
        elif k.upper().endswith("_PROXY") and "@" in str(v):
            # proxy com userinfo = credencial embutida no valor
            continue
        out[k] = v
    return out

# Sob --ro-bind / / o connect() a um socket UNIX NÃO é travado (EROFS só bloqueia
# regular files). Uma enumeração real do sandbox listou ~98 sockets IPC do host
# alcançáveis em /run e /tmp: bus de sistema, varlink do systemd (io.systemd.Login
# /Manager/FactoryReset/SysUpdate), libvirt (controlo de VMs), tailscaled, polkit,
# ssh-mux, Chromium singleton, X11, ICE. A fronteira correcta é estrutural (tmpfs
# vazio), não uma blacklist. /run inteiro é runtime de serviços, nada legítimo lá
# se lê, logo tapa-se por completo (/var/run é symlink -> /run, coberto). /tmp NÃO
# se pode tapar inteiro: leituras absolutas de /tmp são legítimas (`cp /tmp/x ws/`,
# fontes de sectools), por isso só se sombreiam as dirs de socket bem conhecidas.
# Resíduo: sockets de apps em dirs aleatórias sob /tmp (ex.: Chromium singleton)
# continuam alcançáveis — ver KNOWN LIMITATION nos docs (sem exec de código no
# host, só efeito na app; fechá-los exigiria tapar /tmp e partir leituras).
_RUNTIME_TMPFS = ("/run",)
_TMP_SOCK_DIRS = ("/tmp/.X11-unix", "/tmp/.ICE-unix", "/tmp/.XIM-unix",
                  "/tmp/.font-unix")


def _cauda_do_ficheiro(f, limite: int) -> str:
    """Últimos `limite` bytes de um ficheiro binário, decodificados sem rebentar.
    Não lê o ficheiro inteiro: o output pode ter atingido RLIMIT_FSIZE."""
    size = f.seek(0, os.SEEK_END)
    f.seek(max(0, size - limite))
    return f.read().decode("utf-8", "replace")


def _cred_blanks() -> list[str]:
    """Flags do bwrap que tornam ilegíveis as credential stores existentes."""
    home = Path.home()
    flags: list[str] = []
    for rel in _CRED_DIRS:
        p = home / rel
        if p.is_dir():
            flags += ["--tmpfs", str(p)]
    for rel in _CRED_FILES:
        p = home / rel
        if p.is_file():
            flags += ["--ro-bind", "/dev/null", str(p)]
    for abs_path in _CRED_SYS_FILES:
        if Path(abs_path).is_file():
            flags += ["--ro-bind", "/dev/null", abs_path]
    for pat in _CRED_SYS_GLOBS:
        for p in Path("/").glob(pat.lstrip("/")):
            if p.is_file():
                flags += ["--ro-bind", "/dev/null", str(p)]
    # XDG_RUNTIME_DIR (/run/user/$UID): sob --ro-bind / / os sockets de sessão
    # (D-Bus do utilizador, systemd --user, Wayland, PipeWire, Pulse, ssh-agent,
    # gpg-agent, keyring) ficavam connect()-áveis — EROFS só trava regular files,
    # não connect() a sockets UNIX. Via o bus do systemd --user, `systemd-run
    # --user` arrancava uma unit FORA da mount ns do sandbox = escrita no host
    # real (escape confirmado). Um tmpfs vazio por cima dá runtime dir privado e
    # escrevível (XDG_RUNTIME_DIR continua a apontar lá, correcto) sem os sockets.
    for d in (*_RUNTIME_TMPFS, *_TMP_SOCK_DIRS):
        if Path(d).is_dir():
            flags += ["--tmpfs", d]
    # XDG_RUNTIME_DIR (sob /run, já tmpfs acima) re-exposto vazio e escrevível:
    # programas que o usam como scratch continuam a funcionar, sem os sockets.
    xdg = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    if Path(xdg).is_dir():
        flags += ["--tmpfs", xdg]
    return flags


def _bwrap_base(exe: str, *, network: bool = False) -> list[str]:
    """Root mínima do caminho legado; nunca faz `--ro-bind / /`.

    O caminho legado é apenas para compatibilidade de testes internos. O
    state root não é montado: só runtime, /etc mínimo e tmpfs privados.
    """
    flags = [exe, "--unshare-user", "--unshare-pid", "--unshare-ipc",
             "--unshare-uts", "--hostname", "luna-sandbox",
             "--unshare-net", "--new-session", "--die-with-parent",
             "--proc", "/proc", "--dev", "/dev",
             "--tmpfs", "/tmp", "--tmpfs", "/run",
             "--dir", "/home", "--dir", "/etc"]
    for d in ("/usr", "/bin", "/lib", "/lib64", "/sbin", "/usr/local"):
        if Path(d).is_dir():
            flags += ["--ro-bind", d, d]
    for d in ("/etc/ssl", "/etc/ca-certificates"):
        if Path(d).is_dir():
            flags += ["--ro-bind", d, d]
    for f in ("/etc/hosts", "/etc/nsswitch.conf", "/etc/passwd", "/etc/group",
              "/etc/ld.so.cache", "/etc/localtime"):
        if Path(f).is_file():
            flags += ["--ro-bind", f, f]
    # `network` mantém-se na assinatura por compatibilidade; este caminho
    # legado nunca concede a netns do host. Produção usa o RuntimeExecutor.
    return flags


def _sandbox_reason() -> str:
    """Motivo observável do estado actual do isolamento (para recusas/proveniência)."""
    if _SANDBOX_PROBE is True and os.environ.get("LUNA_SANDBOX") != "0":
        return f"{_SANDBOX_MECHANISM} verificado"
    if not _sandbox_disponivel():
        return _SANDBOX_PROBE_REASON
    return f"{_SANDBOX_MECHANISM} verificado"


def _probe_isolation(exe: str) -> tuple[bool, str]:
    """Prova a root mínima real, através do mesmo `build_argv` do executor.

    Distingue sandbox indisponível/recusado de uma propriedade violada. Não
    usa `_bwrap_base`/`--ro-bind / /`: essa sonda antiga não provava a root
    mínima.
    """
    from .mcp.sandbox import build_argv
    import tempfile as _tempfile
    home = Path.home().resolve()
    py = shutil.which("python3") or "/usr/bin/python3"
    codigo = (
        "import os, sys\n"
        "def bad(n):\n"
        "    print(f'LUNA_P2_VIOLATION:{n}', flush=True); sys.exit(20 + n)\n"
        "if os.path.exists('/etc/shadow'): bad(1)\n"
        f"if os.path.exists({str(home)!r}): bad(2)\n"
        "if os.path.exists('/sys'): bad(3)\n"
        "if os.path.exists('/run/user'): bad(4)\n"
        "if not os.path.isdir('/workspace'): bad(5)\n"
        "if os.environ.get('HOME') != '/home/luna': bad(6)\n"
        "if os.environ.get('TMPDIR') != '/tmp': bad(7)\n"
        "try:\n"
        "    open('/workspace/p2-probe', 'w').write('x')\n"
        "    bad(8)\n"
        "except OSError:\n"
        "    pass\n"
        "try:\n"
        "    routes = open('/proc/net/route').read().splitlines()[1:]\n"
        "except OSError:\n"
        "    routes = []\n"
        "if routes: bad(9)\n"
        "print('LUNA_P2_ROOT_OK', flush=True)\n")
    env = {"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": "/home/luna",
           "TMPDIR": "/tmp", "LANG": "C"}
    with _tempfile.TemporaryDirectory(prefix="luna-p2-probe-") as td:
        try:
            argv = build_argv([py, "-c", codigo], cwd=Path(td),
                              workspace_mode="ro", auto_mount_args=False,
                              network=False, isolate_net=True,
                              workspace_source=Path(td))
        except Exception as e:  # noqa: BLE001
            return False, f"SANDBOX_REFUSED: {type(e).__name__}: {e}"
        try:
            r = subprocess.run(argv, env=env, capture_output=True, text=True,
                               timeout=15, close_fds=True)
        except subprocess.TimeoutExpired:
            return False, "PROPRIEDADE_VIOLADA: probe timeout"
        except (OSError, subprocess.SubprocessError) as e:
            return False, f"SANDBOX_REFUSED: probe não arrancou: {type(e).__name__}"
    if r.returncode == 0 and "LUNA_P2_ROOT_OK" in (r.stdout or ""):
        return True, "root mínima verificada pelo build_argv real"
    detail = (r.stdout or r.stderr or "").strip().replace("\n", " ")[:300]
    return False, f"PROPRIEDADE_VIOLADA: rc={r.returncode}; {detail}"


def _sandbox_disponivel() -> bool:
    """bwrap presente e com isolamento VERIFICADO. Probe único, em cache.

    P0-B: `LUNA_SANDBOX=0` já não promove a execução para o host; desliga o
    mecanismo e obriga a recusa. O resultado negativo é cacheado (o mecanismo
    não aparece a meio do processo), mas um timeout de probe não é cacheado."""
    global _SANDBOX_PROBE, _SANDBOX_PROBE_REASON
    if os.environ.get("LUNA_SANDBOX") == "0":
        _SANDBOX_PROBE_REASON = "LUNA_SANDBOX=0: isolamento desligado"
        return False
    if _SANDBOX_PROBE is not None:
        return _SANDBOX_PROBE
    exe = shutil.which("bwrap")
    if not exe:
        _SANDBOX_PROBE = False
        _SANDBOX_PROBE_REASON = "bubblewrap (bwrap) não encontrado"
        return False
    ok, motivo = _probe_isolation(exe)
    if "timeout" in motivo or "probe não arrancou" in motivo:
        # Falha transitória (carga, Popen mockado num teste, OSError de
        # arranque) não pode desligar o bwrap para o resto do processo.
        _SANDBOX_PROBE_REASON = motivo
        return False
    _SANDBOX_PROBE = ok
    _SANDBOX_PROBE_REASON = motivo
    return ok


def _sandbox_argv(cmd: str, ws: Path, *, network: bool = False,
                  protect: tuple = ()) -> Optional[list[str]]:
    """argv do bwrap que confina a escrita a `ws`, ou None se indisponível."""
    if not _sandbox_disponivel():
        return None
    try:
        state_boundary.assert_allowed(ws)
    except state_boundary.StateBoundaryError:
        return None
    exe = shutil.which("bwrap")
    ws = str(ws)
    # Ordem dos mounts (do mais geral para o mais específico):
    #   1. --bind ws: só o workspace é read-write;
    #   2. protect: ro-bind do filho de ws que contém estado interno;
    #   3. _cred_blanks: tmpfs//dev/null por cima das credential stores.
    # O passo 3 DEPOIS do 2 é deliberado: se um protecção ro-bind cobrir um
    # ancestral de uma store (ex.: HOME dentro do workspace), o blank da
    # credencial continua a prevalecer e a leitura falha no kernel. O inverso
    # re-exporia a store (achado do teste P0-B com HOME sob o workspace).
    return (_bwrap_base(exe, network=network) + ["--bind", ws, ws]
            + list(protect) + _cred_blanks()
            + ["--chdir", ws, "/bin/bash", "-c", cmd])


def _protect_flags(ws: Path, protected) -> list[str]:
    """Se o workspace é ANCESTRAL de estado protegido, o filho de `ws` no caminho
    até ele fica ro-bind (depois do --bind ws): é ponto de montagem, logo não pode
    ser renomeado/substituído (`mv state x` dá EBUSY) e tudo por baixo, incluindo
    dirs protegidos ainda inexistentes, fica read-only."""
    tops: list[str] = []
    for q in protected:
        if ws in q.parents:
            top = ws / q.relative_to(ws).parts[0]
            # ficheiro protegido directamente sob ws (o overlay MCP) também é ro-bind
            if top.exists() and str(top) not in tops:
                tops.append(str(top))
    return [f for t in tops for f in ("--ro-bind", t, t)]


def _confine(cmd: str, ws: Path, protected, *,
             network: bool = False) -> tuple[Optional[list[str]], str]:
    """(argv bwrap | None, motivo de recusa). Ponto único da fronteira de execução:
    `run`, sectools, pytest de validação e probes comportamentais passam por aqui.

    P0-B: NUNCA devolve (None, "") para executar no host. Sem isolamento
    verificado devolve (None, motivo) e o chamador tem de recusar. `network=True`
    é a única excepção de rede e tem de ser decidida fora do modelo (runtime ou
    definição da sectool), nunca a partir de argumentos não confiáveis."""
    if _is_protected(ws, protected):
        return None, f"working_directory dentro de estado protegido: {ws}"
    try:
        state_boundary.assert_allowed(ws)
    except state_boundary.StateBoundaryError as e:
        return None, f"fronteira de state root: {e}"
    try:
        reason = state_boundary.denial_reason(ws)
    except state_boundary.StateBoundaryError as e:
        return None, f"fronteira de state root indisponível: {e}"
    if reason:
        return None, f"caminho legado recusado: {reason}"
    for q in protected:
        # O caminho legado usa o cwd original e ro-bind do estado real para
        # bloquear escritas. Isso expõe leitura por desenho. Com um cwd
        # ancestral, a única política segura é recusar; o executor P1-C usa
        # uma cópia privada que exclui protected e não cai aqui.
        if ws in q.parents:
            return None, f"caminho legado recusado: workspace ancestral de estado protegido: {ws}"
        if not (ws / q.relative_to(ws).parts[0]).exists():
            # nada para ro-bind: o filho poderia ser criado (e forjado) por dentro
            return None, f"estado protegido ainda inexistente sob {ws}"
    sbox = _sandbox_argv(cmd, ws, network=network,
                         protect=tuple(_protect_flags(ws, protected)))
    if sbox is None:
        return None, (f"isolamento indisponível ({_SANDBOX_PROBE_REASON}); "
                      f"execução não confiável recusada (fail-closed)")
    return sbox, ""


def _run(args: dict, ctx: ToolContext) -> tuple[bool, str, str]:
    cmd = args["command"]
    # Bypass fechado (achado da missão LUNA M2): `write_file` recusa conteúdo
    # com segredo ANTES de escrever, mas `run("echo SEGREDO > f")`/`tee` chegava
    # ao mesmo resultado sem qualquer scan — mesmo mecanismo (looks_secret),
    # só quando o comando parece mesmo persistir para um ficheiro.
    if _WRITE_REDIRECT.search(cmd) and looks_secret(cmd):
        return (False, "",
                "comando parece escrever um segredo para um ficheiro (redirect/tee); "
                "recusado — usa write_file, que aplica o mesmo bloqueio")
    # Guard de confinamento (achado da auditoria agêntica 2026-09-24): read_file
    # recusa `../fora` mas `run("cat ../secret")` corria sem barreira. Fecha os
    # escapes RELATIVOS (`../`), tanto em `cd` como em argumentos de caminho, para
    # simetria com read_file. Leituras por caminho ABSOLUTO continuam permitidas de
    # propósito (OPS: /etc, /proc, `systemctl status`); a fronteira contra
    # exfiltração fica no gate EXTERNAL e na redacção do histórico do planner.
    # Heurística textual (não intercepta `bash -c`/`env`); falha fechada.
    base = ctx.working_directory.resolve()
    for seg in cmd.split("&&"):  # segmentos de cadeia simples; sh corrigirá o resto
        m = re.search(r"\bcd\s+(\S+)", seg)
        if m:
            raw = m.group(1).strip('"\'')
            try:
                ctx.resolve(raw)  # levanta ToolError se sair do workspace (abs ou rel)
            except ToolError:
                return False, "", (f"cd {m.group(1)}: fora do projeto — o trabalho decorre "
                                    f"sempre em {ctx.working_directory}; usa caminhos relativos")
    for tok in re.split(r"[\s;&|<>]+", cmd):
        t = tok.strip('"\'')
        if t.startswith("-") and "=" in t:      # --file=../x -> valida o valor
            t = t.split("=", 1)[1]
        elif t.startswith("-"):                  # flag simples, não é caminho
            continue
        if ".." not in t or "/" not in t or os.path.isabs(t):
            continue
        try:
            p = (base / t).resolve()
        except OSError:
            continue
        if base != p and base not in p.parents:
            return False, "", (f"{tok}: caminho relativo fora do workspace; o run está "
                                f"confinado a {ctx.working_directory}; ler fora do projecto "
                                f"não é permitido (usa um caminho dentro do workspace)")
    # Guard de confinamento — parte 2 (POLICY GAP confirmado 2026-09-30):
    # classify_command já marca escrita para fora do workspace como DESTRUCTIVE,
    # mas isso só pede confirmação humana — --yes salta-a e o comando escrevia
    # fora na mesma (`run("echo x > /tmp/f")` com --yes criava /tmp/f sem
    # barreira nenhuma). read_file/write_file/delete nunca dependem de
    # confirmação para o confinamento; --yes remove confirmação humana, nunca
    # fronteira de confinamento. Só o ALVO da escrita é validado — ler por
    # caminho absoluto continua permitido de propósito (guard acima).
    for m in re.finditer(r'>{1,2}\s*(?!&\d\b|/dev/(?:null|stdout|stderr)\b)([^\s;&|<>]+)', cmd):
        alvo = m.group(1)
        if _alvo_fora_do_workspace(alvo, ctx):
            return False, "", (f"{alvo}: escrita fora do workspace; o run está confinado a "
                                f"{ctx.working_directory} mesmo com --yes")
    for seg in re.split(r'[;&|]', cmd):
        if re.search(r'\btee\b', seg):
            for tok in re.split(r'\btee\b', seg, maxsplit=1)[1].split():
                if tok.startswith('-') or tok in ("/dev/null", "/dev/stdout", "/dev/stderr"):
                    continue
                if _alvo_fora_do_workspace(tok, ctx):
                    return False, "", (f"{tok}: escrita fora do workspace; o run está confinado "
                                        f"a {ctx.working_directory} mesmo com --yes")
    # Guard de confinamento — parte 3 (gap confirmado 2026-09-30, bateria
    # POST-Fase-C): a parte 2 só cobria redirect/tee. `run("rm /abs/fora")`
    # com --yes apagava fora do workspace sem barreira nenhuma — mais grave
    # que o gap do redirect, porque é irreversível. Mesma propriedade, mesmo
    # helper (_alvo_fora_do_workspace), agora também para os alvos de
    # rm/rmdir/shred/unlink/truncate/mv/cp/mkdir/touch/ln/install/sed -i.
    for alvo in _alvos_de_mutacao(cmd):
        if _alvo_fora_do_workspace(alvo, ctx):
            return False, "", (f"{alvo}: escrita fora do workspace; o run está confinado "
                                f"a {ctx.working_directory} mesmo com --yes")
    # Closeout final: o PDEATHSIG não passa aos netos. Com `cmd &` o passo
    # esperava pelo timeout e, depois de dado como FAILED, o processo em
    # background continuava a produzir efeito; `nohup cmd >/dev/null &`
    # sobrevivia ao passo DONE. Grupo próprio e SIGKILL ao grupo no fim do
    # passo, qualquer que seja a saída; o fim do passo é o fim do SHELL, não o
    # EOF de um pipe que o neto herdou. `setsid -f` sai do grupo: a marca
    # LUNA_RUN no ambiente apanha-o no fim do passo e no resume.
    ws = ctx.working_directory.resolve()
    # P1-C Fase 1: a excepção de rede deixa de ser universal. Um `run`
    # arbitrário para a Internet não recebe o netns do host; só a leitura
    # loopback já provada (curl para 127.0.0.1/localhost) mantém a excepção
    # local, explicitamente testada. O egress externo exige o proxy/allowlist
    # P1-B, que ainda não está integrado no `run`.
    rede = bool(ctx.network)
    if rede and not _loopback_explicito(cmd):
        motivo = ("rede externa recusada: o run exige proxy/allowlist de egress "
                  "P1-B (P1-C Fase 1); só loopback explícito é permitido")
        ctx.emit("sandbox_refused", tool="run", reason=motivo,
                 network=True, isolation="none")
        return False, "", motivo
    # P0-B/P1-C: o `run` é sempre código não confiável. O executor central
    # recusa sem isolamento verificado; não há caminho para o host.
    from . import runtime_exec
    # Invariante P1-C Fase 2: READ_ONLY é uma propriedade do filesystem, não
    # apenas da PolicyEngine. A classificação já foi feita pela policy; aqui
    # reutiliza-se a mesma função pura para escolher o modo da montagem.
    read_only_ws = classify_command(cmd, ws) == RiskLevel.READ_ONLY
    egress = (tuple(ctx.egress_hosts), tuple(ctx.egress_ports),
              bool(ctx.allow_loopback))
    if rede and not egress[0]:
        motivo = ("run com rede exige endpoint P1-B explícito; "
                  "socket direto e rede host estão desativados")
        ctx.emit("sandbox_refused", tool="run", reason=motivo,
                 network=True, isolation="none")
        return False, "", motivo
    if egress[0]:
        req = runtime_exec.ExecutionRequest(
            argv=("/bin/bash", "-c", cmd), cwd=ws, protected=tuple(ctx.protected),
            network="proxy", timeout=ctx.timeout, memory_mb=ctx.memory_mb,
            tool=(ctx.tool_name or "run"), read_only_workspace=read_only_ws,
            egress_hosts=egress[0], egress_ports=egress[1],
            allow_loopback=egress[2], purpose="run", run_mark=ctx.run_mark,
            lease_id=ctx.lease_id, args_hash=ctx.args_hash, task_id=ctx.task_id,
            params=dict(args), state_roots=tuple(ctx.state_roots))
    else:
        req = runtime_exec.ExecutionRequest(
            command=cmd, cwd=ws, protected=tuple(ctx.protected),
            network="none", timeout=ctx.timeout, memory_mb=ctx.memory_mb,
            tool=(ctx.tool_name or "run"), read_only_workspace=read_only_ws,
            purpose="run", run_mark=ctx.run_mark, lease_id=ctx.lease_id,
            args_hash=ctx.args_hash, task_id=ctx.task_id,
            params=dict(args), state_roots=tuple(ctx.state_roots))
    res = runtime_exec.execute(req)
    if res.state in ("SANDBOX_REFUSED", "INVALID", "SPAWN_ERROR"):
        ctx.emit("sandbox_refused", tool="run", reason=res.refusal_reason,
                 network=bool(ctx.network), isolation="none")
        return False, "", res.refusal_reason
    if res.state == "TIMEOUT":
        return False, "", f"timeout ({ctx.timeout}s)"
    rc = res.exit_code if res.exit_code is not None else -1
    out, err = res.stdout, res.stderr
    limites = _limites_do_passo(ctx.timeout, ctx.memory_mb)
    # O returncode é a única evidência estrutural que distingue um `pytest`
    # vermelho de um `pytest` que não chegou a correr, e o retorno da tool
    # (contrato ToolSpec.run) deita-o fora. Vai pelo canal estruturado de
    # M26.1, que já existe e já é drenado pelo runtime. SÓ aqui: os retornos
    # de recusa acima e o TimeoutExpired não executaram processo nenhum, e um
    # exit_code inventado para eles seria pior do que não o ter. P0-B: o mesmo
    # evento leva a proveniência do isolamento e dos limites efetivos.
    ctx.emit("process_result", returncode=rc, command=cmd,
             isolation=_SANDBOX_MECHANISM, network=bool(ctx.network),
             probe=_sandbox_reason(), limits=dict(limites))
    ok = rc == 0
    resposta = _resposta_negativa(cmd) if rc == 1 and not err.strip() else None
    if resposta:
        # sob asserção («confirma que a.txt contém banana») o «não» desmente o
        # pedido e continua falha, como na base 13b9699
        ok = not ctx.afirmacao
        # dentro dos 8000 que o runtime guarda: cortado, o marcador sumia do
        # step.output e o verificador deixava de ver o «não» (sec-review)
        marca = f"\n[exit 1: {resposta}]"
        out = out[-(8000 - len(marca)):]
        out = out + marca if out and not out.endswith("\n") else out + marca[1:]
    return ok, out, err if not ok else ""


# Predicados POSIX: rc=1 é a resposta «não», não uma falha (opevo 2026-10-06:
# `diff a.txt b.txt` com a diferença certa no stdout dava INCOMPLETE CONFLICTING).
# rc>=2 continua erro e o exit_code real fica no ledger.
_PREDICADO = re.compile(r'\s*(?:(diff|cmp)|(grep|egrep|fgrep|zgrep|rg)|(test|\[))\s')
# filtro de inclusão: `grep -r x --include=*.nope .` e `rg x -g '*.nope'` saem
# com 1 sem ler nenhum ficheiro, e calados; isso não prova ausência (sec-review)
_FILTRO_FICHEIROS = re.compile(r'\s(?:--(?:include|glob|iglob|type)\b(?!-)|-[a-zA-Z]*[gt](?=\s|$))')


def _resposta_negativa(cmd: str) -> str | None:
    """Significado do rc=1 de um predicado em comando SIMPLES; numa cadeia o
    rc=1 pode vir de qualquer elo e continua a ser falha."""
    m = _PREDICADO.match(cmd)
    vista = _vista_shell(cmd)
    if not m or vista is None or re.search(r'[;|`\n]|\$\(|(?<!>)&(?!>)', vista):
        return None
    if m.group(2) and _FILTRO_FICHEIROS.search(vista):
        return None
    # um redirect para ficheiro que falha também sai com 1; com stderr desviado
    # (`2>/dev/null <falta.txt`, `2>&1 >x/y`) não há stderr que o denuncie
    outros = re.sub(r'(?:\d|&)>>?\s*\S+|\d?>&\s*\d|\d?>>?\s*/dev/null\b', ' ', vista)
    if outros != vista and re.search(r'[<>]', outros) and re.search(r'2>|&>|>&', vista):
        return None
    return ("os ficheiros diferem" if m.group(1) else
            "sem correspondências" if m.group(2) else "condição falsa")


def _write_file(args: dict, ctx: ToolContext) -> tuple[bool, str, str]:
    content = args["content"]
    # reject-before-write: mesmo mecanismo de memory.py (SecretRejected) — um
    # segredo detectado nunca chega a tocar o disco, não só os logs.
    if looks_secret(content):
        return (False, "",
                "conteúdo parece conter um segredo; escrita recusada "
                "(usa um cofre, não um ficheiro do projeto)")
    p = ctx.resolve(args["path"])
    _mkdir_confinado(ctx, p)
    # temporário + replace no mesmo directório (fd verificado): o alvo nunca é
    # aberto pelo nome, e um hard link para fora do workspace é substituído em
    # vez de alterar o inode partilhado. Modo do ficheiro anterior preservado.
    tmp = f".{p.name}.luna-{uuid.uuid4().hex[:8]}"
    try:
        dfd = _dir_confinado(ctx, p)
        try:
            try:
                modo = os.stat(p.name, dir_fd=dfd, follow_symlinks=False).st_mode & 0o7777
            except FileNotFoundError:
                modo = None
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666, dir_fd=dfd)
            try:
                with os.fdopen(fd, "w") as f:
                    if modo is not None:
                        os.fchmod(f.fileno(), modo)
                    f.write(content)
                os.replace(tmp, p.name, src_dir_fd=dfd, dst_dir_fd=dfd)
            except BaseException:
                try:
                    os.unlink(tmp, dir_fd=dfd)
                except FileNotFoundError:
                    pass
                raise
        finally:
            os.close(dfd)
    except OSError as e:
        return False, "", str(e)
    return True, f"escrito {p} ({len(content)} bytes)", ""


def _delete(args: dict, ctx: ToolContext) -> tuple[bool, str, str]:
    p = ctx.resolve(args["path"])
    import shutil
    import stat
    if any(p in q.parents for q in ctx.protected):
        return False, "", f"apagar {p} apagaria estado protegido"
    if p == ctx.working_directory.resolve():
        # a raiz não tem parent confinado: comportamento anterior
        try:
            shutil.rmtree(p)
        except OSError as e:
            return False, "", str(e)
        return True, f"apagado {p}", ""
    try:
        dfd = _dir_confinado(ctx, p)
        try:
            modo = os.stat(p.name, dir_fd=dfd, follow_symlinks=False).st_mode
            if stat.S_ISDIR(modo):
                shutil.rmtree(p.name, dir_fd=dfd)
            else:
                os.unlink(p.name, dir_fd=dfd)
        finally:
            os.close(dfd)
    except FileNotFoundError:
        return False, "", f"não existe: {p}"
    except OSError as e:
        return False, "", str(e)
    return True, f"apagado {p}", ""


# ---------------------------------------------------------------------------
# Verificadores de pós-condição (missão M18) — determinísticos, mesma forma
# de resolução de caminho que as próprias tools; NUNCA assumem que ok=True
# do run() já prova o estado real (agent/simulation.py::mark_committed()).
# ---------------------------------------------------------------------------
def _verify_write_file(args: dict, ctx: ToolContext) -> dict:
    try:
        p = ctx.resolve(args.get("path", ""))
    except ToolError as e:
        return {"ok": False, "detail": str(e)}
    if not p.is_file():
        return {"ok": False, "detail": "ficheiro não existe após execução"}
    return {"ok": True, "detail": f"existe, {p.stat().st_size} bytes"}


def _verify_delete(args: dict, ctx: ToolContext) -> dict:
    try:
        p = ctx.resolve(args.get("path", ""))
    except ToolError as e:
        return {"ok": False, "detail": str(e)}
    return {"ok": not p.exists(), "detail": "já não existe" if not p.exists() else "AINDA existe"}


def _sql_validate(args: dict, ctx: ToolContext) -> tuple[bool, str, str]:
    """Valida sintaxe e extrai tabelas/colunas de uma query SQL (read-only).
    Requer sqlparse instalado (sistema ou venv); sem ele, devolve erro claro."""
    try:
        import sqlparse
        from sqlparse import sql as _sql
    except ImportError:
        return False, "", "sqlparse não instalado (pip install sqlparse no venv do projeto)"
    query = str(args.get("query", "")).strip()
    if not query:
        return False, "", "query vazia"
    try:
        parsed = sqlparse.parse(query)
        if not parsed or not parsed[0].tokens:
            return False, "", "query não parseável"
        stmt = parsed[0]
        # identificação de tabelas: identificadores após FROM/JOIN
        tables = sorted(set(re.findall(r"\b(?:from|join)\s+([a-zA-Z_][\w.]*)", query, re.I)))
        kind = stmt.get_type()  # SELECT, INSERT, CREATE, UNKNOWN...
        if kind in ("", "UNKNOWN"):
            return False, "", "statement não reconhecida (tipo UNKNOWN) — verifique a sintaxe"
        return True, f"tipo={kind} tabelas={tables or '—'} sintaxe_ok", ""
    except Exception as e:  # noqa: BLE001
        return False, "", f"erro de parse: {e}"


def _data_query(args: dict, ctx: ToolContext) -> tuple[bool, str, str]:
    """SQL analítico SELECT-only sobre CSV/Parquet/JSON do projeto via DuckDB.
    READ_ONLY: só SELECT/WITH; caminhos confinados ao workspace; ficheiro dentro
    do projeto. Requer duckdb no venv (~/ai/.venv)."""
    query = str(args.get("query", "")).strip().rstrip(";")
    if not query:
        return False, "", "query vazia"
    if not re.match(r"^(select\b|with\b)", query, re.I):
        return False, "", "só SELECT/WITH é permitido (tool read-only)"
    forbidden = re.search(r"\b(insert|update|delete|drop|alter|create|copy|attach|pragma|export|install|load)\b|\bload_extension\b", query, re.I)
    if forbidden:
        return False, "", f"palavra proibida em tool read-only: {forbidden.group(0)}"
    # validar ficheiros referidos na query dentro do workspace: qualquer path
    # absoluto citado, com traversal ou com separador windows é bloqueado;
    # symlinks que fujam do workspace também (resolve antes de executar)
    for m in re.finditer(r"['\"]([^'\"\n]+)['\"]", query):
        p = m.group(1)
        if os.path.isabs(p) or ".." in p.split("/") or "\\" in p:
            return False, "", f"ficheiro fora do projeto: {p}"
        try:
            ctx.resolve(p)
        except ToolError:
            return False, "", f"ficheiro fora do projeto: {p}"
    duckdb_py = None
    for cand in (ctx.working_directory / ".venv/bin/python", Path("/home/elromeu/ai/.venv/bin/python")):
        if cand.is_file():
            duckdb_py = cand
            break
    if duckdb_py is None:
        return False, "", "venv com duckdb não encontrado"
    from . import runtime_exec
    res = runtime_exec.execute(runtime_exec.ExecutionRequest(
        argv=(str(duckdb_py), "-c",
              "import duckdb,sys,json; con=duckdb.connect(); con.execute('SET threads TO 4'); "
              # caminhos construídos em runtime (chr(47)||'etc'...) escapam à validação textual:
              # o próprio DuckDB confina o I/O ao workspace e não carrega extensões (httpfs)
              "con.execute('SET allowed_directories=$1', [[sys.argv[2]]]); "
              "con.execute('SET autoinstall_known_extensions=false'); "
              "con.execute('SET autoload_known_extensions=false'); "
              "con.execute('SET enable_external_access=false'); con.execute('SET lock_configuration=true'); "
              "r=con.execute(sys.argv[1]); print(json.dumps({'cols':[d[0] for d in r.description],"
              "'rows':r.fetchmany(200)}))", query, str(ctx.working_directory.resolve())),
        cwd=ctx.working_directory.resolve(), protected=tuple(ctx.protected),
        read_only_workspace=True, timeout=ctx.timeout,
        readonly_roots=(Path(duckdb_py).expanduser().absolute().parent.parent,),
        tool=(ctx.tool_name or "duckdb_query"), lease_id=ctx.lease_id, args_hash=ctx.args_hash,
        task_id=ctx.task_id, workspace=str(ctx.working_directory.resolve()), purpose="tool:duckdb"))
    if res.state in ("SANDBOX_REFUSED", "INVALID", "SPAWN_ERROR"):
        return False, "", res.refusal_reason
    if res.state == "TIMEOUT":
        return False, "", "duckdb timeout"
    if res.exit_code != 0:
        return False, "", f"duckdb: {([l for l in (res.stderr or '').splitlines() if 'Error' in l or 'Exception' in l] or ['erro desconhecido'])[-1][:400]}"
    try:
        d = json.loads((res.stdout or "").strip().splitlines()[-1])
    except (json.JSONDecodeError, IndexError):
        return False, "", "duckdb: saída inesperada"
    # read_text de um caminho ausente devolve zero linhas e exit 0 no DuckDB.
    # Isso não é uma leitura válida: distinguir "vazio" (uma linha com conteúdo
    # vazio) de "inacessível" (nenhuma linha) evita aceitar uma prova negativa
    # fabricada, incluindo caminhos construídos em runtime.
    if "read_text" in query.lower() and not d.get("rows"):
        return False, "", "duckdb: read_text sem conteúdo (ficheiro inacessível ou ausente)"
    lines = [" | ".join(d["cols"])]
    lines += [" | ".join(str(c) for c in row) for row in d["rows"]]
    note = "" if len(d["rows"]) < 200 else "\n(truncado a 200 linhas)"
    return True, "\n".join(lines) + note, ""


# ---------------------------------------------------------------------------
# Escrita de documentos estruturados (Objectivo 4): doc_write (DOCX) e
# sheet_write (XLSX). Ferramentas DEDICADAS e seguras, para não empurrar
# `run`+python como solução de escrita de documentos. Input ESTRUTURADO
# (blocos / linhas), caminho confinado (ctx.resolve), recusa de segredo ANTES
# de tocar o disco, neutralização de injecção de fórmula (XLSX) e de
# caracteres de controlo (DOCX), e verificação por REABERTURA do ficheiro.
#
# Dependências: python-docx (`docx`) e openpyxl, ambas puro-Python, locais,
# sem serviço externo. Ausência de uma delas é degradação honesta: erro
# claro, nunca um stub silencioso.
# ---------------------------------------------------------------------------
def _write_bytes_atomic(ctx: ToolContext, p: Path, data: bytes) -> None:
    """Escreve bytes em `p` com a MESMA dança endurecida de _write_file:
    temporário + os.replace relativo ao fd do directório (inode, não nome),
    para um documento binário (DOCX/XLSX) nunca ser aberto pelo nome nem
    escapar por um symlink trocado a meio. Preserva o modo do ficheiro
    anterior. Levanta OSError/ToolError em falha."""
    _mkdir_confinado(ctx, p)
    tmp = f".{p.name}.luna-{uuid.uuid4().hex[:8]}"
    dfd = _dir_confinado(ctx, p)
    try:
        try:
            modo = os.stat(p.name, dir_fd=dfd, follow_symlinks=False).st_mode & 0o7777
        except FileNotFoundError:
            modo = None
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666, dir_fd=dfd)
        try:
            with os.fdopen(fd, "wb") as f:
                if modo is not None:
                    os.fchmod(f.fileno(), modo)
                f.write(data)
            os.replace(tmp, p.name, src_dir_fd=dfd, dst_dir_fd=dfd)
        except BaseException:
            try:
                os.unlink(tmp, dir_fd=dfd)
            except FileNotFoundError:
                pass
            raise
    finally:
        os.close(dfd)


# --- XLSX -------------------------------------------------------------------
_FORMULA_TRIGGERS = ("=", "+", "-", "@")


def _xlsx_cell(v):
    """Normaliza UMA célula para escrita segura, devolvendo (valor, is_trigger).
    Só escalares (str/número/bool/None); dict/list não são célula e são
    recusados. Uma string que começa por `= + - @` ou por tab/CR/LF é DADO,
    nunca fórmula: `is_trigger=True` sinaliza ao escritor para a forçar a texto
    e ao verificador para confirmar que não ficou fórmula."""
    if v is None or isinstance(v, bool) or isinstance(v, (int, float)):
        return v, False
    if isinstance(v, str):
        trigger = bool(v) and (v[0] in _FORMULA_TRIGGERS or v[0] in "\t\r\n")
        return v, trigger
    raise ToolError(f"célula não é escalar (str/número/bool/None): {type(v).__name__}")


def _sheet_plan(args: dict) -> tuple[str, list[list]]:
    """(nome_da_folha, grelha) a partir do input estruturado. Partilhado por
    _sheet_write e pelo verificador, para a reabertura comparar contra o que
    foi MESMO pedido (mesma normalização dos dois lados)."""
    name = (str(args.get("sheet_name") or "Dados").strip()) or "Dados"
    if len(name) > 31 or any(ch in name for ch in r"[]:*?/\\"):
        raise ToolError("nome de folha inválido (máx 31 chars, sem []:*?/\\)")
    header = args.get("header")
    rows_in = args.get("rows")
    if header is None and rows_in is None:
        raise ToolError("sheet_write exige `rows` (lista de linhas) e/ou `header`")
    grid: list[list] = []
    if header is not None:
        if not isinstance(header, list):
            raise ToolError("`header` tem de ser uma lista de células")
        grid.append(list(header))
    if rows_in is not None:
        if not isinstance(rows_in, list):
            raise ToolError("`rows` tem de ser uma lista de linhas")
        for r in rows_in:
            if not isinstance(r, list):
                raise ToolError("cada linha de `rows` tem de ser uma lista de células")
            grid.append(list(r))
    if not grid:
        raise ToolError("nada para escrever (sem header nem linhas)")
    return name, grid


def _sheet_write(args: dict, ctx: ToolContext) -> tuple[bool, str, str]:
    try:
        import openpyxl
    except ImportError:
        return False, "", ("openpyxl não instalado (dependência de sheet_write; "
                           "pip install openpyxl no venv do projeto)")
    if not args.get("path"):
        return False, "", "sheet_write sem `path`: indica o ficheiro .xlsx a escrever"
    try:
        p = ctx.resolve(args["path"])
    except ToolError as e:
        return False, "", str(e)
    if p.suffix.lower() != ".xlsx":
        return False, "", "sheet_write só escreve .xlsx"
    try:
        name, grid = _sheet_plan(args)
        cells = [[_xlsx_cell(c) for c in row] for row in grid]
    except ToolError as e:
        return False, "", str(e)
    # recusa-antes-de-escrever: segredo em qualquer célula de texto (ou no nome
    # da folha) nunca toca o disco — mesma porta que _write_file.
    flat = "\n".join([name] + [v for row in cells for v, _ in row if isinstance(v, str)])
    if looks_secret(flat):
        return False, "", ("conteúdo parece conter um segredo; escrita recusada "
                           "(usa um cofre, não um ficheiro do projeto)")
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = name
    for ri, row in enumerate(cells, start=1):
        for ci, (val, trigger) in enumerate(row, start=1):
            cell = ws.cell(row=ri, column=ci)
            cell.value = val
            if trigger:
                cell.data_type = "s"   # força TEXTO: não é executada como fórmula
    import io
    buf = io.BytesIO()
    wb.save(buf)
    try:
        _write_bytes_atomic(ctx, p, buf.getvalue())
    except (OSError, ToolError) as e:
        return False, "", str(e)
    ncols = max((len(r) for r in cells), default=0)
    ctx.emit("sheet_write", path=str(p.relative_to(ctx.working_directory.resolve())),
             sheet=name, rows=len(cells), cols=ncols)
    return True, f"escrito {p} (folha '{name}', {len(cells)} linhas x {ncols} colunas)", ""


def _verify_sheet_write(args: dict, ctx: ToolContext) -> dict:
    try:
        import openpyxl
    except ImportError:
        return {"ok": False, "detail": "openpyxl não instalado"}
    try:
        p = ctx.resolve(args.get("path", ""))
        name, grid = _sheet_plan(args)
        expected = [[_xlsx_cell(c) for c in row] for row in grid]
    except ToolError as e:
        return {"ok": False, "detail": str(e)}
    if not p.is_file():
        return {"ok": False, "detail": "ficheiro não existe após execução"}
    try:
        wb = openpyxl.load_workbook(p, data_only=False)
    except Exception as e:  # noqa: BLE001 - reabertura falhada é resultado, não crash
        return {"ok": False, "detail": f"reabertura falhou (XLSX inválido?): {e}"}
    if name not in wb.sheetnames:
        return {"ok": False, "detail": f"folha '{name}' ausente no ficheiro reaberto"}
    ws = wb[name]
    for ri, row in enumerate(expected, start=1):
        for ci, (val, trigger) in enumerate(row, start=1):
            cell = ws.cell(row=ri, column=ci)
            if cell.value != val:
                return {"ok": False,
                        "detail": f"célula {cell.coordinate}: esperava {val!r}, leu {cell.value!r}"}
            if trigger and cell.data_type == "f":
                return {"ok": False,
                        "detail": f"célula {cell.coordinate} escrita como FÓRMULA (injecção não neutralizada)"}
    return {"ok": True, "detail": f"reaberto: folha '{name}', {len(expected)} linhas verificadas"}


# --- DOCX -------------------------------------------------------------------
_XML_CTRL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


def _xml_clean(s: str) -> str:
    """Remove caracteres de controlo inválidos em XML 1.0 (0x00-0x1F excepto
    \\t \\n \\r). python-docx levanta ValueError neles; limpá-los produz um
    documento válido em vez de uma excepção."""
    return _XML_CTRL.sub("", s)


def _doc_blocks(args: dict) -> list[dict]:
    """Lista normalizada de blocos {kind, text, level} a partir do input.
    Aceita `blocks` estruturado E/OU `content` (texto dividido em parágrafos
    por linhas em branco). Partilhado por _doc_write e pelo verificador."""
    out: list[dict] = []
    blocks = args.get("blocks")
    if blocks is not None:
        if not isinstance(blocks, list):
            raise ToolError("`blocks` tem de ser uma lista")
        for b in blocks:
            if not isinstance(b, dict):
                raise ToolError("cada bloco tem de ser um objecto {type, text}")
            kind = str(b.get("type") or "paragraph").lower()
            if kind == "table":
                # mesma validação de header/rows que sheet_write; células em texto
                _, grid = _sheet_plan({"header": b.get("header"), "rows": b.get("rows")})
                grid = [[_xml_clean("" if c is None else str(c)) for c in r] for r in grid]
                if not any(grid):
                    raise ToolError("tabela sem células")
                out.append({"kind": "table", "rows": grid, "level": 1,
                            "text": "\n".join("\t".join(r) for r in grid)})
                continue
            if kind not in ("heading", "paragraph", "bullet"):
                raise ToolError(f"tipo de bloco desconhecido: {kind}")
            try:
                level = max(1, min(9, int(b.get("level", 1))))
            except (TypeError, ValueError):
                level = 1
            out.append({"kind": kind, "text": _xml_clean(str(b.get("text", ""))), "level": level})
    content = args.get("content")
    if content is not None:
        for para in str(content).split("\n\n"):
            para = _xml_clean(para.strip())
            if para:
                out.append({"kind": "paragraph", "text": para, "level": 1})
    if not out:
        raise ToolError("doc_write exige `blocks` (lista) e/ou `content` (texto)")
    return out


def _doc_write(args: dict, ctx: ToolContext) -> tuple[bool, str, str]:
    try:
        from docx import Document
    except ImportError:
        return False, "", ("python-docx não instalado (dependência de doc_write; "
                           "pip install python-docx no venv do projeto)")
    if not args.get("path"):
        return False, "", "doc_write sem `path`: indica o ficheiro .docx a escrever"
    try:
        p = ctx.resolve(args["path"])
    except ToolError as e:
        return False, "", str(e)
    if p.suffix.lower() != ".docx":
        return False, "", "doc_write só escreve .docx"
    try:
        blocks = _doc_blocks(args)
    except ToolError as e:
        return False, "", str(e)
    title = _xml_clean(str(args.get("title", "")).strip())
    flat = "\n".join([title] + [b["text"] for b in blocks])
    if looks_secret(flat):
        return False, "", ("conteúdo parece conter um segredo; escrita recusada "
                           "(usa um cofre, não um ficheiro do projeto)")
    doc = Document()
    if title:
        doc.add_heading(title, level=0)
    for b in blocks:
        if b["kind"] == "heading":
            doc.add_heading(b["text"], level=b["level"])
        elif b["kind"] == "bullet":
            doc.add_paragraph(b["text"], style="List Bullet")
        elif b["kind"] == "table":
            t = doc.add_table(rows=len(b["rows"]), cols=max(len(r) for r in b["rows"]) or 1)
            t.style = "Table Grid"
            for ri, r in enumerate(b["rows"]):
                for ci, v in enumerate(r):
                    t.cell(ri, ci).text = v
        else:
            doc.add_paragraph(b["text"])
    import io
    buf = io.BytesIO()
    try:
        doc.save(buf)
    except ValueError as e:
        return False, "", f"conteúdo inválido para DOCX: {e}"
    try:
        _write_bytes_atomic(ctx, p, buf.getvalue())
    except (OSError, ToolError) as e:
        return False, "", str(e)
    ctx.emit("doc_write", path=str(p.relative_to(ctx.working_directory.resolve())),
             blocks=len(blocks), title=bool(title))
    return True, f"escrito {p} ({len(blocks)} bloco(s){', com título' if title else ''})", ""


def _verify_doc_write(args: dict, ctx: ToolContext) -> dict:
    try:
        from docx import Document
    except ImportError:
        return {"ok": False, "detail": "python-docx não instalado"}
    try:
        p = ctx.resolve(args.get("path", ""))
        blocks = _doc_blocks(args)
    except ToolError as e:
        return {"ok": False, "detail": str(e)}
    if not p.is_file():
        return {"ok": False, "detail": "ficheiro não existe após execução"}
    try:
        doc = Document(p)
    except Exception as e:  # noqa: BLE001 - reabertura falhada é resultado, não crash
        return {"ok": False, "detail": f"reabertura falhou (DOCX inválido?): {e}"}
    texts = [par.text for par in doc.paragraphs]
    tabelas = [b["rows"] for b in blocks if b["kind"] == "table"]
    for b in blocks:
        if b["kind"] != "table" and b["text"] and b["text"] not in texts:
            return {"ok": False, "detail": f"bloco ausente no ficheiro reaberto: {b['text'][:40]!r}"}
    lidas = [[[c.text for c in r.cells] for r in t.rows] for t in doc.tables]
    largura = [max(len(r) for r in g) for g in tabelas]
    esperadas = [[(r + [""] * w)[:w] for r in g] for g, w in zip(tabelas, largura)]
    if lidas != esperadas:
        return {"ok": False, "detail": f"tabelas reabertas diferem do pedido "
                                       f"({len(lidas)} lida(s), {len(esperadas)} pedida(s))"}
    return {"ok": True, "detail": f"reaberto: {len(doc.paragraphs)} parágrafos, {len(blocks)} blocos verificados"}


# ---------------------------------------------------------------------------
# Registo
# ---------------------------------------------------------------------------
def _doc_read(args: dict, ctx: ToolContext) -> tuple[bool, str, str]:
    """Extrai conteúdo de documento (PDF/DOCX/XLSX/PPTX/CSV/TXT/MD) via DoclingParser.
    Para XLSX usa também openpyxl para fórmulas/valores avaliados (caso TOTAL)."""
    p = ctx.resolve(args["path"])
    if not p.is_file():
        return False, "", f"não é ficheiro: {p}"
    try:
        blocks, meta = DoclingParser().parse(p, protected=ctx.protected, read_only=True, lease_id=ctx.lease_id, tool_name=ctx.tool_name, args_hash=ctx.args_hash,
            task_id=ctx.task_id, workspace=str(ctx.working_directory.resolve()), params=args)
    except (DocParseError, OSError) as e:
        return False, "", str(e)
    parts = []
    for b in blocks:
        tag = f"[{b.kind}{' p' + str(b.page) if b.page else ''}] " if b.kind != "text" else ""
        parts.append(f"{tag}{b.text}")
    out = "\n".join(parts)
    if p.suffix.lower() == ".xlsx":
        # Ausência da biblioteca é degradação legítima e silenciosa (Docling já
        # devolveu os valores); QUALQUER outro erro — ficheiro corrompido, zip
        # inválido, permissões — é dito na saída. Um `except Exception: pass`
        # aqui fazia um .xlsx ilegível parecer um .xlsx sem fórmulas.
        try:
            import openpyxl
        except ImportError:
            openpyxl = None
        if openpyxl is not None:
            try:
                wb = openpyxl.load_workbook(p, data_only=False)
                fcells = []
                for ws in wb.worksheets:
                    for row in ws.iter_rows():
                        for c in row:
                            if isinstance(c.value, str) and c.value.startswith("="):
                                fcells.append(f"{ws.title}!{c.coordinate}={c.value}")
                if fcells:
                    out += "\n[FÓRMULAS XLSX (openpyxl, não avaliadas)]\n" + "\n".join(fcells[:100])
            except Exception as e:  # noqa: BLE001 — openpyxl levanta tipos variados
                out += f"\n[FÓRMULAS XLSX: não extraídas — {type(e).__name__}: {str(e)[:120]}]"
    limit = int(args.get("max_bytes", 20000))
    # M26.1: blocos com PÁGINA e secção já existem aqui e morriam nesta função.
    # Só emitem os formatos com estrutura documental real — um .md ou .txt não
    # tem página nem secção, e fabricar-lhe proveniência de documento seria
    # ligar um produtor que não produz.
    _emit_doc_structure(ctx, p, blocks)
    return True, out[:limit], ""


_DOC_STRUCTURED_EXT = {".pdf", ".docx", ".pptx", ".odt", ".odp"}
_DATA_STRUCTURED_EXT = {".csv", ".tsv"}


def _emit_doc_structure(ctx: ToolContext, p: Path, blocks: list) -> None:
    ext = p.suffix.lower()
    if ext in _DATA_STRUCTURED_EXT:
        # tabular tem extractor determinístico próprio (esquema + contagem), que
        # lê o ficheiro em vez de interpretar o texto já achatado.
        ctx.emit("data", path=str(p.relative_to(ctx.working_directory.resolve())))
        return
    if ext not in _DOC_STRUCTURED_EXT:
        return
    por_pagina: dict = {}
    for b in blocks:
        chave = b.page if isinstance(b.page, int) else None
        alvo = por_pagina.setdefault(chave, {"page": chave, "section": b.section, "text": []})
        alvo["text"].append(b.text)
    ctx.emit("document", path=str(p.relative_to(ctx.working_directory.resolve())),
             pages=[{"page": v["page"], "section": v["section"],
                     "text": "\n".join(v["text"])}
                    for _, v in sorted(por_pagina.items(),
                                       key=lambda kv: (kv[0] is None, kv[0] or 0))])


# Freeze A3: modalidades não textuais que tornam as media tools relevantes
# qualquer que seja a rota (ex.: «o que diz foto.png?» é GENERAL).
_MEDIA_MODALITIES = {"IMAGE": "VISION", "AUDIO": "CONTENT", "VIDEO": "CONTENT"}


def select_tools(registry: dict[str, ToolSpec], capabilities, *,
                 modalities=()) -> tuple[dict[str, ToolSpec], list[str]]:
    """Subconjunto do registry que o LLM recebe para esta task: as tools
    universais mais as que declaram uma das `capabilities` da rota (ou das
    modalidades pedidas). Determinístico, só por metadata. Devolve
    (seleccionadas, omitidas); o registry de origem não é alterado."""
    caps = {c.upper() for c in capabilities}
    caps |= {_MEDIA_MODALITIES[m] for m in modalities if m in _MEDIA_MODALITIES}
    sel = {n: s for n, s in registry.items()
           if not s.capabilities or caps & {c.upper() for c in s.capabilities}}
    return sel, [n for n in registry if n not in sel]


def build_registry() -> dict[str, ToolSpec]:
    # missão M18: preview/postcondition_verifier importados aqui (não ao
    # nível do módulo) só para tornar explícito que agent/simulation.py lê
    # ToolSpec, nunca o contrário — tools.py continua a FROZEN CORE que não
    # depende de simulation.py para correr sem M18.
    from .simulation import (_preview_delete, _preview_doc_write, _preview_run,
                             _preview_sheet_write, _preview_write_file)
    specs = [
        ToolSpec("read_file", "Lê um ficheiro de texto do projeto.", RiskLevel.READ_ONLY,
                 True, _read_file, input_schema={"path": "str"}, idempotent=True),
        ToolSpec("list_dir", "Lista o conteúdo de um diretório.", RiskLevel.READ_ONLY,
                 True, _list_dir, input_schema={"path": "str?"}, idempotent=True),
        ToolSpec("grep", "Procura um padrão recursivamente no projeto.", RiskLevel.READ_ONLY,
                 True, _grep, input_schema={"pattern": "str", "path": "str?"}, idempotent=True),
        ToolSpec("find_files", "Encontra ficheiros por nome.", RiskLevel.READ_ONLY,
                 True, _find_files, input_schema={"name": "str", "path": "str?"}, idempotent=True),
        ToolSpec("run", "Corre um comando shell no projeto. O risco é classificado "
                        "dinamicamente pelo comando (rm/dd->DESTRUCTIVE, sudo->PRIVILEGED, "
                        "curl/push->EXTERNAL, ls/cat->READ_ONLY, resto->SAFE_WRITE).",
                 RiskLevel.SAFE_WRITE, False, _run, input_schema={"command": "str"},
                 preview=_preview_run, idempotent=None),
        ToolSpec("write_file", "Escreve/cria um ficheiro no projeto.", RiskLevel.SAFE_WRITE,
                 False, _write_file, input_schema={"path": "str", "content": "str"},
                 preview=_preview_write_file, postcondition_verifier=_verify_write_file, idempotent=True),
        ToolSpec("delete", "Apaga um ficheiro ou diretório (irreversível).", RiskLevel.DESTRUCTIVE,
                 False, _delete, input_schema={"path": "str"},
                 preview=_preview_delete, postcondition_verifier=_verify_delete, idempotent=False),
        ToolSpec("sql_validate", "Valida sintaxe SQL e identifica tabelas (read-only, sem executar).",
                 RiskLevel.READ_ONLY, True, _sql_validate, input_schema={"query": "str"}, idempotent=True),
        ToolSpec("doc_read", "Lê/extrai conteúdo de documento (PDF/DOCX/XLSX/PPTX/CSV/TXT/MD) "
                               "com estrutura (headings, tabelas, páginas). XLSX inclui fórmulas "
                               "via openpyxl. Read-only.",
                 RiskLevel.READ_ONLY, True, _doc_read,
                 input_schema={"path": "str", "max_bytes": "int?"}, idempotent=True),
        ToolSpec("data_query", "SQL analítico SELECT-only sobre CSV/Parquet/JSON do projeto "
                               "(DuckDB; read-only; resultados limitados a 200 linhas).",
                 RiskLevel.READ_ONLY, True, _data_query,
                 input_schema={"query": "str (SELECT ... FROM 'ficheiro.csv' ...)"}, idempotent=True),
        ToolSpec("doc_write", "Escreve um documento Word (.docx) a partir de input "
                              "ESTRUTURADO: `blocks` ([{type: heading|paragraph|bullet, text, "
                              "level}] ou {type: table, header, rows (lista de linhas)}) e/ou "
                              "`content` (texto, parágrafos por linha em branco); "
                              "`title` opcional. Caminho confinado ao projeto, recusa segredos, "
                              "verifica por reabertura. Usa isto em vez de `run`+python para gerar .docx.",
                 RiskLevel.SAFE_WRITE, False, _doc_write,
                 input_schema={"path": "str (.docx)", "title": "str?",
                               "blocks": "list?", "content": "str?"},
                 preview=_preview_doc_write, postcondition_verifier=_verify_doc_write,
                 idempotent=True),
        ToolSpec("sheet_write", "Escreve uma folha de cálculo (.xlsx) a partir de input "
                                "ESTRUTURADO: `rows` (lista de linhas), `header` e `sheet_name` "
                                "opcionais. Células com `= + - @` à cabeça entram como TEXTO, "
                                "nunca fórmula (anti-injecção). Caminho confinado, recusa segredos, "
                                "verifica por reabertura. Usa isto em vez de `run`+python para gerar .xlsx.",
                 RiskLevel.SAFE_WRITE, False, _sheet_write,
                 input_schema={"path": "str (.xlsx)", "sheet_name": "str?",
                               "header": "list?", "rows": "list (lista de listas)"},
                 preview=_preview_sheet_write, postcondition_verifier=_verify_sheet_write,
                 idempotent=True),
    ]
    return {s.name: s for s in specs}


def effective_risk(spec: ToolSpec, args: dict, wd: Path | None = None) -> RiskLevel:
    """Risco efetivo: para `run`, classifica o comando; senão o risco declarado."""
    if spec.name == "run":
        return classify_command(str(args.get("command", "")), wd)
    # sectools: `extra` são flags livres (`clamscan --remove=yes --log=/fora`
    # apagava e escrevia fora do workspace com risco READ_ONLY). O efeito não é
    # classificável estaticamente: confirma, como um intérprete.
    if ("extra" in (spec.input_schema or {}) and args.get("extra")
            and spec.risk_level.rank < RiskLevel.PRIVILEGED.rank):
        return RiskLevel.PRIVILEGED
    return spec.risk_level

"""LUNA M24 — PROACTIVE INTELLIGENCE: watches explícitos que criam uma
OPORTUNIDADE de acção, nunca autoridade para agir.

Cadeia completa, com as fronteiras deliberadamente separadas:

  OBSERVAÇÃO      observador determinístico lê o mundo (ficheiro/serviço/
                  documentos/tasks/relógio) e produz uma assinatura estrutural
  VALIDAÇÃO       a condição é verdadeira AGORA? é nova (dedup)? passou o
                  cooldown? é estável (2ª leitura)? não foi causada por nós?
  CRIAÇÃO         um TEMPLATE de acção validado gera o pedido da task — nunca
                  o conteúdo observado, nunca um comando
  AUTORIZAÇÃO     a authority do watch escolhe a Autonomy; o PolicyEngine
                  EXISTENTE decide cada passo, exactamente como numa task do
                  utilizador
  EXECUÇÃO        JobManager existente (processo desanexado, mesmo runtime)
  VERIFICAÇÃO     agent/validation.py, sem alteração

NÃO É UM DAEMON. Não há thread, não há `while True`, não há segundo scheduler.
`tick()` avalia os watches devidos UMA vez e sai — é invocado por `ai watch
tick`, manualmente ou por um systemd user timer que o operador instala se
quiser (ver docs/LUNA-PROACTIVE-INTELLIGENCE.md). Sem ninguém a chamar tick(),
o subsistema é inerte: watches não observam nada sozinhos.

Invariantes que os testes fixam (tests/test_m24_proactive.py):
  - um watch NUNCA executa uma tool: produz um Task request e mais nada;
  - um watch NUNCA produz Autonomy.AUTONOMOUS, seja qual for a configuração;
  - todos os observadores são DETERMINÍSTICOS — nenhum produz MODEL_INFERENCE,
    logo nenhuma acção proactiva nasce de inferência de modelo;
  - o conteúdo observado nunca entra no request da task (anti prompt-injection:
    um ficheiro hostil pode fazer um watch disparar, nunca ditar o que se faz);
  - nada do que o modelo, a memória, as skills ou o outcome learning digam
    pode elevar a authority de um watch — só `ai watch authority` o faz.

stdlib-only. Persistência: um único JSON atómico, mesmo padrão de
agent/artifacts.py.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Optional

from .knowledge import Scope

# ---------------------------------------------------------------------------
# Vocabulário fechado
# ---------------------------------------------------------------------------
# RESEARCH (M25) é o único tipo acrescentado desde a M24, e só porque a
# alternativa duplicava estado: um SCHEDULE com o mesmo período teria a cadência
# escrita em dois sítios (no watch e no objectivo), que é o mecanismo clássico
# de divergirem. Este observador lê a cadência ao objectivo, que é a fonte
# única, e continua a ser determinístico: compara `next_due` com o relógio.
WATCH_TYPES = ("SCHEDULE", "FILE", "WORLD", "DOCUMENTS", "TASK_FOLLOWUP", "RESEARCH")

# Authority: o que o watch pode PROVOCAR. Mínimo derivado do que a arquitectura
# já distingue — cada modo mapeia para mecanismos EXISTENTES, nenhum é novo.
#   OBSERVE  regista o evento no log. Não cria task. Zero efeito. (OMISSÃO)
#   PREPARE  cria a Task QUEUED e para aí — é uma proposta; corre quando o
#            operador quiser (`ai task run <id>`). Nenhum worker é lançado.
#   CONFIRM  submete como job com Autonomy.CAUTIOUS: qualquer passo com efeito
#            pára em WAITING_CONFIRMATION (sem TTY no worker desanexado) e
#            espera `ai job approve <id>`.
#   AUTO     submete como job com Autonomy.STANDARD: o MESMO nível de um
#            pedido normal do utilizador — read-only encadeia, escrita dentro
#            do workspace corre, e PRIVILEGED/DESTRUCTIVE/EXTERNAL continuam a
#            exigir confirmação pelo PolicyEngine. Nunca AUTONOMOUS.
AUTHORITY = ("OBSERVE", "PREPARE", "CONFIRM", "AUTO")
DEFAULT_AUTHORITY = "OBSERVE"
_AUTHORITY_AUTONOMY = {"PREPARE": "standard", "CONFIRM": "cautious", "AUTO": "standard"}

WATCH_STATES = ("HEALTHY", "DEGRADED", "PAUSED", "FAILED")

# Tipos de evidência (agent/epistemic.py::EVIDENCE_TYPE) que cada observador
# produz. MODEL_INFERENCE não aparece aqui e não pode aparecer: ver
# _assert_deterministic_observers() e o teste que o fixa.
_EVIDENCE_TYPE = {
    "SCHEDULE": "DETERMINISTIC_CHECK", "FILE": "DETERMINISTIC_CHECK",
    "WORLD": "WORLD_OBSERVATION", "DOCUMENTS": "DETERMINISTIC_CHECK",
    "TASK_FOLLOWUP": "DETERMINISTIC_CHECK", "RESEARCH": "DETERMINISTIC_CHECK",
}

_WATCH_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{2,31}$")
_SERVICE_RE = re.compile(r"^[A-Z][A-Z0-9_]{1,23}$")

# Tectos estruturais do observador de ficheiros. Não são knobs: são o que
# impede um watch de se tornar um varredor de disco.
_FILE_MAX_ENTRIES = 2000
_FILE_MAX_DEPTH = 6
# Estabilidade: nº de observações consecutivas com a MESMA assinatura antes de
# um WORLD watch disparar (DETECTED -> VERIFY -> CONFIRM -> TRIGGER). Estado de
# serviço oscila; ficheiro e documento não precisam disto (a leitura já é o
# facto). Fixo, não configurável.
_WORLD_STABILITY_READS = 2


class WatchError(ValueError):
    """Configuração de watch inválida — sempre explícita, nunca corrigida em
    silêncio (um watch mal definido que 'funciona à mesma' é pior do que um
    erro na criação)."""


# ---------------------------------------------------------------------------
# PRIVACIDADE: um sistema de watches é infraestrutura de vigilância se deixar
# alguém apontá-lo a qualquer sítio. Estas são fronteiras duras, verificadas
# na CRIAÇÃO e outra vez em CADA observação (um watch persistido não ganha
# acesso a nada por sobreviver a um restart, nem por o alvo virar symlink).
# ---------------------------------------------------------------------------
_FORBIDDEN_NAMES = {
    ".ssh", ".gnupg", ".aws", ".kube", ".docker", ".password-store", ".pki",
    ".mozilla", ".config/google-chrome", ".config/chromium", ".thunderbird",
    ".local/share/keyrings", ".gnome2/keyrings", ".netrc", ".pgpass",
    ".git-credentials", ".npmrc", ".pypirc", "shadow", "sudoers",
}
_FORBIDDEN_SUFFIXES = {".pem", ".key", ".p12", ".pfx", ".kdbx", ".jks"}
_FORBIDDEN_FILENAMES = {".env", "credentials", "id_rsa", "id_ed25519", "secrets.json"}
_FORBIDDEN_ROOTS = ("/etc", "/root", "/proc", "/sys", "/dev", "/boot", "/var/lib")


def _privacy_violation(p: Path) -> str:
    """Devolve a razão se `p` cai numa fronteira de privacidade, senão ''.
    Avaliado sobre o caminho JÁ resolvido (symlink seguido)."""
    s = str(p)
    for root in _FORBIDDEN_ROOTS:
        if s == root or s.startswith(root + "/"):
            return f"caminho de sistema fora de âmbito: {root}"
    parts = set(p.parts)
    for bad in _FORBIDDEN_NAMES:
        if bad in parts or bad.replace("/", os.sep) in s:
            return f"directório sensível: {bad}"
    if p.name in _FORBIDDEN_FILENAMES:
        return f"ficheiro sensível: {p.name}"
    if p.suffix.lower() in _FORBIDDEN_SUFFIXES:
        return f"ficheiro de credencial: {p.suffix}"
    if p == Path.home():
        return "o home inteiro não é um alvo válido (seria vigilância, não um watch)"
    return ""


# ---------------------------------------------------------------------------
# TEMPLATES DE ACÇÃO — o watch refere um template validado, NUNCA um prompt
# livre e nunca um comando. O request da task é construído a partir de campos
# estruturados que nós controlamos; o CONTEÚDO observado nunca entra aqui.
# É esta fronteira que torna prompt-injection a partir de um ficheiro/documento
# vigiado estruturalmente impossível: o ficheiro decide SE se dispara, nunca O
# QUE se pede.
# ---------------------------------------------------------------------------
ACTION_TEMPLATES = {
    "report": {
        "types": WATCH_TYPES,
        "render": lambda w, obs: "",   # OBSERVE: nunca cria task
        "describe": "regista a observação no log; não cria task",
    },
    "review_changes": {
        "types": ("FILE",),
        "render": lambda w, obs: (
            f"Revê as alterações recentes em {w.target!r} dentro deste projecto: "
            f"identifica o que mudou, avalia se está correcto e resume os riscos. "
            f"Não alteres nada sem o justificares."),
        "describe": "revisão das alterações do alvo vigiado",
    },
    "investigate_service": {
        "types": ("WORLD",),
        "render": lambda w, obs: (
            f"O serviço {w.target} está reportado como {obs.detail_value!r} pelo "
            f"diagnóstico local. Investiga a causa com as ferramentas locais e "
            f"propõe a recuperação. Não executes recuperação privilegiada sem "
            f"confirmação."),
        "describe": "investigação de um serviço em estado anómalo",
    },
    "summarise_new_documents": {
        "types": ("DOCUMENTS",),
        "render": lambda w, obs: (
            f"Foram indexados {obs.detail_value} documento(s) novo(s) neste "
            f"projecto desde a última verificação. Resume o que trazem de novo "
            f"e indica o que é relevante para o trabalho em curso."),
        "describe": "resumo dos documentos novos do projecto",
    },
    "scheduled_review": {
        "types": ("SCHEDULE",),
        "render": lambda w, obs: (
            f"Revisão periódica agendada deste projecto: verifica o estado do "
            f"trabalho em curso, o que ficou por fechar e o que merece atenção."),
        "describe": "revisão periódica do projecto",
    },
    "refresh_research": {
        "types": ("RESEARCH",),
        # O pedido vem de agent/research.py::research_request(), construído a
        # partir da PERGUNTA que o operador escreveu no objectivo. Nenhuma
        # fonte observada participa na sua formulação.
        "render": lambda w, obs: obs.detail_value,
        "describe": "revalidação de um objectivo de investigação contínua",
    },
    "followup": {
        "types": ("TASK_FOLLOWUP",),
        "render": lambda w, obs: (
            f"A task {obs.detail_value} terminou e registou trabalho de "
            f"seguimento. Lê o que ficou registado nessa task e executa o "
            f"seguimento indicado."),
        "describe": "seguimento de uma task concluída",
    },
}


# ---------------------------------------------------------------------------
# Modelo
# ---------------------------------------------------------------------------
@dataclass
class Watch:
    watch_id: str
    type: str
    action: str
    project: str
    root: str                          # raiz de confinamento (workspace do projecto)
    scope: str = Scope.PROJECT
    target: str = ""                   # semântica por tipo; "" quando o tipo não usa
    condition: str = ""                # WORLD: OK|WARN|FAIL|CHANGED
    authority: str = DEFAULT_AUTHORITY
    enabled: bool = True
    state: str = "HEALTHY"
    interval_s: float = 3600.0         # SCHEDULE: período; outros: intervalo mínimo entre leituras
    cooldown_s: float = 3600.0
    max_triggers: int = 0              # 0 = sem tecto próprio (os globais continuam a valer)
    # §22: spec `--budget` declarada pelo humano no `watch add`; cada task
    # disparada nasce com um TaskBudget assinado a partir dela. "" = sem budget.
    budget: str = ""
    # observação
    last_checked: float = 0.0
    last_triggered: float = 0.0
    last_signature: str = ""
    pending_signature: str = ""        # estabilidade: assinatura à espera de confirmação
    pending_reads: int = 0
    seen: list[str] = field(default_factory=list)          # anel de dedup (assinaturas)
    # contabilidade
    trigger_count: int = 0
    task_ids: list[str] = field(default_factory=list)
    useful_count: int = 0
    unnecessary_count: int = 0
    suppressed_count: int = 0
    self_suppressed_count: int = 0
    consecutive_errors: int = 0
    last_error: str = ""
    # supressão de auto-disparo: caminhos escritos pelas PRÓPRIAS tasks deste
    # watch (agent/contracts.py::Task.artifacts). Uma mudança explicada só por
    # estes caminhos é a nossa própria mudança, não um evento externo.
    self_written: list[str] = field(default_factory=list)
    # proveniência
    created_at: float = field(default_factory=time.time)
    created_by: str = "user"
    note: str = ""

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Watch":
        known = set(cls.__dataclass_fields__)
        return cls(**{k: v for k, v in (d or {}).items() if k in known})

    @property
    def active(self) -> bool:
        return self.enabled and self.state in ("HEALTHY", "DEGRADED")

    def autonomy_for_task(self) -> str:
        """A authority escolhe a Autonomy. AUTONOMOUS nunca é alcançável a
        partir daqui — um watch não pode conceder autoridade total, e este
        default é o que o teste de invariante verifica."""
        return _AUTHORITY_AUTONOMY.get(self.authority, "cautious")


@dataclass
class Observation:
    """O que o observador viu. `signature` é estrutural (metadados), nunca
    conteúdo — ver _sig()."""
    changed: bool
    signature: str
    evidence_type: str
    detail: str = ""              # legível, para o log e para `watch show`
    detail_value: Any = ""        # valor estruturado passado ao template
    error: str = ""

    def to_dict(self) -> dict:
        d = asdict(self)
        d["detail_value"] = str(self.detail_value)[:200]
        return d


@dataclass
class Evaluation:
    """Resultado de avaliar UM watch. `fired` significa 'a condição é
    verdadeira, é nova, é estável e está autorizada a criar trabalho' — não
    significa que algo foi executado."""
    watch_id: str
    observed: Observation
    fired: bool = False
    suppressed: str = ""          # razão, quando observou mas não disparou
    trigger_id: str = ""
    task_id: str = ""
    authority: str = ""
    action: str = ""
    request: str = ""
    autonomy: str = ""

    def to_dict(self) -> dict:
        d = asdict(self)
        d["observed"] = self.observed.to_dict()
        return d


def _sig(*parts: Any) -> str:
    """Assinatura determinística de metadados ESTRUTURAIS. Nunca recebe
    conteúdo de ficheiro/documento — só nomes, tamanhos, mtimes, estados e
    contagens. Um segredo dentro de um ficheiro vigiado nunca chega aqui, logo
    nunca fica persistido no estado do watch."""
    payload = json.dumps([str(p) for p in parts], sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(payload.encode()).hexdigest()[:24]


# ---------------------------------------------------------------------------
# Persistência — um JSON atómico. Escrita com tmp+os.replace, igual a
# agent/artifacts.py::ArtifactStore._save(). Sem segunda base de dados.
# ---------------------------------------------------------------------------
class WatchStore:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def _load_raw(self) -> dict:
        if not self.path.is_file():
            return {"watches": {}, "paused_all": False, "day": "", "day_tasks": 0}
        try:
            d = json.loads(self.path.read_text())
        except (ValueError, OSError):
            # ficheiro corrupto: NUNCA silenciosamente "sem watches a correr
            # livremente" — devolve vazio e o tick não dispara nada. Degradar
            # para inerte é o lado seguro.
            return {"watches": {}, "paused_all": True, "day": "", "day_tasks": 0,
                    "corrupt": True}
        d.setdefault("watches", {})
        d.setdefault("paused_all", False)
        d.setdefault("day", "")
        d.setdefault("day_tasks", 0)
        return d

    def _save_raw(self, data: dict) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False, sort_keys=True))
        os.replace(tmp, self.path)

    # -- watches ---------------------------------------------------------
    def list(self) -> list[Watch]:
        raw = self._load_raw()
        return [Watch.from_dict(w) for w in sorted(raw["watches"].values(),
                                                   key=lambda x: x.get("created_at", 0))]

    def get(self, watch_id: str) -> Optional[Watch]:
        raw = self._load_raw()
        d = raw["watches"].get(watch_id)
        return Watch.from_dict(d) if d else None

    def put(self, watch: Watch) -> Watch:
        raw = self._load_raw()
        raw["watches"][watch.watch_id] = watch.to_dict()
        self._save_raw(raw)
        return watch

    def remove(self, watch_id: str) -> bool:
        raw = self._load_raw()
        if watch_id not in raw["watches"]:
            return False
        del raw["watches"][watch_id]
        self._save_raw(raw)
        return True

    # -- pausa global e orçamento diário ---------------------------------
    def paused_all(self) -> bool:
        return bool(self._load_raw().get("paused_all"))

    def set_paused_all(self, value: bool) -> None:
        raw = self._load_raw()
        raw["paused_all"] = bool(value)
        self._save_raw(raw)

    def day_budget(self, *, now: float) -> tuple[str, int]:
        raw = self._load_raw()
        today = time.strftime("%Y-%m-%d", time.localtime(now))
        if raw.get("day") != today:
            return today, 0
        return today, int(raw.get("day_tasks", 0))

    def bump_day_budget(self, *, now: float, n: int = 1) -> int:
        raw = self._load_raw()
        today = time.strftime("%Y-%m-%d", time.localtime(now))
        if raw.get("day") != today:
            raw["day"], raw["day_tasks"] = today, 0
        raw["day_tasks"] = int(raw.get("day_tasks", 0)) + n
        self._save_raw(raw)
        return raw["day_tasks"]


def store_for(config) -> WatchStore:
    return WatchStore(Path(config.watch_store_path))


# ---------------------------------------------------------------------------
# Validação de configuração — toda na criação, e o confinamento de caminho
# outra vez em cada observação.
# ---------------------------------------------------------------------------
def _resolve_within(root: Path, raw: str) -> Path:
    """Resolve `raw` DENTRO de `root`. Rejeita traversal, absolutos fora da
    raiz e symlinks que saltem a fronteira (resolve() segue links antes de
    comparar). Mesma disciplina de agent/tools.py::ToolContext.resolve()."""
    base = root.resolve()
    p = (base / raw).resolve() if not os.path.isabs(raw) else Path(raw).resolve()
    if p != base and base not in p.parents:
        raise WatchError(f"alvo fora da raiz do projecto ({base}): {raw!r}")
    return p


def validate_watch(w: Watch) -> Watch:
    if not _WATCH_ID_RE.match(w.watch_id or ""):
        raise WatchError(f"watch_id inválido (3-32 chars [a-z0-9_-]): {w.watch_id!r}")
    if w.type not in WATCH_TYPES:
        raise WatchError(f"tipo desconhecido: {w.type!r} (válidos: {', '.join(WATCH_TYPES)})")
    if w.authority not in AUTHORITY:
        raise WatchError(f"authority desconhecida: {w.authority!r} (válidas: {', '.join(AUTHORITY)})")
    if w.scope not in Scope.ALL:
        raise WatchError(f"scope desconhecido: {w.scope!r} (válidos: {', '.join(Scope.ALL)})")
    if w.action not in ACTION_TEMPLATES:
        raise WatchError(f"template de acção desconhecido: {w.action!r} "
                         f"(válidos: {', '.join(sorted(ACTION_TEMPLATES))})")
    if w.type not in ACTION_TEMPLATES[w.action]["types"]:
        raise WatchError(f"acção {w.action!r} não se aplica ao tipo {w.type!r}")
    # OBSERVE aceita QUALQUER acção: é o estado de estágio de um watch novo, que
    # regista eventos sem criar trabalho até o operador o elevar. Bloquear aqui
    # tornaria o default seguro inútil — obrigaria a nascer já com autoridade.
    # O inverso não é simétrico: 'report' não tem pedido para renderizar, logo
    # não pode ser elevado sem ficar a criar tasks vazias.
    if w.authority != "OBSERVE" and w.action == "report":
        raise WatchError("a acção 'report' não cria task — use authority OBSERVE")
    if not w.project:
        raise WatchError("um watch tem sempre projecto explícito (scope nunca implícito)")
    root = Path(w.root or "").expanduser()
    if not w.root or not root.is_absolute():
        raise WatchError("root do watch tem de ser um caminho absoluto (raiz de confinamento)")
    if w.interval_s < 1 or w.interval_s > 86400 * 31:
        raise WatchError("interval_s fora de limites (1s .. 31d)")
    if w.cooldown_s < 0 or w.cooldown_s > 86400 * 31:
        raise WatchError("cooldown_s fora de limites (0 .. 31d)")
    if w.max_triggers < 0:
        raise WatchError("max_triggers não pode ser negativo")
    if w.budget:
        from .budget import BudgetError, parse_budget_spec
        try:
            parse_budget_spec(w.budget)
        except BudgetError as e:
            raise WatchError(f"budget inválido: {e}") from e

    if w.type == "FILE":
        if w.scope == Scope.GLOBAL:
            # decisão de privacidade: vigiar ficheiros com âmbito global seria
            # monitorização transversal ao utilizador. Um watch de ficheiro é
            # sempre de um projecto.
            raise WatchError("FILE watch não aceita scope GLOBAL (seria vigilância "
                             "transversal) — use PROJECT ou PRIVATE")
        if not w.target:
            raise WatchError("FILE watch exige um alvo (ficheiro ou directório)")
        # Defesa em profundidade: não existe nenhum caminho onde o alvo chegue
        # a um shell (este módulo não importa subprocess e a task recebe um
        # template, não um comando). Ainda assim, um alvo com metacaracteres
        # nunca é o que o operador queria — recusar é mais honesto do que
        # aceitar e tratá-lo como nome de ficheiro esquisito.
        if any(c in w.target for c in ";|&$`\n\r\t><*?") or any(ord(c) < 32 for c in w.target):
            raise WatchError("alvo com metacaracteres de shell ou bytes de controlo")
        p = _resolve_within(root, w.target)
        bad = _privacy_violation(p)
        if bad:
            raise WatchError(f"alvo recusado por privacidade — {bad}")
    elif w.type == "WORLD":
        if not _SERVICE_RE.match(w.target or ""):
            raise WatchError("WORLD watch exige um id de serviço do diagnóstico "
                             "(ex.: QDRANT, LLM, EMBED) em maiúsculas")
        if w.condition not in ("OK", "WARN", "FAIL", "CHANGED"):
            raise WatchError("WORLD watch exige condition OK|WARN|FAIL|CHANGED")
    elif w.type == "RESEARCH":
        # O alvo é um research_id, validado com a MESMA gramática de ids do
        # resto do sistema. A cadência não é declarada aqui de propósito: vive
        # no objectivo, que é a fonte única (ver comentário em WATCH_TYPES).
        from .research import _RESEARCH_ID_RE
        if not _RESEARCH_ID_RE.match(w.target or ""):
            raise WatchError("RESEARCH watch exige o id de um objectivo de investigação "
                             "(3-32 chars [a-z0-9_-])")
        if w.scope == Scope.GLOBAL:
            raise WatchError("RESEARCH watch não aceita scope GLOBAL — conhecimento de "
                             "investigação não se generaliza por efeito lateral")
    elif w.type in ("SCHEDULE", "DOCUMENTS", "TASK_FOLLOWUP"):
        if w.target:
            raise WatchError(f"{w.type} watch não usa alvo (o âmbito é o projecto)")
    return w


# ---------------------------------------------------------------------------
# OBSERVADORES — todos determinísticos. Nenhum chama um LLM. Nenhum lê
# conteúdo para decidir (o FILE lê metadados; o DOCUMENTS lê o índice de
# estado; o TASK_FOLLOWUP lê o store de tasks).
# ---------------------------------------------------------------------------
def _observe_schedule(w: Watch, config, *, now: float) -> Observation:
    due = (now - w.last_triggered) >= w.interval_s if w.last_triggered else True
    # bucket determinístico: duas leituras dentro do mesmo período produzem a
    # MESMA assinatura, logo o dedup trata a repetição sem cooldown.
    bucket = int(now // max(1.0, w.interval_s))
    return Observation(changed=due, signature=_sig("SCHEDULE", w.watch_id, bucket),
                       evidence_type=_EVIDENCE_TYPE["SCHEDULE"],
                       detail=f"período {int(w.interval_s)}s, bucket {bucket}",
                       detail_value=bucket)


def _file_entries(p: Path) -> tuple[list[tuple[str, int, int]], bool]:
    """(caminho_relativo, mtime_ns, size) por ficheiro, ordenado. Segundo
    elemento: True se o tecto de entradas foi atingido (watch fica DEGRADED —
    nunca finge ter visto tudo)."""
    out: list[tuple[str, int, int]] = []
    if p.is_file():
        st = p.stat()
        return [(p.name, st.st_mtime_ns, st.st_size)], False
    if not p.is_dir():
        return [], False
    base = p.resolve()
    truncated = False
    for root, dirs, files in os.walk(p, followlinks=False):
        rp = Path(root).resolve()
        depth = len(rp.relative_to(base).parts) if rp != base else 0
        if depth >= _FILE_MAX_DEPTH:
            dirs[:] = []
        dirs[:] = [d for d in sorted(dirs) if not d.startswith(".")]
        for f in sorted(files):
            fp = Path(root) / f
            try:
                st = fp.stat()
            except OSError:
                continue
            out.append((str(fp.resolve().relative_to(base)), st.st_mtime_ns, st.st_size))
            if len(out) >= _FILE_MAX_ENTRIES:
                return out, True
    return out, truncated


def _observe_file(w: Watch, config, *, now: float) -> Observation:
    root = Path(w.root).expanduser()
    try:
        p = _resolve_within(root, w.target)
    except WatchError as e:
        return Observation(False, "", _EVIDENCE_TYPE["FILE"], error=str(e))
    # a fronteira de privacidade é reavaliada AGORA: o alvo pode ter passado a
    # symlink para fora desde a criação do watch.
    bad = _privacy_violation(p)
    if bad:
        return Observation(False, "", _EVIDENCE_TYPE["FILE"],
                           error=f"alvo recusado por privacidade — {bad}")
    if not p.exists():
        return Observation(False, _sig("FILE", w.target, "ABSENT"),
                           _EVIDENCE_TYPE["FILE"], detail="alvo não existe",
                           detail_value="ABSENT")
    entries, truncated = _file_entries(p)
    sig = _sig("FILE", w.target, entries)
    changed = bool(w.last_signature) and sig != w.last_signature
    return Observation(changed=changed, signature=sig, evidence_type=_EVIDENCE_TYPE["FILE"],
                       detail=(f"{len(entries)} ficheiro(s)" + (" (truncado)" if truncated else "")),
                       detail_value=len(entries),
                       error="tecto de entradas atingido" if truncated else "")


def _observe_world(w: Watch, config, *, now: float) -> Observation:
    from . import world
    try:
        snap = world.snapshot(config)
        if snap.is_stale(now=now):
            # STALE EVENT: nunca decidir a partir de uma observação velha —
            # re-observa antes de avaliar (M11 já expõe force_refresh).
            snap = world.snapshot(config, force_refresh=True)
    except Exception as e:  # noqa: BLE001 - falha de observação nunca é falha de task
        return Observation(False, "", _EVIDENCE_TYPE["WORLD"], error=f"{type(e).__name__}: {e}")
    svc = snap.services.get(w.target)
    if svc is None:
        return Observation(False, "", _EVIDENCE_TYPE["WORLD"],
                           error=f"serviço {w.target!r} não existe no diagnóstico")
    sig = _sig("WORLD", w.target, svc.state)
    if w.condition == "CHANGED":
        changed = bool(w.last_signature) and sig != w.last_signature
    else:
        changed = svc.state == w.condition
    return Observation(changed=changed, signature=sig, evidence_type=_EVIDENCE_TYPE["WORLD"],
                       detail=f"{w.target}={svc.state} ({svc.source})", detail_value=svc.state)


def _observe_documents(w: Watch, config, *, now: float) -> Observation:
    """Research watch LOCAL: a fonte monitorizada é o índice documental do
    projecto (`ai documents`), não a web. Deliberado — M24 não introduz
    superfície de rede nova (ver docs, LIMITATIONS)."""
    try:
        from .documents import build_document_store
        st = build_document_store(config)
        if st is None:
            return Observation(False, "", _EVIDENCE_TYPE["DOCUMENTS"],
                               error="ingestão documental desactivada (AI_DOCUMENTS=0)")
        docs = [d for d in st.list(w.project) if d.get("state") == "READY"]
    except Exception as e:  # noqa: BLE001
        return Observation(False, "", _EVIDENCE_TYPE["DOCUMENTS"], error=f"{type(e).__name__}: {e}")
    # só ids, nunca títulos nem texto: o conteúdo do documento não entra no
    # estado persistido do watch (nem na assinatura).
    ids = sorted(str(d.get("document_id", "")) for d in docs)
    sig = _sig("DOCUMENTS", w.project, ids)
    changed = bool(w.last_signature) and sig != w.last_signature
    return Observation(changed=changed, signature=sig, evidence_type=_EVIDENCE_TYPE["DOCUMENTS"],
                       detail=f"{len(ids)} documento(s) READY", detail_value=len(ids))


def _observe_followup(w: Watch, config, *, now: float) -> Observation:
    """Uma task COMPLETED do projecto que registou seguimento explícito em
    `context['followup']`. Determinístico: lê o store de tasks, não a memória
    nem inferência. Memória != instrução (ver docs)."""
    try:
        from .taskmanager import TaskManager
        tm = TaskManager(config)
        cands = []
        for t in tm.list(project=w.project, status="COMPLETED"):
            fu = (t.context or {}).get("followup") if isinstance(t.context, dict) else None
            if not fu:
                continue
            # a própria task proactiva deste watch nunca se realimenta
            prov = (t.context or {}).get("proactive") or {}
            if prov.get("watch_id") == w.watch_id:
                continue
            if (t.finished_at or 0) <= w.last_triggered:
                continue
            cands.append(t)
    except Exception as e:  # noqa: BLE001
        return Observation(False, "", _EVIDENCE_TYPE["TASK_FOLLOWUP"], error=f"{type(e).__name__}: {e}")
    if not cands:
        return Observation(False, _sig("FOLLOWUP", w.project, "NONE"),
                           _EVIDENCE_TYPE["TASK_FOLLOWUP"], detail="sem seguimentos pendentes")
    cands.sort(key=lambda t: t.finished_at or 0)
    t = cands[-1]
    return Observation(changed=True, signature=_sig("FOLLOWUP", w.project, t.id),
                       evidence_type=_EVIDENCE_TYPE["TASK_FOLLOWUP"],
                       detail=f"task {t.id} registou seguimento", detail_value=t.id)


def _observe_research(w: Watch, config, *, now: float) -> Observation:
    """M25: o objectivo de investigação `w.target` já está a pedir revalidação?

    Determinístico e barato: compara `next_due` (derivado da cadência que o
    operador declarou no objectivo) com o relógio. Não recolhe nada, não vai à
    rede, não toca em fontes — isso é trabalho da TASK que este watch propõe,
    sujeita à autoridade normal.

    `detail_value` leva o pedido já renderizado por research_request(), a
    partir da PERGUNTA do objectivo. Conteúdo de fonte nenhuma participa."""
    try:
        from . import research
        obj = research.store_for(config).get(w.target)
    except Exception as e:  # noqa: BLE001
        return Observation(False, "", _EVIDENCE_TYPE["RESEARCH"], error=f"{type(e).__name__}: {e}")
    if obj is None:
        return Observation(False, "", _EVIDENCE_TYPE["RESEARCH"],
                           error=f"objectivo de investigação desconhecido: {w.target!r}")
    if obj.project != w.project:
        return Observation(False, "", _EVIDENCE_TYPE["RESEARCH"],
                           error=f"objectivo {w.target!r} é do projecto {obj.project!r}, "
                                 f"não de {w.project!r} — isolamento de scope")
    if not research.is_due(obj, now=now):
        return Observation(False, _sig("RESEARCH", w.target, obj.cycles, "NOT_DUE"),
                           _EVIDENCE_TYPE["RESEARCH"],
                           detail=f"{w.target}: próxima revalidação em "
                                  f"{max(0, int(research.due_at(obj, now=now) - now))}s "
                                  f"(cadência {obj.cadence})")
    return Observation(changed=True,
                       signature=_sig("RESEARCH", w.target, obj.cycles, int(obj.next_due)),
                       evidence_type=_EVIDENCE_TYPE["RESEARCH"],
                       detail=f"{w.target}: revalidação devida (cadência {obj.cadence}, "
                              f"ciclo {obj.cycles + 1})",
                       detail_value=research.research_request(obj))


_OBSERVERS = {
    "SCHEDULE": _observe_schedule, "FILE": _observe_file, "WORLD": _observe_world,
    "DOCUMENTS": _observe_documents, "TASK_FOLLOWUP": _observe_followup,
    "RESEARCH": _observe_research,
}


def observe(w: Watch, config, *, now: Optional[float] = None) -> Observation:
    now = time.time() if now is None else now
    return _OBSERVERS[w.type](w, config, now=now)


def _assert_deterministic_observers() -> None:
    """Invariante de arranque: todo o tipo de watch tem observador e nenhum
    declara MODEL_INFERENCE. Se alguém acrescentar um tipo baseado em
    inferência de modelo, isto falha aqui e não em produção."""
    assert set(_OBSERVERS) == set(WATCH_TYPES) == set(_EVIDENCE_TYPE)
    assert "MODEL_INFERENCE" not in set(_EVIDENCE_TYPE.values())


_assert_deterministic_observers()


# ---------------------------------------------------------------------------
# VALIDAÇÃO DO GATILHO — separada da observação de propósito. Observar é ver;
# validar é decidir se o que se viu justifica criar trabalho.
# ---------------------------------------------------------------------------
def _inflight_task(w: Watch, config) -> str:
    """SELF-TRIGGER, barreira 1 (a que fecha o ciclo): enquanto a task
    proactiva anterior deste watch não for terminal, o watch não cria outra.

    É isto que torna `watch -> task -> task altera o alvo -> watch dispara`
    estruturalmente impossível: o segundo disparo não tem por onde acontecer,
    independentemente de quantos ticks corram ou de quão depressa o alvo muda.
    Nada a ver com cooldown (que é temporal) nem com dedup (que é de estado).

    A barreira 2 é a adopção de baseline em note_task_writes(), que evita o
    disparo imediatamente DEPOIS de a task terminar."""
    if not w.task_ids:
        return ""
    try:
        from .taskmanager import TaskManager
        tm = TaskManager(config)
    except Exception:  # noqa: BLE001
        return ""
    for tid in reversed(w.task_ids[-5:]):
        t = tm.get(tid)
        if t is not None and not t.status.terminal:
            return tid
    return ""


def evaluate(w: Watch, config, *, now: Optional[float] = None,
             store: Optional[WatchStore] = None) -> Evaluation:
    """Observa + valida. NÃO cria task e NÃO executa nada — é o que `watch
    test` corre, e é por isso que o modo de teste é seguro por construção."""
    now = time.time() if now is None else now
    obs = observe(w, config, now=now)
    ev = Evaluation(watch_id=w.watch_id, observed=obs, authority=w.authority, action=w.action)

    if obs.error and not obs.signature:
        ev.suppressed = f"erro de observação: {obs.error}"
        return ev
    if not w.enabled:
        ev.suppressed = "watch desactivado"
        return ev
    if w.state == "PAUSED":
        ev.suppressed = "watch em pausa"
        return ev
    if w.state == "FAILED":
        ev.suppressed = "watch em estado FAILED (corrigir e `ai watch resume`)"
        return ev
    if store is not None and store.paused_all():
        ev.suppressed = "proactividade globalmente em pausa"
        return ev
    if not getattr(config, "proactive_enabled", True):
        ev.suppressed = "proactividade desligada (AI_PROACTIVE=0)"
        return ev
    if not obs.changed:
        ev.suppressed = "condição não satisfeita"
        return ev

    inflight = _inflight_task(w, config)
    if inflight:
        ev.suppressed = (f"auto-disparo suprimido: a task proactiva {inflight} deste "
                         f"watch ainda está em curso")
        return ev
    if obs.signature and obs.signature in set(w.seen):
        ev.suppressed = "evento duplicado (assinatura já observada)"
        return ev
    if w.last_triggered and (now - w.last_triggered) < w.cooldown_s:
        resta = int(w.cooldown_s - (now - w.last_triggered))
        ev.suppressed = f"em cooldown ({resta}s restantes)"
        return ev
    if w.max_triggers and w.trigger_count >= w.max_triggers:
        ev.suppressed = f"tecto de disparos atingido ({w.trigger_count}/{w.max_triggers})"
        return ev
    # ESTABILIDADE: estado de serviço só dispara depois de confirmado numa
    # segunda leitura. Um FAIL transitório que desaparece nunca cria trabalho.
    if w.type == "WORLD" and _WORLD_STABILITY_READS > 1:
        if w.pending_signature != obs.signature or w.pending_reads + 1 < _WORLD_STABILITY_READS:
            ev.suppressed = (f"condição detectada, à espera de confirmação "
                             f"({w.pending_reads + 1}/{_WORLD_STABILITY_READS} leituras)")
            return ev

    ev.fired = True
    ev.trigger_id = _sig("TRIGGER", w.watch_id, obs.signature, int(now))
    if w.authority != "OBSERVE":
        ev.request = ACTION_TEMPLATES[w.action]["render"](w, obs)
        ev.autonomy = w.autonomy_for_task()
    return ev


# ---------------------------------------------------------------------------
# CRIAÇÃO DE TASK — a única saída do subsistema. Nenhuma tool é invocada aqui.
# ---------------------------------------------------------------------------
def _proactive_context(w: Watch, ev: Evaluation, *, now: float) -> dict:
    """Proveniência estruturada e mínima. NUNCA conteúdo observado."""
    return {
        "origin": "PROACTIVE",
        "watch_id": w.watch_id,
        "watch_type": w.type,
        "trigger_id": ev.trigger_id,
        "observed_at": round(now, 3),
        "evidence_type": ev.observed.evidence_type,
        "authority": w.authority,
        "action": w.action,
        "signature": ev.observed.signature,
        "detail": ev.observed.detail[:200],
    }


def _seed_task_state(task, w: Watch, ev: Evaluation) -> None:
    """Dá ao Executive e ao registo epistémico a origem do trabalho ANTES de a
    task correr, usando as funções que já existem — sem tocar no runtime.

    A evidência entra com o tipo do observador (DETERMINISTIC_CHECK /
    WORLD_OBSERVATION), nunca MODEL_INFERENCE: é isto que permite a
    agent/epistemic.py avaliar honestamente um claim baseado neste gatilho."""
    from . import epistemic
    from .executive import state as exec_state
    e = epistemic.register_evidence(
        task, type=ev.observed.evidence_type,
        source=f"watch:{w.watch_id}", reference=ev.observed.signature,
        source_quality="DIRECT_OBSERVATION",
        provenance={"watch_type": w.type, "action": w.action,
                    "detail": ev.observed.detail[:200]})
    epistemic.register_claim(
        task, subject=f"condição do watch {w.watch_id}",
        value="satisfeita", evidence_ids=[e["id"]])
    st = exec_state(task)
    st["open_questions"] = list(st.get("open_questions") or []) + [
        f"origem PROACTIVA (watch {w.watch_id}, {w.type}): a condição observada "
        f"justifica este trabalho? — authority {w.authority}",
    ]


def _attach_budget(task, w: Watch, config, *, now: float) -> None:
    """§22: o budget de uma task proactiva vem da spec que o HUMANO declarou no
    `watch add`, assinada aqui e ligada a ESTA task (a mesma via de `--budget`,
    origem human_cli). Só pára trabalho, nunca autoriza. A missão activa não
    precisa de nada aqui: o runtime carrega-a para qualquer task."""
    if w.budget:
        from .budget import build_from_cli
        task.context["budget"] = build_from_cli(w.budget, task_id=task.id, config=config,
                                                now=now).to_dict()


def fire(w: Watch, ev: Evaluation, config, *, now: Optional[float] = None,
         store: Optional[WatchStore] = None) -> Evaluation:
    """Materializa o gatilho: cria a Task (PREPARE) ou submete o Job
    (CONFIRM/AUTO). OBSERVE nunca chega aqui com task.

    O que NÃO acontece aqui, de propósito: nenhuma tool é escolhida, nenhum
    plano é feito, nenhuma decisão de policy é tomada. Isso é tudo do
    AgentRuntime, igual a uma task do utilizador."""
    now = time.time() if now is None else now
    if not ev.fired:
        return ev
    if w.authority == "OBSERVE":
        return ev
    if w.budget:
        # o store não revalida ao carregar: spec estragada depois do `add` falha
        # ANTES de criar a task (nunca uma task órfã sem budget) e desliga o watch.
        from .budget import BudgetError, parse_budget_spec
        try:
            parse_budget_spec(w.budget)
        except BudgetError as e:
            w.state, w.last_error = "FAILED", f"budget inválido: {e}"[:300]
            ev.suppressed = w.last_error
            return ev
    from .contracts import Autonomy, RequestTooLarge, check_request_size
    from .jobs import JobManager
    from .taskmanager import TaskManager

    try:                                             # o pedido inclui texto observado
        check_request_size(ev.request)
    except RequestTooLarge as e:
        w.last_error = ev.suppressed = f"pedido recusado: {e}"[:300]
        return ev

    ctx = _proactive_context(w, ev, now=now)
    if w.authority == "PREPARE":
        tm = TaskManager(config)
        task = tm.create(ev.request, working_directory=w.root, project=w.project,
                         autonomy=Autonomy(ev.autonomy), mode="agent",
                         context={"surface": "ai", "proactive": ctx})
        _seed_task_state(task, w, ev)
        _attach_budget(task, w, config, now=now)
        tm.store.save(task)
        ev.task_id = task.id
        return ev
    jm = JobManager(config)
    task = jm.tm.create(ev.request, working_directory=w.root, project=w.project,
                        autonomy=Autonomy(ev.autonomy), mode="agent",
                        context={"surface": "ai", "job": 1, "forced_cap": "",
                                 "team_mode": 0, "team_force": 0, "proactive": ctx})
    _seed_task_state(task, w, ev)
    _attach_budget(task, w, config, now=now)
    jm.tm.store.save(task)
    jm._spawn_worker(task.id)
    ev.task_id = task.id
    return ev


# ---------------------------------------------------------------------------
# TICK — uma passagem. Sem loop, sem thread, sem daemon.
# ---------------------------------------------------------------------------
def _is_due(w: Watch, *, now: float) -> bool:
    """Intervalo mínimo entre LEITURAS (não entre disparos: isso é o cooldown).
    Bound obrigatório do brief: nenhum watch é observado mais depressa do que o
    seu intervalo, mesmo que o tick corra em ciclo apertado."""
    if w.type == "SCHEDULE":
        return True      # a própria condição já é temporal
    return (now - w.last_checked) >= min(w.interval_s, 3600.0)


def _refresh_usefulness(w: Watch, config) -> None:
    """TRIGGERED != USEFUL_TRIGGER. Uma task proactiva que terminou COMPLETED
    com validação favorável conta como disparo ÚTIL; FAILED/CANCELLED conta
    como desnecessário. Determinístico, lido do store de tasks — nunca uma
    opinião do modelo sobre o seu próprio trabalho."""
    if not w.task_ids:
        return
    try:
        from .taskmanager import TaskManager
        tm = TaskManager(config)
    except Exception:  # noqa: BLE001
        return
    useful = unnecessary = 0
    for tid in w.task_ids[-100:]:
        t = tm.get(tid)
        if t is None or not t.status.terminal:
            continue
        if t.status.value == "COMPLETED":
            v = t.validation or {}
            useful += 1 if v.get("ok", True) else 0
            unnecessary += 0 if v.get("ok", True) else 1
        else:
            unnecessary += 1
    w.useful_count, w.unnecessary_count = useful, unnecessary


def tick(config, *, now: Optional[float] = None, dry_run: bool = False,
         only: str = "", store: Optional[WatchStore] = None) -> dict:
    """Avalia os watches devidos UMA vez. Devolve o relatório estruturado.

    `dry_run=True` observa e valida mas nunca cria task nem escreve estado —
    é o modo de `ai watch test`, seguro por construção (não há caminho de
    execução partilhado que se possa 'esquecer' de verificar a flag: a criação
    da task está atrás de um único `if not dry_run`)."""
    now = time.time() if now is None else now
    store = store or store_for(config)
    log = _log(config)
    out: dict[str, Any] = {"checked": 0, "fired": 0, "created": 0, "suppressed": 0,
                           "evaluations": [], "paused_all": store.paused_all(),
                           "dry_run": bool(dry_run), "at": round(now, 3)}
    if not getattr(config, "proactive_enabled", True):
        out["halted"] = "AI_PROACTIVE=0"
        return out
    if store.paused_all() and not dry_run:
        out["halted"] = "proactividade globalmente em pausa"
        return out

    _, day_tasks = store.day_budget(now=now)
    per_tick_cap = int(getattr(config, "proactive_max_tasks_per_tick", 3))
    per_day_cap = int(getattr(config, "proactive_max_tasks_per_day", 20))
    created_now = 0

    for w in store.list():
        if only and w.watch_id != only:
            continue
        if not _is_due(w, now=now) and not dry_run:
            continue
        out["checked"] += 1
        ev = evaluate(w, config, now=now, store=store)
        out["evaluations"].append(ev.to_dict())
        if dry_run:
            if ev.fired:
                out["fired"] += 1
            else:
                out["suppressed"] += 1
            continue

        # -- estado observacional persiste sempre, dispare ou não ----------
        w.last_checked = now
        if ev.observed.error:
            w.consecutive_errors += 1
            w.last_error = ev.observed.error[:300]
            # um watch que falha não desaparece em silêncio: degrada e, ao fim
            # de 5 falhas seguidas, pára de tentar e fica FAILED visível.
            w.state = "DEGRADED" if w.consecutive_errors < 5 else "FAILED"
            log.emit("watch.error", watch_id=w.watch_id, type=w.type,
                     error=w.last_error, consecutive=w.consecutive_errors, state=w.state)
        elif ev.observed.signature:
            w.consecutive_errors, w.last_error = 0, ""
            if w.state == "DEGRADED":
                w.state = "HEALTHY"

        if w.type == "WORLD" and ev.observed.signature:
            if w.pending_signature == ev.observed.signature:
                w.pending_reads += 1
            else:
                w.pending_signature, w.pending_reads = ev.observed.signature, 1

        if not ev.fired:
            if ev.suppressed and ev.observed.changed:
                w.suppressed_count += 1
                if "auto-disparo" in ev.suppressed:
                    w.self_suppressed_count += 1
                log.emit("watch.suppressed", watch_id=w.watch_id, type=w.type,
                         reason=ev.suppressed, signature=ev.observed.signature)
            if ev.observed.signature and not w.last_signature:
                w.last_signature = ev.observed.signature   # baseline inicial
            _refresh_usefulness(w, config)
            store.put(w)
            out["suppressed"] += 1
            continue

        # -- disparo válido ------------------------------------------------
        if created_now >= per_tick_cap or (day_tasks + created_now) >= per_day_cap:
            reason = ("tecto de tasks proactivas por tick" if created_now >= per_tick_cap
                      else "tecto diário de tasks proactivas")
            log.emit("watch.rate_limited", watch_id=w.watch_id, reason=reason,
                     per_tick=per_tick_cap, per_day=per_day_cap, day_tasks=day_tasks)
            w.last_signature = w.last_signature or ev.observed.signature
            store.put(w)
            out["suppressed"] += 1
            out.setdefault("rate_limited", []).append(w.watch_id)
            continue

        out["fired"] += 1
        ev = fire(w, ev, config, now=now, store=store)
        w.last_triggered = now
        w.trigger_count += 1
        w.last_signature = ev.observed.signature
        w.pending_signature, w.pending_reads = "", 0
        w.seen = (w.seen + [ev.observed.signature])[-50:]
        if ev.task_id:
            w.task_ids = (w.task_ids + [ev.task_id])[-100:]
            created_now += 1
            out["created"] += 1
        _refresh_usefulness(w, config)
        store.put(w)
        log.emit("watch.fired", watch_id=w.watch_id, type=w.type, action=w.action,
                 authority=w.authority, trigger_id=ev.trigger_id,
                 signature=ev.observed.signature, task_id=ev.task_id,
                 autonomy=ev.autonomy, evidence_type=ev.observed.evidence_type,
                 detail=ev.observed.detail[:200])

    if created_now and not dry_run:
        store.bump_day_budget(now=now, n=created_now)
    out["day_tasks"] = day_tasks + created_now
    return out


def _log(config):
    from .logging import EventLog
    return EventLog(config.logs_dir, "watch")


def history(config, *, watch_id: str = "", limit: int = 40) -> list[dict]:
    """"Porque é que isto disparou?" — reconstruído do event log estruturado."""
    from .logging import EventLog
    try:
        rows = EventLog(config.logs_dir, "watch").read()
    except (OSError, ValueError):
        return []
    if watch_id:
        rows = [r for r in rows if r.get("watch_id") == watch_id]
    return rows[-limit:]


# ---------------------------------------------------------------------------
# Registo de escritas próprias — chamado quando uma task proactiva termina,
# para alimentar a supressão de auto-disparo.
# ---------------------------------------------------------------------------
def note_task_writes(config, task) -> None:
    """SELF-TRIGGER, barreira 2: quando uma task proactiva escreveu DENTRO do
    alvo que o seu próprio watch vigia, o watch adopta imediatamente o estado
    resultante como nova baseline.

    Sem isto, o primeiro tick depois de a task terminar veria a escrita da
    própria task como um evento externo. Com isto, o eco da nossa acção já faz
    parte do normal e só mudanças POSTERIORES disparam.

    Limitação real e assumida: uma mudança externa que caia na janela entre a
    escrita da task e esta chamada é absorvida na baseline (perde-se um
    evento). A janela são milissegundos no mesmo processo, e o lado seguro do
    trade-off é este — perder um evento raro custa menos do que um ciclo de
    tasks a alimentar-se a si próprio."""
    ctx = (task.context or {}) if isinstance(task.context, dict) else {}
    prov = ctx.get("proactive") or {}
    wid = prov.get("watch_id")
    if not wid:
        return
    st = store_for(config)
    w = st.get(wid)
    if w is None or w.type != "FILE":
        return
    root = Path(w.root).expanduser().resolve()
    try:
        target = _resolve_within(root, w.target)
    except WatchError:
        return
    wrote_inside: list[str] = []
    for raw in (task.artifacts or []):
        try:
            p = (Path(task.working_directory) / raw).resolve()
            if p == target or target in p.parents:
                wrote_inside.append(p.name)
        except (ValueError, OSError):
            continue
    if not wrote_inside:
        return
    obs = observe(w, config)
    if obs.signature:
        w.last_signature = obs.signature
        w.seen = (w.seen + [obs.signature])[-50:]
    w.self_written = sorted(set(w.self_written + wrote_inside))[-200:]
    w.self_suppressed_count += 1
    st.put(w)
    _log(config).emit("watch.self_change_absorbed", watch_id=w.watch_id,
                      task_id=task.id, files=len(wrote_inside),
                      signature=obs.signature)

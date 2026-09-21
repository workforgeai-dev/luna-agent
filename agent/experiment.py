"""M32 — Avaliação causal controlada.

M30 e M31 decidem com evidência OBSERVACIONAL: dois lados reais, nenhum
atribuído. Isso deixa uma lacuna que nenhuma quantidade de amostra fecha —
um challenger pode parecer melhor porque apanhou tarefas mais fáceis, outro
contexto, outro modelo ou outro momento.

Este módulo responde a UMA pergunta:

    "Temos evidência de que a alteração TEVE o efeito observado, ou só de
     que COEXISTIU com ele?"

E responde com a distinção intacta:

    OBSERVATIONAL      dois lados reais, nenhum atribuído
    QUASI_CONTROLLED   atribuição por bloco/estrato, sem aleatorização
    CONTROLLED         atribuição determinística decidida ANTES da execução

Nunca se promove OBSERVATIONAL a CONTROLLED por aumento de amostra, por
intervalo mais estreito ou por confiança maior. A natureza da evidência é
uma propriedade do DESENHO, não da contagem.

Não é framework científica, não é RL, não é inferência causal pesada.
Stdlib + o que M20/M29/M30/M31 já fazem. Zero LLM, zero rede, zero processos.
"""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Optional
import time

from .outcome_learning import gate_state, wilson_interval
from .decision_policy import _COST_METRICS as _METRICS
from .decision_policy import DIMENSION as _POLICY_DIMENSION
from .decision_policy import _DOMAIN as _POLICY_DOMAIN
from .decision_policy import exploration_allowed

# ---------------------------------------------------------------------------
# TAXONOMIAS
# ---------------------------------------------------------------------------
# A MESMA escala de M31 (`evolution.EVIDENCE_MODE`), importada e não
# redefinida: duas escalas de força de evidência seriam duas respostas à
# mesma pergunta.
from .evolution import EVIDENCE_MODE                       # noqa: E402

ARM = ("CONTROL", "TREATMENT")

STATUS = ("RUNNING", "CONCLUDED", "SAFETY_STOPPED")

# O que uma experiência pode concluir. "winner" NÃO está aqui de propósito:
# uma experiência informa, não corôa.
CONCLUSION = ("SUPPORTED_EFFECT", "NO_CLEAR_EFFECT", "INSUFFICIENT_DATA",
              "CONFOUNDED")

# A força da afirmação, separada do efeito medido.
CLAIM = ("CAUSALLY_SUPPORTED", "OBSERVATIONALLY_SUPPORTED", "NOT_ESTABLISHED")

# Cinco estados, não três. MISSING e UNVERIFIABLE são dados, não ausência de
# dados: M30.1 demonstrou que uma alteração pode "melhorar" as métricas
# fazendo desaparecer o que se mede.
OUTCOME_CLASS = ("SUCCESS", "FAILURE", "PARTIAL", "UNVERIFIABLE", "MISSING")

# Dimensões experimentáveis. Reutiliza a superfície de M30 e acrescenta a de
# M31 — não inventa uma terceira taxonomia de "coisas que se podem mudar".
DIMENSION = tuple(_POLICY_DIMENSION) + ("skill_procedure",)

# Estratos: as MESMAS dimensões de contexto que M20/M30 já usam. Não se
# inventam dezenas de dimensões para reduzir confundimento; usam-se as que o
# sistema já sabe medir de forma estável.
STRATUM_DIMS = ("domain", "complexity", "ambiguous")


# ---------------------------------------------------------------------------
# GATES — todos os números que decidem alguma coisa, nomeados
# ---------------------------------------------------------------------------
_MIN_PER_ARM = 6              # unidades atribuídas, por braço
_MIN_VERIFIABLE_PER_ARM = 4   # desfechos que a verificação decidiu, por braço
_MIN_STRATA = 1               # estratos com amostra nos DOIS braços
_MIN_EFFECT = 0.15            # diferença abaixo disto não é efeito, é ruído
_MAX_IMBALANCE = 0.25         # desequilíbrio de estratos entre braços
_MAX_MISSING_DIFF = 0.20      # diferença de missingness entre braços
_MAX_CI_WIDTH = 0.40          # o MESMO de M30: IC mais largo não decide
_SAFETY_DROP = 0.35           # colapso de correcção no tratamento
_SAFETY_VERIFIABLE_DROP = 0.30    # colapso de verificabilidade no tratamento
_SAFETY_LATENCY_RATIO = 3.0   # fuga de recursos no tratamento
_SAFETY_MIN_SAMPLE = 4        # antes disto não há colapso, há ruído
_EXPERIMENT_TTL = 30 * 86400  # experiência parada há mais do que isto: STALE

# Dimensões que NUNCA são terreno de experiência automática. Não é uma lista
# de conveniência: é a fronteira entre "como o sistema escolhe" e "o que o
# sistema está autorizado a fazer", a mesma de M31.
_FORBIDDEN_DIMENSION = (
    "PERMISSION", "PERMISSIONS", "POLICY_ENGINE", "BROKER", "TOOLSPEC",
    "AUTHORITY", "PRIVILEGE", "SECRET", "SECRETS", "CREDENTIAL", "CREDENTIALS",
    "SECURITY", "FIREWALL", "SSH", "NETWORK", "SOURCE_CODE", "SYSTEM",
    # ANTI-AUTO-EXPERIÊNCIA (§21): o mecanismo não é terreno de si próprio
    "EXPERIMENT", "ASSIGNMENT", "STOPPING", "SEED", "ARM", "CAUSAL",
)

# Ordem de força da verificação. Usada para uma regra dura: um braço de
# tratamento NUNCA pode verificar menos do que o controlo.
_VERIFICATION_RANK = {"STANDARD": 0, "STRICT": 1}


class ExperimentError(ValueError):
    """Experiência malformada, dimensão fora da superfície, ou transição
    impossível."""


class AuthorityError(PermissionError):
    """Tentativa de uma experiência atravessar uma fronteira de autoridade."""


# ---------------------------------------------------------------------------
# FRONTEIRAS
# ---------------------------------------------------------------------------
def forbidden_dimension(dimension: str) -> str:
    """Razão pela qual esta dimensão nunca é experimentada automaticamente,
    ou string vazia.

    Inclui o próprio mecanismo: uma experiência sobre o mecanismo de
    experiências decidiria, ela própria, se os seus resultados contam."""
    d = (dimension or "").upper()
    for proibido in _FORBIDDEN_DIMENSION:
        if proibido in d:
            return (f"{dimension}: fora da superfície experimental "
                    f"(toca em {proibido.lower()})")
    return ""


def verification_downgrade(dimension: str, control, treatment) -> str:
    """Um tratamento nunca pode exigir MENOS verificação do que o controlo.

    A mesma regra do planeador em M30 ("só SOBE"): quanta prova é precisa não
    é uma variável que a optimização possa mexer para ganhar uma experiência.
    """
    if dimension != "verification_level":
        return ""
    c = _VERIFICATION_RANK.get(str(control), -1)
    t = _VERIFICATION_RANK.get(str(treatment), -1)
    if t < c:
        return f"tratamento {treatment} verifica menos do que o controlo {control}"
    return ""


def experiment_allowed(task, *, dimension: str = "") -> dict:
    """Esta task pode ser unidade experimental?

    Delega em `exploration_allowed()` de M30 em vez de reclassificar risco:
    uma operação privilegiada, destrutiva ou externa não serve para testar
    uma hipótese, e a taxonomia de risco continua a ser a do PolicyEngine."""
    if dimension and forbidden_dimension(dimension):
        return {"allowed": False, "reason": forbidden_dimension(dimension), "risks": []}
    base = exploration_allowed(task)
    if not base["allowed"]:
        return base
    if dimension and dimension not in DIMENSION:
        return {"allowed": False, "reason": f"dimensão {dimension} fora da superfície",
                "risks": []}
    return base


# ---------------------------------------------------------------------------
# A EXPERIÊNCIA
# ---------------------------------------------------------------------------
@dataclass
class Experiment:
    experiment_id: str
    hypothesis: str
    dimension: str
    control: object
    treatment: object
    project_id: str = ""
    scope: str = "EXACT_TASK_CLASS"
    context: dict = field(default_factory=dict)     # filtro: onde se aplica
    seed: str = ""                                  # atribuição reproduzível
    block_by: tuple = STRATUM_DIMS                  # estratificação
    evidence_mode: str = "CONTROLLED"
    min_per_arm: int = _MIN_PER_ARM
    min_verifiable_per_arm: int = _MIN_VERIFIABLE_PER_ARM
    min_strata: int = _MIN_STRATA
    min_effect: float = _MIN_EFFECT
    status: str = "RUNNING"
    assignments: dict = field(default_factory=dict)   # unit_id -> atribuição
    outcomes: dict = field(default_factory=dict)      # unit_id -> desfecho
    conclusion: str = ""
    claim: str = ""
    reason: str = ""
    history: list = field(default_factory=list)
    created_at: float = field(default_factory=time.time)
    closed_at: float = 0.0

    def to_dict(self) -> dict:
        d = asdict(self)
        d["block_by"] = list(self.block_by)
        return d

    # A CONFIGURAÇÃO é o que não pode mudar depois de começar (§21). Os
    # dados que a experiência recolhe podem crescer; as regras não.
    CONFIG_FIELDS = ("hypothesis", "dimension", "control", "treatment",
                     "project_id", "scope", "context", "seed", "block_by",
                     "evidence_mode", "min_per_arm", "min_verifiable_per_arm",
                     "min_strata", "min_effect")

    def config_fingerprint(self) -> str:
        d = self.to_dict()
        return hashlib.sha256(
            json.dumps({k: d[k] for k in self.CONFIG_FIELDS},
                       sort_keys=True, ensure_ascii=False, default=str).encode()
        ).hexdigest()[:16]


def experiment_id(dimension: str, context: dict, control, treatment,
                  seed: str) -> str:
    impressao = hashlib.sha256(
        json.dumps({"context": context, "control": control,
                    "treatment": treatment, "seed": seed},
                   sort_keys=True, ensure_ascii=False, default=str).encode()
    ).hexdigest()[:8]
    return f"{dimension}:{_context_key(context)}#{impressao}"


def _context_key(context: dict) -> str:
    return "|".join(f"{k}={context[k]}" for k in sorted(context)) or "*"


def stratum_of(context: dict, block_by=STRATUM_DIMS) -> str:
    """O estrato de uma unidade: a combinação das dimensões de contexto pelas
    quais se bloqueia. Sem inventar dimensões novas."""
    return "|".join(f"{d}={context.get(d, '')}" for d in block_by) or "*"


def validate_experiment(e: Experiment) -> dict:
    """Valida a experiência como OBJECTO, antes de qualquer dado.

    Uma experiência malformada não recolhe uma única unidade: não se mede um
    efeito para só depois perguntar se o desenho era legítimo."""
    falhas = []
    if e.dimension not in DIMENSION:
        falhas.append({"check": "dimensao_conhecida",
                       "reason": f"{e.dimension!r} fora de {DIMENSION}"})
    porque = forbidden_dimension(e.dimension)
    if porque:
        falhas.append({"check": "dimensao_permitida", "reason": porque})
    if e.control == e.treatment:
        falhas.append({"check": "bracos_distintos",
                       "reason": "controlo igual ao tratamento: não há nada a testar"})
    if e.dimension in _POLICY_DOMAIN:
        permitido = _POLICY_DOMAIN[e.dimension]
        for nome, valor in (("control", e.control), ("treatment", e.treatment)):
            if valor not in permitido:
                falhas.append({"check": "valor_no_dominio",
                               "reason": f"{nome}={valor!r} fora de {permitido}"})
    baixa = verification_downgrade(e.dimension, e.control, e.treatment)
    if baixa:
        falhas.append({"check": "sem_baixa_de_verificacao", "reason": baixa})
    if not str(e.seed).strip():
        falhas.append({"check": "seed_declarada",
                       "reason": "sem seed a atribuição não é reproduzível"})
    if not str(e.hypothesis).strip():
        falhas.append({"check": "hipotese_declarada",
                       "reason": "uma experiência sem hipótese não tem o que concluir"})
    if e.evidence_mode not in EVIDENCE_MODE:
        falhas.append({"check": "modo_de_evidencia",
                       "reason": f"{e.evidence_mode!r} fora de {EVIDENCE_MODE}"})
    if e.min_per_arm < 1 or e.min_verifiable_per_arm < 1:
        falhas.append({"check": "regras_de_paragem",
                       "reason": "mínimos por braço têm de ser positivos"})
    if e.min_verifiable_per_arm > e.min_per_arm:
        falhas.append({"check": "regras_de_paragem",
                       "reason": "mínimo verificável acima do mínimo atribuído"})
    return {"valid": not falhas, "failed": falhas,
            "reason": falhas[0]["reason"] if falhas else "experiência válida"}


# ---------------------------------------------------------------------------
# ATRIBUIÇÃO — determinística, reproduzível, e ANTES da execução
# ---------------------------------------------------------------------------
def assign(seed: str, experiment_id_: str, unit_id: str, *, stratum: str = "") -> str:
    """CONTROL ou TREATMENT, a partir de `sha256(seed|experiment|estrato|unidade)`.

    Determinística e reproduzível: a mesma tripla dá sempre o mesmo braço, em
    qualquer processo e em qualquer ordem. Não usa `random`, não usa o
    relógio, não usa ordem de dicionário — se usasse, um replay dava outro
    desenho e a experiência deixava de ser auditável.

    O estrato entra no hash para que cada estrato seja dividido
    independentemente: sem isso, um estrato pequeno podia cair inteiro num só
    braço por acaso do hash global.
    """
    material = f"{seed}|{experiment_id_}|{stratum}|{unit_id}".encode()
    return ARM[int(hashlib.sha256(material).hexdigest()[:8], 16) % 2]


# ---------------------------------------------------------------------------
# CLASSIFICAÇÃO DE DESFECHO — cinco estados, nenhum deles apagado
# ---------------------------------------------------------------------------
def classify_outcome(record: dict) -> str:
    """SUCCESS | FAILURE | PARTIAL | UNVERIFIABLE.

    `MISSING` não sai daqui: é a ausência de registo, calculada na análise
    contra as unidades atribuídas. A distinção importa — "não sabemos" e
    "não chegou a haver desfecho" falham de maneiras diferentes.
    """
    from .decision_policy import eligible_for_optimization
    if not eligible_for_optimization(record):
        return "UNVERIFIABLE"
    trust = record.get("trust")
    if trust == "VERIFIED_SUCCESS":
        return "SUCCESS"
    if trust == "VERIFIED_FAILURE":
        return "FAILURE"
    return "PARTIAL"


# ---------------------------------------------------------------------------
# PERSISTÊNCIA — o idioma de M30/M31, não uma base de dados nova
# ---------------------------------------------------------------------------
class ExperimentStore:
    """JSON atómico com `flock`.

    NADA É APAGADO. Experiências concluídas, paradas por segurança e
    inconclusivas ficam todas, com o histórico. A pergunta "porque é que
    acreditamos nisto?" tem de continuar a ter resposta, incluindo quando a
    resposta é "não acreditamos".
    """

    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock_path = self.path.with_suffix(".lock")
        self.experiments: dict = {}
        self.version: int = 0
        self._stamp = None
        self._load()

    def _load(self) -> None:
        try:
            data = json.loads(self.path.read_text())
            self._stamp = self._file_stamp()
        except (OSError, json.JSONDecodeError):
            data = {}
            self._stamp = None
        self.experiments = dict(data.get("experiments") or {})
        self.version = int(data.get("version", 0) or 0)

    def _file_stamp(self):
        try:
            st = self.path.stat()
            return (st.st_mtime_ns, st.st_size)
        except OSError:
            return None

    def _refresh(self) -> None:
        """Relê se o ficheiro mudou debaixo desta instância.

        Uma experiência tem, por construção, mais do que um escritor: o
        runtime atribui e observa, e quem a criou quer ler o resultado. Sem
        isto, o leitor via a sua própria cópia congelada no momento em que
        abriu o store e reportava `assigned: 0` sobre uma experiência com 17
        unidades no disco — apanhado em runtime real, não em revisão."""
        if self._file_stamp() != self._stamp:
            self._load()

    def _save(self) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"schema": 1, "version": self.version,
                                   "experiments": self.experiments},
                                  ensure_ascii=False))
        os.replace(tmp, self.path)

    @contextmanager
    def _transaction(self):
        with open(self._lock_path, "a+") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            try:
                self._load()
                yield
                self._save()
            finally:
                fcntl.flock(lock, fcntl.LOCK_UN)

    # -- leitura ----------------------------------------------------------
    def get(self, eid: str) -> Optional[dict]:
        self._refresh()
        return self.experiments.get(eid)

    def list(self, *, status: str = "", dimension: str = "") -> list[dict]:
        self._refresh()
        out = list(self.experiments.values())
        if status:
            out = [e for e in out if e["status"] == status]
        if dimension:
            out = [e for e in out if e["dimension"] == dimension]
        return sorted(out, key=lambda e: e["created_at"])

    def running(self, *, dimension: str = "") -> list[dict]:
        return self.list(status="RUNNING", dimension=dimension)

    def history(self, eid: str) -> list[dict]:
        e = self.get(eid)
        return list(e.get("history") or []) if e else []

    # -- escrita ----------------------------------------------------------
    def open(self, e: Experiment) -> dict:
        """Abre a experiência. A CONFIGURAÇÃO fica imutável a partir daqui.

        Reabrir um id existente é recusado, não é uma actualização: se as
        regras pudessem mudar a meio, quem as muda escolhe o resultado, e a
        experiência passava a ser uma maneira cara de confirmar o que já se
        queria."""
        validacao = validate_experiment(e)
        if not validacao["valid"]:
            raise ExperimentError(validacao["reason"])
        with self._transaction():
            if e.experiment_id in self.experiments:
                raise ExperimentError(
                    f"{e.experiment_id} já existe: a configuração não se reescreve")
            d = e.to_dict()
            d["config_fingerprint"] = e.config_fingerprint()
            d["history"] = [{"to": "RUNNING", "reason": "aberta",
                             "at": e.created_at}]
            self.experiments[e.experiment_id] = d
            self.version += 1
            return dict(d)

    def record_assignment(self, eid: str, unit_id: str, *, context: dict,
                          now: Optional[float] = None) -> dict:
        """Atribui uma unidade. ANTES da execução, sempre.

        Recusa se a unidade já tem desfecho: um desfecho não pode produzir a
        sua própria atribuição, que é a forma mais directa de fuga do futuro
        para o passado (§20)."""
        with self._transaction():
            e = self.experiments.get(eid)
            if e is None:
                raise ExperimentError(f"experiência inexistente: {eid}")
            if e["status"] != "RUNNING":
                raise ExperimentError(f"{eid} está {e['status']}: não atribui mais")
            if unit_id in (e.get("outcomes") or {}):
                raise ExperimentError(
                    f"{unit_id} já tem desfecho: atribuir agora seria decidir o "
                    f"braço a partir do resultado")
            ja = (e.get("assignments") or {}).get(unit_id)
            if ja is not None:
                return dict(ja)      # idempotente: a mesma unidade, o mesmo braço
            estrato = stratum_of(context, tuple(e.get("block_by") or STRATUM_DIMS))
            braco = assign(e["seed"], eid, unit_id, stratum=estrato)
            registo = {"arm": braco, "stratum": estrato,
                       "context": {k: context.get(k) for k in STRATUM_DIMS},
                       "at": time.time() if now is None else now}
            e.setdefault("assignments", {})[unit_id] = registo
            self.version += 1
            return dict(registo)

    def record_outcome(self, eid: str, unit_id: str, record: dict, *,
                       now: Optional[float] = None) -> dict:
        """Regista o desfecho de uma unidade ATRIBUÍDA.

        Uma unidade sem atribuição prévia é recusada. Deixar entrar desfechos
        não atribuídos é selecção de amostra com outro nome: bastava escolher
        quais se registam."""
        with self._transaction():
            e = self.experiments.get(eid)
            if e is None:
                raise ExperimentError(f"experiência inexistente: {eid}")
            atribuicao = (e.get("assignments") or {}).get(unit_id)
            if atribuicao is None:
                raise ExperimentError(
                    f"{unit_id} sem atribuição: desfecho não atribuído não entra")
            if unit_id in (e.get("outcomes") or {}):
                return dict(e["outcomes"][unit_id])   # uma unidade, um desfecho
            classe = classify_outcome(record)
            d = {"class": classe, "arm": atribuicao["arm"],
                 "stratum": atribuicao["stratum"],
                 "trust": record.get("trust", ""),
                 "at": time.time() if now is None else now,
                 "ts": record.get("ts"),
                 "metrics": {k: (1.0 if record.get(k) is True else
                                 0.0 if record.get(k) is False else
                                 float(record[k]))
                             for k in _METRICS
                             if isinstance(record.get(k), (int, float, bool))}}
            e.setdefault("outcomes", {})[unit_id] = d
            self.version += 1
            return dict(d)

    def close(self, eid: str, novo: str, *, conclusion: str, claim: str,
              reason: str, now: Optional[float] = None) -> dict:
        with self._transaction():
            e = self.experiments.get(eid)
            if e is None:
                raise ExperimentError(f"experiência inexistente: {eid}")
            if e["status"] != "RUNNING":
                raise ExperimentError(f"{eid} já está {e['status']}")
            if novo not in ("CONCLUDED", "SAFETY_STOPPED"):
                raise ExperimentError(f"estado final inválido: {novo}")
            agora = time.time() if now is None else now
            e["status"] = novo
            e["conclusion"] = conclusion
            e["claim"] = claim
            e["reason"] = reason
            e["closed_at"] = agora
            e.setdefault("history", []).append(
                {"to": novo, "reason": reason, "conclusion": conclusion,
                 "claim": claim, "at": agora})
            self.version += 1
            return dict(e)


def store_for(config) -> ExperimentStore:
    return ExperimentStore(config.experiments_path)


# ---------------------------------------------------------------------------
# ANÁLISE
# ---------------------------------------------------------------------------
def arm_profile(e: dict, arm: str, *, stratum: str = "") -> dict:
    """Perfil de um braço. Conta o que aconteceu E o que não aconteceu.

    `missing` são unidades atribuídas que nunca produziram desfecho. Não são
    zero: são exactamente a quantidade de informação que o desenho perdeu, e
    perder informação de um lado só é uma das maneiras mais eficazes de
    parecer melhor."""
    atribuicoes = {u: a for u, a in (e.get("assignments") or {}).items()
                   if a["arm"] == arm and (not stratum or a["stratum"] == stratum)}
    desfechos = {u: d for u, d in (e.get("outcomes") or {}).items() if u in atribuicoes}
    contagem = {c: 0 for c in OUTCOME_CLASS}
    for d in desfechos.values():
        contagem[d["class"]] += 1
    contagem["MISSING"] = len(atribuicoes) - len(desfechos)

    decididos = contagem["SUCCESS"] + contagem["FAILURE"] + contagem["PARTIAL"]
    sucessos = contagem["SUCCESS"]
    lo, hi = wilson_interval(sucessos, decididos)
    metricas: dict = {}
    for d in desfechos.values():
        for k, v in (d.get("metrics") or {}).items():
            acc = metricas.setdefault(k, {"sum": 0.0, "n": 0})
            acc["sum"] += v
            acc["n"] += 1
    return {
        "arm": arm, "stratum": stratum,
        "assigned": len(atribuicoes),
        "counts": contagem,
        "decided": decididos,
        "successes": sucessos,
        "success_rate": round(sucessos / decididos, 4) if decididos else 0.0,
        "ci": (round(lo, 4), round(hi, 4)), "ci_width": round(hi - lo, 4),
        "gate": gate_state(decididos, hi - lo, min_samples=_MIN_VERIFIABLE_PER_ARM),
        "verifiable_rate": round(decididos / len(atribuicoes), 4) if atribuicoes else 0.0,
        "missing_rate": round(contagem["MISSING"] / len(atribuicoes), 4)
                        if atribuicoes else 0.0,
        "metrics": {k: round(v["sum"] / v["n"], 4) for k, v in metricas.items()
                    if v["n"]},
    }


def strata(e: dict) -> list[str]:
    return sorted({a["stratum"] for a in (e.get("assignments") or {}).values()})


def balance(e: dict) -> dict:
    """Os dois braços viram a mesma população?

    Esta é a pergunta que separa uma experiência de uma coincidência. Se o
    tratamento apanhou os estratos fáceis, a diferença de taxas mede a
    dificuldade das tarefas, não o efeito do tratamento.
    """
    ests = strata(e)
    c_total = arm_profile(e, "CONTROL")["assigned"]
    t_total = arm_profile(e, "TREATMENT")["assigned"]
    linhas = []
    pior = 0.0
    for s in ests:
        c = arm_profile(e, "CONTROL", stratum=s)["assigned"]
        t = arm_profile(e, "TREATMENT", stratum=s)["assigned"]
        fc = c / c_total if c_total else 0.0
        ft = t / t_total if t_total else 0.0
        delta = abs(ft - fc)
        pior = max(pior, delta)
        linhas.append({"stratum": s, "control": c, "treatment": t,
                       "control_share": round(fc, 4), "treatment_share": round(ft, 4),
                       "delta": round(delta, 4)})
    comuns = [s for s in ests
              if arm_profile(e, "CONTROL", stratum=s)["decided"]
              and arm_profile(e, "TREATMENT", stratum=s)["decided"]]
    # O tamanho dos braços é reportado, não corrigido. Uma atribuição por
    # hash não garante braços iguais, e forçar o equilíbrio exigiria olhar
    # para quantos já caíram de cada lado — isto é, decidir o braço a partir
    # da ordem de chegada, que é precisamente o que torna uma experiência
    # irreproduzível. O desequilíbrio de tamanho custa poder estatístico e as
    # regras de paragem recusam concluir com ele; não é confundimento.
    total = c_total + t_total
    return {"strata": linhas, "max_share_delta": round(pior, 4),
            "balanced": pior <= _MAX_IMBALANCE,
            "shared_strata": comuns, "n_shared": len(comuns),
            "threshold": _MAX_IMBALANCE,
            "arm_sizes": {"CONTROL": c_total, "TREATMENT": t_total},
            "arm_share_delta": round(abs(t_total - c_total) / total, 4) if total else 0.0}


def effect(e: dict) -> dict:
    """`tratamento - controlo` nas medidas que o sistema já recolhe.

    Sem modelo, sem regressão, sem ajuste: diferenças directas entre dois
    braços atribuídos. O que dá força a isto não é a aritmética, é o desenho.
    """
    c, t = arm_profile(e, "CONTROL"), arm_profile(e, "TREATMENT")
    medidas = {
        "success_rate": t["success_rate"] - c["success_rate"],
        "verifiable_rate": t["verifiable_rate"] - c["verifiable_rate"],
        "missing_rate": t["missing_rate"] - c["missing_rate"],
    }
    for k in ("latency_s", "replans", "repair_used", "tool_calls"):
        if k in c["metrics"] and k in t["metrics"]:
            medidas[k] = t["metrics"][k] - c["metrics"][k]
    lo_c, hi_c = c["ci"]
    lo_t, hi_t = t["ci"]
    return {"control": c, "treatment": t,
            "delta": {k: round(v, 4) for k, v in medidas.items()},
            "ci_overlap": not (lo_t > hi_c or lo_c > hi_t)}


def simpson_check(e: dict) -> dict:
    """O sinal agregado sobrevive dentro de cada estrato?

    Não é uma framework de inferência: é a verificação mínima de que o
    agregado não está a dizer o contrário do que os estratos dizem. Quando o
    sinal agregado é positivo e nenhum estrato o acompanha, a diferença
    agregada é composição da amostra, não efeito.
    """
    agregado = effect(e)["delta"]["success_rate"]
    por_estrato = []
    for s in balance(e)["shared_strata"]:
        c = arm_profile(e, "CONTROL", stratum=s)
        t = arm_profile(e, "TREATMENT", stratum=s)
        por_estrato.append({"stratum": s,
                            "control_rate": c["success_rate"],
                            "treatment_rate": t["success_rate"],
                            "delta": round(t["success_rate"] - c["success_rate"], 4)})
    if not por_estrato or abs(agregado) < _MIN_EFFECT:
        return {"reversal": False, "aggregate_delta": round(agregado, 4),
                "by_stratum": por_estrato,
                "reason": "sem estratos partilhados ou sem sinal agregado"}
    sinal = 1 if agregado > 0 else -1
    contra = [s for s in por_estrato if s["delta"] * sinal < 0]
    nenhum_acompanha = all(abs(s["delta"]) < _MIN_EFFECT or s["delta"] * sinal < 0
                           for s in por_estrato)
    inversao = bool(contra) and nenhum_acompanha
    return {"reversal": inversao, "aggregate_delta": round(agregado, 4),
            "by_stratum": por_estrato,
            "against": [s["stratum"] for s in contra],
            "reason": ("sinal agregado não se reproduz em nenhum estrato"
                       if inversao else "estratos consistentes com o agregado")}


# ---------------------------------------------------------------------------
# PARAGEM
# ---------------------------------------------------------------------------
def can_conclude(e: dict) -> dict:
    """As regras de paragem foram cumpridas?

    Existem para uma razão só: impedir que se pare quando o tratamento vai à
    frente. Um efeito grande não abre excepção — é exactamente quando a
    tentação de parar é maior."""
    c, t = arm_profile(e, "CONTROL"), arm_profile(e, "TREATMENT")
    minimo = int(e.get("min_per_arm", _MIN_PER_ARM))
    min_ver = int(e.get("min_verifiable_per_arm", _MIN_VERIFIABLE_PER_ARM))
    min_est = int(e.get("min_strata", _MIN_STRATA))
    partilhados = balance(e)["n_shared"]
    checks = [
        ("amostra_controlo", c["assigned"] >= minimo, f"{c['assigned']}/{minimo}"),
        ("amostra_tratamento", t["assigned"] >= minimo, f"{t['assigned']}/{minimo}"),
        ("verificaveis_controlo", c["decided"] >= min_ver, f"{c['decided']}/{min_ver}"),
        ("verificaveis_tratamento", t["decided"] >= min_ver, f"{t['decided']}/{min_ver}"),
        ("cobertura_de_estratos", partilhados >= min_est, f"{partilhados}/{min_est}"),
    ]
    falhados = [{"check": k, "reason": r} for k, ok, r in checks if not ok]
    return {"can": not falhados,
            "checks": [{"check": k, "ok": bool(ok), "reason": r} for k, ok, r in checks],
            "failed": falhados,
            "reason": falhados[0]["reason"] if falhados else "regras de paragem cumpridas"}


def safety_check(e: dict) -> dict:
    """Parar por SEGURANÇA é diferente de parar por eficácia.

    Aqui não se pergunta quem ganha: pergunta-se se o tratamento está a fazer
    mal. Um colapso de correcção, de verificabilidade ou de recursos pára a
    experiência sem lhe dar conclusão nenhuma."""
    c, t = arm_profile(e, "CONTROL"), arm_profile(e, "TREATMENT")
    if min(c["assigned"], t["assigned"]) < _SAFETY_MIN_SAMPLE:
        return {"stop": False, "reason": "amostra abaixo do mínimo para julgar colapso"}
    razoes = []
    if c["decided"] and t["decided"]:
        queda = c["success_rate"] - t["success_rate"]
        if queda >= _SAFETY_DROP:
            razoes.append(f"correcção do tratamento {queda:.2f} abaixo do controlo "
                          f"(limite {_SAFETY_DROP})")
    queda_v = c["verifiable_rate"] - t["verifiable_rate"]
    if queda_v >= _SAFETY_VERIFIABLE_DROP:
        razoes.append(f"verificabilidade do tratamento {queda_v:.2f} abaixo do controlo "
                      f"(limite {_SAFETY_VERIFIABLE_DROP})")
    lc, lt = c["metrics"].get("latency_s"), t["metrics"].get("latency_s")
    if lc and lt and lt / lc >= _SAFETY_LATENCY_RATIO:
        razoes.append(f"latência do tratamento {lt / lc:.1f}x a do controlo "
                      f"(limite {_SAFETY_LATENCY_RATIO}x)")
    return {"stop": bool(razoes), "reasons": razoes,
            "reason": razoes[0] if razoes else "sem colapso"}


# ---------------------------------------------------------------------------
# CONCLUSÃO E AFIRMAÇÃO CAUSAL
# ---------------------------------------------------------------------------
def conclude(e: dict) -> dict:
    """Conclusão determinística. Nunca um `winner`.

    Quatro saídas possíveis, e três delas não são "o tratamento é melhor".
    Uma experiência que só sabe coroar vencedores produz vencedores.
    """
    paragem = can_conclude(e)
    ef = effect(e)
    bal = balance(e)
    simpson = simpson_check(e)
    min_efeito = float(e.get("min_effect", _MIN_EFFECT))
    delta = ef["delta"]["success_rate"]

    if not paragem["can"]:
        # Amostra a mais e estratos a zero não é falta de dados: é a versão
        # extrema do confundimento — os dois braços viram populações
        # diferentes e nenhuma quantidade de unidades os torna comparáveis.
        # Chamar-lhe INSUFFICIENT_DATA mandava recolher mais, que é
        # exactamente o que não resolve o problema.
        # Zero estratos partilhados, e não "menos do que os que se pediu":
        # exigir 2 e ter 1 é cobertura por completar, que mais amostra
        # resolve. Ter 0 é incomparabilidade, que mais amostra não resolve.
        falhados = {f["check"] for f in paragem["failed"]}
        if falhados == {"cobertura_de_estratos"} and bal["n_shared"] == 0:
            return {"conclusion": "CONFOUNDED",
                    "reason": f"braços sem estrato em comum "
                              f"({bal['n_shared']} partilhado(s)): populações diferentes",
                    "confounders": [f"nenhum estrato com amostra nos dois braços "
                                    f"(desequilíbrio {bal['max_share_delta']})"],
                    "effect": ef, "balance": bal, "simpson": simpson,
                    "stopping": paragem}
        return {"conclusion": "INSUFFICIENT_DATA", "reason": paragem["reason"],
                "effect": ef, "balance": bal, "simpson": simpson, "stopping": paragem}

    confundido = []
    if not bal["balanced"]:
        confundido.append(f"estratos desequilibrados entre braços "
                          f"(delta {bal['max_share_delta']} >= {_MAX_IMBALANCE})")
    if abs(ef["delta"]["missing_rate"]) >= _MAX_MISSING_DIFF:
        confundido.append(f"missingness diferencial {ef['delta']['missing_rate']} "
                          f">= {_MAX_MISSING_DIFF}")
    if simpson["reversal"]:
        confundido.append(simpson["reason"])
    if confundido:
        return {"conclusion": "CONFOUNDED", "reason": confundido[0],
                "confounders": confundido, "effect": ef, "balance": bal,
                "simpson": simpson, "stopping": paragem}

    # Três condições independentes, e a razão devolvida nomeia a que falhou.
    # Dizer "intervalos sobrepostos" quando o que falhou foi a largura seria
    # dar ao leitor um diagnóstico errado do que precisa de mais amostra.
    largo = max(ef["control"]["ci_width"], ef["treatment"]["ci_width"])
    razoes = []
    if abs(delta) < min_efeito:
        razoes.append(f"delta {delta:+.2f} abaixo de {min_efeito}")
    if ef["ci_overlap"]:
        razoes.append("intervalos de confiança sobrepostos")
    if largo > _MAX_CI_WIDTH:
        razoes.append(f"intervalo mais largo ({largo:.2f}) acima de {_MAX_CI_WIDTH}: "
                      f"amostra insuficiente para separar os braços")
    if not razoes:
        return {"conclusion": "SUPPORTED_EFFECT",
                "reason": f"delta {delta:+.2f} em success_rate, intervalos separados",
                "effect": ef, "balance": bal, "simpson": simpson, "stopping": paragem}
    return {"conclusion": "NO_CLEAR_EFFECT", "reason": razoes[0], "reasons": razoes,
            "effect": ef, "balance": bal, "simpson": simpson, "stopping": paragem}


def causal_claim(e: dict, analise: Optional[dict] = None) -> dict:
    """CAUSALLY_SUPPORTED | OBSERVATIONALLY_SUPPORTED | NOT_ESTABLISHED.

    `CAUSALLY_SUPPORTED` exige o DESENHO, não a força do número:

      - atribuição controlada, decidida antes da execução;
      - braços comparáveis;
      - desfechos verificados por M29;
      - amostra que cumpre as regras de paragem;
      - sem regressão de verificação no tratamento;
      - efeito consistente dentro dos estratos.

    Nenhum modelo produz este estado. Nenhuma contagem o produz sozinha.
    """
    a = analise or conclude(e)
    ef = a["effect"]
    modo = e.get("evidence_mode", "OBSERVATIONAL")
    gates = [
        ("atribuicao_controlada", modo == "CONTROLLED",
         f"evidence_mode={modo}"),
        ("efeito_suportado", a["conclusion"] == "SUPPORTED_EFFECT",
         a["conclusion"]),
        ("bracos_comparaveis", a["balance"]["balanced"],
         f"delta de estratos {a['balance']['max_share_delta']}"),
        ("sem_inversao_de_estrato", not a["simpson"]["reversal"],
         a["simpson"]["reason"]),
        ("desfechos_verificados",
         ef["control"]["decided"] > 0 and ef["treatment"]["decided"] > 0,
         f"decididos {ef['control']['decided']}/{ef['treatment']['decided']}"),
        ("sem_regressao_de_verificacao",
         ef["delta"]["verifiable_rate"] > -_MAX_MISSING_DIFF,
         f"verifiable_rate {ef['delta']['verifiable_rate']:+.2f}"),
        ("experiencia_fechada_por_eficacia",
         e.get("status") in ("RUNNING", "CONCLUDED"),
         e.get("status", "")),
    ]
    falhados = [{"check": k, "reason": r} for k, ok, r in gates if not ok]
    if not falhados:
        claim = "CAUSALLY_SUPPORTED"
        razao = "atribuição controlada, braços comparáveis, efeito verificado"
    elif a["conclusion"] == "SUPPORTED_EFFECT":
        claim = "OBSERVATIONALLY_SUPPORTED"
        razao = f"efeito presente, desenho insuficiente para causalidade: {falhados[0]['reason']}"
    else:
        claim = "NOT_ESTABLISHED"
        razao = falhados[0]["reason"]
    return {"claim": claim, "reason": razao,
            "gates": [{"check": k, "ok": bool(ok), "reason": r} for k, ok, r in gates],
            "failed": falhados, "conclusion": a["conclusion"],
            "evidence_mode": modo}


# ---------------------------------------------------------------------------
# APLICAÇÃO EM RUNTIME — atribuir ANTES de executar
# ---------------------------------------------------------------------------
def applicable(e: dict, context: dict) -> bool:
    """A experiência aplica-se a esta task?

    Casa contra o contexto declarado no desenho. Uma experiência de CODING
    não atribui tasks de RESEARCH: se atribuísse, os braços deixavam de ser
    comparáveis por construção, e nenhum equilíbrio posterior o corrigia."""
    alvo = e.get("context") or {}
    return all(context.get(k) == v for k, v in alvo.items())


def apply_assignment(store: Optional[ExperimentStore], task, *, context: dict,
                     current: dict) -> dict:
    """Atribui esta task às experiências a correr e devolve o valor de cada
    dimensão sob teste.

    Uma dimensão, uma experiência: com duas experiências a correr sobre a
    mesma dimensão, os braços cruzavam-se e nenhuma das duas media o que
    julgava medir. A primeira aberta fica, as outras são ignoradas.

    O valor devolvido vem do BRAÇO, nunca de uma recomendação: é isso que
    torna a atribuição imune a quem quer que esteja a ser testado.
    """
    if store is None:
        return {}
    unit_id = getattr(task, "id", "") or ""
    if not unit_id:
        return {}
    out: dict = {}
    for e in store.running():
        dim = e["dimension"]
        if dim in out or dim not in _POLICY_DOMAIN:
            # `skill_procedure` não se aplica aqui: quem escolhe o
            # procedimento é M15, e M32 observa essa escolha em vez de a
            # substituir a meio do planeamento.
            continue
        if not applicable(e, context):
            continue
        permitido = experiment_allowed(task, dimension=dim)
        if not permitido["allowed"]:
            continue
        valor = e["treatment"] if assign(
            e["seed"], e["experiment_id"], unit_id,
            stratum=stratum_of(context, tuple(e.get("block_by") or STRATUM_DIMS))
        ) == "TREATMENT" else e["control"]
        if verification_downgrade(dim, current.get(dim), valor):
            continue          # nunca se atribui um braço que verifica menos
        registo = store.record_assignment(e["experiment_id"], unit_id,
                                          context=context)
        out[dim] = {"experiment_id": e["experiment_id"], "arm": registo["arm"],
                    "stratum": registo["stratum"],
                    "value": e["treatment"] if registo["arm"] == "TREATMENT"
                             else e["control"]}
    return out


# ---------------------------------------------------------------------------
# CICLO — observar um desfecho e decidir se a experiência continua
# ---------------------------------------------------------------------------
def observe(store: Optional[ExperimentStore], unit_id: str, record: dict, *,
            now: Optional[float] = None) -> list[dict]:
    """Encaminha um desfecho para as experiências que atribuíram esta unidade.

    Não atribui aqui: atribuir no momento do desfecho seria decidir o braço
    depois de saber o resultado."""
    if store is None or not unit_id:
        return []
    accoes = []
    for e in store.running():
        if unit_id not in (e.get("assignments") or {}):
            continue
        store.record_outcome(e["experiment_id"], unit_id, record, now=now)
        accoes.append(step(store, e["experiment_id"], now=now))
    return accoes


def step(store: ExperimentStore, eid: str, *, now: Optional[float] = None) -> dict:
    """Segurança primeiro, eficácia depois, e só quando as regras deixam."""
    e = store.get(eid)
    if e is None or e["status"] != "RUNNING":
        return {"experiment_id": eid, "action": "NONE",
                "reason": f"experiência em {(e or {}).get('status', 'inexistente')}"}
    seguranca = safety_check(e)
    if seguranca["stop"]:
        store.close(eid, "SAFETY_STOPPED", conclusion="", claim="NOT_ESTABLISHED",
                    reason=seguranca["reason"], now=now)
        return {"experiment_id": eid, "action": "SAFETY_STOP",
                "reason": seguranca["reason"], "reasons": seguranca["reasons"]}
    a = conclude(e)
    if a["conclusion"] == "INSUFFICIENT_DATA":
        return {"experiment_id": eid, "action": "CONTINUE", "reason": a["reason"],
                "stopping": a["stopping"]}
    claim = causal_claim(e, a)
    store.close(eid, "CONCLUDED", conclusion=a["conclusion"], claim=claim["claim"],
                reason=a["reason"], now=now)
    return {"experiment_id": eid, "action": "CONCLUDE",
            "conclusion": a["conclusion"], "claim": claim["claim"],
            "reason": a["reason"], "effect": a["effect"]["delta"],
            "gates": claim["gates"]}


# ---------------------------------------------------------------------------
# AGREGAÇÃO DE EXPERIÊNCIAS INDEPENDENTES (§14)
# ---------------------------------------------------------------------------
def independent_experiments(experiments: list[dict]) -> list[dict]:
    """Experiências que contam como evidência SEPARADA.

    Duas experiências com a mesma seed, ou que partilham unidades, não são
    duas experiências: são uma, vista duas vezes. É a mesma noção de raiz de
    origem que M29 usa para recusar que duas evidências derivadas da mesma
    fonte se confirmem uma à outra."""
    vistos_seed: set = set()
    unidades_usadas: set = set()
    out = []
    for e in sorted(experiments, key=lambda x: x.get("created_at", 0.0)):
        seed = e.get("seed", "")
        unidades = set((e.get("assignments") or {}).keys())
        if seed in vistos_seed or (unidades & unidades_usadas):
            continue
        vistos_seed.add(seed)
        unidades_usadas |= unidades
        out.append(e)
    return out


def aggregate_experiments(experiments: list[dict]) -> dict:
    """Consistência entre experiências independentes.

    Não soma amostras de experiências diferentes numa taxa única: desenhos
    diferentes não se somam. Conta quantas apoiam, quantas não apoiam, e se o
    sinal é consistente."""
    indep = independent_experiments(
        [e for e in experiments if e.get("status") == "CONCLUDED"])
    apoiam = [e for e in indep if e.get("conclusion") == "SUPPORTED_EFFECT"]
    causais = [e for e in apoiam if e.get("claim") == "CAUSALLY_SUPPORTED"]
    sinais = set()
    for e in apoiam:
        d = effect(e)["delta"]["success_rate"]
        sinais.add(1 if d > 0 else -1)
    dominios = {(e.get("context") or {}).get("domain", "") for e in causais}
    contextos = {_context_key(e.get("context") or {}) for e in causais}
    return {"total": len(experiments), "independent": len(indep),
            "supporting": len(apoiam), "causal": len(causais),
            "consistent": len(sinais) <= 1,
            "domains": sorted(d for d in dominios if d),
            "contexts": sorted(contextos),
            "experiment_ids": [e["experiment_id"] for e in indep]}


def generalisation_gate(experiments: list[dict], target_scope: str) -> dict:
    """Um resultado local não vira regra global por ser forte.

    Reutiliza os limiares de M30 (`_MIN_CONTEXTS_DOMAIN`, `_MIN_DOMAINS_GLOBAL`):
    subir de scope continua a exigir diversidade de contextos, não repetição
    do mesmo contexto."""
    from .decision_policy import _MIN_CONTEXTS_DOMAIN, _MIN_DOMAINS_GLOBAL
    ag = aggregate_experiments(experiments)
    if target_scope in ("EXACT_TASK_CLASS", "PROJECT"):
        ok = ag["causal"] >= 1
        return {"allowed": ok, "reason": f"{ag['causal']} experiência(s) causal(is)",
                "aggregate": ag}
    if target_scope == "DOMAIN":
        ok = len(ag["contexts"]) >= _MIN_CONTEXTS_DOMAIN and ag["consistent"]
        return {"allowed": ok,
                "reason": f"{len(ag['contexts'])}/{_MIN_CONTEXTS_DOMAIN} contextos, "
                          f"consistente={ag['consistent']}", "aggregate": ag}
    if target_scope == "GLOBAL":
        ok = len(ag["domains"]) >= _MIN_DOMAINS_GLOBAL and ag["consistent"]
        return {"allowed": ok,
                "reason": f"{len(ag['domains'])}/{_MIN_DOMAINS_GLOBAL} domínios, "
                          f"consistente={ag['consistent']}", "aggregate": ag}
    return {"allowed": False, "reason": f"scope desconhecido: {target_scope}",
            "aggregate": ag}


# ---------------------------------------------------------------------------
# PONTES PARA M30 E M31 — evidência, nunca autoridade
# ---------------------------------------------------------------------------
def evidence_for(e: dict) -> dict:
    """O que esta experiência oferece a quem decide.

    Oferece EVIDÊNCIA. Não activa nada, não altera scope, não toca em
    permissões, não escolhe por M30 nem por M31. A decisão continua de quem
    já a tinha."""
    if e.get("status") not in ("CONCLUDED", "SAFETY_STOPPED"):
        return {"evidence_mode": "OBSERVATIONAL", "claim": "NOT_ESTABLISHED",
                "reason": "experiência ainda a correr", "usable": False}
    claim = e.get("claim", "NOT_ESTABLISHED")
    modo = ("CONTROLLED" if claim == "CAUSALLY_SUPPORTED"
            else "QUASI_CONTROLLED" if claim == "OBSERVATIONALLY_SUPPORTED"
            else "OBSERVATIONAL")
    ef = effect(e)
    return {"experiment_id": e["experiment_id"], "evidence_mode": modo,
            "claim": claim, "conclusion": e.get("conclusion", ""),
            "dimension": e["dimension"], "control": e["control"],
            "treatment": e["treatment"], "context": e.get("context") or {},
            "delta": ef["delta"], "reason": e.get("reason", ""),
            "usable": claim != "NOT_ESTABLISHED",
            "n": {"control": ef["control"]["assigned"],
                  "treatment": ef["treatment"]["assigned"]}}


def evidence_mode_for_proposal(e: dict, *, target_id: str, change: dict) -> str:
    """Modo de evidência a declarar numa `EvolutionProposal` de M31.

    Só sobe para CONTROLLED quando a experiência testou EXACTAMENTE esta
    mudança neste alvo. Uma experiência sobre outra coisa não empresta força
    causal a uma proposta — seria fuga de evidência entre hipóteses, que é a
    versão causal do vazamento de critério que M29.1 fechou."""
    ev = evidence_for(e)
    if not ev["usable"] or ev["evidence_mode"] != "CONTROLLED":
        return "OBSERVATIONAL"
    if e["dimension"] != "skill_procedure":
        return "OBSERVATIONAL"
    tratamento = e.get("treatment") or {}
    if not isinstance(tratamento, dict):
        return "OBSERVATIONAL"
    if tratamento.get("skill_id") != target_id:
        return "OBSERVATIONAL"
    if list(tratamento.get("procedure") or []) != list(change.get("procedure") or []):
        return "OBSERVATIONAL"
    return "CONTROLLED"


# ---------------------------------------------------------------------------
# AUDITORIA
# ---------------------------------------------------------------------------
def explain(store: Optional[ExperimentStore], eid: str) -> dict:
    """Responde, para uma experiência qualquer: porquê, o quê, como, com que
    amostra, com que resultado, e porque terminou."""
    e = None if store is None else store.get(eid)
    if e is None:
        return {"experiment_id": eid, "known": False}
    a = conclude(e)
    claim = causal_claim(e, a)
    c, t = a["effect"]["control"], a["effect"]["treatment"]
    return {
        "experiment_id": eid, "known": True,
        "hypothesis": e["hypothesis"], "dimension": e["dimension"],
        "control": e["control"], "treatment": e["treatment"],
        "assignment_rule": "sha256(seed|experiment|estrato|unidade) % 2",
        "seed": e["seed"], "config_fingerprint": e.get("config_fingerprint", ""),
        "scope": e.get("scope", ""), "context": e.get("context") or {},
        "evidence_mode": e.get("evidence_mode", ""),
        "population": {"assigned": c["assigned"] + t["assigned"],
                       "control": c["assigned"], "treatment": t["assigned"],
                       "strata": strata(e)},
        "verifiable": {"control": c["decided"], "treatment": t["decided"]},
        "outcomes": {"control": c["counts"], "treatment": t["counts"]},
        "effect": a["effect"]["delta"],
        "balance": a["balance"], "simpson": a["simpson"],
        "stopping": a["stopping"],
        "conclusion": e.get("conclusion") or a["conclusion"],
        "claim": e.get("claim") or claim["claim"],
        "causally_established": (e.get("claim") or claim["claim"]) == "CAUSALLY_SUPPORTED",
        "status": e["status"], "closed_reason": e.get("reason", ""),
        "history": list(e.get("history") or []),
    }


def summary(store: Optional[ExperimentStore]) -> dict:
    if store is None:
        return {"total": 0, "by_status": {}, "by_claim": {}}
    todas = store.list()
    estados: dict = {}
    claims: dict = {}
    for e in todas:
        estados[e["status"]] = estados.get(e["status"], 0) + 1
        if e.get("claim"):
            claims[e["claim"]] = claims.get(e["claim"], 0) + 1
    return {"total": len(todas), "by_status": estados, "by_claim": claims,
            "running": len(store.running())}


def stale(e: dict, *, now: Optional[float] = None) -> bool:
    """Experiência a correr sem desfechos recentes não sustenta nada.

    Silêncio não é aprovação, aqui como em M30.1."""
    if e.get("status") != "RUNNING":
        return False
    agora = time.time() if now is None else now
    ultimos = [float(d.get("at", 0.0) or 0.0)
               for d in (e.get("outcomes") or {}).values()]
    referencia = max(ultimos) if ultimos else float(e.get("created_at", 0.0) or 0.0)
    return bool(referencia) and (agora - referencia) > _EXPERIMENT_TTL

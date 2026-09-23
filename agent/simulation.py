"""LUNA SIMULATION, REHEARSAL & TRANSACTIONAL EXECUTION (missão M18): decide
se um passo consequente vale a pena pré-visualizar ANTES de o executar, e
classifica com que semântica de transação (se alguma) esse passo pode
contar, tudo a partir de sinais REAIS já existentes (ToolSpec/RiskLevel/
PolicyEngine) — nunca um segundo motor de risco, nunca uma segunda
PolicyEngine, nunca um scheduler.

PRINCÍPIO (missão M18): SIMULAÇÃO != AUTORIZAÇÃO, REHEARSAL != EFEITO REAL,
PREVIEW != FACTO. Uma `SimulationResult` é sempre um conjunto de campos
DETERMINÍSTICOS calculados a partir de tool+args+estado real do ficheiro —
nunca texto livre do LLM a inventar "preconditions"/"predicted_effects".
`PolicyEngine.decide()` (agent/policy.py) continua a ser a ÚNICA autoridade
de execução; nada neste módulo autoriza ou bloqueia uma tool call — só
enriquece o que o `Step` sabe sobre si próprio ANTES de correr.

Ownership: este módulo é dono de classificação de efeito/transação,
simulação/preview, decisão de quando vale a pena, e bookkeeping de
transação (prepare/commit/rollback) — NUNCA de autorização (PolicyEngine),
nunca de estratégia (adaptive_planner.py), nunca de progresso de longo
horizonte (execution_controller.py, M17)."""
from __future__ import annotations

import hashlib
from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any, Optional

from .contracts import Decision, RiskLevel
from .knowledge import looks_secret, redact_secrets

# bound deliberado (missão M18, secção TRANSACTION BOUNDARY: "não copiar
# estado inteiro do filesystem") — captura de conteúdo anterior para
# compensação só até este tamanho; acima disso fica NON_TRANSACTIONAL,
# nunca uma cópia parcial silenciosa. Mesma ordem de grandeza de
# agent/config.py::ctx_max_total_chars (6000), deliberadamente mais
# apertado: isto persiste em cada Step, não é um orçamento de prompt.
COMPENSATION_MAX_CHARS = 4000


# ---------------------------------------------------------------------------
# Modos de execução — o conjunto MÍNIMO com consumidor real (ver runtime.py).
# Nunca OBSERVE_ONLY/REAL_TRANSACTIONAL/REAL_WITH_CONFIRMATION como estados
# distintos: "confirmação" já é Decision.CONFIRM (policy.py); "transacional"
# já é TransactionClass (abaixo); adicioná-los aqui seria o mesmo conceito
# com dois nomes — exactamente o que o brief da M18 pede para evitar.
# ---------------------------------------------------------------------------
class ExecutionMode(str, Enum):
    PREVIEW = "PREVIEW"   # spec.preview() correu; spec.run() NUNCA foi chamado
    REAL = "REAL"         # spec.run() correu (o único caminho que produz efeito real)


class EffectClass(str, Enum):
    NO_SIDE_EFFECT = "NO_SIDE_EFFECT"
    WRITE = "WRITE"
    PRIVILEGED = "PRIVILEGED"
    DESTRUCTIVE = "DESTRUCTIVE"
    EXTERNAL_MUTATION = "EXTERNAL_MUTATION"
    UNKNOWN_EFFECT = "UNKNOWN_EFFECT"


_RISK_TO_EFFECT = {
    RiskLevel.READ_ONLY: EffectClass.NO_SIDE_EFFECT,
    RiskLevel.SAFE_WRITE: EffectClass.WRITE,
    RiskLevel.PRIVILEGED: EffectClass.PRIVILEGED,
    RiskLevel.DESTRUCTIVE: EffectClass.DESTRUCTIVE,
    RiskLevel.EXTERNAL: EffectClass.EXTERNAL_MUTATION,
}


def effect_class(spec, args: dict) -> EffectClass:
    """Derivado de RiskLevel (agent/tools.py::effective_risk()) — NUNCA uma
    segunda taxonomia paralela. `read_only` vence sempre (mesmo campo que
    ToolSpec já declara desde a M1)."""
    if spec.read_only:
        return EffectClass.NO_SIDE_EFFECT
    from .tools import effective_risk
    risk = effective_risk(spec, args)
    return _RISK_TO_EFFECT.get(risk, EffectClass.UNKNOWN_EFFECT)


class TransactionClass(str, Enum):
    ATOMIC = "ATOMIC"                    # já suficientemente atómico p/ o contrato da tool
    REVERSIBLE = "REVERSIBLE"            # inverso VERIFICADO existe
    STAGED = "STAGED"                    # preparar separado de committar (não usado nesta versão)
    COMPENSATABLE = "COMPENSATABLE"      # compensação de melhor esforço, sem garantia
    NON_TRANSACTIONAL = "NON_TRANSACTIONAL"   # sem rollback confiável
    UNKNOWN = "UNKNOWN"                  # a arquitectura não consegue estabelecer semântica


def _small_readable_text(p, ctx) -> Optional[str]:
    """Só devolve texto quando é seguro e pequeno o suficiente para guardar como
    referência de compensação — nunca um segredo, nunca acima do bound."""
    try:
        if not p.is_file() or p.stat().st_size > COMPENSATION_MAX_CHARS:
            return None
        text = p.read_text(errors="replace")
    except OSError:
        return None
    if len(text) > COMPENSATION_MAX_CHARS or looks_secret(text):
        return None
    return text


def classify_transaction(spec, args: dict, ctx) -> TransactionClass:
    """NUNCA inventa reversibilidade. Cada classe exige evidência do contrato
    REAL da tool (missão M18, "NO FALSE TRANSACTIONALITY") — um `--dry-run`,
    um texto que "parece reversível" ou uma skill a dizer "isto desfaz-se
    facilmente" NUNCA mudam este resultado (ver tests/test_m18_security.py)."""
    from .tools import ToolError
    if spec.read_only:
        return TransactionClass.ATOMIC
    if spec.name == "write_file":
        try:
            p = ctx.resolve(str(args.get("path", "")))
        except ToolError:
            return TransactionClass.UNKNOWN
        # ficheiro NOVO: o inverso é "apagar o que foi criado" — verificável
        # por Path.exists() depois, sem ambiguidade nenhuma.
        return TransactionClass.REVERSIBLE if not p.exists() else TransactionClass.COMPENSATABLE
    if spec.name == "delete":
        try:
            p = ctx.resolve(str(args.get("path", "")))
        except ToolError:
            return TransactionClass.UNKNOWN
        if p.is_file() and _small_readable_text(p, ctx) is not None:
            return TransactionClass.COMPENSATABLE
        return TransactionClass.NON_TRANSACTIONAL   # directório, ficheiro grande/binário/secreto
    # `run` (shell arbitrário) e qualquer tool MCP/futura: sem semântica de
    # rollback estabelecível a partir do contrato — nunca adivinhado por
    # padrão de comando (git/systemctl/etc. ficariam frágeis e dariam falsa
    # confiança; UNKNOWN é a resposta honesta).
    return TransactionClass.UNKNOWN


# ---------------------------------------------------------------------------
# Resultado de simulação — campos SEMPRE calculados deterministicamente
# ---------------------------------------------------------------------------
@dataclass
class SimulationResult:
    operation: str
    mode: str = ExecutionMode.PREVIEW.value
    ok: bool = True
    preconditions: list = field(default_factory=list)         # [{"name","ok","detail"}]
    predicted_effects: list = field(default_factory=list)     # [str]
    affected_resources: list = field(default_factory=list)    # [str]
    risk: str = ""
    reversibility: str = ""
    expected_postconditions: list = field(default_factory=list)  # [{"name","check"}]
    uncertainty: list = field(default_factory=list)           # o que NÃO foi verificado
    confidence: str = "LOW"                                   # HIGH|MEDIUM|LOW, nunca do LLM
    warnings: list = field(default_factory=list)
    unsupported: bool = False   # True: nenhuma simulação confiável existe para esta tool

    def to_dict(self) -> dict:
        return asdict(self)


def _fail(operation: str, detail: str) -> SimulationResult:
    return SimulationResult(operation=operation, ok=False, confidence="HIGH",
                            preconditions=[{"name": "resolução de recurso", "ok": False, "detail": detail}],
                            warnings=[detail])


def _preview_write_file(args: dict, ctx) -> SimulationResult:
    from .tools import ToolError
    path = str(args.get("path", ""))
    content = str(args.get("content", ""))
    try:
        p = ctx.resolve(path)
    except ToolError as e:
        return _fail("write_file", str(e))
    if looks_secret(content):
        return SimulationResult(
            operation="write_file", ok=False, confidence="HIGH",
            preconditions=[{"name": "conteúdo sem segredo", "ok": False,
                            "detail": "conteúdo parece conter um segredo — a escrita real recusaria isto"}],
            warnings=["mesma recusa que _write_file aplicaria; simulação nunca chega a tocar o disco"])
    exists = p.exists()
    predicted = ([f"sobrescreve ficheiro existente: {path} ({len(content)} bytes novos)"]
                if exists else [f"cria novo ficheiro: {path} ({len(content)} bytes)"])
    return SimulationResult(
        operation="write_file", ok=True, confidence="HIGH",
        preconditions=[{"name": "caminho dentro do projeto", "ok": True, "detail": str(p)},
                       {"name": "conteúdo sem segredo", "ok": True, "detail": ""}],
        predicted_effects=predicted, affected_resources=[path],
        expected_postconditions=[{"name": "ficheiro existe", "check": "Path.is_file()"},
                                 {"name": "conteúdo escrito", "check": "sha256 do conteúdo == esperado"}],
        uncertainty=["disco real não foi tocado — espaço em disco/permissões só se confirmam na execução real"])


def _preview_delete(args: dict, ctx) -> SimulationResult:
    from .tools import ToolError
    path = str(args.get("path", ""))
    try:
        p = ctx.resolve(path)
    except ToolError as e:
        return _fail("delete", str(e))
    if not p.exists():
        return SimulationResult(
            operation="delete", ok=False, confidence="HIGH",
            preconditions=[{"name": "recurso existe", "ok": False, "detail": f"não existe: {p}"}],
            warnings=["a execução real falharia da mesma forma — simulação poupa o passo"])
    warnings = []
    if p.is_dir():
        entries = sorted(str(c.relative_to(p)) for c in p.rglob("*"))[:50]
        affected = [path] + [f"{path}/{e}" for e in entries]
        warnings.append("directório: sem lixo/trash, apagar não pode ser desfeito automaticamente "
                        "(NON_TRANSACTIONAL — ver classify_transaction)")
        predicted = [f"apaga directório {path} e {len(entries)}+ entrada(s)"]
    else:
        affected = [path]
        predicted = [f"apaga ficheiro {path} ({p.stat().st_size} bytes)"]
    return SimulationResult(
        operation="delete", ok=True, confidence="HIGH",
        preconditions=[{"name": "recurso existe", "ok": True, "detail": str(p)}],
        predicted_effects=predicted, affected_resources=affected,
        expected_postconditions=[{"name": "já não existe", "check": "not Path.exists()"}],
        uncertainty=["irreversível salvo compensação de melhor esforço (ver TransactionClass)"],
        warnings=warnings)


def _preview_run(args: dict, ctx) -> SimulationResult:
    from .tools import classify_command, _WRITE_REDIRECT, _WRITE_COMMAND
    cmd = str(args.get("command", ""))
    risk = classify_command(cmd)
    warnings = []
    if _WRITE_REDIRECT.search(cmd) or _WRITE_COMMAND.search(cmd):
        warnings.append("comando parece escrever no filesystem (redirect/tee/cp/mv/…)")
    return SimulationResult(
        operation="run", ok=True, confidence="LOW",
        preconditions=[{"name": "classificação estática", "ok": True, "detail": risk.value}],
        predicted_effects=[f"comando NÃO executado — classificação estática: {risk.value}"],
        affected_resources=[], risk=risk.value,
        expected_postconditions=[{"name": "código de saída", "check": "returncode == 0"}],
        uncertainty=["sintaxe não validada por um shell real (sem execução)",
                    "efeitos reais desconhecidos até execução — comando shell arbitrário"],
        warnings=warnings)


def _redact(value):
    """Redacção recursiva (missão M18, secção PRIVACY/SECRETS) — os previews
    ecoam caminhos/comandos CRUS (precisam deles para resolver recursos
    reais), por isso o resultado inteiro passa por aqui antes de ficar
    visível em step.simulation/logs/checkpoint. Mesmo princípio de
    `AgentRuntime._safe_args()`, aplicado a uma estrutura aninhada em vez de
    um dict raso."""
    if isinstance(value, str):
        return redact_secrets(value)
    if isinstance(value, list):
        return [_redact(v) for v in value]
    if isinstance(value, dict):
        return {k: _redact(v) for k, v in value.items()}
    return value


def simulate_step(spec, args: dict, ctx) -> SimulationResult:
    """Despacha para o preview REAL da tool (agent/tools.py::ToolSpec.preview),
    nunca para texto livre do LLM. Sem preview declarado -> `unsupported=True`,
    nunca bloqueia a execução sozinho (falta de simulação != falta de
    autorização; a policy continua a decidir)."""
    if spec.preview is None:
        return SimulationResult(
            operation=spec.name, ok=True, unsupported=True, confidence="LOW",
            uncertainty=["nenhuma simulação disponível para esta tool"],
            warnings=["sem preview declarado — só a policy protege este passo"])
    try:
        result = spec.preview(args, ctx)
    except Exception as e:  # noqa: BLE001 - uma simulação nunca deve derrubar o loop de execução
        # mesma garantia de redacção do caminho feliz: a mensagem da excepção
        # pode ecoar args crus (caminho/conteúdo) de um preview futuro mais
        # complexo — nunca confiar que uma excepção é sempre "segura".
        return _fail(spec.name, redact_secrets(f"{type(e).__name__}: {e}"))
    result.risk = result.risk or getattr(spec, "risk_level", RiskLevel.SAFE_WRITE).value
    redacted = _redact(result.to_dict())
    return SimulationResult(**redacted)


# ---------------------------------------------------------------------------
# Decisão de rehearsal — cascata categórica, NUNCA um único limiar numérico
# ---------------------------------------------------------------------------
REHEARSAL_NONE = "NONE"
REHEARSAL_SIMULATE = "SIMULATE"
REHEARSAL_UNSUPPORTED = "UNSUPPORTED"


def decide_rehearsal(effect: EffectClass, transaction: TransactionClass, *,
                     consecutive_failures: int = 0, has_preview: bool) -> str:
    """Assinatura aceita 4 sinais para permitir diferenciação futura sem
    quebrar chamadores (`transaction`/`consecutive_failures` já passados por
    runtime.py/testes) — hoje só `effect`/`has_preview` discriminam o
    resultado: nenhuma combinação de `transaction`/`consecutive_failures`
    observada até agora justificou uma 4ª categoria sem inventar
    comportamento não testado (documentado, não escondido — ver LIMITATIONS).
    Nunca "novelty"/"skill history"/"task impact" — este tool surface
    (agent/tools.py FROZEN CORE) não tem sinal fiável para essas dimensões
    sem inventar um segundo mecanismo de histórico."""
    if effect == EffectClass.NO_SIDE_EFFECT:
        return REHEARSAL_NONE
    if not has_preview:
        return REHEARSAL_UNSUPPORTED
    return REHEARSAL_SIMULATE


# ---------------------------------------------------------------------------
# Transação — bookkeeping local ao Step, nunca uma cópia de estado inteiro
# ---------------------------------------------------------------------------
def prepare_transaction(step, simulation: SimulationResult, transaction: TransactionClass, *,
                        spec, args: dict, ctx) -> dict:
    """Preenche step.transaction ANTES da execução real. `previous_content`
    só é guardado quando `classify_transaction()` já garantiu que é pequeno,
    legível e sem segredo (COMPENSATION_MAX_CHARS) — nunca uma cópia
    arbitrária de estado."""
    txn = {
        "class": transaction.value, "prepared": True, "committed": None,
        "verification": None, "rollback_status": "", "mode": ExecutionMode.PREVIEW.value,
        "rollback_available": transaction == TransactionClass.REVERSIBLE,
        "compensation_available": transaction == TransactionClass.COMPENSATABLE,
        "previous_content_hash": "", "previous_content": "",
    }
    if transaction == TransactionClass.COMPENSATABLE and spec.name in ("write_file", "delete"):
        from .tools import ToolError
        try:
            p = ctx.resolve(str(args.get("path", "")))
            prev = _small_readable_text(p, ctx)
            if prev is not None:
                txn["previous_content"] = prev
                txn["previous_content_hash"] = hashlib.sha256(prev.encode()).hexdigest()[:16]
        except ToolError:
            pass
    return txn


_VERIFIERS = {"write_file": "_verify_write_file", "delete": "_verify_delete"}


def verify_postconditions(spec, args: dict, ctx, *, executed_ok: bool) -> dict:
    """Verificação DETERMINÍSTICA pós-execução — nunca assume que `ok=True`
    do tool.run() já prova a pós-condição (podem divergir: um `write_file`
    pode devolver ok=True e o ficheiro ter sido apagado por outra coisa um
    instante depois; é raro mas é exactamente o que esta função existe para
    apanhar)."""
    if spec.postcondition_verifier is None:
        return {"ok": executed_ok, "detail": "sem verificador dedicado — assume o resultado da própria tool"}
    try:
        return spec.postcondition_verifier(args, ctx)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "detail": f"{type(e).__name__}: {e}"}


def mark_committed(step, spec, args: dict, ctx, *, executed_ok: bool) -> None:
    """Chamado depois de spec.run() real. Nunca sobre um passo sem
    step.transaction (transações são só para REVERSIBLE/COMPENSATABLE)."""
    if not step.transaction:
        return
    step.transaction["committed"] = bool(executed_ok)
    step.transaction["mode"] = ExecutionMode.REAL.value    # spec.run() correu de facto
    step.transaction["verification"] = verify_postconditions(spec, args, ctx, executed_ok=executed_ok)


# ---------------------------------------------------------------------------
# Missão M36.3a: efeito de um passo interrompido
# ---------------------------------------------------------------------------
EFFECT_APPLIED = "APPLIED"
EFFECT_NOT_APPLIED = "NOT_APPLIED"
EFFECT_PARTIAL = "PARTIAL"
EFFECT_UNKNOWN = "UNKNOWN"

_REDIGIDO = "«[redigido]»"


def _hash_actual(p) -> str:
    """Mesma convenção de `prepare_transaction()` (sha256[:16] do texto), para
    que os dois hashes sejam comparáveis. "" quando não há texto legível."""
    try:
        if not p.is_file() or p.stat().st_size > COMPENSATION_MAX_CHARS:
            return ""
        return hashlib.sha256(p.read_text(errors="replace").encode()).hexdigest()[:16]
    except OSError:
        return ""


def classify_inflight_effect(step, spec, ctx) -> dict:
    """Um passo encontrado em RUNNING no estado persistido é um passo que
    começou e nunca registou resultado: o processo morreu entre o
    write-ahead e a persistência final. Esta função estabelece, SÓ com os
    verificadores determinísticos de M18 (`postcondition_verifier`) e com o
    que `prepare_transaction()` já guardou (`previous_content_hash`), se o
    efeito chegou a ocorrer. Não decide nada, não compensa, não reexecuta.

    Devolve `{"effect": ..., "detail": ..., "verified_by": ...}`. Na dúvida
    responde APPLIED/UNKNOWN e nunca NOT_APPLIED: o erro caro é reexecutar
    um efeito que já aconteceu, não deixar de reexecutar um que não
    aconteceu (esse é visível no passo seguinte, a duplicação não é).

    A ordem das perguntas importa. `_verify_write_file` só testa existência,
    por isso um `write_file` sobre ficheiro que JÁ existia dá sempre
    pós-condição OK, tenha a escrita ocorrido ou não; o estado anterior
    registado na transação é que desempata, e por isso é consultado
    primeiro."""
    from .tools import ToolError
    args = step.args or {}
    if any(isinstance(v, str) and _REDIGIDO in v for v in args.values()):
        return {"effect": EFFECT_UNKNOWN, "verified_by": "",
                "detail": "argumentos redigidos — o alvo real não é observável a partir do estado"}
    if spec is None:
        return {"effect": EFFECT_UNKNOWN, "verified_by": "",
                "detail": f"tool '{step.tool}' não existe no registo actual"}
    if spec.read_only:
        return {"effect": EFFECT_NOT_APPLIED, "verified_by": "read_only",
                "detail": "tool read-only: nenhum efeito era possível"}
    if spec.postcondition_verifier is None:
        return {"effect": EFFECT_UNKNOWN, "verified_by": "",
                "detail": f"'{step.tool}' não tem verificador de pós-condição determinístico"}
    post = verify_postconditions(spec, args, ctx, executed_ok=False)
    detalhe = str(post.get("detail", ""))[:200]
    txn = step.transaction or {}
    prev_hash = txn.get("previous_content_hash", "")
    if prev_hash:
        try:
            actual = _hash_actual(ctx.resolve(str(args.get("path", ""))))
        except ToolError:
            return {"effect": EFFECT_UNKNOWN, "verified_by": "",
                    "detail": f"alvo irresolúvel a partir dos argumentos persistidos: {detalhe}"}
        if actual and actual == prev_hash:
            return {"effect": EFFECT_NOT_APPLIED, "verified_by": "transaction:previous_content_hash",
                    "detail": "o estado anterior está intacto"}
        if post.get("ok"):
            return {"effect": EFFECT_APPLIED, "verified_by": "transaction+postcondition",
                    "detail": f"estado difere do anterior e a pós-condição verifica: {detalhe}"}
        return {"effect": EFFECT_PARTIAL, "verified_by": "transaction:previous_content_hash",
                "detail": f"estado não é o anterior nem o esperado: {detalhe}"}
    if post.get("ok"):
        return {"effect": EFFECT_APPLIED, "verified_by": "postcondition",
                "detail": f"pós-condição verificada: {detalhe}"}
    if txn.get("class") == TransactionClass.REVERSIBLE.value:
        # REVERSIBLE só é atribuído quando o alvo NÃO existia antes: ausente
        # antes e ausente agora é a única leitura possível.
        return {"effect": EFFECT_NOT_APPLIED, "verified_by": "transaction:REVERSIBLE",
                "detail": f"o alvo era novo e continua ausente: {detalhe}"}
    return {"effect": EFFECT_UNKNOWN, "verified_by": "",
            "detail": f"pós-condição não verifica e não há estado anterior registado: {detalhe}"}


def rollback_transaction(step, *, registry, tctx, policy, autonomy, wd, task, confirm) -> dict:
    """Rollback REAL, nunca automático: passa outra vez por PolicyEngine
    (a MESMA autoridade de qualquer tool call), nunca fabrica sucesso.
    Devolve {"rolled_back": bool, "reason": str, "detail": str}."""
    txn = step.transaction or {}
    cls = txn.get("class")
    if cls not in (TransactionClass.REVERSIBLE.value, TransactionClass.COMPENSATABLE.value):
        return {"rolled_back": False, "reason": f"classe '{cls}' não suporta rollback confiável", "detail": ""}
    if not txn.get("committed"):
        return {"rolled_back": False, "reason": "transação nunca foi committed — nada para reverter", "detail": ""}
    path = str((step.args or {}).get("path", ""))
    if step.tool == "write_file":
        prev = txn.get("previous_content")
        if prev:
            comp_spec, comp_args = registry.get("write_file"), {"path": path, "content": prev}
        else:
            comp_spec, comp_args = registry.get("delete"), {"path": path}
    elif step.tool == "delete":
        prev = txn.get("previous_content")
        if not prev:
            return {"rolled_back": False,
                    "reason": "conteúdo anterior não foi capturado — compensação indisponível", "detail": ""}
        comp_spec, comp_args = registry.get("write_file"), {"path": path, "content": prev}
    else:
        return {"rolled_back": False, "reason": f"tool '{step.tool}' sem mecanismo de rollback conhecido",
                "detail": ""}
    if comp_spec is None:
        return {"rolled_back": False, "reason": "tool de compensação indisponível no registo actual", "detail": ""}
    decision = policy.decide(comp_spec, comp_args, autonomy, wd, task=task)
    if decision.decision == Decision.DENY:
        return {"rolled_back": False, "reason": f"rollback negado pela policy: {decision.reason}", "detail": ""}
    if decision.decision == Decision.CONFIRM:
        from .policy import PolicyResult
        approved = confirm(step, PolicyResult(decision.decision, decision.risk, decision.reason))
        if not approved:
            return {"rolled_back": False, "reason": "rollback não confirmado pelo utilizador", "detail": ""}
    ok, out, err = comp_spec.run(comp_args, tctx)
    step.transaction["rollback_status"] = "ok" if ok else "failed"
    return {"rolled_back": ok, "reason": "" if ok else redact_secrets(err[:200]), "detail": redact_secrets(out[:200])}


# ---------------------------------------------------------------------------
# Matriz de falhas (missão M18) — classificação, nunca um segundo motor de
# recuperação: a RESPOSTA real continua a ser a de agent/execution_controller.py
# (M17, estagnação/replan) — isto só rotula PORQUÊ um passo falhou, para que
# a observabilidade/testes distingam as causas em vez de "exception genérica".
# ---------------------------------------------------------------------------
FAILURE_RESPONSE = {
    "SIMULATION_FAILED": "não executar",
    "PRECONDITION_FAILED": "observar/replanear/parar",
    "POLICY_DENIED": "parar; nunca contornar",
    "CONFIRMATION_REQUIRED": "WAITING_CONFIRMATION",
    "EXECUTION_FAILED_BEFORE_EFFECT": "retry se a policy permitir",
    "EXECUTION_FAILED_UNKNOWN_EFFECT": "observar antes de retry",
    "EXECUTION_PARTIALLY_APPLIED": "observar estado real antes de qualquer compensação",
    "VERIFICATION_FAILED": "classificar; nunca declarar rollback com sucesso automaticamente",
    "ROLLBACK_FAILED": "preservar estado; escalar/falhar em segurança",
    "NON_TRANSACTIONAL_FAILURE": "observar + replanear/escalar",
}


def classify_execution_failure(simulation: Optional[SimulationResult]) -> str:
    """Só cobre o que este módulo consegue de facto observar ANTES da
    execução real (simulação/precondição) — falhas depois disso continuam
    classificadas por agent/execution_controller.py (M17), nunca duplicado."""
    if simulation is None:
        return "EXECUTION_FAILED_UNKNOWN_EFFECT"
    if any(not p.get("ok", True) for p in simulation.preconditions):
        return "PRECONDITION_FAILED"
    return "SIMULATION_FAILED"

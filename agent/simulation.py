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
import locale
import sys
import time
from contextlib import nullcontext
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
    if spec.name in ("doc_write", "sheet_write"):
        try:
            p = ctx.resolve(str(args.get("path", "")))
        except ToolError:
            return TransactionClass.UNKNOWN
        # NOVO: apagar o que foi criado desfaz (verificável por exists()).
        # EXISTENTE: documento binário; o mecanismo de compensação por texto não
        # o restaura — NON_TRANSACTIONAL é a resposta honesta, não COMPENSATABLE.
        return TransactionClass.REVERSIBLE if not p.exists() else TransactionClass.NON_TRANSACTIONAL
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


def _preview_doc_write(args: dict, ctx) -> SimulationResult:
    from .tools import ToolError, _doc_blocks, _xml_clean
    path = str(args.get("path", ""))
    if not path:
        return _fail("doc_write", "doc_write sem `path`: indica o ficheiro .docx a escrever")
    try:
        p = ctx.resolve(path)
    except ToolError as e:
        return _fail("doc_write", str(e))
    if p.suffix.lower() != ".docx":
        return _fail("doc_write", "doc_write só escreve .docx")
    try:
        blocks = _doc_blocks(args)
    except ToolError as e:
        return _fail("doc_write", str(e))
    title = _xml_clean(str(args.get("title", "")).strip())
    if looks_secret("\n".join([title] + [b["text"] for b in blocks])):
        return SimulationResult(
            operation="doc_write", ok=False, confidence="HIGH",
            preconditions=[{"name": "conteúdo sem segredo", "ok": False,
                            "detail": "conteúdo parece conter um segredo — a escrita real recusaria isto"}],
            warnings=["mesma recusa que _doc_write aplicaria; simulação nunca chega a tocar o disco"])
    exists = p.exists()
    predicted = ([f"sobrescreve DOCX existente: {path} ({len(blocks)} blocos)"]
                 if exists else [f"cria DOCX: {path} ({len(blocks)} blocos)"])
    return SimulationResult(
        operation="doc_write", ok=True, confidence="HIGH",
        preconditions=[{"name": "caminho dentro do projeto", "ok": True, "detail": str(p)},
                       {"name": "extensão .docx", "ok": True, "detail": ""},
                       {"name": "conteúdo sem segredo", "ok": True, "detail": ""}],
        predicted_effects=predicted, affected_resources=[path],
        expected_postconditions=[{"name": "ficheiro reabre como DOCX", "check": "docx.Document(p)"},
                                 {"name": "blocos presentes", "check": "texto de cada bloco nos parágrafos"}],
        uncertainty=["disco real não foi tocado — espaço/permissões só se confirmam na execução real"])


def _preview_sheet_write(args: dict, ctx) -> SimulationResult:
    from .tools import ToolError, _sheet_plan
    path = str(args.get("path", ""))
    if not path:
        return _fail("sheet_write", "sheet_write sem `path`: indica o ficheiro .xlsx a escrever")
    try:
        p = ctx.resolve(path)
    except ToolError as e:
        return _fail("sheet_write", str(e))
    if p.suffix.lower() != ".xlsx":
        return _fail("sheet_write", "sheet_write só escreve .xlsx")
    try:
        name, grid = _sheet_plan(args)
    except ToolError as e:
        return _fail("sheet_write", str(e))
    flat = "\n".join([name] + [c for row in grid for c in row if isinstance(c, str)])
    if looks_secret(flat):
        return SimulationResult(
            operation="sheet_write", ok=False, confidence="HIGH",
            preconditions=[{"name": "conteúdo sem segredo", "ok": False,
                            "detail": "conteúdo parece conter um segredo — a escrita real recusaria isto"}],
            warnings=["mesma recusa que _sheet_write aplicaria; simulação nunca chega a tocar o disco"])
    ncols = max((len(r) for r in grid), default=0)
    exists = p.exists()
    predicted = ([f"sobrescreve XLSX existente: {path} (folha '{name}', {len(grid)}x{ncols})"]
                 if exists else [f"cria XLSX: {path} (folha '{name}', {len(grid)}x{ncols})"])
    return SimulationResult(
        operation="sheet_write", ok=True, confidence="HIGH",
        preconditions=[{"name": "caminho dentro do projeto", "ok": True, "detail": str(p)},
                       {"name": "extensão .xlsx", "ok": True, "detail": ""},
                       {"name": "conteúdo sem segredo", "ok": True, "detail": ""}],
        predicted_effects=predicted, affected_resources=[path],
        expected_postconditions=[{"name": "ficheiro reabre como XLSX", "check": "openpyxl.load_workbook(p)"},
                                 {"name": "células conferem", "check": "grelha reaberta == grelha pedida"},
                                 {"name": "sem fórmula injectada", "check": "células-gatilho com data_type != 'f'"}],
        uncertainty=["disco real não foi tocado — espaço/permissões só se confirmam na execução real"])


def _preview_run(args: dict, ctx) -> SimulationResult:
    from .tools import classify_command, _escreve
    cmd = str(args.get("command", ""))
    risk = classify_command(cmd)
    warnings = []
    if _escreve(cmd):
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
    if spec.name == "write_file":
        txn.update(_write_identity(args, ctx, transaction))
    return txn


# ---------------------------------------------------------------------------
# M37.1 (CE-1/CE-2): identidade de conteúdo por bytes, sem guardar conteúdo.
# `previous_content_hash` só existe para texto pequeno e sem segredo (é o
# hash de `previous_content`, que a compensação precisa de guardar). Para
# atribuir um efeito em voo não é preciso guardar nada, só comparar: o hash
# do que ESTE passo ia escrever e o hash, em bytes, do que lá estava.
# ---------------------------------------------------------------------------
# O anterior só tem hash se for lido inteiro, passar o filtro de segredos e
# ser esses MESMOS bytes a ir para o hash (um hash persistido de um segredo é
# atacável por dicionário quando o resto do ficheiro é conhecido). Acima do
# limite não há hash anterior: o anterior intacto deixa de provar
# NOT_APPLIED e só o conteúdo pretendido atribui (UNKNOWN no resto).
PREVIOUS_HASH_MAX_BYTES = 1024 * 1024
# Marca a transacção como M37.1 mesmo quando nenhum hash pôde ser guardado
# (pretendido com segredo, anterior grande ou com segredo): sem ela a
# reconciliação cairia na leitura antiga e atribuiria APPLIED por existência.
EFFECT_IDENTITY_VERSION = 1


def _sha256_file(p, max_bytes: int) -> Optional[str]:
    try:
        if not p.is_file() or p.stat().st_size > max_bytes:
            return None
        h = hashlib.sha256()
        with p.open("rb") as f:
            for bloco in iter(lambda: f.read(1 << 20), b""):
                h.update(bloco)
        return h.hexdigest()
    except OSError:
        return None


def _intended_write_bytes(args: dict) -> Optional[bytes]:
    """Os bytes que `tools._write_file` escreve: `Path.write_text(content)`
    sem encoding explícito, ou seja o encoding "locale" de `io` (UTF-8 em
    UTF-8 mode, senão `locale.getencoding()`), sem tradução de newline em
    POSIX. Conteúdo com segredo é recusado pela tool antes do disco e chega
    redigido ao estado persistido: não há hash a guardar."""
    content = args.get("content")
    if not isinstance(content, str) or looks_secret(content):
        return None
    enc = "utf-8" if sys.flags.utf8_mode else locale.getencoding()
    try:
        return content.encode(enc)
    except (UnicodeEncodeError, LookupError):
        return None


def _write_identity(args: dict, ctx, transaction: TransactionClass) -> dict:
    from .tools import ToolError
    out = {"effect_identity": EFFECT_IDENTITY_VERSION}
    pretendido = _intended_write_bytes(args)
    if pretendido is not None:
        out["intended_sha256"] = hashlib.sha256(pretendido).hexdigest()
        out["intended_size"] = len(pretendido)
    if transaction == TransactionClass.COMPENSATABLE:
        try:
            p = ctx.resolve(str(args.get("path", "")))
        except ToolError:
            return out
        try:
            if not p.is_file() or p.stat().st_size > PREVIOUS_HASH_MAX_BYTES:
                return out
            dados = p.read_bytes()
        except OSError:
            return out
        if len(dados) <= PREVIOUS_HASH_MAX_BYTES and not looks_secret(dados.decode("utf-8", errors="replace")):
            out["previous_sha256"] = hashlib.sha256(dados).hexdigest()
    return out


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
    if step.tool == "write_file" and txn.get("effect_identity"):
        return _classify_write_by_identity(args, txn, post, detalhe, ctx)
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


def _classify_write_by_identity(args: dict, txn: dict, post: dict, detalhe: str, ctx) -> dict:
    """M37.1: `write_file` com identidade de conteúdo na transacção.

    CE-1: a pós-condição de existência não distingue a escrita DESTE passo da
    de outro escritor do mesmo alvo (outro papel da equipa, processo externo);
    por isso a existência sozinha nunca atribui APPLIED. Só o conteúdo
    pretendido, byte a byte, atribui. CE-2: o hash anterior em bytes vai até
    `PREVIOUS_HASH_MAX_BYTES` (não `COMPENSATION_MAX_CHARS`, aceita binário),
    e sem ele um conteúdo estranho é UNKNOWN, nunca APPLIED por existência.

    APPLIED aqui afirma efeito PRESENTE, não causa: estado igual ao pretendido
    é APPLIED mesmo quando também era o anterior ou foi outro escritor a
    deixá-lo. O estado não distingue essas histórias e repetir seria nulo.
    Sem `intended_sha256` (conteúdo com segredo, que a tool recusa antes do
    disco) nada atribui APPLIED."""
    from .tools import ToolError
    try:
        p = ctx.resolve(str(args.get("path", "")))
    except ToolError:
        return {"effect": EFFECT_UNKNOWN, "verified_by": "",
                "detail": f"alvo irresolúvel a partir dos argumentos persistidos: {detalhe}"}
    tamanho = txn.get("intended_size")
    pretendido = txn.get("intended_sha256", "")
    try:
        mesmo_tamanho = bool(pretendido) and isinstance(tamanho, int) and p.is_file() and p.stat().st_size == tamanho
    except OSError:
        mesmo_tamanho = False
    if mesmo_tamanho and _sha256_file(p, max_bytes=tamanho) == pretendido:
        return {"effect": EFFECT_APPLIED, "verified_by": "transaction:intended_sha256",
                "detail": f"o conteúdo actual é o que este passo ia escrever: {detalhe}"}
    anterior = txn.get("previous_sha256", "")
    if anterior and _sha256_file(p, PREVIOUS_HASH_MAX_BYTES) == anterior:
        return {"effect": EFFECT_NOT_APPLIED, "verified_by": "transaction:previous_content_hash",
                "detail": "o estado anterior está intacto"}
    if not post.get("ok"):
        if txn.get("class") == TransactionClass.REVERSIBLE.value:
            return {"effect": EFFECT_NOT_APPLIED, "verified_by": "transaction:REVERSIBLE",
                    "detail": f"o alvo era novo e continua ausente: {detalhe}"}
        return {"effect": EFFECT_PARTIAL,
                "verified_by": "transaction:previous_content_hash" if anterior else "transaction:COMPENSATABLE",
                "detail": f"o alvo existia e já não existe: {detalhe}"}
    return {"effect": EFFECT_UNKNOWN, "verified_by": "transaction:effect_identity",
            "detail": ("o conteúdo actual não é o que este passo ia escrever"
                       + (" nem o anterior" if anterior else ", e o anterior não tem hash")
                       + f" — outro escritor ou escrita incompleta, efeito não atribuível: {detalhe}")}


def rollback_transaction(step, *, registry, tctx, policy, autonomy, wd, task, confirm,
                         scope=None, mission=None, persist=None, target_lock=None) -> dict:
    """Rollback REAL, nunca automático: passa outra vez por PolicyEngine
    (a MESMA autoridade de qualquer tool call), nunca fabrica sucesso.
    Devolve {"rolled_back": bool, "reason": str, "detail": str}.

    M36.4: a compensação é um efeito como outro qualquer e fica no MESMO
    registo durável do passo (`step.transaction`), sem ledger novo. Antes de
    correr, `transaction["rollback"]` é escrito em RUNNING com o estado
    esperado e persistido (`persist`, o `TaskStore.save` da task); depois, o
    estado real é observado e só um estado igual ao esperado dá CONFIRMED.
    O `ok` da tool de compensação não chega: sem observação, é UNVERIFIED.
    Um SIGKILL entre as duas gravações deixa RUNNING no disco, e
    `reconcile_rollback()` decide pela observação, nunca pela intenção."""
    txn = step.transaction or {}
    cls = txn.get("class")
    if cls not in (TransactionClass.REVERSIBLE.value, TransactionClass.COMPENSATABLE.value):
        return {"rolled_back": False, "reason": f"classe '{cls}' não suporta rollback confiável", "detail": ""}
    if not txn.get("committed"):
        return {"rolled_back": False, "reason": "transação nunca foi committed — nada para reverter", "detail": ""}
    path = str((step.args or {}).get("path", ""))
    prev = txn.get("previous_content")
    # O anterior só conta como capturado com o hash ao lado: `prepare_transaction`
    # grava os dois juntos, e "" é um anterior válido (ficheiro vazio).
    capturado = isinstance(prev, str) and bool(txn.get("previous_content_hash"))
    if step.tool == "write_file":
        if capturado:
            comp_spec, comp_args = registry.get("write_file"), {"path": path, "content": prev}
            esperado = {"sha16": txn["previous_content_hash"]}
        elif cls == TransactionClass.REVERSIBLE.value:
            comp_spec, comp_args = registry.get("delete"), {"path": path}
            esperado = {"absent": True}
        else:
            # COMPENSATABLE sem anterior capturado (grande, binário, secreto):
            # apagar destruía o ficheiro e não repunha nada.
            return {"rolled_back": False,
                    "reason": "conteúdo anterior não foi capturado — compensação indisponível", "detail": ""}
    elif step.tool == "delete":
        if not capturado:
            return {"rolled_back": False,
                    "reason": "conteúdo anterior não foi capturado — compensação indisponível", "detail": ""}
        comp_spec, comp_args = registry.get("write_file"), {"path": path, "content": prev}
        esperado = {"sha16": txn["previous_content_hash"]}
    else:
        return {"rolled_back": False, "reason": f"tool '{step.tool}' sem mecanismo de rollback conhecido",
                "detail": ""}
    if comp_spec is None:
        return {"rolled_back": False, "reason": "tool de compensação indisponível no registo actual", "detail": ""}
    decision = policy.decide(comp_spec, comp_args, autonomy, wd, task=task)
    # L3: a compensação passa pelo MESMO gate de scope que qualquer operação. Uma
    # reversão fora do scope autorizado não corre em silêncio — fica por fazer e é
    # reportada (o operador decide com nova autorização).
    if scope is not None:
        from . import authorization
        sg = authorization.scope_gate(scope, decision, comp_spec, comp_args, wd, task)
        if sg.status == authorization.OUT_OF_SCOPE:
            return {"rolled_back": False,
                    "reason": f"compensação fora do scope autorizado: {sg.reason}", "detail": ""}
        decision = sg.decision
    # e pelo mission gate: uma compensação com tool fora da allow-list (ex.:
    # `delete`) ou com a missão expirada não corre (sec-review 2026-10-08)
    if mission is not None:
        from . import missions
        mg = missions.mission_gate(mission, decision, comp_spec, comp_args)
        if mg.status == missions.OUT_OF_MISSION:
            return {"rolled_back": False,
                    "reason": f"compensação fora da missão: {mg.reason}", "detail": ""}
        decision = mg.decision
    if decision.decision == Decision.DENY:
        return {"rolled_back": False, "reason": f"rollback negado pela policy: {decision.reason}", "detail": ""}
    if decision.decision == Decision.CONFIRM:
        from .policy import PolicyResult
        approved = confirm(step, PolicyResult(decision.decision, decision.risk, decision.reason,
                                                  human_only=decision.human_only))
        if not approved:
            return {"rolled_back": False, "reason": "rollback não confirmado pelo utilizador", "detail": ""}
    # M37.3: `target_lock` (o effect lock do alvo) só entra depois da
    # confirmação: um humano nunca segura o alvo de outro escritor.
    with (target_lock() if target_lock else nullcontext()):
        step.transaction["rollback"] = {"status": ROLLBACK_RUNNING, "tool": comp_spec.name,
                                        "expected": esperado, "started_at": round(time.time(), 3)}
        step.transaction["rollback_status"] = "pending"
        if persist:
            persist()                      # write-ahead: a intenção sobrevive ao SIGKILL
        ok, out, err = comp_spec.run(comp_args, tctx)
        observado, detalhe = _observe_expected(esperado, path, tctx)
        if observado:
            estado, verified_by = ROLLBACK_CONFIRMED, "observed_state"
        else:
            estado, verified_by = (ROLLBACK_UNVERIFIED if ok else ROLLBACK_FAILED), ""
        _close_rollback(step, estado, verified_by, detalhe)
        if persist:
            persist()
    motivo = "" if observado else redact_secrets(
        (err if not ok else f"compensação sem prova: {detalhe}")[:200])
    return {"rolled_back": observado, "reason": motivo, "detail": redact_secrets(out[:200])}


ROLLBACK_RUNNING = "RUNNING"
ROLLBACK_CONFIRMED = "CONFIRMED"
ROLLBACK_UNVERIFIED = "UNVERIFIED"     # a tool disse ok, o estado não o confirma
ROLLBACK_FAILED = "FAILED"
ROLLBACK_UNKNOWN = "UNKNOWN"           # interrompido e o estado não prova nada
_ROLLBACK_STATUS = {ROLLBACK_CONFIRMED: "ok", ROLLBACK_UNVERIFIED: "unverified",
                    ROLLBACK_FAILED: "failed", ROLLBACK_UNKNOWN: "unknown"}


def _observe_expected(esperado: dict, path: str, ctx) -> tuple[bool, str]:
    """O estado real do alvo é o estado anterior à transacção? Mesmas medidas
    de `prepare_transaction` (ausência; sha256[:16] do texto)."""
    from .tools import ToolError
    try:
        p = ctx.resolve(path)
    except ToolError as e:
        return False, f"alvo irresolúvel: {e}"[:200]
    if esperado.get("absent"):
        return (not p.exists()), ("alvo ausente" if not p.exists() else "alvo ainda existe")
    actual = _hash_actual(p)
    if actual and actual == esperado.get("sha16"):
        return True, "conteúdo igual ao anterior"
    return False, "conteúdo difere do anterior" if p.exists() else "alvo ausente"


def _close_rollback(step, estado: str, verified_by: str, detalhe: str) -> None:
    rb = step.transaction["rollback"]
    rb.update({"status": estado, "verified_by": verified_by, "detail": detalhe[:200],
               "finished_at": round(time.time(), 3)})
    step.transaction["rollback_status"] = _ROLLBACK_STATUS[estado]


def reconcile_rollback(step, ctx) -> Optional[dict]:
    """M36.4: uma compensação encontrada em RUNNING no estado persistido foi
    interrompida entre o write-ahead e o registo do resultado. Não se repete
    (repetir é um segundo efeito, com a mesma incerteza) e não se afirma: o
    estado do alvo é observado, e só o estado anterior prova o rollback.
    Qualquer outra leitura é UNKNOWN, nunca `ok`. Devolve o registo fechado, ou
    None quando não havia compensação em voo."""
    rb = (step.transaction or {}).get("rollback")
    if not isinstance(rb, dict) or rb.get("status") != ROLLBACK_RUNNING:
        return None
    esperado = rb.get("expected") if isinstance(rb.get("expected"), dict) else {}
    observado, detalhe = (_observe_expected(esperado, str((step.args or {}).get("path", "")), ctx)
                          if esperado else (False, "estado esperado não registado"))
    _close_rollback(step, ROLLBACK_CONFIRMED if observado else ROLLBACK_UNKNOWN,
                    "recovery:observed_state" if observado else "",
                    f"compensação interrompida; {detalhe}")
    rb["inflight"] = True
    return rb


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

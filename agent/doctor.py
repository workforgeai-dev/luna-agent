"""`ai doctor` — diagnóstico e auto-repair da plataforma (missão §17/§18).

Verifica, sem fugir ao local-first:
  LLM        → endpoint OpenAI-compatible acessível? (health)
  EMBED      → bge-m3 local responde?
  QDRANT     → colecção KB existe? serviços de retrieval?
  SPARSE/RERANK → serviços auxiliares?
    TUNEL
    MCP        → registry válido? servidores arrancam?
  CONFIG     → caminhos de estado, permissões de escrita
  WORKSPACE  → workspaces de projeto corrompidos? índices de artefactos legíveis?
  TASKS      → checkpoints/tasks JSON corrompidos?

Cada diagnóstico devolve: estado (OK/WARN/FAIL), detalhe, e quando aplicável uma
reparação proposta. Reparação automática (--fix) SÓ para operações seguras e
locais: renomear tasks JSON corrompidas para *.corrupt (nunca apaga) e
desactivar servidores MCP que não arrancam. Nada é apagado sem autorização
explícita (--fix).
"""
from __future__ import annotations

import json
import sys
import time
import urllib.request
import urllib.error
from dataclasses import dataclass
from pathlib import Path

_TTY = sys.stdout.isatty()
def _c(code, s): return f"\033[{code}m{s}\033[0m" if _TTY else s
GRN = lambda s: _c("32", s); RED = lambda s: _c("31", s); YEL = lambda s: _c("33", s)
DIM = lambda s: _c("2", s); BOLD = lambda s: _c("1", s)

OK, WARN, FAIL = "OK", "WARN", "FAIL"


@dataclass
class Check:
    name: str
    state: str          # OK | WARN | FAIL
    detail: str
    fix: str = ""       # descrição da reparação proposta (se houver)
    fix_fn: str = ""    # id da reparação (corrida só com --fix)


def _http(url: str, timeout: float = 3.0) -> dict:
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return json.loads(r.read().decode())


def _http_ok(url: str, timeout: float = 3.0) -> bool:
    """Verifica só HTTP 200, sem exigir corpo JSON — rag-rerank/rag-sparse
    respondem texto simples 'ok', não JSON (json.loads() rebentava e dava
    falso WARN com o serviço saudável)."""
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return 200 <= r.status < 300


def _check_tunel(config) -> Check:
    """Túnel UM790: componente auxiliar — WARN, nunca FAIL (a plataforma
    degrada de forma controlada sem ele: denso puro, sem rerank neural)."""
    url = getattr(config, "qdrant_url", "")
    if not url:
        return Check("TUNEL", OK, "sem túnel configurado (KB 100% local)")
    try:
        _http(f"{url}/collections", timeout=2)
        return Check("TUNEL", OK, f"túnel/KB acessível em {url}")
    except Exception:  # noqa: BLE001
        return Check("TUNEL", WARN, f"UM790 inalcançável ({url}) — degradação "
                     "controlada (denso puro). Recuperar: um790 tunnel")


def installed_models(config, timeout: float = 4.0) -> list[str]:
    """Nomes de modelos instalados no Ollama local AGORA (missão M11: fonte de
    'available' para o World Model, distinto de 'capable' do MODEL-CATALOG).
    Mesmo endpoint `/api/tags` que o check LLM abaixo consulta — chamador
    (agent/world.py::snapshot()) faz uma SEGUNDA requisição HTTP própria em
    vez de reaproveitar a lista já obtida por run_checks() (o check LLM só
    guarda um `detail` de texto truncado a 6 nomes, não a lista completa).
    Duplicação aceite: limitada pelo TTL do World Model, não por pergunta —
    nunca levanta em caso de falha (lista vazia; chamador decide o que fazer
    com 'sem dados')."""
    base = config.llm_endpoint.split("/v1/")[0]
    try:
        d = _http(f"{base}/api/tags", timeout=timeout)
        return [m.get("name", "") for m in d.get("models", [])]
    except Exception:  # noqa: BLE001
        return []


def resident_models(config, timeout: float = 2.0) -> "dict | None":
    """Modelos RESIDENTES no Ollama local agora (`/api/ps`) -> {nome: GiB}.
    L4.2: um modelo residente não precisa de memória nova nem paga arranque a
    frio, e o Ollama liberta residentes ociosos para carregar outro (medido
    2026-10-02: experiments/l4_2_placement/eviction_2026-10-02.txt). None = sem
    leitura (nunca inventa que nada está carregado)."""
    base = config.llm_endpoint.split("/v1/")[0]
    try:
        d = _http(f"{base}/api/ps", timeout=timeout)
        return {m.get("name", ""): float(m.get("size", 0) or 0) / 1024 ** 3
                for m in d.get("models", [])}
    except Exception:  # noqa: BLE001
        return None


def run_checks(config, fix: bool = False) -> list[Check]:
    """fix=True aplica as reparações seguras marcadas fix_fn abaixo (MCP,
    TASKS) — o mesmo --fix cobre as duas, não há um segundo flag por check."""
    checks: list[Check] = []

    # --- LLM (Ollama local) -------------------------------------------------
    base = config.llm_endpoint.split("/v1/")[0]
    try:
        d = _http(f"{base}/api/tags", timeout=4)
        models = [m.get("name", "") for m in d.get("models", [])]
        checks.append(Check("LLM", OK, f"{base} · {len(models)} modelos: "
                            + ", ".join(models[:6]) + ("…" if len(models) > 6 else "")))
        # modelos configurados existem?
        cfg_models = {config.model_general: "general", config.model_vision: "vision",
                      config.model_security: "security"}
        missing = [f"{name} ({slot})" for name, slot in cfg_models.items()
                   if name and not any(name.split(":")[0] in m for m in models)]
        if missing:
            checks.append(Check("MODELOS", WARN, "configurados mas não instalados: "
                                + ", ".join(missing),
                                fix=f"ollama pull <modelo>", fix_fn="pull"))
        else:
            checks.append(Check("MODELOS", OK, "todos os modelos configurados instalados"))
    except Exception as e:  # noqa: BLE001
        checks.append(Check("LLM", FAIL, f"{base} inacessível: {e}",
                            fix="verificar serviço: systemctl status ollama", fix_fn=""))

    # --- Embeddings ----------------------------------------------------------
    try:
        _http(config.embed_endpoint.replace("/api/embed", "/api/tags"), timeout=3)
        checks.append(Check("EMBED", OK, config.embed_model))
    except Exception as e:  # noqa: BLE001
        checks.append(Check("EMBED", FAIL, f"bge-m3 indisponível: {e}"))

    # --- Qdrant / sparse / rerank (UM790 via túnel) ---------------------------
    rag_up = False
    try:
        d = _http(f"{config.qdrant_url}/collections", timeout=3)
        cols = [c.get("name") for c in d.get("result", {}).get("collections", [])]
        rag_up = True
        have = config.rag_collection in cols
        checks.append(Check("QDRANT", OK if have else WARN,
                            f"{len(cols)} colecções" + ("" if have else
                            f" · '{config.rag_collection}' não existe ainda")))
    except Exception as e:  # noqa: BLE001
        checks.append(Check("QDRANT", WARN,
                            f"indisponível ({config.qdrant_url}) — RAG degrada para vazio "
                            f"(abrir túnel: um790 tunnel)"))
    for label, url in (("SPARSE", config.sparse_url), ("RERANK", config.rerank_url)):
        try:
            _http_ok(url, timeout=2)
            checks.append(Check(label, OK, url))
        except Exception:  # noqa: BLE001
            if rag_up:
                checks.append(Check(label, WARN, f"indisponível ({url}) — RAG fica só denso"))
            else:
                checks.append(Check(label, OK, f"não necessário agora ({url} — RAG offline)"))

    # --- Estado local --------------------------------------------------------
    try:
        for p in (config.tasks_dir, config.logs_dir, config.checkpoints_dir,
                  config.documents_dir, config.projects_dir):
            p.mkdir(parents=True, exist_ok=True)
        probe = config.state_root / ".doctor-probe"
        probe.write_text("ok")
        probe.unlink()
        checks.append(Check("ESTADO", OK, str(config.state_root)))
    except OSError as e:
        checks.append(Check("ESTADO", FAIL, f"state_root não é gravável: {e}"))

    # --- Isolamento de execução (P0-B) ---------------------------------------
    try:
        from . import tools
        if tools._sandbox_disponivel():
            checks.append(Check("SANDBOX", OK, tools._sandbox_reason()))
        else:
            checks.append(Check("SANDBOX", FAIL,
                                f"{tools._sandbox_reason()} — run/sectools/validação "
                                f"recusam execução (fail-closed)"))
    except Exception as e:  # noqa: BLE001
        checks.append(Check("SANDBOX", FAIL, f"probe de isolamento indisponível: {e}"))

    # --- Tasks/checkpoints corrompidos ---------------------------------------
    corrupt = []
    for d in (config.tasks_dir, config.archive_dir):
        for f in d.glob("*.json"):
            try:
                json.loads(f.read_text())
            except (ValueError, OSError):
                corrupt.append(f)
    if corrupt:
        if fix:
            for f in corrupt:
                f.rename(f.with_suffix(".json.corrupt"))
            checks.append(Check("TASKS", WARN,
                                f"{len(corrupt)} ficheiro(s) JSON corrompido(s) RENOMEADOS (--fix): "
                                + ", ".join(c.name for c in corrupt[:4])))
        else:
            checks.append(Check("TASKS", WARN, f"{len(corrupt)} ficheiro(s) JSON corrompido(s): "
                                + ", ".join(c.name for c in corrupt[:4]),
                                fix="renomear para *.corrupt (não apaga)", fix_fn="corrupt"))
    else:
        checks.append(Check("TASKS", OK, "todos os JSON de tasks legíveis"))

    # --- Ferramentas de segurança do host (sectools, missão M-A) --------------
    if getattr(config, "sectools_enabled", False):
        try:
            from .sectools import sectool_status
            present, missing = sectool_status()
            if present:
                caps = sorted({p["capability"] for p in present})
                checks.append(Check("SECTOOLS", OK,
                                    f"{len(present)} ferramentas registadas ({', '.join(caps)})"
                                    + ("; ausentes: " + ", ".join(missing) if missing else "")))
            else:
                checks.append(Check("SECTOOLS", WARN,
                                    "nenhuma ferramenta de segurança do host presente"))
        except Exception as e:  # noqa: BLE001
            checks.append(Check("SECTOOLS", WARN, f"inventário sectools indisponível: {e}"))

    # --- MCP -----------------------------------------------------------------
    if config.mcp_enabled:
        try:
            from .mcp import McpRegistry
            reg = McpRegistry(Path(config.mcp_registry_path))
            servers = reg.enabled()
            broken = []
            for s in servers:
                if not s.command:
                    broken.append((s.id, "sem command"))
                    continue
                import shutil
                exe = shutil.which(s.command[0])
                if exe is None:
                    broken.append((s.id, f"executável não encontrado: {s.command[0]}"))
                else:
                    # arranque real (startup handhsake) é testado por `ai mcp health`
                    pass
            if broken:
                if fix:
                    from .mcp import McpRegistry as _R
                    data = json.loads(Path(config.mcp_registry_path).read_text())
                    for sid, _why in broken:
                        if sid in data.get("servers", {}):
                            data["servers"][sid]["enabled"] = False
                    tmp = Path(config.mcp_registry_path).with_suffix(".json.tmp")
                    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1))
                    tmp.replace(Path(config.mcp_registry_path))
                    checks.append(Check("MCP", WARN,
                                        "servidores problemáticos DESACTIVADOS (--fix): "
                                        + ", ".join(f"{s} ({w})" for s, w in broken)))
                else:
                    checks.append(Check("MCP", WARN,
                                        "servidores com problema: "
                                        + ", ".join(f"{s} ({w})" for s, w in broken),
                                        fix="desactivar no registry (--fix)", fix_fn="mcp"))
            else:
                checks.append(Check("MCP", OK, f"{len(list(servers))} servidor(es) enabled"))
        except Exception as e:  # noqa: BLE001
            checks.append(Check("MCP", WARN, f"registry não carregável: {e}"))
    else:
        checks.append(Check("MCP", WARN, "MCP desligado (AI_MCP=0)"))

    # --- Túnel UM790 ----------------------------------------------------------
    checks.append(_check_tunel(config))

    # --- Workspaces / índices de artefactos ----------------------------------
    bad_idx = []
    if config.projects_dir.is_dir():
        for wdir in config.projects_dir.iterdir():
            idx = wdir / "artifacts" / "index.json"
            if idx.is_file():
                try:
                    json.loads(idx.read_text())
                except (ValueError, OSError):
                    bad_idx.append(idx)
    if bad_idx:
        checks.append(Check("ARTIFACTS", FAIL, "índices corrompidos: "
                            + ", ".join(str(b) for b in bad_idx[:3])))
    else:
        checks.append(Check("ARTIFACTS", OK, "índices de workspace legíveis"))

    return checks


def capabilities(checks: list[Check], config, installed: list[str]) -> list[tuple[str, str, str]]:
    """Resumo por capacidade (local-first): o que continua a funcionar sem
    Internet/UM790 e o que degrada. Deriva só dos checks já feitos e da lista
    de instalados; nenhuma sonda nova."""
    from .catalog import resolve_models, _norm
    st = {c.name: c.state for c in checks}
    core = "OK" if st.get("LLM") == OK and st.get("ESTADO") == OK else "FAIL"
    remote = "OK" if st.get("TUNEL") == OK else "OFFLINE"
    kb = "OK" if st.get("QDRANT") == OK and st.get("EMBED") == OK else "DEGRADED"
    have = {_norm(n) for n in installed}
    _, sec = resolve_models(config, installed)
    if _norm(config.model_security) in have:
        sec_state, sec_detail = "OK", config.model_security
    elif installed and _norm(sec) in have:
        sec_state, sec_detail = "FALLBACK", f"{config.model_security} em falta → {sec}"
    elif not installed:
        sec_state, sec_detail = "UNAVAILABLE", "Ollama sem resposta: modelos instalados desconhecidos"
    else:
        sec_state, sec_detail = "UNAVAILABLE", f"{config.model_security} em falta, sem alternativa instalada"
    return [
        ("LOCAL CORE", core, "LLM local + estado (ficheiros, shell, dados, documentos)"),
        ("UM790", remote, config.qdrant_url),
        ("RAG", kb, "Qdrant via túnel" if kb == "OK" else "sem Qdrant: retrieval vazio, pedidos documentais não concluem"),
        ("MEMORY", kb, "ai_memory no Qdrant" if kb == "OK" else "sem Qdrant: não grava nem recupera memória"),
        ("SECURITY", sec_state, sec_detail),
    ]


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    do_fix = "--fix" in argv
    argv = [a for a in argv if a != "--fix"]
    # aceitar --json para consumo programático
    as_json = "--json" in argv

    from .config import AgentConfig
    config = AgentConfig().ensure()
    checks = run_checks(config, fix=do_fix)
    n_fail = sum(1 for c in checks if c.state == FAIL)
    verdict = FAIL if n_fail else (WARN if any(c.state == WARN for c in checks) else OK)

    if as_json:
        print(json.dumps([c.__dict__ for c in checks], ensure_ascii=False, indent=1))
        return 0 if verdict != FAIL else 1

    print(BOLD("ai doctor — diagnóstico da plataforma (local)"))
    for c in checks:
        col = {OK: GRN, WARN: YEL, FAIL: RED}[c.state]
        mark = {OK: "✓", WARN: "!", FAIL: "✗"}[c.state]
        print(f"  {col(mark)} {c.name:10} {col(c.state):5} {DIM(c.detail)}")
        if c.fix and not (do_fix and c.fix_fn):
            print(f"      {DIM('→ ' + c.fix)}")
    if do_fix:
        print(DIM("\n--fix: reparações seguras aplicadas (acima, marcadas)."))
    print(BOLD("\ncapacidades"))
    for name, state, detail in capabilities(checks, config, installed_models(config)):
        col = GRN if state == "OK" else (RED if state == "FAIL" else YEL)
        print(f"  {name:14} {col(state):11} {DIM(detail)}")
    print()
    print({OK: GRN("PLATAFORMA SAUDÁVEL"), WARN: YEL("OPERACIONAL COM AVISOS"),
           FAIL: RED("PROBLEMAS CRÍTICOS")}[verdict])
    return 0 if verdict != FAIL else 1


if __name__ == "__main__":
    raise SystemExit(main())

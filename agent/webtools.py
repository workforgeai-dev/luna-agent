"""Ferramentas web da Luna (Objectivo 3), aditivas ao registry como as de media
e as de segurança. Três, e nenhuma esconde outra:

  - `web_search`  — pergunta ao motor local (SearXNG) e devolve a lista de
    resultados (título/URL/motor/excerto), SANITIZADA. Não vai às páginas: é o
    passo de descoberta, para o modelo decidir o que vale a pena abrir.

  - `web_fetch`   — vai buscar UMA URL pela porta endurecida (SSRF, timeout,
    redireccionamentos re-verificados, tecto, allowlist de tipo) e devolve
    título + texto + data de publicação + URL final. O texto sai sanitizado.

  - `research`    — a investigação governada completa: interpreta a pergunta,
    descobre fontes (locais E web), recolhe, extrai afirmações com um extractor
    LLM, cruza fontes, preserva conflitos e devolve uma resposta ANCORADA em
    fontes, com a distinção afirmado/não-verificado/desconhecido que
    research.py garante (uma afirmação só com fontes web UNVERIFIED topa em
    UNCERTAIN; nunca EVIDENCE_SUPPORTED nem FACT).

Todas são EXTERNAL (saem para a rede) e read-only (não escrevem estado local):
ficam gated pela PolicyEngine via `allow_external`, e só são sequer registadas
quando `config.web_enabled`. O conteúdo que devolvem é sempre tratado como DADOS
não confiáveis — sanitizado aqui e, no caso de `research`, re-governado por
research.py. Sem segredos no código.
"""
from __future__ import annotations

import time
import uuid
from typing import Optional

from .contracts import RiskLevel, Task
from .context import default_project_id
from .knowledge import redact_secrets
from . import research as R
from . import webfetch
from . import webresearch
from .tools import ToolContext, ToolSpec, ToolError

_WEB_CAPS = ("RESEARCH",)
# tecto do que volta para o modelo por página/pedido: o modelo recebe uma
# referência citável, não um despejo da página inteira.
_PAGE_TEXT_CAP = 8000
_SNIPPET_CAP = 400


def _clean(text: str, cap: int) -> str:
    """Conteúdo web -> texto citável: marcas de instrução neutralizadas,
    segredos redigidos, capado. A mesma higiene que research.build_source aplica
    às fontes, agora também no que volta directo ao modelo por web_search/fetch."""
    # corta antes de redigir (com folga para um segredo no limite): uma página
    # de 2 MB hostil não passa por `redact_secrets` inteira (sec-review 2026-10-13)
    return redact_secrets(R.sanitise_text(text or "")[:cap * 2])[:cap]


# ---------------------------------------------------------------------------
# web_search
# ---------------------------------------------------------------------------
def _make_web_search(config):
    def _run(args: dict, ctx: ToolContext) -> tuple[bool, str, str]:
        query = str(args.get("query", "")).strip()
        if not 2 <= len(query) <= 200:
            return False, "", "query vazia ou longa demais (2-200)"
        provider = webresearch.make_web_provider(config)
        try:
            hits = provider.search(query)
        except webfetch.WebFetchError as e:
            return False, "", f"motor de pesquisa indisponível: {e}"
        except Exception as e:  # noqa: BLE001
            return False, "", f"pesquisa falhou: {type(e).__name__}: {e}"
        if not hits:
            return True, "(sem resultados)", ""
        lines, structured = [], []
        for i, h in enumerate(hits[: config.web_results], 1):
            url = (h.get("url") or "").strip()
            title = _clean(h.get("title") or "", 200)
            snippet = _clean(h.get("content") or "", _SNIPPET_CAP)
            engine = str(h.get("engine") or "")
            lines.append(f"[{i}] {title}\n    {url}\n    {snippet}"
                         + (f"  ({engine})" if engine else ""))
            structured.append({"rank": i, "url": url, "title": title,
                               "snippet": snippet, "engine": engine})
        ctx.emit("web_search", query=query, results=structured)
        return True, "\n".join(lines), ""
    return _run


# ---------------------------------------------------------------------------
# web_fetch
# ---------------------------------------------------------------------------
def _make_web_fetch(config):
    def _run(args: dict, ctx: ToolContext) -> tuple[bool, str, str]:
        url = str(args.get("url", "")).strip()
        if not url:
            return False, "", "url vazia"
        try:
            page = webfetch.fetch(url, timeout=config.web_timeout,
                                  max_bytes=config.web_max_bytes)
        except webfetch.SsrfError as e:
            return False, "", f"destino recusado (SSRF): {e}"
        except webfetch.WebFetchError as e:
            return False, "", f"recolha falhou: {e}"
        text = _clean(page.text, _PAGE_TEXT_CAP)
        when = (time.strftime("%Y-%m-%d", time.gmtime(page.published_at))
                if page.published_at else "desconhecida")
        header = (f"URL: {page.url}\nTítulo: {_clean(page.title, 200) or '(sem título)'}\n"
                  f"Publicado: {when}\nTipo: {page.content_type}"
                  + (f"\nRedireccionamentos: {len(page.redirects)}" if page.redirects else "")
                  + ("\n(texto truncado ao tecto)" if page.truncated else ""))
        ctx.emit("web_fetch", url=page.url, title=_clean(page.title, 200),
                 published_at=page.published_at, truncated=page.truncated,
                 redirects=page.redirects)
        return True, f"{header}\n\n{text}", ""
    return _run


# ---------------------------------------------------------------------------
# research — ciclo governado completo, resposta ancorada em fontes
# ---------------------------------------------------------------------------
def _fmt_report(o: R.ResearchObjective, rep: R.ResearchReport) -> str:
    L: list[str] = []
    L.append(f"INVESTIGAÇÃO: {rep.question}")
    L.append(f"MODO: {rep.mode}" + ("" if rep.mode == "FULL"
             else "  (nenhum provedor externo activo — o estado actual do mundo "
                  "externo NÃO foi consultado)"))
    L.append(f"ESTADO: {rep.status}  paragem={rep.stop_reason or '-'}  "
             + ("CONFIRMADO" if rep.confirmed else "não confirmado"))
    L.append(f"fontes: {rep.sources_seen} ({rep.sources_new} novas) em "
             f"{rep.clusters} grupo(s) independente(s); {rep.derivative_sources} derivada(s)")

    def _line(c):
        return (f"  [{c['status']}·{c['freshness']}] {c['subject']}: {c['value']}"
                f"  (evidência: {c['evidence']})")

    # Três camadas honestas, pela força real da evidência:
    #   - FIÁVEIS: só com evidência de qualidade (fonte primária/fiável ou
    #     verificação determinística). Uma fonte web UNVERIFIED nunca entra aqui.
    #   - OBSERVADAS EM FONTES WEB: afirmadas por páginas e corroboradas, mas o
    #     tecto de conteúdo não confiável é UNCERTAIN — a contagem de evidência
    #     mostra a corroboração sem a promover a facto.
    #   - SEM APOIO: proposta/inferência/desconhecido, sem fonte que as sustente.
    apoiadas = [c for c in rep.claims if c["status"] in ("FACT", "EVIDENCE_SUPPORTED")]
    observadas = [c for c in rep.claims if c["status"] == "UNCERTAIN" and c["evidence"] >= 1]
    propostas = [c for c in rep.claims
                 if c not in apoiadas and c not in observadas and c["status"] != "CONFLICTING"]
    L.append("\nAFIRMAÇÕES APOIADAS POR FONTES FIÁVEIS:")
    if apoiadas:
        L.extend(_line(c) for c in apoiadas)
    else:
        L.append("  nenhuma — não há resposta fabricada. Nenhuma fonte fiável "
                 "sustenta uma afirmação factual.")
    if observadas:
        L.append("\nOBSERVADAS EM FONTES WEB (não verificadas; conteúdo não "
                 "confiável não ganha mais que isto):")
        L.extend(_line(c) for c in observadas)
    if propostas:
        L.append("\nPROPOSTAS SEM APOIO SUFICIENTE:")
        L.extend(_line(c) for c in propostas)
    if rep.unresolved:
        L.append("\nCONFLITOS (preservados, não arbitrados):")
        for subj in rep.unresolved:
            L.append(f"  {subj}")

    L.append("\nFONTES:")
    srcs = [R.Source.from_dict(s) for s in o.sources.values()]
    if srcs:
        for i, s in enumerate(srcs, 1):
            pub = (time.strftime("%Y-%m-%d", time.gmtime(s.published_at))
                   if s.published_at else "desconhecida")
            rec = time.strftime("%Y-%m-%d", time.gmtime(s.retrieved_at)) if s.retrieved_at else "?"
            L.append(f"  [{i}] {s.canonical}\n      ({s.publisher} · {s.type} · "
                     f"publicado:{pub} · recolhido:{rec} · {s.primacy})")
    else:
        L.append("  nenhuma fonte recolhida.")

    deg = list(rep.notes) + [f"provedor falhou: {e}" for e in rep.provider_errors]
    if deg:
        L.append("\nNOTAS / DEGRADAÇÃO:")
        for n in deg:
            L.append(f"  {n}")
    return "\n".join(L)


def _make_research(config, llm):
    def _run(args: dict, ctx: ToolContext) -> tuple[bool, str, str]:
        question = str(args.get("question", "")).strip()
        project = str(args.get("project", "")).strip() or default_project_id(ctx.working_directory)
        o = R.ResearchObjective(
            research_id=f"tool-{uuid.uuid4().hex[:8]}", question=question,
            project=project, created_at=time.time(), created_by="tool")
        try:
            max_sources = int(args.get("max_sources") or R.Budget().max_sources)
            o.budget = R.Budget(max_sources=max(1, min(max_sources, 25))).to_dict()
            R.validate_objective(o)
        except (R.ResearchError, ValueError, TypeError) as e:
            return False, "", f"pergunta recusada: {e}"
        providers = R.build_providers(config, project_id=project)
        extractor = webresearch.make_llm_extractor(llm, question)
        # Task EFÉMERA em memória: a evidência e os claims do ciclo vivem aqui, não
        # são promovidos a memória governada nem persistidos (o tool é read-only).
        # A promoção continua a ser o caminho explícito de `ai research add/run`.
        task = Task(request=R.research_request(o),
                    working_directory=str(ctx.working_directory), project=project)
        try:
            rep = R.run_cycle(o, config, task=task, providers=providers,
                              extractor=extractor, store=None)
        except R.ResearchError as e:
            return False, "", f"investigação falhou: {e}"
        out = _fmt_report(o, rep)
        ctx.emit("research", research_id=o.research_id, mode=rep.mode,
                 status=rep.status, confirmed=rep.confirmed,
                 claims=rep.claims, unresolved=rep.unresolved,
                 sources=[{"location": s["canonical"], "type": s["type"],
                           "publisher": s["publisher"], "primacy": s["primacy"],
                           "published_at": s["published_at"]}
                          for s in o.sources.values()],
                 provider_errors=rep.provider_errors, notes=rep.notes)
        return True, out, ""
    return _run


# ---------------------------------------------------------------------------
# Registo
# ---------------------------------------------------------------------------
def register_webtools(registry: dict, config, *, llm) -> list[str]:
    """Regista `web_search`, `web_fetch` e `research` quando web está ligado.
    Nunca sobrescreve o core (como register_sectools). Devolve os nomes
    registados — vazio se `config.web_enabled` for falso."""
    if not getattr(config, "web_enabled", False):
        return []
    specs = [
        ToolSpec("web_search",
                 "Pesquisa na web via motor local (SearXNG) e devolve a lista de "
                 "resultados (título, URL, excerto). Não abre as páginas. Read-only, externo.",
                 RiskLevel.EXTERNAL, True, _make_web_search(config),
                 timeout=max(30, int(config.web_timeout) + 10),
                 input_schema={"query": "str"}, idempotent=True, capabilities=_WEB_CAPS),
        ToolSpec("web_fetch",
                 "Vai buscar UMA URL com guarda SSRF/timeout/tecto e devolve título, "
                 "texto e data de publicação. Conteúdo tratado como dados. Read-only, externo.",
                 RiskLevel.EXTERNAL, True, _make_web_fetch(config),
                 timeout=max(30, int(config.web_timeout) + 10),
                 input_schema={"url": "str"}, idempotent=True, capabilities=_WEB_CAPS),
        ToolSpec("research",
                 "Investigação governada: descobre fontes locais e web, recolhe, "
                 "extrai afirmações, cruza fontes, preserva conflitos e devolve uma "
                 "resposta ANCORADA em fontes (distingue afirmado/não-verificado/"
                 "desconhecido; uma fonte web nunca vira facto). Read-only, externo.",
                 RiskLevel.EXTERNAL, True, _make_research(config, llm),
                 timeout=max(120, int(config.web_timeout) * 4),
                 input_schema={"question": "str", "project": "str?", "max_sources": "int?"},
                 idempotent=False, capabilities=_WEB_CAPS),
    ]
    out = []
    for s in specs:
        if s.name in registry:
            continue
        registry[s.name] = s
        out.append(s.name)
    return out

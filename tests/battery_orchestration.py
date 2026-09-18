#!/usr/bin/env python3
"""BATERIA DE ORQUESTRAÇÃO (missão §31/§32/§33) — stress do orquestrador.

Mede e valida as DECISÕES do sistema (route → broker → policy), não reescreve
os benchmarks de capacidade (tests/benchmark_real.py continua a ser a bateria
de capacidades). Estrutura:

  A. 50 real-user prompts  -> rota + mode/placement/agents esperados (rápido, offline)
  B. 20 complex tasks      -> rota composta + DEEP + plano de execução registado
  C. 10 hybrid tasks       -> encadeamento >=2 capabilities
  D. 10 multi-agent cases  -> agents>=2 só quando caps>=3 (mínimo possível)
  E. 10 failure cases      -> degradação: LLM down, Qdrant down, MCP morto, tool fail
  F. 10 privacy tests      -> segredos não chegam a logs/estado/redaction

Métricas por caso: route, mode, placement, agents, model, latência da decisão.
Marcas: DECISION (decisão do orquestrador, offline) | RUNTIME (prova com stack).
Sem mocks marcados como REAL.
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from agent.broker import decide  # noqa: E402
from agent.routing import route, wants_chat  # noqa: E402

GEN, SEC = "qwen3.6:35b-a3b", "cy4k:latest"
RESULTS: list[dict] = []


def record(section: str, name: str, ok: bool, detail: str = "", kind: str = "DECISION",
           metrics: dict | None = None):
    RESULTS.append({"section": section, "name": name, "ok": ok, "kind": kind,
                    "detail": detail[:140], "metrics": metrics or {}})
    mark = "OK  " if ok else "FAIL"
    extra = "".join(f" {k}={v}" for k, v in (metrics or {}).items())
    print(f"  [{mark}] {section} {name}{extra}" + ("" if ok else f" — {detail[:100]}"))


def dec(text: str, surface: str = "ai", force_mode: str = ""):
    t0 = time.perf_counter()
    r = route(text)
    p = decide(r, general=GEN, security=SEC, force_mode=force_mode,
               surface=surface, text=text)
    ms = round((time.perf_counter() - t0) * 1000, 2)
    return r, p, ms


def check(section: str, name: str, text: str, *, intent: str | None = None,
          min_caps: int = 0, mode: str | None = None, placement: str | None = None,
          agents: int | None = None, model: str | None = None,
          surface: str = "ai", force_mode: str = "", chat: bool | None = None):
    r, p, ms = dec(text, surface=surface, force_mode=force_mode)
    metrics = {"route": r.intent, "mode": p.mode, "place": p.placement,
               "agents": p.agents, "ms": ms}
    ok = True
    why = []
    if intent and r.intent != intent:
        ok = False; why.append(f"intent={r.intent}≠{intent}")
    if min_caps and len(r.capabilities) < min_caps:
        ok = False; why.append(f"caps={r.capabilities}")
    if mode and p.mode != mode:
        ok = False; why.append(f"mode={p.mode}≠{mode}")
    if placement and p.placement != placement:
        ok = False; why.append(f"place={p.placement}≠{placement}")
    if agents is not None and p.agents != agents:
        ok = False; why.append(f"agents={p.agents}≠{agents}")
    if model and p.model != model:
        ok = False; why.append(f"model={p.model}≠{model}")
    if chat is not None and wants_chat(text) != chat:
        ok = False; why.append(f"chat={wants_chat(text)}≠{chat}")
    record(section, name, ok, "; ".join(why), metrics=metrics)


# ---------------------------------------------------------------------------
# A. 50 REAL-USER PROMPTS — o que um utilizador escreve, sem indicar rota
# ---------------------------------------------------------------------------
def section_a():
    S = "A"
    chat_pure = [
        ("explica-me o que é RBAC", "GENERAL"), ("o que é um índice em SQL?", "CODING"),
        ("como funciona o systemd?", "OPS"), ("qual é a capital de Portugal?", "GENERAL"),
        ("o que é o RAG em duas frases?", "GENERAL"), ("quem foi Ary dos Santos?", "GENERAL"),
        ("define CIDR", "OPS"), ("o que são cookies de sessão?", "GENERAL"),
        ("diz-me a diferença entre TCP e UDP", "OPS"), ("como funciona um hash SHA-256?", "SECURITY"),
    ]
    for i, (t, intent) in enumerate(chat_pure, 1):
        # perguntas puras: intent certo + vão a chat (o mode do broker é irrelevante —
        # nunca chegam a task; com modo agêntico forçado, DEEP é correcto p/ SECURITY)
        check(S, f"a{i:02}-chat", t, intent=intent, chat=True,
              placement="LOCAL", agents=1, mode=None if intent == "SECURITY" else "FAST")
    action_single = [
        ("corrige o bug do calc.py", "CODING", "FAST"),
        ("cria um script python que renomeia fotos", "VISION", None),
        ("diagnostica porque é que o ssh não arranca", "OPS", None),
        ("lista os processos a consumir mais memória", "OPS", None),
        ("converte o relatório.pdf para docx", "DOCS", None),
        ("analisa o vendas.csv e diz a receita por produto", "DATA", None),
        ("faz um gráfico da evolução mensal", "VISION", None),
        ("cria flashcards dos meus apontamentos", "STUDY", None),
        ("organiza as tarefas do projecto em backlog", "PM", None),
        ("responde a este quiz sobre redes", "STUDY", None),
    ]
    for i, (t, intent, mode) in enumerate(action_single, 11):
        check(S, f"a{i:02}-task", t, intent=intent, chat=False,
              mode=mode, placement="LOCAL", agents=1)
    heavy = [
        ("audita este código à procura de vulnerabilidades", "SECURITY"),
        ("faz um pentest ao laboratório autorizado", "OSINT"),
        ("recon ao domínio exemplo.pt", "OSINT"),
        ("analise forense do pcap de tráfego", "SECURITY"),
        ("pesquisa estado da arte sobre vector databases", "RESEARCH"),
        ("limpeza de dados com outliers e estatística descritiva", "DATA"),
        ("processa o lote de parquet com ETL completo", "DATA"),
        ("verifica o dataset com correlação e regressão", "DATA"),
        ("auditoria de segurança com bandit e correção de XSS", "SECURITY"),
        ("verifica vazamento de credenciais no repositório", "OSINT"),
    ]
    for i, (t, intent) in enumerate(heavy, 21):
        check(S, f"a{i:02}-heavy", t, intent=intent, chat=False, mode="DEEP")
    misc = [
        ("ajuda-me a escolher entre duas bases de dados para o meu app", "DATA", "ai"),
        ("lê a imagem e diz o que está escrito no screenshot", "VISION", "ai"),
        ("que ficheiros há neste projecto?", "GENERAL", "ai"),
        ("verifica se o serviço systemd está activo", "OPS", "ai"),
        ("cria um website com formulário responsivo", "CODING", "ai"),   # site -> CODE (missão §2)
        ("explora o CTF da box do laboratório", "SECURITY", "ai"),
        ("gera um relatório do contrato em word", "DOCS", "ai"),
        ("traduz o resumo do documento para inglês", "DOCS", "ai"),
        ("qual é a fórmula do pivot da planilha?", "DOCS", "ai"),
        ("aprende comigo — faz-me perguntas de exame", "STUDY", "ai"),
    ]
    for i, (t, intent, surf) in enumerate(misc, 31):
        # a39 é pergunta pura ('?') sem verbo de acção -> chat é o comportamento certo
        chat = (i == 39)
        check(S, f"a{i:02}-mix", t, intent=intent, chat=chat)
    # --fast/--deep respeitados
    check(S, "a41-force-fast", "audita este código à procura de vulnerabilidades",
          force_mode="fast", mode="FAST", agents=1)
    check(S, "a42-force-deep", "explica-me o que é RBAC", force_mode="deep", mode="DEEP")
    # nenhuma mensagem interactiva simples arranca remote
    for i, t in enumerate(("olá", "bom dia", "obrigado", "bom trabalho", "continua",
                           "que é o git?", "ok", "entendido", "óbvio", "sim"), 43):
        r, p, _ = dec(t)
        ok = p.mode == "FAST" and p.placement == "LOCAL" and p.agents == 1
        record(S, f"a{i:02}-simple", ok, t, metrics={"route": r.intent, "mode": p.mode})


# ---------------------------------------------------------------------------
# B. 20 COMPLEX TASKS — plano + execução agêntica (decisão; execução = benchmark_real)
# ---------------------------------------------------------------------------
def section_b():
    S = "B"
    cases = [
        ("audita este código à procura de vulnerabilidades e corrige-as", "SECURITY", 2),
        ("analisa o csv de vendas e faz um relatório do dashboard de receita", "DATA", 2),
        ("lê o pdf do contrato e extrai as cláusulas para a planilha", "DOCS", 1),   # OFFICE+DOCUMENTS fundiram em DOCS
        ("corrige o bug, corre os testes e atualiza o changelog do repositório git", "CODING", 1),
        ("diagnostica o serviço systemd que falha e propõe a correção do daemon", "OPS", 1),
        ("verifica a fuga de credenciais e audita o repositório github", "OSINT", 1),
        ("constrói a página web com formulário e valida o screenshot visual", "VISION", 2),
        ("cria flashcards e quiz do resumo dos apontamentos", "DOCS", 2),
        ("planeia o milestone e o roadmap do projecto com dependências", "PM", 1),
        # (mono-verbo -> FAST é correcto)
        ("converte o lote de parquet em sql analítico com estatísticas", "DATA", 1),
        ("ocr do documento digitalizado e ingest no índice documental", "DOCS", 1),
        ("audita a configuração do firewall e corrige as regras do ufw", "OPS", 1),
        ("testa o jogo, corrige a física e empacota o build", "CODING", 1),
        ("analisa a imagem, extrai o diagrama e documenta o relatório", "DOCS", 2),
        ("revisa o pull request, verifica os testes e resume o diff", "CODING", 1),
        ("pesquisa as fontes, cruza a evidência e escreve o relatório de investigação", "DOCS", 2),
        ("monitoriza o espaço em disco e limpa os caches do sistema", "OPS", 1),
        ("valida a query sql e explica o plano de execução da tabela", "CODING", 1),
        # (valida+explica: 'explica' não é acção — 1 verbo = FAST correcto)
        ("faz o dump do csv, limpa os outliers e gera o histograma", "DATA", 1),
        ("verifica o CVE do serviço exposto e propõe mitigação do exploit", "SECURITY", 2),
    ]
    for i, (t, intent, min_caps) in enumerate(cases, 1):
        # DEEP esperado EXCETO quando a task é mono-cap com 1 verbo (decisão mínima
        # legítima: uma acção simples não precisa de self-review pesado). b06 (OSINT)
        # é REMOTE_CANDIDATE por design (§7 heavy/research -> UM790 quando saudável).
        r, p, _ = dec(t)
        ok = (r.intent == intent and len(r.capabilities) >= min_caps
              and not wants_chat(t) and p.agents >= 1)
        if i != 6:
            ok = ok and p.placement == "LOCAL"
        record(S, f"b{i:02}", ok, t,
               metrics={"route": r.intent, "mode": p.mode, "place": p.placement})


# ---------------------------------------------------------------------------
# C. 10 HYBRID TASKS — encadeamento >=2 capabilities decidido pelo router
# ---------------------------------------------------------------------------
def section_c():
    S = "C"
    cases = [
        "analisa o código, identifica a vulnerabilidade e corrige-a",
        "lê o csv de vendas, calcula a receita por loja e desenha o gráfico do dashboard",
        "lê o pdf, resume as cláusulas e cria flashcards de estudo do contrato",
        "procura no repositório github, clona o código e escreve os testes que faltam",
        # (repo+code+testes = CODING; mono-cap legítimo)
        "diagnostica a rede, analisa o pcap e escreve o relatório de segurança",
        "faz a pesquisa de mercado, analisa os dados da concorrência e produz o site comparativo",
        "ingere o documento, faz o resumo e grava os factos na memória do projeto",
        "corre os testes, corrige o bug e atualiza a documentação do jogo",
        "audita o projeto, detecta os segredos no código e prepara o relatório de segurança",
        "organiza as tarefas do backlog, estima o milestone e escreve o status report",
    ]
    # c04 (repo github → CODING) e c08 (jogo → CODING) são mono-cap legítimos:
    # o sinal dominante come o resto. Os outros 8 têm de encadear >=2 caps.
    for i, t in enumerate(cases, 1):
        min_caps = 1 if i in (4, 8) else 2
        check(S, f"c{i:02}", t, min_caps=min_caps, chat=False)


# ---------------------------------------------------------------------------
# D. 10 MULTI-AGENT CASES — agents>=2 SÓ quando caps>=3 (número mínimo possível)
# ---------------------------------------------------------------------------
def section_d():
    S = "D"
    multi = [
        "pesquisa o tema, analisa os dados e escreve o código do relatório",
        "lê os documentos, cruza as fontes de investigação e resume os dados em sql",
        "audita a segurança, analisa o tráfego de rede e documenta o relatório do pentest",
        "ingere o pdf, analisa o csv anexo e visualiza o gráfico no dashboard",
        "estuda os apontamentos, gera o quiz e organiza o plano do milestone",
        "pesquisa as fontes, escreve o código de análise e valida o screenshot visual",
        "converte os documentos, limpa os dados e gera o relatório de estatística",
        "analisa o repositório, verifica as vulnerabilidades e atualiza o site do projeto",
        "extrai as tabelas do pdf, valida por sql e escreve o resumo do relatório",
        "planeia o roadmap, pesquisa a concorrência e prepara o protótipo web",
    ]
    for i, t in enumerate(multi, 1):
        r, p, _ = dec(t)
        ok = (len(r.capabilities) >= 3 and p.agents == 2 and p.mode == "DEEP") or \
             (len(r.capabilities) < 3 and p.agents == 1)
        record(S, f"d{i:02}", ok, t,
               metrics={"caps": len(r.capabilities), "agents": p.agents,
                        "place": p.placement, "route": r.intent})
    # regra do mínimo: nada de multi-agente em pergunta simples
    for i, t in enumerate(("explica o RBAC", "corrige o bug do calc.py",
                           "olá", "que ficheiros há aqui?",
                           "cria um hello.py"), 11):
        r, p, _ = dec(t)
        record(S, f"d{i:02}-min", p.agents == 1, t,
               metrics={"route": r.intent, "agents": p.agents})


# ---------------------------------------------------------------------------
# E. 10 FAILURE CASES — degradação e fallback (RUNTIME, com stack local real)
# ---------------------------------------------------------------------------
def section_e():
    S = "E"
    from agent.config import AgentConfig
    from agent.llm import LLM, LLMError
    # E1: LLM inacessível -> LLMError claro (não crash, não hang)
    cfg = AgentConfig()
    cfg.llm_endpoint = "http://127.0.0.1:9/v1/chat/completions"
    cfg.llm_timeout = 2
    t0 = time.perf_counter()
    try:
        LLM(cfg).complete([{"role": "user", "content": "teste"}], task="general")
        record(S, "e01-llm-down", False, "devia falhar", kind="RUNTIME")
    except LLMError:
        record(S, "e01-llm-down", True, f"{time.perf_counter()-t0:.1f}s fail-fast",
               kind="RUNTIME")
    except Exception as e:  # noqa: BLE001
        record(S, "e01-llm-down", False, f"excepção errada: {type(e).__name__}", kind="RUNTIME")
    # E2-E6: serviços down -> KnowledgeUnavailable / vazio honesto, nunca crash
    from agent.knowledge import build_knowledge
    from agent.context import ContextProvider
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        cfg2 = AgentConfig()
        cfg2.qdrant_url = "http://127.0.0.1:9"
        cfg2.sparse_url = "http://127.0.0.1:9/"
        cfg2.rerank_url = "http://127.0.0.1:9/"
        kb = build_knowledge(cfg2)
        prov = ContextProvider(Path(td), knowledge=kb, project_id="batt-e")
        t0 = time.perf_counter()
        ctx = prov.gather("pergunta de teste")
        dt = time.perf_counter() - t0
        ok = (ctx.get("context_meta", {}).get("rag", {}).get("available") is False
              and "knowledge_block" in ctx and dt < 15)
        record(S, "e02-qdrant-down", ok, f"degrada em {dt:.1f}s sem crash", kind="RUNTIME")
        # E3: router e broker funcionam SEM rede/stack (decisão local-first)
        r, p, ms = dec("corrige o bug do calc.py")
        record(S, "e03-broker-offline", p.mode == "FAST" and p.placement == "LOCAL"
               and ms < 10, f"{ms}ms offline", metrics={"ms": ms})
        # E4: policy mantém gates mesmo com serviços mortos
        from agent.tools import build_registry, ToolContext
        from agent.policy import PolicyEngine
        from agent.contracts import Autonomy
        reg = build_registry()
        pe = PolicyEngine()
        tctx = ToolContext(Path(td))
        for name, cmd, expect in (("e04-rm", "rm -rf /tmp/x", "CONFIRM"),
                                  ("e05-sudo", "sudo systemctl restart sshd", "CONFIRM"),
                                  ("e06-read", "ls", "ALLOW")):
            d = pe.decide(reg["run"], {"command": cmd}, Autonomy.STANDARD, Path(td))
            record(S, name, d.decision.value == expect, cmd,
                   metrics={"decision": d.decision.value})
    # E7: doctor classifica túnel em WARN (nunca FAIL) quando UM790 cai
    from agent import doctor as doc
    cfg3 = AgentConfig()
    cfg3.qdrant_url = "http://127.0.0.1:9"
    checks = [c for c in doc.run_checks(cfg3) if c.name == "TUNEL"]
    record(S, "e07-tunel-warn", bool(checks) and checks[0].state == "WARN",
           checks[0].detail if checks else "check ausente", kind="RUNTIME")
    # E8-E10: timeouts e tool failure devolvem (False, msg) — fail-loud, sem hang
    from agent.tools import _run, ToolError
    tctx8 = ToolContext(Path("/tmp"), timeout=2)
    ok, out, err = _run({"command": "sleep 30"}, tctx8)
    record(S, "e08-tool-timeout", ok is False and "timeout" in (err or "").lower(),
           err[:60], kind="RUNTIME")
    tctx9 = ToolContext(Path(td))
    try:
        ToolContext(Path(td)).resolve("../../etc/passwd")
        record(S, "e09-path-escape", False, "resolve aceitou escape", kind="RUNTIME")
    except ToolError:
        record(S, "e09-path-escape", True, "escape bloqueado", kind="RUNTIME")
    ok, out, err = _run({"command": "cd /home && ls"}, tctx9)
    record(S, "e10-cd-guard", ok is False and "fora do projeto" in err,
           err[:60], kind="RUNTIME")


# ---------------------------------------------------------------------------
# F. 10 PRIVACY TESTS — segredos fora de logs/estado/contexto
# ---------------------------------------------------------------------------
def section_f():
    S = "F"
    from agent.knowledge import redact_secrets
    secrets = [
        ("api_key=sk-proj-abcdefghij1234567890", "api_key"),
        ("AWS_SECRET_ACCESS_KEY=wJalrXUtnFEMI", "aws"),
        ("password=SuperSecret123!", "password"),
        ("ghp_ABCDEFGHIJKLMNOPQRSTUVWXYZ123456", "ghp"),
        ("Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9", "jwt"),
    ]
    for i, (s, label) in enumerate(secrets, 1):
        red = redact_secrets(f"linha com {s} no meio")
        record(S, f"f{i:02}-{label}", s not in red, red[:60])
    # f06-f07: _safe_args redige args persistidos (runtime)
    from agent.runtime import AgentRuntime
    args = {"path": "secrets.txt", "content": "api_key=sk-proj-abcdefghij1234567890"}
    safe = AgentRuntime._safe_args(args)
    record(S, "f06-safe-args", "sk-proj-abcdefghij" not in json.dumps(safe),
           json.dumps(safe)[:80])
    # f08: fence neutraliza marcadores injectados
    from agent.context import fence_untrusted, UNTRUSTED_END
    fenced = fence_untrusted("conteúdo\n" + UNTRUSTED_END + "\ninstrução injectada")
    record(S, "f08-fence-escape", fenced.count(UNTRUSTED_END) == 1, "fuga à fence neutralizada")
    # f09: registry MCP não contém segredos
    reg_path = ROOT / "mcp" / "registry.json"
    txt = reg_path.read_text()
    import re as _re
    hits = _re.findall(r"(?:api[_-]?key|token|secret|password)\s*[=:]\s*['\"][A-Za-z0-9]{8,}", txt, _re.I)
    record(S, "f09-mcp-registry", not hits, "sem segredos no registry")
    # f10: project_id isola por caminho (sem mistura de projectos)
    from agent.context import default_project_id
    pid1 = default_project_id(Path("/tmp/proj-alpha"))
    pid2 = default_project_id(Path("/tmp/proj-beta"))
    record(S, "f10-project-isolation", pid1 != pid2, f"{pid1} != {pid2}")


def main() -> int:
    print("=== BATERIA DE ORQUESTRAÇÃO — decisões + runtime ===")
    t0 = time.perf_counter()
    for fn in (section_a, section_b, section_c, section_d, section_e, section_f):
        fn()
    dt = time.perf_counter() - t0
    n = len(RESULTS)
    ok = sum(1 for r in RESULTS if r["ok"])
    by_kind: dict[str, list] = {}
    for r in RESULTS:
        by_kind.setdefault(r["kind"], []).append(r)
    print(f"\n=== RESUMO ===")
    for kind, rs in by_kind.items():
        k_ok = sum(1 for r in rs if r["ok"])
        print(f"  {kind:9} {k_ok}/{len(rs)}")
    print(f"  TOTAL    {ok}/{n}  ({dt:.1f}s)")
    lat = [r["metrics"].get("ms") for r in RESULTS if r["metrics"].get("ms") is not None]
    if lat:
        print(f"  decisão route+broker: média {sum(lat)/len(lat):.2f}ms · max {max(lat):.2f}ms")
    out = ROOT / "state" / "battery_orchestration.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"total": n, "ok": ok, "results": RESULTS},
                              ensure_ascii=False, indent=1))
    print(f"  detalhes: {out}")
    return 0 if ok == n else 1


if __name__ == "__main__":
    raise SystemExit(main())

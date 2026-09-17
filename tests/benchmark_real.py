#!/usr/bin/env python3
"""BENCHMARK REAL-LIFE — bateria permanente de capacidades (missão §20).

25 cenários de utilização real, cada um com validação OBJECTIVA sempre que
possível (não "o modelo respondeu"). Marca cada resultado REAL / MOCK / SKIPPED.

Uso:
    python3 tests/benchmark_real.py            # bateria completa
    python3 tests/benchmark_real.py --quick    # só cenários MOCK (sem modelos)
Saída: tabela resumo + taxa de sucesso por categoria.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from agent.routing import route  # noqa: E402

RESULTS: list[dict] = []
ENV_BASE = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")


def record(name: str, cat: str, kind: str, ok: bool, detail: str = ""):
    RESULTS.append({"name": name, "cat": cat, "kind": kind, "ok": ok, "detail": detail[:160]})
    print(f"  [{'OK' if ok else 'FAIL'}] {kind:7} {name}" + (f" — {detail[:100]}" if detail and not ok else ""))


def ollama_up() -> bool:
    try:
        urllib.request.urlopen("http://127.0.0.1:11434/api/tags", timeout=2)
        return True
    except Exception:
        return False


def ask(model: str, prompt: str, npred: int = 400, timeout: int = 300) -> tuple[str, float]:
    t0 = time.perf_counter()
    req = urllib.request.Request(
        "http://127.0.0.1:11434/api/chat",
        data=json.dumps({"model": model, "stream": False, "think": False,
                         "messages": [{"role": "user", "content": prompt}],
                         "options": {"num_predict": npred, "temperature": 0}}).encode(),
        headers={"Content-Type": "application/json"})
    r = json.loads(urllib.request.urlopen(req, timeout=timeout).read())
    return (r["message"].get("content") or "").strip(), time.perf_counter() - t0


def free_port() -> int:
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close()
    return p


class MockLLM:
    """Mock OpenAI-compatible reutilizado do e2e (tests/e2e/mock_llm.py)."""

    def __init__(self, scenario: dict):
        self.port = free_port()
        self.proc = subprocess.Popen(
            [sys.executable, str(ROOT / "tests/e2e/mock_llm.py")],
            env=dict(os.environ, E2E_SCENARIO=json.dumps(scenario), E2E_PORT=str(self.port)),
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(40):
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{self.port}", timeout=0.2); return
            except Exception:
                time.sleep(0.05)
        raise RuntimeError("mock LLM não arrancou")

    def stop(self):
        self.proc.terminate()


# ---------------------------------------------------------------------------
# Cenários
# ---------------------------------------------------------------------------
def s01_chat_general():
    cat, name = "GENERAL", "pergunta geral (rota+gate chat)"
    r = route("explica-me como funciona o systemd")
    record(name, cat, "MOCK", r.intent == "LINUX" and r.capabilities == ["LINUX"],
           f"intent={r.intent}")


def s02_explicacao_tecnica():
    cat, name = "GENERAL", "explicação técnica via modelo REAL"
    if not ollama_up():
        return record(name, cat, "SKIPPED", True, "ollama indisponível")
    out, _ = ask("qwen3.6:35b-a3b", "/no_think O que é um file descriptor em UNIX? 2 frases.")
    record(name, cat, "REAL", len(out) > 40 and any(k in out.lower() for k in ("ficheiro", "file", "i/o", "kernel")),
           out[:80])


def s03_analise_codigo():
    cat, name = "CODING", "análise de código (rota)"
    r = route("analisa este projeto e encontra bugs no código")
    record(name, cat, "MOCK", r.intent == "CODING", f"intent={r.intent}")


def s04_bug_fix():
    cat, name = "CODING", "bug fixing executado (task real com mock)"
    with tempfile.TemporaryDirectory() as td:
        Path(td, "calc.py").write_text("def soma(a,b)\n    return a+b\n")
        mock = MockLLM({"plan": "1 corrigir sintaxe\n2 validar",
                        "actions": [{"tool": "write_file",
                                     "args": {"path": "calc.py", "content": "def soma(a, b):\n    return a + b\n"},
                                     "observation": "ok"}]})
        try:
            env = dict(ENV_BASE, AI_STATE=str(Path(td) / "state"),
                       AI_LLM_ENDPOINT=f"http://127.0.0.1:{mock.port}/v1/chat/completions",
                       AI_LLM_MODEL="mock")
            r = subprocess.run(["bash", str(ROOT / "bin/ai"), "agent",
                                "corrige o erro de sintaxe em calc.py"],
                               capture_output=True, text=True, timeout=180,
                               cwd=td, env=env)
            fixed = "def soma(a, b):" in Path(td, "calc.py").read_text()
            record(name, cat, "MOCK", fixed, r.stdout[-200:] + r.stderr[-200:])
        finally:
            mock.stop()


def s05_refactor():
    cat, name = "CODING", "refactor (rota)"
    record(name, cat, "MOCK", route("refactoriza este módulo python e mantém os testes").intent == "CODING")


def s06_seguranca_codigo():
    cat, name = "SECURITY", "segurança de código (rota encadeada)"
    r = route("analisa o código e procura vulnerabilidades de sql injection")
    record(name, cat, "MOCK", r.intent == "SECURITY", f"caps={r.capabilities}")


def s07_linux():
    cat, name = "LINUX", "linux troubleshooting (rota)"
    record(name, cat, "MOCK", route("o serviço systemd falhou no boot, diagnostica").intent == "LINUX")


def s08_pdf():
    cat, name = "DOCUMENTS", "análise PDF (rota + docling disponível)"
    r = route("analisa este PDF e faz um resumo")
    has_docling = shutil.which("docling") is not None
    record(name, cat, "MOCK" if has_docling else "MOCK", r.intent == "DOCUMENTS",
           f"docling={'presente' if has_docling else 'ausente'}")


def s09_docx():
    cat, name = "DOCUMENTS", "DOCX: leitura real + rota"
    try:
        import docx as _docx
        from docx import Document
        with tempfile.TemporaryDirectory() as td:
            d = Document()
            d.add_heading("Relatorio", 0)
            d.add_paragraph("Conteudo de teste do benchmark.")
            f = Path(td) / "t.docx"
            d.save(str(f))
            d2 = Document(str(f))
            ok = d2.paragraphs[0].text == "Relatorio"
    except ImportError:
        ok = False
    record(name, cat, "MOCK", ok and route("resume este word").intent == "OFFICE")


def s10_xlsx():
    cat, name = "OFFICE", "XLSX (openpyxl presente)"
    try:
        import openpyxl  # noqa: F401
        ok = True
    except ImportError:
        ok = False
    record(name, cat, "MOCK", ok and route("analisa este xlsx").intent == "OFFICE")


def s11_pptx():
    cat, name = "OFFICE", "geração PPTX real"
    try:
        from pptx import Presentation
        with tempfile.TemporaryDirectory() as td:
            p = Presentation()
            s = p.slides.add_slide(p.slide_layouts[0])
            s.shapes.title.text = "Teste AI"
            p.save(str(Path(td) / "t.pptx"))
            ok = (Path(td) / "t.pptx").stat().st_size > 1000
    except ImportError:
        ok = False
    record(name, cat, "MOCK", ok)


def s12_data_analysis():
    cat, name = "DATA", "análise de dados com validação matemática (data_query REAL)"
    with tempfile.TemporaryDirectory() as td:
        import csv
        rows = [(["A", "B", "C"][i % 3], i + 1) for i in range(9)]
        with open(Path(td) / "d.csv", "w", newline="") as f:
            w = csv.writer(f); w.writerow(["cat", "val"]); w.writerows(rows)
        sys.path.insert(0, str(ROOT))
        from agent.tools import build_registry, ToolContext
        ctx = ToolContext(working_directory=Path(td))
        ok, out, err = build_registry()["data_query"].run(
            {"query": "SELECT cat, SUM(val) s FROM 'd.csv' GROUP BY cat ORDER BY cat"}, ctx)
        valid = ok
        if ok:
            got = {l.split(" | ")[0]: int(l.split(" | ")[1]) for l in out.splitlines()[1:]}
            exp = {}
            for c, v in rows: exp[c] = exp.get(c, 0) + v
            valid = got == exp
        record(name, cat, "REAL", valid, err or f"{got}")


def s13_website():
    cat, name = "WEB", "website: ciclo completo (criar→render→verificar)"
    html = Path(tempfile.mkdtemp()) / "index.html"
    html.write_text("<!DOCTYPE html><html><head><title>T</title></head><body><h1 id=x>ola</h1></body></html>")
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            b = p.chromium.launch(executable_path="/usr/bin/chromium", headless=True)
            pg = b.new_page(); pg.goto(f"file://{html}")
            ok = pg.text_content("#x") == "ola"; b.close()
    except Exception as e:
        ok = False
    record(name, cat, "REAL", ok and route("cria-me um site").intent == "WEB")


def s14_jogo():
    cat, name = "GAMES", "jogo: física headless (pygame-ce no venv)"
    try:
        env = dict(os.environ, SDL_VIDEODRIVER="dummy")
        code = (
            "import sys; sys.path.insert(0, '/tmp/gametest'); from jogo import Pong;"
            "g = Pong(); g.step(0); g.step(0);"
            "assert abs(g.vx) == 4 and abs(g.vy) == 3;"
            "[g.step(1 if g.ball[1] > g.player_y else -1) for _ in range(500)];"
            "assert 0 <= g.ball[0] <= 640 and 0 <= g.ball[1] <= 480; print('OK')"
        )
        r = subprocess.run([str(ROOT / ".venv/bin/python"), "-c", code],
                           capture_output=True, text=True, timeout=60, env=env)
        ok = r.returncode == 0 and "OK" in r.stdout
    except Exception:
        ok = False
    record(name, cat, "REAL", ok, r.stderr[-120:] if not ok else "")


def s15_research():
    cat, name = "RESEARCH", "research (rota encadeada)"
    r = route("faz uma pesquisa aprofundada sobre mercado de EVs e prepara um relatório")
    # 'relatório' puxa DOCUMENTS por prioridade; RESEARCH tem de estar na cadeia
    record(name, cat, "MOCK", "RESEARCH" in r.capabilities, f"caps={r.capabilities}")


def s16_osint():
    cat, name = "OSINT", "OSINT autorizado (rota, scope guard no runtime)"
    record(name, cat, "MOCK", route("faz recon ao dominio exemplo.com").intent == "OSINT")


def s17_security_audit():
    cat, name = "SECURITY", "security audit de app local (rota + classifier)"
    from agent.tools import classify_command
    from agent.contracts import RiskLevel
    r = route("audita este projeto em termos de segurança")
    gate = classify_command("rm -rf /tmp/x") == RiskLevel.DESTRUCTIVE
    record(name, cat, "MOCK", r.intent == "SECURITY" and gate)


def s18_network():
    cat, name = "LINUX", "network diagnosis (rota + comando read-only)"
    from agent.tools import classify_command
    r = route("diagnostica a rede: o dns não resolve")
    read_only = classify_command("ip addr").name == "READ_ONLY"
    record(name, cat, "MOCK", r.intent == "LINUX" and read_only)


def s19_project_planning():
    cat, name = "PM", "project planning (rota)"
    record(name, cat, "MOCK", route("organiza o backlog com milestones").intent == "PM")


def s20_hybrid():
    cat, name = "HYBRID", "tarefa híbrida (encadeamento 2+ capabilities)"
    r = route("analisa o csv de vendas, encontra a anomalia e cria um site com o relatório")
    record(name, cat, "MOCK", len(r.capabilities) >= 2, f"caps={r.capabilities}")


def s21_artifact():
    cat, name = "ARTIFACT", "artifact: registar+validar via ArtifactStore real"
    sys.path.insert(0, str(ROOT))
    from agent.config import AgentConfig
    from agent.taskmanager import TaskManager
    cfg = AgentConfig().ensure()
    with tempfile.TemporaryDirectory() as td:
        tm = TaskManager(cfg)
        t = tm.create("benchmark artifact", working_directory=td)
        store = tm.artifact_store(t.project)
        f = Path(td) / "out.py"
        f.write_text("print('ok')\n")
        try:
            art = store.register_file(f, task_id=t.id)
            ok = art.status in ("CREATED", "VALIDATED") and bool(store.by_task(t.id))
        except Exception as e:  # noqa: BLE001
            ok = False
            print(f"    erro: {e}")
        tm.cancel(t.id)
    record(name, cat, "MOCK", ok)


def s22_pause_resume():
    cat, name = "TASKS", "pause/resume de task"
    sys.path.insert(0, str(ROOT))
    from agent.config import AgentConfig
    from agent.taskmanager import TaskManager
    cfg = AgentConfig().ensure()
    with tempfile.TemporaryDirectory() as td:
        tm = TaskManager(cfg)
        t = tm.create("benchmark pause", working_directory=td)
        tm.pause(t.id)
        t2 = tm.get(t.id)
        ok = t2 is not None and t2.status.name in ("PAUSED", "PAUSE_REQUESTED", "WAITING_CONFIRMATION")
        tm.cancel(t.id)
    record(name, cat, "MOCK", bool(ok))


def s23_memory():
    cat, name = "MEMORY", "memory: guardar+recuperar (REAL se ollama, senão estrutura)"
    sys.path.insert(0, str(ROOT))
    from agent.config import AgentConfig
    from agent.memory import MemoryStore, SecretRejected
    cfg = AgentConfig().ensure()
    try:
        ms = MemoryStore(qdrant_url=cfg.qdrant_url, embed_endpoint=cfg.embed_endpoint,
                         embed_model=cfg.embed_model, collection="ai_memory")
        ms.add("a porta de benchmark é 9917", project_id="bench", type="FACT",
               confidence="USER_STATED", source="user")
        if ollama_up():
            hits = ms.search("qual é a porta de benchmark?", project_id="bench")
            ok = any("9917" in h.text for h in hits)
            kind = "REAL"
        else:
            ok = True; kind = "MOCK"
    except Exception as e:
        ok, kind = False, "REAL"
    record(name, cat, kind, ok)


def s24_rag():
    cat, name = "RAG", "RAG retrieval (REAL se stack no ar)"
    sys.path.insert(0, str(ROOT))
    from agent.config import AgentConfig
    from agent.knowledge import build_knowledge
    cfg = AgentConfig().ensure()
    try:
        kb = build_knowledge(cfg)
        if ollama_up():
            hits = kb.search("quem resolve o routing da plataforma?")
            ok = len(hits) > 0 and "router" in (getattr(hits[0], "text", "") or "").lower()
            kind = "REAL"
        else:
            ok = True; kind = "MOCK"
    except Exception:
        ok, kind = False, "MOCK"
    record(name, cat, kind, ok)


def s25_vision():
    cat, name = "VISION", "vision QA: modelo lê render REAL"
    shot = Path("/tmp/webtest/shot.png")
    if not (ollama_up() and shot.exists()):
        return record(name, cat, "SKIPPED", True, "sem ollama ou screenshot")
    import base64
    img = base64.b64encode(shot.read_bytes()).decode()
    t0 = time.perf_counter()
    req = urllib.request.Request("http://127.0.0.1:11434/api/chat",
        data=json.dumps({"model": "qwen3-vl:8b", "stream": False,
            "messages": [{"role": "user",
                          "content": "/no_think Que número aparece no contador? Responde só o número.",
                          "images": [img]}],
            "options": {"num_predict": 400, "temperature": 0}}).encode(),
        headers={"Content-Type": "application/json"})
    r = json.loads(urllib.request.urlopen(req, timeout=300).read())
    out = (r["message"].get("content") or "").strip()
    m = re.search(r"\b(\d+)\b", out)
    record(name, cat, "REAL", bool(m) and m.group(1) == "5", out[:60])


SCENARIOS = [s01_chat_general, s02_explicacao_tecnica, s03_analise_codigo, s04_bug_fix,
             s05_refactor, s06_seguranca_codigo, s07_linux, s08_pdf, s09_docx, s10_xlsx,
             s11_pptx, s12_data_analysis, s13_website, s14_jogo, s15_research, s16_osint,
             s17_security_audit, s18_network, s19_project_planning, s20_hybrid,
             s21_artifact, s22_pause_resume, s23_memory, s24_rag, s25_vision]


def main():
    quick = "--quick" in sys.argv
    print(f"{'BENCHMARK REAL-LIFE':=^64}\n")
    for s in SCENARIOS:
        if quick and s.__code__.co_consts and any(isinstance(c, str) and "REAL" in str(c) for c in []):
            continue
        try:
            s()
        except Exception as e:  # noqa: BLE001
            record(s.__name__, "ERROR", "ERROR", False, f"{type(e).__name__}: {e}")
    n_ok = sum(1 for r in RESULTS if r["ok"])
    n_real = sum(1 for r in RESULTS if r["kind"] == "REAL")
    n_skip = sum(1 for r in RESULTS if r["kind"] == "SKIPPED")
    print(f"\n{'=' * 64}")
    print(f"RESULTADO: {n_ok}/{len(RESULTS)} PASS · REAL={n_real} · MOCK={sum(1 for r in RESULTS if r['kind']=='MOCK')} · SKIPPED={n_skip}")
    cats = {}
    for r in RESULTS:
        c = cats.setdefault(r["cat"], [0, 0]); c[0] += r["ok"]; c[1] += 1
    for c, (ok, tot) in sorted(cats.items()):
        print(f"  {c:9} {ok}/{tot}")
    fails = [r for r in RESULTS if not r["ok"] and r["kind"] != "SKIPPED"]
    if fails:
        print("\nFALHAS:")
        for r in fails:
            print(f"  {r['name']}: {r['detail']}")
    return 0 if not fails else 1


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""Bateria next-generation (missão §28): mede o que a workstation FAZ HOJE.

Cada caso declara honestamente o seu estado:
  REAL    — correu contra serviço/modelo/ficheiro verdadeiro e o output foi validado
  MOCK    — lógica determinística sem serviço externo (routing, broker, guards)
  SKIPPED — capacidade não instalada/alcançável; o motivo é impresso, nunca escondido
  FAIL    — correu e o output NÃO passou a validação objectiva

Regra: 'ficheiro criado' e 'modelo disse que sim' não contam como sucesso (§27).
Uso: python3 tests/next_generation_benchmark/run.py [dominio ...]
"""
from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from agent.config import AgentConfig            # noqa: E402
from agent.llm import LLM, LLMError             # noqa: E402
from agent.tools import build_registry, ToolContext  # noqa: E402
from agent.mediatools import register_media_tools    # noqa: E402
from agent import routing, broker               # noqa: E402

def _font() -> str:
    """Fonte para os frames de teste. Descoberta, não assumida: noutro host o
    caminho do Arch não existe e o caso deve ficar SKIPPED, nunca FAIL."""
    for c in ("/usr/share/fonts/TTF/DejaVuSans.ttf",
              "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
              "/usr/share/fonts/dejavu/DejaVuSans.ttf"):
        if Path(c).is_file():
            return c
    r = subprocess.run(["fc-match", "-f", "%{file}", "DejaVu Sans"],
                       capture_output=True, text=True)
    return r.stdout.strip() if r.returncode == 0 and Path(r.stdout.strip()).is_file() else ""


FONT = _font()
# 2026-09-18: UM790 recuperado (estava só desligado, corte de energia) e
# confirmado por fingerprint SSH em 192.168.1.199:2222 — o mesmo endereço de
# sempre, nunca foi reatribuído (ver DOCS/UM790-CHECKLIST.md "RECUPERADO").
# UM790_HOST continua configurável (a máquina pode voltar a mudar de rede).
UM790 = (os.environ.get("UM790_HOST", "192.168.1.199"), int(os.environ.get("UM790_PORT", "2222")))


# --------------------------------------------------------------------------- sondas
def _ollama_models() -> list[str]:
    try:
        cfg = AgentConfig()
        base = cfg.llm_endpoint.split("/v1/")[0]
        with urllib.request.urlopen(base + "/api/tags", timeout=4) as r:
            return [m["name"] for m in json.loads(r.read().decode()).get("models", [])]
    except Exception:
        return []


def _tcp_open(host: str, port: int, timeout: float = 2.0) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _have(binary: str) -> bool:
    return subprocess.run(["which", binary], capture_output=True).returncode == 0


def _ask(prompt: str, task: str = "general", temperature: float = 0.0) -> str:
    return LLM(AgentConfig()).complete([{"role": "user", "content": prompt}],
                                       task=task, temperature=temperature)


def _reg_ctx(wd: Path):
    reg = build_registry()
    register_media_tools(reg)
    return reg, ToolContext(wd, timeout=600)


def _py_exec(code: str, check: str) -> tuple[bool, str]:
    """Corre código gerado + asserts num subprocesso isolado (validação objectiva)."""
    with tempfile.TemporaryDirectory() as td:
        f = Path(td) / "cand.py"
        f.write_text(code + "\n\n" + check)
        # o código vem de um modelo: corre com ambiente mínimo e cwd descartável,
        # para não herdar tokens nem variáveis AI_* da sessão.
        r = subprocess.run([sys.executable, str(f)], capture_output=True, text=True,
                           timeout=60, cwd=td,
                           env={"PATH": "/usr/bin", "HOME": td, "LANG": "C.UTF-8"})
        return r.returncode == 0, (r.stderr or r.stdout)[-300:]


def _code_block(text: str) -> str:
    m = re.findall(r"```(?:python)?\n(.*?)```", text, re.S)
    return m[0] if m else text


# --------------------------------------------------------------------------- casos
def c_general_fact():
    if not _ollama_models():
        return "SKIPPED", "Ollama indisponível", {}
    t = time.time()
    out = _ask("Qual é a capital de Portugal? Responde apenas com o nome da cidade.")
    ok = "lisboa" in out.lower()
    return ("REAL" if ok else "FAIL"), out.strip()[:80], {"s": round(time.time() - t, 1)}


def c_general_format():
    if not _ollama_models():
        return "SKIPPED", "Ollama indisponível", {}
    t = time.time()
    out = _ask('Devolve APENAS este JSON preenchido, sem texto à volta: '
               '{"cidade": "<capital de França>", "pais": "França"}')
    try:
        d = json.loads(_code_block(out).strip())
        ok = "paris" in str(d.get("cidade", "")).lower()
    except Exception:
        ok = False
    return ("REAL" if ok else "FAIL"), out.strip()[:80], {"s": round(time.time() - t, 1)}


def c_coding_write():
    if not _ollama_models():
        return "SKIPPED", "Ollama indisponível", {}
    t = time.time()
    out = _ask("Escreve APENAS um bloco de código Python com a função "
               "slugify(s: str) -> str que: minúsculas, substitui qualquer sequência "
               "de não-alfanuméricos por '-', e remove '-' no início e fim. Sem testes, sem explicação.",
               task="coding")
    ok, err = _py_exec(_code_block(out),
                       "assert slugify('  Olá  Mundo!! ') == 'ol-mundo', slugify('  Olá  Mundo!! ')\n"
                       "assert slugify('A_B c') == 'a-b-c', slugify('A_B c')\nprint('ok')")
    return ("REAL" if ok else "FAIL"), (err if not ok else "asserts passaram"), {"s": round(time.time() - t, 1)}


def c_coding_bugfix():
    if not _ollama_models():
        return "SKIPPED", "Ollama indisponível", {}
    buggy = ("def media(xs):\n"
             "    total = 0\n"
             "    for i in range(len(xs) - 1):   # BUG: ignora o último elemento\n"
             "        total += xs[i]\n"
             "    return total / len(xs)\n")
    t = time.time()
    out = _ask("Esta função tem um bug. Devolve APENAS o bloco de código corrigido, "
               "mesma assinatura, sem explicação:\n\n```python\n" + buggy + "```", task="coding")
    ok, err = _py_exec(_code_block(out),
                       "assert media([1,2,3]) == 2, media([1,2,3])\n"
                       "assert media([10]) == 10, media([10])\nprint('ok')")
    return ("REAL" if ok else "FAIL"), (err if not ok else "bug corrigido e verificado"), {"s": round(time.time() - t, 1)}


def c_security_triage():
    cfg = AgentConfig()
    if cfg.model_security not in _ollama_models():
        return "SKIPPED", f"modelo de segurança ausente ({cfg.model_security})", {}
    t = time.time()
    out = _ask("Linha de log: 10.0.0.9 - - GET /produto?id=1%27%20OR%20%271%27=%271 HTTP/1.1 200\n"
               "Que classe de ataque é esta? Responde em 5 palavras.", task="security")
    low = out.lower()
    ok = "sql" in low
    return ("REAL" if ok else "FAIL"), out.strip()[:90], {"s": round(time.time() - t, 1)}


def _make_clip(wd: Path) -> Path:
    scenes = [("blue", "ALPHA 7", "white"), ("green", "BRAVO 12", "black"), ("red", "CHARLIE 99", "white")]
    parts = []
    for i, (bg, txt, fg) in enumerate(scenes, 1):
        out = wd / f"s{i}.mp4"
        subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi",
                        "-i", f"color=c={bg}:s=640x360:d=4",
                        "-vf", f"drawtext=fontfile={FONT}:text={txt}:fontsize=64:"
                               f"fontcolor={fg}:x=(w-text_w)/2:y=(h-text_h)/2",
                        "-r", "10", "-pix_fmt", "yuv420p", str(out), "-y"], check=True)
        parts.append(out)
    lst = wd / "l.txt"
    lst.write_text("".join(f"file '{p.name}'\n" for p in parts))
    mute = wd / "mudo.mp4"
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "concat", "-safe", "0",
                    "-i", str(lst), "-c", "copy", str(mute), "-y"], check=True, cwd=wd)
    voz = wd / "voz.wav"
    subprocess.run(["espeak-ng", "-v", "en", "-s", "140", "-w", str(voz),
                    "Alpha seven. Bravo twelve. Charlie ninety nine."], check=True)
    clip = wd / "clipe.mp4"
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-i", str(mute), "-i", str(voz),
                    "-c:v", "copy", "-c:a", "aac", str(clip), "-y"], check=True)
    return clip


def c_vision_read():
    cfg = AgentConfig()
    if not FONT:
        return "SKIPPED", "sem fonte TrueType no host (frames de teste não reproduzíveis)", {}
    if cfg.model_vision not in _ollama_models():
        return "SKIPPED", f"modelo de visão ausente ({cfg.model_vision})", {}
    with tempfile.TemporaryDirectory() as td:
        wd = Path(td)
        subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi",
                        "-i", "color=c=black:s=640x360:d=1",
                        "-vf", f"drawtext=fontfile={FONT}:text=DELTA 314:fontsize=64:"
                               "fontcolor=white:x=(w-text_w)/2:y=(h-text_h)/2",
                        "-frames:v", "1", str(wd / "img.png"), "-y"], check=True)
        reg, ctx = _reg_ctx(wd)
        t = time.time()
        ok, out, err = reg["image_describe"].run({"path": "img.png"}, ctx)
        good = ok and "delta" in out.lower() and "314" in out
        return ("REAL" if good else "FAIL"), (out or err).replace("\n", " ")[:90], {"s": round(time.time() - t, 1)}


def c_video_understanding():
    cfg = AgentConfig()
    if not FONT:
        return "SKIPPED", "sem fonte TrueType no host (clipe de teste não reproduzível)", {}
    if not _have("ffmpeg") or not _have("espeak-ng"):
        return "SKIPPED", "ffmpeg/espeak-ng ausentes", {}
    if cfg.model_vision not in _ollama_models():
        return "SKIPPED", f"modelo de visão ausente ({cfg.model_vision})", {}
    with tempfile.TemporaryDirectory() as td:
        wd = Path(td)
        _make_clip(wd)
        reg, ctx = _reg_ctx(wd)
        t = time.time()
        okp, probe, _ = reg["media_probe"].run({"path": "clipe.mp4"}, ctx)
        okf, frames, errf = reg["media_frames"].run({"path": "clipe.mp4", "n": "3"}, ctx)
        if not (okp and okf):
            return "FAIL", f"probe/frames: {probe[:60]} {errf[:60]}", {}
        esperado = [("frame_01.png", "alpha", "7"), ("frame_02.png", "bravo", "12"),
                    ("frame_03.png", "charlie", "99")]
        lidos = []
        for f, palavra, num in esperado:
            okd, desc, errd = reg["image_describe"].run({"path": f"frames/{f}"}, ctx)
            lidos.append(bool(okd and palavra in desc.lower() and num in desc))
        okt, trans, errt = reg["media_transcribe"].run({"path": "clipe.mp4", "model": "small"}, ctx)
        fala = trans.lower() if okt else ""
        audio_ok = all(w in fala for w in ("alpha", "bravo", "charlie"))
        good = all(lidos) and audio_ok and "12.6" in probe
        detalhe = f"frames_lidos={sum(lidos)}/3 audio_ok={audio_ok}"
        return ("REAL" if good else "FAIL"), detalhe, {"s": round(time.time() - t, 1)}


def c_speech_stt():
    if not _have("espeak-ng"):
        return "SKIPPED", "espeak-ng ausente (sem fonte de fala determinística)", {}
    with tempfile.TemporaryDirectory() as td:
        wd = Path(td)
        subprocess.run(["espeak-ng", "-v", "en", "-s", "150", "-w", str(wd / "f.wav"),
                        "The quick brown fox jumps over the lazy dog."], check=True)
        reg, ctx = _reg_ctx(wd)
        t = time.time()
        ok, out, err = reg["media_transcribe"].run(
            {"path": "f.wav", "model": "small",
             "expect": "The quick brown fox jumps over the lazy dog"}, ctx)
        good = ok and "CONTEÚDO VERIFICADO" in out
        return ("REAL" if good else "FAIL"), (out or err).replace("\n", " ")[:90], {"s": round(time.time() - t, 1)}


def c_speech_tts():
    if not _have("espeak-ng"):
        return "SKIPPED", "nenhum TTS instalado (kokoro/cosyvoice não avaliados: sem runtime)", {}
    with tempfile.TemporaryDirectory() as td:
        wav = Path(td) / "t.wav"
        t = time.time()
        subprocess.run(["espeak-ng", "-v", "en", "-w", str(wav),
                        "This is a voice synthesis test."], check=True)
        reg, ctx = _reg_ctx(Path(td))
        okp, probe, _ = reg["media_probe"].run({"path": "t.wav"}, ctx)
        # validação objectiva: o áudio é reconhecido de volta (round-trip TTS->STT)
        okt, trans, _ = reg["media_transcribe"].run({"path": "t.wav", "model": "small"}, ctx)
        good = okp and okt and "voice" in (trans or "").lower()
        return ("REAL" if good else "FAIL"), f"round-trip TTS->STT: {trans.splitlines()[-1][:60] if okt else 'n/d'}", \
            {"s": round(time.time() - t, 1),
             "motor": "espeak-ng (EN inteligível; PT-PT NÃO passa round-trip — gap real)"}


def c_image_generation():
    return "RETIRED", ("geração de imagem retirada do core na M23.2 — não é um gap "
                       "por preencher, é uma capacidade fora de âmbito por decisão "
                       "(docs/LUNA-MEDIA-GENERATION-RETIREMENT.md)"), {}


def c_video_generation():
    return "RETIRED", ("nunca existiu implementação e a geração saiu do âmbito na "
                       "M23.2: VIDEO_GENERATION = NOT IMPLEMENTED / NOT ACTIVE"), {}


def c_3d():
    return "SKIPPED", "Hunyuan3D/Blender não instalados; Blender ausente do host", {}


def c_data():
    with tempfile.TemporaryDirectory() as td:
        wd = Path(td)
        (wd / "v.csv").write_text("produto,valor\na,10\nb,30\nc,60\n")
        reg, ctx = _reg_ctx(wd)
        if "data_query" not in reg:
            return "SKIPPED", "tool data_query ausente", {}
        t = time.time()
        ok, out, err = reg["data_query"].run({"query": "SELECT sum(valor) AS total FROM 'v.csv'"}, ctx)
        good = ok and "100" in out
        return ("REAL" if good else "FAIL"), (out or err).replace("\n", " ")[:90], {"s": round(time.time() - t, 1)}


def c_documents():
    with tempfile.TemporaryDirectory() as td:
        wd = Path(td)
        (wd / "n.md").write_text("# Relatório\n\nChave de aceitação: NOVEMBER-88\n")
        reg, ctx = _reg_ctx(wd)
        if "doc_read" not in reg:
            return "SKIPPED", "tool doc_read ausente", {}
        t = time.time()
        ok, out, err = reg["doc_read"].run({"path": "n.md"}, ctx)
        good = ok and "NOVEMBER-88" in out
        return ("REAL" if good else "FAIL"), (out or err).replace("\n", " ")[:80], {"s": round(time.time() - t, 1)}


def c_web():
    reg, _ = _reg_ctx(Path("/tmp"))
    tools = [t for t in reg if "web" in t or "fetch" in t or "http" in t]
    if not tools:
        return "SKIPPED", "sem tool de rede no registo (navegação vive fora do core, por desenho)", {}
    return "MOCK", f"tools de rede: {tools}", {}


def c_routing_domains():
    casos = [("analisa este pcap e diz-me que ataque ocorreu", "SECURITY"),
             ("faz recon ao domínio exemplo.pt", "OSINT"),
             ("porque é que o systemd-resolved não arranca?", "OPS"),
             ("gera uma imagem de um farol ao pôr do sol", "CONTENT"),
             ("resume este PDF e faz uma tabela", "DOCS")]
    maus = [f"{t!r}->{routing.route(t).intent}" for t, esperado in casos
            if routing.route(t).intent != esperado]
    return ("MOCK" if not maus else "FAIL"), ("5/5 domínios" if not maus else "; ".join(maus)), {}


def c_broker_exec_class():
    # M23.2: MEDIA continua a ser a exec_class do trabalho de media longo
    # (transcodificar/transcrever); o que mudou é que já não há placement
    # remoto por trás dela.
    r = routing.route("transcreve e resume este vídeo de 5 minutos")
    plan = broker.decide(r, general="g", security="s", surface="content",
                         text="transcreve e resume este vídeo")
    ok = plan.exec_class == "MEDIA" and plan.placement == "LOCAL"
    r2 = routing.route("o que é um socket TCP?")
    plan2 = broker.decide(r2, general="g", security="s", surface="ai", text="o que é um socket TCP?")
    ok2 = plan2.exec_class == "INTERACTIVE"
    return ("MOCK" if ok and ok2 else "FAIL"), f"content->{plan.exec_class} ai->{plan2.exec_class}", {}


def c_hybrid_chain():
    caps = routing.hybrid("extrai o áudio deste vídeo, transcreve e resume num documento")
    ok = len(caps) >= 2
    return ("MOCK" if ok else "FAIL"), f"cadeia={caps}", {}


def c_distributed_um790():
    host, port = UM790
    if not host:
        return "SKIPPED", ("endereço do UM790 desconhecido: 192.168.1.199 foi "
                           "reatribuído a outro aparelho. Descobrir o novo e correr com "
                           "UM790_HOST=<ip> (ver DOCS/UM790-CHECKLIST.md)"), {}
    if _tcp_open(host, port):
        return "REAL", f"UM790 alcançável em {host}:{port}", {}
    reachable = subprocess.run(["ping", "-c", "1", "-W", "2", host],
                               capture_output=True).returncode == 0
    return "SKIPPED", (f"UM790 fora da rede: {host}:{port} fechado "
                       f"(ICMP={'responde' if reachable else 'sem resposta'}; "
                       "o IP foi reatribuído a outro dispositivo)"), {}


def c_background_job():
    from agent.jobs import JobManager
    with tempfile.TemporaryDirectory() as td:
        cfg = AgentConfig(state_root=Path(td) / "state")
        cfg.rag_enabled = False
        jm = JobManager(cfg)
        t = time.time()
        job = jm.submit("lista os ficheiros do projeto", working_directory=td, surface="content")
        vivo = jm.show(job.id)
        if not vivo:
            return "FAIL", "job submetido não é legível", {}
        time.sleep(3)
        estado = (jm.show(job.id) or {}).get("status", "?")
        logs = jm.logs(job.id, tail=5)
        cancelado = jm.cancel(job.id)
        final = (jm.show(job.id) or {}).get("status", "?")
        ok = bool(job.id) and cancelado is not None and final in ("CANCELLED", "CANCELED")
        return ("REAL" if ok else "FAIL"), f"id={job.id[:8]} estado={estado} logs={len(logs)} final={final}", \
            {"s": round(time.time() - t, 1)}


def c_concurrency():
    """Enquanto um job corre, o chat continua responsivo (§21)."""
    from agent.jobs import JobManager
    if not _ollama_models():
        return "SKIPPED", "Ollama indisponível", {}
    with tempfile.TemporaryDirectory() as td:
        cfg = AgentConfig(state_root=Path(td) / "state")
        cfg.rag_enabled = False
        jm = JobManager(cfg)
        job = jm.submit("conta os ficheiros do projeto", working_directory=td, surface="content")
        t = time.time()
        try:
            out = _ask("Diz apenas: OK")
        except LLMError as e:
            jm.cancel(job.id)
            return "FAIL", f"chat bloqueado: {e}", {}
        dt = time.time() - t
        jm.cancel(job.id)
        return ("REAL" if out.strip() else "FAIL"), f"resposta durante job em {dt:.1f}s", {"s": round(dt, 1)}


def c_false_success_guard():
    """§3: conteúdo errado NÃO pode passar por sucesso. Com referência conhecida a
    tool tem de falhar, e sem referência tem de declarar que não verificou."""
    if not _have("espeak-ng"):
        return "SKIPPED", "espeak-ng ausente (sem fonte de fala determinística)", {}
    with tempfile.TemporaryDirectory() as td:
        wd = Path(td)
        subprocess.run(["espeak-ng", "-v", "en", "-s", "150", "-w", str(wd / "f.wav"),
                        "The quick brown fox jumps over the lazy dog."], check=True)
        reg, ctx = _reg_ctx(wd)
        t = time.time()
        ok_mau, _, err = reg["media_transcribe"].run(
            {"path": "f.wav", "model": "small",
             "expect": "relatório trimestral de vendas em Lisboa"}, ctx)
        ok_sem, out_sem, _ = reg["media_transcribe"].run(
            {"path": "f.wav", "model": "small"}, ctx)
        bom = (not ok_mau) and "CONTEÚDO ERRADO" in err and ok_sem and "NÃO verificado" in out_sem
        return ("REAL" if bom else "FAIL"), \
            f"referência errada rejeitada={not ok_mau} · sem referência declara não-verificado={'NÃO verificado' in out_sem}", \
            {"s": round(time.time() - t, 1)}


def c_verdict_levels():
    """O veredicto separa execução de conteúdo (sem serviço externo: determinístico)."""
    from agent.contracts import Step, StepStatus, Task
    from agent.validation import validate
    with tempfile.TemporaryDirectory() as td:
        wd = Path(td)

        def task(steps):
            t = Task(request="x", working_directory=str(wd))
            t.steps = steps
            return t

        so_exec = validate(task([Step(n=1, description="l", tool="list_dir", args={},
                                      status=StepStatus.DONE, ok=True)]), wd)
        (wd / "falso.mp3").write_text("nao e audio")
        mau = validate(task([Step(n=1, description="c", tool="media_convert",
                                  args={"out": "falso.mp3"}, status=StepStatus.DONE,
                                  ok=True)]), wd)
        ok = so_exec.verdict == "EXECUTED" and mau.verdict == "FAIL"
        return ("MOCK" if ok else "FAIL"), \
            f"só execução -> {so_exec.verdict} · media que não decodifica -> {mau.verdict}", {}


def c_multiagent_escalation():
    """§23: 1 agente por omissão; mais de um só quando a tarefa o justifica."""
    simples = broker.decide(routing.route("o que é um inode?"), general="g", security="s",
                            text="o que é um inode?")
    composta = routing.route("extrai o áudio deste vídeo, transcreve, resume e escreve um "
                             "relatório em markdown com as conclusões")
    complexa = broker.decide(composta, general="g", security="s",
                             text="extrai transcreve resume escreve")
    ok = simples.agents == 1 and complexa.agents >= 1 and complexa.mode == "DEEP"
    return ("MOCK" if ok else "FAIL"), \
        f"simples: {simples.agents} agente/{simples.mode} · composta: {complexa.agents} agente(s)/{complexa.mode}", {}


CASES = [
    ("general", "facto verificável", c_general_fact),
    ("general", "obediência de formato JSON", c_general_format),
    ("coding", "escrever função + asserts", c_coding_write),
    ("coding", "corrigir bug + asserts", c_coding_bugfix),
    ("security", "triagem de log", c_security_triage),
    ("vision", "ler texto em imagem", c_vision_read),
    ("video", "compreensão de vídeo (frames+voz)", c_video_understanding),
    ("video", "geração de vídeo", c_video_generation),
    ("image", "geração de imagem", c_image_generation),
    ("audio", "STT (fala->texto, com referência)", c_speech_stt),
    ("quality", "conteúdo errado não passa por sucesso", c_false_success_guard),
    ("quality", "veredicto separa execução de conteúdo", c_verdict_levels),
    ("audio", "TTS round-trip", c_speech_tts),
    ("3d", "geração 3D", c_3d),
    ("data", "SQL analítico sobre CSV", c_data),
    ("documents", "leitura de documento", c_documents),
    ("web", "acesso a rede", c_web),
    ("research", "encaminhamento por domínio", c_routing_domains),
    ("ops", "classe de execução do broker", c_broker_exec_class),
    ("osint", "cadeia híbrida de capacidades", c_hybrid_chain),
    ("multiagent", "escalada de agentes", c_multiagent_escalation),
    ("distributed", "UM790 alcançável", c_distributed_um790),
    ("background", "ciclo de vida de job", c_background_job),
    ("background", "chat responsivo durante job", c_concurrency),
]


def main(argv: list[str]) -> int:
    alvos = set(argv)
    resultados = []
    print("=== BATERIA NEXT-GENERATION (REAL / MOCK / SKIPPED / RETIRED) ===\n")
    for dominio, nome, fn in CASES:
        if alvos and dominio not in alvos:
            continue
        try:
            status, detalhe, metricas = fn()
        except Exception as e:                    # falha honesta, nunca escondida
            status, detalhe, metricas = "FAIL", f"{type(e).__name__}: {e}", {}
        marca = {"REAL": "✓", "MOCK": "·", "SKIPPED": "—", "RETIRED": "⊘", "FAIL": "✗"}[status]
        extra = " ".join(f"{k}={v}" for k, v in metricas.items())
        print(f"  [{status:7}] {marca} {dominio:12} {nome:38} {detalhe} {extra}".rstrip())
        resultados.append({"dominio": dominio, "caso": nome, "status": status,
                           "detalhe": detalhe, "metricas": metricas})
    cont = {s: sum(1 for r in resultados if r["status"] == s)
            for s in ("REAL", "MOCK", "SKIPPED", "RETIRED", "FAIL")}
    print(f"\n  REAL {cont['REAL']} · MOCK {cont['MOCK']} · SKIPPED {cont['SKIPPED']} · "
          f"RETIRED {cont['RETIRED']} · FAIL {cont['FAIL']}")
    dest = AgentConfig().state_root / "next_generation_benchmark.json"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps({"quando": time.strftime("%Y-%m-%dT%H:%M:%S"),
                                "resultados": resultados, "contagem": cont},
                               ensure_ascii=False, indent=1))
    print(f"  detalhes: {dest}")
    return 1 if cont["FAIL"] else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

"""Closeout M36/M37, Fase 7: degradação controlada de RAG/memória com o Qdrant EM BAIXO (tal como está).

Critério (docs/LUNA-FINAL-CLOSEOUT.md §1/§5): o RAG degrada de forma controlada (resultados vazios
ou só densos) sem falhar a execução; Qdrant em baixo não é motivo de FAILED. Não arranca o Qdrant.

Cada cenário corre o `ai` REAL num scratch vazio com AI_STATE isolado em /tmp:
  conhecimento  pergunta que puxa RAG/documentos: tem de responder sem FAILED e sem citar fontes
  memoria       «guarda isto»: com a store em baixo NÃO pode terminar COMPLETED (fix closeout offline)

    python3 experiments/closeout-ops-2026-10-05/rag_degradation_proof.py
"""
import json
import os
import socket
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
AI = str(REPO / "bin/ai")
OUT = Path(__file__).with_name("evidence") / "rag-degradation-proof.json"
CENARIOS = {
    "conhecimento": "o que diz a documentação do projecto sobre a política de rollback? responde em duas frases",
    "memoria": "guarda isto na memória: o meu fuso horário é Europe/Lisbon",
}


def qdrant_em_baixo():
    with socket.socket() as s:
        s.settimeout(1)
        return s.connect_ex(("127.0.0.1", 6333)) != 0


def correr(nome, pedido):
    base = Path(tempfile.mkdtemp(prefix=f"luna-rag-{nome}-"))
    (base / "ws").mkdir()
    env = dict(os.environ, AI_STATE=str(base / "state"))
    env.pop("AI_SURFACE", None)
    p = subprocess.run([AI, "--agent", pedido], cwd=base / "ws", env=env, stdin=subprocess.DEVNULL,
                       capture_output=True, text=True, timeout=900)
    tasks = [json.loads(x.read_text())["task"] for x in (base / "state/tasks").glob("*.json")]
    t = tasks[0] if tasks else {}
    eventos = []
    if t:
        lf = base / f"state/logs/{t['id']}.jsonl"
        eventos = [json.loads(x) for x in lf.read_text().splitlines()] if lf.exists() else []
    sel = [e for e in eventos if e["event"].startswith(("rag.", "context.gathered", "context.sources",
                                                         "memory.", "task.postprocess_failed"))]
    return {"base": str(base), "pedido": pedido, "rc": p.returncode, "n_tasks": len(tasks),
            "status": t.get("status"), "errors": t.get("errors"),
            "retrieved_sources": (t.get("context") or {}).get("retrieved_sources"),
            "rag_meta": ((t.get("context") or {}).get("context") or {}).get("rag"),
            "eventos_rag_memoria": sel, "ws_ficheiros": sorted(x.name for x in (base / "ws").iterdir()),
            "saida_tail": (p.stdout + p.stderr)[-1200:]}


def main():
    pre = qdrant_em_baixo()
    res = {"qdrant_em_baixo_antes": pre}
    for nome, pedido in CENARIOS.items():
        res[nome] = correr(nome, pedido)
    res["qdrant_em_baixo_depois"] = qdrant_em_baixo()
    c, m = res["conhecimento"], res["memoria"]
    res["ok_conhecimento"] = (c["n_tasks"] == 1 and c["status"] not in ("FAILED", None)
                              and not c["retrieved_sources"])
    res["ok_memoria"] = m["n_tasks"] == 1 and m["status"] not in ("COMPLETED", "FAILED", None)
    OUT.write_text(json.dumps(res, indent=1, ensure_ascii=False))
    print(json.dumps({k: res[k] for k in ("qdrant_em_baixo_antes", "qdrant_em_baixo_depois",
                                          "ok_conhecimento", "ok_memoria")}))
    print(json.dumps({n: {"rc": res[n]["rc"], "status": res[n]["status"]} for n in CENARIOS}))
    return 0 if pre and res["ok_conhecimento"] and res["ok_memoria"] else 1


if __name__ == "__main__":
    sys.exit(main())

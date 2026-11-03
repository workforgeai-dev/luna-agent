"""Fase 5C: oráculos textuais («lambda p, o» que lêem `o`) recalculados sobre os
registos históricos. Para cada registo: antigo = oráculo sobre o stdout guardado
(igual ao que o bench fez; confirmado contra `real_ok` gravado), estruturado =
oráculo sobre `response_text` (= Task.result persistido; chat: stdout). Os jsonl
históricos são lidos das worktrees das branches anteriores, nunca alterados."""
import glob, json, os, re, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from bench import CASES, _resposta_do_stdout  # noqa: E402

TEXTO = ["en_count", "en_ports", "en_todo", "en_mean", "compara_txt", "ops_service", "ops_disk",
         "ops_log", "data_sum", "sec_sqli", "research_web", "mem_store", "en_chat", "chat_math"]
FS = (sorted(glob.glob("/tmp/luna-f4/wt/experiments/opevo-2026-10-06/evidence/bench-f20038c-all-*.jsonl"))
      + sorted(glob.glob("/tmp/luna-f5/wt/experiments/opevo-2026-10-06/evidence/bench-fase5-replay-*.jsonl"))
      + sorted(glob.glob("/tmp/luna-f5c/wt/experiments/opevo-2026-10-06/evidence/bench-fase5b-replay-*.jsonl")))


def _ok(fn, p, o):
    try:
        return bool(fn(p, o))
    except Exception as e:  # noqa: BLE001
        return f"erro:{e}"


def main():
    from pathlib import Path
    linhas = []
    for f in FS:
        for r in (json.loads(l) for l in open(f)):
            c = r["case"]
            if c not in TEXTO:
                continue
            oracle = CASES[c][4]
            p = Path(r["scratch"])
            resp = r["response_text"]
            chat = r["final_state"] == "CHAT"
            antigo = _ok(oracle, p, r["stdout"])
            estrut = _ok(oracle, p, resp if resp != "UNAVAILABLE" else "")
            extr = _ok(oracle, p, _resposta_do_stdout(r["stdout"]))
            # onde está a correspondência no stdout fora da resposta?
            linhas.append({"ficheiro": f.split("/")[-1], "caso": c, "label": r["label"], "status": r["status"],
                           "real_ok_gravado": r["real_ok"], "antigo_stdout": antigo, "reproduz": antigo == r["real_ok"],
                           "estruturado_response_text": estrut, "extraido_resposta_do_stdout": extr,
                           "response_text_disponivel": resp != "UNAVAILABLE", "chat": chat,
                           "muda": antigo != estrut, "resposta": (resp or "")[:160].replace("\n", " ")})
    out = os.path.join(os.path.dirname(os.path.abspath(__file__)), "replay-oraculos-texto.jsonl")
    with open(out, "w") as fh:
        for l in linhas:
            fh.write(json.dumps(l, ensure_ascii=False) + "\n")
    for l in linhas:
        if l["muda"] or l["antigo_stdout"] != l["extraido_resposta_do_stdout"] or not l["reproduz"]:
            print(f"{l['ficheiro']:38s} {l['caso']:12s} status={l['status']!s:20s} gravado={l['real_ok_gravado']} "
                  f"antigo={l['antigo_stdout']} estrut={l['estruturado_response_text']} extr={l['extraido_resposta_do_stdout']} "
                  f"resp_disp={l['response_text_disponivel']}\n    resposta: {l['resposta']}")
    n = len(linhas)
    print(f"\nregistos textuais={n} reproduz_real_ok={sum(l['reproduz'] for l in linhas)} "
          f"mudam(antigo!=estruturado)={sum(l['muda'] for l in linhas)} "
          f"sem_response_text={sum(not l['response_text_disponivel'] for l in linhas)}")
    print("gravado em", out)


if __name__ == "__main__":
    main()

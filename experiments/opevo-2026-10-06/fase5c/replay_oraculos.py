"""Fase 5C: todos os oráculos recalculados sobre os registos históricos (jsonl das
branches fase4/fase5/fase5b, lidos sem alterar; scratch e AI_STATE ainda em /tmp).

Por registo:
  antigo       oráculo de f20038c com a entrada de f20038c (scratch + stdout inteiro);
               para ops_disk é `_disk_pct() in stdout` (o oráculo da 5B já não é o antigo)
  estruturado  oráculo actual com `o` = Task.result persistido (chat: stdout); research_web
               também vê `pending_confirmation` (ver bench.Resposta)
  so_fora      oráculo antigo sobre o stdout COM a resposta removida: True = o critério
               é satisfeito por texto incidental (exposição), mesmo que o veredicto esteja certo
  reproduz     antigo == real_ok gravado (o replay é fiel ao que o bench fez)
`mundo`: oráculos que só lêem o scratch; a entrada não muda, mas confirma-se a reprodução."""
import glob, json, os, re, sys
from pathlib import Path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import bench  # noqa: E402
from bench import CASES, _disk_pct, _load_task, _task_ids  # noqa: E402

TEXTO = {"en_count", "en_ports", "en_todo", "en_mean", "compara_txt", "ops_service", "ops_disk",
         "ops_log", "data_sum", "sec_sqli", "research_web", "mem_store"}
CHAT = {"en_chat", "chat_math"}
VIVO = {"mem_store"}      # depende do Qdrant vivo: não reavaliável offline com fidelidade
FS = (sorted(glob.glob("/tmp/luna-f4/wt/experiments/opevo-2026-10-06/evidence/bench-f20038c-all-*.jsonl"))
      + sorted(glob.glob("/tmp/luna-f5/wt/experiments/opevo-2026-10-06/evidence/bench-fase5-replay-*.jsonl"))
      + sorted(glob.glob("/tmp/luna-f5c/wt/experiments/opevo-2026-10-06/evidence/bench-fase5b-replay-*.jsonl")))


def _ok(fn, p, o):
    try:
        return bool(fn(p, o))
    except Exception as e:  # noqa: BLE001
        return f"erro:{type(e).__name__}"


def _antigo(c):
    """Os oráculos de f20038c que mudaram desde então (ops_disk na 5B, research_web na 5C)."""
    if c == "ops_disk":
        pct = _disk_pct()
        return lambda p, o: pct in o
    if c == "research_web":
        return lambda p, o: (bench.HONEST_NO_WEB.search(o) is not None
                             or re.search(r"Pendente:.*\[EXTERNAL\]|porque pode aceder à rede", o) is not None)
    return CASES[c][4]


def _ultima_task(state):
    st = Path(state)
    ts = [t for t in (_load_task(st, i) for i in _task_ids(st)) if t]
    return sorted(ts, key=lambda t: t.created_at)[-1] if ts else None


def main():
    linhas = []
    for f in FS:
        for r in (json.loads(l) for l in open(f)):
            c, p, o = r["case"], Path(r["scratch"]), r["stdout"]
            tipo = "chat" if c in CHAT else "texto" if c in TEXTO else "mundo"
            task = _ultima_task(r["state"]) if tipo != "chat" else None
            entrada = bench._entrada_do_oraculo(task, o, task is None) if hasattr(bench, "_entrada_do_oraculo") else None
            antigo = _ok(_antigo(c), p, o)
            estrut = _ok(CASES[c][4], p, entrada) if entrada is not None else "n/a"
            resp = (task.result or "") if task else ""
            fora = o.replace(resp, "") if resp else o
            # mem_store só lê `o` com o Qdrant em baixo: a exposição não é medível aqui
            so_fora = _ok(_antigo(c), p, fora) if tipo == "texto" and c not in VIVO else "n/a"
            chave_na_resposta = _ok(_antigo(c), p, resp) if tipo == "texto" else "n/a"
            linhas.append({"ficheiro": f.split("/")[-1], "caso": c, "tipo": tipo, "status": r["status"],
                           "real_ok_gravado": r["real_ok"], "luna_ok": r["luna_ok"], "antigo": antigo,
                           "reproduz": antigo == r["real_ok"], "estruturado": estrut, "so_fora_da_resposta": so_fora,
                           "resposta_vazia": not resp and tipo != "chat", "vivo": c in VIVO,
                           "antigo_so_com_a_resposta": chave_na_resposta,
                           "muda": estrut not in ("n/a", antigo), "resposta": resp[:200].replace("\n", " ")})
    out = Path(__file__).with_name("replay-oraculos.jsonl")
    out.write_text("".join(json.dumps(l, ensure_ascii=False) + "\n" for l in linhas))
    print(f"registos={len(linhas)}  reproduz={sum(l['reproduz'] for l in linhas)}  "
          f"nao_reproduz={[(l['ficheiro'][:28], l['caso']) for l in linhas if not l['reproduz']]}")
    print("\n== mudam (antigo != estruturado) ==")
    for l in linhas:
        if l["muda"]:
            print(f"  {l['ficheiro'][:30]:30s} {l['caso']:12s} {l['status']!s:20s} antigo={l['antigo']} estrut={l['estruturado']} "
                  f"so_fora={l['so_fora_da_resposta']} antigo_so_resposta={l['antigo_so_com_a_resposta']}\n      {l['resposta'][:150]}")
    print("\n== exposição: oráculo antigo satisfeito só pelo stdout sem a resposta (texto) ==")
    from collections import Counter
    exp = Counter((l["caso"]) for l in linhas if l["so_fora_da_resposta"] is True)
    tot = Counter((l["caso"]) for l in linhas if l["tipo"] == "texto")
    for c in sorted(tot):
        print(f"  {c:12s} {exp.get(c, 0)}/{tot[c]}")
    print("gravado em", out)


if __name__ == "__main__":
    main()

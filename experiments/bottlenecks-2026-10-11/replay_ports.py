"""Teto de autonomia do ports_qa nas respostas reais do en_ports (opevo-2026-10-06): o `ss`
não ficou gravado, por isso o estado é o dos portos que a própria resposta cita (uma resposta
coerente nunca pode dar False; True mede o que o vocabulário consegue provar)."""
import json, glob, re, sys, collections
sys.path.insert(0, "/home/elromeu/ai")
import agent.ports_qa as pq
from agent.file_qa import _afirmado
ob = pq.ports_obligations("check which ports are listening on this machine")[0]
cont, motivos = collections.Counter(), collections.Counter()
for f in sorted(glob.glob("/home/elromeu/ai/experiments/opevo-2026-10-06/evidence/*.jsonl")):
    for l in open(f):
        d = json.loads(l)
        if d["case"] != "en_ports":
            continue
        m = re.search(r"(?m)^● \S+.*\n((?:.*\n)*?)(?:Validação:|Erros:|\Z)", d["stdout"])
        resp = m.group(1).strip() if m else ""
        t = _afirmado(resp)
        rot = bool(pq._ROTULO.search(t))
        portos = {p for fr in re.split(r"(?<=[.!?])\s+|\n+", t) for _, _, p, _ in pq._mencoes(fr, rot)}
        e = {"tcp": portos, "udp": set()}
        ok, det = pq.ports_result(ob, [e, e], resp, pq.process_names())
        cont[ok] += 1
        motivos[det.split("; ", 1)[1][:70] if "; " in det else det] += 1
print(dict(cont))
for k, v in motivos.most_common(8):
    print(v, k)

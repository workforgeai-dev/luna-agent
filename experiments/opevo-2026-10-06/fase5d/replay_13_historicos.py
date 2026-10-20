import json, os
base = "fase5c/replay-oraculos.jsonl"
recs = [json.loads(l) for l in open(base) if json.loads(l).get("caso") == "ops_disk"]
hdr = f'{"#":>2}  {"ficheiro":40} {"status":21} {"rec":3} {"antg":4} {"estr":4} {"luna":4} {"repr":4}'
print(hdr)
for i, r in enumerate(recs, 1):
    f = lambda k: str(r[k])[0]
    print(f'{i:>2}  {r["ficheiro"]:40} {r["status"]:21} {f("real_ok_gravado"):3} {f("antigo"):4} {f("estruturado"):4} {f("luna_ok"):4} {f("reproduz"):4}')
print()
print("fidelidade replay (antigo==real_ok):", sum(r["reproduz"] for r in recs), "/13")
print("oraculo isolado True:", sum(bool(r["estruturado"]) for r in recs), "/13")
print("isolado refuta (antigo T -> estr F):", sum(1 for r in recs if r["antigo"] and not r["estruturado"]))
print("LUNA COMPLETED (luna_ok True):", sum(bool(r["luna_ok"]) for r in recs), "/13")
print("falsa falha (estr True mas luna False):", sum(1 for r in recs if r["estruturado"] and not r["luna_ok"]))

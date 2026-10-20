import json, sys
label = sys.argv[1]
f = f"evidence/bench-{label}.jsonl"
r = [json.loads(l) for l in open(f)][-1]
print("case          :", r["case"])
print("secs          :", r["secs"], "| status:", r["status"], "| real_ok:", r["real_ok"], "| luna_ok:", r["luna_ok"])
print("false_failure :", r["false_failure"], "| false_completion:", r["false_completion"])
print("route         :", r["route"], "| route_ok:", r["route_ok"])
print("selected_tool :", r["selected_tool"])
print("--- tool_calls (tool | args | ok | rc | erro) ---")
for c in r["tool_calls"]:
    args = c["args"]
    cmd = args.get("command") or args.get("cmd") or args
    print(f'  [{c["step_n"]}] {c["tool"]:8} ok={c["ok"]} rc={c["exit_code"]}  {str(cmd)[:120]}')
    if c["error"]:
        print("       erro:", c["error"][:160])
du = [c for c in r["tool_calls"] if "du " in str(c["args"]) or str(c["args"].get("command","")).strip().startswith("du")]
df = [c for c in r["tool_calls"] if "df" in str(c["args"])]
print("--- du invocado? ---", "SIM" if du else "NÃO", "| df invocado?", "SIM" if df else "NÃO")
print("--- response_text ---")
print((r["response_text"] or "")[:700])
print("--- verification_result ---", json.dumps(r["verification_result"], ensure_ascii=False)[:400])

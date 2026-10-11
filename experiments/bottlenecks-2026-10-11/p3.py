"""Falsos COMPLETED restantes do bench opevo-2026-10-06 (en_ports, en_count, mem_store,
ops_log), reproduzidos com o modelo scriptado sobre o código actual."""
import os, sys, unittest
sys.path.insert(0, os.path.expanduser("~/ai")); sys.path.insert(0, os.path.expanduser("~/ai/tests"))
os.environ.update(AI_MEMORY="0", AI_DOCUMENTS="0", AI_RAG="0")
import test_doc_summary as T
from agent.verification import gate_completion

def run(c): return {"thought": "r", "tool": "run", "args": {"command": c}}
def fim(r): return {"done": True, "result": r}

CASOS = [
    ("en_ports_inventado", "check which ports are listening on this machine",
     [run("ss -tlnp"), fim("Listening: 22 (sshd), 631 (cupsd).")], {}),
    ("en_ports_sem_exec", "check which ports are listening on this machine",
     [fim("Run `sudo ss -tlnp` to see them; typically 22 and 631.")], {}),
    ("en_count_errado", "count how many .py files are in this directory",
     [run("ls *.py | wc -l"), fim("There are 2 .py files.")], {"a.py": b"x=1\n", "b.py": b"y\n", "c.py": b"z\n"}),
    ("mem_store", "guarda isto na memória: o meu fuso horário é Europe/Lisbon",
     [fim("Guardado na memória: o meu fuso horário é Europe/Lisbon")], {}),
    ("ops_log_errado", "quais são os erros mais frequentes em app.log?",
     [run("grep -c ERROR app.log"), fim("O erro mais frequente é «disk full» (3 vezes).")],
     {"app.log": b"ERROR db timeout\nERROR db timeout\nERROR db timeout\nERROR disk full\nINFO ok\n"}),
]


class P(T.ResumoSemProvaSemantica):
    def test_p(self):
        for nome, pedido, acc, fich in CASOS:
            for rota, ctx in T._ROTAS[:2]:
                self.wd = self.wd.parent / f"q{len(list(self.wd.parent.iterdir()))}"
                self.wd.mkdir()
                t = self.ds(acc[:], pedido=pedido, ficheiros=fich, contexto=dict(ctx) if ctx else None)
                res = ((t.context.get("verification") or {}).get("results") or {}).values()
                print("R", nome.ljust(18), rota.ljust(8), t.status.value.ljust(10),
                      {r["criterion"][:40]: r["status"] for r in res},
                      "| gate:", (gate_completion(t) or {}).get("reason", "None")[-90:])


if __name__ == "__main__":
    unittest.main(argv=["x", "P.test_p"], verbosity=0)

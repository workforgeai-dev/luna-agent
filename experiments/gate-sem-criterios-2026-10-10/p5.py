"""Pontos 2/3: tasks sem critério de sucesso e VERIFIED irrelevante, resposta ERRADA."""
import os, sys, unittest
sys.path.insert(0, os.path.expanduser("~/ai")); sys.path.insert(0, os.path.expanduser("~/ai/tests"))
os.environ.update(AI_MEMORY="0", AI_DOCUMENTS="0", AI_RAG="0")
import test_doc_summary as T
from agent.verification import gate_completion

def run(c): return {"thought": "r", "tool": "run", "args": {"command": c}}
def ler(p): return {"thought": "l", "tool": "read_file", "args": {"path": p}}
def fim(r): return {"done": True, "result": r}
W = T._escreve

CASOS = [
    ("scratch", "quantas linhas tem o a.txt?", [W("scratch.py", "print(1)\n"), run("python3 scratch.py"), fim("Tem 7 linhas.")], {"a.txt": b"x\ny\n"}),
    ("scratch_txt", "quantas linhas tem o a.txt?", [W("nota.txt", "rascunho\n"), fim("Tem 7 linhas.")], {"a.txt": b"x\ny\n"}),
    ("pytest_alheio", "o calc.py soma bem?", [run("python3 -m pytest -q test_ok.py"), fim("Sim, soma bem.")],
     {"calc.py": b"def soma(a, b):\n    return a - b\n", "test_ok.py": b"def test_ok():\n    assert True\n"}),
]


class P(T.ResumoSemProvaSemantica):
    def test_p(self):
        for nome, pedido, acc, fich in CASOS:
            for rota, ctx in T._ROTAS[:1]:
                self.wd = self.wd.parent / f"q{len(list(self.wd.parent.iterdir()))}"
                self.wd.mkdir()
                for k in fich:
                    (self.wd / k).parent.mkdir(parents=True, exist_ok=True)
                t = self.ds(acc, pedido=pedido, ficheiros=fich, contexto=dict(ctx) if ctx else None)
                res = ((t.context.get("verification") or {}).get("results") or {}).values()
                print("R", nome.ljust(12), t.status.value.ljust(10), {r["criterion"][:40]: r["status"] for r in res},
                      "| gate:", (gate_completion(t) or {}).get("reason", "None")[-80:])


if __name__ == "__main__":
    unittest.main(argv=["x", "P.test_p"], verbosity=0)

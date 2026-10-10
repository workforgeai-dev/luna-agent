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
    ("grep_sim", "Verifica se a.txt contém maçã.", [run("grep maçã a.txt"), fim("Sim, a.txt contém maçã.")], {"a.txt": "maçã\npera\n".encode()}),
    ("grep_sim_errado", "Verifica se a.txt contém maçã.", [run("grep maçã a.txt"), fim("Não, não contém.")], {"a.txt": "maçã\npera\n".encode()}),
    ("diff_igual", "Diz-me se a.txt e b.txt são iguais.", [run("diff a.txt b.txt"), fim("São iguais.")], {"a.txt": b"x\n", "b.txt": b"x\n"}),
    ("wc", "quantas linhas tem a.txt?", [run("wc -l a.txt"), fim("2 linhas.")], {"a.txt": b"x\ny\n"}),
    ("ler_resp", "o que diz o a.txt?", [ler("a.txt"), fim("Diz x e y.")], {"a.txt": b"x\ny\n"}),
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

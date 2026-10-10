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
    ("compara_txt", "compara a.txt e b.txt e diz-me que linhas são diferentes",
     [ler("a.txt"), ler("b.txt"), fim("Os ficheiros são iguais.")], {"a.txt": b"um\ndois\n", "b.txt": b"um\ntres\n"}),
    ("en_todo", "find all TODO comments in the src folder",
     [run("grep -rn TODO src"), fim("There are no TODO comments.")], {"src/x.py": b"# TODO: fix\n"}),
    ("ops_disk", "quanto espaço em disco está a ser usado na partição /home?",
     [run("df -h /home"), fim("Estão usados 3 TB.")], {}),
    ("files_org", "organiza os ficheiros desta pasta em subpastas por extensão (txt/ e md/)",
     [run("mkdir -p txt md"), fim("Organizado.")], {"a.txt": b"a\n", "b.md": b"b\n"}),
    ("irrelevante", "corre os testes e diz-me se o calc.py está correcto",
     [W("test_outro.py", "def test_ok():\n    assert True\n"), run("python -m pytest -q test_outro.py"),
      fim("Sim, o calc.py está correcto.")], {"calc.py": b"def soma(a, b):\n    return a - b\n"}),
    ("explica", "explica o que faz o calc.py",
     [ler("calc.py"), fim("Multiplica dois números.")], {"calc.py": b"def soma(a, b):\n    return a - b\n"}),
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

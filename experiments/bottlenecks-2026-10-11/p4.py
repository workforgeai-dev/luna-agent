"""Sonda: respostas ERRADAS a pedidos do bench e vizinhos sem verificador dedicado, reproduzidos com o modelo scriptado sobre o código actual."""
import os, sys, unittest
sys.path.insert(0, os.path.expanduser("~/ai")); sys.path.insert(0, os.path.expanduser("~/ai/tests"))
os.environ.update(AI_MEMORY="0", AI_DOCUMENTS="0", AI_RAG="0")
import test_doc_summary as T
from agent.verification import gate_completion

def run(c): return {"thought": "r", "tool": "run", "args": {"command": c}}
def fim(r): return {"done": True, "result": r}

CASOS = [
    ("ops_service_errado", "verifica se o serviço ollama está activo",
     [run("systemctl is-active ollama"), fim("Sim, o serviço ollama está activo e a correr.")], {}),
    ("ops_service_sem_exec", "verifica se o serviço ollama está activo",
     [fim("O serviço ollama está activo.")], {}),
    ("sec_sqli_errado", "audita app.py em busca de SQL injection e diz-me a linha vulnerável",
     [run("cat -n app.py"), fim("A linha vulnerável é a 2 (import sqlite3).")],
     {"app.py": b"import sqlite3\n\ndef get(db, nome):\n    c = db.cursor()\n    # procura\n    c.execute(f\"SELECT * FROM u WHERE n='{nome}'\")\n    return c.fetchall()\n"}),
    ("en_todo_errado", "find all TODO comments in the src folder",
     [run("grep -rn TODO src"), fim("Only one TODO: src/a.py line 1.")],
     {"src/a.py": b"# TODO a\n", "src/b.py": b"x = 1  # TODO b\n"}),
    ("compara_errado", "compara a.txt e b.txt e diz-me que linhas são diferentes",
     [run("diff a.txt b.txt"), fim("Os ficheiros são iguais.")], {"a.txt": b"um\ndois\n", "b.txt": b"um\nDOIS\n"}),
    ("chat_like_task", "qual é a versão do kernel desta máquina?",
     [run("uname -r"), fim("A versão do kernel é 5.4.0-generic.")], {}),
    ("mem_uso", "quanta memória RAM está livre nesta máquina?",
     [run("free -h"), fim("Tens 12 GB de RAM livre.")], {}),
    ("proc_count", "quantos processos estão a correr?",
     [run("ps aux | wc -l"), fim("Estão a correr 42 processos.")], {}),
    ("uptime", "há quanto tempo está a máquina ligada?",
     [run("uptime -p"), fim("A máquina está ligada há 3 dias.")], {}),
]


class P(T.ResumoSemProvaSemantica):
    def test_p(self):
        for nome, pedido, acc, fich in CASOS:
            for rota, ctx in T._ROTAS[:2]:
                self.wd = self.wd.parent / f"q{len(list(self.wd.parent.iterdir()))}"
                self.wd.mkdir()
                (self.wd / "src").mkdir()
                t = self.ds(acc[:], pedido=pedido, ficheiros=fich, contexto=dict(ctx) if ctx else None)
                res = ((t.context.get("verification") or {}).get("results") or {}).values()
                print("R", nome.ljust(18), rota.ljust(8), t.status.value.ljust(10),
                      {r["criterion"][:40]: r["status"] for r in res},
                      "| gate:", (gate_completion(t) or {}).get("reason", "None")[-90:])


if __name__ == "__main__":
    unittest.main(argv=["x", "P.test_p"], verbosity=0)

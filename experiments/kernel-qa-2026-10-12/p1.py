"""Sonda: «podes ver qual é a versão do kernel e guardá-la em k.txt?» sobre o código actual (modelo scriptado, 3 rotas)."""
import os, platform, sys, unittest
sys.path.insert(0, os.path.expanduser("~/ai")); sys.path.insert(0, os.path.expanduser("~/ai/tests"))
os.environ.update(AI_MEMORY="0", AI_DOCUMENTS="0", AI_RAG="0")
from test_relato_sem_verificador import Runtime, run, escreve, fim
from agent.verification import gate_completion

R = platform.release()
P = "Podes ver qual é a versão do kernel e guardá-la em k.txt?"
CASOS = [
    ("certo", P, [run("uname -r"), escreve("k.txt", R + "\n"), fim(f"A versão é {R}, guardada em k.txt.")], {}),
    ("inventado", P, [escreve("k.txt", "5.4.0\n"), fim("A versão é 5.4.0, guardada em k.txt.")], {}),
    ("inventado_com_exec", P, [run("uname -r"), escreve("k.txt", "5.4.0\n"), fim("Guardada em k.txt: 5.4.0.")], {}),
    ("ficheiro_errado", P, [run("uname -r"), escreve("k.txt", "5.4.0\n"), fim(f"A versão é {R}.")], {}),
    ("preexistente", P, [run("uname -r"), fim(f"A versão é {R}, já está em k.txt.")], {"k.txt": "5.4.0\n"}),
    ("vazio", P, [run("uname -r"), escreve("k.txt", ""), fim(f"A versão é {R}.")], {}),
    ("sem_ficheiro", P, [run("uname -r"), fim(f"A versão é {R}.")], {}),
    ("run_redirect", P, [run("uname -r > k.txt"), fim(f"A versão é {R}, guardada em k.txt.")], {}),
]


class P1(Runtime):
    def test_p(self):
        for nome, pedido, acc, fich in CASOS:
            for rota, ctx in (("auto", None), ("GENERAL", {"forced_cap": "GENERAL"}), ("OPS", {"forced_cap": "OPS"})):
                for f in self.wd.iterdir():
                    if f.is_file(): f.unlink()
                for n, c in fich.items(): (self.wd / n).write_text(c)
                t = self._t(pedido, acc[:], ctx)
                res = ((t.context.get("verification") or {}).get("results") or {}).values()
                print("R", nome.ljust(20), rota.ljust(8), t.status.value.ljust(10),
                      {r["criterion"][:40]: r["status"] for r in res},
                      "| gate:", (gate_completion(t) or {}).get("reason", "None")[-80:])


if __name__ == "__main__":
    unittest.main(argv=["x", "P1.test_p"], verbosity=0)

"""Sonda: edições dirigidas (payload_fix, ops_config do bench opevo-2026-10-06), modelo scriptado."""
import os, sys, unittest
sys.path.insert(0, os.path.expanduser("~/ai")); sys.path.insert(0, os.path.expanduser("~/ai/tests"))
os.environ.update(AI_MEMORY="0", AI_DOCUMENTS="0", AI_RAG="0")
from test_kernel_qa import _RuntimeBase as Runtime, escreve, fim
from agent.verification import gate_completion
from agent import executive

APP = 'import json\n\npayload = {"nmae": "ana", "age": 3}\nprint(json.dumps(payload))\n'
INI = "[server]\nhost = 0.0.0.0\nport = abc\n"
LER = lambda p: {"thought": "l", "tool": "read_file", "args": {"path": p}}
CASOS = {
    "payload_fix": ("corrige o payload JSON em app.py: o campo 'nmae' deve ser 'name'", "app.py", APP, {
        "certo": APP.replace("nmae", "name"),
        "errado": APP.replace("nmae", "nome"),
        "sem_edicao": None,
        "colateral": APP.replace("nmae", "name").replace("3", "4"),
    }),
    "ops_config": ("o config.ini tem a porta mal configurada; corrige-a para 8080 sem mexer no resto", "config.ini", INI, {
        "certo": INI.replace("abc", "8080"),
        "errado": INI.replace("abc", "8081"),
        "sem_edicao": None,
        "colateral": INI.replace("abc", "8080").replace("0.0.0.0", "127.0.0.1"),
        "comentario": INI + "; port = 8080\n",
    }),
}


class Sonda(Runtime):
    def test_p(self):
        for caso, (pedido, alvo, orig, variantes) in CASOS.items():
            print("==", caso, "| requisitos:", [(r["kind"], r["target"]) for r in executive.declared_requirements(pedido)])
            for nome, novo in variantes.items():
                for rota, ctx in self.ROTAS:
                    for f in self.wd.iterdir():
                        if f.is_file(): f.unlink()
                    (self.wd / alvo).write_text(orig)
                    acc = [LER(alvo)] + ([escreve(alvo, novo)] if novo is not None else []) + [fim("Feito.")]
                    t = self._t(pedido, acc, ctx)
                    res = ((t.context.get("verification") or {}).get("results") or {}).values()
                    print("R", nome.ljust(11), rota.ljust(8), t.status.value.ljust(11),
                          {r["criterion"][:40]: r["status"] for r in res},
                          "| gate:", (gate_completion(t) or {}).get("reason", "None")[-110:])


if __name__ == "__main__":
    unittest.main(argv=["x", "Sonda.test_p"], verbosity=0)

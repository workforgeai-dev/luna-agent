"""Sonda §42: ops_log com `error_report.txt` não pedido (bench gatefix2/3, live: INCOMPLETE com DATA VERIFIED)."""
import os, sys, unittest
sys.path.insert(0, os.path.expanduser("~/ai")); sys.path.insert(0, os.path.expanduser("~/ai/tests"))
os.environ.update(AI_MEMORY="0", AI_DOCUMENTS="0", AI_RAG="0")
from test_kernel_qa import _RuntimeBase as Runtime, escreve, fim
from agent.verification import gate_completion

APP_LOG = ("2026-10-01 10:00:01 INFO start\n2026-10-01 10:00:02 ERROR db timeout\n"
           "2026-10-01 10:00:03 WARN slow\n2026-10-01 10:00:04 ERROR db timeout\n"
           "2026-10-01 10:00:05 ERROR disk full\n2026-10-01 10:00:06 INFO ok\n"
           "2026-10-01 10:00:07 ERROR db timeout\n")
P = "analisa app.log: quantos erros há e qual é o erro mais frequente?"
LER = {"thought": "l", "tool": "read_file", "args": {"path": "app.log"}}
REL = "Relatório\n\nTotal de erros encontrados: 4\n\nErro mais frequente: db timeout (3 vezes)\n"
REL_ERRADO = "Relatório\n\nTotal de erros encontrados: 7\n\nErro mais frequente: disk full\n"
CERTA = "Encontrei 4 erros no app.log. O erro mais frequente é 'db timeout', que ocorre 3 vezes."
CASOS = [
    ("sem_relatorio", [LER, fim(CERTA)]),
    ("relatorio_certo", [LER, escreve("error_report.txt", REL), fim(CERTA + " Relatório guardado em error_report.txt.")]),
    ("relatorio_errado", [LER, escreve("error_report.txt", REL_ERRADO), fim(CERTA + " Relatório guardado em error_report.txt.")]),
    ("resposta_errada", [LER, escreve("error_report.txt", REL), fim("Encontrei 7 erros; o mais frequente é disk full.")]),
    ("so_relatorio", [LER, escreve("error_report.txt", REL), fim("Relatório guardado em error_report.txt.")]),
]


class Sonda(Runtime):
    def test_p(self):
        for nome, acc in CASOS:
            for rota, ctx in self.ROTAS:
                for f in self.wd.iterdir():
                    if f.is_file(): f.unlink()
                (self.wd / "app.log").write_text(APP_LOG)
                t = self._t(P, acc[:], ctx)
                res = ((t.context.get("verification") or {}).get("results") or {}).values()
                print("R", nome.ljust(18), rota.ljust(8), t.status.value.ljust(10),
                      {r["criterion"][:30]: r["status"] for r in res},
                      "| gate:", (gate_completion(t) or {}).get("reason", "None")[-150:])


if __name__ == "__main__":
    unittest.main(argv=["x", "Sonda.test_p"], verbosity=0)

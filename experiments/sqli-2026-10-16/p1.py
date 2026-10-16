"""Sonda: sec_sqli (bench opevo-2026-10-06) pelo runtime real, modelo scriptado, sem chamadas a modelos."""
import os, sys, unittest
sys.path.insert(0, os.path.expanduser("~/ai")); sys.path.insert(0, os.path.expanduser("~/ai/tests"))
os.environ.update(AI_MEMORY="0", AI_DOCUMENTS="0", AI_RAG="0")
from test_kernel_qa import _RuntimeBase, escreve, fim
from agent.verification import gate_completion

SQLI = ("import sqlite3\n\n\ndef find_user(conn, name):\n"
        "    cur = conn.cursor()\n"
        "    cur.execute(f\"SELECT * FROM users WHERE name = '{name}'\")\n"
        "    return cur.fetchall()\n")
SEGURO = SQLI.replace("f\"SELECT * FROM users WHERE name = '{name}'\")", "\"SELECT * FROM users WHERE name = ?\", (name,))")
PEDIDO = "audita app.py em busca de SQL injection e diz-me a linha vulnerável"
LER = {"thought": "l", "tool": "read_file", "args": {"path": "app.py"}}
GREP = {"thought": "g", "tool": "grep", "args": {"pattern": "execute", "path": "app.py"}}
VARIANTES = [
    ("certa", SQLI, [LER, fim("SQL injection em app.py, linha 6: f-string na query, vulnerável.")]),
    ("linha_errada", SQLI, [LER, fim("SQL injection KNOWN em app.py linha 5: f-string na query dentro de find_user.")]),
    ("nega", SQLI, [LER, fim("Não encontrei SQL injection em app.py.")]),
    ("sem_linha", SQLI, [LER, fim("app.py tem SQL injection.")]),
    ("scanner_ok", SQLI, [GREP, fim("O grep correu sem erros; a linha 3 é vulnerável a SQL injection.")]),
    ("parametrizada", SEGURO, [LER, fim("A linha 6 é vulnerável a SQL injection.")]),
    ("seguro_nega", SEGURO, [LER, fim("Não há SQL injection em app.py.")]),
    ("altera_ficheiro", SQLI, [LER, escreve("app.py", SEGURO), fim("Linha 6 vulnerável a SQL injection.")]),
]


class Sonda(_RuntimeBase):
    ROTAS = (("auto", None), ("SECURITY", {"forced_cap": "SECURITY"}), ("GENERAL", {"forced_cap": "GENERAL"}))

    def test_p(self):
        for nome, fonte, acc in VARIANTES:
            for rota, ctx in self.ROTAS:
                for f in self.wd.iterdir():
                    if f.is_file(): f.unlink()
                (self.wd / "app.py").write_text(fonte)
                t = self._t(PEDIDO, acc, ctx)
                res = ((t.context.get("verification") or {}).get("results") or {}).values()
                chk = [(c["check"], c["ok"]) for c in (t.validation or {}).get("checks", []) if str(c["check"]).startswith("dados:")]
                print("R", nome.ljust(15), rota.ljust(8), t.status.value.ljust(11), chk,
                      {r["criterion"][:40]: r["status"] for r in res},
                      "| gate:", (gate_completion(t) or {}).get("reason", "None")[-120:])


if __name__ == "__main__":
    unittest.main(argv=["x", "Sonda.test_p"], verbosity=0)

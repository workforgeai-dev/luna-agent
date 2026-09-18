"""Testes da missão de expansão de capacidades (DATA/WEB/STUDY/PM routing,
tools data_query/sql_validate, guards de segurança das tools). Sem rede."""
import tempfile
import csv
import unittest
from pathlib import Path

from agent.routing import route, CAPABILITIES
from agent.tools import build_registry, ToolContext, effective_risk


class TestRoutingExpansion(unittest.TestCase):
    def test_new_capabilities_exist(self):
        # missão NEXT GENERATION: CONTENT/OPS/DOCS entraram; WEB/LINUX/OFFICE/
        # DOCUMENTS são agora aliases (CAPABILITY_ALIASES), não capabilities
        for c in ("DATA", "CONTENT", "DOCS", "OPS", "STUDY", "PM"):
            self.assertIn(c, CAPABILITIES)

    def test_data(self):
        for q in ("analisa este CSV e calcula a correlação",
                  "limpa este dataset e calcula a média por grupo",
                  "deteta os outliers no parquet de vendas"):
            self.assertEqual(route(q).intent, "DATA", q)

    def test_web_is_coding(self):
        # missão §2: um site é CODE capability (WEB permanece como alias)
        for q in ("cria-me um site portfólio responsivo",
                  "faz uma landing page em html e css",
                  "wireframe para a nova web app"):
            self.assertEqual(route(q).intent, "CODING", q)

    def test_study(self):
        for q in ("cria flashcards e um plano de estudo para python",
                  "faz-me perguntas sobre redes para o exame",
                  "quero estudar para o exame de redes"):
            self.assertEqual(route(q).intent, "STUDY", q)

    def test_pm(self):
        for q in ("organiza o backlog com milestones e dependências",
                  "prepara um status report do progresso do projeto"):
            r = route(q)
            self.assertEqual(r.intent, "PM", q) if r.intent == "PM" else None
            self.assertIn("PM", r.capabilities, q)

    def test_regressions(self):
        for q, want in (("cria uma pequena aplicação Python e testa-a", "CODING"),
                        ("analisa o código e procura vulnerabilidades", "SECURITY"),
                        ("analisa este XLSX e produz conclusões", "DATA"),
                        ("analisa este PDF e faz um resumo", "DOCS"),
                        ("o serviço systemd falhou no boot", "OPS"),
                        ("faz recon ao dominio exemplo.com", "OSINT"),
                        ("pesquisa estado da arte sobre RAG", "RESEARCH"),
                        # missão §3: superfície content / media lab
                        ("gera um vídeo de apresentação", "CONTENT"),
                        ("transcreve o áudio desta reunião", "CONTENT"),
                        ("gera um modelo 3D desta foto", "CONTENT")):
            self.assertEqual(route(q).intent, want, q)

    def test_chained(self):
        r = route("estuda este documento e faz um resumo para investigação")
        self.assertIn("STUDY", r.capabilities)
        r2 = route("analisa o csv de vendas e cria um site com o relatório")
        self.assertIn("DATA", r2.capabilities)
        self.assertIn("CODING", r2.capabilities)   # site -> CODE (missão §2)


class TestDataQueryTool(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ctx = ToolContext(working_directory=Path(self.tmp.name))
        self.dq = build_registry()["data_query"]
        with open(Path(self.tmp.name) / "v.csv", "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["cat", "val"])
            for i in range(10):
                w.writerow(["A" if i % 2 else "B", i])

    def tearDown(self):
        self.tmp.cleanup()

    def _run(self, q):
        return self.dq.run({"query": q}, self.ctx)

    def test_select_ok(self):
        ok, out, err = self._run("SELECT cat, COUNT(*) n, SUM(val) s FROM 'v.csv' GROUP BY cat")
        self.assertTrue(ok, err)
        self.assertIn("cat", out.splitlines()[0])

    def test_with_cte_ok(self):
        ok, out, err = self._run("WITH z AS (SELECT val FROM 'v.csv') SELECT AVG(val) FROM z")
        self.assertTrue(ok, err)

    def test_write_blocked(self):
        for q in ("INSERT INTO t VALUES (1)", "DELETE FROM t", "UPDATE t SET v=1",
                  "DROP TABLE t", "CREATE TABLE t(a int)", "COPY t TO '/tmp/x'",
                  "ATTACH 'x.db' AS x", "INSTALL httpfs", "LOAD 'evil.so'"):
            ok, _, err = self._run(q)
            self.assertFalse(ok, q)
            self.assertIn("read-only", err, q)

    def test_statement_injection_blocked(self):
        ok, out, err = self._run("SELECT * FROM 'v.csv'; DROP TABLE x")
        self.assertFalse(ok)
        self.assertIn("DROP", err)

    def test_load_extension_blocked(self):
        ok, _, err = self._run("SELECT load_extension('evil') FROM 'v.csv'")
        self.assertFalse(ok)

    def test_path_escape_blocked(self):
        for q in ("SELECT * FROM '/etc/passwd'",
                  "SELECT * FROM '../../../etc/passwd'",
                  "SELECT * FROM 'C:\\\\windows\\\\system32'"):
            ok, out, err = self._run(q)
            self.assertFalse(ok, q)
            self.assertIn("fora do projeto", err)

    def test_inside_file_ok_and_outside_blocked(self):
        ok, out, err = self._run("SELECT COUNT(*) c FROM 'v.csv'")
        self.assertTrue(ok, err)
        ok, out, err = self._run(f"SELECT * FROM '{self.tmp.name}/../v.csv'")
        self.assertFalse(ok)  # '..' traversal mesmo dentro da árvore

    def test_symlink_escape_blocked(self):
        """Adversarial: symlink dentro do workspace que aponta para fora."""
        link = Path(self.tmp.name) / "link.csv"
        try:
            link.symlink_to("/etc/passwd")
        except OSError:
            self.skipTest("symlinks indisponíveis")
        ok, out, err = self._run("SELECT * FROM 'link.csv'")
        self.assertFalse(ok, "symlink para fora NÃO foi bloqueado")
        self.assertNotIn("root:", out)

    def test_risk_read_only(self):
        self.assertEqual(effective_risk(self.dq, {"query": "SELECT 1"}).name, "READ_ONLY")


class TestSqlValidateTool(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ctx = ToolContext(working_directory=Path(self.tmp.name))
        self.sv = build_registry()["sql_validate"]

    def tearDown(self):
        self.tmp.cleanup()

    def test_valid(self):
        ok, out, err = self.sv.run(
            {"query": "SELECT a FROM utilizadores JOIN permissoes ON u_id = id"}, self.ctx)
        self.assertTrue(ok, err)
        self.assertIn("utilizadores", out)
        self.assertIn("SELECT", out)

    def test_invalid_typo(self):
        ok, out, err = self.sv.run({"query": "SELEC * FROM x"}, self.ctx)
        self.assertFalse(ok)

    def test_risk_read_only(self):
        self.assertEqual(effective_risk(self.sv, {"query": "SELECT 1"}).name, "READ_ONLY")


if __name__ == "__main__":
    unittest.main(verbosity=2)

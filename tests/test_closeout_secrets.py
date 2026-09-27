"""Closeout final §7: contrato de segredos.

Detecção heurística (`looks_secret`): redige o I/O das tools antes de o modelo
o ver e antes de ser persistido, e recusa escrever um segredo literal. Código
que só MANIPULA credenciais (`token = get_token()`, `api_key =
os.environ["API_KEY"]`) não é segredo: era recusado pelo write_file e redigido
na leitura, o que impedia o agente de trabalhar em código normal.
"""
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("AI_MEMORY", "0")
os.environ.setdefault("AI_DOCUMENTS", "0")
os.environ.setdefault("AI_RAG", "0")

import agent.runtime as rt_mod                                   # noqa: E402
from agent.config import AgentConfig                             # noqa: E402
from agent.contracts import Autonomy, Task                       # noqa: E402
from agent.knowledge import looks_secret, redact_secrets         # noqa: E402
from agent.runtime import AgentRuntime                           # noqa: E402
from agent.tools import ToolContext, _write_file                 # noqa: E402

_ORIG = (rt_mod.make_plan, rt_mod.next_action)
AWS = "AKIAABCDEFGHIJKLMNOP"


def tearDownModule():
    rt_mod.make_plan, rt_mod.next_action = _ORIG


class CodigoNaoESegredo(unittest.TestCase):
    CODIGO = ['token = get_token()', 'api_key = os.environ["API_KEY"]',
              'API_KEY = os.environ["API_KEY"]', 'password = getpass.getpass()',
              'body["max_tokens"] = max_tokens', 'resp = llm(p, max_tokens=max_tokens)',
              '"est_tokens": self.est_tokens, "budget_tokens": self.budget_tokens}']
    LITERAIS = ['password=hunter22', 'api_key = "sk_live_abcdef123456"',
                'DB_PASSWORD=prod_pass_2024', "SECRET_KEY = 'django-insecure-abc123'",
                'client_secret: abcd1234efgh', 'export GITHUB_TOKEN=abcdef123456',
                'password: "changeme"', 'o token de acesso é abc123def456', AWS]

    def test_expressoes_de_codigo_nao_sao_segredo(self):
        with tempfile.TemporaryDirectory() as d:
            ctx = ToolContext(Path(d), 5)
            for linha in self.CODIGO:
                with self.subTest(linha=linha):
                    self.assertFalse(looks_secret(linha))
                    ok, _, err = _write_file({"path": "a.py", "content": linha + "\n"}, ctx)
                    self.assertTrue(ok, err)

    def test_literais_continuam_redigidos_e_recusados(self):
        with tempfile.TemporaryDirectory() as d:
            ctx = ToolContext(Path(d), 5)
            for linha in self.LITERAIS:
                with self.subTest(linha=linha):
                    self.assertTrue(looks_secret(linha))
                    self.assertIn("«[redigido]»", redact_secrets(linha))
                    ok, _, _ = _write_file({"path": "a.py", "content": linha + "\n"}, ctx)
                    self.assertFalse(ok)


class SegredoNaoChegaAoModeloNemAoDisco(unittest.TestCase):
    def test_leitura_de_segredo_e_redigida_antes_do_modelo_e_do_estado(self):
        with tempfile.TemporaryDirectory() as d:
            wd = Path(d) / "wd"
            wd.mkdir()
            (wd / "cfg.env").write_text(f"AWS_KEY={AWS}\n")
            cfg = AgentConfig(state_root=Path(d) / "state")
            cfg.mcp_enabled = False
            cfg.rag_enabled = False
            cfg = cfg.ensure()
            vistos = []
            seq = [{"tool": "read_file", "args": {"path": "cfg.env"}},
                   {"tool": "run", "args": {"command": "cat cfg.env"}}]
            rt_mod.make_plan = lambda *a, **k: ["ler", "cat"]

            def next_action(*a, **k):
                vistos.append(repr((a, k)))
                return seq.pop(0) if seq else {"done": True, "result": "lido"}
            rt_mod.next_action = next_action
            rt = AgentRuntime(cfg, lambda *a: True)
            rt.progress = lambda *a, **k: None
            rt.run(Task(request="mostra o cfg.env", working_directory=str(wd),
                        autonomy=Autonomy.AUTONOMOUS))
            self.assertGreaterEqual(len(vistos), 3)
            self.assertFalse([v for v in vistos if AWS in v])
            r = subprocess.run(["grep", "-rl", AWS, str(cfg.state_root)],
                               capture_output=True, text=True)
            self.assertTrue(any(cfg.state_root.rglob("*.json")))
            self.assertEqual((r.returncode, r.stdout), (1, ""))


class RedacaoPreservaONome(unittest.TestCase):
    """Closeout §43: `API_TOKEN=valor` -> `API_TOKEN=«[redigido]»`. O nome diz
    que credencial estava ali; o valor nunca sobrevive."""

    def test_nome_preservado_valor_redigido(self):
        for texto, esperado in [
                ("API_TOKEN=abc123def", "API_TOKEN=«[redigido]»"),
                ("export API_TOKEN=abc123def", "export API_TOKEN=«[redigido]»"),
                ('DB_PASSWORD="s3cr3t-99"', "DB_PASSWORD=«[redigido]»"),
                ("client_secret: 'abcdef123'", "client_secret: «[redigido]»"),
                ("AWS_SECRET_ACCESS_KEY=AKIAABCDEFGHIJKLMNOP", "AWS_SECRET_ACCESS_KEY=«[redigido]»"),
                ("password: hunter22", "password: «[redigido]»"),
                ("a=1\nSTAGING_TOKEN=x9y8z7w6v5\nb=2", "a=1\nSTAGING_TOKEN=«[redigido]»\nb=2")]:
            with self.subTest(texto=texto):
                self.assertEqual(esperado, redact_secrets(texto))

    def test_valor_nunca_sobrevive(self):
        for texto, valor in [("API_TOKEN=abc123def", "abc123def"),
                             ("token=tok_1234567890abcdef", "tok_1234567890abcdef"),
                             ("key: sk-abcdefghijklmnopqrstuvwx", "sk-abcdefghijklmnopqrstuvwx")]:
            with self.subTest(texto=texto):
                self.assertNotIn(valor, redact_secrets(texto))

    def test_formas_sem_nome_inalteradas(self):
        for texto, esperado in [
                ("sk-abcdefghijklmnopqrstuvwx", "«[redigido]»"),
                ("ghp_abcdefghijklmnopqrstuvwxyz", "«[redigido]»"),
                ("user: admin / password: hunter22", "«[redigido]»"),
                ("password  x1y2z3w4", "«[redigido]»"),
                ("token = get_token()", "token = get_token()"),
                ("max_tokens=max_tokens", "max_tokens=max_tokens")]:
            with self.subTest(texto=texto):
                self.assertEqual(esperado, redact_secrets(texto))


class RoutingDeCredenciais(unittest.TestCase):
    """Closeout §43: segredos/credenciais/.env vão para SECURITY com contexto
    (exposição, auditoria, .env real); uma palavra isolada não chega."""

    def test_positivos(self):
        from agent.routing import route
        for pedido in ["audita o .env à procura de segredos expostos",
                       "mostra-me o conteúdo do .env",
                       "verifica se há credenciais hardcoded no repo",
                       "a API key do stripe foi exposta, roda-a",
                       "procura tokens e passwords em config/",
                       "a password da BD está em claro no settings",
                       "rotate the leaked AWS credentials",
                       "scan the repo for hardcoded secrets",
                       "o token de acesso vazou no log",
                       "o token expirou e foi revogado"]:
            with self.subTest(pedido=pedido):
                self.assertEqual("SECURITY", route(pedido).intent, route(pedido).matched)

    def test_negativos(self):
        from agent.routing import route
        for pedido in ["escreve um token de exemplo no README",
                       "lista os tokens do tokenizer",
                       "conta os tokens deste texto",
                       "verifica quantos tokens tem o prompt",
                       "o limite de max_tokens é 4096?",
                       "cria um .env.example com as variáveis",
                       "gera uma password forte",
                       "lê config.env",
                       "instala python-dotenv",
                       "a password é obrigatória no formulário"]:
            with self.subTest(pedido=pedido):
                self.assertNotEqual("SECURITY", route(pedido).intent, route(pedido).matched)

    def test_explicavel(self):
        from agent.routing import route
        self.assertIn("credenciais", " ".join(route(
            "verifica se há credenciais hardcoded no repo").matched))


if __name__ == "__main__":
    unittest.main()

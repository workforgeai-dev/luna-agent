"""Testes do hardening de secret detection (missão production hardening §3).
Prosa PT/EN com keyword+valor, env-vars credenciais, pares user/password,
e o conjunto de falsos-positivos intoleráveis."""
import unittest

from agent.knowledge import looks_secret, redact_secrets


class TestSecretProse(unittest.TestCase):
    def test_prose_pt_en_detected(self):
        for t in ("o token de acesso é abc123def456",
                  "a password é SuperSecret99",
                  "the secret is abc123def9",
                  "a senha do deploy: ghp_abcdefghijklmnopqrstuvwxyz1234"):
            self.assertTrue(looks_secret(t), t)

    def test_credential_envvars(self):
        for t in ("DB_PASS=Sup3rSecret99", "STAGING_TOKEN=abc123def456",
                  "API_KEY_V2='sk-live-abc123'"):
            self.assertTrue(looks_secret(t), t)

    def test_user_password_pair(self):
        self.assertTrue(looks_secret("user: admin / password: hunter2x"))
        self.assertTrue(looks_secret("login=admin,password=abc123def"))

    def test_structured_json_yaml(self):
        for t in ('{"api_key": "abc123def456"}',
                  "credentials:\n  password: hunter2xyz"):
            self.assertTrue(looks_secret(t), t)


class TestSecretFalsePositives(unittest.TestCase):
    def test_normal_text_not_flagged(self):
        for t in ("a password é obrigatória",
                  "o token expira amanhã",
                  "KEY=value",
                  "o secret do projeto está bem guardado",
                  "explica-me como funciona o token JWT",
                  "password policy updated",
                  "A password foi alterada com sucesso.",
                  "a chave do problema é a memória",
                  "que token devo usar para o deploy?"):
            self.assertFalse(looks_secret(t), t)

    def test_redact_prose(self):
        out = redact_secrets("config com o token de acesso é abc123def456 e mais texto")
        self.assertNotIn("abc123def456", out)
        self.assertIn("«[redigido]»", out)


if __name__ == "__main__":
    unittest.main(verbosity=2)

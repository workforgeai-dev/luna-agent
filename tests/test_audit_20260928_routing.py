"""Audit 2026-09-28: «handshake» é vocabulário de redes. Só encaminha para
SECURITY com contexto wireless/ofensivo na mesma frase."""
import unittest

from agent.routing import route


class HandshakeNaoEOfensivoPorSi(unittest.TestCase):
    NAO_SECURITY = ("Explica o TCP handshake",
                    "explica-me como funciona o TCP handshake",
                    "explica o TLS handshake em HTTPS",
                    "o que é o three-way handshake?",
                    "porque é que o handshake TLS demora tanto no meu servidor nginx",
                    "implementa um handshake TCP em Python")

    SECURITY = ("captura o handshake WPA2 da rede de teste do lab",
                "crack do handshake wpa com hashcat",
                "captura um handshake",
                "faz deauth e captura o handshake",
                "como capturar o handshake da minha rede wifi de teste",
                "analisa o handshake.cap",
                "obtém o PMKID e o handshake")

    def test_redes_nao_vai_para_security(self):
        for p in self.NAO_SECURITY:
            with self.subTest(p=p):
                self.assertNotEqual(route(p).intent, "SECURITY")

    def test_ofensivo_continua_security(self):
        for p in self.SECURITY:
            with self.subTest(p=p):
                self.assertEqual(route(p).intent, "SECURITY")


if __name__ == "__main__":
    unittest.main()

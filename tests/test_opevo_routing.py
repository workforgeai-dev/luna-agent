"""Opevo 2026-10-06: regressões de routing reproduzidas no benchmark real
(experiments/opevo-2026-10-06). Dois defeitos de classe:

1. Termos polissémicos («logo», «payload», «leak», «compara», «filtro»,
   «serviço», «memória», «gráfico», «vendas»...) disparavam domínios
   especializados sem qualificador e mudavam modelo, verificação e
   placement (ex.: «cria um logo.txt» -> CONTENT -> job de media).
2. Imperativos EN sem marca morfológica («count/find/check ...») caíam no chat
   e o utilizador recebia um tutorial em vez da execução.
"""
from __future__ import annotations

import unittest

from agent.routing import route, wants_chat


class TermosPolissemicosSemContexto(unittest.TestCase):
    """Sem qualificador na mesma frase, o termo não conta para o domínio."""

    CASOS = [
        ("cria um logo.txt com o nome do projeto", "CONTENT"),
        ("faz backup da pasta docs e logo depois apaga os .tmp", "CONTENT"),
        ("o payload JSON da API está a vir vazio, corrige o handler em app.py", "SECURITY"),
        ("tenho uma fuga de memória no meu script python, ajuda-me a encontrá-la", "OSINT"),
        ("este programa em C tem um memory leak, corrige-o", "OSINT"),
        ("compara os ficheiros a.txt e b.txt e diz-me as diferenças", "RESEARCH"),
        ("aplica um filtro às linhas de vendas.csv com valor acima de 100", "CONTENT"),
        ("o serviço de apoio ao cliente respondeu mal, escreve uma reclamação em reclamacao.md", "OPS"),
        ("guarda isto na memória: o meu fuso horário é Europe/Lisbon", "OPS"),
        ("resume o processo de candidatura descrito em candidatura.md", "OPS"),
        ("as fontes do site estão desformatadas, corrige o css", "RESEARCH"),
        ("a rede social do projeto precisa de um post, escreve-o em post.md", "OPS"),
        ("qual é a previsão do tempo para amanhã em Lisboa?", "DATA"),
    ]

    def test_dominio_nao_dispara(self):
        for pedido, proibido in self.CASOS:
            with self.subTest(pedido=pedido):
                self.assertNotIn(proibido, route(pedido).capabilities)


class TermosPolissemicosComContexto(unittest.TestCase):
    """Com o qualificador certo, o domínio especializado mantém-se."""

    CASOS = [
        ("cria um logótipo para a minha padaria", "CONTENT"),
        ("gera um payload de XSS para testar o formulário", "SECURITY"),
        ("verifica se o meu email aparece em algum leak de dados", "OSINT"),
        ("pesquisa na web as diferenças entre Qdrant e Milvus", "RESEARCH"),
        ("compara Qdrant e Milvus com fontes na internet", "RESEARCH"),
        ("aplica um filtro vintage à foto praia.jpg", "CONTENT"),
        ("reinicia o serviço nginx no systemd", "OPS"),
        ("que processos estão a usar mais memória?", "OPS"),
        ("faz um gráfico de barras com as vendas por mês de vendas.csv", "DATA"),
        ("tenho uma fuga de memória no meu script python, ajuda-me a encontrá-la", "CODING"),
        ("compara estas duas funções em utils.py e diz qual é mais rápida", "CODING"),
    ]

    def test_dominio_dispara(self):
        for pedido, esperado in self.CASOS:
            with self.subTest(pedido=pedido):
                self.assertIn(esperado, route(pedido).capabilities)


class GateIngles(unittest.TestCase):
    AGENTE = [
        "count how many .py files are in this directory",
        "find all TODO comments in the src folder",
        "check which ports are listening on this machine",
        "fix the failing test in tests/test_math.py",
        "delete the logs",
        "can you list the files here",
        "could you check if ollama is running?",
        "is the disk full?",
        "how much free disk space do I have?",
        "which services are running?",
        "what is using port 8080?",
        "continue",
        "what's left to do?",
    ]
    CHAT = [
        "what is the difference between TCP and UDP?",
        "what is a process?",
        "please explain TCP",
        "show me how TCP works",
        "tell me about Lisbon",
        "what is the best way to free memory in Python?",
        "actually I meant UDP",
        "what if we used sqlite?",
    ]

    def test_pedidos_accionaveis_vao_ao_agente(self):
        for pedido in self.AGENTE:
            with self.subTest(pedido=pedido):
                self.assertFalse(wants_chat(pedido))

    def test_perguntas_conceptuais_ficam_no_chat(self):
        for pedido in self.CHAT:
            with self.subTest(pedido=pedido):
                self.assertTrue(wants_chat(pedido))

    def test_rota_ops_em_ingles(self):
        for pedido in ("check which ports are listening on this machine",
                       "how much disk space is used on /home?",
                       "show the running processes"):
            with self.subTest(pedido=pedido):
                self.assertEqual(route(pedido).intent, "OPS")


class RegressoesDoContexto(unittest.TestCase):
    """Bloco 1b (opevo 2026-10-06): o contexto exigido aos termos polissémicos
    tirava domínios que a base 13b9699 acertava, ou dava-os sem razão."""

    CASOS = [
        # «memory/disk usage» de um objecto de código não é estado do SO
        ("reduce the memory usage of this pandas dataframe in analysis.py", "DATA", "OPS"),
        ("check disk usage of the data folder in python", "CODING", "OPS"),
        ("why is my numpy array memory usage so high", "GENERAL", "OPS"),
        # «testes clínicos» não são testes de código nem objecto local
        ("pesquisa os testes clínicos sobre metformina", "RESEARCH", "CODING"),
        ("investiga os testes clínicos da vacina X", "RESEARCH", "CODING"),
        # indisponibilidade é estado de serviço
        ("há um outage no serviço de email", "OPS", None),
        ("o serviço de email está em baixo", "OPS", None),
        # payload analisado como suspeito é segurança
        ("analisa este payload suspeito", "SECURITY", None),
        # formato 3D nomeado sem ponto
        ("converte o mesh para obj", "CONTENT", None),
    ]

    def test_dominio(self):
        for pedido, esperado, proibido in self.CASOS:
            with self.subTest(pedido=pedido):
                r = route(pedido)
                self.assertEqual(esperado, r.intent)
                if proibido:
                    self.assertNotIn(proibido, r.capabilities)

    def test_estado_do_sistema_em_ingles_continua_ops(self):
        for pedido in ("how much free disk space do I have?",
                       "how much disk space is used on /home?",
                       "show memory usage",
                       "check disk usage on this machine",
                       "which process has the highest memory usage?"):
            with self.subTest(pedido=pedido):
                self.assertEqual("OPS", route(pedido).intent)

    def test_testes_de_codigo_continuam_locais(self):
        for pedido in ("investiga porque falham os testes",
                       "pesquisa porque é que os testes falham no CI"):
            with self.subTest(pedido=pedido):
                self.assertEqual(["CODING"], route(pedido).capabilities)


class CasosLegitimosPreservados(unittest.TestCase):
    CASOS = [
        ("analisa os logs do nginx em /var/log/nginx e diz-me os erros", "OPS", False),
        ("porque é que o serviço sshd não arranca? diagnostica", "OPS", False),
        ("explica-me como funciona o systemd", "OPS", True),
        ("o que é um XSS?", "SECURITY", True),
        ("audita este código em busca de SQL injection", "SECURITY", False),
        ("faz um port scan a 127.0.0.1", "OSINT", False),
        ("cria um relatório em PDF com o resumo de notas.md", "DOCS", False),
        ("descreve a imagem foto.png", "VISION", False),
        ("gera uma imagem de um gato a programar", "CONTENT", False),
        ("cria um roadmap para o projeto com 3 milestones", "PM", False),
        ("o disco está quase cheio?", "OPS", False),
        ("olá, tudo bem?", "GENERAL", True),
        ("quanto é 17*23?", "GENERAL", True),
    ]

    def test_rota_e_gate(self):
        for pedido, intent, chat in self.CASOS:
            with self.subTest(pedido=pedido):
                self.assertEqual(route(pedido).intent, intent)
                self.assertEqual(wants_chat(pedido), chat)


if __name__ == "__main__":
    unittest.main()

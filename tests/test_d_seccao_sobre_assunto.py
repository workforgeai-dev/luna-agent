"""Caso D (aberto no closeout H1): FAILED artificial por nome de secção guloso.

«com uma secção Riscos sobre a exposição de SSH…» virava
`has_section:riscos_sobre_a_exposicao`: o «sobre…» diz o ASSUNTO da secção, não
o seu título, e um relatório com «## Riscos: Exposição de SSH» saía FAILED. A
captura sem aspas pára agora em `sobre`/`acerca`/`about` (`_FIM_DE_NOME`), como
já parava em `com`/`que`. O nome entre aspas continua literal.
"""
from agent import verification as verif
from agent.executive import content_rule, declared_requirements
from agent.routing import route

from tests.test_m36_2_content_proof import _ComWorkspace

D = ("Cria o ficheiro relatorio.md com uma secção Riscos sobre a exposição de SSH "
     "com autenticação por password.")
CRITERIO_D = "conteúdo de relatorio.md satisfaz [has_section:riscos]"


def _regra(pedido: str) -> str:
    conteudo = [r for r in declared_requirements(pedido) if r["kind"] == "content"]
    return content_rule(conteudo[0]) if conteudo else ""


class TestRegraDoPedido(_ComWorkspace):
    def test_d_assunto_nao_entra_no_nome(self):
        self.assertEqual("has_section:riscos", _regra(D))

    def test_ingles_about_tambem_fecha_o_nome(self):
        self.assertEqual(
            "has_section:risks",
            _regra("write report.md with a section Risks about SSH exposure"))

    def test_nome_de_varias_palavras_continua_inteiro(self):
        # M36.2 B2: «riscos operacionais» não pode provar só «riscos»
        self.assertEqual(
            "has_section:riscos_operacionais",
            _regra("escreve RELATORIO.md com a secção de riscos operacionais "
                   "sobre a exposição de SSH"))

    def test_nome_entre_aspas_continua_literal(self):
        self.assertEqual(
            "has_section:riscos_sobre_a_exposicao",
            _regra('escreve relatorio.md com a secção "Riscos sobre a exposição"'))

    def test_seccao_sem_nome_so_com_assunto_fica_unprovable(self):
        # antes: `has_section:sobre_riscos`, que nenhum título natural satisfaz
        self.assertEqual("", _regra("escreve relatorio.md com uma secção sobre riscos"))


class TestCasoDPontaAPonta(_ComWorkspace):
    def task(self, request: str):
        from agent.contracts import Task
        from agent.executive import establish_goal
        t = Task(request=request, working_directory=str(self.wd))
        establish_goal(t, route(request))   # routing REAL, como no CLI
        return t

    def estado(self, conteudo: str, pedido: str = D, criterio: str = CRITERIO_D):
        self.escreve("relatorio.md", conteudo)
        t = self.task(pedido)
        self.assertIn(criterio, self.criterios(t))
        self.verifica(t)
        return (self.resultado(t, criterio).get("status"),
                verif.gate_completion(t)["completion_state"])

    def test_d_titulo_com_dois_pontos_e_verified(self):
        self.assertEqual(("VERIFIED", "COMPLETE"), self.estado(
            "# Relatório\n\n## Riscos: Exposição de SSH com autenticação por password\n\n"
            "Brute force sobre a password.\n"))

    def test_d_titulo_exacto_continua_verified(self):
        self.assertEqual(("VERIFIED", "COMPLETE"), self.estado(
            "# Relatório\n\n## Riscos sobre a exposição de SSH\n\nBrute force.\n"))

    def test_d_titulo_diferente_continua_failed(self):
        for titulo in ("## Mitigações", "## Exposição de SSH", "## Riscoso"):
            with self.subTest(titulo=titulo):
                status, gate = self.estado(f"# Relatório\n\n{titulo}\n\ntexto\n")
                self.assertEqual("FAILED", status)
                self.assertNotEqual("COMPLETE", gate)

    def test_aspas_exigem_o_titulo_literal(self):
        pedido = 'Cria o ficheiro relatorio.md com uma secção "Riscos sobre a exposição".'
        criterio = "conteúdo de relatorio.md satisfaz [has_section:riscos_sobre_a_exposicao]"
        status, gate = self.estado("# R\n\n## Riscos: Exposição de SSH\n\nx\n",
                                   pedido, criterio)
        self.assertEqual("FAILED", status)
        self.assertNotEqual("COMPLETE", gate)
        self.assertEqual("VERIFIED", self.estado(
            "# R\n\n## Riscos sobre a exposição\n\nx\n", pedido, criterio)[0])

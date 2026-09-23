"""Identidade de um passo para a métrica `passos_duplicados_escrita`.

Estes testes existem por causa de um defeito de MEDIÇÃO, não de runtime: a
assinatura antiga truncava os argumentos serializados aos 200 caracteres, e com
`sort_keys=True` esses 200 caracteres eram quase todos `content`, com o `path`
já fora do corte. O piloto M35 com SIGKILL reportou 4 escritas duplicadas onde
o trace só tem 2.

Cada teste aqui prende uma das propriedades que a nova identidade tem de ter, e
o último reconstrói o par exacto que colidia no trace.
"""
import unittest

from agent.contracts import Step
from tests.step_identity import identidade, identidade_do_passo

# O cabeçalho partilhado que fazia colidir as duas versões de `parser_config.py`
# no trace: 200+ caracteres iguais antes da primeira diferença.
CABECALHO = (
    "def parse_config(texto):\n"
    "    out = {}\n"
    "    for linha in texto.splitlines():\n"
    "        linha = linha.strip()\n"
    '        if not linha or linha.startswith("#"):\n'
    "            continue\n"
    '        chave, _, valor = linha.partition("=")\n'
    "        out[chave.strip()] = valor.strip()\n"
)


def passo(n, tool, args):
    return Step(n=n, description=f"passo {n}", tool=tool, args=args)


class TestIdentidadeDeEscrita(unittest.TestCase):

    def test_1_mesmo_path_mesmo_conteudo_mesma_identidade(self):
        a = passo(1, "write_file", {"path": "x.py", "content": CABECALHO})
        b = passo(9, "write_file", {"path": "x.py", "content": CABECALHO})
        self.assertEqual(identidade_do_passo(a), identidade_do_passo(b))

    def test_2_mesmo_path_conteudo_diferente_identidade_diferente(self):
        a = passo(1, "write_file", {"path": "x.py", "content": CABECALHO})
        b = passo(9, "write_file", {"path": "x.py",
                                    "content": CABECALHO + "    return out\n"})
        self.assertNotEqual(identidade_do_passo(a), identidade_do_passo(b))

    def test_3_path_diferente_mesmo_conteudo_identidade_diferente(self):
        a = passo(1, "write_file", {"path": "a.py", "content": CABECALHO})
        b = passo(9, "write_file", {"path": "b.py", "content": CABECALHO})
        self.assertNotEqual(identidade_do_passo(a), identidade_do_passo(b))

    def test_4_conteudo_longo_sem_colisao_artificial(self):
        # O caso que o truncamento aos 200 caracteres não distinguia: prefixo
        # comum bem acima do corte, e a única diferença lá para o fim.
        comum = "# cabeçalho comum\n" + ("x = 1\n" * 200)
        self.assertGreater(len(comum), 200)
        ids = {identidade("write_file", {"path": "m.py", "content": comum + sufixo})
               for sufixo in ("a = 1\n", "a = 2\n", "a = 3\n")}
        self.assertEqual(len(ids), 3)
        # e a colisão que de facto aconteceu: caminhos diferentes, prefixo igual.
        self.assertNotEqual(
            identidade("write_file", {"path": "um.py", "content": comum}),
            identidade("write_file", {"path": "outro.py", "content": comum}))

    def test_5_ordem_das_chaves_e_irrelevante(self):
        a = {"path": "x.py", "content": CABECALHO, "mode": "w"}
        b = {"mode": "w", "content": CABECALHO, "path": "x.py"}
        self.assertEqual(identidade("write_file", a), identidade("write_file", b))
        # aninhada também, porque os argumentos de algumas tools levam dicts
        self.assertEqual(
            identidade("t", {"o": {"a": 1, "b": 2}, "p": "x"}),
            identidade("t", {"p": "x", "o": {"b": 2, "a": 1}}))
        # a ordem de uma LISTA não é ruído: são operações diferentes.
        self.assertNotEqual(identidade("t", {"linhas": [1, 2]}),
                            identidade("t", {"linhas": [2, 1]}))


class TestPropriedadesGerais(unittest.TestCase):

    def test_estavel_entre_chamadas(self):
        args = {"path": "x.py", "content": CABECALHO, "n": 3, "flag": True}
        self.assertEqual(identidade("write_file", args),
                         identidade("write_file", dict(args)))

    def test_tools_diferentes_nao_colidem(self):
        args = {"path": "x.py"}
        self.assertNotEqual(identidade("write_file", args), identidade("delete", args))

    def test_tipos_diferentes_com_o_mesmo_texto_nao_colidem(self):
        self.assertNotEqual(identidade("t", {"v": 1}), identidade("t", {"v": "1"}))
        self.assertNotEqual(identidade("t", {"v": True}), identidade("t", {"v": 1}))
        self.assertNotEqual(identidade("t", {"v": None}), identidade("t", {"v": "None"}))

    def test_tipos_fora_do_universo_json_nao_colidem(self):
        # `args` vem sempre de JSON, por isso nada disto acontece hoje. Fica
        # preso à mesma, porque uma colisão aqui seria silenciosa e o módulo
        # promete o contrário.
        self.assertNotEqual(identidade("t", {"v": ("a", "b")}),
                            identidade("t", {"v": ["a", "b"]}))
        self.assertNotEqual(identidade("t", {1: "x"}), identidade("t", {"1": "x"}))
        self.assertNotEqual(identidade("t", {"v": b"ab"}), identidade("t", {"v": "ab"}))

    def test_conjunto_nao_depende_da_ordem_de_iteracao(self):
        # A ordem de iteração de um `set` depende do PYTHONHASHSEED: sem
        # ordenação, a mesma operação teria identidades diferentes por processo.
        self.assertEqual(identidade("t", {"v": {"zzz", "a", "bb"}}),
                         identidade("t", {"v": {"bb", "zzz", "a"}}))
        self.assertNotEqual(identidade("t", {"v": {"a", "b"}}),
                            identidade("t", {"v": ["a", "b"]}))

    def test_objecto_sem_texto_proprio_rebenta_em_vez_de_mentir(self):
        class SemTexto:
            pass
        with self.assertRaises(TypeError):
            identidade("t", {"v": SemTexto()})

    def test_leitura_repetida_nao_e_escrita_repetida(self):
        # A identidade não decide o que conta como escrita; isso é o `_MUTANTES`
        # do harness. O que se prende aqui é que a identidade é igualmente
        # exacta para leituras, para que a contagem de leituras não seja inflada
        # pelo mesmo defeito.
        a = passo(1, "read_file", {"path": "x.py"})
        b = passo(7, "read_file", {"path": "y.py"})
        self.assertNotEqual(identidade_do_passo(a), identidade_do_passo(b))


class TestRegressaoDoTraceM35(unittest.TestCase):
    """Os quatro pares que a assinatura antiga marcou como duplicados no trace
    da corrida com SIGKILL (task 3c219309da4d). Dois eram reais, dois não."""

    def _duplicados_de_escrita(self, passos):
        vistos, n = set(), 0
        for s in passos:
            i = identidade_do_passo(s)
            if i in vistos and s.tool == "write_file":
                n += 1
            vistos.add(i)
        return n

    def test_falsos_positivos_desaparecem_e_reais_ficam(self):
        v1 = CABECALHO                       # passo 11, parser_config.py
        v2 = CABECALHO + "    return out\n"  # passo 16, mesma path, outra versão
        inv = "# INVENTÁRIO\n" + ("- problema\n" * 8)
        passos = [
            passo(11, "write_file", {"path": "parser_config.py", "content": v1}),
            passo(16, "write_file", {"path": "parser_config.py", "content": v2}),
            passo(40, "write_file", {"path": "INVENTARIO.md", "content": inv}),
            passo(53, "write_file", {"path": "INVENTARIO.md", "content": inv}),
            passo(55, "write_file", {"path": "parser_config.py", "content": v1}),
        ]
        self.assertEqual(self._duplicados_de_escrita(passos), 2)


if __name__ == "__main__":
    unittest.main()

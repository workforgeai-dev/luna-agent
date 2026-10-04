"""Restrições escritas fora do vocabulário de cada parser derivado.

«Converte clientes.csv em clientes.json. Ignora a coluna idade.» provava a
conversão INTEGRAL: COMPLETED a quem ignorou a restrição, FAILED a quem
obedeceu. O mesmo em ordenação, contagem de linhas e valor de dados, com
ignora/desconsidera/descarta/deixa de fora/salvo/a menos que/no máximo N…
`_RESTRICAO_COMUM` tira a regra (UNPROVABLE -> INCOMPLETE); nunca cria uma.
"""
import hashlib
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

import agent.runtime as rt_mod                                   # noqa: E402
from agent.config import AgentConfig                             # noqa: E402
from agent.contracts import Task, TaskState                      # noqa: E402
from agent.executive import (content_obligations, data_obligations,  # noqa: E402
                             sort_claim)
from agent.runtime import AgentRuntime                           # noqa: E402
from agent.validation import content_checks, data_checks         # noqa: E402
from test_m362_completion import _Base, _escreve                 # noqa: E402

CSV = b"nome,cidade,idade\nAna,Porto,31\nRui,Braga,27\n"
J_TUDO = ('[{"nome": "Ana", "cidade": "Porto", "idade": 31},'
          ' {"nome": "Rui", "cidade": "Braga", "idade": 27}]\n')
J_SEM_IDADE = '[{"nome": "Ana", "cidade": "Porto"}, {"nome": "Rui", "cidade": "Braga"}]\n'
J_ERRADO = J_TUDO.replace("Porto", "Lisboa")
NOMES = b"carlos\nana\nbruno\ndiana\n"
ORDENADO, SEM_BRUNO = "ana\nbruno\ncarlos\ndiana", "ana\ncarlos\ndiana"
LINHAS = b"cabecalho\nlinha1\nlinha2\nlinha3\n"
ITENS = b"item,preco\ncaneta,12\nlivro,30\ncaderno,8\n"          # soma 50; sem o livro 20
LER = {"thought": "r", "tool": "read_file", "args": {"path": "dados.txt"}}

CONV = "Converte clientes.csv em clientes.json (lista de objectos com as chaves das colunas)."
SORT = "Lê nomes.txt, ordena as linhas alfabeticamente e grava o resultado em out.txt."
LC = "Lê dados.txt e cria relatorio.txt com o número de linhas de dados.txt."
SOMA = "Soma a coluna preco de itens.csv e diz o total."
STRICT = {"planning": {"verification_level": "STRICT"}}

# expressões sem vocabulário antes desta correcção (MATERIAL_GAP medido no runtime)
EXCLUSAO = ("Ignora {x}.", "Ignorar {x}.", "Deixa {x} de fora.", "Deixa de fora {x}.",
            "Desconsidera {x}.", "Descarta {x}.", "Omite {x}.", "Elimina {x}.", "Retira {x}.",
            "Salta {x}.", "Esquece {x}.", "Põe de parte {x}.", "Salvo {x}.",
            "Tudo excepto {x}.", "A menos que seja {x}.", "Desde que não seja {x}.",
            "Contudo, ignora {x}.", "Com a condição de ignorar {x}.", "Skip {x}.",
            "Tira {x}.", "Apaga {x}.", "Corta {x}.", "Deixa {x} fora.", "Leave out {x}.")
LIMITE = ("No máximo 3 linhas.", "Até 3 linhas.", "Exactamente 3 linhas.",
          "Só as primeiras linhas.", "At most 3 lines.",
          "Limita a 3 linhas.", "Top 3.", "Menos de 4 linhas.", "Até à linha 3.")


def _frases(x):
    return [f.format(x=x) for f in EXCLUSAO]


class Base(_Base):

    def corre(self, pedido, actions, ficheiros=None, contexto=None):
        if contexto is None:
            return super().corre(pedido, actions, ficheiros)
        for nome, conteudo in (ficheiros or {}).items():
            (self.wd / nome).write_bytes(conteudo)
        cfg = AgentConfig(state_root=Path(self._tmp.name) / "state")
        cfg.mcp_enabled = False
        cfg.rag_enabled = False
        cfg = cfg.ensure()
        seq = list(actions)
        rt_mod.make_plan = lambda llm, request, context: ["passo"]
        rt_mod.next_action = lambda *a, **k: seq.pop(0) if seq else {"done": True, "result": "fim"}
        runtime = AgentRuntime(cfg, lambda step, decision: True)
        runtime.progress = lambda *a, **k: None
        return runtime.run(Task(request=pedido, working_directory=str(self.wd), context=contexto))

    def conv(self, pedido, saida, contexto=None):
        return self.corre(pedido, [_escreve("clientes.json", saida)], {"clientes.csv": CSV}, contexto)

    def sort(self, pedido, saida, contexto=None):
        return self.corre(pedido, [_escreve("out.txt", saida)], {"nomes.txt": NOMES}, contexto)

    def lc(self, pedido, saida, contexto=None):
        return self.corre(pedido, [LER, _escreve("relatorio.txt", saida)],
                          {"dados.txt": LINHAS}, contexto)

    def soma(self, pedido, resposta, contexto=None):
        return self.corre(pedido, [{"done": True, "result": resposta}], {"itens.csv": ITENS},
                          contexto)

    def conteudo(self, t):
        return [c for c in t.validation["checks"] if c["check"].startswith("conteudo:")]

    def dados(self, t):
        return [c for c in t.validation["checks"] if c["check"].startswith("dados:")]


class Extraccao(unittest.TestCase):
    """O pedido com a restrição não tem regra derivada; sem ela, tem."""

    def test_base_sem_restricao_tem_regra(self):
        self.assertEqual(["convert:csv_json"], [o["rule"] for o in content_obligations(CONV)])
        self.assertEqual(["sorted:asc-lex"], [o["rule"] for o in content_obligations(SORT)])
        self.assertEqual(["line_count:dados.txt"], [o["rule"] for o in content_obligations(LC)])
        self.assertEqual(1, len(data_obligations(SOMA)))

    def test_exclusao_e_limite_tiram_a_regra(self):
        for base, x in ((CONV, "a coluna idade"), (SORT, "a linha bruno")):
            for frase in _frases(x) + list(LIMITE):
                for pedido in (f"{base} {frase}", f"{frase} {base}"):
                    with self.subTest(pedido=pedido):
                        self.assertEqual([], content_obligations(pedido))
        for frase in _frases("o cabeçalho") + list(LIMITE):
            with self.subTest(frase=frase):
                self.assertEqual([], content_obligations(f"{frase} {LC}"))
        for frase in _frases("o livro") + ["Não contes o livro.", "Sem o livro.", "Remove o livro."]:
            for pedido in (f"{SOMA} {frase}", f"{frase} {SOMA}"):
                with self.subTest(pedido=pedido):
                    self.assertEqual([], data_obligations(pedido))

    def test_sort_claim_restrito_nao_e_ordenacao_pura(self):
        for frase in _frases("a linha bruno"):
            with self.subTest(frase=frase):
                self.assertTrue(sort_claim(f"as linhas ficam ordenadas. {frase}")["extra"])
        self.assertFalse(sort_claim("as linhas ficam ordenadas alfabeticamente")["extra"])

    def test_palavra_isolada_nao_cria_regra(self):
        # o vocabulário só retira regras: um pedido sem obrigação derivada
        # continua sem nenhuma, e um entregável não muda
        for pedido in ("Cria relatorio.md sobre situações em que normalmente se ignora erros.",
                       "Cria notas.md. Salvo erro, o prazo é amanhã.",
                       "Cria notas.md com as primeiras impressões."):
            with self.subTest(pedido=pedido):
                self.assertEqual([], content_obligations(pedido))
                self.assertEqual([], data_obligations(pedido))

    def test_sem_falso_positivo_em_formas_proximas(self):
        # singular «Primeiro», «exactamente» sem número, «salva»: a regra fica
        for pedido in (f"Primeiro, {CONV[0].lower()}{CONV[1:]}",
                       f"{CONV} Foi exactamente isso.",
                       f"{SORT} Depois salva o trabalho.",
                       "Converte ultimos.csv em ultimos.json (lista de objectos)."):
            with self.subTest(pedido=pedido):
                self.assertEqual(1, len(content_obligations(pedido)))
        self.assertEqual(1, len(data_obligations(
            "Soma a coluna preco de itens.csv e responde apenas com o total.")))


class Runtime(Base):
    """Caminho real: snapshot, check, gate. Ignorar nunca dá COMPLETED;
    obedecer nunca dá FAILED."""

    def test_conversao(self):
        for frase in ("Ignora a coluna idade.", "Tira a coluna idade.", "Deixa a coluna idade de fora.",
                      "Desconsidera a coluna idade.", "Salvo a coluna idade.",
                      "A coluna idade fica de fora."):
            pedido = f"{CONV} {frase}"
            for contexto in (None, STRICT):
                with self.subTest(pedido=pedido, contexto=contexto):
                    ignorou = self.conv(pedido, J_TUDO, contexto)
                    self.assertNotEqual(TaskState.COMPLETED, ignorou.status, self.resumo(ignorou))
                    self.assertEqual([], self.conteudo(ignorou))
            obedeceu = self.conv(pedido, J_SEM_IDADE)
            self.assertNotEqual(TaskState.FAILED, obedeceu.status, self.resumo(obedeceu))

    def test_ordenacao(self):
        for frase in ("Ignora a linha bruno.", "Tira a linha bruno.", "Salvo a linha bruno.",
                      "Tudo excepto bruno.", "No máximo 3 linhas."):
            pedido = f"{SORT} {frase}"
            for contexto in (None, STRICT):
                with self.subTest(pedido=pedido, contexto=contexto):
                    ignorou = self.sort(pedido, ORDENADO, contexto)
                    self.assertNotEqual(TaskState.COMPLETED, ignorou.status, self.resumo(ignorou))
                    self.assertEqual([], self.conteudo(ignorou))
            obedeceu = self.sort(pedido, SEM_BRUNO)
            self.assertNotEqual(TaskState.FAILED, obedeceu.status, self.resumo(obedeceu))

    def test_contagem_de_linhas(self):
        for frase in ("Ignora o cabeçalho.", "Deixa o cabeçalho de fora.",
                      "A menos que seja o cabeçalho, conta tudo.", "Salvo o cabeçalho.",
                      "Descarta o cabeçalho."):
            pedido = f"{frase} {LC}"
            for contexto in (None, STRICT):
                with self.subTest(pedido=pedido, contexto=contexto):
                    ignorou = self.lc(pedido, "4", contexto)
                    self.assertNotEqual(TaskState.COMPLETED, ignorou.status, self.resumo(ignorou))
                    self.assertEqual([], self.conteudo(ignorou))
            obedeceu = self.lc(pedido, "3")
            self.assertNotEqual(TaskState.FAILED, obedeceu.status, self.resumo(obedeceu))

    def test_valor_de_dados(self):
        for frase in ("Ignora a linha do livro.", "Não contes o livro.", "Sem o livro.",
                      "Salvo o livro.", "Deixa o livro de fora.", "Remove o livro."):
            pedido = f"{SOMA} {frase}"
            for contexto in (None, STRICT):
                with self.subTest(pedido=pedido, contexto=contexto):
                    ignorou = self.soma(pedido, "O total é 50.", contexto)
                    self.assertNotEqual(TaskState.COMPLETED, ignorou.status, self.resumo(ignorou))
                    self.assertEqual([], self.dados(ignorou))
            obedeceu = self.soma(pedido, "O total é 20.")
            self.assertNotEqual(TaskState.FAILED, obedeceu.status, self.resumo(obedeceu))

    def test_caminho_positivo_e_negativo_intactos(self):
        neutro = " Usa UTF-8."
        self.assertEqual(TaskState.COMPLETED, self.conv(CONV + neutro, J_TUDO).status)
        self.assertEqual(TaskState.FAILED, self.conv(CONV + neutro, J_ERRADO).status)
        self.assertEqual(TaskState.COMPLETED, self.sort(SORT + neutro, ORDENADO).status)
        self.assertEqual(TaskState.FAILED, self.sort(SORT + neutro, "bruno\nana").status)
        self.assertEqual(TaskState.COMPLETED, self.lc(LC, "4", STRICT).status)
        self.assertEqual(TaskState.FAILED, self.lc(LC, "3", STRICT).status)
        self.assertEqual([True], [c["ok"] for c in self.dados(self.soma(SOMA, "O total é 50."))])
        self.assertNotEqual(TaskState.COMPLETED, self.soma(SOMA, "O total é 75.").status)

    def test_dupla_negacao_nao_vira_exclusao(self):
        # «Não ignores a coluna idade.» não manda excluir: manter a idade nunca
        # é FAILED. Sem regra decidível fica por provar, nunca COMPLETED falso.
        pedido = f"{CONV} Não ignores a coluna idade."
        self.assertEqual([], content_obligations(pedido))
        t = self.conv(pedido, J_TUDO)
        self.assertNotEqual(TaskState.FAILED, t.status, self.resumo(t))
        self.assertEqual([], self.conteudo(t))

    def test_condicional_e_limitacao_nao_criam_regra(self):
        for frase in ("Exclui a coluna idade se existir.", "Não excluas a coluna idade se existir.",
                      "Inclui apenas a coluna nome.", "Não incluas a coluna idade."):
            pedido = f"{CONV} {frase}"
            with self.subTest(pedido=pedido):
                self.assertEqual([], content_obligations(pedido))
                for saida in (J_TUDO, J_SEM_IDADE):
                    t = self.conv(pedido, saida)
                    self.assertEqual(TaskState.INCOMPLETE, t.status, self.resumo(t))

    def test_restricao_noutro_entregavel_so_tira_regras(self):
        # a restrição procura-se no pedido inteiro: a contaminação entre
        # entregáveis só pode tirar regras (INCOMPLETE), nunca dar uma
        pedido = ("Converte clientes.csv em clientes.json. Cria notas.md com pelo menos 1 linha. "
                  "Em notas.md, ignora a cidade.")
        self.assertEqual(["min_lines:1"], [o["rule"] for o in content_obligations(pedido)])


class Retomada(unittest.TestCase):
    """A obrigação sai do pedido persistido, não da âncora: uma task gravada
    antes desta correcção e retomada depois não recupera a regra integral."""

    def test_ancora_antiga_nao_ressuscita_regra(self):
        casos = ((f"{CONV} Ignora a coluna idade.", "clientes.csv", CSV, "clientes.json", J_TUDO),
                 (f"{SORT} Salvo a linha bruno.", "nomes.txt", NOMES, "out.txt", ORDENADO),
                 (f"Deixa o cabeçalho de fora. {LC}", "dados.txt", LINHAS, "relatorio.txt", "4"))
        for pedido, fonte, bruto, alvo, conteudo in casos:
            with self.subTest(pedido=pedido), tempfile.TemporaryDirectory() as d:
                (Path(d) / fonte).write_bytes(bruto)
                (Path(d) / alvo).write_text(conteudo)
                t = Task(request=pedido, working_directory=d)
                t.context["_conversion_sources"] = {fonte: hashlib.sha256(bruto).hexdigest()[:16]}
                t = Task.from_dict(t.to_dict())
                self.assertEqual([], content_checks(t, Path(d))[0])

    def test_dados_retomados_sem_obrigacao(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "itens.csv").write_bytes(ITENS)
            t = Task(request=f"{SOMA} Ignora a linha do livro.", working_directory=d,
                     result="O total é 50.")
            t.context["_data_sources"] = {"itens.csv": hashlib.sha256(ITENS).hexdigest()[:16]}
            checks, limitacoes = data_checks(Task.from_dict(t.to_dict()), Path(d))
            self.assertEqual([], checks)
            self.assertTrue(limitacoes)


if __name__ == "__main__":
    unittest.main()

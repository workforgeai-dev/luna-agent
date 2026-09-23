"""M36.2b: as três famílias que M36.2 deixou UNPROVABLE passam a ter régua,
cada uma só no subconjunto que se decide lendo o ficheiro:

    per_line / per_section   cardinalidade distributiva com o conjunto
                             ENUMERADO no pedido («uma linha por componente:
                             parser, cache e scheduler»); emparelhamento, não
                             contagem
    format:csv / format:json formato nomeado pelo NOME, validação estrutural
    has_section / min_sections em .rst, .adoc, .html, .ini, .toml

Cada família percorre as mesmas cinco situações pelo caminho real do runtime
(validate → gather_evidence → invalidate_changed_content → verify_goal →
gate_completion): positivo, negativo, malformado, ilegível e ficheiro não
relacionado.
"""
import tempfile
import unittest
from pathlib import Path

from agent import verification as verif
from agent.executive import (content_rule, content_rule_result,
                             declared_requirements, establish_goal,
                             state as exec_state)
from agent.contracts import Task
from agent.routing import Route
from agent.validation import validate


def _rota() -> Route:
    return Route(intent="CODING", capabilities=["CODING"], matched=["projeto"],
                 forced=False)


def _regra(pedido: str) -> str:
    return "+".join(content_rule(r) for r in declared_requirements(pedido)
                    if r["kind"] == "content")


class _Base(unittest.TestCase):
    PEDIDO = ""
    ALVO = ""
    REGRA = ""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.wd = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)

    @property
    def criterio(self):
        return f"conteúdo de {self.ALVO} satisfaz [{self.REGRA}]"

    def corre(self, ficheiros: dict) -> tuple[Task, dict]:
        for nome, conteudo in ficheiros.items():
            p = self.wd / nome
            if isinstance(conteudo, bytes):
                p.write_bytes(conteudo)
            else:
                p.write_text(conteudo, encoding="utf-8")
        t = Task(request=self.PEDIDO, working_directory=str(self.wd))
        establish_goal(t, _rota())
        criterios = [c for c in exec_state(t).get("success_criteria") or [] if str(c).strip()]
        self.assertIn(self.criterio, criterios)
        t.validation = validate(t, self.wd).to_dict()
        ev = verif.gather_evidence(t)
        verif.invalidate_changed_content(t, ev)
        verif.verify_goal(t, criterios, ev, depth="MODERATE")
        r = next((r for r in (verif.state_if_any(t).get("results") or {}).values()
                  if r.get("criterion") == self.criterio), {})
        return t, r

    def estado(self, t):
        return verif.gate_completion(t)["completion_state"]

    def _positivo(self, bom):
        t, r = self.corre({self.ALVO: bom})
        self.assertEqual("VERIFIED", r.get("status"), r.get("reason"))
        self.assertEqual("COMPLETE", self.estado(t))

    def _negativo(self, mau):
        t, r = self.corre({self.ALVO: mau})
        self.assertEqual("FAILED", r.get("status"), r.get("reason"))
        self.assertEqual("FAILED", self.estado(t))

    def _sem_veredicto(self, conteudo):
        """Malformado-indecidível ou ilegível: nenhum check de conteúdo, nunca
        FAILED por conteúdo, e a conclusão fica bloqueada (UNPROVEN)."""
        t, r = self.corre({self.ALVO: conteudo})
        self.assertNotIn(r.get("status"), ("VERIFIED", "FAILED"), r.get("reason"))
        self.assertEqual([], [c for c in t.validation["checks"]
                              if c["check"].startswith("conteudo:")])
        self.assertIn(self.criterio, [g["criterion"] for g in verif.completion_gaps(t)
                                      if g["gap_class"] == "UNPROVEN"])
        self.assertNotEqual("COMPLETE", self.estado(t))

    def _nao_relacionado(self, bom, mau):
        """A prova certa noutro ficheiro não prova este."""
        outro = "OUTRO" + Path(self.ALVO).suffix
        t, r = self.corre({self.ALVO: mau, outro: bom})
        self.assertNotEqual("VERIFIED", r.get("status"))
        self.assertNotEqual("COMPLETE", self.estado(t))


class TestDistributiva(_Base):
    PEDIDO = "escreve COMPONENTES.md com uma linha por componente: parser, cache e scheduler"
    ALVO = "COMPONENTES.md"
    REGRA = "per_line:cache,parser,scheduler"
    BOM = "parser: ok\ncache: ok\n\nscheduler: falhou o arranque\n"

    def test_regra_e_canonica(self):
        self.assertEqual(self.REGRA, _regra(self.PEDIDO))
        self.assertEqual(self.REGRA, _regra(
            "escreve COMPONENTES.md com uma linha por componente (scheduler, parser and cache)"))

    def test_positivo(self):
        self._positivo(self.BOM)

    def test_negativo_item_em_falta(self):
        self._negativo("parser: ok\ncache: ok\n")

    def test_negativo_itens_na_mesma_linha_nao_sao_uma_linha_cada(self):
        self._negativo("parser, cache e scheduler: todos ok\n")
        ok, detalhe = content_rule_result(self.REGRA, "parser e cache\nscheduler\n")
        self.assertFalse(ok, detalhe)

    def test_emparelhamento_nao_e_guloso(self):
        # a 1.ª linha serve parser E cache; só um emparelhamento correcto vê
        # que cache tem de ficar com ela e parser com a 2.ª
        ok, _ = content_rule_result("per_line:parser,cache",
                                    "parser depois de cache\nparser sozinho\n")
        self.assertTrue(ok)

    def test_palavra_inteira(self):
        ok, _ = content_rule_result("per_line:cache", "cacheson\n")
        self.assertFalse(ok)

    def test_malformado_sem_enumeracao_ou_lista_aberta_fica_unprovable(self):
        for pedido in ("escreve COMPONENTES.md com uma linha por componente",
                       "escreve COMPONENTES.md com uma linha por componente: parser, cache, etc",
                       "escreve COMPONENTES.md com uma linha por ficheiro: a.py e b.py",
                       "escreve COMPONENTES.txt com uma secção por componente: parser e cache"):
            with self.subTest(pedido=pedido):
                self.assertEqual("", _regra(pedido))

    def test_ilegivel(self):
        self._sem_veredicto(b"\xff\xfe\x00parser\x00")

    def test_nao_relacionado(self):
        self._nao_relacionado(self.BOM, "nada\n")


class TestSeccaoDistributiva(_Base):
    PEDIDO = "escreve GUIA.md com uma secção por componente: api e worker"
    ALVO = "GUIA.md"
    REGRA = "per_section:api,worker"

    def test_nao_e_has_section_por_componente(self):
        self.assertEqual(self.REGRA, _regra(self.PEDIDO))

    def test_positivo(self):
        self._positivo("# API\ntexto\n## Worker\ntexto\n")

    def test_negativo_so_no_corpo(self):
        self._negativo("# API\no worker também\n")


class TestFormatoJSON(_Base):
    PEDIDO = "escreve dados.json no formato JSON"
    ALVO = "dados.json"
    REGRA = "format:json"

    def test_positivo(self):
        self._positivo('﻿{"a": [1, 2]}\n')

    def test_negativo_prosa(self):
        self._negativo("isto não é json\n")

    def test_malformado_e_refutacao(self):
        """Para um formato, o parse É a pergunta: malformado refuta."""
        self._negativo('{"a": [1, 2}\n')

    def test_vazio_refuta(self):
        self.assertFalse(content_rule_result(self.REGRA, "  \n")[0])

    def test_ilegivel(self):
        self._sem_veredicto(b'{"a": "\xff"}')

    def test_nao_relacionado(self):
        self._nao_relacionado('{"a": 1}', "nope")

    def test_exemplo_ou_formato_sem_validador_fica_unprovable(self):
        for pedido in ("escreve dados.json no formato JSON `{a: b}`",
                       "escreve dados.json no formato JSON: chave -> valor",
                       "escreve dados.yaml no formato YAML"):
            with self.subTest(pedido=pedido):
                self.assertEqual("", _regra(pedido))


class TestFormatoCSV(_Base):
    PEDIDO = "escreve tabela.csv no formato CSV com pelo menos 3 linhas"
    ALVO = "tabela.csv"
    REGRA = "format:csv+min_lines:3"

    def test_regra_composta(self):
        self.assertEqual(self.REGRA, _regra(self.PEDIDO))

    def test_positivo(self):
        self._positivo('nome,idade\n"Silva, Ana",30\nRui,41\n')

    def test_negativo_colunas_irregulares(self):
        self._negativo("nome,idade\nAna,30,extra\nRui,41\n")

    def test_malformado_aspas_refuta(self):
        self._negativo('nome,idade\n"Ana,30\nRui,41\n')

    def test_dialecto_ponto_e_virgula_nao_e_refutado(self):
        self._sem_veredicto('nome;idade\n"1,5";30\nRui;41\n')

    def test_uma_coluna_nao_e_prova(self):
        self._sem_veredicto("uma\nduas\ntres\n")

    def test_ilegivel(self):
        self._sem_veredicto(b"\x00\xff\xfe" * 10)

    def test_nao_relacionado(self):
        self._nao_relacionado("a,b\n1,2\n3,4\n", "x\n")


class TestSeccoesNaoMarkdown(_Base):
    PEDIDO = "escreve config.toml com a secção database"
    ALVO = "config.toml"
    REGRA = "has_section:database"

    def test_preposicao_nao_come_o_nome(self):
        self.assertEqual(self.REGRA, _regra(self.PEDIDO))

    def test_positivo(self):
        self._positivo('[database]\nurl = "x"\n')

    def test_negativo(self):
        self._negativo('[server]\n# database\nport = 1\n')

    def test_malformado_nao_refuta(self):
        self._sem_veredicto("[database\nurl = x\n")

    def test_ilegivel(self):
        self._sem_veredicto(b"[database]\n\xff\n")

    def test_nao_relacionado(self):
        self._nao_relacionado("[database]\n", "[server]\n")

    def test_outros_parsers(self):
        casos = [
            ("guia.rst", "Instalação\n==========\n\ntexto\n", "Texto\n==\n"),
            ("guia.adoc", "= Guia\n\n== Instalação\n", "Instalação\n"),
            ("pagina.html", "<h1>Guia</h1><h2>Instala<b>ção</b></h2>",
             "<p>Instalação</p>"),
            ("app.ini", "[instalacao]\nx = 1\n", "[outra]\ninstalacao = 1\n"),
        ]
        for alvo, bom, mau in casos:
            with self.subTest(alvo=alvo):
                self.assertEqual("has_section:instalacao",
                                 _regra(f"escreve {alvo} com a secção Instalação"))
                self.assertTrue(content_rule_result("has_section:instalacao", bom, alvo)[0])
                self.assertFalse(content_rule_result("has_section:instalacao", mau, alvo)[0])

    def test_ini_malformado_sem_veredicto(self):
        ok, _ = content_rule_result("has_section:a", "[a]\nx=1\n[a]\n", "app.ini")
        self.assertIsNone(ok)

    def test_sem_parser_continua_unprovable(self):
        for alvo in ("notas.txt", "script.py", "dados.yaml"):
            with self.subTest(alvo=alvo):
                self.assertEqual("", _regra(f"escreve {alvo} com a secção Riscos"))


if __name__ == "__main__":
    unittest.main()

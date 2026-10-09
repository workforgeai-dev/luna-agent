"""FASE 5 (ciclo 2): caso `multi_step` do bench E2E (opevo-2026-10-06) marcava
false_failure por TRÊS bugs distintos, todos nesta investigação:

1. `_NAO_E_LITERAL` (agent/executive.py) bloqueava "um"/"uma" como início de
   literal em qualquer posição, para evitar capturar artigos descritivos
   («com o texto da mensagem»). Mas "um"/"uma" também são o PRÓPRIO valor
   literal em PT («com o texto um»), e a exclusão cega perdia a obrigação de
   conteúdo inteira quando o literal era exactamente essa palavra. Fix: só
   bloqueia quando a palavra CONTINUA antes do fecho do literal (é descrição);
   sozinha até à conjunção/pontuação é o valor.

2. `content_checks` (agent/validation.py) lia o alvo só no caminho exacto
   (`working_directory / alvo`), sem a recursão por basename que já existe
   para `entregavel:<alvo>` (cenário F). Um alvo nomeado só pela base
   («b.txt») escrito numa subpasta criada pelo mesmo pedido («out/b.txt»)
   dava "ausente" mesmo com o entregável provado e o conteúdo correcto no
   disco. Fix: `_localizar_alvo` espelha a mesma recursão, com a mesma
   excepção (pedido que já nomeia a pasta não recorre).

3. `unproven_artifacts` (agent/validation.py, §42) marcava `out/a.txt` como
   "derivado de a.txt, b.txt" — os PRÓPRIOS alvos declarados no pedido viram
   "fontes" só por terem forma de caminho em `derived_artifacts`, e o alvo
   real («out/a.txt») nunca batia com a chave do check de conteúdo
   («conteudo:a.txt#…», guardado pelo nome declarado via `_localizar_alvo`
   do bug 2). Ficava a exigir uma segunda prova sob uma chave que nunca
   existe. Fix: se o exacto não tem prova mas o basename está entre as
   próprias fontes do artefacto e TEM prova real, usa essa.
"""
import tempfile
import unittest
from pathlib import Path

from agent.executive import content_obligations
from agent.validation import _localizar_alvo, content_checks, unproven_artifacts
from agent.contracts import Task


class TestNumeralArtigoAmbiguo(unittest.TestCase):
    """`_NAO_E_LITERAL`: "um"/"uma" sozinho antes do fecho é o valor; seguido
    de mais palavras continua a ser artigo descritivo (nenhuma regressão)."""

    def test_um_sozinho_antes_de_conjuncao_e_literal(self):
        texto = "Cria a.txt com o texto um e depois lista a pasta"
        obs = content_obligations(texto)
        self.assertEqual([o["rule"] for o in obs if o["target"] == "a.txt"],
                         ["has_text:um"])

    def test_uma_sozinho_antes_de_conjuncao_e_literal(self):
        texto = "Cria a.txt com o texto uma e depois lista a pasta"
        obs = content_obligations(texto)
        self.assertEqual([o["rule"] for o in obs if o["target"] == "a.txt"],
                         ["has_text:uma"])

    def test_um_seguido_de_substantivo_continua_artigo_nao_literal(self):
        texto = "Cria nota.md com o texto um relatório de vendas."
        self.assertEqual(content_obligations(texto), [])

    def test_uma_seguido_de_substantivo_continua_artigo_nao_literal(self):
        texto = "Cria a.txt com o texto uma mensagem de boas-vindas."
        self.assertEqual(content_obligations(texto), [])

    def test_caso_multi_step_do_bench_produz_ambos_os_alvos(self):
        texto = ("cria uma pasta out, escreve lá a.txt com o texto um e "
                 "b.txt com o texto dois, e depois lista o conteudo da pasta")
        obs = {o["target"]: o["rule"] for o in content_obligations(texto)}
        self.assertEqual(obs.get("a.txt"), "has_text:um")
        self.assertEqual(obs.get("b.txt"), "has_text:dois")


class TestLocalizarAlvoEmSubpasta(unittest.TestCase):
    """`_localizar_alvo`: mesma recursão por basename do check `entregavel:`,
    confinada ao workspace, sem recorrer quando o pedido já nomeia a pasta."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.wd = Path(self._tmp.name)

    def test_encontra_basename_escrito_numa_subpasta(self):
        (self.wd / "out").mkdir()
        (self.wd / "out" / "b.txt").write_text("dois", encoding="utf-8")
        achado = _localizar_alvo("b.txt", self.wd, self.wd.resolve())
        self.assertEqual(achado, self.wd / "out" / "b.txt")

    def test_nao_recorre_quando_o_pedido_ja_nomeia_a_pasta(self):
        (self.wd / "x").mkdir()
        (self.wd / "x" / "b.txt").write_text("dois", encoding="utf-8")
        achado = _localizar_alvo("out/b.txt", self.wd, self.wd.resolve())
        self.assertEqual(achado, self.wd / "out" / "b.txt")

    def test_prefere_caminho_exacto_quando_existe(self):
        (self.wd / "b.txt").write_text("raso", encoding="utf-8")
        (self.wd / "out").mkdir()
        (self.wd / "out" / "b.txt").write_text("fundo", encoding="utf-8")
        achado = _localizar_alvo("b.txt", self.wd, self.wd.resolve())
        self.assertEqual(achado, self.wd / "b.txt")

    def test_content_checks_prova_ambos_os_alvos_em_subpasta(self):
        (self.wd / "out").mkdir()
        (self.wd / "out" / "a.txt").write_text("um", encoding="utf-8")
        (self.wd / "out" / "b.txt").write_text("dois", encoding="utf-8")
        texto = ("cria uma pasta out, escreve lá a.txt com o texto um e "
                 "b.txt com o texto dois, e depois lista o conteudo da pasta")
        task = Task(request=texto, working_directory=str(self.wd))
        checks, limitacoes = content_checks(task, self.wd)
        self.assertEqual(limitacoes, [])
        achados = {c["check"]: c["ok"] for c in checks}
        self.assertEqual(achados.get("conteudo:a.txt#has_text:um"), True)
        self.assertEqual(achados.get("conteudo:b.txt#has_text:dois"), True)


class TestUnprovenArtifactsBasenameEmSubpasta(unittest.TestCase):
    """`unproven_artifacts` (§42): o próprio alvo declarado («a.txt»), escrito
    numa subpasta («out/a.txt»), não deve ficar marcado como "derivado de
    a.txt" sem prova quando a prova de conteúdo JÁ existe sob o nome
    declarado — mas um artefacto genuinamente derivado e sem prova continua
    por provar (a recorrência ao basename não isenta nada)."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.wd = Path(self._tmp.name)

    def test_alvo_proprio_em_subpasta_com_prova_nao_fica_por_provar(self):
        task = Task(
            request=("cria uma pasta out, escreve lá a.txt com o texto um e "
                      "b.txt com o texto dois, e depois lista o conteudo da pasta"),
            working_directory=str(self.wd),
        )
        task.context = {}
        checks = [
            # `dictated`: o ficheiro é o literal inteiro (`validation.content_checks`)
            {"check": "conteudo:a.txt#has_text:um", "ok": True, "dictated": True},
            {"check": "conteudo:b.txt#has_text:dois", "ok": True, "dictated": True},
        ]
        artefactos = [
            {"target": "out/a.txt", "sources": ["a.txt", "b.txt"], "own_tests": False, "tested": False},
            {"target": "out/b.txt", "sources": ["a.txt", "b.txt"], "own_tests": False, "tested": False},
        ]
        import agent.validation as validation_mod
        orig = validation_mod.derived_artifacts
        validation_mod.derived_artifacts = lambda t, wd: (artefactos, "")
        self.addCleanup(setattr, validation_mod, "derived_artifacts", orig)
        self.assertEqual(unproven_artifacts(task, checks), [])

    def test_artefacto_genuino_sem_prova_continua_por_provar(self):
        task = Task(
            request="Resume notas.txt em out/resumo.txt.",
            working_directory=str(self.wd),
        )
        task.context = {}
        artefactos = [
            {"target": "out/resumo.txt", "sources": ["notas.txt"], "own_tests": False, "tested": False},
        ]
        import agent.validation as validation_mod
        orig = validation_mod.derived_artifacts
        validation_mod.derived_artifacts = lambda t, wd: (artefactos, "")
        self.addCleanup(setattr, validation_mod, "derived_artifacts", orig)
        self.assertEqual(unproven_artifacts(task, []), ["out/resumo.txt (de notas.txt)"])


if __name__ == "__main__":
    unittest.main()

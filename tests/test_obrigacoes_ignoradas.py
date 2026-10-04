"""Obrigações inequívocas que podiam ser ignoradas e ainda assim dar COMPLETED.

COPY: «Copia a.txt para b.txt. Ignora a primeira linha.» provava a cópia por
`sha(alvo) == sha(fonte)`, que é a prova da cópia INTEGRAL: copiar tudo dava
COMPLETED. Com restrição a prova sai (INCOMPLETE), nunca é criada.

CONTENT: «Cria X. Não incluas a palavra "adeus".» não declarava obrigação
nenhuma e um X com «adeus» dava COMPLETED. Agora é `forbidden_text`, com a
régua de `has_text` ao contrário.

STATE: a sidecar `workspace-snapshots/<id>.json` não estava selada; reescrevê-la
(à mão ou pelo próprio agente) declarava o artefacto pré-existente e tirava a
limitação de conteúdo derivado. O sha vai agora no contexto selado.
"""
import json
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
from agent.executive import (content_obligations, content_rule_result,  # noqa: E402
                             copy_restricted, declared_requirements)
from agent.runtime import AgentRuntime                           # noqa: E402
from agent.validation import _percorre, copy_checks, derived_artifacts  # noqa: E402
from test_m362_completion import _Base, _escreve                 # noqa: E402

SRC = b"cabecalho\nlinha2\nlinha3\n"
SEM1, SO2 = "linha2\nlinha3\n", "linha2\n"
CP = {"thought": "cp", "tool": "run", "args": {"command": "cp a.txt b.txt"}}
FEITO = {"done": True, "result": "Feito."}
_ORIG = (rt_mod.make_plan, rt_mod.next_action)


def tearDownModule():
    rt_mod.make_plan, rt_mod.next_action = _ORIG


RESTRITAS = ("Copia a.txt para b.txt. Ignora a primeira linha.",
             "Copia a.txt para b.txt. Sem a primeira linha.",
             "Copia a.txt para b.txt. Remove a primeira linha.",
             "Copia a.txt para b.txt. Exclui a primeira linha.",
             "Copia apenas a segunda linha de a.txt para b.txt.",
             "Copia todas as linhas de a.txt excepto a primeira para b.txt.",
             "Copia a.txt para b.txt. Não incluas a primeira linha.",
             "Copia a.txt para b.txt. Ignora a primeira linha se existir.")
SAIDA = "saida.txt"
NEG = f'Cria o ficheiro {SAIDA}. Não incluas a palavra "adeus".'


def _rel(t):
    return [(c["check"], c["ok"]) for c in (t.validation or {}).get("checks", [])
            if c["check"].startswith("conteudo:")]


class Copia(_Base):

    def copia(self, pedido, acao):
        return self.corre(pedido, [acao], {"a.txt": SRC})

    def test_copia_simples_continua_provada(self):
        for acao in (CP, _escreve("b.txt", SRC.decode())):
            with self.subTest(acao=acao["tool"]):
                t = self.copia("Copia a.txt para b.txt.", acao)
                self.assertEqual(TaskState.COMPLETED, t.status, self.resumo(t))
                self.assertIn(("conteudo:b.txt#copia:a.txt", True), _rel(t))

    def test_copia_restrita_ignorada_nao_completa(self):
        for pedido in RESTRITAS:
            for acao in (CP, _escreve("b.txt", SRC.decode())):
                with self.subTest(pedido=pedido, acao=acao["tool"]):
                    t = self.copia(pedido, acao)
                    self.assertNotEqual(TaskState.COMPLETED, t.status, self.resumo(t))
                    self.assertEqual([], [c for c, _ in _rel(t) if "#copia:" in c])

    def test_copia_restrita_cumprida_ou_violada_nao_e_refutada_nem_provada(self):
        for pedido in RESTRITAS:
            for conteudo in (SEM1, SO2, "outra coisa\n"):
                with self.subTest(pedido=pedido, conteudo=conteudo):
                    t = self.copia(pedido, _escreve("b.txt", conteudo))
                    self.assertNotEqual(TaskState.COMPLETED, t.status, self.resumo(t))

    def test_fonte_alterada_nao_prova_copia(self):
        t = self.corre("Copia a.txt para b.txt.",
                       [_escreve("a.txt", "outro\n"), _escreve("b.txt", "outro\n")], {"a.txt": SRC})
        self.assertNotEqual(TaskState.COMPLETED, t.status, self.resumo(t))

    def test_sem_falso_positivo(self):
        for pedido in ("Copia a.txt para b.txt.",
                       "Copia a.txt para b.txt. Mantém a primeira linha.",
                       "Copia a.txt para b.txt. Explica porque a primeira linha é importante.",
                       'Copia o ficheiro "sem dados.txt" para b.txt.'):
            with self.subTest(pedido=pedido):
                self.assertFalse(copy_restricted(pedido))
        for pedido in RESTRITAS:
            with self.subTest(pedido=pedido):
                self.assertTrue(copy_restricted(pedido))

    def test_so_a_forma_fechada_prova(self):
        # recorte ou transformação sem vocabulário de restrição: a frase não é
        # «Copia FONTE para ALVO» inteira, logo bytes iguais não provam nada
        for pedido in ("Copia a segunda linha de a.txt para b.txt.",
                       "Copia a.txt para b.txt a partir da segunda linha.",
                       "Copia as linhas 2 a 3 de a.txt para b.txt.",
                       "Copia a.txt para b.txt em maiúsculas.",
                       "Copy a.txt to b.txt keeping just the header."):
            with self.subTest(pedido=pedido):
                self.assertFalse(copy_restricted(pedido))
                t = self.copia(pedido, CP)
                self.assertNotEqual(TaskState.COMPLETED, t.status, self.resumo(t))
                self.assertEqual([], [c for c, _ in _rel(t) if "#copia:" in c])
        for pedido in ("Copia o conteúdo de a.txt para b.txt.", "Copia o ficheiro a.txt para b.txt.",
                       "Copy a.txt to b.txt.", 'Copia "a.txt" para "b.txt".'):
            with self.subTest(pedido=pedido):
                t = self.copia(pedido, CP)
                self.assertEqual(TaskState.COMPLETED, t.status, self.resumo(t))

    def test_retomada_reavalia_pelo_pedido(self):
        for pedido, esperado in (("Copia a.txt para b.txt.", 1), (RESTRITAS[0], 0)):
            with self.subTest(pedido=pedido):
                t = self.copia(pedido, CP)
                t = Task.from_dict(t.to_dict())
                self.assertEqual(esperado, len(copy_checks(t, self.wd)))


class ConteudoNegativo(_Base):

    def escreve(self, conteudo, pedido=NEG):
        return self.corre(pedido, [_escreve(SAIDA, conteudo), FEITO])

    def test_extraccao_fechada(self):
        casos = {NEG: "forbidden_text:adeus",
                 f'Cria o ficheiro {SAIDA} que não contenha "adeus".': "forbidden_text:adeus",
                 f"Cria o ficheiro {SAIDA} sem a palavra adeus.": "forbidden_text:adeus",
                 f'Create {SAIDA}. Do not include the word "bom dia".': "forbidden_text:bom_dia"}
        for pedido, regra in casos.items():
            with self.subTest(pedido=pedido):
                self.assertEqual([(SAIDA, regra)],
                                 [(o["target"], o["rule"]) for o in content_obligations(pedido)])
        # positivo e negativo na mesma cláusula: as duas obrigações
        self.assertEqual(["has_text:ola", "forbidden_text:adeus"],
                         [o["rule"] for o in content_obligations(
                             f'Cria {SAIDA} com o texto "olá" e sem a palavra "adeus".')])

    def test_sem_obrigacao_inventada(self):
        for pedido in (f"Cria o ficheiro {SAIDA}.", "Explica porque não incluas \"x\" é mau.",
                       f"Cria o ficheiro {SAIDA} com o texto olá.",
                       f"Cria o ficheiro {SAIDA}. Não incluas apenas a primeira linha."):
            with self.subTest(pedido=pedido):
                self.assertEqual([], [o for o in content_obligations(pedido)
                                      if o["rule"].startswith("forbidden_text")])

    def test_ausente_completa_presente_falha(self):
        t = self.escreve("olá\n")
        self.assertEqual(TaskState.COMPLETED, t.status, self.resumo(t))
        self.assertIn((f"conteudo:{SAIDA}#forbidden_text:adeus", True), _rel(t))
        for conteudo in ("olá adeus\n", "ADEUS\n", "adeus\nadeus\n", "Adeus, mundo.\n"):
            with self.subTest(conteudo=conteudo):
                t = self.escreve(conteudo)
                self.assertEqual(TaskState.FAILED, t.status, self.resumo(t))
                self.assertIn((f"conteudo:{SAIDA}#forbidden_text:adeus", False), _rel(t))

    def test_alvo_inexistente_nao_completa(self):
        t = self.corre(NEG, [FEITO])
        self.assertNotEqual(TaskState.COMPLETED, t.status, self.resumo(t))

    def test_strict_ausente_e_meia_prova(self):
        # HIGH exige caminho independente: um check de conteúdo é PARTIAL, como has_text
        t = self.corre(f'Cria relatorio.txt. Não incluas a palavra "adeus".',
                       [_escreve("relatorio.txt", "olá\n"), FEITO])
        self.assertEqual(TaskState.INCOMPLETE, t.status, self.resumo(t))

    def test_regua_de_has_text(self):
        self.assertEqual(True, content_rule_result("forbidden_text:adeus", "adeusinho")[0])
        self.assertEqual(False, content_rule_result("forbidden_text:adeus", "Olá ADEUS!")[0])
        self.assertEqual(False, content_rule_result("forbidden_text:adeus", "ádéus")[0])
        self.assertEqual(False, content_rule_result("forbidden_text:bom_dia", "bom-dia")[0])
        self.assertEqual(True, content_rule_result("forbidden_text:adeus", "\ufeffolá")[0])
        # has_text mantém a semântica
        self.assertEqual(False, content_rule_result("has_text:adeus", "adeusinho")[0])
        self.assertEqual(True, content_rule_result("has_text:adeus", "Olá ADEUS!")[0])

    def test_texto_fora_da_regua_e_indecidivel(self):
        for texto in ("olá a\u200bdeus", "olá \u0430deus", "olá ade\u00adus", "ad\x00eus",
                      "ad\u034feus", "ade\ufe0fus", "ad\u20dfeus", "ad\u0903eus", "ad\u212eus"):
            with self.subTest(texto=texto):
                self.assertIsNone(content_rule_result("forbidden_text:adeus", texto)[0])
        # acentos e pontuação tipográfica continuam na régua
        self.assertIs(True, content_rule_result("forbidden_text:adeus",
                                                "Olá, ação — «ok» “sim” ‘não’…\n")[0])
        for conteudo in ("olá a\u200bdeus\n", "olá \u0430deus\n", "olá ad\u034feus\n"):
            with self.subTest(conteudo=conteudo):
                t = self.escreve(conteudo)
                self.assertNotEqual(TaskState.COMPLETED, t.status, self.resumo(t))

    def test_binario_nao_completa(self):
        t = self.corre(NEG, [{"thought": "b", "tool": "run",
                              "args": {"command": f"printf '\\377\\376adeus' > {SAIDA}"}}, FEITO])
        self.assertNotEqual(TaskState.COMPLETED, t.status, self.resumo(t))

    def test_literal_sem_regua_e_alvo_ambiguo_ficam_unprovable(self):
        for pedido in (f'Cria o ficheiro {SAIDA}. Não incluas "€".',
                       f'Cria o ficheiro {SAIDA}. Não incluas "C#".',
                       f'Cria o ficheiro {SAIDA}. Não incluas "1.0".',
                       f'Cria o ficheiro {SAIDA} e notas.txt. Não incluas "adeus".'):
            with self.subTest(pedido=pedido):
                reqs = [r for r in declared_requirements(pedido) if r["kind"] == "content"]
                self.assertTrue(reqs)
                self.assertEqual([], content_obligations(pedido))
                t = self.corre(pedido, [_escreve(SAIDA, "olá\n"), _escreve("notas.txt", "x\n"), FEITO])
                self.assertNotEqual(TaskState.COMPLETED, t.status, self.resumo(t))

    def test_pontuacao_no_literal_nao_refuta_por_engano(self):
        t = self.escreve("C\n", f'Cria o ficheiro {SAIDA}. Não incluas "C#".')
        self.assertNotEqual(TaskState.FAILED, t.status, self.resumo(t))

    def test_outro_ficheiro_ou_outro_literal_ficam_unprovable(self):
        # a frase fala de app.js (não entregável): a regra não cai em saida.txt;
        # «"adeus" nem "olá"»: provar só «adeus» seria prova parcial
        for pedido, acoes in ((f'Cria o ficheiro {SAIDA}. Em app.js não incluas "eval".',
                               [_escreve(SAIDA, "ok\n"), _escreve("app.js", "eval(x)\n")]),
                              (f'Cria o ficheiro {SAIDA}. Não incluas "adeus" nem "olá".',
                               [_escreve(SAIDA, "olá\n")])):
            with self.subTest(pedido=pedido):
                self.assertEqual([], [o for o in content_obligations(pedido)
                                      if o["rule"].startswith("forbidden_text")])
                t = self.corre(pedido, acoes + [FEITO])
                self.assertNotEqual(TaskState.COMPLETED, t.status, self.resumo(t))

    def test_proibicao_nao_prova_derivado(self):
        # ausência de «adeus» não diz nada do que saida.txt TEM: o artefacto
        # derivado de notas.txt continua sem prova (INCOMPLETE como sem a regra)
        for pedido in (f'A partir de notas.txt, escreve {SAIDA}. Não incluas "adeus".',
                       f'Lê notas.txt e escreve {SAIDA}. Não incluas "adeus".'):
            with self.subTest(pedido=pedido):
                t = self.corre(pedido, [_escreve(SAIDA, "inventado\n"), FEITO],
                               {"notas.txt": b"facto 1\nfacto 2\n"})
                self.assertIn((f"conteudo:{SAIDA}#forbidden_text:adeus", True), _rel(t))
                self.assertNotEqual(TaskState.COMPLETED, t.status, self.resumo(t))

    def test_proibicao_nao_compensa_falha_de_execucao(self):
        # C4b: só prova POSITIVA de conteúdo compensa um passo falhado
        t = self.corre(NEG, [{"thought": "f", "tool": "run", "args": {"command": "false"}},
                             _escreve(SAIDA, "olá\n"), FEITO])
        self.assertNotEqual(TaskState.COMPLETED, t.status, self.resumo(t))

    def test_retomada_mantem_a_obrigacao(self):
        t = self.escreve("olá\n")
        (self.wd / SAIDA).write_text("adeus\n")
        t = Task.from_dict(t.to_dict())
        self.assertEqual([(SAIDA, "forbidden_text:adeus")],
                         [(o["target"], o["rule"]) for o in content_obligations(t.request)])


class SidecarDoSnapshot(_Base):
    PEDIDO = "Usa dados.txt para escrever um resumo."

    def test_sidecar_reescrita_volta_a_ilegivel(self):
        t = self.corre(self.PEDIDO, [_escreve("resumo.txt", "inventado\n")], {"dados.txt": b"a\nb\n"})
        self.assertNotEqual(TaskState.COMPLETED, t.status, self.resumo(t))
        snap = t.context["_workspace_snapshot"]
        self.assertEqual("", derived_artifacts(t, self.wd)[1])
        agora, _ = _percorre(self.wd, snap["exclude"])
        Path(snap["files"]).write_text(json.dumps(agora))
        t = Task.from_dict(t.to_dict())
        self.assertEqual(([], ), derived_artifacts(t, self.wd)[:1])
        self.assertIn("snapshot do workspace ilegível", derived_artifacts(t, self.wd)[1])

    def test_agente_nao_forja_a_sidecar(self):
        wd = Path(self._tmp.name) / "proj"
        wd.mkdir()
        (wd / "dados.txt").write_text("a\nb\n")
        cfg = AgentConfig(state_root=wd / "state")
        cfg.mcp_enabled = False
        cfg.rag_enabled = False
        cfg = cfg.ensure()
        t = Task(request=self.PEDIDO, working_directory=str(wd))

        def forja():
            snap = t.context["_workspace_snapshot"]
            agora, _ = _percorre(wd, snap["exclude"])
            return _escreve(os.path.relpath(snap["files"], wd), json.dumps(agora))

        seq = [_escreve("resumo.txt", "inventado\n"), forja]
        rt_mod.make_plan = lambda llm, request, context: ["passo"]
        rt_mod.next_action = lambda *a, **k: (seq.pop(0)() if callable(seq[0]) else seq.pop(0)) \
            if seq else {"done": True, "result": "fim"}
        runtime = AgentRuntime(cfg, lambda step, decision: True)
        runtime.progress = lambda *a, **k: None
        t = runtime.run(t)
        self.assertTrue(all(s.ok for s in t.steps), self.resumo(t))
        self.assertEqual(2, len(t.steps))
        self.assertNotEqual(TaskState.COMPLETED, t.status, self.resumo(t))


if __name__ == "__main__":
    unittest.main()

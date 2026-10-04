"""Closeout §39, B3 — «Converte X em Y» só conclui com prova de conteúdo.

«Converte clientes.csv em clientes.json» não tinha verbo de criação: sem
entregável, sem derivado, sem obrigação, e qualquer clientes.json (ou nenhum)
dava COMPLETED. Agora a conversão declara Y como entregável e uma obrigação
de conteúdo `convert:<de>_<para>`, provada comparando Y com X tal como X
estava antes do primeiro passo. Sem regra para o par, UNPROVABLE (INCOMPLETE).

Folhas de skill: `validar: <check>` é satisfeita pelo check exacto e
`raciocínio: ...` não é trabalho pendente; nenhuma das duas passa a DONE.

Runtime real (`AgentRuntime.run`), LLM scriptado, sem RAG/memória/rede.
"""
import os
import unittest

os.environ.setdefault("AI_MEMORY", "0")
os.environ.setdefault("AI_DOCUMENTS", "0")
os.environ.setdefault("AI_RAG", "0")

import agent.runtime as rt_mod                                   # noqa: E402
from agent import hierarchy as hier                              # noqa: E402
from agent.contracts import Task, TaskState                      # noqa: E402
from agent.executive import (content_obligations, content_rule_result,  # noqa: E402
                             conversions, declared_deliverables)
from agent.validation import proof_note                          # noqa: E402
from test_closeout_b1 import _razao                              # noqa: E402
from test_m362_completion import _Base, _escreve                 # noqa: E402

_ORIG = (rt_mod.make_plan, rt_mod.next_action)


def tearDownModule():
    rt_mod.make_plan, rt_mod.next_action = _ORIG


CSV = b"nome,cidade,idade\nAna,Porto,31\nRui,Braga,27\n"
PEDIDO = "Converte clientes.csv em clientes.json (lista de objectos com as chaves das colunas)."
JSON_OK = ('[{"nome": "Ana", "cidade": "Porto", "idade": 31},'
           ' {"nome": "Rui", "cidade": "Braga", "idade": "27"}]\n')
JSON_REORDENADO = ('[{"nome": "Rui", "cidade": "Braga", "idade": 27},'
                   ' {"nome": "Ana", "cidade": "Porto", "idade": 31}]\n')
JSON_ERRADO = ('[{"nome": "Ana", "cidade": "Lisboa", "idade": 31},'
               ' {"nome": "Rui", "cidade": "Braga", "idade": 27}]\n')
JSON_INCOMPLETO = '[{"nome": "Ana", "cidade": "Porto", "idade": 31}]\n'
JSON_MALFORMADO = '[{"nome": "Ana", "cidade": "Porto", "idade": 31},\n'
TXT = b"primeira linha\n\nsegunda linha\n"
PEDIDO_TXT = "Transforma notas.txt em notas.json, uma string por linha."


def _cp(src, dst):
    return {"thought": "cp", "tool": "run", "args": {"command": f"cp {src} {dst}"}}


def _res(t):
    return {r["criterion"]: r["status"]
            for r in ((t.context.get("verification") or {}).get("results") or {}).values()}


class Conversao(_Base):

    def conv(self, conteudo, pedido=PEDIDO, alvo="clientes.json", ficheiros=None):
        return self.corre(pedido, [_escreve(alvo, conteudo)],
                          ficheiros if ficheiros is not None else {"clientes.csv": CSV})

    def test_1_csv_json_correcto_completa(self):
        t = self.conv(JSON_OK)
        self.assertEqual(TaskState.COMPLETED, t.status, self.resumo(t))
        self.assertIn(("conteudo:clientes.json#convert:csv_json", True),
                      [(c["check"], c["ok"]) for c in t.validation["checks"]])
        self.assertEqual(" (conteúdo verificado)", proof_note("PASS", t.validation["checks"]))

    def test_1b_ordem_diferente_continua_correcto(self):
        t = self.conv(JSON_REORDENADO)
        self.assertEqual(TaskState.COMPLETED, t.status, self.resumo(t))

    def test_2_valor_errado_nao_completa(self):
        t = self.conv(JSON_ERRADO)
        self.assertNotEqual(TaskState.COMPLETED, t.status, self.resumo(t))
        self.assertIn(("conteudo:clientes.json#convert:csv_json", False),
                      [(c["check"], c["ok"]) for c in t.validation["checks"]])

    def test_3_registo_em_falta_nao_completa(self):
        t = self.conv(JSON_INCOMPLETO)
        self.assertNotEqual(TaskState.COMPLETED, t.status, self.resumo(t))

    def test_3b_coluna_em_falta_nao_completa(self):
        t = self.conv('[{"nome": "Ana"}, {"nome": "Rui"}]\n')
        self.assertNotEqual(TaskState.COMPLETED, t.status, self.resumo(t))

    def test_4_json_malformado_nao_completa(self):
        t = self.conv(JSON_MALFORMADO)
        self.assertNotEqual(TaskState.COMPLETED, t.status, self.resumo(t))

    def test_4b_alvo_ausente_nao_completa(self):
        t = self.corre(PEDIDO, [{"done": True, "result": "convertido"}], {"clientes.csv": CSV})
        self.assertNotEqual(TaskState.COMPLETED, t.status, self.resumo(t))

    def test_5_txt_json_correcto_completa(self):
        t = self.conv('["primeira linha", "segunda linha"]\n', PEDIDO_TXT, "notas.json",
                      {"notas.txt": TXT})
        self.assertEqual(TaskState.COMPLETED, t.status, self.resumo(t))

    def test_5b_txt_json_errado_nao_completa(self):
        t = self.conv('["primeira linha"]\n', PEDIDO_TXT, "notas.json", {"notas.txt": TXT})
        self.assertNotEqual(TaskState.COMPLETED, t.status, self.resumo(t))

    def test_5c_csv_tsv_por_copia_de_bytes_nao_completa(self):
        # `cp` produz um .tsv com vírgulas: existe, tem bytes, e não é a conversão
        t = self.corre("Converte clientes.csv em clientes.tsv.",
                       [_cp("clientes.csv", "clientes.tsv")], {"clientes.csv": CSV})
        self.assertNotEqual(TaskState.COMPLETED, t.status, self.resumo(t))

    def test_6_par_sem_regra_fica_incomplete(self):
        t = self.corre("Converte leitura.md em leitura.html.",
                       [_escreve("leitura.html", "<h1>Leitura</h1>\n")],
                       {"leitura.md": b"# Leitura\n"})
        self.assertEqual(TaskState.INCOMPLETE, t.status, self.resumo(t))

    def test_6b_normalizacao_sem_regra_fica_incomplete(self):
        t = self.corre("Normaliza nomes.txt para nomes_limpos.txt.",
                       [_escreve("nomes_limpos.txt", "ana\nrui\n")],
                       {"nomes.txt": b"Ana \n RUI\n"})
        self.assertEqual(TaskState.INCOMPLETE, t.status, self.resumo(t))

    def test_6c_forma_nao_suportada_fica_incomplete_nao_failed(self):
        t = self.conv('{"clientes": [{"nome": "Ana", "cidade": "Porto", "idade": 31}]}\n')
        self.assertEqual(TaskState.INCOMPLETE, t.status, self.resumo(t))

    def test_6d_fonte_reescrita_pelo_agente_nao_prova(self):
        # a fonte é alterada para bater com o alvo: sem âncora independente
        t = self.corre(PEDIDO, [_escreve("clientes.csv", "nome\nAna\n"),
                                _escreve("clientes.json", '[{"nome": "Ana"}]\n')],
                       {"clientes.csv": CSV})
        self.assertNotEqual(TaskState.COMPLETED, t.status, self.resumo(t))
        self.assertIn("fonte alterada durante a task", " ".join(t.validation["limitations"]))

    def test_6e_fonte_fora_do_workspace_fica_incomplete(self):
        t = self.corre("Converte ../clientes.csv em clientes.json.",
                       [_escreve("clientes.json", JSON_OK)])
        self.assertEqual(TaskState.INCOMPLETE, t.status, self.resumo(t))

    def test_parafrases_tambem_exigem_a_conversao(self):
        # verifier B3: com o verbo de criação entre fonte e alvo não havia obrigação
        for pedido in ("Converte clientes.csv e grava o resultado em clientes.json.",
                       "Por favor converte clientes.csv, gerando clientes.json.",
                       "Converte clientes.csv em JSON e guarda como clientes.json.",
                       "Converte clientes.csv em JSON e grava em clientes.json."):
            with self.subTest(pedido=pedido):
                self.assertNotEqual(TaskState.COMPLETED, self.conv(JSON_INCOMPLETO, pedido).status)
                self.assertEqual(TaskState.COMPLETED, self.conv(JSON_OK, pedido).status)

    def test_6f_conversao_com_restricao_fica_incomplete_nao_failed(self):
        # E2E D: a projecção pedida era refutada pela conversão integral
        projeccao = '[{"nome": "Ana", "cidade": "Porto"}, {"nome": "Rui", "cidade": "Braga"}]\n'
        for pedido in ("Converte clientes.csv em clientes.json, mas deixa de fora a coluna idade.",
                       "Converte só os clientes do Porto de clientes.csv em clientes.json."):
            with self.subTest(pedido=pedido):
                t = self.conv(projeccao, pedido)
                self.assertEqual(TaskState.INCOMPLETE, t.status, self.resumo(t))
                self.assertEqual([], content_obligations(pedido))

    def test_6g_restricao_noutra_frase_tambem_tira_a_regra(self):
        # auditoria pós-T4: a restrição só era procurada na frase da conversão.
        # Ignorá-la dava COMPLETED com o check True; obedecer dava FAILED.
        projeccao = '[{"nome": "Ana", "cidade": "Porto"}, {"nome": "Rui", "cidade": "Braga"}]\n'
        for pedido in ("Converte clientes.csv em clientes.json. Remove a coluna idade.",
                       "Converte clientes.csv em clientes.json.\nExclui a coluna idade.",
                       "Converte clientes.csv em clientes.json. Não incluas a coluna idade.",
                       "Converte clientes.csv em clientes.json. Só os clientes do Porto.",
                       "Remove a coluna idade. Converte clientes.csv em clientes.json."):
            with self.subTest(pedido=pedido):
                self.assertEqual([], content_obligations(pedido))
                ignorou = self.conv(JSON_OK, pedido)
                self.assertNotEqual(TaskState.COMPLETED, ignorou.status, self.resumo(ignorou))
                self.assertFalse([c for c in ignorou.validation["checks"]
                                  if c["check"].startswith("conteudo:")])
                self.assertEqual(TaskState.INCOMPLETE, self.conv(projeccao, pedido).status)

    def test_6h_outra_frase_sem_restricao_mantem_a_prova(self):
        pedido = "Lê clientes.csv. Converte clientes.csv em clientes.json."
        self.assertEqual(["convert:csv_json"], [o["rule"] for o in content_obligations(pedido)])
        self.assertEqual(TaskState.COMPLETED, self.conv(JSON_OK, pedido).status)
        self.assertNotEqual(TaskState.COMPLETED, self.conv(JSON_ERRADO, pedido).status)

    def test_6i_retomada_com_ancora_antiga_nao_ressuscita_a_regra(self):
        # task criada antes da correcção (âncora gravada) e retomada depois:
        # a obrigação sai do pedido, não da âncora, por isso não há check
        import hashlib
        import tempfile
        from pathlib import Path
        from agent.validation import content_checks, conversion_sources_snapshot
        casos = (("Converte clientes.csv em clientes.json. Remove a coluna idade.",
                  "clientes.csv", CSV, "clientes.json", JSON_OK),
                 ("Ordena as linhas de nomes.txt alfabeticamente e grava em b.txt. "
                  "Remove as linhas repetidas.", "nomes.txt", b"b\na\na\n", "b.txt", "a\na\nb\n"),
                 ("Exclui o cabeçalho. Cria r.txt com o número de linhas de d.txt.",
                  "d.txt", b"h\n1\n2\n", "r.txt", "3\n"))
        for pedido, fonte, bruto, alvo, conteudo in casos:
            with self.subTest(pedido=pedido), tempfile.TemporaryDirectory() as d:
                (Path(d) / fonte).write_bytes(bruto)
                (Path(d) / alvo).write_text(conteudo)
                t = Task(request=pedido, working_directory=d)
                t.context["_conversion_sources"] = {fonte: hashlib.sha256(bruto).hexdigest()[:16]}
                self.assertEqual({}, conversion_sources_snapshot(t, Path(d)))
                self.assertEqual([], content_checks(t, Path(d))[0])

    def test_10_existencia_nunca_e_promovida_a_conteudo(self):
        t = self.corre(PEDIDO, [_escreve("clientes.csv", "x\n1\n"),
                                _escreve("clientes.json", JSON_OK)], {"clientes.csv": CSV})
        checks = t.validation["checks"]
        self.assertIn(("entregavel:clientes.json", True), [(c["check"], c["ok"]) for c in checks])
        self.assertFalse([c for c in checks if c["check"].startswith("conteudo:")])
        self.assertEqual(" (existência verificada; conteúdo não verificado)",
                         proof_note("PASS", checks))
        self.assertEqual("VERIFIED", _res(t)["entregável clientes.json existe"])
        self.assertNotEqual("VERIFIED",
                            _res(t)["conteúdo de clientes.json satisfaz [convert:csv_json]"])
        self.assertNotEqual(TaskState.COMPLETED, t.status, self.resumo(t))
        self.assertIn("clientes.json", _razao(t))


class Reconhecimento(unittest.TestCase):

    def test_forma_fechada(self):
        self.assertEqual([("clientes.csv", "clientes.json")],
                         [(c["source"], c["target"]) for c in conversions(PEDIDO)])
        self.assertEqual(["notas.json"], declared_deliverables(PEDIDO_TXT))
        self.assertEqual([("dados.tsv", "dados.csv")], [
            (c["source"], c["target"])
            for c in conversions("Convert the file dados.tsv into dados.csv.")])

    def test_negacao_e_frases_diferentes_nao_declaram(self):
        for pedido in ("Não convertas a.csv em a.json.",
                       "Converte os dados. Depois lê a.csv em b.json.",
                       "Lê a.csv em b.json e resume."):
            with self.subTest(pedido=pedido):
                self.assertEqual([], conversions(pedido))

    def test_fonte_insegura_nao_tem_regra(self):
        for pedido in ("Converte ../x.csv em x.json.", "Converte /etc/x.csv em x.json.",
                       "Converte ~/x.csv em x.json."):
            with self.subTest(pedido=pedido):
                self.assertEqual(["x.json"], declared_deliverables(pedido))
                self.assertEqual([], content_obligations(pedido))

    def test_segundo_ficheiro_nao_e_fonte(self):
        for pedido in ("Converte a.csv em a.json e grava um resumo em r.txt.",
                       "Converte a.csv em a.json. Depois escreve r.txt."):
            with self.subTest(pedido=pedido):
                self.assertEqual([("a.csv", "a.json")],
                                 [(c["source"], c["target"]) for c in conversions(pedido)])
        for pedido in ("Converte a.csv e depois lê b.csv para comparar.",
                       "Converte a.csv e não grava nada em b.json."):
            with self.subTest(pedido=pedido):
                self.assertEqual([], conversions(pedido))

    def test_inteiros_grandes_nao_colapsam(self):
        fonte = "id,nome\n9007199254740993,Ana\n"
        self.assertFalse(content_rule_result(
            "convert:csv_json", '[{"id": 9007199254740992, "nome": "Ana"}]', "x", fonte)[0])
        self.assertTrue(content_rule_result(
            "convert:csv_json", '[{"id": 9007199254740993, "nome": "Ana"}]', "x", fonte)[0])

    def test_sem_fonte_nao_decide(self):
        self.assertIsNone(content_rule_result("convert:csv_json", JSON_OK, "c.json")[0])

    def test_regras_directas(self):
        csv = CSV.decode()
        casos = [("csv_json", csv, JSON_OK, True), ("csv_json", csv, JSON_ERRADO, False),
                 ("csv_json", csv, JSON_MALFORMADO, False),
                 ("csv_json", csv, '[{"nome": "Ana", "cidade": "Porto", "idade": [31]},'
                                   ' {"nome": "Rui", "cidade": "Braga", "idade": 27}]', False),
                 ("csv_json", "a,b\n1\n", "[]", None),
                 ("json_csv", JSON_OK, csv, True), ("json_csv", JSON_OK, "nome,cidade\nAna,Porto\n", False),
                 ("csv_tsv", csv, csv.replace(",", "\t"), True), ("csv_tsv", csv, csv, False),
                 ("txt_json", TXT.decode(), '["primeira linha", "", "segunda linha"]', True),
                 ("txt_json", TXT.decode(), '[{"l": "primeira linha"}]', None)]
        for par, fonte, alvo, esperado in casos:
            with self.subTest(par=par, alvo=alvo[:30]):
                self.assertIs(esperado, content_rule_result(f"convert:{par}", alvo, "x",
                                                            fonte)[0])


class FolhasSemAccao(unittest.TestCase):
    """Papel só para nós de SKILL, pelo prefixo de `extract_procedure`."""

    PROC = ["write_file: escrever clientes.json", "raciocínio: decidir o mapeamento",
            "validar: conteudo:clientes.json#convert:csv_json"]

    def task(self, origem="SKILL"):
        t = Task(request=PEDIDO, working_directory="/tmp")
        prop = hier.from_skill({"name": "csv2json", "procedure": self.PROC})
        self.assertTrue(hier.build(t, prop, source=origem)["installed"])
        return t

    def abertas(self, t):
        return {a["node_id"] for a in hier.goal_progress(t)["open_leaves"]}

    def test_papeis(self):
        t = self.task()
        papeis = {nid: n["role"] for nid, n in hier.state(t)["nodes"].items()}
        self.assertEqual({"sk0": "", "sk1": "", "sk2": "reasoning", "sk3": "verification"}, papeis)

    def test_raciocinio_nao_bloqueia_e_nao_e_done(self):
        t = self.task()
        self.assertEqual({"sk1", "sk3"}, self.abertas(t))
        self.assertEqual("PENDING", hier.get(t, "sk2")["status"])

    def test_verificacao_so_com_o_check_exacto_ok(self):
        t = self.task()
        for checks, aberta in (
                ([], True),
                ([{"check": "conteudo:clientes.json#convert:csv_json", "ok": False,
                   "level": "content"}], True),
                ([{"check": "entregavel:clientes.json", "ok": True, "level": "content"}], True),
                ([{"check": "conteudo:clientes.json#convert:csv_json", "ok": True,
                   "level": "content"}], False)):
            with self.subTest(checks=checks):
                t.validation = {"checks": checks}
                self.assertEqual(aberta, "sk3" in self.abertas(t))
                self.assertEqual("PENDING", hier.get(t, "sk3")["status"])
        self.assertIn("sk1", self.abertas(t))       # acção continua a exigir passo

    def test_modelo_nao_atribui_papel(self):
        t = self.task(origem="MODEL")
        t.validation = {"checks": [{"check": "conteudo:clientes.json#convert:csv_json",
                                    "ok": True, "level": "content"}]}
        self.assertTrue(all(n["role"] == "" for n in hier.state(t)["nodes"].values()))
        self.assertEqual({"sk1", "sk2", "sk3"}, self.abertas(t))


if __name__ == "__main__":
    unittest.main()

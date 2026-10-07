"""`planner._extract_json`: o objecto de TOPO da resposta do planeador, nunca
um aninhado. Bench opevo doc_docx (2026-10-07): o modelo fechava
`...]]}}]}` em vez de `...]]}]}}` em 2/3 chamadas, e o parser devolvia o
bloco `{"type": "table"}` dos args como a acção (EMPTY_ACTION 3x seguidas)."""
import unittest

from agent.planner import _extract_json, validate_action


class ExtractJson(unittest.TestCase):

    def test_objecto_valido_com_prosa_a_volta(self):
        self.assertEqual({"tool": "ls", "args": {}},
                         _extract_json('Ok: {"tool": "ls", "args": {}} feito'))

    def test_fechos_trocados_do_bench_sao_reparados(self):
        raw = ('{"thought":"x","tool":"doc_write","args":{"path":"r.docx","blocks":'
               '[{"type":"table","rows":[["a","50"]]}}]}')
        a = _extract_json(raw)
        self.assertEqual("doc_write", a["tool"])
        self.assertEqual([{"type": "table", "rows": [["a", "50"]]}], a["args"]["blocks"])
        self.assertIsNone(validate_action(a))

    def test_delimitadores_e_aspas_escapadas_dentro_de_strings_nao_contam(self):
        raw = '{"tool": "write_file", "args": {"content": "a } ] \\" { ["}}'
        self.assertEqual("a } ] \" { [", _extract_json(raw)["args"]["content"])

    def test_candidato_invalido_nunca_devolve_objecto_aninhado(self):
        self.assertIsNone(_extract_json('{"tool": "x", "args": {"a": 1}, oops}'))

    def test_truncado_nao_e_completado(self):
        self.assertIsNone(_extract_json('{"tool": "write_file", "args": {"content": "metade'))
        self.assertIsNone(_extract_json('{"tool": "doc_write", "args": {"blocks": [{"type": "p"}'))

    def test_chavetas_em_prosa_antes_da_accao_sao_saltadas(self):
        self.assertEqual({"done": True},
                         _extract_json('uso {x} aqui. {"done": true}'))

    def test_chaveta_de_prosa_por_fechar_nao_esconde_a_accao(self):
        self.assertEqual({"tool": "ls", "args": {}}, _extract_json(
            'nota: usa { chaves à letra sem fechar, depois: {"tool":"ls","args":{}}'))

    def test_sem_json(self):
        self.assertIsNone(_extract_json("não sei"))
        self.assertIsNone(_extract_json(""))


if __name__ == "__main__":
    unittest.main()

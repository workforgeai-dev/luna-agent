"""PHASE E — parsing da decomposição M28 (planner.propose_decomposition +
_extract_json_array, 2026-09-30).

Caminho de produção (runtime.py chama propose_decomposition) que estava sem
cobertura directa. O invariante travado aqui é epistémico, da mesma classe que
o PARSE_ERROR de next_action: saída do LLM que não é um array JSON válido NÃO
pode virar uma decomposição falsa — degrada para `[]` (task segue plana), nunca
inventa estrutura. `_extract_json_array` também garante que um objecto `{...}`
ou prosa sem array não passam por lista.

Sem rede e sem LLM real: o LLM é um stub que devolve texto fixo.
"""
from __future__ import annotations

import unittest

from agent.planner import _extract_json_array, propose_decomposition


class _FakeLLM:
    def __init__(self, raw: str):
        self._raw = raw
        self.calls = 0

    def complete_resilient(self, messages, task="planning", **kw):
        self.calls += 1
        return self._raw


class ExtractJsonArray(unittest.TestCase):
    def test_array_limpo(self):
        self.assertEqual(_extract_json_array('[1, 2, 3]'), [1, 2, 3])

    def test_array_embrulhado_em_prosa(self):
        self.assertEqual(_extract_json_array('claro:\n["a","b"]\nespero que ajude'),
                         ["a", "b"])

    def test_objecto_nao_e_lista(self):
        self.assertIsNone(_extract_json_array('{"x": 1}'))

    def test_prosa_sem_array_e_none(self):
        self.assertIsNone(_extract_json_array('não há aqui nenhuma estrutura'))

    def test_primeiro_balanceado_ignora_lixo_antes(self):
        self.assertEqual(_extract_json_array('texto [ partido e depois ["ok"]'),
                         ["ok"])

    def test_array_aninhado(self):
        self.assertEqual(_extract_json_array('[[1],[2]]'), [[1], [2]])


class ProposeDecomposition(unittest.TestCase):
    def _run(self, raw):
        llm = _FakeLLM(raw)
        out = propose_decomposition(llm, "fazer X", ["passo 1", "passo 2"], {})
        return out, llm

    def test_array_valido_devolve_lista(self):
        out, llm = self._run('[{"title": "sub"}]')
        self.assertEqual(out, [{"title": "sub"}])
        self.assertEqual(llm.calls, 1)

    def test_lixo_degrada_para_vazio_nunca_estrutura_falsa(self):
        out, _ = self._run('desculpa, não consigo estruturar isto')
        self.assertEqual(out, [])

    def test_array_vazio_e_resultado_normal(self):
        out, _ = self._run('[]')
        self.assertEqual(out, [])

    def test_objecto_solto_nao_vira_decomposicao(self):
        out, _ = self._run('{"title": "isto não é uma lista"}')
        self.assertEqual(out, [])


if __name__ == "__main__":
    unittest.main()

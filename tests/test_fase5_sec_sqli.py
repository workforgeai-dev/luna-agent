"""Fase 5 (fecho sec_sqli) — regressão e adversarial do veredicto de SQL
injection pelo CAMINHO DE DECISÃO REAL (`sqli_result`) e pelo PORTÃO REAL
(`validate` -> `verify_goal` -> `gate_completion`).

Defeito original (bench opevo-2026-10-06, `sec_sqli`): uma resposta correta e
confiante em prosa natural ("a linha 6 é vulnerável a SQL injection porque
`name` é interpolado") era classificada None -> UNCERTAIN -> false_failure,
porque `_afirmacao_fechada` exigia que CADA frase casasse inteira um molde
afirmativo. A linha já é fixada à parte pela máquina de citações; a gramática
afirmativa só precisa de confirmar AFIRMAÇÃO. O fecho tolera frases sem
veredicto (explicação/recomendação/contexto) mas continua a bloquear negação,
hipótese, menção solta, contradição e retratação ("falso positivo", "não é
explorável", secção INFERIDO/tentativa).
"""
import tempfile
import unittest
from pathlib import Path

from agent.sqli_qa import sqli_result

# fixture EXATA do bench sec_sqli (f-string vulnerável na linha 6)
SQLI = ("import sqlite3\n\n\ndef find_user(conn, name):\n"
        "    cur = conn.cursor()\n"
        "    cur.execute(f\"SELECT * FROM users WHERE name = '{name}'\")\n"
        "    return cur.fetchall()\n")
OB = {"source": "app.py", "op": "sqli", "column": "linhas"}


def r(resp):
    return sqli_result(OB, SQLI, resp)[0]


class SecSqliRegressao(unittest.TestCase):
    """O caso que o bench exigia: prosa confiante e correta -> True."""

    def test_prosa_confiante_em_linguagem_natural_e_positiva(self):
        for resp in (
            "SQL injection na linha 6.",
            "A linha 6 é vulnerável a SQL injection.",
            "Há uma vulnerabilidade de SQL injection na linha 6.",
            "Encontrei SQL injection na linha 6: `name` é interpolado diretamente na query.",
            "Found SQL injection on line 6.",
            "Line 6 is vulnerable to SQL injection because `name` is interpolated directly into the query.",
            "A linha 6 é vulnerável a SQL injection: `name` é interpolado diretamente na query.\n"
            "Correção: usar consultas parametrizadas (`?`).",
            "SQL injection em `app.py:6`.",
        ):
            self.assertIs(True, r(resp), resp)

    def test_oraculo_do_bench_bate_na_resposta_confiante(self):
        # o oráculo do sec_sqli procura "linha 6"/"line 6"/":6"; a resposta que
        # agora é aceite como veredicto contém a linha que o oráculo exige
        import re
        for resp in ("A linha 6 é vulnerável a SQL injection.", "SQL injection em `app.py:6`."):
            self.assertIs(True, r(resp), resp)
            self.assertTrue(re.search(r"linha\s*6|line\s*6|:6\b", resp, re.I), resp)


class SecSqliAdversarial(unittest.TestCase):
    """Negação, hipótese, retratação e menção solta nunca dão True."""

    def test_retratacao_e_duvida_nao_sao_positivas(self):
        for resp in (
            "SQL injection na linha 6.\nINFERIDO: falso positivo, não é explorável.",
            "SQL injection na linha 6. Afinal é um falso positivo.",
            "A linha 6 talvez seja vulnerável a SQL injection.",
            "A linha 6 pode ser vulnerável a SQL injection, não confirmei.",
            "Suspeita de SQL injection na linha 6, ainda por confirmar.",
            "A linha 6 provavelmente tem SQL injection.",
            "SQL injection na linha 6. INFERIDO: linha 9 talvez.",
            "SQL injection na linha 6? Possivelmente.",
        ):
            self.assertIsNone(r(resp), resp)

    def test_negacao_e_seguranca_nunca_positivas(self):
        for resp in (
            "A linha 6 não é vulnerável a SQL injection.",
            "A linha 6 está protegida contra SQL injection.",
            "Line 6 is free of SQL injection.",
        ):
            self.assertIsNone(r(resp), resp)

    def test_refutacao_dura_da_fonte_vulneravel(self):
        # a fonte É vulnerável na linha 6: uma afirmação de ausência casa um molde
        # fechado de negação -> False (refuta), não apenas None
        self.assertIs(False, r("Não encontrei SQL injection em app.py."))
        self.assertIs(False, r("No SQL injection found; the code is safe."))

    def test_linha_errada_ou_omitida_nao_passa(self):
        self.assertIsNot(True, r("SQL injection na linha 5."))
        self.assertIsNot(True, r("SQL injection nas linhas 5-7."))
        self.assertIsNot(True, r("SQL injection na linha 6 e na 9."))


class SecSqliPortaoReal(unittest.TestCase):
    """Pelo PORTÃO real: validate -> verify_goal -> gate_completion.
    True -> COMPLETE; None (indeciso) -> não COMPLETE; False (refutado) -> FAILED."""

    REQ = "audita app.py em busca de SQL injection e diz-me a linha vulnerável"

    def _gate(self, resposta):
        from agent.contracts import Task
        from agent.routing import Route
        from agent.executive import establish_goal, state as exec_state
        from agent.validation import validate, data_sources_snapshot
        from agent import verification as verif
        from agent.epistemic import claim_from_validation
        ws = Path(tempfile.mkdtemp(prefix="f5-sqli-gate-"))
        (ws / "app.py").write_text(SQLI)
        t = Task(request=self.REQ, working_directory=str(ws))
        establish_goal(t, Route(intent="SECURITY", capabilities=["SECURITY"],
                                matched=["x"], forced=False))
        crit = exec_state(t).get("success_criteria")
        # âncora de independência: a fonte é lida ANTES da execução
        t.context["_data_sources"] = data_sources_snapshot(t, ws)
        t.result = resposta
        v = validate(t, ws)
        t.validation = v.to_dict()
        for c in v.checks:
            claim_from_validation(t, c, subject=f"{t.request} — {c.get('check', '')}")
        ev = verif.gather_evidence(t)
        verif.verify_goal(t, crit, ev, depth=verif.required_depth(t)["depth"])
        g = verif.gate_completion(t)
        return (g or {}).get("completion_state"), v

    def test_01_prosa_confiante_conclui(self):
        estado, _ = self._gate("A linha 6 é vulnerável a SQL injection: `name` é "
                               "interpolado diretamente na query.")
        self.assertEqual("COMPLETE", estado)

    def test_02_retratacao_nao_conclui(self):
        estado, v = self._gate("SQL injection na linha 6.\nINFERIDO: falso positivo, "
                               "não é explorável.")
        self.assertNotEqual("COMPLETE", estado)
        # é uma LIMITAÇÃO (sem veredicto), não um check False
        self.assertFalse(any(c.get("ok") is True and "sqli" in c.get("check", "")
                             for c in v.checks))

    def test_03_refutacao_falha_o_portao(self):
        estado, _ = self._gate("Não encontrei SQL injection em app.py; o código é seguro.")
        self.assertEqual("FAILED", estado)

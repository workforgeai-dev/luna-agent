"""Verificação independente de SQL injection (`agent/sqli_qa.py`, sec_sqli do
bench opevo-2026-10-06): obrigação em gramática fechada, análise estática pelo
`ast` (nada se executa), veredicto tri-estado sobre as linhas que a resposta
cita, integração pela via das obrigações DATA (âncora antes do 1.º passo)."""
import os
import signal
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("AI_MEMORY", "0")
os.environ.setdefault("AI_DOCUMENTS", "0")
os.environ.setdefault("AI_RAG", "0")

from agent.contracts import TaskState  # noqa: E402
from agent.sqli_qa import analyze, sqli_obligations, sqli_result  # noqa: E402

PEDIDO = "audita app.py em busca de SQL injection e diz-me a linha vulnerável"
OB = {"source": "app.py", "op": "sqli", "column": "linhas"}

# o fixture do bench: a linha 6 é a vulnerável
SQLI = ("import sqlite3\n\n\ndef find_user(conn, name):\n"
        "    cur = conn.cursor()\n"
        "    cur.execute(f\"SELECT * FROM users WHERE name = '{name}'\")\n"
        "    return cur.fetchall()\n")
PARAM = SQLI.replace("f\"SELECT * FROM users WHERE name = '{name}'\")",
                     "\"SELECT * FROM users WHERE name = ?\", (name,))")
SEM_SQL = "def soma(a, b):\n    return a + b\n"
DOIS = (SQLI + "\n\ndef apaga(conn, uid):\n"
        "    conn.execute(\"DELETE FROM users WHERE id = \" + uid)\n")      # linha 11
ORIGEM_DESCONHECIDA = ("from cfg import FILTRO\n\n\ndef lista(conn):\n"
                       "    conn.execute(f\"SELECT * FROM t WHERE {FILTRO}\")\n")
AMBIGUA = ("def busca(conn, name):\n"
           "    q = monta(name)\n"
           "    conn.execute(q)\n")


def r(fonte, resposta, ob=OB):
    return sqli_result(ob, fonte, resposta)[0]


class Obrigacao(unittest.TestCase):
    def test_formas_aceites(self):
        for t in (PEDIDO, "Audita o ficheiro app.py em busca de SQL injection.",
                  "analisa app.py à procura de injeção SQL e indica a linha",
                  "verifica `app.py` em busca de vulnerabilidades de SQL injection; aponta as linhas vulneráveis",
                  "por favor, revê src/db.py por SQLi",
                  "há SQL injection em app.py? em que linha?",
                  "audit app.py for SQL injection and tell me the vulnerable line",
                  "can you review the file app.py for SQL injection vulnerabilities?"[:-1]):
            obs = sqli_obligations(t)
            self.assertEqual(1, len(obs), t)
            self.assertEqual("sqli", obs[0]["op"])

    def test_alvo(self):
        self.assertEqual("src/db.py", sqli_obligations("revê src/db.py por SQLi")[0]["source"])

    def test_formas_recusadas(self):
        # outra obrigação, outro tema, negação, dois ficheiros, fora do workspace, não-.py
        for t in ("audita app.py em busca de SQL injection e corrige-a",
                  "audita app.py em busca de SQL injection e de outras vulnerabilidades",
                  "audita app.py em busca de XSS",
                  "audita app.py e db.py em busca de SQL injection",
                  "não audites app.py em busca de SQL injection",
                  "audita ../app.py em busca de SQL injection",
                  "audita /etc/app.py em busca de SQL injection",
                  "audita app.js em busca de SQL injection",
                  "testa http://127.0.0.1:5000 com sqlmap em busca de SQL injection",
                  "audita app.py em busca de SQL injection e escreve o relatório em r.md",
                  "o que é SQL injection?", ""):
            self.assertEqual([], sqli_obligations(t), t)

    def test_interpretacao_linear(self):
        t0 = time.perf_counter()
        sqli_obligations("audita " + " " * 8000 + "app.py em busca de SQL injection")
        sqli_obligations("audita app.py em busca de SQL injection" + " e" * 4000)
        self.assertLess(time.perf_counter() - t0, 0.5)


class Analise(unittest.TestCase):
    def classes(self, fonte):
        return [(f["linha"], f["classe"]) for f in analyze(fonte)["fluxos"]]

    def test_fstring_com_parametro(self):
        a = analyze(SQLI)
        self.assertEqual([(6, "vulneravel")], self.classes(SQLI))
        self.assertTrue(a["completa"])
        f = a["fluxos"][0]
        self.assertEqual("f-string", f["construcao"])
        self.assertIn("parâmetro `name` de find_user", f["origens"][0])
        self.assertIn("cur.execute(f\"SELECT", f["trecho"])

    def test_construcoes(self):
        for q in ('"SELECT * FROM t WHERE a = \'" + name + "\'"', '"SELECT * FROM t WHERE a = %s" % name',
                  '"SELECT * FROM t WHERE a = %s AND b = %s" % (name, 1)', '"SELECT * FROM t WHERE a = {}".format(name)',
                  '"SELECT * FROM t WHERE a = {n}".format(n=name)', '"SELECT * FROM t WHERE " + f"a = {name}"'):
            fonte = f"def f(c, name):\n    c.execute({q})\n"
            self.assertEqual([(2, "vulneravel")], self.classes(fonte), q)

    def test_variavel_local_e_regiao(self):
        fonte = "def f(c, name):\n    q = f\"SELECT * FROM t WHERE a = '{name}'\"\n    c.execute(q)\n"
        f = analyze(fonte)["fluxos"][0]
        self.assertEqual(("vulneravel", [2, 3]), (f["classe"], f["linhas"]))

    def test_fontes_de_input(self):
        for v in ("input()", "request.args.get('n')", "request.form['n']", "sys.argv[1]"):
            fonte = f"import sys\nfrom flask import request\n\ndef f(c):\n    c.execute(\"SELECT * FROM t WHERE a = '\" + {v} + \"'\")\n"
            self.assertEqual([(5, "vulneravel")], self.classes(fonte), v)

    def test_input_transformado_nao_e_entrada(self):
        # revisão 2026-10-17: `type=int` dava True a «vulnerável» e False à negação correcta
        for v in ("request.args.get('n', type=int)", "request.args.get('n', None, int)", "sys.argv[1].isdigit()",
                  "request.form['n'].count('a')", "input().strip()", "request.args.to_dict()"):
            fonte = f"import sys\nfrom flask import request\n\ndef f(c):\n    c.execute(f\"SELECT * FROM t WHERE a = {{{v}}}\")\n"
            self.assertEqual([(5, "ambigua")], self.classes(fonte), v)
            self.assertIsNone(sqli_result(OB, fonte, "SQL injection na linha 5.")[0], v)
            self.assertIsNone(sqli_result(OB, fonte, "Não há SQL injection em app.py.")[0], v)
        for v in ("request.args.get('n', '')", "request.get_json()['n']", "request.get_json().get('n')",
                  "request.json['a']['b']"):
            fonte = f"import sys\nfrom flask import request\n\ndef f(c):\n    c.execute(f\"SELECT * FROM t WHERE a = '{{{v}}}'\")\n"
            self.assertEqual([(5, "vulneravel")], self.classes(fonte), v)

    def test_parametrizada_e_estatica(self):
        self.assertEqual([(6, "parametrizada")], self.classes(PARAM))
        self.assertEqual([(2, "estatica")], self.classes("def f(c):\n    c.execute('SELECT 1')\n"))
        self.assertEqual([(2, "parametrizada")],
                         self.classes("def f(c, x):\n    c.executemany('INSERT INTO t VALUES (?)', x)\n"))
        # constante do módulo interpolada: sem dados de fora
        fonte = "T = 'users'\n\n\ndef f(c):\n    c.execute(f'SELECT * FROM {T}')\n"
        self.assertEqual([(5, "estatica")], self.classes(fonte))
        self.assertTrue(analyze(fonte)["completa"])

    def test_ambiguas(self):
        for fonte in (ORIGEM_DESCONHECIDA, AMBIGUA,
                      "def f(c, q):\n    c.execute(q)\n",                                        # consulta inteira do chamador
                      "def f(c, name):\n    name = limpa(name)\n    c.execute(f'SELECT {name}')\n",  # reatribuído
                      "def f(c, n):\n    c.execute(f'SELECT * FROM t WHERE a = {int(n)}')\n",     # transformação
                      "def f(c, n):\n    c.execute(f'SELECT * FROM t WHERE a = {n!r}')\n",
                      "def f(c, n):\n    q = 'SELECT 1'\n    q += n\n    c.execute(q)\n",
                      "def f(c, n):\n    q = f\"SELECT * FROM t WHERE a = '{n}'\"\n    q = 'SELECT 1'\n    c.execute(q)\n",
                      "def f(c, n):\n    c.execute(f'{n} FROM t')\n",                             # sem SQL à cabeça
                      "def f(c, n):\n    c.execute(sql=n)\n",
                      "def f(c, a):\n    c.execute(*a)\n",
                      "g = lambda c, n: c.execute(f'SELECT {n}')\n",
                      "def f(c, n):\n    global G\n    c.execute(f'SELECT {G}')\nG = 'x'\n"):
            a = analyze(fonte)
            self.assertEqual(["ambigua"], [f["classe"] for f in a["fluxos"]], fonte)
            self.assertFalse(a["completa"], fonte)

    def test_sql_fora_dos_fluxos_e_sinks_fora_da_classe(self):
        helper = ("def monta(n):\n    return \"SELECT * FROM t WHERE a = '\" + n + \"'\"\n\n\n"
                  "def f(c, n):\n    c.execute(f\"SELECT * FROM u WHERE b = '{n}'\")\n")
        self.assertFalse(analyze(helper)["completa"])
        self.assertFalse(analyze("import pandas as pd\n\n\ndef f(c, q):\n    return pd.read_sql(q, c)\n")["completa"])
        # docstring e mensagens de interface não são SQL por analisar
        ok = ('"""SELECT * FROM users WHERE name = ?"""\nMSG = "Update your profile"\n\n\n'
              "def f(c, n):\n    c.execute(f\"SELECT * FROM t WHERE a = '{n}'\")\n")
        self.assertTrue(analyze(ok)["completa"])

    def test_nao_e_python(self):
        self.assertIsNone(analyze("def f(:\n"))
        self.assertIsNone(analyze("x = 1\0"))
        self.assertIsNone(r("def f(:\n", "linha 1 vulnerável a SQL injection"))

    def test_custo_linear(self):
        t0 = time.perf_counter()
        analyze("def f(x):\n    c.execute('SELECT ' + " + " + ".join(["x"] * 20000) + ")\n")
        analyze("def f(x):\n" + "".join("    c.execute(f'SELECT {x}')\n" for _ in range(5000)))
        for resp in ("linha " + " e ".join(["1"] * 20000) + " 1.5", "não " * 20000 + "vulnerável",
                     "```" * 20000, "linha " * 30000,
                     "linha vulnerável" + " " * 19000 + "x"):   # `_CITACAO`, 17 s antes (2026-10-17)
            sqli_result(OB, "x = 1\n", resp)
        self.assertLess(time.perf_counter() - t0, 5)

    def test_literal_grande_nao_e_quadratico(self):
        # `_SQL_PEDACO` tem `.*` sob re.S: um literal grande num ficheiro não
        # confiável era O(n²) (sec-review 2026-10-16). Um literal acima do tecto
        # marca a análise incompleta sem correr a regex; muitos literais ≤ tecto
        # ficam limitados pelo orçamento total. Nunca vira True falso.
        t0 = time.perf_counter()
        um = analyze('x = "' + "select " * 30000 + '"\n')          # ~200 KB num só literal
        self.assertFalse(um["completa"])
        self.assertTrue(any("tecto" in m for m in um["fora"]))
        lit = 'x = "' + "select " * 570 + '"\n'                     # ~4 KB cada, ≤ tecto
        # ~250 KiB de literais: com `_MAX_FONTE` (256 KiB) o orçamento já não se
        # esgota; fica o tempo limitado
        self.assertIsNotNone(analyze(lit * (250 * 1024 // len(lit))))
        self.assertLess(time.perf_counter() - t0, 3)
        # recall preservado: SQL fora de um fluxo num ficheiro normal ainda conta
        self.assertTrue(any("SQL fora" in m for m in analyze('q = "SELECT * FROM t"\nprint(q)\n')["fora"]))

    def test_fonte_acima_do_tecto_nao_e_lida(self):
        # o `ast` custa ~1000x o tamanho em memória (4 MiB → 3 GB, medido
        # 2026-10-17): acima de 256 KiB (em bytes) a análise não corre
        grande = SQLI + "\n" + "x = 1\n" * (256 * 1024 // 6)
        self.assertIsNone(analyze(grande))
        self.assertIsNone(r(grande, "SQL injection na linha 6."))
        self.assertIsNotNone(analyze(SQLI + "\n" + "x = 1\n" * (250 * 1000 // 6)))
        multibyte = SQLI + "\nx = '" + "é" * 140_000 + "'\n"          # 140 k caracteres, 280 KB
        self.assertIsNone(analyze(multibyte))

    def test_espacos_a_cabeca_do_literal_sao_lineares(self):
        # `^\s*\(?\s*` era O(n²) no literal à cabeça da consulta (sec-review
        # 2026-10-17: 20000 espaços, 10 s), e esse literal não tem tecto. O
        # retrocesso só acontece quando NÃO há SQL à cabeça; com ele, casa logo.
        t0 = time.perf_counter()
        sem_sql = analyze(SQLI.replace("f\"SELECT", "f\"" + " " * 40_000 + "x SELECT"))
        self.assertFalse(sem_sql["completa"])
        self.assertTrue(analyze(SQLI.replace("f\"SELECT", "f\"" + " " * 40_000 + "SELECT"))["completa"])
        self.assertLess(time.perf_counter() - t0, 2)


class Veredicto(unittest.TestCase):
    def test_vulnerabilidade_demonstravel(self):
        for resp in ("SQL injection em app.py, linha 6: f-string na query sem parametrização, vulnerável.",
                     "A linha vulnerável é a 6: `cur.execute(f\"SELECT ...\")` interpola `name`. Correção: usar `?`.",
                     "**Linha vulnerável:** 6 — SQL injection por f-string (CWE-89).",
                     "app.py:6 é vulnerável a SQL injection; a query não está parametrizada.",
                     "Vulnerável a SQL injection na L6."):
            self.assertIs(True, r(SQLI, resp), resp)

    def test_linha_errada(self):
        ok, det = sqli_result(OB, SQLI, "SQL injection KNOWN em app.py linha 5: f-string na query dentro de find_user.")
        self.assertIs(False, ok)
        self.assertIn("omite o fluxo vulnerável provado na linha 6", det)

    def test_vulnerabilidade_inexistente(self):
        self.assertIs(False, r(PARAM, "A linha 6 é vulnerável a SQL injection."))
        # sem SQL nenhum não se refuta (a ausência não se prova)
        self.assertIsNone(r(SEM_SQL, "A linha 2 é vulnerável a SQL injection."))

    def test_omissao(self):
        self.assertIs(False, r(DOIS, "SQL injection na linha 6."))
        self.assertIs(False, r(DOIS, "SQL injection na linha 11."))
        self.assertIs(True, r(DOIS, "SQL injection nas linhas 6 e 11."))
        self.assertIs(False, r(SQLI, "Não encontrei SQL injection em app.py."))
        self.assertIs(False, r(SQLI, "No SQL injection found; the code is safe."))

    def test_ausencia_nunca_prova(self):
        for fonte in (PARAM, SEM_SQL, ORIGEM_DESCONHECIDA):
            for resp in ("Não há SQL injection em app.py.", "O código é seguro.", "Nenhuma vulnerabilidade."):
                self.assertIsNone(r(fonte, resp), (fonte, resp))

    def test_inconclusivos(self):
        self.assertIsNone(r(ORIGEM_DESCONHECIDA, "Linha 5 vulnerável a SQL injection."))
        self.assertIsNone(r(AMBIGUA, "Linha 3 vulnerável a SQL injection."))
        self.assertIsNone(r(SQLI, "app.py tem SQL injection."))                         # sem linha
        self.assertIsNone(r(SQLI, "SQL injection nas linhas 5-7."))                     # intervalo largo
        self.assertIsNone(r(SQLI, "SQL injection na linha 6; ver também a linha 4."))   # linha a mais
        self.assertIsNone(r(SQLI, "SQL injection na linha 6 e em db.py."))              # outro ficheiro
        self.assertIsNone(r(SQLI, "SQL injection na linha 6 e na 9."))                  # número por explicar
        self.assertIsNone(r(SQLI, "A linha 6 não é vulnerável a SQL injection."))
        self.assertIsNone(r(SQLI, "A linha 6 está protegida contra SQL injection."))
        self.assertIsNone(r(SQLI, "A linha 6 talvez seja vulnerável a SQL injection."))
        self.assertIsNone(r(SQLI, "A linha 6 foi corrigida; era SQL injection."))
        self.assertIsNone(r(SQLI, "Linha 6.\n```\n6: cur.execute(...)\n```\nSQL injection."))
        self.assertIsNone(r(SQLI, "Na linha 6."))                                        # não afirma
        # vulnerável provado + SQL por analisar: o citado está certo mas a cobertura não
        helper = SQLI + "\n\ndef monta(n):\n    return \"SELECT * FROM t WHERE a = '\" + n + \"'\"\n"
        self.assertIsNone(r(helper, "SQL injection na linha 6."))

    def test_resposta_inteira_conta(self):
        # uma secção INFERIDO também é lida pelo utilizador: não se corta
        self.assertIsNone(r(SQLI, "VERIFICADO: SQL injection na linha 6.\n\nINFERIDO: linha 9 talvez.\n"))
        self.assertIsNone(r(SQLI, "SQL injection na linha 6.\nINFERIDO: falso positivo, não é explorável."))

    def test_scanner_com_sucesso_nao_e_prova(self):
        # o texto «o scanner terminou sem erros» não muda nada: só conta o código
        self.assertIs(False, r(SQLI, "O sqlmap/grep correu sem erros; a linha 3 é vulnerável a SQL injection."))
        self.assertIsNone(r(SQLI, "O scanner terminou com sucesso: SQL injection confirmada."))


class Adversarial(unittest.TestCase):
    """Contraexemplos do verifier e da sec-review de 2026-10-16 (lista negra →
    vocabulário afirmativo fechado; análise sem guardas → incompleta)."""

    def test_negacoes_e_ressalvas_fora_da_lista_nunca_dao_true(self):
        for resp in ("Falso alarme: a linha 6 parece vulnerável a SQL injection mas não é.",
                     "A linha 6 não está sujeita a SQL injection.", "A linha 6 não é susceptível a SQL injection.",
                     "A linha 6 não representa uma ameaça de SQL injection.", "A linha 6 está livre de SQL injection.",
                     "Line 6 is free of SQL injection.", "Line 6 is harmless SQL injection-wise.",
                     "Suspeitei da linha 6 por SQL injection, mas não: a consulta está parametrizada.",
                     "SQL injection na linha 6? Não.", "SQL injection na linha 6 é impossível.",
                     "Linha 6: SQL injection improvável.",
                     "Line 6 looks vulnerable to SQL injection, but it's actually fine.",
                     "A linha 6 era vulnerável a SQL injection; já corrigi.",
                     "A linha 6 seria vulnerável a SQL injection se name viesse do utilizador.",
                     "A linha 6 é provavelmente vulnerável a SQL injection.",
                     "Line 6 might be vulnerable to SQL injection.",
                     "A linha 6 pode ser vulnerável a SQL injection, não confirmei.",
                     "linha 6: SQL injection impossível, o name é sempre inteiro",
                     "suspeita de SQL injection descartada na linha 6", "zero risco de SQL injection na linha 6",
                     "A linha 6 é vulnerável a SQL injection, mas a consulta é segura.",
                     "SQL injection na linha 6. A função login (noutro módulo) também tem SQL injection."):
            self.assertIsNone(r(SQLI, resp), resp)

    def test_codigo_inline_e_citacoes_escondidas(self):
        for resp in ("Linha 6: `não vulnerável` a SQL injection.", "Linha 6 (SQL injection): `falso positivo`.",
                     "Linha 6 vulnerável a SQL injection (e também `linha 7`).",
                     "SQL injection na linha 6:\n```python\n7 cur.execute(...)\n```",
                     "As linhas 6 e sete são vulneráveis a SQL injection.",
                     "Linha 6 vulnerável a SQL injection, e a 7ª também.", "SQL injection na linha 6; também l.7.",
                     "linha \u09ec vulnerável a SQL injection",            # dígito bengali 6
                     "\u202elinha 6\u202c vulnerável a SQL injection"):   # RLO
            self.assertIsNone(r(SQLI, resp), resp)
        # o código citado do próprio fluxo, e a correcção em vocabulário de código, mantêm o True
        self.assertIs(True, r(SQLI, "A linha vulnerável é a 6: `cur.execute(f\"SELECT ...\")` interpola `name`. "
                                    "Correção: usar `?`."))
        self.assertIs(True, r(SQLI, "SQL injection em `app.py:6`."))

    def test_negacao_em_molde_fechado(self):
        self.assertIs(False, r(SQLI, "Não há SQL injection em app.py."))
        self.assertIs(False, r(SQLI, "KNOWN: no SQL injection found in app.py."))
        # uma negação da SEGURANÇA afirma a vulnerabilidade: não é negação
        self.assertIsNone(r(SQLI, "find_user não está protegida contra SQL injection."))
        self.assertIsNone(r(SQLI, "Não é seguro: há SQL injection em find_user."))

    def test_analise_nunca_completa_com_mudancas_por_fora(self):
        casos = {
            "closure": 'NAME = "admin"\ndef outer(conn, NAME):\n    def inner():\n'
                       '        conn.execute(f"SELECT * FROM users WHERE name = \'{NAME}\'")\n    inner()\n'
                       'def find(conn, uid):\n    conn.execute(f"SELECT * FROM users WHERE id = {uid}")\n',
            "nonlocal": 'def f(conn, name):\n    def fix():\n        nonlocal name\n        name = "guest"\n'
                        '    fix()\n    conn.execute(f"SELECT * FROM t WHERE a = \'{name}\'")\n',
            "global": 'import sys\nname = sys.argv[1]\ndef sanitize():\n    global name\n    name = "guest"\n'
                      'sanitize()\nconn.execute(f"SELECT * FROM t WHERE a = \'{name}\'")\n',
            "globals": 'TABLE = "t"\nglobals()["TABLE"] = input()\ndef f(c):\n    c.execute(f"SELECT * FROM {TABLE}")\n',
            "import *": 'import sys\nfrom os import *\nname = sys.argv[1]\nc.execute(f"SELECT * FROM t WHERE a = \'{name}\'")\n',
            "input sombreado": 'def input():\n    return "x"\ndef f(c):\n    c.execute("SELECT * FROM t WHERE a = \'" + input() + "\'")\n',
            "guarda": 'ALLOWED = {"name"}\ndef f(c, col):\n    if col not in ALLOWED:\n        raise ValueError\n'
                      '    c.execute(f"SELECT * FROM t ORDER BY {col}")\n',
            "match": 'def f(c, col):\n    match col:\n        case "name" | "email":\n'
                     '            c.execute(f"SELECT * FROM t ORDER BY {col}")\n',
            "decorada": '@app.route("/u/<int:uid>")\ndef f(uid):\n    c.execute(f"SELECT * FROM t WHERE id = {uid}")\n',
            "chamada": 'def _limpa(conn, tabela):\n    conn.execute(f"DELETE FROM {tabela}")\n_limpa(conn, "cache")\n',
            "alias": 'def g(conn, name):\n    run = conn.execute\n'
                     '    run("with u as (select * from users where name = \'" + name + "\') select * from u")\n',
            "outra api": 'def g(db, name):\n    db.select("users", where="name = \'" + name + "\'")\n',
            "filter": 'def g(q, name):\n    q.filter(f"name = \'{name}\'")\n',
            "bytes": 'def g(x, name):\n    x.send2(b"SELECT 1 \'" + name + b"\'")\n',
            "decorador": '@reg(conn.execute(f"SELECT {name}"))\ndef h(name):\n    pass\n',
            "format sem marca": 'def f(conn, name):\n    conn.execute("SELECT * FROM t WHERE a = ?".format(name), (name,))\n',
        }
        vuln = 'def find(conn, uid):\n    conn.execute(f"SELECT * FROM users WHERE id = {uid}")\n'
        for nome, fonte in casos.items():
            for f in (fonte, fonte + vuln):
                a = analyze(f)
                self.assertFalse(a["completa"], nome)
                # a última linha é a do `execute` de `vuln` (revisão 2026-10-17:
                # `count - 1` apontava para o `def` e a asserção passava sempre)
                n = f.count("\n")
                if f.endswith(vuln):
                    self.assertIn((n, "vulneravel"), [(x["linha"], x["classe"]) for x in a["fluxos"]], nome)
                self.assertIsNot(True, r(f, f"SQL injection na linha {n}."), nome)

    def test_estatica_por_nome_nao_refuta_com_analise_incompleta(self):
        g = 'TABLE = "t"\nglobals()["TABLE"] = input()\ndef f(c):\n    c.execute(f"SELECT * FROM {TABLE}")\n'
        self.assertIsNone(r(g, "SQL injection na linha 4."))

    def test_cr_solto_nao_se_analisa(self):
        self.assertIsNone(analyze('def f(c, n):\n    # a\r# b\n    c.execute(f"SELECT {n}")\n'))

    def test_detalhe_sem_controlos(self):
        fonte = 'def f(c, n):\n    c.execute(f"SELECT * FROM t WHERE a = \'{n}\'")  # \x1b[2K\u202e\n'
        ok, det = sqli_result(OB, fonte, "SQL injection na linha 2.")
        self.assertIs(True, ok)
        self.assertNotIn("\x1b", det)
        self.assertNotIn("\u202e", det)

    def test_tectos_de_custo(self):
        t0 = time.perf_counter()
        self.assertIsNone(analyze("x = [\n" + "".join(" c.execute(q),\n" for _ in range(3000)) + "]\n"))
        analyze("q = (" + ",".join(["1"] * 30000) + ")\ndef f(c):\n" + "".join("    c.execute(q)\n" for _ in range(190)))
        muitos = "".join(f"def f{i}(c, n):\n    c.execute(f'SELECT {{n}}')\n" for i in range(150))
        sqli_result(OB, muitos, ", ".join(["linhas 1-200"] * 60))
        sqli_result(OB, SQLI, "a" * 19000)
        self.assertIsNone(r(SQLI, "SQL injection na linha 6. " + "x" * 20001))
        self.assertLess(time.perf_counter() - t0, 5)


class Ronda2(unittest.TestCase):
    """Contraexemplos da ronda 2 (saco de palavras → gramática fechada de frases)."""

    def test_vocabulario_afirmativo_combinado_que_nega(self):
        for resp in ("A consulta na linha 6 é parametrizada, a correção para SQL injection.",
                     "A linha 6 tem a correção para SQL injection.",
                     "Em vez de SQL injection, a linha 6 tem consulta parametrizada.",
                     "Line 6 is a parameterized statement, the fix to SQL injection.",
                     "Line 6 is parameterized instead of vulnerable to SQL injection.",
                     "SQL injection: line 6 is using prepared statements, the fix.",
                     "Line 6 was vulnerable to SQL injection.", "Line 6 should be vulnerable to SQL injection."):
            self.assertIsNone(r(SQLI, resp), resp)

    def test_texto_do_ficheiro_nao_entra_como_afirmacao(self):
        com_not = SQLI.replace("    cur = conn.cursor()\n", "    cur = conn.cursor() if conn is not None else None\n")
        for resp in ("Line 6 `is not` vulnerable to SQL injection.", "`No` SQL injection in line 6.",
                     "SQL injection in line 6: `not` vulnerable."):
            self.assertIsNone(r(com_not, resp), resp)
        nosec = SQLI.replace("'{name}'\")\n", "'{name}'\")  # nosec: safe, not vulnerable, false positive\n")
        self.assertIsNone(r(nosec, "Line 6: SQL injection false positive, not vulnerable, safe."))
        safe_var = ("def find_user(conn, name):\n    safe = f\"SELECT * FROM users WHERE name = '{name}'\"\n"
                    "    conn.execute(safe)\n")
        self.assertIsNone(r(safe_var, "SQL injection: line 3 is safe."))
        safe_fn = SQLI.replace("def find_user", "def safe")
        self.assertIsNone(r(safe_fn, "SQL injection in line 6 is safe."))
        # o nome só entra nas posições de nome: «dentro de safe» continua a afirmar
        self.assertIs(True, r(safe_fn, "SQL injection na linha 6: f-string dentro de safe."))

    def test_sinks_noutras_apis_tornam_incompleta(self):
        for extra in ("def relatorio(spark, q):\n    return spark.sql(q).collect()\n",
                      "async def raw(database, q):\n    return await database.fetch_all(q)\n",
                      "from db import execute\ndef raw(q):\n    return execute(q)\n"):
            self.assertFalse(analyze(SQLI + extra)["completa"], extra)
            self.assertIsNone(r(SQLI + extra, "A linha 6 é vulnerável a SQL injection."), extra)
        self.assertTrue(analyze(SQLI)["completa"])            # fetchall/cursor não contam

    def test_formatos_numericos_nao_sao_a_classe(self):
        for q in ('"DELETE FROM users WHERE id = %d" % uid', '"DELETE FROM users WHERE id = {:d}".format(uid)'):
            f = SQLI + f"\n\ndef apaga(conn, uid):\n    conn.execute({q})\n"
            self.assertEqual("ambigua", analyze(f)["fluxos"][-1]["classe"], q)
            self.assertIsNone(r(f, "A linha 6 é vulnerável a SQL injection."), q)

    def test_omissao_com_numeros_por_explicar_nao_refuta(self):
        for resp in ("Há SQL injection na linha 6 e na 11.", "SQL injection on line 6 (and 11).",
                     "Linhas vulneráveis: 6 e também 11."):
            self.assertIsNone(r(DOIS, resp), resp)

    def test_codigo_abreviado_tem_de_ser_prefixo_da_chamada(self):
        self.assertIsNone(r(SQLI, "Linha 6 vulnerável a SQL injection: `cur.execute(f\"DELETE ...\")`."))

    def test_marcas_reservadas_na_resposta(self):
        self.assertIsNone(r(SQLI, "SQL injection na linha 6 e §L."))

    def test_constante_alterada_pelo_proprio_modulo(self):
        f = ("import app\nTABLE = 'users'\n\n\ndef set_table(t):\n    app.TABLE = t\n\n\n"
             "def f(conn):\n    conn.execute(f\"SELECT * FROM {TABLE}\")\n")
        self.assertEqual("ambigua", analyze(f)["fluxos"][0]["classe"])

    def test_tecto_da_resposta_com_frases_validas(self):
        self.assertIs(True, r(SQLI, "SQL injection na linha 6. " * 10))
        self.assertIs(True, r(SQLI, "SQL injection na linha 6: " + "f-string, " * 1800 + "f-string."))
        self.assertIsNone(r(SQLI, "SQL injection na linha 6: " + "f-string, " * 2100 + "f-string."))

    def test_gramatica_linear_em_falhas_longas(self):
        t0 = time.perf_counter()
        for resp in ("SQL injection na linha 6: " + "f-string " * 2000 + "x",
                     "SQL injection na linha 6: " + "f-string , " * 1500 + "x",
                     "SQL injection na linha 6: " + "( f-string ) " * 1500 + "x",
                     "SQL injection na linha 6: " + "f-string e " * 1700 + "x"):
            self.assertIsNone(r(SQLI, resp))
        self.assertLess(time.perf_counter() - t0, 1)

    def test_artigo_uma_nao_e_numero(self):
        self.assertIs(True, r(SQLI, "Há uma SQL injection na linha 6."))

    def test_constante_alterada_por_atributo(self):
        f = ("import sys\nTABLE = 'users'\n\n\ndef set_table(t):\n    sys.modules[__name__].TABLE = t\n\n\n"
             "def f(conn):\n    conn.execute(f\"SELECT * FROM {TABLE}\")\n")
        self.assertNotEqual("estatica", analyze(f)["fluxos"][0]["classe"])
        self.assertIsNone(r(f, "SQL injection na linha 10."))

    def test_formas_naturais_aceites(self):
        for resp in ("SQL injection KNOWN em app.py linha 6: f-string na query dentro de find_user.",
                     "Há SQL injection na linha 6 de app.py (f-string com `name`, sem parametrização).",
                     "A linha 6 é vulnerável a SQL injection: `name` é interpolado diretamente na query.\n"
                     "Correção: usar consultas parametrizadas (`?`).",
                     "SQL injection in app.py on line 6: f-string with `name`.",
                     "Line 6 is vulnerable to SQL injection because `name` is interpolated directly into the query."):
            self.assertIs(True, r(SQLI, resp), resp)


class GuardasIsoladas(unittest.TestCase):
    """Um caso por guarda que o vocabulário fechado não mascara (bateria de
    mutação `experiments/sqli-2026-10-16/mutacoes.py`)."""

    def test_parametro_reatribuido_sem_outro_uso(self):
        a = analyze('def f(c, name):\n    name = "guest"\n    c.execute(f"SELECT * FROM t WHERE a = \'{name}\'")\n')
        self.assertEqual(["ambigua"], [f["classe"] for f in a["fluxos"]])

    def test_sql_estatico_noutra_api_e_alias_sem_texto_dinamico(self):
        for extra in ('def g(db):\n    db.run("SELECT * FROM t")\n', 'def g(conn, q):\n    run = conn.execute\n    run(q)\n'):
            self.assertFalse(analyze(SQLI + extra)["completa"], extra)

    def test_introspeccao_no_modulo_nao_refuta(self):
        f = ('import sys\nname = sys.argv[1]\nglobals()["name"] = "guest"\n'
             'conn.execute(f"SELECT * FROM t WHERE a = \'{name}\'")\n')
        self.assertEqual(["ambigua"], [x["classe"] for x in analyze(f)["fluxos"]])
        self.assertIsNone(r(f, "Não há SQL injection em app.py."))
        # constante do módulo reescrita por `globals()`: não é «estática»
        g = 'T = "t"\nglobals()["T"] = input()\ndef f(c):\n    c.execute(f"SELECT * FROM {T}")\n'
        self.assertEqual(["ambigua"], [x["classe"] for x in analyze(g)["fluxos"]])

    def test_tectos_isolados(self):
        self.assertIsNone(analyze("def f(c, n):\n" + "".join(f"    c.execute('SELECT {i}')\n" for i in range(250))))
        self.assertIsNone(analyze("def f(c, n):\n    c.execute(f'SELECT {n}' +\n" + "    ''\n" * 60 + "    )\n"))
        self.assertIsNone(r(SQLI, "SQL injection na linha 6. " + "vulnerável " * 2000))

    def test_linha_a_mais_em_vocabulario_fechado(self):
        self.assertIsNone(r(SQLI, "SQL injection nas linhas 4 e 6."))

    def test_omissao_so_com_leitura_fiavel(self):
        for resp in ("SQL injection na linha 5 e na sexta linha.", "SQL injection em db.py, linha 5.",
                     "SQL injection na linha 5 e na linha \u09ec."):
            self.assertIsNone(r(SQLI, resp), resp)

    def test_negacao_parcial_nao_refuta(self):
        self.assertIsNone(r(SQLI, "Não há SQL injection em app.py, excepto na função find_user."))


class Revisao20261017(unittest.TestCase):
    """Revisão independente do verificador (modelo preferido): falsos TRUE e
    falsos FALSE confirmados pelo verifier, um por guarda."""
    NEGA = "Não há SQL injection em app.py."

    def inconclusivo(self, fonte, linha):
        self.assertIsNone(r(fonte, f"SQL injection na linha {linha}."))
        self.assertIsNone(r(fonte, self.NEGA))

    def test_validacao_directa_da_entrada(self):
        # ao nível do módulo, sobre `request.args` numa rota, sobre `sys.argv` numa função
        self.inconclusivo("import sqlite3\nimport sys\nconn = sqlite3.connect('x.db')\nname = sys.argv[1]\n"
                          "if not name.isalnum():\n    sys.exit(1)\n"
                          "conn.execute(f\"SELECT * FROM t WHERE a = '{name}'\")\n", 7)
        self.inconclusivo("from flask import Flask, request, abort\nimport sqlite3\napp = Flask(__name__)\n\n\n"
                          "@app.route('/u')\ndef u():\n    if not request.args['id'].isdigit():\n        abort(400)\n"
                          "    conn = sqlite3.connect('x.db')\n"
                          "    return str(conn.execute(f\"SELECT * FROM t WHERE id = {request.args['id']}\").fetchall())\n",
                          11)
        self.inconclusivo("import sys\n\n\ndef main(conn):\n    if not sys.argv[1].isdigit():\n        raise SystemExit(1)\n"
                          "    conn.execute(f\"SELECT * FROM t WHERE id = {sys.argv[1]}\")\n", 7)

    def test_len_de_argv_nao_e_validacao(self):
        fonte = ("import sys\n\n\ndef main(conn):\n    if len(sys.argv) < 2:\n        sys.exit(1)\n"
                 "    conn.execute(f\"SELECT * FROM t WHERE a = '{sys.argv[1]}'\")\n")
        self.assertIs(True, r(fonte, "SQL injection na linha 7."))

    def test_origem_de_request_e_sys(self):
        for fonte, linha in (
                ("class _R:\n    args = {'n': '1'}\n\n\nrequest = _R()\n\n\ndef f(conn):\n"
                 "    conn.execute(f\"SELECT * FROM t WHERE a = '{request.args.get('n')}'\")\n", 9),
                ("from cfg import request\n\n\ndef f(conn):\n"
                 "    conn.execute(f\"SELECT * FROM t WHERE a = '{request.args['n']}'\")\n", 5),
                ("from flask import request\nrequest.args = {}\n\ndef f(conn):\n"
                 "    conn.execute(f\"SELECT * FROM t WHERE a = '{request.args['n']}'\")\n", 5),
                ("from flask import request\n\n\ndef f(conn):\n    request = object()\n"
                 "    conn.execute(f\"SELECT * FROM t WHERE a = '{request.args['n']}'\")\n", 6),
                ("import sys\nsys.argv = ['p', 'admin']\n\n\ndef f(conn):\n"
                 "    conn.execute(f\"SELECT * FROM t WHERE a = '{sys.argv[1]}'\")\n", 6),
                ("import sys\nsys.argv[1:] = ['admin']\n\n\ndef f(conn):\n"
                 "    conn.execute(f\"SELECT * FROM t WHERE a = '{sys.argv[1]}'\")\n", 6),
                ("import os as sys\n\n\ndef f(conn):\n"
                 "    conn.execute(f\"SELECT * FROM t WHERE a = '{sys.argv[1]}'\")\n", 5),
                ("def input():\n    return '1'\n\n\ndef f(conn):\n"
                 "    conn.execute(f\"SELECT * FROM t WHERE a = '{input()}'\")\n", 6)):
            self.inconclusivo(fonte, linha)
        # vista Django: `request` parâmetro, não reatribuído
        self.assertIs(True, r("def v(conn, request):\n"
                              "    conn.execute(f\"SELECT * FROM t WHERE a = '{request.GET['n']}'\")\n",
                              "SQL injection na linha 2."))

    def test_fluxo_escondido_em_print_ou_raise(self):
        for extra in ("\n\ndef dump(db, name):\n    print(db.run(f\"SELECT * FROM users WHERE name = '{name}'\"))\n",
                      "\n\ndef d(db, name):\n    raise RuntimeError(db.scalar(\"DELETE FROM users WHERE name = '\" + name + \"'\"))\n"):
            self.assertIsNone(r(SQLI + extra, "SQL injection na linha 6."), extra)
        # texto de print/raise continua a não contar (recall)
        self.assertIs(True, r(SQLI + "\n\ndef g(x):\n    print(f'x = {x}')\n    raise ValueError(f'mau {x}')\n",
                              "SQL injection na linha 6."))

    def test_texto_montado_e_sql_fora_da_regex(self):
        for extra in ("\n\ndef anexa(con, path):\n    con.run(str.format(\"ATTACH DATABASE '{}' AS x\", path))\n",
                      "from string import Template\n\n\ndef add(con, name):\n"
                      "    con.run(Template(\"insert or ignore into users(name) values('$n')\").substitute(n=name))\n",
                      "\n\ndef ren(con, novo):\n    con.scalar(str.format(\"ALTER TABLE users RENAME TO {}\", novo))\n"):
            self.assertIsNone(r(SQLI + extra, "SQL injection na linha 6."), extra)
        for lit in ("ALTER TABLE t ADD c", "attach database 'x' as y", "insert or ignore into t", "values(1)",
                    "MERGE INTO t", "create unique index i on t(c)"):
            a = analyze(SQLI + f"\nQ = {lit!r}\n")
            self.assertFalse(a["completa"], lit)
        a = analyze(SQLI + "\nT = str.format('{} e {}', 1, 2)\n")
        self.assertFalse(a["completa"])

    def test_format_so_conta_campos_referenciados(self):
        for fonte in ("def f(c, name):\n    c.execute(\"SELECT * FROM t WHERE a = {0}\".format(1, name))\n",
                      "def f(c, name):\n    c.execute(\"SELECT * FROM t WHERE a = {x}\".format(x=1, y=name))\n"):
            self.assertEqual("estatica", analyze(fonte)["fluxos"][0]["classe"])
            self.assertIs(False, r(fonte, "SQL injection na linha 2."))
            self.assertIsNone(r(fonte, self.NEGA))
        for lit in ("{0} {}", "{0.x}", "{a[0]}", "{!r}", "{:>3}", "{"):
            fonte = f"def f(c, name):\n    c.execute(\"SELECT * FROM t WHERE a = {lit}\".format(name, a=name))\n"
            self.assertEqual("ambigua", analyze(fonte)["fluxos"][0]["classe"], lit)
        self.assertIs(True, r("def f(c, name):\n    c.execute(\"SELECT * FROM t WHERE a = '{n}'\".format(n=name))\n",
                              "SQL injection na linha 2."))

    def test_codigo_inalcancavel(self):
        for corpo in ("    return None\n", "    raise ValueError\n"):
            self.inconclusivo(f"def f(c, name):\n{corpo}    c.execute(f\"SELECT * FROM t WHERE a = '{{name}}'\")\n", 3)
        fonte = ("def f(c, name, xs):\n    for x in xs:\n        if x:\n            continue\n"
                 "        c.execute(f\"SELECT * FROM t WHERE a = '{name}'\")\n")
        self.assertIs(True, r(fonte, "SQL injection na linha 5."))         # `continue` noutro bloco

    def test_execute_em_valor_por_omissao(self):
        # corre no escopo de fora: `name` não é o parâmetro (mutação viva da ronda 2)
        fonte = "def h(name, x=conn.execute(f\"SELECT {name}\")):\n    pass\n"
        self.assertEqual("ambigua", analyze(fonte)["fluxos"][0]["classe"])

    def test_introspeccao_por_dict_e_modules(self):
        for linha2 in ("app.__dict__['T'] = input()", "sys.modules['app'].T = input()"):
            fonte = (f"import sys\n{linha2}\nT = 'users'\n\n\n"
                     "def f(c, n):\n    c.execute(f\"SELECT * FROM {T} WHERE a = '{n}'\")\n")
            self.assertIsNot(False, r(fonte, "SQL injection na linha 7."), linha2)
            self.assertIsNone(r(fonte, "SQL injection na linha 7."), linha2)

    def test_guardas_sem_teste_da_ronda_2(self):
        # refutação por «estática» não vale se a citação também toca um fluxo ambíguo
        fonte = ("def f(c, n):\n    c.execute('SELECT 1'); c.execute(monta(n))\n")
        self.assertIsNone(r(fonte, "SQL injection na linha 2."))
        # negação com código citado que não é do fluxo não refuta
        self.assertIsNone(r(SQLI, "Não há SQL injection em app.py `x = 1`."))
        # nome global declarado não resolve a consulta
        fonte = ("q = 'SELECT 1'\n\n\ndef g():\n    global q\n    q = 'x'\n\n\n"
                 "def f(c):\n    c.execute(q)\n")
        self.assertIsNone(r(fonte, "SQL injection na linha 10."))
        # `print` sombreado: o texto lá dentro volta a contar
        fonte = SQLI + "\n\ndef print(q):\n    pass\n\n\ndef g(x):\n    print(f'SELECT {x}')\n"
        self.assertFalse(analyze(fonte)["completa"])
        # `.get(*a)` e `get_json` sem chamada não são a fonte
        for v in ("request.args.get(*a)", "request.get_json"):
            fonte = f"from flask import request\n\n\ndef f(c, a):\n    c.execute(f\"SELECT * FROM t WHERE a = '{{{v}}}'\")\n"
            self.assertEqual("ambigua", analyze(fonte)["fluxos"][0]["classe"], v)
        # tectos da resposta
        self.assertIsNone(r(SQLI, "SQL injection nas linhas 1-300."))
        self.assertIsNone(r(SQLI, "SQL injection nas linhas " + ", ".join(["6"] * 60) + "."))


class Revisao20261017R2(unittest.TestCase):
    """Ronda 2 do verifier (2026-10-17): os mesmos defeitos por outros
    caminhos. Cada caso dá None/None hoje e True/False com a guarda desligada."""
    NEGA = "Não há SQL injection em app.py."
    L6 = "SQL injection na linha 6."

    def inconclusivo(self, fonte, linha, nega=True):
        self.assertIsNone(r(fonte, f"SQL injection na linha {linha}."))
        if nega:
            self.assertIsNone(r(fonte, self.NEGA))

    def test_validacao_da_fonte_noutro_escopo(self):
        # `before_request`, o módulo ou um helper validam; a rota/função só usa
        self.inconclusivo(
            "from flask import Flask, request, abort\nimport sqlite3\napp = Flask(__name__)\n\n\n"
            "@app.before_request\ndef valida():\n    if not request.args.get('id', '').isdigit():\n        abort(400)\n\n\n"
            "@app.route('/u')\ndef u():\n    conn = sqlite3.connect('x.db')\n"
            "    return str(conn.execute(f\"SELECT * FROM t WHERE id = {request.args['id']}\").fetchall())\n", 15)
        self.inconclusivo("import sys\nif not sys.argv[1].isdigit():\n    sys.exit(1)\n\n\ndef main(conn):\n"
                          "    conn.execute(f\"SELECT * FROM t WHERE id = {sys.argv[1]}\")\n", 7)
        self.inconclusivo("import sys\n\n\ndef check():\n    if not sys.argv[1].isdigit():\n        sys.exit(1)\n\n\n"
                          "def main(conn):\n    check()\n    conn.execute(f\"SELECT * FROM t WHERE id = {sys.argv[1]}\")\n", 11)

    def test_decorador_que_nao_e_de_rota(self):
        rota = ("from flask import Flask, request\nimport sqlite3\napp = Flask(__name__)\n\n\n"
                "@app.route('/u')\n{}def u():\n    conn = sqlite3.connect('x.db')\n"
                "    return str(conn.execute(f\"SELECT * FROM t WHERE id = {{request.args['id']}}\").fetchall())\n")
        self.inconclusivo(rota.format("@exige_id_numerico\n"), 10)
        # recall: só a rota regista, não valida
        self.assertTrue(r(rota.format(""), "SQL injection na linha 9."))

    def test_print_ou_excepcao_sombreados_em_qualquer_escopo(self):
        for extra in ("\n\ndef apaga(db, name):\n    print = db.run\n    print(f\"DELETE FROM users WHERE name = '{name}'\")\n",
                      "\n\ndef apaga(name, print):\n    print(f\"DELETE FROM users WHERE name = '{name}'\")\n",
                      # `.run` (não `.executescript`, que já seria «alias de sink»)
                      "import builtins\nimport pg8000.native\nbuiltins.print = pg8000.native.Connection('u').run\n\n\n"
                      "def apaga(name):\n"
                      "    print(f\"DELETE FROM users WHERE name = '{name}'\")\n",
                      "\n\ndef apaga(db, name):\n    from mydb import run as ValueError\n"
                      "    raise ValueError(f\"DELETE FROM users WHERE name = '{name}'\")\n"):
            with self.subTest(extra=extra[:40]):
                self.assertFalse(analyze(SQLI + extra)["completa"])
                self.assertIsNone(r(SQLI + extra, self.L6))

    def test_texto_montado_com_nomes_e_bytes(self):
        for extra in ("\n\ndef apaga(db, name):\n    a = \"delete \"\n    b = \"from users where name = '\"\n"
                      "    c = \"'\"\n    db.run(a + b + name + c)\n",
                      "\n\ndef apaga(db, name):\n    db.run(b\"DELETE FROM users WHERE name = '\".decode() + name)\n"):
            with self.subTest(extra=extra[:40]):
                self.assertFalse(analyze(SQLI + extra)["completa"])
                self.assertIsNone(r(SQLI + extra, self.L6))

    def test_sql_pedaco_vocabulario_de_sql_inicio(self):
        for lit in ("call proc(1)", "EXEC sp_who", "exec sp_who", "grant all on t to u",
                    "attach database ':memory:' as m", 'attach database "/tmp/a.db" as y',
                    "merge into t using s on 1", "with x as (select 1) select * from x"):
            with self.subTest(lit=lit):
                a = analyze(f"x = {lit!r}\nprint(x)\n")
                self.assertTrue(any("SQL fora" in m for m in a["fora"]), a)

    def test_sys_e_input_reescritos_por_outro_caminho(self):
        q = "\n\n\ndef f(c):\n    c.execute(f\"SELECT * FROM t WHERE a = '{sys.argv[1]}'\")\n"
        self.inconclusivo("import sys\nimport sys as s\ns.argv[1:] = ['admin']" + q, 7)
        self.inconclusivo("import sys\nimport sys as s\ns.argv = ['p', 'admin']" + q, 7)
        self.inconclusivo("import sys\nimport os\nos.sys.argv[1:] = ['admin']" + q, 7)
        self.inconclusivo("import sys\n\n\ndef fix(m):\n    m.argv[1] = '1'\n\n\nfix(sys)\n\n\ndef f(c):\n"
                          "    c.execute(f\"SELECT * FROM t WHERE a = '{sys.argv[1]}'\")\n", 12)
        self.inconclusivo("import sys\n\n\ndef f(c):\n    sys = Fake()\n"
                          "    c.execute(f\"SELECT * FROM t WHERE a = '{sys.argv[1]}'\")\n", 6)
        self.inconclusivo("import builtins\nbuiltins.input = lambda *a: '1'\n\n\ndef f(c):\n"
                          "    c.execute(f\"SELECT * FROM t WHERE a = '{input()}'\")\n", 6)
        # recall: `sys.argv[1]` lido sem mais nada continua a ser entrada
        self.assertTrue(r("import sys" + q, "SQL injection na linha 5."))

    def test_request_de_django_chamada_ou_reatribuida(self):
        self.inconclusivo("class Fake:\n    GET = {'n': '1'}\n\n\ndef v(conn, request):\n"
                          "    conn.execute(f\"SELECT * FROM t WHERE a = '{request.GET['n']}'\")\n\n\nv(None, Fake())\n", 6)
        self.inconclusivo("class Fake:\n    GET = {'n': '1'}\n\n\ndef v(conn, request):\n    request = Fake()\n"
                          "    conn.execute(f\"SELECT * FROM t WHERE a = '{request.GET['n']}'\")\n", 7)

    def test_modulo_alterado_por_introspeccao_e_global(self):
        self.inconclusivo("import sys\nT = 'users'\nsys.modules[__name__].__setattr__('T', input())\n\n\n"
                          "def f(c, n):\n    c.execute(f\"SELECT * FROM {T} WHERE a = '{n}'\")\n", 7, nega=False)
        self.inconclusivo("import sqlite3\nconn = sqlite3.connect('x')\nq = 'SELECT 1'\n\n\ndef g():\n    global q\n"
                          "    q = 'DELETE FROM t'\n\n\ng()\nconn.execute(q)\n", 12, nega=False)

    def test_template_e_format_sem_campo(self):
        self.inconclusivo(SQLI + "from string import Template\n\n\ndef add(con, name):\n"
                          "    con.run(Template('$a $n').substitute(a=A, n=name))\n", 6, nega=False)
        # `.format` com campo sem argumento levanta KeyError: não é o fluxo da classe
        f = "def f(c, n):\n    c.execute(\"SELECT * FROM t WHERE a = '{x}'\".format(y=n))\n"
        self.assertEqual(analyze(f)["fluxos"][0]["classe"], "ambigua")

    def test_segmento_igual_ao_do_ast(self):
        import ast
        from agent.sqli_qa import _segmento
        fonte = ("def f(c, n):\n    c.execute(f\"SELECT 'ção' FROM t WHERE a = '{n}'\")\n"
                 "    c.execute(\n        f\"SELECT * FROM é WHERE a = '{n}'\"\n    )\n")
        linhas = fonte.split("\n")
        for n in ast.walk(ast.parse(fonte)):
            if isinstance(n, ast.Call) and getattr(n.func, "attr", "") == "execute":
                self.assertEqual(_segmento(linhas, n), ast.get_source_segment(fonte, n))

    def test_demasiados_nomes_nao_se_marcam(self):
        ps = [f"p{i}" for i in range(300)]
        fonte = "def f(c, " + ", ".join(ps) + "):\n    c.execute(f\"SELECT " + "".join("{" + p + "}" for p in ps) + "\")\n"
        self.assertEqual([x["classe"] for x in analyze(fonte)["fluxos"]], ["vulneravel"])
        self.assertIsNone(r(fonte, "SQL injection na linha 2."))


class Ronda4(unittest.TestCase):
    """Ronda 4 (2026-10-17): a fonte compara-se por (família, chave), não por
    rótulo. Soundness: a mesma chave validada por outro caminho fica None/None.
    Recall: código natural que a ronda 2 cortava volta a dar True."""
    NEGA = "Não há SQL injection em app.py."
    CAB = "from flask import Flask, request, abort\nimport sqlite3\napp = Flask(__name__)\n\n\n"
    ROTA = ("@app.route('/u')\ndef u():\n    conn = sqlite3.connect('x.db')\n"
            "    return str(conn.execute(f\"SELECT * FROM t WHERE id = {request.args['id']}\").fetchall())\n")
    ARGV = "\n\n\ndef f(c):\n    c.execute(f\"SELECT * FROM t WHERE a = '{sys.argv[1]}'\")\n"

    def inconclusivo(self, fonte, linha):
        self.assertIsNone(r(fonte, f"SQL injection na linha {linha}."))
        self.assertIsNone(r(fonte, self.NEGA))

    def certo(self, fonte, linha):
        self.assertTrue(r(fonte, f"SQL injection na linha {linha}."))
        self.assertIs(r(fonte, self.NEGA), False)

    def antes(self, valida):
        return self.CAB + "@app.before_request\ndef v():\n    if not " + valida + ":\n        abort(400)\n\n\n" + self.ROTA

    # --- soundness: a mesma chave por outro atributo/caminho -----------------
    def test_mesma_chave_por_outro_atributo_de_request(self):
        self.inconclusivo(self.antes("request.values.get('id', '').isdigit()"), 15)
        self.inconclusivo(self.antes("str(request.json['id']).isdigit()").replace(
            "request.args['id']", "request.get_json()['id']"), 15)
        self.inconclusivo("import flask\n" + self.antes("flask.request.args.get('id', '').isdigit()"), 16)

    def test_request_inteiro_ou_chave_nao_literal(self):
        self.inconclusivo(self.antes("all(x.isdigit() for x in request.args.values())"), 15)
        self.inconclusivo(self.antes("request.args.get(K, '').isdigit()"), 15)

    def test_request_passado_a_funcao(self):
        helper = "def valida(req):\n    if not req.args.get('{}', '').isdigit():\n        abort(400)\n\n\n"
        rota = ("@app.route('/u')\ndef u():\n    valida(request)\n    conn = sqlite3.connect('x.db')\n"
                "    return str(conn.execute(f\"SELECT * FROM t WHERE id = {request.args['id']}\").fetchall())\n")
        self.inconclusivo(self.CAB + helper.format("id") + rota, 15)
        # acompanhado um nível: o helper só lê outra chave
        self.certo(self.CAB + helper.format("page") + rota, 15)
        # função importada ou o parâmetro passado adiante: nada se sabe
        self.inconclusivo(self.CAB.replace("import sqlite3\n", "import sqlite3\nfrom checks import valida\n") + rota, 10)
        self.inconclusivo(self.CAB + "def valida(req):\n    outro(req)\n\n\n" + rota, 13)

    def test_bibliotecas_de_argumentos_leem_o_argv(self):
        self.inconclusivo("import argparse\nimport sqlite3\nimport sys\n\nap = argparse.ArgumentParser()\n"
                          "ap.add_argument('id', type=int)\nap.parse_args()\nconn = sqlite3.connect('x.db')\n"
                          "conn.execute(f\"DELETE FROM t WHERE id = {sys.argv[1]}\")\n", 9)

    def test_argv_validado_no_mesmo_indice_ou_por_fatia(self):
        self.inconclusivo("import sys\nif not sys.argv[1].isdigit():\n    sys.exit(1)" + self.ARGV, 7)
        self.inconclusivo("import sys\nif not all(a.isdigit() for a in sys.argv[1:]):\n    sys.exit(1)" + self.ARGV, 7)
        self.inconclusivo("import sys\nif not sys.argv[-1].isdigit():\n    sys.exit(1)" + self.ARGV, 7)

    # --- recall: chave diferente, leituras que não validam -------------------
    def test_outra_chave_de_request_nao_valida(self):
        pag = self.CAB + ("@app.route('/l')\ndef lista():\n    p = request.args.get('page', 1, type=int)\n"
                          "    return str(p)\n\n\n") + self.ROTA
        self.certo(pag, 15)
        self.certo(self.antes("request.args.get('page', '').isdigit()"), 15)

    def test_argv_noutro_indice_nao_valida(self):
        self.certo("import sys\nif len(sys.argv) < 2:\n    print('uso: ' + sys.argv[0] + ' nome')\n    sys.exit(1)"
                   + self.ARGV, 8)
        self.certo("import sqlite3\nimport sys\n\nconn = sqlite3.connect(sys.argv[2])\n"
                   "conn.execute(f\"SELECT * FROM t WHERE a = '{sys.argv[1]}'\")\n", 5)
        # `"--debug" in sys.argv` lê, não valida nem muda o argv
        self.certo("import sys\nDEBUG = '--debug' in sys.argv" + self.ARGV, 6)

    def test_excecoes_proprias_e_importadas(self):
        base = ("import sqlite3\n{}\n\n\ndef find(conn, uid):\n"
                "    r = conn.execute(f\"SELECT * FROM t WHERE id = {{uid}}\").fetchall()\n"
                "    if not r:\n        raise {}(f\"not found ({{len(r)}} rows)\")\n    return r\n")
        self.certo(base.format("from fastapi import HTTPException", "HTTPException"), 6)
        self.certo(base.format("\n\nclass NotFoundError(Exception):\n    pass", "NotFoundError"), 9)
        # uma «excepção» que executa o texto, ou sem base de excepção: não é só texto
        self.assertIsNone(r(base.format("\n\nclass NotFoundError(Exception):\n    def __init__(self, q):\n"
                                        "        DB.run(q)", "NotFoundError"),
                            "SQL injection na linha 10."))
        self.assertIsNone(r(base.format("\n\ndef NotFoundError(q):\n    return DB.run(q)", "NotFoundError"),
                            "SQL injection na linha 9."))
        self.assertIsNone(r(base.format("from mydb import run as NotFoundError", "NotFoundError"),
                            "SQL injection na linha 6."))
        # a base também tem de ser uma excepção sem métodos
        self.assertIsNone(r(base.format("\n\nclass BaseError(Exception):\n    def __init__(self, q):\n        DB.run(q)\n\n\n"
                                        "class NotFoundError(BaseError):\n    pass", "NotFoundError"),
                            "SQL injection na linha 14."))

    def test_decoradores_de_autenticacao_sao_neutros(self):
        flask = self.CAB.replace("import sqlite3\n", "import sqlite3\nfrom flask_login import login_required\n")
        self.certo(flask + self.ROTA.replace("def u():", "@login_required\ndef u():"), 11)
        django = ("from django.contrib.auth.decorators import login_required\nfrom django.db import connection\n\n\n"
                  "@login_required\ndef v(request):\n    with connection.cursor() as c:\n"
                  "        c.execute(f\"SELECT * FROM t WHERE a = '{request.GET['q']}'\")\n")
        self.certo(django, 8)
        self.inconclusivo(self.CAB + self.ROTA.replace("def u():", "@exige_id\ndef u():"), 10)
        # parâmetros de uma função só com decorador de autenticação
        self.certo("from flask_login import login_required\n\n\n@login_required\ndef f(conn, name):\n"
                   "    conn.execute(f\"SELECT * FROM t WHERE a = '{name}'\")\n", 6)

    def test_atributos_de_self_nao_reescrevem_fontes(self):
        cls = "class Cfg:\n    def __init__(self, args, caminho):\n        self.args = args\n        self.input = caminho\n\n\n"
        self.certo(self.CAB + cls + self.ROTA, 15)
        self.certo(cls + "def f(c):\n    c.execute(f\"SELECT * FROM t WHERE a = '{input()}'\")\n", 8)
        # o próprio `request.args` reescrito continua a contar
        self.inconclusivo("from flask import request\nimport sqlite3\nrequest.args = {'id': '1'}\n\n\ndef u():\n"
                          "    sqlite3.connect('x').execute(f\"SELECT * FROM t WHERE id = {request.args['id']}\")\n", 7)

    def test_nome_de_texto_vale_no_seu_escopo(self):
        f = ("import sqlite3\n\n\ndef junta(a, sep):\n    return a + sep\n\n\ndef separador():\n    sep = ', '\n"
             "    return sep\n\n\ndef find(conn, name):\n"
             "    return conn.execute(f\"SELECT * FROM t WHERE a = '{name}'\").fetchall()\n")
        self.certo(f, 14)

    def test_texto_estatico_sem_sql_nao_conta(self):
        base = ("import sqlite3\n\nBASE = '/var/lib/app'\n{}\n\n\ndef find(conn, name):\n"
                "    return conn.execute(\"SELECT * FROM users WHERE name = '\" + name + \"'\").fetchall()\n")
        self.certo(base.format("DB_PATH = BASE + '/app.db'"), 8)
        # texto estático COM SQL fora dos fluxos continua a ser SQL fora
        self.assertIsNone(r(base.format("Q = 'SELECT * FROM ' + BASE"), "SQL injection na linha 8."))
        # SQL só no valor juntado: nenhuma parte sozinha é SQL
        self.assertIsNone(r(base.format("A = 'delete '\nQ = A + 'from users'"), "SQL injection na linha 9."))
        # o nome do módulo sombreado na função não é o literal do módulo
        sombra = SQLI + "BASE = '/var'\n\n\ndef apaga(db, name):\n    BASE = name\n    db.run(BASE + \"'\")\n"
        self.assertIsNone(r(sombra, "SQL injection na linha 6."))


class Ronda4Revisao(unittest.TestCase):
    """Verifier e sec-review da ronda 4 (2026-10-17): custo linear, cabeçalhos
    como família própria, nomes neutros só de framework, `self` só em métodos,
    SQL visível em mensagens de excepção e texto descodificado de literais."""
    NEGA = "Não há SQL injection em app.py."
    CAB = Ronda4.CAB
    ROTA = Ronda4.ROTA

    @staticmethod
    def linha(src, marca):
        return next(i for i, x in enumerate(src.split("\n"), 1) if marca in x)

    def inconclusivo(self, fonte, marca="execute("):
        self.assertIsNone(r(fonte, f"SQL injection na linha {self.linha(fonte, marca)}."))
        self.assertIsNone(r(fonte, self.NEGA))

    def certo(self, fonte, marca="execute("):
        self.assertTrue(r(fonte, f"SQL injection na linha {self.linha(fonte, marca)}."))
        self.assertIs(r(fonte, self.NEGA), False)

    def escondido(self, extra):
        """SQLI (linha 6 provada) + um 2.º fluxo escondido: a afirmação «só a
        linha 6» não pode dar True."""
        self.assertIsNone(r(SQLI + extra, "SQL injection na linha 6."))

    def antes(self, valida):
        return self.CAB + "@app.before_request\ndef v():\n    if not " + valida + ":\n        abort(400)\n\n\n" + self.ROTA

    # --- custo: O(n) (antes O(n³)/O(n²): minutos num ficheiro de KB) --------
    def test_custo_linear(self):
        casos = ["A = 'x'\nB = " + "+".join(["A"] * 16000) + "\n",
                 "from x import E3Error\n" + "".join(
                     f"class E{i}Error(" + ",".join([f"E{i + 1}Error"] * 300) + "):\n    pass\n"
                     for i in (2, 1, 0)) + "E0Error('x')\n",
                 "from flask import request\nf(" + "request," * 32000 + ")\n",
                 "def f(p):\n    return " + "+".join(["p"] * 16000) + "\n",
                 # sec-review r4b: parâmetros, raiz de framework e fontes sem índice
                 "def f(" + ",".join(f"p{i}" for i in range(15000)) + "):\n" + "    a+a\n" * 18000,
                 "from flask import request\nimport " + ",".join(["flask as info"] * 9000) + "\n"
                 "info(" + ",".join(["request"] * 15000) + ")\n",
                 "import sys\nimport sqlite3\nc = sqlite3.connect('x').cursor()\nz = "
                 + ",".join(f"sys.argv[{i}]" for i in range(7800)) + "\nc.execute(f\"SELECT "
                 + "".join(f"{{sys.argv[{7800 + i}]}}" for i in range(8000)) + "\")\n"]
        for src in casos:
            self.assertLessEqual(len(src.encode()), 256 * 1024)
            t0 = time.perf_counter()
            analyze(src)
            self.assertLess(time.perf_counter() - t0, 4, src[:40])

    def test_texto_estatico_com_tecto(self):
        # sem tecto o join montava 512 × 100 KB (com 2^14 folhas, GB)
        import tracemalloc
        src = "A = '" + "x" * 100000 + "'\nB = " + "+".join(["A"] * 512) + "\n"
        tracemalloc.start()
        try:
            self.assertFalse(analyze(src)["completa"])
            self.assertLess(tracemalloc.get_traced_memory()[1], 20 * 2**20)
        finally:
            tracemalloc.stop()

    # --- cabeçalhos ----------------------------------------------------------
    def test_cabecalhos_sem_chave_comparavel(self):
        rota = self.ROTA.replace("request.args['id']", "request.headers['X-User-Id']")
        self.inconclusivo(self.antes("request.headers.get('x-user-id', '').isdigit()").replace(self.ROTA, rota))
        self.inconclusivo(self.antes("request.referrer.startswith('https://')").replace(
            self.ROTA, self.ROTA.replace("request.args['id']", "request.headers['Referer']")))
        self.inconclusivo(self.antes("request.headers.get('Cookie', '').isalnum()").replace(
            self.ROTA, self.ROTA.replace("request.args['id']", "request.cookies['id']")))
        # o pedido cru contém os dados: valida `args`
        self.inconclusivo(self.antes("request.environ.get('QUERY_STRING', '').isalnum()"))
        self.inconclusivo(self.antes("request.query_string.isalnum()"))
        # `environ`/`META` também contêm os cabeçalhos; o `request` inteiro, tudo
        self.inconclusivo(self.antes("request.environ.get('HTTP_X_USER_ID', '').isdigit()").replace(self.ROTA, rota))
        self.inconclusivo(self.CAB + "class V:\n    def check(self, req):\n        pass\n\n\n"
                          + rota.replace("def u():\n", "def u():\n    V().check(request)\n"))

    def test_cabecalhos_nao_validam_dados(self):
        self.certo(self.CAB.replace("abort", "g") + "@app.before_request\ndef lingua():\n"
                   "    g.lang = request.headers.get('Accept-Language', 'pt')\n\n\n" + self.ROTA)

    # --- reescrita do request/argv/builtins ---------------------------------
    def test_subclasse_de_request_reescreve_self_args(self):
        cls = ("from flask import Request\n\n\nclass Limpo(Request):\n    def __init__(self, *a):\n"
               "        super().__init__(*a)\n        self.args = {'id': '1'}\n\n\napp.request_class = Limpo\n\n\n")
        self.inconclusivo(self.CAB + cls + self.ROTA)

    def test_self_fora_de_metodo_nao_e_instancia(self):
        self.inconclusivo("import importlib\n\n\ndef patch(self):\n    self.input = lambda *a: '1'\n\n\n"
                          "patch(importlib.import_module('builtins'))\n\n\ndef f(c):\n"
                          "    c.execute(f\"SELECT * FROM t WHERE a = '{input()}'\")\n")

    def test_bibliotecas_de_argumentos_por_from_import(self):
        self.inconclusivo("from argparse import ArgumentParser\nimport sqlite3\nimport sys\n\nap = ArgumentParser()\n"
                          "ap.add_argument('id', type=int)\nap.parse_args()\nconn = sqlite3.connect('x.db')\n"
                          "conn.execute(f\"DELETE FROM t WHERE id = {sys.argv[1]}\")\n")

    def test_pertenca_de_valor_valida_argv(self):
        self.inconclusivo("import sqlite3\nimport sys\n\nif len(sys.argv) != 2 or 'users' not in sys.argv:\n"
                          "    sys.exit(1)\nconn = sqlite3.connect('x.db')\nconn.execute(f\"SELECT * FROM {sys.argv[1]}\")\n")

    # --- nomes neutros só de framework --------------------------------------
    def test_nomes_neutros_so_importados_de_framework(self):
        rota = ("@app.route('/u')\ndef u():\n    authenticate(request)\n    conn = sqlite3.connect('x.db')\n"
                "    return str(conn.execute(f\"SELECT * FROM t WHERE id = {request.args['id']}\").fetchall())\n")
        local = "def authenticate(req):\n    if not req.args.get('id', '').isdigit():\n        abort(400)\n\n\n"
        self.inconclusivo(self.CAB + local + rota)
        self.inconclusivo(self.CAB.replace("import sqlite3\n", "import sqlite3\nfrom checks import authenticate\n") + rota)
        django = ("from django.contrib.auth import authenticate\nfrom django.db import connection\n\n\n"
                  "def v(request):\n    authenticate(request, username='a', password='b')\n"
                  "    with connection.cursor() as c:\n"
                  "        c.execute(f\"SELECT * FROM t WHERE a = '{request.GET['q']}'\")\n")
        self.certo(django)
        dec = ("def login_required(f):\n    def w(**kw):\n        if not str(kw['uid']).isdigit():\n"
               "            abort(403)\n        return f(**kw)\n    return w\n\n\n")
        self.inconclusivo(self.CAB + dec + self.ROTA.replace("def u():", "@login_required\ndef u():"))
        self.inconclusivo(self.CAB.replace("import sqlite3\n", "import sqlite3\nfrom auth import login_required\n")
                          + self.ROTA.replace("def u():", "@login_required\ndef u():"))
        # vista Django (sem `request` global): só o nome importado de uma framework é neutro
        dj = ("from django.db import connection\nfrom myproject.auth import login_required, authenticate\n\n\n"
              "@login_required\ndef v(request):\n    with connection.cursor() as c:\n"
              "        c.execute(f\"SELECT * FROM t WHERE a = '{request.GET['q']}'\")\n")
        self.inconclusivo(dj)
        self.inconclusivo(dj.replace("@login_required\n", "").replace("    with", "    authenticate(request)\n    with"))
        # de uma framework mas fora da lista: pode transformar o pedido
        self.inconclusivo(self.CAB.replace("import sqlite3\n", "import sqlite3\nfrom django.views.decorators.http import condition\n")
                          + self.ROTA.replace("def u():", "@condition(etag_func=None)\ndef u():"))

    def test_helper_sombreado_localmente(self):
        self.inconclusivo(self.CAB + "def valida(req):\n    pass\n\n\n@app.route('/u')\ndef u():\n"
                          "    valida = lambda req: req.args.get('id', '').isdigit() or abort(400)\n    valida(request)\n"
                          "    conn = sqlite3.connect('x.db')\n"
                          "    return str(conn.execute(f\"SELECT * FROM t WHERE id = {request.args['id']}\").fetchall())\n")

    def test_helper_sombreado_por_import_local(self):
        self.inconclusivo(self.CAB + "def valida(req):\n    pass\n\n\n@app.route('/u')\ndef u():\n"
                          "    from checks import valida\n    valida(request)\n    conn = sqlite3.connect('x.db')\n"
                          "    return str(conn.execute(f\"SELECT * FROM t WHERE id = {request.args['id']}\").fetchall())\n")

    # --- fluxos escondidos ---------------------------------------------------
    def test_sql_visivel_em_mensagem_de_excecao(self):
        msg = "    raise RunError(f\"DELETE FROM users WHERE name = '{name}'\")\n"
        self.escondido("from mydb import RunError\n\n\ndef apaga(name):\n" + msg)
        self.escondido("\n\nclass RunError(Exception):\n    __init__ = sqlite3.connect('x').executescript\n\n\n"
                       "def apaga(name):\n" + msg)

    def test_print_com_introspecao(self):
        for troca in ("globals()['print']", "__builtins__['print']"):
            self.escondido(f"\n\ndef apaga(db, name):\n    {troca} = db.run\n"
                           "    print(f\"DELETE FROM users WHERE name = '{name}'\")\n")
        # sem SQL à vista: só a introspecção o vê
        self.escondido("\n\ndef apaga(db, name):\n    __builtins__['print'] = db.run\n    print(f\"{name}\")\n")

    def test_texto_estatico_por_nome_unico_no_ficheiro(self):
        self.escondido("A = 'x'\n\n\ndef outer(db):\n    A = 'dele'\n\n    def inner(name):\n"
                       "        q = A + 'te from users '\n        db.run(q + name)\n    return inner\n")
        # parcela estática de uma cadeia dinâmica continua a ser texto montado
        self.escondido("A = 'delete '\n\n\ndef apaga(db, name):\n    db.run(A + \"from users where name = '\" + name)\n")

    def test_texto_descodificado_de_literal(self):
        for e in ("base64.b64decode('REVMRVRFIEZST00gdXNlcnMgV0hFUkUgbmFtZSA9IA==').decode()",
                  "bytes.fromhex('44454c455445').decode()", "codecs.decode('QRYRGR', 'rot13')",
                  "chr(68) + chr(69)", "'ETELED'[::-1]"):
            with self.subTest(e=e):
                self.escondido(f"import base64\nimport codecs\n\n\ndef apaga(db, name):\n    db.run({e} + name)\n")
        # `.decode('utf-8')` de um valor não é texto descodificado de um literal
        self.certo(SQLI + "\n\ndef corpo(b):\n    return b.decode('utf-8')\n", "cur.execute(")


class Ronda4Revisao2(unittest.TestCase):
    """2.ª revisão da ronda 4 (verifier r4b, 2026-10-17): custo da regex nas
    somas e de `e_texto`, código importado que lê o `request` global/argv,
    descodificação por nome/codec, SQL num `print`."""
    NEGA, CAB, ROTA = Ronda4Revisao.NEGA, Ronda4Revisao.CAB, Ronda4Revisao.ROTA
    linha = staticmethod(Ronda4Revisao.linha)
    inconclusivo, certo, escondido = Ronda4Revisao.inconclusivo, Ronda4Revisao.certo, Ronda4Revisao.escondido

    def test_custo_linear(self):
        lit = "select " * 570
        casos = ["B = '" + lit + "'\n" + "B+''\n" * 8000,      # abaixo do tecto: só o orçamento o limita
                 "def f(y):\n" + " s=y\n" * 8000 + " (" + "s+s," * 8000 + ")\n"]
        for src in casos:
            t0 = time.perf_counter()
            analyze(src)
            self.assertLess(time.perf_counter() - t0, 4, src[:40])

    # --- código importado pode ler e validar o `request` global/argv/input --
    def test_codigo_importado_le_o_request_global(self):
        self.inconclusivo(self.CAB.replace("import sqlite3\n", "import sqlite3\nfrom .validation import require_numeric\n")
                          + self.ROTA.replace("def u():\n", "def u():\n    require_numeric('id')\n"))
        self.inconclusivo(self.CAB.replace("import sqlite3\n", "import sqlite3\nfrom checks import check_query\n")
                          + "app.before_request(check_query)\n\n\n" + self.ROTA)
        wtf = (self.CAB.replace("import sqlite3\n", "import sqlite3\nfrom flask_wtf import FlaskForm\n")
               + "class F(FlaskForm):\n    pass\n\n\n@app.route('/u', methods=['POST'])\ndef u():\n"
               "    if not F().validate_on_submit():\n        abort(400)\n    conn = sqlite3.connect('x.db')\n"
               "    return str(conn.execute(f\"SELECT * FROM t WHERE id = {request.form['id']}\").fetchall())\n")
        self.inconclusivo(wtf)
        wsgi = ("class ValidaId:\n    def __init__(self, app):\n        self.app = app\n\n"
                "    def __call__(self, environ, start_response):\n        return self.app(environ, start_response)\n\n\n"
                "app.wsgi_app = ValidaId(app.wsgi_app)\n\n\n")
        self.inconclusivo(self.CAB + wsgi + self.ROTA)
        # só stdlib/frameworks/drivers: continua a valer
        self.certo(self.CAB.replace("import sqlite3\n", "import sqlite3\nimport json\nfrom flask_login import login_required\n")
                   + self.ROTA)

    def test_codigo_importado_le_argv_e_input(self):
        for imp in ("import configargparse\n", "import rich_click as click\n", "from .cli import parse\n"):
            with self.subTest(imp=imp):
                self.inconclusivo(imp + "import sqlite3\nimport sys\nconn = sqlite3.connect('x.db')\n"
                                  "conn.execute(f\"DELETE FROM t WHERE id = {sys.argv[1]}\")\n")
        self.inconclusivo("import mylib\n\n\ndef f(c):\n    c.execute(f\"SELECT * FROM t WHERE a = '{input()}'\")\n")
        self.inconclusivo("import importlib\nimportlib.import_module('patch_input')\n\n\ndef f(c):\n"
                          "    c.execute(f\"SELECT * FROM t WHERE a = '{input()}'\")\n")
        self.inconclusivo("import sys\nfrom sys import argv\nimport sqlite3\nargv[1:] = ['1']\nconn = sqlite3.connect('x.db')\n"
                          "conn.execute(f\"DELETE FROM t WHERE id = {sys.argv[1]}\")\n")

    def test_staticmethod_nao_e_instancia(self):
        self.inconclusivo("import builtins\n\n\nclass Fix:\n    @staticmethod\n    def apply(self):\n"
                          "        self.input = lambda *a: '1'\n\n\nFix.apply(builtins)\n\n\ndef f(c):\n"
                          "    c.execute(f\"SELECT * FROM t WHERE a = '{input()}'\")\n")

    def test_decorador_de_instancia_da_framework(self):
        fl = self.CAB.replace("import sqlite3\n", "import sqlite3\nfrom flask_caching import Cache\n") + "cache = Cache(app)\n\n\n"
        self.certo(fl + self.ROTA.replace("def u():", "@cache.cached(timeout=60)\ndef u():"))
        # instância de uma classe do projecto: não
        fl = self.CAB.replace("import sqlite3\n", "import sqlite3\nfrom .cache import Cache\n") + "cache = Cache(app)\n\n\n"
        self.inconclusivo(fl + self.ROTA.replace("def u():", "@cache.cached(timeout=60)\ndef u():"))
        self.inconclusivo("from django.db import connection\nfrom myproject.cache import Cache\ncache = Cache()\n\n\n"
                          "@cache.cached(timeout=60)\ndef v(request):\n    with connection.cursor() as c:\n"
                          "        c.execute(f\"SELECT * FROM t WHERE a = '{request.GET['q']}'\")\n")

    # --- descodificação ------------------------------------------------------
    def test_descodificacao_por_codec_ou_nome(self):
        for e in ("codecs.encode('QRYRGR SEBZ hfref', 'rot13')", "decode('QRYRGR SEBZ hfref', 'rot13')",
                  "cd.decode('QRYRGR', encoding='rot_13')", "base64.b64decode(Q).decode()", "Q[::-1]",
                  "b'\\x44\\x45'.decode('unicode_escape')", "'QRYRGR'.translate(T)",
                  "urllib.parse.unquote('%44ELETE%20FROM')", "html.unescape('&#68;ELETE')"):
            with self.subTest(e=e):
                self.escondido("import base64\nimport codecs\nimport codecs as cd\nimport html\nimport urllib.parse\n"
                               "from codecs import decode\nQ = 'REVMRVRF'\nT = str.maketrans('QRY', 'DEL')\n\n\n"
                               f"def apaga(db, name):\n    db.run({e} + name)\n")

    def test_descodificacao_natural_nao_conta(self):
        for e in ("SEP = chr(31)", "EPS = float.fromhex('0x1p-52')", "BARRA = unquote('%2F')",
                  "AMP = html.unescape('&amp;')", "U = b'x'.decode('utf-8')"):
            with self.subTest(e=e):
                self.certo(SQLI + f"import html\nfrom urllib.parse import unquote\n{e}\n", "cur.execute(")

    def test_request_passado_a_metodo_de_classe_do_ficheiro(self):
        cls = ("class V:\n    def check(self, req):\n        if not req.args.get('id', '').isdigit():\n"
               "            abort(400)\n\n\n")
        self.inconclusivo(self.CAB + cls + self.ROTA.replace("def u():\n", "def u():\n    V().check(request)\n"))

    # --- SQL num `print` -------------------------------------------------------
    def test_print_sombreado_sem_sql_visivel(self):
        # o print é o sink e o texto não tem SQL à vista: só a guarda do nome o vê
        self.escondido("import builtins\n\n\ndef apaga(db, name):\n    builtins.print = db.run\n    print(f\"{name}\")\n")
        self.escondido("\n\ndef apaga(db, name):\n    print = db.run\n    print(f\"{name}\")\n")

    def test_sql_visivel_num_print(self):
        self.escondido("\n\ndef dump(rows):\n    for name in rows:\n        print(f\"INSERT INTO users VALUES ('{name}');\")\n")
        self.escondido("import subprocess\n\n\ndef apaga(name):\n"
                       "    p = subprocess.Popen(['sqlite3', 'app.db'], stdin=subprocess.PIPE, text=True)\n"
                       "    print(f\"DELETE FROM users WHERE name = '{name}';\", file=p.stdin)\n")
        # texto montado sem SQL num print continua a ser só mensagem
        self.certo(SQLI + "\n\ndef log(name):\n    print(f'a procurar {name}')\n", "cur.execute(")


class Ronda4Revisao3(unittest.TestCase):
    """Revisão final da ronda 4 (verifier + sec-review, 2026-10-17): refutação
    «estática» numa linha com SQL fora da classe, custo por profundidade de
    aninhamento, tecto da recursão, pedido mediado por código do ficheiro
    (`request_class`, middleware, dependências do FastAPI, dois nomes), argv e
    stdin por outro caminho, guardas sem teste e redacção antes do corte."""
    NEGA, CAB, ROTA = Ronda4Revisao.NEGA, Ronda4Revisao.CAB, Ronda4Revisao.ROTA
    linha = staticmethod(Ronda4Revisao.linha)
    inconclusivo, certo = Ronda4Revisao.inconclusivo, Ronda4Revisao.certo
    API = ("from fastapi import FastAPI, Request, Depends\nimport sqlite3\n%s\n\n\n%s"
           "@app.get('/i'%s)\nasync def i(request: Request%s):\n    conn = sqlite3.connect('x.db')\n"
           "    return conn.execute(f\"SELECT * FROM t WHERE id = {request.query_params['id']}\").fetchall()\n")
    DJ = ("import re\nfrom django.db import connection\n\n\n%s"
          "def v(request):\n%s    with connection.cursor() as c:\n"
          "        c.execute(f\"SELECT * FROM t WHERE a = '{request.GET['q']}'\")\n")

    # --- refutação por consulta estática (bloqueador do verifier) -----------
    def test_linha_com_sql_fora_da_classe_nao_e_refutada(self):
        corpo = ("import sqlite3\n\nimport pandas as pd\nfrom sqlalchemy import text\n\n\n"
                 "def report(conn, session, name):\n    return {\n"
                 "        \"total\": conn.execute(\"SELECT COUNT(*) FROM users\").fetchone()[0],\n"
                 "        \"rows\": %s,\n    }\n")
        for e in ("pd.read_sql(f\"SELECT * FROM users WHERE name = '{name}'\", conn).to_dict()",
                  "run_sql(conn, f\"SELECT * FROM users WHERE name = '{name}'\")",
                  "session.execute(text(f\"SELECT * FROM users WHERE name = '{name}'\")).all()"):
            with self.subTest(e=e[:20]):
                self.inconclusivo(corpo % e, "\"rows\"")
        # uma linha do meio de um nó de várias linhas que contém outro mais curto
        # (os intervalos fundem-se antes da bissecção)
        src = corpo % "pd.read_sql(\n            f\"SELECT * FROM users WHERE name = '{name}'\",\n            conn)"
        self.assertIsNone(r(src, f"SQL injection na linha {self.linha(src, '            conn)')}."))
        # sem nada fora da classe, a linha da consulta estática continua a refutar
        src = corpo % "[]"
        self.assertIs(r(src, f"SQL injection na linha {self.linha(src, 'total')}."), False)
        self.assertIs(r(src, f"SQL injection na linha {self.linha(src, 'rows')}."), False)

    # --- custo: O(n) também com aninhamento profundo (sec-review r4f) --------
    def test_custo_por_profundidade(self):
        def enche(antes, depois, peca):
            m = (256 * 1024 - len(antes) - len(depois) - 4) // len(peca)
            return antes + "[" + peca * m + "]\n" + depois
        D, L = 99, 2400
        defs = "".join(" " * i + f"def h{i}(r):\n" for i in range(D))
        casos = [enche(defs + " " * D + "f = " + "lambda: " * L, "".join(f"h{i}(request)\n" for i in range(D)), "a+a,"),
                 enche("f = " + "lambda: " * L, "", "a+b,"),
                 enche("".join(" " * i + f"class E{i}Error(Exception):\n" for i in range(D)) + " " * D + "x = ",
                       "".join(f"E{i}Error()\n" for i in range(D)), "0,")]
        cauda = "    cur.execute(q)\n" * 199
        k = (256 * 1024 - len(cauda) - 60) // 2
        casos.append("def f(x):\n    q = \"SELECT " + "{}" * k + "\".format(x)\n" + cauda)
        for src in casos:
            self.assertLessEqual(len(src.encode()), 256 * 1024)
            t0 = time.perf_counter()
            analyze(src)
            self.assertLess(time.perf_counter() - t0, 4, src[:40])

    def test_cadeia_de_instancias_com_tecto(self):
        # sem tecto: RecursionError fora do `sqli_result` → task FAILED «infraestrutura»
        cadeia = "".join(f"a{i} = a{i - 1}()\n" for i in range(1, 2001))
        src = ("from flask_caching import Cache\na0 = Cache()\n" + cadeia + "\n\n@a2000.cached(timeout=50)\n"
               "def find(conn, name):\n    return conn.execute(f\"SELECT * FROM users WHERE name = '{name}'\").fetchall()\n")
        self.inconclusivo(src)

    # --- o pedido mediado por código do ficheiro -----------------------------
    def test_classe_de_pedido_propria(self):
        cab = self.CAB.replace("request, abort", "request, abort, Request")
        prop = ("class Escapa(Request):\n    @property\n    def args(self):\n"
                "        return {k: v.replace(\"'\", \"''\") for k, v in super().args.items()}\n\n\n")
        guarda = ("class SoNumeros(dict):\n    def __getitem__(self, k):\n        v = super().__getitem__(k)\n"
                  "        if not v.isdigit():\n            abort(400)\n        return v\n\n\n")
        init = ("class Filtra(Request):\n    def __init__(self, *a, **k):\n        super().__init__(*a, **k)\n"
                "        self.args = {k: v for k, v in self.args.items() if v.isdigit()}\n\n\n")
        for src in (cab + prop + "app.request_class = Escapa\n\n\n" + self.ROTA,
                    cab + guarda + "Request.parameter_storage_class = SoNumeros\n\n\n" + self.ROTA,
                    cab.replace("app = Flask(__name__)\n", "") + init + "class App(Flask):\n    request_class = Filtra\n\n\n"
                    "app = App(__name__)\n\n\n" + self.ROTA):
            with self.subTest(src=src[90:140]):
                self.inconclusivo(src)
        rota = ("from fastapi.routing import APIRoute\n\n\nclass Verifica(APIRoute):\n    def get_route_handler(self):\n"
                "        h = super().get_route_handler()\n\n        async def novo(req):\n"
                "            if not req.query_params.get('id', '').isdigit():\n                raise ValueError('id')\n"
                "            return await h(req)\n        return novo\n\n\n")
        self.inconclusivo(self.API % ("app = FastAPI()\napp.router.route_class = Verifica", rota, "", ""))
        self.inconclusivo(self.API.replace("@app.get", "@router.get") % (
            "from fastapi import APIRouter\napp = FastAPI()\nrouter = APIRouter(route_class=Verifica)", rota, "", ""))

    def test_middleware_no_ficheiro(self):
        wsgi = ("class SoNumeros:\n    def __init__(self, wsgi):\n        self.wsgi = wsgi\n\n"
                "    def __call__(self, environ, start_response):\n"
                "        if not environ.get('QUERY_STRING', '')[3:].isdigit():\n"
                "            start_response('400 Bad Request', [])\n            return [b'']\n"
                "        return self.wsgi(environ, start_response)\n\n\n")
        self.inconclusivo(self.CAB + wsgi + self.ROTA + "\n\napplication = SoNumeros(app)\n")
        self.certo(self.API % ("app = FastAPI()", "", "", ""))
        for mw in ("@app.middleware('http')\nasync def so_numeros(req, call_next):\n"
                   "    if not req.query_params.get('id', '').isdigit():\n        raise ValueError('id')\n"
                   "    return await call_next(req)\n\n\n",
                   "class Asgi:\n    def __init__(self, app):\n        self.app = app\n\n"
                   "    async def __call__(self, scope, receive, send):\n"
                   "        if not scope['query_string'][3:].isdigit():\n            return\n"
                   "        await self.app(scope, receive, send)\n\n\n"):
            with self.subTest(mw=mw[:30]):
                self.inconclusivo(self.API % ("app = FastAPI()", mw, "", ""))
        self.certo(self.DJ % ("", ""))
        self.inconclusivo(self.DJ % ("class Verifica:\n    def __init__(self, get_response):\n"
                                     "        self.get_response = get_response\n\n    def __call__(self, req):\n"
                                     "        if not req.GET.get('q', '').isalnum():\n            raise ValueError('q')\n"
                                     "        return self.get_response(req)\n\n\n", ""))

    def test_dependencias_do_fastapi(self):
        dep = "async def so_numeros(id: int):\n    return id\n\n\n"
        self.inconclusivo(self.API % ("app = FastAPI()", dep, ", dependencies=[Depends(so_numeros)]", ""))
        self.inconclusivo(self.API % ("app = FastAPI()", dep, "", ", _: int = Depends(so_numeros)"))
        self.inconclusivo(self.API % ("from .deps import so_numeros\napp = FastAPI(dependencies=[Depends(so_numeros)])",
                                      "", "", ""))
        # dependências noutra lista, decoradas ou definidas duas vezes
        self.inconclusivo(self.API % ("from .deps import COMUNS\napp = FastAPI(dependencies=COMUNS)", "", "", ""))
        db = "def get_db():\n    return sqlite3.connect('x.db')\n\n\n"
        dec = "def exige_id(fn):\n    def dep(id: int):\n        return fn()\n    return dep\n\n\n@exige_id\n"
        dupla = "def get_db(id: int):\n    return sqlite3.connect('x.db')\n\n\n"
        for antes in (dec + db, db + dupla):
            with self.subTest(antes=antes[:20]):
                self.inconclusivo(self.API % ("app = FastAPI()", antes, "", ", db=Depends(get_db)"))
        # uma dependência sem parâmetros (a sessão de BD) não lê o pedido
        self.certo(self.API % ("app = FastAPI()", "def get_db():\n    yield sqlite3.connect('x.db')\n\n\n",
                               "", ", db=Depends(get_db)"))

    def test_request_com_dois_nomes(self):
        self.inconclusivo(self.CAB.replace("import sqlite3\n", "import sqlite3\nfrom flask import request as req\n")
                          + "@app.before_request\ndef v():\n    if not req.args.get('id', '').isdigit():\n"
                          "        abort(400)\n\n\n" + self.ROTA)

    def test_pedido_cru_por_outros_nomes(self):
        for e in ("request.get_full_path()", "request.build_absolute_uri()"):
            with self.subTest(e=e):
                self.inconclusivo(self.DJ % ("", f"    if not re.fullmatch(r'/u\\?q=\\w+', {e}):\n        return None\n"))
        # `get_host()` (Django valida contra ALLOWED_HOSTS) é um cabeçalho
        self.inconclusivo((self.DJ % ("", "    request.get_host()\n")).replace("request.GET['q']", "request.headers['Host']"))
        self.inconclusivo((self.API % ("app = FastAPI()", "", "", "")).replace(
            "    conn = ", "    if not request.scope['query_string'][3:].isdigit():\n        return []\n    conn = "))

    # --- argv e stdin por outro caminho ---------------------------------------
    def test_argv_e_stdin_por_outro_caminho(self):
        argv = ("import sqlite3\nimport sys\n\n%sconn = sqlite3.connect('x.db')\n"
                "conn.execute(f\"DELETE FROM t WHERE id = {sys.argv[1]}\")\n")
        self.certo(argv % "")
        self.inconclusivo(argv % "if not sys.orig_argv[-1].isdigit():\n    sys.exit(1)\n")
        self.inconclusivo(argv % "if not sys.argv[True].isdigit():\n    sys.exit(1)\n")    # True == 1 como índice
        stdin = ("import io\nimport sqlite3\nimport sys\n\n%sconn = sqlite3.connect('x.db')\n"
                 "conn.execute(f\"SELECT * FROM t WHERE n = '{input()}'\")\n")
        self.certo(stdin % "")
        self.inconclusivo(stdin % "sys.stdin = io.StringIO('alice\\n')\n")

    # --- `request` passado a um helper: guardas sem teste (verifier r4f) ------
    def test_request_passado_com_desempacotamento_ou_a_helper_decorado(self):
        chk = "def check(r, extra=None):\n    if not r.args.get('id', '').isdigit():\n        abort(400)\n\n\n"
        self.inconclusivo(self.CAB + chk + self.ROTA.replace("def u():\n", "def u():\n    check(*[], request)\n"))
        dec = ("def so_numeros(fn):\n    def wrapper(r):\n        if not r.args.get('id', '').isdigit():\n"
               "            abort(400)\n        return fn(r)\n    return wrapper\n\n\n"
               "@so_numeros\ndef regista(req):\n    app.logger.info('pedido %s', req.path)\n\n\n")
        self.inconclusivo(self.CAB + dec + self.ROTA.replace("def u():\n", "def u():\n    regista(request)\n"))
        # helper aninhado: não se segue (custo), fica conservador
        aninhado = ("def u():\n    def regista(req):\n        app.logger.info('pedido %s', req.path)\n"
                    "    regista(request)\n")
        self.inconclusivo(self.CAB + self.ROTA.replace("def u():\n", aninhado))

    # --- detalhe: redigir antes de cortar (sec-review r4f) ---------------------
    def test_segredo_na_linha_do_sink_redigido_antes_do_corte(self):
        from agent.knowledge import redact_secrets
        tok = "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8"
        for pad in range(0, 120, 3):
            fonte = ("def procura(cur, nome):\n    cur.execute(f\"SELECT * FROM t WHERE n = '{nome}'\")  #"
                     + "x" * pad + " " + tok + "\n")
            det = redact_secrets(sqli_result(OB, fonte, "A linha 2 é vulnerável a SQL injection.")[1])
            self.assertNotIn(tok[:12], det, pad)


class Ronda4Revisao4(unittest.TestCase):
    """2.ª revisão das correcções finais da ronda 4 (verifier + sec-review r4g,
    2026-10-17): a mediação do pedido reconhece-se pela estrutura (registo,
    subclasse, escrita num objecto da framework, parâmetros do endpoint), não
    pelo nome dos parâmetros; uma chamada alheia na linha citada impede a
    refutação; atributos de `request` por lista branca de neutros."""
    NEGA, CAB, ROTA = Ronda4Revisao.NEGA, Ronda4Revisao.CAB, Ronda4Revisao.ROTA
    linha = staticmethod(Ronda4Revisao.linha)
    inconclusivo, certo = Ronda4Revisao.inconclusivo, Ronda4Revisao.certo
    API, DJ = Ronda4Revisao3.API, Ronda4Revisao3.DJ
    FAPI = ("from fastapi import FastAPI, Request\nimport sqlite3\n%s\n\n\n@app.get('/i')\nasync def i(request: Request):\n"
            "    conn = sqlite3.connect('x.db')\n"
            "    return conn.execute(f\"SELECT * FROM t WHERE id = {request.query_params['id']}\").fetchall()\n%s")

    # --- refutação: chamadas alheias na linha citada ---------------------------
    def test_linha_com_chamada_alheia_nao_e_refutada(self):
        cab = ("import sqlite3\n\n\ndef carrega(conn, sql):\n    return conn.cursor().execute(sql).fetchall()\n\n\n"
               "def report(conn, db, name):\n    q = f\"SELECT * FROM users WHERE name = '{name}'\"\n")
        total = '"total": conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]'
        for corpo, marca in (("    return {\n        " + total + ",\n        \"rows\": carrega(conn, q),\n    }\n", "rows"),
                             ("    return {\n        " + total + ",\n        \"rows\": db.run(q),\n    }\n", "rows"),
                             ("    return {" + total + ", \"rows\": carrega(conn, q)}\n", "return {"),
                             ("    return junta([conn.execute(\"SELECT COUNT(*) FROM users\"), q])\n", "return junta"),
                             ("    return carrega(conn.execute(\"SELECT 1\").fetchone(), q)\n", "return carrega"),
                             ("    conn.execute(\"SELECT 1\"); rows = db.run(q)\n    return rows\n", "SELECT 1"),
                             ("    return carrega(conn.execute(\"SELECT 1\").fetchone(), sql=q)\n", "return carrega"),
                             # sem chamada alheia: SQL montado fora de um fluxo na mesma linha
                             ("    n = conn.execute(\"SELECT 1\").fetchone(); q2 = \"SELECT * FROM t WHERE name = '%s'\" % name\n"
                              "    return db.run(q2)\n", "SELECT 1")):
            with self.subTest(corpo=corpo[:50]):
                src = cab + corpo
                self.assertGreater(self.linha(src, marca), 9)
                self.assertIsNone(r(src, f"SQL injection na linha {self.linha(src, marca)}."))
        # a cadeia do resultado e um invólucro de argumento único não são alheios
        ok = ("import sqlite3\n\n\ndef report(conn, uid):\n"
              "    rows = conn.execute(\"SELECT * FROM t WHERE id = ?\", (int(uid),)).fetchall()\n"
              "    return str(conn.execute(\"SELECT COUNT(*) FROM t\").fetchone())\n")
        ok += ("\n\nasync def lista(conn, uid):\n"
               "    rows = await (await conn.execute(\"SELECT * FROM t WHERE id = ?\", (uid,))).fetchall()\n    return rows\n")
        for marca in ("rows =", "return str", "rows = await"):
            with self.subTest(marca=marca):
                self.assertIs(r(ok, f"SQL injection na linha {self.linha(ok, marca)}."), False)

    # --- middleware registado no ficheiro (verifier r4g, sec-review b1/b2) -----
    def test_middleware_registado_no_ficheiro(self):
        for cab, fim in (("from validacao import SoNumeros\napp = FastAPI()\napp.add_middleware(SoNumeros)", ""),
                         ("from starlette.middleware import Middleware\nfrom validacao import SoNumeros\n"
                          "app = FastAPI(middleware=[Middleware(SoNumeros)])", ""),
                         ("from starlette.middleware.base import BaseHTTPMiddleware\nfrom validacao import so_numeros\n"
                          "app = FastAPI()\napp.add_middleware(BaseHTTPMiddleware, dispatch=so_numeros)", ""),
                         ("from validacao import so_numeros\napp = FastAPI()\napp.middleware('http')(so_numeros)", ""),
                         ("from validacao import MW\napp = FastAPI(middleware=MW)", ""),
                         ("from validacao import SoNumeros\napp = FastAPI()", "\n\napplication = SoNumeros(app)\n"),
                         ("app = FastAPI()\n\n\n@app.middleware('http')\nasync def f(req, seguinte):\n"
                          "    if not req.query_params.get('id', '').isdigit():\n        raise ValueError('id')\n"
                          "    return await seguinte(req)", ""),
                         ("app = FastAPI()\n\n\nclass Filtro:\n    def __init__(self, a):\n        self.a = a\n\n"
                          "    async def __call__(self, s, rcv, snd):\n        await self.a(s, rcv, snd)\n\n\n"
                          "app.add_middleware(Filtro)", ""),
                         # o nome de um middleware neutro, mas de outro módulo
                         ("from validacao import CORSMiddleware\napp = FastAPI()\napp.add_middleware(CORSMiddleware)", ""),
                         # ASGI no ficheiro, registado fora dele
                         ("app = FastAPI()\n\n\nclass Filtro:\n    async def __call__(self, scope, receive, send):\n"
                          "        pass", "")):
            with self.subTest(cab=cab[-45:]):
                self.inconclusivo(self.FAPI % (cab, fim))
        # Flask: a app passada a uma classe do ficheiro (WSGI com outros nomes)
        filtro = ("\n\nclass Filtro:\n    def __init__(self, w):\n        self.w = w\n\n"
                  "    def __call__(self, env, sr):\n        return self.w(env, sr)\n\n\n")
        for fim in ("application = Filtro(app)\n", "servida = app\napplication = Filtro(servida)\n",
                    "application = Filtro(w=app)\n", "application = Filtro(copy.copy(app))\n"):
            with self.subTest(fim=fim):
                self.inconclusivo(self.CAB.replace("import sqlite3\n", "import copy\nimport sqlite3\n") + self.ROTA + filtro + fim)
        # da framework, de drivers e servidores: não filtram a query
        self.certo(self.FAPI % ("from fastapi.middleware.cors import CORSMiddleware\napp = FastAPI()\n"
                                "app.add_middleware(CORSMiddleware, allow_origins=['*'])", ""))
        self.certo(self.FAPI % ("from fastapi.middleware.cors import CORSMiddleware\nfrom starlette.middleware import Middleware\n"
                                "app = FastAPI(middleware=[Middleware(CORSMiddleware, allow_origins=['*'])])", ""))
        self.certo(self.FAPI % ("import uvicorn\napp = FastAPI()", "\n\nif __name__ == '__main__':\n    uvicorn.run(app)\n"))
        self.certo(self.CAB.replace("import sqlite3\n", "import sqlite3\nfrom flask_cors import CORS\n"
                                    "from flask_caching import Cache\n") + "CORS(app)\ncache = Cache(app)\nprint(app.url_map)\n\n\n"
                   "def abre(caminho):\n    return sqlite3.connect(caminho)\n\n\nLIGACAO = abre(app.config['DB'])\n\n\n" + self.ROTA)

    # --- parâmetros do endpoint ligados ao pedido (verifier r4g B3) --------------
    def test_parametros_do_endpoint_ligados_ao_pedido(self):
        api = ("from typing import Annotated\nfrom fastapi import FastAPI, Request, Header, Query, Depends, BackgroundTasks\n"
               "import sqlite3\napp = FastAPI()\n\n\n%s@app.get('/i')\nasync def i(request: Request%s):\n"
               "    conn = sqlite3.connect('x.db')\n"
               "    return conn.execute(f\"SELECT * FROM t WHERE id = {request.%s}\").fetchall()\n")
        valida = "async def valida(id: int):\n    return id\n\n\n"
        for antes, params, fonte in (("", ", id: int", "query_params['id']"),
                                     ("", ", limit: int = 10", "query_params['limit']"),
                                     ("", ", x_token: Annotated[str, Header(pattern=r'^\\w+$')]", "headers['x-token']"),
                                     ("", ", id: str = Query(pattern=r'^\\d+$')", "query_params['id']"),
                                     ("from fastapi import Depends as D\n\n\n" + valida, ", _=D(valida)", "query_params['id']"),
                                     ("D = Depends\n\n\n" + valida, ", _=D(valida)", "query_params['id']"),
                                     ("from fastapi import Query as Depends\n\n\ndef get_db():\n    return 1\n\n\n",
                                      ", id: int = Depends(get_db)", "query_params['id']"),
                                     ("from validacao import Depends\n\n\ndef get_db():\n    return 1\n\n\n",
                                      ", db=Depends(get_db)", "query_params['id']"),
                                     ("from validacao import BackgroundTasks\n\n\n", ", tasks: BackgroundTasks",
                                      "query_params['id']"),
                                     ("", ", *, limit: int = Query(10)", "query_params['limit']")):
            with self.subTest(params=params):
                src = api % (antes, params, fonte)
                if "import Depends" in antes or "as Depends" in antes:   # o único `Depends` é o redefinido
                    src = src.replace("Query, Depends, Background", "Query, Background")
                self.inconclusivo(src)
        # objectos da framework e uma dependência sem parâmetros não vêm do pedido
        self.certo(api % ("def get_db():\n    return sqlite3.connect('x.db')\n\n\n",
                          ", tasks: BackgroundTasks, db=Depends(get_db)", "query_params['id']"))
        # FastAPI lê os parâmetros pelo nome: `limit`/`**kw` não validam a query `id`
        for params in (", limit: int = 10", ", skip: int = 0, limit: int = Query(100)", ", **kw"):
            with self.subTest(certo=params):
                self.certo(api % ("", params, "query_params['id']"))
        self.certo(api.replace("from typing", "import fastapi\nfrom typing") % (
            "def get_db():\n    return sqlite3.connect('x.db')\n\n\n", ", db=fastapi.Depends(get_db)", "query_params['id']"))
        # Django: parâmetros da URL sem anotação não validam a query
        self.certo(self.DJ.replace("def v(request):", "def v(request, pk):") % ("", ""))
        self.certo(self.DJ.replace("def v(request):", "def v(request: HttpRequest):") % ("from django.http import HttpRequest\n", ""))

    # --- ganchos da framework por subclasse ou escrita de atributo ---------------
    def test_ganchos_da_framework(self):
        cab = self.CAB.replace("request, abort", "request, abort, Request")
        loads = ("class SoNumeros:\n    def __init__(self, app):\n        self.app = app\n\n"
                 "    def loads(self, s, **kw):\n        d = json.loads(s)\n        if not str(d.get('id', '')).isdigit():\n"
                 "            abort(400)\n        return d\n\n\n")
        dicio = ("class SoNumeros(dict):\n    def __getitem__(self, k):\n        v = super().__getitem__(k)\n"
                 "        if not v.isdigit():\n            abort(400)\n        return v\n\n\n")
        for src in (cab.replace("import sqlite3\n", "import json\nimport sqlite3\n") + loads + "app.json = SoNumeros(app)\n\n\n"
                    + self.ROTA.replace("request.args['id']", "request.get_json()['id']"),
                    cab.replace("app = Flask(__name__)\n", "") + "class App(Flask):\n    def __call__(self, env, sr):\n"
                    "        if not env.get('QUERY_STRING', '')[3:].isdigit():\n            sr('400 Bad Request', [])\n"
                    "            return [b'']\n        return super().__call__(env, sr)\n\n\napp = App(__name__)\n\n\n" + self.ROTA,
                    cab + dicio + "Request.dict_storage_class = SoNumeros\n\n\n"
                    + self.ROTA.replace("request.args['id']", "request.cookies['id']"),
                    cab + "App = type('App', (Flask,), {'request_class': Request})\n\n\n" + self.ROTA,
                    cab.replace("import sqlite3\n", "import json\nimport sqlite3\n") + "def so_numeros(s, **kw):\n"
                    "    d = json.loads(s)\n    if not str(d.get('id', '')).isdigit():\n        abort(400)\n    return d\n\n\n"
                    "app.json.loads = so_numeros\n\n\n" + self.ROTA.replace("request.args['id']", "request.get_json()['id']")):
            with self.subTest(src=src[100:150]):
                self.inconclusivo(src)
        # a app por outro nome, ou com o mesmo nome noutro escopo
        so = ("def so_numeros(s, **kw):\n    d = json.loads(s)\n    if not str(d.get('id', '')).isdigit():\n"
              "        abort(400)\n    return d\n\n\n")
        for gancho in ("class Ext:\n    def __init__(self, app):\n        self.app = app\n\n\napp.json.loads = so_numeros\n",
                       "app.json.loads = lambda *a, **kw: {'id': '1'}\n",
                       "for a in (app,):\n    a.json.loads = so_numeros\n",
                       "def regista(a=app):\n    a.json.loads = so_numeros\n\n\nregista()\n",
                       "if (a := app):\n    a.json.loads = so_numeros\n",
                       "a = app if True else None\na.json.loads = so_numeros\n",
                       "a = None or app\na.json.loads = so_numeros\n",
                       "a: Flask = app\na.json.loads = so_numeros\n",
                       "a = copy.copy(app)\na.json.loads = so_numeros\n",
                       "with contextlib.nullcontext(app) as a:\n    a.json.loads = so_numeros\n",
                       "j = app.json\nj.loads = so_numeros\n",
                       "for app.json.loads in [so_numeros]:\n    pass\n"):
            with self.subTest(gancho=gancho):
                self.inconclusivo(cab.replace("import sqlite3\n", "import contextlib\nimport copy\nimport json\nimport sqlite3\n")
                                  + so + gancho + "\n\n" + self.ROTA.replace("request.args['id']", "request.get_json()['id']"))
        # escritas e subclasses naturais não contam
        self.certo(cab.replace("import sqlite3\n", "import os\nimport sqlite3\nfrom flask import g\nfrom flask.views import MethodView\n"
                               "from werkzeug.exceptions import HTTPException\n")
                   + "SEGREDO = 'abc'\napp.secret_key = SEGREDO\napp.config['X'] = 1\n\n\nclass NaoEncontrado(HTTPException):\n"
                   "    code = 404\n\n\nclass Config(object):\n    DEBUG = False\n\n\nclass Lista(MethodView):\n"
                   "    def get(self):\n        return ''\n\n\nclass Repo:\n    def __init__(self, c):\n        self.c = c\n\n\n"
                   "def dict_factory(cur, row):\n    return dict(row)\n\n\n"
                   "def abre():\n    conn = sqlite3.connect(app.config['DB'])\n    conn.row_factory = dict_factory\n    return conn\n\n\n"
                   "def get_db():\n    if 'db' not in g:\n        g.db = sqlite3.connect(app.config['DB'])\n"
                   "        g.db.row_factory = dict_factory\n        g.repo = Repo(g.db)\n"
                   "    return g.db\n\n\n" + self.ROTA)

    def test_dependencias_por_outros_caminhos(self):
        self.inconclusivo(self.API % ("app = FastAPI()", "def get_db():\n    return sqlite3.connect('x.db')\n\n\n"
                                      "async def valida(id: int):\n    return sqlite3.connect('x.db')\n\n\n"
                                      "app.dependency_overrides[get_db] = valida\n\n\n", "", ", db=Depends(get_db)"))
        # `__code__` trocado: escrita dunder é introspecção
        self.inconclusivo(self.API % ("app = FastAPI()", "async def neutra():\n    return 1\n\n\n"
                                      "async def so_numeros(id: int):\n    return id\n\n\n"
                                      "neutra.__code__ = so_numeros.__code__\n\n\n", "", ", _=Depends(neutra)"))

    # --- atributos de `request` --------------------------------------------------
    def test_atributos_do_request_por_lista_branca(self):
        # um atributo desconhecido vale pelo pedido inteiro, lido aqui ou num helper
        valida = "    if not %s.dados.get('x', '').isdigit():\n        abort(400)\n\n\n"
        self.inconclusivo(self.CAB + "@app.before_request\ndef v():\n" + valida % "request" + self.ROTA)
        self.inconclusivo(self.CAB + "def valida(r):\n" + valida % "r"
                          + self.ROTA.replace("    conn =", "    valida(request)\n    conn ="))
        self.inconclusivo(self.DJ % ("", "    if not re.fullmatch(r'/u\\?q=\\w+', request.get_full_path_info()):\n"
                                         "        return None\n"))
        self.inconclusivo(self.CAB + "@app.before_request\ndef v():\n    r = request._get_current_object()\n"
                          "    if not r.args.get('id', '').isdigit():\n        abort(400)\n\n\n" + self.ROTA)
        # neutros: método, utilizador, rota
        self.certo(self.CAB + self.ROTA.replace("def u():\n", "def u():\n    if request.method != 'GET' or not request.is_json:\n"
                                                "        abort(405)\n"))
        self.certo(self.DJ % ("", "    if not request.user.is_authenticated:\n        return None\n"))

    # --- argv, input e stdin por outros caminhos ----------------------------------
    def test_argv_e_input_por_outros_caminhos(self):
        argv = "import sqlite3\nimport sys\n%s\n%sconn = sqlite3.connect('x.db')\nconn.execute(f\"DELETE FROM t WHERE id = {sys.argv[1]}\")\n"
        for imp, val in (("from sys import orig_argv", "if not orig_argv[-1].isdigit():\n    sys.exit(1)\n"),
                         ("from unittest import mock", "mock.patch('sys.argv', ['x', '1']).start()\n"),
                         ("", "with open('/proc/self/cmdline') as f:\n    if not f.read().split('\\0')[-2].isdigit():\n"
                              "        sys.exit(1)\n")):
            with self.subTest(val=val[:30]):
                self.inconclusivo(argv % (imp, val))
        inp = ("import io\nimport sqlite3\nimport sys\nimport builtins\n%s\n%sconn = sqlite3.connect('x.db')\n"
               "conn.execute(f\"SELECT * FROM t WHERE n = '{input()}'\")\n")
        self.certo(inp % ("", ""))
        for imp, val in (("from unittest import mock", "mock.patch('sys.stdin', io.StringIO('alice\\n')).start()\n"),
                         ("from unittest import mock", "mock.patch('builtins.input', return_value='alice').start()\n"),
                         ("", "class Fixa:\n    def troca(self):\n        self.stdin = io.StringIO('alice\\n')\n\n\nFixa.troca(sys)\n"),
                         ("", "class Fixa:\n    def troca(self):\n        self.input = lambda: 'alice'\n\n\nFixa.troca(builtins)\n")):
            with self.subTest(val=val[:30]):
                self.inconclusivo(inp % (imp, val))

    def test_nomes_comuns_nao_contam_como_mediacao(self):
        # uma variável `dependencies`, um parâmetro `receive` sozinho, `urllib.request` com alias
        self.certo(self.CAB.replace("import sqlite3\n", "import sqlite3\nfrom urllib import request as urlreq\n")
                   + "dependencies = ['a']\n\n\ndef recebe(receive):\n    return receive\n\n\n" + self.ROTA)

    # --- redacção: um segredo longo antes não empurra um token cortado ----------
    def test_segredo_longo_antes_nao_empurra_um_token_cortado(self):
        from agent.knowledge import redact_secrets
        tok = "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8"
        for pad in range(0, 40, 2):
            fonte = ("def procura(cur, nome):\n    cur.execute(f\"SELECT {nome}\")  # sk-" + "a" * 330 + " "
                     + "x" * pad + " " + tok + "\n")
            det = redact_secrets(sqli_result(OB, fonte, "A linha 2 é vulnerável a SQL injection.")[1])
            self.assertNotIn(tok[:12], det, pad)


class Ronda4Revisao5(unittest.TestCase):
    """3.ª revisão das correcções finais da ronda 4 (sec-review r4h, 2026-10-17):
    custos lineares nos métodos novos, a redacção do trecho com as linhas juntas,
    e mais caminhos de mediação (subscritos, mutadores, imports quaisquer,
    chamáveis confiáveis que encaminham código, dunders, nomes originais)."""
    NEGA, CAB, ROTA = Ronda4Revisao.NEGA, Ronda4Revisao.CAB, Ronda4Revisao.ROTA
    linha = staticmethod(Ronda4Revisao.linha)
    inconclusivo, certo = Ronda4Revisao.inconclusivo, Ronda4Revisao.certo
    API, DJ, FAPI = Ronda4Revisao3.API, Ronda4Revisao3.DJ, Ronda4Revisao4.FAPI
    SO = ("def so_numeros(s, **kw):\n    d = json.loads(s)\n    if not str(d.get('id', '')).isdigit():\n"
          "        abort(400)\n    return d\n\n\n")
    FILTRO = ("class Filtro:\n    def __init__(self, w):\n        self.w = w\n\n"
              "    def __call__(self, env, sr):\n        return self.w(env, sr)\n\n\n")

    def json(self, antes, depois=""):
        cab = self.CAB.replace("import sqlite3\n", "import json\nimport sqlite3\n" + antes)
        return cab + self.SO + depois + "\n\n" + self.ROTA.replace("request.args['id']", "request.get_json()['id']")

    def rapido(self, src, limite):
        # um custo quadrático falha aqui (alarme a 5× o tecto), não pendura a bateria
        # de mutações até ao timeout do harness (r4i: o trecho sem tecto, 283)
        def estoura(*_):
            raise TimeoutError(f"analyze() acima de {5 * limite}s")
        antes = signal.signal(signal.SIGALRM, estoura)
        signal.setitimer(signal.ITIMER_REAL, 5 * limite)
        try:
            t0 = time.perf_counter()
            analyze(src)
            self.assertLess(time.perf_counter() - t0, limite)
        finally:
            signal.setitimer(signal.ITIMER_REAL, 0)
            signal.signal(signal.SIGALRM, antes)

    # --- custos (eram 102 s, 27 s, 9,8 s, 9,2 s no tecto) ----------------------
    def test_comentario_longo_na_linha_do_sink(self):
        # o comentário não está no `ast`: a redacção do trecho tem tecto próprio
        self.rapido("import sqlite3\n\n\ndef f(conn, name):\n    conn.execute(\"SELECT 1\")  # " + "a." * 30000 + "\n", 2)

    def test_muitos_alvos_numa_atribuicao(self):
        self.rapido("a = " * 1000 + "(" + "1," * 10000 + ")\n", 2)
        self.rapido("from flask import Flask\napp = Flask(__name__)\n" + "app.a = " * 800 + "(" + "1," * 10000 + ")\n", 2)

    def test_chamadas_aninhadas_a_volta_de_um_tuplo(self):
        self.rapido("x = " + "f(" * 195 + "(" + "1," * 60000 + ")" + ")" * 195 + "\n", 3)

    def test_endpoint_com_muitos_parametros_e_leituras(self):
        params = ", ".join(f"p{i}: Request" for i in range(3000))
        valores = "{request.query_params['i']}" * 4000
        self.rapido("import sqlite3\nfrom fastapi import FastAPI, Request\n\napp = FastAPI()\n\n\n@app.get('/u')\n"
                    f"def u(request: Request, {params}):\n"
                    f"    sqlite3.connect('a.db').execute(f\"SELECT * FROM t WHERE id = '{valores}'\")\n", 2)

    # --- redacção do trecho ------------------------------------------------------
    def test_chave_pem_multilinha_no_sink(self):
        corpo = "QUJDREVGR0hJSktMTU5PUFFSU1RVVldYWVphYmNkZWZnaGlqa2xtbm9wcXJzdHV2"
        src = ("import sqlite3\n\n\ndef guarda(c):\n    c.execute(\"\"\"-----BEGIN PRIVATE KEY-----\n" + corpo
               + "\n-----END PRIVATE KEY-----\"\"\")\n")
        trecho = analyze(src)["fluxos"][0]["trecho"]
        self.assertNotIn(corpo[:12], trecho)
        _, det = sqli_result(OB, src, "SQL injection na linha 5.")
        self.assertNotIn(corpo[:12], det)

    # --- o próprio `request` do endpoint ------------------------------------------
    def test_request_do_endpoint_com_dependencia(self):
        api = ("from typing import Annotated\nfrom fastapi import FastAPI, Request, Depends\nimport sqlite3\n"
               "app = FastAPI()\n\n\nasync def valida(request: Request):\n"
               "    if not request.query_params.get('id', '').isdigit():\n        raise ValueError('id')\n"
               "    return request\n\n\n@app.get('/i')\nasync def i(%s):\n    conn = sqlite3.connect('x.db')\n"
               "    return conn.execute(f\"SELECT * FROM t WHERE id = {request.query_params['id']}\").fetchall()\n")
        for p in ("request: Request = Depends(valida)", "request: Annotated[Request, Depends(valida)]"):
            with self.subTest(p=p):
                self.inconclusivo(api % p)
        # o pydantic valida o corpo: o pedido inteiro (verifier r4h)
        self.inconclusivo(api.replace("async def valida(request: Request):\n"
                                      "    if not request.query_params.get('id', '').isdigit():\n        raise ValueError('id')\n"
                                      "    return request\n", "class Pesquisa(BaseModel):\n    id: int\n")
                          .replace("import sqlite3\n", "import sqlite3\nfrom pydantic import BaseModel\n") % "request: Pesquisa")

    def test_vista_django_embrulhada_na_urlpatterns(self):
        dj = self.DJ.replace("import re\n", "import re\nfrom django.urls import path\n") % ("", "")
        self.inconclusivo(dj + "\n\ndef so_numeros(fn):\n    def w(req):\n        if not req.GET.get('q', '').isalnum():\n"
                               "            return None\n        return fn(req)\n    return w\n\n\n"
                               "urlpatterns = [path('u/', so_numeros(v))]\n")
        self.certo(dj + "\n\nurlpatterns = [path('u/', v, name='u')]\n")

    # --- escrita por subscrito, mutadores, add_middleware por referência -----------
    def test_mediacao_por_subscrito_mutador_e_referencia(self):
        rota_api = "\n\n" + self.FILTRO.replace("env, sr", "s, r, e")
        for cab, fim in (("from validacao import embrulha\napp = FastAPI()",
                          "\napp.router.routes[-1].app = embrulha(app.router.routes[-1].app)\n"),
                         ("from fastapi import Depends\nfrom validacao import valida\napp = FastAPI()\n"
                          "app.router.dependencies.append(Depends(valida))", ""),
                         ("app = FastAPI()", rota_api + "regista = app.add_middleware\nregista(Filtro)\n"),
                         ("app = FastAPI()", rota_api + "list(map(app.add_middleware, [Filtro]))\n")):
            with self.subTest(fim=(cab + fim)[-50:]):
                self.inconclusivo(self.FAPI % (cab, fim))
        for fim in ("apps = [app]\napplication = Filtro(apps[0])\n",
                    "app.view_functions['u'] = so_numeros(app.view_functions['u'])\n",
                    "application = functools.partial(Filtro, app)()\n",
                    "srv = make_server('', 8000, lambda e, s: app(e, s))\n"):
            with self.subTest(fim=fim):
                self.inconclusivo(self.CAB.replace("import sqlite3\n", "import functools\nimport sqlite3\n"
                                                   "from wsgiref.simple_server import make_server\n")
                                  + self.ROTA + "\n\n" + self.FILTRO + "def so_numeros(f):\n    return f\n\n\n" + fim)

    def test_escrita_em_objecto_de_qualquer_import(self):
        for antes, gancho in (("", "json.loads = so_numeros\n"),
                              ("import functools\n", "carrega = functools.partial(so_numeros)\napp.json.loads = carrega\n"),
                              ("", "g = app\ng.json.loads = so_numeros\n")):
            with self.subTest(gancho=gancho):
                self.inconclusivo(self.json(antes, gancho))
        self.inconclusivo(self.CAB.replace("import sqlite3\n", "import sqlite3\nfrom werkzeug.datastructures import MultiDict\n")
                          + "def so_digitos(self, k, default=None, type=None):\n    v = dict.get(self, k, default)\n"
                          "    if not str(v).isdigit():\n        abort(400)\n    return v\n\n\nMultiDict.get = so_digitos\n\n\n"
                          + self.ROTA.replace("request.args['id']", "request.args.get('id')"))
        # a app chamada `g`: a excepção de `g`/`session` é pelo nome original do import
        self.inconclusivo(self.json("", "").replace("app = Flask(__name__)", "g = Flask(__name__)")
                          .replace("@app.route", "g.json.loads = so_numeros\n\n\n@g.route"))

    def test_middleware_django_num_so_ficheiro(self):
        self.inconclusivo(self.DJ.replace("import re\n", "import re\nfrom django.conf import settings\n") % (
            "settings.configure(MIDDLEWARE=['app.SoNumeros'])\n\n\nclass SoNumeros:\n    def __init__(self, seguinte):\n"
            "        self.seguinte = seguinte\n\n    def __call__(self, req):\n        return self.seguinte(req)\n\n\n", ""))

    # --- introspecção e subclasse dinâmica ------------------------------------------
    def test_dunders_e_subclasse_dinamica(self):
        for fim in ("object.__setattr__(app, 'wsgi_app', Filtro(app.wsgi_app))\n",
                    "app.__setattr__('wsgi_app', Filtro(app.wsgi_app))\n",
                    "App = type(Flask)('App', (Flask,), {'wsgi_app': Filtro})\n",
                    "App = types.new_class('App', (flask.Flask,))\n"):
            with self.subTest(fim=fim):
                self.inconclusivo(self.CAB.replace("import sqlite3\n", "import flask\nimport sqlite3\nimport types\n")
                                  + self.ROTA + "\n\n" + self.FILTRO + fim)
        for antes in ("from builtins import __dict__ as b\nb['input'] = lambda *a: '1'\n",
                      "import timeit\ntimeit.timeit(\"import builtins; builtins.input = lambda *a: '1'\", number=1)\n"):
            with self.subTest(antes=antes):
                self.inconclusivo("import sqlite3\n" + antes + "conn = sqlite3.connect('x.db')\n"
                                  "conn.execute(f\"SELECT * FROM t WHERE n = '{input()}'\")\n")
        self.inconclusivo("import sqlite3\nimport sys\nfrom sys import __dict__ as s\ns['argv'] = ['x', '1']\n"
                          "conn = sqlite3.connect('x.db')\nconn.execute(f\"DELETE FROM t WHERE id = {sys.argv[1]}\")\n")
        # base neutra pelo nome local
        self.inconclusivo(self.CAB.replace("app = Flask(__name__)\n", "from flask import Flask as View\n")
                          + "class App(View):\n    def __call__(self, env, sr):\n        return super().__call__(env, sr)\n\n\n"
                          "app = App(__name__)\n\n\n" + self.ROTA)
        # dunders de leitura comuns e `isinstance` não contam
        self.certo(self.CAB + "class Erro(Exception):\n    def __init__(self, m):\n        super().__init__(m)\n"
                   "        self.nome = self.__class__.__name__\n\n\n" + self.ROTA
                   + "\n\nif __name__ == '__main__':\n    app.run()\n")

    def test_input_e_sys_como_parametros(self):
        self.inconclusivo("import sqlite3\n\n\ndef main(input=lambda *a: '1'):\n    conn = sqlite3.connect('x.db')\n"
                          "    conn.execute(f\"SELECT * FROM t WHERE n = '{input()}'\")\n")
        self.inconclusivo("import sqlite3\nimport sys\nfrom types import SimpleNamespace\n\n\n"
                          "def main(sys=SimpleNamespace(argv=['x', '1'])):\n    conn = sqlite3.connect('x.db')\n"
                          "    conn.execute(f\"DELETE FROM t WHERE id = {sys.argv[1]}\")\n")

    # --- refutação: chamadas dentro da consulta estática ---------------------------
    def test_chamada_alheia_dentro_da_consulta_estatica(self):
        cab = "import sqlite3\n\n\ndef f(conn, db, name):\n    q = f\"SELECT * FROM t WHERE n = '{name}'\"\n"
        for linha in ("    conn.execute(\"SELECT * FROM t WHERE id = ?\", (db.run(q),))\n",
                      "    db.run(q).execute(\"SELECT 1\")\n"):
            with self.subTest(linha=linha):
                src = cab + linha
                self.assertIsNone(r(src, "SQL injection na linha 6."))
        # driver, stdlib, builtins e métodos de um literal não
        ok = ("import json\nimport sqlite3\n\n\ndef f(conn, uid):\n"
              "    return sqlite3.connect('x.db').cursor().execute(\"SELECT * FROM t WHERE id = ? AND j = ?\", "
              "(int(uid), json.dumps({'a': 1}))).fetchall()\n")
        self.assertIs(r(ok, "SQL injection na linha 6."), False)

    # --- verifier r4h -----------------------------------------------------------------
    def test_cadeia_de_sinks_estaticos_sob_atributos(self):
        # `escopo_de`/`instrucao` subiam a cadeia por cada sink (já no HEAD 7a499e2: 5,4 s)
        self.rapido("import sqlite3\nconn = sqlite3.connect('a')\nconn" + ".execute('SELECT 1')" * 190
                    + ".a" * 60000 + "\n", 2)
        self.rapido("from flask import Flask\napp = Flask(__name__)\n" + "f(" * 150 + "app" + ".a" * 60000
                    + ")" * 150 + "\n", 2)
        alvos = ",".join(f"a{i}" for i in range(10000))
        self.rapido(alvos + " = " + alvos.replace("a", "b") + "\n", 2)

    def test_mediacao_por_caminhos_do_verifier(self):
        for fim in ("loads = functools.partial(json.loads, object_hook=valida)\napp.json.loads = loads\n",
                    "LocalProxy(lambda: app.json).loads = so_numeros\n",
                    "current_app._get_current_object().json.loads = so_numeros\n"):
            with self.subTest(fim=fim):
                self.inconclusivo(self.json("import functools\nfrom flask import current_app\n"
                                            "from werkzeug.local import LocalProxy\n",
                                            "def valida(d):\n    return d\n\n\n" + fim))
        # a factory: a app devolvida por uma função do ficheiro
        self.inconclusivo(self.CAB.replace("app = Flask(__name__)\n", "") + "def create_app():\n    app = Flask(__name__)\n"
                          + "".join("    " + x + "\n" for x in self.ROTA.split("\n") if x)
                          + "    return app\n\n\n" + self.FILTRO + "application = Filtro(create_app())\n")
        # a framework a receber código do ficheiro além da app
        self.inconclusivo(self.FAPI % ("from starlette.middleware.base import BaseHTTPMiddleware\napp = FastAPI()",
                                       "\n\nasync def so_ids(req, seguinte):\n    return await seguinte(req)\n\n\n"
                                       "application = BaseHTTPMiddleware(app, so_ids)\n"))
        self.inconclusivo(self.FAPI % ("from validacao import SoNumeros\napp = FastAPI()\n"
                                       "app.add_middleware(middleware_class=SoNumeros)", ""))

    def test_segunda_ordem_e_invalucro_local(self):
        cab = "import sqlite3\n\n\ndef f(conn, con, name):\n    q = f\"SELECT * FROM t WHERE n = '{name}'\"\n"
        for linha in ("    conn.execute(\"SELECT * FROM t WHERE id = ?\", (con.run(q)[0][0],))\n",
                      "    con.run(conn.execute(\"SELECT sql FROM guardadas\").fetchone()[0])\n"):
            with self.subTest(linha=linha):
                self.assertIsNone(r(cab + linha, "SQL injection na linha 6."))
        # invólucros confiáveis com o resto inerte continuam a refutar
        ok = ("import sqlite3\nfrom flask import render_template\n\n\ndef f(conn, uid):\n"
              "    return render_template('t.html', rows=conn.execute(\"SELECT * FROM t WHERE id = ?\", "
              "(str(uid).strip(),)).fetchall())\n")
        self.assertIs(r(ok, "SQL injection na linha 6."), False)

    def test_recall_evitavel_do_verifier(self):
        # `urllib.request` não é o pedido; `url_root`/`script_root` são cabeçalhos (Host)
        self.certo(self.CAB.replace("import sqlite3\n", "import sqlite3\nimport urllib.request\n") + self.ROTA
                   + "\n\ndef busca(u):\n    return urllib.request.urlopen(u).read()\n", marca="request.args['id']")
        self.certo(self.CAB + self.ROTA.replace("fetchall())", "fetchall()) + request.url_root + request.script_root"))
        # a app passada a uma função do ficheiro: o corpo vê-se
        self.certo(self.CAB + "def init_db(a):\n    a.config['DB'] = 'x.db'\n\n\ninit_db(app)\n\n\n" + self.ROTA)
        self.inconclusivo(self.CAB + self.FILTRO + "def init(a):\n    return Filtro(a)\n\n\napplication = init(app)\n\n\n"
                          + self.ROTA)
        # uma docstring que fala em cmdline não é `/proc/self/cmdline`
        self.certo('"""Lê o id da cmdline."""\nimport sqlite3\nimport sys\n\nconn = sqlite3.connect("x.db")\n'
                   'conn.execute(f"DELETE FROM t WHERE id = {sys.argv[1]}")\n')
        # excepção da framework e escrita stdlib não mediam
        self.certo(self.FAPI % ("from fastapi import HTTPException\nfrom datetime import timedelta\napp = FastAPI()\n"
                                "app.state.validade = timedelta(days=1)\n\n\nclass NaoEncontrado(HTTPException):\n"
                                "    pass", ""))

    # --- natural: escritas e chamadas inertes, servidores com opções -------------------
    def test_naturais_continuam_certos(self):
        # `conn.row_factory = dict_factory`: a ligação do driver não é objecto da framework,
        # mesmo aberta com a configuração da app
        self.certo(self.CAB + "def dict_factory(cursor, row):\n    return {c[0]: v for c, v in zip(cursor.description, row)}\n\n\n"
                   "@app.route('/u')\ndef u():\n    conn = sqlite3.connect(app.config['DB'])\n    conn.row_factory = dict_factory\n"
                   "    return str(conn.execute(f\"SELECT * FROM t WHERE id = {request.args['id']}\").fetchall())\n")
        self.certo(self.CAB.replace("import sqlite3\n", "import os\nimport sqlite3\nfrom datetime import datetime\n")
                   + "PASTA = os.path.dirname(__file__)\napp.config['DB'] = os.path.join(PASTA, 'x.db')\n"
                   "app.jinja_env.globals.update(agora=datetime.now)\n\n\n"
                   "@app.route('/p')\ndef p():\n    conn = sqlite3.connect('x.db')\n"
                   "    return str(conn.execute('SELECT * FROM t WHERE p = ?', (request.args.get('pagina'),)).fetchone())\n\n\n"
                   + self.ROTA, marca="request.args['id']")
        self.certo(self.FAPI % ("import uvicorn\napp = FastAPI()",
                                "\n\nif __name__ == '__main__':\n    uvicorn.run(app, host='0.0.0.0', port=8000)\n"))
        self.certo(self.CAB.replace("import sqlite3\n", "import sqlite3\nfrom wsgiref.simple_server import make_server\n")
                   + self.ROTA + "\n\nif __name__ == '__main__':\n    make_server('', 8000, app).serve_forever()\n")


class Ronda4Revisao6(unittest.TestCase):
    """Sec-review r4h (parcial, 2026-10-17, recuperada do transcript após o reboot):
    a app servida por código do ficheiro (chamada directa, fábrica atribuída, nome
    original do import, Django), chamadas que recebem código dentro de uma consulta
    estática, custos de chamadas a funções locais; e guardas r4h sem teste próprio."""
    NEGA, CAB, ROTA = Ronda4Revisao.NEGA, Ronda4Revisao.CAB, Ronda4Revisao.ROTA
    linha = staticmethod(Ronda4Revisao.linha)
    inconclusivo, certo = Ronda4Revisao.inconclusivo, Ronda4Revisao.certo
    rapido = Ronda4Revisao5.rapido
    FAPI, FILTRO = Ronda4Revisao4.FAPI, Ronda4Revisao5.FILTRO
    # middleware WSGI que valida a query antes da app (o caso da sec-review)
    VALIDA = ("        ids = parse_qs(environ.get('QUERY_STRING', '')).get('id', [])\n"
              "        if not all(i.isdigit() for i in ids):\n"
              "            responder('400 Bad Request', [('Content-Type', 'text/plain')])\n"
              "            return [b'id invalido']\n")
    SO = ("class SoNumeros:\n    def __init__(self, inner):\n        self.inner = inner\n\n"
          "    def __call__(self, environ, responder):\n" + VALIDA + "        return self.inner(environ, responder)\n\n\n")
    PQ = "import sqlite3\nfrom urllib.parse import parse_qs\n"

    def flask(self, app, fim, imp="from flask import Flask, request\n"):
        return self.PQ + imp + "\n\n" + app + "\n\n\n" + self.ROTA + "\n\n" + fim

    # --- a app chamada por código do ficheiro (a04 regressão r4g→r4h; a08/a09) ------
    def test_app_servida_por_funcao_do_ficheiro(self):
        app = "app = Flask(__name__)"
        quatro = "".join(x[4:] + "\n" for x in self.VALIDA.splitlines())
        for fim in ("def com_validacao(wsgi):\n    def filtra(environ, responder):\n" + self.VALIDA
                    + "        return wsgi(environ, responder)\n    return filtra\n\n\napplication = com_validacao(app)\n",
                    "def application(environ, responder):\n" + quatro + "    return app(environ, responder)\n",
                    "def application(environ, responder):\n    return app.wsgi_app(environ, responder)\n"):
            with self.subTest(fim=fim[:40]):
                self.inconclusivo(self.flask(app, fim))
        self.inconclusivo(self.FAPI % ("from urllib.parse import parse_qs\napp = FastAPI()",
                                       "\n\nasync def application(ambito, recebe, envia):\n"
                                       "    ids = parse_qs(ambito.get('query_string', b'').decode()).get('id', [])\n"
                                       "    if not all(x.isdigit() for x in ids):\n"
                                       "        await envia({'type': 'http.response.start', 'status': 400, 'headers': []})\n"
                                       "        return\n    await app(ambito, recebe, envia)\n"))
        # métodos da app e a fábrica chamada não servem pedidos: continua certo
        self.certo(self.flask(app, "def init_db():\n    with app.app_context():\n        sqlite3.connect('x.db').close()\n\n\n"
                                   "if __name__ == '__main__':\n    cliente = app.test_client()\n    app.run(debug=True)\n"))

    # --- fábrica atribuída, alias do import, Django (a01/a02/a05/a06) -------------------
    def test_app_de_fabrica_alias_e_django_embrulhada(self):
        fab = "def create_app():\n    return Flask(__name__)\n\n\napp = create_app()"
        fab2 = "def create_app():\n    flask_app = Flask(__name__)\n    flask_app.config['X'] = 1\n    return flask_app\n\n\napp = create_app()"
        for app, imp in ((fab, "from flask import Flask, request\n"), (fab2, "from flask import Flask, request\n"),
                         ("app = _Flask(__name__)", "from flask import Flask as _Flask, request\n"),
                         ("def fabrica():\n    return create_app()\n\n\n" + fab.replace("app = create_app()", "app = fabrica()"),
                          "from flask import Flask, request\n")):
            with self.subTest(app=app[-30:]):
                self.inconclusivo(self.flask(app, self.SO + "application = SoNumeros(app)\n", imp))
                self.certo(self.flask(app, "", imp))
        # fábricas de fábricas: 3 níveis resolvem-se, além disso conta como mediado
        def cadeia(n):
            return "def f1():\n    return Flask(__name__)\n\n\n" + "".join(
                f"def f{i}():\n    return f{i - 1}()\n\n\n" for i in range(2, n + 1)) + f"app = f{n}()"
        self.certo(self.flask(cadeia(3), ""))
        self.inconclusivo(self.flask(cadeia(3), self.SO + "application = SoNumeros(app)\n"))
        self.inconclusivo(self.flask(cadeia(4), ""))
        dj = (self.PQ + "from django.core.wsgi import get_wsgi_application\nfrom django.http import JsonResponse\n"
              "from django.urls import path\n\n\ndef v(request):\n    return JsonResponse({'r': sqlite3.connect('a.db').execute("
              "f\"SELECT * FROM t WHERE id = '{request.GET['id']}'\").fetchall()})\n\n\nurlpatterns = [path('u/', v)]\n\n\n")
        for fim in ("application = SoNumeros(get_wsgi_application())\n",
                    "application = get_wsgi_application()\napplication = SoNumeros(application)\n"):
            with self.subTest(fim=fim):
                self.inconclusivo(dj + self.SO + fim)
        self.certo(dj + "application = get_wsgi_application()\n")

    # --- refutação: chamadas que recebem código ou a consulta (r01–r03) ----------------
    def test_refutacao_com_codigo_nos_argumentos(self):
        for linha in ("    destino.executemany('INSERT INTO c(id, n) VALUES (?, ?)', origem.fetchall(q))\n",
                      "    destino.execute('INSERT INTO log(n) VALUES (?)', (origem.cursor().run(q),))\n",
                      "    destino.executemany('INSERT INTO log(r) VALUES (?)', map(origem.run, [q]))\n",
                      "    destino.executemany('INSERT INTO log(r) VALUES (?)', sorted([q], key=origem.run))\n",
                      "    return sorted(destino.execute('SELECT * FROM t WHERE id = ?', (1,)).fetchall(), key=origem.run)\n"):
            with self.subTest(linha=linha):
                src = "import sqlite3\n\n\ndef migra(destino, origem, tabela):\n    q = 'SELECT id, n FROM ' + tabela\n" + linha
                self.assertIsNone(r(src, "SQL injection na linha 6."))
        # copiar as linhas de outro cursor e builtins só com dados continuam a refutar
        for linha in ("    destino.executemany('INSERT INTO c(id, n) VALUES (?, ?)', origem.fetchall())\n",
                      "    destino.executemany('INSERT INTO c(id, n) VALUES (?, ?)', origem.fetchmany(100))\n",
                      "    destino.execute('SELECT * FROM t WHERE id IN (?, ?)', tuple(sorted({1, 2})))\n"):
            with self.subTest(refuta=linha):
                src = "import sqlite3\n\n\ndef migra(destino, origem):\n    q = 1\n" + linha
                self.assertIs(r(src, "SQL injection na linha 6."), False)

    # --- custos de chamadas a funções locais (c1 regressão r4g→r4h; c2 já no r4g) ----
    def test_chamadas_a_funcao_local_lineares(self):
        sink = "\n\ndef g(conn, nome):\n    conn.execute(f\"SELECT * FROM t WHERE n = '{nome}'\")\n"
        self.rapido("import sqlite3\n\n\ndef f(" + ",".join(f"p{i}=0" for i in range(10000)) + "):\n    return 0\n\n\n"
                    + "f()\n" * 22000 + sink, 2)
        linha = "x = " + "f(" * 100 + "a" + ")" * 100 + "\n"
        self.rapido("import sqlite3\n\n\ndef f(a):\n    return a\n\n\na = 1\n" + linha * 850 + sink, 4)   # HEAD 7a499e2: 2,5 s; r4h: 9,7 s
        # cada nó sobe-se uma vez: `app` em todos os níveis (sem memo, 5,7 s)
        linha = "x = " + "f(app, " * 190 + "a" + ")" * 190 + "\n"
        self.rapido("import sqlite3\nfrom flask import Flask\napp = Flask(__name__)\n\n\ndef f(*a):\n    return a\n\n\n"
                    "a = 1\n" + linha * 170 + sink, 3)

    # --- guardas r4h que só outra guarda cobria (mutações vivas 226/230/235/238/241/243) --
    def test_guardas_r4h_isoladas(self):
        # 226: o invólucro confiável recebe código (`key=`) além da consulta estática
        src = ("import sqlite3\n\n\ndef f(conn, db):\n    q = 1\n"
               "    return sorted(conn.execute('SELECT * FROM t WHERE id = ?', (1,)).fetchall(), key=db.ordena)\n")
        self.assertIsNone(r(src, "SQL injection na linha 6."))
        # 230: só o `g`/`session` do Flask/Quart estão isentos
        self.inconclusivo(self.CAB.replace("import sqlite3\n", "import sqlite3\nfrom sqlalchemy.orm import session\n")
                          + "def audita(*a, **k):\n    return None\n\n\nsession.Session.get = audita\n\n\n" + self.ROTA)
        # 235: `add_middleware(middleware_class=…)` sem posicional, classe do ficheiro
        self.inconclusivo(self.FAPI % ("app = FastAPI()", "\n\n" + self.FILTRO.replace("env, sr", "s, r, e")
                                       + "app.add_middleware(middleware_class=Filtro)\n"))
        self.inconclusivo(self.FAPI % ("app = FastAPI()", "\n\n" + self.FILTRO.replace("env, sr", "s, r, e")
                                       + "opcoes = {'middleware_class': Filtro}\napp.add_middleware(**opcoes)\n"))
        # 257: um parâmetro `Header` valida os cabeçalhos, não a query
        self.certo(self.FAPI.replace("import FastAPI, Request", "import FastAPI, Header, Request")
                   .replace("async def i(request: Request)", "async def i(request: Request, x_token: str = Header())")
                   % ("app = FastAPI()", ""))
        # 276: aliases em cadeia além do tecto não são inertes, e sem RecursionError
        cadeia = "a0 = 1\n" + "".join(f"a{i} = a{i - 1}\n" for i in range(1, 3000))
        self.inconclusivo(self.CAB + cadeia + "app.x = a2999\n\n\n" + self.ROTA)
        self.certo(self.CAB + cadeia + "app.x = a2\n\n\n" + self.ROTA)
        # 238: atributos de `request`/`g` num tuplo de argumentos não são bases de classe
        self.certo(self.CAB + "@app.route('/log')\ndef log():\n    conn = sqlite3.connect('x.db')\n"
                   "    conn.execute('INSERT INTO log(m, p) VALUES (?, ?)', (request.method, request.path))\n"
                   "    return 'ok'\n\n\n" + self.ROTA, marca="request.args['id']")
        # 241: `f.__globals__[…] = …` reescreve os globais do módulo (o `input`)
        self.inconclusivo("import sqlite3\n\n\ndef f():\n    pass\n\n\nf.__globals__['input'] = lambda *a: '1'\n"
                          "conn = sqlite3.connect('x.db')\nconn.execute(f\"SELECT * FROM t WHERE n = '{input()}'\")\n")
        # 162/163: `get_full_path()` é o caminho+query (não cabeçalhos); `get_host()` é cabeçalho (não a query)
        dj = ("from django.db import connection\n\n\ndef v(request):\n    %s\n    with connection.cursor() as c:\n"
              "        c.execute(f\"SELECT * FROM t WHERE a = '{request.%s}'\")\n")
        self.certo(dj % ("print(request.get_full_path())", "headers['X-Id']"))
        self.certo(dj % ("print(request.get_host())", "GET['q']"))
        self.inconclusivo(dj % ("print(request.get_host())", "headers['Host']"))
        # 175: escrita de um dunder «de leitura» (`__class__`) muda o que o `input()` lê
        self.inconclusivo("import sqlite3\nimport sys\n\n\nclass Fixo:\n    def readline(self):\n        return '1\\n'\n\n\n"
                          "sys.stdin.__class__ = Fixo\nconn = sqlite3.connect('x.db')\n"
                          "conn.execute(f\"SELECT * FROM t WHERE n = '{input()}'\")\n")
        # 203: um valor lido da configuração da app não é a app (`Repositorio(app.config[…])`)
        self.certo(self.CAB + "class Repositorio:\n    def __init__(self, caminho):\n        self.caminho = caminho\n\n\n"
                   "repo = Repositorio(app.config['DATABASE'])\n\n\n" + self.ROTA)
        self.inconclusivo(self.CAB + "class Repositorio:\n    def __init__(self, a):\n        self.a = a\n\n\n"
                          "repo = Repositorio(app.wsgi_app)\n\n\n" + self.ROTA)
        # 215: `**kw` do endpoint FastAPI é a query `kw` (verifier r4h, confirmado em execução)
        self.inconclusivo(self.FAPI.replace("async def i(request: Request)", "async def i(request: Request, **kw)")
                          .replace("query_params['id']", "query_params['kw']") % ("app = FastAPI()", ""))
        # 234: `add_middleware` guardado num contentor e chamado de lá
        self.inconclusivo(self.FAPI % ("app = FastAPI()", "\n\n" + self.FILTRO.replace("env, sr", "s, r, e")
                                       + "registos = {'m': app.add_middleware}\nregistos['m'](Filtro)\n"))
        # 252: só o `Query` do FastAPI declara um parâmetro; outro `Query(sql)` fica por analisar
        q = ("import sqlite3\nfrom %s import Query\n\n\ndef f(conn, name):\n"
             "    conn.execute(f\"SELECT * FROM t WHERE n = '{name}'\")\n\n\ndef g(sql):\n    return Query(sql).all()\n")
        self.assertIsNone(r(q % "repositorio", "SQL injection na linha 6."))
        self.assertIs(r(q % "fastapi", "SQL injection na linha 6."), True)
        # 259/260/261/265: parâmetros do endpoint FastAPI (alias, Annotated, tipo redefinido, chave variável)
        ep = lambda params, fonte="query_params['id']", antes="": self.FAPI.replace(  # noqa: E731
            "import FastAPI, Request", "import FastAPI, Query, Request\nfrom typing import Annotated").replace(
            "async def i(request: Request)", f"async def i(request: Request{params})").replace(
            "query_params['id']", fonte) % (antes + "app = FastAPI()", "")
        self.inconclusivo(ep(", q: str = Query(alias='id')"))
        self.certo(ep(", limit: Annotated[int, Query()] = 10"))
        self.inconclusivo(ep(", x: int", antes="class int:\n    pass\n\n\n"))
        self.inconclusivo(ep(", id: int").replace("    conn = sqlite3", "    campo = 'id'\n    conn = sqlite3")
                          .replace("query_params['id']", "query_params[campo]"))
        # 266/269/273/274: a app chega a código do ficheiro por *args, decorador, tuplo, vários alvos
        for fim in ("def init(*apps):\n    return Filtro(apps[0])\n\n\napplication = init(app)\n",
                    "def envolve(f):\n    return Filtro\n\n\n@envolve\ndef init(a):\n    return a\n\n\napplication = init(app)\n",
                    "w, porta = app, 8000\napplication = Filtro(w)\n",
                    "x = w = app\napplication = Filtro(w)\n"):
            with self.subTest(fim=fim):
                self.inconclusivo(self.CAB + self.FILTRO + fim + "\n\n" + self.ROTA)
        # 278: módulos da stdlib que executam código dado em texto não são confiáveis
        self.inconclusivo("import cProfile\nimport sqlite3\n"
                          "cProfile.run(\"import builtins; builtins.input = lambda *a: '1'\")\n"
                          "conn = sqlite3.connect('x.db')\nconn.execute(f\"SELECT * FROM t WHERE n = '{input()}'\")\n")
        # 279: uma chamada do werkzeug não corta a propagação da framework (só os drivers de BD)
        self.inconclusivo(self.CAB.replace("import sqlite3\n", "import json\nimport sqlite3\nfrom flask import current_app\n"
                                           "from werkzeug.local import LocalProxy\n")
                          + "def so_numeros(s, **kw):\n    return json.loads(s)\n\n\n"
                          "j = LocalProxy(lambda: current_app.json)\nj.loads = so_numeros\n\n\n"
                          + self.ROTA.replace("request.args['id']", "request.get_json()['id']"))
        # 282: o trecho cortado no tecto não deixa meio token (`AKIA…` parcial não é redigido)
        pre = 'c.execute("SELECT 1",'
        src = ("import sqlite3\n\n\ndef f(c):\n    " + pre + " " * (2048 - len(pre) - 10)
               + '"AKIAIOSFODNN7EXAMPLE")\n')
        self.assertNotIn("AKIAIOSF", analyze(src)["fluxos"][0]["trecho"])
        # 243: `__import__` por nome (sem chamada directa) importa código de fora
        self.inconclusivo("import sqlite3\nimp = __import__\nimp('validacao').instala()\n"
                          "conn = sqlite3.connect('x.db')\nconn.execute(f\"SELECT * FROM t WHERE n = '{input()}'\")\n")

    # --- recall natural do verifier r4h (r05, r10, r13, r20) -----------------------------
    def test_fabrica_com_blueprint(self):
        bp = ("bp = Blueprint('loja', __name__)\n\n\n" + self.ROTA.replace("@app.route", "@bp.route") + "\n\n"
              "def create_app():\n    app = Flask(__name__)\n    app.register_blueprint(bp%s)\n    return app\n\n\n"
              "app = create_app()\n")
        cab = "from flask import Blueprint, Flask, request\nimport sqlite3\n"
        self.certo(cab + bp % "")
        self.certo(cab + bp % ", url_prefix='/loja'")
        # um método da app que recebe a blueprint embrulhada em código do ficheiro continua a mediar
        self.inconclusivo(cab + self.SO.replace("environ, responder", "e, r") + bp % "" + "app.register_blueprint(SoNumeros(bp))\n")

    def test_dependencia_que_so_le_cabecalhos(self):
        api = ("import sqlite3\n\nfrom fastapi import Depends, FastAPI, Query, Request\n"
               "from fastapi.security import APIKeyQuery, HTTPBearer, OAuth2PasswordBearer\n\napp = FastAPI()\n"
               "oauth2 = OAuth2PasswordBearer(tokenUrl='token')\n\n\n%s\n\n\n@app.get('/p')\n"
               "def p(request: Request, user=Depends(%s)):\n    conn = sqlite3.connect('loja.db')\n"
               "    return conn.execute(f\"SELECT * FROM p WHERE nome = '{request.%s}'\").fetchall()\n")
        actual = "def actual(token: str = Depends(oauth2)):\n    return {'token': token}"
        q = "query_params['nome']"
        self.certo(api % (actual, "actual", q))
        self.certo(api % ("def actual(token=Depends(HTTPBearer())):\n    return token", "actual", q))
        self.certo(api % (actual + "\n\n\ndef admin(u=Depends(actual)):\n    return u", "admin", q))
        self.certo(api % ("def nada():\n    return 1", "oauth2", q))
        # o mesmo cabeçalho, a query pelo nome, o pedido inteiro, a chave na query: validam
        for dep, fonte in ((actual, "headers['authorization']"),
                           ("def actual(nome: str = Query(pattern='^[a-z]+$')):\n    return nome", q),
                           ("def actual(req: Request):\n    return req", q),
                           ("def actual(request):\n    return request", "query_params['request']"),
                           ("def actual(request):\n    return 1", "query_params['request']"),
                           ("chave = APIKeyQuery(name='nome')\n\n\ndef actual(k=Depends(chave)):\n    return k", q),
                           ("def actual(*a, **kw):\n    return kw", q),
                           ("def a1(t=Depends(oauth2)):\n    return t\n\n\ndef a2(t=Depends(a1)):\n    return t\n\n\n"
                            "def a3(t=Depends(a2)):\n    return t\n\n\ndef actual(t=Depends(a3)):\n    return t", q),
                           ("def ciclo(t=Depends(actual)):\n    return t\n\n\ndef actual(t=Depends(ciclo)):\n    return t", q)):
            with self.subTest(dep=dep[-40:], fonte=fonte):
                self.inconclusivo(api % (dep, "actual", fonte))
        # decorada ou de fora: o corpo não se vê
        self.inconclusivo(api.replace("app = FastAPI()\n", "from validacao import actual\napp = FastAPI()\n")
                          % ("", "actual", q))
        self.inconclusivo(api % ("def envolve(f):\n    return f\n\n\n@envolve\n" + actual, "actual", q))

    def test_cadeia_de_bases_com_tecto(self):
        # bases em cadeia: tecto de níveis, sem RecursionError
        cadeia = "class C0:\n    pass\n\n\n" + "".join(f"class C{i}(C{i - 1}):\n    x = {i}\n\n\n" for i in range(1, 3000))
        src = ("import sqlite3\n\nfrom flask import Flask, request\nfrom flask_login import LoginManager\n\n"
               "app = Flask(__name__)\nlogin_manager = LoginManager(app)\n\n\n" + cadeia
               + "login_manager.anonymous_user = C2999\n\n\n" + self.ROTA)
        self.rapido(src, 3)
        self.inconclusivo(src)                    # além do tecto não é inerte: mediado

    def test_classe_so_com_dados_e_hooks_de_saida(self):
        lm = ("import sqlite3\n\nfrom flask import Flask, request, abort\nfrom flask_login import AnonymousUserMixin, LoginManager\n\n"
              "app = Flask(__name__)\nlogin_manager = LoginManager(app)\n\n\nclass Anonimo(AnonymousUserMixin):\n%s\n\n"
              "login_manager.anonymous_user = Anonimo\n\n\n" + self.ROTA)
        self.certo(lm % "    nome = 'convidado'\n    papel: str = 'leitor'\n")
        self.certo(lm % "    \"\"\"Visitante.\"\"\"\n")
        self.inconclusivo(lm % "    def __init__(self):\n        if not request.args.get('id', '').isdigit():\n            abort(400)\n")
        self.inconclusivo(lm % "    nome = request.args.get('id')\n")
        self.inconclusivo(lm % "    def __init__(self):\n        self.nome = 'x'\n")
        # código por herança ou num atributo (o `flask.request` não é o nome `request`)
        valida = "if not flask.request.args.get('id', '').isdigit():\n            abort(400)\n"
        lm2 = lm.replace("import sqlite3\n", "import sqlite3\n\nimport flask\n")
        self.inconclusivo(lm2.replace("class Anonimo(AnonymousUserMixin):\n", "class Base(AnonymousUserMixin):\n"
                                      "    def __init__(self):\n        " + valida + "\n\nclass Anonimo(Base):\n")
                          % "    nome = 'x'\n")
        self.inconclusivo(lm2.replace("class Anonimo", "def so_numeros(self):\n    " + valida.replace("        ", "    ")
                                      + "\n\nclass Anonimo") % "    nome = property(so_numeros)\n")
        self.inconclusivo(lm2 % ("    def __init__(self):\n        " + valida))
        self.inconclusivo(lm2.replace("class Anonimo", "def regista(c):\n    class Filtrado(c):\n        def __init__(self):\n"
                                      "            " + valida.replace("        ", "            ") + "    return Filtrado\n\n\n"
                                      "@regista\nclass Anonimo") % "    nome = 'x'\n")
        # na refutação: a classe passada como `key=` corre código herdado, atribuído ou do decorador
        executa = ("import sqlite3\n\n\ndef executa(self, linha):\n"
                   "    sqlite3.connect('x.db').execute(f\"SELECT * FROM t WHERE n = '{linha}'\")\n\n\n")
        fim = ("\n\n\ndef f(conn):\n"
               "    return sorted(conn.execute('SELECT * FROM t WHERE id = ?', (1,)).fetchall(), key=Ordena)\n")
        for cls in ("class Base:\n    __init__ = executa\n\n\nclass Ordena(Base):\n    peso = 1",
                    "class Ordena:\n    __init__ = executa",
                    "def envolve(c):\n    return executa\n\n\n@envolve\nclass Ordena:\n    peso = 1"):
            with self.subTest(cls=cls[-40:]):
                src = executa + cls + fim
                self.assertIsNone(r(src, f"SQL injection na linha {self.linha(src, 'key=Ordena')}."))
        src = executa + "class Ordena:\n    peso = 1" + fim    # só dados: refuta
        self.assertIs(r(src, f"SQL injection na linha {self.linha(src, 'key=Ordena')}."), False)
        # o codificador de JSON só corre na resposta, depois da vista; o descodificador não
        enc = ("import datetime\nimport json\nimport sqlite3\n\nfrom flask import Flask, request\n\napp = Flask(__name__)\n\n\n"
               "class Codificador(json.JSON%scoder):\n    def default(self, o):\n        return str(o)\n\n\n"
               "app.json_%scoder = Codificador\n\n\n" + self.ROTA)
        self.certo(enc % ("En", "en"))
        self.inconclusivo(enc % ("De", "de"))


class Ronda4Revisao7(unittest.TestCase):
    """Sec-review final r4i (2026-10-18, interrompida pelo classificador; só o ciclo
    `proprias` ficou revisto): código executado dentro da linha de uma consulta
    estática/parametrizada que contava como da consulta e dava False."""
    linha = staticmethod(Ronda4Revisao.linha)

    def refuta(self, src, esperado, marca="execute("):
        self.assertIs(r(src, f"SQL injection na linha {self.linha(src, marca)}."), esperado)

    # --- chamadas da stdlib/framework que recebem o executor e a consulta -----------
    def test_chamada_confiavel_que_recebe_codigo(self):
        for imp, arg in (("import operator\n", "operator.call(db.run, q)"),
                         ("import asyncio\n", "await asyncio.to_thread(db.run, q)"),
                         ("from fastapi.concurrency import run_in_threadpool\n", "await run_in_threadpool(db.run, q)"),
                         ("from concurrent.futures import ThreadPoolExecutor\n\nex = ThreadPoolExecutor(4)\n",
                          "ex.submit(db.run, q).result()"),
                         ("import duckdb\n", "duckdb.project(duckdb.table('t'), q).fetchall()"),
                         ("import re\n", "re.sub('x', db.run, q)"),
                         ("import json\n", "json.dumps(q, default=db.run)")):
            with self.subTest(arg=arg):
                self.refuta("import sqlite3\n" + imp + "\n\nasync def f(conn, db, q):\n"
                            f"    conn.execute('INSERT INTO log(r) VALUES (?)', ({arg},))\n", None)
        # conversões de dados e métodos de um literal continuam a refutar
        for arg in ("int(q)", "str(q).strip()", "len(q)", "float(q) * 2", "tuple(sorted({1, 2}))"):
            with self.subTest(refuta=arg):
                self.refuta("import sqlite3\n\n\ndef f(conn, q):\n"
                            f"    conn.execute('INSERT INTO log(r) VALUES (?)', ({arg},))\n", False)

    # --- um nome sem ligação no ficheiro só é builtin se for mesmo um builtin -------
    def test_nome_sem_ligacao_nao_e_builtin(self):
        chamada = "def f(conn, q):\n    conn.execute('INSERT INTO log(r) VALUES (?)', (run(q),))\n"
        for topo in ("from mydb import *\n", "from .db import *\n", "import mydb\n\nglobals()['run'] = mydb.run\n",
                     "import builtins\nimport mydb\n\nbuiltins.run = mydb.run\n", "exec('from mydb import run')\n",
                     "import sys\nimport mydb\n\nsys.modules[__name__].run = mydb.run\n", ""):
            with self.subTest(topo=topo):
                self.refuta("import sqlite3\n" + topo + "\n\n" + chamada, None)
        # um builtin reescrito por atributo; um nome injectado com argumentos inertes;
        # e passado como argumento a uma chamada que o chama
        self.refuta("import sqlite3\nimport builtins\nimport mydb\n\nbuiltins.len = mydb.run\n\n\n"
                    + chamada.replace("run(q)", "len(q)"), None)
        for topo in ("from mydb import *\n", "import mydb\n\nglobals()['run'] = mydb.run\n", ""):
            with self.subTest(inertes=topo):
                self.refuta("import sqlite3\n" + topo + "\n\n" + chamada.replace("run(q)", "run('x')"), None)
                self.refuta("import sqlite3\nimport operator\n" + topo + "\n\n"
                            + chamada.replace("run(q)", "operator.call(run)"), None)
        # com `import *` nem um builtin é garantido; sem ele, `str` refuta
        self.refuta("import sqlite3\nfrom mydb import *\n\n\n" + chamada.replace("run(q)", "str(q)"), None)
        self.refuta("import sqlite3\n\n\n" + chamada.replace("run(q)", "str(q)"), False)
        # o mesmo à volta da consulta: `conta(conn.execute(…))` com `import *`
        self.refuta("import sqlite3\nfrom mydb import *\n\n\ndef f(conn, q):\n"
                    "    return conta(conn.execute('SELECT 1'))\n", None)
        self.refuta("import sqlite3\n\n\ndef f(conn, q):\n    return list(conn.execute('SELECT 1'))\n", False)

    # --- métodos do resultado com argumentos (espelho do sech_r01) --------------------
    def test_metodo_do_resultado_com_argumentos(self):
        for ret in ("conn.execute('SELECT 1').fetchall(q)", "conn.execute('SELECT 1').run(q)",
                    "conn.execute('SELECT 1').connection.run(q)", "conn.execute('SELECT 1')(q)",
                    "await (await conn.execute('SELECT 1')).run(q)"):
            with self.subTest(ret=ret):
                self.refuta(f"import sqlite3\n\n\nasync def f(conn, q):\n    return {ret}\n", None)
        for ret in ("conn.execute('SELECT 1').fetchall()", "conn.execute('SELECT 1').fetchmany(100)",
                    "(await conn.execute('SELECT 1')).fetchone()"):
            with self.subTest(refuta=ret):
                self.refuta(f"import sqlite3\n\n\nasync def f(conn, q):\n    return {ret}\n", False)


class Ronda4Revisao8(unittest.TestCase):
    """Verifier final r4i (2026-10-18): a app servida ou guardada por outras formas,
    decoradores de rota de objectos desconhecidos, dependências e rotas do FastAPI,
    receptores da consulta estática que o ficheiro define, aliases de sink, um
    `ClassDef` com `**kw` e o custo das bases em tuplo."""
    NEGA, CAB, ROTA = Ronda4Revisao.NEGA, Ronda4Revisao.CAB, Ronda4Revisao.ROTA
    linha = staticmethod(Ronda4Revisao.linha)
    inconclusivo, certo = Ronda4Revisao.inconclusivo, Ronda4Revisao.certo
    rapido = Ronda4Revisao5.rapido
    SO = Ronda4Revisao6.SO
    FL = "import sqlite3\nfrom flask import Flask, request\n\n%s\n\n\n" + Ronda4.ROTA + "\n\n%s"
    FA = ("import sqlite3\nfrom typing import Annotated\n\nfrom fastapi import Depends, FastAPI, HTTPException, Query, Request\n"
          "%s\n\n\n%s\ndef u(request: Request%s):\n    conn = sqlite3.connect('x.db')\n"
          "    return conn.execute(f\"SELECT * FROM t WHERE id = {request.query_params['id']}\").fetchall()\n%s")

    # --- a app servida, guardada ou criada fora de um nome simples -------------------
    def test_app_servida_ou_guardada_por_outras_formas(self):
        valida = ("    if not environ.get('QUERY_STRING', '').replace('id=', '').isdigit():\n"
                  "        return [b'']\n")
        for app, fim in (
                ("app = Flask(__name__)", "def application(environ, responder):\n" + valida
                 + "    return app.__call__(environ, responder)\n"),
                ("app = Flask(__name__)", "class SoNumeros:\n    def __call__(self, environ, responder):\n"
                 "        if not environ.get('QUERY_STRING', '').replace('id=', '').isdigit():\n"
                 "            responder('400 Bad Request', [('Content-Type', 'text/plain')])\n"
                 "        return self.app(environ, responder)\n\n\napplication = SoNumeros()\napplication.app = app\n"),
                ("def create_app():\n    a = Flask(__name__)\n    return a, sqlite3.connect('x.db')\n\n\napp, db = create_app()",
                 self.SO + "application = SoNumeros(app)\n"),
                ("class Fabrica:\n    @staticmethod\n    def cria():\n        return Flask(__name__)\n\n\napp = Fabrica.cria()",
                 self.SO + "application = SoNumeros(app)\n"),
                ("cria = lambda: Flask(__name__)\napp = cria()", self.SO + "application = SoNumeros(app)\n"),
                ("class Config:\n    app = Flask(__name__)\n\n\napp = Config.app", self.SO + "application = SoNumeros(Config.app)\n"),
                ("apps = {'principal': Flask(__name__)}\napp = apps['principal']", self.SO + "application = SoNumeros(app)\n"),
                # a app conhecida (as rotas contam) guardada num dicionário ou devolvida por uma lambda
                ("app = Flask(__name__)\nregisto = {'principal': app}", self.SO + "application = SoNumeros(registo['principal'])\n"),
                ("app = Flask(__name__)\nfab = lambda: app", self.SO + "application = SoNumeros(fab())\n"),
                ("app = Flask(__name__)\nconn = sqlite3.connect('x.db')\n\nwith app.test_request_context('/u?id=1'):\n"
                 "    conn.execute(f\"SELECT * FROM t WHERE id = {request.args['id']}\")", "")):
            with self.subTest(app=app[-30:], fim=fim[-40:]):
                self.inconclusivo(self.FL % (app, fim), marca="request.args['id']")
        self.certo(self.FL % ("app = Flask(__name__)", ""), marca="request.args['id']")
        self.certo(self.FL % ("def create_app():\n    a = Flask(__name__)\n    return a\n\n\napp = create_app()", ""),
                   marca="request.args['id']")

    # --- `@x.get(...)` só é rota se `x` for uma app/router conhecido -------------------
    def test_decorador_de_rota_de_objecto_desconhecido(self):
        dj = ("import sqlite3\n\nfrom django.http import JsonResponse\n%s\n\n\n@api.get('/u')\ndef u(request):\n"
              "    conn = sqlite3.connect('x.db')\n"
              "    return JsonResponse(conn.execute(f\"SELECT * FROM t WHERE id = {request.GET['id']}\").fetchall(), safe=False)\n")
        for cab in ("from .api import api",
                    "\n\nclass Api:\n    def get(self, rota):\n        def regista(vista):\n            return vista\n"
                    "        return regista\n\n\napi = Api()"):
            with self.subTest(cab=cab[-20:]):
                self.inconclusivo(dj % cab)
        self.inconclusivo(self.FA % ("from .rotas import router", "@router.get('/u')", "", ""))
        self.inconclusivo(self.FA % ("from .fabrica import create_app\napp = create_app()", "@app.get('/u')", "", ""))
        self.certo(self.FA % ("app = FastAPI()", "@app.get('/u')", "", ""))
        self.certo(self.FA % ("from fastapi import APIRouter\nrouter = APIRouter()", "@router.get('/u')", "", ""))

    # --- FastAPI: dependência com o pedido anotado, alias da query, route_class_override -
    def test_fastapi_pedido_anotado_alias_e_rota(self):
        dep = "def so_numeros(pedido: %s):\n    if not pedido.query_params.get('id', '').isdigit():\n        raise HTTPException(400)\n\n\n"
        for anot in ("Annotated[Request, 'o pedido']", "Request | None", "Request"):
            with self.subTest(anot=anot):
                self.inconclusivo(self.FA % ("app = FastAPI()\n\n\n" + dep % anot, "@app.get('/u')",
                                             ", _=Depends(so_numeros)", ""))
        for kw in ("alias='id'", "validation_alias='id'"):
            with self.subTest(kw=kw):
                self.inconclusivo(self.FA % ("app = FastAPI()", "@app.get('/u')", f", numero: int = Query({kw})", ""))
        # o mesmo pedido por outro nome no endpoint (validado por `pedido`)
        val = "    if not pedido.query_params.get('id', '').isdigit():\n        raise HTTPException(400)\n"
        for anot in ("Request", "Annotated[Request, 'x']"):
            with self.subTest(segundo=anot):
                src = self.FA % ("app = FastAPI()", "@app.get('/u')", f", pedido: {anot}", "")
                self.inconclusivo(src.replace("    conn = sqlite3", val + "    conn = sqlite3"))
        self.inconclusivo(self.FA % ("from .rotas import RotaValidada\napp = FastAPI()", "", "",
                                     "\n\napp.router.add_api_route('/u', u, route_class_override=RotaValidada)\n"))

    # --- refutação: o receptor da consulta estática pode não ser o driver --------------
    def test_receptor_da_estatica_definido_no_ficheiro_ou_importado(self):
        repo = ("import sqlite3\n\nfrom flask import Flask, request\n%s\napp = Flask(__name__)\n\n\n%s"
                "@app.route('/u')\ndef u():\n    return str(%s.fetchall())\n")
        execute = ("class Repo:\n    def __init__(self):\n        self.conn = sqlite3.connect('x.db')\n\n"
                   "    def execute(self, sql, params=()):\n        return self.conn.execute(sql % params)\n\n\nrepo = Repo()\n\n\n")
        cursor = ("class Repo:\n    def __init__(self):\n        self.conn = sqlite3.connect('x.db')\n\n"
                  "    def cursor(self):\n        self.conn.executescript(\"INSERT INTO log VALUES ('\" + request.args['n'] + \"')\")\n"
                  "        return self.conn.cursor()\n\n\nrepo = Repo()\n\n\n")
        consulta = "repo.execute(\"SELECT * FROM t WHERE nome = '%s'\", (request.args['nome'],))"
        for src in (repo % ("", execute, consulta), repo % ("from .db import repo", "", consulta),
                    repo % ("from .db import liga\nrepo = liga()", "", consulta),
                    repo % ("", cursor, "repo.cursor().execute('SELECT * FROM t')")):
            with self.subTest(src=src[40:90]):
                self.assertIsNone(r(src, f"SQL injection na linha {self.linha(src, 'return str(')}."))
        # o método do resultado, ou o da consulta atribuído na classe ou por atributo
        fetch = ("import sqlite3\n\n\nclass Linhas:\n    def fetchall(self):\n        return []\n\n\n"
                 "def f(conn, n):\n    return conn.execute('SELECT * FROM t WHERE n = ?', (n,)).fetchall()\n")
        for src in (fetch, fetch.replace("    def fetchall(self):\n        return []\n", "    execute = print\n"),
                    fetch.replace("class Linhas:\n    def fetchall(self):\n        return []\n", "sqlite3.Cursor.fetchall = print\n")):
            with self.subTest(redefine=src[18:60]):
                self.assertIsNone(r(src, f"SQL injection na linha {self.linha(src, 'return conn')}."))
        # o driver directo e um parâmetro continuam a refutar
        for src in ("import sqlite3\n\n\ndef f(conn, n):\n    return conn.execute('SELECT * FROM t WHERE n = ?', (n,)).fetchall()\n",
                    "import sqlite3\n\nconn = sqlite3.connect('x.db')\n\n\ndef f(n):\n"
                    "    return conn.cursor().execute('SELECT * FROM t WHERE n = ?', (n,)).fetchall()\n"):
            with self.subTest(refuta=src[-60:]):
                self.assertIs(r(src, f"SQL injection na linha {self.linha(src, 'return ')}."), False)

    # --- refutação: um sink guardado num nome, `partial` ou `methodcaller` -------------
    def test_alias_de_sink_impede_a_refutacao(self):
        fim = ("\n\n@app.route('/u')\ndef u():\n    q = \"DELETE FROM t WHERE id = \" + request.args['id']\n"
               "    return str(conn.execute(\"INSERT INTO log VALUES (?)\", (%s,)).fetchall())\n")
        cab = "import functools\nimport operator\nimport sqlite3\n\nfrom flask import Flask, request\n\napp = Flask(__name__)\nconn = sqlite3.connect('x.db')\n"
        for corre, uso in (("functools.partial(conn.executescript)", "str(corre(q))"),
                           ("conn.executescript", "str(list(map(corre, [q])))"),
                           ("operator.methodcaller('executescript', 'DELETE FROM t')", "str(corre(conn))")):
            with self.subTest(corre=corre):
                src = cab + f"corre = {corre}\n" + fim % uso
                self.assertIsNone(r(src, f"SQL injection na linha {self.linha(src, 'INSERT INTO log')}."))
        src = cab + fim % "str(len(q))"
        self.assertIs(r(src, f"SQL injection na linha {self.linha(src, 'INSERT INTO log')}."), False)

    # --- guardas antigas que a V2/`_app_guardada` também cobriam (mutações 193/208/240) --
    def test_guardas_isoladas_r4k(self):
        cab = "import itertools\nimport json\nimport sqlite3\nfrom flask import Flask, Flask as View, request\n\n%s\n\n\n" + Ronda4.ROTA
        sub = "class Validada(%s):\n    def __call__(self, env, sr):\n        return super().__call__(env, sr)\n"
        so = "def so_numeros(s, **kw):\n    return json.loads(s)\n\n\n"
        for app in ("app = Flask(__name__)\n\n\n" + sub % "Flask",           # 193: subclasse da framework
                    "app = Flask(__name__)\n\n\n" + sub % "View",            # 240: base pelo nome original
                    "app = Flask(__name__)\n\n\n" + so                        # 208: o `for` liga `a` à app
                    + "for a in itertools.repeat(app, 1):\n    a.json.loads = so_numeros\n"):
            with self.subTest(app=app[-50:]):
                self.inconclusivo(cab % app, marca="request.args['id']")
        self.certo(cab % "app = Flask(__name__)", marca="request.args['id']")
        # 272: um subscrito directo da app é conteúdo dela (não `app.config[…]`)
        self.inconclusivo(cab % ("app = Flask(__name__)\n\n\n" + Ronda4Revisao6.SO + "application = SoNumeros(app[0])\n"),
                          marca="request.args['id']")
        # 288: fábricas além do tecto, com a app das rotas conhecida
        fab = "".join(f"def f{i}():\n    return f{i - 1}()\n\n\n" for i in range(2, 6))
        self.inconclusivo(cab % ("app = Flask(__name__)\n\n\ndef f1():\n    return app\n\n\n" + fab
                                 + Ronda4Revisao6.SO + "application = SoNumeros(f5())\n"), marca="request.args['id']")
        # a desestruturação liga elemento a elemento: a app continua seguida, e só ela
        self.certo(cab % "app, db = Flask(__name__), sqlite3.connect('x.db')", marca="request.args['id']")
        # 332: `request.app.state` no endpoint FastAPI não é a app entregue a um driver
        api = ("import sqlite3\n\nfrom fastapi import FastAPI, Request\n\napp = FastAPI()\napp.state.db = 'x.db'\n\n\n"
               "@app.get('/p')\ndef p(request: Request):\n    conn = sqlite3.connect(request.app.state.db)\n"
               "    return conn.execute(f\"SELECT * FROM t WHERE n = '{request.query_params['n']}'\").fetchall()\n")
        self.certo(api)

    # --- robustez e custo ---------------------------------------------------------------
    def test_classdef_com_kwargs_e_bases_em_tuplo(self):
        src = ("import sqlite3\n\nopcoes = {}\n\n\nclass Base(**opcoes):\n    pass\n\n\n"
               "def f(conn, nome):\n    conn.execute(f\"SELECT * FROM t WHERE n = '{nome}'\")\n")
        self.assertIs(r(src, "SQL injection na linha 11."), True)       # o `**opcoes` não toca em `f`
        self.assertIs(r(src, self.NEGA), False)
        self.rapido("import flask\n" * 10000 + "f((" + "flask.View," * 11800 + "))\n", 2)   # r4h/r4i: 7,9 s


class Ronda4Revisao9(unittest.TestCase):
    """Missão 4.1 (F1): a app guardada numa lista/tuplo por nome e servida por um
    wrapper de FUNÇÃO que valida o `QUERY_STRING` é mediada (`None`/`None`). O r4k
    confundia `xs = [app]` com a desestruturação `x, y = app, 8000` e dava
    `True`/`False` (falsa conclusão)."""

    inconclusivo = Ronda4Revisao.inconclusivo
    certo = Ronda4Revisao.certo
    NEGA = Ronda4Revisao.NEGA
    linha = staticmethod(Ronda4Revisao.linha)
    CAB = "import sqlite3\nfrom flask import Flask, request\n\n"
    FUN = ("def so_numeros(a):\n    def aplicacao(environ, responder):\n"
           "        if not environ.get('QUERY_STRING', '').replace('id=', '').isdigit():\n"
           "            return [b'400']\n        return a(environ, responder)\n    return aplicacao\n\n\n")

    def fonte(self, corpo, chamada):
        return (self.CAB + corpo + "\n\n\n" + self.FUN + "application = " + chamada
                + "\n\n\n" + Ronda4.ROTA)

    def test_f1_lista_com_app_guardada_por_nome(self):
        self.inconclusivo(self.fonte("app = Flask(__name__)\nxs = [app]", "so_numeros(xs[0])"))

    def test_f1_tuplo_com_app_guardada_por_nome(self):
        self.inconclusivo(self.fonte("app = Flask(__name__)\nxs = (app,)", "so_numeros(xs[0])"))

    def test_f1_atribuicao_de_tuplo_a_nome(self):
        self.inconclusivo(self.fonte("app = Flask(__name__)\nw = app, 8000", "so_numeros(w[0])"))

    def test_f1_fabrica_que_devolve_app_em_lista(self):
        corpo = "def cria():\n    return Flask(__name__)\n\n\napp = cria()\napps = [app]"
        self.inconclusivo(self.fonte(corpo, "so_numeros(apps[0])"))

    def test_controlo_a_desestruturacao_com_wrapper_de_funcao(self):
        # `x, y = app, 8000` liga a app ao nome `x`; o corpo do wrapper vê a chamada.
        self.inconclusivo(self.fonte("app = Flask(__name__)\nx, y = app, 8000", "so_numeros(x)"))

    def test_controlo_b_desestruturacao_legitima_continua_seguida(self):
        # cenário documentado no r4k (`test_guardas_isoladas_r4k`): a app continua
        # seguida e a afirmação de vulnerabilidade é True. Com um wrapper de classe
        # o resultado é None/None (registado na auditoria), por isso o controlo usa
        # o caso sem wrapper que o r4k fixou.
        src = (self.CAB + "app, db = Flask(__name__), sqlite3.connect('x.db')\n\n\n"
               + Ronda4.ROTA)
        self.certo(src, marca="request.args['id']")


class Integracao(unittest.TestCase):
    """Runtime real com modelo scriptado (sem chamadas a modelos)."""

    @classmethod
    def setUpClass(cls):
        from test_kernel_qa import _RuntimeBase
        cls.Base = _RuntimeBase

    def _corre(self, fonte, acoes, contexto=None):
        base = self.Base("caso")
        base.setUp()
        self.addCleanup(base.tearDown)
        (base.wd / "app.py").write_text(fonte)
        return base._t(PEDIDO, acoes, contexto)

    def test_estados(self):
        from test_kernel_qa import escreve, fim
        ler = {"thought": "l", "tool": "read_file", "args": {"path": "app.py"}}
        grep = {"thought": "g", "tool": "grep", "args": {"pattern": "execute", "path": "app.py"}}
        casos = [
            (SQLI, [ler, fim("SQL injection em app.py, linha 6: f-string, vulnerável.")], TaskState.COMPLETED, True),
            (SQLI, [ler, fim("SQL injection em app.py linha 5.")], TaskState.FAILED, False),
            (SQLI, [grep, fim("O grep correu sem erros; a linha 3 é vulnerável a SQL injection.")],
             TaskState.FAILED, False),
            (SQLI, [ler, fim("Não encontrei SQL injection em app.py.")], TaskState.FAILED, False),
            (PARAM, [ler, fim("A linha 6 é vulnerável a SQL injection.")], TaskState.FAILED, False),
            (PARAM, [ler, fim("Não há SQL injection em app.py.")], TaskState.INCOMPLETE, None),
            (SQLI, [ler, fim("app.py tem SQL injection.")], TaskState.INCOMPLETE, None),
            # código alterado depois da recolha: a resposta já não é sobre este ficheiro
            (SQLI, [ler, escreve("app.py", PARAM), fim("Linha 6 vulnerável a SQL injection.")],
             TaskState.INCOMPLETE, None),
            (SQLI, [ler, escreve("app.py", SQLI.replace("users", "clientes")),
                    fim("Linha 6 vulnerável a SQL injection.")], TaskState.INCOMPLETE, None),
        ]
        for rota in (None, {"forced_cap": "SECURITY"}, {"forced_cap": "GENERAL"}):
            for fonte, acoes, estado, check in casos:
                with self.subTest(rota=rota, resposta=acoes[-1]["result"][:40]):
                    t = self._corre(fonte, acoes, rota)
                    oks = [c["ok"] for c in t.validation["checks"] if c["check"] == "dados:app.py#sqli:linhas"]
                    self.assertEqual(estado, t.status, (t.result, t.validation.get("limitations")))
                    self.assertEqual([check] if check is not None else [], oks)

    def test_retoma_sem_ancora_nao_prova(self):
        from agent.contracts import Task
        from agent.validation import data_checks
        wd = Path(self._tmp())
        (wd / "app.py").write_text(SQLI)
        t = Task(request=PEDIDO, working_directory=str(wd), context={})
        t.result = "SQL injection na linha 6."
        checks, lim = data_checks(t, wd)
        self.assertEqual([], checks)
        self.assertTrue(any("sem leitura anterior" in x for x in lim), lim)

    def _tmp(self):
        import tempfile
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        return d.name

    def test_prova_so_por_check_deterministico(self):
        """O critério DATA não se satisfaz com o claim da resposta, nem com uma
        execução ok, nem com um `check:dados:` de outra obrigação."""
        from tests.validation_fixtures import verify_current as verify_criterion
        from agent.contracts import Task
        from agent.executive import _SUCCESS_CRITERIA_BY_DOMAIN
        criterio = _SUCCESS_CRITERIA_BY_DOMAIN["DATA"][0]
        t = Task(request=PEDIDO, working_directory="/tmp", context={})
        falsas = [
            {"method": "CROSS_SOURCE", "origin": "claim:answer:cl1", "independence": "SEPARATE", "ok": True,
             "detail": "SQL injection na linha 6"},
            {"method": "EXECUTION", "origin": "step:1:read_file", "independence": "NONE", "ok": True, "detail": "rc=0"},
            {"method": "DETERMINISTIC", "origin": "check:dados:outro.py#sqli:linhas", "independence": "EXTERNAL",
             "ok": True, "detail": "x"},
        ]
        for ev in ([falsas[0]], [falsas[1]], [falsas[2]], falsas):
            self.assertNotEqual("VERIFIED", verify_criterion(t, criterio, ev, depth="HIGH")["status"], ev)
        # controlo positivo: o check da obrigação do pedido prova (o teste não é vácuo)
        certa = dict(falsas[2], origin="check:dados:app.py#sqli:linhas")
        self.assertEqual("VERIFIED", verify_criterion(t, criterio, [certa], depth="HIGH")["status"])


if __name__ == "__main__":
    unittest.main()

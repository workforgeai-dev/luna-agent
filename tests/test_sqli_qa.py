"""Verificação independente de SQL injection (`agent/sqli_qa.py`, sec_sqli do
bench opevo-2026-10-06): obrigação em gramática fechada, análise estática pelo
`ast` (nada se executa), veredicto tri-estado sobre as linhas que a resposta
cita, integração pela via das obrigações DATA (âncora antes do 1.º passo)."""
import os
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
        from agent.verification import verify_criterion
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

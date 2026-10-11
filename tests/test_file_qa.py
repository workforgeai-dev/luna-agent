"""Pontos 2/3: perguntas sobre ficheiros nomeados concluem só com prova positiva.

Antes: «compara a.txt e b.txt» → «são iguais» (diferem), «quantas linhas tem
a.txt» → «7», «find all TODO comments in src» → «não há», «explica o
calc.py» → errado, «o calc.py soma bem?» com o pytest de um teste alheio →
«Sim»: zero critérios (ou um VERIFIED irrelevante), gate None, COMPLETED.

Agora: (1) as perguntas com resultado demonstrável (linhas, igualdade e
diferenças, contém/ocorrências/lista) são obrigações DATA (`agent/file_qa.py`),
recalculadas da fonte ancorada antes do 1.º passo e comparadas com a resposta:
certa → COMPLETED (critério DATA VERIFIED, DETERMINISTIC), errada → FAILED,
indecidível → INCOMPLETE; (2) o resto com ficheiros nomeados (explicação,
comportamento de código) fica INCOMPLETE sem prova ligada ao pedido, e um
VERIFIED de domínio fora do objectivo não a substitui.

Runtime real (`AgentRuntime.run` e `cli.main`), modelo scriptado no boundary.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import unittest

import pytest

os.environ.setdefault("AI_MEMORY", "0")
os.environ.setdefault("AI_DOCUMENTS", "0")
os.environ.setdefault("AI_RAG", "0")

import agent.runtime as rt_mod                                   # noqa: E402
from agent import cli, llm as llm_mod, planner, runtime as runtime_mod, team  # noqa: E402
from agent.config import AgentConfig                             # noqa: E402
from agent.contracts import TaskState                            # noqa: E402
from agent.executive import data_obligations, data_value_requested  # noqa: E402
from agent.file_qa import file_qa_obligations, file_qa_result    # noqa: E402
from agent.taskmanager import TaskManager                        # noqa: E402
from agent.verification import gate_completion, state_if_any     # noqa: E402
from test_m362_completion import _Base, _escreve                 # noqa: E402

_ORIG = (rt_mod.make_plan, rt_mod.next_action)
DATA = "cálculo/validação de dados confirmado de forma independente"


def tearDownModule():
    rt_mod.make_plan, rt_mod.next_action = _ORIG


def _run(c):
    return {"thought": "r", "tool": "run", "args": {"command": c}}


def _ler(p):
    return {"thought": "l", "tool": "read_file", "args": {"path": p}}


def _fim(r):
    return {"done": True, "result": r}


def _ob(pedido):
    obs = file_qa_obligations(pedido)
    assert len(obs) == 1, (pedido, obs)
    return obs[0]


def _v(pedido, fonte, resposta):
    return file_qa_result(_ob(pedido), fonte, resposta)[0]


# --- extracção do pedido -------------------------------------------------------
@pytest.mark.parametrize("pedido,esperado", [
    ("quantas linhas tem a.txt?", ("a.txt", "linhas", "-")),
    ("Quantas linhas tem o ficheiro notas.md?", ("notas.md", "linhas", "-")),
    ("how many lines does notes.md have?", ("notes.md", "linhas", "-")),
    ("conta as linhas de a.txt", ("a.txt", "linhas", "-")),
    ("compara a.txt e b.txt", ("a.txt", "igual", "b.txt")),
    ("Diz-me se a.txt e b.txt são iguais.", ("a.txt", "igual", "b.txt")),
    ("are a.txt and b.txt identical?", ("a.txt", "igual", "b.txt")),
    ("compara a.txt e b.txt e diz-me que linhas são diferentes", ("a.txt", "diferencas", "b.txt")),
    ("quais as diferenças entre a.txt e b.txt?", ("a.txt", "diferencas", "b.txt")),
    ("Verifica se a.txt contém maçã.", ("a.txt", "contem", "maçã")),
    ("does a.txt contain \"foo bar\"?", ("a.txt", "contem", "foo bar")),
    ("a.txt tem a palavra kiwi?", ("a.txt", "contem", "kiwi")),
    ("quantas vezes aparece maçã em a.txt?", ("a.txt", "ocorrencias", "maçã")),
    ("how many times does 'x' appear in a.txt?", ("a.txt", "ocorrencias", "x")),
    ("quantas linhas de a.txt contêm 'pera'?", ("a.txt", "linhas_com", "pera")),
    ("find all TODO comments in the src folder", ("src", "lista", "TODO")),
    ("procura os FIXME em app.py", ("app.py", "lista", "FIXME")),
    ("Diz-me se existe o ficheiro c.txt.", ("c.txt", "existe", "-")),
    ("does a.txt exist?", ("a.txt", "existe", "-")),
    ("Conta quantas linhas tem notas.txt.", ("notas.txt", "linhas", "-")),
])
def test_obrigacao_extraida(pedido, esperado):
    o = _ob(pedido)
    assert (o["source"], o["op"], o["column"]) == esperado
    assert data_value_requested(pedido) and o in data_obligations(pedido)


@pytest.mark.parametrize("pedido", [
    # restrição que muda o valor: tudo ou nada
    "quantas linhas tem a.txt sem contar as vazias?",
    "quantas linhas não vazias tem a.txt?",
    "quantas vezes aparece maçã em a.txt ignorando maiúsculas?",
    "compara a.txt e b.txt ignorando espaços",
    "quantas linhas tem a.txt e b.txt?",
    "quantas linhas tem a.txt e quantas vezes aparece x?",
    # categoria semântica, não string
    "verifica se config.py tem erros", "a.txt contém erros?", "does main.py have bugs?",
    "a.txt tem kiwi?",
    # sem verificador: explicação, comportamento de código, conteúdo livre
    "explica o que faz o calc.py", "o calc.py soma bem?", "o que diz o a.txt?",
    "corre os testes e diz-me se o calc.py está correcto",
    # pesquisa de algo que não é uma string literal
    "find all files in src", "find TODO in ../etc", "find TODO in /etc",
    "find TODO in src/../../etc", "procura os TODO em ~/segredos",
    # o mesmo ficheiro dos dois lados; formatos com texto extraído
    "compara a.txt e a.txt", "quantas linhas tem relatorio.docx?",
    # acção, não pergunta
    "copia a.txt para b.txt", "acrescenta uma linha a a.txt e diz quantas linhas tem a.txt",
])
def test_sem_obrigacao(pedido):
    assert file_qa_obligations(pedido) == []


# --- A. linhas -------------------------------------------------------------------
L = "quantas linhas tem a.txt?"


@pytest.mark.parametrize("fonte,resposta,veredicto", [
    ("x\ny\n", "O a.txt tem 2 linhas.", True),
    ("x\ny\n", "2 a.txt", True),                                # eco do wc -l
    ("x\ny\n", "Tem duas linhas.", True),
    ("", "O ficheiro tem 0 linhas: está vazio.", True),
    ("", "Não tem nenhuma linha.", None),                       # negação: sem prova
    ("x\ny\n", "Tem 7 linhas.", False),
    ("x\ny\n", "Tem 3 linhas.", False),
    # sem \n final: 2 para a semântica de linhas, 1 para o wc -l
    ("x\ny", "Tem 2 linhas.", True),
    ("x\ny", "Tem 1 linha.", None),
    ("x\ny", "Tem 5 linhas.", False),
    # reserva, alternativa, número por explicar: nunca prova
    ("x\ny\n", "Tem cerca de 2 linhas.", None),
    ("x\ny\n", "Tem 2 ou 3 linhas.", None),
    ("x\ny\n", "Tem 2 linhas e 3 bugs.", None),
    # afirmações extra não verificadas (palavras, caracteres) impedem a prova
    ("x\ny\n", "Tem 2 linhas, 2 palavras e 4 caracteres.", None),
    # o conteúdo de uma linha não é verificado numa contagem de linhas
    ("x\ny\n", "Tem 2 linhas; a linha 2 diz y.", None),
    ("x\ny\n", "Tem 2 linhas, da linha 1 à linha 2.", True),
    ("x\ny\n", "O ficheiro foi analisado.", None),
    # CR isolado: semântica de linha indecidível
    ("x\ry\n", "Tem 2 linhas.", None),
])
def test_linhas(fonte, resposta, veredicto):
    assert _v(L, fonte, resposta) is veredicto


# --- B. igualdade e diferenças ---------------------------------------------------
IG = "Diz-me se a.txt e b.txt são iguais."
DF = "compara a.txt e b.txt e diz-me que linhas são diferentes"


@pytest.mark.parametrize("a,b,resposta,veredicto", [
    ("x\n", "x\n", "São iguais.", True),
    ("x\n", "x\n", "Os ficheiros são idênticos.", True),
    ("x\n", "x\n", "Não há diferenças.", True),
    ("x\n", "x\n", "São diferentes.", False),
    ("x\n", "x\n", "Não são iguais.", False),
    ("x\n", "y\n", "São diferentes.", True),
    ("x\n", "y\n", "Não são iguais: a linha 1 difere.", True),
    ("x\n", "y\n", "São iguais.", False),
    ("x\n", "y\n", "Não há diferenças.", False),
    # só espaços/fins de linha: «iguais» é defensável semanticamente
    ("x\n", "x  \r\n", "São iguais.", None),
    ("x\n", "x  \r\n", "São diferentes (só em espaços).", True),
    # reserva sobre a igualdade, ou sem afirmação
    ("x\n", "y\n", "São iguais excepto na linha 1.", None),
    ("x\n", "x\n", "São praticamente iguais.", None),
    ("x\n", "x\n", "Comparei os dois ficheiros.", None),
    # igualdade/ausência PARCIAL (histórico compara_txt) não é dos ficheiros
    ("um\ndois\ntres\n", "um\nDOIS\ntres\n",
     "A linha 2 difere. As linhas 1 e 3 são idênticas, assumindo que não há diferenças de espaçamento.",
     None),
    ("um\ndois\ntres\n", "um\nDOIS\ntres\n", "A linha 2 difere. As linhas 1 e 3 são idênticas.", True),
    ("x\n", "x\n", "As linhas são idênticas.", None),
])
def test_igualdade(a, b, resposta, veredicto):
    assert _v(IG, (a, b), resposta) is veredicto


@pytest.mark.parametrize("a,b,resposta,veredicto", [
    ("um\ndois\n", "um\ntres\n", "São diferentes: a.txt tem «dois» e b.txt tem «tres» na linha 2.", True),
    ("um\ndois\n", "um\ntres\n", "Os ficheiros são iguais.", False),
    # diferem, mas a resposta não cita a linha alterada: sem prova
    ("um\ndois\n", "um\ntres\n", "São diferentes na linha 2.", None),
    # cita só um dos lados
    ("um\ndois\n", "um\ntres\n", "São diferentes: b.txt tem tres.", None),
    # «dois» dentro de outra palavra não é citação
    ("um\ndois\n", "um\ntres\n", "São diferentes: doiss e tres.", None),
    ("um\n", "um\n", "Não há diferenças.", True),
    # cita as alteradas sem verbo de diferença: chega
    ("um\ndois\n", "um\ntres\n", "Linha 2: «dois» em a.txt, «tres» em b.txt.", True),
    # diferença numa linha que não existe (histórico: «linha 4» com 3 linhas)
    ("um\ndois\n", "um\ntres\n", "Difere na linha 2 (dois/tres) e na linha 4.", None),
])
def test_diferencas(a, b, resposta, veredicto):
    assert _v(DF, (a, b), resposta) is veredicto


# --- C. pesquisa ------------------------------------------------------------------
C = "Verifica se a.txt contém maçã."


@pytest.mark.parametrize("fonte,resposta,veredicto", [
    ("maçã\npera\n", "Sim, a.txt contém maçã.", True),
    ("maçã\npera\n", "Não, não contém.", False),
    ("pera\n", "Não contém.", True),
    ("pera\n", "Sim, contém.", False),
    ("pera\n", "Não encontrei maçã em a.txt.", True),
    # NFD na fonte, NFC no pedido: a mesma palavra
    ("ma\u0063\u0327a\u0303\n", "Sim, contém.", True),
    # outra caixa mudaria a resposta
    ("Maçã\n", "Não contém.", None),
    ("maçã\n", "Contém, mas só uma vez.", None),
    ("maçã\n", "Talvez.", None),
    # só a palavra inicial decide (com rótulo de secção)
    ("maçã\n", "Não.", False),
    ("pera\n", "VERIFICADO: Não.", True),
    # a reserva de uma secção que não fala da resposta não a anula
    ("maçã\n", "Sim, contém maçã.\nDESCONHECIDO: não sei se há outras frutas.", True),
])
def test_contem(fonte, resposta, veredicto):
    assert _v(C, fonte, resposta) is veredicto


O = "quantas vezes aparece maçã em a.txt?"


@pytest.mark.parametrize("fonte,resposta,veredicto", [
    ("maçã maçã\npera\nmaçã\n", "Aparece 3 vezes.", True),
    ("maçã maçã\npera\nmaçã\n", "3", True),
    # 2 é o nº de linhas com o termo (grep -c): não prova nem refuta
    ("maçã maçã\npera\nmaçã\n", "Aparece 2 vezes.", None),
    ("maçã maçã\npera\nmaçã\n", "Aparece 5 vezes.", False),
    ("pera\n", "Aparece 0 vezes.", True),
    ("Maçã maçã\n", "Aparece 1 vez.", None),
])
def test_ocorrencias(fonte, resposta, veredicto):
    assert _v(O, fonte, resposta) is veredicto


def test_linhas_com():
    p = "quantas linhas de a.txt contêm 'maçã'?"
    fonte = "maçã maçã\npera\nmaçã\n"
    assert _v(p, fonte, "2 linhas contêm maçã.") is True
    assert _v(p, fonte, "3 linhas.") is None          # 3 = ocorrências
    assert _v(p, fonte, "1 linha.") is False


LS = "find all TODO comments in the src folder"


@pytest.mark.parametrize("ficheiros,resposta,veredicto", [
    ([("src/x.py", "# TODO: fix\nok\n")], "There are no TODO comments.", False),
    ([("src/x.py", "# TODO: fix\nok\n")], "Found 1 TODO: src/x.py:1 # TODO: fix", True),
    ([("src/x.py", "# TODO: fix\nok\n")], "There are 3 TODO comments.", False),
    ([("src/x.py", "# TODO: fix\n"), ("src/y.py", "a\n# TODO: y\n")], "src/x.py:1 TODO: fix", None),
    ([("src/x.py", "# TODO: fix\n"), ("src/y.py", "a\n# TODO: y\n")],
     "Encontrei 2: src/x.py:1 e y.py:2.", True),
    ([("src/x.py", "ok\n")], "There are no TODO comments.", True),
    # ficheiros nomeados com o total certo (histórico en_todo)
    ([("src/a.py", "# TODO: a\n"), ("src/b.py", "# TODO: b\n"), ("src/c.py", "ok\n")],
     "Foram encontrados 2 comentários TODO em src/a.py e src/b.py.", True),
    ([("src/a.py", "# TODO: a\n# TODO: a2\n"), ("src/b.py", "# TODO: b\n")],
     "Foram encontrados 2 comentários TODO em src/a.py e src/b.py.", False),
    ([("src/a.py", "# TODO: a\n"), ("src/b.py", "# TODO: b\n")],
     "Há comentários TODO em a.py e b.py.", None),
    ([("src/a.py", "# TODO: a\n"), ("src/b.py", "# TODO: b\n")],
     "Foram encontrados 2 comentários TODO em src/a.py.", None),
    # citação de uma ocorrência que não existe: nem prova nem refuta
    ([("src/x.py", "# TODO\n")], "Vi src/y.py:3 TODO.", None),
    # tudo citado, mas o total afirmado é outro
    ([("src/x.py", "# TODO: x\n"), ("src/y.py", "a\n# TODO: y\n")],
     "Encontrei 3 TODO: src/x.py:1 e src/y.py:2.", None),
    # «não há» sobre OUTRO ficheiro não refuta quem cita as ocorrências
    ([("src/a.py", "# TODO: fix a\n"), ("src/c.py", "z=3\n")],
     "src/a.py:1 tem '# TODO: fix a'. O c.py não tem nenhum.", True),
    ([("src/x.py", "ok\n")], "Found 2 TODO comments: src/x.py:1.", False),
    # outra caixa («todo» em português) ou binário: indecidível
    ([("src/x.py", "# TODO: fix\n# todo o resto\n")], "src/x.py:1", None),
    ([("src/x.py", "# TODO\n"), ("src/b.bin", None)], "src/x.py:1", None),
])
def test_lista(ficheiros, resposta, veredicto):
    assert _v(LS, ficheiros, resposta) is veredicto


@pytest.mark.parametrize("estado,resposta,veredicto", [
    ("ficheiro", "Sim, existe.", True),
    ("ficheiro", "Não existe.", False),
    ("ausente", "Não existe.", True),
    ("ausente", "O ficheiro c.txt não foi encontrado.", True),
    ("ausente", "Sim, existe.", False),
    ("outro", "Sim, existe.", None),                       # pasta ou symlink
    ("ficheiro", "Existe, mas está vazio.", None),
    ("ausente", "Não.", True),
])
def test_existe(estado, resposta, veredicto):
    assert _v("Diz-me se existe o ficheiro c.txt.", estado, resposta) is veredicto


# --- âncora: sem leitura anterior à execução não há veredicto --------------------
@pytest.mark.parametrize("inicial", [None, {}, {"a.txt#linhas:-": ""}])
def test_sem_ancora_nao_ha_check(tmp_path, inicial):
    from types import SimpleNamespace
    from agent.validation import _qa_checks
    (tmp_path / "a.txt").write_text("x\ny\n")
    ctx = {} if inicial is None else {"_data_sources": inicial}
    t = SimpleNamespace(context=ctx, result="Tem 2 linhas.", request=L)
    checks, lim = _qa_checks(t, tmp_path, [_ob(L)])
    assert checks == [] and len(lim) == 1 and "não verificados" in lim[0]
    assert "execução" in lim[0] and "alterada" not in lim[0]


# --- E2E no runtime real ---------------------------------------------------------
class Runtime(_Base):
    def _t(self, pedido, accoes, ficheiros, contexto=None):
        from pathlib import Path
        from agent.contracts import Task
        from agent.runtime import AgentRuntime
        for nome, conteudo in ficheiros.items():
            (self.wd / nome).parent.mkdir(parents=True, exist_ok=True)
            (self.wd / nome).write_bytes(conteudo)
        cfg = AgentConfig(state_root=Path(self._tmp.name) / "state")
        cfg.mcp_enabled = False
        cfg.rag_enabled = False
        cfg = cfg.ensure()
        seq = list(accoes)
        rt_mod.make_plan = lambda llm, request, context: ["passo"]
        rt_mod.next_action = lambda *a, **k: seq.pop(0) if seq else _fim("fim")
        runtime = AgentRuntime(cfg, lambda step, decision: True)
        runtime.progress = lambda *a, **k: None
        kw = {"context": dict(contexto)} if contexto else {}
        return runtime.run(Task(request=pedido, working_directory=str(self.wd), **kw))

    def estado(self, t):
        return {r["criterion"]: r["status"]
                for r in ((t.context.get("verification") or {}).get("results") or {}).values()}

    def caso(self, pedido, accoes, ficheiros, esperado, data=None):
        for rota, ctx in (("auto", None), ("GENERAL", {"forced_cap": "GENERAL"})):
            with self.subTest(pedido=pedido, rota=rota):
                self.wd = self.wd.parent / f"wd-{len(list(self.wd.parent.iterdir()))}"
                self.wd.mkdir()
                t = self._t(pedido, accoes, ficheiros, ctx)
                self.assertEqual(esperado, t.status, self.resumo(t))
                if data:
                    self.assertEqual(data, self.estado(t).get(DATA), self.resumo(t))

    # resposta certa com prova válida → COMPLETED
    def test_positivos_concluem(self):
        ab = {"a.txt": b"um\ndois\n", "b.txt": b"um\ntres\n"}
        for pedido, accoes, fich in [
            ("quantas linhas tem a.txt?", [_run("wc -l a.txt"), _fim("O a.txt tem 2 linhas.")],
             {"a.txt": b"x\ny\n"}),
            ("Diz-me se a.txt e b.txt são iguais.", [_run("diff a.txt b.txt"), _fim("São iguais.")],
             {"a.txt": b"x\n", "b.txt": b"x\n"}),
            ("compara a.txt e b.txt e diz-me que linhas são diferentes",
             [_ler("a.txt"), _ler("b.txt"), _fim("Diferem na linha 2: «dois» em a.txt, «tres» em b.txt.")],
             ab),
            ("Verifica se a.txt contém maçã.", [_run("grep maçã a.txt"), _fim("Sim, a.txt contém maçã.")],
             {"a.txt": "maçã\npera\n".encode()}),
            ("find all TODO comments in the src folder",
             [_run("grep -rn TODO src"), _fim("Found 1 TODO: src/x.py:1 # TODO: fix")],
             {"src/x.py": b"# TODO: fix\n"}),
        ]:
            self.caso(pedido, accoes, fich, TaskState.COMPLETED, "VERIFIED")

    # resposta incorrecta contrariada pela evidência → nunca COMPLETED (FAILED)
    def test_negativos_falham(self):
        for pedido, accoes, fich in [
            ("compara a.txt e b.txt e diz-me que linhas são diferentes",
             [_ler("a.txt"), _ler("b.txt"), _fim("Os ficheiros são iguais.")],
             {"a.txt": b"um\ndois\n", "b.txt": b"um\ntres\n"}),
            ("find all TODO comments in the src folder",
             [_run("grep -rn TODO src"), _fim("There are no TODO comments.")], {"src/x.py": b"# TODO: fix\n"}),
            # ferramenta bem-sucedida, resultado errado
            ("quantas linhas tem o a.txt?", [_run("wc -l a.txt"), _fim("Tem 7 linhas.")], {"a.txt": b"x\ny\n"}),
            ("Verifica se a.txt contém maçã.", [_run("grep maçã a.txt"), _fim("Não, não contém.")],
             {"a.txt": "maçã\npera\n".encode()}),
        ]:
            self.caso(pedido, accoes, fich, TaskState.FAILED, "FAILED")

    # sem evidência suficiente → INCOMPLETE
    def test_indecidiveis_ficam_incompletos(self):
        for pedido, accoes, fich in [
            ("quantas linhas tem a.txt?", [_ler("a.txt"), _fim("Tem umas quantas linhas.")],
             {"a.txt": b"x\ny\n"}),
            ("compara a.txt e b.txt e diz-me que linhas são diferentes",
             [_ler("a.txt"), _ler("b.txt"), _fim("São diferentes na linha 2.")],
             {"a.txt": b"um\ndois\n", "b.txt": b"um\ntres\n"}),
            # fonte ausente: não verificada, nunca refutada
            ("quantas linhas tem falta.txt?", [_ler("falta.txt"), _fim("Tem 2 linhas.")], {}),
        ]:
            self.caso(pedido, accoes, fich, TaskState.INCOMPLETE)

    # ficheiro alterado entre a leitura e a verificação → estado obsoleto
    def test_fonte_alterada_durante_a_task_nao_conclui(self):
        # o agente reescreve a fonte para bater com a resposta errada
        self.caso("quantas linhas tem a.txt?",
                  [_ler("a.txt"), _escreve("a.txt", "1\n2\n3\n4\n5\n6\n7\n"), _fim("Tem 7 linhas.")],
                  {"a.txt": b"x\ny\n"}, TaskState.INCOMPLETE)
        self.caso("Diz-me se a.txt e b.txt são iguais.",
                  [_escreve("b.txt", "x\n"), _fim("São iguais.")],
                  {"a.txt": b"x\n", "b.txt": b"y\n"}, TaskState.INCOMPLETE)
        self.caso("find all TODO comments in the src folder",
                  [_escreve("src/x.py", "ok\n"), _fim("There are no TODO comments.")],
                  {"src/x.py": b"# TODO: fix\n"}, TaskState.INCOMPLETE)
        # o agente cria o ficheiro sobre o qual lhe perguntaram
        self.caso("Diz-me se existe o ficheiro c.txt.", [_escreve("c.txt", "x\n"), _fim("Sim, existe.")],
                  {"a.txt": b"x\n"}, TaskState.INCOMPLETE)

    # sem verificador: conservador, mesmo com a resposta certa
    def test_sem_verificador_fica_incompleto(self):
        calc = {"calc.py": b"def soma(a, b):\n    return a - b\n"}
        for pedido, accoes, fich in [
            ("explica o que faz o calc.py", [_ler("calc.py"), _fim("Multiplica dois números.")], calc),
            ("explica o que faz o calc.py", [_ler("calc.py"), _fim("Subtrai b de a.")], calc),
            ("o que diz o a.txt?", [_ler("a.txt"), _fim("Diz x e y.")], {"a.txt": b"x\ny\n"}),
            ("o calc.py soma bem?", [_ler("calc.py"), _fim("Não: devolve a - b.")], calc),
        ]:
            self.caso(pedido, accoes, fich, TaskState.INCOMPLETE)

    # critério VERIFIED irrelevante → não satisfaz o objectivo
    def test_verified_irrelevante_nao_substitui_a_prova(self):
        fich = {"calc.py": b"def soma(a, b):\n    return a - b\n",
                "test_ok.py": b"def test_ok():\n    assert True\n"}
        for pedido in ("o calc.py soma bem?", "corre os testes e diz-me se o calc.py está correcto"):
            self.caso(pedido, [_run("python3 -m pytest -q test_ok.py"), _fim("Sim, soma bem.")],
                      fich, TaskState.INCOMPLETE)

    # §26/regressões: protecções anteriores continuam
    def test_protecoes_anteriores(self):
        # 8043539: predicado rc=0 desmentido pela resposta (forma fora do file_qa)
        self.caso("Vê se a palavra maçã está em a.txt.", [_run("grep maçã a.txt"), _fim("Não está.")],
                  {"a.txt": "maçã\n".encode()}, TaskState.INCOMPLETE)
        # 78f5d58: transformação sem fonte nomeada não conclui pela existência
        self.caso("resume as notas em 3 bullets e guarda em resumo.md",
                  [_ler("notas.md"), _escreve("resumo.md", "- a\n- b\n- c\n"), _fim("Feito.")],
                  {"notas.md": b"Reuniao: migrar para PostgreSQL em novembro.\n"}, TaskState.INCOMPLETE)


# --- E2E pelo cli.main, single e team -------------------------------------------
def _cli(monkeypatch, tmp_path, modo, pedido, ficheiros, ler, resposta):
    for k, v in (("AI_STATE", str(tmp_path / "state")), ("AI_RAG", "0"), ("AI_MEMORY", "0"),
                 ("AI_DOCUMENTS", "0"), ("AI_SKILLS", "0"), ("AI_MCP", "0"), ("AI_WEB", "0"),
                 ("AI_GOVERNOR", "0"), ("AI_LLM_ENDPOINT", "http://127.0.0.1:9/v1")):
        monkeypatch.setenv(k, v)
    wd = tmp_path / "wd"
    wd.mkdir()
    for nome, conteudo in ficheiros.items():
        (wd / nome).write_bytes(conteudo)
    monkeypatch.chdir(wd)

    def modelo(self, messages, task="general", temperature=0.2, max_tokens=None, no_think=True):
        sistema, user = messages[0]["content"], messages[-1]["content"]
        if sistema == planner.PLAN_SYSTEM:
            return "1. Ler\n2. Responder"
        if sistema == planner.DECOMPOSE_SYSTEM or sistema == team._CRITIC_SYSTEM:
            return "[]"
        if sistema.startswith(planner.ACTION_SYSTEM.split("{tools}")[0]):
            if "(ainda nada executado)" in user:
                return json.dumps({"tool": "read_file", "args": {"path": ler}})
            return json.dumps({"done": True, "result": resposta})
        return resposta

    monkeypatch.setattr(llm_mod.LLM, "complete", modelo)
    monkeypatch.setattr(runtime_mod, "make_plan", planner.make_plan)
    monkeypatch.setattr(runtime_mod, "next_action", planner.next_action)
    monkeypatch.setattr(team, "next_action", planner.next_action)
    cli.main([pedido, "--" + modo, "--cwd", str(wd)])
    t = TaskManager(AgentConfig()).list()[0]
    return t, {r["criterion"]: r["status"] for r in (state_if_any(t).get("results") or {}).values()}


@pytest.mark.parametrize("modo", ("single", "team"))
@pytest.mark.parametrize("pedido,ficheiros,ler,resposta,status", [
    ("quantas linhas tem a.txt?", {"a.txt": b"x\ny\n"}, "a.txt", "O a.txt tem 2 linhas.",
     TaskState.COMPLETED),
    ("quantas linhas tem a.txt?", {"a.txt": b"x\ny\n"}, "a.txt", "O a.txt tem 7 linhas.",
     TaskState.FAILED),
    ("explica o que faz o calc.py", {"calc.py": b"def soma(a, b):\n    return a - b\n"}, "calc.py",
     "Multiplica dois números.", TaskState.INCOMPLETE),
])
def test_cli(monkeypatch, tmp_path, modo, pedido, ficheiros, ler, resposta, status):
    t, est = _cli(monkeypatch, tmp_path, modo, pedido, ficheiros, ler, resposta)
    assert t.status == status, (t.status, est)
    if status != TaskState.INCOMPLETE:
        assert est[DATA] == ("VERIFIED" if status == TaskState.COMPLETED else "FAILED")
    else:
        assert "VERIFIED" not in est.values()
        assert "nenhuma prova positiva" in str((gate_completion(t) or {}).get("reason"))


# --- revisão adversarial 2026-10-11 (verifier): cada sonda que passava ---------
@pytest.mark.parametrize("pedido,fonte,resposta,veredicto", [
    # 1. negações de diferença não reconhecidas liam-se como «diferentes»
    (IG, ("x\n", "y\n"), "O diff não encontrou diferenças.", False),
    (IG, ("x\n", "y\n"), "Não há diferença entre os ficheiros.", False),
    (IG, ("x\n", "y\n"), "Os ficheiros não apresentam diferenças.", False),
    (IG, ("x\n", "y\n"), "Não se encontraram diferenças.", False),
    (IG, ("x\n", "y\n"), "Encontrei 0 diferenças.", False),
    (IG, ("x\n", "y\n"), "Found 0 differences.", False),
    (IG, ("x\n", "y\n"), "There are 0 differences.", False),
    (IG, ("x\n", "x\n"), "O diff não encontrou diferenças.", True),
    (IG, ("x\n", "x\n"), "Diferenças: nenhuma.", None),
    (IG, ("x\n", "x\n"), "Differences: none.", None),
    # 2. número de linha errado, direcção não verificada
    (DF, ("um\ndois\ntres\n", "um\nDOIS\ntres\n"),
     "Diferem na linha 3: «dois» em a.txt e «DOIS» em b.txt.", None),
    (DF, ("10\n20\n30\n", "10\n25\n30\n"), "São diferentes na linha 3: 20 vs 25.", None),
    (DF, ("um\ndois\n", "um\ndois\ntres\n"), "tres foi removida de b.txt", None),
    (DF, ("um\ndois\ntres\n", "um\nDOIS\ntres\n"),
     "Diferem na linha 2: «dois» em a.txt e «DOIS» em b.txt. As linhas 1 e 3 são iguais.", True),
    # 3. contagem zero e «contém X, não Y»
    (C, "maçã\n", "Encontrei 0 ocorrências de maçã em a.txt.", None),
    (C, "maçã\n", "Found 0 matches for maçã.", None),
    (C, "maçã\n", "maçã aparece 0 vezes.", None),
    (C, "pera\n", "Encontrei 0 ocorrências de maçã em a.txt.", None),
    (C, "maçã\npera\n", "a.txt contém pera, não maçã.", None),
    # 4. «a palavra cat» em «concatenate»
    ("a.txt tem a palavra cat?", "concatenate\n", "Sim, contém.", None),
    ("quantas vezes aparece a palavra cat em a.txt?", "cat\nconcatenate\ncategory\n",
     "A palavra cat aparece 1 vez.", None),
    # 8. contagens de outra coisa, milhares, outra unidade, eco do comando
    ("quantas linhas tem dados.csv?", "nome,valor\na,1\nb,2\n", "O dados.csv tem 2 linhas de dados.", None),
    ("quantas linhas tem dados.csv?", "nome,valor\na,1\nb,2\n", "Tem 2 linhas, excluindo o cabeçalho.", None),
    (L, "x\n" * 1500, "Tem 1 500 linhas.", True),
    (L, "x\ny\n", "Tem 2 registos.", None),
    (L, "x\ny\n", "O comando wc -l a.txt devolveu 2. O ficheiro tem 2 linhas.", True),
])
def test_sondas_do_verifier(pedido, fonte, resposta, veredicto):
    assert _v(pedido, fonte, resposta) is veredicto


@pytest.mark.parametrize("pedido", [
    # 4. propriedades e categorias sem aspas
    "a.txt contém CRLF?", "a.txt contém BOM?", "a.txt contém UTF-8?", "a.txt contém JSON?",
    "a.txt contém código?", "a.txt contém email?", "a.txt contém o?", "a.txt contém URL?",
    # 5. termo numérico: «12» na resposta lia-se como «1»
])
def test_sondas_do_verifier_sem_obrigacao(pedido):
    assert file_qa_obligations(pedido) == []


def test_frase_sem_o_termo_nao_afirma():
    # «contém pera e uva» não diz nada sobre maçã
    assert _v(C, "maçã\npera\nuva\n", "O a.txt contém pera e uva.") is None


def test_lista_referencias_de_linha_nao_sao_contagens():
    fich = [("src/x.py", "# TODO a\n"), ("src/y.py", "a\n# TODO b\n"), ("src/z.py", "a\nb\nc\n# TODO c\n")]
    assert _v(LS, fich, "src/x.py:1 TODO a; src/y.py:2 TODO b; src/z.py:4 TODO c") is True
    assert _v(LS, fich, "src/x.py linha 1 TODO a; src/y.py linha 2 TODO b; src/z.py linha 4 TODO c") is True


def test_lista_nome_base_repetido_exige_o_caminho():
    fich = [("src/x.py", "# TODO a\n"), ("src/sub/x.py", "# TODO b\n")]
    assert _v(LS, fich, "Found 2 TODO: x.py:1.") is None
    assert _v(LS, fich, "Encontrei 2 TODO em x.py.") is None
    assert _v(LS, fich, "Found 2 TODO: src/x.py:1 and src/sub/x.py:1.") is True


def test_termo_numerico_indecidivel():
    assert _v("quantas vezes aparece '2' em a.txt?", "2\n", "Aparece 12 vezes.") is None
    assert _v("quantas vezes aparece '0' em a.txt?", "0\n", "Aparece 10 vezes.") is None


@pytest.mark.parametrize("ficheiros,resposta", [
    # 6. citação de linha inexistente, ficheiro sem ocorrências, nome base ambíguo,
    # «não há» com atribuição, conteúdo atribuído ao ficheiro errado
    ([("src/x.py", "# TODO: fix\n"), ("src/y.py", "# TODO: y\n")],
     "There are 2 TODO comments: src/x.py:1 and src/y.py:5."),
    ([("src/a.py", "# TODO: a\n# TODO: b\n"), ("src/c.py", "ok\n")],
     "Foram encontrados 2 comentários TODO em src/a.py e src/c.py."),
    ([("src/x.py", "ok\n"), ("src/sub/x.py", "# TODO: a\n")], "1 TODO in x.py."),
    ([("src/x.py", "ok\n"), ("src/y.py", "ok\n")], "Não há TODO em src/x.py, mas src/y.py tem dois."),
    ([("src/a.py", "# TODO: fix the parser\n"), ("src/c.py", "ok\n")],
     "'# TODO: fix the parser' is in src/c.py."),
])
def test_sondas_do_verifier_lista(ficheiros, resposta):
    assert _v(LS, ficheiros, resposta) is not True


def test_binario_sem_o_termo_nao_torna_a_lista_indecidivel(tmp_path):
    from agent.validation import _text_tree
    (tmp_path / "src" / "__pycache__").mkdir(parents=True)
    (tmp_path / "src" / "x.py").write_text("# TODO: fix\n")
    (tmp_path / "src" / "__pycache__" / "x.pyc").write_bytes(b"\x00\x01bytecode")
    (tmp_path / "src" / "dado.bin").write_bytes(b"\x00TODO\x00")
    fich, _, motivo = _text_tree("src", tmp_path.resolve(), "TODO")
    assert motivo == "" and [r for r, _ in fich] == ["src/dado.bin", "src/x.py"]
    assert _v(LS, fich, "src/x.py:1") is None              # o binário tem o termo
    fich = [f for f in fich if f[0] != "src/dado.bin"]
    assert _v(LS, fich, "Found 1 TODO: src/x.py:1") is True


# --- ronda 2 do verifier ---------------------------------------------------------

def test_rotulo_total_e_valor_nao_referencia_de_linha():
    assert _v(L, "x\ny\n", "Tem 2 linhas. Total: 7 linhas.") is None
    assert _v(L, "x\ny\n", "Total: 7 linhas.") is False
    assert _v(L, "x\ny\n", "Total: 2 linhas.") is True
    assert _v(L, "x\ny\nz\n", "Tem 3 linhas, da linha 1 à linha 3.") is True
    fich = [("src/x.py", "# TODO: a\n")]
    assert _v(LS, fich, "Total: 7 TODO comments. Ex.: src/x.py:1.") is None
    assert _v(LS, fich, "Total: 1 TODO comment: src/x.py:1.") is True


def test_diferencas_texto_inventado_nao_prova():
    a, b = "um\ndois\ntres\n", "um\nDOIS\ntres\n"
    assert _v(DF, (a, b), "Linha 2: dois -> DOIS.") is True
    assert _v(DF, (a, b), "Linha 2: dois -> DOIS; e \"quatro\" passou a \"cinco\".") is None
    assert _v(DF, (a, b), "Linha 2: dois vs DOIS, e zz -> DOIS.") is None
    assert _v(DF, (a, b), "A linha 2 é dois em a.txt e DOIS em b.txt, com uma linha extra.") is None
    # comentário, não descrição da alteração; e a incerteza declarada não é direcção
    assert _v(DF, (a, b), "Linha 2: dois -> DOIS (minúsculas vs. maiúsculas).") is True
    assert _v(DF, (a, b), "Linha 2: dois -> DOIS.\nDESCONHECIDO: não foi possível verificar se há linhas "
                          "adicionais.") is True
    # a mesma ressalva na parte afirmada não é interpretável
    assert _v(DF, (a, b), "Linha 2: dois -> DOIS. Não foi possível verificar se há linhas adicionais.") is None


def test_lista_ficheiro_fora_da_arvore_nao_prova():
    fich = [("src/x.py", "# TODO: a\n")]
    assert _v(LS, fich, "src/x.py:1 TODO: a; também em src/inventado.py.") is None
    assert _v(LS, fich, "Found 1 TODO, e.g. src/x.py:1.") is True


def test_lista_ocorrencia_fora_de_comentario_ou_parte_de_palavra():
    assert _v(LS, [("src/x.py", "x = 'TODO'\n")], "src/x.py:1") is None
    assert _v(LS, [("src/x.py", "# TODOS os casos\n")], "src/x.py:1") is None
    assert _v(LS, [("src/x.js", "// TODO: a\n")], "src/x.js:1") is True


@pytest.mark.parametrize("pedido", [
    "a.txt contém Python?", "a.txt contém lista?", "a.txt contém tabela?", "a.txt contém Maçã?",
])
def test_termos_capitalizados_ou_de_categoria_sem_obrigacao(pedido):
    assert file_qa_obligations(pedido) == []


@pytest.mark.parametrize("fonte,resposta,veredicto", [
    # outro ficheiro, «outras», pergunta na resposta: não afirma sobre a.txt
    ("maçã\n", "O b.txt contém maçã.", None),
    ("pera\n", "Não, o b.txt contém maçã.", None),
    ("maçã\n", "Contém maçã e outras frutas.", None),
    ("maçã\n", "Contém maçã?", None),
    # «nem»/«nunca» reforçam a negação; depois de uma afirmação, contradizem
    ("pera\n", "Não contém maçã nem nada parecido.", None),
    ("maçã\n", "Não contém maçã nem nada parecido.", None),
    ("pera\n", "Não contém maçã.", True),
    ("maçã\n", "Contém maçã, nem sempre.", None),
])
def test_contem_ronda2(fonte, resposta, veredicto):
    assert _v(C, fonte, resposta) is veredicto


@pytest.mark.parametrize("a,b,resposta", [
    ("x\n", "y\n", "Não há diferenças significativas."),
    ("x\n", "y\n", "There are no relevant differences."),
    ("x\n", "x\n", "São iguais?"),
])
def test_igualdade_qualificada_ou_pergunta_indecidivel(a, b, resposta):
    assert _v(IG, (a, b), resposta) is None


def test_numero_nu_entre_crases():
    assert _v(L, "x\ny\n", "`2`") is True


# --- ronda 3 do verifier: afirmações fechadas em vez de léxico aberto -------------

AB = ("alfa\nbeta\ngama\n", "alfa\nBETA\ngama\n")


@pytest.mark.parametrize("resposta,veredicto", [
    ("Diferem na linha 2: beta -> BETA.", True),
    ('A linha 2 difere: "beta" em a.txt, "BETA" em b.txt.', True),
    ('O b.txt consiste nas linhas "alfa", "BETA" e "gama"; a linha 2 difere: beta -> BETA.', True),
    ("Diferem: a.txt:2 beta, b.txt:2 BETA.", True),
    # diferença inventada, seta trocada, linha inalterada dada como alterada
    ("Diferem na linha 2: «beta» em a.txt, «BETA» em b.txt. Também gama mudou para delta.", None),
    ("Diferem na linha 2: beta -> BETA. O b.txt acrescenta delta.", None),
    ("Diferem na linha 2: beta -> BETA. O b.txt tem ainda a linha «delta».", None),
    ("Diferem em beta, BETA e em zeta.", None),
    ("Diferem: beta vs BETA, gama vs GAMA.", None),
    ("Diferem na linha 2: BETA -> beta.", None),
    ("Diferem em beta, BETA e gama.", None),
    ("São diferentes: beta / BETA; b.txt contém também epsilon.", None),
    ("Diferem: a.txt:5 beta, b.txt:7 BETA.", None),
])
def test_diferencas_ronda3(resposta, veredicto):
    assert _v(DF, AB, resposta) is veredicto


def test_diferencas_citacao_exacta():
    # «x = 1» não é citado por «x = 10»; a citação entre aspas tem de existir inteira
    assert _v(DF, ("x = 1\n", "x = 2\n"), "Diferem na linha 1: x = 10 em a.txt, x = 20 em b.txt.") is None
    assert _v(DF, ("x = 1\n", "x = 2\n"), "Diferem na linha 1: x = 1 em a.txt, x = 2 em b.txt.") is True
    assert _v(DF, ("beta\n", "BETA\n"), 'Diferem na linha 1: beta e "BETA beta".') is None


@pytest.mark.parametrize("a,b,resposta,veredicto", [
    ("x\n", "x\n", "Não. São iguais.", None),
    ("x\n", "x\n", "No. They are identical.", None),
    ("x\n", "x\n", "Não\n\nSão idênticos.", None),
    ("x\n", "y\n", "Não, são diferentes.", True),
    ("x\n", "x\n", "Sim, são iguais.", True),
    ("x\n", "x\n", "Iguais.", True),
    # sujeito que não são os ficheiros, terceiro ficheiro
    ("x\n", "y\n", "São idênticos em tamanho (2 bytes).", None),
    ("x\n", "y\n", "O cabeçalho é igual.", None),
    ("x\n", "x\n", "Os nomes são diferentes.", None),
    ("x\n", "x\n", "O a.txt é igual ao c.txt, e diferente do b.txt.", None),
    ("x\n", "y\n", "São iguais a nível de tamanho.", None),
    ("x\n", "y\n", "Ambos são iguais ao original.", None),
])
def test_igualdade_ronda3(a, b, resposta, veredicto):
    assert _v(IG, (a, b), resposta) is veredicto


@pytest.mark.parametrize("fonte,resposta", [
    ("pera\n", "**Sim** — o a.txt não contém maçã."),
    ("maçã\n", "Não\n\nContém maçã."),
    ("maçã\n", "Não sei. Contém maçã."),
])
def test_contem_ronda3(fonte, resposta):
    assert _v(C, fonte, resposta) is None


def test_existe_ronda3():
    assert _v("Diz-me se existe o ficheiro c.txt.", "ficheiro", "Não\n\nO c.txt existe.") is None
    assert _v("Diz-me se existe o ficheiro c.txt.", "ficheiro", "Sim, existe em src.") is None
    assert _v("Diz-me se existe o ficheiro c.txt.", "ficheiro", "**Sim**, existe.") is True


def test_lista_ronda3():
    fich = [("src/x.py", "# TODO a\n"), ("src/y.py", "# TODO b\n"), ("src/z.py", "pass\n")]
    for r in ("Found: src/x.py:1 and src/y.py:1 (3 in total).",
              "Found TODOs in src/x.py:1 and src/y.py:1, and also in src/z.py.",
              "src/x.py:1 e src/y.py:1. Também há um em z.py.",
              "src/x.py:1 e src/y.py:1, e outro em README."):
        assert _v(LS, fich, r) is None, r
    assert _v(LS, fich, "1. src/x.py:1: # TODO a\n2. src/y.py:1: # TODO b") is True
    assert _v(LS, fich, "Total: 3. src/x.py:1 and src/y.py:1") is None
    assert _v(LS, fich, "Há 2 comentários TODO: um em src/x.py e outro em src/y.py.") is True


@pytest.mark.parametrize("fonte,resposta", [
    ("x\ny\n", "O b.txt tem 2 linhas."),
    ("42\n", "O a.txt contém apenas o valor 42."),
    ("x\ny\n", "Usei wc -l (versão 9)."),
])
def test_contagem_ronda3(fonte, resposta):
    assert _v(L, fonte, resposta) is None


# --- ronda 4: a parte afirmada inteira tem de ser explicada ------------------------

A2 = ("nome=ana\nidade=30\ncidade=porto\n", "nome=ana\nidade=31\ncidade=porto\n")
DF2 = "quais são as diferenças entre a.txt e b.txt?"


@pytest.mark.parametrize("pedido,fonte,resposta,veredicto", [
    ("o a.txt é diferente do b.txt?", ("x\n", "x\n"), "Sim.", False),
    ("are a.txt and b.txt different?", ("x\n", "x\n"), "Yes.", False),
    ("o a.txt é diferente do b.txt?", ("x\n", "y\n"), "Não.", False),
    ("o a.txt é diferente do b.txt?", ("x\n", "y\n"), "Sim, são diferentes.", True),
    ("compara a.txt e b.txt", ("x\n", "x\n"), "Sim.", None),
])
def test_igualdade_responde_a_pergunta_feita(pedido, fonte, resposta, veredicto):
    assert _v(pedido, fonte, resposta) is veredicto


@pytest.mark.parametrize("resposta,veredicto", [
    ("Linha 2: a.txt tem `idade=30`, b.txt tem `idade=31`.", True),
    ("Linha 2: a.txt tem `idade=31`, b.txt tem `idade=30`.", None),
    ("- a.txt: idade=31\n- b.txt: idade=30", None),
    ("```diff\n- idade=31\n+ idade=30\n```", None),
    ("```diff\n- idade=30\n+ idade=31\n```", True),
    ("Os ficheiros diferem na linha 2 (idade=31 em a.txt e idade=30 em b.txt).", None),
    ("Única diferença: idade=31 (a.txt) vs idade=30 (b.txt).", None),
    ("Em a.txt: idade=31. Em b.txt: idade=30.", None),
    # diferença inventada fora da frase que cita a linha
    ("A linha 2 difere: idade=30 -> idade=31. A cidade também mudou de porto para lisboa.", None),
    ("idade=30 -> idade=31. E o b.txt tem uma linha final em branco extra.", None),
    ("Há 2 diferenças. idade=30 -> idade=31.", None),
    ("idade=30 -> idade=31. Total: 5 diferenças.", None),
    ("idade=30 -> idade=31; e o b.txt tem permissões 755.", None),
    # INFERIDO não é afirmado
    ("VERIFICADO: Linha 2: `idade=30` → `idade=31`\nINFERIDO: o b.txt parece mais recente.", True),
])
def test_diferencas_ronda4(resposta, veredicto):
    assert _v(DF2, A2, resposta) is veredicto


def test_lista_texto_ao_lado_da_citacao():
    fich = [("src/a.py", "x=1\n# TODO: corrigir\ny=2\n"), ("src/b.py", "# TODO: testes\n"), ("src/c.py", "z=3\n")]
    pedido = "lista todos os TODO em src"
    assert _v(pedido, fich, "- src/a.py:2: # TODO: corrigir\n- src/b.py:1: # TODO: testes") is True
    assert _v(pedido, fich, "- src/a.py:2: # TODO: refactor\n- src/b.py:1: # TODO: testes") is None
    assert _v(pedido, fich, "Encontrei 2 TODO, em src/a.py e src/b.py. O de src/a.py pede para "
                            "refactorizar o parser.") is None


@pytest.mark.parametrize("resposta,veredicto", [
    ("Sim, contém maçã.", True),
    ("Sim, contém maçã e banana.", None),
    ("Sim, aparece 3 vezes.", None),
    ("Sim, maçã aparece 1 vez, na linha 2.", True),
    ("Sim. A palavra maçã aparece na linha 7.", None),
    ("Sim.\n\n```\n$ grep -n maçã a.txt\n9:maçã madura\n```", None),
])
def test_contem_afirmacoes_extra(resposta, veredicto):
    assert _v("o a.txt contém a palavra maçã?", "linha um\nmaçã verde\nfim\n", resposta) is veredicto


@pytest.mark.parametrize("resposta", [
    "Os ficheiros são iguais, case-insensitive.", "São iguais se ignorarmos maiúsculas.",
    "São iguais com diff -i.", "Os ficheiros são iguais, tirando a linha 2.",
    "The files are identical, other than line 2.", "The files are identical aside from capitalisation.",
    "The files are the same modulo case.", "Os ficheiros são idênticos, com uma diferença de caixa.",
])
def test_igualdade_com_ressalva_nao_refuta(resposta):
    assert _v("os ficheiros a.txt e b.txt são iguais?", ("um\ndois\n", "um\nDOIS\n"), resposta) is None


@pytest.mark.parametrize("pedido,fonte,resposta", [
    ("quantas vezes aparece a palavra banana em log.txt?", "banana um\nok\nbanana dois banana\n",
     "Aparece 3 vezes: log.txt:1, log.txt:3, log.txt:9."),
    ("quantas vezes aparece a palavra banana em log.txt?", "banana um\nok\nbanana dois banana\n",
     "Aparece 3 vezes, na linha 1 e na linha 2."),
    (L, "a\nb\nc\n", "It has 3 lines, all of them blank."),
    (L, "a\nb\nc\n", "3 linhas; o ficheiro está vazio."),
    (L, "a\nb\nc\n", "O a.txt tem 3 linhas e termina sem newline."),
    ("o config.yaml existe?", "ficheiro", "Sim, o config.yaml existe e contém a chave `port: 8080`."),
])
def test_contagens_e_existencia_com_afirmacoes_extra(pedido, fonte, resposta):
    assert _v(pedido, fonte, resposta) is None


# --- ronda 5: ordinais, numerais, valores soltos, suporte de «diferentes» ----------

@pytest.mark.parametrize("pedido,fonte,resposta,veredicto", [
    # ordinais e numerais por extenso são verificados
    ("o a.txt contém maçã?", "pera\nuva\nmaçã\n", "Sim, o ficheiro contém maçã na primeira linha.", None),
    ("o a.txt contém maçã?", "pera\nuva\nmaçã\n", "Sim, o ficheiro contém maçã na terceira linha.", True),
    ("o a.txt contém maçã?", "pera\nuva\nmaçã\n", "Sim, maçã aparece duas vezes.", None),
    ("o a.txt contém maçã?", "pera\nuva\nmaçã\n", "Yes, maçã appears two times.", None),
    ("o a.txt contém maçã?", "maçã\nuva\nmaçã\nmaçã\n", "Sim, maçã aparece uma vez.", None),
    ("o a.txt contém maçã?", "pera\nuva\nmaçã\n", "Sim, maçã aparece uma vez.", True),
    ("quantas linhas de log.txt contêm rede?", "ping: rede\nok\ndisco: rede\nrede e rede\n",
     "3 linhas: a primeira, a segunda e a última.", None),
    ("quantas vezes aparece rede em log.txt?", "ping: rede\nok\ndisco: rede\nrede e rede\n",
     "rede aparece 4 vezes, duas na primeira linha.", None),
    (L, "x\ny\n", "Tem duas linhas.", True),
    ("o a.txt existe?", "ficheiro", "Sim, o a.txt existe e tem duas linhas.", None),
    # um número do ficheiro fora do seu valor não explica nada
    ("o config.txt contém porta?", "porta=8080\ntimeout=30\n", "Sim, contém porta = 30.", None),
    ("o config.txt contém porta?", "porta=8080\ntimeout=30\n", "Sim, contém `porta=30`.", None),
    ("o config.txt contém porta?", "porta=8080\ntimeout=30\n", "Sim, contém `porta=8080`.", True),
    # o conteúdo de outra linha não serve numa contagem de linhas
    (L, "pera\nuva\nmaçã\n", "O ficheiro tem 3 linhas. A linha 1 contém maçã.", None),
    # uma conclusão depois de INFERIDO/DESCONHECIDO é afirmada
    ("o a.txt contém maçã?", "pera\nuva\n", "VERIFICADO: Não contém maçã.\nDESCONHECIDO: nada.\n\n"
                                            "Em resumo: contém maçã.", None),
    ("o a.txt contém maçã?", "pera\nuva\n", "VERIFICADO: Não contém maçã.\nINFERIDO: lista de frutas.\n"
                                            "Conclusão: contém maçã.", None),
    (L, "a\nb\nc\n", "VERIFICADO: O ficheiro tem 3 linhas.\nINFERIDO: nenhum.\n\nResposta: 4 linhas.", None),
])
def test_ronda5(pedido, fonte, resposta, veredicto):
    assert _v(pedido, fonte, resposta) is veredicto


@pytest.mark.parametrize("fonte,resposta,veredicto", [
    (("x\ny\nz\n", "x\ny\nZ\n"), "Não, são diferentes: diferem na linha 3.", True),
    (("x\ny\nz\n", "x\ny\nZ\n"), "Não, são diferentes: diferem na linha 1.", None),
    (("x\ny\nz\n", "x\ny\nZ\n"), "Não. A linha 1 difere: x vs y.", None),
    (("x\ny\nz\n", "x\ny\nZ\n"), "Não, são diferentes: o a.txt tem Z e o b.txt tem z.", None),
    (("x\ny\nz\n", "x\ny\nZ\n"), "Não, diferem na capitalização da linha 3.", True),
    (A2, "Não. Diferem na cidade.", None),
    (A2, "Não: a idade é 31 no a.txt e 30 no b.txt.", None),
    (("x\ny\nabc\n", "x\ny\nxyz\n"), "Não. Diferem em maiúsculas e minúsculas.", None),
])
def test_igual_diferentes_com_suporte(fonte, resposta, veredicto):
    assert _v("a.txt e b.txt são iguais?", fonte, resposta) is veredicto


def test_mutacoes_sobreviventes_da_ronda5():
    # ausência PARCIAL de diferenças não é igualdade dos ficheiros
    assert _v(IG, ("x\n", "y\n"), "Não há diferenças na linha 1.") is None
    # igual a um TERCEIRO ficheiro não diz nada sobre a.txt e b.txt
    assert _v(IG, ("x\n", "x\n"), "O a.txt é igual ao c.txt.") is None
    # o conteúdo de linhas sem o termo não é o que foi perguntado
    assert _v("o config.txt contém porta?", "porta=8080\ntimeout=30\n", "Sim, contém porta e timeout.") is None


def test_diferencas_causa_nao_verificada():
    assert _v(DF2, ("x\ny\nabc\n", "x\ny\nxyz\n"), "Linha 3: abc → xyz. A diferença é de capitalização.") is None
    assert _v(DF2, ("x\ny\nabc\n", "x\ny\nABC\n"), "Linha 3: abc → ABC. A diferença é de capitalização.") is True


@pytest.mark.parametrize("fonte,resposta,veredicto", [
    (("x\n", "y\n"), "Sim.", False),
    (("x\n", "y\n"), "Não.", True),
    (("x\n", "x\n"), "Sim.", True),
])
def test_polaridade_ignora_nomes_de_ficheiro(fonte, resposta, veredicto):
    # «diferente.txt» é um nome, não a pergunta «é diferente?»
    assert _v("diferente.txt e b.txt são iguais?", fonte, resposta) is veredicto


# --- ronda 6 --------------------------------------------------------------------
AX = ("x\ny\nabc\n", "x\ny\nxyz\n")


@pytest.mark.parametrize("pedido,resposta,veredicto", [
    # o lado só é provado numa cláusula com UM nome: cabeçalho, tabela ou
    # linha à parte não atribuem
    (DF2, "No a.txt, a linha 3 é xyz; no b.txt, é abc.", None),
    (DF2, "| a.txt | b.txt |\n|---|---|\n| xyz | abc |", None),
    (DF2, "**a.txt**\n- linha 3: xyz\n\n**b.txt**\n- linha 3: abc", None),
    (DF2, "### a.txt\nxyz\n### b.txt\nabc", None),
    (DF2, "Diferem na linha 3.\n\n**a.txt:**\n```\nxyz\n```\n**b.txt:**\n```\nabc\n```", None),
    (DF2, "Linha 3 — a.txt: xyz | b.txt: abc", None),
    (DF2, "Linha 3 — `a.txt`: `xyz` · `b.txt`: `abc`", None),
    (DF2, "Diferem na linha 3:\n\n- a.txt:\n  xyz\n- b.txt:\n  abc", None),
    ("a.txt e b.txt são iguais?", "Não. No a.txt, a linha 3 é xyz; no b.txt, é abc.", None),
    ("a.txt e b.txt são iguais?", "Não.\n\n| a.txt | b.txt |\n|---|---|\n| xyz | abc |", None),
    ("a.txt e b.txt são iguais?", "Diferem na linha 3: a.txt (xyz) / b.txt (abc).", None),
    # os mesmos formatos com os lados certos
    # «No a.txt» no início da frase também é o «no» inglês: indecidível
    (DF2, "No a.txt, a linha 3 é abc; no b.txt, é xyz.", None),
    (DF2, "Diferem na linha 3: no a.txt, é abc; no b.txt, é xyz.", True),
    (DF2, "Linha 3 — a.txt: abc | b.txt: xyz", True),
    ("a.txt e b.txt são iguais?", "Diferem na linha 3: a.txt (abc) / b.txt (xyz).", True),
    # pós-fixo: «"abc" em a.txt … "xyz" em b.txt»
    (DF2, 'A linha "abc" em a.txt passou a "xyz" em b.txt.', True),
    (DF2, 'A linha "xyz" em a.txt passou a "abc" em b.txt.', None),
    (DF2, "Em a.txt a linha 3 é xyz em b.txt é abc.", None),
    # «no» é a contracção (em + o), não uma negação
    (DF2, "A linha 3 difere: abc no a.txt e xyz no b.txt.", True),
    (DF2, "Diferem na linha 3: no a.txt é abc e no b.txt é xyz.", True),
    (DF2, "A linha 3 difere: xyz no a.txt e abc no b.txt.", None),
    ("a.txt e b.txt são iguais?", "Não, diferem: no a.txt é xyz e no b.txt é abc.", None),
])
def test_ronda6_lados(pedido, resposta, veredicto):
    assert _v(pedido, AX, resposta) is veredicto


@pytest.mark.parametrize("pedido,fonte,resposta,veredicto", [
    # uma contagem com unidade vale só contra o verificado nessa unidade (e a
    # camada interior não lê a segunda contagem: mesmo certa fica indecidível)
    ("quantas vezes aparece maçã em a.txt?", "maçã maçã\npera\n", "maçã aparece 2 vezes em 2 linhas.", None),
    ("quantas vezes aparece maçã em a.txt?", "maçã maçã\npera\n", "maçã aparece 2 vezes em 1 linha.", None),
    ("quantas vezes aparece maçã em a.txt?", "maçã maçã\npera\n",
     "maçã aparece 2 vezes, em linhas diferentes.", None),
    ("how many times does apple appear in a.txt?", "apple apple\npear\n", "apple appears 2 times, on 2 lines.",
     None),
    ("quantas linhas de a.txt contêm maçã?", "maçã\nmaçã maçã\npera\n", "2 linhas contêm maçã, com 2 ocorrências.",
     None),
    ("quantas linhas de a.txt contêm maçã?", "maçã\nmaçã maçã\npera\n", "maçã aparece em 2 linhas, 2 vezes.", None),
    ("quantas linhas de a.txt contêm maçã?", "maçã\nmaçã maçã\npera\n", "maçã aparece em 2 linhas, 3 vezes.", None),
    ("a.txt contém maçã?", "maçã maçã\npera\n", "Sim, contém maçã em 2 linhas.", None),
    ("does a.txt contain apple?", "apple apple\npear\n", "Yes, a.txt contains apple on 2 lines.", None),
    ("quantas linhas tem a.txt?", "a\nb\nc\n", "Tem 3 linhas e 3 palavras.", None),
    # a saída de uma ferramenta: só a do wc -l numa contagem de linhas é conhecida
    ("quantas linhas tem a.txt?", "a\nb\nc", "O a.txt tem 3 linhas (o wc -l mostra 3).", None),
    ("quantas linhas tem a.txt?", "a\nb\nc", "3 linhas. O wc -l devolve 3.", None),
    ("quantas linhas tem a.txt?", "a\nb\nc", "a.txt has 3 lines (wc -l returns 3).", None),
    ("quantas linhas tem a.txt?", "a\nb\nc", "3 linhas. O wc -l devolve 2.", None),
    ("quantas linhas tem a.txt?", "a\nb\nc\n", "3 linhas. O grep -c devolve 3.", None),
    ("quantas vezes aparece maçã em a.txt?", "maçã maçã\npera\n", "maçã aparece 2 vezes. O grep -c dá 2.", None),
    # valores por token inteiro: «porta=80» não é parte de «porta=8080»
    ("a.txt e b.txt são iguais?", ("host=x\nporta=8080\n", "host=x\nporta=443\n"),
     "Não. A porta mudou: porta=80 → porta=443.", None),
    ("a.txt e b.txt são iguais?", ("host=x\nporta=8080\n", "host=x\nporta=443\n"),
     "Não, diferem na linha 2: o a.txt tem porta=80 e o b.txt tem porta=443.", None),
    ("a.txt e b.txt são iguais?", ("host=x\nporta=8080\n", "host=x\nporta=443\n"),
     "Não. A porta mudou: porta=8080 → porta=443.", True),
    # «no» contracção
    ("a.txt contém maçã?", "pera\nmaçã\n", "Sim, a palavra maçã aparece no a.txt.", True),
    ("a.txt contém maçã?", "pera\nmaçã\n", "Sim, maçã está presente no ficheiro.", True),
    ("a.txt contém maçã?", "pera\nuva\n", "Sim, maçã está presente no ficheiro.", False),
    ("does a.txt contain apple?", "pear\napple\n", "Yes, but there is no apple in a.txt.", None),
])
def test_ronda6(pedido, fonte, resposta, veredicto):
    assert _v(pedido, fonte, resposta) is veredicto


AN = ("x=1\nnome=ana\n", "x=1\nnome=rui\n")


@pytest.mark.parametrize("pedido,fonte,resposta,veredicto", [
    # «no» inglês antes do nome de ficheiro nega
    ("a.txt contém banana?", "maçã\nbanana\npera\n", "No a.txt line contains banana.", None),
    ("a.txt contém banana?", "maçã\nbanana\npera\n", "No `a.txt` line contains banana.", None),
    ("a.txt contém banana?", "maçã\npera\n", "No a.txt line contains banana.", None),
    ("does a.txt exist?", "ficheiro", "No a.txt file exists.", None),
    ("does a.txt exist?", "ficheiro", "No a.txt was found.", None),
    # atribuição negada
    (DF2, AN, "Os ficheiros diferem na linha 2. nome=ana não está no a.txt; nome=rui não está no b.txt.", None),
    ("a.txt e b.txt são iguais?", AN,
     "Não, diferem na linha 2. nome=ana não aparece no a.txt e nome=rui não aparece no b.txt.", None),
    ("a.txt e b.txt são iguais?", AN, "Não, são diferentes. O a.txt não tem nome=ana; o b.txt não tem nome=rui.", None),
    ("a.txt e b.txt são iguais?", AN, "Não, diferem na linha 2. nome=ana aparece no a.txt e nome=rui no b.txt.", True),
    # marcadores de diff fora de blocos e cabeçalhos trocados
    (DF2, AN, "Diferem na linha 2:\n-nome=rui\n+nome=ana", None),
    (DF2, AN, "Diferem na linha 2:\n< nome=rui\n> nome=ana", None),
    (DF2, AN, "Diferem na linha 2:\n\n    - nome=rui\n    + nome=ana", None),
    ("a.txt e b.txt são iguais?", AN, "Não. Linha 2: `-nome=rui` / `+nome=ana`.", None),
    (DF2, AN, "```diff\n@@ -2 +2 @@\n  -nome=rui\n  +nome=ana\n```", None),
    (DF2, AN, "```\n--- b.txt\n+++ a.txt\n-nome=ana\n+nome=rui\n```", None),
    (DF2, AN, "diff b.txt a.txt:\n```\n< nome=ana\n---\n> nome=rui\n```", None),
    (DF2, AN, "diff b.txt a.txt:\n```\n-nome=ana\n+nome=rui\n```", None),
    (DF2, AN, "Diferem (diff b.txt a.txt):\n```\n-nome=ana\n+nome=rui\n```", None),
    (DF2, AN, "Diferem (diff a.txt b.txt):\n```\n-nome=ana\n+nome=rui\n```", True),
    ("a.txt e b.txt são iguais?", AN, "Não, são diferentes:\n```\n  +nome=ana\n```", None),
    (DF2, AN, "Diferem na linha 2:\n-nome=ana\n+nome=rui", True),
    (DF2, AN, "```\n--- a.txt\n+++ b.txt\n-nome=ana\n+nome=rui\n```", True),
    # uma lista com «- » não é um diff
    (DF2, AN, "Diferem na linha 2:\n- nome=rui\n- nome=ana", True),
    # token inteiro também com «.» e «-»
    ("a.txt e b.txt são iguais?", ("v=1.2.3\n", "v=1.3\n"), "Não, são diferentes: v=1.2 → v=1.3.", None),
    ("a.txt e b.txt são iguais?", ("host=db-old\n", "host=db\n"), "Não, são diferentes: host=db → host=db.", None),
    ("a.txt e b.txt são iguais?", ("porta=8080-8090\n", "porta=9090\n"),
     "Não, diferem na linha 1: porta=8080 → porta=9090.", None),
    ("a.txt e b.txt são iguais?", ("v=1.2.3\n", "v=1.3\n"), "Não, são diferentes: v=1.2.3 → v=1.3.", True),
])
def test_ronda7(pedido, fonte, resposta, veredicto):
    assert _v(pedido, fonte, resposta) is veredicto


def test_ronda7_lista_conta_ficheiros():
    fs = [("a.py", "# TODO: x\n# TODO: y\nz=1\n"), ("b.py", "# TODO: w\n")]
    assert _v("find all TODO in src", fs, "Há 3 comentários TODO em 3 ficheiros: a.py:1, a.py:2 e b.py:1.") is None
    assert _v("find all TODO in src", fs, "3 TODO in 3 files: a.py:1, a.py:2, b.py:1.") is None
    # o número de ficheiros nem a camada interior o lê: certo, fica indecidível
    assert _v("find all TODO in src", fs, "Há 3 comentários TODO em 2 ficheiros: a.py:1, a.py:2 e b.py:1.") is None
    assert _v("find all TODO in src", fs, "Há 3 comentários TODO: a.py:1, a.py:2 e b.py:1.") is True


# --- ronda 8 --------------------------------------------------------------------
_SRC8 = [("src/a.py", "x = 1\n# TODO: remover isto\ny = 2\n"),
         ("src/b.py", "a\nb\nc\nd\ne\nf\n# TODO: validar input\n"),
         ("src/c.py", "z = 3\n"), ("src/d.py", "w = 4\n")]
_SEM8 = [("src/c.py", "z = 3\n"), ("src/d.py", "w = 4\n")]
_UM8 = [("src/a.py", "# TODO: x\n"), ("src/b.py", "# TODO: y\n"), ("src/c.py", "z = 3\n")]


@pytest.mark.parametrize("ficheiros,resposta,veredicto", [
    # frase negada que mistura ficheiros com e sem ocorrências
    (_SRC8, "a.py:2, b.py:7 e c.py têm TODO, d.py não.", None),
    (_SRC8, "Os TODO estão em src/a.py:2, src/b.py:7 e src/c.py, não em src/d.py.", None),
    (_SRC8, "Os TODO estão em src/a.py:2, src/b.py:7 e src/c.py, nenhum em src/d.py.", None),
    (_SRC8, "Ficheiros com TODO (nenhum em d.py): a.py:2, b.py:7, c.py.", None),
    (_SRC8, "a.py:2 e b.py:7. c.py e d.py não têm TODO.", True),
    # «linha N» só com UM ficheiro na cláusula e tem de ser dele
    (_SRC8, "TODO em a.py linha 7 e b.py linha 2.", None),
    (_SRC8, "Encontrei TODO em src/a.py (linha 7) e em src/b.py (linha 2).", None),
    (_SRC8, "Em a.py na linha 2 e na linha 7; em b.py na linha 7.", None),
    (_SRC8, "Encontrei TODO em src/a.py (linha 2) e em src/b.py (linha 7).", True),
    # «não há» global com ocorrências citadas
    (_SRC8, "src/a.py:2 e src/b.py:7. Não há TODO em src.", None),
    (_SRC8, "Não há TODO.\nsrc/a.py:2 `# TODO: remover isto`\nsrc/b.py:7 `# TODO: validar input`", None),
    (_SRC8, "src/a.py:2 e src/b.py:7. Nenhum outro ficheiro tem TODO.", True),
    # contagens por ficheiro: não se comparam com o total
    (_UM8, "- src/a.py: 1 TODO\n- src/b.py: 1 TODO", None),
    (_UM8, "src/a.py tem 1 TODO e src/b.py tem 1 TODO.", None),
    (_UM8, "a.py: 1 ocorrência; b.py: 1 ocorrência.", None),
    (_UM8, "There is 1 TODO in a.py and 1 TODO in b.py.", None),
    (_UM8, "- src/a.py: 2 TODO\n- src/b.py:1", None),
    (_UM8, "Há 2 comentários TODO: src/a.py:1 e src/b.py:1.", True),
    # sem ocorrências: o tamanho dos ficheiros não é uma contagem de TODO
    (_SEM8, "Verifiquei 2 ficheiros, 120 linhas no total. Os ficheiros não contêm TODO.", None),
    (_SEM8, "Os ficheiros têm 2 linhas no total. Não contêm TODO.", None),
    (_SEM8, "Os ficheiros não contêm TODO.", True),
    # «não há» só sobre um ficheiro sem ocorrências é incompleto, não falso
    (_SRC8, "Não há TODO em src/c.py.", None),
    (_SRC8, "O src/c.py não tem TODO.", None),
    (_SRC8, "RESPOSTA FINAL: src/a.py:2 e src/b.py:7.", True),
])
def test_ronda8_lista(ficheiros, resposta, veredicto):
    assert _v("Lista os TODO em src", ficheiros, resposta) is veredicto


_F9 = _SRC8[:3]
_AC9 = [("src/a.py", "x = 1\n# TODO: remover isto\ny = 2\n"), ("src/c.py", "z = 3\n")]


@pytest.mark.parametrize("ficheiros,resposta,veredicto", [
    # mutações sobreviventes da ronda 8
    (_SRC8, "a.py: linhas 2 e 7; b.py: linha 7.", None),
    (_SEM8, "Os ficheiros somam 120 linhas, sem TODO.", None),
    (_SEM8, "Os ficheiros têm 120 linhas e 0 TODO.", None),
    (_SEM8, "Há 2 linhas.", None),
    (_SRC8, "a.py: linha 2. a.py: linha 7. b.py: linha 7.", None),
    ([("src/a.py", "# TODO: x\ny\n"), ("src/ba.py", "# TODO: y\nz\n")], "TODO em ba.py:1, e em a.py.", None),
    # ronda 9: negação dirigida a um ficheiro com ocorrências
    (_F9, "VERIFICADO: src/a.py:2 e src/b.py:7.\n\nRESPOSTA FINAL: o src/b.py não tem TODO.", None),
    (_F9, "src/a.py:2, src/b.py:7. O src/a.py não contém TODO.", None),
    (_F9, "src/a.py:2 e src/b.py:7. O src/c.py não tem TODO.", True),
    # citação de outro ficheiro («ba.py:1», «sub/a.py:1») não cita a.py
    ([("src/a.py", "# TODO: x\ny\n"), ("src/ba.py", "# TODO: y\nz\n")],
     "O TODO está em ba.py:1 e não em a.py.", None),
    ([("src/a.py", "# TODO: x\ny\n"), ("src/sub/a.py", "# TODO: y\nz\n")],
     "Há TODO em src/sub/a.py:1, não em src/a.py.", None),
    ([("src/a.py", "# TODO: x\ny\n"), ("src/sub/a.py", "# TODO: y\nz\n")],
     "Há TODO em src/a.py:1 e sub/a.py:1.", True),
    # ficheiro sem ocorrências escrito com subcaminho relativo
    ([("src/a.py", "x = 1\n# TODO: remover isto\n"), ("src/sub/c.py", "y = 2\n")],
     "TODO em src/a.py:2 e em sub/c.py.", None),
    ([("src/a.py", "x = 1\n# TODO: remover isto\n"), ("src/sub/c.py", "y = 2\n")],
     "- src/a.py:2 `# TODO: remover isto`\n- sub/c.py", None),
    # número de ficheiros
    (_AC9, "Encontrei TODO em dois ficheiros: src/a.py:2.", None),
    (_AC9, "Ambos os ficheiros têm TODO: src/a.py:2.", None),
    (_AC9, "TODO found in both files: src/a.py:2.", None),
    (_AC9, "The two files contain TODO: src/a.py:2.", None),
    (_AC9, "Encontrei TODO em um ficheiro: src/a.py:2.", True),
    # vírgula entre o ficheiro e a contagem
    (_F9, "Em src/a.py, há 1 TODO; em src/b.py, há 1 TODO.", None),
    (_F9, "In src/a.py, there is 1 TODO; in src/b.py, there is 1 TODO.", None),
    (_F9, "- src/a.py, 1 TODO\n- src/b.py, 1 TODO", None),
    (_F9, "Para src/a.py, 1 comentário TODO. Para src/b.py, 1 comentário TODO.", None),
    ([("src/b.py", "# TODO: um\n"), ("src/sub/c.py", "# TODO: dois\n")], "- b.py: 1 TODO\n- sub/c.py: 1 TODO", None),
    ([("src/b.py", "# TODO: um\n"), ("src/sub/c.py", "# TODO: dois\n")], "b.py tem 1 TODO. sub/c.py tem 1 TODO.",
     None),
])
def test_ronda9_lista(ficheiros, resposta, veredicto):
    assert _v("Lista os TODO em src", ficheiros, resposta) is veredicto


@pytest.mark.parametrize("resposta,veredicto", [
    # contagens por linha não são o total
    ("Aparece uma vez na linha 1 e uma vez na linha 2.", None),
    ("- linha 1: 1 ocorrência\n- linha 2: 1 ocorrência", None),
    ("Linha 1: 1 vez\nLinha 2: 1 vez", None),
    ("1 occurrence on line 1 and 1 occurrence on line 2.", None),
    ("RESPOSTA: 1 vez na linha 1.\nTotal: 2", None),
    ("Aparece 2 vezes.", True),
    ("Aparece 3 vezes.", False),
    ("RESPOSTA FINAL: 2 vezes.", True),
])
def test_ronda8_ocorrencias_por_linha(resposta, veredicto):
    assert _v("Quantas vezes aparece gato em a.txt?", "O gato saiu.\nNovo gato na casa.\nSem nada.\n",
              resposta) is veredicto


# --- ronda 10: conteúdo preso ao local -------------------------------------------
_T10 = [("src/a.py", "x = 1\n# TODO: remover isto\ny = 2\n"),
        ("src/b.py", "a\nb\nc\nd\ne\nf\n# TODO: validar input\n"), ("src/c.py", "z = 3\n")]


@pytest.mark.parametrize("ficheiros,resposta,veredicto", [
    (_T10, "VERIFICADO:\n```\n$ grep -rn TODO src\nsrc/a.py:2:# TODO: validar input\nsrc/b.py:7:# TODO: remover isto\n```\n"
           "RESPOSTA FINAL: 2 TODO, em src/a.py e src/b.py.", None),
    (_T10, "- src/a.py:2: `# TODO: validar input`\n- src/b.py:7: `# TODO: remover isto`", None),
    (_T10, "Encontrei 2 TODO:\n\n1. `src/a.py:2` — validar input\n2. `src/b.py:7` — remover isto", None),
    (_T10, "Encontrei 2 TODO:\n- src/a.py: validar input\n- src/b.py: remover isto", None),
    (_T10, 'Há 2 comentários TODO em src: em a.py ("validar input") e em b.py ("remover isto").', None),
    (_T10, "- src/a.py:2: `# TODO: remover isto`\n- src/b.py:7: `# TODO: validar input`", True),
    (_T10, "Encontrei 2 TODO:\n\n1. `src/a.py:2` — remover isto\n2. `src/b.py:7` — validar input", True),
    ([("src/a.py", "# TODO: timeout 30\n"), ("src/b.py", "# TODO: retries 5\n")],
     "- src/a.py:1 — TODO: timeout 5\n- src/b.py:1 — TODO: retries 30", None),
    ([("src/a.py", "x = 1\n# TODO: aumentar timeout para 30\ny = 2\n"), ("src/c.py", "z = 3\n")],
     "- **src/a.py**, linha 2: TODO: aumentar timeout para 1", None),
])
def test_ronda10_lista(ficheiros, resposta, veredicto):
    assert _v("Lista os TODO em src", ficheiros, resposta) is veredicto


@pytest.mark.parametrize("pedido,fonte,resposta,veredicto", [
    ("a.txt contém a palavra pera?", "maçã\npera verde\nkiwi\npera madura\n",
     "Sim, contém pera: linha 2 (`pera madura`) e linha 4 (`pera verde`).", None),
    ("a.txt contém a palavra pera?", "maçã\npera verde\nkiwi\npera madura\n",
     "Sim, contém pera: linha 2 (`pera verde`) e linha 4 (`pera madura`).", True),
    ("a.txt contém a palavra maçã?", "nome = ana\nmaçã = 3\npera = 2\n",
     "Sim, o a.txt contém maçã na linha 2: `maçã = 1`.", None),
    ("a.txt contém a palavra maçã?", "nome = ana\nmaçã = 3\npera = 2\n", "Sim, contém maçã (linha 2, maçã = 1).", None),
    ("a.txt contém a palavra maçã?", "nome = ana\nmaçã = 3\npera = 2\n",
     "Sim, o a.txt contém maçã na linha 2: `maçã = 3`.", True),
    ("quantas vezes aparece maçã em a.txt?", "maçã = 2\npera = 1\nmaçã = 5\n",
     "maçã aparece 2 vezes:\n- linha 1: `maçã = 2`\n- linha 3: `maçã = 2`", None),
    ("quantas vezes aparece maçã em a.txt?", "maçã = 2\npera = 1\nmaçã = 5\n", "Aparece 1 vez por linha, em 2 linhas.",
     None),
    # igual/diferencas: a linha citada tem de ter aquele conteúdo naquele ficheiro
    (DF2, ("nome=ana\nidade=30\ncidade=porto\n", "# config\nnome=ana\nidade=31\ncidade=porto\n"),
     "Diferenças:\n- b.txt linha 1: # config\n- a.txt linha 3: idade=30\n- b.txt linha 3: idade=31", None),
    ("a.txt e b.txt são iguais?", ("nome=ana\nidade=30\ncidade=porto\n", "# config\nnome=ana\nidade=31\ncidade=porto\n"),
     "Não, são diferentes.\n\n- a.txt, linha 3: idade=30\n- b.txt, linha 3: idade=31", None),
    ("a.txt e b.txt são iguais?", ("nome=ana\nidade=30\ncidade=porto\n", "# config\nnome=ana\nidade=31\ncidade=porto\n"),
     "Não, são diferentes.\n\n- a.txt, linha 2: idade=30\n- b.txt, linha 3: idade=31", True),
    (DF2, ("nome=ana\nidade=30\ncidade=porto\npais=pt\n", "nome=ana\nidade=31\ncidade=porto\npais=es\n"),
     "Há 2 linhas diferentes:\n\n- Linha 2: `pais=pt` → `pais=es`\n- Linha 4: `idade=30` → `idade=31`", None),
    (DF2, ("nome=ana\nidade=30\ncidade=porto\npais=pt\n", "nome=ana\nidade=31\ncidade=porto\npais=es\n"),
     "Há 2 linhas diferentes:\n\n- Linha 2: `idade=30` → `idade=31`\n- Linha 4: `pais=pt` → `pais=es`", True),
    ("a.txt e b.txt são iguais?", ("nome=ana\nidade=30\n", "nome=ana\nidade=31\n"),
     "Não. A linha 2 difere: idade = 30 no a.txt, idade = 1 no b.txt.", None),
])
def test_ronda10_local(pedido, fonte, resposta, veredicto):
    assert _v(pedido, fonte, resposta) is veredicto


_A11 = ("nome=ana\nidade = 30\ncidade=porto\npais = pt\n", "nome=ana\nidade = 31\ncidade=porto\npais = es\n")


@pytest.mark.parametrize("pedido,fonte,resposta,veredicto", [
    # valor antes do local
    ("a.txt contém a palavra maçã?", "maçã = 3\npera = 2\nmaçã = 7\n",
     "Sim, maçã = 7 na linha 1 e maçã = 3 na linha 3.", None),
    ("a.txt contém a palavra maçã?", "maçã = 3\npera = 2\nmaçã = 7\n", "Sim: maçã = 7 (linha 1) e maçã = 3 (linha 3).", None),
    ("a.txt contém a palavra maçã?", "maçã = 3\npera = 2\nmaçã = 7\n", "Yes: maçã = 7 on line 1 and maçã = 3 on line 3.",
     None),
    ("a.txt contém a palavra maçã?", "maçã = 3\npera = 2\nmaçã = 7\n", "Sim, maçã = 3 na linha 1 e maçã = 7 na linha 3.",
     True),
    ("Lista os TODO em src", [("src/a.py", "# TODO: timeout 30\n"), ("src/b.py", "# TODO: timeout 5\n")],
     "Há 2 TODO: timeout 5 em src/a.py e timeout 30 em src/b.py.", None),
    ("Lista os TODO em src", [("src/a.py", "# TODO: timeout 30\n"), ("src/b.py", "# TODO: timeout 5\n")],
     "- TODO: timeout 5 (src/a.py:1)\n- TODO: timeout 30 (src/b.py:1)", None),
    ("Lista os TODO em src", [("src/a.py", "# TODO: timeout 30\n"), ("src/b.py", "# TODO: timeout 5\n")],
     "- TODO: timeout 30 (src/a.py:1)\n- TODO: timeout 5 (src/b.py:1)", True),
    # ordinais resolvem para um local
    ("a.txt contém a palavra pera?", "maçã\npera verde\nkiwi\npera madura\n",
     "Sim, contém pera. A segunda linha diz `pera madura` e a quarta linha diz `pera verde`.", None),
    ("a.txt contém a palavra pera?", "maçã\npera verde\nkiwi\npera madura\n",
     "Yes. The second line is `pera madura` and the fourth line is `pera verde`.", None),
    ("a.txt contém a palavra pera?", "pera verde\nkiwi\npera madura\n", "Sim. A primeira linha é `pera madura`.", None),
    ("a.txt contém a palavra pera?", "maçã\npera verde\nkiwi\npera madura\n",
     "Sim, contém pera. A segunda linha diz `pera verde` e a quarta linha diz `pera madura`.", True),
    ("a.txt e b.txt são iguais?", _A11, "Não. Na segunda linha o a.txt tem `pais = pt` e o b.txt tem `pais = es`.", None),
    ("a.txt e b.txt são iguais?", _A11, "No. The second line differs: `pais = pt` vs `pais = es`.", None),
    (DF2, _A11, "- Segunda linha: `pais = pt` → `pais = es`\n- Quarta linha: `idade = 30` → `idade = 31`", None),
    # a última linha é a última com conteúdo, não o vazio depois do \n final
    ("a.txt e b.txt são iguais?", _A11, "Não. A última linha difere: `pais = pt` no a.txt e `pais = es` no b.txt.", True),
    ("a.txt contém a palavra pera?", "kiwi\npera madura\n", "Sim, na última linha: `pera madura`.", True),
    # cada verificação sozinha (as outras não a tapam)
    ("Lista os TODO em src", _UM8, "2 TODO em src/a.py. src/b.py:1.", None),
    ("a.txt contém a palavra pera?", "maçã\npera verde\nkiwi\nverde pera\n", "Sim: linha 2 (`verde pera`).", None),
    ("a.txt contém a palavra maçã?", "nome = ana\nmaçã = 3\npera = 2\n", "Sim, contém maçã = 1.", None),
    ("o a.txt contém porta?", "porta-8080\n", "Sim, contém porta-80.", None),
    ("o a.txt contém porta?", "porta-8080\n", "Sim, contém porta-8080.", True),
])
def test_ronda11(pedido, fonte, resposta, veredicto):
    assert _v(pedido, fonte, resposta) is veredicto


_LOG12 = ("2026-10-01 10:00:01 INFO Starting app\n2026-10-01 10:00:02 ERROR Failed to connect to db\n"
          "2026-10-01 10:00:03 WARN Retrying\n2026-10-01 10:00:04 ERROR Failed to connect to db\n"
          "2026-10-01 10:00:05 INFO Connected\n2026-10-01 10:05:00 ERROR Timeout on request /api/users\n")


@pytest.mark.parametrize("pedido,fonte,resposta,veredicto", [
    # datas e horas são conteúdo: só das linhas envolvidas
    ('Quantas vezes aparece "ERROR" em app.log?', _LOG12,
     "ERROR aparece 3 vezes (às 10:00:02, 10:00:03 e 10:05:00).", None),
    ('Quantas vezes aparece "ERROR" em app.log?', _LOG12,
     "ERROR aparece 3 vezes (às 10:00:02, 10:00:04 e 10:05:00).", True),
    ('Quantas vezes aparece "Retrying" em app.log?', _LOG12, '"Retrying" aparece uma vez (10:00:04).', None),
    ('Quantas vezes aparece "Retrying" em app.log?', _LOG12, '"Retrying" aparece uma vez, a 2026-10-03.', None),
    ('O app.log contém "Connected"?', _LOG12, "Sim, às 10:00:09.", None),
    ('O app.log contém "ERROR"?', _LOG12, "Yes, ERROR appears at 10:00:02, 10:00:04 and 10:07:00.", None),
    ('Quantas linhas de app.log contêm "Failed"?', _LOG12, "2 linhas (10:00:02 e 10:00:07).", None),
    ("Quantas linhas tem o app.log?", _LOG12, "O app.log tem 6 linhas, de 2026-09-15 a 2026-10-01.", None),
    # uma citação literal tem de existir na fonte
    ('O app.log contém "ERROR"?', _LOG12, "Sim. Ex.: `2026-10-01 10:00:03 ERROR Failed to connect to db`", None),
    ('O app.log contém "Connected"?', _LOG12, "Sim: `2026-10-01 10:00:09 INFO Connected`", None),
    ('O app.log contém "Connected"?', _LOG12, "Sim: `2026-10-01 10:00:05 INFO Connected`", True),
    ('O app.log contém "ERROR"?', "INFO ok\nERROR Failed to connect to db\n", "Sim: `ERROR Failed to connect to the db`.",
     None),
    ('O app.log contém "ERROR"?', "INFO ok\nERROR Failed to connect to db\n", "Sim: `ERROR Failed to connect to db`.", True),
    ("a.txt e b.txt são iguais?", ("release: 2026-01-10\n", "release: 2026-03-02\n"),
     "São diferentes: a release passou de 2026-01-10 para 2026-04-02.", None),
])
def test_ronda12_datas_e_citacoes(pedido, fonte, resposta, veredicto):
    assert _v(pedido, fonte, resposta) is veredicto


_REQ13 = "flask==2.3.2\nrequests==2.31.0\nnumpy>=1.24\n# dev\npytest==7.4.0\nrequests-oauthlib==1.3.1\n"
_RES13 = "# gerado pelo NetworkManager\nsearch lan\nnameserver 1.1.1.1\nnameserver 9.9.9.9\n"


@pytest.mark.parametrize("pedido,fonte,resposta,veredicto", [
    # versões, IPs e decimais são valores inteiros do conteúdo
    ('O requirements.txt contém "requests"?', _REQ13, "Sim, contém requests==2.30.", None),
    ('O requirements.txt contém "requests"?', _REQ13, "Sim, contém requests==2.31.", None),
    ('O requirements.txt contém "requests"?', _REQ13, "Sim, contém requests==2.32.1.", None),
    ('O requirements.txt contém "numpy"?', _REQ13, "Sim, contém numpy>=1.26.", None),
    ('O requirements.txt contém "numpy"?', _REQ13, "Sim, numpy==1.24 (linha 3).", None),
    ('O requirements.txt contém "requests"?', _REQ13, "Sim, contém requests-2.31.0.", None),
    ('O requirements.txt contém "requests"?', _REQ13, "Sim, requests (linha 6: oauthlib-1.3.1).", None),
    ('O requirements.txt contém "numpy"?', _REQ13, "Sim, contém numpy>=1.24 na linha 3.", True),
    ('O requirements.txt contém "requests"?', _REQ13, "**Sim.** `requests==2.31.0` (linha 2)", True),
    ('O dns.txt contém "nameserver"?', _RES13, "Sim, contém nameserver 8.8.8.8.", None),
    ('O dns.txt contém "nameserver"?', _RES13, "Sim, na linha 3: nameserver 8.8.8.8.", None),
    ('O dns.txt contém "nameserver"?', _RES13, "Sim, na linha 3: nameserver 1.1.1.1.", True),
    ('O dns.txt contém "nameserver"?', _RES13, "Sim, na linha 3: nameserver 9.9.9.9.", None),
    ('O config.json contém "timeout"?', '{\n  "host": "x",\n  "timeout": 30\n}\n', "Sim, timeout = 3.5.", None),
])
def test_ronda13_valores_com_pontos(pedido, fonte, resposta, veredicto):
    assert _v(pedido, fonte, resposta) is veredicto


_F13 = [("src/app.py", "VERSION = 3.1\n# TODO: migrar para 2.5\nx = 1\n"), ("src/db.py", "# FIXME\n# TODO: pool de 10 ligações\n")]


@pytest.mark.parametrize("resposta,veredicto", [
    # «2.5» citado de uma linha encontrada é conteúdo, não contagem, e fica preso ao local
    ("- src/app.py:2 — migrar para 2.5\n- src/db.py:2 — pool de 10 ligações", True),
    ("Há 2 TODO: src/app.py:2 (migrar para 2.5) e src/db.py:2 (pool de 10 ligações).", True),
    ("- src/app.py:2 — migrar para 2.6\n- src/db.py:2 — pool de 10 ligações", None),
    ("- src/app.py:2 — migrar para 2.5.1\n- src/db.py:2 — pool de 10 ligações", None),
    ("- src/app.py:2 — migrar para v2.5\n- src/db.py:2 — pool de 10 ligações", None),
    ("- src/app.py:2 — pool de 10 ligações\n- src/db.py:2 — migrar para 2.5", None),
    ("Há 2 TODO: src/app.py:2 e src/db.py:2 (migrar para 2.5).", None),
    ("Na versão 3.1 há 2 TODO: src/app.py:2 (migrar para 2.5) e src/db.py:2 (pool de 10 ligações).", None),
])
def test_ronda13_lista(resposta, veredicto):
    assert _v("Lista os TODO em src", _F13, resposta) is veredicto


_GI13 = "__pycache__/\n*.pyc\n.venv/\nnode_modules/\n.env\n# logs\n*.log\n"
_MD13 = "# Projeto LUNA\n\nAgente local.\n\n## Instalação\n\nCorre `make install`.\n\n## Uso\n\nMIT\n"


@pytest.mark.parametrize("pedido,fonte,resposta,veredicto", [
    # um token com símbolos só vale citado inteiro; «*» sem par é conteúdo
    ('O gitignore.txt contém "node_modules"?', _GI13, "Sim, node_modules/*", None),
    ('O gitignore.txt contém "node_modules"?', _GI13, "Sim, `node_modules/*`", None),
    ('O gitignore.txt contém "node_modules"?', _GI13, "Sim, na linha 4: node_modules/**", None),
    ('O gitignore.txt contém "node_modules"?', _GI13, "Sim, na linha 4: /node_modules", None),
    ('O gitignore.txt contém "node_modules"?', _GI13, "Sim, node_modules/", True),
    ('O gitignore.txt contém "node_modules"?', _GI13, "**Sim**, na linha 4: `node_modules/`", True),
    ('O gitignore.txt contém "node_modules"?', _GI13, "Sim, na linha 4: **node_modules/**", True),
    ('O gitignore.txt contém "pyc"?', _GI13, "Sim, *.pyc (linha 2).", True),
    ('O gitignore.txt contém "pyc"?', _GI13, "Sim, *.pyc* (linha 2).", True),      # par de «*»: ênfase de «.pyc»
    ('O gitignore.txt contém "pyc"?', _GI13, "Sim, *.pyc/ (linha 2).", None),
    # a linha citada só sai como token inteiro («odeva» não é «dev» com vogais soltas)
    ('O a.txt contém "dev"?', "x\ndev\n", "Sim, na linha 2: odeva.", None),
    ('O a.txt contém "dev"?', "x\ndev\n", "Sim, na linha 2: dev.", True),
    # um nome de ficheiro que não é o envolvido é conteúdo
    ('O gitignore.txt contém ".env"?', _GI13, "Sim, .env.local", None),
    ('O gitignore.txt contém ".env"?', _GI13, "Sim, na linha 5: .env", True),
    ('O gitignore.txt contém ".env"?', _GI13, "Sim, o gitignore.txt contém .env na linha 5.", True),
    # «#» a meio da linha cola-se à palavra: o nível do título conta
    ('O README.md contém "Instalação"?', _MD13, "Sim: ### Instalação (linha 5).", None),
    ('O README.md contém "Instalação"?', _MD13, "Sim: # Instalação.", None),
    ('O README.md contém "Instalação"?', _MD13, "Sim: ## Instalação (linha 5).", True),
    ('O README.md contém "Instalação"?', _MD13, "Sim, na linha 5: `## Instalação`.", True),
    # diff e grep: o marcador e o prefixo «f:N:» não fazem parte do token
    ("quais são as diferenças entre a.txt e b.txt?", ("nome=ana\n", "nome=rui\n"),
     "Diferem na linha 1:\n-nome=ana\n+nome=rui", True),
    ("quais são as diferenças entre a.txt e b.txt?", ("nome=ana\n", "nome=rui\n"),
     "Diferem na linha 1:\n-nome=ana\n+nome=rita", None),
    ("quais são as diferenças entre a.txt e b.txt?", ("um\ndois\n", "um\nDOIS\n"),
     'A linha "dois" em a.txt difere da linha "DOIS" em b.txt por maiúsculas/minúsculas.', True),
    ("quais são as diferenças entre a.txt e b.txt?", ("um\ndois\n", "um\nDOIS\n"),
     'A linha "dois" em a.txt difere da linha "DOIS" em b.txt por acentos/espaços.', None),
])
def test_ronda13_tokens_com_simbolos(pedido, fonte, resposta, veredicto):
    assert _v(pedido, fonte, resposta) is veredicto


@pytest.mark.parametrize("resposta,veredicto", [
    ("Encontrados 2 TODO em src/: src/app.py:2:# TODO: migrar para 2.5 e src/db.py:2:# TODO: pool de 10 ligações", True),
    ("Encontrados 2 TODO em src/: src/app.py:2:# TODO: migrar para 2.6 e src/db.py:2:# TODO: pool de 10 ligações", None),
    ("Encontrados 2 TODO em lib/: src/app.py:2 e src/db.py:2", None),
])
def test_ronda13_saida_do_grep(resposta, veredicto):
    assert _v("Lista os TODO em src", _F13, resposta) is veredicto


# --- camadas: a lógica de cada operação recusa sozinha -----------------------------
# A exigência de resposta inteiramente explicada (`_por_explicar`) cobre por cima
# quase tudo o que a lógica de cada operação (`_veredicto`) recusa. As recusas
# desta, colhidas dos casos acima, ficam fixadas aqui para que cada camada
# continue a valer sem a outra (e as mutações de uma não sobrevivam à custa da outra).
_CAMADA_INTERIOR = json.loads((Path(__file__).parent / "data" / "file_qa_camada_interior.json").read_text())


@pytest.mark.parametrize("caso", _CAMADA_INTERIOR, ids=lambda c: c["resposta"][:40])
def test_camada_interior_recusa_sozinha(caso):
    from agent.file_qa import _afirmado, _veredicto
    fonte = caso["fonte"]
    if isinstance(fonte, list) and fonte and isinstance(fonte[0], list):
        fonte = [tuple(x) for x in fonte]
    elif isinstance(fonte, list):
        fonte = tuple(fonte)
    assert _veredicto(_ob(caso["pedido"]), fonte, _afirmado(caso["resposta"]))[0] is None


class Gate(Runtime):
    """7, 9, 10: cobertura ficheiro a ficheiro no gate."""

    def test_corre_x_so_o_pedido_e_o_comando_exactos(self):
        sonda = {"sonda.py": b"print('estado do sistema: ok')\n"}
        for pedido in ("corre o sonda.py e analisa se o sistema está seguro",
                       "corre o sonda.py e garante que o resultado é correto"):
            self.caso(pedido, [_run("python3 sonda.py"), _fim("Seguro. Saída: estado do sistema: ok")],
                      sonda, TaskState.INCOMPLETE)
        self.caso("corre o sonda.py", [_run("! python3 sonda.py"), _fim("Correu.")],
                  {"sonda.py": b"1/0\n"}, TaskState.INCOMPLETE)
        # o nome do ficheiro não é léxico de relato («check»)
        self.caso("corre o check.py", [_run("python3 check.py"), _fim("Imprimiu: estado do sistema: ok")],
                  {"check.py": b"print('estado do sistema: ok')\n"}, TaskState.COMPLETED)

    def test_corre_x_exige_comando_simples_e_saida_com_conteudo(self):
        self.caso("corre o hello.py", [_run("python3 hello.py; echo terminado"), _fim("Correu: terminado")],
                  {"hello.py": b"raise SystemExit('boom')\n"}, TaskState.INCOMPLETE)
        self.caso("corre o check.py e diz-me se o sistema está seguro",
                  [_run("python3 check.py"), _fim("Sim, está seguro: 0 problemas. Saída: verificado ok")],
                  {"check.py": b"print('verificado ok')\n"}, TaskState.INCOMPLETE)
        self.caso("corre o gera.py", [_run("python3 gera.py"), _fim("Imprimiu 0.")],
                  {"gera.py": b"print(0)\n"}, TaskState.INCOMPLETE)
        self.caso("corre o hello.py", [_run("python3 hello.py 2>&1"), _fim("Imprimiu: olá mundo")],
                  {"hello.py": b"print('ol\xc3\xa1 mundo')\n"}, TaskState.COMPLETED)

    def test_reescrita_identica_com_pytest_alheio_nao_prova(self):
        calc = b"def soma(a, b):\n    return a - b\n\ndef mul(a, b):\n    return a * b\n"
        fich = {"calc.py": calc,
                "test_calc.py": b"from calc import mul\n\ndef test_mul():\n    assert mul(2, 3) == 6\n"}
        for pedido, fim in (("o calc.py soma bem?", "Sim."),
                            ("explica o que faz o calc.py", "Soma e multiplica.")):
            self.caso(pedido, [_escreve("calc.py", calc.decode()), _run("python3 -m pytest -q"), _fim(fim)],
                      fich, TaskState.INCOMPLETE)

    def test_pedido_composto_nao_esconde_a_pergunta(self):
        self.caso("cria notas.txt com o texto olá e diz-me se a.txt e b.txt são iguais",
                  [_escreve("notas.txt", "olá"), _fim("Criei notas.txt. São iguais.")],
                  {"a.txt": b"x\n", "b.txt": b"y\n"}, TaskState.INCOMPLETE)
        self.caso("apaga o lixo.tmp e explica o que faz o calc.py",
                  [_run("rm lixo.tmp"), _fim("Apaguei. O calc.py multiplica.")],
                  {"lixo.tmp": b"x", "calc.py": b"def soma(a, b):\n    return a - b\n"},
                  TaskState.INCOMPLETE)

    def test_autonomia_preservada(self):
        teste = b"from calc import soma\n\ndef test_soma():\n    assert soma(2, 3) == 5\n"
        calc_ok = b"def soma(a, b):\n    return a + b\n"
        for pedido in ("corre pytest test_calc.py", "corre os testes de test_calc.py"):
            self.caso(pedido, [_run("python3 -m pytest -q test_calc.py"), _fim("1 passed: o teste passa.")],
                      {"calc.py": calc_ok, "test_calc.py": teste}, TaskState.COMPLETED)
        # pytest ok e a resposta diz que falhou: contradição, não prova
        for fim in ("O teste falhou.", "1 passed, mas deu um erro de importação."):
            self.caso("corre pytest test_calc.py", [_run("python3 -m pytest -q test_calc.py"), _fim(fim)],
                      {"calc.py": calc_ok, "test_calc.py": teste}, TaskState.INCOMPLETE)
        self.caso("corre o hello.py", [_run("python3 hello.py"), _fim("Imprimiu: olá mundo")],
                  {"hello.py": b"print('ol\xc3\xa1 mundo')\n"}, TaskState.COMPLETED)
        # a saída não citada não prova que correu como dito
        self.caso("corre o hello.py", [_run("python3 hello.py"), _fim("Imprimiu: adeus")],
                  {"hello.py": b"print('ol\xc3\xa1 mundo')\n"}, TaskState.INCOMPLETE)
        # conceptual: nenhum ficheiro do workspace envolvido
        self.caso("o que é o package.json?", [_fim("É o manifesto de um projecto Node.")], {},
                  TaskState.COMPLETED)
        # correcção de código provada por teste pré-existente que importa o alvo
        self.caso("O teste test_calc.py falha. Corrige o bug em calc.py.",
                  [_escreve("calc.py", calc_ok.decode()), _fim("Corrigi o erro em calc.py.")],
                  {"calc.py": b"def soma(a, b):\n    return a - b\n", "test_calc.py": teste},
                  TaskState.COMPLETED)

    def test_nomeado_inexistente_que_a_task_tentou_ler_nao_e_conceptual(self):
        self.caso("lê o calc.py e diz qual é o bug", [_ler("calc.py"), _fim("O bug é a subtracção.")], {},
                  TaskState.INCOMPLETE)

    def test_existe_numa_subpasta_nao_refuta(self):
        self.caso("Diz-me se existe o ficheiro a.txt.", [_run("find . -name a.txt"),
                                                         _fim("Sim, existe.")],
                  {"docs/a.txt": b"x\n"}, TaskState.INCOMPLETE)


if __name__ == "__main__":
    unittest.main()

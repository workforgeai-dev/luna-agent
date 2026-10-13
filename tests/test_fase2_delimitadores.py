"""Fase 2C (2026-10-13): delimitadores trocados ou de outras línguas.

`cria ”meu ficheiro.txt“` lia «ficheiro.txt» como entregável limpo (o ficheiro
errado concluía) e `com o texto 「olá」` não dava requisito de conteúdo (texto
errado concluía). Os pares novos ficam em `executive._PARES_NOVOS`."""
import os

import pytest

os.environ.setdefault("AI_MEMORY", "0")
os.environ.setdefault("AI_DOCUMENTS", "0")
os.environ.setdefault("AI_RAG", "0")

import agent.runtime as rt_mod                                    # noqa: E402
from agent.contracts import TaskState                             # noqa: E402
from agent.executive import content_rule, declared_requirements   # noqa: E402
from test_kernel_qa import _RuntimeBase, escreve, fim             # noqa: E402

_ORIG = (rt_mod.make_plan, rt_mod.next_action)
PARES = [("”", "“"), ("“", "“"), ("”", "”"), ("»", "«"), ("‹", "›"), ("›", "‹"), ("「", "」"), ("『", "』"),
         ("’", "’"), ("‚", "‘"), ("«", "«"), ("＂", "＂"), ("〈", "〉"), ("《", "》"), ("″", "″")]


def tearDownModule():
    rt_mod.make_plan, rt_mod.next_action = _ORIG


def _req(pedido):
    return [(r["kind"], r["target"]) for r in declared_requirements(pedido)]


def _regras(pedido):
    return [content_rule(r) for r in declared_requirements(pedido) if r["kind"] == "content"]


@pytest.mark.parametrize("a,f", PARES)
def test_nome_parcial_e_ambiguo(a, f):
    assert _req(f"cria {a}meu ficheiro.txt{f} com o texto olá") == [("ambiguous", "meu ficheiro.txt")]
    assert ("deliverable", "a.txt") in _req(f"cria {a}a.txt{f}")


@pytest.mark.parametrize("a,f", PARES)
def test_literal_citado_e_requisito(a, f):
    assert _regras(f"cria a.txt com o texto {a}olá{f}") == ["has_text:ola"]
    assert _regras(f"create a.txt containing {a}hello world{f}") == ["has_text:hello_world"]
    proibidos = [r["text"] for r in declared_requirements(f"cria a.txt sem o texto {a}adeus{f}")
                 if r["kind"] == "content"]
    assert proibidos == ["sem o texto «adeus»"]


def test_literal_com_aspas_alemas():
    assert _regras("cria b.txt com o texto „Hallo Welt“") == ["has_text:hallo_welt"]
    assert _regras("cria b.txt com o texto ‚Hallo‘") == ["has_text:hallo"]
    # o apóstrofo colado a uma letra não fecha o literal (verifier r2)
    assert _regras("cria a.txt com o texto „it’s ok“") == ["has_text:it_s_ok"]
    assert _regras("create a.txt containing 「it’s ok」") == ["has_text:it_s_ok"]
    assert _regras("cria a.txt com o texto ’olá’") == ["has_text:ola"]
    # verifier r3: entre aspas duplas ‘ e ’ são texto, não fecho
    assert _regras("cria a.txt com o texto „the boys’ toys“") == ["has_text:the_boys_toys"]
    assert _regras("cria a.txt com o texto „ele disse ‘olá’ e saiu“") == ["has_text:ele_disse_ola_e_saiu"]
    assert _regras("cria a.txt com o texto ”rock ’n’ roll”") == ["has_text:rock_n_roll"]
    # gate final: entre aspas simples um ’ colado a letra é apóstrofo, não fecho
    assert _regras("cria a.txt com o texto ’don’t panic’") == ["has_text:don_t_panic"]
    assert _regras("cria a.txt com o texto ‚don’t panic‘") == ["has_text:don_t_panic"]


def test_aspas_curvas_canonicas_sem_regra_duplicada():
    assert _regras("cria a.txt com o texto “olá”") == ["has_text:ola"]
    assert _regras("cria a.txt com o texto «olá»") == ["has_text:ola"]
    # “ abre o literal exótico só quando ele fecha com “: senão uma aspa dentro
    # do literal canónico («a«b») dava uma 2.ª regra, mais curta
    assert _regras("cria a.txt com o texto “a«b”") == ["has_text:a_b"]


def test_lista_de_proibidos_nao_fica_pela_metade():
    textos = [r["text"] for r in declared_requirements("cria a.txt sem o texto ”a“ nem ”b“")
              if r["kind"] == "content"]
    assert textos == ["sem o texto «a» (lista por decidir)"]


@pytest.mark.parametrize("a,f", PARES + [("«", "»"), ('"', '"'), ("“", "”")])
def test_texto_entre_duas_citacoes_nao_e_citacao(a, f):
    # o fecho de uma citação e a abertura da seguinte delimitam texto normal
    assert _req(f"escreve {a}x{f} em b.txt e {a}y{f} em c.txt") == [("deliverable", "b.txt"),
                                                                   ("deliverable", "c.txt")]
    assert _req(f"cria b.txt com o texto {a}olá{f} e c.txt com o texto {a}adeus{f}") == [
        ("deliverable", "b.txt"), ("content", "b.txt"), ("deliverable", "c.txt"), ("content", "c.txt")]
    assert _regras(f"cria b.txt com o texto {a}olá{f} e c.txt com o texto {a}adeus{f}") == [
        "has_text:ola", "has_text:adeus"]


def test_conteudo_estrito_nos_pares_novos():
    # ” fecha «olá» e abre um par (”, ”) até ao fecho de «b.txt»: só não engole
    # o nome porque nos pares novos o conteúdo não tem aspas
    for p in ("escreve “olá” em “b.txt”", "escreve ”olá” em ”b.txt”", "escreve «olá» em »b.txt«"):
        assert _req(p) == [("deliverable", "b.txt")], p


class Runtime(_RuntimeBase):
    def test_ficheiro_errado_nao_conclui(self):
        for a, f in PARES:
            self.caso(f"cria {a}meu ficheiro.txt{f} com o texto olá", [escreve("ficheiro.txt", "olá\n"),
                                                                      fim("Criei.")], TaskState.INCOMPLETE)

    def test_literal_errado_falha_e_certo_conclui(self):
        for a, f in (("「", "」"), ("‹", "›"), ("”", "“")):
            self.caso(f"cria a.txt com o texto {a}olá{f}", [escreve("a.txt", "adeus\n"), fim("Criei.")],
                      TaskState.FAILED)
            self.caso(f"cria a.txt com o texto {a}olá{f}", [escreve("a.txt", "olá\n"), fim("Criei.")],
                      TaskState.COMPLETED)

    def test_nome_inteiro_e_literal_certos_concluem(self):
        self.caso("cria 「a.txt」 com o texto 「olá」", [escreve("a.txt", "olá\n"), fim("Criei.")],
                  TaskState.COMPLETED)
        self.caso("cria ”a.txt“ com o texto ”olá“", [escreve("b.txt", "olá\n"), fim("Criei.")],
                  TaskState.FAILED)

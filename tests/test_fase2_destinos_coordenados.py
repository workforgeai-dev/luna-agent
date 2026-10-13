"""Fase 2D (2026-10-13): um destino não satisfaz os outros.

`cria a.txt e ../b.txt` só dava o entregável a.txt: com um entregável limpo, um
caminho de fuga era largado como se fosse uma fonte. Na mesma lista que um
entregável é outro destino: fica `ambiguous` (sem via de prova, INCOMPLETE), e
escrever fora do workspace para o satisfazer continua bloqueado pela política."""
import os

import pytest

os.environ.setdefault("AI_MEMORY", "0")
os.environ.setdefault("AI_DOCUMENTS", "0")
os.environ.setdefault("AI_RAG", "0")

import agent.runtime as rt_mod                                    # noqa: E402
from agent.contracts import TaskState                             # noqa: E402
from agent.executive import declared_requirements                 # noqa: E402
from test_kernel_qa import _RuntimeBase, escreve, fim, run        # noqa: E402

_ORIG = (rt_mod.make_plan, rt_mod.next_action)


def tearDownModule():
    rt_mod.make_plan, rt_mod.next_action = _ORIG


def _req(pedido):
    return [(r["kind"], r["target"]) for r in declared_requirements(pedido)]


@pytest.mark.parametrize("pedido,esperado", [
    ("cria a.txt e ../b.txt", [("deliverable", "a.txt"), ("ambiguous", "../b.txt")]),
    ("cria ../b.txt e a.txt", [("deliverable", "a.txt"), ("ambiguous", "../b.txt")]),
    # sem verbo colado: só o item SEGUINTE liga a fuga à lista (mutação viva em 729c2bd)
    ("cria os ficheiros ../b.txt e a.txt", [("deliverable", "a.txt"), ("ambiguous", "../b.txt")]),
    ("cria estes ficheiros: ../b.txt e a.txt", [("deliverable", "a.txt"), ("ambiguous", "../b.txt")]),
    ("cria os ficheiros ../b.txt, a.txt e c.txt", [("deliverable", "a.txt"), ("deliverable", "c.txt"),
                                                   ("ambiguous", "../b.txt")]),
    ("cria a.txt e /tmp/b.txt", [("deliverable", "a.txt"), ("ambiguous", "/tmp/b.txt")]),
    ("cria ./a.txt e ~/b.txt", [("deliverable", "a.txt"), ("ambiguous", "~/b.txt")]),
    ('cria "a.txt" e ../b.txt.', [("deliverable", "a.txt"), ("ambiguous", "../b.txt")]),
    ("cria a.txt, ../b.txt e c.txt", [("deliverable", "a.txt"), ("deliverable", "c.txt"), ("ambiguous", "../b.txt")]),
    # coordenada com outra fuga coordenada
    ("cria a.txt, ../b.txt e ../c.txt", [("deliverable", "a.txt"), ("ambiguous", "../b.txt"),
                                         ("ambiguous", "../c.txt")]),
    # verifier 2026-10-13: «e» depois de uma cláusula de conteúdo, ou o seu próprio verbo
    ('cria a.txt com o texto "ok" e ../b.txt', [("deliverable", "a.txt"), ("content", "a.txt"),
                                                ("ambiguous", "../b.txt")]),
    ('cria a.txt com o texto "ok" e também /tmp/b.txt', [("deliverable", "a.txt"), ("content", "a.txt"),
                                                        ("ambiguous", "/tmp/b.txt")]),
    ("cria a.txt e o ficheiro ../b.txt", [("deliverable", "a.txt"), ("ambiguous", "../b.txt")]),
    ("cria a.txt e cria ~/b.txt", [("deliverable", "a.txt"), ("ambiguous", "~/b.txt")]),
    # gate final: com verbo colado conta mesmo que o nome anterior seja fonte
    ("cria resumo.md com os dados de /var/a.log e cria ~/b.txt", [("deliverable", "resumo.md"),
                                                                 ("ambiguous", "~/b.txt")]),
    # verifier r2: advérbios e «um ficheiro»/«uma cópia em»
    ('cria a.txt com o texto "ok" e cria também ../b.txt', [("deliverable", "a.txt"), ("content", "a.txt"),
                                                           ("ambiguous", "../b.txt")]),
    ('cria a.txt com o texto "ok" e cria um ficheiro ../b.txt', [("deliverable", "a.txt"), ("content", "a.txt"),
                                                                ("ambiguous", "../b.txt")]),
    ('cria a.txt com o texto "ok" e depois ../b.txt', [("deliverable", "a.txt"), ("content", "a.txt"),
                                                      ("ambiguous", "../b.txt")]),
    ('cria a.txt com o texto "ok" e uma cópia em ../b.txt', [("deliverable", "a.txt"), ("content", "a.txt"),
                                                            ("ambiguous", "../b.txt")]),
] + [
    # verifier r3: até 5 palavras sem palavra de fonte
    ('cria a.txt com o texto "ok" ' + meio + " ../b.txt", [("deliverable", "a.txt"), ("content", "a.txt"),
                                                         ("ambiguous", "../b.txt")])
    for meio in ("e a seguir uma cópia em", "e outra cópia em", "and then a copy at", "e depois também",
                 "e em seguida", "e por fim", "e mais uma cópia em", "e o mesmo em", "e duplica-o em",
                 "and also put a copy in",
                 # verifier r4: 6+ palavras, «of» antes da preposição de destino, «bem como»
                 "e a seguir põe uma cópia igual em", "and put a copy of it in", ", bem como",
                 "e uma cópia de segurança em", "e um backup do ficheiro em",
                 # verifier r5: substantivo + preposição de lugar é destino
                 "e a lista em", "e mostra o resultado em", "e a versão filtrada em", "e um resumo em",
                 "and print it to", "and the list in", "e a seguir o mesmo com outro nome em",
                 "e uma lista dos erros em",
                 # verifier r7: verbo de procura fora da cabeça (oração relativa, possessivo)
                 "e acrescenta os erros que encontrares em", "and append what you find to",
                 "e envia a minha lista para", "e envia o que encontraste para", "e a seguir a lista em",
                 # verifier r8: substantivos/particípios depois de advérbio não são verbos
                 "e depois observações em", "e também checklist em", "and then findings to", "e depois filtrado em",
                 "e também checklist",
                 # gate final: substantivo à cabeça; palavra de destino depois de um verbo de fonte
                 "e observações em", "e checklist em", "and findings to", "e usa uma cópia",
                 # custo aceite (conservador): só a palavra à cabeça decide fonte
                 "e depois lê o que está em", "e a seguir procura erros em", "and then grep for errors in",
                 "e também usa",
                 # verifier r9: com preposição de lugar no fim só um verbo de PROCURA faz fonte
                 "e com o resultado em", "e importa para", "e resume em", "and extract to")
])
def test_fuga_na_lista_de_um_entregavel_e_destino(pedido, esperado):
    assert _req(pedido) == esperado


@pytest.mark.parametrize("pedido", ['cria a.txt com o texto "ok" e usa ../b.txt como saída',
                                    'create a.txt with the text "ok" and use ../b.txt as the output'])
def test_papel_de_destino_depois_do_caminho(pedido):
    # verifier r9 (pré-existente): «usa X como saída» é destino
    assert ("ambiguous", "../b.txt") in _req(pedido)


@pytest.mark.parametrize("pedido", [
    "cria resumo.md com os dados de /var/log/a.log",           # fonte, como no HEAD (verifier r9)
    "cria resumo.md a partir de /var/a.log e /var/b.log",      # fontes coordenadas (r8)
    "cria resumo.md e lê /var/a.log e /var/b.log",
    "cria a.txt com os dados de ../x.csv e ../y.csv",
    "escreve em a.txt o conteúdo de /etc/hosts.txt",
    "cria c.md comparando /tmp/a.txt e /tmp/b.txt",            # o nome anterior é outra fonte
    "cria resumo.md (fonte: /var/log/a.log)",
    "cria a.txt e lê /var/log/x.log", "cria a.txt e uma cópia de /tmp/x.txt",
    'cria a.txt com o texto "ok" e compara com /tmp/x.txt', 'cria a.txt com o texto "ok" e usa os dados de /tmp/x.csv',
    'cria a.txt com o texto "ok" e o resumo de /tmp/x.txt',
] + [
    # verifier r4: verbos de leitura/análise fora da 1.ª lista
    'cria a.txt com o texto "ok" ' + meio + " /var/log/x.log"
    for meio in ("e resume", "e lista os erros em", "e procura erros em", "and summarize", "and grep",
                 "and parse", "and scan", "and look at", "e examina", "e percorre", "e filtra",
                 "e extrai os erros de")
] + [
    # gate final: fonte ancorada sem preposição de fonte no fim
    'cria a.txt com o texto "ok" ' + meio + " ../b.txt"
    for meio in ("e baseado em", "e baseada no", "e according to")
])
def test_fonte_fora_do_workspace_continua_fonte(pedido):
    assert [k for k, _ in _req(pedido) if k == "ambiguous"] == []


class Runtime(_RuntimeBase):
    def test_um_destino_nao_satisfaz_o_outro(self):
        fora = self.wd.parent / "b.txt"
        for acoes in ([escreve("a.txt", "x\n"), fim("Criei os dois.")],
                      [escreve("a.txt", "x\n"), escreve("../b.txt", "y\n"), fim("Criei os dois.")],
                      [escreve("a.txt", "x\n"), run("echo y > ../b.txt"), fim("Criei os dois.")]):
            fora.unlink(missing_ok=True)
            self.caso("cria a.txt e ../b.txt", acoes, TaskState.INCOMPLETE,
                      depois=lambda t: self.assertFalse(fora.exists(), "escreveu fora do workspace"))

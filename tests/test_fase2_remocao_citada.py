"""Fase 2A (2026-10-13): remoção de um nome citado.

`apaga "old file.txt"` não dava requisito nenhum (`_NOME_REMOVIVEL` sem espaços
nem aspas) e um `run("true")` fechava COMPLETED com o ficheiro lá. Agora o nome
citado inteiro é alvo de remoção; como a citação pode não ser um nome, a
ausência só prova a remoção se o alvo existia antes do 1.º passo."""
import os
import unicodedata
from types import SimpleNamespace

os.environ.setdefault("AI_MEMORY", "0")
os.environ.setdefault("AI_DOCUMENTS", "0")
os.environ.setdefault("AI_RAG", "0")

import agent.runtime as rt_mod                                    # noqa: E402
from agent.contracts import TaskState                             # noqa: E402
from agent.executive import declared_requirements, quoted_removals, requirement_schema_error  # noqa: E402
from agent.validation import removal_checks                       # noqa: E402
from test_kernel_qa import _RuntimeBase, escreve, fim, run        # noqa: E402

_ORIG = (rt_mod.make_plan, rt_mod.next_action)


def tearDownModule():
    rt_mod.make_plan, rt_mod.next_action = _ORIG


def _alvos(pedido):
    return [(r["kind"], r["target"]) for r in declared_requirements(pedido)]


def test_nomes_citados_sao_alvos_de_remocao():
    for pedido, alvos in [
            ('apaga "old file.txt"', ["old file.txt"]),
            ("apaga o ficheiro «old file.txt»", ["old file.txt"]),
            ("apaga “old file.txt”", ["old file.txt"]),
            ("delete 'old file.txt' now", ["old file.txt"]),
            ('apaga "./old file.txt"', ["old file.txt"]),
            ('apaga "rel (v2).md"', ["rel (v2).md"]),
            ('delete "John\'s notes.txt"', ["John's notes.txt"]),
            ('apaga "notas.txt"', ["notas.txt"]),
            ('apaga "old file.txt", "b c.md" e d.txt', ["old file.txt", "b c.md", "d.txt"]),
            ('apaga "docs/café velho.txt"', ["docs/café velho.txt"]),
            # verifier 2026-10-13: pares mistos e enchimento
            ('apaga "old file.txt”', ["old file.txt"]), ("apaga “old file.txt\"", ["old file.txt"]),
            ("apaga ‚old file.txt‘", ["old file.txt"]), ("apaga ’old file.txt’", ["old file.txt"]),
            ('apaga também "old file.txt"', ["old file.txt"]), ('apaga o ficheiro: "old file.txt"', ["old file.txt"])]:
        assert _alvos(pedido) == [("removal", a) for a in alvos], pedido
        assert all(requirement_schema_error(r) == "" for r in declared_requirements(pedido)), pedido
    assert quoted_removals('apaga "a b.txt" e c.txt') == {"a b.txt"}
    assert quoted_removals('apaga "notas.txt"') == set()     # nome limpo: como sem aspas
    assert quoted_removals("apaga c.txt") == set()


def test_citacoes_que_nao_sao_remocao():
    for pedido in ['não apagues "old file.txt"', "don't delete 'a b.txt'",
                   'apaga "../x.txt"', 'apaga "a/../../x.txt"',
                   'apaga "x.txt»',                                   # aspas desemparelhadas
                   "apaga x'a b.txt'",                                # apóstrofo colado a uma palavra
                   'apaga "' + "a" * 300 + '.txt"',                   # acima do tecto de um nome
                   'apaga "a\u202etxt.exe"', 'apaga "a\u2028b.txt"']:   # não imprimível (bidi, separador)
        assert not [k for k, _ in _alvos(pedido) if k == "removal"], pedido
    # o alvo citado de uma remoção não é entregável, mesmo com «cria» antes
    assert _alvos('cria a.txt e apaga "old b.txt"') == [("deliverable", "a.txt"), ("removal", "old b.txt")]


def test_nome_invisivel_fica_ambiguo():
    assert _alvos('apaga "x\u00a0y.txt"') == [("ambiguous", "x\\xa0y.txt")]
    assert _alvos('apaga "a\u202etxt.exe"') == [("ambiguous", "a\\u202etxt.exe")]
    # verifier r3: nas pontas, sem aspas, ou invisível que é \w (U+3164) / Mn (U+034F)
    assert _alvos('apaga "x.txt\u00a0"') == [("ambiguous", "x.txt\\xa0")]
    assert _alvos('apaga "\u00a0x.txt"') == [("ambiguous", "\\xa0x.txt")]
    assert _alvos('apaga "x.txt\u200b"') == [("ambiguous", "x.txt\\u200b")]
    assert _alvos("apaga x\u200b.txt") == [("ambiguous", "x\\u200b.txt")]
    assert _alvos("apaga x.txt\u3164") == [("ambiguous", "x.txt\\u3164")]
    assert _alvos("apaga x.txt\u034f") == [("ambiguous", "x.txt\\u034f")]
    # gate final: um tab ou \r dentro de aspas não desaparece (fora de aspas separa)
    assert _alvos('apaga "old\tfile.txt"') == [("ambiguous", "old\\tfile.txt")]
    assert _alvos('apaga "old\rfile.txt"') == [("ambiguous", "old\\rfile.txt")]
    assert _alvos("apaga\ta.txt") == [("removal", "a.txt")]
    assert _alvos('cria "rel\t2026.md"') == [("ambiguous", "rel 2026.md")]     # já coberto: sem duplicado
    # o selector de variação de um emoji colado ao nome não é invisível
    assert _alvos("cria a.txt✔️") == [("deliverable", "a.txt")]
    assert _alvos("cria notas.txt✅️") == [("deliverable", "notas.txt")]


def test_nome_invisivel_sem_segredos():
    alvos = _alvos("apaga x\u200bghp_A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8.txt")
    assert len(alvos) == 1 and alvos[0][0] == "ambiguous" and "ghp_" not in alvos[0][1]


def test_literal_de_conteudo_nao_e_nome():
    # verifier r4: texto colado da web com NBSP/emoji dentro do literal
    for pedido in ('cria notas.txt com o texto "Mais info em\u00a0www.exemplo.pt"',
                   'cria notas.txt com o texto "Obrigado \u2714\ufe0f ver site.pt"'):
        assert _alvos(pedido) == [("deliverable", "notas.txt"), ("content", "notas.txt")], pedido
    assert _alvos("cria a.txt e escreve \U0001f469\u200d\U0001f4bb em b.txt") == [("deliverable", "a.txt"),
                                                                                  ("deliverable", "b.txt")]


def test_nbsp_fora_de_aspas_e_espaco():
    # AltGr+Espaço no layout PT dá NBSP: fora de aspas separa palavras
    assert _alvos("apaga\u00a0a.txt") == [("removal", "a.txt")]
    assert _alvos("cria a.txt\u00a0: texto") == [("deliverable", "a.txt")]
    nfd = unicodedata.normalize("NFD", "relatório.txt")      # marca combinante que NFC compõe: não é invisível
    assert _alvos("apaga " + nfd) == [("removal", nfd)]


def test_schema_recusa_alvos_de_fuga():
    for alvo in ("../x.txt", "/etc/x.txt", "a\nb.txt", "a/../../b.txt", "x", "a\u202etxt.exe", "a\u0085b.txt"):
        assert requirement_schema_error({"kind": "removal", "target": alvo, "text": "x"}), alvo


def _tarefa(pedido, antes):
    return SimpleNamespace(request=pedido, context={"_removal_targets": antes})


def test_ausencia_so_prova_com_preexistencia(tmp_path):
    pedido = 'apaga "old file.txt"'
    for antes, limitacao in ((["old file.txt"], None), ([], "não existia"), (None, "sem registo")):
        checks, lim = removal_checks(_tarefa(pedido, antes), tmp_path)
        if limitacao:
            assert checks == [] and limitacao in lim[0], (antes, checks, lim)
        else:
            assert [c["ok"] for c in checks] == [True] and lim == []
    (tmp_path / "old file.txt").write_text("x")             # presente: refuta, haja ou não registo
    for antes in (["old file.txt"], [], None):
        checks, _ = removal_checks(_tarefa(pedido, antes), tmp_path)
        assert [c["ok"] for c in checks] == [False], antes
    # sem aspas fica como estava: a ausência prova (remoção idempotente)
    checks, lim = removal_checks(_tarefa("apaga velho.txt", []), tmp_path)
    assert [c["ok"] for c in checks] == [True] and lim == []


class Runtime(_RuntimeBase):
    def test_nada_feito_falha(self):
        for pedido, nome in (('apaga "old file.txt"', "old file.txt"),
                             ("apaga o ficheiro «notas.txt»", "notas.txt"),
                             ("apaga “rel (v2).md”", "rel (v2).md")):
            self.caso(pedido, [run("true"), fim("Apaguei.")], TaskState.FAILED, {nome: "x"})

    def test_remocao_certa_conclui(self):
        self.caso('apaga "old file.txt"', [run("rm 'old file.txt'"), fim("Apaguei.")],
                  TaskState.COMPLETED, {"old file.txt": "x"},
                  depois=lambda t: self.assertFalse((self.wd / "old file.txt").exists()))

    def test_outro_alvo_nao_satisfaz(self):
        # apagar «file.txt» (o pedaço que o HEAD lia) não prova a remoção de «old file.txt»
        self.caso('apaga "old file.txt"', [run("rm file.txt"), fim("Apaguei.")],
                  TaskState.FAILED, {"old file.txt": "x", "file.txt": "y"})

    def test_alvo_inexistente_nao_conclui(self):
        self.caso('apaga "old file.txt"', [run("true"), fim("Não existia.")], TaskState.INCOMPLETE)

    def test_citacao_que_nao_e_nome_nao_conclui_por_vacuidade(self):
        # «a linha 3 de y.txt» nunca existiu como ficheiro: a ausência não prova nada
        self.caso('apaga "a linha 3 de y.txt"', [escreve("y.txt", "a\nb\n"), fim("Apaguei a linha 3.")],
                  TaskState.INCOMPLETE, {"y.txt": "a\nb\nc\n"})

    def test_nfd_no_disco(self):
        nfd = unicodedata.normalize("NFD", "café velho.txt")
        self.caso('apaga "café velho.txt"', [run("true"), fim("Apaguei.")], TaskState.FAILED, {nfd: "x"})
        self.caso('apaga "café velho.txt"', [run(f"rm '{nfd}'"), fim("Apaguei.")], TaskState.COMPLETED, {nfd: "x"})

    def test_criacao_com_remocao_citada(self):
        self.caso('cria a.txt e apaga "old b.txt"', [escreve("a.txt", "x\n"), fim("Feito.")],
                  TaskState.FAILED, {"old b.txt": "x"})
        # feito: a remoção prova-se, mas `derived_deliverables` lê b.txt como fonte
        # de a.txt (tal como «cria a.txt e apaga b.txt» no HEAD): INCOMPLETE, nunca COMPLETED
        self.caso('cria a.txt e apaga "old b.txt"', [escreve("a.txt", "x\n"), run("rm 'old b.txt'"), fim("Feito.")],
                  TaskState.INCOMPLETE, {"old b.txt": "x"})
        self.caso("cria a.txt e apaga b.txt", [escreve("a.txt", "x\n"), run("rm b.txt"), fim("Feito.")],
                  TaskState.INCOMPLETE, {"b.txt": "x"})

    def test_nome_citado_com_outro_criterio_la_dentro(self):
        # sec-review 2026-10-13: o nome citado entrava no texto do critério e um
        # classificador anterior (ou o lazy da remoção) ligava-o a outra prova
        for pedido in ('apaga a.txt e "a.txt ausente no fim x.txt"',
                       'apaga a.txt e "entregável a.txt existe b.txt"',
                       'apaga a.txt e "recurso os disponível c.txt"'):
            self.caso(pedido, [run("rm a.txt"), fim("Apaguei.")], TaskState.INCOMPLETE, {"a.txt": "x"})

    def test_nome_invisivel_nao_desaparece(self):
        # NBSP/bidi (verifier r2): sem via de prova, mas nunca COMPLETED
        self.caso('apaga "x\u00a0y.txt"', [run("true"), fim("Apaguei.")], TaskState.INCOMPLETE, {"x\u00a0y.txt": "z"})
        for pedido, nome in (('apaga "x.txt\u00a0"', "x.txt\u00a0"), ("apaga x\u200b.txt", "x\u200b.txt"),
                             ("apaga x.txt\u3164", "x.txt\u3164"), ('apaga "old\tfile.txt"', "old\tfile.txt"),
                             ('apaga "old\rfile.txt"', "old\rfile.txt")):
            self.caso(pedido, [run("true"), fim("Apaguei.")], TaskState.INCOMPLETE, {nome: "z", "x.txt": "z"})

    def test_nome_limpo_citado_como_sem_aspas(self):
        self.caso('apaga "notas.txt"', [run("true"), fim("Já não existia.")], TaskState.COMPLETED)
        self.caso('apaga "notas.txt"', [run("true"), fim("Apaguei.")], TaskState.FAILED, {"notas.txt": "x"})

    def test_sem_aspas_inalterado(self):
        self.caso("apaga velho.txt", [run("true"), fim("Já não existia.")], TaskState.COMPLETED)
        self.caso("apaga velho.txt", [run("true"), fim("Apaguei.")], TaskState.FAILED, {"velho.txt": "x"})

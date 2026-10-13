"""Fase 3 (2026-10-12): nomes de ficheiro dentro de citações.

`_FICHEIRO_NOMEADO` não tem espaços: em 'cria "meu ficheiro.txt"' só via
«ficheiro.txt», e o trabalho certo dava FAILED enquanto um ficheiro.txt
qualquer dava COMPLETED. Ler a citação inteira como nome foi tentado e
recusado (verifier r2): comandos entre backticks, frases citadas e restrições
citadas passavam a nomes ou desapareciam. Contrato: um nome que é só PARTE de
uma citação (`_CITACAO_COM_NOME`) não é entregável; o nome verdadeiro é
ambíguo e a task fica INCOMPLETE. Também: o prefixo colado a uma aspa
(`../"x.txt"`) conta como prefixo truncado.
Sonda: experiments/fase3-2026-10-12/p_aspas.py."""
import os

import pytest

os.environ.setdefault("AI_MEMORY", "0")
os.environ.setdefault("AI_DOCUMENTS", "0")
os.environ.setdefault("AI_RAG", "0")

import agent.runtime as rt_mod                                   # noqa: E402
from agent.contracts import TaskState                            # noqa: E402
from agent.executive import declared_deliverables                # noqa: E402
from test_kernel_qa import _RuntimeBase, escreve, fim, run       # noqa: E402

_ORIG = (rt_mod.make_plan, rt_mod.next_action)


def tearDownModule():
    rt_mod.make_plan, rt_mod.next_action = _ORIG


@pytest.mark.parametrize("pedido, entregaveis", [
    # parte de uma citação: não é entregável
    ('cria "meu ficheiro.txt" com olá', []),
    ("cria 'meu ficheiro.txt'", []),
    ("cria «meu ficheiro.txt» e “outro nome.md”", []),
    ('cria "a.txt e b.txt"', []),
    ('cria "a,b.txt"', []),
    ('Cria a.txt com olá. "Não alteres config.json"', ["a.txt"]),
    ("Cria saida.txt com o resultado de `wc -l notas.md`", ["saida.txt"]),
    # a citação é o nome inteiro, ou não há citação: como antes
    ('cria "notas.txt" e a.txt', ["notas.txt", "a.txt"]),
    ("cria `notas.md`", ["notas.md"]),
    ('escreve "olá" em a.txt e "adeus" em b.txt', ["a.txt", "b.txt"]),
    ("cria a.txt com o texto 'olá' e b.txt", ["a.txt", "b.txt"]),
    ("cria a.txt, it's fine", ["a.txt"]),          # apóstrofo colado a letra não abre citação
    ("create the user's a.txt' now", ["a.txt"]),
    # prefixo de caminho colado à aspa
    ('cria ../"x.txt"', []),
    ("cria ~/'x.txt'", []),
    ('cria ./"x.txt"', ["x.txt"]),
    ('cria "./a.txt"', ["a.txt"]),
    ("cria ficheiro\"a.txt\"", ["a.txt"]),          # palavra colada à aspa não é caminho
    ('grava em out/"c.txt"', ["out/c.txt"]),
    # dotfile e URL como antes (descartados, sem requisito), com ou sem aspas (verifier r10)
    ("cria .github/workflows/ci.yml", []), ("cria `.github/workflows/ci.yml`", []), ('cria ".env.json"', []),
    ("cria a.md com o texto olá e `.github/ci.yml` com o texto on: push", ["a.md"]),
    # aspa escapada não é caminho Windows (verifier r10)
    ('cria \\"x.txt\\" com o texto olá', ["x.txt"]),
])
def test_entregaveis(pedido, entregaveis):
    assert declared_deliverables(pedido) == entregaveis


@pytest.mark.parametrize("pedido", [
    "cria y.txt e apaga /tmp/lixo.txt", "cria resumo.md a partir de /tmp/notas.txt",
    "cria parse.py que lê /var/log/app.log", "cria fetch.py que descarrega https://example.com/data.json",
    "cria fetch.py para https://example.com/data.json",
    "cria um cliente para https://example.com/data.json",   # URL sem entregável limpo
    "cria .github/workflows/ci.yml que corre pytest",
    'cria notas.md e README.md com a frase "consulta notas.md"',
    'cria resumo.md com base em "dados brutos.csv"', 'cria a.txt com o resumo de "relatório (v2).md"',
    # com entregável limpo, o caminho de fuga é fonte: como no HEAD (verifier r9)
    "cria resumo.md com os dados de /var/log/a.log", "cria resumo.md (fonte: /var/log/a.log)",
    "cria c.md comparando /tmp/a.txt e /tmp/b.txt", "cria resumo.md, usando /var/a.log; /var/b.log",
    'escreve em out.md o output de "/usr/local/bin/foo.sh"',
])
def test_fonte_url_ou_dotfile_nao_sao_ambiguos(pedido):
    from agent.executive import declared_requirements
    assert not [r for r in declared_requirements(pedido) if r["kind"] == "ambiguous"]


@pytest.mark.parametrize("pedido, fonte", [
    # fonte ou remoção fora do workspace sem saída nomeada: o verifier r7 largava
    # tudo (req [] e `run("true")` concluía); a Fase 2E (2026-10-13) mantém a
    # obrigação de criar, sem destino lido: ambígua, INCOMPLETE
    ("cria um backup e apaga /tmp/velho.txt", "/tmp/velho.txt"),
    ("gera um relatório depois de remover ../build/out.log", "../build/out.log"),
    ("gera um relatório a partir de /var/log/syslog.log", "/var/log/syslog.log"),
    ("escreve um resumo de /var/log/auth.log", "/var/log/auth.log"),
    # o mesmo entre aspas e em listas (verifier r8)
    ('gera um relatório a partir de "/var/log/syslog.log"', "/var/log/syslog.log"),
    ("gera um relatório a partir de «/var/log/syslog.log»", "/var/log/syslog.log"),
    ('cria um backup e apaga "/tmp/velho.txt"', "/tmp/velho.txt"),
    ('cria um backup e apaga "../velho.txt"', "../velho.txt"),
    ('cria o relatório com base em "C:\\dados\\x.csv"', "C:\\dados\\x.csv"),
    ("gera um relatório a partir de /var/log/a.log e /var/log/b.log", "/var/log/a.log"),
    ("cria um backup e apaga /tmp/a.txt e /tmp/b.txt", "/tmp/a.txt"),
    ('gera um relatório lendo "/var/log/a.log" e "/var/log/b.log"', "/var/log/a.log"),
    ("gera um relatório a partir de /var/a.log, /var/b.log e /var/c.log", "/var/a.log"),
])
def test_criacao_so_com_fonte_fica_sem_destino(pedido, fonte):
    from agent.executive import declared_requirements
    assert [(r["kind"], r["target"]) for r in declared_requirements(pedido)] == [
        ("ambiguous", f"destino por nomear (o pedido só nomeia {fonte})")]


@pytest.mark.parametrize("pedido, alvo", [
    # na dúvida é ambíguo: a palavra de fonte só conta colada ao nome (verifier r5)
    ('cria um checklist "a b.txt"', "a b.txt"), ('create "data from api.json"', "data from api.json"),
    ('cria a partir do modelo o ficheiro "meu ficheiro.txt"', "meu ficheiro.txt"),
    ('create from the template a file called "my notes.txt"', "my notes.txt"),
    # Windows, URL falso, citação sem nome legível, „”
    ('cria out\\"c.txt"', "out\\c.txt"), ("cria C:\\Users\\me\\x.txt", "\\Users\\me\\x.txt"),
    ("escreve o resultado em destino:/tmp/x.txt", "/tmp/x.txt"), ("cria ..\\..\\x.txt", "..\\..\\x.txt"),
    ('cria "relatório (v2).md"', "relatório (v2).md"), ('cria „meu ficheiro.txt”', "meu ficheiro.txt"),
    # tudo caiu por fonte colada: o pedido não fica sem requisito (verifier r6)
    ('cria o ficheiro a partir de "modelo base.md"', "modelo base.md"),
    ('grava a copia "backup final.md"', "backup final.md"), ('save a copy "backup final.md"', "backup final.md"),
    ('guarda o download "dados brutos.csv"', "dados brutos.csv"),
    # a vírgula que fecha um aposto não é lista: o destino citado fica (verifier r9)
    ('cria x.md com o texto olá e, a partir de a.csv, "meu y.md"', "meu y.md"),
    ('cria x.md com o texto olá e, a partir de /tmp/a.csv, "meu y.md"', "meu y.md"),
    ('create, from a.csv, "my report.md"', "my report.md"),
    ('cria o relatório a partir de a.csv e "meu relatorio final.md"', "meu relatorio final.md"),
    # `\` isolado só é escape colado a uma aspa: «C:\x.txt» é caminho (auditoria final)
    ("cria C:\\x.txt com o texto olá", "\\x.txt"), ("cria %USERPROFILE%\\notas.txt com o texto olá", "\\notas.txt"),
    # o HEAD exigia o nome: nunca passa a descartável, mesmo com entregável limpo (verifier r10)
    ('cria a.md com o texto olá e "/tmp/meu x.txt" com o texto adeus', "/tmp/meu x.txt"),
    ('cria a.md com o texto olá e ~/"x.txt" com o texto adeus', "~/x.txt"),
    ('cria a.md e "../meu b.md"', "../meu b.md"), ('cria a.md e "C:\\meu x.txt"', "C:\\meu x.txt"),
    # download citado com espaços: não há outro requisito, não se larga (verifier r11);
    # a remoção citada é agora um requisito de remoção (Fase 2A, ver abaixo)
    ('cria resumo.md e descarrega "dados 2024.csv"', "dados 2024.csv"),
    # falso INCOMPLETE aceite: frase citada que acaba num nome
    ('escreve em a.txt a frase "lê o README.md"', "lê o README.md"),
])
def test_ambiguo(pedido, alvo):
    from agent.executive import declared_requirements
    assert [r["target"] for r in declared_requirements(pedido) if r["kind"] == "ambiguous"] == [alvo]


@pytest.mark.parametrize("pedido,alvo", [
    ('cria a.md com o texto olá e apaga "old file.txt"', "old file.txt"),
    ('create a.md with the text hello and delete "old notes.txt"', "old notes.txt"),
])
def test_remocao_citada_e_remocao(pedido, alvo):
    # r11 dava `ambiguous` (INCOMPLETE); a Fase 2A prova-a ou refuta-a
    from agent.executive import declared_requirements
    assert [(r["kind"], r["target"]) for r in declared_requirements(pedido) if r["kind"] != "deliverable"
            and r["kind"] != "content"] == [("removal", alvo)]


def test_alvo_ambiguo_normalizado_e_imprimivel():
    from agent.executive import declared_requirements, requirement_schema_error
    r = [r for r in declared_requirements('cria "a b.txt" e cria "a \x1b b.txt" e cria "a\tb.txt"')
         if r["kind"] == "ambiguous"]
    assert [x["target"] for x in r] == ["a b.txt"]
    assert requirement_schema_error({"kind": "ambiguous", "target": "a\x1bb", "text": "x"})


def test_alvo_ambiguo_sem_segredos_nem_quebras():
    from agent.executive import declared_requirements
    r = [r for r in declared_requirements("guarda em out.txt o output de `curl -u admin:"
                                          "ghp_A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8 -o resposta final.json`")
         if r["kind"] == "ambiguous"]
    assert r and "ghp_" not in r[0]["target"] + r[0]["text"]


def test_nome_que_nao_se_le_com_seguranca_e_requisito_sem_prova():
    from agent.executive import declared_requirements, requirement_criterion, requirement_schema_error
    for pedido, alvo in (('cria "meu ficheiro.txt" com olá', "meu ficheiro.txt"), ('cria ../"x.txt"', "../x.txt"),
                         ("cria ../x.txt", "../x.txt"), ("cria /tmp/r.md", "/tmp/r.md"),
                         ('cria "a.txt e b.txt"', "a.txt e b.txt"), ("cria ‘meu ficheiro.txt’", "meu ficheiro.txt"),
                         ('cria „meu ficheiro.txt“', "meu ficheiro.txt"), ('cria "o\'neil notes.txt"', "o'neil notes.txt"),
                         ('cria "../x.txt"', "../x.txt"), ('cria "/tmp/meu ficheiro.txt"', "/tmp/meu ficheiro.txt"),
                         ('cria "C:\\x\\y.txt"', "C:\\x\\y.txt"), ("cria a partir do zero ../x.txt", "../x.txt")):
        reqs = [r for r in declared_requirements(pedido) if r["kind"] == "ambiguous"]
        assert [r["target"] for r in reqs] == [alvo], pedido
        assert not requirement_schema_error(reqs[0]) and requirement_criterion(reqs[0]) == ""


class Runtime(_RuntimeBase):
    P = 'cria "meu ficheiro.txt" com o texto olá'

    def test_nome_parcial_nunca_conclui(self):
        # antes: certo → FAILED, «ficheiro.txt» → COMPLETED
        # sem entregável nenhum, um run que não escreve nada concluía (verifier r3)
        for acoes in ([escreve("meu ficheiro.txt", "olá\n"), fim("Criei.")],
                      [escreve("ficheiro.txt", "olá\n"), fim("Criei.")],
                      [run("true"), fim("Criei.")]):
            self.caso(self.P, acoes, TaskState.INCOMPLETE)
        self.caso('Cria "./relatorio.md" e não alteres config.json', [run("true"), fim("Criei.")],
                  TaskState.FAILED, {"config.json": "{}"})

    def test_prefixo_colado_a_aspa_nunca_conclui(self):
        # antes: COMPLETED com x.txt no workspace
        for p in ('cria ../"x.txt" com o texto olá', "cria ~/'x.txt' com o texto olá", "cria ../x.txt com olá",
                  'cria um checklist "a b.txt"', 'cria "relatório (v2).md"', 'cria out\\"c.txt"',
                  'cria o ficheiro a partir de "modelo base.md"', 'save a copy "backup final.md"'):
            for acoes in ([escreve("x.txt", "olá\n"), fim("Criei.")], [run("true"), fim("Criei.")]):
                self.caso(p, acoes, TaskState.INCOMPLETE)

    def test_aposto_de_fonte_nao_engole_o_destino(self):
        # r9: só x.md escrito dava COMPLETED
        self.caso('cria x.md com o texto olá e, a partir de /tmp/a.csv, "meu y.md"',
                  [escreve("x.md", "olá\n"), fim("Criei.")], TaskState.INCOMPLETE)

    def test_nome_que_o_head_exigia_nunca_se_perde(self):
        # r10: só a.md escrito dava COMPLETED (HEAD: FAILED)
        for x in ('"/tmp/meu x.txt"', '~/"x.txt"'):
            self.caso(f"cria a.md com o texto olá e {x} com o texto adeus",
                      [escreve("a.md", "olá\n"), fim("Criei.")], TaskState.INCOMPLETE)
        self.caso('cria a.md com o texto olá e \\"x.txt\\" com o texto adeus',
                  [escreve("a.md", "olá\n"), fim("Criei.")], TaskState.FAILED)

    def test_remocao_citada_com_espacos_nunca_conclui(self):
        # r11: «old file.txt» ficava e a task dava COMPLETED (HEAD: FAILED); r11
        # fechava INCOMPLETE, a Fase 2A refuta-a: o ficheiro continua lá
        self.caso('cria a.md com o texto olá e apaga "old file.txt"', [escreve("a.md", "olá\n"), fim("Feito.")],
                  TaskState.FAILED, {"old file.txt": "x\n"})

    def test_ponto_barra_dentro_da_aspa_como_sem_aspas(self):
        for p in ('cria "./a.txt" com o texto olá', "cria './a.txt' com o texto olá", "cria ./a.txt com o texto olá"):
            self.caso(p, [escreve("a.txt", "olá\n"), fim("Criei.")], TaskState.COMPLETED)

    def test_nome_citado_inteiro_como_antes(self):
        self.caso('cria "notas.txt" com o texto olá', [escreve("notas.txt", "olá\n"), fim("Criei.")],
                  TaskState.COMPLETED)
        self.caso('cria "notas.txt" com o texto olá', [escreve("notas.txt", "adeus\n"), fim("Criei.")],
                  TaskState.FAILED)

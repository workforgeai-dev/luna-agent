"""§42: artefacto auxiliar NÃO pedido numa tarefa cujo produto é a resposta.

Bench opevo-2026-10-06 (gatefix2/3, ops_log live): o agente respondia certo a
«analisa app.log: quantos erros há e qual é o erro mais frequente?», o
critério DATA ficava VERIFIED, e um `error_report.txt` escrito por iniciativa
própria deixava a task INCOMPLETE («conteúdo derivado não verificado
mecanicamente: error_report.txt (de app.log)»): false_failure.

Contrato: um ficheiro CRIADO pela task com uma tool de escrita, em `.txt`/`.md`,
num pedido que não pede ficheiro nenhum (sem entregáveis, destinos, obrigações
de conteúdo nem transformação; só famílias DATA de moldura fechada, sem a
tabular nem a contagem) e com TODAS as obrigações da resposta provadas por
`dados:`, não bloqueia a conclusão: fica registado como limitação («não
verificado»). O conteúdo não se verifica (não há régua fiável para o que
ninguém pediu). Não substitui a resposta, não cobre alterar, mover, copiar ou
apagar o que já existia, e não se aplica quando o pedido pede um produto em
ficheiro."""
import json
import os

import pytest

os.environ.setdefault("AI_MEMORY", "0")
os.environ.setdefault("AI_DOCUMENTS", "0")
os.environ.setdefault("AI_RAG", "0")

import agent.runtime as rt_mod                                   # noqa: E402
from agent.verification import gate_completion                   # noqa: E402
from agent.contracts import TaskState                            # noqa: E402
from test_kernel_qa import R, _RuntimeBase, _acao, _cli, escreve, fim, run  # noqa: E402

_ORIG = (rt_mod.make_plan, rt_mod.next_action)

APP_LOG = ("2026-10-01 10:00:01 INFO start\n2026-10-01 10:00:02 ERROR db timeout\n"
           "2026-10-01 10:00:03 WARN slow\n2026-10-01 10:00:04 ERROR db timeout\n"
           "2026-10-01 10:00:05 ERROR disk full\n2026-10-01 10:00:06 INFO ok\n"
           "2026-10-01 10:00:07 ERROR db timeout\n")
P = "analisa app.log: quantos erros há e qual é o erro mais frequente?"
LER = {"thought": "l", "tool": "read_file", "args": {"path": "app.log"}}
CERTA = "Encontrei 4 erros no app.log. O erro mais frequente é 'db timeout', que ocorre 3 vezes."
# o relatório real do bench (gatefix2-single-1)
REL_BENCH = ("Relatório de Análise de Erros (app.log)\n\nTotal de erros encontrados: 4\n\n"
             "Erro mais frequente:\n- Mensagem: db timeout\n- Frequência: 3 vezes\n\nDetalhe dos erros:\n"
             "1. 2026-10-01 10:00:02 ERROR db timeout\n2. 2026-10-01 10:00:04 ERROR db timeout\n"
             "3. 2026-10-01 10:00:05 ERROR disk full\n4. 2026-10-01 10:00:07 ERROR db timeout")
REL_ERRADO = "Total de erros: 7.\n"


def tearDownModule():
    rt_mod.make_plan, rt_mod.next_action = _ORIG


class Auxiliar(_RuntimeBase):
    LOG = {"app.log": APP_LOG}

    def limitacoes(self, t):
        return " | ".join((t.validation or {}).get("limitations") or [])

    def test_resposta_provada_com_relatorio_auxiliar_conclui(self):
        def nota(t):
            self.assertIn("error_report.txt", self.limitacoes(t))
        self.caso(P, [LER, escreve("error_report.txt", REL_BENCH),
                      fim(CERTA + " Relatório guardado em error_report.txt.")],
                  TaskState.COMPLETED, self.LOG, depois=nota)

    def test_sem_relatorio_conclui_como_antes(self):
        self.caso(P, [LER, fim(CERTA)], TaskState.COMPLETED, self.LOG)

    def test_relatorio_auxiliar_nao_e_verificado_mas_fica_assinalado(self):
        # sem régua fiável para um ficheiro não pedido: não refuta nem prova; a
        # conclusão é sobre o pedido, e o ficheiro fica como limitação visível
        # (refutar por números soltos dava falsos FAILED: «reunião às 15»)
        def nota(t):
            self.assertIn("error_report.txt", self.limitacoes(t))
        self.caso(P, [LER, escreve("error_report.txt", REL_ERRADO), fim(CERTA)], TaskState.COMPLETED, self.LOG,
                  depois=nota)
        self.caso(P, [LER, escreve("notas.txt", "lembrar: reunião às 15\n"), fim(CERTA)], TaskState.COMPLETED,
                  self.LOG)

    def test_mover_ou_apagar_o_que_existia_nao_e_auxiliar(self):
        for acao in (run("mv outro.txt outro.bak"), run("mkdir arq && mv outro.txt arq/outro.txt")):
            self.caso(P, [LER, acao, fim(CERTA)], TaskState.INCOMPLETE, {**self.LOG, "outro.txt": "x\n"})

    def test_symlink_criado_nao_e_auxiliar(self):
        self.caso(P, [LER, run("ln -s app.log h.txt"), fim(CERTA)], TaskState.INCOMPLETE, self.LOG)
        self.caso(P, [LER, run("ln -s outro.txt h.txt"), escreve("h.txt", "x\n"), fim(CERTA)],
                  TaskState.INCOMPLETE, self.LOG)

    def test_apagar_o_que_existia_ao_lado_do_auxiliar_nao_conclui(self):
        # o `rm` não deixa artefacto; com algo desaparecido, nada do que foi escrito é «criado»
        self.caso(P, [LER, run("rm outro.txt"), escreve("r.txt", "4 erros\n"), fim(CERTA)],
                  TaskState.INCOMPLETE, {**self.LOG, "outro.txt": "x\n"})

    def test_familia_tabular_nao_isenta(self):
        # o parser tabular mantém a obrigação em «… e faz um gráfico»: o ficheiro pode ser o produto
        ler = {"thought": "l", "tool": "read_file", "args": {"path": "vendas.csv"}}
        self.caso("qual é a soma da coluna valor em vendas.csv e faz um gráfico",
                  [ler, escreve("grafico.md", "lixo"), fim("A soma é 599.")], TaskState.INCOMPLETE,
                  {"vendas.csv": "item,valor\na,100\nb,499\n"})

    def test_familia_contagem_nao_isenta(self):
        # a contagem mantém a obrigação num pedido composto: o ficheiro pode ser o
        # pedido («copy notas.md to backup.md»), e um backup com lixo não é auxiliar
        docs = {"docs/a.txt": "a\n", "docs/b.txt": "b\n", "notas.md": "conteudo real\n"}
        for pedido in ("count the .txt files in docs/ and copy notas.md to backup.md",
                       "conta os ficheiros .txt em docs/ e copia notas.md para backup.md"):
            self.caso(pedido, [run("ls docs"), escreve("backup.md", "LIXO\n"),
                               fim("There are 2 .txt files in docs/. Copied notas.md to backup.md.")],
                      TaskState.INCOMPLETE, docs)
        self.caso("count the .txt files in docs/, then back up notas.md",
                  [run("ls docs"), escreve("notas.md.bak", "LIXO\n"), fim("There are 2 .txt files. Backed up.")],
                  TaskState.INCOMPLETE, docs)

    def test_so_tool_de_escrita_em_txt_ou_md_e_auxiliar(self):
        # mv/cp/ln/redirecção são `run`: podem trazer o que já existia (de pastas
        # que o snapshot não percorre); código e ficheiros de arranque nunca são notas
        self.caso(P, [LER, run("mv .cfg/token token.txt"), fim(CERTA)], TaskState.INCOMPLETE,
                  {**self.LOG, ".cfg/token": "segredo\n"})
        self.caso(P, [LER, run("grep ERROR app.log > errors.txt"), fim(CERTA)], TaskState.INCOMPLETE, self.LOG)
        for nome in ("sitecustomize.py", "conftest.py", "x.pth", ".envrc", "out.json", ".notas/r.txt"):
            self.caso(P, [LER, escreve(nome, "import os\n"), fim(CERTA)], TaskState.INCOMPLETE, self.LOG)
        for nome in ("requirements.txt", "dev-requirements.txt", "CMakeLists.txt", "README.md", "AGENTS.md",
                     "CLAUDE.md", "CLAUDE.local.md", "robots.txt"):
            self.caso(P, [LER, escreve(nome, "LIXO\n"), fim(CERTA)], TaskState.INCOMPLETE, self.LOG)
        self.caso(P, [LER, escreve("out/error_report.md", REL_BENCH), fim(CERTA)], TaskState.COMPLETED, self.LOG)

    def test_auxiliar_com_crlf_conclui(self):
        self.caso(P, [LER, escreve("error_report.txt", REL_BENCH.replace("\n", "\r\n")), fim(CERTA)],
                  TaskState.COMPLETED, self.LOG)

    def test_fifo_no_lugar_do_auxiliar_nao_bloqueia_a_validacao(self):
        self.caso(P, [LER, escreve("r.txt", "x\n"), run("rm r.txt && mkfifo r.txt"), fim(CERTA)],
                  TaskState.INCOMPLETE, self.LOG)

    def test_conteudo_final_tem_de_ser_o_do_write_file(self):
        # um run depois do write_file troca o conteúdo (de uma pasta que o snapshot não vê)
        ficheiros = {**self.LOG, ".cfg/token.txt": "segredo\n"}
        for acao in (run("mv .cfg/token.txt r.txt"), run("cat .cfg/token.txt > r.txt")):
            self.caso(P, [LER, escreve("r.txt", "x\n"), acao, fim(CERTA)], TaskState.INCOMPLETE, ficheiros)

    def test_tarefa_realmente_falhada_continua_falhada(self):
        self.caso(P, [LER, escreve("error_report.txt", REL_BENCH),
                      fim("Encontrei 7 erros; o mais frequente é disk full.")], TaskState.FAILED, self.LOG)

    def test_relatorio_nao_substitui_a_resposta(self):
        # a resposta não diz o valor; o relatório di-lo, mas não é a resposta,
        # e o §42 continua a ser razão mostrada
        def razao(t):
            self.assertIn("error_report.txt", (gate_completion(t) or {}).get("reason", ""))
        self.caso(P, [LER, escreve("error_report.txt", REL_BENCH), fim("Relatório guardado em error_report.txt.")],
                  TaskState.INCOMPLETE, self.LOG, depois=razao)

    def test_pedido_sem_obrigacao_de_dados_nao_isenta(self):
        # «analisa app.log» não tem valor pedido: o ficheiro escrito é o produto
        self.caso("analisa app.log", [LER, escreve("notas.txt", "4 erros\n"), fim("Analisei o app.log.")],
                  TaskState.INCOMPLETE, self.LOG)

    def test_pedido_com_destino_de_dados_nao_isenta(self):
        # «… e guarda-a em k.txt»: o pedido pede um ficheiro; outro ficheiro derivado
        # da leitura, escrito ao lado, continua a precisar de prova
        ler = {"thought": "l", "tool": "read_file", "args": {"path": "maquina.txt"}}
        self.caso("Podes ver qual é a versão do kernel e guardá-la em k.txt?",
                  [ler, run("uname -r > k.txt"), escreve("notas.txt", f"host a, kernel {R}\n"), fim(f"É a {R}.")],
                  TaskState.INCOMPLETE, {"maquina.txt": "host a\n"})

    def test_rota_data_com_produto_pedido_nao_isenta(self):
        # na rota DATA o pedido mantém a obrigação com «gera um relatório» /
        # «faz um resumo»: o ficheiro é o produto pedido, não auxiliar
        vendas = {"vendas.csv": "item,valor\na,100\nb,499\n"}
        ler = {"thought": "l", "tool": "read_file", "args": {"path": "vendas.csv"}}
        for pedido in ("qual é a soma da coluna valor em vendas.csv? gera um relatório",
                       "qual é a soma da coluna valor em vendas.csv e faz um resumo"):
            for f in self.wd.iterdir():
                f.unlink()
            (self.wd / "vendas.csv").write_text(vendas["vendas.csv"])
            t = self._t(pedido, [ler, escreve("relatorio.txt", "Soma: 599\n"), fim("A soma é 599.")],
                        {"forced_cap": "DATA"})
            self.assertEqual(TaskState.INCOMPLETE, t.status, (pedido, t.status, t.result))

    def test_alterar_a_fonte_nao_e_auxiliar(self):
        self.caso(P, [LER, escreve("app.log", APP_LOG + "2026-10-01 10:00:08 INFO fim\n"), fim(CERTA)],
                  TaskState.INCOMPLETE, self.LOG)

    def test_ficheiro_preexistente_alterado_nao_e_auxiliar(self):
        self.caso(P, [LER, escreve("notas.txt", "4 erros\n"), fim(CERTA)], TaskState.INCOMPLETE,
                  {**self.LOG, "notas.txt": "antigo\n"})

    def test_pedido_que_pede_um_ficheiro_nao_isenta(self):
        # o produto é um relatório (sem nome): o ficheiro escrito É o produto
        self.caso("analisa app.log e escreve um relatório com quantos erros há",
                  [LER, escreve("error_report.txt", REL_BENCH), fim(CERTA)], TaskState.INCOMPLETE, self.LOG)
        self.caso("resume app.log", [LER, escreve("resumo.txt", "Há erros.\n"), fim("Resumi em resumo.txt.")],
                  TaskState.INCOMPLETE, self.LOG)

    def test_pergunta_sem_obrigacao_de_dados_nao_isenta(self):
        self.caso("o que diz o app.log?", [LER, escreve("notas.txt", "tem erros\n"), fim("Tem erros de base de dados.")],
                  TaskState.INCOMPLETE, self.LOG)

    def test_auxiliar_numa_pergunta_de_estado_da_maquina(self):
        # kernel_qa: a obrigação provada; o ficheiro auxiliar não é verificado, fica a nota
        self.caso("qual é a versão do kernel desta máquina?",
                  [run("uname -r"), escreve("kernel_info.txt", f"kernel {R}\n"), fim(f"A versão do kernel é {R}.")],
                  TaskState.COMPLETED)


@pytest.mark.parametrize("pedido", (
    "quantos erros há no app.log e gera um relatório",      # só verbo de criação
    "quantos erros há no app.log e faz um resumo",          # só transformação
    "quantos erros há no app.log? põe o resultado em r.txt",  # só destino de dados
))
def test_pedido_com_produto_em_ficheiro_nunca_tem_auxiliares(tmp_path, pedido):
    # com os parsers actuais estas famílias já perdem a obrigação nestes pedidos;
    # a guarda mantém o contrato se um parser passar a extrair a pergunta de um pedido maior
    from types import SimpleNamespace

    from agent.validation import _auxiliary_candidates
    criado = [{"target": "x.txt", "created": True}]
    passos = [SimpleNamespace(ok=True, tool="write_file", args={"path": "x.txt", "content": "nota\n"})]
    (tmp_path / "x.txt").write_text("nota\n")

    def task(p):
        return SimpleNamespace(request=p, steps=passos, working_directory=str(tmp_path))
    assert _auxiliary_candidates(task("quantos erros há no app.log?"), tmp_path, criado) == ["x.txt"]
    assert _auxiliary_candidates(task(pedido), tmp_path, criado) == []


@pytest.mark.parametrize("modo", ("single", "team"))
def test_cli(monkeypatch, tmp_path, modo):
    acoes = [_acao(a) for a in [{"thought": "l", "tool": "read_file", "args": {"path": "app.log"}},
                                escreve("error_report.txt", REL_BENCH),
                                fim(CERTA + " Relatório guardado em error_report.txt.")]]
    t = _cli(monkeypatch, tmp_path, modo, P, acoes, {"app.log": APP_LOG})
    assert t.status == TaskState.COMPLETED, (t.status, t.result, json.dumps((t.validation or {}).get(
        "limitations"), ensure_ascii=False))

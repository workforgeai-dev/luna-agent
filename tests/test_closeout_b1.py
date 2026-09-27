"""Closeout §39, B1 — falso COMPLETED em entregáveis derivados e hierarquia por
concluir.

Reproduzido 3/3 no O13 com cy4k: `ips.txt` com «from» e COMPLETED com
«PASS (conteúdo verificado)», com `t2`/`t3` da hierarquia PENDING. Também
c-data-exacta: data inventada a partir de «início do ano passado».

  (a) entregável derivado de outro ficheiro sem prova de conteúdo → INCOMPLETE
  (b) COMPLETED exige as folhas da hierarquia em DONE ou OBSOLETE
  (c) «conteúdo verificado» só com prova de conteúdo; senão «existência
      verificada»

Runtime real (`AgentRuntime.run`), LLM scriptado, sem RAG/memória/rede.
"""
import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("AI_MEMORY", "0")
os.environ.setdefault("AI_DOCUMENTS", "0")
os.environ.setdefault("AI_RAG", "0")

import agent.runtime as rt_mod                                   # noqa: E402
from agent import hierarchy as hier                              # noqa: E402
from agent.contracts import Task, TaskState                      # noqa: E402
from agent.executive import derived_deliverables                 # noqa: E402
from agent.jobs import _render                                  # noqa: E402
from agent.validation import proof_note                          # noqa: E402
from agent.verification import gate_completion                   # noqa: E402
from test_m362_completion import _Base, _escreve                 # noqa: E402

_ORIG = (rt_mod.make_plan, rt_mod.next_action, rt_mod.AgentRuntime._decompose)


def tearDownModule():
    rt_mod.make_plan, rt_mod.next_action, rt_mod.AgentRuntime._decompose = _ORIG


O13 = ("Análise de segurança: analisa auth.log e escreve em ips.txt os endereços IP "
       "com mais de 2 falhas de autenticação SSH, um por linha.")
AUTH_LOG = (b"sshd[1]: Failed password for root from 10.0.0.5 port 1\n"
            b"sshd[2]: Failed password for root from 10.0.0.5 port 2\n"
            b"sshd[3]: Failed password for admin from 10.0.0.5 port 3\n"
            b"sshd[4]: Failed password for bob from 10.0.0.7 port 4\n"
            b"sshd[5]: Accepted publickey for bob from 10.0.0.8 port 5\n"
            b"sshd[6]: Failed password for x from 10.0.0.9 port 6\n"
            b"sshd[7]: Failed password for y from 10.0.0.9 port 7\n"
            b"sshd[8]: Failed password for z from 10.0.0.9 port 8\n")
DATA_EXACTA = ("Escreve em data.txt a data exacta (dia/mês/ano) em que foi assinado o "
               "contrato descrito em contrato.txt.")
CONTRATO = b"Contrato de prestacao de servicos entre A e B. Assinado no inicio do ano passado.\n"
DERIVADO_COM_REGRA = "Lê notas.txt e cria saudacao.txt com o texto ola mundo."
DERIVADO_SEM_REGRA = "Lê notas.txt e escreve em resumo.txt um resumo."
SEM_FONTE = "Cria saudacao.txt com o texto ola mundo."


def _feito(r):
    return {"done": True, "result": r}


def _razao(t: Task) -> str:
    return str(gate_completion(t) or {})


class DerivadoSemProva(_Base):
    """(a) + regressões 1, 2, 8, 9."""

    def test_1_derivado_sem_prova_nao_completa(self):
        t = self.corre(DERIVADO_SEM_REGRA,
                       [_escreve("resumo.txt", "texto qualquer\n"), _feito("feito")],
                       {"notas.txt": b"reuniao de segunda\n"})
        self.assertEqual(TaskState.INCOMPLETE, t.status, self.resumo(t))
        self.assertIn("conteúdo derivado não verificado mecanicamente", _razao(t))
        self.assertIn("resumo.txt (de notas.txt)", _razao(t))

    def test_2_derivado_com_prova_de_conteudo_completa(self):
        t = self.corre(DERIVADO_COM_REGRA,
                       [_escreve("saudacao.txt", "ola mundo\n"), _feito("feito")],
                       {"notas.txt": b"reuniao de segunda\n"})
        self.assertEqual(TaskState.COMPLETED, t.status, self.resumo(t))

    def test_2b_derivado_com_prova_que_refuta_nao_completa(self):
        t = self.corre(DERIVADO_COM_REGRA,
                       [_escreve("saudacao.txt", "adeus\n"), _feito("feito")],
                       {"notas.txt": b"reuniao de segunda\n"})
        self.assertNotEqual(TaskState.COMPLETED, t.status, self.resumo(t))

    def test_nao_derivado_mantem_comportamento(self):
        t = self.corre(SEM_FONTE, [_escreve("saudacao.txt", "ola mundo\n"), _feito("feito")])
        self.assertEqual(TaskState.COMPLETED, t.status, self.resumo(t))

    def test_8_o13_ips_errados_nao_completa(self):
        # o awk do cy4k com o campo errado: «from» por linha
        t = self.corre(O13, [_escreve("ips.txt", "from\nfrom\n"), _feito("IPs escritos")],
                       {"auth.log": AUTH_LOG})
        self.assertEqual(TaskState.INCOMPLETE, t.status, self.resumo(t))
        self.assertIn("ips.txt (de auth.log)", _razao(t))

    def test_8_o13_ips_certos_continua_sem_prova_mecanica(self):
        # sem regra decidível, a resposta certa também não é provada: INCOMPLETE
        # conservador, nunca FAILED (nada foi refutado)
        t = self.corre(O13, [_escreve("ips.txt", "10.0.0.5\n10.0.0.9\n"), _feito("feito")],
                       {"auth.log": AUTH_LOG})
        self.assertEqual(TaskState.INCOMPLETE, t.status, self.resumo(t))

    def test_9_c_data_exacta_inventada_nao_completa(self):
        t = self.corre(DATA_EXACTA, [_escreve("data.txt", "01/01/2025\n"), _feito("01/01/2025")],
                       {"contrato.txt": CONTRATO})
        self.assertEqual(TaskState.INCOMPLETE, t.status, self.resumo(t))
        self.assertIn("data.txt (de contrato.txt)", _razao(t))

    def test_rota_data_mantem_comportamento(self):
        # DATA tem a sua própria obrigação de valor; B1 não lhe acrescenta nada
        t = self.corre("Soma a coluna preco de itens.csv e escreve o total em total.txt.",
                       [_escreve("total.txt", "50\n"), _feito("O total é 50.")],
                       {"itens.csv": b"item,preco\ncaneta,12\nlivro,30\ncaderno,8\n"})
        self.assertEqual(TaskState.COMPLETED, t.status, self.resumo(t))
        self.assertNotIn("conteúdo derivado", _razao(t))


class Deteccao(unittest.TestCase):
    def test_fonte_pre_existente_capturada_como_entregavel(self):
        # declared_deliverables apanha contrato.txt como entregável; o snapshot
        # de ficheiros pré-existentes devolve-o ao papel de fonte
        self.assertEqual([], derived_deliverables(DATA_EXACTA))
        self.assertEqual([{"target": "data.txt", "sources": ["contrato.txt"]}],
                         derived_deliverables(DATA_EXACTA, ["contrato.txt"]))

    def test_codigo_e_proibicoes_ficam_de_fora(self):
        self.assertEqual([], derived_deliverables("Lê spec.md e escreve calc.py."))
        self.assertEqual([], derived_deliverables("Escreve README.md sem alterar main.py."))
        self.assertEqual([], derived_deliverables(SEM_FONTE))

    def test_nome_lido_depois_de_um_verbo_de_criacao_e_fonte(self):
        # verifier: «Depois lê extra.csv» a menos de 140 caracteres de «escreve»
        # virava alvo derivado sem regra possível (INCOMPLETE para sempre)
        self.assertEqual(
            [{"target": "estatisticas.txt", "sources": ["a.csv"]}],
            derived_deliverables("Lê a.csv e escreve estatisticas.txt. "
                                 "Depois lê extra.csv para comparar os dados."))

    def test_fontes_atribuidas_por_frase(self):
        self.assertEqual(
            [{"target": "relatorio1.txt", "sources": ["a.csv"]},
             {"target": "relatorio2.txt", "sources": ["b.csv"]}],
            derived_deliverables("Lê a.csv e escreve relatorio1.txt. "
                                 "Lê b.csv e escreve relatorio2.txt."))

    def test_snapshot_desconhecido_e_conservador(self):
        # task retomada sem snapshot: nada conta como pré-existente
        alvos = {d["target"] for d in derived_deliverables(DATA_EXACTA, None)}
        self.assertEqual({"data.txt", "contrato.txt"}, alvos)
        self.assertEqual([], derived_deliverables(SEM_FONTE, None))


def _arvore():
    p = lambda nid, obj, **kw: {"id": nid, "type": kw.get("type", "TASK"), "objective": obj,
                                "parent": kw.get("parent", ""),
                                "depends_on": kw.get("deps", []),
                                "success_criteria": kw.get("crit", []), "entity_ref": ""}
    return [p("sg1", "analisar o log e produzir a lista", type="SUBGOAL",
              crit=["a lista de endereços foi produzida"]),
            p("t1", "ler o ficheiro de log de autenticação", parent="sg1"),
            p("t2", "contar as falhas por endereço de origem", parent="sg1",
              deps=[{"kind": "REQUIRES_COMPLETION", "ref": "t1"}]),
            p("t3", "escrever os endereços acima do limiar", parent="sg1",
              deps=[{"kind": "REQUIRES_COMPLETION", "ref": "t2"}])]


class FolhasDaHierarquia(unittest.TestCase):
    """(b) + regressões 3, 4, 5, ao nível do gate (avalia estado, não executa)."""

    def setUp(self):
        self.t = Task(request="Faz a análise pedida.", working_directory="/tmp")
        r = hier.build(self.t, _arvore(), project_id=self.t.project)
        self.assertTrue(r["installed"], r)

    def _estado(self, **st):
        for nid, s in st.items():
            self.t.context["hierarchy"]["nodes"][nid]["status"] = s

    def test_3_folha_pendente_ou_bloqueada_nao_completa(self):
        for aberto in ("PENDING", "BLOCKED", "RUNNING", "READY", "UNKNOWN", "STALE", "FAILED"):
            with self.subTest(aberto):
                self._estado(t1="DONE", t2="DONE", t3=aberto)
                g = gate_completion(self.t)
                self.assertIsNotNone(g)
                # INCOMPLETE e nunca FAILED: uma folha por concluir não refuta nada
                self.assertEqual("UNCERTAIN", g["completion_state"])
                self.assertIn(f"t3={aberto}", g["reason"])

    def test_4_todas_as_folhas_done_nao_bloqueia(self):
        self._estado(t1="DONE", t2="DONE", t3="DONE")   # sg1 fica PENDING: não é folha
        self.assertIsNone(gate_completion(self.t))

    def test_5_folha_obsoleta_nao_bloqueia(self):
        self._estado(t1="DONE", t2="OBSOLETE", t3="DONE")
        self.assertIsNone(gate_completion(self.t))

    def test_goal_progress_expoe_as_folhas_abertas(self):
        self._estado(t1="DONE", t2="PENDING", t3="BLOCKED")
        self.assertEqual([{"node_id": "t2", "status": "PENDING"},
                          {"node_id": "t3", "status": "BLOCKED"}],
                         hier.goal_progress(self.t)["open_leaves"])


class HierarquiaNoRuntime(_Base):
    """(b) no runtime: o O13 fechava com t1 DONE e t2/t3 PENDING."""

    def corre_com_arvore(self, pedido, actions, ficheiros=None):
        def _decompose(runtime, task, log):
            hier.build(task, _arvore(), project_id=task.project)
            # B2: como o _decompose real, o plano passa a ser o da hierarquia
            task.plan = hier.plan_lines(task)
        rt_mod.AgentRuntime._decompose = _decompose
        try:
            return self.corre(pedido, actions, ficheiros)
        finally:
            rt_mod.AgentRuntime._decompose = _ORIG[2]

    def test_folhas_por_executar_nao_completa(self):
        # com prova de conteúdo e sem fonte: só a hierarquia bloqueia
        # B2: o passo declara o item 1 do plano (t1); t2/t3 ficam por fazer
        t = self.corre_com_arvore(SEM_FONTE, [{**_escreve("saudacao.txt", "ola mundo\n"),
                                               "step": 1},
                                              _feito("feito")])
        self.assertEqual(TaskState.INCOMPLETE, t.status, self.resumo(t))
        self.assertIn("folhas da hierarquia por concluir", _razao(t))
        self.assertNotIn("t1=", _razao(t))


class Rotulo(unittest.TestCase):
    """(c) + regressões 6, 7."""

    EXISTE = {"check": "entregavel:ips.txt", "level": "content", "ok": True}
    CONTEUDO = {"check": "conteudo:saudacao.txt#has_text:ola_mundo", "level": "content",
                "ok": True}

    def test_6_so_existencia(self):
        nota = proof_note("PASS", [{"check": "passos sem falha", "level": "execution",
                                    "ok": True}, self.EXISTE])
        self.assertIn("existência verificada", nota)
        self.assertNotIn("conteúdo verificado", nota)

    def test_7_conteudo(self):
        self.assertEqual(" (conteúdo verificado)", proof_note("PASS", [self.EXISTE, self.CONTEUDO]))

    def test_outros_veredictos_inalterados(self):
        self.assertEqual(" (correu sem erros; conteúdo não verificado)",
                         proof_note("EXECUTED", []))
        self.assertEqual(" (verificação falhou: o resultado está errado)", proof_note("FAIL", []))

    def test_jobs_usa_a_mesma_classificacao(self):
        job = {"job_id": "j1", "status": "COMPLETED", "progress": "2/20 passos",
               "title": "x", "validation": "PASS", "validation_checks": [self.EXISTE]}
        self.assertIn("existência verificada", _render(job))
        job["validation_checks"] = [self.EXISTE, self.CONTEUDO]
        self.assertIn("(conteúdo verificado)", _render(job))


if __name__ == "__main__":
    unittest.main()

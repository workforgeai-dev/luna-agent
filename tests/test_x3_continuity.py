"""X3 — Continuidade Semântica de Tarefas.

A continuidade é apenas uma forma ALTERNATIVA de LOCALIZAR uma Task: traduz
"continua o trabalho de ontem" num TASK_ID real e entrega ao mesmo mecanismo de
resume (tm.resume) de --resume. Perante várias candidatas nunca escolhe em
silêncio; faz UMA pergunta concreta (só TTY). Sem candidata, o pedido segue o
fluxo normal. Não concede autoridade: quem retoma mantém-se sob policy.

A detecção e a resolução são puras e determinísticas (agent/continuity), sem
LLM nem rede. Os testes provam COMPORTAMENTO (que Task é resolvida, se pergunta,
se não escolhe em silêncio), não apenas parsing de strings.
"""
from __future__ import annotations

import argparse
import builtins
import datetime as dt
import sys
import unittest
from unittest import mock

from agent import cli, continuity
from agent.contracts import Task, TaskState


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
def _task(request="trabalho", *, project="proj", title="", id="",
          status=TaskState.PAUSED, created_at=1000.0, updated_at=None):
    t = Task(request=request, working_directory="/tmp", project=project,
             title=title, status=status)
    if id:
        t.id = id
    t.created_at = created_at
    t.updated_at = updated_at
    return t


class FakeTM:
    """TaskManager mínimo: list() devolve as Tasks, resume() é o mecanismo real
    que o CLI invoca — registamos como foi chamado para provar a entrega."""
    def __init__(self, tasks):
        self._tasks = tasks
        self.resumed = []

    def list(self, **kw):
        return list(self._tasks)

    def resume(self, task_id, confirm, progress=None):
        self.resumed.append((task_id, confirm, progress))
        t = next((x for x in self._tasks if x.id == task_id), None)
        if t is not None:
            t.status = TaskState.COMPLETED
        return t


def _args(cwd=None, project=None, verbose=False, yes=False):
    return argparse.Namespace(cwd=cwd, project=project, verbose=verbose,
                              yes=yes, resume=None, cap=None)


def _yesterday_noon(now):
    d = dt.datetime.fromtimestamp(now).date() - dt.timedelta(days=1)
    return dt.datetime(d.year, d.month, d.day, 12, 0).timestamp()


def _today_noon(now):
    d = dt.datetime.fromtimestamp(now).date()
    return dt.datetime(d.year, d.month, d.day, 12, 0).timestamp()


def _resume(request, tm, *, tty=True, answer="", args=None, project="cwd-proj"):
    """Corre a orquestração do CLI com I/O controlado. Devolve (rc, tm)."""
    a = args or _args()
    with mock.patch.object(sys.stdin, "isatty", return_value=tty), \
         mock.patch.object(sys.stdout, "isatty", return_value=tty), \
         mock.patch.object(builtins, "input", return_value=answer), \
         mock.patch("agent.context.default_project_id", return_value=project), \
         mock.patch("agent.cli._render_final"):
        rc = cli._maybe_resume_by_reference(request, tm, object(), None, a, None)
    return rc


# --------------------------------------------------------------------------- #
# detecção (determinística, sem LLM)
# --------------------------------------------------------------------------- #
class Detection(unittest.TestCase):
    def test_1_pedido_normal_nao_e_continuidade(self):
        for req in ("escreve uma função python que soma dois números",
                    "prepara isto para entregar ao cliente",
                    "o que é uma firewall?",
                    "continua a escrever o poema sobre o mar"):
            self.assertIsNone(continuity.continuity_reference(req), req)

    def test_continua_o_trabalho_de_ontem(self):
        ref = continuity.continuity_reference("continua o trabalho de ontem")
        self.assertIsNotNone(ref)
        self.assertEqual(ref.temporal, "ontem")
        self.assertEqual(ref.hints, ())

    def test_retoma_projeto_extrai_pista(self):
        ref = continuity.continuity_reference("retoma aquele trabalho do projeto LUNA")
        self.assertIsNotNone(ref)
        self.assertIn("luna", ref.hints)
        self.assertNotIn("projeto", ref.hints)      # stopword não vira pista
        self.assertNotIn("trabalho", ref.hints)

    def test_retoma_o_que_estavamos_a_fazer(self):
        ref = continuity.continuity_reference("retoma o que estávamos a fazer")
        self.assertIsNotNone(ref)
        self.assertEqual(ref.temporal, "")

    def test_verbo_sozinho_sem_referencia_nao_dispara(self):
        # "continua" sem referência a trabalho anterior -> tarefa nova
        self.assertIsNone(continuity.continuity_reference("continua"))
        self.assertIsNone(continuity.continuity_reference("continua a correr o servidor"))


# --------------------------------------------------------------------------- #
# resolução de candidatas (pura)
# --------------------------------------------------------------------------- #
class Candidates(unittest.TestCase):
    def setUp(self):
        self.now = dt.datetime(2026, 9, 30, 15, 0).timestamp()

    def test_so_nao_terminais_sao_candidatas(self):
        tasks = [
            _task(id="a", status=TaskState.PAUSED),
            _task(id="b", status=TaskState.COMPLETED),
            _task(id="c", status=TaskState.FAILED),
            _task(id="d", status=TaskState.CANCELLED),
            _task(id="e", status=TaskState.INCOMPLETE),
            _task(id="f", status=TaskState.WAITING_CONFIRMATION),
        ]
        ids = {t.id for t in continuity.resume_candidates(tasks, continuity.Reference())}
        self.assertEqual(ids, {"a", "f"})

    def test_9_temporal_ontem_usa_updated_at_e_janela_correcta(self):
        y = _yesterday_noon(self.now)
        tasks = [
            _task(id="ontem", updated_at=y, created_at=y - 3 * 86400),
            _task(id="hoje", updated_at=_today_noon(self.now)),
            _task(id="anteontem", updated_at=y - 86400),
            # criada anteontem mas SEM actividade recente: created_at manda só
            # quando updated_at é None -> não entra em "ontem"
            _task(id="so_criada", created_at=y - 2 * 86400, updated_at=None),
        ]
        ref = continuity.Reference(temporal="ontem")
        ids = [t.id for t in continuity.resume_candidates(tasks, ref, now=self.now)]
        self.assertEqual(ids, ["ontem"])

    def test_created_at_quando_nunca_houve_updated(self):
        y = _yesterday_noon(self.now)
        t = _task(id="x", created_at=y, updated_at=None)
        ref = continuity.Reference(temporal="ontem")
        ids = [c.id for c in continuity.resume_candidates([t], ref, now=self.now)]
        self.assertEqual(ids, ["x"])

    def test_pista_filtra_por_project_title_request(self):
        tasks = [
            _task(id="p", project="luna", request="mexer no core"),
            _task(id="t", project="outro", title="relatório LUNA"),
            _task(id="r", project="x", request="corrigir bug do luna"),
            _task(id="z", project="cne", request="scan"),
        ]
        ref = continuity.Reference(hints=("luna",))
        ids = {t.id for t in continuity.resume_candidates(tasks, ref)}
        self.assertEqual(ids, {"p", "t", "r"})

    def test_ordenacao_determinstica_por_ultima_actividade(self):
        tasks = [
            _task(id="velha", updated_at=100.0),
            _task(id="nova", updated_at=300.0),
            _task(id="media", updated_at=200.0),
        ]
        ids = [t.id for t in continuity.resume_candidates(tasks, continuity.Reference())]
        self.assertEqual(ids, ["nova", "media", "velha"])


# --------------------------------------------------------------------------- #
# escolha a partir da resposta do utilizador
# --------------------------------------------------------------------------- #
class SelectAnswer(unittest.TestCase):
    def setUp(self):
        self.cands = [
            _task(id="aaa111", project="luna", title="core"),
            _task(id="bbb222", project="cne", title="scan"),
        ]

    def test_por_numero(self):
        self.assertIs(continuity.select_answer("2", self.cands), self.cands[1])

    def test_por_nome_de_projeto(self):
        self.assertIs(continuity.select_answer("luna", self.cands), self.cands[0])

    def test_numero_fora_de_gama_nao_escolhe(self):
        self.assertIsNone(continuity.select_answer("9", self.cands))

    def test_vazio_nao_escolhe(self):
        self.assertIsNone(continuity.select_answer("", self.cands))

    def test_nome_ambiguo_nao_escolhe(self):
        cands = [_task(id="a", project="luna-core"), _task(id="b", project="luna-ui")]
        self.assertIsNone(continuity.select_answer("luna", cands))


# --------------------------------------------------------------------------- #
# orquestração no CLI: os 3 casos, entrega ao resume e não-autoridade
# --------------------------------------------------------------------------- #
class Orchestration(unittest.TestCase):
    def test_6_sem_candidata_nao_inventa_task_e_segue_fluxo(self):
        # CASO 3: pedido de continuidade mas zero candidatas -> None (fluxo normal)
        tm = FakeTM([_task(id="done", status=TaskState.COMPLETED)])
        rc = _resume("continua o trabalho de ontem", tm)
        self.assertIsNone(rc)
        self.assertEqual(tm.resumed, [])            # não retomou nada

    def test_2_uma_candidata_resolve_sem_pedir_task_id(self):
        # CASO 1: exactamente uma -> retoma, sem pergunta, sem TASK_ID
        now = dt.datetime.now().timestamp()
        tm = FakeTM([_task(id="only1", updated_at=_yesterday_noon(now))])
        with mock.patch.object(builtins, "input",
                               side_effect=AssertionError("CASO 1 não pergunta")):
            rc = _resume("continua o trabalho de ontem", tm)
        self.assertEqual(rc, 0)
        self.assertEqual([r[0] for r in tm.resumed], ["only1"])

    def test_3_4_varias_candidatas_uma_pergunta_sem_escolha_silenciosa(self):
        # CASO 2: duas candidatas em projetos diferentes, nenhuma == cwd.
        tm = FakeTM([
            _task(id="luna1", project="luna", updated_at=300.0),
            _task(id="cne1", project="cne", updated_at=200.0),
        ])
        prompts = []
        orig_input = builtins.input
        with mock.patch.object(sys.stdin, "isatty", return_value=True), \
             mock.patch.object(sys.stdout, "isatty", return_value=True), \
             mock.patch("agent.context.default_project_id", return_value="fora"), \
             mock.patch("agent.cli._render_final"), \
             mock.patch.object(builtins, "input",
                               side_effect=lambda p="": prompts.append(p) or "1"):
            rc = cli._maybe_resume_by_reference(
                "retoma o trabalho recente", tm, object(), None, _args(), None)
        self.assertEqual(len(prompts), 1)           # EXACTAMENTE uma pergunta
        self.assertEqual(rc, 0)
        self.assertEqual([r[0] for r in tm.resumed], ["luna1"])  # a nº1 (mais recente)

    def test_5_resposta_seleciona_candidata_real(self):
        tm = FakeTM([
            _task(id="luna1", project="luna", updated_at=300.0),
            _task(id="cne1", project="cne", updated_at=200.0),
        ])
        rc = _resume("retoma o trabalho recente", tm, answer="cne", project="fora")
        self.assertEqual([r[0] for r in tm.resumed], ["cne1"])
        self.assertEqual(rc, 0)

    def test_3_resposta_ambigua_nao_escolhe_em_silencio(self):
        tm = FakeTM([
            _task(id="a", project="luna", updated_at=300.0),
            _task(id="b", project="cne", updated_at=200.0),
        ])
        rc = _resume("retoma o trabalho recente", tm, answer="xpto", project="fora")
        self.assertIsNone(rc)                        # resposta não resolve -> fluxo normal
        self.assertEqual(tm.resumed, [])

    def test_sem_tty_nunca_escolhe_em_silencio(self):
        tm = FakeTM([
            _task(id="a", project="luna", updated_at=300.0),
            _task(id="b", project="cne", updated_at=200.0),
        ])
        rc = _resume("retoma o trabalho recente", tm, tty=False, project="fora")
        self.assertIsNone(rc)
        self.assertEqual(tm.resumed, [])

    def test_8_duas_no_mesmo_projeto_do_cwd_nao_auto_escolhe(self):
        # cwd == "luna" e AMBAS as candidatas são de "luna": mesmo projeto não
        # resolve a ambiguidade -> pergunta, não escolhe a mais recente
        tm = FakeTM([
            _task(id="l1", project="luna", updated_at=300.0),
            _task(id="l2", project="luna", updated_at=200.0),
        ])
        prompts = []
        with mock.patch.object(sys.stdin, "isatty", return_value=True), \
             mock.patch.object(sys.stdout, "isatty", return_value=True), \
             mock.patch("agent.context.default_project_id", return_value="luna"), \
             mock.patch("agent.cli._render_final"), \
             mock.patch.object(builtins, "input",
                               side_effect=lambda p="": prompts.append(p) or "2"):
            rc = cli._maybe_resume_by_reference(
                "retoma o trabalho recente", tm, object(), None, _args(), None)
        self.assertEqual(len(prompts), 1)           # perguntou (não auto-escolheu)
        self.assertEqual([r[0] for r in tm.resumed], ["l2"])

    def test_cwd_desambigua_para_uma(self):
        # CASO 1 via cwd: duas candidatas, só uma no projeto do cwd -> resolve-a
        tm = FakeTM([
            _task(id="aqui", project="luna", updated_at=300.0),
            _task(id="fora", project="cne", updated_at=400.0),
        ])
        with mock.patch.object(builtins, "input",
                               side_effect=AssertionError("cwd desambigua, não pergunta")):
            rc = _resume("retoma o trabalho recente", tm, project="luna")
        self.assertEqual([r[0] for r in tm.resumed], ["aqui"])
        self.assertEqual(rc, 0)


# --------------------------------------------------------------------------- #
# não-autoridade e não-interferência com X1/X2/hack/osint/ai/--resume
# --------------------------------------------------------------------------- #
class AuthorityAndBoundaries(unittest.TestCase):
    def test_11_12_entrega_o_confirm_recebido_ao_resume_sem_inventar(self):
        # não constrói confirm próprio (nada de --yes implícito): entrega EXACTAMENTE
        # o confirm/progress que o CLI já resolveu de args.yes
        tm = FakeTM([_task(id="only1", updated_at=300.0)])
        sentinel_confirm, sentinel_progress = object(), object()
        with mock.patch.object(sys.stdin, "isatty", return_value=True), \
             mock.patch.object(sys.stdout, "isatty", return_value=True), \
             mock.patch("agent.context.default_project_id", return_value="p"), \
             mock.patch("agent.cli._render_final"):
            cli._maybe_resume_by_reference(
                "continua o trabalho recente", tm, sentinel_confirm,
                sentinel_progress, _args(), None)
        self.assertEqual(len(tm.resumed), 1)
        _, confirm, progress = tm.resumed[0]
        self.assertIs(confirm, sentinel_confirm)
        self.assertIs(progress, sentinel_progress)

    def test_13_resolucao_nao_toca_policyengine(self):
        tm = FakeTM([_task(id="only1", updated_at=300.0)])
        with mock.patch("agent.policy.PolicyEngine") as m_policy:
            _resume("continua o trabalho recente", tm)
        self.assertFalse(m_policy.called)

    def test_detecao_nao_invoca_llm(self):
        with mock.patch("agent.llm.LLM") as m_llm:
            continuity.continuity_reference("retoma aquele trabalho do projeto LUNA")
            continuity.resume_candidates([_task(id="a")], continuity.Reference())
        self.assertFalse(m_llm.called)

    def test_14_15_16_pedidos_nao_continuidade_nao_sao_intercetados(self):
        # X1 (ambíguo), X2 (codificação), ai one-shot (pergunta): nenhum é
        # continuidade -> _maybe_resume_by_reference devolve None e o fluxo
        # normal (X1 -> routing -> X2 -> execução / chat) continua intacto
        tm = FakeTM([_task(id="x", updated_at=300.0)])
        for req in ("prepara isto para entregar ao cliente",
                    "escreve uma função python que soma dois números",
                    "o que é uma firewall?"):
            rc = _resume(req, tm)
            self.assertIsNone(rc, req)
            self.assertEqual(tm.resumed, [])

    def test_10_17_18_guardas_do_call_site_resume_cap(self):
        # --resume explícito e hack/osint (--cap) NUNCA entram em X3: o call site
        # está protegido por `not args.resume and args.cap is None`
        import inspect
        src = inspect.getsource(cli.main)
        self.assertIn("if not args.resume and args.cap is None:", src)
        self.assertIn("_maybe_resume_by_reference", src)


if __name__ == "__main__":
    unittest.main()

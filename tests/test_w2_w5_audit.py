"""W2-W5 da auditoria M36.1.

W2  `Task.from_dict` e a normalização de requisitos não mutam o input.
W3  `covered` deixa de ser autoridade: não é escrito, é descartado à leitura.
W4  esquema FECHADO de requisito declarado: fora dele é UNPROVABLE com razão.
W5  worker perdido é desfecho desconhecido, não evidência negativa.
"""
import copy
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from agent.config import AgentConfig
from agent.contracts import Step, StepStatus, Task, TaskState
from agent.executive import (establish_goal, normalize_requirement,
                             refresh_requirement_coverage, requirement_covered,
                             requirement_criterion,
                             requirement_schema_error, sync_completion_from_task)
from agent.jobs import JobManager, _proc_start_identity
from agent.outcome_learning import classify_outcome_trust
from agent.routing import Route
from agent.verification import completion_gaps, gate_completion, uncovered_requirements

PEDIDO = "analisa o projeto e escreve RELATORIO.md com o resumo"
CRIT = "entregável RELATORIO.md existe"


def _task(request: str = PEDIDO) -> Task:
    t = Task(request=request, working_directory="/tmp")
    establish_goal(t, Route(intent="CODING", capabilities=["CODING"],
                            matched=["projeto"], forced=False))
    return t


def _reqs(t: Task) -> list:
    return t.context["executive"]["declared_requirements"]


def _unprovable(t: Task) -> list:
    return [g for g in completion_gaps(t) if g["gap_class"] == "UNPROVABLE"]


class TestW2FromDictSemEfeitosNoInput(unittest.TestCase):
    def test_from_dict_nao_muta_o_dict_nem_o_contexto_do_chamador(self):
        gravado = _task().to_dict()
        req = gravado["context"]["executive"]["declared_requirements"][0]
        req["covered"] = True                    # legado a descartar
        req["criterion"] = "entregável inventado existe"
        antes = copy.deepcopy(gravado)
        ctx_id = id(gravado["context"])
        revivida = Task.from_dict(gravado)
        self.assertEqual(antes, gravado, "o dict do chamador ficou intacto")
        self.assertEqual(ctx_id, id(gravado["context"]))
        self.assertIsNot(revivida.context, gravado["context"])
        self.assertIsNot(_reqs(revivida)[0], req)
        self.assertNotIn("covered", _reqs(revivida)[0])
        self.assertEqual(CRIT, _reqs(revivida)[0]["criterion"])

    def test_mutar_a_task_revivida_nao_toca_no_input(self):
        gravado = _task().to_dict()
        antes = copy.deepcopy(gravado)
        revivida = Task.from_dict(gravado)
        revivida.context["executive"]["goal"] = "outro"
        _reqs(revivida).append({"kind": "deliverable", "target": "X.md", "text": "t"})
        self.assertEqual(antes, gravado)

    def test_normalizacao_nao_muta_os_dicts_de_requisito(self):
        ctx = {"executive": {"declared_requirements": [
            {"kind": "deliverable", "target": "RELATORIO.md",
             "text": "RELATORIO.md é criado", "covered": False},
            {"kind": "deliverable", "target": "A.md", "text": "t", "gap_class": "X"}]}}
        originais = list(ctx["executive"]["declared_requirements"])
        copias = copy.deepcopy(originais)
        refresh_requirement_coverage(ctx)
        self.assertEqual(copias, originais, "dicts originais intactos")
        self.assertIsNot(ctx["executive"]["declared_requirements"][0], originais[0])


class TestW3CoveredNaoEAutoridade(unittest.TestCase):
    def test_establish_goal_nao_escreve_covered(self):
        for r in _reqs(_task()):
            self.assertNotIn("covered", r)

    def test_covered_legado_true_sem_via_de_prova_fica_unprovable(self):
        """Migração: um checkpoint antigo com `covered: True` num requisito de
        conteúdo sem regra decidível não compra cobertura."""
        t = _task("escreve RELATORIO.md com uma linha por problema encontrado "
                  "no formato `f: p -> c`")
        gravado = t.to_dict()
        for r in gravado["context"]["executive"]["declared_requirements"]:
            r["covered"] = True
            r["criterion"] = CRIT
        revivida = Task.from_dict(gravado)
        conteudo = [r for r in _reqs(revivida) if r["kind"] == "content"]
        self.assertEqual(1, len(conteudo))
        self.assertNotIn("covered", conteudo[0])
        self.assertEqual("", conteudo[0]["criterion"])
        self.assertFalse(requirement_covered(conteudo[0]))
        self.assertEqual(1, len(_unprovable(revivida)))

    def test_covered_legado_false_com_via_de_prova_fica_coberto(self):
        gravado = _task().to_dict()
        gravado["context"]["executive"]["declared_requirements"][0]["covered"] = False
        revivida = Task.from_dict(gravado)
        self.assertEqual([], uncovered_requirements(revivida))

    def test_roundtrip_nao_reintroduz_covered(self):
        gravado = _task().to_dict()
        gravado["context"]["executive"]["declared_requirements"][0]["covered"] = True
        de_novo = Task.from_dict(Task.from_dict(gravado).to_dict()).to_dict()
        self.assertNotIn("covered",
                         de_novo["context"]["executive"]["declared_requirements"][0])

    def test_covered_escrito_em_memoria_e_ignorado(self):
        t = _task("escreve RELATORIO.md com uma linha por problema")
        for r in _reqs(t):
            r["covered"] = True
        self.assertEqual(1, len(_unprovable(t)))


VALIDO = {"kind": "deliverable", "target": "RELATORIO.md", "text": "RELATORIO.md é criado"}


class TestW4EsquemaFechado(unittest.TestCase):
    VALIDO = VALIDO

    def test_requisito_valido_e_forma_legada_sao_aceites(self):
        self.assertEqual("", requirement_schema_error(self.VALIDO))
        legado = dict(self.VALIDO, criterion=CRIT, covered=True)
        self.assertEqual("", requirement_schema_error(legado))
        self.assertEqual(dict(self.VALIDO, criterion=CRIT), normalize_requirement(legado))

    def test_malformados_sao_invalidos(self):
        casos = [
            "texto solto", None, 3, [],
            {"target": "RELATORIO.md", "text": "t"},                       # sem kind
            dict(VALIDO, kind="deliverables"),                             # kind desconhecido
            dict(VALIDO, kind=None),
            {"kind": "deliverable", "text": "t"},                          # sem target
            dict(VALIDO, target=""),
            dict(VALIDO, target=["RELATORIO.md"]),
            dict(VALIDO, target="../../etc/passwd.txt"),
            dict(VALIDO, target="/etc/cron.d/x.sh"),
            dict(VALIDO, target="RELATORIO"),                              # sem extensão
            dict(VALIDO, text=None),
            {"kind": "content", "target": "RELATORIO.md", "text": "  "},
            dict(VALIDO, gap_class="UNPROVEN"),                           # campo estranho
            dict(VALIDO, verified=True),
        ]
        for caso in casos:
            with self.subTest(caso=caso):
                self.assertNotEqual("", requirement_schema_error(caso))
                if isinstance(caso, dict):
                    self.assertEqual("", requirement_criterion(caso))

    def test_invalido_fica_unprovable_com_razao_nunca_confiado(self):
        t = _task()
        _reqs(t).append(dict(self.VALIDO, target="OUTRO.md", gap_class="UNPROVEN"))
        gaps = _unprovable(t)
        self.assertEqual(1, len(gaps))
        self.assertIn("requisito inválido", gaps[0]["reason"])
        self.assertIn("gap_class", gaps[0]["reason"])
        g = gate_completion(t)
        self.assertIsNotNone(g)

    def test_entrada_nao_dict_nao_desaparece(self):
        t = _task()
        _reqs(t).append("escreve OUTRO.md")
        gaps = _unprovable(t)
        self.assertEqual(1, len(gaps))
        self.assertIn("não é um objecto", gaps[0]["reason"])

    def test_lista_substituida_por_escalar_e_uma_entrada_invalida(self):
        t = _task()
        t.context["executive"]["declared_requirements"] = "RELATORIO.md"
        gaps = _unprovable(t)
        self.assertEqual(1, len(gaps), "uma entrada, não uma por carácter")

    def test_invalido_sobrevive_a_rehidratacao_sem_ser_normalizado_para_valido(self):
        t = _task()
        _reqs(t).append({"kind": "deliverable", "target": "OUTRO.md", "text": "t",
                         "covered": True, "extra": 1})
        revivida = Task.from_dict(t.to_dict())
        invalido = _reqs(revivida)[-1]
        self.assertEqual({"kind": "deliverable", "target": "OUTRO.md", "text": "t",
                          "extra": 1}, invalido)
        self.assertEqual(1, len(_unprovable(revivida)))

    def test_task_antiga_valida_preservada(self):
        gravado = _task().to_dict()
        revivida = Task.from_dict(gravado)
        self.assertEqual([], _unprovable(revivida))
        self.assertEqual([CRIT], [r["criterion"] for r in _reqs(revivida)])


def _spawn_dead():
    pid = os.fork()
    if pid == 0:
        os._exit(0)
    identity = _proc_start_identity(pid)
    os.waitpid(pid, 0)
    return pid, identity


class TestW5WorkerLostNaoEEvidenciaNegativa(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.cfg = AgentConfig(state_root=Path(self.td.name) / "state")
        self.cfg.rag_enabled = False
        self.jm = JobManager(self.cfg)
        self.ws = Path(self.td.name) / "workspace"
        self.ws.mkdir()

    def tearDown(self):
        self.td.cleanup()

    def _lost(self):
        with mock.patch.object(type(self.jm), "_spawn_worker", lambda s, tid, env=None: None):
            t = self.jm.submit(PEDIDO, working_directory=self.ws)
        establish_goal(t, Route(intent="CODING", capabilities=["CODING"],
                                matched=["projeto"], forced=False))
        t.status = TaskState.RUNNING
        t.steps = [Step(n=1, description="escreve", tool="write_file",
                        status=StepStatus.RUNNING)]
        self.jm.tm.store.save(t)
        pid, identity = _spawn_dead()
        (self.cfg.tasks_dir / f"{t.id}.worker").write_text(f"{pid}:{identity or ''}")
        self.jm.show(t.id)
        return self.jm.tm.get(t.id)

    def test_estado_publico_compativel_desfecho_desconhecido(self):
        t = self._lost()
        self.assertEqual(TaskState.FAILED, t.status)
        self.assertTrue(t.worker_lost())
        self.assertEqual({"state": "UNKNOWN", "cause": "worker_lost"},
                         {k: t.context["execution_outcome"][k] for k in ("state", "cause")})

    def test_completion_state_nao_e_failed(self):
        t = self._lost()
        self.assertEqual("UNCERTAIN", t.context["executive"]["completion_state"])
        sync_completion_from_task(t)
        self.assertEqual("UNCERTAIN", t.context["executive"]["completion_state"])

    def test_falha_normal_continua_failed(self):
        t = _task()
        t.status = TaskState.FAILED
        t.record_error("tool", "rebentou")
        sync_completion_from_task(t)
        self.assertEqual("FAILED", t.context["executive"]["completion_state"])
        self.assertFalse(t.worker_lost())

    def test_aprendizagem_nao_usa_worker_lost(self):
        t = self._lost()
        self.assertEqual("UNVERIFIED", classify_outcome_trust(t))
        normal = _task()
        normal.status = TaskState.FAILED
        normal.record_error("infrastructure", "timeout do modelo")
        self.assertEqual("VERIFIED_PARTIAL", classify_outcome_trust(normal))

    def test_passo_em_voo_fecha_unknown_nunca_not_applied(self):
        t = self._lost()
        s = t.steps[0]
        self.assertEqual(StepStatus.FAILED, s.status)
        self.assertEqual("UNKNOWN", s.recovery["effect"])
        self.assertTrue(s.recovery["inflight"])

    def test_task_legada_so_com_registo_de_erro(self):
        t = _task()
        t.status = TaskState.FAILED
        t.record_error("infrastructure", "worker_lost: processo 1 do worker já não existe")
        self.assertTrue(t.worker_lost())
        sync_completion_from_task(t)
        self.assertEqual("UNCERTAIN", t.context["executive"]["completion_state"])
        self.assertEqual("UNVERIFIED", classify_outcome_trust(t))

    def test_texto_worker_lost_noutro_tipo_de_erro_nao_conta(self):
        t = _task()
        t.record_error("tool", "worker_lost: eco de um log")
        self.assertFalse(t.worker_lost())


if __name__ == "__main__":
    unittest.main()

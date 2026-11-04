"""B1 — DESISTÊNCIA DO PLANEADOR != REFUTAÇÃO DO OBJECTIVO.

Defeito (2ª auditoria agêntica, §20): quando o planeador esgota o contrato
(`planner_violation_limit` violações consecutivas), o runtime marcava
`task.status = FAILED` por decreto e regressava, SALTANDO o contrato de
conclusão M36.1. Mas "o planeador deixou de produzir acções válidas" é um
sinal de CONTROLO de execução, não uma REFUTAÇÃO (M36.1: FAILED = evidência
negativa directa sobre uma obrigação relevante). Uma task com trabalho real
já feito acabava FAILED sem que nada tivesse sido refutado.

Correcção (cirúrgica, sem tocar em M17 nem nas decisões M36.3b testadas):
a distinção decide-se pelo TRABALHO realizado, nunca pela string do erro.

  sem nenhum passo `ok`  -> nada foi realizado; lixo desde o arranque é
                            fracasso genuíno (M36.3b: output vazio nunca é
                            COMPLETED) -> FAILED, o caminho de sempre.
  com >=1 passo `ok`     -> houve execução real; o estado terminal decide-se
                            pelo CONTRATO de conclusão, com CHÃO em INCOMPLETE.
                            Sem prova positiva nunca vira COMPLETED; COMPLETED
                            só quando a verificação o SUSTENTA; refutação ->
                            FAILED.

Os sete cenários exigidos pelo brief estão marcados [1]..[7] em cada teste.
"""
import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("AI_MEMORY", "0")
os.environ.setdefault("AI_DOCUMENTS", "0")
os.environ.setdefault("AI_RAG", "0")

import agent.runtime as rt_mod                                   # noqa: E402
import agent.verification as verif_mod                           # noqa: E402
from agent.config import AgentConfig                             # noqa: E402
from agent.contracts import Task, TaskState                      # noqa: E402
from agent.runtime import AgentRuntime                           # noqa: E402

_ORIG = (rt_mod.make_plan, rt_mod.next_action)


def tearDownModule():
    # o monkeypatch de módulo sobrevive ao ficheiro e contamina os seguintes
    # em ordem alfabética (mesma nota de test_m36_3b_recovery_intelligence.py).
    rt_mod.make_plan, rt_mod.next_action = _ORIG


class _Log:
    """Stub de EventLog: `_estado_terminal` só lhe chama `emit`."""
    def __init__(self):
        self.eventos = []

    def emit(self, ev, **f):
        self.eventos.append((ev, f))


def _runtime(tmp):
    cfg = AgentConfig(state_root=Path(tmp).with_name(Path(tmp).name + "-state"))
    cfg.mcp_enabled = False
    cfg.rag_enabled = False
    cfg = cfg.ensure()
    return AgentRuntime(cfg, lambda step, decision: True)


def _corre(tmp, actions, *, max_violations=None):
    cfg = AgentConfig(state_root=Path(tmp).with_name(Path(tmp).name + "-state"))
    cfg.mcp_enabled = False
    cfg.rag_enabled = False
    cfg = cfg.ensure()
    if max_violations is not None:
        cfg.max_planner_violations = max_violations
    seq = list(actions)
    rt_mod.make_plan = lambda llm, request, context: ["passo"]

    def fake_next(llm, request, plan_, registry, history, knowledge="", task_type="planning"):
        return seq.pop(0) if seq else {"done": True, "result": "fim"}

    rt_mod.next_action = fake_next
    runtime = AgentRuntime(cfg, lambda step, decision: True)
    runtime.progress = lambda *a, **k: None
    return runtime.run(Task(request="corre a tarefa", working_directory=tmp))


_OK_STEP = {"thought": "passo real", "tool": "run", "args": {"command": "true"}}


class TestEstadoTerminalFloor(unittest.TestCase):
    """A porta exacta que B1 alterou: `_estado_terminal(floor_incomplete=...)`.
    O chão só TIRA — nunca promove — e uma verificação que SUSTENTA COMPLETE
    passa por cima dele."""

    def setUp(self):
        self._gate = verif_mod.gate_completion
        self.tmp = tempfile.mkdtemp()
        self.rt = _runtime(self.tmp)
        self.log = _Log()

    def tearDown(self):
        verif_mod.gate_completion = self._gate

    def _terminal(self, gate_ret, *, floor):
        verif_mod.gate_completion = lambda task: gate_ret
        task = Task(request="x", working_directory=self.tmp)
        return self.rt._estado_terminal(task, self.log, floor_incomplete=floor)

    def test_1_objetivo_provado_completa_apesar_do_chao(self):
        """[1][7] objectivo REALMENTE cumprido -> COMPLETED. O chão nunca apaga
        uma prova positiva: COMPLETE sustentado pela verificação ganha, e
        COMPLETED nunca coexiste com FAILED."""
        v = {"completion_state": "COMPLETE", "reason": "provado", "verified": 2, "total": 2}
        self.assertEqual(self._terminal(v, floor=True), TaskState.COMPLETED)
        self.assertEqual(self._terminal(v, floor=False), TaskState.COMPLETED)

    def test_2_ausencia_de_prova_com_chao_nao_e_falso_completed(self):
        """[2][6] sem verificação a opor (`None`), o caminho pré-M29 concluía
        COMPLETED; com o chão da desistência, a ausência de prova é INCOMPLETE,
        nunca PROVA TOTAL inventada."""
        self.assertEqual(self._terminal(None, floor=True), TaskState.INCOMPLETE)
        self.assertEqual(self._terminal(None, floor=False), TaskState.COMPLETED)

    def test_3_prova_insuficiente_fica_incomplete(self):
        """[3] prova insuficiente -> UNCERTAIN traduz-se em INCOMPLETE (semântica
        M36.1 intacta), independentemente do chão."""
        v = {"completion_state": "UNCERTAIN", "reason": "sem prova bastante",
             "verified": 1, "total": 2, "completion_gaps": []}
        self.assertEqual(self._terminal(v, floor=True), TaskState.INCOMPLETE)
        self.assertEqual(self._terminal(v, floor=False), TaskState.INCOMPLETE)

    def test_4_refutacao_real_falha_mesmo_com_chao(self):
        """[4][7] refutação directa -> FAILED. O chão não a suaviza para
        INCOMPLETE: uma refutação é informação mais forte do que uma lacuna."""
        v = {"completion_state": "FAILED", "reason": "objectivo refutado",
             "verified": 0, "total": 1}
        self.assertEqual(self._terminal(v, floor=True), TaskState.FAILED)
        self.assertEqual(self._terminal(v, floor=False), TaskState.FAILED)


class TestDesistenciaNoRuntimeReal(unittest.TestCase):
    """Fim-a-fim no runtime real: o mesmo padrão de violações do planeador
    conclui de forma DIFERENTE consoante tenha havido trabalho `ok`."""

    def test_5_sem_trabalho_a_desistencia_e_failure(self):
        """[6] lixo desde o arranque: nenhum passo `ok`, o planeador nunca
        produziu acção válida -> FAILED, sem passos, sem resultado (M36.3b
        preservado intacto)."""
        with tempfile.TemporaryDirectory() as tmp:
            task = _corre(tmp, [{"tool": ""}] * 4, max_violations=3)
            self.assertEqual(task.status, TaskState.FAILED)
            self.assertEqual(task.steps, [])
            self.assertEqual(task.result, "")
            self.assertTrue(any("fora de contrato" in e for e in task.errors), task.errors)

    def test_6_trabalho_real_e_depois_desistencia_nao_e_failure(self):
        """[2][5] um passo `ok` real e SÓ DEPOIS o planeador perde-se: execução
        aconteceu, nada foi refutado -> INCOMPLETE, nunca FAILED nem falso
        COMPLETED. É exactamente o caso ops-backup-script da auditoria."""
        with tempfile.TemporaryDirectory() as tmp:
            task = _corre(tmp, [_OK_STEP] + [{"tool": ""}] * 3, max_violations=3)
            self.assertEqual(task.status, TaskState.INCOMPLETE)
            self.assertEqual(len(task.steps), 1)
            self.assertTrue(task.steps[0].ok)
            self.assertTrue(any("fora de contrato" in e for e in task.errors), task.errors)

    def test_7_nunca_produz_falso_completed(self):
        """[2][7] a garantia central: por muito que a execução tenha corrido,
        uma desistência do planeador sem prova positiva NUNCA sai COMPLETED, e
        o estado terminal é sempre exactamente um."""
        with tempfile.TemporaryDirectory() as tmp:
            task = _corre(tmp, [_OK_STEP] + [{"tool": ""}] * 3, max_violations=3)
            self.assertNotEqual(task.status, TaskState.COMPLETED)
            self.assertIn(task.status, (TaskState.INCOMPLETE, TaskState.FAILED))
            self.assertTrue(task.status.terminal)


if __name__ == "__main__":
    unittest.main()

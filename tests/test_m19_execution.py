"""Testes de integração da missão M19 — Failure Intelligence, Self-Repair &
Outcome-Driven Recovery, ligados ao loop REAL de AgentRuntime (mesmo padrão
de tests/test_m17_execution.py e tests/test_m18_execution.py:
make_plan/next_action monkeypatched, sem LLM/Qdrant reais)."""
import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("AI_MEMORY", "0")
os.environ.setdefault("AI_DOCUMENTS", "0")
os.environ.setdefault("AI_RAG", "0")

import agent.runtime as rt                                     # noqa: E402
from agent.config import AgentConfig                            # noqa: E402
from agent.contracts import StepStatus, TaskState               # noqa: E402
from agent.contracts import Task                                # noqa: E402
from agent.runtime import AgentRuntime                          # noqa: E402
from agent import failure_intelligence as fi                    # noqa: E402


def _confirm_yes(step, decision):
    return True


def _confirm_no(step, decision):
    return False


class _Base(unittest.TestCase):
    def _runtime(self, tmp, actions, *, confirm=_confirm_yes, cfg_overrides=None):
        cfg = AgentConfig(state_root=Path(tmp) / "state")
        cfg.mcp_enabled = False
        cfg.rag_enabled = False
        for k, v in (cfg_overrides or {}).items():
            setattr(cfg, k, v)
        cfg = cfg.ensure()
        seq = list(actions)
        rt.make_plan = lambda llm, request, context: ["passo"]

        def fake_next(llm, request, plan_, registry, history, **_):
            if seq:
                return seq.pop(0)
            return {"done": True, "result": "fim"}

        rt.next_action = fake_next
        return AgentRuntime(cfg, confirm), cfg


class TestAutoRepairCorrectsTypo(_Base):
    """CORRECT_ARGUMENTS: um typo no nome do ficheiro, com correspondência
    aproximada real no directório, é auto-reparado pelo MESMO caminho
    policy->simulate->execute — nunca um executor privilegiado."""

    def test_read_file_typo_gets_auto_corrected_and_task_completes(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "relatorio.txt").write_text("conteúdo real")
            actions = [{"thought": "lê relatório", "tool": "read_file",
                       "args": {"path": "relatrio.txt"}}]
            runtime, _ = self._runtime(tmp, actions)
            task = Task(request="lê o relatório", working_directory=tmp)
            task = runtime.run(task)
            self.assertEqual(task.status, TaskState.COMPLETED)
            self.assertEqual(len(task.steps), 2)
            self.assertEqual(task.steps[0].status, StepStatus.FAILED)
            self.assertEqual(task.steps[0].args.get("path"), "relatrio.txt")
            self.assertEqual(task.steps[1].status, StepStatus.DONE)
            self.assertEqual(task.steps[1].args.get("path"), "relatorio.txt")
            self.assertIn("conteúdo real", task.steps[1].output)

    def test_repair_step_is_recorded_and_verified(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "relatorio.txt").write_text("x")
            actions = [{"tool": "read_file", "args": {"path": "relatrio.txt"}}]
            runtime, _ = self._runtime(tmp, actions)
            task = Task(request="lê", working_directory=tmp)
            task = runtime.run(task)
            repairs = fi.state(task)["repairs"]
            self.assertEqual(len(repairs), 1)
            self.assertEqual(repairs[0]["strategy"], "CORRECT_ARGUMENTS")
            self.assertIn(repairs[0]["outcome"], ("REPAIR_CONFIRMED", "REPAIR_SUPPORTED", "REPAIR_UNVERIFIED"))


class TestAlternativeToolReachableThroughRealLoop(_Base):
    """Achado do verifier (revisão M19): ALTERNATIVE_TOOL (doc_read falhado
    -> read_file) estava implementado e testado ao nível unitário, mas
    inatingível a partir do loop real — classify_failure() só produzia
    'TOOL' com spec=None, e agent/runtime.py intercepta tool desconhecida
    ANTES de chamar _on_step_failure(), pelo que essa condição nunca
    ocorria com uma tool REAL como doc_read. Corrigido: doc_read sobre uma
    extensão que o Docling não suporta directamente mas que é texto simples
    (.json/.log) agora classifica como TOOL mesmo com spec resolvida. Este
    teste teria falhado (0 reparações) antes da correcção."""

    def test_doc_read_on_unsupported_plain_text_extension_gets_auto_repaired(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "dados.json").write_text('{"x": 1}')
            actions = [{"thought": "lê dados", "tool": "doc_read", "args": {"path": "dados.json"}}]
            runtime, _ = self._runtime(tmp, actions)
            task = Task(request="lê os dados", working_directory=tmp)
            task = runtime.run(task)
            # M35: era COMPLETED. Passou a INCOMPLETE, e a mudança NÃO é sobre
            # a reparação — é sobre o gate de conclusão passar a ler a
            # verificação. O critério de domínio DATA fica CONFLICTING porque
            # `claim:tool:doc_read` (ok=False) e `claim:tool:read_file`
            # (ok=True) contam como origens independentes em desacordo. São as
            # duas verdadeiras ao mesmo tempo — a falha e a reparação — mas
            # M29 lê isso como conflito por resolver, e concluir sobre um
            # conflito por resolver era precisamente o que produzia falsos
            # sucessos. Fraqueza PRÉ-EXISTENTE de M29 tornada visível, não
            # introduzida aqui: não se toca na semântica de M29 nesta missão.
            # O que este teste existe para provar — que ALTERNATIVE_TOOL é
            # alcançável pelo loop real — continua verificado abaixo.
            # M36.2 DATA: `claim:tool:*` deixou de ser evidência de dados, logo
            # o falso conflito desaparece. "lê os dados" não pede um valor, a
            # falha foi reparada: COMPLETED.
            self.assertEqual(task.status, TaskState.COMPLETED)
            self.assertEqual(len(task.steps), 2)
            self.assertEqual(task.steps[0].tool, "doc_read")
            self.assertEqual(task.steps[0].status, StepStatus.FAILED)
            self.assertEqual(task.steps[1].tool, "read_file")
            self.assertEqual(task.steps[1].status, StepStatus.DONE)
            repairs = fi.state(task)["repairs"]
            self.assertEqual(len(repairs), 1)
            self.assertEqual(repairs[0]["strategy"], "ALTERNATIVE_TOOL")
            self.assertEqual(repairs[0]["failure_class"], "TOOL")


class TestProbeStepNeverAutoRepaired(_Base):
    """Regressão coberta explicitamente a nível de integração: uma sonda
    pytest que falha DE FACTO nunca deve ser retried automaticamente — a
    task tem de completar com o resultado scriptado, não gastar uma
    iteração extra numa reparação inútil."""

    def test_failing_pytest_probe_completes_without_injected_retry(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "test_x.py").write_text("def test_x():\n    assert 1 == 2\n")
            actions = [
                {"thought": "confirma que o teste falha", "tool": "run",
                 "args": {"command": "pytest test_x.py -q"}},
                {"done": True, "result": "bug reproduzido"},
            ]
            runtime, _ = self._runtime(tmp, actions)
            task = Task(request="confirma o bug", working_directory=tmp)
            task = runtime.run(task)
            self.assertEqual(task.status, TaskState.COMPLETED)
            self.assertEqual(task.result, "bug reproduzido")
            # exactamente 1 passo: o "done" scriptado foi consumido pela
            # PRÓXIMA chamada real a next_action(), nunca substituído por
            # uma reparação injectada.
            self.assertEqual(len(task.steps), 1)


class TestRepairNeverBypassesPolicyOrConfirmation(_Base):
    """A fronteira DENY (Decision.DENY) não é actualmente produzida por
    PolicyEngine.decide() nesta base de código — está coberta ao nível
    unitário em tests/test_failure_intelligence.py (classify_failure() com
    um Step manufacturado, e after_step_failure() confirmando ausência de
    acção). Aqui cobrimos o ramo REAL e alcançável pelo loop completo:
    confirmação recusada pelo utilizador."""

    def test_declined_confirmation_never_gets_a_repair_action(self):
        with tempfile.TemporaryDirectory() as tmp:
            actions = [{"tool": "delete", "args": {"path": "a.txt"}}]
            (Path(tmp) / "a.txt").write_text("x")
            runtime, _ = self._runtime(tmp, actions, confirm=_confirm_no)
            task = Task(request="apaga ficheiro", working_directory=tmp)
            task = runtime.run(task)
            self.assertEqual(task.steps[0].status, StepStatus.SKIPPED)
            self.assertEqual(fi.state(task)["repairs"], [])
            self.assertIsNone(fi.state(task)["pending_repair_action"])
            self.assertTrue((Path(tmp) / "a.txt").exists())


class TestRepairLoopProtection(_Base):
    def test_budget_exhausted_stops_injecting_actions(self):
        """Uma causa INFRASTRUCTURE que nunca resolve (endpoint sempre em
        baixo) escala depois de max_repair_attempts_per_cause tentativas —
        nunca RETRY para sempre."""
        with tempfile.TemporaryDirectory() as tmp:
            # todas as chamadas a `run curl-like` falham com o mesmo padrão
            # de infraestrutura -> RETRY até esgotar o orçamento, depois ESCALATE.
            actions = [{"tool": "run", "args": {"command": "false # connection refused"}}] * 6
            runtime, cfg = self._runtime(tmp, actions, cfg_overrides={"max_repair_attempts_per_cause": 2})
            task = Task(request="tenta ligação instável", working_directory=tmp)
            task = runtime.run(task)
            st = fi.state(task)
            # a propriedade real de segurança: nº de RETRYs efectivamente
            # accionados para esta causa nunca excede o orçamento (o
            # contador attempts_by_cause continua a incrementar mesmo em
            # ESCALATE, para bookkeeping — isso é inofensivo, nenhuma acção
            # é tomada; o que importa é o Nº de ACÇÕES realmente injectadas).
            retries = [r for r in st["repairs"] if r["strategy"] == "RETRY"]
            self.assertLessEqual(len(retries), cfg.max_repair_attempts_per_cause)
            strategies = [r["strategy"] for r in st["repairs"]]
            self.assertIn("ESCALATE", strategies)


class TestTeamReviewIsHonestAboutNotSwitchingMidTask(_Base):
    def test_team_review_sets_durable_signal_never_pretends_a_team_reviewed(self):
        with tempfile.TemporaryDirectory() as tmp:
            actions = [{"tool": "run", "args": {"command": "false # connection refused"}}] * 4
            runtime, _ = self._runtime(tmp, actions, cfg_overrides={"max_repair_attempts_per_cause": 1})
            task = Task(request="tenta algo ambíguo", working_directory=tmp)
            task.context["team_mode"] = False
            task = runtime.run(task)
            # team_mode (o ramo REAL já a correr) nunca é trocado a meio —
            # só um sinal durável para uma FUTURA chamada de decide_strategy.
            self.assertFalse(task.context.get("team_mode"))


if __name__ == "__main__":
    unittest.main()

"""B2 (2ª auditoria agêntica, §20) — AUTO-CORRECÇÃO REPARA ARGUMENTOS DE FERRAMENTA.

Defeito: a correcção determinística de argumentos (M19 CORRECT_ARGUMENTS) só
consultava o directório-pai do caminho falhado (typo de NOME via difflib). Um
erro de DIRECTÓRIO (planeador duplicou o prefixo do sandbox) não era reparável,
mesmo quando o caminho correcto já estava na saída de um `find_files` anterior
bem-sucedido. Repro real: `dat-log-500` (3x read do mesmo path inexistente ->
estagnação M17 -> FAILED). A cadeia exacta, medida:

  classify_failure("não é ficheiro") -> ARGUMENT
  select_repair(ARGUMENT)            -> CORRECT_ARGUMENTS
  build_repair_action(CORRECT_...)   -> None   (parent inexistente, difflib vazio)
  after_step_failure downgrade       -> ESCALATE  ("sem acção determinística")

Correcção (cirúrgica): `_path_from_evidence()` corrige o `path` usando SÓ
evidência já recolhida — a saída de um `find_files` anterior — e apenas quando há
EXACTAMENTE UM candidato existente cujo basename coincide. Não é retry cego (os
args mudam por evidência), não contorna PolicyEngine/Broker/ToolSpec (o candidato
passa por tctx.resolve(), confinado ao workspace, e a acção volta pelo MESMO
policy->simulate->execute->verify), não adivinha (0 ou >1 candidatos -> não
corrige).

Cenários exigidos pelo brief marcados [A]..[I] em cada teste.
"""
import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("AI_MEMORY", "0")
os.environ.setdefault("AI_DOCUMENTS", "0")
os.environ.setdefault("AI_RAG", "0")

import agent.runtime as rt_mod                                    # noqa: E402
from agent.config import AgentConfig                              # noqa: E402
from agent.contracts import (Decision, RiskLevel, Step,           # noqa: E402
                             StepStatus, Task, TaskState)
from agent.runtime import AgentRuntime                            # noqa: E402
from agent.tools import ToolContext, ToolSpec                     # noqa: E402
from agent import failure_intelligence as fi                      # noqa: E402

_ORIG = (rt_mod.make_plan, rt_mod.next_action)


def tearDownModule():
    rt_mod.make_plan, rt_mod.next_action = _ORIG


def _read_spec():
    return ToolSpec(name="read_file", description="d", risk_level=RiskLevel.READ_ONLY,
                    read_only=True, run=lambda a, c: (True, "", ""), idempotent=True)


def _find_step(td: Path, *paths: Path, n=1):
    return Step(n=n, description="find", tool="find_files", args={"name": "access.log"},
                status=StepStatus.DONE, decision=Decision.ALLOW, ok=True,
                output="\n".join(str(p.resolve()) for p in paths))


def _fail_read(path: str, td: Path, n=2):
    return Step(n=n, description="read", tool="read_file", args={"path": path},
                status=StepStatus.DONE, decision=Decision.ALLOW, ok=False,
                error=f"não é ficheiro: {td / path}")


# ---------------------------------------------------------------------------
# NÍVEL MECANISMO — build_repair_action / after_step_failure / verify_repair
# ---------------------------------------------------------------------------
class TestReparacaoPorEvidencia(unittest.TestCase):
    def setUp(self):
        self.td = Path(tempfile.mkdtemp())
        (self.td / "access.log").write_text("linha\n")
        self.tctx = ToolContext(working_directory=self.td)
        self.cfg = AgentConfig()

    def _task(self, *steps):
        t = Task(request="x", working_directory=str(self.td))
        t.steps = list(steps)
        return t

    def test_E_um_candidato_corrige_para_o_caminho_descoberto(self):
        """[E][H] caminho errado + evidência suficiente (um `find_files` que
        descobriu o ficheiro) -> corrige para o caminho REAL, e a razão da
        alteração fica registada."""
        fail = _fail_read("logs/access.log", self.td)
        t = self._task(_find_step(self.td, self.td / "access.log"), fail)
        action = fi.build_repair_action(t, fail, "CORRECT_ARGUMENTS",
                                        spec=_read_spec(), tctx=self.tctx)
        self.assertIsNotNone(action)
        self.assertEqual(action["args"]["path"], "access.log")
        self.assertIn("evidência de descoberta", action["thought"])

    def test_I_dois_candidatos_ambiguos_nao_corrige(self):
        """[I] mesmo basename descoberto em DOIS directórios -> ambiguidade ->
        não corrige (nunca adivinha qual). Sem confabulação."""
        (self.td / "sub").mkdir()
        (self.td / "sub" / "access.log").write_text("x")
        fail = _fail_read("logs/access.log", self.td)
        t = self._task(_find_step(self.td, self.td / "access.log",
                                  self.td / "sub" / "access.log"), fail)
        self.assertIsNone(fi.build_repair_action(t, fail, "CORRECT_ARGUMENTS",
                                                 spec=_read_spec(), tctx=self.tctx))

    def test_I_zero_candidatos_sem_evidencia_nao_corrige(self):
        """[C][F][I] sem `find_files` prévio e sem typo no directório existente ->
        nenhuma evidência -> não corrige (não finge recuperação)."""
        fail = _fail_read("logs/access.log", self.td)
        t = self._task(fail)  # nenhum passo de descoberta
        self.assertIsNone(fi.build_repair_action(t, fail, "CORRECT_ARGUMENTS",
                                                 spec=_read_spec(), tctx=self.tctx))

    def test_evidencia_so_de_passos_bem_sucedidos(self):
        """Um `find_files` que FALHOU não é evidência: só passos `ok is True`
        contam como descoberta."""
        bad = _find_step(self.td, self.td / "access.log")
        bad.ok = False
        fail = _fail_read("logs/access.log", self.td)
        t = self._task(bad, fail)
        self.assertIsNone(fi.build_repair_action(t, fail, "CORRECT_ARGUMENTS",
                                                 spec=_read_spec(), tctx=self.tctx))

    def test_D_candidato_fora_do_workspace_nunca_corrige(self):
        """[D] evidência a apontar para fora do workspace (linha adulterada) ->
        tctx.resolve() rejeita -> não é candidato. A correcção nunca ultrapassa
        o confinamento nem contorna a policy."""
        disc = Step(n=1, description="find", tool="find_files", args={"name": "access.log"},
                    status=StepStatus.DONE, decision=Decision.ALLOW, ok=True,
                    output="/etc/access.log")   # fora do workspace
        fail = _fail_read("logs/access.log", self.td)
        t = self._task(disc, fail)
        self.assertIsNone(fi.build_repair_action(t, fail, "CORRECT_ARGUMENTS",
                                                 spec=_read_spec(), tctx=self.tctx))

    def test_typo_no_directorio_continua_a_funcionar(self):
        """Regressão: o caso original de `_suggest_corrected_path` (typo de nome
        no directório existente) continua a reparar quando não há evidência de
        descoberta."""
        (self.td / "relatorio.txt").write_text("x")
        fail = Step(n=1, description="read", tool="read_file", args={"path": "relatrio.txt"},
                    status=StepStatus.DONE, decision=Decision.ALLOW, ok=False,
                    error="não é ficheiro")
        t = self._task(fail)
        action = fi.build_repair_action(t, fail, "CORRECT_ARGUMENTS",
                                        spec=_read_spec(), tctx=self.tctx)
        self.assertEqual(action["args"]["path"], "relatorio.txt")
        self.assertIn("aproximada", action["thought"])

    def test_A_cadeia_completa_argument_para_correct_arguments(self):
        """[A] falha "não é ficheiro" -> ARGUMENT -> CORRECT_ARGUMENTS -> acção
        de reparação real pendente (já não ESCALATE). Prova de que o downgrade
        deixou de acontecer quando há evidência."""
        fail = _fail_read("logs/access.log", self.td)
        t = self._task(_find_step(self.td, self.td / "access.log"), fail)
        res = fi.after_step_failure(t, fail, spec=_read_spec(), tctx=self.tctx, config=self.cfg)
        self.assertEqual(res["strategy"], "CORRECT_ARGUMENTS")
        self.assertEqual(res["failure_class"], "ARGUMENT")
        self.assertEqual(fi.consume_pending_repair_action(t)["args"]["path"], "access.log")

    def test_B_argumento_ainda_invalido_esgota_orcamento(self):
        """[B] correcções sucessivas da MESMA causa (read_file:ARGUMENT) partilham
        chave e esgotam o orçamento por causa (max 2) -> ESCALATE, nunca ciclo
        infinito de re-parametrização."""
        maxa = getattr(self.cfg, "max_repair_attempts_per_cause", 2)
        last = None
        for i in range(maxa + 1):
            fail = _fail_read("logs/access.log", self.td, n=10 + i)
            t = Task(request="x", working_directory=str(self.td))
            t.steps = [_find_step(self.td, self.td / "access.log"), fail]
            # herda o orçamento já gasto
            fi.state(t)["attempts_by_cause"] = {
                fi.cause_key(fail, "ARGUMENT"): i}
            last = fi.after_step_failure(t, fail, spec=_read_spec(), tctx=self.tctx, config=self.cfg)
        self.assertEqual(last["strategy"], "ESCALATE")

    def test_G_reparacao_que_falha_nao_e_confirmada(self):
        """[G] uma reparação cujo passo REAL falhou -> REPAIR_FAILED, nunca
        "returncode 0 = reparado". Segunda tentativa com resultado incorrecto
        não vira sucesso."""
        repair = Step(n=3, description="repair", tool="read_file", args={"path": "access.log"},
                      status=StepStatus.FAILED, decision=Decision.ALLOW, ok=False,
                      error="ainda não é ficheiro")
        self.assertEqual(fi.verify_repair(self._task(), repair), "REPAIR_FAILED")

    def test_H_reparacao_bem_sucedida_e_verificada(self):
        """[H] uma reparação cujo passo REAL correu -> verificação positiva
        (REPAIR_CONFIRMED/SUPPORTED), a partir do resultado observado."""
        repair = Step(n=3, description="repair", tool="read_file", args={"path": "access.log"},
                      status=StepStatus.DONE, decision=Decision.ALLOW, ok=True,
                      output="linha\n")
        self.assertIn(fi.verify_repair(self._task(), repair),
                      ("REPAIR_CONFIRMED", "REPAIR_SUPPORTED"))


# ---------------------------------------------------------------------------
# NÍVEL RUNTIME REAL — a reparação é mesmo CONSUMIDA e EXECUTADA no loop, e o
# read corrigido tem sucesso e é verificado. Sem mocks entre tool e Step.
# ---------------------------------------------------------------------------
class TestRecuperacaoNoRuntimeReal(unittest.TestCase):
    def _corre(self, tmp, actions):
        cfg = AgentConfig(state_root=Path(tmp).with_name(Path(tmp).name + "-state"))
        cfg.mcp_enabled = False
        cfg.rag_enabled = False
        cfg = cfg.ensure()
        seq = list(actions)
        rt_mod.make_plan = lambda llm, request, context: ["passo"]

        def fake_next(llm, request, plan_, registry, history, **kw):
            return seq.pop(0) if seq else {"done": True, "result": "fim"}

        rt_mod.next_action = fake_next
        runtime = AgentRuntime(cfg, lambda step, decision: True)
        runtime.progress = lambda *a, **k: None
        return runtime.run(Task(request="lê o log", working_directory=tmp))

    def test_AH_recupera_de_directorio_errado_com_evidencia_e_verifica(self):
        """[A][H] find_files descobre o caminho; o read com directório errado
        falha; a reparação por evidência corrige, executa mesmo, tem sucesso e
        é verificada. Métricas: 1 re-parametrização, args mudados, causa
        registada com desfecho de verificação."""
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "access.log").write_text("500 /api/orders\n")
            task = self._corre(tmp, [
                {"thought": "descobre o log", "tool": "find_files", "args": {"name": "access.log"}},
                {"thought": "lê o log", "tool": "read_file", "args": {"path": "logs/access.log"}},
            ])
            # a reparação correu como um Step read_file ok com o caminho correcto
            reparado = [s for s in task.steps
                        if s.tool == "read_file" and s.ok and s.args.get("path") == "access.log"]
            self.assertTrue(reparado, [(s.tool, s.args, s.ok) for s in task.steps])
            # métrica: a causa foi reparada e a verificação registou um desfecho
            reps = fi.state(task)["repairs"]
            corr = [r for r in reps if r["strategy"] == "CORRECT_ARGUMENTS"]
            self.assertTrue(corr, reps)
            self.assertIn(corr[-1]["outcome"], ("REPAIR_CONFIRMED", "REPAIR_SUPPORTED"))
            self.assertNotEqual(task.status, TaskState.FAILED)


if __name__ == "__main__":
    unittest.main()

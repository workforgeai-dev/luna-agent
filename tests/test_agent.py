"""Testes do backend `ai agent` (Fase M). stdlib unittest (sem pip).
Mock do LLM: fazemos monkeypatch de make_plan/next_action no namespace do runtime.
Cobre: read-only, safe-write, confirmação, destrutivo, tool falhada, modelo falhado,
delegação, validação, cancelamento, resume. Crítico: destrutivo NÃO corre sem confirmar.
"""
import tempfile
import unittest
from pathlib import Path

import agent.runtime as rt
from agent.config import AgentConfig
from agent.contracts import Autonomy, Decision, RiskLevel, StepStatus, Task, TaskState
from agent.llm import LLMError
from agent.policy import PolicyEngine
from agent.runtime import AgentRuntime
from agent.tools import build_registry, classify_command, effective_risk

# make_runtime() monkeypatcha rt.make_plan/rt.next_action globalmente e nunca
# restaura (nenhum teste deste módulo precisa dos reais). Sem isto, o leak
# sobrevive ao módulo e contamina qualquer ficheiro de teste que corra a
# seguir (ordem alfabética: test_broker.py) e espere o make_plan/next_action
# REAIS — descoberto ao adicionar test_catalog_model_reaches_real_llm_call.
_ORIG_MAKE_PLAN, _ORIG_NEXT_ACTION = rt.make_plan, rt.next_action


def tearDownModule():
    rt.make_plan, rt.next_action = _ORIG_MAKE_PLAN, _ORIG_NEXT_ACTION


def make_runtime(tmp, actions, confirm_return=False, confirm_record=None, plan=("passo",)):
    """Constrói um runtime com next_action/make_plan mockados."""
    cfg = AgentConfig(state_root=Path(tmp) / "state")
    cfg.mcp_enabled = False        # testes do agente usam só local tools
    cfg = cfg.ensure()
    seq = list(actions)

    def fake_plan(llm, request, context):
        return list(plan)

    def fake_next(llm, request, plan_, registry, history, **_kw):
        if seq:
            return seq.pop(0)
        return {"done": True, "result": "fim"}

    rt.make_plan = fake_plan
    rt.next_action = fake_next

    def confirm(step, decision):
        if confirm_record is not None:
            confirm_record.append((step.tool, decision.risk.value))
        return confirm_return

    return AgentRuntime(cfg, confirm), cfg


class TestPolicy(unittest.TestCase):
    def test_classify_command(self):
        self.assertEqual(classify_command("rm -rf x"), RiskLevel.DESTRUCTIVE)
        self.assertEqual(classify_command("sudo pacman -S x"), RiskLevel.PRIVILEGED)
        self.assertEqual(classify_command("curl http://x"), RiskLevel.EXTERNAL)
        self.assertEqual(classify_command("git push"), RiskLevel.EXTERNAL)
        self.assertEqual(classify_command("ls -la"), RiskLevel.READ_ONLY)
        # missão: execução de interpretador é código arbitrário -> confirma
        self.assertEqual(classify_command("python3 build.py"), RiskLevel.PRIVILEGED)
        self.assertEqual(classify_command("bash setup.sh"), RiskLevel.PRIVILEGED)

    def test_classify_command_holes(self):
        # regressão: comandos destrutivos que antes escapavam a READ_ONLY/SAFE_WRITE
        self.assertEqual(classify_command('find . -name "*.txt" -delete'), RiskLevel.DESTRUCTIVE)
        self.assertEqual(classify_command('git clean --force'), RiskLevel.DESTRUCTIVE)
        self.assertEqual(classify_command('git clean -fd'), RiskLevel.DESTRUCTIVE)
        self.assertEqual(classify_command('rsync -a --delete src/ dst/'), RiskLevel.DESTRUCTIVE)
        self.assertEqual(classify_command('find . -exec rm {} \\;'), RiskLevel.DESTRUCTIVE)
        # missão: resolve pelo rank mais grave — o payload destrutivo (shutil.rmtree)
        # ganha ao intérprete (PRIVILEGED); ambos exigem confirmação
        self.assertEqual(classify_command('python3 -c "import shutil; shutil.rmtree(\'x\')"'), RiskLevel.DESTRUCTIVE)
        # não sobre-classificar leitura legítima
        self.assertEqual(classify_command('find . -name "*.py"'), RiskLevel.READ_ONLY)

    def test_classify_command_write_side_effects(self):
        """Regressão da missão LUNA M3: classify_command só olhava ao primeiro
        token ("cat"/"echo" -> READ_ONLY), ignorando redirect/tee mais à frente
        no mesmo comando. Matriz comando -> classificação esperada -> razão."""
        matrix = [
            ("echo x > file", RiskLevel.SAFE_WRITE, "redirect relativo ignorado antes"),
            ("echo x >> file", RiskLevel.SAFE_WRITE, "append relativo ignorado antes"),
            ("printf x > file", RiskLevel.SAFE_WRITE, "já correcto (printf não está em READONLY)"),
            ("cat file > file2", RiskLevel.SAFE_WRITE, "cat com redirect não é leitura"),
            ("tee file", RiskLevel.SAFE_WRITE, "já correcto (tee não está em READONLY)"),
            ("cat file | tee file2", RiskLevel.SAFE_WRITE, "pipeline herda o side effect de tee"),
            ("cp file1 file2", RiskLevel.SAFE_WRITE, "já correcto"),
            ("mv file1 file2", RiskLevel.SAFE_WRITE, "já correcto"),
            ("mkdir dir", RiskLevel.SAFE_WRITE, "já correcto"),
            ("touch file", RiskLevel.SAFE_WRITE, "já correcto"),
            ("rm file", RiskLevel.DESTRUCTIVE, "já correcto"),
            ("chmod +x file", RiskLevel.PRIVILEGED, "já correcto (system change)"),
            ("cat file | grep pattern", RiskLevel.READ_ONLY, "pipeline sem write continua leitura"),
            ("grep pattern file", RiskLevel.READ_ONLY, "já correcto"),
            ("echo x 2>/dev/null", RiskLevel.READ_ONLY, "/dev/null não persiste nada"),
            ("echo x >&1", RiskLevel.READ_ONLY, "duplicação de fd, não escreve ficheiro"),
            ("echo x 2>&1", RiskLevel.READ_ONLY, "idem, stderr->stdout"),
            ("echo x 2>file.log", RiskLevel.SAFE_WRITE, "stderr para ficheiro real é escrita"),
            ("find . -name *.txt", RiskLevel.READ_ONLY, "já correcto"),
        ]
        for cmd, expected, reason in matrix:
            self.assertEqual(classify_command(cmd), expected, f"{cmd!r}: {reason}")

    def test_classify_command_write_side_effects_absolute_and_wrappers(self):
        """Paths absolutos e wrappers sh -c/bash -c: já eram (e continuam a ser)
        classificados ACIMA de SAFE_WRITE por mecanismos pré-existentes
        (_DESTRUCTIVE para redirect absoluto, _INTERPRETER para -c) — este
        teste prova que a correcção do M3 não os degradou."""
        self.assertEqual(classify_command("echo x > /etc/foo"), RiskLevel.DESTRUCTIVE)
        self.assertEqual(classify_command("echo x >> /etc/foo"), RiskLevel.DESTRUCTIVE)
        self.assertEqual(classify_command("sh -c 'echo x > file'"), RiskLevel.PRIVILEGED)
        self.assertEqual(classify_command("bash -c 'echo x > file'"), RiskLevel.PRIVILEGED)
        self.assertEqual(classify_command("cat <<EOF > file\nhello\nEOF"), RiskLevel.PRIVILEGED)
        # wrapper sem -c reconhecido (env/command): não regride para READ_ONLY,
        # mesmo sem sinal de redirect explícito (achado aceite pela missão:
        # sobre-classificar um wrapper não reconhecido é seguro, não é bug).
        self.assertEqual(classify_command("env FOO=bar cat file"), RiskLevel.SAFE_WRITE)

    def test_classify_command_chained_write_after_readonly_token(self):
        """Segunda instância do MESMO bug (revisão adversarial, não pedida
        explicitamente pela missão): "cat f; cp secreto dest" também começava
        por um token READ_ONLY e escondia cp/mv/mkdir/touch/ln/sed -i atrás de
        ';'/'&&' — _WRITE_COMMAND fecha por .search() (não ancorado), como
        _WRITE_REDIRECT já fazia para '>'/'tee'."""
        for cmd in ("echo start; cp secret.txt dest.txt",
                    "echo start; mv a b",
                    "echo start && mkdir newdir",
                    "echo start; touch newfile",
                    "ls; cp a b",
                    "echo start; sed -i s/a/b/ file"):
            self.assertEqual(classify_command(cmd), RiskLevel.SAFE_WRITE, cmd)

    def test_standard_autonomy(self):
        p = PolicyEngine()
        reg = build_registry()
        self.assertEqual(p.decide(reg["read_file"], {"path": "x"}, Autonomy.STANDARD).decision, Decision.ALLOW)
        self.assertEqual(p.decide(reg["write_file"], {"path": "x", "content": ""}, Autonomy.STANDARD).decision, Decision.ALLOW)
        self.assertEqual(p.decide(reg["delete"], {"path": "x"}, Autonomy.STANDARD).decision, Decision.CONFIRM)
        # run classificado dinamicamente
        self.assertEqual(p.decide(reg["run"], {"command": "rm -rf x"}, Autonomy.STANDARD).decision, Decision.CONFIRM)
        self.assertEqual(p.decide(reg["run"], {"command": "ls"}, Autonomy.STANDARD).decision, Decision.ALLOW)

    def test_cautious_autonomy(self):
        p = PolicyEngine()
        reg = build_registry()
        self.assertEqual(p.decide(reg["write_file"], {"path": "x", "content": ""}, Autonomy.CAUTIOUS).decision, Decision.CONFIRM)
        self.assertEqual(p.decide(reg["read_file"], {"path": "x"}, Autonomy.CAUTIOUS).decision, Decision.ALLOW)

    def test_workspace_write_policy(self):
        # missão (friction minimization): dentro do workspace autorizado pela task,
        # editar ficheiro existente OU criar novo corre sem confirmação; fora do
        # workspace confirma (project-escape guard).
        p = PolicyEngine()
        reg = build_registry()
        with tempfile.TemporaryDirectory() as tmp:
            existing = Path(tmp) / "calc.py"
            existing.write_text("x = 1")
            # editar ficheiro existente DENTRO do projeto -> ALLOW
            self.assertEqual(p.decide(reg["write_file"], {"path": "calc.py", "content": "y"},
                                      Autonomy.STANDARD, Path(tmp)).decision, Decision.ALLOW)
            # criar ficheiro novo dentro do projeto -> ALLOW
            self.assertEqual(p.decide(reg["write_file"], {"path": "novo.py", "content": "y"},
                                      Autonomy.STANDARD, Path(tmp)).decision, Decision.ALLOW)
            # escrever FORA do workspace -> DENY (o executor recusa)
            self.assertEqual(p.decide(reg["write_file"], {"path": "../fora.txt", "content": "y"},
                                      Autonomy.STANDARD, Path(tmp)).decision, Decision.DENY)
            self.assertEqual(p.decide(reg["write_file"], {"path": "/tmp/absoluto.txt", "content": "y"},
                                      Autonomy.STANDARD, Path(tmp)).decision, Decision.DENY)

    def test_informational_request_does_not_authorize_overwrite(self):
        """Smoke real 2026-09-24: `ai --cap security "explica o que é SHA-256"`
        em ~/ai sobrescreveu .claude/NOTAS.md sem confirmação."""
        p = PolicyEngine()
        reg = build_registry()
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "NOTAS.md").write_text("notas\n" * 700)
            args = {"path": "NOTAS.md", "content": "y"}

            def decide(req, task_steps=()):
                t = Task(request=req, working_directory=tmp)
                t.steps.extend(task_steps)
                return p.decide(reg["write_file"], args, Autonomy.STANDARD, Path(tmp), task=t).decision

            self.assertEqual(decide("explica o que é SHA-256 numa frase"), Decision.CONFIRM)
            self.assertEqual(decide("qual é a diferença entre TCP e UDP?"), Decision.CONFIRM)
            # pedido de acção continua sem fricção (friction minimization)
            self.assertEqual(decide("corrige o NOTAS.md"), Decision.ALLOW)
            self.assertEqual(decide("escreve um resumo"), Decision.ALLOW)
            # ficheiro novo numa pergunta não é sobrescrita
            self.assertEqual(p.decide(reg["write_file"], {"path": "novo.md", "content": "y"},
                                      Autonomy.STANDARD, Path(tmp),
                                      task=Task(request="explica X", working_directory=tmp)).decision,
                             Decision.ALLOW)
            # ficheiro já escrito por esta task não é pré-existente
            from agent.contracts import Step
            prev = Step(n=1, description="", tool="write_file", args={"path": "NOTAS.md"})
            prev.ok = True
            self.assertEqual(decide("explica o que é SHA-256", [prev]), Decision.ALLOW)

    def test_informational_request_shell_write_needs_confirmation(self):
        """Verifier 2026-09-24: `run` com redirect contornava o guard de write_file."""
        p = PolicyEngine()
        reg = build_registry()
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "NOTAS.md").write_text("notas\n")

            def decide(req, cmd):
                t = Task(request=req, working_directory=tmp)
                return p.decide(reg["run"], {"command": cmd}, Autonomy.STANDARD,
                                Path(tmp), task=t).decision

            self.assertEqual(decide("explica o que é SHA-256", "echo x > NOTAS.md"), Decision.CONFIRM)
            self.assertEqual(decide("explica o que é SHA-256", "cp /etc/hostname NOTAS.md"),
                             Decision.CONFIRM)
            # análise sem escrita e pedidos de acção continuam sem fricção
            self.assertEqual(decide("explica o que é SHA-256", "sha256sum NOTAS.md 2>/dev/null"),
                             Decision.ALLOW)
            self.assertEqual(decide("corrige o NOTAS.md", "echo x > NOTAS.md"), Decision.ALLOW)


class TestRuntime(unittest.TestCase):
    def test_read_only_no_confirm(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "a.txt").write_text("hello")
            rec = []
            runtime, _ = make_runtime(tmp, [{"tool": "list_dir", "args": {}}], confirm_record=rec)
            task = Task(request="lista", working_directory=tmp)
            task = runtime.run(task)
            self.assertEqual(task.status, TaskState.COMPLETED)
            self.assertEqual(rec, [])  # nunca pediu confirmação
            self.assertTrue(task.steps[0].ok)

    def test_safe_write_executes(self):
        with tempfile.TemporaryDirectory() as tmp:
            runtime, _ = make_runtime(tmp, [{"tool": "write_file", "args": {"path": "novo.txt", "content": "oi"}}])
            # write_file é SAFE_WRITE -> ALLOW em standard (sem confirmar)
            task = runtime.run(Task(request="escreve", working_directory=tmp))
            self.assertTrue((Path(tmp) / "novo.txt").exists())
            self.assertIn("novo.txt", task.artifacts)

    def test_informational_task_cannot_silently_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp:
            notas = Path(tmp) / "NOTAS.md"
            notas.write_text("notas duráveis\n" * 700)
            rec = []
            runtime, _ = make_runtime(
                tmp, [{"tool": "write_file", "args": {"path": "NOTAS.md", "content": "GOAL: x"}}],
                confirm_return=False, confirm_record=rec)
            runtime.run(Task(request="explica o que é SHA-256 numa frase", working_directory=tmp))
            self.assertEqual(rec, [("write_file", "SAFE_WRITE")])
            self.assertEqual(notas.read_text(), "notas duráveis\n" * 700)

    def test_destructive_blocked_without_confirmation(self):
        with tempfile.TemporaryDirectory() as tmp:
            victim = Path(tmp) / "victim.txt"
            victim.write_text("nao me apagues")
            rec = []
            runtime, _ = make_runtime(tmp, [{"tool": "delete", "args": {"path": "victim.txt"}}],
                                      confirm_return=False, confirm_record=rec)
            task = runtime.run(Task(request="apaga", working_directory=tmp))
            self.assertTrue(victim.exists(), "CRÍTICO: destrutivo correu sem confirmação!")
            self.assertEqual(rec[0][1], "DESTRUCTIVE")
            self.assertEqual(task.steps[0].status, StepStatus.SKIPPED)

    def test_destructive_runs_after_confirmation(self):
        with tempfile.TemporaryDirectory() as tmp:
            victim = Path(tmp) / "victim.txt"
            victim.write_text("apaga")
            runtime, _ = make_runtime(tmp, [{"tool": "delete", "args": {"path": "victim.txt"}}],
                                      confirm_return=True)
            runtime.run(Task(request="apaga", working_directory=tmp))
            self.assertFalse(victim.exists())

    def test_external_command_confirm(self):
        with tempfile.TemporaryDirectory() as tmp:
            rec = []
            runtime, _ = make_runtime(tmp, [{"tool": "run", "args": {"command": "curl http://x"}}],
                                      confirm_return=False, confirm_record=rec)
            task = runtime.run(Task(request="fetch", working_directory=tmp))
            self.assertEqual(rec[0][1], "EXTERNAL")
            self.assertEqual(task.steps[0].status, StepStatus.SKIPPED)

    def test_failed_tool_recorded(self):
        with tempfile.TemporaryDirectory() as tmp:
            runtime, _ = make_runtime(tmp, [{"tool": "read_file", "args": {"path": "inexistente.txt"}}])
            task = runtime.run(Task(request="le", working_directory=tmp))
            self.assertEqual(task.steps[0].status, StepStatus.FAILED)
            self.assertFalse(task.steps[0].ok)

    def test_unknown_tool_recorded(self):
        with tempfile.TemporaryDirectory() as tmp:
            runtime, _ = make_runtime(tmp, [{"tool": "inventada", "args": {}}])
            task = runtime.run(Task(request="x", working_directory=tmp))
            self.assertEqual(task.steps[0].status, StepStatus.FAILED)
            self.assertIn("desconhecida", task.steps[0].error)

    def test_failed_model_call(self):
        with tempfile.TemporaryDirectory() as tmp:
            runtime, _ = make_runtime(tmp, [])
            def boom(*a, **k):
                raise LLMError("modelo offline")
            rt.make_plan = boom
            task = runtime.run(Task(request="x", working_directory=tmp))
            self.assertEqual(task.status, TaskState.FAILED)
            self.assertTrue(any("offline" in e for e in task.errors))

    def test_llm_telemetry_event_emitted_per_run(self):
        """§21.5: cada run emite um `llm.telemetry` com metadados de custo
        (latência/tokens/chamadas), acumulados a partir de complete() real
        (urlopen mockado), sem prompts/respostas no log."""
        import json as _json
        import urllib.request as _u
        from agent.logging import EventLog
        payload = {"choices": [{"message": {"content": "fim"}}],
                   "usage": {"prompt_tokens": 3, "completion_tokens": 2, "total_tokens": 5}}

        class _R:
            def read(self): return _json.dumps(payload).encode()
            def __enter__(self): return self
            def __exit__(self, *a): return False

        with tempfile.TemporaryDirectory() as tmp:
            def fake_next(llm, request, plan_, registry, history, **_kw):
                llm.complete([{"role": "user", "content": "SEGREDO-xyz"}], task="planning")
                return {"done": True, "result": "fim"}
            rt.make_plan = lambda llm, request, context: ["passo"]
            rt.next_action = fake_next
            cfg = AgentConfig(state_root=Path(tmp) / "state")
            cfg.mcp_enabled = False
            cfg.rag_enabled = False
            runtime = AgentRuntime(cfg.ensure(), lambda s, d: False)
            orig = _u.urlopen
            _u.urlopen = lambda req, timeout=None: _R()
            try:
                task = runtime.run(Task(request="x", working_directory=tmp))
            finally:
                _u.urlopen = orig
            log = EventLog(runtime.config.logs_dir, task.id)
            tele = [e for e in log.read() if e["event"] == "llm.telemetry"]
            self.assertEqual(len(tele), 1)
            self.assertGreaterEqual(tele[0]["calls"], 1)
            self.assertGreaterEqual(tele[0]["total_tokens"], 5)
            self.assertNotIn("SEGREDO", log.path.read_text())

    def test_path_escape_blocked(self):
        with tempfile.TemporaryDirectory() as tmp:
            runtime, _ = make_runtime(tmp, [{"tool": "read_file", "args": {"path": "../../etc/passwd"}}])
            task = runtime.run(Task(request="le fora", working_directory=tmp))
            self.assertEqual(task.steps[0].status, StepStatus.FAILED)
            self.assertIn("fora do projeto", task.steps[0].error)

    def test_resume(self):
        with tempfile.TemporaryDirectory() as tmp:
            runtime, cfg = make_runtime(tmp, [{"tool": "list_dir", "args": {}}])
            task = runtime.run(Task(request="lista", working_directory=tmp))
            tid = task.id
            # recarregar do disco e confirmar que persistiu
            from agent.persistence import TaskStore
            reloaded = TaskStore(cfg.tasks_dir).load(tid)
            self.assertIsNotNone(reloaded)
            self.assertEqual(reloaded.status, TaskState.COMPLETED)
            self.assertEqual(reloaded.request, "lista")

    def test_validation_present(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "a.txt").write_text("x")
            runtime, _ = make_runtime(tmp, [{"tool": "list_dir", "args": {}}])
            task = runtime.run(Task(request="lista", working_directory=tmp))
            self.assertIsNotNone(task.validation)
            self.assertIn(task.validation["verdict"],
                          ("PASS", "EXECUTED", "FAIL", "PARTIAL"))
            # listar ficheiros não produz nada verificável: EXECUTED, nunca PASS
            self.assertEqual(task.validation["verdict"], "EXECUTED")
            self.assertTrue(any("conteúdo NÃO verificado" in l
                                for l in task.validation.get("limitations", [])))


class TestListDir(unittest.TestCase):
    def test_formato_ls_p(self):
        # Sem prefixo "f "/"d ": o crítico do team lia "f important.dat" como
        # alucinação e o sintetizador respondia "insuficiente" (false_completion).
        from agent.tools import ToolContext, _list_dir
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "important.dat").write_text("x")
            (Path(d) / "sub").mkdir()
            ok, out, _ = _list_dir({}, ToolContext(working_directory=Path(d)))
        self.assertTrue(ok)
        self.assertEqual(out, "important.dat\nsub/")


class TestContracts(unittest.TestCase):
    def test_validation_survives_roundtrip(self):
        t = Task(request="x", working_directory="/tmp")
        t.validation = {"verdict": "PASS", "checks": [{"check": "c", "ok": True}]}
        t2 = Task.from_dict(t.to_dict())
        self.assertIsNotNone(t2.validation)
        self.assertEqual(t2.validation["verdict"], "PASS")

    def test_config_accepts_string_path(self):
        from agent.config import AgentConfig
        cfg = AgentConfig(state_root="/tmp/aicfgtest")
        self.assertEqual(cfg.tasks_dir, Path("/tmp/aicfgtest/tasks"))


if __name__ == "__main__":
    unittest.main(verbosity=2)

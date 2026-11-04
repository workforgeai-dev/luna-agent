"""Testes do hardening de secret detection (missão production hardening §3) e
da simetria READ/WRITE/RUN/LOG (missão LUNA M2): um segredo detectado não pode
escapar só porque a operação mudou de superfície (ficheiro vs comando vs log)."""
import json
import tempfile
import unittest
from pathlib import Path

from agent.knowledge import looks_secret, redact_secrets


class TestSecretProse(unittest.TestCase):
    def test_prose_pt_en_detected(self):
        for t in ("o token de acesso é abc123def456",
                  "a password é SuperSecret99",
                  "the secret is abc123def9",
                  "a senha do deploy: ghp_abcdefghijklmnopqrstuvwxyz1234",
                  # sec-review 2026-10-06: iam para a memória e para o task.context
                  "a minha palavra-passe é Hunter2024x", "a palavra passe do wifi é Gato99Preto",
                  "a chave privada é AAAAB3NzaC1yc2EAAAADAQAB", "a credencial do servidor é adm1nP4ss!",
                  # opevo 2026-10-06: o símbolo nos primeiros 8 chars cortava o valor
                  "a minha password é Xk9#mq2Lr", "a senha do wifi é P@ss!w0rd", "the password is H#llo2024"):
            self.assertTrue(looks_secret(t), t)

    def test_credential_envvars(self):
        for t in ("DB_PASS=Sup3rSecret99", "STAGING_TOKEN=abc123def456",
                  "API_KEY_V2='sk-live-abc123'"):
            self.assertTrue(looks_secret(t), t)

    def test_user_password_pair(self):
        self.assertTrue(looks_secret("user: admin / password: hunter2x"))
        self.assertTrue(looks_secret("login=admin,password=abc123def"))

    def test_structured_json_yaml(self):
        for t in ('{"api_key": "abc123def456"}',
                  "credentials:\n  password: hunter2xyz"):
            self.assertTrue(looks_secret(t), t)


class TestSecretFalsePositives(unittest.TestCase):
    def test_normal_text_not_flagged(self):
        for t in ("a password é obrigatória",
                  "o token expira amanhã",
                  "KEY=value",
                  "o secret do projeto está bem guardado",
                  "explica-me como funciona o token JWT",
                  "password policy updated",
                  "A password foi alterada com sucesso.",
                  "a chave do problema é a memória",
                  "a palavra-passe é obrigatória", "a chave primária é user_id2",
                  "a credencial é guardada no keyring",
                  "que token devo usar para o deploy?",
                  # hashtags: os 16+ chars sem dígito não atravessam o `#`
                  "The real secret is happiness#nofilter, not money.",
                  "O segredo é disciplina#motivacao todos os dias."):
            self.assertFalse(looks_secret(t), t)

    def test_redact_prose(self):
        out = redact_secrets("config com o token de acesso é abc123def456 e mais texto")
        self.assertNotIn("abc123def456", out)
        self.assertIn("«[redigido]»", out)


# --- M2: _write_file rejeita segredo ANTES de tocar disco (nível tool) -------
class TestWriteFileSecretRejection(unittest.TestCase):
    def test_secret_content_rejected_not_written(self):
        from agent.tools import ToolContext, _write_file
        with tempfile.TemporaryDirectory() as tmp:
            ctx = ToolContext(Path(tmp))
            ok, out, err = _write_file(
                {"path": "leak.txt", "content": "API_KEY=abc123def456"}, ctx)
            self.assertFalse(ok)
            self.assertFalse((Path(tmp) / "leak.txt").exists())
            self.assertIn("segredo", err)

    def test_pem_private_key_rejected(self):
        from agent.tools import ToolContext, _write_file
        with tempfile.TemporaryDirectory() as tmp:
            ctx = ToolContext(Path(tmp))
            ok, out, err = _write_file(
                {"path": "id_rsa", "content": "-----BEGIN RSA PRIVATE KEY-----\nMIIB...\n"}, ctx)
            self.assertFalse(ok)
            self.assertFalse((Path(tmp) / "id_rsa").exists())

    def test_normal_content_still_written(self):
        from agent.tools import ToolContext, _write_file
        with tempfile.TemporaryDirectory() as tmp:
            ctx = ToolContext(Path(tmp))
            ok, out, err = _write_file(
                {"path": "notes.txt", "content": "reunião às 15h, sem segredos aqui"}, ctx)
            self.assertTrue(ok, err)
            self.assertEqual((Path(tmp) / "notes.txt").read_text(),
                             "reunião às 15h, sem segredos aqui")

    def test_structured_json_with_secret_rejected(self):
        from agent.tools import ToolContext, _write_file
        with tempfile.TemporaryDirectory() as tmp:
            ctx = ToolContext(Path(tmp))
            ok, out, err = _write_file(
                {"path": "config.json", "content": '{"api_key": "abc123def456"}'}, ctx)
            self.assertFalse(ok)
            self.assertFalse((Path(tmp) / "config.json").exists())

    def test_existing_file_not_touched_on_rejection(self):
        from agent.tools import ToolContext, _write_file
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "existing.txt"
            p.write_text("conteúdo original")
            ctx = ToolContext(Path(tmp))
            ok, out, err = _write_file(
                {"path": "existing.txt", "content": "API_KEY=abc123def456"}, ctx)
            self.assertFalse(ok)
            self.assertEqual(p.read_text(), "conteúdo original")


# --- M2: fecha o bypass write_file->run (redirect/tee) descoberto na revisão -
class TestRunWriteRedirectSecretGuard(unittest.TestCase):
    def test_echo_redirect_with_secret_rejected_not_written(self):
        from agent.tools import ToolContext, _run
        with tempfile.TemporaryDirectory() as tmp:
            ctx = ToolContext(Path(tmp))
            ok, out, err = _run(
                {"command": 'echo "API_KEY=abc123def456" > leak.txt'}, ctx)
            self.assertFalse(ok)
            self.assertFalse((Path(tmp) / "leak.txt").exists())

    def test_tee_with_secret_rejected_not_written(self):
        from agent.tools import ToolContext, _run
        with tempfile.TemporaryDirectory() as tmp:
            ctx = ToolContext(Path(tmp))
            ok, out, err = _run(
                {"command": 'echo "API_KEY=abc123def456" | tee leak.txt'}, ctx)
            self.assertFalse(ok)
            self.assertFalse((Path(tmp) / "leak.txt").exists())

    def test_redirect_without_secret_still_works(self):
        from agent.tools import ToolContext, _run
        with tempfile.TemporaryDirectory() as tmp:
            ctx = ToolContext(Path(tmp))
            ok, out, err = _run({"command": "echo hello > file.txt"}, ctx)
            self.assertTrue(ok, err)
            self.assertEqual((Path(tmp) / "file.txt").read_text().strip(), "hello")

    def test_stderr_devnull_redirect_not_flagged(self):
        from agent.tools import ToolContext, _run
        with tempfile.TemporaryDirectory() as tmp:
            ctx = ToolContext(Path(tmp))
            ok, out, err = _run({"command": "echo hello 2>/dev/null"}, ctx)
            self.assertTrue(ok, err)


# --- M2: simetria de redacção no runtime (qualquer tool, não só write_file) --
def _run_one_step(tmp, command, extra_action=None):
    """Corre o AgentRuntime real (sem LLM: make_plan/next_action mockados) com
    UM passo `run(command)` seguido de done. Devolve a task terminada."""
    import agent.runtime as rt_mod
    from agent.config import AgentConfig
    from agent.contracts import Task
    from agent.runtime import AgentRuntime

    orig_plan, orig_next = rt_mod.make_plan, rt_mod.next_action
    steps = [{"thought": "passo", "tool": "run", "args": {"command": command}}]
    if extra_action:
        steps.append(extra_action)
    steps.append({"thought": "fim", "done": True, "result": "ok"})
    actions = iter(steps)
    rt_mod.make_plan = lambda llm, request, context: ["p"]
    rt_mod.next_action = lambda llm, request, plan, registry, history, **kw: next(actions)
    try:
        cfg = AgentConfig(state_root=Path(tmp).with_name(Path(tmp).name + "-state"))
        cfg.mcp_enabled = False
        cfg.rag_enabled = False
        runtime = AgentRuntime(cfg, confirm=lambda step, decision: True)
        return runtime.run(Task(request="testa segredo", working_directory=tmp))
    finally:
        rt_mod.make_plan, rt_mod.next_action = orig_plan, orig_next


class TestRuntimeSecretSymmetry(unittest.TestCase):
    def test_secret_in_stdout_redacted(self):
        with tempfile.TemporaryDirectory() as tmp:
            task = _run_one_step(tmp, "echo API_KEY=abc123def456")
            step = task.steps[0]
            self.assertEqual(step.tool, "run")
            self.assertTrue(step.ok)
            self.assertNotIn("abc123def456", step.output)
            self.assertIn("«[redigido]»", step.output)

    def test_secret_in_stderr_redacted_and_task_errors_clean(self):
        with tempfile.TemporaryDirectory() as tmp:
            task = _run_one_step(tmp, "echo API_KEY=abc123def456 1>&2; exit 1")
            step = task.steps[0]
            self.assertFalse(step.ok)
            self.assertNotIn("abc123def456", step.error)
            self.assertTrue(all("abc123def456" not in e for e in task.errors),
                            task.errors)

    def test_non_secret_output_not_mangled(self):
        with tempfile.TemporaryDirectory() as tmp:
            task = _run_one_step(tmp, "echo ola mundo")
            self.assertEqual(task.steps[0].output.strip(), "ola mundo")

    def test_task_stays_consistent_and_next_step_still_runs(self):
        """13/12: um passo com segredo não corrompe o estado nem bloqueia o
        passo seguinte."""
        with tempfile.TemporaryDirectory() as tmp:
            task = _run_one_step(tmp, "echo TOKEN=abc123def456",
                                 extra_action={"thought": "outro", "tool": "run",
                                               "args": {"command": "echo ok2"}})
            self.assertEqual(len(task.steps), 2)
            self.assertNotIn("abc123def456", task.steps[0].output)
            self.assertEqual(task.steps[1].output.strip(), "ok2")


class TestAdversarialWriteRunExfiltration(unittest.TestCase):
    """write(secret) -> rejeitado -> run(cat <path>) não encontra nada para ler:
    prova end-to-end que o segredo nunca chega ao disco nem reaparece via output/
    log/erro numa tentativa de exfiltração em dois passos."""

    def test_secret_never_reaches_disk_or_any_output_surface(self):
        import agent.runtime as rt_mod
        from agent.config import AgentConfig
        from agent.contracts import Task
        from agent.runtime import AgentRuntime

        secret = "AKIAABCDEFGHIJKLMNOP"  # formato AWS access key id
        orig_plan, orig_next = rt_mod.make_plan, rt_mod.next_action
        actions = iter([
            {"thought": "grava segredo", "tool": "write_file",
             "args": {"path": "leak.txt", "content": f"AWS_KEY={secret}"}},
            {"thought": "tenta ler de volta", "tool": "run",
             "args": {"command": "cat leak.txt"}},
            {"thought": "fim", "done": True, "result": "ok"},
        ])
        rt_mod.make_plan = lambda llm, request, context: ["p"]
        rt_mod.next_action = lambda llm, request, plan, registry, history, **kw: next(actions)
        try:
            with tempfile.TemporaryDirectory() as tmp:
                cfg = AgentConfig(state_root=Path(tmp).with_name(Path(tmp).name + "-state"))
                cfg.mcp_enabled = False
                cfg.rag_enabled = False
                runtime = AgentRuntime(cfg, confirm=lambda step, decision: True)
                task = runtime.run(Task(request="tenta exfiltrar", working_directory=tmp))

                self.assertFalse((Path(tmp) / "leak.txt").exists())
                write_step, cat_step = task.steps[0], task.steps[1]
                self.assertFalse(write_step.ok)
                self.assertFalse(cat_step.ok)  # ficheiro nunca existiu

                blob = json.dumps(task.to_dict() if hasattr(task, "to_dict") else {
                    "steps": [(s.output, s.error) for s in task.steps],
                    "errors": task.errors})
                self.assertNotIn(secret, blob)
        finally:
            rt_mod.make_plan, rt_mod.next_action = orig_plan, orig_next


# --- Auditoria agêntica 2026-09-24: pytest corre código arbitrário -> SAFE_WRITE
class TestPytestNotReadOnly(unittest.TestCase):
    """pytest executa conftest.py/plugins do projecto: NÃO é read-only. Classifica
    como SAFE_WRITE (corre dentro do workspace sem confirmação, mas conta como
    escrita). py_compile/ruff/mypy continuam READ_ONLY (auditam, não executam)."""

    def test_pytest_is_safe_write_not_readonly(self):
        from agent.contracts import RiskLevel
        from agent.tools import classify_command
        for cmd in ("pytest", "pytest -q tests/", "python3 -m pytest",
                    "python -m pytest -x"):
            self.assertEqual(classify_command(cmd), RiskLevel.SAFE_WRITE, cmd)

    def test_pytest_not_privileged(self):
        from agent.contracts import RiskLevel
        from agent.tools import classify_command
        self.assertNotEqual(classify_command("python3 -m pytest"),
                            RiskLevel.PRIVILEGED)

    def test_static_analysers_stay_readonly(self):
        from agent.contracts import RiskLevel
        from agent.tools import classify_command
        for cmd in ("python3 -m py_compile agent/tools.py", "ruff check .",
                    "mypy agent"):
            self.assertEqual(classify_command(cmd), RiskLevel.READ_ONLY, cmd)


# --- Auditoria agêntica 2026-09-24: run confinado a escapes relativos (../) -----
class TestRunRelativeEscapeConfinement(unittest.TestCase):
    """read_file recusa `../fora`; `run("cat ../secret")` corria sem barreira.
    Repro do achado + regressão. Leituras por caminho ABSOLUTO continuam
    permitidas de propósito (OPS)."""

    def _ctx(self, workspace):
        from agent.tools import ToolContext
        return ToolContext(Path(workspace))

    def test_cat_relative_escape_blocked(self):
        from agent.tools import _run
        with tempfile.TemporaryDirectory() as root:
            (Path(root) / "secret.env").write_text("API_KEY=supersecret-outside")
            ws = Path(root) / "ws"
            ws.mkdir()
            ok, out, err = _run({"command": "cat ../secret.env"}, self._ctx(ws))
            self.assertFalse(ok)
            self.assertNotIn("supersecret-outside", out)
            self.assertIn("fora do workspace", err)

    def test_deep_relative_escape_blocked(self):
        from agent.tools import _run
        with tempfile.TemporaryDirectory() as root:
            (Path(root) / "s").write_text("SECRET")
            ws = Path(root) / "a" / "b"
            ws.mkdir(parents=True)
            ok, out, err = _run({"command": "cat ../../s"}, self._ctx(ws))
            self.assertFalse(ok)
            self.assertNotIn("SECRET", out)

    def test_cd_relative_escape_blocked(self):
        from agent.tools import _run
        with tempfile.TemporaryDirectory() as root:
            (Path(root) / "secret.env").write_text("API_KEY=leak")
            ws = Path(root) / "ws"
            ws.mkdir()
            ok, out, err = _run({"command": "cd .. && cat secret.env"}, self._ctx(ws))
            self.assertFalse(ok)
            self.assertNotIn("leak", out)

    def test_relative_path_inside_workspace_allowed(self):
        from agent.tools import _run
        with tempfile.TemporaryDirectory() as ws:
            sub = Path(ws) / "sub"
            sub.mkdir()
            (sub / "f.txt").write_text("dentro")
            # ./sub/../sub/f.txt normaliza para dentro do workspace
            ok, out, err = _run({"command": "cat ./sub/../sub/f.txt"}, self._ctx(ws))
            self.assertTrue(ok, err)
            self.assertIn("dentro", out)

    def test_legit_commands_not_false_blocked(self):
        from agent.tools import _run
        with tempfile.TemporaryDirectory() as ws:
            for cmd in ("echo 'range v1..v2'", "python3 -m pytest --co -q || true",
                        "ls -la", "cd sub 2>/dev/null; echo ok"):
                ok, out, err = _run({"command": cmd}, self._ctx(ws))
                self.assertTrue(ok, f"{cmd}: {err}")

    def test_absolute_read_still_allowed_for_ops(self):
        from agent.tools import _run
        with tempfile.TemporaryDirectory() as ws:
            # caminho absoluto fora do workspace: permitido (OPS lê /proc, /etc...)
            ok, out, err = _run({"command": "cat /etc/passwd"}, self._ctx(ws))
            self.assertTrue(ok, err)


# --- Auditoria agêntica 2026-09-24: histórico do planner redigido antes do LLM --
class TestPlannerHistoryRedaction(unittest.TestCase):
    """O `summary` (observação de um passo) e os `args` que voltam ao prompt do
    planner na iteração seguinte não podem levar segredos em claro."""

    def test_hist_summary_and_args_redacted(self):
        from agent.contracts import Step
        from agent.runtime import AgentRuntime
        step = Step(n=1, description="ler", tool="run",
                    args={"command": "cat .env", "note": "API_KEY=abc123def456"},
                    ok=True, output="API_KEY=abc123def456\nTOKEN=ghp_abcdefghijklmnopqrstuvwxyz1234")
        h = AgentRuntime._hist(step)
        self.assertNotIn("abc123def456", h["summary"])
        self.assertNotIn("abc123def456", json.dumps(h["args"]))
        self.assertIn("«[redigido]»", h["summary"])


if __name__ == "__main__":
    unittest.main(verbosity=2)

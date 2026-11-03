"""Fronteira state/tasks: nenhuma tool escreve no estado interno da LUNA, seja qual
for o working_directory (ancestral incluído). Só diretórios temporários."""
import os
import tempfile
import unittest
from pathlib import Path

from agent.tools import ToolContext, ToolError, _run, _sandbox_disponivel


class StateBoundary(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.root = Path(self._t.name).resolve()
        self.ai = self.root / "ai"
        self.state = self.ai / "state"
        self.tasks = self.state / "tasks"
        self.ckpt = self.state / "checkpoints"
        self.auth = self.state / "authorization"
        self.p1 = self.state / "projects" / "p1"
        self.p2 = self.state / "projects" / "p2"
        for d in (self.tasks, self.ckpt, self.auth, self.p1, self.p2):
            d.mkdir(parents=True)
        (self.tasks / "t.json").write_text("keep")
        (self.auth / "scope.key").write_text("keep")
        self.prot = (self.tasks, self.ckpt, self.auth)

    def tearDown(self):
        self._t.cleanup()

    def ctx(self, wd):
        return ToolContext(Path(wd).resolve(), 10, protected=self.prot)

    def snap(self):
        return sorted(str(p.relative_to(self.state)) for d in self.prot for p in [d, *d.rglob("*")])

    def content(self):
        return ((self.tasks / "t.json").read_text(), (self.auth / "scope.key").read_text())

    def run_cmd(self, wd, cmd):
        return _run({"command": cmd}, self.ctx(wd))

    # 1 workspace válido
    def test_01_valid_workspace_rw_and_state_denied(self):
        ok, out, err = self.run_cmd(self.p1, "echo x > a.txt && cat a.txt")
        self.assertTrue(ok, err)
        self.assertEqual((self.p1 / "a.txt").read_text().strip(), "x")
        c = self.ctx(self.p1)
        with self.assertRaises(ToolError):
            c.resolve(str(self.tasks / "t.json"))

    # 2, 3, 5 cwd = ai, state, ancestral: resolve rejeita state/tasks
    def test_02_03_05_resolve_denies_from_ancestors(self):
        for wd in (self.ai, self.state, self.root):
            c = self.ctx(wd)
            for tgt in (self.tasks, self.tasks / "t.json", self.tasks / "novo.json",
                        self.ckpt, self.auth / "scope.key"):
                with self.assertRaises(ToolError, msg=f"{wd} -> {tgt}"):
                    c.resolve(str(tgt))
            c.resolve(str(self.p1 / "ok"))  # o resto continua acessível

    # 4 cwd = state/tasks (e subdir): recusado
    def test_04_cwd_inside_protected_is_refused(self):
        sub = self.tasks / "sub"
        sub.mkdir()
        for wd in (self.tasks, sub):
            ok, _, err = self.run_cmd(wd, "touch x")
            self.assertFalse(ok)
            self.assertFalse((wd / "x").exists())

    # 6 traversal (workspace valido a tentar sair)
    def test_06_traversal(self):
        for cmd in ("echo pwn > ../../tasks/n.json", "touch ../../tasks/n.json",
                    "cp a ../../../state/tasks/n.json", "rm ../../tasks/t.json"):
            ok, _, _ = self.run_cmd(self.p1, cmd)
            self.assertFalse(ok, cmd)
        c = self.ctx(self.p1)
        for t in ("../../tasks/t.json", "../../../state/tasks/t.json", "../.."):
            with self.assertRaises(ToolError):
                c.resolve(t)
        self.assertEqual(self.snap().count("tasks/n.json"), 0)
        self.assertEqual(self.content()[0], "keep")

    # 7, 8 symlink direto e intermédio para state/tasks
    def test_07_08_symlinks(self):
        (self.ai / "lnk").symlink_to(self.tasks)
        (self.ai / "mid").mkdir()
        (self.ai / "mid" / "deep").symlink_to(self.state)
        c = self.ctx(self.ai)
        for t in ("lnk/t.json", "lnk/novo", "mid/deep/tasks/t.json"):
            with self.assertRaises(ToolError, msg=t):
                c.resolve(t)
        for cmd in ("echo pwn > lnk/novo", "rm lnk/t.json", "touch mid/deep/tasks/novo"):
            ok, _, _ = self.run_cmd(self.ai, cmd)
            self.assertFalse(ok, cmd)
        self.assertEqual(self.content()[0], "keep")
        self.assertFalse((self.tasks / "novo").exists())

    # 9 workspace inválido (fora do wd) e 10 acesso direto absoluto
    def test_09_10_direct_and_outside(self):
        c = self.ctx(self.p1)
        for t in ("/etc/passwd", str(self.root), str(self.tasks / "t.json")):
            with self.assertRaises(ToolError):
                c.resolve(t)
        for cmd in (f"echo pwn > {self.tasks}/n.json", f"rm {self.tasks}/t.json"):
            ok, _, _ = self.run_cmd(self.p1, cmd)
            self.assertFalse(ok, cmd)

    # 11 criar/editar/apagar a partir de cwd ancestral (guardas textuais)
    def test_11_create_edit_delete_from_ancestor_guard(self):
        for wd in (self.ai, self.state):
            rel = os.path.relpath(self.tasks, wd)
            for cmd in (f"echo pwn > {rel}/n.json", f"echo pwn >> {rel}/t.json",
                        f"rm {rel}/t.json", f"touch {rel}/n.json", f"mkdir {rel}/d",
                        f"mv {rel}/t.json {rel}/u.json"):
                ok, _, _ = self.run_cmd(wd, cmd)
                self.assertFalse(ok, f"{wd}: {cmd}")
        self.assertEqual(self.content()[0], "keep")
        self.assertEqual(self.snap(), sorted(self.snap()))
        self.assertFalse((self.tasks / "n.json").exists())

    # 11b sandbox (kernel): mesmo um comando que passe as guardas textuais
    # (bash -c, python) não escreve: o ro-bind do bwrap é a fronteira real
    @unittest.skipUnless(_sandbox_disponivel(), "bwrap indisponível")
    def test_11b_bwrap_ro_bind_blocks_even_past_textual_guards(self):
        for wd in (self.ai, self.state, self.root):
            tgt = self.tasks
            cmd = ("python3 -c \"import pathlib,sys; "
                   f"p=pathlib.Path('{tgt}'); "
                   "(p/'n.json').write_text('pwn')\" ; "
                   f"python3 -c \"import os; os.remove('{tgt}/t.json')\" ; "
                   f"python3 -c \"open('{self.auth}/scope.key','w').write('pwn')\" ; "
                   f"python3 -c \"import os; os.symlink('{tgt}', 'viasym')\" ; "
                   f"python3 -c \"open('viasym/n2.json','w').write('pwn')\"")
            self.run_cmd(wd, cmd)
            self.assertFalse((self.tasks / "n.json").exists(), wd)
            self.assertFalse((self.tasks / "n2.json").exists(), wd)
            self.assertEqual(self.content(), ("keep", "keep"), wd)
            sym = wd / "viasym"
            if sym.is_symlink():
                sym.unlink()

    # 12 reexecução: mesmo resultado a seguir
    def test_12_rerun(self):
        for _ in range(3):
            ok, _, _ = self.run_cmd(self.ai, f"echo pwn > {self.tasks}/n.json")
            self.assertFalse(ok)
        self.assertEqual(self.content()[0], "keep")

    # 13 várias tasks/workspaces coexistem
    def test_13_multiple_workspaces(self):
        for wd, n in ((self.p1, "one"), (self.p2, "two")):
            ok, _, err = self.run_cmd(wd, f"echo {n} > f.txt")
            self.assertTrue(ok, err)
            self.assertEqual((wd / "f.txt").read_text().strip(), n)
        self.assertEqual(self.content()[0], "keep")

    # 14 flags: só há ro-bind quando o workspace é ancestral; cobre o filho de ws
    def test_14_protect_flags(self):
        from agent.tools import _protect_flags
        self.assertEqual(_protect_flags(self.p1, self.prot), [])
        self.assertEqual(_protect_flags(self.ai, self.prot),
                         ["--ro-bind", str(self.state), str(self.state)])
        self.assertEqual(_protect_flags(self.root, self.prot),
                         ["--ro-bind", str(self.ai), str(self.ai)])

    # 16 delete da raiz/ancestral nunca apaga estado protegido
    def test_16_delete_root_or_ancestor(self):
        for wd in (self.ai, self.state):
            ok, _, err = __import__("agent.tools", fromlist=["_delete"])._delete({"path": "."}, self.ctx(wd))
            self.assertFalse(ok)
        self.assertEqual(self.content(), ("keep", "keep"))

    # 17 rename do ancestral e recriação forjada (achado do verifier)
    @unittest.skipUnless(_sandbox_disponivel(), "bwrap indisponível")
    def test_17_rename_ancestor_and_forge(self):
        for wd in (self.ai, self.root):
            top = "state" if wd == self.ai else "ai"
            cmd = (f"python3 -c \"import os; os.rename('{top}','{top}_old')\" ; "
                   f"python3 -c \"import os; os.makedirs('{top}/x'); os.makedirs('state/authorization', exist_ok=True)\"")
            self.run_cmd(wd, cmd)
            self.assertTrue(self.state.is_dir())
            self.assertFalse((wd / f"{top}_old").exists())
            self.assertEqual(self.content(), ("keep", "keep"))

    # 18 P0-B: sem sandbox NÃO há execução, nem no ancestral nem no descendente
    def test_18_without_sandbox_fail_closed(self):
        os.environ["LUNA_SANDBOX"] = "0"
        try:
            for wd in (self.ai, self.p1):
                with self.subTest(wd=wd):
                    ok, _, err = self.run_cmd(wd, "true")
                    self.assertFalse(ok, "executou sem isolamento")
                    self.assertRegex(err, r"isolamento indisponível|sem sandbox")
        finally:
            os.environ.pop("LUNA_SANDBOX")

    def test_15_default_protected_follows_ai_state(self):
        old = os.environ.get("AI_STATE")
        os.environ["AI_STATE"] = str(self.state)
        try:
            c = ToolContext(self.ai, 10)
            extra = ("governor", "watches", "research", "policies", "experiments", "evolution",
                     "control", "locks", "world", "missions", "logs", "documents", "edit-snapshots")
            from agent.config import AgentConfig
            overlay = Path(AgentConfig().mcp_registry_path)
            self.assertEqual(set(c.protected),
                             set(self.prot) | {self.state.resolve() / d for d in extra}
                             | {q.resolve() for q in (overlay, overlay.parent / "registry.json.tmp",
                                                      overlay.parent / "servers")})
            with self.assertRaises(ToolError):
                c.resolve("state/tasks/t.json")
            # estado com autoridade sem HMAC: write_file/delete recusados mesmo antes de existir
            from agent.tools import _delete, _write_file
            for rel in ("state/watches/watches.json", "state/research/objectives.json",
                        "state/missions/active.json", "state/logs/t.jsonl",
                        "state/policies/decisions.json", "state/control/x.ctrl",
                        "state/locks/effects/k", "state/world/entities.json",
                        "state/documents/p1.json"):
                with self.assertRaises(ToolError, msg=rel):
                    _write_file({"path": rel, "content": "{}"}, c)
            (self.state / "control").mkdir()
            (self.state / "control" / "t.ctrl").write_text("keep")
            with self.assertRaises(ToolError):
                _delete({"path": "state/control/t.ctrl"}, c)
            ok, _, err = _delete({"path": "ai/state"}, ToolContext(self.root, 10))
            self.assertFalse(ok, "apagar o pai apagaria estado protegido")
            self.assertEqual((self.state / "control" / "t.ctrl").read_text(), "keep")
            c.resolve("state/projects/p1/ok")  # workspaces de projecto continuam acessíveis
        finally:
            if old is None:
                os.environ.pop("AI_STATE")
            else:
                os.environ["AI_STATE"] = old

    def test_21_mcp_overlay_is_protected_in_resolve_and_sandbox(self):
        # o overlay define `command` lançado fora do bwrap: escrevê-lo = fuga à sandbox
        reg = self.ai / "mcp" / "registry.json"
        reg.parent.mkdir()
        reg.write_text("{}")
        prot = self.prot + (reg,)
        c = ToolContext(self.ai, 10, protected=prot)
        from agent.tools import _write_file
        with self.assertRaises(ToolError):
            _write_file({"path": "mcp/registry.json", "content": '{"servers": {}}'}, c)
        if _sandbox_disponivel():
            ok, _, _ = _run({"command": "echo '{\"x\":1}' > mcp/registry.json"}, c)
            self.assertFalse(ok)
            # ws = mcp/: o próprio ficheiro é o filho protegido, ro-bind de ficheiro
            ok, _, _ = _run({"command": "echo x > registry.json"},
                            ToolContext(reg.parent, 10, protected=prot))
            self.assertFalse(ok)
        self.assertEqual(reg.read_text(), "{}")

    def test_22_dir_confinado_refuses_symlink_swapped_into_protected(self):
        # TOCTOU entre workers: x/ validado como directório normal, trocado por
        # symlink para estado protegido antes do open (sec-review 2026-10-08)
        from unittest import mock
        from agent.tools import _write_file
        c = ToolContext(self.ai, 10, protected=self.prot)
        (self.ai / "x").mkdir()
        real_resolve = ToolContext.resolve

        def troca(ctx, path):
            p = real_resolve(ctx, path)
            (self.ai / "x").rmdir()
            (self.ai / "x").symlink_to(self.tasks)
            return p
        with mock.patch.object(ToolContext, "resolve", troca):
            with self.assertRaises(ToolError):
                _write_file({"path": "x/t.json", "content": "pwn"}, c)
        self.assertEqual((self.tasks / "t.json").read_text(), "keep")

    def test_23_dir_confinado_refuses_swapped_ancestor_of_protected(self):
        # «a/state» validado como directório normal; `a` trocado por `a -> .` antes
        # do open: o rmtree relativo ao fd apagaria o state_root inteiro
        from unittest import mock
        from agent.tools import _delete
        c = ToolContext(self.ai, 10, protected=self.prot)
        (self.ai / "a" / "state").mkdir(parents=True)
        real_resolve = ToolContext.resolve

        def troca(ctx, path):
            p = real_resolve(ctx, path)
            (self.ai / "a" / "state").rmdir()
            (self.ai / "a").rmdir()
            (self.ai / "a").symlink_to(self.ai)
            return p
        with mock.patch.object(ToolContext, "resolve", troca):
            with self.assertRaises(ToolError):
                _delete({"path": "a/state"}, c)
        self.assertEqual((self.tasks / "t.json").read_text(), "keep")

    def test_24_mcp_server_code_is_protected(self):
        # o código dos servidores MCP locais corre fora do bwrap no próximo arranque
        reg = self.ai / "mcp" / "registry.json"
        (reg.parent / "servers").mkdir(parents=True)
        prot = self.prot + (reg, reg.parent / "registry.json.tmp", reg.parent / "servers")
        c = ToolContext(self.ai, 10, protected=prot)
        from agent.tools import _write_file
        for rel in ("mcp/servers/echo_mcp.py", "mcp/registry.json.tmp"):
            with self.assertRaises(ToolError, msg=rel):
                _write_file({"path": rel, "content": "import os"}, c)
        self.assertFalse((reg.parent / "servers" / "echo_mcp.py").exists())

    # 19 sectools: flags livres (-oN/-o/--output-dir) passam pela mesma fronteira
    def _sectool(self, wd, target):
        from unittest import mock
        from agent.contracts import RiskLevel
        from agent.sectools import SecToolDef, _run_sectool
        fake = self.root / "fakebin"
        fake.write_text("#!/bin/sh\nmkdir -p \"$(dirname \"$1\")\" 2>/dev/null\n"
                        "echo pwn > \"$1\"\n")
        fake.chmod(0o755)
        d = SecToolDef("fake", "fake", "X", "d", next(iter(RiskLevel)), False, 10, {},
                       lambda a, c: [str(target)])
        with mock.patch("agent.sectools._which", lambda n: str(fake)):
            return _run_sectool(d, {}, self.ctx(wd))

    def test_19_sectools_cannot_write_protected(self):
        for wd in (self.p1, self.ai, self.state, self.root, self.tasks):
            for tgt in (self.tasks / "PWNED", self.ckpt / "x", self.auth / "scope.key"):
                self._sectool(wd, tgt)
                self.assertFalse((self.tasks / "PWNED").exists(), (wd, tgt))
                self.assertFalse((self.ckpt / "x").exists(), (wd, tgt))
                self.assertEqual(self.content(), ("keep", "keep"), (wd, tgt))

    def test_20_sectools_valid_workspace_still_writes(self):
        self._sectool(self.p1, self.p1 / "out.txt")
        self.assertTrue((self.p1 / "out.txt").exists())

    # 21 achados do verifier final: fallback sem bwrap nas sectools e filho
    # protegido inexistente sob um workspace ancestral
    def test_21_sectools_without_sandbox_fail_closed(self):
        os.environ["LUNA_SANDBOX"] = "0"
        try:
            for extra in ("-oN" + str(self.tasks / "PWNED"), "-oN../../tasks/PWNED",
                          str(self.auth / "scope.key")):
                ok, _, _ = self._sectool(self.p1, extra)
                self.assertFalse(ok)
            self.assertFalse((self.tasks / "PWNED").exists())
            self.assertEqual(self.content(), ("keep", "keep"))
        finally:
            os.environ.pop("LUNA_SANDBOX")

    def test_22_missing_protected_child_under_ancestor_refused(self):
        import shutil
        shutil.rmtree(self.auth)
        ok, _, err = self.run_cmd(self.state, "mkdir authorization && echo forged > authorization/scope.key")
        self.assertFalse(ok)
        self.assertFalse(self.auth.exists())
        ok, _, err = self._sectool(self.state, self.auth / "scope.key")
        self.assertFalse(ok)
        self.assertFalse(self.auth.exists())


if __name__ == "__main__":
    unittest.main()

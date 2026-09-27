"""Smoke real 2026-09-24: `ai --project X "pergunta?"` segue o caminho de chat,
que ignorava --project/--cwd e recuperava memória/documentos do projecto do cwd."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import agent.context as context_mod
import agent.llm as llm_mod
from agent import cli


class _FakeProvider:
    seen = []

    def __init__(self, wd, **kw):
        _FakeProvider.seen.append((Path(wd), kw.get("project_id")))

    def gather(self, query=""):
        return {}


class _FakeLLM:
    def __init__(self, config):
        pass

    def set_model_overrides(self, overrides):
        pass

    def model_for(self, task):
        return ""

    def complete(self, messages, **kw):
        return "ok"


class TestChatHonoursProjectAndCwd(unittest.TestCase):
    def _run(self, argv):
        _FakeProvider.seen.clear()
        with tempfile.TemporaryDirectory() as state, \
                mock.patch.dict(os.environ, {"AI_STATE": state, "AI_RAG": "1"}), \
                mock.patch.object(context_mod, "ContextProvider", _FakeProvider), \
                mock.patch.object(llm_mod, "LLM", _FakeLLM):
            self.assertEqual(cli.main(argv), 0)
        return _FakeProvider.seen

    def test_project_flag_reaches_context(self):
        seen = self._run(["--project", "px", "o que é SSRF?"])
        self.assertEqual(seen[0][1], "px")

    def test_cwd_flag_reaches_context(self):
        with tempfile.TemporaryDirectory() as wd:
            seen = self._run(["--cwd", wd, "o que é SSRF?"])
            self.assertEqual(seen[0][0], Path(wd).resolve())

    def test_default_keeps_cwd_derived_project(self):
        seen = self._run(["o que é SSRF?"])
        self.assertEqual(seen[0], (Path.cwd(), ""))


if __name__ == "__main__":
    unittest.main()

"""M-A — bridge capability→tool (agent/sectools.py).

O que estes testes fixam como invariante:
1. RISCO DECLARADO por efeito real: falar à rede é EXTERNAL (confirma no
   STANDARD), analisar ficheiro local é READ_ONLY, crack local é SAFE_WRITE —
   a decisão é sempre do PolicyEngine; o registo nunca a atalha.
2. AUSENTE = NÃO REGISTADO (nunca erro a meio de task) — e o registo nunca
   sobrescreve uma tool existente (o core manda).
3. argv directo SEM shell; caminhos de ficheiros confinados ao workspace
   (fuga = ToolError); wordlists/referências de sistema só são lidas.
4. Confinamento honesto de execução: REPLs interactivos e tools que exigem
   root NÃO são registadas — uma ToolSpec é one-shot com timeout.
5. Kill-switch AI_SECTOOLS=0 desliga todo o registo (decisão do operador).
6. Contrato ToolSpec: read_only ⟺ READ_ONLY; idempotent=True só em read-only.

Os testes de comportamento usam um binário FAKE (patch de _which) para serem
determinísticos em qualquer host; um teste de integração usa o `file` real.
"""
from __future__ import annotations

import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from agent.config import AgentConfig
from agent.contracts import Autonomy, RiskLevel
from agent.policy import PolicyEngine
from agent.runtime import AgentRuntime
from agent.sectools import _defs, register_sectools, sectool_status
from agent.tools import ToolContext, ToolSpec, build_registry, effective_risk

FAKE_BIN = """#!/usr/bin/env bash
echo "stdout da ferramenta fake: $*"
echo "linha de stderr" >&2
exit ${FAKE_EXIT:-0}
"""

FAKE_SLOW_BIN = """#!/usr/bin/env bash
sleep 5
echo "nunca chega"
"""


def _fake_which_factory(bin_dir: Path):
    def _fake_which(name: str):
        for cand in (bin_dir / name, bin_dir / f"{name}.sh"):
            if cand.is_file():
                return str(cand)
        return None
    return _fake_which


def _all_present_which(name: str):
    """_which que encontra TODOS os bins do catálogo (para testes de contrato
    que não dependem do host real)."""
    return f"/usr/bin/{name}"


def _register_all(reg):
    with mock.patch("agent.sectools._which", _all_present_which):
        return register_sectools(reg)


def _ctx(wd: Path, timeout: int = 10) -> ToolContext:
    return ToolContext(wd.resolve(), timeout)


class TestRegistration(unittest.TestCase):
    """Contrato do registo (determinístico via _which patchado)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.bin_dir = Path(self.tmp.name) / "bin"
        self.bin_dir.mkdir()
        fake = self.bin_dir / "nmap"
        fake.write_text(FAKE_BIN)
        fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
        reg = build_registry()
        with mock.patch("agent.sectools._which", _fake_which_factory(self.bin_dir)):
            self.registered = register_sectools(reg)
        self.reg = reg

    def tearDown(self):
        self.tmp.cleanup()

    def test_only_present_tools_registered(self):
        # só o nmap fake existe no bin_dir -> só toolspecs cujo bin == nmap
        expect = {d.name for d in _defs() if d.bin == "nmap"}
        self.assertEqual(set(self.registered), expect)
        self.assertIn("net_scan", self.reg)

    def test_never_overwrites_existing_tool(self):
        sentinel = ToolSpec("net_scan", "PLACEHOLDER DO CORE", RiskLevel.SAFE_WRITE,
                            False, lambda a, c: (True, "", ""))
        reg = {"net_scan": sentinel}
        with mock.patch("agent.sectools._which", _fake_which_factory(self.bin_dir)):
            registered = register_sectools(reg)
        self.assertNotIn("net_scan", registered)
        self.assertIs(reg["net_scan"], sentinel)

    def test_all_defs_covered_and_unique(self):
        names = [d.name for d in _defs()]
        self.assertEqual(len(names), len(set(names)), "nomes de sectool duplicados")
        bins = [d.bin for d in _defs()]
        self.assertEqual(len(bins), len(set(bins)), "bins duplicados no catálogo")

    def test_spec_contract_risk_readonly_idempotent(self):
        reg = build_registry()
        _register_all(reg)
        for d in _defs():
            spec = reg[d.name]
            self.assertEqual(spec.risk_level, d.risk_level, d.name)
            self.assertEqual(spec.read_only, d.risk_level == RiskLevel.READ_ONLY, d.name)
            if d.read_only:
                self.assertTrue(spec.idempotent, d.name)
            else:
                self.assertIsNot(spec.idempotent, True, d.name)

    def test_capability_in_description(self):
        reg = build_registry()
        _register_all(reg)
        for d in _defs():
            self.assertTrue(reg[d.name].description.startswith(f"[{d.capability}]"),
                            d.name)


class TestPolicySemantics(unittest.TestCase):
    """O PolicyEngine continua autoridade: risco por efeito, não por intenção."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.wd = Path(self.tmp.name)
        self.reg = build_registry()
        _register_all(self.reg)   # todas as 26, independente do host
        self.policy = PolicyEngine(allow_external=False)

    def tearDown(self):
        self.tmp.cleanup()

    def test_effective_risk_declared(self):
        self.assertEqual(effective_risk(self.reg["net_scan"], {}), RiskLevel.EXTERNAL)
        self.assertEqual(effective_risk(self.reg["yara_scan"], {}), RiskLevel.READ_ONLY)
        self.assertEqual(effective_risk(self.reg["hash_crack"], {}), RiskLevel.SAFE_WRITE)

    def test_standard_allows_readonly_and_confirms_external(self):
        ctx_args = {}
        d_out = self.policy.decide(self.reg["yara_scan"], ctx_args, Autonomy.STANDARD,
                                   wd=self.wd)
        self.assertEqual(d_out.decision.value, "ALLOW")
        d_net = self.policy.decide(self.reg["net_scan"], ctx_args, Autonomy.STANDARD,
                                   wd=self.wd)
        self.assertEqual(d_net.decision.value, "CONFIRM")

    def test_cautious_confirms_everything_non_readonly(self):
        d = self.policy.decide(self.reg["hash_crack"], {}, Autonomy.CAUTIOUS, wd=self.wd)
        self.assertEqual(d.decision.value, "CONFIRM")


class TestExecutionBehaviour(unittest.TestCase):
    """Execução real com binário fake: stdout/stderr, exits, timeout, fuga."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.wd = Path(self.tmp.name)
        self.bin_dir = self.wd / "fakebin"
        self.bin_dir.mkdir()
        fake = self.bin_dir / "faketool"
        fake.write_text(FAKE_BIN)
        fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
        slow = self.bin_dir / "slowtool"
        slow.write_text(FAKE_SLOW_BIN)
        slow.chmod(slow.stat().st_mode | stat.S_IEXEC)
        self.reg = build_registry()
        self.definitions = {d.name: d for d in _defs()}

    def tearDown(self):
        self.tmp.cleanup()

    def _run(self, name: str, args: dict, timeout: int = 10):
        d = self.definitions[name]
        from agent.sectools import _run_sectool
        with mock.patch("agent.sectools._which", _fake_which_factory(self.bin_dir)):
            return _run_sectool(d, args, _ctx(self.wd, timeout))

    def _register_fake(self, name: str, binname: str):
        """Registra uma tool do catálogo apontada ao binário fake."""
        d = self.definitions[name]
        d.bin = binname
        return d

    def test_ok_path_returns_stdout(self):
        d = self._register_fake("malware_scan", "faketool")
        ok, out, err = self._run("malware_scan", {"path": "10.0.0.1"})
        self.assertTrue(ok, err)
        self.assertIn("stdout da ferramenta fake", out)
        self.assertIn("10.0.0.1", out)

    def test_network_sectool_refused_by_default(self):
        self._register_fake("net_scan", "faketool")
        ok, out, err = self._run("net_scan", {"target": "10.0.0.1"})
        self.assertFalse(ok)
        self.assertIn("egress recusado", err)

    def test_unexpected_exit_is_failure_with_stderr(self):
        d = self._register_fake("malware_scan", "faketool")
        env = {**os.environ, "FAKE_EXIT": "2"}
        with mock.patch.dict(os.environ, env, clear=False):
            ok, out, err = self._run("malware_scan", {"path": "10.0.0.1"})
        self.assertFalse(ok)
        self.assertIn("linha de stderr", err)

    def test_expected_exit_note_surfaced(self):
        # clamscan: exit 1 = ameaças — sucesso do scan, nota prefixada
        self._register_fake("malware_scan", "faketool")
        env = {**os.environ, "FAKE_EXIT": "1"}
        with mock.patch.dict(os.environ, env, clear=False):
            ok, out, err = self._run("malware_scan", {"path": "qualquer"})
        self.assertTrue(ok, err)
        self.assertIn("AMEAÇAS DETECTADAS", out)

    def test_timeout_reported(self):
        self._register_fake("malware_scan", "slowtool")
        ok, out, err = self._run("malware_scan", {"path": "10.0.0.1"}, timeout=1)
        self.assertFalse(ok)
        self.assertIn("timeout", err)

    def test_missing_bin_is_honest_absence(self):
        d = self._register_fake("net_scan", "binario_inexistente")
        ok, out, err = self._run("net_scan", {"target": "10.0.0.1"})
        self.assertFalse(ok)
        self.assertIn("não instalado", err)

    def test_missing_required_arg(self):
        d = self._register_fake("malware_scan", "faketool")
        ok, out, err = self._run("malware_scan", {})
        self.assertFalse(ok)
        self.assertIn("path", err)

    def test_workspace_escape_blocked(self):
        # capture fora do workspace -> ToolError -> falha com mensagem clara
        self._register_fake("wifi_crack", "faketool")
        ok, out, err = self._run("wifi_crack", {"capture": "../fora.cap"})
        self.assertFalse(ok)
        self.assertIn("fora do projeto", err)

    def test_structured_emit(self):
        self._register_fake("malware_scan", "faketool")
        ctx = _ctx(self.wd)
        from agent.sectools import _run_sectool
        with mock.patch("agent.sectools._which", _fake_which_factory(self.bin_dir)):
            _run_sectool(self.definitions["malware_scan"], {"path": "h"}, ctx)
        emitted = ctx.take_structured()
        self.assertEqual(len(emitted), 1)
        self.assertEqual(emitted[0]["kind"], "sectool")
        self.assertEqual(emitted[0]["capability"], "MALWARE_ANALYSIS")

    def test_gobuster_invalid_mode(self):
        self._register_fake("dir_bruteforce", "faketool")
        ok, out, err = self._run("dir_bruteforce",
                                 {"mode": "nao_existe", "url": "http://x",
                                  "wordlist": "w.txt"})
        self.assertFalse(ok)
        self.assertIn("mode inválido", err)

    def test_extra_free_flags_accepted(self):
        self._register_fake("malware_scan", "faketool")
        ok, out, err = self._run("malware_scan", {"path": "h", "extra": ["-sV", "-p", "1-100"]})
        self.assertTrue(ok, err)
        self.assertIn("-sV", out)


class TestRuntimeIntegration(unittest.TestCase):
    """Integração no runtime real + kill-switch."""

    def _runtime(self, **env) -> AgentRuntime:
        with mock.patch.dict(os.environ, env, clear=False):
            return AgentRuntime(AgentConfig(), lambda *a, **k: True)

    def test_default_registration_respects_host(self):
        rt = self._runtime()
        for name in rt.sectools_registered:
            self.assertIn(name, rt.local_registry)
            self.assertIn("[", rt.local_registry[name].description)
        # o conjunto registado reflete o sistema REAL (coerência doctor/runtime)
        present, _missing = sectool_status()
        self.assertEqual(sorted(rt.sectools_registered),
                         sorted(p["name"] for p in present))

    def test_kill_switch(self):
        rt = self._runtime(AI_SECTOOLS="0")
        self.assertEqual(rt.sectools_registered, [])
        present, _ = sectool_status()
        for p in present:
            self.assertNotIn(p["name"], rt.local_registry)

    def test_integration_with_real_file_bin(self):
        # `file` existe em qualquer Linux razoável; se faltar, skip honesto
        import shutil
        if not shutil.which("file"):
            self.skipTest("file não instalado")
        rt = self._runtime()
        self.assertIn("file_id", rt.local_registry)
        spec = rt.local_registry["file_id"]
        with tempfile.TemporaryDirectory() as td:
            (Path(td) / "a.txt").write_text("conteúdo de teste")
            ok, out, err = spec.run({"path": "a.txt"}, _ctx(Path(td)))
        self.assertTrue(ok, err)
        self.assertIn("text", out.lower() or out)


if __name__ == "__main__":
    unittest.main()

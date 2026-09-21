"""Testes unitários das missões M22/M23 — agent/remote_worker.py e
agent/remote_media_tools.py. Nunca toca a rede real: subprocess.run é sempre
mockado. Testes que exercitam UM790 a sério vivem em
tests/benchmark_remote_worker.py (categoria B), correm à parte, nunca na
suite de regressão."""
from __future__ import annotations

import io
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from agent import remote_worker as rw
from agent.broker import Plan, remote_effective_placement
from agent import failure_intelligence as fi


def _ledger_writer_proc(ledger_str, idx):
    # nível de módulo (não local a um método de teste) — tem de ser picklable
    # para multiprocessing (spawn/forkserver não conseguem serializar closures).
    from agent import remote_worker as rw2
    rw2.mark_result_consumed(Path(ledger_str), job_id=f"{idx:016x}", nonce="b" * 32, worker_id="UM790")


def _worker(**over):
    base = dict(worker_id="UM790", ssh_alias="um790",
               expected_host_key_sha256="SHA256:AAAA", execution_classes=["MEDIA"],
               capabilities=["CONTENT-IMAGE"], protocol_version=1, remote_dir="~/media/sd.cpp",
               max_prompt_len=500, max_output_bytes=1024 * 1024, max_steps=50, enabled=True,
               expected_user="luna-media")
    base.update(over)
    return rw.WorkerConfig(**base)


def _compliant(**over):
    base = dict(compliant=True, actual_user="luna-media", actual_groups=["luna-media"],
               sudo_present=False, reasons=[])
    base.update(over)
    return rw.ComplianceResult(**base)


class _Proc:
    def __init__(self, returncode=0, stdout="", stderr=""):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


class TestWorkerConfigLoading(unittest.TestCase):
    def test_missing_file_returns_none(self):
        self.assertIsNone(rw.load_worker_config(Path("/nonexistent/registry.json"), "UM790"))

    def test_malformed_json_returns_none(self):
        with TemporaryDirectory() as d:
            p = Path(d) / "registry.json"
            p.write_text("{not json")
            self.assertIsNone(rw.load_worker_config(p, "UM790"))

    def test_unknown_worker_id_returns_none(self):
        with TemporaryDirectory() as d:
            p = Path(d) / "registry.json"
            p.write_text('{"workers": {"OTHER": {"ssh_alias": "x", "expected_host_key_sha256": "y"}}}')
            self.assertIsNone(rw.load_worker_config(p, "UM790"))

    def test_disabled_worker_returns_none(self):
        with TemporaryDirectory() as d:
            p = Path(d) / "registry.json"
            p.write_text('{"workers": {"UM790": {"ssh_alias": "um790", '
                         '"expected_host_key_sha256": "y", "enabled": false}}}')
            self.assertIsNone(rw.load_worker_config(p, "UM790"))

    def test_real_registry_loads(self):
        w = rw.load_worker_config(Path("remote_workers/registry.json"), "UM790")
        self.assertIsNotNone(w)
        # M23.1 (2026-09-20): production path migrado do alias partilhado 'um790'
        # (conta pessoal erico) para o alias dedicado 'um790-media' (conta
        # luna-media, sem privilégios) — ver remote_workers/um790/setup_runbook.md.
        self.assertEqual(w.ssh_alias, "um790-media")
        self.assertIn("MEDIA", w.execution_classes)

    def test_real_registry_declares_expected_user(self):
        # GAP 1 M23: a compliance nunca pode ficar "não configurada" no
        # registry de produção — falharia fechado silenciosamente.
        w = rw.load_worker_config(Path("remote_workers/registry.json"), "UM790")
        self.assertTrue(w.expected_user)
        self.assertIn("sudo", w.forbidden_groups)

    def test_unknown_extra_field_never_crashes_loader(self):
        with TemporaryDirectory() as d:
            p = Path(d) / "registry.json"
            p.write_text('{"workers": {"UM790": {"ssh_alias": "um790", '
                         '"expected_host_key_sha256": "y", "sudo": true, "backdoor": "yes"}}}')
            w = rw.load_worker_config(p, "UM790")
            self.assertIsNotNone(w)
            self.assertFalse(hasattr(w, "sudo"))


class TestValidatePrompt(unittest.TestCase):
    def test_empty_rejected(self):
        with self.assertRaises(ValueError):
            rw.validate_prompt("   ", max_len=500)

    def test_too_long_rejected(self):
        with self.assertRaises(ValueError):
            rw.validate_prompt("a" * 501, max_len=500)

    def test_control_chars_rejected(self):
        with self.assertRaises(ValueError):
            rw.validate_prompt("a cat\x01\x02", max_len=500)

    def test_valid_prompt_passes(self):
        self.assertEqual(rw.validate_prompt("  a red fox  ", max_len=500), "a red fox")

    def test_shell_metacharacters_are_allowed_as_plain_text(self):
        # o prompt NUNCA é interpretado como shell (viaja por ficheiro/scp) —
        # metacaracteres são só texto, não devem ser bloqueados por si só.
        p = rw.validate_prompt('a cat; rm -rf / #comment `x` $(y)', max_len=500)
        self.assertIn("rm -rf", p)


class TestRemoteWorkerGate(unittest.TestCase):
    def test_disabled_globally_rejects(self):
        g = rw.remote_worker_gate(_worker(), rw.WorkerHealth(True, True, True, "ok", 0.0),
                                  execution_class="MEDIA", capability="CONTENT-IMAGE",
                                  remote_execution_enabled=False, compliance=_compliant())
        self.assertFalse(g.approved)

    def test_unknown_worker_rejects(self):
        g = rw.remote_worker_gate(None, None, execution_class="MEDIA", capability="CONTENT-IMAGE",
                                  remote_execution_enabled=True)
        self.assertFalse(g.approved)

    def test_disallowed_execution_class_rejects(self):
        g = rw.remote_worker_gate(_worker(), rw.WorkerHealth(True, True, True, "ok", 0.0),
                                  execution_class="SHELL", capability="CONTENT-IMAGE",
                                  remote_execution_enabled=True, compliance=_compliant())
        self.assertFalse(g.approved)

    def test_disallowed_capability_rejects(self):
        g = rw.remote_worker_gate(_worker(), rw.WorkerHealth(True, True, True, "ok", 0.0),
                                  execution_class="MEDIA", capability="SECURITY",
                                  remote_execution_enabled=True, compliance=_compliant())
        self.assertFalse(g.approved)

    def test_unknown_health_never_silently_passes(self):
        g = rw.remote_worker_gate(_worker(), None, execution_class="MEDIA", capability="CONTENT-IMAGE",
                                  remote_execution_enabled=True, compliance=_compliant())
        self.assertFalse(g.approved)

    def test_unhealthy_worker_rejects(self):
        g = rw.remote_worker_gate(_worker(), rw.WorkerHealth(False, False, False, "ssh falhou", 0.0),
                                  execution_class="MEDIA", capability="CONTENT-IMAGE",
                                  remote_execution_enabled=True, compliance=_compliant())
        self.assertFalse(g.approved)

    def test_insufficient_remote_headroom_rejects(self):
        from agent.resources import ResourceState
        res = ResourceState(available=True, memory_available_gb=0.5)
        g = rw.remote_worker_gate(_worker(), rw.WorkerHealth(True, True, True, "ok", 0.0),
                                  execution_class="MEDIA", capability="CONTENT-IMAGE",
                                  resource=res, remote_execution_enabled=True, compliance=_compliant())
        self.assertFalse(g.approved)

    def test_unknown_resource_never_hard_blocks_alone(self):
        from agent.resources import ResourceState
        res = ResourceState(available=False)
        g = rw.remote_worker_gate(_worker(), rw.WorkerHealth(True, True, True, "ok", 0.0),
                                  execution_class="MEDIA", capability="CONTENT-IMAGE",
                                  resource=res, remote_execution_enabled=True, compliance=_compliant())
        self.assertTrue(g.approved)

    def test_everything_valid_approves(self):
        g = rw.remote_worker_gate(_worker(), rw.WorkerHealth(True, True, True, "ok", 0.0),
                                  execution_class="MEDIA", capability="CONTENT-IMAGE",
                                  remote_execution_enabled=True, compliance=_compliant())
        self.assertTrue(g.approved)
        self.assertEqual(g.reasons, [])

    def test_missing_compliance_never_silently_passes(self):
        # GAP 1 M23: mesma disciplina de health=None — compliance=None nunca
        # é tratada como PASS implícito.
        g = rw.remote_worker_gate(_worker(), rw.WorkerHealth(True, True, True, "ok", 0.0),
                                  execution_class="MEDIA", capability="CONTENT-IMAGE",
                                  remote_execution_enabled=True, compliance=None)
        self.assertFalse(g.approved)

    def test_non_compliant_account_rejects(self):
        g = rw.remote_worker_gate(_worker(), rw.WorkerHealth(True, True, True, "ok", 0.0),
                                  execution_class="MEDIA", capability="CONTENT-IMAGE",
                                  remote_execution_enabled=True,
                                  compliance=_compliant(compliant=False, reasons=["sudo passwordless disponível"]))
        self.assertFalse(g.approved)


class TestWorkerCompliance(unittest.TestCase):
    def test_expected_user_empty_fails_closed(self):
        c = rw.check_worker_compliance(_worker(expected_user=""), connect_timeout=1)
        self.assertFalse(c.compliant)

    @patch("subprocess.run")
    def test_matching_account_no_sudo_no_forbidden_group_compliant(self, mock_run):
        mock_run.return_value = _Proc(0, "luna-media\nluna-media\nsudo: a password is required\n")
        c = rw.check_worker_compliance(_worker(), connect_timeout=1)
        self.assertTrue(c.compliant)
        self.assertEqual(c.actual_user, "luna-media")

    @patch("subprocess.run")
    def test_wrong_account_rejected(self, mock_run):
        mock_run.return_value = _Proc(0, "erico\nerico\nsudo: a password is required\n")
        c = rw.check_worker_compliance(_worker(), connect_timeout=1)
        self.assertFalse(c.compliant)

    @patch("subprocess.run")
    def test_forbidden_group_rejected(self, mock_run):
        mock_run.return_value = _Proc(0, "luna-media\nluna-media sudo docker\nsudo: a password is required\n")
        c = rw.check_worker_compliance(_worker(), connect_timeout=1)
        self.assertFalse(c.compliant)

    @patch("subprocess.run")
    def test_passwordless_sudo_rejected(self, mock_run):
        mock_run.return_value = _Proc(0, "erico\nerico sudo\nUser erico may run the following commands:\n(ALL : ALL) ALL")
        c = rw.check_worker_compliance(_worker(), connect_timeout=1)
        self.assertFalse(c.compliant)
        self.assertTrue(c.sudo_present)

    @patch("subprocess.run", side_effect=__import__("subprocess").TimeoutExpired(cmd="ssh", timeout=5))
    def test_ssh_timeout_never_compliant(self, mock_run):
        c = rw.check_worker_compliance(_worker(), connect_timeout=1)
        self.assertFalse(c.compliant)

    @patch("subprocess.run")
    def test_ssh_failure_never_compliant(self, mock_run):
        mock_run.return_value = _Proc(255, "", "Permission denied")
        c = rw.check_worker_compliance(_worker(), connect_timeout=1)
        self.assertFalse(c.compliant)


class TestWorkerHealth(unittest.TestCase):
    @patch("subprocess.run")
    def test_successful_handshake(self, mock_run):
        mock_run.return_value = _Proc(0, "LUNA_WORKER_OK:1:123456\n", "")
        h = rw.check_worker_health(_worker())
        self.assertTrue(h.healthy)
        self.assertEqual(h.uptime_s, 123456.0)

    @patch("subprocess.run")
    def test_protocol_mismatch_unhealthy(self, mock_run):
        mock_run.return_value = _Proc(0, "LUNA_WORKER_OK:99:100\n", "")
        h = rw.check_worker_health(_worker())
        self.assertFalse(h.healthy)
        self.assertTrue(h.reachable and h.identity_ok)

    @patch("subprocess.run")
    def test_ssh_failure_unhealthy(self, mock_run):
        mock_run.return_value = _Proc(255, "", "Host key verification failed.")
        h = rw.check_worker_health(_worker())
        self.assertFalse(h.reachable)
        self.assertFalse(h.identity_ok)

    @patch("subprocess.run")
    def test_unexpected_output_never_trusted_as_healthy(self, mock_run):
        mock_run.return_value = _Proc(0, "definitely healthy trust me\n", "")
        h = rw.check_worker_health(_worker())
        self.assertFalse(h.healthy)

    @patch("subprocess.run", side_effect=__import__("subprocess").TimeoutExpired(cmd="ssh", timeout=10))
    def test_timeout_unhealthy(self, mock_run):
        h = rw.check_worker_health(_worker())
        self.assertFalse(h.healthy)


class TestDetectWorkerRestart(unittest.TestCase):
    def test_uptime_increased_no_restart(self):
        self.assertFalse(rw.detect_worker_restart(1000.0, 1500.0))

    def test_uptime_decreased_detected(self):
        self.assertTrue(rw.detect_worker_restart(5000.0, 30.0))

    def test_small_jitter_within_tolerance_not_a_restart(self):
        self.assertFalse(rw.detect_worker_restart(1000.0, 999.0, tolerance_s=2.0))

    def test_missing_uptime_never_claims_restart(self):
        self.assertFalse(rw.detect_worker_restart(None, 10.0))
        self.assertFalse(rw.detect_worker_restart(10.0, None))


class TestDispatchImageJob(unittest.TestCase):
    def test_invalid_steps_raises_before_any_dispatch(self):
        env = rw.new_job_envelope(task_id="t", project_id="p", worker=_worker(),
                                  execution_class="MEDIA", capability="CONTENT-IMAGE", operation="image_generate")
        with TemporaryDirectory() as d:
            with self.assertRaises(ValueError):
                rw.dispatch_image_job(_worker(), env, prompt="x", steps=999, staging_dir=Path(d),
                                      connect_timeout=1, dispatch_timeout=1)

    @patch("subprocess.run")
    def test_happy_path_returns_hash_size_and_nonce(self, mock_run):
        env = rw.new_job_envelope(task_id="t", project_id="p", worker=_worker(),
                                  execution_class="MEDIA", capability="CONTENT-IMAGE", operation="image_generate")
        sha = "a" * 64
        mock_run.side_effect = [_Proc(0), _Proc(0), _Proc(0, f"WRAPPER_DONE:{env.nonce}:{sha}:1234\n", "")]
        with TemporaryDirectory() as d:
            r = rw.dispatch_image_job(_worker(), env, prompt="a cat", steps=10, staging_dir=Path(d),
                                      connect_timeout=1, dispatch_timeout=5)
        self.assertTrue(r.ok)
        self.assertEqual(r.remote_sha256, sha)
        self.assertEqual(r.remote_size, 1234)
        self.assertEqual(r.remote_nonce, env.nonce)

    @patch("subprocess.run")
    def test_wrapper_invocation_includes_nonce_argument(self, mock_run):
        env = rw.new_job_envelope(task_id="t", project_id="p", worker=_worker(),
                                  execution_class="MEDIA", capability="CONTENT-IMAGE", operation="image_generate")
        mock_run.side_effect = [_Proc(0), _Proc(0), _Proc(0, f"WRAPPER_DONE:{env.nonce}:" + "a" * 64 + ":10\n")]
        with TemporaryDirectory() as d:
            rw.dispatch_image_job(_worker(), env, prompt="x", steps=10, staging_dir=Path(d),
                                  connect_timeout=1, dispatch_timeout=5)
        wrapper_call = mock_run.call_args_list[-1].args[0]
        self.assertIn(env.job_id, wrapper_call)
        self.assertIn(env.nonce, wrapper_call)

    @patch("subprocess.run")
    def test_echoed_nonce_mismatch_rejected(self, mock_run):
        env = rw.new_job_envelope(task_id="t", project_id="p", worker=_worker(),
                                  execution_class="MEDIA", capability="CONTENT-IMAGE", operation="image_generate")
        wrong_nonce = "0" * 32
        mock_run.side_effect = [_Proc(0), _Proc(0), _Proc(0, f"WRAPPER_DONE:{wrong_nonce}:" + "a" * 64 + ":10\n")]
        with TemporaryDirectory() as d:
            r = rw.dispatch_image_job(_worker(), env, prompt="x", steps=10, staging_dir=Path(d),
                                      connect_timeout=1, dispatch_timeout=5)
        self.assertFalse(r.ok)
        self.assertIn("NONCE_MISMATCH", r.detail)

    @patch("subprocess.run")
    def test_wrapper_error_never_treated_as_success(self, mock_run):
        env = rw.new_job_envelope(task_id="t", project_id="p", worker=_worker(),
                                  execution_class="MEDIA", capability="CONTENT-IMAGE", operation="image_generate")
        mock_run.side_effect = [_Proc(0), _Proc(0), _Proc(3, "", "WRAPPER_ERROR: nenhuma saída produzida")]
        with TemporaryDirectory() as d:
            r = rw.dispatch_image_job(_worker(), env, prompt="a cat", steps=10, staging_dir=Path(d),
                                      connect_timeout=1, dispatch_timeout=5)
        self.assertFalse(r.ok)

    @patch("subprocess.run")
    def test_unrecognized_final_line_never_treated_as_success(self, mock_run):
        # exit 0 mas sem o marcador esperado — worker comprometido/bugado a
        # fingir sucesso nunca deve passar sem o marcador determinístico.
        env = rw.new_job_envelope(task_id="t", project_id="p", worker=_worker(),
                                  execution_class="MEDIA", capability="CONTENT-IMAGE", operation="image_generate")
        mock_run.side_effect = [_Proc(0), _Proc(0), _Proc(0, "trust me it worked\n", "")]
        with TemporaryDirectory() as d:
            r = rw.dispatch_image_job(_worker(), env, prompt="a cat", steps=10, staging_dir=Path(d),
                                      connect_timeout=1, dispatch_timeout=5)
        self.assertFalse(r.ok)

    @patch("subprocess.run", side_effect=__import__("subprocess").TimeoutExpired(cmd="ssh", timeout=5))
    def test_timeout_never_treated_as_success(self, mock_run):
        env = rw.new_job_envelope(task_id="t", project_id="p", worker=_worker(),
                                  execution_class="MEDIA", capability="CONTENT-IMAGE", operation="image_generate")
        with TemporaryDirectory() as d:
            r = rw.dispatch_image_job(_worker(), env, prompt="a cat", steps=10, staging_dir=Path(d),
                                      connect_timeout=1, dispatch_timeout=1)
        self.assertFalse(r.ok)


def _png_bytes() -> bytes:
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (2, 2), color=(255, 0, 0)).save(buf, format="PNG")
    return buf.getvalue()


def _scp_stub(payload: bytes, *, declared_size: int):
    """side_effect para as DUAS chamadas de fetch_and_verify_image(): o
    `ssh ... stat` prévio ao download (tem de devolver declared_size, o
    MESMO valor de RawResult.remote_size, para passar o gate pré-download
    da sec-review M22) e o `scp` de download em si (escreve os bytes reais,
    possivelmente adulterados/errados, para exercer a verificação PÓS-
    download que cada teste quer mesmo testar)."""
    def _run(cmd, **kw):
        if cmd[0] == "ssh":
            return _Proc(0, str(declared_size))
        Path(cmd[-1]).write_bytes(payload)
        return _Proc(0)
    return _run


class TestFetchAndVerifyImage(unittest.TestCase):
    def test_raw_not_ok_short_circuits(self):
        env = rw.new_job_envelope(task_id="t", project_id="p", worker=_worker(),
                                  execution_class="MEDIA", capability="CONTENT-IMAGE", operation="image_generate")
        raw = rw.RawResult(ok=False, detail="dispatch falhou")
        with TemporaryDirectory() as d:
            v = rw.fetch_and_verify_image(_worker(), env, raw, staging_dir=Path(d), connect_timeout=1,
                                          ledger_path=Path(d) / "ledger.json")
        self.assertFalse(v.ok)

    def test_nonce_mismatch_rejected(self):
        env = rw.new_job_envelope(task_id="t", project_id="p", worker=_worker(),
                                  execution_class="MEDIA", capability="CONTENT-IMAGE", operation="image_generate")
        raw = rw.RawResult(ok=True, remote_sha256="a" * 64, remote_size=10, remote_nonce="0" * 32)
        with TemporaryDirectory() as d:
            v = rw.fetch_and_verify_image(_worker(), env, raw, staging_dir=Path(d), connect_timeout=1,
                                          ledger_path=Path(d) / "ledger.json")
        self.assertFalse(v.ok)
        self.assertIn("NONCE_MISMATCH", v.detail)

    def test_declared_size_over_limit_rejected_before_download(self):
        env = rw.new_job_envelope(task_id="t", project_id="p", worker=_worker(max_output_bytes=100),
                                  execution_class="MEDIA", capability="CONTENT-IMAGE", operation="image_generate")
        raw = rw.RawResult(ok=True, remote_sha256="a" * 64, remote_size=999999, remote_nonce=env.nonce)
        with TemporaryDirectory() as d:
            v = rw.fetch_and_verify_image(_worker(max_output_bytes=100), env, raw,
                                          staging_dir=Path(d), connect_timeout=1,
                                          ledger_path=Path(d) / "ledger.json")
        self.assertFalse(v.ok)

    @patch("subprocess.run")
    def test_hash_matches_and_decodes_accepted(self, mock_run):
        import hashlib
        png = _png_bytes()
        digest = hashlib.sha256(png).hexdigest()
        env = rw.new_job_envelope(task_id="t", project_id="p", worker=_worker(),
                                  execution_class="MEDIA", capability="CONTENT-IMAGE", operation="image_generate")
        raw = rw.RawResult(ok=True, remote_sha256=digest, remote_size=len(png), remote_nonce=env.nonce)

        mock_run.side_effect = _scp_stub(png, declared_size=len(png))
        with TemporaryDirectory() as d:
            v = rw.fetch_and_verify_image(_worker(), env, raw, staging_dir=Path(d), connect_timeout=1,
                                          ledger_path=Path(d) / "ledger.json")
            self.assertTrue(v.ok)
            self.assertTrue(v.local_path.is_file())

    @patch("subprocess.run")
    def test_second_acceptance_of_same_result_rejected_as_replay(self, mock_run):
        import hashlib
        png = _png_bytes()
        digest = hashlib.sha256(png).hexdigest()
        env = rw.new_job_envelope(task_id="t", project_id="p", worker=_worker(),
                                  execution_class="MEDIA", capability="CONTENT-IMAGE", operation="image_generate")
        raw = rw.RawResult(ok=True, remote_sha256=digest, remote_size=len(png), remote_nonce=env.nonce)
        mock_run.side_effect = _scp_stub(png, declared_size=len(png))
        with TemporaryDirectory() as d:
            ledger = Path(d) / "ledger.json"
            v1 = rw.fetch_and_verify_image(_worker(), env, raw, staging_dir=Path(d), connect_timeout=1,
                                           ledger_path=ledger)
            self.assertTrue(v1.ok)
            mock_run.side_effect = _scp_stub(png, declared_size=len(png))
            v2 = rw.fetch_and_verify_image(_worker(), env, raw, staging_dir=Path(d), connect_timeout=1,
                                           ledger_path=ledger)
        self.assertFalse(v2.ok)
        self.assertIn("REPLAY", v2.detail)

    @patch("subprocess.run")
    def test_hash_mismatch_rejected_possible_tampering(self, mock_run):
        png = _png_bytes()
        env = rw.new_job_envelope(task_id="t", project_id="p", worker=_worker(),
                                  execution_class="MEDIA", capability="CONTENT-IMAGE", operation="image_generate")
        raw = rw.RawResult(ok=True, remote_sha256="f" * 64, remote_size=len(png), remote_nonce=env.nonce)

        mock_run.side_effect = _scp_stub(png, declared_size=len(png))
        with TemporaryDirectory() as d:
            v = rw.fetch_and_verify_image(_worker(), env, raw, staging_dir=Path(d), connect_timeout=1,
                                          ledger_path=Path(d) / "ledger.json")
        self.assertFalse(v.ok)

    @patch("subprocess.run")
    def test_size_mismatch_rejected(self, mock_run):
        png = _png_bytes()
        import hashlib
        digest = hashlib.sha256(png).hexdigest()
        env = rw.new_job_envelope(task_id="t", project_id="p", worker=_worker(),
                                  execution_class="MEDIA", capability="CONTENT-IMAGE", operation="image_generate")
        raw = rw.RawResult(ok=True, remote_sha256=digest, remote_size=len(png) + 500, remote_nonce=env.nonce)

        # o stat remoto confirma o tamanho DECLARADO (len(png)+500) — o
        # mismatch real só aparece depois, entre esse valor e o tamanho dos
        # bytes REALMENTE escritos (len(png)) após o download.
        mock_run.side_effect = _scp_stub(png, declared_size=len(png) + 500)
        with TemporaryDirectory() as d:
            v = rw.fetch_and_verify_image(_worker(), env, raw, staging_dir=Path(d), connect_timeout=1,
                                          ledger_path=Path(d) / "ledger.json")
        self.assertFalse(v.ok)

    @patch("subprocess.run")
    def test_non_image_bytes_rejected_by_decode(self, mock_run):
        payload = b"not a real png" * 10
        import hashlib
        digest = hashlib.sha256(payload).hexdigest()
        env = rw.new_job_envelope(task_id="t", project_id="p", worker=_worker(),
                                  execution_class="MEDIA", capability="CONTENT-IMAGE", operation="image_generate")
        raw = rw.RawResult(ok=True, remote_sha256=digest, remote_size=len(payload), remote_nonce=env.nonce)

        mock_run.side_effect = _scp_stub(payload, declared_size=len(payload))
        with TemporaryDirectory() as d:
            v = rw.fetch_and_verify_image(_worker(), env, raw, staging_dir=Path(d), connect_timeout=1,
                                          ledger_path=Path(d) / "ledger.json")
        self.assertFalse(v.ok)

    @patch("subprocess.run")
    def test_scp_failure_rejected(self, mock_run):
        env = rw.new_job_envelope(task_id="t", project_id="p", worker=_worker(),
                                  execution_class="MEDIA", capability="CONTENT-IMAGE", operation="image_generate")
        raw = rw.RawResult(ok=True, remote_sha256="a" * 64, remote_size=10, remote_nonce=env.nonce)

        def _fake(cmd, **kw):
            if cmd[0] == "ssh":
                return _Proc(0, "10")  # stat confirma o tamanho; só o scp falha
            return _Proc(1, "", "scp: no such file")
        mock_run.side_effect = _fake
        with TemporaryDirectory() as d:
            v = rw.fetch_and_verify_image(_worker(), env, raw, staging_dir=Path(d), connect_timeout=1,
                                          ledger_path=Path(d) / "ledger.json")
        self.assertFalse(v.ok)


class TestReplayLedger(unittest.TestCase):
    def test_not_consumed_initially(self):
        with TemporaryDirectory() as d:
            ledger = Path(d) / "ledger.json"
            self.assertFalse(rw.is_result_consumed(ledger, job_id="a" * 16, nonce="b" * 32, worker_id="UM790"))

    def test_mark_then_consumed(self):
        with TemporaryDirectory() as d:
            ledger = Path(d) / "ledger.json"
            rw.mark_result_consumed(ledger, job_id="a" * 16, nonce="b" * 32, worker_id="UM790")
            self.assertTrue(rw.is_result_consumed(ledger, job_id="a" * 16, nonce="b" * 32, worker_id="UM790"))

    def test_different_worker_id_not_consumed(self):
        with TemporaryDirectory() as d:
            ledger = Path(d) / "ledger.json"
            rw.mark_result_consumed(ledger, job_id="a" * 16, nonce="b" * 32, worker_id="UM790")
            self.assertFalse(rw.is_result_consumed(ledger, job_id="a" * 16, nonce="b" * 32, worker_id="OTHER"))

    def test_corrupted_ledger_never_raises(self):
        with TemporaryDirectory() as d:
            ledger = Path(d) / "ledger.json"
            ledger.write_text("{not json")
            self.assertFalse(rw.is_result_consumed(ledger, job_id="a" * 16, nonce="b" * 32, worker_id="UM790"))
            rw.mark_result_consumed(ledger, job_id="a" * 16, nonce="b" * 32, worker_id="UM790")
            self.assertTrue(rw.is_result_consumed(ledger, job_id="a" * 16, nonce="b" * 32, worker_id="UM790"))

    def test_concurrent_processes_never_lose_an_entry(self):
        # achado do verifier (M23): sem fcntl.flock, dois processos a
        # escrever no MESMO ledger quase ao mesmo tempo perdiam entradas
        # (lost update clássico no read-modify-write). Exercita isto a
        # sério com processos reais (multiprocessing), não só threads —
        # threads partilham o GIL de forma que podia mascarar a corrida.
        import multiprocessing

        with TemporaryDirectory() as d:
            ledger = Path(d) / "ledger.json"
            n = 20
            procs = [multiprocessing.Process(target=_ledger_writer_proc, args=(str(ledger), i)) for i in range(n)]
            for p in procs:
                p.start()
            for p in procs:
                p.join(timeout=10)
            for i in range(n):
                self.assertTrue(
                    rw.is_result_consumed(ledger, job_id=f"{i:016x}", nonce="b" * 32, worker_id="UM790"),
                    msg=f"entrada {i} perdida — lost update entre processos concorrentes")


class TestGcRemoteStaging(unittest.TestCase):
    def test_non_positive_threshold_rejected(self):
        r = rw.gc_remote_staging(_worker(), older_than_s=0, connect_timeout=1)
        self.assertFalse(r.ok)

    @patch("subprocess.run")
    def test_command_never_references_a_specific_job_id(self, mock_run):
        mock_run.return_value = _Proc(0)
        rw.gc_remote_staging(_worker(), older_than_s=21600, connect_timeout=1)
        cmd = mock_run.call_args[0][0]
        joined = " ".join(cmd)
        self.assertIn("-maxdepth 1", joined)
        self.assertIn("-mmin +360", joined)
        self.assertNotRegex(joined, r"[0-9a-f]{16}\.png")

    @patch("subprocess.run")
    def test_failure_reported_never_raises(self, mock_run):
        mock_run.return_value = _Proc(1, "", "permission denied")
        r = rw.gc_remote_staging(_worker(), older_than_s=21600, connect_timeout=1)
        self.assertFalse(r.ok)


class TestCancelRemoteJob(unittest.TestCase):
    def _cmdline_ok(self, job_id):
        return f"bash\x00~/media/sd.cpp/job_wrapper.sh\x00{job_id}\x00{'0'*32}\x0010\x00"

    @patch("subprocess.run")
    def test_missing_pidfile_not_found(self, mock_run):
        env = rw.new_job_envelope(task_id="t", project_id="p", worker=_worker(),
                                  execution_class="MEDIA", capability="CONTENT-IMAGE", operation="image_generate")
        mock_run.return_value = _Proc(1, "", "No such file")
        r = rw.cancel_remote_job(_worker(), env, connect_timeout=1, grace_s=0.05)
        self.assertEqual(r.state, "NOT_FOUND")

    @patch("subprocess.run")
    def test_pid_not_matching_job_never_signaled(self, mock_run):
        env = rw.new_job_envelope(task_id="t", project_id="p", worker=_worker(),
                                  execution_class="MEDIA", capability="CONTENT-IMAGE", operation="image_generate")
        def _run(cmd, **kw):
            joined = " ".join(cmd)
            if "cat -- " in joined:
                return _Proc(0, "4242")
            if "cmdline" in joined:
                return _Proc(0, "some-unrelated-process\x00")
            self.fail(f"nunca deveria enviar um sinal sem confirmar identidade: {joined}")
        mock_run.side_effect = _run
        r = rw.cancel_remote_job(_worker(), env, connect_timeout=1, grace_s=0.05)
        self.assertEqual(r.state, "UNKNOWN")

    @patch("subprocess.run")
    def test_confirmed_dead_after_term_cancelled(self, mock_run):
        env = rw.new_job_envelope(task_id="t", project_id="p", worker=_worker(),
                                  execution_class="MEDIA", capability="CONTENT-IMAGE", operation="image_generate")
        cmdline = self._cmdline_ok(env.job_id)
        def _run(cmd, **kw):
            joined = " ".join(cmd)
            if "cat -- " in joined:
                return _Proc(0, "4242")
            if "cmdline" in joined:
                return _Proc(0, cmdline)
            if "kill -0" in joined:
                return _Proc(0, "GONE")
            return _Proc(0)
        mock_run.side_effect = _run
        r = rw.cancel_remote_job(_worker(), env, connect_timeout=1, grace_s=0.05)
        self.assertEqual(r.state, "CANCELLED")

    @patch("subprocess.run")
    def test_never_confirmed_dead_stays_unknown_never_cancelled_falsely(self, mock_run):
        env = rw.new_job_envelope(task_id="t", project_id="p", worker=_worker(),
                                  execution_class="MEDIA", capability="CONTENT-IMAGE", operation="image_generate")
        cmdline = self._cmdline_ok(env.job_id)
        def _run(cmd, **kw):
            joined = " ".join(cmd)
            if "cat -- " in joined:
                return _Proc(0, "4242")
            if "cmdline" in joined:
                return _Proc(0, cmdline)
            if "kill -0" in joined:
                return _Proc(0, "ALIVE")
            return _Proc(0)
        mock_run.side_effect = _run
        r = rw.cancel_remote_job(_worker(), env, connect_timeout=1, grace_s=0.05)
        self.assertEqual(r.state, "UNKNOWN")
        self.assertNotEqual(r.state, "CANCELLED")

    @patch("subprocess.run")
    def test_malformed_pidfile_content_never_signaled(self, mock_run):
        env = rw.new_job_envelope(task_id="t", project_id="p", worker=_worker(),
                                  execution_class="MEDIA", capability="CONTENT-IMAGE", operation="image_generate")
        def _run(cmd, **kw):
            joined = " ".join(cmd)
            if "cat -- " in joined:
                return _Proc(0, "'; rm -rf ~ #")
            self.fail(f"pid malformado nunca deveria gerar mais chamadas: {joined}")
        mock_run.side_effect = _run
        r = rw.cancel_remote_job(_worker(), env, connect_timeout=1, grace_s=0.05)
        self.assertEqual(r.state, "UNKNOWN")


class TestJobEnvelope(unittest.TestCase):
    def test_job_id_and_nonce_well_formed(self):
        env = rw.new_job_envelope(task_id="t", project_id="p", worker=_worker(),
                                  execution_class="MEDIA", capability="CONTENT-IMAGE", operation="image_generate")
        self.assertRegex(env.job_id, r"^[0-9a-f]{16}$")
        self.assertRegex(env.nonce, r"^[0-9a-f]{32}$")

    def test_two_envelopes_never_collide(self):
        envs = {rw.new_job_envelope(task_id="t", project_id="p", worker=_worker(), execution_class="MEDIA",
                                    capability="CONTENT-IMAGE", operation="image_generate").job_id
               for _ in range(200)}
        self.assertEqual(len(envs), 200)


class TestCleanup(unittest.TestCase):
    @patch("subprocess.run", side_effect=OSError("boom"))
    def test_cleanup_failure_never_raises(self, mock_run):
        env = rw.new_job_envelope(task_id="t", project_id="p", worker=_worker(),
                                  execution_class="MEDIA", capability="CONTENT-IMAGE", operation="image_generate")
        rw.cleanup_remote_job(_worker(), env, connect_timeout=1)  # não deve levantar


class TestBrokerIntegration(unittest.TestCase):
    def _plan(self, placement):
        return Plan(mode="FAST", model="m", placement=placement, agents=1, exec_class="MEDIA")

    def test_non_remote_candidate_passes_through(self):
        self.assertEqual(remote_effective_placement(self._plan("LOCAL"), True), "LOCAL")

    def test_gate_approved_promotes_to_remote(self):
        self.assertEqual(remote_effective_placement(self._plan("REMOTE_CANDIDATE"), True), "REMOTE")

    def test_gate_rejected_falls_back_to_local(self):
        self.assertEqual(remote_effective_placement(self._plan("REMOTE_CANDIDATE"), False), "LOCAL")


class TestFailureIntelligenceRemoteClass(unittest.TestCase):
    class _Step:
        def __init__(self, error):
            self.error = error
            self.status = None
            self.decision = None
            self.simulation = {}
            self.transaction = {}
            self.ok = False
            self.tool = "image_generate"
            self.args = {}

    def test_marker_classifies_as_remote(self):
        from agent.contracts import Decision
        step = self._Step("[REMOTE_FAILED] gate rejeitou o dispatch: worker não saudável")
        step.decision = Decision.ALLOW

        class _Spec:
            idempotent = False
        cls = fi.classify_failure(_TaskStub(), step, spec=_Spec())
        self.assertEqual(cls, "REMOTE")

    def test_differentiated_marker_still_classifies_as_remote(self):
        from agent.contracts import Decision
        step = self._Step("[REMOTE_FAILED:NONCE_MISMATCH] nonce devolvido não corresponde")
        step.decision = Decision.ALLOW

        class _Spec:
            idempotent = False
        cls = fi.classify_failure(_TaskStub(), step, spec=_Spec())
        self.assertEqual(cls, "REMOTE")

    def test_generic_infra_text_without_marker_never_becomes_remote(self):
        from agent.contracts import Decision
        step = self._Step("connection refused")
        step.decision = Decision.ALLOW

        class _Spec:
            idempotent = False
        cls = fi.classify_failure(_TaskStub(), step, spec=_Spec())
        self.assertEqual(cls, "INFRASTRUCTURE")

    def test_select_repair_always_escalates_never_retries(self):
        class _Config:
            max_repair_attempts_per_cause = 2
        step = self._Step("[REMOTE_FAILED] x")
        result = fi.select_repair(_TaskStub(), step, "REMOTE", {"status": "UNKNOWN"}, config=_Config())
        self.assertEqual(result["strategy"], "ESCALATE")

    def test_select_repair_always_escalates_for_differentiated_markers(self):
        class _Config:
            max_repair_attempts_per_cause = 2
        for reason in ("NONCE_MISMATCH", "REPLAY", "NON_COMPLIANT", "GATE", "TIMEOUT_UNKNOWN",
                      "RESTART_AMBIGUOUS", "GC", "CANCEL_UNKNOWN"):
            step = self._Step(f"[REMOTE_FAILED:{reason}] x")
            result = fi.select_repair(_TaskStub(), step, "REMOTE", {"status": "UNKNOWN"}, config=_Config())
            self.assertEqual(result["strategy"], "ESCALATE", msg=f"reason={reason}")


class _TaskStub:
    def __init__(self):
        self.context = {}
        self.steps = []


if __name__ == "__main__":
    unittest.main()

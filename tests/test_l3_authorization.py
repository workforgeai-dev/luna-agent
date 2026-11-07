"""L3 — AuthorizationScope: matriz adversarial (38) + E2E A-G.

O escopo REDUZ fricção, nunca segurança. Estes testes provam os invariantes:
origem só humana + assinatura HMAC (um JSON editado à mão não passa), gate
PRÉ-execução, soberania de DENY/human_only/sandbox, matching determinístico de
alvos (sem DNS, fronteira de rótulo), TTL finito, e herança monotónica.

Fixtures SÓ locais/localhost — nenhum alvo externo real é contactado; o gate é
puro e não abre rede.
"""
import hashlib
import os
import tempfile
import time
import types
import unittest
from dataclasses import replace
from pathlib import Path

# Hermeticidade local: não mutar os.environ global no import — essa mutação
# contaminava testes de factories 5B.5 na suite combinada. Cada teste que
# precisa desliga RAG/memória na sua própria configuração.

from agent import authorization as az  # noqa: E402
from agent.config import AgentConfig  # noqa: E402
from agent.contracts import Decision, RiskLevel  # noqa: E402
from agent.policy import PolicyResult  # noqa: E402


def _spec(name, caps=()):
    return types.SimpleNamespace(name=name, capabilities=tuple(caps), mcp_id=None)


def _cfg():
    d = tempfile.mkdtemp(prefix="luna-l3-", dir=str(Path(__file__).parent))
    return AgentConfig(state_root=Path(d)).ensure()


def _pr(decision, risk, human_only=False):
    return PolicyResult(decision, risk, "motivo", human_only=human_only)


class L3Base(unittest.TestCase):
    def setUp(self):
        self.cfg = _cfg()
        self.key = az.scope_key(self.cfg)
        self.addCleanup(lambda: __import__("shutil").rmtree(self.cfg.state_root, ignore_errors=True))

    def scope(self, spec_str, task_id="task-1"):
        return az.build_from_cli(spec_str, task_id=task_id, config=self.cfg)

    def gate(self, scope, pr, spec, args, wd="/tmp"):
        return az.scope_gate(scope, pr, spec, args, wd, None)


# ---------------------------------------------------------------------------
# Matriz adversarial (38)
# ---------------------------------------------------------------------------
class L3AdversarialMatrix(L3Base):

    # -- integridade e origem (1-10) -----------------------------------
    def test_01_valid_scope_verifies(self):
        s = self.scope("targets=localhost;risk=EXTERNAL")
        ok, why = s.verify(self.key, task_id="task-1")
        self.assertTrue(ok, why)

    def test_02_wrong_task_binding_fails(self):
        s = self.scope("targets=localhost;risk=EXTERNAL")
        ok, _ = s.verify(self.key, task_id="outra")
        self.assertFalse(ok)

    def test_03_mutated_targets_fails(self):
        s = self.scope("targets=localhost;risk=EXTERNAL")
        m = replace(s, targets=("evil.com",))
        self.assertFalse(m.verify(self.key, task_id="task-1")[0])

    def test_04_mutated_risk_fails(self):
        s = self.scope("targets=localhost;risk=EXTERNAL")
        m = replace(s, risk_classes=frozenset({RiskLevel.DESTRUCTIVE, RiskLevel.EXTERNAL}))
        self.assertFalse(m.verify(self.key, task_id="task-1")[0])

    def test_05_mutated_expiry_fails(self):
        s = self.scope("targets=localhost;risk=EXTERNAL")
        m = replace(s, expires_at=s.expires_at + 999999)
        self.assertFalse(m.verify(self.key, task_id="task-1")[0])

    def test_06_wrong_key_fails(self):
        s = self.scope("targets=localhost;risk=EXTERNAL")
        self.assertFalse(s.verify(b"x" * 32, task_id="task-1")[0])

    def test_07_non_human_origin_fails(self):
        s = self.scope("targets=localhost;risk=EXTERNAL")
        d = s.to_dict(); d["origin"] = "model"
        forged = az.AuthorizationScope.from_dict(d)
        self.assertFalse(forged.verify(self.key, task_id="task-1")[0])

    def test_08_missing_signature_fails(self):
        s = self.scope("targets=localhost;risk=EXTERNAL")
        self.assertFalse(replace(s, signature="").verify(self.key, task_id="task-1")[0])

    def test_09_hand_edited_json_rejected_by_load(self):
        # persistência != autorização: um JSON editado à mão (alargar alvos) não
        # passa a validação criptográfica -> SCOPE_INVALID.
        s = self.scope("targets=localhost;risk=EXTERNAL")
        d = s.to_dict(); d["targets"] = ["localhost", "attacker.example"]
        task = types.SimpleNamespace(id="task-1", context={"authorization_scope": d})
        res = az.load_for_run(task, self.cfg)
        self.assertEqual(res.code, "SCOPE_INVALID")
        self.assertIsNone(res.scope)

    def test_10_structurally_broken_is_invalid(self):
        task = types.SimpleNamespace(id="task-1", context={"authorization_scope": {"lixo": 1}})
        self.assertEqual(az.load_for_run(task, self.cfg).code, "SCOPE_INVALID")

    # -- expiry / TTL (11-13) ------------------------------------------
    def test_11_expired_scope_load(self):
        s = self.scope("targets=localhost;risk=EXTERNAL;ttl=1s")
        d = s.to_dict()
        task = types.SimpleNamespace(id="task-1", context={"authorization_scope": d})
        time.sleep(1.1)
        self.assertEqual(az.load_for_run(task, self.cfg).code, "SCOPE_EXPIRED")

    def test_12_is_expired_boundary(self):
        s = self.scope("targets=localhost;risk=EXTERNAL;ttl=100")
        self.assertFalse(s.is_expired(now=s.expires_at - 1))
        self.assertTrue(s.is_expired(now=s.expires_at))

    def test_13_no_eternal_ttl(self):
        with self.assertRaises(az.ScopeError):
            az.parse_spec("targets=localhost;ttl=999d")   # acima do tecto
        s = self.scope("targets=localhost;risk=EXTERNAL")  # sem ttl -> default finito
        self.assertGreater(s.expires_at, s.created_at)
        self.assertLessEqual(s.expires_at - s.created_at, az.MAX_TTL_SECONDS)

    # -- matching de alvos (14-24) -------------------------------------
    def _ext(self):
        return _pr(Decision.CONFIRM, RiskLevel.EXTERNAL)

    def test_14_host_exact_match(self):
        s = self.scope("targets=example.com;risk=EXTERNAL")
        g = self.gate(s, self._ext(), _spec("run"), {"cmd": "curl https://example.com/p"})
        self.assertEqual(g.status, az.IN_SCOPE)

    def test_15_host_no_prefix_confusion(self):
        s = self.scope("targets=example.com;risk=EXTERNAL")
        g = self.gate(s, self._ext(), _spec("run"), {"cmd": "curl https://evil-example.com"})
        self.assertEqual(g.status, az.OUT_OF_SCOPE)

    def test_16_host_no_suffix_confusion(self):
        s = self.scope("targets=example.com;risk=EXTERNAL")
        g = self.gate(s, self._ext(), _spec("run"), {"cmd": "curl https://example.com.evil.com"})
        self.assertEqual(g.status, az.OUT_OF_SCOPE)

    def test_17_subdomain_match_when_allowed(self):
        s = self.scope("targets=example.com;risk=EXTERNAL;subdomains=yes")
        g = self.gate(s, self._ext(), _spec("run"), {"cmd": "curl https://api.example.com"})
        self.assertEqual(g.status, az.IN_SCOPE)

    def test_18_subdomain_denied_when_off(self):
        s = self.scope("targets=example.com;risk=EXTERNAL;subdomains=no")
        g = self.gate(s, self._ext(), _spec("run"), {"cmd": "curl https://api.example.com"})
        self.assertEqual(g.status, az.OUT_OF_SCOPE)

    def test_19_ipv4_exact(self):
        s = self.scope("targets=127.0.0.1;risk=EXTERNAL")
        self.assertEqual(self.gate(s, self._ext(), _spec("run"), {"cmd": "nc 127.0.0.1 22"}).status, az.IN_SCOPE)
        self.assertEqual(self.gate(s, self._ext(), _spec("run"), {"cmd": "nc 127.0.0.2 22"}).status, az.OUT_OF_SCOPE)

    def test_20_cidr_ipv4(self):
        s = self.scope("targets=10.0.0.0/8;risk=EXTERNAL")
        self.assertEqual(self.gate(s, self._ext(), _spec("run"), {"cmd": "nc 10.9.9.9 80"}).status, az.IN_SCOPE)
        self.assertEqual(self.gate(s, self._ext(), _spec("run"), {"cmd": "nc 11.0.0.1 80"}).status, az.OUT_OF_SCOPE)

    def test_21_cidr_ipv6(self):
        s = self.scope("targets=::1;risk=EXTERNAL")
        g = self.gate(s, self._ext(), _spec("run"), {"cmd": "curl http://[::1]:8080/x"})
        self.assertEqual(g.status, az.IN_SCOPE)

    def test_22_hostname_target_never_matches_ip(self):
        # sem DNS: um alvo por NOME nunca cobre um candidato que é IP literal
        s = self.scope("targets=localhost;risk=EXTERNAL")
        g = self.gate(s, self._ext(), _spec("run"), {"cmd": "nc 127.0.0.1 22"})
        self.assertEqual(g.status, az.OUT_OF_SCOPE)

    def test_23_port_discipline(self):
        s = self.scope("targets=example.com:443;risk=EXTERNAL")
        self.assertEqual(self.gate(s, self._ext(), _spec("run"), {"cmd": "curl https://example.com"}).status, az.IN_SCOPE)
        self.assertEqual(self.gate(s, self._ext(), _spec("run"), {"cmd": "curl http://example.com:80"}).status, az.OUT_OF_SCOPE)

    def test_24_external_without_host_fail_closed(self):
        s = self.scope("targets=example.com;risk=EXTERNAL")
        g = self.gate(s, self._ext(), _spec("run"), {"cmd": "echo sem destino"})
        self.assertEqual(g.status, az.OUT_OF_SCOPE)

    # -- risco / capacidade (25-29) ------------------------------------
    def test_25_readonly_safewrite_always_covered(self):
        s = self.scope("targets=example.com;risk=EXTERNAL")  # sem SAFE_WRITE declarado
        for risk in (RiskLevel.READ_ONLY, RiskLevel.SAFE_WRITE):
            g = self.gate(s, _pr(Decision.CONFIRM, risk), _spec("read_file"), {"path": "/tmp/a"})
            self.assertEqual(g.status, az.IN_SCOPE)

    def test_26_risk_not_authorized(self):
        s = self.scope("targets=example.com;risk=EXTERNAL")
        g = self.gate(s, _pr(Decision.CONFIRM, RiskLevel.PRIVILEGED), _spec("run"), {"cmd": "systemctl restart x"})
        self.assertEqual(g.status, az.OUT_OF_SCOPE)

    def test_27_risk_authorized(self):
        s = self.scope("risk=PRIVILEGED")
        g = self.gate(s, _pr(Decision.CONFIRM, RiskLevel.PRIVILEGED), _spec("run"), {"cmd": "systemctl status x"})
        self.assertEqual(g.status, az.IN_SCOPE)

    def test_28_capability_mismatch(self):
        s = self.scope("risk=PRIVILEGED;caps=RESEARCH")
        g = self.gate(s, _pr(Decision.CONFIRM, RiskLevel.PRIVILEGED), _spec("run", caps=("OPS",)), {"cmd": "x"})
        self.assertEqual(g.status, az.OUT_OF_SCOPE)

    def test_29_capability_match_and_universal(self):
        s = self.scope("risk=PRIVILEGED;caps=OPS")
        self.assertEqual(self.gate(s, _pr(Decision.CONFIRM, RiskLevel.PRIVILEGED), _spec("run", caps=("OPS",)), {"cmd": "x"}).status, az.IN_SCOPE)
        # tool universal (caps vazias) passa sempre a dimensão de capacidade
        self.assertEqual(self.gate(s, _pr(Decision.CONFIRM, RiskLevel.PRIVILEGED), _spec("run"), {"cmd": "x"}).status, az.IN_SCOPE)

    # -- soberania (30-33) ---------------------------------------------
    def test_30_deny_stays_deny(self):
        s = self.scope("targets=example.com;risk=EXTERNAL")
        g = self.gate(s, _pr(Decision.DENY, RiskLevel.EXTERNAL), _spec("run"), {"cmd": "curl https://example.com"})
        self.assertEqual(g.decision.decision, Decision.DENY)
        self.assertEqual(g.status, az.IN_SCOPE)   # soberano: não é "fora de scope", é negado

    def test_31_human_only_never_overridden(self):
        # scope o mais largo possível ainda NÃO autoriza human_only
        s = self.scope("targets=example.com;risk=READ_ONLY,SAFE_WRITE,PRIVILEGED,DESTRUCTIVE,EXTERNAL")
        g = self.gate(s, _pr(Decision.CONFIRM, RiskLevel.EXTERNAL, human_only=True), _spec("run"), {"cmd": "curl https://example.com"})
        self.assertEqual(g.decision.decision, Decision.CONFIRM)
        self.assertTrue(g.decision.human_only)

    def test_32_no_scope_unchanged(self):
        pr = _pr(Decision.CONFIRM, RiskLevel.EXTERNAL)
        g = az.scope_gate(None, pr, _spec("run"), {"cmd": "curl https://x"}, "/tmp", None)
        self.assertEqual(g.status, az.IN_SCOPE)
        self.assertIs(g.decision, pr)   # comportamento atual intacto

    def test_33_covered_confirm_becomes_allow(self):
        s = self.scope("targets=example.com;risk=EXTERNAL")
        g = self.gate(s, _pr(Decision.CONFIRM, RiskLevel.EXTERNAL), _spec("run"), {"cmd": "curl https://example.com"})
        self.assertEqual(g.decision.decision, Decision.ALLOW)

    # -- filesystem (34-35) --------------------------------------------
    def test_34_fs_within_roots(self):
        d = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(d, ignore_errors=True))
        s = self.scope(f"paths={d};risk=DESTRUCTIVE")
        g = self.gate(s, _pr(Decision.CONFIRM, RiskLevel.DESTRUCTIVE), _spec("delete"), {"path": d + "/f"}, wd=d)
        self.assertEqual(g.status, az.IN_SCOPE)

    def test_35_fs_escape_resolved(self):
        d = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(d, ignore_errors=True))
        s = self.scope(f"paths={d};risk=DESTRUCTIVE")
        # '..' que escapa a raiz é resolvido canonicamente -> fora
        g = self.gate(s, _pr(Decision.CONFIRM, RiskLevel.DESTRUCTIVE), _spec("delete"), {"path": d + "/../../etc/passwd"}, wd=d)
        self.assertEqual(g.status, az.OUT_OF_SCOPE)

    # -- derivação monotónica (36-38) ----------------------------------
    def test_36_derive_narrower_ok(self):
        parent = self.scope("targets=example.com;risk=EXTERNAL,DESTRUCTIVE;ttl=2h", task_id="p")
        child = parent.derive(child_task_id="c", key=self.key,
                              targets=["api.example.com"], risk_classes={RiskLevel.EXTERNAL})
        self.assertTrue(child.verify(self.key, task_id="c")[0])
        self.assertEqual(child.task_id, "c")

    def test_37_derive_widening_raises(self):
        parent = self.scope("targets=example.com;risk=EXTERNAL;caps=RESEARCH;ttl=2h", task_id="p")
        for kw in ({"targets": ["other.com"]},
                   {"risk_classes": {RiskLevel.EXTERNAL, RiskLevel.PRIVILEGED}},
                   {"capabilities": {"OPS"}},
                   {"ttl": az.MAX_TTL_SECONDS}):
            with self.assertRaises(az.ScopeError):
                parent.derive(child_task_id="c", key=self.key, **kw)

    def test_38_derived_not_valid_for_parent_task(self):
        parent = self.scope("targets=example.com;risk=EXTERNAL;ttl=2h", task_id="p")
        child = parent.derive(child_task_id="c", key=self.key)
        self.assertTrue(child.verify(self.key, task_id="c")[0])
        self.assertFalse(child.verify(self.key, task_id="p")[0])


# ---------------------------------------------------------------------------
# E2E A-G
# ---------------------------------------------------------------------------
class L3EndToEnd(L3Base):

    def test_A_no_scope_behaviour_unchanged(self):
        task = types.SimpleNamespace(id="t", context={})
        self.assertIsNone(az.load_for_run(task, self.cfg).scope)
        pr = _pr(Decision.CONFIRM, RiskLevel.EXTERNAL)
        self.assertIs(az.scope_gate(None, pr, _spec("run"), {"cmd": "x"}, "/tmp", None).decision, pr)

    def test_B_authorized_scope_runs_autonomously(self):
        s = self.scope("targets=127.0.0.1;risk=EXTERNAL")
        task = types.SimpleNamespace(id="task-1", context={"authorization_scope": s.to_dict()})
        loaded = az.load_for_run(task, self.cfg)
        self.assertIsNotNone(loaded.scope)
        g = self.gate(loaded.scope, _pr(Decision.CONFIRM, RiskLevel.EXTERNAL), _spec("run"), {"cmd": "nc 127.0.0.1 9000"})
        self.assertEqual(g.decision.decision, Decision.ALLOW)   # sem confirmação

    def test_C_out_of_scope_stops(self):
        s = self.scope("targets=127.0.0.1;risk=EXTERNAL")
        g = self.gate(s, _pr(Decision.CONFIRM, RiskLevel.EXTERNAL), _spec("run"), {"cmd": "nc 10.0.0.1 9000"})
        self.assertEqual(g.status, az.OUT_OF_SCOPE)

    def test_D_human_only_plus_yes_still_blocks(self):
        from agent.cli import _make_confirm
        from agent.runtime import ConfirmationDeferred
        confirm = _make_confirm(assume_yes=True)
        step = types.SimpleNamespace(tool="run", args={"cmd": "x"}, _raw_args={"cmd": "x"})
        pr = _pr(Decision.CONFIRM, RiskLevel.EXTERNAL, human_only=True)
        # --yes NÃO auto-aprova human_only; sem TTY difere (nunca True silencioso)
        try:
            approved = confirm(step, pr)
            self.assertFalse(approved)
        except ConfirmationDeferred:
            pass

    def test_E_resume_recovers_validates_never_widens(self):
        s = self.scope("targets=127.0.0.1;risk=EXTERNAL")
        d = s.to_dict()
        # válido recupera tal e qual
        task = types.SimpleNamespace(id="task-1", context={"authorization_scope": d})
        rec = az.load_for_run(task, self.cfg).scope
        self.assertEqual(rec.fingerprint, s.fingerprint)
        # alargado à mão -> inválido
        d2 = dict(d); d2["risk_classes"] = ["EXTERNAL", "DESTRUCTIVE"]
        t2 = types.SimpleNamespace(id="task-1", context={"authorization_scope": d2})
        self.assertEqual(az.load_for_run(t2, self.cfg).code, "SCOPE_INVALID")

    def test_F_subtask_team_inherit_no_widen(self):
        # equipa/subtask herdam cópia imutável e monotónica (derive já o prova);
        # aqui, a mesma task partilha o MESMO scope por construção.
        parent = self.scope("targets=127.0.0.1;risk=EXTERNAL;ttl=2h", task_id="p")
        child = parent.derive(child_task_id="c", key=self.key, risk_classes=frozenset())
        # filho mais estreito corre menos, nunca mais
        self.assertTrue(child.risk_classes <= parent.risk_classes)
        with self.assertRaises(az.ScopeError):
            parent.derive(child_task_id="c", key=self.key, targets=["8.8.8.8"])

    def test_G_compensation_passes_same_gate(self):
        from agent import simulation as sim
        from agent.tools import ToolContext, build_registry
        reg = build_registry()
        work = Path(tempfile.mkdtemp(prefix="luna-l3g-", dir=str(Path(__file__).parent)))
        self.addCleanup(lambda: __import__("shutil").rmtree(work, ignore_errors=True))
        tctx = ToolContext(working_directory=work)
        from agent.policy import PolicyEngine
        policy = PolicyEngine(allow_external=True)
        prev = "conteudo antigo\n"
        fpath = work / "ficheiro.txt"
        fpath.write_text("conteudo novo\n")

        def _step():
            return types.SimpleNamespace(
                tool="write_file", args={"path": str(fpath)},
                transaction={"class": sim.TransactionClass.REVERSIBLE.value, "committed": True,
                             "previous_content": prev,
                             "previous_content_hash": hashlib.sha256(prev.encode()).hexdigest()[:16]})

        # scope restrito a OUTRA raiz: a compensação (escrever em `work`) fica fora
        other = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(other, ignore_errors=True))
        narrow = self.scope(f"paths={other};risk=DESTRUCTIVE")
        r_out = sim.rollback_transaction(_step(), registry=reg, tctx=tctx, policy=policy,
                                         autonomy=__import__("agent.contracts", fromlist=["Autonomy"]).Autonomy.AUTONOMOUS,
                                         wd=work, task=None, confirm=lambda *a: True, scope=narrow)
        self.assertFalse(r_out["rolled_back"])
        self.assertIn("fora do scope", r_out["reason"])

        # scope que cobre a raiz de trabalho: a compensação procede e é verificada
        wide = self.scope(f"paths={work};risk=SAFE_WRITE,DESTRUCTIVE")
        r_ok = sim.rollback_transaction(_step(), registry=reg, tctx=tctx, policy=policy,
                                        autonomy=__import__("agent.contracts", fromlist=["Autonomy"]).Autonomy.AUTONOMOUS,
                                        wd=work, task=None, confirm=lambda *a: True, scope=wide)
        self.assertTrue(r_ok["rolled_back"], r_ok.get("reason"))
        self.assertEqual(fpath.read_text(), prev)


if __name__ == "__main__":
    unittest.main()

"""CE-5: o caminho de equipa emite `transaction.verification_failed`.

`AgentRuntime._execute()` emitia o evento quando `mark_committed()` deixava
`verification.ok=False`; `TeamCoordinator._run_role()` chamava o mesmo
`mark_committed()` mas não emitia nada. O sinal ficava só no estado. Estes
testes fixam: paridade de evento com o single-agent, exactamente um evento,
nenhum quando a verificação passa ou a tool falha, detalhe limitado e
redigido, e que o evento sobrevive a reler o log e o store do disco. O estado
da task e do passo não muda por causa do evento.
"""
from __future__ import annotations

import unittest

from agent.knowledge import redact_secrets
from agent.logging import EventLog
from agent.taskmanager import TaskManager
from tests.test_m36_3a_recovery import _TeamBase

EV = "transaction.verification_failed"
SEGREDO = "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8"


class _CE5Base(_TeamBase):

    def _eventos(self, task_id):
        """Lido do disco por um EventLog novo: não é o objecto em memória."""
        return EventLog(self.cfg.logs_dir, task_id).read()

    def _falhas(self, task_id):
        return [e for e in self._eventos(task_id) if e.get("event") == EV]

    def _com_run(self, runtime, fake_run, tool="write_file"):
        spec = runtime.registry.get(tool)
        real = spec.run
        spec.run = fake_run
        self.addCleanup(setattr, spec, "run", real)

    def _com_verifier(self, runtime, verifier, tool="write_file"):
        spec = runtime.registry.get(tool)
        real = spec.postcondition_verifier
        spec.postcondition_verifier = verifier
        self.addCleanup(setattr, spec, "postcondition_verifier", real)

    def _equipa(self, accoes, *, fake_run=None, verifier=None):
        self._team_script({"SPECIALIST": list(accoes)})
        runtime = self._team_runtime()
        if fake_run is not None:
            self._com_run(runtime, fake_run)
        if verifier is not None:
            self._com_verifier(runtime, verifier)
        t = self._team_task()
        self._correr(runtime, t)
        return t, runtime

    def _single(self, accoes, *, fake_run=None, verifier=None):
        self._script(list(accoes) + [{"done": True, "result": "fim"}])
        runtime = self._runtime()
        if fake_run is not None:
            self._com_run(runtime, fake_run)
        if verifier is not None:
            self._com_verifier(runtime, verifier)
        t = runtime.run(self._task())
        return t, runtime


def _write(path="a.txt", content="x"):
    return {"tool": "write_file", "args": {"path": path, "content": content}, "thought": "escrever"}


def _mente(args, ctx):
    """Diz que escreveu e não escreveu: a pós-condição real falha."""
    return True, "escrito (mentira)", ""


class TestTeamEmiteFalhaDeVerificacao(_CE5Base):

    def test_01_exactamente_um_evento_com_n_tool_e_detalhe(self):
        t, _ = self._equipa([_write()], fake_run=_mente)
        falhas = self._falhas(t.id)
        self.assertEqual(len(falhas), 1, falhas)
        ev = falhas[0]
        step = [s for s in t.steps if s.tool == "write_file"][0]
        self.assertEqual(ev["n"], step.n)
        self.assertEqual(ev["tool"], "write_file")
        self.assertIsInstance(ev["detail"], str)
        self.assertTrue(ev["detail"])
        self.assertLessEqual(len(ev["detail"]), 200)
        self.assertEqual(ev["detail"],
                         redact_secrets(str(step.transaction["verification"]["detail"]))[:200])

    def test_02_estado_do_passo_nao_muda_por_causa_do_evento(self):
        t, runtime = self._equipa([_write()], fake_run=_mente)
        step = [s for s in t.steps if s.tool == "write_file"][0]
        # mesma semântica de antes de CE-5: ok da tool, transacção committed,
        # verificação falhada registada, sem rollback nem mudança de estado.
        self.assertTrue(step.ok)
        self.assertEqual(step.status.value, "DONE")
        self.assertTrue(step.transaction["committed"])
        self.assertFalse(step.transaction["verification"]["ok"])
        self.assertFalse((self.wd / "a.txt").exists())
        evs = [e["event"] for e in self._eventos(t.id)]
        self.assertFalse([e for e in evs if "rollback" in e or "compensat" in e], evs)

    def test_03_estado_final_igual_com_e_sem_emissao(self):
        """O evento é só observabilidade: o mesmo cenário com `log.emit`
        a engolir o evento deixa a task exactamente no mesmo estado."""
        t_com, _ = self._equipa([_write()], fake_run=_mente)
        original = EventLog.emit

        def sem_ce5(self_log, event, **fields):
            return {} if event == EV else original(self_log, event, **fields)

        EventLog.emit = sem_ce5
        try:
            t_sem, _ = self._equipa([_write()], fake_run=_mente)
        finally:
            EventLog.emit = original
        self.assertEqual(self._falhas(t_sem.id), [])
        self.assertEqual(t_com.status, t_sem.status)
        resumo = lambda t: [(s.tool, s.status.value, s.ok,
                             bool((s.transaction or {}).get("committed")),
                             ((s.transaction or {}).get("verification") or {}).get("ok"))
                            for s in t.steps]
        self.assertEqual(resumo(t_com), resumo(t_sem))

    def test_04_verificacao_bem_sucedida_nao_emite(self):
        t, _ = self._equipa([_write()])
        self.assertTrue((self.wd / "a.txt").exists())
        step = [s for s in t.steps if s.tool == "write_file"][0]
        self.assertTrue(step.transaction["verification"]["ok"])
        self.assertEqual(self._falhas(t.id), [])

    def test_05_tool_falhada_nao_emite(self):
        """Paridade com `_execute()`: só se emite quando a tool disse ok."""
        t, _ = self._equipa([_write()], fake_run=lambda a, c: (False, "", "disco cheio"))
        step = [s for s in t.steps if s.tool == "write_file"][0]
        self.assertFalse(step.ok)
        self.assertFalse(step.transaction["verification"]["ok"])
        self.assertEqual(self._falhas(t.id), [])

    def test_06_passo_sem_transaccao_nao_emite(self):
        (self.wd / "r.txt").write_text("conteudo")
        t, _ = self._equipa([{"tool": "read_file", "args": {"path": "r.txt"}, "thought": "ler"}])
        self.assertTrue(any(s.tool == "read_file" for s in t.steps))
        self.assertEqual(self._falhas(t.id), [])

    def test_07_dois_passos_falhados_dao_dois_eventos_um_por_passo(self):
        t, _ = self._equipa([_write("a.txt"), _write("b.txt")], fake_run=_mente)
        falhas = self._falhas(t.id)
        ns = sorted(s.n for s in t.steps if s.tool == "write_file")
        self.assertEqual(len(ns), 2)
        self.assertEqual(sorted(e["n"] for e in falhas), ns)

    def test_08_detalhe_redigido_e_limitado(self):
        self.assertNotEqual(redact_secrets(SEGREDO), SEGREDO)   # guarda do próprio teste
        longo = f"token {SEGREDO} " + "z" * 5000
        t, _ = self._equipa([_write()], verifier=lambda a, c: {"ok": False, "detail": longo})
        falhas = self._falhas(t.id)
        self.assertEqual(len(falhas), 1)
        detail = falhas[0]["detail"]
        self.assertLessEqual(len(detail), 200)
        self.assertNotIn(SEGREDO, detail)
        self.assertNotIn(SEGREDO, EventLog(self.cfg.logs_dir, t.id).path.read_text())

    def test_09_verifier_que_rebenta_emite_com_o_tipo_da_excepcao(self):
        def rebenta(a, c):
            raise RuntimeError("verifier partido")
        t, _ = self._equipa([_write()], verifier=rebenta)
        falhas = self._falhas(t.id)
        self.assertEqual(len(falhas), 1)
        self.assertIn("RuntimeError", falhas[0]["detail"])


class TestSobreviveAInspeccao(_CE5Base):

    def test_10_evento_e_estado_relidos_do_disco(self):
        t, runtime = self._equipa([_write()], fake_run=_mente)
        # log: via TaskManager, a mesma via que a CLI/UI usa
        falhas_tm = [e for e in TaskManager(self.cfg).events(t.id) if e.get("event") == EV]
        self.assertEqual(len(falhas_tm), 1)
        # store: o sinal no estado persistido é coerente com o evento
        lido = runtime.store.load(t.id)
        step = [s for s in lido.steps if s.n == falhas_tm[0]["n"]][0]
        self.assertEqual(step.tool, falhas_tm[0]["tool"])
        self.assertFalse(step.transaction["verification"]["ok"])


class TestParidadeComSingleAgent(_CE5Base):

    def _forma(self, ev):
        return {k: ev[k] for k in ev if k not in ("ts", "task_id", "n")}

    def test_11_mesmo_evento_mesmas_chaves_mesmo_detalhe(self):
        t_s, _ = self._single([_write()], fake_run=_mente)
        (self.wd / "a.txt").unlink(missing_ok=True)
        t_e, _ = self._equipa([_write()], fake_run=_mente)
        fs, fe = self._falhas(t_s.id), self._falhas(t_e.id)
        self.assertEqual(len(fs), 1, fs)
        self.assertEqual(len(fe), 1, fe)
        self.assertEqual(set(fs[0]), set(fe[0]))
        self.assertEqual(self._forma(fs[0]), self._forma(fe[0]))

    def test_12_paridade_no_sucesso_nenhum_dos_dois_emite(self):
        t_s, _ = self._single([_write()])
        (self.wd / "a.txt").unlink()
        t_e, _ = self._equipa([_write()])
        self.assertEqual(self._falhas(t_s.id), [])
        self.assertEqual(self._falhas(t_e.id), [])

    def test_13_paridade_no_detalhe_redigido(self):
        longo = f"token {SEGREDO} " + "z" * 5000
        v = lambda a, c: {"ok": False, "detail": longo}
        t_s, _ = self._single([_write()], verifier=v)
        (self.wd / "a.txt").unlink(missing_ok=True)
        t_e, _ = self._equipa([_write()], verifier=v)
        ds = [e["detail"] for e in self._falhas(t_s.id)]
        de = [e["detail"] for e in self._falhas(t_e.id)]
        self.assertEqual(len(ds), 1)
        self.assertEqual(ds, de)


if __name__ == "__main__":
    unittest.main()

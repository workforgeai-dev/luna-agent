"""Exit code de processo como evidência estrutural de falha (M19).

DEFEITO QUE ISTO CORRIGE. `_run()` devolve `(ok, out, err)` e deita fora o
returncode. Um `pytest` vermelho escreve o relatório em stdout e deixa o
stderr VAZIO, por isso `classify_failure()`, que só lê `step.error`, não tinha
sinal nenhum e devolvia UNKNOWN; `cause_key()` nunca recebia `cause`, por isso
TODO o `run` falhado colapsava em `run:UNKNOWN:`. Consequência medida no
piloto M35: a primeira execução vermelha gastava RESEARCH (que é no-op), a
segunda escalava, e ESCALATE chama `_hierarchy_fail_node()`. Um teste vermelho
esperado matava o nó que o ia corrigir.

O que aqui se prende:

    pytest que CORREU e deu vermelho (rc=1)     -> resultado de validação
    pytest que NÃO produziu veredicto (2/4/5)   -> continua em failure intelligence
    rc=2, rc=4 e rc=5                           -> orçamentos de causa separados
    falha já classificada por step.error        -> precedência intacta
"""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("AI_MEMORY", "0")
os.environ.setdefault("AI_DOCUMENTS", "0")
os.environ.setdefault("AI_RAG", "0")

import agent.runtime as rt                                      # noqa: E402
from agent import failure_intelligence as fi                    # noqa: E402
from agent import tools as T                                    # noqa: E402
from agent.config import AgentConfig                            # noqa: E402
from agent.contracts import Decision, RiskLevel, Step, StepStatus, Task  # noqa: E402
from agent.runtime import AgentRuntime                          # noqa: E402
from agent.tools import ToolContext, ToolSpec                   # noqa: E402

PYTEST = f"{sys.executable} -m pytest"


def _task():
    return Task(request="corrige os testes", working_directory="/tmp")


def _step(n=1, tool="run", command="pytest -q", ok=False, error="", exit_code=None,
          status=StepStatus.FAILED, args=None, simulation=None, transaction=None):
    return Step(n=n, description="d", tool=tool,
                args=args if args is not None else {"command": command},
                status=status, decision=Decision.ALLOW, ok=ok, error=error,
                exit_code=exit_code, simulation=simulation or {},
                transaction=transaction or {})


def _spec(name="run", read_only=False, idempotent=None):
    return ToolSpec(name=name, description="d", risk_level=RiskLevel.SAFE_WRITE,
                    read_only=read_only, run=lambda a, c: (True, "", ""), idempotent=idempotent)


class _Cfg:
    max_repair_attempts_per_cause = 2


# ---------------------------------------------------------------------------
# 1-4. A ORIGEM: _run() emite o returncode, e SÓ quando houve mesmo processo
# ---------------------------------------------------------------------------
class TestRunEmiteProcessResult(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ctx = ToolContext(working_directory=Path(self.tmp.name))

    def tearDown(self):
        self.tmp.cleanup()

    def test_1_rc_nao_zero_emite_returncode(self):
        ok, out, err = T._run({"command": "exit 1"}, self.ctx)
        self.assertFalse(ok)
        ev = self.ctx.take_structured()
        self.assertEqual(len(ev), 1)
        e = ev[0]
        # contrato M26.1 preservado (campos originais) + proveniência P0-B
        self.assertEqual(e["kind"], "process_result")
        self.assertEqual(e["returncode"], 1)
        self.assertEqual(e["command"], "exit 1")
        self.assertEqual(e["isolation"], "bubblewrap")
        self.assertIs(e["network"], False)
        self.assertIn("verificado", e["probe"])
        self.assertGreater(e["limits"]["mem_bytes"], 0)

    def test_2_rc_zero_tambem_emite(self):
        # o passo bem sucedido também precisa do valor: sem ele, `exit_code`
        # ficava None em metade dos passos e deixava de ser um facto do Step.
        ok, out, err = T._run({"command": "true"}, self.ctx)
        self.assertTrue(ok)
        ev = self.ctx.take_structured()
        self.assertEqual(ev[0]["returncode"], 0)
        self.assertIsInstance(ev[0]["returncode"], int)

    def test_3_recusa_antes_do_subprocess_nao_emite(self):
        # segredo a ser escrito para ficheiro: recusado ANTES de executar.
        ok, out, err = self._run_recusado()
        self.assertFalse(ok)
        self.assertEqual(self.ctx.take_structured(), [],
                         "sem processo executado não pode haver exit_code")

    def _run_recusado(self):
        cmd = 'echo "AKIAIOSFODNN7EXAMPLE" > creds.txt'
        return T._run({"command": cmd}, self.ctx)

    def test_3b_cd_fora_do_projeto_nao_emite(self):
        ok, out, err = T._run({"command": "cd /etc && ls"}, self.ctx)
        self.assertFalse(ok)
        self.assertEqual(self.ctx.take_structured(), [])

    def test_4_timeout_nao_emite(self):
        ctx = ToolContext(working_directory=Path(self.tmp.name), timeout=1)
        ok, out, err = T._run({"command": "sleep 5"}, ctx)
        self.assertFalse(ok)
        self.assertIn("timeout", err)
        self.assertEqual(ctx.take_structured(), [],
                         "um processo morto por timeout não tem exit code conhecido")

    def test_4b_contrato_toolspec_intacto(self):
        # o returncode sai pelo canal estruturado exactamente para não mexer
        # na assinatura que 12 tools e os adaptadores MCP partilham.
        spec = T.build_registry()["run"]
        ok, out, err = spec.run({"command": "exit 3"}, self.ctx)
        self.assertEqual((ok, out, err), (False, "", ""))
        self.assertEqual(self.ctx.take_structured()[0]["returncode"], 3)


# ---------------------------------------------------------------------------
# 5-6. PERSISTÊNCIA: o valor sobrevive ao checkpoint, e o checkpoint antigo
#      continua legível
# ---------------------------------------------------------------------------
class TestStepRoundTrip(unittest.TestCase):

    def test_5_serializacao_e_desserializacao_preservam_exit_code(self):
        t = _task()
        t.steps = [_step(n=1, exit_code=2), _step(n=2, exit_code=0), _step(n=3, exit_code=None)]
        d = t.to_dict()
        self.assertEqual([s["exit_code"] for s in d["steps"]], [2, 0, None])
        back = Task.from_dict(d)
        self.assertEqual([s.exit_code for s in back.steps], [2, 0, None])

    def test_6_checkpoint_antigo_sem_exit_code_continua_legivel(self):
        t = _task()
        t.steps = [_step(n=1, exit_code=5)]
        d = t.to_dict()
        for s in d["steps"]:
            s.pop("exit_code")          # exactamente a forma gravada antes desta missão
        back = Task.from_dict(d)
        self.assertEqual(len(back.steps), 1)
        self.assertIsNone(back.steps[0].exit_code)
        # e um Step assim continua a passar por toda a cadeia sem sinal novo
        self.assertEqual(fi.cause_key(back.steps[0], "UNKNOWN"), "run:UNKNOWN:")


# ---------------------------------------------------------------------------
# 7. GRANULARIDADE DE CAUSA
# ---------------------------------------------------------------------------
class TestCauseKey(unittest.TestCase):

    def test_7a_rcs_diferentes_dao_chaves_diferentes(self):
        k2 = fi.cause_key(_step(exit_code=2), "UNKNOWN")
        k4 = fi.cause_key(_step(exit_code=4), "UNKNOWN")
        k5 = fi.cause_key(_step(exit_code=5), "UNKNOWN")
        self.assertEqual((k2, k4, k5),
                         ("run:UNKNOWN:exit2", "run:UNKNOWN:exit4", "run:UNKNOWN:exit5"))
        self.assertEqual(len({k2, k4, k5}), 3)

    def test_7b_mesmo_rc_da_mesma_chave(self):
        self.assertEqual(fi.cause_key(_step(exit_code=2), "UNKNOWN"),
                         fi.cause_key(_step(exit_code=2), "UNKNOWN"))

    def test_7c_numero_do_passo_e_comando_nao_entram_na_chave(self):
        # a chave tem de ser estável entre tentativas: o executor varia as
        # flags e o caminho da mesma sonda a cada tentativa.
        a = _step(n=3, command="pytest -q", exit_code=2)
        b = _step(n=41, command="pytest tests/ -x --tb=short", exit_code=2)
        self.assertEqual(fi.cause_key(a, "UNKNOWN"), fi.cause_key(b, "UNKNOWN"))

    def test_7d_run_sem_exit_code_mantem_comportamento_anterior(self):
        self.assertEqual(fi.cause_key(_step(exit_code=None), "UNKNOWN"), "run:UNKNOWN:")
        self.assertEqual(fi.cause_key(_step(exit_code=None), "INFRASTRUCTURE"),
                         "run:INFRASTRUCTURE:")

    def test_7e_tools_nao_run_mantem_comportamento_anterior(self):
        s = _step(tool="read_file", args={"path": "x.txt"}, exit_code=2)
        self.assertEqual(fi.cause_key(s, "ARGUMENT"), "read_file:ARGUMENT:")

    def test_7f_cause_explicito_continua_a_ganhar(self):
        s = _step(exit_code=2)
        self.assertEqual(fi.cause_key(s, "UNKNOWN", "motivo"), "run:UNKNOWN:motivo")

    def test_7g_chave_continua_limitada_a_160(self):
        s = _step(tool="t" * 400, exit_code=2)
        self.assertEqual(len(fi.cause_key(s, "UNKNOWN")), 160)


# ---------------------------------------------------------------------------
# 8-9, 14-15. A PORTA DO rc=1, e a precedência que ela NÃO pode engolir
# ---------------------------------------------------------------------------
class TestVerdictoVermelho(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.tctx = ToolContext(working_directory=Path(self.tmp.name))
        self.cfg = _Cfg()

    def tearDown(self):
        self.tmp.cleanup()

    def _after(self, step, task=None):
        return fi.after_step_failure(task or _task(), step, spec=_spec(),
                                     tctx=self.tctx, config=self.cfg)

    def test_8_rc1_com_stderr_vazio_da_none_sem_attempts(self):
        t = _task()
        out = self._after(_step(command=f"{PYTEST} -q", exit_code=1, error=""), task=t)
        self.assertEqual(out["strategy"], "NONE")
        self.assertEqual(fi.state(t)["attempts_by_cause"], {},
                         "um veredicto de teste não gasta orçamento de reparação")
        self.assertEqual(fi.state(t)["repairs"], [])

    def test_9_rc1_repetido_nunca_escala(self):
        t = _task()
        for n in range(1, 8):
            out = self._after(_step(n=n, command=f"{PYTEST} -q", exit_code=1), task=t)
            self.assertEqual(out["strategy"], "NONE")
        self.assertEqual(fi.state(t)["attempts_by_cause"], {})
        self.assertNotIn("run:UNKNOWN:", fi.state(t)["attempts_by_cause"])

    def test_9b_py_compile_tambem_e_sonda(self):
        out = self._after(_step(command=f"{sys.executable} -m py_compile x.py", exit_code=1))
        self.assertEqual(out["strategy"], "NONE")

    def test_9c_run_qualquer_com_rc1_nao_e_veredicto(self):
        # a porta é estreita de propósito: `false` não é uma sonda de testes.
        out = self._after(_step(command="false", exit_code=1))
        self.assertNotEqual(out["strategy"], "NONE")
        self.assertEqual(out["failure_class"], "UNKNOWN")

    def test_9d_pytest_como_argumento_nao_e_sonda(self):
        # achado do verifier: is_probe_step() casa a substring "pytest" em
        # QUALQUER posição. Um `pip install` falhado escreve o erro em stdout,
        # logo rc=1 + stderr vazio — seria engolido para sempre pela porta.
        for cmd in ("pip install pytest-xdist",
                    "grep -l pytest agent/*.py",
                    "rm -rf .pytest_cache",
                    "cat pytest.ini",
                    "grep -rn py_compile agent/"):
            with self.subTest(cmd=cmd):
                out = self._after(_step(command=cmd, exit_code=1))
                self.assertNotEqual(out["strategy"], "NONE", cmd)

    def test_9e_invocacoes_reais_de_pytest_continuam_a_ser_sonda(self):
        for cmd in ("pytest -q", "pytest", f"{PYTEST} tests/",
                    ".venv/bin/pytest -x", "/usr/bin/pytest3 -q",
                    "cd /tmp && pytest -q", "uv run pytest -q"):
            with self.subTest(cmd=cmd):
                out = self._after(_step(command=cmd, exit_code=1))
                self.assertEqual(out["strategy"], "NONE", cmd)

    def test_14_rc1_com_remote_failed_continua_remote(self):
        s = _step(command=f"{PYTEST} -q", exit_code=1,
                  error="[REMOTE_FAILED] worker perdeu ligação")
        self.assertEqual(fi.classify_failure(_task(), s, spec=_spec()), "REMOTE")
        self.assertNotEqual(self._after(s)["strategy"], "NONE")

    def test_15_rc1_com_erro_de_recurso_ou_infraestrutura_mantem_classificacao(self):
        for err, esperado in (("Cannot allocate memory", "RESOURCE"),
                              ("out of memory", "RESOURCE"),
                              ("connection refused", "INFRASTRUCTURE"),
                              ("request timeout after 30s", "INFRASTRUCTURE")):
            with self.subTest(err=err):
                s = _step(command=f"{PYTEST} -q", exit_code=1, error=err)
                self.assertEqual(fi.classify_failure(_task(), s, spec=_spec()), esperado)
                out = self._after(s)
                self.assertNotEqual(out["strategy"], "NONE")
                self.assertEqual(out["failure_class"], esperado)

    def test_15b_stderr_so_com_espacos_continua_a_ser_veredicto(self):
        self.assertEqual(self._after(_step(command=f"{PYTEST} -q", exit_code=1,
                                           error="  \n ")) ["strategy"], "NONE")

    def test_15c_passo_ok_nunca_passa_pela_porta(self):
        out = self._after(_step(command=f"{PYTEST} -q", exit_code=1, ok=True,
                                status=StepStatus.DONE))
        self.assertEqual(out["strategy"], "NONE")   # pelo guarda antigo, não pelo novo


# ---------------------------------------------------------------------------
# 10-13. O QUE CONTINUA A TER DIREITO A FAILURE INTELLIGENCE
# ---------------------------------------------------------------------------
class TestSondaSemVeredicto(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.tctx = ToolContext(working_directory=Path(self.tmp.name))
        self.cfg = _Cfg()

    def tearDown(self):
        self.tmp.cleanup()

    def _after(self, task, step):
        return fi.after_step_failure(task, step, spec=_spec(), tctx=self.tctx, config=self.cfg)

    # CONTRATO NOVO (M36.3b) nos quatro testes abaixo. Escreveram-se com o
    # contrato antigo — UNKNOWN escolhia RESEARCH à primeira ocorrência — e a
    # implementação nova prova que esse RESEARCH: (1) não produzia acção
    # nenhuma (build_repair_action() devolve None para RESEARCH), (2) não
    # observava nada de novo (nenhuma sonda determinística aplicável a um
    # `run` sem stdout e sem `path`), (3) gastava mesmo assim uma tentativa do
    # orçamento da causa, condenando a ocorrência seguinte. O que cada teste
    # media — a SEPARAÇÃO de causas por exit code — continua medido, agora no
    # registo que sobrevive ao contrato novo (`repairs[].cause_key` e
    # `research_by_cause`), porque ESCALATE deixou de gastar orçamento.

    def test_10_rc2_continua_unknown_com_chave_exit2(self):
        t = _task()
        s = _step(command=f"{PYTEST} -q", exit_code=2)
        self.assertEqual(fi.classify_failure(t, s, spec=_spec()), "UNKNOWN")
        out = self._after(t, s)
        self.assertEqual(out["failure_class"], "UNKNOWN")
        self.assertEqual(out["strategy"], "ESCALATE")
        self.assertIn("sem investigação determinística", out["reason"])
        self.assertEqual(fi.state(t)["attempts_by_cause"], {},
                         "uma causa que ninguém pode investigar não gasta orçamento")
        self.assertEqual([r["cause_key"] for r in fi.state(t)["repairs"]],
                         ["run:UNKNOWN:exit2"])

    def test_11_rc2_repetido_mantem_a_chave_e_nao_gasta_orcamento(self):
        t = _task()
        primeiro = self._after(t, _step(n=1, command=f"{PYTEST} -q", exit_code=2))
        segundo = self._after(t, _step(n=2, command=f"{PYTEST} -q", exit_code=2))
        self.assertEqual((primeiro["strategy"], segundo["strategy"]),
                         ("ESCALATE", "ESCALATE"))
        self.assertEqual(fi.state(t)["attempts_by_cause"], {})
        self.assertEqual([r["cause_key"] for r in fi.state(t)["repairs"]],
                         ["run:UNKNOWN:exit2", "run:UNKNOWN:exit2"])

    def test_12_rc5_nao_interfere_com_o_contador_de_rc2(self):
        # o exit code separa as causas, e continua a separá-las depois de
        # `stdout_scan` ter sido removido como sonda (auditoria de M36.3b):
        # um `run` sem `path` não tem investigação nenhuma aplicável, logo
        # cada rc escala à primeira ocorrência, cada um com a SUA chave.
        t = _task()
        s2 = _step(n=1, command=f"{PYTEST} -q", exit_code=2)
        s2.output = "collected 0 items / 1 error"
        self.assertEqual(self._after(t, s2)["strategy"], "ESCALATE")
        s5 = _step(n=2, command=f"{PYTEST} -q", exit_code=5)
        s5.output = "no tests ran"
        self.assertEqual(self._after(t, s5)["strategy"], "ESCALATE")
        self.assertEqual(fi.state(t)["research_by_cause"], {},
                         "stdout não é sonda: não há investigação a registar")
        self.assertEqual([r["cause_key"] for r in fi.state(t)["repairs"]],
                         ["run:UNKNOWN:exit2", "run:UNKNOWN:exit5"],
                         "rc=5 é outra causa e tem a sua própria entrada")
        self.assertEqual(fi.state(t)["attempts_by_cause"], {},
                         "escalar não é reparar")
        # e o inverso: o segundo rc=2 mantém a sua chave, sem colapsar com rc=5
        s2b = _step(n=3, command=f"{PYTEST} -q", exit_code=2)
        s2b.output = "collected 0 items / 1 error"
        self.assertEqual(self._after(t, s2b)["strategy"], "ESCALATE")
        self.assertEqual([r["cause_key"] for r in fi.state(t)["repairs"]][-1],
                         "run:UNKNOWN:exit2")

    def test_13_rc4_nao_e_convertido_em_argument_nesta_versao(self):
        # ARGUMENT é a classe semanticamente certa para um usage error, mas
        # ARGUMENT -> CORRECT_ARGUMENTS -> build_repair_action() exige
        # args["path"], que um `run` não tem; devolveria None e
        # after_step_failure() converte None em ESCALATE à PRIMEIRA ocorrência.
        # M36.3b: UNKNOWN com stderr preenchido também escala à primeira, por
        # outra razão — a cascata de padrões já leu esse stderr e não há mais
        # canal por ler. A diferença face ao contrato antigo é só ter deixado
        # de gastar uma tentativa do orçamento a fingir que investigava.
        t = _task()
        s = _step(command=f"{PYTEST} --flag-inexistente", exit_code=4,
                  error="error: unrecognized arguments: --flag-inexistente")
        self.assertEqual(fi.classify_failure(t, s, spec=_spec()), "UNKNOWN")
        out = self._after(t, s)
        self.assertEqual(out["failure_class"], "UNKNOWN")
        self.assertEqual(out["strategy"], "ESCALATE")
        self.assertEqual(fi.state(t)["attempts_by_cause"], {})
        self.assertEqual([r["cause_key"] for r in fi.state(t)["repairs"]],
                         ["run:UNKNOWN:exit4"])

    def test_13b_taxonomia_nao_cresceu(self):
        self.assertEqual(len(fi.FAILURE_CLASS), 21)
        self.assertNotIn("TEST_FAILURE", fi.FAILURE_CLASS)


# ---------------------------------------------------------------------------
# CADEIA COMPLETA: subprocess -> tool -> runtime -> Step -> failure intelligence
# ---------------------------------------------------------------------------
class TestCadeiaReal(unittest.TestCase):
    """Sem mocks entre o `subprocess` e o `Step`: o pytest é mesmo executado."""

    def _runtime(self, tmp, actions):
        cfg = AgentConfig(state_root=Path(tmp).with_name(Path(tmp).name + "-state"))
        cfg.mcp_enabled = False
        cfg.rag_enabled = False
        cfg = cfg.ensure()
        seq = list(actions)
        rt.make_plan = lambda llm, request, context: ["passo"]

        def fake_next(llm, request, plan_, registry, history, **_):
            return seq.pop(0) if seq else {"done": True, "result": "fim"}

        rt.next_action = fake_next
        return AgentRuntime(cfg, lambda step, decision: True)

    def _corre(self, tmp, ficheiro, conteudo):
        (Path(tmp) / ficheiro).write_text(conteudo, encoding="utf-8")
        runtime = self._runtime(tmp, [{"thought": "corre os testes", "tool": "run",
                                      "args": {"command": f"{PYTEST} {ficheiro} -q"}}])
        task = runtime.run(Task(request="corre os testes", working_directory=tmp))
        return task, task.steps[0]

    def test_rc1_chega_ao_step_e_nao_gasta_reparacao(self):
        with tempfile.TemporaryDirectory() as tmp:
            task, s = self._corre(tmp, "test_vermelho.py", "def test_x():\n    assert 1 == 2\n")
            self.assertEqual(s.status, StepStatus.FAILED)
            self.assertEqual(s.exit_code, 1)
            self.assertEqual(s.error, "", "pytest vermelho não escreve em stderr")
            self.assertIn("assert", s.output)
            self.assertEqual(fi.state(task)["attempts_by_cause"], {})
            self.assertEqual(fi.state(task)["repairs"], [])

    def test_rc2_chega_ao_step_com_chave_propria(self):
        with tempfile.TemporaryDirectory() as tmp:
            task, s = self._corre(tmp, "test_import.py",
                                  "import modulo_que_nao_existe_de_todo\n\ndef test_y():\n    pass\n")
            self.assertEqual(s.exit_code, 2)
            # M36.3b: a chave própria por exit code continua a ser o ponto, mas
            # o registo onde sobrevive passou a ser `repairs` — um UNKNOWN que
            # acaba em ESCALATE já não gasta orçamento, e depois da auditoria
            # um `run` (sem `path`) também já não tem sonda nenhuma.
            self.assertIn("run:UNKNOWN:exit2",
                          [r["cause_key"] for r in fi.state(task)["repairs"]])
            self.assertEqual(fi.state(task)["research_by_cause"], {})

    def test_rc5_chega_ao_step_com_chave_propria(self):
        with tempfile.TemporaryDirectory() as tmp:
            task, s = self._corre(tmp, "test_vazio.py", "# sem testes nenhuns\n")
            self.assertEqual(s.exit_code, 5)
            self.assertIn("run:UNKNOWN:exit5",
                          [r["cause_key"] for r in fi.state(task)["repairs"]])
            self.assertEqual(fi.state(task)["research_by_cause"], {})

    def test_process_result_nunca_chega_ao_pipeline_multimodal(self):
        with tempfile.TemporaryDirectory() as tmp:
            visto = []
            runtime = self._runtime(tmp, [{"tool": "run", "args": {"command": "echo olá"}}])
            runtime._wire_multimodal = lambda *a, **k: visto.append((a, k))
            task = runtime.run(Task(request="x", working_directory=tmp))
            self.assertEqual(task.steps[0].exit_code, 0)
            self.assertEqual(visto, [],
                             "process_result não é observação de media e não pode "
                             "acordar o pipeline multimodal num passo sem media")

    def test_exit_code_sobrevive_ao_checkpoint_real(self):
        with tempfile.TemporaryDirectory() as tmp:
            task, s = self._corre(tmp, "test_vermelho2.py", "def test_x():\n    assert False\n")
            self.assertEqual(Task.from_dict(task.to_dict()).steps[0].exit_code, 1)


# ---------------------------------------------------------------------------
# O que o pytest REALMENTE devolve, medido e não assumido
# ---------------------------------------------------------------------------
class TestExitCodesDoPytest(unittest.TestCase):
    """Se uma versão futura do pytest mudar estes códigos, o discriminante
    deixa de ser válido e é aqui que se vê, em vez de no comportamento."""

    def _rc(self, tmp, nome, conteudo, extra=""):
        (Path(tmp) / nome).write_text(conteudo, encoding="utf-8")
        r = subprocess.run(f"{PYTEST} {nome} -q {extra}", shell=True, cwd=tmp,
                           capture_output=True, text=True, timeout=120)
        return r.returncode

    def test_codigos_observados(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(self._rc(tmp, "test_a.py", "def test_x():\n    assert 1 == 2\n"), 1)
            self.assertEqual(self._rc(tmp, "test_b.py", "import nao_existe_mesmo\n"), 2)
            self.assertEqual(self._rc(tmp, "test_c.py", "# vazio\n"), 5)
            self.assertEqual(self._rc(tmp, "test_d.py", "def test_x():\n    pass\n",
                                      extra="--flag-que-nao-existe"), 4)


if __name__ == "__main__":
    unittest.main()

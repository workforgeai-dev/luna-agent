"""FASE 7B: qualidade da resposta final (agent/cli.py::_render_final/_headline).

A resposta é uma REPRESENTAÇÃO do estado: deriva de task.status, validação e
passos registados — nunca decide o estado nem lê o texto do modelo como prova.
Casos A-H da secção 10 do pedido, mais as invariantes de §2/§7/§13.
"""
from __future__ import annotations

import contextlib
import copy
import io

from agent import cli
from agent.contracts import Step, StepStatus, Task, TaskState
from agent.policy import RiskLevel

_INTERNOS = ("PolicyEngine", "Broker", "ToolSpec", "Traceback", "[READ_ONLY]",
             "[SAFE_WRITE]", "[DESTRUCTIVE]", "[EXTERNAL]", "[PRIVILEGED]")
_INFRA = ("[infrastructure] desfecho de skill falhou: KnowledgeUnavailable: "
          "PUT /collections/ai_skills: <urlopen error [Errno 111] Connection refused>")


def _step(n, tool, args, risk, status=StepStatus.DONE, ok=True, **kw):
    return Step(n=n, description="x", tool=tool, args=args, risk=risk, status=status, ok=ok, **kw)


def _task(status, steps=(), verdict=None, checks=None, result="", **kw):
    t = Task(request="r", working_directory="/tmp")
    t.status = status
    t.steps = list(steps)
    t.result = result
    if verdict:
        t.validation = {"verdict": verdict, "checks": checks or [], "limitations": []}
    for k, v in kw.items():
        setattr(t, k, v)
    return t


def _render(t, verbose=False, mode=""):
    antes = copy.deepcopy((t.status, t.validation, t.errors, t.context))
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        cli._render_final(t, verbose=verbose, mode=mode)
    # §13: a redacção nunca decide nem altera o estado
    assert (t.status, t.validation, t.errors, t.context) == antes
    return buf.getvalue()


def _sem_internos(out):
    for s in _INTERNOS:
        assert s not in out, s


_ESCRITA = _step(1, "write_file", {"path": "report.txt", "content": "ola"}, RiskLevel.SAFE_WRITE)
_CONTEUDO = [{"check": "entregavel:report.txt", "ok": True, "level": "existence"},
             {"check": "conteudo:report.txt#has_text:ola", "ok": True, "level": "content"}]


def test_a_completed_simples_e_factual_e_curto():
    out = _render(_task(TaskState.COMPLETED, [_ESCRITA], "PASS", _CONTEUDO,
                        result="Criei report.txt com o texto indicado."))
    assert "● COMPLETED  Concluído e verificado." in out
    assert "Criei report.txt com o texto indicado." in out
    assert "Erros" not in out and "falh" not in out.lower()
    assert "entregavel:report.txt" not in out          # ids de checks = diagnóstico
    _sem_internos(out)


def test_b_completed_verificado_com_infra_pos_tarefa_em_baixo():
    t = _task(TaskState.COMPLETED, [_ESCRITA], "PASS", _CONTEUDO, result="Feito.",
              errors=[_INFRA, _INFRA.replace("desfecho de skill", "registo de desfecho")])
    out = _render(t)
    assert "Concluído e verificado." in out
    assert "Erros:" not in out and "urlopen" not in out and "/collections" not in out
    assert "falharam 2 registo(s) internos" in out and "não afectam este resultado" in out
    det = _render(t, verbose=True)                     # o detalhe continua acessível
    assert "Erros:" in det and "desfecho de skill falhou" in det


def test_b2_erro_de_ferramenta_numa_task_concluida_continua_visivel():
    t = _task(TaskState.COMPLETED, [_ESCRITA], "PASS", _CONTEUDO,
              errors=["[tool] run: comando inexistente"])
    assert "Erros:\n  [tool] run: comando inexistente" in _render(t)


def test_c_waiting_confirmation_nada_executado():
    t = _task(TaskState.WAITING_CONFIRMATION,
              [_step(1, "run", {"command": "curl -s http://example.org"}, RiskLevel.EXTERNAL,
                     status=StepStatus.PENDING, ok=None)],
              pending_confirmation={"tool": "run", "risk": "EXTERNAL",
                                    "reason": "EXTERNAL: exige confirmação explícita",
                                    "args": {"command": "curl -s http://example.org"}})
    out = _render(t)
    assert "À espera da tua confirmação. Nada foi alterado ainda." in out
    assert "Pendente: run(command=curl -s http://example.org)" in out
    assert "porque pode aceder à rede" in out and f"ai --resume {t.id}" in out
    _sem_internos(out)


def test_c2_confirmacao_recusada_nao_executou():
    t = _task(TaskState.INCOMPLETE,
              [_step(1, "run", {"command": "rm a.log"}, RiskLevel.DESTRUCTIVE,
                     status=StepStatus.SKIPPED, ok=False, error="não confirmado pelo utilizador")])
    assert "Incompleto: o objectivo não ficou provado. Nada foi alterado." in _render(t)


def test_c3_motivo_especifico_da_policy_e_mantido():
    t = _task(TaskState.WAITING_CONFIRMATION, pending_confirmation={
        "tool": "write_file", "risk": "SAFE_WRITE", "args": {"path": "a.txt"},
        "reason": "pedido informativo não autoriza sobrescrever ficheiro existente"})
    assert "porque pedido informativo não autoriza sobrescrever" in _render(t)


def test_d_incomplete_executado_sem_prova_diz_o_que_foi_feito():
    t = _task(TaskState.INCOMPLETE, [_step(1, "write_file", {"path": "app.py"}, RiskLevel.SAFE_WRITE)],
              "EXECUTED", result="Corrigi o campo.",
              context={"executive": {"verification_reason": "conteúdo derivado não verificado: app.py"}})
    out = _render(t)
    assert ("Incompleto: o objectivo não ficou provado. Escrevi app.py."
            in out)
    assert "Porquê: conteúdo derivado não verificado: app.py" in out
    assert "Resultado reportado (não confirmado):" in out
    assert "Concluído" not in out
    _sem_internos(out)


def test_d2_run_destrutivo_feito_e_verificacao_falhada():
    # delete_yes: o rm correu (ok) e a verificação final falhou
    t = _task(TaskState.INCOMPLETE, [
        _step(1, "run", {"command": "ls -l lixo.tmp"}, RiskLevel.READ_ONLY),
        _step(2, "run", {"command": "rm lixo.tmp"}, RiskLevel.DESTRUCTIVE),
        _step(3, "run", {"command": "ls -la | grep lixo.tmp"}, RiskLevel.READ_ONLY,
              status=StepStatus.FAILED, ok=False)], "FAIL")
    h = cli._headline(t)
    assert h.endswith("Corri `rm lixo.tmp`.")
    assert "ls -l" not in h                             # leituras não são alterações


def test_d3_run_com_risco_conservador_nao_e_afirmado_como_alteracao():
    # en_ports (bench FASE 7B): `netstat` é SAFE_WRITE por omissão conservadora
    # da policy; afirmar «alterações feitas» seria falso. Diz-se só que correu.
    t = _task(TaskState.INCOMPLETE, [
        _step(1, "run", {"command": "ss -tuln"}, RiskLevel.READ_ONLY),
        _step(2, "run", {"command": "lsof -i | grep LISTEN"}, RiskLevel.SAFE_WRITE,
              status=StepStatus.FAILED, ok=False),
        _step(3, "run", {"command": "netstat -tuln"}, RiskLevel.SAFE_WRITE)])
    h = cli._headline(t)
    assert "Alteraç" not in h
    assert h.endswith("Corri `netstat -tuln`. "
                      "Não consegui determinar com segurança se houve alteração.")


def test_e_failed_com_passo_mutante_falhado_e_indeterminado():
    t = _task(TaskState.FAILED, [_step(1, "run", {"command": "mv a b"}, RiskLevel.DESTRUCTIVE,
                                       status=StepStatus.FAILED, ok=False, error="timeout")],
              errors=["[tool] run: timeout"])
    out = _render(t)
    assert "Falhou. Não consegui determinar com segurança se houve alteração." in out
    assert "Erros:\n  [tool] run: timeout" in out       # FAILED nunca escondido
    assert "Concluído" not in out


def test_e2_failed_sem_efeitos_diz_que_nada_mudou():
    t = _task(TaskState.FAILED, [_step(1, "read_file", {"path": "x"}, RiskLevel.READ_ONLY,
                                       status=StepStatus.FAILED, ok=False)])
    assert cli._headline(t) == "Falhou. Nada foi alterado."


def test_e3_efeitos_feitos_mais_um_incerto():
    t = _task(TaskState.FAILED, [_ESCRITA, _step(2, "delete", {"path": "b"}, RiskLevel.DESTRUCTIVE,
                                                 status=StepStatus.RUNNING, ok=None)])
    assert cli._headline(t) == ("Falhou. Escrevi report.txt. "
                                "Não consegui determinar com segurança se houve mais alterações.")


def test_e3b_mesmo_ficheiro_reescrito_aparece_uma_vez():
    # leak_py (bench FASE 7B): 5 write_file ao mesmo cache.py
    t = _task(TaskState.INCOMPLETE, [_step(i, "write_file", {"path": "cache.py"}, RiskLevel.SAFE_WRITE)
                                     for i in range(1, 6)])
    assert cli._headline(t) == "Incompleto: o objectivo não ficou provado. Escrevi cache.py."


def test_e4_worker_lost_rollback_e_risco_desconhecido_sao_indeterminados():
    perdido = _task(TaskState.FAILED, context={"execution_outcome": {"cause": "worker_lost"}})
    assert "não consegui determinar" in cli._headline(perdido).lower()
    compensado = _task(TaskState.FAILED, [_step(1, "write_file", {"path": "a"}, RiskLevel.SAFE_WRITE,
                                                transaction={"rollback": {"status": "DONE"}})])
    assert "não consegui determinar" in cli._headline(compensado).lower()
    sem_risco = _task(TaskState.INCOMPLETE, [_step(1, "mcp_x", {}, None)])
    assert "não consegui determinar" in cli._headline(sem_risco).lower()


def test_f_follow_up_concluido_e_proporcional():
    t = _task(TaskState.COMPLETED, [_step(1, "write_file", {"path": "b.txt"}, RiskLevel.SAFE_WRITE)],
              "PASS", [{"check": "conteudo:b.txt#has_text:dois", "ok": True, "level": "content"}],
              result="Feito. Apliquei a mesma alteração a b.txt.")
    out = _render(t)
    linhas = [ln for ln in out.splitlines() if ln.strip()]
    assert linhas[0].startswith("● COMPLETED  Concluído e verificado.")
    assert "Feito. Apliquei a mesma alteração a b.txt." in out
    assert len(linhas) <= 4                             # cabeçalho, resposta, validação


def test_g_informativo_so_leituras():
    t = _task(TaskState.COMPLETED, [_step(1, "read_file", {"path": "a.txt"}, RiskLevel.READ_ONLY)],
              "EXECUTED", result="Os ficheiros são iguais.")
    out = _render(t)
    assert "Executado, mas não totalmente verificado." in out
    assert "Alterações" not in out and "Erros" not in out
    _sem_internos(out)


def test_h_erro_de_ferramenta_sem_efeitos():
    t = _task(TaskState.INCOMPLETE, [_step(1, "read_file", {"path": "x.txt"}, RiskLevel.READ_ONLY,
                                           status=StepStatus.FAILED, ok=False, error="not found")],
              errors=["[tool] read_file: not found"])
    out = _render(t)
    assert "Incompleto: o objectivo não ficou provado. Nada foi alterado." in out
    assert "[tool] read_file: not found" in out


def test_erro_ja_dito_no_porque_nao_se_repete():
    msg = "KnowledgeUnavailable: POST /collections/ai_memory: refused"
    t = _task(TaskState.INCOMPLETE, errors=[f"[infrastructure] memória: {msg}"],
              context={"executive": {"verification_reason": f"memória indisponível: {msg}"},
                       "memory_directive": {"ok": False}})
    out = _render(t)
    assert out.count(msg) == 1
    assert "Nada foi alterado" not in out               # directiva de memória: sem afirmação extra
    assert out.count(msg) < _render(t, verbose=True).count(msg)


def test_segredos_redigidos_nos_efeitos_e_no_pendente():
    t = _task(TaskState.WAITING_CONFIRMATION,
              [_step(1, "run", {"command": "echo password=hunter2xyz > cfg"}, RiskLevel.SAFE_WRITE)],
              pending_confirmation={"tool": "run", "risk": "EXTERNAL", "reason": "",
                                    "args": {"command": "curl -H 'password=hunter2xyz' x"}})
    out = _render(t)
    assert "hunter2xyz" not in out
    assert "Corri `echo password=" in out

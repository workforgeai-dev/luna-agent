"""X4 — Progress & Result Polish. Só apresentação (agent/cli.py): progress
proporcional à complexidade REAL, sem papéis internos nem output bruto de
tools por omissão, confirmação distinguível, e cabeçalho final DERIVADO de
task.status + validação (nunca do texto do modelo). --verbose preserva o
detalhe técnico. Nada aqui toca policy, verificação ou gates de conclusão."""
from __future__ import annotations

import builtins
import contextlib
import io
import sys
from types import SimpleNamespace
from unittest import mock

import pytest

from agent import cli
from agent import runtime as runtime_mod
from agent.config import AgentConfig
from agent.contracts import Step, Task, TaskState
from agent.policy import Decision, PolicyResult, RiskLevel
from agent.runtime import ConfirmationDeferred
from agent.taskmanager import TaskManager

_ROLES = ("PLANNER", "SPECIALIST", "CRITIC", "VERIFIER", "SYNTHESIZER")


def _run(events, verbose=False, verbose_team=False) -> str:
    p = cli._make_progress(verbose, verbose_team)
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        for ev, f in events:
            p(ev, **f)
    return buf.getvalue()


def _step(n, tool, ok=True, summary="OUTPUT-BRUTO-DA-TOOL", **extra):
    return [("step", dict(n=n, tool=tool, risk="LOW", decision="ALLOW",
                          thought="pensamento privado", **extra)),
            ("result", dict(n=n, ok=ok, summary=summary, **extra))]


def _flow(complexity, plan=("ler", "alterar", "testar")):
    return ([("planning", {}), ("planned", dict(plan=list(plan), complexity=complexity))]
            + _step(1, "read_file") + _step(2, "list_dir")
            + _step(3, "write_file", summary="escrito /p/a.txt (9 bytes)")
            + _step(4, "run") + [("validating", {})])


# --------------------------------------------------------------------------- #
# progress proporcional
# --------------------------------------------------------------------------- #
def test_1_light_progress_curto_agrupado():
    out = _run(_flow("LIGHT"))
    assert out.splitlines() == ["A planear...", "A analisar...", "A aplicar alterações...",
                                "  ✓ escrito /p/a.txt (9 bytes)",
                                "A executar...", "A verificar o resultado..."]
    assert "OUTPUT-BRUTO" not in out and "passo" not in out


def test_2_moderate_contexto_curto_e_actividade():
    out = _run(_flow("MODERATE"))
    assert "Tarefa moderada: ler; alterar." in out
    assert "A analisar..." in out and "A aplicar alterações..." in out
    assert "OUTPUT-BRUTO" not in out and "testar" not in out


def test_3_complex_etapas_reais_sem_total_inventado():
    out = _run(_flow("COMPLEX"))
    assert "Plano:" in out and "3. testar" in out           # plano REAL (X2)
    linhas = [ln for ln in out.splitlines() if "✓ passo" in ln]
    assert len(linhas) == 4                                  # um por passo executado
    assert linhas[0].endswith("passo 1 · a analisar")
    # efeito em disco diz QUAL ficheiro (lição do smoke B: "a aplicar
    # alterações" ao lado de "2. Corrigir app.py" sugeria um efeito que não houve)
    assert linhas[2].endswith("passo 3 · escrito /p/a.txt (9 bytes)")
    assert linhas[3].endswith("passo 4 · a executar")
    assert "/4" not in out and "/3" not in out               # sem "n/N" inventado
    assert "OUTPUT-BRUTO" not in out


def test_falha_aparece_sempre_com_o_erro():
    ev = [("planned", dict(plan=["x"], complexity="LIGHT"))] + \
         _step(1, "run", ok=False, summary="exit 2: comando não encontrado")
    out = _run(ev)
    assert "✗ passo 1: exit 2: comando não encontrado" in out


def test_marca_de_prontidao_sai_do_briefing_por_omissao_mas_fica_em_verbose():
    ev = [("planned", dict(plan=["a", "b [BLOCKED]", "c [UNKNOWN]"], complexity="COMPLEX"))]
    assert "[BLOCKED]" not in _run(ev) and "2. b" in _run(ev)
    assert "2. b [BLOCKED]" in _run(ev, verbose=True)


# --------------------------------------------------------------------------- #
# agentes internos
# --------------------------------------------------------------------------- #
def _team_events():
    return ([("team_assembled", dict(size=5, roles=list(_ROLES)))]
            + [("team_round", dict(round=r, status="done")) for r in ("planning", "specialists", "critic")]
            + [("team_round", dict(round="deliberation", status="skipped"))]
            + _step(1, "read_file", team_role="SPECIALIST"))


def test_4_papeis_internos_nao_aparecem_por_omissao():
    out = _run(_team_events())
    assert not any(r in out for r in _ROLES)
    assert "Specialist" not in out and "não aplicável" not in out
    assert "A trabalhar..." in out and "✓ Análise" in out
    assert "OUTPUT-BRUTO" not in out and "pensamento privado" not in out


def test_5_verbose_preserva_detalhe_tecnico():
    out = _run(_team_events(), verbose=True)
    assert "PLANNER" in out and "Specialist analysis" in out
    assert "(não aplicável a esta equipa)" in out
    assert "passo 1: OUTPUT-BRUTO-DA-TOOL" in out
    out_t = _run(_team_events(), verbose_team=True)
    assert "[SPECIALIST]" in out_t and "papéis atribuídos" in out_t


# --------------------------------------------------------------------------- #
# confirmação
# --------------------------------------------------------------------------- #
def _decision(human_only=False):
    return PolicyResult(Decision.CONFIRM, RiskLevel.DESTRUCTIVE, "apaga ficheiros",
                        human_only=human_only)


def test_6_confirmacao_claramente_identificavel():
    step = Step(n=1, description="d", tool="run", args={"command": "rm -rf build"})
    buf = io.StringIO()
    with mock.patch.object(sys.stdin, "isatty", return_value=True), \
         mock.patch.object(builtins, "input", return_value="s") as inp, \
         contextlib.redirect_stdout(buf):
        assert cli._make_confirm(False)(step, _decision()) is True
    out = buf.getvalue()
    assert "Preciso da tua confirmação para:" in out
    assert "run(command=rm -rf build)" in out
    assert "Motivo: [DESTRUCTIVE] apaga ficheiros" in out
    assert "Confirmar? [s/N]" in inp.call_args[0][0]


def test_6b_semantica_de_confirmacao_inalterada():
    step = Step(n=1, description="d", tool="run", args={"command": "x"})
    with mock.patch.object(sys.stdin, "isatty", return_value=False):
        with pytest.raises(ConfirmationDeferred):            # sem TTY: difere, não bloqueia
            cli._make_confirm(False)(step, _decision())
        with pytest.raises(ConfirmationDeferred):            # human_only ignora --yes
            cli._make_confirm(True)(step, _decision(human_only=True))
    with mock.patch.object(builtins, "input", return_value="n"), \
         mock.patch.object(sys.stdin, "isatty", return_value=True), \
         contextlib.redirect_stdout(io.StringIO()):
        assert cli._make_confirm(False)(step, _decision()) is False


def test_6c_yes_diz_o_que_aprovou_com_args_redigidos():
    step = Step(n=1, description="d", tool="run", args={"command": "curl -H password=«[redigido]»"})
    step._raw_args = {"command": "curl -H password=hunter2xyz"}
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        assert cli._make_confirm(True)(step, _decision()) is True
    out = buf.getvalue()
    assert "--yes: aprovado automaticamente · run(" in out
    assert "hunter2xyz" not in out


# --------------------------------------------------------------------------- #
# resultado final: derivado do runtime, nunca do texto do modelo
# --------------------------------------------------------------------------- #
_CLAIM = "Feito e verificado com sucesso."


def _task(status, verdict=None, checks=None, **kw):
    t = Task(request="r", working_directory="/tmp")
    t.status = status
    t.result = _CLAIM
    if verdict:
        t.validation = {"verdict": verdict, "checks": checks or [], "limitations": []}
    for k, v in kw.items():
        setattr(t, k, v)
    return t


def _render(t, verbose=False) -> str:
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        cli._render_final(t, verbose=verbose)
    return buf.getvalue()


_CONTENT = [{"check": "conteudo:a.txt#has_text:x", "ok": True, "level": "content"}]


def test_7_completed_mostra_prova_real():
    out = _render(_task(TaskState.COMPLETED, "PASS", _CONTENT))
    assert "● COMPLETED  Concluído e verificado." in out
    assert "Validação: PASS (conteúdo verificado)" in out
    # FASE 7B: a lista de checks que passaram (ids internos) é diagnóstico
    assert "conteudo:a.txt#has_text:x" not in out
    assert "✓ conteudo:a.txt#has_text:x [content]" in _render(
        _task(TaskState.COMPLETED, "PASS", _CONTENT), verbose=True)
    assert "Resultado reportado" not in out


def test_7b_pass_so_de_existencia_nao_le_como_verificado():
    chk = [{"check": "passos sem falha", "ok": True, "level": "execution"}]
    out = _render(_task(TaskState.COMPLETED, "PASS", chk))
    assert "Concluído e verificado" not in out
    assert "não o conteúdo" in out


def test_8_incomplete_nao_e_sucesso_e_diz_porque():
    t = _task(TaskState.INCOMPLETE, "PASS", _CONTENT,
              context={"executive": {"verification_reason": "1/2 critérios por provar",
                                     "open_questions": ["pedido ambíguo"]}})
    out = _render(t)
    assert "● INCOMPLETE  Incompleto: o objectivo não ficou provado." in out
    assert "Concluído" not in out
    assert "Porquê: 1/2 critérios por provar" in out
    assert "Em aberto: pedido ambíguo" in out
    # o texto do modelo continua visível, mas rotulado como não confirmado
    assert out.index("Resultado reportado (não confirmado):") < out.index(_CLAIM)


def test_9_failed_nao_e_sucesso():
    out = _render(_task(TaskState.FAILED, "FAIL", errors=["[verification] objectivo refutado"]))
    assert "● FAILED (validação FAIL)  Falhou." in out
    assert "Concluído" not in out and "verificado." not in out
    assert "Resultado reportado (não confirmado):" in out
    assert "objectivo refutado" in out


def test_10_executed_sem_verified_nao_e_verified():
    out = _render(_task(TaskState.COMPLETED, "EXECUTED"))
    assert "Executado, mas não totalmente verificado." in out
    assert "Concluído e verificado" not in out
    assert "Validação: EXECUTED (correu sem erros; conteúdo não verificado)" in out


def test_cabecalho_depende_do_estado_nao_do_texto_do_modelo():
    for st in (TaskState.INCOMPLETE, TaskState.FAILED, TaskState.CANCELLED):
        assert "verificado" not in cli._headline(_task(st)).lower()


def test_waiting_confirmation_mostra_o_que_esta_pendente():
    t = _task(TaskState.WAITING_CONFIRMATION,
              pending_confirmation={"tool": "run", "risk": "DESTRUCTIVE",
                                    "reason": "DESTRUCTIVE: exige confirmação explícita",
                                    "args": {"command": "rm a.log"}})
    out = _render(t)
    assert "À espera da tua confirmação. Nada foi alterado ainda." in out
    # FASE 7B: a acção concreta, o motivo humano e como continuar; sem o
    # código de risco interno fora de --verbose
    assert "Pendente: run(command=rm a.log)" in out
    assert "porque pode apagar ou sobrescrever dados" in out
    assert f"ai --resume {t.id}" in out
    assert "[DESTRUCTIVE]" not in out
    assert "[DESTRUCTIVE]" in _render(t, verbose=True)


def test_11_artefactos_so_quando_o_runtime_os_regista():
    out = _render(_task(TaskState.COMPLETED, "PASS", _CONTENT))   # modelo diz "feito", sem artefactos
    assert "Artefactos:" not in out
    out2 = _render(_task(TaskState.COMPLETED, "PASS", _CONTENT, artifacts=["a.txt"]))
    assert "Artefactos:\n  a.txt" in out2


def test_12_redaccao_de_segredos_intacta():
    t = _task(TaskState.INCOMPLETE, artifacts=["cfg password=hunter2xyz"],
              context={"executive": {"verification_reason": "token ghp_abcdefghijklmnopqrstuvwxyz0123456789"}})
    out = _render(t)
    assert "hunter2xyz" not in out and "ghp_abcdef" not in out
    assert "«[redigido]»" in out


# --------------------------------------------------------------------------- #
# X3 resume: apresentação humana, id técnico em verbose
# --------------------------------------------------------------------------- #
class _TM:
    def __init__(self):
        self.order = []

    def resume(self, task_id, confirm, progress):
        self.order.append("resume")
        t = _task(TaskState.COMPLETED, "PASS", _CONTENT)
        t.id = task_id
        return t


def _resume_out(verbose):
    tm = _TM()
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = cli._do_resume("abc123", tm, None, None, SimpleNamespace(verbose=verbose), None,
                            label="luna · refactor")
    return rc, buf.getvalue()


def test_13_resume_apresentacao_coerente():
    rc, out = _resume_out(False)
    assert rc == 0
    assert out.splitlines()[0] == "A retomar o trabalho anterior: luna · refactor"
    assert "[task abc123]" not in out and "TASK abc123" not in out
    assert "(task abc123)" in out                            # rodapé técnico mantém-se
    rc, out_v = _resume_out(True)
    assert "[task abc123]" in out_v.splitlines()[0]


def test_13b_label_do_resume_redige_segredos():
    # o resume X3 imprime o label sem interação: um segredo no pedido não pode sair
    t = SimpleNamespace(project="luna", title="",
                        request="usa ghp_abcdefghijklmnopqrstuvwxyz0123456789 no deploy")
    label = cli._task_label(t)
    assert "ghp_abcdef" not in label and "«[redigido]»" in label
    # token a atravessar o corte dos 50 caracteres também não pode vazar
    t.request = "x" * 30 + " ghp_abcdefghijklmnopqrstuvwxyz0123456789"
    assert "ghp_abcdef" not in cli._task_label(t)


# --------------------------------------------------------------------------- #
# caminhos reais pelo cli.main (LLM mockado, estado isolado)
# --------------------------------------------------------------------------- #
def _isolate(monkeypatch, tmp_path):
    for k, v in (("AI_STATE", str(tmp_path / "state")), ("AI_RAG", "0"), ("AI_MEMORY", "0"),
                 ("AI_DOCUMENTS", "0"), ("AI_MCP", "0")):
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(runtime_mod, "make_plan", lambda llm, req, ctx: ["passo único"])
    monkeypatch.setattr(runtime_mod, "next_action",
                        lambda llm, req, plan, reg, hist, **kw: {"done": True, "result": "ok"})
    wd = tmp_path / "proj"
    wd.mkdir()
    return wd


@pytest.mark.parametrize("extra,rota", [([], "[rota:"), (["--cap", "security"], "[rota: SECURITY]"),
                                        (["--cap", "osint"], "[rota: OSINT]")])
def test_16_17_18_ai_hack_osint_continuam_funcionais(monkeypatch, tmp_path, capsys, extra, rota):
    wd = _isolate(monkeypatch, tmp_path)
    rc = cli.main(["--agent", "--no-rag", "--cwd", str(wd), *extra, "tarefa normal"])
    out = capsys.readouterr().out
    t = TaskManager(AgentConfig()).list()[0]
    assert rota in out and "[exec:" in out and f"TASK {t.id}" in out
    assert f"● {t.status.value}" in out                      # estado mostrado == estado real
    assert (rc == 0) == (t.status == TaskState.COMPLETED)
    assert "Concluído e verificado" not in out or t.status == TaskState.COMPLETED


def test_f_nao_tty_nao_bloqueia(monkeypatch, tmp_path, capsys):
    wd = _isolate(monkeypatch, tmp_path)
    monkeypatch.setattr(builtins, "input",
                        mock.Mock(side_effect=AssertionError("rendering não pode ler stdin")))
    with mock.patch.object(sys.stdin, "isatty", return_value=False):
        cli.main(["--agent", "--no-rag", "--cwd", str(wd), "tarefa normal"])
    assert "●" in capsys.readouterr().out

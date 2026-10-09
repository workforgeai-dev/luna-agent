"""Opevo ops_log: execução sem erro não é conclusão verificada.

«analisa app.log: quantos erros há e qual é o erro mais frequente?» acabava
COMPLETED em single e team, no código anterior e no actual, com a resposta
certa, sem total ou com o total errado: o único critério era o de domínio
(«testes automatizados passam», INSUFFICIENT), fora da amostra por M35, e o
gate devolvia None. Agora: (1) os erros de um .log nomeado são uma obrigação
DATA, recalculada da fonte e comparada com a resposta; (2) com ficheiros
nomeados e nenhum critério VERIFIED, o gate dá UNCERTAIN.

Os E2E correm o `cli.main` real com o modelo scriptado no boundary
`LLM.complete` (plano, acções, crítico, síntese); rota, interpretação,
equipa, verificação, gate e persistência são os de produção.
"""
from __future__ import annotations

import json
from decimal import Decimal

import pytest

from agent import cli, executive as E, llm as llm_mod, planner, runtime as runtime_mod, team
from agent.config import AgentConfig
from agent.contracts import TaskState
from agent.taskmanager import TaskManager
from agent.verification import state_if_any

APP_LOG = ("2026-10-01 10:00:01 INFO start\n2026-10-01 10:00:02 ERROR db timeout\n"
           "2026-10-01 10:00:03 WARN slow\n2026-10-01 10:00:04 ERROR db timeout\n"
           "2026-10-01 10:00:05 ERROR disk full\n2026-10-01 10:00:06 INFO ok\n"
           "2026-10-01 10:00:07 ERROR db timeout\n")
PEDIDO = "analisa app.log: quantos erros há e qual é o erro mais frequente?"
CERTA = "Existem 4 erros em app.log. O erro mais frequente é 'db timeout', que ocorre 3 vezes."
# a síntese real de dsum3-post-team: categorias e contagens, nunca o total
SEM_TOTAL = ("VERIFICADO: O registo contém três ocorrências distintas da mensagem \"db timeout\" "
             "e uma ocorrência da mensagem \"disk full\".\n\nINFERIDO: o erro mais frequente é "
             "\"db timeout\", que aparece três vezes, superando o único registo de \"disk full\".")
TOTAL_ERRADO = "Existem 5 erros em app.log. O erro mais frequente é 'db timeout', que ocorre 3 vezes."
MODA_ERRADA = "Existem 4 erros em app.log. O erro mais frequente é 'disk full'."
DATA = "cálculo/validação de dados confirmado de forma independente"


def _corre(monkeypatch, tmp_path, modo, pedido, resposta, ler="app.log"):
    for k, v in (("AI_STATE", str(tmp_path / "state")), ("AI_RAG", "0"), ("AI_MEMORY", "0"),
                 ("AI_DOCUMENTS", "0"), ("AI_SKILLS", "0"), ("AI_MCP", "0"), ("AI_WEB", "0"),
                 ("AI_GOVERNOR", "0"), ("AI_LLM_ENDPOINT", "http://127.0.0.1:9/v1")):
        monkeypatch.setenv(k, v)
    wd = tmp_path / "wd"
    wd.mkdir()
    (wd / "app.log").write_text(APP_LOG)
    monkeypatch.chdir(wd)

    def modelo(self, messages, task="general", temperature=0.2, max_tokens=None, no_think=True):
        sistema, user = messages[0]["content"], messages[-1]["content"]
        if sistema == planner.PLAN_SYSTEM:
            return "1. Ler o log\n2. Responder"
        if sistema == planner.DECOMPOSE_SYSTEM or sistema == team._CRITIC_SYSTEM:
            return "[]"
        if sistema.startswith(planner.ACTION_SYSTEM.split("{tools}")[0]):
            if "(ainda nada executado)" in user:
                return json.dumps({"tool": "read_file", "args": {"path": ler}})
            return json.dumps({"done": True, "result": resposta})
        return resposta

    monkeypatch.setattr(llm_mod.LLM, "complete", modelo)
    # o boundary é o modelo: o planeador é o real, mesmo que outro módulo de
    # testes tenha deixado `next_action`/`make_plan` substituídos
    monkeypatch.setattr(runtime_mod, "make_plan", planner.make_plan)
    monkeypatch.setattr(runtime_mod, "next_action", planner.next_action)
    monkeypatch.setattr(team, "next_action", planner.next_action)
    cli.main([pedido, "--" + modo, "--cwd", str(wd)])
    t = TaskManager(AgentConfig()).list()[0]
    estados = {r["criterion"]: r["status"] for r in (state_if_any(t).get("results") or {}).values()}
    return t, estados


MODOS = ("single", "team")


# 1. resposta certa, critério verificável satisfeito
@pytest.mark.parametrize("modo", MODOS)
def test_total_certo_conclui_verificado(monkeypatch, tmp_path, modo):
    t, est = _corre(monkeypatch, tmp_path, modo, PEDIDO, CERTA)
    assert t.status == TaskState.COMPLETED
    assert est[DATA] == "VERIFIED"
    # M35 intacto: o critério de domínio sem evidência não bloqueia a prova
    assert est.get("testes automatizados passam") == "INSUFFICIENT"


# 2. resposta incorrecta: refutada contra os dados reais
@pytest.mark.parametrize("modo", MODOS)
@pytest.mark.parametrize("resposta", [TOTAL_ERRADO, MODA_ERRADA])
def test_resposta_errada_falha(monkeypatch, tmp_path, modo, resposta):
    t, est = _corre(monkeypatch, tmp_path, modo, PEDIDO, resposta)
    assert t.status == TaskState.FAILED
    assert est[DATA] == "FAILED"


# 5. incompleta: as contagens por categoria não são o total pedido
@pytest.mark.parametrize("modo", MODOS)
def test_categorias_sem_total_fica_incompleta(monkeypatch, tmp_path, modo):
    t, est = _corre(monkeypatch, tmp_path, modo, PEDIDO, SEM_TOTAL)
    assert t.status == TaskState.INCOMPLETE
    # nem o total (não afirmado) nem a moda («o único registo de disk full»
    # não traz a contagem dessa mensagem) ficam provados
    assert est[DATA] == "INSUFFICIENT"


# 3. verificação INSUFFICIENT sem outra prova: nem a resposta certa conclui
@pytest.mark.parametrize("modo", MODOS)
def test_insufficient_sem_prova_nao_conclui(monkeypatch, tmp_path, modo):
    pedido = "analisa app.log: quantos avisos há?"
    assert E.log_obligations(pedido) == []
    t, est = _corre(monkeypatch, tmp_path, modo, pedido, "Há 1 aviso em app.log.")
    assert t.status == TaskState.INCOMPLETE
    assert est and "VERIFIED" not in est.values()


# 4. falha real de execução: a fonte não existe
@pytest.mark.parametrize("modo", MODOS)
def test_falha_real_de_execucao_nao_conclui(monkeypatch, tmp_path, modo):
    pedido = "analisa falta.log: quantos erros há?"
    t, _ = _corre(monkeypatch, tmp_path, modo, pedido, "Existem 4 erros.", ler="falta.log")
    assert [s.ok for s in t.steps] == [False]
    assert t.status != TaskState.COMPLETED


# --- extracção e veredictos (unitários) ----------------------------------------
def test_obrigacoes_do_log():
    ops = lambda p: [o["op"] for o in E.log_obligations(p)]
    assert ops(PEDIDO) == ["erros", "erro_mais_frequente"]
    assert ops("how many errors are in app.log and what is the most common error?") == [
        "erros", "erro_mais_frequente"]
    assert ops("quantos erros há em app.log?") == ["erros"]
    assert E.data_value_requested(PEDIDO)
    # tudo ou nada: restrição, outra contagem, dois logs, sem log
    for p in ("quantos erros há em app.log desde ontem?", "quantos erros de db há em app.log?",
              "quantos erros e quantos avisos há em app.log?", "quantos erros há em a.log e b.log?",
              "conta as linhas de app.log e diz quantos erros há", "quantos erros há?",
              "quantos erros há em app.log nas últimas 2 horas?",
              "desde ontem, quantos erros há em app.log?",
              # verifier: pedidos cujo valor pedido não é o ERROR literal de um só log
              "quantos erros há em app.log? Considera também os WARN como erros.",
              "quantos erros há em app.log, incluindo avisos?", "quantos erros há em app.log? deduplica",
              "quantos erros há em app.log e em app.log.1?",
              "qual o tipo de erro mais frequente em app.log?",
              "qual é o erro mais frequente em app.log, por serviço?",
              "qual é o erro mais frequente em app.log, normalizando IDs e timestamps?"):
        assert E.log_obligations(p) == [], p


def test_valor_do_log():
    assert E.data_value("erros", "ERROR", APP_LOG)[0] == Decimal(4)
    assert E.data_value("erro_mais_frequente", "ERROR", APP_LOG)[0] == "db timeout"
    # nível de erro noutra caixa ou outro nível: total ambíguo, sem valor
    assert E.data_value("erros", "ERROR", APP_LOG + "x error y\n")[0] is None
    assert E.data_value("erros", "ERROR", APP_LOG + "x FATAL y\n")[0] is None
    # empate na moda: indecidível
    empate = "ERROR a\nERROR b\n"
    assert E.data_value("erro_mais_frequente", "ERROR", empate)[0] is None
    # o nível é o campo de nível, não um ERROR qualquer na mensagem: ambíguo
    fora = "INFO recovered from ERROR state\nERROR db timeout\nERROR db timeout\n"
    assert E.data_value("erros", "ERROR", fora)[0] is None
    # mensagens que só diferem em ids: o tipo modal não é decidível
    ids = "".join(f"ERROR request {n} failed: upstream 502\n" for n in (101, 102, 103))
    assert E.data_value("erro_mais_frequente", "ERROR", ids + "ERROR db timeout\n" * 2)[0] is None


# verifier (duas rondas): nenhuma resposta errada, ambígua ou com reserva prova;
# respostas certas com números por explicar ficam por decidir, nunca FAILED
_L2 = "ERROR Connection refused\n" + "ERROR Connection refused by db.internal\n" * 3
_L3 = "ERROR NullPointerException at com.foo.Bar\n" * 2 + "ERROR NullPointerException\n"
_CASOS = [  # (log, resposta, total, moda): True prova, False refuta, None não decide
 (APP_LOG, "Existem 4 erros em app.log. O erro mais frequente é 'db timeout', que ocorre 3 vezes.", True, True),
 (APP_LOG, "Existem 5 erros em app.log. O erro mais frequente é 'db timeout', que ocorre 3 vezes.", False, True),
 (APP_LOG, "Existem 4 erros em app.log. O erro mais frequente é 'disk full'.", True, False),
 (APP_LOG, "Há 4 erros. O erro mais frequente é db timeout ou disk full, ambos com 2 ocorrências.", None, None),
 (APP_LOG, "Há 4 erros. Diria que o erro mais frequente é db timeout, mas a contagem mostra que disk full aparece mais.", True, None),
 (APP_LOG, "Há 4 erros. O erro mais frequente é db timeout, empatado com disk full (2 vezes cada).", None, None),
 (APP_LOG, "Se ignorarmos disk full (3 vezes), o erro mais frequente é db timeout.", None, None),
 (APP_LOG, "The most common error is db timeout, after disk full (3 times).", None, None),
 (APP_LOG, "db timeout: 3 erros\ndisk full: 1 erro\nO erro mais frequente é db timeout.", None, True),
 (APP_LOG, "Há 2 erros distintos (4 ocorrências no total). O erro mais frequente é db timeout.", None, True),
 (APP_LOG, "Foram registados 3 erros db timeout e 1 erro disk full; o erro mais frequente é db timeout.", None, True),
 (APP_LOG, "Total: 7 linhas, das quais 4 com nível ERROR. O erro mais frequente é db timeout.", None, True),
 (APP_LOG, "Há 4 erros se contarmos o WARN; só 3 são ERROR. O erro mais frequente é db timeout.", None, True),
 (APP_LOG, "Há 3 linhas ERROR e 1 WARN, ou seja 4 erros.", None, None),
 (APP_LOG, "Há 4 erros. db timeout é o erro mais frequente? Errado. disk full ocorre 3 vezes.", None, None),
 (APP_LOG, "Há 3 erros. O erro mais frequente é db timeout, que aparece 3 vezes, em 4 minutos.", False, True),
 (APP_LOG, "Há 4 erros: 3 erros de db timeout e 1 erro de disk full. Esta contagem permite inferir que 'db timeout' é o erro mais frequente.", True, True),
 (APP_LOG, "Entre os erros identificados, a mensagem 'db timeout' ocorre em três ocasiões distintas, enquanto 'disk full' ocorre apenas uma vez. Esta contagem direta permite inferir que 'db timeout' é o erro mais frequente no log analisado.", None, True),
 (APP_LOG, "The most common error is db timeout; 4 errors in total.", True, True),
 (APP_LOG, "2026-10-01 10:00:02 ERROR db timeout (3x); 4 erros. Erro mais frequente: db timeout.", True, True),
 (APP_LOG, "4 erros. O erro mais frequente não é db timeout.", True, None),
 (APP_LOG, "4 erros. O segundo erro mais frequente é disk full.", True, None),
 (APP_LOG, "4 erros. O erro mais frequente é db timeout?", True, None),
 (APP_LOG, "4 erros. db timeout é o erro mais frequente?", True, None),
 (APP_LOG, "Não há 4 erros. O erro mais frequente é db timeout.", None, True),
 (APP_LOG, "Não há 5 erros. O erro mais frequente é db timeout.", None, True),
 (APP_LOG, "Talvez 4 erros. O erro mais frequente é db timeout.", None, True),
 # live opevo gatefix: o nível citado com a mensagem; a síntese de equipa com
 # «não»/«mas» em frases que não falam da resposta
 (APP_LOG, "Total de erros: 4. Erro mais frequente: 'ERROR db timeout' (3 vezes).", True, True),
 (APP_LOG, "VERIFICADO: O número total de entradas classificadas como \"ERROR\" é quatro.\n\n"
           "INFERIDO: o tipo \"db timeout\" ocorre três vezes, enquanto \"disk full\" ocorre uma "
           "vez. Com base na contagem, o erro mais frequente é \"db timeout\".", True, True),
 (APP_LOG, "VERIFICADO: O registo contém 4 ocorrências de erros. INFERIDO: O erro mais frequente "
           "é \"db timeout\", que aparece em 3 das 4 entradas de erro, correspondendo a 75% do "
           "total.", True, True),
 (APP_LOG, "O registo contém 5 ocorrências de erros. O erro mais frequente é db timeout.", False, True),
 (APP_LOG, "Há 3 entradas de erro de db timeout e uma entrada de erro de disk full. "
           "O erro mais frequente é db timeout.", None, True),
 (APP_LOG, "VERIFICADO: O registo contém um total de 4 entradas classificadas como erro.\n\n"
           "INFERIDO: o evento \"db timeout\" ocorre três vezes, enquanto \"disk full\" ocorre "
           "uma vez. Com base na contagem, o erro mais frequente é \"db timeout\".\n\n"
           "DESCONHECIDO: Não há conflitos a resolver, mas não foram realizados checks adicionais.",
  True, True),
 (APP_LOG, "Há um total de 7 linhas, das quais 4 erros. O erro mais frequente é db timeout.", None, True),
 (APP_LOG, "4 erros. Não creio que db timeout é o erro mais frequente.", True, None),
 (APP_LOG, "4 erros. O erro mais frequente é db timeout. Na verdade é disk full.", True, None),
 (_L2, "O erro mais frequente é 'Connection refused by db.internal' (3 vezes).", None, True),
 (_L3, "O erro mais frequente é `NullPointerException at com.foo.Bar`.", None, True),
]


@pytest.mark.parametrize("log,resposta,total,moda", _CASOS)
def test_veredictos_da_resposta(log, resposta, total, moda):
    assert E.data_rule_result("erros", "ERROR", log, resposta, ignorar=[PEDIDO])[0] is total
    assert E.data_rule_result("erro_mais_frequente", "ERROR", log, resposta,
                              ignorar=[PEDIDO])[0] is moda


@pytest.mark.parametrize("resposta,total,moda", [(CERTA, True, True), (TOTAL_ERRADO, False, True),
                                                 (MODA_ERRADA, True, False), (SEM_TOTAL, None, None)])
def test_veredictos_das_respostas_e2e(resposta, total, moda):
    assert E.data_rule_result("erros", "ERROR", APP_LOG, resposta)[0] is total
    assert E.data_rule_result("erro_mais_frequente", "ERROR", APP_LOG, resposta)[0] is moda

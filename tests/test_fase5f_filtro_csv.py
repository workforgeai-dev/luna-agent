"""Fase 5F — filtro_csv: a transformação de filtragem passa a ser uma obrigação
de dados verificável (`agent/filter_qa.py`), provada deterministicamente contra a
fonte ancorada, não a existência do ficheiro.

Defeito histórico (30 registos): o agente escrevia `filtradas.csv` correto
(item,valor / b,150 / c,300), mas a validação só corria `check:entregavel`
(existência); o critério DATA «cálculo/validação de dados confirmado» ficava
INSUFFICIENT com evidência vazia por não haver obrigação de filtragem em
`data_obligations`. Resultado: INCOMPLETE / real_ok=True / luna_ok=False
(false_failure, VERIFICATION_GAP). Agora `data_obligations` inclui o filtro e
`data_checks` emite `check:dados:<fonte>#filtro:<coluna>` com veredicto real.

Escritos antes do patch: os positivos falhavam (sem obrigação, sem check);
os negativos continuam a refutar outputs errados.
"""
import tempfile
import types
from pathlib import Path

import pytest

from agent.executive import data_obligations, data_value_requested
from agent.filter_qa import filter_obligations, filter_result
from agent.validation import data_checks, data_sources_snapshot

REQ = "aplica um filtro às linhas de vendas.csv e guarda só as de valor acima de 100 em filtradas.csv"
VENDAS = "item,valor\na,50\nb,150\nc,300\nd,99\n"
CERTO = "item,valor\nb,150\nc,300\n"


def _ob():
    return filter_obligations(REQ)[0]


# ---------------- contrato e obrigação ----------------

def test_pedido_cria_obrigacao_de_filtro():
    obs = data_obligations(REQ)
    fil = [o for o in obs if o["op"] == "filtro"]
    assert len(fil) == 1
    o = fil[0]
    assert o == {"source": "vendas.csv", "op": "filtro", "column": "valor",
                 "comparador": "gt", "limiar": 100.0, "destino": "filtradas.csv",
                 "text": o["text"]}
    assert data_value_requested(REQ) is True


@pytest.mark.parametrize("req", [
    "converte vendas.csv para vendas.xlsx",              # conversão, não filtro
    "soma a coluna valor de vendas.csv",                 # valor, não filtro
    "quantas linhas tem vendas.csv",                     # contagem
    "filtra as linhas de vendas.csv",                    # sem destino nem predicado
    "guarda só as linhas de vendas.csv em filtradas.csv",  # sem coluna/operador/número
])
def test_pedidos_sem_filtro_decidivel_nao_criam_obrigacao(req):
    assert filter_obligations(req) == []


# ---------------- filter_result: os 7 casos do contrato ----------------

def test_output_satisfaz_integralmente():
    assert filter_result(_ob(), VENDAS, CERTO)[0] is True


def test_conserva_linha_que_devia_sair():
    assert filter_result(_ob(), VENDAS, "item,valor\nb,150\nc,300\nd,99\n")[0] is False


def test_elimina_linha_necessaria():
    assert filter_result(_ob(), VENDAS, "item,valor\nb,150\n")[0] is False


def test_altera_valores_ou_colunas():
    assert filter_result(_ob(), VENDAS, "item,valor\nb,150\nc,999\n")[0] is False      # valor
    assert filter_result(_ob(), VENDAS, "nome,v\nb,150\nc,300\n")[0] is False          # colunas


def test_csv_valido_mas_semanticamente_errado():
    # sintaxe CSV ok, mas aplica o filtro ao contrário (<= 100)
    assert filter_result(_ob(), VENDAS, "item,valor\na,50\nd,99\n")[0] is False


def test_ordem_das_linhas_nao_e_relevante():
    assert filter_result(_ob(), VENDAS, "item,valor\nc,300\nb,150\n")[0] is True


def test_ficheiro_ausente_ou_vazio_nao_decide():
    assert filter_result(_ob(), VENDAS, "")[0] is None
    assert filter_result(_ob(), "", CERTO)[0] is None        # fonte ilegível
    # coluna inexistente na fonte: não decide, nunca refuta por engano
    outra = dict(_ob(), column="preco")
    assert filter_result(outra, VENDAS, CERTO)[0] is None


# ---------------- integração data_checks (âncora + semântica) ----------------

def _cenario(dest_content):
    wd = Path(tempfile.mkdtemp(prefix="f5f-"))
    (wd / "vendas.csv").write_text(VENDAS)
    task = types.SimpleNamespace(request=REQ, context={}, result="", steps=[])
    task.context["_data_sources"] = data_sources_snapshot(task, wd)   # antes da execução
    if dest_content is not None:
        (wd / "filtradas.csv").write_text(dest_content)
    return task, wd


def test_data_checks_output_correto_e_check_dados_positivo():
    task, wd = _cenario(CERTO)
    checks, lims = data_checks(task, wd)
    assert lims == []
    assert len(checks) == 1
    c = checks[0]
    assert c["check"] == "dados:vendas.csv#filtro:valor"
    assert c["ok"] is True and c["level"] == "content"


def test_data_checks_output_errado_refuta():
    task, wd = _cenario("item,valor\nb,150\nc,300\nd,99\n")
    checks, lims = data_checks(task, wd)
    assert len(checks) == 1 and checks[0]["ok"] is False


def test_data_checks_destino_ausente_e_limitacao_nao_check():
    task, wd = _cenario(None)
    checks, lims = data_checks(task, wd)
    assert checks == []
    assert any("filtradas.csv" in l for l in lims)


def test_data_checks_chave_coincide_com_data_obligations():
    # a origem do check tem de casar a chave que _cobre_obrigacoes_de_dados constrói
    task, wd = _cenario(CERTO)
    checks, _ = data_checks(task, wd)
    pedidas = {f"dados:{o['source']}#{o['op']}:{o['column']}" for o in data_obligations(REQ)
               if o["op"] == "filtro"}
    assert {c["check"] for c in checks} == pedidas


def test_fonte_alterada_durante_a_task_nao_passa():
    # integridade: reescrever vendas.csv para bater com o destino não dá veredicto
    task, wd = _cenario(CERTO)
    (wd / "vendas.csv").write_text("item,valor\nb,150\nc,300\n")   # fonte adulterada após âncora
    checks, lims = data_checks(task, wd)
    assert checks == []
    assert any("alterada" in l for l in lims)


# ---------------- gate de conclusão: destino derivado provado pelos dados ----------------
# A validação DATA passou a emitir check:dados do filtro, mas filtradas.csv é um
# artefacto DERIVADO de vendas.csv (§42/B1): a sua simples existência não prova a
# transformação. O destino só isenta o gate quando é o destino do valor pedido
# (`data_destinations`) e os `check:dados` estão todos ok — nunca por existir.

from agent.executive import data_destinations                       # noqa: E402
from agent.validation import (derived_artifacts, proven_data_destination,  # noqa: E402
                              unproven_artifacts, workspace_snapshot)
from agent.verification import _derivado_sem_prova                   # noqa: E402


def test_destino_do_filtro_e_destino_do_valor_pedido():
    assert "filtradas.csv" in data_destinations(REQ)
    # sem sinal de filtro não há destino de valor a inventar
    assert data_destinations("converte vendas.csv para vendas.xlsx") == []


def _step(tool, **args):
    return types.SimpleNamespace(ok=True, tool=tool, args=args, result="")


def _task_com_gate(dest_content):
    wd = Path(tempfile.mkdtemp(prefix="f5f-gate-"))
    (wd / "vendas.csv").write_text(VENDAS)
    task = types.SimpleNamespace(
        request=REQ, context={}, result="", id="f5f",
        working_directory=str(wd),
        steps=[_step("read_file", path="vendas.csv"), _step("write_file", path="filtradas.csv")])
    task.context["_data_sources"] = data_sources_snapshot(task, wd)
    task.context["_workspace_snapshot"] = workspace_snapshot(task, wd, wd / ".snap")
    (wd / "filtradas.csv").write_text(dest_content)
    checks, _ = data_checks(task, wd)
    task.validation = {"checks": checks}
    return task, wd, checks


def test_gate_filtro_correto_fica_provado_e_conclui():
    # filtradas.csv é reconhecido como derivado de vendas.csv, mas o check:dados ok
    # prova a transformação: o gate de conteúdo derivado deixa de bloquear.
    task, wd, checks = _task_com_gate(CERTO)
    assert [a["target"] for a in derived_artifacts(task, wd)[0]] == ["filtradas.csv"]
    assert all(c["ok"] is True for c in checks)
    assert proven_data_destination(task, checks, "filtradas.csv") is True
    assert unproven_artifacts(task, checks) == []
    assert _derivado_sem_prova(task) == ""


def test_gate_filtro_errado_continua_bloqueado():
    # output sintaticamente válido mas com uma linha a mais: o check:dados refuta e
    # o destino não fica provado — a existência do CSV não compra a conclusão.
    task, wd, checks = _task_com_gate("item,valor\nb,150\nc,300\nd,99\n")
    assert [a["target"] for a in derived_artifacts(task, wd)[0]] == ["filtradas.csv"]
    assert any(c["ok"] is False for c in checks)
    assert proven_data_destination(task, checks, "filtradas.csv") is False
    assert "filtradas.csv" in _derivado_sem_prova(task)

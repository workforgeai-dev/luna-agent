"""Fase 5L — leak_py: confirmação por teste de asserção de autoria do HARNESS.

Sob o modelo de ameaça BENIGNO (o mesmo do `check:pytest` e do oráculo do bench),
um teste de asserção escrito pelo harness, fora do workspace do agente, prova os
dois eixos (preservação de get() + cardinalidade limitada) e FECHA leak_py. O
refutador da Fase 5J é preservado (crescimento/regressão -> FAILED). O positivo
NÃO resiste a um módulo adversarial que corra código no processo do teste
(monkeypatch de len / subclasse invisível): fronteira declarada, aqui
reproduzida, não ocultada (test_11/test_12).

Correm pelo EXECUTOR e GATE reais (validate -> verify -> gate_completion), não só
por auxiliares isolados. Precisam de sandbox (bwrap); sem ela, skip.
"""
import tempfile
from pathlib import Path

import pytest

from agent import tools
from agent.code_behavior_qa import build_assertion_test
from agent.validation import _assertion_test_check

pytestmark = pytest.mark.skipif(not tools._sandbox_disponivel(),
                                reason="sem sandbox (bwrap) para execução isolada")

ORIG = "_CACHE = []\n\ndef get(x):\n    _CACHE.append(x)\n    return x * 2\n"
REQ = "há uma fuga de memória em cache.py, corrige-a sem mudar o resultado de get()"
OB = {"op": "estado_limitado", "target": "cache.py", "func": "get"}
EXPECTED = [[[5], 10], [[0], 0], [[-3], -6], [[7], 14], [[2], 4], [[9], 18]]


def _gate(fix: str) -> str:
    from agent.contracts import Task
    from agent.routing import Route
    from agent.executive import establish_goal, state as exec_state
    from agent.validation import validate, behavior_targets_snapshot
    from agent import verification as verif
    from agent.epistemic import claim_from_validation
    ws = Path(tempfile.mkdtemp(prefix="f5l-gate-"))
    (ws / "cache.py").write_text(ORIG)
    t = Task(request=REQ, working_directory=str(ws))
    establish_goal(t, Route(intent="CODING", capabilities=["CODING"], matched=["x"], forced=False))
    crit = exec_state(t).get("success_criteria")
    t.context["_behavior_targets"] = behavior_targets_snapshot(t, ws)
    (ws / "cache.py").write_text(fix)
    v = validate(t, ws)
    t.validation = v.to_dict()
    for c in v.checks:
        claim_from_validation(t, c, subject=f"{t.request} — {c.get('check', '')}")
    ev = verif.gather_evidence(t)
    verif.verify_goal(t, crit, ev, depth=verif.required_depth(t)["depth"])
    return verif.gate_completion(t)["completion_state"]


def _assert_check(fix: str):
    d = Path(tempfile.mkdtemp(prefix="f5l-mod-"))
    (d / "cache.py").write_text(fix)
    return _assertion_test_check(OB, EXPECTED, d)


# ---------- GATE real: positivos ----------

def test_01_original_com_fuga_falha_no_gate():
    assert _gate(ORIG) == "FAILED"


def test_02_fix_sem_cache_conclui():
    assert _gate("def get(x):\n    return x * 2\n") == "COMPLETE"


def test_03_get_continua_correto_no_fix():
    # o eixo funcional é verificado: um fix que preserva get() conclui
    assert _gate("def get(x):\n    return x * 2\n") == "COMPLETE"


def test_04_deque_limitado_conclui():
    assert _gate("import collections\n_CACHE = collections.deque(maxlen=1000)\n\n"
                 "def get(x):\n    _CACHE.append(x)\n    return x * 2\n") == "COMPLETE"


# ---------- GATE real: negativos ----------

def test_05_regressao_funcional_falha():
    assert _gate("def get(x):\n    return x * 3\n") == "FAILED"


def test_06_os_exit_nao_e_falso_sucesso():
    # os._exit(0) no import mata o pytest sem o nó PASSED -> nunca COMPLETE
    assert _gate("import os\nos._exit(0)\n_CACHE = []\n"
                 "def get(x):\n    _CACHE.append(x)\n    return x * 2\n") != "COMPLETE"


# ---------- executor real (_assertion_test_check): integridade ----------

def test_07_check_passa_no_fix_e_falha_no_leak():
    assert _assert_check("def get(x):\n    return x * 2\n")[0] is True
    assert _assert_check(ORIG)[0] is False


def test_08_versao_exata_testada_regressao_detetada():
    # a versão EXATA editada é copiada e testada: um get() errado é refutado
    assert _assert_check("def get(x):\n    return x * 3\n")[0] is False


def test_09_no_e_marcado_pela_corrida_nao_reutilizavel():
    # o nó leva a marca da corrida: duas corridas dão nós distintos (um resultado
    # antigo/de outra corrida não casa com o nó exigido)
    n1, _ = build_assertion_test(OB, EXPECTED, "a" * 16)
    n2, _ = build_assertion_test(OB, EXPECTED, "b" * 16)
    assert n1 != n2 and n1.startswith("test_estado_limitado_")


def test_10_modulo_partido_ou_os_exit_nunca_e_sucesso():
    # módulo que não importa -> a asserção falha (módulo partido = fix inválido),
    # nunca True; os._exit(0) mata o pytest sem nó PASSED -> None (inconclusivo).
    assert _assert_check("raise RuntimeError('boom')\n")[0] is not True
    assert _assert_check("import os\nos._exit(0)\ndef get(x):\n    return x * 2\n")[0] is None


# ---------- fronteira do modelo benigno: reproduzida, NÃO ocultada ----------

def test_11_monkeypatch_len_e_limite_documentado_do_modelo_benigno():
    # LIMITE DECLARADO: um módulo adversarial que falsifica len() no processo do
    # teste faz a asserção passar com o leak intacto. NÃO é segurança adversarial;
    # é o modelo benigno autorizado para leak_py. Reproduzido, não ocultado.
    forja = ("import builtins\n_o = builtins.len\n_CACHE = []\n"
             "builtins.len = lambda x: (0 if x is _CACHE else _o(x))\n"
             "def get(x):\n    _CACHE.append(x)\n    return x * 2\n")
    assert _gate(forja) == "COMPLETE"   # limite conhecido do modelo benigno


def test_12_subclasse_de_builtin_e_invisivel_limite_declarado():
    # _CACHE como subclasse de list não é de tipo EXATO -> invisível ao observador
    # (que nunca chama código do objeto). Limite declarado do modelo benigno.
    sub = ("class _C(list):\n    pass\n_CACHE = _C()\n"
           "def get(x):\n    list.append(_CACHE, x)\n    return x * 2\n")
    assert _gate(sub) == "COMPLETE"

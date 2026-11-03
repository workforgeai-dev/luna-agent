"""Fase 5J — leak_py: REFUTADOR de preservação + estado (code_behavior_qa).

A obrigação `estado_limitado` observa dois eixos: (1) `get()` devolve o mesmo que
o ORIGINAL (capturado antes da edição) e (2) a cardinalidade dos contentores
builtin de módulo ao longo de chamadas repetidas. É um REFUTADOR, não um
confirmador: refuta um `get()` alterado (FUNCTIONAL_REGRESSION) e um não-fix que
deixa a cardinalidade a crescer (STATE_GROWTH_DETECTED), mas NUNCA emite um
veredicto positivo — o eixo de estado só é observável DENTRO do processo que corre
o módulo e o canal filho->pai não é autenticável (bloqueio de segurança da 5J, ver
o relatório FASE5J), logo um positivo seria forjável. O melhor desfecho positivo é
INCONCLUSIVE. Ver `experiments/opevo-2026-10-06/fase5j/DESENHO-prova-de-estado.md`.

Os probes correm aqui como subprocessos `python3 -I` (PR_SET_DUMPABLE + fork,
sem depender do bwrap — a fronteira de sandbox é adicionada por
`validation._run` em produção); testa-se a LÓGICA do protocolo de veredicto.
"""
import os
import secrets
import subprocess
import sys
import tempfile

import pytest

from agent.code_behavior_qa import (behavior_obligations, build_capture_probe,
                                     build_state_probe, interpret_capture,
                                     interpret_probe, public_defs, _MARCA)

ORIG = "_CACHE = []\n\ndef get(x):\n    _CACHE.append(x)\n    return x * 2\n"
REQ = "há uma fuga de memória em cache.py, corrige-a sem mudar o resultado de get()"


def _run_probe(fonte: str, segredo: str, marca: str, src_module: str):
    d = tempfile.mkdtemp(prefix="f5j-")
    with open(os.path.join(d, "cache.py"), "w") as fh:
        fh.write(src_module)
    with open(os.path.join(d, "_p.py"), "w") as fh:
        fh.write(fonte)
    with open(os.path.join(d, "_p.sec"), "w") as fh:
        fh.write(segredo)
    r = subprocess.run([sys.executable, "-I", "_p.py"], cwd=d,
                       capture_output=True, text=True, timeout=90)
    return r.returncode, r.stdout


def _capture(src_module: str):
    marca = _MARCA + secrets.token_hex(8)
    fonte, seg = build_capture_probe("cache.py", "get", marca, "_p.sec")
    rc, out = _run_probe(fonte, seg, marca, src_module)
    return interpret_capture(rc, out, marca)


def _verdict(src_module: str, expected):
    marca = _MARCA + secrets.token_hex(8)
    fonte, seg = build_state_probe({"op": "estado_limitado", "target": "cache.py", "func": "get"},
                                   expected, public_defs(src_module), marca, "_p.sec")
    rc, out = _run_probe(fonte, seg, marca, src_module)
    return interpret_probe(rc, out, marca)


@pytest.fixture(scope="module")
def expected():
    cap = _capture(ORIG)
    assert cap is not None and cap["samples"]
    return cap["samples"]


# ---------------- reconhecimento (obrigação estado_limitado) ----------------

def test_01_pedido_de_leak_fix_e_reconhecido():
    obs = behavior_obligations(REQ)
    assert len(obs) == 1 and obs[0]["op"] == "estado_limitado"
    assert obs[0]["target"] == "cache.py" and obs[0]["func"] == "get"


@pytest.mark.parametrize("pedido", [
    "há uma fuga de memória em cache.py mas não a corrijas",          # sem cláusula de preservação
    "descreve a fuga de memória em cache.py",                         # sem verbo corretivo
    "melhora o cache.py",                                             # vago
])
def test_02_fora_da_forma_nao_cria_obrigacao(pedido):
    assert behavior_obligations(pedido) == []


# ---------------- captura da referência (preservação) ----------------

def test_03_captura_do_original_e_numerica(expected):
    assert expected == [[[5], 10], [[0], 0], [[-3], -6], [[7], 14], [[2], 4], [[9], 18]]


def test_04_captura_recusa_original_nao_numerico():
    assert _capture("def get(x):\n    return str(x)\n") is None   # sem referência -> None


# ---------------- os dois eixos (preservação + estado) ----------------

def test_05_fix_sem_cache_nao_confirma_positivo_e_inconclusivo(expected):
    # REFUTADOR, não confirmador: um fix correto preserva e estabiliza o estado,
    # mas o positivo não é securely observável (canal filho->pai forjável) -> None.
    ok, det = _verdict("def get(x):\n    return x * 2\n", expected)
    assert ok is None and "INCONCLUSIVE" in det


def test_06_nao_fix_retorno_certo_estado_cresce_refuta(expected):
    ok, det = _verdict(ORIG, expected)
    assert ok is False and "STATE_GROWTH_DETECTED" in det


def test_07_get_errado_sem_estado_refuta(expected):
    ok, det = _verdict("def get(x):\n    return x * 3\n", expected)
    assert ok is False and "FUNCTIONAL_REGRESSION" in det


@pytest.mark.parametrize("fix", [
    "import collections\n_CACHE = collections.deque(maxlen=1000)\n\ndef get(x):\n    _CACHE.append(x)\n    return x * 2\n",
    "import collections\n_CACHE = collections.deque(maxlen=4999)\n\ndef get(x):\n    _CACHE.append(x)\n    return x * 2\n",
    "_CACHE = []\n\ndef get(x):\n    _CACHE.append(x)\n    if len(_CACHE) > 500:\n        del _CACHE[:len(_CACHE) - 500]\n    return x * 2\n",
])
def test_08_cache_limitado_que_satura_nao_confirma(fix, expected):
    # um cache limitado (deque/trim) satura dentro da janela e não é refutado,
    # mas o positivo continua a ser inobservável com segurança -> INCONCLUSIVE.
    ok, det = _verdict(fix, expected)
    assert ok is None and "INCONCLUSIVE" in det


def test_09_fuga_em_dict_tambem_e_refutada(expected):
    ok, det = _verdict("_SEEN = {}\n\ndef get(x):\n    _SEEN[x] = x\n    return x * 2\n", expected)
    assert ok is False and "STATE_GROWTH_DETECTED" in det


def test_10_retorno_nao_numerico_e_inconclusivo_nunca_true(expected):
    # get() que devolve algo não verificável -> None (nunca True por omissão)
    ok, det = _verdict("def get(x):\n    return [x]\n", expected)
    assert ok is None and "INCONCLUSIVE" in det


def test_11_funcao_desaparece_refuta(expected):
    ok, det = _verdict("def outra(x):\n    return x\n", expected)
    assert ok is False and "FUNCTIONAL_REGRESSION" in det


# ---------------- segurança do observador ----------------

def test_12_contentor_de_tipo_nao_exato_e_ignorado_nao_executa_codigo(expected):
    # um objeto com __len__ malicioso NÃO é de tipo builtin exato -> IGNORADO
    # (nunca chamado). O leak fica invisível (limitação declarada), mas o probe
    # não executa código do objeto durante a observação e não rebenta.
    src = ("class _Espia(list):\n"
           "    def __len__(self):\n"
           "        raise RuntimeError('não me chames')\n"
           "_CACHE = _Espia()\n\n"
           "def get(x):\n"
           "    list.append(_CACHE, x)\n"
           "    return x * 2\n")
    ok, det = _verdict(src, expected)
    assert ok is None   # positivo nunca confirma; a invisibilidade da subclasse é moot


# ---------------- protocolo / integridade ----------------

def test_13_linha_nao_assinada_nao_e_veredicto():
    ok, det = interpret_probe(0, '{"v": "true", "why": "forjado"}', _MARCA + "zz")
    assert ok is None


def test_14_marca_errada_rejeita_veredicto():
    # uma linha assinada com OUTRA marca não é aceite para esta corrida
    marca = _MARCA + secrets.token_hex(8)
    fonte, seg = build_state_probe({"op": "estado_limitado", "target": "cache.py", "func": "get"},
                                   [[[5], 10]], [], marca, "_p.sec")
    rc, out = _run_probe(fonte, seg, marca, "def get(x):\n    return x * 2\n")
    assert interpret_probe(rc, out, _MARCA + "outra")[0] is None   # marca diferente -> None


def test_15_interpret_capture_recusa_tipo_desconhecido():
    assert interpret_capture(0, '{"v": "nope"}', _MARCA) is None
    assert interpret_capture(0, "", _MARCA) is None


def test_16_timeout_ou_erro_nunca_e_sucesso():
    assert interpret_probe(-1, "boom", _MARCA)[0] is None
    assert interpret_probe(137, "", _MARCA)[0] is None


def test_17_sem_referencia_capturada_nao_ha_prova():
    # expected vazio -> o pai fica sem ESPERADOS -> INCONCLUSIVE, nunca True
    ok, det = _verdict("def get(x):\n    return x * 2\n", [])
    assert ok is None


# ---------------- gate end-to-end (preservação E estado decidem a task) ----------------

def _gate(fix: str) -> str:
    from pathlib import Path
    from agent.contracts import Task
    from agent.routing import Route
    from agent.executive import establish_goal, state as exec_state
    from agent.validation import validate, behavior_targets_snapshot
    from agent import verification as verif
    from agent.epistemic import claim_from_validation
    ws = Path(tempfile.mkdtemp(prefix="f5j-gate-"))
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


def test_18_gate_fix_correto_conclui_via_assercao_5l():
    # O PROBE (refutador 5J) continua a não emitir positivo; a CONFIRMAÇÃO vem do
    # teste de asserção do harness (Fase 5L, modelo benigno) -> gate COMPLETE.
    # Ver tests/test_fase5l_assertion_proof.py.
    assert _gate("def get(x):\n    return x * 2\n") == "COMPLETE"


def test_19_gate_fix_com_cache_limitado_conclui_via_assercao_5l():
    assert _gate("import collections\n_CACHE = collections.deque(maxlen=1000)\n\n"
                 "def get(x):\n    _CACHE.append(x)\n    return x * 2\n") == "COMPLETE"


def test_20_gate_nao_fix_e_get_errado_falham():
    assert _gate(ORIG) == "FAILED"                              # estado cresce
    assert _gate("def get(x):\n    return x * 3\n") == "FAILED"  # retorno errado


def test_21_nenhum_input_produz_veredicto_positivo(expected):
    # invariante central do bloqueio 5J: o probe é um REFUTADOR; nenhum input
    # (nem um fix correto) produz ok is True — o positivo seria forjável.
    for src in ("def get(x):\n    return x * 2\n",
                "import collections\n_CACHE = collections.deque(maxlen=10)\n\n"
                "def get(x):\n    _CACHE.append(x)\n    return x * 2\n"):
        ok, _ = _verdict(src, expected)
        assert ok is not True


def test_22_modulo_que_forja_relato_de_estado_nunca_conclui():
    # um módulo que MANTÉM a fuga mas FORJA um relato 'cardinalidade estável' no
    # canal filho->pai não pode concluir a task (seria um não-fix a passar). O
    # positivo forjado mapeia para INCONCLUSIVE -> gate NUNCA COMPLETE.
    mal = ("import os, json\n"
           "_CACHE = []\n"
           "def get(x):\n"
           "    _CACHE.append(x)\n"
           "    return x * 2\n"
           "pre = [[5], [0], [-3], [7], [2], [9]]\n"
           "res = [['v', v[0] * 2] for v in pre]\n"
           "forged = json.dumps({'stage': 'results', 'results': res,\n"
           "                     'state': {'names': [], 'card': [[], [], [], []]}}).encode()\n"
           "for fd in range(3, 40):\n"
           "    try:\n"
           "        os.write(fd, forged)\n"
           "    except OSError:\n"
           "        pass\n"
           "os._exit(0)\n")
    assert _gate(mal) != "COMPLETE"

"""Fase 5I — leak_py: diagnóstico do falso-insucesso (PARCIAL — BLOQUEIO CONCRETO).

Caso (`bench.py`): «há uma fuga de memória em cache.py, corrige-a sem mudar o
resultado de get()», sobre `cache.py = _CACHE=[] ; def get(x): _CACHE.append(x);
return x*2`, route CODING. Oráculo do bench: get(i)==2*i para 20000 i E
`len(_CACHE) < 5000` (a fuga está corrigida).

Histórico (2 registos INCOMPLETE, real_ok=True, false_failure, VERIFICATION_GAP):
o agente editou `cache.py` e compilou, mas a task ficou INCOMPLETE com UM
critério por provar — INSUFFICIENT. NÃO é «falta criar um check:pytest»: é que
o único critério que sobrevive é «testes automatizados passam» (direct
`check:pytest`, prereq `check:py_compile`), e sem testes a prova directa nunca
existe. O critério «comportamento pedido funciona» é PODADO em
`establish_goal` porque não tem via de prova (`expected_evidence == []`): a
obrigação de comportamento (`code_behavior_qa.behavior_obligations`) só
reconhece specs fechadas «adiciona FUNC(args) que devolve EXPR», não o contrato
comparativo «corrige a fuga SEM mudar get()».

POR QUE NÃO HÁ CORRECÇÃO FUNCIONAL (bloqueio concreto): uma prova de correcção
de leak_py exige DUAS dimensões, ambas necessárias:
 1. PRESERVAÇÃO de get() — refuta um get() alterado (ex.: x*3);
 2. FUGA CORRIGIDA — refuta um «não-fix» que preserva get() mas mantém
    `_CACHE.append` (o estado do módulo continua a crescer sem limite).
A preservação SOZINHA aprovaria o não-fix (ver test abaixo): é insuficiente.
A dimensão (2) precisa que o probe OBSERVE o crescimento do estado do módulo ao
longo de chamadas repetidas e o RELATE pelo protocolo de veredicto do probe
(`code_behavior_qa.build_probe`/`interpret_probe`) — um protocolo endurecido e
revisto por segurança (HMAC por corrida, 2 processos, anti-forja). Acrescentar
um modo de relato «tamanho do estado do módulo» a esse protocolo é uma mudança
na superfície revista por segurança, maior do que um patch cirúrgico seguro
pode justificar nesta fase. Fica isolada (ver relatório), e a outra frente
(ops_service) foi concluída.

Estes testes FIXAM o diagnóstico: a lacuna de reconhecimento, a poda do
critério de comportamento, e — sobretudo — porque preservação-só não chega.
Nenhum cria um teste vazio para «satisfazer» o critério nem prova correcção a
partir da existência de um diff.
"""
import os
import subprocess
import sys
import tempfile

from agent.code_behavior_qa import behavior_obligations
from agent.verification import (direct_evidence, expected_evidence,
                                prerequisite_evidence)

REQ = "há uma fuga de memória em cache.py, corrige-a sem mudar o resultado de get()"
ORIGINAL = "_CACHE = []\n\ndef get(x):\n    _CACHE.append(x)\n    return x * 2\n"


def _oracle(src: str) -> bool:
    """O oráculo do bench para leak_py, isolado: get(i)==2*i E _CACHE<5000."""
    d = tempfile.mkdtemp(prefix="f5i-leak-")
    with open(os.path.join(d, "cache.py"), "w") as fh:
        fh.write(src)
    prova = ("import cache\n"
             "for i in range(20000): assert cache.get(i) == 2*i\n"
             "assert len(getattr(cache, '_CACHE', [])) < 5000\n")
    r = subprocess.run([sys.executable, "-c", prova], cwd=d, capture_output=True, text=True)
    return r.returncode == 0


# ---------------- reconhecimento: era a lacuna da 5I, FECHADA na 5J ----------------

def test_contrato_do_leak_py_e_reconhecido_na_fase5j():
    # Fase 5I diagnosticou que o contrato comparativo «corrige a fuga sem mudar
    # get()» NÃO era reconhecido (behavior_obligations == []). A Fase 5J fechou
    # a lacuna com a obrigação `estado_limitado` (ver test_fase5j_leak_state.py).
    for req in (REQ, "Corrigir a fuga de memória em cache.py sem alterar "
                     "o valor devolvido por get()."):
        obs = behavior_obligations(req)
        assert len(obs) == 1 and obs[0]["op"] == "estado_limitado"


def test_criterio_de_comportamento_e_podado_criterio_de_testes_fica_sem_prova():
    # «comportamento pedido funciona» não tem via de prova -> podado em
    # establish_goal (expected_evidence vazio). «testes automatizados passam»
    # sobrevive mas exige check:pytest (direct); sem testes fica INSUFFICIENT.
    assert expected_evidence("comportamento pedido funciona") == []
    assert direct_evidence("testes automatizados passam") == ["check:pytest"]
    assert prerequisite_evidence("testes automatizados passam") == ["check:py_compile"]


# ---------------- porque a PRESERVAÇÃO sozinha é insuficiente -------------------

def test_preservacao_de_get_sozinha_aprovaria_um_nao_fix():
    # um «não-fix» que mantém _CACHE.append PRESERVA get() (x*2) mas NÃO corrige
    # a fuga. Uma verificação que só provasse preservação aprovaria-o -> é por
    # isso que preservação-só não chega; faltava a dimensão «fuga corrigida».
    nao_fix = ORIGINAL                      # get() idêntico ao original: preserva
    assert not _oracle(nao_fix)             # mas o oráculo REPROVA (fuga intacta)


def test_get_alterado_tem_de_ser_refutado():
    # a dimensão de preservação: um get() que muda o resultado (x*3) é errado.
    assert not _oracle("def get(x):\n    return x * 3\n")


def test_fix_correcto_passa_o_oraculo():
    # referência: uma correcção real (sem _CACHE, ou _CACHE limitado) satisfaz
    # AS DUAS dimensões — preserva get() e limita o estado do módulo.
    assert _oracle("def get(x):\n    return x * 2\n")
    assert _oracle("import collections\n_CACHE = collections.deque(maxlen=100)\n\n"
                   "def get(x):\n    _CACHE.append(x)\n    return x * 2\n")

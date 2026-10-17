"""Mutações das guardas da verificação comportamental (2026-10-16). Cada uma
desliga UMA proteção; a bateria tem de a matar. Corre sozinha:
`python3 experiments/code-behavior-2026-10-16/mutacoes.py`."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fase3-2026-10-12"))
from mutacoes import main  # noqa: E402

Q = "agent/code_behavior_qa.py"
V = "agent/validation.py"
VF = "agent/verification.py"
MUTACOES = [
    # interpretação
    ("Q: negação ignorada", Q,
     '                 texto[:ob["span"][0]], re.I):\n        return []',
     '                 texto[:ob["span"][0]], re.I):\n        pass'),
    ("Q: várias funções aceites", Q,
     '        if _FUNC.search(m.group("meio") or "") or _FUNC.search(m.group("meio2") or ""):\n            continue',
     '        if False:\n            continue'),
    ("Q: expressão não fechada aceite", Q,
     "        if not args or fn is None or len(args) not in _AMOSTRAS:\n            continue",
     "        if not args or len(args) not in _AMOSTRAS:\n            continue"),
    ("Q: vários ficheiros aceites", Q,
     "    if len(ficheiros) != 1 or len(pys) != 1:\n        return []",
     "    if not pys:\n        return []"),
    ("Q: nome livre na expressão aceite", Q,
     "            if n.id not in args:\n                return False",
     "            if n.id not in args:\n                return True"),
    # prova
    ("P: amostras não comparadas (sempre true)", Q,
     "    if type(val) is not type(esperado) or val != esperado:\\n",
     "    if False:\\n"),
    ("P: função ausente não refuta", Q,
     "emit('false', 'função %s não existe no módulo' % F)",
     "emit('true', 'ausente mas ok')"),
    ("P: preservação não verificada", Q,
     "    for name in P['preserve']:\\n",
     "    for name in []:\\n"),
    ("P: crash no import vira true", Q,
     "emit('none', 'módulo não importa: %s' % nome(rel.get('why')))",
     "emit('true', 'ignora erro de import')"),
    # revisão 2026-10-17: probe de dois processos (ver build_probe)
    ("P: tipo não exato relatado como valor", Q,
     "['v', got] if type(got) in (int, float) else",
     "['v', got] if isinstance(got, (int, float)) else"),
    ("P: segredo lido antes do fork (marca na memória do filho)", Q,
     '        "pid = os.fork()\\n"',
     '        "S0 = open(os.path.join(_here, P[\'sec\'])).read()\\n"\n        "pid = os.fork()\\n"'),
    ("P: segredo não apagado antes de o filho avançar", Q,
     "        \"    os.remove(os.path.join(_here, P['sec']))\\n\"",
     "        \"    pass\\n\""),
    ("P: veredicto decidido no processo do módulo", Q,
     '        "        rel = relato()\\n"',
     '        "        globals().update(MARCA=open(os.path.join(_here, P[\'sec\'])).read())\\n"\n        "        rel = relato()\\n"'),
    # `PR_SET_DUMPABLE=0` é defesa para hosts com Yama ptrace_scope=0 (aqui é 1,
    # que já fecha /proc/<pai>/mem a um não-descendente): não killable neste
    # host, fora da bateria. O tipo exacto também é re-verificado no pai
    # (redundante com o relato honesto do filho, idem).
    ("P: veredicto inventado sem marca", Q,
     "    if len(linhas) != 1:\n",
     "    if False:\n"),
    # sec-review 2026-10-17: linha roubada de /proc/1/fd/1 e reescrita
    ("P: HMAC da linha não verificado", Q,
     "    return c if ok else None\n",
     "    return c\n"),
    ("P: tipo do resultado não exigido exato", Q,
     '"    if type(val) is not type(esperado) or val != esperado:\\n"',
     '"    if val != esperado:\\n"'),
    # execução/registo
    ("V: sem sandbox executa na mesma", V,
     "    if not tools._sandbox_disponivel():",
     "    if False and not tools._sandbox_disponivel():"),
    ("V: rede ligada na prova", V,
     'rc, out = _run(["python3", "-I", probe], copia, 30, no_net=True)',
     'rc, out = _run(["python3", "-I", probe], copia, 30, no_net=False)'),
    # `-I` (isolado) impede que um `json.py` plantado na cópia sombreie a stdlib
    # nos imports do próprio probe. Nota: as camadas nonce/devnull/os.remove/
    # os._exit são defesa REDUNDANTE contra forja ingénua (cada uma mascara a
    # outra), por isso não são individualmente killable e não entram na bateria.
    ("V: -I desligado (sombra da stdlib)", V,
     'rc, out = _run(["python3", "-I", probe], copia, 30, no_net=True)',
     'rc, out = _run(["python3", "-E", "-s", probe], copia, 30, no_net=True)'),
    ("V: sem registo conclui na mesma", V,
     '        if not isinstance(e, dict) or e.get("error"):',
     '        if False:'),
    ("V: comportamento não prova o artefacto §42", V,
     "or proven_behavior(checks, alvo, wd):",
     "or False:"),
    # verificação
    ("VF: molde sem evidência", VF,
     '    m = _COMPORTAMENTO_DO_MOLDE.fullmatch(criterion)\n    if m:\n        return ((f"check:comportamento:{m.group(1)}",), ())',
     ''),
    ("VF: sem caminho independente", VF,
     "                                     or _prova_comportamental(task, criterio, positivos))",
     ")"),
]
TESTES = ["tests/test_code_behavior_qa.py"]

if __name__ == "__main__":
    sys.exit(main(MUTACOES, TESTES))

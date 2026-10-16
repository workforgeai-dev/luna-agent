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
     "    if got != esperado:\\n",
     "    if False:\\n"),
    ("P: função ausente não refuta", Q,
     "if f is None:\\n\"\n        \"    emit('false', 'função %s não existe no módulo' % D['func'])\\n\"",
     "if f is None:\\n\"\n        \"    emit('true', 'ausente mas ok')\\n\""),
    ("P: preservação não verificada", Q,
     "for name in D['preserve']:\\n\"\n        \"    if not hasattr(m, name):\\n\"",
     "for name in []:\\n\"\n        \"    if not hasattr(m, name):\\n\""),
    ("P: crash no import vira true", Q,
     "    emit('none', 'módulo não importa: %s: %s' % (type(e).__name__, e))",
     "    emit('true', 'ignora erro de import')"),
    ("P: veredicto inventado sem marca", Q,
     "    if len(linhas) != 1:\n",
     "    if False:\n"),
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

"""Mutações da regra de auditoria estática (2026-10-16). Corre sozinha:
`python3 experiments/confirm-2026-10-16/mutacoes_sqli.py`."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fase3-2026-10-12"))
from mutacoes import main  # noqa: E402

P, S = "agent/planner.py", "agent/sectools.py"
_BLOCO = (Path(__file__).resolve().parents[2] / P).read_text(encoding="utf-8").split(
    '    "trabalho interno da ferramenta dedicada, não um passo do plano.\\n"\n', 1)[1].split(
    '    "- NÃO executes nada agora.', 1)[0]
MUTACOES = [
    ("prompt: regra de auditoria estática retirada", P, _BLOCO, ""),
    ("prompt: sem «nunca as uses para auditar um ficheiro»", P,
     "lêem o teu código: "
     '"\n    "nunca as uses para auditar um ficheiro. Só as planeies quando o pedido der um "',
     '"\n    "Só as planeies quando o pedido der um "'),
    ("sectools: sqli_test deixa de ser EXTERNAL", S,
     'SecToolDef("sqli_test", "sqlmap", "WEB",\n'
     '                   "Teste de injecção SQL (não-interactivo: --batch automático).",\n'
     '                   E, False, 600,',
     'SecToolDef("sqli_test", "sqlmap", "WEB",\n'
     '                   "Teste de injecção SQL (não-interactivo: --batch automático).",\n'
     '                   R, False, 600,'),
]
TESTES = ["tests/test_auditoria_estatica.py"]

if __name__ == "__main__":
    sys.exit(main(MUTACOES, TESTES))

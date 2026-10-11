"""Mutações da regra «pergunta/relato sem verificador» do gate (2026-10-11).

Cada mutação enfraquece UMA protecção numa cópia de agent/ + tests/ e corre
tests/test_relato_sem_verificador.py e test_closeout_false_completed.py. Uma mutação sobrevivente (testes verdes) é uma
protecção sem teste. Uso: .venv/bin/python experiments/relato-2026-10-11/mutacoes.py
"""
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]

MUTACOES = [
    ('sem passos também bloqueia', 'agent/verification.py', '    if (task.steps and (pergunta', '    if (True and (pergunta'),
    ('palavra interrogativa ignorada', 'agent/verification.py', '    pergunta = ((_QUESTION_WORD.match(pedido) and ("?" in pedido or not requisitos))\n                or ', '    pergunta = ('),
    ('com requisitos, «?» não exigido', 'agent/verification.py', '("?" in pedido or not requisitos)', 'True'),
    ('relato imperativo ignorado', 'agent/verification.py', '(pergunta or _RELATO_PEDIDO.match(pedido))', 'pergunta'),
    ('«?» final ignorado', 'agent/verification.py', '\n                or (pedido.endswith("?") and not requisitos))', ')'),
    ('cortesia com requisitos é pergunta', 'agent/verification.py', '(pedido.endswith("?") and not requisitos)', 'pedido.endswith("?")'),
    ('qualquer resultado isenta', 'agent/verification.py', '            and not any(r.get("criterion") in da_resposta\n', '            and not any(True\n'),
    ('sem isenção por critério da resposta', 'agent/verification.py', '            and not any(r.get("criterion") in da_resposta\n', '            and not any(False\n'),
    ('requisito prova a resposta', 'agent/verification.py', '    da_resposta = set(required_criteria(task)) - {\n        requirement_criterion(r) for r in requisitos if isinstance(r, dict)}', '    da_resposta = set(required_criteria(task)) | {\n        requirement_criterion(r) for r in requisitos if isinstance(r, dict)}'),
    ('lista é relato', 'agent/verification.py', 'r"^(?:mostra|diz|indica|show|tell)\\b"', 'r"^(?:lista|mostra|diz|indica|show|tell)\\b"'),
    ('verifica é relato', 'agent/verification.py', 'r"^(?:mostra|diz|indica|show|tell)\\b"', 'r"^(?:verifica|mostra|diz|indica|show|tell)\\b"'),
    ('encontra é relato', 'agent/verification.py', 'r"^(?:mostra|diz|indica|show|tell)\\b"', 'r"^(?:encontra|mostra|diz|indica|show|tell)\\b"'),
    ('cortesia não retirada', 'agent/verification.py', '    pedido = _POR_FAVOR.sub("", (getattr(task, "request", "") or "").strip(), count=1)', '    pedido = (getattr(task, "request", "") or "").strip()'),
    ('regra só sem verificação', 'agent/verification.py', '    if (task.steps and (pergunta', '    if (ag is None and task.steps and (pergunta'),
]


def main() -> int:
    sobreviventes = []
    for nome, ficheiro, antes, depois in MUTACOES:
        with tempfile.TemporaryDirectory() as tmp:
            dst = Path(tmp)
            for d in ("agent", "tests"):
                shutil.copytree(RAIZ / d, dst / d, ignore=shutil.ignore_patterns("__pycache__"))
            for f in ("pytest.ini", "conftest.py"):
                if (RAIZ / f).exists():
                    shutil.copy(RAIZ / f, dst / f)
            alvo = dst / ficheiro
            src = alvo.read_text()
            if src.count(antes) != 1:
                print(f"ERRO   {nome}: âncora encontrada {src.count(antes)}x")
                sobreviventes.append(nome)
                continue
            alvo.write_text(src.replace(antes, depois))
            r = subprocess.run([str(RAIZ / ".venv/bin/python"), "-m", "pytest", "-q", "-x",
                                "-p", "no:cacheprovider", "tests/test_relato_sem_verificador.py",
                                "tests/test_closeout_false_completed.py"],
                               cwd=dst, capture_output=True, text=True)
            morta = r.returncode != 0
            print(("MORTA  " if morta else "VIVA   ") + nome)
            if not morta:
                sobreviventes.append(nome)
    print(f"\n{len(MUTACOES) - len(sobreviventes)}/{len(MUTACOES)} mutações detectadas")
    return 1 if sobreviventes else 0


if __name__ == "__main__":
    sys.exit(main())

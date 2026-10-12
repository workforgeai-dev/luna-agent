"""Mutações das protecções do §42 auxiliar (artefacto não pedido, 2026-10-12).

Equivalente retirada: «symlink conta como criação» (o write_file recusa
escrever por symlink para fora do workspace e, dentro, escreve no destino, que
fica como artefacto não auxiliar; a protecção fica, não custa nada).

Cada mutação enfraquece UMA protecção (ou duas redundantes, as compostas) numa cópia de agent/ + tests/ e corre
tests/test_s42_auxiliar.py. Correr SOZINHA: python3 experiments/s42-2026-10-12/mutacoes.py
"""
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
V = "agent/validation.py"

MUTACOES = [
    ("criado não exigido (alterar o que existia é auxiliar)", V,
     '            if a.get("created") and a["target"] in escrito\n',
     '            if a["target"] in escrito\n'),
    ("escrito por run também é auxiliar", V,
     '            if a.get("created") and a["target"] in escrito\n',
     '            if a.get("created") and (wd / a["target"]).is_file()\n'),
    ("conteúdo final não comparado", V,
     '            and _texto_igual(wd / a["target"], escrito[a["target"]])]',
     '            ]'),
    ("nomes com efeito são auxiliares", V,
     '            and not _COM_EFEITO.match(Path(a["target"]).name)\n',
     ''),
    ("verbo de criação não retira", V,
     '            or asks_transformation(pedido) or _VERBO_DE_CRIACAO.search(pedido)):\n',
     '            or asks_transformation(pedido)):\n'),
    ("transformação não retira", V,
     '            or asks_transformation(pedido) or _VERBO_DE_CRIACAO.search(pedido)):\n',
     '            or _VERBO_DE_CRIACAO.search(pedido)):\n'),
    ("destino de dados não retira", V,
     '            or declared_requirements(pedido) or data_destinations(pedido) or content_obligations(pedido)\n',
     '            or declared_requirements(pedido) or content_obligations(pedido)\n'),
    ("unproven_artifacts não isenta", V,
     '        if alvo in auxiliares:\n            continue\n',
     ''),
    ("regra da leitura observada não isenta", "agent/verification.py",
     '        ja |= set(auxiliary_artifacts(task, checks)) if escritos else set()\n',
     ''),
    ("sem limitação registada", V,
     '    v.limitations.extend(f"artefacto não pedido, não verificado (não conta para a conclusão): {a}"\n                         for a in auxiliary_artifacts(task, v.checks))\n',
     ''),
    ("obrigações por provar também isentam", V,
     '    if not pedidas or not pedidas <= provadas:',
     '    if not pedidas:'),
    ("rename/apagamento conta como criação", V,
     '    desapareceu = any(r not in agora for r in antes)',
     '    desapareceu = False'),
    ("família tabular isenta", V,
     '    if (any(o not in fechadas for o in data_obligations(pedido))\n',
     '    if (any(o not in fechadas and o["op"] == "contagem" for o in data_obligations(pedido))\n'),
    ("qualquer extensão é auxiliar", V,
     '            and Path(a["target"]).suffix.lower() in (".txt", ".md")\n',
     ''),
    # as duas protecções seguintes são redundantes uma com a outra nos parsers
    # actuais: a contagem só tem fonte nomeada quando o pedido nomeia um
    # ficheiro, e esse ficheiro é entrada nomeada que o auxiliar não pode cobrir
    ("família contagem isenta + auxiliar cobre entradas nomeadas", V, [
        (V, '    if (any(o not in fechadas for o in data_obligations(pedido))\n',
            '    if (any(o not in fechadas and o["op"] != "contagem" for o in data_obligations(pedido))\n'),
        (V, '            if a["target"] in auxiliares:\n                continue\n', '')], None),
    ("sem obrigação de dados também isenta + auxiliar cobre entradas nomeadas", V, [
        (V, '    if not pedidas or not pedidas <= provadas:', '    if not pedidas <= provadas:'),
        (V, '            if a["target"] in auxiliares:\n                continue\n', '')], None),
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
            # mutação composta: `antes` é uma lista de (ficheiro, antes, depois) e
            # desliga duas protecções redundantes de uma vez
            trocas = antes if isinstance(antes, list) else [(ficheiro, antes, depois)]
            erro = ""
            for f, a, d in trocas:
                alvo = dst / f
                src = alvo.read_text()
                if src.count(a) != 1:
                    erro = f"âncora encontrada {src.count(a)}x"
                    break
                alvo.write_text(src.replace(a, d))
            if erro:
                print(f"ERRO   {nome}: {erro}")
                sobreviventes.append(nome)
                continue
            r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider",
                                "tests/test_s42_auxiliar.py"], cwd=dst, capture_output=True, text=True)
            morta = r.returncode != 0
            print(("MORTA  " if morta else "VIVA   ") + nome, flush=True)
            if not morta:
                sobreviventes.append(nome)
    print(f"\n{len(MUTACOES) - len(sobreviventes)}/{len(MUTACOES)} mutações detectadas")
    return 1 if sobreviventes else 0


if __name__ == "__main__":
    sys.exit(main())

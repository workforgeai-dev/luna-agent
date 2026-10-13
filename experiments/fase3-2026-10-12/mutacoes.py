"""Mutações das protecções dos nomes dentro de citações (Fase 3, 2026-10-12).

Cada mutação enfraquece uma protecção numa cópia de agent/ + tests/ e corre
tests/test_nomes_citados.py e tests/test_kernel_qa.py. Correr SOZINHA:
python3 experiments/fase3-2026-10-12/mutacoes.py
"""
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
E = "agent/executive.py"

MUTACOES = [
    ('nome parcial de citação é entregável', E, '            if texto[a:m.start()] not in ("", "./") or m.end() != b:\n                cit = texto[a:b]\n', '            if False:\n                cit = texto[a:b]\n'),
    ('citação inteira também é ambígua', E, '            if texto[a:m.start()] not in ("", "./") or m.end() != b:', '            if True:'),
    ('./ dentro da aspa é ambíguo', E, 'texto[a:m.start()] not in ("", "./")', 'texto[a:m.start()] != ""'),
    ('apóstrofo colado a letra abre citação', E, '("(?<!\\\\w)\'" if a == "\'" else re.escape(a))', 're.escape(a)'),
    ('prefixo colado à aspa ignorado', E, '+$|[\\w.\\-/\\\\~]*[/\\\\~](?=[«\\"“„‘\'`]$)")', '+$")'),
    ('ambíguos não viram requisito', E, '        out.append({"kind": "ambiguous", "target": a,\n                    "text": f"nome de ficheiro ambíguo no pedido: «{a}» (não se verifica)"})\n', ''),
    ('requisito ambíguo com via de prova', E, '    elif kind == "ambiguous":', '    elif kind == "_nunca":'),
    ('fonte colada não retira', E, '    antes = texto[max(0, inicio - 80):inicio]\n    while not (_FONTE_COLADA if lista else _FONTE_DE_LEITURA).search(antes):', '    antes = ""\n    while not (_FONTE_COLADA if lista else _FONTE_DE_LEITURA).search(antes):'),
    ('fonte em qualquer sítio retira', E, '    while not (_FONTE_COLADA if lista else _FONTE_DE_LEITURA).search(antes):', '    while not re.search(r"\\\\b(?:from|a\\\\s+partir|checklist)", antes, re.I):'),
    ('URL é ambíguo', E, '            url = prefixo.startswith("//") and _URL_ANTES.search(texto[max(0, inicio - 20):inicio])', '            url = False'),
    ('qualquer «x:» é URL', E, '            url = prefixo.startswith("//") and _URL_ANTES.search(texto[max(0, inicio - 20):inicio])', '            url = texto[max(0, inicio - 1):inicio] == ":"'),
    ('barra invertida não é fuga', E, ' or "\\\\" in prefixo)', ')'),
    ('prefixo relativo colado à aspa não é caminho', E, '            nome, prefixo = prefixo + nome, ""     # `out/"c.txt"` é out/c.txt (`.github/` também)', '            pass'),
    ('citação sem nome lido não é ambígua', E, '        if a not in lidas and _verbo_de_criacao(texto, a - 1):', '        if False:'),
    ('segredos no alvo', E, '    for a in dict.fromkeys(redact_secrets(" ".join(', '    for a in dict.fromkeys((" ".join('),
    ('schema aceita não imprimíveis', E, '                or not alvo.isprintable()):', '                ):'),
    ('caminho de fuga largado entra na rede (verifier r7)', E, '                    and _pedido_de_criacao(texto, inicio, True)):\n                fugas.append((prefixo + nome, nome))\n', '                    ):\n                (fugas if _pedido_de_criacao(texto, inicio, True) else largados).append((prefixo + nome, nome))\n'),
    ('caminho de fuga citado não reconhecido (verifier r8)', E, '                fuga_citada = cit[:1] in ("/", "~", "\\\\") or ".." in Path(cit).parts or re.match(r"[A-Za-z]:[\\\\/]", cit)', '                fuga_citada = False'),
    ('fonte não vale para a lista (verifier r8)', E, '        item = lista and _ITEM_ANTERIOR.search(antes)\n', '        item = None\n'),
    ('lista de fontes vale para citações (verifier r9)', E, '        item = lista and _ITEM_ANTERIOR.search(antes)\n', '        item = _ITEM_ANTERIOR.search(antes)\n'),
    ('fuga com entregável limpo é ambígua (verifier r9)', E, '    if not out:\n        ambiguos += fugas\n', '    if True:\n        ambiguos += fugas\n'),
    ('prefixo que o HEAD mantinha descartável (verifier r10)', E, '            if mantido:\n                ambiguos.append((prefixo + nome, nome))', '            if False:\n                ambiguos.append((prefixo + nome, nome))'),
    ('fuga citada que o HEAD mantinha descartável (verifier r10)', E, '                elif fuga_citada:\n                    ambiguos.append((cit, nome))', '                elif fuga_citada:\n                    fugas.append((cit, nome))'),
    ('aspa escapada é caminho (verifier r10)', E, '            truncado = None                        # `\\"x.txt\\"`', '            pass                        # `\\"x.txt\\"`'),
    ('dotfile citado é ambíguo (verifier r10)', E, '                if not mantido:\n', '                if not mantido and False:\n'),
    ('remoção citada larga como fonte (verifier r11)', E, '    while not (_FONTE_COLADA if lista else _FONTE_DE_LEITURA).search(antes):', '    while not _FONTE_COLADA.search(antes):'),
    ('barra isolada sem aspa é escape (auditoria final)', E, '        if truncado and truncado.group(0) == "\\\\" and janela_p[-1:] in _ABERTURAS:', '        if truncado and truncado.group(0) == "\\\\":'),
    ('sem rede quando tudo cai por fonte', E, '    if not out and not ambiguos:\n        ambiguos = largados\n', ''),
]


TESTES = ["tests/test_nomes_citados.py", "tests/test_kernel_qa.py"]


LIMITE = 300


def main(MUTACOES=MUTACOES, TESTES=TESTES) -> int:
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
            # uma mutação que reintroduz backtracking exponencial nunca acaba: o
            # pendurar é a detecção (os testes de tempo falhariam), com a marca à vista
            try:
                r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider",
                                    *TESTES], cwd=dst, capture_output=True, text=True, timeout=LIMITE)
                morta, marca = r.returncode != 0, ""
            except subprocess.TimeoutExpired:
                morta, marca = True, f" (timeout {LIMITE}s)"
            print(("MORTA  " if morta else "VIVA   ") + nome + marca, flush=True)
            if not morta:
                sobreviventes.append(nome)
    print(f"\n{len(MUTACOES) - len(sobreviventes)}/{len(MUTACOES)} mutações detectadas")
    return 1 if sobreviventes else 0


if __name__ == "__main__":
    sys.exit(main())

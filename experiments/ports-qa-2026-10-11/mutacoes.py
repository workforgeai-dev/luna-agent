"""Mutações das protecções da prova positiva dos portos em escuta (`ports_qa`, 2026-10-11).

Cada mutação enfraquece UMA protecção numa cópia de agent/ + tests/ e corre
tests/test_ports_qa.py. Uma mutação sobrevivente (testes verdes) é uma
protecção sem teste. Uso: .venv/bin/python experiments/ports-qa-2026-10-11/mutacoes.py
"""
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]

MUTACOES = [
    ('pedido: vocabulário aberto', 'agent/ports_qa.py',
     '    if (any(w.lower() not in _MOLDURA_DO_PEDIDO for w in re.findall(r"[^\\W\\d_]+", resto))\n            or ',
     '    if ('),
    ('pedido: dígitos aceites', 'agent/ports_qa.py',
     '            or re.search(r"[^\\w\\s?!.,:-]|\\d", resto)):',
     '            or re.search(r"[^\\w\\s?!.,:-]", resto)):'),
    ('pedido: escuta não exigida', 'agent/ports_qa.py',
     'if not (re.search(rf"\\b{_PORTOS}\\b", texto, re.I) and re.search(rf"\\b{_ESCUTA}\\b", texto, re.I)',
     'if not (re.search(rf"\\b{_PORTOS}\\b", texto, re.I)'),
    ('pedido: protocolo ignorado', 'agent/ports_qa.py',
     '    cols = sorted({p.lower() for p in _PROTOCOLO.findall(texto)}) or ["tcp"]',
     '    cols = ["tcp"]'),
    ('estado: UDP com par conta', 'agent/ports_qa.py',
     '            if estado == "07" and not remoto.endswith(":0000"):',
     '            if False:'),
    ('estado: qualquer estado TCP', 'agent/ports_qa.py',
     '            if len(campos) < 4 or campos[3] != estado:',
     '            if len(campos) < 4:'),
    ('estáveis: união', 'agent/ports_qa.py',
     '    estaveis = set.intersection(*(e[proto] for e in estados))',
     '    estaveis = set().union(*(e[proto] for e in estados))'),
    ('estáveis: só o fecho', 'agent/ports_qa.py',
     '    estaveis = set.intersection(*(e[proto] for e in estados))',
     '    estaveis = estados[-1][proto]'),
    ('endereço remoto refuta', 'agent/ports_qa.py',
     'int(m.group("p")), bool(re.fullmatch(_ESCUTA_LOCAL, m.group("a"))), ""))',
     'int(m.group("p")), True, ""))'),
    ('faltas aceites', 'agent/ports_qa.py',
     '    if estaveis - citados:\n        return None',
     '    if False:\n        return None'),
    ('sem âncora conta', 'agent/validation.py',
     '        motivo = ("sem leitura anterior à execução" if chave not in inicial\n                  else "ilegível antes da execução" if not antes else "ilegível no fecho" if not agora else "")',
     '        motivo = ""'),
    ('negação na moldura', 'agent/ports_qa.py',
     '    currently now verified result answer\n',
     '    currently now verified result answer not no não\n'),
    ('refuta com resposta suja', 'agent/ports_qa.py',
     '    if not fora and any(p not in possiveis for p in refutaveis):',
     '    if any(p not in possiveis for p in refutaveis):'),
    ('não refuta', 'agent/ports_qa.py',
     '    if not fora and any(p not in possiveis for p in refutaveis):',
     '    if False:'),
    ('palavra fora da moldura aceite', 'agent/ports_qa.py',
     '            if w.group(0).lower() not in _MOLDURA and (dono is None or not anota(w.group(0).lower(), dono)):',
     '            if False:'),
    ('anotação: qualquer palavra', 'agent/ports_qa.py',
     '(dono is None or not anota(w.group(0).lower(), dono))',
     'dono is None'),
    ('serviço anota qualquer porto', 'agent/ports_qa.py',
     '        return w in processos or w in servicos or (w == "dns" and porto == 53)',
     '        return w in processos or w in {n for x in _servicos(possiveis) for n in re.findall(r"[^\\W\\d_]+", x)} or w == "dns"'),
    ('símbolos aceites', 'agent/ports_qa.py',
     '        fora += re.findall(r"\\d+", resto) + _SIMBOLO.findall(resto)',
     '        fora += re.findall(r"\\d+", resto)'),
    ('números soltos aceites', 'agent/ports_qa.py',
     '        fora += re.findall(r"\\d+", resto) + _SIMBOLO.findall(resto)',
     '        fora += _SIMBOLO.findall(resto)'),
    ('protocolo ignorado na resposta', 'agent/ports_qa.py',
     '    outros = [f"{p}/{pr}" for p, pr in sorted(pares) if p not in lidos[pr]]',
     '    outros = [f"{p}/{pr}" for p, pr in sorted(pares) if p not in possiveis]'),
    ('ordinal come o porto', 'agent/ports_qa.py',
     '    texto = re.sub(r"(?m)^([ \\t]*)\\d{1,2}[.)][ \\t]+", r"\\1", texto)',
     '    texto = re.sub(r"(?m)^(\\s*)\\d{1,2}[.)]\\s+", r"\\1", texto)'),
    ('ordinal fica', 'agent/ports_qa.py',
     '    texto = re.sub(r"(?m)^([ \\t]*)\\d{1,2}[.)][ \\t]+", r"\\1", texto)',
     '    pass'),
    ('contagem aceite', 'agent/ports_qa.py',
     '        fora += [f"contagem ({c.group(0)})" for c in _CONTAGEM.finditer(frase)]\n',
     ''),
    ('lista de um número refuta', 'agent/ports_qa.py',
     '        out += [(a, b, p, len(lista) > 1, "") for a, b, p in lista]',
     '        out += [(a, b, p, True, "") for a, b, p in lista]'),
    ('item refuta', 'agent/ports_qa.py',
     'int(m.group("p")), False, ""))  # pode ser índice',
     'int(m.group("p")), True, ""))  # pode ser índice'),
    ('«Nome (N)» refuta', 'agent/ports_qa.py',
     '            out.append((m.start("p"), m.end("p"), int(m.group("p")), False, ""))\n    for r in _ROTULO',
     '            out.append((m.start("p"), m.end("p"), int(m.group("p")), True, ""))\n    for r in _ROTULO'),
    ('protocolo implícito com o outro mencionado', 'agent/ports_qa.py',
     '            if not pr and outro:\n                fora.append',
     '            if False:\n                fora.append'),
    ('protocolo: anotação ignorada', 'agent/ports_qa.py',
     '    outro = re.search(r"\\b" + ("udp" if proto == "tcp" else "tcp") + r"\\b", texto, re.I)',
     '    outro = re.search(r"(?<!/)\\b" + ("udp" if proto == "tcp" else "tcp") + r"\\b(?!\\s*\\))", texto, re.I)'),
    ('restrições na moldura', 'agent/ports_qa.py',
     '    seguinte são é o os as de do da dos das no na nos nas em e para por com pelo pela\n',
     '    seguinte são é o os as de do da dos das no na nos nas em e para por com pelo pela apenas só também\n'),
    ('ipv4/ipv6 retirados', 'agent/ports_qa.py',
     '    texto = re.sub(r"`([^`\\n]{1,40})`", r" \\1 ", texto)                 # «`53`»\n',
     '    texto = re.sub(r"`([^`\\n]{1,40})`", r" \\1 ", texto)                 # «`53`»\n    texto = re.sub(r"\\b(tcp|udp)6\\b", r"\\1 ", re.sub(r"\\bipv[46]\\b", "    ", texto, flags=re.I), flags=re.I)\n'),
    ('endereço prova', 'agent/ports_qa.py',
     '                so_prova.append(f"endereço ({frase[a:b]})")',
     '                pass'),
    ('dois endereços aceites', 'agent/ports_qa.py',
     '        if len(_ENDERECO.findall(frase)) > 1:\n            fora.append',
     '        if False:\n            fora.append'),
    ('símbolos de endereço aceites', 'agent/ports_qa.py',
     '_SIMBOLO = re.compile(r"[^\\w\\s,.;:()|%/\'\\"!#&-]")',
     '_SIMBOLO = re.compile(r"[^\\w\\s,.;:()\\[\\]|*%/\'\\"!?#&-]")'),
    ('barra separa listas', 'agent/ports_qa.py',
     '_SEPARA = re.compile(r"\\s*(?:,|;|\\be\\b|\\band\\b|&)?\\s*", re.I)',
     '_SEPARA = re.compile(r"\\s*(?:,|;|\\be\\b|\\band\\b|&|/)?\\s*", re.I)'),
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
                                "-p", "no:cacheprovider", "tests/test_ports_qa.py"],
                               cwd=dst, capture_output=True, text=True)
            morta = r.returncode != 0
            print(("MORTA  " if morta else "VIVA   ") + nome)
            if not morta:
                sobreviventes.append(nome)
    print(f"\n{len(MUTACOES) - len(sobreviventes)}/{len(MUTACOES)} mutações detectadas")
    return 1 if sobreviventes else 0


if __name__ == "__main__":
    sys.exit(main())

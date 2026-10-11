"""Mutações das protecções da prova pelo estado do files_org (organização por extensão, 2026-10-11).

Cada mutação enfraquece UMA protecção numa cópia de agent/ + tests/ e corre
tests/test_files_org.py. Uma mutação sobrevivente (testes verdes) é uma
protecção sem teste. Uso: .venv/bin/python experiments/files-org-2026-10-11/mutacoes.py
"""
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]

MUTACOES = [
    ('esquema: qualquer alvo', 'agent/executive.py',
     '    elif kind == "organization":\n        if alvo != ".":',
     '    elif kind == "organization":\n        if False:'),
    ('critério: sem via de prova', 'agent/verification.py',
     '        return ((f"check:organizado:{m.group(1)}",), ())',
     '        return ((), ())'),
    ('snapshot: ocultos entram', 'agent/validation.py',
     'if not p.name.startswith(".") and (p.is_symlink() or p.is_file())',
     'if (p.is_symlink() or p.is_file())'),
    ('snapshot: limites ignorados', 'agent/validation.py',
     '        out[o["target"]] = None if grande else',
     '        out[o["target"]] = None if False else'),
    ('sem leitura conta como nada', 'agent/validation.py',
     '        motivo = ("sem leitura anterior à execução" if alvo not in snap\n',
     '        motivo = ("sem leitura anterior à execução" if False\n'),
    ('fora do âmbito ignorado', 'agent/validation.py',
     '        if not motivo and fora:\n',
     '        if False:\n'),
    ('sem extensão entra no âmbito', 'agent/validation.py',
     'fora = [n for n, e in ext.items() if not e or (exts and e not in exts)]',
     'fora = [n for n, e in ext.items() if (exts and e and e not in exts)]'),
    ('nada a organizar prova', 'agent/validation.py',
     '        if not motivo and not antes:\n',
     '        if False:\n'),
    ('ficheiro ilegível prova', 'agent/validation.py',
     '        if not motivo and not all(antes.values()):\n',
     '        if False:\n'),
    ('ficou na raiz não refuta', 'agent/validation.py',
     '            if os.path.lexists(pasta / nome):\n                falhas.append(f"{nome} ficou em {alvo}")',
     '            if False:\n                pass'),
    ('bytes não comparados', 'agent/validation.py',
     '            elif len(destinos) == 1 and _sha_ficheiro(destinos[0] / nome) == sha:',
     '            elif len(destinos) == 1 and (destinos[0] / nome).exists():'),
    ('duas subpastas: a primeira', 'agent/validation.py',
     '            elif len(destinos) == 1 and _sha_ficheiro',
     '            elif destinos and _sha_ficheiro'),
    ('implícito sem pasta refuta', 'agent/validation.py',
     '            elif len(destinos) > 1 or (not destinos and not exts):',
     '            elif len(destinos) > 1:'),
    ('symlink de pasta conta', 'agent/validation.py',
     '                if d.is_dir() and not d.is_symlink():',
     '                if d.is_dir():'),
    ('por decidir prova', 'agent/validation.py',
     '        elif por_decidir:\n            limitacoes.append',
     '        elif False:\n            limitacoes.append'),
    ('resposta que nega ignorada', 'agent/validation.py',
     '        elif (nega := _NEGA_ORGANIZACAO.search(',
     '        elif False and (nega := _NEGA_ORGANIZACAO.search('),
    ('«sem erros» é negação', 'agent/validation.py',
     '_NEGA_ORGANIZACAO.search(_SEM_ERROS.sub(" ", getattr(task, "result", "") or ""))',
     '_NEGA_ORGANIZACAO.search(getattr(task, "result", "") or "")'),
    ('runtime sem snapshot', 'agent/runtime.py',
     '                    organization_snapshot(task, wd) if not task.steps else {})',
     '                    {})'),
    ('«no» português é negação', 'agent/validation.py',
     'not|no\\s+(?:files?|folders?|changes?|action)|none',
     'not|no|none'),
    ('pedido: vocabulário aberto', 'agent/executive.py',
     '            or any(w.lower() not in _MOLDURA_DE_ORGANIZACAO for w in re.findall(r"[^\\W\\d_]+", resto))\n',
     ''),
    ('pedido: símbolos aceites', 'agent/executive.py',
     ' or re.search(r"[^\\w\\s(),.?!:]", resto)',
     ''),
    ('pedido: dígitos aceites', 'agent/executive.py',
     ' or re.search(r"\\d", resto)):',
     '):'),
    ('pedido: pasta de origem aceite', 'agent/executive.py',
     '    if (origem or (pastas and exts',
     '    if ((pastas and exts'),
    ('pedido: âmbitos diferentes aceites', 'agent/executive.py',
     '(pastas and exts and pastas != exts)\n',
     'False\n'),
    ('pedido: verbos de listar', 'agent/executive.py',
     'r"\\b(?:organiza|arruma|separa|organizar|arrumar|separar|organi[sz]e)\\b"',
     'r"\\b(?:organiz|arrum|separ|agrup|sort|group)\\w*"'),
    ('pedido: destino não retirado (subpastas na moldura)', 'agent/executive.py',
     '    os todos de do da dos em na para por favor podes pode consegues ficheiros arquivos e\n',
     '    os todos de do da dos em na para por favor podes pode consegues ficheiros arquivos e subpastas subpasta pastas cada\n'),
    ('pedido: each/subfolders na moldura', 'agent/executive.py',
     '    please can could you the all files in into to a and""".split())',
     '    please can could you the all files in into to a and each subfolders folders its no""".split())'),
    ('negação cortada em «:»', 'agent/validation.py',
     'errors?)\\b[^.;!?\\n]*\\b(?:organiz',
     'errors?)\\b[^.;:!?\\n]*\\b(?:organiz'),
    ('raiz: negação gulosa até «raiz»', 'agent/validation.py',
     '    r"\\s+(?:n[ao]|em|the)\\s+(?:raiz|root)\\b", re.I)',
     '    r"[^.;!?\\n]*\\b(?:raiz|root)\\b", re.I)'),
    ('«nenhum problema» é negação', 'agent/validation.py',
     'r"\\b(?:sem|without|no|nenhum)\\s+(?:erros?',
     'r"\\b(?:sem|without|no)\\s+(?:erros?'),
    ('pedido: «pasta atual» não retirada', 'agent/executive.py',
     '    for r in (_ORGANIZA, _POR_EXTENSAO, _PASTA_ACTUAL, _DESTINO, _SUBPASTA, _EXTENSAO):',
     '    for r in (_ORGANIZA, _POR_EXTENSAO, _DESTINO, _SUBPASTA, _EXTENSAO):'),
    ('cópia extra noutra subpasta aceite', 'agent/validation.py',
     '                if extra:\n                    por_decidir.append',
     '                if False:\n                    por_decidir.append'),
    ('cópia extra: qualquer subpasta', 'agent/validation.py',
     '                extra = [k for k, ds in subpastas.items() if k != e and k in exts\n',
     '                extra = [k for k, ds in subpastas.items() if k != e\n'),
    ('cópia extra: homónimo de outros bytes', 'agent/validation.py',
     '                         for d in ds if _sha_ficheiro(d / nome) == sha]',
     '                         for d in ds if os.path.lexists(d / nome)]'),
    ('destino: «in» sozinho', 'agent/executive.py',
     '_DESTINO = re.compile(r"\\b(?:em|para|into|to)\\s+(?:',
     '_DESTINO = re.compile(r"\\b(?:em|para|into|in|to)\\s+(?:'),
    ('destino: «in a folder»', 'agent/executive.py',
     '                      r"\\b(?:numa|into\\s+a)\\s+(?:sub)?',
     '                      r"\\b(?:numa|into\\s+a|in\\s+a)\\s+(?:sub)?'),
    ('«not in the root» confirma', 'agent/validation.py',
     '    r"\\bno\\s+longer(?:\\s+(?:in|at))?|',
     '    r"\\b(?:no\\s+longer|not)(?:\\s+(?:in|at))?|'),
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
                                "-p", "no:cacheprovider", "tests/test_files_org.py"],
                               cwd=dst, capture_output=True, text=True)
            morta = r.returncode != 0
            print(("MORTA  " if morta else "VIVA   ") + nome)
            if not morta:
                sobreviventes.append(nome)
    print(f"\n{len(MUTACOES) - len(sobreviventes)}/{len(MUTACOES)} mutações detectadas")
    return 1 if sobreviventes else 0


if __name__ == "__main__":
    sys.exit(main())

"""Mutações das protecções da prova positiva da versão do kernel (`kernel_qa`, 2026-10-12).

Cada mutação enfraquece UMA protecção numa cópia de agent/ + tests/ e corre
tests/test_kernel_qa.py. Uma mutação sobrevivente (testes verdes) é uma
protecção sem teste. Correr SOZINHA: python3 experiments/kernel-qa-2026-10-12/mutacoes.py
"""
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

# Equivalentes (retiradas, sem efeito observável): «prefixo conta como certo»
# (`outras` também o contém, logo nunca dá True nem refuta) e «resposta sem
# versão ignorada sem destino» (a lista vazia já dá None; a condição saiu do código),
# «particípios como ordem» (com a gramática fechada o verbo só aparece no início
# ou depois de «e»/«?», onde um particípio não forma frase aceite).
RAIZ = Path(__file__).resolve().parents[2]
K = "agent/kernel_qa.py"

MUTACOES = [
    ("observação não exigida", K,
     "    if not observacao:\n        return None",
     "    if False:\n        return None"),
    ("qualquer comando é leitura (echo)", K,
     '    return ((cmd == "uname" and _uname(args))',
     '    return True or ((cmd == "uname" and _uname(args))'),
    ("valor na saída não exigido", K,
     "            if le and (release in saida or",
     "            if le and (True or"),
    ("uname sem -r/-a conta", K,
     '    return any(a in ("--kernel-release", "--all") or "r" in a or "a" in a for a in args)',
     "    return True"),
    ("pipeline aceita qualquer comando", K,
     '            if s[0] != "tee" or not (len(s) == 2 or (len(s) == 3 and s[1] == "-a")):',
     "            if False:"),
    ("cadeia ; aceite", K,
     '        if t == "&&":',
     '        if t in ("&&", ";"):'),
    ("rc não exigido", K,
     '        if s.tool == "run" and s.exit_code == 0:',
     '        if s.tool == "run":'),
    ("destino antigo prova", K,
     "        if ok_f is True and not mudou:",
     "        if False:"),
    ("moldura aberta na superfície", K,
     "    if fora:\n        return None",
     "    if False:\n        return None"),
    ("vários candidatos aceites", K,
     "    if certas and not outras:",
     "    if certas:"),
    ("prefixo refuta", K,
     "    if outras and not certas and not parciais:",
     "    if outras and not certas:"),
    ("não refuta", K,
     "    if any(v is False for v, _ in vereditos):\n        return False",
     "    if False:\n        return False"),
    ("destinos ignorados", K,
     "    for nome in nomes:\n        texto, motivo, mudou",
     "    for nome in ():\n        texto, motivo, mudou"),
    ("destino ausente não bloqueia", K,
     '        if motivo:\n            vereditos.append((None, f"{nome}: {motivo}"))\n            continue',
     "        if motivo:\n            continue"),
    ("pedido: caminho absoluto aceite", K,
     '        if (d.startswith(("/", "~")) or ".." in d.split("/")',
     '        if (".." in d.split("/")'),
    ("âncora não exigida", "agent/validation.py",
     '        motivo = ("sem leitura anterior à execução" if chave not in inicial\n                  else "ilegível antes da execução" if not antes.get("release")',
     '        motivo = ("" if True\n                  else "ilegível antes da execução" if not antes.get("release")'),
    ("valor mudou aceite", "agent/validation.py",
     '                  else "valor mudou durante a task" if antes["release"] != agora else "")',
     '                  else "")'),
    ("isenção do destino sem dados", "agent/validation.py",
     '    return bool(dados) and all(c.get("ok") is True for c in dados) and _rel(alvo, wd) in {',
     '    return all(c.get("ok") is True for c in dados) and _rel(alvo, wd) in {'),
    ("team sem rc", "agent/team.py",
     "                    for ev in tctx.take_structured():\n                        if ev.get(\"kind\") == \"process_result\":\n                            step.exit_code = ev.get(\"returncode\")\n                    # M18",
     "                    # M18"),
    # --- ronda 1 do verifier ---
    ("pedido: destino sem extensão alfabética", K,
     ' or not re.search(r"\\.[^\\W\\d_]\\w*$", d)):',
     '):'),
    ("ficheiro: ponto e hífen retirados", K,
     '        nucleo = tok if tok == release or not prosa else tok.rstrip(".")',
     '        nucleo = tok if tok == release else tok.strip(".-")'),
    ("colado a lixo refuta", K,
     "    parciais = [v for v in outras if release.startswith(v) or v.startswith(release)",
     "    parciais = [v for v in outras if release.startswith(v)"),
    ("«?» aceite", K,
     """_SIMBOLO = re.compile(r"[^\\w\\s.,;:!()'\\"«»`*’-]")""",
     """_SIMBOLO = re.compile(r"[^\\w\\s.,;:!?()'\\"«»`*’-]")"""),
    ("«sem versão» antes da moldura", K,
     '    if fora:\n        return None, f"por explicar: {fora[:6]}"\n    if not versoes:\n        return None, "sem versão"',
     '    if not versoes:\n        return None, "sem versão"\n    if fora:\n        return None, f"por explicar: {fora[:6]}"'),
    ("escrita no trace ignorada", K,
     "    return {alvo[d] for d in out if d in alvo}",
     "    return set()"),
    ("destino sem normalizar", "agent/validation.py",
     '    return bool(dados) and all(c.get("ok") is True for c in dados) and _rel(alvo, wd) in {\n        _rel(t, wd) for t in data_destinations(',
     '    return bool(dados) and all(c.get("ok") is True for c in dados) and alvo in {\n        t for t in data_destinations('),
    ("pedido: pergunta por search", K,
     "    if not _SO_PERGUNTA.fullmatch(frase):",
     "    if not _SO_PERGUNTA.search(frase):"),
    ("pedido: pergunta+guarda por search", K,
     '        m = _PERGUNTA_E_GUARDA.fullmatch(frase)',
     '        m = _PERGUNTA_E_GUARDA.search(frase)'),
    ("pedido: instalada aceite", K,
     '_EM_USO = r"(?:\\s+(?:em\\s+uso|',
     '_EM_USO = r"(?:\\s+(?:instalada|em\\s+uso|'),
    ("pedido: outra máquina aceite", K,
     '_LOCAL = (r"(?:\\s+(?:desta\\s+m[áa]quina|',
     '_LOCAL = (r"(?:\\s+(?:do\\s+servidor|desta\\s+m[áa]quina|'),
    ("pedido: current aceite", K,
     '_OBJ_EN = rf"(?:the\\s+)?kernel',
     '_OBJ_EN = rf"(?:the\\s+)?(?:current\\s+)?kernel'),
    ("pedido: objecto livre no «e guarda»", K,
     '{_GUARDA}(?:\\s+(?:it|that))?\\s+{_PREP}{_DESTINO}", re.I)',
     '{_GUARDA}(?:\\s+[^\\n]*?)?\\s+{_PREP}{_DESTINO}", re.I)'),
    ("pedido: vários destinos", K,
     '{_PREP}{_DESTINO}(?P<diz>\\s+e\\s+diz-me',
     '{_PREP}{_DESTINO}(?:,?\\s+(?:e\\s+)?em\\s+\\S+)?(?P<diz>\\s+e\\s+diz-me'),
    ("symlink na pasta pai aceite", "agent/validation.py",
     "                      if (working_directory / d).resolve() != raiz / os.path.normpath(d) else \"\")",
     "                      if (working_directory / d).is_symlink() else \"\")"),
    ("escrita absoluta ignorada", K,
     "        return os.path.normpath(os.path.relpath(p, raiz) if os.path.isabs(p) else p)",
     "        return os.path.normpath(p)"),
    # --- ronda 3 ---
    ("resposta pedida não exigida", K,
     '    if not (ok_r is None and det_r == "sem versão" and not ob.get("resposta", True)):',
     '    if not (ok_r is None and det_r == "sem versão"):'),
    ("pedido: «linux» aceite", K,
     '_OBJ_PT = rf"(?:a\\s+)?vers[ãa]o\\s+do\\s+kernel{_EM_USO}',
     '_OBJ_PT = rf"(?:a\\s+)?vers[ãa]o\\s+do\\s+kernel(?:\\s+linux)?{_EM_USO}'),
    ("pedido: controlo/«\\»/«:» no destino", K,
     '                or re.search(r"[\\x00-\\x1f\\x7f\\\\:]", d) or not',
     '                or not'),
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
            r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider",
                                "tests/test_kernel_qa.py"], cwd=dst, capture_output=True, text=True)
            morta = r.returncode != 0
            print(("MORTA  " if morta else "VIVA   ") + nome, flush=True)
            if not morta:
                sobreviventes.append(nome)
    print(f"\n{len(MUTACOES) - len(sobreviventes)}/{len(MUTACOES)} mutações detectadas")
    return 1 if sobreviventes else 0


if __name__ == "__main__":
    sys.exit(main())

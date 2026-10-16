"""Mutações das guardas da edição dirigida (2026-10-13). Cada uma desliga UMA
protecção; a bateria tem de a matar. Corre sozinha:
`python3 experiments/edits-2026-10-13/mutacoes.py`."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fase3-2026-10-12"))
from mutacoes import E, main  # noqa: E402

Q, V, VF, R = "agent/edit_qa.py", "agent/validation.py", "agent/verification.py", "agent/runtime.py"
MUTACOES = [
    # interpretação
    ("Q: resto do pedido ignorado", Q, "    if not _SOBRA_VAZIA.fullmatch(sobra):\n        return []", "    if False:\n        return []"),
    # compostas: a regra do resto também as apanha; desliga-se com ela
    ("Q: negação ignorada (+resto)", Q, [(Q, "    if not _SOBRA_VAZIA.fullmatch(sobra):\n        return []", "    if False:\n        return []"), (Q, "    if any(_NEGADO.search(texto[:s[0]]) for s in spans):", "    if False:")], None),
    ("Q: vários ficheiros aceites", Q, "    if len(ficheiros) != 1:\n        return []", "    if not ficheiros:\n        return []"),
    ("Q: nome citado com espaços aceite (+resto)", Q, [(Q, "    if not _SOBRA_VAZIA.fullmatch(sobra):\n        return []", "    if False:\n        return []"), (Q, "    if any(alvo in _sem_aspas(q.group(0))", "    if False and any(alvo in _sem_aspas(q.group(0))")], None),
    ("Q: várias edições aceites (+resto)", Q, [(Q, "    if not _SOBRA_VAZIA.fullmatch(sobra):\n        return []", "    if False:\n        return []"), (Q, "    if len(achados) != 1:\n        return []", "    if not achados:\n        return []")], None),
    ("Q: clítico sem concordância", Q, "        if concorda:", "        if True:"),
    ("Q: chave=valor fora do .ini", Q, '    if ob["op"] == "set" and ext not in _EXT_CHAVE_VALOR:', "    if False:"),
    ("Q: «sem mexer no resto» ignorado", Q, '"keep_rest": bool(manter)', '"keep_rest": False'),
    ("Q: pronome como propriedade", Q, '_PROP = r"(?!(?:it|this|that|isso|isto|aquilo)\\b)', '_PROP = r"('),
    ("Q: prefixo de fuga aceite (+resto)", Q, [(Q, "    if not _SOBRA_VAZIA.fullmatch(sobra):\n        return []", "    if False:\n        return []"), (Q, '            or not re.search(rf"(?<![\\w./~\\\\-]){re.escape(alvo)}", texto)):', "            ):")], None),
    ("Q: .. no meio aceite", Q, '    if (".." in alvo.split("/") or ext not in _EXT_TEXTO', "    if (ext not in _EXT_TEXTO"),
    # prova
    ("P: token sem fronteiras", Q, '    a = rf"(?<![\\w{_COMBINANTES}])" if re.match(r"\\w", s) else ""\n    b = rf"(?![\\w{_COMBINANTES}])" if re.search(r"\\w$", s) else ""', '    a = b = ""'),
    ("P: várias ocorrências aceites", Q, "    if n > 1:\n", "    if False:\n"),
    ("P: linha inalterada não refuta", Q, "        return False, f\"a linha {i + 1} ainda tem «{ob['old']}» (não foi alterada)\"", "        return True, \"\""),
    ("P: valor novo ausente não refuta", Q, "    if not new.search(depois_t):", "    if False:"),
    ("P: colateral aceite", Q, "    if _resto_igual(antes, depois, i, j) and not so_eol:", "    if True:"),
    ("P: «sem mexer no resto» não refuta", Q, '    if ob.get("keep_rest") and not _so_finais_de_linha(antes, depois, i, j):', "    if False:"),
    ("P: finais de linha contam como resto igual", Q, "    if _resto_igual(antes, depois, i, j) and not so_eol:", "    if _so_finais_de_linha(antes, depois, i, j):"),
    ("P: valor anterior não confirmado", Q, '    if ob.get("old") is not None and valor_antes != ob["old"]:', "    if False:"),
    ("P: várias chaves antes aceites", Q, "    if len(ea) != 1:", "    if not ea:"),
    ("P: chave duplicada no fim aceite", Q, "    if len(na_seccao) > 1:", "    if False:"),
    ("P: secção ignorada", Q, "na_seccao = [e for e in ed if e[1] == seccao and _fold(e[2]) == _fold(chave)]", "na_seccao = [e for e in ed if _fold(e[2]) == _fold(chave)]"),
    ("P: comentário em linha refuta", Q, '        if valor.startswith(ob["new"]) and re.match(r"\\s*[;#]", valor[len(ob["new"]):]) \\\n                or _sem_aspas(valor) == ob["new"]:', "        if False:"),
    ("P: BOM ignorado", Q, '    if antes_t.startswith("\\ufeff") != depois_t.startswith("\\ufeff"):', "    if False:"),
    ("P: já valia o valor pedido", Q, '    if valor_antes == ob["new"]:', "    if False:"),
    # registo e leitura
    ("V: registo sem verificação do sha", V, '        if antes is None or hashlib.sha256(antes).hexdigest() != e["sha"]:', "        if antes is None:"),
    ("V: symlink no caminho aceite", V, "        if os.path.realpath(p) != os.path.normpath(p.absolute()):\n            return None, None, \"ligação simbólica no caminho\"", "        if False:\n            return None, None, \"\""),
    ("V: leitura instável aceite", V, "            or (a.st_size, a.st_mtime_ns) != (b.st_size, b.st_mtime_ns) or len(bruto) != b.st_size):", "            and False):"),
    ("V: permissões ignoradas", V, '        if ok and ob.get("keep_rest") and stat.S_IMODE(st.st_mode) != e.get("mode"):', "        if False:"),
    ("V: ausente no fim sem veredicto", V, '        if motivo == "ausente":\n            checks.append', '        if False:\n            checks.append'),
    ("V: registo reescrito", V, "os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600", "os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600"),
    ("V: editado não prova o artefacto §42", V, "proven_data_destination(task, checks, alvo) or proven_edit(checks, alvo, wd):", "proven_data_destination(task, checks, alvo):"),
    ("R: registo também numa retomada", R, 'edit_targets_snapshot(task, wd, self.config.state_root / "edit-snapshots")\n                    if not task.steps else None)', 'edit_targets_snapshot(task, wd, self.config.state_root / "edit-snapshots"))'),
    # critério e gate
    ("F: critério sem evidência", VF, '    m = _EDICAO_DO_MOLDE.fullmatch(criterion)\n    if m:\n        return ((f"check:editado:{m.group(1)}",), ())', ""),
    ("F: sem caminho independente", VF, "                                     or _compara_com_original(task, criterio, positivos))", ")"),
    ("E: porta da edição volta a ser estado do mundo", E, '    elif "world:" in direct_evidence(_sem_clausula_de_edicao(task.request)):', '    elif "world:" in direct_evidence(task.request):'),
    ("E: sem requisito de edição", E, '        out.append({"kind": "edit", "target": e["target"],', '        (lambda *a: None)({"kind": "edit", "target": e["target"],'),
    # verifier/sec-review 2026-10-16
    ("Q: enquadramento em qualquer posição", Q, 're.compile(r"^\\s*(?:corrige|corrija|altera', 're.compile(r"\\b(?:corrige|corrija|altera'),
    ("Q: enquadramento com palavras quaisquer", Q, "(?:{_OBJECTO_DO_ENQUADRAMENTO}\\s+){{0,3}}", "(?:[^\\W\\d_][\\w-]{{0,30}}\\s+){{0,4}}?"),
    ("P: marcas combinantes ignoradas", Q, "    a = rf\"(?<![\\w{_COMBINANTES}])\"", "    a = r\"(?<!\\w)\""),
    ("P: alinhamento sem tecto", Q, "    if len(antes) * len(depois) > _MAX_ALINHAMENTO:", "    if False:"),
    ("P: leitura por linhas não cruzada com o configparser", Q, '    if linhas != do_cp:\n        return [], "desalinhado"', '    if False:\n        return [], "desalinhado"'),
    ("P: interpolação e comentário em linha aceites", Q, '    if "%(" in valor_antes or "${" in valor_antes or re.search(r"\\s[;#]", valor_antes):', "    if False:"),
    ("P: chave mudada de linha aceite", Q, "    if ok and j != i:", "    if False:"),
    ("P: caixa da chave exacta", Q, "e[1] == seccao and _fold(e[2]) == _fold(chave)]", "e[1] == seccao and e[2] == chave]"),
    ("P: cabeçalho só com ] no fim", Q, "        m = _SECCAO.match(s)", "        m = _SECCAO.fullmatch(s)"),
    ("V: hard link aceite", V, "        if st.st_nlink != 1:", "        if False:"),
    ("V: credential store copiada", V, "        if _em_credential_store(p):", "        if False:"),
    ("V: pasta do registo com o umask", V, "destino.parent.mkdir(mode=0o700, parents=True, exist_ok=True)", "destino.parent.mkdir(parents=True, exist_ok=True)"),
    ("V: blob lido seguindo tudo (timeout esperado)", V, "            antes = _le_estavel(blob.parent.resolve() / blob.name)[0]", "            antes = blob.read_bytes()"),
    ("T: registo fora dos dirs protegidos", "agent/tools.py", '"missions", "logs", "documents", "edit-snapshots")', '"missions", "logs", "documents")'),
]
TESTES = ["tests/test_edit_qa.py", "tests/test_fase2_remocao_citada.py", "tests/test_nomes_citados.py"]

if __name__ == "__main__":
    sys.exit(main(MUTACOES, TESTES))

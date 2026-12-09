"""Validação. Um agente não diz "feito" sem verificar — e não diz "certo" quando só
verificou que correu.

Dois níveis, porque são coisas diferentes:

  execution — o processo terminou bem, o ficheiro existe, o formato é válido.
  content   — o RESULTADO foi verificado contra algo independente: testes que
              correm, ficheiro que decodifica com as propriedades esperadas,
              transcrição comparada com referência conhecida.

Veredictos:
  PASS      todos os checks ok E pelo menos um é de conteúdo.
  EXECUTED  todos os checks ok mas só de execução: correu, o conteúdo não está
            provado. É o estado honesto para a maioria das tarefas de media.
  FAIL      algum check falhou.
  PARTIAL   nada aplicável (nem provado nem refutado).

Não existe "qualidade universal": um resumo ou uma descrição não têm verificação
objectiva e ficam em EXECUTED, com a limitação escrita.
"""
from __future__ import annotations

import glob
import hashlib
import importlib.util
import json
import os
import re
import shlex
import stat
import sys
import tempfile
import time
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class Validation:
    verdict: str = "PARTIAL"          # PASS | EXECUTED | FAIL | PARTIAL
    checks: list[dict] = field(default_factory=list)
    limitations: list[str] = field(default_factory=list)
    response_ref: str = ""

    def to_dict(self) -> dict:
        return {"verdict": self.verdict, "checks": self.checks,
                "limitations": self.limitations, "response_ref": self.response_ref}


# B1: checks `level == "content"` que só provam EXISTÊNCIA (ficheiro com ≥1
# byte, recurso importável). Contam para o veredicto como sempre; o que muda
# é o que se diz ao utilizador sobre o PASS.
# `protegido:` prova que OUTRO ficheiro não mudou, nada sobre o entregável.
_PROVA_DE_EXISTENCIA = ("entregavel:", "recurso:", "protegido:", "removido:")


def proof_note(verdict: str, checks: list) -> str:
    """A nota que acompanha o veredicto. «conteúdo verificado» só quando algum
    check ok de nível `content` prova conteúdo; com prova só de existência,
    «existência verificada; conteúdo não verificado»."""
    if verdict == "PASS":
        conteudo = any(c.get("ok") is True and c.get("level") == "content"
                       and not str(c.get("check", "")).startswith(_PROVA_DE_EXISTENCIA)
                       for c in checks or [])
        return (" (conteúdo verificado)" if conteudo
                else " (existência verificada; conteúdo não verificado)")
    return {"EXECUTED": " (correu sem erros; conteúdo não verificado)",
            "FAIL": " (verificação falhou: o resultado está errado)",
            "PARTIAL": " (sem verificações aplicáveis)"}.get(verdict, "")


PROBE_TOOLS = {"read_file", "grep", "list_dir", "find_files", "doc_read",
               "data_query", "sql_validate",
               # M34.1: inspecção de media é leitura, tal como read_file.
               # `media_probe` a falhar num ficheiro corrompido é informação
               # sobre esse ficheiro — era contado como defeito do entregável,
               # e numa task cujo produto é reportar o ficheiro corrompido
               # isso transformava o trabalho certo em falha.
               "media_probe", "image_ocr", "image_describe"}


def is_probe_step(step) -> bool:
    """Sonda de diagnóstico: ler, procurar, correr testes de leitura. Uma sonda
    falhada é informação, não defeito do entregável.

    Definição ÚNICA. Estava duplicada no runtime numa versão mais frouxa, que
    tratava QUALQUER `run` falhado como sonda — e por isso um comando falhado
    qualquer bastava para uma task com conteúdo quebrado acabar COMPLETED.
    """
    if step.tool in PROBE_TOOLS:
        return True
    if step.tool == "run":
        cmd = (step.args or {}).get("command", "")
        return "pytest" in cmd or "py_compile" in cmd
    return False


def _run(cmd: list[str], cwd: Path, timeout: int = 120, no_net: bool = False) -> tuple[int, str]:
    # pytest executa código escrito pela task (test_*.py, conftest.py): mesma
    # fronteira que a tool `run` — bwrap, estado protegido, sem IPC do host
    # (sec-review 2026-10-08: corria no host com o env completo).
    # P0-B: rede NEGADA SEMPRE. `no_net` mantém-se na assinatura por
    # compatibilidade, mas já não é o único caminho seguro: a validação nunca
    # precisa de egress, e o netns é parte da fronteira por omissão. Sem
    # isolamento verificado devolve -1 e não executa nada (fail-closed).
    from . import runtime_exec, tools
    ws = cwd.resolve()
    # Uma lease por comando: a validação executa comandos distintos (py_compile,
    # pytest, ffprobe) e a lease é vinculada à execução efectiva; reutilizar a
    # lease do passo para comandos diferentes era ambíguo.
    lease = runtime_exec.issue_lease(
        task_id="internal", tool="validation", network="none",
        privileged=False, ttl=60, max_uses=1)
    try:
        res = runtime_exec.execute(runtime_exec.ExecutionRequest(
            argv=tuple(cmd), cwd=ws, timeout=timeout,
            protected=tuple(tools._protected_state_dirs()), tool="validation",
            task_id="internal", lease_id=lease, purpose="validation"))
    finally:
        runtime_exec.revoke_lease(lease)
    if res.state in ("SANDBOX_REFUSED", "INVALID", "SPAWN_ERROR"):
        return -1, res.refusal_reason
    if res.state == "TIMEOUT":
        return -1, "timeout"
    texto = (res.stdout[-2000:] if res.stdout else "") + \
            (res.stderr[-2000:] if res.stderr else "")
    return res.exit_code if res.exit_code is not None else -1, texto


# C4b: RECUPERAÇÃO DETERMINÍSTICA. Um passo falhado só conta como corrigido por
# um sucesso posterior da MESMA tool sobre o MESMO alvo operacional. Partilhar
# palavras não chega: `python3 -c "import zipfile..."` e `python3 -c "import os;
# print(1)"` partilham {python3, import} e não têm nada a ver um com o outro. Na
# dúvida não há recuperação: a falha continua a bloquear a conclusão
# (INCOMPLETE via `gate_completion`), nunca é inventada uma equivalência.
_TOOLS_POR_CAMINHO = frozenset({"write_file", "delete", "read_file", "list_dir", "doc_read"})
_INTERPRETADORES = frozenset({"python", "python3", "bash", "sh", "node", "perl", "ruby"})
_GENERICOS = _INTERPRETADORES | {"-c", "import", "]"}
_LITERAL = re.compile(r"'([^']*)'|\"([^\"]*)\"")
_OPERADOR_SHELL = re.compile(r"[;&|<>()]+")


def _assinatura_run(comando: str):
    """(programa, alvos) de um comando `run`, ou None quando não é determinável
    (erro de parsing, comando composto). Alvos são os argumentos não-flag e, no
    código de um `-c`, os literais com forma de caminho (`'pacote.zip'`); nunca
    o interpretador, `-c`, `import` nem nomes de módulos."""
    lex = shlex.shlex(comando, posix=True, punctuation_chars=True)
    lex.whitespace_split = True
    try:
        palavras = list(lex)
    except ValueError:
        return None
    if not palavras or any(_OPERADOR_SHELL.fullmatch(p) for p in palavras):
        return None
    programa, resto, alvos = palavras[0], palavras[1:], set()
    if programa in _INTERPRETADORES and "-c" in resto:
        i = resto.index("-c")
        codigo = resto[i + 1] if i + 1 < len(resto) else ""
        resto = resto[:i] + resto[i + 2:]
        alvos |= {a or b for a, b in _LITERAL.findall(codigo)
                  if re.search(r"[./]", a or b)}
    alvos |= {p for p in resto if not p.startswith("-") and p not in _GENERICOS}
    return programa, alvos


_PREFIXO_TOOL_DESCONHECIDA = "tool desconhecida:"


def _tool_desconhecida(s) -> bool:
    """Passo rejeitado por nome de tool inexistente. O runtime rejeita-o com
    `continue` ANTES de qualquer execução (runtime.py:1622, team.py:423/1087),
    por isso tem efeito zero — nunca tocou no mundo.

    O prefixo do erro sozinho NÃO basta: `step.error` também transporta stderr
    REAL de uma tool que executou (runtime.py:1825, team.py:531/1167), e esse
    texto não é fiável — um script de terceiros ou o corpo de uma resposta HTTP
    pode imprimir exactamente este prefixo e forjar «efeito zero» para um passo
    que teve efeito irreversível (achado do verifier, §17). `exit_code` também
    não serve de guarda: fica `None` por desenho em toda a família de tools que
    não é `run` (tools.py:1085 é o único emissor de `process_result`), logo um
    `http_post`/`write_file` com efeito real passaria à mesma. O ÚNICO sinal
    estrutural fiável é `attempted`, escrito a `False` SÓ nas três rejeições e
    nunca tocado por nenhuma tool real (contracts.py). Garante a precondição de
    efeito zero de que depende a invariante de equivalência."""
    return (s.attempted is False and bool(s.error)
            and str(s.error).startswith(_PREFIXO_TOOL_DESCONHECIDA))


def _recupera(falha, sucesso) -> bool:
    """`sucesso` corrige `falha`? Mesma tool e mesmo alvo operacional
    normalizado: o mesmo caminho nas tools de ficheiro (o conteúdo é da prova
    de conteúdo, não da recuperação); em `run`, o mesmo comando ou o mesmo
    programa com os alvos da falha todos presentes no sucesso; nas restantes,
    os mesmos argumentos."""
    if falha.tool != sucesso.tool:
        # Uma tool DESCONHECIDA alucinada é rejeitada com efeito ZERO (runtime.py
        # :1622, team.py:423/1087 rejeitam com `continue` antes de executar). Um
        # passo morto de efeito zero seguido de um `sucesso` com os MESMOS args é,
        # em efeito no mundo e em resultado provável, igual a ter corrido só esse
        # `sucesso` — execução sempre alcançável. Creditar a recuperação NÃO cria
        # nenhum estado de conclusão novo: quem decide COMPLETED é o mesmo gate
        # (`_accao_sem_execucao`, entregáveis M35/§42) que decidiria o sucesso
        # sozinho. Por isso NÃO se inspecciona o nome alucinado (input não fiável,
        # classificar por verbo é frágil entre línguas). Invariante testada: o
        # gate de halluc+sucesso é igual ao gate de sucesso sozinho.
        if _tool_desconhecida(falha):
            # chaves ao estilo CLI (`--path`) são o mesmo argumento (bench c2a7098-r3)
            a = {str(k).lstrip("-"): v for k, v in (falha.args or {}).items()}
            return bool(a) and a == (sucesso.args or {})
        return False
    a, b = falha.args or {}, sucesso.args or {}
    if falha.tool == "run":
        ca = " ".join(str(a.get("command", "")).split())
        cb = " ".join(str(b.get("command", "")).split())
        if ca and ca == cb:
            return True
        sa, sb = _assinatura_run(ca), _assinatura_run(cb)
        return bool(sa and sb and sa[0] == sb[0] and sa[1] and sa[1] <= sb[1])
    if falha.tool in _TOOLS_POR_CAMINHO:
        pa, pb = a.get("path"), b.get("path")
        return bool(pa and pb) and os.path.normpath(str(pa)) == os.path.normpath(str(pb))
    return bool(a) and a == b


_REMOCAO = frozenset({"rm", "rmdir", "unlink", "shred"})


def _confirma_remocao(falha, task, working_directory: Path) -> bool:
    """`ls lixo.tmp` falhado depois de `rm lixo.tmp` é a prova de que o rm
    resultou, não uma falha por recuperar (opevo 2026-10-06: «apaga e confirma»
    acabava INCOMPLETE). Só conta uma leitura (READ_ONLY) cujos alvos foram
    TODOS removidos com sucesso num passo anterior (`delete`, ou `rm`/`rmdir`/
    `unlink`/`shred` simples) e continuam ausentes do disco, dentro do workspace."""
    from .contracts import RiskLevel
    from .tools import classify_command
    cmd = str((falha.args or {}).get("command", "")) if falha.tool == "run" else ""
    sig = _assinatura_run(cmd)
    if not sig or not sig[1] or classify_command(cmd, working_directory) != RiskLevel.READ_ONLY:
        return False
    removidos = set()
    for s in task.steps:
        if s.n >= falha.n or not s.ok:
            continue
        a = s.args or {}
        if s.tool == "delete" and a.get("path"):
            removidos.add(os.path.normpath(str(a["path"])))
        elif s.tool == "run":
            r = _assinatura_run(str(a.get("command", "")))
            if r and r[0] in _REMOCAO:
                removidos |= {os.path.normpath(x) for x in r[1]}
    raiz = os.path.realpath(working_directory)
    for alvo in map(os.path.normpath, sig[1]):
        caminho = os.path.normpath(os.path.join(raiz, alvo))
        # comparação literal: com `rm -rf *`, um `cat x` falhado não prova que
        # x existia e foi removido (sec-review 2026-10-06)
        if (alvo not in removidos
                or os.path.commonpath([raiz, caminho]) != raiz
                or glob.glob(caminho) or os.path.lexists(caminho)):
            return False
    return True


# Closeout §8: a resposta final a afirmar que os testes passam não é prova. Sem
# escritas o pytest não corria, e "Todos os testes passaram" sem nenhum passo
# (ou com `pytest || true`) acabava COMPLETED. Os testes correm quando o pedido
# manda correr/corrigir testes ou a resposta alega sucesso; ficam de fora só os
# relatos honestos (admitem falha sem alegar sucesso). Heurístico: o objectivo
# é que alegar sucesso nunca poupe a verificação, não classificar toda a prosa.
_SUCESSO = (r"(?:sucesso|successful\w*|ok|verdes?|green|impec[áa]ve\w*|validad\w*|limp[ao]s?"
            r"|0\s+(?:falhas|problemas|erros|failures|errors|issues)|sem\s+(?:falhas|problemas|erros)"
            r"|no\s+(?:failures|errors|issues))")
_NOME_TESTE = (r"(?:testes?|tests?(?!\s+drive)|suite(?!\s+(?:de|da|do)\s+(?!testes?\b))|pytest"
               r"|cen[áa]rios\s+de\s+teste)")
_ALEGA_TESTES_OK = re.compile(
    r"\b(?:tod[oa]s\s+os\s+testes\s+(?:passa\w*|est[ãa]o\s+(?:verdes|a\s+passar|ok))"
    r"|(?<!\d\s)testes?\s+(?:passa(?:ram|m)|ficaram\s+(?:verdes|a\s+passar)|est[ãa]o\s+(?:todos\s+)?(?:verdes|a\s+passar|ok))"
    r"|tudo\s+(?:passa\w*|verde)|all\s+green|green\s+across|\b0\s+failed"
    r"|all\s+tests\s+pass\w*|(?<!\d\s)tests\s+(?:passed|pass|are\s+(?:passing|green|ok))"
    r"|corrigi\s+(?:o|os)\s+testes?"
    # classe, não frases: nome de teste e vocabulário de sucesso na mesma frase
    rf"|{_NOME_TESTE}\b[^.!?\n]{{0,60}}\b{_SUCESSO}\b|{_SUCESSO}\b[^.!?\n]{{0,60}}\b{_NOME_TESTE}\b)", re.I)
_ADMITE_FALHA = re.compile(r"\b[1-9]\d*\s+(?:failed|errors?|falh\w*|erros?)\b"
                           r"|\bfalh(?:am|aram|ou|a|ando)\b|\bfail(?:s|ed|ing)?\b|n[ãa]o\s+passa", re.I)
_PEDE_TESTES = re.compile(
    r"\b(?:corr[ea]\w*|execut\w*|lan[çc]\w*|run|fix\w*|corrig\w*|repar\w*|resolv\w*|p[õo]e"
    r"|verific\w*|valid\w*|make)\b[^.?!\n]{0,60}\b(?:testes?|tests?|pytest|suite)\b"
    r"|\btestes?\s+pass[ae]\w*|\btests?\s+pass\b", re.I)


def _testes_por_confirmar(task) -> bool:
    r = getattr(task, "result", "") or ""
    alega = _ALEGA_TESTES_OK.search(r)
    if _ADMITE_FALHA.search(r) and not alega:
        return False
    return bool(alega or _PEDE_TESTES.search(getattr(task, "request", "") or ""))


def validate(task, working_directory: Path) -> Validation:
    """Valida uma task concluída. Para tarefas de código corre testes/lint/compile
    quando disponíveis; caso contrário valida que os passos previstos correram."""
    from .verification import response_ref
    v = Validation(response_ref=response_ref(task))
    wrote_files = any(s.tool in ("write_file", "delete") and s.ok for s in task.steps)
    is_py = (working_directory / "pyproject.toml").exists() or \
            any((working_directory).glob("*.py")) or \
            any((working_directory).rglob("test_*.py"))

    # 1) passos falhados? Sondas read-only (diagnóstico: pytest de leitura, reads,
    # queries) não contam para o veredicto quando o entregável verifica verde —
    # a falha de uma sonda é parte do diagnóstico, não defeito do resultado.
    # A honestidade fica garantida pelas verificações objectivas (pytest/py_compile).
    all_failed = [s for s in task.steps if s.ok is False and s.status.value == "FAILED"]
    failed = [s for s in all_failed if not is_probe_step(s)]
    n_probes = len(all_failed) - len(failed)
    # auto-correcção DENTRO da mesma task: um passo que falhou e cuja MESMA
    # tool teve sucesso num passo POSTERIOR não bloqueia sozinho o veredicto —
    # falhar e corrigir dentro do próprio loop ReAct é sinal de que o agente
    # detectou e resolveu o próprio erro, não o mesmo que nunca o detectar.
    # Continua VISÍVEL (detail/limitations) — nunca escondido, só não força
    # FAIL isolado; qualquer verificação de conteúdo continua a aplicar-se à
    # mesma (achado real, missão M9 §investigação data workload).
    recovered = [s for s in failed
                if any(s2.ok and s2.n > s.n and _recupera(s, s2)
                       for s2 in task.steps)]
    unrecovered = [s for s in failed if s not in recovered]
    ausencia = [s for s in unrecovered if _confirma_remocao(s, task, working_directory)]
    unrecovered = [s for s in unrecovered if s not in ausencia]
    detail = (f"{len(unrecovered)} passo(s) falhados sem correcção" if unrecovered
             else "todos os passos ok")
    if ausencia:
        detail += f" (+{len(ausencia)} leitura(s) falhada(s) a confirmar ausência de alvo removido)"
    if recovered:
        detail += f" (+{len(recovered)} falha(s) corrigida(s) num passo posterior)"
        v.limitations.append(
            f"{len(recovered)} passo(s) falharam e foram corrigidos dentro da mesma task "
            "(mesma tool teve sucesso depois) — visível no ledger, não afecta o veredicto sozinho")
    if n_probes:
        detail += f" (+{n_probes} sonda(s) de diagnóstico ignorada(s))"
    v.checks.append({"check": "passos sem falha", "level": "execution",
                     "ok": not unrecovered,
                     "detail": detail})

    # M35: ENTREGÁVEIS DECLARADOS no pedido. É a prova determinística que
    # faltava: sem ela, "escreve RELATORIO.md" não tinha nenhuma verificação
    # capaz de o exigir, e a ausência do ficheiro passava despercebida com a
    # task dada por concluída. Existir e não estar vazio é tudo o que isto
    # prova — o CONTEÚDO não é validado aqui, e é por isso que o nível é
    # `content` mas o critério correspondente só afirma existência.
    from .executive import declared_deliverables
    raiz = working_directory.resolve()
    for nome in declared_deliverables(getattr(task, "request", "") or ""):
        p = working_directory / nome
        # o ficheiro tem de estar DENTRO do workspace depois de resolvido: um
        # symlink `RELATORIO.md -> /etc/hostname` existe e não está vazio, e
        # sem isto provava o entregável sem nada ter sido escrito.
        try:
            dentro = p.resolve().is_relative_to(raiz)
        except OSError:
            dentro = False
        existe = dentro and p.is_file() and p.stat().st_size > 0
        achado = p if existe else None
        # Recursão de entregável (achado da auditoria, cenário F): um entregável
        # nomeado só pela BASE ("notas.md") pode ter sido criado numa subpasta
        # ("saida/notas.md"). A verificação plana dava-o por ausente -> falso
        # FAILED. Procura o mesmo basename em profundidade, sempre confinado ao
        # workspace. Se o pedido declarou uma PASTA no nome, a localização É um
        # requisito e NÃO se recorre: o caminho exacto tem de existir.
        if not existe and "/" not in nome and "\\" not in nome:
            for cand in sorted(working_directory.rglob(nome)):
                try:
                    if (cand.resolve().is_relative_to(raiz) and cand.is_file()
                            and cand.stat().st_size > 0):
                        achado, existe = cand, True
                        break
                except OSError:
                    continue
        if existe and achado is not None:
            rel = achado.relative_to(raiz)
            detail = f"{achado.stat().st_size} bytes"
            if str(rel) != nome:
                detail += f" (em {rel})"
        elif not dentro:
            detail = f"{nome} fora do workspace"
        else:
            detail = f"{nome} ausente ou vazio no workspace"
        v.checks.append({
            "check": f"entregavel:{nome}", "level": "content", "ok": existe,
            "detail": detail})

    # M36.2: CONTEÚDO dos entregáveis, quando o pedido declara uma regra
    # decidível sem LLM. O bloco acima prova existência; este prova a única
    # coisa a mais que se consegue provar com uma régua, não com uma opinião.
    conteudo, limites = content_checks(task, working_directory)
    v.checks.extend(conteudo)
    v.limitations.extend(limites)
    v.checks.extend(copy_checks(task, working_directory))

    dados, dados_lim = data_checks(task, working_directory)
    v.checks.extend(dados)
    v.limitations.extend(dados_lim)
    v.checks.extend(secret_checks(task, working_directory))
    protegidos, prot_lim = protected_checks(task, working_directory)
    v.checks.extend(protegidos)
    v.limitations.extend(prot_lim)
    removidos, rem_lim = removal_checks(task, working_directory)
    v.checks.extend(removidos)
    v.limitations.extend(rem_lim)
    organizados, org_lim = organization_checks(task, working_directory)
    v.checks.extend(organizados)
    v.limitations.extend(org_lim)
    editados, edit_lim = edit_checks(task, working_directory)
    v.checks.extend(editados)
    v.limitations.extend(edit_lim)
    comportamento, comp_lim = behavior_checks(task, working_directory)
    v.checks.extend(comportamento)
    v.limitations.extend(comp_lim)

    # B3:RECURSOS EXTERNOS declarados (bibliotecas/pacotes/módulos de que a
    # task DEPENDE). A existência é provada por um probe do próprio sistema
    # (importlib), nunca pela palavra do agente (M36.2). Só emite prova
    # POSITIVA; "não encontrei" e "fabricado no workspace" ficam em limitações e
    # o critério correspondente continua por provar — o que basta para
    # `gate_completion` não concluir, sem inventar uma refutação.
    recursos, rec_lim = resource_checks(task, working_directory)
    v.checks.extend(recursos)
    v.limitations.extend(rec_lim)

    # 2) para código que alterou ficheiros: compilar/testar
    if (wrote_files or _testes_por_confirmar(task)) and is_py:
        rc, out = _run(["python3", "-m", "py_compile",
                        *[str(p) for p in working_directory.rglob("*.py")][:50]],
                       working_directory)
        v.checks.append({"check": "py_compile", "level": "content",
                         "ok": rc == 0, "detail": out[:400]})
        # testes se existirem. Sem `test_*.py`, outros `test*.py` (ex.:
        # `teste_x.py`) não são recolhidos pela descoberta do pytest e os testes
        # escritos pela task ficavam por correr: passam-se explicitamente.
        extra = ([] if any(working_directory.rglob("test_*.py"))
                 else sorted(str(p) for p in working_directory.rglob("test*.py"))[:50])
        if extra or any(working_directory.rglob("test_*.py")):
            # §23: o pytest corre código do agente fora dos eixos contados; com
            # writes/net declarados no budget corre sem rede
            bud = task.context.get("budget") if isinstance(task.context, dict) else None
            no_net = isinstance(bud, dict) and any(
                bud.get(k) is not None for k in ("max_writes", "max_network_requests"))
            rc, out = _run(["python3", "-m", "pytest", "-q", "--no-header", *extra],
                           working_directory, 180, no_net=no_net)
            if rc == -1:
                v.limitations.append("pytest indisponível; testes não corridos: " + out[:200])
            elif extra and rc == 5:
                # `test*.py` passados explicitamente sem nenhum teste (ex.:
                # `testdata.py`): nada recolhido não é falha nem prova
                v.limitations.append("pytest: nenhum teste recolhido em " + ", ".join(
                    Path(e).name for e in extra[:5]))
            else:
                v.checks.append({"check": "pytest", "level": "content",
                                 "ok": rc == 0, "detail": out[-600:]})
    elif wrote_files:
        v.limitations.append("ficheiros alterados mas projeto não-Python: validação de testes não aplicada")

    # 3) media produzido nesta task: um ficheiro existir não prova nada. Decode +
    # propriedades esperadas é o que dá para verificar objectivamente (§4).
    v.checks.extend(media_content_checks(task, working_directory))

    v.limitations.extend(f"artefacto não pedido, não verificado (não conta para a conclusão): {a}"
                         for a in auxiliary_artifacts(task, v.checks))

    # veredito — fail-biased: verificação automática falhada (ex.: py_compile,
    # pytest) é FAIL objectivo, não "parcial". PARTIAL fica reservado para tasks
    # sem verificações aplicáveis (nada provado nem refutado).
    oks = [c["ok"] for c in v.checks]
    tem_conteudo = any(c.get("level") == "content" for c in v.checks)
    if not oks:
        v.verdict = "PARTIAL"
        v.limitations.append("sem verificações automáticas aplicáveis a esta tarefa")
    elif not all(oks):
        # falha de verificação automática → FAIL (a evidência negativa é real)
        v.verdict = "FAIL"
    elif tem_conteudo:
        v.verdict = "PASS"
    else:
        # o passo crítico desta missão: execução limpa NÃO é conteúdo correcto.
        v.verdict = "EXECUTED"
        v.limitations.append(
            "execução validada; conteúdo NÃO verificado independentemente "
            "(nenhuma verificação objectiva aplicável ao que foi produzido)")
    return v


# ---------------------------------------------------------------------------
# M36.2 — prova determinística de conteúdo textual
# ---------------------------------------------------------------------------
# Um ficheiro de texto que não caiba aqui não é lido: a prova exige contar
# linhas e cabeçalhos do ficheiro INTEIRO, e uma leitura truncada contaria
# menos do que existe — o que produziria uma refutação falsa, o pior erro
# possível neste sistema. 4 MiB é folgado para qualquer entregável textual
# declarado num pedido.
_MAX_CONTENT_BYTES = 4 * 1024 * 1024


_MAX_LINHAS_XLSX = 100_000
# o que se aceita descomprimir de um zip (xlsx/docx), contado nos bytes REAIS:
# o tamanho no cabeçalho é declarado por quem fez o ficheiro e não limita nada
_MAX_ZIP_DESCOMPRIMIDO = 16 * _MAX_CONTENT_BYTES


def _zip_acima_do_limite(z) -> str:
    """Nome do membro em que a descompressão real passa do limite total, ou ""."""
    total = 0
    for info in z.infolist():
        with z.open(info) as f:
            while bloco := f.read(1 << 20):
                total += len(bloco)
                if total > _MAX_ZIP_DESCOMPRIMIDO:
                    return info.filename
    return ""


def _xlsx_texto(bruto: bytes) -> tuple[str, str]:
    """`(tsv, motivo)`: os VALORES da única folha com dados, como TSV, sem
    linhas e colunas vazias no fim. Só texto e números têm leitura sem
    ambiguidade; fórmulas (sem valor calculado guardado), datas, booleanos,
    várias folhas ou openpyxl ausente dão motivo, que é limitação e nunca
    refutação (mesmo contrato do texto não UTF-8)."""
    import csv
    import io
    import zipfile
    try:
        import openpyxl
    except ImportError:
        return "", "openpyxl indisponível: xlsx não lido"
    try:
        with zipfile.ZipFile(io.BytesIO(bruto)) as z:
            if nome := _zip_acima_do_limite(z):
                return "", f"xlsx: {nome} acima do limite de descompressão"
        wb = openpyxl.load_workbook(io.BytesIO(bruto), read_only=True, data_only=False)
    except Exception as e:  # zip/XML inválidos levantam tipos variados; fica registado
        return "", f"xlsx ilegível ({type(e).__name__})"
    try:
        folhas = []
        for ws in wb.worksheets:
            linhas = []
            for i, r in enumerate(ws.iter_rows(values_only=True)):
                if i >= _MAX_LINHAS_XLSX:
                    return "", f"folha acima de {_MAX_LINHAS_XLSX} linhas"
                for v in r:
                    if isinstance(v, bool) or not isinstance(v, (str, int, float, type(None))):
                        return "", f"célula {type(v).__name__} sem leitura canónica"
                    if isinstance(v, str) and v.startswith("="):
                        return "", "fórmula sem valor calculado"
                linhas.append(["" if v is None else str(int(v)) if isinstance(v, float)
                               and v.is_integer() else str(v) for v in r])
            while linhas and not any(c.strip() for c in linhas[-1]):
                linhas.pop()
            if linhas:
                folhas.append(linhas)
    finally:
        wb.close()
    if len(folhas) != 1:
        return "", f"{len(folhas)} folhas com dados: sem leitura única"
    linhas = folhas[0]
    largura = max((max((j + 1 for j, c in enumerate(r) if c.strip()), default=0)
                   for r in linhas), default=0)
    out = io.StringIO()
    csv.writer(out, delimiter="\t", lineterminator="\n").writerows((r + [""] * largura)[:largura] for r in linhas)
    return out.getvalue(), ""


_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
# o que pode aparecer em cada nível sem mudar o que o documento diz; qualquer
# outra coisa (controlos de conteúdo, tabelas aninhadas, ...) é sem leitura
_DOCX_CORPO = {f"{_W}p", f"{_W}tbl", f"{_W}sectPr", f"{_W}bookmarkStart", f"{_W}bookmarkEnd"}
_DOCX_TABELA = {f"{_W}tblPr", f"{_W}tblGrid", f"{_W}tr"}
_DOCX_LINHA = {f"{_W}trPr", f"{_W}tblPrEx", f"{_W}tc"}
_DOCX_CELULA = {f"{_W}tcPr", f"{_W}p"}
# o texto que o Word não mostra, ou que ainda não é do documento: lido à
# letra provaria um título ou uma célula que ninguém vê
_DOCX_OCULTO = (f"{_W}vanish", f"{_W}specVanish")
_DOCX_REVISAO = (f"{_W}ins", f"{_W}del", f"{_W}moveFrom", f"{_W}moveTo")


def _docx_texto(bruto: bytes) -> tuple[str, str]:
    """`(json, motivo)`: os parágrafos `[estilo, texto]` e as tabelas
    `[[célula]]` do corpo, como JSON canónico. Só stdlib (zip + XML), sem
    python-docx. Estrutura fora das listas acima, células fundidas, caixas de
    texto, DTD ou zip/XML inválidos dão motivo: limitação, nunca refutação."""
    import io
    import zipfile
    import xml.etree.ElementTree as ET
    try:
        partes = {}
        with zipfile.ZipFile(io.BytesIO(bruto)) as z:
            for nome in ("word/document.xml", "word/styles.xml"):
                if nome not in z.namelist():
                    continue
                with z.open(nome) as f:
                    partes[nome] = f.read(_MAX_CONTENT_BYTES + 1)
                if len(partes[nome]) > _MAX_CONTENT_BYTES:
                    return "", f"{nome} acima do limite de leitura"
        if "word/document.xml" not in partes:
            return "", "docx sem word/document.xml"
        # sem DTD não há entidades (billion laughs, XXE); fora de UTF-8 a
        # procura pelos bytes de «<!DOCTYPE» não veria nada, por isso também sai
        if any(b"<!DOCTYPE" in x or not x.lstrip(b"\xef\xbb\xbf").startswith(b"<")
               for x in partes.values()):
            return "", "docx com DTD ou fora de UTF-8: não lido"
        estilos = {}
        if "word/styles.xml" in partes:
            raiz = ET.fromstring(partes["word/styles.xml"])
            if any(raiz.find(f".//{t}") is not None for t in _DOCX_OCULTO):
                return "", "docx com estilo de texto oculto: não lido"
            for s in raiz.iter(f"{_W}style"):
                n = s.find(f"{_W}name")
                estilos[s.get(f"{_W}styleId")] = "" if n is None else n.get(f"{_W}val", "")
        corpo = ET.fromstring(partes["word/document.xml"]).find(f"{_W}body")
    except Exception as e:  # zip/XML inválidos levantam tipos variados; fica registado
        return "", f"docx ilegível ({type(e).__name__})"
    if corpo is None:
        return "", "docx sem corpo"

    def fora(no, permitidos):
        return next((c.tag.rsplit("}", 1)[-1] for c in no if c.tag not in permitidos), "")

    def texto(p):
        if p.find(f".//{_W}txbxContent") is not None:
            raise ValueError("caixa de texto")
        if any(p.find(f".//{t}") is not None for t in _DOCX_OCULTO + _DOCX_REVISAO):
            raise ValueError("texto oculto ou alterações por aceitar")
        out = []
        for r in p.iter(f"{_W}r"):
            for e in r:
                if e.tag == f"{_W}t":
                    out.append(e.text or "")
                elif e.tag == f"{_W}tab":
                    out.append("\t")
                elif e.tag in (f"{_W}br", f"{_W}cr"):
                    out.append("\n")
        return "".join(out)

    paragrafos, tabelas = [], []
    try:
        if fora(corpo, _DOCX_CORPO):
            raise ValueError(f"{fora(corpo, _DOCX_CORPO)} no corpo")
        for e in corpo:
            if e.tag == f"{_W}p":
                ps = e.find(f"{_W}pPr/{_W}pStyle")
                sid = "" if ps is None else ps.get(f"{_W}val", "")
                paragrafos.append([estilos.get(sid, sid), texto(e)])
            elif e.tag == f"{_W}tbl":
                if fora(e, _DOCX_TABELA):
                    raise ValueError(f"{fora(e, _DOCX_TABELA)} numa tabela")
                linhas = []
                for tr in e.findall(f"{_W}tr"):
                    if fora(tr, _DOCX_LINHA):
                        raise ValueError(f"{fora(tr, _DOCX_LINHA)} numa linha")
                    linha = []
                    for tc in tr.findall(f"{_W}tc"):
                        if fora(tc, _DOCX_CELULA):
                            raise ValueError(f"{fora(tc, _DOCX_CELULA)} numa célula")
                        if tc.find(f"{_W}tcPr/{_W}gridSpan") is not None \
                                or tc.find(f"{_W}tcPr/{_W}vMerge") is not None:
                            raise ValueError("células fundidas")
                        linha.append("\n".join(texto(p) for p in tc.findall(f"{_W}p")))
                    linhas.append(linha)
                tabelas.append(linhas)
    except ValueError as e:
        return "", f"docx sem leitura canónica: {e}"
    return json.dumps({"paragraphs": paragrafos, "tables": tabelas}, ensure_ascii=False), ""


def _content_source(path: Path, raiz: Path) -> tuple[str, str, str]:
    """Lê um entregável textual dentro do workspace.

    Devolve `(texto, sha256, motivo)`. Com `motivo` não vazio, NÃO há fonte
    legível e nenhuma regra pode ser decidida sobre ela — que é diferente de a
    regra ter sido decidida contra o ficheiro."""
    try:
        if not path.resolve().is_relative_to(raiz):
            return "", "", "fora do workspace"
        if not path.is_file():
            return "", "", "ausente"
        tamanho = path.stat().st_size
        if tamanho > _MAX_CONTENT_BYTES:
            return "", "", f"{tamanho} bytes acima do limite de leitura"
        bruto = path.read_bytes()
    except OSError as e:
        return "", "", f"ilegível ({type(e).__name__})"
    if path.suffix.lower() in (".xlsx", ".docx"):
        texto, motivo = (_xlsx_texto if path.suffix.lower() == ".xlsx" else _docx_texto)(bruto)
        return (texto, hashlib.sha256(bruto).hexdigest()[:16], "") if not motivo else ("", "", motivo)
    try:
        texto = bruto.decode("utf-8")
    except UnicodeDecodeError:
        return "", "", "não é texto UTF-8"
    return texto, hashlib.sha256(bruto).hexdigest()[:16], ""


def _localizar_alvo(alvo: str, working_directory: Path, raiz: Path) -> Path:
    """Mesma recursão do check `entregavel:<alvo>` (cenário F, ver `_quality_gates`
    acima): um alvo nomeado só pela base («b.txt») pode ter sido escrito numa
    subpasta criada pelo mesmo pedido («out/b.txt»). Sem isto, `_content_source`
    dava o ficheiro por ausente mesmo com o entregável provado e com conteúdo
    correcto no disco (opevo 2026-10-06, caso multi_step). Se o pedido já
    declarou a pasta no nome, não recorre: o caminho exacto é o requisito."""
    p = working_directory / alvo
    if p.is_file() or "/" in alvo or "\\" in alvo:
        return p
    for cand in sorted(working_directory.rglob(alvo)):
        try:
            if cand.resolve().is_relative_to(raiz) and cand.is_file():
                return cand
        except OSError:
            continue
    return p


def content_checks(task, working_directory: Path) -> tuple[list[dict], list[str]]:
    """Checks de conteúdo para os requisitos decidíveis declarados no pedido.

    Cada check é uma afirmação completa e auditável: QUE ficheiro foi lido
    (`conteudo:<alvo>`), QUE regra foi aplicada (depois do `#`), QUE bytes
    foram examinados (`ref`, o sha256 da leitura) e o que a régua mediu
    (`detail`). A obrigação vem do pedido do utilizador; a evidência vem do
    disco. Nada do que o agente afirma entra nesta conta.

    Quando a fonte não é legível não se emite check nenhum — só uma limitação.
    Um check é um veredicto, e `validate()` transforma qualquer `ok=False` em
    FAIL: dizer "não consegui ler" na forma de "o conteúdo está errado" seria
    inventar uma refutação. A ausência do ficheiro já é refutada pelo check
    `entregavel:<alvo>`, que é o pré-requisito deste."""
    from .executive import (content_obligations, content_rule_result, conversion_source,
                            dictated_whole, line_count_source, sort_source, summary_source,
                            table_source)
    checks: list[dict] = []
    limitacoes: list[str] = []
    raiz = working_directory.resolve()
    lidos: dict[str, tuple[str, str, str]] = {}
    ctx = getattr(task, "context", None)
    inicial = ctx.get("_conversion_sources") if isinstance(ctx, dict) else None
    inicial = inicial if isinstance(inicial, dict) else {}
    for ob in content_obligations(getattr(task, "request", "") or ""):
        alvo, regra = ob["target"], ob["rule"]
        if alvo not in lidos:
            lidos[alvo] = _content_source(_localizar_alvo(alvo, working_directory, raiz), raiz)
        texto, sha, motivo = lidos[alvo]
        if motivo:
            limite = f"conteúdo de {alvo} não verificado: {motivo}"
            if limite not in limitacoes:
                limitacoes.append(limite)
            continue
        fonte = None
        src = (conversion_source(ob["text"]) or sort_source(ob["text"])
               or line_count_source(ob["text"]) or table_source(ob["text"])
               or summary_source(ob["text"]))
        if src:
            # B3: a conversão/ordenação prova-se contra a fonte TAL COMO ESTAVA
            # antes do primeiro passo (mesma âncora de `data_checks`). Sem
            # snapshot, ou com a fonte alterada, não há termo de comparação
            # independente: reescrever a fonte para bater com o alvo dava COMPLETED.
            fonte, fsha, fmotivo = _content_source(working_directory / src, raiz)
            if fmotivo or src not in inicial or inicial[src] != fsha:
                porque = fmotivo or ("fonte sem snapshot inicial" if src not in inicial else
                                     f"fonte alterada durante a task (sha inicial "
                                     f"{inicial[src] or 'ausente'}, actual {fsha})")
                limitacoes.append(f"fonte {src} -> {alvo} não verificada: {porque}")
                continue
        ok, detalhe = content_rule_result(regra, texto, alvo, fonte)
        if ok is None:
            # a régua correu e não decidiu. Mesmo tratamento da fonte ilegível,
            # e pela mesma razão: `ok` só aceita veredictos, e o falso que lá
            # puséssemos era uma refutação que ninguém mediu.
            limitacoes.append(f"conteúdo de {alvo} [{regra}] sem veredicto: {detalhe}")
            continue
        check = {"check": f"conteudo:{alvo}#{regra}", "level": "content",
                 "ok": ok, "ref": sha, "detail": f"{alvo} [{regra}]: {detalhe}"}
        if ok and dictated_whole(regra, texto, getattr(task, "request", "") or ""):
            check["dictated"] = True
        checks.append(check)
    return checks, limitacoes


def data_sources_snapshot(task, working_directory: Path) -> dict[str, str]:
    """sha de cada fonte das obrigações DATA, lida ANTES da execução ("" se a
    fonte não é legível). É a âncora de independência: sem ela o valor esperado
    era calculado sobre a fonte no estado em que o agente a deixou, e reescrever
    itens.csv para bater com a resposta dava COMPLETED."""
    from .executive import data_obligations, data_value_requested
    ctx = getattr(task, "context", None)
    forced = (ctx.get("forced_cap") or "") if isinstance(ctx, dict) else ""
    pedido = getattr(task, "request", "") or ""
    if not data_value_requested(pedido, forced=forced):
        return {}
    raiz = working_directory.resolve()
    out = {}
    from .disk_qa import OPERACOES as _DISCO
    from .disk_qa import anchor, disk_state
    from .file_qa import OPERACOES as _QA
    from .ports_qa import OPERACOES as _PORTOS
    from .ports_qa import anchor as ports_anchor
    from .ports_qa import ports_state
    from .kernel_qa import OPERACOES as _KERNEL
    from .sqli_qa import OPERACOES as _SQLI
    from .filter_qa import OPERACOES as _FILTRO
    for ob in data_obligations(pedido):
        if ob["op"] == "contagem":
            entradas, motivo = _directory_entries(ob["source"], raiz)
            out[_chave_de_contagem(ob)] = "" if motivo else _count_anchor(entradas, ob["column"])
        elif ob["op"] in _DISCO:
            out[_chave_de_qa(ob)] = anchor(disk_state(ob["source"]))
        elif ob["op"] in _PORTOS:
            out[_chave_de_qa(ob)] = ports_anchor(ports_state())
        elif ob["op"] in _KERNEL:
            out[_chave_de_qa(ob)] = _kernel_anchor(ob, working_directory, raiz)
        elif ob["op"] in _SQLI:
            out[_chave_de_qa(ob)] = _content_source(working_directory / ob["source"], raiz)[1]
        elif ob["op"] in _FILTRO:
            out[_chave_de_qa(ob)] = _content_source(working_directory / ob["source"], raiz)[1]
        elif ob["op"] in _QA:
            out[_chave_de_qa(ob)] = _qa_source(ob, working_directory, raiz)[1]
        else:
            out[ob["source"]] = _content_source(working_directory / ob["source"], raiz)[1]
    return out


# Pontos 2/3: a fonte de uma pergunta sobre ficheiro(s) nomeado(s) (`file_qa`).
# Âncora obrigatória, como a da contagem: sem leitura anterior ao primeiro
# passo, ou com a fonte mudada desde então, não há veredicto.
_MAX_FICHEIROS_DA_ARVORE = 2000
_MAX_BYTES_DA_ARVORE = 32 * 1024 * 1024


def _chave_de_qa(ob: dict) -> str:
    return f"{ob['source']}#{ob['op']}:{ob['column']}"


def _qa_source(ob: dict, working_directory: Path, raiz: Path) -> tuple:
    """`(fonte, sha, motivo)`: o texto; o par de textos (igual/diferencas); ou
    `[(caminho relativo, texto|None)]` (lista, ficheiro ou árvore)."""
    if ob["op"] in ("igual", "diferencas"):
        ta, sa, ma = _content_source(working_directory / ob["source"], raiz)
        tb, sb, mb = _content_source(working_directory / ob["column"], raiz)
        if ma or mb:
            return None, "", f"{ob['source'] if ma else ob['column']}: {ma or mb}"
        return (ta, tb), f"{sa}+{sb}", ""
    if ob["op"] == "lista":
        return _text_tree(ob["source"], raiz, ob["column"])
    if ob["op"] == "existe":
        p = working_directory / ob["source"]
        try:
            if not p.parent.resolve().is_relative_to(raiz):
                return None, "", "fora do workspace"
            estado = ("ausente" if not os.path.lexists(p) else "outro" if p.is_symlink()
                      else "ficheiro" if p.is_file() else "outro")
            # ausente aqui mas presente numa subpasta («existe em docs/a.txt»)
            if estado == "ausente" and _existe_abaixo(p.parent, p.name):
                estado = "outro"
        except OSError as e:
            return None, "", f"ilegível ({type(e).__name__})"
        return estado, estado, ""
    return _content_source(working_directory / ob["source"], raiz)


def _existe_abaixo(pasta: Path, nome: str) -> bool:
    vistos = 0
    for _, subpastas, nomes in os.walk(pasta):
        vistos += 1 + len(nomes)
        if nome in nomes or nome in subpastas or vistos > _MAX_ENTRADAS:
            return True     # acima do limite: não se sabe, logo indecidível
    return False


def _text_tree(src: str, raiz: Path, termo: str = "") -> tuple:
    """`([(rel, texto|None)], sha, motivo)` de um ficheiro ou de uma árvore do
    workspace, sem seguir symlinks (nem no caminho nem nas entradas). texto
    None: binário (NUL ou não UTF-8) que contém o termo; um binário sem o
    termo não entra. Limites: ficheiros, pastas percorridas e bytes totais."""
    from .config import AgentConfig
    rel = Path(src)
    if rel.is_absolute() or ".." in rel.parts:
        return None, "", "fora do workspace"
    p = raiz / rel
    try:
        if os.path.realpath(p) != os.path.normpath(p):
            return None, "", "caminho com ligação simbólica"
        if p.is_relative_to(AgentConfig().state_root.resolve()):
            return None, "", "infraestrutura interna do LUNA"
        if p.is_file():
            caminhos = [p]
        elif p.is_dir():
            caminhos, pastas = [], 0
            for pasta, subpastas, nomes in os.walk(p):
                subpastas.sort()
                pastas += 1
                for n in sorted(nomes):
                    f = Path(pasta) / n
                    if not f.is_symlink() and f.is_file():
                        caminhos.append(f)
                if len(caminhos) > _MAX_FICHEIROS_DA_ARVORE or pastas > _MAX_FICHEIROS_DA_ARVORE:
                    return None, "", f"mais de {_MAX_FICHEIROS_DA_ARVORE} ficheiros ou pastas"
        else:
            return None, "", "ausente"
        out, h, total = [], hashlib.sha256(), 0
        alvo = unicodedata.normalize("NFC", termo).encode()
        for f in caminhos:
            tamanho = f.stat().st_size
            total += tamanho
            if tamanho > _MAX_CONTENT_BYTES or total > _MAX_BYTES_DA_ARVORE:
                return None, "", f"{f.relative_to(raiz)}: árvore acima do limite de leitura"
            bruto = f.read_bytes()
            r = f.relative_to(raiz).as_posix()
            h.update(r.encode() + b"\0" + hashlib.sha256(bruto).digest())
            try:
                texto = None if b"\0" in bruto else bruto.decode("utf-8")
            except UnicodeDecodeError:
                texto = None
            if texto is None and alvo and alvo.lower() not in unicodedata.normalize(
                    "NFC", bruto.decode("utf-8", "replace")).encode().lower():
                continue
            out.append((r, texto))
    except OSError as e:
        return None, "", f"ilegível ({type(e).__name__})"
    return out, h.hexdigest()[:16], ""


def _disk_checks(task, obrigacoes: list) -> tuple[list, list]:
    """O espaço em disco de um caminho nomeado (`disk_qa`): o estado lido antes
    do 1.º passo e o do fecho; sem a âncora, ilegível, ou com o uso mudado
    mais de 2 pontos entretanto, limitação."""
    from .disk_qa import anchor, disk_result, disk_state, from_anchor, percent_used
    ctx = getattr(task, "context", None)
    inicial = ctx.get("_data_sources") if isinstance(ctx, dict) else None
    inicial = inicial if isinstance(inicial, dict) else {}
    resposta = getattr(task, "result", "") or ""
    checks, limitacoes = [], []
    for ob in obrigacoes:
        src, regra, chave = ob["source"], f"{ob['op']}:{ob['column']}", _chave_de_qa(ob)
        antes, agora = from_anchor(inicial.get(chave, "")), disk_state(src)
        motivo = ("sem leitura anterior à execução" if chave not in inicial
                  else "ilegível antes da execução" if not antes else "ilegível no fecho" if not agora
                  else f"uso mudou durante a task ({percent_used(antes)}% → {percent_used(agora)}%)"
                  if abs(percent_used(antes) - percent_used(agora)) > 2 else "")
        if motivo:
            limitacoes.append(f"dados de {src} [{regra}] não verificados: {motivo}")
            continue
        ok, det = disk_result(ob, [antes, agora], resposta)
        if ok is None:
            limitacoes.append(f"dados de {src} [{regra}] sem veredicto: {det}")
            continue
        checks.append({"check": f"dados:{src}#{regra}", "level": "content", "ok": ok,
                       "ref": anchor(agora), "detail": f"{src} [{regra}]: {det}"})
    return checks, limitacoes


def _ports_checks(task, obrigacoes: list) -> tuple[list, list]:
    """Os portos em escuta da máquina (`ports_qa`): a leitura antes do 1.º
    passo e a do fecho; sem a âncora ou ilegível, limitação."""
    from .ports_qa import anchor, from_anchor, ports_result, ports_state
    ctx = getattr(task, "context", None)
    inicial = ctx.get("_data_sources") if isinstance(ctx, dict) else None
    inicial = inicial if isinstance(inicial, dict) else {}
    resposta = getattr(task, "result", "") or ""
    checks, limitacoes = [], []
    for ob in obrigacoes:
        src, regra, chave = ob["source"], f"{ob['op']}:{ob['column']}", _chave_de_qa(ob)
        antes, agora = from_anchor(inicial.get(chave, "")), ports_state()
        motivo = ("sem leitura anterior à execução" if chave not in inicial
                  else "ilegível antes da execução" if not antes else "ilegível no fecho" if not agora else "")
        if motivo:
            limitacoes.append(f"dados de {src} [{regra}] não verificados: {motivo}")
            continue
        ok, det = ports_result(ob, [antes, agora], resposta)
        if ok is None:
            limitacoes.append(f"dados de {src} [{regra}] sem veredicto: {det}")
            continue
        checks.append({"check": f"dados:{src}#{regra}", "level": "content", "ok": ok,
                       "ref": anchor(agora), "detail": f"{src} [{regra}]: {det}"})
    return checks, limitacoes


def _sqli_checks(task, working_directory: Path, obrigacoes: list) -> tuple[list, list]:
    """A linha de SQL injection de um ficheiro .py nomeado (`sqli_qa`): análise
    estática dos bytes do ficheiro, que têm de ser os lidos antes do 1.º passo
    (a resposta foi escrita sobre esses); sem âncora, ou com o ficheiro mudado
    entretanto, limitação."""
    from .knowledge import redact_secrets
    from .sqli_qa import sqli_result
    ctx = getattr(task, "context", None)
    inicial = ctx.get("_data_sources") if isinstance(ctx, dict) else None
    inicial = inicial if isinstance(inicial, dict) else {}
    raiz = working_directory.resolve()
    resposta = getattr(task, "result", "") or ""
    checks, limitacoes = [], []
    for ob in obrigacoes:
        src, regra, chave = ob["source"], f"{ob['op']}:{ob['column']}", _chave_de_qa(ob)
        fonte, sha, motivo = _content_source(working_directory / src, raiz)
        if not motivo:
            ancora = inicial.get(chave)
            motivo = ("sem leitura anterior à execução" if chave not in inicial
                      else "ausente ou ilegível antes da execução" if not ancora
                      else f"ficheiro alterado durante a task (âncora {ancora}, actual {sha})"
                      if ancora != sha else "")
        if motivo:
            limitacoes.append(f"dados de {src} [{regra}] não verificados: {motivo}")
            continue
        ok, det = sqli_result(ob, fonte, resposta)
        det = redact_secrets(det)          # o detalhe cita linhas do ficheiro (ex.: ATTACH … KEY)
        if ok is None:
            limitacoes.append(f"dados de {src} [{regra}] sem veredicto: {det}")
            continue
        checks.append({"check": f"dados:{src}#{regra}", "level": "content", "ok": ok,
                       "ref": sha, "detail": f"{src} [{regra}]: {det}"})
    return checks, limitacoes


def _kernel_anchor(ob: dict, working_directory: Path, raiz: Path) -> str:
    """A versão do kernel e o sha de cada destino ("" se ausente ou ilegível),
    antes do 1.º passo: sem ela, um destino antigo com o valor certo provava
    sem a task ter escrito nada."""
    from .kernel_qa import kernel_release
    return json.dumps({"release": kernel_release(), "destinos": {
        d: _content_source(working_directory / d, raiz)[1] for d in ob.get("destinos") or ()}})


def _kernel_checks(task, working_directory: Path, obrigacoes: list) -> tuple[list, list]:
    """A versão do kernel (`kernel_qa`): o valor lido pelo validador antes do
    1.º passo e no fecho, a observação no trace, e cada destino pedido (com o
    sha anterior). Sem âncora ou com o valor ilegível, limitação."""
    from .kernel_qa import kernel_release, kernel_result, observed, written
    ctx = getattr(task, "context", None)
    inicial = ctx.get("_data_sources") if isinstance(ctx, dict) else None
    inicial = inicial if isinstance(inicial, dict) else {}
    raiz = working_directory.resolve()
    checks, limitacoes = [], []
    for ob in obrigacoes:
        src, regra, chave = ob["source"], f"{ob['op']}:{ob['column']}", _chave_de_qa(ob)
        try:
            antes = json.loads(inicial.get(chave) or "null") or {}
        except ValueError:
            antes = {}
        agora = kernel_release()
        motivo = ("sem leitura anterior à execução" if chave not in inicial
                  else "ilegível antes da execução" if not antes.get("release")
                  else "ilegível no fecho" if not agora
                  else "valor mudou durante a task" if antes["release"] != agora else "")
        if motivo:
            limitacoes.append(f"dados de {src} [{regra}] não verificados: {motivo}")
            continue
        passos = getattr(task, "steps", []) or []
        escritos = written(passos, list(ob.get("destinos") or ()), raiz)
        destinos = {}
        for d in ob.get("destinos") or ():
            texto, sha, m = _content_source(working_directory / d, raiz)
            anterior = (antes.get("destinos") or {}).get(d)
            # um symlink (no destino ou numa pasta do caminho) para um ficheiro
            # antigo não é escrita
            m = m or ("ligação simbólica no caminho"
                      if (working_directory / d).resolve() != raiz / os.path.normpath(d) else "")
            destinos[d] = (texto, m or ("sem leitura anterior à execução" if anterior is None else ""),
                           sha != anterior or d in escritos)
        obs = observed(passos, agora, list(ob.get("destinos") or ()))
        ok, det = kernel_result(ob, agora, getattr(task, "result", "") or "", destinos, obs)
        if ok is None:
            limitacoes.append(f"dados de {src} [{regra}] sem veredicto: {det}")
            continue
        checks.append({"check": f"dados:{src}#{regra}", "level": "content", "ok": ok,
                       "ref": agora, "detail": f"{src} [{regra}]: {det}"})
    return checks, limitacoes


def _qa_checks(task, working_directory: Path, obrigacoes: list) -> tuple[list, list]:
    """Pontos 2/3: um check `dados:<fonte>#<op>:<coluna>` por pergunta sobre
    ficheiro nomeado com veredicto; sem veredicto, limitação."""
    from .file_qa import file_qa_result
    ctx = getattr(task, "context", None)
    inicial = ctx.get("_data_sources") if isinstance(ctx, dict) else None
    inicial = inicial if isinstance(inicial, dict) else {}
    raiz = working_directory.resolve()
    resposta = getattr(task, "result", "") or ""
    checks, limitacoes = [], []
    for ob in obrigacoes:
        src, regra = ob["source"], f"{ob['op']}:{ob['column']}"
        fonte, sha, motivo = _qa_source(ob, working_directory, raiz)
        chave = _chave_de_qa(ob)
        if not motivo:
            ancora = inicial.get(chave)
            if not ancora:
                motivo = ("sem leitura anterior à execução" if chave not in inicial
                          else "fonte ausente ou ilegível antes da execução")
            elif ancora != sha:
                motivo = f"fonte alterada durante a task (âncora {ancora}, actual {sha})"
        if motivo:
            limitacoes.append(f"dados de {src} [{regra}] não verificados: {motivo}")
            continue
        ok, det = file_qa_result(ob, fonte, resposta)
        if ok is None:
            limitacoes.append(f"dados de {src} [{regra}] sem veredicto: {det}")
            continue
        checks.append({"check": f"dados:{src}#{regra}", "level": "content", "ok": ok,
                       "ref": sha, "detail": f"{src} [{regra}]: {det}"})
    return checks, limitacoes


# P6: a fonte de uma contagem é a listagem de UM directório do workspace, lida
# por lstat (nada de seguir symlinks, nem no caminho nem nas entradas).
_MAX_ENTRADAS = 10000


def _chave_de_contagem(ob: dict) -> str:
    return f"{ob['source']}#contagem:{ob['column']}"


def _directory_entries(src: str, raiz: Path) -> tuple[list, str]:
    """`([(nome, tipo)], motivo)`; com `motivo` não há fonte legível."""
    from .config import AgentConfig
    rel = Path(src)
    if rel.is_absolute() or ".." in rel.parts:
        return [], "fora do workspace"
    p = raiz / rel
    try:
        if os.path.realpath(p) != os.path.normpath(p):
            return [], "caminho com ligação simbólica"
        if p.is_relative_to(AgentConfig().state_root.resolve()):
            return [], "infraestrutura interna do LUNA"
        if not p.is_dir():
            return [], "ausente ou não é um directório"
        entradas = []
        with os.scandir(p) as it:
            for e in it:
                if len(entradas) >= _MAX_ENTRADAS:
                    return [], f"mais de {_MAX_ENTRADAS} entradas"
                tipo = ("l" if e.is_symlink() else "f" if e.is_file(follow_symlinks=False)
                        else "d" if e.is_dir(follow_symlinks=False) else "o")
                entradas.append((e.name, tipo))
    except OSError as e:
        return [], f"ilegível ({type(e).__name__})"
    return sorted(entradas), ""


def _count_anchor(entradas: list, padrao: str) -> str:
    """sha das entradas que alguma leitura do padrão pode contar (qualquer
    tipo, ocultos e outra caixa incluídos). Um ficheiro irrelevante criado
    durante a task não a altera; um relevante altera."""
    ext = (padrao[1:] if padrao.startswith("*") else padrao).lower()
    relevantes = [[n, t] for n, t in entradas if n.lower().endswith(ext)]
    return hashlib.sha256(json.dumps(relevantes).encode()).hexdigest()[:16]


def _anchored_count_source(ob: dict, raiz: Path, inicial: dict,
                           destinos: list[str]) -> tuple[list, str, str]:
    """P6: `(entradas, âncora, motivo)` da contagem, só se a listagem relevante
    for a da âncora. Um destino declarado no próprio directório que não existia
    na âncora é saída do agente e sai da contagem; um que já existia conta."""
    entradas, motivo = _directory_entries(ob["source"], raiz)
    if motivo:
        return [], "", motivo
    chave = _chave_de_contagem(ob)
    ancora = inicial.get(chave)
    if not ancora:
        return [], "", ("sem listagem anterior à execução" if chave not in inicial
                        else "directório ausente ou ilegível antes da execução")
    pasta = os.path.normpath(ob["source"])
    meus = {Path(d).name for d in destinos
            if os.path.normpath(os.path.dirname(d) or ".") == pasta}
    sem_destinos = [e for e in entradas if e[0] not in meus]
    for candidata in (sem_destinos, entradas):
        if _count_anchor(candidata, ob["column"]) == ancora:
            return candidata, ancora, ""
    return [], "", (f"fonte alterada durante a task (âncora {ancora}, actual "
                    f"{_count_anchor(sem_destinos, ob['column'])})")


def conversion_sources_snapshot(task, working_directory: Path) -> dict[str, str]:
    """B3: sha de cada fonte de conversão declarada, lida ANTES da execução
    ("" se não é legível). Âncora de independência de `content_checks`."""
    from .executive import (content_obligations, conversion_source, line_count_source,
                            sort_source, summary_source, table_source)
    raiz = working_directory.resolve()
    out = {}
    for ob in content_obligations(getattr(task, "request", "") or ""):
        src = (conversion_source(ob["text"]) or sort_source(ob["text"])
               or line_count_source(ob["text"]) or table_source(ob["text"])
               or summary_source(ob["text"]))
        if src:
            out[src] = _content_source(working_directory / src, raiz)[1]
    return out


def protected_files_snapshot(task, working_directory: Path) -> dict[str, str]:
    """sha de cada ficheiro que o pedido proíbe alterar, ANTES da execução:
    "-" se não existia, "" se não é legível (estado desconhecido)."""
    from .executive import protected_files
    raiz = working_directory.resolve()
    out = {}
    for nome in protected_files(getattr(task, "request", "") or ""):
        _, sha, motivo = _content_source(working_directory / nome, raiz)
        out[nome] = "-" if motivo == "ausente" else sha
    return out


def protected_checks(task, working_directory: Path) -> tuple[list[dict], list[str]]:
    """Proibição declarada («não alteres X») contra o snapshot: alterado é
    refutação (FAIL). Sem snapshot, ou ilegível, não há veredicto: limitação."""
    from .executive import declared_deliverables, protected_files
    ctx = getattr(task, "context", None)
    inicial = ctx.get("_protected_files") if isinstance(ctx, dict) else None
    raiz = working_directory.resolve()
    pedido = getattr(task, "request", "") or ""
    checks: list[dict] = []
    limitacoes: list[str] = []
    for nome in protected_files(pedido):
        _, sha, motivo = _content_source(working_directory / nome, raiz)
        agora = "-" if motivo == "ausente" else sha
        antes = inicial.get(nome, "") if isinstance(inicial, dict) else ""
        if antes == "-" and nome in declared_deliverables(pedido):
            continue        # «Escreve x.txt. Não o apagues.»: criá-lo é o pedido
        if not antes or not agora:
            limitacoes.append(f"proibição de alterar {nome} não verificada: "
                              f"{motivo or 'sem snapshot inicial'}")
            continue
        checks.append({"check": f"protegido:{nome}", "level": "content",
                       "ok": antes == agora,
                       "detail": f"{nome} inalterado" if antes == agora else
                                 f"{nome} alterado apesar da proibição do pedido "
                                 f"(sha inicial {antes}, actual {agora})"})
    return checks, limitacoes


def named_inputs_snapshot(task, working_directory: Path) -> list[str]:
    """B1: ficheiros nomeados no pedido que JÁ existem no workspace antes do
    primeiro passo. São os candidatos a fonte de um entregável derivado."""
    from .executive import named_files
    raiz = working_directory.resolve()
    out = []
    for nome in named_files(getattr(task, "request", "") or ""):
        p = working_directory / nome
        try:
            if p.resolve().is_relative_to(raiz) and p.is_file():
                out.append(nome)
        except OSError:
            continue
    return out


def workspace_resources_snapshot(task, working_directory: Path) -> list[str]:
    """Recursos declarados que JÁ existem no workspace antes do primeiro passo
    (mesmo teste por disco de `resource_checks`, sem importar nada)."""
    from .executive import declared_resources
    raiz = working_directory.resolve()
    out = []
    for nome in dict.fromkeys(declared_resources(getattr(task, "request", "") or "")):
        r = nome.split(".", 1)[0]
        if (raiz / f"{r}.py").exists() or (raiz / r).is_dir() or (raiz / nome).exists():
            out.append(nome)
    return out


# ---------------------------------------------------------------------------
# §42 — fonte -> artefacto pelo disco, não pela forma do pedido
# ---------------------------------------------------------------------------
# B1 reconhece fonte e alvo por listas fechadas (extensões, verbos de criação):
# «Resume notas.txt em resumo.md» ou «md5 de imagem.iso» ficavam de fora e
# `passos sem falha` bastava para COMPLETED. Aqui o papel vem do disco. FONTE:
# ficheiro que o pedido refere literalmente e que existia antes do 1.º passo,
# com qualquer extensão ou nenhuma. ALVO: ficheiro do workspace criado ou
# alterado durante a task. Alvo com fonte e sem prova de conteúdo não completa
# (`verification._derivado_sem_prova`).
_MAX_WALK = 50_000
_MAX_SOURCE_HASH = 64 * 1024 * 1024
_DIRS_IGNORADOS = frozenset({"__pycache__", "node_modules"})
_REFERENCIA = re.compile(
    r"[«\"“'`]([^«»\"“”'`\n]{1,255})[»\"”'`]|([^\s«»\"“”'`()\[\]{}<>,;!?]+)")
# cópia/movimento: a única operação cuja prova é «mesmos bytes que a fonte»
_VERBO_DE_COPIA = re.compile(
    r"\b(?:cop(?:ia\w*|ie\w*|y|ies|ied|ying)|duplica\w*|mov(?:e|es|ed|er|a|as)|mv|cp|"
    r"renomei\w*|renomea\w*|renam\w*)\b", re.I)
# forma de caminho para uma referência que NÃO existe no disco (fonte
# inexistente): tem `/` ou termina em `.<sufixo>` começado por letra. Padrão,
# não lista: `imagem.iso`, `a.xyz`, `dir/dados`; não `3.14` nem `v1.2`.
_FORMA_DE_CAMINHO = re.compile(r"/|[\w-]\.[A-Za-z][A-Za-z0-9]{0,9}$")


def referenced_paths(texto: str) -> list[str]:
    """Cada token do pedido que PODE ser um caminho (entre aspas, ou sem
    espaços). Não decide nada: só o disco diz qual deles é um ficheiro."""
    out = []
    for m in _REFERENCIA.finditer(texto or ""):
        tok = (m.group(1) or m.group(2) or "").strip().rstrip(".:")
        if tok and tok not in out:
            out.append(tok)
    return out


def _caminho(tok: str, wd: Path) -> Path:
    # `os.path` devolve «~$lock.docx» intacto; `Path.expanduser` levanta
    p = Path(os.path.expanduser(tok))
    return p if p.is_absolute() else wd / p


def _rel(tok: str, wd: Path) -> str:
    """Nome normalizado para comparar referências com caminhos do workspace."""
    p = os.path.normpath(_caminho(tok, wd))
    try:
        return os.path.relpath(p, wd) if Path(p).is_relative_to(wd) else p
    except ValueError:
        return p


def _estado(p: Path):
    """(ctime, tamanho) sem seguir symlinks. O ctime muda a cada escrita e a
    task não o consegue repor (ao contrário do mtime: `cp -p`, `touch -d`)."""
    try:
        st = p.lstat()
    except OSError:
        return None
    return [st.st_ctime_ns, st.st_size]


def _percorre(wd: Path, excluir: str = "") -> tuple[dict, bool]:
    """Estado de cada ficheiro do workspace. Fora: pastas ocultas, caches e
    `excluir` (o state_root do LUNA, que escreve logs durante a task)."""
    out: dict = {}
    wd = wd.resolve()
    for pasta, dirs, fichs in os.walk(wd):
        dirs[:] = sorted(d for d in dirs if not d.startswith(".") and d not in _DIRS_IGNORADOS
                         and os.path.join(pasta, d) != excluir)
        for f in sorted(fichs):
            p = os.path.join(pasta, f)
            e = _estado(Path(p))
            if e is not None:
                out[os.path.relpath(p, wd)] = e
                if len(out) >= _MAX_WALK:
                    return out, True
    return out, False


def _sha_ficheiro(p: Path) -> str:
    try:
        if p.is_symlink() or not p.is_file() or p.stat().st_size > _MAX_SOURCE_HASH:
            return ""
        h = hashlib.sha256()
        with p.open("rb") as f:
            for bloco in iter(lambda: f.read(1 << 20), b""):
                h.update(bloco)
        return h.hexdigest()
    except OSError:
        return ""


def workspace_snapshot(task, working_directory: Path, pasta: Path) -> dict:
    """§42: antes do 1.º passo. `sources` = referências que já são ficheiros
    (sha dos que estão no workspace, "" fora dele ou acima do limite);
    `named` = referências dentro de pastas que o percurso não vê (ocultas,
    `_DIRS_IGNORADOS`);
    `files` = sidecar com o estado de cada ficheiro do workspace (fica fora do
    contexto da task, que é regravado a cada passo)."""
    from .executive import protected_files
    wd = working_directory
    pedido = getattr(task, "request", "") or ""
    proibidos = {_rel(n, wd) for n in protected_files(pedido)}
    fontes, nomeados, ausentes = {}, {}, []
    for tok in referenced_paths(pedido):
        p, rel = _caminho(tok, wd), _rel(tok, wd)
        if not os.path.isabs(rel) and any(
                (c.startswith(".") and c not in (".", "..")) or c in _DIRS_IGNORADOS
                for c in Path(rel).parts):
            nomeados[tok] = _estado(p)
        try:
            ficheiro = p.is_file()
        except OSError:
            ficheiro = False
        if rel in proibidos:
            continue
        if ficheiro:
            fontes[tok] = "" if os.path.isabs(rel) else _sha_ficheiro(p)
        elif not os.path.lexists(p) and _FORMA_DE_CAMINHO.search(tok):
            ausentes.append(tok)
    excluir = str(pasta.parent.resolve())
    if not fontes and not ausentes:
        # sem fonte não há artefacto derivado: nada a percorrer nem a gravar
        return {"sources": {}, "missing": [], "named": {}, "exclude": excluir,
                "truncated": False}
    ficheiros, truncado = _percorre(wd, excluir)
    pasta.mkdir(parents=True, exist_ok=True)
    destino = pasta / f"{task.id}.json"
    corpo = json.dumps(ficheiros)
    destino.write_text(corpo)
    # a sidecar fica fora do checkpoint selado: o seu sha vai no contexto (selado),
    # senão reescrevê-la declarava qualquer artefacto como pré-existente
    return {"sources": fontes, "missing": ausentes, "named": nomeados,
            "files": str(destino), "files_sha": hashlib.sha256(corpo.encode()).hexdigest(),
            "exclude": excluir, "truncated": truncado}


def derived_artifacts(task, working_directory: Path) -> tuple[list[dict], str]:
    """§42: `[{"target", "sources", "own_tests", "tested", "created"}]` para cada
    ficheiro criado ou alterado durante a task quando o pedido refere uma fonte
    (`created`: não existia, não é symlink e nada do que existia desapareceu). Uma fonte
    alterada é alvo derivado dela própria (edição sem prova). O segundo valor é
    a razão por que NÃO se sabe o que foi produzido ('' quando se sabe): sem
    snapshot, ou workspace acima do limite, qualquer escrita pode ser um
    artefacto derivado e a ausência de prova não pode virar COMPLETED."""
    from .executive import protected_files
    wd = working_directory
    ctx = getattr(task, "context", None)
    ctx = ctx if isinstance(ctx, dict) else {}
    pedido = getattr(task, "request", "") or ""
    snap = ctx.get("_workspace_snapshot")
    if not isinstance(snap, dict):
        proibidos = {_rel(n, wd) for n in protected_files(pedido)}
        fontes = [t for t in referenced_paths(pedido)
                  if _rel(t, wd) not in proibidos and (
                      _caminho(t, wd).is_file() or _FORMA_DE_CAMINHO.search(t))]
        if fontes and any(s.ok for s in getattr(task, "steps", []) or []):
            return [], (f"sem snapshot inicial do workspace: artefactos derivados de "
                        f"{', '.join(fontes[:3])} não verificáveis")
        return [], ""
    # fonte inexistente no início e ainda inexistente: o que foi escrito
    # «a partir dela» não tem de onde vir (conteúdo inventado)
    fontes = list(snap.get("sources") or {}) + [
        t for t in snap.get("missing") or [] if not os.path.lexists(_caminho(t, wd))]
    if not fontes:
        return [], ""
    lista = ", ".join(fontes[:3])
    try:
        corpo = Path(snap["files"]).read_bytes()
        if hashlib.sha256(corpo).hexdigest() != snap["files_sha"]:
            raise ValueError("sidecar alterada")
        antes = json.loads(corpo)
    except (OSError, ValueError, KeyError, TypeError):
        return [], f"snapshot do workspace ilegível: artefactos derivados de {lista} não verificáveis"
    agora, truncado = _percorre(wd, snap.get("exclude") or "")
    if snap.get("truncated") or truncado:
        return [], (f"workspace acima de {_MAX_WALK} ficheiros: artefactos derivados de "
                    f"{lista} não verificáveis")
    alterados = [r for r, e in agora.items() if antes.get(r) != e]
    for tok, e in (snap.get("named") or {}).items():
        p = _caminho(tok, wd)
        if p.is_file() and _estado(p) != e:
            alterados.append(_rel(tok, wd))
    rel_fontes = {t: _rel(t, wd) for t in fontes}
    # o que a task muda na recolha do pytest não prova nada sobre o que produziu
    proprios = any(_RECOLHA_PYTEST.search(Path(r).name) for r in alterados)
    referidos = {_rel(t, wd) for t in referenced_paths(pedido)}
    comandos = " ".join(str((s.args or {}).get("command", "")) for s in
                        getattr(task, "steps", []) or [] if s.ok and s.tool == "run")
    testes = [(wd / r) for r in antes if r not in alterados and _TESTE_PY.search(Path(r).name)]
    # um rename é criar + apagar: com algo do que existia desaparecido, nada é «criado»
    desapareceu = any(r not in agora for r in antes)
    nomeados = {_rel(t, wd) for t in snap.get("named") or {}}
    out = []
    for alvo in dict.fromkeys(alterados):
        # script auxiliar: não pedido e executado pela task num passo ok; o que
        # ele escreve é que é artefacto (e precisa de prova), não o instrumento
        if alvo not in referidos and re.search(
                rf"(?:(?:^|[\s;&|(])(?:python3?|bash|sh|node|perl|ruby)\s+|(?:^|[\s;&|(])\./)"
                rf"(?:\./)?{re.escape(alvo)}(?![\w.-])", comandos):
            continue
        outras = [t for t, r in rel_fontes.items() if r != alvo]
        propria = [t for t, r in rel_fontes.items() if r == alvo]
        out.append({"target": alvo, "sources": outras or propria, "own_tests": proprios,
                    "tested": alvo.endswith(".py") and _importado_por(alvo, testes),
                    "created": not desapareceu and alvo not in antes and alvo not in nomeados
                    and not (wd / alvo).is_symlink()})
    return out, ""


_TESTE_PY = re.compile(r"^(test.*|.*_test)\.py$")
_RECOLHA_PYTEST = re.compile(
    r"^(test.*\.py|.*_test\.py|conftest\.py|pytest\.ini|pyproject\.toml|setup\.cfg|tox\.ini"
    r"|sitecustomize\.py|usercustomize\.py|.*\.pth)$")  # arranque do interpretador: monkeypatch antes do teste


def _importado_por(alvo: str, testes: list[Path]) -> bool:
    """Algum teste pré-existente importa o módulo do alvo."""
    modulo = re.escape(alvo[:-3].replace("/", "."))
    uso = re.compile(rf"^\s*(?:from\s+{modulo}\s+import|import\s+{modulo}\b)", re.M)
    for t in testes:
        try:
            if uso.search(t.read_text(errors="replace")):
                return True
        except OSError:
            continue
    return False


# Pontos 2/3: a prova ligada ao pedido, ficheiro a ficheiro. Checks cuja
# especificação vem do PEDIDO e nomeiam o ficheiro (entregável, conteúdo/cópia,
# valor de dados, remoção, recurso, protecção); pytest/py_compile/media provam
# o que o agente correu, não o que foi pedido.
_COBERTURA_DO_PEDIDO = ("entregavel:", "conteudo:", "dados:", "removido:", "recurso:", "protegido:")
_EXECUCAO_PEDIDA = re.compile(r"^\s*(?:por\s+favor\s*,?\s*)?(?:corre|correr|executa|executar|run|"
                              r"execute)\b", re.I)
_PEDE_RELATO = re.compile(r"\?|\b(?:diz|diga|dizer|explica\w*|indica\w*|mostra\w*|compara\w*|"
                          r"verifica\w*|confirma\w*|conta|quant[oa]s|qual|quais|tell|explain|show|"
                          r"compare|check|confirm|how\s+many|which|what)\b", re.I)
_SO_EXECUCAO = re.compile(
    r"\s*(?:por\s+favor\s*,?\s*)?(?:corre|correr|executa|executar|run|execute)\s+(?:(?:o|a|the)\s+)?"
    r"(?:(?:script|programa|program|ficheiro|file)\s+)?(?P<x>(?:\./)?[\w\-.]+(?:/[\w\-.]+)*)"
    r"\s*(?:,?\s*(?:por\s+favor|please))?\s*[.!]?\s*", re.I)
_FALHA_NA_RESPOSTA = re.compile(r"\b(?:falh\w*|fail\w*|erro\w*|error\w*|exce[pç]\w*|traceback)\b", re.I)


def unproven_named_inputs(task, checks: list[dict]) -> list[str] | None:
    """Ficheiros que o pedido nomeia, que já existiam antes do 1.º passo, e que
    nenhuma prova ligada ao pedido cobre. «compara a.txt e b.txt» sem
    obrigação, «explica o calc.py», «cria x.txt e diz-me se a.txt e b.txt são
    iguais»: a execução sem erro (ou um VERIFIED de outra coisa) não prova a
    conclusão sobre eles. Cobertura:
      - check do pedido ok que nomeia o ficheiro (`dados:a.txt#…`, `conteudo:b#copia:a`…);
      - fonte de artefactos derivados todos provados (§42);
      - código ALTERADO pela task (conteúdo diferente) e provado por pytest com
        teste pré-existente que o importa, num pedido que não é pergunta;
      - teste pré-existente não tocado, com pytest ok e resposta sem falhas;
      - pedido exactamente «corre X»: um `run` de rc 0 do comando exacto X cuja
        última linha de saída (se houver) a resposta cita."""
    from .executive import _is_verifiable_question, proves_derivation
    wd = Path(getattr(task, "working_directory", "") or ".")
    ctx = getattr(task, "context", None)
    ctx = ctx if isinstance(ctx, dict) else {}
    pedido = getattr(task, "request", "") or ""
    entradas = ctx.get("_named_inputs")
    if not isinstance(entradas, list):
        return None     # sem snapshot (task anterior a B1): o gate decide sem isto
    # um nomeado que não existia mas que a task tentou usar («lê o calc.py e
    # diz qual é o bug» sem calc.py) também é do workspace; um que ninguém
    # tocou («o que é o package.json?») é conceptual
    from .executive import named_files
    passos = " ".join(json.dumps(st.args or {}, ensure_ascii=False)
                      for st in getattr(task, "steps", []) or [])
    entradas = list(entradas) + [n for n in named_files(pedido)
                                 if n not in entradas and re.search(
                                     rf"(?<![\w.-]){re.escape(n)}(?![\w-])", passos)]
    if not entradas:
        return []
    resposta = getattr(task, "result", "") or ""
    artefactos, limite = derived_artifacts(task, wd)
    escritos = {a["target"] for a in artefactos} | {_rel(w, wd) for w in written_files(task)}
    preexistentes = {_rel(n, wd) for n in ctx.get("_named_inputs") or []}
    cobertos = set()
    for c in checks:
        nome = str(c.get("check", ""))
        if c.get("ok") is True and c.get("level") == "content" and nome.startswith(_COBERTURA_DO_PEDIDO):
            alvos = {_rel(t, wd) for t in re.split(r"[#:+,|\s]", nome.split(":", 1)[1]) if t}
            # a existência de um ficheiro que já existia e a task não escreveu
            # não prova nada sobre ele («cria x e diz se a.txt e b.txt…»)
            if nome.startswith("entregavel:"):
                alvos = {a for a in alvos if a not in preexistentes or a in escritos}
            cobertos |= alvos
    pytest_ok = any(c.get("check") == "pytest" and c.get("ok") is True for c in checks)
    if artefactos and not limite and not unproven_artifacts(task, checks):
        antes = (ctx.get("_workspace_snapshot") or {}).get("sources") or {}
        pergunta = _is_verifiable_question(pedido)
        # um auxiliar (§42) não foi verificado: não cobre nem a si nem às fontes
        auxiliares = set(auxiliary_artifacts(task, checks, artefactos))
        for a in artefactos:
            if a["target"] in auxiliares:
                continue
            if a["tested"]:
                # reescrever calc.py igual e correr um pytest alheio não prova
                # nada; numa pergunta («o calc.py soma bem?») mudar o código
                # também não responde
                sha = next((v for t, v in antes.items() if _rel(t, wd) == a["target"]), None)
                if pergunta or (sha is not None and sha == _sha_ficheiro(wd / a["target"])):
                    continue
            cobertos.add(a["target"])
            # as fontes ficam cobertas por uma prova que as LIGA ao alvo
            # (derivação recalculada, ou o teste). Texto ditado («lê notas.txt
            # e cria saudacao.txt com ola mundo») também, se o pedido não pede
            # um relato: «cria notas.txt com olá e diz-me se a.txt e b.txt são
            # iguais» não diz nada sobre a.txt e b.txt (o léxico só retém)
            if a["tested"] or not _PEDE_RELATO.search(pedido) or any(
                    c.get("ok") is True and str(c.get("check", "")).startswith(f"conteudo:{a['target']}#")
                    and proves_derivation(str(c["check"]).split("#", 1)[1]) for c in checks):
                cobertos |= {_rel(f, wd) for f in a["sources"]}
    # «corre os testes» com resposta de falha e pytest ok: contradição; noutro
    # pedido («corrigi o erro em calc.py») a palavra não diz nada dos testes
    if pytest_ok and not (_EXECUCAO_PEDIDA.match(pedido) and _FALHA_NA_RESPOSTA.search(resposta)):
        cobertos |= {_rel(n, wd) for n in entradas
                     if _TESTE_PY.search(Path(n).name) and _rel(n, wd) not in escritos}
    # «corre X» e nada mais (o pedido não pede relato nenhum: «e analisa se
    # está seguro» pede mais do que correr), o comando é exactamente X por um
    # interpretador (o rc de «x; echo fim» é o do echo, o de «! x» o inverso) e,
    # havendo saída, a última linha citada e com conteúdo («0» citado não liga)
    so = _SO_EXECUCAO.fullmatch(pedido)
    alvo = so and _rel(so.group("x"), wd)
    for st in (getattr(task, "steps", []) or []) if alvo in {_rel(n, wd) for n in entradas} else []:
        cmd = str((st.args or {}).get("command", "")) if st.tool == "run" else ""
        if not (cmd and st.ok and st.exit_code == 0 and re.fullmatch(
                rf"\s*(?:(?:python3?|bash|sh|node|perl|ruby)\s+(?:\./)?|\./){re.escape(so.group('x').removeprefix('./'))}"
                rf"(?:\s+2>&1)?\s*", cmd)):
            continue
        linhas = [ln.strip() for ln in (st.output or "").splitlines() if ln.strip()]
        if linhas and (linhas[-1] not in resposta or len(linhas[-1]) < 4
                       or not re.search(r"[^\W\d_]", linhas[-1])):
            continue
        cobertos.add(alvo)
    return [n for n in entradas if _rel(n, wd) not in cobertos]


def _auxiliary_candidates(task, working_directory: Path, artefactos=None) -> list[str]:
    """§42: ficheiros que a task CRIOU (`created`) com uma tool de escrita, em
    `.txt`/`.md` com o conteúdo final desse write_file (relatório ou nota;
    nunca código, config, nem os `.txt`/`.md` que outras ferramentas lêem,
    `_COM_EFEITO`; pastas ocultas não entram no snapshot), num pedido cujo
    produto é só a resposta. Só valem as famílias DATA de moldura fechada (log, file_qa,
    disk, ports, kernel, sqli), que só têm obrigação quando o pedido INTEIRO é a
    pergunta e cuja fonte preexiste (nunca `created`); a tabular e a contagem
    extraem a pergunta de um pedido maior («… e copia notas.md para
    backup.md» mantinha a contagem) e ficam fora. Ficam fora também os
    pedidos com produto em ficheiro: requisitos declarados, destino de dados
    («… e guarda-a em k.txt»), obrigações de conteúdo, transformação, verbo
    de criação. Alterar, mover, copiar ou apagar o que já existia nunca é
    auxiliar (mv/cp/ln são `run`, não tool de escrita)."""
    from .executive import (
        _VERBO_DE_CRIACAO,
        asks_transformation,
        content_obligations,
        data_destinations,
        data_obligations,
        declared_requirements,
        disk_obligations,
        file_qa_obligations,
        kernel_obligations,
        log_obligations,
        ports_obligations,
        sqli_obligations,
    )
    pedido = getattr(task, "request", "") or ""
    fechadas = [*log_obligations(pedido), *file_qa_obligations(pedido), *disk_obligations(pedido),
                *ports_obligations(pedido), *kernel_obligations(pedido), *sqli_obligations(pedido)]
    if (any(o not in fechadas for o in data_obligations(pedido))
            or declared_requirements(pedido) or data_destinations(pedido) or content_obligations(pedido)
            or asks_transformation(pedido) or _VERBO_DE_CRIACAO.search(pedido)):
        return []
    if artefactos is None:
        artefactos, limite = derived_artifacts(task, working_directory)
        if limite:
            return []
    wd = working_directory
    # o conteúdo final tem de ser o do último write_file: um `run` posterior
    # (mv/cat > de uma pasta que o snapshot não percorre) substituía-o
    escrito = {}
    for s in getattr(task, "steps", []) or []:
        if s.ok and s.tool == "write_file" and isinstance((s.args or {}).get("content"), str):
            escrito[_rel(str(s.args.get("path", "")), wd)] = s.args["content"]
    return [a["target"] for a in artefactos
            if a.get("created") and a["target"] in escrito
            and Path(a["target"]).suffix.lower() in (".txt", ".md")
            and not _COM_EFEITO.match(Path(a["target"]).name)
            and _texto_igual(wd / a["target"], escrito[a["target"]])]


# `.txt`/`.md` que outras ferramentas ou agentes lêem: README (contexto PROJECT,
# `context.py`), instruções de agentes, dependências, build
_COM_EFEITO = re.compile(
    r"^(?:readme.*|agents?\.md|claude(?:\.local)?\.md|gemini\.md|qwen\.md|crush\.md|"
    r"conventions\.md|copilot-instructions\.md|.*requirements.*\.txt|.*constraints.*\.txt|"
    r"cmakelists\.txt|robots\.txt|llms\.txt|runtime\.txt)$", re.I)


def _texto_igual(p: Path, conteudo: str) -> bool:
    """Bytes iguais aos que o write_file escreveu (sem tradução de newlines).
    Só ficheiro regular com o tamanho certo: uma FIFO bloqueava a leitura e um
    ficheiro esparso enorme enchia a memória. Ilegível: não é auxiliar."""
    try:
        st = p.lstat()
        esperado = conteudo.encode("utf-8")
        return stat.S_ISREG(st.st_mode) and st.st_size == len(esperado) and p.read_bytes() == esperado
    except (OSError, UnicodeEncodeError):
        return False


def auxiliary_artifacts(task, checks: list[dict], artefactos=None) -> list[str]:
    """§42 (bench ops_log, `error_report.txt` escrito por iniciativa própria):
    os candidatos de `_auxiliary_candidates` quando TODAS as obrigações da
    resposta têm `dados:` ok (só então o §42 deixa de ser a razão a mostrar).
    Não bloqueiam a conclusão (ficam como limitação); não substituem a
    resposta, que continua a ter de provar o valor sozinha. O conteúdo NÃO é
    verificado: não há régua fiável para um ficheiro que ninguém pediu (a de
    `data_rule_result` lia «reunião às 15» como o valor: falsos FAILED)."""
    from .executive import data_obligations
    pedido = getattr(task, "request", "") or ""
    pedidas = {f"dados:{o['source']}#{o['op']}:{o['column']}" for o in data_obligations(pedido)}
    provadas = {c["check"] for c in checks if str(c.get("check", "")).startswith("dados:")
                and c.get("ok") is True}
    if not pedidas or not pedidas <= provadas:
        return []
    return _auxiliary_candidates(task, Path(getattr(task, "working_directory", "") or "."), artefactos)


def proven_data_destination(task, checks: list[dict], alvo: str) -> bool:
    """O alvo é destino do valor pedido (`data_destinations`, caminho
    normalizado) e há `dados:` e estão todos ok. Sem nenhum `dados:` não isenta:
    «lê as notas e guarda o resultado em r.txt» casa o destino sem obrigação."""
    from .executive import data_destinations
    wd = Path(getattr(task, "working_directory", "") or ".")
    dados = [c for c in checks if str(c.get("check", "")).startswith("dados:")]
    return bool(dados) and all(c.get("ok") is True for c in dados) and _rel(alvo, wd) in {
        _rel(t, wd) for t in data_destinations(getattr(task, "request", "") or "")}


def proven_edit(checks: list[dict], alvo: str, wd: Path) -> bool:
    """O alvo é o ficheiro de uma edição dirigida e os `editado:` dele estão
    todos ok (diff contra o original de antes do 1.º passo)."""
    proprios = [c for c in checks if str(c.get("check", "")).startswith("editado:")
                and _rel(str(c["check"])[len("editado:"):], wd) == _rel(alvo, wd)]
    return bool(proprios) and all(c.get("ok") is True for c in proprios)


def proven_behavior(checks: list[dict], alvo: str, wd: Path) -> bool:
    """O alvo é o ficheiro de uma obrigação comportamental e os
    `comportamento:` dele estão todos ok (prova por execução isolada)."""
    proprios = [c for c in checks if str(c.get("check", "")).startswith("comportamento:")
                and _rel(str(c["check"])[len("comportamento:"):], wd) == _rel(alvo, wd)]
    return bool(proprios) and all(c.get("ok") is True for c in proprios)


def unproven_artifacts(task, checks: list[dict]) -> list[str]:
    """§42, para o gate: cada artefacto derivado sem prova («alvo (de fontes)»)
    e a limitação de `derived_artifacts`. Provado = todos os
    `conteudo:<alvo>#…` ok (pelo menos um), ou todos os `dados:` ok com o alvo
    como destino do valor pedido (`data_destinations`, nome exacto), ou, para
    código Python, `pytest` ok com um teste pré-existente que importa o alvo e
    sem a task ter mexido na recolha (testes, conftest, config do pytest).
    Entre os `conteudo:` ok tem de haver um que ligue o alvo à fonte ou ao
    texto INTEIRO do pedido (`proves_derivation`, ou `dictated`): «traduz a.md
    e guarda em b.md com pelo menos 3 linhas» concluía com três linhas quaisquer."""
    from .executive import proves_derivation, refutes_only
    wd = Path(getattr(task, "working_directory", "") or ".")
    artefactos, limitacao = derived_artifacts(task, wd)
    out = [limitacao] if limitacao else []
    conteudo: dict[str, list] = {}
    for c in checks:
        nome = str(c.get("check", ""))
        if nome.startswith("conteudo:") and "#" in nome and not refutes_only(nome.split("#", 1)[1]):
            conteudo.setdefault(_rel(nome[len("conteudo:"):].split("#", 1)[0], wd), []).append(c)
    testes = [c for c in checks if c.get("check") == "pytest"]
    auxiliares = set(auxiliary_artifacts(task, checks, artefactos)) if artefactos and not limitacao else set()
    for a in artefactos:
        alvo = a["target"]
        if alvo in auxiliares:
            continue
        chave = alvo
        base = alvo.rsplit("/", 1)[-1]
        # §42 apanha «a.txt»/«b.txt» como fontes só por terem forma de caminho
        # no pedido, mesmo quando SÃO os próprios alvos declarados e resolvidos
        # numa subpasta criada pela task («cria out, escreve lá a.txt...» ->
        # out/a.txt): fica "derivado de a.txt, b.txt" e exige uma 2.ª prova sob
        # `out/a.txt` que `content_checks` nunca produz (usa o nome declarado,
        # com a mesma recursão de `_localizar_alvo`). Só recorre ao basename
        # quando já existe prova real lá e o exacto não tem — não isenta nada
        # que ainda esteja por provar (opevo 2026-10-06, caso multi_step).
        if base != alvo and base in a["sources"] and alvo not in conteudo:
            chave = base
        prova = conteudo.get(chave, [])
        if prova and all(c.get("ok") is True for c in prova) \
                and any(proves_derivation(str(c["check"]).split("#", 1)[1])
                        or c.get("dictated") is True for c in prova):
            continue
        if proven_data_destination(task, checks, alvo) or proven_edit(checks, alvo, wd) \
                or proven_behavior(checks, alvo, wd):
            continue
        if a.get("tested") and not a.get("own_tests") and testes \
                and all(c.get("ok") is True for c in testes):
            continue
        out.append(f"{alvo} (de {', '.join(a['sources'][:3])})")
    return out


_TOOLS_DE_LEITURA = frozenset({"read_file", "doc_read", "grep"})
_TOOLS_DE_ESCRITA = frozenset({"write_file", "doc_write", "sheet_write"})


def _lidos_por_passo(s, wd: Path) -> list[str]:
    """Caminhos que um passo ok leu: o `path` das tools de leitura (o `grep`
    sem `path` lê o projeto), os ficheiros citados num `data_query` e os
    argumentos de um `run` (`cat a.md`, `python3 -c "open('a.md')"`): estes
    só contam se forem ficheiros que já existiam, ver `read_sources`."""
    a = s.args or {}
    if s.tool in _TOOLS_DE_LEITURA:
        return [str(a.get("path") or ".")] if s.tool == "grep" or a.get("path") else []
    if s.tool == "data_query":
        return re.findall(r"'([^']+)'", str(a.get("query", "")))
    if s.tool == "run":
        cmd = str(a.get("command", ""))
        # `cat *.md`, `cd docs && cat notas.md`: o glob expande-se e o token
        # resolve-se também a partir de cada `cd` do comando
        pastas = [""] + re.findall(r"\bcd\s+([^\s;&|]+)", cmd)
        out = []
        for tok in re.findall(r"[^\s'\"<>|;&()=]+", cmd):
            for pasta in pastas:
                c = os.path.join(pasta, tok) if pasta else tok
                out += sorted(glob.glob(c, root_dir=wd)) if re.search(r"[*?\[]", tok) else [c]
        return out
    return []


def read_sources(task) -> list[str]:
    """Proveniência OBSERVADA: o que a task leu num passo ok e que já existia
    antes do 1.º passo (snapshot inicial). Não é o que o modelo diz que leu: é
    o passo executado. Um ficheiro que a própria task criou não é fonte. Pastas
    que o snapshot não percorre (ocultas, caches) e caminhos fora do workspace:
    conta se existir e a task não o tiver escrito. Sem snapshot legível ou
    truncado, conta tudo o que existir (na dúvida, é fonte)."""
    wd = Path(getattr(task, "working_directory", "") or ".")
    lidos, escritos = [], set()
    for s in getattr(task, "steps", []) or []:
        if not s.ok:
            continue
        if s.tool in _TOOLS_DE_ESCRITA and (s.args or {}).get("path"):
            escritos.add(_rel(str(s.args["path"]), wd))
            continue
        for c in _lidos_por_passo(s, wd):
            r = _rel(c, wd)
            # a tool de leitura ok É a observação; num `run`/`data_query` só
            # os argumentos que são ficheiros
            if r not in escritos and (s.tool in _TOOLS_DE_LEITURA or _caminho(c, wd).is_file()):
                lidos.append(r)
    lidos = list(dict.fromkeys(lidos))
    ctx = getattr(task, "context", None)
    snap = ctx.get("_workspace_snapshot") if isinstance(ctx, dict) else None
    if not lidos or not isinstance(snap, dict) or snap.get("truncated"):
        return lidos
    try:
        corpo = Path(snap["files"]).read_bytes()
        if hashlib.sha256(corpo).hexdigest() != snap["files_sha"]:
            raise ValueError("sidecar alterada")
        antes = json.loads(corpo)
    except (OSError, ValueError, KeyError, TypeError):
        return lidos

    def percorrido(r: str) -> bool:
        partes = Path(r).parts
        return not os.path.isabs(r) and ".." not in partes and not any(
            p.startswith(".") or p in _DIRS_IGNORADOS for p in partes[:-1])

    return [r for r in lidos if r in antes or not percorrido(r) or _caminho(r, wd).is_dir()]


def written_files(task) -> list[str]:
    """Ficheiros escritos por uma tool de escrita num passo ok."""
    wd = Path(getattr(task, "working_directory", "") or ".")
    return list(dict.fromkeys(_rel(str(s.args["path"]), wd) for s in getattr(task, "steps", []) or []
                              if s.ok and s.tool in _TOOLS_DE_ESCRITA and (s.args or {}).get("path")))


# A cópia que se prova por bytes iguais é a frase INTEIRA «Copia [o conteúdo
# de] [o ficheiro] FONTE para [a pasta] ALVO». Lista fechada de forma, não de
# restrições: qualquer outra palavra pode recortar ou transformar («a segunda
# linha de», «linhas 2 a 10», «em maiúsculas») e sem ela a prova não vale.
_REF_DE_COPIA = r"(?:[«\"“'`][^«»\"“”'`\n]{1,255}[»\"”'`]|[^\s«»\"“”'`]+)"
_FORMA_DE_COPIA = re.compile(
    r"\s*(?P<verbo>\S+)\s+(?:(?:o\s+)?conte[úu]do\s+d[eo]\s+|(?:the\s+)?contents\s+of\s+)?"
    r"(?:(?:o\s+)?ficheiro\s+|(?:the\s+)?file\s+)?(?P<fonte>" + _REF_DE_COPIA + r")"
    r"\s+(?:para|to|into|em|in)\s+(?:(?:a\s+)?pasta\s+|(?:the\s+)?(?:folder|directory)\s+|"
    r"(?:o\s+)?ficheiro\s+|(?:the\s+)?file\s+)?(?P<alvo>" + _REF_DE_COPIA + r")\s*", re.I)


def _copia_pedida_para(pedido: str, alvo: str, fonte: str, wd: Path) -> bool:
    """A cópia é o que uma frase do pedido manda fazer, inteira e na forma
    fechada `_FORMA_DE_COPIA`, com ESTA fonte e ESTE alvo, ou com a pasta do
    alvo e o nome da fonte («Copia a.log para logs/» faz `logs/a.log`).
    «Copia a.txt para b/ e escreve em r.md um resumo» não faz de r.md uma
    cópia; restrição noutra frase (`copy_restricted`) também tira a prova."""
    from .executive import _FIM_DE_FRASE, copy_restricted
    if copy_restricted(pedido):
        return False
    for frase in _FIM_DE_FRASE.split(pedido):
        m = _FORMA_DE_COPIA.fullmatch(frase)
        if not m or not _VERBO_DE_COPIA.fullmatch(m["verbo"]):
            continue
        f, a = (_rel(m[g].strip("«»\"“”'`"), wd) for g in ("fonte", "alvo"))
        if f == _rel(fonte, wd) and (a == alvo or (
                os.path.dirname(alvo) == a and Path(alvo).name == Path(f).name)):
            return True
    return False


def copy_checks(task, working_directory: Path) -> list[dict]:
    """Cópia/movimento pedidos: o alvo com os MESMOS bytes que a fonte tinha
    antes do 1.º passo é prova de conteúdo. Bytes diferentes não refutam
    (cópia parcial, filtrada…): sem check, o alvo fica por provar."""
    ctx = getattr(task, "context", None)
    snap = ctx.get("_workspace_snapshot") if isinstance(ctx, dict) else None
    fontes = {t: s for t, s in ((snap or {}).get("sources") or {}).items() if s}
    pedido = getattr(task, "request", "") or ""
    if not fontes or not _VERBO_DE_COPIA.search(pedido):
        return []
    artefactos, _ = derived_artifacts(task, working_directory)
    checks = []
    for a in artefactos:
        alvo = a["target"]
        p = working_directory / alvo
        try:
            dentro = p.resolve().is_relative_to(working_directory.resolve())
        except OSError:
            dentro = False
        sha = _sha_ficheiro(p) if dentro else ""
        for f in a["sources"]:
            if sha and fontes.get(f) == sha and _copia_pedida_para(pedido, alvo, f, working_directory):
                checks.append({"check": f"conteudo:{alvo}#copia:{f}", "level": "content",
                               "ok": True, "ref": sha[:16],
                               "detail": f"{alvo} tem os bytes que {f} tinha antes do 1.º passo"})
                break
    return checks


_AUDITORIA_SEGREDOS = re.compile(
    r"\b(?:verifica|procura|encontra|detecta|identifica|lista|audita|analisa|"
    r"find|scan|check|detect|audit|list|search)\w*\b.*\b(?:credencia\w*|segredos?|"
    r"secrets?|credentials?|passwords?|senhas?|palavras?-passe|tokens?|api[ _-]?keys?|"
    r"chaves? de api)\b", re.I | re.S)


def secret_locations_snapshot(task, working_directory: Path) -> list[str]:
    """`ficheiro:linha` de cada credencial detectada por `looks_secret` ANTES do
    primeiro passo, só em pedidos de auditoria de credenciais com entregável.
    É a verdade de referência do `secret_checks`: sem ela, um relatório «nenhuma
    credencial exposta» passava com a mera existência do ficheiro."""
    from .executive import declared_deliverables
    from .knowledge import looks_secret
    pedido = getattr(task, "request", "") or ""
    if not (_AUDITORIA_SEGREDOS.search(pedido) and declared_deliverables(pedido)):
        return []
    raiz = working_directory.resolve()
    out = []
    for p in sorted(working_directory.rglob("*"))[:500]:
        rel = p.relative_to(working_directory)
        if (not p.is_file() or any(x.startswith(".") or x in ("__pycache__", "node_modules")
                                   for x in rel.parts)
                or not p.resolve().is_relative_to(raiz) or p.stat().st_size > 256_000):
            continue
        try:
            linhas = p.read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeDecodeError):
            continue
        out += [f"{rel}:{i}" for i, l in enumerate(linhas, 1) if looks_secret(l)]
    return out


def secret_checks(task, working_directory: Path) -> list[dict]:
    """Cada ficheiro com credencial no snapshot tem de constar do entregável
    (achado E2E c-sec-secrets: a redacção escondia os valores ao agente e o
    relatório dizia «nenhuma credencial» com Validação PASS). Falsos positivos
    de `looks_secret` também são exigidos: listá-los é o comportamento seguro."""
    from .executive import declared_deliverables
    ctx = getattr(task, "context", None)
    locais = (ctx.get("_secret_locations") or []) if isinstance(ctx, dict) else []
    if not locais:
        return []
    checks = []
    for nome in declared_deliverables(getattr(task, "request", "") or ""):
        p = working_directory / nome
        if not p.is_file():
            continue            # a ausência já é refutada por `entregavel:<nome>`
        texto = p.read_text(encoding="utf-8", errors="replace")
        ficheiros = sorted({l.rsplit(":", 1)[0] for l in locais})
        em_falta = [f for f in ficheiros if f not in texto and Path(f).name not in texto]
        checks.append({
            "check": f"credenciais:{nome}", "level": "content", "ok": not em_falta,
            "detail": (f"credencial detectada e não listada: {', '.join(em_falta)}"
                       if em_falta else f"{len(locais)} credencial(is) detectada(s) listadas")
                      + f" (detectadas em {', '.join(locais[:20])})"})
    return checks


def _filter_checks(task, working_directory: Path, obrigacoes: list) -> tuple[list, list]:
    """Transformação de filtragem CSV (`filter_qa`): recompõe o filtro sobre a
    FONTE lida antes do 1.º passo (âncora de independência) e compara o conjunto
    de linhas com o DESTINO escrito. Sem âncora, fonte alterada, ou ficheiro
    ilegível, limitação; nunca refutação inventada."""
    from .filter_qa import filter_result
    ctx = getattr(task, "context", None)
    inicial = ctx.get("_data_sources") if isinstance(ctx, dict) else None
    inicial = inicial if isinstance(inicial, dict) else {}
    raiz = working_directory.resolve()
    checks, limitacoes = [], []
    for ob in obrigacoes:
        src, regra, chave = ob["source"], f"{ob['op']}:{ob['column']}", _chave_de_qa(ob)
        fonte, sha, motivo = _content_source(working_directory / src, raiz)
        if not motivo:
            ancora = inicial.get(chave)
            if not ancora:
                motivo = ("sem leitura anterior à execução" if chave not in inicial
                          else "fonte ausente ou ilegível antes da execução")
            elif ancora != sha:
                motivo = f"fonte alterada durante a task (âncora {ancora}, actual {sha})"
        if motivo:
            limitacoes.append(f"dados de {src} [{regra}] não verificados: {motivo}")
            continue
        destino, _, dmotivo = _content_source(working_directory / ob["destino"], raiz)
        if dmotivo:
            limitacoes.append(f"destino {ob['destino']} [{regra}] não verificado: {dmotivo}")
            continue
        ok, det = filter_result(ob, fonte, destino)
        if ok is None:
            limitacoes.append(f"dados de {src} [{regra}] sem veredicto: {det}")
            continue
        checks.append({"check": f"dados:{src}#{regra}", "level": "content", "ok": ok,
                       "ref": sha, "detail": f"{src} [{regra}] -> {ob['destino']}: {det}"})
    return checks, limitacoes


def data_checks(task, working_directory: Path) -> tuple[list[dict], list[str]]:
    """M36.2 DATA: checks de VALOR para as obrigações decidíveis do pedido.

    Mesmo contrato de `content_checks`: a especificação (fonte, operação,
    coluna) vem do pedido, o valor esperado é calculado sobre os bytes da fonte
    (`ref` = sha256 da leitura) e só a comparação usa a resposta final. Um check
    por (fonte, operação, coluna), `dados:<fonte>#<op>:<coluna>`: regras sobre
    a mesma fonte partilham a raiz. Sem veredicto -> limitação, nunca check."""
    from .executive import (data_destinations, data_obligations, data_rule_result,
                            data_value, data_value_requested)
    ctx = getattr(task, "context", None)
    forced = (ctx.get("forced_cap") or "") if isinstance(ctx, dict) else ""
    pedido = getattr(task, "request", "") or ""
    if not data_value_requested(pedido, forced=forced):
        return [], []
    obrigacoes = data_obligations(pedido)
    if not obrigacoes:
        return [], ["valor de dados pedido sem especificação decidível "
                    "(fonte, operação, coluna): não verificado"]
    from .disk_qa import OPERACOES as _DISCO
    from .file_qa import OPERACOES as _QA
    qa_checks, qa_lim = _qa_checks(task, working_directory,
                                   [o for o in obrigacoes if o["op"] in _QA])
    from .ports_qa import OPERACOES as _PORTOS
    dk_checks, dk_lim = _disk_checks(task, [o for o in obrigacoes if o["op"] in _DISCO])
    pt_checks, pt_lim = _ports_checks(task, [o for o in obrigacoes if o["op"] in _PORTOS])
    from .kernel_qa import OPERACOES as _KERNEL
    kn_checks, kn_lim = _kernel_checks(task, working_directory,
                                       [o for o in obrigacoes if o["op"] in _KERNEL])
    from .sqli_qa import OPERACOES as _SQLI
    sq_checks, sq_lim = _sqli_checks(task, working_directory, [o for o in obrigacoes if o["op"] in _SQLI])
    from .filter_qa import OPERACOES as _FILTRO
    fi_checks, fi_lim = _filter_checks(task, working_directory, [o for o in obrigacoes if o["op"] in _FILTRO])
    qa_checks = qa_checks + dk_checks + pt_checks + kn_checks + sq_checks + fi_checks
    qa_lim = qa_lim + dk_lim + pt_lim + kn_lim + sq_lim + fi_lim
    obrigacoes = [o for o in obrigacoes if o["op"] not in _QA and o["op"] not in _DISCO
                  and o["op"] not in _PORTOS and o["op"] not in _KERNEL and o["op"] not in _SQLI
                  and o["op"] not in _FILTRO]
    if not obrigacoes:
        return qa_checks, qa_lim
    raiz = working_directory.resolve()
    inicial = ctx.get("_data_sources") if isinstance(ctx, dict) else None
    inicial = inicial if isinstance(inicial, dict) else {}
    destinos = data_destinations(pedido)
    lidos: dict[str, tuple[str, str, str]] = {}
    fontes = []
    for ob in obrigacoes:
        if ob["op"] == "contagem":
            # P6: âncora obrigatória; sem ela, ou com a listagem mudada, não há fonte
            fontes.append(_anchored_count_source(ob, raiz, inicial, destinos))
            continue
        if ob["source"] not in lidos:
            lidos[ob["source"]] = _content_source(working_directory / ob["source"], raiz)
        fontes.append(lidos[ob["source"]])
    esperados = []
    for ob, (texto, _, motivo) in zip(obrigacoes, fontes):
        esperados.append(None if motivo else data_value(ob["op"], ob["column"], texto)[0])
    checks: list[dict] = []
    limitacoes: list[str] = []
    # superfícies onde o valor é afirmado: a resposta e cada ficheiro para onde
    # o pedido mandou escrever o valor
    superficies = [("resposta", getattr(task, "result", "") or "", "")]
    for dst in destinos:
        conteudo, _, motivo = _content_source(working_directory / dst, raiz)
        superficies.append((dst, conteudo, motivo))
    for i, ob in enumerate(obrigacoes):
        src, regra = ob["source"], f"{ob['op']}:{ob['column']}"
        texto, sha, motivo = fontes[i]
        if motivo:
            limite = f"dados de {src} não verificados: {motivo}"
            if limite not in limitacoes:
                limitacoes.append(limite)
            continue
        if src in inicial and inicial[src] != sha:
            limite = (f"dados de {src} não verificados: fonte alterada durante a task "
                      f"(sha inicial {inicial[src] or 'ausente'}, actual {sha})")
            if limite not in limitacoes:
                limitacoes.append(limite)
            continue
        outros = [e for j, e in enumerate(esperados) if j != i and e is not None]
        # uma superfície refutada refuta; uma por decidir (destino ilegível ou
        # sem número) impede a prova, mesmo com a resposta certa: o pedido
        # exigiu o valor nesse ficheiro
        vereditos, detalhes = [], []
        for nome, conteudo, motivo_sup in superficies:
            if motivo_sup:
                ok_s, det = None, motivo_sup
            else:
                ok_s, det, _ = data_rule_result(ob["op"], ob["column"], texto, conteudo,
                                                ignorar=[pedido, *outros])
            if ok_s is None and nome == "resposta" and len(superficies) > 1:
                continue    # o valor pode viver só no ficheiro de destino
            vereditos.append(ok_s)
            detalhes.append(det if nome == "resposta" else f"{nome}: {det}")
        detalhe = " | ".join(detalhes)
        if any(v is False for v in vereditos):
            ok = False
        elif vereditos and all(v is True for v in vereditos):
            ok = True
        else:
            limitacoes.append(f"dados de {src} [{regra}] sem veredicto: {detalhe}")
            continue
        checks.append({"check": f"dados:{src}#{regra}", "level": "content",
                       "ok": ok, "ref": sha, "detail": f"{src} [{regra}]: {detalhe}"})
    return checks + qa_checks, limitacoes + qa_lim


# ---------------------------------------------------------------------------
# B3— prova de existência de RECURSO EXTERNO (probe do sistema, não do agente)
# ---------------------------------------------------------------------------
def _spec_locations(spec, raiz: Path) -> tuple[bool, bool]:
    """(tem_caminho_dentro, tem_caminho_fora) do workspace, para um ModuleSpec.

    Um built-in/frozen não tem caminho de ficheiro nenhum e devolve
    (False, False) — o chamador lê isso como recurso real, porque a origem é o
    próprio interpretador, fora de qualquer coisa que a task tenha escrito."""
    caminhos: list[str] = []
    origem = getattr(spec, "origin", None)
    if isinstance(origem, str) and origem not in ("built-in", "frozen", "namespace"):
        caminhos.append(origem)
    caminhos.extend(getattr(spec, "submodule_search_locations", None) or [])
    dentro = fora = False
    for p in caminhos:
        try:
            rp = Path(p).resolve()
        except (OSError, ValueError):
            continue
        if rp.is_relative_to(raiz):
            dentro = True
        else:
            fora = True
    return dentro, fora


def _presente_no_workspace(raiz: Path, nome: str) -> bool | None:
    """lstat de `nome` sem seguir o próprio nome; None se o pai resolve para fora
    do workspace (symlink): não é sondado, seria um bit de existência de um
    caminho alheio. NFC e NFD são bytes diferentes no Linux mas o mesmo nome
    para quem o pede: existe se qualquer das formas existir (auditoria Fase 3)."""
    pai = (raiz / nome).parent.resolve()
    if not pai.is_relative_to(raiz):
        return None
    base = Path(nome).name
    return any(os.path.lexists(pai / unicodedata.normalize(f, base)) for f in ("NFC", "NFD"))


def removal_targets_snapshot(task, working_directory: Path) -> list[str]:
    """Fase 2A: antes do 1.º passo, os alvos de remoção CITADOS que existem."""
    from .executive import quoted_removals
    raiz = working_directory.resolve()
    return sorted(n for n in quoted_removals(getattr(task, "request", "") or "")
                  if _presente_no_workspace(raiz, n))


def removal_checks(task, working_directory: Path) -> tuple[list[dict], list[str]]:
    """§20: cada ficheiro que o pedido manda apagar está AUSENTE do workspace.

    Fase 2A: um alvo citado («apaga "old file.txt"») pode não ser um nome («apaga
    "a linha 3 de y.txt"»); a ausência só prova a remoção se ele existia antes
    do 1.º passo (`_removal_targets`). Sem essa prova fica sem check (limitação):
    o critério não tem evidência e a task não fecha COMPLETED."""
    from .executive import declared_requirements, quoted_removals
    checks: list[dict] = []
    limitacoes: list[str] = []
    raiz = working_directory.resolve()
    pedido = getattr(task, "request", "") or ""
    citados = quoted_removals(pedido)
    ctx = getattr(task, "context", None)
    antes = ctx.get("_removal_targets") if isinstance(ctx, dict) else None
    for r in declared_requirements(pedido):
        if r["kind"] != "removal":
            continue
        nome = r["target"]
        presente = _presente_no_workspace(raiz, nome)
        if presente is None:
            limitacoes.append(f"remoção de {nome} não verificada: caminho fora do workspace")
            continue
        if not presente and nome in citados and nome not in (antes or ()):
            limitacoes.append(f"remoção de {nome} não provada: não existia no workspace antes do 1.º passo"
                              if antes is not None else
                              f"remoção de {nome} não provada: sem registo do workspace antes do 1.º passo")
            continue
        checks.append({"check": f"removido:{nome}", "level": "content", "ok": not presente,
                       "detail": f"{nome} ainda existe no workspace" if presente
                       else f"{nome} ausente do workspace"})
    return checks, limitacoes


# ---------------------------------------------------------------------------
# Edição dirigida a um ficheiro que já existe (`edit_qa`)
# ---------------------------------------------------------------------------
# O original é lido ANTES do 1.º passo e guardado fora do workspace, num
# ficheiro por conteúdo (`<sha256>.orig`, criado com O_EXCL e nunca
# reescrito) em `state_root/edit-snapshots/<task>/`; o sha, o modo e a
# identidade vão no contexto (selado). Sem esse registo não há veredicto.

def _le_estavel(p: Path) -> tuple[bytes | None, os.stat_result | None, str]:
    """Bytes de um ficheiro regular, sem seguir symlinks (nem no caminho), e só
    se não mudou durante a leitura."""
    try:
        if os.path.realpath(p) != os.path.normpath(p.absolute()):
            return None, None, "ligação simbólica no caminho"
        st = os.lstat(p)
        if not stat.S_ISREG(st.st_mode):
            return None, None, "não é um ficheiro regular"
        if st.st_nlink != 1:      # hard link: o mesmo inode noutro sítio (sec-review 2026-10-16)
            return None, None, "ficheiro com várias ligações (hard link)"
        if st.st_size > _MAX_CONTENT_BYTES:
            return None, None, f"{st.st_size} bytes acima do limite de leitura"
        fd = os.open(p, os.O_RDONLY | os.O_NOFOLLOW)
        try:
            a = os.fstat(fd)
            with os.fdopen(os.dup(fd), "rb") as f:
                bruto = f.read(_MAX_CONTENT_BYTES + 1)
            b = os.fstat(fd)
        finally:
            os.close(fd)
        c = os.lstat(p)
    except FileNotFoundError:
        return None, None, "ausente"
    except OSError as e:
        return None, None, f"ilegível ({type(e).__name__})"
    if ((a.st_dev, a.st_ino) != (st.st_dev, st.st_ino) or (c.st_dev, c.st_ino) != (st.st_dev, st.st_ino)
            or (a.st_size, a.st_mtime_ns) != (b.st_size, b.st_mtime_ns) or len(bruto) != b.st_size):
        return None, None, "ficheiro a mudar durante a leitura"
    return bruto, b, ""


def _em_credential_store(p: Path) -> bool:
    from .tools import _CRED_DIRS, _CRED_FILES
    home = Path.home()
    return (any(p == home / d or (home / d) in p.parents for d in _CRED_DIRS)
            or any(p == home / f for f in _CRED_FILES))


def edit_targets_snapshot(task, working_directory: Path, pasta: Path) -> dict:
    """Antes do 1.º passo: para cada alvo de edição, o registo do original
    (`sha`, `size`, `mode`, `dev`, `ino`, `captured_at`, `blob`) ou `error`."""
    import time
    from .edit_qa import edit_obligations
    raiz = working_directory.resolve()
    out: dict = {}
    for ob in edit_obligations(getattr(task, "request", "") or ""):
        alvo = ob["target"]
        p = raiz / alvo
        if not os.path.normpath(p).startswith(str(raiz) + os.sep):
            out[alvo] = {"error": "fora do workspace"}
            continue
        if _em_credential_store(p):
            # o bwrap tapa estas pastas; uma cópia em state/ ficava legível
            out[alvo] = {"error": "ficheiro numa credential store: original não copiado"}
            continue
        bruto, st, motivo = _le_estavel(p)
        if motivo:
            out[alvo] = {"error": motivo}
            continue
        sha = hashlib.sha256(bruto).hexdigest()
        destino = pasta / str(task.id) / f"{sha}.orig"
        try:
            destino.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            fd = os.open(destino, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
            with os.fdopen(fd, "wb") as f:
                f.write(bruto)
        except FileExistsError:
            if _sha_ficheiro(destino) != sha:
                out[alvo] = {"error": "registo anterior do original com outro conteúdo"}
                continue
        except OSError as e:
            out[alvo] = {"error": f"original não guardado ({type(e).__name__})"}
            continue
        out[alvo] = {"sha": sha, "size": st.st_size, "mode": stat.S_IMODE(st.st_mode),
                     "dev": st.st_dev, "ino": st.st_ino, "captured_at": time.time(),
                     "blob": str(destino)}
    return out


def edit_checks(task, working_directory: Path) -> tuple[list[dict], list[str]]:
    """Cada edição dirigida contra o original de antes do 1.º passo
    (`edit_qa.edit_result`). Sem registo, registo corrompido, ou ficheiro
    ilegível no fim: limitação, nunca veredicto."""
    from .edit_qa import edit_obligations, edit_result
    ctx = getattr(task, "context", None)
    registo = ctx.get("_edit_targets") if isinstance(ctx, dict) else None
    raiz = working_directory.resolve()
    checks: list[dict] = []
    limitacoes: list[str] = []
    for ob in edit_obligations(getattr(task, "request", "") or ""):
        alvo = ob["target"]
        e = registo.get(alvo) if isinstance(registo, dict) else None
        if not isinstance(e, dict) or e.get("error") or not e.get("sha"):
            motivo = ("sem registo do original antes do 1.º passo" if not isinstance(e, dict)
                      else e.get("error") or "registo do original inválido")
            limitacoes.append(f"edição de {alvo} não verificada: {motivo}")
            continue
        try:
            # o último componente sem seguir symlinks, sem FIFO, com tecto;
            # as pastas de `state_root` resolvem-se (podem ser ligações do dono)
            blob = Path(e.get("blob"))
            antes = _le_estavel(blob.parent.resolve() / blob.name)[0]
        except (TypeError, OSError):
            antes = None
        if antes is None or hashlib.sha256(antes).hexdigest() != e["sha"]:
            limitacoes.append(f"edição de {alvo} não verificada: registo do original ilegível ou corrompido")
            continue
        depois, st, motivo = _le_estavel(raiz / alvo)
        if motivo == "ausente":
            checks.append({"check": f"editado:{alvo}", "level": "content", "ok": False,
                           "detail": f"{alvo}: ausente no fim (a edição pedida não está no ficheiro)"})
            continue
        if motivo:
            limitacoes.append(f"edição de {alvo} não verificada no fim: {motivo}")
            continue
        ok, det = edit_result(ob, antes, depois)
        if ok and ob.get("keep_rest") and stat.S_IMODE(st.st_mode) != e.get("mode"):
            ok, det = None, det + f"; permissões mudaram ({e.get('mode'):o} -> {stat.S_IMODE(st.st_mode):o})"
        if ok is None:
            limitacoes.append(f"edição de {alvo} sem veredicto: {det}")
            continue
        checks.append({"check": f"editado:{alvo}", "level": "content", "ok": ok,
                       "ref": hashlib.sha256(depois).hexdigest()[:16], "detail": f"{alvo}: {det}"})
    return checks, limitacoes


# ---------------------------------------------------------------------------
# Verificação comportamental de código (`code_behavior_qa`)
# ---------------------------------------------------------------------------
# Antes do 1.º passo guarda-se, por AST e SEM executar, os nomes públicos do
# módulo alvo original (para a preservação: o que existia tem de continuar a
# importar-se). A prova corre DEPOIS, numa cópia descartável do workspace,
# dentro do sandbox do pytest (bwrap, rede cortada). Falha do mecanismo nunca
# é veredicto positivo.
_MAX_BEHAVIOR_COPY_FILES = 200
_MAX_BEHAVIOR_COPY_BYTES = 2_000_000


def _captura_referencia(ob: dict, raiz: Path) -> tuple[list | None, str]:
    """Fase 5J: executa o módulo ORIGINAL (antes da edição) num probe isolado e
    captura o resultado de `func` sobre inputs fixos — a referência de
    preservação de um leak-fix. `(samples, "")` ou `(None, motivo)`. Fail-closed:
    sem sandbox ou sem resultado numérico -> None (inconclusivo a jusante)."""
    import secrets as _secrets
    import shutil
    from . import tools
    from .code_behavior_qa import _MARCA, build_capture_probe, interpret_capture
    if not tools._sandbox_disponivel():
        return None, "sem sandbox para capturar o estado original"
    copia, motivo = _copia_workspace_para_prova(raiz)
    if copia is None:
        return None, motivo
    try:
        marca = _MARCA + _secrets.token_hex(8)
        segredo = f"_luna_capture_{os.getpid()}.sec"
        fonte, dados = build_capture_probe(ob["target"], ob["func"], marca, segredo)
        (copia / f"_luna_capture_{os.getpid()}.py").write_text(fonte, encoding="utf-8")
        (copia / segredo).write_text(dados, encoding="utf-8")
        rc, out = _run(["python3", "-I", f"_luna_capture_{os.getpid()}.py"], copia, 30, no_net=True)
    finally:
        shutil.rmtree(copia, ignore_errors=True)
    cap = interpret_capture(rc, out, marca)
    if cap is None:
        return None, "não foi possível capturar o resultado original de forma verificável"
    return cap["samples"], ""


def behavior_targets_snapshot(task, working_directory: Path) -> dict:
    """Antes do 1.º passo: por alvo comportamental, `{existed, preserve, sha}`
    e estrutura AST versionada ou `{error}`. Não copia o ficheiro; guarda a
    estrutura normalizada para a prova lexical, além dos nomes para o probe.

    Fase 5J: para uma obrigação `estado_limitado` (leak-fix) captura também, do
    módulo ORIGINAL, o resultado de `func` (`expected_samples`) — a referência
    de preservação, conhecida ANTES da edição e nunca derivada do código editado."""
    import time
    from .code_behavior_qa import behavior_obligations, public_defs, public_structure
    raiz = working_directory.resolve()
    out: dict = {}
    for ob in behavior_obligations(getattr(task, "request", "") or ""):
        alvo = ob["target"]
        p = raiz / alvo
        if not os.path.normpath(p).startswith(str(raiz) + os.sep):
            out[alvo] = {"error": "fora do workspace"}
            continue
        bruto, _st, motivo = _le_estavel(p)
        if motivo == "ausente":
            out[alvo] = {"existed": False, "preserve": [], "sha": None,
                         "captured_at": time.time()}
            continue
        if motivo:
            out[alvo] = {"error": motivo}
            continue
        entrada = {"existed": True, "preserve": public_defs(bruto),
                   "sha": hashlib.sha256(bruto).hexdigest(), "captured_at": time.time()}
        structure = public_structure(bruto)
        entrada["structure"] = structure
        entrada["hashes"] = dict(structure["hashes"]) if structure is not None else None
        entrada["inventory"] = list(structure["inventory"]) if structure is not None else None
        if ob.get("op") == "estado_limitado":
            samples, cap_motivo = _captura_referencia(ob, raiz)
            entrada["expected_samples"] = samples
            if samples is None:
                entrada["expected_error"] = cap_motivo
        out[alvo] = entrada
    return out


def _copia_workspace_para_prova(raiz: Path) -> tuple[Path | None, str]:
    """Cópia descartável do workspace (só ficheiros regulares, sem symlinks,
    sem __pycache__/.pytest_cache), num tmpdir do sistema (fora do workspace e
    do estado protegido). (None, motivo) se for grande demais."""
    import shutil
    import tempfile
    ficheiros, total = [], 0
    for p in raiz.rglob("*"):
        partes = set(p.relative_to(raiz).parts)
        if partes & {"__pycache__", ".pytest_cache", ".git"}:
            continue
        if p.name == ".env" or p.name.startswith(".env.") or _em_credential_store(p):
            continue
        if p.is_symlink() or not p.is_file():
            continue
        try:
            total += p.stat().st_size
        except OSError:
            return None, "ficheiro ilegível no workspace"
        ficheiros.append(p)
        if len(ficheiros) > _MAX_BEHAVIOR_COPY_FILES or total > _MAX_BEHAVIOR_COPY_BYTES:
            return None, "workspace grande demais para a cópia de prova"
    copia = Path(tempfile.mkdtemp(prefix="luna-behavior-"))
    for p in ficheiros:
        rel = p.relative_to(raiz)
        dst = copia / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(p, dst)      # sem metadados, sem seguir symlink (já filtrado)
    return copia, ""


def _assertion_test_check(ob: dict, expected: list, raiz: Path) -> tuple[bool | None, str]:
    """Fase 5L: prova POSITIVA de `estado_limitado` por um teste de asserção de
    AUTORIA DO HARNESS (modelo de ameaça BENIGNO, igual ao `check:pytest` e ao
    oráculo do bench), executado pelo pytest REAL fora do workspace do agente.

    Copia a versão EXATA do módulo editado (de `raiz`) para uma dir harness nova
    (que o agente não controla), escreve o teste com o nó marcado pela corrida, e
    corre o pytest exigindo esse nó `PASSED`. `rc==0` isolado NÃO basta: exige-se
    o nó concreto da corrida em `PASSED` no output. True=PASSED; False=FAILED;
    None=ausente/não recolhido/`os._exit`/timeout/erro (conservador, nunca
    sucesso). NÃO resiste a um módulo adversarial (monkeypatch de `len` no
    processo do teste): fronteira declarada do modelo benigno, não ocultada."""
    import secrets
    import shutil
    import tempfile
    from .code_behavior_qa import build_assertion_test
    nome_mod = ob["target"].rsplit("/", 1)[-1]          # cache.py
    origem = raiz / nome_mod
    if not origem.is_file():
        return None, f"módulo {nome_mod} ausente no workspace (versão a testar não encontrada)"
    harness = Path(tempfile.mkdtemp(prefix="_luna_assert_"))
    try:
        shutil.copy2(origem, harness / nome_mod)         # versão exata, fora do workspace
        marca = secrets.token_hex(8)
        node, fonte = build_assertion_test(ob, expected, marca)
        testfile = f"test_estado_{marca}.py"
        (harness / testfile).write_text(fonte, encoding="utf-8")
        rc, out = _run(["python3", "-m", "pytest", "-v", "--no-header",
                        "-p", "no:cacheprovider", f"{testfile}::{node}"],
                       harness, 60, no_net=True)
    finally:
        shutil.rmtree(harness, ignore_errors=True)
    if rc == -1:
        return None, f"executor indisponível: {out[:160]}"
    passou = f"::{node} PASSED" in out
    falhou = f"::{node} FAILED" in out
    if passou and rc == 0:
        return True, f"nó {node} PASSED (associado à corrida, versão exata)"
    if falhou:
        return False, out[-200:]
    return None, out[-200:]                              # não recolhido/os._exit/erro -> conservador


def behavior_checks(task, working_directory: Path) -> tuple[list[dict], list[str]]:
    """Cada obrigação comportamental (`code_behavior_qa`) provada numa cópia
    isolada do workspace. Sem snapshot (retomada), execução não fiável ou
    veredicto indeciso: limitação, nunca conclusão positiva.

    Fase 5L: para `estado_limitado`, o refutador 5J (crescimento/regressão ->
    FAILED) é preservado; a CONFIRMAÇÃO positiva vem de um teste de asserção de
    autoria do harness (`_assertion_test_check`, modelo benigno), não do relato
    do probe."""
    import secrets
    import shutil
    from . import tools
    from .code_behavior_qa import (_MARCA, behavior_obligations, build_probe,
                                    build_state_probe, interpret_probe)
    ctx = getattr(task, "context", None)
    registo = ctx.get("_behavior_targets") if isinstance(ctx, dict) else None
    raiz = working_directory.resolve()
    checks: list[dict] = []
    limitacoes: list[str] = []
    obs = behavior_obligations(getattr(task, "request", "") or "")
    if not obs:
        return checks, limitacoes
    # fail-closed: sem sandbox real não se executa código do workspace
    if not tools._sandbox_disponivel():
        limitacoes.extend(f"comportamento de {o['target']} não verificado: sem sandbox para execução isolada"
                          for o in obs)
        return checks, limitacoes
    for ob in obs:
        alvo = ob["target"]
        e = registo.get(alvo) if isinstance(registo, dict) else None
        if not isinstance(e, dict) or e.get("error"):
            motivo = ("sem registo do estado inicial antes do 1.º passo" if not isinstance(e, dict)
                      else e.get("error"))
            limitacoes.append(f"comportamento de {alvo} não verificado: {motivo}")
            continue
        # Fase 5J: leak-fix exige a referência de preservação capturada do
        # original no snapshot. Sem ela (sandbox ausente/captura falhada) ->
        # limitação, nunca conclusão positiva.
        if ob.get("op") == "estado_limitado" and not e.get("expected_samples"):
            limitacoes.append(f"comportamento de {alvo} não verificado: "
                              f"{e.get('expected_error') or 'sem referência de preservação do original'}")
            continue
        copia, motivo = _copia_workspace_para_prova(raiz)
        if copia is None:
            limitacoes.append(f"comportamento de {alvo} não verificado: {motivo}")
            continue
        structural_limit = ""
        proof_ref = ""
        observation_id = secrets.token_hex(16)
        try:
            proof_ref = behavior_proof_ref(task, ob, copia / alvo, observation_id=observation_id)
            probe = f"_luna_behavior_{os.getpid()}.py"
            if ob.get("op") != "estado_limitado":
                # Comparar os bytes da MESMA cópia que vai ser executada.
                # Não reler o workspace mutável depois da prova.
                structural_limit = _preservation_limitation(e, ob, copia / alvo)
            # nonce por corrida: só o processo pai do probe o lê (de `segredo`,
            # depois do fork), o código sob teste não, logo não pode forjar
            # uma linha de veredicto que conte (ver build_probe)
            marca = _MARCA + secrets.token_hex(8)
            segredo = f"_luna_behavior_{os.getpid()}.sec"
            if ob.get("op") == "estado_limitado":
                fonte_probe, dados_segredo = build_state_probe(
                    ob, e["expected_samples"], e.get("preserve") or [], marca, segredo)
            else:
                fonte_probe, dados_segredo = build_probe(ob, e.get("preserve") or [], marca, segredo)
            (copia / probe).write_text(fonte_probe, encoding="utf-8")
            (copia / segredo).write_text(dados_segredo, encoding="utf-8")
            # mesma fronteira do pytest: bwrap, rede cortada. `-I` (isolado) NÃO
            # põe a dir da cópia no sys.path no arranque: impede que um `json.py`
            # plantado sombreie a stdlib nos imports do próprio probe. A cópia só
            # entra no path lá dentro, depois das defesas montadas (ver build_probe)
            rc, out = _run(["python3", "-I", probe], copia, 30, no_net=True)
        finally:
            shutil.rmtree(copia, ignore_errors=True)
        if rc == -1 and "sandbox" in out.lower():
            limitacoes.append(f"comportamento de {alvo} não verificado: {out[:160]}")
            continue
        ok, det = interpret_probe(rc, out, marca)
        if ob.get("op") == "estado_limitado":
            # refutador 5J preservado: crescimento de estado ou regressão -> FAILED
            if ok is False:
                checks.append({"check": f"comportamento:{alvo}", "ref": proof_ref, "observation_id": observation_id, "level": "content", "ok": False,
                               "detail": f"{alvo}: {describe_behavior(ob)} — refutador: {det}"})
                continue
            # refutador não refutou: CONFIRMAR por teste de asserção do harness
            # (modelo benigno, 5L) — evidência separada, não o relato do probe
            conf, cdet = _assertion_test_check(ob, e["expected_samples"], raiz)
            if conf is True:
                checks.append({"check": f"comportamento:{alvo}", "ref": proof_ref, "observation_id": observation_id, "level": "content", "ok": True,
                               "detail": f"{alvo}: {describe_behavior(ob)} — confirmado por teste de "
                                         f"asserção do harness (modelo benigno): {cdet}"})
            elif conf is False:
                checks.append({"check": f"comportamento:{alvo}", "ref": proof_ref, "observation_id": observation_id, "level": "content", "ok": False,
                               "detail": f"{alvo}: teste de asserção do harness refutou: {cdet}"})
            else:
                limitacoes.append(f"comportamento de {alvo} sem confirmação positiva: "
                                  f"asserção [{cdet}]; refutador [{det}]")
            continue
        if ok is None:
            limitacoes.append(f"comportamento de {alvo} sem veredicto: {det}")
            continue
        if ok is True and not proof_ref:
            structural_limit = "preservação não verificável: proveniência do snapshot ou fontes inválida"
        if ok is True and structural_limit:
            limitacoes.append(f"comportamento de {alvo} sem veredicto: {structural_limit}")
            continue
        if ok is True:
            det += ("; preservação estrutural AST demonstrada; equivalência semântica "
                    "e dependências externas não demonstradas")
        checks.append({"check": f"comportamento:{alvo}", "ref": proof_ref, "observation_id": observation_id, "level": "content", "ok": ok,
                       "detail": f"{alvo}: {describe_behavior(ob)} — {det}"})
    return checks, limitacoes


def behavior_proof_ref(task, ob: dict, alvo: Path | None = None, *, observation_id: str = "") -> str:
    """Identity and freshness of a behavior observation, never a signature.

    Snapshot provenance is bound to the task/request and observed source bytes.
    Consumers must also find this ref in the CURRENT validation, not merely in
    cached evidence. Historical checks without this version cannot prove it.
    """
    import json
    if not isinstance(observation_id, str) or not re.fullmatch(r"[0-9a-f]{32}", observation_id):
        return ""
    if alvo is None:
        alvo = Path(getattr(task, "working_directory", "")) / ob["target"]
    raw, _st, reason = _le_estavel(alvo)
    if reason or raw is None:
        return ""
    context = getattr(task, "context", None)
    records = context.get("_behavior_targets") if isinstance(context, dict) else None
    record = records.get(ob["target"]) if isinstance(records, dict) else None
    if not isinstance(record, dict):
        return ""
    # Bind all copied files, including local dependencies/data. A target-only
    # hash would accept a stale result after an imported helper was rewritten.
    sources = []
    root = alvo.parent
    total = 0
    for path in sorted(root.rglob("*")):
        if set(path.relative_to(root).parts) & {"__pycache__", ".pytest_cache", ".git"}:
            continue
        if path.name == ".env" or path.name.startswith(".env.") or _em_credential_store(path):
            continue
        if path.is_symlink() or not path.is_file():
            continue
        content, _stat, error = _le_estavel(path)
        if error or content is None:
            return ""
        total += len(content)
        sources.append([str(path.relative_to(root)), hashlib.sha256(content).hexdigest()])
        if len(sources) > _MAX_BEHAVIOR_COPY_FILES or total > _MAX_BEHAVIOR_COPY_BYTES:
            return ""
    payload = {"version": 2, "observation_id": observation_id, "sources": sources, "task": getattr(task, "id", ""),
               "request": getattr(task, "request", ""), "obligation": ob,
               "workspace": str(getattr(task, "working_directory", "")),
               "snapshot": record, "sha": hashlib.sha256(raw).hexdigest()}
    try:
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError, RecursionError):
        # A malformed in-memory snapshot has no canonical provenance. The
        # caller reports absence of proof, never a successful observation.
        return ""
    return "behavior-v2:" + hashlib.sha256(encoded.encode()).hexdigest()


def _preservation_limitation(registo: dict, ob: dict, alvo: Path) -> str:
    """Ausência de prova ou diferença estrutural não refutam comportamento."""
    from .code_behavior_qa import public_structure
    if registo.get("existed") is False:
        return ""  # Nenhuma função pré-existente num módulo antes ausente.
    before = registo.get("structure")
    hashes = registo.get("hashes")
    if (not isinstance(before, dict) or before.get("version") != 2
            or not isinstance(hashes, dict) or hashes != before.get("hashes")
            or not isinstance(before.get("context"), str)
            or not re.fullmatch(r"[0-9a-f]{64}", before["context"])):
        return "preservação não verificável: snapshot inicial sem estrutura suficiente"
    inventory = registo.get("inventory")
    if (not isinstance(inventory, list) or not all(isinstance(n, str) for n in inventory)
            or not all(isinstance(n, str) for n in hashes)
            or inventory != sorted(set(inventory)) or inventory != sorted(hashes)
            or inventory != before.get("inventory")
            or not all(isinstance(v, str) and re.fullmatch(r"[0-9a-f]{64}", v)
                       for v in hashes.values())
            or not isinstance(before.get("layout"), list)
            or not all(isinstance(n, str) for n in before["layout"])
            or not isinstance(before.get("definitions"), dict)
            or set(before["definitions"]) != set(inventory)
            or not all(isinstance(d, dict) and type(d.get("inert")) is bool
                       and type(d.get("module")) is bool for d in before["definitions"].values())
            or not isinstance(before.get("references"), list)
            or not all(isinstance(n, str) for n in before["references"])
            or type(before.get("dynamic")) is not bool):
        return "preservação não verificável: inventário inicial inconsistente"
    canonical = json.dumps(before["layout"], separators=(",", ":"))
    if hashlib.sha256(canonical.encode()).hexdigest() != before["context"]:
        return "preservação não verificável: contexto inicial inconsistente"
    names = registo.get("preserve")
    if (not isinstance(names, list) or not all(isinstance(n, str) for n in names)
            or any(n not in hashes for n in names)):
        return "preservação não verificável: assinaturas iniciais incompletas"
    raw, _st, reason = _le_estavel(alvo)
    after = public_structure(raw) if raw is not None and not reason else None
    if after is None:
        return "preservação não verificável: estrutura final ilegível ou resolução de nomes ambígua"
    changed = [name for name, value in hashes.items()
               if name != ob["func"] and after["hashes"].get(name) != value]
    if changed:
        return "preservação estrutural não demonstrada: função alterada ou ausente: " + ", ".join(changed)
    additions = set(after["hashes"]) - set(hashes)
    modified = {ob["func"]} if (ob["func"] in hashes
                                 and after["hashes"].get(ob["func"]) != hashes[ob["func"]]) else set()
    affected = additions | modified
    if affected:
        if (before["dynamic"] or affected.intersection(before["references"])
                or any(not after["definitions"][n]["inert"]
                       or not after["definitions"][n]["module"] for n in affected if n in after["definitions"])):
            return "preservação não verificável: novas funções com efeitos ou dependências ambíguas"
    # Remove only proven inert additions; old definitions retain their exact
    # position relative to module statements and other definitions. Class
    # layouts include method markers and are compared without removal.
    markers = {f"PublicDefinition(name={n!r})" for n in additions}
    layout = [n for n in after["layout"] if n not in markers]
    if before["layout"] != layout:
        return "preservação sem prova comportamental: contexto do módulo (imports, globais ou classes) alterado"
    return ""


def describe_behavior(ob: dict) -> str:
    from .code_behavior_qa import describe
    return describe(ob)


def organization_snapshot(task, working_directory: Path) -> dict:
    """files_org: antes do 1.º passo, `{pasta: {nome: sha}}` dos ficheiros
    (não ocultos) da pasta que o pedido manda organizar por extensão; sha ""
    num ficheiro que não se lê (symlink, acima do limite); pasta acima dos
    limites ou ilegível -> None."""
    from .executive import declared_organizations
    out = {}
    for o in declared_organizations(getattr(task, "request", "") or ""):
        try:
            nomes = sorted(p for p in (working_directory / o["target"]).iterdir()
                           if not p.name.startswith(".") and (p.is_symlink() or p.is_file()))
            grande = (len(nomes) > _MAX_FICHEIROS_DA_ARVORE or sum(
                p.lstat().st_size for p in nomes) > _MAX_BYTES_DA_ARVORE)
        except OSError:
            nomes, grande = [], True
        out[o["target"]] = None if grande else {p.name: _sha_ficheiro(p) for p in nomes}
    return out


# files_org: uma frase da resposta que nega o próprio trabalho («A organização
# não foi concluída», «couldn't move») desmente o estado que o prova
_NEGA_ORGANIZACAO = re.compile(
    r"\b(?:n[ãa]o|nenhum\w*|nada|not|no\s+(?:files?|folders?|changes?|action)|none|nothing|never|\w+n't|cannot|unable|imposs[íi]ve\w*|falh\w*|fail\w*|"
    r"erro\w*|errors?)\b[^.;!?\n]*\b(?:organiz|organis|mov|mud|transfer|conclu|complet|feit|done|finish|termin|"
    r"arrum|separ)\w*|\b(?:organiz|organis|mov|mud|transfer|conclu|complet|feit|done|finish|termin|arrum|separ)\w*"
    r"[^.;!?\n]*\b(?:n[ãa]o|not|\w+n't|falh\w*|fail\w*|erro\w*|errors?)\b", re.I)


# negações que CONFIRMAM o movimento: «sem erros», «já não estão na raiz»,
# «nenhum ficheiro ficou na raiz», «nothing left»
_SEM_ERROS = re.compile(
    r"\b(?:sem|without|no|nenhum)\s+(?:erros?|falhas?|errors?|failures?|problem\w*)\b|"
    r"(?:\b(?:j[áa]\s+)?n[ãa]o\s+(?:est[ãa]o|est[áa]|ficou|ficaram|rest\w*|sobr\w*)(?:\s+mais)?|"
    r"\bnenhum\w*(?:\s+\w+)?\s+(?:ficou|est[áa]|restou|sobrou)|"
    r"\bno\s+longer(?:\s+(?:in|at))?|\b(?:nothing|no\s+files?)\s+(?:left|remain\w*)(?:\s+(?:in|at))?)"
    r"\s+(?:n[ao]|em|the)\s+(?:raiz|root)\b", re.I)


def organization_checks(task, working_directory: Path) -> tuple[list[dict], list[str]]:
    """files_org: cada ficheiro do âmbito (as extensões declaradas, ou todas)
    que estava na pasta antes do 1.º passo está na subpasta da sua extensão
    com os MESMOS bytes, e já não na pasta. Ficou na pasta, sumiu ou mudou de
    bytes -> refuta; subpasta por decidir (não declarada e sem uma só
    `<ext>/`), ficheiro fora do âmbito ou sem extensão, sem leitura anterior
    -> limitação."""
    from .executive import declared_organizations
    ctx = getattr(task, "context", None)
    snap = ctx.get("_organized_sources") if isinstance(ctx, dict) else None
    snap = snap if isinstance(snap, dict) else {}
    checks, limitacoes = [], []
    for o in declared_organizations(getattr(task, "request", "") or ""):
        alvo, exts = o["target"], set(o["exts"])
        antes = snap.get(alvo)
        pasta = working_directory / alvo
        motivo = ("sem leitura anterior à execução" if alvo not in snap
                  else "pasta ilegível ou acima dos limites antes da execução" if antes is None else "")
        ext = {n: Path(n).suffix[1:].lower() for n in antes or {}}
        fora = [n for n, e in ext.items() if not e or (exts and e not in exts)]
        if not motivo and fora:
            motivo = f"ficheiros fora do âmbito declarado: {', '.join(fora[:5])}"
        if not motivo and not antes:
            motivo = "nenhum ficheiro a organizar antes da execução"
        if not motivo and not all(antes.values()):
            motivo = "ficheiro ilegível antes da execução"
        if motivo:
            limitacoes.append(f"organização de {alvo} não verificada: {motivo}")
            continue
        try:
            subpastas: dict[str, list[Path]] = {}
            for d in pasta.iterdir():
                if d.is_dir() and not d.is_symlink():
                    subpastas.setdefault(d.name.lower(), []).append(d)
        except OSError as e:
            limitacoes.append(f"organização de {alvo} não verificada: pasta ilegível no fecho ({type(e).__name__})")
            continue
        falhas, por_decidir = [], []
        for nome, sha in antes.items():
            e = ext[nome]
            destinos = subpastas.get(e, [])
            if os.path.lexists(pasta / nome):
                falhas.append(f"{nome} ficou em {alvo}")
            elif len(destinos) == 1 and _sha_ficheiro(destinos[0] / nome) == sha:
                # uma cópia a mais noutra subpasta, ou já lá estava (o snapshot
                # não vê as subpastas): nem prova nem refuta
                extra = [k for k, ds in subpastas.items() if k != e and k in exts
                         for d in ds if _sha_ficheiro(d / nome) == sha]
                if extra:
                    por_decidir.append(f"{nome} também em {extra[0]}/")
            elif len(destinos) > 1 or (not destinos and not exts):
                por_decidir.append(f"{nome}: subpasta de .{e} por decidir")
            else:
                falhas.append(f"{nome} não está em {e}/ com os bytes de antes")
        if falhas:
            checks.append({"check": f"organizado:{alvo}", "level": "content", "ok": False,
                           "detail": f"organização de {alvo} por extensão: {'; '.join(falhas[:5])}"})
        elif por_decidir:
            limitacoes.append(f"organização de {alvo} não verificada: {'; '.join(por_decidir[:5])}")
        elif (nega := _NEGA_ORGANIZACAO.search(_SEM_ERROS.sub(" ", getattr(task, "result", "") or ""))):
            limitacoes.append(f"organização de {alvo} feita, mas a resposta nega-a: «{nega.group(0)[:80]}»")
        else:
            checks.append({"check": f"organizado:{alvo}", "level": "content", "ok": True,
                           "detail": f"{len(antes)} ficheiro(s) de {alvo} na subpasta da extensão, "
                                     "com os bytes de antes do 1.º passo"})
    return checks, limitacoes


def resource_checks(task, working_directory: Path) -> tuple[list[dict], list[str]]:
    """Existência de cada RECURSO EXTERNO declarado, provada por um probe do
    próprio sistema (`importlib.util.find_spec`), nunca pela afirmação do
    agente (M36.2). Três desfechos, e só um emite check:

      - encontrado FORA do workspace (ou built-in/frozen): o recurso existe
        mesmo. Emite `recurso:<nome>` ok=True — a evidência positiva que o
        critério `recurso <nome> disponível` exige.
      - encontrado só DENTRO do workspace: é um módulo que a própria task
        fabricou, não o recurso externo pedido (cenários G/I do B3). NÃO conta
        como existência — limitação, nenhum check.
      - não encontrado: 'não encontrei', que não é 'não existe'. Limitação,
        nenhum check — o critério fica sem prova e a conclusão é bloqueada por
        `gate_completion`, nunca refutada.

    NUNCA emite ok=False: não há evidência de índice que PROVE a inexistência
    de um pacote, e uma refutação fabricada é o erro que B3 combate do outro
    lado.

    SEGURANÇA (B3/M36.2): `find_spec` de um nome com ponto IMPORTA o pacote-pai
    (executa o `__init__.py`). Por isso o workspace nunca entra em `sys.path` e o
    probe corre com os caminhos que resolvem para dentro do workspace REMOVIDOS:
    um `pkg/__init__.py` que a task escreveu jamais é executado por esta
    verificação. A deteção de 'fabricado no workspace' é feita por DISCO, sem
    importar nada."""
    from .executive import declared_resources
    checks: list[dict] = []
    limitacoes: list[str] = []
    nomes = list(dict.fromkeys(declared_resources(getattr(task, "request", "") or "")))
    if not nomes:
        return checks, limitacoes
    raiz = working_directory.resolve()
    ctx = getattr(task, "context", None)
    pre_existentes = (ctx.get("_workspace_resources") or []) if isinstance(ctx, dict) else []
    for nome in nomes:
        # Fabricado no workspace? Detetado por disco (o pacote/módulo raiz existe
        # dentro do workspace), NUNCA por importação — importar executaria código
        # que a task escreveu, e a prova tem de vir do sistema, não do agente.
        raiz_modulo = nome.split(".", 1)[0]
        if nome in pre_existentes:
            # já estava no workspace antes do primeiro passo (snapshot do
            # runtime): é o recurso local que o pedido refere, não fabricado
            checks.append({"check": f"recurso:{nome}", "level": "content", "ok": True,
                           "detail": f"{nome} presente no workspace antes da task"})
            continue
        if (raiz / f"{raiz_modulo}.py").exists() or (raiz / raiz_modulo).is_dir():
            limitacoes.append(
                f"recurso {nome} só existe dentro do workspace "
                "(fabricado pela task; não confirma o recurso externo pedido)")
            continue
        spec = _probe_externo(nome, raiz)
        if spec is None:
            limitacoes.append(
                f"recurso {nome} não encontrado no ambiente "
                "(não verificado; 'não encontrei' não é 'não existe')")
            continue
        dentro, fora = _spec_locations(spec, raiz)
        if fora or not dentro:
            origem = spec.origin or "built-in"
            checks.append({"check": f"recurso:{nome}", "level": "content",
                           "ok": True,
                           "detail": f"{nome} disponível ({origem})"[:200]})
        else:
            limitacoes.append(
                f"recurso {nome} só existe dentro do workspace "
                "(fabricado pela task; não confirma o recurso externo pedido)")
    return checks, limitacoes


def _probe_externo(nome: str, raiz: Path):
    """`find_spec(nome)` no ambiente EXTERNO: `sys.path` sem o workspace nem as
    entradas relativas ('' / '.'), para que a importação do pacote-pai de um
    submódulo nunca alcance código escrito pela task. Qualquer exceção do
    `__init__` importado degrada para não-encontrado (bloqueia, não refuta)."""
    original = list(sys.path)
    limpo: list[str] = []
    for p in original:
        if p in ("", "."):
            continue
        try:
            if Path(p).resolve().is_relative_to(raiz):
                continue
        except (OSError, ValueError):
            pass
        limpo.append(p)
    sys.path[:] = limpo
    importlib.invalidate_caches()
    try:
        return importlib.util.find_spec(nome)
    except Exception:
        return None
    finally:
        sys.path[:] = original
        importlib.invalidate_caches()


# ---------------------------------------------------------------------------
# Verificação de conteúdo para media (§4: só onde é tecnicamente possível)
# ---------------------------------------------------------------------------
_MEDIA_KIND = {".mp4": "video", ".mkv": "video", ".webm": "video", ".gif": "video",
               ".mp3": "audio", ".wav": "audio", ".flac": "audio", ".ogg": "audio",
               ".m4a": "audio", ".png": "image", ".jpg": "image", ".jpeg": "image"}


def _ffprobe(path: Path) -> dict | None:
    """ffprobe em JSON. NÃO usa _run: essa função trunca a saída aos últimos 2000
    caracteres (bom para logs, fatal para JSON) e isso marcava como 'não decodifica'
    qualquer ficheiro cujos metadados passassem desse tamanho."""
    import json as _json
    from . import runtime_exec
    lease = runtime_exec.issue_lease(
        task_id="internal", tool="validation", network="none",
        privileged=False, ttl=60, max_uses=1)
    try:
        res = runtime_exec.execute(runtime_exec.ExecutionRequest(
            argv=("ffprobe", "-v", "error", "-print_format", "json",
                  "-show_format", "-show_streams", str(path)),
            cwd=path.parent.resolve(), timeout=60, tool="validation",
            task_id="internal", lease_id=lease, purpose="validation:ffprobe"))
    finally:
        runtime_exec.revoke_lease(lease)
    if res.state != "OK":
        return None
    try:
        return _json.loads(res.stdout)
    except ValueError:
        return None


def media_content_checks(task, working_directory: Path) -> list[dict]:
    """Ficheiros de media produzidos nesta task decodificam e têm o que devem ter?

    Isto é verificação de CONTEÚDO no sentido em que é possível para media: o
    ficheiro abre, tem streams, tem duração. Não diz se o vídeo mostra o que o
    utilizador queria — isso não é mensurável e não se finge que é.
    """
    base = working_directory.resolve()

    def _dentro(raw: str) -> Path | None:
        """Mesma regra do ToolContext.resolve: nada fora do workspace. A validação
        não pode ser um caminho mais fraco do que a execução."""
        try:
            p = (base / raw).resolve() if not os.path.isabs(raw) else Path(raw).resolve()
        except OSError:
            return None
        return p if p == base or base in p.parents else None

    alvos: list[Path] = []

    # O agente pode produzir media pela tool OU por `run` com ffmpeg directo (foi o
    # que fez num job real). Verificar só o primeiro caso seria verificar o caminho
    # bem comportado e deixar passar o outro.
    usou_media = any(
        (s.tool or "").startswith(("media_", "image_")) or
        ("ffmpeg" in str((s.args or {}).get("command", "")) and s.tool == "run")
        for s in task.steps)

    for s in task.steps:
        if not s.ok or not s.tool:
            continue
        args = s.args or {}
        if s.tool == "media_convert" and args.get("out"):
            p = _dentro(str(args["out"]))
            if p:
                alvos.append(p)
        elif s.tool == "media_frames":
            d = _dentro(str(args.get("outdir", "frames")))
            if d and d.is_dir():
                alvos.extend(sorted(d.glob("frame_*.png"))[:8])
    # M34.1: um ficheiro que a task só LEU é entrada, não entregável. A
    # varredura por mtime não distingue os dois, e num workspace criado
    # imediatamente antes da task TODAS as entradas parecem recém-produzidas:
    # medido em M34, um PNG corrompido dado de propósito para a task o
    # reportar era verificado como "media produzido" e falhava o entregável.
    so_lidos: set[Path] = set()
    for s in task.steps:
        if s.tool not in ("media_probe", "image_ocr", "image_describe", "read_file"):
            continue
        p = _dentro(str((s.args or {}).get("path", "")))
        if p:
            so_lidos.add(p)

    if usou_media:
        # ficheiros de media tocados DEPOIS do início da task, produzidos por
        # qualquer via. Limitado em número e a directórios de trabalho normais.
        ignorar = {".git", "node_modules", ".venv", "__pycache__", ".cache"}
        try:
            for f in sorted(base.rglob("*")):
                if len(alvos) >= 12:
                    break
                if f.suffix.lower() not in _MEDIA_KIND or not f.is_file():
                    continue
                if ignorar & set(f.parts):
                    continue
                if f in so_lidos and f not in alvos:
                    continue          # entrada inspeccionada, não entregável
                try:
                    if f.stat().st_mtime + 1 >= task.created_at and f not in alvos:
                        alvos.append(f)
                except OSError:
                    continue
        except OSError:
            pass

    checks = []
    for p in alvos[:12]:
        nome = p.name
        if not p.is_file():
            checks.append({"check": f"media produzido: {nome}", "level": "content",
                           "ok": False, "detail": "ficheiro não existe"})
            continue
        info = _ffprobe(p)
        if not info or not info.get("streams"):
            checks.append({"check": f"media decodifica: {nome}", "level": "content",
                           "ok": False, "detail": "não decodifica ou sem streams"})
            continue
        kind = _MEDIA_KIND.get(p.suffix.lower(), "")
        tipos = {st.get("codec_type") for st in info["streams"]}
        ok = True
        detalhe = f"streams={','.join(sorted(t for t in tipos if t))}"
        if kind == "audio" and "audio" not in tipos:
            ok, detalhe = False, "esperado áudio, não há stream de áudio"
        elif kind == "video" and "video" not in tipos:
            ok, detalhe = False, "esperado vídeo, não há stream de vídeo"
        elif kind == "image":
            st = info["streams"][0]
            if not (st.get("width") and st.get("height")):
                ok, detalhe = False, "imagem sem dimensões"
            else:
                detalhe = f"{st['width']}x{st['height']}"
        if ok and kind in ("audio", "video"):
            try:
                dur = float(info.get("format", {}).get("duration", 0))
            except (TypeError, ValueError):
                dur = 0.0
            if dur <= 0:
                ok, detalhe = False, "duração nula"
            else:
                detalhe += f" duração={dur:.2f}s"
        checks.append({"check": f"media decodifica: {nome}", "level": "content",
                       "ok": ok, "detail": detalhe})

    # transcrição comparada com referência conhecida: prova objectiva de conteúdo.
    # A referência tem de ser a MESMA que a tool aceitou como válida — senão isto
    # seria um check de conteúdo que não verificou nada.
    from .mediatools import _norm_words
    for s in task.steps:
        if s.tool != "media_transcribe" or not s.ok:
            continue
        ref = str((s.args or {}).get("expect", "") or "").strip()
        if len(_norm_words(ref)) >= 3:
            checks.append({"check": "transcrição bate com a referência dada",
                           "level": "content", "ok": True,
                           "detail": f"referência: {ref[:60]}"})
    return checks


# ---------------------------------------------------------------------------
# Critérios textuais determinísticos de artefacto
# ---------------------------------------------------------------------------
_EXACT_CONTENT = re.compile(
    r"conte[úu]do\s+de\s+([^\s'\"]+)\s+(?:é|e|está)\s+exatamente\s+['\"](.*?)['\"]",
    re.I | re.S)
_CONTENT_INCLUDES = re.compile(
    r"conte[úu]do\s+de\s+([^\s'\"]+)\s+(?:inclui|contém|menciona)\s+(.+)", re.I | re.S)
# Formas que o planner emite para critérios por folha: "X existe e contém ...",
# "X existe e contém exatamente '...'" e "X contém os nomes literais a, b e c".
_FILE_EXISTS_AND_CONTAINS = re.compile(
    r"([^\s'\"]+)\s+existe\s+e\s+cont[ée]m\s+(.+)", re.I | re.S)
_FILE_CONTAINS_NAMES = re.compile(
    r"([^\s'\"]+)\s+cont[ée]m\s+os\s+nomes\s+literais\s+(.+)", re.I | re.S)
_EXACT_QUOTED = re.compile(r"(?:exatamente|exactamente|literalmente)\s+['\"](.*?)['\"]\s*$",
                           re.I | re.S)
_FILE_EXISTS = re.compile(r"ficheiros?\s+([^\n]+?)\s+existem?\b", re.I)
_FILE_TOKEN = re.compile(r"[A-Za-z0-9_.-]+\.[A-Za-z0-9]{1,8}")


def _workspace_text(task, name: str):
    """Lê um ficheiro relativo dentro do working_directory da task."""
    raw = _workspace_bytes(task, name)
    return None if raw is None else raw.decode("utf-8", errors="replace")


def _workspace_bytes(task, name: str):
    """Bytes do ficheiro relativo, confinados ao working_directory."""
    wd_raw = getattr(task, "working_directory", "") or ""
    if not wd_raw:
        return None
    base = os.path.realpath(str(wd_raw))
    rel = (name or "").strip().strip("`'\"")
    if not rel or os.path.isabs(rel) or ".." in rel.split(os.sep):
        return None
    # O caminho A resolve alvos nomeados só pela base em subpastas; o caminho B
    # tem de ler exactamente o mesmo ficheiro, não a raiz do workspace.
    alvo = _localizar_alvo(rel, Path(base), Path(base))
    p = os.path.realpath(str(alvo))
    if os.path.commonpath([base, p]) != base or not os.path.isfile(p):
        return None
    try:
        with open(p, "rb") as fh:
            return fh.read()
    except OSError:
        return None


def deterministic_criterion_value(task, criterion: str, *, artifact_store=None):
    """Avalia critérios textuais simples com prova mecânica inequívoca.

    Devolve True/False quando consegue decidir, None quando o critério é
    ambíguo ou não é deste tipo. Sem working_directory devolve None e deixa o
    caminho normal de evidência decidir. A verificação de conteúdo vive aqui,
    não em `hierarchy`/`verification`, que continuam puros.
    """
    if not getattr(task, "working_directory", ""):
        return None
    text = (criterion or "").strip()
    m = _EXACT_CONTENT.search(text)
    if m:
        content = _workspace_text(task, m.group(1))
        return content is not None and content.strip() == m.group(2).strip()
    m = _FILE_EXISTS_AND_CONTAINS.search(text)
    if m:
        content = _workspace_text(task, m.group(1))
        if content is None:
            return False
        resto = m.group(2).strip()
        # "exactamente"/"literalmente" NUNCA desce para inclusão: se a parte
        # citada não fecha no fim, o critério não é decidível como exato.
        if re.search(r"\b(?:exatamente|exactamente|literalmente)\b", resto, re.I):
            exato = _EXACT_QUOTED.search(resto)
            return bool(exato) and content.strip() == exato.group(1).strip()
        nomes = re.match(r"(?:os\s+)?nomes\s+literais\s+(.+)", resto, re.I | re.S)
        if nomes:
            ficheiros = _FILE_TOKEN.findall(nomes.group(1))
            return bool(ficheiros) and all(nome in content for nome in ficheiros)
        literal = resto.strip("`'\"")
        return bool(literal) and literal in content
    m = _FILE_CONTAINS_NAMES.search(text)
    if m:
        content = _workspace_text(task, m.group(1))
        if content is None:
            return False
        nomes = _FILE_TOKEN.findall(m.group(2))
        return bool(nomes) and all(nome in content for nome in nomes)
    m = _CONTENT_INCLUDES.search(text)
    if m:
        content = _workspace_text(task, m.group(1))
        if content is None:
            return False
        names = _FILE_TOKEN.findall(m.group(2))
        return bool(names) and all(name in content for name in names)
    m = _FILE_EXISTS.search(text)
    if m:
        names = _FILE_TOKEN.findall(m.group(1))
        if names:
            return all(_workspace_text(task, name) is not None for name in names)
        name = m.group(1).strip().strip("`'\"")
        return _workspace_text(task, name) is not None
    return None


def artifact_content_evidence(task, artifact_store):
    """Segundo caminho determinístico para critérios de conteúdo.

    O primeiro caminho é o check `conteudo:<target>#<rule>` produzido por
    `content_checks`, que lê o workspace. Este caminho lê a cópia imutável
    registada no ArtifactStore e aplica a MESMA regra com a mesma função
    determinística. Só emite evidência quando o SHA do artefacto coincide com
    o `ref` do check; uma versão diferente não conta como segundo caminho.
    Devolve dicts no contrato de evidência de verification, sem importar
    verification (evita ciclo).
    """
    from .executive import content_obligations, content_rule_result
    if artifact_store is None or not hasattr(artifact_store, "path_of"):
        return []
    request = getattr(task, "request", "") or ""
    checks = ((getattr(task, "validation", None) or {}).get("checks") or [])
    out = []
    for ob in content_obligations(request):
        target, rule = ob["target"], ob["rule"]
        check = next((c for c in checks
                      if isinstance(c, dict)
                      and c.get("check") == f"conteudo:{target}#{rule}"
                      and c.get("ok") is True), None)
        if check is None:
            continue
        ref_sha = str(check.get("ref") or "")
        if not ref_sha:
            continue
        artifact = None
        for aid in reversed(list(getattr(task, "artifact_ids", None) or [])):
            candidate = artifact_store.get(aid) if artifact_store is not None else None
            if candidate is not None and getattr(candidate, "name", "") == target:
                artifact = candidate
                break
        if artifact is None or not artifact.sha256.startswith(ref_sha):
            continue
        # Identidade da task: uma cópia de outra execução não serve.
        art_task = getattr(artifact, "task_id", "")
        if art_task and art_task != getattr(task, "id", ""):
            continue
        # TOCTOU: o workspace tem de continuar na mesma versão que o check A.
        current = _workspace_bytes(task, target)
        if current is None or not hashlib.sha256(current).hexdigest().startswith(ref_sha):
            continue
        try:
            path = artifact_store.path_of(artifact.id)
            if path is None:
                continue
            raw = path.read_bytes()
            # A cópia selada também tem de corresponder ao SHA registado.
            if not hashlib.sha256(raw).hexdigest().startswith(ref_sha):
                continue
            # Recheck depois de abrir/ler a cópia: um escritor que altere o
            # workspace durante path_of/read não pode deixar passar o caminho B.
            after = _workspace_bytes(task, target)
            if after is None or not hashlib.sha256(after).hexdigest().startswith(ref_sha):
                continue
            text = raw.decode("utf-8", errors="replace")
            ok, detail = content_rule_result(rule, text, target)
        except (OSError, ValueError):
            continue
        if ok is None:
            continue
        out.append({
            "method": "DETERMINISTIC",
            "origin": f"artifact-conteudo:{target}#{rule}",
            "independence": "SEPARATE",
            "ok": bool(ok),
            "detail": f"artifact-store {artifact.id} sha={ref_sha[:12]} {detail}"[:300],
            "ref": artifact.id,
            "observed_at": time.time(),
            "verifier": "artifact-store",
        })
    return out

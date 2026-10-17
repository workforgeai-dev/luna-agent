"""Verificação COMPORTAMENTAL independente de código produzido pela task
(bench opevo: code_feature). Prova que o comportamento pedido acontece, não
que o ficheiro compila nem que um teste escrito pelo próprio agente passa.

Âmbito desta fase: UMA classe fechada, «classe A» — adicionar/definir uma
função nova cujo corpo é uma expressão aritmética simples sobre os argumentos:
«adiciona uma função subtract(a, b) a calc.py que devolve a - b». Qualquer
outra coisa (vários ficheiros, várias funções, expressão não aritmética, nomes
livres fora dos argumentos, outra obrigação no pedido) dá [] e a task mantém as
guardas de sempre (INCOMPLETE) — um verificador que concluísse por omissão
seria uma falsa conclusão.

A `leak_py` NÃO é suportada aqui: «corrige a fuga de memória sem mudar o
resultado de get()» tem uma obrigação (não haver fuga) que não se representa em
forma fechada a partir do pedido sem adivinhar o interno do módulo. Fica NONE,
documentado nas NOTAS.

Duas metades, como `edit_qa`:
- `behavior_obligations` INTERPRETA o pedido (texto -> especificação), sem
  executar nada.
- a PROVA (`build_probe`/`interpret_probe`) é um script DETERMINÍSTICO gerado a
  partir da especificação, corrido por `validation.behavior_checks` numa CÓPIA
  descartável do workspace, dentro do mesmo sandbox do pytest (bwrap, rede
  cortada, sem IPC do host). O veredicto sai de um JSON numa linha marcada; uma
  falha do mecanismo (timeout, crash, import impossível) nunca é TRUE.

Regex lineares (invariante 2026-10-13): repetições limitadas, classes sem
sobreposição em repetição aninhada."""
from __future__ import annotations

import ast
import hmac
import json
import math
import re

# argumento: identificador Python simples
_ID = r"[A-Za-z_][A-Za-z0-9_]{0,40}"
# assinatura func(a, b, c) — até 6 argumentos nomeados, sem defaults nem *args
_ARGS = rf"{_ID}(?:\s*,\s*{_ID}){{0,5}}"
_FUNC = re.compile(rf"\b(?P<func>{_ID})\s*\(\s*(?P<args>{_ARGS})?\s*\)")
_DEVOLVE = (r"(?:que\s+(?:devolv[ae]|retorn[ae]|d[áa])|cujo\s+resultado\s+[ée]|"
            r"that\s+returns?|returning|->)")
_ACAO = (r"(?:adiciona|adicione|acrescenta|acrescente|cria|crie|define|defina|"
         r"escreve|escreva|add|create|define|write)")
# «adiciona uma função FUNC(args) [a/em FICHEIRO] que devolve EXPR»
_CLASSE_A = re.compile(
    rf"\b{_ACAO}\b(?P<meio>.{{0,80}}?)\b(?P<func>{_ID})\s*\(\s*(?P<args>{_ARGS})?\s*\)"
    rf"(?P<meio2>.{{0,80}}?)\s+{_DEVOLVE}\s+(?P<expr>.{{1,120}}?)\s*$", re.I | re.S)

# operadores aritméticos binários/unários seguros
_BINOP = {ast.Add: lambda a, b: a + b, ast.Sub: lambda a, b: a - b,
          ast.Mult: lambda a, b: a * b, ast.FloorDiv: lambda a, b: a // b,
          ast.Mod: lambda a, b: a % b, ast.Pow: lambda a, b: a ** b}
_UNARY = {ast.UAdd: lambda a: +a, ast.USub: lambda a: -a}


def _compila_expr(expr: str, args: tuple[str, ...]):
    """Uma função Python a partir de EXPR, só se EXPR for aritmética fechada
    sobre EXATAMENTE os argumentos nomeados (sem chamadas, sem nomes livres,
    sem atributos). Devolve callable(*valores) ou None."""
    try:
        no = ast.parse(expr.strip(), mode="eval").body
    except SyntaxError:
        return None
    usados: set[str] = set()

    def ok(n) -> bool:
        if isinstance(n, ast.BinOp):
            if type(n.op) not in _BINOP:
                return False
            # `**` é o único operador com crescimento super-polinomial e o único
            # que produz `complex` (base negativa, expoente fracionário). O
            # esperado é calculado AQUI, no processo pai não-sandboxed, a partir
            # do TEXTO do pedido: sem este limite, `n ** n ** n` pendura o agente
            # e `n ** 0.5` rebenta o verificador. Só expoente literal inteiro
            # pequeno e não-negativo (base real, expoente >=0 -> resultado real).
            if isinstance(n.op, ast.Pow):
                r = n.right
                if not (isinstance(r, ast.Constant) and isinstance(r.value, int)
                        and not isinstance(r.value, bool) and 0 <= r.value <= 8):
                    return False
            return ok(n.left) and ok(n.right)
        if isinstance(n, ast.UnaryOp):
            return type(n.op) in _UNARY and ok(n.operand)
        if isinstance(n, ast.Name):
            if n.id not in args:
                return False
            usados.add(n.id)
            return True
        if isinstance(n, ast.Constant):
            return isinstance(n.value, (int, float)) and not isinstance(n.value, bool)
        return False

    if not ok(no) or not usados:
        return None

    def ev(n, vals: dict):
        if isinstance(n, ast.BinOp):
            return _BINOP[type(n.op)](ev(n.left, vals), ev(n.right, vals))
        if isinstance(n, ast.UnaryOp):
            return _UNARY[type(n.op)](ev(n.operand, vals))
        if isinstance(n, ast.Name):
            return vals[n.id]
        return n.value

    return lambda *vs: ev(no, dict(zip(args, vs)))


# amostras fixas por nº de argumentos: valores distintos, escolhidos para que
# duas operações diferentes (a-b vs a+b) divirjam em pelo menos uma amostra
_AMOSTRAS = {
    1: [(5,), (0,), (-3,), (7,)],
    2: [(5, 3), (10, 4), (0, 2), (-2, 6), (8, 8)],
    3: [(5, 3, 2), (10, 4, 1), (0, 2, 7), (-2, 6, 3)],
}


def behavior_obligations(texto: str) -> list[dict]:
    """A verificação comportamental pedida, em forma fechada, ou []. Uma só,
    sobre um só ficheiro .py nomeado, pedido inteiro = essa obrigação."""
    from .executive import named_files
    texto = (texto or "").strip()
    ficheiros = named_files(texto)
    # só módulos top-level: o probe põe a RAIZ da cópia no sys.path e importa
    # `nome` sem pacote; um alvo em subpasta (`sub/calc.py`) nunca importaria e
    # daria sempre NONE — não se declara uma obrigação que não se sabe provar
    pys = [f for f in ficheiros if f.rsplit(".", 1)[-1].lower() == "py" and "/" not in f]
    if len(ficheiros) != 1 or len(pys) != 1:
        return []
    alvo = pys[0]
    if not re.search(rf"(?<![\w./~\\-]){re.escape(alvo)}", texto):
        return []
    achados = []
    for m in _CLASSE_A.finditer(texto):
        # nem o «meio» nem o «meio2» podem conter outra assinatura de função
        # (duas funções = fora da forma fechada)
        if _FUNC.search(m.group("meio") or "") or _FUNC.search(m.group("meio2") or ""):
            continue
        func = m.group("func")
        args = tuple(a.strip() for a in (m.group("args") or "").split(",") if a.strip())
        fn = _compila_expr(m.group("expr"), args)
        if not args or fn is None or len(args) not in _AMOSTRAS:
            continue
        esperado = []
        for vs in _AMOSTRAS[len(args)]:
            try:
                val = fn(*vs)
            except (ArithmeticError, ValueError, OverflowError):
                esperado = None
                break
            # só int/float finito é resultado provável e serializável: nada de
            # complex, NaN ou inf (protege build_probe/json.dumps a jusante)
            if (isinstance(val, bool) or not isinstance(val, (int, float))
                    or (isinstance(val, float) and not math.isfinite(val))):
                esperado = None
                break
            esperado.append([list(vs), val])
        if not esperado:
            continue
        achados.append({"op": "func_returns", "target": alvo, "func": func,
                        "args": list(args), "expr": m.group("expr").strip(),
                        "samples": esperado, "span": m.span()})
    if len(achados) != 1:
        return []
    ob = achados[0]
    # negação antes da ação -> sem obrigação
    if re.search(r"\b(?:n[ãa]o|nunca|jamais|sem|don'?t|do\s+not|never)\b[^.?!\n]{0,40}$",
                 texto[:ob["span"][0]], re.I):
        return []
    return [ob]


def describe(ob: dict) -> str:
    return f"função {ob['func']}({', '.join(ob['args'])}) em {ob['target']} devolve {ob['expr']}"


# --------------------------------------------------------------------------- prova

_MARCA = "<<<LUNA-BEHAVIOR>>>"


def public_defs(fonte: bytes | str) -> list[str]:
    """Nomes de funções top-level (não `_privadas`) de um módulo, por AST, SEM
    executar. Para a preservação: o que existia antes tem de continuar a
    importar-se. Fonte ilegível -> []."""
    try:
        txt = fonte.decode("utf-8") if isinstance(fonte, bytes) else fonte
        arvore = ast.parse(txt)
    except (SyntaxError, UnicodeDecodeError):
        return []
    return [n.name for n in arvore.body
            if isinstance(n, ast.FunctionDef) and not n.name.startswith("_")]


def build_probe(ob: dict, preserve: list[str], marca: str, segredo: str) -> tuple[str, str]:
    """`(fonte, segredo_json)`: script Python DETERMINÍSTICO que importa o
    módulo alvo e verifica a especificação, e o ficheiro `segredo` (nome
    relativo na cópia) com a marca da corrida e os valores esperados,
    calculados por `_compila_expr` no processo pai (independente do código sob
    teste). Escreve UMA linha marcada com o veredicto em JSON.

    Dois processos (revisão 2026-10-17: no desenho de um só processo o módulo
    forjava TRUE sem saber a spec, com um valor cujo `__ne__` devolve False ou
    com `import __main__; __main__.emit('true', ...)`):
    - o PAI nunca importa código da cópia (lançado com `python3 -I`: a dir da
      cópia não entra no `sys.path`), fica não-dumpable (`PR_SET_DUMPABLE=0`:
      `/proc/<pai>/fd` e `/mem` fechados ao filho, medido no bwrap) e faz fork
      ANTES de ler o segredo; só depois de o ler e apagar do disco deixa o
      filho avançar. A marca e os esperados nunca estão na memória do filho;
    - o FILHO (stdin/stdout/stderr -> /dev/null; os fds herdados não levam
      segredo nenhum) importa o alvo e só RELATA, por um pipe, o tipo e o valor de cada
      resultado. O pai decide: TRUE só com todos os valores int/float de tipo
      EXATO iguais aos esperados; tipo não verificável -> NONE.
    O init do bwrap (pid 1) segura o stdout real e o filho alcança-o por
    `/proc/1/fd/1` para ESCREVER E LER (sec-review 2026-10-17: um neto roubava
    a linha do pai do pipe e reescrevia-a com `"v": "true"`, 8/10 TRUE em
    código errado). Por isso a marca da corrida nunca sai do pai: cada linha
    leva o HMAC-SHA256 do corpo com a marca por chave. Uma linha roubada só
    pode ser apagada (-> NONE), não convertida noutro veredicto.

    Limite inerente (não é forja): código que devolve os valores certos nas
    amostras é indistinguível de código correto nessas amostras; um módulo
    adversarial que conheça a spec pode sempre fazê-lo."""
    modulo = ob["target"].rsplit("/", 1)[-1][:-3]      # calc.py -> calc
    publico = {"mod": modulo, "func": ob["func"], "args": [a for a, _ in ob["samples"]],
               "preserve": [p for p in preserve if p != ob["func"]], "sec": segredo}
    return (
        "import ctypes, hmac, importlib, json, os, re, signal, sys\n"
        f"P = json.loads({json.dumps(json.dumps(publico))})\n"
        "_here = os.path.dirname(os.path.abspath(__file__))\n"
        "_libc = ctypes.CDLL(None, use_errno=True)\n"
        "if _libc.prctl(4, 0, 0, 0, 0) != 0 or _libc.prctl(3, 0, 0, 0, 0) != 0:\n"
        "    os.write(2, b'probe: PR_SET_DUMPABLE falhou\\n')\n"
        "    os._exit(3)\n"                             # sem marca -> NONE
        "\n"
        "def relato():\n"                               # FILHO: só relata, não decide
        "    sys.path.insert(0, _here)\n"
        "    try:\n"
        "        m = importlib.import_module(P['mod'])\n"
        "    except BaseException as e:\n"
        "        return {'stage': 'import', 'why': type(e).__name__}\n"
        "    f = getattr(m, P['func'], None)\n"
        "    if f is None:\n"
        "        return {'stage': 'nofunc'}\n"
        "    if not callable(f):\n"
        "        return {'stage': 'notcallable'}\n"
        "    for name in P['preserve']:\n"
        "        if not hasattr(m, name):\n"
        "            return {'stage': 'missing', 'name': name}\n"
        "    out = []\n"
        "    for args in P['args']:\n"
        "        try:\n"
        "            got = f(*args)\n"
        "        except BaseException as e:\n"
        "            out.append(['exc', type(e).__name__])\n"
        "            continue\n"
        "        out.append(['v', got] if type(got) in (int, float) else ['type', type(got).__name__])\n"
        "    return {'stage': 'results', 'results': out}\n"
        "\n"
        "r, w = os.pipe()\n"
        "g_r, g_w = os.pipe()\n"
        "pid = os.fork()\n"
        "if pid == 0:\n"
        "    try:\n"
        "        dn = os.open(os.devnull, os.O_RDWR)\n"
        "        for fd in (0, 1, 2):\n"
        "            os.dup2(dn, fd)\n"
        "        if os.read(g_r, 1) != b'g':\n"            # espera o pai ler e apagar o segredo
        "            os._exit(0)\n"
        "        os.close(g_r)\n"
        "        rel = relato()\n"
        "        os.write(w, json.dumps(rel).encode())\n"
        "    finally:\n"
        "        os._exit(0)\n"
        "\n"
        "os.close(w)\n"                                 # PAI
        "os.close(g_r)\n"
        "try:\n"
        "    with open(os.path.join(_here, P['sec']), 'rb') as fh:\n"
        "        S = json.loads(fh.read())\n"
        "    os.remove(os.path.join(_here, P['sec']))\n"
        "except Exception:\n"
        "    os.write(2, b'probe: segredo ilegivel\\n')\n"
        "    os._exit(4)\n"
        "MARCA, ESPERADOS = S['marca'], S['esperados']\n"
        "del S\n"
        "\n"
        "def emit(v, why):\n"
        "    c = json.dumps({'v': v, 'why': why})\n"
        "    t = hmac.new(MARCA.encode(), c.encode(), 'sha256').hexdigest()\n"
        f"    os.write(1, ({_MARCA!r} + t + c + chr(10)).encode())\n"
        "    os._exit(0)\n"
        "\n"
        "def nome(x):\n"
        "    return x if isinstance(x, str) and re.fullmatch(r'[A-Za-z_][\\w.]{0,59}', x) else '?'\n"
        "\n"
        "os.write(g_w, b'g')\n"
        "os.close(g_w)\n"
        "buf = b''\n"
        "while len(buf) <= 1 << 20:\n"
        "    c = os.read(r, 65536)\n"
        "    if not c:\n"
        "        break\n"
        "    buf += c\n"
        "try:\n"
        "    os.kill(pid, signal.SIGKILL)\n"
        "except OSError:\n"
        "    pass\n"
        "try:\n"
        "    rel = json.loads(buf)\n"
        "except Exception:\n"
        "    emit('none', 'relato do processo de teste ilegível ou ausente')\n"
        "st = rel.get('stage') if isinstance(rel, dict) else None\n"
        "F = P['func']\n"
        "if st == 'import':\n"
        "    emit('none', 'módulo não importa: %s' % nome(rel.get('why')))\n"
        "if st == 'nofunc':\n"
        "    emit('false', 'função %s não existe no módulo' % F)\n"
        "if st == 'notcallable':\n"
        "    emit('false', '%s não é chamável' % F)\n"
        "if st == 'missing':\n"
        "    n = rel.get('name')\n"
        "    emit('false', 'símbolo pré-existente %s desapareceu' % (n if n in P['preserve'] else '?'))\n"
        "res = rel.get('results') if st == 'results' else None\n"
        "if not isinstance(res, list) or len(res) != len(ESPERADOS):\n"
        "    emit('none', 'relato do processo de teste inválido')\n"
        "for args, esperado, item in zip(P['args'], ESPERADOS, res):\n"
        "    if not (isinstance(item, list) and len(item) == 2):\n"
        "        emit('none', 'relato do processo de teste inválido')\n"
        "    tag, val = item\n"
        "    if tag == 'exc':\n"
        "        emit('false', '%s%r levantou %s' % (F, tuple(args), nome(val)))\n"
        "    if tag != 'v' or type(val) not in (int, float):\n"
        "        emit('none', '%s%r devolveu um valor de tipo não verificável (%s)'\n"
        "             % (F, tuple(args), nome(val) if tag == 'type' else '?'))\n"
        "    if type(val) is not type(esperado) or val != esperado:\n"
        "        emit('false', '%s%r devolveu %r, esperado %r' % (F, tuple(args), val, esperado))\n"
        "emit('true', '%d amostras conferem' % len(ESPERADOS))\n"
    ), json.dumps({"marca": marca, "esperados": [e for _, e in ob["samples"]]})


def _assinada(linha: str, marca: str) -> str | None:
    """O corpo JSON de uma linha `_MARCA + HMAC(marca, corpo) + corpo`, ou None."""
    if not linha.startswith(_MARCA):
        return None
    t, c = linha[len(_MARCA):len(_MARCA) + 64], linha[len(_MARCA) + 64:]
    ok = hmac.compare_digest(t, hmac.new(marca.encode(), c.encode(), "sha256").hexdigest())
    return c if ok else None


def interpret_probe(rc: int, out: str, marca: str = _MARCA) -> tuple:
    """(True|False|None, detalhe) a partir do rc e da saída do probe.
    Veredicto só de EXATAMENTE uma linha com HMAC válido para a marca da
    corrida; sem ela (crash, timeout, rc!=0, linha roubada) ou com mais do que
    uma (forja) -> NONE: uma falha do mecanismo e uma saída ambígua nunca são
    prova de comportamento correto nem errado."""
    linhas = [c for l in (out or "").splitlines() if (c := _assinada(l, marca)) is not None]
    if len(linhas) != 1:
        if not linhas:
            motivo = "probe sem veredicto" + (f" (rc={rc})" if rc not in (0, None) else "")
            return None, motivo + ((": " + out.strip()[-160:]) if out and out.strip() else "")
        return None, f"veredicto ambíguo: {len(linhas)} marcas (possível forja)"
    try:
        d = json.loads(linhas[0])
    except json.JSONDecodeError:
        return None, "veredicto do probe ilegível"
    return {"true": True, "false": False}.get(d.get("v")), d.get("why", "")[:200]

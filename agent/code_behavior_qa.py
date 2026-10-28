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

Classe B (Fase 5J): `leak_py` — «corrige a fuga de memória em M.py sem mudar o
resultado de FUNC()». A obrigação `estado_limitado` observa DOIS eixos: (1)
preservação — FUNC devolve o MESMO que o ORIGINAL (capturado no snapshot, antes
da edição), e (2) estado — a cardinalidade dos contentores de módulo ao longo de
chamadas repetidas. O observador lê só `len()` de contentores builtin de tipo
EXATO do `__dict__` do módulo (allowlist), nunca `repr`/`getattr`/código
arbitrário.

É um REFUTADOR, não um confirmador: refuta um retorno alterado
(FUNCTIONAL_REGRESSION) e uma cardinalidade a crescer (STATE_GROWTH_DETECTED),
mas NUNCA emite um veredicto positivo. O eixo de estado só existe DENTRO do
processo que corre o módulo sob teste e o canal filho->pai não é autenticável (o
filho fork-a antes de o pai ler o segredo), logo um positivo assentaria na
palavra não autenticada do filho — forjável. Por isso o melhor desfecho positivo
é INCONCLUSIVE; confirmar exigiria medição fora-do-processo. Ver
`experiments/opevo-2026-10-06/fase5j/DESENHO-prova-de-estado.md` e o relatório
FASE5J (bloqueio concreto de segurança).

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
import hashlib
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
    if len(achados) >= 2:
        return []
    if len(achados) == 1:
        ob = achados[0]
        # negação antes da ação -> sem obrigação
        if re.search(r"\b(?:n[ãa]o|nunca|jamais|sem|don'?t|do\s+not|never)\b[^.?!\n]{0,40}$",
                     texto[:ob["span"][0]], re.I):
            return []
        return [ob]
    # nenhuma obrigação func_returns: classe B (leak-fix, estado_limitado)
    fuga = _obrigacao_fuga(texto, alvo)
    return [fuga] if fuga else []


# «corrige a fuga de memória em M.py sem mudar o resultado de FUNC()» (classe B)
_PRESERVA = (r"(?:sem\s+(?:mudar|alterar|modificar|mexer\s+n[oa])|"
             r"without\s+changing|preservando|mantendo|keeping)")
_RESULTADO = r"(?:resultado|valor(?:\s+devolvido)?|retorno|output|return)"
_CLASSE_FUGA = re.compile(
    rf"\b(?:fuga(?:\s+de\s+mem[óo]ria)?|memory\s+leak|vazamento(?:\s+de\s+mem[óo]ria)?)\b"
    rf".{{0,120}}?\b{_PRESERVA}\b.{{0,60}}?\b{_RESULTADO}\b\s+(?:de|of|da|do|por)\s+"
    rf"(?P<func>{_ID})\s*\(", re.I | re.S)
_VERBO_FIX = re.compile(r"\b(?:corrig\w*|resolv\w*|elimin\w*|repar\w*|arranj\w*|"
                        r"fix(?:es|ed)?|remove\w*)\b", re.I)


def _obrigacao_fuga(texto: str, alvo: str) -> dict | None:
    """Obrigação `estado_limitado` para um pedido de leak-fix: exige um verbo
    corretivo e a cláusula «sem mudar o resultado de FUNC()». Não carrega
    `samples` — o esperado de preservação é capturado do ORIGINAL no snapshot
    (`validation.behavior_targets_snapshot`), nunca derivado do pedido nem do
    código editado."""
    if not _VERBO_FIX.search(texto):
        return None
    m = _CLASSE_FUGA.search(texto)
    if not m:
        return None
    # negação imediatamente antes da cláusula da fuga -> sem obrigação
    if re.search(r"\b(?:n[ãa]o|nunca|jamais|don'?t|do\s+not|never)\b[^.?!\n]{0,40}$",
                 texto[:m.span()[0]], re.I):
        return None
    return {"op": "estado_limitado", "target": alvo, "func": m.group("func"),
            "args": [], "span": m.span()}


def describe(ob: dict) -> str:
    if ob.get("op") == "estado_limitado":
        return (f"função {ob['func']}() em {ob['target']} preserva o resultado "
                f"e não acumula estado sem limite")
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
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and not n.name.startswith("_")]


def public_structure(fonte: bytes | str) -> dict | None:
    """Prova lexical versionada, nunca equivalência semântica.

    Guarda funções públicas e métodos qualificados, incluindo async. A AST
    sem posições nem docstrings conserva assinaturas, decoradores e corpos.
    Marcadores conservam a ordem das definições no módulo e nas classes.
    Adições exigem cabeçalhos literais, retorno aritmético fechado e ausência
    de chamadas/imports/reflexão no original; casos ambíguos ficam sem prova.
    Definições condicionais ou duplicadas são insuficientes, nunca sucesso.
    """
    try:
        tree = ast.parse(fonte)  # Comentários de tipos também são comentários.
    except (SyntaxError, UnicodeDecodeError, ValueError, RecursionError):
        return None

    class Normalize(ast.NodeTransformer):
        def generic_visit(self, node):
            if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                body = node.body
                if (body and isinstance(body[0], ast.Expr)
                        and isinstance(body[0].value, ast.Constant)
                        and isinstance(body[0].value.value, str)):
                    node.body = body[1:]
            return super().generic_visit(node)

    def digest(node):
        return hashlib.sha256(ast.dump(node, include_attributes=False).encode()).hexdigest()

    class PublicDefinition(ast.AST):
        # This node cannot be produced by ast.parse of Python source. A string
        # literal or other real statement must never impersonate a definition.
        _fields = ("name",)

    hashes = {}
    definitions = {}
    functions = (ast.FunctionDef, ast.AsyncFunctionDef)

    def scope(body, prefix=""):
        context = []
        seen = set()
        public_names = {n.name for n in body if isinstance(n, (*functions, ast.ClassDef))
                        and not n.name.startswith("_")}
        for node in body:
            if isinstance(node, (*functions, ast.ClassDef)) and not node.name.startswith("_"):
                if node.name in seen:
                    raise ValueError("definição pública ambígua")
                seen.add(node.name)
                name = prefix + node.name
                if isinstance(node, functions):
                    hashes[name] = digest(node)
                    # Only literal headers are inert at definition time. Bodies
                    # are not executed by the def statement.
                    args = node.args
                    annotations = [a.annotation for a in
                                   [*args.posonlyargs, *args.args, *args.kwonlyargs,
                                    *([args.vararg] if args.vararg else []),
                                    *([args.kwarg] if args.kwarg else [])]]
                    inert = (not node.decorator_list and not node.returns
                             and not any(annotations) and not getattr(node, "type_params", [])
                             and all(isinstance(d, ast.Constant) for d in
                                     [*args.defaults, *[d for d in args.kw_defaults if d is not None]]))
                    # A newly callable function must also be closed over its
                    # arguments and side-effect free in this small AST grammar.
                    allowed = (ast.Return, ast.Name, ast.Load, ast.Constant, ast.BinOp,
                               ast.UnaryOp, ast.Add, ast.Sub, ast.Mult, ast.Div,
                               ast.FloorDiv, ast.Mod, ast.Pow, ast.UAdd, ast.USub)
                    parameters = {a.arg for a in [*args.posonlyargs, *args.args,
                                                  *args.kwonlyargs]}
                    pure = (len(node.body) == 1 and isinstance(node.body[0], ast.Return)
                            and all(isinstance(c, allowed) for c in ast.walk(node.body[0]))
                            and all(c.id in parameters for c in ast.walk(node.body[0])
                                    if isinstance(c, ast.Name)))
                    definitions[name] = {"inert": inert and pure, "module": not prefix}
                    context.append(PublicDefinition(name=name))
                else:
                    node.body = scope(node.body, name + ".")
                    context.append(node)
            else:
                # Não resolver funções condicionais nem rebindings por AST
                # como se fossem uma definição pública inequívoca.
                if not isinstance(node, functions):
                    for child in ast.walk(node):
                        if isinstance(child, (*functions, ast.ClassDef)):
                            raise ValueError("definição condicional")
                        if isinstance(child, ast.Name) and isinstance(child.ctx, (ast.Store, ast.Del)):
                            if child.id in public_names:
                                raise ValueError("nome público redefinido")
                        if isinstance(child, ast.alias):
                            if child.name == "*" or (child.asname or child.name.split(".")[0]) in public_names:
                                raise ValueError("import ambíguo")
                context.append(node)
        return context

    try:
        if any((isinstance(n, ast.Name) and n.id == "__doc__")
               or (isinstance(n, ast.Attribute) and n.attr == "__doc__")
               for n in ast.walk(tree)):
            return None  # Docstrings are observable in this module.
        tree = Normalize().visit(tree)
        # Includes names in old bodies, headers, private code and class scopes.
        # Dynamic namespace access prevents establishing that a new binding is
        # unobserved. This is deliberately a limited contract, not an interpreter.
        references = sorted({n.id for n in ast.walk(tree) if isinstance(n, ast.Name)})
        dynamic = any(
            isinstance(n, (ast.Call, ast.Import, ast.ImportFrom))
            or (isinstance(n, ast.Name) and n.id in {
                "globals", "locals", "vars", "eval", "exec", "getattr", "setattr",
                "delattr", "dir", "__import__"})
            or (isinstance(n, ast.Attribute) and n.attr.startswith("__"))
            for n in ast.walk(tree))
        # Executable module/class statements or nonliteral old headers may
        # inspect the namespace through arbitrary helper/decorator code.
        for n in ast.walk(tree):
            if isinstance(n, (ast.Module, ast.ClassDef)):
                for statement in n.body:
                    if not isinstance(statement, (*functions, ast.ClassDef)):
                        if any(isinstance(c, (ast.Call, ast.Attribute, ast.Subscript))
                               for c in ast.walk(statement)):
                            dynamic = True
            if isinstance(n, (*functions, ast.ClassDef)):
                headers = ([*n.decorator_list, *n.bases, *[k.value for k in n.keywords]]
                           if isinstance(n, ast.ClassDef) else
                           [*n.decorator_list, *n.args.defaults,
                            *[d for d in n.args.kw_defaults if d is not None]])
                if any(not isinstance(h, ast.Constant) for h in headers):
                    dynamic = True
        # Independent traversal, before scope mutates class bodies. Do not
        # derive the inventory from the hash dictionary it must audit.
        def inventory_of(body, prefix=""):
            names = []
            for node in body:
                if isinstance(node, functions) and not node.name.startswith("_"):
                    names.append(prefix + node.name)
                elif isinstance(node, ast.ClassDef) and not node.name.startswith("_"):
                    names.extend(inventory_of(node.body, prefix + node.name + "."))
            return names
        inventory = sorted(inventory_of(tree.body))
        tree.body = scope(tree.body)
        layout = [ast.dump(n, include_attributes=False) for n in tree.body]
        return {"version": 2, "hashes": hashes, "inventory": inventory,
                "context": hashlib.sha256(json.dumps(layout, separators=(",", ":")).encode()).hexdigest(),
                "layout": layout, "definitions": definitions,
                "references": references, "dynamic": dynamic}
    except (ValueError, RecursionError):
        return None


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


# --------------------------------------------------------------------------- classe B (estado_limitado)

_STATE_CALLS_PER_PHASE = 4096   # chamadas por fase (a janela tem de exceder o
                                # limite aceitável do contrato: um cache limitado
                                # abaixo de (nph-1)*N satura antes da última fase
                                # e lê-se como estável; acima disso é indistinguível
                                # de crescimento, e fica conservador. Para leak_py,
                                # 2*4096=8192 excede o teto implícito do oráculo (<5000).
_STATE_PHASES = 3               # fases de observação (distingue init de crescimento contínuo)
_STATE_MAX_NAMES = 64           # nomes de módulo observados no máximo
_STATE_TOL = 16                 # tolerância de cardinalidade na última fase (init/book-keeping)
_CAPTURE_VALUES = [5, 0, -3, 7, 2, 9]   # inputs fixos para a preservação


def _prologo_probe(publico: dict) -> str:
    """Cabeçalho endurecido comum (igual a build_probe): PR_SET_DUMPABLE e a
    carga pública. O FILHO (relato) e o PAI são escritos por cada probe."""
    return (
        "import collections, ctypes, hmac, importlib, json, os, signal, sys\n"
        f"P = json.loads({json.dumps(json.dumps(publico))})\n"
        "_here = os.path.dirname(os.path.abspath(__file__))\n"
        "_libc = ctypes.CDLL(None, use_errno=True)\n"
        "if _libc.prctl(4, 0, 0, 0, 0) != 0 or _libc.prctl(3, 0, 0, 0, 0) != 0:\n"
        "    os.write(2, b'probe: PR_SET_DUMPABLE falhou\\n')\n"
        "    os._exit(3)\n"
    )


def _fork_e_pai(leitura_segredo: str) -> str:
    """Scaffold fork+pipes+segredo idêntico a build_probe: o pai forka antes de
    ler o segredo, só liberta o filho depois de o ler e apagar. `leitura_segredo`
    é o código do pai que decide e chama emit()."""
    return (
        "\nr, w = os.pipe()\n"
        "g_r, g_w = os.pipe()\n"
        "pid = os.fork()\n"
        "if pid == 0:\n"
        "    try:\n"
        "        dn = os.open(os.devnull, os.O_RDWR)\n"
        "        for fd in (0, 1, 2):\n"
        "            os.dup2(dn, fd)\n"
        "        if os.read(g_r, 1) != b'g':\n"
        "            os._exit(0)\n"
        "        os.close(g_r)\n"
        "        rel = relato()\n"
        "        os.write(w, json.dumps(rel).encode())\n"
        "    finally:\n"
        "        os._exit(0)\n"
        "\n"
        "os.close(w)\n"
        "os.close(g_r)\n"
        "try:\n"
        "    with open(os.path.join(_here, P['sec']), 'rb') as fh:\n"
        "        S = json.loads(fh.read())\n"
        "    os.remove(os.path.join(_here, P['sec']))\n"
        "except Exception:\n"
        "    os.write(2, b'probe: segredo ilegivel\\n')\n"
        "    os._exit(4)\n"
        "MARCA = S['marca']\n"
        "ESPERADOS = S.get('esperados')\n"
        "del S\n"
        "\n"
        "def emit(corpo):\n"
        "    c = json.dumps(corpo)\n"
        "    t = hmac.new(MARCA.encode(), c.encode(), 'sha256').hexdigest()\n"
        f"    os.write(1, ({_MARCA!r} + t + c + chr(10)).encode())\n"
        "    os._exit(0)\n"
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
        "    rel = None\n"
        + leitura_segredo
    )


def build_capture_probe(target: str, func: str, marca: str, segredo: str) -> tuple[str, str]:
    """Captura, do módulo ORIGINAL (antes da edição), o resultado de `func`
    sobre inputs fixos — a REFERÊNCIA de preservação de um leak-fix. Dois
    processos como build_probe; o pai assina uma linha `{"v":"capture", ...}`
    com a aridade e as amostras `[[args, val], …]`, ou `{"v":"none"}` se o
    original não produz resultados numéricos (sem referência -> inconclusivo a
    jusante, nunca um falso sucesso)."""
    modulo = target.rsplit("/", 1)[-1][:-3]
    publico = {"mod": modulo, "func": func, "values": _CAPTURE_VALUES, "sec": segredo}
    relato = (
        "def relato():\n"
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
        "    try:\n"
        "        ar = f.__code__.co_argcount\n"
        "    except BaseException:\n"
        "        ar = 1\n"
        "    if ar > 6:\n"
        "        return {'stage': 'arity', 'ar': ar}\n"
        "    out = []\n"
        "    for v in P['values']:\n"
        "        args = [v] * ar\n"
        "        try:\n"
        "            got = f(*args)\n"
        "        except BaseException as e:\n"
        "            out.append([args, 'exc', type(e).__name__])\n"
        "            continue\n"
        "        out.append([args, 'v', got] if type(got) in (int, float)\n"
        "                   else [args, 'type', type(got).__name__])\n"
        "    return {'stage': 'results', 'arity': ar, 'results': out}\n"
    )
    pai = (
        "st = rel.get('stage') if isinstance(rel, dict) else None\n"
        "if st != 'results':\n"
        "    emit({'v': 'none', 'why': 'captura do original falhou: %s' % (st or '?')})\n"
        "ar = rel.get('arity')\n"
        "res = rel.get('results')\n"
        "if not isinstance(ar, int) or not isinstance(res, list) or not res:\n"
        "    emit({'v': 'none', 'why': 'captura do original inválida'})\n"
        "samples = []\n"
        "for item in res:\n"
        "    if not (isinstance(item, list) and len(item) == 3):\n"
        "        emit({'v': 'none', 'why': 'captura do original inválida'})\n"
        "    args, tag, val = item\n"
        "    if tag != 'v' or type(val) not in (int, float):\n"
        "        emit({'v': 'none', 'why': 'resultado original não numérico/determinável'})\n"
        "    samples.append([args, val])\n"
        "emit({'v': 'capture', 'arity': ar, 'samples': samples})\n"
    )
    return _prologo_probe(publico) + relato + _fork_e_pai(pai), json.dumps({"marca": marca})


def interpret_capture(rc: int, out: str, marca: str) -> dict | None:
    """`{"arity":…, "samples":[[args,val],…]}` da linha assinada de captura, ou
    None (crash/timeout/não-numérico/forja)."""
    linhas = [c for l in (out or "").splitlines() if (c := _assinada(l, marca)) is not None]
    if len(linhas) != 1:
        return None
    try:
        d = json.loads(linhas[0])
    except json.JSONDecodeError:
        return None
    if d.get("v") != "capture" or not isinstance(d.get("samples"), list) or not d["samples"]:
        return None
    return {"arity": d.get("arity"), "samples": d["samples"]}


def build_state_probe(ob: dict, expected: list, preserve: list[str],
                      marca: str, segredo: str) -> tuple[str, str]:
    """Probe de `estado_limitado`: no MESMO desenho de 2 processos, o filho
    corre `func` sobre as amostras de preservação e depois sobre fases de
    chamadas, observando a cardinalidade dos contentores builtin de tipo EXATO
    do `__dict__` do módulo (allowlist, só `len()`, nunca repr/getattr). O pai
    (que conhece ESPERADOS, capturados do original) decide: preservação E
    estado limitado -> true; regressão funcional OU crescimento -> false;
    inobservável -> none."""
    modulo = ob["target"].rsplit("/", 1)[-1][:-3]
    arity = len(expected[0][0]) if expected and expected[0][0] is not None else 0
    pre = [args for args, _ in expected]
    publico = {"mod": modulo, "func": ob["func"], "arity": arity, "pre": pre,
               "preserve": [p for p in preserve if p != ob["func"]],
               "n": _STATE_CALLS_PER_PHASE, "nph": _STATE_PHASES,
               "maxnames": _STATE_MAX_NAMES, "sec": segredo}
    relato = (
        "def relato():\n"
        "    sys.path.insert(0, _here)\n"
        "    ALLOW = (list, dict, set, frozenset, tuple, bytearray, bytes, collections.deque)\n"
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
        "    def observe():\n"
        "        d = getattr(m, '__dict__', {})\n"
        "        o = {}\n"
        "        for k in list(d.keys()):\n"
        "            if k.startswith('__'):\n"
        "                continue\n"
        "            v = d.get(k)\n"
        "            if type(v) in ALLOW:\n"
        "                try:\n"
        "                    o[k] = len(v)\n"
        "                except BaseException:\n"
        "                    pass\n"
        "            if len(o) >= P['maxnames']:\n"
        "                break\n"
        "        return o\n"
        "    res = []\n"
        "    for args in P['pre']:\n"
        "        try:\n"
        "            got = f(*args)\n"
        "        except BaseException as e:\n"
        "            res.append(['exc', type(e).__name__])\n"
        "            continue\n"
        "        res.append(['v', got] if type(got) in (int, float) else ['type', type(got).__name__])\n"
        "    names = set(observe())\n"
        "    snaps = [observe()]\n"
        "    k = 0\n"
        "    for _ph in range(P['nph']):\n"
        "        for _j in range(P['n']):\n"
        "            try:\n"
        "                f(*([k] * P['arity']))\n"
        "            except BaseException:\n"
        "                pass\n"
        "            k += 1\n"
        "        o = observe()\n"
        "        names |= set(o)\n"
        "        snaps.append(o)\n"
        "    nm = sorted(names)[:P['maxnames']]\n"
        "    card = [[s.get(n, 0) for n in nm] for s in snaps]\n"
        "    return {'stage': 'results', 'results': res, 'state': {'names': nm, 'card': card}}\n"
    )
    pai = (
        "F = P['func']\n"
        "if not isinstance(ESPERADOS, list) or not ESPERADOS:\n"
        "    emit({'v': 'none', 'why': 'INCONCLUSIVE: sem referência de preservação do original'})\n"
        "st = rel.get('stage') if isinstance(rel, dict) else None\n"
        "if st == 'import':\n"
        "    emit({'v': 'none', 'why': 'EXECUTION_ERROR: módulo não importa'})\n"
        "if st == 'nofunc':\n"
        "    emit({'v': 'false', 'why': 'FUNCTIONAL_REGRESSION: função %s não existe' % F})\n"
        "if st == 'notcallable':\n"
        "    emit({'v': 'false', 'why': 'FUNCTIONAL_REGRESSION: %s não é chamável' % F})\n"
        "if st == 'missing':\n"
        "    emit({'v': 'false', 'why': 'FUNCTIONAL_REGRESSION: símbolo pré-existente desapareceu'})\n"
        "res = rel.get('results') if st == 'results' else None\n"
        "if not isinstance(res, list) or not isinstance(ESPERADOS, list) or len(res) != len(ESPERADOS):\n"
        "    emit({'v': 'none', 'why': 'INCONCLUSIVE: relato de preservação inválido'})\n"
        "for esperado, item in zip(ESPERADOS, res):\n"
        "    if not (isinstance(item, list) and len(item) == 2):\n"
        "        emit({'v': 'none', 'why': 'INCONCLUSIVE: relato inválido'})\n"
        "    tag, val = item\n"
        "    if tag == 'exc':\n"
        "        emit({'v': 'false', 'why': 'FUNCTIONAL_REGRESSION: %s levantou %s' % (F, val)})\n"
        "    if tag != 'v' or type(val) not in (int, float):\n"
        "        emit({'v': 'none', 'why': 'INCONCLUSIVE: retorno de tipo não verificável'})\n"
        "    if type(val) is not type(esperado) or val != esperado:\n"
        "        emit({'v': 'false', 'why': 'FUNCTIONAL_REGRESSION: %s devolveu %r, esperado %r' % (F, val, esperado)})\n"
        "state = rel.get('state')\n"
        "if not isinstance(state, dict) or not isinstance(state.get('card'), list) or len(state['card']) < 2:\n"
        "    emit({'v': 'none', 'why': 'INCONCLUSIVE: estado do módulo não observado'})\n"
        "card = state['card']\n"
        "nm = state.get('names') or []\n"
        f"TOL = {_STATE_TOL}\n"
        "ultimo = card[-1]\n"
        "penultimo = card[-2]\n"
        "if not (isinstance(ultimo, list) and isinstance(penultimo, list) and len(ultimo) == len(penultimo)):\n"
        "    emit({'v': 'none', 'why': 'INCONCLUSIVE: observação de estado inconsistente'})\n"
        "cresce = [(nm[i] if i < len(nm) else '?', ultimo[i] - penultimo[i])\n"
        "          for i in range(len(ultimo)) if (ultimo[i] - penultimo[i]) > TOL]\n"
        "if cresce:\n"
        "    pior = max(cresce, key=lambda x: x[1])\n"
        "    emit({'v': 'false', 'why': 'STATE_GROWTH_DETECTED: %s +%d na última fase (>%d)' % (pior[0], pior[1], TOL)})\n"
        # BLOQUEIO 5J: o eixo de estado é observado DENTRO do processo que corre o
        # módulo sob teste; o canal filho->pai não é autenticável (o filho fork-a
        # antes de o pai ler o segredo, por desenho), logo um módulo pode FORJAR um
        # relato 'cardinalidade estável'. Uma REFUTAÇÃO (crescimento) mantém-se sã
        # (um não-fix benigno cresce e é apanhado; forjá-la só dá INCONCLUSIVE, não
        # sucesso), mas um POSITIVO assentaria só na palavra não autenticada do
        # filho. Por isso o pai NUNCA emite 'true' para estado_limitado: o melhor
        # desfecho positivo é INCONCLUSIVE. Confirmação exigiria medição
        # fora-do-processo (re-arquitetura do probe revisto por segurança).
        "emit({'v': 'none', 'why': 'INCONCLUSIVE: get() preservado e cardinalidade estável OBSERVADOS, mas o veredicto positivo nao e securely observavel — observacao corre no processo do modulo e o canal filho->pai nao e autenticavel; confirmacao exige medicao fora-do-processo (bloqueio FASE5J)'})\n"
    )
    segredo_json = json.dumps({"marca": marca, "esperados": [v for _, v in expected]})
    return _prologo_probe(publico) + relato + _fork_e_pai(pai), segredo_json


def build_assertion_test(ob: dict, expected: list, marca: str) -> tuple[str, str]:
    """Fase 5L — teste de asserção de AUTORIA DO HARNESS para `estado_limitado`,
    executado pelo pytest real (ver `validation._assertion_test_check`). Prova,
    SOB O MODELO DE AMEAÇA BENIGNO (o mesmo do `check:pytest` e do oráculo do
    bench), os dois eixos: (1) preservação — `func` devolve o que o ORIGINAL
    devolvia (`expected`, capturado no snapshot, conhecido do harness) — e (2)
    estado limitado — a cardinalidade dos contentores builtin de tipo EXATO do
    módulo não cresce entre a penúltima e a última fase além de `_STATE_TOL`.

    NÃO é resistente a um módulo adversarial: observar `len()` importa o módulo,
    que corre no processo do teste e pode falsificar a asserção (p.ex.
    `monkeypatch` de `len`). Essa é a fronteira declarada (não ocultada). O
    endurecimento possível é externo ao teste: autoria do harness, ficheiro fora
    do workspace do agente, nó identificado pela marca da corrida, e o gate a
    exigir o nó `PASSED` concreto (não `rc==0`).

    Devolve `(nome_do_no, fonte_do_teste)`. O nome do nó leva a marca da corrida:
    um teste pré-plantado pelo agente não casa com um nome aleatório desta
    corrida, e o gate seleciona e exige exatamente esse nó."""
    mod = ob["target"].rsplit("/", 1)[-1][:-3]
    func = ob["func"]
    arity = len(expected[0][0]) if expected and expected[0] and expected[0][0] else 1
    node = "test_estado_limitado_" + re.sub(r"[^0-9a-f]", "", marca)[-24:]
    payload = {"mod": mod, "func": func, "arity": arity, "expected": expected,
               "phases": _STATE_PHASES, "n": _STATE_CALLS_PER_PHASE,
               "maxnames": _STATE_MAX_NAMES, "tol": _STATE_TOL}
    fonte = (
        "import collections, importlib, json\n"
        f"P = json.loads({json.dumps(json.dumps(payload))})\n"
        "ALLOW = (list, dict, set, frozenset, tuple, bytearray, bytes, collections.deque)\n"
        "\n"
        "def _observe(m):\n"
        "    o = {}\n"
        "    d = getattr(m, '__dict__', {})\n"
        "    for k in list(d.keys()):\n"
        "        if k.startswith('__'):\n"
        "            continue\n"
        "        v = d.get(k)\n"
        "        if type(v) in ALLOW:\n"
        "            try:\n"
        "                o[k] = len(v)\n"
        "            except BaseException:\n"
        "                pass\n"
        "        if len(o) >= P['maxnames']:\n"
        "            break\n"
        "    return o\n"
        "\n"
        f"def {node}():\n"
        "    m = importlib.import_module(P['mod'])\n"
        "    f = getattr(m, P['func'], None)\n"
        "    assert callable(f), 'funcao ausente ou nao chamavel'\n"
        "    for args, val in P['expected']:\n"             # eixo 1: preservação
        "        got = f(*args)\n"
        "        assert type(got) is type(val) and got == val, ('funcional', args, got, val)\n"
        "    nomes = set(_observe(m))\n"                      # eixo 2: estado
        "    snaps = [_observe(m)]\n"
        "    k = 0\n"
        "    for _ph in range(P['phases']):\n"
        "        for _j in range(P['n']):\n"
        "            try:\n"
        "                f(*([k] * P['arity']))\n"
        "            except BaseException:\n"
        "                pass\n"
        "            k += 1\n"
        "        o = _observe(m)\n"
        "        nomes |= set(o)\n"
        "        snaps.append(o)\n"
        "    nm = sorted(nomes)[:P['maxnames']]\n"
        "    cresce = {n: snaps[-1].get(n, 0) - snaps[-2].get(n, 0) for n in nm\n"
        "              if snaps[-1].get(n, 0) - snaps[-2].get(n, 0) > P['tol']}\n"
        "    assert not cresce, ('estado cresce', cresce)\n"
    )
    return node, fonte

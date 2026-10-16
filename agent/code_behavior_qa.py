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


def build_probe(ob: dict, preserve: list[str], marca: str = _MARCA) -> str:
    """Script Python DETERMINÍSTICO que importa o módulo alvo e verifica a
    especificação. Escreve UMA linha marcada com o veredicto em JSON. Não lê
    nada do pedido em runtime: os valores vêm embutidos aqui, calculados por
    `_compila_expr` no processo pai (independente do código sob teste).

    O código sob teste corre no MESMO processo do probe, logo podia tentar
    escrever no stdout uma linha marcada forjada e fabricar um veredicto, ou
    sombrear a stdlib com um `json.py`/`os.py` plantado na cópia. Defesas (o
    probe é lançado com `python3 -I`, ver `behavior_checks`):
    - `-I` NÃO põe o dir do script no `sys.path` no arranque: os `import`
      stdlib do próprio probe resolvem da stdlib real, sem sombra; a raiz da
      cópia só entra no path (e código não-confiável só corre) DEPOIS das
      defesas estarem montadas;
    - o probe apaga a própria fonte do disco antes de importar o alvo: o nonce
      embutido deixa de ser legível por um módulo que leia a cópia;
    - stdout/stderr do módulo vão para /dev/null durante import+amostras; o
      veredicto é escrito por `os.write` no fd real guardado;
    - `marca` leva um nonce por corrida (ver `behavior_checks`): uma marca sem
      o nonce não conta;
    - `os._exit(0)` evita handlers `atexit` que imprimissem uma 2.ª marca;
    - `interpret_probe` só aceita EXATAMENTE uma linha marcada (0 ou >1 -> NONE).

    Limite documentado: um único processo não é fronteira de segurança contra
    um módulo ADVERSARIAL que introspecione a stack para roubar o nonce em
    memória; isso continua contido pelo bwrap (host/rede/fs). A garantia aqui é
    contra forja ingénua e contra código errado, não contra um módulo desenhado
    para subverter o próprio verificador."""
    modulo = ob["target"].rsplit("/", 1)[-1][:-3]      # calc.py -> calc
    dados = {"mod": modulo, "func": ob["func"], "samples": ob["samples"],
             "preserve": [p for p in preserve if p != ob["func"]], "marca": marca}
    return (
        "import json, importlib, os, sys\n"
        "_here = os.path.dirname(os.path.abspath(__file__))\n"
        "try:\n"
        "    os.remove(os.path.abspath(__file__))\n"     # tira o nonce do disco antes de código não-confiável
        "except OSError:\n"
        "    pass\n"
        f"D = json.loads({json.dumps(json.dumps(dados))})\n"
        "_real = os.dup(1)\n"                           # fd real do stdout, fora do alcance do módulo
        "_dn = os.open(os.devnull, os.O_WRONLY)\n"
        "os.dup2(_dn, 1); os.dup2(_dn, 2)\n"            # silencia o módulo (stdout+stderr -> /dev/null)
        "def emit(v, why):\n"
        "    os.write(_real, (D['marca'] + json.dumps({'v': v, 'why': why}) + chr(10)).encode())\n"
        "    os._exit(0)\n"
        "sys.path.insert(0, _here)\n"                   # só agora: a partir daqui pode correr código da cópia
        "try:\n"
        "    m = importlib.import_module(D['mod'])\n"
        "except Exception as e:\n"
        "    emit('none', 'módulo não importa: %s: %s' % (type(e).__name__, e))\n"
        "f = getattr(m, D['func'], None)\n"
        "if f is None:\n"
        "    emit('false', 'função %s não existe no módulo' % D['func'])\n"
        "if not callable(f):\n"
        "    emit('false', '%s não é chamável' % D['func'])\n"
        "for name in D['preserve']:\n"
        "    if not hasattr(m, name):\n"
        "        emit('false', 'símbolo pré-existente %s desapareceu' % name)\n"
        "for args, esperado in D['samples']:\n"
        "    try:\n"
        "        got = f(*args)\n"
        "    except Exception as e:\n"
        "        emit('false', '%s(%r) levantou %s' % (D['func'], args, type(e).__name__))\n"
        "    if got != esperado:\n"
        "        emit('false', '%s%r devolveu %r, esperado %r' % (D['func'], tuple(args), got, esperado))\n"
        "emit('true', '%d amostras conferem' % len(D['samples']))\n"
    )


def interpret_probe(rc: int, out: str, marca: str = _MARCA) -> tuple:
    """(True|False|None, detalhe) a partir do rc e da saída do probe.
    Veredicto só de EXATAMENTE uma linha marcada; sem ela (crash, timeout,
    rc!=0) ou com mais do que uma (forja) -> NONE: uma falha do mecanismo e uma
    saída ambígua nunca são prova de comportamento correto nem errado."""
    linhas = [l for l in (out or "").splitlines() if l.startswith(marca)]
    if len(linhas) != 1:
        if not linhas:
            motivo = "probe sem veredicto" + (f" (rc={rc})" if rc not in (0, None) else "")
            return None, motivo + ((": " + out.strip()[-160:]) if out and out.strip() else "")
        return None, f"veredicto ambíguo: {len(linhas)} marcas (possível forja)"
    try:
        d = json.loads(linhas[0][len(marca):])
    except json.JSONDecodeError:
        return None, "veredicto do probe ilegível"
    return {"true": True, "false": False}.get(d.get("v")), d.get("why", "")[:200]

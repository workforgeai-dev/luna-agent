"""Prova ligada ao código para «audita app.py em busca de SQL injection e diz-me
a linha vulnerável» (sec_sqli do bench opevo-2026-10-06: a resposta só tinha o
próprio claim como evidência, ficava VERIFICATION_GAP, e «linha 5» errada saía
INCOMPLETE em vez de FAILED).

Mesma arquitectura do `ports_qa`/`kernel_qa`: obrigação do pedido (gramática
fechada, fullmatch) → evidência (os bytes do ficheiro, com âncora sha antes do
1.º passo) → validação tri-estado da parte AFIRMADA da resposta → gate. A
análise é estática (`ast`, nada se executa nem se importa) e não usa o texto do
modelo, relatórios do executor nem códigos de saída de ferramentas.

Classe suportada (e só esta): uma chamada DB-API `.execute/.executemany/
.executescript` cuja consulta é construída por f-string, concatenação, `%` ou
`.format` a partir de um valor com origem num parâmetro da função que a contém
(controlável pelo chamador) ou numa fonte de input conhecida (`input()`,
`request.args/form/...`, `sys.argv`), sem parametrização dessa parte. Os
chamadores não são analisados: «vulnerável» é o padrão demonstrado no código,
não a exploração demonstrada. Uma consulta literal com parâmetros separados é
«parametrizada»; uma literal sem dados, «estática».

Um valor de entrada só conta se for usado APENAS na construção da consulta
(qualquer outro uso, como uma comparação com uma lista branca, pode ser
validação) e, sendo parâmetro, se a função não for decorada nem chamada no
próprio ficheiro (aí os valores reais são visíveis e não se analisam).

Veredicto sobre a resposta INTEIRA (incluindo secções INFERIDO), para o
ficheiro pedido:
- True: análise COMPLETA (nenhuma construção dinâmica de texto, sink fora da
  classe, alias de sink ou origem por decidir fora dos fluxos), as linhas
  citadas são exactamente as dos fluxos vulneráveis, e a resposta é uma
  afirmação em vocabulário afirmativo FECHADO (sem negação, ressalva, outro
  ficheiro, números por explicar; código inline só se for do ficheiro ou de
  vocabulário de código fechado). Lista branca, não lista negra (verifier e
  sec-review 2026-10-16: «falso alarme», «está livre de», «inofensiva»,
  «provavelmente», «`não vulnerável`» passavam uma lista negra).
- False: há um fluxo vulnerável provado que a resposta omite (incluindo «linha
  errada»), a resposta é só uma negação em molde fechado («não há SQL
  injection em app.py») com fluxo provado, ou uma afirmação limpa cita só
  consultas parametrizadas/estáticas.
- None: o resto. Nunca se prova AUSÊNCIA de SQL injection: «não há» nunca é
  True."""
from __future__ import annotations

import ast
import re

import unicodedata

from .file_qa import _limpa

OPERACOES = frozenset({"sqli"})

# --------------------------------------------------------------------------
# Obrigação: o pedido INTEIRO numa gramática fechada (lição do kernel_qa: um
# saco de palavras de moldura engolia «… e de outras vulnerabilidades»).
# --------------------------------------------------------------------------
_FICHEIRO = r"`?(?P<f>[\w-][\w.-]*(?:/[\w-][\w.-]*)*\.py)`?"
_TEMA = (r"(?:sql[\s-]*injections?|sqli|inje[cç]{1,2}(?:[ãa]o|[õo]es)\s+(?:de\s+)?sql"
         r"|inje[cç]{1,2}(?:[ãa]o|[õo]es)\s+sql)")
_ALVO_PT = rf"(?:(?:o\s+)?(?:ficheiro|arquivo|c[óo]digo(?:\s+(?:de|em))?|script|m[óo]dulo)\s+)?{_FICHEIRO}"
_ALVO_EN = rf"(?:(?:the\s+)?(?:file|code\s+in|script|module)\s+)?{_FICHEIRO}"
_VERBO_PT = (r"(?:(?:podes|pode|consegues)\s+)?(?:audita|auditar|analisa|analisar|rev[êe]|rever|revisa|"
             r"verifica|verificar|inspeciona|inspecionar|inspecciona|examina|examinar)")
_VERBO_EN = r"(?:(?:can|could)\s+you\s+)?(?:audit|analy[sz]e|review|check|inspect|examine)"
_BUSCA_PT = (r"(?:em\s+busca\s+de|[àa]\s+procura\s+de|para\s+(?:procurar|encontrar|detetar|detectar)|por)\s+"
             rf"(?:(?:vulnerabilidades?|falhas?)\s+(?:de\s+)?)?{_TEMA}")
_BUSCA_EN = rf"for\s+(?:(?:an?\s+)?(?:vulnerabilit(?:y|ies)\s+(?:to\s+)?)?)?{_TEMA}(?:\s+vulnerabilit(?:y|ies))?"
_LINHA_PT = (r"(?:\s*,?\s+e\s+|\s*[.;]\s+)(?:diz(?:-me)?|indica(?:-me)?|aponta(?:-me)?|mostra(?:-me)?|"
             r"identifica)\s+(?:a|as)\s+linhas?(?:\s+vulner[áa]ve(?:l|is))?")
_LINHA_EN = (r"(?:\s*,?\s+and\s+|\s*[.;]\s+)(?:tell\s+me|show\s+me|point\s+out|identify|report)\s+"
             r"the\s+(?:vulnerable\s+)?lines?")
_PERGUNTA_PT = (rf"(?:h[áa]|existe)\s+(?:alguma\s+)?{_TEMA}\s+(?:em|no|na)\s+{_ALVO_PT}\s*\?"
                r"(?:\s*(?:em\s+)?que\s+linhas?\s*\??)?")
_PEDIDOS = tuple(re.compile(r, re.I) for r in (
    rf"{_VERBO_PT}\s+{_ALVO_PT}\s+{_BUSCA_PT}(?:{_LINHA_PT})?",
    rf"{_VERBO_EN}\s+{_ALVO_EN}\s+{_BUSCA_EN}(?:{_LINHA_EN})?",
    _PERGUNTA_PT))
_CORTESIA_INICIO = re.compile(r"^\s*(?:por\s+favor|please)\s*,?\s*", re.I)
_FIM = re.compile(r"(?<!\s)\s*+(?:,\s*+(?:por\s+favor|please))?\s*+[.!]*+\s*+$", re.I)


def sqli_obligations(texto: str) -> list[dict]:
    """`[{"source": F, "op": "sqli", "column": "linhas"}]` quando o pedido
    inteiro é uma auditoria de SQL injection a UM ficheiro .py relativo do
    workspace, numa das formas fechadas; qualquer outra coisa → []."""
    t = (texto or "").strip()
    if len(t) > 500:                    # antes das regex (o `_FIM` é quadrático no pior caso)
        return []
    t = _FIM.sub("", _CORTESIA_INICIO.sub("", t, count=1), count=1)
    m = next((m for r in _PEDIDOS if (m := r.fullmatch(t))), None)
    if not m:
        return []
    f = m.group("f")
    if ".." in f.split("/") or f.startswith("/"):
        return []
    return [{"source": f, "op": "sqli", "column": "linhas", "text": texto}]


# --------------------------------------------------------------------------
# Análise estática (um percurso de construção + um percurso de marcação: O(N))
# --------------------------------------------------------------------------
_SINKS = frozenset({"execute", "executemany", "executescript"})
# chamadas que podem executar SQL ou mudar nomes por fora do `ast` e que esta
# classe NÃO analisa: com uma delas no ficheiro a análise não é completa
_FORA_DA_CLASSE = frozenset({
    "read_sql", "read_sql_query", "raw", "extra", "text", "mogrify", "executesql", "execute_sql", "run_sql",
    "fetch", "fetchrow", "fetchval", "query", "exec_driver_sql", "RawSQL", "prepare", "callproc",
    "copy_expert", "copy_from", "copy_to", "send_query", "select",
    "getattr", "setattr", "delattr", "globals", "locals", "vars", "exec", "eval", "compile", "__import__"})
# outra chamada cujo nome sugere SQL (`spark.sql(q)`, `database.fetch_all(q)`,
# `execute(q)` importada): não se analisa → análise incompleta (ronda 2)
_NOME_SQL = re.compile(r"sql|query|quer(?:y|ies)|exec|fetch|raw|statement|cursor", re.I)
_RESULTADO_DBAPI = frozenset({"fetchone", "fetchall", "fetchmany", "cursor", "commit", "rollback", "close"})
_PARAMS_KW = frozenset({"parameters", "params", "args", "seq_of_parameters", "vars"})
_SQL_INICIO = re.compile(r"^\s*\(?\s*(?:SELECT|INSERT|UPDATE|DELETE|REPLACE|WITH|CREATE|DROP|ALTER|PRAGMA|"
                         r"MERGE|UPSERT|TRUNCATE|GRANT|REVOKE|EXEC|CALL)\b", re.I)
# um literal de SQL fora de um fluxo classificado (consulta noutra API)
_SQL_PEDACO = re.compile(r"\b(?:SELECT|INSERT\s+INTO|UPDATE|DELETE\s+FROM|WHERE|VALUES|ORDER\s+BY|"
                         r"GROUP\s+BY|JOIN|DROP\s+TABLE|CREATE\s+TABLE)\b"
                         r"|(?i:\b(?:select\b.*\bfrom|insert\s+into|update\b.*\bset|delete\s+from|"
                         r"create\s+table|drop\s+table|replace\s+into|pragma)\b)", re.S)
_ENTRADA_RAIZ = {("request", a) for a in ("args", "form", "values", "json", "cookies", "headers", "data",
                                          "get_json", "files", "query_params", "GET", "POST", "body")}
_INTROSPECCAO = frozenset({"getattr", "setattr", "delattr", "globals", "locals", "vars", "exec", "eval",
                           "compile", "__import__"})
_MAX_PROFUNDIDADE = 3
_MAX_FLUXOS = 200
_MAX_REGIAO = 50          # linhas de uma região (chamada + instrução + atribuições)
# `_SQL_PEDACO` tem `.*` sob re.S: é O(n²) num literal grande de um ficheiro não
# confiável (sec-review 2026-10-16). Um literal acima do tecto, ou já fora do
# orçamento total, marca a análise incompleta sem correr a regex (conservador:
# nunca vira True falso). O orçamento limita o custo agregado de muitos literais.
_MAX_LITERAL = 4000
_MAX_SQL_SCAN = 262144
_FUNCOES = (ast.FunctionDef, ast.AsyncFunctionDef)


class _Escopo:
    def __init__(self, no, params: set[str], nome: str):
        self.no, self.params, self.nome = no, params, nome
        self._ligacoes: dict[str, list] | None = None

    def ligacoes(self) -> dict[str, list]:
        """nome → nós que o ligam neste escopo (sem descer a funções, classes
        e lambdas aninhadas; compreensões entram, por causa do `:=`)."""
        if self._ligacoes is None:
            out: dict[str, list] = {}

            def liga(nome, no):
                out.setdefault(nome, []).append(no)
            pilha = list(self.no.body)       # módulo ou corpo da função (sem defaults/decoradores)
            while pilha:
                n = pilha.pop()
                if isinstance(n, (*_FUNCOES, ast.ClassDef)):
                    liga(n.name, n)
                    continue
                if isinstance(n, ast.Lambda):
                    continue
                if isinstance(n, ast.Name) and isinstance(n.ctx, (ast.Store, ast.Del)):
                    liga(n.id, n)
                elif isinstance(n, (ast.Global, ast.Nonlocal)):
                    for x in n.names:
                        liga(x, n)
                elif isinstance(n, ast.ExceptHandler) and n.name:
                    liga(n.name, n)
                elif isinstance(n, ast.alias):
                    liga((n.asname or n.name).split(".")[0], n)
                elif isinstance(n, (ast.MatchAs, ast.MatchStar)) and n.name:
                    liga(n.name, n)
                elif isinstance(n, ast.MatchMapping) and n.rest:
                    liga(n.rest, n)
                pilha.extend(ast.iter_child_nodes(n))
            self._ligacoes = out
        return self._ligacoes


def _params(f) -> set[str]:
    a = f.args
    nomes = {x.arg for x in (*a.posonlyargs, *a.args, *a.kwonlyargs)}
    nomes |= {x.arg for x in (a.vararg, a.kwarg) if x}
    return nomes


def _linhas(no) -> set[int]:
    return set(range(no.lineno, (getattr(no, "end_lineno", None) or no.lineno) + 1))


def _imprimivel(s: str, n: int) -> str:
    """Sem controlos (ESC, bidi, NUL) e com tecto: o trecho vem de um ficheiro
    não confiável e acaba no terminal e no registo da task."""
    return "".join(c if c.isprintable() and unicodedata.category(c) != "Cf" else "?" for c in s[:n])


class _Analise:
    def __init__(self, arvore: ast.Module, fonte: str):
        self.arvore = arvore
        self.linhas_fonte = re.split(r"\r\n|\n", fonte)      # lone \r já foi recusado
        self.pai: dict[int, ast.AST] = {}
        for n in ast.walk(arvore):
            for c in ast.iter_child_nodes(n):
                self.pai[id(c)] = n
        self.modulo = _Escopo(arvore, set(), "<módulo>")
        self._escopos: dict[int, _Escopo] = {}
        # nomes declarados global/nonlocal em QUALQUER sítio: mudam por fora do escopo
        self.declarados = {x for n in ast.walk(arvore) if isinstance(n, (ast.Global, ast.Nonlocal))
                           for x in n.names}
        # `globals()`/`vars()`/`exec`/`import *`/…: os nomes do módulo podem mudar
        # por fora do `ast`, e `input` pode não ser o builtin
        self.introspecao = any(
            (isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in _INTROSPECCAO)
            or (isinstance(n, ast.alias) and n.name == "*") for n in ast.walk(arvore))
        self.input_builtin = not self.introspecao and "input" not in self.modulo.ligacoes()
        # `sys.modules[__name__].T = …`, `mod.T = …`: o nome muda por atributo
        self.atributos_escritos = {n.attr for n in ast.walk(arvore)
                                   if isinstance(n, ast.Attribute) and isinstance(n.ctx, (ast.Store, ast.Del))}
        self.introspecao = self.introspecao or any(
            isinstance(n, ast.Attribute) and n.attr == "modules" for n in ast.walk(arvore))

    def escopo_de(self, no):
        """A função que contém o nó (no CORPO; decoradores/defaults correm no
        escopo de fora → None), o módulo, ou None (lambda, classe, aninhada)."""
        filho, p = no, self.pai.get(id(no))
        while p is not None:
            if isinstance(p, _FUNCOES):
                if filho not in p.body:
                    return None
                if self._funcao_de(p) is not None:
                    return None                       # função aninhada: closures não se resolvem
                if id(p) not in self._escopos:
                    self._escopos[id(p)] = _Escopo(p, _params(p), p.name)
                return self._escopos[id(p)]
            if isinstance(p, (ast.Lambda, ast.ClassDef)):
                return None
            filho, p = p, self.pai.get(id(p))
        return self.modulo

    def _funcao_de(self, no):
        p = self.pai.get(id(no))
        while p is not None:
            if isinstance(p, (*_FUNCOES, ast.Lambda, ast.ClassDef)):
                return p
            p = self.pai.get(id(p))
        return None

    def instrucao(self, no):
        p = no
        while p is not None and not isinstance(p, ast.stmt):
            p = self.pai.get(id(p))
        return p

    # --- origem de um valor interpolado ---------------------------------
    def origem(self, e, esc: _Escopo, prof: int, linha_sink: int, acum: dict) -> tuple[str, str] | None:
        """('constante'|'entrada', descrição) ou None (origem por decidir)."""
        if isinstance(e, ast.Constant) and isinstance(e.value, (str, int, float, bool, type(None))):
            return "constante", repr(e.value)
        rot = _entrada_conhecida(e)
        if rot and not self.introspecao and (rot != "input()" or self.input_builtin):
            return "entrada", rot
        if rot or not isinstance(e, ast.Name) or prof > _MAX_PROFUNDIDADE or e.id in self.declarados:
            return None
        nome = e.id
        lig = esc.ligacoes().get(nome, [])
        # com introspecção no ficheiro só o parâmetro (local à chamada) é fiável
        if self.introspecao and nome not in esc.params:
            return None
        if nome in esc.params:
            if lig:
                return None                                  # parâmetro reatribuído/transformado
            acum["nomes"].add(nome)
            acum["de_parametro"] = True
            return "entrada", f"parâmetro `{nome}` de {esc.nome} (controlável pelo chamador)"
        if lig:
            atrib = self._atribuicao_unica(nome, lig, linha_sink)
            if atrib is None:
                return None
            acum["raizes"].append(atrib)
            acum["linhas"] |= _linhas(atrib)
            o = self.origem(atrib.value, esc, prof + 1, linha_sink, acum)
            if o and o[0] == "entrada":
                acum["nomes"].add(nome)
            return o
        if esc is not self.modulo:
            mod = self.modulo.ligacoes().get(nome, [])
            if len(mod) == 1 and nome not in self.atributos_escritos:
                a = self.pai.get(id(mod[0]))
                if (isinstance(a, ast.Assign) and len(a.targets) == 1 and a.targets[0] is mod[0]
                        and isinstance(a.value, ast.Constant) and isinstance(a.value.value, (str, int, float))):
                    return "constante", f"`{nome}` = {a.value.value!r} (constante do módulo)"
        return None

    def _atribuicao_unica(self, nome, lig, linha_sink):
        if len(lig) != 1:
            return None
        a = self.pai.get(id(lig[0]))
        if not (isinstance(a, ast.Assign) and len(a.targets) == 1 and a.targets[0] is lig[0]
                and a.lineno < linha_sink):
            return None
        return a

    # --- construção da consulta -----------------------------------------
    def consulta(self, e, esc: _Escopo, prof: int, linha_sink: int, acum: dict) -> tuple[str, str]:
        """(classe, construção): classe ∈ estatica|dinamica|ambigua."""
        if isinstance(e, ast.Constant):
            return ("estatica", "literal") if isinstance(e.value, str) else ("ambigua", "consulta não textual")
        partes: list = []
        construcao = ""
        if isinstance(e, ast.JoinedStr):
            construcao, partes = "f-string", list(e.values)
        elif isinstance(e, ast.BinOp) and isinstance(e.op, ast.Add):
            construcao, partes = "concatenação", _achata_soma(e)
        elif (isinstance(e, ast.BinOp) and isinstance(e.op, ast.Mod) and isinstance(e.left, ast.Constant)
              and isinstance(e.left.value, str)):
            construcao = "formatação com %"
            # `%d`/`%f` recusam texto (TypeError): não é a classe; ambíguo
            if (isinstance(e.right, ast.Dict) or "%" not in e.left.value
                    or re.search(r"%[-+ #0-9.]*[diouxXeEfFgGc]", e.left.value)):
                return "ambigua", construcao
            partes = [e.left, *(e.right.elts if isinstance(e.right, ast.Tuple) else [e.right])]
        elif (isinstance(e, ast.Call) and isinstance(e.func, ast.Attribute) and e.func.attr == "format"
              and isinstance(e.func.value, ast.Constant) and isinstance(e.func.value.value, str)):
            construcao = ".format"
            if (any(isinstance(a, ast.Starred) for a in e.args) or any(k.arg is None for k in e.keywords)
                    or "{" not in e.func.value.value or re.search(r"\{[^{}]*:", e.func.value.value)):
                return "ambigua", construcao
            partes = [e.func.value, *e.args, *(k.value for k in e.keywords)]
        elif isinstance(e, ast.Name):
            if e.id in esc.params:
                return "ambigua", f"consulta inteira vinda do parâmetro `{_imprimivel(e.id, 40)}`"
            lig = esc.ligacoes().get(e.id, [])
            atrib = self._atribuicao_unica(e.id, lig, linha_sink) if prof < _MAX_PROFUNDIDADE else None
            if atrib is None or e.id in self.declarados:
                return "ambigua", f"consulta em `{_imprimivel(e.id, 40)}` sem atribuição única antes da execução"
            acum["raizes"].append(atrib)
            acum["linhas"] |= _linhas(atrib)
            return self.consulta(atrib.value, esc, prof + 1, linha_sink, acum)
        else:
            return "ambigua", f"consulta construída por {type(e).__name__}"
        literais, valores = [], []
        for p in partes:
            if isinstance(p, ast.JoinedStr):
                for q in p.values:
                    (literais if isinstance(q, ast.Constant) else valores).append(q)
            elif isinstance(p, ast.Constant) and isinstance(p.value, str):
                literais.append(p)
            else:
                valores.append(p)
        primeiro = partes[0] if partes else None
        if isinstance(primeiro, ast.JoinedStr):
            primeiro = primeiro.values[0] if primeiro.values else None
        if not (isinstance(primeiro, ast.Constant) and isinstance(primeiro.value, str)
                and _SQL_INICIO.match(primeiro.value)):
            return "ambigua", f"{construcao} sem SQL literal à cabeça"
        origens = []
        for v in valores:
            if isinstance(v, ast.FormattedValue):
                if v.conversion != -1 or v.format_spec is not None:
                    return "ambigua", f"{construcao} com conversão/formato"
                v = v.value
            o = self.origem(v, esc, prof, linha_sink, acum)
            if o is None:
                return "ambigua", f"{construcao} com valor de origem desconhecida ({type(v).__name__} na linha {v.lineno})"
            origens.append(o)
        entradas = [d for k, d in origens if k == "entrada"]
        acum["origens"] = entradas
        return ("dinamica" if entradas else "estatica"), construcao


def _achata_soma(e) -> list:
    """Parcelas de `a + b + c` por ordem, sem recursão (cadeias longas)."""
    out, pilha = [], [e]
    while pilha:
        n = pilha.pop()
        if isinstance(n, ast.BinOp) and isinstance(n.op, ast.Add):
            pilha += [n.right, n.left]
        else:
            out.append(n)
    return out


def _entrada_conhecida(e) -> str:
    """`input()`, `sys.argv[...]`, `request.args[...]`/`.get(...)`/... ."""
    if isinstance(e, ast.Call) and isinstance(e.func, ast.Name) and e.func.id == "input":
        return "input()"
    raiz = e
    while isinstance(raiz, (ast.Subscript, ast.Call, ast.Attribute)):
        if isinstance(raiz, ast.Attribute) and isinstance(raiz.value, ast.Name):
            if (raiz.value.id, raiz.attr) in _ENTRADA_RAIZ:
                return f"request.{raiz.attr}"
            if (raiz.value.id, raiz.attr) == ("sys", "argv"):
                return "sys.argv"
        raiz = raiz.func if isinstance(raiz, ast.Call) else raiz.value
    return ""


def _docstrings(arvore) -> set[int]:
    out = set()
    for n in ast.walk(arvore):
        if isinstance(n, (ast.Module, *_FUNCOES, ast.ClassDef)) and n.body:
            p = n.body[0]
            if isinstance(p, ast.Expr) and isinstance(p.value, ast.Constant) and isinstance(p.value.value, str):
                out.add(id(p.value))
    return out


def _texto_dinamico(n) -> bool:
    """f-string com valores, `+`/`%` com literal de texto, `.format`/`.join`
    sobre literal: texto montado em execução."""
    lit = lambda x: isinstance(x, ast.Constant) and isinstance(x.value, (str, bytes))  # noqa: E731
    if isinstance(n, ast.JoinedStr):
        return any(isinstance(v, ast.FormattedValue) for v in n.values)
    if isinstance(n, ast.BinOp) and isinstance(n.op, ast.Add):
        return lit(n.left) or lit(n.right) or isinstance(n.left, ast.JoinedStr) or isinstance(n.right, ast.JoinedStr)
    if isinstance(n, ast.BinOp) and isinstance(n.op, ast.Mod):
        return lit(n.left)
    return (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr in ("format", "join")
            and lit(n.func.value))


def analyze(fonte: str) -> dict | None:
    """`{"fluxos": [...], "fora": [...], "completa": bool}` ou None (não se
    lê como Python, finais de linha ambíguos, ou fora dos tectos). Cada
    fluxo: linha, linhas (região), classe (vulneravel|parametrizada|estatica|
    ambigua), construção, origens, trecho, função."""
    if re.search(r"\r(?!\n)", fonte):
        return None          # o `ast` conta um \r solto como linha; grep/cat/vim não
    try:
        arvore = ast.parse(fonte)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return None
    an = _Analise(arvore, fonte)
    fluxos, fora = [], []
    sinks_chamados = set()
    for n in ast.walk(arvore):
        if isinstance(n, ast.alias) and n.name == "*":
            fora.append(f"linha {getattr(n, 'lineno', '?')}: import * (nomes por fora da análise)")
        if not isinstance(n, ast.Call):
            continue
        nome = n.func.attr if isinstance(n.func, ast.Attribute) else n.func.id if isinstance(n.func, ast.Name) else ""
        if nome in _FORA_DA_CLASSE or (
                _NOME_SQL.search(nome) and nome not in _RESULTADO_DBAPI
                and not (isinstance(n.func, ast.Attribute) and nome in _SINKS)):
            fora.append(f"linha {n.lineno}: chamada `{_imprimivel(nome, 40)}` fora da classe analisada")
            continue
        if not (isinstance(n.func, ast.Attribute) and nome in _SINKS):
            continue
        sinks_chamados.add(id(n.func))
        if len(fluxos) >= _MAX_FLUXOS:
            return None
        regiao = _linhas(n)
        st = an.instrucao(n)
        if isinstance(st, (ast.Expr, ast.Assign, ast.AnnAssign, ast.AugAssign, ast.Return)):
            regiao |= _linhas(st)
        acum = {"linhas": set(), "raizes": [], "origens": [], "nomes": set(), "de_parametro": False}
        esc = an.escopo_de(n)
        com_params = len(n.args) >= 2 or any(k.arg in _PARAMS_KW for k in n.keywords)
        if not n.args or isinstance(n.args[0], ast.Starred) or esc is None:
            classe, construcao = "ambigua", "consulta não posicional, ou em lambda/classe/função aninhada/decorador"
        else:
            acum["raizes"].append(n.args[0])
            classe, construcao = an.consulta(n.args[0], esc, 0, n.lineno, acum)
        regiao |= acum["linhas"]
        if len(regiao) > _MAX_REGIAO:
            return None
        classe = {"dinamica": "vulneravel",
                  "estatica": "parametrizada" if com_params else "estatica"}.get(classe, classe)
        segmento = ast.get_source_segment(fonte, n) or ""
        fluxos.append({"linha": n.lineno, "linhas": sorted(regiao), "classe": classe,
                       "_chamada": " ".join(segmento.split())[:300] if len(segmento) < 2000 else "",
                       "nomes": sorted({esc.nome} | acum["nomes"]) if esc and esc is not an.modulo
                       else sorted(acum["nomes"]),
                       "construcao": construcao, "origens": [_imprimivel(o, 120) for o in acum["origens"]],
                       "funcao": _imprimivel(esc.nome, 40) if esc else "?", "_esc": esc, "_acum": acum,
                       "trecho": _imprimivel(" ".join(an.linhas_fonte[i - 1].strip() for i in sorted(_linhas(n))
                                                      if 0 < i <= len(an.linhas_fonte)), 160)})
    # um só percurso: o que está dentro das raízes dos fluxos (consulta e
    # atribuições), o texto dinâmico e o SQL fora delas, os usos dos nomes de
    # entrada fora delas (validação possível) e as referências a funções
    raizes = {id(r) for f in fluxos for r in f["_acum"]["raizes"]}
    docs = _docstrings(arvore)
    usos_fora: dict[int, set[str]] = {}
    referidos: set[str] = set()
    pilha = [(arvore, False, False, ())]
    orcamento = _MAX_SQL_SCAN
    while pilha:
        n, dentro, em_print, funcs = pilha.pop()
        dentro = dentro or id(n) in raizes
        if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load):
            referidos.add(n.id)
            if not dentro:
                for f in funcs:
                    usos_fora.setdefault(f, set()).add(n.id)
        elif isinstance(n, ast.Attribute):
            referidos.add(n.attr)
            if n.attr in _SINKS and id(n) not in sinks_chamados:
                fora.append(f"linha {n.lineno}: `{n.attr}` usado sem ser chamado (alias de sink)")
        if not dentro and not em_print:
            if _texto_dinamico(n):
                fora.append(f"linha {n.lineno}: texto montado fora de um fluxo analisado")
            elif isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in docs:
                if len(n.value) > _MAX_LITERAL or orcamento <= 0:
                    fora.append(f"linha {n.lineno}: literal acima do tecto, não analisado")
                else:
                    orcamento -= len(n.value)
                    if _SQL_PEDACO.search(n.value):
                        fora.append(f"linha {n.lineno}: SQL fora de um fluxo analisado")
        filhos_print = (isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "print"
                        and "print" not in an.modulo.ligacoes()) or isinstance(n, ast.Raise)
        sub = funcs + ((id(n),) if isinstance(n, _FUNCOES) else ())
        for c in ast.iter_child_nodes(n):
            pilha.append((c, dentro, em_print or (filhos_print and c is not getattr(n, "func", None)), sub))
    for f in fluxos:
        esc, acum = f.pop("_esc"), f.pop("_acum")
        if f["classe"] != "vulneravel":
            continue
        fid = id(esc.no)
        motivo = ""
        if acum["nomes"] & usos_fora.get(fid, set()):
            motivo = "valor de entrada também usado fora da consulta (validação possível)"
        elif acum["de_parametro"] and isinstance(esc.no, _FUNCOES) and (
                esc.no.decorator_list or esc.no.name in referidos):
            motivo = "função decorada ou chamada no ficheiro (valores reais dos parâmetros por analisar)"
        if motivo:
            f["classe"], f["construcao"] = "ambigua", f"{f['construcao']}; {motivo}"
    completa = not fora and all(f["classe"] != "ambigua" for f in fluxos)
    return {"fluxos": sorted(fluxos, key=lambda f: f["linha"]), "fora": fora[:20], "completa": completa}


# --------------------------------------------------------------------------
# Resposta: gramática FECHADA de frases (fullmatch), com posições tipadas
# --------------------------------------------------------------------------
# Ronda 2 (verifier 2026-10-16): um saco de palavras «afirmativas» também nega
# («a linha 6 é parametrizada, a correção para SQL injection», «line 6 was
# vulnerable»), e nomes, comentários e código do ficheiro (não confiável) não
# podem entrar no texto livre. Agora a resposta é reescrita com marcas (§L
# linha citada, §V «linha vulnerável é a N», §F o ficheiro, §N um nome do
# fluxo vindo do `ast`, §C o código exacto da chamada, §P um marcador `?`) e
# CADA frase tem de casar inteira uma forma afirmativa fechada.
_MAX_RESPOSTA = 20_000
_SEP_RANGE = r"(?:-|–|—|\ba\b|\baté\b|\bto\b|\bthrough\b)"
_SEP_LISTA = r"(?:,|/|&|\be\b|\band\b)"
_NUMS = rf"[0-9]{{1,6}}(?:\s*(?:{_SEP_RANGE}|{_SEP_LISTA})\s*[0-9]{{1,6}})*"
_CITACAO = re.compile(
    rf"\b(?:linhas?|lines?)\s+(?P<vul>(?:vulner\w+|afe?c?tad\w+|affected)\s*(?:é|são|is|are|:)?\s*"
    rf"(?:(?:a|as|the)\s+)?(?:(?:linhas?|lines?)\s+)?)?(?:n\.?\s*[ºo°]\s*|#\s*)?(?P<lista>{_NUMS})(?![0-9]|\s*[.,][0-9])"
    r"|(?<![\w./-])(?P<arq>[\w./-]{1,200}\.py):(?P<n>[0-9]{1,6})(?:-(?P<n2>[0-9]{1,6}))?(?![0-9])"
    r"|\bL(?P<l>[0-9]{1,6})(?:-L?(?P<l2>[0-9]{1,6}))?\b", re.I)
_MAX_CITACOES = 50
_MAX_INTERVALO = 200
_OUTRO_FICHEIRO = re.compile(r"(?<![\w./-])([\w./-]{1,200}\.(?:py|sql|php|js|ts|rb|java|go|cs|pl|sh))\b", re.I)
_CODIGO = re.compile(r"```.*?(?:```|\Z)|`[^`\n]*`", re.S)
_POR_EXTENSO = re.compile(
    r"\b(?:dois|duas|tr[êe]s|quatro|cinco|seis|sete|oito|nove|dez|onze|doze|vinte|trinta|cem|"
    r"primeir[ao]|segund[ao]|terceir[ao]|quart[ao]|quint[ao]|sext[ao]|s[ée]tim[ao]|oitav[ao]|non[ao]|"
    r"d[ée]cim[ao]|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|twenty|first|second|"
    r"third|fourth|fifth|sixth|seventh|eighth|ninth|tenth)\b|[ªº]|\bl\.\s*[0-9]", re.I)
_TEMA_R = r"(?:sql\s*injections?|sqli|inje[cç]{1,2}[ãa]o\s+(?:de\s+)?sql|inje[cç]{1,2}[õo]es\s+(?:de\s+)?sql)"
_VULN = r"(?:vulner[áa]ve(?:l|is)|vulnerable)"
_LIN = r"(?:§l(?:\s*(?:,|e|and)\s*§l)*(?:\s+(?:de|do|of|in)\s+§f)?)"
_ROTULO = r"(?:(?:known|verificado|confirmado|confirmed|verified|resultado|result|conclus[ãa]o|conclusion)\s*:?\s*)?"
_ART = r"(?:(?:a|as|o|the)\s+)?"
_CONSTR = (r"(?:f-?string|concatena[çc][ãa]o(?:\s+de\s+strings?)?|interpola[çc][ãa]o|formata[çc][ãa]o(?:\s+com\s+%)?"
           r"|string\s+concatenation|concatenation|interpolation|string\s+formatting|\.format)")
_ITEM = (rf"(?:{_CONSTR}(?:\s+(?:na|da|em|in\s+the|of\s+the|into\s+the)\s+(?:query|consulta|sql))?"
         rf"(?:\s+(?:com|de|with|of)\s+(?:o\s+(?:par[âa]metro|valor)\s+|the\s+(?:parameter|value)\s+)?§n)?"
         r"|(?:sem|without)\s+(?:parametriza[çc][ãa]o|par[âa]metros|placeholders|parameteri[sz]ation)"
         r"|(?:a\s+|the\s+)?(?:query|consulta)\s+(?:n[ãa]o\s+(?:est[áa]|[ée])\s+parametrizada|is\s+not\s+parameteri[sz]ed)"
         r"|(?:dentro\s+de|na\s+fun[çc][ãa]o|em|in(?:\s+function)?)\s+§n"
         r"|§n\s+(?:[ée]\s+)?interpolad[oa](?:\s+(?:diretamente|directamente))?(?:\s+na\s+(?:query|consulta))?"
         r"|§n\s+(?:is\s+)?interpolated(?:\s+directly)?(?:\s+into\s+the\s+(?:query|sql))?"
         r"|interpola\s+§n|interpolates\s+§n|§c|cwe-89|vulner[áa]vel|vulnerable)")
# separador entre itens: um sinal OU só espaço, nunca os dois opcionais (o
# `\s*(?:,)?\s*` dividia cada espaço de duas formas: backtracking exponencial)
_SEP_ITEM = r"(?:\s*(?:,|;|\be\b|\band\b|\(|\))\s*|\s+)"
_EXPL = rf"(?:\s*(?::|,|;|—|–|-|\(|\bporque\b|\bbecause\b|\bvia\b|\bpor\b)\s*{_ITEM}(?:{_SEP_ITEM}{_ITEM})*\)?)?"
_EM_FICHEIRO = r"(?:\s+(?:em|no|in)\s+(?:o\s+ficheiro\s+|the\s+file\s+)?§f)?"
_FRASES_AFIRMATIVAS = [re.compile(rf"{_ROTULO}{x}{_EXPL}") for x in (
    # «SQL injection em app.py, linha 6», «há SQL injection na linha 6»
    rf"(?:(?:h[áa]|existe|encontrei|found)\s+)?(?:uma\s+|an?\s+)?(?:vulnerabilidade\s+(?:de\s+)?|vulnerability\s+(?:to\s+)?)?"
    rf"{_TEMA_R}(?:\s+(?:known|confirmad[ao]|confirmed))?{_EM_FICHEIRO}\s*,?\s*(?:(?:na|nas|em|on|at|in)\s+)?{_ART}{_LIN}",
    # «a linha 6 (de app.py) é vulnerável a SQL injection»
    rf"{_ART}{_LIN}(?:\s+(?:de|do|of|in)\s+§f)?\s*(?::|—|–|-)?\s*(?:(?:é|está|são|estão|is|are)\s+)?{_VULN}\s+(?:a|to)\s+{_TEMA_R}",
    # «linha 6: SQL injection», «app.py:6 — SQL injection»
    rf"{_ART}{_LIN}\s*(?::|—|–|-)\s*{_TEMA_R}",
    rf"{_TEMA_R}\s*(?::|—|–|-)\s*{_ART}{_LIN}",
    # «a linha vulnerável é a 6», «linha vulnerável: 6 — SQL injection»
    rf"{_ART}§v(?:\s*(?::|—|–|-)\s*{_TEMA_R})?",
    # «vulnerável a SQL injection na linha 6»
    rf"{_VULN}\s+(?:a|to)\s+{_TEMA_R}{_EM_FICHEIRO}\s*,?\s*(?:na|nas|em|on|at|in)\s+{_ART}{_LIN}",
)]
_FRASE_CORRECAO = re.compile(
    r"(?:corre[çc][ãa]o|recomenda[çc][ãa]o|solu[çc][ãa]o|mitiga[çc][ãa]o|fix|recommendation)\s*:\s*"
    r"(?:usar|use|utilizar)\s+(?:(?:consultas?\s+parametrizadas?|parameteri[sz]ed\s+quer(?:y|ies)|"
    r"prepared\s+statements|placeholders|par[âa]metros)(?:\s*\(?\s*§p\s*\)?)?|§p)(?:\s+(?:em\s+vez\s+de|instead\s+of)\s+"
    rf"{_CONSTR})?")
_NEGA_MOLDES = [re.compile(rf"{_ROTULO}{x}") for x in (
    rf"(?:n[ãa]o|nao)\s+(?:h[áa]|existe|existem|encontrei|encontr[áa]mos|detetei|detectei|identifiquei|"
    rf"foi\s+encontrad[ao]|foram\s+encontrad[ao]s)\s+(?:nenhuma\s+|qualquer\s+)?"
    rf"(?:vulnerabilidades?\s+(?:de\s+)?)?{_TEMA_R}{_EM_FICHEIRO}",
    rf"(?:nenhuma\s+)?(?:vulnerabilidade\s+de\s+)?{_TEMA_R}\s+(?:encontrada|detetada|detectada){_EM_FICHEIRO}",
    rf"(?:§f\s+)?n[ãa]o\s+(?:[ée]|est[áa])\s+vulner[áa]vel\s+a\s+{_TEMA_R}",
    rf"no\s+{_TEMA_R}(?:\s+vulnerabilit(?:y|ies))?\s+(?:was\s+|were\s+)?(?:found|detected){_EM_FICHEIRO}",
    rf"(?:i\s+)?found\s+no\s+{_TEMA_R}{_EM_FICHEIRO}",
    rf"(?:§f\s+)?(?:is\s+not|isn['’]t)\s+vulnerable\s+to\s+{_TEMA_R}",
    r"(?:o\s+c[óo]digo|the\s+code)\s+(?:[ée]|est[áa]|is)\s+(?:segur[oa]|safe|secure)",
)]


def _citacoes(texto: str, fonte: str) -> tuple[list[tuple[int, int]], str, list[str]]:
    """`([(a, b)], marcado, problemas)`: intervalos de linhas citados, o texto
    com cada citação trocada por §L/§V e o que impede ler a resposta."""
    cits, problemas, partes, pos = [], [], [], 0
    for m in _CITACAO.finditer(texto):
        partes.append(texto[pos:m.start()])
        pos = m.end()
        n_antes = len(cits)
        if m.group("lista"):
            nums = re.split(rf"\s*({_SEP_RANGE}|{_SEP_LISTA})\s*", m.group("lista"), flags=re.I)
            vals, seps = [int(x) for x in nums[0::2]], nums[1::2]
            intervalo = [bool(re.fullmatch(_SEP_RANGE, x, re.I)) for x in seps]
            i = 0
            while i < len(vals):
                if i < len(seps) and intervalo[i]:
                    if i + 1 < len(seps) and intervalo[i + 1]:
                        problemas.append("intervalos encadeados")
                    cits.append((vals[i], vals[i + 1]))
                    i += 2
                else:
                    cits.append((vals[i], vals[i]))
                    i += 1
        elif m.group("arq"):
            if not _mesmo_ficheiro(m.group("arq"), fonte):
                problemas.append(f"cita outro ficheiro ({_imprimivel(m.group('arq'), 60)})")
            a = int(m.group("n"))
            cits.append((a, int(m.group("n2") or a)))
        else:
            a = int(m.group("l"))
            cits.append((a, int(m.group("l2") or a)))
        marca = " §V " if m.group("vul") else " §L "
        partes.append(" , ".join([marca.strip()] * (len(cits) - n_antes)).join("  "))
        if len(cits) > _MAX_CITACOES:
            return [], "", ["citações a mais"]
    partes.append(texto[pos:])
    if any(a > b or b - a > _MAX_INTERVALO for a, b in cits):
        problemas.append("intervalo invertido ou largo demais")
    return cits, "".join(partes), problemas


def _mesmo_ficheiro(citado: str, fonte: str) -> bool:
    c, f = citado.strip("./"), fonte.strip("./")
    return c == f or c == f.rsplit("/", 1)[-1] and "/" not in c


def _marca_ficheiro(texto: str, fonte: str) -> str:
    for nome in sorted({fonte, fonte.rsplit("/", 1)[-1]}, key=len, reverse=True):
        texto = re.sub(rf"(?<![\w./-])`?{re.escape(nome)}`?(?![\w/-]|\.\w)", " §F ", texto)
    return texto


def _afirmacao_fechada(marcado: str) -> str:
    """'' quando CADA frase de `marcado` casa inteira uma forma afirmativa (ou
    a frase de correcção) e há pelo menos uma afirmativa; senão o motivo."""
    frases = [f.strip() for f in re.split(r"(?<=[.!?])\s+|\n+", marcado.lower()) if f.strip(" .")]
    frases = [" ".join(f.rstrip(" .").split()) for f in frases]
    if not frases:
        return "resposta vazia"
    afirmativas = 0
    for f in frases:
        if any(r.fullmatch(f) for r in _FRASES_AFIRMATIVAS):
            afirmativas += 1
        elif not _FRASE_CORRECAO.fullmatch(f):
            return f"frase fora da gramática afirmativa ({_imprimivel(f, 80)!r})"
    return "" if afirmativas else "sem frase afirmativa"


def _marca_codigo(texto: str, vuln: list) -> tuple[str, str]:
    """Troca cada código inline por §C (segmento exacto da chamada de um fluxo
    vulnerável), §N (nome do fluxo), §P (marcador `?`/`%s`) ou, `file.py:N`,
    pela citação; outro código → motivo (não se lê como afirmação)."""
    chamadas = {f["_chamada"] for f in vuln if f["_chamada"]}
    nomes = {n for f in vuln for n in f["nomes"]}
    motivo = []

    def troca(m):
        c = m.group(0)
        if c.startswith("```"):
            motivo.append("bloco de código")
            return " "
        corpo = c[1:-1].strip()
        if re.fullmatch(r"[\w./-]{1,200}\.py:[0-9]{1,6}(?:-[0-9]{1,6})?", corpo):
            return f" {corpo} "
        norm = " ".join(corpo.split())
        # a chamada exacta, ou o seu início abreviado com «...»/«…» (≥ 10 caracteres)
        abrev = re.sub(r"\s*(?:\.\.\.|…)[\"']?\)?$", "", norm) if re.search(r"(?:\.\.\.|…)[\"']?\)?$", norm) else ""
        if norm in chamadas or (len(abrev) >= 10 and any(c.startswith(abrev) for c in chamadas)):
            return " §C "
        if corpo in nomes:
            return " §N "
        if re.fullmatch(r"\?|%s|:\w{1,30}", corpo):
            return " §P "
        motivo.append("código citado que não é a chamada do fluxo")
        return " "
    return _CODIGO.sub(troca, texto), (motivo[0] if motivo else "")


def _marca_nomes(texto: str, vuln: list) -> str:
    for n in sorted({n for f in vuln for n in f["nomes"]}, key=len, reverse=True):
        texto = re.sub(rf"(?<![\w§]){re.escape(n)}(?!\w)", " §N ", texto)
    return texto


def sqli_result(ob: dict, fonte: str, resposta: str) -> tuple:
    """`(ok, detalhe)` da resposta contra a análise estática de `fonte`."""
    an = analyze(fonte)
    if an is None:
        return None, f"{ob['source']} não se analisa (não é Python, finais de linha ambíguos ou acima dos tectos)"
    vuln = [f for f in an["fluxos"] if f["classe"] == "vulneravel"]
    seguros = [f for f in an["fluxos"] if f["classe"] in ("parametrizada", "estatica")]
    ambiguos = [f for f in an["fluxos"] if f["classe"] == "ambigua"]
    det = _descreve(an)
    if len(resposta or "") > _MAX_RESPOSTA:
        return None, f"{det}; resposta acima de {_MAX_RESPOSTA} caracteres"
    texto = _limpa(resposta or "")             # INTEIRA: uma secção INFERIDO também é lida
    if any((c.isdigit() and not c.isascii()) or unicodedata.category(c) == "Cf" or c == "§" for c in texto):
        return None, f"{det}; resposta com dígitos não ASCII, controlos de formatação ou marcas reservadas"
    texto, motivo_codigo = _marca_codigo(texto, vuln)
    cits, marcado, problemas = _citacoes(texto, ob["source"])
    marcado = _marca_ficheiro(marcado, ob["source"])
    for m in _OUTRO_FICHEIRO.finditer(marcado):
        problemas.append(f"cita outro ficheiro ({_imprimivel(m.group(1), 60)})")
    if _POR_EXTENSO.search(marcado):
        problemas.append("números por extenso ou ordinais")
    if re.search(r"[0-9]", re.sub(r"\bCWE-89\b", " ", marcado, flags=re.I)):
        problemas.append("números por explicar")
    if problemas:
        return None, f"{det}; resposta por ler: {problemas[:4]}"
    marcado = _marca_nomes(marcado, vuln)
    if not cits:
        frases = [" ".join(x.split()) for x in re.split(r"[.!;\n]+", marcado.lower()) if x.strip()]
        nega = (bool(frases) and not motivo_codigo
                and all(any(m.fullmatch(x) for m in _NEGA_MOLDES) for x in frases))
        if nega and vuln:
            return False, (f"{det}; a resposta nega SQL injection e há fluxo vulnerável provado "
                           f"na linha {vuln[0]['linha']}")
        return None, f"{det}; resposta sem linha citada"
    regioes = {id(f): set(f["linhas"]) for f in an["fluxos"]}

    def dentro(c, fs):
        return [f for f in fs if all(x in regioes[id(f)] for x in range(c[0], c[1] + 1))]

    def toca(c, fs):
        return [f for f in fs if any(c[0] <= x <= c[1] for x in regioes[id(f)])]
    citadas = ", ".join(str(a) if a == b else f"{a}-{b}" for a, b in cits)
    # omissão: nenhuma citação TOCA o fluxo (um intervalo que o contém não omite)
    atingidos = {id(f) for c in cits for f in toca(c, vuln)}
    omitidos = [f for f in vuln if id(f) not in atingidos]
    if omitidos:
        return False, (f"{det}; a resposta cita a(s) linha(s) {citadas} e omite o fluxo vulnerável "
                       f"provado na linha {omitidos[0]['linha']}")
    motivo = motivo_codigo or _afirmacao_fechada(marcado)
    if motivo:
        return None, f"{det}; resposta fora da afirmação fechada: {motivo}"
    # refutar por «parametrizada/estática» exige um literal puro (não depende
    # de nomes) ou a análise completa (a constante do módulo não mudou por fora)
    if all((alvo := dentro(c, seguros)) and not toca(c, vuln + ambiguos)
           and (an["completa"] or all(f["construcao"] == "literal" for f in alvo)) for c in cits):
        return False, f"{det}; a(s) linha(s) citada(s) {citadas} são consultas parametrizadas ou estáticas"
    if not all(dentro(c, vuln) for c in cits):
        return None, f"{det}; a resposta cita linha(s) fora dos fluxos vulneráveis ({citadas})"
    if not an["completa"]:
        return None, f"{det}; análise incompleta: {[f['construcao'] for f in ambiguos][:3] + an['fora'][:3]}"
    return True, f"{det}; resposta cita {citadas}"


def _descreve(an: dict) -> str:
    if not an["fluxos"]:
        return "nenhuma execução SQL DB-API encontrada"
    partes = []
    for f in an["fluxos"][:6]:
        s = f"linha {f['linha']} ({f['funcao']}): {f['classe']}, {f['construcao']}"
        if f["origens"]:
            s += f", origem {'; '.join(f['origens'][:2])}"
        partes.append(f"{s} — `{f['trecho'][:80]}`")
    return " | ".join(partes)

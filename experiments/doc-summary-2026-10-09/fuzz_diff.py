"""Fuzz diferencial do extractor de obrigações: HEAD de referência vs árvore actual.

Corpus: (1) literais de texto dos testes que nomeiam um ficheiro; (2) pedidos
dos benches; (3) grelha gerada de paráfrases de resumo (positivas, negativas,
qualificadas, adversariais); (4) grelha «cria X com ...» com itens,
quantificadores e advérbios. Cada diferença tem de cair numa classe permitida;
o resto é violação.

Uso: python fuzz_diff.py <raiz_ref> <raiz_nova> [n_amostra]
"""
import ast
import itertools
import json
import random
import re
import subprocess
import sys
import tempfile
from pathlib import Path

AQUI = Path(__file__).resolve().parent
REF, NOVA = Path(sys.argv[1]), Path(sys.argv[2])
N = int(sys.argv[3]) if len(sys.argv) > 3 else 4000
FICHEIRO = re.compile(r"\b[\w./-]+\.(?:md|txt|csv|json|py|docx|xlsx|tsv|html|log|yaml|toml)\b")


def literais_dos_testes(raiz: Path) -> set[str]:
    out = set()
    for f in (raiz / "tests").glob("*.py"):
        try:
            arv = ast.parse(f.read_text())
        except SyntaxError:
            continue
        for n in ast.walk(arv):
            if isinstance(n, ast.Constant) and isinstance(n.value, str) \
                    and 8 <= len(n.value) <= 300 and FICHEIRO.search(n.value):
                out.add(n.value)
    return out


def grelha_resumo(rng: random.Random) -> set[str]:
    pre = ["", "por favor, ", "Por favor ", "podes ", "please "]
    verbo = ["resume", "Resume", "resuma", "sumariza", "summarize", "summarise", "faz um resumo de",
             "traduz", "analisa", "lê", "copia", "resumir", "revê"]
    src = ["notas.md", "docs/notas.md", "`notas.md`", "\"notas.md\"", "../notas.md", "/etc/notas.md",
           "notas.txt", "notes.md", "a b.md"]
    cont = ["em 3 bullet points", "em exactamente 3 bullet points", "em exatamente 3 bullets",
            "em três pontos", "em 3 itens", "in exactly 3 bullet points", "into five key points",
            "em 3 frases", "em 3 linhas", "em pelo menos 3 bullets", "em até 3 bullets",
            "em 3 bullets por secção", "em 0 bullets", "em 3 bullets em inglês", "com 3 tópicos",
            "em apenas 2 marcadores", "em 3 pontos-chave", "em 3,5 bullets", ""]
    liga = [" e ", ", ", ", e ", " e depois ", "; ", " and ", " then ", " e não ", " ou "]
    guarda = ["guarda", "grava", "escreve", "salva", "save it", "write it", "guarda-o", "apaga",
              "guarda o resultado", "mostra"]
    prep = [" em ", " no ficheiro ", " to ", " para ", " dentro de "]
    alvo = ["resumo.md", "out/resumo.md", "resumo.txt", "resumo.json", "notas.md", "resumo.docx",
            "`resumo.md`"]
    fim = ["", ".", "!", "?", ". Foca-te nos riscos.", " em inglês.", ", sem números.",
           " e apaga notas.md", ". Depois corre os testes."]
    out = set()
    for _ in range(N):
        c = rng.choice(cont)
        p = rng.choice(pre) + rng.choice(verbo) + " " + rng.choice(src)
        p += (" " + c if c else "") + rng.choice(liga) + rng.choice(guarda) + rng.choice(prep)
        p += rng.choice(alvo) + rng.choice(fim)
        out.add(p)
        # ordens alternativas
        out.add(f"{rng.choice(['escreve', 'grava', 'guarda'])} em {rng.choice(alvo)} um resumo de "
                f"{rng.choice(src)} {rng.choice(cont)}{rng.choice(fim)}")
        out.add(f"cria {rng.choice(alvo)} com um resumo de {rng.choice(src)} "
                f"{rng.choice(cont)}{rng.choice(fim)}")
        out.add(f"resume {rng.choice(src)}{rng.choice(liga)}{rng.choice(guarda)} em "
                f"{rng.choice(alvo)}, {rng.choice(cont)}{rng.choice(fim)}")
    return out


def grelha_criacao(rng: random.Random) -> set[str]:
    verbo = ["cria", "escreve", "gera", "create", "faz"]
    alvo = ["lista.md", "lista.txt", "a.json", "r.docx", "out/l.md", "notas.md"]
    adv = ["", "exactamente ", "exatamente ", "exactly ", "precisamente ", "pelo menos ", "no máximo ",
           "até ", "apenas ", "cerca de ", "mais de "]
    n = ["3", "5", "0", "três", "12", "3.5", "3 a 5", "3 ou 4", "3-5", "3 to 5", "2 até 4"]
    item = ["bullet points", "bullets", "itens", "items", "tópicos", "marcadores", "linhas",
            "secções", "pontos", "frases"]
    resto = ["", " sobre frutas", " por secção", " e a secção Riscos", ", sem a palavra adeus",
             " e pelo menos 3 linhas", " cada", ". Lê notas.md antes.", " com base em notas.md",
             " no formato CSV", " com o texto ola",
             # review 2026-10-09: qualificadores dos itens (não são sítio de obrigação)
             " com frutas tropicais", " sem frutas", " pelo nome", " at most", " no máximo",
             ", com frutas", " with fruit names", " e com frutas", ";", "."]
    out = set()
    for _ in range(N):
        out.add(f"{rng.choice(verbo)} {rng.choice(alvo)} com {rng.choice(adv)}{rng.choice(n)} "
                f"{rng.choice(item)}{rng.choice(resto)}")
        out.add(f"lê notas.md e {rng.choice(verbo)} {rng.choice(alvo)} com {rng.choice(adv)}"
                f"{rng.choice(n)} {rng.choice(item)}{rng.choice(resto)}")
    return out


def pedidos_dos_benches(raiz: Path) -> set[str]:
    out = set()
    for f in [raiz / "experiments/opevo-2026-10-06/bench.py", raiz / "benchmarks/autonomy/runner.py"]:
        if f.exists():
            for n in ast.walk(ast.parse(f.read_text())):
                if isinstance(n, ast.Constant) and isinstance(n.value, str) and FICHEIRO.search(n.value) \
                        and 8 <= len(n.value) <= 300:
                    out.add(n.value)
    return out


def corre(raiz: Path, corpus: list[str]) -> dict:
    with tempfile.TemporaryDirectory() as d:
        i, o = Path(d) / "in.json", Path(d) / "out.json"
        i.write_text(json.dumps(corpus))
        subprocess.run([str(NOVA / ".venv/bin/python"), "-P", str(AQUI / "extract.py"), str(i), str(o)],
                       check=True, env={"PYTHONPATH": str(raiz), "AI_MEMORY": "0", "AI_RAG": "0",
                                        "AI_DOCUMENTS": "0", "PATH": "/usr/bin:/bin"},
                       cwd=str(raiz))
        return json.loads(o.read_text())


ITEM = re.compile(r"\b\d+\s+(?:bullet[ -]?points?|bullets?|items?|t[óo]picos?|marcadores|itens)\b", re.I)
ADV = re.compile(r"\b(?:exactamente|exatamente|precisamente|exactly|precisely)\b", re.I)
ESTRUTURA = ("min_lines:", "min_sections:", "has_section:", "per_line:", "per_section:", "format:",
             "exact_items:", "docx_title:")


def contagem_fechada(req: str, regra: str) -> bool:
    """Oráculo independente do código: cada «N <item>» da regra aparece no
    pedido sem intervalo antes («3 a 5») e só com fim ou pontuação forte
    depois. Escrito por tokens, não com as regex do executive."""
    for parte in regra.split("+"):
        if not parte.startswith("exact_items:"):
            continue
        n = parte.split(":", 1)[1]
        for m in re.finditer(rf"(?<![\w.-]){n}\s+(?:bullet[ -]?points?|bullets?|items?|itens|"
                             r"t[óo]picos?|marcadores)\b", req, re.I):
            antes = req[:m.start()].split()
            if len(antes) >= 2 and antes[-2].isdigit() and antes[-1].lower() in (
                    "a", "ou", "até", "ate", "-", "–", "to", "or"):
                return False
            if antes and re.fullmatch(r"\d+[-–]", antes[-1]):
                return False
            cauda = req[m.end():].lstrip(" \t")
            if cauda and cauda[0] not in ".;!?)\n":
                return False
    return True


def classifica(req: str, a: dict, b: dict) -> list[tuple[str, str]]:
    """[(classe, detalhe)]; classe 'VIOLACAO' é falha."""
    out = []
    if a["deliverables"] != b["deliverables"]:
        out.append(("VIOLACAO", f"entregáveis {a['deliverables']} -> {b['deliverables']}"))
    if a["derived"] != b["derived"]:
        out.append(("VIOLACAO", f"derivados {a['derived']} -> {b['derived']}"))
    ra = {tuple(r) for r in a["requirements"]}
    rb = {tuple(r) for r in b["requirements"]}
    resumo = {x[k] for x in (b["summaries"] or []) for k in ("source", "target")}
    for r in ra - rb:
        if (r[0], r[1], r[2] + " (alvo por decidir)") in rb:
            out.append(("REQUISITO_MARCADO_POR_DECIDIR", f"{r[1]}: {r[2]}"))
        elif r[0] == "content" and r[1] in resumo:
            # forma fechada de resumo: a contagem passa da cláusula genérica
            # (anexada à fonte ou repetida no alvo) para a obrigação do resumo
            out.append(("CLAUSULA_ABSORVIDA_PELO_RESUMO", f"{r[1]}: {r[2]}"))
        else:
            out.append(("VIOLACAO", f"requisito perdido {r}"))
    for r in rb - ra:
        if r[0] == "content" and r[2].endswith(" (alvo por decidir)"):
            if (r[0], r[1], r[2][:-len(" (alvo por decidir)")]) not in ra:
                out.append(("NOVA_CLAUSULA_POR_DECIDIR", f"{r[1]}: {r[2]}"))
        elif r[0] == "content" and r[2].startswith("resumo de ") and b["summaries"]:
            out.append(("NOVO_RESUMO", r[2]))
        elif r[0] == "content" and (ITEM.search(r[2]) or ADV.search(r[2])):
            out.append(("NOVA_CLAUSULA_ITENS_OU_ADVERBIO", r[2]))
        else:
            out.append(("VIOLACAO", f"requisito novo {r}"))
    oa = {tuple(o) for o in a["obligations"]}
    ob = {tuple(o) for o in b["obligations"]}
    for alvo, regra in oa - ob:
        # mais estrita: a regra antiga continua contida numa composta nova do mesmo alvo
        if any(t == alvo and set(regra.split("+")) < set(r2.split("+")) for t, r2 in ob):
            out.append(("REGRA_REFORCADA", f"{alvo}#{regra}"))
        elif not any(t == alvo for t, _ in ob):
            out.append(("REGRA_PARA_UNPROVABLE", f"{alvo}#{regra}"))
        else:
            out.append(("VIOLACAO", f"regra perdida {alvo}#{regra}"))
    for alvo, regra in ob - oa:
        partes = regra.split("+")
        if regra.startswith("exact_items:") and "+summary_of:" in regra and b["summaries"]:
            out.append(("REGRA_RESUMO", f"{alvo}#{regra}"))
        elif any(p.startswith("exact_items:") for p in partes) and ITEM.search(req):
            # E2E 2026-10-09: a contagem anexada à FONTE refutava-a. Uma regra
            # nova sobre uma fonte (de resumo, de derivado, ou nome em posição
            # de complemento «de X») é violação
            fontes = {s for _, ss in b["derived"] for s in ss} | {
                x["source"] for x in (b["summaries"] or [])}
            complemento = re.search(r"\b(?:de|do|da|dos|das|of|from)\s+[`\"'«]?"
                                    + re.escape(alvo), req, re.I)
            if alvo in fontes or complemento:
                out.append(("VIOLACAO", f"contagem na fonte {alvo}#{regra}"))
            elif not contagem_fechada(req, regra):
                # review 2026-10-09: o qualificador/intervalo depois/antes da
                # contagem perdia-se e a regra provava menos do que o pedido
                out.append(("VIOLACAO", f"contagem com cauda ou intervalo {alvo}#{regra}"))
            else:
                out.append(("REGRA_EXACT_ITEMS", f"{alvo}#{regra}"))
        else:
            out.append(("VIOLACAO", f"regra nova {alvo}#{regra}"))
    # derivação: um derivado cujo alvo só tem regras de estrutura deixa de ficar provado
    for alvo, _ in b["derived"]:
        regras = [r for t, r in ob if t == alvo]
        if regras and not any(b["proves"][r] for r in regras):
            out.append(("DERIVADO_SO_ESTRUTURA_PASSA_A_UNPROVEN", f"{alvo}: {regras}"))
    return out


def main():
    rng = random.Random(20261009)
    corpus = sorted(literais_dos_testes(NOVA) | pedidos_dos_benches(NOVA)
                    | grelha_resumo(rng) | grelha_criacao(rng))
    a, b = corre(REF, corpus), corre(NOVA, corpus)
    classes: dict[str, list] = {}
    for req in corpus:
        for c, det in classifica(req, a[req], b[req]):
            classes.setdefault(c, []).append((req, det))
    print(f"corpus: {len(corpus)} pedidos")
    for c, xs in sorted(classes.items()):
        print(f"{c}: {len(xs)}")
        for req, det in xs[:6 if c != 'VIOLACAO' else 50]:
            print(f"   {req[:110]!r} :: {det[:120]}")
    (AQUI / "fuzz_result.json").write_text(json.dumps(
        {"corpus": len(corpus), "classes": {k: len(v) for k, v in classes.items()},
         "violacoes": classes.get("VIOLACAO", [])}, ensure_ascii=False, indent=1))
    sys.exit(1 if classes.get("VIOLACAO") else 0)


if __name__ == "__main__":
    main()

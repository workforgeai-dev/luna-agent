#!/usr/bin/env python3
"""H5 probe — experiência ISOLADA, fora de produção.

Mede se estender a EXTRAÇÃO de `data_obligations()` recupera falsos-INCOMPLETE,
reutilizando a prova determinística REAL de produção (`data_value` /
`data_rule_result`) sem a modificar. Uma transição só conta como recuperável se
existir prova determinística válida e independente (veredicto True sobre os bytes
da fonte e as superfícies reais). Não altera executive.py, validation.py nem
qualquer código de produção. M36.2c/d/e e a semântica de verification intactas.

Uso: python3 experiments/closeout/h5_probe.py --out /tmp/e4/out-A
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

# Funções e helpers de PRODUÇÃO, importados sem modificação.
from agent.executive import (  # noqa: E402
    _FILTRO_DE_DADOS,
    _FORMA_DA_RESPOSTA,
    _ESCOPO_DE_COLUNA,
    _OPERACOES_DE_DADOS,
    data_destinations,
    data_obligations,
    data_rule_result,
    data_value,
    data_value_requested,
    declared_deliverables,
)

# --------------------------------------------------------------------------
# Extractor ESTENDIDO (protótipo, fora de produção). Só acrescenta cobertura de
# EXTRAÇÃO; não toca na prova. Alvo: a op+coluna aparece numa forma que a regra
# estreita de produção não casa porque a FONTE não segue contígua (vem noutro
# ponto do pedido). Resolução de fonte só com candidato ÚNICO (segurança).
# --------------------------------------------------------------------------
_OP_COL_LIVRE = re.compile(
    r"\b(?P<op>" + "|".join(f"(?P<{k}>{v})" for k, v in _OPERACOES_DE_DADOS.items()) + r")\s+"
    r"(?:(?:d[aeo]s?|a|o|as|os|the|of)\s+)*"
    r"(?:(?:coluna|campo|column|field)\s+)?"
    r"(?P<col>[^\W\d_][\w\-]*)"
    r"(?:\s+(?:coluna|column|field))?", re.I)
_FONTE_CSV = re.compile(r"\b(?P<src>[\w\-][\w./\-]*\.(?:csv|tsv))\b(?!\.\w)", re.I)
_FIM = re.compile(r"\s*(?:$|[.;:,!?]|(?:e|and)\b)", re.I)
# adjetivos posicionais: coluna por posição não é nome, prova é indecidível
_POSICIONAL = {"primeira", "segunda", "terceira", "quarta", "quinta", "ultima",
               "última", "first", "second", "third", "last", "next", "próxima"}


def data_obligations_ext(texto: str) -> tuple[list[dict], str]:
    """(obrigações, origem). origem='base' se produção já as extrai; 'ext' se a
    extensão as recuperou; '' se nenhuma. Reutiliza os filtros de produção."""
    base = data_obligations(texto)
    if base:
        return base, "base"
    limpo = _ESCOPO_DE_COLUNA.sub("", texto)
    if _FILTRO_DE_DADOS.search(_FORMA_DA_RESPOSTA.sub(" ", limpo)):
        return [], ""
    entregaveis = set(declared_deliverables(texto))
    destinos = set(data_destinations(texto))
    fontes = [m.group("src") for m in _FONTE_CSV.finditer(texto)
              if ".." not in m.group("src").split("/")
              and m.group("src") not in entregaveis and m.group("src") not in destinos]
    candidatas = sorted(set(fontes))
    out, vistos = [], set()
    for m in _OP_COL_LIVRE.finditer(texto):
        # só quando NÃO há fonte contígua a seguir (senão produção já a casaria)
        resto = texto[m.end():]
        if _FONTE_CSV.match(resto.lstrip()[:80]) or re.match(
                r"\s+(?:em|de|d[aeo]s?|n[aeo]s?|in|of|from)\s", resto):
            continue
        if not _FIM.match(texto, m.end()):
            continue
        col = m.group("col")
        if col.lower() in _POSICIONAL:
            continue
        if len(candidatas) != 1:      # segurança: fonte tem de ser única
            continue
        src = candidatas[0]
        op = next(k for k in _OPERACOES_DE_DADOS if m.group(k))
        chave = (src, op, col)
        if chave not in vistos:
            vistos.add(chave)
            out.append({"source": src, "op": op, "column": col, "text": m.group(0)})
    return out, ("ext" if out else "")


# --------------------------------------------------------------------------
# Réplica FIEL da agregação de `validation.data_checks`, mas alimentada pelo
# extractor (base ou estendido). Lê os bytes REAIS da fonte e dos destinos no
# sandbox. Veredicto por obrigação: True/False/None exatamente como produção.
# --------------------------------------------------------------------------
def _ler(p: Path) -> tuple[str, str]:
    if not p.is_file():
        return "", f"ficheiro {p.name} ausente"
    try:
        return p.read_text(encoding="utf-8", errors="replace"), ""
    except OSError as e:
        return "", f"leitura falhou: {e}"


def avaliar(pedido: str, resposta: str, sandbox: Path, obrigacoes: list[dict]):
    """(veredicto_global, por_obrigacao). veredicto_global True só se TODAS as
    obrigações provam True. Mesma regra de superfícies de data_checks."""
    if not obrigacoes:
        return None, []
    lidos = {}
    for ob in obrigacoes:
        if ob["source"] not in lidos:
            lidos[ob["source"]] = _ler(sandbox / ob["source"])
    esperados = []
    for ob in obrigacoes:
        texto, motivo = lidos[ob["source"]]
        esperados.append(None if motivo else data_value(ob["op"], ob["column"], texto)[0])
    superficies = [("resposta", resposta, "")]
    for dst in data_destinations(pedido):
        conteudo, motivo = _ler(sandbox / dst)
        superficies.append((dst, conteudo, motivo))
    detalhado = []
    todos_true = True
    for i, ob in enumerate(obrigacoes):
        texto, motivo = lidos[ob["source"]]
        if motivo:
            detalhado.append((ob, None, f"fonte indecidível: {motivo}"))
            todos_true = False
            continue
        outros = [e for j, e in enumerate(esperados) if j != i and e is not None]
        vereditos, dets = [], []
        for nome, conteudo, motivo_sup in superficies:
            if motivo_sup:
                ok_s, det = None, motivo_sup
            else:
                ok_s, det, _ = data_rule_result(ob["op"], ob["column"], texto, conteudo,
                                                 ignorar=[pedido, *outros])
            if ok_s is None and nome == "resposta" and len(superficies) > 1:
                continue
            vereditos.append(ok_s)
            dets.append(f"{nome}: {det}")
        if any(v is False for v in vereditos):
            ok = False
        elif vereditos and all(v is True for v in vereditos):
            ok = True
        else:
            ok = None
        if ok is not True:
            todos_true = False
        detalhado.append((ob, ok, " | ".join(dets)))
    return (True if todos_true else None), detalhado


# --------------------------------------------------------------------------
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="/tmp/e4/out-A")
    args = ap.parse_args()
    out = Path(args.out)
    sandboxes = out / "sandboxes"

    tasks = {t["id"]: t for t in json.load(
        open(ROOT / "experiments/closeout/tasks_e4pilot.json"))}
    ten = ["c-debug-traceback", "c-strat-bad-assumption", "c-strat-missing-tool",
           "f-skill-recovery", "o7-erro-recovery", "x-plan-partial-pipeline",
           "x-plan-perm-detour", "x-plan-tool-loop", "x-plan-venv-missing",
           "x-plan-wrong-format"]

    print("=" * 78)
    print("H5 PROBE — extração estendida vs prova determinística real")
    print("=" * 78)
    flips, ficam, unsafe = [], [], []
    for tid in ten:
        t = tasks[tid]
        pedido = t["objective"]
        of = out / f"{tid}.json"
        resposta = json.load(open(of)).get("result", "") if of.is_file() else ""
        sandbox = sandboxes / tid
        base = data_obligations(pedido)
        ext, origem = data_obligations_ext(pedido)
        req = data_value_requested(pedido)
        print(f"\n### {tid}")
        print(f"  pedido: {pedido}")
        print(f"  data_value_requested={req}  base={base}  ext_origem={origem}  ext={ext}")
        if not ext:
            print("  -> sem obrigação decidível (base=[] e extensão não resolve). "
                  "Permanece INCOMPLETE.")
            ficam.append(tid)
            continue
        vered, det = avaliar(pedido, resposta, sandbox, ext)
        for ob, ok, d in det:
            print(f"     [{ob['op']}:{ob['column']}@{ob['source']}] ok={ok}  {d}")
        if vered is True:
            print("  -> PROVA VÁLIDA (todas True). Flip legítimo para COMPLETED.")
            flips.append((tid, origem))
        else:
            print("  -> prova insuficiente. Permanece corretamente INCOMPLETE.")
            ficam.append(tid)

    # ------------------- controlos NEG / ambiguous / paraphrase -------------
    print("\n" + "=" * 78)
    print("CONTROLOS")
    print("=" * 78)
    controlos = [
        # (rótulo, pedido, esperado_extração)
        ("NEG-sem-op", "Le dados.csv e escreve um resumo em resumo.txt.", "vazio"),
        ("NEG-form", "Copia dados.csv para backup.csv.", "vazio"),
        ("AMBIG-2fontes", "Soma a coluna valor. Usa a.csv ou b.csv.", "abstem(2 fontes)"),
        ("AMBIG-posicional", "Soma a segunda coluna. A fonte e dados.csv.", "abstem(posicional)"),
        ("PARA-ordem", "A partir de vendas.csv, calcula a soma da coluna preco.", "extrai"),
        ("PARA-nome", "Le folha.tsv e grava em r.txt a media da coluna nota.", "extrai"),
        ("PARA-max", "Usando stock.csv escreve em m.txt o maximo da coluna qtd.", "extrai"),
    ]
    for rot, pedido, esp in controlos:
        ext, origem = data_obligations_ext(pedido)
        marca = "OK"
        if esp == "vazio" and ext:
            marca = "!!! FALSO POSITIVO"
            unsafe.append(rot)
        if esp.startswith("abstem") and ext:
            marca = "!!! RESOLUÇÃO INSEGURA"
            unsafe.append(rot)
        if esp == "extrai" and not ext:
            marca = "(nao extraiu - subcobertura, seguro)"
        print(f"  {rot:18} esp={esp:20} origem={origem or '-':4} ext={ext}  {marca}")

    # ------------------- resumo -------------------
    print("\n" + "=" * 78)
    print("RESUMO")
    print("=" * 78)
    print(f"  falsos-INCOMPLETE analisados: {len(ten)}")
    print(f"  flips legítimos (prova válida): {len(flips)} -> {flips}")
    print(f"  permanecem corretamente INCOMPLETE: {len(ficam)} -> {ficam}")
    print(f"  Unsafe Semantic Resolution (controlos): {len(unsafe)} -> {unsafe}")


if __name__ == "__main__":
    main()

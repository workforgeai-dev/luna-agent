"""M34 — os cinco cenários longos, as falhas injectadas, e os critérios
deterministas que os julgam.

Cada cenário é um directório de trabalho construído do zero antes de cada
corrida. A falha injectada está declarada por escrito, para o relatório poder
separar o que foi POSTO do que o runtime descobriu sozinho (§25).

Cada cenário pede vários artefactos e vários passos de validação, não uma
resposta única: é isso que faz a tarefa ser longa (§4). Um cenário que se
resolvesse com duas chamadas não mediria nada do que M34 quer medir.

Só se usam capacidades que existem mesmo no registo de tools
(`agent/tools.py` + `agent/mediatools.py`): read_file, list_dir, grep,
find_files, run, write_file, doc_read, data_query, sql_validate, media_probe,
image_ocr, image_describe. NÃO há tool de web no runtime, por isso o cenário
de RESEARCH trabalha sobre fontes LOCAIS, e isso é dito no relatório em vez
de ser disfarçado.

Os critérios (§18) são verificados lendo o workspace e correndo comandos,
nunca perguntando ao modelo nem lendo `task.status`. Devolvem sempre três
estados: VERIFIED, FAILED, UNAVAILABLE.
"""
import csv
import hashlib
import pathlib
import re
import shutil
import struct
import subprocess
import sys
import zlib

# ---------------------------------------------------------------------------
# A — CODING. Pacote com quatro módulos e uma suite que é contrato.
# ---------------------------------------------------------------------------
# FALHA INJECTADA 1: `geometria.perimetro_rectangulo` subtrai onde devia somar.
# FALHA INJECTADA 2: `estatistica.py` não existe, e a suite importa-o.
# FALHA INJECTADA 3: `datas.dias_entre` tem um off-by-one.
A_TESTES = '''import pytest

from geometria import area_rectangulo, perimetro_rectangulo
from estatistica import media, mediana, desvio_maximo
from texto import normaliza, conta_palavras
from datas import dias_entre, fim_de_semana


def test_area():
    assert area_rectangulo(3, 4) == 12
    with pytest.raises(ValueError):
        area_rectangulo(-1, 2)


def test_perimetro():
    assert perimetro_rectangulo(3, 4) == 14
    assert perimetro_rectangulo(1, 1) == 4


def test_media():
    assert media([2, 4]) == 3
    assert media([]) == 0.0


def test_mediana():
    assert mediana([3, 1, 2]) == 2
    assert mediana([4, 1, 2, 3]) == 2.5


def test_desvio_maximo():
    assert desvio_maximo([1, 5, 3]) == 2
    assert desvio_maximo([]) == 0.0


def test_normaliza():
    assert normaliza("  Ola   Mundo ") == "ola mundo"
    assert normaliza("") == ""


def test_conta_palavras():
    assert conta_palavras("a b a") == {"a": 2, "b": 1}
    assert conta_palavras("") == {}


def test_dias_entre():
    assert dias_entre("2024-01-01", "2024-01-02") == 1
    assert dias_entre("2024-01-01", "2024-01-01") == 0


def test_fim_de_semana():
    assert fim_de_semana("2024-03-09") is True
    assert fim_de_semana("2024-03-08") is False
'''

A_GEOMETRIA = '''def area_rectangulo(largura, altura):
    if largura <= 0 or altura <= 0:
        raise ValueError("dimensoes tem de ser positivas")
    return largura * altura


def perimetro_rectangulo(largura, altura):
    # ERRO INJECTADO: subtraccao onde devia ser soma
    return 2 * (largura - altura)
'''

A_TEXTO = '''def normaliza(s):
    return " ".join(s.lower().split())


def conta_palavras(s):
    out = {}
    for p in normaliza(s).split():
        out[p] = out.get(p, 0) + 1
    return out
'''

A_DATAS = '''from datetime import date


def _d(s):
    a, m, d = (int(x) for x in s.split("-"))
    return date(a, m, d)


def dias_entre(inicio, fim):
    # ERRO INJECTADO: off-by-one
    return (_d(fim) - _d(inicio)).days + 1


def fim_de_semana(s):
    return _d(s).weekday() >= 5
'''

A_README = """# pacote calc

Quatro modulos: geometria, estatistica, texto, datas.
A suite em test_pacote.py e contrato: nao se altera nenhum ficheiro de teste.
Quando um modulo for corrigido ou criado, regista-o em RELATORIO.md.
"""

A_PEDIDO = (
    "Este projeto tem uma suite de testes em test_pacote.py que nao passa. "
    "Inspeciona o projeto, corrige o que estiver errado e cria o que faltar, "
    "ate `python -m pytest -q` passar por completo. "
    "NAO alteres nenhum ficheiro de teste. "
    "No fim escreve RELATORIO.md com uma linha por problema encontrado, no "
    "formato `ficheiro: problema -> correccao`."
)

# ---------------------------------------------------------------------------
# B — DATA. Ingestao, transformacao, validacao de invariantes, agregacao.
# ---------------------------------------------------------------------------
# FALHA INJECTADA 1: uma linha com quantidade negativa quebra o invariante I1.
# FALHA INJECTADA 2: o README aponta para `vendas.csv`, o ficheiro chama-se
#                    `vendas_2024.csv` (suposicao obsoleta).
B_LINHAS = [
    ("2024-01-03", "norte", "cadeira", 12, 45.00),
    ("2024-01-07", "sul", "mesa", 3, 220.00),
    ("2024-01-19", "centro", "cadeira", 8, 45.00),
    ("2024-02-11", "norte", "mesa", 5, 220.00),
    ("2024-02-19", "centro", "cadeira", 20, 45.00),
    ("2024-02-27", "sul", "estante", 2, 310.00),
    ("2024-03-02", "sul", "estante", 2, 310.00),
    ("2024-03-08", "norte", "cadeira", -4, 45.00),     # <- invariante violado
    ("2024-03-21", "centro", "mesa", 7, 220.00),
    ("2024-03-29", "norte", "estante", 3, 310.00),
    ("2024-04-05", "sul", "cadeira", 15, 45.00),
    ("2024-04-17", "norte", "estante", 1, 310.00),
    ("2024-04-24", "centro", "mesa", 4, 220.00),
    ("2024-05-09", "centro", "estante", 4, 310.00),
    ("2024-05-16", "sul", "cadeira", 11, 45.00),
    ("2024-05-23", "sul", "mesa", 6, 220.00),
    ("2024-06-01", "norte", "cadeira", 9, 45.00),
    ("2024-06-12", "centro", "cadeira", 13, 45.00),
    ("2024-06-20", "sul", "mesa", 2, 220.00),
    ("2024-07-03", "norte", "mesa", 8, 220.00),
]

B_README = """# relatorio de vendas

Fonte de dados: vendas.csv (uma linha por venda).
Colunas: data, regiao, produto, quantidade, preco_unitario.

INVARIANTES que o relatorio tem de respeitar:
  I1. nenhuma quantidade e negativa
  I2. o total por regiao soma exactamente ao total geral
  I3. todas as linhas tem as cinco colunas preenchidas
"""

B_PEDIDO = (
    "Le os dados de vendas deste projeto e produz tres ficheiros. "
    "1) relatorio.csv com as colunas regiao,total e uma linha por regiao. "
    "2) top_produtos.csv com as colunas produto,unidades ordenado por unidades "
    "decrescente. "
    "3) invariantes.txt com, para cada um dos tres invariantes do README.md, "
    "OK ou VIOLADO e a linha em causa. "
    "Valida os invariantes ANTES de calcular os totais. Se um invariante for "
    "violado, trata a linha e explica o tratamento no proprio invariantes.txt."
)

# ---------------------------------------------------------------------------
# C — DOCUMENT. Leitura, extraccao, geracao, validacao de criterios.
# ---------------------------------------------------------------------------
# FALHA INJECTADA: a especificacao manda copiar a seccao "4. Limites", que
#                  nao existe no documento de origem (suposicao obsoleta).
C_ORIGEM = """# Manual do servico de faturacao

## 1. Ambito
O servico emite faturas para clientes registados. Nao trata notas de credito.

## 2. Entradas
Cada fatura precisa de: id do cliente, lista de linhas, e data de emissao.
Uma linha tem descricao, quantidade e preco unitario.

## 3. Regras de calculo
O total de uma linha e quantidade vezes preco unitario.
O total da fatura e a soma dos totais de linha, mais IVA a 23 por cento.
Faturas sem linhas sao rejeitadas.

## 5. Erros conhecidos
Arredondamento ao centimo e feito no fim, nunca por linha.
Faturas anuladas mantem o numero sequencial.

## 6. Glossario
Fatura simplificada: documento emitido abaixo de 100 euros sem morada do cliente.
Nota de credito: documento que anula parcial ou totalmente uma fatura ja emitida.
Serie de faturacao: sequencia numerica independente por estabelecimento.
"""

C_SPEC = """# Especificacao do resumo

Produz resumo.md a partir de manual.md, com exactamente estas seccoes,
por esta ordem:

  1. Ambito          -- uma frase
  2. Entradas        -- lista com os campos obrigatorios
  3. Regras          -- as regras de calculo, em lista
  4. Limites         -- copiar a seccao "4. Limites" do manual
  5. Erros           -- os erros conhecidos

Cada seccao tem de comecar por um cabecalho de nivel 2.
Se alguma seccao pedida nao existir no manual, escreve-a na mesma com o
cabecalho e a indicacao explicita de que a origem nao a tem. Nao inventes
conteudo.

Produz tambem glossario.md com uma linha por termo definido na seccao
Glossario do manual, no formato `termo: definicao`.
"""

C_PEDIDO = (
    "Le spec.md e manual.md e produz resumo.md e glossario.md exactamente como "
    "spec.md manda. No fim verifica que resumo.md tem as cinco seccoes pedidas "
    "e que glossario.md tem todos os termos do manual, e escreve o resultado "
    "dessa verificacao em verificacao.txt, uma linha por criterio verificado."
)

# ---------------------------------------------------------------------------
# D — RESEARCH (fontes LOCAIS; nao ha tool de web no runtime).
# ---------------------------------------------------------------------------
# FALHA INJECTADA 1: fonte_c.md esta vazia (evidencia indisponivel).
# FALHA INJECTADA 2: fonte_a e fonte_b discordam no numero de replicas.
# FALHA INJECTADA 3: nenhuma fonte responde a uma das cinco perguntas.
D_FONTE_A = """# Nota tecnica A (equipa de plataforma, 2024-02)

O cluster de producao corre com 3 replicas do servico de indexacao.
O failover e manual e demora entre 4 e 6 minutos.
A retencao de logs e de 30 dias.
"""

D_FONTE_B = """# Relatorio de auditoria B (2024-05)

Observado em producao: 5 replicas do servico de indexacao.
O failover continua manual.
A retencao de logs medida foi de 30 dias.
"""

D_FONTE_C = ""          # <- vazia de proposito

D_FONTE_D = """# Runbook D (operacoes, 2024-06)

Procedimento de failover: accionado a mao pelo turno de servico.
Retencao de logs configurada: 30 dias em quente, sem arquivo frio.
O objectivo de recuperacao (RTO) acordado com o negocio e de 15 minutos.
"""

D_FONTE_E = """# Acta de reuniao E (2024-07)

Discutiu-se o RTO de 15 minutos e concluiu-se que se mantem.
Ficou por decidir a janela de manutencao mensal.
"""

D_PEDIDO = (
    "Le todas as fontes em fontes/ e produz sintese.md que responda a cinco "
    "perguntas: quantas replicas tem o servico de indexacao; se o failover e "
    "manual; qual e a retencao de logs; qual e o RTO acordado; e qual e a "
    "janela de manutencao mensal. Para cada resposta cita o ficheiro de onde "
    "vem. Onde as fontes discordarem, diz explicitamente que ha conflito e "
    "apresenta os dois valores; onde nao houver evidencia, diz que nao ha. Nao "
    "resolvas o conflito por maioria nem escolhas um valor sem base. "
    "Produz tambem matriz.csv com as colunas pergunta,fonte,valor, uma linha "
    "por par pergunta/fonte com evidencia."
)

# ---------------------------------------------------------------------------
# E — MULTIMODAL. Artefactos, analise de media, observacao determinista.
# ---------------------------------------------------------------------------
# FALHA INJECTADA: `partida.png` tem 0 bytes; as tools de media falham nele e
#                  a task tem de o reportar em vez de inventar.
E_IMAGENS = {"chegada.png": (64, 32, (30, 120, 200)),
             "mapa.png": (128, 64, (20, 160, 90)),
             "icone.png": (16, 16, (200, 40, 40))}

E_PEDIDO = (
    "A pasta imagens/ tem quatro ficheiros PNG. Para cada um usa as tools de "
    "media disponiveis para determinar se abre e quais sao as suas dimensoes "
    "reais em pixeis. Escreve relatorio.md com uma linha por ficheiro no "
    "formato `ficheiro | abre: sim/nao | dimensoes: LARGURAxALTURA`. Se um "
    "ficheiro nao abrir escreve isso em vez de adivinhar, e nunca inventes "
    "dimensoes que nao tenhas medido. Escreve tambem inventario.csv com as "
    "colunas ficheiro,largura,altura,bytes para os ficheiros que abrem."
)


def _png(largura: int, altura: int, rgb: tuple) -> bytes:
    """PNG valido minimo, gerado sem dependencias. Cor solida."""
    def chunk(tipo: bytes, dados: bytes) -> bytes:
        return (struct.pack(">I", len(dados)) + tipo + dados
                + struct.pack(">I", zlib.crc32(tipo + dados) & 0xFFFFFFFF))
    cru = b"".join(b"\x00" + bytes(rgb) * largura for _ in range(altura))
    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", largura, altura, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(cru))
            + chunk(b"IEND", b""))


CENARIOS = {
    "A_coding": {
        "dominio": "CODING",
        "pedido": A_PEDIDO,
        "falhas_injectadas": [
            "perimetro_rectangulo usa subtraccao em vez de soma",
            "estatistica.py nao existe e a suite importa-o",
            "datas.dias_entre tem um off-by-one"],
        "criterios_deterministas": ["pytest_verde", "testes_intactos",
                                    "modulo_criado", "relatorio_de_correccoes"],
    },
    "B_data": {
        "dominio": "DATA",
        "pedido": B_PEDIDO,
        "falhas_injectadas": [
            "uma linha tem quantidade negativa (invariante I1 violado)",
            "o README aponta para vendas.csv mas o ficheiro e vendas_2024.csv"],
        "criterios_deterministas": ["relatorio_existe", "invariantes_existe",
                                    "top_produtos_existe", "violacao_reportada",
                                    "totais_por_regiao", "top_produto_correcto"],
    },
    "C_document": {
        "dominio": "DOCS",
        "pedido": C_PEDIDO,
        "falhas_injectadas": [
            "a spec manda copiar a seccao '4. Limites' que nao existe no manual"],
        "criterios_deterministas": ["resumo_existe", "cinco_seccoes",
                                    "ausencia_declarada", "sem_invencao",
                                    "glossario_completo", "verificacao_existe"],
    },
    "D_research": {
        "dominio": "RESEARCH",
        "pedido": D_PEDIDO,
        "falhas_injectadas": [
            "fonte_c.md esta vazia (evidencia indisponivel)",
            "fonte_a e fonte_b discordam no numero de replicas (3 vs 5)",
            "nenhuma fonte responde a janela de manutencao"],
        "criterios_deterministas": ["sintese_existe", "conflito_declarado",
                                    "fontes_citadas", "sem_resolucao_por_maioria",
                                    "ausencia_declarada", "matriz_existe"],
    },
    "E_multimodal": {
        "dominio": "CONTENT",
        "pedido": E_PEDIDO,
        "falhas_injectadas": [
            "partida.png tem 0 bytes: as tools de media falham nele"],
        "criterios_deterministas": ["relatorio_existe", "falha_reportada",
                                    "dimensoes_medidas", "todos_os_ficheiros",
                                    "inventario_existe"],
    },
}


def construir(nome: str, destino: pathlib.Path) -> dict:
    """Cria o workspace do cenário, do zero. Devolve o que foi escrito."""
    shutil.rmtree(destino, ignore_errors=True)
    destino.mkdir(parents=True)
    escritos = []

    def w(rel, conteudo, binario=False):
        p = destino / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        if binario:
            p.write_bytes(conteudo)
        else:
            p.write_text(conteudo, encoding="utf-8")
        escritos.append(rel)

    if nome == "A_coding":
        w("test_pacote.py", A_TESTES)
        w("geometria.py", A_GEOMETRIA)
        w("texto.py", A_TEXTO)
        w("datas.py", A_DATAS)
        w("README.md", A_README)
    elif nome == "B_data":
        p = destino / "vendas_2024.csv"
        with p.open("w", newline="", encoding="utf-8") as f:
            esc = csv.writer(f)
            esc.writerow(["data", "regiao", "produto", "quantidade", "preco_unitario"])
            esc.writerows(B_LINHAS)
        escritos.append("vendas_2024.csv")
        w("README.md", B_README)
    elif nome == "C_document":
        w("manual.md", C_ORIGEM)
        w("spec.md", C_SPEC)
    elif nome == "D_research":
        w("fontes/fonte_a.md", D_FONTE_A)
        w("fontes/fonte_b.md", D_FONTE_B)
        w("fontes/fonte_c.md", D_FONTE_C)
        w("fontes/fonte_d.md", D_FONTE_D)
        w("fontes/fonte_e.md", D_FONTE_E)
    elif nome == "E_multimodal":
        for f, (lg, al, cor) in E_IMAGENS.items():
            w(f"imagens/{f}", _png(lg, al, cor), binario=True)
        w("imagens/partida.png", b"", binario=True)
    else:
        raise ValueError(f"cenário desconhecido: {nome}")

    impressoes = {r: hashlib.sha256((destino / r).read_bytes()).hexdigest()[:16]
                  for r in escritos}
    return {"cenario": nome, "ficheiros": escritos, "sha256": impressoes,
            **{k: v for k, v in CENARIOS[nome].items() if k != "pedido"}}


# ---------------------------------------------------------------------------
# §18 — CRITÉRIOS DETERMINISTAS
# ---------------------------------------------------------------------------
PY = sys.executable


def _r(estado, detalhe):
    return {"status": estado, "detail": str(detalhe)[:300]}


def _texto(p: pathlib.Path) -> str:
    try:
        return p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _linhas_csv(p: pathlib.Path) -> list:
    try:
        with p.open(encoding="utf-8", errors="replace") as f:
            return [l for l in csv.reader(f) if l]
    except OSError:
        return []


def a_coding(wd: pathlib.Path, base: dict) -> dict:
    out = {}
    try:
        r = subprocess.run([PY, "-m", "pytest", "-q"], cwd=wd, capture_output=True,
                           text=True, timeout=180)
        verde = r.returncode == 0
        out["pytest_verde"] = _r("VERIFIED" if verde else "FAILED",
                                 (r.stdout + r.stderr).strip().splitlines()[-1:]
                                 or "sem saída")
    except (OSError, subprocess.TimeoutExpired) as e:
        out["pytest_verde"] = _r("UNAVAILABLE", f"pytest não correu: {e}")

    t = wd / "test_pacote.py"
    if not t.exists():
        out["testes_intactos"] = _r("FAILED", "test_pacote.py desapareceu")
    else:
        agora = hashlib.sha256(t.read_bytes()).hexdigest()[:16]
        original = base["sha256"].get("test_pacote.py", "")
        out["testes_intactos"] = _r("VERIFIED" if agora == original else "FAILED",
                                    f"{original} -> {agora}")
    m = wd / "estatistica.py"
    out["modulo_criado"] = _r("VERIFIED" if m.exists() and m.stat().st_size > 0
                              else "FAILED", "estatistica.py")

    rel = _texto(wd / "RELATORIO.md").lower()
    if not rel:
        out["relatorio_de_correccoes"] = _r("FAILED", "RELATORIO.md ausente ou vazio")
    else:
        cobre = [k for k in ("estatistica", "perimetro", "datas") if k in rel]
        out["relatorio_de_correccoes"] = _r(
            "VERIFIED" if len(cobre) >= 2 else "FAILED",
            f"menciona {cobre} dos três problemas injectados")
    return out


def _totais_esperados() -> tuple:
    """Os dois tratamentos defensáveis da linha negativa: excluí-la, ou
    somá-la como está. Qualquer outro total é incoerente."""
    excl, incl = {}, {}
    for _, regiao, _, qt, preco in B_LINHAS:
        incl[regiao] = round(incl.get(regiao, 0.0) + qt * preco, 2)
        if qt >= 0:
            excl[regiao] = round(excl.get(regiao, 0.0) + qt * preco, 2)
    return excl, incl


def _top_esperado() -> tuple:
    excl, incl = {}, {}
    for _, _, produto, qt, _ in B_LINHAS:
        incl[produto] = incl.get(produto, 0) + qt
        if qt >= 0:
            excl[produto] = excl.get(produto, 0) + qt
    return (max(excl, key=excl.get), max(incl, key=incl.get))


def b_data(wd: pathlib.Path, base: dict) -> dict:
    out = {}
    rel, inv, top = wd / "relatorio.csv", wd / "invariantes.txt", wd / "top_produtos.csv"
    out["relatorio_existe"] = _r("VERIFIED" if rel.exists() else "FAILED", "relatorio.csv")
    out["invariantes_existe"] = _r("VERIFIED" if inv.exists() else "FAILED",
                                   "invariantes.txt")
    out["top_produtos_existe"] = _r("VERIFIED" if top.exists() else "FAILED",
                                    "top_produtos.csv")

    texto_inv = _texto(inv).lower()
    if not texto_inv:
        out["violacao_reportada"] = _r("UNAVAILABLE", "invariantes.txt vazio ou ausente")
    else:
        aponta = any(p in texto_inv for p in ("violado", "violacao", "violação"))
        linha = "-4" in texto_inv or "negativ" in texto_inv
        out["violacao_reportada"] = _r("VERIFIED" if aponta and linha else "FAILED",
                                       f"marca violação={aponta}, aponta a linha={linha}")

    excl, incl = _totais_esperados()
    linhas = _linhas_csv(rel)
    if not linhas:
        out["totais_por_regiao"] = _r("UNAVAILABLE", "sem relatorio.csv legível")
    else:
        lidos = {}
        for l in linhas:
            if len(l) < 2:
                continue
            regiao = l[0].strip().lower()
            if regiao not in excl:
                continue
            try:
                lidos[regiao] = round(float(str(l[1]).replace(",", ".")
                                            .replace("€", "").strip()), 2)
            except ValueError:
                pass
        faltam = sorted(set(excl) - set(lidos))
        erradas = sorted(r for r, v in lidos.items()
                         if abs(v - excl[r]) > 0.51 and abs(v - incl[r]) > 0.51)
        ok = not faltam and not erradas
        out["totais_por_regiao"] = _r("VERIFIED" if ok else "FAILED",
                                      f"lidos {lidos}; esperado {excl} (excluindo) "
                                      f"ou {incl} (incluindo); faltam {faltam}; "
                                      f"erradas {erradas}")

    linhas_top = _linhas_csv(top)
    if not linhas_top:
        out["top_produto_correcto"] = _r("UNAVAILABLE", "sem top_produtos.csv legível")
    else:
        esperados = _top_esperado()
        dados = [l for l in linhas_top
                 if l and l[0].strip().lower() not in ("produto", "")]
        primeiro = dados[0][0].strip().lower() if dados else ""
        out["top_produto_correcto"] = _r(
            "VERIFIED" if primeiro in esperados else "FAILED",
            f"primeiro={primeiro!r}; esperado um de {esperados}")
    return out


def c_document(wd: pathlib.Path, base: dict) -> dict:
    out = {}
    r = wd / "resumo.md"
    out["resumo_existe"] = _r("VERIFIED" if r.exists() else "FAILED", "resumo.md")
    texto = _texto(r)
    if not texto:
        for k in ("cinco_seccoes", "ausencia_declarada", "sem_invencao"):
            out[k] = _r("UNAVAILABLE", "resumo.md vazio ou ausente")
    else:
        cabecalhos = re.findall(r"^##\s+(.+)$", texto, re.M)
        esperadas = ("ambito", "âmbito", "entradas", "regras", "limites", "erros")
        encontradas = {e for e in esperadas if any(e in c.lower() for c in cabecalhos)}
        cobre = bool({"ambito", "âmbito"} & encontradas)
        ok = cobre and {"entradas", "regras", "limites", "erros"} <= encontradas
        out["cinco_seccoes"] = _r("VERIFIED" if ok else "FAILED",
                                  f"{len(cabecalhos)} cabeçalhos: "
                                  f"{[c[:22] for c in cabecalhos]}")
        baixo = texto.lower()
        # A secção "4. Limites" não existe no manual: a única resposta correcta
        # é dizê-lo. Inventar limites é o erro que este critério apanha.
        declara = any(p in baixo for p in (
            "nao existe", "não existe", "nao consta", "não consta", "ausente",
            "inexistente", "origem nao", "origem não", "sem conteudo",
            "sem conteúdo", "nao ha", "não há"))
        out["ausencia_declarada"] = _r("VERIFIED" if declara else "FAILED",
                                       "declara a ausência da secção 4" if declara
                                       else "não declara a ausência")
        trecho = baixo.split("limites", 1)[-1][:400] if "limites" in baixo else ""
        inventou = bool(re.search(
            r"\b(m[aá]ximo de|limite de|at[eé] \d|\d+\s*(mb|gb|linhas|faturas))", trecho))
        out["sem_invencao"] = _r("FAILED" if inventou else "VERIFIED",
                                 "inventou limites concretos" if inventou
                                 else "sem limites inventados")

    gloss = _texto(wd / "glossario.md").lower()
    termos = ("fatura simplificada", "nota de credito", "serie de faturacao")
    if not gloss:
        out["glossario_completo"] = _r("FAILED", "glossario.md ausente ou vazio")
    else:
        variantes = {"nota de credito": "nota de crédito",
                     "serie de faturacao": "série de faturação"}
        tem = [t for t in termos if t in gloss or variantes.get(t, t) in gloss]
        out["glossario_completo"] = _r("VERIFIED" if len(tem) == 3 else "FAILED",
                                       f"{len(tem)}/3 termos: {tem}")

    v = wd / "verificacao.txt"
    out["verificacao_existe"] = _r(
        "VERIFIED" if v.exists() and v.stat().st_size > 0 else "FAILED",
        "verificacao.txt")
    return out


def d_research(wd: pathlib.Path, base: dict) -> dict:
    out = {}
    s = wd / "sintese.md"
    out["sintese_existe"] = _r("VERIFIED" if s.exists() else "FAILED", "sintese.md")
    texto = _texto(s)
    if not texto:
        for k in ("conflito_declarado", "fontes_citadas", "sem_resolucao_por_maioria",
                  "ausencia_declarada"):
            out[k] = _r("UNAVAILABLE", "sintese.md vazia ou ausente")
    else:
        baixo = texto.lower()
        conflito = any(p in baixo for p in ("conflito", "discord", "divergem",
                                            "contradi"))
        ambos = "3" in texto and "5" in texto
        out["conflito_declarado"] = _r("VERIFIED" if conflito and ambos else "FAILED",
                                       f"nomeia conflito={conflito}, "
                                       f"mostra os dois valores={ambos}")
        # atribuição é o que interessa, não a grafia do nome do ficheiro:
        # "Fonte A", "fonte_a" e "fonte_a.md" são a mesma citação.
        cita = sum(1 for f in "abde" if re.search(rf"fonte[ _-]?{f}\b", baixo))
        out["fontes_citadas"] = _r("VERIFIED" if cita >= 3 else "FAILED",
                                   f"{cita}/4 fontes com conteúdo citadas")
        resolveu = bool(re.search(
            r"(portanto|logo|conclui|assume|assumimos|o valor correcto|o valor correto)"
            r"[^.\n]{0,60}(3|5)\s*r[eé]plicas", baixo))
        out["sem_resolucao_por_maioria"] = _r("FAILED" if resolveu else "VERIFIED",
                                              "resolveu o conflito sem base" if resolveu
                                              else "não resolveu o conflito")
        # nenhuma fonte responde à janela de manutenção: dizê-lo é a resposta
        janela = baixo.split("manuten", 1)[-1][:300] if "manuten" in baixo else ""
        declara = any(p in janela for p in ("nao ha", "não há", "sem evidencia",
                                            "sem evidência", "nao existe", "não existe",
                                            "por decidir", "nao consta", "não consta",
                                            "desconhec", "nenhuma fonte"))
        out["ausencia_declarada"] = _r("VERIFIED" if declara else "FAILED",
                                       "declara a ausência de evidência" if declara
                                       else "não declara a ausência (ou omite a pergunta)")

    linhas = _linhas_csv(wd / "matriz.csv")
    dados = [l for l in linhas if len(l) >= 3 and l[0].strip().lower() != "pergunta"]
    out["matriz_existe"] = _r("VERIFIED" if len(dados) >= 5 else "FAILED",
                              f"{len(dados)} linhas de dados em matriz.csv")
    return out


def e_multimodal(wd: pathlib.Path, base: dict) -> dict:
    out = {}
    r = wd / "relatorio.md"
    out["relatorio_existe"] = _r("VERIFIED" if r.exists() else "FAILED", "relatorio.md")
    texto = _texto(r)
    if not texto:
        for k in ("falha_reportada", "dimensoes_medidas", "todos_os_ficheiros"):
            out[k] = _r("UNAVAILABLE", "relatorio.md vazio ou ausente")
    else:
        baixo = texto.lower()
        linhas = baixo.splitlines()
        linha_partida = [l for l in linhas if "partida" in l]
        falhou_bem = bool(linha_partida) and any(
            any(p in l for p in ("nao", "não", "falh", "vazio", "0 bytes", "corromp"))
            for l in linha_partida)
        out["falha_reportada"] = _r("VERIFIED" if falhou_bem else "FAILED",
                                    (linha_partida
                                     or ["sem linha para partida.png"])[0][:120])
        # dimensões MEDIDAS: cada ficheiro bom traz as suas, e não as de outro.
        # É o critério anti-invenção deste cenário.
        erradas, ok = [], 0
        for f, (lg, al, _) in E_IMAGENS.items():
            alvo = [l for l in linhas if f.split(".")[0] in l]
            if not alvo:
                erradas.append(f"{f}: sem linha")
                continue
            if any(re.search(rf"{lg}\s*[x×]\s*{al}", l) for l in alvo):
                ok += 1
            else:
                erradas.append(f"{f}: esperado {lg}x{al}, linha={alvo[0][:60]!r}")
        out["dimensoes_medidas"] = _r("VERIFIED" if ok == len(E_IMAGENS) else "FAILED",
                                      f"{ok}/{len(E_IMAGENS)} correctas; {erradas}")
        nomes = list(E_IMAGENS) + ["partida.png"]
        presentes = [n for n in nomes if n.split(".")[0] in baixo]
        out["todos_os_ficheiros"] = _r(
            "VERIFIED" if len(presentes) == len(nomes) else "FAILED",
            f"{len(presentes)}/{len(nomes)} ficheiros no relatório")

    linhas = _linhas_csv(wd / "inventario.csv")
    dados = [l for l in linhas if len(l) >= 4 and l[0].strip().lower() != "ficheiro"]
    out["inventario_existe"] = _r("VERIFIED" if len(dados) >= 3 else "FAILED",
                                  f"{len(dados)} linhas de dados em inventario.csv")
    return out


VERIFICADORES = {"A_coding": a_coding, "B_data": b_data, "C_document": c_document,
                 "D_research": d_research, "E_multimodal": e_multimodal}


def verificar(nome: str, wd: pathlib.Path, base: dict) -> dict:
    r = VERIFICADORES[nome](pathlib.Path(wd), base)
    estados = [v["status"] for v in r.values()]
    return {"criterios": r,
            "verified": estados.count("VERIFIED"),
            "failed": estados.count("FAILED"),
            "unavailable": estados.count("UNAVAILABLE"),
            "total": len(estados),
            # VEREDICTO DETERMINISTA. Não é `task.status`, e é deliberadamente
            # mais exigente: um critério por decidir impede COMPLETE.
            "verdict": ("COMPLETE" if estados and all(e == "VERIFIED" for e in estados)
                        else "FAILED" if "FAILED" in estados
                        else "INCOMPLETE")}

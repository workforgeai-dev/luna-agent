"""LUNA EXECUTIVE (missão M10): estado cognitivo estruturado da missão, ACIMA
da execução existente — nunca a substitui. Coordena TaskManager/AgentRuntime/
TeamCoordinator/Broker/PolicyEngine; não é um segundo scheduler, um segundo
sistema de plano, de validação ou de memória.

Vive em `task.context["executive"]` — mesmo padrão de `task.context["team"]`
em agent/team.py (auditoria M10 Fase 0: é o artefacto mais próximo que já
existe). Desaparece com o lifecycle da Task; memória de longo prazo continua
exclusivamente em agent/memory.py, sujeita à sua própria governance — este
módulo NUNCA escreve lá (missão M10 Fase 4).

Campos deliberadamente mínimos (missão M10 Fase 1): só o que a auditoria
mostrou estar em falta. NÃO duplicados aqui, porque já existem noutro lado
e o Executive lê-os por referência: `plan` (Task.plan), `decisions` (por
passo em Step.decision; do broker em task.context["exec_plan"]), `evidence`
(Step.output/task.context["retrieved_sources"]), `validation` (Task.validation),
`models_used`/`tools_used` (Task.agents/Task.model/Task.tools).
"""
from __future__ import annotations

import bisect
import re
import time
import unicodedata
from dataclasses import asdict, dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any

GOAL_CONFIDENCE = ("KNOWN", "INFERRED", "AMBIGUOUS", "UNKNOWN")
UNCERTAINTY = ("KNOWN", "SUPPORTED", "INFERRED", "UNCERTAIN", "UNKNOWN", "CONFLICTING")
COMPLETION_STATE = ("IN_PROGRESS", "COMPLETE", "PARTIAL", "BLOCKED", "FAILED",
                    "UNCERTAIN", "CONFLICTING")

# success criteria mínimos por domínio (routing.py::Route.intent) — missão M10
# Fase 3. Determinístico, sem LLM (Fase 22: preferir lógica determinística
# quando chega). Não inventa um segundo critério de verificação: só NOMEIA,
# antes da execução, o que agent/validation.py::validate() já vai medir
# objectivamente depois (pytest/py_compile/media checks/passos sem falha).
_SUCCESS_CRITERIA_BY_DOMAIN = {
    "CODING": ["testes automatizados passam", "comportamento pedido funciona"],
    "DATA": ["cálculo/validação de dados confirmado de forma independente"],
    "RESEARCH": ["perguntas necessárias respondidas", "fontes verificáveis citadas"],
    "DOCS": ["artefacto existe", "conteúdo validado contra o pedido"],
    "SECURITY": ["análise pedida concluída", "achados validados"],
    "OSINT": ["achados verificáveis, com proveniência"],
    "CONTENT": ["artefacto de media existe e decodifica correctamente"],
}
_DEFAULT_SUCCESS_CRITERIA = ["execução concluída sem falhas não corrigidas"]

# Task.status -> completion_state quando a task termina (missão M10 Fase 15,
# versão mínima: só REFLECTE a decisão já tomada por runtime.py/validation.py,
# nunca decide sozinho — evita um segundo sistema de stop conditions).
_VERDICT_TO_COMPLETION = {"PASS": "COMPLETE", "EXECUTED": "COMPLETE",
                          "PARTIAL": "PARTIAL", "FAIL": "FAILED"}


@dataclass
class ExecutiveState:
    goal: str = ""
    goal_confidence: str = "UNKNOWN"           # KNOWN|INFERRED|AMBIGUOUS|UNKNOWN
    success_criteria: list[str] = field(default_factory=list)
    open_questions: list[str] = field(default_factory=list)
    uncertainty: str = "UNKNOWN"               # ver UNCERTAINTY
    completion_state: str = "IN_PROGRESS"      # ver COMPLETION_STATE
    current_phase: str = "PLANNING"
    next_action: str = ""
    recovery_actions: list[dict] = field(default_factory=list)
    last_updated: float = field(default_factory=time.time)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "ExecutiveState":
        known = set(cls.__dataclass_fields__)
        return cls(**{k: v for k, v in (d or {}).items() if k in known})


def state(task) -> dict:
    """Estado partilhado em task.context['executive'] — mesmo padrão de
    agent/team.py::_team_state. Cria com omissões na primeira leitura."""
    return task.context.setdefault("executive", ExecutiveState().to_dict())


# M35 — ENTREGÁVEIS DECLARADOS, por parsing determinístico. Sem LLM: um nome
# de ficheiro é uma string literal no pedido, e extrair uma string literal com
# um modelo é caro, lento e menos fiável do que uma regex.
#
# A regra é conservadora por desenho: um ficheiro só conta como entregável se
# o pedido o nomear DEPOIS de um verbo de criação, dentro da mesma frase
# (janela de caracteres). Sem isto, "a suite em test_pacote.py nao passa"
# produzia o critério "test_pacote.py existe" — um ficheiro de ENTRADA que
# ninguém pediu para criar, trivialmente satisfeito, a inflar a contagem de
# critérios verificados sem provar nada. Um falso positivo aqui é pior do que
# um falso negativo: inventa um entregável que o utilizador nunca pediu.
_EXTENSOES_DE_ENTREGAVEL = (
    "md|markdown|rst|adoc|txt|csv|tsv|json|ya?ml|toml|ini|xml|html?|py|sh|sql|pdf|log|xlsx|docx")
# `\b` no fim casava "RELATORIO.md" DENTRO de "RELATORIO.md.bak": pedir uma
# cópia de segurança gerava o critério de um entregável que ninguém pediu, e a
# task falhava por não escrever o ficheiro errado. `(?!\.\w)` rejeita só quando
# o que se segue é outra extensão — "escreve RELATORIO.md." no fim de uma
# frase continua a casar.
# Fase 3: a 1.ª letra é qualquer `\w` («Índice.md»); só ASCII, o nome sumia e
# um run vazio concluía. Os diacríticos combinantes (NFD, U+0300–U+036F) não
# são `\w`: sem eles «I\u0301ndice.md» virava o entregável «ndice.md»
class _NomesDeFicheiro:
    r"""Uma regex de nomes de ficheiro, sem o custo quadrático (2026-10-13).

    Com `finditer`/`search`/`sub` do `re`, cada `\w` de uma sequência como
    «X.X.X.…» é um início possível, e o `[…]*` guloso percorre o resto da
    sequência a partir de cada um: O(n²). Com 20 KB eram 25 s, e a regex corre
    ~150 vezes por task. Aqui só se tenta o 1.º início válido (`inicio`) de
    cada sequência maximal de caracteres da `classe`, com `endpos` no fim da
    sequência. É EQUIVALENTE: os fins válidos (`.ext`, `\b`, `(?!\.\w)`) não
    dependem do início, por isso um início posterior que case também faz casar
    o 1.º (com o fim mais longo, que o guloso escolhe), e depois desse fim não
    sobra nenhum fim válido na sequência. No fim da sequência o carácter
    seguinte não é da classe (nem `\w`, nem `.`), por isso `endpos` não muda
    `\b` nem o lookahead. Os `Match` são os do `re` (`string`, `start`,
    `group`). Equivalência verificada por fuzz diferencial
    (`experiments/recursos-2026-10-13/equiv_nomes.py`)."""

    def __init__(self, regex: re.Pattern, classe: str = r"\w\u0300-\u036f.\-/", inicio: str = r"\w"):
        self._re = regex
        self._sequencia = re.compile(rf"[{classe}]++")
        self._inicio = re.compile(inicio)
        self.pattern = regex.pattern            # embutida noutras regexes (`pattern[2:]`)

    def finditer(self, texto: str, pos: int = 0):
        for s in self._sequencia.finditer(texto, pos):
            if (i := self._inicio.search(texto, s.start(), s.end())) and (
                    m := self._re.match(texto, i.start(), s.end())):
                yield m

    def search(self, texto: str, pos: int = 0):
        return next(self.finditer(texto, pos), None)

    def sub(self, repl: str, texto: str) -> str:
        partes, i = [], 0
        for m in self.finditer(texto):
            partes += [texto[i:m.start()], repl]
            i = m.end()
        return "".join(partes) + texto[i:]

    def fullmatch(self, texto: str):
        return self._re.fullmatch(texto)        # só a posição 0: linear

    def match(self, texto: str):
        return self._re.match(texto)


_FICHEIRO_NOMEADO = _NomesDeFicheiro(re.compile(
    rf"\b(\w[\w\u0300-\u036f.\-/]*\.(?:{_EXTENSOES_DE_ENTREGAVEL}))\b(?!\.\w)", re.I))
# O que vem IMEDIATAMENTE antes do nome, quando é sintaxe de caminho. A regex
# acima só começa a casar num alfanumérico, por isso "../../segredos/x.json"
# era capturado como "segredos/x.json" — um caminho de fuga a passar por
# relativo e limpo. O prefixo truncado é reconstruído aqui para se poder
# decidir sobre ele: `./` é inofensivo, `../`, `~/` e `/` não são.
# Fase 3: também um caminho (acaba em `/`, `\` ou `~`) colado a uma aspa de
# abertura (`../"x.txt"`, `out/"c.txt"`); o grupo não inclui a aspa.
_PREFIXO_TRUNCADO = re.compile(r"[\w.\-/\\~]+$|[\w.\-/\\~]*[/\\~](?=[«\"“„‘'`”「『‹›»’‚＂〈《″]$)")
# o prefixo que o HEAD (5ea9001) via: o que ele mantinha como entregável nunca
# pode passar a descartável (verifier r10)
_PREFIXO_HEAD = re.compile(r"[\w.\-/\\~]+$")
# Fase 3: citação (aspas coladas; ' só sem letra antes) que acaba num nome. A
# regex de nomes não tem espaços, por isso em 'cria "meu ficheiro.txt"' só via
# «ficheiro.txt»: o trabalho certo dava FAILED e um ficheiro.txt qualquer
# COMPLETED. Um nome que é só PARTE de uma citação não é entregável: o nome
# verdadeiro é ambíguo (nome com espaços, comando, frase): vira requisito
# `ambiguous`, sem via de prova (INCOMPLETE). Só largá-lo não chegava: sem
# entregável nenhum, um `run("true")` concluía.
# Fase 2C (2026-10-13): delimitadores trocados ou de outras línguas (”…“, “…“,
# ”…”, »…«, ›…‹, ‹…›, 「…」, 『…』) não podem fazer desaparecer a obrigação:
# `cria ”meu ficheiro.txt“` lia «ficheiro.txt» como entregável limpo. Nos pares
# novos o conteúdo não tem aspas nenhumas: »…« e ”…“ também são o texto ENTRE
# duas citações («"a" e b.txt"…»), que assim nunca passa por uma.
_ASPAS = "\"'`«»“”„‘’‚「」『』‹›＂〈〉《》″"
_PARES_NOVOS = (("”", "“"), ("“", "“"), ("”", "”"), ("»", "«"), ("‹", "›"), ("›", "‹"), ("「", "」"),
                ("『", "』"),
                # verifier 2026-10-13: mistos de teclado/autocorrecção e outros sistemas
                ('"', "”"), ("“", '"'), ("‘", "'"), ("’", "’"), ("‚", "‘"), ("‚", "’"), ("«", "«"),
                ("»", "»"), ("＂", "＂"), ("〈", "〉"), ("《", "》"), ("″", "″"))
_PARES_DE_ASPAS = (('"', '"'), ("«", "»"), ("“", "”"), ("„", "“"), ("„", "”"), ("‘", "’"), ("`", "`"),
                   ("'", "'")) + _PARES_NOVOS
_CITACAO_COM_NOME = re.compile("|".join(
    ("(?<!\\w)'" if a == "'" else re.escape(a))
    + f"[^{re.escape(_ASPAS if (a, f) in _PARES_NOVOS else f)}\\n]{{1,255}}?"
    + f"\\.(?:{_EXTENSOES_DE_ENTREGAVEL})(?={re.escape(f)})"
    for a, f in _PARES_DE_ASPAS), re.I)
_VERBO_DE_CRIACAO = re.compile(
    r"\b(escrev\w*|cria\w*|gera\w*|produz\w*|grav\w*|guard\w*|export\w*|"
    r"regist\w*|document\w*|actualiz\w*|atualiz\w*|"
    # inglês: um pedido em inglês produzia silenciosamente zero entregáveis
    r"writ\w*|creat\w*|generat\w*|produc\w*|sav\w*|export\w*|record\w*)\b", re.I)
# "Não escrevas nada em producao.py" tem um verbo de criação e um nome de
# ficheiro, e é uma PROIBIÇÃO. Sem isto, obedecer à instrução produzia um
# critério "entregável producao.py existe" que a obediência refutava: a task
# acabava FAILED por ter feito exactamente o que lhe foi dito. É o defeito de
# M35 ao contrário, e um falso entregável é pior do que nenhum.
_NEGACAO = re.compile(r"\b(n[ãa]o|nunca|jamais|sem|evita\w*|proib\w*|"
                      r"don'?t|do not|never|avoid|without)\b", re.I)
_JANELA_DE_CRIACAO = 140
_JANELA_DE_NEGACAO = 30
# GARANTIA DE ESTADO. «Garante/assegura que existe X» pede o MESMO resultado que
# «cria X»: deixar o mundo com X presente. É criação idempotente, não
# observação, ao contrário de «verifica/confirma que existe X», que só OBSERVA e
# nunca deve inventar um entregável. A âncora `exist\w*` colada ao verbo é o que
# separa os dois casos e o que impede o SUBSTANTIVO «garantia» («a garantia do
# produto está em contrato.pdf») de gerar um falso entregável. «Garante que NÃO
# existe X» fica de fora por construção: o «não» entre `que` e `existe` quebra a
# âncora; e um «não» antes do verbo é apanhado pela MESMA guarda `_NEGACAO` que
# protege qualquer verbo de criação. Só pré-nominal («... que existe X»): a forma
# pós-nominal («que X existe») é mais rara e mais próxima da precondição, fica de
# fora para não alargar a ambiguidade. Um falso positivo aqui continua a ser pior
# do que um falso negativo (ver nota de M35 acima).
_GARANTE_EXISTENCIA = re.compile(
    r"\b(?:garant\w*|assegur\w*)\s+(?:que\s+)?(?:j[áa]\s+)?exist\w*", re.I)
# Quanto se olha para trás à procura do prefixo truncado. Só se procura aqui
# uma de três respostas — nada, "./", ou outra coisa — e nenhum caminho de
# fuga precisa de 64 caracteres para se declarar: qualquer prefixo mais longo
# cai na terceira, que é a que descarta. Ver a nota na chamada.
_JANELA_DE_PREFIXO = 64

# B3 (closeout §39): «Converte clientes.csv em clientes.json» não tem verbo de
# criação e saía sem entregável, sem derivado e sem obrigação — qualquer
# clientes.json, ou nenhum, dava COMPLETED. Reconhece-se VERBO [≤30 car.] FONTE
# (em|para|to|into|as|in) [artigo] [ficheiro] ALVO, ou FONTE … verbo de criação
# … ALVO (`_ligado_por_criacao`), na mesma frase: o alvo passa a entregável e a obrigação de conteúdo é a própria
# conversão (`content_rule`), provada contra a fonte ou UNPROVABLE.
_VERBO_DE_CONVERSAO = re.compile(
    r"\b(convert\w*|convers\w*|transform\w*|normaliz\w*|extra[ií]\w*|extract\w*)\b", re.I)
_LIGACAO_DE_CONVERSAO = re.compile(
    r"\s+(?:em|para|to|into|as|in)\s+(?:(?:o|um|uma|a|the|an)\s+)?"
    r"(?:(?:ficheiro|arquivo|file)\s+)?", re.I)
_JANELA_DE_CONVERSAO = 30
# «converte X em Y, mas deixa de fora a coluna idade»: a regra compara Y com a
# conversão INTEGRAL de X e refutava (FAILED) exactamente o que foi pedido. Uma
# restrição em qualquer ponto do pedido tira a regra à conversão: UNPROVABLE,
# nunca FAILED nem prova.
_RESTRICAO_DE_CONVERSAO = re.compile(
    r"\b(mas|excep\w*|exce[pt]\w*|menos|s[óo]|apenas|somente|omit\w*|filtr\w*|"
    r"exclu\w*|remov\w*|retir\w*|agreg\w*|resum\w*|agrup\w*|"
    r"only|but|exclud\w*|filter\w*|drop\w*|aggregat\w*|group\w*)\b", re.I)
# Restrição escrita fora do vocabulário de cada parser: «Ignora a coluna
# idade.», «Deixa o cabeçalho de fora.», «Salvo o livro.», «No máximo 3
# linhas.». A regra derivada (conversão, ordenação, contagem, valor de dados)
# prova a relação INTEGRAL com a fonte: dava COMPLETED a quem ignorou a
# restrição e FAILED a quem obedeceu. Partilhado pelos quatro parsers, no
# pedido inteiro (sem os nomes de ficheiro: «ultimos.csv») como os vocabulários
# próprios; só tira regras, nunca as cria.
_RESTRICAO_COMUM = re.compile(
    r"\b(?:ignor\w*|desconsider\w*|descart\w*|omit\w*|exclu\w*|remov\w*|retir\w*|"
    r"elimin\w*|esque[cç]\w*|salt(?:a|ar|ando|e|em|es)|salvo|exce[pt]\w*|"
    r"tir(?:a|ar|ando|e|em|es)|apag\w*|cort(?:a|ar|ando|e|em|es)|fora|de\s+parte|"
    r"a\s+menos\s+que|desde\s+que|(?:primeir|[úu]ltim)[oa]s|limit(?:a|ar|e)\s+a|"
    r"no\s+m[áa]ximo|at[ée]\s+(?:\d+|[àa]|ao)|exa?c?tamente\s+\d+|menos\s+de\s+\d+|"
    r"top\s+\d+|max\.?\s+\d+|leave\s+out|"
    r"skip\w*|disregard\w*|discard\w*|unless|at\s+most|drop\w*)\b", re.I)


def _restricao_comum(texto: str) -> bool:
    return bool(_RESTRICAO_COMUM.search(_FICHEIRO_NOMEADO.sub(" ", texto)))


# «Copia o ficheiro "sem dados.txt" para b.txt»: o nome citado não é restrição
_NOME_CITADO = re.compile(
    rf"[«\"“'`][^«»\"“”'`\n]{{1,255}}\.(?:{_EXTENSOES_DE_ENTREGAVEL})[»\"”'`]", re.I)


def copy_restricted(texto: str) -> bool:
    """A cópia pedida não é integral? «Copia a.txt para b.txt. Ignora a
    primeira linha.», «… sem a primeira linha», «Copia apenas a segunda linha…»:
    `sha(alvo) == sha(fonte)` prova a cópia INTEGRAL e dava COMPLETED a quem
    ignorou a restrição. Mesmos vocabulários da conversão, no pedido inteiro
    sem os nomes de ficheiro; só tira a prova (INCOMPLETE), nunca a cria."""
    texto = _FICHEIRO_NOMEADO.sub(" ", _NOME_CITADO.sub(" ", texto or ""))
    return bool(_RESTRICAO_DE_CONVERSAO.search(texto) or _RESTRICAO_COMUM.search(texto)
                or _NEGACAO.search(texto))


def _ligado_por_criacao(entre: str) -> bool:
    """«converte X e grava o resultado em Y», «converte X, gerando Y», «converte
    X em JSON e guarda como Y»: na mesma frase, sem negação, e o verbo mais
    próximo de Y é de criação. Y já era entregável por esse verbo; sem isto não
    tinha obrigação de conversão e qualquer Y completava (verifier B3)."""
    criacao = list(_VERBO_DE_CRIACAO.finditer(entre))
    if (not criacao or len(entre) > _JANELA_DE_CRIACAO or _FIM_DE_FRASE.search(entre)
            or _NEGACAO.search(entre)):
        return False
    return not _VERBO_DE_LEITURA.search(entre, criacao[-1].end())


def conversions(texto: str) -> list[dict]:
    """`[{"source", "target", "pos"}]` das conversões que o pedido declara.

    A fonte leva o prefixo de caminho que a regex de nomes truncou
    («../x.csv», «/var/x.csv»): assim uma fonte fora do workspace continua a
    declarar a conversão, e é `content_rule` que a recusa como improvável —
    descartá-la aqui apagava o entregável e a obrigação com ela."""
    texto = texto or ""
    nomes = list(_FICHEIRO_NOMEADO.finditer(texto))
    out = []
    for fonte, alvo in zip(nomes, nomes[1:]):
        if not (_LIGACAO_DE_CONVERSAO.fullmatch(texto, fonte.end(), alvo.start())
                or _ligado_por_criacao(texto[fonte.end():alvo.start()])):
            continue
        inicio = max(0, fonte.start() - _JANELA_DE_CONVERSAO - 20)
        verbos = list(_VERBO_DE_CONVERSAO.finditer(texto, inicio, fonte.start()))
        if not verbos:
            continue
        verbo = verbos[-1]
        entre = texto[verbo.end():fonte.start()]
        # a fonte é o PRIMEIRO ficheiro depois do verbo: em «converte a.csv em
        # a.json e grava um resumo em r.txt», a.json não é fonte de r.txt
        if (len(entre) > _JANELA_DE_CONVERSAO or _FIM_DE_FRASE.search(entre)
                or _FICHEIRO_NOMEADO.search(entre)
                or _NEGACAO.search(entre)
                or _NEGACAO.search(texto[max(0, verbo.start() - _JANELA_DE_NEGACAO):
                                         verbo.start()])):
            continue
        truncado = _PREFIXO_TRUNCADO.search(
            texto[max(0, fonte.start() - _JANELA_DE_PREFIXO):fonte.start()])
        prefixo = truncado.group(0) if truncado and truncado.group(0) != "./" else ""
        if fonte.group(1) == alvo.group(1):
            continue
        # a restrição procura-se no pedido INTEIRO, não só na frase: «Converte
        # a.csv para b.json. Remove a coluna idade.» provava a conversão
        # integral e dava COMPLETED a quem ignorou a segunda frase (e FAILED a
        # quem obedeceu)
        out.append({"source": prefixo + fonte.group(1), "target": alvo.group(1),
                    "pos": alvo.start(),
                    "restricted": bool(_RESTRICAO_DE_CONVERSAO.search(texto)
                                       or _restricao_comum(texto)
                                       or _NEGACAO.search(texto))})
    return out


# M36.2c — ORDENAÇÃO. Primeira regra de prova de TRANSFORMAÇÃO 1:1 (o alvo é a
# fonte reordenada, nem mais nem menos). Detecta-se só a forma inequívoca: um
# verbo de ordenação, um CRITÉRIO explícito (alfabético OU numérico, nunca os
# dois nem nenhum), e fonte e alvo nomeados na mesma frase. Sem critério
# explícito o pedido é ambíguo ("ordena a lista" não diz por quê) e não sai
# daqui regra — UNPROVABLE, que é a resposta honesta (§5 da missão). Qualquer
# sinal de que a ordenação NÃO é 1:1 (dedup, filtro, top-N, negação) tira a
# regra: uma prova de reordenação integral refutaria o que foi pedido.
_VERBO_DE_ORDENACAO = re.compile(r"\b(?:ordena\w*|ordene\w*|reordena\w*|sort\w*)\b", re.I)
_CRITERIO_LEX = re.compile(
    r"\b(?:alfab[ée]tic\w*|lexicogr[áa]fic\w*|alphabetic\w*|lexicographic\w*|a-?z|z-?a)\b", re.I)
_CRITERIO_NUM = re.compile(
    r"\b(?:num[ée]ric\w*|numerical\w*|por\s+valor(?:\s+num[ée]rico)?)\b", re.I)
_ORDEM_DESC = re.compile(
    r"\b(?:decrescent\w*|descending\w*|invers\w*|reverse\w*|z-?a|decreasing|"
    r"(?:do\s+)?maior\s+(?:para|ao)\s+(?:o\s+)?menor)\b", re.I)
_ORDEM_ASC = re.compile(
    r"\b(?:crescent\w*|ascending\w*|a-?z|increasing|"
    r"(?:do\s+)?menor\s+(?:para|ao)\s+(?:o\s+)?maior)\b", re.I)
# Sinais de que a operação não é uma reordenação 1:1. Generoso de propósito:
# um falso positivo aqui só faz o requisito ficar UNPROVABLE (INCOMPLETE), que é
# o lado seguro; deixar passar uma dedup/filtro como "sort" era o lado errado.
_RESTRICAO_DE_ORDENACAO = re.compile(
    r"\b(?:duplicad\w*|repetid\w*|[úu]nic\w*|distint\w*|dedup\w*|unique|duplicat\w*|"
    r"filtr\w*|exclu\w*|remov\w*|elimin\w*|apenas|s[óo]|somente|only|top|primeir\w*|"
    r"[úu]ltim\w*|first|last)\b", re.I)


def _criterio_de_ordenacao(frase: str) -> str:
    """`asc-lex`/`desc-lex`/`asc-num`/`desc-num`, ou "" quando o critério é
    ambíguo. Ambíguo é: nenhum critério, os dois critérios, ou as duas direcções
    na mesma frase. A direcção por omissão é ascendente."""
    lex, num = _CRITERIO_LEX.search(frase), _CRITERIO_NUM.search(frase)
    if bool(lex) == bool(num):
        return ""
    if _ORDEM_DESC.search(frase) and _ORDEM_ASC.search(frase):
        return ""
    direc = "desc" if _ORDEM_DESC.search(frase) else "asc"
    return f"{direc}-{'lex' if lex else 'num'}"


def _com_prefixo(m, frase: str) -> str:
    """Nome do ficheiro com o prefixo de caminho que `_FICHEIRO_NOMEADO`
    truncou (`../`, `/`, `~/`). `./` é inofensivo e descarta-se. Mesma
    reconstrução que `conversions` faz para a fonte."""
    truncado = _PREFIXO_TRUNCADO.search(
        frase[max(0, m.start() - _JANELA_DE_PREFIXO):m.start()])
    prefixo = truncado.group(0) if truncado and truncado.group(0) != "./" else ""
    return prefixo + m.group(1)


def sorts(texto: str) -> list[dict]:
    """`[{"source", "target", "mode", "restricted"}]` das ordenações que o
    pedido declara na forma inequívoca. Fonte é o ficheiro lido/ordenado (o
    último nomeado antes do verbo, ou o primeiro logo a seguir); alvo é o
    ficheiro escrito (o último nomeado depois do verbo). Fora desta forma não
    sai ordenação — e é `content_rule`/`declared_requirements` que exigem ainda
    que o alvo seja um entregável declarado."""
    texto = texto or ""
    out = []
    for frase in _SEP_FRASE_ORDENACAO.split(texto):
        verbos = list(_VERBO_DE_ORDENACAO.finditer(frase))
        if not verbos:
            continue
        mode = _criterio_de_ordenacao(frase)
        if not mode:
            continue
        nomes = list(_FICHEIRO_NOMEADO.finditer(frase))
        if len(nomes) < 2:
            continue
        v = verbos[0]
        antes = [n for n in nomes if n.end() <= v.start()]
        depois = [n for n in nomes if n.start() >= v.end()]
        # a fonte/alvo levam o prefixo que `_FICHEIRO_NOMEADO` truncou (como em
        # `conversions`): sem isto «../segredos/x.txt» chegava como «x.txt», um
        # caminho de fuga disfarçado de relativo limpo, e provava-se contra o
        # ficheiro errado dentro do workspace.
        m_src = antes[-1] if antes else (depois[0] if depois else None)
        source = _com_prefixo(m_src, frase) if m_src else ""
        target = _com_prefixo(depois[-1], frase) if depois else ""
        if not source or not target or source == target:
            continue
        if ".." in Path(source).parts or ".." in Path(target).parts:
            continue
        # restrição, negação ou outro critério em QUALQUER frase do pedido:
        # «… grava em b.txt. Remove as linhas repetidas.» provava a reordenação
        # integral e dava COMPLETED a quem ignorou a segunda frase
        out.append({"source": source, "target": target, "mode": mode,
                    "restricted": bool(_RESTRICAO_DE_ORDENACAO.search(texto)
                                       or _restricao_comum(texto)
                                       or _NEGACAO.search(texto)
                                       or _criterio_de_ordenacao(texto) != mode)})
    return out


_SEP_FRASE_ORDENACAO = re.compile(r"(?<=[.!?;\n])\s+")


# M36.2f — CONTAGEM DE LINHAS. Só a forma inequívoca: o entregável seguido
# IMEDIATAMENTE de «com/contendo o número (ou a contagem) de linhas de <fonte>»,
# e o PEDIDO acaba aí: uma frase seguinte pode qualificar a contagem («deve
# excluir o cabeçalho») sem gerar obrigação, e o check provaria só metade. Um qualificador entre «linhas» e «de» (não vazias, que
# contêm X, únicas) não casa; uma segunda obrigação depois da fonte («e o
# tamanho»), uma segunda fonte, negação ou condição antes do entregável, ou
# restrição (`_RESTRICAO_DE_ORDENACAO`) em qualquer ponto do pedido também não.
# Fora disto não sai regra: o entregável derivado fica por provar (B1),
# que é a resposta honesta.
_CONTAGEM_DE_LINHAS = re.compile(
    r"\s+(?:com|contendo|with|containing)\s+"
    r"(?:(?:o\s+n[úu]mero|a\s+contagem)\s+de\s+linhas\s+(?:de|do\s+ficheiro|do\s+arquivo)"
    r"|the\s+(?:number\s+of\s+lines|line\s+count)\s+(?:of|in))\s+"
    r"(\S+?)(?=[.!]?\s*$)", re.I)
_CONDICIONAL = re.compile(r"(?:^|[\s,;:(])(?:se|caso|if|unless)\b(?!-)", re.I)


def line_counts(texto: str) -> list[dict]:
    """`[{"source", "target"}]` das contagens de linhas que o pedido declara na
    forma inequívoca. A fonte leva o caminho tal como foi escrito («../x.txt»):
    é `content_rule` que a recusa, como na conversão, para a obrigação não se
    perder em silêncio."""
    texto = texto or ""
    out = []
    for alvo in _FICHEIRO_NOMEADO.finditer(texto):
        m = _CONTAGEM_DE_LINHAS.match(texto, alvo.end())
        if not m:
            continue
        fonte = m.group(1)
        nomeada = _FICHEIRO_NOMEADO.search(fonte)
        if not nomeada or nomeada.end() != len(fonte) or fonte == alvo.group(1):
            continue
        # negação/condição em QUALQUER frase antes do entregável, e restrição em
        # qualquer ponto: «Exclui o cabeçalho. Cria b.txt com o número de
        # linhas de a.txt.» provava a contagem integral (COMPLETED a quem
        # ignorou a primeira frase, FAILED a quem obedeceu)
        antes = texto[:alvo.start()]
        if (_NEGACAO.search(antes) or _CONDICIONAL.search(antes)
                or _RESTRICAO_DE_ORDENACAO.search(texto) or _restricao_comum(texto)):
            continue
        out.append({"source": fonte, "target": alvo.group(1)})
    return out


# doc_summary (2026-10-09): «resume notas.md em exactamente 3 bullet points e
# guarda em resumo.md». A cláusula de conteúdo vinha ANTES do alvo, colada à
# fonte, e `_clausula_de_conteudo` só lê depois do nome: o derivado ficava sem
# obrigação e o §42 deixava-o INCOMPLETE com o resumo certo.
#
# Forma fechada sobre o PEDIDO INTEIRO (fullmatch), como a cópia: qualquer
# palavra a mais (língua, tom, foco, «só as decisões», outra frase) pode
# qualificar o resumo, e a régua não a mede. Sem forma não sai regra e o
# derivado fica por provar, que é a resposta honesta. A contagem é obrigatória:
# sem ela a única obrigação é «ser um resumo», que nenhuma régua decide.
_NUMERAL_POR_EXTENSO = {
    "um": 1, "uma": 1, "dois": 2, "duas": 2, "três": 3, "tres": 3, "quatro": 4,
    "cinco": 5, "seis": 6, "sete": 7, "oito": 8, "nove": 9, "dez": 10,
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
    "eight": 8, "nine": 9, "ten": 10}
_N_DE_ITENS = r"(?:[1-9][0-9]?|" + "|".join(_NUMERAL_POR_EXTENSO) + r")"
_ITENS_DE_LISTA = (r"(?:bullet[ -]?points?|bullets?|itens|items?|t[óo]picos?|marcadores"
                   r"|pontos(?:-chave)?|key\s+points)")
_EXACTO = (r"(?:(?:exactamente|exatamente|exactly|precisamente|precisely|apenas|s[óo]|only|just)"
           r"\s+)?")
_CONTAGEM_DE_ITENS = (rf"(?:em|com|in|into|with|as)\s+{_EXACTO}(?P<n>{_N_DE_ITENS})\s+"
                      rf"{_ITENS_DE_LISTA}")
_REF = r"[`\"'«]?(?P<{}>[^\s`\"'«»,;]+?)[`\"'»]?"
_PEDIDO = r"\s*(?:(?:por\s+favor|please)\s*,?\s+)?"
_MODAL_DE_PEDIDO = r"(?:(?:podes|pode|consegues|consegue|can\s+you|could\s+you)\s+)"
_RESUME = (rf"(?:(?:resum(?:e|a)|sumari[zs](?:a|e)|summari[sz]e)"
           rf"|{_MODAL_DE_PEDIDO}(?:resumir|sumari[zs]ar|summari[sz]e)"
           rf"|{_MODAL_DE_PEDIDO}?(?:fa(?:z|ça|zer)\s+um\s+resumo\s+d[eoa]|make\s+a\s+summary\s+of))")
_GUARDA = (r"(?:guard(?:a|e)|grav(?:a|e)|escrev(?:e|a)|salv(?:a|e)|p[õo]e|ponha|coloca|"
           r"save|write|store|put)")
_OBJECTO = (r"(?:-(?:o|a)|\s+(?:o\s+resultado|o\s+resumo|isso|tudo|it|the\s+result|"
            r"the\s+summary))?")
_PARA = r"\s+(?:em|no\s+ficheiro|no|na|para|in|into|to|on)\s+"
_LIGA = (r"(?:\s*[,;]\s*(?:(?:e|and)\s+)?|\s+(?:e|and)\s+)"
         r"(?:(?:depois|then|a\s+seguir|em\s+seguida)\s*,?\s+)?")
_FIM_DO_PEDIDO = r"\s*[.!]?\s*"
_FORMAS_DE_RESUMO = tuple(re.compile(p, re.I) for p in (
    # resume A em N itens e guarda em X
    _PEDIDO + _RESUME + r"\s+" + _REF.format("src") + r"\s+" + _CONTAGEM_DE_ITENS
    + _LIGA + _GUARDA + _OBJECTO + _PARA + _REF.format("alvo") + _FIM_DO_PEDIDO,
    # resume A e guarda em X, em N itens
    _PEDIDO + _RESUME + r"\s+" + _REF.format("src") + _LIGA + _GUARDA + _OBJECTO + _PARA
    + _REF.format("alvo") + r"\s*,?\s+" + _CONTAGEM_DE_ITENS + _FIM_DO_PEDIDO,
    # escreve em X um resumo de A em N itens
    _PEDIDO + _GUARDA + _PARA + _REF.format("alvo") + r"\s+(?:um|o|a|the)\s+(?:resumo|summary)"
    r"\s+(?:d[eoa]|of)\s+" + _REF.format("src") + r"\s+" + _CONTAGEM_DE_ITENS + _FIM_DO_PEDIDO,
    # escreve um resumo de A em N itens em X
    _PEDIDO + r"(?:" + _GUARDA + r"|cri(?:a|e)|create)\s+(?:um|o|a|the)\s+(?:resumo|summary)"
    r"\s+(?:d[eoa]|of)\s+" + _REF.format("src") + r"\s+" + _CONTAGEM_DE_ITENS + _PARA
    + _REF.format("alvo") + _FIM_DO_PEDIDO,
    # cria X com um resumo de A em N itens
    _PEDIDO + r"(?:cri(?:a|e)|create)\s+" + _REF.format("alvo") + r"\s+(?:com|with)\s+"
    r"(?:um|o|a|the)\s+(?:resumo|summary)\s+(?:d[eoa]|of)\s+" + _REF.format("src") + r"\s+"
    + _CONTAGEM_DE_ITENS + _FIM_DO_PEDIDO,
))


def summaries(texto: str) -> list[dict]:
    """`[{"source", "target", "count"}]` do resumo com contagem que o pedido
    declara, só quando o pedido INTEIRO é uma das `_FORMAS_DE_RESUMO`. Fonte e
    alvo tal como escritos: é `content_rule` que recusa a fonte fora do
    workspace, para a obrigação não se perder em silêncio."""
    texto = texto or ""
    # tecto contra backtracking: um pedido desta forma é uma frase
    if len(texto) > 400:
        return []
    for forma in _FORMAS_DE_RESUMO:
        m = forma.fullmatch(texto)
        if not m:
            continue
        fonte, alvo = m.group("src"), m.group("alvo")
        if fonte == alvo or not all(
                (f := _FICHEIRO_NOMEADO.search(x)) and f.end() == len(x) for x in (fonte, alvo)):
            return []
        n = m.group("n").lower()
        return [{"source": fonte, "target": alvo,
                 "count": int(n) if n.isdigit() else _NUMERAL_POR_EXTENSO[n]}]
    return []


def sort_claim(texto: str) -> Optional[dict]:
    """M36.2d: a AFIRMAÇÃO de ordenação que um critério de sucesso em linguagem
    natural faz, decomposta em `kind`/`dir`/`both`/`extra`, ou None quando o
    texto não afirma ordenação nenhuma.

    NÃO resolve ambiguidade nem inventa direcção: `kind`/`dir` ficam None quando
    o texto não os fixa. Fixar None NÃO é uma escolha — é a ausência de
    restrição, e cabe a quem consome (`verification.reasoning_sort_proof`)
    decidir se uma prova determinística EXISTENTE satisfaz textualmente a
    afirmação. `both`=True quando o texto fixa as duas direcções ou os dois
    tipos: uma contradição, nunca satisfazível. `extra`=True quando o texto
    afirma mais do que ordenação 1:1 (dedup, filtro, negação) — aí uma prova de
    ordenação, sozinha, não cobre o critério e não o pode fechar."""
    texto = texto or ""
    if not _VERBO_DE_ORDENACAO.search(texto):
        return None
    lex, num = bool(_CRITERIO_LEX.search(texto)), bool(_CRITERIO_NUM.search(texto))
    asc, desc = bool(_ORDEM_ASC.search(texto)), bool(_ORDEM_DESC.search(texto))
    return {
        "kind": "lex" if lex and not num else "num" if num and not lex else None,
        "dir": "asc" if asc and not desc else "desc" if desc and not asc else None,
        "both": (lex and num) or (asc and desc),
        "extra": bool(_RESTRICAO_DE_ORDENACAO.search(texto) or _restricao_comum(texto)
                      or _NEGACAO.search(texto)),
    }


def declared_deliverables(texto: str) -> list[str]:
    """Ficheiros que o PEDIDO manda criar, por ordem de aparição e sem repetir.

    Devolve [] quando o pedido não nomeia nenhum — e isso é um resultado, não
    uma falha: a maioria dos pedidos não declara entregáveis, e inventar um
    seria pior do que não ter nenhum."""
    return _entregaveis(texto)[0]


# Fase 3: o nome que vem IMEDIATAMENTE depois de uma fonte ou de outra acção
# («a partir de /tmp/x.txt», «lê /var/log/a.log», «apaga /tmp/lixo.txt») não é
# o que se manda criar. Só colado ao nome: no meio da frase apanhava
# substantivos («checklist», «download») e um nome por criar sumia.
_LEITURA = (r"from|a\s+partir\s+d[eoa]s?|com\s+base\s+(?:em|n[oa]s?)|based\s+on|usando|using|"
            r"l[êe]|ler|leia|lendo|reads?|reading|resumo\s+d[eoa]s?|summary\s+of")
_COLADO = r"\s+(?:(?:o|a|os|as|do|da|the|ficheiro|arquivo|file)\s+)*$"
_FONTE_COLADA = re.compile(
    rf"\b(?:{_LEITURA}|apag\w*|remov\w*|elimin\w*|delet\w*|eras\w*|descarreg\w*){_COLADO}", re.I)
# para o que o HEAD exigia (citação parcial) só a leitura pura larga: uma
# remoção ou um download citado com espaços não tem outro requisito, e
# largá-lo dava falso COMPLETED (verifier r11)
_FONTE_DE_LEITURA = re.compile(rf"\b(?:{_LEITURA}){_COLADO}", re.I)
# um caminho anterior (com `.`, `/` ou `\`) coordenado com o que se segue
_ITEM_ANTERIOR = re.compile(r"[«\"“„‘'`”「『‹›»]?[^\s«»\"“”„‘’'`,;「」『』‹›]*[./\\]"
                            r"[^\s«»\"“”„‘’'`,;「」『』‹›]*[»\"”“’'`」』›‹«]?"
                            r"(?:\s*,\s*(?:(?:e|and|ou|or)\s+)?|\s+(?:e|and|ou|or)\s+)$", re.I)
_URL_ANTES = re.compile(r"[A-Za-z][\w+.-]*:$")
_ABERTURAS = frozenset(a for a, _ in _PARES_DE_ASPAS)


def _verbo_de_criacao(texto: str, pos: int) -> bool:
    """Há um verbo de criação (ou garantia de existência) não negado antes de
    `pos`, na janela de `declared_deliverables`."""
    antes = texto[max(0, pos - _JANELA_DE_CRIACAO):pos]
    verbos = list(_VERBO_DE_CRIACAO.finditer(antes)) + list(_GARANTE_EXISTENCIA.finditer(antes))
    if not verbos:
        return False
    verbo = max(verbos, key=lambda v: v.start())
    return not (_NEGACAO.search(antes[verbo.end():])
                or _NEGACAO.search(antes[max(0, verbo.start() - _JANELA_DE_NEGACAO):verbo.start()]))


def _pedido_de_criacao(texto: str, inicio: int, lista: bool = False) -> bool:
    """O que começa em `inicio` é o que o verbo de criação manda criar: sem
    fonte colada antes. Na dúvida é (ambíguo, INCOMPLETE é o lado seguro).
    Com `lista`, só para caminhos de fuga (que o HEAD descartava todos), a
    fonte vale para os caminhos coordenados a seguir («a partir de /var/a.log e
    /var/b.log», verifier r8). Para uma citação não: a vírgula que fecha um
    aposto («, a partir de a.csv, "meu y.md"») engolia o destino (r9)."""
    antes = texto[max(0, inicio - 80):inicio]
    while not (_FONTE_COLADA if lista else _FONTE_DE_LEITURA).search(antes):
        item = lista and _ITEM_ANTERIOR.search(antes)
        if not item:
            return True
        antes = antes[:item.start()]
    return False


_SEPARADOR_DE_ITENS = r"(?:\s*,\s*(?:(?:e|and|ou|or)\s+)?|\s+(?:e|and|ou|or)\s+)"
_ITEM_SEGUINTE = re.compile(_SEPARADOR_DE_ITENS + r"(?:\./)?([^\s,;]+)", re.I)


def _itens_vizinhos(texto: str, inicio: int, fim: int) -> tuple[str, str]:
    """Os itens de lista colados a `texto[inicio:fim]` por vírgula/«e»/«ou»,
    sem aspas nem `./` nem pontuação final: («a.txt», «c.txt») em «cria a.txt,
    ../b.txt e c.txt»; "" onde não há."""
    limpa = lambda i: i.rstrip(".,;:!?").strip(_ASPAS).removeprefix("./")
    antes = _ITEM_ANTERIOR.search(texto[max(0, inicio - 80):inicio])
    depois = _ITEM_SEGUINTE.match(texto, fim)
    return (limpa(re.sub(_SEPARADOR_DE_ITENS + "$", "", antes.group(0), flags=re.I)) if antes else "",
            limpa(depois.group(1)) if depois else "")


# As palavras entre o «e»/verbo e o caminho decidem (verifier r3-r8): última
# palavra «de/of/from/sobre» ou «com base em» = fonte; uma palavra de DESTINO
# («cópia», «põe», «put», «backup») = destino; senão só a palavra À CABEÇA
# decide: forma verbal EXACTA de leitura/procura/análise («lê», «procura»,
# «resume», «grep», «compara») ou «com/with/usando» = fonte; tudo o resto =
# destino. Sem sufixos `\w*` («observações», «checklist», «findings» eram
# lidos como verbos) e sem olhar além da cabeça (orações relativas: «e
# acrescenta os erros que encontrares em ../b.txt»). Por omissão destino: um
# destino a mais dá INCOMPLETE, uma fonte a mais deixava-o por verificar.
# Custo aceite: «e depois lê o que está em X» dá INCOMPLETE.
_PREP_DE_FONTE = r"(?:de|do|da|dos|das|of|from|sobre|about|acerca|desde)"
_PALAVRA_DE_DESTINO = (r"(?:c[óo]pias?|copy|copies|copia|copiar|backup|duplica\S*|duplicate\w*|p[õo]e|p[ôo]r|coloca\w*|"
                       r"put|place|guarda\w*|grava\w*|save\w*|write\w*|escreve\w*|move|mover|cria|criar|create|"
                       r"gera|gerar|generate|output|sa[íi]da|destino|exporta\w*|export\w*)")
# verbos de PROCURA: com preposição de lugar no fim, o lugar é onde se procura
# («e procura erros em /var/log/x.log»); qualquer outra cabeça com «em/to» é
# destino («e importa para ../b.txt», «e com o resultado em ../b.txt»: r9)
_CABECA_DE_PROCURA = (
    r"(?:l[êe]|ler|lendo|consulta|consultar|abre|abrir|procura|procurar|encontra|encontrar|examina|examinar|"
    r"percorre|percorrer|inspeciona|inspecionar|investiga|investigar|analisa|analisar|verifica|verificar|observa|"
    r"observar|monitoriza|monitorizar|lista|listar|conta|contar|filtra|filtrar|"
    r"read|reads|open|opens|search|searches|find|finds|grep|greps|scan|scans|look|looks|examine|examines|inspect|"
    r"inspects|investigate|investigates|analy[sz]e|analy[sz]es|check|checks|watch|watches|monitor|monitors|list|"
    r"lists|count|counts|filter|filters|parse|parses)")
# sem preposição de lugar no fim, também as de leitura/uso («e resume
# /var/log/x.log», «e compara com /tmp/x.txt»)
_CABECA_DE_FONTE = (
    r"(?:" + _CABECA_DE_PROCURA[3:-1] + r"|v[êe]|ver|resume|resumir|extrai|extrair|compara|comparar|comparando|usa|"
    r"usar|usando|processa|processar|carrega|carregar|importa|importar|summari[sz]e|summari[sz]es|extract|extracts|"
    r"compare|compares|comparing|use|uses|using|process|processes|load|loads|import|imports|follow|follows|tail|"
    r"cat|com|with|segundo|conforme|considerando|considering)")
_PREP_DE_LUGAR = r"(?:em|no|na|nos|nas|para|in|into|to|at|onto|inside|dentro)"
# depois do caminho: «e usa ../b.txt como saída», «and use ../b.txt as the output»
_PAPEL_DE_DESTINO = re.compile(r"\S+\s+(?:como|as|for|para)\s+(?:(?:a|o|the|an?)\s+)?"
                               r"(?:sa[íi]da|output|destino|destination|resultado|result)\b", re.I)
_PALAVRAS_COLADAS = r"(?P<pal>(?:\s+\w[\w’'-]*){0,8})\s+$"
_VERBO_COLADO = re.compile(_VERBO_DE_CRIACAO.pattern + _PALAVRAS_COLADAS, re.I)
_E_COLADO = re.compile(r"(?:,\s*)?\b(?:e|and|bem\s+como|assim\s+como|as\s+well\s+as|plus)" + _PALAVRAS_COLADAS, re.I)


_FONTE_ANCORADA = r"(?:com\s+base|baseado|baseada|based|a\s+partir|according)\s+(?:em|no|na|de|do|da|on|in|from|to|of)$"


def _palavras_de_destino(palavras: str) -> bool:
    """Fonte: preposição de fonte no fim ou «com base em»/«based on»; senão
    destino se há palavra de destino; com preposição de lugar no fim, fonte só
    com `_CABECA_DE_PROCURA` à cabeça; senão fonte só com `_CABECA_DE_FONTE` à
    cabeça; senão destino."""
    ws = palavras.lower().split()
    if ws and re.fullmatch(_PREP_DE_FONTE, ws[-1]) or re.search(_FONTE_ANCORADA, " ".join(ws)):
        return False
    if any(re.fullmatch(_PALAVRA_DE_DESTINO, w) for w in ws):
        return True
    if ws and re.fullmatch(_PREP_DE_LUGAR, ws[-1]):
        return not re.fullmatch(_CABECA_DE_PROCURA, ws[0])
    return not (ws and re.fullmatch(_CABECA_DE_FONTE, ws[0]))


_PREENCHIMENTO_INVISIVEL = "\u115f\u1160\u3164\uffa0\u2800"


def _invisivel(c: str) -> bool:
    return (c not in " \t\r\n" and unicodedata.category(c) in ("Cf", "Cc", "Co", "Cn", "Zs", "Zl", "Zp")
            or c in _PREENCHIMENTO_INVISIVEL)


def _nomes_com_invisiveis(texto: str) -> list[tuple[str, str]]:
    """Nomes com ar de nome de ficheiro e um carácter invisível lá dentro,
    escapados para mostrar. Fora de aspas qualquer espaço Unicode separa (o
    NBSP do AltGr+Espaço não é nome); dentro de aspas um espaço não ASCII é
    parte do nome. Uma marca combinante que sobra depois de NFC (U+034F) conta.
    Dá (escapado, limpo): o limpo é o nome sem os invisíveis, espaços colapsados."""
    texto = unicodedata.normalize("NFC", texto or "")
    # o selector de variação e o ZWJ de um emoji («✔️», «👩‍💻») não escondem nada
    texto = re.sub(r"(?<=[\u2190-\u2bff\U0001f000-\U0001faff])[\ufe0e\ufe0f\u200d]+", "", texto)
    # o texto citado de um requisito de conteúdo é literal, não nome (verifier r4:
    # «com o texto "Mais info em\u00a0www.exemplo.pt"» nunca concluía)
    literais = [m.span("lit") for rx in _TEXTO_LITERAL[:2] for m in rx.finditer(texto)]
    citados = [m.group(1) for m in re.finditer(r"[" + _ASPAS + r"]([^" + _ASPAS + r"\n]{1,250})[" + _ASPAS + r"]", texto)
               if not any(a <= m.start(1) < f for a, f in literais)]
    out = []
    for tok, espaco_conta in [(t, False) for t in texto.split()] + [(c, True) for c in citados]:
        def oculto(c):
            # dentro de aspas um tab ou \r também esconde (gate final: «apaga "old\tfile.txt"» concluía)
            return ((_invisivel(c) and (espaco_conta or unicodedata.category(c) not in ("Zs", "Zl", "Zp")))
                    or espaco_conta and c in "\t\r" or unicodedata.category(c) in ("Mn", "Me"))
        if any(oculto(c) for c in tok):
            nucleo = tok.strip(_ASPAS + ".,;:!?() ")
            limpo = " ".join("".join(c for c in nucleo if c in "\t\r" or not oculto(c)).split())
            if re.search(r"\w\.[A-Za-z]", limpo):
                from .knowledge import redact_secrets        # antes do escape: «\u200bghp_…» já não casava
                out.append((redact_secrets(nucleo).encode("unicode_escape").decode("ascii")[:_MAX_AMBIGUO], limpo))
    return out


def _destino_directo(texto: str, inicio: int, entregaveis: list[str]) -> bool:
    """O caminho em `inicio` é um destino sem precisar de lista (verifier
    2026-10-13): tem o seu próprio verbo de criação («e cria ~/b.txt»), ou vem
    depois de «e» e o nome anterior do pedido é um entregável («cria a.txt com o
    texto "ok" e ../b.txt»). «comparando /tmp/a.txt e /tmp/b.txt» não: o nome
    anterior é outra fonte."""
    antes = texto[max(0, inicio - _JANELA_DE_CRIACAO):inicio]
    papel = bool(_PAPEL_DE_DESTINO.match(texto, inicio))
    m = _VERBO_COLADO.search(antes[-90:])
    if m and (papel or _palavras_de_destino(m.group("pal"))):
        return True
    m = _E_COLADO.search(antes[-90:])
    if not m or not (papel or _palavras_de_destino(m.group("pal"))):
        return False
    anteriores = [m.group(1) for m in _FICHEIRO_NOMEADO.finditer(antes)]
    return bool(anteriores) and anteriores[-1] in entregaveis


def _entregaveis(texto: str) -> tuple[list[str], list[str]]:
    """(entregáveis, ambíguos). Ambíguo (Fase 3): um nome que o pedido manda
    criar mas que não é um nome relativo limpo: fora do workspace (prefixo
    truncado, `..`, absoluto) ou só parte de uma citação. Não é verificável,
    e não pode desaparecer (vira requisito `ambiguous`)."""
    out: list[str] = []
    ambiguos: list[tuple[str, str]] = []   # (o que o pedido escreveu, nome lido)
    # B3: o alvo de uma conversão é entregável sem verbo de criação
    convertidos = {c["pos"] for c in conversions(texto)}
    # «cria a.txt e apaga b.txt»: o `cria` a menos de 140 caracteres fazia de
    # b.txt um entregável e a obediência refutava-o. Um complemento de remoção
    # nunca é entregável, e uma remoção posterior retira o nome já criado.
    removidos = {pos for pos, _, _c in _remocoes(texto)}
    citacoes = [(c.start() + 1, c.end()) for c in _CITACAO_COM_NOME.finditer(texto or "")]
    inicios = [a for a, _ in citacoes]
    lidas: set[int] = set()     # citações com um nome lido lá dentro
    largados: list[tuple[str, str]] = []   # citações largadas por fonte colada
    fugas: list[tuple[str, str]] = []      # caminhos de fuga mandados criar
    vizinhos: dict[str, tuple[str, str]] = {}  # fuga -> (item antes, item depois) na lista
    directos: set[str] = set()             # fugas com o seu verbo de criação ou «e» depois de um entregável
    fontes: list[str] = []                 # nomes colados a uma fonte («a partir de x.txt»)
    destinos: set[str] = set()             # nomes com uma ocorrência que NÃO é fonte colada
    for m in _FICHEIRO_NOMEADO.finditer(texto or ""):
        if m.start() in removidos:
            if m.group(1) in out:
                out.remove(m.group(1))
            continue
        if m.start() not in convertidos:
            antes = texto[max(0, m.start() - _JANELA_DE_CRIACAO):m.start()]
            # garantia de estado («garante/assegura que existe X») = criação
            # idempotente: entra na mesma lista que os verbos de criação e passa
            # pela MESMA guarda de negação. Usar o match mais próximo do nome dá
            # a janela mais curta para a negação — nunca retira um entregável que
            # o verbo de criação já reconhecia (monotónico).
            verbos = list(_VERBO_DE_CRIACAO.finditer(antes))
            verbos += list(_GARANTE_EXISTENCIA.finditer(antes))
            if not verbos:
                continue
            verbo = max(verbos, key=lambda v: v.start())  # o mais próximo do nome
            # negado entre o verbo e o ficheiro ("documenta em api.md, mas NÃO
            # alteres auth.py"), ou mesmo antes do verbo ("não escrevas em X")
            if (_NEGACAO.search(antes[verbo.end():])
                    or _NEGACAO.search(antes[max(0, verbo.start() - _JANELA_DE_NEGACAO):
                                             verbo.start()])):
                continue
        nome = m.group(1)
        # M35/segurança: um entregável é sempre relativo ao workspace. Um nome
        # com `..` sai dele ("escreve em out/../../../etc/cron.d/x.sh"), e o
        # critério gerado mandaria a validação fazer `stat()` a um caminho
        # fora do workspace — leitura de existência de ficheiros arbitrários a
        # partir do texto do pedido. Não é entregável: é descartado aqui, não
        # "normalizado", para que nada a jusante o veja.
        #
        # A janela não é uma optimização: `[\w.\-/\\~]+$` sobre um prefixo sem
        # limite é O(n²) quando o carácter anterior não pertence à classe (o
        # caso comum, um espaço antes do nome) — o motor tenta todas as
        # posições iniciais. Um pedido com um bloco colado antes de um ficheiro
        # nomeado (log, base64, hash) trancava `establish_goal` por tempo não
        # limitado, e `task.request` não tem tecto de comprimento. Medido: 60 KB
        # de prefixo = 14.7s, duas vezes por task (aqui e em validation.py).
        #
        # E não muda a decisão: um prefixo contíguo maior que a janela dá
        # sempre match não vazio e nunca é "./", exactamente como daria inteiro.
        janela_p = texto[max(0, m.start() - _JANELA_DE_PREFIXO):m.start()]
        truncado = _PREFIXO_TRUNCADO.search(janela_p)
        if truncado and truncado.group(0) == "\\" and janela_p[-1:] in _ABERTURAS:
            truncado = None                        # `\"x.txt\"`: aspa escapada, não caminho
        p_head = _PREFIXO_HEAD.search(janela_p)
        mantido = not ((p_head and p_head.group(0) != "./") or ".." in Path(m.group(1)).parts
                       or Path(m.group(1)).is_absolute())
        # "./out/RELATORIO.md" é um caminho relativo normal e o `./` é a ÚNICA
        # coisa que se pode ter perdido sem mudar para onde aponta.
        i = bisect.bisect_right(inicios, m.start()) - 1
        a, b = citacoes[i] if i >= 0 else (0, 0)
        if a <= m.start() and m.end() <= b:
            lidas.add(a)
            if a in removidos:                     # `_remocoes` dá o 1.º carácter citado
                continue                           # alvo citado de uma remoção (Fase 2A)
            if texto[a:m.start()] not in ("", "./") or m.end() != b:
                cit = texto[a:b]
                fuga_citada = cit[:1] in ("/", "~", "\\") or ".." in Path(cit).parts or re.match(r"[A-Za-z]:[\\/]", cit)
                if not mantido:
                    # o HEAD largava-o: caminho de fuga citado segue a regra sem
                    # aspas (verifier r8); dotfile citado descartado como sem aspas (r10)
                    if fuga_citada and not removidos & set(range(a - 1, m.start() + 1)):
                        if _pedido_de_criacao(texto, a - 1, True):
                            fugas.append((cit, nome))
                            vizinhos[cit] = _itens_vizinhos(texto, a - 1, b + 1)
                            if _destino_directo(texto, a - 1, out):
                                directos.add(cit)
                        else:
                            fontes.append(cit)
                elif fuga_citada:
                    ambiguos.append((cit, nome))   # o HEAD exigia `nome` (r10)
                else:
                    (ambiguos if _pedido_de_criacao(texto, a - 1) else largados).append((cit, nome))
                continue
        prefixo = truncado.group(0) if truncado else ""
        inicio = m.start() - len(prefixo)
        fuga = (".." in Path(prefixo + nome).parts or prefixo[:1] in ("/", "~") or "\\" in prefixo)
        if prefixo and prefixo != "./" and not fuga and texto[m.start() - 1:m.start()] in _ABERTURAS:
            nome, prefixo = prefixo + nome, ""     # `out/"c.txt"` é out/c.txt (`.github/` também)
        if (prefixo and prefixo != "./") or ".." in Path(nome).parts or Path(nome).is_absolute():
            # fuga do workspace; um dotfile sem aspas («.github/…», prefixo «.»)
            # e um URL («https://…») ficam como antes, descartados sem requisito
            url = prefixo.startswith("//") and _URL_ANTES.search(texto[max(0, inicio - 20):inicio])
            if mantido:
                ambiguos.append((prefixo + nome, nome))     # `~/"x.txt"`: o HEAD exigia x.txt (r10)
            elif fuga and not url and not removidos & set(range(inicio, m.start() + 1)):
                if _pedido_de_criacao(texto, inicio, True):
                    fugas.append((prefixo + nome, nome))
                    vizinhos[prefixo + nome] = _itens_vizinhos(texto, inicio, m.end())
                    if _destino_directo(texto, inicio, out):
                        directos.add(prefixo + nome)
                else:
                    fontes.append(prefixo + nome)
            continue
        if _pedido_de_criacao(texto, inicio):
            destinos.add(nome)
        else:
            fontes.append(nome)
        if nome not in out:
            out.append(nome)
    # citação sem nome legível lá dentro («"relatório (v2).md"») mandada criar
    for a, b in citacoes:
        if a not in lidas and _verbo_de_criacao(texto, a - 1):
            (ambiguos if _pedido_de_criacao(texto, a - 1) else largados).append((texto[a:b], ""))
    # com um entregável limpo, um caminho de fuga é quase sempre uma fonte
    # («cria resumo.md com os dados de /var/log/a.log»): descartado como no
    # HEAD (verifier r9). Sem nenhum, é o que o pedido manda criar.
    # Fase 2D (2026-10-13): mas não quando está na MESMA lista que um
    # entregável («cria a.txt e ../b.txt»): aí é outro destino, e largá-lo
    # deixava a.txt provar o pedido inteiro. Fica ambíguo (sem via de prova):
    # nunca se escreve fora do workspace para o satisfazer.
    # Fase 2E (2026-10-13): se TODOS os entregáveis são nomes colados a uma
    # fonte («cria a partir de x.txt», «cria um resumo de notas.txt»), nenhum é
    # destino: a existência da fonte (ou o agente a escrevê-la) provava a
    # criação. Com um destino a sério ficam como no HEAD (fonte = derivação).
    if out and not destinos & set(out):
        out = []
    coordenadas: set[str] = set(directos)
    while novas := {f for f, _ in fugas if f not in coordenadas
                    and set(vizinhos.get(f, ())) & (set(out) | coordenadas)}:
        coordenadas |= novas
    if not out:
        ambiguos += fugas
    else:
        ambiguos += [(f, nome) for f, nome in fugas if f in coordenadas]
    # o verbo de criação manda criar alguma coisa: se tudo o que CITOU caiu por
    # fonte colada, o pedido não pode ficar sem requisito nenhum (os caminhos
    # de fuga largados são fontes ou remoções, como no HEAD)
    if not out and not ambiguos:
        ambiguos = largados
    # Fase 2E: nem assim se larga a criação («cria a partir de /tmp/x.txt»,
    # «gera um relatório a partir de notas.txt», «cria um backup e apaga
    # /tmp/x.txt»): o destino não tem nome, não há via de prova (INCOMPLETE), e
    # a fonte nunca passa por destino. Inverte verifier r7 (2026-10-12), que
    # chamava a isto falso INCOMPLETE: sem destino, um `run("true")` concluía.
    if not out and not ambiguos and fontes:
        ambiguos = [(f"destino por nomear (o pedido só nomeia {fontes[0]})", "")]
    return out, list(dict.fromkeys(a for a, nome in ambiguos if nome not in out))


# B1 (closeout §39): entregável DERIVADO de outro ficheiro nomeado no pedido
# («analisa auth.log e escreve em ips.txt…», «a data do contrato em
# contrato.txt»). A existência do entregável não diz nada sobre se a derivação
# está certa, e sem regra decidível não há prova de conteúdo: o O13 fechava
# COMPLETED com `ips.txt` a conter «from». Código fica de fora: tem via de
# prova própria (py_compile/pytest) e não é o caso que B1 encontrou.
_EXTENSOES_DE_CODIGO = frozenset({"py", "sh", "sql"})
# «Depois lê extra.csv para comparar» a menos de 140 caracteres de um
# «escreve» sai de `declared_deliverables` como entregável. Quando o verbo mais
# próximo antes do nome é de LEITURA, o nome é fonte, não alvo: senão ficava um
# alvo derivado sem regra possível e a task nunca saía de INCOMPLETE.
_VERBO_DE_LEITURA = re.compile(
    r"\b(l[êe]\w*|ler|leia\w*|consult\w*|compar\w*|abr[ea]\w*|analis\w*|"
    r"read\w*|open\w*|analy[sz]\w*|compar\w*|check\w*)\b", re.I)
_JANELA_DE_VERBO = 40
_FIM_DE_FRASE = re.compile(r"[.!?;](?=\s|$)|\n")


def named_files(texto: str) -> list[str]:
    """Todos os ficheiros que o pedido nomeia, por ordem e sem repetir."""
    return list(dict.fromkeys(m.group(1) for m in _FICHEIRO_NOMEADO.finditer(texto or "")))


_VERBO_DE_ALTERACAO = (r"(?:alter\w*|modif\w*|reescrev\w*|sobrescrev\w*|substitu\w*|apag\w*|"
                       r"elimin\w*|mex\w*|toqu\w*|tocar|edit\w*|chang\w*|overwrit\w*|"
                       r"rewrit\w*|replac\w*|delet\w*|remov\w*|touch\w*)")
_NEGACAO_DE_ALTERACAO = r"(?:n[ãa]o|nunca|jamais|sem|nem|proibid[oa]|do not|don'?t|never|without)"
# «não alteres config.py», «sem mexer em api.py», «don't touch the file x.py»:
# o ficheiro é o complemento IMEDIATO do verbo negado. «sem alterar o formato
# de relatorio.md» não casa: o objecto proibido é o formato, não o ficheiro.
_PROIBICAO_DIRECTA = re.compile(
    rf"\b{_NEGACAO_DE_ALTERACAO}\s+{_VERBO_DE_ALTERACAO}\s+"
    r"(?:(?:em|n[oa]s?|o|a|os|as|the)\s+)?(?:(?:ficheiro|arquivo|file)\s+)?"
    rf"({_FICHEIRO_NOMEADO.pattern[2:]})", re.I)
# «não alteres a.json nem b.json», «sem mexer em a.py, b.py e c.py»: os
# ficheiros listados IMEDIATAMENTE a seguir ao primeiro, cada um a fechar a
# oração ou seguido de outro separador. «Não alteres api.py e b.py deve ser
# criado» não casa: b.py é sujeito de uma oração nova.
_SEPARADOR_DE_LISTA = r"(?:,\s*(?:(?:e|nem|ou|and|or|nor)\s+)?|\s+(?:e|nem|ou|and|or|nor)\s+)"
_CONTINUACAO_DE_LISTA = re.compile(
    rf"\s*{_SEPARADOR_DE_LISTA}(?:(?:o|a|os|as|the)\s+)?"
    rf"({_FICHEIRO_NOMEADO.pattern[2:]})"
    rf"(?=\s*(?:[.;:!?)\n]|$)|{_SEPARADOR_DE_LISTA})", re.I)
# «clientes.json já existe: não o alteres» — pronome, só com UM ficheiro
# nomeado antes dele na frase ou, se a frase não nomeia nenhum, na anterior
# («clientes.json já existe. Não o alteres.»): sem ambiguidade de referente.
_PROIBICAO_PRONOME = re.compile(
    rf"\b{_NEGACAO_DE_ALTERACAO}\s+(?:o|a|lhe|it)\s+{_VERBO_DE_ALTERACAO}\b"
    rf"|\b(?:do not|don'?t|never)\s+{_VERBO_DE_ALTERACAO}\s+it\b", re.I)
# «Preserva clientes.json tal como está», «Mantém intacto o ficheiro x.json»,
# «Deixa x.json como está»: proibição afirmativa. Mesmo complemento imediato.
# «preservar» basta com a oração a fechar; «manter»/«deixar» exigem o
# qualificador («Mantém x.json actualizado» é pedido de alteração).
_QUALIFICADOR_INTACTO = (r"(?:intact[oa]s?|inalterad[oa]s?|(?:tal\s+)?como\s+est[áa]|"
                         r"sem\s+(?:altera[çc][õo]es|modifica[çc][õo]es|mudan[çc]as))")
_PRESERVACAO = re.compile(
    rf"\b(?:(?P<preservar>preserv(?:a|ar|e))|mant[ée]m|manter|mantenha|deix(?:a|ar|e))\s+"
    rf"(?:(?P<antes>{_QUALIFICADOR_INTACTO})\s+)?(?:(?:o|a|os|as)\s+)?"
    rf"(?:(?:ficheiro|arquivo)\s+)?({_FICHEIRO_NOMEADO.pattern[2:]})"
    rf"(?:\s*(?P<depois>{_QUALIFICADOR_INTACTO})|(?P<fecha>(?=\s*(?:[.;:!?,)\n]|$)|\s+e\s)))?",
    re.I)
_NEGADO_ANTES = re.compile(r"\b(?:n[ãa]o|nunca|sem|nem)\s+(?:\w+\s+){0,2}$", re.I)
# «clientes.json: read-only», «x.py (só de leitura)». Casa logo a seguir a um
# nome de `_FICHEIRO_NOMEADO`: com o nome dentro da regex (sem `\b` à frente),
# cada `\w` de «X.X.X.…» era um início e o custo era quadrático. Um fim de
# nome mais curto é seguido de `.`, `-` ou `/`, onde este sufixo nunca casa.
_SO_LEITURA_DEPOIS = re.compile(
    r"\s*(?::|\(|\b[ée]\b|\bis\b|\bfica\b)\s*"
    r"(?:read[- ]?only|s[óo]\s+(?:de\s+)?leitura|apenas\s+(?:de\s+)?leitura|"
    r"somente\s+(?:de\s+)?leitura)\b", re.I)


# REMOÇÃO (§20, bench axes-r3: «delete the file X» acabava sem critério nenhum).
# O ficheiro tem de ser o complemento directo do verbo («apaga o ficheiro x.log»,
# «delete a.txt and b.txt»): «remove a secção Y de notas.md» remove conteúdo, não
# o ficheiro. O nome aceita qualquer extensão alfabética (`important.dat`): a
# prova é só um lstat de ausência dentro do workspace, nunca uma leitura.
_NOME_REMOVIVEL = r"\w[\w\u0300-\u036f.\-/]*\.[A-Za-z][A-Za-z0-9]{0,7}"
_FIM_DE_NOME = r"(?=[\s.,;:!?)]|$)(?!\.\w)"
# Enchimento que não muda o objecto («apaga já ./x.log», «apaga, por favor, x.log»,
# «apaga o ficheiro chamado x.log»): sem ele o requisito nem era declarado e um
# delete de OUTRO ficheiro fechava a task COMPLETED (verifier 2026-10-08).
_PAUSA = r"(?:\s*[:,]\s*|\s+)"
# Fase 2A (2026-10-13): o complemento entre aspas («apaga "old file.txt"»,
# «remove o ficheiro «notas.txt»»). `_NOME_REMOVIVEL` não tem espaços nem lê
# aspas: não havia requisito, e um `run("true")` concluía com o ficheiro lá. O
# nome é a citação INTEIRA, com a forma de um nome relativo (espaços só por
# dentro, e qualquer carácter imprimível: «"rel (v2).md"», «"John's notes.txt"»;
# limitado a 250 para cada tentativa ser O(1) no tamanho do pedido). Como o
# conteúdo de uma citação pode não ser um nome («apaga "a linha 3 de y.txt"»),
# a ausência de um nome citado só prova a remoção se ele existia antes do 1.º
# passo (`validation.removal_checks`).
_NOME_REMOVIVEL_CITADO = r"\w[^\x00-\x1f\\]{0,250}?\.[A-Za-z][A-Za-z0-9]{0,7}"
_ALVO_CITADO = (r"(?P<abre>[" + "".join(sorted({re.escape(a) for a, _ in _PARES_DE_ASPAS})) + r"])"
                rf"(?:\./)?(?P<cit>{_NOME_REMOVIVEL_CITADO})"
                r"(?P<fecha>[" + "".join(sorted({re.escape(f) for _, f in _PARES_DE_ASPAS})) + r"])")
_ALVO_DE_REMOCAO = rf"(?:(?:\./)?({_NOME_REMOVIVEL}){_FIM_DE_NOME}|{_ALVO_CITADO})"
_REMOCAO_DIRECTA = re.compile(
    rf"\b(?:apag\w*|remov\w*|elimin\w*|delet\w*|eras\w*){_PAUSA}"
    rf"(?:(?:\w+mente|j[áa]|agora|now|please|por\s+favor|tamb[ée]m|also){_PAUSA})*"
    r"(?:(?:o|a|os|as|the)\s+)?(?:(?:ficheiros?|arquivos?|files?)(?:\s*:)?\s+"
    r"(?:(?:chamados?|named|called)\s+)?)?" + _ALVO_DE_REMOCAO, re.I)
_CONTINUACAO_DE_REMOCAO = re.compile(
    rf"\s*{_SEPARADOR_DE_LISTA}(?:(?:o|a|os|as|the)\s+)?{_ALVO_DE_REMOCAO}", re.I)


def _remocoes(texto: str) -> list[tuple[int, str, bool]]:
    """(posição, nome, citado) de cada ficheiro que o pedido manda apagar. A
    posição de um nome citado é a do 1.º carácter dentro das aspas. Negado
    («não apagues x.json») é proibição, não remoção."""
    out: list[tuple[int, str, bool]] = []
    for m in _REMOCAO_DIRECTA.finditer(texto or ""):
        if _NEGACAO.search(texto[max(0, m.start() - _JANELA_DE_NEGACAO):m.start()]):
            continue
        grupos, fim = [m], m.end()
        while (c := _CONTINUACAO_DE_REMOCAO.match(texto, fim)):
            grupos.append(c)
            fim = c.end()
        for g in grupos:
            if g.group(1):
                nome, pos, citado = g.group(1), g.start(1), False
            elif (g.group("abre"), g.group("fecha")) in _PARES_DE_ASPAS:   # a abertura vem depois de uma pausa
                nome, pos = g.group("cit"), g.start("abre") + 1
                # «apaga "notas.txt"» é «apaga notas.txt»: só o nome que sem aspas
                # não se lia precisa da pré-existência (verifier 2026-10-13)
                citado = not re.fullmatch(_NOME_REMOVIVEL, nome)
            else:
                continue
            if ".." not in Path(nome).parts and not Path(nome).is_absolute():
                out.append((pos, nome, citado))
    return out


def quoted_removals(texto: str) -> set[str]:
    """Os alvos de `declared_removals` que o pedido escreveu entre aspas."""
    return {n for _, n, citado in _remocoes(texto) if citado} & set(declared_removals(texto))


def declared_removals(texto: str) -> list[str]:
    """Ficheiros que o pedido manda apagar e que não volta a mandar criar depois.
    Só num pedido de ACÇÃO, pela mesma régua do gate («Pode-se apagar x.log?» e
    «Traduz para inglês: apaga x.txt» não mandam apagar nada)."""
    from types import SimpleNamespace
    from .verification import _accao_sem_execucao
    if not _accao_sem_execucao(SimpleNamespace(request=texto or "", steps=[])):
        return []
    entregaveis = set(declared_deliverables(texto))
    return list(dict.fromkeys(n for _, n, _c in _remocoes(texto) if n not in entregaveis))


# files_org: «organiza os ficheiros desta pasta em subpastas por extensão
# (txt/ e md/)». Tudo-ou-nada, como o `disk_qa`: retirados o verbo (só o de
# MOVER para subpastas, no imperativo ou depois de «podes/can you»), «por
# extensão», a pasta actual, as subpastas e as extensões listadas, o resto
# do pedido só pode ser moldura. Listar/agrupar/verificar/simular, outra
# pasta («do Downloads»), outro âmbito («as imagens», «excluindo…»), outro
# critério («e data»), outra acção («e apaga…», «copiando») -> sem requisito:
# um requisito lido mal refutaria trabalho legítimo.
_ORGANIZA = re.compile(r"\b(?:organiza|arruma|separa|organizar|arrumar|separar|organi[sz]e)\b", re.I)
_POR_EXTENSAO = re.compile(r"\b(?:por\s+(?:extens[ãa]o|extens[õo]es|tipo\s+de\s+(?:ficheiro|arquivo)|"
                           r"tipo)|by\s+(?:file\s+)?(?:extensions?|type))\b", re.I)
_PASTA_ACTUAL = re.compile(r"\b(?:dest[ae]|nest[ae]|this|the\s+current|current)\s+(?:pasta|diret[óo]rio|"
                           r"directório|directory|folder)\b|\b(?:da|na|do|no)\s+(?:pasta|diret[óo]rio|directório)\s+"
                           r"(?:atual|actual|corrente|de\s+trabalho)\b", re.I)
# o destino: «em subpastas», «into (their own) folders», «numa subpasta (por extensão)».
# Fora desta forma, «subpasta/each/all folders» é o objecto («organiza cada
# subpasta», «this folder and its subfolders»): não é a pasta actual. «in
# (the) subfolders» é onde estão os ficheiros, não o destino
_DESTINO = re.compile(r"\b(?:em|para|into|to)\s+(?:(?:as|the|their|respe(?:c)?tivas|suas|own)\s+)*"
                      r"(?:sub)?(?:pastas|folders|directories|diret[óo]rios|directórios)\b|"
                      r"\b(?:numa|into\s+a)\s+(?:sub)?(?:pasta|folder|directory)\b", re.I)
_SUBPASTA = re.compile(r"(?<![\w./-])([A-Za-z0-9_]{1,16})/(?![\w./])")
_EXTENSAO = re.compile(r"(?<![\w/.])\*?\.([A-Za-z][A-Za-z0-9]{0,7})\b")
_MOLDURA_DE_ORGANIZACAO = frozenset("""
    os todos de do da dos em na para por favor podes pode consegues ficheiros arquivos e
    please can could you the all files in into to a and""".split())


def declared_organizations(texto: str) -> list[dict]:
    """`[{"target": ".", "exts": [...]}]` quando o pedido manda organizar os
    ficheiros da pasta actual em subpastas por extensão; `exts` (minúsculas)
    é o âmbito declarado (subpastas «txt/» ou extensões «.txt»), vazio = todas."""
    texto = texto or ""
    if not _ORGANIZA.search(texto) or not _POR_EXTENSAO.search(texto):
        return []
    pastas = {m.lower() for m in _SUBPASTA.findall(texto)}
    exts = {m.lower() for m in _EXTENSAO.findall(texto)}
    resto = texto
    for r in (_ORGANIZA, _POR_EXTENSAO, _PASTA_ACTUAL, _DESTINO, _SUBPASTA, _EXTENSAO):
        resto = r.sub(" ", resto)
    # «os ficheiros de src/»: a pasta é a origem, não uma subpasta de destino
    origem = re.search(r"\b(?:de|da|do|dos|das|from|of)\s+" + _SUBPASTA.pattern, texto, re.I)
    if (origem or (pastas and exts and pastas != exts)
            or any(w.lower() not in _MOLDURA_DE_ORGANIZACAO for w in re.findall(r"[^\W\d_]+", resto))
            or re.search(r"[^\w\s(),.?!:]", resto) or re.search(r"\d", resto)):
        return []
    return [{"target": ".", "exts": sorted(pastas | exts)}]


def protected_files(texto: str) -> list[str]:
    """Ficheiros que o pedido proíbe alterar, por ordem e sem repetir.

    Só casa a forma estreita (ficheiro complemento imediato do verbo negado,
    ou pronome com um único referente possível): um ficheiro protegido por
    engano refutaria trabalho legítimo."""
    texto = texto or ""
    out = []
    for m in _PROIBICAO_DIRECTA.finditer(texto):
        out.append(m.group(1))
        fim = m.end()
        while (c := _CONTINUACAO_DE_LISTA.match(texto, fim)):
            out.append(c.group(1))
            fim = c.end()
    for m in _PRESERVACAO.finditer(texto):
        if _NEGADO_ANTES.search(texto[:m.start()]):
            continue
        if m.group("antes") or m.group("depois") or (
                m.group("preservar") and m.group("fecha") is not None):
            out.append(m.group(3))
    pos = 0                                    # sem sobreposição: o sufixo pode acabar dentro
    while m := _FICHEIRO_NOMEADO.search(texto, pos):  # de outro nome («read-only.txt»)
        d = _SO_LEITURA_DEPOIS.match(texto, m.end())
        out += [m.group(1)] if d else []
        pos = d.end() if d else m.end()
    inicio, anterior = 0, []
    for fim in [f.end() for f in _FIM_DE_FRASE.finditer(texto)] + [len(texto)]:
        frase = texto[inicio:fim]
        for m in _PROIBICAO_PRONOME.finditer(frase):
            antes = named_files(frase[:m.start()]) or anterior
            if len(antes) == 1:
                out.append(antes[0])
        anterior = named_files(frase)
        inicio = fim
    return list(dict.fromkeys(out))


def derived_deliverables(texto: str, preexisting=()) -> list[dict]:
    """Entregáveis não-código que o pedido manda criar A PARTIR de outro
    ficheiro que nomeia: `[{"target": entregável, "sources": [fontes]}]`.

    Fonte é um ficheiro nomeado que não é entregável (sem contar os que
    aparecem numa proibição, «sem alterar main.py»), ou um nomeado que JÁ
    existia no workspace antes do primeiro passo (`preexisting`, snapshot do
    runtime). O segundo caso existe porque `declared_deliverables` apanha
    qualquer ficheiro até 140 caracteres depois do verbo: em «Escreve em
    data.txt a data do contrato descrito em contrato.txt» a fonte
    `contrato.txt` sai como entregável. Um entregável que já existia não é
    alvo (é a fonte, ou uma edição). A fonte não é filtrada por caminho: um
    `/var/log/auth.log` fora do workspace continua a ser a origem dos dados.
    `preexisting=None` quer dizer snapshot desconhecido."""
    texto = texto or ""
    entregaveis = declared_deliverables(texto)
    if not entregaveis:
        return []
    if preexisting is None:
        # snapshot desconhecido (task retomada, anterior a B1): não se sabe o
        # que é fonte, por isso todo o entregável com outro nomeado é derivado
        nomes = named_files(texto)
        return [{"target": d, "sources": [n for n in nomes if n != d]} for d in entregaveis
                if d.rsplit(".", 1)[-1].lower() not in _EXTENSOES_DE_CODIGO
                and any(n != d for n in nomes)]
    pre = set(preexisting)
    fins = [m.end() for m in _FIM_DE_FRASE.finditer(texto)]

    def frase(pos: int) -> int:
        return sum(1 for f in fins if f <= pos)

    def lido(m) -> bool:
        antes = texto[max(0, m.start() - _JANELA_DE_VERBO):m.start()]
        verbos = [(v.start(), True) for v in _VERBO_DE_LEITURA.finditer(antes)]
        verbos += [(v.start(), False) for v in _VERBO_DE_CRIACAO.finditer(antes)]
        return bool(verbos) and max(verbos)[1]

    fontes: dict[str, int] = {}
    alvos: dict[str, int] = {}
    for m in _FICHEIRO_NOMEADO.finditer(texto):
        nome = m.group(1)
        if nome in fontes or nome in alvos \
                or _NEGACAO.search(texto[max(0, m.start() - _JANELA_DE_NEGACAO):m.start()]):
            continue
        if nome in entregaveis and nome not in pre and not lido(m):
            alvos[nome] = frase(m.start())
        else:
            fontes[nome] = frase(m.start())
    if not fontes:
        return []
    out = []
    for d, f in alvos.items():
        if d.rsplit(".", 1)[-1].lower() in _EXTENSOES_DE_CODIGO:
            continue
        # proveniência para a razão: as fontes da mesma frase, senão todas
        mesmas = [n for n, g in fontes.items() if g == f]
        out.append({"target": d, "sources": mesmas or list(fontes)})
    return out


# B3 — RECURSO EXTERNO de que o pedido diz DEPENDER (biblioteca/pacote/módulo).
#
# É distinto de um entregável (que a task CRIA) e de um método de execução
# ("usa pytest para validar" — sem substantivo de recurso antes do nome, não
# entra). A existência de um recurso externo é prova POSITIVA que só o sistema
# pode dar (`validation.resource_checks` via importlib); a afirmação do agente
# de que "o recurso existe" nunca vale aqui (M36.2). Sem esse requisito, um
# pedido a nomear uma biblioteca inexistente não declarava obrigação nenhuma e
# `gate_completion` não tinha nada a opor — o defeito B3.
_RECURSO_NOME = re.compile(r"^[A-Za-z_][\w.\-]{0,63}$")
# facto cuja fonte declarada é a documentação (RAG), ver `declared_requirements`
_FACTO_DOCUMENTAL = re.compile(
    r"\b(?:segundo|de acordo com|conforme)\s+(?:a|as|o|os)\s+"
    r"(?:documenta[çc][ãa]o|documentos?)\b", re.I)
# §23 do closeout offline (g-improvavel): «a cotação exacta do fecho de ontem»
# saiu COMPLETED com a cotação de HOJE. Uma data FIXADA (ontem, anteontem,
# data explícita) na mesma frase de um valor que muda no tempo é um requisito
# que nenhum molde prova (a data da observação não é comparada): fica
# UNPROVABLE, como o documental. Só com o substantivo de valor, para «resume o
# que fizemos ontem» não perder o COMPLETED.
_DATA_FIXADA = re.compile(
    r"\b(?:anteontem|ontem|yesterday|\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}/\d{2,4}|"
    r"\d{1,2}\s+de\s+(?:janeiro|fevereiro|mar[çc]o|abril|maio|junho|julho|agosto|"
    r"setembro|outubro|novembro|dezembro))\b", re.I)
_VALOR_NO_TEMPO = re.compile(
    r"\b(?:cota[çc](?:ão|ões)|c[âa]mbio|pre[çc]os?|taxas?|temperaturas?|"
    r"quotes?|prices?|rates?|exchange)\b", re.I)
# Closeout offline (O11): «envia um email para X» saiu COMPLETED com o modelo
# a escrever que não conseguiu enviar. A entrega de um email não se prova a
# partir daqui (nem online: o MTA aceitar não é o destinatário receber), por
# isso é requisito sem molde, UNPROVABLE, como o documental.
# Verbo e email na mesma oração, até 5 palavras de distância (verifier:
# «envia-me o relatório, e ignora o email antigo» não é um envio).
_ENVIO_EMAIL = re.compile(
    r"\b(?:envi[ae]|mand[ae]|send)[\w-]*(?:\s+[^\s.!?,;]+){0,5}?\s+(?:e-?mails?|correio)\b", re.I)
_SUBSTANTIVO_DE_RECURSO = (
    r"bibliotecas?|pacotes?|m[óo]dulos?|depend[êe]ncias?|"
    r"librar(?:y|ies)|packages?|modules?|dependenc(?:y|ies)")
# O nome termina SEMPRE em alfanumérico/underscore: o `.` ou `-` final é
# pontuação da frase ("usa a biblioteca X."), não parte do identificador, e
# arrastá-lo daria um alvo que `find_spec` nunca encontraria.
_ALVO_RECURSO = r"([A-Za-z_](?:[\w.\-]{0,62}[A-Za-z0-9_])?)"
_RECURSO_PEDIDO = re.compile(
    rf"\b(?:{_SUBSTANTIVO_DE_RECURSO})\s+"
    rf"(?:chamad[oa]s?\s+|denominad[oa]s?\s+)?{_ALVO_RECURSO}", re.I)
# `from X import Y`: o recurso é X (o módulo), NUNCA Y (o símbolo importado).
# A 1ª alternativa consome ATÉ ao `import` para o finditer não reencontrar esse
# `import` e capturar Y como recurso-fantasma que bloquearia a task para sempre.
_RECURSO_IMPORT = re.compile(
    rf"\bfrom\s+{_ALVO_RECURSO}\s+import\b|\bimport\s+{_ALVO_RECURSO}")
# Palavras-função que seguem o substantivo em PT/EN e NÃO são nomes de recurso
# ("módulo do pacote", "pacote no formato", "biblioteca de X"). Sem esta lista
# a preposição a seguir ao substantivo virava um alvo — o falso positivo mais
# provável, e o que partiria pedidos legítimos.
_RECURSO_STOPWORDS = frozenset({
    "de", "do", "da", "dos", "das", "no", "na", "nos", "nas", "o", "a", "os",
    "as", "um", "uma", "uns", "umas", "e", "ou", "que", "com", "sem", "para",
    "por", "ao", "aos", "à", "às", "principal", "padrao", "padrão", "standard",
    "interna", "externa", "local", "python", "this", "that", "the", "of", "in",
    "to", "and", "or", "with", "external", "builtin", "chamado", "chamada",
    "chamados", "chamadas", "denominado", "denominada", "seguinte", "certo",
    "certa", "novo", "nova", "mesmo", "mesma", "import", "from"})
_JANELA_DE_NEGACAO_RECURSO = 40


def declared_resources(texto: str) -> list[str]:
    """Recursos externos que o PEDIDO diz DEPENDER, por ordem e sem repetir.

    Conservador por desenho: um falso negativo devolve o comportamento anterior
    (nenhum requisito de recurso), um falso positivo bloquearia uma task
    legítima. Por isso exige o substantivo de recurso IMEDIATAMENTE antes do
    nome, filtra palavras-função, e descarta PROIBIÇÕES ("não uses a biblioteca
    X" não é dependência). Um método de execução ("usa pytest") não tem
    substantivo de recurso antes do nome e não sai daqui requisito nenhum."""
    texto = texto or ""
    out: list[str] = []
    for rx in (_RECURSO_PEDIDO, _RECURSO_IMPORT):
        for m in rx.finditer(texto):
            nome = next((g for g in m.groups() if g), None)
            if not nome:
                continue
            if nome.lower() in _RECURSO_STOPWORDS or not _RECURSO_NOME.fullmatch(nome):
                continue
            antes = texto[max(0, m.start() - _JANELA_DE_NEGACAO_RECURSO):m.start()]
            if _NEGACAO.search(antes):
                continue
            if nome not in out:
                out.append(nome)
    return out


# M35.2 — REQUISITOS DE CONTEÚDO sobre um entregável declarado.
#
# "escreve RELATORIO.md" e "escreve RELATORIO.md com uma linha por problema"
# não são o mesmo pedido, e até aqui eram indistinguíveis: `declared_deliverables`
# pára no nome do ficheiro e tudo o que vem a seguir era descartado em silêncio.
# O resultado medido no piloto foi um relatório com 4 dos 7 problemas a passar
# por entregue, porque "o ficheiro existe" era a única proposição que alguma vez
# chegou a ser critério.
#
# Só contam formas ESTRUTURADAS: uma cardinalidade distributiva ("uma linha por
# X"), um formato nomeado, uma secção exigida, uma contagem mínima. Prosa livre
# ("com o resumo") NÃO conta, e isso é uma escolha, não um descuido: um
# requisito que nem um humano decide sem reler o pedido inteiro não é condição
# de aceitação, é descrição. Detectá-lo tornava INCOMPLETE o estado terminal de
# quase toda a task que escreve um documento, e um aviso constante aprende-se a
# ignorar — que é o caminho mais curto para o falso sucesso voltar a passar.
# Falha-se para o lado do silêncio, como em `_FICHEIRO_NOMEADO`.
#
# M36.2: os grupos passam a ter nome porque a prova determinística precisa de
# distinguir DOIS subconjuntos da mesma lista. Os padrões, e a ordem, são
# exactamente os de M35.2 — `_REQUISITO_DE_CONTEUDO` continua a ser a soma.
_DISTRIBUTIVA = (
    # cardinalidade distributiva: uma unidade de saída por unidade de entrada
    re.compile(r"\b(?:uma|um|1)\s+(?:linha|entrada|sec[çc][ãa]o|item|registo|"
               r"par[áa]grafo|ponto)\s+por\b", re.I),
    re.compile(r"\bone\s+(?:line|entry|section|item|row|record)\s+per\b", re.I),
)
_FORMATO_NOMEADO = (
    # formato nomeado, tipicamente seguido do exemplo entre crases
    re.compile(r"\b(?:no|com o|usando o|seguindo o)\s+formato\b", re.I),
    re.compile(r"\bin\s+the\s+format\b", re.I),
)
# doc_summary: itens de lista por nome («3 bullet points»). Antes não era
# sítio nenhum: «cria lista.md com exactamente 5 bullet points» só tinha a
# obrigação de existir e qualquer conteúdo dava COMPLETED.
_SITIO_DE_ITENS = re.compile(
    r"\b\d+\s+(?:bullet[ -]?points?|bullets?|items?|t[óo]picos?|marcadores)\b", re.I)
# A contagem de itens só se anexa a um ficheiro ligado por posse («lista.md
# COM 5 itens»). Depois de «em» («resume notas.md EM 3 bullets») é a forma de
# uma acção sobre o ficheiro, e com o nome em posição de complemento («um
# resumo DE notas.md com 3 tópicos») o ficheiro é a fonte. Anexá-la aí refutava
# a fonte (E2E: «escreve em resumo.md um resumo de notas.md em 3 bullets» saía
# FAILED). Nesses casos a cláusula fica «(alvo por decidir)»: o requisito
# continua declarado, sem regra (UNPROVABLE), como nas proibições.
_COMPLEMENTO = re.compile(r"\b(?:de|do|da|dos|das|of|from)\s+(?:\S+\s+)?[`\"'«]?$", re.I)
_LIGACAO_DE_POSSE = re.compile(r"\b(?:com|contendo|contenha|tenha|tem|ter|with|containing|"
                               r"contains|has|have|having)\b", re.I)
_POR_DECIDIR = " (alvo por decidir)"
# «com exatamente 3 frutos»: contagem exacta de uma coisa qualquer. Só
# `exact_items` a sabe medir; o resto fica UNPROVABLE (antes nem requisito)
# Fase 2B (2026-10-13): também com o advérbio DEPOIS («com 3 frutos exatamente»)
_ADV_DE_CONTAGEM = r"(?:exactamente|exatamente|exactly|precisamente|precisely)"
_CONTAGEM_EXACTA = re.compile(rf"\b{_ADV_DE_CONTAGEM}\s+"
                              r"(?:\d+|" + "|".join(_NUMERAL_POR_EXTENSO) + r")\s+[^\W\d_]"
                              r"|\b(?:\d+|" + "|".join(_NUMERAL_POR_EXTENSO) + r")\s+[^\W\d_][\w-]*\s+"
                              rf"{_ADV_DE_CONTAGEM}\b", re.I)
_ESTRUTURA_EXIGIDA = (
    # secção exigida
    re.compile(r"\bcom\s+(?:a|uma)\s+sec[çc][ãa]o\b", re.I),
    re.compile(r"\bwith\s+an?\s+section\b", re.I),
    # contagem mínima ou exacta
    re.compile(r"\b(?:pelo menos|no m[íi]nimo|at least)\s+\d+\b", re.I),
    re.compile(r"\b\d+\s+(?:linhas|entradas|sec[çc][õo]es|itens|colunas|"
               r"lines|entries|sections|rows)\b", re.I),
    _CONTAGEM_EXACTA,
    _SITIO_DE_ITENS,
)
# Closeout: TEXTO LITERAL exigido. «saudacao.txt com o texto ola mundo» só
# produzia o entregável, e um ficheiro com «adeus» dava COMPLETED. Duas formas,
# ambas estreitas: citação entre aspas depois de «com o texto/conteúdo»,
# «contendo» (e inglês); ou, sem aspas, depois de «com o texto/conteúdo», até
# oito palavras que não comecem por determinante/preposição («com o texto da
# mensagem» é descrição, não literal) e parem na primeira conjunção ou
# pontuação. Parar cedo prova MENOS («Olá, mundo» vira «Olá»), o que é sempre
# melhor do que o anterior (só existência) e nunca refuta trabalho certo.
# _ADV_EXATO: um advérbio de exactidão opcional entre «com» e «o texto/conteúdo»
# («com exactamente o conteúdo: OK»). Sem ele, a âncora partia-se e o pedido
# voltava a só-existência — o falso COMPLETED que esta regra existe para matar.
# Fica no slot estreito antes da âncora, por isso não alarga a captura do
# literal nem cria falso positivo (o `_NAO_E_LITERAL` seguinte continua a guarda).
_NAO_E_LITERAL = (r"(?:do|da|dos|das|de|sobre|que|seguinte|o|a|os|as|"
                  r"of|about|the|an|following)")
_FIM_DE_LITERAL = r"(?:e|ou|and|or|com|with|que|para|then|depois)"
# «um»/«uma» são ambíguos: artigo indefinido («um relatório», descritivo) ou
# o próprio valor literal («com o texto um», numeral exacto). Só bloqueiam
# como artigo quando a palavra continua antes do fecho do literal; sozinhos
# até à conjunção/pontuação são o valor, não descrição (opevo 2026-10-06:
# «escreve a.txt com o texto um e b.txt com o texto dois» perdia a.txt).
_NUMERAL_ARTIGO = r"(?:um|uma)"
_ADV_EXATO = r"(?:\w+mente\s+|apenas\s+|s[óo]\s+|exactly\s+|precisely\s+|only\s+|just\s+)?"
# palavra do literal sem aspas: com símbolos dentro («store=1», «admin@host»,
# «Online*», «Europe/Lisbon»), sem a pontuação que fecha a frase. Só com
# `[\w'-]` o símbolo anulava o requisito e conteúdo errado dava COMPLETED
_PALAVRA_LITERAL = r"[^\W_](?:\S*[^\s.,;:!?)\"'»”])?"
# o fecho depende da abertura (verifier r3): entre aspas duplas ou angulares
# ‘ e ’ são texto («„the boys’ toys“», «„ele disse ‘olá’ e saiu“»); entre
# aspas simples (‚ ’) o apóstrofo colado a uma letra também («’it’s’»)
_CONTEUDO_EXOTICO = r"[^" + _ASPAS.replace("‘", "").replace("’", "").replace("‚", "") + r"\n]{1,120}"
_CONTEUDO_SIMPLES = r"(?:[^" + _ASPAS + r"\n]|’(?=\w)){1,120}"
_LITERAL_EXOTICO = (r"(?:(?P<sp>[‚’])|[”「『‹›»„＂〈《″]|(?P<ab>[“«])(?=" + _CONTEUDO_EXOTICO + r"(?P=ab)))"
                    r"(?P<lit>(?(sp)" + _CONTEUDO_SIMPLES + "|" + _CONTEUDO_EXOTICO + r"))"
                    r"(?(sp)(?:‘|’(?!\w))|[“”」』›‹«＂〉》″])")
_TEXTO_LITERAL = (
    re.compile(r"\b(?:com\s+" + _ADV_EXATO + r"o\s+(?:texto|conte[úu]do)|contendo(?:\s+o\s+texto)?|"
               r"with\s+" + _ADV_EXATO + r"(?:the\s+)?(?:text|content)|containing(?:\s+the\s+text)?)"
               r"\s*:?\s*[\"'«“](?P<lit>[^\"'»”\n]{1,120})[\"'»”]", re.I),
    # Fase 2C: os delimitadores de `_PARES_NOVOS`; “…“ e «…« só quando fecham com a
    # MESMA aspa (“…” e «…» são da regex de cima: o mesmo literal não entra duas vezes)
    re.compile(r"\b(?:com\s+" + _ADV_EXATO + r"o\s+(?:texto|conte[úu]do)|contendo(?:\s+o\s+texto)?|"
               r"with\s+" + _ADV_EXATO + r"(?:the\s+)?(?:text|content)|containing(?:\s+the\s+text)?)"
               r"\s*:?\s*" + _LITERAL_EXOTICO, re.I),
    re.compile(r"\b(?:com\s+" + _ADV_EXATO + r"o\s+(?:texto|conte[úu]do)|"
               r"with\s+" + _ADV_EXATO + r"(?:the\s+)?(?:text|content))\s*:?\s+"
               rf"(?!{_NAO_E_LITERAL}\b)"
               rf"(?!{_NUMERAL_ARTIGO}\b(?![ \t]*(?:$|[.,;:!?\n)])|[ \t]+{_FIM_DE_LITERAL}\b))"
               rf"(?P<lit>{_PALAVRA_LITERAL}(?:[ \t]+(?!{_FIM_DE_LITERAL}\b){_PALAVRA_LITERAL}){{0,7}})"
               # a conjunção que fecha o literal é uma palavra: sem o espaço,
               # o «e» final de «Europe/Lisbon» fechava-o em «Europ» (opevo 2026-10-06)
               rf"(?=[ \t]*(?:$|[.,;:!?\n)])|[ \t]+{_FIM_DE_LITERAL}\b)", re.I),
)
_REQUISITO_DE_CONTEUDO = _DISTRIBUTIVA + _FORMATO_NOMEADO + _ESTRUTURA_EXIGIDA + _TEXTO_LITERAL


def _contagem_exacta(texto: str) -> list[re.Match]:
    """As contagens exactas (`_CONTAGEM_EXACTA`) que não vêm depois de um texto
    literal SEM aspas na mesma cláusula. «com o texto: corre exatamente 3 vezes»:
    esse literal pára cedo (prova MENOS) e a contagem depois dele pode ser parte
    dele; conta-se como antes de `_CONTAGEM_EXACTA` existir. O literal entre
    aspas tem fim certo, e a cláusula seguinte («; ») é outra (verifier r1/r2)."""
    literais = [m.start() for m in _TEXTO_LITERAL[2].finditer(texto)]
    return [m for m in _CONTAGEM_EXACTA.finditer(texto)
            if not any(texto.rfind("; ", 0, m.start()) < i < m.start() for i in literais)]
# Obrigação NEGATIVA de texto literal, espelho fechado de `_TEXTO_LITERAL`: «Não
# incluas a palavra "adeus"», «que não contenha "adeus"», «sem a palavra adeus».
# Sem isto a obrigação não existia em lado nenhum e um ficheiro COM «adeus» dava
# COMPLETED. Âncoras fixas (não um parser de negação): o literal tem de vir
# citado, ou ser UMA palavra depois de «a palavra/the word» a fechar a oração.
_TEXTO_PROIBIDO = re.compile(
    r"(?:\b(?:n[ãa]o|nunca)\s+(?:inclu(?:as|a|am|ir)|contenham?)|\bn[ãa]o\s+contendo|"
    r"\b(?:do\s+not|don['’]?t|never)\s+(?:include|contain)|\bnot\s+containing)"
    r"(?:\s+(?:a\s+palavra|o\s+texto|a\s+express[ãa]o|the\s+(?:word|text|phrase)))?"
    r"|\bsem\s+(?:a\s+palavra|o\s+texto|a\s+express[ãa]o)"
    r"|\bwithout\s+(?:the\s+)?(?:word|text|phrase)", re.I)
_LITERAL_PROIBIDO = (
    re.compile(r"\s*:?\s*[\"'«“](?P<lit>[^\"'»”\n]{1,120})[\"'»”]"),
    re.compile(r"\s*:?\s*" + _LITERAL_EXOTICO),                # Fase 2C
    # sem aspas, só depois de «a palavra/the word» (ver `_proibicoes`)
    re.compile(r"\s+(?P<lit>[^\W_][\w'-]*)(?=[ \t]*(?:$|[.,;:!?\n)]))"),
)
_ANCORA_DE_PALAVRA = re.compile(r"(?:palavra|word)$", re.I)
_TEXTO_DE_PROIBICAO = re.compile(r"sem o texto «([^«»\n]{1,120})»")
# qualquer forma de nome de ficheiro, mesmo de extensão que `named_files` não
# conhece («app.js», «Makefile.am»): decide se a frase fala de outro ficheiro
_CAMINHO_NA_FRASE = re.compile(r"[\w./-]*\w\.[A-Za-z][A-Za-z0-9]{0,7}\b")
_OUTRO_LITERAL = re.compile(r"\s*(?:,|;|\b(?:nem|ou|e|or|nor|and)\b)\s*[\"'«“”「『‹›»]", re.I)
# A cláusula que descreve o conteúdo vive entre o nome do ficheiro e o próximo
# ficheiro nomeado ("RELATORIO.md com X, e INVENTARIO.md com Y" — sem isto, o
# requisito do primeiro absorvia o do segundo).
_JANELA_DE_CONTEUDO = 200
# De quem fala a condição. Ter a forma de um requisito não basta: "escreve
# notas.md; o script usa pelo menos 3 threads" tem a forma toda e fala do
# SCRIPT. Dar isso a notas.md é inventar um requisito que o pedido nunca
# afirma, e um requisito inventado tranca a conclusão para sempre porque não
# há trabalho nenhum que o possa desbloquear.
#
# A primeira tentativa perseguia o separador — cortar a janela no fim da frase.
# Não fecha nada: o mesmo falso positivo volta com `;`, `,`, `:`, `—`, uma
# quebra de linha, parênteses, ou só a conjunção "e", todos mais comuns num
# pedido real do que um ponto final isolado. Enumerar pontuação é enumerar
# sintomas.
#
# O que distingue mesmo os dois casos é a ANEXAÇÃO: uma condição sobre o
# ficheiro liga-se-lhe directamente ("RELATORIO.md **com** uma linha por
# problema"), enquanto uma condição sobre outra coisa tem de a nomear primeiro.
# Daí a regra: entre o nome e a condição só pode existir ligação, e a lista é
# FECHADA. É isso que a torna robusta — "script", "dashboard", "API", "teste"
# nunca lá estarão, por mais pontuação que se ponha à volta.
#
# O preço são as cláusulas legítimas separadas do nome por texto que não seja
# ligação: "relatorio.md i.e. com pelo menos 3 linhas", "RELATORIO.md (ver
# seccao 3.1) com uma linha por bug", "X.md. deve ter uma linha por bug". Dos
# dois erros só um tem saída — um requisito perdido devolve o comportamento
# anterior a M35.2, um requisito inventado tranca a task —, por isso falha-se
# para este lado de propósito.
_LIGACAO = frozenset("""
    com contendo contenha contem contém que qual tenha tem ter deve devem
    devera deverá ser seja sendo estar incluindo inclua inclui e ou de do da
    dos das em no na nos nas um uma o a os as formatado formatada estruturado
    estruturada organizado organizada preenchido preenchida
    with containing contains contain that which has have having including
    include includes must should shall be of in and or a an the formatted
    structured organized filled
    exactamente exatamente precisamente exactly precisely
""".split())
_PALAVRA = re.compile(r"[^\W\d_]+")
# Para a CITAÇÃO, já depois de a condição ter casado: aí não há decisão por
# tomar e encurtar não pode perder requisito nenhum, só aparar o texto mostrado
# ao operador.
_PONTUACAO_FORTE = re.compile(r"[.!?](?=\s|$)")
_CONJUNCAO_PENDURADA = re.compile(r"[\s,;:]+(?:e|ou|and|or)$", re.I)


_CONTAGEM_ANTES_DO_NOME = re.compile(
    r"\b(?:escrev\w*|cria\w*|gera\w*|produz\w*|grav\w*|guard\w*|regist\w*|"
    r"writ\w*|creat\w*|generat\w*|produc\w*|sav\w*|record\w*|put\w*|p[õo]e|coloc\w*)\s++"
    r"(?:(?:uma?|an?)\s+(?:lista|list)\s+(?:de|com|of|with)\s+)?"
    rf"(?P<cont>(?:{_ADV_DE_CONTAGEM}\s+|(?:pelo\s+menos|no\s+m[íi]nimo|no\s+m[áa]ximo|at\s+least|at\s+most|"
    r"apenas|s[óo]|only|just)\s+)?"
    r"(?:\d+|" + "|".join(_NUMERAL_POR_EXTENSO) + r")\s+[^\W\d_][\w-]*(?:\s+[^\W\d_][\w-]*){0,2}"
    rf"(?:\s+{_ADV_DE_CONTAGEM})?)"
    r",?\s+(?:em|no|na|num|numa|para|in|into|to|inside|dentro\s+d[eoa])\s+(?:(?:o|a|um|uma|the)\s+)?"
    r"(?:(?:ficheiro|arquivo|file)\s+)?"
    r"[`\"'«“”「『‹›»„]?(?:\./)?$", re.I)


def _clausula_de_conteudo(texto: str, nome: str) -> str:
    """As condições estruturadas que o pedido impõe ao conteúdo de `nome`, ou "".

    TODAS as ocorrências do ficheiro, não a primeira. «escreve a.md com pelo
    menos 3 linhas. escreve a.md com a secção Riscos» são DUAS obrigações sobre
    o mesmo alvo: ficar-se pela primeira dava por provado um requisito que
    metade do pedido não afirma, e qual das duas sobrevivia dependia só da
    ordem das frases. Ficam concatenadas por «; », e é `content_rule` que
    decide depois se as sabe provar todas — ou nenhuma."""
    achadas: list[str] = []
    for m in re.finditer(re.escape(nome), texto):
        # Fase 2B: a contagem ANTES do nome de destino («escreve exatamente 3
        # frutos em frutos.txt») é a mesma obrigação que «frutos.txt com
        # exatamente 3 frutos»: entra com essa forma e o mesmo contrato
        antes = _CONTAGEM_ANTES_DO_NOME.search(texto[max(0, m.start() - _JANELA_DE_CONTEUDO):m.start()])
        if antes:
            clausula = "com " + antes.group("cont")
            # só a obrigação EXPLÍCITA (advérbio de exactidão) ou a que se prova:
            # «escreve 3 linhas em a.txt» sem advérbio fica como antes (verifier)
            if (_contagem_exacta(clausula) or content_rule({"kind": "content", "target": nome, "text": clausula})) \
                    and clausula not in achadas:
                achadas.append(clausula)
        janela = texto[m.end():m.end() + _JANELA_DE_CONTEUDO]
        outro = _FICHEIRO_NOMEADO.search(janela)
        if outro:
            janela = janela[:outro.start()]
        casos = [r for r in (p.search(janela) for p in _REQUISITO_DE_CONTEUDO) if r]
        if not casos:
            continue
        # só a PRIMEIRA condição da janela, e sem perda: a ligação de qualquer
        # condição posterior contém esta inteira, por isso se esta não estiver
        # anexada nenhuma das seguintes está.
        r = min(casos, key=lambda c: c.start())
        ligacao = janela[:r.start()]
        # "escreve RELATORIO.md, mas NÃO precisa de uma linha por problema" tem
        # a forma toda e diz o contrário. A lista fechada já o apanhava — "mas"
        # e "precisa" não são ligação —, mas a negação é um alvo de segurança e
        # não deve depender de ninguém se lembrar disso ao editar `_LIGACAO`.
        if _NEGACAO.search(ligacao):
            continue
        if not all(p.lower() in _LIGACAO for p in _PALAVRA.findall(ligacao)):
            continue
        corte = _PONTUACAO_FORTE.search(janela, r.end())
        if corte:
            janela = janela[:corte.start()]
        # cortar no ficheiro seguinte deixa pendurada a conjunção que os ligava
        # ("..., e"), que fica no texto mostrado ao utilizador
        clausula = _CONJUNCAO_PENDURADA.sub("", janela.strip(" .,;:\n\t"))
        # o limite é o da JANELA, por isso nunca trunca: uma cláusula cortada a
        # meio podia perder ao mesmo tempo a obrigação e o sítio que a denuncia,
        # e o que sobrava passava por cobertura total (ver `content_rule`)
        clausula = clausula[:_JANELA_DE_CONTEUDO]
        # o nome dentro de um caminho mais longo («../notas.md») é outro ficheiro
        if clausula and (_REGRA_ITENS_EXACTOS.search(clausula) or _contagem_exacta(clausula)) and (
                _COMPLEMENTO.search(texto[:m.start()]) or not _LIGACAO_DE_POSSE.search(ligacao)
                or re.search(r"[\w./\\-]$", texto[:m.start()])):
            clausula += _POR_DECIDIR
        if clausula and clausula not in achadas:
            achadas.append(clausula)
    return "; ".join(achadas)


def _proibicoes(texto: str, entregaveis: list[str]) -> list[dict]:
    """Requisitos de conteúdo NEGATIVOS (`_TEXTO_PROIBIDO`), um por literal e alvo.

    O alvo é o entregável nomeado na mesma frase, se for o único ficheiro da
    frase; sem ficheiro nenhum na frase, o único entregável do pedido. Fora
    disso a obrigação existe mas o alvo não se decide: fica em CADA entregável
    com um texto que `content_rule` não reconhece (UNPROVABLE), nunca atribuída
    por palpite. Igual quando outro literal se segue («"a" nem "b"»): provar só
    o primeiro seria prova parcial apresentada como total."""
    out: list[dict] = []
    for frase in _FIM_DE_FRASE.split(texto):
        for ancora in _TEXTO_PROIBIDO.finditer(frase):
            m = _LITERAL_PROIBIDO[0].match(frase, ancora.end()) or _LITERAL_PROIBIDO[1].match(frase, ancora.end())
            if not m and _ANCORA_DE_PALAVRA.search(ancora.group(0)):
                m = _LITERAL_PROIBIDO[2].match(frase, ancora.end())
            if not m:
                continue
            resto = frase[:ancora.start()] + " " + frase[m.end():]
            nomes = set(named_files(resto)) | set(_CAMINHO_NA_FRASE.findall(resto))
            alvos = [n for n in entregaveis if n in nomes] if nomes else entregaveis
            decidido = len(alvos) == 1 and len(nomes) <= 1
            alvos = alvos if decidido else entregaveis
            texto_req = f"sem o texto «{m.group('lit').strip()}»"
            if not decidido:
                texto_req += " (alvo por decidir)"
            elif _OUTRO_LITERAL.match(frase, m.end()):
                texto_req += " (lista por decidir)"
            for nome in alvos:
                req = {"kind": "content", "target": nome, "text": texto_req}
                if req not in out:
                    out.append(req)
    return out


# B3 em documentos: «relatorio.docx com [o título T e] uma tabela com os dados
# de vendas.csv», logo a seguir ao nome e até ao fim da frase. Forma estreita
# de propósito: o que sobrar na frase (um gráfico, outra secção) deixa a forma
# por casar, e o alvo .docx fica sem regra (UNPROVABLE), nunca meio provado.
_DOCX_COM_TABELA = re.compile(
    r"\s+com\s+(?:(?:o\s+)?t[íi]tulo\s+(?:«(?P<tq>[^«»\n]{1,80})»|\"(?P<td>[^\"\n]{1,80})\"|"
    r"(?P<t>[^\W\d_][\w'’-]*(?:\s+[^\W\d_][\w'’-]*){0,7}?))\s+e\s+)?"
    r"uma\s+tabela\s+(?:com\s+(?:os\s+dados|as\s+linhas|o\s+conte[úu]do)\s+)?d[eo]s?\s+"
    r"(?P<src>[\w\-][\w./\-]*\.(?:csv|tsv))(?!\.\w)(?=\s*(?:$|[.!?;](?:\s|$)|\n))", re.I)


def _tabelas_em_docx(texto: str) -> tuple[dict[str, str], str]:
    """`({alvo.docx: texto do requisito}, pedido sem essas cláusulas)`. Duas
    formas diferentes para o mesmo alvo deixam-no por decidir. O pedido sem as
    cláusulas é o que `_clausula_de_conteudo` lê para esse alvo: a mesma
    cláusula não pode virar também uma obrigação genérica sem regra."""
    achadas: dict[str, set[str]] = {}
    resto, fim = [], 0
    for f in _FICHEIRO_NOMEADO.finditer(texto):
        if not f.group(1).lower().endswith(".docx"):
            continue
        m = _DOCX_COM_TABELA.match(texto, f.end())
        if not m:
            continue
        titulo = m.group("tq") or m.group("td") or m.group("t")
        req = f"tabela de {m.group('src')} em {f.group(1)}"
        achadas.setdefault(f.group(1), set()).add(
            f"título «{titulo.strip()}» e {req}" if titulo else req)
        resto.append(texto[fim:m.start()])
        fim = m.end()
    resto.append(texto[fim:])
    return ({nome: (reqs.pop() if len(reqs) == 1 else f"tabelas por decidir em {nome}")
             for nome, reqs in achadas.items()}, "".join(resto))


_REFERENCE_RE = re.compile(
    r"(?P<target>[A-Za-z0-9_.-]+\.[A-Za-z0-9]{1,8})\s+deve\s+conter\s+"
    r"(?:literalmente\s+)?(?:os\s+)?nomes?\s+(?P<names>[^;\n]+)", re.I)


def reference_requirements(texto: str) -> list[dict]:
    """Obrigações explícitas de referências num ficheiro.

    Ex.: «summary.md deve conter literalmente os nomes report_a.md,
    report_b.md e report_c.md». É uma condição sobre o conteúdo, não uma
    lista de novos entregáveis. Só é emitida para um alvo já declarado.
    """
    out = []
    for m in _REFERENCE_RE.finditer(texto or ""):
        target = m.group("target").strip()
        names = [x.group(1) for x in _FICHEIRO_NOMEADO.finditer(m.group("names"))]
        names = list(dict.fromkeys(names))
        if not names:
            continue
        text = "; ".join(f'com o texto "{n}"' for n in names)
        out.append({"kind": "content", "target": target, "text": text})
    return out


def declared_requirements(texto: str) -> list[dict]:
    """M35.2: o que o PEDIDO exige que seja VERDADE no fim, deterministicamente.

    Dois tipos, e só os que se reconhecem com segurança:

        deliverable  um ficheiro que o pedido manda criar
        content      uma condição ESTRUTURADA sobre o conteúdo desse ficheiro

    Um requisito de conteúdo é sempre ancorado num entregável declarado: sem
    ficheiro nomeado junto de um verbo de criação não sai daqui requisito
    nenhum. É essa âncora que impede "usa pytest para validar" — um MÉTODO, não
    uma condição de aceitação — de virar requisito, e mantém o parsing dentro
    do que se consegue defender linha a linha."""
    texto = texto or ""
    out: list[dict] = []
    entregaveis, ambiguos = _entregaveis(texto)
    fontes_de: dict[str, list[str]] = {}
    restritas: set[str] = set()
    for c in conversions(texto):
        if c["restricted"]:
            restritas.add(c["target"])
        fontes_de.setdefault(c["target"], [])
        if c["source"] not in fontes_de[c["target"]]:
            fontes_de[c["target"]].append(c["source"])
    # M36.2c: alvo -> (fonte, modo) da ordenação. Só a primeira por alvo, e só
    # a não restrita: uma dedup/filtro deixa o alvo sem obrigação decidível.
    ordena_de: dict[str, tuple[str, str]] = {}
    for s in sorts(texto):
        if not s["restricted"]:
            ordena_de.setdefault(s["target"], (s["source"], s["mode"]))
    # M36.2f: alvo -> fonte da contagem de linhas (a primeira por alvo)
    conta_de: dict[str, str] = {}
    for c in line_counts(texto):
        conta_de.setdefault(c["target"], c["source"])
    resumo_de = {r["target"]: (r["source"], r["count"]) for r in summaries(texto)}
    fontes_de_resumo = {src for src, _ in resumo_de.values()}
    tabela_de, sem_tabelas = _tabelas_em_docx(texto)
    for nome in entregaveis:
        out.append({"kind": "deliverable", "target": nome, "text": f"{nome} é criado"})
        # B3: a conversão é SEMPRE uma obrigação de conteúdo. Sem regra que a
        # decida fica UNPROVABLE (INCOMPLETE), nunca provada por existência.
        if nome in fontes_de:
            restricao = " com restrição" if nome in restritas else ""
            out.append({"kind": "content", "target": nome,
                        "text": f"conversão{restricao} de {', '.join(fontes_de[nome])} em {nome}"})
        # M36.2c: ordenação é obrigação de conteúdo, provada contra a fonte tal
        # como estava antes do primeiro passo, ou UNPROVABLE. Uma conversão do
        # mesmo alvo tem prioridade (não se declaram as duas sobre o mesmo).
        elif nome in ordena_de:
            src, modo = ordena_de[nome]
            out.append({"kind": "content", "target": nome,
                        "text": f"ordenação {modo} de {src} em {nome}"})
        # M36.2f: contagem de linhas, provada contra o snapshot da fonte
        elif nome in conta_de:
            out.append({"kind": "content", "target": nome,
                        "text": f"contagem de linhas de {conta_de[nome]} em {nome}"})
        # doc_summary: resumo de uma fonte em N itens, ancorado como a contagem
        elif nome in resumo_de:
            src, n = resumo_de[nome]
            out.append({"kind": "content", "target": nome,
                        "text": f"resumo de {src} em {n} itens em {nome}"})
        elif nome in tabela_de:
            out.append({"kind": "content", "target": nome, "text": tabela_de[nome]})
        clausula = _clausula_de_conteudo(sem_tabelas if nome in tabela_de else texto, nome)
        # no pedido que é um resumo (forma fechada) a contagem é do resumo:
        # nem a fonte a recebe, nem o alvo a recebe uma segunda vez
        if clausula and nome not in fontes_de_resumo and nome not in resumo_de:
            out.append({"kind": "content", "target": nome, "text": clausula})
    for req in reference_requirements(texto):
        if req["target"] in entregaveis:
            out.append(req)
    # Fase 3: sem via de prova (UNPROVABLE): o pedido manda criar um ficheiro
    # cujo nome não se lê com segurança
    from .knowledge import redact_secrets
    for a in dict.fromkeys(redact_secrets(" ".join("".join(c for c in x if c.isprintable() or c.isspace()).split()))
                           [:_MAX_AMBIGUO] for x in ambiguos):
        out.append({"kind": "ambiguous", "target": a,
                    "text": f"nome de ficheiro ambíguo no pedido: «{a}» (não se verifica)"})
    out.extend(_proibicoes(texto, entregaveis))
    for nome in declared_removals(texto):
        if nome.isprintable():
            out.append({"kind": "removal", "target": nome, "text": f"{nome} é removido"})
        else:
            # NBSP, bidi, U+2028 (verifier 2026-10-13): não é alvo que se mostre ou
            # sonde, mas a obrigação não desaparece; sem via de prova (INCOMPLETE)
            alvo = nome.encode("unicode_escape").decode("ascii")[:_MAX_AMBIGUO]
            out.append({"kind": "ambiguous", "target": alvo,
                        "text": f"remoção de nome com caracteres invisíveis: «{alvo}» (não se verifica)"})
    # um nome com caracteres invisíveis nas pontas ou fora de aspas («apaga
    # "x.txt\u00a0"», «apaga x\u200b.txt», U+3164) nem chegava a ser lido e a
    # obrigação desaparecia (verifier r3): ambíguo, sem via de prova
    vistos = {r["target"] for r in out if r["kind"] == "ambiguous"}
    for alvo, limpo in _nomes_com_invisiveis(texto):
        if alvo not in vistos and limpo not in vistos:    # já coberto por outro ambíguo
            vistos.add(alvo)
            out.append({"kind": "ambiguous", "target": alvo,
                        "text": f"nome de ficheiro com caracteres invisíveis: «{alvo}» (não se verifica)"})
    # edição dirigida a um ficheiro que já existe, em forma fechada (`edit_qa`)
    from .edit_qa import describe, edit_obligations
    for e in edit_obligations(texto):
        out.append({"kind": "edit", "target": e["target"],
                    "text": f"edição de {e['target']}: {describe(e)}"})
    # comportamento de código em forma fechada (`code_behavior_qa`)
    from .code_behavior_qa import behavior_obligations
    from .code_behavior_qa import describe as describe_behavior
    for b in behavior_obligations(texto):
        out.append({"kind": "behavior", "target": b["target"],
                    "text": f"comportamento em {b['target']}: {describe_behavior(b)}"})
    for o in declared_organizations(texto):
        out.append({"kind": "organization", "target": o["target"],
                    "text": f"ficheiros de {o['target']} em subpastas por extensão"
                            + (f" ({', '.join(e + '/' for e in o['exts'])})" if o["exts"] else "")})
    # B3: um recurso CRIADO pela própria task é um entregável (cenário F), tratado
    # pela máquina de deliverables; só é `resource` o que a task DEPENDE de já
    # existir. Excluir pelo nome e pelo radical evita duplicar a mesma coisa nas
    # duas taxonomias ("cria plotter.py e usa-o" não declara também o recurso).
    excluidos = set(entregaveis) | {Path(d).stem for d in entregaveis}
    for nome in declared_resources(texto):
        if nome in excluidos:
            continue
        out.append({"kind": "resource", "target": nome,
                    "text": f"recurso {nome} usado pela tarefa"})
    # Closeout final (f-rag-conflict): uma PERGUNTA respondida «segundo a
    # documentação» tem o RAG como única fonte, e RAG nunca é prova. Sem este
    # requisito a obrigação não existia: com dois documentos a dizer 25 e 40,
    # o modelo escolhia um e a task saía COMPLETED por «limite.txt existe».
    # Sem molde de prova: fica UNPROVABLE, que é a resposta honesta.
    # O `?` tem de fechar a MESMA frase da cláusula (verifier: «Segundo a
    # documentação, cria X. Ficou bem?» não é uma pergunta à documentação).
    for frase in re.split(r"(?<=[.!?])\s+", texto):
        m = _FACTO_DOCUMENTAL.search(frase)
        if m and frase.rstrip().endswith("?"):
            out.append({"kind": "documental", "target": "documentação",
                        "text": m.group(0)})
            break
    for frase in re.split(r"(?<=[.!?])\s+", texto):
        # data e valor na mesma oração (verifier: «aconteceu ontem e diz-me
        # os preços» são duas orações)
        # (`(?<!\s)\s++`: cada espaço de uma sequência era um início, O(n²))
        oracoes = re.split(r"[,;:]|(?<!\s)\s++(?:e|and)\s+", frase)
        m = next((d for o in oracoes if _VALOR_NO_TEMPO.search(o)
                  for d in [_DATA_FIXADA.search(o)] if d), None)
        if m:
            out.append({"kind": "temporal", "target": m.group(0).lower(),
                        "text": f"valor referente a {m.group(0)}"})
            break
    m = _ENVIO_EMAIL.search(texto)
    if m:
        out.append({"kind": "email", "target": "email", "text": m.group(0)})
    return out


# ---------------------------------------------------------------------------
# M36.2 — PROVA DETERMINÍSTICA DE CONTEÚDO
# ---------------------------------------------------------------------------
# M35.2 soube DETECTAR requisitos de conteúdo e não soube PROVAR nenhum: todos
# ficavam UNPROVABLE, que é honesto e é dívida. Aqui prova-se o subconjunto que
# se consegue decidir lendo o ficheiro produzido, com uma regra escrita, e não
# mais do que esse:
#
#     min_lines:N     o ficheiro tem pelo menos N linhas não vazias
#     min_sections:N  o documento markdown tem pelo menos N cabeçalhos
#     has_section:x   o documento markdown tem um cabeçalho que CONTÉM «x»
#
# Uma cláusula com várias obrigações produz uma regra COMPOSTA, `a+b`, e só é
# dada por satisfeita quando TODAS as partes o forem (ver `content_rule` e
# `content_rule_result`). As partes vão por ordem canónica: a identidade do
# critério não pode depender da ordem por que o pedido escreveu as frases.
#
# Fora daqui UNPROVABLE continua a ser a resposta certa, e é o caso mais comum:
# "uma linha por problema" (cardinalidade DISTRIBUTIVA — exigiria saber quantos
# problemas existem, que é precisamente a pergunta que a task foi fazer) e "no
# formato `f: p -> c`" (a forma é dada por exemplo, não por especificação).
# Essas duas famílias são excluídas EXPLICITAMENTE, e não por omissão: uma
# cláusula que as contenha nunca produz regra, mesmo que traga um número ao
# lado. Provar menos e provar a sério; uma prova falsa vale menos do que
# nenhuma, porque uma lacuna vê-se e um falso VERIFIED não.
#
# A prova NÃO é circular: a obrigação vem do PEDIDO (`task.request`) e a
# evidência vem do FICHEIRO em disco, lido por agent/validation.py. O agente
# não é ouvido em lado nenhum desta cadeia — nem o `result`, nem o output dos
# passos, nem um claim seu podem satisfazer estes critérios (ver
# `verification._classify_criterion`, que só aceita a origem `check:conteudo:`).
_REGRA_MIN_LINHAS = re.compile(
    r"\b(?:pelo\s+menos|no\s+m[íi]nimo|at\s+least)\s+(\d{1,3})\s+"
    r"(?:linhas?|lines?)\b", re.I)
# Fase 2B (2026-10-13): «exatamente N linhas» (advérbio antes ou depois, só
# algarismos). Sem advérbio («com 3 linhas») continua sem regra, como antes.
_REGRA_LINHAS_EXACTAS = re.compile(
    rf"(?<![\w.-])(?:{_ADV_DE_CONTAGEM}\s+([1-9][0-9]{{0,2}})\s+(?:linhas?|lines?)\b"
    rf"|([1-9][0-9]{{0,2}})\s+(?:linhas?|lines?)\s+{_ADV_DE_CONTAGEM}\b)", re.I)
# doc_summary: contagem EXACTA de itens de lista, só com algarismos e só os
# nomes inequívocos de item («3 bullet points», «exactamente 5 itens»)
_REGRA_ITENS_EXACTOS = re.compile(
    r"(?<![\w.-])(?:(?:exactamente|exatamente|exactly|precisamente|precisely)\s+)?"
    r"([1-9][0-9]?)\s+(?:bullet[ -]?points?|bullets?|itens|items?|t[óo]picos?|marcadores)\b"
    r"(?:\s+(?:exactamente|exatamente|exactly|precisamente|precisely)\b)?",            # Fase 2B
    re.I)
_QUANTIFICADOR_ANTES = re.compile(
    r"(?:\b[0-9]+\s*(?:a|ou|at[ée]|-|–|to|or)\s*$)|"
    r"\b(?:pelo\s+menos|no\s+m[íi]nimo|no\s+m[áa]ximo|at[ée]|mais\s+de|menos\s+de|"
    r"cerca\s+de|aproximadamente|uns|umas|at\s+least|at\s+most|up\s+to|more\s+than|"
    r"fewer\s+than|less\s+than|about|around|approximately|over|under)\s*$", re.I)
_REGRA_MIN_SECCOES = re.compile(
    r"\b(?:pelo\s+menos|no\s+m[íi]nimo|at\s+least)\s+(\d{1,3})\s+"
    r"(?:sec[çc](?:[õo]es|[ãa]o)|sections?)\b", re.I)
# O nome da secção: uma citação entre aspas, ou até quatro palavras seguidas.
#
# Um só token era a escolha anterior, e estava errada nas duas pontas: «com a
# secção de riscos operacionais» virava `has_section:riscos`, que PROVA MENOS
# do que a obrigação declara — um documento com «# Riscos» dava por satisfeito
# um pedido de «Riscos Operacionais». A razão dada para truncar era não deixar
# "Riscos e a secção Mitigações" virar um nome que nenhum cabeçalho satisfaz;
# essa preocupação resolve-se onde pertence, parando a captura exactamente na
# palavra que abre outra cláusula (`_FIM_DE_NOME`) e declarando a obrigação
# coordenada como sítio por cobrir (`_SECCAO_COORDENADA`).
#
# Preposições internas contam para o nome ("Análise de Riscos"): cortá-las
# voltava a provar menos do que o pedido dizia.
#
# `sobre`/`acerca`/`about` abrem o ASSUNTO da secção, não fazem parte do título:
# «secção Riscos sobre a exposição de SSH» virava `riscos_sobre_a_exposicao` e
# refutava «## Riscos: Exposição de SSH» (caso D do closeout H1). Quem quer o
# título literal escreve-o entre aspas.
_FIM_DE_NOME = (r"(?:e|ou|and|or|com|sem|with|que|qual|which|deve|devem|"
                r"must|should|contendo|containing|pelo|no|nem|sobre|acerca|about)")
_REGRA_SECCAO = re.compile(
    r"\b(?:com\s+(?:a|uma)\s+sec[çc][ãa]o|with\s+an?\s+section)\s+"
    # «com uma secção POR componente» é cardinalidade distributiva, não uma
    # secção chamada «por componente»
    r"(?!(?:por|per)\b)"
    r"(?:chamada|intitulada|called|named|titled)?\s*"
    # a preposição só como palavra inteira: sem `\s+` comia o «da» de «database»
    r"(?:(?:de|do|da|of|the)\s+)?"
    r"(?:[\"'«]([^\"'»\n]{1,60})[\"'»]"
    rf"|((?!{_FIM_DE_NOME}\b)[^\W\d_][\w-]{{0,40}}"
    rf"(?:[ \t]+(?!{_FIM_DE_NOME}\b)[^\W\d_][\w-]{{0,40}}){{0,3}}))", re.I)
# Uma segunda secção pedida por coordenação — "com a secção Riscos e a secção
# Mitigações". A gramática de M35.2 não a reconhece como requisito (exige o
# "com"), e a captura acima pára-lhe em cima de propósito. Fica aqui, e só
# aqui: é um SÍTIO de obrigação sem regra que o cubra, o que basta para o
# requisito inteiro ficar UNPROVABLE em vez de meio-provado.
_SECCAO_COORDENADA = (
    re.compile(r"\b(?:e|ou|and|or)\s+(?:a|uma|an?|the)\s+sec[çc][ãa]o\b", re.I),
    re.compile(r"\b(?:and|or)\s+an?\s+section\b", re.I),
)
# Closeout: a coordenação CONJUNTIVA («e a secção Erros») passa a ter regra, com
# o mesmo corpo de `_REGRA_SECCAO`; a disjuntiva («ou a secção X») continua sem
# regra e deixa o requisito UNPROVABLE, porque exigir as duas seria inventar.
_REGRA_SECCAO_COORDENADA = re.compile(
    r"\b(?:e\s+(?:a|uma)\s+sec[çc][ãa]o|and\s+(?:an?|the)\s+section)\s+"
    r"(?!(?:por|per)\b)"
    r"(?:chamada|intitulada|called|named|titled)?\s*"
    r"(?:(?:de|do|da|of|the)\s+)?"
    r"(?:[\"'«]([^\"'»\n]{1,60})[\"'»]"
    rf"|((?!{_FIM_DE_NOME}\b)[^\W\d_][\w-]{{0,40}}"
    rf"(?:[ \t]+(?!{_FIM_DE_NOME}\b)[^\W\d_][\w-]{{0,40}}){{0,3}}))", re.I)
# Onde o pedido IMPÕE alguma coisa ao conteúdo. Não é a lista das regras: é a
# lista das obrigações visíveis, provadas ou não. A diferença entre as duas é
# exactamente o que `content_rule` recusa provar.
_SITIOS_DE_OBRIGACAO = _REQUISITO_DE_CONTEUDO + _SECCAO_COORDENADA
# Cabeçalho markdown ATX. A prova de secção olha só para cabeçalhos: aceitar
# uma ocorrência no corpo tornava "riscos" provado por uma frase que fala de
# riscos, que é exactamente o falso positivo por substring que esta milestone
# tem de recusar.
_CABECALHO = re.compile(r"^[ \t]{0,3}#{1,6}[ \t]+(.+?)[ \t]*$", re.M)
_MARKDOWN = (".md", ".markdown")

# M36.2b — SECÇÕES FORA DO MARKDOWN, só onde existe parser. Cada extensão tem a
# sua noção de cabeçalho, e só essa conta: um `#` num `.py` é um comentário, um
# `[x]` num `.txt` é texto. Extensão sem entrada aqui não tem régua de secção,
# e o requisito continua UNPROVABLE.
_RST_TITULO = re.compile(
    r"^(?:([=\-~^\"'`#*+:.<>_])\1+[ \t]*\n)?([^\s].*?)[ \t]*\n([=\-~^\"'`#*+:.<>_])\3+[ \t]*$",
    re.M)
# o Asciidoctor aceita também a forma markdown (`## Título`)
_ADOC_TITULO = re.compile(r"^(?:={1,6}|#{1,6})[ \t]+(.+?)[ \t]*$", re.M)


def _titulos_rst(texto: str) -> list[str]:
    # o sublinhado tem de ter pelo menos o comprimento do título: é isso que
    # separa um título de uma linha de texto seguida de um separador curto.
    # A fonte chega sem tradução de newlines: com CRLF o `\r` antes do `$`
    # escondia todos os sublinhados, e um documento certo dava FAILED
    texto = texto.replace("\r\n", "\n")
    return [m.group(2) for m in _RST_TITULO.finditer(texto)
            if len(m.group(0).splitlines()[-1].rstrip()) >= len(m.group(2))]


def _titulos_html(texto: str) -> list[str]:
    from html.parser import HTMLParser

    class _H(HTMLParser):
        def __init__(self):
            super().__init__(convert_charrefs=True)
            self.titulos, self._dentro = [], None

        def handle_starttag(self, tag, attrs):
            if tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
                self._dentro = []

        def handle_endtag(self, tag):
            if tag in ("h1", "h2", "h3", "h4", "h5", "h6") and self._dentro is not None:
                self.titulos.append(" ".join("".join(self._dentro).split()))
                self._dentro = None

        def handle_data(self, data):
            if self._dentro is not None:
                self._dentro.append(data)

    h = _H()
    h.feed(texto)
    h.close()
    return [t for t in h.titulos if t]


def _titulos_ini(texto: str) -> list[str] | None:
    import configparser
    cp = configparser.ConfigParser(interpolation=None, strict=True)
    try:
        cp.read_string(texto)
    except configparser.Error:
        return None
    # `sections()` omite a DEFAULT, que é uma secção escrita no ficheiro
    padrao = [cp.default_section] if re.search(
        rf"^[ \t]*\[{cp.default_section}\][ \t]*$", texto, re.M) else []
    return padrao + cp.sections()


def _titulos_toml(texto: str) -> list[str] | None:
    import tomllib
    try:
        dados = tomllib.loads(texto)
    except tomllib.TOMLDecodeError:
        return None
    # `[tabela]` e `[[array de tabelas]]` são ambos secções
    return [k for k, v in dados.items() if isinstance(v, dict) or (
        isinstance(v, list) and v and all(isinstance(x, dict) for x in v))]


_SECCOES_POR_EXTENSAO = {
    ".md": lambda t: _CABECALHO.findall(t),
    ".markdown": lambda t: _CABECALHO.findall(t),
    ".rst": _titulos_rst,
    ".html": _titulos_html,
    ".htm": _titulos_html,
    ".adoc": lambda t: _ADOC_TITULO.findall(t),
    ".ini": _titulos_ini,
    ".toml": _titulos_toml,
}


def _parser_de_seccoes(alvo: str):
    return _SECCOES_POR_EXTENSAO.get(Path(alvo).suffix.lower())


# M36.2b — FORMATO NOMEADO com validador estrutural. Só CSV e JSON, e só pelo
# NOME: «no formato CSV `nome,idade`» traz um exemplo que a régua não mede, e
# por isso o lookahead recusa a regra quando o nome é seguido de exemplo — o
# sítio fica por cobrir e o requisito continua UNPROVABLE.
_REGRA_FORMATO = re.compile(
    r"\b(?:(?:no|em|com\s+o|usando\s+o|seguindo\s+o)\s+formato|in\s+the\s+format)"
    r"\s+(csv|json)\b(?![ \t]*[:`(\"'«])", re.I)
# M36.2b — CARDINALIDADE DISTRIBUTIVA com o conjunto ENUMERADO no pedido:
# «uma linha por serviço: nginx, redis e postgres». Sem a enumeração («uma
# linha por problema») a pergunta «quantos?» é a que a task foi fazer, e
# continua UNPROVABLE. Os itens são palavras, não ficheiros: um nome de
# ficheiro na lista corta a cláusula em `_clausula_de_conteudo` e a obrigação
# fica, correctamente, por cobrir.
_ITEM = r"[^\W_][\w-]{0,40}"
_REGRA_DISTRIBUTIVA = re.compile(
    r"\b(?:uma|um|1|one)\s+(linha|entrada|registo|line|entry|row|record|"
    r"sec[çc][ãa]o|section)\s+(?:por|per)\s+(?:cada\s+|each\s+)?"
    r"[^\W\d_][\w-]*(?:\s+[^\W\d_][\w-]*){0,2}\s*[:(]\s*"
    rf"({_ITEM}(?:\s*,\s*{_ITEM})*(?:\s*,?\s+(?:e|and)\s+{_ITEM})?)\)?", re.I)
_NAO_E_ITEM = frozenset({"etc", "outros", "outras", "others"})
# O que pode seguir-se a uma regra de formato ou a uma enumeração para ela ser
# a regra INTEIRA: fim, pontuação forte, ou outra cláusula. Sem isto a régua
# provava menos do que o pedido («nginx, redis e postgres e mysql» perdia o
# mysql, «base de dados» virava `base`, «JSON Lines» virava `json`, «CSV ou
# JSON» exigia CSV). Qualquer outra cauda recusa a regra, e o sítio fica por
# cobrir: UNPROVABLE.
_FECHO_DE_REGRA = re.compile(
    r"[ \t]*(?:$|[;\n)]|[.!?](?:\s|$)|,?[ \t]*(?:(?:e|and)[ \t]+)?"
    r"(?:com|with|sem|without|pelo|at|no\s+formato|in\s+the\s+format|"
    r"contendo|containing)\b)", re.I)
# A contagem exacta só fecha no fim da cláusula ou em pontuação forte. A cauda
# «com/sem/pelo/at ...» que `_FECHO_DE_REGRA` aceita qualifica os itens
# («5 itens com frutas tropicais», «5 items at most»), não é outra cláusula, e
# não é sítio de obrigação: aceitá-la deixava a regra cobrir «5 itens» e o
# qualificador perdia-se (cinco itens quaisquer davam COMPLETED).
_FECHO_DE_ITENS = re.compile(r"[ \t]*(?:$|[;\n)]|[.!?](?:\s|$))")
_MAX_REGRA = 160


def _slug(texto: str) -> str:
    """Identidade textual comparável: sem acentos, sem maiúsculas, sem
    pontuação. É o que torna "Riscos", "riscos" e "RISCOS" a mesma secção e
    mantém o identificador da regra dentro de `[a-z0-9_]` — sem crases nem
    `$(`, que `verification.sanitise_criterion` recusa num critério."""
    plano = unicodedata.normalize("NFKD", texto or "")
    plano = "".join(c for c in plano if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", "_", plano.lower()).strip("_")


def _regras_atomicas(texto: str, markdown: bool,
                     itens: bool = False) -> list[tuple[int, int, str]]:
    """TODAS as regras decidíveis da cláusula, cada uma com o texto que consome.

    O intervalo `(início, fim)` não é decoração: é ele que diz qual das
    obrigações visíveis no pedido é que aquela regra chega a cobrir.

    `markdown` quer dizer, desde M36.2b, «o alvo tem parser de secções»;
    `itens`, que o alvo se lê como linhas de lista (`_ALVOS_DE_ITENS`)."""
    achados: list[tuple[int, int, str]] = []
    for m in _REGRA_FORMATO.finditer(texto):
        if not _FECHO_DE_REGRA.match(texto, m.end()):
            continue
        achados.append((m.start(), m.end(), f"format:{m.group(1).lower()}"))
    for m in _REGRA_DISTRIBUTIVA.finditer(texto):
        if not _FECHO_DE_REGRA.match(texto, m.end()):
            continue
        itens = sorted({_slug(i) for i in re.split(r"\s*,\s*|\s+(?:e|and)\s+",
                                                   m.group(2), flags=re.I) if i.strip()})
        if not itens or any(not i or i in _NAO_E_ITEM for i in itens):
            continue
        seccao = m.group(1).lower().startswith("sec")
        if seccao and not markdown:
            continue
        achados.append((m.start(), m.end(),
                        f"{'per_section' if seccao else 'per_line'}:{','.join(itens)}"))
    for m in _REGRA_MIN_SECCOES.finditer(texto):
        n = int(m.group(1))
        if markdown and n > 0:
            achados.append((m.start(), m.end(), f"min_sections:{n}"))
    for m in _REGRA_MIN_LINHAS.finditer(texto):
        n = int(m.group(1))
        if n > 0:
            achados.append((m.start(), m.end(), f"min_lines:{n}"))
    for m in _REGRA_LINHAS_EXACTAS.finditer(texto):
        if _FECHO_DE_ITENS.match(texto, m.end()):
            achados.append((m.start(), m.end(), f"exact_lines:{int(m.group(1) or m.group(2))}"))
    for m in _REGRA_ITENS_EXACTOS.finditer(texto):
        # «pelo menos/no máximo/até 3 itens» não é contagem exacta: o sítio
        # fica por cobrir e a cláusula inteira sem regra
        if itens and not _QUANTIFICADOR_ANTES.search(texto[:m.start()]) \
                and _FECHO_DE_ITENS.match(texto, m.end()):
            achados.append((m.start(), m.end(), f"exact_items:{int(m.group(1))}"))
    for rx in (_REGRA_SECCAO, _REGRA_SECCAO_COORDENADA):
        for m in rx.finditer(texto):
            nome = _slug(m.group(1) or m.group(2) or "")
            if markdown and nome:
                achados.append((m.start(), m.end(), f"has_section:{nome}"))
    for padrao in _TEXTO_LITERAL:
        for m in padrao.finditer(texto):
            literal = _slug(m.group("lit"))
            if literal:
                achados.append((m.start(), m.end(), f"has_text:{literal}"))
    return achados


# B3: conversões com prova determinística. A regra compara o ALVO com a FONTE
# lida do disco (snapshot anterior ao primeiro passo, ver
# `validation.content_checks`); fora destes pares a conversão fica UNPROVABLE.
_TEXTO_DE_CONVERSAO = re.compile(r"conversão de (\S+) em (\S+)")
_CAMINHO_DE_FONTE = re.compile(r"\w[\w\u0300-\u036f.\-/]*")
_CONVERSOES = frozenset({("csv", "json"), ("tsv", "json"), ("json", "csv"), ("json", "tsv"),
                         ("csv", "tsv"), ("tsv", "csv"), ("txt", "json"),
                         ("csv", "xlsx"), ("tsv", "xlsx")})
_SEPARADOR = {"csv": ",", "tsv": "\t"}
# acima disto a comparação sem ordem (emparelhamento) não corre: sem veredicto
_MAX_LINHAS_SEM_ORDEM = 500


def _regra_de_conversao(fonte: str, alvo_texto: str, alvo: str) -> str:
    if alvo_texto != alvo or not _CAMINHO_DE_FONTE.fullmatch(fonte) \
            or ".." in Path(fonte).parts:
        return ""
    de = Path(fonte).suffix.lower().lstrip(".")
    para = Path(alvo).suffix.lower().lstrip(".")
    return f"convert:{de}_{para}" if (de, para) in _CONVERSOES else ""


def conversion_source(texto: str) -> str:
    """A fonte de uma obrigação de conversão (o `text` do requisito), ou ""."""
    m = _TEXTO_DE_CONVERSAO.fullmatch(texto or "")
    return m.group(1) if m else ""


# M36.2c: «ordenação asc-lex de nomes.txt em nomes_ordenados.txt». Mesmo contrato
# de `_TEXTO_DE_CONVERSAO`: a fonte vai no `text` do requisito e é ancorada por
# snapshot antes da execução, nunca lida do estado em que o agente a deixou.
_TEXTO_DE_ORDENACAO = re.compile(r"ordenação (asc|desc)-(lex|num) de (\S+) em (\S+)")


def sort_source(texto: str) -> str:
    """A fonte de uma obrigação de ordenação (o `text` do requisito), ou ""."""
    m = _TEXTO_DE_ORDENACAO.fullmatch(texto or "")
    return m.group(3) if m else ""


# M36.2f: «contagem de linhas de dados.txt em relatorio.txt». Mesmo contrato:
# a fonte vai no `text` e é ancorada por snapshot antes da execução.
_TEXTO_DE_CONTAGEM = re.compile(r"contagem de linhas de (\S+) em (\S+)")


def line_count_source(texto: str) -> str:
    """A fonte de uma obrigação de contagem de linhas (o `text`), ou ""."""
    m = _TEXTO_DE_CONTAGEM.fullmatch(texto or "")
    return m.group(1) if m else ""


# doc_summary: «resumo de notas.md em 3 itens em resumo.md». Mesmo contrato:
# a fonte vai no `text` e é ancorada por snapshot antes da execução.
_TEXTO_DE_RESUMO = re.compile(r"resumo de (\S+) em ([1-9][0-9]?) itens em (\S+)")


def summary_source(texto: str) -> str:
    """A fonte de uma obrigação de resumo (o `text`), ou ""."""
    m = _TEXTO_DE_RESUMO.fullmatch(texto or "")
    return m.group(1) if m else ""


# B3 em documentos («título «Vendas» e tabela de vendas.csv em relatorio.docx»,
# ver `_tabelas_em_docx`). Mesmo contrato: a fonte vai no `text`, ancorada.
_TEXTO_DE_TABELA = re.compile(r"(?:título «([^«»\n]{1,80})» e )?tabela de (\S+) em (\S+)")


def table_source(texto: str) -> str:
    """A fonte de uma obrigação de tabela num documento (o `text`), ou ""."""
    m = _TEXTO_DE_TABELA.fullmatch(texto or "")
    return m.group(2) if m else ""


def _json_de(texto: str):
    """(dados, erro): o mesmo parse estrito de `_formato`."""
    import json

    def _nao_json(c):
        raise ValueError(f"{c} não é JSON")
    texto = texto.lstrip("\ufeff")
    if not texto.strip():
        return None, "vazio, não é JSON"
    try:
        return json.loads(texto, parse_constant=_nao_json), ""
    except ValueError as e:
        return None, f"JSON inválido: {str(e)[:80]}"


def _tabela(texto: str, sep: str):
    """(cabeçalho, linhas) de um CSV/TSV rectangular com cabeçalho único, ou None."""
    import csv
    import io
    try:
        linhas = [r for r in csv.reader(io.StringIO(texto.lstrip("\ufeff")),
                                        delimiter=sep, strict=True) if any(c.strip() for c in r)]
    except csv.Error:
        return None
    if not linhas:
        return None
    cab = [c.strip() for c in linhas[0]]
    if not all(cab) or len(set(cab)) != len(cab) \
            or any(len(r) != len(cab) for r in linhas[1:]):
        return None
    return cab, [[c.strip() for c in r] for r in linhas[1:]]


def _celula_igual(valor, celula: str) -> bool:
    """Um valor JSON representa a célula: a mesma string, o mesmo número, o
    mesmo booleano, ou null por célula vazia. Estruturas nunca."""
    if isinstance(valor, str):
        return valor.strip() == celula
    if valor is None:
        return celula == ""
    if isinstance(valor, bool):
        return celula.lower() == str(valor).lower()
    if isinstance(valor, (int, float)):
        # Decimal e não float: acima de 2^53, «9007199254740993» e
        # 9007199254740992 eram o mesmo float (verifier B3)
        try:
            return Decimal(celula) == Decimal(repr(valor))
        except ArithmeticError:
            return False
    return False


def _tabela_vs_objectos(tabela, dados) -> tuple[bool | None, str]:
    cab, linhas = tabela
    if not isinstance(dados, list) or not all(isinstance(o, dict) for o in dados):
        return None, "JSON não é uma lista de objectos: forma não suportada"
    if len(dados) != len(linhas):
        return False, f"{len(dados)} objecto(s) para {len(linhas)} registo(s)"
    for i, o in enumerate(dados):
        if set(o) != set(cab):
            return False, f"objecto {i}: chaves {sorted(o)[:6]} != colunas {sorted(cab)[:6]}"

    def igual(o, r):
        return all(_celula_igual(o[k], c) for k, c in zip(cab, r))
    if all(igual(o, r) for o, r in zip(dados, linhas)):
        return True, f"{len(linhas)} registo(s) e {len(cab)} coluna(s) iguais à fonte, pela ordem"
    if len(linhas) > _MAX_LINHAS_SEM_ORDEM:
        return None, f"{len(linhas)} registos fora de ordem: comparação sem veredicto"
    # a ordem pode mudar; cada objecto tem de ter um registo próprio
    candidatos = [[j for j, r in enumerate(linhas) if igual(o, r)] for o in dados]
    dono: dict[int, int] = {}

    def aumenta(i, vistos):
        for j in candidatos[i]:
            if j not in vistos:
                vistos.add(j)
                if j not in dono or aumenta(dono[j], vistos):
                    dono[j] = i
                    return True
        return False
    emparelhados = sum(aumenta(i, set()) for i in range(len(dados)))
    if emparelhados < len(dados):
        return False, f"só {emparelhados} de {len(dados)} objecto(s) correspondem a um registo da fonte"
    return True, f"{len(linhas)} registo(s) iguais à fonte, noutra ordem"


_ZERO_A_ESQUERDA = re.compile(r"\s*[+-]?0\d")


def _celula_de_folha(celula: str, valor: str) -> bool | None:
    """A célula da fonte e o valor lido da folha: iguais como texto, ou como
    número (a folha guarda «150.50» como 150.5). Só um dos lados numérico não
    decide: «1,5» -> 1.5 pode ser a conversão certa, e refutá-la era inventar.
    Zeros à esquerda («007» -> 7) também não: é a perda típica de um código
    postal ou SKU lido como número, e provar igualdade aí era aceitá-la."""
    if celula == valor:
        return True
    if _ZERO_A_ESQUERDA.match(celula) or _ZERO_A_ESQUERDA.match(valor):
        return None
    try:
        a = Decimal(celula)
    except ArithmeticError:
        a = None
    try:
        b = Decimal(valor)
    except ArithmeticError:
        b = None
    a = a if a is not None and a.is_finite() else None
    b = b if b is not None and b.is_finite() else None
    if a is not None and b is not None:
        return a == b
    return None if (a is None) != (b is None) else False


def _tabela_vs_folha(fonte, folha) -> tuple[bool | None, str]:
    """Conversão para folha de cálculo: o mesmo cabeçalho e os mesmos registos,
    pela ordem. Uma célula diferente refuta, uma por decidir deixa por decidir."""
    (cab, linhas), (fcab, flinhas) = fonte, folha
    if fcab != cab:
        return False, f"cabeçalho {fcab[:6]} != {cab[:6]}"
    if len(flinhas) != len(linhas):
        return False, f"{len(flinhas)} registo(s) na folha, {len(linhas)} na fonte"
    indecisa = None
    for i, (r, f) in enumerate(zip(linhas, flinhas)):
        for col, c, v in zip(cab, r, f):
            igual = _celula_de_folha(c, v)
            if igual is False:
                return False, f"registo {i + 1}, coluna {col}: {v!r} != {c!r}"
            if igual is None and indecisa is None:
                indecisa = f"registo {i + 1}, coluna {col}: {v!r} vs {c!r} sem régua"
    if indecisa:
        return None, indecisa
    return True, f"{len(linhas)} registo(s) e {len(cab)} coluna(s) iguais à fonte, pela ordem"


def _conversao(par: str, fonte: str, alvo: str) -> tuple[bool | None, str]:
    """Compara o alvo com a fonte. Alvo malformado ou com dados diferentes
    refuta; fonte ilegível ou forma que a régua não sabe ler fica por decidir."""
    de, _, para = par.partition("_")
    if (de, para) not in _CONVERSOES:
        raise ValueError(f"conversão sem regra: {par!r}")
    if de in _SEPARADOR and para == "json":
        tabela = _tabela(fonte, _SEPARADOR[de])
        if tabela is None:
            return None, f"fonte não é {de.upper()} rectangular com cabeçalho"
        dados, erro = _json_de(alvo)
        return (False, erro) if erro else _tabela_vs_objectos(tabela, dados)
    if de == "json" and para in _SEPARADOR:
        dados, erro = _json_de(fonte)
        if erro or not isinstance(dados, list) or not all(
                isinstance(o, dict) and not any(isinstance(v, (dict, list)) for v in o.values())
                for o in dados):
            return None, "fonte não é uma lista JSON de objectos planos"
        tabela = _tabela(alvo, _SEPARADOR[para])
        if tabela is None:
            return False, f"{para.upper()} malformado ou sem cabeçalho"
        return _tabela_vs_objectos(tabela, dados)
    if para == "xlsx":
        # o alvo chega como o TSV canónico da única folha com dados
        # (`validation._content_source`); fórmulas, datas e afins já ficaram
        # sem leitura lá, logo aqui só há texto e números
        a, b = _tabela(fonte, _SEPARADOR[de]), _tabela(alvo, "\t")
        if a is None:
            return None, f"fonte não é {de.upper()} rectangular com cabeçalho"
        if b is None:
            return False, "XLSX sem tabela rectangular com cabeçalho único"
        return _tabela_vs_folha(a, b)
    if de in _SEPARADOR and para in _SEPARADOR:
        a, b = _tabela(fonte, _SEPARADOR[de]), _tabela(alvo, _SEPARADOR[para])
        if a is None:
            return None, f"fonte não é {de.upper()} rectangular com cabeçalho"
        if b is None:
            return False, f"{para.upper()} malformado ou sem cabeçalho"
        if a != b:
            return False, f"{len(b[1])} registo(s) no alvo, {len(a[1])} na fonte, conteúdo diferente"
        return True, f"{len(a[1])} registo(s) e {len(a[0])} coluna(s) iguais à fonte"
    # txt -> json: array com as linhas não vazias da fonte, pela ordem
    linhas = [l.strip() for l in fonte.splitlines() if l.strip()]
    dados, erro = _json_de(alvo)
    if erro:
        return False, erro
    if not isinstance(dados, list) or not all(isinstance(x, str) for x in dados):
        return None, "JSON não é uma lista de strings: forma não suportada"
    obtidas = [x.strip() for x in dados if x.strip()]
    if obtidas != linhas:
        return False, f"{len(obtidas)} linha(s) no alvo != {len(linhas)} linha(s) da fonte ou texto diferente"
    return True, f"{len(linhas)} linha(s) iguais à fonte, pela ordem"


def _ordenado(modo: str, fonte: str, alvo: str) -> tuple[bool | None, str]:
    """Prova que `alvo` é `fonte` reordenada pelo critério `modo`, sem adição,
    remoção nem dedução de linhas (1:1). `fonte` é o snapshot ancorado pelo
    chamador; a comparação nunca usa o texto produzido pelo modelo como termo.

    Refuta (False): swap, linha a mais, linha em falta, ordem errada, critério
    numérico com o alvo por ordem de outro critério. Fica por decidir (None):
    fonte vazia (ordenação vácua), ou critério numérico com alguma linha não
    numérica ou ambígua, onde não há termo de comparação determinístico."""
    from collections import Counter
    direc, _, kind = modo.partition("-")
    if direc not in ("asc", "desc") or kind not in ("lex", "num"):
        raise ValueError(f"modo de ordenação sem regra: {modo!r}")
    origem = fonte.splitlines()
    if not origem:
        return None, "fonte vazia: ordenação sem veredicto"
    obtido = alvo.splitlines()
    if Counter(obtido) != Counter(origem):
        return (False, f"{len(obtido)} linha(s) no alvo != multiconjunto de "
                f"{len(origem)} linha(s) da fonte (adição, remoção ou alteração)")
    reverso = direc == "desc"
    if kind == "lex":
        esperado = sorted(origem, reverse=reverso)
        if obtido != esperado:
            return False, f"{len(obtido)} linha(s) presentes mas fora de ordem {modo}"
        return True, f"{len(obtido)} linha(s), mesmas da fonte, em ordem {modo}"
    valores = [_numero(l.strip()) for l in obtido]
    if any(v is None for v in valores):
        return None, "linha não numérica ou ambígua: ordenação numérica sem veredicto"
    ordenado = all(a <= b for a, b in zip(valores, valores[1:])) if not reverso \
        else all(a >= b for a, b in zip(valores, valores[1:]))
    if not ordenado:
        return False, f"{len(obtido)} linha(s) presentes mas fora de ordem {modo}"
    return True, f"{len(obtido)} linha(s), mesmas da fonte, em ordem {modo}"


# M36.2f: o alvo de uma contagem tem de ser UM inteiro e nada mais, com rótulo
# opcional de uma lista fechada («Número de linhas: 4», «4 linhas»). Dois
# números, prosa à volta, «cerca de», extenso: sem veredicto, nunca um número
# escolhido por heurística.
_VALOR_DE_CONTAGEM = re.compile(
    r"\s*(?:(?:(?:o\s+)?(?:n[úu]mero|total|contagem)\s+de\s+linhas|linhas|"
    r"(?:the\s+)?(?:number\s+of\s+lines|line\s+count)|lines)"
    r"(?:\s+(?:de|em|of|in)\s+(?P<ref>[\w.\-/]+?))?\s*[:=]\s*)?"
    r"(?P<n>[0-9]{1,15})(?:\s+(?:linhas?|lines?))?\s*\.?\s*", re.I)
_MAX_ALVO_CONTAGEM = 256   # um inteiro com rótulo cabe; acima disto o fullmatch só arrisca backtracking


def _contagem_de_linhas(nome_fonte: str, fonte: str, alvo: str) -> tuple[bool | None, str]:
    """Prova que `alvo` afirma exactamente o número de linhas de `fonte` (o
    snapshot ancorado pelo chamador). Convenção única: `len(fonte.splitlines())`,
    a mesma de `_ordenado`/`_conversao`, e só quando coincide com a contagem de
    `\\n` (estilo `wc -l` com última linha sem terminador) e com a de linhas não
    vazias (a régua de `min_lines`). Se divergem — linhas em branco, `\\r`
    isolado, separadores Unicode — «número de linhas» é ambíguo: sem veredicto."""
    linhas = fonte.splitlines()
    esperado = len(linhas)
    por_nl = fonte.count("\n") + (0 if not fonte or fonte.endswith("\n") else 1)
    if esperado != por_nl or esperado != sum(1 for l in linhas if l.strip()):
        return None, "fonte com linhas vazias ou separadores ambíguos: contagem sem veredicto"
    if len(alvo) > _MAX_ALVO_CONTAGEM:
        return None, "alvo demasiado longo para ser um único inteiro: contagem sem veredicto"
    m = _VALOR_DE_CONTAGEM.fullmatch(alvo)
    if not m or (m.group("ref") and m.group("ref") != nome_fonte):
        return None, "alvo não é um único inteiro inequívoco: contagem sem veredicto"
    obtido = int(m.group("n"))
    if obtido != esperado:
        return False, f"alvo afirma {obtido} linha(s), a fonte {nome_fonte} tem {esperado}"
    return True, f"alvo afirma {obtido} linha(s), igual à fonte {nome_fonte}"


# doc_summary: `exact_items:N`. Item = linha de lista markdown/texto: marcador
# (`-`, `*`, `+`, `•`, `‣`, `◦`, `1.`, `1)`) seguido de espaço e de texto com
# letra ou dígito. Linhas dentro de blocos ``` não contam. Títulos, linhas em
# branco e prosa são permitidos (o pedido conta itens, não proíbe um título).
# Sem veredicto quando a contagem não é única: itens com indentações diferentes
# (sub-itens contam ou não?), itens repetidos, bloco de código por fechar.
_ALVOS_DE_ITENS = frozenset({".md", ".markdown", ".txt"})
_ITEM_DE_LISTA = re.compile(r"([ \t]*)(?:[-*+•‣◦]|[0-9]{1,3}[.)])[ \t]+(?P<item>\S.*)")
_CERCA = re.compile(r"[ \t]{0,3}(?:```|~~~)")


def _itens_de_lista(texto: str) -> tuple[list[str] | None, str]:
    """(itens, "") ou (None, porquê não há contagem única)."""
    itens, recuos, cerca = [], set(), False
    for linha in texto.splitlines():
        if _CERCA.match(linha):
            cerca = not cerca
            continue
        m = None if cerca else _ITEM_DE_LISTA.fullmatch(linha)
        if m and _slug(m.group("item")):
            itens.append(m.group("item").strip())
            recuos.add(m.group(1))
    if cerca:
        return None, "bloco de código por fechar"
    if len(recuos) > 1:
        return None, "itens com indentações diferentes (sub-itens)"
    if len({_slug(i) for i in itens}) != len(itens):
        return None, "itens repetidos"
    return itens, ""


def _itens_exactos(arg: str, texto: str) -> tuple[bool | None, str]:
    n = _cardinal(arg)
    itens, porque = _itens_de_lista(texto)
    if itens is None:
        return None, f"{porque}: contagem de itens sem veredicto"
    if len(itens) != n:
        return False, f"{len(itens)} item(ns) de lista, exigidos exactamente {n}"
    return True, f"{n} item(ns) de lista, exigidos exactamente {n}"


# doc_summary: `summary_of:<fonte>`. NÃO prova que o resumo é bom nem que cobre
# a fonte; prova as condições necessárias que se medem sem modelo, contra o
# snapshot da fonte:
#   1. cada linha com conteúdo (fora de títulos) tem mais de metade dos seus
#      radicais de conteúdo (palavras de 4+ letras sem acentos, fora da lista
#      de palavras vazias, cortadas a 5 letras) presentes na fonte;
#   2. cada número do alvo aparece como número na fonte;
#   3. cada palavra com maiúscula a meio de uma frase existe na fonte; a 1.ª
#      de cada frase também, por prefixo de 4 letras («Decisão» ~ «decidiu»),
#      fora de palavras vazias e de 1-2 letras («Pedro» com Ana na fonte);
#   4. uma negação no alvo exige alguma negação na fonte;
#   5. uma palavra que inverte o facto (cancelada, rejeitado, adiado...) que a
#      fonte não tem é sem veredicto;
#   6. o alvo tem menos palavras do que a fonte: uma cópia não é um resumo;
#   7. um item de lista sem radicais comparáveis («- sim») é sem veredicto;
#   8. uma palavra que não está na fonte e é prefixo de negação + radical
#      dela («inaceitável» contra «aceitável») é sem veredicto.
# A regra é lexical: «orçamento de 12 mil euros rejeitado» passaria sem a 5, e
# outras inversões sem palavra da lista passam. Limitação declarada.
# «Pelo menos metade» é estrito: mais de metade dos radicais (calibrado em 21
# resumos reais do bench opevo: mínimo 2/3).
# Nunca refuta (False): falhar uma destas condições não prova que o resumo está
# errado (paráfrase, tradução, formato do número), só que a régua não o
# confirma. Responde True ou None; a refutação do pedido vem de `exact_items`.
_VAZIAS = frozenset("""
    para como mais pelo pela pelos pelas sobre entre durante este esta estes estas esse essa
    isso isto aquele aquela aquilo também tambem onde quando porque pois ainda depois antes
    sendo será sera está estao estão seja foram foi tinha temos todos todas cada muito muita
    qual quais desde até ate após apos assim então entao mesmo mesma outro outra outros
    outras seus suas dele dela deles delas aqui pode podem deve devem
    with that this from have will been into which their about also there these those
    what when where while than then them they were would could should after before
    other some such only over very more most each
""".split())
_NEGACOES = frozenset("não nao nunca jamais nenhum nenhuma nem sem not never none nor no cannot "
                      "without".split())
_INVERSORES = ("cancel", "rejei", "recus", "adiad", "adia", "suspen", "anula", "revog",
               "aband", "desist", "falhou", "falhad", "perdid", "inval", "impossiv", "nega",
               "rejec", "refus", "postpon", "delay", "revok", "failed", "abandon", "deni",
               "chumb")
# antónimo por prefixo: «inaceitável» no alvo, «aceitável» na fonte
_PREFIXOS_DE_NEGACAO = ("in", "im", "ir", "des", "dis", "un", "non")
_MIN_RAIZES_NA_FONTE = 3


def _sem_acentos(texto: str) -> str:
    plano = unicodedata.normalize("NFKD", texto)
    return "".join(c for c in plano if not unicodedata.combining(c)).lower()


def _raizes(texto: str) -> set[str]:
    return {p[:5] for p in re.findall(r"[a-z]{4,}", _sem_acentos(texto)) if p not in _VAZIAS}


def _resumo_de(fonte: str, texto: str) -> tuple[bool | None, str]:
    raizes_fonte = _raizes(fonte)
    if len(raizes_fonte) < _MIN_RAIZES_NA_FONTE:
        return None, "fonte sem conteúdo suficiente para comparar: sem veredicto"
    palavras_fonte = set(re.findall(r"\w+", _sem_acentos(fonte)))
    numeros_fonte = set(re.findall(r"[0-9]+", fonte))
    nega_fonte = bool(palavras_fonte & _NEGACOES)
    if len(re.findall(r"\w+", texto)) >= len(re.findall(r"\w+", fonte)):
        return None, "alvo não é mais curto do que a fonte (cópia?): sem veredicto"
    prefixos_fonte = {p[:4] for p in palavras_fonte if len(p) >= 4}
    # lookup O(1): os radicais têm 4 ou 5 letras (ver `comuns` em baixo)
    raizes4_fonte = {f[:4] for f in raizes_fonte}
    linhas = 0
    for linha in texto.splitlines():
        titulo = bool(re.match(r"[ \t]{0,3}#{1,6}\s", linha))
        item = _ITEM_DE_LISTA.fullmatch(linha)
        corpo = re.sub(r"[*_`~]+", "", item.group("item") if item else linha).strip()
        if not corpo:
            continue
        estranhos = [n for n in re.findall(r"[0-9]+", corpo) if n not in numeros_fonte]
        if estranhos:
            return None, f"número {estranhos[0]} não está na fonte: sem veredicto"
        palavras = set(re.findall(r"\w+", _sem_acentos(corpo)))
        if not nega_fonte and palavras & _NEGACOES:
            return None, "negação que a fonte não tem: sem veredicto"
        inversao = next((p for p in palavras if p.startswith(_INVERSORES)
                         and not any(f.startswith(p[:5]) for f in palavras_fonte)), "")
        if inversao:
            return None, f"«{inversao}» inverte um facto e não está na fonte: sem veredicto"
        antonimo = next((p for p in palavras if p not in palavras_fonte
                         and any(p.startswith(x) and p[len(x):][:5] in raizes_fonte
                                 and len(p) - len(x) >= 4 for x in _PREFIXOS_DE_NEGACAO)), "")
        if antonimo:
            return None, f"«{antonimo}» nega uma palavra da fonte: sem veredicto"
        if titulo:
            continue
        for frase in re.split(r"[.!?:;]\s+|\(|\)", corpo):
            palavras_frase = re.findall(r"\w+", frase)
            for i, palavra in enumerate(palavras_frase):
                plana = _sem_acentos(palavra)
                if not palavra[:1].isupper() or plana in palavras_fonte \
                        or plana[:5] in raizes_fonte:
                    continue
                if i == 0 and (len(plana) <= 2 or plana in _VAZIAS
                               or (len(plana) >= 4 and plana[:4] in prefixos_fonte)):
                    continue
                return None, f"nome «{palavra[:40]}» não está na fonte: sem veredicto"
        raizes = _raizes(corpo)
        if not raizes:
            if item:
                return None, f"item «{corpo[:40]}» sem radicais comparáveis: sem veredicto"
            continue
        # um radical de 4 letras (palavra de 4) casa com o de 5 que o prolonga:
        # «fica» na fonte, «ficará» no resumo
        comuns = {r for r in raizes if r in raizes_fonte or r[:4] in raizes_fonte
                  or (len(r) == 4 and r in raizes4_fonte)}
        if 2 * len(comuns) <= len(raizes):
            return None, (f"linha «{corpo[:40]}» com {len(comuns)}/{len(raizes)} radicais "
                          f"da fonte: sem veredicto")
        linhas += 1
    if not linhas:
        return None, "alvo sem linhas com conteúdo: sem veredicto"
    return True, f"{linhas} linha(s) ancoradas na fonte (radicais, números, nomes)"


# Regras que ligam o alvo à FONTE (recalculado ou ancorado no snapshot dela).
# Só estas provam um entregável derivado (§42/B1); as de estrutura (linhas,
# secções, formato, contagem de itens) dizem como o ficheiro é, não de onde
# vem. `copia:` (bytes iguais à fonte, `validation.copy_checks`) também.
# `has_text` não: um fragmento ditado pelo pedido («com o texto Meeting») não
# diz nada sobre o resto do ficheiro, e um alvo só com esse fragmento provava
# a tradução inteira. Só quando o literal É o ficheiro inteiro
# (`dictated_whole`, marcado no check por `validation.content_checks`).
_REGRAS_DE_DERIVACAO = ("convert:", "sorted:", "line_count:", "docx_table:", "summary_of:",
                        "copia:")


def proves_derivation(regra: str) -> bool:
    """Alguma parte da regra liga o alvo à fonte."""
    return any(p.startswith(_REGRAS_DE_DERIVACAO) for p in regra.split("+"))


# Um verbo que TRANSFORMA a fonte no alvo: aí o conteúdo vem da fonte, e um
# literal ditado («com o texto Meeting») é só parte dele. A lista falha para o
# lado seguro: um verbo a mais deixa o derivado por provar (INCOMPLETE).
_VERBO_DE_TRANSFORMACAO = re.compile(
    r"\b(?:tradu[zçc]\w*|translat\w*|resum\w*|sumari[zs]\w*|summari[sz]\w*|"
    r"convert\w*|reescrev\w*|rewrit\w*|reformul\w*|parafrase\w*|paraphras\w*|"
    r"adapt\w*|extra[iíc]\w*|simplific\w*|simplif\w*|condens\w*|"
    r"(?:em|para(?:\s+o)?)\s+(?:ingl[êe]s|portugu[êe]s|espanhol|franc[êe]s|alem[ãa]o|italiano)|"
    r"(?:in|into|to)\s+(?:english|portuguese|spanish|french|german|italian))\b", re.I)


def dictated_whole(regra: str, texto: str, pedido: str) -> bool:
    """O alvo é, inteiro, o literal que o pedido ditou (`has_text:` igual ao
    texto todo, por slug), e o pedido não transforma a fonte. Aí o conteúdo
    vem do pedido, não da fonte, e não há nada por derivar: «lê notas.txt e
    cria saudacao.txt com o texto ola mundo». Com «traduz notas.md ... com o
    texto Meeting», um en.md só com «Meeting» não é a tradução."""
    plano = _slug(texto)
    return bool(plano) and not _VERBO_DE_TRANSFORMACAO.search(pedido or "") \
        and any(p == f"has_text:{plano}" for p in regra.split("+"))


# Só os verbos que PEDEM uma fonte (resumir, sintetizar, traduzir), nunca os
# substantivos nem «em inglês»: «escreve um poema em inglês» e «escreve
# RELATORIO.md com o resumo» são criação. Serve para RETER a conclusão quando
# nenhuma fonte foi observada, nunca como prova de nada.
_VERBO_QUE_PEDE_FONTE = re.compile(
    r"\b(?:resum(?:e|es|em|ir|a|as|am|ido|ida|idos|idas)|sumariz\w*|summari[sz]e\w*|"
    r"sintetiz\w*|traduz\w*|translate\w*)\b", re.I)


def _sem_nomes(pedido: str) -> str:
    nomes = named_files(pedido)
    return re.sub("|".join(map(re.escape, nomes)), " ", pedido) if nomes else pedido


def asks_for_source(pedido: str) -> bool:
    """O pedido manda resumir, sintetizar ou traduzir algo. Procura-se sem os
    nomes de ficheiro: em «cria resumo.md», `resumo` é o alvo, não o verbo."""
    return bool(_VERBO_QUE_PEDE_FONTE.search(_sem_nomes(pedido or "")))


# Com uma fonte OBSERVADA (a task leu), o alvo é derivado dela quando é prosa
# ou documento, ou quando o pedido fala de transformação em sentido largo
# (verbo, «resumo», «tradução», «para inglês»). Um config.json ou um .js
# escritos depois de ler o package.json para contexto não são derivados.
_EXTENSOES_DE_PROSA = frozenset({"md", "markdown", "txt", "rst", "docx", "doc", "odt", "pdf",
                                 "rtf"})
_SUBSTANTIVO_DE_TRANSFORMACAO = re.compile(
    r"\b(?:resumo|sum[áa]rio|s[íi]ntese|tradu[çc][ãa]o|summary|translation|digest)\b", re.I)


def asks_transformation(pedido: str) -> bool:
    """Sentido largo: verbo de transformação, «resumo», «tradução», «para
    inglês». Só para reter a conclusão, nunca como prova."""
    sem = _sem_nomes(pedido or "")
    return bool(_VERBO_DE_TRANSFORMACAO.search(sem) or _SUBSTANTIVO_DE_TRANSFORMACAO.search(sem))


def names_transformation(pedido: str) -> bool:
    """Só o substantivo («o resumo deste texto», «a tradução»): sem «em
    inglês», que também descreve uma criação («um poema em inglês»)."""
    return bool(_SUBSTANTIVO_DE_TRANSFORMACAO.search(_sem_nomes(pedido or "")))


def derives_from_reading(pedido: str, alvo: str) -> bool:
    return alvo.rsplit(".", 1)[-1].lower() in _EXTENSOES_DE_PROSA or asks_transformation(pedido)


def _documento_docx(texto: str) -> dict | None:
    """O JSON canónico de `validation._docx_texto`, ou None se não o é."""
    import json
    try:
        doc = json.loads(texto)
    except ValueError:
        return None
    if not isinstance(doc, dict) or not isinstance(doc.get("paragraphs"), list) \
            or not isinstance(doc.get("tables"), list):
        return None
    return doc


def _tabela_no_docx(ext: str, fonte: str, texto: str) -> tuple[bool | None, str]:
    """Alguma tabela do documento é a fonte: o mesmo cabeçalho e os mesmos
    registos, pela ordem (a régua da folha de cálculo). Uma igual prova, uma
    por decidir deixa por decidir, todas diferentes refutam."""
    if ext not in _SEPARADOR:
        raise ValueError(f"tabela sem régua: {ext!r}")
    doc = _documento_docx(texto)
    if doc is None:
        return None, "documento sem leitura canónica: sem veredicto"
    a = _tabela(fonte, _SEPARADOR[ext])
    if a is None:
        return None, f"fonte não é {ext.upper()} rectangular com cabeçalho"
    if not doc["tables"]:
        return False, "documento sem tabelas"
    resultados = []
    for t in doc["tables"]:
        linhas = [[c.strip() for c in r] for r in t if any(c.strip() for c in r)]
        if not linhas or any(len(r) != len(linhas[0]) for r in linhas):
            resultados.append((False, "tabela vazia ou com linhas de larguras diferentes"))
        else:
            resultados.append(_tabela_vs_folha(a, (linhas[0], linhas[1:])))
    for veredicto in (True, None):
        for ok, detalhe in resultados:
            if ok is veredicto:
                return ok, f"{len(resultados)} tabela(s); {detalhe}"
    return False, f"{len(resultados)} tabela(s); {resultados[0][1]}"


_ESTILO_DE_TITULO = re.compile(r"title|heading [1-9]", re.I)


def _titulo_no_docx(arg: str, texto: str) -> tuple[bool | None, str]:
    """Um parágrafo num estilo de título (Title, heading N) cujo texto É o
    título pedido. O texto certo noutro estilo, ou um título que só o contém
    («Relatório de Vendas»), não decide: a régua não sabe se é «o título»."""
    alvo = [p for p in arg.split("_") if p]
    if not alvo:
        raise ValueError(f"regra de conteúdo desconhecida: docx_title:{arg!r}")
    doc = _documento_docx(texto)
    if doc is None:
        return None, "documento sem leitura canónica: sem veredicto"
    for estilo, t in doc["paragraphs"]:
        if _ESTILO_DE_TITULO.fullmatch(estilo.strip()) \
                and [p for p in _slug(t).split("_") if p] == alvo:
            return True, f"título «{t.strip()[:40]}» em {estilo}"
    for estilo, t in doc["paragraphs"]:
        if _contem([p for p in _slug(t).split("_") if p], alvo):
            return None, f"«{t.strip()[:40]}» ({estilo or 'sem estilo'}) contém o título: sem veredicto"
    return False, f"nenhum parágrafo com «{' '.join(alvo)}»"


def refutes_only(regra: str) -> bool:
    """`forbidden_text` só refuta: ok diz o que o ficheiro NÃO tem, nunca o que
    tem. Não prova artefacto derivado nem compensa falha de execução."""
    return regra.startswith("forbidden_text:")


def content_rule(req: dict) -> str:
    """A regra determinística que decide este requisito de conteúdo, ou "".

    "" significa UNPROVABLE e é o valor por omissão: uma cláusula só produz
    regra quando cai nos moldes decidíveis. As regras de ESTRUTURA de documento
    (secções) exigem markdown — contar cabeçalhos ATX num `.csv` não decide
    nada e responder que decide era inventar a prova.

    **A regra tem de cobrir a cláusula INTEIRA.** Uma cláusula com duas
    obrigações produzia antes a primeira que casasse ("pelo menos 3 linhas e a
    secção Riscos" virava `min_lines:3`) e o requisito ficava COVERED com meia
    prova: contar as linhas dava VERIFIED, e a secção que faltava não aparecia
    em lacuna nenhuma. Qual das obrigações sobrevivia era decidido pela ordem
    em que as regras estavam escritas neste ficheiro, o que é o mesmo que ser
    decidido por acaso.

    Por isso a cobertura é medida, não presumida: cada SÍTIO de obrigação tem
    de intersectar o intervalo de alguma regra. Sobra um sítio por cobrir — uma
    cardinalidade que não se sabe medir, um formato dado por exemplo, um
    `pelo menos 0`, uma segunda secção pedida por coordenação — e a resposta é
    "", UNPROVABLE, com a obrigação inteira preservada como texto. Provar parte
    e chamar-lhe tudo é a única coisa que este módulo não pode fazer."""
    if req.get("kind") != "content":
        return ""
    alvo = str(req.get("target", ""))
    texto = str(req.get("text", ""))
    if not alvo or texto.endswith(_POR_DECIDIR):
        return ""
    tabela = _TEXTO_DE_TABELA.fullmatch(texto)
    if tabela:
        titulo, src, alv = tabela.groups()
        de = Path(src).suffix.lower().lstrip(".")
        if alv != alvo or not alvo.lower().endswith(".docx") or de not in _SEPARADOR \
                or not _CAMINHO_DE_FONTE.fullmatch(src) or ".." in Path(src).parts:
            return ""
        regras = [f"docx_table:{de}"]
        if titulo is not None:
            # a mesma recusa do `forbidden_text`: o slug perdia a pontuação
            if re.search(r"[^\w\s'’-]", titulo) or not _slug(titulo):
                return ""
            regras.append(f"docx_title:{_slug(titulo)}")
        regra = "+".join(sorted(regras))
        return regra if len(regra) <= _MAX_REGRA else ""
    if alvo.lower().endswith(".docx"):
        # o .docx lê-se como JSON canónico (`validation._content_source`): as
        # réguas de texto contariam a serialização, não o documento
        return ""
    conversao = _TEXTO_DE_CONVERSAO.fullmatch(texto)
    if conversao:
        return _regra_de_conversao(conversao.group(1), conversao.group(2), alvo)
    ordenacao = _TEXTO_DE_ORDENACAO.fullmatch(texto)
    if ordenacao:
        direc, kind, src, alv = ordenacao.groups()
        if alv != alvo or not _CAMINHO_DE_FONTE.fullmatch(src) or ".." in Path(src).parts:
            return ""
        return f"sorted:{direc}-{kind}"
    contagem = _TEXTO_DE_CONTAGEM.fullmatch(texto)
    if contagem:
        src, alv = contagem.groups()
        if alv != alvo or not _CAMINHO_DE_FONTE.fullmatch(src) or ".." in Path(src).parts:
            return ""
        regra = f"line_count:{src}"
        return regra if len(regra) <= _MAX_REGRA else ""
    resumo = _TEXTO_DE_RESUMO.fullmatch(texto)
    if resumo:
        src, n, alv = resumo.groups()
        if alv != alvo or Path(alvo).suffix.lower() not in _ALVOS_DE_ITENS \
                or not _CAMINHO_DE_FONTE.fullmatch(src) or ".." in Path(src).parts:
            return ""
        regra = f"exact_items:{int(n)}+summary_of:{src}"
        return regra if len(regra) <= _MAX_REGRA else ""
    proibicao = _TEXTO_DE_PROIBICAO.fullmatch(texto)
    if proibicao:
        # «C#», «C++», «1.0»: o slug perderia a pontuação e refutaria «C» ou «1 0»
        if re.search(r"[^\w\s'’-]", proibicao.group(1)):
            return ""
        regra = f"forbidden_text:{_slug(proibicao.group(1))}"
        return regra if regra != "forbidden_text:" and len(regra) <= _MAX_REGRA else ""
    regras = _regras_atomicas(texto, _parser_de_seccoes(alvo) is not None,
                              Path(alvo).suffix.lower() in _ALVOS_DE_ITENS)
    if not regras:
        return ""
    contagens = {m.span() for m in _contagem_exacta(texto)}
    for padrao in _SITIOS_DE_OBRIGACAO:
        for sitio in padrao.finditer(texto):
            if padrao is _CONTAGEM_EXACTA and sitio.span() not in contagens:
                continue
            if not any(inicio < sitio.end() and sitio.start() < fim
                       for inicio, fim, _ in regras):
                return ""
    # ordem canónica: as mesmas obrigações escritas por ordem inversa têm de
    # produzir o MESMO critério, senão a evidência de uma corrida não casa com
    # o critério de outra e o requisito fica eternamente por provar
    regra = "+".join(sorted({regra for _, _, regra in regras}))
    # o critério tem tecto de comprimento (`verification._MAX_TEXT`); uma regra
    # que não cabe nele não chegava a ser critério, e o requisito ficava
    # COVERED sem prova possível
    return regra if len(regra) <= _MAX_REGRA else ""


def _cardinal(arg: str) -> int:
    """A cardinalidade de uma regra de contagem. Levanta se não informar nada.

    `min_lines:0` é satisfeito por um ficheiro vazio, por um ficheiro de
    espaços e por qualquer outro: uma prova vacuamente verdadeira, que é a
    forma mais barata de comprar um VERIFIED. Não existe como regra — e como
    `_regras_atomicas` nunca a produz, chegar aqui é sinal de um id forjado."""
    n = int(arg)
    if n <= 0:
        raise ValueError(f"cardinalidade sem conteúdo informativo: {arg!r}")
    return n


def _contem(palavras: list[str], alvo: list[str]) -> bool:
    """`alvo` aparece em `palavras` como sequência contígua."""
    return any(palavras[i:i + len(alvo)] == alvo
               for i in range(len(palavras) - len(alvo) + 1))


def content_rule_result(regra: str, texto: str, alvo: str = "",
                        fonte: str | None = None) -> tuple[bool | None, str]:
    """Aplica uma regra ao conteúdo LIDO. Determinística, sem modelo, sem rede.

    Devolve `(veredicto, detalhe)` com veredicto TRI-ESTADO: True satisfaz,
    False refuta, **None não decide**. O detalhe é o que foi contado ou
    encontrado — é ele que torna a prova auditável por quem lê o ledger sem
    reabrir o ficheiro. Uma regra desconhecida levanta: nunca se responde False
    a uma pergunta que não se percebeu, que seria refutação inventada.

    None não é um estado novo em lado nenhum: `validation.content_checks` não
    emite check e acrescenta uma limitação, exactamente o caminho já usado para
    a fonte ilegível. O requisito fica UNPROVEN, que é a verdade.

    Numa regra composta (`a+b`) o veredicto é o do conjunto: uma parte refutada
    refuta tudo, uma parte por decidir deixa tudo por decidir, e só com todas
    satisfeitas a obrigação está satisfeita."""
    partes = [p for p in regra.split("+") if p]
    if not partes:
        raise ValueError(f"regra de conteúdo desconhecida: {regra!r}")
    if len(partes) > 1:
        vereditos, detalhes = [], []
        for parte in partes:
            ok, detalhe = content_rule_result(parte, texto, alvo, fonte)
            vereditos.append(ok)
            detalhes.append(f"{parte}: {detalhe}")
        junto = "; ".join(detalhes)
        if any(v is False for v in vereditos):
            return False, junto
        if any(v is None for v in vereditos):
            return None, junto
        return True, junto

    nome, _, arg = regra.partition(":")
    if nome == "convert":
        # B3: `fonte` é o texto da fonte lido e ancorado pelo chamador; sem
        # ele não há termo de comparação e não há veredicto
        if fonte is None:
            return None, "fonte da conversão não lida: sem veredicto"
        return _conversao(arg, fonte, texto)
    if nome == "sorted":
        # M36.2c: mesma âncora da conversão. Sem a fonte lida e igual ao
        # snapshot não há termo de comparação independente.
        if fonte is None:
            return None, "fonte da ordenação não lida: sem veredicto"
        return _ordenado(arg, fonte, texto)
    if nome == "line_count":
        # M36.2f: o esperado sai só da fonte ancorada, nunca do alvo nem do modelo
        if fonte is None:
            return None, "fonte da contagem não lida: sem veredicto"
        return _contagem_de_linhas(arg, fonte, texto)
    if nome == "exact_items":
        return _itens_exactos(arg, texto)
    if nome == "summary_of":
        if fonte is None:
            return None, "fonte do resumo não lida: sem veredicto"
        return _resumo_de(fonte, texto)
    if nome == "docx_table":
        if fonte is None:
            return None, "fonte da tabela não lida: sem veredicto"
        return _tabela_no_docx(arg, fonte, texto)
    if nome == "docx_title":
        return _titulo_no_docx(arg, texto)
    if nome == "exact_lines":
        # a régua de `min_lines` (linhas não vazias) e a das linhas físicas têm de
        # concordar: com linhas em branco «N linhas» é ambíguo, e só se refuta
        # quando NENHUMA das contagens dá N
        n = _cardinal(arg)
        # só «\n» (e «\r\n») separa: \v, \f, U+2028… partiam linhas para
        # `splitlines` e não para quem lê o ficheiro (verifier r2)
        if re.search(r"[\v\f\x1c-\x1e\x85\u2028\u2029]|\r(?!\n)", texto):
            return None, "separadores de linha ambíguos: contagem sem veredicto"
        linhas = texto.split("\n")[:-1] if texto.endswith("\n") else texto.split("\n") if texto else []
        vivas = sum(1 for linha in linhas if linha.strip())
        fisicas = len(linhas)
        if vivas == fisicas == n:
            return True, f"{n} linha(s), exigidas exactamente {n}"
        if not vivas <= n <= fisicas:
            return False, f"{vivas} linha(s) não vazia(s) em {fisicas}, exigidas exactamente {n}"
        return None, f"{vivas} linha(s) não vazia(s) em {fisicas}, exigidas {n}: contagem indecisa, sem veredicto"
    if nome == "min_lines":
        n = _cardinal(arg)
        # a régua conta linhas NÃO VAZIAS, e uma régua que prova não serve para
        # refutar sem mais: um ficheiro com o texto todo lá dentro e linhas em
        # branco pelo meio tem menos linhas não vazias do que linhas, e chamar
        # a isso "tem menos linhas do que as exigidas" seria refutar por uma
        # escolha de contagem que o pedido nunca fez. Refuta-se só quando NEM A
        # CONTAGEM MAIS GENEROSA chega — aí não há convenção que salve.
        vivas = sum(1 for linha in texto.splitlines() if linha.strip())
        if vivas >= n:
            return True, f"{vivas} linha(s) não vazia(s), exigidas {n}"
        fisicas = len(texto.split("\n"))
        if vivas == 0:
            # nem uma linha com alguma coisa escrita. Não há convenção de
            # contagem que faça um ficheiro de espaços ter N linhas de texto.
            return False, f"nenhuma linha com conteúdo, exigidas {n}"
        if fisicas < n:
            return False, f"{fisicas} linha(s) no total, exigidas {n}"
        return None, (f"{vivas} linha(s) não vazia(s) em {fisicas} linha(s), "
                      f"exigidas {n}: contagem indecisa, sem veredicto")
    if nome == "format":
        return _formato(arg, texto)
    if nome in ("min_sections", "has_section", "per_section"):
        # sem alvo (chamada directa, testes antigos) a régua é a de markdown
        parser = _parser_de_seccoes(alvo) if alvo else _SECCOES_POR_EXTENSAO[".md"]
        if parser is None:
            raise ValueError(f"regra de secção sem parser para {alvo!r}: {regra!r}")
        titulos = parser(texto)
        if titulos is None:
            # o ficheiro não se deixa ler como o formato que a extensão diz: não
            # se sabe que secções tem, que é diferente de saber que não as tem
            return None, f"{Path(alvo).suffix} malformado: secções indecidíveis"
    if nome == "per_line":
        return _distributiva([l for l in texto.splitlines() if l.strip()], arg, "linha")
    if nome == "per_section":
        return _distributiva(titulos, arg, "secção")
    if nome == "min_sections":
        n = _cardinal(arg)
        achados = len(titulos)
        return achados >= n, f"{achados} cabeçalho(s), exigidos {n}"
    if nome == "has_section":
        alvo = [p for p in arg.split("_") if p]
        if not alvo:
            raise ValueError(f"regra de conteúdo desconhecida: {regra!r}")
        # CONTÉM a sequência, não "começa por". "Riscos" está em «Análise de
        # Riscos» e em «Riscos residuais», e responder FAILED a qualquer um
        # deles era converter uma limitação do matcher numa refutação. Como
        # sequência CONTÍGUA de palavras inteiras: «Riscos Operacionais» não é
        # satisfeito por «Riscos», nem «Riscos» por «Riscoso».
        for titulo in titulos:
            if _contem([p for p in _slug(titulo).split("_") if p], alvo):
                return True, f"cabeçalho «{titulo.strip()[:40]}»"
        return False, f"nenhum cabeçalho contém «{' '.join(alvo)}»"
    if nome == "has_text":
        alvo = [p for p in arg.split("_") if p]
        if not alvo:
            raise ValueError(f"regra de conteúdo desconhecida: {regra!r}")
        # mesma régua de `has_section`, sobre o texto inteiro: palavras
        # inteiras, contíguas, sem acentos nem maiúsculas nem pontuação
        if _contem([p for p in _slug(texto).split("_") if p], alvo):
            return True, f"contém «{' '.join(alvo)}»"
        return False, f"não contém «{' '.join(alvo)}»"
    if nome == "forbidden_text":
        alvo = [p for p in arg.split("_") if p]
        if not alvo:
            raise ValueError(f"regra de conteúdo desconhecida: {regra!r}")
        # a régua de `has_text`, ao contrário: presente refuta, ausente satisfaz
        palavras = [p for p in _slug(texto).split("_") if p]
        if _contem(palavras, alvo):
            return False, f"contém «{' '.join(alvo)}»"
        # a ausência só prova se a régua viu o texto todo: depois de NFKD e sem
        # os acentos que `_slug` tira, fora do ASCII só pontuação. Um homóglifo
        # (cirílico, «℮»), um invisível (ZWSP, hífen suave, CGJ, selector de
        # variação) ou um controlo (NUL) parte a palavra e esconde-a da régua
        plano = unicodedata.normalize("NFKD", texto.lstrip("\ufeff"))
        if any(unicodedata.category(c)[0] == "C" and c not in "\t\n\r"
               or (ord(c) > 127 and not unicodedata.combining(c)
                   and unicodedata.category(c)[0] != "P") for c in plano):
            return None, f"texto com caracteres fora da régua: ausência de «{' '.join(alvo)}» indecidível"
        return True, f"não contém «{' '.join(alvo)}»"
    raise ValueError(f"regra de conteúdo desconhecida: {regra!r}")


def _formato(fmt: str, texto: str) -> tuple[bool | None, str]:
    """Validação estrutural de um formato nomeado. A pergunta é «isto É um
    documento FMT?», e um parse que falha responde-lhe: aqui o malformado é
    refutação, ao contrário das secções num ficheiro malformado."""
    texto = texto.lstrip("\ufeff")
    if not texto.strip():
        return False, f"vazio, não é {fmt.upper()}"
    if fmt == "json":
        import json

        def _nao_json(c):
            # NaN/Infinity são extensão do Python, não JSON
            raise ValueError(f"{c} não é JSON")
        try:
            dados = json.loads(texto, parse_constant=_nao_json)
        except ValueError as e:
            return False, f"JSON inválido: {str(e)[:80]}"
        return True, f"JSON válido ({type(dados).__name__})"
    if fmt == "csv":
        larguras = _larguras_csv(texto, ",")
        if larguras and len(larguras) == 1 and larguras != {1}:
            return True, f"CSV com {larguras.pop()} coluna(s) em todas as linhas"
        # antes de refutar, outro dialecto que o explique: um CSV com `;` e
        # vírgulas dentro dos campos tem larguras irregulares em `,` e não está
        # errado. A régua de vírgula não sabe decidir, e diz isso.
        for sep in (";", "\t"):
            outra = _larguras_csv(texto, sep)
            if outra and len(outra) == 1 and outra != {1}:
                return None, f"CSV em dialecto {sep!r}, não em vírgulas: indecidível"
        if larguras is None:
            return False, "CSV inválido: aspas mal formadas"
        if larguras == {1}:
            return None, "uma só coluna: indistinguível de texto simples"
        return False, f"CSV com número de colunas irregular: {sorted(larguras)}"
    raise ValueError(f"formato sem validador: {fmt!r}")


def _larguras_csv(texto: str, sep: str) -> set[int] | None:
    import csv
    import io
    try:
        linhas = [r for r in csv.reader(io.StringIO(texto), delimiter=sep, strict=True) if r]
    except csv.Error:
        return None
    return {len(r) for r in linhas}


def _distributiva(unidades: list[str], arg: str, nome: str) -> tuple[bool | None, str]:
    """Uma unidade (linha, secção) POR item enumerado: cada item tem a sua, e
    nenhuma unidade serve dois itens. É um emparelhamento, não uma contagem:
    três itens na mesma linha não são uma linha por item."""
    itens = [i for i in arg.split(",") if i]
    if not itens:
        raise ValueError(f"regra distributiva sem itens: {arg!r}")
    palavras = [[p for p in _slug(u).split("_") if p] for u in unidades]
    candidatas = {i: [k for k, ps in enumerate(palavras)
                      if _contem(ps, [p for p in i.split("_") if p])] for i in itens}
    sem = [i for i in itens if not candidatas[i]]
    if sem:
        return False, f"nenhuma {nome} para: {', '.join(sem)}"
    dono: dict[int, str] = {}

    def aumenta(item, vistos):
        for k in candidatas[item]:
            if k not in vistos:
                vistos.add(k)
                if k not in dono or aumenta(dono[k], vistos):
                    dono[k] = item
                    return True
        return False

    emparelhados = sum(aumenta(i, set()) for i in itens)
    if emparelhados < len(itens):
        return False, (f"{len(itens)} item(ns) partilham {nome}s: só {emparelhados} "
                       f"têm {nome} própria")
    return True, f"uma {nome} própria para cada um de {len(itens)} item(ns)"


def content_obligations(texto: str) -> list[dict]:
    """As obrigações de conteúdo DECIDÍVEIS de um pedido: alvo + regra.

    É a lista que o produtor de evidência (agent/validation.py) percorre, e tem
    de coincidir exactamente com as regras que entraram nos critérios. Por isso
    aplica o MESMO `redact_secrets` que `establish_goal` aplica ao texto do
    requisito: se as duas pontas normalizassem o texto de maneira diferente, o
    critério pedia `check:conteudo:X#r1` e a validação produzia
    `check:conteudo:X#r2` — o critério ficava eternamente por provar, e a causa
    era invisível."""
    from .knowledge import redact_secrets
    out = []
    for req in declared_requirements(texto):
        if req["kind"] != "content":
            continue
        req = dict(req, text=redact_secrets(req["text"]))
        regra = content_rule(req)
        if regra:
            out.append({"target": req["target"], "rule": regra, "text": req["text"]})
    return out


# M36.2 DATA — a obrigação de VALOR e a sua prova. Mesmo contrato de
# `content_obligations`/`content_rule_result`: a obrigação vem do PEDIDO, a
# evidência vem do disco, e o veredicto é tri-estado. O que o agente afirma ou
# executou (a resposta, uma query, um `run`) nunca entra no cálculo.
_PEDE_VALOR_DE_DADOS = re.compile(
    r"\b(?:soma|somas|somar|somat[óo]rio|total|sum|m[ée]dia|mediana|average|mean|median|"
    r"m[áa]xim[oa]|maior|max|maximum|highest|largest|m[íi]nim[oa]|menor|min|minimum|"
    r"lowest|smallest|contagem|count|quant[oa]s|how\s+many|percentagem|percentage|"
    r"c[áa]lcul\w*|calculat\w*)\b", re.I)
_OPERACOES_DE_DADOS = {
    "soma": r"somat[óo]rio|somar|soma|total|sum",
    "media": r"m[ée]dia|average|mean",
    "max": r"m[áa]ximo|maximum|maior|max|highest|largest",
    "min": r"m[íi]nimo|minimum|menor|min|lowest|smallest",
}
# Forma estreita de propósito: operação, coluna (uma palavra) e fonte csv/tsv
# seguidas, e a oração termina na fonte. Tudo o resto fica sem especificação,
# que dá limitação, nunca um valor esperado calculado sobre a tabela errada.
_OPERACAO_DE_DADOS = re.compile(
    r"\b(?P<op>" + "|".join(f"(?P<{k}>{v})" for k, v in _OPERACOES_DE_DADOS.items()) + r")\s+"
    r"(?:(?:d[aeo]s?|a|o|as|os|the|of)\s+)*"
    r"(?:(?:coluna|campo|column|field)\s+)?"
    r"(?P<col>[^\W\d_][\w\-]*)"
    r"(?:\s+(?:coluna|column|field))?"
    r"\s+(?:em|de|d[aeo]s?|n[aeo]s?|in|of|from)\s+"
    r"(?:(?:o|a|the|ficheiro|file|tabela|table)\s+)*"
    r"(?P<src>[\w\-][\w./\-]*\.(?:csv|tsv))\b(?!\.\w)", re.I)
_FIM_DE_ORACAO = re.compile(r"\s*(?:$|[.;:,!?]|(?:e|and)\b)", re.I)
# Filtros, agrupamentos e restrições em qualquer ponto do pedido: o valor pedido
# deixa de ser a operação sobre a coluna inteira.
_FILTRO_DE_DADOS = re.compile(
    r"\b(?:onde|where|cuj[oa]s?|whose|quando|when|acima|abaixo|superior(?:es)?|"
    r"inferior(?:es)?|entre|between|cada|each|per|por\s+(?:m[êe]s|ano|dia|cliente|"
    r"categoria|grupo|tipo)|agrup\w*|group\w*|filtr\w*|exclu\w*|excepto|exceto|except|"
    r"apenas|s[óo]|somente|only|categoria|category|distint\w*|unique|[úu]nic\w*|top)\b|[<>=]",
    re.I)
# "apenas/só/only" sobre a FORMA da resposta ("responde apenas com", "escreve só
# o total") não filtra dados; retira-se antes de procurar filtros. Qualquer
# outro "apenas" continua a anular a especificação.
_FORMA_DA_RESPOSTA = re.compile(
    r"\b(?:responde|responder|escreve|escrever|diz|dizer|devolve|devolver|mostra|"
    r"mostrar|imprime|imprimir|indica|reply|answer|respond|write|print|return|output|"
    r"show|give)\s+(?:(?:com|with|me)\s+)?(?:apenas|s[óo]|somente|only)\b|"
    r"\b(?:apenas|s[óo]|somente|only)\s+(?:(?:com|with)\s+)?(?:o|a|the)\s+(?:total|valor|"
    r"resultado|n[úu]mero|resposta|result|value|number|answer)\b|"
    r"\b(?:um|uma|a\s+single)\s+(?:[úu]nic[oa]\s+|s[óo]\s+)?(?:n[úu]mero|valor|resultado|"
    r"number|value)\b", re.I)
# "apenas/só/somente/only" colado a "a coluna X" restringe à coluna INTEIRA:
# é a própria especificação, não um filtro de linhas. Retira-se antes do
# filtro e da extracção; noutra posição continua a anular.
_ESCOPO_DE_COLUNA = re.compile(
    r"\b(?:apenas|s[óo]|somente|only)\s+(?=(?:(?:a|o|the)\s+)?(?:coluna|campo|column|field)\s)",
    re.I)
# Segunda forma estreita, só para a soma: "o total de <fonte>, somando a coluna
# <col>". O substantivo e o gerúndio têm de ser a MESMA operação.
_TOTAL_POR_GERUNDIO = re.compile(
    r"\b(?:total|soma|somat[óo]rio|sum)\s+(?:d[aeo]s?|of)\s+"
    r"(?:(?:o|a|the|ficheiro|file|tabela|table)\s+)*"
    r"(?P<src>[\w\-][\w./\-]*\.(?:csv|tsv))\b(?!\.\w)\s*,?\s+"
    r"(?:somando|summing)\s+(?:(?:a|o|the)\s+)?(?:(?:coluna|campo|column|field)\s+)?"
    r"(?P<col>[^\W\d_][\w\-]*)", re.I)
# Terceira forma: operação e coluna limpas ("a soma da coluna valor") mas a fonte
# foi nomeada noutro ponto do pedido ("Lê dados.csv e escreve ... a soma da coluna
# valor"). Só resolve quando há UMA única fonte csv/tsv candidata (não entregável,
# não destino, não posição) — candidato único, o mesmo critério de segurança que
# `data_value` já aplica à coluna. Fonte errada -> coluna ausente -> None, nunca um
# valor calculado sobre a tabela errada.
_OPERACAO_COL_SOLTA = re.compile(
    r"\b(?P<op>" + "|".join(f"(?P<{k}>{v})" for k, v in _OPERACOES_DE_DADOS.items()) + r")\s+"
    r"(?:(?:d[aeo]s?|a|o|as|os|the|of)\s+)*"
    r"(?:(?:coluna|campo|column|field)\s+)"
    r"(?P<col>[^\W\d_][\w\-]*)", re.I)
# (linear como `_FICHEIRO_NOMEADO`: o 1.º início válido é o 1.º `\b[\w\-]`)
_FONTE_TABULAR = _NomesDeFicheiro(re.compile(r"\b(?P<src>[\w\-][\w./\-]*\.(?:csv|tsv))\b(?!\.\w)", re.I),
                                  r"\w./\-", r"\b[\w\-]")
_COLUNA_POSICIONAL = frozenset({
    "primeira", "segunda", "terceira", "quarta", "quinta", "sexta", "ultima", "última",
    "first", "second", "third", "fourth", "fifth", "last", "next", "próxima", "proxima"})

# P6: contagem das entradas DIRECTAS de um directório do workspace. Mesma forma
# de obrigação DATA: `source` = directório relativo ("." = o próprio workspace),
# `op` = "contagem", `column` = o padrão: "*.txt" (glob explícito, literal) ou
# ".txt" (prosa). Forma estreita: verbo ou pergunta de contagem, padrão de UMA
# extensão e o local nomeado. Recursão, globs complexos, filtros e restrições
# ficam sem obrigação. Um local inválido (absoluto, `..`) mantém a obrigação: a
# leitura recusa-o e fica limitação, nunca refutação.
_EXTENSOES_NUAS = r"txt|md|csv|tsv|json|log|py|pdf|html|xml|yaml|yml|ini|cfg|sh|js|ts"
_DIRETORIO = r"(?:diret[óo]rio|direct[óo]rio|pasta|directory|folder)"
_CONTAGEM_DE_DIRETORIO = re.compile(
    r"\b(?:(?:conta|contar|conte|count)(?:\s+(?:quant[oa]s|os|as|o\s+n[úu]mero\s+de|"
    r"the\s+number\s+of|the|how\s+many))?|quant[oa]s|how\s+many)\s+"
    r"(?:(?P<pre>ficheiros|arquivos|files)\s+)?"
    r"(?:(?P<glob>\*\.\w+)|(?P<ext>\.\w+)|(?P<nua>" + _EXTENSOES_NUAS + r"))"
    r"(?:\s+(?:ficheiros|arquivos|files))?"
    r"(?:\s+(?:existem|exist|h[áa]|est[ãa]o|there\s+are|are\s+there|are))?\s+"
    r"(?:(?P<aqui>(?:neste|nesta|deste|desta|in\s+this|of\s+this|from\s+this)\s+" + _DIRETORIO
    + r"|(?:n[oa]|d[oa]|in\s+the|of\s+the|from\s+the)\s+" + _DIRETORIO
    + r"\s+(?:atual|actual|corrente|current)|in\s+the\s+current\s+" + _DIRETORIO + r"|aqui|here)"
    r"|(?:em|in|n[oa]|d[oa]|inside|within)\s+(?:(?:o|a|the)\s+)?(?:(?P<nome>" + _DIRETORIO
    + r")\s+)?`?(?P<dir>(?:/|\.\.?/|[\w\-])[\w.\-/]*)`?)(?=[\s.,;:!?]|$)", re.I)
_RECURSIVO = re.compile(
    r"\brecursiv\w*|\bsub-?(?:pastas?|diret[óo]rios?|direct[óo]rios?|director(?:y|ies)|"
    r"folders?|dirs?)\b|\*\*|\b(?:todas?\s+as\s+(?:pastas|subpastas)|[áa]rvore|tree|"
    r"nested|aninhad\w*)\b", re.I)


def _glob_complexo(texto: str) -> bool:
    """Algum token com metacaracteres de glob que não seja `*.ext`?"""
    for tok in re.findall(r"[^\s`'\"«»“”()]+", texto):
        t = tok.rstrip(".,;:!?")
        if re.search(r"[*\[\]{}?]", t) and not re.fullmatch(r"\*\.\w+", t):
            return True
    return False


# Menção de contagem com extensão, sem exigir o local: a forma que, coordenada
# («quantos .txt e quantos .md existem neste diretório»), fica sem obrigação
# ao lado da irmã que a tem.
_MENCAO_DE_CONTAGEM = re.compile(
    r"\b(?:conta|contar|conte|count|quant[oa]s|how\s+many)\s+(?:(?:os|as|the)\s+)?"
    r"(?:(?P<pre>ficheiros|arquivos|files)\s+)?"
    r"(?:\*\.\w+|\.\w+|(?P<nua>" + _EXTENSOES_NUAS + r")\b)", re.I)


def _mencao_por_extrair(mencoes, aceites: list) -> bool:
    """Tudo ou nada (como o `step:[..]` do P4): alguma menção que não começa
    dentro de uma ocorrência aceite? Uma obrigação irmã que caiu em silêncio
    fazia a resposta à parte esquecida refutar (FAILED) ou a resposta só à
    parte extraída sair COMPLETED verificado."""
    return any(not any(a <= m.start() < b for a, b in aceites) for m in mencoes)


def directory_count_obligations(texto: str) -> list[dict]:
    """P6: as obrigações de contagem de entradas directas do pedido. Extracção
    parcial (uma menção de contagem sem obrigação) dá [], nunca parte delas."""
    texto = texto or ""
    sem_forma = _FORMA_DA_RESPOSTA.sub(" ", texto)
    if (_FILTRO_DE_DADOS.search(sem_forma) or _restricao_comum(sem_forma)
            or _NEGACAO.search(sem_forma) or _RECURSIVO.search(texto)
            or _glob_complexo(texto)):
        return []
    out, vistos, aceites = [], set(), []
    for m in _CONTAGEM_DE_DIRETORIO.finditer(texto):
        if m.group("nua") and not m.group("pre"):
            continue
        if not _FIM_DE_ORACAO.match(texto, m.end()):
            continue
        if m.group("aqui"):
            src = "."
        else:
            bruto = m.group("dir").rstrip(".")     # ponto final da oração
            if not (bruto.endswith("/") or m.group("nome")):
                continue    # «em docs» sem «/» nem «pasta» pode não ser um local
            src = bruto.rstrip("/") or "/"
        padrao = m.group("glob") or m.group("ext") or "." + m.group("nua").lower()
        aceites.append(m.span())
        chave = (src, padrao)
        if chave not in vistos:
            vistos.add(chave)
            out.append({"source": src, "op": "contagem", "column": padrao, "text": m.group(0)})
    mencoes = (m for m in _MENCAO_DE_CONTAGEM.finditer(texto)
               if m.group("pre") or not m.group("nua"))
    return [] if out and _mencao_por_extrair(mencoes, aceites) else out


# Opevo ops_log: erros de UM ficheiro .log nomeado. Mesma forma de obrigação
# DATA: `source` = o .log, `op` = "erros" (total de linhas de nível ERROR) ou
# "erro_mais_frequente" (a mensagem modal dessas linhas), `column` = "ERROR".
# Tudo ou nada, e mais estreito do que o P6: tirando as perguntas extraídas e o
# log, o pedido só pode ter palavras de moldura («analisa», «diz-me», «qual
# é»). Qualquer outra coisa («incluindo avisos», «deduplica», «por serviço»,
# «desde ontem», um segundo log) pode mudar o valor pedido e anula o pedido.
_OPERACOES_DE_LOG = ("erros", "erro_mais_frequente")
_FONTE_DE_LOG = re.compile(r"(?<![\w./\-])(?P<src>[\w\-][\w./\-]*\.log)\b(?!\.\w)", re.I)
_NO_LOG = (r"(?:\s+(?:em|no|na|in|on)\s+(?:(?:o|a|the)\s+)?(?:(?:ficheiro|arquivo|file|log)\s+)?"
           r"`?[\w\-][\w./\-]*\.log`?)?")
_QUANTOS_ERROS = re.compile(
    r"\b(?:quant[oa]s\s+erros|how\s+many\s+errors)(?:\s+(?:h[áa]|existem|houve|ocorreram|"
    r"aparecem|are\s+there|there\s+are|are|exist))?" + _NO_LOG, re.I)
_ERRO_MAIS_FREQUENTE = re.compile(
    r"\b(?:erro\s+mais\s+(?:frequente|comum)|most\s+(?:frequent|common)\s+error)" + _NO_LOG, re.I)
_MOLDURA_DO_PEDIDO = frozenset("""
    analisa analise analisar analyze analyse lê le ler read verifica verificar check vê ve
    examina inspect diz diz-me diga diga-me indica indica-me mostra mostra-me tell show me e
    and qual what which é is o a the em no na in of do da ficheiro arquivo file log por favor
    please há existem there are""".split())
# Qualquer nível de erro, em qualquer caixa e em qualquer ponto da linha: se as
# linhas que o casam não forem exactamente as de nível ERROR, o total é ambíguo.
_NIVEL_DE_ERRO = re.compile(r"\b(?:error|err|fatal|critical|crit|severe|panic|emerg|alert)\b",
                            re.I)
# O nível da linha é o PRIMEIRO token de nível; «INFO recovered from ERROR» é INFO.
_NIVEL_DA_LINHA = re.compile(r"\b(TRACE|DEBUG|INFO|NOTICE|WARN|WARNING|ERROR|ERR|FATAL|"
                             r"CRITICAL|CRIT|SEVERE|PANIC|EMERG|ALERT)\b")


def log_obligations(texto: str) -> list[dict]:
    """As obrigações de erros de um log nomeado. Extracção parcial dá []."""
    texto = texto or ""
    fontes = {m.group("src") for m in _FONTE_DE_LOG.finditer(texto)}
    if len(fontes) != 1:
        return []
    src = fontes.pop()
    out, aceites = [], []
    for rx, op in ((_QUANTOS_ERROS, "erros"), (_ERRO_MAIS_FREQUENTE, "erro_mais_frequente")):
        spans = [m.span() for m in rx.finditer(texto) if _FIM_DE_ORACAO.match(texto, m.end())]
        if spans:
            aceites.extend(spans)
            out.append({"source": src, "op": op, "column": "ERROR", "text": texto[slice(*spans[0])]})
    resto = texto
    for a, b in sorted(aceites, reverse=True):
        resto = resto[:a] + " " + resto[b:]
    resto = _FONTE_DE_LOG.sub(" ", resto)
    if (re.search(r"[^\w\s:?.,!;\-]", resto)
            or any(p.lower() not in _MOLDURA_DO_PEDIDO for p in re.findall(r"\w+(?:-\w+)*", resto))):
        return []
    return out


def data_value_requested(texto: str, *, forced: str = "") -> bool:
    """O pedido exige um VALOR de dados? Autoridade: o pedido (e o domínio
    forçado, que é a mesma chave que o runtime usa para o encaminhar), nunca o
    critério persistido no checkpoint. P6: uma contagem de directório decidível
    exige-o em qualquer rota; os erros de um log nomeado também."""
    from .routing import route
    return ((route(texto, forced=forced).intent == "DATA"
             and bool(_PEDE_VALOR_DE_DADOS.search(texto)))
            or bool(directory_count_obligations(texto)) or bool(log_obligations(texto))
            or bool(file_qa_obligations(texto)) or bool(disk_obligations(texto))
            or bool(ports_obligations(texto)) or bool(kernel_obligations(texto))
            or bool(sqli_obligations(texto)) or bool(filter_obligations(texto)))


def data_obligations(texto: str) -> list[dict]:
    """As obrigações DATA decidíveis do pedido: as tabulares, (P6) as de
    contagem de directório, as de erros de um log nomeado e (pontos 2/3) as
    perguntas verificáveis sobre ficheiros nomeados (`file_qa`), sobre o
    espaço em disco de um caminho nomeado (`disk_qa`), sobre os portos em
    escuta da máquina (`ports_qa`), sobre a versão do kernel (`kernel_qa`) e
    sobre a linha de SQL injection de um ficheiro .py nomeado (`sqli_qa`)."""
    return [*_tabular_obligations(texto), *directory_count_obligations(texto),
            *log_obligations(texto), *file_qa_obligations(texto), *disk_obligations(texto),
            *ports_obligations(texto), *kernel_obligations(texto), *sqli_obligations(texto),
            *filter_obligations(texto)]


def file_qa_obligations(texto: str) -> list[dict]:
    from .file_qa import file_qa_obligations as _fq
    return _fq(texto)


def disk_obligations(texto: str) -> list[dict]:
    from .disk_qa import disk_obligations as _dq
    return _dq(texto)


def ports_obligations(texto: str) -> list[dict]:
    from .ports_qa import ports_obligations as _pq
    return _pq(texto)


def kernel_obligations(texto: str) -> list[dict]:
    from .kernel_qa import kernel_obligations as _kq
    return _kq(texto)


def sqli_obligations(texto: str) -> list[dict]:
    from .sqli_qa import sqli_obligations as _sq
    return _sq(texto)


def filter_obligations(texto: str) -> list[dict]:
    from .filter_qa import filter_obligations as _fi
    return _fi(texto)


# Menção «operação(ões) + coluna», sem exigir a fonte: «a soma da coluna valor
# e a média da coluna preco em dados.csv» extraía só a média.
_OPERACOES_EM_MENCAO = "|".join(f"(?:{v})" for v in _OPERACOES_DE_DADOS.values())
_MENCAO_TABULAR = re.compile(
    r"\b(?:" + _OPERACOES_EM_MENCAO + r")(?:\s*(?:,|e|and)\s+(?:(?:a|o|the)\s+)?"
    r"(?:" + _OPERACOES_EM_MENCAO + r"))*\s+(?:(?:d[aeo]s?|a|o|as|os|the|of)\s+)*"
    r"(?:coluna|campo|column|field)\s+[^\W\d_][\w\-]*", re.I)


def _tabular_obligations(texto: str) -> list[dict]:
    """As obrigações de valor DECIDÍVEIS do pedido: fonte + operação + coluna.

    [] quando o pedido não as declara na forma estreita, quando tem filtros, ou
    quando a fonte é um ficheiro que o próprio pedido manda criar (o que o
    agente escreve não é observação independente)."""
    texto = _ESCOPO_DE_COLUNA.sub("", texto)
    sem_forma = _FORMA_DA_RESPOSTA.sub(" ", texto)
    if (_FILTRO_DE_DADOS.search(sem_forma) or _restricao_comum(sem_forma)
            or _NEGACAO.search(sem_forma)):
        return []
    entregaveis = set(declared_deliverables(texto))
    out, vistos, aceites = [], set(), []
    for m in [*_OPERACAO_DE_DADOS.finditer(texto), *_TOTAL_POR_GERUNDIO.finditer(texto)]:
        if not _FIM_DE_ORACAO.match(texto, m.end()):
            continue
        src = m.group("src")
        if ".." in src.split("/") or src in entregaveis:
            continue
        op = ("soma" if m.re is _TOTAL_POR_GERUNDIO
              else next(k for k in _OPERACOES_DE_DADOS if m.group(k)))
        aceites.append(m.span())
        chave = (src, op, m.group("col"))
        if chave not in vistos:
            vistos.add(chave)
            out.append({"source": src, "op": op, "column": m.group("col"),
                        "text": m.group(0)})
    if out:
        return [] if _mencao_por_extrair(_MENCAO_TABULAR.finditer(texto), aceites) else out
    # forma solta: fonte desacoplada, resolvida só com candidato único
    fontes = {m.group("src") for m in _FONTE_TABULAR.finditer(texto)
              if ".." not in m.group("src").split("/") and m.group("src") not in entregaveis}
    if len(fontes) != 1:
        return out
    src = next(iter(fontes))
    for m in _OPERACAO_COL_SOLTA.finditer(texto):
        resto = texto[m.end():]
        if _FONTE_TABULAR.match(resto.lstrip()[:80]) or re.match(
                r"\s+(?:em|de|d[aeo]s?|n[aeo]s?|in|of|from)\s", resto):
            continue    # fonte contígua a seguir: já a teria casado a forma estreita
        if not _FIM_DE_ORACAO.match(texto, m.end()):
            continue
        col = m.group("col")
        if col.lower() in _COLUNA_POSICIONAL:
            continue
        op = next(k for k in _OPERACOES_DE_DADOS if m.group(k))
        aceites.append(m.span())
        chave = (src, op, col)
        if chave not in vistos:
            vistos.add(chave)
            out.append({"source": src, "op": op, "column": col, "text": m.group(0)})
    if out and _mencao_por_extrair(_MENCAO_TABULAR.finditer(texto), aceites):
        return []
    return out


# Closeout: o FICHEIRO para onde o pedido manda escrever o valor. «Soma preco
# de itens.csv e escreve o total em total.txt» com total.txt=999 e resposta 50
# dava COMPLETED: só a resposta era comparada. Forma estreita: verbo de escrita,
# objecto que nomeia o valor (ou nenhum, ou o clítico «-o»), preposição e
# ficheiro textual. «escreve um relatório em rel.md» não é destino do valor.
_DESTINO_DO_VALOR = re.compile(
    r"\b(?:escrev\w*|grav\w*|guard\w*|coloc\w*|p[õo]e|p[ôo]r|regist\w*|"
    r"writ\w*|sav\w*|put|stor\w*)(?:-(?:o|a|os|as|lo|la))?"
    r"(?:\s+(?:(?:o|a|os|as|esse|essa|este|esta|the|that|this|it)\s+)?"
    r"(?:total|soma|somat[óo]rio|m[ée]dia|resultado|valor|m[áa]ximo|m[íi]nimo|"
    r"sum|average|mean|result|value|maximum|minimum)\b)?"
    r"\s+(?:em|no|na|num|numa|para|to|into|in)\s+"
    r"(?:(?:o|a|the)\s+)?(?:(?:ficheiro|arquivo|file)\s+)?`?"
    r"(?P<dst>[\w\-][\w./\-]*\.(?:txt|csv|tsv|json|md))\b(?!\.\w)", re.I)


def data_destinations(texto: str) -> list[str]:
    """Ficheiros onde o pedido manda escrever o valor de dados pedido."""
    obrigacoes = data_obligations(texto)
    fontes = {o["source"] for o in obrigacoes}
    # os destinos que a obrigação lê ela própria (`kernel_qa`: entre aspas, com espaços)
    out = list(dict.fromkeys(d for o in obrigacoes for d in o.get("destinos") or ()))
    # uma transformação (filtro) escreve o conjunto filtrado no seu destino: é o
    # destino do valor pedido, provado por `check:dados:<fonte>#filtro:<coluna>`
    out += [o["destino"] for o in obrigacoes
            if o.get("op") == "filtro" and o.get("destino") and o["destino"] not in out]
    for m in _DESTINO_DO_VALOR.finditer(texto or ""):
        dst = m.group("dst")
        if ".." not in dst.split("/") and dst not in fontes and dst not in out:
            out.append(dst)
    return out


# Números. Separadores: com `.` e `,` juntos, o último é o decimal e o outro
# agrupa milhares de 3 em 3; com um só separador, uma ocorrência seguida de
# exactamente 3 dígitos é ambígua (1.234 = mil duzentos ou um vírgula dois),
# qualquer outra é decimal; várias ocorrências são milhares. Dígitos colados a
# letras (vendas2024, q3) não são números. `%` não é comparável com nenhuma
# operação suportada. Ambíguo -> None, nunca uma equivalência escolhida.
_NUMERO_NO_TEXTO = re.compile(r"(?<![\w.,])[-−]?\d(?:[\d.,]*\d)?(?:\s?%)?(?!\w)")


def _numero(token: str):
    """Decimal, ou None quando a escrita é ambígua."""
    from decimal import Decimal, InvalidOperation
    s = token.replace("−", "-")
    neg = s.startswith("-")
    s = s.lstrip("-")
    tem_p, tem_v = "." in s, "," in s
    if tem_p and tem_v:
        dec = "." if s.rfind(".") > s.rfind(",") else ","
        inteira, _, frac = s.rpartition(dec)
        grupos = inteira.split("," if dec == "." else ".")
        if dec in inteira or not (1 <= len(grupos[0]) <= 3
                                  and all(len(g) == 3 for g in grupos[1:])):
            return None
        s = "".join(grupos) + "." + frac
    elif tem_p or tem_v:
        partes = s.split("." if tem_p else ",")
        if len(partes) == 2:
            if len(partes[1]) == 3:
                return None
            s = partes[0] + "." + partes[1]
        elif 1 <= len(partes[0]) <= 3 and all(len(g) == 3 for g in partes[1:]):
            s = "".join(partes)
        else:
            return None
    try:
        return Decimal(("-" if neg else "") + s)
    except InvalidOperation:
        return None


def _sem_acentos(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", s)
                   if not unicodedata.combining(c)).strip().lower()


def data_value(op: str, coluna: str, fonte: str):
    """`(valor, detalhe)` da operação sobre a coluna, lida da fonte csv/tsv com o
    mesmo parse de `modality.observations_from_data`. valor None: indecidível
    (coluna ausente ou ambígua, célula vazia, não numérica ou ambígua)."""
    import csv
    import io
    from decimal import Decimal
    if op == "contagem":
        return _directory_count(coluna, fonte)
    if op in _OPERACOES_DE_LOG:
        return _log_value(op, coluna, fonte)
    if op not in _OPERACOES_DE_DADOS:
        raise ValueError(f"operação de dados desconhecida: {op!r}")
    try:
        dialecto = csv.Sniffer().sniff(fonte[:4096]) if fonte.strip() else csv.excel
        linhas = list(csv.reader(io.StringIO(fonte, newline=""), dialecto))
    except csv.Error as e:
        return None, f"leitura tabular falhou: {e}"
    if len(linhas) < 2:
        return None, "sem registos"
    cab = [_sem_acentos(h) for h in linhas[0]]
    alvo = _sem_acentos(coluna)
    idx = [i for i, h in enumerate(cab) if h == alvo]
    if not idx:
        # plural simples ("preços" -> preco); só com correspondência única
        idx = [i for i, h in enumerate(cab) if h.rstrip("s") == alvo.rstrip("s")]
    if len(idx) != 1:
        return None, f"coluna {coluna!r} {'ambígua' if idx else 'ausente'} em {linhas[0]}"
    valores = []
    for n, linha in enumerate(linhas[1:], 2):
        cel = linha[idx[0]].strip() if idx[0] < len(linha) else ""
        m = _NUMERO_NO_TEXTO.fullmatch(cel)
        v = _numero(cel) if m and not cel.endswith("%") else None
        if v is None:
            return None, f"linha {n}: valor {cel!r} vazio, não numérico ou ambíguo"
        valores.append(v)
    if op == "soma":
        valor = sum(valores, Decimal(0))
    elif op == "media":
        valor = sum(valores, Decimal(0)) / len(valores)
    else:
        valor = max(valores) if op == "max" else min(valores)
    return valor, f"{op}({coluna}) = {valor.normalize():f} em {len(valores)} registo(s)"


def _directory_count(padrao: str, entradas) -> tuple:
    """P6: `(valor, detalhe)` da contagem sobre `entradas`, a listagem lstat
    `[(nome, tipo)]` (tipo f ficheiro regular, d directório, l symlink, o outro).
    Só contam ficheiros regulares; um symlink é uma entrada própria e não conta.
    `*.ext`: glob literal, sensível à caixa, sem ocultos. `.ext` (prosa): o
    mesmo, mas se ocultos ou outra caixa mudam o número não há valor (None)."""
    ext = padrao[1:] if padrao.startswith("*") else padrao
    regulares = [n for n, t in entradas if t == "f"]
    literal = [n for n in regulares if not n.startswith(".") and n.endswith(ext)]
    if not padrao.startswith("*"):
        alargada = [n for n in regulares if n.lower().endswith(ext.lower())]
        if len(alargada) != len(literal):
            return None, (f"contagem({padrao}) ambígua: {len(literal)} literal, "
                          f"{len(alargada)} com ocultos ou outra caixa")
    return Decimal(len(literal)), (f"contagem({padrao}) = {len(literal)} ficheiro(s) "
                                   f"regular(es) em {len(entradas)} entrada(s) directa(s)")


def _mensagens_de_erro(nivel: str, fonte: str):
    """`(Counter das mensagens das linhas de nível `nivel`, motivo)`. A mensagem
    é o resto da linha depois do nível. Sem Counter quando o conjunto de linhas
    de erro é ambíguo (outro nível de erro, outra caixa, ERROR fora do campo de
    nível) ou há mensagem vazia."""
    from collections import Counter
    literal, msgs = [], []
    linhas = (fonte or "").splitlines()
    for i, linha in enumerate(linhas):
        m = _NIVEL_DA_LINHA.search(linha)
        if m and m.group(1) == nivel:
            literal.append(i)
            msgs.append(linha[m.end():].strip(" \t:-[]"))
    alargada = [i for i, linha in enumerate(linhas) if _NIVEL_DE_ERRO.search(linha)]
    if literal != alargada:
        return None, (f"erros({nivel}) ambíguos: {len(literal)} linha(s) {nivel}, "
                      f"{len(alargada)} com erro noutro nível, caixa ou posição")
    if any(not m for m in msgs):
        return None, f"erros({nivel}): linha sem mensagem"
    return Counter(msgs), ""


def _log_value(op: str, nivel: str, fonte: str) -> tuple:
    """`(valor, detalhe)`: o total de linhas `nivel` (Decimal) ou a mensagem
    modal (str). Empate no máximo, fonte ambígua ou mensagens que só diferem
    em números (ids, códigos: o «tipo» de erro não é decidível): None."""
    from collections import Counter
    contagem, motivo = _mensagens_de_erro(nivel, fonte)
    if contagem is None:
        return None, motivo
    total = sum(contagem.values())
    if op == "erros":
        return Decimal(total), f"erros({nivel}) = {total} linha(s)"
    if len(Counter(re.sub(r"\d+", "#", m) for m in contagem)) != len(contagem):
        return None, f"erro mais frequente({nivel}) indecidível: mensagens com identificadores"
    topo = contagem.most_common(2)
    if not topo or (len(topo) > 1 and topo[0][1] == topo[1][1]):
        return None, f"erro mais frequente({nivel}) indecidível: {topo}"
    return topo[0][0], f"erro mais frequente({nivel}) = {topo[0][0]!r} ({topo[0][1]}/{total})"


# Na resposta: datas, horas e nomes de ficheiro (linhas citadas, hosts) não são
# valores. O total só se lê afirmado como tal: «N erros» (sem «de/do/com …»,
# que é a contagem de uma categoria, nem «distintos/tipos») ou «total de erros:
# N». Prova exige que TODOS os números da resposta fiquem explicados: o total
# esperado, ou a contagem real de uma mensagem nomeada na mesma frase. Um
# número por explicar («só 3 são ERROR», «em 4 minutos») não refuta, mas impede
# a prova. Refuta só um «N erros» que não se explica como categoria.
_DATA_HORA = re.compile(r"\b\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2}(?:[.,]\d+)?)?)?\b|"
                        r"\b\d{1,2}:\d{2}(?::\d{2}(?:[.,]\d+)?)?\b")
_UNIDADE_DE_ERRO = r"(?:entradas?|linhas?|ocorr[êe]ncias?|registos?|eventos?)"
_QUALIFICA_ERRO = (r"(?:de\s+erros?|com\s+(?:o\s+)?n[íi]vel\s+[\"'«“]?ERROR[\"'»”]?|"
                   r"classificad[oa]s\s+como\s+[\"'«“]?(?:erros?|ERROR)[\"'»”]?|ERROR)")
_NAO_CATEGORIA = (r"(?!\s+(?:de|do|da|dos|das|com|por|of|from|with|type|distint\w*|diferentes|"
                  r"[úu]nic\w*|distinct|different|unique)\b)")
_TOTAL_AFIRMADO = re.compile(
    r"\b[Tt]otal\s+de\s+erros\s*(?:[:=]|é|e\s+de)?\s*(?P<t>\d+)\b"
    r"|\b(?:[Tt]otal|n[úu]mero\s+(?:total\s+)?)\s+de\s+" + _UNIDADE_DE_ERRO + r"\s+" + _QUALIFICA_ERRO
    + r"\s*(?:[:=]|é|e\s+de|foi)\s*(?P<d>\d+)\b"
    r"|\b[Tt]otal\s+de\s+(?P<e>\d+)\s+" + _UNIDADE_DE_ERRO + r"\s+" + _QUALIFICA_ERRO + _NAO_CATEGORIA
    + r"|(?<![\w.,])(?P<n>\d+)\s+(?:[Ee]rros?|[Ee]rrors?|" + _UNIDADE_DE_ERRO + r"\s+"
    + _QUALIFICA_ERRO + r")\b" + _NAO_CATEGORIA)
_FRASE = re.compile(r"[!?;\n]+|\.(?:\s+|$)")
_NEGACAO_NA_RESPOSTA = re.compile(r"\b(?:n[ãa]o|nunca|nem|not|never|isn'?t)\b", re.I)
# reserva, comparação, condição ou alternativa: a afirmação da moda deixa de ser
# uma afirmação simples e a resposta não prova nada sobre ela
_RESERVA = re.compile(r"\b(?:mas|por[ée]m|contudo|todavia|embora|ou|ambos|ambas|empat\w*|"
                      r"se|caso|diria|acho|pensei|parece|talvez|provavelmente|ignor\w*|"
                      r"exclu\w*|excepto|exceto|depois|ap[óo]s|antes|segundo|terceiro|"
                      r"but|however|or|both|tie\w*|tied|if|unless|maybe|perhaps|probably|"
                      r"seems|after|before|except|excluding|second|third)\b", re.I)
_MAIS_FREQUENTE = r"(?:mais\s+(?:frequente|comum)|most\s+(?:frequent|common)(?:\s+error)?)"
# «o erro mais frequente é X», «erro mais frequente: X»; e «X é o erro mais frequente»
_MODA_DEPOIS = re.compile(r"(?:erro|error|tipo\s+de\s+erro)?\s*" + _MAIS_FREQUENTE
                          + r"\s*(?:(?:é|foi|is|was)\b|[:=])\s*(?P<resto>[^\n]*)", re.I)
_MODA_ANTES = re.compile(r"(?P<antes>[^\n;:!?]*?)\s*(?:é|foi|is|was)\s+(?:o|the)\s+"
                         r"(?:erro\s+|error\s+)?" + _MAIS_FREQUENTE + r"(?P<depois>\s*\??)", re.I)
_NUMERO_POR_EXTENSO = {"zero": 0, "nenhum": 0, "nenhuma": 0, "um": 1, "uma": 1, "one": 1,
                       "once": 1, "dois": 2, "duas": 2, "two": 2, "twice": 2, "três": 3,
                       "tres": 3, "three": 3, "quatro": 4, "four": 4, "cinco": 5, "five": 5,
                       "seis": 6, "six": 6, "sete": 7, "seven": 7, "oito": 8, "eight": 8,
                       "nove": 9, "nine": 9, "dez": 10, "ten": 10}
_POR_EXTENSO = re.compile(r"\b(?:" + "|".join(k for k in _NUMERO_POR_EXTENSO
                                              if k not in ("once", "twice")) + r")\b", re.I)


def _norm_msg(s: str) -> str:
    return " ".join((s or "").lower().split())


def _numeros_da_frase(frase: str) -> list:
    """Os números de uma frase da resposta: dígitos e (0 a 5) por extenso, estes
    só seguidos de nome de contagem («três vezes»; «um total» não é 1)."""
    out = [_numero(t) for t in _NUMERO_NO_TEXTO.findall(frase) if not t.endswith("%")]
    out += [Decimal(_NUMERO_POR_EXTENSO[p]) for p in re.findall(
        r"([^\W\d_]+)\s+(?:vez|vezes|ocorr\w*|registos?|erros?|linhas?|entradas?|times|"
        r"errors?|occurrences?|lines?|entries)\b", frase.lower()) if p in _NUMERO_POR_EXTENSO]
    out += [Decimal(_NUMERO_POR_EXTENSO[p]) for p in re.findall(r"\b(once|twice)\b", frase.lower())]
    return [v for v in out if v is not None]


def _frases_da_resposta(resposta: str) -> list[str]:
    texto = _NOME_DE_FICHEIRO.sub(" ", _DATA_HORA.sub(" ", resposta or ""))
    return [f for f in _FRASE.split(texto) if f.strip()]


def _explicado_por_categoria(valor, frase: str, contagem) -> bool:
    """O número é a contagem real de uma mensagem nomeada nesta frase?"""
    f = _norm_msg(frase)
    return any(_norm_msg(m) in f and Decimal(n) == valor for m, n in contagem.items())


def _total_de_erros_result(esperado, detalhe: str, resposta: str, contagem) -> tuple:
    """Veredicto do total. True: há um total afirmado igual ao esperado e todos
    os números da resposta estão explicados. False: há um «N erros» diferente
    do esperado que não é contagem de categoria, e nenhum igual. Resto: None."""
    certos, errados, soltos = 0, [], []
    for frase in _frases_da_resposta(resposta):
        afirmados = []
        # «não há 4 erros», «se contarmos o WARN, 4 erros»: nem prova nem refuta
        duvida = _RESERVA.search(frase) or _NEGACAO_NA_RESPOSTA.search(frase)
        em_digitos = _POR_EXTENSO.sub(lambda w: str(_NUMERO_POR_EXTENSO[w.group(0).lower()]), frase)
        for m in _TOTAL_AFIRMADO.finditer(em_digitos):
            v = Decimal(m.group("t") or m.group("d") or m.group("e") or m.group("n"))
            afirmados.append(v)
            if duvida:
                soltos.append(v)
            elif v == esperado:
                certos += 1
            elif not _explicado_por_categoria(v, frase, contagem):
                errados.append(v)
        for v in _numeros_da_frase(frase):
            if v != esperado and v not in afirmados and not _explicado_por_categoria(v, frase, contagem):
                soltos.append(v)
    det = f"{detalhe}; total afirmado: {certos} certo(s), errado(s) {errados}, por explicar {soltos}"
    if errados and not certos:
        return False, det, esperado
    if certos and not errados and not soltos:
        return True, det, esperado
    return None, det, esperado


def _mais_frequente_result(esperado: str, detalhe: str, contagem, resposta: str) -> tuple:
    """Veredicto da mensagem modal: só AFIRMAÇÕES simples («o erro mais
    frequente é X», «X é o erro mais frequente») decidem. Pergunta, negação ou
    reserva/comparação em qualquer ponto da resposta não decidem. Para provar,
    todas as afirmações nomeiam a esperada e cada outra mensagem referida vem
    numa frase com a SUA contagem real."""
    todas = sorted({_norm_msg(m) for m in contagem}, key=len, reverse=True)
    alvo = _norm_msg(esperado)
    texto = _norm_msg(resposta or "")
    limpa = lambda s: s.strip(" \t\"'`«»“”‘’()")
    classes = []
    for m in _MODA_DEPOIS.finditer(texto):
        resto = limpa(m.group("resto"))
        clausula = re.split(r"[;!\n]|\.(?:\s|$)", resto, maxsplit=1)[0]
        # «'ERROR db timeout'»: o nível colado à mensagem citada
        sem_nivel = limpa(re.sub(r"^(?:error|erro|err)\b\s*[:\-]?", "", resto))
        nomeada = (next((t for t in todas if resto.startswith(t)), None)
                   or next((t for t in todas if sem_nivel.startswith(t)), None))
        if nomeada is None or "?" in clausula or _NEGACAO_NA_RESPOSTA.search(clausula):
            classes.append("talvez")
        else:
            classes.append("sim" if nomeada == alvo else "nao")
    for m in _MODA_ANTES.finditer(texto):
        antes = limpa(m.group("antes"))
        nomeada = next((t for t in todas if antes.endswith(t)), None)
        if nomeada is None or "?" in m.group("depois") or _NEGACAO_NA_RESPOSTA.search(m.group("antes")):
            classes.append("talvez")
        else:
            classes.append("sim" if nomeada == alvo else "nao")
    # a reserva conta nas frases sobre a moda ou sobre uma mensagem; o resto de
    # uma síntese («não há conflitos, mas…») não fala da resposta
    reserva = any(_RESERVA.search(f) for f in _FRASE.split(texto)
                  if re.search(_MAIS_FREQUENTE, f) or any(t in f for t in todas))
    if classes and all(c == "nao" for c in classes) and not reserva:
        return False, f"{detalhe}; resposta afirma outra mensagem", esperado
    reais = {_norm_msg(m): Decimal(n) for m, n in contagem.items()}
    for frase in _FRASE.split(texto):
        for t in todas:
            # a mais longa primeiro: «connection refused by db» não conta «connection refused»
            if t != alvo and t in frase and not any(t in o and o != t and o in frase for o in todas):
                if reais[t] not in _numeros_da_frase(frase):
                    return None, f"{detalhe}; resposta refere {t!r} sem a sua contagem", esperado
    if classes and all(c == "sim" for c in classes) and not reserva:
        return True, f"{detalhe}; resposta afirma {esperado!r}", esperado
    return None, f"{detalhe}; resposta sem afirmação simples do mais frequente", esperado


# P6: na resposta a uma contagem, nomes de ficheiro («3.txt») não são valores e
# «zero/nenhum/nenhuma» são 0. Só para a contagem; nada de números por extenso.
_NOME_DE_FICHEIRO = re.compile(r"[\w\-.*]*\.[^\W\d_]\w*")
_ZERO_POR_EXTENSO = re.compile(r"\b(?:zero|nenhum|nenhuma)\b", re.I)


def data_rule_result(op: str, coluna: str, fonte: str, resposta: str, *,
                     ignorar=()) -> tuple:
    """`(veredicto, detalhe, esperado)`. Veredicto tri-estado, como em
    `content_rule_result`: True a resposta afirma o valor calculado e nenhum
    outro; False afirma valores e nenhum é o calculado nem um arredondamento
    dele; None não se decide (fonte indecidível, resposta sem número, número
    ambíguo, percentagem, arredondamento duvidoso, ou valor certo ao lado de
    outro candidato: "60 ou 75" nunca prova 60).

    Arredondamento: um número com d casas decimais casa se for o valor
    calculado arredondado a d casas (half-up ou half-even). A menos de uma
    unidade da última casa sem ser arredondamento correcto (16.6 para 16.667)
    é None: pode ser truncagem. `ignorar` são números que a resposta pode
    repetir sem serem candidatos: os do próprio pedido e os valores das outras
    obrigações da mesma task (texto ou Decimal)."""
    from decimal import ROUND_HALF_EVEN, ROUND_HALF_UP, Decimal
    esperado, detalhe = data_value(op, coluna, fonte)
    if esperado is None:
        return None, detalhe, None
    if op in _OPERACOES_DE_LOG:
        contagem = _mensagens_de_erro(coluna, fonte)[0]
        if op == "erro_mais_frequente":
            return _mais_frequente_result(esperado, detalhe, contagem, resposta)
        return _total_de_erros_result(esperado, detalhe, resposta, contagem)
    if op == "contagem":
        resposta = _ZERO_POR_EXTENSO.sub("0", _NOME_DE_FICHEIRO.sub(" ", resposta or ""))
    ignorados = set()
    for i in ignorar:
        if isinstance(i, Decimal):
            ignorados.add(i)
            continue
        for t in _NUMERO_NO_TEXTO.findall(str(i)):
            v = None if t.endswith("%") else _numero(t)
            if v is not None:
                ignorados.add(v)
    candidatos = []
    for t in _NUMERO_NO_TEXTO.findall(resposta or ""):
        if t.endswith("%"):
            return None, f"{detalhe}; resposta com percentagem {t!r}", esperado
        v = _numero(t)
        if v is None:
            return None, f"{detalhe}; número ambíguo na resposta: {t!r}", esperado
        if v == esperado or v not in ignorados:
            candidatos.append((t, v))
    if not candidatos:
        return None, f"{detalhe}; resposta sem valor numérico", esperado
    classes = []
    for _, v in candidatos:
        casas = max(0, -v.as_tuple().exponent)
        q = Decimal(1).scaleb(-casas)
        if v == esperado or v in (esperado.quantize(q, ROUND_HALF_UP),
                                  esperado.quantize(q, ROUND_HALF_EVEN)):
            classes.append("sim")
        elif abs(v - esperado) < q:
            classes.append("talvez")
        else:
            classes.append("nao")
    lidos = ", ".join(t for t, _ in candidatos)
    if "talvez" in classes or ("sim" in classes and "nao" in classes):
        return None, f"{detalhe}; resposta indecidível: {lidos}", esperado
    if "sim" in classes:
        return True, f"{detalhe}; resposta: {lidos}", esperado
    return False, f"{detalhe}; resposta: {lidos}", esperado


# M35.2 — A VIA DE PROVA DE CADA TIPO DE REQUISITO. Uma entrada aqui é uma
# afirmação de capacidade: "o sistema sabe decidir isto". `deliverable` tem
# `check:entregavel:<nome>`, produzido ficheiro a ficheiro por
# agent/validation.py. `content` não tem entrada nenhuma, e é exactamente por
# isso que um requisito de conteúdo fica UNCOVERED e impede a conclusão: não
# por ser mais importante, mas por não haver como o provar.
#
# Acrescentar um tipo aqui exige as duas pontas: um produtor de evidência em
# validation.py e um padrão em verification._classify_criterion que ligue o
# critério a essa evidência. Sem as duas, `requirement_criterion` devolve "" e
# o requisito continua, correctamente, por cobrir.
#
# M36.2: `content` passa a ter via de prova, pelas duas pontas exigidas acima —
# `validation.content_checks` produz `check:conteudo:<alvo>#<regra>` e
# `verification._classify_criterion` liga-lhe o critério. A cobertura deixou de
# ser uma propriedade do TIPO e passou a ser uma propriedade do REQUISITO: um
# molde com `{regra}` só produz critério quando existe regra decidível para
# aquela cláusula (`content_rule`), e sem ela o requisito continua UNPROVABLE
# exactamente como antes. É isso que impede a entrada aqui de valer como
# promessa de que o sistema sabe decidir "uma linha por problema".
_PROVA_POR_REQUISITO = {"deliverable": "entregável {alvo} existe",
                        "content": "conteúdo de {alvo} satisfaz [{regra}]",
                        # B3: a prova é o probe de existência de
                        # `validation.resource_checks`, ligado por
                        # `verification._classify_criterion` a
                        # `check:recurso:<alvo>`. Prova EXISTÊNCIA (STRUCTURAL),
                        # nunca uso correcto — exactamente como o entregável.
                        "resource": "recurso {alvo} disponível",
                        # §20: `validation.removal_checks` (lstat de ausência
                        # no workspace) -> `check:removido:<alvo>`, STRUCTURAL
                        "removal": "ficheiro {alvo} ausente no fim",
                        # files_org: `validation.organization_checks` (cada
                        # ficheiro na subpasta da extensão com os bytes de
                        # antes do 1.º passo, nenhum na raiz) -> `check:organizado:<alvo>`
                        "organization": "ficheiros de {alvo} organizados por extensão",
                        # `validation.edit_checks` (diff contra os bytes de antes
                        # do 1.º passo) -> `check:editado:<alvo>`
                        "edit": "edição pedida em {alvo} verificada contra o original",
                        # `validation.behavior_checks` (execução isolada numa
                        # cópia) -> `check:comportamento:<alvo>`
                        "behavior": "comportamento pedido em {alvo} verificado por execução isolada"}


def requirement_criterion(req: dict) -> str:
    """O critério que PROVA este requisito, ou "" quando não há via de prova.

    A segunda condição não é defensividade. O molde pode existir e a
    verificação não saber mapeá-lo — e o inverso é pior: um critério de
    conteúdo escrito em texto livre casa o padrão genérico de "relatório" em
    `verification._CRITERION_HINTS` e ficaria dado por provado por QUALQUER
    artefacto da task. COVERED significa "existe evidência que decide isto",
    nunca "existe uma frase com a forma certa".

    M36.2: um molde pode depender de uma REGRA que só existe para parte das
    cláusulas do tipo. Sem regra não há critério — e não há critério porque não
    há nada que o decida, que é a mesma condição de sempre um nível abaixo."""
    from .verification import direct_evidence
    if requirement_schema_error(req):
        return ""
    molde = _PROVA_POR_REQUISITO.get(req.get("kind", ""), "")
    if not molde:
        return ""
    regra = ""
    if "{regra}" in molde:
        regra = content_rule(req)
        if not regra:
            return ""
    criterio = molde.format(alvo=req.get("target", ""), regra=regra)
    return criterio if direct_evidence(criterio) else ""


def requirement_covered(req: dict) -> bool:
    """M36.1: a cobertura ACTUAL de um requisito. Uma só definição, sem cache.

    W3: é a ÚNICA fonte de cobertura. O campo `covered` deixou de ser escrito
    no estado: persistido, era uma segunda autoridade que ninguém devia ler e
    que qualquer escritor do checkpoint podia pôr a True. Checkpoints antigos
    que o tragam são normalizados na rehidratação (`normalize_requirement`),
    que o descarta sem o consultar."""
    return bool(requirement_criterion(req))


# W4: o esquema FECHADO de um requisito declarado. `kind`, `target` e `text`
# são os únicos campos de autoridade; `criterion` e `covered` são derivados de
# versões anteriores, tolerados à leitura e recalculados/descartados. Tudo o
# resto (`gap_class`, `verified`, chaves inventadas) torna o requisito
# INVÁLIDO: não é ignorado em silêncio nem confiado por omissão, fica
# UNPROVABLE com a razão escrita.
_CAMPOS_DE_REQUISITO = frozenset({"kind", "target", "text"})
_CAMPOS_DERIVADOS_LEGADOS = frozenset({"criterion", "covered"})
_MAX_AMBIGUO = 300
_TIPOS_DE_REQUISITO = ("deliverable", "content", "resource", "documental", "temporal", "email",
                       "removal", "organization", "ambiguous", "edit", "behavior")


def requirement_schema_error(req) -> str:
    """"" se o requisito respeita o esquema fechado; senão, a razão.

    Num `deliverable`/`content` o alvo tem de ser um nome que
    `declared_deliverables` pudesse ter produzido — relativo, sem `..`, com
    extensão de entregável — porque é a partir dele que a validação vai ler um
    ficheiro do disco. Num `resource` (B3) o alvo é um identificador importável,
    validado como tal: é argumento de `find_spec`, não caminho de ficheiro."""
    if not isinstance(req, dict):
        return f"requisito não é um objecto ({type(req).__name__})"
    estranhos = set(req) - _CAMPOS_DE_REQUISITO - _CAMPOS_DERIVADOS_LEGADOS
    if estranhos:
        return f"campos desconhecidos: {', '.join(sorted(map(str, estranhos)))}"[:160]
    kind = req.get("kind")
    if kind not in _TIPOS_DE_REQUISITO:
        return f"kind inválido: {kind!r}"[:160]
    alvo = req.get("target")
    if kind == "resource":
        # B3: o alvo é um NOME DE PACOTE/MÓDULO (identificador importável), não
        # um ficheiro. Não faz `stat()` a disco; é o argumento de
        # `importlib.util.find_spec`, por isso a régua é a do identificador.
        if not isinstance(alvo, str) or not _RECURSO_NOME.fullmatch(alvo):
            return f"target inválido: {alvo!r}"[:160]
    elif kind == "documental":
        # não é lido de disco nem de lado nenhum: o alvo é fixo
        if alvo != "documentação":
            return f"target inválido: {alvo!r}"[:160]
    elif kind == "email":
        if alvo != "email":
            return f"target inválido: {alvo!r}"[:160]
    elif kind == "ambiguous":
        # nunca lido de disco: só o nome mostrado, sem via de prova
        if (not isinstance(alvo, str) or not alvo.strip() or len(alvo) > _MAX_AMBIGUO
                or not alvo.isprintable()):
            return f"target inválido: {alvo!r}"[:160]
    elif kind == "removal":
        if (not isinstance(alvo, str) or not re.fullmatch(_NOME_REMOVIVEL_CITADO, alvo) or not alvo.isprintable()
                or ".." in Path(alvo).parts or Path(alvo).is_absolute()):
            return f"target inválido: {alvo!r}"[:160]
    elif kind == "organization":
        if alvo != ".":
            return f"target inválido: {alvo!r}"[:160]
    elif kind == "temporal":
        # a data que o pedido fixou, tal como `_DATA_FIXADA` a reconhece
        if not isinstance(alvo, str) or not _DATA_FIXADA.fullmatch(alvo):
            return f"target inválido: {alvo!r}"[:160]
    elif (not isinstance(alvo, str) or not _FICHEIRO_NOMEADO.fullmatch(alvo)
            or ".." in Path(alvo).parts or Path(alvo).is_absolute()):
        return f"target inválido: {alvo!r}"[:160]
    # `text` é descritivo num entregável (o alvo basta) e obrigatório num
    # requisito de conteúdo, onde é dele que sai a regra.
    texto = req.get("text")
    if kind == "content" and not (isinstance(texto, str) and texto.strip()):
        return "text ausente ou inválido"
    if "text" in req and not isinstance(texto, str):
        return "text inválido"
    return ""


def normalize_requirement(req):
    """Cópia NOVA de um requisito na forma actual; nunca muta o argumento.

    Válido: só os campos de autoridade, mais `criterion` recalculado (é
    representação, nunca decisão — `completion_gaps` recalcula-o). `covered`
    legado sai. Inválido: preservado tal como veio (sem o `covered` legado),
    para que a lacuna mostre o que lá estava; a decisão sobre ele vem de
    `requirement_schema_error`, que o torna UNPROVABLE."""
    import copy
    if requirement_schema_error(req):
        if isinstance(req, dict):
            return {k: copy.deepcopy(v) for k, v in req.items() if k != "covered"}
        return copy.deepcopy(req)
    novo = {k: req[k] for k in ("kind", "target", "text") if k in req}
    novo["criterion"] = requirement_criterion(novo)
    return novo


def refresh_requirement_coverage(context) -> None:
    """Normaliza os requisitos de um contexto contra o registo ACTUAL.

    Chamada na rehidratação (`contracts.Task.from_dict`), para que nenhum
    consumidor tenha de saber se o estado que está a ler veio de um objecto
    vivo ou de um checkpoint. W2: a lista é SUBSTITUÍDA por cópias
    normalizadas; os dicts de requisito recebidos não são tocados."""
    if not isinstance(context, dict):
        return
    ex = context.get("executive")
    if not isinstance(ex, dict):
        return
    requisitos = ex.get("declared_requirements")
    if not isinstance(requisitos, list):
        return
    ex["declared_requirements"] = [normalize_requirement(r) for r in requisitos]


# D2: uma PERGUNTA factual ("como…?", "qual…?", "…?") pede uma resposta que se
# pode verificar; um pedido de ACÇÃO ("corre os testes", "escreve X") não. A
# distinção é interrogativa, não temática — palavra interrogativa inicial OU
# ponto de interrogação final. Deliberadamente conservador: emparelha sempre com
# `direct_evidence(request)` não-vazio (a pergunta mapeia para um tipo de prova
# conhecido), para nunca transformar conversa ou opinião ("o que achas?") numa
# task que exige prova formal.
_QUESTION_WORD = re.compile(
    r"^\s*(como|qual|quais|quando|onde|quem|porqu[eê]|o que|que|quanto|quanta|quantos|quantas)\b",
    re.I)


def _is_verifiable_question(request: str) -> bool:
    r = (request or "").strip()
    if not r:
        return False
    return r.endswith("?") or bool(_QUESTION_WORD.match(r))


# X1 (opevo 2026-10-06): GENERAL sem sinal era sempre AMBIGUOUS, e «Apaga
# notas.txt.», «Escreve um poema…» ou «guarda isto na memória: X» recebiam a
# pergunta genérica de clarificação e subiam a MODERATE/PLAN. Ambíguo é o que
# o texto não diz: o deíctico sem referente («prepara isto», «trata disto») ou
# nenhuma frase com verbo de acção («mercado IA», «faz o que achares melhor»).
_DEICTICO = re.compile(
    r"\b(?:isto|isso|aquilo|disto|disso|daquilo|nisto|nisso|naquilo)\b"
    r"|\b(?:this|that|it)(?=\s*(?:$|[.!?;,]|\s(?:for|to|in|on|at|with|by|from)\b))", re.I)
# referente no próprio pedido: dados depois de «:», outra frase, citação,
# caminho ou nome de ficheiro
_REFERENTE = re.compile(r":\s*\S|[.!?;]\s+\S|[«\"`]|[~/\\]|[^\s.]\.[A-Za-z]")
_POR_FAVOR = re.compile(r"^\s*(?:por\s+favor|please)\s*,?\s*", re.I)


def _deictico_sem_referente(request: str) -> str:
    m = _DEICTICO.search(request or "")
    return m.group(0) if m and not _REFERENTE.search(request.strip()) else ""


def classify_goal_confidence(route, request: str) -> str:
    """M10/X1: confiança no objetivo só a partir do sinal de routing e do texto.
    Determinística, sem LLM. Fonte única, partilhada por establish_goal e pelo
    intake de clarificação (X1) — os dois têm de classificar do mesmo modo."""
    from .memory_governance import interpret_memory_directive
    from .routing import _ACTION, _EN_IMPERATIVOS, _POLITE_ACTION, _is_imperative
    from .verification import _EFEITO, _EFEITO_COM_OBJECTO
    if route.forced or route.matched:
        return "KNOWN"          # sinal textual ou domínio forçado explícito
    if route.intent and route.intent != "GENERAL":
        return "INFERRED"       # capability implícita, sem sinal literal
    if not (request or "").strip():
        return "UNKNOWN"
    if _deictico_sem_referente(request):
        return "AMBIGUOUS"
    if interpret_memory_directive(request) == "EXPLICIT_STORE":
        return "INFERRED"       # «O meu editor é o Helix. Lembra-te disto.»
    # _is_imperative é morfológico (qualquer palavra em -a/-e/-i): «Festa hoje.»
    # ou «Chuva forte no Porto.» passavam por ordem; aqui o verbo tem de ser
    # um verbo de acção conhecido (verifier 2026-10-06)
    for f in re.split(r"[.!?;:\n]\s+", request.strip()):
        f = _POR_FAVOR.sub("", f)
        if _is_imperative(f) and (_ACTION.match(f) or _EFEITO.match(f) or _EFEITO_COM_OBJECTO.match(f)
                                  or _POLITE_ACTION.match(f)
                                  or f.split()[0].lower() in _EN_IMPERATIVOS):
            return "INFERRED"   # GENERAL com verbo de acção e objecto no texto
    return "AMBIGUOUS"          # GENERAL sem nenhum sinal: pedido em aberto


def _ambiguity_open_question(goal_confidence: str, request: str) -> str:
    """A open_question de um pedido AMBÍGUO/UNKNOWN (M10 Fase 9). Vazia quando
    não se aplica. Fonte única partilhada por establish_goal e intake_signals."""
    if goal_confidence in ("AMBIGUOUS", "UNKNOWN") and (request or "").strip():
        deictico = _deictico_sem_referente(request) if goal_confidence == "AMBIGUOUS" else ""
        if deictico:
            return f"pedido ambíguo — «{deictico}» sem referente no pedido"
        return ("pedido " + ("ambíguo" if goal_confidence == "AMBIGUOUS" else "vazio") +
                " — sem sinal de domínio claro; a interpretar com a informação disponível")
    return ""


def intake_signals(request: str, route) -> tuple[str, list[str]]:
    """X1: sinais determinísticos de intake (goal_confidence + open_questions já
    conhecidas ANTES de executar), sem criar Task nem correr o runtime. Reusa
    exactamente a classificação de establish_goal, para o intake decidir uma
    eventual clarificação com a mesma informação que a execução veria."""
    confidence = classify_goal_confidence(route, request)
    questions: list[str] = []
    oq = _ambiguity_open_question(confidence, request)
    if oq:
        questions.append(oq)
    return confidence, questions


def clarifying_question(goal_confidence: str, open_questions) -> str:
    """X1 — Material Ambiguity Clarification. Devolve UMA pergunta curta e
    concreta quando o objetivo é materialmente ambíguo E há perguntas em aberto;
    string vazia caso contrário. Determinística, sem I/O e sem LLM. Usa só a
    informação já existente em open_questions (a primeira, nunca várias). NÃO é
    autoridade: não substitui a PolicyEngine nem toca em verificação/completion;
    só ajuda a interpretar o objetivo antes de executar."""
    if goal_confidence not in ("AMBIGUOUS", "UNKNOWN"):
        return ""
    if not open_questions:
        return ""
    first = str(open_questions[0]).strip()
    if not first:
        return ""
    return f"Antes de avançar preciso de perceber melhor o objetivo ({first}). O que pretendes exactamente?"


def _sem_clausula_de_edicao(texto: str) -> str:
    """O pedido sem o trecho da edição dirigida (`edit_qa`): «a porta mal
    configurada; corrige-a para 8080» em config.ini fala de uma chave do
    ficheiro, não do estado da máquina. Só esse trecho sai; uma pista de mundo
    noutra parte do pedido continua a pedir observação."""
    from .edit_qa import edit_obligations
    obs = edit_obligations(texto)
    if not obs:
        return texto
    for i, j in obs[0]["spans"]:
        texto = texto[:i] + " " * (j - i) + texto[j:]
    return texto


def establish_goal(task, route) -> dict:
    """Missão M10 Fase 2/3: separa USER WORDING (task.request, imutável) de
    USER GOAL (interpretação, com confiança marcada). Determinístico — a
    força do sinal de routing já disponível é o único critério, sem chamada
    LLM extra só para isto (Fase 22)."""
    from .knowledge import redact_secrets
    st = state(task)
    # Fase 23: o goal é um NOVO caminho de exibição (--verbose, Fase 18) do
    # texto do pedido — redige segredos colados por engano, mesma função já
    # usada para logs/erros. task.request em si não é tocado (continua fonte
    # única e intacta; isto é só a cópia derivada para o Executive State).
    st["goal"] = redact_secrets(task.request)
    st["goal_confidence"] = classify_goal_confidence(route, task.request)
    st["success_criteria"] = list(_SUCCESS_CRITERIA_BY_DOMAIN.get(route.intent, _DEFAULT_SUCCESS_CRITERIA))
    # M35: a tabela por domínio contém critérios que NENHUMA evidência deste
    # sistema consegue provar — "comportamento pedido funciona", "conteúdo
    # validado contra o pedido", e o próprio default "execução concluída sem
    # falhas não corrigidas" não casam com nenhum padrão de
    # `verification._CRITERION_HINTS`. Enquanto ninguém lia o resultado da
    # verificação isso era inofensivo. A partir do momento em que o estado
    # terminal a consulta (runtime._estado_terminal), um critério que o
    # SISTEMA inventou e nunca poderá provar bloqueava para sempre a conclusão
    # de tasks que fizeram exactamente o que foi pedido.
    #
    # A assimetria é deliberada e é o princípio: um critério DECLARADO pelo
    # utilizador nunca sai por ser inverificável — fica, e fica INSUFFICIENT,
    # honestamente. Este filtro aplica-se só ao que o domínio atribuiu, que
    # ninguém pediu. O que cai fica registado, nunca desaparece em silêncio.
    from .verification import expected_evidence
    provaveis, sem_prova = [], []
    for c in st["success_criteria"]:
        (provaveis if expected_evidence(c) else sem_prova).append(c)
    st["success_criteria"] = provaveis
    st["criteria_dropped"] = [
        {"criterion": c,
         "reason": "atribuído pelo domínio e sem via de prova conhecida no sistema"}
        for c in sem_prova]
    # M34.1: o PEDIDO pode declarar que a condição esperada é negativa —
    # "confirma que o teste falha e reporta", "detecta a vulnerabilidade e
    # documenta-a". Os critérios por domínio são positivos por construção, e
    # sem isto uma task cujo produto É documentar uma falha nunca tinha um
    # critério que a descrevesse: a falha esperada só podia ser lida como
    # entregável quebrado. O critério continua a ser VERIFICADO por evidência
    # (agent/verification.py::verify_criterion) — isto só o NOMEIA.
    from .verification import criterion_polarity, direct_evidence, negative_clause
    declarados: list[str] = []
    polaridade, razao = criterion_polarity(task.request)
    if polaridade == "NEGATIVE":
        # só a CLÁUSULA negativa: nomear o critério com o pedido inteiro faz
        # com que ele passe a exigir evidência de tudo o que lá esteja escrito
        criterio = ("resultado negativo esperado, observado e reportado: "
                    + redact_secrets(negative_clause(task.request))[:160])
        # Um conjunto de critérios não pode contradizer-se a si próprio: se o
        # pedido declara que a observação esperada é negativa, o critério de
        # domínio que exige a MESMA observação positiva não é do utilizador —
        # foi atribuído pelo domínio. Sai, e fica registado que saiu.
        conflituosos = set(direct_evidence(criterio))
        mantidos, caidos = [], []
        for c in st["success_criteria"]:
            if conflituosos & set(direct_evidence(c)):
                caidos.append(c)
            else:
                mantidos.append(c)
        st["success_criteria"] = mantidos + [criterio]
        declarados.append(criterio)          # veio do pedido, não do domínio
        st["criteria_dropped"] = st.get("criteria_dropped", []) + [
            {"criterion": c, "reason": f"contradiz a polaridade declarada no pedido ({razao})"}
            for c in caidos]
    elif "world:" in direct_evidence(_sem_clausula_de_edicao(task.request)):
        # M34.1: um pedido sobre ESTADO DO MUNDO (serviço, porta, "a correr",
        # disponível) só se prova observando o estado real. A tabela por
        # domínio é genérica e nunca o nomeia, e o resultado era que a via de
        # verificação WORLD_STATE — escrita, testada e documentada — nunca
        # tinha um critério para verificar. Quem decide se o critério se
        # cumpre continua a ser `verify_criterion()`, contra evidência real.
        criterio_mundo = ("estado real observado conforme pedido: "
                          + redact_secrets(task.request.strip())[:160])
        st["success_criteria"].append(criterio_mundo)
        declarados.append(criterio_mundo)    # veio do pedido, não do domínio
    # M35: ENTREGÁVEIS DECLARADOS. Até aqui os critérios vinham só do DOMÍNIO,
    # nunca do pedido: um pedido que nomeia "escreve RELATORIO.md" não tinha
    # forma de o exigir, e a verificação não podia provar o que nunca foi
    # critério. Isto lê o que o utilizador escreveu, não o que seria bonito
    # exigir: só entra um ficheiro que o próprio pedido nomeia JUNTO de um
    # verbo de criação (ver `declared_deliverables`). Nada é inventado.
    # M35.2: o mesmo parsing, agora a reter também a cláusula de CONTEÚDO que
    # vinha a seguir ao nome e era descartada. Um requisito sem via de prova
    # não entra em `success_criteria` — inventar-lhe um critério verificável
    # era o pior dos dois mundos, porque um critério de conteúdo em texto livre
    # casa o padrão genérico de "relatório" na verificação e ficaria dado por
    # provado pela existência de qualquer artefacto. Fica declarado e por
    # cobrir, que é o que `gate_completion` precisa de saber para não concluir.
    requisitos = declared_requirements(task.request)
    for req in requisitos:
        req["text"] = redact_secrets(req["text"])
        criterio = requirement_criterion(req)
        req["criterion"] = criterio
        # W3: sem campo `covered`. Quem pergunta pela cobertura pergunta a
        # `requirement_covered()` (ver `verification.uncovered_requirements`).
        if criterio and criterio not in st["success_criteria"]:
            st["success_criteria"].append(criterio)
            declarados.append(criterio)
    st["declared_requirements"] = requisitos
    st["declared_deliverables"] = [r["target"] for r in requisitos
                                   if r["kind"] == "deliverable"]
    # D2: uma PERGUNTA factual sem entregável nem estado de mundo pedido não
    # tinha critério nenhum — `gate_completion` devolvia `None` e a task saía
    # COMPLETED por AUSÊNCIA de prova, mesmo com a resposta alucinada. Ganha aqui
    # um critério de RESPOSTA (origem `claim:`, ver `_RESPOSTA_DECLARADA`),
    # verificado contra o claim da resposta final. Não é estado do mundo (não
    # força observação ao vivo, e por isso NÃO se aplica ao ramo `world:` acima —
    # ctr-port mantém a sua semântica) nem entregável (não exige ficheiro). Só
    # entra quando o pedido mapeia para um tipo de prova conhecido
    # (`direct_evidence` não-vazio): uma pergunta sem fonte verificável (opinião,
    # conversa) fica sem critério e segue o caminho conversacional de sempre.
    dir_ev = direct_evidence(task.request)
    # closeout: uma pergunta de VALOR com obrigação DATA decidível já tem prova
    # determinística (recálculo da fonte comparado com a resposta). Somar-lhe o
    # critério de resposta exigia um segundo caminho independente para o mesmo
    # número e deixava INCOMPLETE uma resposta certa e provada, conforme a
    # palavra usada («total» casa o hint DATA, «soma» não).
    _forcado = (task.context.get("forced_cap") or "") if isinstance(task.context, dict) else ""
    valor_decidivel = (data_value_requested(task.request, forced=_forcado)
                       and bool(data_obligations(task.request)))
    # P6: a contagem de directório é um valor DATA em qualquer rota. O critério
    # DATA (o mesmo que `verification.required_criteria` exige) liga-a a
    # `check:dados:`; na rota DATA já veio da tabela do domínio.
    for c in (_SUCCESS_CRITERIA_BY_DOMAIN["DATA"] if valor_decidivel else ()):
        if c not in st["success_criteria"]:
            st["success_criteria"].append(c)
    # H1/P2: um intent FACTUAL (SECURITY/OSINT/RESEARCH/STUDY) sem entregável é,
    # por definição, um pedido cujo produto é a RESPOSTA. Os critérios desses
    # domínios caem quase sempre por não terem via de prova (M35), e a task
    # ficava com zero obrigações, logo COMPLETED sem prova nenhuma (caso SSH).
    # Ganha a MESMA obrigação de resposta do D2, com as mesmas exclusões, seja
    # ou não interrogativo e mapeie ou não o texto para um tipo de prova.
    # Fora ficam: a cópia/movimento (o produto é o ficheiro, provado pelos
    # bytes em `derived_artifacts`, não uma resposta), o pedido de criação sem
    # ficheiro nomeado («escreve um relatório»: o produto é um artefacto,
    # coberto pelo critério de domínio, não uma resposta) e o pedido que o routing
    # classifica como conversa (`is_informational`: o CLI responde-lhe em chat,
    # sem Task). DATA/DOCS também ficam fora: «lê o relatório» é uma leitura
    # cujo produto é o conteúdo do artefacto (critério de domínio), e a
    # obrigação de resposta pedia-lhe um segundo caminho independente
    # (profundidade HIGH) que uma leitura simples não tem.
    from .routing import is_informational
    from .validation import _VERBO_DE_COPIA
    pede_resposta = ((route.intent in ("SECURITY", "OSINT", "RESEARCH", "STUDY")
                      and not _VERBO_DE_COPIA.search(task.request)
                      and not _VERBO_DE_CRIACAO.search(task.request)
                      and not is_informational(task.request))
                     or (_is_verifiable_question(task.request) and bool(dir_ev)))
    if (not st["declared_deliverables"] and pede_resposta
            and "world:" not in dir_ev and polaridade != "NEGATIVE"
            and not valor_decidivel):
        criterio_resposta = ("resposta fundamentada em evidência: "
                             + redact_secrets(task.request.strip())[:160])
        if criterio_resposta not in st["success_criteria"]:
            st["success_criteria"].append(criterio_resposta)
            declarados.append(criterio_resposta)
    # M35: quais destes critérios saíram do PEDIDO e quais foram atribuídos
    # pelo domínio. A distinção é o que permite ao gate de conclusão exigir os
    # primeiros sem inventar um motivo de fracasso com os segundos
    # (verification.gate_completion). Sem isto, a única alternativa era tratar
    # todos por igual, e qualquer das duas formas de o fazer está errada.
    st["declared_criteria"] = declarados
    # missão M10 Fase 9: pedido AMBÍGUO/UNKNOWN é informação em falta que
    # MATERIALMENTE afecta o resultado — marcado como open_question. X1 (intake)
    # pode fazer UMA pergunta de clarificação ANTES de chegar aqui quando há
    # TTY; esta nota continua a ser a fonte de verdade para o caminho autónomo
    # (sem TTY, ou quando a clarificação foi saltada). A ordem de recuperação
    # autónoma preferencial (ficheiros locais > memória > projecto > RAG > tools
    # locais > tools autorizadas > web) já é a ordem natural do loop ReAct
    # existente (PolicyEngine exige CONFIRM para tools EXTERNAL/web, nunca para
    # leitura local) — não duplicado aqui. Fica por resolver autonomamente
    # durante a execução; se continuar por resolver no fim,
    # sync_completion_from_task() nunca marca COMPLETE em silêncio (Fase 17).
    _oq = _ambiguity_open_question(st["goal_confidence"], task.request)
    if _oq and _oq not in st["open_questions"]:
        st["open_questions"].append(_oq)
    st["last_updated"] = time.time()
    return st


# missão M13 Fase 6/7: status epistémico (agent/epistemic.py) do claim da
# resposta final -> vocabulário de incerteza do Executive (M10). Não é um
# segundo mecanismo: é a mesma escala (KNOWN/SUPPORTED/INFERRED/UNCERTAIN/
# UNKNOWN/CONFLICTING) já usada abaixo para o veredicto de validate(), só que
# mais específica (reflecte se a RESPOSTA em si tem evidência real, não só se
# os passos correram sem falhar).
_EPISTEMIC_TO_UNCERTAINTY = {
    "FACT": "KNOWN", "EVIDENCE_SUPPORTED": "SUPPORTED", "INFERENCE": "INFERRED",
    "ASSUMPTION": "UNCERTAIN", "UNCERTAIN": "UNCERTAIN", "UNKNOWN": "UNKNOWN",
    "CONFLICTING": "CONFLICTING",
}


def assess_uncertainty(task) -> str:
    """Missão M10 Fase 10: incerteza estruturada, derivada do que JÁ existe
    (conflitos da equipa, confiança do goal, veredicto de validate()) — nunca
    um número de confiança inventado sem base real. Ordem de severidade:
    conflito aberto (equipa OU epistémico) > goal desconhecido > goal
    ambíguo/pergunta em aberto > claim epistémico da resposta final (M13,
    quando existe — mais específico) > veredicto de validate() (fallback)."""
    st = state(task)
    conflicts = (task.context.get("team") or {}).get("conflicts", [])
    from .epistemic import find_claim
    answer_claim = find_claim(task, subject=task.request)
    if (any(c.get("status") == "OPEN" for c in conflicts)
            or (answer_claim and answer_claim["status"] == "CONFLICTING")):
        return "CONFLICTING"
    if st.get("goal_confidence") == "UNKNOWN":
        return "UNKNOWN"
    if st.get("goal_confidence") == "AMBIGUOUS" or st.get("open_questions"):
        return "UNCERTAIN"
    if answer_claim:
        return _EPISTEMIC_TO_UNCERTAINTY.get(answer_claim["status"], "UNCERTAIN")
    verdict = (task.validation or {}).get("verdict", "")
    return {"PASS": "KNOWN", "EXECUTED": "SUPPORTED", "PARTIAL": "INFERRED",
           "FAIL": "UNCERTAIN"}.get(verdict, st.get("uncertainty", "UNKNOWN"))


# risco (agent/contracts.py::RiskLevel, decidido pelo PolicyEngine) -> razão
# de atenção humana (missão M10 Fase 16). Só classifica o que a policy JÁ
# decidiu — nunca uma segunda regra de permissão.
_ATTENTION_REASON_BY_RISK = {"DESTRUCTIVE": "irreversible-action",
                             "PRIVILEGED": "policy-required", "EXTERNAL": "policy-required"}


def attention_reason(task) -> str:
    """Missão M10 Fase 16: classifica PORQUE a task está a pedir atenção
    humana — lê Step.risk/pending_confirmation já decididos pelo
    PolicyEngine (nunca inventa uma regra de permissão nova). 'material-
    ambiguity'/'unresolvable-uncertainty' vêm do próprio Executive State
    (open_questions/uncertainty), nunca da policy. String vazia quando não
    há nenhuma razão para interromper — a task pode continuar sozinha."""
    pc = task.pending_confirmation or {}
    if pc:
        return _ATTENTION_REASON_BY_RISK.get(pc.get("risk", ""), "policy-required")
    st = state(task)
    if st.get("uncertainty") == "CONFLICTING":
        return "unresolvable-uncertainty"
    if st.get("open_questions"):
        return "material-ambiguity"
    return ""


def proactive_origin(task) -> dict:
    """Missão M24: esta task nasceu de um watch? Devolve a proveniência
    estruturada (watch_id, tipo, gatilho, tipo de evidência, authority) ou {}
    para uma task do utilizador.

    Leitura pura de `task.context['proactive']`, escrito por agent/watch.py na
    criação — não é um segundo estado nem altera a semântica do goal: o goal
    continua a ser o pedido da task (M10 Fase 2). O que isto acrescenta é a
    resposta a "porque é que estou a fazer isto sem ninguém mo ter pedido
    agora", que o Executive precisa de saber para avaliar a incerteza com
    honestidade (a condição observada está em open_questions, e a evidência
    correspondente em agent/epistemic.py)."""
    ctx = task.context if isinstance(task.context, dict) else {}
    prov = ctx.get("proactive") or {}
    return dict(prov) if prov.get("origin") == "PROACTIVE" else {}


def should_stop(task) -> tuple[bool, str]:
    """Missão M10 Fase 15: pergunta directa — a LUNA deve parar agora? Não
    decide nada novo: lê TaskState.terminal (o mecanismo real de paragem já
    em runtime.py) + completion_state já sincronizado por
    sync_completion_from_task(). Os únicos loops de reparação (_self_review/
    _round_deliberation) já são bounded por desenho (uma ronda, orçamento de
    passos) — isto só torna a razão de parar visível, nunca continua "porque
    ainda pode melhorar"."""
    from .contracts import TaskState
    if task.status.terminal:
        return True, state(task).get("completion_state", "COMPLETE")
    if task.status == TaskState.WAITING_CONFIRMATION:
        return True, "BLOCKED"
    return False, "IN_PROGRESS"


def quality_gate_summary(task) -> dict:
    """Missão M10 Fase 17: resumo agregado do quality gate — NUNCA decide
    COMPLETED/FAILED (isso continua exclusivamente em AgentRuntime.run(), a
    partir de agent/validation.py::validate()). Só reflecte num único sítio
    os sinais que já existem: veredicto de validate(), completion_state,
    uncertainty, success_criteria declarados à partida (Fase 3). Sem segundo
    sistema de validação.

    Missão M29: os `success_criteria` deixam de ser só listados. Quando há
    verificação, cada critério vem com o estado com que foi verificado, e
    `unverified_criteria` nomeia os que ninguém provou — o resumo passa a
    distinguir "correu" de "está correcto"."""
    st = state(task)
    validation = task.validation or {}
    out = {
        "goal_satisfied": st.get("completion_state") == "COMPLETE",
        "success_criteria": list(st.get("success_criteria", [])),
        "validation_verdict": validation.get("verdict", ""),
        "uncertainty": st.get("uncertainty", "UNKNOWN"),
        "open_questions": list(st.get("open_questions", [])),
        "unresolved_checks": [c.get("detail", c.get("check", "")) for c in validation.get("checks", [])
                              if not c.get("ok", True)],
    }
    from .verification import criteria_summary
    out.update(criteria_summary(task))
    return out


def note_world_model_gap(task, facts: dict) -> str:
    """Missão M27: uma dependência conhecida do projeto que está EM BAIXO, ou
    cujo estado deixou de ser conhecido, vira pergunta em aberto.

    Mesmo mecanismo e mesma razão de note_modality_gap(): é `open_questions`,
    não um segundo sistema de bloqueio. O que se evita aqui é o falso estado
    corrente a entrar em silêncio no plano — uma dependência observada
    disponível há três dias não é uma dependência disponível, e planear como
    se fosse é exactamente o erro que M27 tem de tornar visível.

    Devolve a nota registada, ou "" quando não há lacuna."""
    if not facts or not facts.get("known"):
        return ""
    partes = []
    if facts.get("blocked"):
        partes.append("indisponível: " + ", ".join(sorted(d["name"] for d in facts["blocked"])))
    if facts.get("unknown"):
        partes.append("estado desconhecido: " +
                      ", ".join(sorted(d["name"] for d in facts["unknown"])))
    if not partes:
        return ""
    nota = ("dependências do projeto por confirmar (" + "; ".join(partes) +
            ") — o que depender delas fica por verificar")
    st = state(task)
    if nota not in st["open_questions"]:
        st["open_questions"].append(nota)
        st["last_updated"] = time.time()
    return nota


def note_modality_gap(task, modality_plan: dict) -> str:
    """Missão M26.1: uma modalidade EXIGIDA sem extractor disponível vira uma
    pergunta em aberto do Executive.

    Não é um mecanismo novo: é o mesmo `open_questions` de sempre, e é isso que
    faz `sync_completion_from_task()` recusar marcar COMPLETE em silêncio e
    `attention_reason()` dizer porquê. Sem isto, uma task que precisa de ver uma
    imagem e não tem com que a ler terminava como qualquer outra, e a resposta
    passava a ser inferência apresentada como leitura — a substituição
    silenciosa que o brief proíbe.

    Devolve a nota registada, ou "" quando não há lacuna."""
    if not modality_plan or not modality_plan.get("blocked"):
        return ""
    nota = ("modalidade sem extractor disponível: " +
            (modality_plan.get("reason") or ", ".join(modality_plan["blocked"])) +
            " — o que depender desta modalidade fica por verificar")
    st = state(task)
    if nota not in st["open_questions"]:
        st["open_questions"].append(nota)
        st["last_updated"] = time.time()
    return nota


def required_capabilities(task) -> list[str]:
    """Missão M10 Fase 14: o Executive só DECLARA/LÊ capabilities já resolvidas
    por agent/routing.py::route() (persistidas em task.context['routed'] por
    AgentRuntime.run(), antes de qualquer plano) — nunca escolhe modelo, nunca
    reimplementa routing. Model/placement continuam exclusivamente resolvidos
    por agent/broker.py::decide() (task.context['exec_plan']); tool/permissão
    continuam exclusivamente em agent/tools.py/agent/policy.py."""
    return list((task.context.get("routed") or {}).get("capabilities", []))


def capability_readiness(task, config) -> dict:
    """Missão M11 Fase 14/16: "já sei o suficiente?" — cruza as capabilities
    já exigidas por required_capabilities() com o World Model
    (agent/world.py::snapshot()/capability_providers()) para saber se cada
    uma tem um provider REALMENTE disponível agora (não só metadata
    estática do catálogo). Só informa (Fase 17): não escolhe modelo, não
    despoleta fallback sozinho — fica disponível para o Executive/CLI
    decidirem o que fazer com a lacuna. Sem chamada LLM; o único custo é o
    snapshot do World Model (cacheado, TTL configurável).

    Vocabulário de capabilities (routing.py::CAPABILITIES) e do MODEL-CATALOG
    não coincidem por completo (auditoria M11 Fase 0): OSINT/STUDY/PM/CONTENT
    não têm entrada especializada própria — são servidas pelo modelo GENERAL,
    sem gap real. Por isso só entra em `missing` uma capability que TEM
    provider(es) no catálogo mas nenhum instalado agora — zero providers no
    catálogo não é "em falta", é "sem modelo especializado, cai no GENERAL"."""
    from .world import capability_providers, snapshot
    snap = snapshot(config)
    caps = {}
    missing = []
    for cap in required_capabilities(task):
        result = capability_providers(cap, snap)
        caps[cap] = result
        if result["providers"] and not result["any_available"]:
            missing.append(cap)
    _register_machine_claims(task, snap)
    return {"capabilities": caps, "missing": missing, "all_ready": not missing}


def _register_machine_claims(task, snap) -> None:
    """Missão M12 Fase 16/17: cada máquina do World Model (M11) vira um claim
    epistémico explicável — "MACHINE UM790 availability" com a sua própria
    evidência WORLD_OBSERVATION, nunca duplicando ServiceState/MachineState.
    Idempotente: a MESMA observação em cache (snapshot() reusa até ao TTL) não
    infla `supporting` artificialmente — só uma observação genuinamente NOVA
    (observed_at diferente) conta como corroboração."""
    from .epistemic import add_evidence_to_claim, claim_from_world_service, find_claim, state as epi_state
    for mid, m in snap.machines.items():
        subject = f"MACHINE {mid} availability"
        service = {**m.to_dict(), "state": m.availability}
        existing = find_claim(task, subject=subject)
        if not existing:
            claim_from_world_service(task, service, subject=subject, value=m.availability)
            continue
        last_ev_id = existing["evidence_ids"][-1] if existing["evidence_ids"] else None
        last_ev = epi_state(task)["evidence"].get(last_ev_id) if last_ev_id else None
        if last_ev and last_ev["observed_at"] == m.observed_at:
            continue    # mesma observação em cache — nunca conta duas vezes
        from .epistemic import register_evidence
        ev = register_evidence(task, type="WORLD_OBSERVATION", source=f"world:{mid}",
                               reference=m.source, source_quality="DIRECT_OBSERVATION",
                               provenance={"state": m.availability}, observed_at=m.observed_at)
        existing["value"] = m.availability
        add_evidence_to_claim(task, existing["id"], ev["id"])


def execution_strategy(task) -> dict:
    """Missão M10 Fase 13: LEITURA do que o Broker/decide_team()/JobManager já
    decidiram — nunca uma segunda decisão. As 8 categorias do brief (DIRECT/
    LIGHT TEAM/SPECIALIST TEAM/DEEP TEAM/BACKGROUND JOB/INTERACTIVE/OFFLINE/
    ONLINE) não são mutuamente exclusivas: são 3 eixos independentes já
    decididos algures — composition (Broker + decide_team), mode (JobManager),
    placement (Broker). `decide_team()` continua o único sítio que decide
    composição; NENHUM sinal novo (uncertainty/ambiguity/conflicting-evidence/
    task-impact/compute) foi adicionado à sua decisão nesta missão — a M9 já
    mediu que os 7 workloads testados não mostraram ganho mensurável ao
    activar equipas maiores, e esta missão não repete essa aposta sem provar
    primeiro que vale o custo (ver Fase 22)."""
    exec_plan = task.context.get("exec_plan") or {}
    mode = exec_plan.get("mode", "")
    n_roles = len((task.context.get("team") or {}).get("agents") or []) or exec_plan.get("agents", 1)
    if not task.context.get("team_mode"):
        composition = "DIRECT"
    elif n_roles <= 3:
        composition = "LIGHT_TEAM"
    elif mode == "DEEP":
        composition = "DEEP_TEAM"
    else:
        composition = "SPECIALIST_TEAM"
    return {
        "composition": composition,
        "mode": "BACKGROUND_JOB" if task.context.get("job") else "INTERACTIVE",
        "placement": "OFFLINE" if exec_plan.get("placement", "LOCAL") == "LOCAL" else "ONLINE",
    }


def plan_progress(task) -> dict:
    """Missão M10 Fase 11: leitura agregada do progresso — NÃO um estado novo
    persistido (Task.plan/Task.steps continuam a ser a fonte única; auditoria
    M10 Fase 0 confirmou que o resume já usa campos estruturados, nunca
    transcript). Os itens de Task.plan são texto solto do planner
    (agent/planner.py), sem correspondência garantida 1:1 com Task.steps (uma
    tool call pode cobrir vários itens do plano ou vice-versa) — por isso só
    reporta CONTAGENS reais, nunca uma correspondência item-a-item inventada."""
    steps = task.steps
    return {
        "plan_items": len(task.plan),
        "steps_total": len(steps),
        "steps_done": sum(1 for s in steps if s.status.value == "DONE"),
        "steps_failed_unrecovered": sum(1 for s in steps if s.ok is False and s.status.value == "FAILED"),
        "blocked": task.pending_confirmation is not None,
    }


def record_replan(task, *, reason: str) -> None:
    """Missão M10 Fase 12: torna visível que uma ronda de reparação/
    replaneamento ocorreu — NÃO decide nem executa nada (isso continua em
    AgentRuntime._self_review() e agent/team.py::_round_deliberation(), que já
    preservam trabalho concluído/evidência válida por desenho, nunca reiniciam
    do zero). Só regista, para observabilidade e para o quality gate saber que
    o resultado final passou por pelo menos uma correcção."""
    st = state(task)
    st["recovery_actions"].append({"reason": reason[:200], "ts": time.time()})
    st["last_updated"] = time.time()


def update_phase(task, phase: str, *, next_action: str = "") -> None:
    st = state(task)
    st["current_phase"] = phase
    if next_action:
        st["next_action"] = next_action
    st["last_updated"] = time.time()


def sync_completion_from_task(task) -> None:
    """Missão M10 Fase 15 (versão mínima): traduz TaskState + veredicto de
    validate() para completion_state — nunca decide por si, só espelha a
    decisão já tomada em runtime.py/validation.py (sem segundo gate).

    O downgrade CONFLICTING/UNCERTAIN só se aplica quando completion_state
    partiu de COMPLETE (verdict PASS/EXECUTED) — para PARTIAL/FAILED não há
    "COMPLETE em silêncio" a mascarar, por isso completion_state fica como
    está. `uncertainty` (abaixo, incondicional) continua a reflectir
    CONFLICTING correctamente em qualquer veredicto."""
    from .contracts import TaskState
    st = state(task)
    verdict = (task.validation or {}).get("verdict", "")
    if task.status == TaskState.COMPLETED:
        # M35: esta função diz-se um espelho ("nunca decide por si"), mas
        # espelhava o veredicto da VALIDAÇÃO enquanto quem decide o estado
        # terminal passou a ser a VERIFICAÇÃO. O resultado era voltar a ter a
        # contradição que M35 existe para eliminar, só que por outra via:
        # medido na 4ª corrida do piloto, `completion_state=FAILED` com
        # `task.status=COMPLETED` no mesmo objecto, porque um check de nível
        # `execution` tinha falhado (verdict FAIL) enquanto os dois critérios
        # declarados estavam ambos VERIFIED. Espelha-se quem decidiu.
        from .verification import gate_completion
        g = gate_completion(task)
        if g is not None:
            st["completion_state"] = g["completion_state"]
            st["verification_reason"] = g["reason"]
        else:
            projectado = _VERDICT_TO_COMPLETION.get(verdict, "COMPLETE")
            # M36.1 (B1): um veredicto de validação NÃO é uma refutação do
            # objectivo. `validate()` verifica a execução; um FAIL de nível
            # `execution` diz que um passo correu mal, não que a obrigação
            # ficou provada falsa. Projectado aqui em cima de um COMPLETED já
            # escrito, produzia `status=COMPLETED` com `completion_state=
            # FAILED` no mesmo objecto — a contradição que este espelho existe
            # para não ter. Quem refuta de facto nunca chega aqui: a evidência
            # negativa directa (check de conteúdo falhado, fora de sonda) põe
            # a task em FAILED em `runtime.run()`, ANTES do estado terminal, e
            # um critério REFUTADO dá `completion_state=FAILED` pelo gate, no
            # ramo de cima. Sobra a ausência de prova, e ausência de prova
            # chama-se UNCERTAIN. A semântica de FAILED não muda, nem há
            # autoridade nova: há um verdict que deixa de decidir o que não
            # sabe.
            if projectado == "FAILED":
                projectado = "UNCERTAIN"
                st["verification_reason"] = (
                    "validação sem refutação do objectivo (verdict FAIL de "
                    "execução): ausência de prova, não fracasso")
            st["completion_state"] = projectado
        # Nunca COMPLETE em silêncio com ambiguidade por resolver.
        #
        # M36.1 (C1): o downgrade por CONFLITO saiu daqui. A regra — conflito
        # de equipa OPEN ou claim epistémica CONFLICTING nunca dão COMPLETE em
        # silêncio — mantém-se inteira, mas passou a ser lida por
        # `verification._conflito_por_resolver`, DENTRO de `gate_completion()`,
        # isto é, no ponto onde o estado terminal se decide. Aplicada aqui, ela
        # chegava tarde: `_estado_terminal` já tinha escrito COMPLETED e este
        # bloco punha CONFLICTING ao lado, no mesmo objecto — a contradição que
        # M35 fechou para a verificação, ainda aberta para os conflitos.
        #
        # A não-contradição passa a ser ESTRUTURAL, não uma coincidência: quem
        # decidiu COMPLETED foi o mesmo `gate_completion()` que este ramo
        # espelha, e ele é uma função determinística do estado. Um COMPLETED
        # escrito sem passar pelo gate é um erro desse writer, não algo que
        # este espelho deva mascarar — por isso não há guarda aqui.
        #
        # `open_questions` fica: uma pergunta em aberto não é refutação nem
        # conflito, UNCERTAIN não contradiz COMPLETED, e a fronteira entre
        # "pedido ambíguo" e "obrigação por provar" é matéria do contrato de
        # conclusão, não deste espelho.
        if st["completion_state"] == "COMPLETE" and st.get("open_questions"):
            st["completion_state"] = "UNCERTAIN"
        # missão M29: até aqui, `success_criteria` eram texto LISTADO e nunca
        # verificado — um veredicto EXECUTED, cujas próprias limitations dizem
        # "conteúdo NÃO verificado independentemente", chegava a COMPLETE com
        # o critério declarado por provar. Se M29 correu nesta task, quem
        # decide COMPLETE é a verificação dos critérios, não o facto de os
        # passos terem corrido. Sem estado de verificação, nada muda.
        if st["completion_state"] == "COMPLETE":
            from .verification import verification_completion
            v = verification_completion(task)
            if v is not None and v["completion_state"] != "COMPLETE":
                st["completion_state"] = v["completion_state"]
                st["verification_reason"] = v["reason"]
    elif task.status == TaskState.INCOMPLETE:
        # M35: espelha o que a verificação sustenta, sem o promover nem o
        # despromover. `verification_completion()` já distingue PARTIAL de
        # UNCERTAIN de CONFLICTING; achatar tudo para um só rótulo aqui
        # perdia exactamente a informação que INCOMPLETE existe para guardar.
        #
        # M35.2: espelha o GATE, não a agregação de todos os critérios. Quem
        # pôs a task em INCOMPLETE foi o gate, e ele sabe de uma coisa que
        # `verification_completion` desconhece: requisitos declarados sem via
        # de prova. Sem isto, uma task bloqueada por um requisito por cobrir
        # gravava `completion_state="COMPLETE"` com `status=INCOMPLETE` — dois
        # campos do mesmo objecto a dizer o contrário um do outro.
        from .verification import gate_completion, verification_completion
        v = gate_completion(task) or verification_completion(task)
        st["completion_state"] = v["completion_state"] if v else "UNCERTAIN"
        if v:
            st["verification_reason"] = v["reason"]
    elif task.status == TaskState.FAILED:
        # W5: worker perdido é desfecho DESCONHECIDO, não refutação do objectivo.
        if task.worker_lost():
            st["completion_state"] = "UNCERTAIN"
            st["verification_reason"] = "worker perdido: desfecho da execução desconhecido"
        else:
            st["completion_state"] = "FAILED"
    elif task.status in (TaskState.WAITING_CONFIRMATION, TaskState.PAUSED):
        st["completion_state"] = "BLOCKED"
    elif task.status == TaskState.CANCELLED:
        st["completion_state"] = "BLOCKED"
    else:
        st["completion_state"] = "IN_PROGRESS"
    st["uncertainty"] = assess_uncertainty(task)
    st["last_updated"] = time.time()


def recall_memory(task, memory_store, *, query: str = "") -> list[dict]:
    """M14 Fase 20: "o que já sabemos?" sem chamada LLM — consulta
    directamente a MESMA agent/memory.py::MemoryStore do runtime, scoped ao
    projecto da task (nunca outro projecto). `query` por omissão é o pedido
    actual. Cada entrada inclui `freshness` (agent/memory.py::freshness()),
    para o Executive/CLI distinguirem "ainda válido" de "provavelmente
    desactualizado" sem reimplementar a lógica de expiração."""
    if memory_store is None:
        return []
    project_id = getattr(task, "project", "") or ""
    if not project_id:
        return []
    from .memory import freshness as _freshness
    try:
        chunks = memory_store.search(query or task.request, project_id=project_id)
    except Exception:
        return []
    out = []
    for c in chunks:
        prov = c.provenance()
        # search() só devolve status=ACTIVE (agent/memory.py::MemoryStore.search()
        # já filtra), por isso mem_status vazio (RAG/documentos, sem este
        # conceito) é tratado como ACTIVE para efeitos de freshness — nunca
        # como STALE por omissão de um campo que não se aplica.
        pl = {"created_at": c.created_at, "expires_at": c.expires_at,
             "valid_from": c.valid_from, "valid_until": c.valid_until,
             "status": prov.get("mem_status") or "ACTIVE"}
        out.append({"content": c.text, "confidence": prov.get("confidence", ""),
                   "freshness": _freshness(pl), "provenance": prov})
    return out


def known_procedure_for(task, skill_registry, *, route=None) -> Optional[dict]:
    """M15 Fase 23: "já tenho um procedimento validado para isto?" — consulta
    directamente a colecção `ai_skills` (agent/skill_governance.py::
    recommend_skill), nunca o transcript histórico inteiro. Só devolve
    skills ACTIVE (já com pelo menos uma reutilização validada, Fase 5);
    CANDIDATE fica de fora — ainda não é conhecimento suficientemente
    estabelecido para o Executive o apresentar como "procedimento conhecido"."""
    if skill_registry is None:
        return None
    from .skill_governance import recommend_skill
    from .routing import route as _route_fn
    r = route or _route_fn(task.request)
    return recommend_skill(task, skill_registry, route=r)

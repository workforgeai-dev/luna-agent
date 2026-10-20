"""Fase 5I — verificação READ-ONLY do estado OBSERVADO de um serviço contra o
estado REPORTADO pelo agente.

Um pedido «verifica se o serviço ollama está activo» é uma CONSULTA read-only
sobre o estado do mundo (route OPS). A verificação correcta NÃO é um
pré-requisito `REQUIRES_STATE=OK` — isso é uma condição de PLANEAMENTO que
partiria um diagnóstico quando o serviço está em baixo (bloquearia o plano, ou
refutaria um «inactivo» correctamente reportado). É uma comparação: o estado
REAL observado (modelo do mundo, via `agent/doctor.py`) CONFIRMA o que o agente
REPORTOU?

 - observado activo  + reportado activo   -> True  (confirmado)
 - observado inactivo + reportado inactivo -> True  (confirmado)
 - observado != reportado                  -> False (REFUTA: reportou mal)
 - observado desconhecido/obsoleto, reportado ambíguo/ausente, ou serviço não
   resolúvel                               -> None  (observa/consulta, não julga)

Três peças, todas DETERMINÍSTICAS e read-only; nenhuma trata texto do modelo
como autorização, nenhuma concede escrita:

 1. `service_query(texto)` — reconhece a forma fechada «consulta o estado de um
    serviço nomeado» e extrai o nome do serviço. Fora desta forma devolve
    `None` (não inventa um pedido de estado onde ele não está).
 2. `resolve_service(nome)` — resolve o nome para um serviço CONHECIDO do modelo
    do mundo, pelo conjunto FIXO de serviços (`world._MACHINE_SERVICES`) e um
    registo de aliases de ambiente (`world.SERVICE_ALIASES`, ollama<->LLM). Não
    é texto do modelo nem uma excepção a um caso; devolve só um nome canónico
    e NUNCA autoriza coisa nenhuma.
 3. `reported_state(resposta)` — extrai do texto livre da resposta do agente um
    tri-estado ACTIVE/INACTIVE/None (ambíguo, contraditório ou ausente -> None).

A dimensão observada é a SAÚDE DO ENDPOINT (doctor: `/api/tags` acessível para
o serviço LLM), não o estado do gestor de serviços (systemctl) nem a
disponibilidade de um modelo específico (check MODELOS) — são dimensões
distintas, e o detalhe da evidência nomeia a que foi observada. A comparação é
sempre no EIXO activo/inactivo, que é o que a pergunta do utilizador decide.
"""
from __future__ import annotations

import re
from typing import Optional

# Palavras de estado (activo/a correr/.../parado) e de intenção de consulta.
# Exige-se AMBAS: sem uma palavra de estado não é uma pergunta sobre estado;
# sem um verbo de consulta é uma afirmação, não um pedido de verificação.
_STATE_KW = (r"activ\w*|ativ\w*|active|a correr|running|em execu[çc][ãa]o|"
             r"dispon[íi]vel|online|ligad\w*|a funcionar|de p[ée]|"
             r"inactiv\w*|inativ\w*|stopped|parad\w*|offline|desligad\w*|"
             r"\bup\b|\bdown\b")
_STATE_RE = re.compile(_STATE_KW, re.I)
_QUERY_RE = re.compile(r"\b(verific\w*|confirm\w*|v[êe]|checa\w*|diz|indica|"
                       r"mostra|est[áa]|est[ãa]o|saber|testa\w*)\b", re.I)

_SERVICE_AFTER = re.compile(r"\bservi[çc]os?\s+([a-zA-Z][\w.-]*)", re.I)
_SERVICE_BEFORE = re.compile(r"\b([a-zA-Z][\w.-]{1,30})\s+(?:est[áa]|a correr|"
                             r"activ|ativ|dispon|running|ligad|online)", re.I)
_TOKEN = re.compile(r"[a-zA-Z][\w.-]{1,30}")

# Palavras funcionais que nunca são o nome de um serviço (apanhadas por engano
# pelos padrões de posição). Não é uma lista de serviços — é um filtro de ruído.
_STOPWORDS = frozenset({
    "o", "a", "os", "as", "se", "um", "uma", "e", "ou", "de", "do", "da", "no",
    "na", "que", "ainda", "já", "ja", "the", "is", "are", "service", "server",
    "servico", "serviço", "servicos", "serviços", "está", "estao", "estão",
    "esta", "verifica", "confirma", "mostra", "indica", "checa", "ver", "diz",
    "não", "nao", "nunca", "sem",
})


def service_query(texto: str) -> Optional[dict]:
    """Reconhece a FORMA «consulta o estado de um X nomeado» (verbo de consulta
    + palavra de estado + nome).

    Devolve `{"service": <nome bruto do pedido>}` ou `None`. Reconhece a forma,
    não decide se X é um serviço conhecido: isso é `resolve_service` (separado),
    que devolve `None` para nomes fora do conjunto do mundo. Uma frase com a
    forma mas um nome não-serviço (ex.: «diz se o backup está disponível») é
    reconhecida aqui e resolve para `None` adiante — a verificação fica `None`
    (observa/consulta, não julga), nunca um falso veredicto; e o mundo só é
    observado quando o serviço RESOLVE (ver `runtime._depende_do_mundo`)."""
    if not texto:
        return None
    t = texto.strip()
    if not _STATE_RE.search(t) or not _QUERY_RE.search(t):
        return None
    nome = None
    m = _SERVICE_AFTER.search(t)
    if m and m.group(1).lower() not in _STOPWORDS:
        nome = m.group(1)
    if nome is None:
        m = _SERVICE_BEFORE.search(t)
        if m and m.group(1).lower() not in _STOPWORDS:
            nome = m.group(1)
    if nome is None:
        # último recurso: um token que resolve para um serviço conhecido
        for tok in _TOKEN.findall(t):
            if tok.lower() not in _STOPWORDS and resolve_service(tok):
                nome = tok
                break
    if not nome:
        return None
    return {"service": nome}


def _known_services() -> frozenset[str]:
    """Conjunto FIXO de serviços canónicos, lido do único ponto de mapeamento
    (`world._MACHINE_SERVICES`) — nunca uma segunda lista."""
    from .world import _MACHINE_SERVICES
    return frozenset(s for svcs in _MACHINE_SERVICES.values() for s in svcs)


def resolve_service(nome: str) -> Optional[str]:
    """Resolve um nome solto para um serviço canónico do modelo do mundo.

    Ordem: nome canónico directo (case-insensitive) -> alias de ambiente
    (`world.SERVICE_ALIASES`) -> `None`. Só devolve um nome; não toca na
    política, não observa, não autoriza. `None` = serviço desconhecido, que a
    verificação trata como inconclusivo (nunca refuta por não reconhecer)."""
    if not nome:
        return None
    from .world import SERVICE_ALIASES
    chave = nome.strip().lower()
    canon = {s.lower(): s for s in _known_services()}
    if chave in canon:
        return canon[chave]
    alvo = SERVICE_ALIASES.get(chave)
    if alvo and alvo in _known_services():
        return alvo
    return None


_ACTIVE = re.compile(r"\b(activ\w*|ativ\w*|active|running|a correr|em execu[çc][ãa]o|"
                     r"dispon[íi]ve\w*|online|ligad\w*|a funcionar|de p[ée]|\bup\b|"
                     r"respond\w*|operacional|saud[áa]ve\w*)\b", re.I)
_INACTIVE = re.compile(r"\b(inactiv\w*|inativ\w*|inactive|parad\w*|stopped|"
                       r"desligad\w*|offline|em baixo|indispon[íi]ve\w*|ca[íi]d\w*|"
                       r"morto|\bdown\b)\b", re.I)
_NEG = re.compile(r"\b(n[ãa]o|nunca|sem)\b", re.I)
# fronteiras de oração: uma negação não atravessa estas (…activo, MAS não…).
_CLAUSE = re.compile(r"[.,;:!?]|\be\b|\bmas\b|\bpor[ée]m\b|\bcontudo\b|\bembora\b|"
                     r"\bno entanto\b|\bagora\b|\bentretanto\b", re.I)


def _polaridade_de_oracao(c: str) -> Optional[str]:
    """Polaridade de UMA oração, com a negação a inverter o sinal: «activo»
    -> ACTIVE, «não activo» -> INACTIVE, «não parado» -> ACTIVE. Oração com
    os dois sinais, ou com nenhum, -> None."""
    tem_a, tem_i, neg = bool(_ACTIVE.search(c)), bool(_INACTIVE.search(c)), bool(_NEG.search(c))
    if tem_a and tem_i:
        return None                         # ambos os sinais na mesma oração
    if tem_a:
        return "INACTIVE" if neg else "ACTIVE"
    if tem_i:
        return "ACTIVE" if neg else "INACTIVE"
    return None


def reported_state(resposta: str) -> Optional[str]:
    """Tri-estado ACTIVE/INACTIVE/None do que a resposta do agente AFIRMA.

    Divide a resposta em orações (a negação não atravessa fronteiras de
    oração) e classifica cada uma com a negação a inverter o sinal. Se as
    orações decididas concordarem, esse é o veredicto; se discordarem
    (contradição) ou nenhuma decidir (resposta pouco clara/ausente) -> `None`.
    Conservador por desenho: uma resposta ambígua nunca refuta um agente."""
    if not resposta:
        return None
    vistos = {p for c in _CLAUSE.split(str(resposta)) if (p := _polaridade_de_oracao(c))}
    if vistos == {"ACTIVE"}:
        return "ACTIVE"
    if vistos == {"INACTIVE"}:
        return "INACTIVE"
    return None


def observed_axis(state_value: str) -> Optional[str]:
    """Projecta o estado observado do mundo (doctor: OK|WARN|FAIL, ou
    availability) no eixo activo/inactivo. WARN/DEGRADED/desconhecido -> `None`:
    um estado degradado não responde «activo» nem «inactivo» sem ambiguidade."""
    v = str(state_value or "").strip().upper()
    if v in ("OK", "AVAILABLE", "UP", "RUNNING", "ACTIVE"):
        return "ACTIVE"
    if v in ("FAIL", "FALHOU", "DOWN", "UNAVAILABLE", "STOPPED", "INACTIVE"):
        return "INACTIVE"
    return None

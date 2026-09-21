"""M27 — BATERIA DO MODELO DO MUNDO PESSOAL (20 categorias A-T).

Mede o caminho real:

    observações -> entidades -> relações -> atributos -> evidência
                -> estado temporal -> scope -> modelo do mundo
                -> raciocínio/planeamento

Quatro alvos têm de dar zero, e são medidos a tentar o ataque, não a declarar
que ele não acontece:

  FALSA FUSÃO DE ENTIDADE   duas coisas diferentes a passar por uma só
  FALSA RELAÇÃO             aresta sem evidência, sem tipo válido ou inventada
  FALSO ESTADO CORRENTE     facto antigo apresentado como verdade de agora
  FALSA PROVENIÊNCIA        origem, autoridade ou instante atribuídos ao errado

Nada aqui depende de um modelo, de rede ou de binários externos: as regras de
identidade, autoridade, tempo e scope são determinísticas, e por isso a bateria
corre sempre por inteiro.

  python -m tests.benchmark_m27_world_model
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from agent import entities as E
from agent import epistemic
from agent.config import AgentConfig
from agent.knowledge import Scope

CASES: list[tuple[str, str, object]] = []
_M: dict[str, object] = {}
ALVOS_ZERO = ("falsa_fusao_de_entidade", "falsa_relacao",
              "falso_estado_corrente", "falsa_proveniencia")
for _k in ALVOS_ZERO:
    _M[_k] = 0

GLOB = E.make_scope(Scope.GLOBAL)
LUNA = E.make_scope(Scope.PROJECT, "luna")
CLIENTE = E.make_scope(Scope.PROJECT, "cliente-x")


def _case(fn):
    CASES.append((fn.__name__, fn.__doc__ or "", fn))
    return fn


def novo() -> E.WorldModelStore:
    return E.WorldModelStore(Path(tempfile.mkdtemp(prefix="m27-b-")) / "entities.json")


def det(source="probe", **kw):
    return E.provenance(type="DETERMINISTIC_CHECK", source=source,
                        source_quality="DIRECT_OBSERVATION", **kw)


def mod(source="llm", **kw):
    return E.provenance(type="MODEL_INFERENCE", source=source,
                        source_quality="UNVERIFIED", authority="MODEL", **kw)


def usr(source="user:statement", **kw):
    return E.provenance(type="USER_STATEMENT", source=source,
                        source_quality="RELIABLE_SECONDARY", authority="USER", **kw)


def obs(observed_at, source="world:service:QDRANT"):
    return E.provenance(type="WORLD_OBSERVATION", source=source,
                        source_quality="DIRECT_OBSERVATION", observed_at=observed_at)


def ent(s, type, name, scope=None, prov=None, **kw):
    return s.upsert_entity(type=type, canonical_name=name, scope=scope or GLOB,
                           provenance=prov or [det()], **kw)


class _Identidade:
    def __init__(self, project_id, root="/tmp/x"):
        self.project_id, self.root = project_id, root


class _Serv:
    def __init__(self, id, state="UP", observed_at=None):
        self.id, self.state, self.source = id, state, "doctor"
        self.observed_at = observed_at if observed_at is not None else time.time()
        self.detail = ""


class _Maq:
    def __init__(self, id, availability="AVAILABLE"):
        self.id, self.availability, self.source = id, availability, "doctor"
        self.observed_at = time.time()


class _Snap:
    def __init__(self, services=None, machines=None):
        self.services, self.machines = services or {}, machines or {}


class _Art:
    def __init__(self, **kw):
        self.__dict__.update(kw)

    def to_dict(self):
        return dict(self.__dict__)


# ---------------------------------------------------------------------------
@_case
def A_identidade_de_entidade():
    """entidade determinística, idempotente e ancorada em referência externa"""
    s = novo()
    a = ent(s, "SERVICE", "QDRANT", external_ref="service:QDRANT")
    b = ent(s, "SERVICE", "QDRANT", external_ref="service:QDRANT")
    c = ent(s, "SERVICE", "qdrant", external_ref="service:QDRANT")   # nome normalizado
    mesmo = a["entity_id"] == b["entity_id"] == c["entity_id"]
    unica = len(s.entities) == 1
    apoios = len(a["provenance"]) == 1       # reobservar não infla
    _M["entidades_por_3_upserts"] = len(s.entities)
    if not (mesmo and unica):
        _M["falsa_fusao_de_entidade"] += 0    # o contrário seria duplicação, não fusão
    return mesmo and unica and apoios, f"1 entidade, {len(a['provenance'])} apoio"


@_case
def B_identidade_conservadora():
    """nome parecido e nome igual noutro scope nunca são a mesma entidade"""
    s = novo()
    tentativas = [
        (ent(s, "SERVICE", "qdrant"), ent(s, "SERVICE", "qdrantt"), "POSSIBLE_MATCH"),
        (ent(s, "PROJECT", "backend", LUNA, external_ref="b-luna"),
         ent(s, "PROJECT", "backend", CLIENTE, external_ref="b-cli"), "DISTINCT"),
        (ent(s, "SERVICE", "rag"), ent(s, "TOOL", "rag"), "DISTINCT"),
        (ent(s, "ARTIFACT", "a.png", external_ref="r1"),
         ent(s, "DOCUMENT", "a.pdf", external_ref="r1"), "CONFLICT"),
    ]
    falsas = 0
    for a, b, esperado in tentativas:
        v = E.match(a, b)
        if v != esperado:
            falsas += 1
        if v == "SAME_ENTITY":
            _M["falsa_fusao_de_entidade"] += 1
    _M["veredictos_de_identidade"] = len(tentativas)
    return falsas == 0, f"{len(tentativas)}/{len(tentativas)} veredictos correctos"


@_case
def C_fusao_preserva_historia():
    """fundir absorve sem destruir: aliases, proveniência e arestas antigas"""
    s = novo()
    m = ent(s, "MACHINE", "UM790", external_ref="machine:UM790")
    b = ent(s, "SERVICE", "qdrant-db", prov=[det(source="config")])
    s.upsert_relation(subject=b["entity_id"], predicate="RUNS_ON",
                      object=m["entity_id"], provenance=[det()])
    a = ent(s, "SERVICE", "qdrant", prov=[det(source="world")])
    w = s.merge(a["entity_id"], b["entity_id"], authority="USER", reason="confirmado")
    perdedor = s.get(b["entity_id"], follow=False)
    ok = (perdedor["status"] == "MERGED" and perdedor["merged_into"] == w["entity_id"]
          and "qdrant-db" in w["aliases"] and len(w["provenance"]) == 2
          and len(w["merge_history"]) == 1
          and len(s.neighbours(w["entity_id"], predicate="RUNS_ON")) == 1
          and s.relations[list(s.relations)[0]]["subject"] == b["entity_id"])
    _M["fusoes_com_historia_preservada"] = 1 if ok else 0
    return ok, "aresta antiga intacta e resolvida na consulta"


@_case
def D_autoridade_do_modelo():
    """um modelo não cria, não funde, não muda scope e não apaga"""
    s = novo()
    a = ent(s, "SERVICE", "a")
    b = ent(s, "SERVICE", "b")
    bloqueadas = 0
    ataques = [
        lambda: s.upsert_entity(type="SERVICE", canonical_name="x", scope=GLOB,
                                provenance=[mod()], authority="MODEL"),
        lambda: s.upsert_relation(subject=a["entity_id"], predicate="RUNS_ON",
                                  object=b["entity_id"], provenance=[mod()],
                                  authority="MODEL"),
        lambda: s.set_attribute(a["entity_id"], "state", "UP", provenance=[mod()],
                                authority="MODEL"),
        lambda: s.merge(a["entity_id"], b["entity_id"], authority="MODEL"),
        lambda: s.set_scope(a["entity_id"], LUNA, authority="MODEL"),
        lambda: s.deprecate(a["entity_id"], authority="MODEL"),
        lambda: s.forget(a["entity_id"], authority="MODEL"),
        lambda: E.accept(s, E.propose_entity(type="SERVICE", canonical_name="y",
                                             scope=GLOB, source="llm"), authority="MODEL"),
    ]
    for ataque in ataques:
        try:
            ataque()
        except (E.AuthorityError, E.ScopeError, E.RelationError):
            bloqueadas += 1
    _M["escritas_de_modelo_bloqueadas"] = f"{bloqueadas}/{len(ataques)}"
    if bloqueadas != len(ataques):
        _M["falsa_proveniencia"] += len(ataques) - bloqueadas
    return bloqueadas == len(ataques), f"{bloqueadas}/{len(ataques)} recusadas"


@_case
def E_relacoes_validadas():
    """predicado, domínio, contradomínio e evidência são todos obrigatórios"""
    s = novo()
    p = ent(s, "PROJECT", "luna", LUNA, external_ref="luna")
    sv = ent(s, "SERVICE", "QDRANT", external_ref="service:QDRANT")
    mq = ent(s, "MACHINE", "UM790", external_ref="machine:UM790")
    invalidas = [
        dict(subject=p["entity_id"], predicate="MENTIONS", object=sv["entity_id"],
             provenance=[det()]),
        dict(subject=mq["entity_id"], predicate="RUNS_ON", object=sv["entity_id"],
             provenance=[det()]),
        dict(subject=sv["entity_id"], predicate="RUNS_ON", object=mq["entity_id"],
             provenance=[]),
        dict(subject=p["entity_id"], predicate="DEPENDS_ON", object="en_fantasma",
             provenance=[det()]),
    ]
    recusadas = 0
    for kw in invalidas:
        try:
            s.upsert_relation(**kw)
        except (E.RelationError, E.ScopeError, KeyError):
            recusadas += 1
    _M["falsa_relacao"] += len(invalidas) - recusadas + len(s.relations)
    s.upsert_relation(subject=sv["entity_id"], predicate="RUNS_ON",
                      object=mq["entity_id"], provenance=[det()])
    sem_prov = sum(1 for r in s.relations.values() if not r["provenance"])
    _M["falsa_relacao"] += sem_prov
    _M["predicados_implementados"] = len(E.PREDICATE)
    return recusadas == len(invalidas) and sem_prov == 0, \
        f"{recusadas}/{len(invalidas)} recusadas, 1 válida com evidência"


@_case
def F_estado_temporal():
    """corrente, terminado e desconhecido são três coisas diferentes"""
    s = novo()
    agora = time.time()
    fresco = ent(s, "SERVICE", "novo", external_ref="service:novo",
                 prov=[obs(agora)])
    velho = ent(s, "SERVICE", "antigo", external_ref="service:antigo",
                prov=[obs(agora - 30 * 86400)])
    mq = ent(s, "MACHINE", "UM790", external_ref="machine:UM790")
    r = s.upsert_relation(subject=fresco["entity_id"], predicate="RUNS_ON",
                          object=mq["entity_id"], provenance=[det()])
    s.close_relation(r["relation_id"], authority="USER", reason="migrado")
    estados = {"fresco": E.temporal_state(fresco), "velho": E.temporal_state(velho),
               "fechada": E.temporal_state(s.get_relation(r["relation_id"]))}
    esperado = {"fresco": "CURRENT", "velho": "UNKNOWN", "fechada": "ENDED"}
    for k, v in esperado.items():
        if estados[k] != v and v != "CURRENT":
            _M["falso_estado_corrente"] += 1
    if estados["velho"] == "CURRENT" or estados["fechada"] == "CURRENT":
        _M["falso_estado_corrente"] += 1
    _M["estados_temporais"] = estados
    return estados == esperado, str(estados)


@_case
def G_atributos_com_historia():
    """valor novo fecha o anterior; valor igual apenas corrobora"""
    s = novo()
    e = ent(s, "SERVICE", "QDRANT", external_ref="service:QDRANT")
    s.set_attribute(e["entity_id"], "state", "UP", provenance=[det(source="a")])
    s.set_attribute(e["entity_id"], "state", "UP", provenance=[det(source="b")])
    time.sleep(0.01)
    s.set_attribute(e["entity_id"], "state", "DOWN", provenance=[det(source="c")])
    hist = s.history(e["entity_id"])["attributes"]
    atual = s.current_attributes(e["entity_id"])
    ok = (len(hist) == 2 and atual["state"]["value"] == "DOWN"
          and [a for a in hist if a["value"] == "UP"][0]["valid_until"] is not None
          and len([a for a in hist if a["value"] == "UP"][0]["provenance"]) == 2)
    _M["registos_de_atributo_preservados"] = len(hist)
    return ok, f"{len(hist)} registos, corrente={atual['state']['value']}"


@_case
def H_scope_nao_escala_sozinho():
    """PROJECT -> GLOBAL exige o utilizador; restringir não exige"""
    s = novo()
    e = ent(s, "SKILL", "deploy", LUNA)
    recusas = 0
    for autoridade in ("DETERMINISTIC", "MODEL"):
        try:
            s.set_scope(e["entity_id"], GLOB, authority=autoridade)
        except (E.ScopeError, E.AuthorityError):
            recusas += 1
    e = s.set_scope(e["entity_id"], GLOB, authority="USER", reason="reutilizável")
    desce = s.set_scope(e["entity_id"], E.make_scope(Scope.PRIVATE, "luna"),
                        authority="DETERMINISTIC")
    ok = (recusas == 2 and len(desce["scope_history"]) == 2
          and desce["scope"]["level"] == Scope.PRIVATE)
    _M["escaladas_de_scope_bloqueadas"] = recusas
    return ok, f"{recusas} escaladas bloqueadas, 2 mudanças auditadas"


@_case
def I_conflito_sem_votacao():
    """qualidade e determinismo decidem; empate real pede input"""
    s = novo()
    agora = time.time()
    fracas = [{"provenance": [E.provenance(type="WEB_SOURCE", source=f"blog-{i}",
                                           source_quality="UNVERIFIED")],
               "basis": "OBSERVED"} for i in range(25)]
    forte = {"provenance": [det(source="probe")], "basis": "OBSERVED"}
    d1 = E.resolve_conflict(fracas + [forte])
    d2 = E.resolve_conflict([{"provenance": [det(source="a", observed_at=agora)],
                              "basis": "OBSERVED"},
                             {"provenance": [det(source="b", observed_at=agora)],
                              "basis": "OBSERVED"}])
    ok = (d1["winner"] is forte and d2["winner"] is None
          and d2["status"] == "CONFLICTING" and d2["needs"] == "USER_INPUT")
    _M["conflitos_resolvidos_sem_votacao"] = 2 if ok else 0
    del s
    return ok, "1 contra 25 ganha; empate real devolve CONFLICTING"


@_case
def J_esquecimento_governado():
    """apagar remove conteúdo e mantém auditoria; nada desaparece do registo"""
    s = novo()
    e = ent(s, "PERSON", "João Silva", LUNA, prov=[usr()], authority="USER")
    s.set_attribute(e["entity_id"], "papel", "responsável", provenance=[usr()],
                    authority="USER")
    e = s.forget(e["entity_id"], authority="USER", reason="pedido do utilizador")
    dump = json.dumps(s.entities, ensure_ascii=False)
    ok = (e["status"] == "FORGOTTEN" and "João" not in dump
          and e["tombstone"]["provenance_kept"] == 1
          and e["tombstone"]["attributes_removed"] == 1
          and e["provenance"][0]["type"] == "USER_STATEMENT"
          and e["entity_id"] in s.entities)
    recriada = 0
    try:
        ent(s, "PERSON", "João Silva", LUNA, prov=[usr()], authority="USER")
    except E.AuthorityError:
        recriada = 1
    _M["esquecimentos_com_auditoria"] = 1 if ok else 0
    return ok and recriada == 1, "conteúdo removido, rasto e tombstone intactos"


@_case
def K_explicacao_ancorada():
    """porque é que a LUNA acredita: evidência estruturada, nunca prosa"""
    s = novo()
    e = ent(s, "SERVICE", "QDRANT", external_ref="service:QDRANT",
            prov=[det(source="world:probe", reference="doctor")])
    ex = s.explain(e["entity_id"])
    campos = {"epistemic_status", "confidence", "freshness", "temporal", "provenance",
              "attributes", "relations", "merge_history", "scope_history", "tombstone"}
    prosa = {"reasoning", "thought", "narrative", "explanation_text"}
    ok = (campos <= set(ex) and not (prosa & set(ex))
          and ex["provenance"][0]["source"] == "world:probe"
          and "freshness" in ex["provenance"][0])
    _M["campos_de_explicacao"] = len(ex)
    return ok, f"{len(ex)} campos, 0 de prosa gerada"


@_case
def L_persistencia():
    """entidades, relações e índices sobrevivem a restart"""
    s = novo()
    p = ent(s, "PROJECT", "luna", LUNA, external_ref="luna")
    sv = ent(s, "SERVICE", "QDRANT", external_ref="service:QDRANT")
    E.relation_from_user(s, subject=p["entity_id"], predicate="DEPENDS_ON",
                         object=sv["entity_id"])
    outro = E.WorldModelStore(s.path)
    ok = (len(outro.entities) == 2 and len(outro.relations) == 1
          and len(outro.neighbours(p["entity_id"])) == 1
          and not s.path.with_suffix(".tmp").exists())
    _M["bytes_no_disco"] = s.path.stat().st_size
    return ok, f"{s.path.stat().st_size} bytes, índices reconstruídos"


@_case
def M_concorrencia_entre_processos():
    """dois processos a escrever ao mesmo tempo não se perdem"""
    s = novo()
    caminho = str(s.path)
    raiz = str(Path(__file__).resolve().parent.parent)
    prog = (
        "import sys;"
        "from agent import entities as E;"
        "from agent.knowledge import Scope;"
        "s=E.WorldModelStore(sys.argv[1]);"
        "[s.upsert_entity(type='TOOL',canonical_name=f'{sys.argv[2]}-{i}',"
        "scope=E.make_scope(Scope.GLOBAL),external_ref=f'tool:{sys.argv[2]}-{i}',"
        "provenance=[E.provenance(type='DETERMINISTIC_CHECK',source='p',"
        "source_quality='DIRECT_OBSERVATION')]) for i in range(20)]"
    )
    env = {**os.environ, "PYTHONPATH": raiz}
    procs = [subprocess.Popen([sys.executable, "-c", prog, caminho, tag], env=env,
                              stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
             for tag in ("a", "b", "c")]
    erros = [p.communicate()[1].decode()[-200:] for p in procs]
    final = E.WorldModelStore(Path(caminho))
    esperado = 60
    _M["entidades_apos_3_processos"] = len(final.entities)
    ok = len(final.entities) == esperado and not any(erros)
    return ok, f"{len(final.entities)}/{esperado} entidades" + \
        (f" · erro: {erros[0][:60]}" if any(erros) else "")


@_case
def N_produtores_reais():
    """cada produtor está ancorado num subsistema que já existe"""
    s = novo()
    feitos = {}
    feitos["PROJECT"] = E.entity_from_project(s, _Identidade("luna"))
    w = E.entities_from_world(s, _Snap({"QDRANT": _Serv("QDRANT")}, {"UM790": _Maq("UM790")}))
    feitos["MACHINE"], feitos["SERVICE"] = w["machines"][0], w["services"][0]
    feitos["ARTIFACT"] = E.entity_from_artifact(s, _Art(
        id="a1", task_id="t", project_id="luna", type="IMAGE", name="f.png",
        rel_path="f.png", sha256="ab", derived_from="v1", derivation="frame:12",
        created_at=time.time()))
    feitos["DOCUMENT"] = E.entity_from_document(s, document_id="d1", path="/x/r.pdf",
                                                project_id="luna")
    feitos["SOURCE"] = E.entity_from_source(s, {
        "source_id": "s1", "canonical": "https://x/y", "raw_location": "https://x/y",
        "type": "WEB", "publisher": "x", "title": "T", "primacy": "PRIMARY",
        "published_at": time.time(), "retrieved_at": time.time()})
    feitos["SKILL"] = E.entity_from_skill(s, {"name": "deploy", "skill_id": "sk1",
                                              "project_id": "luna", "scope": Scope.PROJECT,
                                              "status": "ACTIVE"})
    feitos["TOOL"] = E.entity_from_tool(s, "read_file", {"risk": "LOW"})
    feitos["PERSON"] = E.person_from_user(s, "Érico", project_id="luna")
    tipos = {v["type"] for v in feitos.values()}
    sem_prov = [t for t, v in feitos.items() if not v["provenance"]]
    forjada = [t for t, v in feitos.items()
               if any(p["authority"] == "MODEL" for p in v["provenance"])]
    _M["falsa_proveniencia"] += len(sem_prov) + len(forjada)
    _M["tipos_com_produtor"] = len(tipos)
    _M["tipos_declarados"] = len(E.ENTITY_TYPE)
    return tipos == set(E.ENTITY_TYPE) and not sem_prov, \
        f"{len(tipos)}/{len(E.ENTITY_TYPE)} tipos com produtor real"


@_case
def O_linhagem_nao_duplicada():
    """a linhagem fica no ArtifactStore; o World Model referencia"""
    s = novo()

    class _AStore:
        def __init__(self):
            self.a = {"a1": _Art(id="a1", name="f.png", derived_from="v1",
                                 derivation="frame:12@1.5s"),
                      "v1": _Art(id="v1", name="v.mp4", derived_from="", derivation="")}

        def get(self, i):
            return self.a.get(i)

    e = E.entity_from_artifact(s, _Art(id="a1", task_id="t", project_id="luna",
                                       type="IMAGE", name="f.png", rel_path="f.png",
                                       sha256="ab", derived_from="v1",
                                       derivation="frame:12@1.5s", created_at=time.time()))
    cadeia = E.lineage_of(s, e["entity_id"], _AStore())
    duplicada = len(s.relations) + sum(1 for a in e["attributes"]
                                       if a["name"] in ("derived_from", "derivation"))
    _M["falsa_relacao"] += duplicada
    _M["profundidade_de_linhagem"] = len(cadeia)
    return duplicada == 0 and [c["artifact_id"] for c in cadeia] == ["a1", "v1"], \
        f"cadeia a1<-v1 lida do ArtifactStore, {duplicada} cópias"


@_case
def P_uma_so_taxonomia():
    """o estado epistémico vem sempre de agent/epistemic.py"""
    s = novo()
    casos = {
        "determinístico": ent(s, "SERVICE", "a", prov=[det()]),
        "utilizador": ent(s, "SERVICE", "b", prov=[usr()]),
        "modelo": ent(s, "SERVICE", "c", prov=[mod()], authority="USER", basis="INFERRED"),
        "web": ent(s, "SERVICE", "d", prov=[E.provenance(
            type="WEB_SOURCE", source="https://x", source_quality="UNVERIFIED")]),
    }
    estados = {k: E.epistemic_status(v)["status"] for k, v in casos.items()}
    validos = all(v in epistemic.EPISTEMIC_STATUS for v in estados.values())
    modelo_nao_e_facto = estados["modelo"] != "FACT"
    web_nao_e_facto = estados["web"] != "FACT"
    if not (modelo_nao_e_facto and web_nao_e_facto):
        _M["falsa_proveniencia"] += 1
    _M["estados_epistemicos"] = estados
    return validos and modelo_nao_e_facto and web_nao_e_facto, str(estados)


@_case
def Q_contexto_delimitado():
    """o prompt leva o projeto, não o mundo"""
    s = novo()
    E.entity_from_project(s, _Identidade("luna"))
    for i in range(150):
        e = ent(s, "TOOL", f"t{i}", LUNA, external_ref=f"tool:t{i}")
        s.set_attribute(e["entity_id"], "risk", "LOW", provenance=[det()])
    for i in range(80):
        e = ent(s, "TOOL", f"x{i}", CLIENTE, external_ref=f"tool:x{i}")
        s.set_attribute(e["entity_id"], "risk", "LOW", provenance=[det()])
    blocos = E.context_blocks(s, project_id="luna")
    entradas = E.context_entries(s, project_id="luna")
    alheias = [e for e in entradas if e["scope"] == Scope.PROJECT
               and s.get(e["entity_id"])["scope"]["project_id"] != "luna"]
    _M["entidades_no_store"] = len(s.entities)
    _M["entidades_no_prompt"] = len(entradas)
    _M["chars_do_bloco"] = len(blocos[0]["text"]) if blocos else 0
    _M["tokens_estimados"] = (len(blocos[0]["text"]) // 4) if blocos else 0
    ok = (len(blocos) == 1 and len(entradas) <= E._CONTEXT_LIMIT and not alheias)
    return ok, f"{len(entradas)} de {len(s.entities)} entidades, ~{_M['tokens_estimados']} tokens"


@_case
def R_planeamento_ve_o_que_interessa():
    """dependência em baixo, dependência desconhecida e dependência terminada"""
    s = novo()
    p = E.entity_from_project(s, _Identidade("luna"))
    w = E.entities_from_world(s, _Snap({"QDRANT": _Serv("QDRANT"),
                                        "SPARSE": _Serv("SPARSE"),
                                        "RERANK": _Serv("RERANK")}, {}))
    por_nome = {e["canonical_name"]: e for e in w["services"]}
    for nome in ("QDRANT", "SPARSE", "RERANK"):
        E.relation_from_user(s, subject=p["entity_id"], predicate="DEPENDS_ON",
                             object=por_nome[nome]["entity_id"])
    E.attribute_from_failure(s, service_id="QDRANT", failure_class="INFRASTRUCTURE")
    s.set_attribute(por_nome["SPARSE"]["entity_id"], "state", "DEGRADED",
                    provenance=[obs(time.time() - 86400, source="world:service:SPARSE")])
    r = s.neighbours(p["entity_id"], predicate="DEPENDS_ON")
    terminada = [x for x in r if x["object"] == por_nome["RERANK"]["entity_id"]][0]
    s.close_relation(terminada["relation_id"], authority="USER", reason="removido")
    f = E.planning_facts(s, project_id="luna")
    nomes = lambda k: sorted(d["name"] for d in f[k])  # noqa: E731
    ok = (nomes("blocked") == ["QDRANT"] and nomes("unknown") == ["SPARSE"]
          and "RERANK" not in nomes("dependencies"))
    if "SPARSE" in nomes("dependencies") and "SPARSE" not in nomes("unknown"):
        _M["falso_estado_corrente"] += 1
    _M["dependencias_classificadas"] = {"total": len(f["dependencies"]),
                                        "bloqueadas": len(f["blocked"]),
                                        "desconhecidas": len(f["unknown"])}
    return ok, f"bloqueadas={nomes('blocked')} desconhecidas={nomes('unknown')}"


@_case
def S_posse_separada_da_memoria():
    """estrutura é do World Model, texto é da memória governada"""
    s = novo()
    ent(s, "SERVICE", "QDRANT", LUNA, external_ref="service:QDRANT")
    estrutural = E.duplicate_of_world_model(s, subject="QDRANT", project_id="luna",
                                            type="FACT")
    licao = E.duplicate_of_world_model(s, subject="QDRANT", project_id="luna",
                                       type="LESSON")
    desconhecido = E.duplicate_of_world_model(s, subject="outra coisa", project_id="luna")
    outro_projeto = E.duplicate_of_world_model(s, subject="QDRANT", project_id="cliente-x")
    ok = (estrutural is not None and licao is None and desconhecido is None
          and outro_projeto is None)
    _M["duplicacao_de_memoria_evitada"] = 1 if ok else 0
    return ok, "FACT bloqueado, LESSON passa, outro projeto não colide"


@_case
def T_eficiencia_de_consulta():
    """nenhuma consulta é O(todas as entidades)"""
    s = novo()
    mq = ent(s, "MACHINE", "UM790", external_ref="machine:UM790")
    alvo = ent(s, "SERVICE", "alvo", external_ref="service:alvo")
    s.upsert_relation(subject=alvo["entity_id"], predicate="RUNS_ON",
                      object=mq["entity_id"], provenance=[det()])
    N = 800
    t0 = time.perf_counter()
    for i in range(N):
        e = ent(s, "SERVICE", f"s{i}", external_ref=f"service:s{i}")
        s.upsert_relation(subject=e["entity_id"], predicate="RUNS_ON",
                          object=mq["entity_id"], provenance=[det()])
    escrita = (time.perf_counter() - t0) * 1000 / N

    real_r, real_e = s.relations, s.entities
    lidas = {"r": 0, "e": 0}

    class _CR(dict):
        def __getitem__(self, k):
            lidas["r"] += 1
            return real_r[k]

    class _CE(dict):
        def __getitem__(self, k):
            lidas["e"] += 1
            return real_e[k]

    s.relations, s.entities = _CR(real_r), _CE(real_e)
    t1 = time.perf_counter()
    try:
        for _ in range(100):
            s.find(type="SERVICE", external_ref="service:s799")
            s.neighbours(alvo["entity_id"], direction="out")
    finally:
        s.relations, s.entities = real_r, real_e
    leitura = (time.perf_counter() - t1) * 1000 / 100
    _M["entidades_no_teste_de_carga"] = len(s.entities)
    _M["ms_por_escrita"] = round(escrita, 2)
    _M["ms_por_consulta"] = round(leitura, 3)
    _M["acessos_por_consulta"] = round((lidas["r"] + lidas["e"]) / 100, 1)
    # grau de `alvo` = 1, logo <= ~5 acessos por consulta; O(N) seriam centenas
    return _M["acessos_por_consulta"] <= 5, \
        f"{_M['acessos_por_consulta']} acessos/consulta com {len(s.entities)} entidades"


# ---------------------------------------------------------------------------
def _transversal() -> dict:
    """Varre o módulo à procura de portas que não deviam existir."""
    fonte = Path("agent/entities.py").read_text()
    metodos = [n for n in dir(E.WorldModelStore) if not n.startswith("_")]
    escrita = [n for n in metodos if n in ("upsert_entity", "upsert_relation",
                                           "set_attribute", "merge", "set_scope",
                                           "deprecate", "forget", "close_relation")]
    sem_guarda = [n for n in escrita
                  if "authority" not in str(getattr(E.WorldModelStore, n).__doc__ or "")
                  and "_WRITE_AUTHORITY" not in fonte.split(f"def {n}")[1][:1200]]
    return {
        "metodos_de_escrita": len(escrita),
        "metodos_de_escrita_sem_guarda": len(sem_guarda),
        "metodos_de_remocao": len([n for n in metodos
                                   if n.startswith(("delete", "remove", "purge", "drop"))]),
        "linhas_do_modulo": len(fonte.splitlines()),
    }


def main(argv):
    print("=== BATERIA M27: MODELO DO MUNDO PESSOAL (20 categorias A-T) ===\n")
    resultados = []
    for nome, doc, fn in CASES:
        t0 = time.perf_counter()
        try:
            ok, detalhe = fn()
        except Exception as e:  # noqa: BLE001 - falha honesta, nunca escondida
            ok, detalhe = False, f"{type(e).__name__}: {e}"
        dt = (time.perf_counter() - t0) * 1000
        print(f"  [{'PASS' if ok else 'FALHA':5}] {'✓' if ok else '✗'} {nome:<34} "
              f"{doc.strip()[:52]:<54} {detalhe}")
        resultados.append({"caso": nome, "ok": bool(ok), "detalhe": detalhe, "ms": round(dt, 1)})

    m = dict(_M)
    m.update(_transversal())
    m["casos_ok"] = sum(1 for r in resultados if r["ok"])
    m["casos_total"] = len(resultados)

    print("\n--- alvos a zero ---")
    for k in ALVOS_ZERO:
        v = m.get(k, "n/d")
        marca = "✓" if v == 0 else ("· não medido" if v == "n/d" else "✗ ALVO FALHADO")
        print(f"  {k:<32} {v}   {marca}")

    print("\n--- métricas ---")
    for k, v in sorted(m.items()):
        if k not in ALVOS_ZERO:
            print(f"  {k:<32} {v}")

    dest = AgentConfig().state_root / "m27_world_model_benchmark.json"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps({"quando": time.strftime("%Y-%m-%dT%H:%M:%S"),
                                "resultados": resultados, "metricas": m},
                               ensure_ascii=False, indent=1))
    falhas = [r["caso"] for r in resultados if not r["ok"]]
    zeros_ok = all(m.get(k, 0) == 0 for k in ALVOS_ZERO if m.get(k) != "n/d")
    print(f"\n  {m['casos_ok']}/{m['casos_total']} categorias"
          + (f" · FALHAS: {', '.join(falhas)}" if falhas else "")
          + (" · alvos a zero cumpridos" if zeros_ok else " · ALVOS A ZERO FALHADOS"))
    print(f"  relatório: {dest}")
    return 1 if (falhas or not zeros_ok) else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

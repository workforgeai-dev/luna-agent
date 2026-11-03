"""Fase 5H — replay offline do percurso de verificação WORLD_STATE de ops_service.

NÃO é uma re-execução do agente nem do planeador: reconstrói a DECISÃO DO
VERIFICADOR (gather_world_evidence + verify_criterion) sobre o critério
«estado real observado conforme pedido», com um mundo mockado e determinístico
(nenhum serviço real é tocado). Mostra os quatro ramos: o histórico (sem
entidade -> INSUFFICIENT), o blocker de nomes (ollama != LLM), a observação
read-only sem veredicto, e a via que FUNCIONA (entidade declarada+resolúvel+
estado esperado).
"""
import sys, tempfile, types
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from agent import entities as wm
from agent.verification import gather_world_evidence, verify_criterion

REQ = "verifica se o serviço ollama está activo"
CRIT = "estado real observado conforme pedido: verifica se o serviço ollama está activo"


def store(nome="LLM", estado="OK"):
    cfg = Path(tempfile.mkdtemp(prefix="f5h-")) / "w.json"
    s = wm.WorldModelStore(cfg)
    sc = wm.make_scope(wm.Scope.GLOBAL)
    e = s.upsert_entity(type="SERVICE", canonical_name=nome, scope=sc, external_ref=f"service:{nome}",
                        provenance=[wm.provenance(type="WORLD_OBSERVATION", source=f"world:service:{nome}",
                                                  source_quality="DIRECT_OBSERVATION")])
    s.set_attribute(e["entity_id"], "state", estado,
                    provenance=[wm.provenance(type="WORLD_OBSERVATION", source=f"world:service:{nome}",
                                              source_quality="DIRECT_OBSERVATION")])
    return s


def task(nodes):
    t = types.SimpleNamespace(id="t", request=REQ, context={})
    t.context["hierarchy"] = {"nodes": nodes}
    return t


def linha(nome, nodes, estado="OK"):
    s = store(estado=estado)
    t = task(nodes)
    ev = gather_world_evidence(t, world=s)
    v = verify_criterion(t, CRIT, ev, depth="MODERATE")
    det = ev[0]["detail"][:45] if ev else "(sem evidência)"
    print(f"{nome:<52} evid={len(ev)} ok={ev[0]['ok'] if ev else '-'!s:<5} -> {v['status']} | {det}")


print("Pedido:", REQ, "  (READ-ONLY, route OPS)")
print("Critério:", CRIT, "\n")
linha("A) histórico: sem entidade declarada",
      {"n1": {"id": "n1", "entity_ref": "", "depends_on": []}})
linha("B) entity_ref='ollama' (nome do pedido)",
      {"n1": {"id": "n1", "entity_ref": "ollama", "depends_on": []}})
linha("C) entity_ref='LLM' sem valor esperado",
      {"n1": {"id": "n1", "entity_ref": "LLM", "depends_on": []}})
linha("D) REQUIRES_STATE LLM detail=OK (serviço OK)",
      {"n1": {"id": "n1", "entity_ref": "LLM",
              "depends_on": [{"kind": "REQUIRES_STATE", "ref": "LLM", "detail": "OK"}]}})
print("\nA) é o falso-insucesso histórico (INSUFFICIENT, evidência vazia).")
print("B) blocker de nomes: 'ollama' não resolve para a entidade do mundo 'LLM'.")
print("C) observação read-only sem esperado: ok=None (observa, não julga) -> UNAVAILABLE.")
print("D) a via FUNCIONA quando a entidade é declarada, resolúvel e o esperado bate o observado.")
print("\nGap: nenhum caminho determinístico declara a entidade a partir do pedido nem")
print("resolve ollama<->LLM; e um pedido 'reporta o estado' precisaria de comparar o")
print("reportado com o observado, sem impor REQUIRES_STATE=OK (que partiria o caso 'em baixo').")

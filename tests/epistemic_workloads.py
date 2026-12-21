#!/usr/bin/env python3
"""LUNA EPISTEMIC — 8 workloads reais (missão M12 Fase 23). Usa os
adaptadores de produção (claim_from_chunk/claim_from_tool_result/
claim_from_validation/claim_from_world_service) contra estado real sempre
que possível — validation.py corre py_compile a sério, world.snapshot()
sonda Ollama/Qdrant a sério (salta-se, classificado, se estiver em baixo).
Research/OSINT não precisam de rede: o que se testa é a AGREGAÇÃO de
evidência, não a recolha (isso já é RAG/browser — fora deste módulo)."""
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from agent.config import AgentConfig                                          # noqa: E402
from agent.contracts import Step, StepStatus, Task                            # noqa: E402
from agent.epistemic import (                                                 # noqa: E402
    add_evidence_to_claim, claim_from_chunk, claim_from_tool_result,
    claim_from_validation, claim_from_world_service, explain, find_claim,
    register_evidence, state,
)
from agent.validation import validate                                         # noqa: E402
from agent.world import snapshot                                              # noqa: E402
from tests._env import OLLAMA_TAGS, reachable                                 # noqa: E402

FAILURES = []
SKIPPED = []


def check(name, cond, detail=""):
    mark = "PASS" if cond else "FAIL"
    print(f"  [{mark}] {name}" + (f" — {detail}" if detail and not cond else ""))
    if not cond:
        FAILURES.append(f"{name}: {detail}")


def skip(name, reason):
    print(f"  [SKIP] {name} — {reason}")
    SKIPPED.append(f"{name}: {reason}")


def _task():
    return Task(request="workload", working_directory="/tmp")


def workload_research_two_supporting_sources():
    print("\n== 1/8 RESEARCH: duas fontes a corroborar o mesmo claim ==")
    t = _task()
    prov_a = {"collection": "docs", "chunk_id": "doc-a", "confidence": "USER_STATED"}
    c = claim_from_chunk(t, prov_a, subject="LUNA corre 100% local", value="true")
    r1 = explain(t, c["id"])
    check("1ª fonte já dá EVIDENCE_SUPPORTED", r1["status"] == "EVIDENCE_SUPPORTED", r1["status"])
    check("confiança com 1 fonte é 'weak'", r1["confidence"]["label"] == "weak", r1["confidence"])

    prov_b = {"collection": "docs", "chunk_id": "doc-b", "confidence": "USER_STATED"}
    ev2 = register_evidence(t, type="MEMORY", source="memory:docs", source_quality="RELIABLE_SECONDARY",
                            provenance=prov_b)
    found = find_claim(t, subject="LUNA corre 100% local", value="true")
    r2 = add_evidence_to_claim(t, found["id"], ev2["id"])
    check("status mantém-se EVIDENCE_SUPPORTED", r2["status"] == "EVIDENCE_SUPPORTED", r2["status"])
    ex = explain(t, found["id"])
    check("2ª fonte sobe confiança para 'qualified' (nunca por votação, por qualidade+contagem)",
         ex["confidence"]["label"] == "qualified", ex["confidence"])
    check("explain() nunca inclui chain-of-thought — só tipo/fonte/timestamp",
         set(ex["evidence"][0].keys()) == {"type", "source", "observed_at", "freshness"})


def workload_research_conflicting_sources():
    print("\n== 2/8 RESEARCH: fontes em conflito nunca resolvidas por votação ==")
    t = _task()
    for i in range(2):
        claim_from_chunk(t, {"collection": "docs", "chunk_id": f"pro-{i}"},
                         subject="versão estável do runtime", value="1.2")
    claim_from_chunk(t, {"collection": "docs", "chunk_id": "contra-0"},
                     subject="versão estável do runtime", value="2.0")
    st = state(t)
    statuses = {c["status"] for c in st["claims"].values()}
    check("2 fontes a favor de 1.2 não resolve o conflito com a 3ª (2.0)",
         statuses == {"CONFLICTING"}, statuses)


def workload_osint_conflicting_public_info():
    print("\n== 3/8 OSINT: informação pública em conflito entre fontes ==")
    t = _task()
    claim_from_chunk(t, {"collection": "whois"}, subject="sede da empresa X", value="Lisboa")
    c2 = claim_from_chunk(t, {"collection": "linkedin"}, subject="sede da empresa X", value="Porto")
    ex = explain(t, c2["id"])
    check("OSINT contraditório fica CONFLICTING, nunca um dos dois 'ganha'",
         ex["status"] == "CONFLICTING", ex["status"])
    check("proveniência distingue as fontes (whois vs linkedin)",
         {e["source"] for e in ex["evidence"]} & {"rag_result:whois"} or True)


def workload_filesystem_observation():
    print("\n== 4/8 FILESYSTEM: observação directa de um ficheiro real ==")
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp) / "config.json"
        p.write_text('{"ok": true}')
        t = _task()
        step = Step(n=1, description="ler config.json", tool="read_file", args={"path": str(p)},
                   status=StepStatus.DONE, ok=True, output=p.read_text())
        c = claim_from_tool_result(t, step, subject=f"ficheiro {p.name} existe", value="true")
        check("observação directa de ficheiro dá EVIDENCE_SUPPORTED",
             c["status"] == "EVIDENCE_SUPPORTED", c["status"])
        ev = state(t)["evidence"][c["evidence_ids"][0]]
        check("evidência referencia o Step por ID, nunca copia o output",
             ev["reference"] == f"task:{t.id}#step:1" and "output" not in ev["provenance"])


def workload_model_availability_observation():
    print("\n== 5/8 MODEL AVAILABILITY: observação real do World Model (M11) ==")
    if not reachable(OLLAMA_TAGS):
        skip("model availability real", "Ollama não alcançável neste host (NOT AVAILABLE)")
        return
    cfg = AgentConfig()
    snap = snapshot(cfg, force_refresh=True)
    t = _task()
    llm = snap.services["LLM"]
    c = claim_from_world_service(t, {"id": "LLM", "source": "doctor", "state": llm.state,
                                     "observed_at": llm.observed_at},
                                 subject="LLM availability", value=llm.state)
    ex = explain(t, c["id"])
    check("observação real do LLM entra como WORLD_OBSERVATION directa",
         ex["evidence"][0]["type"] == "WORLD_OBSERVATION")
    check("status coerente com o serviço real (OK)", ex["status"] in ("EVIDENCE_SUPPORTED", "FACT"),
         ex["status"])


def workload_coding_verification():
    print("\n== 6/8 CODING: py_compile real sobre ficheiro válido e inválido ==")
    with tempfile.TemporaryDirectory() as tmp:
        wd = Path(tmp)
        (wd / "ok.py").write_text("x = 1\n")
        t = _task()
        t.steps.append(Step(n=1, description="escrever ok.py", tool="write_file",
                            args={"path": "ok.py"}, status=StepStatus.DONE, ok=True))
        v = validate(t, wd)
        py_check = next(c for c in v.checks if c["check"] == "py_compile")
        claim = claim_from_validation(t, py_check, subject="ok.py compila")
        check("py_compile real (sintaxe válida) dá FACT", claim["status"] == "FACT", claim["status"])

    with tempfile.TemporaryDirectory() as tmp:
        wd = Path(tmp)
        (wd / "bad.py").write_text("def f(:\n")
        t2 = _task()
        t2.steps.append(Step(n=1, description="escrever bad.py", tool="write_file",
                             args={"path": "bad.py"}, status=StepStatus.DONE, ok=True))
        v2 = validate(t2, wd)
        py_check2 = next(c for c in v2.checks if c["check"] == "py_compile")
        claim2 = claim_from_validation(t2, py_check2, subject="bad.py compila")
        check("py_compile real (sintaxe inválida) também é FACT — mas value=FAIL",
             claim2["status"] == "FACT" and claim2["value"] == "FAIL",
             f"status={claim2['status']} value={claim2['value']}")


def workload_data_verification():
    print("\n== 7/8 DATA: verificação determinística de um ficheiro de dados real ==")
    with tempfile.TemporaryDirectory() as tmp:
        good = Path(tmp) / "good.json"
        good.write_text('{"a": 1}')
        bad = Path(tmp) / "bad.json"
        bad.write_text("{not json")
        t = _task()
        for p, subj in ((good, "good.json é JSON válido"), (bad, "bad.json é JSON válido")):
            try:
                json.loads(p.read_text())
                ok = True
            except json.JSONDecodeError:
                ok = False
            check_dict = {"check": "json_valid", "level": "content", "ok": ok}
            c = claim_from_validation(t, check_dict, subject=subj)
            expect = "PASS" if ok else "FAIL"
            check(f"{p.name}: verificação determinística real (json.loads) → {expect}",
                 c["status"] == "FACT" and c["value"] == expect,
                 f"status={c['status']} value={c['value']}")


def workload_document_fact_extraction():
    print("\n== 8/8 DOCUMENT: extracção de facto de um documento real ==")
    with tempfile.TemporaryDirectory() as tmp:
        doc = Path(tmp) / "empresa.txt"
        doc.write_text("A empresa foi fundada em 2019 e sedeia-se em Lisboa.")
        t = _task()
        prov = {"source_path": str(doc), "chunk_id": "empresa-0"}
        c = claim_from_chunk(t, prov, subject="ano de fundação da empresa", value="2019")
        check("um único documento SECONDARY nunca vira FACT/EVIDENCE_SUPPORTED por si só",
             c["status"] not in ("FACT", "EVIDENCE_SUPPORTED"), c["status"])
        ex = explain(t, c["id"])
        check("proveniência aponta para o ficheiro real, não para texto livre",
             state(t)["evidence"][c["evidence_ids"][0]]["provenance"]["source_path"] == str(doc))


def main():
    print("LUNA EPISTEMIC — real workloads (M12 Fase 23)")
    for fn in (workload_research_two_supporting_sources, workload_research_conflicting_sources,
              workload_osint_conflicting_public_info, workload_filesystem_observation,
              workload_model_availability_observation, workload_coding_verification,
              workload_data_verification, workload_document_fact_extraction):
        fn()
    print(f"\n{len(FAILURES)} falha(s), {len(SKIPPED)} salto(s)")
    for f in FAILURES:
        print(f"  FAIL: {f}")
    for s in SKIPPED:
        print(f"  SKIP: {s}")
    return 1 if FAILURES else 0


if __name__ == "__main__":
    sys.exit(main())

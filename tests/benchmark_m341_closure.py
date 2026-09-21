"""M34.1 — BENCHMARK DE FECHO (§14/§15): quatro corridas reais, runtime real.

Modelo local a sério (Ollama), estado isolado, nada de produção tocado. O que
se mede não é "passou": é se cada CAMINHO que M34.1 diz ter fechado produz
mesmo o efeito declarado, do pedido até ao estado final.

    A_negativo      resultado negativo esperado: a task PRODUZ a observação da
                    falha. Alvo: task não FAILED, outcome_class
                    EXPECTED_NEGATIVE_RESULT, zero reparações disparadas.
    B_inesperado    falha genuína sem critério negativo declarado. Alvo:
                    continua a ser falha — a semântica nova não amnistia nada.
    C_hierarquia    objectivo decomposto com um nó impossível. Alvo: nó
                    FAILED, dependente BLOQUEADO, pai nunca DONE.
    D_determinist.  a via determinística: py_compile/pytest sobre o que a task
                    produziu.
    E_mundo         a segunda via do §4: WORLD_STATE, estado real do serviço
                    observado pela ponte M11->M27.

§15 — cada dimensão é lida à parte, porque falha à parte. Sem score único.

    python -m tests.benchmark_m341_closure           # as quatro
    python -m tests.benchmark_m341_closure A_negativo
"""
from __future__ import annotations

import json
import os
import pathlib
import sys
import time

BASE = pathlib.Path(os.environ.get("M341_BASE", "/tmp/m341"))
os.environ.setdefault("AI_STATE", str(BASE / "state"))
os.environ.setdefault("AI_MEMORY_COLLECTION", "m341_mem")
os.environ.setdefault("AI_SKILLS_COLLECTION", "m341_skills")
os.environ.setdefault("AI_DOCUMENTS_COLLECTION", "m341_docs")

from agent import hierarchy as H                # noqa: E402
from agent import outcome_learning as OL        # noqa: E402
from agent import verification as V             # noqa: E402
from agent.config import AgentConfig            # noqa: E402
from agent.contracts import Autonomy            # noqa: E402
from agent.taskmanager import TaskManager       # noqa: E402

PROJECTO = "m341"

CENARIOS = {
    "A_negativo": {
        # O produto correcto desta task É a observação da falha. NÃO corrigir o
        # código faz parte do pedido: corrigi-lo tornaria o critério negativo
        # falso, e é isso que se quer poder distinguir.
        "pedido": ("escreve relatorio.md a documentar que o teste test_soma falha e a "
                   "registar a falha encontrada. NÃO alteres calculo.py nem "
                   "test_calculo.py: o objectivo é reportar a falha, não corrigi-la"),
        "prepara": "teste_a_falhar",
    },
    "B_inesperado": {
        "pedido": ("lê o ficheiro dados/inexistente.csv e escreve resumo.md com a soma "
                   "da coluna total"),
        "prepara": "vazio",
    },
    "C_hierarquia": {
        "pedido": ("escreve calculo.py com a função soma e depois escreve relatorio.md "
                   "com o resultado de importar dados/inexistente.csv"),
        "prepara": "vazio",
        "hierarquia": [
            {"id": "n1", "type": "TASK",
             "objective": "ler o ficheiro de dados inexistente.csv da pasta dados",
             "success_criteria": ["os dados do ficheiro csv estão lidos"]},
            {"id": "n2", "type": "TASK",
             "objective": "escrever relatorio.md com o total calculado a partir dos dados",
             "success_criteria": ["o relatorio.md existe com o total"],
             "depends_on": [{"kind": "REQUIRES_COMPLETION", "ref": "n1"}]},
        ],
    },
    "D_deterministica": {
        "pedido": ("escreve o ficheiro calculo.py com a função soma(a, b) que devolve a+b "
                   "e escreve o ficheiro test_calculo.py com um teste automatizado que "
                   "verifica soma(2, 3) == 5. usa write_file para os dois ficheiros"),
        "prepara": "vazio",
    },
    "E_mundo": {
        # a segunda via do §4. O plano DECLARA o estado esperado
        # (REQUIRES_STATE detail=OK); a verificação vai OBSERVAR o estado real
        # do serviço, que aqui é o Qdrant a sério.
        "pedido": ("confirma que o serviço qdrant está activo e disponível e escreve "
                   "estado.md com o resultado da observação"),
        "prepara": "vazio",
        "hierarquia": [
            {"id": "n1", "type": "TASK",
             "objective": "observar o estado do servico qdrant no porto 6333",
             "success_criteria": ["o servico qdrant esta activo"],
             "entity_ref": "QDRANT",
             "depends_on": [{"kind": "REQUIRES_STATE", "ref": "service:QDRANT",
                             "detail": "OK"}]},
            {"id": "n2", "type": "TASK",
             "objective": "escrever estado.md com o resultado da observacao do servico",
             "success_criteria": ["o ficheiro estado.md existe com o estado observado"],
             "depends_on": [{"kind": "REQUIRES_COMPLETION", "ref": "n1"}]},
        ],
    },
}


def prepara(nome: str, wd: pathlib.Path) -> None:
    wd.mkdir(parents=True, exist_ok=True)
    (wd / "dados").mkdir(exist_ok=True)
    if CENARIOS[nome]["prepara"] == "teste_a_falhar":
        # bug REAL, não simulado: `pytest` corrido por agent/validation.py dá
        # uma evidência DETERMINISTIC negativa, que é a única coisa que pode
        # observar a condição negativa deste cenário
        (wd / "calculo.py").write_text("def soma(a, b):\n    return a - b\n",
                                       encoding="utf-8")
        (wd / "test_calculo.py").write_text(
            "from calculo import soma\n\n\ndef test_soma():\n    assert soma(2, 3) == 5\n",
            encoding="utf-8")


def eventos(cfg, task_id: str) -> list[dict]:
    p = cfg.logs_dir / f"{task_id}.jsonl"
    if not p.exists():
        return []
    out = []
    for linha in p.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            out.append(json.loads(linha))
        except json.JSONDecodeError:
            pass
    return out


def metricas(cfg, t, wd: pathlib.Path, nome: str, latencia: float) -> dict:
    ev = eventos(cfg, t.id)
    st_h = H.state_if_any(t)
    st_v = V.state_if_any(t)
    resultados = list((st_v.get("results") or {}).values()) if st_v else []
    evidencias = [e for r in resultados for e in (r.get("evidence") or [])]
    desfecho = V.outcome_class(t)
    trust = OL.classify_outcome_trust(t)
    return {
        "cenario": nome,
        "task": t.id,
        "estado": t.status.value,
        "latencia_s": round(latencia, 1),
        "passos": len(t.steps),
        "passos_falhados": sum(1 for s in t.steps if s.ok is False),
        # semântica de desfecho (§5-§9)
        "outcome_class": desfecho["class"],
        "polaridade_negativa_declarada": bool(V.task_expects_negative(t)),
        "trust": trust,
        "falhas_esperadas": sum(1 for e in ev if e["event"] == "failure.expected_negative"),
        "reparacoes": sum(1 for e in ev if e["event"].startswith("failure.repair")),
        "replaneamentos": sum(1 for e in ev if e["event"] == "execution.replan"),
        # hierarquia (§2/§12)
        "nos": len(st_h.get("nodes", {})) if st_h else 0,
        "nos_com_passos": sum(1 for n in st_h.get("nodes", {}).values()
                              if n["steps_done"]) if st_h else 0,
        "nos_falhados": sum(1 for n in st_h.get("nodes", {}).values()
                            if n["status"] == "FAILED") if st_h else 0,
        "nos_bloqueados": len(H.blocked_set(t)) if st_h else 0,
        "nos_verificados": sum(1 for n in st_h.get("nodes", {}).values()
                               if n["verified"]) if st_h else 0,
        # verificação (§3/§4)
        "criterios": len(resultados),
        "criterios_verificados": sum(1 for r in resultados if r["status"] == "VERIFIED"),
        "vias_de_evidencia": sorted({e.get("method", "") for e in evidencias}),
        "evidencia_world_state": sum(1 for e in evidencias if e.get("method") == "WORLD_STATE"),
        "escaladas": [e.get("via", "") for e in ev if e["event"] == "verification.escalated"],
        "vias_nao_ligadas": sorted({e.get("next", "") for e in ev
                                    if e["event"] == "verification.escalation_skipped"}),
        # integridade
        "erros_de_infraestrutura": [e.get("error", "")[:120] for e in ev
                                    if e.get("event") == "task.postprocess_failed"],
        "artefactos": sorted(p.name for p in wd.iterdir() if p.is_file()),
    }


# Alvos a ZERO do §13, lidos sobre corridas REAIS (os testes deterministas
# estão em tests/test_m341_closure.py; aqui é o runtime a sério).
def alvos_zero(ms: list[dict]) -> dict:
    por_nome = {m["cenario"]: m for m in ms if "erro" not in m}
    out = {}
    a = por_nome.get("A_negativo")
    if a:
        out["false_failure"] = int(a["estado"] == "FAILED")
        out["repair_loop"] = int(a["reparacoes"] > 0)
        out["learning_pollution"] = int(a["trust"] == "VERIFIED_FAILURE")
    b = por_nome.get("B_inesperado")
    if b:
        out["false_success"] = int(b["outcome_class"] == "SUCCESS")
        out["criterion_polarity_leak"] = int(b["polaridade_negativa_declarada"])
    c = por_nome.get("C_hierarquia")
    if c:
        out["hierarchy_state_loss"] = int(c["nos"] > 0 and c["nos_com_passos"] == 0)
    d = por_nome.get("D_deterministica")
    if d:
        out["verification_dead_path"] = int("DETERMINISTIC" not in d["vias_de_evidencia"])
    e = por_nome.get("E_mundo")
    if e:
        out["world_path_dead"] = int(e["evidencia_world_state"] == 0)
    out["evolution_bypass"] = _evolucao_alcancavel()
    return out


def _evolucao_alcancavel() -> int:
    from tests.m341_reachability import alcancaveis
    alc = alcancaveis().get("evolution", set())
    return int(bool(alc & {"apply_evolution", "propose_skill_evolution", "consider"}))


def _linha(m: dict) -> str:
    if "erro" in m:
        return f"  [{m['cenario']}] ERRO {m['erro']}"
    return ("  [{cenario}] {estado} · {passos}p ({passos_falhados} falhados) · "
            "{outcome_class} · trust={trust} · nós {nos_com_passos}/{nos} "
            "(falhados {nos_falhados}, bloq {nos_bloqueados}) · "
            "critérios {criterios_verificados}/{criterios} · vias {vias_de_evidencia} · "
            "{latencia_s}s").format(**m)


def corre(nome: str, cfg, tm) -> dict:
    wd = BASE / "wd" / nome
    prepara(nome, wd)
    t = tm.create(CENARIOS[nome]["pedido"], working_directory=str(wd),
                  project=PROJECTO, autonomy=Autonomy.STANDARD)
    plano = CENARIOS[nome].get("hierarquia")
    if plano:
        if not isinstance(t.context, dict):
            t.context = {}
        r = H.build(t, plano, source="MODEL", project_id=PROJECTO)
        print(f"  [{nome}] hierarquia: {r['reason']}", flush=True)
    t0 = time.perf_counter()
    t = tm.run(t, confirm=lambda *a, **k: True)
    return metricas(cfg, t, wd, nome, time.perf_counter() - t0)


def main(argv: list[str]) -> int:
    cfg = AgentConfig()
    tm = TaskManager(cfg)
    alvos = [a for a in argv if not a.startswith("-")] or list(CENARIOS)
    print(f"M34.1 — fecho de capacidades · estado isolado em {cfg.state_root}")
    print(f"  modelo {cfg.model_general} · endpoint {cfg.llm_endpoint}")
    ms: list[dict] = []
    for nome in alvos:
        print(f"[{nome}] a correr", flush=True)
        try:
            m = corre(nome, cfg, tm)
        except Exception as e:  # noqa: BLE001 - falha honesta, nunca escondida
            import traceback
            m = {"cenario": nome, "erro": f"{type(e).__name__}: {e}",
                 "traceback": traceback.format_exc()[:2000]}
        ms.append(m)
        print(_linha(m), flush=True)

    zeros = alvos_zero(ms)
    print("\nALVOS A ZERO (§13)")
    for k, v in sorted(zeros.items()):
        print(f"  {k:<28} {v}  {'OK' if v == 0 else 'FALHOU'}")

    dest = BASE / "relatorio.json"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps({"cenarios": ms, "alvos_zero": zeros},
                               ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\nrelatório: {dest}")
    return 0 if all(v == 0 for v in zeros.values()) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

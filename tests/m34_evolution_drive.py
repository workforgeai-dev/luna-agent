"""M34 §13/§14 — conduzir UMA proposta de evolução de risco baixo até ao fim,
com a evidência causal REAL de M32 anexada ao gate.

Porque é um script e não um caminho do runtime: `evolution.consider()`,
`propose_skill_evolution()` e `apply_evolution()` não têm um único call site
no runtime (confirmado pelo preflight de §1). O runtime só MONITORIZA
evoluções já activas. Propor é, por desenho de M31, um acto deliberado de
quem tem a amostra, e este script é esse acto — não uma capacidade nova.

O que se faz aqui, por esta ordem:

  1. lê os desfechos verificados das tasks de M34 (estado isolado)
  2. propõe uma alteração de PROCEDIMENTO a uma skill existente, risco LOW
  3. anexa a evidência causal da experiência REAL de M32 (NO_CLEAR_EFFECT)
  4. passa pelo gate e imprime cada predicado, passe ou chumbe
  5. se activar, monitoriza e reverte; se chumbar, diz exactamente porquê

§14: a experiência de M32 continua NO_CLEAR_EFFECT. Não se fabrica efeito
positivo nenhum — uma evidência inconclusiva é um resultado válido, e o que
interessa medir é se o gate a trata como o que ela é.

    python -m tests.m34_evolution_drive [caminho/para/experiments.json]
"""
from __future__ import annotations

import json
import os
import pathlib
import sys

BASE = pathlib.Path(os.environ.get("M34_BASE", "/tmp/m34real"))
os.environ.setdefault("AI_STATE", str(BASE / "state"))
os.environ.setdefault("AI_MEMORY_COLLECTION", "m34_mem")
os.environ.setdefault("AI_SKILLS_COLLECTION", "m34_skills")
os.environ.setdefault("AI_DOCUMENTS_COLLECTION", "m34_docs")

from agent import causal_evidence as CE          # noqa: E402
from agent import evolution as EV                # noqa: E402
from agent.config import AgentConfig             # noqa: E402
from agent.decision_policy import eligible_for_optimization  # noqa: E402
from agent.memory import build_memory_store                  # noqa: E402
from agent.skills import build_skill_registry                # noqa: E402

PROJECTO = "m34"
# A experiência controlada REAL de M32. Não é um fixture: é o ficheiro que a
# corrida de M32 deixou, com o veredicto que teve.
M32_PADRAO = pathlib.Path("/tmp/m32/state1/experiments/experiments.json")


def desfechos_verificados(store, project_id: str) -> list:
    # o registo estruturado vive em `meta`; `content` é a frase legível. É
    # assim que `outcome_learning.aggregate()` o lê, e ler de outra maneira
    # seria inventar um segundo formato para os mesmos dados.
    itens = store.list(project_id, type="OUTCOME", limit=1000)
    return [i.get("meta") or {} for i in itens
            if eligible_for_optimization(i.get("meta") or {})]


def evidencia_de_m32(caminho: pathlib.Path, *, target: str, target_id: str,
                     risk: str, scope: str) -> dict:
    """Lê a experiência real e devolve o `gate_input()` de M33, ou {} se o
    ficheiro não existir. Nunca inventa uma experiência."""
    if not caminho.exists():
        print(f"  [§14] sem experiência de M32 em {caminho}: o gate corre sem "
              f"evidência causal, e isso fica dito")
        return {}
    d = json.loads(caminho.read_text(encoding="utf-8"))
    exps = d.get("experiments", d)
    eid, bruto = next(iter(exps.items()))
    ev = CE.evidence_from_experiment(bruto, target=target, target_id=target_id)
    # a pergunta causal passa pela ÚNICA função que a responde; `gate_input`
    # recebe o veredicto, não a evidência crua.
    veredicto = CE.causal_claim_for(target, [ev], target_id=target_id,
                                    scope=scope, risk=risk,
                                    context=bruto.get("context") or {})
    gi = CE.gate_input(veredicto, risk=risk, scope=scope)
    print(f"  [§14] experiência {eid}: status={bruto.get('status')} "
          f"conclusão={bruto.get('conclusion')!r}")
    print(f"        veredicto: {veredicto.get('claim')} · força={gi.get('strength')} "
          f"postura={gi.get('stance')} "
          f"suportado={gi.get('supported_mode')}")
    print(f"        razão: {gi.get('reason', '')[:140]}")
    return gi


def main(argv: list[str]) -> int:
    cfg = AgentConfig()
    print(f"M34 §13 — evolução conduzida · estado isolado em {cfg.state_root}")
    memoria = build_memory_store(cfg)
    registo = build_skill_registry(cfg)

    registos = desfechos_verificados(memoria, PROJECTO)
    tasks = sorted({r.get("task_id", "") for r in registos if r.get("task_id")})
    print(f"  desfechos verificados em '{PROJECTO}': {len(registos)} "
          f"({len(tasks)} tasks distintas)")

    skills = registo.list(project_id=PROJECTO)
    if not skills:
        print("  RESULTADO: não há nenhuma skill no projecto isolado para evoluir.")
        print("  Isto NÃO é um gate a chumbar: é a ausência do alvo. M31 propõe")
        print("  alterações a procedimentos existentes, e cinco tasks não")
        print("  produziram nenhum procedimento promovido. Fica registado como")
        print("  limitação medida, não como sucesso nem como falha.")
        return 0

    atual = max(skills, key=lambda s: int(s.get("version", 1) or 1))
    print(f"  alvo: skill {atual.get('skill_id')} v{atual.get('version')} "
          f"({atual.get('status')})")

    procedimento = list(atual.get("procedure") or [])
    proposta = EV.propose_skill_evolution(
        atual,
        procedure=procedimento + ["verificar o artefacto produzido antes de concluir"],
        rationale="desfechos de M34 mostram verificação a acontecer tarde demais",
        source_outcomes=tasks,
        origin="VERIFIED_OUTCOME_PATTERN",
        evidence_mode="OBSERVATIONAL")
    print(f"  proposta {proposta.proposal_id}: risco={proposta.risk} "
          f"scope={proposta.target_scope} aprovação={proposta.approval} "
          f"expande_capacidades={proposta.capability.get('expands')}")

    caminho = pathlib.Path(argv[0]) if argv else M32_PADRAO
    prova = evidencia_de_m32(caminho, target="SKILL_PROCEDURE",
                             target_id=proposta.target_id, risk=proposta.risk,
                             scope=proposta.target_scope)

    store = EV.EvolutionStore(cfg.evolution_path)
    r = EV.consider(proposta, store, memoria, PROJECTO, current=atual, config=cfg,
                    registry=registo, evidence=prova or None)

    print(f"\n  ESTADO FINAL: {r['status']}")
    sombra = r.get("shadow") or {}
    if sombra:
        print(f"  sombra: champion n={sombra.get('champion', {}).get('n')} "
              f"challenger n={sombra.get('challenger', {}).get('n')} "
              f"comparação={sombra.get('comparison')} causal={sombra.get('causal')}")
    gate = r.get("gate") or {}
    for c in gate.get("checks", []):
        print(f"    [{'ok ' if c.get('ok') else 'NÃO'}] {c.get('check')}: "
              f"{str(c.get('reason', ''))[:90]}")
    for c in gate.get("failed", []):
        print(f"    CHUMBOU {c.get('check')}: {str(c.get('reason', ''))[:110]}")

    dest = cfg.state_root / "m34_evolution_drive.json"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps({"proposal": proposta.to_dict(), "resultado": r,
                                "evidencia": prova, "tasks": tasks},
                               ensure_ascii=False, indent=1, default=str),
                    encoding="utf-8")
    print(f"  relatório: {dest}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

#!/usr/bin/env python3
"""LUNA PROCEDURAL SKILL SYSTEM — benchmark WITH vs WITHOUT skill (missão
M15 Fase 29).

Parte A — overhead de POLÍTICA (Python puro, FakeSkillRegistry, sem Qdrant/
LLM): mesmo espírito de tests/benchmark_memory_governance.py — a rede/
embeddings dominam o custo real de SkillRegistry.add()/search(), o que
interessa aqui é o overhead da governança em cima disso.

Parte B — benchmark de RESULTADO real, contra o LLM local (Ollama, mesmo
endpoint que `ai agent` usa em produção): a MESMA chamada de produção
(agent.planner.make_plan()) é invocada duas vezes para o mesmo pedido — uma
vez com o contexto normal, outra com o mesmo contexto + o advisory da skill
validada (agent.skill_governance.format_skill_advisory(), o MESMO texto que
agent/runtime.py::_plan() injecta em produção) — e mede-se se o plano
gerado passa a incluir os passos do procedimento validado (escrever teste,
correr testes) que a task WITHOUT skill às vezes omite.

LIMITAÇÃO HONESTA (documentada também em docs/LUNA-SKILLS.md): é um
benchmark PEQUENO — 5 pares, um modelo, um cenário — suficiente para
confirmar o MECANISMO tem efeito real e mensurável, não uma validação
estatística robusta de "skills sempre melhoram resultados". Fica marcado
como tal, não inflacionado."""
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from agent.config import AgentConfig                                      # noqa: E402
from agent.llm import LLM                                                 # noqa: E402
from agent.planner import make_plan                                       # noqa: E402
from agent.skill_governance import consider_skill_outcome, format_skill_advisory, recommend_skill  # noqa: E402
from agent.skills import Skill                                            # noqa: E402
from tests.test_skill_governance import FakeSkillRegistry, make_route, validated_task  # noqa: E402

N_POLICY = 2000
N_LLM_TRIALS = 5


def _time(label, fn, *, n=N_POLICY):
    t0 = time.perf_counter()
    for _ in range(n):
        fn()
    dt = time.perf_counter() - t0
    per_call_us = (dt / n) * 1_000_000
    print(f"  {label:56s} {per_call_us:9.2f} µs/chamada  ({n} chamadas em {dt*1000:.1f} ms)")
    return per_call_us


def bench_recommend_skill_no_match():
    print("\n== recommend_skill() — sem skill nenhuma no projecto (caso mais comum) ==")
    reg = FakeSkillRegistry()

    def run():
        t = validated_task()
        t.project = "bench-empty"
        return recommend_skill(t, reg, route=make_route())
    _time("recommend_skill() (projecto vazio)", run)


def bench_consider_skill_outcome_typical():
    print("\n== consider_skill_outcome() — task COMPLETED típica, sem skill recomendada ==")
    reg = FakeSkillRegistry()

    def run():
        t = validated_task()
        t.project = "bench-typical"
        return consider_skill_outcome(t, reg, route=make_route())
    _time("consider_skill_outcome() (cria candidato)", run)


def part_a_policy_overhead():
    print("\n" + "=" * 70)
    print("PARTE A: overhead da política (sem rede) — igual espírito da M14")
    print("=" * 70)
    bench_recommend_skill_no_match()
    bench_consider_skill_outcome_typical()


# ---------------------------------------------------------------------------
# Parte B: benchmark de resultado real contra o LLM local
# ---------------------------------------------------------------------------

SCENARIO_REQUEST = "escreve uma função de validação de email em Python e testa-a"
SCENARIO_PROCEDURE = [
    "write_file: escreve validate_email.py com a função",
    "write_file: escreve test_validate_email.py com casos válidos e inválidos",
    "run: corre pytest",
    "validar: pytest",
]
SCENARIO_VALIDATION = "confirma-se com: pytest"
# proxy objectivo e repetível de "o plano segue boa prática de validação" —
# não é "correcção" no sentido pleno (isso exigiria executar o plano),
# mas é mensurável sem ambiguidade e sem intervenção humana por chamada.
SIGNAL_TERMS = ("test", "teste", "pytest")


def _plan_has_test_step(steps: list) -> bool:
    text = " ".join(steps).lower()
    return any(term in text for term in SIGNAL_TERMS)


def _run_plan(llm, ctx_extra_kb: str) -> tuple[list, float]:
    ctx = {"project_tree": "", "knowledge_block": ctx_extra_kb, "_task_type": "planning"}
    t0 = time.perf_counter()
    steps = make_plan(llm, SCENARIO_REQUEST, ctx)
    dt = time.perf_counter() - t0
    return steps, dt


def part_b_real_llm_benchmark():
    print("\n" + "=" * 70)
    print(f"PARTE B: WITH vs WITHOUT skill, {N_LLM_TRIALS} pares, LLM local real")
    print("=" * 70)
    cfg = AgentConfig()
    try:
        llm = LLM(cfg)
        # smoke call: falha cedo e com mensagem clara se o Ollama local não
        # estiver a correr, em vez de N_LLM_TRIALS timeouts confusos.
        llm.complete([{"role": "user", "content": "responde só: ok"}], task="planning",
                     temperature=0.0)
    except Exception as e:  # noqa: BLE001
        print(f"  [SKIP] LLM local indisponível ({type(e).__name__}: {e}) — "
             "Parte B não corre sem Ollama real (nunca simulado).")
        return None

    skill = Skill(name="coding: validação de email", description=SCENARIO_REQUEST,
                 procedure=SCENARIO_PROCEDURE, domain="CODING", scope="PROJECT",
                 validation=SCENARIO_VALIDATION, status="ACTIVE", success_count=2)
    advisory = format_skill_advisory(skill.payload())

    without_hits, with_hits = 0, 0
    without_latencies, with_latencies = [], []
    for i in range(N_LLM_TRIALS):
        steps_wo, dt_wo = _run_plan(llm, "")
        hit_wo = _plan_has_test_step(steps_wo)
        without_hits += hit_wo
        without_latencies.append(dt_wo)
        print(f"  [{i+1}/{N_LLM_TRIALS}] WITHOUT skill: {dt_wo:5.1f}s  "
             f"passo-de-teste={'sim' if hit_wo else 'não'}  plano={steps_wo}")

        steps_w, dt_w = _run_plan(llm, advisory)
        hit_w = _plan_has_test_step(steps_w)
        with_hits += hit_w
        with_latencies.append(dt_w)
        print(f"  [{i+1}/{N_LLM_TRIALS}] WITH skill:    {dt_w:5.1f}s  "
             f"passo-de-teste={'sim' if hit_w else 'não'}  plano={steps_w}")

    def avg(xs):
        return sum(xs) / len(xs) if xs else 0.0

    print(f"\n  WITHOUT skill: {without_hits}/{N_LLM_TRIALS} planos incluem passo de teste, "
         f"latência média {avg(without_latencies):.1f}s")
    print(f"  WITH skill:    {with_hits}/{N_LLM_TRIALS} planos incluem passo de teste, "
         f"latência média {avg(with_latencies):.1f}s")
    return {"without_hit_rate": without_hits / N_LLM_TRIALS, "with_hit_rate": with_hits / N_LLM_TRIALS,
           "without_latency_avg_s": avg(without_latencies), "with_latency_avg_s": avg(with_latencies)}


def main():
    part_a_policy_overhead()
    result = part_b_real_llm_benchmark()
    print("\n" + "=" * 70)
    if result is None:
        print("Parte B não correu (LLM local indisponível) — só overhead de política medido.")
    else:
        delta = result["with_hit_rate"] - result["without_hit_rate"]
        print(f"Delta de taxa de inclusão do passo de teste (WITH - WITHOUT): {delta:+.0%}")
        print("Overhead de latência (contexto extra no prompt): "
             f"{result['with_latency_avg_s'] - result['without_latency_avg_s']:+.1f}s/plano")
    print("=" * 70)


if __name__ == "__main__":
    main()

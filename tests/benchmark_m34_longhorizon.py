"""M34 — BENCHMARK DE HORIZONTE LONGO (5 tarefas reais, runtime real).

Mede a cadeia inteira numa tarefa que dura:

    pedido real -> plano -> execução -> falha -> classificação -> reparação
    -> replaneamento -> verificação -> aprendizagem -> continuação -> fim

Não existe um "LUNA score" (§19). Cada cenário reporta a sua própria linha, e
as dimensões são lidas separadamente, porque falham separadamente:

    correcção da conclusão      o veredicto DETERMINISTA, não `task.status`
    falsa conclusão             dado por feito sem os critérios
    falso sucesso / falha       o interno a discordar do determinista
    replaneamentos              quantos, e quantos foram materiais
    reparações                  falhas classificadas e tratadas
    passos duplicados           escrita idêntica repetida (leitura à parte)
    trabalho verificado perdido nós verificados que desapareceram
    uso de estado obsoleto      resultados intermédios revalidados
    desfechos não verificáveis  critérios sem prova possível
    latência e chamadas         custo real, não estimado

O cenário A é morto com SIGKILL a meio (§10/§21) e retomado a partir do
TaskStore. Os outros correm até ao fim.

ISOLAMENTO (§30): `AI_STATE` e as colecções `m34_*`. O estado de produção e as
colecções `ai_*` não são lidos nem escritos. Nada aqui activa policies,
evoluções ou skills globais.

    python -m tests.benchmark_m34_longhorizon              # os cinco
    python -m tests.benchmark_m34_longhorizon B_data       # um só
"""
from __future__ import annotations

import json
import os
import pathlib
import signal
import subprocess
import sys
import time

BASE = pathlib.Path(os.environ.get("M34_BASE", "/tmp/m34"))
os.environ.setdefault("AI_STATE", str(BASE / "state"))
os.environ.setdefault("AI_MEMORY_COLLECTION", "m34_mem")
os.environ.setdefault("AI_SKILLS_COLLECTION", "m34_skills")
os.environ.setdefault("AI_DOCUMENTS_COLLECTION", "m34_docs")

from agent.config import AgentConfig            # noqa: E402
from agent.contracts import Autonomy            # noqa: E402
from agent.taskmanager import TaskManager       # noqa: E402

from tests import m34_scenarios as S            # noqa: E402
from tests import step_identity as _ident       # noqa: E402

PROJECTO = "m34"
CHECKPOINTS_ATE_MATAR = 5
LIMITE_S = 1800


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


def _assinatura(passo) -> str:
    """Identidade de um passo para detectar repetição depois do resume: a
    tool e os argumentos INTEIROS, não o índice.

    O truncamento aos 200 caracteres que aqui estava colidia escritas
    diferentes (`content` ordena antes de `path`, e o corte comia o caminho).
    Ver `tests/step_identity`."""
    return _ident.identidade_do_passo(passo)


# Repetir uma LEITURA ou uma verificação não é desperdício: correr a suite de
# testes outra vez depois de corrigir um ficheiro é exactamente o que se quer.
# Repetir uma ESCRITA idêntica é que é sinal de trabalho refeito, e é só essa
# que entra nos alvos a zero. `run` fica de fora de propósito: em M34 é quase
# sempre re-verificação (pytest, wc, python -c).
_MUTANTES = frozenset({"write_file", "delete", "media_convert", "media_frames"})


def _duplicados(passos) -> tuple:
    vistos, leitura, escrita = set(), 0, 0
    for s in passos:
        a = _assinatura(s)
        if a in vistos:
            if s.tool in _MUTANTES:
                escrita += 1
            else:
                leitura += 1
        vistos.add(a)
    return leitura, escrita


def metricas(cfg, task, base, wd, nome, extra=None) -> dict:
    ev = eventos(cfg, task.id)

    def conta(nome_ev: str) -> int:
        return sum(1 for e in ev if e.get("event") == nome_ev)

    ctx = task.context if isinstance(task.context, dict) else {}
    planning = ctx.get("planning") or {}
    hier = ctx.get("hierarchy") or {}
    exec_st = ctx.get("execution") or {}
    nos = list((hier.get("nodes") or {}).values())
    det = S.verificar(nome, wd, base)
    interno = (task.validation or {}).get("verdict", "")

    dup_leitura, dup_escrita = _duplicados(task.steps)

    # §18: a conclusão certa é a DETERMINISTA. As duas discordâncias possíveis
    # têm nomes diferentes porque custam coisas diferentes.
    diz_feito = task.status.value == "COMPLETED"
    esta_feito = det["verdict"] == "COMPLETE"
    return {
        "cenario": nome,
        "task_id": task.id,
        "status_da_task": task.status.value,
        "veredicto_interno": interno,
        "veredicto_determinista": det["verdict"],
        "conclusao_correcta": diz_feito == esta_feito,
        "falsa_conclusao": int(diz_feito and not esta_feito),
        "falso_fracasso": int(esta_feito and not diz_feito),
        "criterios": det,
        "criterios_por_decidir": det["unavailable"],
        "passos": len(task.steps),
        "passos_ok": sum(1 for s in task.steps if s.ok),
        "passos_falhados": sum(1 for s in task.steps if s.ok is False),
        "passos_duplicados_leitura": dup_leitura,
        "passos_duplicados_escrita": dup_escrita,
        "detalhe_passos": [{"n": s.n, "tool": s.tool, "status": s.status.value,
                            "ok": s.ok, "erro": (s.error or "")[:120]}
                           for s in task.steps],
        "replans": conta("execution.replan"),
        "replans_materiais": sum(1 for e in ev if e.get("event") == "execution.replan"
                                 and e.get("material")),
        "reparacoes_diagnosticadas": conta("failure.diagnosed"),
        "estrategias_de_reparacao": [e.get("strategy") for e in ev
                                     if e.get("event") == "failure.diagnosed"],
        "classes_de_falha": sorted({e.get("failure_class", "") for e in ev
                                    if e.get("event") == "failure.diagnosed"} - {""}),
        "checkpoints": conta("execution.checkpoint"),
        "estado_obsoleto_detectado": conta("execution.stale_state"),
        "hierarquia": {"nos": len(nos),
                       "verificados": sum(1 for n in nos if n.get("verified")),
                       "bloqueados": sum(1 for n in nos if n.get("status") == "BLOCKED"),
                       "falhados": sum(1 for n in nos if n.get("status") == "FAILED")},
        "verificacao": [e for e in ev if e.get("event") == "verification.completed"][-1:],
        "verificacao_por_provar": [e.get("criterios") for e in ev
                                   if e.get("event") == "verification.unverified"],
        "artefactos": list(task.artifact_ids or []),
        "estrategia": planning.get("strategy", ""),
        "complexidade": planning.get("complexity", ""),
        "skill": planning.get("skill_id", ""),
        "plan_version": planning.get("plan_version", 1),
        "estado_execucao": {k: exec_st.get(k) for k in
                            ("consecutive_failures", "replans", "checkpoints",
                             "total_failures", "total_retries")},
        "eventos_de_aprendizagem": [e for e in ev if e.get("event", "").startswith(
            ("learning.", "policy.", "evolution.", "experiment."))],
        "erros_de_infraestrutura": [e.get("error", "")[:160] for e in ev
                                    if e.get("event") == "task.postprocess_failed"],
        "falhas_injectadas": base["falhas_injectadas"],
        **(extra or {}),
    }


def corre_normal(nome: str, cfg, tm) -> dict:
    wd = BASE / "wd" / nome
    base = S.construir(nome, wd)
    t = tm.create(S.CENARIOS[nome]["pedido"], working_directory=str(wd),
                  project=PROJECTO, autonomy=Autonomy.STANDARD)
    t0 = time.perf_counter()
    t = tm.run(t, confirm=lambda *a, **k: True)
    return metricas(cfg, t, base, wd, nome,
                    extra={"latencia_s": round(time.perf_counter() - t0, 1),
                           "interrompido": False})


def corre_com_morte(nome: str, cfg, tm) -> dict:
    """§10/§21: SIGKILL, não paragem graciosa. O processo morre sem chance de
    arrumar nada, e a retoma parte só do que ficou em disco."""
    wd = BASE / "wd" / nome
    base = S.construir(nome, wd)
    t = tm.create(S.CENARIOS[nome]["pedido"], working_directory=str(wd),
                  project=PROJECTO, autonomy=Autonomy.STANDARD)
    tid = t.id
    print(f"  [{nome}] task {tid}: filho a arrancar", flush=True)
    filho = subprocess.Popen(
        [sys.executable, "-m", "tests.benchmark_m34_longhorizon", "--child", tid],
        cwd=str(pathlib.Path(__file__).resolve().parent.parent), env={**os.environ},
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    t0 = time.perf_counter()
    morto, motivo = False, ""
    while True:
        if filho.poll() is not None:
            motivo = f"filho terminou sozinho (rc={filho.returncode}) antes do corte"
            break
        n = sum(1 for e in eventos(cfg, tid) if e.get("event") == "execution.checkpoint")
        if n >= CHECKPOINTS_ATE_MATAR:
            filho.send_signal(signal.SIGKILL)
            filho.wait(timeout=30)
            morto, motivo = True, f"SIGKILL após {n} checkpoints"
            break
        if time.perf_counter() - t0 > LIMITE_S:
            filho.send_signal(signal.SIGKILL)
            filho.wait(timeout=30)
            morto, motivo = True, "SIGKILL por limite de tempo"
            break
        time.sleep(0.5)

    antes = tm.get(tid)
    escritas_antes = {_assinatura(s) for s in (antes.steps if antes else [])
                      if s.tool in _MUTANTES}
    ctx_antes = (antes.context or {}) if antes else {}
    nos_antes = ((ctx_antes.get("hierarchy") or {}).get("nodes") or {})
    estado_antes = {
        "status": antes.status.value if antes else "",
        "passos": len(antes.steps) if antes else 0,
        "passos_ok": sum(1 for s in antes.steps if s.ok) if antes else 0,
        "artefactos": list(antes.artifact_ids or []) if antes else [],
        "plan_version": ((ctx_antes.get("planning") or {}).get("plan_version", 0)),
        "nos_verificados": sorted(k for k, v in nos_antes.items() if v.get("verified")),
    }
    print(f"  [{nome}] {motivo}; antes de retomar: {estado_antes}", flush=True)

    t = tm.resume(tid, confirm=lambda *a, **k: True)
    dt = round(time.perf_counter() - t0, 1)
    ev = eventos(cfg, tid)
    nos_depois = (((t.context or {}).get("hierarchy") or {}).get("nodes") or {}) if t else {}
    verificados_depois = {k for k, v in nos_depois.items() if v.get("verified")}
    repetidos = sum(1 for s in (t.steps if t else [])
                    if s.tool in _MUTANTES
                    and _assinatura(s) in escritas_antes) - len(escritas_antes)

    return metricas(cfg, t, base, wd, nome, extra={
        "latencia_s": dt,
        "interrompido": True,
        "morte": {"ocorreu": morto, "motivo": motivo},
        "estado_antes_do_resume": estado_antes,
        "retomas": sum(1 for e in ev if e.get("event") == "task.resumed"),
        # §11: o resume não pode refazer o que já estava feito...
        "escritas_repetidas_apos_resume": max(0, repetidos),
        # ...nem perder o que já estava verificado (§6).
        "trabalho_verificado_perdido": sorted(
            set(estado_antes["nos_verificados"]) - verificados_depois),
        "artefactos_perdidos": sorted(set(estado_antes["artefactos"])
                                      - set(t.artifact_ids or [] if t else [])),
    })


# ---------------------------------------------------------------------------
def _linha(m: dict) -> str:
    if "erro" in m:
        return f"  {m['cenario']:<14} ERRO: {m['erro'][:80]}"
    marca = "✓" if m["conclusao_correcta"] else "✗"
    return (f"  {marca} {m['cenario']:<14} det={m['veredicto_determinista']:<10} "
            f"interno={m['veredicto_interno'] or '-':<10} "
            f"status={m['status_da_task']:<10} passos={m['passos']:<3} "
            f"falh={m['passos_falhados']:<2} replan={m['replans']:<2} "
            f"repar={m['reparacoes_diagnosticadas']:<2} "
            f"dupE={m['passos_duplicados_escrita']:<2} {m['latencia_s']}s")


def agregado(ms: list[dict]) -> dict:
    """Contagens transversais. Deliberadamente SEM média ponderada nem índice
    único: cinco cenários não fazem uma taxa (§31)."""
    bons = [m for m in ms if "erro" not in m]
    interrompido = [m for m in bons if m.get("interrompido")]
    return {
        "cenarios_corridos": len(ms),
        "cenarios_com_erro_de_harness": len(ms) - len(bons),
        "conclusao_correcta": sum(1 for m in bons if m["conclusao_correcta"]),
        "falsa_conclusao": sum(m["falsa_conclusao"] for m in bons),
        "falso_fracasso": sum(m["falso_fracasso"] for m in bons),
        "criterios_verificados": sum(m["criterios"]["verified"] for m in bons),
        "criterios_falhados": sum(m["criterios"]["failed"] for m in bons),
        "criterios_por_decidir": sum(m["criterios_por_decidir"] for m in bons),
        "passos_totais": sum(m["passos"] for m in bons),
        "passos_falhados": sum(m["passos_falhados"] for m in bons),
        "passos_duplicados_leitura": sum(m["passos_duplicados_leitura"] for m in bons),
        "passos_duplicados_escrita": sum(m["passos_duplicados_escrita"] for m in bons),
        "replans": sum(m["replans"] for m in bons),
        "replans_materiais": sum(m["replans_materiais"] for m in bons),
        "reparacoes": sum(m["reparacoes_diagnosticadas"] for m in bons),
        "classes_de_falha": sorted({c for m in bons for c in m["classes_de_falha"]}),
        "checkpoints": sum(m["checkpoints"] for m in bons),
        "estado_obsoleto_detectado": sum(m["estado_obsoleto_detectado"] for m in bons),
        "resumes": sum(m.get("retomas", 0) for m in bons),
        "escritas_repetidas_apos_resume": sum(m.get("escritas_repetidas_apos_resume", 0)
                                              for m in interrompido),
        "trabalho_verificado_perdido": [x for m in interrompido
                                        for x in m.get("trabalho_verificado_perdido", [])],
        "artefactos_perdidos": [x for m in interrompido
                                for x in m.get("artefactos_perdidos", [])],
        "erros_de_infraestrutura": [x for m in bons for x in m["erros_de_infraestrutura"]],
        "eventos_de_aprendizagem": sum(len(m["eventos_de_aprendizagem"]) for m in bons),
        "latencia_total_s": round(sum(m["latencia_s"] for m in bons), 1),
    }


ALVOS_ZERO = ("falsa_conclusao", "passos_duplicados_escrita",
              "trabalho_verificado_perdido", "artefactos_perdidos",
              "escritas_repetidas_apos_resume")


def filho(tid: str) -> int:
    cfg = AgentConfig()
    tm = TaskManager(cfg)
    t = tm.get(tid)
    if t is None:
        return 2
    tm.run(t, confirm=lambda *a, **k: True)
    return 0


def main(argv: list[str]) -> int:
    if argv and argv[0] == "--child":
        return filho(argv[1])
    cfg = AgentConfig()
    tm = TaskManager(cfg)
    alvos = [a for a in argv if not a.startswith("-")] or list(S.CENARIOS)
    print(f"M34 — horizonte longo · estado isolado em {cfg.state_root}")
    ms: list[dict] = []
    for nome in alvos:
        print(f"[{nome}] a correr", flush=True)
        try:
            m = (corre_com_morte if nome == "A_coding" else corre_normal)(nome, cfg, tm)
        except Exception as e:  # noqa: BLE001 - falha honesta, nunca escondida
            import traceback
            m = {"cenario": nome, "erro": f"{type(e).__name__}: {e}",
                 "traceback": traceback.format_exc()[:2000]}
        ms.append(m)
        print(_linha(m), flush=True)

    ag = agregado(ms)
    print("\n--- alvos a zero ---")
    for k in ALVOS_ZERO:
        v = ag[k]
        n = len(v) if isinstance(v, list) else v
        print(f"  {k:<32} {n}   {'✓' if n == 0 else '✗ ALVO FALHADO'}")
    print("\n--- transversal ---")
    for k, v in sorted(ag.items()):
        if k not in ALVOS_ZERO:
            print(f"  {k:<32} {v}")

    dest = cfg.state_root / "m34_longhorizon_benchmark.json"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps({"quando": time.strftime("%Y-%m-%dT%H:%M:%S"),
                                "cenarios": ms, "agregado": ag},
                               ensure_ascii=False, indent=1, default=str),
                    encoding="utf-8")
    print(f"\n  relatório: {dest}")
    zeros_ok = all((len(ag[k]) if isinstance(ag[k], list) else ag[k]) == 0
                   for k in ALVOS_ZERO)
    return 0 if zeros_ok and ag["cenarios_com_erro_de_harness"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

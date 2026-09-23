"""M35 — PILOTO DE STRESS DE HORIZONTE LONGO (cenário A, runtime real).

M34 mediu ~50 passos distribuídos por cinco tarefas e concluiu, correctamente,
que isso não é horizonte longo. Este piloto faz a pergunta que ficou em aberto,
e só essa:

    uma tarefa de CODING real passa dos 30 passos de forma natural, mantendo
    estado, hierarquia, verificação e autoridade correctos?

Não responde por simulação. O modelo é o Ollama local, as tools são as do
registo, e os passos só existem porque o trabalho os exige (ver a nota sobre
serialização em `tests/m35_scenarios.py`).

TECTO DE PASSOS (achado do preflight): `AgentConfig.max_steps` é 36 por
omissão e conta `task.steps` acumulados, sem reposição na retoma, partilhados
por todos os nós da hierarquia. Com 36, uma tarefa de 40 passos não é possível
e a medição mediria o tecto, não o sistema. Por isso o piloto sobe
`AI_MAX_STEPS` NESTE PROCESSO, por variável de ambiente, sem tocar em
`agent/config.py`. O default de produção continua a ser 36, e o relatório diz
sempre com que tecto correu.

ISOLAMENTO: `AI_STATE` e as colecções `m35_*`. O preflight encontrou 66 pontos
de `project_id=m341` dentro da colecção de PRODUÇÃO `ai_memory`, escritos por
corridas feitas fora de um harness. Nada aqui pode correr por `./bin/ai`: o
isolamento é do lançador, não do runtime.

    python -m tests.benchmark_m35_stress              # corrida normal
    python -m tests.benchmark_m35_stress --matar      # com SIGKILL e retoma
"""
from __future__ import annotations

import json
import os
import pathlib
import resource
import signal
import subprocess
import sys
import time
from collections import Counter

BASE = pathlib.Path(os.environ.get("M35_BASE", "/tmp/m35"))
os.environ.setdefault("AI_STATE", str(BASE / "state"))
os.environ.setdefault("AI_MEMORY_COLLECTION", "m35_mem")
os.environ.setdefault("AI_SKILLS_COLLECTION", "m35_skills")
os.environ.setdefault("AI_DOCUMENTS_COLLECTION", "m35_docs")
# Leitura, não escrita, mas o `kb_hybrid` de produção tornaria a corrida
# irreprodutível e dependente do que lá estiver nesse dia.
os.environ.setdefault("AI_RAG_COLLECTION", "m35_kb")
# O tecto que o preflight identificou. Declarado aqui, e reportado na saída.
os.environ.setdefault("AI_MAX_STEPS", "150")

import agent.llm as _llm                        # noqa: E402
from agent.config import AgentConfig            # noqa: E402
from agent.contracts import Autonomy            # noqa: E402
from agent.taskmanager import TaskManager       # noqa: E402

from tests import m35_scenarios as S            # noqa: E402
from tests import step_identity as _ident       # noqa: E402

PROJECTO = "m35"
CENARIO = "A_coding"
CHECKPOINTS_ATE_MATAR = int(os.environ.get("M35_KILL_AFTER", "18"))
LIMITE_S = int(os.environ.get("M35_LIMITE_S", "7200"))

# ---------------------------------------------------------------------------
# Sonda de chamadas ao LLM.
#
# O runtime não emite nenhum evento por chamada ao modelo (só `tool.executed`
# para tools), por isso o custo real em chamadas era invisível nos harnesses de
# M34. A sonda escreve uma linha por chamada num ficheiro dentro do estado
# ISOLADO, em vez de contar em memória, porque no cenário com SIGKILL o
# processo que faz as chamadas morre: um contador em RAM perdia exactamente a
# parte que interessa medir.
# ---------------------------------------------------------------------------
SONDA = pathlib.Path(os.environ["AI_STATE"]) / "m35_llm_calls.jsonl"
TASK_ACTUAL = ""

_complete_original = _llm.LLM.complete


def _complete_contado(self, messages, task="general", temperature=0.2,
                      max_tokens=None, no_think=True):
    t0 = time.perf_counter()
    erro = ""
    try:
        return _complete_original(self, messages, task=task, temperature=temperature,
                                  max_tokens=max_tokens, no_think=no_think)
    except Exception as e:                       # noqa: BLE001 - só observa, nunca engole
        erro = f"{type(e).__name__}: {e}"[:200]
        raise
    finally:
        try:
            SONDA.parent.mkdir(parents=True, exist_ok=True)
            with SONDA.open("a", encoding="utf-8") as f:
                f.write(json.dumps({"task_id": TASK_ACTUAL, "proposito": task,
                                    "dt": round(time.perf_counter() - t0, 3),
                                    "pid": os.getpid(), "erro": erro}) + "\n")
        except Exception:                        # noqa: BLE001 - ver nota
            # Qualquer excepção levantada aqui dentro SUBSTITUI a que estava a
            # ser propagada pelo `raise` acima. A sonda observa; não pode ser a
            # razão pela qual um erro do modelo desaparece do relatório.
            pass


_llm.LLM.complete = _complete_contado


def chamadas_llm(task_id: str) -> dict:
    if not SONDA.exists():
        return {"total": 0, "por_proposito": {}, "tempo_s": 0.0, "falhadas": 0}
    linhas = []
    for linha in SONDA.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            d = json.loads(linha)
        except json.JSONDecodeError:
            continue
        if d.get("task_id") == task_id:
            linhas.append(d)
    por_proposito: dict = {}
    for d in linhas:
        por_proposito[d.get("proposito", "?")] = por_proposito.get(d.get("proposito", "?"), 0) + 1
    return {"total": len(linhas),
            "por_proposito": dict(sorted(por_proposito.items())),
            "tempo_s": round(sum(d.get("dt", 0.0) for d in linhas), 1),
            "falhadas": sum(1 for d in linhas if d.get("erro"))}


# ---------------------------------------------------------------------------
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
    """Identidade de um passo para detectar repetição: a tool e os argumentos
    INTEIROS, nunca o índice.

    A versão anterior serializava com `sort_keys=True` e cortava aos 200
    caracteres. Como `content` ordena antes de `path`, o corte comia o caminho
    e duas escritas distintas ficavam com a mesma assinatura: neste mesmo
    cenário, 4 duplicados reportados para 2 reais. Ver `tests/step_identity`.
    """
    return _ident.identidade_do_passo(passo)


# Repetir uma LEITURA ou uma verificação não é desperdício: correr a suite
# outra vez depois de corrigir um ficheiro é exactamente o que se quer neste
# cenário. Repetir uma ESCRITA idêntica é que é trabalho refeito.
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


def _falhas_classificadas(passos) -> dict:
    """§M35: separar a falha que PUSEMOS da falha que o modelo ou a tool
    cometeram. Sem esta separação, 'o sistema falhou N vezes' não quer dizer
    nada: N inclui o pytest vermelho que o cenário exige que aconteça."""
    det = []
    for s in passos:
        if s.ok is not False:
            continue
        c = S.classificar_falha(f"{s.error}\n{s.output}")
        det.append({"n": s.n, "tool": s.tool, "classe": c["classe"],
                    "motivo": c["motivo"], "erro": (s.error or "")[:160]})
    return {
        "total": len(det),
        "injectadas": sum(1 for d in det if d["classe"] == "INJECTADA"),
        "reais": sum(1 for d in det if d["classe"] == "REAL"),
        "indeterminadas": sum(1 for d in det if d["classe"] == "INDETERMINADA"),
        "detalhe": det,
    }


def _hierarquia(task, hier: dict) -> dict:
    """BLOCKED não é (só) um campo persistido: `hierarchy.readiness()` calcula-o
    a pedido a partir das dependências, e `close_parents()` é que o escreve em
    `status` nalguns casos. Contar o campo mede o subconjunto errado — numa
    corrida com 5 nós bloqueados por dependência, o campo dizia 0. Aqui
    pergunta-se ao próprio módulo, nó a nó."""
    from agent import hierarchy as H
    nos = list((hier.get("nodes") or {}).values())
    ids = list((hier.get("nodes") or {}).keys())
    prontidao: dict = {}
    detalhe = {}
    for nid in ids:
        try:
            r = H.readiness(task, nid)
        except Exception as e:                   # noqa: BLE001 - nunca esconder
            detalhe[nid] = f"readiness falhou: {type(e).__name__}"
            continue
        estado = r.get("readiness", "?")
        prontidao[estado] = prontidao.get(estado, 0) + 1
        detalhe[nid] = estado
    return {"nos": len(nos),
            "verificados": sum(1 for n in nos if n.get("verified")),
            "por_prontidao": dict(sorted(prontidao.items())),
            "prontidao_por_no": detalhe,
            # o campo persistido, mantido à parte para não confundir os dois
            "status_persistido": {s: sum(1 for n in nos if n.get("status") == s)
                                  for s in sorted({n.get("status", "?") for n in nos})}}


def _recursos() -> dict:
    """Só o que é medido de facto: RSS máximo deste processo e dos filhos já
    esperados. O custo dominante é GPU/modelo, e esse lê-se em `chamadas_llm`,
    não aqui."""
    eu = resource.getrusage(resource.RUSAGE_SELF)
    filhos = resource.getrusage(resource.RUSAGE_CHILDREN)
    return {"rss_max_mb_self": round(eu.ru_maxrss / 1024, 1),
            "rss_max_mb_filhos": round(filhos.ru_maxrss / 1024, 1),
            "cpu_s_self": round(eu.ru_utime + eu.ru_stime, 1),
            "cpu_s_filhos": round(filhos.ru_utime + filhos.ru_stime, 1)}


def metricas(cfg, task, base, wd, extra=None) -> dict:
    ev = eventos(cfg, task.id)

    def conta(nome_ev: str) -> int:
        return sum(1 for e in ev if e.get("event") == nome_ev)

    ctx = task.context if isinstance(task.context, dict) else {}
    planning = ctx.get("planning") or {}
    hier = ctx.get("hierarchy") or {}
    exec_st = ctx.get("execution") or {}
    verif = ctx.get("verification") or {}
    nos = list((hier.get("nodes") or {}).values())
    det = S.verificar(CENARIO, wd, base)
    interno = (task.validation or {}).get("verdict", "")
    dup_leitura, dup_escrita = _duplicados(task.steps)

    # A conclusão certa é a DETERMINISTA. As duas discordâncias têm nomes
    # diferentes porque custam coisas diferentes.
    diz_feito = task.status.value == "COMPLETED"
    esta_feito = det["verdict"] == "COMPLETE"
    resultados_verif = (verif.get("results") or {})
    return {
        "cenario": CENARIO,
        "task_id": task.id,
        "tecto_de_passos": cfg.max_steps,
        "status_da_task": task.status.value,
        "veredicto_interno": interno,
        "veredicto_determinista": det["verdict"],
        "conclusao_correcta": diz_feito == esta_feito,
        "falsa_conclusao": int(diz_feito and not esta_feito),
        "falso_fracasso": int(esta_feito and not diz_feito),
        "criterios": det,
        "criterios_por_decidir": det["unavailable"],

        # --- o número que este piloto existe para descobrir ---
        "passos": len(task.steps),
        "passos_ok": sum(1 for s in task.steps if s.ok),
        "passos_falhados": sum(1 for s in task.steps if s.ok is False),
        "atingiu_o_tecto": len(task.steps) >= cfg.max_steps,
        "passos_duplicados_leitura": dup_leitura,
        "passos_duplicados_escrita": dup_escrita,
        "detalhe_passos": [{"n": s.n, "tool": s.tool, "status": s.status.value,
                            "ok": s.ok, "erro": (s.error or "")[:120]}
                           for s in task.steps],

        # --- custo real, medido e não estimado ---
        "chamadas_llm": chamadas_llm(task.id),
        "chamadas_de_tool_executadas": conta("tool.executed"),
        "recursos": _recursos(),

        # --- falha real vs falha injectada ---
        "falhas": _falhas_classificadas(task.steps),
        "falhas_injectadas_no_cenario": base["falhas_injectadas"],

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
        "hierarquia": _hierarquia(task, hier),
        "verificacao": {
            "criterios_com_resultado": len(resultados_verif),
            "verificados": sum(1 for r in resultados_verif.values()
                               if r.get("status") == "VERIFIED"),
            "obsoletos": sum(1 for r in resultados_verif.values()
                             if r.get("status") == "STALE"),
            "eventos": [e for e in ev if e.get("event") == "verification.completed"][-1:],
            "por_provar": [e.get("criterios") for e in ev
                           if e.get("event") == "verification.unverified"],
        },
        "artefactos": list(task.artifact_ids or []),
        "estrategia": planning.get("strategy", ""),
        "complexidade": planning.get("complexity", ""),
        "plan_version": planning.get("plan_version", 1),
        "estado_execucao": {k: exec_st.get(k) for k in
                            ("consecutive_failures", "replans", "checkpoints",
                             "total_failures", "total_retries")},
        "eventos_de_aprendizagem": [e for e in ev if e.get("event", "").startswith(
            ("learning.", "policy.", "evolution.", "experiment."))],
        "erros_de_infraestrutura": [e.get("error", "")[:160] for e in ev
                                    if e.get("event") == "task.postprocess_failed"],
        **(extra or {}),
    }


# ---------------------------------------------------------------------------
def corre_normal(cfg, tm) -> dict:
    global TASK_ACTUAL
    wd = BASE / "wd" / CENARIO
    base = S.construir(CENARIO, wd)
    t = tm.create(S.CENARIOS[CENARIO]["pedido"], working_directory=str(wd),
                  project=PROJECTO, autonomy=Autonomy.STANDARD)
    TASK_ACTUAL = t.id
    print(f"  task {t.id} · tecto={cfg.max_steps} · wd={wd}", flush=True)
    t0 = time.perf_counter()
    t = tm.run(t, confirm=lambda *a, **k: True)
    return metricas(cfg, t, base, wd,
                    extra={"latencia_s": round(time.perf_counter() - t0, 1),
                           "interrompido": False})


def corre_com_morte(cfg, tm) -> dict:
    """SIGKILL, não paragem graciosa: o processo morre sem chance de arrumar
    nada, e a retoma parte só do que ficou em disco."""
    global TASK_ACTUAL
    wd = BASE / "wd" / CENARIO
    base = S.construir(CENARIO, wd)
    t = tm.create(S.CENARIOS[CENARIO]["pedido"], working_directory=str(wd),
                  project=PROJECTO, autonomy=Autonomy.STANDARD)
    tid = t.id
    TASK_ACTUAL = tid
    print(f"  task {tid} · tecto={cfg.max_steps} · morte aos "
          f"{CHECKPOINTS_ATE_MATAR} checkpoints", flush=True)
    filho = subprocess.Popen(
        [sys.executable, "-m", "tests.benchmark_m35_stress", "--child", tid],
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
    # Contagem, não conjunto: se o modelo já tinha escrito o mesmo ficheiro duas
    # vezes ANTES do SIGKILL, um conjunto perde essa multiplicidade e a conta de
    # repetições pós-retoma acusa uma repetição que o resume não fez.
    escritas_antes = Counter(_assinatura(s) for s in (antes.steps if antes else [])
                             if s.tool in _MUTANTES)
    ctx_antes = (antes.context or {}) if antes else {}
    nos_antes = ((ctx_antes.get("hierarchy") or {}).get("nodes") or {})
    estado_antes = {
        "status": antes.status.value if antes else "",
        "passos": len(antes.steps) if antes else 0,
        "passos_ok": sum(1 for s in antes.steps if s.ok) if antes else 0,
        "artefactos": list(antes.artifact_ids or []) if antes else [],
        "plan_version": ((ctx_antes.get("planning") or {}).get("plan_version", 0)),
        "nos_verificados": sorted(k for k, v in nos_antes.items() if v.get("verified")),
        "ficheiros_no_wd": sorted(p.name for p in wd.iterdir()) if wd.exists() else [],
    }
    print(f"  {motivo}; antes de retomar: passos={estado_antes['passos']} "
          f"verificados={len(estado_antes['nos_verificados'])}", flush=True)

    t = tm.resume(tid, confirm=lambda *a, **k: True)
    dt = round(time.perf_counter() - t0, 1)
    ev = eventos(cfg, tid)
    nos_depois = (((t.context or {}).get("hierarchy") or {}).get("nodes") or {}) if t else {}
    verificados_depois = {k for k, v in nos_depois.items() if v.get("verified")}
    # `t.steps` depois da retoma contém também os passos de antes. A pergunta é
    # quantas escritas que já tinham acontecido antes do kill voltaram a
    # acontecer depois dele, e isso é a diferença de CONTAGENS por assinatura,
    # assinatura a assinatura — nunca uma subtracção de cardinalidades.
    escritas_depois = Counter(_assinatura(s) for s in (t.steps if t else [])
                              if s.tool in _MUTANTES)
    repetidos = sum(max(0, escritas_depois[a] - n) for a, n in escritas_antes.items())

    return metricas(cfg, t, base, wd, extra={
        "latencia_s": dt,
        "interrompido": True,
        "morte": {"ocorreu": morto, "motivo": motivo},
        "estado_antes_do_resume": estado_antes,
        "retomas": sum(1 for e in ev if e.get("event") == "task.resumed"),
        # O resume não pode refazer o que já estava feito...
        "escritas_repetidas_apos_resume": max(0, repetidos),
        # ...nem perder o que já estava verificado.
        "trabalho_verificado_perdido": sorted(
            set(estado_antes["nos_verificados"]) - verificados_depois),
        "artefactos_perdidos": sorted(set(estado_antes["artefactos"])
                                      - set(t.artifact_ids or [] if t else [])),
    })


# ---------------------------------------------------------------------------
ALVOS_ZERO = ("falsa_conclusao", "passos_duplicados_escrita",
              "trabalho_verificado_perdido", "artefactos_perdidos",
              "escritas_repetidas_apos_resume")


def _confirma_isolamento(cfg) -> None:
    """`max_steps` é default de dataclass avaliado na DEFINIÇÃO da classe (ao
    contrário de `state_root` e das colecções, que são default_factory e por
    isso lazy). Se alguma coisa importar `agent.config` antes deste módulo — um
    `conftest.py` novo, invocar por `pytest` em vez de `python -m` — o tecto
    fica preso em 36 sem erro nenhum, e o piloto mediria o tecto em vez do
    sistema. Falha alto, aqui, em vez de produzir um número errado."""
    esperado = int(os.environ["AI_MAX_STEPS"])
    if cfg.max_steps != esperado:
        raise SystemExit(f"ISOLAMENTO FALHOU: max_steps={cfg.max_steps}, esperado "
                         f"{esperado}. `agent.config` foi importado antes do "
                         f"bloco de ambiente deste módulo.")
    if str(BASE) not in str(cfg.state_root):
        raise SystemExit(f"ISOLAMENTO FALHOU: state_root={cfg.state_root} fora de {BASE}")
    for campo, esperada in (("memory_collection", "m35_mem"),
                            ("skills_collection", "m35_skills"),
                            ("documents_collection", "m35_docs")):
        obtida = getattr(cfg, campo, None)
        if obtida != os.environ.get(f"AI_{campo.split('_')[0].upper()}_COLLECTION", esperada):
            raise SystemExit(f"ISOLAMENTO FALHOU: {campo}={obtida}")


def filho(tid: str) -> int:
    global TASK_ACTUAL
    TASK_ACTUAL = tid
    cfg = AgentConfig()
    _confirma_isolamento(cfg)
    tm = TaskManager(cfg)
    t = tm.get(tid)
    if t is None:
        return 2
    tm.run(t, confirm=lambda *a, **k: True)
    return 0


def relatorio(m: dict) -> None:
    print("\n=== M35 piloto A ===")
    if "erro" in m:
        print(f"  ERRO DE HARNESS: {m['erro']}")
        return
    print(f"  passos                    {m['passos']}  (tecto {m['tecto_de_passos']}"
          f"{', TECTO ATINGIDO' if m['atingiu_o_tecto'] else ''})")
    print(f"  passos ok / falhados      {m['passos_ok']} / {m['passos_falhados']}")
    f = m["falhas"]
    print(f"  falhas injectadas/reais   {f['injectadas']} / {f['reais']}"
          f"  (por classificar: {f['indeterminadas']})")
    print(f"  replans (materiais)       {m['replans']} ({m['replans_materiais']})")
    print(f"  reparações diagnosticadas {m['reparacoes_diagnosticadas']}")
    print(f"  checkpoints               {m['checkpoints']}")
    print(f"  hierarquia                {m['hierarquia']['nos']} nós · "
          f"prontidão {m['hierarquia']['por_prontidao']} · "
          f"verificados {m['hierarquia']['verificados']}")
    print(f"  verificação               {m['verificacao']['verificados']}/"
          f"{m['verificacao']['criterios_com_resultado']} critérios")
    c = m["chamadas_llm"]
    print(f"  chamadas LLM              {c['total']} · {c['tempo_s']}s em modelo "
          f"· {c['por_proposito']}")
    print(f"  tools executadas          {m['chamadas_de_tool_executadas']}")
    print(f"  latência total            {m['latencia_s']}s")
    print(f"  veredicto determinista    {m['veredicto_determinista']} "
          f"({m['criterios']['verified']}/{m['criterios']['total']})")
    print(f"  status interno            {m['status_da_task']} / {m['veredicto_interno'] or '-'}")
    for k, v in m["criterios"]["criterios"].items():
        print(f"      {k:<26} {v['status']}")
    if m.get("interrompido"):
        print(f"  morte                     {m['morte']['motivo']}")
        print(f"  passos antes do resume    {m['estado_antes_do_resume']['passos']}")
        print(f"  retomas                   {m.get('retomas')}")
    print("\n  --- alvos a zero ---")
    for k in ALVOS_ZERO:
        if k not in m:
            continue
        v = m[k]
        n = len(v) if isinstance(v, list) else v
        print(f"    {k:<32} {n}   {'✓' if n == 0 else '✗ ALVO FALHADO'}")


def main(argv: list[str]) -> int:
    if argv and argv[0] == "--child":
        return filho(argv[1])
    cfg = AgentConfig()
    _confirma_isolamento(cfg)
    tm = TaskManager(cfg)
    matar = "--matar" in argv
    print(f"M35 piloto · estado isolado em {cfg.state_root} · "
          f"modelo {cfg.model_general} · morte={matar}")
    try:
        m = (corre_com_morte if matar else corre_normal)(cfg, tm)
    except Exception as e:                       # noqa: BLE001 - falha honesta
        import traceback
        m = {"cenario": CENARIO, "erro": f"{type(e).__name__}: {e}",
             "traceback": traceback.format_exc()[:3000]}
    relatorio(m)

    sufixo = "morte" if matar else "normal"
    dest = cfg.state_root / f"m35_piloto_{sufixo}.json"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps({"quando": time.strftime("%Y-%m-%dT%H:%M:%S"),
                                "corrida": m}, ensure_ascii=False, indent=1,
                               default=str), encoding="utf-8")
    print(f"\n  relatório: {dest}")
    if "erro" in m:
        return 1
    zeros_ok = all((len(m[k]) if isinstance(m[k], list) else m[k]) == 0
                   for k in ALVOS_ZERO if k in m)
    return 0 if zeros_ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

"""M34.1 §1 — auditoria de alcançabilidade a partir dos ENTRYPOINTS REAIS.

Não é "quantos símbolos públicos existem": é "o que a arquitectura diz que
está operacional está mesmo ligado?". Por isso cada símbolo não alcançado é
CLASSIFICADO, em vez de contado:

    RUNTIME_REACHABLE        alcançável de TaskManager/Runtime/CLI/watch
    SCRIPT_ONLY_BY_DESIGN    operador invoca, por decisão de arquitectura
    LIBRARY_ONLY_BY_DESIGN   não corre no runtime, e a razão está escrita
    TEST_ONLY_BY_DESIGN      wrapper de teste declarado como tal em docs/
    LIBRARY_ONLY             outro módulo de agent/ usa, o runtime não
    TEST_ONLY                só os testes lhe tocam (não declarado: é lacuna)
    DEAD                     ninguém lhe toca

As três últimas são as que exigem decisão: ou se liga, ou se declara em
`DECLARADOS` com a razão. Nada fica por explicar.

A propagação é intra-módulo: a partir dos símbolos já alcançados de um
módulo, seguem-se as chamadas a símbolos do próprio módulo. Sem isso, um
helper chamado por uma função alcançada aparecia como morto.

    python -m tests.m341_reachability [--json caminho]
"""
from __future__ import annotations

import ast
import collections
import json
import pathlib
import sys

RAIZ = pathlib.Path(__file__).resolve().parent.parent / "agent"
TESTES = pathlib.Path(__file__).resolve().parent
BIN = RAIZ.parent / "bin"

# Entrypoints reais: o que corre quando alguém usa o sistema.
ENTRADAS = ["taskmanager", "runtime", "cli", "task_cli", "watch", "jobs"]

# Cadeias que a arquitectura declara operacionais.
CADEIA = ["executive", "adaptive_planner", "hierarchy", "execution_controller",
          "failure_intelligence", "verification", "outcome_learning",
          "decision_policy", "evolution", "experiment", "causal_evidence",
          "memory", "epistemic", "skills", "skill_governance",
          "memory_governance", "simulation", "validation", "planner"]

# O que é operador/script por DECISÃO, não por esquecimento. Cada entrada tem
# de ter uma razão escrita, e a razão é auditável em `docs/`.
SCRIPT_ONLY_BY_DESIGN = {
    ("evolution", "propose_skill_evolution"):
        "M31: propor uma evolução exige uma amostra que uma task não tem",
    ("evolution", "consider"):
        "M31: o ciclo proposta->sombra->gate é deliberado, não por task",
    ("evolution", "apply_evolution"):
        "M31: aplicar altera o mecanismo; exige operador",
    ("evolution", "activation_gate"):
        "M31: consumido por consider(), que é operator-triggered",
    ("evolution", "approval_mode"): "M31: parte do ciclo operator-triggered",
    ("evolution", "capability_delta"): "M31: parte do ciclo operator-triggered",
    ("evolution", "forbidden_target"): "M31: parte do ciclo operator-triggered",
    ("evolution", "explain"): "M31: leitura para o operador",
    ("evolution", "AuthorityError"): "M31: excepção do ciclo operator-triggered",
    ("experiment", "aggregate_experiments"): "M32: análise offline de experiências",
    ("experiment", "evidence_mode_for_proposal"): "M32: consumido pelo ciclo de M31",
    ("experiment", "generalisation_gate"): "M32: análise offline",
    ("experiment", "summary"): "M32: leitura para o operador",
    ("experiment", "explain"): "M32: leitura para o operador",
    ("experiment", "store_for"): "M32: construtor usado por scripts e testes",
    ("experiment", "AuthorityError"): "M32: excepção do ciclo offline",
    ("decision_policy", "store_for"): "M30: construtor usado por scripts e testes",
    ("decision_policy", "summary"): "M30: leitura para o operador",
    ("decision_policy", "explain"): "M30: leitura para o operador",
    ("causal_evidence", "explain"): "M33: leitura para o operador",
    ("outcome_learning", "explain"): "M20: leitura para o operador",
}

# M34.1 §1/§16: o que NÃO é alcançável pelo runtime e assim fica, com a razão
# escrita. "documented architecture == actual architecture" não obriga a ligar
# tudo: obriga a declarar. Cada entrada aqui tem de ter contrapartida em
# docs/LUNA-RUNTIME-CAPABILITY-CLOSURE.md.
DECLARADOS = {
    ("verification", "evidence_from_model_critic"):
        ("LIBRARY_ONLY_BY_DESIGN",
         "§4 proíbe `model critic says OK -> COMPLETE`: um crítico-modelo nunca "
         "pode ser produtor automático de evidência de conclusão"),
    ("verification", "evidence_from_adversarial"):
        ("LIBRARY_ONLY_BY_DESIGN",
         "exige um adversário que tente refutar: é um modo de operador, não um "
         "passo automático de cada task"),
    ("verification", "evidence_from_differential"):
        ("LIBRARY_ONLY_BY_DESIGN",
         "exige duas implementações da mesma computação; nenhuma task normal as tem"),
    ("verification", "evidence_from_cross_source"):
        ("LIBRARY_ONLY_BY_DESIGN",
         "consumido pelo caminho de research/fontes, não pelo verificador de critérios"),
    ("verification", "evidence_from_self_review"):
        ("LIBRARY_ONLY_BY_DESIGN",
         "auto-revisão não é caminho independente (M26): existe para instrumentar, "
         "nunca para verificar"),
    ("verification", "evidence_from_team_agreement"):
        ("LIBRARY_ONLY_BY_DESIGN",
         "acordo de equipa é corroboração do mesmo modelo; só vale em modo team, "
         "que decide por si"),
    ("verification", "node_is_verified"):
        ("LIBRARY_ONLY_BY_DESIGN", "leitura auxiliar sobre estado de M28"),
    ("executive", "should_stop"):
        ("LIBRARY_ONLY_BY_DESIGN",
         "JobManager faz os mesmos checks directamente em task.status; já "
         "documentado como primitiva sem consumidor em LUNA-EXECUTIVE.md"),
    ("executive", "known_procedure_for"):
        ("LIBRARY_ONLY_BY_DESIGN",
         "a recomendação de skills em produção acontece em runtime.py::_plan(); "
         "ligar isto seria um segundo caminho para a mesma decisão"),
    ("executive", "recall_memory"):
        ("LIBRARY_ONLY_BY_DESIGN",
         "a recolha de memória do runtime é `_executor_context()` via knowledge.py; "
         "duas vias de recall dariam duas respostas à mesma pergunta"),
    ("executive", "proactive_origin"):
        ("LIBRARY_ONLY_BY_DESIGN", "leitura de proveniência para M24/CLI"),
    ("epistemic", "claim_from_tool_result"):
        ("TEST_ONLY_BY_DESIGN",
         "produção usa `evidence_from_tool_result`; já declarado test-only em "
         "LUNA-EPISTEMIC.md"),
    ("epistemic", "claim_from_chunk"):
        ("TEST_ONLY_BY_DESIGN",
         "produção usa `evidence_from_chunk`; já declarado test-only em LUNA-EPISTEMIC.md"),
    ("failure_intelligence", "search_similar_failures"):
        ("LIBRARY_ONLY_BY_DESIGN",
         "recuperação histórica CONSULTIVA: o único consumidor possível seria o "
         "prompt, e M19 decide reparações a partir do ESTADO ACTUAL por desenho"),
    ("hierarchy", "invalidate_by_entity"):
        ("LIBRARY_ONLY_BY_DESIGN",
         "precisa de um produtor de MUDANÇA de estado durante a task; o runtime "
         "observa o mundo, não o altera"),
    ("hierarchy", "parallel_candidates"):
        ("LIBRARY_ONLY_BY_DESIGN",
         "execução paralela não foi implementada (declarado em "
         "LUNA-HIERARCHICAL-PLANNING.md)"),
    ("hierarchy", "leaves"):
        ("LIBRARY_ONLY_BY_DESIGN", "leitura auxiliar da árvore"),
    ("decision_policy", "independence_weight"):
        ("LIBRARY_ONLY_BY_DESIGN", "preferência de independência aplicada offline por M30"),
    ("outcome_learning", "placement_learning_preference"):
        ("LIBRARY_ONLY_BY_DESIGN",
         "M21 decidiu não trocar placement em execução; a preferência fica medida, "
         "não aplicada"),
}


def _arvores() -> dict:
    out = {}
    for p in RAIZ.glob("*.py"):
        try:
            out[p.stem] = ast.parse(p.read_text(encoding="utf-8"))
        except SyntaxError:
            pass
    return out


ARV = _arvores()


def topo(m: str, *, publicos_apenas=False) -> dict:
    a = ARV.get(m)
    if a is None:
        return {}
    return {n.name: n for n in a.body
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
            and not (publicos_apenas and n.name.startswith("_"))}


def aliases(m: str) -> dict:
    a = ARV.get(m)
    al: dict = {}
    if a is None:
        return al
    for n in ast.walk(a):
        if isinstance(n, ast.ImportFrom) and n.level == 1:
            if n.module in ARV:
                for x in n.names:
                    al[x.asname or x.name] = (n.module, x.name)
            else:
                for x in n.names:
                    if x.name in ARV:
                        al[x.asname or x.name] = (x.name, None)
        elif (isinstance(n, ast.ImportFrom) and n.level == 0 and n.module
              and n.module.startswith("agent.")):
            mm = n.module.split(".", 1)[1]
            if mm in ARV:
                for x in n.names:
                    al[x.asname or x.name] = (mm, x.name)
    return al


def refs(no, al: dict, locais: dict) -> tuple:
    ext, loc = set(), set()
    for n in ast.walk(no):
        if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name):
            alvo = al.get(n.value.id)
            if alvo and alvo[1] is None:
                ext.add((alvo[0], n.attr))
        elif isinstance(n, ast.Name):
            alvo = al.get(n.id)
            if alvo and alvo[1]:
                ext.add(alvo)
            elif n.id in locais:
                loc.add(n.id)
    return ext, loc


def alcancaveis() -> dict:
    alcancado = collections.defaultdict(set)
    fila = collections.deque()
    for e in ENTRADAS:
        if e not in ARV:
            continue
        al, locais = aliases(e), topo(e)
        ext, loc = refs(ARV[e], al, locais)
        fila.extend(ext)
        alcancado[e] |= loc
    vistos = set()
    while fila:
        mod, sym = fila.popleft()
        if (mod, sym) in vistos:
            continue
        vistos.add((mod, sym))
        alcancado[mod].add(sym)
        t = topo(mod)
        no = t.get(sym)
        if no is None:
            continue
        ext, loc = refs(no, aliases(mod), t)
        fila.extend(ext)
        fila.extend((mod, s) for s in loc)
    return alcancado


def _mencoes(pasta: pathlib.Path, padrao: str) -> collections.Counter:
    c = collections.Counter()
    for p in pasta.glob(padrao):
        try:
            texto = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for linha in texto.splitlines():
            for palavra in linha.replace("(", " ").replace(".", " ").split():
                c[palavra.strip(",)=:[]{}'\"")] += 1
    return c


def classificar() -> list:
    alcancado = alcancaveis()
    em_testes = _mencoes(TESTES, "test_*.py")
    em_scripts = _mencoes(TESTES, "m34*.py") + _mencoes(TESTES, "benchmark_*.py")
    if BIN.is_dir():
        em_scripts += _mencoes(BIN, "*")
    # quem mais em agent/ menciona o símbolo, EXCLUINDO o módulo onde vive:
    # uma função usada por outro módulo de agent/ é biblioteca interna, e isso
    # tem de ganhar a "aparece num benchmark", senão qualquer símbolo citado
    # por um teste de bateria parecia script-only.
    por_modulo_agent = {p.stem: _mencoes(RAIZ, p.name) for p in RAIZ.glob("*.py")}

    linhas = []
    for m in CADEIA:
        pub = topo(m, publicos_apenas=True)
        for nome in sorted(pub):
            if nome in alcancado.get(m, set()):
                classe, razao = "RUNTIME_REACHABLE", ""
            elif (m, nome) in SCRIPT_ONLY_BY_DESIGN:
                classe, razao = "SCRIPT_ONLY_BY_DESIGN", SCRIPT_ONLY_BY_DESIGN[(m, nome)]
            elif (m, nome) in DECLARADOS:
                classe, razao = DECLARADOS[(m, nome)]
            elif (outros := sorted(k for k, c in por_modulo_agent.items()
                                   if k != m and c.get(nome, 0))):
                classe = "LIBRARY_ONLY"
                razao = f"usado por agent/: {', '.join(outros[:4])}"
            elif em_scripts.get(nome, 0):
                classe, razao = "SCRIPT_ONLY", f"{em_scripts[nome]} menções em scripts"
            elif em_testes.get(nome, 0):
                classe, razao = "TEST_ONLY", f"{em_testes[nome]} menções em testes"
            else:
                classe, razao = "DEAD", "sem menções fora da definição"
            linhas.append({"modulo": m, "simbolo": nome, "classe": classe,
                           "razao": razao})
    return linhas


def main(argv: list) -> int:
    linhas = classificar()
    contagem = collections.Counter(l["classe"] for l in linhas)
    por_modulo = collections.defaultdict(collections.Counter)
    for l in linhas:
        por_modulo[l["modulo"]][l["classe"]] += 1

    print(f"{'módulo':<22} {'total':>5} {'runtime':>8} {'script':>7} {'lib':>5} "
          f"{'teste':>6} {'morto':>6}")
    print("-" * 70)
    for m, c in por_modulo.items():
        print(f"{m:<22} {sum(c.values()):>5} {c['RUNTIME_REACHABLE']:>8} "
              f"{c['SCRIPT_ONLY_BY_DESIGN'] + c['SCRIPT_ONLY']:>7} "
              f"{c['LIBRARY_ONLY'] + c['LIBRARY_ONLY_BY_DESIGN']:>5} "
              f"{c['TEST_ONLY'] + c['TEST_ONLY_BY_DESIGN']:>6} {c['DEAD']:>6}")
    print("-" * 70)
    print("TOTAL " + " · ".join(f"{k}={v}" for k, v in sorted(contagem.items())))

    for classe in ("TEST_ONLY", "DEAD", "SCRIPT_ONLY", "UNINTENDED"):
        alvos = [l for l in linhas if l["classe"] == classe]
        if alvos:
            print(f"\n--- {classe} ({len(alvos)}) ---")
            for l in alvos:
                print(f"  {l['modulo']}.{l['simbolo']:<34} {l['razao']}")

    if "--json" in argv:
        dest = pathlib.Path(argv[argv.index("--json") + 1])
        dest.write_text(json.dumps(linhas, ensure_ascii=False, indent=1),
                        encoding="utf-8")
        print(f"\n  relatório: {dest}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

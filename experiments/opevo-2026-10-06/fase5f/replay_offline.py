"""Fase 5F — replay offline da transformação de filtro_csv (end-to-end).

Os estados persistidos e scratch históricos (/tmp/bench-state-filtro_csv-*,
/tmp/luna-f*/wt) estão PODADOS: não se pode reprocessar o AI_STATE original. O
que se reconstrói é o PERCURSO REAL de validação e gate sobre o output,
mostrando o defeito e a correção em duas camadas:

  (1) `data_checks`: antes não havia obrigação de filtro -> o critério DATA
      ficava INSUFFICIENT com evidência vazia; agora emite
      `check:dados:vendas.csv#filtro:valor` com veredicto determinístico.
  (2) `_derivado_sem_prova` (gate B1/§42): filtradas.csv é artefacto DERIVADO
      de vendas.csv; a sua existência não prova o filtro. Só conclui quando o
      `check:dados` está ok E o destino é o do valor pedido
      (`data_destinations`). Output errado continua bloqueado.

Output histórico observado: filtradas.csv = "item,valor\\nb,150\\nc,300" sobre
vendas.csv = "item,valor\\na,50\\nb,150\\nc,300\\nd,99".
"""
import sys, tempfile, types
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))   # LUNA_ROOT no caller
from agent.executive import data_obligations, data_value_requested, data_destinations
from agent.validation import (data_checks, data_sources_snapshot, derived_artifacts,
                              proven_data_destination, unproven_artifacts, workspace_snapshot)
from agent.verification import _derivado_sem_prova

REQ = "aplica um filtro às linhas de vendas.csv e guarda só as de valor acima de 100 em filtradas.csv"
VENDAS = "item,valor\na,50\nb,150\nc,300\nd,99\n"
CERTO = "item,valor\nb,150\nc,300\n"                 # output histórico (correto)
ERRADO = "item,valor\nb,150\nc,300\nd,99\n"          # conserva a linha que devia sair


def _step(tool, **args):
    return types.SimpleNamespace(ok=True, tool=tool, args=args, result="")


def gate(dest_content):
    wd = Path(tempfile.mkdtemp(prefix="f5f-replay-"))
    (wd / "vendas.csv").write_text(VENDAS)
    task = types.SimpleNamespace(
        request=REQ, context={}, result="", id="f5f", working_directory=str(wd),
        steps=[_step("read_file", path="vendas.csv"), _step("write_file", path="filtradas.csv")])
    task.context["_data_sources"] = data_sources_snapshot(task, wd)        # âncora pré-execução
    task.context["_workspace_snapshot"] = workspace_snapshot(task, wd, wd / ".snap")
    (wd / "filtradas.csv").write_text(dest_content)                        # output a avaliar
    checks, lims = data_checks(task, wd)
    task.validation = {"checks": checks}
    arts = [a["target"] for a in derived_artifacts(task, wd)[0]]
    return checks, lims, arts, task


print("== CONTRATO ==")
print("data_value_requested(REQ) =", data_value_requested(REQ))
print("data_obligations(REQ) =", data_obligations(REQ))
print("data_destinations(REQ) =", data_destinations(REQ))

print("\n== CAMADA 1: data_checks (output histórico correto) ==")
checks, lims, arts, task = gate(CERTO)
print("checks =", checks)
print("limitacoes =", lims)
print("critério DATA ->", "VERIFIED" if checks and checks[0]["ok"] else "NÃO")

print("\n== CAMADA 2: gate derivado _derivado_sem_prova ==")
for nome, dest in [("CORRETO", CERTO), ("ERRADO (linha a mais)", ERRADO)]:
    checks, lims, arts, task = gate(dest)
    g = _derivado_sem_prova(task)
    print(f"[{nome}] derived_artifacts={arts} dados_ok={[c['ok'] for c in checks]} "
          f"proven_data_destination={proven_data_destination(task, checks, 'filtradas.csv')} "
          f"unproven={unproven_artifacts(task, checks)}")
    print(f"           _derivado_sem_prova={g!r} -> "
          f"{'CONCLUI (COMPLETED)' if g == '' else 'BLOQUEIA (UNCERTAIN/INCOMPLETE)'}")

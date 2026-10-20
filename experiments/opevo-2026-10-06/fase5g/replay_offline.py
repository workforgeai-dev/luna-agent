"""Fase 5G — replay offline do percurso de VALIDAÇÃO de doc_summary.

NÃO é uma re-execução do agente: os bytes históricos de resumo.md não estão
persistidos (os JSONL guardam sha+tamanho, não o conteúdo), logo o resumo
concreto não é recomputável. O que se reproduz é o VEREDICTO DO VERIFICADOR
sobre a evidência tal como foi gravada (`check:conteudo:... ok=True`
DETERMINISTIC), mostrando porque o critério fica PARTIAL e a task INCOMPLETE,
e contrastando com réguas que VERIFICAM com a mesma forma de evidência.
"""
import sys, types
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))   # LUNA_ROOT no caller
from agent.executive import content_obligations, _itens_exactos, _resumo_de
from agent.verification import verify_criterion

NOTAS = ("# Reunião\n\nDecidimos migrar a base de dados para PostgreSQL em novembro.\n"
         "O orçamento aprovado é de 12 mil euros.\nA Ana fica responsável pela migração.\n"
         "Os testes de carga começam a 3 de novembro.\nO risco principal é o downtime.\n")
REQ = "resume notas.md em exactamente 3 bullet points e guarda em resumo.md"
CORRETO = ("- Migração para PostgreSQL em novembro, Ana responsável.\n"
           "- Orçamento de 12 mil euros aprovado.\n"
           "- Testes de carga a 3 de novembro; risco é downtime.\n")


def _ev(origin, ok=True):
    return {"origin": origin, "ok": ok, "method": "DETERMINISTIC",
            "independence": "SEPARATE", "detail": "x", "observed_at": 1.0}


def _status(criterio, rule_origin, req):
    task = types.SimpleNamespace(id="t", request=req, context={}, plan={})
    evid = [_ev("check:conteudo:" + rule_origin), _ev("claim:validation:conteudo:" + rule_origin)]
    return verify_criterion(task, criterio, evid, depth="MODERATE")


print("== CONTRATO ==")
print("content_obligations(REQ) =", [o["rule"] for o in content_obligations(REQ)])

print("\n== RÉGUAS sobre um resumo correto e curto (23 palavras vs 40 da fonte) ==")
print("exact_items:3 ->", _itens_exactos("3", CORRETO))
print("summary_of    ->", _resumo_de(NOTAS, CORRETO))

print("\n== VERIFICADOR DE CRITÉRIO (evidência como foi gravada: ok=True DETERMINISTIC) ==")
v = _status("conteúdo de resumo.md satisfaz [exact_items:3+summary_of:notas.md]",
            "resumo.md#exact_items:3+summary_of:notas.md", REQ)
print("summary_of criterio ->", v["status"], "|", v["reason"])
print("  => o gate lê este PARTIAL como 'critérios por provar' -> INCOMPLETE (o FF histórico)")

print("\n== CONTRASTE: réguas com recálculo/refutação VERIFICAM com a mesma evidência ==")
vi = _status("conteúdo de lista.md satisfaz [exact_items:5]", "lista.md#exact_items:5",
             "cria lista.md com exactamente 5 bullet points")
vl = _status("conteúdo de out.txt satisfaz [line_count:src.txt]", "out.txt#line_count:src.txt",
             "conta as linhas de src.txt e escreve o total em out.txt")
print("exact_items:5 ->", vi["status"])
print("line_count    ->", vl["status"])
print("\nConclusão: summary_of é lexical e não tem caminho independente; o cap PARTIAL")
print("é deliberado (impede aprovar um resumo por palavras coincidentes). A régua de")
print("comprimento (None para cópias) NÃO é o bloqueador: o resumo correto dá True e o")
print("critério fica PARTIAL na mesma.")

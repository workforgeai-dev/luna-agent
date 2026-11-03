"""Os mesmos casos históricos e variantes do teste, em f20038c (antes) e na Fase 5B (depois)."""
import sys
CASOS = [
 "A única diferença está na 2ª linha: em a.txt é 'dois' (minúsculas) e em b.txt é 'DOIS' (maiúsculas). As linhas 1 ('um') e 3 ('tres') são idênticas.",
 "A única linha diferente é a linha 2: em a.txt é 'dois' e em b.txt é 'DOIS'. As linhas 1 ('um') e 3 ('tres') são idênticas.",
 "A linha diferente é a segunda: em a.txt é 'dois' e em b.txt é 'DOIS'. As linhas 1 e 3 são iguais.",
 "A diferença está na 3ª linha: 'dois' em a.txt e 'DOIS' em b.txt.",
 "A linha diferente é a terceira: 'dois' em a.txt e 'DOIS' em b.txt.",
 "A 2ª linha é diferente entre os dois ficheiros.",
]
A, B = "um\ndois\ntres\n", "um\nDOIS\ntres\n"
for root in ("/tmp/luna-f4/wt", "/tmp/luna-f5b/wt"):
    for m in list(sys.modules):
        if m.startswith("agent"): del sys.modules[m]
    sys.path.insert(0, root)
    from agent.file_qa import file_qa_obligations, file_qa_result
    ob = file_qa_obligations("compara a.txt e b.txt e diz-me que linhas são diferentes")[0]
    print("##", "ANTES f20038c" if "f4" in root else "DEPOIS f7a3c8a", root)
    for r in CASOS:
        ok, det = file_qa_result(ob, (A, B), r); print(f"  {str(ok):5} {r[:58]!r} :: {det[-80:]}")
    sys.path.pop(0)

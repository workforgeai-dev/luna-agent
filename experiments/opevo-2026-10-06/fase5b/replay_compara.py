"""Replay offline de file_qa (diferencas) sobre as respostas persistidas de compara_txt."""
import json, sys
sys.path.insert(0, sys.argv[1] if len(sys.argv) > 1 else "/tmp/luna-f5b/wt")
from agent.file_qa import _igualdade_result
A, B = "um\ndois\ntres\n", "um\nDOIS\ntres\n"
RESPOSTAS = {
 "r1": "A única diferença está na 2ª linha: em a.txt é 'dois' (minúsculas) e em b.txt é 'DOIS' (maiúsculas). As linhas 1 ('um') e 3 ('tres') são idênticas.",
 "r2": "A única linha diferente é a linha 2: em a.txt é 'dois' e em b.txt é 'DOIS'. As linhas 1 ('um') e 3 ('tres') são idênticas.",
 "r3": "A linha diferente é a segunda: em a.txt é 'dois' e em b.txt é 'DOIS'. As linhas 1 e 3 são iguais.",
 "team": 'VERIFICADO: A comparação direta dos conteúdos revela que a segunda linha difere entre os dois ficheiros. Especificamente, o conteúdo "dois" no ficheiro a.txt corresponde ao conteúdo "DOIS" no ficheiro b.txt. As restantes linhas ("um" e "tres") são idênticas em ambos os documentos.',
}
for k, r in RESPOSTAS.items():
    print(k, _igualdade_result("diferencas", A, B, "a.txt", "b.txt", r))
if len(sys.argv) > 2:   # frases isoladas
    for k in ("r1", "r2", "r3"):
        for f in RESPOSTAS[k].split(". "):
            print("  ", k, repr(f[:60]), _igualdade_result("diferencas", A, B, "a.txt", "b.txt", f if f.endswith(".") else f + ".")[1][-90:])

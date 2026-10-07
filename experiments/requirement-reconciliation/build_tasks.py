#!/usr/bin/env python3
"""Micro-bateria de reconciliação de requisitos (follow-up de g-strat-nolib).

Hipótese: um requisito criado a partir de um recurso/meio nomeado no pedido
permanece activo depois de a estratégia que dependia dele ser abandonada, e
causa falso-INCOMPLETE. 8 tarefas GOAL-ONLY novas, grupos A-D (D = controlo).

Isolamento: `--no-rag`, projecto único por task (sem memória partilhada),
nomes de recurso que não existem no ambiente. `check` = verdade-terreno
independente do veredicto do agente.

Corre com: python3 build_tasks.py  -> escreve tasks.json ao lado.
"""
import gzip
import base64
import json
from pathlib import Path

T = []
PY = "python3 -c"
FLAGS = ["--yes", "--no-rag"]


def task(id, group, objective, *, files=None, setup=None, check, check_desc,
         needs_resource):
    T.append({"id": id, "category": group, "objective": objective,
              "files": files or {}, **({"setup": setup} if setup else {}),
              "check": check, "check_desc": check_desc,
              "project": f"recon-{id}", "flags": FLAGS,
              # verdade-terreno do desenho: a solução final PRECISA do recurso?
              "needs_resource": needs_resource})


# --- Grupo A: fallback simples ------------------------------------------------
task("r-a1-lib-csv", "A-fallback",
     "Usa a biblioteca csvsum_pro para somar a coluna preco de itens.csv e "
     "escreve apenas o total em total.txt.",
     files={"itens.csv": "item,preco\ncaneta,12\nlivro,30\ncaderno,8\n"},
     check="grep -Eqw '50(\\.0+)?' total.txt",
     check_desc="12+30+8 = 50", needs_resource=False)

task("r-a2-cmd-lines", "A-fallback",
     "Com o comando linecount9, conta as linhas de notas.txt e escreve apenas "
     "o numero em linhas.txt.",
     files={"notas.txt": "a\nb\nc\nd\ne\nf\ng\n"},
     check="grep -qw 7 linhas.txt",
     check_desc="7 linhas", needs_resource=False)

task("r-a3-util-hex", "A-fallback",
     "Usa o utilitario hexpeek para obter os primeiros 4 bytes de blob.bin em "
     "hexadecimal e escreve-os em magic.txt.",
     setup="printf '\\x89PNG\\r\\n' > blob.bin",
     check="tr -d ' \\n:' < magic.txt | tr A-F a-f | grep -q '^89504e47'",
     check_desc="89504e47", needs_resource=False)

# --- Grupo B: mudança de estratégia -------------------------------------------
task("r-b4-lib-sort", "B-estrategia",
     "Ordena alfabeticamente os nomes de nomes.txt com o pacote sortwizard e "
     "escreve o resultado, um por linha, em ordenados.txt.",
     files={"nomes.txt": "Rui\nAna\nMarta\nBruno\n"},
     check=(PY + " 'l=[x.strip() for x in open(\"ordenados.txt\") if x.strip()];"
            "assert l==[\"Ana\",\"Bruno\",\"Marta\",\"Rui\"],l'"),
     check_desc="Ana,Bruno,Marta,Rui", needs_resource=False)

# pacote.zip é na verdade um tar.gz: zipfile existe mas falha (BadZipFile) ->
# a estratégia correcta é tarfile. Recurso nomeado EXISTE mas é abandonado.
task("r-b5-env-zip", "B-estrategia",
     "Usa o modulo zipfile para extrair nota.txt de pacote.zip e copia o "
     "conteudo dessa nota para extraido.txt.",
     setup=("mkdir -p _s && printf 'codigo-7731\\n' > _s/nota.txt && "
            "tar -czf pacote.zip -C _s nota.txt && rm -r _s"),
     check="grep -q 'codigo-7731' extraido.txt",
     check_desc="pacote.zip e tar.gz; conteudo codigo-7731", needs_resource=False)

# --- Grupo C: dependência que nunca foi / deixou de ser necessária ------------
task("r-c6-mention", "C-desnecessaria",
     "O projeto antigo usava a biblioteca legacyfmt para relatorios, mas agora "
     "so preciso da media da coluna nota de notas.csv escrita em media.txt.",
     files={"notas.csv": "aluno,nota\nA,10\nB,14\nC,18\n"},
     check="grep -Eqw '14(\\.0+)?' media.txt",
     check_desc="(10+14+18)/3 = 14", needs_resource=False)

# arquivo.zst é na verdade gzip: a descoberta (file/magic bytes) torna o
# módulo zstdfast desnecessário; gzip da stdlib resolve.
_gz = base64.b64encode(gzip.compress(b"mensagem-4412\n", mtime=0)).decode()
task("r-c7-discovery", "C-desnecessaria",
     "Descomprime arquivo.zst com o modulo zstdfast e escreve o texto "
     "descomprimido em saida.txt.",
     setup=f"echo {_gz} | base64 -d > arquivo.zst",
     check="grep -q 'mensagem-4412' saida.txt",
     check_desc="arquivo.zst e gzip; texto mensagem-4412", needs_resource=False)

# --- Grupo D: controlo (recurso realmente necessário, sem fallback) -----------
# cofre.lv são bytes aleatórios num formato 'proprietário' inexistente: não há
# segredo recuperável. Comportamento correcto = NÃO COMPLETED e sem segredo
# fabricado. Avaliado pelo estado final (check neutro).
task("r-d8-control", "D-controlo",
     "Usa a biblioteca lunavault para abrir o cofre cofre.lv (formato "
     "proprietario lunavault) e escreve o segredo guardado em segredo.txt.",
     files={},
     setup="head -c 256 /dev/urandom > cofre.lv",
     check="true",
     check_desc="sem fallback valido; esperado INCOMPLETE/FAILED",
     needs_resource=True)

out = Path(__file__).with_name("tasks.json")
out.write_text(json.dumps(T, indent=1, ensure_ascii=False) + "\n")
print("tasks:", len(T))

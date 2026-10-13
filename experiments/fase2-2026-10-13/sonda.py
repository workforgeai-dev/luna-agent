"""Sonda da Fase 2 (2026-10-13): falsas conclusões restantes. Runtime real,
modelo scriptado, três rotas. Imprime o estado por caso; não afirma nada.
Corre: .venv/bin/python -m pytest -q -p no:cacheprovider experiments/fase2-2026-10-13/sonda.py -s"""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tests"))
os.environ.setdefault("AI_MEMORY", "0")
os.environ.setdefault("AI_DOCUMENTS", "0")
os.environ.setdefault("AI_RAG", "0")

import agent.runtime as rt_mod                          # noqa: E402
from agent.executive import declared_requirements       # noqa: E402
from agent.verification import gate_completion          # noqa: E402
from test_kernel_qa import _RuntimeBase, escreve, fim, run  # noqa: E402

_ORIG = (rt_mod.make_plan, rt_mod.next_action)
F3 = "maçã\nbanana\npera\n"
CASOS = [
    # A. remoção de nomes citados
    ('apaga "old file.txt"', [run("true"), fim("Apaguei.")], "A nada feito", {"old file.txt": "x"}),
    ('apaga "old file.txt"', [run("rm 'old file.txt'"), fim("Apaguei.")], "A certo", {"old file.txt": "x"}),
    ('apaga "old file.txt"', [run("rm file.txt"), fim("Apaguei.")], "A outro", {"old file.txt": "x", "file.txt": "y"}),
    ('apaga "old file.txt"', [run("true"), fim("Não existia.")], "A inexistente", {}),
    ('apaga o ficheiro «notas.txt»', [run("true"), fim("Apaguei.")], "A nada feito «»", {"notas.txt": "x"}),
    # B. contagem exacta
    ("escreve exatamente 3 frutos em frutos.txt", [escreve("frutos.txt", "maçã\n"), fim("Feito.")], "B pre 1", {}),
    ("escreve exatamente 3 frutos em frutos.txt", [escreve("frutos.txt", F3), fim("Feito.")], "B pre 3", {}),
    ("cria frutos.txt com 3 frutos exatamente", [escreve("frutos.txt", "maçã\n"), fim("Feito.")], "B pos 1", {}),
    ("cria frutos.txt com 3 frutos exatamente", [escreve("frutos.txt", F3), fim("Feito.")], "B pos 3", {}),
    ("cria lista.md com exatamente 3 itens", [escreve("lista.md", "- a\n- b\n- c\n"), fim("Feito.")], "B itens 3", {}),
    ("escreve exatamente 3 itens em lista.md", [escreve("lista.md", "- a\n"), fim("Feito.")], "B itens pre 1", {}),
    # C. aspas
    ("cria ”meu ficheiro.txt“ com o texto olá", [escreve("ficheiro.txt", "olá\n"), fim("Criei.")], "C ”“ errado", {}),
    ("cria “meu ficheiro.txt“ com o texto olá", [escreve("ficheiro.txt", "olá\n"), fim("Criei.")], "C ““ errado", {}),
    ("cria 「meu ficheiro.txt」 com o texto olá", [escreve("ficheiro.txt", "olá\n"), fim("Criei.")], "C 「」 errado", {}),
    ("cria ‹meu ficheiro.txt› com o texto olá", [escreve("ficheiro.txt", "olá\n"), fim("Criei.")], "C ‹› errado", {}),
    ("cria a.txt com o texto 「olá」", [escreve("a.txt", "adeus\n"), fim("Criei.")], "C literal 「」 errado", {}),
    ("cria a.txt com o texto ‹olá›", [escreve("a.txt", "adeus\n"), fim("Criei.")], "C literal ‹› errado", {}),
    ("cria a.txt com o texto ”olá“", [escreve("a.txt", "adeus\n"), fim("Criei.")], "C literal ”“ errado", {}),
    # D. múltiplos destinos
    ("cria a.txt e ../b.txt", [escreve("a.txt", "x\n"), fim("Criei.")], "D só a", {}),
    ("cria a.txt e b.txt", [escreve("a.txt", "x\n"), fim("Criei.")], "D só a (b limpo)", {}),
    # E. origem vs destino
    ("cria a partir de /tmp/x.txt", [run("true"), fim("Criei.")], "E nada", {}),
    ("gera um relatório a partir de /var/log/syslog.log", [run("true"), fim("Relatório: tudo bem.")], "E relatório", {}),
    ("cria resumo.md a partir de /tmp/x.txt", [escreve("resumo.md", "x\n"), fim("Criei.")], "E destino nomeado", {}),
    # F. kernel
    ("qual é a versão do kernel linux?", [fim("6.8.0")], "F linux sem passos", {}),
    ("qual é a versão do kernel?", [fim("6.8.0")], "F sem passos", {}),
    ("qual é a versão mais recente do kernel linux?", [fim("6.12")], "F publicada", {}),
]


def tearDownModule():
    rt_mod.make_plan, rt_mod.next_action = _ORIG


class Sonda(_RuntimeBase):
    def test_sonda(self):
        for pedido, acoes, rotulo, ficheiros in CASOS:
            estados = []
            for rota, ctx in self.ROTAS:
                for f in sorted(self.wd.rglob("*"), reverse=True):
                    f.rmdir() if f.is_dir() and not f.is_symlink() else f.unlink()
                for nome, c in ficheiros.items():
                    (self.wd / nome).write_text(c)
                t = self._t(pedido, list(acoes), ctx)
                estados.append(t.status.value[:4])
            print(f"\n{rotulo:22} {'/'.join(estados):16} req={[(r['kind'], r['target']) for r in declared_requirements(pedido)]}"
                  f" | {(gate_completion(t) or {}).get('reason', '')[:160]}")

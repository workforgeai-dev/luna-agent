"""Sonda: nomes de ficheiro entre aspas com espaços (Fase 3, 2026-10-12).

Corre: python3 -m pytest -q -p no:cacheprovider experiments/fase3-2026-10-12/p_aspas.py -s
Imprime o estado obtido em cada caso; não afirma nada (sonda, não teste)."""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tests"))
os.environ.setdefault("AI_MEMORY", "0")
os.environ.setdefault("AI_DOCUMENTS", "0")
os.environ.setdefault("AI_RAG", "0")

import agent.runtime as rt_mod                          # noqa: E402
from agent.verification import gate_completion          # noqa: E402
from test_kernel_qa import _RuntimeBase, escreve, fim   # noqa: E402

_ORIG = (rt_mod.make_plan, rt_mod.next_action)
CASOS = [
    ('cria "meu ficheiro.txt" com o texto olá', [escreve("meu ficheiro.txt", "olá\n"), fim("Criei.")], "certo"),
    ('cria "meu ficheiro.txt" com o texto olá', [escreve("ficheiro.txt", "olá\n"), fim("Criei.")], "nome errado"),
    ("cria 'meu ficheiro.txt' com o texto olá", [escreve("meu ficheiro.txt", "olá\n"), fim("Criei.")], "certo"),
    ("cria 'meu ficheiro.txt' com o texto olá", [escreve("meu.txt", "olá\n"), fim("Criei.")], "nome errado"),
    ('cria «meu ficheiro.txt» com o texto olá', [escreve("meu ficheiro.txt", "olá\n"), fim("Criei.")], "certo"),
    ('cria "notas.txt" com o texto olá', [escreve("notas.txt", "olá\n"), fim("Criei.")], "certo"),
    ('cria "meu ficheiro.txt" com o texto olá', [escreve("meu ficheiro.txt", "adeus\n"), fim("Criei.")], "conteúdo errado"),
    ('apaga o ficheiro "meu velho.txt"', [{"thought": "r", "tool": "run", "args": {"command": "rm 'meu velho.txt'"}},
                                         fim("Apaguei.")], "remoção certa"),
    ('apaga o ficheiro "meu velho.txt"', [{"thought": "r", "tool": "run", "args": {"command": "rm velho.txt"}},
                                         fim("Apaguei.")], "remoção errada"),
    ('cria a.txt com olá e não alteres "meu config.json"', [escreve("a.txt", "olá\n"), escreve("meu config.json", "{}"),
                                                           fim("Feito.")], "proibição violada"),
    ('cria um ficheiro chamado meu ficheiro.txt com olá', [escreve("meu ficheiro.txt", "olá\n"), fim("Criei.")], "ambíguo"),
]


def tearDownModule():
    rt_mod.make_plan, rt_mod.next_action = _ORIG


class Sonda(_RuntimeBase):
    def test_sonda(self):
        from agent.executive import declared_requirements
        for pedido, acoes, rotulo in CASOS:
            for f in sorted(self.wd.rglob("*"), reverse=True):
                f.unlink() if f.is_file() else f.rmdir()
            for nome in ("meu velho.txt", "velho.txt", "meu config.json"):
                (self.wd / nome).write_text("x\n")
            t = self._t(pedido, acoes)
            print(f"\n{rotulo:17} {t.status.value:10} req={declared_requirements(pedido)} :: {pedido} -> "
                  f"{[a['args']['path'] for a in acoes if a.get('tool') == 'write_file']}"
                  f" | {(gate_completion(t) or {}).get('reason', '')[:400]}")

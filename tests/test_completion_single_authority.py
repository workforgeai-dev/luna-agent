"""PHASE A.5 — autoridade ÚNICA de conclusão (2026-09-30).

`task.status = TaskState.COMPLETED` só pode nascer num sítio: o retorno de
`AgentRuntime._estado_terminal`, o contrato de conclusão M36.1 que lê a
verificação e aplica os três chãos de INCOMPLETE ("ausência de prova não é
prova de sucesso"). Qualquer atribuição LITERAL de COMPLETED a um `.status`
noutro ponto seria um caminho de conclusão paralelo que contorna esse contrato.

Este teste trava esse caminho estruturalmente (mesmo padrão AST de
test_closeout_authority.py::FronteiraEstatica): não afirma que o contrato está
correcto — isso vive em test_m36_completion_contract — afirma que NÃO EXISTE
uma segunda porta para COMPLETED.
"""
import ast
import unittest
from pathlib import Path

AGENT = Path(__file__).resolve().parent.parent / "agent"


def _atribuicoes_status_completed() -> list[str]:
    """Atribuições `<x>.status = <expr que contém TaskState.COMPLETED literal>`."""
    hits: list[str] = []
    for f in sorted(AGENT.glob("*.py")):
        tree = ast.parse(f.read_text(encoding="utf-8"))
        for n in ast.walk(tree):
            if not isinstance(n, (ast.Assign, ast.AnnAssign)):
                continue
            if n.value is None:
                continue
            tem_completed = any(
                isinstance(a, ast.Attribute) and a.attr == "COMPLETED"
                and isinstance(a.value, ast.Name) and a.value.id == "TaskState"
                for a in ast.walk(n.value))
            if not tem_completed:
                continue
            targets = n.targets if isinstance(n, ast.Assign) else [n.target]
            for t in targets:
                if isinstance(t, ast.Attribute) and t.attr == "status":
                    hits.append(f"{f.name}:{n.lineno}")
    return hits


class AutoridadeUnicaDeConclusao(unittest.TestCase):
    def test_nenhuma_atribuicao_literal_de_completed_a_status(self):
        hits = _atribuicoes_status_completed()
        self.assertEqual([], hits,
                         "COMPLETED atribuído a .status fora de _estado_terminal: "
                         + ", ".join(hits))

    def test_estado_terminal_e_a_unica_fonte_de_completed(self):
        # a autoridade existe e produz COMPLETED, e o runtime liga o status ao
        # seu retorno — se isto partir, o teste acima deixa de ter sentido.
        rt = ast.parse((AGENT / "runtime.py").read_text(encoding="utf-8"))
        fn = next((n for n in ast.walk(rt) if isinstance(n, ast.FunctionDef)
                   and n.name == "_estado_terminal"), None)
        self.assertIsNotNone(fn, "_estado_terminal desapareceu")
        retorna_completed = any(
            isinstance(r, ast.Return) and r.value is not None
            and any(isinstance(a, ast.Attribute) and a.attr == "COMPLETED"
                    and isinstance(a.value, ast.Name) and a.value.id == "TaskState"
                    for a in ast.walk(r.value))
            for r in ast.walk(fn))
        self.assertTrue(retorna_completed, "_estado_terminal não retorna COMPLETED")

    def test_status_ligado_ao_retorno_de_estado_terminal(self):
        rt = ast.parse((AGENT / "runtime.py").read_text(encoding="utf-8"))
        ligacoes = [n for n in ast.walk(rt) if isinstance(n, ast.Assign)
                    and any(isinstance(t, ast.Attribute) and t.attr == "status"
                            for t in n.targets)
                    and any(isinstance(c, ast.Call) and isinstance(c.func, ast.Attribute)
                            and c.func.attr == "_estado_terminal"
                            for c in ast.walk(n.value))]
        self.assertEqual(1, len(ligacoes),
                         "esperava exactamente uma ligação status = _estado_terminal(...)")


if __name__ == "__main__":
    unittest.main()

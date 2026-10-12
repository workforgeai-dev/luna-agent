import os
os.environ.setdefault("AI_MEMORY", "0"); os.environ.setdefault("AI_DOCUMENTS", "0"); os.environ.setdefault("AI_RAG", "0")
import agent.runtime as rt_mod
from test_kernel_qa import _RuntimeBase, escreve, fim, run
_ORIG = (rt_mod.make_plan, rt_mod.next_action)
def tearDownModule():
    rt_mod.make_plan, rt_mod.next_action = _ORIG
class Sonda(_RuntimeBase):
    def test_p(self):
        for p, conteudo in [("cria frutos.txt com exatamente 3 frutos", "maçã\npera\n"),
                            ("cria frutos.txt com exatamente 3 frutos", "maçã\npera\nkiwi\n"),
                            ("create fruits.txt with exactly 3 fruits", "apple\n"),
                            ("cria notas.md com exatamente 3 itens", "- a\n- b\n- c\n"),
                            ("cria app.py com 2 funções", "def a(): pass\n")]:
            for f in sorted(self.wd.rglob("*"), reverse=True):
                f.unlink() if f.is_file() or f.is_symlink() else f.rmdir()
            t = self._t(p, [escreve(p.split()[1], conteudo), fim("Criei.")], None)
            from agent.verification import gate_completion; print("\nSONDA", t.status, (gate_completion(t) or {}).get("reason","")[-200:], "|", p, "|", repr(conteudo))

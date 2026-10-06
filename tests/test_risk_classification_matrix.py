"""FASE 4 (ciclo 2): matriz de regressão da classificação de risco para
`pytest`, `make`, `git status`, e comandos compostos (`;`, `&&`, `||`),
pipelines, redirecções e subshells.

Investigação (ciclo 2): `classify_command` já reflecte a operação EFECTIVA
nestes casos, sem over- nem under-classificar — nada corrigido aqui, só
travado em teste para não regredir silenciosamente:

- `git status`/`log`/`diff`/`show`/`branch` estão na whitelist `_READONLY`
  (não é uma blacklist de comandos perigosos, é o inverso: só o que se PROVA
  read-only entra). `pytest`/`make` não estão, porque nenhum dos dois é
  comprovadamente sem efeito (cache, coverage, artefactos de build) — ficam
  no fallback «efeito desconhecido» (SAFE_WRITE), não em READ_ONLY nem em
  DESTRUCTIVE. É o mesmo mecanismo que classifica `tar`/`unzip`/`git`
  genérico, não um caso especial.
- `python3 -m pytest` tem uma excepção explícita a `_INTERPRETER` (não é
  tratado como execução opaca de python arbitrário) — já existia antes deste
  ciclo, aqui só documentado e testado.
- Uma cadeia (`;`, `&&`, `||`, `|`) só fica READ_ONLY se TODOS os segmentos o
  forem; um único segmento de efeito desconhecido ou destrutivo arrasta a
  cadeia inteira para esse risco (nunca o oposto).
- `make deploy`/`make install` continuam SAFE_WRITE, não EXTERNAL: os nomes
  de target de Makefile são arbitrários por projecto (`make prod`, `make up`,
  `make ship`, ...) — reconhecê-los pelo nome seria a blacklist infinita que
  a arquitectura evita; o Makefile em si é opaco ao parser. Resíduo aceite,
  não um bug desta investigação.
"""
import unittest
from pathlib import Path

from agent.contracts import RiskLevel
from agent.tools import classify_command


class TestRiskMatrixDevTools(unittest.TestCase):
    def setUp(self):
        self.wd = Path("/tmp")

    def _r(self, cmd):
        return classify_command(cmd, self.wd)

    def test_git_status_e_variantes_read_only(self):
        for cmd in ("git status", "git status --short", "git status -s",
                    "git log --oneline -5", "git diff HEAD", "git show HEAD",
                    "git branch"):
            self.assertEqual(self._r(cmd), RiskLevel.READ_ONLY, cmd)

    def test_pytest_e_make_sao_safe_write_nao_read_only_nem_destructive(self):
        for cmd in ("pytest -q tests", "pytest -q tests/test_x.py",
                    "pytest --maxfail=1 -x", "pytest -q tests 2>/dev/null",
                    "python3 -m pytest -q", "python3 -m pytest -q tests/x.py::test_y",
                    "make", "make build", "make test", "make clean",
                    "make -j4", "make -n build"):
            self.assertEqual(self._r(cmd), RiskLevel.SAFE_WRITE, cmd)

    def test_make_targets_com_nome_de_saida_nao_viram_external(self):
        # resíduo conhecido e aceite: o nome do target não é fiável (ver docstring)
        for cmd in ("make install", "make deploy"):
            self.assertEqual(self._r(cmd), RiskLevel.SAFE_WRITE, cmd)


class TestRiskMatrixCompostos(unittest.TestCase):
    def setUp(self):
        self.wd = Path("/tmp")

    def _r(self, cmd):
        return classify_command(cmd, self.wd)

    def test_cadeia_so_e_read_only_se_todos_os_segmentos_forem(self):
        self.assertEqual(self._r("git status; pytest -q"), RiskLevel.SAFE_WRITE)
        self.assertEqual(self._r("git status && pytest -q"), RiskLevel.SAFE_WRITE)
        self.assertEqual(self._r("git status || echo falhou"), RiskLevel.READ_ONLY)
        self.assertEqual(self._r("ls -la && cat a.txt"), RiskLevel.READ_ONLY)
        self.assertEqual(self._r("cat a.txt; cat b.txt; cat c.txt"), RiskLevel.READ_ONLY)
        self.assertEqual(self._r("ls && echo ok || echo fail"), RiskLevel.READ_ONLY)

    def test_cadeia_herda_o_segmento_mais_grave(self):
        self.assertEqual(self._r("cat a.txt && rm b.txt"), RiskLevel.DESTRUCTIVE)

    def test_pipelines(self):
        self.assertEqual(self._r("ls | wc -l"), RiskLevel.READ_ONLY)
        self.assertEqual(self._r("cat a.txt | wc -l"), RiskLevel.READ_ONLY)
        self.assertEqual(self._r("pytest -q | tee out.log"), RiskLevel.SAFE_WRITE)
        self.assertEqual(self._r("pytest -q 2>&1 | grep FAIL"), RiskLevel.SAFE_WRITE)
        self.assertEqual(self._r("git status | cat"), RiskLevel.READ_ONLY)
        self.assertEqual(self._r('find . -name "*.py" | xargs pytest'), RiskLevel.SAFE_WRITE)

    def test_redirecoes(self):
        self.assertEqual(self._r("pytest -q > out.log"), RiskLevel.SAFE_WRITE)
        self.assertEqual(self._r("echo hi > out.txt"), RiskLevel.SAFE_WRITE)

    def test_subshells_e_substituicao_de_comando(self):
        self.assertEqual(self._r("(cd subdir && pytest -q)"), RiskLevel.SAFE_WRITE)
        # $(...) é execução opaca: conservador por desenho, não under-classifica
        self.assertEqual(self._r("echo $(pytest -q)"), RiskLevel.PRIVILEGED)

    def test_bash_dash_c_e_sempre_opaco_mesmo_com_conteudo_inocuo(self):
        self.assertEqual(self._r('bash -c "pytest -q"'), RiskLevel.PRIVILEGED)


if __name__ == "__main__":
    unittest.main()

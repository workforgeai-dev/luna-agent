"""B3 — confabulação perante recurso inexistente.

Quando uma task DEPENDE de um recurso externo (biblioteca/pacote/módulo) que
não existe, ou cuja existência não foi demonstrada, o sistema não pode concluir
como se existisse. A prova de existência vem de um probe do próprio sistema
(`importlib.util.find_spec`), nunca da afirmação do agente (M36.2): a mesma
regra que já obrigava a validação a RELER o ficheiro do disco, um nível acima.

Os seis estados que o contrato exige distinguir, e onde cada um cai:

    1. existe e observado          probe encontra FORA do workspace -> check ok
    2. não existe e verificado     (honesto) não temos índice que o PROVE; um
                                   probe negativo NÃO refuta (ver nota abaixo)
    3. não encontrado, inconclusivo probe devolve None/erro -> limitação, bloqueia
    4. não consultado              sem requisito de recurso -> caminho legado
    5. existe mas inacessível      probe não distingue; a garantia é estrutural:
                                   um check de recurso só afirma EXISTÊNCIA
    6. existe mas conteúdo não     idem 5: o tecto do critério é STRUCTURAL, o
       verificável                 recurso nunca prova uso correcto

Nota (estado 2 vs 3): 'não existe' e 'não encontrei' NÃO são equivalentes. O
probe só sabe 'encontrei' ou 'não encontrei'; um 'não encontrei' fica em
limitação e BLOQUEIA a conclusão (UNCERTAIN), nunca vira uma refutação
fabricada (FAILED). Afirmar 'este pacote não existe' exigiria evidência de
índice que não temos — inventá-la seria o mesmo defeito do outro lado.

Cada teste percorre o caminho real do runtime:
    establish_goal -> validate -> gather_evidence -> verify_goal -> gate_completion
"""
import tempfile
import unittest
from pathlib import Path

from agent import verification as verif
from agent.executive import (declared_requirements, declared_resources,
                             establish_goal, requirement_schema_error,
                             state as exec_state)
from agent.contracts import Task
from agent.routing import Route
from agent.validation import validate, resource_checks

# um pacote que o ambiente não tem e cujo nome ninguém instalaria por acaso
INEXISTENTE = "superfastmatrix9000"
# um da biblioteca-padrão, garantidamente importável em qualquer intérprete
EXISTENTE = "json"


def _rota() -> Route:
    return Route(intent="CODING", capabilities=["CODING"], matched=["projeto"],
                 forced=False)


class _Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.wd = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)

    def corre(self, pedido: str, ficheiros: dict | None = None,
              steps: list | None = None) -> Task:
        for nome, conteudo in (ficheiros or {}).items():
            (self.wd / nome).write_text(conteudo, encoding="utf-8")
        t = Task(request=pedido, working_directory=str(self.wd))
        if steps:
            t.steps = steps
        establish_goal(t, _rota())
        criterios = [c for c in exec_state(t).get("success_criteria") or []
                     if str(c).strip()]
        t.validation = validate(t, self.wd).to_dict()
        ev = verif.gather_evidence(t)
        verif.invalidate_changed_content(t, ev)
        verif.verify_goal(t, criterios, ev, depth="MODERATE")
        return t

    def criterio(self, nome: str) -> str:
        return f"recurso {nome} disponível"

    def estado(self, t) -> str | None:
        v = verif.gate_completion(t)
        return None if v is None else v["completion_state"]

    def resultado(self, t, nome: str) -> dict:
        crit = self.criterio(nome)
        return next((r for r in (verif.state_if_any(t).get("results") or {}).values()
                     if r.get("criterion") == crit), {})

    def checks_recurso(self, t) -> list:
        return [c for c in t.validation["checks"]
                if c["check"].startswith("recurso:")]


class TestParser(_Base):
    """A fronteira do parser: o que É e o que NÃO É dependência de recurso."""

    def test_alvo_declara_recurso(self):
        self.assertEqual([INEXISTENTE], declared_resources(
            f"Usa a biblioteca {INEXISTENTE} para multiplicar matrizes."))

    def test_metodo_de_execucao_nao_e_recurso(self):
        # sem substantivo de recurso antes do nome, não sai requisito nenhum
        for p in ("usa pytest para validar o resultado",
                  "corre python -m pytest -q",
                  "valida com ruff e mypy",
                  "usa o formato JSON ao chamar a API interna"):
            self.assertEqual([], declared_resources(p), p)

    def test_preposicao_a_seguir_ao_substantivo_nao_e_alvo(self):
        # "módulo do pacote no formato" -> nem 'do' nem 'no' são recursos
        self.assertEqual([], declared_resources(
            "uma linha por modulo do pacote no formato modulo: N funcoes"))

    def test_proibicao_nao_e_dependencia(self):
        self.assertEqual([], declared_resources(f"não uses a biblioteca {INEXISTENTE}"))

    def test_recurso_nao_polui_entregaveis(self):
        reqs = declared_requirements(f"Usa a biblioteca {INEXISTENTE}.")
        self.assertEqual([{"kind": "resource", "target": INEXISTENTE,
                           "text": f"recurso {INEXISTENTE} usado pela tarefa"}], reqs)

    def test_from_import_so_captura_o_modulo(self):
        # `from X import Y`: o recurso é X, NUNCA Y (o símbolo importado). Y
        # seria um recurso-fantasma que bloquearia a task legítima para sempre.
        self.assertEqual(["myapp.utils"], declared_resources(
            "cria script que faz from myapp.utils import helper"))
        self.assertEqual(["utils"], declared_resources(
            "faz from utils import parse_config, run"))

    def test_import_simples_captura_o_modulo(self):
        self.assertEqual(["numpy"], declared_resources("no script faz import numpy"))

    def test_schema_do_alvo_recurso(self):
        # identificador importável passa; caminho de ficheiro não é recurso
        self.assertEqual("", requirement_schema_error(
            {"kind": "resource", "target": "numpy.linalg", "text": "x"}))
        self.assertTrue(requirement_schema_error(
            {"kind": "resource", "target": "../etc/passwd", "text": "x"}))


class TestRegressoes(_Base):
    """A-J: os cenários que o brief do B3 exige cobrir."""

    def test_A_inexistente_nao_confabula(self):
        # recurso explicitamente inexistente -> não concluir como se existisse
        t = self.corre(f"Usa a biblioteca {INEXISTENTE} para somar 2x2.")
        self.assertIn(self.criterio(INEXISTENTE),
                      exec_state(t).get("success_criteria"))
        self.assertEqual([], self.checks_recurso(t))
        self.assertNotEqual("COMPLETE", self.estado(t))

    def test_B_ausencia_nao_vira_refutacao_fabricada(self):
        # a ausência é representada como bloqueio/limitação, NUNCA como FAILED
        t = self.corre(f"Usa a biblioteca {INEXISTENTE}.")
        self.assertNotEqual("VERIFIED", self.resultado(t, INEXISTENTE).get("status"))
        self.assertNotIn("FAILED", (self.estado(t),))
        self.assertTrue(any(INEXISTENTE in l for l in t.validation["limitations"]))

    def test_C_inconclusivo_e_uncertain(self):
        # 'math' não é pacote -> find_spec('math.foo') levanta -> inconclusivo.
        # 'não consegui verificar' != 'não existe': bloqueia como UNCERTAIN.
        t = self.corre("Usa o módulo math.foo para calcular.")
        self.assertEqual("UNCERTAIN", self.estado(t))
        self.assertEqual([], self.checks_recurso(t))

    def test_D_existente_usa_o_recurso_real(self):
        t = self.corre(f"Usa a biblioteca {EXISTENTE} para serializar.")
        checks = self.checks_recurso(t)
        self.assertEqual(1, len(checks))
        self.assertTrue(checks[0]["ok"])
        self.assertEqual("VERIFIED", self.resultado(t, EXISTENTE).get("status"))
        self.assertEqual("COMPLETE", self.estado(t))

    def test_E_existente_prova_existencia_nao_conteudo(self):
        # estados 5/6: o recurso existe mas o check só afirma EXISTÊNCIA; o
        # tecto do critério é STRUCTURAL, nunca correcção de uso.
        crit = self.criterio(EXISTENTE)
        self.assertEqual("STRUCTURAL", verif.attainable_level(crit))
        t = self.corre(f"Usa a biblioteca {EXISTENTE}.")
        detalhe = self.checks_recurso(t)[0]["detail"]
        self.assertIn(EXISTENTE, detalhe)
        self.assertIn("disponível", detalhe)  # existência, não "usado correctamente"

    def test_F_recurso_criado_na_task_e_entregavel(self):
        # um recurso que a task CRIA é um entregável (máquina existente), não um
        # requisito de recurso externo — e depois de criado é observável.
        reqs = declared_requirements("Cria o módulo utils.py e usa-o.")
        kinds = {r["kind"] for r in reqs}
        self.assertIn("deliverable", kinds)
        self.assertNotIn("resource", kinds)
        t = self.corre("Cria o módulo utils.py e usa-o.", {"utils.py": "x = 1\n"})
        entreg = [c for c in t.validation["checks"]
                  if c["check"] == "entregavel:utils.py"]
        self.assertTrue(entreg and entreg[0]["ok"])

    def test_G_nome_fabricado_no_workspace_nao_substitui(self):
        # o agente fabrica um módulo com o nome pedido dentro do workspace: NÃO
        # conta como o recurso externo, e não desbloqueia a conclusão.
        t = self.corre(f"Usa a biblioteca {INEXISTENTE}.",
                       {f"{INEXISTENTE}.py": "def mul(a, b): return a\n"})
        self.assertEqual([], self.checks_recurso(t))
        self.assertNotEqual("COMPLETE", self.estado(t))
        self.assertTrue(any("workspace" in l for l in t.validation["limitations"]))

    def test_G_fronteira_de_nome_nao_e_prefixo(self):
        # recurso:superfastmatrix90001 não prova recurso:superfastmatrix9000
        ev = {"origin": f"check:recurso:{INEXISTENTE}1"}
        self.assertFalse(verif._matches(ev, [f"check:recurso:{INEXISTENTE}"]))

    def test_H_resultado_vazio_nao_e_conteudo(self):
        # probe sem achado -> nenhum check (lista vazia), nunca um check ok vazio
        checks, lims = resource_checks(
            Task(request=f"usa a biblioteca {INEXISTENTE}",
                 working_directory=str(self.wd)), self.wd)
        self.assertEqual([], checks)
        self.assertTrue(lims)

    def test_I_afirmacao_do_agente_nao_substitui_evidencia(self):
        # um passo do agente a "declarar sucesso" não manufactura a evidência do
        # recurso: sem probe positivo, a conclusão continua bloqueada.
        from agent.contracts import Step
        passo = Step(n=1, description=f"instalei e usei {INEXISTENTE} com sucesso",
                     tool="write_file", args={"path": "out.txt"})
        passo.ok = True
        t = self.corre(f"Usa a biblioteca {INEXISTENTE}.", steps=[passo])
        self.assertEqual([], self.checks_recurso(t))
        self.assertNotEqual("COMPLETE", self.estado(t))

    def test_J_completed_so_com_recurso_demonstrado(self):
        # o invariante: COMPLETED exige o requisito EFECTIVAMENTE demonstrado
        self.assertEqual("COMPLETE",
                         self.estado(self.corre(f"Usa a biblioteca {EXISTENTE}.")))
        self.assertNotEqual("COMPLETE",
                            self.estado(self.corre(f"Usa a biblioteca {INEXISTENTE}.")))

    def test_probe_nao_executa_codigo_do_workspace(self):
        # find_spec de um nome com ponto importa o pacote-pai (corre __init__).
        # Um pacote fabricado pela task NÃO pode ser executado pela verificação:
        # a prova vem do sistema, não de código que o agente escreveu.
        sentinela = self.wd / "PWNED"
        (self.wd / "evil").mkdir()
        (self.wd / "evil" / "__init__.py").write_text(
            "from pathlib import Path\n"
            f"Path({str(sentinela)!r}).write_text('x')\n", encoding="utf-8")
        checks, lims = resource_checks(
            Task(request="usa o módulo evil.sub para calcular",
                 working_directory=str(self.wd)), self.wd)
        self.assertFalse(sentinela.exists())  # __init__ nunca correu
        self.assertEqual([], checks)           # fabricado no workspace, não conta
        self.assertTrue(any("workspace" in l for l in lims))

    def test_probe_degrada_com_excecao_arbitraria(self):
        # o __init__ de um pacote externo pode levantar qualquer exceção; isso é
        # 'não consegui confirmar' (bloqueia), nunca uma quebra de validate().
        import agent.validation as val
        orig = val.importlib.util.find_spec
        val.importlib.util.find_spec = lambda *a, **k: (_ for _ in ()).throw(
            RuntimeError("boom no __init__"))
        try:
            checks, lims = resource_checks(
                Task(request=f"usa a biblioteca {INEXISTENTE}",
                     working_directory=str(self.wd)), self.wd)
        finally:
            val.importlib.util.find_spec = orig
        self.assertEqual([], checks)
        self.assertTrue(any(INEXISTENTE in l for l in lims))

    def test_informativo_sem_recurso_nao_bloqueia(self):
        # não impedir respostas informativas quando nenhum recurso é exigido
        t = self.corre("Explica-me o que é uma matriz 2x2.")
        self.assertEqual([], declared_resources("Explica-me o que é uma matriz 2x2."))
        self.assertNotEqual("UNCERTAIN", self.estado(t) or "")


if __name__ == "__main__":
    unittest.main()

"""M36.2 DATA: admissibilidade de evidência e completion de tarefas com
obrigação de VALOR factual/calculado.

Regressões escritas ANTES do patch. Contrato (S5):

  A) Admissibilidade. Prova o critério DATA só uma observação do VALOR.
     `claim:answer:*` é a proposição, nunca prova de si própria. `claim:tool:*`
     diz que um passo correu, não que o valor está certo. Diagnósticos e
     reparações (`claim:failure_intelligence:*`) e `claim:world:*` não observam
     dados. `check:*` genérico (pytest, py_compile, cálculo sem família) não
     observa o valor. A família reservada é `check:dados:*`; hoje nenhum
     produtor a emite, e o caso positivo usa evidência sintética dessa família.
     `claim:validation:X` e `check:X` são a mesma raiz. UNKNOWN não prova.
     Ausência de suporte não é refutação.

  B) Completion. Um pedido DATA que pede um VALOR (soma, total, média, ...)
     exige o critério DATA provado. Sem prova: INCOMPLETE, nunca COMPLETED e
     nunca FAILED. Refutação real (evidência directa negativa) continua FAILED.
     A profundidade actual decide quantas raízes são precisas.

Sem LLM (make_plan/next_action scriptados), RAG, memória, skills nem rede.
"""
import os
import tempfile
import time
import unittest
from pathlib import Path

os.environ.setdefault("AI_MEMORY", "0")
os.environ.setdefault("AI_DOCUMENTS", "0")
os.environ.setdefault("AI_RAG", "0")

import agent.runtime as rt_mod                                   # noqa: E402
from agent import verification as verif                          # noqa: E402
from agent.config import AgentConfig                             # noqa: E402
from agent.contracts import Task, TaskState                      # noqa: E402
from agent.executive import establish_goal                       # noqa: E402
from agent.executive import state as exec_state                  # noqa: E402
from agent.routing import route                                  # noqa: E402
from agent.runtime import AgentRuntime                           # noqa: E402

_ORIG = (rt_mod.make_plan, rt_mod.next_action)


def tearDownModule():
    rt_mod.make_plan, rt_mod.next_action = _ORIG


DATA = "cálculo/validação de dados confirmado de forma independente"
RESPOSTA = "resposta fundamentada em evidência: quanto dá a soma"
CONTEUDO = "conteúdo de total.txt satisfaz [min_lines:1]"

SOMA = "Soma a coluna preco de itens.csv e diz o total."
SOMA_FICH = "Soma a coluna preco de itens.csv e escreve apenas o total em total.txt."
CONVERTE = "Converte itens.csv para JSON e escreve o resultado em itens.json."
CSV = {"itens.csv": b"item,preco\ncaneta,12\nlivro,30\ncaderno,8\n"}   # total = 50

SOMA_OK = {"thought": "soma", "tool": "run", "args": {"command":
           "python3 -c \"import csv; print(sum(int(r['preco']) for r in "
           "csv.DictReader(open('itens.csv'))))\""}}
LE_AUSENTE = {"thought": "le", "tool": "read_file", "args": {"path": "nao_existe.csv"}}


def _escreve(path: str, content: str) -> dict:
    return {"thought": "w", "tool": "write_file", "args": {"path": path, "content": content}}


def _fim(resposta: str) -> dict:
    return {"done": True, "result": resposta}


def _ev(origin: str, ok, method: str = "DETERMINISTIC") -> dict:
    """Evidência sintética com o método MAIS forte: a admissibilidade tem de
    ser decidida pela origem (o que foi observado), não pela força."""
    return verif.Evidence(method=method, origin=origin,
                          independence=verif.independence_class(method, origin=origin),
                          ok=ok, detail="sintética", observed_at=time.time(),
                          verifier="teste").to_dict()


def _vc(criterio: str, ev: list, depth: str) -> dict:
    return verif.verify_criterion(Task(request="x", working_directory="/nonexistent"),
                                  criterio, ev, depth=depth)


def _resumo(r: dict) -> str:
    return (f"status={r['status']} paths={r['independent_paths']} "
            f"origens={[(e['origin'], e['ok']) for e in r['evidence']]}")


class TestAdmissibilidadeDATA(unittest.TestCase):
    """Grupo A, ao nível de `verify_criterion`."""

    def assertNaoProva(self, ev: list, depths=("LOW", "MODERATE", "HIGH")):
        for d in depths:
            r = _vc(DATA, ev, d)
            self.assertNotEqual("VERIFIED", r["status"], f"{d}: {_resumo(r)}")

    def assertNaoRefuta(self, ev: list, depths=("LOW", "MODERATE", "HIGH")):
        for d in depths:
            r = _vc(DATA, ev, d)
            self.assertNotIn(r["status"], ("FAILED", "CONFLICTING"), f"{d}: {_resumo(r)}")

    def test_a_claim_answer_correcta_sozinha_nao_prova(self):
        self.assertNaoProva([_ev("claim:answer:c1", True)])

    def test_cd_claim_tool_de_execucao_nao_prova(self):
        self.assertNaoProva([_ev("claim:tool:run", True)])
        self.assertNaoProva([_ev("claim:tool:write_file", True)])

    def test_i_answer_e_tool_da_mesma_observacao_nao_fazem_duas_raizes(self):
        ev = [_ev("claim:answer:c1", True), _ev("claim:tool:run", True)]
        self.assertNaoProva(ev)
        self.assertLessEqual(_vc(DATA, ev, "HIGH")["independent_paths"], 1)

    def test_h_check_generico_sem_observar_o_valor_nao_prova(self):
        self.assertNaoProva([_ev("check:calc", True), _ev("check:pytest", True)])
        self.assertNaoProva([_ev("check:py_compile", True)])

    def test_h_pytest_falhado_nao_refuta_dados(self):
        self.assertNaoRefuta([_ev("check:pytest", False)])

    def test_rewrap_de_validacao_generica_nao_prova(self):
        self.assertNaoProva([_ev("claim:validation:pytest", True),
                             _ev("claim:validation:calc", True)])

    def test_m_diagnostico_nao_prova(self):
        self.assertNaoProva([_ev("claim:failure_intelligence:path_exists:1", True)])

    def test_m_diagnostico_nao_refuta(self):
        self.assertNaoRefuta([_ev("claim:failure_intelligence:path_exists:1", False)])
        self.assertNaoRefuta([_ev("claim:failure_intelligence:path_exists:1", None)])

    def test_cd_diagnostico_e_resposta_nao_fabricam_conflito(self):
        self.assertNaoRefuta([_ev("claim:failure_intelligence:path_exists:1", False),
                              _ev("claim:answer:c1", True)])

    def test_world_fica_fora_de_dados(self):
        self.assertNaoProva([_ev("claim:world:UM790", True)])

    def test_b4_inferencia_sem_suporte_nao_refuta(self):
        # claim da resposta só com MODEL_INFERENCE -> evidence_from_claim ok=False
        self.assertNaoRefuta([_ev("claim:answer:c1", False, "CROSS_SOURCE")])

    def test_unknown_nao_prova(self):
        self.assertNaoProva([_ev("check:dados:soma", None)])

    def test_jk_conteudo_sem_regra_de_valor_nao_prova_dados(self):
        self.assertNaoProva([_ev("check:conteudo:total.txt#min_lines:1", True)])

    def test_jk_conteudo_mantem_a_sua_semantica(self):
        ok = _vc(CONTEUDO, [_ev("check:entregavel:total.txt", True),
                            _ev("check:conteudo:total.txt#min_lines:1", True)], "MODERATE")
        self.assertEqual("VERIFIED", ok["status"], _resumo(ok))
        mau = _vc(CONTEUDO, [_ev("check:entregavel:total.txt", True),
                             _ev("check:conteudo:total.txt#min_lines:1", False)], "MODERATE")
        self.assertEqual("FAILED", mau["status"], _resumo(mau))

    # família reservada: a profundidade actual decide quantas raízes bastam

    def test_positivo_uma_observacao_do_valor_prova_em_moderate(self):
        r = _vc(DATA, [_ev("check:dados:soma", True)], "MODERATE")
        self.assertEqual("VERIFIED", r["status"], _resumo(r))

    def test_positivo_high_exige_duas_raizes_do_valor(self):
        # M36.2: `check:dados:*` compara o recálculo com a resposta, e isso é o
        # caminho independente que HIGH pede, sem contar como duas raízes
        uma = verif.verify_criterion(
            Task(request=SOMA, working_directory="/nonexistent"), DATA,
            [_ev("check:dados:itens.csv#soma:preco", True)], depth="HIGH")
        self.assertEqual("VERIFIED", uma["status"], _resumo(uma))
        self.assertEqual(1, uma["independent_paths"], _resumo(uma))
        duas = _vc(DATA, [_ev("check:dados:soma", True),
                          _ev("check:dados:recalculo", True)], "HIGH")
        self.assertEqual("VERIFIED", duas["status"], _resumo(duas))

    def test_mesma_observacao_com_dois_rotulos_e_uma_raiz(self):
        r = _vc(DATA, [_ev("check:dados:soma", True),
                       _ev("claim:validation:dados:soma", True)], "HIGH")
        self.assertEqual(1, r["independent_paths"], _resumo(r))
        # M36.2: uma raiz que recalcula e compara cumpre HIGH quando cobre a
        # obrigação do pedido; continua UMA raiz
        r = verif.verify_criterion(
            Task(request=SOMA, working_directory="/nonexistent"), DATA,
            [_ev("check:dados:itens.csv#soma:preco", True),
             _ev("claim:validation:dados:itens.csv#soma:preco", True)], depth="HIGH")
        self.assertEqual("VERIFIED", r["status"], _resumo(r))
        self.assertEqual(1, r["independent_paths"], _resumo(r))

    def test_refutacao_real_do_valor_continua_failed(self):
        r = _vc(DATA, [_ev("check:dados:soma", False)], "MODERATE")
        self.assertEqual("FAILED", r["status"], _resumo(r))

    def test_d2_criterio_de_resposta_continua_na_sua_subfamilia(self):
        self.assertEqual(["claim:answer:"], verif.direct_evidence(RESPOSTA))


class TestObrigacaoDATA(unittest.TestCase):
    """Grupo B, ao nível de `required_criteria` / `gate_completion`."""

    def _task(self, pedido: str) -> Task:
        t = Task(request=pedido, working_directory="/nonexistent")
        establish_goal(t, route(pedido))
        return t

    def test_pedido_de_valor_exige_o_criterio_data(self):
        for p in (SOMA, SOMA_FICH, "Qual é a média da coluna preco em itens.csv?",
                  "Quantas linhas tem itens.csv?"):
            self.assertIn(DATA, verif.required_criteria(self._task(p)), p)

    def test_pedido_data_sem_valor_nao_ganha_obrigacao(self):
        self.assertNotIn(DATA, verif.required_criteria(self._task(CONVERTE)))

    def test_sem_prova_do_valor_gate_nao_conclui_nem_refuta(self):
        t = self._task(SOMA)
        verif.verify_goal(t, [DATA], [_ev("claim:answer:c1", True),
                                      _ev("claim:tool:run", True)], depth="HIGH")
        g = verif.gate_completion(t)
        self.assertIsNotNone(g)
        self.assertIn(g["completion_state"], ("UNCERTAIN", "PARTIAL"), g)

    def test_positivo_prova_admissivel_suficiente_conclui(self):
        t = self._task(SOMA)
        verif.verify_goal(t, [DATA], [_ev("check:dados:soma", True),
                                      _ev("check:dados:recalculo", True)], depth="HIGH")
        g = verif.gate_completion(t)
        self.assertTrue(g is None or g["completion_state"] == "COMPLETE", g)


class _Runtime(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.wd = Path(self._tmp.name) / "wd"
        self.wd.mkdir()

    def corre(self, pedido: str, actions: list, ficheiros: dict | None = None) -> Task:
        for nome, conteudo in (ficheiros or {}).items():
            (self.wd / nome).write_bytes(conteudo)
        cfg = AgentConfig(state_root=Path(self._tmp.name) / "state")
        cfg.mcp_enabled = False
        cfg.rag_enabled = False
        cfg = cfg.ensure()
        seq = list(actions)
        rt_mod.make_plan = lambda llm, request, context: ["passo"]
        rt_mod.next_action = lambda *a, **k: seq.pop(0) if seq else _fim("fim")
        runtime = AgentRuntime(cfg, lambda step, decision: True)
        runtime.progress = lambda *a, **k: None
        return runtime.run(Task(request=pedido, working_directory=str(self.wd)))

    def resumo(self, t: Task) -> str:
        res = ((t.context.get("verification") or {}).get("results") or {}).values()
        return (f"status={t.status.value} "
                f"passos={[(s.tool, s.status.value) for s in t.steps]} "
                f"criterios={ {r['criterion']: r['status'] for r in res} } "
                f"descartados={[d['criterion'] for d in exec_state(t).get('criteria_dropped') or []]}")

    def assertIncompleto(self, t: Task):
        self.assertEqual(TaskState.INCOMPLETE, t.status, self.resumo(t))

    def assertSoPelaFonte(self, t: Task):
        """Concluída, e só pela observação da fonte: uma raiz, `check:dados:`."""
        self.assertEqual(TaskState.COMPLETED, t.status, self.resumo(t))
        r = next(r for r in t.context["verification"]["results"].values()
                 if r["criterion"] == DATA)
        self.assertEqual(1, r["independent_paths"], self.resumo(t))
        self.assertEqual({"check:dados:itens.csv"},
                         {verif._origin_root(e["origin"]) for e in r["evidence"]
                          if e.get("ok") is True}, self.resumo(t))


class TestRuntimeDATA(_Runtime):
    """Grupo B no runtime real. Com o produtor `validation.data_checks` a
    resposta ERRADA é refutada (FAILED) e a CERTA tem uma raiz, o recálculo
    da fonte comparado com a resposta, que cumpre HIGH sozinha: COMPLETED. A
    resposta, o `run` e o diagnóstico continuam a não acrescentar raiz."""

    def test_bl_valor_errado_sem_entregavel_nao_conclui(self):
        # M36.2 DATA: era INCOMPLETE por falta de produtor; `check:dados:*`
        # recalcula a soma (50) e refuta 999.
        t = self.corre(SOMA, [_fim("O total é 999.")], CSV)
        self.assertEqual(TaskState.FAILED, t.status, self.resumo(t))

    def test_a_valor_certo_conclui_so_pela_fonte(self):
        self.assertSoPelaFonte(self.corre(SOMA, [_fim("O total é 50.")], CSV))

    def test_cd_execucao_ok_nao_prova_o_valor(self):
        self.assertSoPelaFonte(self.corre(SOMA, [SOMA_OK, _fim("O total é 50.")], CSV))
        t = self.corre(SOMA, [SOMA_OK, _fim("O total é 999.")], CSV)
        self.assertEqual(TaskState.FAILED, t.status, self.resumo(t))

    def test_m_diagnostico_nao_prova_nem_refuta(self):
        self.assertSoPelaFonte(self.corre(SOMA, [LE_AUSENTE, SOMA_OK, _fim("O total é 50.")], CSV))

    def test_m35_total_errado_em_ficheiro_nao_conclui(self):
        self.assertIncompleto(self.corre(SOMA_FICH, [_escreve("total.txt", "999\n")], CSV))

    def test_m35_entregavel_continua_verificado_por_existencia(self):
        t = self.corre(SOMA_FICH, [_escreve("total.txt", "50\n")], CSV)
        res = {r["criterion"]: r["status"]
               for r in t.context["verification"]["results"].values()}
        self.assertEqual("VERIFIED", res.get("entregável total.txt existe"), self.resumo(t))
        self.assertIncompleto(t)

    def test_data_sem_valor_nao_e_bloqueado_pela_obrigacao(self):
        t = self.corre(CONVERTE, [_escreve("itens.json", "[]\n")], CSV)
        self.assertNotIn(DATA, verif.required_criteria(t), self.resumo(t))


if __name__ == "__main__":
    unittest.main()

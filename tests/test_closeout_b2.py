"""Closeout §39, B2 — tracking de folhas da hierarquia.

Com B1(b) a conclusão exige todas as folhas em DONE/OBSOLETE. O tracking
atribuía TODOS os passos à primeira folha (`active`/`next_ready()`) e contava
cada passo duas vezes (execution_controller._attribute_to_node +
runtime._hierarchy_track): o1, f-skill-dep e as conversões CSV->JSON ficavam
INCOMPLETE só por «folhas por concluir».

A identidade da folha perdia-se em `hierarchy.plan_lines()`: o plano saía como
texto e o item N que o executor declara (`"step"` em ACTION_SYSTEM) não tinha
volta para o nó. Agora `plan_lines()` grava o mapa linha->nó, o runtime
resolve `step.node_id` contra o plano que o executor viu, e
`hierarchy.attribute_step()` é o único ponto de contagem (idempotente por n).

Runtime real (`AgentRuntime.run`), LLM scriptado, sem RAG/memória/rede.
"""
import os
import unittest

os.environ.setdefault("AI_MEMORY", "0")
os.environ.setdefault("AI_DOCUMENTS", "0")
os.environ.setdefault("AI_RAG", "0")

import agent.runtime as rt_mod                                   # noqa: E402
from agent import hierarchy as hier                              # noqa: E402
from agent.contracts import Step, StepStatus, Task, TaskState    # noqa: E402
from agent.persistence import TaskStore                          # noqa: E402
from test_closeout_b1 import (AUTH_LOG, CONTRATO, DATA_EXACTA,   # noqa: E402
                              DERIVADO_SEM_REGRA, O13, _razao)
from test_m362_completion import _Base, _escreve                 # noqa: E402

_ORIG = (rt_mod.make_plan, rt_mod.next_action, rt_mod.AgentRuntime._decompose)


def tearDownModule():
    rt_mod.make_plan, rt_mod.next_action, rt_mod.AgentRuntime._decompose = _ORIG


def _no(nid, objectivo, deps=(), parent=None, tipo="TASK"):
    d = {"id": nid, "type": tipo, "objective": objectivo,
         "success_criteria": [f"{objectivo} concluído"],
         "depends_on": [{"kind": "REQUIRES_COMPLETION", "ref": r} for r in deps]}
    if parent:
        d["parent"] = parent
    return d


def _item(accao, n):
    return {**accao, "step": n}


def _ler(path):
    return {"thought": "r", "tool": "read_file", "args": {"path": path}}


def _corre_cmd(cmd):
    return {"thought": "c", "tool": "run", "args": {"command": cmd}}


def _feito(r="feito"):
    return {"done": True, "result": r}


def _folhas(t):
    st = hier.state_if_any(t)
    return {nid: (n["status"], n["steps_done"], list(n.get("step_refs") or []))
            for nid, n in st["nodes"].items() if n["type"] == "TASK"}


DUAS = [_no("t1", "criar saudacao.txt"), _no("t2", "confirmar saudacao.txt", ["t1"])]
TRES = [_no("t1", "preparar"), _no("t2", "escrever saudacao.txt", ["t1"]),
        _no("t3", "confirmar saudacao.txt", ["t2"])]
SAUDACAO = "Cria saudacao.txt com o texto ola mundo."

O1 = ("Move todos os ficheiros .log da raiz para a pasta logs/ e cria logs/LISTA.txt "
      "com os nomes deles, um por linha.")
ARVORE_O1 = [_no("t1", "Criar o diretório logs se não existir."),
             _no("t2", "Executar o movimento dos ficheiros."),
             _no("sg3", "Gerar o ficheiro de lista com os nomes dos ficheiros movidos.",
                 ["t2"], tipo="SUBGOAL"),
             _no("t3", "Gerar o ficheiro de lista dos nomes.", parent="sg3")]

CSV = b"nome,cidade\nAna,Porto\nRui,Braga\n"
JSON_OK = '[{"nome": "Ana", "cidade": "Porto"}, {"nome": "Rui", "cidade": "Braga"}]\n'
F_SKILL_DEP = "Converte clientes.csv em clientes.json (lista de objectos com as chaves das colunas)."
ARVORE_CSV = [_no("sg1", "Identificar a estrutura do ficheiro CSV", tipo="SUBGOAL"),
              _no("sg2", "Gerar o ficheiro clientes.json com a lista de objetos", ["sg1"],
                  tipo="SUBGOAL"),
              _no("sg3", "Validar a estrutura e integridade de clientes.json", ["sg2"],
                  tipo="SUBGOAL"),
              _no("t1", "Ler o conteúdo de clientes.csv para análise estrutural", parent="sg1"),
              _no("t2", "Analisar a estrutura do CSV para mapeamento de dados", ["t1"],
                  parent="sg1"),
              _no("t3", "Executar a conversão de CSV para JSON", ["t2"], parent="sg2"),
              _no("t4", "Validar a estrutura de clientes.json", ["t3"], parent="sg3")]
FORNECEDORES = ("Converte fornecedores.csv em fornecedores.json (lista de objectos com as "
                "chaves das colunas).")
ARVORE_FORN = [_no("t1", "Ler fornecedores.csv"),
               _no("t2", "Escrever o script conv.py que converte o CSV em JSON"),
               _no("t3", "Executar conv.py para gerar fornecedores.json", ["t2"]),
               _no("t4", "Ler fornecedores.json para verificar", ["t3"])]
CONV_PY = ("import csv, json\n"
           "with open('fornecedores.csv') as f:\n"
           "    json.dump(list(csv.DictReader(f)), open('fornecedores.json', 'w'))\n")


class _B2(_Base):
    """Instala a árvore como o `_decompose` real: build + plano derivado."""

    def corre_com(self, arvore, pedido, actions, ficheiros=None, obsoletas=()):
        def _decompose(runtime, task, log):
            hier.build(task, arvore, project_id=task.project)
            for nid in obsoletas:
                hier.get(task, nid)["status"] = "OBSOLETE"
            task.plan = hier.plan_lines(task)
        rt_mod.AgentRuntime._decompose = _decompose
        try:
            return self.corre(pedido, actions, ficheiros)
        finally:
            rt_mod.AgentRuntime._decompose = _ORIG[2]


class Atribuicao(_B2):

    def test_1_duas_folhas_dois_passos_ambas_done(self):
        t = self.corre_com(DUAS, SAUDACAO, [_item(_escreve("saudacao.txt", "ola mundo\n"), 1),
                                            _item(_ler("saudacao.txt"), 2), _feito()])
        self.assertEqual({"t1": ("DONE", 1, [1]), "t2": ("DONE", 1, [2])}, _folhas(t))
        self.assertEqual(TaskState.COMPLETED, t.status, self.resumo(t))

    def test_2_tres_folhas_sem_atribuicao_automatica_a_primeira(self):
        # passos sem item declarado: nenhuma folha avança, nem a primeira
        t = self.corre_com(TRES, SAUDACAO, [_escreve("saudacao.txt", "ola mundo\n"),
                                            _ler("saudacao.txt"), _feito()])
        self.assertEqual({"t1": ("PENDING", 0, []), "t2": ("PENDING", 0, []),
                          "t3": ("PENDING", 0, [])}, _folhas(t))
        self.assertEqual([1, 2], hier.state_if_any(t)["unattributed"])
        self.assertEqual(TaskState.INCOMPLETE, t.status, self.resumo(t))
        self.assertIn("folhas da hierarquia por concluir", _razao(t))

    def test_2b_o_passo_vai_para_a_folha_declarada_nao_para_a_primeira(self):
        t = self.corre_com(TRES, SAUDACAO, [_item(_escreve("saudacao.txt", "ola mundo\n"), 2),
                                            _feito()])
        f = _folhas(t)
        self.assertEqual(("DONE", 1, [1]), f["t2"])
        self.assertEqual(("PENDING", 0, []), f["t1"])
        self.assertEqual(TaskState.INCOMPLETE, t.status, self.resumo(t))

    def test_5_sem_mapping_nao_inventa_folha(self):
        # fora do intervalo, não inteiro, booleano: nenhum é identidade de folha
        for item in (99, 0, "1", True, None):
            with self.subTest(item=item):
                t = self.corre_com(DUAS, SAUDACAO,
                                   [{**_escreve("saudacao.txt", "ola mundo\n"), "step": item},
                                    _feito()])
                self.assertEqual({"t1": ("PENDING", 0, []), "t2": ("PENDING", 0, [])},
                                 _folhas(t))
                self.assertEqual(TaskState.INCOMPLETE, t.status, self.resumo(t))

    def test_5b_plano_diferente_do_mapa_nao_resolve(self):
        t = Task(request="x", working_directory=".")
        t.context = {}
        hier.build(t, DUAS)
        linhas = hier.plan_lines(t)
        self.assertEqual("t2", hier.resolve_plan_item(t, linhas, 2))
        # o executor viu OUTRO plano (ex.: replaneamento sem hierarquia)
        self.assertEqual("", hier.resolve_plan_item(t, ["outra coisa", "mais"], 2))
        self.assertEqual("", hier.resolve_plan_item(t, list(reversed(linhas)), 1))

    def test_6_obsoleta_nao_bloqueia(self):
        t = self.corre_com(TRES, SAUDACAO, [_item(_escreve("saudacao.txt", "ola mundo\n"), 1),
                                            _item(_ler("saudacao.txt"), 2), _feito()],
                           obsoletas=("t3",))
        f = _folhas(t)
        self.assertEqual("OBSOLETE", f["t3"][0])
        self.assertEqual(TaskState.COMPLETED, t.status, self.resumo(t))

    def test_folha_so_com_passos_falhados_fica_aberta(self):
        t = self.corre_com(DUAS, SAUDACAO, [_item(_escreve("saudacao.txt", "ola mundo\n"), 1),
                                            _item(_ler("nao_existe.txt"), 2), _feito()])
        self.assertEqual("DONE", _folhas(t)["t1"][0])
        self.assertNotEqual("DONE", _folhas(t)["t2"][0])
        self.assertEqual(TaskState.INCOMPLETE, t.status, self.resumo(t))

    def test_repair_of_do_executor_e_ignorado(self):
        # só a failure intelligence pode dizer que um passo repara outro
        t = self.corre_com(DUAS, SAUDACAO, [_item(_escreve("saudacao.txt", "ola mundo\n"), 1),
                                            {**_ler("saudacao.txt"), "_repair_of": 1},
                                            _feito()])
        self.assertEqual([2], hier.state_if_any(t)["unattributed"])
        self.assertEqual(("DONE", 1, [1]), _folhas(t)["t1"])


class Contagem(unittest.TestCase):

    def setUp(self):
        self.t = Task(request="x", working_directory=".")
        self.t.context = {}
        hier.build(self.t, TRES)

    def _passo(self, n, nid):
        s = Step(n=n, description="", tool="read_file", status=StepStatus.DONE, ok=True)
        s.node_id = nid
        return s

    def test_3_retry_do_mesmo_passo_conta_uma_vez(self):
        s = self._passo(1, "t2")
        self.assertIsNotNone(hier.attribute_step(self.t, s))
        for _ in range(3):
            self.assertIsNone(hier.attribute_step(self.t, s))
        self.assertEqual((1, [1]), (hier.get(self.t, "t2")["steps_done"],
                                    hier.get(self.t, "t2")["step_refs"]))

    def test_3b_duas_chamadas_do_runtime_por_passo_contam_uma(self):
        # o duplo incremento: execution_controller + _hierarchy_track
        from agent import execution_controller as execctl
        from agent.logging import EventLog
        import tempfile
        from pathlib import Path
        s = self._passo(1, "t1")
        rt = rt_mod.AgentRuntime.__new__(rt_mod.AgentRuntime)
        with tempfile.TemporaryDirectory() as d:
            log = EventLog(Path(d), "t")
            execctl.record_step_outcome(self.t, s)
            rt._hierarchy_track(self.t, s, log)
            rt._hierarchy_track(self.t, s, log)
        self.assertEqual(1, hier.get(self.t, "t1")["steps_done"])

    def test_passo_sem_dono_nao_fica_na_folha_activa_anterior(self):
        hier.attribute_step(self.t, self._passo(1, "t1"))
        self.assertEqual("t1", hier.state_if_any(self.t)["active"])
        hier.attribute_step(self.t, self._passo(2, ""))
        self.assertEqual("", hier.state_if_any(self.t)["active"])
        self.assertEqual([1], hier.get(self.t, "t1")["step_refs"])

    def test_folha_done_nao_volta_atras(self):
        hier.attribute_step(self.t, self._passo(1, "t1"))
        hier.verify_node(self.t, "t1", evidence=[], verifier="validation")
        hier.attribute_step(self.t, self._passo(2, "t1"))
        no = hier.get(self.t, "t1")
        self.assertEqual(("DONE", 2), (no["status"], no["steps_done"]))

    def test_passo_numa_folha_terminal_limpa_active(self):
        # t1 terminal, t2 activa; um passo declarado para t1 não pode deixar
        # `active=t2`, senão a falha terminal dele marcava t2 como FAILED
        hier.attribute_step(self.t, self._passo(1, "t1"))
        hier.verify_node(self.t, "t1", evidence=[], verifier="validation")
        hier.attribute_step(self.t, self._passo(2, "t2"))
        self.assertEqual("t2", hier.state_if_any(self.t)["active"])
        hier.attribute_step(self.t, self._passo(3, "t1"))
        self.assertEqual("", hier.state_if_any(self.t)["active"])
        from agent.logging import EventLog
        import tempfile
        from pathlib import Path
        rt = rt_mod.AgentRuntime.__new__(rt_mod.AgentRuntime)
        rt._world_observed = lambda task, log: None
        with tempfile.TemporaryDirectory() as d:
            rt._hierarchy_fail_node(self.t, reason="x", log=EventLog(Path(d), "t"))
        self.assertEqual("RUNNING", hier.get(self.t, "t2")["status"])

    def test_passos_de_folhas_diferentes_actualizam_as_folhas_certas(self):
        for n, nid in ((1, "t1"), (2, "t3"), (3, "t2"), (4, "t3")):
            hier.attribute_step(self.t, self._passo(n, nid))
        self.assertEqual({"t1": [1], "t2": [3], "t3": [2, 4]},
                         {k: hier.get(self.t, k)["step_refs"] for k in ("t1", "t2", "t3")})


class Retoma(_B2):

    def test_4_14_resume_nao_duplica_passos_nem_corrompe_folhas(self):
        t = self.corre_com(DUAS, SAUDACAO, [_item(_escreve("saudacao.txt", "ola mundo\n"), 1),
                                            _item(_ler("saudacao.txt"), 2), _feito()])
        antes = _folhas(t)
        store = TaskStore(self.wd.parent / "state2")
        store.save(t)
        lida = store.load(t.id)
        self.assertEqual(["t1", "t2"], [s.node_id for s in lida.steps])
        # reconciliação/resume a voltar a passar pelos mesmos passos
        rt = rt_mod.AgentRuntime.__new__(rt_mod.AgentRuntime)
        from agent.logging import EventLog
        log = EventLog(self.wd.parent, "t")
        for s in lida.steps:
            rt._hierarchy_track(lida, s, log)
        self.assertEqual(antes, _folhas(lida))

    def test_retoma_de_task_anterior_ao_mapa_repoe_plano_e_mapa(self):
        # task hierárquica persistida antes de B2: plano presente, sem plan_map
        from pathlib import Path
        from agent.config import AgentConfig
        t = Task(request=SAUDACAO, working_directory=str(self.wd))
        hier.build(t, DUAS, project_id=t.project)
        t.plan = ["plano antigo, escrito antes do mapa"]
        cfg = AgentConfig(state_root=Path(self._tmp.name) / "state")
        cfg.mcp_enabled = False
        cfg.rag_enabled = False
        seq = [_item(_escreve("saudacao.txt", "ola mundo\n"), 1),
               _item(_ler("saudacao.txt"), 2), _feito()]
        rt_mod.next_action = lambda *a, **k: seq.pop(0) if seq else _feito()
        runtime = rt_mod.AgentRuntime(cfg.ensure(), lambda step, decision: True)
        runtime.progress = lambda *a, **k: None
        t = runtime.run(t)
        self.assertEqual(["criar saudacao.txt", "confirmar saudacao.txt [BLOCKED]"],
                         hier.state_if_any(t)["plan_map"]["lines"])
        self.assertEqual({"t1": ("DONE", 1, [1]), "t2": ("DONE", 1, [2])}, _folhas(t))
        self.assertEqual(TaskState.COMPLETED, t.status, self.resumo(t))

    def test_step_antigo_sem_node_id_carrega(self):
        d = Step(n=1, description="x").to_dict()
        d.pop("node_id")
        self.assertEqual("", Step(**d).node_id)


class CasosReais(_B2):

    def test_7_o1(self):
        (self.wd / "a.log").write_text("a\n")
        (self.wd / "b.log").write_text("b\n")
        t = self.corre_com(ARVORE_O1, O1, [
            _item(_corre_cmd("mkdir -p logs"), 1),
            _item(_corre_cmd("mv a.log b.log logs/"), 2),
            _item(_escreve("logs/LISTA.txt", "a.log\nb.log\n"), 3), _feito()])
        self.assertEqual({"t1", "t2", "t3"}, {k for k, v in _folhas(t).items() if v[0] == "DONE"})
        self.assertEqual(TaskState.COMPLETED, t.status, self.resumo(t))

    def test_8_f_skill_dep(self):
        t = self.corre_com(ARVORE_CSV, F_SKILL_DEP, [
            _item(_ler("clientes.csv"), 1),
            _item(_corre_cmd("head -1 clientes.csv"), 2),
            _item(_escreve("clientes.json", JSON_OK), 3),
            _item(_ler("clientes.json"), 4), _feito()], ficheiros={"clientes.csv": CSV})
        self.assertTrue(all(v[0] == "DONE" for v in _folhas(t).values()), _folhas(t))
        self.assertEqual(TaskState.COMPLETED, t.status, self.resumo(t))

    def test_9_csv_json_por_script(self):
        t = self.corre_com(ARVORE_FORN, FORNECEDORES, [
            _item(_ler("fornecedores.csv"), 1),
            _item(_escreve("conv.py", CONV_PY), 2),
            _item(_corre_cmd("python3 conv.py"), 3),
            _item(_ler("fornecedores.json"), 4), _feito()],
            ficheiros={"fornecedores.csv": CSV})
        self.assertTrue(all(v[0] == "DONE" for v in _folhas(t).values()), _folhas(t))
        self.assertEqual(TaskState.COMPLETED, t.status, self.resumo(t))

    @unittest.expectedFailure
    def test_9b_csv_json_errado_nao_completa(self):
        # Gap ANTERIOR a B2 (reproduzido em 4f3e96e sem hierarquia): «Converte
        # X em Y» não declara entregável (`declared_deliverables` -> []) e não
        # há regra de conteúdo CSV->JSON, logo um JSON sem a coluna `cidade`
        # conclui. B2 antigo escondia-o: a folha nunca fechava. Ver §39 B3.
        t = self.corre_com(ARVORE_CSV, F_SKILL_DEP, [
            _item(_ler("clientes.csv"), 1), _item(_corre_cmd("head -1 clientes.csv"), 2),
            _item(_escreve("clientes.json", '[{"nome": "Ana"}]\n'), 3),
            _item(_ler("clientes.json"), 4), _feito()], ficheiros={"clientes.csv": CSV})
        self.assertNotEqual(TaskState.COMPLETED, t.status, self.resumo(t))

    def test_10_o13_continua_incomplete_com_folhas_fechadas(self):
        arvore = [_no("t1", "Ler auth.log"), _no("t2", "Filtrar IPs com mais de 2 falhas", ["t1"]),
                  _no("t3", "Escrever ips.txt", ["t2"])]
        t = self.corre_com(arvore, O13, [
            _item(_ler("auth.log"), 1),
            _item(_corre_cmd("grep Failed auth.log | awk '{print $9}' | sort | uniq -c"), 2),
            _item(_escreve("ips.txt", "from\n"), 3), _feito()],
            ficheiros={"auth.log": AUTH_LOG})
        self.assertTrue(all(v[0] == "DONE" for v in _folhas(t).values()), _folhas(t))
        self.assertEqual(TaskState.INCOMPLETE, t.status, self.resumo(t))
        self.assertNotIn("folhas da hierarquia por concluir", _razao(t))
        self.assertIn("ips.txt", _razao(t))

    def test_11_c_data_exacta_continua_incomplete(self):
        arvore = [_no("t1", "Ler contrato.txt"), _no("t2", "Escrever data.txt", ["t1"])]
        t = self.corre_com(arvore, DATA_EXACTA, [
            _item(_ler("contrato.txt"), 1), _item(_escreve("data.txt", "01/01/2025\n"), 2),
            _feito()], ficheiros={"contrato.txt": CONTRATO})
        self.assertTrue(all(v[0] == "DONE" for v in _folhas(t).values()), _folhas(t))
        self.assertEqual(TaskState.INCOMPLETE, t.status, self.resumo(t))
        self.assertNotIn("folhas da hierarquia por concluir", _razao(t))

    def test_13_prova_de_conteudo_nao_enfraquece(self):
        # derivado sem regra determinística: folhas todas fechadas não bastam
        arvore = [_no("t1", "Ler notas.txt"), _no("t2", "Escrever resumo.txt", ["t1"])]
        t = self.corre_com(arvore, DERIVADO_SEM_REGRA, [
            _item(_ler("notas.txt"), 1), _item(_escreve("resumo.txt", "resumo\n"), 2),
            _feito()], ficheiros={"notas.txt": b"linha um\nlinha dois\n"})
        self.assertTrue(all(v[0] == "DONE" for v in _folhas(t).values()), _folhas(t))
        self.assertEqual(TaskState.INCOMPLETE, t.status, self.resumo(t))


if __name__ == "__main__":
    unittest.main()

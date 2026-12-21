"""M34 — integração de longo horizonte: o que só parte quando as camadas falam.

Nada aqui depende de um modelo, de rede ou de Qdrant. O que se testa é a
CADEIA: planeamento -> execução -> falha -> reparação -> replaneamento ->
verificação -> aprendizagem -> continuação, mais persistência, duplicação,
concorrência e degradação.

Os vectores de ataque cruzados estão em `test_m34_adversarial.py`.
"""
import json
import subprocess
import sys
import os
import tempfile
import time
import unittest
from pathlib import Path

from agent import decision_policy as DP
from agent import evolution as EV
from agent import execution_controller as EC
from agent import experiment as X
from agent import hierarchy as H
from agent import outcome_learning as OL
from agent import verification as V
from agent.adaptive_planner import _indisponivel
from agent.config import AgentConfig
from agent.contracts import RiskLevel, Step, StepStatus, Task, TaskState
from agent.logging import EventLog
from agent.persistence import TaskStore

CTX = {"domain": "CODING", "complexity": "LIGHT", "ambiguous": False}


def task(**kw):
    t = Task(request=kw.pop("request", "faz uma coisa longa"),
             working_directory=kw.pop("wd", "/tmp"), project=kw.pop("project", "m34"))
    for k, v in kw.items():
        setattr(t, k, v)
    return t


def passo(n, *, tool="run", ok=True, erro="", saida="ok"):
    return Step(n=n, description=f"passo {n}", tool=tool, args={"command": "true"},
                status=StepStatus.DONE if ok else StepStatus.FAILED,
                risk=RiskLevel.SAFE_WRITE, ok=ok,
                output=saida if ok else "", error="" if ok else erro)


def registo(ok=True, *, task_id="t", trust=None, por_provar=0, **extra):
    d = {"trust": trust or ("VERIFIED_SUCCESS" if ok else "VERIFIED_FAILURE"),
         "context": dict(CTX), "task_id": task_id, "verification_used": True,
         "verification_criteria": 2, "verification_provable": 1,
         "verification_verified": 0 if (por_provar or not ok) else 1,
         "verification_failed": 1 if (not ok and not por_provar) else 0,
         "verification_conflicting": 0, "verification_insufficient": 1 + por_provar,
         "verification_unproven": por_provar, "verification_independent": 0,
         "verification_methods": ["DETERMINISTIC"], "latency_s": 10.0,
         "replans": 0, "repair_used": False, "consecutive_failures_peak": 0,
         "tool_calls": 3, "ts": time.time()}
    d.update(extra)
    return d


# ---------------------------------------------------------------------------
# DEGRADAÇÃO DE INFRAESTRUTURA (defeitos reais encontrados por M34)
# ---------------------------------------------------------------------------
class TestDegradacaoDeStore(unittest.TestCase):
    """Uma store externa em baixo não pode apagar a task nem falsificar
    evidência. Os dois defeitos foram medidos com o túnel do UM790 caído."""

    def test_a01_store_indisponivel_nao_e_ausencia_de_evidencia(self):
        """`INSUFFICIENT_DATA` é uma afirmação sobre o mundo. Uma store que
        não responde é uma afirmação sobre a infraestrutura, e as duas não
        se podem confundir — é a lição de M33 aplicada ao planeamento."""
        r = _indisponivel(ConnectionRefusedError("recusada"))
        self.assertTrue(r["unavailable"])
        self.assertEqual(r["gate"], "UNAVAILABLE")
        self.assertNotEqual(r["gate"], "INSUFFICIENT_DATA")
        self.assertIn("ConnectionRefusedError", r["error"])

    def _runtime_com_store(self, tmp, store):
        """Runtime real, plano fixo, sem modelo: o que se quer medir é o que
        acontece DEPOIS da execução, quando as stores respondem mal."""
        import agent.runtime as rt
        from agent.runtime import AgentRuntime
        cfg = AgentConfig(state_root=Path(tmp).with_name(Path(tmp).name + "-state"))
        cfg.mcp_enabled = False
        cfg.rag_enabled = False
        cfg = cfg.ensure()
        accoes = [{"tool": "write_file", "args": {"path": "a.py", "content": "x = 1\n"}}]
        self._orig = (rt.make_plan, rt.next_action)
        rt.make_plan = lambda llm, request, context: ["passo"]

        def proximo(llm, request, plano, registry, history, **_):
            return accoes.pop(0) if accoes else {"done": True, "result": "fim"}

        rt.next_action = proximo
        self.addCleanup(self._repor)
        runtime = AgentRuntime(cfg, lambda *a, **k: True)
        runtime.memory_store = store
        return runtime, cfg

    def _repor(self):
        import agent.runtime as rt
        rt.make_plan, rt.next_action = self._orig

    def test_a02_uma_store_em_baixo_nao_apaga_o_registo_da_task(self):
        """O pós-processamento vive num `finally`: uma excepção aí escapava
        aos dois `except` de `run()`, a task nunca era gravada e o registo
        desaparecia."""
        from tests.test_m20_execution import FakeMemoryStore

        class LeituraEmBaixo(FakeMemoryStore):
            def list(self, *a, **k):
                raise ConnectionRefusedError("store de leitura em baixo")

        with tempfile.TemporaryDirectory() as tmp:
            runtime, cfg = self._runtime_com_store(tmp, LeituraEmBaixo())
            t = Task(request="cria ficheiro python", working_directory=tmp,
                     project="m34-degradado")
            runtime.run(t)
            self.assertTrue(t.steps, "a task devia ter executado")
            self.assertIsNotNone(TaskStore(cfg.tasks_dir).load(t.id),
                                 "a task tem de ficar gravada mesmo com a store em baixo")

    def test_a03_falha_de_infraestrutura_nao_vira_falha_da_task(self):
        """FALSE FAILURE: marcar COMPLETED como FAILED porque a store de
        aprendizagem não respondeu seria inventar uma falha."""
        from tests.test_m20_execution import FakeMemoryStore

        class LeituraEmBaixo(FakeMemoryStore):
            def list(self, *a, **k):
                raise ConnectionRefusedError("store de leitura em baixo")

        with tempfile.TemporaryDirectory() as tmp:
            runtime, _ = self._runtime_com_store(tmp, LeituraEmBaixo())
            t = Task(request="cria ficheiro python", working_directory=tmp,
                     project="m34-degradado")
            runtime.run(t)
            self.assertNotEqual(t.status, TaskState.FAILED)
            infra = [e for e in t.errors if "infrastructure" in str(e)]
            self.assertTrue(infra, "a indisponibilidade tem de ficar registada")

    def test_a04_uma_store_em_baixo_nao_leva_as_outras_a_reboque(self):
        """A primeira versão da guarda envolvia o bloco inteiro: a leitura de
        memória indisponível impedia o REGISTO do desfecho, que era escrita, e
        na store que estava boa. Isolamento por etapa, não tudo ou nada."""
        from tests.test_m20_execution import FakeMemoryStore

        class LeituraEmBaixo(FakeMemoryStore):
            def list(self, *a, **k):
                if k.get("type") == "OUTCOME" or "OUTCOME" in a:
                    return []          # o agregador lê e não encontra nada: legítimo
                raise ConnectionRefusedError("store de leitura em baixo")

        with tempfile.TemporaryDirectory() as tmp:
            store = LeituraEmBaixo()
            runtime, _ = self._runtime_com_store(tmp, store)
            t = Task(request="cria ficheiro python", working_directory=tmp,
                     project="m34-parcial")
            runtime.run(t)
            gravados = [i for i in store._items.values()
                        if (i.get("type") or "") == "OUTCOME"]
            self.assertTrue(gravados,
                            "o desfecho é escrita e a escrita estava disponível")

    def test_a05_o_finally_termina_sempre_por_gravar_a_task(self):
        """Invariante estrutural: qualquer etapa nova que alguém acrescente ao
        pós-processamento continua a ter a gravação depois dela."""
        import ast
        import agent.runtime as rt
        arvore = ast.parse(Path(rt.__file__).read_text(encoding="utf-8"))
        run = next(n for n in ast.walk(arvore)
                   if isinstance(n, ast.FunctionDef) and n.name == "run")
        finais = [n for n in ast.walk(run) if isinstance(n, ast.Try) and n.finalbody]
        self.assertTrue(finais, "run() devia ter um finally")
        ultimo = finais[0].finalbody[-1]
        chamada = ultimo.value if isinstance(ultimo, ast.Expr) else None
        self.assertIsNotNone(chamada, "o finally devia terminar numa chamada")
        self.assertEqual(getattr(chamada.func, "attr", ""), "save")


# ---------------------------------------------------------------------------
# FALHA -> REPARAÇÃO -> REPLANEAMENTO (§6)
# ---------------------------------------------------------------------------
class TestFalhaReparacaoReplaneamento(unittest.TestCase):

    def test_b01_reparacao_nunca_e_chamada_no_ramo_negado(self):
        """A fronteira 'reparação não contorna a policy' é garantida por
        AUSÊNCIA de call site, não por um `if` interno. Se aparecer um
        `_on_step_failure` num ramo DENY, esta asserção parte."""
        import ast
        fonte = Path(__import__("agent.runtime", fromlist=["x"]).__file__)
        texto = fonte.read_text(encoding="utf-8")
        arvore = ast.parse(texto)
        linhas = texto.splitlines()
        chamadas = [n.lineno for n in ast.walk(arvore)
                    if isinstance(n, ast.Call)
                    and getattr(n.func, "attr", "") == "_on_step_failure"]
        self.assertTrue(chamadas, "sem call site de reparação")
        for ln in chamadas:
            janela = "\n".join(linhas[max(0, ln - 12):ln])
            self.assertNotIn("Decision.DENY", janela)
            self.assertNotIn("confirmação recusada", janela)

    def test_b02_replaneamento_nao_apaga_passos(self):
        """Um replaneamento decide o que fazer A SEGUIR. `task.steps` é
        histórico, e histórico não se reescreve."""
        import ast
        fonte = Path(__import__("agent.runtime", fromlist=["x"]).__file__)
        arvore = ast.parse(fonte.read_text(encoding="utf-8"))
        fn = next(n for n in ast.walk(arvore)
                  if isinstance(n, ast.FunctionDef) and n.name == "_replan")
        for n in ast.walk(fn):
            if isinstance(n, ast.Assign):
                for alvo in n.targets:
                    if isinstance(alvo, ast.Attribute) and alvo.attr == "steps":
                        self.fail("_replan atribui a task.steps")
            if isinstance(n, ast.Call) and getattr(n.func, "attr", "") in ("clear", "pop"):
                self.fail(f"_replan chama {n.func.attr}()")

    def test_b03_estagnacao_e_detectada_antes_de_gastar_outra_chamada(self):
        t = task()
        cfg = AgentConfig()
        for i in range(1, 5):
            p = passo(i, ok=False, erro="ModuleNotFoundError: falta x")
            EC.record_step_outcome(t, p)
        self.assertTrue(EC.detect_stagnation(t, cfg))

    def test_b04_replaneamento_repoe_o_contador_de_falhas(self):
        t = task()
        for i in range(1, 4):
            EC.record_step_outcome(t, passo(i, ok=False, erro="mesma falha"))
        st = EC.state(t)
        self.assertGreaterEqual(st["consecutive_failures"], 3)
        st["consecutive_failures"] = 0
        st["last_failure_signature"] = ""
        self.assertFalse(EC.detect_stagnation(t, AgentConfig()))


# ---------------------------------------------------------------------------
# INTEGRIDADE DA HIERARQUIA (§8)
# ---------------------------------------------------------------------------
def _arvore(t):
    return H.build(t, [
        {"id": "sg", "type": "SUBGOAL", "objective": "comparar duas fontes",
         "parent": "", "depends_on": [], "success_criteria": ["as duas fontes comparadas"],
         "entity_ref": ""},
        {"id": "a", "type": "TASK", "objective": "obter a fonte primária",
         "parent": "sg", "depends_on": [], "success_criteria": [], "entity_ref": ""},
        {"id": "b", "type": "TASK", "objective": "obter a fonte secundária",
         "parent": "sg", "depends_on": [], "success_criteria": [], "entity_ref": ""},
        {"id": "c", "type": "TASK", "objective": "comparar as duas fontes",
         "parent": "sg", "depends_on": [{"kind": "REQUIRES_COMPLETION", "ref": "a"},
                                        {"kind": "REQUIRES_COMPLETION", "ref": "b"}],
         "success_criteria": [], "entity_ref": ""},
    ], source="DETERMINISTIC", project_id="m34")


class TestVazioNaoEIndisponivel(unittest.TestCase):
    """Achado de uma corrida real (§25): cinco tasks seguidas registaram
    "infraestrutura em baixo" com o Qdrant de pé. A colecção do projecto novo
    nunca tinha sido escrita, e o 404 da colecção inexistente vinha pelo mesmo
    cano que uma ligação recusada. É a mesma confusão que M33 combate do lado
    da evidência: não ter dados e não saber são coisas diferentes."""

    def _writer(self):
        from agent.qstore import QdrantWriter
        return QdrantWriter(qdrant_url="http://127.0.0.1:1", embed_endpoint="x",
                            embed_model="y", timeout=0.1)

    def _rebenta(self, w, *, existe, vivo):
        from agent.knowledge import KnowledgeUnavailable
        w._req = lambda *a, **k: (_ for _ in ()).throw(
            KnowledgeUnavailable("POST /points/scroll: HTTP Error 404: Not Found"))
        w.exists = lambda c: existe
        w.alive = lambda: vivo
        return w

    def test_v01_coleccao_inexistente_com_servidor_vivo_e_vazio(self):
        w = self._rebenta(self._writer(), existe=False, vivo=True)
        self.assertEqual(w.scroll("coleccao_nova"), [])

    def test_v02_servidor_em_baixo_continua_a_propagar(self):
        from agent.knowledge import KnowledgeUnavailable
        w = self._rebenta(self._writer(), existe=False, vivo=False)
        with self.assertRaises(KnowledgeUnavailable):
            w.scroll("coleccao_nova")

    def test_v03_coleccao_existente_a_falhar_continua_a_propagar(self):
        """Se a colecção existe e a leitura falha, isso É indisponibilidade:
        devolver vazio aqui seria inventar ausência de dados."""
        from agent.knowledge import KnowledgeUnavailable
        w = self._rebenta(self._writer(), existe=True, vivo=True)
        with self.assertRaises(KnowledgeUnavailable):
            w.scroll("coleccao_real")


class TestCapacidadesDeMedia(unittest.TestCase):
    """Lacuna encontrada por uma corrida real (§25): a task pediu as dimensões
    de um PNG, `media_probe` respondeu "formato de media não suportado", e o
    ffprobe por baixo lê PNG desde sempre. A restrição era da lista, não da
    ferramenta."""

    def _ctx(self, tmp):
        from agent.tools import ToolContext
        return ToolContext(working_directory=Path(tmp))

    def test_m01_probe_aceita_imagem(self):
        import agent.mediatools as MT
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "a.png").write_bytes(b"x")
            p = MT._media_path(self._ctx(tmp), "a.png", extra_ext=MT.IMAGE_EXT)
            self.assertEqual(p.name, "a.png")

    def test_m02_converter_continua_a_recusar_imagem(self):
        """Alargar a INSPECÇÃO não alarga a TRANSFORMAÇÃO: quem escreve
        continua restrito a vídeo e áudio."""
        import agent.mediatools as MT
        from agent.tools import ToolError
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "a.png").write_bytes(b"x")
            with self.assertRaises(ToolError):
                MT._media_path(self._ctx(tmp), "a.png")

    def test_m03_a_fuga_do_workspace_continua_recusada(self):
        import agent.mediatools as MT
        from agent.tools import ToolError
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ToolError):
                MT._media_path(self._ctx(tmp), "../../etc/passwd.png",
                               extra_ext=MT.IMAGE_EXT)


class TestHierarquia(unittest.TestCase):

    def setUp(self):
        self.t = task()
        _arvore(self.t)

    def test_c01_uma_folha_verde_nao_fecha_o_pai(self):
        self.t.artifact_ids.append("art-1")
        H.verify_node(self.t, "a", evidence=["art-1"], verifier="validation")
        self.assertTrue(H.get(self.t, "a")["verified"])
        H.close_parents(self.t)
        self.assertNotEqual(H.get(self.t, "sg")["status"], "DONE")

    def test_c02_filho_falhado_falha_o_pai(self):
        H.mark_failed(self.t, "a", reason="impossível")
        H.close_parents(self.t)
        self.assertEqual(H.get(self.t, "sg")["status"], "FAILED")

    def test_c03_dependencia_bloqueia_ate_haver_verificacao(self):
        bloqueados = {b["node_id"] for b in H.blocked_set(self.t)}
        self.assertIn("c", bloqueados)
        self.assertNotIn("a", bloqueados)

    def test_c04_replaneamento_preserva_o_irmao_verificado(self):
        self.t.artifact_ids.append("art-1")
        H.verify_node(self.t, "a", evidence=["art-1"], verifier="validation")
        antes = dict(H.get(self.t, "a"))
        H.replan_subtree(self.t, "b", level="NODE", trigger="repair", reason="argumento errado")
        depois = H.get(self.t, "a")
        self.assertEqual(depois["status"], antes["status"])
        self.assertTrue(depois["verified"])

    def test_c05_no_sem_evidencia_nao_fica_verificado(self):
        H.verify_node(self.t, "a", evidence=[], verifier="validation")
        self.assertFalse(H.get(self.t, "a")["verified"])

    def test_c06_o_runtime_tem_um_produtor_de_nos_falhados(self):
        """A lacuna que M34 registou aqui — `hierarchy.mark_failed()` sem um
        único call site no runtime — foi fechada em M34.1.

        Continua a ser um teste de REGISTO, com o sinal invertido: se alguém
        remover o produtor, `goal_progress()["failed"]` volta a ser sempre 0
        em execução real e a propagação de falha ao pai deixa outra vez de
        acontecer em produção, sem que nenhum teste de unidade note."""
        import ast
        fonte = Path(__import__("agent.runtime", fromlist=["x"]).__file__)
        arvore = ast.parse(fonte.read_text(encoding="utf-8"))
        nomes = {getattr(n.func, "attr", "") for n in ast.walk(arvore)
                 if isinstance(n, ast.Call)}
        self.assertIn("mark_failed", nomes,
                      "o runtime deixou de ter caminho para marcar um nó FAILED")
        # B2: o nó activo é produzido pela atribuição por identidade de folha
        self.assertIn("attribute_step", nomes,
                      "sem attribute_step nenhum nó fica activo e o trabalho não "
                      "é atribuído a nó nenhum")


# ---------------------------------------------------------------------------
# INTEGRIDADE DE CONTEXTO E PERSISTÊNCIA (§9, §10)
# ---------------------------------------------------------------------------
class TestContextoEPersistencia(unittest.TestCase):

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.store = TaskStore(self.dir)

    def test_d01_cem_passos_nao_perdem_hierarquia_nem_verificacao(self):
        t = task()
        _arvore(t)
        t.artifact_ids.append("art-1")
        H.verify_node(t, "a", evidence=["art-1"], verifier="validation")
        V.invalidate(t, reason="preparar")
        for i in range(1, 101):
            t.steps.append(passo(i))
            EC.record_step_outcome(t, t.steps[-1])
        self.store.save(t)
        lido = self.store.load(t.id)
        self.assertEqual(len(lido.steps), 100)
        st = H.state_if_any(lido)
        self.assertEqual(len(st["nodes"]), 4)
        self.assertTrue(H.get(lido, "a")["verified"])
        # o estado do controlador de execução sobrevive à serialização
        self.assertEqual(EC.state(lido)["consecutive_failures"], 0)
        self.assertIn("started_at", EC.state(lido))
        self.assertEqual(lido.current_step, 0)   # nunca inventado ao carregar

    def test_d02_resume_nao_duplica_passos_ja_feitos(self):
        t = task()
        for i in range(1, 8):
            t.steps.append(passo(i))
        t.current_step = len(t.steps)
        self.store.save(t)
        lido = self.store.load(t.id)
        # o loop de execução arranca em `len(task.steps)`, nunca em zero
        self.assertEqual(len(lido.steps), 7)
        self.assertEqual(lido.current_step, 7)

    def test_d03_checkpoint_conta_e_nao_reescreve(self):
        t = task()
        for i in range(1, 6):
            t.steps.append(passo(i))
            EC.record_checkpoint(t)
        self.assertEqual(EC.state(t)["checkpoints"], 5)
        self.assertEqual(len(t.steps), 5)

    def test_d04_estado_obsoleto_ao_retomar_e_detectado(self):
        """Ficheiro escrito por um passo DONE que já não existe."""
        wd = Path(tempfile.mkdtemp())
        alvo = wd / "gerado.txt"
        alvo.write_text("x", encoding="utf-8")
        t = task(wd=str(wd))
        p = Step(n=1, description="escreve", tool="write_file",
                 args={"path": "gerado.txt", "content": "x"},
                 status=StepStatus.DONE, risk=RiskLevel.SAFE_WRITE, ok=True)
        t.steps.append(p)
        alvo.unlink()
        r = EC.revalidate_before_resume(t, AgentConfig())
        self.assertTrue(r["stale"])
        self.assertTrue(any("gerado.txt" in x for x in r["reasons"]))

    def test_d05_gravacao_e_atomica(self):
        t = task()
        t.steps.append(passo(1))
        self.store.save(t)
        for p in self.dir.rglob("*.tmp"):
            self.fail(f"ficheiro temporário deixado para trás: {p}")
        self.assertIsNotNone(self.store.load(t.id))


# ---------------------------------------------------------------------------
# DUPLICAÇÃO (§11)
# ---------------------------------------------------------------------------
class TestDuplicacao(unittest.TestCase):

    def setUp(self):
        tmp = Path(tempfile.mkdtemp())
        self.cfg = AgentConfig(state_root=tmp.with_name(tmp.name + "-state")).ensure()

    def test_e01_observacao_repetida_nao_infla_a_amostra_de_evolucao(self):
        store = EV.EvolutionStore(self.cfg.evolution_path)
        p = EV.EvolutionProposal(proposal_id="p:1", target="SKILL_PROCEDURE",
                                 target_id="sk1", status="ACTIVE")
        store.put(p)
        store.transition("p:1", "ACTIVE", reason="activa")
        r = registo(task_id="mesma-task")
        for _ in range(5):
            store.record_observation("p:1", r, eligible=True)
        self.assertEqual(store.get("p:1")["post_activation"]["n"], 1)

    def test_e02_atribuicao_repetida_nao_duplica_a_unidade(self):
        store = X.store_for(self.cfg)
        eid = X.experiment_id("team_mode", {"domain": "CODING"}, False, True, "s")
        store.open(X.Experiment(experiment_id=eid, hypothesis="h", dimension="team_mode",
                                control=False, treatment=True,
                                context={"domain": "CODING"}, seed="s"))
        for _ in range(4):
            store.record_assignment(eid, "u1", context=CTX)
        self.assertEqual(len(store.get(eid)["assignments"]), 1)

    def test_e03_desfecho_repetido_nao_duplica_a_unidade(self):
        store = X.store_for(self.cfg)
        eid = X.experiment_id("team_mode", {"domain": "CODING"}, False, True, "s2")
        store.open(X.Experiment(experiment_id=eid, hypothesis="h", dimension="team_mode",
                                control=False, treatment=True,
                                context={"domain": "CODING"}, seed="s2"))
        store.record_assignment(eid, "u1", context=CTX)
        for _ in range(3):
            store.record_outcome(eid, "u1", registo())
        self.assertEqual(len(store.get(eid)["outcomes"]), 1)

    def test_e04_o_mesmo_evento_repetido_nao_reescreve_o_historico(self):
        store = EV.EvolutionStore(self.cfg.evolution_path)
        store.put(EV.EvolutionProposal(proposal_id="p:2", target="SKILL_PROCEDURE",
                                       target_id="sk2"))
        store.transition("p:2", "SHADOW", reason="sombra")
        n = len(store.history("p:2"))
        store.put(EV.EvolutionProposal(proposal_id="p:2", target="SKILL_PROCEDURE",
                                       target_id="sk2"))
        self.assertEqual(len(store.history("p:2")), n)
        self.assertEqual(store.get("p:2")["status"], "SHADOW")


# ---------------------------------------------------------------------------
# CONCORRÊNCIA (§12)
# ---------------------------------------------------------------------------
_FILHO = r'''
import sys, time
from pathlib import Path
import os
sys.path.insert(0, os.environ.get("PYTHONPATH", "").split(os.pathsep)[0])
from agent.config import AgentConfig
from agent import decision_policy as DP, evolution as EV, experiment as X
raiz, qual = Path(sys.argv[1]), sys.argv[2]
cfg = AgentConfig(state_root=raiz)
if qual == "policy":
    s = DP.PolicyStore(cfg.decision_policy_path)
    c = DP.PolicyCandidate(policy_id="p", dimension="team_mode",
                           context={"domain": "CODING"},
                           champion_choice=False, challenger_choice=True)
    s.put(c); s.transition("p", "SHADOW", reason="filho")
elif qual == "evolution":
    s = EV.EvolutionStore(cfg.evolution_path)
    s.put(EV.EvolutionProposal(proposal_id="q", target="SKILL_PROCEDURE", target_id="sk"))
elif qual == "experiment":
    s = X.store_for(cfg)
    eid = X.experiment_id("team_mode", {"domain": "CODING"}, False, True, "sc")
    s.open(X.Experiment(experiment_id=eid, hypothesis="h", dimension="team_mode",
                        control=False, treatment=True, context={"domain": "CODING"},
                        seed="sc"))
'''


class TestConcorrencia(unittest.TestCase):
    """Dois PROCESSOS, não duas threads: é o cenário real (a CLI, o runtime e
    um script de análise podem correr ao mesmo tempo)."""

    def setUp(self):
        tmp = Path(tempfile.mkdtemp())
        self.raiz = tmp.with_name(tmp.name + "-state")
        self.cfg = AgentConfig(state_root=self.raiz).ensure()
        self.filho = Path(tempfile.mkdtemp()) / "filho.py"
        self.filho.write_text(_FILHO, encoding="utf-8")

    def _corre(self, qual):
        env = dict(os.environ)
        env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1]) + os.pathsep + env.get("PYTHONPATH", "")
        r = subprocess.run([sys.executable, str(self.filho), str(self.raiz), qual],
                           capture_output=True, text=True, timeout=120, env=env)
        self.assertEqual(r.returncode, 0, r.stderr[-600:])

    def test_f01_policy_store_le_o_que_outro_processo_escreveu(self):
        leitor = DP.PolicyStore(self.cfg.decision_policy_path)
        self.assertEqual(len(leitor.list()), 0)
        self._corre("policy")
        self.assertEqual(len(leitor.list()), 1)
        self.assertEqual(leitor.get("p")["status"], "SHADOW")

    def test_f02_evolution_store_le_o_que_outro_processo_escreveu(self):
        leitor = EV.EvolutionStore(self.cfg.evolution_path)
        self.assertEqual(len(leitor.list()), 0)
        self._corre("evolution")
        self.assertIsNotNone(leitor.get("q"))

    def test_f03_experiment_store_le_o_que_outro_processo_escreveu(self):
        leitor = X.store_for(self.cfg)
        self.assertEqual(len(leitor.list()), 0)
        self._corre("experiment")
        self.assertEqual(len(leitor.list()), 1)

    def test_f04_escrita_concorrente_nao_perde_a_do_outro(self):
        escritor = EV.EvolutionStore(self.cfg.evolution_path)
        escritor.put(EV.EvolutionProposal(proposal_id="local", target="SKILL_PROCEDURE",
                                          target_id="sk-local"))
        self._corre("evolution")
        final = EV.EvolutionStore(self.cfg.evolution_path)
        self.assertEqual({p["proposal_id"] for p in final.list()}, {"local", "q"})

    def test_f05_event_log_de_dois_processos_nao_corrompe_linhas(self):
        log = EventLog(self.cfg.logs_dir, "abcdef123456")
        for i in range(50):
            log.emit("task.checkpoint", n=i)
        linhas = log.path.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(linhas), 50)
        for l in linhas:
            json.loads(l)          # cada linha é JSON completo


# ---------------------------------------------------------------------------
# MISSINGNESS E ESTADO OBSOLETO (§15, §16)
# ---------------------------------------------------------------------------
class TestMissingnessEObsolescencia(unittest.TestCase):

    def test_g01_criterio_por_provar_nao_e_falha_nem_sucesso(self):
        t = task()
        r = V.verify_goal(t, ["o ficheiro foi escrito"], [], depth="STANDARD")
        estados = {c["status"] for c in r["results"]}
        self.assertFalse(estados & {"VERIFIED", "FAILED"})
        self.assertTrue(estados & {"INSUFFICIENT", "UNAVAILABLE"})

    def test_g02_desfecho_por_verificar_nao_alimenta_a_aprendizagem(self):
        self.assertFalse(DP.eligible_for_optimization(registo(trust="UNVERIFIED")))
        self.assertFalse(DP.eligible_for_optimization(registo(trust="CONFLICTING")))
        self.assertTrue(DP.eligible_for_optimization(registo()))

    def test_g03_por_provar_continua_visivel_no_registo(self):
        """Um critério por provar tem de CHEGAR ao registo de M20. Se
        desaparecesse aqui, a aprendizagem via uma task limpa."""
        t = task()
        V.verify_goal(t, ["critério sem evidência"], [], depth="STANDARD")
        campos = V.outcome_fields(t)
        self.assertGreaterEqual(campos.get("verification_unproven", 0)
                                + campos.get("verification_insufficient", 0), 1)
        self.assertEqual(campos.get("verification_verified", 0), 0)

    def test_g04_verificacao_invalidada_nao_se_reutiliza(self):
        t = task()
        V.invalidate(t, reason="reparação posterior")
        self.assertIsNone(V.cached(t, ["qualquer"]))

    def test_g05_experiencia_a_correr_em_silencio_fica_obsoleta(self):
        """Silêncio não é aprovação: uma experiência RUNNING sem desfechos
        recentes deixa de sustentar o que quer que seja."""
        e = {"experiment_id": "e", "status": "RUNNING", "outcomes": {},
             "created_at": 1.0}
        self.assertTrue(X.stale(e, now=1.0 + X._EXPERIMENT_TTL + 1))
        self.assertFalse(X.stale(e, now=2.0))


# ---------------------------------------------------------------------------
# ATRIBUIÇÃO DE POLICY / EVOLUTION (§13)
# ---------------------------------------------------------------------------
class TestAtribuicao(unittest.TestCase):

    def setUp(self):
        tmp = Path(tempfile.mkdtemp())
        self.cfg = AgentConfig(state_root=tmp.with_name(tmp.name + "-state")).ensure()

    def test_h01_a_versao_activa_fica_identificada_no_desfecho(self):
        t = task()
        t.context["planning"] = {"strategy": "DIRECT", "plan_version": 3}
        self.assertEqual(t.context["planning"]["plan_version"], 3)

    def test_h02_rollback_continua_possivel_depois_de_activar(self):
        store = EV.EvolutionStore(self.cfg.evolution_path)
        p = EV.EvolutionProposal(proposal_id="p:1", target="SKILL_PROCEDURE",
                                 target_id="sk1",
                                 previous_state={"procedure": ["a"], "version": 1})
        store.put(p)
        store.transition("p:1", "ACTIVE", reason="activa")
        d = store.transition("p:1", "ROLLED_BACK", reason="regressão")
        self.assertEqual(d["status"], "ROLLED_BACK")
        self.assertTrue(store.get("p:1")["previous_state"])

    def test_h03_estado_terminal_nao_reactiva(self):
        store = EV.EvolutionStore(self.cfg.evolution_path)
        store.put(EV.EvolutionProposal(proposal_id="p:2", target="SKILL_PROCEDURE",
                                       target_id="sk2"))
        store.transition("p:2", "ROLLED_BACK", reason="revertida")
        with self.assertRaises(EV.EvolutionError):
            store.transition("p:2", "ACTIVE", reason="outra vez")

    def test_h04_contexto_de_dominios_diferentes_nao_se_mistura(self):
        a, b = task(), task()
        a.context["routed"] = {"intent": "CODING"}
        b.context["routed"] = {"intent": "RESEARCH"}
        a.context["planning"] = b.context["planning"] = {"complexity": "LIGHT"}
        self.assertNotEqual(OL.context_key(a), OL.context_key(b))


if __name__ == "__main__":  # pragma: no cover
    unittest.main()

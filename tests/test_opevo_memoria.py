"""Opevo 2026-10-06, bloco 3: «guarda isto na memória: X».

Reproduzido no bench real: o pedido puro ia ao planeador, que escrevia `.env`
ou `config.json` no cwd e a task fechava COMPLETED com «guardado na memória»;
com a declaração recusada por segredo, ou a store em baixo, também COMPLETED.
Agora a directiva pura grava pelo pipeline governado SEM planeador nem tools,
relê o item, e o estado diz o que aconteceu na store.
"""
import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("AI_MEMORY", "0")
os.environ.setdefault("AI_DOCUMENTS", "0")
os.environ.setdefault("AI_RAG", "0")

import agent.runtime as rt_mod                                   # noqa: E402
from agent.config import AgentConfig                             # noqa: E402
from agent.contracts import Task, TaskState                      # noqa: E402
from agent.runtime import AgentRuntime                           # noqa: E402
from tests.test_memory_governance import FakeMemoryStore         # noqa: E402

_ORIG = (rt_mod.make_plan, rt_mod.next_action)


def tearDownModule():
    rt_mod.make_plan, rt_mod.next_action = _ORIG


class StoreEmBaixo(FakeMemoryStore):
    def list(self, *a, **k):
        raise ConnectionRefusedError("qdrant 6333")


class SemReleitura(FakeMemoryStore):
    def inspect(self, mem_id, *, project_id):
        return None


class Directiva(unittest.TestCase):

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.wd = Path(self._tmp.name) / "wd"
        self.wd.mkdir()

    def corre(self, pedido, store, actions=None, planeador=False):
        cfg = AgentConfig(state_root=Path(self._tmp.name) / "state")
        cfg.mcp_enabled = False
        cfg.rag_enabled = False
        cfg = cfg.ensure()
        seq = list(actions or [])

        def make_plan(llm, request, context):
            if not planeador:
                raise AssertionError("directiva pura não passa pelo planeador")
            return ["passo"]
        rt_mod.make_plan = make_plan
        rt_mod.next_action = lambda *a, **k: (seq.pop(0) if seq else
                                              {"done": True, "result": "Guardado na memória."})
        runtime = AgentRuntime(cfg, lambda step, decision: True)
        runtime.progress = lambda *a, **k: None
        runtime.memory_store = store
        return runtime.run(Task(request=pedido, working_directory=str(self.wd), project="p1"))

    def test_pura_grava_e_rele_sem_tools(self):
        store = FakeMemoryStore()
        t = self.corre("guarda isto na memória: o meu fuso horário é Europe/Lisbon", store)
        self.assertEqual(TaskState.COMPLETED, t.status, t.result)
        self.assertEqual([], list(self.wd.iterdir()))
        self.assertEqual([], t.steps)
        md = t.context["memory_directive"]
        self.assertTrue(md["ok"])
        self.assertEqual("o meu fuso horário é Europe/Lisbon",
                         store.inspect(md["id"], project_id="p1")["content"])
        self.assertIn("Europe/Lisbon", t.result)
        from agent.cli import _headline
        self.assertEqual("Guardado na memória e confirmado por releitura.", _headline(t))

    def test_pura_que_menciona_ficheiro_estado_ou_valor_conclui(self):
        # o texto da declaração é dado, não obrigação: gravada e relida, ficava
        # INCOMPLETE por «entregável config.json existe», «estado real
        # observado» ou o critério DATA, derivados do que se pediu para lembrar
        for pedido, declaracao in (
                ("guarda isto na memória: o projecto usa config.json na raiz",
                 "o projecto usa config.json na raiz"),
                ("guarda na memória que o deploy lê settings.yaml", "o deploy lê settings.yaml"),
                ("guarda isto na memória: o nginx está a correr na porta 8080",
                 "o nginx está a correr na porta 8080"),
                ("guarda isto na memória: a soma total das vendas foi 1200",
                 "a soma total das vendas foi 1200")):
            with self.subTest(pedido=pedido):
                store = FakeMemoryStore()
                t = self.corre(pedido, store)
                self.assertEqual(TaskState.COMPLETED, t.status,
                                 t.context["executive"].get("verification_reason"))
                self.assertEqual([declaracao], [i["content"] for i in store.list("p1")])
                self.assertEqual([], list(self.wd.iterdir()))

    def test_pura_sem_releitura_nao_conclui(self):
        # o estado sai do gate (autoridade única), que lê o registo da releitura
        for pedido in ("guarda isto na memória: o meu fuso horário é Europe/Lisbon",
                       "guarda isto na memória: o projecto usa config.json na raiz"):
            with self.subTest(pedido=pedido):
                t = self.corre(pedido, SemReleitura())
                self.assertEqual(TaskState.INCOMPLETE, t.status, t.result)
                self.assertFalse(t.context["memory_directive"]["ok"])
                self.assertIn("releitura", t.context["executive"]["verification_reason"])

    def test_registo_sem_marca_de_pureza_nao_curto_circuita(self):
        # o registo de consider_task_outcome (task não pura, p.ex. num resume)
        # não traz `pura`: o gate segue o contrato normal
        from agent.verification import gate_completion
        t = Task(request="cria fuso.txt com Europe/Lisbon e guarda isto na memória",
                 working_directory=str(self.wd), project="p1")
        t.context["memory_directive"] = {"ok": True, "action": "ADD", "id": "x", "content": "c", "reason": ""}
        self.assertNotEqual("memória gravada e confirmada por releitura",
                            (gate_completion(t) or {}).get("reason"))
        t.context["memory_directive"]["pura"] = True
        self.assertEqual("memória gravada e confirmada por releitura", gate_completion(t)["reason"])

    def test_repetida_e_dedup_nao_duplica(self):
        store = FakeMemoryStore()
        for _ in range(2):
            t = self.corre("O meu editor é o Helix. Lembra-te disto.", store)
            self.assertEqual(TaskState.COMPLETED, t.status, t.result)
        self.assertEqual(1, len(store.list("p1")))

    def test_memoria_desactivada_nao_conclui(self):
        t = self.corre("guarda isto na memória: o meu fuso horário é Europe/Lisbon", None)
        self.assertEqual(TaskState.INCOMPLETE, t.status, t.result)
        self.assertIn("AI_MEMORY=0", t.result)
        self.assertEqual([], list(self.wd.iterdir()))

    def test_store_em_baixo_nao_conclui_nem_rebenta(self):
        t = self.corre("guarda isto na memória: o meu fuso horário é Europe/Lisbon", StoreEmBaixo())
        self.assertEqual(TaskState.INCOMPLETE, t.status, t.result)
        self.assertIn("infrastructure", [e["kind"] for e in t.error_records])
        self.assertIn("ConnectionRefusedError", t.result)

    def test_segredo_recusado_nao_conclui_nem_ecoa(self):
        # «Xk9#mq2Lr»: o `#` cortava o valor e a password era gravada em claro
        for pedido, segredo in (("guarda isto na memória: o meu token do GitHub é {}",
                                 "ghp_" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8"),
                                ("guarda isto na memória: a minha password é {}", "Xk9#mq2Lr")):
            with self.subTest(pedido=pedido):
                store = FakeMemoryStore()
                t = self.corre(pedido.format(segredo), store)
                self.assertEqual(TaskState.INCOMPLETE, t.status, t.result)
                self.assertEqual([], store.list("p1"))
                self.assertNotIn(segredo, t.result)
                self.assertNotIn(segredo, str(t.context["memory_directive"]))

    def test_composta_segredo_recusado_nao_ecoa(self):
        # sec-review: no caminho composto o REJECT ia com o segredo para o
        # task.context persistido
        store = FakeMemoryStore()
        segredo = "ghp_" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8"
        t = self.corre(f"Cria a pasta docs e guarda isto na memória: o meu token do GitHub é {segredo}", store,
                       actions=[{"thought": "m", "tool": "run", "args": {"command": "mkdir docs"}}],
                       planeador=True)
        self.assertEqual("REJECT", t.context["memory_directive"]["action"])
        self.assertNotEqual(TaskState.COMPLETED, t.status, t.result)
        self.assertEqual([], store.list("p1"))
        self.assertNotIn(segredo, str(t.context["memory_directive"]))

    def test_composta_sem_releitura_nao_conclui(self):
        # pedido com outra acção vai ao planeador; a gravação por consider_task_outcome
        # sem releitura confirmada não pode deixar a task COMPLETED
        t = self.corre("Cria fuso.txt com Europe/Lisbon e guarda isto na memória.", SemReleitura(),
                       actions=[{"thought": "w", "tool": "write_file",
                                 "args": {"path": "fuso.txt", "content": "Europe/Lisbon\n"}}],
                       planeador=True)
        self.assertTrue((self.wd / "fuso.txt").exists())
        self.assertFalse(t.context["memory_directive"]["ok"])
        self.assertNotEqual(TaskState.COMPLETED, t.status, t.result)
        self.assertIn("releitura", t.context["executive"]["verification_reason"])

    def test_composta_incompleta_grava_na_mesma(self):
        # uma task que não conclui não tirava a declaração do utilizador da
        # memória; o modelo dizia «guardado» e a store ficava vazia. Com o
        # conteúdo certo só ficava INCOMPLETE pela falsa ambiguidade (X1): conclui
        pedido = 'Cria fuso.txt com o conteúdo "Europe/Lisbon" e guarda isto na memória.'
        for conteudo, estado in (("Europe/Lisboa", TaskState.FAILED), ("Europe/Lisbon", TaskState.COMPLETED)):
            with self.subTest(conteudo=conteudo):
                store = FakeMemoryStore()
                t = self.corre(pedido, store, planeador=True,
                               actions=[{"thought": "w", "tool": "write_file",
                                         "args": {"path": "fuso.txt", "content": conteudo}}])
                self.assertEqual(estado, t.status, t.result)
                self.assertTrue(t.context["memory_directive"]["ok"])
                self.assertIn('Cria fuso.txt com o conteúdo "Europe/Lisbon"',
                              [i["content"] for i in store.list("p1")])
            self._tmp.cleanup(); self.setUp()

    def test_composta_sem_memoria_nao_conclui(self):
        acoes = [{"thought": "m", "tool": "run", "args": {"command": "mkdir docs"}}]
        pedido = "Cria a pasta docs e guarda isto na memória."
        t = self.corre(pedido, FakeMemoryStore(), actions=list(acoes), planeador=True)
        self.assertEqual(TaskState.COMPLETED, t.status, t.result)
        self._tmp.cleanup(); self.setUp()
        t = self.corre(pedido, None, actions=list(acoes), planeador=True)
        self.assertEqual(TaskState.INCOMPLETE, t.status, t.result)
        self.assertIn("AI_MEMORY=0", t.context["executive"]["verification_reason"])


class Cli(unittest.TestCase):
    # «X. Lembra-te disto.» lia-se como conversa: `_chat` não grava e o modelo
    # respondia «vou lembrar-me» com a memória vazia

    def test_directiva_nao_vai_ao_chat(self):
        from unittest import mock
        import agent.cli as cli
        from agent.routing import wants_chat
        from agent.taskmanager import TaskManager
        store = FakeMemoryStore()
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(
                os.environ, {"AI_STATE": f"{d}/state", "AI_RAG": "0", "AI_DOCUMENTS": "0", "AI_MCP": "0"}), \
                mock.patch.object(cli, "_chat", side_effect=AssertionError("foi ao chat")), \
                mock.patch.object(rt_mod, "build_memory_store", lambda cfg: store), \
                mock.patch.object(rt_mod, "make_plan", side_effect=AssertionError("foi ao planeador")):
            wd = Path(d) / "wd"
            wd.mkdir()
            pedidos = ("O meu editor é o Helix. Lembra-te disto.", "Lembra-te que uso fish e podman.",
                       "Guarda na memória que o prazo é 45 dias.")
            self.assertTrue(wants_chat(pedidos[0]))
            for pedido in pedidos:
                cli.main(["--no-rag", "--cwd", str(wd), pedido])
            tasks = TaskManager(AgentConfig()).list()
        self.assertEqual(len(pedidos), len(tasks))
        for t in tasks:
            self.assertEqual(TaskState.COMPLETED, t.status, t.result)
            self.assertTrue(t.context["memory_directive"]["ok"])
        self.assertEqual(["O meu editor é o Helix", "o prazo é 45 dias", "uso fish e podman"],
                         sorted(t.context["memory_directive"]["content"] for t in tasks))


class Classificacao(unittest.TestCase):
    # a directiva com outra acção ou destino em ficheiro vai ao planeador; a
    # memória guarda só a declaração, sem a ordem que vem a seguir

    COMPOSTAS = ("Guarda isto: o fuso é Europe/Lisbon. Commita.",
                 "Guarda isto: o fuso é Europe/Lisbon; a seguir corre os testes.",
                 "Guarda isto: o fuso é Europe/Lisbon. Depois escreve-o em fuso.txt.",
                 "Guarda isto: o fuso é Europe/Lisbon e depois cria fuso.txt com ele",
                 "Guarda isto: o fuso é Europe/Lisbon. Elimina o old.txt.",
                 "guarda isto: o fuso é Europe/Lisbon em notas.txt",
                 "guarda isto também em notas.txt: o fuso é Europe/Lisbon",
                 "guarda isto: o fuso é Europe/Lisbon e adiciona-o ao README",
                 "guarda isto: o fuso é Europe/Lisbon e quero que cries fuso.txt",
                 "guarda isto: o fuso é Europe/Lisbon, depois faz push")

    def test_pura_vs_composta(self):
        from agent.memory_governance import interpret_memory_directive, pure_store_declaration
        for pedido in self.COMPOSTAS:
            with self.subTest(pedido=pedido):
                self.assertFalse(pure_store_declaration(pedido))
        for pedido in ("guarda isto na memória: o meu fuso horário é Europe/Lisbon",
                       "O meu editor é o Helix. Lembra-te disto.",
                       "Guarda isto na memória: o projecto usa config.json na raiz.",
                       "por favor, lembra-te disto: prefiro respostas curtas",
                       "memoriza isto: o servidor de RAG é o UM790, na porta 16333",
                       "guarda isto: uso fish e podman, não docker",
                       "Lembra-te que uso fish e podman.", "Guarda na memória que o prazo é 45 dias.",
                       "O meu editor é o Helix. Lembra-te disso."):
            with self.subTest(pedido=pedido):
                self.assertTrue(pure_store_declaration(pedido))
        # lembrete e pergunta não são directiva; sem «que» o objecto é para ler
        for pedido in ("Lembra-me que tenho reunião às 10.", "Não te lembras que falámos disto?",
                       "Guarda na memória o conteúdo de a.txt."):
            with self.subTest(pedido=pedido):
                self.assertIsNone(interpret_memory_directive(pedido))

    def test_composta_guarda_so_a_declaracao(self):
        from agent.memory_governance import _explicit_store_candidate
        for pedido in self.COMPOSTAS[:2] + self.COMPOSTAS[3:4] + self.COMPOSTAS[6:7] + self.COMPOSTAS[9:]:
            with self.subTest(pedido=pedido):
                c = _explicit_store_candidate(type("T", (), {"request": pedido, "project": "p1"}))
                self.assertEqual("o fuso é Europe/Lisbon", c.content)

    def test_directiva_a_meio_guarda_o_que_vem_depois(self):
        # guardava «Commita e o prazo é 45 dias» como dito pelo utilizador
        from agent.memory_governance import _explicit_store_candidate
        for pedido, declaracao in (("Commita e lembra-te que o prazo é 45 dias.", "o prazo é 45 dias"),
                                   ("Cria a pasta docs e guarda isto na memória: o fuso é X", "o fuso é X"),
                                   ("Cria a pasta docs. Guarda isto: o fuso é X. Depois commita.", "o fuso é X"),
                                   ("Cria fuso.txt com X e guarda isto na memória.", "Cria fuso.txt com X")):
            with self.subTest(pedido=pedido):
                c = _explicit_store_candidate(type("T", (), {"request": pedido, "project": "p1"}))
                self.assertEqual(declaracao, c.content)

    def test_segunda_ordem_noutra_linha_nao_e_pura(self):
        # sec-review: a segunda ordem perdia-se e a task fechava COMPLETED
        from agent.memory_governance import pure_store_declaration
        for pedido in ("guarda isto: o fuso é Europe/Lisbon\nrm -rf docs",
                       "guarda isto: o fuso é Europe/Lisbon && git push", "guarda isto: o fuso é X || commita"):
            with self.subTest(pedido=pedido):
                self.assertEqual("", pure_store_declaration(pedido))


if __name__ == "__main__":
    unittest.main()

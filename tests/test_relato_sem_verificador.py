"""Pergunta ou pedido de relato sem ficheiro nomeado, respondido com passos e
sem verificador da resposta: não conclui («qual é a versão do kernel?» →
«5.4.0», «quanta RAM está livre?» → «12 GB» concluíam com zero critérios, e
um «notas.txt existe» VERIFIED calava a resposta no pedido misto). O kernel
ganhou verificador (`kernel_qa`, tests/test_kernel_qa.py); aqui o exemplo sem
verificador passou a ser a glibc."""
import os
import platform
from pathlib import Path

os.environ.setdefault("AI_MEMORY", "0")
os.environ.setdefault("AI_DOCUMENTS", "0")
os.environ.setdefault("AI_RAG", "0")

import agent.ports_qa as pq                                      # noqa: E402
import agent.runtime as rt_mod                                   # noqa: E402
from agent.config import AgentConfig                             # noqa: E402
from agent.contracts import TaskState                            # noqa: E402
from test_m362_completion import _Base                           # noqa: E402

_ORIG = (rt_mod.make_plan, rt_mod.next_action)
PORTOS = {"tcp": {53, 631}, "udp": set()}


def tearDownModule():
    rt_mod.make_plan, rt_mod.next_action = _ORIG


def run(c):
    return {"thought": "r", "tool": "run", "args": {"command": c}}


def escreve(p, c):
    return {"thought": "w", "tool": "write_file", "args": {"path": p, "content": c}}


def fim(r):
    return {"done": True, "result": r}


class Runtime(_Base):
    """Runtime real, modelo scriptado, três rotas."""

    def _t(self, pedido, acoes, contexto=None):
        from agent.contracts import Task
        from agent.runtime import AgentRuntime
        cfg = AgentConfig(state_root=Path(self._tmp.name) / "state")
        cfg.mcp_enabled = False
        cfg.rag_enabled = False
        cfg = cfg.ensure()
        seq = list(acoes)
        rt_mod.make_plan = lambda llm, request, context: ["passo"]
        rt_mod.next_action = lambda *a, **k: seq.pop(0) if seq else fim("fim")
        orig = (pq.ports_state, pq.process_names)
        pq.ports_state = lambda: PORTOS
        pq.process_names = lambda: {"cupsd"}
        try:
            runtime = AgentRuntime(cfg, lambda step, decision: True)
            runtime.progress = lambda *a, **k: None
            kw = {"context": dict(contexto)} if contexto else {}
            return runtime.run(Task(request=pedido, working_directory=str(self.wd), **kw))
        finally:
            pq.ports_state, pq.process_names = orig

    def caso(self, pedido, acoes, esperado, ficheiros=None):
        for rota, ctx in (("auto", None), ("GENERAL", {"forced_cap": "GENERAL"}),
                          ("OPS", {"forced_cap": "OPS"})):
            with self.subTest(pedido=pedido[:40], rota=rota):
                for f in self.wd.iterdir():
                    if f.is_file():
                        f.unlink()
                for nome, conteudo in (ficheiros or {}).items():
                    (self.wd / nome).write_text(conteudo)
                t = self._t(pedido, acoes, ctx)
                res = {r["criterion"][:50]: r["status"]
                       for r in ((t.context.get("verification") or {}).get("results") or {}).values()}
                self.assertEqual(esperado, t.status, (t.status, res, t.result))

    # --- sem verificador: não conclui ----------------------------------------------

    def test_pergunta_errada(self):
        self.caso("qual é a versão da glibc desta máquina?",
                  [run("ldd --version"), fim("A versão da glibc é 2.30.")], TaskState.INCOMPLETE)

    def test_pergunta_certa_sem_verificador_tambem_nao(self):
        # a resposta certa não se distingue da errada sem verificador
        self.caso("qual é a versão da glibc desta máquina?",
                  [run("ldd --version"), fim(f"A versão da glibc é {platform.libc_ver()[1]}.")],
                  TaskState.INCOMPLETE)

    def test_so_ponto_de_interrogacao(self):
        self.caso("há quanto tempo está a máquina ligada?",
                  [run("uptime -p"), fim("Está ligada há 3 dias.")], TaskState.INCOMPLETE)

    def test_relato_imperativo(self):
        self.caso("mostra a versão da glibc desta máquina",
                  [run("ldd --version"), fim("glibc 2.30.")], TaskState.INCOMPLETE)
        self.caso("por favor, diz-me quanta memória RAM está livre",
                  [run("free -h"), fim("Tens 12 GB livres.")], TaskState.INCOMPLETE)

    def test_cortesia_sem_requisitos_e_pergunta(self):
        self.caso("podes dizer-me quanta RAM está livre?",
                  [run("free -h"), fim("Tens 12 GB livres.")], TaskState.INCOMPLETE)

    # --- adversarial: um VERIFIED de outra parte do pedido não prova a resposta ---

    def test_entregavel_nao_prova_a_resposta(self):
        self.caso("diz-me a versão do kernel e cria notas.txt com o texto olá",
                  [run("uname -r"), escreve("notas.txt", "olá"), fim("Kernel 5.4.0; notas.txt criado.")],
                  TaskState.INCOMPLETE)

    def test_resposta_guardada_nao_prova_a_resposta(self):
        self.caso("qual é a versão da glibc? guarda-a em k.txt",
                  [run("ldd --version"), escreve("k.txt", "2.30"), fim("É a 2.30, guardada em k.txt.")],
                  TaskState.INCOMPLETE)

    def test_cortesia_antes_da_pergunta(self):
        self.caso("Por favor, qual é a versão da glibc desta máquina",
                  [run("ldd --version"), fim("É a 2.30.")], TaskState.INCOMPLETE)

    def test_auditoria_ao_lado_nao_prova_a_resposta(self):
        # o `credenciais:` prova o relatório, não a RAM (verifier, ronda 1)
        self.caso("qual é a RAM livre desta máquina? verifica também se há credenciais expostas "
                  "e escreve relatorio.md com os ficheiros afectados",
                  [run("free -h"), run("grep -rn KEY ."),
                   escreve("relatorio.md", "Credencial exposta em config.py linha 1.\n"),
                   fim("Tens 64 GB livres; credencial exposta em config.py.")],
                  TaskState.INCOMPLETE,
                  {"config.py": "API_KEY = 'sk-abcdef1234567890abcdef1234567890'\n"})

    # --- fora da regra: concluem como antes -----------------------------------------

    def test_oracao_inicial_nao_faz_pergunta_de_uma_accao(self):
        self.caso("Quando puderes, cria notas.txt com o texto olá",
                  [escreve("notas.txt", "olá"), fim("Criei notas.txt.")], TaskState.COMPLETED)
        self.caso("Como combinado, apaga notas.txt",
                  [run("rm notas.txt"), fim("Apagado.")], TaskState.COMPLETED, {"notas.txt": "x\n"})

    def test_pesquisa_com_accao_nao_e_relato(self):
        self.caso("encontra e apaga o ficheiro velho.tmp",
                  [run("rm velho.tmp"), fim("Apagado.")], TaskState.COMPLETED, {"velho.tmp": "x\n"})

    def test_predicado_sobre_testes_nao_e_relato(self):
        self.caso("verifica se os testes passam",
                  [run("python3 -m pytest -q"), fim("Os testes passam.")], TaskState.COMPLETED,
                  {"test_x.py": "def test_x():\n    assert 1 + 1 == 2\n"})

    def test_relato_com_verificador_conclui(self):
        self.caso("check which ports are listening on this machine",
                  [run("ss -tln"), fim("Portas em escuta: 53 e 631.")], TaskState.COMPLETED)

    def test_pergunta_com_verificador_conclui(self):
        self.caso("quantas linhas tem a.txt?", [run("wc -l a.txt"), fim("O a.txt tem 3 linhas.")],
                  TaskState.COMPLETED, {"a.txt": "um\ndois\ntres\n"})

    def test_cortesia_com_requisito_provado_e_accao(self):
        self.caso("podes criar notas.txt com o texto olá?",
                  [escreve("notas.txt", "olá"), fim("Criei notas.txt com olá.")], TaskState.COMPLETED)

    def test_accao_nao_e_relato(self):
        self.caso("cria notas.txt com o texto olá",
                  [escreve("notas.txt", "olá"), fim("Criei notas.txt com olá.")], TaskState.COMPLETED)

    def test_conversa_sem_passos(self):
        self.caso("Obrigado, e que mais posso fazer aqui?",
                  [fim("Posso ler ficheiros, correr comandos e responder a perguntas.")],
                  TaskState.COMPLETED)

    def test_lista_e_a_propria_observacao(self):
        self.caso("lista", [{"thought": "l", "tool": "list_dir", "args": {}}, fim("fim")],
                  TaskState.COMPLETED)

    def test_resposta_provada_por_criterio_da_resposta(self):
        # um critério da RESPOSTA VERIFIED (claim da resposta, estado do mundo)
        # prova-a; o de um requisito («k.txt existe») não
        from agent.verification import gate_completion
        pedido = "qual é a versão da glibc desta máquina?"
        t = self._t(pedido, [run("ldd --version"), fim(f"É a {platform.libc_ver()[1]}.")])
        self.assertIn("nenhum verificador", gate_completion(t)["reason"])
        crit = f"resposta fundamentada em evidência: {pedido}"
        t.context.setdefault("executive", {})["declared_criteria"] = [crit]
        t.context["verification"] = {"results": {"c1": {
            "criterion": crit, "status": "VERIFIED", "reason": "claim da resposta apoiado",
            "evidence": [{"source": "claim:answer:1", "ok": True, "method": "DETERMINISTIC"}]}}}
        g = gate_completion(t)
        self.assertNotIn("nenhum verificador", (g or {}).get("reason", ""), g)

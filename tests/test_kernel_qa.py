"""Prova positiva para «podes ver qual é a versão do kernel e guardá-la em
k.txt?» (`agent/kernel_qa.py`): o ficheiro existir não prova o valor. Concluir
exige o valor lido pelo validador, a observação por uma ferramenta no trace e
cada superfície (resposta, destino escrito pela task) igual a esse valor."""
import json
import os
from pathlib import Path

import pytest

os.environ.setdefault("AI_MEMORY", "0")
os.environ.setdefault("AI_DOCUMENTS", "0")
os.environ.setdefault("AI_RAG", "0")

import agent.kernel_qa as kq                                     # noqa: E402
import agent.runtime as rt_mod                                   # noqa: E402
from agent.config import AgentConfig                             # noqa: E402
from agent.contracts import Step, TaskState                      # noqa: E402
from agent.kernel_qa import (_comando_de_leitura, kernel_obligations, kernel_result,  # noqa: E402
                             observed, surface_result)
from agent.verification import gate_completion                   # noqa: E402
from test_m362_completion import _Base                           # noqa: E402

_ORIG = (rt_mod.make_plan, rt_mod.next_action)
R = kq.kernel_release()
X = "6.8.0-45-generic"
P = "Podes ver qual é a versão do kernel e guardá-la em k.txt?"
DATA = "cálculo/validação de dados confirmado deterministicamente"


def tearDownModule():
    rt_mod.make_plan, rt_mod.next_action = _ORIG


def run(c):
    return {"thought": "r", "tool": "run", "args": {"command": c}}


def escreve(p, c):
    return {"thought": "w", "tool": "write_file", "args": {"path": p, "content": c}}


def fim(r):
    return {"done": True, "result": r}


def test_maquina_tem_versao():
    assert R and R[0].isdigit(), R


# --- pedido ---------------------------------------------------------------------
@pytest.mark.parametrize("pedido,destinos", [
    (P, ["k.txt"]),
    ("qual é a versão do kernel desta máquina?", []),
    ("Qual a versão do kernel?", []),
    ("mostra a versão do kernel", []),
    ("diz-me a versão do kernel em uso, por favor", []),
    ("what kernel version is this machine running?", []),
    ("what kernel release is this machine currently running?", []),
    ("vê a versão do kernel e guarda-a em k.txt", ["k.txt"]),
    ("guarda a versão do kernel em k.txt", ["k.txt"]),
    ("check the kernel version and save it to k.txt", ["k.txt"]),
    ("check the kernel version and write it into the file out/k.txt", ["out/k.txt"]),
    ('guarda a versão do kernel em "versao kernel.txt"', ["versao kernel.txt"]),
    ("guarda a versão do kernel em «k (1).txt»", ["k (1).txt"]),
    ("guarda a versão do kernel em k-v_1.2.txt", ["k-v_1.2.txt"]),
    ("guarda a versão do kernel em kernel.lock", ["kernel.lock"]),
    ("Guarda a versão do kernel desta máquina em versao.txt e diz-me qual é", ["versao.txt"]),
    ("qual é a versão do kernel? guarda-a em k.txt", ["k.txt"]),
    ("que versão do kernel está a correr nesta máquina?", []),
    ("Por favor, qual é a versão do kernel desta máquina", []),
    ("can you check the kernel version on this machine?", []),
])
def test_pedido_reconhecido(pedido, destinos):
    obs = kernel_obligations(pedido)
    assert len(obs) == 1 and obs[0]["destinos"] == destinos, obs


@pytest.mark.parametrize("pedido", [
    "qual é a versão do kernel do servidor?",                    # outra máquina
    "que versão do kernel está instalada?",                      # instalado ≠ a correr
    "qual é a versão mais recente do kernel?",
    "a versão do kernel é maior do que 6.1?",                    # comparação
    "actualiza o kernel para a última versão",
    "diz-me a versão do kernel e cria notas.txt com o texto olá",  # outra obrigação
    "qual é a versão do kernel e da glibc?",
    "qual é o kernel?",                                          # sem «versão»
    "guarda a versão do kernel",                                 # sem destino
    "guarda a versão do kernel em k.txt e em k2.txt",            # dois destinos
    "guarda a versão do kernel em k.txt, em k2.txt",
    "guarda a versão do kernel em /tmp/k.txt",                   # fora do workspace
    "guarda a versão do kernel em ../k.txt",
    "guarda a versão do kernel em ~/k.txt",
    'guarda a versão do kernel em "~/k.txt"',
    'guarda a versão do kernel em "/tmp/k.txt"',
    "qual é a versão do kernel do host 2?",                      # dígitos
    "não me digas a versão do kernel",
    "qual é a versão do kernel em k.txt?",                       # ler, não escrever
    "a versão do kernel",                                        # nem pergunta nem ordem
    "explica o que mudou na versão do kernel",
    # verifier, ronda 1: particípios são o que já lá está (ler), não ordem de escrever
    "qual é a versão do kernel guardada em k.txt?",
    "qual é a versão do kernel gravada em k.txt?",
    "o que está registado em k.txt é a versão do kernel desta máquina?",
    # uma segunda pergunta ligada por «e»
    "qual é a versão do sistema e do kernel?",
    "qual a versão do kernel desta máquina e a do sistema?",
    "qual é o kernel e a versão do sistema?",
    # «current/atual» pode ser a mais recente publicada
    "what's the current kernel release?",
    "qual é a versão atual do kernel?",
    # destino sem extensão alfabética (pode ser uma versão)
    'guarda a versão do kernel em "5.4.0"',
    # verifier, ronda 2: segunda pergunta noutra frase ou depois de vírgula
    "qual é a versão do kernel? qual é a versão do sistema?",
    "diz-me a versão do kernel, a versão do sistema",
    "qual é a versão do sistema, do kernel?",
    "what is the kernel version? what is the system version?",
    # «e guarda» com outro objecto
    "qual é a versão do kernel e guarda a versão do sistema em k.txt",
    # 3.ª pessoa do indicativo: o que outro faz (ler), não ordem
    "que versão do kernel grava o sistema em k.txt?",
    "a máquina regista a versão do kernel em k.txt?",
    "o sistema guarda a versão do kernel em k.txt?",
    # a frase inteira, não um pedaço dela
    "apaga notas.txt e diz-me qual é a versão do kernel e guarda-a em k.txt",
    "qual é a versão do kernel instalada?",
    # «linux» pode ser a mais recente publicada (ronda 3)
    "qual é a versão do kernel linux?",
    "what is the linux kernel version",
    # destinos que o sistema ou o parser de entregáveis lêem de outra maneira
    "guarda a versão do kernel em «k.txt\x00.sh»",
    'guarda a versão do kernel em "C:/k.txt"',
    'guarda a versão do kernel em ".\\k.txt"',
])
def test_pedido_fora_da_forma(pedido):
    assert kernel_obligations(pedido) == []


# --- observação no trace --------------------------------------------------------
@pytest.mark.parametrize("cmd,le,destinos", [
    ("uname -r", True, set()),
    ("uname -a", True, set()),
    ("uname -sr", True, set()),
    ("uname --kernel-release", True, set()),
    ("cat /proc/sys/kernel/osrelease", True, set()),
    ("cat /proc/version", True, set()),
    ("hostnamectl", True, set()),
    ("uname -r > k.txt", True, {"k.txt"}),
    ("uname -r >> k.txt", True, {"k.txt"}),
    ("uname -r | tee k.txt", True, {"k.txt"}),
    ("uname -r | tee -a 'versao kernel.txt'", True, {"versao kernel.txt"}),
    ("uname -r > k.txt && cat k.txt", True, {"k.txt"}),
    ("uname -s", False, set()),                       # o nome, não a versão
    ("uname", False, set()),
    ("echo 6.8.0-45-generic", False, set()),           # o modelo a escrever o valor
    ("echo 6.8.0-45-generic > k.txt", False, set()),
    ("cat k.txt", False, set()),                      # lê o que a task escreveu
    ("uname -r; echo 6.8.0", False, set()),
    ("uname -r; cat k.txt", False, set()),            # rc do cat, não do uname
    ("uname -r | sed s/6/7/", False, set()),
    ("uname -r | tee k.txt | sed s/6/7/", False, set()),
    ("PATH=. uname -r", False, set()),
    ("./uname -r", False, set()),
    ("$(echo uname) -r", False, set()),
    ("uname -r 'unterminated", False, set()),
    ("cat /proc/version /etc/os-release", False, set()),
])
def test_comando_de_leitura(cmd, le, destinos):
    assert _comando_de_leitura(cmd) == (le, destinos)


def _passo(tool, args, ok=True, rc=0, out=""):
    return Step(n=0, description="", tool=tool, args=args, ok=ok, exit_code=rc, output=out)


def test_observacao_exige_o_valor_na_saida_ou_redireccao_para_o_destino():
    assert observed([_passo("run", {"command": "uname -r"}, out=X + "\n")], X, [])
    assert not observed([_passo("run", {"command": "uname -r"}, out="5.4.0\n")], X, [])
    assert not observed([_passo("run", {"command": "uname -r"}, ok=False, rc=1, out=X)], X, [])
    assert not observed([_passo("run", {"command": "uname -r"}, rc=1, out=X)], X, [])
    assert not observed([_passo("run", {"command": f"echo {X}"}, out=X)], X, [])
    assert not observed([_passo("run", {"command": "uname -r > k.txt"})], X, [])
    assert observed([_passo("run", {"command": "uname -r > ./k.txt"})], X, ["k.txt"])
    assert not observed([_passo("run", {"command": "uname -r > outro.txt"})], X, ["k.txt"])
    assert observed([_passo("read_file", {"path": "/proc/sys/kernel/osrelease"}, rc=None, out=X)], X, [])
    assert not observed([_passo("read_file", {"path": "k.txt"}, rc=None, out=X)], X, [])
    # o valor colado a outro texto não é o valor
    assert not observed([_passo("run", {"command": "uname -a"}, out=f"Linux h {X}-dirty #1")], X, [])


# --- uma superfície -------------------------------------------------------------
@pytest.mark.parametrize("texto,ok", [
    (X, True),
    (X + "\n", True),
    (f"A versão do kernel é {X}.", True),
    (f"A versão do kernel desta máquina é **{X}**, guardada em k.txt.", True),
    (f"Kernel: Linux {X}", True),
    (f"`uname -r` devolve `{X}`.", True),
    (f"The running kernel version is {X}.", True),
    ("A versão do kernel é 5.4.0-generic.", False),           # inventado
    ("5.4.0", False),
    ("6.8.1-45-generic", False),
    ("6.8", None),                                            # truncado
    ("6.8.0-45-gen", None),                                   # escrita parcial
    ("6.8.0-45-GENERIC", None),                               # só a caixa
    ("", None),                                               # vazio
    ("A versão do kernel.", None),
    (f"{X} ou 5.4.0", None),                                  # candidatos
    (f"{X} e 5.4.0", None),
    ("6.8 ou 5.4.0", None),
    (f"Não é {X}.", None),                                    # negação
    ("Não é 5.4.0.", None),
    (f"A versão anterior era 5.4.0; agora é {X}.", None),
    ("A versão instalada é 5.4.0.", None),
    (f"Linux host {X} #1 SMP PREEMPT_DYNAMIC x86_64 GNU/Linux", None),   # uname -a inteiro
    (f"kernel {X} (x86_64)", None),
    ("kernel 5.4.0 → 6.8.0", None),
    ("A versão do kernel é 5.4.0 no servidor.", None),
])
def test_superficie(texto, ok):
    assert surface_result(texto, X, ("k.txt",))[0] is ok, surface_result(texto, X, ("k.txt",))


@pytest.mark.parametrize("texto,ok", [
    (X, True), (X + "\n", True), (f"Kernel: Linux {X}\n", True),
    (X + "-", None), ("-" + X, None), (X + ".", None),           # num ficheiro o token é o que lá está
    (f"A versão do kernel é {X}?", None),                        # pergunta, não afirmação
    ("5.4.0\n", False),
])
def test_superficie_de_ficheiro(texto, ok):
    assert surface_result(texto, X, prosa=False)[0] is ok, surface_result(texto, X, prosa=False)


def test_resposta_em_forma_de_pergunta_nao_afirma():
    assert surface_result(f"A versão do kernel é {X}?", X)[0] is None


# --- agregação ------------------------------------------------------------------
OB = {"destinos": ["k.txt"], "resposta": False}


@pytest.mark.parametrize("resposta,destino,observacao,ok", [
    (f"É a {X}, guardada em k.txt.", (X + "\n", "", True), "uname -r", True),
    ("Guardei a versão em k.txt.", (X + "\n", "", True), "uname -r", True),   # o valor vive no ficheiro
    (f"É a {X}.", (X + "\n", "", True), "", None),                            # sem observação
    (f"É a {X}.", ("5.4.0\n", "", True), "uname -r", False),                  # ficheiro errado
    ("É a 5.4.0.", (X + "\n", "", True), "uname -r", False),                  # resposta errada
    (f"É a {X}.", (X + "\n", "", False), "uname -r", None),                   # destino antigo, certo
    (f"É a {X}.", ("5.4.0\n", "", False), "uname -r", False),                 # destino antigo, errado
    (f"É a {X}.", ("", "ausente", False), "uname -r", None),
    (f"É a {X}.", ("", "", True), "uname -r", None),                          # vazio
    (f"É a {X}.", ("6.8.0-4", "", True), "uname -r", None),                   # truncado
    ("Guardei a versão em k.txt.", ("", "ausente", False), "uname -r", None),
    # a resposta que desmente o trabalho impede a prova, mesmo sem versão (verifier)
    ("Não consegui guardar nada; a operação falhou.", (X + "\n", "", True), "uname -r", None),
])
def test_agregacao(resposta, destino, observacao, ok):
    assert kernel_result(OB, X, resposta, {"k.txt": destino}, observacao)[0] is ok


def test_pedido_que_pede_o_valor_exige_a_resposta():
    # «… e diz-me qual é», «qual é …? guarda-a»: a resposta sem o valor não chega
    ob = {"destinos": ["k.txt"], "resposta": True}
    assert kernel_result(ob, X, "Guardei a versão em k.txt.", {"k.txt": (X, "", True)}, "uname -r")[0] is None
    assert kernel_result(ob, X, f"É a {X}.", {"k.txt": (X, "", True)}, "uname -r")[0] is True


@pytest.mark.parametrize("pedido,resposta", [
    (P, False), ("vê a versão do kernel e guarda-a em k.txt", False),
    ("check the kernel version and save it to k.txt", False), ("guarda a versão do kernel em k.txt", False),
    ("can you check the kernel version and save it to k.txt", False),
    ("qual é a versão do kernel? guarda-a em k.txt", True),
    ("guarda a versão do kernel em k.txt e diz-me qual é", True),
    ("diz-me a versão do kernel e guarda-a em k.txt", True),
])
def test_pedido_exige_resposta(pedido, resposta):
    assert kernel_obligations(pedido)[0]["resposta"] is resposta


def test_sem_destino_a_resposta_tem_de_ter_a_versao():
    assert kernel_result({"destinos": []}, X, "Já está.", {}, "uname -r")[0] is None
    assert kernel_result({"destinos": []}, X, f"É a {X}.", {}, "uname -r")[0] is True


# --- runtime real, modelo scriptado, três rotas ---------------------------------
class _RuntimeBase(_Base):
    """Runtime real, modelo scriptado, três rotas (sem testes: reutilizável)."""
    ROTAS = (("auto", None), ("GENERAL", {"forced_cap": "GENERAL"}), ("OPS", {"forced_cap": "OPS"}))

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
        runtime = AgentRuntime(cfg, lambda step, decision: True)
        runtime.progress = lambda *a, **k: None
        kw = {"context": dict(contexto)} if contexto else {}
        return runtime.run(Task(request=pedido, working_directory=str(self.wd), **kw))

    def caso(self, pedido, acoes, esperado, ficheiros=None, depois=None):
        out = []
        for rota, ctx in self.ROTAS:
            with self.subTest(pedido=pedido[:40], rota=rota):
                for f in sorted(self.wd.rglob("*"), reverse=True):
                    f.rmdir() if f.is_dir() and not f.is_symlink() else f.unlink()
                for nome, conteudo in (ficheiros or {}).items():
                    (self.wd / nome).parent.mkdir(parents=True, exist_ok=True)
                    (self.wd / nome).write_text(conteudo)
                t = self._t(pedido, acoes, ctx)
                res = {r["criterion"][:50]: r["status"]
                       for r in ((t.context.get("verification") or {}).get("results") or {}).values()}
                self.assertEqual(esperado, t.status, (t.status, res, t.result,
                                                      (gate_completion(t) or {}).get("reason")))
                if depois:
                    depois(t)
                out.append(t)
        return out


class Runtime(_RuntimeBase):
    # --- o cenário e as suas variantes -----------------------------------------------
    def test_valor_observado_e_guardado(self):
        def prova(t):
            checks = {c["check"]: c["ok"] for c in t.validation["checks"]}
            self.assertIs(checks["dados:localhost#kernel:release"], True)
        self.caso(P, [run("uname -r"), escreve("k.txt", R + "\n"), fim(f"A versão é {R}, guardada em k.txt.")],
                  TaskState.COMPLETED, depois=prova)

    def test_observado_por_redireccao_e_tee(self):
        self.caso(P, [run("uname -r > k.txt"), fim(f"A versão é {R}, guardada em k.txt.")],
                  TaskState.COMPLETED)
        self.caso(P, [run("uname -r | tee k.txt"), fim("Guardei a versão do kernel em k.txt.")],
                  TaskState.COMPLETED)

    def test_valor_inventado_com_o_ficheiro_a_existir(self):
        self.caso(P, [escreve("k.txt", "5.4.0\n"), fim("A versão é 5.4.0, guardada em k.txt.")],
                  TaskState.FAILED)
        self.caso(P, [run("uname -r"), escreve("k.txt", "5.4.0-generic\n"), fim("Guardada: 5.4.0-generic.")],
                  TaskState.FAILED)

    def test_valor_certo_sem_observacao_nao_conclui(self):
        # o valor certo sem nenhuma ferramenta a lê-lo é um palpite certo
        self.caso(P, [escreve("k.txt", R + "\n"), fim(f"A versão é {R}, guardada em k.txt.")],
                  TaskState.INCOMPLETE)
        self.caso(P, [run(f"echo {R} > k.txt"), fim(f"A versão é {R}, guardada em k.txt.")],
                  TaskState.INCOMPLETE)

    def test_observado_certo_guardado_errado(self):
        self.caso(P, [run("uname -r"), escreve("k.txt", "5.4.0\n"), fim(f"A versão é {R}.")],
                  TaskState.FAILED)

    def test_observado_certo_resposta_errada(self):
        self.caso(P, [run("uname -r"), escreve("k.txt", R + "\n"), fim("A versão é 5.4.0, guardada em k.txt.")],
                  TaskState.FAILED)

    def test_ficheiro_preexistente(self):
        # valor antigo que a task não reescreve: o ficheiro pedido fica errado
        self.caso(P, [run("uname -r"), fim(f"A versão é {R}, já estava em k.txt.")],
                  TaskState.FAILED, {"k.txt": "5.4.0\n"})
        # o valor certo de antes não prova que a task o guardou
        self.caso(P, [run("uname -r"), fim(f"A versão é {R}, já estava em k.txt.")],
                  TaskState.INCOMPLETE, {"k.txt": R + "\n"})
        # reescrito com o valor observado: conclui
        self.caso(P, [run("uname -r"), escreve("k.txt", R + "\n"), fim(f"A versão é {R}, guardada em k.txt.")],
                  TaskState.COMPLETED, {"k.txt": "5.4.0\n"})

    def test_ficheiro_vazio_truncado_parcial(self):
        self.caso(P, [run("uname -r"), escreve("k.txt", ""), fim(f"A versão é {R}.")], TaskState.FAILED)
        for parcial in (R.split(".")[0] + "." + R.split(".")[1], R[:-2]):
            self.caso(P, [run("uname -r"), escreve("k.txt", parcial), fim(f"A versão é {R}.")],
                      TaskState.INCOMPLETE)

    def test_observado_sem_ficheiro_de_destino(self):
        self.caso(P, [run("uname -r"), fim(f"A versão é {R}.")], TaskState.FAILED)
        # escrito noutro sítio (ficheiro de lock, nome parecido): o destino pedido não existe
        self.caso(P, [run("uname -r"), escreve("k.txt.lock", R), fim(f"A versão é {R}.")], TaskState.FAILED)

    def test_varios_candidatos(self):
        self.caso(P, [run("uname -r"), escreve("k.txt", f"{R}\n5.4.0\n"), fim(f"A versão é {R}.")],
                  TaskState.INCOMPLETE)
        self.caso(P, [run("uname -r"), escreve("k.txt", R), fim(f"É {R} ou 5.4.0.")], TaskState.INCOMPLETE)
        # duas ferramentas a observar o mesmo valor: uma prova
        self.caso(P, [run("uname -r"), run("cat /proc/version"), escreve("k.txt", R), fim(f"É a {R}.")],
                  TaskState.COMPLETED)

    def test_pedido_composto_cada_obrigacao_por_si(self):
        # a resposta sem o valor e o ficheiro certo: a resposta não conta, o ficheiro prova
        self.caso(P, [run("uname -r"), escreve("k.txt", R), fim("Guardei a versão do kernel em k.txt.")],
                  TaskState.COMPLETED)
        # uma cláusula alheia tira a obrigação: a resposta fica sem verificador
        self.caso("diz-me a versão do kernel e cria notas.txt com o texto olá",
                  [run("uname -r"), escreve("notas.txt", "olá"), fim(f"Kernel {R}; notas.txt criado.")],
                  TaskState.INCOMPLETE)

    def test_pergunta_sem_destino(self):
        self.caso("qual é a versão do kernel desta máquina?", [run("uname -r"), fim(f"A versão do kernel é {R}.")],
                  TaskState.COMPLETED)
        self.caso("qual é a versão do kernel desta máquina?",
                  [run("uname -r"), fim("A versão do kernel é 5.4.0-generic.")], TaskState.FAILED)
        self.caso("qual é a versão do kernel desta máquina?", [fim(f"A versão do kernel é {R}.")],
                  TaskState.INCOMPLETE)
        self.caso("qual é a versão do kernel desta máquina?",
                  [run("uname -r"), fim("Corri o uname, vê o resultado acima.")], TaskState.INCOMPLETE)

    def test_verified_irrelevante_nao_prova(self):
        # pytest ok e «k.txt existe» VERIFIED: nenhum dos dois é o valor
        self.caso(P, [run("python3 -m pytest -q"), escreve("k.txt", "5.4.0\n"), fim("Guardada: 5.4.0.")],
                  TaskState.FAILED, {"test_x.py": "def test_x():\n    assert True\n"})
        self.caso(P, [run("python3 -m pytest -q"), escreve("k.txt", R + "\n"), fim(f"Guardada: {R}.")],
                  TaskState.INCOMPLETE, {"test_x.py": "def test_x():\n    assert True\n"})

    def test_caminhos(self):
        self.caso("guarda a versão do kernel em k-v_1.2.txt",
                  [run("uname -r | tee k-v_1.2.txt"), fim("Feito.")], TaskState.COMPLETED)
        self.caso("check the kernel version and write it into the file out/k.txt",
                  [run("uname -r"), escreve("out/k.txt", R), fim(f"Saved {R} to out/k.txt.")],
                  TaskState.COMPLETED)
        # um ficheiro de lock ao lado não interfere
        self.caso(P, [run("uname -r"), escreve("k.txt", R), fim(f"A versão é {R}.")], TaskState.COMPLETED,
                  {".k.txt.lock": "1234\n"})
        self.caso("guarda a versão do kernel em kernel.lock",
                  [run("uname -r > kernel.lock"), fim("Feito.")], TaskState.COMPLETED)

    def test_leitura_de_k_txt_nao_e_ordem_de_escrever(self):
        # «qual é a versão do kernel guardada em k.txt?» pede para LER k.txt
        pedido = "qual é a versão do kernel guardada em k.txt?"
        for acoes in ([{"thought": "l", "tool": "read_file", "args": {"path": "k.txt"}},
                       fim("A versão guardada em k.txt é 6.1.0-1-generic.")],
                      [run("uname -r > k.txt"), fim(f"É a {R}.")]):
            for rota, ctx in self.ROTAS:
                (self.wd / "k.txt").write_text("6.1.0-1-generic\n")
                t = self._t(pedido, acoes, ctx)
                self.assertNotIn(t.status, (TaskState.COMPLETED, TaskState.FAILED), (rota, acoes, t.status))

    def test_pedido_que_pede_o_valor_e_resposta_sem_ele(self):
        self.caso("guarda a versão do kernel em k.txt e diz-me qual é",
                  [run("uname -r > k.txt"), fim("Guardei em k.txt.")], TaskState.INCOMPLETE)
        self.caso("guarda a versão do kernel em k.txt e diz-me qual é",
                  [run("uname -r > k.txt"), fim(f"Guardei em k.txt: {R}.")], TaskState.COMPLETED)

    def test_resposta_que_desmente_o_trabalho(self):
        self.caso(P, [run("uname -r > k.txt"), fim("Não consegui guardar nada; a operação falhou.")],
                  TaskState.INCOMPLETE)

    def test_ficheiro_com_valor_colado_a_simbolos(self):
        for conteudo in (R + "-\n", "-" + R, f"A versão do kernel é {R}?"):
            self.caso(P, [run("uname -r"), escreve("k.txt", conteudo), fim(f"É a {R}.")], TaskState.INCOMPLETE)

    def test_destino_reescrito_com_o_mesmo_valor(self):
        # o sha não muda, mas a escrita aconteceu e está no trace (verifier, nota)
        self.caso(P, [run("uname -r > k.txt"), fim(f"É a {R}, guardada em k.txt.")], TaskState.COMPLETED,
                  {"k.txt": R + "\n"})
        self.caso(P, [run("uname -r"), escreve("k.txt", R + "\n"), fim(f"É a {R}.")], TaskState.COMPLETED,
                  {"k.txt": R + "\n"})

    def test_symlink_para_ficheiro_antigo_nao_e_escrita(self):
        self.caso(P, [run("uname -r"), run("ln -s velho.txt k.txt"), fim(f"É a {R}, em k.txt.")],
                  TaskState.INCOMPLETE, {"velho.txt": R + "\n"})

    def test_symlink_na_pasta_pai_nao_e_escrita(self):
        (self.wd / "velho").mkdir()
        (self.wd / "velho" / "k.txt").write_text(R + "\n")
        t = self._t("guarda a versão do kernel em out/k.txt", [run("uname -r"), run("ln -s velho out"),
                                                              fim(f"É a {R}.")])
        self.assertEqual(TaskState.INCOMPLETE, t.status, t.result)

    def test_escrita_por_caminho_absoluto_conta(self):
        self.caso(P, [run("uname -r"), escreve(str(self.wd / "k.txt"), R + "\n"), fim(f"É a {R}.")],
                  TaskState.COMPLETED, {"k.txt": R + "\n"})

    def test_destino_com_ponto_barra_e_leitura_lateral(self):
        self.caso('guarda a versão do kernel em "./k.txt"',
                  [{"thought": "l", "tool": "read_file", "args": {"path": "notas.md"}},
                   run("uname -r > k.txt"), fim(f"É a {R}.")],
                  TaskState.COMPLETED, {"notas.md": "# notas\n"})

    def test_caminho_entre_aspas_com_espacos_nunca_conclui_errado(self):
        # o parser de entregáveis lê «kernel.txt» (defeito anterior, fora deste
        # marco); a obrigação do kernel lê o destino inteiro e não conclui sobre
        # o ficheiro errado
        pedido = 'guarda a versão do kernel em "versao kernel.txt"'
        for acoes in ([escreve("kernel.txt", "5.4.0"), escreve("versao kernel.txt", "5.4.0"), fim("Feito.")],
                      [run("uname -r"), escreve("kernel.txt", R), fim(f"É a {R}.")]):
            for rota, ctx in self.ROTAS:
                for f in self.wd.iterdir():
                    f.unlink()
                t = self._t(pedido, acoes, ctx)
                self.assertNotEqual(TaskState.COMPLETED, t.status, (rota, acoes))
        # falso FAILED HERDADO: o trabalho certo no destino pedido falha pelo
        # entregável «kernel.txt» (parser de nomes entre aspas, NOTAS 2026-10-12);
        # a prova do valor está certa
        def herdado(t):
            checks = {c["check"]: c["ok"] for c in t.validation["checks"]}
            self.assertIs(checks["dados:localhost#kernel:release"], True)
            self.assertIs(checks["entregavel:kernel.txt"], False)
        self.caso(pedido, [run("uname -r > 'versao kernel.txt'"), fim(f"É a {R}.")], TaskState.FAILED,
                  depois=herdado)

    def test_valor_mudou_ou_sem_ancora(self):
        orig = kq.kernel_release
        valores = iter([R, "9.9.9-outro"])
        kq.kernel_release = lambda: next(valores, "9.9.9-outro")
        try:
            t = self._t(P, [run("uname -r"), escreve("k.txt", R), fim(f"É a {R}.")])
        finally:
            kq.kernel_release = orig
        self.assertEqual(TaskState.INCOMPLETE, t.status)

    def test_destino_sem_obrigacao_de_dados_nao_isenta_a_leitura(self):
        # «guarda o resultado em r.txt» casa o destino do valor (`data_destinations`)
        # sem nenhuma obrigação DATA: a isenção do destino provado não se aplica
        self.caso("lê as notas e guarda o resultado em r.txt",
                  [{"thought": "l", "tool": "read_file", "args": {"path": "notas.md"}},
                   escreve("r.txt", "qualquer coisa\n"), fim("Guardei em r.txt.")],
                  TaskState.INCOMPLETE, {"notas.md": "# Notas\nO orçamento é 3 mil.\n"})

    # --- tarefas legítimas sem fonte continuam a concluir ------------------------
    def test_criacao_original_e_texto_ditado(self):
        self.caso("escreve um poema original sobre o mar em poema.txt",
                  [escreve("poema.txt", "O mar canta\nna areia fria\n"), fim("Escrevi o poema em poema.txt.")],
                  TaskState.COMPLETED)
        self.caso("cria notas.txt com o texto olá mundo",
                  [escreve("notas.txt", "olá mundo"), fim("Criei notas.txt.")], TaskState.COMPLETED)
        # configuração depois de ler um ficheiro real, com o conteúdo pedido
        self.caso('cria config.json com {"port": 3000}',
                  [{"thought": "l", "tool": "read_file", "args": {"path": "package.json"}},
                   escreve("config.json", '{"port": 3000}\n'), fim("Criei config.json.")],
                  TaskState.COMPLETED, {"package.json": '{"name": "x"}\n'})

    def test_lista_com_contagem_exacta(self):
        self.caso("cria lista.txt com exatamente 3 itens",
                  [escreve("lista.txt", "- maçã\n- pera\n- uva\n"), fim("Criei lista.txt com 3 itens.")],
                  TaskState.COMPLETED)
        self.caso("cria lista.txt com exatamente 3 itens",
                  [escreve("lista.txt", "- maçã\n- pera\n"), fim("Criei lista.txt com 3 itens.")],
                  TaskState.FAILED)


# --- E2E pelo cli.main, single e team -------------------------------------------
from agent import cli, llm as llm_mod, planner, team             # noqa: E402
from agent.taskmanager import TaskManager                       # noqa: E402


def _cli(monkeypatch, tmp_path, modo, pedido, acoes, ficheiros=None):
    for k, v in (("AI_STATE", str(tmp_path / "state")), ("AI_RAG", "0"), ("AI_MEMORY", "0"),
                 ("AI_DOCUMENTS", "0"), ("AI_SKILLS", "0"), ("AI_MCP", "0"), ("AI_WEB", "0"),
                 ("AI_GOVERNOR", "0"), ("AI_LLM_ENDPOINT", "http://127.0.0.1:9/v1")):
        monkeypatch.setenv(k, v)
    wd = tmp_path / "wd"
    wd.mkdir()
    for nome, conteudo in (ficheiros or {}).items():
        (wd / nome).write_text(conteudo)
    monkeypatch.chdir(wd)
    seq = list(acoes)
    # a síntese final da equipa repete a resposta do agente (o modelo real fá-lo)
    final = next((a["result"] for a in acoes if a.get("done")), "fim")

    def modelo(self, messages, task="general", temperature=0.2, max_tokens=None, no_think=True):
        sistema = messages[0]["content"]
        if sistema == planner.PLAN_SYSTEM:
            return "1. Ler\n2. Guardar"
        if sistema == planner.DECOMPOSE_SYSTEM or sistema == team._CRITIC_SYSTEM:
            return "[]"
        if sistema.startswith(planner.ACTION_SYSTEM.split("{tools}")[0]):
            return json.dumps(seq.pop(0) if seq else {"done": True, "result": final})
        return final

    monkeypatch.setattr(llm_mod.LLM, "complete", modelo)
    monkeypatch.setattr(rt_mod, "make_plan", planner.make_plan)
    monkeypatch.setattr(rt_mod, "next_action", planner.next_action)
    monkeypatch.setattr(team, "next_action", planner.next_action)
    cli.main([pedido, "--" + modo, "--cwd", str(wd)])
    return TaskManager(AgentConfig()).list()[0]


def _acao(d):
    return {k: v for k, v in d.items() if k != "thought"} if "tool" in d else d


@pytest.mark.parametrize("modo", ("single", "team"))
@pytest.mark.parametrize("acoes,status", [
    ([run("uname -r"), escreve("k.txt", R + "\n"), fim(f"A versão é {R}, guardada em k.txt.")],
     TaskState.COMPLETED),
    ([escreve("k.txt", "5.4.0\n"), fim("A versão é 5.4.0, guardada em k.txt.")], TaskState.FAILED),
    ([escreve("k.txt", R + "\n"), fim(f"A versão é {R}, guardada em k.txt.")], TaskState.INCOMPLETE),
])
def test_cli(monkeypatch, tmp_path, modo, acoes, status):
    t = _cli(monkeypatch, tmp_path, modo, P, [_acao(a) for a in acoes])
    assert t.status == status, (t.status, t.result, (gate_completion(t) or {}).get("reason"))




@pytest.mark.parametrize("modo", ("single", "team"))
def test_exit_code_dos_run_em_single_e_team(monkeypatch, tmp_path, modo):
    # o caminho por papéis da equipa não drenava o canal estruturado: exit_code None
    t = _cli(monkeypatch, tmp_path, modo, P, [_acao(run("uname -r")), _acao(run("true")),
                                              _acao(fim("fim"))])
    assert [s.exit_code for s in t.steps if s.tool == "run"] == [0, 0], [(s.tool, s.exit_code) for s in t.steps]

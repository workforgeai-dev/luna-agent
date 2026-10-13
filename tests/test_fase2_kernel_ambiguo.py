"""Fase 2F (2026-10-13): «qual é a versão do kernel linux?».

Sem «desta máquina/em uso/a correr» a frase pode ser a versão publicada mais
recente: `kernel_qa` não a lê, e sem passos (conversa) um valor de memória
fechava COMPLETED. Com um sinal de máquina inequívoco é a obrigação de sempre
(o validador lê `os.uname`); sem ele, o gate fica UNCERTAIN (INCOMPLETE)."""
import os
import unicodedata

import pytest

os.environ.setdefault("AI_MEMORY", "0")
os.environ.setdefault("AI_DOCUMENTS", "0")
os.environ.setdefault("AI_RAG", "0")

import agent.runtime as rt_mod                                    # noqa: E402
from agent.contracts import TaskState                             # noqa: E402
from agent.kernel_qa import kernel_obligations, kernel_release, kernel_version_question  # noqa: E402
from test_kernel_qa import _RuntimeBase, fim, run                 # noqa: E402

_ORIG = (rt_mod.make_plan, rt_mod.next_action)
R = kernel_release()


def tearDownModule():
    rt_mod.make_plan, rt_mod.next_action = _ORIG


@pytest.mark.parametrize("pedido", [
    "qual é a versão do kernel linux desta máquina?", "qual é a versão do kernel do linux em uso?",
    "que versão do kernel linux está a correr?", "qual é a versão do kernel linux a correr aqui?",
    "what is the linux kernel version on this machine?", "check the linux kernel version on this host",
    "guarda a versão do kernel linux em uso em k.txt",
])
def test_linux_com_sinal_de_maquina_e_obrigacao(pedido):
    assert kernel_obligations(pedido)


@pytest.mark.parametrize("pedido", [
    "qual é a versão do kernel linux?", "qual é a versão mais recente do kernel linux?",
    "what is the linux kernel version?", "the linux kernel version on this machine",
])
def test_linux_sem_sinal_nao_e_obrigacao(pedido):
    assert not kernel_obligations(pedido)


@pytest.mark.parametrize("pedido", [
    "qual é a versão do kernel instalado?", "o kernel está atualizado? qual a versão do kernel?",
    "qual é a versão do kernel? Diz como a descobriste", "qual é a versão do kernel? quero saber se tem suporte",
    "what is a kernel and which kernel am I running?", "o que é o uname e qual é a versão do kernel?",
    "qual a versão do kernel e a diferença para a 6.6?", "which kernel am I running?", "que kernel estou a usar?",
    "qual é a release do kernel?", "qual é a versão do núcleo linux?", "versão do kernel linux",
    "Preciso de saber a versão do kernel linux", "qual é a versão mais recente do kernel linux?",
    # verifier r3: a gramática fechada (r2) deixava escapar estas
    "Olá, qual é a versão do kernel?", "e qual é a versão do kernel?",
    "Responde só com o número: qual é a versão do kernel?", "qual é a versão do kernel do sistema?",
    "qual é a versão do kernel deste servidor?", "qual é a versão do kernel em execução?",
    "quero a versão do kernel", "Diz-me só a versão do kernel.", "kernel version?", "What's my kernel version?",
    "What version of the kernel am I running?", "dá-me a versão do kernel", "what is the latest kernel version?",
    "como estás? e já agora, qual é a versão do kernel?", "como estás, qual é a versão do kernel?",
    # verifier r4: ordem livre, «:», «'s», «6.6», e sinal desta máquina vence a exclusão
    "O kernel está em que versão?", "Kernel: que versão?", "what's the kernel's version?",
    "A versão 6.6 do kernel é a que estou a usar?", "qual é a versão do kernel depois do update?",
    "qual é a versão do kernel? que devo ver no uname?", "qual é a versão do kernel no meu dual-boot com Windows?",
    "Como se chama a versão do kernel que corre aqui?",
    # verifier r5: «qual kernel» com uso/máquina, sem a palavra versão
    "Qual o kernel desta máquina?", "Que kernel corre neste servidor?", "which kernel is running?",
    "Qual é o kernel atual?", "Em que kernel estou?", "What's the running kernel?",
    # verifier r6: um sinal desta máquina, mesmo fraco, vence o conhecimento; como-fazer
    # DEPOIS do que se pergunta é o propósito. Recomendação sobre a máquina do
    # utilizador fica UNCERTAIN (conservador, aceite)
    "Is my kernel version affected by CVE-2024-1086?", "Tenho a versão mínima do kernel para o podman rootless?",
    "A versão do kernel que tenho instalada já tem o fix do CVE-2024-1086?",
    "Diz-me a versão do meu kernel para saber como instalar os headers",
    "Qual a versão do kernel aqui para saber como compilar o módulo?",
    "Tell me my kernel version so I know how to install the headers",
    "Diz-me o kernel deste servidor.", "Que kernel tem este portátil?", "Mostra o kernel em uso",
    "Qual o kernel do host?", "Should I upgrade my kernel version?",
    "Qual a melhor versão do kernel para o meu portátil?",
    # gate final: a vírgula separa o como-fazer da pergunta
    "como vejo isso, qual é a versão do kernel que estou a usar?",
])
def test_pergunta_pelo_valor(pedido):
    assert kernel_version_question(pedido)
    assert kernel_version_question(unicodedata.normalize("NFD", pedido))


@pytest.mark.parametrize("pedido", [
    # verifier r2: perguntas de conhecimento que a 1.ª versão do gate apanhava
    "qual kernel recomendas para gaming?", "which kernel is better for servers, lts or mainline?",
    "que kernel usa o Android?", "what kernel does macOS use?", "qual o núcleo do Windows?",
    "que kernel devo escolher para um portátil?", "resume as release notes do kernel 6.8",
    "explain kernel version numbering", "o que significa cada número na versão do kernel?", "o que é o kernel?",
    # verifier r4: «kernel/núcleo» fora do SO, ou de outro sistema
    "Qual é o núcleo da matriz A?", "What is the kernel of this linear map?", "Qual é o kernel gaussiano 3x3?",
    "Que kernel usa o Ubuntu 24.04?", "Which kernel version fixed CVE-2024-1086?", "qual o kernel de uma convolução?",
    "what kernel should I use for SVM?", "que núcleo tem o átomo de hélio?",
    # verifier r5: como-fazer e recomendação com «my/meu» (sinal fraco)
    "How do I check my kernel version?", "como vejo a versão do meu kernel?",
    "how can I find out which kernel I'm running?",
    "Como vejo a versão do kernel?", "how do I check the kernel version?",
    "Em que versão do kernel foi introduzido o io_uring?", "qual a versão mínima do kernel para o podman rootless?",
    "mostra-me como atualizar a versão do kernel no Arch", "o que é um kernel?",
    # gate final: «fixed/fix» e «o que é/what is a» excluem sem outro sinal de conhecimento
    "Which kernel version fixed the ext4 corruption bug?", "Que versão do kernel tem o fix do bug do ext4?",
    "What is a kernel version?", "O que é a versão do kernel?",
])
def test_conhecimento_nao_e_pergunta_pelo_valor(pedido):
    assert not kernel_version_question(pedido)


class Runtime(_RuntimeBase):
    def test_ambigua_sem_passos_nao_conclui(self):
        for pedido in ("qual é a versão do kernel linux?", "qual é a versão mais recente do kernel linux?",
                       "what is the linux kernel version?", "diz-me a versão do kernel linux"):
            self.caso(pedido, [fim("6.8.0")], TaskState.INCOMPLETE)
            self.caso(pedido, [fim(R)], TaskState.INCOMPLETE)     # nem o valor certo, sem observação

    def test_variantes_sem_passos_nao_concluem(self):
        # verifier 2026-10-13: sem «versão», sem «?», NFD
        for pedido in ("which kernel am I running?", "que kernel estou a usar?", "qual é a release do kernel?",
                       "qual é a versão do núcleo linux?", "podes dizer-me a versão do kernel linux",
                       "Preciso de saber a versão do kernel linux", "versão do kernel linux",
                       "qual é a versão do kernel instalado?", "o que é o uname e qual é a versão do kernel?",
                       "Olá, qual é a versão do kernel?", "What's my kernel version?", "kernel version?",
                       unicodedata.normalize("NFD", "qual é a versão do kernel linux?")):
            self.caso(pedido, [fim("6.8.0")], TaskState.INCOMPLETE)
        self.caso(unicodedata.normalize("NFD", "Qual a versão do kernel?"), [fim("5.4.0")], TaskState.FAILED)

    def test_conhecimento_sobre_o_kernel_conclui_como_antes(self):
        for pedido in ("Como vejo a versão do kernel?", "how do I check the kernel version?",
                       "qual kernel recomendas para gaming?", "explain kernel version numbering",
                       "Em que versão do kernel foi introduzido o io_uring?",
                       "qual a versão mínima do kernel para o podman rootless?",
                       "mostra-me como atualizar a versão do kernel no Arch"):
            self.caso(pedido, [fim("Resposta de conhecimento.")], TaskState.COMPLETED)

    def test_ambigua_com_passos_nao_conclui(self):
        self.caso("qual é a versão do kernel linux?", [run("uname -r"), fim(R)], TaskState.INCOMPLETE)

    @pytest.mark.skipif(not R, reason="kernel sem versão comparável")
    def test_com_sinal_de_maquina_prova_e_refuta(self):
        p = "qual é a versão do kernel linux desta máquina?"
        self.caso(p, [run("uname -r"), fim(f"A versão é {R}.")], TaskState.COMPLETED)
        self.caso(p, [run("uname -r"), fim("A versão é 5.4.0.")], TaskState.FAILED)

    def test_outras_perguntas_sem_passos_como_antes(self):
        self.caso("qual é a capital de França?", [fim("Paris.")], TaskState.COMPLETED)
        self.caso("o que é um kernel?", [fim("O núcleo do sistema operativo.")], TaskState.COMPLETED)

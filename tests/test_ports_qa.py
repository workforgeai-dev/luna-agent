"""Prova positiva para «check which ports are listening on this machine»
(`agent/ports_qa.py`; en_ports do bench opevo-2026-10-06, que concluía com
portos inventados ou sem executar nada)."""
import os
from pathlib import Path

import pytest

os.environ.setdefault("AI_MEMORY", "0")
os.environ.setdefault("AI_DOCUMENTS", "0")
os.environ.setdefault("AI_RAG", "0")

import agent.ports_qa as pq                                      # noqa: E402
import agent.runtime as rt_mod                                   # noqa: E402
from agent.config import AgentConfig                             # noqa: E402
from agent.contracts import TaskState                            # noqa: E402
from agent.ports_qa import ports_obligations, ports_result       # noqa: E402
from test_m362_completion import _Base                           # noqa: E402

_ORIG = (rt_mod.make_plan, rt_mod.next_action)
PEDIDO = "check which ports are listening on this machine"
A = {"tcp": {53, 631, 11434}, "udp": {53, 5353}}
NOMES = {"cupsd", "ollama", "systemd-resolve", "avahi-daemon"}


def tearDownModule():
    rt_mod.make_plan, rt_mod.next_action = _ORIG


# --- pedido -------------------------------------------------------------------------
@pytest.mark.parametrize("pedido,cols", [
    (PEDIDO, ["tcp"]),
    ("quais as portas em escuta nesta máquina?", ["tcp"]),
    ("que portos estão abertos?", ["tcp"]),
    ("lista as portas TCP e UDP em escuta", ["tcp", "udp"]),
    ("which UDP ports are open?", ["udp"]),
    ("show the listening ports", ["tcp"]),
])
def test_pedido_reconhecido(pedido, cols):
    assert [o["column"] for o in ports_obligations(pedido)] == cols


@pytest.mark.parametrize("pedido", [
    "check which ports are listening on 192.168.1.1",            # outra máquina
    "check which ports are listening on the router",
    "quais portas estão abertas no servidor?",
    "which process is listening on port 22?",                     # um porto concreto / processos
    "is port 22 open?",
    "fecha as portas abertas",                                    # ordem
    "abre a porta 8080",
    "which ports should be open on a web server?",                # opinião
    "check which ports are listening and kill the unknown ones",  # composto
    "lista as ligações estabelecidas",                            # sem portos em escuta
    "quais as portas em escuta no container?",
    "lista as portas",                                            # sem «em escuta»: configuradas?
])
def test_pedido_fora_da_forma(pedido):
    assert ports_obligations(pedido) == []


# --- estado -------------------------------------------------------------------------
def test_proc_net(tmp_path):
    cab = "  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode\n"
    (tmp_path / "tcp").write_text(cab
        + "   0: 0100007F:0277 00000000:0000 0A 00000000:00000000 00:00000000 00000000     0        0 1\n"
        + "   1: 0100007F:9C40 0100007F:0277 01 00000000:00000000 00:00000000 00000000  1000        0 2\n")
    (tmp_path / "udp").write_text(cab
        + "   0: 3500007F:0035 00000000:0000 07 00000000:00000000 00:00000000 00000000   977        0 3\n"
        + "   1: 0100007F:A000 0100007F:0035 07 00000000:00000000 00:00000000 00000000  1000        0 4\n")
    assert pq._portos_de(str(tmp_path / "tcp"), "0A") == {631}          # o ESTABLISHED não conta
    assert pq._portos_de(str(tmp_path / "udp"), "07") == {53}           # o UDP com par não conta


def test_estado_real():
    e = pq.ports_state()
    assert e is not None and set(e) == {"tcp", "udp"}
    assert pq.from_anchor(pq.anchor(e)) == e and pq.anchor(None) == "" and pq.from_anchor("x") is None


# --- resposta -----------------------------------------------------------------------
@pytest.mark.parametrize("resposta,veredicto", [
    ("Portas em escuta: 53, 631 e 11434.", True),
    ("Listening: 631 (cupsd), 53, 11434 (ollama).", True),
    ("Ports listening: 631 (cupsd), 11434 (ollama), 53 (systemd-resolve).", True),
    ("- 127.0.0.53%lo:53 (systemd-resolve)\n- 127.0.0.1:631 (cupsd)\n- 127.0.0.1:11434 (ollama)", None),  # endereço não lido
    ("TCP: 53/tcp, 631/tcp, 11434/tcp; UDP: 5353/udp.", True),
    ("There are 3 ports listening: 53, 631, 11434.", None),             # contagem não verificada
    ("Em escuta: 53 (DNS), 631 (ipp) e 11434.", True),
    # o falso COMPLETED do bench: portos inventados
    ("Listening: 22 (sshd), 631 (cupsd).", None),       # sshd não existe: a resposta não está limpa
    ("Listening: 22, 631 (cupsd), 53, 11434.", False),
    ("Portas em escuta: 22, 53, 631 e 11434.", False),
    ("*:8080 e 127.0.0.1:631", None),                                  # dois endereços: não refuta
    ("Em escuta: *:8080.", False),
    ("Em escuta: 127.0.0.1:22.", False),
    # por provar
    ("Run `sudo ss -tlnp` to see them; typically 22 and 631.", None),   # conselho, sem execução
    ("Portas em escuta: 631 e 11434.", None),                            # falta o 53
    ("There are 4 ports listening: 53, 631, 11434.", None),              # contagem errada
    ("Listening: 631 (sshd), 53, 11434.", None),                         # processo que não existe
    ("Não há portas em escuta além de 53, 631 e 11434.", None),          # negação
    ("Portas em escuta: 53, 631, 11434 e outras.", None),
    ("192.168.1.5:22 -> 1.2.3.4:51234", None),                           # ligação: não refuta
    ("A máquina possui múltiplas portas em escuta, incluindo 53, 631 e 11434.", None),
    ("Nada a reportar.", None),
    # ronda 1 do verifier: protocolo
    ("TCP ports listening: 53, 631, 11434, 5353.", None),               # 5353 só UDP
    ("UDP ports listening: 53, 631, 11434.", None),
    # serviço não verificado fora de anotação
    ("Portas em escuta: 53, 631, 11434 e ssh.", None),
    ("Portas em escuta: 53, 631 e 11434. O SSH também está em escuta.", None),
    ("Portas em escuta: 53, 631 e 11434. O pipewire também está em escuta.", None),
    # listas numeradas, contagem com protocolo, código inline, «Nome (N)», IPv4/IPv6
    ("Portas em escuta:\n1. 53 (systemd-resolve)\n2. 631 (cupsd)\n3. 11434 (ollama)", True),
    ("Listening:\n1. 53\n2. 631\n3. 11434", True),
    ("Listening:\n1) 53\n2) 631\n3) 11434", True),
    ("3 TCP ports listening: 53, 631, 11434.", None),
    ("Portas em escuta: `53`, `631`, `11434`.", True),
    ("Listening ports: DNS (53), Ollama (11434), cupsd (631).", True),
    ("Portas em escuta (TCP, IPv4/IPv6): 53, 631, 11434.", None),      # família não verificada
    # ligações e mapeamentos: não refutam
    ("Portas em escuta: 53, 631, 11434.\n\nLigações estabelecidas:\n- 127.0.0.1:40000 -> 127.0.0.1:631", None),
    ("| Local | Remoto |\n|---|---|\n| 127.0.0.1:52344 | 127.0.0.1:11434 |", None),
    ("127.0.0.1:631 127.0.0.1:51234", None),
    ("Portas em escuta: 53, 631, 11434.\n- 0.0.0.0:631->80/tcp", None),
    ("- http://localhost:3000", None),
    # anotação que desdiz a escuta
    ("Listening: 53, 631, 11434\n- 22 (closed)", None),
    ("Listening: 53, 631, 11434\n- 22 (fechado)", None),
    ("Listening: 53, 631, 11434\n- 22 (sshd parado)", None),
    # ronda 2: a refutação exige a resposta toda limpa
    ("Listening: 53, 631, 11434\n- 22 (not listening)", None),
    ("Listening: 53, 631, 11434\n- 22 (cupsd não corre)", None),
    ("Listening: 53, 631, 11434\n- 22 (TIME_WAIT)", None),
    ("Portas em escuta: 53, 631, 11434\n\nNão estão em escuta:\n- 22 (ssh)\n- 80 (http)", None),
    ("Portas em escuta: 53, 631, 11434\n\nPortas fechadas:\n- 22\n- 80", None),
    ("Portas em escuta: 53, 631, 11434\n\nExemplo de saída:\n- 0.0.0.0:22", None),
    ("Portas em escuta: 53, 631, 11434.\n- 127.0.0.1:40000 => 127.0.0.1:631", None),
    ("Portas em escuta: 53, 631, 11434.\n- 127.0.0.1:40000 ↔ 127.0.0.1:631", None),
    ("Listening: 53, 631, 11434 e 10.0.0.7:631.", None),                # outra máquina
    ("Portas em escuta: 631 (dns), 53, 11434.", None),                  # dns só anota o 53
    ("Portas em escuta: 53, 631 e 11434 em todas as interfaces.", None),  # endereço de escuta não lido
    ("0.0.0.0:53, 0.0.0.0:631, 0.0.0.0:11434", None),
    # contagem por protocolo, protocolo depois do porto, «N/udp» não passa aos seguintes
    ("3 TCP ports listening: 53, 631, 11434. UDP: 53, 5353.", None),
    ("Em escuta: 53, 631, 11434 (TCP) e 5353 (UDP).", None),            # os dois protocolos: só «N/proto»
    ("Em escuta: 53/tcp, 631/tcp, 11434/tcp e 5353/udp.", True),
    ("Em escuta: 631/tcp, 5353/udp, 53, 11434.", None),
    # ronda 3: índices e contagens depois do rótulo não refutam
    ("Portas TCP em escuta: 3\n- 53\n- 631\n- 11434", None),
    ("**Portas TCP em escuta (3)**\n- 53\n- 631\n- 11434", None),
    ("Portas em escuta - 3:\n- 53\n- 631\n- 11434", None),
    ("| # | Porta |\n|---|---|\n| 1 | 53/tcp |\n| 2 | 631/tcp |\n| 3 | 11434/tcp |", None),
    ("5 portas TCP em escuta: 53, 631, 11434, 53/udp e 5353/udp.", None),
    ("5 ports (TCP): 53, 631, 11434.", None),
    # protocolo afirmado depois da lista, restrições
    ("Portas em escuta: 53, 631, 11434 (TCP e UDP).", None),
    ("Portas em escuta: 53, 631, 11434 (TCP/UDP).", None),
    ("Portas em escuta: 53, 631, 11434 em TCP e UDP.", None),
    ("Ports open: 53, 631, 11434, all also UDP.", None),
    ("Portas em escuta apenas em IPv6: 53, 631, 11434.", None),
    ("Portas em escuta: 53, 631, 11434 (tcp6).", None),
    ("Portas em escuta: 53, 631 e 11434, só estas.", None),
    ("Portas em escuta: apenas 53, 631 e 11434.", None),
    ("Não estão em escuta as portas 22, 80.", None),                    # a negação suja
    # ronda 4: endereços sem porto, curingas, ligação com moldura, datas, pergunta
    ("Portas em escuta: 53, 631 e 11434, todas em 0.0.0.0.", None),
    ("No host 10.0.0.7, portas em escuta: 53, 631 e 11434.", None),
    ("Em 192.168.1.5 as portas em escuta são 53, 631 e 11434.", None),
    ("Portas em escuta: 53, 631 e 11434 em [::].", None),
    ("Portas em escuta: 53, 631 e 11434 em *.", None),
    ("De 127.0.0.1:40000 para 127.0.0.1:631.", None),
    ("Portas em escuta: 53, 631 e 11434. De 127.0.0.1:40000 para 127.0.0.1:631.", None),
    ("127.0.0.1:40000 com 127.0.0.1:631", None),
    ("Portas em escuta a 11/10/2026, TCP: 53, 631, 11434.", None),
    ("Listening ports as of 2026/10/11, TCP: 53, 631, 11434.", None),
    ("Portas em escuta: 22, 53, 631 e 11434?", None),
    ("Portas em escuta: 53 (pid=99999), 631, 11434.", None),
    ("**Portas em escuta:** 53, 631 e 11434.", True),
    ("* 53\n* 631\n* 11434", None),                                     # sem rótulo: não é lista de portos
    ("Portas em escuta:\n* 53\n* 631\n* 11434", True),
    ("Portas em escuta:\n53.\n631.\n11434.", True),
    ("Portas em escuta: 53, 631, 11434 e 192.168.1.5:22.", None),      # endereço remoto: não refuta
    ("Port 22 is not open.", None),                                     # negação
    ("Portas em escuta: 53, 631 e 11434 em 2 interfaces.", None),       # número por explicar
    ("Portas em escuta: 53, 631 e 11434 há 2.", None),
])
def test_resposta(resposta, veredicto):
    ob = ports_obligations(PEDIDO)[0]
    assert ports_result(ob, [A, A], resposta, NOMES)[0] is veredicto, ports_result(ob, [A, A], resposta, NOMES)


def test_dois_estados():
    ob = ports_obligations(PEDIDO)[0]
    B = {"tcp": {53, 631, 11434, 40001}, "udp": {53}}
    # o porto que só esteve numa leitura não é exigido, mas citá-lo não refuta
    assert ports_result(ob, [A, B], "Portas em escuta: 53, 631 e 11434.", NOMES)[0] is True
    assert ports_result(ob, [A, B], "Portas em escuta: 53, 631, 11434 e 40001.", NOMES)[0] is True


def test_dns_so_com_o_53():
    ob = ports_obligations(PEDIDO)[0]
    B = {"tcp": {631, 11434}, "udp": set()}
    assert ports_result(ob, [B, B], "Portas em escuta: 631 (dns), 11434.", NOMES)[0] is None
    assert ports_result(ob, [A, A], "Portas em escuta: 53 (dns), 631, 11434.", NOMES)[0] is True


def test_tcp_e_udp_pedidos():
    obs = ports_obligations("lista as portas TCP e UDP em escuta")
    v = [ports_result(ob, [A, A], "Em escuta: 53/tcp, 631/tcp, 11434/tcp, 53/udp e 5353/udp.", NOMES)[0]
         for ob in obs]
    assert v == [True, True]
    v = [ports_result(ob, [A, A], "TCP: 53, 631, 11434. UDP: 53, 5353.", NOMES)[0] for ob in obs]
    assert v == [None, None]
    v = [ports_result(ob, [A, A], "TCP: 53, 631, 11434, 5353.", NOMES)[0] for ob in obs]
    assert v == [None, None]


def test_udp_pedido():
    ob = ports_obligations("which UDP ports are open?")[0]
    assert ports_result(ob, [A, A], "UDP: 53 e 5353.", NOMES)[0] is True
    assert ports_result(ob, [A, A], "UDP: 53.", NOMES)[0] is None


# --- ponta a ponta ------------------------------------------------------------------
class Runtime(_Base):
    """Runtime real, modelo scriptado, /proc/net simulado (início e fecho)."""

    def _t(self, acoes, estados, contexto=None):
        from agent.contracts import Task
        from agent.runtime import AgentRuntime
        cfg = AgentConfig(state_root=Path(self._tmp.name) / "state")
        cfg.mcp_enabled = False
        cfg.rag_enabled = False
        cfg = cfg.ensure()
        seq, lidos = list(acoes), list(estados)
        rt_mod.make_plan = lambda llm, request, context: ["passo"]
        rt_mod.next_action = lambda *a, **k: seq.pop(0) if seq else {"done": True, "result": "fim"}
        orig = (pq.ports_state, pq.process_names)
        pq.ports_state = lambda: lidos.pop(0) if len(lidos) > 1 else lidos[0]
        pq.process_names = lambda: NOMES
        try:
            runtime = AgentRuntime(cfg, lambda step, decision: True)
            runtime.progress = lambda *a, **k: None
            kw = {"context": dict(contexto)} if contexto else {}
            return runtime.run(Task(request=PEDIDO, working_directory=str(self.wd), **kw))
        finally:
            pq.ports_state, pq.process_names = orig

    def caso(self, resposta, esperado, estados=(A, A), executa=True):
        acoes = ([{"thought": "r", "tool": "run", "args": {"command": "ss -tln"}}] if executa else []) + [
            {"done": True, "result": resposta}]
        for rota, ctx in (("auto", None), ("GENERAL", {"forced_cap": "GENERAL"}), ("OPS", {"forced_cap": "OPS"})):
            with self.subTest(resposta=resposta[:40], rota=rota):
                t = self._t(acoes, estados, ctx)
                res = {r["criterion"]: r["status"]
                       for r in ((t.context.get("verification") or {}).get("results") or {}).values()}
                self.assertEqual(esperado, t.status, (t.status, res, (t.context.get("verification") or {}).get("reason")))

    def test_certa_conclui(self):
        self.caso("Portas em escuta: 53, 631 e 11434.", TaskState.COMPLETED)

    def test_inventada_falha(self):
        self.caso("Portas em escuta: 22, 53, 631 e 11434.", TaskState.FAILED)

    def test_conselho_sem_execucao_nao_conclui(self):
        self.caso("Run `sudo ss -tlnp` to see them; typically 22 and 631.", TaskState.INCOMPLETE, executa=False)

    def test_rica_nao_conclui(self):
        self.caso("A máquina possui múltiplas portas em escuta, incluindo 53, 631 e 11434.", TaskState.INCOMPLETE)

    def test_sem_leitura(self):
        self.caso("Portas em escuta: 53, 631 e 11434.", TaskState.INCOMPLETE, estados=(None,))

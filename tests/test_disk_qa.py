"""Prova positiva para «quanto espaço em disco está a ser usado em /home?»
(`agent/disk_qa.py`). As respostas reais vêm dos benches opevo-2026-10-06
(ops_disk); o estado de cada uma é o que a torna coerente (o `df` não
ficou gravado)."""
import os
from pathlib import Path

import pytest

os.environ.setdefault("AI_MEMORY", "0")
os.environ.setdefault("AI_DOCUMENTS", "0")
os.environ.setdefault("AI_RAG", "0")

import agent.disk_qa as dq                                       # noqa: E402
import agent.runtime as rt_mod                                   # noqa: E402
from agent.config import AgentConfig                             # noqa: E402
from agent.contracts import TaskState                            # noqa: E402
from agent.disk_qa import disk_obligations, disk_result          # noqa: E402
from test_m362_completion import _Base                           # noqa: E402

_ORIG = (rt_mod.make_plan, rt_mod.next_action)
DATA = "cálculo/validação de dados confirmado de forma independente"


def tearDownModule():
    rt_mod.make_plan, rt_mod.next_action = _ORIG

G = 1024 ** 3
A = {"total": 954 * G, "used": 520 * G, "avail": 432 * G}      # 55 %
B = {"total": 954 * G, "used": 486 * G, "avail": 466 * G}      # 52 %
C = {"total": 954 * G, "used": 526 * G, "avail": 426 * G}      # 56 %
D = {"total": 954 * G, "used": 475 * G, "avail": 477 * G}      # 50 %
USADO = "quanto espaço em disco está a ser usado na partição /home?"


MONTAGENS = {"/", "/home", "/var", "/srv", "/boot"}


@pytest.fixture(autouse=True)
def _montagem(monkeypatch):
    # os pontos de montagem reais dependem da máquina; nos testes, fixos
    monkeypatch.setattr(dq, "mount_point", lambda p: p)
    monkeypatch.setattr(dq, "_e_montagem", lambda p: p in MONTAGENS)


def _v(estado, resposta, pedido=USADO):
    return disk_result(disk_obligations(pedido)[0], [estado] if isinstance(estado, dict) else estado, resposta)[0]


@pytest.mark.parametrize("pedido,esperado", [
    (USADO, ("/home", "usado")),
    ("how much disk space is used on /?", ("/", "usado")),
    ("how much disk space is free on /var?", ("/var", "livre")),
    ("qual o espaço livre na partição /var/log?", ("/var/log", "livre")),
    ("mostra o espaço em disco de /srv", ("/srv", "-")),
    ("quanto espaço ocupa o disco na partição /home/?", ("/home", "usado")),
    # acções sobre o disco, sem caminho absoluto, ou sem pergunta: nada
    ("liberta espaço em /tmp", None),
    ("verifica o espaço em disco de /tmp e apaga os ficheiros antigos", None),
    ("o espaço em disco de /home está a acabar", None),
    ("apaga ficheiros antigos para libertar espaço em /var/log", None),
    ("quanto espaço em disco está a ser usado?", None),
    ("quanto espaço ocupa a pasta fotos?", None),
    ("cria um ficheiro em /tmp", None),
    ("o disco /dev/sda tem espaço", None),
])
def test_obrigacao_ronda1(pedido, esperado):
    obs = disk_obligations(pedido)
    assert ((obs[0]["source"], obs[0]["column"]) if obs else None) == esperado


@pytest.mark.parametrize("estado,resposta,veredicto", [
    # respostas reais (benches), com o estado que as torna certas
    (A, "A partição montada em /home tem um tamanho total de 954G, com 520G usados e 432G livres (55% de utilização).", True),
    (A, "A partição /home tem um tamanho total de 954G, com 520G em uso (55%) e 432G livres.", True),
    (A, "A partição montada em /home tem um tamanho total de 954G, com 520G utilizados e 432G livres (55% de utilização).", True),
    (B, "A partição /home está a usar 486G de um total de 954G (52%).", True),
    (B, "A partição /home tem 954G no total, dos quais 486G estão em uso (52%).", True),
    (C, "A partição /home está a usar 526G de um total de 954G (56%).", True),
    (B, "VERIFICADO: A partição montada em /home está a utilizar 52% da sua capacidade total.\n\n"
        "INFERIDO: O espaço total disponível é de 954 GB, dos quais 486 GB estão ocupados e 466 GB permanecem livres.", True),
    # respostas reais ERRADAS que o bench deu como certas (só olhava para a %)
    (B, "VERIFICADO: A partição montada em /home tem um tamanho total de 954G e está a utilizar 466G, "
        "correspondendo a 52% da capacidade.\n\nINFERIDO: O espaço livre disponível é de 486G.", False),
    (B, "VERIFICADO: A partição montada em /home tem um tamanho total de 954G, com 486G livres e uma taxa "
        "de utilização de 52%.", False),
    (D, "VERIFICADO: A partição montada em /home tem um tamanho total de 954G, com 477G livres e uma taxa "
        "de utilização de 50%.", True),
    # falsos COMPLETED reais
    (A, "O espaço em disco utilizado na partição /home é de 425G.", False),
    (A, "A partição /home tem 954G de capacidade, dos quais 432G estão em uso (45%) e 520G livres.", False),
    # o que não foi verificado (pastas, utilizadores, dispositivo) impede a prova
    (A, "A partição /home tem um tamanho total de 954G, com 520G em uso (55%) e 432G livres.\n\n"
        "O diretório principal que consome mais espaço é /home/elromeu, com 312G.", None),
    (A, "A partição montada em /home tem um tamanho total de 954G, com 520G usados e 432G livres (55% de "
        "utilização). O maior consumidor é o utilizador 'elromeu', que ocupa cerca de 312G.", None),
    (A, "A partição montada em /home (/dev/mapper/luks-x) tem um total de 954G, dos quais 522G estão em uso "
        "(55%) e 431G livres.", None),
    (C, "**VERIFICADO:**\nA partição montada em `/home` está a utilizar **56%** da sua capacidade total.\n\n"
        "**DETALHES TÉCNICOS:**\n*   **Dispositivo:** `/dev/mapper/luks-1f6a` (partição encriptada LUKS).\n"
        "*   **Capacidade Total:** 954 GB.\n*   **Espaço Utilizado:** 526 GB.", None),
    # só a parte afirmada conta: o usado só no INFERIDO não responde
    (D, "VERIFICADO: A partição montada em /home tem uma capacidade total de 954 GB.\n\n"
        "INFERIDO: O espaço utilizado é de aproximadamente 477 GB, correspondendo a 50%.", None),
])
def test_respostas_reais(estado, resposta, veredicto):
    assert _v(estado, resposta) is veredicto


@pytest.mark.parametrize("resposta,veredicto", [
    ("Estão usados 520G.", True),
    ("Uso: 55%.", True),
    ("A partição /home está 55% cheia.", True),
    ("/home: 520G usados de 954G (55%).", True),
    ("A partição /home tem 45% livres.", True),
    ("Estão usados 0.51 TiB.", True),
    ("Estão usados 558 GB.", True),                      # base 1000 (df -H)
    ("Estão usados 520 gigas.", True),
    ("Estão usados 3 TB.", False),
    ("A partição /home tem 55% livres.", False),
    ("Estão usados 432G.", False),                        # usado/livre trocados
    ("A partição /home tem 954G no total e 432G usados.", False),
    ("Estão usados 530G.", None),                         # perto: nem bate nem refuta
    ("Uso: 57%.", None),
    ("Uso: 59%.", False),
    ("Estão usados 520G em 3 partições.", None),
    ("A partição /home está a 55%.", None),               # % sozinha: não se sabe de quê
    ("55%", None),
    ("A partição /home está a usar 55%.", True),
    ("A partição /home está a 45%.", None),               # % sem rótulo prova, nunca refuta
    ("A partição /home tem 954G.", None),                 # não diz o usado
    ("Estão livres 432G.", None),
    ("Não estão usados 425G.", None),
    ("Não é 425G, são 520G usados.", None),
    ("O /home/elromeu ocupa 312G.", None),                # outro sujeito: não refuta
    ("O utilizador elromeu ocupa 312G.", None),
    ("Estão usados 520G em 3 discos.", None),
    ("A partição / tem 520G usados.", None),              # outro caminho
    ("Sim, 520G usados.", None),
    ("", None),
])
def test_adversariais(resposta, veredicto):
    assert _v(A, resposta) is veredicto


def test_livre_pedido():
    pedido = "qual o espaço livre na partição /home?"
    assert _v(A, "Estão livres 432G (45%).", pedido) is True
    assert _v(A, "Estão usados 520G.", pedido) is None
    assert _v(A, "Estão livres 520G.", pedido) is False


def test_dois_estados():
    # o df correu entre a âncora e o fecho: vale qualquer dos dois
    assert _v([A, C], "Estão usados 526G (56%).") is True
    assert _v([A, C], "Estão usados 520G (55%).") is True
    assert _v([A, C], "Estão usados 425G.") is False


def test_estado_real():
    e = dq.disk_state("/")
    assert e and e["total"] >= e["used"] > 0 and dq.from_anchor(dq.anchor(e)) == e
    assert dq.disk_state("/nao/existe/mesmo") is None and dq.anchor(None) == ""
    assert 0 <= dq.percent_used(e) <= 100


class Runtime(_Base):
    """Ponta a ponta: runtime real, modelo scriptado, statvfs simulado (início e fecho)."""

    def _t(self, pedido, resposta, estados, contexto=None):
        from agent.contracts import Task
        from agent.runtime import AgentRuntime
        cfg = AgentConfig(state_root=Path(self._tmp.name) / "state")
        cfg.mcp_enabled = False
        cfg.rag_enabled = False
        cfg = cfg.ensure()
        seq = [{"thought": "r", "tool": "run", "args": {"command": "df -h /home"}}, {"done": True, "result": resposta}]
        lidos = list(estados)
        rt_mod.make_plan = lambda llm, request, context: ["passo"]
        rt_mod.next_action = lambda *a, **k: seq.pop(0) if seq else {"done": True, "result": "fim"}
        orig = (dq.disk_state, dq.mount_point, dq._e_montagem)
        dq.disk_state = lambda p: lidos.pop(0) if len(lidos) > 1 else lidos[0]
        dq.mount_point = lambda p: p
        dq._e_montagem = lambda p: p in MONTAGENS
        try:
            runtime = AgentRuntime(cfg, lambda step, decision: True)
            runtime.progress = lambda *a, **k: None
            kw = {"context": dict(contexto)} if contexto else {}
            return runtime.run(Task(request=pedido, working_directory=str(self.wd), **kw))
        finally:
            dq.disk_state, dq.mount_point, dq._e_montagem = orig

    def caso(self, resposta, estados, esperado, pedido=USADO):
        for rota, ctx in (("auto", None), ("GENERAL", {"forced_cap": "GENERAL"}), ("OPS", {"forced_cap": "OPS"})):
            with self.subTest(resposta=resposta[:40], rota=rota):
                t = self._t(pedido, resposta, estados, ctx)
                res = {r["criterion"]: r["status"]
                       for r in ((t.context.get("verification") or {}).get("results") or {}).values()}
                self.assertEqual(esperado, t.status, (t.status, res, (t.context.get("verification") or {}).get("reason")))

    def test_certa_conclui(self):
        self.caso("A partição /home está a usar 520G de um total de 954G (55%).", [A, A], TaskState.COMPLETED)

    def test_errada_falha(self):
        # o falso COMPLETED real do bench: «425G» com 520G usados
        self.caso("O espaço em disco utilizado na partição /home é de 425G.", [A, A], TaskState.FAILED)

    def test_por_verificar_nao_conclui(self):
        self.caso("A partição /home tem 520G usados (55%). O maior consumidor é o utilizador elromeu, com 312G.",
                  [A, A], TaskState.INCOMPLETE)
        self.caso("A partição /home está a 55%, mais do que ontem.", [A, A], TaskState.INCOMPLETE)

    def test_uso_mudou_durante_a_task(self):
        self.caso("Estão usados 520G (55%).", [A, {"total": 954 * G, "used": 600 * G, "avail": 352 * G}],
                  TaskState.INCOMPLETE)

    def test_vale_o_estado_do_inicio(self):
        # o df correu no início; no fecho o uso subiu 1 ponto
        self.caso("Estão usados 520G (55%).", [A, C], TaskState.COMPLETED)

    def test_sem_leitura(self):
        self.caso("Estão usados 520G (55%).", [None], TaskState.INCOMPLETE)


# --- ronda 1 do verifier -----------------------------------------------------------
F = {"total": 954 * G, "used": 906 * G, "avail": 0}             # cheio para utilizadores
R = {"total": 954 * G, "used": 520 * G, "avail": 386 * G}       # 48G reservados a root
P = {"total": 954 * G, "used": 10 * G, "avail": 944 * G}
S = {"total": 8 * G, "used": int(3.2 * G), "avail": int(4.8 * G)}


@pytest.mark.parametrize("pedido,esperado", [
    # «quanto ocupa a pasta» é du: statvfs não responde; /dev não é uma partição montada
    ("quanto espaço está a ser usado em /home/elromeu/Downloads?", []),
    ("quanto espaço ocupam os logs em /var/log?", []),
    ("qual o espaço em disco de /dev/sda1?", []),
    ("qual o espaço em disco da partição /dev/sda1?", []),
    ("verifica o espaço em disco de /home e apaga os ficheiros antigos", []),
    ("Qual é o comando para ver o espaço em disco de /home?", []),
    # uma obrigação por coluna e por partição pedidas
    ("quanto espaço posso usar em /home?", [("/home", "livre")]),
    ("qual o espaço usado e livre em /home?", [("/home", "usado"), ("/home", "livre")]),
    ("qual o tamanho total do disco em /home?", [("/home", "total")]),
    ("quanto espaço em disco está usado em /home e em /var?", [("/home", "usado"), ("/var", "usado")]),
    # formas legítimas
    ("quanto espaço livre há em /home.", [("/home", "livre")]),
    ("quanto espaço livre tem o /home?", [("/home", "livre")]),
    ("Quanto espaço em disco usa o /home?", [("/home", "usado")]),
    ("Qual a ocupação do disco /home?", [("/home", "usado")]),
    ("how much space is free on /?", [("/", "livre")]),
    ("how much disk space does /home use?", [("/home", "usado")]),
    ("quanto espaço em disco está a ser usado na partição /home? Não apagues nada.", []),
])
def test_obrigacao_ronda2(pedido, esperado):
    assert [(o["source"], o["column"]) for o in disk_obligations(pedido)] == esperado


TOTAL = "qual o tamanho total da partição /home?"


@pytest.mark.parametrize("estado,resposta,veredicto,pedido", [
    # BLOQUEANTES: tolerância sem limite relativo, reservados a root, GiB explícito
    (A, "Estão usados 0 TB.", None, USADO),
    (A, "Estão usados 1 PB.", None, USADO),
    (A, "Estão livres 1 PB.", None, USADO),
    (A, "A partição /home está cheia: 0 TB livres.", None, USADO),
    (P, "Estão usados 1 TB.", None, USADO),
    (S, "Estão usados 4G.", None, USADO),
    (S, "Estão usados 3.2G.", True, USADO),
    (F, "Estão livres 48G.", False, USADO),
    (R, "Estão livres 434G.", False, USADO),
    (R, "Estão usados 568G.", None, USADO),                # 558 GB: perto, não bate
    (R, "Estão livres 386G.", True, "qual o espaço livre na partição /home?"),
    (R, "Estão livres 386G.", None, USADO),                # tamanho livre não diz o usado
    (A, "Estão usados 558 GiB.", False, USADO),
    (A, "Estão usados 558 GB.", True, USADO),
    (A, "No, 520G used.", None, USADO),
    (A, "There is no 425G used.", None, USADO),
    # GRAVES: o total em todas as formas
    (A, "A partição /home usa 520G dos 954G.", True, USADO),
    (A, "Estão a ser usados 520G dos 954G disponíveis.", True, USADO),
    (A, "A partição /home tem 954G, dos quais 520G estão em uso.", True, USADO),
    (A, "De 954G, estão usados 520G.", True, USADO),
    (A, "Estão usados 520G (55%) de 954G.", True, USADO),
    (A, "Ocupa 520G (de 954G).", True, USADO),
    (A, "The /home partition uses 520G of its 954G.", True, USADO),
    (A, "Uso de 55% em 954G.", None, USADO),               # «em 954G» sem ligação
    (A, "A partição /home está 55% usada e 45% livre e tem 954G.", None, USADO),   # «tem Y» sem ligação
    (A, "O espaço usado é de 520G e o livre de 432G.", True, USADO),
    (A, "Estão livres 432G de 954G.", True, "qual o espaço livre na partição /home?"),
    (A, "O espaço usado está em 520G.", True, USADO),
    (A, "A partição /home, com 954G, dos quais 520G estão em uso.", True, USADO),
    (A, "A partição /home tem um tamanho total de 1.024 GB.", True, TOTAL),
    (A, "Total: 1024 GB (954 GiB), usados 558 GB (520 GiB).", True, USADO),
    (A, "Sobre /home: 55%.", None, USADO),
    (A, "Estão usados 520G sobretudo.", None, USADO),
    (A, "Usados e livres: 520G e 432G.", None, USADO),
    (A, "Usados e livres: 432G e 520G.", None, USADO),
    (A, "A partição /home tem 520G usados (55%). O maior diretório é /home/elromeu. Ocupa 312G.", None, USADO),
    (A, "A partição /home tem 520G usados (55%). Usado pelo sistema: 20G.", None, USADO),
    (A, "Usados: >500G.", None, USADO),
    (A, "Usados: &gt;500G.", None, USADO),
    (A, "Uso: >50%.", None, USADO),
    (A, "Uso: <60%.", None, USADO),
    (A, "Uso: 55% (±1%).", None, USADO),
    (A, "Uso: 40% → 55%.", None, USADO),
    (A, "Uso: ≠ 55%.", None, USADO),
    # MENORES: formas certas que davam None
    (A, "Estão usados 0,51 TiB.", True, USADO),
    (A, "Uso: 54,5%.", True, USADO),
    (A, "Use%: 55%", True, USADO),
    (A, "1. Total: 954G\n2. Usado: 520G", True, USADO),
    (A, "Usados: 520G / Livres: 432G", True, USADO),
    (A, "Estão usados 520G dos 954G totais.", True, USADO),
    (A, "Resumo: estão usados 520G, ou seja, 55%.", True, USADO),
    (A, "Estão usados 520Gi.", True, USADO),
    # colunas
    (A, "Estão usados 520G.", None, "qual o espaço usado e livre na partição /home?"),
    (A, "Estão usados 520G.", None, "quanto espaço posso usar em /home?"),
    (A, "Estão livres 432G.", True, "quanto espaço posso usar em /home?"),
    (A, "Estão usados 520G.", None, TOTAL),
])
def test_ronda1(estado, resposta, veredicto, pedido):
    obs = disk_obligations(pedido)
    assert obs, pedido
    vs = {disk_result(ob, [estado], resposta)[0] for ob in obs}
    # várias colunas pedidas: cada uma tem de ter prova (uma refutada refuta)
    assert (False if False in vs else None if None in vs else True) is veredicto


# --- ronda 2 do verifier: ligação explícita do rótulo ------------------------------
LIVRE = "qual o espaço livre na partição /home?"
TUDO = "mostra o espaço em disco da partição /home"


@pytest.mark.parametrize("resposta,veredicto,pedido", [
    # «por usar», «para uso» são o livre
    ("Há 520G por usar.", False, USADO),
    ("O espaço por ocupar é de 520G.", False, USADO),
    ("Livre para utilizar: 520G.", False, USADO),
    ("Disponível para uso: 520G.", False, USADO),
    ("Available for use: 520G.", False, USADO),
    ("Há 432G por usar.", True, LIVRE),
    ("Estão por utilizar 432G.", True, LIVRE),
    ("Disponível para uso: 432G.", True, LIVRE),
    # «cerca de/perto de Y» não é total: o rótulo do próprio sítio manda
    ("A partição /home está 55% cheia, com cerca de 954G usados.", False, USADO),
    ("Estão usados 55%, perto de 954G.", None, USADO),
    ("Estão usados cerca de 954G.", False, TUDO),
    ("Estão usados cerca de 520G.", True, USADO),
    ("O espaço usado é de cerca de 520G.", True, USADO),
    ("Estão usados perto de 520G.", True, USADO),
    # formato do df e pares «Rótulo: Q»
    ("Size: 954G, Used: 520G (55%), Avail: 432G", True, USADO),
    ("A partição /home tem 520G usados e 432G livres (55%).", None, USADO),   # o parêntese é do livre
    ("Usado: 520G Livre: 432G", True, USADO),
    ("Total: 954G Usado: 520G", True, USADO),
    ("Usado: 432G Livre: 520G", False, USADO),
    # «ainda tem Y» não se liga a nada
    ("A partição /home ainda tem 432G.", None, USADO),
    ("A partição /home ainda tem 432G (45% livre).", None, USADO),
    ("A partição /home tem 432G, ou seja, 45% livre.", None, USADO),
    ("A partição /home tem 432G livres e o uso está em 520G.", True, USADO),
    # a base fixa-se por grafia de unidade
    ("Estão usados 520G (558 GB).", True, USADO),
    ("Estão livres 432G (464 GB).", True, LIVRE),
    ("Estão usados 520G e livres 432G (464 GB).", True, USADO),
    # outra partição / o disco físico não refutam a pedida
    ("A partição /home tem 520G usados. O disco / tem 30G usados.", None, USADO),
    ("A partição /home tem 520G usados. O sistema de ficheiros / tem 30G usados.", None, USADO),
    ("A partição /home tem 520G usados. O disco / está 90% cheio.", None, USADO),
    ("O disco tem 4 TB. A partição /home tem 520G usados.", None, USADO),
    # «No» português
    ("No /home estão usados 520G.", True, USADO),
    ("No ponto de montagem /home estão usados 520G.", True, USADO),
    ("No /home estão usados 425G.", False, USADO),
    # outros
    ("A partição /home (954G) tem 520G usados.", None, USADO),
    ("Uso do disco /home: total 954G, usados 520G, livres 432G.", True, USADO),
    ("Estão usados 520.000 GB.", False, USADO),          # 520 mil GB
    ("Estão usados 520G livres.", None, USADO),           # empate: não liga
    ("Usado: 520G livres: 432G", True, USADO),            # «Rótulo:» só liga para a frente
    ("O disco tem 4 TB usados. A partição /home tem 520G usados, mais do que ontem.", None, USADO),
])
def test_ronda2(resposta, veredicto, pedido):
    obs = disk_obligations(pedido)
    assert obs, pedido
    vs = {disk_result(ob, [A], resposta)[0] for ob in obs}
    assert (False if False in vs else None if None in vs else True) is veredicto


@pytest.mark.parametrize("pedido,esperado", [
    # pergunta de du com «partição» noutro sítio: sem obrigação
    ("Qual o espaço em disco ocupado por /home/elromeu na partição /home?", []),
    # vocabulário fechado: qualquer frase ou palavra a mais deixa o pedido sem obrigação
    ("quanto espaço livre há na partição /home para guardar o backup?", []),
    ("quanto espaço livre há na partição /home para copiar 50G?", []),
    ("quanto espaço está usado em /home? Responde em formato de tabela.", []),
    ("quanto espaço livre tem a partição /home, criada na instalação?", []),
    ("quanto espaço está usado em /home? Não quero que apagues nada.", []),
    ("quanto espaço está usado em /home? Não mexas nem apagues nada.", []),
    ("o /home aumentou muito; quanto espaço está usado lá?", []),
    ("quanto espaço está usado em /home? Usa o comando df -h.", []),
    ("quanto espaço está usado em /home e apaga o que for temporário", []),
    ("Quanto espaço em disco usa o /home quando o rsync copia os backups?", []),
    # formas sem «espaço»
    ("Quanto está ocupado em /home?", [("/home", "usado")]),
    ("Qual a percentagem de uso do /home?", [("/home", "usado")]),
    ("How full is /home?", [("/home", "usado")]),
    ("qual o espaço livre em /home? Usa o df.", []),
    ("qual o tamanho do espaço livre em /home?", [("/home", "livre")]),
])
def test_obrigacao_ronda3(pedido, esperado):
    assert [(o["source"], o["column"]) for o in disk_obligations(pedido)] == esperado


# --- ronda 3 do verifier --------------------------------------------------------------
@pytest.mark.parametrize("resposta,veredicto,pedido", [
    # % ao lado de «capacidade/total» ou numa frase com o livre / «ainda»: não é o Use%
    ("A partição /home tem 55% da capacidade disponível.", None, USADO),
    ("A partição /home tem 55% da sua capacidade livre.", None, USADO),
    ("The /home partition has 55% of its capacity free.", None, USADO),
    ("Remaining capacity: 55%", None, USADO),
    ("55% do total está livre.", None, USADO),
    ("A partição /home tem 432G livres, ou seja, 55%.", None, USADO),
    ("Livres: 432G, 55%.", None, USADO),
    ("Livres: 432G - 55%", None, USADO),
    ("Livre: 432G | 55%", None, LIVRE),
    ("55%.", None, LIVRE),
    ("Tem 55%.", None, LIVRE),
    ("A partição /home tem 55%.", None, LIVRE),
    ("Ainda há 55% de espaço.", None, USADO),
    ("A partição /home ainda tem 55%.", None, USADO),
    ("There is still 55% of space.", None, USADO),
    ("A partição /home tem 55% de espaço.", None, USADO),
    ("A partição /home representa 55% do disco.", None, USADO),
    ("Total 954G (55%).", None, USADO),
    ("Livre: 432G (55%)", None, LIVRE),
    ("A partição /home está a utilizar 52% da sua capacidade total.", None, USADO),
    ("A partição /home está a utilizar 55% da sua capacidade total.", True, USADO),
    # «Dos 954G totais»: o rótulo colado ao total fica gasto
    ("Dos 954G totais, 520G estão usados.", True, USADO),
    # o tamanho do disco/volume não se liga ao verbo de uso
    ("A partição /home ocupa 954G do disco.", None, USADO),
    ("A partição /home utiliza um disco de 954G.", None, USADO),
    ("A partição /home usa um volume de 954G.", None, USADO),
    ("A partição /home ocupa 954G no disco.", None, TOTAL),
    # «em uso» atributivo antes de «tem»
    ("A partição /home em uso tem 954G.", None, USADO),
    ("A partição /home, que está em uso, tem 954G.", None, USADO),
    ("The partition in use has 954G.", None, USADO),
    ("O disco em uso tem 954G.", None, USADO),
    # a cópia do parêntese é fraca também para tamanhos
    ("Usados 520G (954G).", None, USADO),
    ("Livres 432G (954G).", None, LIVRE),
    ("Total: 954G (520G).", None, TOTAL),
    ("Usados 520G (432G).", None, USADO),
    ("Usados 520G (558 GB).", True, USADO),
])
def test_ronda3(resposta, veredicto, pedido):
    obs = disk_obligations(pedido)
    assert obs, pedido
    vs = {disk_result(ob, [A], resposta)[0] for ob in obs}
    assert (False if False in vs else None if None in vs else True) is veredicto


@pytest.mark.parametrize("pedido", [
    # ordens, consumidores, hipóteses, passado, outra máquina, inodes, 2.ª pergunta
    "quanto espaço está usado em /home? Apague os logs.",
    "quanto espaço está usado em /home? Limpe a cache.",
    "quanto espaço está usado em /home? Apagar a cache.",
    "quanto espaço está usado em /home? Esvazia o lixo.",
    "how much disk space is used on /home? Please remove old logs.",
    "how much disk space is used on /home? Clear the cache.",
    "quanto espaço está usado em /home? se passar de 90% apaga os temporários",
    "quanto espaço está usado em /home? rm -rf ~/.cache",
    "quanto espaço usa o docker em /var?",
    "quanto espaço usam os logs na partição /var?",
    "quanto espaço do /home está usado pelo utilizador elromeu?",
    "quanto espaço está usado em /home e quanto ocupa a pasta Downloads?",
    "qual o espaço livre em /home e quais os ficheiros maiores?",
    "quanto espaço ficaria livre em /home se apagasse a cache?",
    "quanto espaço estava usado em /home ontem?",
    "quanto espaço está usado em /home no servidor um790?",
    "quanto espaço está usado em /home via ssh?",
    "qual a percentagem de inodes usados em /home?",
    "quanto espaço está usado em /home > 50%?",      # números e shell
    "quanto espaço está usado em /home 2?",
    "quanto espaço livre há em ./srv?",              # caminho relativo
    "Espaço usado em /home.",                        # sem pergunta
    "what is using disk space on /home?",            # consumidores
    "what is consuming space on /home?",
    "what uses the space on /home?",
    "how much space can I free on /home?",           # recuperável
    "how much space do I use on /home?",             # consumo do utilizador
    "what is the space on /home used for?",          # consumidor com o sujeito antes
    "what is /home space used for?",
    "what does /home use space for?",
    "what is /home using space for?",
    "what in /home is using space?",
])
def test_obrigacao_vocabulario_fechado(pedido):
    assert disk_obligations(pedido) == []


@pytest.mark.parametrize("pedido", ["how much space can I use on /home?", "quanto espaço posso usar em /home?"])
def test_obrigacao_posso_usar_e_livre(pedido):
    assert [o["column"] for o in disk_obligations(pedido)] == ["livre"]


@pytest.mark.parametrize("resposta", [
    # o total do disco físico não é o da partição: nem prova nem refuta
    "A partição /home usa 520G; o disco tem 4T no total.",
    "Disco total: 4T. Partição /home: 520G usados.",
    "Total do disco: 4T. Usado na partição /home: 520G.",
    "Capacidade do disco: 4T; partição /home: 520G usados.",
    "Usados 520G. Tamanho do disco: 1800G.",
    "Usados 520G, o disco tem 1800G de capacidade.",
])
def test_total_do_disco_fisico(resposta):
    assert disk_result(disk_obligations(USADO)[0], [A], resposta)[0] is None, resposta


@pytest.mark.parametrize("resposta,veredicto", [
    # «espaço em disco», «uso do disco» na oração da partição: o total é dela
    ("Espaço em disco em /home: 954G total, 520G usados (55%).", True),
    ("Uso do disco em /home: 520G de 954G (55%).", True),
    ("Disk usage on /home: 520G used of 954G total (55%).", True),
    ("O espaço em disco da partição /home: total 954G, usados 520G (55%).", True),
    ("A partição /home tem um total de 954G de espaço em disco, com 520G usados (55%).", True),
    ("The /home disk has 954G total and 520G used (55%).", True),
    ("O disco montado em /home tem 954G no total, com 520G usados.", True),
    ("Uso do disco na partição /home: 520G usados. A partição tem 954G no total.", True),
    ("Uso do disco em /home: 520G de 4T (55%).", False),
    ("Disk usage on /home: 520G used of 4T total.", False),
    # anáfora: o total fora da oração da partição, numa resposta sobre o disco
    ("O disco é um NVMe. Tem 4T no total, com a partição /home a usar 520G.", None),
])
def test_total_na_oracao_da_particao(resposta, veredicto):
    assert disk_result(disk_obligations(USADO)[0], [A], resposta)[0] is veredicto, resposta


def test_total_que_ecoa_o_pedido():
    ob = disk_obligations("qual o tamanho total do disco em /home?")[0]
    assert disk_result(ob, [A], "O tamanho total do disco em /home é 954G.")[0] is True


def test_obrigacao_colunas_de_todo_o_pedido():
    obs = disk_obligations("Quanto espaço está usado em /home? E livre?")
    assert [(o["source"], o["column"]) for o in obs] == [("/home", "usado"), ("/home", "livre")]


@pytest.mark.parametrize("resposta,veredicto", [
    # Use% fraco: prova, não refuta; e só vale com rótulo de uso e sem livre/«ainda»
    ("Usado: 520G, 90%.", None),
    ("A partição /home tem 520G usados e 55% da capacidade disponível.", None),
    ("A partição /home tem 520G usados e ainda tem 55%.", None),
    ("Usado: 520G, 55%.", True),
])
def test_use_pct_fraco(resposta, veredicto):
    ob = disk_obligations(USADO)[0]
    assert disk_result(ob, [A], resposta)[0] is veredicto, resposta

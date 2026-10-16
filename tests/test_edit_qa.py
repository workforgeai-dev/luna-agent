"""Edições dirigidas a um ficheiro que já existe (bench opevo: payload_fix, ops_config).

Antes, a única prova era `py_compile` (ou nada, num .ini) e a task ficava
INCOMPLETE com a edição certa ou errada. Agora o pedido em forma fechada dá um
requisito `edit`, o original é guardado antes do 1.º passo fora do workspace e
o ficheiro do fim é comparado com o esperado recalculado a partir dele."""
import os
import stat
from pathlib import Path
from types import SimpleNamespace

import pytest

os.environ.setdefault("AI_MEMORY", "0")
os.environ.setdefault("AI_DOCUMENTS", "0")
os.environ.setdefault("AI_RAG", "0")

import agent.runtime as rt_mod                                    # noqa: E402
from agent.contracts import TaskState                             # noqa: E402
from agent.edit_qa import edit_obligations, edit_result           # noqa: E402
from agent.executive import declared_requirements, requirement_criterion  # noqa: E402
from agent.validation import edit_checks, edit_targets_snapshot   # noqa: E402
from agent.verification import direct_evidence                    # noqa: E402
from test_kernel_qa import _RuntimeBase, escreve, fim             # noqa: E402

_ORIG = (rt_mod.make_plan, rt_mod.next_action)


def tearDownModule():
    rt_mod.make_plan, rt_mod.next_action = _ORIG


PAYLOAD = "corrige o payload JSON em app.py: o campo 'nmae' deve ser 'name'"
CONFIG = "o config.ini tem a porta mal configurada; corrige-a para 8080 sem mexer no resto"
APP = 'import json\n\npayload = {"nmae": "ana", "age": 3}\nprint(json.dumps(payload))\n'
INI = "[server]\nhost = 0.0.0.0\nport = abc\n"


def _ob(pedido):
    obs = edit_obligations(pedido)
    assert len(obs) == 1, (pedido, obs)
    return obs[0]


# --------------------------------------------------------------------- interpretação

@pytest.mark.parametrize("pedido, esperado", [
    (PAYLOAD, {"target": "app.py", "op": "rename", "old": "nmae", "new": "name", "keep_rest": False}),
    (CONFIG, {"target": "config.ini", "op": "set", "prop": "porta", "old": None, "new": "8080", "keep_rest": True}),
    ("muda 'nmae' para 'name' em app.py", {"op": "rename", "old": "nmae", "new": "name"}),
    ("o campo 'nmae' em app.py deve ser 'name'", {"op": "rename", "old": "nmae", "new": "name"}),
    ("replace 'nmae' with 'name' in app.py", {"op": "rename", "old": "nmae", "new": "name"}),
    ("em app.py, substitui «nmae» por «name» sem mexer no resto", {"op": "rename", "keep_rest": True}),
    ("muda a porta para 8080 em config.ini", {"op": "set", "prop": "porta", "new": "8080", "keep_rest": False}),
    ("muda a porta de abc para 8080 em config.ini sem mexer no resto", {"op": "set", "old": "abc", "keep_rest": True}),
    ("muda o valor de port para 8080 em config.ini", {"op": "set", "prop": "port", "new": "8080"}),
    ("change the port to 8080 in config.ini", {"op": "set", "prop": "port", "new": "8080"}),
    ("set the port to 8080 in config.ini without changing anything else", {"op": "set", "keep_rest": True}),
    ("config.ini has the port misconfigured; fix it to 8080", {"op": "set", "prop": "port", "new": "8080"}),
    ("a porta de config.ini deve ser 8080", {"op": "set", "prop": "porta", "new": "8080"}),
    ("muda a porta para 8080 em configuração.ini", {"target": "configuração.ini", "op": "set"}),
    ("por favor, muda a porta para 8080 em config.ini.", {"op": "set", "new": "8080"}),
])
def test_formas_fechadas(pedido, esperado):
    ob = _ob(pedido)
    assert {k: ob[k] for k in esperado} == esperado


@pytest.mark.parametrize("pedido", [
    # outra obrigação no pedido: a edição provada não pode fechar a task sozinha
    "muda 'nmae' para 'name' em app.py e adiciona uma função f",
    "verifica se o serviço nginx está ativo e muda a porta para 8080 em config.ini",
    "corrige o payload JSON em app.py: o campo 'nmae' deve ser 'name' e corre os testes",
    # negação, dois ficheiros, duas edições, vago
    "não mudes 'nmae' para 'name' em app.py",
    "muda 'nmae' para 'name' em app.py e em b.py",
    "em app.py muda 'a' para 'b' e 'c' para 'd'",
    "corrige app.py",
    "o config.ini tem a porta mal configurada",
    # o clítico não concorda com a propriedade: referente por decidir
    "o config.ini tem a porta mal configurada; corrige-o para 8080",
    # nome citado com espaços: «app.py» seria outro ficheiro
    "em \"my app.py\" muda 'a' para 'b'",
    "em my app.py muda 'a' para 'b'",
    # chave=valor só num .ini; valor igual; sem ficheiro; fora do workspace
    "muda a porta para 8080 em app.py",
    "muda 'name' para 'name' em app.py",
    "muda a porta para 8080",
    "muda a porta para 8080 em ../config.ini",
    "muda a porta para 8080 em /etc/config.ini",
    "muda a porta para 8080 em ~/config.ini",
    "muda a porta para 8080 em sub/../../config.ini",
    "don't change the port to 8080 in config.ini",
    "nunca muda a porta para 8080 em config.ini",
    "muda 'a' para 'b' e muda 'c' para 'd' em app.py",
])
def test_fora_da_forma_fechada_nao_ha_obrigacao(pedido):
    assert edit_obligations(pedido) == []
    assert not any(r["kind"] == "edit" for r in declared_requirements(pedido))


def test_requisito_criterio_e_evidencia():
    for pedido, alvo in [(PAYLOAD, "app.py"), (CONFIG, "config.ini")]:
        req = [r for r in declared_requirements(pedido) if r["kind"] == "edit"]
        assert [r["target"] for r in req] == [alvo]
        crit = requirement_criterion(req[0])
        assert crit == f"edição pedida em {alvo} verificada contra o original"
        assert direct_evidence(crit) == [f"check:editado:{alvo}"]


def test_porta_da_edicao_nao_e_estado_do_mundo():
    from agent.executive import _sem_clausula_de_edicao
    assert "world:" in direct_evidence(CONFIG)
    assert "world:" not in direct_evidence(_sem_clausula_de_edicao(CONFIG))
    outro = "verifica se a porta 8080 está ativa"
    assert _sem_clausula_de_edicao(outro) == outro


# --------------------------------------------------------------------- prova pura

def _r(pedido, antes, depois):
    return edit_result(_ob(pedido), antes.encode(), depois.encode())[0]


@pytest.mark.parametrize("depois, ok", [
    (APP.replace("nmae", "name"), True),
    (APP.replace("nmae", "nome"), False),                        # valor errado
    (APP, False),                                                # não alterado
    (APP + "# nmae deve ser name\n", False),                     # só um comentário
    (APP.replace('"nmae"', '"name" ') , None),                   # a linha tem mais do que a troca
    (APP.replace("nmae", "name").replace("3", "4"), None),       # colateral sem proibição
    (APP.replace("nmae", "name").replace("\n", "\r\n"), None),   # só finais de linha
    ("﻿" + APP.replace("nmae", "name"), None),              # BOM acrescentado
    (APP.replace('payload = {"nmae": "ana", "age": 3}\n', ""), False),   # linha apagada, «name» em lado nenhum
])
def test_renomeacao(depois, ok):
    assert _r(PAYLOAD, APP, depois) is ok


def test_renomeacao_casos_por_decidir():
    duas = APP + 'outro = payload["nmae"]\n'
    assert _r(PAYLOAD, duas, duas.replace("nmae", "name")) is None              # 2 ocorrências
    assert _r(PAYLOAD, duas, duas.replace("nmae", "name", 1)) is None           # só a 1.ª trocada
    assert _r(PAYLOAD + " sem mexer no resto", duas, duas.replace("nmae", "name")) is None
    assert _r(PAYLOAD, APP.replace("nmae", "nmaes"), APP) is None               # «nmae» não existia (token)
    assert _r(PAYLOAD, APP, APP.replace('"nmae"', '"name"').replace("3", "4")) is None
    assert _r(PAYLOAD + " sem mexer no resto", APP, APP.replace("nmae", "name").replace("3", "4")) is False
    assert edit_result(_ob(PAYLOAD), APP.encode(), b"\xff\xfe") == (None, "não é texto UTF-8")
    com_bom = "\ufeff" + APP.replace("nmae", "name")
    assert _r(PAYLOAD, APP, com_bom) is None
    assert _r(PAYLOAD + " sem mexer no resto", APP, com_bom) is None             # codificação, não conteúdo


@pytest.mark.parametrize("depois, ok", [
    (INI.replace("abc", "8080"), True),
    (INI.replace("port = abc", "port=8080"), True),              # formato da própria linha
    (INI.replace("abc", "8081"), False),
    (INI, False),
    (INI + "; port = 8080\n", False),                            # só um comentário
    (INI.replace("abc", "8080").replace("0.0.0.0", "127.0.0.1"), False),   # «sem mexer no resto»
    (INI.replace("port = abc\n", ""), False),                    # chave apagada
    (INI.replace("abc", "8080 ; fixed"), None),                  # comentário em linha
    (INI.replace("abc", '"8080"'), None),                        # aspas
    (INI.replace("abc", "8080") + "port = 9090\n", None),        # duplicada no fim
    (INI.replace("abc", "8080").replace("\n", "\r\n"), None),    # só finais de linha
    ("host = x\n", False),                                       # deixou de ser .ini
])
def test_definicao_de_chave(depois, ok):
    assert _r(CONFIG, INI, depois) is ok


def test_definicao_casos_por_decidir():
    sem_resto = "muda a porta para 8080 em config.ini"
    assert _r(sem_resto, INI, INI.replace("abc", "8080").replace("0.0.0.0", "1.1.1.1")) is None
    duas = INI + "[db]\nport = 5432\n"
    assert _r(CONFIG, duas, duas.replace("abc", "8080")) is None                 # duas chaves port
    assert _r("muda a porta de 80 para 8080 em config.ini", INI, INI.replace("abc", "8080")) is None
    assert _r(CONFIG, INI.replace("abc", "8080"), INI.replace("abc", "8080")) is None   # já valia
    assert _r(CONFIG, "host = x\n", "host = x\nport = 8080\n") is None           # sem secção


# --------------------------------------------------------------------- registo do original

def _task(wd, pedido, tid="t1"):
    return SimpleNamespace(id=tid, request=pedido, working_directory=str(wd), context={}, steps=[])


def _checks(task, wd):
    return edit_checks(task, Path(wd))


def test_original_guardado_fora_do_workspace(tmp_path):
    wd, estado = tmp_path / "wd", tmp_path / "state"
    wd.mkdir()
    (wd / "config.ini").write_text(INI)
    t = _task(wd, CONFIG)
    reg = edit_targets_snapshot(t, wd, estado)
    assert sorted(p.name for p in wd.iterdir()) == ["config.ini"]
    e = reg["config.ini"]
    blob = Path(e["blob"])
    assert blob.is_relative_to(estado) and blob.read_text() == INI
    assert stat.S_IMODE(blob.stat().st_mode) == 0o600
    t.context["_edit_targets"] = reg
    (wd / "config.ini").write_text(INI.replace("abc", "8080"))
    checks, lim = _checks(t, wd)
    assert [c["ok"] for c in checks] == [True] and not lim


def test_sem_registo_nao_ha_veredicto(tmp_path):
    (tmp_path / "config.ini").write_text(INI.replace("abc", "8080"))
    t = _task(tmp_path, CONFIG)
    t.context["_edit_targets"] = None                            # retomada
    checks, lim = _checks(t, tmp_path)
    assert checks == [] and "sem registo do original" in lim[0]


@pytest.mark.parametrize("preparar, motivo", [
    (lambda wd: None, "ausente"),
    (lambda wd: ((wd / "real.ini").write_text(INI), (wd / "config.ini").symlink_to("real.ini")),
     "ligação simbólica"),
    (lambda wd: (wd / "config.ini").mkdir(), "não é um ficheiro regular"),
])
def test_original_ilegivel_nao_ha_veredicto(tmp_path, preparar, motivo):
    wd = tmp_path / "wd"
    wd.mkdir()
    preparar(wd)
    t = _task(wd, CONFIG)
    t.context["_edit_targets"] = edit_targets_snapshot(t, wd, tmp_path / "state")
    assert motivo in t.context["_edit_targets"]["config.ini"]["error"]
    checks, lim = _checks(t, wd)
    assert checks == [] and motivo in lim[0]


def test_registo_corrompido_nao_prova(tmp_path):
    wd = tmp_path / "wd"
    wd.mkdir()
    (wd / "config.ini").write_text(INI)
    t = _task(wd, CONFIG)
    t.context["_edit_targets"] = edit_targets_snapshot(t, wd, tmp_path / "state")
    blob = Path(t.context["_edit_targets"]["config.ini"]["blob"])
    blob.chmod(0o600)
    blob.write_text(INI.replace("abc", "1"))                     # «original» reescrito
    (wd / "config.ini").write_text(INI.replace("abc", "8080"))
    checks, lim = _checks(t, wd)
    assert checks == [] and "corrompido" in lim[0]


def test_registo_nao_e_reescrito(tmp_path):
    wd, estado = tmp_path / "wd", tmp_path / "state"
    wd.mkdir()
    (wd / "config.ini").write_text(INI)
    t = _task(wd, CONFIG)
    e = edit_targets_snapshot(t, wd, estado)["config.ini"]
    assert edit_targets_snapshot(t, wd, estado)["config.ini"]["sha"] == e["sha"]   # mesmo conteúdo
    Path(e["blob"]).chmod(0o600)
    Path(e["blob"]).write_text("outro")
    assert "outro conteúdo" in edit_targets_snapshot(t, wd, estado)["config.ini"]["error"]


@pytest.mark.parametrize("depois, ok, lim", [
    (lambda wd: (wd / "config.ini").unlink(), False, ""),                       # removido no fim
    (lambda wd: ((wd / "config.ini").unlink(), (wd / "x.ini").write_text(INI.replace("abc", "8080")),
                 (wd / "config.ini").symlink_to("x.ini")), None, "ligação simbólica"),
    (lambda wd: (wd / "config.ini").write_text(INI.replace("abc", "8080") + "x = 1\n"), False, ""),
    (lambda wd: ((wd / "config.ini").write_text(INI.replace("abc", "8080")),
                 (wd / "config.ini").chmod(0o755)), None, "permissões mudaram"),
    (lambda wd: ((wd / "sub").mkdir(), (wd / "sub" / "config.ini").write_text(INI.replace("abc", "8080"))),
     False, ""),                                                                # caminho errado
])
def test_estado_do_fim(tmp_path, depois, ok, lim):
    wd = tmp_path / "wd"
    wd.mkdir()
    (wd / "config.ini").write_text(INI)
    (wd / "config.ini").chmod(0o644)
    t = _task(wd, CONFIG)
    t.context["_edit_targets"] = edit_targets_snapshot(t, wd, tmp_path / "state")
    depois(wd)
    checks, limitacoes = _checks(t, wd)
    if ok is None:
        assert checks == [] and lim in limitacoes[0], limitacoes
    else:
        assert [c["ok"] for c in checks] == [ok], (checks, limitacoes)


# --------------------------------------------------------------------- runtime (três rotas)

class TestRuntime(_RuntimeBase):
    def _edicao(self, pedido, alvo, original, novo, esperado, caminho=None):
        acoes = [{"thought": "l", "tool": "read_file", "args": {"path": alvo}}]
        if novo is not None:
            acoes.append(escreve(caminho or alvo, novo))
        acoes.append(fim("Feito."))
        return self.caso(pedido, acoes, esperado, ficheiros={alvo: original})

    def test_payload_certo_conclui(self):
        for t in self._edicao(PAYLOAD, "app.py", APP, APP.replace("nmae", "name"), TaskState.COMPLETED):
            assert any(c["check"] == "editado:app.py" and c["ok"] for c in t.validation["checks"])

    def test_payload_errado_falha(self):
        self._edicao(PAYLOAD, "app.py", APP, APP.replace("nmae", "nome"), TaskState.FAILED)

    def test_payload_sem_edicao_falha(self):
        self._edicao(PAYLOAD, "app.py", APP, None, TaskState.FAILED)

    def test_payload_noutro_caminho_falha(self):
        self._edicao(PAYLOAD, "app.py", APP, APP.replace("nmae", "name"), TaskState.FAILED, caminho="app2.py")

    def test_payload_com_colateral_nao_conclui(self):
        self._edicao(PAYLOAD, "app.py", APP, APP.replace("nmae", "name").replace("3", "4"), TaskState.INCOMPLETE)

    def test_config_certo_conclui(self):
        for t in self._edicao(CONFIG, "config.ini", INI, INI.replace("abc", "8080"), TaskState.COMPLETED):
            criterios = [r["criterion"] for r in t.context["verification"]["results"].values()]
            assert not any(c.startswith("estado real observado") for c in criterios), criterios

    def test_config_errado_falha(self):
        self._edicao(CONFIG, "config.ini", INI, INI.replace("abc", "8081"), TaskState.FAILED)

    def test_config_so_no_comentario_falha(self):
        self._edicao(CONFIG, "config.ini", INI, INI + "; port = 8080\n", TaskState.FAILED)

    def test_config_com_colateral_proibido_falha(self):
        self._edicao(CONFIG, "config.ini", INI,
                     INI.replace("abc", "8080").replace("0.0.0.0", "127.0.0.1"), TaskState.FAILED)

    def test_config_noutro_caminho_falha(self):
        self._edicao(CONFIG, "config.ini", INI, INI.replace("abc", "8080"), TaskState.FAILED,
                     caminho="sub/config.ini")

    def test_nome_unicode_conclui(self):
        pedido = "muda a porta para 8080 em configuração.ini"
        self._edicao(pedido, "configuração.ini", INI, INI.replace("abc", "8080"), TaskState.COMPLETED)

    def test_edicao_com_outra_obrigacao_nao_conclui(self):
        pedido = "verifica se o serviço nginx está ativo e muda a porta para 8080 em config.ini"
        self._edicao(pedido, "config.ini", INI, INI.replace("abc", "8080"), TaskState.INCOMPLETE)

    def test_valor_anterior_diferente_nao_conclui(self):
        pedido = "muda a porta de 80 para 8080 em config.ini"
        self._edicao(pedido, "config.ini", INI, INI.replace("abc", "8080"), TaskState.INCOMPLETE)


def test_chave_noutra_seccao_nao_e_a_pedida():
    movida = "[server]\nhost = 0.0.0.0\n[outra]\nport = 8080\n"
    assert _r("muda a porta para 8080 em config.ini", INI, movida) is False
    assert _r(CONFIG, INI, movida) is False


class TestRuntimeProfundidade(_RuntimeBase):
    def test_profundidade_alta_aceita_o_recalculo_do_original(self):
        # HIGH exige caminho independente: o check recalcula o esperado a partir
        # do original, como a conversão. O planeador reescreve `planning` ao
        # replanear, por isso a profundidade pede-se aqui ao verificador.
        from agent.verification import verify_criterion
        for f in list(self.wd.iterdir()):
            f.unlink()
        (self.wd / "config.ini").write_text(INI)
        t = self._t(CONFIG, [escreve("config.ini", INI.replace("abc", "8080")), fim("Feito.")])
        crit = "edição pedida em config.ini verificada contra o original"
        ev = next(r for r in t.context["verification"]["results"].values() if r["criterion"] == crit)["evidence"]
        v = verify_criterion(t, crit, ev, depth="HIGH")
        self.assertEqual("VERIFIED", v["status"], v)
        self.assertIn("1 raiz", v["reason"])
        # a mesma evidência não serve a um critério de edição que o pedido não declara
        outro = "edição pedida em outro.ini verificada contra o original"
        alheia = [dict(e, origin=e["origin"].replace("config.ini", "outro.ini")) for e in ev]
        self.assertNotEqual("VERIFIED", verify_criterion(t, outro, alheia, depth="HIGH")["status"])

    def test_retomada_sem_registo_nao_conclui(self):
        from agent.contracts import Step, StepStatus, Task
        from agent.runtime import AgentRuntime
        from agent.config import AgentConfig
        for f in list(self.wd.iterdir()):
            f.unlink()
        (self.wd / "config.ini").write_text(INI.replace("abc", "8080"))
        cfg = AgentConfig(state_root=Path(self._tmp.name) / "state")
        cfg.mcp_enabled = False
        cfg.rag_enabled = False
        cfg = cfg.ensure()
        seq = [fim("Feito.")]
        rt_mod.make_plan = lambda llm, request, context: ["passo"]
        rt_mod.next_action = lambda *a, **k: seq.pop(0) if seq else fim("fim")
        runtime = AgentRuntime(cfg, lambda step, decision: True)
        runtime.progress = lambda *a, **k: None
        feito = Step(n=1, description="escreve", tool="write_file",
                     args={"path": "config.ini", "content": INI.replace("abc", "8080")},
                     status=StepStatus.DONE, ok=True)
        t = runtime.run(Task(request=CONFIG, working_directory=str(self.wd), steps=[feito]))
        self.assertIsNone(t.context.get("_edit_targets"))
        self.assertNotEqual(TaskState.COMPLETED, t.status)


# --------------------------------------------------------------------- leitura e custo

def test_ficheiro_a_mudar_durante_a_leitura_nao_ha_veredicto(tmp_path, monkeypatch):
    import agent.validation as val
    wd = tmp_path / "wd"
    wd.mkdir()
    (wd / "config.ini").write_text(INI)
    t = _task(wd, CONFIG)
    t.context["_edit_targets"] = edit_targets_snapshot(t, wd, tmp_path / "state")
    (wd / "config.ini").write_text(INI.replace("abc", "8080"))
    real = os.fstat
    alvo = (wd / "config.ini").stat().st_ino
    chamadas = []

    def fstat(fd):                                   # 2.ª chamada no alvo: outro processo escreveu
        st = real(fd)
        if st.st_ino != alvo:
            return st
        chamadas.append(1)
        if len(chamadas) % 2 == 0:
            return os.stat_result((*st[:6], st[6] + 1, *st[7:]))
        return st
    monkeypatch.setattr(val.os, "fstat", fstat)
    checks, lim = _checks(t, wd)
    assert checks == [] and "a mudar durante a leitura" in lim[0], (checks, lim)


def test_ficheiro_substituido_por_outro_inode_julga_se_pelo_conteudo(tmp_path):
    # `write_file` escreve num temporário e faz os.replace: o inode muda sempre.
    # A identidade do fim não decide; o conteúdo e o modo no caminho pedido sim.
    wd = tmp_path / "wd"
    wd.mkdir()
    (wd / "config.ini").write_text(INI)
    (wd / "config.ini").chmod(0o644)
    t = _task(wd, CONFIG)
    t.context["_edit_targets"] = edit_targets_snapshot(t, wd, tmp_path / "state")
    for novo, ok in [(INI.replace("abc", "8080"), True), (INI.replace("abc", "9090"), False)]:
        tmp = wd / ".novo"
        tmp.write_text(novo)
        tmp.chmod(0o644)
        os.replace(tmp, wd / "config.ini")
        checks, lim = _checks(t, wd)
        assert [c["ok"] for c in checks] == [ok], (checks, lim)


@pytest.mark.parametrize("unidade", [" ", "a ", "'a", "a.", "a/", "a-", "á", "o a em ", "muda a ", "de 'a' "])
def test_interpretacao_linear_ate_ao_tecto(unidade):
    """Invariante de 2026-10-13: regex sobre o pedido lineares até 8 KB."""
    import time

    def mede(n):
        texto = (unidade * (n // len(unidade) + 1))[:n] + " muda a porta para 8080 em config.ini"
        t0 = time.perf_counter()
        edit_obligations(texto)
        return time.perf_counter() - t0
    mede(1_000)
    assert mede(8_000) < 20 * mede(1_000) + 0.05


# --------------------------------------------------------------------- regressões (verifier/sec-review 2026-10-16)

@pytest.mark.parametrize("pedido", [
    # o enquadramento engolia verbos e objectos: só a edição era verificada
    "corrige o bug e adiciona testes em app.py: o campo 'nmae' deve ser 'name'",
    "edita o ficheiro e remove comentários em config.ini: muda a porta para 8080",
    "fix and test the code in app.py: replace 'nmae' with 'name'",
    "o campo 'nmae' deve ser 'name' em app.py: corrige o resto em app.py:",
    "atualiza o host com localhost em config.ini: muda a porta para 8080",
    "muda também o import em app.py: o campo 'nmae' deve ser 'name'",
    "fix the tests too in app.py: replace 'nmae' with 'name'",
    # o enquadramento só vale à cabeça: a meio é outra oração
    "muda 'nmae' para 'name' e atualiza o código em app.py:",
])
def test_enquadramento_nao_engole_obrigacoes(pedido):
    assert edit_obligations(pedido) == []


@pytest.mark.parametrize("pedido", [
    "fix the code in app.py: replace 'nmae' with 'name'",
    "corrige o código em app.py: o campo 'nmae' deve ser 'name'",
    "edita o ficheiro em config.ini: muda a porta para 8080",
])
def test_enquadramento_fechado_continua_aceite(pedido):
    assert len(edit_obligations(pedido)) == 1


def test_nfd_a_palavra_inclui_as_marcas_combinantes():
    import unicodedata
    nfd = lambda s: unicodedata.normalize("NFD", s)
    pedido = "muda 'cafe' para 'cha' em menu.txt"
    assert _r(pedido, nfd("item: café\n"), nfd("item: chá\n")) is None       # «cafe» não existia
    assert _r(pedido, nfd("item: café\n"), nfd("item: café\n")) is None
    # a marca antes do valor: «énmae» não tem a palavra «nmae»
    assert _r(PAYLOAD, nfd('x = "énmae"\n'), nfd('x = "éname"\n')) is None


@pytest.mark.parametrize("antes, depois", [
    # chave indentada a seguir ao cabeçalho é chave para o configparser: 2 «port»
    ("[server]\n\thost = a\n\tport = 80\n[client]\nport = 9000\n",
     "[server]\n\thost = a\n\tport = 8080\n[client]\nport = 9000\n"),
    ("[server]\n\thost = a\n\tport = 80\n[client]\nport = 9000\n",
     "[server]\n\thost = a\n\tport = 80\n[client]\nport = 8080\n"),
    # valor em várias linhas: o efectivo seria «8080\n81»
    ("[s]\nport = 80\n  81\nhost = x\n", "[s]\nport = 8080\n  81\nhost = x\n"),
    # \f: para o configparser não há chave port (fica no valor de x)
    ("[s]\nx = a\fport = 80\n", "[s]\nx = a\fport = 8080\n"),
    # interpolação e comentário em linha no valor anterior
    ("[s]\np = 80\nport = %(p)s\n", "[s]\np = 8080\nport = %(p)s\n"),
    ("[s]\nport = 80 ; old\n", "[s]\nport = 8080\n"),
    # a linha da chave mudou de sítio
    ("[s]\nhost = x\nport = 80\n", "[s]\nport = 8080\nhost = x\n"),
])
def test_ini_que_o_configparser_le_de_outra_forma_nao_decide(antes, depois):
    assert _r("muda a porta para 8080 em config.ini", antes, depois) is None
    assert _r("muda a porta para 8080 em config.ini sem mexer no resto", antes, depois) is None


def test_cabecalho_com_comentario_e_uma_seccao():
    antes = "[a]\nx = 1\n[b] ; main\nport = 80\n"
    movida = "[a]\nport = 8080\nx = 1\n[b] ; main\n"
    assert _r("muda a porta para 8080 em config.ini sem mexer no resto", antes, movida) is False
    assert _r("muda a porta para 8080 em config.ini", antes, antes.replace("80\n", "8080\n")) is True


def test_caixa_da_chave_nao_a_faz_desaparecer():
    assert _r("muda a porta para 8080 em config.ini", "[s]\nPort = 80\n", "[s]\nport = 8080\n") is True


def test_alinhamento_com_tecto(tmp_path):
    import time
    # o pior caso do sec-review: linhas em branco nos dois lados (sem tecto, ~15 s)
    antes = "".join("\n" if k % 5 == 0 else f"l{k} = {k}\n" for k in range(500)) + 'x = "nmae"\n'
    depois = 'x = "name"\n' + "\n" * 20_000
    t0 = time.perf_counter()
    assert _r(PAYLOAD, antes, depois) is None
    assert time.perf_counter() - t0 < 2


def test_hard_link_nao_e_copiado(tmp_path):
    wd = tmp_path / "wd"
    wd.mkdir()
    (tmp_path / "fora.ini").write_text(INI)
    os.link(tmp_path / "fora.ini", wd / "config.ini")
    t = _task(wd, CONFIG)
    reg = edit_targets_snapshot(t, wd, tmp_path / "state")
    assert "hard link" in reg["config.ini"]["error"] and not (tmp_path / "state").exists()


def test_credential_store_nao_e_copiada(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    wd = tmp_path / ".aws"
    wd.mkdir()
    (wd / "config.ini").write_text(INI)
    t = _task(wd, CONFIG)
    reg = edit_targets_snapshot(t, wd, tmp_path / "state")
    assert "credential store" in reg["config.ini"]["error"] and not (tmp_path / "state").exists()


def test_blob_trocado_por_fifo_nao_bloqueia(tmp_path):
    wd = tmp_path / "wd"
    wd.mkdir()
    (wd / "config.ini").write_text(INI)
    t = _task(wd, CONFIG)
    t.context["_edit_targets"] = edit_targets_snapshot(t, wd, tmp_path / "state")
    blob = Path(t.context["_edit_targets"]["config.ini"]["blob"])
    assert stat.S_IMODE(blob.parent.stat().st_mode) == 0o700
    blob.unlink()
    os.mkfifo(blob)
    (wd / "config.ini").write_text(INI.replace("abc", "8080"))
    checks, lim = _checks(t, wd)
    assert checks == [] and "corrompido" in lim[0]


class TestRuntimeEnquadramento(_RuntimeBase):
    def test_obrigacao_no_enquadramento_nao_conclui(self):
        pedido = "corrige o bug e adiciona testes em app.py: o campo 'nmae' deve ser 'name'"
        acoes = [{"thought": "l", "tool": "read_file", "args": {"path": "app.py"}},
                 escreve("app.py", APP.replace("nmae", "name")), fim("Feito.")]
        self.caso(pedido, acoes, TaskState.INCOMPLETE, ficheiros={"app.py": APP})


def test_registo_dos_originais_e_estado_protegido():
    from agent.config import AgentConfig
    from agent.tools import _protected_state_dirs
    assert (AgentConfig().state_root / "edit-snapshots").resolve() in _protected_state_dirs()

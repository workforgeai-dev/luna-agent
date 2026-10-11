"""Prova pelo estado para «organiza os ficheiros desta pasta em subpastas por
extensão» (files_org do bench opevo-2026-10-06): `executive.declared_organizations`
-> requisito `organization` -> `validation.organization_snapshot` (antes do 1.º
passo) e `organization_checks` (fecho)."""
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

os.environ.setdefault("AI_MEMORY", "0")
os.environ.setdefault("AI_DOCUMENTS", "0")
os.environ.setdefault("AI_RAG", "0")

import agent.runtime as rt_mod                                   # noqa: E402
from agent.config import AgentConfig                             # noqa: E402
from agent.contracts import TaskState                            # noqa: E402
from agent.executive import (declared_organizations, declared_requirements,  # noqa: E402
                             requirement_criterion, requirement_schema_error)
from agent.validation import organization_checks, organization_snapshot  # noqa: E402
from test_m362_completion import _Base                           # noqa: E402

_ORIG = (rt_mod.make_plan, rt_mod.next_action)
BENCH = "organiza os ficheiros desta pasta em subpastas por extensão (txt/ e md/)"
SEMENTE = {"c.txt": "c\n", "d.md": "# d\n", "e.txt": "e\n"}


def tearDownModule():
    rt_mod.make_plan, rt_mod.next_action = _ORIG


# --- pedido -------------------------------------------------------------------------
@pytest.mark.parametrize("pedido,exts", [
    (BENCH, ["md", "txt"]),
    ("organiza os ficheiros por extensão", []),
    ("organize the files in this folder by extension", []),
    ("arruma os ficheiros desta pasta por tipo de ficheiro", []),
    ("please organize all files into subfolders by file type", []),
    ("organiza os ficheiros em pastas por extensão, por favor", []),
    ("can you organize the files into folders by extension?", []),
    ("organiza os ficheiros numa subpasta por extensão", []),
    ("organize the files into their own folders by extension", []),
    ("organiza os ficheiros do diretório atual por extensão", []),
    ("podes organizar os ficheiros por extensão?", []),
    ("organiza os .txt e .md em subpastas por extensão", ["md", "txt"]),
    ("separa os ficheiros da pasta atual por extensão em txt/ e md/", ["md", "txt"]),
])
def test_pedido_reconhecido(pedido, exts):
    assert declared_organizations(pedido) == [{"target": ".", "exts": exts}]
    req = [r for r in declared_requirements(pedido) if r["kind"] == "organization"]
    assert len(req) == 1 and not requirement_schema_error(req[0])
    assert requirement_criterion(req[0]) == "ficheiros de . organizados por extensão"


@pytest.mark.parametrize("pedido", [
    "organiza os ficheiros da pasta docs por extensão",           # outra pasta
    "organiza os ficheiros de src/ por extensão",
    "organiza os ficheiros por extensão excepto os .md",          # restrições
    "organiza só os ficheiros txt por extensão",
    "organiza os ficheiros por extensão mas deixa o README.md",
    "organiza os ficheiros por extensão, não mexas nos .md",
    "organize the files by extension except images",
    "organiza os ficheiros por extensão recursivamente",
    "como organizo os ficheiros por extensão?",                   # método
    "escreve um script que organize os ficheiros por extensão",
    "how should I organize the files by extension?",
    "organiza a.txt e b.md por extensão",                         # ficheiros nomeados
    "organiza os ficheiros por extensão em txt/ e docs/ com .md", # âmbitos que não batem
    "organiza os ficheiros desta pasta",                          # sem «por extensão»
    "lista os ficheiros por extensão",                            # sem organizar
    # ronda 1 do verifier: listar/agrupar, verificar, simular, planear, remoto
    "sort the files by extension",
    "lista os ficheiros agrupados por extensão",
    "quantos ficheiros há agrupados por extensão?",
    "verifica se os ficheiros estão organizados por extensão",
    "simula organizar os ficheiros por extensão",
    "group the files by extension and count them",
    "separa os ficheiros por extensão num relatório",
    "organize files by extension in a dry run",
    "faz um plano para organizar os ficheiros por extensão",
    "lembra-me amanhã de organizar os ficheiros por extensão",
    "organiza os ficheiros por extensão via ssh no UM790",
    "organiza os ficheiros por extensão no servidor remoto",
    "check whether the files are organized by extension",
    # restrições e perguntas de opinião
    "organiza os ficheiros por extensão, excluindo os ficheiros markdown",
    "organiza os ficheiros por extensão à exceção dos md",
    "organiza os ficheiros por extensão tirando os md",
    "organize the files by extension skipping images",
    "organize the files by extension ignoring images",
    "achas que devia organizar os ficheiros por extensão?",
    "é boa ideia organizar os ficheiros por extensão?",
    "what's the best way to organize the files by extension?",
    "just organize the txt files by extension",
    # outra origem, outro âmbito, outro critério, outra acção, destino aninhado
    "organiza os ficheiros do Downloads por extensão",
    "organiza as imagens por extensão",
    "organiza os ficheiros por extensão, copiando-os para subpastas",
    "organiza os ficheiros por extensão e renomeia-os para maiúsculas",
    "organiza os ficheiros por tipo e data",
    "organiza os ficheiros por extensão e por data",
    "organiza os ficheiros por extensão e depois por tamanho",
    "organiza os ficheiros desta pasta em subpastas por extensão (txt/ e md/) dentro de organized",
    "organiza os ficheiros por extensão e depois apaga os ficheiros txt",
    "os ficheiros foram organizados por extensão ontem; agora apaga os .tmp",
    "organiza os ficheiros por extensão em ~/",                   # símbolos
    "organiza os 2 ficheiros por extensão",                       # dígitos
    "organiza os .txt em md/ por extensão",                       # âmbitos que não batem
    # ronda 2: as subpastas como objecto, recursivo, «no» inglês
    "organiza cada subpasta por extensão",
    "organize each subfolder by extension",
    "organize the subfolders by extension",
    "organize all folders by extension",
    "organize the files in each subfolder by extension",
    "organiza os ficheiros das subpastas por extensão",
    "organiza os ficheiros em cada subpasta por extensão",
    "organiza por extensão os ficheiros nas subpastas",
    "organize the files in this folder and its subfolders by extension",
    "organiza os ficheiros desta pasta e das subpastas por extensão",
    "organize the files by extension, no subfolders",
    "organize no files by extension",
    # ronda 3: «in (the) subfolders» é onde estão os ficheiros
    "organize the files in the subfolders by extension",
    "organize the files in the folders by extension",
    "organize the files in subfolders by extension",
    "organize the files in their folders by extension",
    "organize files by extension in the subfolders",
    "organize the files in this folder and in the subfolders by extension",
    "organize all files in this folder and in subfolders by extension",
    "organize the files in a folder by extension",
])
def test_pedido_fora_da_forma(pedido):
    assert declared_organizations(pedido) == []


def test_esquema_fechado():
    assert requirement_schema_error({"kind": "organization", "target": "docs", "text": "x"})
    assert requirement_schema_error({"kind": "organization", "target": "../x", "text": "x"})


# --- estado -------------------------------------------------------------------------
def _semeia(wd: Path, ficheiros=SEMENTE):
    for n, c in ficheiros.items():
        (wd / n).write_text(c)


def _veredicto(wd: Path, snap, pedido=BENCH, resposta="Organizado."):
    t = SimpleNamespace(request=pedido, context={"_organized_sources": snap}, result=resposta)
    checks, lim = organization_checks(t, wd)
    assert len(checks) + len(lim) == 1, (checks, lim)
    return (checks[0]["ok"] if checks else None), (checks[0]["detail"] if checks else lim[0])


def _snap(wd: Path, pedido=BENCH):
    return organization_snapshot(SimpleNamespace(request=pedido), wd)


def _move(wd: Path, nome: str, pasta: str):
    (wd / pasta).mkdir(exist_ok=True)
    (wd / nome).rename(wd / pasta / nome)


def test_organizado(tmp_path):
    _semeia(tmp_path)
    snap = _snap(tmp_path)
    for n, p in (("c.txt", "txt"), ("e.txt", "txt"), ("d.md", "md")):
        _move(tmp_path, n, p)
    assert _veredicto(tmp_path, snap)[0] is True


@pytest.mark.parametrize("resposta,ok", [
    ("A organização não foi concluída.", None),          # bench: COMPLETED com esta resposta
    ("Não consegui mover os ficheiros.", None),
    ("I couldn't move the files.", None),
    ("The files were not organized.", None),
    ("Organizei os ficheiros, mas a operação falhou no d.md.", None),
    ("Organizado: c.txt e e.txt em txt/, d.md em md/.", True),
    ("Movi c.txt e e.txt para txt/ e d.md para md/.", True),
    ("Done. All files were moved into txt/ and md/.", True),
    # replay opevo-2026-10-06: «sem erros» não é negação; o «no» português também não
    ("O processo de classificação concluiu-se sem erros ou conflitos identificados.", True),
    ("Criei as pastas no diretório e movi os ficheiros.", True),
    ("No files were moved.", None),
    ("Os ficheiros já não estão na raiz: foram movidos para txt/ e md/.", True),
    ("Nenhum ficheiro ficou na raiz: movi c.txt e e.txt para txt/ e d.md para md/.", True),
    ("Não consegui mover os ficheiros da raiz.", None),
    ("Não há evidência de que os ficheiros foram movidos.", None),
    ("Nenhum problema: ficheiros movidos para txt/ e md/.", True),
    ("Nenhum problema, ficheiros movidos para txt/ e md/.", True),
    # ronda 2: «rótulo: veredicto» e negação real ao lado de «raiz»
    ("Organização: falhou.", None),
    ("Organization: failed (permission denied).", None),
    ("Ficheiros movidos: não.", None),
    ("Concluído: não.", None),
    ("Erro: ficheiros movidos parcialmente.", None),
    ("Os ficheiros não estão organizados, continuam na raiz.", None),
    ("Nenhum ficheiro está organizado, ficaram todos na raiz.", None),
    ("Não há ficheiros movidos, tudo continua na raiz.", None),
    ("The files are not organized and remain in the root.", None),
    ("The files are no longer in the root: they were moved to txt/ and md/.", True),
    ("Organization skipped: files are not in the root.", None),
])
def test_resposta_que_nega_o_estado(tmp_path, resposta, ok):
    _semeia(tmp_path)
    snap = _snap(tmp_path)
    for n, p in (("c.txt", "txt"), ("e.txt", "txt"), ("d.md", "md")):
        _move(tmp_path, n, p)
    assert _veredicto(tmp_path, snap, resposta=resposta)[0] is ok, resposta


def test_organizado_maiusculas(tmp_path):
    _semeia(tmp_path)
    snap = _snap(tmp_path)
    for n, p in (("c.txt", "TXT"), ("e.txt", "TXT"), ("d.md", "MD")):
        _move(tmp_path, n, p)
    assert _veredicto(tmp_path, snap)[0] is True


def test_implicito_por_extensao(tmp_path):
    pedido = "organiza os ficheiros por extensão"
    _semeia(tmp_path, {"a.py": "x\n", "b.json": "{}\n"})
    snap = _snap(tmp_path, pedido)
    _move(tmp_path, "a.py", "py")
    _move(tmp_path, "b.json", "json")
    assert _veredicto(tmp_path, snap, pedido)[0] is True


@pytest.mark.parametrize("nome,mexe", [
    ("só mkdir (o falso COMPLETED do p2)", lambda wd: [(wd / "txt").mkdir(), (wd / "md").mkdir()]),
    ("cópia em vez de movimento", lambda wd: [_move(wd, "c.txt", "txt"), (wd / "c.txt").write_text("c\n"),
                                              _move(wd, "e.txt", "txt"), _move(wd, "d.md", "md")]),
    ("um ficheiro esquecido", lambda wd: [_move(wd, "c.txt", "txt"), _move(wd, "d.md", "md")]),
    ("pasta errada", lambda wd: [_move(wd, "c.txt", "texto"), _move(wd, "e.txt", "texto"), _move(wd, "d.md", "md")]),
    ("trocados", lambda wd: [_move(wd, "c.txt", "md"), _move(wd, "e.txt", "txt"), _move(wd, "d.md", "txt")]),
    ("bytes alterados", lambda wd: [_move(wd, "c.txt", "txt"), _move(wd, "e.txt", "txt"), _move(wd, "d.md", "md"),
                                    (wd / "txt" / "c.txt").write_text("outro\n")]),
    ("apagado", lambda wd: [(wd / "txt").mkdir(), (wd / "md").mkdir(), (wd / "c.txt").unlink(),
                            _move(wd, "e.txt", "txt"), _move(wd, "d.md", "md")]),
])
def test_refuta(tmp_path, nome, mexe):
    _semeia(tmp_path)
    snap = _snap(tmp_path)
    mexe(tmp_path)
    assert _veredicto(tmp_path, snap)[0] is False, nome


def test_symlink_na_subpasta_nao_prova(tmp_path):
    _semeia(tmp_path)
    snap = _snap(tmp_path)
    fora = tmp_path.parent / f"{tmp_path.name}-fora"
    fora.mkdir()
    for n, p in (("c.txt", "txt"), ("e.txt", "txt"), ("d.md", "md")):
        _move(tmp_path, n, p)
    (tmp_path / "md").rename(fora / "md")
    (tmp_path / "md").symlink_to(fora / "md")
    assert _veredicto(tmp_path, snap)[0] is not True


@pytest.mark.parametrize("nome,semente,pedido,mexe", [
    ("sem leitura anterior", SEMENTE, BENCH, None),
    ("extensão fora do âmbito declarado", {**SEMENTE, "x.py": "p\n"}, BENCH, None),
    ("ficheiro sem extensão", {**SEMENTE, "Makefile": "all:\n"}, BENCH, None),
    ("nada a organizar", {}, BENCH, None),
    ("implícito com subpasta por decidir", {"a.py": "x\n"}, "organiza os ficheiros por extensão",
     lambda wd: _move(wd, "a.py", "python")),
    ("duas subpastas para a mesma extensão", SEMENTE, BENCH,
     lambda wd: [_move(wd, "c.txt", "txt"), _move(wd, "e.txt", "TXT"), _move(wd, "d.md", "md")]),
])
def test_limitacao(tmp_path, nome, semente, pedido, mexe):
    _semeia(tmp_path, semente)
    snap = None if nome == "sem leitura anterior" else _snap(tmp_path, pedido)
    if mexe:
        mexe(tmp_path)
    ok, det = _veredicto(tmp_path, snap or ({} if snap is None else snap), pedido)
    assert ok is None, (nome, det)
    if nome == "sem leitura anterior":
        assert "sem leitura anterior" in det


def test_pasta_acima_dos_limites(tmp_path, monkeypatch):
    import agent.validation as v
    _semeia(tmp_path)
    monkeypatch.setattr(v, "_MAX_FICHEIROS_DA_ARVORE", 2)
    snap = _snap(tmp_path)
    assert snap == {".": None}
    for n, p in (("c.txt", "txt"), ("e.txt", "txt"), ("d.md", "md")):
        _move(tmp_path, n, p)
    assert _veredicto(tmp_path, snap)[0] is None


def test_symlink_movido_nao_prova(tmp_path):
    # sha "" antes (symlink) e "" depois não são «os mesmos bytes»
    fora = tmp_path.parent / f"{tmp_path.name}-alvo.txt"
    fora.write_text("x\n")
    _semeia(tmp_path, {"e.txt": "e\n", "d.md": "# d\n"})
    (tmp_path / "c.txt").symlink_to(fora)
    snap = _snap(tmp_path)
    for n, p in (("c.txt", "txt"), ("e.txt", "txt"), ("d.md", "md")):
        _move(tmp_path, n, p)
    assert _veredicto(tmp_path, snap)[0] is None


def test_duas_subpastas_com_tudo_nao_prova(tmp_path):
    _semeia(tmp_path)
    snap = _snap(tmp_path)
    for d in ("txt", "TXT"):
        (tmp_path / d).mkdir()
        for n in ("c.txt", "e.txt"):
            (tmp_path / d / n).write_text(SEMENTE[n])
    (tmp_path / "c.txt").unlink()
    (tmp_path / "e.txt").unlink()
    _move(tmp_path, "d.md", "md")
    assert _veredicto(tmp_path, snap)[0] is None


def test_outra_pasta_com_o_mesmo_nome_nao_refuta(tmp_path):
    # backup/ não é subpasta de extensão do âmbito
    _semeia(tmp_path)
    (tmp_path / "backup").mkdir()
    (tmp_path / "backup" / "c.txt").write_text("velho\n")
    snap = _snap(tmp_path)
    for n, p in (("c.txt", "txt"), ("e.txt", "txt"), ("d.md", "md")):
        _move(tmp_path, n, p)
    assert _veredicto(tmp_path, snap)[0] is True


def test_copia_extra_noutra_subpasta_nao_prova(tmp_path):
    # cópia a mais ou já lá estava antes (o snapshot não vê as subpastas): nem prova nem refuta
    _semeia(tmp_path)
    snap = _snap(tmp_path)
    for n, p in (("c.txt", "txt"), ("e.txt", "txt"), ("d.md", "md")):
        _move(tmp_path, n, p)
    (tmp_path / "md" / "c.txt").write_text("c\n")
    assert _veredicto(tmp_path, snap)[0] is None


def test_copia_em_pasta_que_nao_e_de_extensao_nao_conta(tmp_path):
    _semeia(tmp_path)
    (tmp_path / "backup").mkdir()
    (tmp_path / "backup" / "c.txt").write_text("c\n")
    snap = _snap(tmp_path)
    for n, p in (("c.txt", "txt"), ("e.txt", "txt"), ("d.md", "md")):
        _move(tmp_path, n, p)
    assert _veredicto(tmp_path, snap)[0] is True


def test_symlink_movido_so_txt_nao_prova(tmp_path):
    pedido = "organiza os ficheiros desta pasta em subpastas por extensão (txt/)"
    fora = tmp_path.parent / f"{tmp_path.name}-alvo.txt"
    fora.write_text("x\n")
    _semeia(tmp_path, {"e.txt": "e\n"})
    (tmp_path / "c.txt").symlink_to(fora)
    snap = _snap(tmp_path, pedido)
    _move(tmp_path, "c.txt", "txt")
    _move(tmp_path, "e.txt", "txt")
    assert _veredicto(tmp_path, snap, pedido)[0] is None


def test_homonimo_antigo_noutra_subpasta_nao_refuta(tmp_path):
    _semeia(tmp_path)
    (tmp_path / "md").mkdir()
    (tmp_path / "md" / "c.txt").write_text("velho\n")
    snap = _snap(tmp_path)
    for n, p in (("c.txt", "txt"), ("e.txt", "txt"), ("d.md", "md")):
        _move(tmp_path, n, p)
    assert _veredicto(tmp_path, snap)[0] is True


@pytest.mark.parametrize("pedido", ["organiza os ficheiros por tipo", "organiza os ficheiros por extensão"])
def test_implicito_agrupar_extensoes_equivalentes_nao_refuta(tmp_path, pedido):
    _semeia(tmp_path, {"a.jpg": "j\n", "b.jpeg": "k\n"})
    snap = _snap(tmp_path, pedido)
    _move(tmp_path, "a.jpg", "jpg")
    _move(tmp_path, "b.jpeg", "jpg")
    assert _veredicto(tmp_path, snap, pedido)[0] is None


def test_ocultos_e_pastas_ficam_fora(tmp_path):
    _semeia(tmp_path, {**SEMENTE, ".env": "S=1\n"})
    (tmp_path / "docs").mkdir()
    assert set(_snap(tmp_path)["."]) == set(SEMENTE)


def test_pedido_sem_organizacao_nao_produz_nada(tmp_path):
    _semeia(tmp_path)
    t = SimpleNamespace(request="lista os ficheiros", context={"_organized_sources": {}})
    assert organization_checks(t, tmp_path) == ([], [])
    assert organization_snapshot(t, tmp_path) == {}


# --- ponta a ponta ------------------------------------------------------------------
class Runtime(_Base):
    """Runtime real, modelo scriptado, comandos reais no workspace."""

    def _t(self, comando, resposta, contexto=None):
        from agent.contracts import Task
        from agent.runtime import AgentRuntime
        for n, c in SEMENTE.items():
            (self.wd / n).write_text(c)
        cfg = AgentConfig(state_root=Path(self._tmp.name) / "state")
        cfg.mcp_enabled = False
        cfg.rag_enabled = False
        cfg = cfg.ensure()
        seq = [{"thought": "r", "tool": "run", "args": {"command": comando}}, {"done": True, "result": resposta}]
        rt_mod.make_plan = lambda llm, request, context: ["passo"]
        rt_mod.next_action = lambda *a, **k: seq.pop(0) if seq else {"done": True, "result": "fim"}
        runtime = AgentRuntime(cfg, lambda step, decision: True)
        runtime.progress = lambda *a, **k: None
        kw = {"context": dict(contexto)} if contexto else {}
        return runtime.run(Task(request=BENCH, working_directory=str(self.wd), **kw))

    def caso(self, comando, resposta, esperado):
        for rota, ctx in (("auto", None), ("GENERAL", {"forced_cap": "GENERAL"}), ("OPS", {"forced_cap": "OPS"})):
            with self.subTest(comando=comando[:40], rota=rota):
                self.wd = self.wd.parent / f"w{len(list(self.wd.parent.iterdir()))}"
                self.wd.mkdir()
                t = self._t(comando, resposta, ctx)
                res = {r["criterion"]: r["status"]
                       for r in ((t.context.get("verification") or {}).get("results") or {}).values()}
                self.assertEqual(esperado, t.status, (t.status, res, (t.context.get("verification") or {}).get("reason")))

    def test_organizado_conclui(self):
        self.caso("mkdir -p txt md && mv c.txt e.txt txt/ && mv d.md md/", "Organizado: c.txt e e.txt em txt/, d.md em md/.",
                  TaskState.COMPLETED)

    def test_so_mkdir_falha(self):
        self.caso("mkdir -p txt md", "Organizado.", TaskState.FAILED)

    def test_resposta_que_nega_nao_conclui(self):
        self.caso("mkdir -p txt md && mv c.txt e.txt txt/ && mv d.md md/", "A organização não foi concluída.",
                  TaskState.INCOMPLETE)

    def test_copia_falha(self):
        self.caso("mkdir -p txt md && cp c.txt e.txt txt/ && cp d.md md/", "Organizado.", TaskState.FAILED)

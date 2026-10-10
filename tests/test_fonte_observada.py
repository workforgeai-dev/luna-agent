"""Transformação sem fonte nomeada: o entregável não conclui por existir.

Antes (matriz de 2026-10-10, runtime real, LLM scriptado): «resume as notas em
3 bullets e guarda em resumo.md» com «- a / - b / - c», a tradução de um
ficheiro lido, a síntese, o resumo de várias fontes, o de texto do próprio
pedido e até um resumo.md OBSOLETO que a task nem escreveu acabavam COMPLETED
só com «entregável resumo.md existe» VERIFIED (24 falsas conclusões, 12 casos
x 2 rotas).

Agora a fonte é a OBSERVADA (`validation.read_sources`: passos de leitura ok
sobre ficheiros que já existiam no snapshot), não a que o pedido nomeia nem a
que o modelo declara. Entregável declarado de uma task que leu fontes só
conclui com prova de conteúdo que o ligue à fonte (`proves_derivation`) ou com
o texto inteiro ditado. Sem leitura, um pedido que manda resumir/traduzir
(`executive.asks_for_source`) fica sem fonte observada. Não há verificador
semântico: um resumo certo também fica INCOMPLETE, nunca FAILED.
"""
import os
import unittest

os.environ.setdefault("AI_MEMORY", "0")
os.environ.setdefault("AI_DOCUMENTS", "0")
os.environ.setdefault("AI_RAG", "0")

from agent.contracts import Step, Task, TaskState                 # noqa: E402
from agent.executive import asks_for_source, dictated_whole        # noqa: E402
from agent.validation import read_sources                          # noqa: E402
from agent.verification import gate_completion                     # noqa: E402
import test_doc_summary as TD                                      # noqa: E402
from test_doc_summary import BOM, NOTAS, PEDIDO, _LER, _ROTAS, _escreve  # noqa: E402
from test_m362_completion import _Base                            # noqa: E402
tearDownModule = TD.tearDownModule

LIXO = "- a\n- b\n- c\n"
OUTRA = b"# Outra\nO servidor antigo fica ligado ate marco.\nO Rui trata das licencas.\n"
EN = "- Database migration to PostgreSQL in November.\n- Budget of 12 thousand euros.\n- Ana leads it.\n"
INLINE = ("resume isto em 2 frases e guarda em resumo.md: Decidimos migrar a base de dados para "
          "PostgreSQL em novembro. O orçamento aprovado é de 12 mil euros. A Ana fica responsável.")
RESUME = "resume as notas em 3 bullets e guarda em resumo.md"
FONTE = {"notas.md": NOTAS.encode()}


def _ler(p):
    return {"thought": "ler", "tool": "read_file", "args": {"path": p}}


class FonteObservada(_Base):
    """Corre cada caso nas duas rotas (DOCS e `--cap GENERAL`), wd limpo."""
    _todas_as_rotas = TD.ResumoSemProvaSemantica._todas_as_rotas
    _razoes = TD.ResumoSemProvaSemantica._razoes

    def ds(self, actions, pedido=PEDIDO, ficheiros=None, contexto=None):
        for nome in ficheiros or {}:
            (self.wd / nome).parent.mkdir(parents=True, exist_ok=True)
        return TD.Integracao.ds(self, actions, pedido, ficheiros, contexto)

    def _nunca(self, actions, pedido, ficheiros, motivo):
        for _, t in self._todas_as_rotas(actions, pedido=pedido, ficheiros=ficheiros):
            self.assertIn(motivo, (gate_completion(t) or {}).get("reason", ""), self.resumo(t))
            yield t

    def _conclui(self, actions, pedido, ficheiros):
        for rota, contexto in _ROTAS:
            with self.subTest(rota=rota):
                self.wd = self.wd.parent / f"wd-{len(list(self.wd.parent.iterdir()))}"
                self.wd.mkdir()
                t = self.ds(actions, pedido=pedido, ficheiros=ficheiros,
                            contexto=dict(contexto) if contexto else None)
                self.assertEqual(TaskState.COMPLETED, t.status, self.resumo(t))

    # --- fonte lida -------------------------------------------------------
    def test_fonte_lida_resumo_certo_fica_por_provar(self):
        for t in self._nunca([_LER, _escreve("resumo.md", BOM)], RESUME, FONTE,
                             "resumo.md (de leitura: notas.md)"):
            self.assertEqual(TaskState.INCOMPLETE, t.status)

    def test_fonte_lida_conteudo_errado(self):
        for texto in (LIXO, "- Decidida\n"):
            with self.subTest(texto=texto):
                for t in self._nunca([_LER, _escreve("resumo.md", texto)], RESUME, FONTE,
                                     "(de leitura: notas.md)"):
                    self.assertEqual(TaskState.INCOMPLETE, t.status)

    def test_traducao_e_sintese_de_ficheiro_lido(self):
        for pedido, alvo, texto in (("traduz as notas para inglês e guarda em en.md", "en.md", EN),
                                    ("passa as notas para inglês e guarda em en.md", "en.md", LIXO),
                                    ("sintetiza as notas em 3 bullets e guarda em resumo.md",
                                     "resumo.md", LIXO),
                                    ("analisa o projeto e escreve RELATORIO.md com o resumo",
                                     "RELATORIO.md", "# Relatório\nTudo ok.\n")):
            with self.subTest(pedido=pedido):
                list(self._nunca([_LER, _escreve(alvo, texto)], pedido, FONTE,
                                 f"{alvo} (de leitura: notas.md)"))

    def test_varias_fontes_candidatas(self):
        list(self._nunca([_LER, _ler("outra.md"), _escreve("resumo.md", BOM)],
                         "resume as notas da reunião e guarda em resumo.md",
                         {**FONTE, "outra.md": OUTRA}, "(de leitura: notas.md, outra.md)"))

    def test_destino_preexistente_obsoleto_nao_escrito(self):
        list(self._nunca([_LER, {"done": True, "result": "guardei em resumo.md"}], RESUME,
                         {**FONTE, "resumo.md": b"- velho\n- velho2\n- velho3\n"},
                         "resumo.md (de leitura: notas.md)"))

    def test_destino_vazio_falha(self):
        for _, t in self._todas_as_rotas([_LER, _escreve("resumo.md", "")],
                                         pedido=RESUME, ficheiros=FONTE):
            self.assertEqual(TaskState.FAILED, t.status, self.resumo(t))

    # --- sem fonte observada ---------------------------------------------
    def test_sem_fonte_identificavel(self):
        list(self._nunca([_escreve("resumo.md", BOM)], "resume isso e guarda em resumo.md",
                         FONTE, "resumo.md (sem fonte observada)"))

    def test_fonte_no_proprio_pedido(self):
        for texto in ("Migração para PostgreSQL em novembro.\n", "Orçamento de 99 mil euros.\n"):
            with self.subTest(texto=texto):
                list(self._nunca([_escreve("resumo.md", texto)], INLINE, {},
                                 "resumo.md (sem fonte observada)"))

    def test_leitura_por_run_grep_e_python(self):
        # verifier 2026-10-10: só `read_file` contava; com o substantivo e
        # `cat`, o lixo concluía
        pedido = "faz um resumo das notas e guarda em resumo.md"
        for leitura in ({"thought": "r", "tool": "run", "args": {"command": "cat notas.md"}},
                        {"thought": "r", "tool": "run",
                         "args": {"command": "python3 -c \"print(open('notas.md').read())\""}},
                        {"thought": "g", "tool": "grep", "args": {"pattern": ".", "path": "notas.md"}}):
            with self.subTest(leitura=leitura["args"]):
                list(self._nunca([leitura, _escreve("resumo.md", LIXO)], pedido, FONTE,
                                 "resumo.md (de leitura: notas.md)"))

    def test_leitura_por_glob_e_depois_de_cd(self):
        # verifier 2026-10-10 (2.ª ronda): `cat *.md` e `cd docs && cat` não
        # davam fonte; «condensa» e «para inglês» não estão no ramo sem fonte
        def run(c):
            return {"thought": "r", "tool": "run", "args": {"command": c}}
        for leitura, pedido, alvo, fich, fonte in (
                (run("cat *.md"), "condensa as notas em 3 bullets e guarda em resumo.md",
                 "resumo.md", FONTE, "notas.md"),
                (run("cat *.md"), "passa as notas para inglês e guarda em en.md", "en.md", FONTE,
                 "notas.md"),
                (run("cd docs && cat notas.md"), "faz um apanhado das notas e guarda em resumo.md",
                 "resumo.md", {"docs/notas.md": NOTAS.encode()}, "docs/notas.md")):
            with self.subTest(comando=leitura["args"]["command"], pedido=pedido):
                list(self._nunca([leitura, _escreve(alvo, LIXO)], pedido, fich,
                                 f"{alvo} (de leitura: {fonte})"))

    def test_token_com_til_nao_rebenta(self):
        # `Path.expanduser` levanta com «~$x» (lock do Office) em 3.14
        for _, t in self._todas_as_rotas(
                [{"thought": "r", "tool": "run", "args": {"command": 'rm -f "~$rel.docx"'}},
                 _escreve("ok.txt", "ok\n")], ficheiros={},
                pedido="apaga o ficheiro de lock e cria ok.txt com o texto ok"):
            self.assertNotEqual(TaskState.FAILED, t.status, self.resumo(t))

    def test_fonte_numa_pasta_oculta(self):
        # o snapshot não percorre pastas ocultas: a leitura conta à mesma
        list(self._nunca([_ler(".notas/n.md"), _escreve("s.md", LIXO)],
                         "faz uma síntese das notas e guarda em s.md",
                         {".notas/n.md": NOTAS.encode()}, "s.md (de leitura: .notas/n.md)"))

    def test_texto_do_pedido_com_substantivo(self):
        list(self._nunca([_escreve("resumo.md", LIXO)],
                         "guarda em resumo.md o resumo deste texto: Decidimos migrar a base de "
                         "dados para PostgreSQL em novembro. O orçamento é de 12 mil euros.",
                         {}, "resumo.md (sem fonte observada)"))

    def test_alvo_nao_declarado_mas_escrito(self):
        list(self._nunca([_escreve("resumo.md", LIXO)],
                         "resume isto em resumo.md: Decidimos migrar para PostgreSQL em novembro.",
                         {}, "resumo.md (sem fonte observada)"))

    # --- criação legítima (não regride) ------------------------------------
    def test_config_depois_de_ler_contexto_conclui(self):
        # verifier 2026-10-10: ler package.json para contexto não torna
        # config.json derivado (não é prosa e o pedido não transforma)
        for rota, contexto in _ROTAS:
            with self.subTest(rota=rota):
                self.wd = self.wd.parent / f"wd-{len(list(self.wd.parent.iterdir()))}"
                self.wd.mkdir()
                t = self.ds([_ler("package.json"), _escreve("config.json", '{"port": 3000}\n')],
                            pedido='cria config.json com {"port": 3000}',
                            ficheiros={"package.json": b'{"name": "x"}\n'},
                            contexto=dict(contexto) if contexto else None)
                self.assertNotIn("de leitura", (gate_completion(t) or {}).get("reason", ""),
                                 self.resumo(t))
                self.assertNotEqual(TaskState.FAILED, t.status)

    def test_resume_no_sentido_de_retomar_fica_prudente(self):
        # falso disparo aceite: «resume» também é retomar; nunca FAILED
        for _, t in self._todas_as_rotas(
                [_escreve("relatorio.md", "feito\n")], ficheiros={},
                pedido="resume o trabalho de ontem e cria relatorio.md com o texto feito"):
            self.assertEqual(TaskState.INCOMPLETE, t.status, self.resumo(t))

    def test_poema_original_sem_fonte_conclui(self):
        self._conclui([_escreve("poema.md", "The moon is a quiet lamp\nover the sea\n")],
                      "escreve um poema curto em inglês e guarda em poema.md", {})

    def test_lista_com_regra_sem_fonte_conclui(self):
        self._conclui([_escreve("lista.md", "- maçã\n- pera\n- uva\n")],
                      "cria lista.md com exactamente 3 bullet points", {})

    def test_texto_ditado_inteiro_conclui_mesmo_com_leitura(self):
        self._conclui([_LER, _escreve("saudacao.txt", "ola mundo\n")],
                      "lê notas.md e cria saudacao.txt com o texto ola mundo", FONTE)

    def test_poema_depois_de_ler_contexto_fica_prudente(self):
        # falso disparo aceite: a leitura torna o entregável derivado dela
        list(self._nunca([_LER, _escreve("poema.md", "The moon\nover the sea\n")],
                         "escreve um poema curto em inglês e guarda em poema.md", FONTE,
                         "poema.md (de leitura: notas.md)"))

    # --- inalterado --------------------------------------------------------
    def test_fonte_nomeada_continua_pela_regra_do_doc_summary(self):
        for _, t in self._todas_as_rotas([_LER, _escreve("resumo.md", BOM)],
                                         pedido=PEDIDO, ficheiros=FONTE):
            self.assertEqual(TaskState.INCOMPLETE, t.status)
            self.assertIn("caminho independente", self._razoes(t))


class Proveniencia(unittest.TestCase):
    def _task(self, wd, passos, snapshot=None):
        t = Task(request="x", working_directory=str(wd))
        t.steps = [Step(n=i + 1, description="", tool=tool, args={"path": p}, ok=ok)
                   for i, (tool, p, ok) in enumerate(passos)]
        if snapshot is not None:
            t.context["_workspace_snapshot"] = snapshot
        return t

    def test_so_leituras_ok_contam(self):
        t = self._task("/tmp", [("read_file", "a.md", True), ("read_file", "b.md", False),
                                ("write_file", "c.md", True), ("doc_read", "d.pdf", True)])
        self.assertEqual(["a.md", "d.pdf"], read_sources(t))

    def test_escrito_pela_task_nao_e_fonte_mesmo_sem_snapshot(self):
        t = self._task("/tmp", [("write_file", "rascunho.md", True), ("read_file", "rascunho.md", True),
                                ("read_file", "a.md", True)])
        self.assertEqual(["a.md"], read_sources(t))

    def test_sem_snapshot_legivel_todas_contam(self):
        t = self._task("/tmp", [("read_file", "a.md", True)],
                       snapshot={"files": "/nao/existe.json", "files_sha": "x"})
        self.assertEqual(["a.md"], read_sources(t))

    def test_ficheiro_criado_pela_task_nao_e_fonte(self):
        import hashlib
        import json
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as d:
            corpo = json.dumps({"velho.md": [1, 2]}).encode()
            side = Path(d) / "snap.json"
            side.write_bytes(corpo)
            snap = {"files": str(side), "files_sha": hashlib.sha256(corpo).hexdigest()}
            t = self._task(d, [("read_file", "velho.md", True), ("read_file", "novo.md", True)],
                           snapshot=snap)
            self.assertEqual(["velho.md"], read_sources(t))
            snap["truncated"] = True
            self.assertEqual(["velho.md", "novo.md"], read_sources(t))

    def test_prova_ditada_com_outro_check_falhado_nao_prova(self):
        from agent.verification import _derivado_sem_prova
        t = self._task("/tmp", [("read_file", "notas.md", True)])
        t.request = "lê notas.md e cria saudacao.txt com o texto ola mundo"
        t.validation = {"checks": [
            {"check": "conteudo:saudacao.txt#has_text:ola_mundo", "ok": True, "dictated": True},
            {"check": "conteudo:saudacao.txt#min_lines:3", "ok": False}]}
        self.assertIn("saudacao.txt (de notas.md)", _derivado_sem_prova(t))
        t.validation["checks"].pop()
        self.assertNotIn("saudacao.txt (de notas.md)", _derivado_sem_prova(t))

    def test_verbo_que_pede_fonte(self):
        for pedido in ("resume isso e guarda em resumo.md", "sintetiza as notas",
                       "traduz isto: bom dia", "summarize the notes into s.md"):
            with self.subTest(pedido=pedido):
                self.assertTrue(asks_for_source(pedido))
        for pedido in ("cria resumo.md com 3 bullets", "cria resume.txt com o meu currículo",
                       "escreve um poema curto em inglês e guarda em poema.md",
                       "analisa o projeto e escreve RELATORIO.md com o resumo"):
            with self.subTest(pedido=pedido):
                self.assertFalse(asks_for_source(pedido))

    def test_para_ingles_sem_artigo_e_transformacao(self):
        # `para\s+o?\s+` exigia dois espaços sem artigo: o literal ditado
        # provava a «tradução» inteira
        self.assertFalse(dictated_whole(
            "has_text:meeting", "Meeting",
            "passa notas.md para inglês e guarda em en.md com o texto Meeting"))


if __name__ == "__main__":
    unittest.main()


# --- E2E pelo `cli.main`, single e team: o boundary é o modelo -------------
import json                                                         # noqa: E402

import pytest                                                       # noqa: E402

from agent import cli, llm as llm_mod, planner, runtime as runtime_mod, team  # noqa: E402
from agent.config import AgentConfig                                # noqa: E402
from agent.taskmanager import TaskManager                                 # noqa: E402


def _cli(monkeypatch, tmp_path, modo, pedido, conteudo):
    for k, v in (("AI_STATE", str(tmp_path / "state")), ("AI_RAG", "0"), ("AI_MEMORY", "0"),
                 ("AI_DOCUMENTS", "0"), ("AI_SKILLS", "0"), ("AI_MCP", "0"), ("AI_WEB", "0"),
                 ("AI_GOVERNOR", "0"), ("AI_LLM_ENDPOINT", "http://127.0.0.1:9/v1")):
        monkeypatch.setenv(k, v)
    wd = tmp_path / "wd"
    wd.mkdir()
    (wd / "notas.md").write_text(NOTAS)
    monkeypatch.chdir(wd)

    def modelo(self, messages, task="general", temperature=0.2, max_tokens=None, no_think=True):
        sistema, user = messages[0]["content"], messages[-1]["content"]
        if sistema == planner.PLAN_SYSTEM:
            return "1. Ler as notas\n2. Escrever o resumo"
        if sistema == planner.DECOMPOSE_SYSTEM or sistema == team._CRITIC_SYSTEM:
            return "[]"
        if sistema.startswith(planner.ACTION_SYSTEM.split("{tools}")[0]):
            if "(ainda nada executado)" in user:
                return json.dumps({"tool": "read_file", "args": {"path": "notas.md"}})
            if "write_file" not in user:
                return json.dumps({"tool": "write_file",
                                   "args": {"path": "resumo.md", "content": conteudo}})
            return json.dumps({"done": True, "result": "resumo guardado em resumo.md"})
        return "resumo guardado em resumo.md"

    monkeypatch.setattr(llm_mod.LLM, "complete", modelo)
    monkeypatch.setattr(runtime_mod, "make_plan", planner.make_plan)
    monkeypatch.setattr(runtime_mod, "next_action", planner.next_action)
    monkeypatch.setattr(team, "next_action", planner.next_action)
    cli.main([pedido, "--" + modo, "--cwd", str(wd)])
    return TaskManager(AgentConfig()).list()[0], wd


@pytest.mark.parametrize("modo", ("single", "team"))
@pytest.mark.parametrize("conteudo", (BOM, LIXO))
def test_cli_resumo_de_fonte_nao_nomeada_nao_conclui(monkeypatch, tmp_path, modo, conteudo):
    t, wd = _cli(monkeypatch, tmp_path, modo, RESUME, conteudo)
    assert (wd / "resumo.md").read_text() == conteudo
    assert any(s.tool == "read_file" and s.ok for s in t.steps)
    assert t.status == TaskState.INCOMPLETE, (t.status, (gate_completion(t) or {}).get("reason"))
    assert "resumo.md (de leitura: notas.md)" in gate_completion(t)["reason"]

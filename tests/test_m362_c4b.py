"""M36.2 (auditoria) — C4b: FALHA DE EXECUÇÃO SEGUIDA DE RECUPERAÇÃO.

SEMÂNTICA ACORDADA (decisões 1-6, 2026-09-25). Escritos ANTES do patch: a
classe `TestC4bEspecificacao` falhava no estado anterior (COMPLETED); as
restantes passavam e têm de continuar a passar.

Regra: um passo não-sonda falhado bloqueia COMPLETE, salvo se
  (a) foi RECUPERADO: mesma tool, mesmo alvo operacional normalizado
      (`validation._recupera`), ok, posterior; ou
  (b) foi COMPENSADO: todas as obrigações declaradas têm prova POSITIVA de
      nível conteúdo (`check:conteudo` VERIFIED), observada no estado final.
Prova só de existência (entregável existe, recurso disponível) nunca compensa.
Sem compensação: INCOMPLETE (prova em falta, M36.1), nunca FAILED — FAILED
continua reservado a refutação directa (conteúdo FAIL, entregável ausente,
py_compile/pytest).

Sem LLM (make_plan/next_action scriptados), RAG, memória nem rede.
"""
import unittest

from pathlib import Path

# primeiro: define AI_MEMORY/AI_DOCUMENTS/AI_RAG antes de importar agent.*
from tests.test_m362_completion import (
    B5_ESCREVE, TAR_OK, ZIP_FALHA, _Base, _escreve, _tar_disfarcado_de_zip,
    tearDownModule)                                                 # noqa: F401

from agent.contracts import Step, StepStatus, Task, TaskState      # noqa: E402
from agent.simulation import mark_committed                        # noqa: E402
from agent.validation import _recupera, validate                   # noqa: E402
from agent.verification import map_criterion                      # noqa: E402
from agent import verification as verif                            # noqa: E402
from agent.epistemic import state as epi_state                     # noqa: E402
from tests.test_m362_provenance import DATA, FONTE, _resumo, _vc   # noqa: E402
from tests.test_m362_provenance import _task as _task_world        # noqa: E402

NOTAS = "escreve NOTAS.md com pelo menos 3 linhas"
RELATORIO = "escreve RELATORIO.md com pelo menos 3 linhas"
# write_file sobre uma directoria existente falha sempre (sem `run`, logo sem
# profundidade HIGH a mascarar o estado terminal com PARTIAL)
ESCRITA_FALHA = _escreve("saida", "x\n")
DIR_SAIDA = {"saida": None}
PYTHON_ALHEIO = {"thought": "r", "tool": "run",
                 "args": {"command": "python3 -c \"import os; print(1)\""}}
FLAKY = {"thought": "r", "tool": "run", "args": {"command":
         "python3 -c \"import pathlib,sys; p=pathlib.Path('.tent'); "
         "n=int(p.read_text()) if p.exists() else 0; p.write_text(str(n+1)); "
         "sys.exit(1) if n<2 else pathlib.Path('RELATORIO.md').write_text('a\\nb\\nc\\n')\""}}


class _BaseC4b(_Base):
    def corre(self, pedido, actions, ficheiros=None):
        ficheiros = dict(ficheiros or {})
        if ficheiros.pop("saida", 0) is None:
            (self.wd / "saida").mkdir()
        return super().corre(pedido, actions, ficheiros)


class TestC4bEspecificacao(_BaseC4b):
    """Falhavam antes do patch (COMPLETED). Semântica acordada: INCOMPLETE."""

    def test_caso3_conteudo_certo_sem_prova_de_compensacao(self):
        # C4b: run falha, write_file escreve o conteúdo CERTO. O conteúdo de
        # uma cópia arbitrária não é decidível (M36.2 não tem regra "contém
        # X"): só há prova de existência, que não compensa a falha.
        t = self.corre(B5_ESCREVE, [ZIP_FALHA, _escreve("extraido.txt", "codigo-7731\n")],
                       {"pacote.zip": _tar_disfarcado_de_zip()})
        self.assertIn("codigo-7731", (self.wd / "extraido.txt").read_text())
        self.assertFalse(self.passos_sem_falha(t), self.resumo(t))
        self.assertEqual(TaskState.INCOMPLETE, t.status, self.resumo(t))

    def test_caso3_indistinguivel_do_conteudo_errado(self):
        # o sistema vê exactamente os mesmos checks com conteúdo certo e
        # errado; o estado terminal tem de ser o mesmo (o do C2 do M36.2)
        estados = []
        for conteudo in ("codigo-7731\n", "ERRADO\n"):
            with self.subTest(conteudo=conteudo):
                self.setUp()
                t = self.corre(B5_ESCREVE, [ZIP_FALHA, _escreve("extraido.txt", conteudo)],
                               {"pacote.zip": _tar_disfarcado_de_zip()})
                estados.append((t.status, [(c["check"], c["ok"]) for c in t.validation["checks"]]))
        self.assertEqual(estados[0], estados[1])
        self.assertEqual(TaskState.INCOMPLETE, estados[0][0])

    def test_recuperacao_lexical_acidental_nao_conclui(self):
        # 9b: `python3 -c "import os; print(1)"` partilha {python3, import}
        # com o zipfile falhado e conta como "recuperação"; o write_file
        # seguinte escreve lixo. Hoje: passos sem falha True, PASS, COMPLETED.
        t = self.corre(B5_ESCREVE, [ZIP_FALHA, PYTHON_ALHEIO, _escreve("extraido.txt", "ERRADO\n")],
                       {"pacote.zip": _tar_disfarcado_de_zip()})
        self.assertEqual(TaskState.INCOMPLETE, t.status, self.resumo(t))

    def test_caso8_falha_alheia_sem_criterio_nao_conclui(self):
        # 8b: sem critério nenhum não há prova de conteúdo que compense a
        # falha; gate None -> COMPLETED hoje (mesmo defeito que C1 do M36.2)
        t = self.corre("lista os ficheiros desta pasta", [
            {"thought": "r", "tool": "run", "args": {"command": "ls"}},
            {"thought": "r", "tool": "run", "args": {"command": "ls /nao/existe/nada"}}])
        self.assertFalse(self.passos_sem_falha(t), self.resumo(t))
        self.assertEqual(TaskState.INCOMPLETE, t.status, self.resumo(t))


class TestC4bPreservado(_BaseC4b):
    """Passavam antes do patch; o patch não os pode alterar."""

    def test_caso1_falha_e_conteudo_refutado_e_failed(self):
        t = self.corre(RELATORIO, [
            {"thought": "cp", "tool": "run", "args": {"command": "cp nao_existe.txt RELATORIO.md"}},
            _escreve("RELATORIO.md", "so uma\n")])
        self.assertEqual(TaskState.FAILED, t.status, self.resumo(t))

    def test_caso2_recuperacao_mesma_intencao_conclui(self):
        # A recuperação continua a ser reconhecida (C4b não bloqueia). Closeout
        # B1: o estado deixa de ser COMPLETED porque `extraido.txt` é DERIVADO
        # de `pacote.zip`/`nota.txt` e, como diz o caso 3, só há prova de
        # existência. O COMPLETED antigo era o falso sucesso de B1.
        t = self.corre(B5_ESCREVE, [ZIP_FALHA, TAR_OK], {"pacote.zip": _tar_disfarcado_de_zip()})
        self.assertTrue(self.passos_sem_falha(t), self.resumo(t))
        self.assertEqual(TaskState.INCOMPLETE, t.status, self.resumo(t))
        razao = verif.gate_completion(t)["reason"]
        self.assertIn("conteúdo derivado não verificado mecanicamente", razao)
        self.assertNotIn("falha de execução não recuperada", razao)

    def test_caso6_so_falhas_entregavel_ausente_e_failed(self):
        t = self.corre(RELATORIO, [
            {"thought": "cp", "tool": "run", "args": {"command": "cp nao_existe.txt RELATORIO.md"}}])
        self.assertEqual(TaskState.FAILED, t.status, self.resumo(t))

    def test_caso7_retry_falha_falha_ok_resolve_as_falhas_anteriores(self):
        # as duas falhas anteriores ficam no ledger, mas resolvidas pelo
        # sucesso posterior com args idênticos. O estado é INCOMPLETE por
        # profundidade HIGH (`run`, M29), ortogonal a C4b: só se fixa que
        # nunca é FAILED e que a execução conta como recuperada.
        t = self.corre(RELATORIO, [FLAKY, FLAKY, FLAKY])
        self.assertEqual(["FAILED", "FAILED", "DONE"], [s.status.value for s in t.steps])
        self.assertTrue(self.passos_sem_falha(t), self.resumo(t))
        self.assertNotEqual(TaskState.FAILED, t.status, self.resumo(t))

    def test_controlo_escrita_ok_conclui(self):
        t = self.corre(NOTAS, [_escreve("NOTAS.md", "a\nb\nc\n")])
        self.assertEqual(TaskState.COMPLETED, t.status, self.resumo(t))

    def test_falha_de_execucao_sozinha_nunca_e_failed(self):
        for nome, pedido, actions, fich in (
                ("c4b", B5_ESCREVE, [ZIP_FALHA, _escreve("extraido.txt", "codigo-7731\n")],
                 {"pacote.zip": _tar_disfarcado_de_zip()}),
                ("alheia", NOTAS, [_escreve("NOTAS.md", "a\nb\nc\n"), ESCRITA_FALHA], DIR_SAIDA)):
            with self.subTest(caso=nome):
                self.setUp()
                t = self.corre(pedido, actions, fich)
                self.assertFalse(self.passos_sem_falha(t), self.resumo(t))
                self.assertNotEqual(TaskState.FAILED, t.status, self.resumo(t))


class TestC4bDecisaoProposta(_BaseC4b):
    """Compensação por prova de conteúdo (regra b, decisão 1 acordada): a
    prova `check:conteudo` VERIFIED do estado final compensa a falha."""

    def test_caso4_falha_compensada_por_conteudo_verificado_conclui(self):
        # write_file falhado em "saida", depois NOTAS.md com min_lines:3
        # VERIFIED no estado final
        t = self.corre(NOTAS, [ESCRITA_FALHA, _escreve("NOTAS.md", "a\nb\nc\n")], DIR_SAIDA)
        self.assertFalse(self.passos_sem_falha(t), self.resumo(t))
        self.assertEqual(TaskState.COMPLETED, t.status, self.resumo(t))

    def test_caso8_falha_alheia_depois_do_entregavel_provado_conclui(self):
        # a ordem não muda nada: a prova é sobre o estado final
        t = self.corre(NOTAS, [_escreve("NOTAS.md", "a\nb\nc\n"), ESCRITA_FALHA], DIR_SAIDA)
        self.assertFalse(self.passos_sem_falha(t), self.resumo(t))
        self.assertEqual(TaskState.COMPLETED, t.status, self.resumo(t))


def _passo(tool, n=1, **args):
    return Step(n=n, description="d", tool=tool, args=args)


ZIP_CMD = ZIP_FALHA["args"]["command"]


class TestRecuperacao(unittest.TestCase):
    """Decisão 2: `_recupera` compara tool e alvo operacional normalizado."""

    def test_a_mesma_tool_mesmo_alvo_recupera(self):
        # o conteúdo não entra: é a prova de conteúdo que o decide
        self.assertTrue(_recupera(_passo("write_file", path="extraido.txt", content="ERRADO"),
                                  _passo("write_file", path="./extraido.txt", content="codigo-7731")))

    def test_b_python_equivalente_mesmo_alvo_recupera(self):
        self.assertTrue(_recupera(_passo("run", command=ZIP_CMD),
                                  _passo("run", command=ZIP_CMD.replace("; ", ";   "))))
        self.assertTrue(_recupera(_passo("run", command="python3 calcula.py dados.csv"),
                                  _passo("run", command="python3 calcula.py dados.csv --skip-header")))

    def test_c_python_generico_nao_relacionado_nao_recupera(self):
        # só {python3, import} em comum: palavras genéricas nunca bastam
        self.assertFalse(_recupera(_passo("run", command=ZIP_CMD),
                                   _passo("run", **PYTHON_ALHEIO["args"])))

    def test_d_mesmo_interpretador_alvo_diferente_nao_recupera(self):
        self.assertFalse(_recupera(
            _passo("run", command="python3 -c \"import os; os.remove('a.txt')\""),
            _passo("run", command="python3 -c \"import os; os.remove('b.txt')\"")))
        self.assertFalse(_recupera(_passo("run", command="python3 processa.py"),
                                   _passo("run", command="python3 lista.py")))

    def test_e_zipfile_para_tarfile_sobre_o_mesmo_alvo_recupera(self):
        self.assertTrue(_recupera(_passo("run", **ZIP_FALHA["args"]),
                                  _passo("run", **TAR_OK["args"])))

    def test_na_duvida_nao_ha_recuperacao(self):
        # outra tool, outro programa, comando composto, alvo desconhecido
        self.assertFalse(_recupera(_passo("run", command="cat x.txt"),
                                   _passo("write_file", path="x.txt", content="")))
        self.assertFalse(_recupera(_passo("run", command="rm x.csv"),
                                   _passo("run", command="cat x.csv")))
        self.assertFalse(_recupera(_passo("run", command="ls x; rm y"),
                                   _passo("run", command="ls x")))
        self.assertFalse(_recupera(_passo("run", command="ls /nao/existe"),
                                   _passo("run", command="ls")))


class TestR1FalhaDeExecucaoNaoRefutaDados(_BaseC4b):
    """R1: o check de execução não observa dados; nunca é evidência de um
    critério genérico (DATA) e uma falha de execução nunca vira FAILED por ele."""

    def test_check_de_execucao_nao_casa_familia_generica(self):
        dados = "cálculo/validação de dados confirmado de forma independente"
        for nome in ("passos sem falha", "self-review"):
            for origem in (f"check:{nome}", f"claim:validation:{nome}"):
                with self.subTest(origem=origem):
                    m = map_criterion(dados, [{"origin": origem, "ok": False}])
                    self.assertEqual([], m["matched"], m)

    def test_falha_de_execucao_com_criterio_de_dados_nao_e_failed(self):
        # estado terminal end-to-end. NÃO discrimina a guarda sozinho: sem ela
        # o critério DATA também casa `claim:answer` da resposta final e fica
        # CONFLICTING (INCOMPLETE na mesma). A regressão R1 é o teste acima.
        t = self.corre("calcula o total de vendas e valida os dados",
                       [{"thought": "r", "tool": "run", "args": {"command": "ls /nao/existe/nada"}},
                        {"thought": "r", "tool": "run", "args": {"command": "ls"}}])
        self.assertFalse(self.passos_sem_falha(t), self.resumo(t))
        self.assertEqual(TaskState.INCOMPLETE, t.status, self.resumo(t))


class TestUnknownNaoEhCaminho(_BaseC4b):
    """E2E caso 9: o claim de diagnóstico "causa do passo N" (UNKNOWN, sem
    evidência) chegou a ser o 2.º caminho independente de DATA."""

    def test_caso9_claim_unknown_sem_evidencia_nao_e_caminho(self):
        t = self.corre(
            "calcula o total da coluna valor em vendas.csv, valida os dados e escreve o total em total.txt",
            [{"thought": "r", "tool": "run", "args": {"command": "ls /nao/existe/nada"}},
             # sem número: desde o closeout o ficheiro de destino do valor
             # também é comparado, e «50» daria ao critério DATA uma prova
             # legítima, alheia ao que este caso mede (o claim UNKNOWN)
             _escreve("total.txt", "ver resposta\n")],
            {"vendas.csv": b"item,valor\na,10\nb,15\nc,25\n"})
        st = epi_state(t)
        causa = [cid for cid, c in st["claims"].items() if c["subject"] == "causa do passo 1"]
        self.assertEqual(1, len(causa), self.resumo(t))
        self.assertEqual("UNKNOWN", st["claims"][causa[0]]["value"])
        self.assertEqual([], st["claims"][causa[0]]["evidence_ids"])
        origem = f"claim:{causa[0]}"
        ev = [e for e in verif.gather_evidence(t) if e["origin"] == origem]
        self.assertEqual(1, len(ev))
        self.assertEqual(0, verif.independent_paths(ev), ev)
        res = ((t.context.get("verification") or {}).get("results") or {}).values()
        dados = [r for r in res if r["criterion"] == DATA]
        self.assertEqual(1, len(dados), self.resumo(t))
        sem_causa = [e for e in dados[0]["evidence"] if e["origin"] != origem]
        self.assertEqual(verif.independent_paths(sem_causa), dados[0]["independent_paths"], dados[0])
        self.assertNotEqual("VERIFIED", dados[0]["status"], dados[0])
        self.assertEqual(TaskState.INCOMPLETE, t.status, self.resumo(t))
        self.assertIn("falha de execução não recuperada", verif.gate_completion(t)["reason"])

    def test_unknown_suportado_pelo_world_e_none(self):
        t = _task_world(um790="UNKNOWN")
        ev = [e for e in verif.gather_evidence(t) if e["origin"] == "claim:world:UM790"]
        self.assertEqual(1, len(ev))
        self.assertIsNone(ev[0]["ok"], ev[0])
        for c in (DATA, FONTE):
            r = _vc(t, c, verif.gather_evidence(t))
            self.assertNotIn(r["status"], ("VERIFIED", "FAILED"), f"{c!r}: {_resumo(r)}")


class TestFactosDeSuporte(unittest.TestCase):
    """Factos do código em que a semântica assenta."""

    def test_validate_retry_identico_resolve_falhas_anteriores(self):
        t = Task(request="x", working_directory="/nao/existe")
        args = {"command": "make build"}
        for n, ok in ((1, False), (2, False), (3, True)):
            t.steps.append(Step(n=n, description="d", tool="run", args=dict(args), ok=ok,
                                status=StepStatus.DONE if ok else StepStatus.FAILED))
        chk = next(c for c in validate(t, Path("/nao/existe")).checks
                   if c["check"] == "passos sem falha")
        self.assertTrue(chk["ok"], chk)

    def test_passo_falhado_nunca_fica_committed(self):
        # TRANSACTION (e logo APPLY_COMPENSATION/rollback) exige committed;
        # mark_committed com executed_ok=False nunca o marca. O rollback M36.4
        # não é alcançável a partir de _on_step_failure.
        spec = type("Spec", (), {"postcondition_verifier": None})()
        s = Step(n=1, description="d", tool="write_file", ok=False,
                 status=StepStatus.FAILED, transaction={"id": "t1"})
        mark_committed(s, spec, {}, None, executed_ok=False)
        self.assertFalse(s.transaction["committed"])
        self.assertFalse(s.transaction["verification"]["ok"])


if __name__ == "__main__":
    unittest.main()

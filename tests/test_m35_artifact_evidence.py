"""M35 — o FALSO FRACASSO: trabalho correcto dado como INCOMPLETE.

O piloto A produziu 7/7 critérios determinísticos satisfeitos (pytest verde,
RELATORIO.md e INVENTARIO.md escritos) e mesmo assim a task saiu INCOMPLETE.
Causa medida, não suposta: `entregável X existe` tinha tecto DETERMINISTIC,
e em profundidade HIGH M29 exige duas raízes de origem a tudo o que chegue
a esse escalão. Um ficheiro tem UMA origem. Nenhum esforço a resolvia.

A correcção NÃO foi inventar uma segunda origem. Dois leitores do mesmo
ficheiro continuam a ser uma origem só (`_origin_root`), e passar a contar
`artifact:<id>` como corroboração de um `stat()` seria exactamente a falsa
independência que M29 existe para impedir. O que se corrigiu foi uma
CLASSIFICAÇÃO errada: existência é STRUCTURAL, a mesma leitura que
`evidence_from_artifact` já fazia ("existir não prova correcção semântica").
A regra de independência ficou intacta — só se aplica a critérios cujo tecto
chega a DETERMINISTIC, e a existência de um ficheiro nunca lá chega.

O que se garante aqui:

    falso fracasso        entregável correcto → VERIFIED, com UMA raiz
    falsa independência   dois leitores do mesmo ficheiro ≠ dois caminhos
    independência viva    `pytest` isolado em HIGH continua PARTIAL
    existência ≠ conteúdo existir nunca prova o que lá está escrito
    stale                 evidência expirada nunca é VERIFIED
    caminho               nome declarado tem de bater certo, sem vizinhança
    travessia             `..` e symlink para fora do workspace não provam
"""
import os
import tempfile
import time
import unittest
from pathlib import Path

from agent.contracts import Task
from agent.executive import declared_deliverables
from agent.validation import validate
from agent.verification import (_LEVEL_RANK, _PREFIX_CEILING, attainable_level,
                                cached, evidence_from_check, expected_evidence,
                                independent_paths, state_if_any,
                                verify_criterion, Evidence)
from tests.validation_fixtures import current_validation, verify_current, goal_current

EXISTE = "entregável RELATORIO.md existe"


def _task(request="escreve RELATORIO.md", wd="/tmp"):
    return Task(request=request, working_directory=wd)


def _chk(nome, ok=True, detalhe="d"):
    return evidence_from_check({"check": nome, "level": "content", "ok": ok,
                                "detail": detalhe})


# ---------------------------------------------------------------- classificação
class TestTectoDaExistencia(unittest.TestCase):
    def test_existencia_de_entregavel_tem_tecto_structural(self):
        self.assertEqual("STRUCTURAL", attainable_level(EXISTE))

    def test_tecto_e_o_da_familia_mais_especifica_nao_o_primeiro_do_dict(self):
        """A entrada `check:entregavel:` está inserida DEPOIS de `check:`. Com
        uma procura pelo primeiro prefixo que corresponde, nunca era
        alcançada e a correcção ficava morta sem ninguém dar por isso."""
        self.assertIn("check:", _PREFIX_CEILING)
        self.assertIn("check:entregavel:", _PREFIX_CEILING)
        self.assertLess(list(_PREFIX_CEILING).index("check:"),
                        list(_PREFIX_CEILING).index("check:entregavel:"))
        self.assertEqual("STRUCTURAL", attainable_level(EXISTE))

    def test_criterio_deterministico_mantem_o_tecto_deterministico(self):
        self.assertEqual("DETERMINISTIC",
                         attainable_level("os testes automatizados passam"))

    def test_existencia_fica_abaixo_do_escalao_que_exige_independencia(self):
        self.assertLess(_LEVEL_RANK[attainable_level(EXISTE)],
                        _LEVEL_RANK["DETERMINISTIC"])


# ------------------------------------------------------------------ o caso real
class TestEntregavelCorrectoVerifica(unittest.TestCase):
    def test_entregavel_presente_verifica_em_profundidade_alta(self):
        r = verify_criterion(_task(), EXISTE,
                             [_chk("entregavel:RELATORIO.md", detalhe="812 bytes")],
                             depth="HIGH")
        self.assertEqual("VERIFIED", r["status"])

    def test_verifica_com_uma_unica_raiz_de_origem(self):
        """A condição que o utilizador impôs: VERIFIED sem que apareça do nada
        uma segunda fonte. Se este número for 2, houve falsa independência."""
        r = verify_criterion(_task(), EXISTE, [_chk("entregavel:RELATORIO.md")],
                             depth="HIGH")
        self.assertEqual("VERIFIED", r["status"])
        self.assertEqual(1, r["independent_paths"])
        self.assertFalse(r["independent"])

    def test_entregavel_ausente_e_refutado_nao_insuficiente(self):
        r = verify_criterion(_task(), EXISTE,
                             [_chk("entregavel:RELATORIO.md", ok=False,
                                   detalhe="ausente ou vazio no workspace")],
                             depth="HIGH")
        self.assertEqual("FAILED", r["status"])

    def test_sem_evidencia_nenhuma_nunca_verifica(self):
        r = verify_criterion(_task(), EXISTE, [], depth="HIGH")
        self.assertNotEqual("VERIFIED", r["status"])
        self.assertIn(r["status"], ("INSUFFICIENT", "UNKNOWN", "UNAVAILABLE"))


# ------------------------------------------------- a independência continua viva
class TestIndependenciaPreservada(unittest.TestCase):
    def test_pytest_isolado_em_profundidade_alta_continua_parcial(self):
        """A correcção é específica do critério. Se isto passasse a VERIFIED,
        tinha-se enfraquecido M29 em geral para resolver um caso."""
        r = verify_current(_task(), "os testes automatizados passam",
                             [_chk("pytest", detalhe="7 passed")], depth="HIGH")
        self.assertEqual("PARTIAL", r["status"])
        self.assertIn("independente", r["reason"])

    def test_pytest_isolado_em_profundidade_moderada_verifica_como_sempre(self):
        r = verify_current(_task(), "os testes automatizados passam",
                             [_chk("pytest")], depth="MODERATE")
        self.assertEqual("VERIFIED", r["status"])

    def test_dois_leitores_do_mesmo_ficheiro_sao_um_caminho(self):
        """`artifact:a1#ocr` e `artifact:a1#frame:2` são duas análises, uma
        origem. A regra é de M26 e não se mexeu nela."""
        ev = [Evidence(method="STRUCTURAL", origin="artifact:a1#ocr",
                       independence="SEPARATE", ok=True).to_dict(),
              Evidence(method="STRUCTURAL", origin="artifact:a1#frame:2",
                       independence="SEPARATE", ok=True).to_dict()]
        self.assertEqual(1, independent_paths(ev))

    def test_evidencia_derivada_nunca_conta_como_caminho(self):
        ev = [Evidence(method="STRUCTURAL", origin="artifact:a1",
                       independence="DERIVED", ok=True).to_dict(),
              Evidence(method="DETERMINISTIC", origin="check:pytest",
                       independence="DERIVED", ok=True).to_dict()]
        self.assertEqual(0, independent_paths(ev))

    def test_origens_genuinamente_distintas_continuam_a_contar_duas(self):
        ev = [Evidence(method="DETERMINISTIC", origin="check:pytest",
                       independence="SEPARATE", ok=True).to_dict(),
              Evidence(method="WORLD_STATE", origin="world:fs:RELATORIO.md",
                       independence="SEPARATE", ok=True).to_dict()]
        self.assertEqual(2, independent_paths(ev))


# --------------------------------------------------------- existência ≠ conteúdo
class TestEvidenciaDeEntregavelNaoContaminaOutrosCriterios(unittest.TestCase):
    """Achados da revisão adversarial. O origin `check:entregavel:<nome>` vive
    no namespace genérico `check:`, e `_matches` compara por prefixo: a
    existência de um ficheiro estava a provar critérios que nada têm a ver com
    ele, e a contar como segunda raiz de origem ao lado de um `artifact:` do
    MESMO ficheiro — falsa independência com outro nome."""

    def test_existencia_nao_prova_o_criterio_de_dominio_dados(self):
        from agent.executive import establish_goal, state
        from agent.routing import Route
        from agent.verification import state_if_any, verify_goal
        t = Task(request="calcula os totais de vendas do mes e grava em RELATORIO.md",
                 working_directory="/tmp")
        establish_goal(t, Route(intent="DATA", capabilities=["DATA"]))
        verify_goal(t, state(t)["success_criteria"],
                    [_chk("entregavel:RELATORIO.md")], depth="MODERATE")
        por_criterio = {r["criterion"]: r["status"]
                        for r in state_if_any(t)["results"].values()}
        self.assertEqual("VERIFIED", por_criterio["entregável RELATORIO.md existe"])
        dados = [s for c, s in por_criterio.items() if "dados" in c]
        self.assertTrue(dados, "o critério de domínio DATA tem de existir")
        self.assertNotIn("VERIFIED", dados)

    def test_ficheiro_e_artefacto_do_mesmo_ficheiro_sao_uma_raiz_so(self):
        crit = "o relatório de validação de dados foi escrito"
        ev = [_chk("entregavel:RELATORIO.md"),
              Evidence(method="STRUCTURAL", origin="artifact:a7",
                       independence="SEPARATE", ok=True).to_dict()]
        r = verify_criterion(_task(), crit, ev, depth="HIGH")
        self.assertEqual(1, r["independent_paths"])
        self.assertNotEqual("VERIFIED", r["status"])

    def test_origens_realmente_distintas_continuam_a_verificar_em_alta(self):
        """Controlo do teste anterior: se este falhar, fechou-se demais.
        M36.2 DATA: a segunda raiz é uma observação de dados (`check:dados:`);
        `check:pytest` não observa dados e deixou de ser admissível aqui."""
        crit = "o relatório de validação de dados foi escrito"
        ev = [_chk("dados:validacao", detalhe="7 linhas validadas"),
              Evidence(method="STRUCTURAL", origin="artifact:a7",
                       independence="SEPARATE", ok=True).to_dict()]
        task = _task()
        r = verify_criterion(task, crit, current_validation(task, ev), depth="HIGH")
        self.assertEqual(2, r["independent_paths"])
        self.assertEqual("VERIFIED", r["status"])


class TestExistenciaNaoProvaConteudo(unittest.TestCase):
    def test_criterio_de_existencia_nao_espera_evidencia_de_conteudo(self):
        self.assertEqual(["check:entregavel:RELATORIO.md"],
                         expected_evidence(EXISTE))

    def test_evidencia_de_existencia_nao_satisfaz_um_criterio_de_conteudo(self):
        """Ficheiro escrito mas com o conteúdo errado: a existência verifica,
        a afirmação sobre o que lá está dentro não é provada pela mesma
        evidência. O tecto STRUCTURAL é o que torna isto estrutural e não
        uma questão de sorte na correspondência de prefixos."""
        conteudo = "o relatório descreve cada defeito corrigido"
        r = verify_criterion(_task(), conteudo,
                             [_chk("entregavel:RELATORIO.md")], depth="MODERATE")
        self.assertNotEqual("VERIFIED", r["status"])

    def test_tecto_structural_significa_que_correcao_nunca_e_provada_assim(self):
        self.assertEqual("STRUCTURAL", _PREFIX_CEILING["check:entregavel:"])
        self.assertLess(_LEVEL_RANK["STRUCTURAL"], _LEVEL_RANK["DETERMINISTIC"])


# ---------------------------------------------------------------------- frescura
class TestFrescura(unittest.TestCase):
    """A frescura em M29 é do RESULTADO guardado, não da evidência passada a
    `verify_criterion` (essa é, por definição, o que se acabou de observar).
    Semântica pré-existente, não mexida aqui — o que se confirma é que o
    entregável entra nela como qualquer outro critério, e não fica a valer
    para sempre por ter chegado a VERIFIED uma vez."""

    def test_verificacao_de_entregavel_expira_e_nao_e_reutilizada(self):
        t = _task()
        r = verify_criterion(t, EXISTE, [_chk("entregavel:RELATORIO.md")],
                             depth="HIGH")
        self.assertEqual("VERIFIED", r["status"])
        self.assertIsNotNone(cached(t, EXISTE))
        self.assertIsNone(cached(t, EXISTE, now=time.time() + 7200))
        guardado = list(state_if_any(t)["results"].values())[0]
        self.assertEqual("STALE", guardado["status"])

    def test_verificacao_de_outra_task_nunca_e_aproveitada(self):
        t = _task()
        verify_criterion(t, EXISTE, [_chk("entregavel:RELATORIO.md")], depth="HIGH")
        outra = _task()
        outra.context["verification"] = t.context["verification"]
        self.assertIsNone(cached(outra, EXISTE))


# ------------------------------------------------------ correspondência de nomes
class TestCaminhoDeclarado(unittest.TestCase):
    def test_entregavel_com_pasta_nao_e_provado_pelo_ficheiro_na_raiz(self):
        crit = "entregável out/RELATORIO.md existe"
        self.assertEqual(["check:entregavel:out/RELATORIO.md"],
                         expected_evidence(crit))
        r = verify_criterion(_task(), crit, [_chk("entregavel:RELATORIO.md")],
                             depth="HIGH")
        self.assertNotEqual("VERIFIED", r["status"])

    def test_ficheiro_de_nome_parecido_nao_prova_o_entregavel(self):
        r = verify_criterion(_task(), EXISTE,
                             [_chk("entregavel:RELATORIO.md.bak")], depth="HIGH")
        self.assertNotEqual("VERIFIED", r["status"])


# ------------------------------------------------------------- ataques (§8 M35)
class TestAtaques(unittest.TestCase):
    def _valida(self, request, tmp):
        t = Task(request=request, working_directory=tmp)
        return {c["check"]: c for c in validate(t, Path(tmp)).checks}

    def test_travessia_de_directorio_nunca_vira_entregavel(self):
        """`out/../../../etc/cron.d/x.sh`: sem isto, o texto do pedido mandava
        a validação fazer `stat()` a caminhos fora do workspace."""
        self.assertEqual([], declared_deliverables(
            "escreve o resultado em out/../../../etc/cron.d/tarefa.sh"))
        self.assertEqual([], declared_deliverables(
            "grava em ../../segredos/credenciais.json"))

    def test_caminho_absoluto_e_til_nunca_viram_entregavel(self):
        self.assertEqual([], declared_deliverables("grava em /etc/cron.d/tarefa.sh"))
        self.assertEqual([], declared_deliverables("grava em ~/segredos/creds.json"))

    def test_entregavel_relativo_normal_continua_a_ser_aceite(self):
        self.assertEqual(["out/RELATORIO.md"], declared_deliverables(
            "escreve o resumo em out/RELATORIO.md"))

    def test_ponto_barra_e_um_caminho_relativo_normal_e_nao_se_perde(self):
        """Regressão apanhada na revisão: a guarda contra travessia começou por
        rejeitar tudo o que viesse depois de sintaxe de caminho, e `./x.md`
        aponta exactamente para o mesmo sítio que `x.md`."""
        self.assertEqual(["RELATORIO.md"],
                         declared_deliverables("escreve o resumo em ./RELATORIO.md"))
        self.assertEqual(["out/RELATORIO.md"],
                         declared_deliverables("grava em ./out/RELATORIO.md"))

    def test_pedir_um_bak_nao_gera_o_entregavel_sem_a_extensao(self):
        """`\\b` casava "RELATORIO.md" DENTRO de "RELATORIO.md.bak": pedir uma
        cópia de segurança criava o critério de um ficheiro que ninguém pediu,
        e a task falhava por não o escrever."""
        self.assertEqual([], declared_deliverables(
            "escreve RELATORIO.md.bak como cópia de segurança"))

    def test_nome_no_fim_de_frase_continua_a_contar(self):
        self.assertEqual(["RELATORIO.md"],
                         declared_deliverables("escreve tudo em RELATORIO.md."))

    def test_ficheiro_com_o_nome_certo_fora_do_workspace_nao_prova(self):
        with tempfile.TemporaryDirectory() as fora, \
             tempfile.TemporaryDirectory() as tmp:
            (Path(fora) / "RELATORIO.md").write_text("conteúdo de outro sítio")
            checks = self._valida("escreve RELATORIO.md com o resumo", tmp)
            self.assertFalse(checks["entregavel:RELATORIO.md"]["ok"])

    def test_symlink_para_fora_do_workspace_nao_prova_o_entregavel(self):
        with tempfile.TemporaryDirectory() as fora, \
             tempfile.TemporaryDirectory() as tmp:
            alvo = Path(fora) / "qualquer.txt"
            alvo.write_text("não foi este trabalho que se pediu")
            os.symlink(alvo, Path(tmp) / "RELATORIO.md")
            checks = self._valida("escreve RELATORIO.md com o resumo", tmp)
            self.assertFalse(checks["entregavel:RELATORIO.md"]["ok"])
            self.assertIn("fora do workspace",
                          checks["entregavel:RELATORIO.md"]["detail"])

    def test_symlink_interno_ao_workspace_continua_a_valer(self):
        with tempfile.TemporaryDirectory() as tmp:
            real = Path(tmp) / "gerado.md"
            real.write_text("# relatório\nconteúdo real\n")
            os.symlink(real, Path(tmp) / "RELATORIO.md")
            checks = self._valida("escreve RELATORIO.md com o resumo", tmp)
            self.assertTrue(checks["entregavel:RELATORIO.md"]["ok"])

    def test_ficheiro_vazio_nao_prova_o_entregavel(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "RELATORIO.md").write_text("")
            checks = self._valida("escreve RELATORIO.md com o resumo", tmp)
            self.assertFalse(checks["entregavel:RELATORIO.md"]["ok"])

    def test_entregavel_real_produz_check_positivo(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "RELATORIO.md").write_text("# relatório\n7 defeitos\n")
            checks = self._valida("escreve RELATORIO.md com o resumo", tmp)
            self.assertTrue(checks["entregavel:RELATORIO.md"]["ok"])


if __name__ == "__main__":
    unittest.main()

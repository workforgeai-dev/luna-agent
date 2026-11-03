"""Fase 5 (FF por INSUFFICIENT, ops_disk): o self-review re-valida a RESPOSTA
reescrita, não só os passos novos.

Achado (bench f20038c, ops_disk r1/r3/team-r1): depois de `validation.started`
o self-review volta ao loop e o modelo reescreve a resposta final SEM passos
novos. `_self_review` só revalidava com `len(task.steps) > n0`, por isso a
task fechava com a validação (e as limitações do `disk_qa`) da resposta
ANTIGA, enquanto `task.result` já era a nova. Em r3 a resposta final passava
o `disk_result` (True) e a persistida citava palavras que já não existiam.

Sem LLM (make_plan/next_action scriptados), RAG, memória nem rede. Regra
M29: verificação obsoleta não se usa; aqui obsoleta é a que descreve uma
resposta que já não é a final.
"""
import unittest

from tests.test_m362_completion import _Base, tearDownModule      # noqa: F401

from agent.contracts import TaskState                              # noqa: E402

PEDIDO = "what is the average of the valor column in vendas.csv?"
VENDAS = b"item,valor\na,50\nb,150\nc,300\nd,99\n"
ERRADA = {"done": True, "result": "A média da coluna valor é 999."}
CERTA = {"done": True, "result": "A média da coluna valor é 149.75."}
CHECK = "dados:vendas.csv#media:valor"


def _check(t, nome):
    return next((c for c in (t.validation or {}).get("checks", []) if c["check"] == nome), None)


class TestReviewRevalidaRespostaReescrita(_Base):

    def test_resposta_corrigida_sem_passos_e_revalidada(self):
        # 1.ª resposta errada -> check de dados False -> FAIL -> self-review;
        # 2.ª resposta certa, sem passos novos. Antes: validação ficava a da
        # resposta errada (check False) com task.result já certo.
        t = self.corre(PEDIDO, [ERRADA, CERTA], {"vendas.csv": VENDAS})
        self.assertEqual(CERTA["result"], t.result, self.resumo(t))
        chk = _check(t, CHECK)
        self.assertIsNotNone(chk, self.resumo(t))
        self.assertTrue(chk["ok"], self.resumo(t))
        self.assertIsNotNone(_check(t, "self-review"), self.resumo(t))
        self.assertEqual(TaskState.COMPLETED, t.status, self.resumo(t))

    def test_resposta_reescrita_para_outra_errada_fica_refutada(self):
        # o sentido inverso: a nova resposta continua errada; a validação
        # tem de descrever ESTA (999 -> 1000), nunca a antiga.
        outra = {"done": True, "result": "A média da coluna valor é 1000."}
        t = self.corre(PEDIDO, [ERRADA, outra], {"vendas.csv": VENDAS})
        self.assertEqual(outra["result"], t.result, self.resumo(t))
        chk = _check(t, CHECK)
        self.assertIsNotNone(chk, self.resumo(t))
        self.assertFalse(chk["ok"], self.resumo(t))
        self.assertIn("1000", chk["detail"], self.resumo(t))
        self.assertNotEqual(TaskState.COMPLETED, t.status, self.resumo(t))

    def test_refutacao_persiste_se_a_resposta_reescrita_nao_e_verificavel(self):
        # 1.ª resposta refutada (check False, claim FAIL); a 2.ª já não tem
        # valor decidível (o check vira limitação). A refutação é informação
        # mais forte do que uma lacuna (verification: gate): a task continua
        # FAILED; reescrever para algo vago não apaga o que foi refutado.
        # (62 testes da suite exigem o mesmo: ex. test_closeout_false_completed.)
        vaga = {"done": True, "result": "Não consegui calcular a média da coluna valor."}
        t = self.corre(PEDIDO, [ERRADA, vaga], {"vendas.csv": VENDAS})
        self.assertEqual(vaga["result"], t.result, self.resumo(t))
        chk = _check(t, CHECK)                       # a refutação fica no ledger, marcada
        self.assertIsNotNone(chk, self.resumo(t))
        self.assertFalse(chk["ok"], self.resumo(t))
        self.assertIn("resposta anterior ao self-review", chk["detail"], self.resumo(t))
        self.assertEqual("FAIL", t.validation["verdict"], self.resumo(t))
        self.assertEqual(TaskState.FAILED, t.status, self.resumo(t))

    def test_apoio_positivo_de_check_desaparecido_nao_conta_refutacao_sim(self):
        # gather_evidence: o re-wrap `claim:validation:X` de um check que a
        # validação ACTUAL já não tem só conta se refutar. Um PASS antigo
        # (resposta anterior) provaria um critério sobre uma resposta que já
        # não existe.
        from agent.contracts import Task
        from agent.epistemic import claim_from_validation
        from agent import verification as verif
        t = Task(request="pedido sintético Fase 5", working_directory="/nonexistent")
        for c in ({"check": "dados:a.csv#media:v", "level": "content", "ok": True},
                  {"check": "dados:b.csv#soma:v", "level": "content", "ok": False}):
            claim_from_validation(t, c, subject=f"{t.request} — {c['check']}")
        t.validation = {"checks": [{"check": "passos sem falha", "level": "execution", "ok": True}]}
        origens = {e["origin"]: e["ok"] for e in verif.gather_evidence(t)}
        self.assertNotIn("claim:validation:dados:a.csv#media:v", origens, origens)
        self.assertIs(origens.get("claim:validation:dados:b.csv#soma:v"), False, origens)
        # sem validação actual, apoio positivo antigo não conta
        t.validation = None
        origens = {e["origin"] for e in verif.gather_evidence(t)}
        self.assertNotIn("claim:validation:dados:a.csv#media:v", origens)

    def test_resposta_igual_sem_passos_nao_revalida(self):
        # nada mudou no review (mesma resposta, zero passos): a validação
        # fica como estava, sem check `self-review` inventado.
        t = self.corre(PEDIDO, [ERRADA, ERRADA], {"vendas.csv": VENDAS})
        self.assertEqual(ERRADA["result"], t.result, self.resumo(t))
        self.assertIsNone(_check(t, "self-review"), self.resumo(t))
        self.assertFalse(_check(t, CHECK)["ok"], self.resumo(t))
        self.assertNotEqual(TaskState.COMPLETED, t.status, self.resumo(t))


if __name__ == "__main__":
    unittest.main()

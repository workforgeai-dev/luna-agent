"""PHASE A.2 — autoridade de promoção no PONTO DE MUTAÇÃO (2026-09-30).

O gate de promoção a ACTIVE vivia só no chamador (skill_governance). Um
set_status(ACTIVE) directo — bug, caminho futuro, skill importada não confiável —
elevava um CANDIDATE sem prova. Estes testes exercem o `set_status`/`inspect`
REAIS de agent/skills.py com um writer em memória (sem Qdrant): a camada de
armazenamento recusa a promoção sem a evidência exigida, e a promoção legítima
(>= ACTIVATION_THRESHOLD sucessos, 0 falhas, validação declarada) passa.
"""
import os
import unittest

os.environ.setdefault("AI_MEMORY", "0")
os.environ.setdefault("AI_DOCUMENTS", "0")
os.environ.setdefault("AI_RAG", "0")

from agent.skills import SkillRegistry, SkillError, ACTIVATION_THRESHOLD  # noqa: E402


class _MemWriter:
    """Writer em memória com a superfície que SkillRegistry.set_status/inspect usam."""

    def __init__(self):
        self.points: dict = {}

    def scroll(self, collection, flt, limit=1, with_vector=False):
        want = {c["key"]: c["match"]["value"] for c in flt.get("must", [])}
        out = [p for p in self.points.values()
               if all(p.get("payload", {}).get(k) == v for k, v in want.items())]
        return out[:limit]

    def upsert(self, collection, pts):
        for p in pts:
            self.points[p["id"]] = p


def _reg_com(payload: dict | None) -> SkillRegistry:
    reg = SkillRegistry.__new__(SkillRegistry)
    reg.collection = "ai_skills"
    reg.writer = _MemWriter()
    if payload is not None:
        reg.writer.points["pt"] = {"id": "pt", "vector": [0.0], "payload": payload}
    return reg


def _cand(**over) -> dict:
    p = {"skill_id": "s1", "project_id": "p", "status": "CANDIDATE",
         "success_count": ACTIVATION_THRESHOLD, "failure_count": 0,
         "validation": "critério declarado"}
    p.update(over)
    return p


class PromocaoAutoridade(unittest.TestCase):
    def test_sucessos_insuficientes_recusado(self):
        reg = _reg_com(_cand(success_count=ACTIVATION_THRESHOLD - 1))
        with self.assertRaises(SkillError):
            reg.set_status("s1", "p", "ACTIVE")
        self.assertEqual(reg.writer.points["pt"]["payload"]["status"], "CANDIDATE")

    def test_com_falha_registada_recusado(self):
        reg = _reg_com(_cand(failure_count=1))
        with self.assertRaises(SkillError):
            reg.set_status("s1", "p", "ACTIVE")

    def test_sem_validacao_recusado(self):
        reg = _reg_com(_cand(validation=""))
        with self.assertRaises(SkillError):
            reg.set_status("s1", "p", "ACTIVE")

    def test_validacao_so_espacos_recusado(self):
        reg = _reg_com(_cand(validation="   "))
        with self.assertRaises(SkillError):
            reg.set_status("s1", "p", "ACTIVE")

    def test_promocao_legitima_passa(self):
        reg = _reg_com(_cand())
        out = reg.set_status("s1", "p", "ACTIVE")
        self.assertIsNotNone(out)
        self.assertEqual(out["status"], "ACTIVE")
        self.assertEqual(reg.writer.points["pt"]["payload"]["status"], "ACTIVE")

    def test_transicao_nao_active_nao_exige_evidencia(self):
        # despromover/retirar nunca é bloqueado pela falta de prova de promoção.
        reg = _reg_com(_cand(success_count=0, validation=""))
        out = reg.set_status("s1", "p", "DEPRECATED")
        self.assertEqual(out["status"], "DEPRECATED")

    def test_skill_inexistente_devolve_none(self):
        reg = _reg_com(None)
        self.assertIsNone(reg.set_status("s1", "p", "ACTIVE"))


if __name__ == "__main__":
    unittest.main()

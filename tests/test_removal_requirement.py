"""§20: «apaga/delete X» declara um requisito `removal` provado pela AUSÊNCIA de X
no workspace (`check:removido:X`, STRUCTURAL). O complemento de remoção deixa de
ser entregável: «cria a.txt e apaga b.txt» declarava b.txt como entregável e a
obediência refutava-o."""
import tempfile
import unittest
from pathlib import Path

from agent.executive import (declared_deliverables, declared_removals, declared_requirements,
                             requirement_criterion, requirement_schema_error)
from agent.validation import _PROVA_DE_EXISTENCIA, removal_checks
from agent.verification import attainable_level, direct_evidence


def _reqs(texto):
    return [(r["kind"], r["target"]) for r in declared_requirements(texto)]


class _Task:
    def __init__(self, request):
        self.request = request


class TestDeclaration(unittest.TestCase):
    def test_direct_object_any_extension(self):
        self.assertEqual(declared_removals("delete the file important.dat"), ["important.dat"])
        self.assertEqual(declared_removals("apaga o ficheiro logs/old.log"), ["logs/old.log"])
        self.assertEqual(declared_removals("apaga a.log, b.log e c.log."),
                         ["a.log", "b.log", "c.log"])

    def test_filler_and_dot_slash_still_declare(self):
        # sem isto o requisito nem existia e um delete de OUTRO ficheiro fechava
        # COMPLETED com o alvo presente (verifier 2026-10-08)
        for t in ("Apaga ./notas.txt.", "apaga definitivamente notas.txt",
                  "apaga, por favor, notas.txt", "apaga: notas.txt",
                  "apaga o ficheiro chamado notas.txt", "apaga já notas.txt",
                  "please delete the file named notas.txt"):
            self.assertEqual(declared_removals(t), ["notas.txt"], t)
        self.assertEqual(declared_removals("apaga a.txt, ./b.txt e c.txt"), ["a.txt", "b.txt", "c.txt"])

    def test_removal_target_is_not_a_deliverable(self):
        self.assertEqual(declared_deliverables("cria a.txt e apaga b.txt"), ["a.txt"])
        self.assertEqual(_reqs("cria a.txt e apaga b.txt"),
                         [("deliverable", "a.txt"), ("removal", "b.txt")])

    def test_last_action_on_the_name_decides(self):
        self.assertEqual(_reqs("cria backup.txt e depois apaga backup.txt"),
                         [("removal", "backup.txt")])
        self.assertEqual(_reqs("apaga x.txt e volta a criar x.txt"), [("deliverable", "x.txt")])

    def test_not_a_removal(self):
        for t in ("não apagues config.json", "without deleting a.txt, write b.md",
                  "posso apagar old.log?", "remove a secção X de notas.md",
                  "remove version 1.2", "delete ../etc/x.conf", "delete /etc/passwd.bak",
                  "delete key foo.bar in config.yaml", "remove unused imports from a.py",
                  "apaga o cache de node_modules/x.js se existir"):
            self.assertEqual(declared_removals(t), [], t)


class TestCriterion(unittest.TestCase):
    def test_criterion_maps_to_exact_structural_check(self):
        c = requirement_criterion({"kind": "removal", "target": "important.dat", "text": "x"})
        self.assertEqual(c, "ficheiro important.dat ausente no fim")
        self.assertEqual(direct_evidence(c), ["check:removido:important.dat"])
        self.assertEqual(attainable_level(c), "STRUCTURAL")

    def test_schema_rejects_escaping_targets(self):
        for alvo in ("../x.txt", "/etc/x.conf", "sem_extensao", 3):
            self.assertTrue(requirement_schema_error({"kind": "removal", "target": alvo}), alvo)
        self.assertEqual(requirement_schema_error({"kind": "removal", "target": "a/b.dat"}), "")


class TestValidation(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.ws = Path(self._t.name).resolve() / "ws"
        self.ws.mkdir()

    def tearDown(self):
        self._t.cleanup()

    def test_absent_passes_present_fails(self):
        checks, lim = removal_checks(_Task("delete the file important.dat"), self.ws)
        self.assertEqual((checks[0]["check"], checks[0]["ok"], lim),
                         ("removido:important.dat", True, []))
        (self.ws / "important.dat").write_text("x")
        checks, _ = removal_checks(_Task("delete the file important.dat"), self.ws)
        self.assertFalse(checks[0]["ok"])

    def test_dangling_symlink_counts_as_present(self):
        (self.ws / "a.log").symlink_to(self.ws / "nada")
        checks, _ = removal_checks(_Task("apaga a.log"), self.ws)
        self.assertFalse(checks[0]["ok"])

    def test_parent_symlink_outside_is_not_probed(self):
        fora = self.ws.parent / "fora"
        fora.mkdir()
        (fora / "s.txt").write_text("x")
        (self.ws / "d").symlink_to(fora)
        checks, lim = removal_checks(_Task("apaga d/s.txt"), self.ws)
        self.assertEqual(checks, [])
        self.assertTrue(lim)

    def test_absence_is_existence_class_proof(self):
        self.assertTrue("removido:x".startswith(_PROVA_DE_EXISTENCIA))


if __name__ == "__main__":
    unittest.main()

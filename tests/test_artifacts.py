"""Testes de artefactos e workspaces (offline, stdlib unittest)."""
import tempfile
import unittest
from pathlib import Path

from agent.artifacts import (Artifact, ArtifactStatus, ArtifactStore, ArtifactType,
                             classify_artifact, validate_artifact)
from agent.workspace import WorkspaceManager, safe_project_dirname


class TestClassify(unittest.TestCase):
    def test_by_extension(self):
        self.assertEqual(classify_artifact("a.py"), ArtifactType.CODE)
        self.assertEqual(classify_artifact("r.docx"), ArtifactType.DOCUMENT)
        self.assertEqual(classify_artifact("s.xlsx"), ArtifactType.SPREADSHEET)
        self.assertEqual(classify_artifact("x.unknown"), ArtifactType.OTHER)


class TestWorkspaceIsolation(unittest.TestCase):
    def test_safe_dirname_blocks_traversal(self):
        self.assertNotIn("/", safe_project_dirname("../../etc/passwd"))
        self.assertNotIn("..", safe_project_dirname(".."))
        self.assertTrue(safe_project_dirname("").startswith("default-"))
        self.assertTrue(safe_project_dirname("/").startswith("default-"))

    def test_safe_dirname_no_collision(self):
        # dois project_id distintos que saneiam para o mesmo texto NÃO colidem
        self.assertNotEqual(safe_project_dirname("foo/bar"), safe_project_dirname("foo_bar"))
        self.assertNotEqual(safe_project_dirname("a b"), safe_project_dirname("a_b"))
        # determinístico
        self.assertEqual(safe_project_dirname("alpha"), safe_project_dirname("alpha"))

    def test_workspace_confined(self):
        with tempfile.TemporaryDirectory() as td:
            wm = WorkspaceManager(Path(td) / "projects")
            d = wm.ensure("../../escape").root
            self.assertTrue(str(d.resolve()).startswith(str((Path(td) / "projects").resolve())))

    def test_distinct_projects_distinct_dirs(self):
        with tempfile.TemporaryDirectory() as td:
            wm = WorkspaceManager(Path(td))
            self.assertNotEqual(wm.get("alpha").root, wm.get("beta").root)


class TestArtifactStore(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.mkdtemp()
        root = Path(self.td) / "artifacts"
        self.store = ArtifactStore("alpha", root, root / "index.json")
        self.src = Path(self.td) / "src.txt"
        self.src.write_text("conteúdo do artefacto")

    def test_register_copies_into_workspace(self):
        art = self.store.register_file(self.src, task_id="t1")
        p = self.store.path_of(art.id)
        self.assertTrue(p.is_file())
        self.assertIn("artifacts", str(p))                 # cópia canónica no workspace
        self.assertEqual(art.status, ArtifactStatus.CREATED.value)
        self.assertEqual(art.size, len("conteúdo do artefacto".encode()))

    def test_name_traversal_sanitized(self):
        art = self.store.register_file(self.src, task_id="t1", name="../../evil.txt")
        self.assertNotIn("..", art.rel_path)               # nome humano não escapa
        self.assertTrue(self.store.path_of(art.id).is_file())

    def test_secret_in_name_redacted(self):
        art = self.store.register_file(self.src, task_id="t1",
                                       name="ghp_ABCDEFghijkl0123456789ABCDEFghij.txt")
        self.assertNotIn("ghp_ABCDEF", art.name)

    def test_confine_rejects_escape(self):
        with self.assertRaises(ValueError):
            self.store._confine("../../../etc/passwd")

    def test_cross_project_isolation(self):
        art = self.store.register_file(self.src, task_id="t1")
        other = ArtifactStore("beta", Path(self.td) / "artifacts", Path(self.td) / "artifacts" / "index.json")
        self.assertIsNone(other.get(art.id))               # beta partilha índice mas filtra project_id
        self.assertIsNone(other.path_of(art.id))

    def test_versioning(self):
        a1 = self.store.register_file(self.src, task_id="t1", name="report.md")
        a2 = self.store.register_file(self.src, task_id="t1", name="report.md")
        self.assertEqual(a1.version, 1)
        self.assertEqual(a2.version, 2)
        self.assertEqual(a1.logical_id, a2.logical_id)
        self.assertEqual([a.version for a in self.store.versions(a1.logical_id)], [1, 2])

    def test_validate_and_status(self):
        art = self.store.register_file(self.src, task_id="t1")
        v = validate_artifact(art, self.store.path_of(art.id))
        self.assertEqual(v["verdict"], "PASS")
        self.assertTrue(self.store.set_status(art.id, ArtifactStatus.VALIDATED.value, v))
        self.assertEqual(self.store.get(art.id).status, ArtifactStatus.VALIDATED.value)

    def test_validate_detects_tamper(self):
        art = self.store.register_file(self.src, task_id="t1")
        self.store.path_of(art.id).write_text("adulterado")   # muda o conteúdo -> sha não bate
        v = validate_artifact(art, self.store.path_of(art.id))
        self.assertEqual(v["verdict"], "FAIL")

    def test_remove_no_ghost(self):
        art = self.store.register_file(self.src, task_id="t1")
        p = self.store.path_of(art.id)
        self.assertTrue(self.store.remove(art.id))
        self.assertFalse(p.is_file())                       # ficheiro removido
        self.assertNotIn(art.id, [a.id for a in self.store.list()])  # fora da listagem ativa
        self.assertEqual(self.store.get(art.id).status, ArtifactStatus.DELETED.value)

    def test_code_artifact_py_compile(self):
        code = Path(self.td) / "m.py"
        code.write_text("def f():\n    return 1\n")
        art = self.store.register_file(code, task_id="t1")
        self.assertEqual(art.type, ArtifactType.CODE.value)
        v = validate_artifact(art, self.store.path_of(art.id))
        self.assertTrue(any(c["check"] == "py_compile" and c["ok"] for c in v["checks"]))


if __name__ == "__main__":
    unittest.main()

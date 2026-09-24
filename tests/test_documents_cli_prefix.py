"""`ai documents list` mostra 12 caracteres do id; remove/inspect exigiam o id
completo e respondiam "não encontrado" ao id mostrado (smoke real 2026-09-24)."""
import unittest
from unittest import mock

from agent import documents_cli

FULL = "b9d92518-3eee-589d-b4b1-aac6092ebe2c"


class _FakeStore:
    def __init__(self):
        self.removed = []

    def list(self, pid):
        return [{"document_id": FULL}, {"document_id": "c0ffee00-0000"}]

    def remove(self, doc_id, pid):
        self.removed.append(doc_id)
        return doc_id == FULL


class TestDocumentIdPrefix(unittest.TestCase):
    def _remove(self, doc_id):
        st = _FakeStore()
        with mock.patch.object(documents_cli, "_store", return_value=st):
            rc = documents_cli.main(["--project", "px", "remove", doc_id])
        return rc, st.removed

    def test_displayed_prefix_resolves(self):
        self.assertEqual(self._remove(FULL[:12]), (0, [FULL]))

    def test_full_id_still_works(self):
        self.assertEqual(self._remove(FULL), (0, [FULL]))

    def test_empty_id_never_resolves(self):
        """Verifier 2026-09-24: `remove "$ID"` com $ID vazio casava todos os ids."""
        st = _FakeStore()
        st.list = lambda pid: [{"document_id": FULL}]
        with mock.patch.object(documents_cli, "_store", return_value=st):
            rc = documents_cli.main(["--project", "px", "remove", ""])
        self.assertEqual((rc, st.removed), (1, [""]))

    def test_unknown_prefix_not_found(self):
        self.assertEqual(self._remove("zzzz"), (1, ["zzzz"]))


if __name__ == "__main__":
    unittest.main()

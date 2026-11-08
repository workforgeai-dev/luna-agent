"""STRICT: duas observações independentes do mesmo conteúdo.

O check de validation lê o workspace. O segundo caminho lê a cópia registada
no ArtifactStore; só conta quando o SHA coincide com o ref do check.
"""
from __future__ import annotations

import hashlib
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from agent import validation as V
from agent import verification as Ver


class _Store:
    def __init__(self, art, path):
        self.art, self.path = art, path

    def get(self, aid):
        return self.art if aid == self.art.id else None

    def path_of(self, aid):
        return self.path if aid == self.art.id else None


class TestStrictIndependentEvidence(unittest.TestCase):
    def test_dois_caminhos_independentes_verificam_o_mesmo_conteudo(self):
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            p = ws / "report_a.md"
            p.write_text("alpha=11", encoding="utf-8")
            sha = hashlib.sha256(p.read_bytes()).hexdigest()
            art = SimpleNamespace(id="art-a", name="report_a.md", sha256=sha)
            art.to_dict = lambda: {"id": art.id, "name": art.name, "sha256": art.sha256,
                                   "size": p.stat().st_size, "type": "DOCUMENT"}
            store = _Store(art, p)
            t = SimpleNamespace(
                id="t1", request='Cria report_a.md com o texto "alpha=11".',
                working_directory=str(ws), artifact_ids=["art-a"],
                validation={"checks": [{"check": "conteudo:report_a.md#has_text:alpha_11",
                                        "ok": True, "ref": sha}]}, context={})
            t.validation["response_ref"] = Ver.response_ref(t)
            ev = V.artifact_content_evidence(t, store)
            self.assertEqual(len(ev), 1)
            self.assertEqual(ev[0]["origin"],
                             "artifact-conteudo:report_a.md#has_text:alpha_11")
            all_ev = Ver.gather_evidence(t, artifact_store=store)
            self.assertIn(ev[0]["origin"], [e["origin"] for e in all_ev])
            r = Ver.verify_goal(
                t, ["conteúdo de report_a.md satisfaz [has_text:alpha_11]"],
                all_ev, depth="HIGH")
            self.assertEqual(r["status"], "VERIFIED", r)
            self.assertTrue(r["independent"])

    def test_hash_diferente_nao_produz_segundo_caminho(self):
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            p = ws / "report_a.md"
            p.write_text("alpha=11", encoding="utf-8")
            sha = hashlib.sha256(p.read_bytes()).hexdigest()
            art = SimpleNamespace(id="art-a", name="report_a.md", sha256="0" * 64)
            t = SimpleNamespace(
                id="t1", request='Cria report_a.md com o texto "alpha=11".',
                working_directory=str(ws), artifact_ids=["art-a"],
                validation={"checks": [{"check": "conteudo:report_a.md#has_text:alpha_11",
                                        "ok": True, "ref": sha}]}, context={})
            self.assertEqual(V.artifact_content_evidence(t, _Store(art, p)), [])


if __name__ == "__main__":
    unittest.main()


class TestReferenceObligation(unittest.TestCase):
    def test_referencias_viram_obrigacao_de_conteudo(self):
        from agent.executive import content_obligations
        req = ('Cria summary.md com o texto "total=66 proof=independent". '
               'O summary.md deve conter literalmente os nomes report_a.md, '
               'report_b.md e report_c.md.')
        obrigacoes = content_obligations(req)
        regras = {o["rule"] for o in obrigacoes if o["target"] == "summary.md"}
        self.assertIn("has_text:report_a_md+has_text:report_b_md+has_text:report_c_md",
                      regras)


class TestStrictTOCTOU(unittest.TestCase):
    def _task(self, ws, sha):
        p = ws / "report_a.md"
        p.write_text("alpha=11", encoding="utf-8")
        t = SimpleNamespace(
            id="t1", request='Cria report_a.md com o texto "alpha=11".',
            working_directory=str(ws), artifact_ids=["art-a"],
            validation={"checks": [{"check": "conteudo:report_a.md#has_text:alpha_11",
                                    "ok": True, "ref": sha}]}, context={})
        t.validation["response_ref"] = Ver.response_ref(t)
        return t

    def test_workspace_mudou_depois_do_check_a_nao_ha_caminho_b(self):
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            p = ws / "report_a.md"
            p.write_text("alpha=11", encoding="utf-8")
            sha = hashlib.sha256(p.read_bytes()).hexdigest()
            t = self._task(ws, sha)
            p.write_text("alpha=99", encoding="utf-8")
            art = SimpleNamespace(id="art-a", name="report_a.md", sha256=sha, task_id="t1")
            art.to_dict = lambda: {"id": art.id, "name": art.name, "sha256": art.sha256,
                                   "size": p.stat().st_size, "type": "DOCUMENT"}
            self.assertEqual(V.artifact_content_evidence(t, _Store(art, p)), [])

    def test_copia_do_store_mudou_nao_ha_caminho_b(self):
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            p = ws / "report_a.md"
            p.write_text("alpha=11", encoding="utf-8")
            sha = hashlib.sha256(p.read_bytes()).hexdigest()
            t = self._task(ws, sha)
            copia = ws / "copy.md"
            copia.write_text("alpha=99", encoding="utf-8")
            art = SimpleNamespace(id="art-a", name="report_a.md", sha256=sha, task_id="t1")
            art.to_dict = lambda: {"id": art.id, "name": art.name, "sha256": art.sha256,
                                   "size": 8, "type": "DOCUMENT"}
            self.assertEqual(V.artifact_content_evidence(t, _Store(art, copia)), [])

    def test_artefacto_de_outra_task_nao_ha_caminho_b(self):
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            p = ws / "report_a.md"
            p.write_text("alpha=11", encoding="utf-8")
            sha = hashlib.sha256(p.read_bytes()).hexdigest()
            t = self._task(ws, sha)
            art = SimpleNamespace(id="art-a", name="report_a.md", sha256=sha, task_id="outra")
            art.to_dict = lambda: {"id": art.id, "name": art.name, "sha256": art.sha256,
                                   "size": 8, "type": "DOCUMENT"}
            self.assertEqual(V.artifact_content_evidence(t, _Store(art, p)), [])


class _RaceStore(_Store):
    def __init__(self, art, path, callback):
        super().__init__(art, path)
        self.callback = callback

    def path_of(self, aid):
        self.callback()
        return super().path_of(aid)


class TestStrictTOCTOURace(unittest.TestCase):
    def test_alteracao_durante_path_of_nao_emite_caminho_b(self):
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            p = ws / "report_a.md"
            p.write_text("alpha=11", encoding="utf-8")
            sha = hashlib.sha256(p.read_bytes()).hexdigest()
            copia = ws / "copia.md"
            copia.write_text("alpha=11", encoding="utf-8")
            t = SimpleNamespace(
                id="t1", request='Cria report_a.md com o texto "alpha=11".',
                working_directory=str(ws), artifact_ids=["art-a"],
                validation={"checks": [{"check": "conteudo:report_a.md#has_text:alpha_11",
                                        "ok": True, "ref": sha}]}, context={})
            t.validation["response_ref"] = Ver.response_ref(t)
            art = SimpleNamespace(id="art-a", name="report_a.md", sha256=sha, task_id="t1")
            art.to_dict = lambda: {"id": art.id, "name": art.name, "sha256": art.sha256,
                                   "size": 8, "type": "DOCUMENT"}
            store = _RaceStore(art, copia, lambda: p.write_text("alpha=99", encoding="utf-8"))
            self.assertEqual(V.artifact_content_evidence(t, store), [])


class TestStrictSubpasta(unittest.TestCase):
    def test_alvo_em_subpasta_produz_caminho_b(self):
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            (ws / "out").mkdir()
            p = ws / "out" / "report_a.md"
            p.write_text("alpha=11", encoding="utf-8")
            sha = hashlib.sha256(p.read_bytes()).hexdigest()
            t = SimpleNamespace(
                id="t1", request='Cria report_a.md com o texto "alpha=11".',
                working_directory=str(ws), artifact_ids=["art-a"],
                validation={"checks": [{"check": "conteudo:report_a.md#has_text:alpha_11",
                                        "ok": True, "ref": sha}]}, context={})
            t.validation["response_ref"] = Ver.response_ref(t)
            art = SimpleNamespace(id="art-a", name="report_a.md", sha256=sha, task_id="t1")
            art.to_dict = lambda: {"id": art.id, "name": art.name, "sha256": art.sha256,
                                   "size": 8, "type": "DOCUMENT"}
            self.assertEqual(len(V.artifact_content_evidence(t, _Store(art, p))), 1)


class TestStrictTOCTOUAdversarial(unittest.TestCase):
    def _task(self, ws):
        p = ws / "report_a.md"
        p.write_text("alpha=11", encoding="utf-8")
        sha = hashlib.sha256(p.read_bytes()).hexdigest()
        t = SimpleNamespace(
            id="t1", request='Cria report_a.md com o texto "alpha=11".',
            working_directory=str(ws), artifact_ids=["art-a"],
            validation={"checks": [{"check": "conteudo:report_a.md#has_text:alpha_11",
                                    "ok": True, "ref": sha}]}, context={})
        t.validation["response_ref"] = Ver.response_ref(t)
        art = SimpleNamespace(id="art-a", name="report_a.md", sha256=sha, task_id="t1")
        art.to_dict = lambda: {"id": art.id, "name": art.name, "sha256": art.sha256,
                               "size": 8, "type": "DOCUMENT"}
        return p, art

    def test_eliminacao_apos_check_a(self):
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            p, art = self._task(ws)
            p.unlink()
            self.assertEqual(V.artifact_content_evidence(
                SimpleNamespace(id="t1", request='Cria report_a.md com o texto "alpha=11".',
                                working_directory=str(ws), artifact_ids=["art-a"],
                                validation={"checks": [{"check": "conteudo:report_a.md#has_text:alpha_11",
                                                        "ok": True, "ref": art.sha256}]}, context={}),
                _Store(art, p)), [])

    def test_substituicao_atomica_apos_check_a(self):
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            p, art = self._task(ws)
            tmp = ws / "tmp.md"
            tmp.write_text("alpha=99", encoding="utf-8")
            os.replace(tmp, p)
            t = SimpleNamespace(id="t1", request='Cria report_a.md com o texto "alpha=11".',
                                working_directory=str(ws), artifact_ids=["art-a"],
                                validation={"checks": [{"check": "conteudo:report_a.md#has_text:alpha_11",
                                                        "ok": True, "ref": art.sha256}]}, context={})
            self.assertEqual(V.artifact_content_evidence(t, _Store(art, p)), [])

    def test_retarget_de_symlink_apos_check_a(self):
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            p, art = self._task(ws)
            outro = ws / "outro.md"
            outro.write_text("alpha=99", encoding="utf-8")
            p.unlink()
            p.symlink_to(outro)
            t = SimpleNamespace(id="t1", request='Cria report_a.md com o texto "alpha=11".',
                                working_directory=str(ws), artifact_ids=["art-a"],
                                validation={"checks": [{"check": "conteudo:report_a.md#has_text:alpha_11",
                                                        "ok": True, "ref": art.sha256}]}, context={})
            self.assertEqual(V.artifact_content_evidence(t, _Store(art, p)), [])

    def test_symlink_para_fora_do_workspace(self):
        with tempfile.TemporaryDirectory() as td, tempfile.TemporaryDirectory() as out:
            ws = Path(td)
            alvo = Path(out) / "fora.md"
            alvo.write_text("alpha=11", encoding="utf-8")
            p, art = self._task(ws)
            p.unlink()
            p.symlink_to(alvo)
            t = SimpleNamespace(id="t1", request='Cria report_a.md com o texto "alpha=11".',
                                working_directory=str(ws), artifact_ids=["art-a"],
                                validation={"checks": [{"check": "conteudo:report_a.md#has_text:alpha_11",
                                                        "ok": True, "ref": art.sha256}]}, context={})
            self.assertEqual(V.artifact_content_evidence(t, _Store(art, p)), [])

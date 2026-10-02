"""CE-4: TaskStore.save durável contra falha de energia.

Ordem exigida: escrever tmp -> fsync(tmp) -> os.replace -> fsync(directório).
Falha real de fsync propaga (nunca se reporta gravação durável que não houve);
fsync de directório "não suportado" degrada com DurabilityUnavailable, sem
esconder erros de escrita. O tmp nunca fica para trás."""
from __future__ import annotations

import errno
import json
import os
import stat
import tempfile
import unittest
import warnings
from pathlib import Path
from unittest import mock

from agent import persistence
from agent.contracts import Task
from agent.persistence import DurabilityUnavailable, TaskStore

_real_fsync = os.fsync
_real_replace = os.replace


def _is_dir(fd: int) -> bool:
    return stat.S_ISDIR(os.fstat(fd).st_mode)


class _Base(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.dir = Path(self._td.name)
        self.store = TaskStore(self.dir)
        self.task = Task(request="ce4", working_directory=str(self.dir))

    def tearDown(self):
        self._td.cleanup()

    def tmp_files(self):
        return list(self.dir.glob("*.tmp"))


class TestOrdering(_Base):
    def test_data_fsync_before_replace_dir_fsync_after(self):
        log = []

        def fsync(fd):
            if _is_dir(fd):
                log.append("fsync_dir")
            else:
                # no momento do fsync o conteúdo já tem de estar todo no fd
                size = os.fstat(fd).st_size
                log.append(("fsync_file", size))
            return _real_fsync(fd)

        def replace(src, dst):
            log.append("replace")
            return _real_replace(src, dst)

        self.store._key()          # L6: a chave do selo cria-se (e fsync) fora da medição
        with mock.patch.object(persistence.os, "fsync", side_effect=fsync), \
             mock.patch.object(persistence.os, "replace", side_effect=replace):
            self.store.save(self.task)

        kinds = [e if isinstance(e, str) else e[0] for e in log]
        # L6: a cabeça de revisão escreve-se DEPOIS do rename durável, com a mesma
        # disciplina (fsync do tmp -> replace -> fsync do directório): uma cabeça
        # perdida numa falha de energia desligava o anti-replay até ao save seguinte
        self.assertEqual(kinds, ["fsync_file", "replace", "fsync_dir",
                                 "fsync_file", "replace", "fsync_dir"])
        final = self.dir / f"{self.task.id}.json"
        self.assertEqual(log[0][1], final.stat().st_size)   # flush antes do fsync
        self.assertTrue(self.store.dir_durable)
        self.assertEqual(self.tmp_files(), [])


class TestFailures(_Base):
    def test_data_fsync_failure_raises_no_replace_tmp_cleaned(self):
        replace = mock.Mock(side_effect=_real_replace)

        def fsync(fd):
            if _is_dir(fd):
                return _real_fsync(fd)
            raise OSError(errno.EIO, "I/O error")

        with mock.patch.object(persistence.os, "fsync", side_effect=fsync), \
             mock.patch.object(persistence.os, "replace", replace):
            with self.assertRaises(OSError) as cm:
                self.store.save(self.task)
        self.assertEqual(cm.exception.errno, errno.EIO)
        replace.assert_not_called()
        self.assertFalse((self.dir / f"{self.task.id}.json").exists())
        self.assertEqual(self.tmp_files(), [])

    def test_data_fsync_failure_keeps_previous_version(self):
        self.task.title = "v1"
        self.store.save(self.task)
        self.task.title = "v2"

        def fsync(fd):
            if _is_dir(fd):
                return _real_fsync(fd)
            raise OSError(errno.EIO, "I/O error")

        with mock.patch.object(persistence.os, "fsync", side_effect=fsync):
            with self.assertRaises(OSError):
                self.store.save(self.task)
        self.assertEqual(self.store.load(self.task.id).title, "v1")
        self.assertEqual(self.tmp_files(), [])

    def test_dir_fsync_real_error_propagates(self):
        def fsync(fd):
            if _is_dir(fd):
                raise OSError(errno.EIO, "I/O error")
            return _real_fsync(fd)

        with mock.patch.object(persistence.os, "fsync", side_effect=fsync):
            with self.assertRaises(OSError) as cm:
                self.store.save(self.task)
        self.assertEqual(cm.exception.errno, errno.EIO)
        self.assertEqual(self.tmp_files(), [])

    def test_dir_fsync_unsupported_degrades_explicitly(self):
        def fsync(fd):
            if _is_dir(fd):
                raise OSError(errno.EINVAL, "Invalid argument")
            return _real_fsync(fd)

        with mock.patch.object(persistence.os, "fsync", side_effect=fsync):
            with warnings.catch_warnings(record=True) as w:
                warnings.simplefilter("always")
                self.store.save(self.task)
                self.store.save(self.task)
        self.assertFalse(self.store.dir_durable)
        self.assertEqual(sum(issubclass(x.category, DurabilityUnavailable) for x in w), 1)
        self.assertEqual(self.store.load(self.task.id).id, self.task.id)
        self.assertEqual(self.tmp_files(), [])

    def test_replace_failure_cleans_tmp_and_skips_dir_fsync(self):
        dir_fsyncs = []

        def fsync(fd):
            if _is_dir(fd):
                dir_fsyncs.append(fd)
            return _real_fsync(fd)

        with mock.patch.object(persistence.os, "fsync", side_effect=fsync), \
             mock.patch.object(persistence.os, "replace",
                               side_effect=OSError(errno.EXDEV, "cross-device")):
            with self.assertRaises(OSError):
                self.store.save(self.task)
        self.assertEqual(dir_fsyncs, [])
        self.assertEqual(self.tmp_files(), [])

    def test_dir_fd_closed_even_on_error(self):
        closed = []
        real_close = os.close

        def close(fd):
            closed.append(fd)
            return real_close(fd)

        def fsync(fd):
            if _is_dir(fd):
                raise OSError(errno.EIO, "I/O error")
            return _real_fsync(fd)

        opened = []
        real_open = os.open

        def open_(path, flags, *a):
            fd = real_open(path, flags, *a)
            if _is_dir(fd):
                opened.append(fd)
            return fd

        with mock.patch.object(persistence.os, "fsync", side_effect=fsync), \
             mock.patch.object(persistence.os, "open", side_effect=open_), \
             mock.patch.object(persistence.os, "close", side_effect=close):
            with self.assertRaises(OSError):
                self.store.save(self.task)
        self.assertEqual(len(opened), 1)
        self.assertIn(opened[0], closed)


class TestLoadUnchanged(_Base):
    def test_roundtrip_and_serialization(self):
        self.task.title = "título ç"
        self.store.save(self.task)
        raw = (self.dir / f"{self.task.id}.json").read_text()
        sel = json.loads(raw).pop("checkpoint")        # L6: selo ao lado do mesmo conteúdo
        self.assertEqual(sel["revision"], 1)
        self.assertEqual(raw, json.dumps({"schema": persistence.SCHEMA_VERSION,
                                          "task": self.task.to_dict(), "checkpoint": sel},
                                         ensure_ascii=False, indent=2))
        self.assertEqual(self.store.load(self.task.id).to_dict(), self.task.to_dict())
        self.assertEqual(self.store.list_ids(), [self.task.id])

    def test_missing_and_corrupt(self):
        self.assertIsNone(self.store.load("abc123"))
        (self.dir / "abc123.json").write_text("{nope")
        self.assertIsNone(self.store.load("abc123"))


if __name__ == "__main__":
    unittest.main()

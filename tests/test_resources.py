"""Testes de agent/resources.py (missão M21). read_local_resources() faz I/O
real (os.getloadavg/proc/meminfo/shutil.disk_usage) — testado aqui só por
TIPO/RANGE (a máquina de teste é a fonte da verdade, nunca mockada para os
valores em si); a lógica PURA (ResourceState.requirement_class_fits(),
_read_meminfo() parsing) é testada determinística e isoladamente."""
import unittest
from unittest import mock

from agent.resources import (
    REQUIREMENT_CLASS, ResourceState, _read_meminfo, read_local_resources,
)


class TestResourceStateFits(unittest.TestCase):
    def test_unknown_requirement_class_fits_none(self):
        st = ResourceState(available=True, memory_available_gb=20.0)
        self.assertIsNone(st.requirement_class_fits("NOT_A_CLASS"))

    def test_no_memory_reading_is_unknown_never_pass_or_fail(self):
        st = ResourceState(available=False)
        for cls in REQUIREMENT_CLASS:
            self.assertIsNone(st.requirement_class_fits(cls))

    def test_plenty_of_headroom_fits_all_classes(self):
        st = ResourceState(available=True, memory_available_gb=40.0)
        for cls in REQUIREMENT_CLASS:
            self.assertTrue(st.requirement_class_fits(cls))

    def test_tight_headroom_fits_low_not_high(self):
        st = ResourceState(available=True, memory_available_gb=3.0)
        self.assertTrue(st.requirement_class_fits("LOW"))
        self.assertFalse(st.requirement_class_fits("HIGH"))

    def test_to_dict_has_all_fields(self):
        st = ResourceState(available=True, cpu_count=8, load1=0.5,
                           memory_total_gb=16.0, memory_available_gb=8.0, disk_free_gb=100.0)
        d = st.to_dict()
        self.assertEqual(d["cpu_count"], 8)
        self.assertEqual(d["source"], "resources:local")


class TestReadMeminfo(unittest.TestCase):
    def test_parses_real_proc_meminfo(self):
        # sem mock: /proc/meminfo é real nesta plataforma Linux — só valida
        # forma (2 floats positivos, total >= available), nunca o valor exacto.
        result = _read_meminfo()
        self.assertIsNotNone(result)
        total, available = result
        self.assertGreater(total, 0)
        self.assertGreaterEqual(total, available)

    def test_missing_fields_returns_none(self):
        fake = "SomeOtherField:    12345 kB\n"
        with mock.patch("builtins.open", mock.mock_open(read_data=fake)):
            self.assertIsNone(_read_meminfo())

    def test_unreadable_file_returns_none(self):
        with mock.patch("builtins.open", side_effect=OSError("no such file")):
            self.assertIsNone(_read_meminfo())


class TestReadLocalResources(unittest.TestCase):
    def test_real_read_has_plausible_values(self):
        st = read_local_resources()
        self.assertTrue(st.available)
        self.assertGreater(st.cpu_count, 0)
        self.assertGreater(st.memory_total_gb, 0)
        self.assertGreaterEqual(st.memory_total_gb, st.memory_available_gb)

    def test_total_failure_is_unavailable_never_zero_resources(self):
        # nunca finge "zero recursos" quando a leitura falha — available=False
        # e todos os campos numéricos None, nunca 0 (0 seria FALSE pressure).
        with mock.patch("agent.resources._read_meminfo", return_value=None), \
             mock.patch("os.getloadavg", side_effect=OSError), \
             mock.patch("shutil.disk_usage", side_effect=OSError):
            st = read_local_resources()
        self.assertFalse(st.available)
        self.assertIsNone(st.memory_available_gb)
        self.assertIsNone(st.disk_free_gb)

    def test_partial_failure_still_available_with_unknown_fields_none(self):
        with mock.patch("shutil.disk_usage", side_effect=OSError):
            st = read_local_resources()
        self.assertTrue(st.available)          # memória/load ainda leram
        self.assertIsNone(st.disk_free_gb)      # só o disco falhou


if __name__ == "__main__":
    unittest.main()

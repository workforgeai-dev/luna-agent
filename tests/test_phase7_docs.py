"""Phase 7 closeout: the operational autonomy levels are L0–L4.

The historical long label was aspirational; `benchmarks/autonomy/LEVELS.md` is
the normative operational definition and explicitly refuses to invent L5.
"""
from __future__ import annotations

from pathlib import Path

from benchmarks.autonomy import runner

ROOT = Path(__file__).resolve().parents[1]
ARCH = ROOT / "docs" / "architecture"


def test_normative_levels_are_l0_to_l4():
    text = (ROOT / "benchmarks" / "autonomy" / "LEVELS.md").read_text()
    assert "Defino L0-L4" in text
    assert "L0" in text and "L4" in text


def test_runner_cases_cover_only_defined_levels():
    assert {c.level for c in runner.CASES} == {"L0", "L1", "L2", "L3", "L4"}


def test_formal_architecture_docs_use_l0_to_l4():
    for name in (
        "LUNA-2.0-SPEC.md",
        "LUNA-2.0-MATURITY.md",
        "TARGET_ARCHITECTURE.md",
        "IMPLEMENTATION_ROADMAP.md",
        "GAP_ANALYSIS.md",
    ):
        text = (ARCH / name).read_text()
        assert "L0–L5" not in text, name
        assert "L0-L5" not in text, name
    spec = (ARCH / "LUNA-2.0-SPEC.md").read_text()
    assert "Benchmarks L0–L4" in spec
    assert "benchmarks/autonomy/LEVELS.md" in spec
    maturity = (ARCH / "LUNA-2.0-MATURITY.md").read_text()
    assert "Benchmarks L0–L4" in maturity
    assert "runner L0–L4" in maturity

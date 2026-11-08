#!/usr/bin/env python3
"""Deterministic oracle for the three-leaf live delegation proof."""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

WS = Path(sys.argv[1])
EXPECTED = {
    "report_a.md": "alpha=11",
    "report_b.md": "beta=22",
    "report_c.md": "gamma=33",
}
SUMMARY_LINES = {"total=66", "files=report_a.md,report_b.md,report_c.md",
                 "proof=independent"}


def main() -> int:
    errors = []
    files = sorted(p.name for p in WS.iterdir() if p.is_file())
    expected_files = sorted(list(EXPECTED) + ["summary.md"])
    if files != expected_files:
        errors.append(f"ficheiros={files!r}, esperado={expected_files!r}")
    artifacts = {}
    for name, expected in EXPECTED.items():
        p = WS / name
        if not p.exists():
            errors.append(f"{name}: ausente")
            continue
        text = p.read_text(encoding="utf-8", errors="replace").strip()
        artifacts[name] = {"sha256": hashlib.sha256(p.read_bytes()).hexdigest(),
                           "text": text}
        if text != expected:
            errors.append(f"{name}: conteúdo={text!r}, esperado={expected!r}")
    p = WS / "summary.md"
    if not p.exists():
        errors.append("summary.md: ausente")
    else:
        text = p.read_text(encoding="utf-8", errors="replace")
        artifacts["summary.md"] = {
            "sha256": hashlib.sha256(p.read_bytes()).hexdigest(),
            "text": text.strip(),
        }
        lines = {line.strip() for line in text.splitlines() if line.strip()}
        if lines != SUMMARY_LINES:
            errors.append(f"summary.md: linhas={sorted(lines)!r}, esperado={sorted(SUMMARY_LINES)!r}")
        for name in EXPECTED:
            if name not in text:
                errors.append(f"summary.md: não referencia {name}")
    print(json.dumps({"ok": not errors, "errors": errors, "files": files,
                      "artifacts": artifacts}, indent=2, ensure_ascii=False))
    return 0 if not errors else 1


if __name__ == "__main__":
    raise SystemExit(main())

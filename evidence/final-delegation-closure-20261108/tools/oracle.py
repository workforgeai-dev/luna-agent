#!/usr/bin/env python3
"""Deterministic oracle for the three-leaf proof, variant without files=."""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

WS = Path(sys.argv[1])
EXPECTED = {"report_a.md": "alpha=11", "report_b.md": "beta=22", "report_c.md": "gamma=33"}


def main() -> int:
    errors = []
    files = sorted(p.name for p in WS.iterdir() if p.is_file())
    expected = sorted(list(EXPECTED) + ["summary.md"])
    if files != expected:
        errors.append(f"ficheiros={files!r}, esperado={expected!r}")
    artifacts = {}
    for name, text in EXPECTED.items():
        p = WS / name
        if not p.exists():
            errors.append(f"{name}: ausente")
            continue
        value = p.read_text(encoding="utf-8", errors="replace").strip()
        artifacts[name] = {"sha256": hashlib.sha256(p.read_bytes()).hexdigest(), "text": value}
        if value != text:
            errors.append(f"{name}: conteúdo={value!r}, esperado={text!r}")
    p = WS / "summary.md"
    if not p.exists():
        errors.append("summary.md: ausente")
    else:
        text = p.read_text(encoding="utf-8", errors="replace")
        artifacts["summary.md"] = {"sha256": hashlib.sha256(p.read_bytes()).hexdigest(),
                                   "text": text.strip()}
        if "total=66" not in text:
            errors.append("summary.md: total=66 ausente")
        if "proof=independent" not in text:
            errors.append("summary.md: proof=independent ausente")
        for name in EXPECTED:
            if name not in text:
                errors.append(f"summary.md: não referencia {name}")
    print(json.dumps({"ok": not errors, "errors": errors, "files": files,
                      "artifacts": artifacts}, indent=2, ensure_ascii=False))
    return 0 if not errors else 1


if __name__ == "__main__":
    raise SystemExit(main())

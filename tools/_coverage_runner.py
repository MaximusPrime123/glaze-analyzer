#!/usr/bin/env python3
"""
Run one suite under the standard library's line tracer and record what ran.

A helper for tools/coverage.py, not something to run by hand. `trace`'s text
report is meant for a single run, so this writes one JSON line set per suite
instead and coverage.py pools the sets across suites.

    python tools/_coverage_runner.py --counts <json> <suite.py>

Writes {"files": {"/abs/path.py": [line, ...]}} and exits with the suite's own
status.
"""

from __future__ import annotations

import json
import os
import runpy
import sys
import trace
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WATCHED = tuple(str(ROOT / package) + os.sep for package in ("ui", "core"))


def main(argv: list[str]) -> int:
    if len(argv) != 4 or argv[1] != "--counts":
        print(__doc__, file=sys.stderr)
        return 2
    counts_path = Path(argv[2])
    suite = Path(argv[3])

    tracer = trace.Trace(
        count=1, trace=0, ignoredirs=[sys.base_prefix, sys.base_exec_prefix]
    )
    status = 0
    try:
        tracer.runfunc(runpy.run_path, str(suite), run_name="__main__")
    except SystemExit as exc:
        status = exc.code if isinstance(exc.code, int) else (0 if exc.code is None else 1)

    hits: dict[str, set[int]] = {}
    for (filename, lineno), _count in tracer.results().counts.items():
        if filename.startswith(WATCHED):
            hits.setdefault(filename, set()).add(lineno)

    counts_path.write_text(
        json.dumps({"files": {name: sorted(lines) for name, lines in hits.items()}}),
        encoding="utf-8",
    )
    return status


if __name__ == "__main__":
    sys.exit(main(sys.argv))

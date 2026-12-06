#!/usr/bin/env python3
"""
Run every automated suite in tests/ and summarise the results.

Each suite is a standalone script: it prints its own PASS/FAIL lines and exits
non-zero when a check fails. This runner just executes them all in sorted order
with the offscreen Qt platform (so the UI suites need no display), tallies the
checks each one reported, and warns if the live database changed -- the suites
must only ever use throwaway copies.

Run: python run_all_tests.py
Exits non-zero if any suite fails.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
TESTS = ROOT / "tests"
LIVE_DB = ROOT / "data" / "glaze_analyzer.db"

# Most suites end their output with "N passed, M failed".
COUNT_RE = re.compile(r"(\d+)\s+passed,\s+(\d+)\s+failed")
# tests/verify_phase1.py only prints "All Phase 1 checks passed.", so its
# individual result lines are counted instead.
PASS_LINE_RE = re.compile(r"^\[PASS\]", re.MULTILINE)


def suite_scripts() -> list[Path]:
    return sorted(TESTS.glob("verify_*.py"))


def count_checks(output: str) -> int:
    match = COUNT_RE.search(output)
    if match:
        return int(match.group(1))
    return len(PASS_LINE_RE.findall(output))


def db_mtime_ns(path: Path) -> int | None:
    try:
        return path.stat().st_mtime_ns
    except OSError:
        return None


def main() -> int:
    scripts = suite_scripts()
    if not scripts:
        print("No tests/verify_*.py suites found.", file=sys.stderr)
        return 1

    env = dict(os.environ)
    env.setdefault("QT_QPA_PLATFORM", "offscreen")
    env["PYTHONIOENCODING"] = "utf-8"

    db_before = db_mtime_ns(LIVE_DB)
    failures: list[str] = []
    total_checks = 0
    started = time.time()

    for script in scripts:
        result = subprocess.run(
            [sys.executable, str(script)],
            cwd=str(ROOT),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        output = (result.stdout or "") + (result.stderr or "")
        checks = count_checks(output)
        total_checks += checks
        ok = result.returncode == 0
        if ok:
            print(f"[PASS] {script.name}: {checks} checks")
        else:
            failures.append(script.name)
            print(f"[FAIL] {script.name}: {checks} checks (exit {result.returncode})")
            # Show the end of the failing output: that is where the suite's
            # own FAILURES list and traceback are.
            print(output.rstrip()[-4000:])
            print()

    elapsed = time.time() - started
    print()
    print(
        f"{len(scripts) - len(failures)}/{len(scripts)} suites passed, "
        f"{total_checks} checks, {elapsed:.1f}s"
    )
    if failures:
        print("Failing suites: " + ", ".join(failures))

    if db_before != db_mtime_ns(LIVE_DB):
        print(
            "WARNING: data/glaze_analyzer.db changed during the run -- "
            "a suite touched the live database."
        )
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())

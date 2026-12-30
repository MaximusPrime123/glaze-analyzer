#!/usr/bin/env python3
"""
Run every automated suite in tests/ and summarise the results.

Each suite is a standalone script: it prints its own PASS/FAIL lines and exits
non-zero when a check fails. This runner executes them with the offscreen Qt
platform (so the UI suites need no display), tallies the checks each one
reported, warns if the live database changed -- the suites must only ever use
throwaway copies -- and checks that README.md's stated totals still describe
this run.

Run: python run_all_tests.py
     python run_all_tests.py --quick          # the fast, high-signal suites
     python run_all_tests.py --jobs 4         # four suites at a time
     python run_all_tests.py --skip-readme    # don't check the README totals
Exits non-zero if any suite fails or the README disagrees with the run.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

ROOT = Path(__file__).resolve().parent
TESTS = ROOT / "tests"
LIVE_DB = ROOT / "data" / "glaze_analyzer.db"
README = ROOT / "README.md"

# Most suites end their output with "N passed, M failed".
COUNT_RE = re.compile(r"(\d+)\s+passed,\s+(\d+)\s+failed")
# tests/verify_phase1.py only prints "All Phase 1 checks passed.", so its
# individual result lines are counted instead.
PASS_LINE_RE = re.compile(r"^\[PASS\]", re.MULTILINE)
# The one sentence in README.md that states how much is tested. Edited by hand
# whenever a suite or a check is added, so it is worth checking.
README_CLAIM_RE = re.compile(r"All\s+(\d+)\s+automated checks pass across\s+(\d+)\s+suites")

# Between them these catch almost every mistake in an ordinary change -- a
# broken import, a schema or smoke failure, a menu that no longer opens its
# dialog, a handler that stops writing -- in a fraction of the full run's time.
QUICK_SUITES = (
    "verify_smoke_entry.py",
    "verify_schema_version.py",
    "verify_main_window_wiring.py",
    "verify_ui_write_handlers.py",
    "verify_window_recovery.py",
    "verify_backup_restore.py",
    "verify_phase1.py",
)


def suite_scripts(quick: bool) -> list[Path]:
    scripts = sorted(TESTS.glob("verify_*.py"))
    if not quick:
        return scripts
    wanted = set(QUICK_SUITES)
    return [script for script in scripts if script.name in wanted]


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


def run_suite(script: Path, env: dict[str, str]):
    started = time.time()
    result = subprocess.run(
        [sys.executable, str(script)],
        cwd=str(ROOT),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return script, result, time.time() - started


def check_readme(total_checks: int, suite_count: int) -> bool:
    """Compare README.md's latest stated totals with this run.

    The README is a chronological log, so its earlier "All N automated checks"
    sentences are historical and must keep their old numbers. Only the last
    one describes the project as it is now, and that is the one edited by hand
    whenever a check is added; this catches a forgotten bump. A claim higher
    than this run is also a failure -- it means a suite was deleted without
    the sentence following.
    """
    try:
        text = README.read_text(encoding="utf-8")
    except OSError as exc:
        print(f"[FAIL] README.md could not be read: {exc}")
        return False
    claims = [(int(checks), int(suites)) for checks, suites in README_CLAIM_RE.findall(text)]
    if not claims:
        print('[FAIL] README.md no longer states "All N automated checks pass across M suites"')
        return False
    ok = True
    highest = max(claims)
    if highest[0] > total_checks:
        ok = False
        print(
            f"[FAIL] README.md claims {highest[0]} checks, more than this run's "
            f"{total_checks} -- did a suite disappear?"
        )
    latest_checks, latest_suites = claims[-1]
    if (latest_checks, latest_suites) != (total_checks, suite_count):
        ok = False
        print(
            f"[FAIL] the latest README.md claim is {latest_checks} checks across "
            f"{latest_suites} suites; this run counted {total_checks} across {suite_count}"
        )
    if ok:
        print(
            f"[PASS] README.md's latest claim matches this run "
            f"({total_checks} checks across {suite_count} suites)"
        )
    return ok


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run the offscreen suites and check the README's totals."
    )
    parser.add_argument(
        "--quick",
        action="store_true",
        help="run only the fast, high-signal suites (skips the README check)",
    )
    parser.add_argument(
        "--jobs",
        type=int,
        default=1,
        metavar="N",
        help="run N suites at a time (default 1; each suite is its own process)",
    )
    parser.add_argument(
        "--skip-readme",
        action="store_true",
        help="don't compare README.md's stated totals with this run",
    )
    args = parser.parse_args(argv)

    scripts = suite_scripts(args.quick)
    if not scripts:
        print("No tests/verify_*.py suites found.", file=sys.stderr)
        return 1

    env = dict(os.environ)
    env.setdefault("QT_QPA_PLATFORM", "offscreen")
    env["PYTHONIOENCODING"] = "utf-8"

    db_before = db_mtime_ns(LIVE_DB)
    failures: list[str] = []
    timings: list[tuple[float, str]] = []
    total_checks = 0
    started = time.time()

    def report(script: Path, result, seconds: float) -> None:
        nonlocal total_checks
        output = (result.stdout or "") + (result.stderr or "")
        checks = count_checks(output)
        total_checks += checks
        timings.append((seconds, script.name))
        if result.returncode == 0:
            print(f"[PASS] {script.name}: {checks} checks ({seconds:.1f}s)", flush=True)
            return
        failures.append(script.name)
        print(
            f"[FAIL] {script.name}: {checks} checks (exit {result.returncode}, {seconds:.1f}s)",
            flush=True,
        )
        # Show the end of the failing output: that is where the suite's
        # own FAILURES list and traceback are.
        print(output.rstrip()[-4000:] + "\n", flush=True)

    workers = max(1, args.jobs)
    if workers == 1:
        for script in scripts:
            report(*run_suite(script, env))
    else:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [pool.submit(run_suite, script, env) for script in scripts]
            for future in as_completed(futures):
                report(*future.result())

    elapsed = time.time() - started
    print()
    print(
        f"{len(scripts) - len(failures)}/{len(scripts)} suites passed, "
        f"{total_checks} checks, {elapsed:.1f}s"
    )
    if args.quick:
        print("Quick subset: " + ", ".join(script.name for script in scripts))
    else:
        slowest = sorted(timings, reverse=True)[:5]
        if slowest:
            print("Slowest: " + ", ".join(f"{name} {seconds:.1f}s" for seconds, name in slowest))
    if failures:
        print("Failing suites: " + ", ".join(failures))

    if db_before != db_mtime_ns(LIVE_DB):
        print(
            "WARNING: data/glaze_analyzer.db changed during the run -- "
            "a suite touched the live database."
        )

    readme_ok = True
    if not args.quick and not args.skip_readme:
        readme_ok = check_readme(total_checks, len(scripts))
    return 0 if not failures and readme_ok else 1


if __name__ == "__main__":
    sys.exit(main())

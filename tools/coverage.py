#!/usr/bin/env python3
"""
Line coverage for ui/ and core/, using only the standard library.

Each suite runs in its own process under `trace.Trace` (via
tools/_coverage_runner.py), which records every line the suite executes.
`trace`'s text report is meant for a single run, so the runner writes one JSON
line set per suite instead and this tool pools them.

Executable lines come from each file's compiled code objects, so the
denominator is the lines Python can actually run, not every line of source.
Every module under ui/ and core/ is listed -- including ones no selected suite
imported, at 0.0% -- so a screen that never ran cannot simply go missing.

    python tools/coverage.py                 # the fast subset (see run_all_tests)
    python tools/coverage.py --all           # every suite (slow, minutes)
    python tools/coverage.py --suites verify_main_window_wiring,verify_window_recovery
    python tools/coverage.py --include ui    # only ui/ modules
    python tools/coverage.py --lines ui.main_window

This is a measuring tool, not a gate: exit status is 0 even when a module is
poorly covered, because a number is only useful if it can be run mid-change.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TESTS = ROOT / "tests"
RUNNER = Path(__file__).resolve().parent / "_coverage_runner.py"


def suite_scripts(selected: str | None, run_all: bool) -> list[Path]:
    scripts = sorted(TESTS.glob("verify_*.py"))
    if run_all:
        return scripts
    if selected:
        wanted = {name if name.endswith(".py") else name + ".py" for name in selected.split(",")}
        chosen = [script for script in scripts if script.name in wanted]
        missing = wanted - {script.name for script in chosen}
        if missing:
            print("Unknown suite(s): " + ", ".join(sorted(missing)), file=sys.stderr)
        return chosen

    sys.path.insert(0, str(ROOT))
    from run_all_tests import QUICK_SUITES  # the shared definition of "fast subset"

    return [script for script in scripts if script.name in set(QUICK_SUITES)]


def executable_lines(path: Path) -> set[int]:
    """Every line Python can run in this file, from its compiled code objects."""
    source = path.read_text(encoding="utf-8")
    code = compile(source, str(path), "exec")
    lines: set[int] = set()
    stack = [code]
    while stack:
        current = stack.pop()
        for _start, _end, lineno in current.co_lines():
            if lineno:
                lines.add(lineno)
        stack.extend(
            const for const in current.co_consts if isinstance(const, types.CodeType)
        )
    return lines


def compress_lines(numbers: list[int]) -> str:
    """[3, 4, 5, 9] -> '3-5, 9'."""
    if not numbers:
        return "none"
    ranges = []
    start = previous = numbers[0]
    for number in numbers[1:]:
        if number == previous + 1:
            previous = number
            continue
        ranges.append(f"{start}-{previous}" if start != previous else str(start))
        start = previous = number
    ranges.append(f"{start}-{previous}" if start != previous else str(start))
    return ", ".join(ranges)


def module_name(path: Path) -> str | None:
    """`ui/main_window.py` -> `ui.main_window`; None outside ui/ and core/."""
    try:
        parts = list(path.relative_to(ROOT).with_suffix("").parts)
    except ValueError:
        return None
    if not parts or parts[0] not in ("ui", "core"):
        return None
    if parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def project_files() -> list[Path]:
    """Every module this tool reports on, imported by a suite or not."""
    return sorted(
        path
        for package in ("ui", "core")
        for path in (ROOT / package).rglob("*.py")
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Line coverage from the offscreen suites.")
    parser.add_argument("--all", action="store_true", help="run every suite, not the fast subset")
    parser.add_argument("--suites", metavar="NAMES", help="comma-separated suite names")
    parser.add_argument("--include", metavar="PREFIX", help="only modules under this package (ui or core)")
    parser.add_argument("--lines", metavar="MODULE", help="print the unexecuted line ranges of one module")
    args = parser.parse_args(argv)

    scripts = suite_scripts(args.suites, args.all)
    if not scripts:
        print("No suites selected.", file=sys.stderr)
        return 1

    env = dict(os.environ)
    env.setdefault("QT_QPA_PLATFORM", "offscreen")
    env["PYTHONIOENCODING"] = "utf-8"

    hits: dict[str, set[int]] = {}
    print(f"Covering {len(scripts)} suite(s) ...")
    with tempfile.TemporaryDirectory(prefix="glaze_coverage_") as workdir:
        for index, script in enumerate(scripts):
            counts_path = Path(workdir) / f"counts-{index}.json"
            result = subprocess.run(
                [sys.executable, str(RUNNER), "--counts", str(counts_path), str(script)],
                cwd=str(ROOT),
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            state = "ok" if result.returncode == 0 else f"exit {result.returncode}"
            print(f"  {script.name}: {state}")
            if result.returncode != 0:
                tail = (result.stdout or "").rstrip().splitlines()[-6:]
                for line in tail:
                    print(f"    {line}")
            if counts_path.is_file():
                data = json.loads(counts_path.read_text(encoding="utf-8"))
                for name, lines in data.get("files", {}).items():
                    hits.setdefault(str(Path(name).resolve()), set()).update(lines)

    runnable = {str(path.resolve()): executable_lines(path) for path in project_files()}
    include = args.include.rstrip(".") if args.include else None
    rows = []
    missing_by_module: dict[str, list[int]] = {}
    for name in sorted(set(runnable) | set(hits)):
        path = Path(name)
        if not path.is_file():
            continue
        module = module_name(path)
        if module is None:
            continue
        if include and not (module == include or module.startswith(include + ".")):
            continue
        total = runnable.get(name)
        if total is None:
            total = executable_lines(path)
        if not total:
            continue
        covered = hits.get(name, set()) & total
        rows.append((len(covered) / len(total), module, len(covered), len(total)))
        missing_by_module[module] = sorted(total - covered)

    rows.sort()
    print()
    print(f"{'module':<42} {'covered':>9}  lines")
    for share, module, executed, total in rows:
        print(f"{module:<42} {share * 100:8.1f}%  {executed}/{total}")

    if args.lines:
        numbers = missing_by_module.get(args.lines)
        if numbers is None:
            print(f"\nNo coverage recorded for {args.lines}", file=sys.stderr)
            return 1
        print(f"\n{args.lines} never ran: {compress_lines(numbers)}")
    elif rows:
        print("\nLeast covered:")
        for share, module, _executed, _total in rows[:5]:
            print(f"  {module:<40} {share * 100:5.1f}%  missing {compress_lines(missing_by_module[module])[:90]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""
Report every slot connected in ui/ and whether any test names it.

The window wiring suite is built by hand, one handler at a time, and each new
menu item means another hand-written section. This is the cheap version of
that sweep: it reads the `connect(...)` calls out of the UI modules and checks
whether the slot appears anywhere in tests/, so a handler that nothing drives
is visible before a user finds it.

It is deliberately report-only: a slot can be reached indirectly (through a
signal another object emits, or through a menu action built in a loop), so a
name that is absent from tests/ is a question, not a failure. Pass --strict to
turn it into a gate once the list is empty.

    python tools/wiring_audit.py
    python tools/wiring_audit.py --strict     # exit 1 if any slot is unnamed
"""

from __future__ import annotations

import argparse
import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
UI = ROOT / "ui"
TESTS = ROOT / "tests"


def slot_name(node: ast.AST) -> str | None:
    """The method a `connect()` argument names, if it names one."""
    if isinstance(node, ast.Attribute):
        return node.attr
    if isinstance(node, ast.Name):
        return node.id
    return None


def connected_slots(tree: ast.AST) -> list[tuple[int, str]]:
    found = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if not isinstance(func, ast.Attribute) or func.attr != "connect":
            continue
        if not node.args:
            continue
        name = slot_name(node.args[0])
        if name:
            found.append((node.lineno, name))
    return found


def menu_labels(tree: ast.AST) -> list[tuple[int, str]]:
    found = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if not isinstance(func, ast.Attribute) or func.attr != "addAction":
            continue
        if node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
            found.append((node.lineno, node.args[0].value.replace("&", "")))
    return found


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Which wired slots do the suites never name?")
    parser.add_argument("--strict", action="store_true", help="exit 1 when a slot is not named in tests/")
    args = parser.parse_args(argv)

    test_text = "\n".join(
        path.read_text(encoding="utf-8", errors="replace") for path in sorted(TESTS.glob("*.py"))
    )

    unnamed: list[str] = []
    labels: list[str] = []
    total = 0
    print(f"{'slot':<38} {'module':<28} line")
    for path in sorted(UI.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for lineno, name in connected_slots(tree):
            total += 1
            named = name in test_text
            if not named:
                unnamed.append(name)
            print(f"{name:<38} {path.name:<28} {lineno}{'' if named else '   <-- no test names it'}")
        labels.extend(label for _lineno, label in menu_labels(tree))

    untriggered = [label for label in labels if label not in test_text]
    print()
    print(f"{total - len(unnamed)}/{total} connected slots are named in tests/.")
    print(f"{len(labels) - len(untriggered)}/{len(labels)} menu labels appear in tests/.")
    if untriggered:
        print("Menu labels no test mentions: " + ", ".join(sorted(set(untriggered))))
    if unnamed:
        print("Slots no test names (check each is reached indirectly): "
              + ", ".join(sorted(set(unnamed))))
    return 1 if args.strict and unnamed else 0


if __name__ == "__main__":
    sys.exit(main())

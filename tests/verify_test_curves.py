"""
Test curves: shrinkage and absorption plotted against cone.

Why this suite exists: the numbers are already on firing tests, so the only
new ways to be wrong are placing a point at the wrong cone, dropping a real
zero, or drawing a chart whose top tick is wrong. The first two are core
logic; the last is why the axis maths lives in core too.

Run: python tests/verify_test_curves.py
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", "C:/Windows/Fonts")

from core.curves import (
    ABSORPTION,
    CLAY_BODY,
    RECIPE,
    SHRINKAGE,
    axis_max,
    axis_ticks,
    cone_ticks,
    measured_test_count,
    curve_from_tests,
    curves_from_tests,
    owners_with_curves,
)
from core.database import get_connection
from core.models import (
    ClayBody,
    FiringTest,
    KilnLogEntry,
    Recipe,
    add_clay_body,
    add_firing_test,
    add_recipe,
    list_firing_tests,
)

from support import seeded_conn

failures: list[str] = []
passed: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> bool:
    if condition:
        passed.append(name)
        print(f"[PASS] {name}")
        return True
    failures.append(name)
    print(f"[FAIL] {name}" + (f" -- {detail}" if detail else ""))
    return False


def test(cone: str, shrink=None, absorb=None, date: str = "2026-01-01", test_id=None) -> FiringTest:
    return FiringTest(
        id=test_id,
        recipe_id=1,
        date_fired=date,
        cone_fired=cone,
        shrinkage_percent=shrink,
        water_absorption_percent=absorb,
    )


def run_core_checks() -> None:
    print("== points from firing tests ==")
    tests = [
        test("cone 6", shrink=5.2, absorb=1.4, test_id=1),
        test("cone 10", shrink=6.1, absorb=0.0, test_id=2),
        test("cone 04", shrink=2.0, absorb=9.5, test_id=3),
    ]
    shrinkage = curve_from_tests(tests, SHRINKAGE)
    check("one point per measured test", len(shrinkage.points) == 3, str(len(shrinkage.points)))
    check(
        "points sort by cone temperature, coldest first",
        [p.cone for p in shrinkage.points] == ["04", "6", "10"],
        str([p.cone for p in shrinkage.points]),
    )
    check(
        "the value is the measurement, not the other one",
        [p.value for p in shrinkage.points] == [2.0, 5.2, 6.1],
        str([p.value for p in shrinkage.points]),
    )

    absorption = curve_from_tests(tests, ABSORPTION)
    check(
        "absorption comes from its own column",
        [p.value for p in absorption.points] == [9.5, 1.4, 0.0],
        str([p.value for p in absorption.points]),
    )
    check(
        "a measured zero absorption is kept, not dropped",
        any(p.value == 0.0 for p in absorption.points),
    )

    print("== what is left out, and what is counted ==")
    unreadable = curve_from_tests(
        [test("bisque", shrink=1.0), test("", shrink=2.0), test(None, shrink=3.0)], SHRINKAGE
    )
    check("a test without a readable cone is not placed", unreadable.points == [])
    check(
        "and each one is counted so the gap is not silent",
        unreadable.skipped_no_cone == 3,
        str(unreadable.skipped_no_cone),
    )
    unmeasured = curve_from_tests([test("cone 6"), test("cone 6", shrink=None)], SHRINKAGE)
    check(
        "a test with no measurement is neither plotted nor counted as skipped",
        unmeasured.points == [] and unmeasured.skipped_no_cone == 0,
    )

    print("== two tests at the same cone ==")
    repeat = curve_from_tests(
        [test("cone 6", shrink=5.0, date="2026-01-01"), test("cone 6", shrink=5.8, date="2026-02-01")],
        SHRINKAGE,
    )
    check(
        "both are kept: the spread between them is information",
        [p.value for p in repeat.points] == [5.0, 5.8],
        str([p.value for p in repeat.points]),
    )
    check("the date travels with the point", repeat.points[0].date_fired == "2026-01-01")

    both = curves_from_tests(tests)
    check(
        "both measurements are built from one pass",
        [c.field for c in both] == [SHRINKAGE, ABSORPTION],
    )
    check(
        "two measurements on one tile count as one test",
        measured_test_count(both) == 3,
        str(measured_test_count(both)),
    )
    check(
        "a test with only one measurement still counts once",
        measured_test_count(curves_from_tests([test("cone 6", shrink=5.0, test_id=7)])) == 1,
    )

    print("== axis maths ==")
    check("an empty chart still has a positive top", axis_max([]) == 1.0, str(axis_max([])))
    check("all-zero values get a 1% axis", axis_max([0.0, 0.0]) == 1.0, str(axis_max([0.0])))
    check("4.5 rounds up to 5", axis_max([4.5]) == 5.0, str(axis_max([4.5])))
    check("12 rounds up to 20", axis_max([12.0]) == 20.0, str(axis_max([12.0])))
    check("0.8 rounds up to 1", axis_max([0.8]) == 1.0, str(axis_max([0.8])))
    check(
        "the top tick is always at or above the largest value",
        all(axis_max([value]) >= value for value in (0.1, 0.8, 3.0, 4.5, 9.9, 12.0, 99.0)),
    )
    check("four divisions give five gridlines", axis_ticks(20.0) == [0.0, 5.0, 10.0, 15.0, 20.0], str(axis_ticks(20.0)))

    check(
        "one tick per cone, coldest first",
        cone_ticks(shrinkage.points) == [(1063.0, "04"), (1225.0, "6"), (1300.0, "10")],
        str(cone_ticks(shrinkage.points)),
    )
    two_at_once = curve_from_tests([test("cone 6", shrink=5.0), test("cone 6", shrink=6.0)], SHRINKAGE)
    check("two tests at one cone make one tick", len(cone_ticks(two_at_once.points)) == 1)


def run_owner_checks(conn) -> None:
    print("== owners: recipes and clay bodies kept apart ==")
    body_id = add_clay_body(conn, ClayBody(id=None, name="B-Mix 5"))
    recipe_a = add_recipe(conn, Recipe(id=None, name="Celadon", target_cone="cone 6"))
    recipe_b = add_recipe(conn, Recipe(id=None, name="Shino", target_cone="cone 10"))
    add_recipe(conn, Recipe(id=None, name="Never measured", target_cone="cone 6"))

    add_firing_test(conn, FiringTest(id=None, recipe_id=recipe_a, date_fired="2026-01-01", cone_fired="cone 6", clay_body_id=body_id, shrinkage_percent=5.0, water_absorption_percent=1.0))
    add_firing_test(conn, FiringTest(id=None, recipe_id=recipe_a, date_fired="2026-02-01", cone_fired="cone 10", clay_body_id=body_id, shrinkage_percent=6.0, water_absorption_percent=0.0))
    add_firing_test(conn, FiringTest(id=None, recipe_id=recipe_b, date_fired="2026-03-01", cone_fired="cone 10", shrinkage_percent=7.0))

    entries = [
        KilnLogEntry(firing_test=t, recipe_id=t.recipe_id, recipe_name={recipe_a: "Celadon", recipe_b: "Shino"}[t.recipe_id])
        for t in [*list_firing_tests(conn, recipe_a), *list_firing_tests(conn, recipe_b)]
    ]
    owners = owners_with_curves(entries, {body_id: "B-Mix 5"})
    labels = [owner.label for owner in owners]
    check(
        "a recipe and a body that have measurements are listed",
        labels == ["Recipe: Celadon", "Recipe: Shino", "Clay body: B-Mix 5"],
        str(labels),
    )
    check(
        "a recipe with nothing measured is not listed",
        "Recipe: Never measured" not in labels,
    )
    by_kind = {owner.kind for owner in owners}
    check("both kinds are present", by_kind == {RECIPE, CLAY_BODY}, str(by_kind))

    body_owner = next(owner for owner in owners if owner.kind == CLAY_BODY)
    check("the body carries its own two tests", len(body_owner.curve(SHRINKAGE).points) == 2)
    check("the body's shrinkages are its tests'", [p.value for p in body_owner.curve(SHRINKAGE).points] == [5.0, 6.0])
    unnamed = owners_with_curves(
        [KilnLogEntry(firing_test=FiringTest(id=None, recipe_id=1, cone_fired="cone 6", clay_body_id=99, shrinkage_percent=1.0), recipe_id=1, recipe_name="X")],
        {},
    )
    check(
        "an unnamed body is labelled by id, not left blank",
        any(owner.label == "Clay body: Clay body 99" for owner in unnamed),
        str([owner.label for owner in unnamed]),
    )


def run_ui_checks() -> None:
    try:
        from PySide6.QtGui import QColor, QImage
        from PySide6.QtWidgets import QApplication

        from ui.test_curve_widget import TestCurveWidget
        from ui.test_curves_dialog import TestCurvesDialog
    except Exception as exc:  # pragma: no cover - Qt missing
        check("the chart modules import", False, str(exc))
        return

    app = QApplication.instance() or QApplication([])  # noqa: F841 - keeps Qt alive

    print("== the chart widget ==")
    widget = TestCurveWidget("#1565c0")
    widget.resize(320, 220)
    check("an empty chart says so", not widget.has_points())
    curve = curve_from_tests([test("cone 6", shrink=5.0), test("cone 10", shrink=6.0)], SHRINKAGE)
    widget.set_curve(curve)
    check("setting a curve gives it points", widget.has_points())

    image = QImage(320, 220, QImage.Format.Format_ARGB32)
    image.fill(0xFFFFFFFF)
    widget.render(image)
    colored = sum(
        1
        for x in range(0, 320, 4)
        for y in range(0, 220, 4)
        if image.pixelColor(x, y) != QColor("white")
    )
    check("the chart actually paints something", colored > 20, str(colored))

    empty_image = QImage(320, 220, QImage.Format.Format_ARGB32)
    empty_image.fill(0xFFFFFFFF)
    empty_widget = TestCurveWidget("#1565c0")
    empty_widget.resize(320, 220)
    empty_widget.render(empty_image)
    message_pixels = sum(
        1 for x in range(320) for y in range(220) if empty_image.pixelColor(x, y) != QColor("white")
    )
    check("an empty chart paints its message", message_pixels > 20, str(message_pixels))

    print("== the dialog ==")
    conn = seeded_conn("test_curves_ui")
    body_id = add_clay_body(conn, ClayBody(id=None, name="B-Mix 5"))
    recipe_id = add_recipe(conn, Recipe(id=None, name="Celadon", target_cone="cone 6"))
    add_recipe(conn, Recipe(id=None, name="Unmeasured", target_cone="cone 6"))
    add_firing_test(conn, FiringTest(id=None, recipe_id=recipe_id, date_fired="2026-01-01", cone_fired="cone 6", clay_body_id=body_id, shrinkage_percent=5.0, water_absorption_percent=1.0))
    add_firing_test(conn, FiringTest(id=None, recipe_id=recipe_id, date_fired="2026-02-01", cone_fired="cone 10", clay_body_id=body_id, shrinkage_percent=6.0, water_absorption_percent=0.0))
    add_firing_test(conn, FiringTest(id=None, recipe_id=recipe_id, date_fired="2026-03-01", cone_fired="unknown", shrinkage_percent=4.0))

    dialog = TestCurvesDialog(conn, initial_recipe_id=recipe_id)
    check("the dialog lists the recipe and the body", dialog.owner_combo.count() == 2, str(dialog.owner_combo.count()))
    check(
        "opening from a recipe selects that recipe",
        dialog.current_owner() is not None and dialog.current_owner().label == "Recipe: Celadon",
        dialog.owner_combo.currentText(),
    )
    check("both charts have points", dialog.shrinkage_widget.has_points() and dialog.absorption_widget.has_points())
    check(
        "the note counts the tests and the ones it could not place",
        "2 measured tests" in dialog.note_label.text() and "1 not shown" in dialog.note_label.text(),
        dialog.note_label.text(),
    )

    dialog.owner_combo.setCurrentIndex(1)
    check(
        "switching owner redraws with that owner's curves",
        dialog.current_owner().kind == "clay_body"
        and [p.cone for p in dialog.shrinkage_widget.curve().points] == ["6", "10"],
        str([p.cone for p in dialog.shrinkage_widget.curve().points]),
    )

    empty_conn = get_connection(
        Path(tempfile.mkdtemp(prefix="glaze_test_curves_empty_")) / "empty.db"
    )
    empty_dialog = TestCurvesDialog(empty_conn)
    check(
        "with nothing measured the picker is off and the text explains",
        not empty_dialog.owner_combo.isEnabled()
        and "No firing test" in empty_dialog.explanation_label.text(),
        empty_dialog.explanation_label.text(),
    )


def main() -> int:
    run_core_checks()
    run_owner_checks(seeded_conn("test_curves_owners"))
    run_ui_checks()
    print()
    for failure in failures:
        print(f"[FAIL] {failure}")
    print(f"{len(passed)} passed, {len(failures)} failed")
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())

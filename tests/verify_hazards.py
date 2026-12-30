"""
Hazard flags: silica, lead, barium and cobalt named where a glaze is weighed
and on the printed bench sheet.

Why this suite exists: a flag that never fires is worse than no flag, and a
flag that fires on "Lead-free Frit" trains people to ignore the line. The
names below are real material names from the seed data and from supplier
lists.

Run: python tests/verify_hazards.py
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", "C:/Windows/Fonts")

from core.hazards import (
    BARIUM,
    COBALT,
    LEAD,
    SILICA,
    flag_materials,
    hazards_for_name,
    hazards_present,
)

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


def codes(name: str) -> list[str]:
    return [hazard.code for hazard in hazards_for_name(name)]


def run_name_checks() -> None:
    print("== names that carry a flag ==")
    check("Silica is silica", codes("Silica") == [SILICA], str(codes("Silica")))
    check("Quartz is silica", codes("Quartz") == [SILICA], str(codes("Quartz")))
    check("Flint is silica", codes("Flint") == [SILICA], str(codes("Flint")))
    check("Lead Bisilicate is lead", codes("Lead Bisilicate") == [LEAD], str(codes("Lead Bisilicate")))
    check(
        "the silicate in Lead Bisilicate is not free silica",
        SILICA not in codes("Lead Bisilicate"),
        str(codes("Lead Bisilicate")),
    )
    check("Zinc Silicate is not silica", codes("Zinc Silicate") == [], str(codes("Zinc Silicate")))
    check("Litharge is lead", codes("Litharge") == [LEAD])
    check("Barium Carbonate is barium", codes("Barium Carbonate") == [BARIUM])
    check("Cobalt Oxide is cobalt", codes("Cobalt Oxide") == [COBALT])
    check("Cobalt Carbonate is cobalt", codes("Cobalt Carbonate") == [COBALT])
    check(
        "case and stray spaces do not hide a flag",
        codes("  COBALT   carbonate ") == [COBALT],
        str(codes("  COBALT   carbonate ")),
    )

    print("== names that must not flag ==")
    for name in ("Custer Feldspar", "Whiting", "Nepheline Syenite", "Zircopax", "Gerstley Borate"):
        check(f"{name} is not flagged", codes(name) == [], str(codes(name)))
    check(
        "a lead-free frit is not a lead warning",
        codes("Frit 3124 (lead free)") == [],
        str(codes("Frit 3124 (lead free)")),
    )
    check('"no lead" is not a lead warning', codes("No Lead Frit") == [], str(codes("No Lead Frit")))
    check(
        '"Cobalt-Free Stain" is not a cobalt warning',
        codes("Cobalt-Free Stain") == [],
        str(codes("Cobalt-Free Stain")),
    )
    check(
        '"Cobalt Free Stain" is not a cobalt warning',
        codes("Cobalt Free Stain") == [],
        str(codes("Cobalt Free Stain")),
    )

    print("== grouping and wording ==")
    flags = flag_materials(["Whiting", "Silica", "Cobalt Carbonate", "Quartz", ""])
    check("only flagged materials are listed", len(flags) == 3, str(len(flags)))
    check(
        "weigh-out order is kept",
        [flag.material_name for flag in flags] == ["Silica", "Cobalt Carbonate", "Quartz"],
        str([flag.material_name for flag in flags]),
    )
    check(
        "a name is flagged once per hazard",
        [flag.hazard.code for flag in flags].count(SILICA) == 2,
        str([flag.hazard.code for flag in flags]),
    )
    present = hazards_present(flags)
    check(
        "each hazard appears once, in hazard order",
        [hazard.label for hazard in present] == ["Silica", "Cobalt"],
        str([hazard.label for hazard in present]),
    )
    check(
        "one care line per hazard, not per material",
        len(present) == 2 and all(hazard.care.endswith(".") for hazard in present),
        str([hazard.care for hazard in present]),
    )
    check("no flags means nothing to show", hazards_present([]) == [])


def run_sheet_checks() -> None:
    from core.export import bench_sheet_html
    from core.models import Recipe

    print("== the bench sheet ==")
    recipe = Recipe(id=None, name="Clear Base", target_cone="cone 6")
    flags = flag_materials(["Silica", "Whiting", "Cobalt Carbonate"])
    sheet = bench_sheet_html(recipe, [], hazards=flags)
    check("a sheet with flags has a Safety heading", "<h2>Safety</h2>" in sheet)
    check(
        "it names each flagged material with its hazard",
        "Silica" in sheet and "Cobalt Carbonate" in sheet and "<td>Cobalt" in sheet,
    )
    check(
        "it prints the care line",
        "Silica dust damages the lungs" in sheet,
        "care line missing",
    )
    check(
        "it says the flags come from names, not an SDS",
        "not from a safety data sheet" in sheet,
    )
    check(
        "the Safety section comes before the notes",
        sheet.index("<h2>Safety</h2>") < sheet.index("<h2>Notes</h2>"),
    )
    check(
        "Whiting is not listed, because it carries no flag",
        "<td>Whiting</td>" not in sheet,
    )
    check("a sheet without flags has no Safety heading", "<h2>Safety</h2>" not in bench_sheet_html(recipe, []))
    marked = bench_sheet_html(recipe, [], hazards=flag_materials(["Silica <script>"]))
    check(
        "a material name with markup is escaped",
        "<script>" not in marked and "Silica &lt;script&gt;" in marked,
        "escaping failed",
    )


def run_bench_mode_checks() -> None:
    try:
        from PySide6.QtWidgets import QApplication

        from ui.bench_mode_dialog import BenchModeDialog
        from ui.recipe_editor_logic import RowState
    except Exception as exc:  # pragma: no cover - Qt missing
        check("bench mode imports", False, str(exc))
        return

    app = QApplication.instance() or QApplication([])  # noqa: F841 - keeps Qt alive

    def dialog_for(rows):
        return BenchModeDialog(
            recipe_name="Clear Base",
            cone="cone 6",
            rows=rows,
            amount_unit="percent",
            batch_weight_g=1000.0,
        )

    print("== bench mode, where the glaze is weighed ==")
    flagged = dialog_for(
        [
            RowState(1, "Silica", 25.0),
            RowState(2, "Whiting", 20.0),
            RowState(3, "Lead Bisilicate", 5.0),
        ]
    )
    check("the hazard line is shown", flagged.hazard_label.isVisibleTo(flagged))
    text = flagged.hazard_label.text()
    check(
        "it names both flagged materials' hazards",
        "Silica" in text and "Lead" in text,
        text,
    )
    check(
        "it carries the care line, not just a label",
        "respirator" in text.lower() and "gloves" in text.lower(),
        text,
    )

    clean = dialog_for([RowState(1, "Whiting", 20.0), RowState(2, "Custer Feldspar", 30.0)])
    check("a glaze with no flags shows no hazard line", not clean.hazard_label.isVisibleTo(clean))

    zero = dialog_for([RowState(1, "Silica", 0.0)])
    check("a material with no amount is not flagged", not zero.hazard_label.isVisibleTo(zero))


def main() -> int:
    run_name_checks()
    run_sheet_checks()
    run_bench_mode_checks()
    print()
    for failure in failures:
        print(f"[FAIL] {failure}")
    print(f"{len(passed)} passed, {len(failures)} failed")
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())

"""
Chemistry-aware recipe search: filtering by cone, COE, durability zone and
required/excluded materials, plus the dialog that drives it.

Why this suite exists: Ctrl+K could only find text, so the questions the
chemistry engine exists to answer ("cone 6, no barium, not a durability risk")
had to be answered by opening recipes one at a time. The core matching is pure
Python and checked directly; the dialog is driven offscreen.
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from PySide6.QtWidgets import QApplication, QDialog

from core.database import get_connection
from core.models import Material, Recipe, RecipeItem, add_material, add_recipe
from core.recipe_filter import RecipeFilter, filter_recipes
from ui_dialog_support import table_state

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


def _material(conn, name: str, analysis: dict[str, float], loi: float | None = 0.0) -> int:
    return add_material(
        conn,
        Material(id=None, name=name, category="other", oxide_analysis=analysis, loi=loi),
    )


def _recipe(conn, name: str, cone: str | None, items: list[tuple[int, float, bool]]) -> int:
    return add_recipe(
        conn,
        Recipe(
            id=None,
            name=name,
            target_cone=cone,
            items=[
                RecipeItem(
                    id=None,
                    recipe_id=0,
                    material_id=material_id,
                    amount=amount,
                    is_addition=is_addition,
                )
                for material_id, amount, is_addition in items
            ],
        ),
    )


def build_library(conn) -> dict:
    silica = _material(conn, "Silica", {"SiO2": 100.0})
    whiting = _material(conn, "Whiting", {"CaO": 100.0}, loi=43.0)
    kaolin = _material(conn, "EPK Kaolin", {"SiO2": 46.0, "Al2O3": 39.0}, loi=13.0)
    barytes = _material(conn, "Barium Carbonate", {"BaO": 100.0}, loi=30.0)
    cobalt = _material(conn, "Cobalt Carbonate", {"CoO": 100.0}, loi=40.0)
    mystery = _material(conn, "Unanalysed Frit", {})

    ids = {
        "silica": silica,
        "whiting": whiting,
        "kaolin": kaolin,
        "barytes": barytes,
        "cobalt": cobalt,
        "mystery": mystery,
    }
    ids["clear"] = _recipe(
        conn, "Cone 6 Clear", "6",
        [(silica, 30.0, False), (whiting, 20.0, False), (kaolin, 50.0, False)],
    )
    ids["matte"] = _recipe(
        conn, "Cone 10 Matte", "cone 10 reduction",
        [(silica, 40.0, False), (kaolin, 60.0, False)],
    )
    ids["barium"] = _recipe(
        conn, "Barium Matte 6", "6",
        [(silica, 45.0, False), (barytes, 25.0, False), (kaolin, 30.0, False)],
    )
    ids["cobalt"] = _recipe(
        conn, "Cobalt Blue 6", "6",
        [
            (silica, 30.0, False),
            (whiting, 20.0, False),
            (kaolin, 50.0, False),
            (cobalt, 2.0, True),
        ],
    )
    ids["no_chem"] = _recipe(conn, "Unanalysed Slip", "6", [(mystery, 100.0, False)])
    ids["no_cone"] = _recipe(
        conn, "Cone Not Recorded", None,
        [(silica, 50.0, False), (whiting, 50.0, False)],
    )
    return ids


def test_core(conn, ids) -> None:
    print("== an empty filter matches everything and computes nothing ==")
    report = filter_recipes(conn, RecipeFilter())
    check("every recipe matches", len(report.matches) == 6, str(len(report.matches)))
    check("nothing is excluded", report.excluded == [], str(len(report.excluded)))
    check(
        "no chemistry is computed for a filter that asks nothing",
        all(result.coe is None for result in report.matches),
        str([(r.name, r.coe) for r in report.matches]),
    )
    check(
        "the summary counts the whole library",
        report.summary_line() == "6 of 6 recipes match",
        report.summary_line(),
    )

    print("== cone filtering is inclusive and cone-ordered ==")
    sixes = filter_recipes(conn, RecipeFilter(cone_min="5", cone_max="7"))
    six_names = {result.name for result in sixes.matches}
    check(
        "a cone 5-7 window keeps the cone 6 recipes",
        {"Cone 6 Clear", "Barium Matte 6", "Cobalt Blue 6"} <= six_names,
        str(sorted(six_names)),
    )
    check(
        "a cone 10 recipe falls outside the window",
        "Cone 10 Matte" not in six_names,
        str(sorted(six_names)),
    )
    matte_out = next(result for result in sixes.excluded if result.name == "Cone 10 Matte")
    check(
        "the exclusion says why",
        any("above" in reason and "10" in reason for reason in matte_out.reasons),
        str(matte_out.reasons),
    )
    boundary = filter_recipes(conn, RecipeFilter(cone_min="6", cone_max="6"))
    check(
        "the boundaries themselves are included",
        "Cone 6 Clear" in {result.name for result in boundary.matches},
        str(sorted(r.name for r in boundary.matches)),
    )
    no_cone = filter_recipes(conn, RecipeFilter(cone_min="5", cone_max="7"))
    missing = next(result for result in no_cone.excluded if result.name == "Cone Not Recorded")
    check(
        "a recipe with no recorded cone is excluded with a reason, not dropped",
        any("not recorded" in reason for reason in missing.reasons),
        str(missing.reasons),
    )

    print("== COE filtering uses the real engine ==")
    computed = filter_recipes(conn, RecipeFilter(cone_min="6", cone_max="6"))
    clear = next(result for result in computed.matches if result.name == "Cone 6 Clear")
    check("a matched recipe carries its computed COE", clear.coe is not None, str(clear.coe))
    check("it carries Si:Al too", clear.si_al is not None, str(clear.si_al))
    check("it carries a Stull region", bool(clear.stull_region), str(clear.stull_region))
    coe = clear.coe

    window = filter_recipes(conn, RecipeFilter(coe_min=coe - 1.0, coe_max=coe + 1.0))
    check(
        "a COE window around a recipe keeps it",
        "Cone 6 Clear" in {result.name for result in window.matches},
        str(sorted(r.name for r in window.matches)),
    )
    narrow = filter_recipes(conn, RecipeFilter(coe_min=coe + 50.0, coe_max=coe + 60.0))
    check(
        "a COE window far above it excludes it",
        "Cone 6 Clear" not in {result.name for result in narrow.matches},
        str(sorted(r.name for r in narrow.matches)),
    )
    excluded_clear = next(result for result in narrow.excluded if result.name == "Cone 6 Clear")
    check(
        "the COE exclusion names the value and the window",
        any("COE" in reason and "below" in reason for reason in excluded_clear.reasons),
        str(excluded_clear.reasons),
    )

    print("== uncomputable chemistry is reported, never hidden ==")
    check(
        "an unanalysed recipe is excluded rather than matched",
        "Unanalysed Slip" not in {result.name for result in computed.matches},
        str(sorted(r.name for r in computed.matches)),
    )
    check(
        "it is counted as unevaluated",
        [result.name for result in computed.unevaluated] == ["Unanalysed Slip"],
        str([r.name for r in computed.unevaluated]),
    )
    check(
        "the summary says how many could not be evaluated",
        "1 could not be evaluated" in computed.summary_line(),
        computed.summary_line(),
    )
    check(
        "an unanalysed recipe does not break a COE-only filter",
        filter_recipes(conn, RecipeFilter(coe_min=0.1)).matches != [],
    )

    print("== material conditions ==")
    without_silica = filter_recipes(
        conn, RecipeFilter(exclude_material_ids=frozenset({ids["silica"]}))
    )
    check(
        "excluding silica removes the recipes that contain it",
        "Cone 6 Clear" not in {result.name for result in without_silica.matches},
        str(sorted(r.name for r in without_silica.matches)),
    )
    check(
        "the exclusion names the material",
        any(
            "contains Silica" in reason
            for result in without_silica.excluded
            for reason in result.reasons
        ),
        str(without_silica.excluded[0].reasons) if without_silica.excluded else "no exclusions",
    )
    barium_only = filter_recipes(
        conn, RecipeFilter(require_material_ids=frozenset({ids["barytes"]}))
    )
    check(
        "requiring barium leaves only the barium recipe",
        [result.name for result in barium_only.matches] == ["Barium Matte 6"],
        str([r.name for r in barium_only.matches]),
    )
    missing_reason = next(result for result in barium_only.excluded if result.name == "Cone 6 Clear")
    check(
        "a missing required material is explained",
        any("missing Barium Carbonate" in reason for reason in missing_reason.reasons),
        str(missing_reason.reasons),
    )
    check(
        "an empty require list does not filter anything",
        len(filter_recipes(conn, RecipeFilter(require_material_ids=frozenset())).matches) == 6,
    )

    print("== durability zones ==")
    zone = clear.durability_zone
    other_zone = next(z for z in ("low", "moderate", "high") if z != zone)
    same_zone = filter_recipes(conn, RecipeFilter(durability_zones=frozenset({zone})))
    check(
        "the recipe matches its own zone",
        "Cone 6 Clear" in {result.name for result in same_zone.matches},
        f"zone={zone}, matched={[r.name for r in same_zone.matches]}",
    )
    other_zone_report = filter_recipes(
        conn, RecipeFilter(durability_zones=frozenset({other_zone}))
    )
    clear_out = next(
        (result for result in other_zone_report.excluded if result.name == "Cone 6 Clear"),
        None,
    )
    check(
        "a different zone excludes it with a reason",
        clear_out is not None
        and any("durability" in reason for reason in clear_out.reasons),
        str(clear_out.reasons if clear_out else "not excluded"),
    )

    print("== additions are part of the chemistry ==")
    cobalt = next(result for result in computed.matches if result.name == "Cobalt Blue 6")
    check(
        "a colorant addition does not blank the chemistry",
        cobalt.coe is not None and cobalt.si_al is not None,
        f"coe={cobalt.coe}, si_al={cobalt.si_al}",
    )

    print("== contradictory or unknown conditions are refused ==")
    cases = (
        ("an unknown cone", lambda: RecipeFilter(cone_min="99")),
        ("a backwards cone range", lambda: RecipeFilter(cone_min="10", cone_max="5")),
        ("a backwards COE range", lambda: RecipeFilter(coe_min=80, coe_max=70)),
        (
            "an unknown zone",
            lambda: RecipeFilter(durability_zones=frozenset({"banana"})),
        ),
    )
    for label, build in cases:
        try:
            build()
            check(f"{label} is refused", False, "no error")
        except ValueError:
            check(f"{label} is refused", True)


def test_dialog(conn, ids) -> None:
    from ui.chemistry_filter_dialog import ChemistryFilterDialog
    from ui.global_search_dialog import GlobalSearchDialog

    print("== dialog: the table follows the controls ==")
    dialog = ChemistryFilterDialog(conn)
    check("the dialog opens on the whole library", dialog.table.rowCount() == 6, str(dialog.table.rowCount()))
    check(
        "the summary counts what is shown",
        dialog.summary_label.text().startswith("6 of 6"),
        dialog.summary_label.text(),
    )
    dialog.set_cone_range("5", "7")
    check(
        "a cone window shrinks the table",
        dialog.table.rowCount() == len(dialog.report().matches),
        f"{dialog.table.rowCount()} rows vs {len(dialog.report().matches)} matches",
    )
    check(
        "the table lists exactly the matching recipes",
        set(dialog.result_recipe_ids()) == {result.recipe_id for result in dialog.report().matches},
        str(dialog.result_recipe_ids()),
    )
    check(
        "the summary reports exclusions",
        "could not be evaluated" in dialog.summary_label.text(),
        dialog.summary_label.text(),
    )

    dialog.set_coe_range(999.0, None)
    check("an impossible COE range empties the table", dialog.table.rowCount() == 0, str(dialog.table.rowCount()))
    check("with nothing to open, opening does nothing", dialog.open_current() is False)

    dialog.reset_conditions()
    check("reset brings the whole library back", dialog.table.rowCount() == 6, str(dialog.table.rowCount()))

    app = QApplication.instance()
    dialog.show()
    app.processEvents()
    filter_layout = table_state(dialog.table)
    dialog.hide()
    check(
        "the results table keeps one-line rows with every cell readable",
        len(filter_layout["row_heights"]) == 1
        and not dialog.table.wordWrap()
        and filter_layout["cells"] == dialog.table.rowCount() * 5
        and filter_layout["tooltips"],
        str(filter_layout),
    )

    dialog.require_material(ids["barytes"])
    check(
        "the material requirement reaches the table",
        dialog.result_recipe_ids() == [ids["barium"]],
        str(dialog.result_recipe_ids()),
    )
    dialog.reset_conditions()
    dialog.exclude_material(ids["silica"])
    remaining = {result.name for result in dialog.report().matches}
    check(
        "the material exclusion reaches the table",
        "Cone 6 Clear" not in remaining and "Cone Not Recorded" not in remaining,
        str(sorted(remaining)),
    )

    print("== dialog: opening a result ==")
    opened: list[int] = []
    dialog.open_recipe_requested.connect(opened.append)
    dialog.reset_conditions()
    dialog.set_cone_range("6", "6")
    check("the cone window leaves rows to open", dialog.table.rowCount() > 0, str(dialog.table.rowCount()))
    dialog.table.selectRow(0)
    first_id = dialog.result_recipe_ids()[0] if dialog.result_recipe_ids() else None
    check("opening a selected row succeeds", dialog.open_current() is True)
    check("it emits the recipe id", opened == [first_id], str(opened))
    check("the dialog closes once something is opened", dialog.result() == QDialog.DialogCode.Accepted)
    dialog.close()

    print("== the search dialog offers the filter ==")
    search = GlobalSearchDialog(conn)
    check(
        "the search dialog has a chemistry filter button",
        "chemistry" in search.chemistry_button.text().casefold(),
        search.chemistry_button.text(),
    )
    with patch(
        "ui.global_search_dialog.ChemistryFilterDialog.exec", lambda self: 0
    ):
        search._open_chemistry_filter()
    check("opening it does not disturb the search state", search.results() == [], str(search.results()))
    forwarded: list[int] = []
    search.recipeOpenRequested.connect(forwarded.append)
    search._on_filter_recipe_opened(ids["clear"])
    check("a recipe chosen in the filter is forwarded", forwarded == [ids["clear"]], str(forwarded))
    check(
        "the search dialog closes so the recipe can be shown",
        search.result() == QDialog.DialogCode.Accepted,
    )
    search.close()


def main() -> int:
    tmpdir = Path(tempfile.mkdtemp(prefix="glaze_recipe_filter_"))
    conn = get_connection(tmpdir / "filter.db")
    _app = QApplication.instance() or QApplication([])
    try:
        ids = build_library(conn)
        test_core(conn, ids)
        test_dialog(conn, ids)
    finally:
        conn.close()
        shutil.rmtree(tmpdir, ignore_errors=True)

    print()
    print(f"{len(passed)} passed, {len(failures)} failed")
    if failures:
        print("FAILURES:")
        for name in failures:
            print(f"  - {name}")
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())

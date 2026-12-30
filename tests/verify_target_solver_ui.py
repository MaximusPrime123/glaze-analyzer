"""
Target-UMF solver dialog suite.

Drives the real `ui.target_solver_dialog.TargetSolverDialog` against a
throwaway seeded database, with the offscreen Qt platform. The solver's own
math is covered by verify_phase2.py; these checks cover the screen: input
validation, the material pool, the displayed fit and rows, the unreachable
warning, saving a recipe, and a failed write.

Run: QT_QPA_PLATFORM=offscreen python tests/verify_target_solver_ui.py
"""

from __future__ import annotations

import os
import sys
import traceback
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from PySide6.QtWidgets import QApplication, QMessageBox

from support import seeded_conn

import ui.target_solver_dialog as solver_ui
from core.chemistry.umf import compute_umf
from core.models import (
    Recipe,
    RecipeItem,
    add_recipe,
    get_material_by_name,
    get_recipe,
)

PASS: list[str] = []
FAIL: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> bool:
    if condition:
        PASS.append(name)
        print(f"[PASS] {name}")
        return True
    FAIL.append(name + (f" -- {detail}" if detail else ""))
    print(f"[FAIL] {name}" + (f" -- {detail}" if detail else ""))
    return False


class FakeMessageBox:
    """Records the dialog's plain warnings and critical failures."""

    warnings: list[str] = []
    criticals: list[str] = []

    @classmethod
    def reset(cls) -> None:
        cls.warnings = []
        cls.criticals = []

    @classmethod
    def warning(cls, _parent, _title, text, *_args, **_kwargs):
        cls.warnings.append(text)
        return QMessageBox.StandardButton.Ok

    @classmethod
    def critical(cls, _parent, _title, text, *_args, **_kwargs):
        cls.criticals.append(text)
        return QMessageBox.StandardButton.Ok


def stock(conn, names: list[str]) -> None:
    conn.execute("DELETE FROM inventory")
    for name in names:
        material = get_material_by_name(conn, name)
        conn.execute(
            "INSERT INTO inventory (material_id, quantity, unit) VALUES (?, ?, 'g')",
            (material.id, 1000.0),
        )
    conn.commit()


def set_targets(dialog, umf) -> None:
    """Replace the default rows with every positive oxide in `umf`."""
    set_target_values(dialog, umf.all_oxides())


def set_target_values(dialog, values: dict[str, float]) -> None:
    dialog.target_table.setRowCount(0)
    for oxide, value in sorted(values.items()):
        if value > 0:
            dialog.add_target_row(oxide, value)


def make_base_recipe(conn):
    amounts = {
        "Custer Feldspar": 50.0,
        "Silica": 25.0,
        "Whiting": 15.0,
        "EPK Kaolin": 10.0,
    }
    items = []
    for name, amount in amounts.items():
        material = get_material_by_name(conn, name)
        items.append(
            RecipeItem(
                id=None,
                recipe_id=0,
                material_id=material.id,
                amount=amount,
                amount_unit="percent",
            )
        )
    recipe_id = add_recipe(
        conn,
        Recipe(
            id=None,
            name="Solver base",
            target_cone="6",
            amount_unit="percent",
            batch_weight=1000.0,
            items=items,
        ),
    )
    recipe = get_recipe(conn, recipe_id)
    pairs = [
        (get_material_by_name(conn, item.material_name), item.amount)
        for item in recipe.items
    ]
    return recipe_id, compute_umf(pairs)


def run() -> int:
    app = QApplication.instance() or QApplication([])
    conn = seeded_conn("target_solver_ui")
    original_box = solver_ui.QMessageBox
    solver_ui.QMessageBox = FakeMessageBox

    try:
        base_id, base_umf = make_base_recipe(conn)

        print("== Material pool ==")
        stock(conn, ["Custer Feldspar", "Silica", "Whiting"])
        dialog = solver_ui.TargetSolverDialog(conn)
        dialog.inventory_only.setChecked(True)
        names = {m.name for m in dialog.available_materials()}
        check("inventory-only pool has the three stocked materials", names == {
            "Custer Feldspar", "Silica", "Whiting"
        }, str(names))
        check(
            "inventory-only pool excludes a material that is not in stock",
            "EPK Kaolin" not in names,
            str(names),
        )
        dialog.inventory_only.setChecked(False)
        all_names = {m.name for m in dialog.available_materials()}
        check(
            "the whole-library pool includes the unstocked material",
            "EPK Kaolin" in all_names and len(all_names) > len(names),
            f"{len(all_names)} materials",
        )
        dialog.close()

        print("== Input validation ==")
        dialog = solver_ui.TargetSolverDialog(conn)
        default_oxides = [
            dialog.target_table.item(row, 0).text()
            for row in range(dialog.target_table.rowCount())
        ]
        check(
            "the target table offers KNaO",
            "KNaO" in default_oxides,
            str(default_oxides),
        )
        dialog.close()

        dialog = solver_ui.TargetSolverDialog(conn)
        dialog.target_table.setRowCount(0)
        dialog.add_target_row("KNaO", 0.3)
        dialog.add_target_row("SiO2", 3.0)
        targets, errors = dialog.read_targets()
        check(
            "the dialog accepts a KNaO target",
            targets == {"KNaO": 0.3, "SiO2": 3.0} and errors == [],
            f"targets={targets} errors={errors}",
        )
        dialog.add_target_row("K2O", 0.1)
        _targets, errors = dialog.read_targets()
        check(
            "the dialog refuses KNaO together with K2O",
            any("KNaO" in error and "separately" in error for error in errors),
            str(errors),
        )
        dialog.close()

        dialog = solver_ui.TargetSolverDialog(conn)
        FakeMessageBox.reset()
        dialog.name_edit.setText("")
        dialog.solve()
        check("a missing recipe name is refused", dialog.solved_result is None)
        check(
            "the refusal explains the missing name",
            any("name" in text.lower() for text in FakeMessageBox.warnings),
            str(FakeMessageBox.warnings),
        )
        check("Save is disabled before a solve", not dialog.save_button.isEnabled())
        dialog.close()

        dialog = solver_ui.TargetSolverDialog(conn)
        dialog.name_edit.setText("Blank target")
        FakeMessageBox.reset()
        dialog.solve()
        check("a blank target is refused", dialog.solved_result is None)
        check(
            "the blank-target refusal says to enter a target",
            any("at least one oxide" in text for text in FakeMessageBox.warnings),
            str(FakeMessageBox.warnings),
        )

        print("== Solve ==")
        # Now stock all four materials so the solver can reproduce the base.
        stock(conn, ["Custer Feldspar", "Silica", "Whiting", "EPK Kaolin"])
        dialog.inventory_only.setChecked(True)
        dialog.name_edit.setText("Solved from base")
        dialog.cone_edit.setText("6")
        set_targets(dialog, base_umf)

        dialog.solve()
        result = dialog.solved_result
        check("the solver returns a result", result is not None)
        check("the solve succeeds", bool(result and result.success))
        check(
            "the fit score is high when the target's own materials are stocked",
            bool(result and result.overall_fit_score >= 90.0),
            f"score={getattr(result, 'overall_fit_score', None)}",
        )
        check(
            "the status names the fit score",
            "Fit score" in dialog.status_label.text(),
            dialog.status_label.text(),
        )
        check(
            "the result table has one row per solved material",
            result is not None
            and dialog.result_table.rowCount() == len(result.weight_pct),
            f"rows={dialog.result_table.rowCount()}",
        )
        check(
            "the solved percentages sum to about 100",
            result is not None and abs(sum(result.weight_pct.values()) - 100.0) <= 0.1,
            str(sum(result.weight_pct.values()) if result else None),
        )
        check("Save is enabled after a successful solve", dialog.save_button.isEnabled())
        check(
            "the solved recipe's major materials are the expected ones",
            result is not None
            and {"Custer Feldspar", "Silica", "Whiting", "EPK Kaolin"}
            <= set(result.weight_pct),
            str(sorted(result.weight_pct) if result else None),
        )

        print("== Save ==")
        saved: list[int] = []
        dialog.recipe_saved.connect(saved.append)
        dialog.save_as_recipe()
        check("saving emits the new recipe id", len(saved) == 1, str(saved))
        saved_recipe = get_recipe(conn, saved[0]) if saved else None
        check("the saved recipe exists", saved_recipe is not None)
        check(
            "the saved recipe keeps the name and cone",
            saved_recipe is not None
            and saved_recipe.name == "Solved from base"
            and saved_recipe.target_cone == "6",
            f"{getattr(saved_recipe, 'name', None)!r} {getattr(saved_recipe, 'target_cone', None)!r}",
        )
        check(
            "the saved recipe is percent-basis at 1000 g",
            saved_recipe is not None
            and saved_recipe.amount_unit == "percent"
            and saved_recipe.batch_weight == 1000.0,
        )
        check(
            "the saved recipe has every solved material",
            saved_recipe is not None
            and len(saved_recipe.items) == len(result.weight_pct),
            f"{len(saved_recipe.items) if saved_recipe else 0} rows",
        )
        check(
            "the saved percentages sum to 100",
            saved_recipe is not None
            and abs(sum(item.amount for item in saved_recipe.items) - 100.0) <= 0.1,
            str(sum(item.amount for item in saved_recipe.items) if saved_recipe else None),
        )
        check(
            "the saved rows are all base materials, not colorants",
            saved_recipe is not None
            and all(not item.is_addition for item in saved_recipe.items),
        )

        print("== KNaO target ==")
        knao_target = {
            oxide: value
            for oxide, value in base_umf.all_oxides().items()
            if oxide not in ("K2O", "Na2O")
        }
        knao_target["KNaO"] = base_umf.umf("K2O") + base_umf.umf("Na2O")
        knao_dialog = solver_ui.TargetSolverDialog(conn)
        knao_dialog.inventory_only.setChecked(True)
        knao_dialog.name_edit.setText("Solved from KNaO target")
        set_target_values(knao_dialog, knao_target)
        knao_dialog.solve()
        knao_result = knao_dialog.solved_result
        check(
            "the solver reaches a KNaO target entered in the dialog",
            bool(knao_result and knao_result.success),
            str(knao_result.warnings if knao_result else None),
        )
        check(
            "the KNaO-target fit score is high",
            bool(knao_result and knao_result.overall_fit_score >= 90.0),
            f"score={getattr(knao_result, 'overall_fit_score', None)}",
        )
        check(
            "the KNaO target is not marked unreachable",
            knao_result is not None
            and "KNaO" not in knao_result.unreachable_oxides,
            str(getattr(knao_result, "unreachable_oxides", None)),
        )
        knao_dialog.close()

        print("== Unreachable oxide ==")
        stock(conn, ["Custer Feldspar", "Silica", "EPK Kaolin"])
        dialog = solver_ui.TargetSolverDialog(conn)
        dialog.inventory_only.setChecked(True)
        dialog.name_edit.setText("No boron")
        dialog.add_target_row("SiO2", 3.0)
        dialog.add_target_row("Al2O3", 0.35)
        dialog.add_target_row("B2O3", 0.2)
        dialog.solve()
        result = dialog.solved_result
        check("a solve with an unobtainable oxide still reports", result is not None)
        check(
            "the unreachable oxide is named",
            result is not None and "B2O3" in result.unreachable_oxides,
            str(getattr(result, "unreachable_oxides", None)),
        )
        check(
            "the screen's warnings name the unreachable oxide",
            "B2O3" in dialog.warnings_view.toPlainText(),
            dialog.warnings_view.toPlainText()[:200],
        )
        dialog.close()

        print("== Failed write ==")
        dialog = solver_ui.TargetSolverDialog(conn)
        dialog.inventory_only.setChecked(True)
        dialog.name_edit.setText("Write failure")
        set_targets(dialog, base_umf)
        dialog.solve()
        dialog.show()
        app.processEvents()
        check("the write-failure setup solved", bool(dialog.solved_result and dialog.solved_result.success))

        original_add = solver_ui.add_recipe
        solver_ui.add_recipe = lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("disk full"))
        FakeMessageBox.reset()
        dialog.save_as_recipe()
        solver_ui.add_recipe = original_add
        check(
            "a failed write is reported with a critical box",
            any("disk full" in text for text in FakeMessageBox.criticals),
            str(FakeMessageBox.criticals),
        )
        check("a failed write leaves the dialog open", dialog.isVisible())
        dialog.close()

        print("== Bad value ==")
        dialog = solver_ui.TargetSolverDialog(conn)
        dialog.name_edit.setText("Bad value")
        dialog.target_table.setRowCount(0)
        dialog.add_target_row("SiO2", 3.0)
        dialog.target_table.item(0, 1).setText("not a number")
        FakeMessageBox.reset()
        dialog.solve()
        check("a non-numeric target is refused", dialog.solved_result is None)
        check(
            "the refusal names the bad value",
            any("needs a number" in text for text in FakeMessageBox.warnings),
            str(FakeMessageBox.warnings),
        )
        dialog.close()

    finally:
        solver_ui.QMessageBox = original_box
        app.processEvents()

    print()
    print(f"{len(PASS)} passed, {len(FAIL)} failed")
    for failure in FAIL:
        print(f"  FAILED: {failure}")
    return 0 if not FAIL else 1


if __name__ == "__main__":
    try:
        code = run()
    except Exception:
        traceback.print_exc()
        code = 1
    sys.exit(code)

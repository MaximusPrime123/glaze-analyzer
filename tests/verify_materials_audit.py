"""
Validation suite for core/materials_audit.py and the screens/dialog it drives.

Two things are checked that a pure unit test could not: that the audit only
reports materials actually used in a saved recipe, and that fixing an analysis
through the real edit dialog makes its finding disappear on refresh. The Qt
parts run offscreen, so no display is needed.

Run: python tests/verify_materials_audit.py
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path

# Before PySide6 is imported.
os.environ["QT_QPA_PLATFORM"] = "offscreen"

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from PySide6.QtWidgets import QApplication, QDialog

from ui_dialog_support import table_state

from core.database import get_connection
from core.materials_audit import (
    AuditFinding,
    analysis_total,
    audit_materials,
    findings_for_material,
    format_analysis_total,
    summarise,
)
from core.models import (
    Material,
    Recipe,
    RecipeItem,
    add_material,
    add_recipe,
    list_materials,
    update_material,
)
from ui.add_material_dialog import AddMaterialDialog
from ui.materials_audit_screen import MaterialsAuditScreen
from ui.materials_cache import MaterialsCache

PASS: list[str] = []
FAIL: list[str] = []


def check(name: str, condition: bool, detail: str = ""):
    if condition:
        PASS.append(name)
    else:
        FAIL.append(name + (f" -- {detail}" if detail else ""))


def close(a: float, b: float, tol: float = 0.05) -> bool:
    return abs(a - b) <= tol


def make_material(conn, name, oxides=None, loi=None, verified=True):
    material = Material(
        id=None,
        name=name,
        category="other",
        oxide_analysis=oxides or {},
        loi=loi,
        verified=verified,
    )
    return add_material(conn, material)


def make_recipe(conn, name, material_ids, amount=20.0):
    recipe = Recipe(id=None, name=name, amount_unit="percent", batch_weight=1000.0)
    recipe.items = [
        RecipeItem(id=None, recipe_id=0, material_id=mid, amount=amount, amount_unit="percent")
        for mid in material_ids
    ]
    return add_recipe(conn, recipe)


def run():
    tmp = tempfile.mkdtemp(prefix="glaze_audit_")
    conn = get_connection(Path(tmp) / "test.db")
    app = QApplication.instance() or QApplication([])
    screen = None
    try:
        # One good material, one with no analysis, one that doesn't add up,
        # one merely unverified, and one absent from every recipe.
        good_id = make_material(
            conn, "Good Feldspar", {"SiO2": 64.0, "Al2O3": 18.0, "K2O": 12.0, "Na2O": 5.5}, loi=0.5
        )
        empty_id = make_material(conn, "Mystery Clay", {}, loi=None, verified=False)
        off_id = make_material(conn, "Bad Total", {"SiO2": 50.0, "Al2O3": 10.0}, loi=2.0, verified=False)
        unverified_id = make_material(conn, "Unconfirmed Frit", {"SiO2": 55.0, "B2O3": 25.0, "CaO": 20.0}, loi=0.2, verified=False)
        unused_id = make_material(conn, "Unused Material", {}, loi=None, verified=False)

        make_recipe(conn, "Audited Recipe", [good_id, empty_id, off_id, unverified_id])
        make_recipe(conn, "Second Recipe", [off_id])

        findings = audit_materials(conn)

        print("== findings ==")
        by_material = {}
        for finding in findings:
            by_material.setdefault(finding.material_name, []).append(finding)

        check("the well-formed material has no finding", "Good Feldspar" not in by_material)
        check("a material with no analysis is reported", "Mystery Clay" in by_material)
        check(
            "the no-analysis finding is 'no_analysis' and high severity",
            any(f.code == "no_analysis" and f.severity == "high" for f in by_material.get("Mystery Clay", [])),
        )
        check(
            "no-analysis suppresses the redundant unverified row",
            len(by_material.get("Mystery Clay", [])) == 1,
            str([f.code for f in by_material.get("Mystery Clay", [])]),
        )
        check("an analysis that misses 100% is reported", "Bad Total" in by_material)
        check(
            "the total-off finding is high severity",
            any(f.code == "total_off" and f.severity == "high" for f in by_material.get("Bad Total", [])),
        )
        check(
            "the total-off finding names the total",
            any("62" in f.detail for f in by_material.get("Bad Total", [])),
            str([f.detail for f in by_material.get("Bad Total", [])]),
        )
        check("an unverified material is reported", "Unconfirmed Frit" in by_material)
        check(
            "the unverified finding is medium severity",
            any(f.code == "unverified" and f.severity == "medium" for f in by_material.get("Unconfirmed Frit", [])),
        )
        check("a material used in no recipe is excluded", "Unused Material" not in by_material)
        check(
            "a finding lists every recipe that uses the material",
            by_material["Bad Total"][0].recipe_names == ["Audited Recipe", "Second Recipe"],
            str(by_material["Bad Total"][0].recipe_names),
        )
        check("findings are sorted high severity first", findings[0].severity == "high", findings[0].severity)

        print("== tolerance ==")
        relaxed = audit_materials(conn, tolerance=40.0)
        check(
            "a generous tolerance drops the 62% total finding",
            not any(f.code == "total_off" for f in relaxed),
        )
        strict = audit_materials(conn, tolerance=0.1)
        check(
            "a strict tolerance still leaves an exactly-100% analysis alone",
            "Good Feldspar" not in {finding.material_name for finding in strict},
        )

        print("== formatting ==")
        good = [m for m in list_materials(conn) if m.id == good_id][0]
        check("analysis_total adds oxides and LOI", close(analysis_total(good), 100.0, 0.01), str(analysis_total(good)))
        check("format_analysis_total reports the number", "100%" in format_analysis_total(good), format_analysis_total(good))
        empty = [m for m in list_materials(conn) if m.id == empty_id][0]
        check("format_analysis_total says when there is none", format_analysis_total(empty) == "no oxide analysis")
        check("findings_for_material filters to one material", len(findings_for_material(findings, off_id)) >= 1)
        check("summarise describes an empty audit", summarise([]).startswith("Every material"))
        check("summarise counts high findings", "high" in summarise(findings))

        print("== audit screen (offscreen) ==")
        cache = MaterialsCache(conn)
        screen = MaterialsAuditScreen(conn, cache)
        check("the table shows every finding", screen.table.rowCount() == len(findings), f"{screen.table.rowCount()} vs {len(findings)}")
        check("the summary line is populated", bool(screen.summary_label.text().strip()))

        screen.resize(900, 520)
        screen.show()
        app.processEvents()
        audit_layout = table_state(screen.table)
        screen.close()
        check(
            "the audit table keeps one-line rows with every cell readable",
            len(audit_layout["row_heights"]) == 1
            and audit_layout["cells"] == screen.table.rowCount() * 4
            and audit_layout["tooltips_present"],
            str(audit_layout),
        )

        screen.filter_edit.setText("Bad Total")
        check("filtering narrows the table", screen.table.rowCount() == len(by_material["Bad Total"]), str(screen.table.rowCount()))
        screen.filter_edit.setText("")
        check("clearing the filter restores every row", screen.table.rowCount() == len(findings))

        screen.table.selectRow(0)
        app.processEvents()
        check("selecting a finding enables Edit", screen.edit_btn.isEnabled())
        check("the selected material id is available", screen.selected_material_id() is not None)

        print("== fixing the analysis clears the finding ==")
        bad = [m for m in cache.materials if m.id == off_id][0]
        bad.oxide_analysis = {"SiO2": 70.0, "Al2O3": 15.0, "K2O": 14.0}
        bad.loi = 1.0
        bad.verified = True
        update_material(conn, bad)
        cache.refresh()
        screen.refresh()
        remaining_ids = {f.material_id for f in audit_materials(conn)}
        check("the corrected material no longer appears", off_id not in remaining_ids)
        check("its rows are gone from the table", all(
            screen.table.item(row, 1).text() != "Bad Total" for row in range(screen.table.rowCount())
        ))

        print("== material form warnings show before saving ==")
        total_warning_dialog = AddMaterialDialog(cache, parent=None)
        total_warning_dialog.name_edit.setText("Low Total Clay")
        total_warning_dialog.oxide_table.cellWidget(0, 0).setCurrentText("SiO2")
        total_warning_dialog.oxide_table.cellWidget(0, 1).setValue(50.0)
        check(
            "an oxide total outside the usual range warns while editing",
            total_warning_dialog.warning_label.isVisibleTo(total_warning_dialog)
            and "outside the usual" in total_warning_dialog.warning_label.text()
            and "50.0%" in total_warning_dialog.warning_label.text(),
            total_warning_dialog.warning_label.text(),
        )
        mid_warning_dialog = AddMaterialDialog(cache, parent=None)
        mid_warning_dialog.name_edit.setText("Mid Total Clay")
        mid_warning_dialog.oxide_table.cellWidget(0, 0).setCurrentText("SiO2")
        mid_warning_dialog.oxide_table.cellWidget(0, 1).setValue(94.0)
        check(
            "a total 6 points off warns while editing, matching the recipe warning",
            mid_warning_dialog.warning_label.isVisibleTo(mid_warning_dialog)
            and "94.0%" in mid_warning_dialog.warning_label.text()
            and "97-103" in mid_warning_dialog.warning_label.text(),
            mid_warning_dialog.warning_label.text(),
        )
        mid_warning_dialog.close()
        total_warning_dialog._on_accept()
        saved_low = total_warning_dialog.created_material
        check(
            "a warning does not block the save",
            total_warning_dialog.result() == QDialog.DialogCode.Accepted
            and saved_low is not None
            and saved_low.name == "Low Total Clay"
            and close(saved_low.oxide_analysis.get("SiO2", 0.0), 50.0, 0.01),
            f"result={total_warning_dialog.result()} saved={saved_low!r}",
        )

        empty_warning_dialog = AddMaterialDialog(cache, parent=None)
        empty_warning_dialog.name_edit.setText("No Analysis Frit")
        check(
            "an empty analysis warns while editing",
            empty_warning_dialog.warning_label.isVisibleTo(empty_warning_dialog)
            and "No oxide analysis entered" in empty_warning_dialog.warning_label.text(),
            empty_warning_dialog.warning_label.text(),
        )
        empty_warning_dialog._on_accept()
        saved_empty = empty_warning_dialog.created_material
        check(
            "the empty-analysis warning does not block the save",
            empty_warning_dialog.result() == QDialog.DialogCode.Accepted
            and saved_empty is not None
            and saved_empty.name == "No Analysis Frit"
            and saved_empty.oxide_analysis == {},
            f"result={empty_warning_dialog.result()} saved={saved_empty!r}",
        )

        print("== compound helper in AddMaterialDialog (offscreen) ==")
        dialog = AddMaterialDialog(cache, parent=None)
        dialog.compound_combo.setCurrentText("Whiting")
        dialog.compound_amount_spin.setValue(25.0)
        dialog._on_add_compound()
        entries = {entry.oxide: entry.weight_pct for entry in dialog._oxide_entries()}
        check("25% whiting adds ~14.0% CaO", close(entries.get("CaO", 0.0), 14.01, 0.05), str(entries))
        check("25% whiting adds ~11.0% LOI", close(dialog.loi_spin.value(), 10.99, 0.05), str(dialog.loi_spin.value()))
        dialog._on_add_compound()
        entries = {entry.oxide: entry.weight_pct for entry in dialog._oxide_entries()}
        check("the merged row now holds ~28.0% CaO", close(entries.get("CaO", 0.0), 28.01, 0.05), str(entries))
        check("there is only one CaO row", sum(1 for oxide in entries if oxide.lower() == "cao") == 1)
        dialog.close()

        print("== compound helper in edit mode ==")
        existing = [m for m in cache.materials if m.id == good_id][0]
        edit_dialog = AddMaterialDialog(cache, existing_material=existing, parent=None)
        rows_before = edit_dialog.oxide_table.rowCount()
        edit_dialog.compound_combo.setCurrentText("Whiting")
        edit_dialog.compound_amount_spin.setValue(100.0)
        edit_dialog._on_add_compound()
        entries = {entry.oxide: entry.weight_pct for entry in edit_dialog._oxide_entries()}
        check(
            "editing a material keeps its existing oxide rows",
            edit_dialog.oxide_table.rowCount() == rows_before + 1,
            f"{edit_dialog.oxide_table.rowCount()} vs {rows_before} (+1 for CaO, which it did not have)",
        )
        check("the existing SiO2 value is untouched", close(entries.get("SiO2", 0.0), 64.0, 0.01), str(entries))
        check("the new CaO row holds ~56%", close(entries.get("CaO", 0.0), 56.03, 0.05), str(entries))
        edit_dialog.close()

    finally:
        if screen is not None:
            screen.deleteLater()
        conn.close()
        shutil.rmtree(tmp, ignore_errors=True)

    print()
    print(f"{len(PASS)} passed, {len(FAIL)} failed")
    if FAIL:
        print("\nFAILURES:")
        for failure in FAIL:
            print(f"  - {failure}")
    return len(FAIL) == 0


if __name__ == "__main__":
    sys.exit(0 if run() else 1)

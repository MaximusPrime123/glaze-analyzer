"""
Clay body COE entered in ppm/°C is converted like a measured glaze COE.

Why this suite exists: the measured glaze COE accepts ppm/°C (×10⁻⁶/°C) and
converts it to the app's ×10⁻⁷/°C unit, but the clay body COE was stuck at
×10⁻⁷/°C. A body value copied from a supplier sheet as 50 ppm/°C then sat 10×
too low in every fit check. This suite pins the conversion, the stored value
and unit, the conversion note, and every place the fit check reads body COE.

Run: python tests/verify_clay_body_coe.py
"""

from __future__ import annotations

import os
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtWidgets import QApplication

from support import seeded_conn

from core.database import SCHEMA_VERSION, get_connection, schema_version
from core.fit_record import predicted_risk
from core.models import (
    ClayBody,
    FiringTest,
    Material,
    Recipe,
    add_clay_body,
    add_firing_test,
    add_material,
    clay_body_coe_conversion_note,
    clay_body_coe_in_app_unit,
    get_clay_body,
    get_material_by_name,
    list_firing_tests,
    list_recipe_revisions,
    save_recipe,
    update_clay_body,
)
from core.test_records import COE_UNIT
from ui.clay_bodies_screen import ClayBodiesScreen
from ui.clay_body_dialog import ClayBodyDialog
from ui.fit_record_panel import FitRecordPanel
from ui.recipe_comparison_logic import build_clay_body_rows, build_fit_rows, compute_snapshot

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


def main() -> int:
    app = QApplication.instance() or QApplication([])

    print("== the conversion matches a measured glaze COE ==")
    ppm_body = ClayBody(id=None, name="PPM Body", coe=50.0, coe_unit="ppm/°C")
    check("50 ppm/°C converts to 500 ×10⁻⁷/°C", clay_body_coe_in_app_unit(ppm_body) == 500.0,
          str(clay_body_coe_in_app_unit(ppm_body)))
    note = clay_body_coe_conversion_note(ppm_body)
    check(
        "the conversion note names both values and units",
        "converted from 50 ppm/°C to 500 ×10⁻⁷/°C" in note and "ppm/°C = ×10⁻⁶/°C" in note,
        note,
    )
    micro_body = ClayBody(id=None, name="Micro Body", coe=40.0, coe_unit="×10⁻⁶/°C")
    check("×10⁻⁶/°C converts by the same factor", clay_body_coe_in_app_unit(micro_body) == 400.0,
          str(clay_body_coe_in_app_unit(micro_body)))
    imperial_body = ClayBody(id=None, name="Imperial Body", coe=4.5, coe_unit="×10⁻⁶ in/in/°F")
    check(
        "4.5 ×10⁻⁶ in/in/°F converts to 81 ×10⁻⁷/°C",
        clay_body_coe_in_app_unit(imperial_body) == 81.0,
        str(clay_body_coe_in_app_unit(imperial_body)),
    )
    imperial_note = clay_body_coe_conversion_note(imperial_body)
    check(
        "the imperial clay body note states its own basis",
        "converted from 4.5 ×10⁻⁶ in/in/°F to 81 ×10⁻⁷/°C" in imperial_note
        and "×10⁻⁶ in/in/°F = 18 ×10⁻⁷/°C" in imperial_note
        and "ppm/°C" not in imperial_note,
        imperial_note,
    )
    app_body = ClayBody(id=None, name="App Body", coe=500.0, coe_unit=COE_UNIT)
    check("an app-unit COE is used as entered", clay_body_coe_in_app_unit(app_body) == 500.0)
    check("an app-unit COE has no conversion note", clay_body_coe_conversion_note(app_body) == "")
    legacy_body = ClayBody(id=None, name="Legacy Body", coe=60.0)
    check("an older row with no unit reads as the app unit", clay_body_coe_in_app_unit(legacy_body) == 60.0)
    check("an older row with no unit has no conversion note", clay_body_coe_conversion_note(legacy_body) == "")
    bad_unit_body = ClayBody(id=None, name="Bad Unit Body", coe=50.0, coe_unit="in/in/°F")
    check("an unsupported unit gives no usable COE", clay_body_coe_in_app_unit(bad_unit_body) is None)
    check("an unsupported unit has no conversion note", clay_body_coe_conversion_note(bad_unit_body) == "")
    zero_body = ClayBody(id=None, name="Zero Body", coe=0.0, coe_unit="ppm/°C")
    check("a zero COE is not usable", clay_body_coe_in_app_unit(zero_body) is None)

    print("== the entered value and unit are stored ==")
    conn = seeded_conn("clay_body_coe")
    try:
        body_id = add_clay_body(conn, ppm_body)
        stored = get_clay_body(conn, body_id)
        check(
            "add keeps the ppm/°C value and unit",
            stored is not None and stored.coe == 50.0 and stored.coe_unit == "ppm/°C",
            str(stored),
        )
        stored.coe = 55.0
        stored.coe_unit = "ppm/°C"
        update_clay_body(conn, stored)
        again = get_clay_body(conn, body_id)
        check(
            "update keeps the changed value and unit",
            again is not None and again.coe == 55.0 and again.coe_unit == "ppm/°C",
            str(again),
        )
        check("the converted value follows the stored value", clay_body_coe_in_app_unit(again) == 550.0)

        print("== the dialog takes ppm/°C and shows the conversion ==")
        dialog = ClayBodyDialog(conn)
        dialog.name_edit.setText("Dialog PPM Body")
        dialog.coe_enabled.setChecked(True)
        check("ticking COE fills the app unit by default", dialog.coe_unit_edit.text() == COE_UNIT,
              dialog.coe_unit_edit.text())
        dialog.coe_edit.setText("50")
        dialog.coe_unit_edit.setText("ppm/°C")
        check(
            "the dialog shows the converted value before saving",
            not dialog.coe_conversion_label.isHidden()
            and "Will save 50 ppm/°C" in dialog.coe_conversion_label.text()
            and "500 ×10⁻⁷/°C" in dialog.coe_conversion_label.text(),
            dialog.coe_conversion_label.text(),
        )
        dialog._on_accept()
        saved = dialog.saved_clay_body
        check(
            "the dialog saves the entered value and unit",
            saved is not None and saved.coe == 50.0 and saved.coe_unit == "ppm/°C",
            str(saved),
        )
        if saved is not None and saved.id is not None:
            edit_dialog = ClayBodyDialog(conn, existing_clay_body=get_clay_body(conn, saved.id))
            check(
                "editing shows the entered ppm/°C value and unit",
                edit_dialog.coe_edit.text() == "50"
                and edit_dialog.coe_unit_edit.text() == "ppm/°C"
                and not edit_dialog.coe_conversion_label.isHidden(),
                f"{edit_dialog.coe_edit.text()!r} {edit_dialog.coe_unit_edit.text()!r}",
            )
            edit_dialog.close()
        dialog.close()

        imperial_dialog = ClayBodyDialog(conn)
        imperial_dialog.name_edit.setText("Imperial Dialog Body")
        imperial_dialog.coe_enabled.setChecked(True)
        imperial_dialog.coe_edit.setText("4.5")
        imperial_dialog.coe_unit_edit.setText("×10⁻⁶ in/in/°F")
        check(
            "the dialog shows the imperial conversion before saving",
            not imperial_dialog.coe_conversion_label.isHidden()
            and "Will save 4.5 ×10⁻⁶ in/in/°F" in imperial_dialog.coe_conversion_label.text()
            and "81 ×10⁻⁷/°C" in imperial_dialog.coe_conversion_label.text()
            and "×10⁻⁶ in/in/°F = 18 ×10⁻⁷/°C" in imperial_dialog.coe_conversion_label.text(),
            imperial_dialog.coe_conversion_label.text(),
        )
        imperial_dialog._on_accept()
        check(
            "the dialog saves the imperial value and unit",
            imperial_dialog.saved_clay_body is not None
            and imperial_dialog.saved_clay_body.coe == 4.5
            and imperial_dialog.saved_clay_body.coe_unit == "×10⁻⁶ in/in/°F",
            str(imperial_dialog.saved_clay_body),
        )
        imperial_dialog.close()

        plain = ClayBodyDialog(conn)
        plain.name_edit.setText("Plain App Body")
        plain.coe_enabled.setChecked(True)
        plain.coe_edit.setText("500")
        check(
            "an app-unit entry shows no conversion note",
            plain.coe_unit_edit.text() == COE_UNIT and plain.coe_conversion_label.isHidden(),
            plain.coe_conversion_label.text(),
        )
        plain._on_accept()
        check(
            "an app-unit save stores the value and the app unit",
            plain.saved_clay_body is not None
            and plain.saved_clay_body.coe == 500.0
            and plain.saved_clay_body.coe_unit == COE_UNIT,
            str(plain.saved_clay_body),
        )
        plain.close()

        no_coe = ClayBodyDialog(conn)
        no_coe.name_edit.setText("No COE Body")
        no_coe._on_accept()
        check(
            "a body with no COE saves no value and no unit",
            no_coe.saved_clay_body is not None
            and no_coe.saved_clay_body.coe is None
            and no_coe.saved_clay_body.coe_unit == "",
            str(no_coe.saved_clay_body),
        )
        no_coe.close()

        bad_unit = ClayBodyDialog(conn)
        bad_unit.name_edit.setText("Bad Unit Dialog Body")
        bad_unit.coe_enabled.setChecked(True)
        bad_unit.coe_edit.setText("50")
        bad_unit.coe_unit_edit.setText("in/in/°F")
        bad_unit._on_accept()
        check(
            "the dialog rejects an unsupported COE unit",
            bad_unit.saved_clay_body is None
            and not bad_unit.error_label.isHidden()
            and "not supported" in bad_unit.error_label.text(),
            bad_unit.error_label.text(),
        )
        bad_unit.close()

        blank_unit = ClayBodyDialog(conn)
        blank_unit.name_edit.setText("Blank Unit Dialog Body")
        blank_unit.coe_enabled.setChecked(True)
        blank_unit.coe_edit.setText("50")
        blank_unit.coe_unit_edit.setText("")
        blank_unit._on_accept()
        check(
            "the dialog rejects a blank COE unit",
            blank_unit.saved_clay_body is None
            and not blank_unit.error_label.isHidden()
            and "as the COE unit" in blank_unit.error_label.text(),
            blank_unit.error_label.text(),
        )
        blank_unit.close()

        zero = ClayBodyDialog(conn)
        zero.name_edit.setText("Zero Dialog Body")
        zero.coe_enabled.setChecked(True)
        zero.coe_edit.setText("0")
        zero._on_accept()
        check(
            "the dialog rejects a zero COE",
            zero.saved_clay_body is None
            and not zero.error_label.isHidden()
            and "greater than zero" in zero.error_label.text(),
            zero.error_label.text(),
        )
        zero.close()

        print("== the Clay Bodies tab and fit advice use the converted value ==")
        glaze_items = [
            (get_material_by_name(conn, name), amount)
            for name, amount in [
                ("Ferro Frit 3124", 30.0),
                ("Custer Feldspar", 25.0),
                ("Silica", 20.0),
                ("EPK Kaolin", 15.0),
                ("Wollastonite", 10.0),
            ]
        ]
        glaze_id = save_recipe(
            conn,
            Recipe(id=None, name="Fit Glaze", target_cone="cone 6"),
            [(material.id, amount, "percent", False) for material, amount in glaze_items],
        )
        body_material = add_material(
            conn,
            Material(
                id=None,
                name="Fit Body Material",
                oxide_analysis={
                    "SiO2": 70.0,
                    "Al2O3": 22.0,
                    "Fe2O3": 0.6,
                    "TiO2": 0.2,
                    "K2O": 3.5,
                    "Na2O": 2.0,
                    "CaO": 1.2,
                    "MgO": 0.2,
                },
            ),
        )
        body_recipe_id = save_recipe(
            conn,
            Recipe(id=None, name="Fit Body Mix", target_cone="cone 6"),
            [(body_material, 100.0, "percent", False)],
        )
        screen_body_id = add_clay_body(
            conn,
            ClayBody(id=None, name="Screen PPM Body", coe=50.0, coe_unit="ppm/°C", recipe_id=body_recipe_id),
        )
        screen = ClayBodiesScreen(conn)
        screen.resize(900, 760)
        screen.show()
        app.processEvents()
        row = next(
            index for index in range(screen.table.rowCount())
            if screen.table.item(index, 0).text() == "Screen PPM Body"
        )
        coe_cell = screen.table.item(row, 4)
        check("the table shows the converted COE", coe_cell.text() == "500", coe_cell.text())
        check(
            "the table tooltip shows the conversion note",
            "converted from 50 ppm/°C to 500 ×10⁻⁷/°C" in coe_cell.toolTip(),
            coe_cell.toolTip(),
        )
        screen.table.selectRow(row)
        app.processEvents()
        glaze_index = screen.glaze_combo.findData(glaze_id)
        screen.glaze_combo.setCurrentIndex(glaze_index)
        app.processEvents()
        advice = screen._current_glaze_advice
        check(
            "the fit advice compares against the converted body COE",
            advice is not None and advice.body_coe == 500.0,
            str(advice.body_coe if advice else None),
        )
        check(
            "the fit advice prints the converted body COE and the conversion note",
            "body COE about 500.0" in screen.glaze_fit_label.text()
            and "converted from 50 ppm/°C to 500 ×10⁻⁷/°C" in screen.glaze_fit_label.text(),
            screen.glaze_fit_label.text(),
        )
        screen.preview_target_combo.setCurrentIndex(screen.preview_target_combo.findData("glaze"))
        screen.preview_material_combo.setCurrentIndex(screen.preview_material_combo.findText("Silica"))
        app.processEvents()
        check(
            "the trial preview uses the converted body COE and shows the note",
            "Body COE (entered): 500.0 -> 500.0" in screen.preview_label.text()
            and "converted from 50 ppm/°C to 500 ×10⁻⁷/°C" in screen.preview_label.text(),
            screen.preview_label.text(),
        )
        screen.close()

        print("== the recipe comparison and the firing fit check use it too ==")
        comparison_body = ClayBody(
            id=None, name="Compare PPM Body", coe=50.0, coe_unit="ppm/°C", recipe_id=body_recipe_id
        )
        body_rows = dict(build_clay_body_rows(comparison_body))
        check("the comparison COE row shows the converted value", body_rows.get("COE (x10⁻⁷/°C)") == "500",
              str(body_rows))
        snapshot = compute_snapshot(glaze_items)
        check("the comparison snapshot has chemistry", snapshot is not None and snapshot.coe is not None)
        fit_row = build_fit_rows([comparison_body], snapshot)[0]
        check(
            "the comparison fit detail uses the converted COE and names the conversion",
            "500" in fit_row[1][0].detail and "converted from 50 ppm/°C to 500 ×10⁻⁷/°C" in fit_row[1][0].detail,
            fit_row[1][0].detail,
        )

        revision = list_recipe_revisions(conn, glaze_id)[0]
        firing_id = add_firing_test(
            conn,
            FiringTest(
                id=None,
                recipe_id=glaze_id,
                date_fired="2026-02-01",
                cone_fired="6",
                defects=[],
                clay_body_id=screen_body_id,
                recipe_revision_id=revision.id,
            ),
        )
        firing = next(test for test in list_firing_tests(conn, glaze_id) if test.id == firing_id)
        risk = predicted_risk(conn, firing)
        check(
            "the firing fit check uses the converted body COE",
            risk.ok and risk.body_coe == 500.0,
            str(risk.body_coe),
        )
        check(
            "the firing fit check carries the conversion note",
            "converted from 50 ppm/°C to 500 ×10⁻⁷/°C" in risk.body_conversion_note,
            risk.body_conversion_note,
        )
        check("the fit check compares the converted body COE", risk.zone != "unknown", f"zone={risk.zone}")
        panel = FitRecordPanel()
        panel.set_context(conn, glaze_id)
        panel.show()
        app.processEvents()
        panel_body_cell = panel.table.item(0, 1)
        check(
            "the fit panel tooltip on the clay body names the conversion",
            panel_body_cell is not None
            and "converted from 50 ppm/°C to 500 ×10⁻⁷/°C" in panel_body_cell.toolTip(),
            panel_body_cell.toolTip() if panel_body_cell else "",
        )
        panel.close()

        unanalysed_id = add_clay_body(conn, ClayBody(id=None, name="Bad Unit Firing Body", coe=50.0, coe_unit="in/in/°F"))
        bad_firing_id = add_firing_test(
            conn,
            FiringTest(
                id=None,
                recipe_id=glaze_id,
                date_fired="2026-02-02",
                cone_fired="6",
                defects=[],
                clay_body_id=unanalysed_id,
                recipe_revision_id=revision.id,
            ),
        )
        bad_firing = next(test for test in list_firing_tests(conn, glaze_id) if test.id == bad_firing_id)
        bad_risk = predicted_risk(conn, bad_firing)
        check(
            "a body COE in an unsupported unit is not used in the prediction",
            not bad_risk.ok
            and bad_risk.body_coe is None
            and any("unit that fit checks cannot use" in warning for warning in bad_risk.warnings),
            " | ".join(bad_risk.warnings),
        )
    finally:
        conn.close()

    print("== an older database gains the unit column in place ==")
    workdir = Path(tempfile.mkdtemp(prefix="glaze_clay_body_coe_migrate_"))
    db_path = workdir / "legacy.db"
    legacy = sqlite3.connect(db_path)
    legacy.executescript(
        """
        CREATE TABLE clay_bodies (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL UNIQUE,
            cone_range TEXT DEFAULT '',
            coe REAL,
            notes TEXT DEFAULT '',
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            updated_at TEXT NOT NULL DEFAULT (datetime('now'))
        );
        INSERT INTO clay_bodies (name, coe) VALUES ('Old body', 60.0);
        PRAGMA user_version = 20;
        """
    )
    legacy.commit()
    legacy.close()
    migrated = get_connection(db_path)
    try:
        columns = {row[1] for row in migrated.execute("PRAGMA table_info(clay_bodies)")}
        check("the clay_bodies table has the new unit column", "coe_unit" in columns, str(columns))
        old = migrated.execute("SELECT * FROM clay_bodies WHERE name = 'Old body'").fetchone()
        check("the old row keeps its COE and takes a blank unit", old["coe"] == 60.0 and old["coe_unit"] == "",
              f"{old['coe']} {old['coe_unit']!r}")
        check("the migrated database is stamped at the new version",
              schema_version(migrated) == SCHEMA_VERSION and SCHEMA_VERSION >= 21,
              str(schema_version(migrated)))
    finally:
        migrated.close()
        shutil.rmtree(workdir, ignore_errors=True)

    print()
    if failures:
        print(f"{len(passed)} passed, {len(failures)} failed")
        for name in failures:
            print(f"  FAILED: {name}")
        return 1
    print(f"{len(passed)} passed, 0 failed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

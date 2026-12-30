#!/usr/bin/env python3
"""
Ceramic Glaze Analyzer -- desktop app entry point (Phase 3).

Run: python main.py

Requires PySide6 (see requirements.txt: `pip install -r requirements.txt`).
Uses the same data/glaze_analyzer.db that init_db.py creates/seeds --
run `python init_db.py` first if you haven't already.

Smoke test (used by build.ps1 -Smoke and tools/release_check.ps1):

    python main.py --smoke-test [--smoke-report PATH]

Opens a throwaway database in the system temp folder, builds the real
MainWindow against it, checks the schema and the expected tabs, saves a recipe,
opens the Inventory, Chemistry and Materials Database tabs, the Add
Material, Preferences and stock history dialogs, imports the bundled
Ceramic_materials.xlsx through its Tools menu action, imports a small .xls
file through Tools -> Import materials from a file..., and saves a measured COE
and a clay body COE entered in ppm/°C, checking each conversion note and
converted value. It
never reads or writes data/ beside this file, needs no display, and exits 0 only
if all of that worked. `--smoke-report` additionally writes the same result as
JSON -- the packaged exe is built without a console (`console=False` in
GlazeAnalyzer.spec), so a file is the only way a build script can read it.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import traceback
from pathlib import Path

# So `python main.py` works regardless of the current working directory.
sys.path.insert(0, str(Path(__file__).resolve().parent))

from core.database import DEFAULT_DB_PATH, get_connection  # noqa: E402

# Tables this smoke test insists on, because they are the most recently added
# and the easiest for a stale packaged build to be missing entirely.
REQUIRED_TABLES = ("firings", "inventory_movements", "undo_journal")
# Tabs that must exist for the window to count as "the current app", not an
# old build that merely starts.
REQUIRED_TABS = ("Kiln Log", "Variants", "Materials Audit", "Firing History")


def _parse_args(argv: list[str]) -> tuple[bool, Path | None]:
    smoke = False
    report: Path | None = None
    index = 1
    while index < len(argv):
        arg = argv[index]
        if arg == "--smoke-test":
            smoke = True
        elif arg == "--smoke-report" and index + 1 < len(argv):
            index += 1
            report = Path(argv[index]).expanduser().resolve()
        index += 1
    return smoke, report


def _write_report(path: Path | None, payload: dict) -> None:
    if path is None:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")


def _tab_labels(window) -> list[str]:
    from PySide6.QtWidgets import QTabWidget

    labels: list[str] = []
    for widget in window.findChildren(QTabWidget):
        for index in range(widget.count()):
            labels.append(widget.tabText(index))
    return labels


def smoke_test(report_path: Path | None = None) -> int:
    """Build the real window against a temp database and report what it saw.

    Deliberately returns an exit code instead of raising: a frozen GUI app has
    no console, so the build script's only signals are the exit code and the
    report file. Both are written on failure too.
    """
    payload: dict = {"ok": False, "marker": "", "error": None}
    workdir = Path(tempfile.mkdtemp(prefix="glaze_smoke_"))
    try:
        # Offscreen and a private settings scope: the smoke run must not need a
        # display and must not read or write the user's real preferences.
        os.environ["QT_QPA_PLATFORM"] = "offscreen"

        from PySide6.QtCore import QSettings
        from PySide6.QtWidgets import QApplication

        settings_dir = workdir / "settings"
        settings_dir.mkdir()
        QSettings.setDefaultFormat(QSettings.Format.IniFormat)
        QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, str(settings_dir))

        from core.database import SCHEMA_VERSION, get_connection, schema_version

        db_path = workdir / "data" / "smoke.db"
        db_path.parent.mkdir()
        conn = get_connection(db_path)
        try:
            version = schema_version(conn)
            if version != SCHEMA_VERSION:
                raise RuntimeError(
                    f"schema version is {version}, expected {SCHEMA_VERSION} -- "
                    "this build's migration did not run"
                )
            present = {
                row["name"]
                for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
            }
            missing = [table for table in REQUIRED_TABLES if table not in present]
            if missing:
                raise RuntimeError(f"schema is missing table(s): {', '.join(missing)}")
            test_columns = {
                row["name"] for row in conn.execute("PRAGMA table_info(firing_tests)")
            }
            if "firing_id" not in test_columns:
                raise RuntimeError("firing_tests is missing firing_id (schema v3 not applied)")
            from core.seed import seed_materials

            seed_materials(conn)
            conn.commit()

            app = QApplication.instance() or QApplication([])
            from ui.main_window import MainWindow

            window = MainWindow(db_path=db_path)
            # The window opens its own connection; closing only the widget
            # leaves that handle open, and Windows then refuses to delete the
            # temp folder. Take it down explicitly.
            window_conn = getattr(window, "conn", None)
            try:
                labels = _tab_labels(window)
                missing_tabs = [tab for tab in REQUIRED_TABS if tab not in labels]
                if missing_tabs:
                    raise RuntimeError(
                        "window is missing tab(s): " + ", ".join(missing_tabs)
                    )
                tab_count = len(labels)
                from ui.add_material_dialog import AddMaterialDialog

                material_dialog = AddMaterialDialog(window.cache)
                try:
                    if material_dialog.windowTitle() != "Add New Material":
                        raise RuntimeError(
                            "the Add Material dialog has the wrong title: "
                            + material_dialog.windowTitle()
                        )
                    if material_dialog.oxide_table.columnCount() == 0:
                        raise RuntimeError(
                            "the Add Material dialog did not build its oxide table"
                        )
                finally:
                    material_dialog.close()
                    material_dialog.deleteLater()

                from core.models import (
                    get_inventory_item,
                    get_material_by_name,
                    get_recipe,
                    list_materials,
                )
                from ui.inventory_history_dialog import InventoryHistoryDialog

                materials = list_materials(window_conn)
                if not materials:
                    raise RuntimeError("the smoke library has no material for stock history")

                window.editor.name_edit.setText("Smoke test recipe")
                material_field = window.editor.base_table.cellWidget(
                    0, window.editor.COL_MATERIAL
                )
                material_field.set_material(materials[0])
                amount_spin = window.editor.base_table.cellWidget(
                    0, window.editor.COL_AMOUNT
                )
                amount_spin.setValue(50.0)
                window._on_save_recipe()
                saved_recipe = (
                    get_recipe(window_conn, window.current_recipe_id)
                    if window.current_recipe_id is not None
                    else None
                )
                if (
                    saved_recipe is None
                    or saved_recipe.name != "Smoke test recipe"
                    or len(saved_recipe.items) != 1
                ):
                    raise RuntimeError("saving a recipe through the window did not write it")

                tabs = window.side_tabs
                opened: list[str] = []
                for label, title in (
                    ("Inventory", "Inventory & Shopping List"),
                    ("Chemistry", "Chemistry"),
                    ("Materials database", "Materials Database"),
                ):
                    index = next(
                        (
                            i
                            for i in range(tabs.count())
                            if tabs.tabText(i).replace("&&", "&") == title
                        ),
                        -1,
                    )
                    if index < 0:
                        raise RuntimeError(f"the window has no {title} tab")
                    tabs.setCurrentIndex(index)
                    app.processEvents()
                    opened.append(label)
                if window.inventory_panel.needs_table.columnCount() == 0:
                    raise RuntimeError("the Inventory tab did not build its table")
                if window.chem_panel.umf_table.columnCount() == 0:
                    raise RuntimeError("the Chemistry tab did not build its UMF table")
                if window.materials_browser.table.rowCount() == 0:
                    raise RuntimeError("the Materials Database tab shows no materials")

                history_dialog = InventoryHistoryDialog(
                    window_conn, materials[0].id, materials[0].name
                )
                try:
                    if not history_dialog.windowTitle().startswith("Stock history"):
                        raise RuntimeError(
                            "the stock history window has the wrong title: "
                            + history_dialog.windowTitle()
                        )
                    if not history_dialog.summary_label.text().strip():
                        raise RuntimeError(
                            "the stock history window did not fill its summary"
                        )
                finally:
                    history_dialog.close()
                    history_dialog.deleteLater()

                from ui.preferences_dialog import PreferencesDialog

                preferences_dialog = PreferencesDialog(window.settings)
                try:
                    if preferences_dialog.windowTitle() != "Preferences":
                        raise RuntimeError(
                            "the Preferences dialog has the wrong title: "
                            + preferences_dialog.windowTitle()
                        )
                    if preferences_dialog.unit_combo.count() == 0:
                        raise RuntimeError(
                            "the Preferences dialog did not build its controls"
                        )
                finally:
                    preferences_dialog.close()
                    preferences_dialog.deleteLater()

                from PySide6.QtCore import QTimer
                from PySide6.QtWidgets import QMenu
                from core.undo_journal import list_undo_points
                from ui.material_import_dialog import MaterialImportDialog

                bundled_action = next(
                    (
                        action
                        for menu in window.findChildren(QMenu)
                        for action in menu.actions()
                        if action.text().replace("&", "")
                        == "Import the bundled material list\u2026"
                    ),
                    None,
                )
                if bundled_action is None:
                    raise RuntimeError("the Tools menu has no bundled material list action")
                bundled_state: dict = {}

                def drive_bundled_import() -> None:
                    dialog = next(
                        (
                            widget
                            for widget in QApplication.topLevelWidgets()
                            if isinstance(widget, MaterialImportDialog)
                        ),
                        None,
                    )
                    if dialog is None:
                        active = QApplication.activeModalWidget()
                        if active is not None:
                            active.reject()
                        bundled_state["error"] = "the import dialog did not open"
                        return
                    try:
                        bundled_state["rows"] = (
                            len(dialog._table.rows) if dialog._table is not None else 0
                        )
                        bundled_state["path"] = dialog.path_edit.text()
                        bundled_state["name_mapped"] = (
                            dialog.current_mapping().get(0) == "name"
                        )
                        dialog.import_btn.click()
                    finally:
                        if dialog.isVisible():
                            dialog.reject()

                QTimer.singleShot(0, drive_bundled_import)
                bundled_action.trigger()
                app.processEvents()
                if bundled_state.get("error"):
                    raise RuntimeError(bundled_state["error"])
                if (
                    bundled_state.get("rows", 0) < 30
                    or not bundled_state.get("name_mapped")
                    or Path(bundled_state.get("path", "")).name != "Ceramic_materials.xlsx"
                ):
                    raise RuntimeError(
                        f"the bundled import preview is wrong: {bundled_state}"
                    )
                alberta = get_material_by_name(window_conn, "Alberta Slip")
                if alberta is None:
                    raise RuntimeError("the bundled import did not add Alberta Slip")
                alberta_stock = get_inventory_item(window_conn, alberta.id)
                if (
                    alberta_stock is None
                    or alberta_stock.quantity != 10.0
                    or alberta_stock.unit != "lb"
                ):
                    raise RuntimeError(
                        f"the bundled import did not fill Alberta Slip stock: {alberta_stock}"
                    )
                bundled_state["stock_filled"] = True
                bundled_state["stock_amount"] = "10 lb"
                undo_labels = [point.label for point in list_undo_points(window_conn)]
                if "Import bundled materials — Ceramic_materials.xlsx" not in undo_labels:
                    raise RuntimeError("the bundled import left no undo point")

                xls_path = _smoke_xls_path()
                if not xls_path.is_file():
                    raise RuntimeError(f"the smoke .xls fixture is missing: {xls_path}")
                xls_action = next(
                    (
                        action
                        for menu in window.findChildren(QMenu)
                        for action in menu.actions()
                        if action.text().replace("&", "")
                        == "Import materials from a file…"
                    ),
                    None,
                )
                if xls_action is None:
                    raise RuntimeError("the Tools menu has no file material import action")
                xls_state: dict = {}

                def drive_xls_import() -> None:
                    dialog = next(
                        (
                            widget
                            for widget in QApplication.topLevelWidgets()
                            if isinstance(widget, MaterialImportDialog)
                            and widget.isVisible()
                        ),
                        None,
                    )
                    if dialog is None:
                        active = QApplication.activeModalWidget()
                        if active is not None:
                            active.reject()
                        xls_state["error"] = "the import dialog did not open"
                        return
                    try:
                        dialog.load_file(xls_path)
                        table = dialog._table
                        xls_state["path"] = dialog.path_edit.text()
                        xls_state["rows"] = len(table.rows) if table is not None else 0
                        xls_state["name_mapped"] = (
                            dialog.current_mapping().get(0) == "name"
                        )
                        dialog.import_btn.click()
                        xls_state["summary"] = dialog.result_summary
                    except BaseException as exc:  # noqa: BLE001 - report the failure
                        xls_state["error"] = f"{type(exc).__name__}: {exc}"
                    finally:
                        if dialog.isVisible():
                            dialog.reject()

                QTimer.singleShot(0, drive_xls_import)
                xls_action.trigger()
                app.processEvents()
                if xls_state.get("error"):
                    raise RuntimeError(xls_state["error"])
                if (
                    xls_state.get("rows") != 3
                    or Path(xls_state.get("path", "")).name != "materials_excel.xls"
                    or not xls_state.get("name_mapped")
                    or not str(xls_state.get("summary", "")).startswith(
                        "Created 1 material(s)"
                    )
                ):
                    raise RuntimeError(f"the .xls import result is wrong: {xls_state}")
                xls_material = get_material_by_name(window_conn, "Test Frit")
                if (
                    xls_material is None
                    or xls_material.oxide_analysis.get("SiO2") != 52.3
                    or xls_material.oxide_analysis.get("Al2O3") != 8.1
                    or xls_material.loi != 1.2
                ):
                    raise RuntimeError(
                        f"the .xls import did not add Test Frit correctly: {xls_material}"
                    )
                undo_labels = [point.label for point in list_undo_points(window_conn)]
                if "Import materials — materials_excel.xls" not in undo_labels:
                    raise RuntimeError("the .xls import left no undo point")

                from core.test_records import (
                    COE_UNIT,
                    get_record,
                    measured_coe_conversion_note,
                    measured_coe_in_app_unit,
                )
                from ui.test_records_dialog import TestRecordFormDialog

                def require_conversion_note(label, what: str) -> None:
                    text = label.text()
                    if (
                        label.isHidden()
                        or f"500 {COE_UNIT}" not in text
                        or "converted value" not in text
                    ):
                        raise RuntimeError(
                            f"the {what} ppm/°C conversion note is wrong: {text!r}"
                        )

                if window.current_recipe_id is None:
                    raise RuntimeError(
                        "the saved smoke recipe has no id for the COE record"
                    )
                coe_form = TestRecordFormDialog(window_conn, window.current_recipe_id)
                try:
                    coe_type = coe_form.type_combo.findData("measured_coe")
                    if coe_type < 0:
                        raise RuntimeError("the test form has no Measured COE type")
                    coe_form.type_combo.setCurrentIndex(coe_type)
                    coe_form.value_edit.setText("50")
                    coe_form.unit_edit.setText("ppm/°C")
                    app.processEvents()
                    require_conversion_note(coe_form.conversion_label, "measured COE")
                    coe_form._on_accept()
                    saved_coe = coe_form.saved_record
                finally:
                    coe_form.close()
                    coe_form.deleteLater()
                if saved_coe is None:
                    raise RuntimeError("saving the measured COE record failed")
                saved_coe = get_record(window_conn, saved_coe.id)
                converted_coe = (
                    measured_coe_in_app_unit(saved_coe)
                    if saved_coe is not None
                    else None
                )
                coe_note = (
                    measured_coe_conversion_note(saved_coe)
                    if saved_coe is not None
                    else ""
                )
                if (
                    saved_coe is None
                    or saved_coe.value != 50.0
                    or saved_coe.unit != "ppm/°C"
                    or converted_coe != 500.0
                    or f"converted from 50 ppm/°C to 500 {COE_UNIT}" not in coe_note
                ):
                    raise RuntimeError(
                        "the measured COE ppm/°C conversion is wrong: "
                        f"{saved_coe!r} -> {converted_coe!r} ({coe_note!r})"
                    )

                from core.models import (
                    clay_body_coe_conversion_note,
                    clay_body_coe_in_app_unit,
                    get_clay_body,
                )
                from ui.clay_body_dialog import ClayBodyDialog

                body_dialog = ClayBodyDialog(window_conn)
                try:
                    body_dialog.name_edit.setText("Smoke PPM Body")
                    body_dialog.coe_enabled.setChecked(True)
                    body_dialog.coe_edit.setText("50")
                    body_dialog.coe_unit_edit.setText("ppm/°C")
                    app.processEvents()
                    require_conversion_note(body_dialog.coe_conversion_label, "clay body")
                    body_dialog._on_accept()
                    saved_body = body_dialog.saved_clay_body
                finally:
                    body_dialog.close()
                    body_dialog.deleteLater()
                if saved_body is None or saved_body.id is None:
                    raise RuntimeError("saving the clay body COE failed")
                saved_body = get_clay_body(window_conn, saved_body.id)
                body_converted_coe = (
                    clay_body_coe_in_app_unit(saved_body)
                    if saved_body is not None
                    else None
                )
                body_coe_note = (
                    clay_body_coe_conversion_note(saved_body)
                    if saved_body is not None
                    else ""
                )
                if (
                    saved_body is None
                    or saved_body.coe != 50.0
                    or saved_body.coe_unit != "ppm/°C"
                    or body_converted_coe != 500.0
                    or f"converted from 50 ppm/°C to 500 {COE_UNIT}" not in body_coe_note
                ):
                    raise RuntimeError(
                        "the clay body COE ppm/°C conversion is wrong: "
                        f"{saved_body!r} -> {body_converted_coe!r} ({body_coe_note!r})"
                    )
            finally:
                window.close()
                if window_conn is not None:
                    window_conn.close()
            app.processEvents()
        finally:
            conn.close()

        marker = (
            f"SMOKE OK schema={version} tabs={tab_count} dialogs=3 "
            "recipe=ok views=3 bundled=ok xls=ok coe=ok body=ok"
        )
        payload.update(
            {
                "ok": True,
                "marker": marker,
                "schema": version,
                "tabs": tab_count,
                "database": str(db_path),
                "tables_checked": list(REQUIRED_TABLES),
                "tabs_checked": list(REQUIRED_TABS),
                "dialogs_checked": ["Add Material", "Preferences", "Stock history"],
                "recipe_saved": "Smoke test recipe",
                "tabs_opened": opened,
                "bundled_import": {
                    "rows": bundled_state["rows"],
                    "name_mapped": bundled_state["name_mapped"],
                    "material_added": "Alberta Slip",
                    "stock_filled": bool(bundled_state.get("stock_filled")),
                    "stock_amount": bundled_state.get("stock_amount", ""),
                    "undo_point": True,
                },
                "xls_import": {
                    "file": Path(xls_state["path"]).name,
                    "rows": xls_state["rows"],
                    "name_mapped": xls_state["name_mapped"],
                    "material_added": "Test Frit",
                    "sio2": xls_material.oxide_analysis.get("SiO2"),
                    "summary": xls_state.get("summary", ""),
                    "undo_point": True,
                },
                "measured_coe": {
                    "entered": "50 ppm/°C",
                    "stored_value": saved_coe.value,
                    "stored_unit": saved_coe.unit,
                    "converted_value": converted_coe,
                    "converted_unit": COE_UNIT,
                    "conversion_note": coe_note,
                },
                "clay_body_coe": {
                    "name": "Smoke PPM Body",
                    "entered": "50 ppm/°C",
                    "stored_value": saved_body.coe,
                    "stored_unit": saved_body.coe_unit,
                    "converted_value": body_converted_coe,
                    "converted_unit": COE_UNIT,
                    "conversion_note": body_coe_note,
                },
            }
        )
        print(marker)
        _write_report(report_path, payload)
        return 0
    except BaseException as exc:  # noqa: BLE001 - the report must survive anything
        print(f"SMOKE FAILED: {exc}", file=sys.stderr)
        traceback.print_exc()
        payload["error"] = f"{type(exc).__name__}: {exc}"
        payload["traceback"] = traceback.format_exc()
        _write_report(report_path, payload)
        return 1
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


def main() -> int:
    smoke, report = _parse_args(sys.argv)
    if smoke:
        return smoke_test(report)

    if not DEFAULT_DB_PATH.exists():
        # First start: create the database and seed the starter materials, so
        # a new copy of the app opens ready to use without a console command.
        try:
            from core.seed import seed_materials

            conn = get_connection(DEFAULT_DB_PATH)
            try:
                seed_materials(conn)
            finally:
                conn.close()
        except Exception as exc:  # noqa: BLE001 - shown to the user below
            print(
                f"Could not create the database at {DEFAULT_DB_PATH}: {exc}\n"
                "Run `python init_db.py` to create and seed it."
            )
            return 1

    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication
    from ui.main_window import MainWindow

    app = QApplication(sys.argv)
    app.setApplicationName("Ceramic Glaze Analyzer")
    icon = _icon_path()
    if icon.is_file():
        app.setWindowIcon(QIcon(str(icon)))
    window = MainWindow()
    window.show()
    return app.exec()


def _resource_dir() -> Path:
    """The app folder: beside the source, or the packaged copy's data folder."""
    if getattr(sys, "frozen", False):
        bundled = getattr(sys, "_MEIPASS", None)
        return Path(bundled or Path(sys.executable).parent)
    return Path(__file__).resolve().parent


def _icon_path() -> Path:
    """The app icon: beside the source, or inside the packaged copy."""
    return _resource_dir() / "assets" / "icon.ico"


def _smoke_xls_path() -> Path:
    """The smoke test's small .xls file, in the source tree or packaged copy."""
    if getattr(sys, "frozen", False):
        return _resource_dir() / "smoke" / "materials_excel.xls"
    return _resource_dir() / "tests" / "fixtures" / "materials_excel.xls"


if __name__ == "__main__":
    sys.exit(main())

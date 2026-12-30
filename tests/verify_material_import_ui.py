"""
The bulk material importer as a user reaches it: Tools -> Import materials from
a file, with the real dialog, a chosen CSV, mapping corrections, add/update
modes, and the summary it leaves behind.

The reader/planner has its own suite (verify_material_import). What can go wrong
here is the path around it: the guessed mapping not being editable, Import
writing without the corrected mapping, the mode not being honoured, or a failed
import leaving a false undo point. Each case below triggers the Tools action on
a real MainWindow; only the dialog's blocking exec() is stubbed (it still calls
Qt's own), so the driver can press its buttons.

Run: python tests/verify_material_import_ui.py
"""

from __future__ import annotations

import os
import shutil
import sqlite3
import sys
import tempfile
import zipfile
from dataclasses import replace
from pathlib import Path

# Must be set before PySide6 is imported, or Qt tries to reach a display.
os.environ["QT_QPA_PLATFORM"] = "offscreen"

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtCore import QSettings, QTimer
from PySide6.QtWidgets import (
    QApplication,
    QMenu,
    QMessageBox as RealQMessageBox,
    QPushButton,
)

import ui.main_window as main_window_module
import ui.material_import_dialog as material_dialog_module
from core.database import init_db
from core.models import (
    get_inventory_item,
    get_material_by_name,
    list_inventory,
    remove_inventory_item,
    update_material,
    upsert_inventory,
)
from core.seed import seed_materials
from core.undo_journal import list_undo_points, restore_point
from ui.main_window import MainWindow
from ui.material_import_dialog import MaterialImportDialog
from ui.settings import AppSettings

passed: list[str] = []
failures: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> bool:
    if condition:
        passed.append(name)
        print(f"[PASS] {name}")
        return True
    failures.append(name)
    print(f"[FAIL] {name}" + (f" -- {detail}" if detail else ""))
    return False


def menu_action(window, text: str):
    for menu in window.findChildren(QMenu):
        for action in menu.actions():
            if action.text().replace("&", "") == text:
                return action
    return None


def dialog_button(dialog, prefix: str):
    return next(
        (
            button
            for button in dialog.findChildren(QPushButton)
            if button.text().startswith(prefix)
        ),
        None,
    )


def write_workbook(path: Path, sheets: list[tuple[str, list[list[object]]]]) -> None:
    """A minimal .xlsx with named worksheets: text as inline strings, numbers as values."""
    entries: list[str] = []
    rels: list[str] = []
    with zipfile.ZipFile(path, "w") as archive:
        for number, (name, rows) in enumerate(sheets, start=1):
            rows_xml = []
            for row_number, row in enumerate(rows, start=1):
                cells = []
                for column, value in enumerate(row):
                    ref = f"{chr(ord('A') + column)}{row_number}"
                    if isinstance(value, (int, float)):
                        cells.append(f'<c r="{ref}"><v>{value}</v></c>')
                    else:
                        text = str(value).replace("&", "&amp;").replace("<", "&lt;")
                        cells.append(
                            f'<c r="{ref}" t="inlineStr"><is><t>{text}</t></is></c>'
                        )
                rows_xml.append(f'<row r="{row_number}">{"".join(cells)}</row>')
            archive.writestr(
                f"xl/worksheets/sheet{number}.xml",
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                f"<sheetData>{''.join(rows_xml)}</sheetData></worksheet>",
            )
            entries.append(f'<sheet name="{name}" sheetId="{number}" r:id="rId{number}"/>')
            rels.append(
                f'<Relationship Id="rId{number}" '
                'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
                f'Target="worksheets/sheet{number}.xml"/>'
            )
        archive.writestr(
            "xl/workbook.xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            f"<sheets>{''.join(entries)}</sheets></workbook>",
        )
        archive.writestr(
            "xl/_rels/workbook.xml.rels",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            f"{''.join(rels)}</Relationships>",
        )


class FakeFileDialog:
    chosen = ("", "")
    last_filter = ""

    @classmethod
    def getOpenFileName(cls, *args, **kwargs):
        cls.last_filter = str(args[-1]) if args else str(kwargs.get("filter", ""))
        return cls.chosen


class BoxRecorder:
    """Records the questions/warnings the dialog would show modally."""

    StandardButton = RealQMessageBox.StandardButton
    questions: list[tuple[str, str]] = []
    answers: list = []
    warnings: list[tuple[str, str]] = []

    @classmethod
    def reset(cls, answers=None) -> None:
        cls.questions = []
        cls.answers = list(answers or [])
        cls.warnings = []

    @classmethod
    def question(cls, _parent, title, text, *_args, **_kwargs):
        cls.questions.append((title, text))
        return cls.answers.pop(0) if cls.answers else cls.StandardButton.Yes

    @classmethod
    def warning(cls, _parent, title, text, *_args, **_kwargs):
        cls.warnings.append((title, text))
        return cls.StandardButton.Ok

    @classmethod
    def information(cls, _parent, title, text, *_args, **_kwargs):
        return cls.StandardButton.Ok


class FakeMaterialEditDialog:
    """Records which material the import summary asked to edit."""

    opened: list[tuple[str, int | None]] = []
    save_fix = None

    def __init__(self, cache, existing_material=None, parent=None):
        self._cache = cache
        self.existing_material = existing_material
        self.created_material = None
        if existing_material is not None:
            FakeMaterialEditDialog.opened.append(
                (existing_material.name, existing_material.id)
            )

    def exec(self) -> int:
        if (
            self.existing_material is not None
            and FakeMaterialEditDialog.save_fix is not None
        ):
            FakeMaterialEditDialog.save_fix(self._cache, self.existing_material)
            self.created_material = self._cache.by_id(self.existing_material.id)
        return 0


class RecordedMaterialDialog(MaterialImportDialog):
    """The real dialog; exec() runs Qt's own after queuing the requested drive."""

    instances: list["RecordedMaterialDialog"] = []
    driver = None

    def __init__(self, cache, parent=None, fill_stock=False, undo_label="Import materials"):
        super().__init__(cache, parent, fill_stock=fill_stock, undo_label=undo_label)
        self.guessed_mapping: dict[int, str] | None = None
        self.import_was_enabled = False
        self.fill_stock_requested = fill_stock
        self.undo_label_requested = undo_label
        RecordedMaterialDialog.instances.append(self)

    def exec(self) -> int:
        def drive() -> None:
            try:
                RecordedMaterialDialog.driver(self)
            finally:
                if self.isVisible():
                    self.reject()

        QTimer.singleShot(0, drive)
        return super().exec()


def main() -> int:
    workdir = Path(tempfile.mkdtemp(prefix="glaze_material_import_ui_"))
    app = QApplication.instance() or QApplication([])
    db_path = workdir / "glaze_analyzer.db"
    conn = init_db(db_path)
    seed_materials(conn)
    conn.close()

    good_csv = workdir / "good.csv"
    good_csv.write_text(
        "Material,SiO2,Al2O3,LOI\n"
        "Test Frit A,50,10,3\n"
        "Test Frit B,45,15,\n"
        "Broken Frit,not-a-number,5,0\n",
        encoding="utf-8",
    )
    balanced_csv = workdir / "balanced.csv"
    balanced_csv.write_text(
        "Material,SiO2,LOI\nBalanced Frit,90,10\n", encoding="utf-8"
    )
    reordered_csv = workdir / "reordered.csv"
    reordered_csv.write_text(
        "Material,LOI,Al2O3,SiO2\nOrder Frit,2,10,88\n", encoding="utf-8"
    )
    no_oxides_csv = workdir / "no-oxides.csv"
    no_oxides_csv.write_text(
        "Material,SiO2,Al2O3\nNo Oxides Frit,,\nLow Frit,50,10\n",
        encoding="utf-8",
    )
    fix_warning_csv = workdir / "fix-warning.csv"
    fix_warning_csv.write_text(
        "Material,SiO2\nFix Frit A,50\nFix Frit B,50\n",
        encoding="utf-8",
    )
    leave_out_csv = workdir / "leave-out.csv"
    leave_out_csv.write_text(
        "Material,SiO2,LOI\nOption No Analysis Frit,,\n"
        "Option Off Total Frit,50,10\nOption Good Frit,90,10\n",
        encoding="utf-8",
    )
    update_leave_out_csv = workdir / "update-leave-out.csv"
    update_leave_out_csv.write_text(
        "Material,SiO2,LOI\nOption Good Frit,50,0\nTest Frit B,100,0\n",
        encoding="utf-8",
    )
    all_warned_csv = workdir / "all-warned.csv"
    all_warned_csv.write_text(
        "Material,SiO2\nOption Only Warned Frit,50\n", encoding="utf-8"
    )
    reuse_a_csv = workdir / "reuse-a.csv"
    reuse_a_csv.write_text("Material,SiO2\nReuse Import One,100\n", encoding="utf-8")
    reuse_b_csv = workdir / "reuse-b.csv"
    reuse_b_csv.write_text("Material,SiO2\nReuse Import Two,100\n", encoding="utf-8")
    per_press_a_csv = workdir / "per-press-a.csv"
    per_press_a_csv.write_text("Material,SiO2\nPer Press One,100\n", encoding="utf-8")
    per_press_b_csv = workdir / "per-press-b.csv"
    per_press_b_csv.write_text("Material,SiO2\nPer Press Two,100\n", encoding="utf-8")
    multi_bad_csv = workdir / "multi-bad.csv"
    multi_bad_csv.write_text(
        "Material,SiO2,Al2O3\nBad Frit,x,y\nGood Frit,90,10\n", encoding="utf-8"
    )
    update_csv = workdir / "update.csv"
    update_csv.write_text(
        "Material,SiO2,Al2O3,LOI\nTest Frit A,60,10,3\n", encoding="utf-8"
    )
    update_no_csv = workdir / "update-no.csv"
    update_no_csv.write_text(
        "Material,SiO2,Al2O3,LOI\nAlberta Slip,,,\n", encoding="utf-8"
    )
    update_blank_csv = workdir / "update-blank.csv"
    update_blank_csv.write_text(
        "Material,SiO2,Al2O3,LOI\nTest Frit A,,,\n", encoding="utf-8"
    )
    update_partial_csv = workdir / "update-partial.csv"
    update_partial_csv.write_text(
        "Material,SiO2,Al2O3,LOI\nTest Frit A,100,,\n", encoding="utf-8"
    )
    many_updates_names = [
        "Alberta Slip",
        "Nephyline Syenite",
        "Whiting (Calcium Carbonate)",
        "EPK (Kaolin)",
        "Custer Feldspar Potash",
        "Ball Clay OM #4",
        "New Zealand Kaolin",
        "Fusion FZ-16 Frit",
        "Ravenscrag Slip",
        "Hazelnut Brown colorant 6126",
        "Turquoise colorant 6364",
        "Dark Teal Blue colorant 6371",
        "Dark Turquoise colorant 6374",
        "Best Black",
    ]
    many_updates_csv = workdir / "many-updates.csv"
    many_updates_csv.write_text(
        "Material,SiO2\n"
        + "".join(f"{name},100\n" for name in many_updates_names),
        encoding="utf-8",
    )
    many_update_warnings_csv = workdir / "many-update-warnings.csv"
    many_update_warnings_csv.write_text(
        "Material,SiO2\n"
        + "".join(f"{name},10\n" for name in many_updates_names),
        encoding="utf-8",
    )
    new_csv = workdir / "new.csv"
    new_csv.write_text(
        "Material,SiO2,Al2O3,LOI\nTest Frit C,40,5,1\n", encoding="utf-8"
    )
    nothing_csv = workdir / "nothing.csv"
    nothing_csv.write_text(
        "Material,SiO2\nBroken,not-a-number\n", encoding="utf-8"
    )
    nothing_multi_csv = workdir / "nothing-multi.csv"
    nothing_multi_csv.write_text(
        "Material,SiO2,Al2O3\nBroken,x,y\n", encoding="utf-8"
    )
    large_csv = workdir / "large.csv"
    large_csv.write_text(
        "Material,SiO2\n"
        + "".join(f"Preview Frit {index:03d},50\n" for index in range(1, 121)),
        encoding="utf-8",
    )
    many_warnings_csv = workdir / "many-warnings.csv"
    many_warnings_csv.write_text(
        "Material,SiO2\n"
        + "".join(f"Warn Frit {index:02d},50\n" for index in range(1, 21)),
        encoding="utf-8",
    )
    many_issues_csv = workdir / "many-issues.csv"
    many_issues_csv.write_text(
        "Material,SiO2\nTest Frit D,40\n"
        + "".join(f"Bad {index},x\n" for index in range(1, 14)),
        encoding="utf-8",
    )
    book = workdir / "book.xlsx"
    write_workbook(
        book,
        [
            ("Notes", [["Material", "SiO2"], ["Old Frit", 10]]),
            ("Oxides", [["EPK Kaolin", 55], ["Silica", 90]]),
        ],
    )

    window = MainWindow(
        db_path,
        settings=AppSettings(
            QSettings(str(workdir / "settings.ini"), QSettings.Format.IniFormat)
        ),
    )
    window.editor.mark_clean()
    original_dialog = main_window_module.MaterialImportDialog
    original_boxes = material_dialog_module.QMessageBox
    original_file_dialog = material_dialog_module.QFileDialog
    original_apply = material_dialog_module.apply_plan
    original_report = material_dialog_module.report_write_failure
    original_add_dialog = material_dialog_module.AddMaterialDialog
    write_failures: list[tuple[str, str]] = []

    def report_failure(_parent, title, exc, **_kwargs):
        write_failures.append((title, str(exc)))

    main_window_module.MaterialImportDialog = RecordedMaterialDialog
    material_dialog_module.QMessageBox = BoxRecorder
    material_dialog_module.QFileDialog = FakeFileDialog
    material_dialog_module.report_write_failure = report_failure
    material_dialog_module.AddMaterialDialog = FakeMaterialEditDialog

    def load(dialog, path: Path) -> None:
        FakeFileDialog.chosen = (str(path), "")
        browse = dialog_button(dialog, "Choose file")
        browse.click()

    try:
        print("== the bundled material list opens the importer ==")
        bundled_action = menu_action(window, "Import the bundled material list\u2026")
        check(
            "the Tools menu offers the bundled material list action",
            bundled_action is not None,
            str([a.text() for menu in window.findChildren(QMenu) for a in menu.actions()]),
        )
        if bundled_action is not None:
            bentonite_before = get_material_by_name(window.conn, "Bentonite")
            if bentonite_before is not None:
                upsert_inventory(window.conn, bentonite_before.id, 2.0, "lb")

            def bundled_driver(dialog):
                dialog.bundled_rows = len(dialog._table.rows) if dialog._table is not None else 0
                dialog.bundled_path = dialog.path_edit.text()
                dialog.bundled_mapping = dialog.current_mapping().get(0)
                dialog.bundled_stock_mapping = dialog.current_mapping().get(1)
                dialog.bundled_preview = dialog.plan_label.text()
                dialog.bundled_names = dialog.plan_names_label.text()
                dialog.bundled_names_shown = not dialog.plan_names_scroll.isHidden()
                dialog.stock_choice_offered = any(
                    combo.findData("stock") >= 0
                    for combo in dialog._mapping_combos.values()
                )
                dialog.bundled_leave_out_hidden = (
                    dialog.leave_out_warnings_check.isHidden()
                )
                dialog.leave_out_warnings_check.setChecked(True)
                dialog.bundled_preview_forced = dialog.plan_label.text()
                dialog.import_btn.click()
                app.processEvents()
                dialog.bundled_summary_height = dialog.summary_scroll.height()
                dialog.bundled_summary_scroll_max = (
                    dialog.summary_scroll.verticalScrollBar().maximum()
                )

            BoxRecorder.reset()
            RecordedMaterialDialog.driver = bundled_driver
            window.editor.mark_clean()
            bundled_action.trigger()
            imported = RecordedMaterialDialog.instances[-1]
            check(
                "the bundled file is loaded into the preview without a file picker",
                getattr(imported, "bundled_rows", 0) >= 30
                and Path(str(getattr(imported, "bundled_path", ""))).name == "Ceramic_materials.xlsx"
                and getattr(imported, "bundled_mapping", None) == "name",
                f"rows={getattr(imported, 'bundled_rows', 0)} "
                f"path={getattr(imported, 'bundled_path', '')} "
                f"mapping={getattr(imported, 'bundled_mapping', None)}",
            )
            check(
                "the bundled import maps Amount to stock and says so in the preview",
                getattr(imported, "fill_stock_requested", False) is True
                and getattr(imported, "bundled_stock_mapping", None) == "stock"
                and getattr(imported, "stock_choice_offered", False) is True
                and "Stock fills 31 row(s) where no stock is tracked."
                in getattr(imported, "bundled_preview", ""),
                f"fill={getattr(imported, 'fill_stock_requested', None)} "
                f"mapping={getattr(imported, 'bundled_stock_mapping', None)} "
                f"preview={getattr(imported, 'bundled_preview', '')!r}",
            )
            bundled_names = getattr(imported, "bundled_names", "")
            check(
                "the bundled preview lists names to create and skip",
                "Will create: " in bundled_names
                and "Alberta Slip" in bundled_names.split("Will skip:")[0]
                and "Will skip: " in bundled_names
                and "Bentonite" in bundled_names.split("Will skip:")[1]
                and "Alberta Slip" not in bundled_names.split("Will skip:")[1]
                and getattr(imported, "bundled_names_shown", False) is True,
                bundled_names,
            )
            check(
                "the bundled preview flags rows with no oxide analysis separately",
                "No oxide analysis: Alberta Slip" in bundled_names
                and "No oxide analysis: EPK (Kaolin)" in bundled_names
                and "Check oxide total: Alberta Slip" not in bundled_names,
                bundled_names,
            )
            check(
                "the bundled preview shows parsed totals for written rows only",
                "Parsed: Alberta Slip -- no oxides (0 oxide(s), total 0%)"
                in bundled_names
                and "Parsed: Bentonite" not in bundled_names,
                bundled_names,
            )
            check(
                "the leave-out option does not affect bundled stock-only rows",
                getattr(imported, "bundled_leave_out_hidden", False)
                and "will be left out"
                not in getattr(imported, "bundled_preview_forced", "")
                and "Left out" not in imported.summary_label.text(),
                f"hidden={getattr(imported, 'bundled_leave_out_hidden', None)} "
                f"preview={getattr(imported, 'bundled_preview_forced', '')!r} "
                f"summary={imported.summary_label.text()!r}",
            )
            check(
                "pressing Import adds a material from the bundled list",
                get_material_by_name(window.conn, "Alberta Slip") is not None,
                str(imported.result_summary),
            )
            check(
                "the bundled success summary scrolls inside a capped box",
                "No oxide analysis: Alberta Slip" in imported.summary_label.text()
                and getattr(imported, "bundled_summary_height", 999) <= 180
                and getattr(imported, "bundled_summary_scroll_max", 0) > 0,
                f"height={getattr(imported, 'bundled_summary_height', None)} "
                f"max={getattr(imported, 'bundled_summary_scroll_max', None)}",
            )
            alberta = get_material_by_name(window.conn, "Alberta Slip")
            cmc = get_material_by_name(window.conn, "CMC (Gum Solution)")
            alberta_stock = get_inventory_item(window.conn, alberta.id) if alberta else None
            cmc_stock = get_inventory_item(window.conn, cmc.id) if cmc else None
            check(
                "the bundled import fills stock from the Amount column",
                alberta_stock is not None
                and alberta_stock.quantity == 10.0
                and alberta_stock.unit == "lb"
                and cmc_stock is not None
                and cmc_stock.quantity == 16.0
                and cmc_stock.unit == "oz",
                f"Alberta={alberta_stock}, CMC={cmc_stock}",
            )
            bentonite_after = get_inventory_item(window.conn, bentonite_before.id) if bentonite_before else None
            check(
                "the bundled import keeps stock that was already tracked",
                bentonite_after is not None and bentonite_after.quantity == 2.0,
                str(bentonite_after),
            )
            check(
                "the bundled import summary reports the stock filled",
                "Filled stock for" in imported.summary_label.text(),
                imported.summary_label.text(),
            )
            point_labels = [point.label for point in list_undo_points(window.conn)]
            check(
                "the bundled import is one undoable bulk change",
                "Import bundled materials — Ceramic_materials.xlsx" in point_labels,
                str(point_labels),
            )
            check(
                "the bundled import passes its undo label to the dialog",
                getattr(imported, "undo_label_requested", None)
                == "Import bundled materials",
                str(getattr(imported, "undo_label_requested", None)),
            )

        print("== the menu action opens the importer ==")
        action = menu_action(window, "Import materials from a file\u2026")
        check(
            "the Tools menu offers the material import action",
            action is not None,
            str([a.text() for menu in window.findChildren(QMenu) for a in menu.actions()]),
        )

        if action is not None:

            def run(driver, answers=None):
                BoxRecorder.reset(answers)
                FakeMaterialEditDialog.opened.clear()
                FakeMaterialEditDialog.save_fix = None
                RecordedMaterialDialog.driver = driver
                window.editor.mark_clean()
                action.trigger()
                return RecordedMaterialDialog.instances[-1]

            print("== choosing a file and correcting its mapping ==")

            def success(dialog):
                load(dialog, good_csv)
                dialog.guessed_mapping = dialog.current_mapping()
                dialog.preview_text = dialog.plan_label.text()
                dialog.preview_names = dialog.plan_names_label.text()
                name_combo = dialog._mapping_combos[0]
                name_combo.setCurrentIndex(name_combo.findData("ignore"))
                dialog.preview_without_name = dialog.plan_label.text()
                dialog.names_without_name_text = dialog.plan_names_label.text()
                name_combo.setCurrentIndex(name_combo.findData("name"))
                combo = dialog._mapping_combos[2]  # Al2O3
                combo.setCurrentIndex(combo.findData("ignore"))
                dialog.import_was_enabled = dialog.import_btn.isEnabled()
                dialog.import_btn.click()
                dialog.preview_hidden_after_import = dialog.plan_label.isHidden()
                dialog.names_hidden_after_import = (
                    dialog.plan_names_scroll.isHidden()
                    and not dialog.plan_names_label.isVisible()
                )
                dialog.fix_button_names = [
                    button.text() for button in dialog.summary_warning_buttons
                ]
                dialog.fix_heading_shown = not dialog.summary_fix_label.isHidden()
                if dialog.summary_warning_buttons:
                    dialog.summary_warning_buttons[0].click()

            dialog = run(success)
            check(
                "the chosen file fills the path, preview and mapping rows",
                dialog.path_edit.text() == str(good_csv)
                and dialog.preview_table.rowCount() == 3
                and dialog.preview_table.columnCount() == 4
                and len(dialog._mapping_combos) == 4
                and dialog.fill_stock_requested is False
                and all(
                    combo.findData("stock") < 0
                    for combo in dialog._mapping_combos.values()
                )
                and dialog.guessed_mapping
                == {0: "name", 1: "SiO2", 2: "Al2O3", 3: "loi"},
                f"path={dialog.path_edit.text()!r} "
                f"rows={dialog.preview_table.rowCount()} "
                f"guessed={dialog.guessed_mapping}",
            )
            check(
                "the preview shows the file's own header text",
                [
                    dialog.preview_table.horizontalHeaderItem(index).text()
                    for index in range(4)
                ]
                == ["Material", "SiO2", "Al2O3", "LOI"],
                str(
                    [
                        dialog.preview_table.horizontalHeaderItem(index).text()
                        for index in range(4)
                    ]
                ),
            )
            check(
                "a chosen file enables Import",
                dialog.import_was_enabled,
                str(dialog.import_was_enabled),
            )
            check(
                "loading a file previews what Import would create, update and skip",
                dialog.preview_text
                == "Preview: 2 to create, 0 to update, 0 to skip. "
                "1 row(s) cannot be read and will be left out.",
                dialog.preview_text,
            )
            check(
                "changing the mapping refreshes the preview",
                dialog.preview_without_name
                == "Preview: nothing can be read with this mapping."
                and "No column is mapped to Name" in dialog.names_without_name_text,
                f"{dialog.preview_without_name!r} / {dialog.names_without_name_text!r}",
            )
            check(
                "the preview is hidden once the import has run",
                dialog.preview_hidden_after_import,
                str(dialog.preview_hidden_after_import),
            )
            check(
                "the preview flags the unreadable row before Import",
                "Row 4 cannot be read: Broken Frit -- SiO2 is not a number: "
                "'not-a-number'" in dialog.preview_names,
                dialog.preview_names,
            )
            check(
                "the preview flags off-total analyses and names what it will create",
                "Check oxide total: Test Frit A (63%; should be about 100%)"
                in dialog.preview_names
                and "Check oxide total: Test Frit B (60%; should be about 100%)"
                in dialog.preview_names
                and "Will create: Test Frit A, Test Frit B" in dialog.preview_names,
                dialog.preview_names,
            )
            check(
                "the preview shows parsed oxide values, counts and totals for written rows",
                "Parsed: Test Frit A -- SiO2 50%, Al2O3 10%, LOI 3% "
                "(2 oxide(s), total 63%)" in dialog.preview_names
                and "Parsed: Test Frit B -- SiO2 45%, Al2O3 15% "
                "(2 oxide(s), total 60%)" in dialog.preview_names
                and "Parsed: Broken Frit" not in dialog.preview_names,
                dialog.preview_names,
            )
            check(
                "the success summary lists warned materials as editor buttons",
                dialog.fix_button_names == ["Test Frit A", "Test Frit B"]
                and dialog.fix_heading_shown,
                f"buttons={dialog.fix_button_names!r} "
                f"heading={dialog.fix_heading_shown}",
            )
            frit_a_saved = get_material_by_name(window.conn, "Test Frit A")
            check(
                "clicking a warned material opens its editor",
                FakeMaterialEditDialog.opened
                == [
                    (
                        "Test Frit A",
                        frit_a_saved.id if frit_a_saved is not None else None,
                    )
                ],
                str(FakeMaterialEditDialog.opened),
            )
            check(
                "the names list hides with the preview",
                dialog.names_hidden_after_import,
                str(dialog.names_hidden_after_import),
            )
            summary = dialog.summary_label.text()
            check(
                "the success summary repeats off-total warnings for written rows",
                "Check these imported materials:\n"
                "Check oxide total: Test Frit A (53%; should be about 100%)\n"
                "Check oxide total: Test Frit B (45%; should be about 100%)" in summary
                and "No oxide analysis:" not in summary,
                summary,
            )
            check(
                "importing creates the readable rows and explains the bad one",
                summary.startswith(
                    "Created 2 material(s), updated 0, skipped 0"
                )
                and "Broken Frit" in summary
                and "is not a number" in summary
                and dialog.result_summary
                == "Created 2 material(s), updated 0, skipped 0 that already existed.",
                summary,
            )
            check(
                "the import finishes by disabling Import and the mode",
                not dialog.import_btn.isEnabled()
                and not dialog.mode_combo.isEnabled(),
                f"import={dialog.import_btn.isEnabled()} "
                f"mode={dialog.mode_combo.isEnabled()}",
            )
            frit_a = get_material_by_name(window.conn, "Test Frit A")
            check(
                "the corrected mapping is what gets written",
                frit_a is not None
                and frit_a.oxide_analysis.get("SiO2") == 50.0
                and "Al2O3" not in frit_a.oxide_analysis
                and frit_a.loi == 3.0,
                str(frit_a.oxide_analysis if frit_a else None),
            )
            check(
                "the window reports the summary and leaves an undo point named with the file",
                window.statusBar().currentMessage() == dialog.result_summary
                and any(
                    material.name == "Test Frit A"
                    for material in window.cache.materials
                )
                and any(
                    point.label == f"Import materials — {good_csv.name}"
                    for point in list_undo_points(window.conn)
                ),
                f"status={window.statusBar().currentMessage()!r}",
            )
            undo_after_success = len(list_undo_points(window.conn))

            print("== choosing another file ==")

            def reload(dialog):
                load(dialog, good_csv)
                load(dialog, new_csv)

            dialog = run(reload)
            check(
                "a second file replaces the preview and the mapping rows",
                dialog.path_edit.text() == str(new_csv)
                and dialog.preview_table.rowCount() == 1
                and dialog.preview_table.columnCount() == 4
                and len(dialog._mapping_combos) == 4
                and dialog.current_mapping()
                == {0: "name", 1: "SiO2", 2: "Al2O3", 3: "loi"}
                and dialog.import_btn.isEnabled(),
                f"path={dialog.path_edit.text()!r} "
                f"rows={dialog.preview_table.rowCount()} "
                f"mapping={len(dialog._mapping_combos)}",
            )

            print("== a workbook with more than one worksheet ==")

            def workbook(dialog):
                dialog.load_file(book)
                dialog.book_sheets = dialog.sheet_combo.count()
                dialog.book_picker_shown = not dialog._sheet_row.isHidden()
                dialog.book_sheet = dialog.sheet_combo.currentText()
                dialog.book_rows = dialog.preview_table.rowCount()
                dialog.sheet_combo.setCurrentText("Oxides")
                dialog.book_other_rows = dialog.preview_table.rowCount()
                dialog.book_other_mapping = dialog.current_mapping()
                dialog.book_path = dialog.path_edit.text()
                dialog.book_import_enabled = dialog.import_btn.isEnabled()

                def fail_read(_path, sheet=None):
                    raise ValueError("sheet is damaged")

                original_read = material_dialog_module.read_table
                dialog.sheet_combo.addItem("Broken sheet")
                material_dialog_module.read_table = fail_read
                try:
                    dialog.sheet_combo.setCurrentText("Broken sheet")
                finally:
                    material_dialog_module.read_table = original_read
                dialog.book_failed_sheet = dialog.sheet_combo.currentText()
                dialog.book_failed_rows = dialog.preview_table.rowCount()
                load(dialog, good_csv)
                dialog.book_csv_picker_hidden = dialog._sheet_row.isHidden()

            dialog = run(workbook)
            check(
                "the worksheet picker lists the sheets and starts on the read sheet",
                dialog.book_sheets == 2
                and dialog.book_picker_shown
                and dialog.book_sheet == "Notes"
                and dialog.book_rows == 1,
                f"sheets={dialog.book_sheets} shown={dialog.book_picker_shown} "
                f"current={dialog.book_sheet} rows={dialog.book_rows}",
            )
            check(
                "choosing another worksheet re-reads the preview",
                dialog.book_other_rows == 2
                and dialog.book_path == str(book)
                and dialog.book_import_enabled,
                f"rows={dialog.book_other_rows} path={dialog.book_path!r}",
            )
            check(
                "the switched sheet guesses Name from its text column",
                dialog.book_other_mapping == {0: "name", 1: "ignore"},
                str(dialog.book_other_mapping),
            )
            check(
                "a worksheet read failure restores the previous sheet in the picker",
                dialog.book_failed_sheet == "Oxides" and dialog.book_failed_rows == 2,
                f"sheet={dialog.book_failed_sheet!r} rows={dialog.book_failed_rows}",
            )
            check(
                "a CSV file keeps the worksheet picker hidden",
                dialog.book_csv_picker_hidden,
                str(dialog.book_csv_picker_hidden),
            )

            print("== a balanced analysis is not flagged ==")

            def balanced_preview(dialog):
                load(dialog, balanced_csv)
                dialog.balanced_names = dialog.plan_names_label.text()

            dialog = run(balanced_preview)
            check(
                "a balanced analysis is not flagged as off-total",
                dialog.balanced_names
                == "Parsed: Balanced Frit -- SiO2 90%, LOI 10% "
                "(1 oxide(s), total 100%)\n"
                "Will create: Balanced Frit",
                dialog.balanced_names,
            )

            print("== reordered oxide columns keep their parsed values ==")

            def reordered_preview(dialog):
                load(dialog, reordered_csv)
                dialog.reordered_names = dialog.plan_names_label.text()

            dialog = run(reordered_preview)
            check(
                "the preview lists oxide values under the mapped oxide names",
                dialog.reordered_names
                == "Parsed: Order Frit -- SiO2 88%, Al2O3 10%, LOI 2% "
                "(2 oxide(s), total 100%)\n"
                "Will create: Order Frit",
                dialog.reordered_names,
            )

            print("== a row with no oxide analysis is flagged separately ==")

            def no_oxides_preview(dialog):
                load(dialog, no_oxides_csv)
                dialog.no_oxides_preview = dialog.plan_label.text()
                dialog.no_oxides_names = dialog.plan_names_label.text()

            dialog = run(no_oxides_preview)
            check(
                "a row with no oxide analysis is flagged separately from off-total rows",
                dialog.no_oxides_preview
                == "Preview: 2 to create, 0 to update, 0 to skip."
                and dialog.no_oxides_names
                == "Parsed: No Oxides Frit -- no oxides (0 oxide(s), total 0%)\n"
                "Parsed: Low Frit -- SiO2 50%, Al2O3 10% (2 oxide(s), total 60%)\n"
                "No oxide analysis: No Oxides Frit\n"
                "Check oxide total: Low Frit (60%; should be about 100%)\n"
                "Will create: No Oxides Frit, Low Frit",
                f"preview={dialog.no_oxides_preview!r} "
                f"names={dialog.no_oxides_names!r}",
            )

            print("== a row with two bad oxide cells is one flagged row ==")

            def multi_bad_preview(dialog):
                load(dialog, multi_bad_csv)
                dialog.multi_preview = dialog.plan_label.text()
                dialog.multi_names = dialog.plan_names_label.text()

            dialog = run(multi_bad_preview)
            check(
                "a row with two bad oxide cells is flagged once with both problems",
                dialog.multi_preview
                == "Preview: 1 to create, 0 to update, 0 to skip. "
                "1 row(s) cannot be read and will be left out."
                and dialog.multi_names.count("cannot be read") == 1
                and "Row 2 cannot be read: Bad Frit -- SiO2 is not a number: 'x'; "
                "Al2O3 is not a number: 'y'" in dialog.multi_names
                and dialog.multi_names.endswith("Will create: Good Frit"),
                f"preview={dialog.multi_preview!r} names={dialog.multi_names!r}",
            )

            print("== a long names list scrolls instead of clipping ==")

            def large_preview(dialog):
                load(dialog, large_csv)
                bar = dialog.plan_names_scroll.verticalScrollBar()
                dialog.large_names_text = dialog.plan_names_label.text()
                dialog.large_scroll_max = bar.maximum()
                dialog.large_scroll_height = dialog.plan_names_scroll.height()
                dialog.large_label_height = dialog.plan_names_label.height()
                dialog.large_viewport_height = dialog.plan_names_scroll.viewport().height()
                bar.setValue(bar.maximum())
                app.processEvents()
                dialog.large_scroll_value = bar.value()

            dialog = run(large_preview)
            check(
                "a long names list scrolls instead of clipping",
                "Preview Frit 001" in dialog.large_names_text
                and "Preview Frit 120" in dialog.large_names_text
                and dialog.large_scroll_max > 0
                and dialog.large_scroll_height <= 150
                and dialog.large_label_height > dialog.large_viewport_height
                and dialog.large_scroll_value == dialog.large_scroll_max,
                f"max={dialog.large_scroll_max} value={dialog.large_scroll_value} "
                f"scroll={dialog.large_scroll_height} label={dialog.large_label_height} "
                f"viewport={dialog.large_viewport_height}",
            )

            print("== add mode with every name already present ==")
            status_before = window.statusBar().currentMessage()

            def all_existing(dialog):
                load(dialog, good_csv)
                dialog.preview_all_existing = dialog.plan_label.text()
                dialog.preview_all_names = dialog.plan_names_label.text()
                dialog.import_btn.click()

            dialog = run(all_existing)
            check(
                "add mode with nothing new says so instead of importing",
                dialog.summary_label.text().startswith("Nothing to do:")
                and "Update existing" in dialog.summary_label.text()
                and dialog.result_summary == "",
                dialog.summary_label.text(),
            )
            check(
                "the preview counts the names that will be skipped",
                dialog.preview_all_existing
                == "Preview: 0 to create, 0 to update, 2 to skip. "
                "1 row(s) cannot be read and will be left out. "
                "Skipped rows are not checked for analysis warnings.",
                dialog.preview_all_existing,
            )
            check(
                "the preview lists the names it will skip without flagging their totals",
                dialog.preview_all_names.endswith("Will skip: Test Frit A, Test Frit B")
                and "Row 4 cannot be read: Broken Frit" in dialog.preview_all_names
                and "Check oxide total" not in dialog.preview_all_names,
                dialog.preview_all_names,
            )
            check(
                "a no-op import is not reported or journalled",
                window.statusBar().currentMessage() == status_before
                and len(list_undo_points(window.conn)) == undo_after_success,
                f"status={window.statusBar().currentMessage()!r}",
            )

            print("== update mode ==")

            def update(dialog):
                load(dialog, update_csv)
                dialog.preview_add_mode = dialog.plan_label.text()
                dialog.preview_add_names = dialog.plan_names_label.text()
                dialog.mode_combo.setCurrentIndex(
                    dialog.mode_combo.findData("update")
                )
                dialog.preview_update_mode = dialog.plan_label.text()
                dialog.preview_update_names = dialog.plan_names_label.text()
                dialog.import_btn.click()

            dialog = run(update)
            frit_a = get_material_by_name(window.conn, "Test Frit A")
            check(
                "update mode asks before replacing an analysis",
                len(BoxRecorder.questions) == 1
                and BoxRecorder.questions[0][0] == "Update existing materials?",
                str(BoxRecorder.questions),
            )
            check(
                "the update confirmation lists off-total warnings and names",
                len(BoxRecorder.questions) == 1
                and "Check these rows before you continue:\n"
                "Check oxide total: Test Frit A (73%; should be about 100%)\n\n"
                "Continue?" in BoxRecorder.questions[0][1],
                str(BoxRecorder.questions),
            )
            check(
                "the update confirmation lists old and new values for updated rows",
                len(BoxRecorder.questions) == 1
                and "Old and new values:\nTest Frit A:\n"
                "  Al2O3: \u2014 -> 10.0\n"
                "  SiO2: 50.0 -> 60.0\n\n" in BoxRecorder.questions[0][1],
                str(BoxRecorder.questions),
            )
            check(
                "the preview follows the add or update mode before Import",
                dialog.preview_add_mode
                == "Preview: 0 to create, 0 to update, 1 to skip. "
                "Skipped rows are not checked for analysis warnings."
                and dialog.preview_update_mode
                == "Preview: 0 to create, 1 to update, 0 to skip.",
                f"add={dialog.preview_add_mode!r} update={dialog.preview_update_mode!r}",
            )
            check(
                "the preview flags the total of the material it will update",
                dialog.preview_add_names == "Will skip: Test Frit A"
                and dialog.preview_update_names
                == "Parsed: Test Frit A -- SiO2 60%, Al2O3 10%, LOI 3% "
                "(2 oxide(s), total 73%)\n"
                "Check oxide total: Test Frit A (73%; should be about 100%)\n"
                "Will update: Test Frit A",
                f"add={dialog.preview_add_names!r} "
                f"update={dialog.preview_update_names!r}",
            )
            check(
                "a confirmed update rewrites the material's analysis",
                dialog.summary_label.text().startswith(
                    "Created 0 material(s), updated 1, skipped 0"
                )
                and frit_a is not None
                and frit_a.oxide_analysis.get("SiO2") == 60.0,
                dialog.summary_label.text(),
            )
            check(
                "the update summary repeats the warning for the updated row",
                "Check oxide total: Test Frit A (73%; should be about 100%)"
                in dialog.summary_label.text(),
                dialog.summary_label.text(),
            )

            print("== declining an update ==")
            status_before = window.statusBar().currentMessage()
            undo_before = len(list_undo_points(window.conn))

            def update_declined(dialog):
                load(dialog, update_no_csv)
                dialog.mode_combo.setCurrentIndex(
                    dialog.mode_combo.findData("update")
                )
                dialog.import_btn.click()

            dialog = run(update_declined, answers=[RealQMessageBox.StandardButton.No])
            frit_a = get_material_by_name(window.conn, "Test Frit A")
            check(
                "the update confirmation lists no-analysis warnings and names",
                len(BoxRecorder.questions) == 1
                and "Check these rows before you continue:\n"
                "No oxide analysis: Alberta Slip\n\n"
                "Continue?" in BoxRecorder.questions[0][1],
                str(BoxRecorder.questions),
            )
            check(
                "the update confirmation omits the change list when values stay the same",
                len(BoxRecorder.questions) == 1
                and "Old and new values:" not in BoxRecorder.questions[0][1],
                str(BoxRecorder.questions),
            )
            check(
                "declining the update leaves the material and the journal alone",
                frit_a is not None
                and frit_a.oxide_analysis.get("SiO2") == 60.0
                and dialog.result_summary == ""
                and len(list_undo_points(window.conn)) == undo_before,
                f"SiO2={frit_a.oxide_analysis.get('SiO2') if frit_a else None}",
            )
            check(
                "a declined update does not reach the status bar",
                window.statusBar().currentMessage() == status_before,
                window.statusBar().currentMessage(),
            )

            print("== an Excel 97-2003 .xls material workbook ==")

            def legacy_xls(dialog):
                load(dialog, Path(__file__).resolve().parent / "fixtures" / "materials_excel.xls")
                dialog.legacy_rows = dialog.preview_table.rowCount()
                dialog.legacy_columns = dialog.preview_table.columnCount()
                dialog.legacy_name = dialog._table.sheet_name if dialog._table is not None else ""
                dialog.legacy_mapping = dialog.current_mapping()

            dialog = run(legacy_xls)
            check(
                "an .xls material workbook loads into the dialog preview",
                dialog.legacy_rows == 3
                and dialog.legacy_columns == 6
                and dialog.legacy_name == "Materials"
                and dialog.legacy_mapping.get(0) == "name"
                and dialog.current_mapping().get(2) == "SiO2"
                and dialog.import_btn.isEnabled(),
                f"rows={dialog.legacy_rows} cols={dialog.legacy_columns} "
                f"sheet={dialog.legacy_name} mapping={dialog.legacy_mapping}",
            )
            check(
                "the material file picker filter offers .xls",
                "*.xls" in FakeFileDialog.last_filter,
                FakeFileDialog.last_filter,
            )

            print("== files that cannot be used ==")

            def unreadable(dialog):
                FakeFileDialog.chosen = (str(workdir / "missing.csv"), "")
                dialog_button(dialog, "Choose file").click()

            dialog = run(unreadable)
            check(
                "an unreadable file is reported and leaves Import disabled",
                len(BoxRecorder.warnings) == 1
                and BoxRecorder.warnings[0][0] == "Couldn't read that file"
                and dialog.path_edit.text() == ""
                and not dialog.import_btn.isEnabled(),
                str(BoxRecorder.warnings),
            )

            def nothing_readable(dialog):
                load(dialog, nothing_csv)
                dialog.import_btn.click()

            dialog = run(nothing_readable)
            check(
                "a file with no readable material says why, row by row",
                dialog.summary_label.text().startswith(
                    "Nothing could be read from this file."
                )
                and "Row 2" in dialog.summary_label.text()
                and "Row 2 cannot be read" in dialog.plan_names_label.text()
                and dialog.result_summary == ""
                and dialog.import_btn.isEnabled(),
                f"{dialog.summary_label.text()!r} / {dialog.plan_names_label.text()!r}",
            )

            print("== a row with two bad cells in a file with nothing readable ==")

            def nothing_multi(dialog):
                load(dialog, nothing_multi_csv)
                dialog.import_btn.click()

            dialog = run(nothing_multi)
            check(
                "the nothing-readable summary groups both problems on one row line",
                dialog.summary_label.text()
                == "Nothing could be read from this file.\n"
                "Row 2: Broken -- SiO2 is not a number: 'x'; "
                "Al2O3 is not a number: 'y'",
                dialog.summary_label.text(),
            )

            print("== more unreadable rows than the summary shows ==")

            def many_issues(dialog):
                load(dialog, many_issues_csv)
                dialog.import_btn.click()

            dialog = run(many_issues)
            check(
                "the success summary counts issues and truncates the list",
                "13 row(s) could not be read" in dialog.summary_label.text()
                and "\u2026 and 1 more" in dialog.summary_label.text()
                and get_material_by_name(window.conn, "Test Frit D") is not None,
                dialog.summary_label.text(),
            )

            print("== a failing write ==")
            undo_before = len(list_undo_points(window.conn))
            write_failures.clear()

            def boom(*_args, **_kwargs):
                raise sqlite3.OperationalError("disk I/O error")

            material_dialog_module.apply_plan = boom
            try:

                def failed_write(dialog):
                    load(dialog, new_csv)
                    dialog.import_btn.click()

                dialog = run(failed_write)
            finally:
                material_dialog_module.apply_plan = original_apply
            check(
                "a write failure is reported with the database's message",
                len(write_failures) == 1
                and write_failures[0][0] == "Couldn't import the materials"
                and "disk I/O error" in write_failures[0][1],
                str(write_failures),
            )
            check(
                "a failed import writes nothing and leaves no undo point",
                get_material_by_name(window.conn, "Test Frit C") is None
                and dialog.result_summary == ""
                and len(list_undo_points(window.conn)) == undo_before,
                f"material={get_material_by_name(window.conn, 'Test Frit C') is not None}, "
                f"summary={dialog.result_summary!r}, "
                f"points={len(list_undo_points(window.conn))}/{undo_before}",
            )

            print("== the import summary groups a row's bad cells ==")

            def multi_bad_summary(dialog):
                load(dialog, multi_bad_csv)
                dialog.import_btn.click()

            dialog = run(multi_bad_summary)
            check(
                "the import summary counts a bad row once with both problems",
                dialog.summary_label.text().startswith(
                    "Created 1 material(s), updated 0, skipped 0"
                )
                and "1 row(s) could not be read and were left out:" in dialog.summary_label.text()
                and "Row 2: Bad Frit -- SiO2 is not a number: 'x'; "
                "Al2O3 is not a number: 'y'" in dialog.summary_label.text()
                and dialog.summary_label.text().count("Row 2:") == 1,
                dialog.summary_label.text(),
            )

            print("== the summary repeats no-analysis and off-total warnings ==")

            def no_oxides_summary(dialog):
                load(dialog, no_oxides_csv)
                dialog.import_btn.click()
                dialog.no_oxides_fix_buttons = [
                    button.text() for button in dialog.summary_warning_buttons
                ]

            dialog = run(no_oxides_summary)
            check(
                "the success summary repeats no-analysis and off-total warnings",
                dialog.summary_label.text().startswith(
                    "Created 2 material(s), updated 0, skipped 0"
                )
                and "Check these imported materials:\n"
                "No oxide analysis: No Oxides Frit\n"
                "Check oxide total: Low Frit (60%; should be about 100%)"
                in dialog.summary_label.text(),
                dialog.summary_label.text(),
            )
            check(
                "the success summary offers buttons for no-analysis warnings too",
                dialog.no_oxides_fix_buttons == ["No Oxides Frit", "Low Frit"],
                str(dialog.no_oxides_fix_buttons),
            )

            print("== editing a warned material refreshes the summary ==")

            def fix_warning_summary(dialog):
                load(dialog, fix_warning_csv)
                dialog.import_btn.click()
                dialog.before_fix_buttons = [
                    button.text() for button in dialog.summary_warning_buttons
                ]
                dialog.before_fix_summary = dialog.summary_label.text()

                def save_fixed(cache, material):
                    fixed = replace(
                        material, oxide_analysis={"SiO2": 100.0}, loi=None
                    )
                    update_material(cache.conn, fixed)
                    cache.refresh()

                FakeMaterialEditDialog.save_fix = save_fixed
                if dialog.summary_warning_buttons:
                    dialog.summary_warning_buttons[0].click()
                dialog.after_fix_buttons = [
                    button.text() for button in dialog.summary_warning_buttons
                ]
                dialog.after_fix_summary = dialog.summary_label.text()

            dialog = run(fix_warning_summary)
            check(
                "editing a warned material refreshes the summary warnings and buttons",
                dialog.before_fix_buttons == ["Fix Frit A", "Fix Frit B"]
                and "Check oxide total: Fix Frit A (50%; should be about 100%)"
                in dialog.before_fix_summary
                and dialog.after_fix_buttons == ["Fix Frit B"]
                and "Check oxide total: Fix Frit A"
                not in dialog.after_fix_summary
                and "Check oxide total: Fix Frit B (50%; should be about 100%)"
                in dialog.after_fix_summary,
                f"before={dialog.before_fix_buttons!r} "
                f"after={dialog.after_fix_buttons!r} "
                f"summary={dialog.after_fix_summary!r}",
            )

            print("== leave out rows with analysis warnings before Import ==")

            def leave_out_check(dialog):
                dialog.leave_out_default = dialog.leave_out_warnings_check.isChecked()
                load(dialog, leave_out_csv)
                dialog.leave_out_off_preview = dialog.plan_label.text()
                dialog.leave_out_off_names = dialog.plan_names_label.text()
                dialog.leave_out_warnings_check.setChecked(True)
                dialog.leave_out_on_preview = dialog.plan_label.text()
                dialog.leave_out_on_names = dialog.plan_names_label.text()
                dialog.import_btn.click()
                dialog.leave_out_summary = dialog.summary_label.text()
                dialog.leave_out_check_enabled = (
                    dialog.leave_out_warnings_check.isEnabled()
                )
                dialog.leave_out_changed_preview = dialog.plan_label.isVisible()

            dialog = run(leave_out_check)
            check(
                "the leave-out option starts off and keeps the normal preview",
                dialog.leave_out_default is False
                and dialog.leave_out_off_preview
                == "Preview: 3 to create, 0 to update, 0 to skip."
                and "Will leave out:" not in dialog.leave_out_off_names,
                f"default={dialog.leave_out_default} "
                f"preview={dialog.leave_out_off_preview!r}",
            )
            check(
                "the leave-out option previews warned rows separately",
                dialog.leave_out_on_preview
                == "Preview: 1 to create, 0 to update, 0 to skip. "
                "2 row(s) with analysis warnings will be left out."
                and dialog.leave_out_on_names
                == "Parsed: Option Good Frit -- SiO2 90%, LOI 10% "
                "(1 oxide(s), total 100%)\n"
                "No oxide analysis: Option No Analysis Frit\n"
                "Check oxide total: Option Off Total Frit (60%; "
                "should be about 100%)\n"
                "Will leave out: Option No Analysis Frit, Option Off Total Frit\n"
                "Will create: Option Good Frit",
                f"preview={dialog.leave_out_on_preview!r} "
                f"names={dialog.leave_out_on_names!r}",
            )
            check(
                "importing with the leave-out option writes only rows without warnings",
                dialog.leave_out_summary.startswith(
                    "Created 1 material(s), updated 0, skipped 0"
                )
                and "Left out 2 row(s) with analysis warnings."
                in dialog.leave_out_summary
                and get_material_by_name(window.conn, "Option Good Frit") is not None
                and get_material_by_name(window.conn, "Option No Analysis Frit") is None
                and get_material_by_name(window.conn, "Option Off Total Frit") is None
                and not dialog.leave_out_check_enabled
                and not dialog.leave_out_changed_preview,
                dialog.leave_out_summary,
            )

            print("== loading a second file after a successful import ==")

            def import_reuse_check(dialog):
                load(dialog, reuse_a_csv)
                dialog.import_btn.click()
                dialog.reuse_summary = dialog.result_summary
                load(dialog, reuse_b_csv)
                dialog.reuse_after_load = dialog.result_summary
                dialog.reuse_option_enabled = (
                    dialog.leave_out_warnings_check.isEnabled()
                )
                dialog.reuse_summary_hidden = dialog.summary_scroll.isHidden()
                dialog.reject()

            dialog = run(import_reuse_check)
            check(
                "loading another file after Import keeps the completed summary and unlocks leave-out",
                dialog.reuse_summary.startswith("Created 1 material(s), updated 0, skipped 0")
                and dialog.result_summary == dialog.reuse_summary
                and dialog.reuse_option_enabled
                and dialog.reuse_summary_hidden,
                f"summary={dialog.result_summary!r} after_load={getattr(dialog, 'reuse_after_load', None)!r} "
                f"enabled={getattr(dialog, 'reuse_option_enabled', None)}",
            )

            print("== leave out warnings in update mode ==")

            def update_leave_out_check(dialog):
                dialog.leave_out_warnings_check.setChecked(True)
                load(dialog, update_leave_out_csv)
                dialog.mode_combo.setCurrentIndex(
                    dialog.mode_combo.findData("update")
                )
                dialog.update_leave_preview = dialog.plan_label.text()
                dialog.update_leave_names = dialog.plan_names_label.text()
                dialog.import_btn.click()
                dialog.update_leave_summary = dialog.summary_label.text()

            dialog = run(update_leave_out_check)
            fixed_b = get_material_by_name(window.conn, "Test Frit B")
            option_good = get_material_by_name(window.conn, "Option Good Frit")
            check(
                "the preview leaves out a warned update and keeps a fixed one",
                dialog.update_leave_preview
                == "Preview: 0 to create, 1 to update, 0 to skip. "
                "1 row(s) with analysis warnings will be left out."
                and "Will update: Test Frit B" in dialog.update_leave_names
                and "Will leave out: Option Good Frit" in dialog.update_leave_names
                and "Check oxide total: Option Good Frit (50%; "
                "should be about 100%)" in dialog.update_leave_names,
                f"preview={dialog.update_leave_preview!r} "
                f"names={dialog.update_leave_names!r}",
            )
            check(
                "update mode applies only the kept row and reports the left-out one",
                dialog.update_leave_summary.startswith(
                    "Created 0 material(s), updated 1, skipped 0"
                )
                and "Left out 1 row(s) with analysis warnings."
                in dialog.update_leave_summary
                and fixed_b is not None
                and fixed_b.oxide_analysis == {"SiO2": 100.0}
                and option_good is not None
                and option_good.oxide_analysis == {"SiO2": 90.0}
                and option_good.loi == 10.0,
                dialog.update_leave_summary,
            )

            print("== all readable rows are left out ==")

            def all_warned_check(dialog):
                dialog.leave_out_warnings_check.setChecked(True)
                load(dialog, all_warned_csv)
                dialog.all_warned_preview = dialog.plan_label.text()
                dialog.import_btn.click()
                dialog.all_warned_summary = dialog.summary_label.text()
                dialog.all_warned_check_enabled = (
                    dialog.leave_out_warnings_check.isEnabled()
                )

            undo_ids_before = {point.id for point in list_undo_points(window.conn)}
            dialog = run(all_warned_check)
            check(
                "the preview shows when all readable rows will be left out",
                dialog.all_warned_preview
                == "Preview: 0 to create, 0 to update, 0 to skip. "
                "1 row(s) with analysis warnings will be left out.",
                dialog.all_warned_preview,
            )
            undo_ids_after = {point.id for point in list_undo_points(window.conn)}
            check(
                "leaving out every row writes nothing and keeps the option usable",
                dialog.all_warned_summary
                == "Nothing to import: 1 row(s) with analysis warnings were left out."
                and get_material_by_name(window.conn, "Option Only Warned Frit")
                is None
                and undo_ids_after <= undo_ids_before
                and dialog.all_warned_check_enabled,
                f"summary={dialog.all_warned_summary!r} "
                f"undo={sorted(undo_ids_after)}/{sorted(undo_ids_before)}",
            )

            print("== a blank update keeps the old analysis warning ==")

            def blank_update_summary(dialog):
                load(dialog, update_blank_csv)
                dialog.mode_combo.setCurrentIndex(
                    dialog.mode_combo.findData("update")
                )
                dialog.blank_update_preview = dialog.plan_names_label.text()
                dialog.import_btn.click()

            dialog = run(blank_update_summary)
            check(
                "a blank update preview separates parsed and kept old values",
                dialog.blank_update_preview
                == "Parsed: Test Frit A -- no oxides (0 oxide(s), total 0%)\n"
                "Kept from existing: Test Frit A -- SiO2 60%, Al2O3 10%, LOI 3%\n"
                "Check oxide total: Test Frit A (73%; should be about 100%)\n"
                "Will update: Test Frit A",
                dialog.blank_update_preview,
            )
            frit_a = get_material_by_name(window.conn, "Test Frit A")
            check(
                "a blank update keeps the old analysis and warns from the merged total",
                dialog.summary_label.text().startswith(
                    "Created 0 material(s), updated 1, skipped 0"
                )
                and "Check oxide total: Test Frit A (73%; should be about 100%)"
                in dialog.summary_label.text()
                and "No oxide analysis: Test Frit A"
                not in dialog.summary_label.text()
                and frit_a is not None
                and frit_a.oxide_analysis.get("SiO2") == 60.0,
                dialog.summary_label.text(),
            )

            print("== a partial update preview separates parsed and kept values ==")

            def partial_update_preview(dialog):
                load(dialog, update_partial_csv)
                dialog.mode_combo.setCurrentIndex(
                    dialog.mode_combo.findData("update")
                )
                dialog.partial_update_preview = dialog.plan_names_label.text()

            dialog = run(partial_update_preview)
            check(
                "a partial update preview shows parsed oxides and kept LOI separately",
                dialog.partial_update_preview
                == "Parsed: Test Frit A -- SiO2 100% (1 oxide(s), total 100%)\n"
                "Kept from existing: Test Frit A -- LOI 3%\n"
                "Will update: Test Frit A",
                dialog.partial_update_preview,
            )

            print("== a large update confirmation caps the old and new values ==")

            def many_updates_confirmation(dialog):
                load(dialog, many_updates_csv)
                dialog.mode_combo.setCurrentIndex(
                    dialog.mode_combo.findData("update")
                )
                dialog.import_btn.click()

            dialog = run(
                many_updates_confirmation,
                answers=[RealQMessageBox.StandardButton.No],
            )
            question = (
                BoxRecorder.questions[0][1] if len(BoxRecorder.questions) == 1 else ""
            )
            check(
                "the update confirmation caps the old and new values list",
                "Alberta Slip:\n  SiO2: \u2014 -> 100.0" in question
                and "Hazelnut Brown colorant 6126:\n  SiO2: \u2014 -> 100.0"
                in question
                and "Turquoise colorant 6364:" not in question
                and "Best Black:" not in question,
                question,
            )
            check(
                "the capped update confirmation says how many materials are hidden",
                "\u2026 and 4 more updated material(s)." in question,
                question,
            )

            print("== a large update confirmation caps the warnings ==")

            def many_update_warnings_confirmation(dialog):
                load(dialog, many_update_warnings_csv)
                dialog.mode_combo.setCurrentIndex(
                    dialog.mode_combo.findData("update")
                )
                dialog.import_btn.click()

            dialog = run(
                many_update_warnings_confirmation,
                answers=[RealQMessageBox.StandardButton.No],
            )
            question = (
                BoxRecorder.questions[0][1] if len(BoxRecorder.questions) == 1 else ""
            )
            check(
                "the update confirmation caps the warning list",
                "Check oxide total: Dark Teal Blue colorant 6371 (10%; "
                "should be about 100%)" in question
                and "Check oxide total: Dark Turquoise colorant 6374"
                not in question
                and "Check oxide total: Best Black" not in question,
                question,
            )
            check(
                "the capped update confirmation says how many warnings are hidden",
                "\u2026 and 2 more warning(s)." in question,
                question,
            )

            print("== many summary warnings scroll in a capped box ==")

            def many_warnings_summary(dialog):
                load(dialog, many_warnings_csv)
                dialog.import_btn.click()
                app.processEvents()
                bar = dialog.summary_scroll.verticalScrollBar()
                dialog.warning_summary_count = dialog.summary_label.text().count(
                    "Check oxide total:"
                )
                dialog.warning_summary_height = dialog.summary_scroll.height()
                dialog.warning_summary_scroll_max = bar.maximum()
                bar.setValue(bar.maximum())
                app.processEvents()
                dialog.warning_summary_scroll_value = bar.value()

            dialog = run(many_warnings_summary)
            check(
                "many success summary warnings scroll inside a capped box",
                getattr(dialog, "warning_summary_count", 0) == 20
                and getattr(dialog, "warning_summary_height", 999) <= 180
                and getattr(dialog, "warning_summary_scroll_max", 0) > 0
                and getattr(dialog, "warning_summary_scroll_value", -1)
                == getattr(dialog, "warning_summary_scroll_max", 0)
                and "Check oxide total: Warn Frit 20 (50%; should be about 100%)"
                in dialog.summary_label.text(),
                f"count={getattr(dialog, 'warning_summary_count', None)} "
                f"height={getattr(dialog, 'warning_summary_height', None)} "
                f"max={getattr(dialog, 'warning_summary_scroll_max', None)} "
                f"value={getattr(dialog, 'warning_summary_scroll_value', None)}",
            )

            print("== each Import press gets its own undo entry ==")
            before_ids = {point.id for point in list_undo_points(window.conn)}

            def two_imports_in_one_dialog(dialog):
                load(dialog, per_press_a_csv)
                dialog.import_btn.click()
                load(dialog, per_press_b_csv)
                dialog.import_btn.click()
                dialog.per_press_summary = dialog.result_summary

            dialog = run(two_imports_in_one_dialog)
            new_points = [
                point
                for point in list_undo_points(window.conn)
                if point.id not in before_ids
            ]
            check(
                "two Import presses in one dialog leave two undo entries",
                len(new_points) == 2
                and [point.label for point in new_points]
                == [
                    f"Import materials — {per_press_b_csv.name}",
                    f"Import materials — {per_press_a_csv.name}",
                ]
                and dialog.per_press_summary.startswith(
                    "Created 1 material(s), updated 0, skipped 0"
                ),
                f"points={[(point.id, point.label) for point in new_points]} "
                f"summary={getattr(dialog, 'per_press_summary', '')!r}",
            )
            if len(new_points) == 2:
                newer, older = new_points
                restored_label = restore_point(window.conn, newer.id)
                per_press_a = get_material_by_name(window.conn, "Per Press One")
                per_press_b = get_material_by_name(window.conn, "Per Press Two")
                remaining_ids = {
                    point.id for point in list_undo_points(window.conn)
                }
                check(
                    "undoing the newer entry removes only the second import",
                    restored_label
                    == f"Import materials — {per_press_b_csv.name}"
                    and per_press_b is None
                    and per_press_a is not None
                    and older.id in remaining_ids,
                    f"label={restored_label!r} "
                    f"one={'kept' if per_press_a else 'missing'} "
                    f"two={'kept' if per_press_b else 'removed'} "
                    f"remaining={sorted(remaining_ids)}",
                )
                restore_point(window.conn, older.id)
                window.cache.refresh()
                per_press_a_after = get_material_by_name(window.conn, "Per Press One")
                per_press_b_after = get_material_by_name(window.conn, "Per Press Two")
                new_ids_after = {
                    point.id
                    for point in list_undo_points(window.conn)
                    if point.id not in before_ids
                }
                check(
                    "undoing the older entry removes the first import",
                    per_press_a_after is None
                    and per_press_b_after is None
                    and not new_ids_after,
                    f"one={'kept' if per_press_a_after else 'removed'} "
                    f"two={'kept' if per_press_b_after else 'removed'} "
                    f"new_ids={sorted(new_ids_after)}",
                )

        if bundled_action is not None:
            print("== the bundled import fills stock when names already exist ==")
            for item in list_inventory(window.conn):
                remove_inventory_item(window.conn, item.material_id)

            def bundled_stock_only(dialog):
                dialog.stock_only_preview = dialog.plan_label.text()
                dialog.import_btn.click()

            BoxRecorder.reset()
            RecordedMaterialDialog.driver = bundled_stock_only
            window.editor.mark_clean()
            bundled_action.trigger()
            stock_only = RecordedMaterialDialog.instances[-1]
            alberta = get_material_by_name(window.conn, "Alberta Slip")
            alberta_stock_again = (
                get_inventory_item(window.conn, alberta.id) if alberta else None
            )
            check(
                "the bundled import fills stock when every name already exists",
                "Nothing to do" not in stock_only.summary_label.text()
                and "Filled stock for 32 material(s)" in stock_only.summary_label.text()
                and "Stock fills 32 row(s)" in getattr(stock_only, "stock_only_preview", "")
                and alberta_stock_again is not None
                and alberta_stock_again.quantity == 10.0
                and stock_only.result_summary.startswith("Created 0 material(s)"),
                f"preview={getattr(stock_only, 'stock_only_preview', '')!r} "
                f"summary={stock_only.summary_label.text()!r}",
            )
    finally:
        main_window_module.MaterialImportDialog = original_dialog
        material_dialog_module.QMessageBox = original_boxes
        material_dialog_module.QFileDialog = original_file_dialog
        material_dialog_module.apply_plan = original_apply
        material_dialog_module.report_write_failure = original_report
        material_dialog_module.AddMaterialDialog = original_add_dialog
        window.editor.mark_clean()
        window.close()
        shutil.rmtree(workdir, ignore_errors=True)

    print()
    print(f"{len(passed)} passed, {len(failures)} failed")
    for name in failures:
        print(f"  FAILED: {name}")
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())

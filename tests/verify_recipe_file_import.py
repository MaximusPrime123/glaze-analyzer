"""
Recipe import from a spreadsheet file (File -> Import recipe from text ->
"Import a table…", backed by core.recipe_import.parse_recipe_file).

The paste path has its own suites (verify_recipe_import for the parsing,
verify_import_recipe_ui for the dialog). What is new here is the file path:
which columns of a .csv/.xlsx become the material and the amount, what a cell
holding "1,250 g" or "68,2" means, and the plain refusal of a file that has no
usable rows -- with nothing written on the way out.

Run: python tests/verify_recipe_file_import.py
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path

# Must be set before PySide6 is imported, or Qt tries to reach a display.
os.environ["QT_QPA_PLATFORM"] = "offscreen"

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtWidgets import QApplication, QMessageBox as RealQMessageBox, QPushButton

import ui.import_recipe_dialog as dialog_module
from core.database import init_db
from core.recipe_import import (
    PERCENT,
    amount_from_cell,
    guess_columns,
    parse_recipe_file,
    parse_recipe_table,
)
from ui.import_recipe_dialog import ImportRecipeDialog
from ui.materials_cache import MaterialsCache

PASS: list[str] = []
FAIL: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> bool:
    if condition:
        PASS.append(name)
        print(f"[PASS] {name}")
    else:
        FAIL.append(f"{name}" + (f" -- {detail}" if detail else ""))
        print(f"[FAIL] {name}" + (f" -- {detail}" if detail else ""))
    return condition


def write_xlsx(path: Path, rows: list[list[str]]) -> None:
    """A minimal .xlsx holding one sheet of inline strings.

    Written by hand because the app deliberately has no openpyxl: the reader
    under test reads the same zip-of-XML shape Excel produces.
    """

    def cell(reference: str, text: str) -> str:
        escaped = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        return f'<c r="{reference}" t="inlineStr"><is><t>{escaped}</t></is></c>'

    body = "".join(
        f'<row r="{number}">'
        + "".join(cell(f"{chr(65 + column)}{number}", value) for column, value in enumerate(row))
        + "</row>"
        for number, row in enumerate(rows, start=1)
    )
    sheet = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        f"<sheetData>{body}</sheetData></worksheet>"
    )
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("xl/worksheets/sheet1.xml", sheet)


class BoxRecorder:
    """Records the warning the dialog would show modally."""

    StandardButton = RealQMessageBox.StandardButton
    warnings: list[tuple[str, str]] = []

    @classmethod
    def reset(cls) -> None:
        cls.warnings = []

    @classmethod
    def warning(cls, _parent, title, text, *_args, **_kwargs):
        cls.warnings.append((title, text))
        return cls.StandardButton.Ok


def main() -> int:
    workdir = Path(tempfile.mkdtemp(prefix="glaze_recipe_file_import_"))
    app = QApplication.instance() or QApplication([])
    original_boxes = dialog_module.QMessageBox
    original_dialog = dialog_module.QFileDialog.getOpenFileName
    conn = None
    try:
        print("== recipe files: a good CSV ==")
        csv_path = workdir / "Cone 6 Clear.csv"
        csv_path.write_text(
            "Material,Amount\nSilica,25\nEPK Kaolin,20\nCuster Feldspar,35\nWhiting,20\n",
            encoding="utf-8",
        )
        table, columns, parsed = parse_recipe_file(csv_path)
        check("the material and amount columns are found by name", columns == (0, 1), str(columns))
        check("the header row is not a row", table.headers == ["Material", "Amount"], str(table.headers))
        check("four rows are read", len(parsed.rows) == 4, str(parsed.rows))
        check(
            "names and amounts are exact",
            [(row.material_name, row.amount) for row in parsed.rows]
            == [("Silica", 25.0), ("EPK Kaolin", 20.0), ("Custer Feldspar", 35.0), ("Whiting", 20.0)],
            str([(row.material_name, row.amount) for row in parsed.rows]),
        )
        check("a bare number means percent", all(row.unit == PERCENT for row in parsed.rows))
        check("no row is an addition", not any(row.is_addition for row in parsed.rows))
        check("the file name suggests the recipe name", parsed.name == "Cone 6 Clear", str(parsed.name))
        check("row numbers are the spreadsheet's", [row.line_no for row in parsed.rows] == [2, 3, 4, 5])
        check(
            "the row's raw text is kept",
            parsed.rows[0].raw == "Silica 25",
            parsed.rows[0].raw,
        )
        check("the unit mode is percent", parsed.unit_mode == PERCENT)

        print("== recipe files: a good XLSX ==")
        xlsx_path = workdir / "Matte Base.xlsx"
        write_xlsx(
            xlsx_path,
            [
                ["Material", "Amount"],
                ["Silica", "30"],
                ["EPK Kaolin", "20"],
                ["Nepheline Syenite", "50"],
            ],
        )
        _table, xlsx_columns, xlsx_parsed = parse_recipe_file(xlsx_path)
        check("an .xlsx table is read", len(xlsx_parsed.rows) == 3, str(xlsx_parsed.rows))
        check("its columns are found too", xlsx_columns == (0, 1), str(xlsx_columns))
        check("its recipe name comes from the file", xlsx_parsed.name == "Matte Base", str(xlsx_parsed.name))
        check(
            "its amounts are numbers",
            [row.amount for row in xlsx_parsed.rows] == [30.0, 20.0, 50.0],
            str([row.amount for row in xlsx_parsed.rows]),
        )

        print("== recipe files: choosing columns ==")
        check("the name header is recognized", guess_columns(["Ingredient", "%", "Notes"]) == (0, 1))
        check(
            "header order does not matter",
            guess_columns(["Amount", "Material"]) == (1, 0),
            str(guess_columns(["Amount", "Material"])),
        )
        check("unrecognized headers fall back to the first two columns", guess_columns(["Foo", "Bar"]) == (0, 1))
        wide = workdir / "Wide.csv"
        wide.write_text(
            "Notes,Material,Amount,Supplier\nfirst,Silica,25,store\nsecond,Whiting,20,store\n",
            encoding="utf-8",
        )
        _table, wide_columns, wide_parsed = parse_recipe_file(wide)
        check("a wider table still finds its own two columns", wide_columns == (1, 2), str(wide_columns))
        check("the notes column is not read as a material", len(wide_parsed.rows) == 2, str(wide_parsed.rows))
        re_chosen = parse_recipe_table(_table, 0, 2, "Wide")
        check(
            "another column choice is honoured",
            [row.material_name for row in re_chosen.rows] == ["first", "second"],
            str([row.material_name for row in re_chosen.rows]),
        )
        try:
            parse_recipe_table(_table, 1, 1)
            check("one column for both roles is refused", False, "no ValueError")
        except ValueError as exc:
            check("one column for both roles is refused", "must be different" in str(exc), str(exc))

        print("== recipe files: amounts as a cell writes them ==")
        cells = {
            "plain": ("25", 25.0, PERCENT),
            "percent sign": ("25%", 25.0, PERCENT),
            "grams": ("250 g", 250.0, "g"),
            "kilos": ("0.5 kg", 0.5, "kg"),
            "ounces": ("4 oz", 4.0, "oz"),
            "thousands separator": ("1,250", 1250.0, PERCENT),
            "decimal comma": ("68,2", 68.2, PERCENT),
            "padded": ("  12.5  ", 12.5, PERCENT),
        }
        for label, (cell, amount, unit) in cells.items():
            got = amount_from_cell(cell)
            check(
                f"reads an amount with {label}",
                got == (amount, unit),
                f"{got!r}",
            )
        for label, cell in {"text": "n/a", "empty": "", "unit only": "g", "<0.1": "<0.1"}.items():
            check(f"refuses {label}", amount_from_cell(cell) is None, str(amount_from_cell(cell)))

        with_units = workdir / "Units.csv"
        with_units.write_text(
            'Material,Amount\nSilica,"1,250 g"\nEPK,"68,2"\nWhiting,25%\n',
            encoding="utf-8",
        )
        _table, _columns, unit_parsed = parse_recipe_file(with_units)
        check(
            "a file's amounts keep the unit each was written in",
            [(row.material_name, row.amount, row.unit) for row in unit_parsed.rows]
            == [("Silica", 1250.0, "g"), ("EPK", 68.2, PERCENT), ("Whiting", 25.0, PERCENT)],
            str([(row.material_name, row.amount, row.unit) for row in unit_parsed.rows]),
        )
        check(
            "a mixed file is reported as mixed",
            unit_parsed.unit_mode == "mixed",
            unit_parsed.unit_mode,
        )

        print("== recipe files: rows that cannot be used ==")
        partial = workdir / "Partial.csv"
        partial.write_text(
            "Material,Amount\nSilica,25\nWhiting,abc\n,20\nTotal,100\nEPK Kaolin,20\n",
            encoding="utf-8",
        )
        _table, _columns, partial_parsed = parse_recipe_file(partial)
        check("the usable rows are kept", len(partial_parsed.rows) == 2, str(partial_parsed.rows))
        check(
            "the unusable rows say why",
            [(entry.line_no, entry.reason) for entry in partial_parsed.skipped]
            == [(3, "couldn't read an amount"), (4, "no material name"), (5, "total line")],
            str([(entry.line_no, entry.reason) for entry in partial_parsed.skipped]),
        )

        print("== recipe files: refused plainly, nothing written ==")
        db_path = workdir / "glaze_analyzer.db"
        conn = init_db(db_path)
        recipes_before = conn.execute("SELECT COUNT(*) FROM recipes").fetchone()[0]

        bad_header = workdir / "Bad.csv"
        bad_header.write_text("Foo,Bar\nalpha,beta\ngamma,delta\n", encoding="utf-8")
        try:
            parse_recipe_file(bad_header)
            check("a file with no usable rows is refused", False, "no ValueError")
        except ValueError as exc:
            check(
                "a file with no usable rows is refused",
                "No row in that file" in str(exc),
                str(exc),
            )

        empty = workdir / "Empty.csv"
        empty.write_text("", encoding="utf-8")
        try:
            parse_recipe_file(empty)
            check("an empty file is refused", False, "no ValueError")
        except ValueError as exc:
            check("an empty file is refused", "empty" in str(exc).lower(), str(exc))

        one_column = workdir / "One.csv"
        one_column.write_text("Material\nSilica\nWhiting\n", encoding="utf-8")
        try:
            parse_recipe_file(one_column)
            check("a one-column file is refused", False, "no ValueError")
        except ValueError as exc:
            check(
                "a one-column file is refused",
                "needs a material column and an amount column" in str(exc),
                str(exc),
            )

        header_only = workdir / "Headers.csv"
        header_only.write_text("Material,Amount\n", encoding="utf-8")
        try:
            parse_recipe_file(header_only)
            check("a header-only file is refused", False, "no ValueError")
        except ValueError:
            check("a header-only file is refused", True)

        recipes_after = conn.execute("SELECT COUNT(*) FROM recipes").fetchone()[0]
        check(
            "a refused file writes no recipe",
            recipes_before == recipes_after,
            f"{recipes_before} -> {recipes_after}",
        )

        print("== the dialog: an 'Import a table…' button fills the preview ==")
        cache = MaterialsCache(conn)
        BoxRecorder.reset()
        dialog_module.QMessageBox = BoxRecorder
        dialog_module.QFileDialog.getOpenFileName = lambda *_args, **_kwargs: (str(csv_path), "")
        dialog = ImportRecipeDialog(cache)
        table_button = next(
            (button for button in dialog.findChildren(QPushButton) if button.text().startswith("Import a table")),
            None,
        )
        check(
            "the dialog offers the table import",
            table_button is not None,
            str([button.text() for button in dialog.findChildren(QPushButton)]),
        )
        check("the columns row is hidden until a file is read", dialog._columns_row.isHidden())

        if table_button is not None:
            table_button.click()

        check(
            "the file fills the same preview the paste path fills",
            dialog.preview.rowCount() == 4,
            f"{dialog.preview.rowCount()} rows",
        )
        summary = dialog.summary_label.text()
        check(
            "the summary counts the rows and the base total",
            "4 row(s) found" in summary and "base total 100.0%" in summary,
            summary,
        )
        check(
            "the file's name becomes the suggested recipe name",
            dialog.suggested_name == "Cone 6 Clear",
            str(dialog.suggested_name),
        )
        check("the column choice is shown", not dialog._columns_row.isHidden())

        wide_dialog = ImportRecipeDialog(cache)
        dialog_module.QFileDialog.getOpenFileName = lambda *_args, **_kwargs: (str(wide), "")
        wide_dialog._on_import_table()
        check(
            "each column of a wider file is offered",
            wide_dialog.name_column.count() == 4 and wide_dialog.amount_column.count() == 4,
            f"{wide_dialog.name_column.count()} / {wide_dialog.amount_column.count()}",
        )
        check(
            "the guessed columns are selected",
            wide_dialog.name_column.currentIndex() == 1
            and wide_dialog.amount_column.currentIndex() == 2,
            f"{wide_dialog.name_column.currentIndex()} / {wide_dialog.amount_column.currentIndex()}",
        )
        wide_dialog.amount_column.setCurrentIndex(3)  # Supplier, not an amount
        check(
            "a wrong column choice empties the preview instead of importing",
            wide_dialog.preview.rowCount() == 0,
            f"{wide_dialog.preview.rowCount()} rows",
        )
        wide_dialog.amount_column.setCurrentIndex(2)
        check(
            "choosing the right column again refills the preview",
            wide_dialog.preview.rowCount() == 2,
            f"{wide_dialog.preview.rowCount()} rows",
        )
        wide_dialog.text_edit.setPlainText("Silica 40")
        check(
            "typing in the box goes back to reading the text",
            wide_dialog._table is None and wide_dialog._columns_row.isHidden(),
        )

        BoxRecorder.reset()
        dialog_module.QFileDialog.getOpenFileName = lambda *_args, **_kwargs: (str(bad_header), "")
        bad_dialog = ImportRecipeDialog(cache)
        bad_dialog._on_import_table()
        check(
            "a refused file shows one plain message",
            len(BoxRecorder.warnings) == 1 and "No row in that file" in BoxRecorder.warnings[0][1],
            str(BoxRecorder.warnings),
        )
        check(
            "a refused file leaves the preview empty",
            bad_dialog.preview.rowCount() == 0 and bad_dialog._table is None,
            f"{bad_dialog.preview.rowCount()} rows",
        )
    finally:
        dialog_module.QMessageBox = original_boxes
        dialog_module.QFileDialog.getOpenFileName = original_dialog
        if conn is not None:
            conn.close()
        shutil.rmtree(workdir, ignore_errors=True)
        app.processEvents()

    print()
    for failure in FAIL:
        print(f"[FAIL] {failure}")
    print(f"{len(PASS)} passed, {len(FAIL)} failed")
    return 0 if not FAIL else 1


if __name__ == "__main__":
    sys.exit(main())

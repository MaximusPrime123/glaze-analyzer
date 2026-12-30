"""
Recipe import from a spreadsheet file (File -> Import recipe from text ->
"Import a table…", backed by core.recipe_import.parse_recipe_file).

The paste path has its own suites (verify_recipe_import for the parsing,
verify_import_recipe_ui for the dialog). What is new here is the file path:
which columns of a .csv/.xlsx/.xls become the material and the amount, what a cell
holding "1,250 g" or "68,2" means, and the plain refusal of a file that has no
usable rows -- with nothing written on the way out. Also covered: tables with
no header row (read from row 1, columns guessed from the data), merged cells
and title rows, date cells, and workbooks with more than one worksheet.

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
from core.material_import import read_table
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


def _column_letter(index: int) -> str:
    letters = ""
    index += 1
    while index:
        index, remainder = divmod(index - 1, 26)
        letters = chr(65 + remainder) + letters
    return letters


def _cell_xml(reference: str, value) -> str:
    if isinstance(value, tuple) and value and value[0] == "date":
        return f'<c r="{reference}" s="1"><v>{value[1]}</v></c>'
    if isinstance(value, (int, float)):
        return f'<c r="{reference}"><v>{value}</v></c>'
    escaped = (
        str(value).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    )
    return f'<c r="{reference}" t="inlineStr"><is><t>{escaped}</t></is></c>'


def write_workbook(path: Path, sheets: list[dict]) -> None:
    """A minimal .xlsx with named worksheets, dates and merged cells.

    Each sheet is {"name": str, "rows": [[cell, ...], ...], "merges": [refs]}
    where a cell is text, a number, None, or ("date", serial) for a date-styled
    number.
    """
    sheet_entries: list[str] = []
    relationships: list[str] = []
    with zipfile.ZipFile(path, "w") as archive:
        for number, spec in enumerate(sheets, start=1):
            rows_xml = []
            for row_number, row in enumerate(spec["rows"], start=1):
                cells = "".join(
                    _cell_xml(f"{_column_letter(column)}{row_number}", value)
                    for column, value in enumerate(row)
                    if value is not None
                )
                rows_xml.append(f'<row r="{row_number}">{cells}</row>')
            merges = spec.get("merges") or []
            merge_xml = ""
            if merges:
                merge_xml = (
                    f'<mergeCells count="{len(merges)}">'
                    + "".join(f'<mergeCell ref="{ref}"/>' for ref in merges)
                    + "</mergeCells>"
                )
            archive.writestr(
                f"xl/worksheets/sheet{number}.xml",
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                f"<sheetData>{''.join(rows_xml)}</sheetData>{merge_xml}</worksheet>",
            )
            sheet_entries.append(
                f'<sheet name="{spec["name"]}" sheetId="{number}" r:id="rId{number}"/>'
            )
            relationships.append(
                f'<Relationship Id="rId{number}" '
                'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
                f'Target="worksheets/sheet{number}.xml"/>'
            )
        archive.writestr(
            "xl/workbook.xml",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            f"<sheets>{''.join(sheet_entries)}</sheets></workbook>",
        )
        archive.writestr(
            "xl/_rels/workbook.xml.rels",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            f"{''.join(relationships)}</Relationships>",
        )
        archive.writestr(
            "xl/styles.xml",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            '<cellXfs count="2"><xf numFmtId="0"/><xf numFmtId="14"/></cellXfs>'
            "</styleSheet>",
        )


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

        print("== recipe files: no header row ==")
        headerless = workdir / "Headerless.csv"
        headerless.write_text(
            "Silica,25\nEPK Kaolin,20\nWhiting,20\nCuster Feldspar,35\n",
            encoding="utf-8",
        )
        hl_table, hl_columns, hl_parsed = parse_recipe_file(headerless)
        check(
            "a table with no header row keeps its first row as data",
            len(hl_parsed.rows) == 4 and hl_parsed.rows[0].material_name == "Silica",
            str([row.material_name for row in hl_parsed.rows]),
        )
        check(
            "header-less rows keep spreadsheet row numbers from 1",
            [row.line_no for row in hl_parsed.rows] == [1, 2, 3, 4],
            str([row.line_no for row in hl_parsed.rows]),
        )
        check("header-less columns fall back to material then amount", hl_columns == (0, 1), str(hl_columns))
        check("a header-less table has no header text", hl_table.headers == ["", ""], str(hl_table.headers))

        headerless_wide = workdir / "Headerless wide.csv"
        headerless_wide.write_text(
            "Note,Silica,25\nNote,Whiting,20\n",
            encoding="utf-8",
        )
        _table, hw_columns, hw_parsed = parse_recipe_file(headerless_wide)
        check(
            "without headers the amount column is found by its numbers",
            hw_columns == (1, 2),
            str(hw_columns),
        )
        check(
            "and the name column is the text column beside it",
            [row.material_name for row in hw_parsed.rows] == ["Silica", "Whiting"],
            str([row.material_name for row in hw_parsed.rows]),
        )

        print("== recipe files: date cells ==")
        dated = workdir / "Dated.xlsx"
        write_workbook(
            dated,
            [
                {
                    "name": "Log",
                    "rows": [
                        ["Silica", ("date", 46027), "25"],
                        ["Whiting", ("date", 46028), "20"],
                    ],
                }
            ],
        )
        dated_table, dated_columns, dated_parsed = parse_recipe_file(dated)
        check(
            "a date cell is read as an ISO date, not a serial number",
            dated_table.rows[0][1] == "2026-01-05",
            str(dated_table.rows[0][1]),
        )
        check(
            "a date column is not taken as the amount column",
            dated_columns == (0, 2),
            str(dated_columns),
        )
        check(
            "the dated rows keep their materials and amounts",
            [(row.material_name, row.amount) for row in dated_parsed.rows]
            == [("Silica", 25.0), ("Whiting", 20.0)],
            str([(row.material_name, row.amount) for row in dated_parsed.rows]),
        )

        print("== recipe files: merged cells ==")
        merged_title = workdir / "Merged title.xlsx"
        write_workbook(
            merged_title,
            [
                {
                    "name": "Sheet1",
                    "rows": [
                        ["Cone 6 Clear", None],
                        ["Material", "Amount"],
                        ["Silica", "25"],
                        ["Whiting", "20"],
                    ],
                    "merges": ["A1:B1"],
                }
            ],
        )
        merged_table, merged_columns, merged_parsed = parse_recipe_file(merged_title)
        check(
            "a merged title above the header becomes the recipe name",
            merged_parsed.name == "Cone 6 Clear" and merged_table.title == "Cone 6 Clear",
            str(merged_parsed.name),
        )
        check(
            "the merged sheet's columns are found under the title",
            merged_columns == (0, 1),
            str(merged_columns),
        )
        check(
            "the merged sheet's rows are read",
            [row.material_name for row in merged_parsed.rows] == ["Silica", "Whiting"],
            str([row.material_name for row in merged_parsed.rows]),
        )

        merged_rows = workdir / "Merged rows.xlsx"
        write_workbook(
            merged_rows,
            [
                {
                    "name": "Sheet1",
                    "rows": [
                        ["Material", "Category"],
                        ["Custer Feldspar", "feldspar"],
                        ["EPK Kaolin", None],
                    ],
                    "merges": ["B2:B3"],
                }
            ],
        )
        rows_table = read_table(merged_rows)
        check(
            "a merged cell's value is copied to every row it covers",
            rows_table.rows[1][1] == "feldspar",
            str(rows_table.rows),
        )

        print("== recipe files: extra worksheets ==")
        book = workdir / "Studio book.xlsx"
        write_workbook(
            book,
            [
                {"name": "Cover", "rows": [["Studio recipe book"]]},
                {
                    "name": "Recipe",
                    "rows": [
                        ["Material", "Amount"],
                        ["Silica", "40"],
                        ["Whiting", "60"],
                    ],
                },
                {
                    "name": "Other",
                    "rows": [
                        ["Material", "Amount"],
                        ["Feldspar", "30"],
                        ["Silica", "70"],
                    ],
                },
            ],
        )
        book_table, _book_columns, book_parsed = parse_recipe_file(book)
        check(
            "the first worksheet with a table is used automatically",
            book_table.sheet_name == "Recipe",
            str(book_table.sheet_name),
        )
        check(
            "every worksheet name is offered for the picker",
            book_table.available_sheets == ["Cover", "Recipe", "Other"],
            str(book_table.available_sheets),
        )
        check(
            "the chosen worksheet's rows are read",
            [row.material_name for row in book_parsed.rows] == ["Silica", "Whiting"],
            str([row.material_name for row in book_parsed.rows]),
        )
        other_table, _other_columns, other_parsed = parse_recipe_file(book, sheet="Other")
        check(
            "another worksheet can be chosen by name",
            other_table.sheet_name == "Other"
            and [row.material_name for row in other_parsed.rows] == ["Feldspar", "Silica"],
            f"{other_table.sheet_name}: {[row.material_name for row in other_parsed.rows]}",
        )
        try:
            parse_recipe_file(book, sheet="Missing")
            check("a worksheet that is not there is refused", False, "no ValueError")
        except ValueError as exc:
            check(
                "a worksheet that is not there is refused",
                "no worksheet named" in str(exc),
                str(exc),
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

        print("== a recipe workbook saved by Excel ==")
        excel_path = Path(__file__).resolve().parent / "fixtures" / "recipes_excel.xlsx"
        with zipfile.ZipFile(excel_path) as archive:
            parts = set(archive.namelist())
            app_xml = (
                archive.read("docProps/app.xml").decode("utf-8", "replace")
                if "docProps/app.xml" in parts
                else ""
            )
        check(
            "the recipe fixture was saved by Microsoft Excel with shared strings",
            "Microsoft Excel" in app_xml and "xl/sharedStrings.xml" in parts,
            app_xml[:160],
        )
        excel_table, excel_columns, excel_parsed = parse_recipe_file(excel_path)
        check(
            "the Excel-saved recipe workbook is read",
            excel_table.sheet_name == "Glaze"
            and excel_columns == (0, 1)
            and excel_parsed.name == "recipes_excel",
            f"sheet={excel_table.sheet_name} columns={excel_columns} name={excel_parsed.name}",
        )
        check(
            "its rows keep names and amounts",
            [(row.material_name, row.amount) for row in excel_parsed.rows]
            == [
                ("Silica", 25.0),
                ("Custer Feldspar", 30.0),
                ("Whiting", 20.0),
                ("EPK Kaolin", 15.0),
                ("Cobalt Oxide", 2.0),
            ]
            and all(row.unit == PERCENT for row in excel_parsed.rows),
            str([(row.material_name, row.amount, row.unit) for row in excel_parsed.rows]),
        )
        check(
            "the Total line is skipped, not imported",
            [row.reason for row in excel_parsed.skipped] == ["total line"]
            and sum(row.amount for row in excel_parsed.rows) == 92.0,
            str([(line.line_no, line.reason) for line in excel_parsed.skipped]),
        )

        print("== an Excel 97-2003 .xls recipe workbook ==")
        legacy_path = Path(__file__).resolve().parent / "fixtures" / "recipes_excel.xls"
        legacy_table, legacy_columns, legacy_parsed = parse_recipe_file(legacy_path)
        check(
            "the .xls recipe workbook picks its table sheet",
            legacy_table.sheet_name == "Glaze"
            and legacy_table.available_sheets == ["Notes", "Glaze"]
            and legacy_columns == (0, 1)
            and legacy_parsed.name == "recipes_excel",
            f"sheet={legacy_table.sheet_name} sheets={legacy_table.available_sheets} "
            f"columns={legacy_columns} name={legacy_parsed.name}",
        )
        check(
            "its rows keep names and amounts",
            [(row.material_name, row.amount) for row in legacy_parsed.rows]
            == [
                ("Silica", 25.0),
                ("Custer Feldspar", 30.0),
                ("Whiting", 20.0),
                ("EPK Kaolin", 15.0),
                ("Cobalt Oxide", 2.0),
            ]
            and all(row.unit == PERCENT for row in legacy_parsed.rows),
            str([(row.material_name, row.amount, row.unit) for row in legacy_parsed.rows]),
        )
        check(
            "the .xls Total line is skipped, not imported",
            [row.reason for row in legacy_parsed.skipped] == ["total line"]
            and sum(row.amount for row in legacy_parsed.rows) == 92.0,
            str([(line.line_no, line.reason) for line in legacy_parsed.skipped]),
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

        book_dialog = ImportRecipeDialog(cache)
        dialog_module.QFileDialog.getOpenFileName = lambda *_args, **_kwargs: (str(book), "")
        book_dialog._on_import_table()
        check(
            "the worksheet picker lists the workbook's sheets",
            not book_dialog._sheet_row.isHidden() and book_dialog.sheet_combo.count() == 3,
            f"{book_dialog.sheet_combo.count()} sheets, hidden={book_dialog._sheet_row.isHidden()}",
        )
        check(
            "the worksheet picker starts on the sheet that was read",
            book_dialog.sheet_combo.currentText() == "Recipe",
            book_dialog.sheet_combo.currentText(),
        )
        book_dialog.sheet_combo.setCurrentText("Other")
        check(
            "choosing another worksheet refills the preview",
            [book_dialog.preview.cellWidget(row, 0).current_text() for row in range(book_dialog.preview.rowCount())]
            == ["Feldspar", "Silica"],
            str([book_dialog.preview.cellWidget(row, 0).current_text() for row in range(book_dialog.preview.rowCount())]),
        )

        legacy_dialog = ImportRecipeDialog(cache)
        captured_filters: list[str] = []

        def choose_legacy(*args, **_kwargs):
            captured_filters.extend(str(arg) for arg in args if isinstance(arg, str))
            return (str(legacy_path), "")

        dialog_module.QFileDialog.getOpenFileName = choose_legacy
        legacy_dialog._on_import_table()
        check(
            "an .xls recipe table loads in the dialog preview",
            legacy_dialog.preview.rowCount() == 5
            and legacy_dialog.sheet_combo.count() == 2
            and legacy_dialog.sheet_combo.currentText() == "Glaze",
            f"rows={legacy_dialog.preview.rowCount()} "
            f"sheets={legacy_dialog.sheet_combo.count()} "
            f"current={legacy_dialog.sheet_combo.currentText()!r}",
        )
        check(
            "the recipe table file picker filter offers .xls",
            any("*.xls" in text for text in captured_filters),
            str(captured_filters),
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

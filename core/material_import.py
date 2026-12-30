"""
Bulk material import from a spreadsheet or CSV.

Why this exists: the app already seeds ~90 common materials, but every real
studio accumulates its own supplier analyses -- a data sheet saved as CSV, an
old Excel sheet of ferrofrit percentages, the bundled Ceramic_materials.xlsx.
Retyping those into the Add Material form is the slowest and most error-prone
way to get them in, and a mistyped oxide silently changes every UMF, COE and
cone estimate computed from that material afterwards.

Two deliberate constraints:

* Standard library only. There is no openpyxl or xlrd dependency here (and
  adding one for a single import path would be a poor trade), so .xlsx is
  read directly (a zip of XML parts) and .xls through core.xls_reader (an OLE2
  compound document holding a BIFF8 workbook stream).
* Nothing is written here. `read_table` / `guess_mapping` / `build_materials`
  produce values and a list of issues; `plan_import` decides what would be
  created or updated against the current library; `apply_plan` is the one
  function that writes, through core.models' existing add/update calls.

Numbers are treated strictly: a cell that is not a number (or a percentage with
a trailing % sign) becomes an `ImportIssue` naming the row, rather than being
coerced to 0. A 0 would be indistinguishable from a real "none of this oxide"
and would quietly poison the chemistry.
"""

from __future__ import annotations

import csv
import io
import math
import re
import sqlite3
import sys
import zipfile
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Callable, Optional
from xml.etree import ElementTree

from core.inventory_ledger import record_stock_edit
from core.models import (
    Material,
    add_material,
    list_inventory,
    list_materials,
    update_material,
)
from core.xls_reader import (
    read_sheets as read_xls_sheets,
    sheet_names as xls_sheet_names,
)

# Canonical oxide symbols a column header may name. FeO/MnO2/SO3 are included
# because supplier sheets quote them even though the seed data mostly doesn't.
OXIDE_SYMBOLS: tuple[str, ...] = (
    "SiO2", "Al2O3", "B2O3", "CaO", "MgO", "K2O", "Na2O", "Li2O", "ZnO",
    "BaO", "SrO", "PbO", "Fe2O3", "FeO", "TiO2", "ZrO2", "MnO", "MnO2",
    "CuO", "CoO", "NiO", "Cr2O3", "SnO2", "P2O5", "SO3",
)

# Non-oxide columns the mapper understands. Keys are the values stored in the
# mapping dict; values are what the dialog shows.
FIELD_LABELS: dict[str, str] = {
    "name": "Name",
    "category": "Category",
    "aliases": "Aliases",
    "loi": "LOI",
    "cost_per_unit": "Cost",
    "cost_unit": "Cost unit",
    "stock": "Stock amount (e.g. 10 lb)",
}
IGNORE = "ignore"

# Header text that maps to each field. Compared after normalize_header(), which
# lower-cases and collapses punctuation/spacing, so "Material Name" and
# "material_name" both arrive as "material name".
_FIELD_SYNONYMS: dict[str, tuple[str, ...]] = {
    "name": ("name", "material", "material name", "raw material", "material or name"),
    "category": ("category", "type", "group", "material type"),
    "aliases": ("aliases", "alias", "synonyms", "aka", "also known as"),
    "loi": ("loi", "loss on ignition", "loi pct", "loi percent"),
    "cost_per_unit": ("cost", "price", "cost per lb", "cost per unit", "price per lb", "cost lb"),
    "cost_unit": ("cost unit", "price unit", "cost units"),
    "stock": ("amount", "stock", "stock amount", "quantity", "qty", "on hand"),
}

_STOCK_AMOUNT_RE = re.compile(r"^\s*(\d+(?:[.,]\d+)?)\s*([A-Za-z.]*)\s*$")
_STOCK_UNITS: dict[str, str] = {
    "": "lb",
    "lb": "lb",
    "lbs": "lb",
    "pound": "lb",
    "pounds": "lb",
    "oz": "oz",
    "ounce": "oz",
    "ounces": "oz",
    "g": "g",
    "gram": "g",
    "grams": "g",
    "kg": "kg",
    "kilogram": "kg",
    "kilograms": "kg",
}


def parse_stock_amount(text: str) -> Optional[tuple[float, str]]:
    """Parse a stock amount such as "10 lb", "5 lb." or "16 oz".

    Returns (quantity, unit), with a missing unit read as lb, or None when the
    text is not a non-negative number with a supported unit.
    """
    match = _STOCK_AMOUNT_RE.match((text or "").strip())
    if not match:
        return None
    quantity = _to_float(match.group(1))
    if quantity is None:
        return None
    unit = _STOCK_UNITS.get(match.group(2).lower().strip("."))
    if unit is None:
        return None
    return quantity, unit

def bundled_materials_path() -> Path:
    """The bundled Ceramic_materials.xlsx: beside the source, or inside the packaged copy."""
    if getattr(sys, "frozen", False):
        bundled = getattr(sys, "_MEIPASS", None)
        base = Path(bundled or Path(sys.executable).parent)
    else:
        base = Path(__file__).resolve().parent.parent
    return base / "Ceramic_materials.xlsx"


_XLSX_NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_REL_NS = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
_PKG_REL_NS = "{http://schemas.openxmlformats.org/package/2006/relationships}"
_COLUMN_RE = re.compile(r"^([A-Z]+)")
_CELL_REF_RE = re.compile(r"^([A-Z]+)(\d+)$")
_MERGE_REF_RE = re.compile(r"^([A-Z]+)(\d+):([A-Z]+)(\d+)$")
# Built-in Excel number formats that show a date or a time.
_DATE_FORMAT_IDS = set(range(14, 23)) | set(range(27, 37)) | set(range(45, 48))


@dataclass
class Table:
    """A sheet read into memory: the header row plus the data rows.

    Rows are padded to the header width so a mapper can index every column
    without bounds checks; a short trailing row simply has empty strings.
    """

    headers: list[str]
    rows: list[list[str]]
    source_name: str = ""
    first_row_number: int = 2  # spreadsheet row of rows[0]; 1 when there is no header
    title: str = ""  # a single title row above the header, when there is one
    sheet_name: str = ""  # the worksheet this table came from, for .xlsx/.xls
    available_sheets: list[str] = field(default_factory=list)


@dataclass
class ImportIssue:
    """One row that could not be turned into a material, and why."""

    row_number: int  # spreadsheet row (row 1 is the header when there is one)
    name: str
    problem: str


def group_issues_by_row(
    issues: list[ImportIssue],
) -> list[tuple[int, str, list[str]]]:
    """(row_number, name, problems) with one entry per spreadsheet row."""
    problems_by_row: dict[int, list[str]] = {}
    names_by_row: dict[int, str] = {}
    order: list[int] = []
    for issue in issues:
        if issue.row_number not in problems_by_row:
            problems_by_row[issue.row_number] = []
            names_by_row[issue.row_number] = issue.name
            order.append(issue.row_number)
        problems_by_row[issue.row_number].append(issue.problem)
    return [
        (row, names_by_row[row], problems_by_row[row]) for row in order
    ]


@dataclass
class ImportPlan:
    """What an import would do, before anything is written."""

    to_create: list[Material] = field(default_factory=list)
    to_update: list[tuple[Material, Material]] = field(default_factory=list)  # (existing, incoming)
    skipped: list[str] = field(default_factory=list)  # names already present in add mode
    issues: list[ImportIssue] = field(default_factory=list)


@dataclass
class ApplyResult:
    created: list[str] = field(default_factory=list)
    updated: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)


# -----------------------------------------------------------------------
# Reading
# -----------------------------------------------------------------------

def normalize_header(text: str) -> str:
    """Lower-case, strip punctuation and collapse spaces for header matching."""
    lowered = re.sub(r"[^a-z0-9]+", " ", (text or "").strip().lower())
    return re.sub(r"\s+", " ", lowered).strip()


def _to_float(text: str) -> Optional[float]:
    """Parse a numeric cell, or None when it isn't one.

    Accepts an optional trailing `%`, thousands separators, and a decimal
    comma ("68,2") -- all things supplier spreadsheets actually contain.
    Anything else (an empty cell, "n/a", "<0.1", a units label) is None, and
    the caller turns that into an issue rather than a zero.
    """
    clean = (text or "").strip().replace("%", "").replace(" ", "")
    if not clean:
        return None
    if "," in clean and "." in clean:
        clean = clean.replace(",", "")
    elif re.fullmatch(r"[+-]?\d{1,3}(?:,\d{3})+", clean):
        clean = clean.replace(",", "")
    elif re.fullmatch(r"[+-]?\d+,\d+", clean):
        clean = clean.replace(",", ".")
    try:
        number = float(clean)
    except ValueError:
        return None
    return number if math.isfinite(number) else None


def _delimiter(sample: str) -> str:
    try:
        return csv.Sniffer().sniff(sample, delimiters=",;\t").delimiter
    except csv.Error:
        return ","


def _decode_text_file(raw: bytes) -> str:
    """Decode a CSV/text file saved by Excel, Notepad or a supplier's tool.

    UTF-8 (with or without a byte-order mark) comes first, then a UTF-16 file
    with its own mark, then the Windows code page Excel writes on a US/UK
    machine, then Latin-1 as a last resort so odd bytes do not stop the
    import.
    """
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        encodings = ("utf-16",)
    else:
        encodings = ("utf-8-sig", "cp1252", "latin-1")
    for encoding in encodings:
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise ValueError("That file is not readable text")


def _read_csv(path: Path) -> list[list[str]]:
    text = _decode_text_file(path.read_bytes())
    if not text.strip():
        raise ValueError("That file is empty")
    reader = csv.reader(io.StringIO(text), delimiter=_delimiter(text[:4096]))
    return [list(row) for row in reader]


def _column_index(reference: str) -> int:
    """'C7' -> 2 (zero-based column)."""
    match = _COLUMN_RE.match(reference or "")
    if not match:
        return 0
    index = 0
    for char in match.group(1):
        index = index * 26 + (ord(char) - ord("A") + 1)
    return index - 1


def _xlsx_shared_strings(archive: zipfile.ZipFile, names: set[str]) -> list[str]:
    if "xl/sharedStrings.xml" not in names:
        return []  # some writers emit inline strings only
    try:
        root = ElementTree.fromstring(archive.read("xl/sharedStrings.xml"))
    except (ElementTree.ParseError, KeyError, zipfile.BadZipFile, EOFError) as exc:
        raise ValueError("That .xlsx file isn't a readable workbook") from exc
    strings = []
    for item in root.findall(f"{_XLSX_NS}si"):
        # Read the text itself and rich-text runs, but not the phonetic guide
        # (rPh), which repeats the sound of East Asian text and is not a name.
        parts: list[str] = []
        for child in item:
            if child.tag == f"{_XLSX_NS}t":
                parts.append(child.text or "")
            elif child.tag == f"{_XLSX_NS}r":
                parts.extend(node.text or "" for node in child.iter(f"{_XLSX_NS}t"))
        strings.append("".join(parts))
    return strings


def _xlsx_sheet_paths(archive: zipfile.ZipFile, names: set[str]) -> list[tuple[str, str]]:
    """[(worksheet name, zip path)] in workbook order."""
    rels: dict[str, str] = {}
    if "xl/_rels/workbook.xml.rels" in names:
        try:
            rel_root = ElementTree.fromstring(archive.read("xl/_rels/workbook.xml.rels"))
            for rel in rel_root.findall(f"{_PKG_REL_NS}Relationship"):
                rid = rel.get("Id")
                target = rel.get("Target", "")
                if not rid or not target:
                    continue
                if target.startswith("/"):
                    rels[rid] = target.lstrip("/")
                elif target.startswith("xl/"):
                    rels[rid] = target
                else:
                    rels[rid] = "xl/" + target
        except (ElementTree.ParseError, KeyError, zipfile.BadZipFile, EOFError):
            rels = {}
    sheets: list[tuple[str, str]] = []
    if "xl/workbook.xml" in names:
        try:
            workbook = ElementTree.fromstring(archive.read("xl/workbook.xml"))
            for sheet in workbook.iter(f"{_XLSX_NS}sheet"):
                name = sheet.get("name") or f"Sheet {len(sheets) + 1}"
                path = rels.get(sheet.get(f"{_REL_NS}id") or "")
                if path in names:
                    sheets.append((name, path))
        except (ElementTree.ParseError, KeyError, zipfile.BadZipFile, EOFError):
            sheets = []
    if not sheets:
        candidates = sorted(
            name for name in names if name.startswith("xl/worksheets/") and name.endswith(".xml")
        )
        sheets = [(f"Sheet {index + 1}", name) for index, name in enumerate(candidates)]
    if not sheets:
        raise ValueError("That .xlsx file has no worksheets")
    return sheets


def _is_date_format_code(code: str) -> bool:
    """True when a custom number format shows a date or time, not a number."""
    stripped = re.sub(r'"[^"]*"', "", code or "")
    stripped = re.sub(r"\[[^\]]*\]", "", stripped)
    stripped = re.sub(r"\\.", "", stripped)
    return bool(re.search(r"[ymdhs]", stripped, re.IGNORECASE))


def _xlsx_date_styles(archive: zipfile.ZipFile, names: set[str]) -> list[bool]:
    """One flag per cell style: True when that style shows a date or time."""
    if "xl/styles.xml" not in names:
        return []
    try:
        root = ElementTree.fromstring(archive.read("xl/styles.xml"))
    except (ElementTree.ParseError, KeyError, zipfile.BadZipFile, EOFError):
        return []
    custom: dict[int, str] = {}
    for node in root.iter(f"{_XLSX_NS}numFmt"):
        try:
            custom[int(node.get("numFmtId", "-1"))] = node.get("formatCode", "")
        except ValueError:
            continue
    cell_xfs = root.find(f"{_XLSX_NS}cellXfs")
    if cell_xfs is None:
        return []
    flags: list[bool] = []
    for xf in cell_xfs.findall(f"{_XLSX_NS}xf"):
        try:
            num_id = int(xf.get("numFmtId", "0"))
        except ValueError:
            num_id = 0
        if num_id in _DATE_FORMAT_IDS:
            flags.append(True)
        elif num_id in custom:
            flags.append(_is_date_format_code(custom[num_id]))
        else:
            flags.append(False)
    return flags


def _excel_date_text(serial: float, date1904: bool = False) -> str:
    """An Excel date serial as an ISO date, with a time when one is stored."""
    base = date(1904, 1, 1) if date1904 else date(1899, 12, 30)
    whole = math.floor(serial)
    fraction = serial - whole
    try:
        day = base + timedelta(days=whole)
    except OverflowError:
        return f"{serial:g}"
    if fraction > 0.0001:
        minutes = round(fraction * 24 * 60)
        return f"{day.isoformat()} {minutes // 60:02d}:{minutes % 60:02d}"
    return day.isoformat()


def _cell_position(reference: str) -> tuple[int, int]:
    """'C7' -> (row 7, column index 2), both zero-based row is returned as 1-based."""
    match = _CELL_REF_RE.match(reference or "")
    if not match:
        return 0, 0
    return int(match.group(2)), _column_index(reference)


def _read_xlsx_sheet(
    archive: zipfile.ZipFile,
    sheet_path: str,
    shared: list[str],
    date_styles: list[bool],
    date1904: bool,
) -> list[list[str]]:
    root = ElementTree.fromstring(archive.read(sheet_path))
    grid: dict[int, dict[int, str]] = {}
    next_row = 1
    for row in root.iter(f"{_XLSX_NS}row"):
        try:
            row_no = int(row.get("r", ""))
        except ValueError:
            row_no = next_row
        next_row = row_no + 1
        next_col = 0
        for cell in row.findall(f"{_XLSX_NS}c"):
            index = _column_index(cell.get("r", "")) if cell.get("r") else next_col
            next_col = index + 1
            kind = cell.get("t")
            value_node = cell.find(f"{_XLSX_NS}v")
            if kind == "inlineStr":
                inline = cell.find(f"{_XLSX_NS}is")
                text = "" if inline is None else "".join(
                    node.text or "" for node in inline.iter(f"{_XLSX_NS}t")
                )
            elif kind == "s" and value_node is not None:
                try:
                    text = shared[int(value_node.text or "0")]
                except (IndexError, ValueError):
                    text = ""
            else:
                text = value_node.text if value_node is not None else ""
                if kind in (None, "n") and (text or "").strip():
                    try:
                        style_index = int(cell.get("s", "-1"))
                    except ValueError:
                        style_index = -1
                    if 0 <= style_index < len(date_styles) and date_styles[style_index]:
                        try:
                            text = _excel_date_text(float(text), date1904)
                        except ValueError:
                            pass
            grid.setdefault(row_no, {})[index] = (text or "").strip()

    # A merged block holds its value in the top-left cell only; copy it to
    # every cell the block covers, so each row reads the value it sits under.
    for merge in root.iter(f"{_XLSX_NS}mergeCell"):
        match = _MERGE_REF_RE.match(merge.get("ref", ""))
        if not match:
            continue
        start_row, start_col = _cell_position(match.group(1) + match.group(2))
        end_row, end_col = _cell_position(match.group(3) + match.group(4))
        value = grid.get(start_row, {}).get(start_col, "")
        if not value:
            continue
        for row_no in range(start_row, end_row + 1):
            for col_no in range(start_col, end_col + 1):
                grid.setdefault(row_no, {}).setdefault(col_no, value)
                if not grid[row_no][col_no]:
                    grid[row_no][col_no] = value

    max_row = max(grid) if grid else 0
    rows: list[list[str]] = []
    for row_no in range(1, max_row + 1):
        values = grid.get(row_no, {})
        width = max(values) + 1 if values else 0
        rows.append([values.get(index, "") for index in range(width)])
    return rows


def _xlsx_date1904(archive: zipfile.ZipFile, names: set[str]) -> bool:
    if "xl/workbook.xml" not in names:
        return False
    try:
        workbook = ElementTree.fromstring(archive.read("xl/workbook.xml"))
    except (ElementTree.ParseError, KeyError, zipfile.BadZipFile, EOFError):
        return False
    props = workbook.find(f"{_XLSX_NS}workbookPr")
    return props is not None and props.get("date1904") in ("1", "true", "True")


def _choose_table_sheet(
    sheet_names: list[str],
    load_rows: Callable[[str], list[list[str]]],
    sheet: Optional[str],
    kind: str,
) -> tuple[list[list[str]], str, list[str]]:
    """Read the requested sheet, or the first one that looks like a table."""
    if not sheet_names:
        raise ValueError(f"That .{kind} file has no worksheets")
    if sheet is not None:
        match = next((name for name in sheet_names if name == sheet), None)
        if match is None:
            match = next(
                (name for name in sheet_names if name.casefold() == sheet.casefold()),
                None,
            )
        if match is None:
            raise ValueError(f"That .{kind} file has no worksheet named {sheet!r}")
        choices = [match]
    else:
        choices = sheet_names
    first_rows: list[list[str]] | None = None
    first_name = sheet_names[0]
    for name in choices:
        rows = load_rows(name)
        if first_rows is None:
            first_rows, first_name = rows, name
        width = max((len(row) for row in rows), default=0)
        non_empty_cols = max(
            (sum(1 for cell in row if cell.strip()) for row in rows), default=0
        )
        non_empty_rows = sum(1 for row in rows if any(cell.strip() for cell in row))
        if width >= 2 and non_empty_cols >= 2 and non_empty_rows >= 2:
            return rows, name, sheet_names
    return first_rows or [], first_name, sheet_names


def _xlsx_choose_sheet(path: Path, sheet: Optional[str]) -> tuple[list[list[str]], str, list[str]]:
    """Read the requested worksheet, or the first one that looks like a table."""
    try:
        archive = zipfile.ZipFile(path)
    except zipfile.BadZipFile as exc:
        raise ValueError("That file isn't a readable .xlsx workbook") from exc
    with archive:
        names = set(archive.namelist())
        sheets = _xlsx_sheet_paths(archive, names)
        sheet_paths = dict(sheets)
        shared = _xlsx_shared_strings(archive, names)
        date_styles = _xlsx_date_styles(archive, names)
        date1904 = _xlsx_date1904(archive, names)

        def load_rows(name: str) -> list[list[str]]:
            try:
                return _read_xlsx_sheet(
                    archive, sheet_paths[name], shared, date_styles, date1904
                )
            except (ElementTree.ParseError, KeyError, zipfile.BadZipFile, EOFError) as exc:
                raise ValueError("That .xlsx file isn't a readable workbook") from exc

        return _choose_table_sheet(
            [name for name, _path in sheets], load_rows, sheet, "xlsx"
        )


def _xls_choose_sheet(path: Path, sheet: Optional[str]) -> tuple[list[list[str]], str, list[str]]:
    """Read the requested .xls worksheet, or the first table-looking one."""
    rows_by_name = {item.name: item.rows for item in read_xls_sheets(path)}
    return _choose_table_sheet(
        list(rows_by_name), rows_by_name.__getitem__, sheet, "xls"
    )


def list_sheets(path: Path | str) -> list[str]:
    """Worksheet names of an .xlsx/.xls file, in workbook order; [] for other files."""
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix == ".xls":
        return xls_sheet_names(path)
    if suffix != ".xlsx":
        return []
    try:
        with zipfile.ZipFile(path) as archive:
            return [name for name, _path in _xlsx_sheet_paths(archive, set(archive.namelist()))]
    except (zipfile.BadZipFile, ValueError):
        return []


def _looks_like_data_row(row: list[str]) -> bool:
    return any(_to_float(cell) is not None for cell in row if cell)


def read_table(path: Path | str, sheet: Optional[str] = None) -> Table:
    """Read a .csv/.txt, .xlsx or .xls file into a Table.

    Blank leading rows are skipped. The first row with content is the header
    unless it contains a number, which means the table has no header row: all
    rows are then data and first_row_number is 1. A single-value row above a
    real header (a merged title, for example) is kept as `title`. For .xlsx
    and .xls, `sheet` picks a worksheet by name; with None the first worksheet
    that looks like a table is used.
    """
    path = Path(path)
    suffix = path.suffix.lower()
    sheet_name = ""
    sheet_names: list[str] = []
    if suffix in (".csv", ".txt", ".tsv"):
        raw_rows = _read_csv(path)
    elif suffix == ".xlsx":
        raw_rows, sheet_name, sheet_names = _xlsx_choose_sheet(path, sheet)
    elif suffix == ".xls":
        raw_rows, sheet_name, sheet_names = _xls_choose_sheet(path, sheet)
    else:
        raise ValueError("Only .csv, .xlsx and .xls files can be imported")
    raw_rows = [[(cell or "").strip() for cell in row] for row in raw_rows]
    while raw_rows and not any(raw_rows[0]):
        raw_rows.pop(0)
    if not raw_rows:
        raise ValueError("That file has no rows")
    width = max(len(row) for row in raw_rows)
    if width == 0:
        raise ValueError("That file has no rows")

    def padded(row: list[str]) -> list[str]:
        return (row + [""] * width)[:width]

    title = ""
    if _looks_like_data_row(raw_rows[0]):
        # No header row: the first row is data like every other.
        headers = [""] * width
        data_rows = raw_rows
        first_row_number = 1
    else:
        start = 0
        first_values = {cell for cell in raw_rows[0] if cell}
        if (
            len(first_values) == 1
            and len(raw_rows) > 1
            and not _looks_like_data_row(raw_rows[1])
            and len({cell for cell in raw_rows[1] if cell}) >= 2
        ):
            title = next(iter(first_values))
            start = 1
        headers = padded(raw_rows[start])
        data_rows = raw_rows[start + 1:]
        first_row_number = start + 2
    rows = [padded(row) for row in data_rows]
    return Table(
        headers=headers,
        rows=rows,
        source_name=path.name,
        first_row_number=first_row_number,
        title=title,
        sheet_name=sheet_name,
        available_sheets=sheet_names,
    )


# -----------------------------------------------------------------------
# Mapping
# -----------------------------------------------------------------------

def _oxide_in_header(header: str) -> Optional[str]:
    """The oxide symbol a header names, if any.

    Exact (normalized) match first; then a symbol appearing as its own token,
    so "SiO2 %" and "Silica (SiO2)" both map to SiO2 while "ZrSiO4" does not
    accidentally match SiO2.
    """
    normalized = normalize_header(header).replace(" ", "").upper()
    for symbol in OXIDE_SYMBOLS:
        if normalized == symbol.upper():
            return symbol
    for symbol in OXIDE_SYMBOLS:
        if re.search(rf"(?<![A-Z0-9]){re.escape(symbol.upper())}(?![A-Z0-9])", normalized):
            return symbol
    return None


def guess_mapping(
    headers: list[str],
    rows: Optional[list[list[str]]] = None,
    guess_stock: bool = False,
) -> dict[int, str]:
    """Best guess at what each column holds; `IGNORE` where unsure.

    A field is only assigned to the first matching column -- two "Cost"
    columns shouldn't both write the same field. When the headers name no
    Name column and `rows` is given, the first unmapped column whose filled
    cells are mostly text becomes Name. Oxide columns cannot be guessed from
    data alone, so they still need a readable header. `guess_stock` maps an
    Amount/Stock column to stock only for lists that carry stock amounts.
    """
    mapping: dict[int, str] = {}
    used: set[str] = set()
    for index, header in enumerate(headers):
        normalized = normalize_header(header)
        assigned = IGNORE
        available = [
            (field_name, synonyms)
            for field_name, synonyms in _FIELD_SYNONYMS.items()
            if field_name not in used and (guess_stock or field_name != "stock")
        ]
        # An exact header name wins over a longer, less specific field, so
        # "Cost unit" is the unit and not the Cost column whose name it starts
        # with. Then a header that continues after a synonym ("material name
        # (required)", "cost per lb usd") takes the longest matching synonym.
        for field_name, synonyms in available:
            if normalized in synonyms:
                assigned = field_name
                break
        if assigned == IGNORE and normalized:
            best_length = 0
            for field_name, synonyms in available:
                for word in synonyms:
                    if normalized.startswith(word + " ") and len(word) > best_length:
                        assigned = field_name
                        best_length = len(word)
        if assigned == IGNORE:
            oxide = _oxide_in_header(header)
            if oxide is not None and oxide not in used:
                assigned = oxide
        if assigned != IGNORE:
            used.add(assigned)
        mapping[index] = assigned
    if "name" not in used and rows:
        for index in range(len(headers)):
            if mapping.get(index, IGNORE) != IGNORE:
                continue
            cells = [
                row[index].strip()
                for row in rows
                if index < len(row) and row[index].strip()
            ]
            if not cells:
                continue
            text_cells = sum(1 for cell in cells if _to_float(cell) is None)
            if text_cells * 2 >= len(cells):
                mapping[index] = "name"
                break
    return mapping


# -----------------------------------------------------------------------
# Building materials
# -----------------------------------------------------------------------

def build_materials(
    table: Table,
    mapping: dict[int, str],
    source_name: str = "",
) -> tuple[list[Material], list[ImportIssue]]:
    """Turn mapped rows into Materials, reporting rows that can't be used.

    A row is skipped as blank when every cell is empty. Anything else that
    can't be understood -- no name, a non-numeric oxide cell -- becomes an
    issue and that material is left out entirely rather than saved partially.
    """
    file_label = source_name or table.source_name or "the imported file"
    materials: list[Material] = []
    issues: list[ImportIssue] = []
    seen_names: dict[str, int] = {}

    name_column = next((index for index, value in mapping.items() if value == "name"), None)
    if name_column is None:
        return [], [ImportIssue(1, "", "No column is mapped to Name -- nothing can be imported")]

    for offset, row in enumerate(table.rows):
        row_number = table.first_row_number + offset
        if not any(cell.strip() for cell in row):
            continue
        name = row[name_column].strip() if name_column < len(row) else ""
        if not name:
            issues.append(ImportIssue(row_number, "", "Row has no material name"))
            continue
        key = name.casefold()
        if key in seen_names:
            issues.append(
                ImportIssue(
                    row_number,
                    name,
                    f"Duplicate material name (first seen on row {seen_names[key]})",
                )
            )
            continue
        oxides: dict[str, float] = {}
        aliases: list[str] = []
        category = "other"
        loi: Optional[float] = None
        cost: Optional[float] = None
        cost_unit = "lb"
        stock: Optional[tuple[float, str]] = None
        provided: set[str] = set()
        row_ok = True

        for index, value in mapping.items():
            if value == IGNORE or index >= len(row):
                continue
            text = row[index].strip()
            if not text:
                continue
            provided.add(value)
            if value in FIELD_LABELS:
                if value == "category":
                    category = text
                elif value == "aliases":
                    aliases = [part.strip() for part in re.split(r"[,;/]", text) if part.strip()]
                elif value == "cost_unit":
                    cost_unit = text
                elif value == "stock":
                    parsed = parse_stock_amount(text)
                    if parsed is None:
                        issues.append(
                            ImportIssue(
                                row_number,
                                name,
                                f"Stock amount is not a number with a unit: {text!r}",
                            )
                        )
                        row_ok = False
                    else:
                        stock = parsed
                elif value in ("loi", "cost_per_unit"):
                    number = _to_float(text)
                    if number is None:
                        issues.append(
                            ImportIssue(row_number, name, f"{FIELD_LABELS[value]} is not a number: {text!r}")
                        )
                        row_ok = False
                    elif number < 0:
                        issues.append(
                            ImportIssue(row_number, name, f"{FIELD_LABELS[value]} is negative: {number:g}")
                        )
                        row_ok = False
                    elif value == "loi":
                        loi = number
                    else:
                        cost = number
                continue
            # Otherwise the mapping names an oxide.
            number = _to_float(text)
            if number is None:
                issues.append(ImportIssue(row_number, name, f"{value} is not a number: {text!r}"))
                row_ok = False
                continue
            if number < 0:
                issues.append(ImportIssue(row_number, name, f"{value} is negative: {number:g}"))
                row_ok = False
                continue
            oxides[value] = number

        if not row_ok:
            continue
        seen_names[key] = row_number

        material = Material(
            id=None,
            name=name,
            aliases=aliases,
            category=category or "other",
            oxide_analysis=oxides,
            loi=loi,
            cost_per_unit=cost,
            cost_unit=cost_unit or "lb",
            usage_count=0,
            source_notes=f"Imported from {file_label} (row {row_number})",
            # Same rule as manual entry: imported data is unconfirmed until
            # someone checks it against the supplier's own sheet.
            verified=False,
        )
        # Which fields the row actually supplied, so an update import can keep
        # the existing value of a field the sheet does not carry.
        material._import_carried_fields = frozenset(provided)
        if stock is not None:
            material._import_stock_quantity = stock[0]
            material._import_stock_unit = stock[1]
        materials.append(material)
    return materials, issues


# -----------------------------------------------------------------------
# Planning and applying
# -----------------------------------------------------------------------

def _material_lookup(
    existing: list[Material],
) -> tuple[dict[str, Material], dict[str, Material]]:
    by_name = {material.name.strip().casefold(): material for material in existing}
    by_alias: dict[str, Material] = {}
    for material in existing:
        for alias in material.aliases:
            key = alias.strip().casefold()
            if key and key not in by_name:
                by_alias.setdefault(key, material)
    return by_name, by_alias


def _match_material(
    incoming: Material,
    by_name: dict[str, Material],
    by_alias: dict[str, Material],
) -> Optional[Material]:
    key = incoming.name.strip().casefold()
    return by_name.get(key) or by_alias.get(key)


def plan_import(
    imported: list[Material],
    existing: list[Material],
    mode: str = "add",
) -> ImportPlan:
    """Decide what an import would create, update or skip.

    `mode="add"` skips any name that already exists (case-insensitive), so
    re-importing a corrected sheet never overwrites hand-edited data by
    accident. `mode="update"` matches existing materials by name and reports
    them as (existing, incoming) pairs; the existing row's name, usage count
    and verified flag are always kept -- see `merged_material`.
    """
    if mode not in ("add", "update"):
        raise ValueError("mode must be 'add' or 'update'")
    by_name, by_alias = _material_lookup(existing)
    plan = ImportPlan()
    for incoming in imported:
        match = _match_material(incoming, by_name, by_alias)
        if match is None:
            plan.to_create.append(incoming)
        elif mode == "update":
            plan.to_update.append((match, incoming))
        else:
            plan.skipped.append(incoming.name)
    return plan


def merged_material(existing: Material, incoming: Material) -> Material:
    """The existing row after an update-mode import.

    The identity of the row is kept -- same id, same (canonical) name, same
    usage ranking, same verified flag -- because an import is a data refresh,
    not a rename or a promotion. Its chemistry is replaced by the imported
    sheet (that is the point), while a field the sheet doesn't carry keeps its
    old value. Aliases are unioned rather than replaced, since the old ones
    were curated by hand.
    """
    aliases = list(existing.aliases)
    lowered = {alias.strip().casefold() for alias in aliases}
    for alias in incoming.aliases:
        if alias.strip().casefold() not in lowered:
            aliases.append(alias)
            lowered.add(alias.strip().casefold())
    carried = getattr(incoming, "_import_carried_fields", None)
    if carried is not None and "category" not in carried:
        category = existing.category
    else:
        category = incoming.category or existing.category
    if incoming.cost_per_unit is not None:
        cost = incoming.cost_per_unit
        cost_unit = incoming.cost_unit or existing.cost_unit
    else:
        cost = existing.cost_per_unit
        cost_unit = existing.cost_unit
    return Material(
        id=existing.id,
        name=existing.name,
        aliases=aliases,
        category=category,
        oxide_analysis=dict(incoming.oxide_analysis) if incoming.oxide_analysis else dict(existing.oxide_analysis),
        loi=incoming.loi if incoming.loi is not None else existing.loi,
        cost_per_unit=cost,
        cost_unit=cost_unit,
        usage_count=existing.usage_count,
        source_notes=existing.source_notes or incoming.source_notes,
        verified=existing.verified,
    )


def merged_updates(plan: ImportPlan) -> list[Material]:
    """The merged materials that update-mode rows write."""
    return [
        merged_material(existing, incoming) for existing, incoming in plan.to_update
    ]


def written_materials(plan: ImportPlan) -> list[Material]:
    """The materials that applying `plan` writes, after update merges."""
    return list(plan.to_create) + merged_updates(plan)


def describe_changes(existing: Material, incoming: Material) -> list[str]:
    """One line per difference an update-mode import would make."""
    merged = merged_material(existing, incoming)
    changes: list[str] = []
    for oxide in sorted(set(existing.oxide_analysis) | set(merged.oxide_analysis)):
        before = existing.oxide_analysis.get(oxide)
        after = merged.oxide_analysis.get(oxide)
        if before == after:
            continue
        changes.append(f"{oxide}: {before if before is not None else '—'} -> {after if after is not None else '—'}")
    if existing.loi != merged.loi:
        changes.append(f"LOI: {existing.loi if existing.loi is not None else '—'} -> {merged.loi if merged.loi is not None else '—'}")
    if existing.cost_per_unit != merged.cost_per_unit or existing.cost_unit != merged.cost_unit:
        changes.append(f"Cost: {existing.cost_per_unit if existing.cost_per_unit is not None else '—'} -> {merged.cost_per_unit if merged.cost_per_unit is not None else '—'} {merged.cost_unit}")
    if existing.category != merged.category:
        changes.append(f"Category: {existing.category} -> {merged.category}")
    if existing.aliases != merged.aliases:
        changes.append(f"Aliases: {'; '.join(existing.aliases) or '—'} -> {'; '.join(merged.aliases)}")
    return changes


def _stock_amount(material: Material) -> Optional[tuple[float, str]]:
    quantity = getattr(material, "_import_stock_quantity", None)
    if quantity is None or quantity <= 0:
        return None
    unit = getattr(material, "_import_stock_unit", None) or "lb"
    return quantity, unit


def stock_fill_count(conn: sqlite3.Connection, imported: list[Material]) -> int:
    """How many imported materials Import would fill stock for."""
    existing = list_materials(conn)
    by_name, by_alias = _material_lookup(existing)
    stocked = {item.material_id for item in list_inventory(conn)}
    counted: set[int] = set()
    count = 0
    for incoming in imported:
        if _stock_amount(incoming) is None:
            continue
        target = _match_material(incoming, by_name, by_alias)
        if target is not None:
            if target.id in stocked or target.id in counted:
                continue
            counted.add(target.id)
        count += 1
    return count


def fill_missing_stock(
    conn: sqlite3.Connection,
    imported: list[Material],
    note: str = "",
) -> list[str]:
    """Fill stock for imported materials from their mapped stock amounts.

    Only materials with a parsed stock amount and no inventory row are filled;
    existing stock is kept. Matching uses name or alias, the same rule as
    `plan_import`, so seeded or skipped materials still get stock. Each fill is
    logged through the stock ledger. Returns the names filled.
    """
    existing = list_materials(conn)
    by_name, by_alias = _material_lookup(existing)
    stocked = {item.material_id for item in list_inventory(conn)}
    filled: list[str] = []
    for incoming in imported:
        amount = _stock_amount(incoming)
        if amount is None:
            continue
        target = _match_material(incoming, by_name, by_alias)
        if target is None or target.id is None or target.id in stocked:
            continue
        quantity, unit = amount
        record_stock_edit(
            conn,
            target.id,
            quantity,
            unit,
            reason="opening",
            note=note or "Filled from an imported material list.",
        )
        stocked.add(target.id)
        filled.append(target.name)
    return filled


def apply_plan(conn: sqlite3.Connection, plan: ImportPlan) -> ApplyResult:
    """Write a plan through the repository layer; returns what happened.

    Each add/update is its own repository call (and therefore its own
    transaction) -- an import is a batch of independent materials, not one
    composite record, so one bad row refusing must not silently discard the
    other 200. The caller sees the error and can fix that row and re-run.
    """
    result = ApplyResult(skipped=list(plan.skipped))
    for material in plan.to_create:
        add_material(conn, material)
        result.created.append(material.name)
    for existing, incoming in plan.to_update:
        update_material(conn, merged_material(existing, incoming))
        result.updated.append(existing.name)
    return result

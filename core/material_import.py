"""
Bulk material import from a spreadsheet or CSV.

Why this exists: the app already seeds ~90 common materials, but every real
studio accumulates its own supplier analyses -- a data sheet saved as CSV, an
old Excel sheet of ferrofrit percentages, the bundled Ceramic_materials.xlsx.
Retyping those into the Add Material form is the slowest and most error-prone
way to get them in, and a mistyped oxide silently changes every UMF, COE and
cone estimate computed from that material afterwards.

Two deliberate constraints:

* Standard library only. There is no openpyxl dependency here (and adding one
  for a single import path would be a poor trade), so .xlsx is read directly:
  an .xlsx is a zip of XML parts, and all this needs is the shared-string table
  plus the first worksheet's cells.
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
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional
from xml.etree import ElementTree

from core.models import Material, add_material, update_material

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
}

_XLSX_NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_COLUMN_RE = re.compile(r"^([A-Z]+)")


@dataclass
class Table:
    """A sheet read into memory: the header row plus the data rows.

    Rows are padded to the header width so a mapper can index every column
    without bounds checks; a short trailing row simply has empty strings.
    """

    headers: list[str]
    rows: list[list[str]]
    source_name: str = ""


@dataclass
class ImportIssue:
    """One row that could not be turned into a material, and why."""

    row_number: int  # spreadsheet row (header is 1), for the user to find it
    name: str
    problem: str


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
    elif clean.count(",") == 1 and re.fullmatch(r"-?\d+,\d+", clean):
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


def _read_csv(path: Path) -> list[list[str]]:
    text = path.read_text(encoding="utf-8-sig")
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
    root = ElementTree.fromstring(archive.read("xl/sharedStrings.xml"))
    strings = []
    for item in root.findall(f"{_XLSX_NS}si"):
        strings.append("".join(node.text or "" for node in item.iter(f"{_XLSX_NS}t")))
    return strings


def _xlsx_sheet_name(names: set[str]) -> str:
    if "xl/worksheets/sheet1.xml" in names:
        return "xl/worksheets/sheet1.xml"
    candidates = sorted(name for name in names if name.startswith("xl/worksheets/") and name.endswith(".xml"))
    if not candidates:
        raise ValueError("That .xlsx file has no worksheets")
    return candidates[0]


def _read_xlsx(path: Path) -> list[list[str]]:
    try:
        archive = zipfile.ZipFile(path)
    except zipfile.BadZipFile as exc:
        raise ValueError("That file isn't a readable .xlsx workbook") from exc
    with archive:
        names = set(archive.namelist())
        try:
            shared = _xlsx_shared_strings(archive, names)
            root = ElementTree.fromstring(archive.read(_xlsx_sheet_name(names)))
        except (ElementTree.ParseError, KeyError, zipfile.BadZipFile, EOFError) as exc:
            raise ValueError("That .xlsx file isn't a readable workbook") from exc

        rows: list[list[str]] = []
        for row in root.iter(f"{_XLSX_NS}row"):
            values: dict[int, str] = {}
            for cell in row.findall(f"{_XLSX_NS}c"):
                index = _column_index(cell.get("r", ""))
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
                values[index] = (text or "").strip()
            width = max(values) + 1 if values else 0
            rows.append([values.get(index, "") for index in range(width)])
    return rows


def read_table(path: Path | str) -> Table:
    """Read a .csv/.txt or .xlsx file into a Table.

    The first row that has any content is the header. Blank leading rows are
    common in exported sheets and shouldn't become the column names.
    """
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix in (".csv", ".txt", ".tsv"):
        raw_rows = _read_csv(path)
    elif suffix == ".xlsx":
        raw_rows = _read_xlsx(path)
    else:
        raise ValueError("Only .csv and .xlsx files can be imported")
    raw_rows = [[(cell or "").strip() for cell in row] for row in raw_rows]
    while raw_rows and not any(raw_rows[0]):
        raw_rows.pop(0)
    if not raw_rows:
        raise ValueError("That file has no rows")
    headers = raw_rows[0]
    width = len(headers)
    rows = [(row + [""] * width)[:width] for row in raw_rows[1:]]
    return Table(headers=headers, rows=rows, source_name=path.name)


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


def guess_mapping(headers: list[str]) -> dict[int, str]:
    """Best guess at what each column holds; `IGNORE` where unsure.

    A field is only assigned to the first matching column -- two "Cost"
    columns shouldn't both write the same field.
    """
    mapping: dict[int, str] = {}
    used: set[str] = set()
    for index, header in enumerate(headers):
        normalized = normalize_header(header)
        assigned = IGNORE
        for field_name, synonyms in _FIELD_SYNONYMS.items():
            if field_name in used:
                continue
            # Exact match, or a header that continues after the synonym
            # ("material name (required)", "cost per lb usd").
            if normalized in synonyms or any(
                normalized.startswith(word + " ") for word in synonyms
            ):
                assigned = field_name
                break
        if assigned == IGNORE:
            oxide = _oxide_in_header(header)
            if oxide is not None and oxide not in used:
                assigned = oxide
        if assigned != IGNORE:
            used.add(assigned)
        mapping[index] = assigned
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
        row_number = offset + 2  # header is row 1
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
        materials.append(material)
    return materials, issues


# -----------------------------------------------------------------------
# Planning and applying
# -----------------------------------------------------------------------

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
    by_name = {material.name.strip().casefold(): material for material in existing}
    plan = ImportPlan()
    for incoming in imported:
        match = by_name.get(incoming.name.strip().casefold())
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
        source_notes=incoming.source_notes or existing.source_notes,
        verified=existing.verified,
    )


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

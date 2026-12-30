"""
Paste-in recipe parsing (File -> Import recipe from text...).

Turns text copied from a book, a workshop handout, glazy.org or a spreadsheet
into rows the recipe editor can fill in, so a recipe doesn't have to be
retyped a material at a time. Parsing only: no database, no Qt, so it is
tested headlessly (tests/verify_recipe_import.py).

Line shapes understood:

    Silica 25            Silica 25%          Silica: 25
    Silica, 25           Silica   25         Silica 250 g
    Silica 0.25 kg       Silica 8.8 oz       Silica 0.5 lb
    + Cobalt Oxide 2     Cobalt Oxide +2     25 Silica

A leading "+" (or a "+" on the amount) marks a colorant/addition, which goes
in the editor's Colorants section instead of the base recipe.

Headings and metadata are not rows:

    "Colorants" / "Additions" switches the lines below to additions;
    "Glaze materials" / "Base" switches back. "Cone 6" is reported as the
    target cone, "Recipe: Name" and a first line with no amount become the
    recipe's name, and "Total 100" / column headers are ignored.

Amounts keep the unit they were written in ("percent", "g", "kg", "lb", "oz")
so the caller can convert them with ui.unit_conversion once it knows whether
the recipe is being entered as percentages or as weights.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from core.material_import import Table, normalize_header, read_table

PERCENT = "percent"
GRAMS = "grams"

# Canonical units this parser recognizes, keyed by every spelling it accepts.
# Mass units are not converted here -- the import dialog does that once the
# recipe's own unit is decided.
_UNIT_WORDS: dict[str, str] = {
    "%": PERCENT,
    "pct": PERCENT,
    "percent": PERCENT,
    "g": "g",
    "gm": "g",
    "gms": "g",
    "gram": "g",
    "grams": "g",
    "kg": "kg",
    "kilo": "kg",
    "kilos": "kg",
    "kilogram": "kg",
    "kilograms": "kg",
    "lb": "lb",
    "lbs": "lb",
    "pound": "lb",
    "pounds": "lb",
    "oz": "oz",
    "ounce": "oz",
    "ounces": "oz",
}

# Longest first, so "grams" is not read as "g" followed by leftover text.
_UNIT_ALTERNATION = "|".join(
    sorted((re.escape(unit) for unit in _UNIT_WORDS), key=len, reverse=True)
)

# "Name .. amount [unit]" -- the amount must end the line, which is what keeps
# material names containing digits ("Frit 3124", "Kona F-4") intact.
_ROW_RE = re.compile(
    rf"^(?P<name>.*?[^\s,;:–—-])[\s,;:–—-]+"
    rf"(?P<amount>[+]?\d+(?:\.\d+)?)\s*(?P<unit>{_UNIT_ALTERNATION})?$",
    re.IGNORECASE,
)

# "amount [unit] .. name", e.g. "250 g Silica".
_ROW_REVERSED_RE = re.compile(
    rf"^(?P<amount>[+]?\d+(?:\.\d+)?)\s*(?P<unit>{_UNIT_ALTERNATION})?[\s,;:–—-]+"
    rf"(?P<name>.*\S)$",
    re.IGNORECASE,
)

_CONE_RE = re.compile(
    r"^cone\s*[-+]?\d+(?:\s*(?:-|to|–|—)\s*\d+)?(?P<rest>.*)$", re.IGNORECASE
)

# What may follow a cone and still make the line a cone line, rather than a
# recipe name that happens to start with one ("Cone 6 Clear" is a name).
_CONE_TAILS = {
    "",
    "reduction",
    "oxidation",
    "ox",
    "ox.",
    "neutral",
    "slow cool",
    "slow",
    "cool",
    "down",
}

_ADDITION_HEADINGS = {
    "colorant",
    "colorants",
    "addition",
    "additions",
    "stain",
    "stains",
    "oxides",
}
_BASE_HEADINGS = {
    "glaze",
    "glaze materials",
    "base",
    "base glaze",
    "materials",
    "ingredients",
}
_IGNORED_HEADERS = {
    "material",
    "material amount",
    "amount",
    "amounts",
    "name",
    "ingredient",
    "ingredients",
    "weight",
    "weight %",
    "%",
}

# Column headers a recipe table uses for its two needed columns, after
# normalize_header(). Spreadsheet exports spell these many ways, so a header
# that starts with one of the words ("amount %", "material name (required)")
# also counts.
_NAME_HEADERS = (
    "material",
    "material name",
    "name",
    "ingredient",
    "ingredients",
    "raw material",
    "component",
)
_AMOUNT_HEADERS = (
    "amount",
    "amounts",
    "%",
    "percent",
    "percentage",
    "weight",
    "parts",
    "quantity",
    "batch",
)

# One spreadsheet cell holding an amount: a number, then an optional unit.
_CELL_AMOUNT_RE = re.compile(
    rf"^(?P<number>[+-]?\d[\d.,]*)\s*(?P<unit>{_UNIT_ALTERNATION})?$", re.IGNORECASE
)


@dataclass(frozen=True)
class SkippedLine:
    """A pasted line that is not a material row, and why."""

    line_no: int
    text: str
    reason: str


@dataclass(frozen=True)
class ParsedRow:
    """One material + amount read out of the pasted text."""

    line_no: int
    raw: str
    material_name: str
    amount: float
    unit: str  # PERCENT, or "g"/"kg"/"lb"/"oz"
    is_addition: bool = False


@dataclass
class ParsedRecipe:
    rows: list[ParsedRow] = field(default_factory=list)
    skipped: list[SkippedLine] = field(default_factory=list)
    name: Optional[str] = None
    cone: Optional[str] = None

    @property
    def unit_mode(self) -> str:
        """The unit the recipe was written in.

        "mixed" when the paste combines percentages and actual weights: there
        is no single correct interpretation of that, so the dialog makes the
        caller decide row by row instead of guessing.
        """
        units = {row.unit for row in self.rows}
        has_percent = PERCENT in units
        has_mass = any(unit != PERCENT for unit in units)
        if has_percent and has_mass:
            return "mixed"
        return GRAMS if has_mass else PERCENT


def percent_total(rows: list[ParsedRow]) -> float:
    """Sum of the rows written as percentages (the base-recipe total)."""
    return sum(row.amount for row in rows if row.unit == PERCENT)


def _clean_name(name: str) -> str:
    name = name.strip(" \t\"'")
    name = re.sub(r"^\d+[.)]\s+", "", name)  # "1. Silica" -> "Silica"
    name = re.sub(r"\s*\([^)]*\)\s*$", "", name)  # leftover trailing "(...)"
    return name.strip(" :-–—,;")


def _parse_row(line_no: int, line: str, addition_mode: bool) -> ParsedRow | SkippedLine:
    is_addition = addition_mode
    body = line
    if body.startswith("+"):
        is_addition = True
        body = body[1:].strip()

    # Bracketed notes are the most common thing a pasted recipe carries that
    # is not part of the name ("Custer Feldspar (200 mesh) 35").
    cleaned = re.sub(r"\([^)]*\)", " ", body)
    cleaned = " ".join(cleaned.split())
    match = _ROW_RE.match(cleaned) or _ROW_REVERSED_RE.match(cleaned)
    if match is None:
        return SkippedLine(line_no, line, "couldn't read an amount")

    amount_text = match.group("amount")
    if amount_text.startswith("+"):
        is_addition = True
        amount_text = amount_text[1:]

    name = _clean_name(match.group("name"))
    if not name:
        return SkippedLine(line_no, line, "no material name")

    amount = float(amount_text)
    if amount <= 0:
        return SkippedLine(line_no, line, "amount is zero")

    unit = _UNIT_WORDS.get((match.group("unit") or "").lower(), PERCENT)
    return ParsedRow(
        line_no=line_no,
        raw=line,
        material_name=name,
        amount=amount,
        unit=unit,
        is_addition=is_addition,
    )


def parse_recipe_text(text: str) -> ParsedRecipe:
    """Parse pasted recipe text into rows, a suggested name and cone."""
    parsed = ParsedRecipe()
    # A file saved with a UTF-8 byte-order mark carries it on the first line;
    # drop it, or the first name or "Recipe:" line does not match.
    text = (text or "").lstrip("\ufeff")
    addition_mode = False

    for line_no, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#") or line.startswith("//"):
            continue

        lowered = line.lower().strip(" :")

        # -- headings, name and cone -----------------------------------------
        if lowered.startswith("recipe:"):
            remainder = line.split(":", 1)[1].strip()
            if remainder and parsed.name is None:
                parsed.name = remainder
            continue
        cone_match = _CONE_RE.match(lowered)
        if cone_match and " ".join(cone_match.group("rest").split()) in _CONE_TAILS:
            if parsed.cone is None:
                parsed.cone = line
            continue
        if lowered.startswith("total"):
            parsed.skipped.append(SkippedLine(line_no, line, "total line"))
            continue
        if lowered in _ADDITION_HEADINGS:
            addition_mode = True
            continue
        if lowered in _BASE_HEADINGS:
            addition_mode = False
            continue
        if lowered in _IGNORED_HEADERS or (
            "amount" in lowered and ("material" in lowered or "ingredient" in lowered)
        ):
            continue

        row = _parse_row(line_no, line, addition_mode)
        if isinstance(row, ParsedRow):
            parsed.rows.append(row)
        elif (
            row.reason == "couldn't read an amount"
            and parsed.name is None
            and not parsed.rows
            and len(line) <= 80
        ):
            # The first line that isn't a row is the recipe's title -- which
            # is usually its name ("Cone 6 Clear"), even though that contains
            # a digit that looks like it could be an amount. A line that WAS
            # readable but wrong (a zero amount, say) is reported, not
            # adopted as a title.
            parsed.name = line.strip(" :-–—")
        else:
            parsed.skipped.append(row)

    return parsed


# ---------------------------------------------------------------------------
# Recipe tables in a file
# ---------------------------------------------------------------------------
#
# A recipe saved as a spreadsheet has the same two facts a pasted recipe has:
# a material name and an amount. Reading the file is core.material_import's
# job (it already reads .csv, .xlsx and .xls with no third-party library), and the
# two chosen columns become the same ParsedRecipe the paste parser produces,
# so the dialog's preview, material matching and save path stay unchanged.


def _looks_like_header(header: str, words: tuple[str, ...]) -> bool:
    normalized = normalize_header(header)
    return any(normalized == word or normalized.startswith(word + " ") for word in words)


def _looks_like_date(text: str) -> bool:
    return bool(re.match(r"^\d{4}-\d{2}-\d{2}", (text or "").strip()))


def guess_columns(
    headers: list[str], rows: Optional[list[list[str]]] = None
) -> tuple[int, int]:
    """Best guess at the (material, amount) columns of a recipe table.

    Header names win. When a header is not recognized, `rows` (the data) is
    used: the amount column is the one with the most number amounts, and the
    name column is the nearest column with text that is not a date. Without
    rows, or when nothing fits, the first two columns are used -- the dialog
    shows the guess and lets the user correct it, so a wrong guess is visible
    rather than silently imported.
    """
    name_column = next(
        (index for index, header in enumerate(headers) if _looks_like_header(header, _NAME_HEADERS)),
        None,
    )
    amount_column = next(
        (index for index, header in enumerate(headers) if _looks_like_header(header, _AMOUNT_HEADERS)),
        None,
    )
    width = max([len(headers)] + [len(row) for row in rows or []])
    if amount_column is None and rows:
        best_count = 0
        for index in range(width):
            count = sum(
                1
                for row in rows
                if index < len(row) and amount_from_cell(row[index]) is not None
            )
            if count > best_count:
                best_count = count
                amount_column = index
    if name_column is None and rows:
        best_index: Optional[int] = None
        best_key: Optional[tuple[int, int]] = None
        for index in range(width):
            if index == amount_column:
                continue
            count = sum(
                1
                for row in rows
                if index < len(row)
                and row[index].strip()
                and amount_from_cell(row[index]) is None
                and not _looks_like_date(row[index])
            )
            if count == 0:
                continue
            distance = abs(index - amount_column) if amount_column is not None else index
            key = (count, -distance)
            if best_key is None or key > best_key:
                best_key = key
                best_index = index
        if best_index is not None:
            name_column = best_index
    if name_column is None:
        name_column = 0
    if amount_column is None:
        amount_column = 1 if name_column == 0 else 0
    return name_column, amount_column


def amount_from_cell(text: str) -> Optional[tuple[float, str]]:
    """A cell's amount and unit, or None when the cell is not an amount.

    Accepts what a spreadsheet really holds: "25", "25%", "250 g", "1,250",
    "68,2" and " 0.5 kg ". Thousand separators are removed before a decimal
    comma is honoured, so "1,250" stays one thousand two hundred and fifty.
    """
    match = _CELL_AMOUNT_RE.match((text or "").strip())
    if match is None:
        return None
    body = match.group("number").replace(" ", "")
    if "," in body and "." in body:
        body = body.replace(",", "")
    elif re.fullmatch(r"[+-]?\d{1,3}(?:,\d{3})+", body):
        body = body.replace(",", "")
    elif re.fullmatch(r"[+-]?\d+,\d+", body):
        body = body.replace(",", ".")
    try:
        amount = float(body)
    except ValueError:
        return None
    unit = _UNIT_WORDS.get((match.group("unit") or "").lower(), PERCENT)
    return amount, unit


def parse_recipe_table(
    table: Table,
    name_column: int = 0,
    amount_column: int = 1,
    recipe_name: Optional[str] = None,
) -> ParsedRecipe:
    """Parse a table's chosen columns into the paste parser's own rows.

    Row numbers are the spreadsheet's (the header is row 1), so a row the
    import leaves out can be found in the file. A row without a name or a
    number is reported in `skipped` rather than guessed at.
    """
    if name_column == amount_column:
        raise ValueError("The material and amount columns must be different")

    parsed = ParsedRecipe(name=recipe_name)
    for offset, row in enumerate(table.rows):
        row_no = table.first_row_number + offset
        if not any(cell.strip() for cell in row):
            continue
        raw = " ".join(cell.strip() for cell in row if cell.strip())
        name = _clean_name(row[name_column]) if name_column < len(row) else ""
        if name.lower().startswith("total"):
            parsed.skipped.append(SkippedLine(row_no, raw, "total line"))
            continue
        if not name:
            parsed.skipped.append(SkippedLine(row_no, raw, "no material name"))
            continue
        found = amount_from_cell(row[amount_column] if amount_column < len(row) else "")
        if found is None:
            parsed.skipped.append(SkippedLine(row_no, raw, "couldn't read an amount"))
            continue
        amount, unit = found
        if amount <= 0:
            parsed.skipped.append(SkippedLine(row_no, raw, "amount is zero"))
            continue
        parsed.rows.append(
            ParsedRow(
                line_no=row_no,
                raw=raw,
                material_name=name,
                amount=amount,
                unit=unit,
            )
        )
    return parsed


def parse_recipe_file(
    path: str | Path,
    name_column: Optional[int] = None,
    amount_column: Optional[int] = None,
    recipe_name: Optional[str] = None,
    sheet: Optional[str] = None,
) -> tuple[Table, tuple[int, int], ParsedRecipe]:
    """Read a .csv/.xlsx/.xls recipe table and parse it.

    Returns the table, the columns used and the parsed recipe, so the caller
    can show the column choice and re-parse when the user changes it. Raises
    ValueError with a message fit to show when the file cannot be used at
    all. Nothing is written here, so a rejected file leaves the library
    exactly as it was.
    """
    table = read_table(path, sheet=sheet)
    if len(table.headers) < 2:
        raise ValueError("That file needs a material column and an amount column")

    guessed_name, guessed_amount = guess_columns(table.headers, table.rows)
    chosen_name = guessed_name if name_column is None else name_column
    chosen_amount = guessed_amount if amount_column is None else amount_column
    if chosen_name == chosen_amount:
        raise ValueError("The material and amount columns must be different")

    if recipe_name is None:
        recipe_name = table.title or Path(path).stem or None
    parsed = parse_recipe_table(table, chosen_name, chosen_amount, recipe_name)
    if not parsed.rows:
        raise ValueError(
            "No row in that file has both a material name and a number amount"
        )
    return table, (chosen_name, chosen_amount), parsed

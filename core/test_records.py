"""
Physical test records for a glaze.

A firing test records what the tile looked like. These records answer the
other question a functional-ware glaze has to answer: what did it survive?
Acid leaching, thermal shock, dishwasher cycles, cutlery marking, freeze/thaw,
and a measured coefficient of expansion are all user-entered results. This
module never calculates them -- it stores what the potter (or a lab) actually
observed, with the method and the date, so the claim can be checked later.

One recipe can be tested many times, and a test can optionally point at the
firing test whose tile was tested. Deleting the recipe deletes its records;
deleting the firing test leaves the record, unlinked (ON DELETE SET NULL).
"""

from __future__ import annotations

import math
import sqlite3
from dataclasses import dataclass
from typing import Iterator, Optional

# The one unit the fit check understands. A reading in another unit cannot be
# compared with the engine's COE without a conversion, so it is never used.
COE_UNIT = "×10⁻⁷/°C"
_COE_UNIT_NORMALIZED = "10-7/c"


def _normalize_coe_unit(unit: str) -> str:
    """Normalize common spellings of the app's COE unit for comparison."""
    text = str(unit or "").strip().casefold()
    text = (
        text.replace("×", "x")
        .replace("−", "-")
        .replace("⁻⁷", "-7")
        .replace("^", "")
        .replace(" ", "")
    )
    text = text.replace("degc", "c").replace("°c", "c")
    return text.removeprefix("x")


def coe_unit_matches(unit: str) -> bool:
    """True when `unit` means the same scale as `COE_UNIT`."""
    return _normalize_coe_unit(unit) == _COE_UNIT_NORMALIZED


# Fixed test types, with a plain label and a one-line explanation. Keeping
# these in one place means the dialog, the summary and any future export all
# name a test the same way.
TEST_TYPES: tuple[dict[str, str], ...] = (
    {
        "key": "leach_acid",
        "label": "Acid leaching",
        "description": "Food-contact check: does the fired surface release colour or glaze in acid?",
    },
    {
        "key": "thermal_shock",
        "label": "Thermal shock",
        "description": "Rapid heating/cooling cycles; look for crazing, flaking or cracks.",
    },
    {
        "key": "dishwasher",
        "label": "Dishwasher",
        "description": "Repeated dishwasher cycles; look for dulling, staining or glaze loss.",
    },
    {
        "key": "cutlery_marking",
        "label": "Cutlery marking",
        "description": "Metal marks left by a knife or fork on the fired surface.",
    },
    {
        "key": "freeze_thaw",
        "label": "Freeze / thaw",
        "description": "Outdoor or freezer cycles; look for shivering, crazing or spalling.",
    },
    {
        "key": "measured_coe",
        "label": "Measured COE",
        "description": f"A dilatometer reading in {COE_UNIT}, the app's COE unit.",
    },
    {
        "key": "other",
        "label": "Other test",
        "description": "Any other check; describe it in the method or notes.",
    },
)

TEST_TYPES_BY_KEY = {entry["key"]: entry for entry in TEST_TYPES}

# Stored lower-case so a hand-edited database still reads predictably.
VALID_RESULTS = ("pass", "fail", "inconclusive", "measured")


def test_type(key: str) -> Optional[dict[str, str]]:
    return TEST_TYPES_BY_KEY.get(key)


def test_type_label(key: str) -> str:
    entry = test_type(key)
    return entry["label"] if entry else "Other test"


def test_type_description(key: str) -> str:
    entry = test_type(key)
    return entry["description"] if entry else ""


def normalize_result(result: str) -> str:
    """Lower-case, trimmed result; unknown text is left as typed for validation."""
    return (result or "").strip().lower()


@dataclass
class TestRecord:
    id: Optional[int]
    recipe_id: int
    test_type: str
    date_tested: str = ""
    result: str = ""
    value: Optional[float] = None
    unit: str = ""
    method: str = ""
    notes: str = ""
    firing_test_id: Optional[int] = None
    created_at: Optional[str] = None

    @staticmethod
    def from_row(row: sqlite3.Row) -> "TestRecord":
        return TestRecord(
            id=row["id"],
            recipe_id=row["recipe_id"],
            test_type=row["test_type"],
            date_tested=row["date_tested"] or "",
            result=row["result"] or "",
            value=row["value"],
            unit=row["unit"] or "",
            method=row["method"] or "",
            notes=row["notes"] or "",
            firing_test_id=row["firing_test_id"],
            created_at=row["created_at"],
        )


def validate_record(conn: sqlite3.Connection, record: TestRecord) -> list[str]:
    """Plain-language problems; empty means the record is usable.

    The rules are deliberately small: a known type, a result word, and a real
    number for a measured COE. Dates and methods are free text because a
    studio's test notes are free text.
    """
    problems: list[str] = []
    if record.recipe_id is None:
        problems.append("This record needs a saved recipe.")
    if record.test_type not in TEST_TYPES_BY_KEY:
        problems.append("Choose a test type.")
    result = normalize_result(record.result)
    if not result:
        problems.append("Choose a result.")
    elif result not in VALID_RESULTS:
        problems.append("Result must be Pass, Fail, Inconclusive or Measured.")
    if record.test_type == "measured_coe":
        if record.value is None:
            problems.append("A measured COE needs a number.")
        elif not math.isfinite(record.value) or record.value <= 0:
            problems.append("A measured COE must be a real number greater than 0.")
        if not coe_unit_matches(record.unit):
            if str(record.unit or "").strip():
                problem = (
                    f"Measured COE must use {COE_UNIT}; the unit '{record.unit}' "
                    "does not match, so this reading cannot be used in fit checks."
                )
            else:
                problem = (
                    f"Measured COE must use {COE_UNIT}; the unit is blank, so "
                    "this reading cannot be used in fit checks."
                )
            problems.append(problem)
    elif record.value is not None and (
        not math.isfinite(record.value) or record.value < 0
    ):
        problems.append("A measured value must be a real number and cannot be negative.")
    if record.firing_test_id is not None:
        row = conn.execute(
            "SELECT recipe_id FROM firing_tests WHERE id = ?",
            (record.firing_test_id,),
        ).fetchone()
        if row is None:
            problems.append("The linked firing no longer exists.")
        elif row["recipe_id"] != record.recipe_id:
            problems.append("The linked firing belongs to a different recipe.")
    return problems


def add_record(conn: sqlite3.Connection, record: TestRecord) -> int:
    problems = validate_record(conn, record)
    if problems:
        raise ValueError("; ".join(problems))
    cursor = conn.execute(
        """
        INSERT INTO test_records
            (recipe_id, firing_test_id, test_type, date_tested, result,
             value, unit, method, notes)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            record.recipe_id,
            record.firing_test_id,
            record.test_type,
            record.date_tested or "",
            normalize_result(record.result),
            record.value,
            record.unit or "",
            record.method or "",
            record.notes or "",
        ),
    )
    conn.commit()
    return int(cursor.lastrowid)


def get_record(conn: sqlite3.Connection, record_id: int) -> Optional[TestRecord]:
    row = conn.execute(
        "SELECT * FROM test_records WHERE id = ?", (record_id,)
    ).fetchone()
    return TestRecord.from_row(row) if row else None


def list_records(conn: sqlite3.Connection, recipe_id: int) -> list[TestRecord]:
    """Newest test date first; undated rows sort last; ties by newest entry."""
    rows = conn.execute(
        """
        SELECT * FROM test_records
        WHERE recipe_id = ?
        ORDER BY date_tested DESC, id DESC
        """,
        (recipe_id,),
    ).fetchall()
    return [TestRecord.from_row(row) for row in rows]


def _measured_coe_candidates(
    conn: sqlite3.Connection,
    recipe_id: int,
    firing_test_id: Optional[int] = None,
) -> Iterator[TestRecord]:
    """Measured COE records, exact firing first, then the newest for the recipe."""
    base = """
        SELECT * FROM test_records
        WHERE recipe_id = ? AND test_type = 'measured_coe'
          AND value IS NOT NULL AND value > 0
    """
    if firing_test_id is not None:
        rows = conn.execute(
            base + " AND firing_test_id = ? ORDER BY date_tested DESC, id DESC",
            (recipe_id, firing_test_id),
        )
        for row in rows:
            yield TestRecord.from_row(row)
    rows = conn.execute(
        base + " ORDER BY date_tested DESC, id DESC",
        (recipe_id,),
    )
    for row in rows:
        yield TestRecord.from_row(row)


def latest_measured_coe(
    conn: sqlite3.Connection,
    recipe_id: int,
    firing_test_id: Optional[int] = None,
) -> Optional[TestRecord]:
    """The newest usable measured COE, preferring one linked to a firing.

    A measurement from the firing being judged is the best evidence: it came
    from that tile. If none is linked, the newest measurement for the recipe is
    still better than no measurement, and the caller can say how old it is.
    A record in another unit is skipped because it cannot be compared directly.
    """
    for record in _measured_coe_candidates(conn, recipe_id, firing_test_id):
        if coe_unit_matches(record.unit):
            return record
    return None


def _record_recency(record: TestRecord) -> tuple[str, int]:
    """Sort key for the order the candidates are listed in: date, then id."""
    return (record.date_tested or "", record.id or 0)


def latest_measured_coe_unit_problem(
    conn: sqlite3.Connection,
    recipe_id: int,
    firing_test_id: Optional[int] = None,
    used_record: Optional[TestRecord] = None,
) -> Optional[TestRecord]:
    """The newest measured COE whose unit the fit check cannot use, or None.

    When `used_record` is given, a wrong-unit record older than that
    measurement is skipped. The fit check already uses a newer reading, so the
    old one must not be named in a warning.
    """
    for record in _measured_coe_candidates(conn, recipe_id, firing_test_id):
        if not coe_unit_matches(record.unit):
            if (
                used_record is not None
                and _record_recency(record) < _record_recency(used_record)
            ):
                continue
            return record
    return None


def update_record(conn: sqlite3.Connection, record: TestRecord) -> None:
    if record.id is None:
        raise ValueError("TestRecord.id is required for update_record")
    problems = validate_record(conn, record)
    if problems:
        raise ValueError("; ".join(problems))
    cursor = conn.execute(
        """
        UPDATE test_records SET
            firing_test_id = ?, test_type = ?, date_tested = ?, result = ?,
            value = ?, unit = ?, method = ?, notes = ?
        WHERE id = ?
        """,
        (
            record.firing_test_id,
            record.test_type,
            record.date_tested or "",
            normalize_result(record.result),
            record.value,
            record.unit or "",
            record.method or "",
            record.notes or "",
            record.id,
        ),
    )
    if cursor.rowcount == 0:
        raise ValueError("That test record is no longer in the database.")
    conn.commit()


def delete_record(conn: sqlite3.Connection, record_id: int) -> None:
    conn.execute("DELETE FROM test_records WHERE id = ?", (record_id,))
    conn.commit()


@dataclass
class TestSummary:
    """A compact, honest count of what has been recorded for a recipe."""

    total: int = 0
    passed: int = 0
    failed: int = 0
    inconclusive: int = 0
    latest_coe: Optional[float] = None
    latest_coe_date: str = ""

    def text(self) -> str:
        if not self.total:
            return "No physical tests recorded."
        parts = [f"{self.total} test{'s' if self.total != 1 else ''}"]
        if self.passed:
            parts.append(f"{self.passed} pass")
        if self.failed:
            parts.append(f"{self.failed} fail")
        if self.inconclusive:
            parts.append(f"{self.inconclusive} inconclusive")
        if self.latest_coe is not None:
            suffix = f" on {self.latest_coe_date}" if self.latest_coe_date else ""
            parts.append(f"latest measured COE {self.latest_coe:g}{suffix}")
        return " · ".join(parts)


def summarize_records(records: list[TestRecord]) -> TestSummary:
    """Count an already-loaded list (newest first)."""
    summary = TestSummary(total=len(records))
    for record in records:
        result = normalize_result(record.result)
        if result == "pass":
            summary.passed += 1
        elif result == "fail":
            summary.failed += 1
        elif result == "inconclusive":
            summary.inconclusive += 1
    # list_records is newest first, so the first usable measured COE is the
    # latest. A reading in another unit is left out: the summary does not
    # print the unit, so showing it here would imply the app's COE scale.
    for record in records:
        if (
            record.test_type == "measured_coe"
            and record.value is not None
            and coe_unit_matches(record.unit)
        ):
            summary.latest_coe = record.value
            summary.latest_coe_date = record.date_tested
            break
    return summary


def summarize(conn: sqlite3.Connection, recipe_id: int) -> TestSummary:
    return summarize_records(list_records(conn, recipe_id))


def format_record(record: TestRecord) -> str:
    """One line for a tooltip or a list: date, test, result, value."""
    pieces = [record.date_tested or "undated", test_type_label(record.test_type)]
    if record.result:
        pieces.append(record.result.capitalize())
    if record.value is not None:
        pieces.append(f"{record.value:g} {record.unit}".strip())
    return " · ".join(piece for piece in pieces if piece)

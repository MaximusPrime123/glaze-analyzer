"""
Simple fired-test log for a clay body.

One row records what a test bar measured at one cone: water absorption,
fired shrinkage, fired density, and strength. The log is separate from the
body's estimated firing range so the potter can compare the measured values
with the estimate. Nothing here predicts maturity -- it stores the readings
and says whether each test cone sits below, inside, or above the estimate.
"""

from __future__ import annotations

import math
import re
import sqlite3
from dataclasses import dataclass
from typing import Optional

from core.chemistry.cone_temps import CONE_ORDER, normalize_cone

BELOW_RANGE = "below estimated range"
IN_RANGE = "in estimated range"
ABOVE_RANGE = "above estimated range"

_RANGE_RE = re.compile(
    r"(?i)cone\s+(\d{1,3})(?:\s*-\s*(\d{1,3}))?(?:\s+or\s+higher)?"
)


@dataclass
class ClayBodyTest:
    id: Optional[int]
    clay_body_id: int
    cone: str
    water_absorption: Optional[float] = None
    fired_shrinkage: Optional[float] = None
    density: Optional[float] = None
    strength: Optional[float] = None
    created_at: Optional[str] = None

    @staticmethod
    def from_row(row: sqlite3.Row) -> "ClayBodyTest":
        return ClayBodyTest(
            id=row["id"],
            clay_body_id=row["clay_body_id"],
            cone=row["cone"] or "",
            water_absorption=row["water_absorption"],
            fired_shrinkage=row["fired_shrinkage"],
            density=row["density"],
            strength=row["strength"],
            created_at=row["created_at"],
        )


def _cone_sort_key(test: ClayBodyTest) -> tuple[int, int]:
    key = normalize_cone(test.cone)
    index = CONE_ORDER.index(key) if key in CONE_ORDER else len(CONE_ORDER)
    return (index, test.id or 0)


def validate_test(conn: sqlite3.Connection, test: ClayBodyTest) -> list[str]:
    """Plain-language problems; empty means the test can be saved."""
    problems: list[str] = []
    if test.clay_body_id is None or conn.execute(
        "SELECT 1 FROM clay_bodies WHERE id = ?", (test.clay_body_id,)
    ).fetchone() is None:
        problems.append("This test needs a saved clay body.")
    if not (test.cone or "").strip():
        problems.append("Enter the cone the test bar was fired to.")
    elif normalize_cone(test.cone) is None:
        problems.append("Cone was not recognized. Use a cone such as cone 6 or cone 06.")
    if all(
        value is None
        for value in (
            test.water_absorption,
            test.fired_shrinkage,
            test.density,
            test.strength,
        )
    ):
        problems.append("Enter at least one measured value.")
    if test.water_absorption is not None:
        if not math.isfinite(test.water_absorption) or not 0.0 <= test.water_absorption <= 100.0:
            problems.append("Water absorption must be between 0 and 100%.")
    if test.fired_shrinkage is not None:
        if not math.isfinite(test.fired_shrinkage) or not 0.0 <= test.fired_shrinkage <= 100.0:
            problems.append("Fired shrinkage must be between 0 and 100%.")
    if test.density is not None:
        if not math.isfinite(test.density) or test.density <= 0.0:
            problems.append("Density must be greater than 0 g/cm³.")
    if test.strength is not None:
        if not math.isfinite(test.strength) or test.strength < 0.0:
            problems.append("Strength cannot be negative.")
    return problems


def add_test(conn: sqlite3.Connection, test: ClayBodyTest) -> int:
    problems = validate_test(conn, test)
    if problems:
        raise ValueError(" ".join(problems))
    cursor = conn.execute(
        """
        INSERT INTO clay_body_tests
            (clay_body_id, cone, water_absorption, fired_shrinkage, density,
             strength)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (
            test.clay_body_id,
            test.cone.strip(),
            test.water_absorption,
            test.fired_shrinkage,
            test.density,
            test.strength,
        ),
    )
    conn.commit()
    return int(cursor.lastrowid)


def update_test(conn: sqlite3.Connection, test: ClayBodyTest) -> None:
    problems = validate_test(conn, test)
    if test.id is None:
        problems.append("This test needs a saved row to edit.")
    elif conn.execute(
        "SELECT 1 FROM clay_body_tests WHERE id = ? AND clay_body_id = ?",
        (test.id, test.clay_body_id),
    ).fetchone() is None:
        problems.append("This test is no longer in the log.")
    if problems:
        raise ValueError(" ".join(problems))
    conn.execute(
        """
        UPDATE clay_body_tests
        SET cone = ?, water_absorption = ?, fired_shrinkage = ?,
            density = ?, strength = ?
        WHERE id = ?
        """,
        (
            test.cone.strip(),
            test.water_absorption,
            test.fired_shrinkage,
            test.density,
            test.strength,
            test.id,
        ),
    )
    conn.commit()


def list_tests(conn: sqlite3.Connection, clay_body_id: int) -> list[ClayBodyTest]:
    rows = conn.execute(
        "SELECT * FROM clay_body_tests WHERE clay_body_id = ? ORDER BY id ASC",
        (clay_body_id,),
    ).fetchall()
    return sorted((ClayBodyTest.from_row(row) for row in rows), key=_cone_sort_key)


def delete_test(conn: sqlite3.Connection, test_id: int) -> None:
    conn.execute("DELETE FROM clay_body_tests WHERE id = ?", (test_id,))
    conn.commit()


def _range_bounds(estimated_range: str) -> Optional[tuple[int, int, bool]]:
    match = _RANGE_RE.search(estimated_range or "")
    if not match:
        return None
    low_key = normalize_cone(match.group(1))
    high_key = normalize_cone(match.group(2) or match.group(1))
    if low_key is None or high_key is None:
        return None
    open_top = "or higher" in estimated_range.lower()
    return CONE_ORDER.index(low_key), CONE_ORDER.index(high_key), open_top


def cone_relation(cone_text: str, estimated_range: str) -> str:
    """Say where a test cone sits relative to the estimated firing range."""
    test_key = normalize_cone(cone_text)
    bounds = _range_bounds(estimated_range)
    if test_key is None or bounds is None:
        return ""
    low, high, open_top = bounds
    index = CONE_ORDER.index(test_key)
    if index < low:
        return BELOW_RANGE
    if open_top or index <= high:
        return IN_RANGE
    return ABOVE_RANGE


def test_log_summary(
    tests: list[ClayBodyTest], estimated_range: str, has_recipe: bool = False
) -> str:
    """One line comparing logged test cones with the estimated firing range."""
    entries: list[str] = []
    for test in tests:
        cone = test.cone.strip() or "cone?"
        relation = cone_relation(test.cone, estimated_range) if estimated_range else ""
        entries.append(f"{cone} ({relation})" if relation else cone)
    if estimated_range:
        head = f"Estimated firing range: {estimated_range}."
        if not entries:
            return head + " No tests logged yet."
        return head + " Tests: " + ", ".join(entries) + "."
    hint = (
        "The linked recipe has no estimated firing range. Check its oxide analysis and diagram position."
        if has_recipe
        else "Link a recipe to compare test cones with the estimated firing range."
    )
    if not entries:
        return "No tests logged. " + hint
    label = "Test" if len(entries) == 1 else "Tests"
    return f"{label}: " + ", ".join(entries) + ". " + hint

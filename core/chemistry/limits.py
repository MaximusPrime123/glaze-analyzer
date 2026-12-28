"""
Glaze limit formulas: named low/high oxide ranges to check a recipe against.

A limit formula is a broad guideline, not a safety certificate. This module
stores the ranges a user chooses (or duplicates from the one set shipped with
the app), evaluates a UMF against them, and reports each oxide as low, in, high
or missing. It is pure logic over an `UMFResult` plus CRUD over the
`limit_sets` table -- no Qt, so the dialog and the Chemistry tab share exactly
the same answer.

The shipped set is Val Cushing's cone 5-6 glossy limit formula as reproduced in
Glazy's "Limit Formulas" help page. Different published sets disagree with each
other, and decorative glazes often sit outside all of them; the UI says so.
"""

from __future__ import annotations

import json
import math
import re
import sqlite3
from dataclasses import dataclass, field
from typing import Any, Optional

from core.chemistry import reference_data as ref
from core.chemistry.umf import UMFResult

KNAO = "KNaO"

# Only oxides the UMF engine knows, plus the combined KNaO bucket the
# published limit tables use (K2O + Na2O). Rejecting anything else turns a
# typo into a clear message instead of a range that can never be met.
_KNOWN_OXIDES = frozenset(set(ref.ALL_CLASSIFIED_OXIDES) | {KNAO})

# The symbols a limit editor may offer, with KNaO first because the combined
# flux bucket is what most published limit tables use.
LIMIT_OXIDES: tuple[str, ...] = (KNAO, *sorted(_KNOWN_OXIDES - {KNAO}))


@dataclass(frozen=True)
class LimitRange:
    min: float
    max: float


@dataclass
class LimitSet:
    id: Optional[int]
    name: str
    cone: str = ""
    ranges: dict[str, LimitRange] = field(default_factory=dict)
    notes: str = ""
    builtin_key: str = ""

    @property
    def is_builtin(self) -> bool:
        return bool(self.builtin_key)

    @property
    def display_label(self) -> str:
        """The name plus where it comes from, for a combo or a list."""
        if self.is_builtin:
            return f"{self.name} (built-in)"
        if self.cone:
            return f"{self.name} (cone {self.cone})"
        return self.name

    @staticmethod
    def from_row(row: sqlite3.Row) -> "LimitSet":
        return LimitSet(
            id=row["id"],
            name=row["name"],
            cone=row["cone"] or "",
            ranges=ranges_from_json(row["ranges_json"]),
            notes=row["notes"] or "",
            builtin_key=row["builtin_key"] or "",
        )


@dataclass(frozen=True)
class LimitCheck:
    oxide: str
    value: Optional[float]
    low: float
    high: float
    status: str  # 'low' | 'in' | 'high' | 'missing'

    @property
    def label(self) -> str:
        return {
            "low": "Low",
            "in": "In range",
            "high": "High",
            "missing": "Not in recipe",
        }.get(self.status, self.status)


def normalize_ranges(ranges: dict[str, Any]) -> dict[str, LimitRange]:
    """Validate and order a range dict; raises ValueError with a plain message."""
    if not ranges:
        raise ValueError("Add at least one oxide range before saving.")
    cleaned: dict[str, LimitRange] = {}
    for raw_oxide, raw_range in ranges.items():
        oxide = str(raw_oxide).strip()
        if not oxide:
            raise ValueError("Every range needs an oxide name.")
        if oxide not in _KNOWN_OXIDES:
            raise ValueError(
                f"'{oxide}' is not an oxide this app knows. Use an oxide symbol such as CaO or Al2O3."
            )
        if isinstance(raw_range, LimitRange):
            low, high = raw_range.min, raw_range.max
        else:
            try:
                low = float(raw_range["min"])
                high = float(raw_range["max"])
            except (KeyError, TypeError, ValueError) as exc:
                raise ValueError(f"{oxide}: enter both a minimum and a maximum.") from exc
        if not (math.isfinite(low) and math.isfinite(high)):
            raise ValueError(f"{oxide}: the minimum and maximum must be numbers.")
        if low < 0 or high < 0:
            raise ValueError(f"{oxide}: a UMF range cannot be negative.")
        if low > high:
            raise ValueError(f"{oxide}: the minimum cannot be above the maximum.")
        cleaned[oxide] = LimitRange(low, high)
    return cleaned


def ranges_to_json(ranges: dict[str, LimitRange]) -> str:
    return json.dumps(
        {oxide: {"min": rng.min, "max": rng.max} for oxide, rng in ranges.items()},
        sort_keys=False,
    )


def ranges_from_json(payload: str | None) -> dict[str, LimitRange]:
    """Tolerant read: one corrupt row becomes an empty set, not a crash."""
    if not payload:
        return {}
    try:
        raw = json.loads(payload)
    except (TypeError, ValueError):
        return {}
    if not isinstance(raw, dict):
        return {}
    ranges: dict[str, LimitRange] = {}
    for oxide, value in raw.items():
        name = str(oxide)
        if name not in _KNOWN_OXIDES:
            continue
        try:
            if isinstance(value, dict):
                low, high = float(value["min"]), float(value["max"])
            else:
                low, high = float(value[0]), float(value[1])
        except (KeyError, TypeError, ValueError, IndexError):
            continue
        if math.isfinite(low) and math.isfinite(high) and 0 <= low <= high:
            ranges[name] = LimitRange(low, high)
    return ranges


def evaluate_limits(ranges: dict[str, LimitRange], umf: UMFResult) -> list[LimitCheck]:
    """Score every range against `umf`, in the set's own display order.

    An oxide the recipe does not contain is 'missing', not zero: a range of
    0.05-0.6 is not failed by a glaze that simply has no lead in it. KNaO is
    the combined K2O + Na2O flux bucket used by the published tables.
    """
    present = umf.all_oxides()
    checks: list[LimitCheck] = []
    for oxide, rng in ranges.items():
        if oxide == KNAO:
            value = umf.umf("K2O") + umf.umf("Na2O")
            is_present = ("K2O" in present) or ("Na2O" in present)
        else:
            value = umf.umf(oxide)
            is_present = oxide in present
        if not is_present:
            checks.append(LimitCheck(oxide, None, rng.min, rng.max, "missing"))
            continue
        # Inclusive bounds, with a small tolerance for floating-point sums.
        if value < rng.min - 1e-9:
            status = "low"
        elif value > rng.max + 1e-9:
            status = "high"
        else:
            status = "in"
        checks.append(LimitCheck(oxide, value, rng.min, rng.max, status))
    return checks


def summarize_checks(checks: list[LimitCheck]) -> str:
    """One plain line: '6 of 9 in range; CaO low; B2O3 high (2 not present)'."""
    if not checks:
        return "No limits to check."
    measured = [check for check in checks if check.status != "missing"]
    if not measured:
        return "No UMF values to check."
    in_range = sum(1 for check in measured if check.status == "in")
    problems = [
        f"{check.oxide} {check.status}"
        for check in measured
        if check.status in ("low", "high")
    ]
    missing = [check.oxide for check in checks if check.status == "missing"]
    parts = [f"{in_range} of {len(measured)} in range", *problems]
    text = "; ".join(parts)
    if missing:
        text += f" ({len(missing)} not present: {', '.join(missing)})"
    return text


# ---------------------------------------------------------------------------
# The one shipped set. Ranges are UMF; source is the table on Glazy's
# "Limit Formulas" help page for the Δ5-6 Val Cushing Glossy limit.
# ---------------------------------------------------------------------------

CUSHING_5_6_KEY = "cushing-5-6-glossy"

BUILTIN_LIMIT_SETS: tuple[dict[str, Any], ...] = (
    {
        "builtin_key": CUSHING_5_6_KEY,
        "name": "Cushing 5-6 Glossy",
        "cone": "5-6",
        "notes": (
            "Val Cushing's cone 5-6 glossy limit formula, as reproduced in "
            "Glazy Help > Concepts > Limit Formulas. Broad guidelines only: "
            "different published sets disagree, decorative glazes often sit "
            "outside them, and inside a range does not prove food safety."
        ),
        "ranges": {
            "KNaO": LimitRange(0.05, 0.6),
            "Li2O": LimitRange(0.0, 0.5),
            "PbO": LimitRange(0.0, 0.6),
            "ZnO": LimitRange(0.0, 0.15),
            "CaO": LimitRange(0.05, 0.6),
            "MgO": LimitRange(0.0, 0.1),
            "BaO": LimitRange(0.0, 0.15),
            "SrO": LimitRange(0.0, 0.15),
            "Al2O3": LimitRange(0.1, 0.3),
            "B2O3": LimitRange(0.0, 1.0),
            "SiO2": LimitRange(1.5, 4.0),
        },
    },
)


def ensure_builtin_limit_sets(conn: sqlite3.Connection) -> None:
    """Insert the shipped sets once, keyed by `builtin_key`.

    A user-created set that happens to share a built-in's name wins: the
    UNIQUE(name) conflict is ignored rather than overwriting their work.
    """
    inserted = False
    for entry in BUILTIN_LIMIT_SETS:
        existing = conn.execute(
            "SELECT id FROM limit_sets WHERE builtin_key = ?", (entry["builtin_key"],)
        ).fetchone()
        if existing is not None:
            continue
        try:
            conn.execute(
                """
                INSERT INTO limit_sets (name, cone, ranges_json, notes, builtin_key)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    entry["name"],
                    entry["cone"],
                    ranges_to_json(entry["ranges"]),
                    entry["notes"],
                    entry["builtin_key"],
                ),
            )
            inserted = True
        except sqlite3.IntegrityError:
            # Someone already has a set with this name. Leave it alone.
            continue
    if inserted:
        conn.commit()


def list_limit_sets(conn: sqlite3.Connection) -> list[LimitSet]:
    rows = conn.execute(
        """
        SELECT * FROM limit_sets
        ORDER BY CASE WHEN builtin_key != '' THEN 0 ELSE 1 END,
                 name COLLATE NOCASE
        """
    ).fetchall()
    return [LimitSet.from_row(row) for row in rows]


def get_limit_set(conn: sqlite3.Connection, set_id: int) -> Optional[LimitSet]:
    row = conn.execute("SELECT * FROM limit_sets WHERE id = ?", (set_id,)).fetchone()
    return LimitSet.from_row(row) if row else None


def get_limit_set_by_key(conn: sqlite3.Connection, builtin_key: str) -> Optional[LimitSet]:
    row = conn.execute(
        "SELECT * FROM limit_sets WHERE builtin_key = ?", (builtin_key,)
    ).fetchone()
    return LimitSet.from_row(row) if row else None


def _clean_name(name: str) -> str:
    clean = str(name or "").strip()
    if not clean:
        raise ValueError("Give this limit set a name.")
    return clean


_COPY_SUFFIX = re.compile(r" \(copy(?: \d+)?\)$")


def _copy_name(conn: sqlite3.Connection, source_name: str) -> str:
    """'X' -> 'X (copy)', then 'X (copy 2)', without stacking suffixes."""
    base = _COPY_SUFFIX.sub("", str(source_name or "").strip()) or "Limit set"
    candidate = f"{base} (copy)"
    counter = 2
    while conn.execute(
        "SELECT 1 FROM limit_sets WHERE name = ? COLLATE NOCASE", (candidate,)
    ).fetchone():
        candidate = f"{base} (copy {counter})"
        counter += 1
    return candidate


def add_limit_set(
    conn: sqlite3.Connection,
    name: str,
    ranges: dict[str, Any],
    cone: str = "",
    notes: str = "",
    builtin_key: str = "",
) -> int:
    clean = _clean_name(name)
    cleaned_ranges = normalize_ranges(ranges)
    try:
        cursor = conn.execute(
            """
            INSERT INTO limit_sets (name, cone, ranges_json, notes, builtin_key)
            VALUES (?, ?, ?, ?, ?)
            """,
            (clean, str(cone or "").strip(), ranges_to_json(cleaned_ranges), str(notes or ""), builtin_key),
        )
    except sqlite3.IntegrityError as exc:
        raise ValueError(f"A limit set named '{clean}' already exists.") from exc
    conn.commit()
    return int(cursor.lastrowid)


def update_limit_set(
    conn: sqlite3.Connection,
    set_id: int,
    name: str,
    ranges: dict[str, Any],
    cone: str = "",
    notes: str = "",
) -> None:
    current = get_limit_set(conn, set_id)
    if current is None:
        raise ValueError("That limit set no longer exists.")
    if current.is_builtin:
        raise ValueError("A built-in limit set is read-only. Duplicate it to edit the copy.")
    clean = _clean_name(name)
    cleaned_ranges = normalize_ranges(ranges)
    try:
        conn.execute(
            """
            UPDATE limit_sets SET name = ?, cone = ?, ranges_json = ?, notes = ?,
                                  updated_at = datetime('now')
            WHERE id = ?
            """,
            (clean, str(cone or "").strip(), ranges_to_json(cleaned_ranges), str(notes or ""), set_id),
        )
    except sqlite3.IntegrityError as exc:
        raise ValueError(f"A limit set named '{clean}' already exists.") from exc
    conn.commit()


def delete_limit_set(conn: sqlite3.Connection, set_id: int) -> None:
    current = get_limit_set(conn, set_id)
    if current is None:
        raise ValueError("That limit set no longer exists.")
    if current.is_builtin:
        raise ValueError("A built-in limit set cannot be deleted.")
    conn.execute("DELETE FROM limit_sets WHERE id = ?", (set_id,))
    conn.commit()


def duplicate_limit_set(conn: sqlite3.Connection, set_id: int, new_name: Optional[str] = None) -> int:
    source = get_limit_set(conn, set_id)
    if source is None:
        raise ValueError("That limit set no longer exists.")
    if new_name is None:
        name = _copy_name(conn, source.name)
    else:
        name = _clean_name(new_name)
        if conn.execute(
            "SELECT 1 FROM limit_sets WHERE name = ? COLLATE NOCASE", (name,)
        ).fetchone():
            raise ValueError(f"A limit set named '{name}' already exists.")
    cursor = conn.execute(
        """
        INSERT INTO limit_sets (name, cone, ranges_json, notes, builtin_key)
        VALUES (?, ?, ?, ?, '')
        """,
        (name, source.cone, ranges_to_json(source.ranges), source.notes),
    )
    conn.commit()
    return int(cursor.lastrowid)

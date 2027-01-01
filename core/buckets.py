"""
Buckets of mixed glaze: which recipe, when it was mixed, how big the batch
was, what it measured and how much is left.

The app prints a label for a bucket; this is the record behind that label.
A bucket lives for months, and the two things that change in that time are
how much is left and the specific gravity you top it up to, which is why the
page built on this makes those two easy to update.

Recipes are the source of truth for what a glaze is: the bucket only points
at one, and deleting the recipe deletes its buckets (see the schema).

No Qt here -- ui/buckets_screen.py is a thin layer over these functions.
"""

from __future__ import annotations

import math
import sqlite3
from dataclasses import dataclass
from datetime import date
from typing import Optional

from core.specific_gravity import (
    DEFAULT_DRY_MATERIAL_SG,
    DEFAULT_TARGET_SG,
    MAX_TARGET_SG,
    MIN_TARGET_SG,
    MIN_TOP_UP_G,
    top_up_for_target_sg,
)

# A glaze is mixed at roughly 1.4-1.5; the widest sane range for a dip or
# spray batch is far inside this, so a value outside it is a typo.
MIN_SG = 0.5
MAX_SG = 3.0


@dataclass
class Bucket:
    """One mixed batch of glaze sitting in a bucket."""

    id: Optional[int] = None
    recipe_id: Optional[int] = None
    mixed_on: str = ""
    batch_grams: Optional[float] = None
    specific_gravity: Optional[float] = None
    grams_left: Optional[float] = None
    target_sg: Optional[float] = None  # NULL = use the app-wide default
    notes: str = ""

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> "Bucket":
        return cls(
            id=row["id"],
            recipe_id=row["recipe_id"],
            mixed_on=row["mixed_on"],
            batch_grams=row["batch_grams"],
            specific_gravity=row["specific_gravity"],
            grams_left=row["grams_left"],
            target_sg=row["target_sg"],
            notes=row["notes"],
        )


def validate(bucket: Bucket) -> None:
    """Raise ValueError with a readable message when a value cannot be true."""
    if bucket.batch_grams is not None and (
        not math.isfinite(bucket.batch_grams) or bucket.batch_grams < 0
    ):
        raise ValueError("A batch cannot weigh less than 0 g.")
    if bucket.grams_left is not None and (
        not math.isfinite(bucket.grams_left) or bucket.grams_left < 0
    ):
        raise ValueError("The amount left cannot be below 0 g.")
    if (
        bucket.batch_grams is not None
        and bucket.grams_left is not None
        and bucket.grams_left > bucket.batch_grams + 0.001
    ):
        raise ValueError("There cannot be more left in the bucket than was mixed.")
    if bucket.specific_gravity is not None and not MIN_SG <= bucket.specific_gravity <= MAX_SG:
        raise ValueError(f"Specific gravity should be between {MIN_SG:g} and {MAX_SG:g}.")
    if bucket.target_sg is not None and (
        not math.isfinite(bucket.target_sg)
        or not MIN_TARGET_SG <= bucket.target_sg <= MAX_TARGET_SG
    ):
        raise ValueError(f"Target SG should be between {MIN_TARGET_SG:g} and {MAX_TARGET_SG:g}.")
    if bucket.mixed_on:
        try:
            date.fromisoformat(bucket.mixed_on)
        except ValueError as exc:
            raise ValueError("Use a date like 2026-12-10.") from exc


def list_buckets(conn: sqlite3.Connection) -> list[Bucket]:
    """Every bucket, newest mix first, so the one in use is near the top."""
    rows = conn.execute(
        "SELECT * FROM buckets ORDER BY mixed_on DESC, id DESC"
    ).fetchall()
    return [Bucket.from_row(row) for row in rows]


def list_buckets_for_recipe(
    conn: sqlite3.Connection, recipe_id: Optional[int]
) -> list[Bucket]:
    """Every bucket holding this recipe, newest mix first."""
    if recipe_id is None:
        return []
    rows = conn.execute(
        "SELECT * FROM buckets WHERE recipe_id = ? ORDER BY mixed_on DESC, id DESC",
        (recipe_id,),
    ).fetchall()
    return [Bucket.from_row(row) for row in rows]


def bucket_sheet_label(bucket: Bucket) -> str:
    """What a printed bench sheet says about the bucket it came from.

    Date and batch size only: the SG and amount left have their own rows on
    the sheet, so repeating them here would print the same numbers twice.
    """
    parts = []
    if bucket.mixed_on:
        parts.append(f"mixed {bucket.mixed_on}")
    if bucket.batch_grams is not None:
        parts.append(f"{bucket.batch_grams:,.0f} g batch")
    return " \u00b7 ".join(parts) or "mix date not recorded"


BUCKET_SG_DEFAULT_SOURCE = "default target SG"


def bucket_estimate_sg(
    bucket: Optional[Bucket], default: float = DEFAULT_TARGET_SG
) -> tuple[float, str]:
    """The SG for a bucket's Water to add estimate, and its source label.

    A bucket's own target SG wins, then its recorded SG, then `default`.
    The source is "target SG", "recorded SG" or BUCKET_SG_DEFAULT_SOURCE.
    """
    if bucket is not None:
        if bucket.target_sg is not None:
            return float(bucket.target_sg), "target SG"
        if bucket.specific_gravity is not None:
            return float(bucket.specific_gravity), "recorded SG"
    return float(default), BUCKET_SG_DEFAULT_SOURCE


def bucket_choice_label(
    bucket: Bucket, dry_material_sg: Optional[float] = None
) -> str:
    """One line for a picker list: the sheet label, then the measurements.

    Two buckets of the same glaze differ by date first, then by batch size.
    The estimate SG comes first so the bucket that sets the Water to add
    estimate is easy to pick; the recorded SG and amount left follow.

    `dry_material_sg` is the recipe's dry-material SG; None uses the default
    average. A bucket whose estimate SG is at or above it gets a note that
    the target cannot be reached.
    """
    parts = [bucket_sheet_label(bucket)]
    estimate_sg, estimate_source = bucket_estimate_sg(bucket)
    parts.append(f"{estimate_source} {estimate_sg:g}")
    if bucket.specific_gravity is not None and bucket.target_sg is not None:
        parts.append(f"recorded SG {bucket.specific_gravity:g}")
    if bucket.grams_left is not None:
        parts.append(f"{bucket.grams_left:,.0f} g left")
    note = bucket_cannot_reach_note(bucket, dry_material_sg)
    if note is not None:
        parts.append(note)
    return " \u00b7 ".join(parts)


def bucket_cannot_reach_note(
    bucket: Bucket, dry_material_sg: Optional[float] = None
) -> Optional[str]:
    """The cannot-reach marker for a bucket, or None when its SG is reachable.

    `dry_material_sg` is the recipe's dry-material SG; None uses the default
    average. The estimate SG is the bucket's target SG, else its recorded SG,
    else 1.45 (see bucket_estimate_sg).
    """
    estimate_sg, _ = bucket_estimate_sg(bucket)
    dry_sg = DEFAULT_DRY_MATERIAL_SG if dry_material_sg is None else dry_material_sg
    if estimate_sg < dry_sg:
        return None
    return f"cannot reach target: target SG must be below the dry-material SG {dry_sg:g}"


def bucket_choice_dry_sg_note(dry_material_sg: Optional[float]) -> Optional[str]:
    """Picker note when the recipe has no saved dry-material SG, else None.

    The choices then compare each bucket with the default average, so the
    note says which value they use.
    """
    if dry_material_sg is not None:
        return None
    return (
        "This recipe has no saved dry-material SG, so the choices use "
        f"an average dry-material SG of {DEFAULT_DRY_MATERIAL_SG:g}."
    )


def latest_bucket(conn: sqlite3.Connection, recipe_id: Optional[int]) -> Optional[Bucket]:
    """The newest bucket holding this recipe, or None when there is no record."""
    if recipe_id is None:
        return None
    row = conn.execute(
        "SELECT * FROM buckets WHERE recipe_id = ? ORDER BY mixed_on DESC, id DESC LIMIT 1",
        (recipe_id,),
    ).fetchone()
    return Bucket.from_row(row) if row is not None else None


def add_bucket(conn: sqlite3.Connection, bucket: Bucket) -> int:
    """Insert one bucket and return its id."""
    validate(bucket)
    cursor = conn.execute(
        """
        INSERT INTO buckets
            (recipe_id, mixed_on, batch_grams, specific_gravity, grams_left, target_sg, notes)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            bucket.recipe_id,
            bucket.mixed_on,
            bucket.batch_grams,
            bucket.specific_gravity,
            bucket.grams_left,
            bucket.target_sg,
            bucket.notes,
        ),
    )
    conn.commit()
    bucket.id = int(cursor.lastrowid)
    return bucket.id


def update_bucket(conn: sqlite3.Connection, bucket: Bucket) -> None:
    """Save every editable field of an existing bucket."""
    if bucket.id is None:
        raise ValueError("That bucket has not been saved yet.")
    validate(bucket)
    cursor = conn.execute(
        """
        UPDATE buckets
           SET recipe_id = ?, mixed_on = ?, batch_grams = ?,
               specific_gravity = ?, grams_left = ?, target_sg = ?, notes = ?,
               updated_at = datetime('now')
         WHERE id = ?
        """,
        (
            bucket.recipe_id,
            bucket.mixed_on,
            bucket.batch_grams,
            bucket.specific_gravity,
            bucket.grams_left,
            bucket.target_sg,
            bucket.notes,
            bucket.id,
        ),
    )
    conn.commit()
    if cursor.rowcount == 0:
        raise ValueError("That bucket is no longer in the database.")


def apply_top_up(
    bucket: Bucket,
    target_sg: Optional[float] = None,
    dry_material_sg: float = DEFAULT_DRY_MATERIAL_SG,
    on: Optional[str] = None,
) -> Bucket:
    """Return a copy of `bucket` with one top-up recorded.

    The suggested dry material or water (from `top_up_for_target_sg`) is
    added to the amount left, the specific gravity becomes `target_sg` (the
    bucket's own target when not given), and a dated line naming the amount
    added is appended to the notes. The copy keeps that target SG. Raises
    ValueError when there is nothing to record or the result breaks a
    bucket rule (for example, more left than was mixed).
    """
    if bucket.specific_gravity is None or bucket.grams_left is None:
        raise ValueError("Enter the measured SG and the amount left first.")
    if target_sg is None:
        target_sg = bucket.target_sg if bucket.target_sg is not None else DEFAULT_TARGET_SG
    top_up = top_up_for_target_sg(
        bucket.specific_gravity, bucket.grams_left, target_sg, dry_material_sg
    )
    if top_up is None:
        raise ValueError("The top-up cannot be worked out from these numbers.")
    kind, grams = top_up
    if kind not in ("dry", "water") or grams < MIN_TOP_UP_G:
        raise ValueError("The bucket is already at the target SG; there is no top-up to record.")
    amount = f"{grams:,.1f}" if grams < 10 else f"{grams:,.0f}"
    if kind == "dry":
        added = f"{amount} g of dry material"
    else:
        added = f"{amount} g ({amount} mL) of water"
    day = on or date.today().isoformat()
    line = f"{day}: topped up with about {added}, SG {bucket.specific_gravity:g} to {target_sg:g}"
    notes = f"{bucket.notes}\n{line}" if bucket.notes else line
    updated = Bucket(
        id=bucket.id,
        recipe_id=bucket.recipe_id,
        mixed_on=bucket.mixed_on,
        batch_grams=bucket.batch_grams,
        specific_gravity=target_sg,
        grams_left=round(bucket.grams_left + grams, 1),
        target_sg=target_sg,
        notes=notes,
    )
    validate(updated)
    return updated


def delete_bucket(conn: sqlite3.Connection, bucket_id: int) -> None:
    conn.execute("DELETE FROM buckets WHERE id = ?", (bucket_id,))
    conn.commit()


def remaining_percent(bucket: Bucket) -> Optional[float]:
    """How much of the batch is left, 0-100; None when either number is unknown."""
    if bucket.batch_grams is None or bucket.grams_left is None or bucket.batch_grams <= 0:
        return None
    return round(bucket.grams_left / bucket.batch_grams * 100.0, 1)

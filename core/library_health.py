"""
One list of everything in a library that needs a fix.

The app already looks for each of these problems on its own screen or in its own
dialog: an analysis that cannot be trusted (core.materials_audit), two rows for
one real material (core.material_merge), an old backup (core.backup), photo files
nothing points at (core.photo_store), stock at or below its reorder point
(core.models) and starter names a material is missing (core.seed). Each one is
only useful if you remember to open it.

This module asks all six and returns their answers in one shape, so the window
can show them together. It reads only: nothing here writes a row, a file or a
backup. Each check names the place that can fix it.

All six checks are always returned, in a fixed order, so "nothing to fix" means
all six passed rather than "nothing ran".
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from core.backup import BACKUP_STALE_DAYS, stale_backup_note
from core.material_merge import duplicate_candidates
from core.materials_audit import audit_materials
from core.models import list_low_stock
from core.photo_store import orphan_photo_paths
from core.seed import missing_seed_aliases

MATERIALS_AUDIT = "materials_audit"
DUPLICATE_MATERIALS = "duplicate_materials"
STALE_BACKUP = "stale_backup"
UNUSED_PHOTOS = "unused_photos"
LOW_STOCK = "low_stock"
STARTER_ALIASES = "starter_aliases"

CHECK_TITLES = {
    MATERIALS_AUDIT: "Materials audit",
    DUPLICATE_MATERIALS: "Duplicate materials",
    STALE_BACKUP: "Database backup",
    UNUSED_PHOTOS: "Unused photo files",
    LOW_STOCK: "Low stock",
    STARTER_ALIASES: "Starter aliases",
}


@dataclass(frozen=True)
class CheckRow:
    """One thing to look at: what it is, and what is wrong with it."""

    item: str
    detail: str


@dataclass(frozen=True)
class LibraryCheck:
    """One check, with a row per problem it found and the place that fixes it."""

    key: str
    fix: str
    rows: tuple[CheckRow, ...] = ()

    @property
    def title(self) -> str:
        return CHECK_TITLES[self.key]

    @property
    def count(self) -> int:
        return len(self.rows)

    @property
    def clear(self) -> bool:
        return not self.rows


def _audit(conn: sqlite3.Connection) -> LibraryCheck:
    rows = tuple(
        CheckRow(
            item=finding.material_name,
            detail=f"{finding.detail} Used in: {finding.used_in}.",
        )
        for finding in audit_materials(conn)
    )
    return LibraryCheck(MATERIALS_AUDIT, "Materials Audit tab → Edit material…", rows)


def _duplicates(conn: sqlite3.Connection) -> LibraryCheck:
    rows = tuple(
        CheckRow(
            item=" / ".join(material.name for material in group),
            detail=f"{len(group)} rows look like the same material.",
        )
        for group in duplicate_candidates(conn)
    )
    return LibraryCheck(DUPLICATE_MATERIALS, "Tools → Merge duplicate materials…", rows)


def _backup(
    db_path: Path, now: datetime | None, max_age_days: int | None = None
) -> LibraryCheck:
    if max_age_days is None:
        max_age_days = BACKUP_STALE_DAYS
    note = stale_backup_note(db_path, now=now, max_age_days=max_age_days)
    rows = (CheckRow("Database backup", note),) if note else ()
    return LibraryCheck(STALE_BACKUP, "File → Back up database now", rows)


def _photos(conn: sqlite3.Connection, data_dir: Path) -> LibraryCheck:
    rows = tuple(
        CheckRow(relative, "No firing test, uploaded glaze photo or hero photo points at this file.")
        for relative in orphan_photo_paths(conn, data_dir)
    )
    return LibraryCheck(UNUSED_PHOTOS, "Tools → Photo cleanup…", rows)


def _low_stock(conn: sqlite3.Connection) -> LibraryCheck:
    rows = tuple(
        CheckRow(
            item.material_name or f"Material {item.material_id}",
            f"{item.quantity:g} {item.unit} on hand; "
            f"reorder at {item.reorder_threshold:g} {item.unit}.",
        )
        for item in list_low_stock(conn)
    )
    return LibraryCheck(
        LOW_STOCK, "Inventory… then add stock, or lower the reorder point", rows
    )


def _aliases(conn: sqlite3.Connection) -> LibraryCheck:
    rows = tuple(
        CheckRow(material.name, "Missing starter names: " + ", ".join(extra) + ".")
        for material, extra in missing_seed_aliases(conn)
    )
    return LibraryCheck(
        STARTER_ALIASES, "Tools → Add starter aliases to existing materials…", rows
    )


def check_library(
    conn: sqlite3.Connection,
    db_path: Path | str,
    now: datetime | None = None,
    max_age_days: int | None = None,
) -> list[LibraryCheck]:
    """Run all six checks and return them in one fixed order.

    The photo check looks in the database's own folder, which holds
    `recipe_files/`. `now` is for the backup age check, so a test does not
    depend on the clock. `max_age_days` is the user's "Warn after" setting;
    None keeps the default so the status bar and this list agree.
    """
    db_path = Path(db_path)
    return [
        _audit(conn),
        _duplicates(conn),
        _backup(db_path, now, max_age_days),
        _photos(conn, db_path.resolve().parent),
        _low_stock(conn),
        _aliases(conn),
    ]


def summarise(checks: list[LibraryCheck]) -> str:
    """A one-line count for the window's heading."""
    needing = [check for check in checks if not check.clear]
    if not needing:
        return f"All {len(checks)} checks are clear. Nothing in this library needs a fix."
    problems = sum(check.count for check in needing)
    parts = ", ".join(f"{check.title} ({check.count})" for check in needing)
    return f"{problems} thing(s) to fix in {len(needing)} of {len(checks)} checks: {parts}."

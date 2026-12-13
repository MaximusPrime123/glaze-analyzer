"""
Populate the materials table from core.seed_data.SEED_MATERIALS.

Idempotent: re-running only inserts seed materials the library does not have
yet, so it's safe to call on every app startup.

A seed material counts as present when any name it answers to is already in
the library. That works both ways round: rename "Kyanite" to "Kyanite 48
(mine)" and keep "Kyanite" as an alias, or simply keep the library's own
"Kyanite 48", and the seed entry is not added a second time. Nothing already
in the table is ever updated -- an analysis the user edited stays as they
typed it.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from core.backup import create_backup
from core.models import Material, add_material
from core.seed_data import SEED_MATERIALS


def _known_names(conn: sqlite3.Connection) -> set[str]:
    """Every name and alias already in the library, trimmed and lowercased."""
    known: set[str] = set()
    for name, aliases in conn.execute("SELECT name, aliases FROM materials"):
        known.add(str(name).strip().lower())
        try:
            for alias in json.loads(aliases or "[]"):
                known.add(str(alias).strip().lower())
        except (TypeError, ValueError):
            continue
    return known


def _names_of(entry: dict) -> set[str]:
    """Every name a seed entry answers to, trimmed and lowercased."""
    names = {str(entry["name"]).strip().lower()}
    names.update(str(alias).strip().lower() for alias in entry.get("aliases", []))
    return names


def missing_seed_materials(conn: sqlite3.Connection) -> list[dict]:
    """The seed entries the library does not have yet, in seed order.

    A seed entry counts as present when any name it answers to is already in
    the library, so "Kyanite 48" keeps "Kyanite" out just as well as a
    material renamed to keep "Kyanite" as an alias.
    """
    known = _known_names(conn)
    return [entry for entry in SEED_MATERIALS if not _names_of(entry) & known]


def seed_materials(conn: sqlite3.Connection) -> tuple[int, int]:
    """Insert seed materials that don't already exist.

    Returns (num_inserted, num_skipped_existing).
    """
    missing = missing_seed_materials(conn)
    inserted = 0
    for entry in missing:
        m = Material(
            id=None,
            name=entry["name"],
            aliases=entry.get("aliases", []),
            category=entry.get("category", "other"),
            oxide_analysis=entry.get("oxide_analysis", {}),
            loi=entry.get("loi"),
            cost_per_unit=entry.get("cost_per_unit"),
            cost_unit=entry.get("cost_unit", "lb"),
            usage_count=0,
            source_notes=entry.get("source_notes", ""),
            verified=entry.get("verified", True),
        )
        add_material(conn, m)
        inserted += 1
    return inserted, len(SEED_MATERIALS) - inserted


def add_missing_seed_materials(
    conn: sqlite3.Connection, db_path: Path
) -> tuple[int, Path]:
    """Add the seed materials the library lacks, after a backup copy.

    The one path both the Tools menu and tools/add_seed_materials.py take, so
    the two cannot drift on the rules: only absent names are inserted, nothing
    already in the library is updated, and a copy exists before any write.

    Returns (num_inserted, backup_path), so a caller can name the copy.
    """
    backup = create_backup(conn, db_path)
    inserted, _ = seed_materials(conn)
    conn.commit()
    return inserted, backup

"""
Populate the materials table from core.seed_data.SEED_MATERIALS.

Idempotent: re-running will skip materials that already exist (matched
by name) rather than creating duplicates, so it's safe to call on every
app startup.
"""

from __future__ import annotations

import sqlite3

from core.models import Material, add_material, get_material_by_name
from core.seed_data import SEED_MATERIALS


def seed_materials(conn: sqlite3.Connection) -> tuple[int, int]:
    """Insert seed materials that don't already exist.

    Returns (num_inserted, num_skipped_existing).
    """
    inserted = 0
    skipped = 0
    for entry in SEED_MATERIALS:
        existing = get_material_by_name(conn, entry["name"])
        if existing is not None:
            skipped += 1
            continue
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
    return inserted, skipped

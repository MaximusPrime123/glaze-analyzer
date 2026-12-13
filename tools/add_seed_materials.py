#!/usr/bin/env python3
"""
Add the seed materials a library does not have yet, or the starter aliases its
materials lack.

A database made before a seed change keeps what it was made with: the app does
not add new seed rows by itself. Re-running init_db.py does add them, but this
script does only that step, so it can say exactly what will happen before it
happens.

Safety, in the order the script does it:
  * the preview opens the database read-only, so looking at a library cannot
    change the file;
  * nothing is written unless you pass --apply;
  * a seed material is added only when none of its names is already in the
    library, so a material you renamed, or one you have under a seed alias
    such as "Kyanite 48" for "Kyanite", is not added twice;
  * it never updates a material that is already there, so an analysis you
    edited stays as you typed it;
  * with --aliases it writes only alias lists, and only the starter names a
    row lacks, so the analysis is untouched there too;
  * with --apply it copies the database into the backups folder first, and
    prints where that copy is.

Usage:
    python tools/add_seed_materials.py
    python tools/add_seed_materials.py --apply
    python tools/add_seed_materials.py --aliases
    python tools/add_seed_materials.py --aliases --apply
    python tools/add_seed_materials.py --db "C:/path/to/data/glaze_analyzer.db"
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from core.database import DEFAULT_DB_PATH, get_connection  # noqa: E402
from core.models import material_count  # noqa: E402
from core.seed import (  # noqa: E402
    add_missing_seed_aliases,
    add_missing_seed_materials,
    missing_seed_aliases,
    missing_seed_materials,
)
from core.seed_data import SEED_MATERIALS  # noqa: E402


def read_only(path: Path) -> sqlite3.Connection:
    """The database, for reading. A write on this connection is refused."""
    conn = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def report_materials(path: Path, missing: list[dict], materials_now: int, apply: bool) -> int:
    print(f"Library: {path}")
    print(f"Seed materials: {len(SEED_MATERIALS)}")
    print(f"Materials now: {materials_now}")
    if not missing:
        print("Nothing to add: the library already has every seed material.")
        return 0
    print(f"To add: {len(missing)}")
    for entry in missing:
        print(f"  {entry['name']}  ({entry['category']})")
    if not apply:
        print("Nothing written. Run again with --apply to add them.")
        return 0

    conn = get_connection(path)
    try:
        inserted, backup = add_missing_seed_materials(conn, path)
        print(f"Added {inserted}.")
        print(f"Materials now: {material_count(conn)}")
        print(f"Backup: {backup}")
        return 0
    finally:
        conn.close()


def report_aliases(
    path: Path, plan: list[tuple[object, list[str]]], materials_now: int, apply: bool
) -> int:
    print(f"Library: {path}")
    print(f"Materials now: {materials_now}")
    if not plan:
        print("Nothing to add: every material already answers to its starter names.")
        return 0
    total = sum(len(extra) for _material, extra in plan)
    rows_word = "material" if len(plan) == 1 else "materials"
    print(f"To add: {total} names on {len(plan)} {rows_word}")
    for material, extra in plan:
        print(f"  {material.name}: {', '.join(extra)}")
    if not apply:
        print("Nothing written. Run again with --apply to add them.")
        return 0

    conn = get_connection(path)
    try:
        rows, added, backup = add_missing_seed_aliases(conn, path)
        rows_word = "material" if rows == 1 else "materials"
        print(f"Added {added} names to {rows} {rows_word}.")
        print(f"Backup: {backup}")
        return 0
    finally:
        conn.close()


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Add the seed materials a library does not have yet, or the starter "
            "aliases its materials lack."
        ),
    )
    parser.add_argument(
        "--db",
        type=Path,
        default=DEFAULT_DB_PATH,
        help=f"Path to the database file (default: {DEFAULT_DB_PATH})",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="write the change, after making a backup copy of the database",
    )
    parser.add_argument(
        "--aliases",
        action="store_true",
        help=(
            "give the materials already in the library the starter names they "
            "lack, instead of adding materials"
        ),
    )
    args = parser.parse_args()

    path = args.db.expanduser().resolve()
    if not path.is_file():
        print(f"No database at {path}.")
        return 1

    preview = read_only(path)
    try:
        materials_now = material_count(preview)
        if args.aliases:
            plan = missing_seed_aliases(preview)
        else:
            missing = missing_seed_materials(preview)
    finally:
        preview.close()

    if args.aliases:
        return report_aliases(path, plan, materials_now, args.apply)
    return report_materials(path, missing, materials_now, args.apply)


if __name__ == "__main__":
    raise SystemExit(main())

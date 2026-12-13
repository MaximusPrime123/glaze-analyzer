#!/usr/bin/env python3
"""
Add the seed materials a library does not have yet.

A database made before a seed change keeps the materials it was made with:
the app does not add new seed rows by itself. Re-running init_db.py does add
them, but this script does only that step, so it can say exactly what will
happen before it happens.

Safety, in the order the script does it:
  * the preview opens the database read-only, so looking at a library cannot
    change the file;
  * nothing is written unless you pass --apply;
  * it inserts only seed materials whose name and aliases are all absent, so a
    seed material you renamed (with the old name kept as an alias) is left
    alone and is not added twice;
  * it never updates a material that is already there, so an analysis you
    edited stays as you typed it;
  * with --apply it copies the database into the backups folder first, and
    prints where that copy is.

Usage:
    python tools/add_seed_materials.py
    python tools/add_seed_materials.py --apply
    python tools/add_seed_materials.py --db "C:/path/to/data/glaze_analyzer.db"
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from core.backup import create_backup  # noqa: E402  (path set above)
from core.database import DEFAULT_DB_PATH, get_connection  # noqa: E402
from core.models import material_count  # noqa: E402
from core.seed import missing_seed_materials, seed_materials  # noqa: E402
from core.seed_data import SEED_MATERIALS  # noqa: E402


def read_only(path: Path) -> sqlite3.Connection:
    """The database, for reading. A write on this connection is refused."""
    conn = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Add the seed materials a library does not have yet.",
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
    args = parser.parse_args()

    path = args.db.expanduser().resolve()
    if not path.is_file():
        print(f"No database at {path}.")
        return 1

    preview = read_only(path)
    try:
        missing = missing_seed_materials(preview)
        materials_now = material_count(preview)
    finally:
        preview.close()

    print(f"Library: {path}")
    print(f"Seed materials: {len(SEED_MATERIALS)}")
    print(f"Materials now: {materials_now}")
    if not missing:
        print("Nothing to add: the library already has every seed material.")
        return 0
    print(f"To add: {len(missing)}")
    for entry in missing:
        print(f"  {entry['name']}  ({entry['category']})")
    if not args.apply:
        print("Nothing written. Run again with --apply to add them.")
        return 0

    conn = get_connection(path)
    try:
        backup = create_backup(conn, path)
        inserted, _ = seed_materials(conn)
        conn.commit()
        print(f"Added {inserted}.")
        print(f"Materials now: {material_count(conn)}")
        print(f"Backup: {backup}")
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())

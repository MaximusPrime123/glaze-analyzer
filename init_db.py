#!/usr/bin/env python3
"""
Initialize the glaze analyzer database and populate it with seed materials.

Usage:
    python init_db.py [--db-path PATH]

Safe to re-run: schema creation and seeding are both idempotent.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from core.database import DEFAULT_DB_PATH, init_db
from core.models import material_count
from core.seed import seed_materials


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--db-path",
        type=Path,
        default=DEFAULT_DB_PATH,
        help=f"Path to the SQLite database file (default: {DEFAULT_DB_PATH})",
    )
    args = parser.parse_args()

    conn = init_db(args.db_path)
    inserted, skipped = seed_materials(conn)
    total = material_count(conn)

    print(f"Database ready at: {args.db_path}")
    print(f"Seed materials inserted: {inserted}")
    print(f"Seed materials already present (skipped): {skipped}")
    print(f"Total materials in database: {total}")

    conn.close()


if __name__ == "__main__":
    main()

"""
Shared setup for verification suites that need materials to run against.

Every suite must use its OWN throwaway database. The app's real
data/glaze_analyzer.db is the user's studio library, and simply opening it
runs the schema/migration script against that file -- a suite that called
get_connection() with no path was quietly advertising "this is safe" while
touching the live data, and its assertions depended on whatever materials the
file happened to contain.

Suites live in tests/ and are run as plain scripts (python tests/verify_x.py),
so importing this needs the tests directory on sys.path:

    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from support import seeded_conn
"""

from __future__ import annotations

import atexit
import shutil
import sqlite3
import tempfile
from pathlib import Path

from core.database import init_db
from core.seed import seed_materials


def seeded_conn(prefix: str) -> sqlite3.Connection:
    """Open a temp database holding the seed materials, removed at exit.

    `prefix` only labels the temp directory, so a directory left behind (a
    killed run skips cleanup) can be traced to the suite that made it.
    """
    tmp = tempfile.mkdtemp(prefix=f"glaze_{prefix}_")
    conn = init_db(Path(tmp) / "test.db")
    seed_materials(conn)

    def _cleanup() -> None:
        try:
            conn.close()
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    atexit.register(_cleanup)
    return conn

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
import re
import shutil
import sqlite3
import tempfile
from pathlib import Path

from core.database import init_db
from core.seed import seed_materials


_MEDIA_BOX = re.compile(rb"/MediaBox\s*\[\s*0\s+0\s+([0-9.]+)\s+([0-9.]+)\s*\]")


def pdf_page_count(pdf_bytes: bytes) -> int:
    """How many pages a Qt-written PDF has (counts page objects)."""
    return pdf_bytes.count(b"/Type /Page") - pdf_bytes.count(b"/Type /Pages")


def pdf_page_size(pdf_bytes: bytes) -> tuple[float, float]:
    """The first page's width and height in points, read from the PDF bytes.

    Reading the file with Qt would keep it open on Windows, which blocks a
    temp folder's cleanup; the page size is plain text in the document.
    """
    match = _MEDIA_BOX.search(pdf_bytes)
    if not match:
        return (0.0, 0.0)
    return (float(match.group(1)), float(match.group(2)))


def pdf_outline_entries(pdf_bytes: bytes) -> list[tuple[str, int]]:
    """The outline panel Qt reads back from a PDF: (title, 1-based page).

    The bytes go through a QBuffer rather than a path, because QPdfDocument
    keeps a file open on Windows and that blocks a temp folder's cleanup.
    """
    from PySide6.QtCore import QBuffer, QByteArray, QModelIndex
    from PySide6.QtPdf import QPdfBookmarkModel, QPdfDocument

    buffer = QBuffer()
    buffer.setData(QByteArray(pdf_bytes))
    buffer.open(QBuffer.OpenModeFlag.ReadOnly)
    document = QPdfDocument()
    document.load(buffer)
    model = QPdfBookmarkModel()
    model.setDocument(document)
    root = QModelIndex()
    entries: list[tuple[str, int]] = []
    for row in range(model.rowCount(root)):
        index = model.index(row, 0, root)
        entries.append(
            (
                str(model.data(index, QPdfBookmarkModel.Role.Title)),
                int(model.data(index, QPdfBookmarkModel.Role.Page)) + 1,
            )
        )
    document.close()
    buffer.close()
    return entries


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

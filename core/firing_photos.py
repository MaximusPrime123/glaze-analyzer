"""
Per-photo captions and order for one firing test's photos.

A firing test keeps its photos as a JSON list in `firing_tests.photo_paths`,
so that list's own order already is the order the photos are shown and
printed in -- moving a photo is a move inside the list, with no position
column to fall out of step. A caption needs somewhere to live that does not
depend on position, so captions are stored by path in
`firing_tests.photo_captions` (schema 16).

Keeping a caption with its path, rather than with a position, is what makes
removing the first of three photos leave the other captions on their own
photos.

These helpers write one column at a time and commit, the same way
set_recipe_hero_photo does, so a caption or a move never puts the rest of the
firing test through an ordinary save.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Optional

# A caption is a short label for one photo -- "rim", "crazing close-up" --
# not a second notes field. The limit keeps it readable in a list row and in
# the gallery's one-line footer.
MAX_CAPTION_LENGTH = 120


def clean_caption(text: str) -> str:
    """One line, single-spaced, at most MAX_CAPTION_LENGTH characters."""
    words = " ".join((text or "").split())
    return words[:MAX_CAPTION_LENGTH]


def photo_entries(firing_test) -> list[tuple[str, str]]:
    """(path, caption) for every photo, in the order stored on the test."""
    captions = firing_test.photo_captions or {}
    return [(path, captions.get(path, "")) for path in firing_test.photo_paths]


def photo_label(path: str, caption: str) -> str:
    """How one photo reads in a list: its file name, then its caption."""
    name = Path(path or "").name
    return f"{name} -- {caption}" if caption else name


def _read(conn: sqlite3.Connection, firing_test_id: int) -> Optional[tuple[list[str], dict[str, str]]]:
    """The stored photo list and caption map, or None if the test is gone."""
    row = conn.execute(
        "SELECT photo_paths, photo_captions FROM firing_tests WHERE id = ?",
        (firing_test_id,),
    ).fetchone()
    if row is None:
        return None
    try:
        paths = json.loads(row["photo_paths"] or "[]")
    except (TypeError, ValueError):
        paths = []
    try:
        captions = json.loads(row["photo_captions"] or "{}")
    except (TypeError, ValueError):
        captions = {}
    if not isinstance(captions, dict):
        captions = {}
    if not isinstance(paths, list):
        paths = []
    return [str(path) for path in paths], {str(k): str(v) for k, v in captions.items()}


def set_photo_caption(
    conn: sqlite3.Connection, firing_test_id: int, path: str, caption: str
) -> bool:
    """Store one photo's caption; empty clears it.

    Returns False when the test does not hold that photo -- a stale selection
    must not put a caption on a row that has no such file.
    """
    stored = _read(conn, firing_test_id)
    if stored is None:
        return False
    paths, captions = stored
    if path not in paths:
        return False
    cleaned = clean_caption(caption)
    if cleaned:
        captions[path] = cleaned
    else:
        captions.pop(path, None)
    conn.execute(
        "UPDATE firing_tests SET photo_captions = ? WHERE id = ?",
        (json.dumps(captions), firing_test_id),
    )
    conn.commit()
    return True


def forget_photo_caption(conn: sqlite3.Connection, firing_test_id: int, path: str) -> None:
    """Drop a removed photo's caption, so a later photo cannot inherit it."""
    stored = _read(conn, firing_test_id)
    if stored is None:
        return
    _, captions = stored
    if path not in captions:
        return
    captions.pop(path, None)
    conn.execute(
        "UPDATE firing_tests SET photo_captions = ? WHERE id = ?",
        (json.dumps(captions), firing_test_id),
    )
    conn.commit()


def move_photo(conn: sqlite3.Connection, firing_test_id: int, path: str, delta: int) -> bool:
    """Move one photo `delta` places in its test's own list.

    Returns False and writes nothing at either end, so the button that has
    nowhere left to go is a no-op rather than a wrap-around.
    """
    if delta == 0:
        return False
    stored = _read(conn, firing_test_id)
    if stored is None:
        return False
    paths, _ = stored
    if path not in paths:
        return False
    index = paths.index(path)
    target = index + delta
    if target < 0 or target >= len(paths):
        return False
    paths.insert(target, paths.pop(index))
    conn.execute(
        "UPDATE firing_tests SET photo_paths = ? WHERE id = ?",
        (json.dumps(paths), firing_test_id),
    )
    conn.commit()
    return True

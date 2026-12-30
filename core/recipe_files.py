"""
Per-recipe file storage (Phase 5): each recipe gets its own folder,
co-located with whatever database file is actually in use (derived from
the connection itself via PRAGMA database_list, not a hardcoded path --
so tests running against a throwaway database never touch the real
app's files), for firing-test photo attachments. Deleting a recipe
deletes this whole folder in one step (see core.models.delete_recipe)
rather than needing to track down individual photo files scattered
elsewhere.

Photos are stored on disk and referenced by path only -- never as a
BLOB in the database, per the Phase 5 brief.
"""

from __future__ import annotations

import re
import shutil
import sqlite3
from dataclasses import dataclass
from pathlib import Path

RECIPE_FILES_SUBDIR = "recipe_files"


def data_dir(conn: sqlite3.Connection) -> Path:
    """The folder the open database lives in (photos are relative to it)."""
    row = conn.execute("PRAGMA database_list").fetchone()
    path = ""
    if row is not None:
        try:
            path = str(row["file"] or "")
        except (IndexError, KeyError, TypeError):
            path = str(row[2] or "") if len(row) > 2 else ""
    if not path:
        # An in-memory database has no folder; resolving the empty path would
        # otherwise point at the parent of the working directory.
        raise ValueError("This database has no file, so it has no photo folder.")
    return Path(path).resolve().parent


# Kept for existing callers; new code should use the public name.
_data_dir = data_dir


def recipe_folder(conn: sqlite3.Connection, recipe_id: int) -> Path:
    return _data_dir(conn) / RECIPE_FILES_SUBDIR / str(recipe_id)


def store_photo(conn: sqlite3.Connection, recipe_id: int, source_path: str | Path) -> str:
    """Copies `source_path` into this recipe's own folder (creating it
    if needed), de-duplicating the filename if one already exists there
    rather than overwriting it, and returns a path RELATIVE to the
    database's own directory -- portable if the whole data folder is
    moved or copied together, unlike an absolute path baked in at copy
    time."""
    source = Path(source_path)
    folder = recipe_folder(conn, recipe_id)
    folder.mkdir(parents=True, exist_ok=True)

    dest = folder / source.name
    counter = 1
    while dest.exists():
        dest = folder / f"{source.stem} ({counter}){source.suffix}"
        counter += 1

    shutil.copy2(source, dest)
    # .as_posix() (forward slashes) rather than str() -- keeps the
    # stored path portable if the data folder is ever moved to a
    # non-Windows machine; pathlib accepts forward slashes fine on
    # Windows too, so resolve_photo_path() below doesn't need to care.
    return dest.relative_to(_data_dir(conn)).as_posix()


def store_photo_bytes(
    conn: sqlite3.Connection,
    recipe_id: int,
    filename: str,
    data: bytes,
) -> str:
    """Write photo bytes into this recipe's own folder, with a safe file name.

    Used when a photo arrives inside a file instead of from a path on disk.
    Returns the path relative to the database's own directory, the same as
    store_photo, and never overwrites an existing file.
    """
    folder = recipe_folder(conn, recipe_id)
    folder.mkdir(parents=True, exist_ok=True)
    raw = Path(str(filename or "")).name.strip() or "phone-photo.jpg"
    stem = Path(raw).stem or "phone-photo"
    suffix = Path(raw).suffix.lower()
    if suffix not in (".jpg", ".jpeg", ".png", ".webp", ".gif"):
        suffix = ".jpg"
    stem = re.sub(r"[^A-Za-z0-9._-]+", "-", stem).strip(".-") or "phone-photo"
    dest = folder / f"{stem}{suffix}"
    counter = 1
    while dest.exists():
        dest = folder / f"{stem} ({counter}){suffix}"
        counter += 1
    dest.write_bytes(data)
    return dest.relative_to(_data_dir(conn)).as_posix()


def resolve_photo_path(conn: sqlite3.Connection, relative_path: str) -> Path:
    """The absolute path for a photo_paths entry, for opening/displaying it."""
    return _data_dir(conn) / relative_path


def delete_photo(conn: sqlite3.Connection, relative_path: str) -> None:
    """Removes one stored photo file. Missing files are a no-op --
    whatever the caller's cleaning up for is already accomplished.

    A path outside the recipe photo store is ignored, so a crafted imported
    path cannot trigger a delete elsewhere on disk.
    """
    target = resolve_photo_path(conn, relative_path).resolve()
    root = (_data_dir(conn) / RECIPE_FILES_SUBDIR).resolve()
    if not target.is_relative_to(root):
        return
    target.unlink(missing_ok=True)


def delete_recipe_folder(conn: sqlite3.Connection, recipe_id: int) -> None:
    shutil.rmtree(recipe_folder(conn, recipe_id), ignore_errors=True)


@dataclass(frozen=True)
class MissingPhoto:
    """A photo path the database still references but disk no longer has.

    restore_backup() replaces the photo folder with the backup's, so a
    reference can also dangle because a backup was taken before photos were
    included. Either way the app should say which files are gone rather than
    show an empty viewer with no explanation.
    """

    recipe_id: int
    firing_test_id: int | None  # None = the recipe's hero photo or an uploaded glaze photo
    path: str


def missing_photos(conn: sqlite3.Connection) -> list[MissingPhoto]:
    """Every referenced photo file that is not on disk, in recipe order."""
    import json

    missing: list[MissingPhoto] = []
    for row in conn.execute(
        "SELECT id, recipe_id, photo_paths FROM firing_tests ORDER BY recipe_id, id"
    ).fetchall():
        try:
            paths = json.loads(row["photo_paths"] or "[]")
        except (TypeError, ValueError):
            paths = []
        if not isinstance(paths, list):
            paths = []
        for path in paths:
            if not isinstance(path, str) or not path:
                continue
            if not resolve_photo_path(conn, path).is_file():
                missing.append(MissingPhoto(row["recipe_id"], row["id"], path))
    for row in conn.execute(
        "SELECT id, hero_photo FROM recipes WHERE hero_photo != ''"
    ).fetchall():
        if not resolve_photo_path(conn, row["hero_photo"]).is_file():
            missing.append(MissingPhoto(row["id"], None, row["hero_photo"]))
    for row in conn.execute(
        "SELECT recipe_id, photo_path FROM recipe_photos ORDER BY recipe_id, id"
    ).fetchall():
        if not resolve_photo_path(conn, row["photo_path"]).is_file():
            missing.append(MissingPhoto(row["recipe_id"], None, row["photo_path"]))
    return missing

"""
Photo-store hygiene: what the database references, what is actually on disk,
and how the two drift apart.

Every firing photo is a file under `recipe_files/<recipe_id>/` referenced by a
relative path from `firing_tests.photo_paths` or `recipes.hero_photo` (see
core.recipe_files). Nothing removes a file when its firing test is deleted,
when a photo is swapped out of a test, or when a recipe folder is restored from
an older backup -- so files accumulate that nothing points at. Backups copy the
whole folder, which makes that accumulation permanent and multiplicative.

This module only reports and removes unreferenced files; it never touches a
referenced photo, and it refuses to operate outside `recipe_files/`.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from core.recipe_files import RECIPE_FILES_SUBDIR

# Read files in chunks rather than whole: a firing photo is a phone camera
# JPEG and a library can hold thousands.
_HASH_CHUNK = 1024 * 1024


@dataclass(frozen=True)
class StoredPhoto:
    relative_path: str  # posix, relative to the database's directory
    size: int
    sha256: str


@dataclass(frozen=True)
class DuplicateGroup:
    """Two or more stored files with identical bytes."""

    sha256: str
    size: int
    paths: list[str]

    @property
    def wasted_bytes(self) -> int:
        return self.size * (len(self.paths) - 1)


def normalize_path(path: str) -> str:
    """One spelling for a stored photo path, so set comparisons mean something.

    Stored paths are already forward-slashed and relative (see
    core.recipe_files), but older rows and hand-edited data can carry "./" or
    backslashes; both would otherwise read as different files.
    """
    cleaned = (path or "").replace("\\", "/").strip()
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    return str(PurePosixPath(cleaned)) if cleaned else ""


def referenced_photo_paths(conn: sqlite3.Connection) -> set[str]:
    """Every photo path the database still points at, normalized."""
    referenced: set[str] = set()
    for row in conn.execute(
        "SELECT photo_paths FROM firing_tests WHERE photo_paths NOT IN ('', '[]')"
    ).fetchall():
        try:
            paths = json.loads(row["photo_paths"])
        except (TypeError, ValueError):
            continue
        if not isinstance(paths, list):
            continue
        for path in paths:
            normalized = normalize_path(str(path))
            if normalized:
                referenced.add(normalized)
    for row in conn.execute("SELECT hero_photo FROM recipes WHERE hero_photo != ''").fetchall():
        normalized = normalize_path(row["hero_photo"])
        if normalized:
            referenced.add(normalized)
    try:
        uploaded = conn.execute(
            "SELECT photo_path FROM recipe_photos WHERE photo_path != ''"
        ).fetchall()
    except sqlite3.DatabaseError:
        uploaded = []
    for row in uploaded:
        normalized = normalize_path(row["photo_path"])
        if normalized:
            referenced.add(normalized)
    return referenced


def _store_root(data_dir: Path | str) -> Path:
    return Path(data_dir).resolve() / RECIPE_FILES_SUBDIR


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(_HASH_CHUNK), b""):
            digest.update(chunk)
    return digest.hexdigest()


def scan_store(data_dir: Path | str) -> list[StoredPhoto]:
    """Every file under recipe_files/, hashed and sorted by path.

    Anything outside that folder is ignored -- the database and the backups
    live beside it, and this is not a disk sweep.
    """
    root = _store_root(data_dir)
    if not root.is_dir():
        return []
    photos: list[StoredPhoto] = []
    for path in sorted(root.rglob("*")):
        if not path.is_file() or path.is_symlink():
            continue
        relative = path.relative_to(Path(data_dir).resolve()).as_posix()
        photos.append(StoredPhoto(relative, path.stat().st_size, _sha256(path)))
    return photos


def orphan_photo_paths(conn: sqlite3.Connection, data_dir: Path | str) -> list[str]:
    """Stored files no firing test, uploaded glaze photo or hero field references."""
    referenced = referenced_photo_paths(conn)
    return sorted(
        photo.relative_path
        for photo in scan_store(data_dir)
        if normalize_path(photo.relative_path) not in referenced
    )


def duplicates(data_dir: Path | str) -> list[DuplicateGroup]:
    """Identical files, largest waste first.

    Only byte-identical files are grouped: this reports space that could be
    reclaimed, it does not guess that two different photos "look the same".
    """
    by_hash: dict[str, list[StoredPhoto]] = {}
    for photo in scan_store(data_dir):
        by_hash.setdefault(photo.sha256, []).append(photo)
    groups = [
        DuplicateGroup(photos[0].sha256, photos[0].size, [p.relative_path for p in photos])
        for photos in by_hash.values()
        if len(photos) > 1
    ]
    groups.sort(key=lambda group: group.wasted_bytes, reverse=True)
    return groups


def total_size(data_dir: Path | str) -> int:
    """Bytes held by the photo store (not the database, not the backups)."""
    return sum(photo.size for photo in scan_store(data_dir))


def remove_orphans(conn: sqlite3.Connection, data_dir: Path | str) -> int:
    """Delete unreferenced photo files; returns how many were removed.

    Resolves each path and refuses anything that escapes recipe_files/, so a
    stale row holding "../glaze_analyzer.db" or an absolute path cannot turn
    cleanup into data loss. Empty per-recipe folders are pruned afterwards; a
    folder that still has referenced photos is left alone.
    """
    root = _store_root(data_dir)
    referenced = referenced_photo_paths(conn)
    removed = 0
    for orphan in orphan_photo_paths(conn, data_dir):
        target = (Path(data_dir).resolve() / orphan).resolve()
        if not target.is_relative_to(root) or target.is_symlink():
            continue
        if normalize_path(orphan) in referenced:
            continue
        try:
            target.unlink()
            removed += 1
        except OSError:
            continue

    # Prune only directories this cleanup emptied; rmdir on a non-empty folder
    # raises, which is exactly the guard wanted here.
    for folder in sorted(root.rglob("*"), key=lambda p: len(p.parts), reverse=True):
        if folder.is_dir() and not any(folder.iterdir()):
            try:
                folder.rmdir()
            except OSError:
                pass
    return removed

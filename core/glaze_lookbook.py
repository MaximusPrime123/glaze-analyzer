"""
Glaze Lookbook: search glazes, gather each glaze's photos, and add photos
with a note.

A recipe's photos can come from three places: photos uploaded on the Lookbook
page (`recipe_photos`, schema 17), photos attached to its firing tests, and its
hero photo. This module presents them as one list per glaze. Uploaded photos
are copied into the recipe's own folder through core.recipe_files, so they live
beside firing-test photos and travel with backups and archives.

No Qt imports here: the screen and the tests both use these helpers directly.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from core import recipe_files
from core.firing_photos import photo_entries
from core.models import list_firing_tests, list_recipes

# Long enough for a useful paragraph about a tile, short enough that a stray
# paste cannot fill the database with a single note.
MAX_NOTE_LENGTH = 2000

SOURCE_UPLOAD = "upload"
SOURCE_FIRING = "firing"
SOURCE_RECIPE = "recipe"


@dataclass(frozen=True)
class GlazePhoto:
    """One photo shown for a glaze, with the note stored for that photo."""

    path: str
    note: str = ""
    source: str = SOURCE_UPLOAD
    row_id: Optional[int] = None


@dataclass(frozen=True)
class GlazeSummary:
    """One row in the Lookbook's searchable glaze list."""

    recipe_id: int
    name: str
    target_cone: str = ""
    photo_count: int = 0
    thumbnail_path: str = ""


def clean_note(text: str) -> str:
    """Keep line breaks, trim the ends, and cap the length."""
    cleaned = (text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if len(cleaned) > MAX_NOTE_LENGTH:
        cleaned = cleaned[:MAX_NOTE_LENGTH].rstrip()
    return cleaned


def _normal_path(path: str) -> str:
    cleaned = (path or "").replace("\\", "/").strip()
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    return cleaned


def photo_exists(conn: sqlite3.Connection, path: str) -> bool:
    normalized = _normal_path(path)
    if not normalized:
        return False
    return recipe_files.resolve_photo_path(conn, normalized).is_file()


def _has_image_signature(path: Path) -> bool:
    """True for the image headers the upload dialog offers."""
    try:
        with path.open("rb") as handle:
            head = handle.read(12)
    except OSError:
        return False
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return True
    if head.startswith(b"\xff\xd8\xff"):
        return True
    if head.startswith(b"GIF87a") or head.startswith(b"GIF89a"):
        return True
    if head.startswith(b"BM"):
        return True
    return len(head) >= 12 and head[:4] == b"RIFF" and head[8:12] == b"WEBP"


def photo_entries_for_recipe(conn: sqlite3.Connection, recipe_id: int) -> list[GlazePhoto]:
    """Every photo saved for one glaze, without duplicates.

    Order: uploaded Lookbook photos (newest first), then firing-test photos
    (newest firing first), then the recipe's hero photo when it is not already
    in the list. Each photo keeps its own note: uploaded notes come from
    `recipe_photos`, firing photos use their existing caption.
    """
    exists = conn.execute("SELECT 1 FROM recipes WHERE id = ?", (recipe_id,)).fetchone()
    if exists is None:
        return []

    seen: set[str] = set()
    photos: list[GlazePhoto] = []

    uploaded = conn.execute(
        "SELECT id, photo_path, note FROM recipe_photos "
        "WHERE recipe_id = ? ORDER BY id DESC",
        (recipe_id,),
    ).fetchall()
    for row in uploaded:
        path = _normal_path(row["photo_path"])
        if not path or path in seen:
            continue
        seen.add(path)
        photos.append(
            GlazePhoto(path, str(row["note"] or ""), SOURCE_UPLOAD, int(row["id"]))
        )

    for firing_test in list_firing_tests(conn, recipe_id):
        for path, caption in photo_entries(firing_test):
            normalized = _normal_path(path)
            if not normalized or normalized in seen:
                continue
            seen.add(normalized)
            photos.append(GlazePhoto(normalized, caption, SOURCE_FIRING))

    hero_row = conn.execute(
        "SELECT hero_photo FROM recipes WHERE id = ?", (recipe_id,)
    ).fetchone()
    hero_path = _normal_path(hero_row["hero_photo"]) if hero_row else ""
    if hero_path and hero_path not in seen:
        seen.add(hero_path)
        photos.append(GlazePhoto(hero_path, "", SOURCE_RECIPE))

    return photos


def _thumbnail_for(
    conn: sqlite3.Connection, recipe_id: int, photos: list[GlazePhoto]
) -> str:
    """The hero photo when it exists, else the first available photo."""
    hero_row = conn.execute(
        "SELECT hero_photo FROM recipes WHERE id = ?", (recipe_id,)
    ).fetchone()
    hero_path = _normal_path(hero_row["hero_photo"]) if hero_row else ""
    if hero_path and photo_exists(conn, hero_path):
        return hero_path
    for photo in photos:
        if photo_exists(conn, photo.path):
            return photo.path
    return ""


def list_glazes(conn: sqlite3.Connection, search_text: str = "") -> list[GlazeSummary]:
    """Search the library's glazes.

    The search is a case-insensitive substring match on the glaze name, cone,
    tags and material names. Every word typed must match somewhere, so
    "cone 6 clear" narrows the list instead of failing on one exact phrase.
    An empty search lists every saved glaze.
    """
    words = [word for word in (search_text or "").lower().split() if word]

    materials_by_recipe: dict[int, list[str]] = {}
    rows = conn.execute(
        """
        SELECT ri.recipe_id AS recipe_id, m.name AS material_name
        FROM recipe_items ri
        JOIN materials m ON m.id = ri.material_id
        ORDER BY ri.recipe_id, ri.amount DESC
        """
    ).fetchall()
    for row in rows:
        materials_by_recipe.setdefault(int(row["recipe_id"]), []).append(
            str(row["material_name"])
        )

    entries: list[GlazeSummary] = []
    for recipe in list_recipes(conn):
        if recipe.id is None:
            continue
        searchable = " ".join(
            [
                recipe.name or "",
                recipe.target_cone or "",
                recipe.tags or "",
                " ".join(materials_by_recipe.get(int(recipe.id), [])),
            ]
        ).lower()
        if words and not all(word in searchable for word in words):
            continue
        photos = photo_entries_for_recipe(conn, int(recipe.id))
        entries.append(
            GlazeSummary(
                recipe_id=int(recipe.id),
                name=recipe.name,
                target_cone=recipe.target_cone or "",
                photo_count=len(photos),
                thumbnail_path=_thumbnail_for(conn, int(recipe.id), photos),
            )
        )
    return entries


def add_photo(
    conn: sqlite3.Connection,
    recipe_id: int,
    source_path: str | Path,
    note: str = "",
) -> GlazePhoto:
    """Copy a photo into the glaze's folder and save its note.

    If the database write fails, the just-copied file is removed again so no
    unreferenced photo is left behind. Raises ValueError for a missing glaze,
    a missing source file or a file that is not a supported image, and lets
    OSError/sqlite3.Error reach the caller.
    """
    if conn.execute("SELECT 1 FROM recipes WHERE id = ?", (recipe_id,)).fetchone() is None:
        raise ValueError("This glaze no longer exists.")
    source = Path(source_path)
    if not source.is_file():
        raise ValueError("The photo file could not be found.")
    if not _has_image_signature(source):
        raise ValueError("The file is not a supported image.")

    note_text = clean_note(note)
    relative_path = recipe_files.store_photo(conn, recipe_id, source)
    try:
        cursor = conn.execute(
            "INSERT INTO recipe_photos (recipe_id, photo_path, note) VALUES (?, ?, ?)",
            (recipe_id, relative_path, note_text),
        )
        conn.commit()
    except sqlite3.Error:
        conn.rollback()
        try:
            recipe_files.delete_photo(conn, relative_path)
        except OSError:
            pass
        raise
    return GlazePhoto(relative_path, note_text, SOURCE_UPLOAD, int(cursor.lastrowid))

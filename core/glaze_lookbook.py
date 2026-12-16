"""
Glaze Lookbook: search glazes, filter them by how they fired, gather each
glaze's photos, add photos with a note, edit or remove uploaded photos, and
choose an uploaded photo as the recipe's main photo.

A recipe's photos can come from three places: photos uploaded on the Lookbook
page (`recipe_photos`, schema 17), photos attached to its firing tests, and its
hero photo. This module presents them as one list per glaze. Uploaded photos
are copied into the recipe's own folder through core.recipe_files, so they live
beside firing-test photos and travel with backups and archives.

No Qt imports here: the screen and the tests both use these helpers directly.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from core import recipe_files
from core.firing_photos import photo_entries
from core.models import FiringTest, list_firing_tests, list_recipes, set_recipe_hero_photo
from core.photo_store import normalize_path
from core.projects import list_projects, recipe_project_map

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
class PhotoRemoval:
    """What happened when an uploaded photo was removed from a glaze."""

    removed: bool = False
    file_deleted: bool = False
    kept_in_use: bool = False


@dataclass(frozen=True)
class GlazeFiringSummary:
    """Firing details shown beside a glaze to explain a match."""

    date_fired: str = ""
    cone_fired: str = ""
    atmosphere: str = ""
    surface_result: str = ""
    defects: tuple[str, ...] = ()
    notes: str = ""


@dataclass(frozen=True)
class GlazeSummary:
    """One row in the Lookbook's searchable glaze list."""

    recipe_id: int
    name: str
    target_cone: str = ""
    photo_count: int = 0
    thumbnail_path: str = ""
    firing_matches: tuple[GlazeFiringSummary, ...] = ()
    firing_match: bool = False


@dataclass(frozen=True)
class LookbookFilterOptions:
    """Choices offered by the Lookbook's filter controls."""

    surfaces: tuple[str, ...] = ()
    defects: tuple[str, ...] = ()
    projects: tuple[tuple[int, str], ...] = ()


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


def photo_entries_for_recipe(
    conn: sqlite3.Connection,
    recipe_id: int,
    firing_tests: Optional[list[FiringTest]] = None,
) -> list[GlazePhoto]:
    """Every photo saved for one glaze, without duplicates.

    Order: uploaded Lookbook photos (newest first), then firing-test photos
    (newest firing first), then the recipe's hero photo when it is not already
    in the list. Each photo keeps its own note: uploaded notes come from
    `recipe_photos`, firing photos use their existing caption. Callers that
    already loaded the firings can pass them in `firing_tests`.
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

    firings = (
        firing_tests if firing_tests is not None else list_firing_tests(conn, recipe_id)
    )
    for firing_test in firings:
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


def _stored_defects(raw: object) -> list[str]:
    """Read one firing's defects JSON, tolerating a missing or bad value."""
    try:
        parsed = json.loads(raw or "[]")
    except (TypeError, ValueError):
        return []
    if not isinstance(parsed, list):
        return []
    return [str(item).strip() for item in parsed if str(item).strip()]


def _firing_text(firing: FiringTest) -> str:
    """Lower-case searchable text for one firing."""
    return " ".join(
        [
            firing.date_fired or "",
            firing.cone_fired or "",
            firing.atmosphere or "",
            firing.surface_result or "",
            " ".join(firing.defects),
            firing.notes or "",
        ]
    ).lower()


def _firing_summary(firing: FiringTest) -> GlazeFiringSummary:
    return GlazeFiringSummary(
        date_fired=(firing.date_fired or "").strip(),
        cone_fired=(firing.cone_fired or "").strip(),
        atmosphere=(firing.atmosphere or "").strip(),
        surface_result=(firing.surface_result or "").strip(),
        defects=tuple(
            str(value).strip() for value in firing.defects if str(value).strip()
        ),
        notes=(firing.notes or "").strip(),
    )


def _firing_matches_filters(
    firing: FiringTest,
    surface_wanted: str,
    defect_wanted: str,
    from_bound: str,
    to_bound: str,
) -> bool:
    if (
        surface_wanted
        and (firing.surface_result or "").strip().casefold() != surface_wanted
    ):
        return False
    if defect_wanted and not any(
        (value or "").strip().casefold() == defect_wanted for value in firing.defects
    ):
        return False
    fired_date = (firing.date_fired or "").strip()
    if from_bound and (not fired_date or fired_date < from_bound):
        return False
    if to_bound and (not fired_date or fired_date > to_bound):
        return False
    return True


def _matched_firings(
    firing_tests: list[FiringTest],
    firing_texts: list[str],
    recipe_text: str,
    words: list[str],
    surface_wanted: str,
    defect_wanted: str,
    from_bound: str,
    to_bound: str,
    has_firing_filter: bool,
) -> Optional[tuple[list[FiringTest], bool]]:
    """Return the firings that explain a match, or None if a filter fails."""
    if has_firing_filter:
        filtered_indexes = [
            index
            for index, firing in enumerate(firing_tests)
            if _firing_matches_filters(
                firing, surface_wanted, defect_wanted, from_bound, to_bound
            )
        ]
        if not filtered_indexes:
            return None
    else:
        filtered_indexes = list(range(len(firing_tests)))

    firing_words = [word for word in words if word not in recipe_text]
    search_indexes = [
        index
        for index, text in enumerate(firing_texts)
        if firing_words and any(word in text for word in firing_words)
    ]
    if has_firing_filter:
        both = [index for index in filtered_indexes if index in search_indexes]
        if both:
            chosen = both
        elif search_indexes:
            chosen = sorted(set(filtered_indexes) | set(search_indexes))
        else:
            chosen = filtered_indexes
        return [firing_tests[index] for index in chosen], True
    if search_indexes:
        return [firing_tests[index] for index in search_indexes], True
    return firing_tests[:1], False


def lookbook_filter_options(conn: sqlite3.Connection) -> LookbookFilterOptions:
    """Distinct surfaces, defects and projects for the Lookbook filters."""
    surfaces: set[str] = set()
    for row in conn.execute(
        "SELECT DISTINCT surface_result FROM firing_tests"
    ).fetchall():
        value = str(row["surface_result"] or "").strip()
        if value:
            surfaces.add(value)

    defects: set[str] = set()
    for row in conn.execute("SELECT defects FROM firing_tests").fetchall():
        for value in _stored_defects(row["defects"]):
            defects.add(value)

    projects = tuple(
        (int(project.id), project.name)
        for project in list_projects(conn)
        if project.id is not None
    )
    return LookbookFilterOptions(
        surfaces=tuple(sorted(surfaces, key=str.casefold)),
        defects=tuple(sorted(defects, key=str.casefold)),
        projects=projects,
    )


def list_glazes(
    conn: sqlite3.Connection,
    search_text: str = "",
    *,
    surface: str = "",
    defect: str = "",
    fired_from: str = "",
    fired_to: str = "",
    project_id: Optional[int] = None,
    unfiled_only: bool = False,
) -> list[GlazeSummary]:
    """Search and filter the library's glazes.

    The search is a case-insensitive substring match on the glaze name, target
    cone, tags, material names, project name and each firing's date, cone,
    atmosphere, surface, defects and notes. Every word typed must match
    somewhere, so "cone 6 clear" narrows the list instead of failing on one
    exact phrase.

    The optional filters keep glazes whose firing tests include one firing that
    matches all selected surface, defect and firing-date bounds. Dates are
    inclusive ISO strings (YYYY-MM-DD). `project_id` keeps one project's glazes,
    and `unfiled_only` keeps glazes with no project. An empty search with no
    filters lists every saved glaze. Each summary includes the firing or
    firings that explain the match, or the latest firing when the filters do
    not select a firing.
    """
    words = [word for word in (search_text or "").lower().split() if word]
    surface_wanted = (surface or "").strip().casefold()
    defect_wanted = (defect or "").strip().casefold()
    from_bound = (fired_from or "").strip()
    to_bound = (fired_to or "").strip()
    has_firing_filter = bool(surface_wanted or defect_wanted or from_bound or to_bound)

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

    projects_by_recipe = recipe_project_map(conn)
    project_names = {
        int(project.id): project.name
        for project in list_projects(conn)
        if project.id is not None
    }

    entries: list[GlazeSummary] = []
    for recipe in list_recipes(conn):
        if recipe.id is None:
            continue
        recipe_id = int(recipe.id)
        recipe_project_id = projects_by_recipe.get(recipe_id)
        if unfiled_only and recipe_project_id is not None:
            continue
        if not unfiled_only and project_id is not None and recipe_project_id != project_id:
            continue
        project_name = (
            project_names.get(recipe_project_id, "")
            if recipe_project_id is not None
            else ""
        )

        firing_tests = list_firing_tests(conn, recipe_id)
        firing_texts = [_firing_text(firing) for firing in firing_tests]
        recipe_text = " ".join(
            [
                recipe.name or "",
                recipe.target_cone or "",
                recipe.tags or "",
                project_name,
                " ".join(materials_by_recipe.get(recipe_id, [])),
            ]
        ).lower()
        searchable = " ".join([recipe_text, *firing_texts])
        if words and not all(word in searchable for word in words):
            continue

        matched = _matched_firings(
            firing_tests,
            firing_texts,
            recipe_text,
            words,
            surface_wanted,
            defect_wanted,
            from_bound,
            to_bound,
            has_firing_filter,
        )
        if matched is None:
            continue
        matched_firings, matched_by_firing = matched

        photos = photo_entries_for_recipe(conn, recipe_id, firing_tests=firing_tests)
        entries.append(
            GlazeSummary(
                recipe_id=recipe_id,
                name=recipe.name,
                target_cone=recipe.target_cone or "",
                photo_count=len(photos),
                thumbnail_path=_thumbnail_for(conn, recipe_id, photos),
                firing_matches=tuple(
                    _firing_summary(firing) for firing in matched_firings
                ),
                firing_match=matched_by_firing,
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


def _uploaded_row(conn: sqlite3.Connection, recipe_id: int, photo_path: str):
    """The recipe_photos row for one uploaded photo, matched by normalized path."""
    normalized = normalize_path(photo_path)
    if not normalized:
        return None
    rows = conn.execute(
        "SELECT id, photo_path, note FROM recipe_photos WHERE recipe_id = ?",
        (recipe_id,),
    ).fetchall()
    for row in rows:
        if normalize_path(row["photo_path"]) == normalized:
            return row
    return None


def set_uploaded_note(
    conn: sqlite3.Connection, recipe_id: int, photo_path: str, note: str
) -> bool:
    """Change the note on one uploaded photo; empty clears it.

    Returns False when the recipe has no uploaded photo at that path, so a
    stale selection cannot change a different photo or a firing photo.
    """
    row = _uploaded_row(conn, recipe_id, photo_path)
    if row is None:
        return False
    try:
        conn.execute(
            "UPDATE recipe_photos SET note = ? WHERE id = ?",
            (clean_note(note), int(row["id"])),
        )
        conn.commit()
    except sqlite3.Error:
        conn.rollback()
        raise
    return True


def set_uploaded_main_photo(
    conn: sqlite3.Connection, recipe_id: int, photo_path: str
) -> bool:
    """Use one uploaded photo as the recipe's main photo (hero photo).

    Returns False when the recipe has no uploaded photo at that path or its
    file is missing, so a stale selection cannot point the recipe at a missing
    file part-way through a change.
    """
    row = _uploaded_row(conn, recipe_id, photo_path)
    if row is None:
        return False
    stored_path = str(row["photo_path"])
    if not photo_exists(conn, stored_path):
        return False
    try:
        set_recipe_hero_photo(conn, recipe_id, normalize_path(stored_path))
    except sqlite3.Error:
        conn.rollback()
        raise
    return True


def remove_uploaded_photo(
    conn: sqlite3.Connection, recipe_id: int, photo_path: str
) -> PhotoRemoval:
    """Remove one uploaded photo row, then delete its file when no other row uses it.

    The caller asks the user first. If this upload is the recipe's main photo,
    deleting the row clears the main photo in the same transaction. A file
    still used by a firing test or another recipe_photos row stays on disk. A
    file that cannot be deleted or lies outside the recipe's own folder is
    reported back instead of being forced.
    """
    row = _uploaded_row(conn, recipe_id, photo_path)
    if row is None:
        return PhotoRemoval()
    stored_path = str(row["photo_path"])
    try:
        hero_row = conn.execute(
            "SELECT hero_photo FROM recipes WHERE id = ?", (recipe_id,)
        ).fetchone()
        if hero_row is not None and normalize_path(
            hero_row["hero_photo"]
        ) == normalize_path(stored_path):
            conn.execute(
                "UPDATE recipes SET hero_photo = '' WHERE id = ?", (recipe_id,)
            )
        conn.execute("DELETE FROM recipe_photos WHERE id = ?", (int(row["id"]),))
        conn.commit()
    except sqlite3.Error:
        conn.rollback()
        raise

    try:
        from core.photo_store import referenced_photo_paths

        if normalize_path(stored_path) in referenced_photo_paths(conn):
            return PhotoRemoval(True, False, True)
        target = recipe_files.resolve_photo_path(conn, stored_path)
        folder = recipe_files.recipe_folder(conn, recipe_id).resolve()
        if not target.resolve().is_relative_to(folder):
            return PhotoRemoval(True, False, False)
        target.unlink(missing_ok=True)
    except (OSError, sqlite3.Error, ValueError):
        return PhotoRemoval(True, False, False)
    return PhotoRemoval(True, True, False)

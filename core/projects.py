"""
Projects: named groups of recipes.

A project is just a label on a recipe (`recipes.project_id`), so a recipe
belongs to at most one project and deleting a project never deletes a recipe --
it leaves the recipe unfiled. The schema's foreign key is `ON DELETE SET NULL`,
and this module also clears the link explicitly so the result does not depend
on the caller having enabled foreign keys.

No Qt here. The Projects dialog and the sidebar filter both use these
functions, and a future front end can reuse them unchanged.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from typing import Iterable, Optional

from core.models import Recipe, list_recipes


@dataclass
class Project:
    """One named group, with how many recipes it currently holds."""

    id: Optional[int]
    name: str
    notes: str = ""
    recipe_count: int = 0
    created_at: Optional[str] = None
    updated_at: Optional[str] = None


# SQLite's UNIQUE constraint is case-sensitive by default, but "Cone 6" and
# "cone 6" are the same project to a person. Every name check below is
# case-insensitive and trims the text first.
def clean_name(name: str) -> str:
    """The name as stored: trimmed, with runs of spaces collapsed."""
    text = " ".join(str(name or "").split())
    if not text:
        raise ValueError("Enter a project name.")
    return text


def _row_to_project(row: sqlite3.Row) -> Project:
    return Project(
        id=row["id"],
        name=row["name"],
        notes=row["notes"] or "",
        recipe_count=int(row["recipe_count"]),
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def _name_taken(conn: sqlite3.Connection, name: str, exclude_id: Optional[int] = None) -> bool:
    row = conn.execute(
        "SELECT id FROM projects WHERE name = ? COLLATE NOCASE",
        (name,),
    ).fetchone()
    return row is not None and row["id"] != exclude_id


def list_projects(conn: sqlite3.Connection) -> list[Project]:
    """Every project, alphabetically, each with its recipe count."""
    rows = conn.execute(
        """
        SELECT p.*, COUNT(r.id) AS recipe_count
        FROM projects p
        LEFT JOIN recipes r ON r.project_id = p.id
        GROUP BY p.id
        ORDER BY p.name COLLATE NOCASE, p.id
        """
    ).fetchall()
    return [_row_to_project(row) for row in rows]


def get_project(conn: sqlite3.Connection, project_id: int) -> Optional[Project]:
    row = conn.execute(
        """
        SELECT p.*, COUNT(r.id) AS recipe_count
        FROM projects p
        LEFT JOIN recipes r ON r.project_id = p.id
        WHERE p.id = ?
        GROUP BY p.id
        """,
        (project_id,),
    ).fetchone()
    return _row_to_project(row) if row else None


def add_project(conn: sqlite3.Connection, name: str, notes: str = "") -> int:
    """Create one project. Raises ValueError for a blank or duplicate name."""
    clean = clean_name(name)
    if _name_taken(conn, clean):
        raise ValueError(f'A project named "{clean}" already exists.')
    with conn:
        cursor = conn.execute(
            "INSERT INTO projects (name, notes) VALUES (?, ?)",
            (clean, str(notes or "").strip()),
        )
    return int(cursor.lastrowid)


def update_project(conn: sqlite3.Connection, project_id: int, name: str, notes: str = "") -> None:
    """Rename a project and replace its notes."""
    if get_project(conn, project_id) is None:
        raise ValueError("That project no longer exists.")
    clean = clean_name(name)
    if _name_taken(conn, clean, exclude_id=project_id):
        raise ValueError(f'A project named "{clean}" already exists.')
    with conn:
        conn.execute(
            "UPDATE projects SET name = ?, notes = ?, updated_at = datetime('now') WHERE id = ?",
            (clean, str(notes or "").strip(), project_id),
        )


def delete_project(conn: sqlite3.Connection, project_id: int) -> int:
    """Delete a project; its recipes stay and become unfiled.

    Returns how many recipes were unfiled. The explicit UPDATE makes that true
    even if the caller's connection has foreign keys turned off.
    """
    if get_project(conn, project_id) is None:
        raise ValueError("That project no longer exists.")
    with conn:
        unfiled = conn.execute(
            "UPDATE recipes SET project_id = NULL WHERE project_id = ?",
            (project_id,),
        ).rowcount
        conn.execute("DELETE FROM projects WHERE id = ?", (project_id,))
    return int(unfiled)


def set_recipe_project(
    conn: sqlite3.Connection,
    recipe_id: int,
    project_id: Optional[int],
) -> None:
    """Put one recipe in a project, or unfile it with `project_id=None`."""
    if conn.execute("SELECT 1 FROM recipes WHERE id = ?", (recipe_id,)).fetchone() is None:
        raise ValueError("That recipe no longer exists.")
    if project_id is not None and get_project(conn, project_id) is None:
        raise ValueError("That project no longer exists.")
    with conn:
        conn.execute(
            "UPDATE recipes SET project_id = ? WHERE id = ?",
            (project_id, recipe_id),
        )


def save_assignments(
    conn: sqlite3.Connection,
    project_id: int,
    checked_recipe_ids: Iterable[int],
    unfile_recipe_ids: Iterable[int],
) -> tuple[int, int]:
    """Apply one project's checked/unchecked lists in a single transaction.

    Checked recipes move into the project; unchecked ones that were already in
    it are unfiled. Recipes in *other* projects are neither list and stay where
    they are. Returns (assigned, unfiled).
    """
    if get_project(conn, project_id) is None:
        raise ValueError("That project no longer exists.")
    checked = list(dict.fromkeys(int(recipe_id) for recipe_id in checked_recipe_ids))
    unfiled = list(dict.fromkeys(int(recipe_id) for recipe_id in unfile_recipe_ids))
    with conn:
        assigned = 0
        if checked:
            placeholders = ",".join("?" for _ in checked)
            assigned = conn.execute(
                f"UPDATE recipes SET project_id = ? WHERE id IN ({placeholders})",
                [project_id, *checked],
            ).rowcount
        removed = 0
        if unfiled:
            placeholders = ",".join("?" for _ in unfiled)
            removed = conn.execute(
                f"UPDATE recipes SET project_id = NULL "
                f"WHERE project_id = ? AND id IN ({placeholders})",
                [project_id, *unfiled],
            ).rowcount
    return int(assigned), int(removed)


def project_recipe_ids(conn: sqlite3.Connection, project_id: int) -> set[int]:
    """The ids currently filed under one project."""
    rows = conn.execute(
        "SELECT id FROM recipes WHERE project_id = ?",
        (project_id,),
    ).fetchall()
    return {int(row["id"]) for row in rows}


def recipe_project_map(conn: sqlite3.Connection) -> dict[int, Optional[int]]:
    """{recipe_id: project_id or None} for every saved recipe."""
    rows = conn.execute("SELECT id, project_id FROM recipes").fetchall()
    return {int(row["id"]): row["project_id"] for row in rows}


def recipe_ids_for_project(
    conn: sqlite3.Connection,
    project_id: Optional[int],
) -> set[int]:
    """Recipe ids in a project; `None` means the unfiled recipes.

    This is the function a sidebar filter uses: `None` for "Unfiled", a real id
    for one project, and no filter at all for "All recipes".
    """
    if project_id is None:
        rows = conn.execute("SELECT id FROM recipes WHERE project_id IS NULL").fetchall()
    else:
        rows = conn.execute(
            "SELECT id FROM recipes WHERE project_id = ?",
            (project_id,),
        ).fetchall()
    return {int(row["id"]) for row in rows}


def recipes_in_project(conn: sqlite3.Connection, project_id: int) -> list[Recipe]:
    """The recipe objects filed under one project, newest first."""
    wanted = project_recipe_ids(conn, project_id)
    return [recipe for recipe in list_recipes(conn) if recipe.id in wanted]


def list_unfiled_recipes(conn: sqlite3.Connection) -> list[Recipe]:
    """Recipes that belong to no project, newest first."""
    mapping = recipe_project_map(conn)
    return [recipe for recipe in list_recipes(conn) if mapping.get(recipe.id) is None]

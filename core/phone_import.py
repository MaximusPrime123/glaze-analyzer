"""
Bring the recipes made on the phone into the library
(File -> Import phone recipes...).

The phone app writes one small JSON file (see the phone app's core/export.js):

    {"format": "glaze-phone-recipes", "version": 1, "made": "2026-12-10",
     "materials": "database",
     "recipes": [{"id": "...", "name": "Floating Blue", "cone": "cone 6",
                  "items": [{"name": "Silica", "amount": 25,
                             "isAddition": false}]}]}

It holds material names and amounts only, so every row is matched by name
against the library here. Reading and planning are pure -- no Qt -- so the
whole plan can be tested headlessly (tests/verify_phone_import.py).

Three rules keep a second import from making copies:

* a phone id that came in before updates its recipe, unless the phone saved it
  no later than the copy that came in before -- then the file is an older
  copy and it is left alone ("old");
* a recipe with the same name and the same rows is left alone ("same");
* a recipe with the same name but different rows is added as "Name (phone)".

A row whose material is not in the library is refused and named, never guessed.
After a good import the dialog removes the file, so an old copy cannot come
back by accident (see may_delete_source).
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from core import models

FORMAT = "glaze-phone-recipes"
VERSION = 1

ADD = "add"
COPY = "copy"
UPDATE = "update"
SAME = "same"
SKIP = "skip"
OLD = "old"

# What each action means, in the words the dialog shows.
ACTION_TEXT = {
    ADD: "Add as a new recipe",
    COPY: "Add as a copy, because a recipe with this name is already different",
    UPDATE: "Update the recipe this phone recipe came in as before",
    SAME: "Already in your library, the same rows — nothing to do",
    SKIP: "Skip — no row matched a material in your library",
    OLD: "Older than the copy in your library — kept as it is",
}


@dataclass
class PhoneRecipe:
    """One recipe as the phone wrote it."""

    phone_id: str
    name: str
    cone: str = ""
    items: list[dict] = field(default_factory=list)  # name, amount, is_addition
    saved_at: int = 0  # when the phone last saved it, in ms; 0 = not in the file


@dataclass
class PhoneExport:
    """The whole file."""

    recipes: list[PhoneRecipe] = field(default_factory=list)
    made: str = ""
    materials: str = ""
    path: Optional[Path] = None


@dataclass
class PlannedRow:
    """What will happen to one phone recipe."""

    recipe: PhoneRecipe
    action: str
    recipe_id: Optional[int] = None
    new_name: str = ""
    unmatched: list[str] = field(default_factory=list)
    note: str = ""

    @property
    def action_text(self) -> str:
        text = ACTION_TEXT.get(self.action, self.action)
        if self.action == COPY:
            text = f'{text}: "{self.new_name}"'
        return text


@dataclass
class ImportSummary:
    """What the import did, for the status bar and the dialog."""

    added: int = 0
    copied: int = 0
    updated: int = 0
    same: int = 0
    skipped: int = 0
    older: int = 0
    unmatched: list[str] = field(default_factory=list)

    @property
    def message(self) -> str:
        parts = []
        if self.added:
            parts.append(f"{self.added} added")
        if self.copied:
            parts.append(f"{self.copied} added as copies")
        if self.updated:
            parts.append(f"{self.updated} updated")
        if self.same:
            parts.append(f"{self.same} already in your library")
        if self.skipped:
            parts.append(f"{self.skipped} skipped")
        if self.older:
            parts.append(f"{self.older} older copy kept as it is")
        text = "Phone recipes: " + (", ".join(parts) if parts else "nothing to do") + "."
        if self.unmatched:
            names = sorted(set(self.unmatched))
            text += " Not in your library: " + ", ".join(names) + "."
        return text

    @property
    def changed(self) -> bool:
        return bool(self.added or self.copied or self.updated)


# ---------------------------------------------------------------------
# Reading the file
# ---------------------------------------------------------------------

def _clean_item(item: object) -> Optional[dict]:
    if not isinstance(item, dict):
        return None
    name = str(item.get("name") or "").strip()
    try:
        amount = float(item.get("amount") or 0)
    except (TypeError, ValueError):
        return None
    if not name or amount <= 0:
        return None
    return {
        "name": name,
        "amount": amount,
        "is_addition": bool(item.get("isAddition")),
    }


def _saved_at(value: object) -> int:
    """The phone's save time in ms, or 0 when the file does not say."""
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


def parse_export(text: str, path: Optional[Path] = None) -> PhoneExport:
    """Read the file's text. Raises ValueError with a sentence the user can act on."""
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise ValueError(
            "This file is not readable. Choose the file the phone app made, "
            "phone-recipes-YYYY-MM-DD.json."
        ) from exc
    if not isinstance(data, dict) or data.get("format") != FORMAT:
        raise ValueError(
            "This is not a phone recipe file: it has no "
            f'"{FORMAT}" mark.'
        )
    try:
        version = int(data.get("version") or 0)
    except (TypeError, ValueError):
        version = 0
    if version > VERSION:
        raise ValueError(
            "This file was made by a newer phone app than this program. "
            "Update the desktop program first."
        )

    recipes: list[PhoneRecipe] = []
    for entry in data.get("recipes") or []:
        if not isinstance(entry, dict):
            continue
        items = [item for item in (_clean_item(raw) for raw in entry.get("items") or []) if item]
        recipes.append(
            PhoneRecipe(
                phone_id=str(entry.get("id") or "").strip() or f"unnamed-{len(recipes)}",
                name=str(entry.get("name") or "").strip() or "Untitled",
                cone=str(entry.get("cone") or "").strip(),
                items=items,
                saved_at=_saved_at(entry.get("savedAt")),
            )
        )
    return PhoneExport(
        recipes=recipes,
        made=str(data.get("made") or ""),
        materials=str(data.get("materials") or ""),
        path=path,
    )


def read_export(path: Path | str) -> PhoneExport:
    """Read a phone file from disk. Raises ValueError for a file it cannot use."""
    path = Path(path)
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ValueError(f"Could not read {path.name}: {exc}") from exc
    return parse_export(text, path)


# ---------------------------------------------------------------------
# Planning
# ---------------------------------------------------------------------

def _material_ids_by_name(conn: sqlite3.Connection) -> dict[str, int]:
    """Every material name and alias, lower-cased, for matching a row."""
    table: dict[str, int] = {}
    rows = conn.execute("SELECT id, name, aliases FROM materials").fetchall()
    for row in rows:
        table[str(row["name"]).strip().lower()] = row["id"]
    for row in rows:
        try:
            aliases = json.loads(row["aliases"] or "[]")
        except (TypeError, ValueError):
            continue
        for alias in aliases:
            key = str(alias).strip().lower()
            if key:
                table.setdefault(key, row["id"])
    return table


def _matched_signature(matched: list[tuple[int, float, str, bool]]) -> list[tuple[int, float, bool]]:
    """What the written recipe's rows will be: material, amount, addition."""
    return sorted(
        (material_id, round(float(amount), 4), bool(addition))
        for material_id, amount, _unit, addition in matched
    )


def _existing_signature(recipe: models.Recipe) -> list[tuple[int, float, bool]]:
    return sorted(
        (item.material_id, round(float(item.amount), 4), bool(item.is_addition))
        for item in recipe.items
    )


def _unique_copy_name(conn: sqlite3.Connection, name: str) -> str:
    taken = {str(row["name"]).strip().lower() for row in conn.execute("SELECT name FROM recipes")}
    candidate = f"{name} (phone)"
    if candidate.lower() not in taken:
        return candidate
    number = 2
    while f"{candidate} {number}".lower() in taken:
        number += 1
    return f"{candidate} {number}"


def _stored_saved_at(conn: sqlite3.Connection, phone_id: str) -> int:
    """The save time of the copy that came in before, 0 when unknown."""
    if not phone_id:
        return 0
    row = conn.execute(
        "SELECT saved_at FROM phone_imports WHERE phone_id = ?", (phone_id,)
    ).fetchone()
    return int(row["saved_at"] or 0) if row is not None else 0


def _previous_recipe_id(conn: sqlite3.Connection, phone_id: str) -> Optional[int]:
    if not phone_id:
        return None
    row = conn.execute(
        "SELECT recipe_id FROM phone_imports WHERE phone_id = ?", (phone_id,)
    ).fetchone()
    if row is None:
        return None
    return row["recipe_id"] if models.get_recipe(conn, row["recipe_id"]) else None


def plan_import(conn: sqlite3.Connection, export: PhoneExport) -> list[PlannedRow]:
    """Say what each recipe in the file will do. Writes nothing."""
    materials = _material_ids_by_name(conn)
    rows: list[PlannedRow] = []
    for recipe in export.recipes:
        matched: list[tuple[int, float, str, bool]] = []
        unmatched: list[str] = []
        for item in recipe.items:
            material_id = materials.get(item["name"].strip().lower())
            if material_id is None:
                unmatched.append(item["name"])
                continue
            matched.append((material_id, item["amount"], "percent", item["is_addition"]))

        row = PlannedRow(recipe=recipe, action=ADD, new_name=recipe.name, unmatched=unmatched)
        if not matched:
            row.action = SKIP
            row.note = "No row matched a material in your library."
            rows.append(row)
            continue

        previous = _previous_recipe_id(conn, recipe.phone_id)
        if previous is not None:
            stored = _stored_saved_at(conn, recipe.phone_id)
            older = bool(recipe.saved_at and stored and recipe.saved_at <= stored)
            row.recipe_id = previous
            here = models.get_recipe(conn, previous)
            if older:
                row.action = OLD
            elif here is not None and _existing_signature(here) == _matched_signature(matched):
                # The rows did not change on the phone. Write nothing: a save
                # would bump the recipe and could add a history entry for an
                # edit nobody made. A real phone edit has different rows, and
                # a newer save time on its own is not a reason to write.
                row.action = SAME
            else:
                row.action = UPDATE
            rows.append(row)
            continue

        other = conn.execute(
            "SELECT id FROM recipes WHERE lower(name) = ? ORDER BY id LIMIT 1",
            (recipe.name.lower(),),
        ).fetchone()
        existing = models.get_recipe(conn, other["id"]) if other is not None else None
        if existing is not None:
            if _existing_signature(existing) == _matched_signature(matched):
                row.action = SAME
                row.recipe_id = existing.id
            else:
                row.action = COPY
                row.new_name = _unique_copy_name(conn, recipe.name)
        rows.append(row)
    return rows


# ---------------------------------------------------------------------
# Applying
# ---------------------------------------------------------------------

def _remember(
    conn: sqlite3.Connection, phone_id: str, recipe_id: int, saved_at: int = 0
) -> None:
    if not phone_id:
        return
    conn.execute(
        "INSERT INTO phone_imports (phone_id, recipe_id, saved_at) VALUES (?, ?, ?) "
        "ON CONFLICT(phone_id) DO UPDATE SET recipe_id = excluded.recipe_id, "
        "saved_at = max(phone_imports.saved_at, excluded.saved_at), "
        "imported_at = datetime('now')",
        (phone_id, recipe_id, int(saved_at or 0)),
    )


def apply_import(
    conn: sqlite3.Connection,
    export: PhoneExport,
    rows: Optional[list[PlannedRow]] = None,
) -> ImportSummary:
    """Write the planned recipes. Returns what it did."""
    if rows is None:
        rows = plan_import(conn, export)
    materials = _material_ids_by_name(conn)
    summary = ImportSummary()

    for row in rows:
        summary.unmatched.extend(row.unmatched)
        if row.action in (SAME, SKIP, OLD):
            if row.action in (SAME, OLD) and row.recipe_id is not None:
                _remember(conn, row.recipe.phone_id, row.recipe_id, row.recipe.saved_at)
            if row.action == OLD:
                summary.older += 1
            elif row.action == SAME:
                summary.same += 1
            else:
                summary.skipped += 1
            continue

        items = []
        for item in row.recipe.items:
            material_id = materials.get(item["name"].strip().lower())
            if material_id is None:
                continue
            items.append((material_id, item["amount"], "percent", item["is_addition"]))

        recipe = models.Recipe(
            id=row.recipe_id if row.action == UPDATE else None,
            name=row.new_name or row.recipe.name,
            target_cone=row.recipe.cone or None,
            amount_unit="percent",
        )
        recipe_id = models.save_recipe(conn, recipe, items)
        _remember(conn, row.recipe.phone_id, recipe_id, row.recipe.saved_at)
        if row.action == UPDATE:
            summary.updated += 1
        elif row.action == COPY:
            summary.copied += 1
        else:
            summary.added += 1

    conn.commit()
    return summary


def may_delete_source(rows: list[PlannedRow]) -> bool:
    """True when every recipe in the file was dealt with, so the file can go.

    A skipped recipe (no row matched) keeps the file: the user may want to fix
    the material and try the same file again.
    """
    return bool(rows) and all(row.action != SKIP for row in rows)


def delete_file(path: Path | str) -> bool:
    """Remove the phone file after a good import. False when it cannot be removed."""
    try:
        Path(path).unlink()
        return True
    except OSError:
        return False

"""
One search across everything the studio library holds: recipes, materials,
firing tests, physical test records and clay bodies.

This is the Ctrl+K entry point. The app already has per-screen filters (the
sidebar, the Recipe Log, the Materials Database) but no way to answer "where
did I write that down?" without first deciding which screen it would be on.
Searching here deliberately reaches into notes and aliases as well as names,
because that is exactly the text a per-screen name filter cannot find.

Pure Python over the connection -- no Qt, so the ranking is fully testable.

Ranking is intentionally simple and predictable: an exact name match beats a
prefix match beats a substring match; ties break by kind (recipes first, then
materials, firings, physical tests, clay bodies), then by label. "Relevance scoring" with
weights would look cleverer and be harder to explain when a result feels
wrong; this order is what a person expects from a quick jump box.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from typing import Optional

from core.test_records import test_type_label

# Kinds, in the order ties are broken. Also the sections the dialog groups by.
KIND_RECIPE = "recipe"
KIND_MATERIAL = "material"
KIND_FIRING = "firing"
KIND_TEST_RECORD = "test record"
KIND_CLAY_BODY = "clay body"

KIND_ORDER: tuple[str, ...] = (
    KIND_RECIPE,
    KIND_MATERIAL,
    KIND_FIRING,
    KIND_TEST_RECORD,
    KIND_CLAY_BODY,
)

_SCORE_EXACT = 3
_SCORE_PREFIX = 2
_SCORE_SUBSTRING = 1


@dataclass(frozen=True)
class SearchHit:
    """One result row.

    `id` is the row the kind names (recipe id, material id, firing-test id,
    physical-test-record id, clay-body id). `extra_id` carries the owning
    recipe for a firing test or test record, which is what the caller needs to
    actually open the result -- neither has a standalone screen.
    """

    kind: str
    id: int
    label: str
    detail: str
    score: int
    extra_id: Optional[int] = None

    @property
    def kind_rank(self) -> int:
        return KIND_ORDER.index(self.kind) if self.kind in KIND_ORDER else len(KIND_ORDER)


def _field_score(value: str | None, needle: str) -> int:
    """3 for an exact match, 2 for a prefix, 1 for a substring, 0 for none."""
    if not value:
        return 0
    text = value.casefold()
    if text == needle:
        return _SCORE_EXACT
    if text.startswith(needle):
        return _SCORE_PREFIX
    if needle in text:
        return _SCORE_SUBSTRING
    return 0


def _best_score(values: list[str], needle: str) -> int:
    return max((_field_score(value, needle) for value in values), default=0)


def _snippet(text: str | None, limit: int = 90) -> str:
    """One line of context: newlines collapsed, trailing ellipsis if cut."""
    if not text:
        return ""
    flat = " ".join(str(text).split())
    if len(flat) <= limit:
        return flat
    return flat[: limit - 1].rstrip() + "\u2026"


def _join(*parts: str) -> str:
    return " \u00b7 ".join(part for part in parts if part)


def _recipe_hits(conn: sqlite3.Connection, needle: str) -> list[SearchHit]:
    hits = []
    for row in conn.execute(
        "SELECT id, name, target_cone, tags, notes FROM recipes"
    ).fetchall():
        score = _best_score([row["name"], row["tags"] or "", row["notes"] or ""], needle)
        if not score:
            continue
        hits.append(
            SearchHit(
                kind=KIND_RECIPE,
                id=row["id"],
                label=row["name"],
                detail=_join(
                    row["target_cone"] or "",
                    ("tags: " + row["tags"]) if row["tags"] else "",
                    _snippet(row["notes"]),
                ),
                score=score,
            )
        )
    return hits


def _material_hits(conn: sqlite3.Connection, needle: str) -> list[SearchHit]:
    hits = []
    for row in conn.execute(
        "SELECT id, name, aliases, category, source_notes FROM materials"
    ).fetchall():
        try:
            aliases = json.loads(row["aliases"] or "[]")
        except (TypeError, ValueError):
            aliases = []
        alias_text = ", ".join(str(alias) for alias in aliases)
        score = _best_score(
            [row["name"], alias_text, row["source_notes"] or ""], needle
        )
        if not score:
            continue
        hits.append(
            SearchHit(
                kind=KIND_MATERIAL,
                id=row["id"],
                label=row["name"],
                detail=_join(
                    row["category"] or "", ("aka " + alias_text) if alias_text else "",
                    _snippet(row["source_notes"]),
                ),
                score=score,
            )
        )
    return hits


def _firing_hits(conn: sqlite3.Connection, needle: str) -> list[SearchHit]:
    """Firing tests, labelled by the recipe they belong to.

    A firing has no name of its own, so the recipe name and date are what makes
    a hit recognizable; the recipe name also counts towards the score, since
    typing a recipe's name and jumping to its latest firing is the common case.
    A layered tile's top glaze counts too, so searching for a glaze shows every
    firing that used it as a layer.
    """
    hits = []
    rows = conn.execute(
        """
        SELECT ft.id, ft.recipe_id, ft.date_fired, ft.cone_fired, ft.atmosphere,
               ft.surface_result, ft.defects, ft.notes, r.name AS recipe_name,
               top.name AS top_recipe_name
        FROM firing_tests ft
        JOIN recipes r ON r.id = ft.recipe_id
        LEFT JOIN recipes top ON top.id = ft.top_recipe_id
        """
    ).fetchall()
    for row in rows:
        try:
            defects = json.loads(row["defects"] or "[]")
        except (TypeError, ValueError):
            defects = []
        defect_text = ", ".join(str(tag) for tag in defects)
        score = _best_score(
            [
                row["recipe_name"],
                row["notes"] or "",
                defect_text,
                row["surface_result"] or "",
                row["atmosphere"] or "",
                row["cone_fired"] or "",
                row["top_recipe_name"] or "",
            ],
            needle,
        )
        if not score:
            continue
        hits.append(
            SearchHit(
                kind=KIND_FIRING,
                id=row["id"],
                label=f"{row['recipe_name']} \u2014 {row['date_fired'] or 'undated'}",
                detail=_join(
                    ("cone " + row["cone_fired"]) if row["cone_fired"] else "",
                    row["atmosphere"] or "",
                    row["surface_result"] or "",
                    defect_text,
                    f"over {row['top_recipe_name']}" if row["top_recipe_name"] else "",
                    _snippet(row["notes"]),
                ),
                score=score,
                extra_id=row["recipe_id"],
            )
        )
    return hits


def _test_record_hits(conn: sqlite3.Connection, needle: str) -> list[SearchHit]:
    """Physical test records, labelled by recipe and test type.

    The recipe name counts towards the score, because typing a recipe's name
    and jumping to its acid-leach result is the common case. The record id is
    the hit; the owning recipe id travels in `extra_id`, like a firing test.
    """
    hits = []
    rows = conn.execute(
        """
        SELECT tr.id, tr.recipe_id, tr.test_type, tr.date_tested, tr.result,
               tr.value, tr.unit, tr.method, tr.notes, r.name AS recipe_name
        FROM test_records tr
        JOIN recipes r ON r.id = tr.recipe_id
        """
    ).fetchall()
    for row in rows:
        type_label = test_type_label(row["test_type"])
        value_text = (
            f"{row['value']:g} {row['unit'] or ''}".strip()
            if row["value"] is not None
            else ""
        )
        score = _best_score(
            [
                row["recipe_name"],
                type_label,
                row["result"] or "",
                row["date_tested"] or "",
                row["method"] or "",
                row["notes"] or "",
                value_text,
                row["unit"] or "",
            ],
            needle,
        )
        if not score:
            continue
        hits.append(
            SearchHit(
                kind=KIND_TEST_RECORD,
                id=row["id"],
                label=f"{row['recipe_name']} \u2014 {type_label}",
                detail=_join(
                    row["date_tested"] or "",
                    row["result"].capitalize() if row["result"] else "",
                    value_text,
                    _snippet(row["method"]),
                    _snippet(row["notes"]),
                ),
                score=score,
                extra_id=row["recipe_id"],
            )
        )
    return hits


def _clay_body_hits(conn: sqlite3.Connection, needle: str) -> list[SearchHit]:
    hits = []
    for row in conn.execute(
        "SELECT id, name, cone_range, notes FROM clay_bodies"
    ).fetchall():
        score = _best_score([row["name"], row["notes"] or ""], needle)
        if not score:
            continue
        hits.append(
            SearchHit(
                kind=KIND_CLAY_BODY,
                id=row["id"],
                label=row["name"],
                detail=_join(row["cone_range"] or "", _snippet(row["notes"])),
                score=score,
            )
        )
    return hits


def search_all(conn: sqlite3.Connection, query: str, limit: int = 50) -> list[SearchHit]:
    """Every hit for `query`, best first; an empty query returns nothing.

    Reading the whole library per keystroke is fine at this scale (a personal
    formulation log -- hundreds of rows, not millions) and it keeps the search
    honest: nothing is invisible because it was not in an index. The dialog
    debounces, which is the real answer to typing cost.
    """
    needle = (query or "").strip().casefold()
    if not needle:
        return []
    hits: list[SearchHit] = []
    hits.extend(_recipe_hits(conn, needle))
    hits.extend(_material_hits(conn, needle))
    hits.extend(_firing_hits(conn, needle))
    hits.extend(_test_record_hits(conn, needle))
    hits.extend(_clay_body_hits(conn, needle))
    hits.sort(key=lambda hit: (-hit.score, hit.kind_rank, hit.label.casefold(), hit.id))
    if limit is not None and limit >= 0:
        hits = hits[:limit]
    return hits


def group_hits(hits: list[SearchHit]) -> list[tuple[str, list[SearchHit]]]:
    """Hits split into (kind, hits) sections in KIND_ORDER, empty kinds omitted."""
    grouped: list[tuple[str, list[SearchHit]]] = []
    for kind in KIND_ORDER:
        section = [hit for hit in hits if hit.kind == kind]
        if section:
            grouped.append((kind, section))
    return grouped

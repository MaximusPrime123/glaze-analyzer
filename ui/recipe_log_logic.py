"""
Pure filtering logic for the Recipe Log tab (Phase 5 spec item 2). No
Qt imports -- operates on core.models.RecipeLogEntry objects (already
assembled from the database by list_recipe_log_entries()), same split
as ui/search_logic.py and ui/inventory_logic.py before it.
"""

from __future__ import annotations

from typing import Optional

from core.models import RecipeLogEntry, FiringTest


def cones_for_entry(entry: RecipeLogEntry) -> set[str]:
    """Every cone associated with this recipe -- its target plus
    whatever cone each firing test actually reached. "Filterable by
    cone" is most useful covering both, since a recipe's target and
    what it actually fired at can differ."""
    cones = set()
    if entry.recipe.target_cone and entry.recipe.target_cone.strip():
        cones.add(entry.recipe.target_cone.strip())
    for ft in entry.firing_tests:
        if ft.cone_fired and ft.cone_fired.strip():
            cones.add(ft.cone_fired.strip())
    return cones


def result_tags_for_entry(entry: RecipeLogEntry) -> set[str]:
    """Every surface-result and defect tag across this recipe's firing
    tests -- what a "result tags" filter matches against."""
    tags = set()
    for ft in entry.firing_tests:
        if ft.surface_result and ft.surface_result.strip():
            tags.add(ft.surface_result.strip())
        tags.update(d.strip() for d in ft.defects if d.strip())
    return tags


def matches_filters(
    entry: RecipeLogEntry,
    search_text: str = "",
    cone: str = "",
    material: str = "",
    result_tag: str = "",
) -> bool:
    if search_text.strip() and search_text.strip().lower() not in entry.recipe.name.lower():
        return False
    if cone and cone not in cones_for_entry(entry):
        return False
    if material and material not in entry.material_names:
        return False
    if result_tag and result_tag not in result_tags_for_entry(entry):
        return False
    return True


def filter_entries(
    entries: list[RecipeLogEntry],
    search_text: str = "",
    cone: str = "",
    material: str = "",
    result_tag: str = "",
) -> list[RecipeLogEntry]:
    return [e for e in entries if matches_filters(e, search_text, cone, material, result_tag)]


def distinct_cones(entries: list[RecipeLogEntry]) -> list[str]:
    return sorted({c for e in entries for c in cones_for_entry(e)})


def distinct_materials(entries: list[RecipeLogEntry]) -> list[str]:
    return sorted({m for e in entries for m in e.material_names})


def distinct_result_tags(entries: list[RecipeLogEntry]) -> list[str]:
    return sorted({t for e in entries for t in result_tags_for_entry(e)})


def latest_firing_test(entry: RecipeLogEntry) -> Optional[FiringTest]:
    """Most recent firing test, or None -- entries are already sorted
    most-recent-first by core.models.list_firing_tests()."""
    return entry.firing_tests[0] if entry.firing_tests else None

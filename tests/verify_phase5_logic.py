"""
Phase 5 logic validation suite.

Covers ui/recipe_log_logic.py -- the Recipe Log tab's search/filter
logic -- headlessly, no display or PySide6 installation required, same
split as verify_phase3_logic.py / verify_phase4_logic.py before it. The
Qt widgets built on top of it (recipe_log_screen.py, firing_history_panel.py,
firing_test_dialog.py) need a real run of the app to confirm.

FiringTest/Recipe/RecipeLogEntry round-tripping through the database
(core.models, core.recipe_files) is covered in verify_phase1.py instead,
alongside the rest of the repository layer.

Run: python tests/verify_phase5_logic.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.models import Recipe, FiringTest, RecipeLogEntry

from ui.recipe_log_logic import (
    cones_for_entry,
    result_tags_for_entry,
    matches_filters,
    filter_entries,
    distinct_cones,
    distinct_materials,
    distinct_result_tags,
    latest_firing_test,
)

PASS: list[str] = []
FAIL: list[str] = []


def check(name: str, condition: bool, detail: str = ""):
    if condition:
        PASS.append(name)
    else:
        FAIL.append(f"{name}" + (f" -- {detail}" if detail else ""))


def make_entry(
    recipe_id: int,
    name: str,
    target_cone: str | None,
    material_names: list[str],
    firing_tests: list[FiringTest],
) -> RecipeLogEntry:
    return RecipeLogEntry(
        recipe=Recipe(id=recipe_id, name=name, target_cone=target_cone),
        material_names=material_names,
        firing_tests=firing_tests,
    )


def make_firing_test(
    recipe_id: int,
    date_fired: str,
    cone_fired: str | None = None,
    surface_result: str = "",
    defects: list[str] | None = None,
) -> FiringTest:
    return FiringTest(
        id=None,
        recipe_id=recipe_id,
        date_fired=date_fired,
        cone_fired=cone_fired,
        surface_result=surface_result,
        defects=defects or [],
    )


def run():
    # A clear glaze fired twice: once at the target cone with a defect,
    # once (reformulated) with no defects and a different surface.
    # list_firing_tests() (core/models.py) always returns most-recently-
    # fired first -- this list is ordered to match that real guarantee,
    # since latest_firing_test() relies on it rather than re-sorting.
    clear_glaze = make_entry(
        1,
        "Cone 6 Clear",
        target_cone="6",
        material_names=["Ferro Frit 3124", "Custer Feldspar", "Silica", "EPK Kaolin"],
        firing_tests=[
            make_firing_test(1, "2026-08-01", cone_fired="5", surface_result="Satin", defects=[]),
            make_firing_test(1, "2026-07-01", cone_fired="6", surface_result="Glossy", defects=["Crazing"]),
        ],
    )
    # A cobalt blue with a single firing.
    cobalt_blue = make_entry(
        2,
        "Cobalt Blue",
        target_cone="6",
        material_names=["Ferro Frit 3124", "Custer Feldspar", "Silica", "Cobalt Oxide"],
        firing_tests=[
            make_firing_test(2, "2026-07-15", cone_fired="6", surface_result="Glossy", defects=["Pinholing"]),
        ],
    )
    # Never fired yet.
    untested = make_entry(
        3,
        "Experimental Matte",
        target_cone="10",
        material_names=["Custer Feldspar", "Talc"],
        firing_tests=[],
    )
    entries = [clear_glaze, cobalt_blue, untested]

    # ===================================================================
    # cones_for_entry / result_tags_for_entry
    # ===================================================================
    print("== cones_for_entry / result_tags_for_entry ==")

    check(
        "cones_for_entry includes both target and every fired cone",
        cones_for_entry(clear_glaze) == {"6", "5"},
    )
    check(
        "cones_for_entry for a never-fired recipe is just its target",
        cones_for_entry(untested) == {"10"},
    )
    check(
        "result_tags_for_entry includes surface results and defects across all firings",
        result_tags_for_entry(clear_glaze) == {"Glossy", "Crazing", "Satin"},
    )
    check(
        "result_tags_for_entry is empty for a never-fired recipe",
        result_tags_for_entry(untested) == set(),
    )

    # ===================================================================
    # matches_filters / filter_entries
    # ===================================================================
    print("== matches_filters / filter_entries ==")

    check("no filters matches everything", filter_entries(entries) == entries)

    check(
        "search_text matches on recipe name, case-insensitive",
        [e.recipe.name for e in filter_entries(entries, search_text="cobalt")] == ["Cobalt Blue"],
    )
    check(
        "search_text with no match returns nothing",
        filter_entries(entries, search_text="nonexistent recipe name") == [],
    )

    cone_5_matches = filter_entries(entries, cone="5")
    check(
        "cone filter matches a recipe fired at that cone even if it's not the target",
        [e.recipe.name for e in cone_5_matches] == ["Cone 6 Clear"],
    )
    cone_10_matches = filter_entries(entries, cone="10")
    check(
        "cone filter matches on target_cone for a never-fired recipe",
        [e.recipe.name for e in cone_10_matches] == ["Experimental Matte"],
    )

    material_matches = filter_entries(entries, material="Cobalt Oxide")
    check(
        "material filter matches recipes containing that material",
        [e.recipe.name for e in material_matches] == ["Cobalt Blue"],
    )

    tag_matches = filter_entries(entries, result_tag="Pinholing")
    check(
        "result_tag filter matches a defect tag",
        [e.recipe.name for e in tag_matches] == ["Cobalt Blue"],
    )
    surface_matches = filter_entries(entries, result_tag="Glossy")
    check(
        "result_tag filter matches a surface-result tag across multiple recipes",
        {e.recipe.name for e in surface_matches} == {"Cone 6 Clear", "Cobalt Blue"},
    )
    check(
        "result_tag filter excludes a never-fired recipe (no tags to match)",
        untested not in surface_matches,
    )

    combined = filter_entries(entries, cone="6", result_tag="Glossy")
    check(
        "filters combine with AND semantics",
        {e.recipe.name for e in combined} == {"Cone 6 Clear", "Cobalt Blue"},
    )
    combined_narrower = filter_entries(entries, cone="6", material="Cobalt Oxide")
    check(
        "combining cone + material narrows to the single matching recipe",
        [e.recipe.name for e in combined_narrower] == ["Cobalt Blue"],
    )

    check(
        "matches_filters agrees with filter_entries for a single entry",
        matches_filters(cobalt_blue, cone="6", material="Cobalt Oxide") is True,
    )

    # ===================================================================
    # distinct_cones / distinct_materials / distinct_result_tags
    # ===================================================================
    print("== distinct_cones / distinct_materials / distinct_result_tags ==")

    check("distinct_cones is sorted and de-duplicated", distinct_cones(entries) == ["10", "5", "6"])
    check(
        "distinct_materials covers materials across all recipes",
        set(distinct_materials(entries))
        == {"Ferro Frit 3124", "Custer Feldspar", "Silica", "EPK Kaolin", "Cobalt Oxide", "Talc"},
    )
    check(
        "distinct_result_tags covers surface results and defects across all recipes",
        set(distinct_result_tags(entries)) == {"Glossy", "Satin", "Crazing", "Pinholing"},
    )
    check("distinct_* on an empty entry list returns empty lists", distinct_cones([]) == [])

    # ===================================================================
    # latest_firing_test
    # ===================================================================
    print("== latest_firing_test ==")

    latest = latest_firing_test(clear_glaze)
    check(
        "latest_firing_test returns the first (most-recent-first) entry",
        latest is not None and latest.date_fired == "2026-08-01",
    )
    check("latest_firing_test is None for a never-fired recipe", latest_firing_test(untested) is None)

    # ===================================================================
    # Report
    # ===================================================================
    print()
    print(f"{len(PASS)} passed, {len(FAIL)} failed")
    if FAIL:
        print("\nFAILURES:")
        for f in FAIL:
            print(f"  - {f}")
    return len(FAIL) == 0


if __name__ == "__main__":
    ok = run()
    sys.exit(0 if ok else 1)

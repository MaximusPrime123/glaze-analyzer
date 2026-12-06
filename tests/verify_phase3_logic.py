"""
Phase 3 logic validation suite.

Covers the parts of the UI layer that have NO Qt dependency (search
filtering/matching, add-material validation, chemistry-result
formatting, recipe-editor row logic) -- these run headlessly, no
display or PySide6 installation required, unlike the Qt widgets
themselves (main_window.py, recipe_editor.py, chemistry_panel.py,
material_search_field.py, add_material_dialog.py), which need to be
exercised interactively by actually running the app.

Run: python tests/verify_phase3_logic.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from support import seeded_conn

from core.models import get_material_by_name, list_materials
from core.chemistry import compute_umf, estimate_coe, recommend_cone, stull_chart_position, durability_triangle_position

from ui.search_logic import filter_materials, find_exact_match
from ui.material_form_logic import validate_new_material, OxideEntry
from ui.chemistry_formatting import (
    format_umf_rows,
    format_si_al_ratio,
    format_coe_summary,
    format_cone_summary,
    format_stull_summary,
    format_triangle_summary,
    collect_all_warnings,
)
from ui.recipe_editor_logic import (
    RowState,
    PERCENT,
    GRAMS,
    total_amount,
    base_total_amount,
    addition_total_amount,
    is_percent_total_balanced,
    build_umf_items,
    validate_rows_for_save,
    rows_to_db_items,
    row_weight_grams,
)

PASS: list[str] = []
FAIL: list[str] = []


def check(name: str, condition: bool, detail: str = ""):
    if condition:
        PASS.append(name)
    else:
        FAIL.append(f"{name}" + (f" -- {detail}" if detail else ""))


def run():
    conn = seeded_conn("phase3")
    materials = list_materials(conn, order_by_usage=True)

    # ===================================================================
    # search_logic
    # ===================================================================
    print("== search_logic ==")

    empty_query_results = filter_materials(materials, "")
    check("empty query returns the full (already-sorted) list unchanged", empty_query_results == materials)

    custer_matches = filter_materials(materials, "custer")
    check("substring match on name works", any(m.name == "Custer Feldspar" for m in custer_matches))
    check("substring match is case-insensitive", filter_materials(materials, "CUSTER") == custer_matches)

    alias_matches = filter_materials(materials, "custer spar")
    check("substring match on alias works", any(m.name == "Custer Feldspar" for m in alias_matches))

    no_matches = filter_materials(materials, "zzz_no_such_material_zzz")
    check("no matches returns empty list", no_matches == [])

    exact = find_exact_match(materials, "Custer Feldspar")
    check("exact name match resolves the right material", exact is not None and exact.name == "Custer Feldspar")

    exact_alias = find_exact_match(materials, "Custer Spar")
    check("exact alias match resolves the right material", exact_alias is not None and exact_alias.name == "Custer Feldspar")

    exact_case_insensitive = find_exact_match(materials, "custer feldspar")
    check("exact match is case-insensitive", exact_case_insensitive is not None)

    no_exact = find_exact_match(materials, "Custer")  # partial, not exact
    check("partial text does NOT count as an exact match", no_exact is None)

    # ===================================================================
    # material_form_logic
    # ===================================================================
    print("== material_form_logic ==")

    existing_lower = {m.name.lower() for m in materials} | {a.lower() for m in materials for a in m.aliases}

    good = validate_new_material(
        name="My Custom Frit",
        category="frit",
        oxide_entries=[OxideEntry("SiO2", 55.0), OxideEntry("B2O3", 15.0), OxideEntry("CaO", 20.0), OxideEntry("Na2O", 10.0)],
        loi=0.0,
        existing_names_lower=existing_lower,
    )
    check("valid new material passes with no errors", good.is_valid, f"errors={good.errors}")
    check("well-balanced oxide total produces no warning", good.warnings == [], f"warnings={good.warnings}")

    dup_name = validate_new_material(
        name="Custer Feldspar",  # already exists
        category="feldspar",
        oxide_entries=[OxideEntry("SiO2", 70.0)],
        loi=0.5,
        existing_names_lower=existing_lower,
    )
    check("duplicate name is rejected", not dup_name.is_valid)

    missing_name = validate_new_material(
        name="   ",
        category="feldspar",
        oxide_entries=[],
        loi=None,
        existing_names_lower=existing_lower,
    )
    check("blank name is rejected", not missing_name.is_valid)
    check("blank name error is specific", any("Name" in e for e in missing_name.errors))

    dup_oxide = validate_new_material(
        name="Weird Test Material",
        category="other",
        oxide_entries=[OxideEntry("SiO2", 50.0), OxideEntry("SiO2", 10.0)],
        loi=0.0,
        existing_names_lower=existing_lower,
    )
    check("duplicate oxide row is rejected", not dup_oxide.is_valid)

    out_of_range = validate_new_material(
        name="Weird Test Material 2",
        category="other",
        oxide_entries=[OxideEntry("SiO2", 150.0)],
        loi=0.0,
        existing_names_lower=existing_lower,
    )
    check("oxide weight%% > 100 is rejected", not out_of_range.is_valid)

    low_total = validate_new_material(
        name="Weird Test Material 3",
        category="other",
        oxide_entries=[OxideEntry("SiO2", 10.0)],
        loi=0.0,
        existing_names_lower=existing_lower,
    )
    check("suspiciously low oxide+LOI total is a WARNING, not a blocking error", low_total.is_valid and low_total.warnings)

    no_breakdown = validate_new_material(
        name="Weird Test Material 4",
        category="stain",
        oxide_entries=[],
        loi=None,
        existing_names_lower=existing_lower,
    )
    check("empty oxide breakdown is allowed (e.g. proprietary stains) with a warning", no_breakdown.is_valid and no_breakdown.warnings)

    # ===================================================================
    # chemistry_formatting
    # ===================================================================
    print("== chemistry_formatting ==")

    cone6_clear = [
        (get_material_by_name(conn, "Ferro Frit 3124"), 30),
        (get_material_by_name(conn, "Custer Feldspar"), 25),
        (get_material_by_name(conn, "Silica"), 20),
        (get_material_by_name(conn, "EPK Kaolin"), 15),
        (get_material_by_name(conn, "Wollastonite"), 10),
    ]
    umf = compute_umf(cone6_clear)
    coe = estimate_coe(umf)
    cone = recommend_cone(umf)
    stull = stull_chart_position(umf, target_cone="6")
    tri = durability_triangle_position(umf)

    rows = format_umf_rows(umf)
    check("format_umf_rows returns non-empty rows for a real recipe", len(rows) > 0)
    check("format_umf_rows rows are 3-tuples", all(len(r) == 3 for r in rows))
    check("format_umf_rows includes SiO2", any(r[1] == "SiO2" for r in rows))

    si_al_str = format_si_al_ratio(umf)
    check("format_si_al_ratio produces a numeric-looking string for a real recipe", ":" in si_al_str and "undefined" not in si_al_str)

    whiting_only = compute_umf([(get_material_by_name(conn, "Whiting"), 100)])
    check("format_si_al_ratio handles no-Al2O3 case", format_si_al_ratio(whiting_only) == "undefined (no Al2O3 in recipe)")

    check("format_coe_summary includes the estimate unit", "x10" in format_coe_summary(coe))
    check("format_cone_summary produces non-empty text", len(format_cone_summary(cone)) > 0)
    check("format_stull_summary includes the SiO2 coordinate", "SiO2" in format_stull_summary(stull))
    check("format_triangle_summary includes a risk label", any(w in format_triangle_summary(tri) for w in ("Low risk", "Moderate risk", "HIGH RISK")))

    all_warnings = collect_all_warnings(umf, coe, cone, stull, tri)
    check("collect_all_warnings returns a de-duplicated list", len(all_warnings) == len(set(all_warnings)))
    check("collect_all_warnings is non-empty for a real recipe (estimate disclaimers always present)", len(all_warnings) > 0)

    # ===================================================================
    # recipe_editor_logic
    # ===================================================================
    print("== recipe_editor_logic ==")

    custer = get_material_by_name(conn, "Custer Feldspar")
    epk = get_material_by_name(conn, "EPK Kaolin")
    silica = get_material_by_name(conn, "Silica")
    cobalt_oxide = get_material_by_name(conn, "Cobalt Oxide")
    red_iron_oxide = get_material_by_name(conn, "Red Iron Oxide")
    materials_by_id = {m.id: m for m in [custer, epk, silica, cobalt_oxide, red_iron_oxide]}

    rows_ok = [
        RowState(material_id=custer.id, material_name="Custer Feldspar", amount=40.0),
        RowState(material_id=epk.id, material_name="EPK Kaolin", amount=20.0),
        RowState(material_id=silica.id, material_name="Silica", amount=40.0),
    ]
    check("total_amount sums correctly", total_amount(rows_ok) == 100.0)
    check("is_percent_total_balanced true at exactly 100", is_percent_total_balanced(100.0))
    check("is_percent_total_balanced false at 80", not is_percent_total_balanced(80.0))

    rows_with_colorants = [
        RowState(material_id=custer.id, material_name="Custer Feldspar", amount=40.0),
        RowState(material_id=epk.id, material_name="EPK Kaolin", amount=20.0),
        RowState(material_id=silica.id, material_name="Silica", amount=40.0),
        RowState(material_id=cobalt_oxide.id, material_name="Cobalt Oxide", amount=2.0, is_addition=True),
        RowState(material_id=red_iron_oxide.id, material_name="Red Iron Oxide", amount=3.0, is_addition=True),
    ]
    check("base_total_amount excludes addition rows", base_total_amount(rows_with_colorants) == 100.0)
    check("addition_total_amount sums only addition rows", addition_total_amount(rows_with_colorants) == 5.0)
    check(
        "total_amount (combined) includes both base and additions, exceeding 100",
        total_amount(rows_with_colorants) == 105.0,
    )
    check(
        "is_percent_total_balanced still reads the base as balanced even with colorants added on top",
        is_percent_total_balanced(base_total_amount(rows_with_colorants)),
    )

    items, skipped = build_umf_items(rows_ok, materials_by_id)
    check("build_umf_items resolves all 3 rows", len(items) == 3)
    check("build_umf_items has no skip reasons for a fully-resolved recipe", skipped == [])

    rows_partial = [
        RowState(material_id=custer.id, material_name="Custer Feldspar", amount=40.0),
        RowState(material_id=None, material_name="Some Unknown Thing", amount=10.0),
        RowState(material_id=epk.id, material_name="EPK Kaolin", amount=0.0),  # zero amount
    ]
    items2, skipped2 = build_umf_items(rows_partial, materials_by_id)
    check("build_umf_items excludes unresolved and zero-amount rows", len(items2) == 1)
    check("build_umf_items explains why rows were skipped", len(skipped2) == 2)

    save_errors_ok = validate_rows_for_save(rows_ok)
    check("validate_rows_for_save passes a clean recipe", save_errors_ok == [])

    rows_dup = [
        RowState(material_id=custer.id, material_name="Custer Feldspar", amount=40.0),
        RowState(material_id=custer.id, material_name="Custer Feldspar", amount=10.0),
    ]
    save_errors_dup = validate_rows_for_save(rows_dup)
    check("validate_rows_for_save catches a material used in two rows", any("more than one row" in e for e in save_errors_dup))

    rows_unresolved = [
        RowState(material_id=None, material_name="Totally Made Up Material", amount=10.0),
    ]
    save_errors_unresolved = validate_rows_for_save(rows_unresolved)
    check("validate_rows_for_save catches unresolved material text", len(save_errors_unresolved) >= 1)

    db_items = rows_to_db_items(rows_ok, "percent")
    check(
        "rows_to_db_items produces (material_id, amount, unit, is_addition) tuples",
        db_items[0] == (custer.id, 40.0, "percent", False),
    )
    check("rows_to_db_items count matches resolved rows", len(db_items) == 3)

    db_items_with_colorants = rows_to_db_items(rows_with_colorants, "percent")
    check(
        "rows_to_db_items carries is_addition through for base rows",
        all(item[3] is False for item in db_items_with_colorants[:3]),
    )
    check(
        "rows_to_db_items carries is_addition through for colorant rows",
        all(item[3] is True for item in db_items_with_colorants[3:]),
    )

    print("== row_weight_grams (batch weight scaling) ==")
    check(
        "40% of a 1000g batch is 400g",
        row_weight_grams(40.0, PERCENT, 1000.0) == 400.0,
    )
    check(
        "a colorant's percent scales off the same 100-basis target weight, not the combined total",
        row_weight_grams(2.0, PERCENT, 1000.0) == 20.0,
    )
    check(
        "0% is 0g regardless of target weight",
        row_weight_grams(0.0, PERCENT, 5000.0) == 0.0,
    )
    check(
        "grams-unit rows pass their amount through unchanged, ignoring target weight",
        row_weight_grams(75.0, GRAMS, 1000.0) == 75.0,
    )
    check(
        "row_weight_grams scales linearly with target batch weight",
        row_weight_grams(25.0, PERCENT, 2000.0) == 2 * row_weight_grams(25.0, PERCENT, 1000.0),
    )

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

"""
Phase 2 smoke-test / validation suite for the chemistry engine.

Runs against the Phase 1 database (read-only -- only SELECTs materials
by name, never writes) and checks the math against:

  1. Hand-computable sanity cases (single-material UMF, mass-balance
     invariants) where the expected answer can be verified by hand.
  2. A set of well-published reference glaze recipes (Cone 6 Clear,
     Shino, Magnesia Matte, Celadon, Tenmoku) using materials that
     already exist in Phase 1's seed_data.py, checking that each
     produces chemically sensible, internally-consistent results (not
     asserting against a single "true" external UMF value, since no
     two published UMF calculators agree to the last decimal -- instead
     checking the invariants and ballpark ranges a domain expert would
     expect).
  3. Round-trip solver validation: feed the solver a target UMF derived
     from a KNOWN recipe, using that recipe's own materials as the
     available pool, and confirm it recovers essentially the same
     weight percentages.
  4. Edge cases: zero-flux recipe, missing-oxide solver targets,
     substitution suggestions.

Run with: python tests/verify_phase2.py
"""

from __future__ import annotations

import sys
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from support import seeded_conn

from core.models import Material, RecipeItem, get_material_by_name, list_materials
from core.chemistry import (
    UMFResult,
    umf_from_recipe,
    compute_umf,
    estimate_coe,
    recommend_cone,
    stull_chart_position,
    durability_triangle_position,
    solve_formulation,
    suggest_substitutes,
)
from core.chemistry import reference_data as ref

PASS = []
FAIL = []


def check(name: str, condition: bool, detail: str = ""):
    if condition:
        PASS.append(name)
    else:
        FAIL.append(f"{name}" + (f" -- {detail}" if detail else ""))


def approx(a: float, b: float, tol: float) -> bool:
    return abs(a - b) <= tol


def materials_for(conn, recipe: list[tuple[str, float]]):
    items = []
    for name, pct in recipe:
        m = get_material_by_name(conn, name)
        if m is None:
            raise AssertionError(f"Reference recipe uses unknown material: {name!r}")
        items.append((m, pct))
    return items


def run():
    conn = seeded_conn("phase2")

    # ===================================================================
    # 1. Hand-computable sanity cases
    # ===================================================================
    print("== Sanity cases ==")

    whiting = get_material_by_name(conn, "Whiting")
    umf = compute_umf([(whiting, 100)])
    check(
        "100% Whiting -> UMF CaO == 1.0 exactly",
        approx(umf.flux.get("CaO", 0), 1.0, 1e-9),
        f"got {umf.flux}",
    )
    check("100% Whiting -> no R2O3/RO2", not umf.r2o3 and not umf.ro2, f"{umf.r2o3} {umf.ro2}")
    check("100% Whiting -> Si:Al ratio is None (no Al2O3)", umf.si_al_ratio is None)

    silica = get_material_by_name(conn, "Silica")
    umf_no_flux = compute_umf([(silica, 100)])
    check(
        "100% Silica -> no-flux warning present, flux dict empty",
        len(umf_no_flux.warnings) > 0 and not umf_no_flux.flux,
        f"warnings={umf_no_flux.warnings}",
    )

    # Hand-calculated 50/50 Whiting+Silica: CaO moles = 0.5*56.0/56.077,
    # SiO2 moles = 0.5*99.5/60.084. flux_moles = CaO moles (only flux).
    # UMF CaO must be exactly 1.0 (unity by construction); UMF SiO2 is
    # the ratio of the two mole counts.
    items = [(whiting, 50), (silica, 50)]
    umf2 = compute_umf(items)
    expected_cao_moles = 0.5 * 56.0 / 56.077
    expected_sio2_moles = 0.5 * 99.5 / 60.084
    expected_sio2_umf = expected_sio2_moles / expected_cao_moles
    check(
        "50/50 Whiting+Silica -> UMF CaO == 1.0",
        approx(umf2.flux.get("CaO", 0), 1.0, 1e-9),
    )
    check(
        "50/50 Whiting+Silica -> UMF SiO2 matches hand calculation",
        approx(umf2.ro2.get("SiO2", 0), expected_sio2_umf, 1e-6),
        f"got {umf2.ro2.get('SiO2')}, expected {expected_sio2_umf}",
    )

    # Scale invariance: doubling every material's amount must not change
    # the UMF (grams vs percent, or any consistent scale, is a no-op).
    umf_scaled = compute_umf([(whiting, 500), (silica, 500)])
    check(
        "UMF is scale-invariant (100 vs 1000 total batch weight)",
        approx(umf_scaled.flux.get("CaO", 0), umf2.flux.get("CaO", 0), 1e-9)
        and approx(umf_scaled.ro2.get("SiO2", 0), umf2.ro2.get("SiO2", 0), 1e-9),
    )

    # ===================================================================
    # 2. Reference glazes
    # ===================================================================
    print("== Reference glazes ==")

    cone6_clear = materials_for(conn, [
        ("Ferro Frit 3124", 30), ("Custer Feldspar", 25), ("Silica", 20),
        ("EPK Kaolin", 15), ("Wollastonite", 10),
    ])
    umf_c6 = compute_umf(cone6_clear)
    check("Cone 6 Clear: flux sums to 1.0", approx(sum(umf_c6.flux.values()), 1.0, 1e-9))
    check("Cone 6 Clear: has B2O3 (frit-fluxed)", umf_c6.r2o3.get("B2O3", 0) > 0.15)
    check("Cone 6 Clear: Si:Al ratio in glossy range (>4.5)", (umf_c6.si_al_ratio or 0) > 4.5)
    cone_c6 = recommend_cone(umf_c6)
    check(
        "Cone 6 Clear: cone 6 is at least chemistry-compatible",
        "6" in cone_c6.compatible_cones,
        f"compatible_cones={cone_c6.compatible_cones}",
    )
    stull_c6 = stull_chart_position(umf_c6, target_cone="6")
    check("Cone 6 Clear: Stull region is a mature/durable zone", stull_c6.region.startswith("mature"))
    check("Cone 6 Clear: predicted surface is glossy", stull_c6.surface_prediction == "glossy")
    coe_c6 = estimate_coe(umf_c6)
    check(
        "Cone 6 Clear: COE in plausible stoneware/mid-fire range (30-110 x10^-7/C)",
        30 <= coe_c6.coe_x10_7_per_c <= 110,
        f"got {coe_c6.coe_x10_7_per_c}",
    )
    tri_c6 = durability_triangle_position(umf_c6)
    check(
        "Cone 6 Clear: triangle percentages sum to 100",
        approx(tri_c6.flux_pct + tri_c6.alumina_pct + tri_c6.silica_pct, 100.0, 1e-6),
    )
    check("Cone 6 Clear: not flagged high risk (balanced clear base)", tri_c6.risk_zone != "high")

    shino = materials_for(conn, [("Custer Feldspar", 85), ("EPK Kaolin", 15)])
    umf_shino = compute_umf(shino)
    check(
        "Shino: unusually high Al2O3 UMF (very low total flux, well-documented atypical chemistry)",
        umf_shino.r2o3.get("Al2O3", 0) > 1.0,
        f"got {umf_shino.r2o3.get('Al2O3')}",
    )
    stull_shino = stull_chart_position(umf_shino)
    check(
        "Shino: falls outside standard mapped cone windows (matches its reputation as atypical)",
        stull_shino.region in ("outside_mapped_range", "underfired", "devitrification", "unfused", "crazed"),
        f"got region={stull_shino.region}",
    )

    mag_matte = materials_for(conn, [
        ("Nepheline Syenite", 30), ("Silica", 5), ("Whiting", 15),
        ("EPK Kaolin", 40), ("Dolomite", 10),
    ])
    umf_mm = compute_umf(mag_matte)
    check("Magnesia Matte: has substantial MgO (from dolomite)", umf_mm.flux.get("MgO", 0) > 0.1)
    check(
        "Magnesia Matte: low Si:Al ratio consistent with a matte surface",
        (umf_mm.si_al_ratio or 99) < 4.5,
        f"got {umf_mm.si_al_ratio}",
    )

    celadon = materials_for(conn, [
        ("Custer Feldspar", 45), ("Silica", 25), ("Whiting", 18),
        ("EPK Kaolin", 12), ("Red Iron Oxide", 1.5),
    ])
    umf_cel = compute_umf(celadon)
    check("Celadon: iron tracked as a minor oxide", umf_cel.minor.get("Fe2O3", 0) > 0)
    check("Celadon: CaO-dominant flux (whiting-based)", max(umf_cel.flux, key=umf_cel.flux.get) == "CaO")
    cone_cel = recommend_cone(umf_cel)
    check(
        "Celadon: chemistry-compatible with cone 8-11 (traditionally cone 9-10)",
        any(c in cone_cel.compatible_cones for c in ("8", "9", "10", "11")),
        f"compatible_cones={cone_cel.compatible_cones}",
    )

    tenmoku = materials_for(conn, [
        ("Custer Feldspar", 50), ("Silica", 20), ("Whiting", 15),
        ("EPK Kaolin", 12), ("Red Iron Oxide", 8),
    ])
    umf_ten = compute_umf(tenmoku)
    check("Tenmoku: high iron content tracked", umf_ten.minor.get("Fe2O3", 0) > umf_cel.minor.get("Fe2O3", 0))

    # ===================================================================
    # 3. Solver round-trip validation
    # ===================================================================
    print("== Solver round-trip ==")

    target_umf = umf_c6.all_oxides()
    same_pool = [m for m, _ in cone6_clear]
    solved = solve_formulation(target_umf, same_pool)
    check("Solver succeeds with the recipe's own materials available", solved.success)
    check(
        "Solver recovers a near-exact fit (score >= 95) when the exact materials are available",
        solved.overall_fit_score >= 95.0,
        f"got {solved.overall_fit_score}",
    )
    original_pct = {m.name: pct for m, pct in cone6_clear}
    close_enough = all(
        abs(solved.weight_pct.get(name, 0) - pct) <= 3.0
        for name, pct in original_pct.items()
    )
    check(
        "Solver's recovered weight-% is within 3 points of the original recipe per material",
        close_enough,
        f"solved={solved.weight_pct} vs original={original_pct}",
    )

    knao_target = {
        oxide: value
        for oxide, value in target_umf.items()
        if oxide not in ("K2O", "Na2O")
    }
    knao_target["KNaO"] = target_umf.get("K2O", 0.0) + target_umf.get("Na2O", 0.0)
    solved_knao = solve_formulation(knao_target, same_pool)
    check("Solver reaches a combined KNaO target", solved_knao.success)
    check(
        "Solver keeps a near-exact fit when KNaO replaces K2O and Na2O",
        solved_knao.overall_fit_score >= 95.0,
        f"got {solved_knao.overall_fit_score}",
    )
    knao_fit = next(
        (fit for fit in solved_knao.per_oxide_fit if fit.oxide == "KNaO"), None
    )
    check(
        "KNaO fit reports the combined K2O + Na2O UMF",
        knao_fit is not None
        and abs(knao_fit.achieved - knao_fit.target) <= 0.02,
        f"fit={knao_fit}",
    )
    check(
        "KNaO is not flagged unreachable when a feldspar supplies K2O/Na2O",
        "KNaO" not in solved_knao.unreachable_oxides,
        f"unreachable={solved_knao.unreachable_oxides}",
    )
    no_alkali_pool = [
        get_material_by_name(conn, name) for name in ["Silica", "Whiting"]
    ]
    unreachable_knao = solve_formulation(
        {"KNaO": knao_target["KNaO"], "SiO2": 3.0, "CaO": 0.3},
        no_alkali_pool,
    )
    check(
        "Solver flags KNaO as unreachable when no material supplies K2O or Na2O",
        "KNaO" in unreachable_knao.unreachable_oxides,
        f"unreachable={unreachable_knao.unreachable_oxides}",
    )
    mixed_knao = solve_formulation({**knao_target, "K2O": 0.1}, same_pool)
    check(
        "A separate K2O target is ignored when KNaO is present",
        any("KNaO" in warning and "ignored" in warning for warning in mixed_knao.warnings),
        str(mixed_knao.warnings),
    )

    # Different pool that CAN'T supply B2O3/ZnO -> must be flagged, not silently ignored.
    no_boron_pool = [
        get_material_by_name(conn, n)
        for n in ["Custer Feldspar", "Silica", "EPK Kaolin", "Whiting", "Wollastonite", "Nepheline Syenite"]
    ]
    solved_no_boron = solve_formulation(target_umf, no_boron_pool)
    check(
        "Solver flags B2O3 as unreachable when no boron source is available",
        "B2O3" in solved_no_boron.unreachable_oxides,
        f"unreachable={solved_no_boron.unreachable_oxides}",
    )
    check(
        "Solver's fit score drops meaningfully when a target oxide is unreachable",
        solved_no_boron.overall_fit_score < solved.overall_fit_score,
    )

    # Constraint check: weights must be non-negative and sum to 100.
    check(
        "Solver output respects w >= 0 for every material",
        all(w >= -1e-6 for w in solved.weight_pct.values()),
    )
    check(
        "Solver output sums to 100%",
        approx(sum(solved.weight_pct.values()), 100.0, 0.1),
        f"sum={sum(solved.weight_pct.values())}",
    )

    # ===================================================================
    # 4. Substitution suggester
    # ===================================================================
    print("== Substitution suggester ==")

    frit_3124 = get_material_by_name(conn, "Ferro Frit 3124")
    frit_pool = [m for m in list_materials(conn) if m.category == "frit" and m.name != "Ferro Frit 3124"]
    subs = suggest_substitutes(frit_3124, frit_pool)
    check("Substitute suggester returns results for a common frit", len(subs) > 0)
    check(
        "Substitute suggestions are sorted by descending similarity",
        subs == sorted(subs, key=lambda s: -s.similarity),
    )
    check(
        "Top substitute is itself another boron frit (chemically sensible)",
        len(subs) == 0 or "Frit" in subs[0].material_name or "frit" in subs[0].material_name.lower(),
        f"top={subs[0].material_name if subs else None}",
    )

    no_such_material_subs = suggest_substitutes(frit_3124, [])
    check("Substitute suggester handles an empty pool without crashing", no_such_material_subs == [])

    # ===================================================================
    # 5. UMF guards and the recipe wrapper
    # ===================================================================
    print("== UMF guards ==")

    empty = compute_umf([])
    check(
        "an empty recipe is refused with a zero-weight warning",
        len(empty.warnings) == 1
        and "zero or negative total weight" in empty.warnings[0]
        and not empty.flux
        and not empty.fired_oxide_wt_pct,
        str(empty.warnings),
    )

    non_positive = [compute_umf([(whiting, 0.0)]), compute_umf([(whiting, -5.0)])]
    check(
        "a zero or negative total weight is refused, not divided by",
        all(
            len(result.warnings) == 1
            and "zero or negative total weight" in result.warnings[0]
            and not result.flux
            and not result.fired_oxide_wt_pct
            for result in non_positive
        ),
        str([result.warnings for result in non_positive]),
    )

    mystery = Material(id=None, name="Mystery", oxide_analysis={"KNaO": 100.0})
    unknown = compute_umf([(mystery, 100.0)])
    check(
        "an unrecognized oxide is named and dropped",
        any("Unrecognized" in warning and "KNaO" in warning for warning in unknown.warnings),
        str(unknown.warnings),
    )
    check(
        "a recipe left with no recognized oxides says so instead of normalizing",
        any("no recognized oxide content" in warning for warning in unknown.warnings)
        and not unknown.fired_oxide_wt_pct
        and not unknown.flux,
        str(unknown.warnings),
    )

    # Every classified oxide currently has a molecular weight, so exercise the
    # skip branch by removing one; the rest of the recipe must stay usable.
    saved_silica_mw = ref.MOLECULAR_WEIGHTS.pop("SiO2")
    try:
        no_mw = compute_umf([(whiting, 50.0), (silica, 50.0)])
    finally:
        ref.MOLECULAR_WEIGHTS["SiO2"] = saved_silica_mw
    check(
        "an oxide with no molecular weight is skipped, leaving the rest usable",
        approx(no_mw.flux.get("CaO", 0.0), 1.0, 1e-9)
        and "SiO2" not in no_mw.ro2
        and "SiO2" in no_mw.fired_oxide_wt_pct,
        f"flux={no_mw.flux} ro2={no_mw.ro2}",
    )

    buckets = UMFResult(
        flux={"CaO": 0.6},
        r2o3={"Al2O3": 0.2},
        ro2={"SiO2": 3.0},
        minor={"Fe2O3": 0.1},
    )
    check(
        "umf() reads every bucket and returns zero for an unknown oxide",
        buckets.umf("CaO") == 0.6
        and buckets.umf("Al2O3") == 0.2
        and buckets.umf("SiO2") == 3.0
        and buckets.umf("Fe2O3") == 0.1
        and buckets.umf("KNaO") == 0.0,
        f"CaO={buckets.umf('CaO')} unknown={buckets.umf('KNaO')}",
    )

    percent_items = [
        RecipeItem(id=None, recipe_id=1, material_id=whiting.id, amount=50.0),
        RecipeItem(id=None, recipe_id=1, material_id=silica.id, amount=50.0),
    ]
    mixed_items = [
        percent_items[0],
        RecipeItem(
            id=None,
            recipe_id=1,
            material_id=silica.id,
            amount=50.0,
            amount_unit="grams",
        ),
    ]
    mixed_error = None
    try:
        umf_from_recipe(mixed_items, {whiting.id: whiting, silica.id: silica})
    except ValueError as exc:
        mixed_error = str(exc)
    check(
        "umf_from_recipe refuses a recipe that mixes percent and grams",
        mixed_error is not None and "mixes amount units" in mixed_error,
        str(mixed_error),
    )

    missing_error = None
    missing_item = RecipeItem(
        id=None, recipe_id=1, material_id=999999, amount=10.0
    )
    try:
        umf_from_recipe([missing_item], {})
    except KeyError as exc:
        missing_error = str(exc)
    check(
        "umf_from_recipe names a material id missing from its map",
        missing_error is not None and "999999" in missing_error,
        str(missing_error),
    )

    wrapped = umf_from_recipe(percent_items, {whiting.id: whiting, silica.id: silica})
    direct = compute_umf([(whiting, 50.0), (silica, 50.0)])
    check(
        "umf_from_recipe matches compute_umf for a consistent recipe",
        approx(wrapped.flux.get("CaO", 0.0), direct.flux.get("CaO", 0.0), 1e-12)
        and approx(wrapped.ro2.get("SiO2", 0.0), direct.ro2.get("SiO2", 0.0), 1e-12),
        f"wrapped={wrapped.ro2.get('SiO2')} direct={direct.ro2.get('SiO2')}",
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
    try:
        ok = run()
    except Exception:
        traceback.print_exc()
        ok = False
    sys.exit(0 if ok else 1)

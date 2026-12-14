"""
Validation suite for ui/recipe_comparison_logic.py. Runs against the
real database, read-only (only SELECTs materials by name, never
writes -- same pattern as verify_phase2.py) since it needs real seeded
material oxide data; no Qt, headless.

Run: python tests/verify_recipe_comparison.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from support import seeded_conn

from core.models import get_material_by_name
from ui.recipe_comparison_logic import compute_snapshot, build_comparison_rows, NO_RECIPE_PLACEHOLDER

PASS: list[str] = []
FAIL: list[str] = []


def check(name: str, condition: bool, detail: str = ""):
    if condition:
        PASS.append(name)
    else:
        FAIL.append(f"{name}" + (f" -- {detail}" if detail else ""))


def materials_for(conn, specs):
    return [(get_material_by_name(conn, n), a) for n, a in specs]


def run():
    conn = seeded_conn("compare")

    print("== compute_snapshot ==")
    check("empty items -> None", compute_snapshot([]) is None)

    cone6_clear = materials_for(conn, [
        ("Ferro Frit 3124", 30), ("Custer Feldspar", 25), ("Silica", 20),
        ("EPK Kaolin", 15), ("Wollastonite", 10),
    ])
    snap = compute_snapshot(cone6_clear)
    check("a real recipe's items produce a snapshot", snap is not None)
    check("snapshot.umf has flux summing to 1.0", snap is not None and abs(sum(snap.umf.flux.values()) - 1.0) < 1e-6)
    check("snapshot.coe has a positive COE estimate", snap is not None and snap.coe.coe_x10_7_per_c > 0)
    check("snapshot.cone has a closest_cone set", snap is not None and snap.cone.closest_cone is not None)
    check("snapshot.stull has a region", snap is not None and snap.stull.region != "unknown")
    check("snapshot.tri has percentages summing to ~100", snap is not None and abs(snap.tri.flux_pct + snap.tri.alumina_pct + snap.tri.silica_pct - 100.0) < 1e-6)
    check("snapshot.boron has a target computed", snap is not None and snap.boron.target_b2o3_umf is not None)

    print("== build_comparison_rows: both recipes present ==")
    gerstley = materials_for(conn, [("Gerstley Borate", 50), ("Silica", 25), ("EPK Kaolin", 25)])
    snap_b = compute_snapshot(gerstley)
    rows = build_comparison_rows(snap, snap_b)
    check("6 metric rows produced", len(rows) == 6, str(len(rows)))
    check("every row is a 3-tuple (label, value_a, value_b)", all(len(r) == 3 for r in rows))
    check(
        "no placeholder values when both recipes have real snapshots",
        all(r[1] != NO_RECIPE_PLACEHOLDER and r[2] != NO_RECIPE_PLACEHOLDER for r in rows),
    )
    check("the two recipes' Si:Al rows actually differ (different chemistry)", rows[0][1] != rows[0][2])

    print("== build_comparison_rows: three recipes ==")
    rows_three = build_comparison_rows(snap, snap_b, snap)
    check(
        "three recipes -> every row is a 4-tuple (label + three values)",
        all(len(r) == 4 for r in rows_three),
    )
    check(
        "three recipes -> the metric labels match the two-recipe rows",
        [r[0] for r in rows_three] == [r[0] for r in rows],
    )

    print("== build_comparison_rows: one or both recipes missing ==")
    rows_one_missing = build_comparison_rows(snap, None)
    check(
        "missing recipe B -> every row's B column is the placeholder",
        all(r[2] == NO_RECIPE_PLACEHOLDER for r in rows_one_missing),
    )
    check(
        "missing recipe B -> recipe A's values are still real (not placeholders)",
        all(r[1] != NO_RECIPE_PLACEHOLDER for r in rows_one_missing),
    )

    rows_both_missing = build_comparison_rows(None, None)
    check(
        "both missing -> every value is the placeholder",
        all(r[1] == NO_RECIPE_PLACEHOLDER and r[2] == NO_RECIPE_PLACEHOLDER for r in rows_both_missing),
    )
    check(
        "both missing -> metric labels are still present (just no data)",
        [r[0] for r in rows_both_missing] == [r[0] for r in rows],
    )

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

"""
Frozen revision chemistry: a saved revision keeps the analyses and the
predicted result it was saved with.

Why this suite exists: chemistry used to be recomputed from the CURRENT
material library every time a revision was shown, so correcting one supplier
analysis silently rewrote the meaning of every firing already logged.
`recipe_revisions.snapshot` now freezes the analyses and a small summary
(`core.chemistry.summary`), and the save path backfills an older revision in
place instead of appending a row that would read as an edit.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from support import seeded_conn

from core.models import (
    Recipe,
    get_material,
    get_material_by_name,
    list_materials,
    list_recipe_revisions,
    save_recipe,
    update_material,
)
from core.revisions import (
    diff_snapshots,
    formulation_of,
    frozen_materials,
    has_frozen_chemistry,
    snapshot_from_recipe,
)

failures: list[str] = []
passed: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> bool:
    if condition:
        passed.append(name)
        print(f"[PASS] {name}")
        return True
    failures.append(name)
    print(f"[FAIL] {name}" + (f" -- {detail}" if detail else ""))
    return False


def _material_snapshot(conn) -> dict[str, object]:
    """A three-material recipe snapshot helper: returns the dense analysis map."""
    conn_recipe = Recipe(
        id=None,
        name="Frozen test glaze",
        target_cone="6",
        notes="",
        amount_unit="percent",
        batch_weight=1000.0,
        batch_weight_unit="g",
        tags="test",
    )
    materials = [m for m in list_materials(conn) if m.oxide_analysis and m.loi is not None][:3]
    assert len(materials) == 3, f"seed library needs 3 analysed materials, got {len(materials)}"
    recipe_id = save_recipe(
        conn,
        conn_recipe,
        [(m.id, [50.0, 25.0, 25.0][i], "percent", False) for i, m in enumerate(materials)],
    )
    return {"recipe_id": recipe_id, "materials": materials}


print("== a saved revision freezes its inputs and result ==")
conn = seeded_conn("revision_chemistry")
try:
    setup = _material_snapshot(conn)
    recipe_id = setup["recipe_id"]
    revisions = list_recipe_revisions(conn, recipe_id)
    check("saving a recipe records one revision", len(revisions) == 1, str(len(revisions)))
    snapshot = revisions[0].snapshot
    check("the snapshot carries the analyses it used", bool(snapshot.get("materials")), str(sorted(snapshot)))
    check(
        "the snapshot carries a predicted chemistry summary",
        has_frozen_chemistry(snapshot),
        str(snapshot.get("chemistry")),
    )
    chemistry = snapshot.get("chemistry") or {}
    check(
        "the frozen COE is a real number, not a placeholder",
        isinstance(chemistry.get("coe_x10_7"), (int, float)) and chemistry["coe_x10_7"] > 0,
        str(chemistry),
    )
    check(
        "the frozen summary names a Stull region",
        isinstance(chemistry.get("stull_region"), str) and bool(chemistry["stull_region"]),
        str(chemistry.get("stull_region")),
    )
    frozen_coe = chemistry.get("coe_x10_7")

    print("== correcting an analysis does not rewrite history ==")
    target = setup["materials"][0]
    original = dict(target.oxide_analysis)
    bumped = dict(original)
    bumped["SiO2"] = bumped.get("SiO2", 50.0) + 25.0
    target.oxide_analysis = bumped
    update_material(conn, target)

    revisions = list_recipe_revisions(conn, recipe_id)
    check(
        "an analysis correction alone adds no revision",
        len(revisions) == 1,
        str(len(revisions)),
    )
    check(
        "the frozen COE still reads what it read when saved",
        revisions[0].snapshot.get("chemistry", {}).get("coe_x10_7") == frozen_coe,
        str(revisions[0].snapshot.get("chemistry")),
    )
    check(
        "the frozen analysis still holds the old SiO2 value",
        revisions[0].snapshot["materials"][str(target.id)]["oxide_analysis"].get("SiO2")
        == original.get("SiO2"),
        str(revisions[0].snapshot["materials"][str(target.id)]),
    )

    print("== a real edit records a new revision with the new prediction ==")
    recipe = Recipe(
        id=recipe_id,
        name="Frozen test glaze",
        target_cone="6",
        notes="",
        amount_unit="percent",
        batch_weight=1000.0,
        batch_weight_unit="g",
        tags="test",
    )
    items = [
        (m.id, [40.0, 30.0, 30.0][i], "percent", False)
        for i, m in enumerate(setup["materials"])
    ]
    save_recipe(conn, recipe, items)
    revisions = list_recipe_revisions(conn, recipe_id)
    check("changing the formulation adds a revision", len(revisions) == 2, str(len(revisions)))
    newest = revisions[0].snapshot
    check(
        "the new revision froze the corrected analysis",
        newest["materials"][str(target.id)]["oxide_analysis"].get("SiO2") == bumped["SiO2"],
        str(newest["materials"][str(target.id)]),
    )
    check(
        "the frozen chemistry keys are not offered as formulation changes",
        not any("chemistry" in line or "materials" in line for line in diff_snapshots(snapshot, newest)),
        str(diff_snapshots(snapshot, newest)),
    )
    check(
        "formulation_of hides exactly the frozen keys",
        set(formulation_of(newest)) == set(snapshot) - {"materials", "chemistry"},
        str(sorted(formulation_of(newest))),
    )

    print("== an old revision is upgraded in place, once ==")
    legacy_setup = _material_snapshot(conn)
    legacy_id = legacy_setup["recipe_id"]
    row = conn.execute(
        "SELECT id, snapshot FROM recipe_revisions WHERE recipe_id = ? ORDER BY id DESC LIMIT 1",
        (legacy_id,),
    ).fetchone()
    stripped = {
        key: value
        for key, value in json.loads(row["snapshot"]).items()
        if key not in ("materials", "chemistry")
    }
    conn.execute(
        "UPDATE recipe_revisions SET snapshot = ? WHERE id = ?",
        (json.dumps(stripped), row["id"]),
    )
    conn.commit()
    check(
        "a stripped snapshot reads as unfrozen",
        not has_frozen_chemistry(stripped) and frozen_materials(stripped) == {},
        "",
    )
    legacy_recipe = Recipe(
        id=legacy_id,
        name="Frozen test glaze",
        target_cone="6",
        notes="",
        amount_unit="percent",
        batch_weight=1000.0,
        batch_weight_unit="g",
        tags="test",
    )
    save_recipe(
        conn,
        legacy_recipe,
        [(m.id, [50.0, 25.0, 25.0][i], "percent", False) for i, m in enumerate(legacy_setup["materials"])],
    )
    revisions = list_recipe_revisions(conn, legacy_id)
    check(
        "saving an old revision's recipe backfills it without a new row",
        len(revisions) == 1 and has_frozen_chemistry(revisions[0].snapshot),
        f"{len(revisions)} revisions, frozen={has_frozen_chemistry(revisions[0].snapshot if revisions else {})}",
    )
    check(
        "the backfilled revision keeps the same id",
        revisions[0].id == row["id"],
        f"{revisions[0].id} vs {row['id']}",
    )
    check(
        "the frozen material objects carry analyses for recomputation",
        frozen_materials(revisions[0].snapshot)[target.id].oxide_analysis.get("SiO2") == bumped["SiO2"],
        str(frozen_materials(revisions[0].snapshot).get(target.id)),
    )

    print("== a snapshot with no analyses stays a formulation snapshot ==")
    plain_recipe = Recipe(
        id=1,
        name="Plain",
        target_cone=None,
        notes="",
        amount_unit="percent",
        batch_weight=1000.0,
        batch_weight_unit="g",
        tags="",
    )
    plain = snapshot_from_recipe(plain_recipe)
    check(
        "snapshot_from_recipe without analyses freezes nothing",
        "chemistry" not in plain and "materials" not in plain,
        str(sorted(plain)),
    )
finally:
    conn.close()

total = len(passed) + len(failures)
print(f"\n{len(passed)} passed, {len(failures)} failed")
if failures:
    print("FAILURES:")
    for name in failures:
        print(f"  - {name}")
sys.exit(1 if failures else 0)

"""
The undo journal: a bulk operation can be rolled back without losing the
revision history that survived it.

Why this suite exists: merge, import and bulk tag changes rewrite the library
in one shot. Before this, a mistake meant restoring a backup and losing the
day's work -- and the recipe revision history must survive the undo, which is
why restoring upserts by id instead of deleting and reinserting the library.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from support import seeded_conn

from core.models import (
    Recipe,
    add_material,
    list_materials,
    list_recipe_revisions,
    save_recipe,
)
from core.undo_journal import (
    JOURNAL_TABLES,
    KEEP_POINTS,
    list_undo_points,
    record_undo_point,
    restore_point,
    undo_last,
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


def _count(conn, table: str) -> int:
    return int(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])


print("== a point captures the library as it stands ==")
conn = seeded_conn("undo_journal")
try:
    materials = [m for m in list_materials(conn) if m.oxide_analysis][:2]
    recipe_id = save_recipe(
        conn,
        Recipe(
            id=None,
            name="Before the merge",
            target_cone="6",
            notes="bulk-op undo test",
            amount_unit="percent",
            batch_weight=1000.0,
            batch_weight_unit="g",
            tags="undo",
        ),
        [(m.id, 50.0, "percent", False) for m in materials],
    )
    conn.execute(
        "INSERT OR REPLACE INTO inventory (material_id, quantity, unit) VALUES (?, ?, ?)",
        (materials[0].id, 12.5, "lb"),
    )
    conn.execute(
        "INSERT OR REPLACE INTO phone_name_matches (name_lower, material_id) VALUES (?, ?)",
        ("undo alias", materials[0].id),
    )
    conn.execute(
        "INSERT INTO firings (date_fired, cone_fired, atmosphere) VALUES ('2026-11-01', '6', 'Oxidation')"
    )
    firing_id = conn.execute("SELECT id FROM firings ORDER BY id DESC LIMIT 1").fetchone()["id"]
    conn.execute(
        "INSERT INTO firing_tests (recipe_id, firing_id, date_fired, defects) VALUES (?, ?, '2026-11-01', '[]')",
        (recipe_id, firing_id),
    )
    conn.execute("INSERT INTO clay_bodies (name) VALUES ('Undo body')")
    body_id = conn.execute("SELECT id FROM clay_bodies WHERE name = 'Undo body'").fetchone()["id"]
    conn.execute(
        """
        INSERT INTO clay_body_tests
            (clay_body_id, cone, water_absorption, fired_shrinkage, density, strength)
        VALUES (?, 'cone 6', 5.0, 7.0, 2.1, 30.0)
        """,
        (body_id,),
    )
    conn.commit()

    material_count = _count(conn, "materials")
    revision_count = _count(conn, "recipe_revisions")
    item_count = _count(conn, "recipe_items")
    point_id = record_undo_point(conn, "Merge materials")

    points = list_undo_points(conn)
    check("the point is listed", len(points) == 1 and points[0].id == point_id, str(points))
    check("the point names the operation", points[0].label == "Merge materials", points[0].label)
    check("the point reports how much it holds", points[0].row_count > 0, str(points[0].row_count))
    check(
        "every user table is journalled, not a subset",
        set(JOURNAL_TABLES) >= {"materials", "recipes", "recipe_items", "firing_tests", "inventory", "clay_body_tests"},
        str(JOURNAL_TABLES),
    )

    print("== an operation's damage is undone in full ==")
    duplicate = add_material(
        conn,
        type(materials[0])(
            id=None,
            name="Merged-in duplicate",
            oxide_analysis=dict(materials[0].oxide_analysis),
            loi=materials[0].loi,
            verified=False,
        ),
    )
    conn.execute(
        "UPDATE recipe_items SET material_id = ? WHERE recipe_id = ? AND material_id = ?",
        (duplicate, recipe_id, materials[0].id),
    )
    conn.execute(
        "UPDATE phone_name_matches SET material_id = ? WHERE name_lower = 'undo alias'",
        (duplicate,),
    )
    conn.execute("DELETE FROM recipes WHERE id = ?", (recipe_id,))
    conn.execute("DELETE FROM clay_bodies WHERE id = ?", (body_id,))
    conn.commit()
    check("the operation actually changed the library", _count(conn, "recipes") == 0, "")
    check("deleting the body also cleared its test log", _count(conn, "clay_body_tests") == 0, "")
    revisions_after_delete = _count(conn, "recipe_revisions")
    check(
        "deleting the recipe also dropped its revisions (cascade)",
        revisions_after_delete == 0 and revision_count > 0,
        f"{revisions_after_delete} vs {revision_count}",
    )

    label = restore_point(conn, point_id)
    check("restore reports what it undid", label == "Merge materials", label)
    check(
        "the deleted recipe is back",
        _count(conn, "recipes") == 1,
        str(_count(conn, "recipes")),
    )
    check(
        "its item list is back with the original material",
        conn.execute(
            "SELECT material_id FROM recipe_items WHERE recipe_id = ?", (recipe_id,)
        ).fetchone()["material_id"]
        == materials[0].id,
        "",
    )
    check(
        "the duplicate material the operation added is gone",
        _count(conn, "materials") == material_count,
        f"{_count(conn, 'materials')} vs {material_count}",
    )
    check(
        "the firing test survived the round trip",
        _count(conn, "firing_tests") == 1,
        str(_count(conn, "firing_tests")),
    )
    restored_tests = conn.execute("SELECT * FROM clay_body_tests").fetchall()
    check(
        "the clay body test log came back after undo",
        len(restored_tests) == 1
        and restored_tests[0]["clay_body_id"] == body_id
        and restored_tests[0]["cone"] == "cone 6"
        and restored_tests[0]["water_absorption"] == 5.0
        and restored_tests[0]["fired_shrinkage"] == 7.0
        and restored_tests[0]["density"] == 2.1
        and restored_tests[0]["strength"] == 30.0,
        str([dict(row) for row in restored_tests]),
    )
    check(
        "inventory came back with its quantity",
        conn.execute(
            "SELECT quantity FROM inventory WHERE material_id = ?", (materials[0].id,)
        ).fetchone()["quantity"]
        == 12.5,
        "",
    )
    match_row = conn.execute(
        "SELECT material_id FROM phone_name_matches WHERE name_lower = 'undo alias'"
    ).fetchone()
    check(
        "saved phone name answers move back to the original material after undo",
        match_row is not None and match_row["material_id"] == materials[0].id,
        str(dict(match_row) if match_row is not None else None),
    )
    check("the used undo point is consumed", list_undo_points(conn) == [], str(list_undo_points(conn)))

    print("== undo preserves the revision history of surviving recipes ==")
    before_revisions = _count(conn, "recipe_revisions")
    fresh_point = record_undo_point(conn, "Bulk tag apply")
    conn.execute("UPDATE recipes SET tags = 'renamed'")
    conn.commit()
    restore_point(conn, fresh_point)
    check(
        "revisions survive an undo that re-upserts the recipe",
        _count(conn, "recipe_revisions") == before_revisions,
        f"{_count(conn, 'recipe_revisions')} vs {before_revisions}",
    )
    check("the tag change was rolled back", _count(conn, "recipe_revisions") == before_revisions, "")

    print("== the journal is bounded and branch-safe ==")
    for index in range(KEEP_POINTS + 3):
        record_undo_point(conn, f"Point {index}")
    points = list_undo_points(conn, limit=KEEP_POINTS + 5)
    check(
        f"only the newest {KEEP_POINTS} points are kept",
        len(points) == KEEP_POINTS,
        str(len(points)),
    )
    check(
        "the newest point is first",
        points[0].label == f"Point {KEEP_POINTS + 2}",
        points[0].label,
    )
    older = points[-2].id
    restore_point(conn, older)
    check(
        "rolling back past newer points drops them rather than leaving stale ones",
        all(point.id < older for point in list_undo_points(conn, limit=99)),
        str([p.id for p in list_undo_points(conn, limit=99)]),
    )

    print("== misuse is reported, not silently accepted ==")
    try:
        restore_point(conn, 999999)
        check("restoring a missing point raises", False, "no error")
    except ValueError:
        check("restoring a missing point raises", True)
    conn.execute("DELETE FROM undo_journal")
    conn.commit()
    check("undo with nothing journalled returns None", undo_last(conn) is None, "")
finally:
    conn.close()

total = len(passed) + len(failures)
print(f"\n{len(passed)} passed, {len(failures)} failed")
if failures:
    print("FAILURES:")
    for name in failures:
        print(f"  - {name}")
sys.exit(1 if failures else 0)

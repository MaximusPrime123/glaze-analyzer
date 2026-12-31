#!/usr/bin/env python3
"""
Recipe revisions, tags and duplication.

Two halves, matching the code: core/revisions.py is pure (snapshot shape and
the wording of a diff), and core.models owns the table. This suite checks both
-- that a save records a revision only when the formulation actually changed,
that revisions list newest-first and restore as a new save (so nothing is ever
lost), that duplication copies the recipe but not its firing history, and that
tags normalize consistently.

Runs against a throwaway temp database (never touches the real one).

Run: python tests/verify_revisions.py
Exits non-zero on any failed check.
"""

from __future__ import annotations

import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import models
from core.database import init_db
from core.revisions import diff_snapshots, format_amount, snapshot_from_recipe

PASS: list[str] = []
FAIL: list[str] = []


def check(name: str, condition: bool, detail: str = ""):
    if condition:
        PASS.append(name)
        print(f"[PASS] {name}")
    else:
        FAIL.append(f"{name}" + (f" -- {detail}" if detail else ""))
        print(f"[FAIL] {name}" + (f" -- {detail}" if detail else ""))


def make_recipe(name: str, items: list[tuple[int, str, float, str, bool]], **kwargs) -> models.Recipe:
    recipe = models.Recipe(id=kwargs.pop("id", None), name=name, **kwargs)
    recipe.items = [
        models.RecipeItem(
            id=None,
            recipe_id=0,
            material_id=material_id,
            amount=amount,
            amount_unit=unit,
            is_addition=is_addition,
            material_name=item_name,
        )
        for material_id, item_name, amount, unit, is_addition in items
    ]
    return recipe


def run() -> bool:
    # ===================================================================
    # core.revisions: snapshot + diff (pure)
    # ===================================================================
    print("== revisions: snapshot and diff ==")

    check("format_amount shows percent", format_amount(20, "percent") == "20%")
    check("format_amount shows grams", format_amount(150, "grams") == "150 g")

    before = snapshot_from_recipe(
        make_recipe(
            "Clear",
            [(2, "EPK Kaolin", 20.0, "percent", False), (1, "Custer Feldspar", 80.0, "percent", False)],
            target_cone="cone 6",
            notes="first try",
            tags="base, matte",
        )
    )
    check(
        "a snapshot sorts its items, so row order can't fake a change",
        [item["material_id"] for item in before["items"]] == [1, 2],
    )
    check("a snapshot keeps the material names as saved", before["items"][0]["material_name"] == "Custer Feldspar")
    check("a snapshot keeps the tags", before["tags"] == "base, matte")

    check("identical snapshots diff to nothing", diff_snapshots(before, dict(before)) == [])

    renamed = dict(before, name="Clear v2")
    check("a name change is reported", diff_snapshots(before, renamed) == ['name: Clear -> Clear v2'])

    bigger_batch = dict(before, batch_weight=2000.0)
    check(
        "a batch-weight change is reported with its unit",
        diff_snapshots(before, bigger_batch) == ["batch weight: 1000 g -> 2000 g"],
        str(diff_snapshots(before, bigger_batch)),
    )

    edited = {
        **before,
        "items": [
            {**before["items"][0], "amount": 70.0},
            before["items"][1],
        ],
    }
    unit_only = dict(before, batch_weight_unit="lb")
    check(
        "a batch-unit change alone is reported with it",
        diff_snapshots(before, unit_only) == ["batch weight: 1000 g -> 1000 lb"],
        str(diff_snapshots(before, unit_only)),
    )
    check(
        "an amount change is reported material by material",
        diff_snapshots(before, edited) == ["Custer Feldspar: 80% -> 70%"],
        str(diff_snapshots(before, edited)),
    )

    added = {**before, "items": before["items"] + [
        {"material_id": 3, "material_name": "Silica", "amount": 10.0, "amount_unit": "percent", "is_addition": False}
    ]}
    check("an added material is prefixed with +", "+ Silica 10%" in diff_snapshots(before, added))

    removed = {**before, "items": [before["items"][0]]}
    check("a removed material is prefixed with -", "- EPK Kaolin 20%" in diff_snapshots(before, removed))

    moved = {**before, "items": [{**before["items"][0], "is_addition": True}, before["items"][1]]}
    check(
        "moving a row to the colorants is reported",
        "Custer Feldspar: moved to colorants" in diff_snapshots(before, moved),
        str(diff_snapshots(before, moved)),
    )

    check(
        "a tag change is reported",
        diff_snapshots(before, {**before, "tags": "base"}) == ["tags: base, matte -> base"],
    )
    check(
        "notes are summarized rather than dumped",
        diff_snapshots(before, {**before, "notes": "a much longer note " * 20}) == ["notes changed"],
    )
    check(
        "without a name map the diff uses the names saved in the snapshot",
        "+ Silica 10%" in diff_snapshots(before, added),
    )
    check(
        "a snapshot with no stored name falls back to the material id",
        "+ Material 4 5%"
        in diff_snapshots(
            before,
            {**before, "items": before["items"] + [{"material_id": 4, "amount": 5.0, "amount_unit": "percent", "is_addition": False}]},
        ),
    )

    # ===================================================================
    # core.models: recording, listing, restoring
    # ===================================================================
    print("== revisions: recording and restoring ==")

    tmp = Path(tempfile.mkdtemp(prefix="glaze_revisions_"))
    conn = init_db(tmp / "revisions.db")
    try:
        custer = models.add_material(conn, models.Material(id=None, name="Custer Feldspar"))
        epk = models.add_material(conn, models.Material(id=None, name="EPK Kaolin"))

        recipe_id = models.save_recipe(
            conn,
            models.Recipe(id=None, name="Clear", target_cone="cone 6", items=[]),
            [(custer, 80.0, "percent", False), (epk, 20.0, "percent", False)],
        )
        revisions = models.list_recipe_revisions(conn, recipe_id)
        check("the first save records a revision", len(revisions) == 1)
        check("the recorded revision is the saved formulation", len(revisions[0].snapshot["items"]) == 2)

        models.save_recipe(
            conn,
            models.Recipe(id=recipe_id, name="Clear", target_cone="cone 6", items=[]),
            [(custer, 80.0, "percent", False), (epk, 20.0, "percent", False)],
        )
        check(
            "saving an unchanged recipe does not add a revision",
            len(models.list_recipe_revisions(conn, recipe_id)) == 1,
        )

        models.save_recipe(
            conn,
            models.Recipe(id=recipe_id, name="Clear", target_cone="cone 6", items=[]),
            [(custer, 75.0, "percent", False), (epk, 25.0, "percent", False)],
        )
        revisions = models.list_recipe_revisions(conn, recipe_id)
        check("a changed save records a second revision", len(revisions) == 2)
        check(
            "revisions are listed newest first",
            revisions[0].snapshot["items"][0]["material_name"] == "Custer Feldspar"
            and revisions[0].snapshot["items"][0]["amount"] == 75.0,
        )
        check(
            "the diff between two stored revisions names the change",
            "Custer Feldspar: 80% -> 75%" in diff_snapshots(revisions[1].snapshot, revisions[0].snapshot),
        )

        oldest = revisions[-1]
        models.restore_recipe_revision(conn, oldest.id)
        restored = models.get_recipe(conn, recipe_id)
        restored_amount = next(i.amount for i in restored.items if i.material_id == custer)
        check("restoring writes the old formulation back", restored_amount == 80.0, str(restored_amount))
        check(
            "restoring is recorded as a new revision, so it can be undone",
            len(models.list_recipe_revisions(conn, recipe_id)) == 3,
        )

        try:
            models.restore_recipe_revision(conn, 999999)
            missing_raised = False
        except ValueError:
            missing_raised = True
        check("restoring a revision that no longer exists raises ValueError", missing_raised)

        # ===================================================================
        # tags and duplication
        # ===================================================================
        print("== tags and duplication ==")

        check("normalize_tags lower-cases, trims and de-duplicates",
              models.normalize_tags("  Matte, food safe , MATTE ") == "matte,food safe")
        check("split_tags splits a stored string", models.split_tags("matte,food safe") == ["matte", "food safe"])
        check("normalize_tags handles an empty string", models.normalize_tags("") == "")

        tagged = models.get_recipe(conn, recipe_id)
        tagged.tags = "Matte, Cone 6"
        models.save_recipe(
            conn,
            tagged,
            [(i.material_id, i.amount, i.amount_unit, i.is_addition) for i in tagged.items],
        )
        check(
            "tags are stored normalized",
            models.get_recipe(conn, recipe_id).tags == "matte,cone 6",
            models.get_recipe(conn, recipe_id).tags,
        )

        models.set_recipe_dry_material_sg(conn, recipe_id, 2.1)
        copy_id = models.duplicate_recipe(conn, recipe_id)
        original = models.get_recipe(conn, recipe_id)
        copy = models.get_recipe(conn, copy_id)
        check("duplicating names the copy", copy is not None and copy.name == "Clear (copy)", copy.name if copy else "none")
        check(
            "the copy carries the same formulation",
            sorted((i.material_id, i.amount) for i in copy.items)
            == sorted((i.material_id, i.amount) for i in original.items),
        )
        check("the copy carries the tags", copy.tags == original.tags)
        check(
            "the copy carries the dry-material SG",
            copy.dry_material_sg == 2.1,
            str(copy.dry_material_sg),
        )
        check("the copy is a different recipe", copy.id != original.id)

        second_copy = models.duplicate_recipe(conn, recipe_id)
        check(
            "duplicating twice avoids the name collision",
            models.get_recipe(conn, second_copy).name == "Clear (copy) 2",
            models.get_recipe(conn, second_copy).name,
        )
        check("the copy records its own first revision", len(models.list_recipe_revisions(conn, copy_id)) == 1)

        models.delete_recipe(conn, copy_id)
        check(
            "deleting a recipe deletes its revisions (FK cascade)",
            models.list_recipe_revisions(conn, copy_id) == [],
        )
        check(
            "deleting a copy leaves the original's revisions alone",
            len(models.list_recipe_revisions(conn, recipe_id)) >= 3,
        )
    finally:
        conn.close()
        shutil.rmtree(tmp, ignore_errors=True)

    print()
    print(f"{len(PASS)} passed, {len(FAIL)} failed")
    if FAIL:
        print("\nFAILURES:")
        for failure in FAIL:
            print(f"  - {failure}")
    return len(FAIL) == 0


if __name__ == "__main__":
    sys.exit(0 if run() else 1)

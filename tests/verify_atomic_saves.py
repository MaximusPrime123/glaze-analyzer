"""
Atomicity regression suite for composite recipe writes.

save_recipe() (and add_recipe(), the create-only adapter over it) writes a
recipe row plus its items, with a mix of DELETE and upsert statements for
the item list. It used to commit once per row (each
add_recipe_item()/remove_recipe_item() call committed on its own), so a
failure partway through -- an invalid amount_unit, a material_id with no
matching material -- left the database holding a half-written recipe: a row
with some of its items, a rename without its new formulation, or a replaced
item list with the old rows deleted and the new ones missing.

These checks drive those failures deliberately and assert the recipe is
left exactly as it was, both on the writing connection and on a second,
independent connection (which only ever sees COMMITTED state -- the
writing connection would also hide an uncommitted-but-not-rolled-back row,
so it alone can't prove nothing was committed).

Run: python tests/verify_atomic_saves.py
"""

from __future__ import annotations

import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.database import get_connection
from core import models

PASS: list[str] = []
FAIL: list[str] = []


def check(name: str, condition: bool, detail: str = ""):
    if condition:
        PASS.append(name)
    else:
        FAIL.append(f"{name}" + (f" -- {detail}" if detail else ""))


def snapshot(conn: sqlite3.Connection, recipe_id: int) -> list[tuple]:
    """Every item row of a recipe as a comparable, order-independent list."""
    return sorted(
        (row["material_id"], row["amount"], row["amount_unit"], row["is_addition"])
        for row in conn.execute(
            "SELECT material_id, amount, amount_unit, is_addition "
            "FROM recipe_items WHERE recipe_id = ?",
            (recipe_id,),
        )
    )


def recipe_count(conn: sqlite3.Connection) -> int:
    return conn.execute("SELECT COUNT(*) AS c FROM recipes").fetchone()["c"]


def item_count(conn: sqlite3.Connection) -> int:
    return conn.execute("SELECT COUNT(*) AS c FROM recipe_items").fetchone()["c"]


def run() -> bool:
    tmpdir = Path(tempfile.mkdtemp(prefix="glaze_atomic_"))
    db_path = tmpdir / "atomic.db"
    conn = get_connection(db_path)
    # A second connection to the same file: reads only committed data, so it
    # is the honest witness for "did anything get written?".
    witness = get_connection(db_path)

    try:
        ids = {}
        for name in ("Custer Feldspar", "EPK Kaolin", "Silica", "Whiting", "Cobalt Oxide"):
            ids[name] = models.add_material(conn, models.Material(id=None, name=name))
        custer, epk, silica = ids["Custer Feldspar"], ids["EPK Kaolin"], ids["Silica"]
        whiting = ids["Whiting"]

        def item(material_id: int, amount: float, unit: str = "percent", addition: bool = False):
            return models.RecipeItem(
                id=None,
                recipe_id=0,
                material_id=material_id,
                amount=amount,
                amount_unit=unit,
                is_addition=addition,
            )

        # ===============================================================
        # Baseline: a good save still commits both the recipe and items
        # ===============================================================
        print("== baseline: add_recipe commits the whole recipe ==")

        base_recipe = models.Recipe(
            id=None,
            name="Atomic Baseline",
            target_cone="cone 6",
            notes="",
            items=[item(custer, 40.0), item(epk, 10.0), item(silica, 30.0)],
        )
        rid = models.add_recipe(conn, base_recipe)
        before = snapshot(conn, rid)

        check("add_recipe returns a recipe id", isinstance(rid, int) and rid > 0)
        check("add_recipe writes all 3 items", item_count(conn) == 3, f"got {item_count(conn)}")
        check("add_recipe commits (visible from a second connection)", snapshot(witness, rid) == before)

        other_rid = models.add_recipe(
            conn,
            models.Recipe(id=None, name="Untouched Bystander", items=[item(custer, 100.0)]),
        )
        other_before = snapshot(conn, other_rid)

        base_header = models.Recipe(
            id=rid, name="Atomic Baseline", target_cone="cone 6", notes=""
        )

        # ===============================================================
        # save_recipe: an invalid amount_unit on a later row
        # ===============================================================
        print("== save_recipe fails mid-list (bad amount_unit) ==")

        raised = None
        try:
            models.save_recipe(
                conn,
                base_header,
                [
                    (custer, 40.0, "percent", False),
                    (epk, 10.0, "percent", False),
                    (silica, 30.0, "grams", False),
                    (whiting, 20.0, "quarts", True),  # invalid unit, 4th row
                ],
            )
        except ValueError as exc:
            raised = exc

        check("a bad amount_unit raises ValueError", raised is not None)
        check(
            "failed save_recipe leaves the item list exactly as it was",
            snapshot(conn, rid) == before,
            f"before={before} after={snapshot(conn, rid)}",
        )
        check(
            "failed save_recipe committed nothing (second connection agrees)",
            snapshot(witness, rid) == before,
        )
        check("failed save_recipe added no rows", item_count(conn) == 4, f"got {item_count(conn)}")

        # ===============================================================
        # save_recipe: the deletes already ran when the upsert fails
        # ===============================================================
        print("== save_recipe fails after its DELETEs (bad material_id) ==")

        raised = None
        try:
            models.save_recipe(
                conn,
                base_header,
                [
                    (custer, 55.0, "percent", False),   # would UPDATE an existing row
                    (999999, 5.0, "percent", True),      # no such material -> FK failure
                ],
            )
        except sqlite3.IntegrityError as exc:
            raised = exc

        check("a nonexistent material_id raises IntegrityError", raised is not None)
        check(
            "rows the failed save would have deleted are still present",
            {row[0] for row in snapshot(conn, rid)} == {custer, epk, silica},
            f"got {snapshot(conn, rid)}",
        )
        check(
            "the amount it would have changed is rolled back too (Custer still 40%)",
            next(row[1] for row in snapshot(conn, rid) if row[0] == custer) == 40.0,
        )
        check("failed replace committed nothing (second connection agrees)", snapshot(witness, rid) == before)
        check("failed replace leaves other recipes untouched", snapshot(conn, other_rid) == other_before)

        # ===============================================================
        # add_recipe: a failure after the recipe row was inserted
        # ===============================================================
        print("== add_recipe fails partway through its items ==")

        recipes_before = recipe_count(conn)
        items_before = item_count(conn)

        raised = None
        try:
            models.add_recipe(
                conn,
                models.Recipe(
                    id=None,
                    name="Half-written recipe",
                    items=[item(custer, 50.0), item(epk, 50.0, unit="cups")],
                ),
            )
        except ValueError as exc:
            raised = exc

        check("add_recipe raises on a bad amount_unit", raised is not None)
        check(
            "failed add_recipe leaves no recipe row behind",
            recipe_count(conn) == recipes_before,
            f"{recipes_before} -> {recipe_count(conn)}",
        )
        check("failed add_recipe leaves no orphaned item rows", item_count(conn) == items_before)
        check(
            "the rolled-back recipe is not in list_recipes",
            all(r.name != "Half-written recipe" for r in models.list_recipes(conn)),
        )
        check(
            "failed add_recipe committed nothing (second connection agrees)",
            recipe_count(witness) == recipes_before and item_count(witness) == items_before,
        )

        raised = None
        try:
            models.add_recipe(
                conn,
                models.Recipe(
                    id=None,
                    name="Bad material recipe",
                    items=[item(custer, 50.0), item(999999, 50.0)],
                ),
            )
        except sqlite3.IntegrityError as exc:
            raised = exc

        check("add_recipe raises IntegrityError on a nonexistent material", raised is not None)
        check(
            "failed add_recipe (FK) leaves no recipe row behind",
            recipe_count(conn) == recipes_before,
            f"{recipes_before} -> {recipe_count(conn)}",
        )

        # ===============================================================
        # A good save after all those failures still works
        # ===============================================================
        print("== the connection still works after a rolled-back save ==")

        models.save_recipe(
            conn,
            base_header,
            [(custer, 50.0, "percent", False), (whiting, 25.0, "percent", True)],
        )
        after_good_save = snapshot(conn, rid)

        check(
            "a valid save_recipe after a failed one applies in full",
            after_good_save == sorted(
                [(custer, 50.0, "percent", 0), (whiting, 25.0, "percent", 1)]
            ),
            f"got {after_good_save}",
        )
        check("it dropped the items no longer present", item_count(conn) == 3, f"got {item_count(conn)}")
        check("the successful save is committed (second connection agrees)", snapshot(witness, rid) == after_good_save)

        # ===============================================================
        # The single-row public helpers still commit on their own
        # ===============================================================
        print("== single-row helpers still commit on their own ==")

        models.add_recipe_item(conn, rid, epk, 10.0)
        check(
            "add_recipe_item commits without an enclosing transaction",
            any(row[0] == epk for row in snapshot(witness, rid)),
        )
        models.remove_recipe_item(conn, rid, epk)
        check(
            "remove_recipe_item commits without an enclosing transaction",
            all(row[0] != epk for row in snapshot(witness, rid)),
        )

        empty_rid = models.add_recipe(conn, models.Recipe(id=None, name="No Items Yet", items=[]))
        check(
            "add_recipe with an empty item list still commits the recipe",
            any(r.id == empty_rid for r in models.list_recipes(witness)),
        )

        # ===============================================================
        # save_recipe: the recipe row AND its items in one transaction
        # ===============================================================
        print("== save_recipe writes the fields and the items atomically ==")

        state_before = snapshot(conn, rid)

        # A rename that would otherwise succeed, paired with an item list that
        # fails on its last row: the rename has to be rolled back with it.
        raised = None
        try:
            models.save_recipe(
                conn,
                models.Recipe(
                    id=rid, name="Renamed But Should Not Stick", target_cone="cone 10", notes=""
                ),
                [(custer, 60.0, "percent", False), (whiting, 5.0, "cups", True)],
            )
        except ValueError as exc:
            raised = exc

        check("save_recipe raises on a bad amount_unit", raised is not None)
        check(
            "a failed save_recipe does not leave the rename behind",
            models.get_recipe(conn, rid).name == "Atomic Baseline",
            f"got {models.get_recipe(conn, rid).name!r}",
        )
        check(
            "a failed save_recipe does not leave the new items behind",
            snapshot(conn, rid) == state_before,
            f"before={state_before} after={snapshot(conn, rid)}",
        )
        check(
            "the failed rename is not committed (second connection agrees)",
            models.get_recipe(witness, rid).name == "Atomic Baseline",
        )

        raised = None
        try:
            models.save_recipe(
                conn,
                models.Recipe(id=rid, name="Also Should Not Stick", target_cone="cone 6", notes=""),
                [(custer, 60.0, "percent", False), (999999, 5.0, "percent", True)],
            )
        except sqlite3.IntegrityError as exc:
            raised = exc

        check("save_recipe raises IntegrityError on a nonexistent material", raised is not None)
        check(
            "the rename is rolled back when a later item fails on the FK",
            models.get_recipe(witness, rid).name == "Atomic Baseline"
            and snapshot(witness, rid) == state_before,
            f"name={models.get_recipe(witness, rid).name!r} items={snapshot(witness, rid)}",
        )

        saved_rid = models.save_recipe(
            conn,
            models.Recipe(
                id=rid, name="Atomic Baseline (saved)", target_cone="cone 10", notes="both at once"
            ),
            [
                (custer, 45.0, "percent", False),
                (silica, 45.0, "percent", False),
                (whiting, 10.0, "percent", True),
            ],
        )
        saved = models.get_recipe(witness, rid)

        check("save_recipe returns the existing id for an update", saved_rid == rid)
        check(
            "save_recipe writes the recipe's own fields",
            saved.name == "Atomic Baseline (saved)" and saved.target_cone == "cone 10",
            f"got {saved.name!r}/{saved.target_cone!r}",
        )
        check(
            "save_recipe writes the item list in the same call",
            snapshot(witness, rid)
            == sorted(
                [
                    (custer, 45.0, "percent", 0),
                    (silica, 45.0, "percent", 0),
                    (whiting, 10.0, "percent", 1),
                ]
            ),
            f"got {snapshot(witness, rid)}",
        )

        recipes_before = recipe_count(conn)
        raised = None
        try:
            models.save_recipe(
                conn,
                models.Recipe(id=None, name="New Recipe That Fails", items=[]),
                [(custer, 50.0, "percent", False), (epk, 50.0, "quart", False)],
            )
        except ValueError as exc:
            raised = exc

        check("save_recipe raises when a brand-new recipe has a bad row", raised is not None)
        check("a failed save_recipe leaves no new recipe row", recipe_count(conn) == recipes_before)
        check(
            "...and nothing was committed (second connection agrees)",
            recipe_count(witness) == recipes_before,
        )

        created_id = models.save_recipe(
            conn,
            models.Recipe(id=None, name="Created Atomically", target_cone="cone 6", notes="", items=[]),
            [(custer, 70.0, "percent", False), (whiting, 30.0, "percent", False)],
        )
        created = models.get_recipe(witness, created_id)

        check(
            "save_recipe returns a fresh id for a new recipe",
            isinstance(created_id, int) and created_id not in (None, rid),
        )
        check(
            "new recipe and its items are committed together",
            created is not None and len(created.items) == 2 and created.name == "Created Atomically",
            f"got {created.items if created else None}",
        )

        # add_recipe is now a create-only adapter over save_recipe: it must
        # never update the recipe whose id it was handed.
        dup_id = models.add_recipe(
            conn,
            models.Recipe(id=created_id, name="Duplicate Insert", items=[item(custer, 10.0)]),
        )
        check(
            "add_recipe ignores a passed id and always inserts a new recipe",
            dup_id != created_id
            and models.get_recipe(witness, dup_id) is not None
            and models.get_recipe(witness, created_id).name == "Created Atomically",
            f"dup_id={dup_id} created_id={created_id}",
        )

        # ===============================================================
        # add_recipes: a batch is all-or-nothing
        # ===============================================================
        print("== add_recipes: the whole batch or none of it ==")

        recipes_before = recipe_count(conn)
        items_before = item_count(conn)

        raised = None
        try:
            models.add_recipes(
                conn,
                [
                    models.Recipe(id=None, name="Batch 1", items=[item(custer, 50.0)]),
                    models.Recipe(id=None, name="Batch 2", items=[item(custer, 50.0)]),
                    models.Recipe(id=None, name="Batch 3", items=[item(custer, 50.0, unit="cups")]),
                ],
            )
        except ValueError as exc:
            raised = exc

        check("a failing entry raises out of add_recipes", raised is not None)
        check(
            "no recipe from the failed batch is saved",
            recipe_count(conn) == recipes_before,
            f"{recipes_before} -> {recipe_count(conn)}",
        )
        check("no item row from the failed batch is saved", item_count(conn) == items_before)
        check(
            "the failed batch committed nothing (second connection agrees)",
            recipe_count(witness) == recipes_before and item_count(witness) == items_before,
        )
        check(
            "none of the batch names reached list_recipes",
            all(
                r.name not in ("Batch 1", "Batch 2", "Batch 3")
                for r in models.list_recipes(conn)
            ),
        )

        batch_ids = models.add_recipes(
            conn,
            [
                models.Recipe(
                    id=None, name="Batch A", items=[item(custer, 60.0), item(whiting, 40.0)]
                ),
                models.Recipe(id=None, name="Batch B", items=[item(silica, 100.0)]),
            ],
        )
        check(
            "add_recipes returns one id per recipe, in order",
            len(batch_ids) == 2 and batch_ids[0] != batch_ids[1],
            f"got {batch_ids}",
        )
        check(
            "the whole batch is committed with its items (second connection agrees)",
            [len(models.get_recipe(witness, i).items) for i in batch_ids] == [2, 1],
        )
        check(
            "batch names are the ones given",
            [models.get_recipe(witness, i).name for i in batch_ids] == ["Batch A", "Batch B"],
        )

        # ===============================================================
        # delete_recipe: a failed delete changes nothing
        # ===============================================================
        print("== delete_recipe: a failed delete changes nothing ==")

        conn.execute(
            "CREATE TRIGGER fail_recipe_delete BEFORE DELETE ON recipes "
            "BEGIN SELECT RAISE(ABORT, 'simulated delete failure'); END"
        )
        conn.commit()

        doomed = models.add_recipe(
            conn, models.Recipe(id=None, name="Doomed", items=[item(custer, 100.0)])
        )
        doomed_before = snapshot(conn, doomed)

        raised = None
        try:
            models.delete_recipe(conn, doomed)
        except sqlite3.IntegrityError as exc:
            raised = exc

        check("a failing delete raises sqlite3.IntegrityError", raised is not None)
        check(
            "the recipe survives a failed delete",
            models.get_recipe(witness, doomed) is not None,
        )
        check("its items survive too", snapshot(witness, doomed) == doomed_before)

        conn.execute("DROP TRIGGER fail_recipe_delete")
        conn.commit()
        models.delete_recipe(conn, doomed)
        check(
            "once the failure is gone the delete works",
            models.get_recipe(witness, doomed) is None,
        )
    finally:
        conn.close()
        witness.close()
        shutil.rmtree(tmpdir, ignore_errors=True)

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

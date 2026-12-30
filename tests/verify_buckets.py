"""
Buckets of mixed glaze: the record, the rules, and the tab that shows them.

Why this suite exists: a bucket is the only place the app keeps "what is in
the studio right now". Its numbers can be wrong in ways a form cannot see
(more left than was mixed, a specific gravity typed with the wrong digits),
and deleting a recipe must not leave a bucket pointing at nothing.

Run: python tests/verify_buckets.py
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", "C:/Windows/Fonts")

from core.buckets import (
    Bucket,
    add_bucket,
    bucket_choice_label,
    delete_bucket,
    latest_bucket,
    list_buckets_for_recipe,
    list_buckets,
    remaining_percent,
    update_bucket,
)
from core.database import SCHEMA_VERSION, get_connection
from core.export import bench_sheet_html, bucket_label_html
from core.models import Recipe, add_recipe, delete_recipe

from support import seeded_conn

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


def expect_error(name: str, action, message_part: str = "") -> None:
    """The action must raise ValueError, and say something useful."""
    try:
        action()
    except ValueError as exc:
        check(name, message_part.lower() in str(exc).lower(), str(exc))
    except Exception as exc:  # noqa: BLE001 - the type is the point
        check(name, False, f"{type(exc).__name__}: {exc}")
    else:
        check(name, False, "no error raised")


def run_core_checks() -> None:
    conn = seeded_conn("buckets")
    print("== schema ==")
    tables = {
        row["name"]
        for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
    }
    check("a fresh database has a buckets table", "buckets" in tables, str(sorted(tables)))
    check("the schema version covers buckets", SCHEMA_VERSION >= 6, str(SCHEMA_VERSION))

    recipe_id = add_recipe(
        conn, Recipe(id=None, name="Celadon Base", target_cone="cone 6", notes="")
    )
    other_id = add_recipe(
        conn, Recipe(id=None, name="Shino", target_cone="cone 10", notes="")
    )

    print("== add, list, update, delete ==")
    bucket = Bucket(
        recipe_id=recipe_id,
        mixed_on="2026-12-01",
        batch_grams=4000,
        specific_gravity=1.42,
        grams_left=1000,
        notes="blue bucket",
    )
    bucket_id = add_bucket(conn, bucket)
    check("a bucket gets an id", isinstance(bucket_id, int) and bucket_id > 0, str(bucket_id))

    buckets = list_buckets(conn)
    check("the bucket is listed", len(buckets) == 1, str(len(buckets)))
    saved = buckets[0]
    check(
        "every field comes back",
        (saved.recipe_id, saved.mixed_on, saved.batch_grams, saved.specific_gravity, saved.grams_left, saved.notes)
        == (recipe_id, "2026-12-01", 4000.0, 1.42, 1000.0, "blue bucket"),
        repr(saved),
    )

    saved.grams_left = 250
    saved.specific_gravity = 1.45
    update_bucket(conn, saved)
    again = list_buckets(conn)[0]
    check(
        "an update sticks",
        again.grams_left == 250.0 and again.specific_gravity == 1.45,
        f"{again.grams_left} g, {again.specific_gravity}",
    )

    print("== rules ==")
    expect_error(
        "a negative batch is refused",
        lambda: add_bucket(conn, Bucket(recipe_id=recipe_id, batch_grams=-1)),
        "batch",
    )
    expect_error(
        "a negative amount left is refused",
        lambda: add_bucket(conn, Bucket(recipe_id=recipe_id, grams_left=-5)),
        "below 0",
    )
    expect_error(
        "more left than was mixed is refused",
        lambda: add_bucket(conn, Bucket(recipe_id=recipe_id, batch_grams=1000, grams_left=1200)),
        "more left",
    )
    expect_error(
        "an impossible specific gravity is refused",
        lambda: add_bucket(conn, Bucket(recipe_id=recipe_id, specific_gravity=14.2)),
        "specific gravity",
    )
    expect_error(
        "a date that is not a date is refused",
        lambda: add_bucket(conn, Bucket(recipe_id=recipe_id, mixed_on="last tuesday")),
        "date",
    )
    check("a refused bucket is not saved", len(list_buckets(conn)) == 1, str(len(list_buckets(conn))))

    print("== derived numbers and text ==")
    check("a quarter left reads as 25%", remaining_percent(Bucket(batch_grams=4000, grams_left=1000)) == 25.0)
    check(
        "no percentage without both numbers",
        remaining_percent(Bucket(batch_grams=4000)) is None
        and remaining_percent(Bucket(batch_grams=0, grams_left=0)) is None,
    )

    print("== the printed pages read the record ==")
    add_bucket(
        conn,
        Bucket(recipe_id=other_id, mixed_on="2026-12-02", batch_grams=1000, grams_left=900),
    )
    newest = latest_bucket(conn, other_id)
    check(
        "the newest bucket is the one a label describes",
        newest is not None and newest.mixed_on == "2026-12-02",
        "None" if newest is None else newest.mixed_on,
    )
    check("a recipe with no bucket record has none", latest_bucket(conn, 99999) is None)

    label_recipe = Recipe(id=None, name="Celadon Base", target_cone="cone 6")
    record = Bucket(specific_gravity=1.42, grams_left=1000)
    sheet = bench_sheet_html(label_recipe, [], bucket=record)
    check(
        "the bench sheet prints the bucket's SG and amount left",
        "Bucket SG" in sheet and "1.42" in sheet and "Left in bucket" in sheet and "1,000 g" in sheet,
        "bucket rows missing",
    )
    check(
        "a bench sheet without a bucket record does not print the rows",
        "Bucket SG" not in bench_sheet_html(label_recipe, []),
    )
    check(
        "an unmeasured bucket leaves both rows off",
        "Bucket SG" not in bench_sheet_html(label_recipe, [], bucket=Bucket())
        and "Left in bucket" not in bench_sheet_html(label_recipe, [], bucket=Bucket()),
    )

    print("== choosing between buckets of one glaze ==")
    older = Bucket(
        recipe_id=other_id,
        mixed_on="2026-11-01",
        batch_grams=500,
        specific_gravity=1.38,
        grams_left=100,
    )
    add_bucket(conn, older)
    own = list_buckets_for_recipe(conn, other_id)
    check(
        "one glaze's buckets list newest first",
        [b.mixed_on for b in own] == ["2026-12-02", "2026-11-01"],
        str([b.mixed_on for b in own]),
    )
    check("another recipe's buckets are not mixed in", len(list_buckets_for_recipe(conn, recipe_id)) == 1)
    check("a recipe with no buckets lists none", list_buckets_for_recipe(conn, 99999) == [])
    choice = bucket_choice_label(older)
    check(
        "the picker line names the date, batch, SG and amount left",
        all(part in choice for part in ("mixed 2026-11-01", "500 g batch", "SG 1.38", "100 g left")),
        choice,
    )
    older_sheet = bench_sheet_html(label_recipe, [], bucket=older)
    check(
        "a bench sheet names the bucket it used and prints that bucket's numbers",
        "</td><td><b>mixed 2026-11-01 \u00b7 500 g batch</b>" in older_sheet
        and "1.38" in older_sheet
        and "100 g" in older_sheet,
        "bucket name or numbers missing",
    )

    label = bucket_label_html(
        label_recipe, [], mixed_on="2026-12-01", specific_gravity=1.42, grams_left=1000
    )
    check(
        "the label prints the bucket's SG and amount left",
        '<td class="k">SG</td><td><b>1.42' in label and '<td class="k">Left</td><td><b>1,000 g' in label,
        "label numbers missing",
    )
    check(
        "a label with no recorded numbers shows dashes",
        '<td class="k">SG</td><td><b>\u2014' in bucket_label_html(label_recipe, []),
    )

    print("== buckets follow their recipe ==")
    check(
        "every bucket is listed, newest mix first",
        [b.mixed_on for b in list_buckets(conn)] == ["2026-12-02", "2026-12-01", "2026-11-01"],
        str([b.mixed_on for b in list_buckets(conn)]),
    )
    delete_recipe(conn, other_id)
    remaining = list_buckets(conn)
    check(
        "deleting a recipe removes its buckets and keeps the others",
        len(remaining) == 1 and remaining[0].recipe_id == recipe_id,
        str([b.recipe_id for b in remaining]),
    )

    delete_bucket(conn, remaining[0].id)
    check("a bucket can be deleted", list_buckets(conn) == [])


def run_ui_checks() -> None:
    try:
        from PySide6.QtWidgets import QApplication

        from ui.bucket_dialog import BucketDialog
        from ui.buckets_screen import BucketsScreen
    except Exception as exc:  # pragma: no cover - Qt missing in a bare environment
        check("the bucket tab imports", False, str(exc))
        return

    app = QApplication.instance() or QApplication([])  # noqa: F841 - keeps Qt alive

    conn = seeded_conn("buckets_ui")
    recipe_id = add_recipe(
        conn, Recipe(id=None, name="Celadon Base", target_cone="cone 6", notes="")
    )
    add_bucket(
        conn,
        Bucket(recipe_id=recipe_id, mixed_on="2026-12-01", batch_grams=4000, specific_gravity=1.42, grams_left=1000),
    )

    print("== the Glaze Buckets tab ==")
    screen = BucketsScreen(conn)
    check("the tab lists the bucket", screen.table.rowCount() == 1, str(screen.table.rowCount()))
    check(
        "the row names the recipe and its numbers",
        screen.table.item(0, 0).text() == "Celadon Base"
        and screen.table.item(0, 4).text() == "4,000"
        and screen.table.item(0, 5).text() == "1.42"
        and screen.table.item(0, 6).text() == "1,000"
        and screen.table.item(0, 7).text() == "25%",
        str([screen.table.item(0, column).text() for column in range(9) if screen.table.item(0, column)]),
    )
    check("the count reads as one bucket", screen.count_label.text() == "1 bucket", screen.count_label.text())

    empty_conn = get_connection(Path(tempfile.mkdtemp(prefix="glaze_buckets_empty_")) / "empty.db")
    empty_screen = BucketsScreen(empty_conn)
    check(
        "without a saved recipe, a new bucket is not offered",
        not empty_screen.add_button.isEnabled() and bool(empty_screen.add_button.toolTip()),
        empty_screen.add_button.toolTip(),
    )

    print("== the bucket dialog ==")
    dialog = BucketDialog(conn)
    dialog.mixed_edit.setText("2026-12-09")
    dialog.batch_edit.setText("2,000")
    dialog.sg_edit.setText("1.4")
    dialog.left_edit.setText("")
    dialog._on_accept()
    saved = list_buckets(conn)
    check(
        "the dialog saves what was typed",
        dialog.saved_bucket is not None
        and any(b.mixed_on == "2026-12-09" and b.batch_grams == 2000.0 and b.specific_gravity == 1.4 for b in saved),
        str([(b.mixed_on, b.batch_grams, b.specific_gravity) for b in saved]),
    )
    check(
        "a blank amount left stays unrecorded",
        any(b.grams_left is None and b.mixed_on == "2026-12-09" for b in saved),
        str([(b.mixed_on, b.grams_left) for b in saved]),
    )

    dialog = BucketDialog(conn)
    dialog.batch_edit.setText("lots")
    dialog._on_accept()
    check(
        "words in a number field are refused on the form",
        dialog.saved_bucket is None and bool(dialog.error_label.text())
        and not dialog.error_label.isHidden(),
        dialog.error_label.text(),
    )

    screen.refresh()
    check("the tab follows a new bucket", screen.table.rowCount() == 2, str(screen.table.rowCount()))

    print("== top-up hint in the bucket dialog ==")
    measured = Bucket(
        recipe_id=recipe_id,
        mixed_on="2026-12-01",
        batch_grams=4000,
        specific_gravity=1.42,
        grams_left=1000,
    )
    hint_dialog = BucketDialog(conn, existing_bucket=measured)
    check(
        "a low measured SG says to add dry material to reach SG 1.45",
        hint_dialog.topup_label.isVisibleTo(hint_dialog)
        and "SG is too low: add about 50 g of dry material" in hint_dialog.topup_label.text()
        and "to the 1,000 g of slurry to reach SG 1.45" in hint_dialog.topup_label.text()
        and "average dry-material SG 2.5" in hint_dialog.topup_label.text()
        and "Confirm with a weighed sample" in hint_dialog.topup_label.text(),
        hint_dialog.topup_label.text(),
    )
    hint_dialog.sg_edit.setText("1.5")
    check(
        "a high measured SG says to add water, in grams and mL",
        hint_dialog.topup_label.isVisibleTo(hint_dialog)
        and "SG is too high: add about 74 g (74 mL) of water" in hint_dialog.topup_label.text()
        and "to the 1,000 g of slurry to reach SG 1.45" in hint_dialog.topup_label.text()
        and "Confirm with a weighed sample" in hint_dialog.topup_label.text(),
        hint_dialog.topup_label.text(),
    )
    hint_dialog.sg_edit.setText("1.45")
    check(
        "a bucket at the target SG needs no top-up",
        hint_dialog.topup_label.isVisibleTo(hint_dialog)
        and "no top-up needed" in hint_dialog.topup_label.text(),
        hint_dialog.topup_label.text(),
    )
    hint_dialog.sg_edit.setText("1.449")
    hint_dialog.left_edit.setText("100")
    check(
        "an SG so close that the top-up rounds to zero says no top-up needed",
        "no top-up needed" in hint_dialog.topup_label.text()
        and "0 g" not in hint_dialog.topup_label.text(),
        hint_dialog.topup_label.text(),
    )
    hint_dialog.sg_edit.setText("words")
    check(
        "a non-numeric SG hides the top-up hint",
        not hint_dialog.topup_label.isVisibleTo(hint_dialog),
        hint_dialog.topup_label.text(),
    )
    hint_dialog.sg_edit.setText("1.42")
    hint_dialog.left_edit.setText("")
    check(
        "without an amount left the top-up hint is hidden",
        not hint_dialog.topup_label.isVisibleTo(hint_dialog),
        hint_dialog.topup_label.text(),
    )
    hint_dialog.close()


def main() -> int:
    run_core_checks()
    run_ui_checks()
    print()
    for failure in failures:
        print(f"[FAIL] {failure}")
    print(f"{len(passed)} passed, {len(failures)} failed")
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())

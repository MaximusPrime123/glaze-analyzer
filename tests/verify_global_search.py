"""
Ctrl+K global search: core.search's ranking and grouping, and the dialog's
debounced live filtering and activation signals.

core/search.py is pure Python, so its ranking is checked directly; the dialog
is driven offscreen so the signal payloads the main window will rely on are
asserted rather than assumed. Nothing here touches the live database.

Run: python tests/verify_global_search.py
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QListWidgetItem

from core.database import get_connection
from core.models import (
    ClayBody,
    FiringTest,
    Material,
    Recipe,
    RecipeItem,
    add_clay_body,
    add_firing_test,
    add_material,
    add_recipe,
)
from core.search import (
    KIND_CLAY_BODY,
    KIND_FIRING,
    KIND_MATERIAL,
    KIND_RECIPE,
    KIND_TEST_RECORD,
    group_hits,
    search_all,
)
from core.test_records import TestRecord, add_record
from ui.global_search_dialog import HEADER_ROLE, HIT_ROLE, GlobalSearchDialog

PASS: list[str] = []
FAIL: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> None:
    if condition:
        PASS.append(name)
    else:
        FAIL.append(name + (f" -- {detail}" if detail else ""))


def labels(hits) -> list[str]:
    return [hit.label for hit in hits]


def build_library(conn) -> dict:
    """A small library with one distinctive row per search case."""
    epk = add_material(
        conn,
        Material(
            id=None,
            name="EPK Kaolin",
            aliases=["Edgar Plastic Kaolin"],
            category="clay",
            source_notes="From Digitalfire",
        ),
    )
    silica = add_material(conn, Material(id=None, name="Silica", category="silica"))
    tie = add_material(conn, Material(id=None, name="TieTest", category="other"))
    add_material(conn, Material(id=None, name="Alumina", category="alumina"))

    clear = add_recipe(
        conn,
        Recipe(
            id=None,
            name="Cone 6 Clear",
            target_cone="cone 6",
            tags="glossy, base",
            notes="crazed on B-Mix 5",
            items=[
                RecipeItem(id=None, recipe_id=0, material_id=epk, amount=20.0),
                RecipeItem(id=None, recipe_id=0, material_id=silica, amount=30.0),
            ],
        ),
    )
    blue = add_recipe(
        conn,
        Recipe(id=None, name="Clear Blue", target_cone="cone 6", tags="cobalt", notes=""),
    )
    add_recipe(conn, Recipe(id=None, name="TieTest", target_cone=None, notes=""))
    long_recipe = add_recipe(
        conn,
        Recipe(id=None, name="Long Notes", target_cone=None, notes=("x" * 200) + " needletest"),
    )
    top = add_recipe(conn, Recipe(id=None, name="Iron Tenmoku", target_cone="cone 6"))

    firing = add_firing_test(
        conn,
        FiringTest(
            id=None,
            recipe_id=clear,
            date_fired="2026-02-01",
            cone_fired="6",
            atmosphere="Reduction",
            surface_result="Glossy",
            defects=["Pinholing"],
            notes="held 20 min",
            photo_paths=[],
            top_recipe_id=top,
        ),
    )
    body = add_clay_body(
        conn, ClayBody(id=None, name="B-Mix 5", cone_range="cone 5-6", notes="porcelain-ish")
    )
    test_record = add_record(
        conn,
        TestRecord(
            id=None,
            recipe_id=clear,
            test_type="leach_acid",
            date_tested="2026-02-05",
            result="pass",
            method="citric acid soak",
            notes="no colour lift",
            firing_test_id=firing,
        ),
    )
    return {
        "epk": epk,
        "silica": silica,
        "tie": tie,
        "clear": clear,
        "blue": blue,
        "long": long_recipe,
        "firing": firing,
        "test_record": test_record,
        "body": body,
    }


def test_core(conn, ids: dict) -> None:
    print("== core.search: queries and ranking ==")

    check("an empty query returns nothing", search_all(conn, "") == [])
    check("a whitespace query returns nothing", search_all(conn, "   ") == [])
    check("a query with no matches returns nothing", search_all(conn, "zzzznothing") == [])

    hits = search_all(conn, "ePk")
    check(
        "searching is case-insensitive",
        any(hit.kind == KIND_MATERIAL and hit.id == ids["epk"] for hit in hits),
        labels(hits),
    )
    check(
        "a material is found by its name",
        labels(search_all(conn, "Kaolin")) == ["EPK Kaolin"],
        labels(search_all(conn, "Kaolin")),
    )
    check(
        "a material is found by an alias",
        labels(search_all(conn, "Edgar")) == ["EPK Kaolin"],
        labels(search_all(conn, "Edgar")),
    )
    check(
        "a material is found by its source notes",
        labels(search_all(conn, "Digitalfire")) == ["EPK Kaolin"],
        labels(search_all(conn, "Digitalfire")),
    )
    check(
        "a recipe is found by a tag",
        any(hit.kind == KIND_RECIPE and hit.id == ids["blue"] for hit in search_all(conn, "cobalt")),
    )
    check(
        "a recipe is found by its notes",
        any(hit.kind == KIND_RECIPE and hit.id == ids["clear"] for hit in search_all(conn, "B-Mix")),
    )

    ordered = search_all(conn, "Clear")
    check(
        "a prefix match outranks a substring match",
        [hit.label for hit in ordered][:2] == ["Clear Blue", "Cone 6 Clear"],
        labels(ordered),
    )
    check("the prefix match carries a higher score", ordered[0].score > ordered[1].score)

    exact = search_all(conn, "Silica")
    check(
        "an exact name match ranks first",
        exact and exact[0].label == "Silica" and exact[0].kind == KIND_MATERIAL,
        labels(exact),
    )
    check("an exact match scores 3", exact[0].score == 3, str(exact[0].score))

    tied = search_all(conn, "TieTest")
    check(
        "an equally-scored tie is broken with recipes before materials",
        [hit.kind for hit in tied][:2] == [KIND_RECIPE, KIND_MATERIAL],
        [hit.kind for hit in tied],
    )

    check("limit caps the number of hits", len(search_all(conn, "e", limit=2)) == 2)
    check("limit=0 returns nothing", search_all(conn, "e", limit=0) == [])

    snipped = search_all(conn, "needletest")
    check(
        "a long note is shown as a one-line snippet with an ellipsis",
        snipped and snipped[0].detail.endswith("\u2026") and "\n" not in snipped[0].detail,
        snipped[0].detail if snipped else "no hit",
    )
    check("the snippet is not the whole 200-character note", snipped and len(snipped[0].detail) < 140)

    print("== core.search: firing tests and clay bodies ==")

    firing_hits = search_all(conn, "Pinholing")
    check(
        "a firing test is found by a defect tag",
        len(firing_hits) == 1 and firing_hits[0].kind == KIND_FIRING,
        labels(firing_hits),
    )
    check(
        "the firing hit identifies the firing test",
        firing_hits and firing_hits[0].id == ids["firing"],
    )
    check(
        "the firing hit carries the owning recipe id",
        firing_hits and firing_hits[0].extra_id == ids["clear"],
        str(firing_hits[0].extra_id) if firing_hits else "no hit",
    )
    check(
        "the firing hit is labelled with its recipe and date",
        firing_hits and "Cone 6 Clear" in firing_hits[0].label and "2026-02-01" in firing_hits[0].label,
        firing_hits[0].label if firing_hits else "no hit",
    )
    check(
        "a firing test is found by its atmosphere",
        any(hit.kind == KIND_FIRING for hit in search_all(conn, "reduction")),
    )
    check(
        "a firing test is found by its notes",
        any(hit.kind == KIND_FIRING for hit in search_all(conn, "held 20")),
    )
    check(
        "typing a recipe name also surfaces its firing",
        [hit.kind for hit in search_all(conn, "Cone 6 Clear")][:2] == [KIND_RECIPE, KIND_FIRING],
        [hit.kind for hit in search_all(conn, "Cone 6 Clear")],
    )
    top_hits = search_all(conn, "Iron Tenmoku")
    check(
        "a top glaze name surfaces the firing that used it as a layer",
        [hit.kind for hit in top_hits][:2] == [KIND_RECIPE, KIND_FIRING]
        and top_hits[1].id == ids["firing"]
        and top_hits[1].extra_id == ids["clear"],
        [(hit.kind, hit.label) for hit in top_hits],
    )
    check(
        "the layered firing's detail names the top glaze",
        len(top_hits) > 1 and "over Iron Tenmoku" in top_hits[1].detail,
        top_hits[1].detail if len(top_hits) > 1 else "no firing hit",
    )

    body_hits = search_all(conn, "B-Mix 5")
    check(
        "a clay body is found by name",
        any(hit.kind == KIND_CLAY_BODY and hit.id == ids["body"] for hit in body_hits),
        labels(body_hits),
    )
    check(
        "a clay body's cone range is part of its detail",
        next((hit.detail for hit in body_hits if hit.kind == KIND_CLAY_BODY), "").startswith("cone 5-6"),
    )

    print("== core.search: physical test records ==")

    test_hits = search_all(conn, "citric")
    check(
        "a physical test is found by its method",
        len(test_hits) == 1 and test_hits[0].kind == KIND_TEST_RECORD,
        labels(test_hits),
    )
    check(
        "the test hit identifies the record and its recipe",
        test_hits and test_hits[0].id == ids["test_record"]
        and test_hits[0].extra_id == ids["clear"],
        str(test_hits[0]) if test_hits else "no hit",
    )
    check(
        "the test hit is labelled with its recipe and test type",
        test_hits and "Cone 6 Clear" in test_hits[0].label and "Acid leaching" in test_hits[0].label,
        test_hits[0].label if test_hits else "no hit",
    )
    check(
        "the test hit detail carries the date and result",
        test_hits and "2026-02-05" in test_hits[0].detail and "Pass" in test_hits[0].detail,
        test_hits[0].detail if test_hits else "no hit",
    )
    check(
        "a physical test is found by its notes",
        any(hit.kind == KIND_TEST_RECORD and hit.id == ids["test_record"] for hit in search_all(conn, "colour lift")),
    )
    check(
        "a physical test is found by its test type",
        any(hit.kind == KIND_TEST_RECORD for hit in search_all(conn, "Acid leaching")),
    )
    check(
        "typing a recipe name also surfaces its physical test",
        any(hit.kind == KIND_TEST_RECORD for hit in search_all(conn, "Cone 6 Clear")),
    )
    check(
        "test records are grouped as their own section",
        [kind for kind, _section in group_hits(test_hits)] == [KIND_TEST_RECORD],
        [kind for kind, _section in group_hits(test_hits)],
    )

    grouped = group_hits(search_all(conn, "B-Mix 5"))
    check(
        "grouping keeps sections in the documented order",
        [kind for kind, _section in grouped] == [KIND_RECIPE, KIND_CLAY_BODY],
        [kind for kind, _section in grouped],
    )
    check(
        "a section holds only its own kind",
        all(all(hit.kind == kind for hit in section) for kind, section in grouped),
    )


def dialog_checks(conn, ids: dict) -> None:
    print("== dialog: live search, grouping and activation ==")

    dialog = GlobalSearchDialog(conn)
    check("the dialog opens with a search box and no results", dialog.results() == [])
    check("the opening hint says what is searched", "recipes" in dialog.hint_label.text().lower())
    check("the placeholder list is not selectable", dialog.results_list.isEnabled() is False)

    dialog.search_edit.setText("Pinholing")
    check(
        "nothing is searched until the debounce elapses",
        dialog.results() == [],
        str(dialog.results()),
    )
    QTest.qWait(400)
    check(
        "the debounced search runs and finds the firing",
        len(dialog.results()) == 1 and dialog.results()[0].kind == KIND_FIRING,
        str(dialog.results()),
    )
    check("a real search enables the list", dialog.results_list.isEnabled() is True)
    check(
        "the list starts with a section heading",
        dialog.results_list.count() >= 2
        and dialog.results_list.item(0).data(HEADER_ROLE) is True,
        f"count={dialog.results_list.count()}",
    )
    check(
        "section headings cannot be selected",
        dialog.results_list.item(0).flags() == Qt.ItemFlag.NoItemFlags,
    )
    check(
        "the first result row is highlighted",
        isinstance(dialog.results_list.currentItem().data(HIT_ROLE), object)
        and dialog.results_list.currentItem().data(HIT_ROLE) is not None,
    )
    check(
        "a result's tooltip carries its detail",
        any(
            dialog.results_list.item(row).data(HIT_ROLE) is not None
            and bool(dialog.results_list.item(row).toolTip())
            for row in range(dialog.results_list.count())
        ),
    )

    fired: list[tuple[int, int]] = []
    dialog.firingSelected.connect(lambda fid, rid: fired.append((fid, rid)))
    check("activation succeeds on a highlighted result", dialog.activate_current() is True)
    check(
        "activating a firing emits its id and recipe id",
        fired == [(ids["firing"], ids["clear"])],
        str(fired),
    )
    check("the dialog closes after opening a result", dialog.result() == QDialog.DialogCode.Accepted)
    dialog.close()

    recipe_dialog = GlobalSearchDialog(conn)
    opened: list[int] = []
    recipe_dialog.recipeOpenRequested.connect(opened.append)
    recipe_dialog.search_edit.setText("Clear")
    QTest.qWait(400)
    check(
        "two recipes match 'Clear', prefix first",
        [hit.label for hit in recipe_dialog.results()][:2] == ["Clear Blue", "Cone 6 Clear"],
        labels(recipe_dialog.results()),
    )
    recipe_dialog.activate_current()
    check(
        "activating a recipe emits the top hit's recipe id",
        opened == [ids["blue"]],
        str(opened),
    )
    recipe_dialog.close()

    record_dialog = GlobalSearchDialog(conn)
    selected_record: list[tuple[int, int]] = []
    record_dialog.testRecordSelected.connect(
        lambda record_id, recipe_id: selected_record.append((record_id, recipe_id))
    )
    record_dialog.search_edit.setText("citric")
    QTest.qWait(400)
    check(
        "the dialog finds a physical test",
        [hit.kind for hit in record_dialog.results()] == [KIND_TEST_RECORD],
        [hit.kind for hit in record_dialog.results()],
    )
    check("activating a physical test succeeds", record_dialog.activate_current() is True)
    check(
        "activating a physical test emits its id and recipe id",
        selected_record == [(ids["test_record"], ids["clear"])],
        str(selected_record),
    )
    record_dialog.close()

    material_dialog = GlobalSearchDialog(conn)
    selected: list[int] = []
    material_dialog.materialSelected.connect(selected.append)
    material_dialog.search_edit.setText("Silica")
    QTest.qWait(400)
    material_dialog.activate_current()
    check("activating a material emits its id", selected == [ids["silica"]], str(selected))
    material_dialog.close()

    body_dialog = GlobalSearchDialog(conn)
    body_dialog.search_edit.setText("porcelain-ish")
    QTest.qWait(400)
    check(
        "a clay body can be found by its notes",
        [hit.kind for hit in body_dialog.results()] == [KIND_CLAY_BODY],
        [hit.kind for hit in body_dialog.results()],
    )
    body_events: list[int] = []
    body_dialog.recipeOpenRequested.connect(body_events.append)
    body_dialog.materialSelected.connect(body_events.append)
    check(
        "activating a clay body does not pretend to open a screen",
        body_dialog.activate_current() is False and body_events == [],
    )
    check(
        "the dialog stays open when nothing can be opened",
        body_dialog.result() != QDialog.DialogCode.Accepted,
    )
    body_dialog.close()

    empty_dialog = GlobalSearchDialog(conn)
    empty_dialog.search_edit.setText("zzzznothing")
    QTest.qWait(400)
    check("a no-match query shows no results", empty_dialog.results() == [])
    check(
        "a no-match query says so",
        any(
            "No matches" in empty_dialog.results_list.item(row).text()
            for row in range(empty_dialog.results_list.count())
        ),
    )
    check(
        "a no-match query leaves nothing to activate",
        empty_dialog.activate_current() is False,
    )
    empty_dialog.search_edit.setText("")
    QTest.qWait(400)
    check("clearing the box clears the results", empty_dialog.results() == [])
    empty_dialog.close()

    print("== dialog: keyboard navigation skips headings ==")

    keyboard_dialog = GlobalSearchDialog(conn)
    keyboard_dialog.search_edit.setText("TieTest")
    QTest.qWait(400)
    rows = keyboard_dialog.results_list
    check("the tie query shows both a recipe and a material", len(keyboard_dialog.results()) == 2)
    # currentRow starts on the first result; stepping down must not land on the
    # second section's heading, and stepping back up must not land on the first.
    keyboard_dialog._step(1)
    check(
        "stepping down lands on a result, never a heading",
        rows.currentItem().data(HIT_ROLE) is not None,
    )
    keyboard_dialog._step(-1)
    check(
        "stepping up lands on a result, never a heading",
        rows.currentItem().data(HIT_ROLE) is not None,
    )
    keyboard_dialog.close()


def main() -> int:
    tmpdir = Path(tempfile.mkdtemp(prefix="glaze_global_search_"))
    conn = get_connection(tmpdir / "search.db")
    _app = QApplication.instance() or QApplication([])
    try:
        ids = build_library(conn)
        test_core(conn, ids)
        dialog_checks(conn, ids)
    finally:
        conn.close()
        shutil.rmtree(tmpdir, ignore_errors=True)

    print()
    for failure in FAIL:
        print(f"[FAIL] {failure}")
    print(f"{len(PASS)} passed, {len(FAIL)} failed")
    return 0 if not FAIL else 1


if __name__ == "__main__":
    sys.exit(main())

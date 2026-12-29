"""
Undo/redo and crash-safe drafts for the recipe editor.

Two layers are verified separately: ui.editor_history's stack and draft file
format are plain Python and tested directly (including the awkward cases --
coalescing, the redo branch being discarded, the bound, a malformed draft), and
the real RecipeEditor is driven offscreen for the behaviour the user actually
sees: Ctrl+Z after adding a row / changing an amount / picking a different
material / switching units, undo still working after a save, and drafts
appearing while editing then disappearing once the work is saved.

No display needed: QT_QPA_PLATFORM is forced to "offscreen" before PySide6 is
imported, and every editor is created against a throwaway seeded database.

Run: python tests/verify_editor_history.py
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from PySide6.QtWidgets import QApplication

from core.models import Recipe
from support import seeded_conn
from ui.editor_history import (
    DRAFT_VERSION,
    EditorHistory,
    clear_draft,
    draft_payload,
    read_draft,
    write_draft,
)
from ui.materials_cache import MaterialsCache
from ui.recipe_editor import RecipeEditor

PASS: list[str] = []
FAIL: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> None:
    if condition:
        PASS.append(name)
    else:
        FAIL.append(f"{name}" + (f" -- {detail}" if detail else ""))


# =======================================================================
# The pure stack
# =======================================================================

def check_history_stack() -> None:
    print("\n== editor history stack ==")

    history = EditorHistory(limit=5)
    check("an empty stack cannot undo or redo", not history.can_undo and not history.can_redo)
    check("pushing the first state makes it current", history.push({"n": 1}) and history.current == {"n": 1})
    check("pushing an identical state is a no-op", history.push({"n": 1}) is False and history.depth == 1)
    check("pushing a new state grows the stack", history.push({"n": 2}) and history.depth == 2)
    check("undo returns the previous state", history.undo() == {"n": 1} and history.current == {"n": 1})
    check("redo returns the newer state", history.redo() == {"n": 2})
    check("undo at the oldest state returns None", history.undo() == {"n": 1} and history.undo() is None)

    history.push({"n": 9})
    check("a new edit after undo discards the redo branch", not history.can_redo and history.depth == 2)

    history.reset({"n": 0})
    check("reset restarts from a single baseline", history.depth == 1 and not history.can_undo and not history.can_redo)

    bounded = EditorHistory(limit=3)
    for i in range(6):
        bounded.push({"n": i})
    check("the stack is bounded to its limit", bounded.depth == 3, f"depth={bounded.depth}")
    check(
        "the bound drops the oldest states, keeps the newest",
        bounded.current == {"n": 5} and bounded.undo() == {"n": 4},
    )


# =======================================================================
# Draft files
# =======================================================================

def check_draft_files(tmpdir: Path) -> None:
    print("\n== draft files ==")
    path = tmpdir / "draft.json"
    payload = draft_payload({"name": "Cone 6 Clear"}, 12, "2026-01-02T03:04:05")

    check("a missing draft reads as None", read_draft(path) is None)

    write_draft(path, payload)
    loaded = read_draft(path)
    check("a written draft reads back", loaded is not None and loaded["state"] == {"name": "Cone 6 Clear"})
    check("the draft records its recipe id", loaded is not None and loaded["recipe_id"] == 12)
    check("no .part file is left behind", not Path(str(path) + ".part").exists())

    # Overwriting the same path must replace it atomically, not append.
    write_draft(path, draft_payload({"name": "Second"}, None, "2026-01-02T03:05:00"))
    reloaded = read_draft(path)
    check("a second write replaces the first", reloaded is not None and reloaded["state"]["name"] == "Second")

    path.write_text("{ not json", encoding="utf-8")
    check("a malformed draft reads as None instead of raising", read_draft(path) is None)

    path.write_text(json.dumps({"version": DRAFT_VERSION + 1, "state": {}}), encoding="utf-8")
    check("a draft from a newer format is ignored", read_draft(path) is None)

    path.write_text(json.dumps({"version": DRAFT_VERSION, "state": "nope"}), encoding="utf-8")
    check("a draft without a state dict is ignored", read_draft(path) is None)

    write_draft(path, payload)
    clear_draft(path)
    check("clearing a draft removes the file", not path.exists() and read_draft(path) is None)
    clear_draft(path)
    check("clearing a missing draft is a no-op", True)


# =======================================================================
# The real editor
# =======================================================================

def make_editor(cache: MaterialsCache) -> RecipeEditor:
    return RecipeEditor(cache)


def first_field(editor: RecipeEditor):
    """The material field in the first base row.

    Re-fetch this after every undo/redo: restoring a snapshot rebuilds both
    tables, so a widget reference taken before the undo belongs to a deleted
    row (exactly as it would in the app, where nothing else holds one).
    """
    return editor.base_table.cellWidget(0, RecipeEditor.COL_MATERIAL)


def first_spin(editor: RecipeEditor):
    return editor.base_table.cellWidget(0, RecipeEditor.COL_AMOUNT)


def check_editor_undo(cache: MaterialsCache) -> None:
    print("\n== editor undo / redo ==")
    materials = cache.as_dict()
    custer = next(m for m in materials.values() if m.name == "Custer Feldspar")
    silica = next(m for m in materials.values() if m.name == "Silica")

    editor = make_editor(cache)
    check("a fresh editor starts with one history state", editor.history_depth() == 1)
    check("nothing to undo on a fresh editor", not editor.can_undo())

    # -- adding a row ----------------------------------------------------
    editor.add_row(editor.base_table)
    editor.flush_history()
    check("adding a row is one undo step", editor.base_table.rowCount() == 2 and editor.history_depth() == 2)
    editor.undo()
    check("undo removes the added row", editor.base_table.rowCount() == 1)
    check("undo makes redo available", editor.can_redo())
    editor.redo()
    check("redo puts the row back", editor.base_table.rowCount() == 2)

    # Start from a known single row for the remaining checks.
    editor.base_table.setRowCount(0)
    editor.add_row(editor.base_table)
    editor._reset_history()

    # -- picking a material ----------------------------------------------
    first_field(editor).select_material(custer)
    editor.flush_history()
    first_field(editor).select_material(silica)
    editor.flush_history()
    check("the field now shows the second material", first_field(editor).current_material_id() == silica.id)
    editor.undo()
    check("undo restores the previous material", first_field(editor).current_material_id() == custer.id)
    editor.redo()
    check("redo restores the newer material", first_field(editor).current_material_id() == silica.id)

    # -- editing an amount -----------------------------------------------
    first_spin(editor).setValue(25.0)
    editor.flush_history()
    first_spin(editor).setValue(40.0)
    editor.flush_history()
    editor.undo()
    check("undo restores the previous amount", abs(first_spin(editor).value() - 25.0) < 1e-6, f"value={first_spin(editor).value()}")
    editor.redo()
    check("redo restores the newer amount", abs(first_spin(editor).value() - 40.0) < 1e-6)

    # -- switching the amount unit ---------------------------------------
    editor.flush_history()
    editor.unit_combo.setCurrentIndex(1)  # Grams
    editor.flush_history()
    check("the unit switched to grams", editor.amount_unit == "grams")
    editor.undo()
    check("undo restores the previous unit", editor.amount_unit == "percent")
    editor.redo()
    check("redo restores the grams unit", editor.amount_unit == "grams")
    editor.undo()

    # -- typing is coalesced into one step -------------------------------
    # Restart from the current state so the depth check cannot be confused by
    # redoing a state that was already in the stack.
    editor._reset_history()
    depth_before = editor.history_depth()
    editor.name_edit.setText("A")
    editor.name_edit.setText("AB")
    editor.name_edit.setText("ABC")
    editor.flush_history()
    check(
        "typing a word is one undo step",
        editor.history_depth() == depth_before + 1,
        f"before={depth_before} after={editor.history_depth()}",
    )

    # -- unresolved typed text is restored too ----------------------------
    editor.name_edit.clear()
    editor.flush_history()
    current = first_field(editor)
    current.line_edit.setText("Not A Real Material")
    current.refresh_status()
    editor.flush_history()
    check("typed unknown text is in the row", first_field(editor).current_text() == "Not A Real Material")
    editor.undo()
    check("undo restores the material the row had before the typing", first_field(editor).current_material_id() == silica.id)

    # -- save keeps the history ------------------------------------------
    first_spin(editor).setValue(12.0)
    editor.flush_history()
    editor.mark_clean()
    first_spin(editor).setValue(30.0)
    editor.flush_history()
    editor.mark_clean()  # the save
    check("saving does not count as modified", not editor.is_modified())
    check("saving leaves earlier edits undoable", editor.can_undo())
    editor.undo()
    check("undo after save goes back to the pre-save amount", abs(first_spin(editor).value() - 12.0) < 1e-6)
    check("undo after save reads as modified again", editor.is_modified())

    # -- a new edit clears redo ------------------------------------------
    check("the undone state is redoable", editor.can_redo())
    first_spin(editor).setValue(44.0)
    editor.flush_history()
    check("a new edit after undo clears redo", not editor.can_redo())

    # -- undoing back to the saved state reads clean ----------------------
    editor.mark_clean()
    first_spin(editor).setValue(55.0)
    editor.flush_history()
    check("the edit is a modification", editor.is_modified())
    editor.undo()
    check("undoing back to the saved state reads unmodified", not editor.is_modified())

    # -- history restarts on load / clear ---------------------------------
    editor.load_recipe(Recipe(id=7, name="Loaded", amount_unit="percent", batch_weight=1000.0, items=[]))
    check("loading a recipe restarts the history", editor.history_depth() == 1 and not editor.can_undo())
    editor.add_row(editor.base_table)
    editor.flush_history()
    editor.clear()
    check("clearing restarts the history", editor.history_depth() == 1 and not editor.can_undo())

    editor.mark_clean()


def check_missing_analysis_warning(cache: MaterialsCache) -> None:
    print("\n== a material with no oxide analysis ==")
    from core.models import Material, add_material

    new_id = add_material(
        cache.conn,
        Material(id=None, name="Raw Clay No Analysis", oxide_analysis={}),
    )
    cache.refresh()
    no_analysis = cache.as_dict()[new_id]
    silica = next(m for m in cache.as_dict().values() if m.name == "Silica")

    editor = make_editor(cache)
    check(
        "a fresh editor hides the missing-analysis warning",
        editor.analysis_warning_label.isHidden(),
        editor.analysis_warning_label.text(),
    )
    field = first_field(editor)
    field.select_material(no_analysis)
    first_spin(editor).setValue(25.0)
    check(
        "using a material with no oxide analysis shows a warning that names it",
        not editor.analysis_warning_label.isHidden()
        and "Raw Clay No Analysis" in editor.analysis_warning_label.text()
        and "incomplete" in editor.analysis_warning_label.text(),
        editor.analysis_warning_label.text(),
    )
    field = first_field(editor)
    field.select_material(silica)
    check(
        "switching to a material with an analysis hides the warning",
        editor.analysis_warning_label.isHidden(),
        editor.analysis_warning_label.text(),
    )

    first_field(editor).select_material(no_analysis)
    second_id = add_material(
        cache.conn,
        Material(id=None, name="Second Raw Clay No Analysis", oxide_analysis={}),
    )
    cache.refresh()
    editor.add_row(editor.base_table)
    editor.base_table.cellWidget(1, editor.COL_MATERIAL).select_material(cache.by_id(second_id))
    editor.base_table.cellWidget(1, editor.COL_AMOUNT).setValue(10.0)
    check(
        "the warning returns and names both unanalysed materials",
        not editor.analysis_warning_label.isHidden()
        and "Raw Clay No Analysis" in editor.analysis_warning_label.text()
        and "Second Raw Clay No Analysis" in editor.analysis_warning_label.text(),
        editor.analysis_warning_label.text(),
    )
    bar = editor.analysis_fix_bar
    check(
        "the warning has one named button for each unanalysed material",
        not bar.isHidden()
        and len(bar.buttons) == 2
        and bar.buttons[0].accessibleName() == "Add oxide analysis for Raw Clay No Analysis"
        and bar.buttons[1].accessibleName()
        == "Add oxide analysis for Second Raw Clay No Analysis",
        str([b.accessibleName() for b in bar.buttons]),
    )

    from dataclasses import replace
    from core.models import update_material
    import ui.missing_analysis_bar as bar_module

    opened: list[int] = []
    original_dialog = bar_module.AddMaterialDialog

    class FakeEditDialog:
        def __init__(self, cache_arg, existing_material=None, parent=None):
            self._cache = cache_arg
            self._material = existing_material
            self.created_material = None
            opened.append(existing_material.id)

        def exec(self):
            update_material(
                self._cache.conn,
                replace(self._material, oxide_analysis={"SiO2": 100.0}),
            )
            self._cache.refresh()
            self.created_material = self._cache.by_id(self._material.id)

    bar_module.AddMaterialDialog = FakeEditDialog
    try:
        bar.buttons[0].click()
    finally:
        bar_module.AddMaterialDialog = original_dialog
    check(
        "the button opens the material editor for that material",
        opened == [new_id],
        str(opened),
    )
    check(
        "saving one analysis leaves the other warning and button",
        not editor.analysis_warning_label.isHidden()
        and "Second Raw Clay No Analysis" in editor.analysis_warning_label.text()
        and len(bar.buttons) == 1,
        editor.analysis_warning_label.text(),
    )
    bar_module.AddMaterialDialog = FakeEditDialog
    try:
        bar.buttons[0].click()
    finally:
        bar_module.AddMaterialDialog = original_dialog
    check(
        "saving the last analysis clears the warning and the buttons",
        editor.analysis_warning_label.isHidden()
        and bar.isHidden()
        and not bar.buttons,
        editor.analysis_warning_label.text(),
    )
    update_material(cache.conn, replace(no_analysis, oxide_analysis={"SiO2": 100.0}))
    cache.refresh()
    check(
        "adding oxides to the material clears the warning without a row edit",
        editor.analysis_warning_label.isHidden(),
        editor.analysis_warning_label.text(),
    )


def check_analysis_total_warning(cache: MaterialsCache) -> None:
    print("\n== a material whose oxide total is off ==")
    from dataclasses import replace
    from core.models import Material, add_material, update_material

    low_id = add_material(
        cache.conn,
        Material(id=None, name="Low Total Clay", oxide_analysis={"SiO2": 50.0}),
    )
    balanced_id = add_material(
        cache.conn,
        Material(
            id=None,
            name="Balanced Clay",
            oxide_analysis={"SiO2": 90.0},
            loi=10.0,
        ),
    )
    cache.refresh()
    low = cache.by_id(low_id)
    balanced = cache.by_id(balanced_id)

    editor = make_editor(cache)
    check(
        "a fresh editor hides the oxide-total warning",
        editor.total_warning_label.isHidden(),
        editor.total_warning_label.text(),
    )
    first_field(editor).select_material(low)
    first_spin(editor).setValue(10.0)
    check(
        "a material whose oxides total 50% shows a warning that names it",
        not editor.total_warning_label.isHidden()
        and "Low Total Clay" in editor.total_warning_label.text()
        and "50%" in editor.total_warning_label.text()
        and "do not add up to about 100%" in editor.total_warning_label.text()
        and "typo" in editor.total_warning_label.text(),
        editor.total_warning_label.text(),
    )
    first_field(editor).select_material(balanced)
    check(
        "a material whose oxides plus LOI total 100% hides the warning",
        editor.total_warning_label.isHidden(),
        editor.total_warning_label.text(),
    )
    first_field(editor).select_material(low)
    update_material(cache.conn, replace(low, loi=50.0))
    cache.refresh()
    check(
        "fixing an analysis total clears the warning without a row edit",
        editor.total_warning_label.isHidden(),
        editor.total_warning_label.text(),
    )


def check_editor_drafts(cache: MaterialsCache, tmpdir: Path) -> None:
    print("\n== editor drafts ==")
    draft_path = tmpdir / "recipe-draft.json"
    editor = make_editor(cache)
    editor.set_draft_path_provider(lambda: draft_path)

    editor.name_edit.setText("Drafty Glaze")
    editor.flush_draft()
    payload = read_draft(draft_path)
    check("editing writes a recovery draft", payload is not None)
    check("the draft holds the current name", payload is not None and payload["state"]["name"] == "Drafty Glaze")
    check("the draft is for an unsaved recipe", payload is not None and payload["recipe_id"] is None)
    check("the draft write leaves no .part", not Path(str(draft_path) + ".part").exists())

    editor.load_recipe(Recipe(id=7, name="Saved Recipe", amount_unit="percent", batch_weight=1000.0, items=[]))
    check("loading a recipe deletes the draft", read_draft(draft_path) is None)
    check("the draft remembers which recipe it came from", editor.draft_recipe_id == 7)

    first_spin(editor).setValue(18.0)
    editor.flush_draft()
    payload = read_draft(draft_path)
    check("a draft taken from a saved recipe carries its id", payload is not None and payload["recipe_id"] == 7)

    editor.mark_clean()
    check("saving deletes the draft", read_draft(draft_path) is None)

    # Recovery path: a fresh editor adopts the draft's state.
    first_spin(editor).setValue(31.0)
    editor.flush_draft()
    payload = read_draft(draft_path)
    recovered = make_editor(cache)
    recovered.set_draft_path_provider(lambda: draft_path)
    recovered.restore_state(payload["state"])
    check("a recovered draft restores the field values", abs(
        recovered.base_table.cellWidget(0, RecipeEditor.COL_AMOUNT).value() - 31.0
    ) < 1e-6)
    check("a recovered draft is undoable", recovered.can_undo())

    editor.clear()
    check("clearing deletes the draft", read_draft(draft_path) is None)

    recovered.mark_clean()
    editor.mark_clean()


# =======================================================================
# Report
# =======================================================================

def run() -> bool:
    _app = QApplication.instance() or QApplication([])
    conn = seeded_conn("editor_history")
    cache = MaterialsCache(conn)
    tmpdir = Path(tempfile.mkdtemp(prefix="glaze_editor_drafts_"))
    try:
        check_history_stack()
        check_draft_files(tmpdir)
        check_editor_undo(cache)
        check_missing_analysis_warning(cache)
        check_analysis_total_warning(cache)
        check_editor_drafts(cache, tmpdir)
    finally:
        conn.close()

    print()
    print(f"{len(PASS)} passed, {len(FAIL)} failed")
    if FAIL:
        print("\nFAILURES:")
        for failure in FAIL:
            print(f"  - {failure}")
    return len(FAIL) == 0


if __name__ == "__main__":
    ok = run()
    sys.exit(0 if ok else 1)

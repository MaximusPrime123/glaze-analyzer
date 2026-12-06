"""
Validation suite for ui/material_search_field.py -- the searchable material
input used in every recipe-editor row (offscreen; drives real keystrokes).

Covers the two things that used to make one material look like it had been
entered twice, both on a second line directly under the field:
  - an "✓ <name>" confirmation label that echoed text the field already
    showed, and
  - Qt's completion dropdown, which pops open on every keystroke and, once
    the text was already a complete material name, held a single row with
    exactly the same text in it.
Plus the states that must keep working: alias resolution (which still needs
to say WHICH material an alias resolved to), the "not found" warning with
its Add button, and clearing the field.

Run: python tests/verify_material_field.py
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from core.database import get_connection
from core.models import Material, add_material
from ui.material_search_field import MaterialSearchField
from ui.materials_cache import MaterialsCache

PASS: list[str] = []
FAIL: list[str] = []


def check(name: str, condition: bool, detail: str = ""):
    if condition:
        PASS.append(name)
    else:
        FAIL.append(f"{name}" + (f" -- {detail}" if detail else ""))


def run() -> bool:
    app = QApplication.instance() or QApplication([])
    tmp = Path(tempfile.mkdtemp(prefix="glaze_material_field_"))
    conn = get_connection(tmp / "field.db")
    try:
        custer_id = add_material(conn, Material(id=None, name="Custer Feldspar", aliases=["Custer Spar"]))
        add_material(conn, Material(id=None, name="Silica"))
        add_material(conn, Material(id=None, name="Silica Sand"))

        cache = MaterialsCache(conn)
        field = MaterialSearchField(cache)
        field.show()
        field.line_edit.setFocus()

        cleared: list[int] = []
        unknown: list[str] = []
        field.materialCleared.connect(lambda: cleared.append(1))
        field.unknownTextChanged.connect(unknown.append)

        def type_text(text: str) -> None:
            """Real typing: select-all, delete, then key-by-key entry, so the
            widget's own textEdited/completion hooks run as they do live."""
            field.line_edit.setFocus()
            QTest.keyClick(field.line_edit, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
            QTest.keyClick(field.line_edit, Qt.Key.Key_Delete)
            QApplication.processEvents()
            if text:
                QTest.keyClicks(field.line_edit, text)
            QApplication.processEvents()

        def popup_visible() -> bool:
            """The completer shows its popup from inside Qt's own textEdited
            slot, so give the event loop a moment before reading it back."""
            for _ in range(20):
                QApplication.processEvents()
                if field.completer.popup().isVisible():
                    return True
                time.sleep(0.01)
            return field.completer.popup().isVisible()

        # ------------------------------------------------------------------
        print("== exact name: no second line ==")

        type_text("Custer Feldspar")
        check(
            "typing a full material name leaves the field showing exactly that name",
            field.line_edit.text() == "Custer Feldspar",
            field.line_edit.text(),
        )
        check(
            "typing a full material name shows no confirming second line under it",
            field.status_label.isHidden(),
            repr(field.status_label.text()),
        )
        check(
            "typing a full material name resolves the row to that material",
            field.current_material_id() == custer_id,
            str(field.current_material_id()),
        )
        check(
            "typing a full material name raises no 'not found' flag",
            unknown[-1:] == [""],
            repr(unknown[-1:]),
        )
        check("the resolved row keeps the Add button hidden", field.add_button.isHidden())

        type_text("custer feldspar")
        check(
            "a differently-cased full name also stays on one line",
            field.status_label.isHidden() and field.current_material_id() == custer_id,
            f"hidden={field.status_label.isHidden()} id={field.current_material_id()}",
        )

        # ------------------------------------------------------------------
        print("== alias: resolves to one canonical name ==")

        type_text("Custer Spar")
        check(
            "typing an alias leaves the typed alias in the field",
            field.line_edit.text() == "Custer Spar",
            field.line_edit.text(),
        )
        check(
            "typing an alias resolves the row to the canonical material",
            field.current_material_id() == custer_id,
            str(field.current_material_id()),
        )
        check(
            "typing an alias names the canonical material, once, underneath",
            not field.status_label.isHidden() and field.status_label.text() == "✓ Custer Feldspar",
            f"hidden={field.status_label.isHidden()} text={field.status_label.text()!r}",
        )
        check("an alias match keeps the Add button hidden", field.add_button.isHidden())

        # ------------------------------------------------------------------
        print("== unknown text: warn, offer to add ==")

        type_text("Unobtainium")
        check(
            "unknown text shows the 'not found in database' warning",
            not field.status_label.isHidden() and "not found" in field.status_label.text(),
            f"hidden={field.status_label.isHidden()} text={field.status_label.text()!r}",
        )
        check("unknown text reveals the Add-material button", not field.add_button.isHidden())
        check(
            "unknown text resolves to no material",
            field.current_material_id() is None,
            str(field.current_material_id()),
        )
        check(
            "unknown text is reported with the typed text itself",
            unknown[-1:] == ["Unobtainium"],
            repr(unknown[-1:]),
        )

        # ------------------------------------------------------------------
        print("== clearing: hides both ==")

        cleared_before = len(cleared)
        type_text("")
        check("clearing the field hides the status line", field.status_label.isHidden())
        check("clearing the field hides the Add-material button", field.add_button.isHidden())
        check(
            "clearing the field resolves to no material",
            field.current_material_id() is None,
            str(field.current_material_id()),
        )
        check("clearing the field emits materialCleared", len(cleared) > cleared_before)
        check("clearing the field raises no 'not found' flag", unknown[-1:] == [""], repr(unknown[-1:]))

        # ------------------------------------------------------------------
        print("== completion dropdown ==")

        type_text("Cust")
        check("a partial name still opens the dropdown of matches", popup_visible())

        type_text("Custer Feldspar")
        check(
            "the dropdown closes once the typed text is a complete material name",
            not popup_visible(),
        )

        type_text("Custer Spar")
        check("the dropdown also closes once the typed text is a complete alias", not popup_visible())

        type_text("Unobtainium")
        check("no dropdown opens for text that matches nothing", not popup_visible())

        type_text("Custer Feldspar")
        QTest.keyClick(field.line_edit, Qt.Key.Key_Backspace)
        QApplication.processEvents()
        check(
            "deleting back to a partial name re-opens the dropdown",
            popup_visible() and field.current_material_id() is None,
            f"popup={field.completer.popup().isVisible()} id={field.current_material_id()}",
        )

        field.completer.popup().hide()
        field.close()
    finally:
        conn.close()
        shutil.rmtree(tmp, ignore_errors=True)

    print()
    print(f"{len(PASS)} passed, {len(FAIL)} failed")
    if FAIL:
        print("\nFAILURES:")
        for item in FAIL:
            print(f"  - {item}")
    return len(FAIL) == 0


if __name__ == "__main__":
    sys.exit(0 if run() else 1)

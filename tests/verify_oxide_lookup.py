"""
Validation suite for the oxide-analysis lookup (core/material_lookup.py) and
the find-a-known-analysis rows on the Add Material form.

The point of the feature: a material's oxide numbers should be typed once,
not once per form. The matching rules are pure functions, so most of this
suite needs no widgets; the last part drives the real dialog offscreen to
prove a chosen match fills the form and an unknown name changes nothing.

Run: python tests/verify_oxide_lookup.py
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from PySide6.QtWidgets import QApplication

from core.database import init_db
from core.material_lookup import (
    LIBRARY,
    MAX_MATCHES,
    REFERENCE,
    find_analyses,
    match_rank,
    normalize,
)
from core.models import Material, add_material
from support import seeded_conn
from ui.add_material_dialog import AddMaterialDialog
from ui.materials_cache import MaterialsCache

PASS: list[str] = []
FAIL: list[str] = []


def check(name: str, condition: bool, detail: str = ""):
    if condition:
        PASS.append(name)
    else:
        FAIL.append(f"{name}" + (f" -- {detail}" if detail else ""))


def names(matches) -> list[str]:
    return [match.name for match in matches]


def run() -> bool:
    conn = seeded_conn("oxide_lookup")
    try:
        cache = MaterialsCache(conn)

        # ------------------------------------------------------------------
        print("== matching a typed name ==")

        check("punctuation and case are ignored", normalize("  Frit-3134  ") == "frit 3134")
        check("an exact name matches exactly", match_rank("Whiting", "Whiting") == 0)
        check("case does not matter", match_rank("custer FELDSPAR", "Custer Feldspar") == 0)
        check(
            "extra spacing does not matter",
            match_rank("  custer   feldspar ", "Custer Feldspar") == 0,
        )
        check("a name the typed text starts ranks next", match_rank("custer", "Custer Feldspar") == 1)
        check("a pasted line still finds the name", match_rank("Custer Feldspar cone 10", "Custer Feldspar") == 2)
        check("an unrelated name does not match", match_rank("Unobtainium", "Whiting") is None)

        # ------------------------------------------------------------------
        print("== the library answers first ==")

        exact = find_analyses("Whiting", cache.materials)
        check("the exact name is the first match", names(exact)[:1] == ["Whiting"], str(names(exact)))
        check("an exact match comes from the library", exact[0].source == LIBRARY, exact[0].source)
        check(
            "the analysis comes with the match",
            exact[0].oxide_analysis.get("CaO") == 56.0 and exact[0].loi == 44.0,
            f"{exact[0].oxide_analysis} LOI {exact[0].loi}",
        )
        check("the label names the source", exact[0].label == "Whiting (your library)", exact[0].label)

        alias = find_analyses("CaCO3", cache.materials)
        check("an alias finds its material", names(alias)[:1] == ["Whiting"], str(names(alias)))

        spaced = find_analyses("  custer   FELDSPAR ", cache.materials)
        check("messy typing still finds the material", names(spaced)[:1] == ["Custer Feldspar"])

        partial = find_analyses("feldspar", cache.materials)
        check("a partial name finds several materials", len(partial) > 1, str(names(partial)))
        check(
            "every partial match really holds the typed word (name or alias)",
            all(
                any("feldspar" in normalize(text) for text in (match.name, *match.aliases))
                for match in partial
            ),
            str(names(partial)),
        )
        check(
            "a library match is offered once, not once per source",
            names(partial).count("Custer Feldspar") == 1,
            str(names(partial)),
        )

        # ------------------------------------------------------------------
        print("== the reference list answers when the library cannot ==")

        reference = find_analyses("Whiting", [])
        check("the reference list answers with an empty library", names(reference)[:1] == ["Whiting"])
        check("that match is marked as reference", reference[0].source == REFERENCE)
        check(
            "the reference label says where it came from",
            reference[0].label == "Whiting (reference list)",
            reference[0].label,
        )

        add_material(conn, Material(id=None, name="Blank Filler"))
        blank = find_analyses("Blank Filler", cache.materials, include_reference=False)
        check("a material with no analysis is not offered", blank == [], str(names(blank)))

        # ------------------------------------------------------------------
        print("== limits ==")

        check("an empty query asks nothing", find_analyses("   ", cache.materials) == [])
        everything = find_analyses("a", cache.materials)
        check("the list is capped", len(everything) <= MAX_MATCHES, str(len(everything)))

        # ------------------------------------------------------------------
        print("== the Add Material form ==")

        app = QApplication.instance() or QApplication([])
        dialog = AddMaterialDialog(cache)
        check(
            "the form says it does not search the internet",
            "does not search the internet" in dialog.lookup_status.text(),
            dialog.lookup_status.text(),
        )
        check(
            "the Find tooltip says it does not search the internet",
            "not the internet" in dialog.lookup_button.toolTip(),
            dialog.lookup_button.toolTip(),
        )
        dialog.lookup_edit.setText("Whiting")
        dialog._on_lookup()
        check("the form lists the match", dialog.lookup_combo.count() >= 1, str(dialog.lookup_combo.count()))
        check("the match can be used", dialog.lookup_use_button.isEnabled())
        dialog._on_use_lookup()
        entries = {entry.oxide: entry.weight_pct for entry in dialog._oxide_entries()}
        check("choosing it fills the oxide rows", entries == {"CaO": 56.0}, str(entries))
        check("choosing it fills the LOI", dialog.loi_enabled.isChecked() and dialog.loi_spin.value() == 44.0)
        check("choosing it fills the category", dialog.category_combo.currentText() == "flux", dialog.category_combo.currentText())
        check("an empty name is filled in", dialog.name_edit.text() == "Whiting", dialog.name_edit.text())
        check(
            "the source notes travel with the analysis",
            "Ground limestone" in dialog.source_notes_edit.toPlainText(),
            dialog.source_notes_edit.toPlainText(),
        )
        check(
            "the total line follows the fill",
            "100.0%" in dialog.total_label.text(),
            dialog.total_label.text(),
        )
        dialog.close()

        unknown_dialog = AddMaterialDialog(cache)
        unknown_dialog.name_edit.setText("My Own Clay")
        unknown_dialog._add_oxide_row("SiO2", 12.0)
        before = [(entry.oxide, entry.weight_pct) for entry in unknown_dialog._oxide_entries()]
        unknown_dialog.lookup_edit.setText("Unobtainium")
        unknown_dialog._on_lookup()
        check("an unknown name lists nothing", unknown_dialog.lookup_combo.count() == 0)
        check("an unknown name cannot be used", not unknown_dialog.lookup_use_button.isEnabled())
        check(
            "an unknown name says so plainly",
            "No saved or reference analysis matches" in unknown_dialog.lookup_status.text(),
            unknown_dialog.lookup_status.text(),
        )
        check(
            "the unknown-name note says there is no internet search",
            "does not search the internet" in unknown_dialog.lookup_status.text(),
            unknown_dialog.lookup_status.text(),
        )
        unknown_dialog._on_use_lookup()
        after = [(entry.oxide, entry.weight_pct) for entry in unknown_dialog._oxide_entries()]
        check("an unknown name leaves the rows alone", before == after, f"{before} -> {after}")
        check("an unknown name leaves the typed name alone", unknown_dialog.name_edit.text() == "My Own Clay")
        unknown_dialog.close()

        empty_dialog = AddMaterialDialog(cache)
        empty_dialog._on_lookup()
        check(
            "Find with no typed name asks for a name",
            "Type a material name first" in empty_dialog.lookup_status.text(),
            empty_dialog.lookup_status.text(),
        )
        empty_dialog.close()

        # The note under Find wraps to more than one line, so the form row must
        # be tall enough for all of it: sized for one line, the rest was cut
        # off and ran into the heading below.
        note_dialog = AddMaterialDialog(cache)
        note_dialog.show()
        app.processEvents()
        note_dialog.lookup_edit.setText("Unobtainium")
        note_dialog._on_lookup()
        app.processEvents()
        needed = note_dialog.lookup_status.needed_height()
        check(
            "the Find note is tall enough for all of its text",
            needed <= note_dialog.lookup_status.height(),
            f"needs {needed} px, has {note_dialog.lookup_status.height()} px",
        )
        note_dialog.close()

        # A library with no materials at all (a fresh database): the
        # reference list still fills the form, so a new user is not blocked.
        empty_dir = tempfile.mkdtemp(prefix="glaze_oxide_lookup_empty_")
        empty_conn = init_db(Path(empty_dir) / "empty.db")
        try:
            empty_dialog = AddMaterialDialog(MaterialsCache(empty_conn))
            empty_dialog.lookup_edit.setText("Whiting")
            empty_dialog._on_lookup()
            check(
                "an empty library still offers the reference analysis",
                empty_dialog.lookup_combo.count() == 1
                and empty_dialog.lookup_combo.currentText() == "Whiting (reference list)",
                empty_dialog.lookup_combo.currentText(),
            )
            empty_dialog._on_use_lookup()
            filled = {entry.oxide: entry.weight_pct for entry in empty_dialog._oxide_entries()}
            check("the reference analysis fills the rows", filled == {"CaO": 56.0}, str(filled))
            empty_dialog.close()
        finally:
            empty_conn.close()
            shutil.rmtree(empty_dir, ignore_errors=True)
    finally:
        conn.close()

    print()
    print(f"{len(PASS)} passed, {len(FAIL)} failed")
    if FAIL:
        print("\nFAILURES:")
        for item in FAIL:
            print(f"  - {item}")
    return len(FAIL) == 0


if __name__ == "__main__":
    sys.exit(0 if run() else 1)

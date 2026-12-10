"""
Layered-glaze tiles: two glazes on one firing record, with combined chemistry.

Under test:
- Coat shares: how the two layers are weighted.
- The combined UMF, built by the normal chemistry engine.
- The stored fields (top recipe, base/top coats, order) round-trip.
- The firing dialog and history show the combined result.
- An older database gets the new columns with safe defaults.

Run: python tests/verify_layering.py
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"

ROOT = Path(__file__).resolve().parent.parent
TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(TESTS))

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from core.chemistry.umf import umf_from_recipe
from core.firings import repeat_last_firing
from core.layering import (
    BASE_FIRST,
    TOP_FIRST,
    compute_layered_chemistry,
    describe_layers,
    layer_chemistry_text,
    layer_coats_text,
    layer_shares,
    layered_details,
    normalize_order,
)
from core.models import (
    FiringTest,
    Recipe,
    add_firing_test,
    get_firing_test,
    get_material_by_name,
    get_recipe,
    list_materials,
    save_recipe,
    update_firing_test,
)
from support import seeded_conn
from ui.firing_history_panel import COL_BODY, FiringHistoryPanel
from ui.firing_test_dialog import FiringTestDialog

PASS: list[str] = []
FAIL: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> bool:
    if condition:
        PASS.append(name)
        print(f"[PASS] {name}")
        return True
    FAIL.append(name)
    print(f"[FAIL] {name}" + (f" -- {detail}" if detail else ""))
    return False


def make_recipe(conn, name: str, rows: list[tuple[str, float]]) -> int:
    """Save a percent recipe from (material name, percent) pairs."""
    items = []
    for material_name, amount in rows:
        material = get_material_by_name(conn, material_name)
        assert material is not None, material_name
        items.append((material.id, amount, "percent", False))
    return save_recipe(
        conn,
        Recipe(
            id=None,
            name=name,
            target_cone="6",
            notes="",
            amount_unit="percent",
            batch_weight=1000.0,
            batch_weight_unit="g",
            tags="",
        ),
        items,
    )


def main() -> int:
    app = QApplication.instance() or QApplication([])
    conn = seeded_conn("layering")

    base_id = make_recipe(
        conn,
        "Clear Base",
        [("Custer Feldspar", 40.0), ("Silica", 25.0), ("Whiting", 20.0), ("Nepheline Syenite", 15.0)],
    )
    top_id = make_recipe(
        conn,
        "Iron Tenmoku",
        [("Custer Feldspar", 35.0), ("Silica", 20.0), ("Whiting", 15.0), ("Red Iron Oxide", 30.0)],
    )
    materials_by_id = {material.id: material for material in list_materials(conn)}
    base_alone = umf_from_recipe(get_recipe(conn, base_id).items, materials_by_id)
    top_alone = umf_from_recipe(get_recipe(conn, top_id).items, materials_by_id)

    print("== coat shares ==")
    shares = layer_shares(2, 1)
    check(
        "two base coats and one top coat split 2/3 and 1/3",
        abs(shares.base - 2 / 3) < 1e-9 and abs(shares.top - 1 / 3) < 1e-9,
        f"{shares}",
    )
    check("a recorded split needs no assumption note", shares.notes == (), str(shares.notes))
    equal = layer_shares(None, None)
    check(
        "no coat counts assumes equal layers, and says so",
        abs(equal.base - 0.5) < 1e-9 and equal.notes,
        repr(equal),
    )
    partial = layer_shares(2, None)
    check(
        "a missing count is not read as zero",
        partial.top > 0 and partial.notes,
        repr(partial),
    )
    check(
        "coat shares always add up to one",
        abs(layer_shares(3, 7).base + layer_shares(3, 7).top - 1.0) < 1e-9,
    )

    print("== order ==")
    check("an unknown order falls back to base first", normalize_order("sideways") == BASE_FIRST)
    check("a known order is kept", normalize_order(TOP_FIRST) == TOP_FIRST)

    print("== combined chemistry ==")
    layered = compute_layered_chemistry(conn, base_id, top_id, 1, 1)
    check(
        "the two recipes are named and half each",
        layered.base_name == "Clear Base"
        and layered.top_name == "Iron Tenmoku"
        and abs(layered.shares.base - 0.5) < 1e-9,
        repr(layered),
    )
    flux_total = sum(layered.umf.flux.values())
    check("the combined UMF is normalized to unity", abs(flux_total - 1.0) < 1e-9, str(flux_total))
    single_ratios = (base_alone.si_al_ratio, top_alone.si_al_ratio)
    check(
        "the combined Si:Al sits between the two glazes",
        min(single_ratios) <= layered.umf.si_al_ratio <= max(single_ratios),
        f"{single_ratios} -> {layered.umf.si_al_ratio}",
    )

    base_heavy = compute_layered_chemistry(conn, base_id, top_id, 9, 1)
    check(
        "more base coats give the base a larger share",
        base_heavy.shares.base > layered.shares.base,
        f"{base_heavy.shares} vs {layered.shares}",
    )
    almost_base = compute_layered_chemistry(conn, base_id, top_id, 9999, 1).umf
    check(
        "a very large base share nearly equals the base alone",
        abs(almost_base.umf("CaO") - base_alone.umf("CaO")) < 0.001,
        f"{almost_base.umf('CaO')} vs {base_alone.umf('CaO')}",
    )

    check(
        "the export coat line names both counts",
        layer_coats_text(layered) == "1 base / 1 top",
        layer_coats_text(layered),
    )
    chemistry_text = layer_chemistry_text(layered.umf)
    check(
        "the export chemistry line starts with Si:Al and lists oxides",
        chemistry_text.startswith("Si:Al") and "CaO" in chemistry_text,
        chemistry_text[:150],
    )
    check(
        "an unrecorded coat count prints as a dash",
        layer_coats_text(compute_layered_chemistry(conn, base_id, top_id))
        == "\u2014 base / \u2014 top",
    )

    ordered = compute_layered_chemistry(conn, base_id, top_id, 2, 1, TOP_FIRST)
    check(
        "the order is stored and described",
        ordered.order == TOP_FIRST and "first" in describe_layers(ordered),
        describe_layers(ordered),
    )
    ordered_again = compute_layered_chemistry(conn, base_id, top_id, 2, 1, BASE_FIRST)
    check(
        "order does not change the bulk chemistry",
        abs(ordered.umf.umf("SiO2") - ordered_again.umf.umf("SiO2")) < 1e-9,
    )

    try:
        compute_layered_chemistry(conn, base_id, base_id, 1, 1)
        check("the same recipe as top is refused", False, "no error")
    except ValueError:
        check("the same recipe as top is refused", True)

    try:
        compute_layered_chemistry(conn, base_id, 999999, 1, 1)
        check("a missing top recipe is refused", False, "no error")
    except ValueError:
        check("a missing top recipe is refused", True)

    try:
        compute_layered_chemistry(conn, 999999, top_id, 1, 1)
        check("a missing base recipe is refused", False, "no error")
    except ValueError:
        check("a missing base recipe is refused", True)

    print("== storing the layered tile ==")
    test_id = add_firing_test(
        conn,
        FiringTest(
            id=None,
            recipe_id=base_id,
            date_fired="2026-09-01",
            cone_fired="6",
            top_recipe_id=top_id,
            base_coats=2,
            top_coats=1,
            layer_order=TOP_FIRST,
        ),
    )
    stored = get_firing_test(conn, test_id)
    check(
        "the top glaze, coats and order round-trip",
        stored.top_recipe_id == top_id
        and stored.base_coats == 2
        and stored.top_coats == 1
        and stored.layer_order == TOP_FIRST,
        repr(stored),
    )
    check(
        "a plain firing test defaults to a single glaze",
        FiringTest(id=None, recipe_id=base_id).top_recipe_id is None
        and FiringTest(id=None, recipe_id=base_id).layer_order == BASE_FIRST,
    )

    stored.top_coats = 3
    stored.layer_order = BASE_FIRST
    update_firing_test(conn, stored)
    changed = get_firing_test(conn, test_id)
    check(
        "an edited layer is saved",
        changed.top_coats == 3 and changed.layer_order == BASE_FIRST,
        repr(changed),
    )

    legacy_cursor = conn.execute(
        """
        INSERT INTO firing_tests (recipe_id, date_fired, defects, notes, photo_paths)
        VALUES (?, '2026-01-01', '[]', '', '[]')
        """,
        (base_id,),
    )
    conn.commit()
    legacy = get_firing_test(conn, legacy_cursor.lastrowid)
    check(
        "a row written without layer columns is a single glaze",
        legacy.top_recipe_id is None and legacy.layer_order == BASE_FIRST,
        repr(legacy),
    )

    details = layered_details(conn, base_id)
    check(
        "the export lookup keeps only the layered firings",
        test_id in details and legacy_cursor.lastrowid not in details,
        str(sorted(details)),
    )

    defaults = repeat_last_firing(conn, base_id)
    check(
        "repeat last firing copies the layered setup",
        defaults.get("top_recipe_id") == top_id
        and defaults.get("top_coats") == 3
        and defaults.get("layer_order") == BASE_FIRST,
        str(defaults),
    )

    print("== firing dialog ==")
    dialog = FiringTestDialog(conn, base_id)
    check(
        "the base glaze is named",
        dialog.base_glaze_label.text() == "Clear Base",
        dialog.base_glaze_label.text(),
    )
    check(
        "the base recipe is not offered as its own top layer",
        dialog.top_recipe_combo.findData(base_id) == -1,
    )
    check(
        "the layer controls start disabled without a top glaze",
        not dialog.base_coats_spin.isEnabled()
        and not dialog.layer_order_combo.isEnabled(),
    )
    check(
        "the preview explains the single-glaze default",
        "Single glaze" in dialog.layer_chemistry_box.toPlainText(),
        dialog.layer_chemistry_box.toPlainText(),
    )

    dialog.top_recipe_combo.setCurrentIndex(dialog.top_recipe_combo.findData(top_id))
    check(
        "choosing a top glaze enables the layer controls",
        dialog.base_coats_spin.isEnabled()
        and dialog.top_coats_spin.isEnabled()
        and dialog.layer_order_combo.isEnabled(),
    )
    dialog.base_coats_spin.setValue(2)
    dialog.top_coats_spin.setValue(1)
    preview = dialog.layer_chemistry_box.toPlainText()
    check(
        "the preview shows the coat share and combined chemistry",
        "Coat share" in preview and "67%" in preview and "33%" in preview,
        preview[:250],
    )

    dialog._on_accept()
    saved = dialog.saved_test
    check(
        "saving keeps the layered tile",
        saved is not None
        and saved.top_recipe_id == top_id
        and saved.base_coats == 2
        and saved.top_coats == 1,
        repr(saved),
    )
    stored_saved = get_firing_test(conn, saved.id)
    check(
        "the layered tile is in the database",
        stored_saved.top_recipe_id == top_id and stored_saved.base_coats == 2,
        repr(stored_saved),
    )

    edit_dialog = FiringTestDialog(conn, base_id, existing_test=stored_saved)
    check(
        "edit mode preselects the top glaze and coats",
        edit_dialog.top_recipe_combo.currentData() == top_id
        and edit_dialog.base_coats_spin.value() == 2
        and edit_dialog.top_coats_spin.value() == 1,
        f"{edit_dialog.top_recipe_combo.currentData()} / {edit_dialog.base_coats_spin.value()} / {edit_dialog.top_coats_spin.value()}",
    )

    print("== firing history ==")
    panel = FiringHistoryPanel(conn)
    panel.set_recipe(base_id)
    rows = {
        panel.table.item(row, 0).data(Qt.ItemDataRole.UserRole): row
        for row in range(panel.table.rowCount())
        if panel.table.item(row, 0) is not None
    }
    layered_row = rows.get(saved.id)
    check("the layered firing has a history row", layered_row is not None, str(rows))
    if layered_row is not None:
        body_text = panel.table.item(layered_row, COL_BODY).text()
        check(
            "the history cell names the top glaze",
            "over Iron Tenmoku" in body_text,
            body_text,
        )
        panel.table.selectRow(layered_row)
        QApplication.processEvents()
        details = panel.details_box.toPlainText()
        check(
            "the details show the combined layer chemistry",
            "Layered tile" in details and "Si:Al" in details,
            details[:300],
        )
    panel.close()

    conn.close()

    print(f"\n{len(PASS)} passed, {len(FAIL)} failed")
    if FAIL:
        print("FAILURES:")
        for name in FAIL:
            print(f"  - {name}")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())

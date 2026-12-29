"""
Chemistry panel UMF table: one line per oxide, every value still readable.

Why this suite exists: the UMF table draws one line per row, so a narrow
window elides a group or oxide name instead of growing the row. The hidden
text has to stay reachable as a tooltip, and the whole oxide list has to stay
in view rather than one tall row pushing the rest of it away.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from PySide6.QtWidgets import QApplication

from support import seeded_conn
from ui.chemistry_panel import ChemistryPanel
from ui.materials_cache import MaterialsCache
from ui_dialog_support import table_state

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


def main() -> int:
    app = QApplication.instance() or QApplication([])

    conn = seeded_conn("chemistry_panel_ui")
    try:
        cache = MaterialsCache(conn)
        materials = {m.name: m for m in cache.as_dict().values()}
        custer = materials["Custer Feldspar"]
        epk = materials["EPK Kaolin"]
        silica = materials["Silica"]

        panel = ChemistryPanel(None, cache=cache)
        panel.resize(420, 720)
        panel.show()
        app.processEvents()

        print("== the table shows the computed oxides ==")
        # A plain 50/25/25 body, so every oxide row the UMF can hold appears.
        panel.update_from_items([(custer, 500.0), (epk, 250.0), (silica, 250.0)])
        app.processEvents()
        table = panel.umf_table
        check("the UMF table is shown", not table.isHidden(), "")
        check("every oxide gets a row", table.rowCount() > 0, str(table.rowCount()))
        check(
            "no UMF value cell is blank",
            all(table.item(row, 2).text().strip() for row in range(table.rowCount())),
            "",
        )

        print("== one-line rows with every cell readable ==")
        layout = table_state(table)
        # The uniform height alone cannot catch wrapping here: every group and
        # oxide name is short enough to fit its column, so turning wrap back on
        # would leave the heights equal. The flag is the direct test.
        check(
            "the UMF table keeps one-line rows",
            len(layout["row_heights"]) == 1 and not table.wordWrap(),
            f"{layout['row_heights']}, wordWrap={table.wordWrap()}",
        )
        check(
            "every text cell carries its text as a tooltip",
            layout["cells"] == table.rowCount() * 3 and layout["tooltips"],
            str(layout),
        )
        # Scrolling to the end has to put the last oxide inside the viewport:
        # a table whose rows are too tall or whose scroll range is short can
        # never show it, however far the bar goes.
        bar = table.verticalScrollBar()
        bar.setValue(bar.maximum())
        app.processEvents()
        last_row = table.rowCount() - 1
        last_top = table.rowViewportPosition(last_row)
        last_bottom = last_top + table.rowHeight(last_row)
        check(
            "scrolling to the end shows the last oxide",
            bar.maximum() > 0
            and last_top >= 0
            and last_bottom <= table.viewport().height(),
            f"top {last_top}, bottom {last_bottom} of {table.viewport().height()}"
            f", scroll max {bar.maximum()}",
        )

        print("== a material with no oxide analysis ==")
        from core.models import Material, add_material

        frit_id = add_material(
            conn, Material(id=None, name="Unanalysed Frit", oxide_analysis={})
        )
        cache.refresh()
        no_analysis = cache.by_id(frit_id)
        panel.update_from_items(
            [(custer, 500.0), (epk, 250.0), (silica, 250.0), (no_analysis, 10.0)]
        )
        app.processEvents()
        check(
            "the page shows a warning that names the unanalysed material",
            not panel.missing_analysis_label.isHidden()
            and "Unanalysed Frit" in panel.missing_analysis_label.text()
            and "incomplete" in panel.missing_analysis_label.text(),
            panel.missing_analysis_label.text(),
        )
        check(
            "the warning is also in the Warnings tab",
            "Unanalysed Frit" in panel.warnings_text.toPlainText()
            and "incomplete" in panel.warnings_text.toPlainText(),
            panel.warnings_text.toPlainText(),
        )
        bar = panel.missing_analysis_bar
        check(
            "the warning has a button that names the unanalysed material",
            not bar.isHidden()
            and len(bar.buttons) == 1
            and "Unanalysed Frit" in bar.buttons[0].text()
            and bar.buttons[0].accessibleName() == "Add oxide analysis for Unanalysed Frit",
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
        app.processEvents()
        check(
            "the button opens the material editor for that material",
            opened == [frit_id],
            str(opened),
        )
        check(
            "saving the analysis clears the warning and recomputes the page",
            panel.missing_analysis_label.isHidden()
            and bar.isHidden()
            and not bar.buttons
            and table.rowCount() > 0,
            panel.missing_analysis_label.text(),
        )
        second_frit_id = add_material(
            conn, Material(id=None, name="Second Unanalysed Frit", oxide_analysis={})
        )
        cache.refresh()
        panel.update_from_items(
            [(custer, 500.0), (epk, 250.0), (silica, 250.0), (cache.by_id(second_frit_id), 10.0)]
        )
        app.processEvents()
        check(
            "a second unanalysed material shows its button",
            not panel.missing_analysis_label.isHidden()
            and len(panel.missing_analysis_bar.buttons) == 1,
            str([b.accessibleName() for b in panel.missing_analysis_bar.buttons]),
        )
        update_material(
            conn,
            replace(cache.by_id(second_frit_id), oxide_analysis={"Na2O": 100.0}),
        )
        cache.refresh()
        app.processEvents()
        check(
            "an analysis added elsewhere in the library clears the warning and button",
            panel.missing_analysis_label.isHidden()
            and panel.missing_analysis_bar.isHidden()
            and not panel.missing_analysis_bar.buttons,
            panel.missing_analysis_label.text(),
        )
        check(
            "the analysed part of the recipe still gives a UMF",
            table.rowCount() > 0 and not table.isHidden(),
            f"rows={table.rowCount()} hidden={table.isHidden()}",
        )
        panel.update_from_items([(no_analysis, 100.0)])
        app.processEvents()
        check(
            "a recipe of only unanalysed materials keeps the warning visible",
            not panel.missing_analysis_label.isHidden()
            and "Unanalysed Frit" in panel.missing_analysis_label.text()
            and "Unanalysed Frit" in panel.warnings_text.toPlainText(),
            panel.missing_analysis_label.text(),
        )
        panel.update_from_items([(custer, 500.0), (epk, 250.0), (silica, 250.0)])
        app.processEvents()
        check(
            "a fully analysed recipe hides the warning",
            panel.missing_analysis_label.isHidden()
            and "No oxide analysis" not in panel.warnings_text.toPlainText(),
            panel.missing_analysis_label.text(),
        )

        print("== a material whose oxide total is off ==")
        low_id = add_material(
            conn,
            Material(id=None, name="Half Total Frit", oxide_analysis={"SiO2": 50.0}),
        )
        balanced_id = add_material(
            conn,
            Material(
                id=None,
                name="Balanced Frit",
                oxide_analysis={"SiO2": 90.0},
                loi=10.0,
            ),
        )
        cache.refresh()
        panel.update_from_items(
            [(custer, 500.0), (epk, 250.0), (silica, 250.0), (cache.by_id(low_id), 10.0)]
        )
        app.processEvents()
        check(
            "the page warns when a material's oxides do not total about 100%",
            not panel.total_warning_label.isHidden()
            and "Half Total Frit" in panel.total_warning_label.text()
            and "50%" in panel.total_warning_label.text()
            and "do not add up to about 100%" in panel.total_warning_label.text()
            and "typo" in panel.total_warning_label.text(),
            panel.total_warning_label.text(),
        )
        check(
            "the oxide-total warning is also in the Warnings tab",
            "Half Total Frit" in panel.warnings_text.toPlainText()
            and "do not add up to about 100%" in panel.warnings_text.toPlainText(),
            panel.warnings_text.toPlainText(),
        )
        update_material(
            conn,
            replace(cache.by_id(low_id), loi=50.0),
        )
        cache.refresh()
        app.processEvents()
        check(
            "fixing the total clears the warning and the Warnings tab note",
            panel.total_warning_label.isHidden()
            and "do not add up to about 100%" not in panel.warnings_text.toPlainText(),
            panel.total_warning_label.text(),
        )
        panel.update_from_items(
            [
                (custer, 500.0),
                (epk, 250.0),
                (silica, 250.0),
                (cache.by_id(balanced_id), 10.0),
            ]
        )
        app.processEvents()
        check(
            "a material whose oxides plus LOI total 100% hides the warning",
            panel.total_warning_label.isHidden()
            and "do not add up to about 100%" not in panel.warnings_text.toPlainText(),
            panel.total_warning_label.text(),
        )
        panel.close()
    finally:
        conn.close()

    print(f"\n{len(passed)} passed, {len(failures)} failed")
    if failures:
        print("\nFailed:")
        for name in failures:
            print(f"  - {name}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())

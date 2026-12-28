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
        materials = {m.name: m for m in MaterialsCache(conn).as_dict().values()}
        custer = materials["Custer Feldspar"]
        epk = materials["EPK Kaolin"]
        silica = materials["Silica"]

        panel = ChemistryPanel(None)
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
        from core.models import Material

        no_analysis = Material(id=9001, name="Unanalysed Frit", oxide_analysis={})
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

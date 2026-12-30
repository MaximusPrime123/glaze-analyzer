"""
Dedicated Stull chart and durability triangle views.

The chart widgets and the chemistry math already have their own suites. These
checks cover the two full-size views: empty state, recipe name, captions from
the shared formatting helpers, region notes and risk details, and the main
window tabs that follow the open recipe.
"""

from __future__ import annotations

import os
import sys
import tempfile
import traceback
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication

from core.chemistry.durability_triangle import SafetyOxideFlag, TrianglePosition
from core.chemistry.stull import StullPosition
from core.database import init_db
from core.models import Recipe, RecipeItem, add_recipe, get_material_by_name
from core.seed import seed_materials
from ui.chemistry_formatting import format_stull_summary, format_triangle_summary
from ui.durability_triangle_view import DurabilityTriangleView
from ui.main_window import MainWindow
from ui.settings import AppSettings
from ui.stull_chart_view import StullChartView

PASS: list[str] = []
FAIL: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> bool:
    if condition:
        PASS.append(name)
        print(f"[PASS] {name}")
        return True
    FAIL.append(name + (f" -- {detail}" if detail else ""))
    print(f"[FAIL] {name}" + (f" -- {detail}" if detail else ""))
    return False


def run() -> int:
    app = QApplication.instance() or QApplication([])

    print("== Stull chart view ==")
    stull_view = StullChartView()
    check(
        "the empty Stull view says there is no chemistry",
        "No recipe chemistry yet." == stull_view.caption.text(),
        stull_view.caption.text(),
    )
    check(
        "the Stull view chart has an accessible name",
        stull_view.chart.accessibleName() == "Stull chart",
        stull_view.chart.accessibleName(),
    )
    stull = StullPosition(
        x_sio2=3.2,
        y_al2o3=0.35,
        si_al_ratio=3.2 / 0.35,
        region="mature_glossy",
        surface_prediction="glossy",
        fire_range_used="mid_range",
        warnings=["Region warning one."],
    )
    stull_view.set_recipe(stull, "Cone 6 <Clear>")
    check(
        "the Stull view heading names the recipe safely",
        "Cone 6 &lt;Clear&gt;" in stull_view.heading.text(),
        stull_view.heading.text(),
    )
    check(
        "the Stull caption uses the shared summary",
        stull_view.caption.text() == format_stull_summary(stull),
        stull_view.caption.text(),
    )
    check(
        "the Stull view shows its region notes",
        "Region warning one." in stull_view.notes.toPlainText(),
        stull_view.notes.toPlainText(),
    )
    stull_view.set_recipe(None, "")
    check(
        "clearing the Stull view removes its notes and caption",
        stull_view.caption.text() == "No recipe chemistry yet."
        and stull_view.notes.toPlainText() == "",
        f"{stull_view.caption.text()!r}",
    )
    stull_view.close()

    print("== Durability triangle view ==")
    triangle_view = DurabilityTriangleView()
    check(
        "the empty triangle view says there is no chemistry",
        triangle_view.caption.text() == "No recipe chemistry yet.",
        triangle_view.caption.text(),
    )
    triangle = TrianglePosition(
        flux_pct=50.0,
        alumina_pct=5.0,
        silica_pct=45.0,
        risk_zone="high",
        risk_reasons=["High flux test reason."],
        oxide_flags=[
            SafetyOxideFlag(
                oxide="PbO",
                umf_value=0.2,
                risk_level="critical",
                note="Lead test note.",
            )
        ],
        warnings=["Safety caveat."],
    )
    triangle_view.set_recipe(triangle, "High flux")
    check(
        "the triangle view heading names the recipe",
        "High flux" in triangle_view.heading.text(),
        triangle_view.heading.text(),
    )
    check(
        "the triangle caption uses the shared summary",
        triangle_view.caption.text() == format_triangle_summary(triangle),
        triangle_view.caption.text(),
    )
    notes = triangle_view.notes.toPlainText()
    check(
        "the triangle view lists risk reasons, oxide flags and caveats",
        all(
            text in notes
            for text in (
                "High flux test reason.",
                "[CRITICAL] PbO",
                "Lead test note.",
                "Safety caveat.",
            )
        ),
        notes,
    )
    triangle_view.set_recipe(None, "")
    check(
        "clearing the triangle view resets its caption and notes",
        triangle_view.caption.text() == "No recipe chemistry yet."
        and triangle_view.notes.toPlainText() == "",
        triangle_view.caption.text(),
    )
    triangle_view.close()

    print("== main window chart tabs ==")
    with tempfile.TemporaryDirectory() as tmp:
        workdir = Path(tmp)
        db_path = workdir / "charts.db"
        conn = init_db(db_path)
        seed_materials(conn)
        amounts = (
            ("Custer Feldspar", 50.0),
            ("Silica", 25.0),
            ("Whiting", 15.0),
            ("EPK Kaolin", 10.0),
        )
        items = []
        for name, amount in amounts:
            material = get_material_by_name(conn, name)
            items.append(
                RecipeItem(
                    id=None,
                    recipe_id=0,
                    material_id=material.id,
                    amount=amount,
                    amount_unit="percent",
                )
            )
        recipe_id = add_recipe(
            conn,
            Recipe(
                id=None,
                name="Chart glaze",
                target_cone="6",
                amount_unit="percent",
                batch_weight=1000.0,
                items=items,
            ),
        )
        conn.close()
        settings = AppSettings(
            QSettings(str(workdir / "settings.ini"), QSettings.Format.IniFormat)
        )
        window = MainWindow(db_path, settings=settings)
        try:
            window.editor.mark_clean()
            labels = [
                window.side_tabs.tabText(i)
                for i in range(window.side_tabs.count())
            ]
            check(
                "the main window has both chart tabs",
                "Stull Chart" in labels and "Durability Triangle" in labels,
                str(labels),
            )
            window.open_recipe_by_id(recipe_id)
            app.processEvents()
            check(
                "the chart tabs follow the open recipe name",
                "Chart glaze" in window.stull_chart_screen.heading.text()
                and "Chart glaze"
                in window.durability_triangle_screen.heading.text(),
                window.stull_chart_screen.heading.text(),
            )
            stull = window.chem_panel.current_stull
            triangle_pos = window.chem_panel.current_triangle
            check(
                "the Stull tab shows the chemistry panel's chart",
                stull is not None
                and window.stull_chart_screen.caption.text()
                == format_stull_summary(stull),
                window.stull_chart_screen.caption.text(),
            )
            check(
                "the triangle tab shows the chemistry panel's chart",
                triangle_pos is not None
                and window.durability_triangle_screen.caption.text()
                == format_triangle_summary(triangle_pos),
                window.durability_triangle_screen.caption.text(),
            )
            check(
                "the triangle tab shows the food-safety caveat",
                "food-safety" in window.durability_triangle_screen.notes.toPlainText(),
                window.durability_triangle_screen.notes.toPlainText(),
            )
            window.editor.name_edit.setText("Renamed chart glaze")
            window._on_recipe_changed()
            check(
                "editing the recipe name updates both chart headings",
                "Renamed chart glaze"
                in window.stull_chart_screen.heading.text()
                and "Renamed chart glaze"
                in window.durability_triangle_screen.heading.text(),
                window.stull_chart_screen.heading.text(),
            )
            window.editor.mark_clean()
            window._on_new_recipe()
            check(
                "New recipe clears both chart tabs",
                window.stull_chart_screen.caption.text()
                == "No recipe chemistry yet."
                and window.durability_triangle_screen.caption.text()
                == "No recipe chemistry yet.",
                window.stull_chart_screen.caption.text(),
            )
        finally:
            window.editor.mark_clean()
            window.close()
            app.processEvents()
            window.conn.close()

    print()
    print(f"{len(PASS)} passed, {len(FAIL)} failed")
    for failure in FAIL:
        print(f"  FAILED: {failure}")
    return 0 if not FAIL else 1


if __name__ == "__main__":
    try:
        code = run()
    except Exception:
        traceback.print_exc()
        code = 1
    sys.exit(code)

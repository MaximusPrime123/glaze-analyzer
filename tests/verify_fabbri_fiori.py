"""
Fabbri & Fiori clay classification diagram: chemistry position, ternary
geometry, region membership, database link and the Clay Bodies tab UI.

Run: python tests/verify_fabbri_fiori.py
"""

from __future__ import annotations

import os
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtWidgets import QApplication

from core.chemistry.fabbri_fiori import (
    RED_STONEWARE,
    REGIONS,
    STRUCTURAL_CERAMIC,
    WHITE_STONEWARE,
    FabbriFioriPosition,
    fabbri_fiori_for_recipe,
    fabbri_fiori_position,
    regions_at,
)
from core.chemistry.umf import UMFResult
from core.database import SCHEMA_VERSION, get_connection, init_db
from core.library_archive import export_archive, import_archive
from core.models import (
    ClayBody,
    Material,
    Recipe,
    add_clay_body,
    add_material,
    delete_recipe,
    get_clay_body,
    save_recipe,
    update_clay_body,
)
from core.recipe_files import data_dir
from tests.support import seeded_conn
from ui.clay_bodies_screen import ClayBodiesScreen
from ui.clay_body_dialog import ClayBodyDialog
from ui.fabbri_fiori_geometry import (
    TRIANGLE_HEIGHT,
    composition_to_xy,
    constant_al_line,
    constant_other_line,
    constant_silica_line,
    fabbri_to_xy,
    region_polygon,
)
from ui.fabbri_fiori_widget import FabbriFioriWidget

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


def close(a: float, b: float, tol: float = 1e-6) -> bool:
    return abs(a - b) <= tol


def umf_position(sio2: float, al2o3: float, other: float) -> FabbriFioriPosition:
    umf = UMFResult(
        fired_oxide_wt_pct={
            "SiO2": sio2,
            "Al2O3": al2o3,
            "Fe2O3": other,
        }
    )
    return fabbri_fiori_position(umf)


def test_chemistry() -> None:
    print("== chemistry: regions and positions ==")
    white = umf_position(70.0, 22.0, 8.0)
    check("white sample is in the triangle", white.in_triangle)
    check(
        "white sample percentages normalise",
        close(white.sio2_pct, 70.0) and close(white.al2o3_pct, 22.0) and close(white.other_pct, 8.0),
        f"{white}",
    )
    check(
        "white stoneware sample lands in the white region",
        white.regions == [WHITE_STONEWARE],
        str(white.regions),
    )

    red = umf_position(60.0, 18.0, 22.0)
    check("red stoneware sample lands in the red region", red.regions == [RED_STONEWARE], str(red.regions))

    structural = umf_position(58.0, 26.0, 16.0)
    check(
        "Cambodian-style sample lands in the structural ceramic region",
        structural.regions == [STRUCTURAL_CERAMIC],
        str(structural.regions),
    )

    outside_named = umf_position(75.0, 22.0, 3.0)
    check(
        "a composition far from all fields has no region",
        outside_named.in_triangle and outside_named.regions == [],
        str(outside_named.regions),
    )

    low_silica = umf_position(45.0, 25.0, 30.0)
    check("below 50% SiO2 is outside the truncated triangle", not low_silica.in_triangle)
    check(
        "below 50% SiO2 explains why it is outside",
        any("50%" in warning for warning in low_silica.warnings),
        str(low_silica.warnings),
    )

    empty = fabbri_fiori_position(UMFResult())
    check(
        "an empty analysis produces a warning instead of a point",
        not empty.in_triangle and empty.warnings,
        str(empty.warnings),
    )

    total = white.sio2_pct + white.al2o3_pct + white.other_pct
    check("the three diagram components sum to 100", close(total, 100.0), str(total))
    check(
        "other oxides include every non-Si/Al oxide",
        close(umf_position(70.0, 20.0, 10.0).other_pct, 10.0),
    )
    check(
        "different minor oxides sum into the other-oxides corner",
        fabbri_fiori_position(
            UMFResult(fired_oxide_wt_pct={"SiO2": 60.0, "Al2O3": 20.0, "Fe2O3": 5.0, "K2O": 3.0, "CaO": 12.0})
        ).other_pct
        == 20.0,
    )

    print("== chemistry: region classification ==")
    check("white point matches only white", regions_at(26.0, 7.0) == [WHITE_STONEWARE], str(regions_at(26.0, 7.0)))
    check("red point matches only red", regions_at(19.0, 19.5) == [RED_STONEWARE], str(regions_at(19.0, 19.5)))
    check(
        "structural point matches only structural",
        regions_at(24.5, 16.0) == [STRUCTURAL_CERAMIC],
        str(regions_at(24.5, 16.0)),
    )
    check("all three regions exist with distinct labels", len({region.label for region in REGIONS}) == 3)


def test_geometry() -> None:
    print("== ternary geometry ==")
    check("100% SiO2 is the bottom-left corner", fabbri_to_xy(100, 0, 0) == (0.0, 0.0))
    check("50% SiO2 / 50% Al2O3 is the bottom-right corner", fabbri_to_xy(50, 50, 0) == (1.0, 0.0))
    check(
        "50% SiO2 / 50% other oxides is the top corner",
        fabbri_to_xy(50, 0, 50) == (0.5, TRIANGLE_HEIGHT),
    )
    check(
        "composition_to_xy puts pure Al2O3 at the bottom-right corner",
        composition_to_xy(50, 0) == (1.0, 0.0),
    )
    check(
        "geometry normalises its inputs",
        fabbri_to_xy(70, 22, 8) == fabbri_to_xy(140, 44, 16),
    )
    for region in REGIONS:
        polygon = region_polygon(
            region.center_al2o3,
            region.center_other,
            region.radius_al2o3,
            region.radius_other,
        )
        inside = all(
            -1e-9 <= x <= 1.0 + 1e-9 and -1e-9 <= y <= TRIANGLE_HEIGHT + 1e-9
            for x, y in polygon
        )
        check(f"{region.key} region polygon stays inside the triangle", inside)

    for function, value, label in (
        (constant_al_line, 20.0, "constant Al2O3 line"),
        (constant_other_line, 20.0, "constant other-oxides line"),
        (constant_silica_line, 70.0, "constant SiO2 line"),
    ):
        p1, p2 = function(value)
        check(
            f"{label} has two distinct endpoints inside the triangle",
            p1 != p2
            and all(-1e-9 <= x <= 1.0 + 1e-9 and -1e-9 <= y <= TRIANGLE_HEIGHT + 1e-9 for x, y in (p1, p2)),
            str((p1, p2)),
        )


def test_database_and_archive() -> None:
    print("== database: clay body recipe link ==")
    workdir = Path(tempfile.mkdtemp(prefix="glaze_ff_db_"))
    try:
        legacy_path = workdir / "legacy.db"
        legacy = sqlite3.connect(legacy_path)
        legacy.executescript(
            """
            CREATE TABLE clay_bodies (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL UNIQUE,
                cone_range TEXT DEFAULT '',
                coe REAL,
                notes TEXT DEFAULT '',
                created_at TEXT NOT NULL DEFAULT (datetime('now')),
                updated_at TEXT NOT NULL DEFAULT (datetime('now'))
            );
            INSERT INTO clay_bodies (name, cone_range, coe) VALUES ('Old body', 'cone 6', 60.0);
            PRAGMA user_version = 18;
            """
        )
        legacy.commit()
        legacy.close()

        conn = get_connection(legacy_path)
        try:
            columns = {row[1] for row in conn.execute("PRAGMA table_info(clay_bodies)")}
            check("schema version is at least 19", SCHEMA_VERSION >= 19, str(SCHEMA_VERSION))
            check("migration adds the recipe_id column", "recipe_id" in columns, str(columns))
            old = conn.execute("SELECT * FROM clay_bodies WHERE name = 'Old body'").fetchone()
            check("existing clay body survives and has no recipe", old is not None and old["recipe_id"] is None)

            material_id = add_material(
                conn,
                Material(
                    id=None,
                    name="FF Body Clay",
                    oxide_analysis={
                        "SiO2": 58.0,
                        "Al2O3": 26.0,
                        "Fe2O3": 7.0,
                        "K2O": 4.0,
                        "TiO2": 1.0,
                        "MgO": 2.0,
                        "CaO": 1.0,
                        "Na2O": 1.0,
                    },
                ),
            )
            recipe_id = save_recipe(
                conn,
                Recipe(id=None, name="FF Body Recipe", target_cone="cone 6"),
                [(material_id, 100.0, "percent", False)],
            )
            body_id = add_clay_body(
                conn,
                ClayBody(id=None, name="FF Body", cone_range="cone 6", recipe_id=recipe_id),
            )
            body = get_clay_body(conn, body_id)
            check("clay body stores its recipe link", body is not None and body.recipe_id == recipe_id)

            body.recipe_id = None
            update_clay_body(conn, body)
            check("clay body recipe link can be cleared", get_clay_body(conn, body_id).recipe_id is None)

            body.recipe_id = recipe_id
            update_clay_body(conn, body)
            position = fabbri_fiori_for_recipe(conn, recipe_id)
            check(
                "recipe linked to a clay body lands in the structural region",
                position.in_triangle and STRUCTURAL_CERAMIC in position.regions,
                f"{position}",
            )

            delete_recipe(conn, recipe_id)
            check(
                "deleting the recipe clears the clay body link instead of deleting the body",
                get_clay_body(conn, body_id) is not None and get_clay_body(conn, body_id).recipe_id is None,
            )

            # Archive round trip: the body's recipe link follows the remapped recipe id.
            archive_material = add_material(
                conn,
                Material(
                    id=None,
                    name="FF Archive Clay",
                    oxide_analysis={"SiO2": 64.0, "Al2O3": 20.0, "Fe2O3": 8.0, "K2O": 8.0},
                ),
            )
            archive_recipe = save_recipe(
                conn,
                Recipe(id=None, name="FF Archive Recipe", target_cone="cone 6"),
                [(archive_material, 100.0, "percent", False)],
            )
            archive_body = add_clay_body(conn, ClayBody(id=None, name="FF Archive Body", recipe_id=archive_recipe))
            zip_path = workdir / "ff_archive.zip"
            export_archive(conn, legacy_path, zip_path)
        finally:
            conn.close()

        target = init_db(workdir / "target.db")
        try:
            result = import_archive(target, workdir / "target.db", zip_path)
            check("archive import adds the clay body", result.bodies_added >= 1, str(result))
            row = target.execute(
                """
                SELECT cb.recipe_id, r.name
                FROM clay_bodies cb
                JOIN recipes r ON r.id = cb.recipe_id
                WHERE cb.name = 'FF Archive Body'
                """
            ).fetchone()
            check(
                "archive import remaps the clay body recipe link",
                row is not None and row["name"].startswith("FF Archive Recipe"),
                str(dict(row) if row else None),
            )
            check(
                "imported body recipe points at the new recipe id",
                row is not None and row["recipe_id"] != archive_recipe,
                str(row["recipe_id"] if row else None),
            )
        finally:
            target.close()
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


def test_ui() -> None:
    print("== UI: dialog recipe picker and Clay Bodies diagram ==")
    app = QApplication.instance() or QApplication([])
    conn = seeded_conn("ff_ui")
    try:
        material_id = add_material(
            conn,
            Material(
                id=None,
                name="FF UI Clay",
                oxide_analysis={"SiO2": 58.0, "Al2O3": 26.0, "Fe2O3": 7.0, "K2O": 4.0, "TiO2": 1.0, "MgO": 2.0, "CaO": 1.0, "Na2O": 1.0},
            ),
        )
        recipe_id = save_recipe(
            conn,
            Recipe(id=None, name="FF UI Recipe", target_cone="cone 6"),
            [(material_id, 100.0, "percent", False)],
        )

        dialog = ClayBodyDialog(conn)
        index = dialog.recipe_combo.findData(recipe_id)
        check("dialog lists the saved recipe", index >= 0)
        dialog.recipe_combo.setCurrentIndex(index)
        dialog.name_edit.setText("FF Dialog Body")
        dialog._on_accept()
        check(
            "dialog saves the chosen recipe link",
            dialog.saved_clay_body is not None and dialog.saved_clay_body.recipe_id == recipe_id,
            f"{dialog.saved_clay_body}",
        )
        saved_id = dialog.saved_clay_body.id

        dialog2 = ClayBodyDialog(conn, existing_clay_body=get_clay_body(conn, saved_id))
        check(
            "editing a clay body preselects its recipe",
            dialog2.recipe_combo.currentData() == recipe_id,
            str(dialog2.recipe_combo.currentData()),
        )
        dialog2.close()
        dialog.close()
        add_clay_body(conn, ClayBody(id=None, name="FF No Recipe Body"))

        screen = ClayBodiesScreen(conn)
        screen.resize(520, 760)
        screen.show()
        app.processEvents()
        check(
            "Clay Bodies table shows the recipe name",
            screen.table.item(0, 5).text() == "FF UI Recipe",
            screen.table.item(0, 5).text(),
        )
        check(
            "Clay Bodies table shows a dash when a body has no recipe",
            any(screen.table.item(row, 5).text() == "—" for row in range(screen.table.rowCount())),
        )
        caption = screen.diagram_caption.text()
        check(
            "diagram caption names the clay body and its composition",
            "FF Dialog Body" in caption and "SiO2 58.0%" in caption and "Al2O3 26.0%" in caption,
            caption,
        )
        check("diagram caption names the matching region", STRUCTURAL_CERAMIC in caption, caption)
        chart_image = screen.diagram_chart.grab().toImage()
        colors = {
            chart_image.pixel(x, y)
            for x in range(0, chart_image.width(), 5)
            for y in range(0, chart_image.height(), 5)
        }
        check("the Fabbri and Fiori chart paints at screen size", len(colors) > 3, str(len(colors)))

        screen.diagram_chart.set_position(FabbriFioriPosition())
        empty_image = FabbriFioriWidget()
        empty_image.resize(300, 300)
        empty_colors = empty_image.grab().toImage()
        empty_set = {
            empty_colors.pixel(x, y)
            for x in range(0, empty_colors.width(), 5)
            for y in range(0, empty_colors.height(), 5)
        }
        check("an empty chart still draws the regions and legend", len(empty_set) > 3, str(len(empty_set)))
        empty_image.close()
        screen.close()
    finally:
        conn.close()


def main() -> int:
    test_chemistry()
    test_geometry()
    test_database_and_archive()
    test_ui()
    print()
    print(f"{len(PASS)} passed, {len(FAIL)} failed")
    if FAIL:
        print("\nFAILURES:")
        for name in FAIL:
            print(f"  - {name}")
    return 0 if not FAIL else 1


if __name__ == "__main__":
    sys.exit(main())

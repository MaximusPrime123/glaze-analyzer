"""
Clay body analysis and formulation advice: vitrification, fired colour,
stability, strength, firing window, atmosphere, cone 6 / cone 10 advice,
white-body colour advice, and glaze-fit advice with a picked glaze.

Run: python tests/verify_clay_body_advice.py
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtWidgets import QApplication

from core.chemistry.clay_body_advice import (
    ANALYSIS_SECTION_TITLES,
    analyze_clay_body,
    estimated_cone_range,
    glaze_fit_advice,
)
from core.chemistry.fabbri_fiori import (
    RED_STONEWARE,
    STRUCTURAL_CERAMIC,
    WHITE_STONEWARE,
    fabbri_fiori_for_recipe,
    fabbri_fiori_position,
)
from core.chemistry.umf import UMFResult
from core.models import ClayBody, Material, Recipe, add_clay_body, add_material, save_recipe
from tests.support import seeded_conn
from ui.clay_bodies_screen import ClayBodiesScreen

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


def position(oxides: dict[str, float]):
    return fabbri_fiori_position(UMFResult(fired_oxide_wt_pct=dict(oxides)))


WHITE_OXIDES = {
    "SiO2": 70.0,
    "Al2O3": 22.0,
    "Fe2O3": 0.6,
    "TiO2": 0.2,
    "K2O": 3.5,
    "Na2O": 2.0,
    "CaO": 1.2,
    "MgO": 0.2,
}
RED_OXIDES = {
    "SiO2": 60.0,
    "Al2O3": 18.0,
    "Fe2O3": 9.0,
    "CaO": 5.0,
    "K2O": 4.0,
    "Na2O": 2.0,
    "MgO": 2.0,
}
STRUCTURAL_OXIDES = {
    "SiO2": 58.0,
    "Al2O3": 26.0,
    "Fe2O3": 7.0,
    "K2O": 4.0,
    "TiO2": 1.0,
    "MgO": 2.0,
    "CaO": 1.0,
    "Na2O": 1.0,
}
FIT_BODY_OXIDES = {
    "SiO2": 65.0,
    "Al2O3": 22.0,
    "Fe2O3": 1.0,
    "K2O": 4.0,
    "Na2O": 3.0,
    "CaO": 5.0,
}
HIGH_COE_OXIDES = {"SiO2": 60.0, "Al2O3": 20.0, "Na2O": 20.0}
LOW_COE_OXIDES = {"SiO2": 82.0, "Al2O3": 13.0, "K2O": 5.0}
CLOSE_COE_OXIDES = {"SiO2": 68.0, "Al2O3": 20.0, "K2O": 4.0, "Na2O": 4.0, "CaO": 4.0}


def test_analysis() -> None:
    print("== analysis: white stoneware ==")
    white_pos = position(WHITE_OXIDES)
    check("white sample lands in white stoneware", white_pos.regions == [WHITE_STONEWARE], str(white_pos.regions))
    check("position keeps individual oxide percentages", white_pos.oxide_wt_pct.get("Fe2O3", 0.0) > 0.5, str(white_pos.oxide_wt_pct))
    check("position keeps region keys", white_pos.region_keys == ["white"], str(white_pos.region_keys))
    white = analyze_clay_body(white_pos)
    check("analysis returns the six summary sections", [s.key for s in white.sections] == [k for k, _ in ANALYSIS_SECTION_TITLES])
    by_key = {s.key: s.text for s in white.sections}
    check("vitrification names the white stoneware field", "White stoneware" in by_key["vitrification"], by_key["vitrification"])
    check("low iron gives a light fired colour", "cream" in by_key["fired_colour"].lower() or "white" in by_key["fired_colour"].lower(), by_key["fired_colour"])
    check("white body is described as stable and refractory", "refractory" in by_key["structural_stability"].lower(), by_key["structural_stability"])
    check("high alumina gives good strength", "Good fired strength" in by_key["strength"], by_key["strength"])
    check("firing range is given for the white body", "cone 9-10" in by_key["firing_window"], by_key["firing_window"])
    check("atmosphere mentions grey or blue in reduction", "reduction" in by_key["atmosphere"].lower(), by_key["atmosphere"])
    check("cone 6 advice says the white body needs more flux", "under-vitrified" in white.cone6_advice and "flux" in white.cone6_advice, white.cone6_advice)
    check("cone 10 advice says the flux share is workable", "workable" in white.cone10_advice, white.cone10_advice)
    check("white field gets whiteness advice", white.whiteness_advice is not None and "white" in white.whiteness_advice.lower(), str(white.whiteness_advice))
    check("whiteness advice mentions lowering iron", "Fe2O3" in white.whiteness_advice, str(white.whiteness_advice))
    check("estimated range function agrees with the window text", estimated_cone_range(white_pos) == "cone 9-10 or higher", estimated_cone_range(white_pos))

    print("== analysis: red stoneware ==")
    red_pos = position(RED_OXIDES)
    check("red sample lands in red stoneware", red_pos.regions == [RED_STONEWARE], str(red_pos.regions))
    red = analyze_clay_body(red_pos)
    red_by_key = {s.key: s.text for s in red.sections}
    check("red body vitrification mentions iron as a flux", "Iron acts as a flux" in red_by_key["vitrification"], red_by_key["vitrification"])
    check("high iron gives a red fired colour", "red" in red_by_key["fired_colour"].lower(), red_by_key["fired_colour"])
    check("red body stability warns about overfiring", "slump or warp" in red_by_key["structural_stability"], red_by_key["structural_stability"])
    check("red body atmosphere mentions purple-black or dark brown", "purple-black" in red_by_key["atmosphere"] or "dark brown" in red_by_key["atmosphere"], red_by_key["atmosphere"])
    check("red body cone 6 advice warns it is flux-rich", "flux-rich" in red.cone6_advice, red.cone6_advice)
    check("red body cone 10 advice warns it is flux-rich", "flux-rich" in red.cone10_advice, red.cone10_advice)
    check("red field gets no whiteness advice", red.whiteness_advice is None, str(red.whiteness_advice))
    check("red body estimated range is lower", estimated_cone_range(red_pos) == "cone 4-7", estimated_cone_range(red_pos))

    print("== analysis: structural ceramic and outside fields ==")
    structural_pos = position(STRUCTURAL_OXIDES)
    check("structural sample lands in the Cambodia field", structural_pos.regions == [STRUCTURAL_CERAMIC], str(structural_pos.regions))
    structural = analyze_clay_body(structural_pos)
    structural_by_key = {s.key: s.text for s in structural.sections}
    check("structural vitrification names the field", "Structural ceramic" in structural_by_key["vitrification"], structural_by_key["vitrification"])
    check("structural stability is described as good", "Good stability" in structural_by_key["structural_stability"], structural_by_key["structural_stability"])
    check("structural cone 6 advice says the flux share is workable", "workable" in structural.cone6_advice, structural.cone6_advice)
    check("structural cone 10 advice warns about too much flux", "too flux-rich" in structural.cone10_advice, structural.cone10_advice)
    check("structural field gets no whiteness advice", structural.whiteness_advice is None, str(structural.whiteness_advice))

    outside_pos = position({"SiO2": 75.0, "Al2O3": 22.0, "Fe2O3": 2.0, "K2O": 1.0})
    check("outside sample lands in no named region", outside_pos.in_triangle and outside_pos.regions == [], str(outside_pos.regions))
    outside = analyze_clay_body(outside_pos)
    check("outside sample still gets sections", len(outside.sections) == len(ANALYSIS_SECTION_TITLES))
    check("outside sample says it is outside the named fields", "Outside the named fields" in outside.sections[0].text, outside.sections[0].text)
    check("outside sample gets no whiteness advice", outside.whiteness_advice is None)

    unplaced = analyze_clay_body(fabbri_fiori_position(UMFResult()))
    check("an unplaced clay body gets no sections or advice", unplaced.sections == [] and unplaced.cone6_advice == "")

    whiteness_low = analyze_clay_body(position({"SiO2": 70.0, "Al2O3": 25.0, "Fe2O3": 0.2, "TiO2": 0.1, "K2O": 3.0, "Na2O": 1.7}))
    check(
        "already-white advice says iron and titanium are low",
        whiteness_low.whiteness_advice is not None
        and "very low" in whiteness_low.whiteness_advice.lower()
        and "TiO2 is low" in whiteness_low.whiteness_advice,
        str(whiteness_low.whiteness_advice),
    )


def test_glaze_fit() -> None:
    print("== glaze fit: suggestions from a picked glaze ==")
    conn = seeded_conn("cb_advice")
    try:
        body_material = add_material(conn, Material(id=None, name="Fit Body Clay", oxide_analysis=dict(FIT_BODY_OXIDES)))
        body_recipe = save_recipe(
            conn,
            Recipe(id=None, name="Fit Body Recipe", target_cone="cone 6"),
            [(body_material, 100.0, "percent", False)],
        )
        red_material = add_material(conn, Material(id=None, name="Red Body Clay", oxide_analysis=dict(RED_OXIDES)))
        red_recipe = save_recipe(
            conn,
            Recipe(id=None, name="Red Body Recipe", target_cone="cone 6"),
            [(red_material, 100.0, "percent", False)],
        )
        high_material = add_material(conn, Material(id=None, name="High COE Frit", oxide_analysis=dict(HIGH_COE_OXIDES)))
        high_glaze = save_recipe(
            conn,
            Recipe(id=None, name="High COE Glaze", target_cone="cone 6"),
            [(high_material, 100.0, "percent", False)],
        )
        low_material = add_material(conn, Material(id=None, name="Low COE Glaze Mix", oxide_analysis=dict(LOW_COE_OXIDES)))
        low_glaze = save_recipe(
            conn,
            Recipe(id=None, name="Low COE Glaze", target_cone="cone 6"),
            [(low_material, 100.0, "percent", False)],
        )
        close_material = add_material(conn, Material(id=None, name="Close COE Glaze Mix", oxide_analysis=dict(CLOSE_COE_OXIDES)))
        close_glaze = save_recipe(
            conn,
            Recipe(id=None, name="Close COE Glaze", target_cone="cone 6"),
            [(close_material, 100.0, "percent", False)],
        )
        empty_material = add_material(conn, Material(id=None, name="No Analysis Material", oxide_analysis={}))
        empty_glaze = save_recipe(
            conn,
            Recipe(id=None, name="Empty Glaze", target_cone="cone 6"),
            [(empty_material, 100.0, "percent", False)],
        )

        known_recipe = fabbri_fiori_for_recipe(conn, body_recipe)
        crazing = glaze_fit_advice(conn, body_recipe, None, high_glaze)
        check("crazing advice uses the body COE estimate when none is entered", crazing.body_coe_estimated, str(crazing))
        check("estimated body COE is close to the oxide calculation", abs((crazing.body_coe or 0) - 42.56) < 0.5, str(crazing.body_coe))
        check("high-COE glaze reports crazing risk", crazing.direction == "crazing" and crazing.risk_zone in ("moderate", "high"), f"{crazing.direction} {crazing.risk_zone}")
        check("crazing summary gives both COE numbers and the gap", "42.6" in crazing.summary and "+46.4" in crazing.summary, crazing.summary)
        check("crazing suggestions raise the body COE with flux", any("raise the estimated COE" in s and "flux" in s for s in crazing.suggestions), str(crazing.suggestions))
        check("crazing caveat says the estimate ignores iron oxide", "iron oxide" in crazing.caveat, crazing.caveat)

        shivering = glaze_fit_advice(conn, body_recipe, None, low_glaze, position=known_recipe)
        check("low-COE glaze reports shivering risk", shivering.direction == "shivering", f"{shivering.direction} {shivering.risk_zone}")
        check("shivering suggestions lower the body COE", any("lower the estimated COE" in s for s in shivering.suggestions), str(shivering.suggestions))

        close = glaze_fit_advice(conn, body_recipe, None, close_glaze)
        check("a close COE glaze reports low risk", close.risk_zone == "low", f"{close.risk_zone} diff={close.diff}")
        check("low risk suggestions say no large change is needed", any("No large COE change" in s for s in close.suggestions), str(close.suggestions))

        entered = glaze_fit_advice(conn, body_recipe, 60.0, high_glaze)
        check("entered body COE is used instead of the estimate", not entered.body_coe_estimated and entered.body_coe == 60.0, str(entered.body_coe))
        check("entered COE summary says it is the entered value", "value entered" in entered.summary, entered.summary)
        check("entered COE difference is glaze minus body", entered.diff is not None and abs(entered.diff - (entered.glaze_coe - 60.0)) < 1e-6, str(entered.diff))

        red_crazing = glaze_fit_advice(conn, red_recipe, None, high_glaze)
        check("iron-rich body crazing advice warns it is already flux-rich", any("already flux-rich" in s for s in red_crazing.suggestions), str(red_crazing.suggestions))

        no_analysis = glaze_fit_advice(conn, body_recipe, None, empty_glaze)
        check("a glaze with no oxide analysis says it cannot be compared", "no usable oxide analysis" in no_analysis.summary, no_analysis.summary)
        check("no-analysis result has no suggestions", no_analysis.suggestions == [])
    finally:
        conn.close()


def test_ui() -> None:
    print("== UI: Clay Bodies analysis, cone advice, whiteness and glaze picker ==")
    app = QApplication.instance() or QApplication([])
    conn = seeded_conn("cb_advice_ui")
    try:
        def add_recipe(name: str, oxides: dict[str, float]) -> int:
            material = add_material(conn, Material(id=None, name=f"{name} Material", oxide_analysis=dict(oxides)))
            return save_recipe(
                conn,
                Recipe(id=None, name=name, target_cone="cone 6"),
                [(material, 100.0, "percent", False)],
            )

        white_recipe = add_recipe("White Body Mix", WHITE_OXIDES)
        red_recipe = add_recipe("Red Body Mix", RED_OXIDES)
        high_glaze = add_recipe("High COE Glaze", HIGH_COE_OXIDES)
        low_glaze = add_recipe("Low COE Glaze", LOW_COE_OXIDES)
        add_clay_body(conn, ClayBody(id=None, name="White Body", recipe_id=white_recipe))
        add_clay_body(conn, ClayBody(id=None, name="Red Body", recipe_id=red_recipe))
        add_clay_body(conn, ClayBody(id=None, name="Bare Body"))
        add_clay_body(conn, ClayBody(id=None, name="Entered COE Body", coe=60.0, recipe_id=red_recipe))

        screen = ClayBodiesScreen(conn)
        screen.resize(560, 900)
        screen.show()
        app.processEvents()

        def select(name: str) -> None:
            for row, cb in enumerate(screen._bodies):
                if cb.name == name:
                    screen.table.selectRow(row)
                    app.processEvents()
                    return
            raise AssertionError(f"body not in table: {name}")

        select("White Body")
        check("white body analysis is shown", not screen.analysis_widget.isHidden())
        check("white body placeholder is hidden", screen.analysis_placeholder.isHidden())
        check(
            "vitrification label explains the white field",
            "White stoneware" in screen.analysis_labels["vitrification"].text(),
            screen.analysis_labels["vitrification"].text(),
        )
        check(
            "fired colour label gives a light colour",
            "cream" in screen.analysis_labels["fired_colour"].text().lower()
            or "white" in screen.analysis_labels["fired_colour"].text().lower(),
            screen.analysis_labels["fired_colour"].text(),
        )
        check("whiteness section shows for a white-field body", not screen.whiteness_label.isHidden())
        check("whiteness text gives colour advice", "Fe2O3" in screen.whiteness_label.text(), screen.whiteness_label.text())
        check("cone 6 label gives vitrification advice", "under-vitrified" in screen.cone6_label.text(), screen.cone6_label.text())
        check("cone 10 label gives vitrification advice", "cone 10" in screen.cone10_label.text().lower(), screen.cone10_label.text())
        check("glaze fit widget shows for a placed body", not screen.fit_widget.isHidden())
        check("glaze picker lists saved recipes", screen.glaze_combo.findData(high_glaze) >= 0 and screen.glaze_combo.findData(low_glaze) >= 0)
        check("glaze fit shows a hint before a glaze is picked", "Select a saved glaze" in screen.glaze_fit_label.text(), screen.glaze_fit_label.text())

        screen.glaze_combo.setCurrentIndex(screen.glaze_combo.findData(high_glaze))
        app.processEvents()
        check("picking a glaze computes fit advice", screen._current_glaze_advice is not None)
        check(
            "picked high-COE glaze warns of crazing",
            screen._current_glaze_advice is not None
            and screen._current_glaze_advice.direction == "crazing"
            and "crazing" in screen.glaze_fit_label.text().lower(),
            screen.glaze_fit_label.text(),
        )
        check(
            "picked glaze advice gives a body change suggestion",
            "raise the estimated COE" in screen.glaze_fit_label.text(),
            screen.glaze_fit_label.text(),
        )

        select("Red Body")
        check("red body hides the whiteness section", screen.whiteness_label.isHidden())
        check(
            "red body analysis names the red field",
            "Red stoneware" in screen.analysis_labels["vitrification"].text(),
            screen.analysis_labels["vitrification"].text(),
        )
        check(
            "red body glaze fit keeps the selected glaze",
            screen.glaze_combo.currentData() == high_glaze
            and screen._current_glaze_advice is not None
            and screen._current_glaze_advice.direction == "crazing",
        )
        check(
            "red body crazing advice warns it is flux-rich",
            "already flux-rich" in screen.glaze_fit_label.text(),
            screen.glaze_fit_label.text(),
        )

        select("Entered COE Body")
        check(
            "entered body COE is used for the fit comparison",
            screen._current_glaze_advice is not None
            and screen._current_glaze_advice.body_coe == 60.0
            and "value entered" in screen.glaze_fit_label.text(),
            screen.glaze_fit_label.text(),
        )

        screen.glaze_combo.setCurrentIndex(screen.glaze_combo.findData(low_glaze))
        app.processEvents()
        check(
            "picking a low-COE glaze warns of shivering",
            screen._current_glaze_advice is not None
            and screen._current_glaze_advice.direction == "shivering"
            and "shivering" in screen.glaze_fit_label.text().lower(),
            screen.glaze_fit_label.text(),
        )

        select("Bare Body")
        check("a body with no recipe hides the analysis", screen.analysis_widget.isHidden())
        check("a body with no recipe hides the fit section", screen.fit_widget.isHidden())
        check("a body with no recipe shows the analysis hint", not screen.analysis_placeholder.isHidden() and "linked recipe" in screen.analysis_placeholder.text(), screen.analysis_placeholder.text())

        select("White Body")
        check("returning to a placed body shows analysis again", not screen.analysis_widget.isHidden() and not screen.fit_widget.isHidden())

        screen.close()
    finally:
        conn.close()


def main() -> int:
    test_analysis()
    test_glaze_fit()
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

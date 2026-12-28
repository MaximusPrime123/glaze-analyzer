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
    TRIAL_SWAP,
    TRIAL_TARGET_BODY,
    TRIAL_TARGET_GLAZE,
    analyze_clay_body,
    estimated_cone_range,
    glaze_fit_advice,
    preview_fit_change,
)
from core.chemistry.coe import estimate_coe
from core.chemistry.compatibility import check_glaze_body_compatibility
from core.chemistry.fabbri_fiori import (
    RED_STONEWARE,
    STRUCTURAL_CERAMIC,
    WHITE_STONEWARE,
    fabbri_fiori_for_recipe,
    fabbri_fiori_position,
)
from core.chemistry.umf import UMFResult, compute_umf
from core.clay_body_tests import (
    ABOVE_RANGE,
    BELOW_RANGE,
    IN_RANGE,
    ClayBodyTest,
    add_test,
    cone_relation,
    delete_test,
    list_tests,
    test_log_summary,
    update_test,
)
from core.models import (
    ClayBody,
    Material,
    Recipe,
    add_clay_body,
    add_material,
    get_material,
    get_material_by_name,
    get_recipe,
    save_recipe,
)
from tests.support import seeded_conn
import ui.clay_bodies_screen as clay_bodies_screen_module
from ui.clay_bodies_screen import ClayBodiesScreen
from ui.clay_body_test_dialog import ClayBodyTestDialog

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
        silica = get_material_by_name(conn, "Silica")
        epk = get_material_by_name(conn, "EPK Kaolin")
        neph = get_material_by_name(conn, "Nepheline Syenite")
        swap_body_recipe = save_recipe(
            conn,
            Recipe(id=None, name="Fit Swap Body", target_cone="cone 6"),
            [
                (body_material, 60.0, "percent", False),
                (epk.id, 25.0, "percent", False),
                (silica.id, 15.0, "percent", False),
            ],
        )
        shiver_body_recipe = save_recipe(
            conn,
            Recipe(id=None, name="Fit Shiver Body", target_cone="cone 6"),
            [
                (body_material, 60.0, "percent", False),
                (neph.id, 20.0, "percent", False),
                (epk.id, 20.0, "percent", False),
            ],
        )

        known_recipe = fabbri_fiori_for_recipe(conn, body_recipe)
        crazing = glaze_fit_advice(conn, body_recipe, None, high_glaze)
        check("crazing advice uses the body COE estimate when none is entered", crazing.body_coe_estimated, str(crazing))
        check("estimated body COE is close to the oxide calculation", abs((crazing.body_coe or 0) - 42.56) < 0.5, str(crazing.body_coe))
        check("high-COE glaze reports crazing risk", crazing.direction == "crazing" and crazing.risk_zone in ("moderate", "high"), f"{crazing.direction} {crazing.risk_zone}")
        check("crazing summary gives both COE numbers and the gap", "42.6" in crazing.summary and "+46.4" in crazing.summary, crazing.summary)
        check("crazing suggestions raise the body COE with flux", any("raise the estimated COE" in s and "flux" in s for s in crazing.suggestions), str(crazing.suggestions))
        check("crazing caveat says the estimate ignores iron oxide", "iron oxide" in crazing.caveat, crazing.caveat)
        check(
            "crazing offers a glaze silica trial when the body has no silica or kaolin to swap",
            len(crazing.trials) == 1
            and crazing.trials[0].target == TRIAL_TARGET_GLAZE
            and crazing.trials[0].material_id == silica.id
            and crazing.trials[0].replace_material_id is None
            and abs(crazing.trials[0].amount_pct - 2.0) < 1e-6
            and "add 2.0% Silica to the glaze" in crazing.trials[0].label,
            str(crazing.trials),
        )
        crazing_swap = glaze_fit_advice(conn, swap_body_recipe, None, high_glaze)
        check(
            "crazing offers an equal-weight flux swap when the body has silica",
            len(crazing_swap.trials) == 1
            and crazing_swap.trials[0].target == TRIAL_TARGET_BODY
            and crazing_swap.trials[0].material_id == neph.id
            and crazing_swap.trials[0].replace_material_id == silica.id
            and abs(crazing_swap.trials[0].amount_pct - 2.0) < 1e-6
            and "swap 2.0% Silica for Nepheline Syenite in the clay body" in crazing_swap.trials[0].label,
            str(crazing_swap.trials),
        )
        trial = crazing_swap.trials[0]
        trial_preview = preview_fit_change(
            conn,
            swap_body_recipe,
            None,
            high_glaze,
            trial.target,
            trial.material_id,
            trial.amount_pct,
            replace_material_id=trial.replace_material_id,
        )
        check(
            "the suggested swap trial previews cleanly",
            trial_preview.ok
            and "Trial: swap 2.0% Silica for Nepheline Syenite in the clay body recipe (Fit Swap Body). The recipe total stays the same."
            in trial_preview.summary,
            trial_preview.summary,
        )

        shivering = glaze_fit_advice(conn, body_recipe, None, low_glaze, position=known_recipe)
        check("low-COE glaze reports shivering risk", shivering.direction == "shivering", f"{shivering.direction} {shivering.risk_zone}")
        check("shivering suggestions lower the body COE", any("lower the estimated COE" in s for s in shivering.suggestions), str(shivering.suggestions))
        check(
            "shivering offers a glaze flux trial when the body has no flux to swap",
            len(shivering.trials) == 1
            and shivering.trials[0].target == TRIAL_TARGET_GLAZE
            and shivering.trials[0].material_id == neph.id
            and shivering.trials[0].replace_material_id is None
            and "add 2.0% Nepheline Syenite to the glaze" in shivering.trials[0].label,
            str(shivering.trials),
        )
        shivering_swap = glaze_fit_advice(conn, shiver_body_recipe, None, low_glaze)
        check(
            "shivering offers an equal-weight silica swap when the body has flux",
            len(shivering_swap.trials) == 1
            and shivering_swap.trials[0].target == TRIAL_TARGET_BODY
            and shivering_swap.trials[0].material_id == silica.id
            and shivering_swap.trials[0].replace_material_id == neph.id
            and "swap 2.0% Nepheline Syenite for Silica in the clay body" in shivering_swap.trials[0].label,
            str(shivering_swap.trials),
        )

        close = glaze_fit_advice(conn, body_recipe, None, close_glaze)
        check("a close COE glaze reports low risk", close.risk_zone == "low", f"{close.risk_zone} diff={close.diff}")
        check("low risk suggestions say no large change is needed", any("No large COE change" in s for s in close.suggestions), str(close.suggestions))
        low_close = glaze_fit_advice(
            conn, swap_body_recipe, (close.glaze_coe or 0.0) - 2.0, close_glaze
        )
        check(
            "low-risk advice offers a small equal-weight tuning swap",
            low_close.risk_zone == "low"
            and len(low_close.trials) == 1
            and low_close.trials[0].target == TRIAL_TARGET_BODY
            and low_close.trials[0].material_id == neph.id
            and low_close.trials[0].replace_material_id == silica.id
            and abs(low_close.trials[0].amount_pct - 1.0) < 1e-6
            and "swap 1.0% Silica for Nepheline Syenite in the clay body"
            in low_close.trials[0].label,
            f"{low_close.risk_zone} {low_close.trials}",
        )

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


def test_fit_preview() -> None:
    print("== fit preview: trial flux or silica change ==")
    conn = seeded_conn("cb_preview")
    try:
        body_material = add_material(conn, Material(id=None, name="Preview Body Clay", oxide_analysis=dict(FIT_BODY_OXIDES)))
        body_recipe = save_recipe(
            conn,
            Recipe(id=None, name="Preview Body Recipe", target_cone="cone 6"),
            [(body_material, 100.0, "percent", False)],
        )
        high_material = add_material(conn, Material(id=None, name="Preview High Frit", oxide_analysis=dict(HIGH_COE_OXIDES)))
        high_glaze = save_recipe(
            conn,
            Recipe(id=None, name="Preview High Glaze", target_cone="cone 6"),
            [(high_material, 100.0, "percent", False)],
        )
        silica = get_material_by_name(conn, "Silica")
        flux = get_material_by_name(conn, "Custer Feldspar")
        mixed_material = add_material(conn, Material(id=None, name="Preview Mixed Frit", oxide_analysis=dict(HIGH_COE_OXIDES)))
        mixed_glaze = save_recipe(
            conn,
            Recipe(id=None, name="Preview Mixed Glaze", target_cone="cone 6"),
            [(mixed_material, 80.0, "percent", False), (silica.id, 20.0, "percent", False)],
        )

        body_flux = preview_fit_change(
            conn, body_recipe, None, high_glaze, TRIAL_TARGET_BODY, flux.id, 10.0
        )
        check("body flux trial preview succeeds", body_flux.ok, body_flux.summary)
        check("body flux trial leaves glaze COE unchanged", body_flux.glaze_before == body_flux.glaze_after)
        check(
            "body flux trial raises the estimated body COE",
            body_flux.body_after is not None
            and body_flux.body_before is not None
            and body_flux.body_after > body_flux.body_before,
            f"{body_flux.body_before} -> {body_flux.body_after}",
        )
        check(
            "body flux trial narrows the COE gap",
            body_flux.diff_after is not None
            and body_flux.diff_before is not None
            and body_flux.diff_after < body_flux.diff_before,
            f"{body_flux.diff_before} -> {body_flux.diff_after}",
        )
        check(
            "body flux preview names the body recipe and material",
            "Trial: add 10.0% Custer Feldspar to the clay body recipe (Preview Body Recipe)" in body_flux.summary,
            body_flux.summary,
        )
        check(
            "body flux preview shows both estimated COE lines and fit risk",
            "Glaze COE (estimated):" in body_flux.summary
            and "Body COE (estimated):" in body_flux.summary
            and "Glaze minus body:" in body_flux.summary
            and "Fit risk:" in body_flux.summary,
            body_flux.summary,
        )
        check(
            "body flux preview risk matches the recalculated COE gap",
            body_flux.risk_after
            == check_glaze_body_compatibility(body_flux.glaze_after, body_flux.body_after).risk_zone,
        )
        body_clay = get_material(conn, body_material)
        flux_material = get_material(conn, flux.id)
        before_pos = fabbri_fiori_position(compute_umf([(body_clay, 100.0)]))
        after_pos = fabbri_fiori_position(
            compute_umf([(body_clay, 100.0), (flux_material, 10.0)])
        )
        expected_analysis = (
            "Body analysis: "
            f"SiO2 {before_pos.sio2_pct:.1f}% -> {after_pos.sio2_pct:.1f}% "
            f"({after_pos.sio2_pct - before_pos.sio2_pct:+.1f}), "
            f"Al2O3 {before_pos.al2o3_pct:.1f}% -> {after_pos.al2o3_pct:.1f}% "
            f"({after_pos.al2o3_pct - before_pos.al2o3_pct:+.1f}), "
            f"other oxides {before_pos.other_pct:.1f}% -> {after_pos.other_pct:.1f}% "
            f"({after_pos.other_pct - before_pos.other_pct:+.1f})"
        )
        expected_field = (
            f"Fabbri & Fiori field: {', '.join(before_pos.regions)} -> "
            f"{', '.join(after_pos.regions)}"
        )
        check(
            "body trial preview shows estimated SiO2, Al2O3, and other oxide shifts",
            expected_analysis in body_flux.summary,
            body_flux.summary,
        )
        check(
            "body trial preview shows the Fabbri & Fiori field before and after",
            expected_field in body_flux.summary,
            body_flux.summary,
        )
        check(
            "adding 10% Custer Feldspar does not jump the estimated firing range",
            estimated_cone_range(before_pos) == "cone 6-9"
            and estimated_cone_range(after_pos) == "cone 6-9"
            and "Estimated firing range: cone 6-9 -> cone 6-9" in body_flux.summary,
            body_flux.summary,
        )
        saved_body = get_recipe(conn, body_recipe)
        check(
            "the saved body recipe is not changed by the preview",
            saved_body is not None and len(saved_body.items) == 1 and saved_body.items[0].amount == 100.0,
        )

        glaze_silica = preview_fit_change(
            conn, body_recipe, None, high_glaze, TRIAL_TARGET_GLAZE, silica.id, 50.0
        )
        check("glaze silica trial preview succeeds", glaze_silica.ok, glaze_silica.summary)
        check(
            "glaze silica trial lowers the estimated glaze COE",
            glaze_silica.glaze_after is not None
            and glaze_silica.glaze_before is not None
            and glaze_silica.glaze_after < glaze_silica.glaze_before,
            f"{glaze_silica.glaze_before} -> {glaze_silica.glaze_after}",
        )
        check("glaze silica trial leaves body COE unchanged", glaze_silica.body_before == glaze_silica.body_after)
        check(
            "glaze silica trial moves fit risk from high to moderate crazing",
            glaze_silica.risk_before == "high"
            and glaze_silica.risk_after == "moderate"
            and "high crazing risk -> moderate crazing risk" in glaze_silica.summary,
            glaze_silica.summary,
        )
        check(
            "glaze silica preview names the glaze recipe and material",
            "Trial: add 50.0% Silica to the glaze recipe (Preview High Glaze)" in glaze_silica.summary,
            glaze_silica.summary,
        )
        check(
            "a glaze trial does not show a clay body analysis shift or firing range",
            "Body analysis:" not in glaze_silica.summary
            and "Estimated firing range:" not in glaze_silica.summary,
            glaze_silica.summary,
        )
        saved_glaze = get_recipe(conn, high_glaze)
        check(
            "the saved glaze recipe is not changed by the preview",
            saved_glaze is not None and len(saved_glaze.items) == 1 and saved_glaze.items[0].amount == 100.0,
        )

        removed_silica = preview_fit_change(
            conn, body_recipe, None, mixed_glaze, TRIAL_TARGET_GLAZE, silica.id, -10.0
        )
        check("glaze removal trial succeeds", removed_silica.ok, removed_silica.summary)
        check(
            "removing silica raises the estimated glaze COE",
            removed_silica.glaze_after is not None
            and removed_silica.glaze_before is not None
            and removed_silica.glaze_after > removed_silica.glaze_before,
            f"{removed_silica.glaze_before} -> {removed_silica.glaze_after}",
        )
        check(
            "glaze removal preview says remove from the glaze recipe",
            "Trial: remove 10.0% Silica from the glaze recipe (Preview Mixed Glaze)" in removed_silica.summary,
            removed_silica.summary,
        )
        saved_mixed = get_recipe(conn, mixed_glaze)
        check(
            "the saved mixed glaze still has both materials",
            saved_mixed is not None and len(saved_mixed.items) == 2,
        )

        missing = preview_fit_change(
            conn, body_recipe, None, high_glaze, TRIAL_TARGET_GLAZE, silica.id, -10.0
        )
        check(
            "removing a material not in the recipe is refused",
            not missing.ok and "not in this recipe" in missing.summary,
            missing.summary,
        )
        too_much = preview_fit_change(
            conn, body_recipe, None, mixed_glaze, TRIAL_TARGET_GLAZE, silica.id, -50.0
        )
        check(
            "removing more than the recipe holds is refused with the share",
            not too_much.ok and "only 20.0% of the recipe is Silica" in too_much.summary,
            too_much.summary,
        )

        entered_body = preview_fit_change(
            conn, body_recipe, 60.0, high_glaze, TRIAL_TARGET_BODY, flux.id, 10.0
        )
        check(
            "a body trial with an entered COE previews from recipe estimates and says so",
            entered_body.ok
            and "entered COE of 60.0" in entered_body.summary
            and "Body COE (estimated):" in entered_body.summary,
            entered_body.summary,
        )
        entered_glaze = preview_fit_change(
            conn, body_recipe, 60.0, high_glaze, TRIAL_TARGET_GLAZE, silica.id, 10.0
        )
        check(
            "a glaze trial keeps the entered body COE",
            entered_glaze.ok
            and entered_glaze.body_after == 60.0
            and "Body COE (entered): 60.0 -> 60.0" in entered_glaze.summary,
            entered_glaze.summary,
        )

        no_analysis = add_material(conn, Material(id=None, name="Preview No Analysis", oxide_analysis={}))
        unusable = preview_fit_change(
            conn, body_recipe, None, high_glaze, TRIAL_TARGET_BODY, no_analysis, 2.0
        )
        check(
            "a trial material without oxide analysis is refused",
            not unusable.ok and "no oxide analysis" in unusable.summary,
            unusable.summary,
        )

        print("== fit preview: equal-weight swap ==")
        swap_body = save_recipe(
            conn,
            Recipe(id=None, name="Preview Swap Body", target_cone="cone 6"),
            [
                (body_material, 60.0, "percent", False),
                (silica.id, 40.0, "percent", False),
            ],
        )
        swap = preview_fit_change(
            conn,
            swap_body,
            None,
            high_glaze,
            TRIAL_TARGET_BODY,
            flux.id,
            20.0,
            replace_material_id=silica.id,
        )
        body_clay = get_material(conn, body_material)
        expected_umf = compute_umf([(body_clay, 60.0), (silica, 20.0), (flux, 20.0)])
        expected_body_coe = estimate_coe(expected_umf).coe_x10_7_per_c
        check("body swap preview succeeds", swap.ok, swap.summary)
        check(
            "body swap names the replaced material, flux, and unchanged total",
            "Trial: swap 20.0% Silica for Custer Feldspar in the clay body recipe "
            "(Preview Swap Body). The recipe total stays the same." in swap.summary,
            swap.summary,
        )
        check(
            "body swap raises the estimate using equal weights",
            swap.body_after is not None
            and swap.body_before is not None
            and swap.body_after > swap.body_before
            and abs(swap.body_after - expected_body_coe) < 1e-6,
            f"{swap.body_before} -> {swap.body_after}, expected {expected_body_coe}",
        )
        check("body swap leaves glaze COE unchanged", swap.glaze_before == swap.glaze_after)
        swap_before_pos = fabbri_fiori_position(
            compute_umf([(body_clay, 60.0), (silica, 40.0)])
        )
        swap_after_pos = fabbri_fiori_position(
            compute_umf([(body_clay, 60.0), (silica, 20.0), (flux, 20.0)])
        )
        check(
            "a silica-to-flux swap shows lower SiO2 and more other oxides",
            swap_after_pos.sio2_pct < swap_before_pos.sio2_pct
            and swap_after_pos.other_pct > swap_before_pos.other_pct
            and f"SiO2 {swap_before_pos.sio2_pct:.1f}% -> {swap_after_pos.sio2_pct:.1f}%"
            in swap.summary
            and f"other oxides {swap_before_pos.other_pct:.1f}% -> {swap_after_pos.other_pct:.1f}%"
            in swap.summary,
            swap.summary,
        )
        check(
            "a silica-to-flux swap shows a lower estimated firing range",
            estimated_cone_range(swap_before_pos) == "cone 9-10 or higher"
            and estimated_cone_range(swap_after_pos) == "cone 8-10"
            and "Estimated firing range: cone 9-10 or higher -> cone 8-10"
            in swap.summary,
            swap.summary,
        )
        saved_swap_body = get_recipe(conn, swap_body)
        check(
            "the saved swap body recipe is not changed",
            saved_swap_body is not None
            and sorted(item.amount for item in saved_swap_body.items) == [40.0, 60.0],
        )

        glaze_swap = preview_fit_change(
            conn,
            swap_body,
            None,
            mixed_glaze,
            TRIAL_TARGET_GLAZE,
            flux.id,
            10.0,
            replace_material_id=silica.id,
        )
        check("glaze swap preview succeeds", glaze_swap.ok, glaze_swap.summary)
        check(
            "glaze swap replaces silica with flux at equal weight",
            glaze_swap.glaze_after is not None
            and glaze_swap.glaze_before is not None
            and glaze_swap.glaze_after > glaze_swap.glaze_before,
            f"{glaze_swap.glaze_before} -> {glaze_swap.glaze_after}",
        )
        check("glaze swap leaves body COE unchanged", glaze_swap.body_before == glaze_swap.body_after)
        check(
            "glaze swap names the glaze recipe and unchanged total",
            "Trial: swap 10.0% Silica for Custer Feldspar in the glaze recipe "
            "(Preview Mixed Glaze). The recipe total stays the same." in glaze_swap.summary,
            glaze_swap.summary,
        )
        saved_swap_glaze = get_recipe(conn, mixed_glaze)
        check(
            "the saved swap glaze recipe is not changed",
            saved_swap_glaze is not None
            and sorted(item.amount for item in saved_swap_glaze.items) == [20.0, 80.0],
        )

        same = preview_fit_change(
            conn,
            swap_body,
            None,
            high_glaze,
            TRIAL_TARGET_BODY,
            silica.id,
            10.0,
            replace_material_id=silica.id,
        )
        check(
            "swapping a material for itself is refused",
            not same.ok and "choose a different material to swap in" in same.summary,
            same.summary,
        )
        too_much_swap = preview_fit_change(
            conn,
            swap_body,
            None,
            mixed_glaze,
            TRIAL_TARGET_GLAZE,
            flux.id,
            50.0,
            replace_material_id=silica.id,
        )
        check(
            "swapping out more than the recipe holds is refused with the share",
            not too_much_swap.ok
            and "cannot replace 50.0% Silica: only 20.0% of the recipe is Silica" in too_much_swap.summary,
            too_much_swap.summary,
        )
        missing_swap = preview_fit_change(
            conn,
            body_recipe,
            None,
            high_glaze,
            TRIAL_TARGET_GLAZE,
            flux.id,
            10.0,
            replace_material_id=silica.id,
        )
        check(
            "swapping out a material not in the recipe is refused",
            not missing_swap.ok and "the material to replace is not in this recipe" in missing_swap.summary,
            missing_swap.summary,
        )
    finally:
        conn.close()


def test_clay_body_tests() -> None:
    print("== clay body test log ==")
    conn = seeded_conn("cb_test_log")
    try:
        material_id = add_material(
            conn, Material(id=None, name="Log Body Material", oxide_analysis=dict(WHITE_OXIDES))
        )
        recipe_id = save_recipe(
            conn,
            Recipe(id=None, name="Log Body Recipe", target_cone="cone 10"),
            [(material_id, 100.0, "percent", False)],
        )
        body_id = add_clay_body(conn, ClayBody(id=None, name="Log Body", recipe_id=recipe_id))
        bare_id = add_clay_body(conn, ClayBody(id=None, name="Bare Log Body"))
        estimated = estimated_cone_range(
            fabbri_fiori_position(compute_umf([(get_material(conn, material_id), 100.0)]))
        )
        check("white log body estimates cone 9-10 or higher", estimated == "cone 9-10 or higher", estimated)
        check("a cone below the estimate is marked below", cone_relation("cone 6", estimated) == BELOW_RANGE)
        check("a cone inside the estimate is marked in range", cone_relation("cone 10", estimated) == IN_RANGE)
        check("a cone above a closed range is marked above", cone_relation("cone 10", "cone 6-9") == ABOVE_RANGE)
        check("a cone at or above an open-ended range stays in range", cone_relation("cone 12", estimated) == IN_RANGE)
        check("no cone relation is given for unknown text", cone_relation("low", estimated) == "")

        test_10 = ClayBodyTest(
            id=None,
            clay_body_id=body_id,
            cone="cone 10",
            water_absorption=2.0,
            fired_shrinkage=8.0,
            density=2.30,
            strength=35.0,
        )
        test_6 = ClayBodyTest(
            id=None,
            clay_body_id=body_id,
            cone="cone 6",
            water_absorption=12.0,
            fired_shrinkage=4.0,
            density=1.90,
            strength=12.0,
        )
        id_10 = add_test(conn, test_10)
        id_6 = add_test(conn, test_6)
        tests = list_tests(conn, body_id)
        check(
            "tests are listed from coolest to hottest cone",
            [test.cone for test in tests] == ["cone 6", "cone 10"],
            str([test.cone for test in tests]),
        )
        stored = tests[-1]
        check(
            "a saved test keeps its cone and readings",
            stored.id == id_10
            and stored.cone == "cone 10"
            and stored.water_absorption == 2.0
            and stored.fired_shrinkage == 8.0
            and stored.density == 2.30
            and stored.strength == 35.0,
            str(stored),
        )
        check(
            "the test summary compares each cone with the estimate",
            test_log_summary(tests, estimated)
            == "Estimated firing range: cone 9-10 or higher. "
            "Tests: cone 6 (below estimated range), cone 10 (in estimated range).",
            test_log_summary(tests, estimated),
        )
        check(
            "the summary without an estimate asks for a recipe",
            "Link a recipe" in test_log_summary(tests, ""),
            test_log_summary(tests, ""),
        )
        check(
            "the summary with a linked recipe and no estimate says the recipe has no range",
            "linked recipe has no estimated firing range" in test_log_summary(tests, "", has_recipe=True)
            and "Link a recipe" not in test_log_summary(tests, "", has_recipe=True),
            test_log_summary(tests, "", has_recipe=True),
        )
        check(
            "the summary with an estimate and no tests says so",
            test_log_summary([], estimated)
            == "Estimated firing range: cone 9-10 or higher. No tests logged yet.",
            test_log_summary([], estimated),
        )

        for label, invalid, fragment in (
            ("blank cone", ClayBodyTest(id=None, clay_body_id=body_id, cone="", strength=20.0), "Enter the cone"),
            ("unknown cone", ClayBodyTest(id=None, clay_body_id=body_id, cone="warm", strength=20.0), "not recognized"),
            ("no readings", ClayBodyTest(id=None, clay_body_id=body_id, cone="cone 6"), "at least one"),
            (
                "absorption over 100%",
                ClayBodyTest(id=None, clay_body_id=body_id, cone="cone 6", water_absorption=120.0),
                "between 0 and 100",
            ),
            (
                "zero density",
                ClayBodyTest(id=None, clay_body_id=body_id, cone="cone 6", density=0.0),
                "greater than 0",
            ),
            (
                "negative strength",
                ClayBodyTest(id=None, clay_body_id=body_id, cone="cone 6", strength=-1.0),
                "cannot be negative",
            ),
            (
                "missing body",
                ClayBodyTest(id=None, clay_body_id=9999, cone="cone 6", strength=20.0),
                "saved clay body",
            ),
        ):
            try:
                add_test(conn, invalid)
                rejected = False
                message = ""
            except ValueError as exc:
                rejected = True
                message = str(exc)
            check(f"invalid test is refused: {label}", rejected and fragment in message, message)

        update_test(
            conn,
            ClayBodyTest(
                id=id_6,
                clay_body_id=body_id,
                cone="cone 7",
                water_absorption=10.0,
                fired_shrinkage=5.0,
                density=2.0,
                strength=18.0,
            ),
        )
        tests = list_tests(conn, body_id)
        edited = next((test for test in tests if test.id == id_6), None)
        check(
            "editing a test keeps its id and changes the cone and readings",
            edited is not None
            and edited.cone == "cone 7"
            and edited.water_absorption == 10.0
            and edited.fired_shrinkage == 5.0
            and edited.density == 2.0
            and edited.strength == 18.0,
            str(edited),
        )
        check(
            "edited tests stay sorted by cone",
            [test.cone for test in tests] == ["cone 7", "cone 10"],
            str([test.cone for test in tests]),
        )
        try:
            update_test(
                conn,
                ClayBodyTest(id=9999, clay_body_id=body_id, cone="cone 7", strength=10.0),
            )
            rejected = False
            message = ""
        except ValueError as exc:
            rejected = True
            message = str(exc)
        check(
            "editing a missing test is refused",
            rejected and "no longer in the log" in message,
            message,
        )

        delete_test(conn, id_6)
        check(
            "deleting a test leaves the other test",
            [test.id for test in list_tests(conn, body_id)] == [id_10],
        )
        add_test(conn, ClayBodyTest(id=None, clay_body_id=bare_id, cone="cone 6", strength=10.0))
        conn.execute("DELETE FROM clay_bodies WHERE id = ?", (bare_id,))
        conn.commit()
        check("deleting a clay body deletes its test log", list_tests(conn, bare_id) == [])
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
        silica = get_material_by_name(conn, "Silica")
        epk = get_material_by_name(conn, "EPK Kaolin")
        neph = get_material_by_name(conn, "Nepheline Syenite")
        fit_clay = add_material(
            conn, Material(id=None, name="Fit Body Clay Material", oxide_analysis=dict(FIT_BODY_OXIDES))
        )
        swap_recipe = save_recipe(
            conn,
            Recipe(id=None, name="Swap Body Mix", target_cone="cone 6"),
            [
                (fit_clay, 60.0, "percent", False),
                (epk.id, 25.0, "percent", False),
                (silica.id, 15.0, "percent", False),
            ],
        )
        white_id = add_clay_body(conn, ClayBody(id=None, name="White Body", recipe_id=white_recipe))
        add_clay_body(conn, ClayBody(id=None, name="Swap Body", recipe_id=swap_recipe))
        add_clay_body(conn, ClayBody(id=None, name="Red Body", recipe_id=red_recipe))
        bare_id = add_clay_body(conn, ClayBody(id=None, name="Bare Body"))
        add_clay_body(conn, ClayBody(id=None, name="Entered COE Body", coe=60.0, recipe_id=red_recipe))
        add_test(
            conn,
            ClayBodyTest(
                id=None,
                clay_body_id=white_id,
                cone="cone 6",
                water_absorption=12.0,
                fired_shrinkage=4.0,
                density=1.90,
                strength=12.0,
            ),
        )
        add_test(
            conn,
            ClayBodyTest(
                id=None,
                clay_body_id=white_id,
                cone="cone 10",
                water_absorption=2.0,
                fired_shrinkage=8.0,
                density=2.30,
                strength=35.0,
            ),
        )
        add_test(
            conn,
            ClayBodyTest(id=None, clay_body_id=bare_id, cone="cone 6", water_absorption=5.0),
        )

        dialog = ClayBodyTestDialog(conn, white_id, "White Body")
        dialog.cone_edit.setText("cone 8")
        dialog.water_absorption_edit.setText("4.5")
        dialog.fired_shrinkage_edit.setText("7,0")
        dialog.strength_edit.setText("25")
        dialog._on_accept()
        check(
            "the test dialog saves a partial reading",
            dialog.saved_test is not None
            and dialog.saved_test.cone == "cone 8"
            and dialog.saved_test.water_absorption == 4.5
            and dialog.saved_test.fired_shrinkage == 7.0
            and dialog.saved_test.density is None
            and dialog.saved_test.strength == 25.0,
            str(dialog.saved_test),
        )
        if dialog.saved_test is not None and dialog.saved_test.id is not None:
            delete_test(conn, dialog.saved_test.id)
        dialog.close()
        bad_dialog = ClayBodyTestDialog(conn, white_id, "White Body")
        bad_dialog.cone_edit.setText("cone 6")
        bad_dialog._on_accept()
        check(
            "the test dialog rejects a reading with no measurements",
            bad_dialog.saved_test is None
            and not bad_dialog.error_label.isHidden()
            and "at least one" in bad_dialog.error_label.text(),
            bad_dialog.error_label.text(),
        )
        bad_dialog.close()

        white_tests = list_tests(conn, white_id)
        edit_row = next(test for test in white_tests if test.cone == "cone 6")
        edit_dialog = ClayBodyTestDialog(conn, white_id, "White Body", test=edit_row)
        check(
            "the edit dialog pre-fills the saved row",
            edit_dialog.windowTitle().startswith("Edit Clay Body Test")
            and edit_dialog.cone_edit.text() == "cone 6"
            and edit_dialog.water_absorption_edit.text() == "12.0"
            and edit_dialog.fired_shrinkage_edit.text() == "4.0"
            and edit_dialog.density_edit.text() == "1.9"
            and edit_dialog.strength_edit.text() == "12.0",
            edit_dialog.cone_edit.text(),
        )
        edit_dialog.cone_edit.setText("cone 7")
        edit_dialog.water_absorption_edit.setText("10.0")
        edit_dialog._on_accept()
        check(
            "the edit dialog updates the same row and keeps two tests",
            edit_dialog.saved_test is not None
            and edit_dialog.saved_test.id == edit_row.id
            and len(list_tests(conn, white_id)) == 2
            and edit_dialog.saved_test.cone == "cone 7"
            and edit_dialog.saved_test.water_absorption == 10.0,
            str(edit_dialog.saved_test),
        )
        update_test(conn, edit_row)  # put the fixture row back for the screen checks
        edit_dialog.close()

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
        check("test log shows for the selected body", not screen.test_log_widget.isHidden())
        check(
            "test log lists entries from cool to hot with readings",
            screen.test_log_table.rowCount() == 2
            and screen.test_log_table.item(0, 0).text() == "cone 6"
            and screen.test_log_table.item(1, 0).text() == "cone 10"
            and [screen.test_log_table.item(0, column).text() for column in range(1, 5)]
            == ["12.0", "4.0", "1.90", "12.0"]
            and [screen.test_log_table.item(1, column).text() for column in range(1, 5)]
            == ["2.0", "8.0", "2.30", "35.0"],
            str([[screen.test_log_table.item(row, column).text() for column in range(5)] for row in range(screen.test_log_table.rowCount())]),
        )
        check(
            "test log compares cones with the estimated firing range",
            "Estimated firing range: cone 9-10 or higher" in screen.test_log_summary.text()
            and "cone 6 (below estimated range)" in screen.test_log_summary.text()
            and "cone 10 (in estimated range)" in screen.test_log_summary.text(),
            screen.test_log_summary.text(),
        )
        check(
            "edit and delete tests wait for a selected row",
            not screen.edit_test_button.isEnabled()
            and not screen.delete_test_button.isEnabled(),
        )
        screen.test_log_table.selectRow(0)
        app.processEvents()
        check(
            "selecting a test enables edit and delete",
            screen.edit_test_button.isEnabled() and screen.delete_test_button.isEnabled(),
        )
        screen.test_log_table.clearSelection()
        app.processEvents()

        original_dialog_class = clay_bodies_screen_module.ClayBodyTestDialog

        class AutoEditDialog(original_dialog_class):
            def exec(self):
                self.cone_edit.setText("cone 11")
                self.water_absorption_edit.setText("1.5")
                self._on_accept()
                return 1

        clay_bodies_screen_module.ClayBodyTestDialog = AutoEditDialog
        try:
            screen.test_log_table.selectRow(0)
            app.processEvents()
            screen._on_edit_test_clicked()
        finally:
            clay_bodies_screen_module.ClayBodyTestDialog = original_dialog_class
        check(
            "editing a row from the test log updates and re-sorts it",
            screen.test_log_table.rowCount() == 2
            and screen.test_log_table.item(0, 0).text() == "cone 10"
            and screen.test_log_table.item(1, 0).text() == "cone 11"
            and screen.test_log_table.item(1, 1).text() == "1.5"
            and "cone 11 (in estimated range)" in screen.test_log_summary.text(),
            screen.test_log_summary.text(),
        )
        update_test(conn, edit_row)  # restore the fixture row
        screen._update_diagram()
        app.processEvents()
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

        check(
            "trial preview hint mentions adding, removing, and swapping",
            "adding, removing, or swapping a material" in screen.preview_hint.text(),
            screen.preview_hint.text(),
        )
        check(
            "preview material list includes flux and silica materials with analysis",
            screen.preview_material_combo.findText("Silica") >= 0
            and screen.preview_material_combo.findText("Custer Feldspar") >= 0,
        )
        check(
            "preview asks for a material before showing a trial",
            "Choose a material" in screen.preview_label.text(),
            screen.preview_label.text(),
        )
        screen.preview_material_combo.setCurrentIndex(screen.preview_material_combo.findText("Silica"))
        app.processEvents()
        check(
            "choosing silica previews a trial on the body recipe",
            "Trial: add 2.0% Silica to the clay body recipe (White Body Mix)" in screen.preview_label.text()
            and "Body COE (estimated):" in screen.preview_label.text()
            and "Body analysis:" in screen.preview_label.text()
            and "Fabbri & Fiori field:" in screen.preview_label.text()
            and "Estimated firing range:" in screen.preview_label.text()
            and "Preview only: the recipe is not changed." in screen.preview_label.text(),
            screen.preview_label.text(),
        )

        screen.preview_target_combo.setCurrentIndex(screen.preview_target_combo.findData(TRIAL_TARGET_GLAZE))
        screen.preview_amount_spin.setValue(50.0)
        app.processEvents()
        check(
            "glaze silica trial previews a lower glaze COE and keeps the body COE",
            "Trial: add 50.0% Silica to the glaze recipe (High COE Glaze)" in screen.preview_label.text()
            and "Glaze COE (estimated): 89.0 -> 61.1 (-27.9)" in screen.preview_label.text()
            and "Body COE (estimated): 30.7 -> 30.7 (+0.0)" in screen.preview_label.text()
            and "Fit risk:" in screen.preview_label.text()
            and "Body analysis:" not in screen.preview_label.text(),
            screen.preview_label.text(),
        )

        screen.preview_direction_combo.setCurrentIndex(screen.preview_direction_combo.findData(-1))
        app.processEvents()
        check(
            "a removal that is not in the glaze says so in the preview",
            "not in this recipe" in screen.preview_label.text(),
            screen.preview_label.text(),
        )
        check(
            "the replace list is hidden for add and remove",
            screen.preview_replace_widget.isHidden(),
        )
        screen.preview_target_combo.setCurrentIndex(screen.preview_target_combo.findData(TRIAL_TARGET_BODY))
        screen.preview_direction_combo.setCurrentIndex(screen.preview_direction_combo.findData(TRIAL_SWAP))
        screen.preview_amount_spin.setValue(2.0)
        app.processEvents()
        check(
            "swap shows the replace list for the body recipe",
            not screen.preview_replace_widget.isHidden()
            and screen.preview_material_label.text() == "With:"
            and screen.preview_replace_combo.findText("White Body Mix Material") >= 0,
        )
        screen.preview_replace_combo.setCurrentIndex(
            screen.preview_replace_combo.findText("White Body Mix Material")
        )
        app.processEvents()
        check(
            "choosing a material to replace shows an equal-weight swap preview",
            "Trial: swap 2.0% White Body Mix Material for Silica in the clay body recipe "
            "(White Body Mix). The recipe total stays the same." in screen.preview_label.text()
            and "Glaze minus body:" in screen.preview_label.text(),
            screen.preview_label.text(),
        )
        screen.preview_target_combo.setCurrentIndex(screen.preview_target_combo.findData(TRIAL_TARGET_GLAZE))
        app.processEvents()
        check(
            "swap replace list follows the selected glaze recipe",
            screen.preview_replace_combo.findText("High COE Glaze Material") >= 0
            and screen.preview_replace_combo.findText("White Body Mix Material") == -1,
        )
        screen.preview_direction_combo.setCurrentIndex(screen.preview_direction_combo.findData(1))
        screen.preview_target_combo.setCurrentIndex(screen.preview_target_combo.findData(TRIAL_TARGET_BODY))
        screen.preview_amount_spin.setValue(2.0)
        app.processEvents()

        select("Swap Body")
        check(
            "crazing advice offers a one-click swap suggestion",
            not screen.fit_trial_button.isHidden()
            and "swap 2.0% Silica for Nepheline Syenite in the clay body"
            in screen.fit_trial_button.text(),
            screen.fit_trial_button.text(),
        )
        screen.fit_trial_button.click()
        app.processEvents()
        check(
            "the fit suggestion fills a swap in the trial preview",
            screen.preview_target_combo.currentData() == TRIAL_TARGET_BODY
            and screen.preview_direction_combo.currentData() == TRIAL_SWAP
            and abs(screen.preview_amount_spin.value() - 2.0) < 1e-6
            and screen.preview_material_combo.currentData() == neph.id
            and screen.preview_replace_combo.currentData() == silica.id
            and not screen.preview_replace_widget.isHidden()
            and "Trial: swap 2.0% Silica for Nepheline Syenite in the clay body recipe "
            "(Swap Body Mix). The recipe total stays the same." in screen.preview_label.text(),
            screen.preview_label.text(),
        )
        screen.preview_direction_combo.setCurrentIndex(screen.preview_direction_combo.findData(1))
        screen.preview_target_combo.setCurrentIndex(screen.preview_target_combo.findData(TRIAL_TARGET_BODY))
        screen.preview_amount_spin.setValue(2.0)
        screen.preview_material_combo.setCurrentIndex(screen.preview_material_combo.findText("Silica"))
        app.processEvents()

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
        check(
            "preview follows the selected body recipe",
            "clay body recipe (Red Body Mix)" in screen.preview_label.text()
            and "Body COE (estimated):" in screen.preview_label.text(),
            screen.preview_label.text(),
        )

        select("Entered COE Body")
        check(
            "entered body COE is used for the fit comparison",
            screen._current_glaze_advice is not None
            and screen._current_glaze_advice.body_coe == 60.0
            and "value entered" in screen.glaze_fit_label.text(),
            screen.glaze_fit_label.text(),
        )
        screen.preview_target_combo.setCurrentIndex(screen.preview_target_combo.findData(TRIAL_TARGET_GLAZE))
        app.processEvents()
        check(
            "preview keeps the entered body COE for a glaze trial",
            "Body COE (entered): 60.0 -> 60.0" in screen.preview_label.text(),
            screen.preview_label.text(),
        )
        screen.preview_target_combo.setCurrentIndex(screen.preview_target_combo.findData(TRIAL_TARGET_BODY))
        app.processEvents()
        check(
            "preview explains that a body trial uses the recipe estimate",
            "entered COE of 60.0" in screen.preview_label.text()
            and "Body COE (estimated):" in screen.preview_label.text(),
            screen.preview_label.text(),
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
        check("test log stays visible for a body with no recipe", not screen.test_log_widget.isHidden() and screen.test_log_table.rowCount() == 1)
        check(
            "test log without a recipe asks for a recipe to compare",
            "Link a recipe" in screen.test_log_summary.text(),
            screen.test_log_summary.text(),
        )
        screen.test_log_table.selectRow(0)
        app.processEvents()
        check(
            "selecting a test enables edit and delete",
            screen.edit_test_button.isEnabled() and screen.delete_test_button.isEnabled(),
        )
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
    test_fit_preview()
    test_clay_body_tests()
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

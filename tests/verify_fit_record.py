"""
Predicted fit versus recorded outcome: the app checks whether its own COE
warnings were right, and says plainly where the prediction came from.

Why this suite exists: compatibility warnings were an estimate nobody ever
compared with the fired tile, and the data to do it (clay body, fired revision,
recorded defects) was already there. This suite pins the two things that make
the comparison trustworthy: a prediction is taken from the fired revision's
frozen chemistry when it has one, and an empty defect list is never counted as
a successful prediction.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtWidgets import QApplication

from support import seeded_conn

from core.fit_record import (
    AGREES,
    BASIS_ESTIMATED,
    BASIS_MEASURED,
    DISAGREES,
    SOURCE_CURRENT,
    SOURCE_FROZEN,
    UNKNOWN,
    agreement_summary,
    body_warnings,
    firing_history_warnings,
    firing_warnings,
    fit_history,
    format_coe_used,
    format_prediction,
    outcome_matches,
    predicted_risk,
    recorded_direction,
)
from core.models import (
    ClayBody,
    FiringTest,
    Recipe,
    add_clay_body,
    add_firing_test,
    list_firing_tests,
    list_materials,
    list_recipe_revisions,
    save_recipe,
)
from core.test_records import TestRecord, add_record
from ui.fit_record_panel import FitRecordPanel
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


app = QApplication.instance() or QApplication([])

conn = seeded_conn("fit_record")
try:
    materials = [m for m in list_materials(conn) if m.oxide_analysis and m.loi is not None][:3]
    recipe_id = save_recipe(
        conn,
        Recipe(
            id=None,
            name="Fit record glaze",
            target_cone="6",
            notes="",
            amount_unit="percent",
            batch_weight=1000.0,
            batch_weight_unit="g",
            tags="fit",
        ),
        [(m.id, [50.0, 30.0, 20.0][i], "percent", False) for i, m in enumerate(materials)],
    )
    revision = list_recipe_revisions(conn, recipe_id)[0]
    glaze_coe = revision.snapshot["chemistry"]["coe_x10_7"]

    crazy_body_id = add_clay_body(conn, ClayBody(id=None, name="Crazy body", coe=glaze_coe - 25.0))
    low_body_id = add_clay_body(conn, ClayBody(id=None, name="Matched body", coe=glaze_coe - 5.0))
    shiver_body_id = add_clay_body(conn, ClayBody(id=None, name="Shiver body", coe=glaze_coe + 25.0))

    def fire(day: str, body_id, defects, revision_id=revision.id):
        return add_firing_test(
            conn,
            FiringTest(
                id=None,
                recipe_id=recipe_id,
                date_fired=day,
                cone_fired="6",
                defects=defects,
                clay_body_id=body_id,
                recipe_revision_id=revision_id,
            ),
        )

    crazed_id = fire("2026-01-01", crazy_body_id, ["Crazing"])
    quiet_id = fire("2026-01-02", crazy_body_id, [])
    low_disagree_id = fire("2026-01-03", low_body_id, ["Crazing"])
    shivered_id = fire("2026-01-04", shiver_body_id, ["Shivering"])
    no_body_id = fire("2026-01-05", None, ["Crazing"])
    no_revision_id = fire("2026-01-06", low_body_id, ["Pinholing"], revision_id=None)

    firings = {ft.id: ft for ft in list_firing_tests(conn, recipe_id)}

    print("== the prediction comes from the revision that was fired ==")
    risk = predicted_risk(conn, firings[crazed_id])
    check("a firing with a body and a frozen revision predicts", risk.ok, str(risk))
    check("the prediction is the frozen COE", risk.coe == glaze_coe, f"{risk.coe} vs {glaze_coe}")
    check("it says so", risk.source == SOURCE_FROZEN, risk.source)
    check("the zone is high", risk.zone == "high", risk.zone)
    check("the direction is crazing", risk.direction == "crazing", str(risk.direction))
    check(
        "the body is named for the reader",
        risk.body_name == "Crazy body",
        str(risk.body_name),
    )
    check(
        "it carries the compatibility caveat",
        any("estimate" in warning.lower() or "always confirm" in warning.lower() for warning in risk.warnings),
        str(risk.warnings),
    )

    print("== agreement needs a recorded fit defect ==")
    check("crazing recorded where crazing was warned agrees", outcome_matches(risk, ["Crazing"]) == AGREES, outcome_matches(risk, ["Crazing"]))
    check("an unrelated defect is not comparable", outcome_matches(risk, ["Pinholing"]) == UNKNOWN, outcome_matches(risk, ["Pinholing"]))
    check("no defects recorded is not comparable", outcome_matches(risk, []) == UNKNOWN, outcome_matches(risk, []))
    shiver_risk = predicted_risk(conn, firings[shivered_id])
    check("a shivering warning with shivering recorded agrees", outcome_matches(shiver_risk, ["Shivering"]) == AGREES, outcome_matches(shiver_risk, ["Shivering"]))
    check("the opposite fit defect disagrees", outcome_matches(risk, ["Shivering"]) == DISAGREES, outcome_matches(risk, ["Shivering"]))
    low_risk = predicted_risk(conn, firings[low_disagree_id])
    check("the matched body predicts low risk", low_risk.zone == "low", low_risk.zone)
    check(
        "crazing recorded despite a low-risk prediction disagrees",
        outcome_matches(low_risk, ["Crazing"]) == DISAGREES,
        outcome_matches(low_risk, ["Crazing"]),
    )
    check(
        "defect matching is stem-based, since Shivering is free text",
        recorded_direction(["Other: heavy shivering at the rim"]) == "shivering",
        str(recorded_direction(["Other: heavy shivering at the rim"])),
    )

    print("== missing information is reported, never invented ==")
    no_body = predicted_risk(conn, firings[no_body_id])
    check("a firing with no body cannot be predicted", not no_body.ok and no_body.zone == UNKNOWN, str(no_body))
    check("and says why", any("No clay body" in warning for warning in no_body.warnings), str(no_body.warnings))
    current = predicted_risk(conn, firings[no_revision_id])
    check("an unrecorded revision uses today's library", current.source == SOURCE_CURRENT, current.source)
    check("and admits it", any("today's material analyses" in warning for warning in current.warnings), str(current.warnings))
    check("it still predicts from the recorded body", current.ok and current.zone == "low", str(current.zone))

    print("== history and counts ==")
    history = fit_history(conn, recipe_id)
    check("one row per firing", len(history) == 6, str(len(history)))
    check("newest firing first", history[0].firing.id == no_revision_id, str(history[0].firing.id))
    summary = agreement_summary(conn, recipe_id)
    check("agreements are counted", summary.totals[AGREES] == 2, str(summary.totals))
    check("disagreements are counted", summary.totals[DISAGREES] == 1, str(summary.totals))
    check("incomparable firings are counted separately", summary.totals[UNKNOWN] == 3, str(summary.totals))
    check("every firing lands in exactly one bucket", sum(summary.totals.values()) == 6, str(summary.totals))
    check(
        "the summary carries its caveat",
        "not a statistical prediction" in summary.caveat,
        summary.caveat,
    )
    check("the low-risk row is in the low zone", "low" in summary.by_zone, str(sorted(summary.by_zone)))
    library_summary = agreement_summary(conn)
    check(
        "the library-wide summary covers this recipe's firings",
        library_summary.totals[AGREES] >= summary.totals[AGREES],
        str(library_summary.totals),
    )
    check("a prediction formats for a table", format_prediction(risk) == "high · crazing", format_prediction(risk))

    print("== the same pair failing before is surfaced ==")
    warnings = body_warnings(conn, recipe_id, crazy_body_id)
    check("prior crazing on this body is reported", any("crazed" in w for w in warnings), str(warnings))
    check(
        "the warning says it is the user's own history",
        any("not a statistical prediction" in w for w in warnings),
        str(warnings),
    )
    check(
        "excluding this firing removes the warning",
        body_warnings(conn, recipe_id, crazy_body_id, exclude_firing_id=crazed_id) == [],
        str(body_warnings(conn, recipe_id, crazy_body_id, exclude_firing_id=crazed_id)),
    )
    low_warnings = body_warnings(conn, recipe_id, low_body_id)
    check(
        "a failure the COE comparison did not expect says so",
        any("even though" in w for w in low_warnings),
        str(low_warnings),
    )
    check("a body that has not failed reports nothing", body_warnings(conn, recipe_id, 999999) == [], "")

    print("== a frozen revision with no usable COE says so ==")
    frozen_snapshot = json.loads(json.dumps(revision.snapshot))
    frozen_snapshot["chemistry"] = {"coe_x10_7": None}
    for material_data in frozen_snapshot.get("materials", {}).values():
        material_data["oxide_analysis"] = {}
    conn.execute(
        "UPDATE recipe_revisions SET snapshot = ? WHERE id = ?",
        (json.dumps(frozen_snapshot), revision.id),
    )
    conn.commit()
    unusable_id = fire("2026-01-06", low_body_id, [])
    unusable_firing = next(
        ft for ft in list_firing_tests(conn, recipe_id) if ft.id == unusable_id
    )
    unusable_risk = predicted_risk(conn, unusable_firing)
    check(
        "a frozen revision with no usable COE is reported as such",
        unusable_risk.source == SOURCE_CURRENT
        and any("no usable COE estimate" in warning for warning in unusable_risk.warnings)
        and not any("No recorded revision" in warning for warning in unusable_risk.warnings),
        str(unusable_risk.warnings),
    )
    conn.execute("DELETE FROM firing_tests WHERE id = ?", (unusable_id,))
    conn.commit()

    print("== a legacy revision is labelled as recomputed ==")
    snapshot = json.loads(
        conn.execute(
            "SELECT snapshot FROM recipe_revisions WHERE id = ?", (revision.id,)
        ).fetchone()["snapshot"]
    )
    stripped = {k: v for k, v in snapshot.items() if k not in ("materials", "chemistry")}
    conn.execute(
        "UPDATE recipe_revisions SET snapshot = ? WHERE id = ?",
        (json.dumps(stripped), revision.id),
    )
    conn.commit()
    legacy_id = fire("2026-01-07", low_body_id, ["Pinholing"])
    legacy_firing = next(ft for ft in list_firing_tests(conn, recipe_id) if ft.id == legacy_id)
    legacy_risk = predicted_risk(conn, legacy_firing)
    check("an unfrozen revision is recomputed", legacy_risk.source == SOURCE_CURRENT, legacy_risk.source)
    check(
        "and says the revision predates frozen chemistry",
        any("predates frozen chemistry" in warning for warning in legacy_risk.warnings),
        str(legacy_risk.warnings),
    )

    print("== a measured COE takes over the fit check ==")
    measured_materials = [
        m for m in list_materials(conn) if m.oxide_analysis and m.loi is not None
    ][:3]
    measured_recipe_id = save_recipe(
        conn,
        Recipe(
            id=None,
            name="Measured COE glaze",
            target_cone="6",
            notes="",
            amount_unit="percent",
            batch_weight=1000.0,
            batch_weight_unit="g",
            tags="fit",
        ),
        [
            (m.id, [60.0, 25.0, 15.0][i], "percent", False)
            for i, m in enumerate(measured_materials)
        ],
    )
    measured_revision = list_recipe_revisions(conn, measured_recipe_id)[0]
    estimated = measured_revision.snapshot["chemistry"]["coe_x10_7"]
    measured_body_id = add_clay_body(
        conn, ClayBody(id=None, name="Measured COE body", coe=estimated - 5.0)
    )
    measured_firing_id = add_firing_test(
        conn,
        FiringTest(
            id=None,
            recipe_id=measured_recipe_id,
            date_fired="2026-03-01",
            cone_fired="6",
            defects=["Crazing"],
            clay_body_id=measured_body_id,
            recipe_revision_id=measured_revision.id,
        ),
    )
    measured_firing = next(
        ft for ft in list_firing_tests(conn, measured_recipe_id) if ft.id == measured_firing_id
    )
    estimate_risk = predicted_risk(conn, measured_firing)
    check(
        "without a measurement the estimate is used",
        estimate_risk.coe_basis == BASIS_ESTIMATED,
        estimate_risk.coe_basis,
    )
    check(
        "the estimate is the frozen value",
        estimate_risk.coe == estimated,
        f"{estimate_risk.coe} vs {estimated}",
    )
    check("the estimated pair is low risk", estimate_risk.zone == "low", estimate_risk.zone)
    warnings_before = body_warnings(conn, measured_recipe_id, measured_body_id)
    check(
        "before a measurement, a low-risk failure reads as unexpected",
        any("even though" in warning for warning in warnings_before),
        str(warnings_before),
    )

    measured_value = estimated + 25.0
    add_record(
        conn,
        TestRecord(
            id=None,
            recipe_id=measured_recipe_id,
            test_type="measured_coe",
            date_tested="2026-03-05",
            result="measured",
            value=measured_value,
            unit="×10⁻⁷/°C",
            method="dilatometer",
            firing_test_id=measured_firing_id,
        ),
    )
    # An unsupported-unit record can still arrive from an older database or an
    # archive import. It must never be read as if it were in the app's COE unit.
    conn.execute(
        """
        INSERT INTO test_records
            (recipe_id, test_type, date_tested, result, value, unit, method, notes)
        VALUES (?, 'measured_coe', ?, 'measured', ?, ?, '', '')
        """,
        (measured_recipe_id, "2026-03-06", 200.0, "in/in/°F"),
    )
    conn.commit()
    measured_risk = predicted_risk(conn, measured_firing)
    check(
        "the measured COE replaces the estimate",
        abs(measured_risk.coe - measured_value) < 1e-9,
        f"{measured_risk.coe} vs {measured_value}",
    )
    check(
        "the estimate is still kept beside it",
        measured_risk.estimated_coe == estimated,
        f"{measured_risk.estimated_coe} vs {estimated}",
    )
    check(
        "the risk says it used the measurement",
        measured_risk.coe_basis == BASIS_MEASURED,
        measured_risk.coe_basis,
    )
    check(
        "the measurement changes the risk zone",
        measured_risk.zone == "high" and measured_risk.direction == "crazing",
        f"{measured_risk.zone} / {measured_risk.direction}",
    )
    check(
        "the warning names both values",
        any("measured COE" in warning and "instead" in warning for warning in measured_risk.warnings),
        str(measured_risk.warnings),
    )
    check(
        "the measured path does not call the glaze COE an estimate",
        not any("itself an estimate" in warning for warning in measured_risk.warnings),
        str(measured_risk.warnings),
    )
    check(
        "the table names the measured value",
        format_coe_used(measured_risk) == f"measured {measured_value:g}",
        format_coe_used(measured_risk),
    )
    check(
        "the recorded crazing now agrees",
        outcome_matches(measured_risk, ["Crazing"]) == AGREES,
        outcome_matches(measured_risk, ["Crazing"]),
    )
    check(
        "an unsupported-unit reading leaves the valid measurement in use",
        abs(measured_risk.coe - measured_value) < 1e-9,
        f"{measured_risk.coe} vs {measured_value}",
    )
    check(
        "the warning names the ignored unit and the accepted units",
        any(
            "in/in/°F" in warning and "not used" in warning and "ppm/°C" in warning
            for warning in measured_risk.warnings
        ),
        str(measured_risk.warnings),
    )
    warnings_after = body_warnings(conn, measured_recipe_id, measured_body_id)
    check(
        "the measured value stops the failure being called unexpected",
        any("crazed" in warning for warning in warnings_after)
        and not any("even though" in warning for warning in warnings_after),
        str(warnings_after),
    )

    print("== a ppm/°C measurement is converted, not ignored ==")
    ppm_value = measured_value
    add_record(
        conn,
        TestRecord(
            id=None,
            recipe_id=measured_recipe_id,
            test_type="measured_coe",
            date_tested="2026-03-07",
            result="measured",
            value=ppm_value / 10.0,
            unit="ppm/°C",
            method="dilatometer",
            firing_test_id=measured_firing_id,
        ),
    )
    converted_risk = predicted_risk(conn, measured_firing)
    check(
        "a ppm/°C measurement is converted and used",
        converted_risk.coe_basis == BASIS_MEASURED
        and abs(converted_risk.coe - ppm_value) < 1e-9,
        f"basis={converted_risk.coe_basis} coe={converted_risk.coe} expected={ppm_value}",
    )
    check(
        "the warning says the ppm/°C reading was converted",
        any(
            "converted from" in warning
            and "ppm/°C" in warning
            and f"{ppm_value:g}" in warning
            for warning in converted_risk.warnings
        ),
        str(converted_risk.warnings),
    )
    check(
        "the measured value carries the conversion note",
        "converted from" in converted_risk.measured_conversion_note
        and "ppm/°C" in converted_risk.measured_conversion_note,
        converted_risk.measured_conversion_note,
    )
    check(
        "the table names the converted measured value",
        format_coe_used(converted_risk) == f"measured {ppm_value:g}",
        format_coe_used(converted_risk),
    )
    conversion_panel = FitRecordPanel()
    conversion_panel.set_context(conn, measured_recipe_id)
    conversion_item = conversion_panel.table.item(0, 2)
    check(
        "the panel tooltip notes the ppm/°C conversion",
        conversion_item is not None
        and "converted from" in conversion_item.toolTip()
        and "ppm/°C" in conversion_item.toolTip(),
        conversion_item.toolTip() if conversion_item is not None else "missing",
    )
    conversion_panel.close()

    replacement_value = estimated + 30.0
    add_record(
        conn,
        TestRecord(
            id=None,
            recipe_id=measured_recipe_id,
            test_type="measured_coe",
            date_tested="2026-03-10",
            result="measured",
            value=replacement_value,
            unit="×10⁻⁷/°C",
            method="dilatometer",
            firing_test_id=measured_firing_id,
        ),
    )
    replacement_risk = predicted_risk(conn, measured_firing)
    check(
        "a newer valid measurement replaces the old one",
        abs(replacement_risk.coe - replacement_value) < 1e-9,
        f"{replacement_risk.coe} vs {replacement_value}",
    )
    check(
        "the old converted record is not named when a newer valid reading is used",
        not any(
            "ppm/°C" in warning or "converted from" in warning
            for warning in replacement_risk.warnings
        ),
        str(replacement_risk.warnings),
    )

    print("== the panel renders without a live database ==")
    empty_panel = FitRecordPanel()
    check("an empty panel has no rows", empty_panel.row_count() == 0, str(empty_panel.row_count()))
    check("and explains itself", "Select a recipe" in empty_panel.summary_label.text(), empty_panel.summary_label.text())

    panel = FitRecordPanel()
    panel.set_context(conn, recipe_id)
    check("the panel shows one row per firing", panel.row_count() == 7, str(panel.row_count()))
    check(
        "the panel shows the agreement line",
        "agree" in panel.summary_label.text() and "disagree" in panel.summary_label.text(),
        panel.summary_label.text(),
    )
    check(
        "the table has a COE-used column",
        panel.table.horizontalHeaderItem(2).text() == "COE used",
        panel.table.horizontalHeaderItem(2).text()
        if panel.table.horizontalHeaderItem(2)
        else "missing",
    )
    check(
        "the prediction column names the direction",
        panel.table.item(0, 3) is not None and "·" in panel.table.item(0, 3).text()
        or panel.table.item(0, 3).text() == "low",
        panel.table.item(0, 3).text() if panel.table.item(0, 3) else "missing",
    )
    check(
        "the newest row is the newest firing",
        panel.table.item(0, 0).text() == "2026-01-07",
        panel.table.item(0, 0).text() if panel.table.item(0, 0) else "missing",
    )

    panel.resize(900, 520)
    panel.show()
    app.processEvents()
    fit_layout = table_state(panel.table)
    panel.hide()
    check(
        "the fit table keeps one-line rows with every cell readable",
        len(fit_layout["row_heights"]) == 1
        and not panel.table.wordWrap()
        and fit_layout["cells"] == panel.table.rowCount() * 6
        and fit_layout["tooltips_present"],
        str(fit_layout),
    )
    panel.set_context(None, None)
    check("clearing the context empties the panel", panel.row_count() == 0, str(panel.row_count()))
    panel.close()

    measured_panel = FitRecordPanel()
    measured_panel.set_context(conn, measured_recipe_id)
    check(
        "the panel shows the measured COE in the used column",
        measured_panel.table.item(0, 2) is not None
        and measured_panel.table.item(0, 2).text().startswith("measured"),
        measured_panel.table.item(0, 2).text() if measured_panel.table.item(0, 2) else "missing",
    )
    check(
        "the panel keeps the estimate in its tooltip",
        measured_panel.table.item(0, 2) is not None
        and "Estimated" in measured_panel.table.item(0, 2).toolTip(),
        measured_panel.table.item(0, 2).toolTip() if measured_panel.table.item(0, 2) else "missing",
    )
    measured_panel.close()
    empty_panel.close()

    print("== saving a firing warns when this pairing failed before ==")
    from ui.firing_test_dialog import FiringTestDialog

    def dialog_for(body_id):
        dialog = FiringTestDialog(conn, recipe_id)
        index = dialog.clay_body_combo.findData(body_id)
        assert index >= 0, f"body {body_id} not offered"
        dialog.clay_body_combo.setCurrentIndex(index)
        return dialog

    refused = dialog_for(crazy_body_id)
    asked: list[list[str]] = []
    refused.confirm_previous_failure = lambda warnings: (asked.append(list(warnings)), False)[1]
    before = len(list_firing_tests(conn, recipe_id))
    refused.date_edit.setText("2026-02-01")
    refused._on_accept()
    check(
        "declining the warning writes no firing",
        refused.saved_test is None and len(list_firing_tests(conn, recipe_id)) == before,
        f"saved={refused.saved_test!r} count={len(list_firing_tests(conn, recipe_id))} before={before}",
    )
    check(
        "the warning is asked with the body and the earlier date",
        bool(asked) and "Crazy body" in asked[0][0] and "2026-01-01" in asked[0][0],
        str(asked),
    )
    refused.close()

    accepted = dialog_for(crazy_body_id)
    accepted.confirm_previous_failure = lambda warnings: True
    accepted.date_edit.setText("2026-02-02")
    accepted._on_accept()
    check(
        "accepting the warning still saves",
        accepted.saved_test is not None,
        str(accepted.saved_test),
    )
    check(
        "the saved firing records the body",
        accepted.saved_test is not None and accepted.saved_test.clay_body_id == crazy_body_id,
        str(accepted.saved_test.clay_body_id) if accepted.saved_test else "no test",
    )
    accepted.close()

    fresh_body_id = add_clay_body(conn, ClayBody(id=None, name="Fresh body"))
    untouched = dialog_for(fresh_body_id)
    prompts: list[list[str]] = []
    untouched.confirm_previous_failure = lambda warnings: (prompts.append(list(warnings)), True)[1]
    untouched.date_edit.setText("2026-02-03")
    untouched._on_accept()
    check(
        "a pairing with no history is not interrupted",
        untouched.saved_test is not None and prompts == [],
        f"saved={untouched.saved_test!r} prompts={prompts}",
    )
    untouched.close()

    crazed_firing = next(ft for ft in list_firing_tests(conn, recipe_id) if ft.id == crazed_id)
    editing = FiringTestDialog(conn, recipe_id, existing_test=crazed_firing)
    self_prompts: list[list[str]] = []
    editing.confirm_previous_failure = lambda warnings: (self_prompts.append(list(warnings)), True)[1]
    editing.notes_edit.setPlainText("edited, not re-failed")
    editing._on_accept()
    check(
        "editing the failed firing does not warn about itself",
        editing.saved_test is not None and self_prompts == [],
        f"saved={editing.saved_test!r} prompts={self_prompts}",
    )
    check(
        "the edit still lands",
        editing.saved_test is not None and editing.saved_test.notes == "edited, not re-failed",
        str(editing.saved_test.notes) if editing.saved_test else "no test",
    )
    editing.close()

    print("== a firing saved without a body says fit cannot be checked ==")
    bodyless_recipe_id = save_recipe(
        conn,
        Recipe(
            id=None,
            name="Bodyless fit glaze",
            target_cone="6",
            notes="",
            amount_unit="percent",
            batch_weight=1000.0,
            batch_weight_unit="g",
            tags="fit",
        ),
        [],
    )
    add_firing_test(
        conn,
        FiringTest(
            id=None,
            recipe_id=bodyless_recipe_id,
            date_fired="2026-03-02",
            cone_fired="6",
        ),
    )
    bodyless_firing = list_firing_tests(conn, bodyless_recipe_id)[0]
    no_body_warnings = firing_warnings(conn, bodyless_firing)
    check(
        "a firing with no body warns that its fit cannot be checked",
        any("No clay body" in warning for warning in no_body_warnings),
        str(no_body_warnings),
    )
    check(
        "the missing body is not shown as a past failure",
        firing_history_warnings(conn, bodyless_firing) == [],
        str(firing_history_warnings(conn, bodyless_firing)),
    )
    check(
        "a firing with a body still gets the past-failure warnings",
        any("crazed" in warning for warning in firing_warnings(conn, firings[quiet_id])),
        str(firing_warnings(conn, firings[quiet_id])),
    )
    bodyless_panel = FitRecordPanel()
    bodyless_panel.set_context(conn, bodyless_recipe_id)
    check(
        "the fit panel shows the warning for a firing with no body",
        bodyless_panel.warnings_label.isVisibleTo(bodyless_panel)
        and "No clay body" in bodyless_panel.warnings_label.text(),
        bodyless_panel.warnings_label.text(),
    )
    bodyless_panel.close()
    bodyless_dialog = FiringTestDialog(conn, bodyless_recipe_id)
    check(
        "the firing dialog shows the warning while no body is picked",
        bodyless_dialog.clay_body_note.isVisibleTo(bodyless_dialog)
        and "No clay body" in bodyless_dialog.clay_body_note.text(),
        bodyless_dialog.clay_body_note.text(),
    )
    bodyless_dialog.clay_body_combo.setCurrentIndex(
        bodyless_dialog.clay_body_combo.findData(low_body_id)
    )
    check(
        "picking a body hides the warning",
        not bodyless_dialog.clay_body_note.isVisibleTo(bodyless_dialog),
    )
    bodyless_dialog.close()

    save_dialog = FiringTestDialog(conn, bodyless_recipe_id)
    no_body_prompts: list[list[str]] = []
    save_dialog.confirm_previous_failure = lambda ws: (
        no_body_prompts.append(list(ws)),
        True,
    )[1]
    save_dialog.date_edit.setText("2026-03-03")
    save_dialog._on_accept()
    check(
        "saving without a body does not ask 'save anyway'",
        save_dialog.saved_test is not None and no_body_prompts == [],
        f"saved={save_dialog.saved_test!r} prompts={no_body_prompts}",
    )
    save_dialog.close()
finally:
    conn.close()

total = len(passed) + len(failures)
print(f"\n{len(passed)} passed, {len(failures)} failed")
if failures:
    print("FAILURES:")
    for name in failures:
        print(f"  - {name}")
sys.exit(1 if failures else 0)

"""
Physical test records (acid leaching, thermal shock, dishwasher, cutlery,
freeze/thaw, measured COE) for a glaze.

Run: python tests/verify_test_records.py
"""

from __future__ import annotations

import os
import re
import sys
import tempfile
from datetime import date
from pathlib import Path

# Must be set before PySide6 is imported.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parent.parent
TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(TESTS))

from PySide6.QtWidgets import QApplication, QMessageBox as RealQMessageBox

from core.fit_record import estimated_coe_for_recipe
from core.models import (
    FiringTest,
    Recipe,
    add_firing_test,
    delete_firing_test,
    delete_recipe,
    list_materials,
    save_recipe,
)
from core.test_report import physical_test_report_html
from core.test_records import (
    COE_UNIT,
    TEST_TYPES,
    TestRecord,
    add_record,
    coe_unit_matches,
    delete_record,
    format_record,
    get_record,
    latest_measured_coe,
    latest_measured_coe_unit_problem,
    list_records,
    summarize,
    test_type_description,
    test_type_label,
    update_record,
    validate_record,
)
from support import pdf_page_count, pdf_page_size, seeded_conn
from ui_dialog_support import Reporter

import ui.test_records_dialog as test_records_dialog
from ui.test_records_dialog import TestRecordFormDialog, TestRecordsDialog


class FakeBox:
    """Records warnings and answers delete questions without a modal box."""

    StandardButton = RealQMessageBox.StandardButton
    warnings: list[tuple[str, str]] = []
    questions: list[tuple[str, str]] = []
    answer = RealQMessageBox.StandardButton.Yes

    @classmethod
    def reset(cls, answer=RealQMessageBox.StandardButton.Yes) -> None:
        cls.warnings = []
        cls.questions = []
        cls.answer = answer

    @classmethod
    def warning(cls, _parent, title, text, *_args, **_kwargs):
        cls.warnings.append((title, text))
        return cls.StandardButton.Ok

    @classmethod
    def question(cls, _parent, title, text, *_args, **_kwargs):
        cls.questions.append((title, text))
        return cls.answer


def make_recipe(conn, name: str) -> int:
    material = list_materials(conn)[0]
    return save_recipe(
        conn,
        Recipe(id=None, name=name, target_cone="cone 6"),
        [(material.id, 100.0, "percent", False)],
    )


def record(recipe_id: int, **kwargs) -> TestRecord:
    base = dict(
        id=None,
        recipe_id=recipe_id,
        test_type="leach_acid",
        date_tested="2026-11-01",
        result="pass",
        method="24 h in 4% acetic acid",
    )
    base.update(kwargs)
    return TestRecord(**base)


def main() -> int:
    app = QApplication.instance() or QApplication([])
    conn = seeded_conn("test_records")
    reporter = Reporter()
    check = reporter.check

    recipe_id = make_recipe(conn, "Physical Test Glaze")
    other_recipe_id = make_recipe(conn, "Other Glaze")
    firing_id = add_firing_test(
        conn,
        FiringTest(id=None, recipe_id=recipe_id, date_fired="2026-11-02", cone_fired="6"),
    )
    other_firing_id = add_firing_test(
        conn,
        FiringTest(id=None, recipe_id=other_recipe_id, date_fired="2026-11-03"),
    )

    # =====================================================================
    print("== test types ==")
    # =====================================================================
    keys = {entry["key"] for entry in TEST_TYPES}
    check(
        "the fixed type list covers the functional-ware checks",
        {"leach_acid", "thermal_shock", "dishwasher", "cutlery_marking", "freeze_thaw", "measured_coe", "other"} <= keys,
        str(sorted(keys)),
    )
    check("a known type has a plain label", test_type_label("thermal_shock") == "Thermal shock")
    check(
        "a known type has an explanation",
        "cycles" in test_type_description("freeze_thaw").lower(),
        test_type_description("freeze_thaw"),
    )
    check("an unknown type falls back to Other test", test_type_label("nope") == "Other test")

    # =====================================================================
    print("== validation ==")
    # =====================================================================
    check("a complete record validates", validate_record(conn, record(recipe_id)) == [])
    check(
        "a missing type is refused",
        any("test type" in problem for problem in validate_record(conn, record(recipe_id, test_type=""))),
        str(validate_record(conn, record(recipe_id, test_type=""))),
    )
    check(
        "a missing result is refused",
        any("result" in problem for problem in validate_record(conn, record(recipe_id, result=""))),
    )
    check(
        "an unknown result is refused",
        any("Result" in problem for problem in validate_record(conn, record(recipe_id, result="maybe"))),
    )
    check(
        "a measured COE without a number is refused",
        any(
            "number" in problem
            for problem in validate_record(
                conn, record(recipe_id, test_type="measured_coe", result="measured", value=None)
            )
        ),
    )
    check(
        "a measured COE of zero is refused",
        any(
            "greater than 0" in problem
            for problem in validate_record(
                conn, record(recipe_id, test_type="measured_coe", result="measured", value=0.0)
            )
        ),
    )
    wrong_unit_problems = validate_record(
        conn,
        record(
            recipe_id,
            test_type="measured_coe",
            result="measured",
            value=62.5,
            unit="ppm/°C",
        ),
    )
    check(
        "a measured COE in another unit is refused",
        any("unit" in problem.lower() and COE_UNIT in problem for problem in wrong_unit_problems),
        str(wrong_unit_problems),
    )
    check(
        "the refusal names the required unit",
        any(COE_UNIT in problem for problem in wrong_unit_problems),
        str(wrong_unit_problems),
    )
    variant_problems = validate_record(
        conn,
        record(
            recipe_id,
            test_type="measured_coe",
            result="measured",
            value=62.5,
            unit="x10^-7 / degC",
        ),
    )
    check(
        "a common spelling of the COE unit is accepted",
        variant_problems == [],
        str(variant_problems),
    )
    check("the canonical COE unit is recognized", coe_unit_matches(COE_UNIT))
    check("a common COE unit spelling is recognized", coe_unit_matches("x10^-7/°C"))
    check("a different expansion unit is not recognized", not coe_unit_matches("ppm/°C"))
    check(
        "a negative measured value is refused",
        any("negative" in problem for problem in validate_record(conn, record(recipe_id, value=-1.0))),
    )
    check(
        "a firing from another recipe is refused",
        any(
            "different recipe" in problem
            for problem in validate_record(conn, record(recipe_id, firing_test_id=other_firing_id))
        ),
    )

    # =====================================================================
    print("== CRUD and ordering ==")
    # =====================================================================
    old_id = add_record(
        conn, record(recipe_id, date_tested="2026-01-05", notes="old", firing_test_id=firing_id)
    )
    new_id = add_record(
        conn,
        record(
            recipe_id,
            test_type="measured_coe",
            result="measured",
            date_tested="2026-03-10",
            value=62.5,
            unit="×10⁻⁷/°C",
            method="dilatometer",
        ),
    )
    rows = list_records(conn, recipe_id)
    check("both records were stored", len(rows) == 2, str(len(rows)))
    check("newest test date comes first", rows[0].id == new_id, f"first={rows[0].id}")
    check("the linked firing survives the round-trip", rows[1].firing_test_id == firing_id)

    stored = get_record(conn, old_id)
    check(
        "a stored record keeps its method and notes",
        stored is not None and stored.method.startswith("24 h") and stored.notes == "old",
        f"{stored!r}",
    )
    stored.result = "Fail"
    stored.notes = "edge lost colour"
    update_record(conn, stored)
    changed = get_record(conn, old_id)
    check(
        "an edit updates the same row",
        changed is not None and changed.result == "fail" and changed.notes == "edge lost colour",
        f"{changed!r}",
    )
    check(
        "format_record names the test and result",
        "Acid leaching" in format_record(changed) and "Fail" in format_record(changed),
        format_record(changed),
    )

    summary = summarize(conn, recipe_id)
    check("the summary counts every record", summary.total == 2, summary.text())
    check("the summary counts the failure", summary.failed == 1, summary.text())
    check(
        "the summary reports the latest measured COE",
        summary.latest_coe == 62.5 and summary.latest_coe_date == "2026-03-10",
        summary.text(),
    )
    check("the summary reads in plain language", "1 fail" in summary.text(), summary.text())

    # =====================================================================
    print("== measured COE lookup ==")
    # =====================================================================
    lookup_recipe = make_recipe(conn, "Measured COE Lookup")
    lookup_firing = add_firing_test(
        conn,
        FiringTest(id=None, recipe_id=lookup_recipe, date_fired="2026-04-01"),
    )
    add_record(
        conn,
        record(
            lookup_recipe,
            test_type="measured_coe",
            result="measured",
            date_tested="2026-01-01",
            value=50.0,
            unit="×10⁻⁷/°C",
            firing_test_id=lookup_firing,
        ),
    )
    linked_measure = add_record(
        conn,
        record(
            lookup_recipe,
            test_type="measured_coe",
            result="measured",
            date_tested="2026-02-01",
            value=55.0,
            unit="×10⁻⁷/°C",
            firing_test_id=lookup_firing,
        ),
    )
    newer_measure = add_record(
        conn,
        record(
            lookup_recipe,
            test_type="measured_coe",
            result="measured",
            date_tested="2026-03-01",
            value=60.0,
            unit="×10⁻⁷/°C",
        ),
    )
    add_record(
        conn,
        record(lookup_recipe, date_tested="2026-04-01"),
    )
    # Simulate a record imported before unit validation existed. It must not be
    # treated as if it were in the app's COE unit.
    conn.execute(
        """
        INSERT INTO test_records
            (recipe_id, test_type, date_tested, result, value, unit, method, notes)
        VALUES (?, 'measured_coe', ?, 'measured', ?, ?, '', '')
        """,
        (lookup_recipe, "2026-05-01", 70.0, "ppm/°C"),
    )
    conn.commit()
    linked = latest_measured_coe(conn, lookup_recipe, lookup_firing)
    check(
        "a measurement linked to the firing wins",
        linked is not None and linked.id == linked_measure,
        f"{linked.id if linked else None} vs {linked_measure}",
    )
    fallback = latest_measured_coe(conn, lookup_recipe)
    check(
        "the newest measurement is the fallback",
        fallback is not None and fallback.id == newer_measure,
        f"{fallback.id if fallback else None} vs {newer_measure}",
    )
    check(
        "a non-measured test is not used as a COE",
        fallback is not None and fallback.test_type == "measured_coe",
        fallback.test_type if fallback else "None",
    )
    unit_problem = latest_measured_coe_unit_problem(conn, lookup_recipe)
    check(
        "a newer reading in another unit is not used",
        fallback is not None and fallback.id == newer_measure,
        f"{fallback.id if fallback else None} vs {newer_measure}",
    )
    check(
        "the ignored reading is reported",
        unit_problem is not None and unit_problem.unit == "ppm/°C",
        str(unit_problem),
    )
    check(
        "a newer wrong-unit reading is still reported beside the used measurement",
        latest_measured_coe_unit_problem(conn, lookup_recipe, used_record=fallback) is not None,
    )
    newer_valid_id = add_record(
        conn,
        record(
            lookup_recipe,
            test_type="measured_coe",
            result="measured",
            date_tested="2026-06-01",
            value=65.0,
            unit="×10⁻⁷/°C",
        ),
    )
    newer_valid = get_record(conn, newer_valid_id)
    check(
        "the older wrong-unit record is not reported beside a newer valid one",
        newer_valid is not None
        and latest_measured_coe(conn, lookup_recipe).id == newer_valid_id
        and latest_measured_coe_unit_problem(conn, lookup_recipe, used_record=newer_valid)
        is None,
    )
    check(
        "a recipe with no measured COE returns none",
        latest_measured_coe(conn, other_recipe_id) is None,
        str(latest_measured_coe(conn, other_recipe_id)),
    )

    # =====================================================================
    print("== the dialog shows measured beside the estimate ==")
    # =====================================================================
    compare_materials = [
        material
        for material in list_materials(conn)
        if material.oxide_analysis and material.loi is not None
    ][:2]
    compare_recipe = save_recipe(
        conn,
        Recipe(id=None, name="Measured Compare Glaze", target_cone="6"),
        [(material.id, 50.0, "percent", False) for material in compare_materials],
    )
    estimate = estimated_coe_for_recipe(conn, compare_recipe)
    check("the current estimate is available", estimate is not None, str(estimate))
    add_record(
        conn,
        record(
            compare_recipe,
            test_type="measured_coe",
            result="measured",
            date_tested="2026-05-01",
            value=(estimate or 60.0) + 5.0,
            unit="×10⁻⁷/°C",
            method="dilatometer",
        ),
    )
    compare_dialog = TestRecordsDialog(conn, compare_recipe)
    check(
        "the dialog shows the measured COE beside the estimate",
        "current estimate" in compare_dialog.summary_label.text()
        and f"{estimate:g}" in compare_dialog.summary_label.text(),
        compare_dialog.summary_label.text(),
    )
    compare_dialog.close()

    # =====================================================================
    print("== links and cascade ==")
    # =====================================================================
    delete_firing_test(conn, firing_id)
    unlinked = get_record(conn, old_id)
    check(
        "deleting the firing leaves the test record, unlinked",
        unlinked is not None and unlinked.firing_test_id is None,
        f"{unlinked!r}",
    )

    delete_record(conn, old_id)
    check("deleting a record removes it", get_record(conn, old_id) is None)
    check("the other record is untouched", get_record(conn, new_id) is not None)

    delete_recipe(conn, recipe_id)
    check(
        "deleting the recipe deletes its test records",
        conn.execute(
            "SELECT COUNT(*) AS c FROM test_records WHERE recipe_id = ?", (recipe_id,)
        ).fetchone()["c"]
        == 0,
    )

    # =====================================================================
    print("== dialog ==")
    # =====================================================================
    empty_recipe = make_recipe(conn, "Dialog Glaze")
    dialog = TestRecordsDialog(conn, empty_recipe)
    check("an empty recipe shows no rows", dialog.table.rowCount() == 0)
    check(
        "the empty state says no tests are recorded",
        "No physical tests recorded" in dialog.summary_label.text(),
        dialog.summary_label.text(),
    )
    check("its add button is enabled once the recipe is saved", dialog.add_button.isEnabled())
    check("its save report button is enabled once the recipe is saved", dialog.report_button.isEnabled())

    no_recipe = TestRecordsDialog(conn, None)
    check("without a saved recipe, add is disabled", not no_recipe.add_button.isEnabled())
    check("without a saved recipe, save report is disabled", not no_recipe.report_button.isEnabled())
    check(
        "without a saved recipe, the empty state explains why",
        "Save the recipe" in no_recipe.empty_label.text(),
        no_recipe.empty_label.text(),
    )

    form = TestRecordFormDialog(conn, empty_recipe)
    check("a new form defaults to today's date", form.date_edit.text() != "")
    form.type_combo.setCurrentIndex(form.type_combo.findData("thermal_shock"))
    form.result_combo.setCurrentIndex(form.result_combo.findData("pass"))
    form.value_edit.setText("5")
    form.unit_edit.setText("cycles")
    form.method_edit.setText("5 cycles, ice water")
    form.notes_edit.setPlainText("no crazing")
    form._on_accept()
    check("the form saves a complete record", form.saved_record is not None)
    saved_id = form.saved_record.id if form.saved_record else None
    check(
        "the saved form record reaches the database",
        saved_id is not None
        and get_record(conn, saved_id).test_type == "thermal_shock"
        and get_record(conn, saved_id).value == 5.0,
    )

    dialog.refresh()
    check("the dialog shows the new record", dialog.table.rowCount() == 1)
    check(
        "the dialog's summary counts it",
        "1 test" in dialog.summary_label.text(),
        dialog.summary_label.text(),
    )
    check(
        "the table shows the test label, result and method",
        dialog.table.item(0, 1).text() == "Thermal shock"
        and dialog.table.item(0, 2).text() == "Pass"
        and "ice water" in dialog.table.item(0, 4).text(),
    )

    # =====================================================================
    print("== printable test report ==")
    # =====================================================================
    records = list_records(conn, empty_recipe)
    report = physical_test_report_html(dialog._recipe, records)
    check("the report names the recipe", "Dialog Glaze" in report, report[:200])
    check(
        "the report lists the recorded test and method",
        "Thermal shock" in report and "ice water" in report,
    )
    check("the report carries a summary", "1 test" in report)
    check(
        "the report says the records are not a certification",
        "not a certification" in report,
    )
    check("the report has a generated date", date.today().isoformat() in report)
    valued_report = physical_test_report_html(
        dialog._recipe,
        [
            TestRecord(
                id=None,
                recipe_id=empty_recipe,
                test_type="leach_acid",
                date_tested="2026-12-10",
                result="pass",
                value=0.4,
                unit="mg/L",
                method="24 h soak",
            )
        ],
    )
    check(
        "a measured value prints with its result",
        "Pass \u00b7 0.4 mg/L" in valued_report,
        valued_report[valued_report.find("Pass") :][:40],
    )
    check(
        "the report uses print sizes and spaced cells",
        "border-collapse: collapse" not in report
        and "&nbsp;</td>" in report
        and not re.search(r"\d(?:\.\d+)?rem\b", report),
    )
    empty_report = physical_test_report_html(dialog._recipe, [])
    check(
        "an empty report says no tests are recorded",
        "No physical tests recorded" in empty_report,
    )
    unsafe = TestRecord(
        id=None,
        recipe_id=empty_recipe,
        test_type="other",
        result="pass",
        date_tested="2026-12-09",
        method="<b>scrub</b>",
        notes="<script>alert(1)</script>",
    )
    unsafe_report = physical_test_report_html(
        Recipe(id=None, name="<Unsafe>", target_cone=None),
        [unsafe],
    )
    check(
        "the report escapes user text",
        "<script>" not in unsafe_report and "&lt;script&gt;" in unsafe_report,
    )

    with tempfile.TemporaryDirectory(prefix="glaze_test_report_") as tmp:
        written = Path(tmp) / "report.html"

        class FakeFileDialog:
            @staticmethod
            def getSaveFileName(*_args, **_kwargs):
                return str(written), "Printable page (*.html)"

        original_dialog = test_records_dialog.QFileDialog
        test_records_dialog.QFileDialog = FakeFileDialog
        try:
            dialog._save_report()
        finally:
            test_records_dialog.QFileDialog = original_dialog

        check("the report button writes a file", written.exists() and written.stat().st_size > 0)
        written_text = written.read_text(encoding="utf-8") if written.exists() else ""
        check(
            "the written report contains the test",
            "Thermal shock" in written_text and "ice water" in written_text,
        )
        check(
            "the dialog says where the report went",
            written.name in dialog.report_status.text(),
            dialog.report_status.text(),
        )

        pdf_path = Path(tmp) / "report.pdf"

        class FakePdfDialog:
            @staticmethod
            def getSaveFileName(*_args, **_kwargs):
                return str(pdf_path), "PDF (*.pdf)"

        test_records_dialog.QFileDialog = FakePdfDialog
        try:
            dialog._save_report()
        finally:
            test_records_dialog.QFileDialog = original_dialog
        check(
            "the save report button writes a PDF",
            pdf_path.exists() and pdf_path.stat().st_size > 0,
        )

        width, height = pdf_page_size(pdf_path.read_bytes())
        check(
            "the test report PDF is US Letter landscape",
            round(width) == 792 and round(height) == 612,
            f"{width:g} x {height:g} pt",
        )

        from ui.pdf_export import write_pdf

        many = [
            TestRecord(
                id=None,
                recipe_id=dialog._recipe.id,
                test_type="leach_acid",
                date_tested=f"2026-01-{i % 28 + 1:02d}",
                result="pass",
                method="24 h in 4% acetic acid",
            )
            for i in range(30)
        ]
        long_path = Path(pdf_path.parent) / "long report.pdf"
        write_pdf(
            physical_test_report_html(dialog._recipe, many),
            long_path,
            page_size_mm=(215.9, 279.4),
            landscape=True,
            footer=dialog._recipe.name,
        )
        check(
            "a 30-record report runs past one page",
            pdf_page_count(long_path.read_bytes()) >= 2,
            str(pdf_page_count(long_path.read_bytes())),
        )
    check(
        "every text cell has its full text in a tooltip",
        all(
            dialog.table.item(0, column).toolTip()
            for column in range(dialog.table.columnCount())
        ),
    )

    # A measured COE with no number is refused before it is written.
    FakeBox.reset()
    original_box = test_records_dialog.QMessageBox
    test_records_dialog.QMessageBox = FakeBox
    try:
        measured = TestRecordFormDialog(conn, empty_recipe)
        measured.type_combo.setCurrentIndex(measured.type_combo.findData("measured_coe"))
        check(
            "choosing measured COE sets the result and unit",
            measured.result_combo.currentData() == "measured"
            and measured.unit_edit.text() == "×10⁻⁷/°C",
            f"{measured.result_combo.currentData()} / {measured.unit_edit.text()}",
        )
        measured._on_accept()
        check("a measured COE with no number is not saved", measured.saved_record is None)
        check(
            "the refusal explains the missing number",
            FakeBox.warnings and "number" in FakeBox.warnings[-1][1].lower(),
            str(FakeBox.warnings),
        )
        measured.close()

        wrong_unit = TestRecordFormDialog(conn, empty_recipe)
        wrong_unit.type_combo.setCurrentIndex(wrong_unit.type_combo.findData("measured_coe"))
        wrong_unit.value_edit.setText("62.5")
        wrong_unit.unit_edit.setText("ppm/°C")
        wrong_unit._on_accept()
        check(
            "a measured COE in another unit is not saved by the form",
            wrong_unit.saved_record is None,
            str(wrong_unit.saved_record),
        )
        check(
            "the form refusal names the required unit",
            FakeBox.warnings and COE_UNIT in FakeBox.warnings[-1][1],
            str(FakeBox.warnings),
        )
        wrong_unit.close()
    finally:
        test_records_dialog.QMessageBox = original_box

    # Edit through the form.
    existing = get_record(conn, saved_id)
    edit_form = TestRecordFormDialog(conn, empty_recipe, existing)
    check(
        "edit mode pre-fills the record",
        edit_form.method_edit.text() == "5 cycles, ice water"
        and edit_form.notes_edit.toPlainText() == "no crazing",
    )
    edit_form.result_combo.setCurrentIndex(edit_form.result_combo.findData("fail"))
    edit_form._on_accept()
    check(
        "edit mode updates instead of adding",
        get_record(conn, saved_id).result == "fail"
        and len(list_records(conn, empty_recipe)) == 1,
    )

    # Delete through the dialog, with the confirmation answered.
    FakeBox.reset(answer=RealQMessageBox.StandardButton.Yes)
    original_box = test_records_dialog.QMessageBox
    test_records_dialog.QMessageBox = FakeBox
    try:
        dialog.refresh()
        dialog.table.selectRow(0)
        check("selecting a row enables edit and delete", dialog.delete_button.isEnabled())
        dialog._delete_selected()
    finally:
        test_records_dialog.QMessageBox = original_box
    check("the delete emptied the table", dialog.table.rowCount() == 0)
    check("the delete reached the database", list_records(conn, empty_recipe) == [])
    check(
        "the delete asked for confirmation",
        FakeBox.questions and "Delete" in FakeBox.questions[0][0],
        str(FakeBox.questions),
    )

    return reporter.finish()


if __name__ == "__main__":
    sys.exit(main())

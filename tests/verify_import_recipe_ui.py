"""
The paste-in recipe importer as a user reaches it: File -> Import recipe from
text, with the real dialog, then the new recipe it leaves in the editor.

The parser has its own suite (verify_recipe_import). What can go wrong here is
the path around it: the preview not following the paste, a corrected or skipped
row being ignored on OK, the "some rows left out" question being skipped, or
the accepted rows/name/cone never reaching the editor. Each case below triggers
the menu action on a real MainWindow; only the dialog's blocking exec() is
stubbed (it still calls Qt's own), so the driver can press its buttons.

Run: python tests/verify_import_recipe_ui.py
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path

# Must be set before PySide6 is imported, or Qt tries to reach a display.
os.environ["QT_QPA_PLATFORM"] = "offscreen"

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtCore import QSettings, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication,
    QMenu,
    QMessageBox as RealQMessageBox,
    QPushButton,
)

import ui.import_recipe_dialog as recipe_dialog_module
import ui.main_window as main_window_module
from core.database import init_db
from core.seed import seed_materials
from ui.import_recipe_dialog import ImportRecipeDialog
from ui.main_window import MainWindow
from ui.settings import AppSettings

passed: list[str] = []
failures: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> bool:
    if condition:
        passed.append(name)
        print(f"[PASS] {name}")
        return True
    failures.append(name)
    print(f"[FAIL] {name}" + (f" -- {detail}" if detail else ""))
    return False


def menu_action(window, text: str):
    for menu in window.findChildren(QMenu):
        for action in menu.actions():
            if action.text().replace("&", "") == text:
                return action
    return None


def dialog_button(dialog, prefix: str):
    return next(
        (
            button
            for button in dialog.findChildren(QPushButton)
            if button.text().startswith(prefix)
        ),
        None,
    )


class BoxRecorder:
    """Records the questions/information the dialog would show modally."""

    StandardButton = RealQMessageBox.StandardButton
    questions: list[tuple[str, str]] = []
    answers: list = []
    infos: list[tuple[str, str]] = []

    @classmethod
    def reset(cls, answers=None) -> None:
        cls.questions = []
        cls.answers = list(answers or [])
        cls.infos = []

    @classmethod
    def question(cls, _parent, title, text, *_args, **_kwargs):
        cls.questions.append((title, text))
        return cls.answers.pop(0) if cls.answers else cls.StandardButton.Yes

    @classmethod
    def information(cls, _parent, title, text, *_args, **_kwargs):
        cls.infos.append((title, text))
        return cls.StandardButton.Ok


class RecordedImportDialog(ImportRecipeDialog):
    """The real dialog; exec() runs Qt's own after queuing the requested drive."""

    instances: list["RecordedImportDialog"] = []
    driver = None
    first_click: tuple[int, bool] | None = None
    info_click: tuple[int, bool] | None = None

    def __init__(self, cache, parent=None):
        super().__init__(cache, parent)
        RecordedImportDialog.instances.append(self)

    def exec(self) -> int:
        def drive() -> None:
            try:
                RecordedImportDialog.driver(self)
            finally:
                if self.isVisible():
                    self.reject()

        QTimer.singleShot(0, drive)
        return super().exec()


def main() -> int:
    workdir = Path(tempfile.mkdtemp(prefix="glaze_import_recipe_ui_"))
    app = QApplication.instance() or QApplication([])
    db_path = workdir / "glaze_analyzer.db"
    conn = init_db(db_path)
    seed_materials(conn)
    conn.close()

    window = MainWindow(
        db_path,
        settings=AppSettings(
            QSettings(str(workdir / "settings.ini"), QSettings.Format.IniFormat)
        ),
    )
    window.editor.mark_clean()
    original_dialog = main_window_module.ImportRecipeDialog
    original_boxes = recipe_dialog_module.QMessageBox
    main_window_module.ImportRecipeDialog = RecordedImportDialog
    recipe_dialog_module.QMessageBox = BoxRecorder

    try:
        print("== the menu action opens the importer ==")
        action = menu_action(window, "Import recipe from text\u2026")
        check(
            "the File menu offers the import action",
            action is not None,
            str([a.text() for menu in window.findChildren(QMenu) for a in menu.actions()]),
        )

        if action is not None:

            def run(driver, answers=None):
                BoxRecorder.reset(answers)
                RecordedImportDialog.driver = driver
                window.editor.mark_clean()
                action.trigger()
                return RecordedImportDialog.instances[-1]

            print("== a pasted recipe with a colorant ==")

            def happy(dialog):
                dialog.text_edit.setPlainText(
                    "Recipe: Midnight Blue\n"
                    "Cone 6\n"
                    "Silica 25\n"
                    "EPK Kaolin 20\n"
                    "Custer Feldspar 35\n"
                    "Whiting 20\n"
                    "Total 100\n"
                    "Colorants\n"
                    "+ Cobalt Oxide 2\n"
                )
                # No wait: OK during the debounce, so _on_accept parses it.
                dialog_button(dialog, "Add as new recipe").click()

            dialog = run(happy)
            names = [material.name for material, _amount, _addition in dialog.rows]
            amounts = [amount for _material, amount, _addition in dialog.rows]
            additions = [addition for _material, _amount, addition in dialog.rows]
            check(
                "the pasted lines become material rows with their amounts",
                names
                == [
                    "Silica",
                    "EPK Kaolin",
                    "Custer Feldspar",
                    "Whiting",
                    "Cobalt Oxide",
                ]
                and amounts == [25.0, 20.0, 35.0, 20.0, 2.0],
                f"{names} {amounts}",
            )
            check(
                "the Colorants heading marks its line as an addition",
                additions == [False, False, False, False, True],
                str(additions),
            )
            check(
                "the preview shows the same sections the import will use",
                dialog.preview.rowCount() == 5
                and dialog.preview.cellWidget(0, 2).currentData() is False
                and dialog.preview.cellWidget(4, 2).currentData() is True,
                f"{dialog.preview.rowCount()} rows",
            )
            summary = dialog.summary_label.text()
            check(
                "the summary names the rows, base total, name and cone",
                "5 row(s) found" in summary
                and "base total 100.0%" in summary
                and 'name: "Midnight Blue"' in summary
                and "cone: Cone 6" in summary
                and "1 line(s) ignored" in summary,
                summary,
            )
            states = window.editor.row_states()
            check(
                "the accepted rows become a new percent recipe in the editor",
                window.current_recipe_id is None
                and len(states) == 5
                and sum(1 for state in states if state.is_addition) == 1
                and window.editor.amount_unit == "percent",
                f"recipe={window.current_recipe_id} rows={len(states)} "
                f"unit={window.editor.amount_unit}",
            )
            check(
                "the pasted name and cone reach the editor",
                window.editor.name_edit.text() == "Midnight Blue"
                and window.editor.target_cone_edit.text() == "Cone 6",
                f"name={window.editor.name_edit.text()!r} "
                f"cone={window.editor.target_cone_edit.text()!r}",
            )
            check(
                "the window reports how many rows it imported",
                window.statusBar().currentMessage().startswith(
                    "Imported 5 row(s) into a new recipe"
                ),
                window.statusBar().currentMessage(),
            )

            print("== the paste box hint fits its box ==")
            # A placeholder is drawn on one line and cannot wrap, so a long
            # line was cut off at the right edge of the box.
            hint_dialog = original_dialog(window.cache)
            hint_dialog.show()
            app.processEvents()
            metrics = hint_dialog.text_edit.fontMetrics()
            widest = max(
                metrics.horizontalAdvance(line)
                for line in hint_dialog.text_edit.placeholderText().splitlines()
            )
            room = hint_dialog.text_edit.viewport().width()
            check(
                "no line of the paste box hint is cut at the right edge",
                widest <= room,
                f"widest line {widest} px, box {room} px",
            )
            check(
                "the longer guidance wraps in a label instead",
                hint_dialog.paste_hint.wordWrap()
                and "Weights work too" in hint_dialog.paste_hint.text()
                and "Weights work too" not in hint_dialog.text_edit.placeholderText(),
            )
            hint_dialog.close()

            print("== skipped rows are confirmed before importing ==")

            def unmatched(dialog):
                dialog.text_edit.setPlainText(
                    "Silica 25\n"
                    "EPK Kaolin 20\n"
                    "Custer Feldspar 30\n"
                    "Whiting 15\n"
                    "Mystery Clay 10\n"
                )
                ok = dialog_button(dialog, "Add as new recipe")
                ok.click()  # the question is answered No
                RecordedImportDialog.first_click = (
                    len(dialog.rows),
                    dialog.isVisible(),
                )
                ok.click()  # now Yes

            dialog = run(unmatched, answers=[RealQMessageBox.StandardButton.No])
            # The queue runs out after No, so the second answer defaults to Yes.
            check(
                "declining the question imports nothing and keeps the dialog open",
                RecordedImportDialog.first_click == (0, True),
                str(RecordedImportDialog.first_click),
            )
            check(
                "the question names the row it would leave out",
                len(BoxRecorder.questions) == 2
                and "Mystery Clay" in BoxRecorder.questions[0][1]
                and "Import the other 4 row(s)?" in BoxRecorder.questions[0][1],
                str(BoxRecorder.questions),
            )
            check(
                "accepting the question imports the matched rows only",
                [material.name for material, _a, _b in dialog.rows]
                == ["Silica", "EPK Kaolin", "Custer Feldspar", "Whiting"]
                and len(window.editor.row_states()) == 4,
                f"{len(dialog.rows)} dialog rows, "
                f"{len(window.editor.row_states())} editor rows",
            )

            print("== a corrected row and a skipped row ==")

            def corrected(dialog):
                dialog.text_edit.setPlainText(
                    "Silica 25\n"
                    "Mystery Clay 10\n"
                    "EPK Kaolin 20\n"
                    "Custer Feldspar 30\n"
                    "Whiting 15\n"
                )
                QTest.qWait(400)  # let the debounce build the preview
                field = dialog.preview.cellWidget(1, 0)
                grolleg = next(
                    material
                    for material in dialog._cache.materials
                    if material.name == "Grolleg Kaolin"
                )
                field.select_material(grolleg)
                dialog.preview.cellWidget(4, 2).setCurrentIndex(2)  # Skip
                dialog_button(dialog, "Add as new recipe").click()

            dialog = run(corrected)
            imported_names = [material.name for material, _a, _b in dialog.rows]
            check(
                "a row the user matched by hand is imported as that material",
                imported_names[1] == "Grolleg Kaolin",
                str(imported_names),
            )
            check(
                "a row set to Skip is left out",
                "Whiting" not in imported_names and len(imported_names) == 4,
                str(imported_names),
            )
            check(
                "correcting and skipping asks no confirmation",
                BoxRecorder.questions == [],
                str(BoxRecorder.questions),
            )

            print("== adding a material from an unmatched row ==")

            class FakeAddMaterialDialog:
                created: list["FakeAddMaterialDialog"] = []

                def __init__(self, cache, initial_name="", parent=None):
                    self.initial_name = initial_name
                    self.created_material = next(
                        material
                        for material in cache.materials
                        if material.name == "Grolleg Kaolin"
                    )
                    FakeAddMaterialDialog.created.append(self)

                def exec(self) -> int:
                    return 1

            def add_material(dialog):
                dialog.text_edit.setPlainText("Mystery Clay 10\nSilica 25\n")
                QTest.qWait(400)
                field = dialog.preview.cellWidget(0, 0)
                field.addMaterialRequested.emit("Mystery Clay")
                dialog_button(dialog, "Add as new recipe").click()

            original_add = recipe_dialog_module.AddMaterialDialog
            recipe_dialog_module.AddMaterialDialog = FakeAddMaterialDialog
            try:
                dialog = run(add_material)
            finally:
                recipe_dialog_module.AddMaterialDialog = original_add
            check(
                "the Add new material action is offered for an unmatched row",
                len(FakeAddMaterialDialog.created) == 1
                and FakeAddMaterialDialog.created[0].initial_name == "Mystery Clay",
                str([created.initial_name for created in FakeAddMaterialDialog.created]),
            )
            check(
                "the material created there fills the row and is imported",
                [material.name for material, _a, _b in dialog.rows]
                == ["Grolleg Kaolin", "Silica"],
                str([material.name for material, _a, _b in dialog.rows]),
            )

            print("== duplicate rows and a zero amount ==")

            def duplicates(dialog):
                dialog.text_edit.setPlainText(
                    "Silica 25\n"
                    "Silica 10\n"
                    "EPK Kaolin 20\n"
                    "Whiting 15\n"
                )
                QTest.qWait(400)
                dialog.preview.cellWidget(3, 1).setValue(0.0)
                dialog_button(dialog, "Add as new recipe").click()

            dialog = run(duplicates)
            question = BoxRecorder.questions[0][1] if BoxRecorder.questions else ""
            check(
                "a repeated material and a zero amount are both named",
                len(BoxRecorder.questions) == 1
                and "Skipped (no material or no amount): Whiting" in question
                and "Also listed more than once" in question
                and "Silica" in question
                and "Import the other 2 row(s)?" in question,
                question,
            )
            check(
                "only the first listing of a repeated material is kept",
                [(material.name, amount) for material, amount, _add in dialog.rows]
                == [("Silica", 25.0), ("EPK Kaolin", 20.0)],
                str(
                    [
                        (material.name, amount)
                        for material, amount, _add in dialog.rows
                    ]
                ),
            )
            imported = [
                (state.material_name, state.amount, state.is_addition)
                for state in window.editor.row_states()
            ]
            check(
                "the window imports that reduced selection",
                imported
                == [("Silica", 25.0, False), ("EPK Kaolin", 20.0, False)],
                str(imported),
            )

            print("== mixed percent and weight pastes ==")

            def mixed(dialog):
                dialog.text_edit.setPlainText(
                    "Silica 25\n"
                    "EPK Kaolin 100 g\n"
                    "Custer Feldspar 35\n"
                    "Whiting 40\n"
                )
                QTest.qWait(400)
                dialog_button(dialog, "Add as new recipe").click()

            dialog = run(mixed)
            check(
                "a weight row in a percent paste is left out and said so",
                dialog.unit_mode == "percent"
                and "1 weight row(s) left out" in dialog.summary_label.text()
                and [material.name for material, _a, _b in dialog.rows]
                == ["Silica", "Custer Feldspar", "Whiting"],
                dialog.summary_label.text(),
            )
            check(
                "the remaining percent rows still reach the editor",
                len(window.editor.row_states()) == 3
                and window.editor.amount_unit == "percent",
                str(len(window.editor.row_states())),
            )

            print("== an all-weights paste ==")

            def grams(dialog):
                dialog.text_edit.setPlainText(
                    "Silica 250 g\nEPK Kaolin 200 g\nCuster Feldspar 550 g\n"
                )
                dialog_button(dialog, "Add as new recipe").click()

            dialog = run(grams)
            weights = [state.amount for state in window.editor.row_states()]
            check(
                "a weights paste imports as grams with its own amounts",
                dialog.unit_mode == "grams"
                and window.editor.amount_unit == "grams"
                and weights == [250.0, 200.0, 550.0],
                f"unit={window.editor.amount_unit} weights={weights}",
            )

            print("== a paste with nothing recognizable ==")
            editor_before = [
                (state.material_name, state.amount, state.is_addition)
                for state in window.editor.row_states()
            ]

            def prose(dialog):
                dialog.text_edit.setPlainText("a note with no recipe in it\n")
                dialog_button(dialog, "Add as new recipe").click()
                # Recorded while the dialog is still open, so "stayed open" is
                # observed rather than inferred from a later count.
                RecordedImportDialog.info_click = (
                    len(dialog.rows),
                    dialog.isVisible(),
                )

            dialog = run(prose)
            check(
                "OK with no usable rows explains itself and does not close",
                len(BoxRecorder.infos) == 1
                and BoxRecorder.infos[0][0] == "Nothing to import"
                and RecordedImportDialog.info_click == (0, True),
                f"infos={BoxRecorder.infos} after_click={RecordedImportDialog.info_click}",
            )
            editor_after = [
                (state.material_name, state.amount, state.is_addition)
                for state in window.editor.row_states()
            ]
            check(
                "a rejected paste leaves the editor alone",
                editor_after == editor_before,
                f"{editor_before} -> {editor_after}",
            )
    finally:
        main_window_module.ImportRecipeDialog = original_dialog
        recipe_dialog_module.QMessageBox = original_boxes
        window.editor.mark_clean()
        window.close()
        shutil.rmtree(workdir, ignore_errors=True)

    print()
    print(f"{len(passed)} passed, {len(failures)} failed")
    for name in failures:
        print(f"  FAILED: {name}")
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())

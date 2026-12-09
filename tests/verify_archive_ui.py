"""
The library archive dialog as a user reaches it: Tools -> Library archive, then
Export, Inspect or Import with a path, or with none at all.

The archive code has its own suite (verify_library_archive). What can go wrong
here is the path around it: an empty path not explaining itself, a bad file
surfacing a raw error, an import that ignores the confirmation, or a skipped
recipe list that never reaches the summary. Each case triggers the Tools action
on a real MainWindow; only the dialog's blocking exec() is stubbed (it still
calls Qt's own), so the driver can press its buttons.

Run: python tests/verify_archive_ui.py
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path

# Must be set before PySide6 is imported, or Qt tries to reach a display.
os.environ["QT_QPA_PLATFORM"] = "offscreen"

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtCore import QSettings, QTimer
from PySide6.QtWidgets import (
    QApplication,
    QMenu,
    QMessageBox as RealQMessageBox,
)

import ui.archive_dialog as archive_dialog_module
import ui.main_window as main_window_module
from core.database import SCHEMA_VERSION, init_db
from core.library_archive import export_archive, inspect_archive
from core.models import Recipe, get_material_by_name, save_recipe
from core.seed import seed_materials
from ui.archive_dialog import ArchiveDialog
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


class FakeFileDialog:
    save_path = ""
    open_path = ""

    @classmethod
    def getSaveFileName(cls, *_args, **_kwargs):
        return cls.save_path, "Zip archive (*.zip)"

    @classmethod
    def getOpenFileName(cls, *_args, **_kwargs):
        return cls.open_path, ""


class BoxRecorder:
    """Records the information/warning/critical/question boxes."""

    StandardButton = RealQMessageBox.StandardButton
    infos: list[tuple[str, str]] = []
    warnings: list[tuple[str, str]] = []
    criticals: list[tuple[str, str]] = []
    questions: list[tuple[str, str]] = []
    answers: list = []

    @classmethod
    def reset(cls, answers=None) -> None:
        cls.infos = []
        cls.warnings = []
        cls.criticals = []
        cls.questions = []
        cls.answers = list(answers or [])

    @classmethod
    def information(cls, _parent, title, text, *_args, **_kwargs):
        cls.infos.append((title, text))
        return cls.StandardButton.Ok

    @classmethod
    def warning(cls, _parent, title, text, *_args, **_kwargs):
        cls.warnings.append((title, text))
        return cls.StandardButton.Ok

    @classmethod
    def critical(cls, _parent, title, text, *_args, **_kwargs):
        cls.criticals.append((title, text))
        return cls.StandardButton.Ok

    @classmethod
    def question(cls, _parent, title, text, *_args, **_kwargs):
        cls.questions.append((title, text))
        return cls.answers.pop(0) if cls.answers else cls.StandardButton.No


class RecordedArchiveDialog(ArchiveDialog):
    """The real dialog; exec() queues the requested drive."""

    instances: list["RecordedArchiveDialog"] = []
    driver = None

    def __init__(self, conn, db_path, parent=None):
        super().__init__(conn, db_path, parent)
        self.imported_count = 0
        self.imported.connect(self._count_import)
        RecordedArchiveDialog.instances.append(self)

    def _count_import(self) -> None:
        self.imported_count += 1

    def exec(self) -> int:
        def drive() -> None:
            try:
                RecordedArchiveDialog.driver(self)
            finally:
                if self.isVisible():
                    self.reject()

        QTimer.singleShot(0, drive)
        return super().exec()


def main() -> int:
    workdir = Path(tempfile.mkdtemp(prefix="glaze_archive_ui_"))
    app = QApplication.instance() or QApplication([])

    # A source library with enough recipes that the skipped-name list truncates.
    source_dir = workdir / "source"
    source_dir.mkdir()
    source_db = source_dir / "glaze.db"
    source = init_db(source_db)
    seed_materials(source)
    silica = get_material_by_name(source, "Silica")
    for index in range(1, 9):
        save_recipe(
            source,
            Recipe(id=None, name=f"Archive {index}"),
            [(silica.id, 100.0, "percent", False)],
        )
    archive_path = workdir / "library.zip"
    export_archive(source, source_db, archive_path)
    source.close()

    # The target already has Archive 1, so a first import adds seven and skips
    # one; a second import skips all eight and exercises the list truncation.
    target_dir = workdir / "target"
    target_dir.mkdir()
    target_db = target_dir / "glaze.db"
    target = init_db(target_db)
    seed_materials(target)
    target_silica = get_material_by_name(target, "Silica")
    save_recipe(
        target,
        Recipe(id=None, name="Archive 1"),
        [(target_silica.id, 100.0, "percent", False)],
    )
    target.close()

    junk = workdir / "junk.zip"
    with zipfile.ZipFile(junk, "w") as bad_archive:
        bad_archive.writestr("readme.txt", "not an archive")
    blocker = workdir / "blocker"
    blocker.write_text("not a directory", encoding="utf-8")

    window = MainWindow(
        target_db,
        settings=AppSettings(
            QSettings(str(workdir / "settings.ini"), QSettings.Format.IniFormat)
        ),
    )
    window.editor.mark_clean()
    original_dialog = main_window_module.ArchiveDialog
    original_boxes = archive_dialog_module.QMessageBox
    original_file_dialog = archive_dialog_module.QFileDialog
    main_window_module.ArchiveDialog = RecordedArchiveDialog
    archive_dialog_module.QMessageBox = BoxRecorder
    archive_dialog_module.QFileDialog = FakeFileDialog

    def recipe_count() -> int:
        return window.conn.execute("SELECT COUNT(*) FROM recipes").fetchone()[0]

    def run(driver, answers=None) -> "RecordedArchiveDialog | None":
        BoxRecorder.reset(answers)
        RecordedArchiveDialog.driver = driver
        before = len(RecordedArchiveDialog.instances)
        action.trigger()
        if len(RecordedArchiveDialog.instances) == before:
            check("the Tools action opens the archive dialog", False, "no dialog")
            return None
        return RecordedArchiveDialog.instances[-1]

    def load_archive(dialog) -> None:
        dialog.import_edit.setText(str(archive_path))

    try:
        print("== the Tools action opens the archive dialog ==")
        action = menu_action(window, "Library archive\u2026")
        check(
            "the Tools menu offers the library archive action",
            action is not None,
            str([a.text() for menu in window.findChildren(QMenu) for a in menu.actions()]),
        )

        if action is not None:
            dialog = run(lambda _dialog: None)
            if dialog is not None:
                check(
                    "the action opens the library archive dialog",
                    dialog.windowTitle() == "Library archive"
                    and dialog.export_edit.text() == ""
                    and dialog.import_edit.text() == "",
                    f"title={dialog.windowTitle()!r}",
                )

            print("== empty paths explain themselves ==")

            def empty_paths(dialog):
                dialog.export_button.click()
                dialog.inspect_button.click()
                dialog.import_button.click()

            dialog = run(empty_paths)
            check(
                "Export with no path says where to save",
                len(BoxRecorder.infos) == 3
                and BoxRecorder.infos[0]
                == ("Choose a file", "Pick where to save the archive first."),
                str(BoxRecorder.infos),
            )
            check(
                "Inspect with no path asks for an archive",
                len(BoxRecorder.infos) == 3
                and BoxRecorder.infos[1]
                == ("Choose a file", "Pick an archive to inspect first."),
                str(BoxRecorder.infos),
            )
            check(
                "Import with no path asks for an archive",
                len(BoxRecorder.infos) == 3
                and BoxRecorder.infos[2]
                == ("Choose a file", "Pick an archive to import first.")
                and BoxRecorder.questions == [],
                str(BoxRecorder.infos),
            )

            print("== browse buttons fill the paths ==")
            FakeFileDialog.save_path = str(workdir / "browse-export.zip")
            FakeFileDialog.open_path = str(archive_path)

            def browse(dialog):
                dialog.export_browse.click()
                dialog.import_browse.click()

            dialog = run(browse)
            check(
                "Browse fills both the export and import paths",
                dialog.export_edit.text() == FakeFileDialog.save_path
                and dialog.import_edit.text() == str(archive_path),
                f"export={dialog.export_edit.text()!r} "
                f"import={dialog.import_edit.text()!r}",
            )

            print("== exporting ==")
            export_path = workdir / "exported.zip"

            def export(dialog):
                dialog.export_edit.setText(str(export_path))
                dialog.export_button.click()

            dialog = run(export)
            exported_info = inspect_archive(export_path) if export_path.is_file() else None
            check(
                "Export writes the archive and reports its counts",
                export_path.is_file()
                and exported_info is not None
                and exported_info.row_counts.get("recipes") == recipe_count()
                and "0 photo(s)" in dialog.summary_label.text()
                and str(export_path) in dialog.summary_label.text(),
                dialog.summary_label.text(),
            )

            def export_failure(dialog):
                dialog.export_edit.setText(str(blocker / "archive.zip"))
                dialog.export_button.click()

            dialog = run(export_failure)
            check(
                "Export to an unusable path reports the error and writes nothing",
                len(BoxRecorder.criticals) == 1
                and BoxRecorder.criticals[0][0] == "Could not export"
                and dialog.summary_label.text() == "",
                str(BoxRecorder.criticals),
            )

            print("== inspecting ==")

            def inspect(dialog):
                load_archive(dialog)
                dialog.inspect_button.click()

            dialog = run(inspect)
            check(
                "Inspect shows the archive's recipe and photo counts",
                "recipes: 8" in dialog.summary_label.text()
                and "0 photo(s)" in dialog.summary_label.text()
                and f"schema {SCHEMA_VERSION}" in dialog.summary_label.text(),
                dialog.summary_label.text(),
            )

            def inspect_invalid(dialog):
                dialog.import_edit.setText(str(junk))
                dialog.inspect_button.click()

            dialog = run(inspect_invalid)
            check(
                "Inspect reports a file that is not an archive",
                len(BoxRecorder.criticals) == 1
                and BoxRecorder.criticals[0][0] == "Could not read the archive"
                and dialog.summary_label.text() == "",
                str(BoxRecorder.criticals),
            )

            print("== importing ==")
            count_before = recipe_count()

            def import_invalid(dialog):
                dialog.import_edit.setText(str(junk))
                dialog.import_button.click()

            dialog = run(import_invalid)
            check(
                "Import reports an invalid archive without confirming",
                len(BoxRecorder.criticals) == 1
                and BoxRecorder.criticals[0][0] == "Could not read the archive"
                and BoxRecorder.questions == []
                and dialog.summary_label.text() == ""
                and recipe_count() == count_before,
                str(BoxRecorder.criticals),
            )

            print("== declining an import ==")
            count_before = recipe_count()

            def decline(dialog):
                load_archive(dialog)
                dialog.import_button.click()

            dialog = run(decline, answers=[RealQMessageBox.StandardButton.No])
            check(
                "the import question names what would be added",
                len(BoxRecorder.questions) == 1
                and BoxRecorder.questions[0][0] == "Import this archive?"
                and "Add 8 recipe(s) and 0 photo(s)" in BoxRecorder.questions[0][1],
                str(BoxRecorder.questions),
            )
            check(
                "declining the import writes nothing and emits nothing",
                recipe_count() == count_before
                and dialog.summary_label.text() == ""
                and dialog.imported_count == 0,
                f"recipes={recipe_count()} summary={dialog.summary_label.text()!r}",
            )

            print("== confirming an import ==")

            def confirm(dialog):
                load_archive(dialog)
                dialog.import_button.click()

            dialog = run(confirm, answers=[RealQMessageBox.StandardButton.Yes])
            check(
                "a confirmed import adds the recipes and names the skipped one",
                recipe_count() == count_before + 7
                and dialog.summary_label.text().startswith(
                    "7 recipe(s) imported, 1 already present"
                )
                and "Already present: Archive 1" in dialog.summary_label.text(),
                dialog.summary_label.text(),
            )
            check(
                "the import emits its signal once",
                dialog.imported_count == 1,
                str(dialog.imported_count),
            )

            print("== importing the same archive again ==")
            count_before = recipe_count()

            def import_again(dialog):
                load_archive(dialog)
                dialog.import_button.click()

            dialog = run(import_again, answers=[RealQMessageBox.StandardButton.Yes])
            check(
                "a second import skips every recipe and truncates the name list",
                recipe_count() == count_before
                and dialog.summary_label.text().startswith(
                    "0 recipe(s) imported, 8 already present"
                )
                and "Already present: Archive 1, Archive 2, Archive 3, "
                "Archive 4, Archive 5, Archive 6 \u2026"
                in dialog.summary_label.text(),
                dialog.summary_label.text(),
            )
            check(
                "the skipped import still emits its signal",
                dialog.imported_count == 1,
                str(dialog.imported_count),
            )
    finally:
        main_window_module.ArchiveDialog = original_dialog
        archive_dialog_module.QMessageBox = original_boxes
        archive_dialog_module.QFileDialog = original_file_dialog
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

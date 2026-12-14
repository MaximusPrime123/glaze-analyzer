"""
Small-screen fit: a window must never open larger than the screen shows.

A laptop at 150% display scaling has less room than the tall forms ask for.
The window then opens with its buttons under the screen edge, and the task
cannot be finished. The app answers that with ui/screen_fit.py: cap the size,
and put the form in a scroll area when it is still too tall.

The scale is set before Qt starts, as a test-only stand-in for the Windows
display setting, so the size math runs exactly as it does on a small screen.
"""

from __future__ import annotations

import importlib
import json
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["QT_SCALE_FACTOR"] = "1.5"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtWidgets import (
    QApplication,
    QDialogButtonBox,
    QMainWindow,
    QScrollArea,
    QTabWidget,
)

from core.database import init_db
from core.models import Recipe, add_recipe
from ui.screen_fit import (
    ScreenFittingDialog,
    fit_dialog_with_visible_buttons,
    fit_window_to_screen,
    screen_room,
)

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
    workdir = Path(tempfile.mkdtemp(prefix="glaze_screen_fit_"))
    db_path = workdir / "glaze_analyzer.db"
    conn = init_db(db_path)
    recipe_id = add_recipe(conn, Recipe(id=None, name="Fit recipe", target_cone="cone 6"))

    app = QApplication.instance() or QApplication([])
    room_width, room_height = screen_room()
    check(
        "the test screen is small, as a 150% laptop is",
        room_height < 600,
        f"room {room_width}x{room_height}",
    )

    from ui.firing_test_dialog import FiringTestDialog

    dialog = FiringTestDialog(conn, recipe_id)
    try:
        dialog.show()
        app.processEvents()
        check(
            "a tall dialog opens inside the screen",
            dialog.width() <= room_width and dialog.height() <= room_height,
            f"{dialog.width()}x{dialog.height()} in {room_width}x{room_height}",
        )
        scrolls = dialog.findChildren(QScrollArea)
        check("a tall dialog scrolls its form", len(scrolls) == 1, str(len(scrolls)))
        box = dialog.findChild(QDialogButtonBox)
        check(
            "the buttons are inside the scroll area, not cut off",
            box is not None
            and bool(scrolls)
            and scrolls[0].widget() is not None
            and scrolls[0].widget().isAncestorOf(box),
            "button box outside the form",
        )
        bar = scrolls[0].verticalScrollBar()
        check(
            "the form is longer than the window, so it scrolls",
            bar.maximum() > bar.minimum(),
            f"range {bar.minimum()}..{bar.maximum()}",
        )
        dialog.hide()
        dialog.show()
        app.processEvents()
        check(
            "showing the window twice does not wrap it twice",
            len(dialog.findChildren(QScrollArea)) == 1,
            str(len(dialog.findChildren(QScrollArea))),
        )
    finally:
        dialog.close()

    from ui.cone_converter_dialog import ConeConverterDialog

    small = ConeConverterDialog()
    try:
        small.show()
        app.processEvents()
        check(
            "a short dialog keeps its own size",
            small.width() <= 420 and small.height() <= 220,
            f"{small.width()}x{small.height()}",
        )
        check(
            "a short dialog needs no scroll area",
            not small.findChildren(QScrollArea),
            "was wrapped",
        )
    finally:
        small.close()

    print("== the main window fits a short screen ==")
    from PySide6.QtCore import QSettings

    from ui.main_window import MainWindow
    from ui.settings import AppSettings

    main_settings = AppSettings(
        QSettings(str(workdir / "main-settings.ini"), QSettings.Format.IniFormat)
    )
    window = MainWindow(db_path, settings=main_settings)
    try:
        window.show()
        app.processEvents()
        check(
            "the main window opens inside the screen",
            window.width() <= room_width and window.height() <= room_height,
            f"{window.width()}x{window.height()} in {room_width}x{room_height}",
        )
        check(
            "the frame, title bar included, stays inside the screen",
            window.frameGeometry().height() <= room_height
            and window.frameGeometry().width() <= room_width,
            f"frame {window.frameGeometry().width()}x{window.frameGeometry().height()}",
        )
        fit_area = window.centralWidget()
        check(
            "a short screen makes the main window content scroll",
            isinstance(fit_area, QScrollArea),
            type(fit_area).__name__,
        )
        check(
            "the tabs and editor are still inside the window",
            isinstance(fit_area, QScrollArea)
            and fit_area.widget() is not None
            and fit_area.widget().findChild(QTabWidget) is not None,
            "tabs not in the scroll area",
        )
        check(
            "the content is larger than the window, so it scrolls",
            isinstance(fit_area, QScrollArea)
            and (
                fit_area.verticalScrollBar().maximum()
                > fit_area.verticalScrollBar().minimum()
                or fit_area.horizontalScrollBar().maximum()
                > fit_area.horizontalScrollBar().minimum()
            ),
            "no scroll range",
        )
        bottom = window.statusBar().geometry().bottom()
        check(
            "the status bar stays inside the window, above the task bar",
            window.statusBar().isVisible() and 0 <= bottom < window.height(),
            f"bar bottom {bottom}, window height {window.height()}",
        )
        window.resize(400, 380)
        app.processEvents()
        bottom = window.statusBar().geometry().bottom()
        check(
            "a smaller window keeps the status bar at its bottom edge",
            0 <= bottom < window.height(),
            f"bar bottom {bottom}, window height {window.height()}",
        )
        window.hide()
        window.show()
        app.processEvents()
        check(
            "showing the main window twice does not wrap it twice",
            isinstance(window.centralWidget(), QScrollArea)
            and window.centralWidget().widget() is not None
            and window.centralWidget().widget().findChild(QTabWidget) is not None,
            "content moved again",
        )
    finally:
        window.close()

    print("== the phone import window keeps its buttons in view ==")
    # This window grows after it opens: a chosen row adds the two fix rows and
    # the change table below the recipes. On a short screen the grown form cut
    # Bring these in and Close off the bottom. The form now scrolls, and the
    # button row stays outside the scroll, so both presses are in reach.
    from PySide6.QtCore import QPoint

    from core import phone_import
    from core.seed import seed_materials
    from ui.phone_import_dialog import PhoneImportDialog

    seed_materials(conn)

    def phone_file(path, saved_at, rows):
        path.write_text(
            json.dumps(
                {
                    "format": "glaze-phone-recipes",
                    "version": 1,
                    "made": "2026-12-14",
                    "materials": "database",
                    "recipes": [
                        {
                            "id": "fit-phone-1",
                            "name": "Fit Phone Glaze",
                            "cone": "cone 6",
                            "unit": "percent",
                            "savedAt": saved_at,
                            "items": [
                                {"name": name, "amount": amount, "isAddition": False}
                                for name, amount in rows
                            ],
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )
        return path

    first_phone = phone_file(
        workdir / "phone-first.json", 1765800000000, [("Silica", 40.0), ("Whiting", 10.0)]
    )
    phone_import.apply_import(conn, phone_import.read_export(first_phone))
    second_phone = phone_file(
        workdir / "phone-second.json",
        1765900000000,
        [("Silica", 30.0), ("Silica", 5.0), ("Whiting", 10.0)],
    )
    phone = PhoneImportDialog(conn)
    try:
        check("the update file is read", phone.load_file(second_phone) is True)
        phone.table.selectRow(0)
        app.processEvents()
        phone.show()
        for _ in range(5):
            app.processEvents()
        check(
            "both fixes and the change table are on show",
            not phone.repeat_box.isHidden()
            and not phone.total_box.isHidden()
            and not phone.change_table.isHidden(),
            f"repeat {phone.repeat_box.isHidden()}, total {phone.total_box.isHidden()}, "
            f"table {phone.change_table.isHidden()}",
        )
        check(
            "the grown window fits the short screen",
            phone.width() <= room_width and phone.height() <= room_height,
            f"{phone.width()}x{phone.height()} in {room_width}x{room_height}",
        )
        scrolls = phone.findChildren(QScrollArea)
        bar = scrolls[0].verticalScrollBar() if scrolls else None
        check(
            "the form goes into a scroll area and is longer than the window",
            len(scrolls) == 1 and bar is not None and bar.maximum() > bar.minimum(),
            f"areas {len(scrolls)}, range "
            f"{bar.minimum() if bar is not None else 0}..{bar.maximum() if bar is not None else 0}",
        )
        box = phone.findChild(QDialogButtonBox)
        check(
            "the button row stays outside the scroll area",
            box is not None and bool(scrolls) and not scrolls[0].isAncestorOf(box),
            "button row is inside the form",
        )
        spot = box.mapTo(phone, QPoint(0, 0)) if box is not None else QPoint(-1, -1)
        check(
            "Bring these in and Close are wholly inside the window",
            box is not None
            and box.isVisible()
            and spot.y() >= 0
            and spot.y() + box.height() <= phone.height(),
            f"buttons at {spot.y()}..{spot.y() + (box.height() if box is not None else 0)} "
            f"in {phone.height()}",
        )
        # The screen may hold more than the window starts with. The window
        # takes that room before its form has to scroll, so the change table
        # is not cut off while room is free below it. This short test screen
        # is already full, so a taller room stands in for a 768 px laptop.
        from ui import screen_fit as screen_fit_module

        saved_room = screen_fit_module.screen_room
        try:
            screen_fit_module.screen_room = lambda: (1000, 700)
            phone.resize(960, 620)
            app.processEvents()
            fit_dialog_with_visible_buttons(phone)
            app.processEvents()
            check(
                "with room free below, the window grows into it",
                620 < phone.height() <= 700,
                f"{phone.height()} in 700, from 620",
            )
        finally:
            screen_fit_module.screen_room = saved_room
    finally:
        phone.close()

    print("== the title bar is measured, not just the content ==")

    class FramedWindow(QMainWindow):
        """A stand-in whose frame adds a title bar and borders, as Windows does.

        The offscreen test platform draws no frame, so `frameGeometry` would
        match the content and the mistake could not show. This adds the size
        of a real Windows title bar (31 px) and border (8 px each side).
        """

        def frameGeometry(self):
            return super().frameGeometry().adjusted(-8, -31, 8, 8)

    framed = FramedWindow()
    try:
        framed.resize(1000, room_height)
        fit_window_to_screen(framed)
        check(
            "the window body stops short of the room by the frame's height",
            framed.height() <= room_height - 39,
            f"{framed.height()} in {room_height}",
        )
        check(
            "the frame, title bar included, fits the room",
            framed.frameGeometry().height() <= room_height,
            f"frame {framed.frameGeometry().height()} in {room_height}",
        )
        check(
            "the body yields no width to a frame that adds none on the sides",
            framed.width() <= room_width - 16,
            f"{framed.width()} in {room_width}",
        )
    finally:
        framed.close()

    print("== every tall window uses the same fit ==")
    tall = {
        "ui.add_material_dialog": "AddMaterialDialog",
        "ui.backup_verify_dialog": "BackupVerifyDialog",
        "ui.chemistry_filter_dialog": "ChemistryFilterDialog",
        "ui.defect_guide_dialog": "DefectGuideDialog",
        "ui.firing_load_dialog": "FiringLoadDialog",
        "ui.firing_test_dialog": "FiringTestDialog",
        "ui.import_recipe_dialog": "ImportRecipeDialog",
        "ui.limits_dialog": "LimitsDialog",
        "ui.material_import_dialog": "MaterialImportDialog",
        "ui.pdf_preview": "PdfPreviewDialog",
        "ui.phone_import_dialog": "PhoneImportDialog",
        "ui.projects_dialog": "ProjectsDialog",
        "ui.schedule_library_dialog": "ScheduleLibraryDialog",
        "ui.substitute_material_dialog": "SubstituteMaterialDialog",
        "ui.tag_manager_dialog": "TagManagerDialog",
        "ui.target_solver_dialog": "TargetSolverDialog",
        "ui.test_records_dialog": "TestRecordsDialog",
        "ui.triaxial_dialog": "TriaxialDialog",
    }
    for module_name, class_name in tall.items():
        module = importlib.import_module(module_name)
        cls = getattr(module, class_name)
        check(
            f"{class_name} fits the screen",
            issubclass(cls, ScreenFittingDialog),
            cls.__mro__[1].__name__,
        )

    conn.close()
    total = len(passed) + len(failures)
    print(f"\n{len(passed)} passed, {len(failures)} failed of {total}")
    if failures:
        print("FAILURES:")
        for name in failures:
            print(f"  - {name}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())

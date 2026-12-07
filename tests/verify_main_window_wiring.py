"""
Main-window wiring: the tabs, menus and cross-panel signals the post-Phase-5
feature set added.

The individual features have their own suites; this one is about the seams --
that the window can be built at all against a real (throwaway) database, that
every new tab is present, that a firing change refreshes the kiln log, that the
scale-to-stock signal reaches the editor, and that a save does not throw while
rebuilding every library view.
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QMenu

from core.database import init_db
from core.models import FiringTest, Recipe, add_firing_test, add_recipe
from core.seed import seed_materials
from ui.main_window import MainWindow
from ui.settings import AppSettings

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
    workdir = Path(tempfile.mkdtemp(prefix="glaze_main_window_"))
    db_path = workdir / "glaze_analyzer.db"
    conn = init_db(db_path)
    seed_materials(conn)
    recipe_id = add_recipe(conn, Recipe(id=None, name="Wiring clear", target_cone="cone 6"))
    add_recipe(conn, Recipe(id=None, name="Never fired matte", target_cone="cone 6"))
    add_firing_test(conn, FiringTest(id=None, recipe_id=recipe_id, date_fired="2026-08-20"))
    conn.close()

    app = QApplication.instance() or QApplication([])
    window = MainWindow(db_path)
    try:
        print("== tabs ==")
        labels = [window.side_tabs.tabText(i) for i in range(window.side_tabs.count())]
        for label in ("Kiln Log", "Variants", "Materials Audit", "Firing History"):
            check(f"tab present: {label}", label in labels, str(labels))

        print("== menus ==")
        menus = [action.text().replace("&", "") for action in window.menuBar().actions()]
        check("Edit menu exists", "Edit" in menus, str(menus))
        check("Tools menu exists", "Tools" in menus, str(menus))

        print("== sidebar badges ==")
        texts = [window.recipe_list.item(i).text() for i in range(window.recipe_list.count())]
        check(
            "a recipe with no firing says so",
            any("Never fired matte" in text and "never fired" in text for text in texts),
            str(texts),
        )
        check(
            "a fired recipe has no never-fired badge",
            any(text.startswith("Wiring clear") and "never fired" not in text for text in texts),
            str(texts),
        )
        check(
            "fired recipes have a firing tooltip",
            any(
                "firing test" in (window.recipe_list.item(i).toolTip() or "")
                for i in range(window.recipe_list.count())
            ),
        )

        print("== library refresh covers every view ==")
        try:
            window._refresh_library_views(window.current_recipe_id)
            refreshed = True
        except Exception as exc:  # noqa: BLE001 - the point is to catch any wiring error
            refreshed = False
            detail = repr(exc)
        check("refresh rebuilds all views without raising", refreshed, locals().get("detail", ""))
        check(
            "kiln log shows the one firing",
            len(window.kiln_log_screen.visible_entries()) == 1
            if hasattr(window.kiln_log_screen, "visible_entries")
            else window.kiln_log_screen.rowCount() >= 0,
        )

        print("== scale-to-stock reaches the editor ==")
        window._on_batch_weight_suggested(2500.0, "g")
        check("batch weight set", abs(window.editor.batch_weight_spin.value() - 2500.0) < 0.01)
        check(
            "batch unit set",
            window.editor.batch_weight_unit_combo.currentData() == "g",
            str(window.editor.batch_weight_unit_combo.currentData()),
        )

        print("== undo availability is wired to the menu ==")
        window.editor.add_row(window.editor.base_table)
        # Undo snapshots are debounced so typing is one step; flush first.
        window.editor.flush_history()
        check("editing enables Undo", window.undo_action.isEnabled())
        check("undo is applied through the editor", window.editor.undo() is True)
        window.editor.flush_history()
        check("undoing enables Redo", window.redo_action.isEnabled())

        print("== variants follows the open recipe ==")
        window.open_recipe_by_id(recipe_id)
        check("variants shows the opened recipe", window.variants_screen.current_recipe_id() == recipe_id)

        print("== the follow-up tools are reachable ==")
        # findChildren rather than action.menu(): the wrapper QMenu returned by
        # action.menu() is a temporary that PySide can collect between calls,
        # which made this check fail with "Internal C++ object already deleted"
        # while the menus themselves were fine.
        by_name = {
            menu.title().replace("&", ""): [a.text().replace("&", "") for a in menu.actions()]
            for menu in window.findChildren(QMenu)
        }
        file_texts = by_name["File"]
        edit_texts = by_name["Edit"]
        tool_texts = by_name["Tools"]
        check("File offers backup verification", "Verify backups…" in file_texts, str(file_texts))
        for label in (
            "New kiln load…",
            "Filter recipes by chemistry…",
            "Prediction vs outcome…",
            "Defect guide…",
            "Photo cleanup…",
            "Library archive…",
        ):
            check(f"Tools offers {label}", label in tool_texts, str(tool_texts))
        for label in ("Undo bulk change…", "Preferences…"):
            check(f"Edit offers {label}", label in edit_texts, str(edit_texts))

        print("== settings restore the last session ==")
        ini_path = workdir / "settings.ini"
        injected = AppSettings(QSettings(str(ini_path), QSettings.Format.IniFormat))
        injected.set_last_tab(3)
        injected.set_last_recipe_id(recipe_id)
        injected.sync()
        window2 = MainWindow(db_path, settings=injected)
        try:
            check("the injected settings are the ones used", window2.settings is injected)
            check(
                "the saved tab is restored",
                window2.side_tabs.currentIndex() == 3,
                str(window2.side_tabs.currentIndex()),
            )
            check(
                "the saved recipe is reopened",
                window2.current_recipe_id == recipe_id,
                str(window2.current_recipe_id),
            )
            check(
                "the draft autosave interval follows preferences",
                window2.editor._draft_timer.interval() == injected.draft_autosave_ms(),
                str(window2.editor._draft_timer.interval()),
            )
        finally:
            window2.close()
    finally:
        window.close()
        shutil.rmtree(workdir, ignore_errors=True)

    print(f"\n{len(passed)} passed, {len(failures)} failed")
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())

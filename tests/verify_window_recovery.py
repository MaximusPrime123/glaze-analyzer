"""
The window's failure paths: a damaged database, the copy taken on the way out,
the notes that must outlive the next message, and the connection that has to
keep working after a restore.

These are the paths a user only meets when something has already gone wrong,
which is exactly why none of them was exercised before: the ordinary suites
open a sound database, close a clean window and never ask what happens when the
file is corrupt or the copy fails. Each check here either removes a specific
safety behaviour or proves it fires, so a regression shows up as a failure
rather than as a silent loss of the user's work.

Run: python tests/verify_window_recovery.py
"""

from __future__ import annotations

import os
import sqlite3
import sys
import tempfile
import time
from pathlib import Path

# Must be set before PySide6 is imported, or Qt tries to reach a display.
os.environ["QT_QPA_PLATFORM"] = "offscreen"

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import QApplication, QMessageBox as RealQMessageBox

import ui.main_window as main_window_module
from core.backup import create_backup, inspect_backup, integrity_problems, list_backups
from core.database import get_connection, init_db
from core.models import (
    Recipe,
    add_recipe,
    delete_recipe,
    list_recipes,
    set_recipe_hero_photo,
    upsert_inventory,
)
from core.seed import seed_materials
from ui.main_window import NOTES_MAX_WIDTH, MainWindow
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


def settings_for(workdir: Path, name: str) -> AppSettings:
    """Settings in a throwaway ini, never the user's real store."""
    return AppSettings(QSettings(str(workdir / name), QSettings.Format.IniFormat))


def message_box_recorder():
    """A QMessageBox stand-in that records instead of blocking."""

    class Recorder:
        StandardButton = RealQMessageBox.StandardButton
        boxes: list[tuple[str, str]] = []

        @classmethod
        def warning(cls, _parent, title, text, *_args, **_kwargs):
            cls.boxes.append((title, text))
            return cls.StandardButton.Ok

        @classmethod
        def critical(cls, _parent, title, text, *_args, **_kwargs):
            cls.boxes.append((title, text))
            return cls.StandardButton.Ok

        @classmethod
        def information(cls, _parent, title, text, *_args, **_kwargs):
            cls.boxes.append((title, text))
            return cls.StandardButton.Ok

        @classmethod
        def question(cls, *_args, **_kwargs):
            return cls.StandardButton.Yes

    return Recorder


def damage_last_page(db_path: Path) -> None:
    """Overwrite the tail of the file, leaving its header/schema intact.

    A file damaged this way still connects and still reports its tables, so the
    window reaches its integrity check exactly as it would after a partial
    crash or a bad sector. The rows written here are a large undo-journal
    payload, which startup never reads -- so the damage is visible to the
    integrity check without breaking the queries the window runs first.
    """
    data = bytearray(db_path.read_bytes())
    # A page header, not arbitrary bytes near the end: the type byte is what
    # makes SQLite report the page as malformed. Damaging free space (the last
    # few bytes) is silently ignored by integrity_check.
    start = max(4096, (len(data) // 4096 - 1) * 4096)
    for index in range(start, min(len(data), start + 64)):
        data[index] = 0xFF
    db_path.write_bytes(bytes(data))


def prepare_damaged_database(workdir: Path) -> Path:
    db_path = workdir / "damaged" / "glaze_analyzer.db"
    conn = init_db(db_path)
    seed_materials(conn)
    for index in range(5):
        add_recipe(conn, Recipe(id=None, name=f"Damaged victim {index}", target_cone="cone 6"))
    # Push the file's last pages into a table the startup path never queries.
    payload = '{"note": "' + ("x" * 4000) + '"}'
    for index in range(120):
        conn.execute(
            "INSERT INTO undo_journal (label, payload) VALUES (?, ?)",
            (f"Padding {index}", payload),
        )
    conn.commit()
    conn.close()
    damage_last_page(db_path)
    return db_path


def main() -> int:
    workdir = Path(tempfile.mkdtemp(prefix="glaze_window_recovery_"))
    app = QApplication.instance() or QApplication([])
    windows = []

    try:
        print("== a damaged database at startup ==")
        damaged = prepare_damaged_database(workdir)
        connected = False
        try:
            probe = get_connection(damaged)
        except sqlite3.DatabaseError as exc:
            problems = [str(exc)]
        else:
            connected = True
            try:
                problems = integrity_problems(probe)
            except sqlite3.DatabaseError as exc:
                problems = [str(exc)]
            probe.close()
        check(
            "the damaged copy still connects, so the startup path is reachable",
            connected,
            str(damaged),
        )
        check(
            "the damage is one PRAGMA integrity_check reports",
            bool(problems),
            "the crafted damage was invisible: " + str(problems),
        )

        Recorder = message_box_recorder()
        original_message_box = main_window_module.QMessageBox
        main_window_module.QMessageBox = Recorder
        try:
            damaged_win = MainWindow(damaged, settings=settings_for(workdir, "damaged.ini"))
        finally:
            main_window_module.QMessageBox = original_message_box
        windows.append(damaged_win)

        titles = [title for title, _text in Recorder.boxes]
        check(
            "a damaged database is reported once at startup",
            titles.count("Database problem") == 1,
            str(Recorder.boxes),
        )
        warning_text = next(
            (text for title, text in Recorder.boxes if title == "Database problem"), ""
        )
        check(
            "the warning says what failed and where the way out is",
            "integrity check" in warning_text and "Restore a backup" in warning_text,
            warning_text[:200],
        )
        check(
            "the window still opens, with its recipes readable",
            damaged_win.recipe_list.count() == len(list_recipes(damaged_win.conn)),
            f"sidebar={damaged_win.recipe_list.count()} rows={len(list_recipes(damaged_win.conn))}",
        )
        damaged_win.editor.mark_clean()

        sound_path = workdir / "sound.db"
        sound_conn = init_db(sound_path)
        seed_materials(sound_conn)
        add_recipe(sound_conn, Recipe(id=None, name="Sound recipe", target_cone="cone 6"))
        sound_conn.close()
        QuietRecorder = message_box_recorder()
        original_message_box = main_window_module.QMessageBox
        main_window_module.QMessageBox = QuietRecorder
        try:
            sound_win = MainWindow(sound_path, settings=settings_for(workdir, "sound.ini"))
        finally:
            main_window_module.QMessageBox = original_message_box
        windows.append(sound_win)
        check(
            "a sound database is not reported",
            [title for title, _text in QuietRecorder.boxes] == [],
            str(QuietRecorder.boxes),
        )
        sound_win.editor.mark_clean()

        print("== a recipe deleted outside the window clears the editor ==")
        gone_id = add_recipe(
            sound_win.conn, Recipe(id=None, name="Vanished recipe", target_cone="cone 6")
        )
        sound_win._reload_recipe_list()
        sound_win.open_recipe_by_id(gone_id)
        sound_win.editor.mark_clean()
        gone_item = next(
            item
            for item in (
                sound_win.recipe_list.item(row)
                for row in range(sound_win.recipe_list.count())
            )
            if item.data(Qt.ItemDataRole.UserRole) == gone_id
        )
        delete_recipe(sound_win.conn, gone_id)
        sound_win._on_recipe_selected(gone_item, None)
        check(
            "a recipe deleted outside the window clears the editor",
            sound_win.current_recipe_id is None
            and sound_win.editor.name_edit.text() == "",
            f"id={sound_win.current_recipe_id} "
            f"name={sound_win.editor.name_edit.text()!r}",
        )
        sound_win.editor.mark_clean()

        print("== the automatic copy on the way out ==")
        exit_db = workdir / "exit" / "glaze_analyzer.db"
        conn = init_db(exit_db)
        seed_materials(conn)
        conn.close()
        exit_win = MainWindow(exit_db, settings=settings_for(workdir, "exit.ini"))
        windows.append(exit_win)
        exit_win.editor.mark_clean()
        closed = exit_win.close()
        copies = list_backups(exit_db)
        check(
            "closing writes a copy when the newest one is missing",
            closed is True and len(copies) == 1,
            f"closed={closed} copies={len(copies)}",
        )
        check(
            "the copy taken on exit is a usable database",
            bool(copies) and inspect_backup(copies[0]) == [],
            str(inspect_backup(copies[0]) if copies else "no copy"),
        )

        second_win = MainWindow(exit_db, settings=settings_for(workdir, "exit2.ini"))
        windows.append(second_win)
        second_win.editor.mark_clean()
        before = len(list_backups(exit_db))
        second_win.close()
        check(
            "a fresh copy means closing adds none",
            len(list_backups(exit_db)) == before,
            f"{before} before, {len(list_backups(exit_db))} after",
        )

        failing_db = workdir / "failing_exit" / "glaze_analyzer.db"
        conn = init_db(failing_db)
        conn.close()
        failing_win = MainWindow(failing_db, settings=settings_for(workdir, "failing.ini"))
        windows.append(failing_win)
        failing_win.editor.mark_clean()

        def refuse_to_copy(*_args, **_kwargs):
            raise OSError("the disk is full")

        original_create = main_window_module.create_backup
        main_window_module.create_backup = refuse_to_copy
        try:
            closed = failing_win.close()
        finally:
            main_window_module.create_backup = original_create
        check(
            "a failed automatic copy still lets the window close",
            closed is True and failing_win.isHidden(),
            f"closed={closed} hidden={failing_win.isHidden()}",
        )

        print("== notes that outlive the next message ==")
        notes_db = workdir / "notes" / "glaze_analyzer.db"
        conn = init_db(notes_db)
        seed_materials(conn)
        notes_recipe = add_recipe(
            conn, Recipe(id=None, name="Notes victim", target_cone="cone 6")
        )
        set_recipe_hero_photo(conn, notes_recipe, "missing-from-disk.png")
        material_id = conn.execute("SELECT id FROM materials ORDER BY name LIMIT 1").fetchone()[0]
        upsert_inventory(conn, material_id, 0.0, "lb", 5.0)
        conn.close()

        notes_win = MainWindow(notes_db, settings=settings_for(workdir, "notes.ini"))
        windows.append(notes_win)
        notes_win.editor.mark_clean()
        notes_win._refresh_notes()
        shown = notes_win.notes_label.text()
        check(
            "every standing note appears together",
            "No database backup yet" in shown
            and "photo file(s) referenced but missing" in shown
            and "at or below their reorder threshold" in shown,
            shown,
        )
        check(
            "the notes are visible without a message to carry them",
            not notes_win.notes_label.isHidden(),
            f"hidden={notes_win.notes_label.isHidden()}",
        )
        notes_win.statusBar().showMessage("Materials merged.")
        check(
            "an operation message takes the line without erasing the notes",
            notes_win.statusBar().currentMessage() == "Materials merged."
            and notes_win.notes_label.text() == shown
            and not notes_win.notes_label.isHidden(),
            f"message={notes_win.statusBar().currentMessage()!r} "
            f"notes={notes_win.notes_label.text()!r}",
        )
        check(
            "the full notes are also the tooltip",
            notes_win.notes_label.toolTip() == "\n".join(shown.split(" · ")),
            repr(notes_win.notes_label.toolTip()),
        )

        notes_win.show()
        app.processEvents()
        label_width = notes_win.notes_label.width()
        message_room = notes_win.notes_label.x()
        check(
            "long notes leave the operation message its room",
            notes_win.notes_label.text() == shown
            and label_width <= NOTES_MAX_WIDTH
            and message_room >= 400,
            f"label={label_width}px, room left of it={message_room}px",
        )
        notes_win.hide()

        create_backup(notes_win.conn, notes_db)
        set_recipe_hero_photo(notes_win.conn, notes_recipe, "")
        upsert_inventory(notes_win.conn, material_id, 80.0, "lb", 5.0)
        notes_win._refresh_notes()
        check(
            "the notes clear once nothing is wrong",
            notes_win.notes_label.isHidden() and notes_win.notes_label.text() == "",
            f"hidden={notes_win.notes_label.isHidden()} text={notes_win.notes_label.text()!r}",
        )

        print("== Warn after days and the backup note ==")
        oldest = list_backups(notes_db)[0]
        old_time = time.time() - 3 * 86400
        os.utime(oldest, (old_time, old_time))
        notes_win.settings.set_backup_stale_days(14)
        notes_win._apply_preferences()
        check(
            "a backup younger than Warn after days raises no note",
            "Last database backup" not in notes_win.notes_label.text(),
            notes_win.notes_label.text(),
        )
        notes_win.settings.set_backup_stale_days(1)
        notes_win._apply_preferences()
        check(
            "Warn after days controls the stale backup note",
            "Last database backup was 3 days ago" in notes_win.notes_label.text(),
            notes_win.notes_label.text(),
        )
        notes_win._on_backup_now()
        check(
            "Back up now clears the stale note at once",
            "Last database backup" not in notes_win.notes_label.text(),
            notes_win.notes_label.text(),
        )
        notes_win.settings.set_backup_stale_days(7)

        print("== the connection still writes after a restore ==")
        restore_db = workdir / "restore" / "glaze_analyzer.db"
        conn = init_db(restore_db)
        seed_materials(conn)
        add_recipe(conn, Recipe(id=None, name="Before restore", target_cone="cone 6"))
        create_backup(conn, restore_db)
        conn.close()

        restore_win = MainWindow(restore_db, settings=settings_for(workdir, "restore.ini"))
        windows.append(restore_win)
        restore_win.editor.mark_clean()

        class FakeFileDialog:
            chosen = ("", "")

            @classmethod
            def getOpenFileName(cls, *_args, **_kwargs):
                return cls.chosen

        RestoreRecorder = message_box_recorder()
        original_message_box = main_window_module.QMessageBox
        original_file_dialog = main_window_module.QFileDialog
        main_window_module.QMessageBox = RestoreRecorder
        main_window_module.QFileDialog = FakeFileDialog
        try:
            FakeFileDialog.chosen = (str(list_backups(restore_db)[0]), "")
            restore_win._on_restore_from_backup()
        finally:
            main_window_module.QMessageBox = original_message_box
            main_window_module.QFileDialog = original_file_dialog

        added = add_recipe(
            restore_win.conn,
            Recipe(id=None, name="Written after restore", target_cone="cone 6"),
        )
        check(
            "the window's own connection still writes after a restore",
            any(recipe.id == added for recipe in list_recipes(restore_win.conn)),
            f"{len(list_recipes(restore_win.conn))} rows on the window's connection",
        )
        fresh = get_connection(restore_db)
        try:
            check(
                "a second connection sees what was written after the restore",
                any(recipe.name == "Written after restore" for recipe in list_recipes(fresh)),
                str([recipe.name for recipe in list_recipes(fresh)]),
            )
        finally:
            fresh.close()
        restore_win.editor.mark_clean()

    finally:
        for window in windows:
            try:
                window.editor.mark_clean()
                window.close()
            except Exception:  # a window already closed by a check above
                pass

    print()
    print(f"{len(passed)} passed, {len(failures)} failed")
    for name in failures:
        print(f"  FAILED: {name}")
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())

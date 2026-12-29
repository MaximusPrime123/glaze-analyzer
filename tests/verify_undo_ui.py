"""
The undo dialog and the bulk-operation helper.

Why this suite exists: the journal logic has its own suite; what can still go
wrong here is the human side -- showing the wrong point, undoing without
asking, leaving the button live when there is nothing to undo, or a failed
merge leaving the library half-changed because nothing called restore.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtWidgets import QApplication, QLabel

from support import seeded_conn

from core.models import Material, add_material, get_material_by_name
from core.undo_journal import list_undo_points, record_undo_point
from ui import bulk_operation
from ui.bulk_operation import BulkOperationError, run_bulk_operation
from ui.undo_journal_dialog import UndoJournalDialog
from ui_dialog_support import table_state

app = QApplication.instance() or QApplication([])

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


def _add(conn, name: str) -> None:
    add_material(conn, Material(id=None, name=name))


print("== an empty journal says so ==")
conn = seeded_conn("undo_ui")
try:
    dialog = UndoJournalDialog(conn)
    intro_text = " ".join(label.text() for label in dialog.findChildren(QLabel))
    check(
        "the introduction names phone imports",
        "phone import" in intro_text,
        intro_text,
    )
    check("no rows are shown", dialog.table.rowCount() == 0, str(dialog.table.rowCount()))
    check("the empty state is visible", dialog.empty_label.isVisibleTo(dialog), "")
    check("there is nothing to select", dialog.selected_point() is None, "")
    check("the undo button is disabled", not dialog.undo_button.isEnabled(), "")
    check("undoing nothing returns an empty label", dialog.undo_selected() == "", "")
    dialog.close()

    print("== points are listed newest first, with their size ==")
    record_undo_point(conn, "First bulk change")
    _add(conn, "Material added after the first point")
    record_undo_point(conn, "Second bulk change")
    dialog = UndoJournalDialog(conn)
    dialog.show()
    check("both points are listed", dialog.table.rowCount() == 2, str(dialog.table.rowCount()))
    app.processEvents()
    undo_layout = table_state(dialog.table)
    check(
        "the journal table keeps one-line rows with every cell readable",
        len(undo_layout["row_heights"]) == 1
        and not dialog.table.wordWrap()
        and undo_layout["cells"] == dialog.table.rowCount() * 3
        and undo_layout["tooltips"],
        str(undo_layout),
    )
    check("the newest point comes first", dialog.table.item(0, 1).text() == "Second bulk change", dialog.table.item(0, 1).text())
    check("the older point follows", dialog.table.item(1, 1).text() == "First bulk change", dialog.table.item(1, 1).text())
    check("each point reports how many rows it holds", int(dialog.table.item(0, 2).text().replace(",", "")) > 0, dialog.table.item(0, 2).text())
    check("the empty state is hidden when points exist", not dialog.empty_label.isVisibleTo(dialog), "")
    check("the undo button is disabled until a row is picked", not dialog.undo_button.isEnabled(), "")

    print("== declining the confirmation changes nothing ==")
    dialog.table.selectRow(1)
    check("selecting a row enables undo", dialog.undo_button.isEnabled(), "")
    check("the selected point is the older one", dialog.selected_point().label == "First bulk change", str(dialog.selected_point()))
    dialog.confirm = lambda title, text: False
    check("declining returns no label", dialog.undo_selected() == "", "")
    check(
        "the material added later is still there",
        get_material_by_name(conn, "Material added after the first point") is not None,
        "",
    )
    check("both points are still listed", len(list_undo_points(conn)) == 2, str(len(list_undo_points(conn))))

    print("== confirming restores and reports ==")
    undone_labels: list[str] = []
    changed: list[bool] = []
    dialog.undone.connect(undone_labels.append)
    dialog.points_changed.connect(lambda: changed.append(True))
    dialog.confirm = lambda title, text: True
    label = dialog.undo_selected()
    check("undo reports the operation it undid", label == "First bulk change", label)
    check("the signal carries the label", undone_labels == ["First bulk change"], str(undone_labels))
    check("the host is told the list changed", bool(changed), str(changed))
    check(
        "the later material is gone",
        get_material_by_name(conn, "Material added after the first point") is None,
        "",
    )
    check(
        "the point and everything newer are consumed",
        list_undo_points(conn) == [],
        str(list_undo_points(conn)),
    )
    check("the table empties itself", dialog.table.rowCount() == 0, str(dialog.table.rowCount()))
    check("the empty state returns", dialog.empty_label.isVisibleTo(dialog), "")
    dialog.close()

    print("== a failed bulk operation rolls itself back ==")

    def _fail_after_adding() -> None:
        _add(conn, "Half-finished merge")
        raise ValueError("simulated merge failure")

    raised = False
    try:
        run_bulk_operation(conn, "Merge materials", _fail_after_adding)
    except ValueError:
        raised = True
    check("the original error reaches the caller", raised, "")
    check(
        "the half-done change is gone",
        get_material_by_name(conn, "Half-finished merge") is None,
        "",
    )
    check("the rollback consumed its own point", list_undo_points(conn) == [], str(list_undo_points(conn)))

    print("== a successful operation keeps its point until asked ==")

    def _succeed() -> str:
        _add(conn, "Merged material")
        return "done"

    point_id, result = run_bulk_operation(conn, "Merge materials", _succeed)
    check("the helper returns the point id", isinstance(point_id, int) and point_id > 0, str(point_id))
    check("the helper returns the action's result", result == "done", str(result))
    check("the change is applied", get_material_by_name(conn, "Merged material") is not None, "")
    points = list_undo_points(conn)
    check("the point remains available", len(points) == 1 and points[0].label == "Merge materials", str(points))

    print("== a cancelled operation leaves no point behind ==")
    cancelled_id, _ = run_bulk_operation(conn, "Import materials", lambda: None)
    check("a no-op action still records a point", len(list_undo_points(conn)) == 2, str(list_undo_points(conn)))
    bulk_operation.discard_undo_point(conn, cancelled_id)
    check(
        "discarding removes only that point",
        [point.label for point in list_undo_points(conn)] == ["Merge materials"],
        str(list_undo_points(conn)),
    )

    print("== a rollback that itself fails is not hidden ==")
    original_restore = bulk_operation.restore_point
    try:
        bulk_operation.restore_point = lambda conn, point_id: (_ for _ in ()).throw(
            RuntimeError("disk gone")
        )

        def _fail_again() -> None:
            _add(conn, "Another half change")
            raise ValueError("simulated failure")

        message = ""
        try:
            run_bulk_operation(conn, "Import materials", _fail_again)
        except BulkOperationError as exc:
            message = str(exc)
        check("the rollback failure is reported as such", "could not be rolled back" in message, message)
        check("the report names the operation", "Import materials" in message, message)
        check("the underlying failure is chained", isinstance(BulkOperationError("x"), RuntimeError), "")
    finally:
        bulk_operation.restore_point = original_restore
finally:
    conn.close()

print()
print("== undoing a phone import offers to remove its copy ==")
from core import phone_import

conn = seeded_conn("undo_phone_copy")
try:
    class Answers:
        """Stand in for the question box: one answer per question, in order."""

        def __init__(self, replies: list[bool]) -> None:
            self.replies = list(replies)
            self.asked: list[tuple[str, str]] = []

        def __call__(self, title: str, text: str) -> bool:
            self.asked.append((title, text))
            return self.replies.pop(0)

    def linked_import(label: str) -> tuple[int, Path]:
        """A point with one history line that names a real copy, as an import leaves."""
        point = record_undo_point(conn, label)
        copies_folder = phone_import.copy_folder(conn)
        copies_folder.mkdir(parents=True, exist_ok=True)
        copy = copies_folder / f"phone-recipes-2026-12-1{point}.json"
        copy.write_text("{}", encoding="utf-8")
        conn.execute(
            "INSERT INTO phone_import_runs (file_name, made, added, undo_point, copy_path) "
            "VALUES (?, '2026-12-10', 1, ?, ?)",
            (copy.name, point, str(copy)),
        )
        conn.commit()
        return point, copy

    point, copy = linked_import("Phone import")
    dialog = UndoJournalDialog(conn)
    dialog.table.selectRow(0)
    answers = Answers([True, False])
    dialog.confirm = answers
    dialog.undo_selected()
    check("it asks about the undo first, then the copy", len(answers.asked) == 2, str(answers.asked))
    check(
        "the second question is the copy question",
        "copy" in answers.asked[1][0].lower(),
        answers.asked[1][0],
    )
    check("the question names the file", copy.name in answers.asked[1][1], answers.asked[1][1])
    check("the question names the folder", copy.parent.name in answers.asked[1][1], answers.asked[1][1])
    check("a No keeps the copy", copy.is_file())
    check(
        "and the window says nothing was removed",
        dialog.status_label.isHidden() and dialog.status_label.text() == "",
        dialog.status_label.text(),
    )

    point, copy = linked_import("Phone import")
    dialog = UndoJournalDialog(conn)
    dialog.table.selectRow(0)
    answers = Answers([True, True])
    dialog.confirm = answers
    dialog.undo_selected()
    check("a Yes removes the copy", not copy.is_file())
    check(
        "and says so",
        not dialog.status_label.isHidden()
        and "Removed 1 copy" in dialog.status_label.text(),
        dialog.status_label.text(),
    )

    # Any other bulk change asks once, about the undo only.
    point = record_undo_point(conn, "Merge materials")
    dialog = UndoJournalDialog(conn)
    dialog.table.selectRow(0)
    answers = Answers([True])
    dialog.confirm = answers
    dialog.undo_selected()
    check(
        "a change with no copy asks one question only",
        len(answers.asked) == 1,
        str(answers.asked),
    )
    check("and the copy line stays hidden", dialog.status_label.isHidden())
finally:
    conn.close()

total = len(passed) + len(failures)
print(f"\n{len(passed)} passed, {len(failures)} failed")
if failures:
    print("FAILURES:")
    for name in failures:
        print(f"  - {name}")
sys.exit(1 if failures else 0)

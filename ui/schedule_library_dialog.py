"""
Saved kiln schedule library: a manager for named ramp/hold programs.

The library is the reusable side of a schedule. A firing test and a kiln load
still store the program they actually ran; this dialog is where the studio
keeps the handful of programs it uses again and again (a bisque, a cone 6
glaze firing, a slow cool), so they do not have to be retyped.

`SavedSchedulePicker` is the small row embedded in both firing dialogs: pick a
saved schedule, click Apply, and its steps replace the schedule editor's rows.
Selecting a name alone never changes the firing -- that is the whole point of
the separate Apply button.
"""

from __future__ import annotations

import sqlite3
from typing import Callable, Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from core.schedules import (
    KilnSchedule,
    add_schedule,
    delete_schedule,
    duplicate_schedule,
    format_schedule,
    get_schedule,
    list_schedules,
    update_schedule,
)
from ui.error_reporting import report_write_failure
from ui.schedule_editor import ScheduleEditor
from ui.screen_fit import ScreenFittingDialog

KIND_PRESETS = ["", "Bisque", "Glaze", "Custom"]


class ScheduleLibraryDialog(ScreenFittingDialog):
    """Create, edit, duplicate and delete saved kiln schedules."""

    schedulesChanged = Signal()

    def __init__(self, conn, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._conn = conn
        self._current_id: Optional[int] = None
        self._loaded_snapshot: tuple = self._blank_snapshot()
        self._loading = False

        # Injectable so a suite can answer without a modal box. The defaults
        # ask; a discarded edit is the risky choice, so its default is No.
        self.confirm_discard: Callable[[], bool] = self._ask_discard
        self.confirm_delete: Callable[[], bool] = self._ask_delete

        self.setWindowTitle("Kiln Schedules")
        self.resize(760, 620)

        self.schedules_list = QListWidget(self)
        self.schedules_list.setMinimumWidth(190)
        self.schedules_list.currentItemChanged.connect(self._on_selection_changed)

        self.new_btn = QPushButton("New", self)
        self.new_btn.clicked.connect(self._on_new)
        self.duplicate_btn = QPushButton("Duplicate", self)
        self.duplicate_btn.clicked.connect(self._on_duplicate)
        self.delete_btn = QPushButton("Delete", self)
        self.delete_btn.clicked.connect(self._on_delete)

        list_buttons = QHBoxLayout()
        list_buttons.addWidget(self.new_btn)
        list_buttons.addWidget(self.duplicate_btn)
        list_buttons.addWidget(self.delete_btn)

        left = QVBoxLayout()
        left.addWidget(QLabel("Saved schedules", self))
        left.addWidget(self.schedules_list, 1)
        left.addLayout(list_buttons)

        self.name_edit = QLineEdit(self)
        self.name_edit.setPlaceholderText("e.g. Cone 6 glaze, slow cool")
        self.kind_combo = QComboBox(self)
        self.kind_combo.setEditable(True)
        self.kind_combo.addItems(KIND_PRESETS)
        self.notes_edit = QTextEdit(self)
        self.notes_edit.setFixedHeight(70)
        self.notes_edit.setPlaceholderText("What this program is for, kiln, shelves, soak notes")

        form = QFormLayout()
        form.addRow("Name", self.name_edit)
        form.addRow("Kind", self.kind_combo)
        form.addRow("Notes", self.notes_edit)

        self.schedule_editor = ScheduleEditor(self)
        self.save_btn = QPushButton("Save schedule", self)
        self.save_btn.clicked.connect(self._on_save)
        self.close_btn = QPushButton("Close", self)
        self.close_btn.clicked.connect(self.reject)

        self.status_label = QLabel(self)
        self.status_label.setWordWrap(True)
        self.status_label.setStyleSheet("color: #666; font-size: 11px;")

        save_row = QHBoxLayout()
        save_row.addWidget(self.status_label, 1)
        save_row.addWidget(self.save_btn)
        save_row.addWidget(self.close_btn)

        right = QVBoxLayout()
        right.addLayout(form)
        right.addWidget(QLabel("<b>Ramp and hold steps</b>", self))
        right.addWidget(self.schedule_editor, 1)
        right.addLayout(save_row)

        layout = QHBoxLayout(self)
        layout.addLayout(left)
        layout.addLayout(right, 1)

        self._refresh_list()

    # -- public helpers ----------------------------------------------------

    def current_schedule(self) -> Optional[KilnSchedule]:
        if self._current_id is None:
            return None
        return get_schedule(self._conn, self._current_id)

    # -- list and form -----------------------------------------------------

    @staticmethod
    def _blank_snapshot() -> tuple:
        return ("", "", "", ())

    def _snapshot(self) -> tuple:
        steps = tuple(
            (step["rate_c_per_hour"], step["target_c"], step["hold_min"])
            for step in self.schedule_editor.schedule()
        )
        return (
            self.name_edit.text().strip(),
            self.kind_combo.currentText().strip(),
            self.notes_edit.toPlainText().strip(),
            steps,
        )

    def _dirty(self) -> bool:
        return self._snapshot() != self._loaded_snapshot

    def _refresh_list(self, select_id: Optional[int] = None) -> None:
        wanted = select_id if select_id is not None else self._current_id
        self._loading = True
        try:
            self.schedules_list.clear()
            for schedule in list_schedules(self._conn):
                item = QListWidgetItem(schedule.name)
                item.setData(Qt.ItemDataRole.UserRole, schedule.id)
                summary = format_schedule(schedule)
                if summary:
                    item.setToolTip(summary)
                self.schedules_list.addItem(item)
            row = -1
            if wanted is not None:
                for index in range(self.schedules_list.count()):
                    if self.schedules_list.item(index).data(Qt.ItemDataRole.UserRole) == wanted:
                        row = index
                        break
            if row < 0 and self.schedules_list.count():
                row = 0
            if row >= 0:
                self.schedules_list.setCurrentRow(row)
            else:
                self.schedules_list.setCurrentItem(None)
        finally:
            self._loading = False
        if row >= 0:
            self._load_id(
                self.schedules_list.item(row).data(Qt.ItemDataRole.UserRole)
            )
        else:
            self._clear_form()

    def _load_id(self, schedule_id: int) -> None:
        schedule = get_schedule(self._conn, schedule_id)
        if schedule is None:
            self._refresh_list(select_id=None)
            return
        self._current_id = schedule.id
        self.name_edit.setText(schedule.name)
        self.kind_combo.setCurrentText(schedule.kind)
        self.notes_edit.setPlainText(schedule.notes)
        self.schedule_editor.set_schedule(schedule.steps)
        self._loaded_snapshot = self._snapshot()
        self._set_status("")

    def _clear_form(self) -> None:
        self._current_id = None
        self.name_edit.clear()
        self.kind_combo.setCurrentText("")
        self.notes_edit.clear()
        self.schedule_editor.set_schedule([])
        self._loaded_snapshot = self._blank_snapshot()
        self._set_status("")

    def _set_status(self, text: str, error: bool = False) -> None:
        self.status_label.setText(text)
        self.status_label.setStyleSheet(
            "color: #b00020; font-size: 11px;" if error else "color: #666; font-size: 11px;"
        )

    def _on_selection_changed(self, current: QListWidgetItem, previous: QListWidgetItem) -> None:
        if self._loading or current is None:
            return
        if self._dirty() and not self.confirm_discard():
            # Put the previous choice back without asking again.
            self._loading = True
            try:
                self.schedules_list.setCurrentItem(previous)
            finally:
                self._loading = False
            return
        self._load_id(current.data(Qt.ItemDataRole.UserRole))

    # -- actions -----------------------------------------------------------

    def _on_new(self) -> None:
        if not self._maybe_discard():
            return
        self.schedules_list.setCurrentItem(None)
        self._clear_form()
        self.name_edit.setFocus()
        self._set_status("New schedule — give it a name and at least one step.")

    def _on_save(self) -> None:
        schedule = KilnSchedule(
            id=self._current_id,
            name=self.name_edit.text(),
            kind=self.kind_combo.currentText(),
            notes=self.notes_edit.toPlainText(),
            steps=self.schedule_editor.schedule(),
        )
        try:
            if self._current_id is None:
                saved_id = add_schedule(self._conn, schedule)
            else:
                update_schedule(self._conn, schedule)
                saved_id = self._current_id
        except ValueError as exc:
            self._set_status(str(exc), error=True)
            return
        except sqlite3.Error as exc:
            report_write_failure(self, "Couldn't save the kiln schedule", exc)
            return
        self._refresh_list(select_id=saved_id)
        self._set_status(f"Saved “{schedule.name.strip()}”.")
        self.schedulesChanged.emit()

    def _on_duplicate(self) -> None:
        if self._current_id is None:
            self._set_status("Select a schedule to duplicate.", error=True)
            return
        if not self._maybe_discard():
            return
        try:
            copy_id = duplicate_schedule(self._conn, self._current_id)
        except ValueError as exc:
            self._set_status(str(exc), error=True)
            return
        except sqlite3.Error as exc:
            report_write_failure(self, "Couldn't duplicate the kiln schedule", exc)
            return
        self._refresh_list(select_id=copy_id)
        self._set_status("Duplicated. Edit the copy, then save it.")
        self.schedulesChanged.emit()

    def _on_delete(self) -> None:
        if self._current_id is None:
            self._set_status("Select a schedule to delete.", error=True)
            return
        if not self.confirm_delete():
            return
        try:
            delete_schedule(self._conn, self._current_id)
        except sqlite3.Error as exc:
            report_write_failure(self, "Couldn't delete the kiln schedule", exc)
            return
        self._current_id = None
        self._refresh_list()
        self._set_status("Deleted.")
        self.schedulesChanged.emit()

    def reject(self) -> None:
        """Close only after the unsaved edits are saved or discarded."""
        if self._loading or self._maybe_discard():
            super().reject()

    # -- confirmation defaults --------------------------------------------

    def _maybe_discard(self) -> bool:
        return True if not self._dirty() else self.confirm_discard()

    def _ask_discard(self) -> bool:
        answer = QMessageBox.question(
            self,
            "Discard unsaved changes?",
            "This schedule has changes that are not saved. Discard them?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return answer == QMessageBox.StandardButton.Yes

    def _ask_delete(self) -> bool:
        answer = QMessageBox.question(
            self,
            "Delete this schedule?",
            "The saved schedule will be removed. Firings that already ran it keep their own copy.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return answer == QMessageBox.StandardButton.Yes


class SavedSchedulePicker(QWidget):
    """Pick a saved schedule and apply its steps to a ScheduleEditor.

    Selecting a name is deliberately passive. Only Apply changes the editor,
    so browsing the library can never rewrite a firing by accident.
    """

    def __init__(self, conn, editor: ScheduleEditor, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._conn = conn
        self._editor = editor

        self.combo = QComboBox(self)
        self.combo.setMinimumWidth(190)
        self.apply_btn = QPushButton("Apply", self)
        self.apply_btn.setToolTip("Replace the schedule below with the selected saved schedule")
        self.apply_btn.clicked.connect(self._on_apply)
        self.manage_btn = QPushButton("Manage…", self)
        self.manage_btn.clicked.connect(self._on_manage)

        self.status_label = QLabel(self)
        self.status_label.setStyleSheet("color: #666; font-size: 11px;")
        self.status_label.setWordWrap(True)

        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self.combo, 1)
        row.addWidget(self.apply_btn)
        row.addWidget(self.manage_btn)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addLayout(row)
        layout.addWidget(self.status_label)

        self.refresh()

    def refresh(self, select_id: Optional[int] = None) -> None:
        wanted = select_id if select_id is not None else self.combo.currentData()
        self.combo.blockSignals(True)
        try:
            self.combo.clear()
            self.combo.addItem("— saved schedule —", None)
            for schedule in list_schedules(self._conn):
                self.combo.addItem(schedule.name, schedule.id)
                summary = format_schedule(schedule)
                self.combo.setItemData(
                    self.combo.count() - 1,
                    summary or "No steps recorded",
                    Qt.ItemDataRole.ToolTipRole,
                )
            index = self.combo.findData(wanted) if wanted is not None else 0
            self.combo.setCurrentIndex(index if index >= 0 else 0)
        finally:
            self.combo.blockSignals(False)

    def _on_apply(self) -> None:
        schedule_id = self.combo.currentData()
        if not isinstance(schedule_id, int):
            self.status_label.setText("Choose a saved schedule first.")
            return
        schedule = get_schedule(self._conn, schedule_id)
        if schedule is None:
            self.refresh()
            self.status_label.setText("That schedule no longer exists. Choose another.")
            return
        self._editor.set_schedule(schedule.steps)
        self.status_label.setText(
            f"Applied “{schedule.name}”. Save this firing to keep it."
        )

    def _on_manage(self) -> None:
        dialog = ScheduleLibraryDialog(self._conn, self)
        dialog.exec()
        self.refresh()

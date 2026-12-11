"""Bring in the recipes made on the phone (File -> Import phone recipes...).

The reading and the plan live in core/phone_import.py, which has no Qt. This
window only chooses a file, shows what will happen to each recipe and asks
before anything is written.
"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from core import phone_import


class PhoneImportDialog(QDialog):
    """Choose a phone file, look at the plan, then bring it in."""

    imported = Signal(str)

    def __init__(self, conn, parent=None):
        super().__init__(parent)
        self._conn = conn
        self._export: Optional[phone_import.PhoneExport] = None
        self._rows: list[phone_import.PlannedRow] = []
        # True once an import wrote something. The window wraps the whole
        # dialog in one undoable bulk change and drops the point when nothing
        # was written.
        self.changed = False

        self.setWindowTitle("Import phone recipes")
        self.resize(780, 580)

        layout = QVBoxLayout(self)
        intro = QLabel(
            "Choose the file the phone app made: phone-recipes-YYYY-MM-DD.json. "
            "Nothing is written until you press Bring these in. After a good "
            "import the file is removed, so an old copy cannot overwrite your "
            "changes.",
            self,
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)

        pick = QHBoxLayout()
        self.choose_btn = QPushButton("Choose the phone file…", self)
        self.choose_btn.clicked.connect(self.choose_file)
        pick.addWidget(self.choose_btn)
        self.path_label = QLabel("No file chosen.", self)
        self.path_label.setStyleSheet("color: #666;")
        pick.addWidget(self.path_label, 1)
        layout.addLayout(pick)

        # Shown only for a file made with the phone's own material list: the
        # names in it may not be the names in this library, and a row that
        # cannot be matched is left out of its recipe. Said before the press.
        self.builtin_label = QLabel("", self)
        self.builtin_label.setWordWrap(True)
        self.builtin_label.setStyleSheet("color: #8a5a00;")
        self.builtin_label.setVisible(False)
        layout.addWidget(self.builtin_label)

        self.table = QTableWidget(0, 3, self)
        self.table.setHorizontalHeaderLabels(["Recipe", "What will happen", "Not in your library"])
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setColumnWidth(0, 220)
        self.table.setColumnWidth(1, 400)
        layout.addWidget(self.table, 1)

        # Shown only when a phone recipe would overwrite a recipe that was
        # edited here after the last import. Off by default: the safe answer is
        # to keep the work done in this program.
        self.conflict_box = QCheckBox(
            "Replace your copy with the phone's rows", self
        )
        self.conflict_box.setVisible(False)
        self.conflict_box.toggled.connect(self._on_conflict_toggled)
        layout.addWidget(self.conflict_box)

        self.summary_label = QLabel("", self)
        self.summary_label.setWordWrap(True)
        layout.addWidget(self.summary_label)

        # The last few files that came in, with what each one changed. A file
        # is removed after a good import, so this is the only record of it.
        self.history_label = QLabel("Earlier imports", self)
        layout.addWidget(self.history_label)
        self.history = QTableWidget(0, 3, self)
        self.history.setHorizontalHeaderLabels(["File", "Made", "What it changed"])
        self.history.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.history.setSelectionMode(QTableWidget.SelectionMode.NoSelection)
        self.history.horizontalHeader().setStretchLastSection(True)
        self.history.setColumnWidth(0, 240)
        self.history.setColumnWidth(1, 100)
        self.history.setMaximumHeight(112)
        layout.addWidget(self.history)
        self._fill_history()

        buttons = QDialogButtonBox(self)
        self.import_button = buttons.addButton(
            "Bring these in", QDialogButtonBox.ButtonRole.AcceptRole
        )
        self.import_button.setEnabled(False)
        close_button = buttons.addButton("Close", QDialogButtonBox.ButtonRole.RejectRole)
        self.import_button.clicked.connect(self.do_import)
        close_button.clicked.connect(self.reject)
        layout.addWidget(buttons)

    # -- reading ------------------------------------------------------

    def choose_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Choose the phone's recipe file",
            "",
            "Phone recipe file (*.json);;All files (*)",
        )
        if path:
            self.load_file(Path(path))

    def load_newest(self, folder: Optional[Path] = None) -> bool:
        """Load the newest phone file in Downloads, without being asked.

        This saves the trip to the picker when the file the phone just sent is
        already there. Choosing a file by hand still works and is what the
        button is for; nothing is written until Bring these in is pressed.
        """
        found = phone_import.find_newest_export(
            folder if folder is not None else phone_import.default_downloads_dir()
        )
        if found is None:
            self.path_label.setText(
                "No phone-recipes file in Downloads \u2014 choose the file."
            )
            return False
        return self.load_file(found)

    def load_file(self, path: Path) -> bool:
        """Read one file and fill the table. Returns False when the file is refused."""
        try:
            export = phone_import.read_export(path)
        except ValueError as exc:
            QMessageBox.warning(self, "Import phone recipes", str(exc))
            return False
        rows = phone_import.plan_import(self._conn, export)
        self._export, self._rows = export, rows
        self.path_label.setText(f"{path.name} — made {export.made or 'on an unknown day'}")
        self._fill(rows)
        self._show_list_warning()
        return True

    def _show_list_warning(self) -> None:
        """Say when the file's names may not be the names in this library."""
        if self._export is None or not phone_import.used_built_in_list(self._export):
            self.builtin_label.setVisible(False)
            return
        missing = sorted({name for row in self._rows for name in row.unmatched})
        text = (
            "This file was made with the phone's built-in material list, not "
            "your library. A row whose name is not in your library here is left "
            "out of its recipe"
        )
        if missing:
            text += ": " + ", ".join(missing) + "."
        else:
            text += "; every row in it matched a material here."
        self.builtin_label.setText(text)
        self.builtin_label.setVisible(True)

    def _fill_history(self) -> None:
        """Show the last five files that came in."""
        entries = phone_import.history_entries(self._conn, 5)
        self.history.setRowCount(len(entries))
        for index, entry in enumerate(entries):
            cells = [
                entry["file_name"],
                entry["made"] or entry["imported_at"][:10],
                entry["what_changed"],
            ]
            for column, text in enumerate(cells):
                self.history.setItem(index, column, QTableWidgetItem(text))
        self.history.setVisible(bool(entries))
        self.history_label.setText(
            "Earlier imports" if entries else "Earlier imports: no phone file has come in yet."
        )

    def _fill(self, rows: list[phone_import.PlannedRow]) -> None:
        self.table.setRowCount(len(rows))
        for index, row in enumerate(rows):
            cells = [
                row.recipe.name,
                row.action_text,
                ", ".join(sorted(set(row.unmatched))),
            ]
            for column, text in enumerate(cells):
                self.table.setItem(index, column, QTableWidgetItem(text))

        conflicts = sum(1 for row in rows if row.action == phone_import.CONFLICT)
        self.conflict_box.setText(f"Replace your copy with the phone's rows ({conflicts})")
        self.conflict_box.setChecked(False)
        self.conflict_box.setVisible(conflicts > 0)
        self._refresh()

    def _on_conflict_toggled(self, checked: bool) -> None:
        """Carry the tick's answer into the plan, then re-read the table."""
        for row in self._rows:
            if row.action == phone_import.CONFLICT:
                row.replace = checked
        for index, row in enumerate(self._rows):
            if row.action == phone_import.CONFLICT:
                self.table.item(index, 1).setText(row.action_text)
        self._refresh()

    def _refresh(self) -> None:
        """Set the button and the summary line from what will really happen."""
        rows = self._rows
        ready = sum(
            1
            for row in rows
            if row.effective_action in (phone_import.ADD, phone_import.COPY, phone_import.UPDATE)
        )
        # Nothing to write is still worth pressing: the press records the phone
        # ids and removes the file, so a later changed export updates the
        # recipe instead of adding a copy. A file with a recipe that matched
        # nothing, or that would overwrite work done here, keeps its button off
        # until the user answers.
        settled = bool(rows) and all(
            row.effective_action in (phone_import.SAME, phone_import.OLD) for row in rows
        )
        conflicts = sum(
            1 for row in rows if row.effective_action == phone_import.CONFLICT
        )
        self.import_button.setEnabled(bool(ready) or settled)
        if not rows:
            self.summary_label.setText("This file holds no recipes.")
        elif ready:
            self.summary_label.setText(
                f"{len(rows)} recipe(s) in the file. {ready} will be brought in."
            )
        elif conflicts:
            self.summary_label.setText(
                f"{len(rows)} recipe(s) in the file. Nothing will be written: your "
                "copy changed here since the last import. Tick the box to replace "
                "it with the phone's rows."
            )
        else:
            self.summary_label.setText(
                f"{len(rows)} recipe(s) in the file. Nothing to change. Press "
                "Bring these in to record this file and remove it."
            )

    # -- writing ------------------------------------------------------

    def do_import(self) -> None:
        if self._export is None:
            return
        try:
            summary = phone_import.apply_import(self._conn, self._export, self._rows)
        except Exception as exc:  # noqa: BLE001 - say why, change nothing
            QMessageBox.warning(
                self, "Import phone recipes", f"Nothing was imported: {exc}"
            )
            return
        self.changed = summary.changed
        self._fill_history()
        message = summary.message
        if self._export.path is not None:
            if phone_import.may_delete_source(self._rows):
                if phone_import.delete_file(self._export.path):
                    message += (
                        f" The file {self._export.path.name} was removed, so an "
                        "old copy cannot come back."
                    )
            else:
                message += (
                    " The file was kept, because a recipe in it could not be "
                    "matched to your materials."
                )
        self.imported.emit(message)
        QMessageBox.information(self, "Import phone recipes", message)
        self.accept()

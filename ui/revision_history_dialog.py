"""
Recipe history: every state a recipe has been saved in, what changed in each
save, and a way back to an older one.

The rows come from `recipe_revisions` (written by core.models.save_recipe),
and the wording of each change from `core.revisions.diff_snapshots` -- this
module only displays them and drives the restore, so the diff itself can be
tested without Qt.

"Restore" is an ordinary save of the old formulation, so it appears in the
history as a new entry: restoring the wrong thing is undone by restoring the
version you just left, and no revision is ever deleted.
"""

from __future__ import annotations

import sqlite3
from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QPushButton,
    QMessageBox,
    QWidget,
)

from core.models import list_recipe_revisions, restore_recipe_revision
from core.revisions import diff_snapshots
from ui.error_reporting import report_write_failure


class RevisionHistoryDialog(QDialog):
    def __init__(
        self,
        conn,
        recipe_id: int,
        material_names: Optional[dict] = None,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self._conn = conn
        self._recipe_id = recipe_id
        self._material_names = material_names or {}
        self._revisions: list = []
        self.restored = False

        self.setWindowTitle("Recipe history")
        self.resize(620, 460)

        self.summary_label = QLabel(self)
        self.summary_label.setWordWrap(True)

        self.list_widget = QListWidget(self)
        self.list_widget.currentRowChanged.connect(self._show_selected)

        self.diff_view = QPlainTextEdit(self)
        self.diff_view.setReadOnly(True)

        self.restore_btn = QPushButton("Restore this version", self)
        self.restore_btn.clicked.connect(self._on_restore_clicked)
        close_btn = QPushButton("Close", self)
        close_btn.clicked.connect(self.reject)

        buttons = QHBoxLayout()
        buttons.addWidget(self.restore_btn)
        buttons.addStretch(1)
        buttons.addWidget(close_btn)

        layout = QVBoxLayout(self)
        layout.addWidget(self.summary_label)
        layout.addWidget(self.list_widget, stretch=1)
        layout.addWidget(QLabel("Changes in the selected save", self))
        layout.addWidget(self.diff_view, stretch=2)
        layout.addLayout(buttons)

        self._reload()

    # -- loading ---------------------------------------------------------------

    def _reload(self) -> None:
        self._revisions = list_recipe_revisions(self._conn, self._recipe_id)
        self.list_widget.blockSignals(True)
        self.list_widget.clear()
        for revision in self._revisions:
            item_count = len(revision.snapshot.get("items", []))
            label = f"{revision.saved_at} — {item_count} material row(s)"
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, revision.id)
            self.list_widget.addItem(item)
        self.list_widget.blockSignals(False)

        if not self._revisions:
            self.summary_label.setText(
                "No saved versions are recorded for this recipe yet — save it once and "
                "each later save will be listed here."
            )
            self.restore_btn.setEnabled(False)
            self.diff_view.setPlainText("")
            return

        self.summary_label.setText(
            f"{len(self._revisions)} saved version(s), newest first. "
            "Restoring writes the old formulation back as a new save, so nothing is lost."
        )
        self.restore_btn.setEnabled(True)
        self.list_widget.setCurrentRow(0)

    def _selected_revision(self):
        row = self.list_widget.currentRow()
        if row < 0 or row >= len(self._revisions):
            return None
        return self._revisions[row]

    def _show_selected(self) -> None:
        row = self.list_widget.currentRow()
        revision = self._selected_revision()
        if revision is None:
            self.diff_view.setPlainText("")
            return
        if row == len(self._revisions) - 1:
            self.diff_view.setPlainText(
                "This is the first recorded version; there is nothing older to compare it with.\n\n"
                f"Name: {revision.snapshot.get('name', '')}\n"
                f"Target cone: {revision.snapshot.get('target_cone') or '(none)'}\n"
                f"Batch: {revision.snapshot.get('batch_weight', 1000.0):g} "
                f"{revision.snapshot.get('batch_weight_unit', 'g')}"
            )
            return
        older = self._revisions[row + 1]
        changes = diff_snapshots(
            older.snapshot, revision.snapshot, material_names=self._material_names
        )
        if not changes:
            self.diff_view.setPlainText("This save did not change the recipe.")
        else:
            self.diff_view.setPlainText("\n".join(f"• {line}" for line in changes))

    # -- restore ---------------------------------------------------------------

    def _on_restore_clicked(self) -> None:
        revision = self._selected_revision()
        if revision is None:
            return
        confirm = QMessageBox.question(
            self,
            "Restore this version",
            f"Replace this recipe with the version saved at {revision.saved_at}?\n\n"
            "The current state is saved to the history first, so this can be undone.",
        )
        if confirm != QMessageBox.StandardButton.Yes:
            return
        try:
            restore_recipe_revision(self._conn, revision.id)
        except (ValueError, sqlite3.Error) as exc:
            report_write_failure(
                self,
                "Couldn't restore that version",
                exc,
                summary="The recipe was left exactly as it was.",
            )
            return
        self.restored = True
        self.accept()

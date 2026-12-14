"""
Recipe history: every state a recipe has been saved in, what changed in each
save, and a way back to an older one.

The rows come from `recipe_revisions` (written by core.models.save_recipe),
and the wording of each change from `core.revisions` -- this module only
displays them and drives the restore, so the diff itself can be tested
without Qt.

A save is described twice on purpose. A table puts every field and every
ingredient of the two chosen saves side by side (Before / After) and marks the
rows whose value differs, which is the answer to "what changed in this mix?".
The one-line summary the app has always shown stays underneath it, because it
names additions and removals at a glance. Two pickers choose the saved
versions being compared; selecting a save in the list points them at it and
the save before it.

"Restore" is an ordinary save of the old formulation, so it appears in the
history as a new entry: restoring the wrong thing is undone by restoring the
version you just left, and no revision is ever deleted.
"""

from __future__ import annotations

import sqlite3
from typing import Optional

from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QPushButton,
    QMessageBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.models import RecipeRevision, list_recipe_revisions, restore_recipe_revision
from core.revisions import compare_snapshots, diff_snapshots
from ui.error_reporting import report_write_failure
from ui.table_cells import compact_table, tooltip_cells

def revision_time_labels(revisions: list[RecipeRevision]) -> dict[int, str]:
    """A label for each save, kept apart when two were saved in one second.

    `saved_at` comes from SQLite's `datetime('now')`, which counts whole
    seconds, so a quick pair of saves can carry the same time. The second save
    of a repeated time gets " (2)", the third " (3)", oldest first, so no two
    pickers or list rows ever read the same.
    """
    labels: dict[int, str] = {}
    counts: dict[str, int] = {}
    for revision in reversed(revisions):  # oldest first
        text = str(revision.saved_at)
        counts[text] = counts.get(text, 0) + 1
        labels[revision.id] = text if counts[text] == 1 else f"{text} ({counts[text]})"
    return labels


# The highlight behind a row whose value differs between the two saves.
CHANGED_ROW_COLOR = "#fff3cd"

# The comparison table's columns, in the order they are built.
_COMPARE_HEADERS = ("Field", "Before (older save)", "After (newer save)")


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
        self.resize(760, 600)

        self.summary_label = QLabel(self)
        self.summary_label.setWordWrap(True)

        self.list_widget = QListWidget(self)
        self.list_widget.currentRowChanged.connect(self._show_selected)

        self.before_combo = QComboBox(self)
        self.after_combo = QComboBox(self)
        self.before_combo.currentIndexChanged.connect(self._on_compare_changed)
        self.after_combo.currentIndexChanged.connect(self._on_compare_changed)

        self.compare_note = QLabel(self)
        self.compare_note.setWordWrap(True)

        self.compare_table = QTableWidget(0, len(_COMPARE_HEADERS), self)
        self.compare_table.setHorizontalHeaderLabels(list(_COMPARE_HEADERS))
        self.compare_table.verticalHeader().setVisible(False)
        self.compare_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.compare_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.compare_table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        compact_table(self.compare_table, stretch_columns=(0, 1, 2))

        self.diff_view = QPlainTextEdit(self)
        self.diff_view.setReadOnly(True)

        self.restore_btn = QPushButton("Restore this version", self)
        self.restore_btn.clicked.connect(self._on_restore_clicked)
        close_btn = QPushButton("Close", self)
        close_btn.clicked.connect(self.reject)

        compare_row = QHBoxLayout()
        compare_row.addWidget(QLabel("Compare", self))
        compare_row.addWidget(self.before_combo, stretch=1)
        compare_row.addWidget(QLabel("with", self))
        compare_row.addWidget(self.after_combo, stretch=1)

        buttons = QHBoxLayout()
        buttons.addWidget(self.restore_btn)
        buttons.addStretch(1)
        buttons.addWidget(close_btn)

        layout = QVBoxLayout(self)
        layout.addWidget(self.summary_label)
        layout.addWidget(self.list_widget, stretch=1)
        layout.addLayout(compare_row)
        layout.addWidget(self.compare_note)
        layout.addWidget(self.compare_table, stretch=2)
        layout.addWidget(QLabel("Changes in the selected save", self))
        layout.addWidget(self.diff_view, stretch=1)
        layout.addLayout(buttons)

        self._reload()

    # -- loading ---------------------------------------------------------------

    def _reload(self) -> None:
        self._revisions = list_recipe_revisions(self._conn, self._recipe_id)
        labels = revision_time_labels(self._revisions)
        self.list_widget.blockSignals(True)
        self.list_widget.clear()
        for revision in self._revisions:
            item_count = len(revision.snapshot.get("items", []))
            self.list_widget.addItem(
                QListWidgetItem(f"{labels[revision.id]} — {item_count} material row(s)")
            )
        self.list_widget.blockSignals(False)
        self._populate_pickers()

        if not self._revisions:
            self.summary_label.setText(
                "No saved versions are recorded for this recipe yet — save it once and "
                "each later save will be listed here."
            )
            self.restore_btn.setEnabled(False)
            self.diff_view.setPlainText("")
            self.compare_table.setRowCount(0)
            self.compare_note.setText("No saved versions, so there is nothing to compare.")
            self._set_pickers_enabled(False)
            return

        self.summary_label.setText(
            f"{len(self._revisions)} saved version(s), newest first. "
            "Restoring writes the old formulation back as a new save, so nothing is lost."
        )
        self.restore_btn.setEnabled(True)
        self._set_pickers_enabled(len(self._revisions) > 1)
        self.list_widget.setCurrentRow(0)

    def _populate_pickers(self) -> None:
        """Fill both pickers with every save, oldest first.

        Oldest first because that is the order the columns read: the left one
        is the earlier save. Selecting a row in the list moves both pickers.
        """
        labels = revision_time_labels(self._revisions)
        for combo in (self.before_combo, self.after_combo):
            combo.blockSignals(True)
            combo.clear()
            for revision in reversed(self._revisions):
                combo.addItem(labels[revision.id], revision.id)
            combo.blockSignals(False)

    def _set_pickers_enabled(self, enabled: bool) -> None:
        self.before_combo.setEnabled(enabled)
        self.after_combo.setEnabled(enabled)
        if not enabled:
            self.compare_table.setRowCount(0)

    def _selected_revision(self):
        row = self.list_widget.currentRow()
        if row < 0 or row >= len(self._revisions):
            return None
        return self._revisions[row]

    # -- comparison ------------------------------------------------------------

    def _revision_by_id(self, revision_id):
        for revision in self._revisions:
            if revision.id == revision_id:
                return revision
        return None

    def _selected_compare_pair(self):
        """The two chosen saves, oldest first -- the order the columns promise.

        The pickers are free to choose either save in either box; swapping them
        back into time order keeps "Before" meaning the earlier state.
        """
        before = self._revision_by_id(self.before_combo.currentData())
        after = self._revision_by_id(self.after_combo.currentData())
        if before is None or after is None:
            return (None, None)
        order = {revision.id: index for index, revision in enumerate(self._revisions)}
        if order[before.id] < order[after.id]:
            before, after = after, before
        return (before, after)

    def _on_compare_changed(self) -> None:
        self._fill_comparison()

    def _fill_comparison(self) -> None:
        """Show every field and ingredient of the chosen saves side by side.

        Unchanged rows are included so the values keep their place in the
        recipe; the changed ones are the highlighted rows.
        """
        self.compare_table.setRowCount(0)
        if len(self._revisions) < 2:
            self.compare_note.setText(
                "A comparison needs two saved versions; this recipe has one so far."
            )
            return
        before, after = self._selected_compare_pair()
        if before is None or after is None:
            self.compare_note.setText("Choose two saved versions to compare.")
            return
        if before.id == after.id:
            self.compare_note.setText("Pick two different versions to see what changed.")
            return

        rows = compare_snapshots(
            before.snapshot,
            after.snapshot,
            material_names=self._material_names,
            include_unchanged=True,
        )
        highlight = QColor(CHANGED_ROW_COLOR)
        self.compare_table.setRowCount(len(rows))
        changed = 0
        for index, row in enumerate(rows):
            for column, text in enumerate((row.label, row.before, row.after)):
                cell = QTableWidgetItem(text)
                if row.changed:
                    cell.setBackground(highlight)
                self.compare_table.setItem(index, column, cell)
            if row.changed:
                # The summary line says in words what the highlight says in colour.
                self.compare_table.item(index, 0).setToolTip(row.line)
                changed += 1
        tooltip_cells(self.compare_table)

        if changed:
            self.compare_note.setText(
                f"{changed} change(s) between these two saves, highlighted in the table."
            )
        else:
            self.compare_note.setText("These two saves hold the same formulation.")

    def _sync_pickers(self, row: int, revision) -> None:
        """Point the pickers at the selected save and the save before it."""
        if revision is None:
            return
        older = self._revisions[row + 1] if 0 <= row + 1 < len(self._revisions) else revision
        for combo, target in ((self.before_combo, older), (self.after_combo, revision)):
            index = combo.findData(target.id)
            if index >= 0:
                combo.blockSignals(True)
                combo.setCurrentIndex(index)
                combo.blockSignals(False)
        self._fill_comparison()

    # -- the selected save's summary -------------------------------------------

    def _show_selected(self) -> None:
        row = self.list_widget.currentRow()
        revision = self._selected_revision()
        self._sync_pickers(row, revision)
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

"""
Tag manager: rename a tag everywhere at once, drop one, and add/remove a tag
on a checked selection of recipes.

Tags are stored as one normalized comma-separated string on each recipe
(core.models.normalize_tags), which is the right shape for typing them in a
field but a poor shape for maintenance: renaming "foodsafe" to "food safe"
meant editing every recipe by hand, and a typo silently creates a second tag
next to the one it was meant to be. This dialog is the maintenance surface for
that field -- every write goes through the bulk helpers in core.models, so a
rename is one operation rather than a script over recipes.

The dialog reads its state straight from the database and rebuilds after every
action; it holds no cache, so calling refresh() after a change made elsewhere
(import, duplicate, blend) is always safe.
"""

from __future__ import annotations

import sqlite3
from typing import Callable, Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.models import (
    apply_tag,
    list_recipes,
    normalize_tags,
    remove_tag,
    remove_tag_from_recipes,
    rename_tag,
    split_tags,
    tag_counts,
)
from ui.bulk_operation import BulkOperationError, discard_undo_point, run_bulk_operation
from ui.error_reporting import report_write_failure
from ui.table_cells import compact_table, tooltip_cells
from ui.screen_fit import ScreenFittingDialog

COL_TAG = 0
COL_COUNT = 1

EMPTY_TAGS_TEXT = "No tags yet — check some recipes below and add one."


class TagManagerDialog(ScreenFittingDialog):
    """Manage the free-text tags on recipes.

    Emits `tagsChanged` after any successful write so the main window can
    refresh the sidebar/recipe log, which render tags as part of their rows.
    """

    tagsChanged = Signal()

    def __init__(self, conn, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._conn = conn
        self.setWindowTitle("Tag manager")
        self.resize(820, 520)
        self._build_ui()
        self.refresh()

    # -- construction -----------------------------------------------------

    def _build_ui(self) -> None:
        self.tag_table = QTableWidget(0, 2, self)
        self.tag_table.setHorizontalHeaderLabels(["Tag", "Recipes"])
        # A tag never contains a line break, but a long one can outgrow the
        # column; it elides and its tooltip keeps the full name.
        compact_table(self.tag_table, fit_columns=(COL_COUNT,), stretch_columns=(COL_TAG,))
        self.tag_table.verticalHeader().setVisible(False)
        self.tag_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.tag_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.tag_table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.tag_table.itemSelectionChanged.connect(self._on_tag_selected)

        self.tag_input = QComboBox(self)
        self.tag_input.setEditable(True)
        self.tag_input.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.tag_input.lineEdit().setPlaceholderText("tag name, e.g. food safe")

        self.rename_btn = QPushButton("Rename selected tag to this", self)
        self.rename_btn.setToolTip(
            "Renames the tag selected above on every recipe that carries it. "
            "If a recipe already has the new tag, the two merge into one."
        )
        self.rename_btn.clicked.connect(self._on_rename_selected)
        self.delete_btn = QPushButton("Delete selected tag", self)
        self.delete_btn.setToolTip("Removes the tag from every recipe that carries it.")
        self.delete_btn.clicked.connect(self._on_delete_selected)

        tags_box = QGroupBox("All tags", self)
        tags_layout = QVBoxLayout(tags_box)
        tags_layout.addWidget(self.tag_table)
        rename_row = QHBoxLayout()
        rename_row.addWidget(self.tag_input, stretch=1)
        rename_row.addWidget(self.rename_btn)
        tags_layout.addLayout(rename_row)
        tags_layout.addWidget(self.delete_btn)

        self.empty_tags_label = QLabel(EMPTY_TAGS_TEXT, self)
        self.empty_tags_label.setStyleSheet("color: #777;")
        self.empty_tags_label.setWordWrap(True)
        tags_layout.addWidget(self.empty_tags_label)

        self.filter_edit = QLineEdit(self)
        self.filter_edit.setPlaceholderText("Filter recipes by name or tag…")
        self.filter_edit.setClearButtonEnabled(True)
        self.filter_edit.textChanged.connect(self._refresh_recipes)

        self.recipe_list = QListWidget(self)
        self.recipe_list.setToolTip("Check the recipes a tag should be added to or removed from.")

        self.add_btn = QPushButton("Add tag to checked recipes", self)
        self.add_btn.clicked.connect(self._on_add_to_selection)
        self.remove_btn = QPushButton("Remove tag from checked recipes", self)
        self.remove_btn.clicked.connect(self._on_remove_from_selection)

        recipes_box = QGroupBox("Recipes", self)
        recipes_layout = QVBoxLayout(recipes_box)
        recipes_layout.addWidget(self.filter_edit)
        recipes_layout.addWidget(self.recipe_list)
        selection_row = QHBoxLayout()
        selection_row.addWidget(self.add_btn)
        selection_row.addWidget(self.remove_btn)
        recipes_layout.addLayout(selection_row)

        columns = QHBoxLayout()
        columns.addWidget(tags_box, stretch=1)
        columns.addWidget(recipes_box, stretch=1)

        self.count_label = QLabel(self)
        self.count_label.setStyleSheet("color: #666;")

        self.status_label = QLabel(self)
        self.status_label.setWordWrap(True)

        self.close_btn = QPushButton("Close", self)
        self.close_btn.clicked.connect(self.accept)
        footer = QHBoxLayout()
        footer.addWidget(self.count_label, stretch=1)
        footer.addWidget(self.close_btn)

        layout = QVBoxLayout(self)
        layout.addLayout(columns, stretch=1)
        layout.addWidget(self.status_label)
        layout.addLayout(footer)

    # -- loading ----------------------------------------------------------

    def refresh(self) -> None:
        """Rebuild every view from the database, keeping what was checked."""
        checked = set(self.selected_recipe_ids())
        selected_tag = self._selected_tag()
        self._refresh_tags(selected_tag)
        self._refresh_tag_input()
        self._refresh_recipes(checked_recipe_ids=checked)
        self._update_counts()

    def _refresh_tags(self, select_tag: Optional[str] = None) -> None:
        counts = tag_counts(self._conn)
        self.tag_table.blockSignals(True)
        self.tag_table.setRowCount(len(counts))
        for row, (tag, count) in enumerate(counts.items()):
            tag_item = QTableWidgetItem(tag)
            tag_item.setData(Qt.ItemDataRole.UserRole, tag)
            self.tag_table.setItem(row, COL_TAG, tag_item)
            count_item = QTableWidgetItem(str(count))
            count_item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self.tag_table.setItem(row, COL_COUNT, count_item)
            if tag == select_tag:
                self.tag_table.selectRow(row)
        self.tag_table.resizeRowsToContents()
        tooltip_cells(self.tag_table)
        self.tag_table.blockSignals(False)
        self.empty_tags_label.setVisible(not counts)
        self.tag_table.setVisible(bool(counts))
        self.rename_btn.setEnabled(bool(counts))
        self.delete_btn.setEnabled(bool(counts))

    def _refresh_tag_input(self) -> None:
        """Existing tags stay one click away (and visible for renaming into)."""
        current = self.tag_input.currentText()
        tags = list(tag_counts(self._conn))
        self.tag_input.blockSignals(True)
        self.tag_input.clear()
        self.tag_input.addItems(tags)
        self.tag_input.setCurrentText(current)
        self.tag_input.blockSignals(False)

    def _refresh_recipes(
        self,
        _text: str = "",
        checked_recipe_ids: Optional[set[int]] = None,
    ) -> None:
        checked = (
            set(checked_recipe_ids)
            if checked_recipe_ids is not None
            else set(self.selected_recipe_ids())
        )
        needle = self.filter_edit.text().strip().lower()
        self.recipe_list.blockSignals(True)
        self.recipe_list.clear()
        shown = 0
        for recipe in list_recipes(self._conn):
            tags = split_tags(recipe.tags)
            haystack = f"{recipe.name} {' '.join(tags)}".lower()
            if needle and needle not in haystack:
                continue
            item = QListWidgetItem(recipe.name)
            item.setData(Qt.ItemDataRole.UserRole, recipe.id)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(
                Qt.CheckState.Checked if recipe.id in checked else Qt.CheckState.Unchecked
            )
            item.setToolTip("Tags: " + (", ".join(tags) if tags else "(none)"))
            self.recipe_list.addItem(item)
            shown += 1
        self.recipe_list.blockSignals(False)
        if not shown:
            self.status_label.setText(
                "No recipe matches that filter." if needle else "No saved recipes yet."
            )
        elif self.status_label.text() in (
            "No recipe matches that filter.",
            "No saved recipes yet.",
        ):
            self.status_label.setText("")

    def _update_counts(self) -> None:
        counts = tag_counts(self._conn)
        recipe_count = len(list_recipes(self._conn))
        self.count_label.setText(
            f"{len(counts)} tag(s) across {recipe_count} recipe(s)"
        )

    # -- selection helpers ------------------------------------------------

    def _selected_tag(self) -> Optional[str]:
        item = self.tag_table.currentItem()
        if item is None:
            return None
        # Selecting the count cell still identifies the same row.
        tag_item = self.tag_table.item(item.row(), COL_TAG)
        return tag_item.data(Qt.ItemDataRole.UserRole) if tag_item else None

    def selected_recipe_ids(self) -> list[int]:
        """The recipe ids currently checked in the list."""
        ids: list[int] = []
        for row in range(self.recipe_list.count()):
            item = self.recipe_list.item(row)
            if item.checkState() == Qt.CheckState.Checked:
                ids.append(item.data(Qt.ItemDataRole.UserRole))
        return ids

    def set_checked_recipe_ids(self, recipe_ids: list[int]) -> None:
        """Check exactly these recipes (used by tests and by callers that open
        the dialog with a selection already made)."""
        wanted = set(recipe_ids)
        self.recipe_list.blockSignals(True)
        for row in range(self.recipe_list.count()):
            item = self.recipe_list.item(row)
            item.setCheckState(
                Qt.CheckState.Checked
                if item.data(Qt.ItemDataRole.UserRole) in wanted
                else Qt.CheckState.Unchecked
            )
        self.recipe_list.blockSignals(False)

    def _on_tag_selected(self) -> None:
        tag = self._selected_tag()
        if tag:
            self.status_label.setText(
                f'Selected "{tag}" — type the new name above to rename it, '
                "or use the buttons below to add/remove it on the checked recipes."
            )

    # -- actions ----------------------------------------------------------

    def _entered_tag(self) -> str:
        return normalize_tags(self.tag_input.currentText())

    def _rejects_tag(self, tag: str) -> bool:
        """True when `tag` cannot be written; says why in the status line.

        Checked before the undo point is taken, so a typo cannot snapshot the
        library just to roll an unchanged state back.
        """
        if not tag:
            self.status_label.setText("Type or pick a tag name first.")
            return True
        if "," in tag:
            self.status_label.setText("Enter a single tag name (no commas).")
            return True
        return False

    def _bulk_write(self, label: str, action: Callable[[], int]) -> int:
        """Run a tag write inside the undo journal; returns recipes changed.

        A point is recorded before the write and dropped when nothing changed,
        so the journal only offers undos that would do something.
        """
        point_id, changed = run_bulk_operation(self._conn, label, action)
        if not changed:
            discard_undo_point(self._conn, point_id)
        return changed

    def _report_bulk_failure(self, title: str, exc: Exception) -> None:
        summary = None if isinstance(exc, BulkOperationError) else "No tags were changed."
        report_write_failure(self, title, exc, summary=summary)

    def _on_add_to_selection(self) -> None:
        tag = self._entered_tag()
        if self._rejects_tag(tag):
            return
        recipe_ids = self.selected_recipe_ids()
        if not recipe_ids:
            self.status_label.setText("Check at least one recipe first.")
            return
        try:
            changed = self._bulk_write(
                f'Add tag "{tag}"', lambda: apply_tag(self._conn, recipe_ids, tag)
            )
        except (ValueError, sqlite3.Error, BulkOperationError) as exc:
            self._report_bulk_failure("Couldn't add the tag", exc)
            return
        if changed:
            self.tagsChanged.emit()
            self.status_label.setText(
                f'Added "{tag}" to {changed} recipe(s).'
            )
        else:
            self.status_label.setText(f'Every checked recipe already has "{tag}".')
        self.refresh()

    def _on_remove_from_selection(self) -> None:
        tag = self._entered_tag()
        if self._rejects_tag(tag):
            return
        recipe_ids = self.selected_recipe_ids()
        if not recipe_ids:
            self.status_label.setText("Check at least one recipe first.")
            return
        try:
            changed = self._bulk_write(
                f'Remove tag "{tag}"',
                lambda: remove_tag_from_recipes(self._conn, recipe_ids, tag),
            )
        except (ValueError, sqlite3.Error, BulkOperationError) as exc:
            self._report_bulk_failure("Couldn't remove the tag", exc)
            return
        if changed:
            self.tagsChanged.emit()
            self.status_label.setText(
                f'Removed "{tag}" from {changed} recipe(s).'
            )
        else:
            self.status_label.setText(f'None of the checked recipes had "{tag}".')
        self.refresh()

    def _on_rename_selected(self) -> None:
        old = self._selected_tag()
        new = self._entered_tag()
        if not old:
            self.status_label.setText("Select a tag in the table first.")
            return
        if self._rejects_tag(new):
            return
        if new == old:
            self.status_label.setText("That is already the tag's name.")
            return
        merged = new in tag_counts(self._conn)
        try:
            changed = self._bulk_write(
                f'Rename tag "{old}" to "{new}"',
                lambda: rename_tag(self._conn, old, new),
            )
        except (ValueError, sqlite3.Error, BulkOperationError) as exc:
            self._report_bulk_failure("Couldn't rename the tag", exc)
            return
        if changed:
            self.tagsChanged.emit()
            suffix = " (merged into the existing tag)" if merged else ""
            self.status_label.setText(
                f'Renamed "{old}" to "{new}" on {changed} recipe(s){suffix}.'
            )
        else:
            self.status_label.setText(f'No recipe has the tag "{old}".')
        self.tag_input.setCurrentText("")
        self.refresh()

    def _on_delete_selected(self) -> None:
        tag = self._selected_tag()
        if not tag:
            self.status_label.setText("Select a tag in the table first.")
            return
        self.delete_tag(tag, confirmed=False)

    def delete_tag(self, tag: str, confirmed: bool = False) -> bool:
        """Remove a tag everywhere. Asks first unless `confirmed` is set."""
        count = tag_counts(self._conn).get(tag, 0)
        if not confirmed:
            answer = QMessageBox.question(
                self,
                "Delete tag",
                f'Remove the tag "{tag}" from {count} recipe(s)?\n\n'
                "This does not delete the recipes.",
            )
            if answer != QMessageBox.StandardButton.Yes:
                return False
        try:
            changed = self._bulk_write(
                f'Delete tag "{tag}"', lambda: remove_tag(self._conn, tag)
            )
        except (ValueError, sqlite3.Error, BulkOperationError) as exc:
            self._report_bulk_failure("Couldn't delete the tag", exc)
            self.refresh()
            return False
        if changed:
            self.tagsChanged.emit()
            self.status_label.setText(
                f'Deleted "{tag}" from {changed} recipe(s).'
            )
        else:
            self.status_label.setText(f'No recipe has the tag "{tag}".')
        self.refresh()
        return bool(changed)

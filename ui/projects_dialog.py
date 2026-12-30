"""
Projects dialog: create named groups of recipes and move recipes in and out.

The list on the left is every project with its recipe count. The right side
edits one project: its name and notes, plus a searchable checklist of every
saved recipe. Checking a recipe files it here; unchecking one that is already
here unfiles it. A recipe can be in only one project, so checking a recipe
that belongs to another project moves it.

Writes happen on Save, not on every click, so a mistake can be reviewed before
it reaches the database. All writes go through core.projects; this dialog only
wires widgets to those functions.
"""

from __future__ import annotations

import sqlite3
from typing import Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QDialog,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core import projects
from core.models import list_recipes, split_tags
from ui.error_reporting import report_write_failure
from ui.table_cells import compact_table, tooltip_cells
from ui.screen_fit import ScreenFittingDialog

COL_NAME = 0
COL_COUNT = 1

NO_PROJECTS_TEXT = "No projects yet — type a name on the right and click Save."


class ProjectsDialog(ScreenFittingDialog):
    """Create, rename, delete and fill projects.

    Emits `projectsChanged` after any successful write so the main window can
    refresh its sidebar project filter.
    """

    projectsChanged = Signal()

    def __init__(self, conn, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._conn = conn
        self._project_id: Optional[int] = None
        self._new_mode = True
        self._checked_ids: set[int] = set()
        self._loading = False
        self._loading_list = False
        # What the editor looked like when it was loaded, for the unsaved note.
        self._baseline_name = ""
        self._baseline_notes = ""
        self._baseline_checked: set[int] = set()
        self._baseline_new = True

        self.setWindowTitle("Projects")
        self.resize(880, 580)
        self._build_ui()
        self.refresh()

    # -- construction -----------------------------------------------------

    def _build_ui(self) -> None:
        self.project_table = QTableWidget(0, 2, self)
        self.project_table.setHorizontalHeaderLabels(["Project", "Recipes"])
        compact_table(
            self.project_table,
            fit_columns=(COL_COUNT,),
            stretch_columns=(COL_NAME,),
        )
        self.project_table.verticalHeader().setVisible(False)
        self.project_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.project_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.project_table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.project_table.itemSelectionChanged.connect(self._on_project_selected)

        self.new_btn = QPushButton("New project", self)
        self.new_btn.setToolTip("Start a new empty project. Nothing is written until Save.")
        self.new_btn.clicked.connect(self.new_project)

        self.delete_btn = QPushButton("Delete project", self)
        self.delete_btn.setToolTip(
            "Delete the selected project. Its recipes stay in the library, unfiled."
        )
        self.delete_btn.clicked.connect(self._on_delete_clicked)

        self.empty_projects_label = QLabel(NO_PROJECTS_TEXT, self)
        self.empty_projects_label.setStyleSheet("color: #777;")
        self.empty_projects_label.setWordWrap(True)

        projects_box = QGroupBox("All projects", self)
        projects_layout = QVBoxLayout(projects_box)
        projects_layout.addWidget(self.project_table)
        projects_layout.addWidget(self.empty_projects_label)
        projects_layout.addWidget(self.new_btn)
        projects_layout.addWidget(self.delete_btn)

        self.name_edit = QLineEdit(self)
        self.name_edit.setPlaceholderText("Project name, e.g. Cone 6 liner tests")
        self.name_edit.setClearButtonEnabled(True)
        self.name_edit.textChanged.connect(self._update_dirty)

        self.notes_edit = QPlainTextEdit(self)
        self.notes_edit.setPlaceholderText("Notes (optional): what this group is for")
        self.notes_edit.setFixedHeight(70)
        self.notes_edit.textChanged.connect(self._update_dirty)

        self.save_btn = QPushButton("Save project", self)
        self.save_btn.setToolTip("Save the name, notes and checked recipes.")
        self.save_btn.setDefault(True)
        self.save_btn.clicked.connect(self._on_save_clicked)

        self.filter_edit = QLineEdit(self)
        self.filter_edit.setPlaceholderText("Filter recipes by name or tag…")
        self.filter_edit.setClearButtonEnabled(True)
        self.filter_edit.textChanged.connect(self._refresh_recipe_list)

        self.recipe_list = QListWidget(self)
        self.recipe_list.setToolTip(
            "Check the recipes that belong in this project. "
            "Uncheck one that is already here to unfile it."
        )
        self.recipe_list.itemChanged.connect(self._on_recipe_item_changed)

        self.checked_label = QLabel(self)
        self.checked_label.setStyleSheet("color: #666;")

        self.dirty_label = QLabel("Unsaved changes", self)
        self.dirty_label.setStyleSheet("color: #b35900;")
        self.dirty_label.setVisible(False)

        editor_box = QGroupBox("Project", self)
        editor_layout = QVBoxLayout(editor_box)
        form_row = QHBoxLayout()
        form_row.addWidget(QLabel("Name", self))
        form_row.addWidget(self.name_edit, stretch=1)
        form_row.addWidget(self.save_btn)
        editor_layout.addLayout(form_row)
        editor_layout.addWidget(self.notes_edit)
        editor_layout.addWidget(self.filter_edit)
        editor_layout.addWidget(self.recipe_list, stretch=1)
        editor_layout.addWidget(self.checked_label)
        editor_layout.addWidget(self.dirty_label)

        columns = QHBoxLayout()
        columns.addWidget(projects_box, stretch=1)
        columns.addWidget(editor_box, stretch=2)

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

    def _confirm_leave(self) -> bool:
        """True when it is safe to throw away the unsaved project edits."""
        if not self._is_dirty():
            return True
        answer = QMessageBox.question(
            self,
            "Unsaved changes",
            "Discard the unsaved changes to this project?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return answer == QMessageBox.StandardButton.Yes

    def _select_project_row(self, project_id: Optional[int]) -> None:
        """Put the table's selection back on one project without loading it."""
        self.project_table.blockSignals(True)
        try:
            if project_id is None:
                self.project_table.clearSelection()
                self.project_table.setCurrentItem(None)
            else:
                for row in range(self.project_table.rowCount()):
                    item = self.project_table.item(row, COL_NAME)
                    if item is not None and item.data(Qt.ItemDataRole.UserRole) == project_id:
                        self.project_table.selectRow(row)
                        break
        finally:
            self.project_table.blockSignals(False)

    def refresh(self, select_id: Optional[int] = None) -> None:
        """Rebuild both sides from the database, selecting one project."""
        target = self._project_id if select_id is None else select_id
        switching = target != self._project_id or (target is not None and self._new_mode)
        if switching and not self._confirm_leave():
            self._select_project_row(self._project_id)
            return
        projects_list = projects.list_projects(self._conn)

        self._loading = True
        self.project_table.blockSignals(True)
        self.project_table.setRowCount(len(projects_list))
        selected_row: Optional[int] = None
        for row, project in enumerate(projects_list):
            name_item = QTableWidgetItem(project.name)
            name_item.setData(Qt.ItemDataRole.UserRole, project.id)
            self.project_table.setItem(row, COL_NAME, name_item)
            count_item = QTableWidgetItem(str(project.recipe_count))
            count_item.setTextAlignment(
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
            )
            count_item.setData(Qt.ItemDataRole.UserRole, project.id)
            self.project_table.setItem(row, COL_COUNT, count_item)
            if project.id == target:
                selected_row = row
        if selected_row is None and projects_list:
            selected_row = 0
        self.project_table.resizeRowsToContents()
        tooltip_cells(self.project_table)
        self.project_table.blockSignals(False)
        self._loading = False

        self.empty_projects_label.setVisible(not projects_list)
        self.project_table.setVisible(bool(projects_list))
        self.delete_btn.setEnabled(bool(projects_list) and not self._new_mode)

        if selected_row is not None:
            # Select while the signals are still blocked, then load once below.
            self._loading = True
            self.project_table.selectRow(selected_row)
            self._loading = False
            self._load_project(projects_list[selected_row].id)
        else:
            self._start_new("No projects yet — type a name and click Save.")

        total = len(list_recipes(self._conn))
        self.count_label.setText(
            f"{len(projects_list)} project(s) · {total} recipe(s) in the library"
        )

    def _load_project(self, project_id: int) -> None:
        project = projects.get_project(self._conn, project_id)
        if project is None:
            self._start_new("That project no longer exists.")
            return
        self._project_id = project.id
        self._new_mode = False
        self.name_edit.blockSignals(True)
        self.notes_edit.blockSignals(True)
        self.name_edit.setText(project.name)
        self.notes_edit.setPlainText(project.notes)
        self.name_edit.blockSignals(False)
        self.notes_edit.blockSignals(False)
        self._checked_ids = projects.project_recipe_ids(self._conn, project.id)
        self._refresh_recipe_list(checked_ids=self._checked_ids)
        self._capture_baseline()
        self._update_dirty()
        self.delete_btn.setEnabled(True)
        self.status_label.setStyleSheet("color: #666;")
        self.status_label.setText(
            f'Editing "{project.name}" — {project.recipe_count} recipe(s).'
        )

    def _start_new(self, status: str = "New project — nothing is written until Save.") -> None:
        self._loading = True
        self.project_table.blockSignals(True)
        self.project_table.clearSelection()
        self.project_table.setCurrentItem(None)
        self.project_table.blockSignals(False)
        self._loading = False
        self._project_id = None
        self._new_mode = True
        self.name_edit.blockSignals(True)
        self.notes_edit.blockSignals(True)
        self.name_edit.clear()
        self.notes_edit.clear()
        self.name_edit.blockSignals(False)
        self.notes_edit.blockSignals(False)
        self._checked_ids = set()
        self._refresh_recipe_list(checked_ids=set())
        self._capture_baseline()
        self._update_dirty()
        self.delete_btn.setEnabled(False)
        self.status_label.setStyleSheet("color: #666;")
        self.status_label.setText(status)
        self.name_edit.setFocus()

    def new_project(self) -> bool:
        """Start a blank project editor. Public so tests and menus can call it."""
        if not self._confirm_leave():
            return False
        self._start_new()
        return True

    def _on_project_selected(self) -> None:
        if self._loading:
            return
        item = self.project_table.currentItem()
        if item is None:
            return
        project_id = item.data(Qt.ItemDataRole.UserRole)
        if project_id is None or project_id == self._project_id:
            return
        if not self._confirm_leave():
            self._select_project_row(self._project_id)
            return
        self._load_project(int(project_id))

    def accept(self) -> None:
        if not self._confirm_leave():
            return
        super().accept()

    def reject(self) -> None:
        if not self._confirm_leave():
            return
        super().reject()

    def _refresh_recipe_list(self, _text: str = "", checked_ids=None) -> None:
        """Rebuild the checklist, keeping checks that the filter hides.

        `_checked_ids` is the real state. The visible list is only a view, so
        filtering cannot silently unfile a recipe that is not on screen.
        """
        if checked_ids is not None:
            self._checked_ids = set(int(i) for i in checked_ids)
        needle = self.filter_edit.text().strip().lower()
        project_names = {
            project.id: project.name for project in projects.list_projects(self._conn)
        }
        mapping = projects.recipe_project_map(self._conn)

        recipes = sorted(
            list_recipes(self._conn),
            key=lambda recipe: recipe.name.lower(),
        )

        self._loading_list = True
        self.recipe_list.blockSignals(True)
        self.recipe_list.clear()
        shown = 0
        for recipe in recipes:
            tags = split_tags(recipe.tags)
            haystack = f"{recipe.name} {' '.join(tags)}".lower()
            if needle and needle not in haystack:
                continue
            item = QListWidgetItem(recipe.name)
            item.setData(Qt.ItemDataRole.UserRole, recipe.id)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(
                Qt.CheckState.Checked
                if recipe.id in self._checked_ids
                else Qt.CheckState.Unchecked
            )
            owner = mapping.get(recipe.id)
            if owner is not None and owner != self._project_id:
                item.setToolTip(
                    "Currently in project: " + project_names.get(owner, "unknown")
                )
            elif tags:
                item.setToolTip("Tags: " + ", ".join(tags))
            else:
                item.setToolTip("No tags")
            self.recipe_list.addItem(item)
            shown += 1
        self.recipe_list.blockSignals(False)
        self._loading_list = False

        if not shown:
            self.status_label.setStyleSheet("color: #666;")
            self.status_label.setText(
                "No recipe matches that filter." if needle else "No saved recipes yet."
            )
        elif self.status_label.text() in (
            "No recipe matches that filter.",
            "No saved recipes yet.",
        ):
            self.status_label.setText("")
        self._update_checked_label()
        self._update_dirty()

    def _on_recipe_item_changed(self, item: QListWidgetItem) -> None:
        if self._loading_list:
            return
        recipe_id = item.data(Qt.ItemDataRole.UserRole)
        if recipe_id is None:
            return
        if item.checkState() == Qt.CheckState.Checked:
            self._checked_ids.add(int(recipe_id))
        else:
            self._checked_ids.discard(int(recipe_id))
        self._update_checked_label()
        self._update_dirty()

    def _update_checked_label(self) -> None:
        self.checked_label.setText(
            f"{len(self._checked_ids)} recipe(s) checked for this project"
        )

    # -- dirty note -------------------------------------------------------

    def _capture_baseline(self) -> None:
        self._baseline_name = self.name_edit.text()
        self._baseline_notes = self.notes_edit.toPlainText()
        self._baseline_checked = set(self._checked_ids)
        self._baseline_new = self._new_mode

    def _is_dirty(self) -> bool:
        return (
            self.name_edit.text() != self._baseline_name
            or self.notes_edit.toPlainText() != self._baseline_notes
            or self._checked_ids != self._baseline_checked
            or self._new_mode != self._baseline_new
        )

    def _update_dirty(self, *_args) -> None:
        self.dirty_label.setVisible(self._is_dirty())

    # -- actions ----------------------------------------------------------

    def selected_recipe_ids(self) -> set[int]:
        """Every checked recipe, including ones the filter is hiding."""
        return set(self._checked_ids)

    def set_checked_recipe_ids(self, recipe_ids) -> None:
        """Check exactly these recipes (used by tests and by callers)."""
        self._checked_ids = {int(recipe_id) for recipe_id in recipe_ids}
        self._refresh_recipe_list(checked_ids=self._checked_ids)

    def visible_recipe_names(self) -> list[str]:
        """The recipe names currently shown (after the filter)."""
        return [self.recipe_list.item(row).text() for row in range(self.recipe_list.count())]

    def selected_project_id(self) -> Optional[int]:
        return self._project_id

    def _on_save_clicked(self) -> None:
        self.save_project()

    def save_project(self) -> bool:
        """Write the name, notes and assignments. Returns True on success."""
        name = self.name_edit.text()
        notes = self.notes_edit.toPlainText()
        project_written = False
        try:
            if self._new_mode:
                project_id = projects.add_project(self._conn, name, notes)
                existing: set[int] = set()
                # The project row now exists. Remember it before the second
                # write so a retry cannot add the same project twice.
                self._project_id = project_id
                self._new_mode = False
                project_written = True
            else:
                if self._project_id is None:
                    raise ValueError("Select a project first, or click New project.")
                project_id = self._project_id
                projects.update_project(self._conn, project_id, name, notes)
                project_written = True
                existing = projects.project_recipe_ids(self._conn, project_id)

            checked = set(self._checked_ids)
            projects.save_assignments(
                self._conn,
                project_id,
                checked,
                existing - checked,
            )
        except ValueError as exc:
            self.status_label.setStyleSheet("color: #a33;")
            self.status_label.setText(str(exc))
            return False
        except sqlite3.Error as exc:
            saved = project_written and self._project_id is not None
            report_write_failure(
                self,
                "Couldn't save the project",
                exc,
                summary=(
                    "The project name was saved, but its checked recipes were not "
                    "changed."
                    if saved
                    else None
                ),
            )
            if saved:
                self.refresh(select_id=self._project_id)
                self.status_label.setStyleSheet("color: #b35900;")
                self.status_label.setText(
                    "Project saved, but its recipe checks were not changed."
                )
            return False

        self._project_id = project_id
        self._new_mode = False
        self.projectsChanged.emit()
        saved_name = projects.get_project(self._conn, project_id)
        self.refresh(select_id=project_id)
        count = saved_name.recipe_count if saved_name else len(checked)
        self.status_label.setStyleSheet("color: #2a6f2a;")
        self.status_label.setText(
            f'Saved "{self.name_edit.text()}" with {count} recipe(s).'
        )
        return True

    def _on_delete_clicked(self) -> None:
        self.delete_project()

    def delete_project(self, confirmed: bool = False) -> bool:
        """Delete the selected project. Asks first unless `confirmed` is set."""
        if self._new_mode or self._project_id is None:
            self.status_label.setStyleSheet("color: #666;")
            self.status_label.setText("There is no saved project to delete.")
            return False
        project = projects.get_project(self._conn, self._project_id)
        if project is None:
            self._start_new("That project no longer exists.")
            return False
        if not confirmed:
            answer = QMessageBox.question(
                self,
                "Delete project",
                f'Delete the project "{project.name}"?\n\n'
                f"Its {project.recipe_count} recipe(s) stay in the library, unfiled.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return False
        name = project.name
        try:
            unfiled = projects.delete_project(self._conn, project.id)
        except ValueError as exc:
            self.status_label.setStyleSheet("color: #a33;")
            self.status_label.setText(str(exc))
            return False
        except sqlite3.Error as exc:
            report_write_failure(self, "Couldn't delete the project", exc)
            return False
        self._project_id = None
        self._new_mode = True
        self.projectsChanged.emit()
        self.refresh()
        self.status_label.setStyleSheet("color: #2a6f2a;")
        self.status_label.setText(
            f'Deleted "{name}" — {unfiled} recipe(s) are now unfiled.'
        )
        return True

"""
Firing History tab (Phase 5 spec items 1 & 3): shows every test-firing
logged for whatever recipe is currently loaded in the editor, with
add/edit/delete actions -- part of "let me open a saved recipe and see
everything together" (main_window.py drives this the same way it
already drives the chemistry and inventory panels: whenever the loaded
recipe changes, this panel's set_recipe() is called with the new id).

A recipe has to be saved (have a real id) before it can have firing
tests -- there's nothing in the database to attach them to otherwise --
so this shows a placeholder until then, matching the same constraint
Phase 4's inventory cross-reference already has for an unsaved recipe.
"""

from __future__ import annotations

import html
import sqlite3
from typing import Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QMessageBox,
    QTextEdit,
)

from core.models import (
    delete_firing_test,
    get_firing_test,
    latest_recipe_revision_id,
    list_clay_bodies,
    list_firing_tests,
    list_materials,
    list_recipe_revisions,
    list_recipes,
    set_recipe_hero_photo,
    update_firing_test,
)
from ui.table_cells import compact_table, tooltip_cells
from core.firings import firing_ids_for_tests, firings_by_id, format_load, test_counts_by_firing
from core.layering import compute_layered_chemistry, describe_layers
from core.revisions import diff_snapshots
from core import recipe_files
from ui.error_reporting import report_write_failure
from ui.firing_test_dialog import FiringTestDialog
from ui.photo_gallery import PhotoGallery
from ui.schedule_logic import schedule_summary

COL_DATE = 0
COL_CONE = 1
COL_EDIT = 2
COL_DELETE = 3
COL_ATMOSPHERE = 4
COL_SURFACE = 5
COL_BODY = 6
COL_DEFECTS = 7
COL_NOTES = 8
COL_SHRINK = 9
COL_ABSORB = 10
# Appended last (like the kiln log's) so every earlier index keeps its meaning.
COL_LOAD = 11


class FiringHistoryPanel(QWidget):
    # Add/edit/delete happened -- e.g. so the Recipe Log tab (whose
    # columns summarize the latest firing) knows to refresh too.
    firingTestsChanged = Signal()
    # A different photo was chosen as the recipe's representative photo, so
    # the sidebar (which may show it) should reload.
    heroPhotoChanged = Signal(int)

    def __init__(self, conn, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._conn = conn
        self._recipe_id: Optional[int] = None
        # Callable(firing_test) -> FiringAdvice | None, supplied by MainWindow
        # (it owns the chemistry panel that knows the recipe's COE).
        self._advice_provider = None
        self._loading_table = False

        self.placeholder_label = QLabel(self)
        self.placeholder_label.setStyleSheet("color: #666; font-style: italic;")
        self.placeholder_label.setWordWrap(True)

        self.add_btn = QPushButton("+ Add firing test", self)
        self.add_btn.clicked.connect(self._on_add_clicked)

        top_row = QHBoxLayout()
        top_row.addWidget(self.add_btn)
        top_row.addStretch(1)

        # Edit/Delete sit next to the more-identifying columns (same
        # reasoning as the Materials Database tab: reachable without
        # horizontal scrolling), Notes gets the stretch since it's the
        # one open-ended field.
        self.table = QTableWidget(0, 12, self)
        self.table.setHorizontalHeaderLabels(
            [
                "Date", "Cone", "", "", "Atmosphere", "Surface", "Body / applied",
                "Defects", "Notes", "Shrink %", "Absorb %", "Load",
            ]
        )
        self.table.horizontalHeaderItem(COL_SHRINK).setToolTip("Linear shrinkage of the test tile")
        self.table.horizontalHeaderItem(COL_ABSORB).setToolTip("Water absorption of the test tile")
        compact_table(self.table, stretch_columns=(COL_NOTES,))
        self.table.setColumnWidth(COL_DATE, 85)
        self.table.setColumnWidth(COL_CONE, 50)
        self.table.setColumnWidth(COL_EDIT, 45)
        self.table.setColumnWidth(COL_DELETE, 30)
        self.table.setColumnWidth(COL_ATMOSPHERE, 80)
        self.table.setColumnWidth(COL_SURFACE, 70)
        self.table.setColumnWidth(COL_BODY, 150)
        self.table.setColumnWidth(COL_DEFECTS, 130)
        self.table.setColumnWidth(COL_SHRINK, 70)
        self.table.setColumnWidth(COL_ABSORB, 70)
        self.table.setColumnWidth(COL_LOAD, 140)
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        # Bounded rather than growing to fit every row -- the table gets
        # its own scrollbar for a long firing history, leaving reliable
        # room below for the photo gallery instead of it getting
        # squeezed out (same reasoning as the recipe editor's material
        # table floor).
        self.table.setMinimumHeight(120)
        self.table.setMaximumHeight(220)

        # Ranked suggestions for the selected firing (see core.chemistry.advice).
        # Hidden until a row is selected and there is something to say.
        self.advice_box = QTextEdit(self)
        self.advice_box.setReadOnly(True)
        self.advice_box.setMaximumHeight(130)
        self.advice_box.setVisible(False)
        self.advice_box.setStyleSheet("color: #333; background: #fafafa; font-size: 12px;")
        self.table.itemSelectionChanged.connect(self._update_advice)

        # Measurements, schedule, and -- the useful part -- what changed in the
        # formulation after this particular firing was recorded.
        self.details_box = QTextEdit(self)
        self.details_box.setReadOnly(True)
        self.details_box.setMaximumHeight(180)
        self.details_box.setVisible(False)
        self.details_box.setStyleSheet("color: #333; background: #f7f7f2; font-size: 12px;")

        self.link_version_btn = QPushButton("Link to current version", self)
        self.link_version_btn.setToolTip(
            "Record that this firing used the formulation that is saved now"
        )
        self.link_version_btn.setVisible(False)
        self.link_version_btn.clicked.connect(self._on_link_to_current)
        link_row = QHBoxLayout()
        link_row.addWidget(self.link_version_btn)
        link_row.addStretch(1)

        self.table.itemSelectionChanged.connect(self._update_details)

        self.photo_gallery = PhotoGallery(self._conn, self)
        self.photo_gallery.heroPhotoRequested.connect(self._on_hero_photo_requested)

        layout = QVBoxLayout(self)
        layout.addWidget(self.placeholder_label)
        layout.addLayout(top_row)
        layout.addWidget(self.table)
        layout.addWidget(self.advice_box)
        layout.addWidget(self.details_box)
        layout.addLayout(link_row)
        layout.addWidget(self.photo_gallery, stretch=1)

        self.set_recipe(None)

    # -- public API ------------------------------------------------------

    def set_recipe(self, recipe_id: Optional[int]) -> None:
        self._recipe_id = recipe_id
        self.refresh()

    def set_advice_provider(self, provider) -> None:
        """Register a callable(firing_test) -> FiringAdvice | None."""
        self._advice_provider = provider

    def _selected_firing_test(self):
        """The firing test behind the selected row, or None."""
        if self._loading_table:
            return None
        row = self.table.currentRow()
        if row < 0:
            return None
        item = self.table.item(row, COL_DATE)
        firing_test_id = item.data(Qt.ItemDataRole.UserRole) if item else None
        if firing_test_id is None:
            return None
        return get_firing_test(self._conn, firing_test_id)

    def _update_details(self) -> None:
        """Measurements, schedule, and the diff since the fired version."""
        firing_test = self._selected_firing_test()
        if firing_test is None or self._recipe_id is None:
            self.details_box.setVisible(False)
            self.link_version_btn.setVisible(False)
            return

        lines: list[str] = []
        if (
            firing_test.shrinkage_percent is None
            and firing_test.water_absorption_percent is None
        ):
            lines.append("<b>Test tile</b> — no measurements recorded.")
        else:
            parts = []
            if firing_test.shrinkage_percent is not None:
                parts.append(f"shrinkage {firing_test.shrinkage_percent:g}%")
            if firing_test.water_absorption_percent is not None:
                parts.append(f"absorption {firing_test.water_absorption_percent:g}%")
            lines.append("<b>Test tile</b> — " + html.escape(" · ".join(parts)))

        if firing_test.top_recipe_id is not None:
            try:
                layered = compute_layered_chemistry(
                    self._conn,
                    self._recipe_id,
                    firing_test.top_recipe_id,
                    firing_test.base_coats,
                    firing_test.top_coats,
                    firing_test.layer_order,
                )
            except ValueError:
                lines.append(
                    "<b>Layered tile</b> — the top glaze recipe is no longer in the library."
                )
            else:
                summary = f"<b>Layered tile</b> — {html.escape(describe_layers(layered))}"
                if layered.umf.si_al_ratio is not None:
                    summary += f" · combined Si:Al {layered.umf.si_al_ratio:.2f} : 1"
                fluxes = sorted(layered.umf.flux.items(), key=lambda kv: -kv[1])[:3]
                if fluxes:
                    summary += " · fluxes " + ", ".join(
                        f"{oxide} {value:.2f}" for oxide, value in fluxes
                    )
                lines.append(summary + ".")

        if firing_test.schedule:
            lines.append(
                "<b>Schedule</b> — " + html.escape(schedule_summary(firing_test.schedule))
            )

        firing_id = getattr(self, "_test_loads", {}).get(firing_test.id)
        firing = getattr(self, "_loads", {}).get(firing_id) if firing_id else None
        if firing is not None:
            count = getattr(self, "_load_counts", {}).get(firing.id, 0)
            lines.append(
                f"<b>Kiln load</b> — {html.escape(format_load(firing))} "
                f"({count} test{'s' if count != 1 else ''} in this load)"
            )
        else:
            lines.append("<b>Kiln load</b> — standalone; not part of a recorded load.")

        revisions = list_recipe_revisions(self._conn, self._recipe_id)  # newest first
        can_link = False
        if not revisions:
            lines.append("<b>Version fired</b> — no saved versions recorded yet.")
        elif firing_test.recipe_revision_id is None:
            lines.append(
                "<b>Version fired</b> — this firing isn't linked to a saved version."
            )
            can_link = True
        elif firing_test.recipe_revision_id == revisions[0].id:
            lines.append(
                "<b>What changed since this firing</b> — nothing; it used the "
                "current saved version."
            )
        else:
            revision = next(
                (r for r in revisions if r.id == firing_test.recipe_revision_id), None
            )
            if revision is None:
                lines.append(
                    "<b>Version fired</b> — the linked version is no longer in the history."
                )
            else:
                version = len(revisions) - revisions.index(revision)
                material_names = {m.id: m.name for m in list_materials(self._conn)}
                changes = diff_snapshots(
                    revision.snapshot, revisions[0].snapshot, material_names
                )
                heading = (
                    f"<b>What changed since this firing</b> (v{version} → current)"
                )
                if changes:
                    lines.append(
                        heading
                        + "<br>"
                        + "<br>".join("• " + html.escape(line) for line in changes)
                    )
                else:
                    lines.append(heading + " — no formulation changes.")

        self.details_box.setHtml("<br>".join(lines))
        self.details_box.setVisible(True)
        self.link_version_btn.setVisible(can_link)

    def _on_link_to_current(self) -> None:
        firing_test = self._selected_firing_test()
        if firing_test is None or self._recipe_id is None:
            return
        revision_id = latest_recipe_revision_id(self._conn, self._recipe_id)
        if revision_id is None:
            return
        firing_test.recipe_revision_id = revision_id
        try:
            update_firing_test(self._conn, firing_test)
        except (ValueError, sqlite3.Error) as exc:
            report_write_failure(self, "Couldn't link the firing to a version", exc)
            return
        self.refresh()
        self.firingTestsChanged.emit()

    def _on_hero_photo_requested(self, relative_path: str) -> None:
        if self._recipe_id is None:
            return
        try:
            set_recipe_hero_photo(self._conn, self._recipe_id, relative_path)
        except sqlite3.Error as exc:
            report_write_failure(self, "Couldn't set the recipe photo", exc)
            return
        self.photo_gallery.refresh()
        self.heroPhotoChanged.emit(self._recipe_id)

    def _update_advice(self) -> None:
        """Show the advice for the selected firing test, if any."""
        if self._loading_table or self._advice_provider is None:
            return
        row = self.table.currentRow()
        if row < 0:
            self.advice_box.setVisible(False)
            return
        date_item = self.table.item(row, COL_DATE)
        firing_test_id = date_item.data(Qt.ItemDataRole.UserRole) if date_item else None
        if firing_test_id is None:
            self.advice_box.setVisible(False)
            return
        firing_test = get_firing_test(self._conn, firing_test_id)
        if firing_test is None:
            self.advice_box.setVisible(False)
            return
        advice = self._advice_provider(firing_test)
        if advice is None or not advice.suggestions:
            self.advice_box.setVisible(False)
            return
        marks = {"high": "▲", "medium": "•", "info": "·"}
        lines = [
            f"{marks.get(s.severity, '·')} <b>{html.escape(s.title)}</b> — {html.escape(s.detail)}"
            for s in advice.suggestions
        ]
        if advice.notes:
            lines.append(
                f"<span style='color:#777;font-size:11px'>{html.escape(advice.notes[-1])}</span>"
            )
        self.advice_box.setHtml("<br>".join(lines))
        self.advice_box.setVisible(True)

    def refresh(self) -> None:
        # Covers both cases with one call: the recipe itself changed
        # (set_recipe() calling this), and just the firing tests changed
        # (add/edit/delete calling this directly with the same recipe
        # id) -- either way the gallery's photo set needs to be current.
        self.photo_gallery.set_recipe(self._recipe_id)

        self._loading_table = True
        if self._recipe_id is None:
            self.placeholder_label.setText(
                "Save this recipe first to start logging test firings -- firing "
                "tests are attached to a saved recipe."
            )
            self.placeholder_label.setVisible(True)
            self.add_btn.setEnabled(False)
            self.table.setRowCount(0)
            self.table.setVisible(False)
            self._loading_table = False
            self._update_advice()
            self._update_details()
            return

        self.placeholder_label.setVisible(False)
        self.add_btn.setEnabled(True)
        self.table.setVisible(True)

        tests = list_firing_tests(self._conn, self._recipe_id)
        if not tests:
            self.placeholder_label.setText("No test firings logged yet for this recipe.")
            self.placeholder_label.setVisible(True)

        clay_body_names = {body.id: body.name for body in list_clay_bodies(self._conn)}
        recipe_names = {recipe.id: recipe.name for recipe in list_recipes(self._conn)}
        self._loads = firings_by_id(self._conn)
        self._test_loads = firing_ids_for_tests(self._conn)
        self._load_counts = test_counts_by_firing(self._conn)
        self.table.setRowCount(len(tests))
        for row, ft in enumerate(tests):
            date_item = QTableWidgetItem(ft.date_fired or "—")
            date_item.setData(Qt.ItemDataRole.UserRole, ft.id)
            self.table.setItem(row, COL_DATE, date_item)
            self.table.setItem(row, COL_CONE, QTableWidgetItem(ft.cone_fired or "—"))

            edit_btn = QPushButton("Edit", self.table)
            edit_btn.clicked.connect(lambda checked=False, fid=ft.id: self._on_edit_clicked(fid))
            self.table.setCellWidget(row, COL_EDIT, edit_btn)

            delete_btn = QPushButton("✕", self.table)
            delete_btn.setToolTip("Delete this firing test")
            delete_btn.clicked.connect(lambda checked=False, fid=ft.id: self._on_delete_clicked(fid))
            self.table.setCellWidget(row, COL_DELETE, delete_btn)

            self.table.setItem(row, COL_ATMOSPHERE, QTableWidgetItem(ft.atmosphere or "—"))
            self.table.setItem(row, COL_SURFACE, QTableWidgetItem(ft.surface_result or "—"))

            # What it was tested on, in one glanceable cell: body, how it was
            # applied, how many coats, at what slip SG.
            details = [
                part
                for part in (
                    clay_body_names.get(ft.clay_body_id) if ft.clay_body_id else None,
                    ft.application or None,
                    f"{ft.coats} coat{'s' if ft.coats != 1 else ''}" if ft.coats else None,
                    f"SG {ft.specific_gravity:g}" if ft.specific_gravity else None,
                    f"over {recipe_names[ft.top_recipe_id]}"
                    if ft.top_recipe_id in recipe_names
                    else None,
                )
                if part
            ]
            body_item = QTableWidgetItem(" · ".join(details) if details else "—")
            self.table.setItem(row, COL_BODY, body_item)

            self.table.setItem(row, COL_DEFECTS, QTableWidgetItem(", ".join(ft.defects) if ft.defects else "—"))
            notes_preview = ft.notes.replace("\n", " ").strip()
            notes_item = QTableWidgetItem(notes_preview)
            notes_item.setToolTip(ft.notes)
            self.table.setItem(row, COL_NOTES, notes_item)

            shrink = "—" if ft.shrinkage_percent is None else f"{ft.shrinkage_percent:g}%"
            absorb = "—" if ft.water_absorption_percent is None else f"{ft.water_absorption_percent:g}%"
            self.table.setItem(row, COL_SHRINK, QTableWidgetItem(shrink))
            self.table.setItem(row, COL_ABSORB, QTableWidgetItem(absorb))

            firing_id = self._test_loads.get(ft.id)
            firing = self._loads.get(firing_id) if firing_id else None
            load_item = QTableWidgetItem(format_load(firing) if firing is not None else "—")
            if firing is not None:
                tip = [format_load(firing)]
                if firing.kiln:
                    tip.append(firing.kiln)
                load_item.setToolTip("\n".join(tip))
            self.table.setItem(row, COL_LOAD, load_item)
        self.table.resizeRowsToContents()
        tooltip_cells(self.table)
        self._loading_table = False
        self._update_advice()
        self._update_details()

    # -- actions -----------------------------------------------------------------

    def open_new_firing_test(self) -> None:
        """Open the add-firing dialog for the current recipe (used by menus)."""
        self._on_add_clicked()

    def _on_add_clicked(self) -> None:
        if self._recipe_id is None:
            return
        dialog = FiringTestDialog(self._conn, self._recipe_id, parent=self)
        if dialog.exec():
            self.refresh()
            self.firingTestsChanged.emit()

    def _on_edit_clicked(self, firing_test_id: int) -> None:
        existing = get_firing_test(self._conn, firing_test_id)
        if existing is None:
            return
        dialog = FiringTestDialog(self._conn, self._recipe_id, existing_test=existing, parent=self)
        if dialog.exec():
            self.refresh()
            self.firingTestsChanged.emit()

    def _on_delete_clicked(self, firing_test_id: int) -> None:
        existing = get_firing_test(self._conn, firing_test_id)
        if existing is None:
            return
        confirm = QMessageBox.question(
            self, "Delete firing test", "Delete this test-firing record (and any attached photos)? This cannot be undone."
        )
        if confirm != QMessageBox.StandardButton.Yes:
            return
        try:
            delete_firing_test(self._conn, firing_test_id)
        except (ValueError, sqlite3.Error) as exc:
            # Same handling as the main window's recipe delete: report it and
            # leave both the table and the record exactly as they were.
            report_write_failure(self, "Couldn't delete firing test", exc)
            return
        # The row is gone now, so clearing its photos can only leave orphaned
        # files behind, never a dangling reference -- clean up after the delete
        # and report a failure as a warning rather than aborting the delete.
        failed_photos = 0
        for photo_path in existing.photo_paths:
            try:
                recipe_files.delete_photo(self._conn, photo_path)
            except OSError:
                failed_photos += 1
        self.refresh()
        self.firingTestsChanged.emit()
        if failed_photos:
            QMessageBox.warning(
                self,
                "Firing test deleted",
                f"{failed_photos} photo file(s) could not be removed and were left on disk.",
            )

"""
Kiln Log tab: every test-firing in the library, newest fired first.

Firing History answers "how did this recipe behave over time"; this answers the
other studio question -- "what was in that load, and how did it all come out?"
A kiln load is many glazes fired together, so the useful view is one row per
firing test across every recipe, with the recipe named in the row.

Read-only by design: tests are added/edited/deleted from the recipe they belong
to (Firing History tab), which keeps one write path for them. Opening a row
hands its recipe id to the main window through `recipeOpenRequested`, the same
signal and the same load path the Recipe Log tab uses.

Data comes from core.models.list_all_firing_tests(), which already orders
newest-first and leaves undated tests last; filtering here never reorders.
"""

from __future__ import annotations

import html
from typing import Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from core.firings import firing_ids_for_tests, firings_by_id, format_load, test_counts_by_firing
from core.layering import layered_summary_html
from core.models import list_all_firing_tests, list_clay_bodies, list_recipes
from ui.table_cells import compact_table, tooltip_cells

COL_DATE = 0
COL_RECIPE = 1
COL_RECIPE_CONE = 2
COL_CONE = 3
COL_ATMOSPHERE = 4
COL_BODY = 5
COL_SURFACE = 6
COL_DEFECTS = 7
COL_SG = 8
COL_SHRINK = 9
COL_ABSORB = 10
# Appended after the existing columns rather than inserted, so every index the
# rest of the app (and the tests) already uses keeps its meaning.
COL_LOAD = 11

ALL_CONES = ""  # sentinel data value for the combo's "no filter" entry
STANDALONE_LOAD = "__standalone__"  # load filter: tests not attached to any load

# An em dash, not 0 or "0.0%": "not measured" and "measured zero" are
# different facts about a test tile.
NOT_RECORDED = "\u2014"


def format_measurement(value: Optional[float]) -> str:
    """A percentage for a recorded measurement, an em dash when it wasn't."""
    if value is None:
        return NOT_RECORDED
    return f"{value:g}%"


def format_schedule(schedule: Optional[list]) -> str:
    """A one-line readable summary of a kiln schedule.

    Each segment is a dict with optional `rate_c_per_hour`, `target_c` and
    `hold_min`. Anything missing is skipped rather than shown as a bogus 0, so
    a partially-recorded schedule still reads honestly.
    """
    if not schedule:
        return "No schedule recorded."
    parts: list[str] = []
    for segment in schedule:
        if not isinstance(segment, dict):
            continue
        rate = segment.get("rate_c_per_hour")
        target = segment.get("target_c")
        hold = segment.get("hold_min")
        pieces: list[str] = []
        if rate not in (None, ""):
            try:
                pieces.append(f"{float(rate):g}\u00b0C/h")
            except (TypeError, ValueError):
                pass
        if target not in (None, ""):
            try:
                pieces.append(f"to {float(target):g}\u00b0C")
            except (TypeError, ValueError):
                pass
        if hold not in (None, "", 0):
            try:
                pieces.append(f"hold {float(hold):g} min")
            except (TypeError, ValueError):
                pass
        if pieces:
            parts.append(" ".join(pieces))
    return " \u00b7 ".join(parts) if parts else "No schedule recorded."


def _cone_sort_key(cone: str) -> tuple:
    """Order cones the way ceramicists read them: 04 before 6 before 10.

    Cone labels are free text ("6", "cone 6", "04", "10 reduction"). A purely
    numeric label sorts by value with leading-zero cones (04, 06) treated as
    the low-fire ones they are; anything else sorts after, alphabetically.
    """
    text = (cone or "").strip().lower()
    stripped = text.replace("cone", "").strip()
    try:
        value = float(stripped)
    except ValueError:
        return (1, text)
    # "04" is the low-fire series and must not sort as 4.0; a leading zero
    # means the 0x series, which runs cooler than the plain numbers.
    low_fire = stripped.startswith("0") and len(stripped) > 1
    return (0, value, 0 if low_fire else 1)


class KilnLogScreen(QWidget):
    recipeOpenRequested = Signal(int)  # recipe_id

    def __init__(self, conn, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._conn = conn
        self._entries: list = []
        self._visible: list = []
        self._loads: dict = {}
        self._test_loads: dict = {}
        self._load_counts: dict = {}
        self._recipe_names: dict = {}

        self.search_edit = QLineEdit(self)
        self.search_edit.setPlaceholderText("Search recipe, cone, atmosphere, surface, defect or notes\u2026")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.setAccessibleName("Search firings")
        self.search_edit.setAccessibleDescription(
            "Filters by recipe, cone, atmosphere, surface, defect, notes or load."
        )
        self.search_edit.textChanged.connect(self._apply_filters)

        self.cone_combo = QComboBox(self)
        self.cone_combo.setAccessibleName("Filter by cone")
        self.cone_combo.currentIndexChanged.connect(self._apply_filters)

        # A load is the firing; this narrows the log to one kiln full, which is
        # how a potter actually reviews results ("how did that load come out?").
        self.load_combo = QComboBox(self)
        self.load_combo.setAccessibleName("Filter by kiln load")
        self.load_combo.setAccessibleDescription(
            "Show every firing, only standalone tests, or one recorded kiln load."
        )
        self.load_combo.currentIndexChanged.connect(self._apply_filters)

        load_label = QLabel("&Load:", self)
        load_label.setBuddy(self.load_combo)
        cone_label = QLabel("&Cone:", self)
        cone_label.setBuddy(self.cone_combo)

        filter_row = QHBoxLayout()
        filter_row.addWidget(self.search_edit, stretch=1)
        filter_row.addWidget(load_label)
        filter_row.addWidget(self.load_combo)
        filter_row.addWidget(cone_label)
        filter_row.addWidget(self.cone_combo)

        self.count_label = QLabel(self)
        self.count_label.setStyleSheet("color: #666;")

        self.table = QTableWidget(0, 12, self)
        self.table.setHorizontalHeaderLabels(
            [
                "Date",
                "Recipe",
                "Recipe cone",
                "Cone fired",
                "Atmosphere",
                "Body / layers",
                "Surface",
                "Defects",
                "SG",
                "Shrink %",
                "Absorb %",
                "Load",
            ]
        )
        compact_table(self.table, stretch_columns=(COL_RECIPE,))
        self.table.setColumnWidth(COL_DATE, 85)
        self.table.setColumnWidth(COL_RECIPE_CONE, 80)
        self.table.setColumnWidth(COL_CONE, 70)
        self.table.setColumnWidth(COL_ATMOSPHERE, 85)
        self.table.setColumnWidth(COL_BODY, 170)
        self.table.setColumnWidth(COL_SURFACE, 75)
        self.table.setColumnWidth(COL_DEFECTS, 130)
        self.table.setColumnWidth(COL_SG, 55)
        self.table.setColumnWidth(COL_SHRINK, 65)
        self.table.setColumnWidth(COL_ABSORB, 65)
        self.table.setColumnWidth(COL_LOAD, 150)
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.table.setAccessibleName("Test firings")
        self.table.setAccessibleDescription(
            "Every logged firing, newest first. Double-click a row, or use "
            "Open recipe, to load its recipe into the editor."
        )
        self.table.cellDoubleClicked.connect(self._on_row_double_clicked)
        self.table.itemSelectionChanged.connect(self._update_details)

        self.details_box = QTextEdit(self)
        self.details_box.setReadOnly(True)
        self.details_box.setAccessibleName("Selected firing details")
        self.details_box.setAccessibleDescription(
            "Load, application, layered tile, measurements, schedule and notes "
            "for the highlighted firing."
        )
        self.details_box.setMaximumHeight(120)
        self.details_box.setStyleSheet("color: #333; background: #fafafa; font-size: 12px;")

        self.open_btn = QPushButton("&Open recipe", self)
        self.open_btn.setAccessibleName("Open this firing's recipe")
        self.open_btn.setToolTip("Load this firing's recipe into the editor")
        self.open_btn.setEnabled(False)
        self.open_btn.clicked.connect(self._on_open_clicked)

        details_row = QHBoxLayout()
        details_row.addWidget(self.details_box, stretch=1)
        details_row.addWidget(self.open_btn)

        layout = QVBoxLayout(self)
        layout.addLayout(filter_row)
        layout.addWidget(self.count_label)
        layout.addWidget(self.table, stretch=1)
        layout.addLayout(details_row)

        self.setTabOrder(self.search_edit, self.load_combo)
        self.setTabOrder(self.load_combo, self.cone_combo)
        self.setTabOrder(self.cone_combo, self.table)
        self.setTabOrder(self.table, self.details_box)
        self.setTabOrder(self.details_box, self.open_btn)

        self.refresh()

    # -- public API --------------------------------------------------------------

    def refresh(self) -> None:
        """Reload from the database; call after any firing test changes."""
        self._entries = list_all_firing_tests(self._conn)
        self._recipe_names = {recipe.id: recipe.name for recipe in list_recipes(self._conn)}
        self._loads = firings_by_id(self._conn)
        self._test_loads = firing_ids_for_tests(self._conn)
        self._load_counts = test_counts_by_firing(self._conn)
        self._repopulate_loads()
        self._repopulate_cones()
        self._apply_filters()

    def visible_entries(self) -> list:
        """The entries currently shown, in display order (used by tests)."""
        return list(self._visible)

    # -- filtering -----------------------------------------------------------------

    def _repopulate_loads(self) -> None:
        current = self.load_combo.currentData() if self.load_combo.count() else ""
        self.load_combo.blockSignals(True)
        self.load_combo.clear()
        self.load_combo.addItem("All loads", "")
        self.load_combo.addItem("Standalone only", STANDALONE_LOAD)
        ordered = sorted(
            self._loads.values(),
            key=lambda firing: (firing.date_fired or "", firing.id or 0),
            reverse=True,
        )
        for firing in ordered:
            count = self._load_counts.get(firing.id, 0)
            label = format_load(firing) + f" \u00b7 {count} test{'s' if count != 1 else ''}"
            self.load_combo.addItem(label, firing.id)
        index = self.load_combo.findData(current)
        self.load_combo.setCurrentIndex(index if index >= 0 else 0)
        self.load_combo.blockSignals(False)

    def _load_label(self, firing_test) -> str:
        firing_id = self._test_loads.get(firing_test.id)
        firing = self._loads.get(firing_id) if firing_id else None
        return format_load(firing) if firing is not None else NOT_RECORDED

    def _repopulate_cones(self) -> None:
        cones = set()
        for entry in self._entries:
            for cone in (entry.firing_test.cone_fired, entry.recipe_cone):
                if cone:
                    cones.add(str(cone).strip())
        current = self.cone_combo.currentData() if self.cone_combo.count() else ALL_CONES
        self.cone_combo.blockSignals(True)
        self.cone_combo.clear()
        self.cone_combo.addItem("All cones", ALL_CONES)
        for cone in sorted(cones, key=_cone_sort_key):
            self.cone_combo.addItem(cone, cone)
        index = self.cone_combo.findData(current)
        self.cone_combo.setCurrentIndex(index if index >= 0 else 0)
        self.cone_combo.blockSignals(False)

    def _matches(self, entry, needle: str) -> bool:
        if not needle:
            return True
        test = entry.firing_test
        firing_id = self._test_loads.get(test.id)
        firing = self._loads.get(firing_id) if firing_id else None
        haystack = " ".join(
            str(part)
            for part in (
                entry.recipe_name,
                entry.recipe_cone,
                test.cone_fired,
                test.atmosphere,
                test.surface_result,
                " ".join(test.defects),
                test.notes,
                test.application,
                self._recipe_names.get(test.top_recipe_id),
                format_load(firing) if firing is not None else None,
                firing.kiln if firing is not None else None,
            )
            if part
        ).lower()
        return needle in haystack

    def _apply_filters(self) -> None:
        needle = self.search_edit.text().strip().lower()
        cone = self.cone_combo.currentData() or ALL_CONES
        load = self.load_combo.currentData() if self.load_combo.count() else ""
        visible = []
        for entry in self._entries:
            test_id = entry.firing_test.id
            attached = self._test_loads.get(test_id)
            if not self._matches(entry, needle):
                continue
            if cone and not (
                str(entry.firing_test.cone_fired or "").strip() == cone
                or str(entry.recipe_cone or "").strip() == cone
            ):
                continue
            if load == STANDALONE_LOAD and attached is not None:
                continue
            if isinstance(load, int) and attached != load:
                continue
            visible.append(entry)
        self._visible = visible
        self._fill_table(visible)

    # -- table -------------------------------------------------------------------

    def _fill_table(self, entries: list) -> None:
        body_names = {body.id: body.name for body in list_clay_bodies(self._conn)}
        self.table.blockSignals(True)
        self.table.setRowCount(len(entries))
        for row, entry in enumerate(entries):
            test = entry.firing_test
            date_item = QTableWidgetItem(test.date_fired or NOT_RECORDED)
            date_item.setData(Qt.ItemDataRole.UserRole, entry.recipe_id)
            self.table.setItem(row, COL_DATE, date_item)

            self.table.setItem(row, COL_RECIPE, QTableWidgetItem(entry.recipe_name))
            self.table.setItem(row, COL_RECIPE_CONE, QTableWidgetItem(entry.recipe_cone or NOT_RECORDED))
            self.table.setItem(row, COL_CONE, QTableWidgetItem(test.cone_fired or NOT_RECORDED))
            self.table.setItem(row, COL_ATMOSPHERE, QTableWidgetItem(test.atmosphere or NOT_RECORDED))

            body = body_names.get(test.clay_body_id) if test.clay_body_id else None
            applied = [
                part
                for part in (
                    body,
                    f"{test.coats} coat{'s' if test.coats != 1 else ''}" if test.coats else None,
                    f"over {self._recipe_names[test.top_recipe_id]}"
                    if test.top_recipe_id in self._recipe_names
                    else None,
                )
                if part
            ]
            self.table.setItem(
                row,
                COL_BODY,
                QTableWidgetItem(" \u00b7 ".join(applied) if applied else NOT_RECORDED),
            )
            self.table.setItem(row, COL_SURFACE, QTableWidgetItem(test.surface_result or NOT_RECORDED))

            defects_text = ", ".join(test.defects) if test.defects else NOT_RECORDED
            self.table.setItem(row, COL_DEFECTS, QTableWidgetItem(defects_text))

            sg = f"{test.specific_gravity:g}" if test.specific_gravity else NOT_RECORDED
            self.table.setItem(row, COL_SG, QTableWidgetItem(sg))
            self.table.setItem(row, COL_SHRINK, QTableWidgetItem(format_measurement(test.shrinkage_percent)))
            self.table.setItem(row, COL_ABSORB, QTableWidgetItem(format_measurement(test.water_absorption_percent)))

            load_item = QTableWidgetItem(self._load_label(test))
            firing_id = self._test_loads.get(test.id)
            firing = self._loads.get(firing_id) if firing_id else None
            if firing is not None:
                tip = [format_load(firing)]
                if firing.notes:
                    tip.append(firing.notes)
                load_item.setToolTip("\n".join(tip))
            self.table.setItem(row, COL_LOAD, load_item)
        self.table.blockSignals(False)
        self.table.resizeRowsToContents()
        tooltip_cells(self.table)

        total = len(self._entries)
        if not total:
            self.count_label.setText(
                "No test firings logged yet \u2014 add one from a recipe's Firing History tab."
            )
        elif len(entries) == total:
            self.count_label.setText(f"{total} firing{'s' if total != 1 else ''}")
        else:
            self.count_label.setText(f"Showing {len(entries)} of {total} firings")

        if entries:
            self.table.setCurrentCell(0, COL_DATE)
        else:
            self.open_btn.setEnabled(False)
            self.details_box.clear()
        self._update_details()

    def _current_entry(self):
        row = self.table.currentRow()
        if row < 0 or row >= len(self._visible):
            return None
        return self._visible[row]

    def _update_details(self) -> None:
        entry = self._current_entry()
        if entry is None:
            self.open_btn.setEnabled(False)
            self.details_box.clear()
            return
        self.open_btn.setEnabled(True)
        test = entry.firing_test
        body_names = {body.id: body.name for body in list_clay_bodies(self._conn)}
        body = body_names.get(test.clay_body_id) if test.clay_body_id else None

        heading = (
            f"<b>{html.escape(entry.recipe_name)}</b> \u2014 "
            f"{html.escape(test.date_fired or 'undated')}"
        )
        if test.cone_fired:
            heading += f" \u00b7 cone {html.escape(str(test.cone_fired))}"
        if test.atmosphere:
            heading += f" \u00b7 {html.escape(str(test.atmosphere))}"
        lines = [heading]

        firing_id = self._test_loads.get(test.id)
        firing = self._loads.get(firing_id) if firing_id else None
        if firing is not None:
            count = self._load_counts.get(firing.id, 0)
            load_line = (
                f"<b>Kiln load</b> \u2014 {html.escape(format_load(firing))} "
                f"({count} test{'s' if count != 1 else ''})"
            )
            if firing.notes:
                load_line += ": " + html.escape(
                    firing.notes.replace("\n", " ").strip()
                )
            lines.append(load_line)
        else:
            lines.append("<b>Kiln load</b> \u2014 standalone; not part of a recorded load.")

        applied = [
            part
            for part in (
                body,
                test.application or None,
                f"{test.coats} coat{'s' if test.coats != 1 else ''}" if test.coats else None,
                f"SG {test.specific_gravity:g}" if test.specific_gravity else None,
            )
            if part
        ]
        if applied:
            lines.append("Applied: " + html.escape(" \u00b7 ".join(applied)))
        if test.top_recipe_id is not None:
            lines.append(layered_summary_html(self._conn, test.recipe_id, test))

        measured = [
            f"shrinkage {test.shrinkage_percent:g}%"
            for _ in [0]
            if test.shrinkage_percent is not None
        ] + [
            f"absorption {test.water_absorption_percent:g}%"
            for _ in [0]
            if test.water_absorption_percent is not None
        ]
        if measured:
            lines.append("Tile: " + " \u00b7 ".join(measured))
        lines.append("Schedule: " + html.escape(format_schedule(test.schedule)))
        if test.notes:
            lines.append(
                "Notes: "
                + html.escape(test.notes.replace("\n", " ").strip())
            )
        self.details_box.setHtml("<br>".join(lines))

    # -- actions ------------------------------------------------------------------

    def _on_row_double_clicked(self, row: int, _column: int) -> None:
        if row < 0 or row >= len(self._visible):
            return
        self.recipeOpenRequested.emit(self._visible[row].recipe_id)

    def _on_open_clicked(self) -> None:
        entry = self._current_entry()
        if entry is not None:
            self.recipeOpenRequested.emit(entry.recipe_id)

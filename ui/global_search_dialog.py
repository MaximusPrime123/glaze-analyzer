"""
The Ctrl+K quick search dialog: one box over recipes, materials, firing tests,
physical test records and clay bodies.

The dialog itself only *finds* things. Acting on a result is left to the main
window through signals, because what "open a material" means (switch to the
Materials Database tab and select the row) is the window's business -- this
screen has no tabs to switch to.

Results are grouped by kind with a non-selectable section heading, so the list
reads as "2 recipes, 1 material, 3 firings" rather than an undifferentiated
blob. The heading rows are deliberately not selectable: arrow keys and Enter
must always land on something that can actually be opened.
"""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QFont
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
)

from ui.chemistry_filter_dialog import ChemistryFilterDialog

from core.search import (
    KIND_CLAY_BODY,
    KIND_FIRING,
    KIND_MATERIAL,
    KIND_RECIPE,
    KIND_TEST_RECORD,
    SearchHit,
    group_hits,
    search_all,
)

_KIND_LABELS = {
    KIND_RECIPE: "Recipes",
    KIND_MATERIAL: "Materials",
    KIND_FIRING: "Test firings",
    KIND_TEST_RECORD: "Physical tests",
    KIND_CLAY_BODY: "Clay bodies",
}

# Row data roles: the item's own role on a result row is its SearchHit; the
# section heading rows carry HEADER_ROLE instead (and are not selectable).
HIT_ROLE = Qt.ItemDataRole.UserRole
HEADER_ROLE = Qt.ItemDataRole.UserRole + 1

SEARCH_DEBOUNCE_MS = 150
RESULT_LIMIT = 100

SEARCH_SCOPE_HINT = (
    "Searches recipes (name, tags, notes); materials (name, aliases, source "
    "notes); test firings (notes, surface, defects, atmosphere, cone); "
    "physical tests (type, result, method, notes); and clay bodies."
)


class GlobalSearchDialog(QDialog):
    """Type to search the whole library; Enter opens the highlighted result."""

    recipeOpenRequested = Signal(int)  # recipe_id
    materialSelected = Signal(int)  # material_id
    firingSelected = Signal(int, int)  # firing_test_id, recipe_id
    testRecordSelected = Signal(int, int)  # test_record_id, recipe_id

    def __init__(self, conn, parent=None):
        super().__init__(parent)
        self._conn = conn
        self._hits: list[SearchHit] = []

        self.setWindowTitle("Search library")
        self.resize(680, 480)

        self.search_edit = QLineEdit(self)
        self.search_edit.setPlaceholderText(
            "Search recipes, materials, firings, physical tests, clay bodies\u2026"
        )
        self.search_edit.setAccessibleName("Search the library")
        self.search_edit.setAccessibleDescription(
            "Recipes, materials, firing notes, physical test results, tags and clay bodies."
        )
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.textChanged.connect(self._on_text_changed)

        self.hint_label = QLabel(self)
        self.hint_label.setStyleSheet("color: #666;")
        self.hint_label.setWordWrap(True)

        self.results_list = QListWidget(self)
        self.results_list.setAccessibleName("Search results")
        self.results_list.setAccessibleDescription(
            "Matches for the search above, grouped by what they are."
        )
        self.results_list.setAlternatingRowColors(True)
        self.results_list.setUniformItemSizes(False)
        self.results_list.itemActivated.connect(self._on_item_activated)
        self.results_list.itemDoubleClicked.connect(self._on_item_activated)
        self.results_list.currentItemChanged.connect(self._on_current_changed)

        # Text search answers "where did I write that down"; the chemistry
        # filter answers "what fits these numbers". Keeping it one click away
        # is the difference between the feature existing and being found.
        self.chemistry_button = QPushButton("Filter by chemistry\u2026", self)
        self.chemistry_button.setToolTip(
            "Find recipes by cone, COE, durability zone, or materials they must or must not contain."
        )
        self.chemistry_button.clicked.connect(self._open_chemistry_filter)
        search_row = QHBoxLayout()
        search_row.addWidget(self.search_edit, 1)
        search_row.addWidget(self.chemistry_button)

        layout = QVBoxLayout(self)
        layout.addLayout(search_row)
        layout.addWidget(self.hint_label)
        layout.addWidget(self.results_list)

        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(SEARCH_DEBOUNCE_MS)
        self._debounce.timeout.connect(self.run_search_now)

        self._show_placeholder()
        self.search_edit.setFocus()

    # -- searching ---------------------------------------------------------

    def _on_text_changed(self, _text: str) -> None:
        # One query per pause, not one per keystroke: search_all reads the whole
        # library, which is cheap but not free, and the intermediate strings
        # ("s", "si", "sil") are not queries anyone asked for.
        self._debounce.start()

    def run_search_now(self) -> None:
        """Run the current query immediately (the debounce normally calls this)."""
        self._debounce.stop()
        query = self.search_edit.text()
        self._hits = search_all(self._conn, query, limit=RESULT_LIMIT)
        self._rebuild_list(query)

    def results(self) -> list[SearchHit]:
        """The hits currently displayed, in display order (for tests/wiring)."""
        return list(self._hits)

    def _rebuild_list(self, query: str) -> None:
        self.results_list.blockSignals(True)
        self.results_list.clear()
        if not query.strip():
            self._add_heading("Type to search\u2026")
            self.hint_label.setText(SEARCH_SCOPE_HINT)
            self.results_list.blockSignals(False)
            self._show_placeholder_only(True)
            return

        grouped = group_hits(self._hits)
        if not grouped:
            self._add_heading(f"No matches for \u201c{query.strip()}\u201d")
            self.hint_label.setText("Nothing in the library matched that. Try fewer words.")
            self.results_list.blockSignals(False)
            self._show_placeholder_only(True)
            return

        self._show_placeholder_only(False)
        for kind, section in grouped:
            heading = QListWidgetItem(f"{_KIND_LABELS.get(kind, kind)} ({len(section)})")
            heading.setFlags(Qt.ItemFlag.NoItemFlags)
            heading.setData(HEADER_ROLE, True)
            font = QFont(heading.font())
            font.setBold(True)
            heading.setFont(font)
            heading.setForeground(QBrush(QColor("gray")))
            self.results_list.addItem(heading)
            for hit in section:
                item = QListWidgetItem(self._item_text(hit))
                item.setData(HIT_ROLE, hit)
                item.setToolTip(hit.detail or hit.label)
                self.results_list.addItem(item)

        self.hint_label.setText(
            f"{len(self._hits)} result{'s' if len(self._hits) != 1 else ''} "
            "\u2014 Enter opens the highlighted one, Esc closes."
        )
        self.results_list.setCurrentRow(self._first_result_row())
        self.results_list.blockSignals(False)
        self._on_current_changed(self.results_list.currentItem(), None)

    @staticmethod
    def _item_text(hit: SearchHit) -> str:
        return f"{hit.label}   \u2014   {hit.detail}" if hit.detail else hit.label

    def _add_heading(self, text: str) -> None:
        item = QListWidgetItem(text)
        item.setFlags(Qt.ItemFlag.NoItemFlags)
        item.setData(HEADER_ROLE, True)
        self.results_list.addItem(item)

    def _first_result_row(self) -> int:
        for row in range(self.results_list.count()):
            item = self.results_list.item(row)
            if item is not None and item.data(HIT_ROLE) is not None:
                return row
        return -1

    def _show_placeholder(self) -> None:
        self._add_heading("Type to search\u2026")
        self.hint_label.setText(SEARCH_SCOPE_HINT)
        self._show_placeholder_only(True)

    def _show_placeholder_only(self, placeholder: bool) -> None:
        # Only cosmetic: keeps the "nothing to open" state from looking like a
        # result list with an unselectable row at the top.
        self.results_list.setEnabled(not placeholder)

    # -- activation --------------------------------------------------------

    def _on_current_changed(self, current: Optional[QListWidgetItem], _previous) -> None:
        hit = current.data(HIT_ROLE) if current is not None else None
        if isinstance(hit, SearchHit):
            self.hint_label.setText(hit.detail or hit.label)

    def _on_item_activated(self, item: QListWidgetItem) -> None:
        self._activate(item)

    def activate_current(self) -> bool:
        """Open the highlighted result; False when there is nothing to open."""
        return self._activate(self.results_list.currentItem())

    def _open_chemistry_filter(self) -> None:
        """Open the numeric filter, forwarding the recipe it opens."""
        dialog = ChemistryFilterDialog(self._conn, self)
        dialog.open_recipe_requested.connect(self._on_filter_recipe_opened)
        dialog.exec()

    def _on_filter_recipe_opened(self, recipe_id: int) -> None:
        self.recipeOpenRequested.emit(recipe_id)
        self.accept()

    def _activate(self, item: Optional[QListWidgetItem]) -> bool:
        hit = item.data(HIT_ROLE) if item is not None else None
        if not isinstance(hit, SearchHit):
            return False
        if hit.kind == KIND_RECIPE:
            self.recipeOpenRequested.emit(hit.id)
        elif hit.kind == KIND_MATERIAL:
            self.materialSelected.emit(hit.id)
        elif hit.kind == KIND_FIRING and hit.extra_id is not None:
            self.firingSelected.emit(hit.id, hit.extra_id)
        elif hit.kind == KIND_TEST_RECORD and hit.extra_id is not None:
            self.testRecordSelected.emit(hit.id, hit.extra_id)
        elif hit.kind == KIND_CLAY_BODY:
            # A clay body has no screen to open, so the search still helps by
            # finding it -- but activation must not pretend something happened.
            return False
        else:
            return False
        self.accept()
        return True

    # -- keyboard ----------------------------------------------------------

    def keyPressEvent(self, event) -> None:  # noqa: N802 (Qt override naming)
        if event.key() in (Qt.Key.Key_Down, Qt.Key.Key_Up):
            self._step(1 if event.key() == Qt.Key.Key_Down else -1)
            return
        super().keyPressEvent(event)

    def _step(self, delta: int) -> None:
        """Move the highlight to the next/previous *result* row.

        Section headings are skipped explicitly rather than relying on Qt's
        non-selectable-item behaviour, which differs by platform and style.
        """
        count = self.results_list.count()
        if count == 0:
            return
        row = self.results_list.currentRow()
        if row < 0:
            row = self._first_result_row() - delta
        candidate = row + delta
        while 0 <= candidate < count:
            item = self.results_list.item(candidate)
            if item is not None and item.data(HIT_ROLE) is not None:
                self.results_list.setCurrentRow(candidate)
                return
            candidate += delta

"""Bring in the recipes made on the phone (File -> Import phone recipes...).

The reading and the plan live in core/phone_import.py, which has no Qt. This
window only chooses a file, shows what will happen to each recipe and asks
before anything is written.
"""

from __future__ import annotations

import sqlite3
import threading
from html import escape
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QEvent, Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core import models, phone_import
from ui.add_material_dialog import AddMaterialDialog
from ui.materials_cache import MaterialsCache
from ui.recipe_editor_logic import PERCENT_BALANCED_TOLERANCE
from ui.screen_fit import ScreenFittingDialog, fit_dialog_with_visible_buttons

# The last item of each match list: make the material here, then use it for
# this phone name. None of the library's ids can equal this string.
ADD_MATERIAL = "__add_material__"
# The last item of a list for a name answered in an earlier file: drop that
# answer, so the next file asks for it again.
FORGET = "__forget__"
# The start of a link in a warning line: the row it names follows it.
LINK_ROW = "recipe:"


class PhoneImportDialog(ScreenFittingDialog):
    """Choose a phone file, look at the plan, then bring it in."""

    imported = Signal(str)

    def showEvent(self, event: QEvent) -> None:
        """Keep the press in view as the window grows after it opens.

        A chosen row adds the two fix rows and the change table below the
        recipes, and a short screen then cut Bring these in and Close off the
        bottom. The button row stays outside a scroll area, so it is always
        in reach on a short screen.
        """
        fit_dialog_with_visible_buttons(self)
        super().showEvent(event)

    def __init__(self, conn, parent=None):
        super().__init__(parent)
        self._conn = conn
        # The files this window is planning. One is the normal case; several
        # come in with one press and, from the main window, one undo point.
        self._exports: list[phone_import.PhoneExport] = []
        self._rows: list[phone_import.PlannedRow] = []
        # For each row in `_rows`, the file it came from: an index into
        # `_exports`. The table shows the files in the order the user chose.
        self._row_files: list[int] = []
        # A repeated material the user settled here, by phone recipe id and
        # material: "sum" or "first". Planning reads the file again, so this
        # is put back on every plan, including the one the press makes.
        self._merges: dict[tuple[str, int], str] = {}
        # A percent total the user settled here, by phone recipe id: "hundred"
        # for the base rows scaled to 100, "kept" for the amounts left as the
        # file sent them. Planning reads the file again, so this is put back
        # on every plan, including the one the press makes.
        self._totals: dict[str, str] = {}
        # The user's own answer for a phone name this library does not have:
        # the name, lower case, mapped to a material here. The answers given
        # before come back with every file, so a name is answered once; a
        # choice made in this window is kept for the next file too.
        self._matches: dict[str, int] = {}
        # The answers that were already kept when the file was read: their rows
        # say so, and can change or forget one here.
        self._saved_answers: dict[str, int] = {}
        # True once an import wrote something. The window wraps the whole
        # dialog in one undoable bulk change and drops the point when nothing
        # was written.
        self.changed = False
        # The timer watching the scan of Downloads, when that scan is running
        # on its own thread: see load_newest_when_shown.
        self._scan_watch: Optional[QTimer] = None
        # How many times the user has chosen a file by hand. A scan answer that
        # comes back after a choice is dropped: the picked file wins.
        self._file_choices = 0

        self.setWindowTitle("Import phone recipes")
        # A comfortable size to start at. The columns follow the window from
        # its own smallest size up, so this is a choice, not a limit.
        self.resize(960, 620)
        # The smallest size worth allowing: here the material list still has
        # room for a name and its arrow, and every heading is whole.
        self.setMinimumWidth(560)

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
        self.choose_btn = QPushButton("Choose the phone files…", self)
        self.choose_btn.clicked.connect(self.choose_file)
        pick.addWidget(self.choose_btn)
        self.path_label = QLabel("No file chosen.", self)
        self.path_label.setStyleSheet("color: #666;")
        pick.addWidget(self.path_label, 1)
        layout.addLayout(pick)

        # The other direction: send the recipes here to the phone app. It
        # writes the same file format this window reads, so the recipes picked
        # up on the phone can be opened here and back again.
        send = QHBoxLayout()
        self.export_button = QPushButton("Send my recipes to the phone…", self)
        self.export_button.setToolTip(
            "Write every recipe in your library to one JSON file that the "
            "phone app can open"
        )
        self.export_button.clicked.connect(self.export_recipes)
        send.addWidget(self.export_button)
        self.export_hint = QLabel(
            "One file holds every recipe, with its rows, note, tags and batch "
            "size. Your library does not change.",
            self,
        )
        self.export_hint.setWordWrap(True)
        self.export_hint.setStyleSheet("color: #666;")
        send.addWidget(self.export_hint, 1)
        layout.addLayout(send)

        # Shown only for a file made with the phone's own material list: the
        # names in it may not be the names in this library, and a row that
        # cannot be matched is left out of its recipe. Said before the press.
        self.builtin_label = QLabel("", self)
        self.builtin_label.setWordWrap(True)
        self.builtin_label.setStyleSheet("color: #8a5a00;")
        self.builtin_label.setVisible(False)
        layout.addWidget(self.builtin_label)

        # An update replaces the whole mix, so a row the phone leaves out is
        # gone after the press. The change table shows that only for the row
        # the user chose; this warning names every row the file would drop.
        self.drop_label = self._warning_line(
            "Click a recipe's name to choose its row and see its rows."
        )
        layout.addWidget(self.drop_label)

        # A repeat no other line would show: two phone names settling on one
        # material would write that material twice in a recipe. Said before
        # the press, with the recipe and its rows, because the written recipe
        # would hold the material twice.
        # Each recipe's name is a link to its row, so the fixes sit under the
        # warning without the user hunting through the table for the name.
        self.duplicate_label = self._warning_line(
            "Click a recipe's name to choose its row and see its fixes."
        )
        layout.addWidget(self.duplicate_label)

        # The editor checks that a percent recipe's base rows add up to 100.
        # The same check runs here, so a file that fails it does not come in
        # without a word; the row preview names the total.
        self.total_label = self._warning_line(
            "Click a recipe's name to choose its row and see its fixes."
        )
        layout.addWidget(self.total_label)

        # Two kinds of fix the user can make before the press: a material that
        # two names would write, and a percent recipe whose base rows do not
        # read 100. Each pair of buttons acts on the selected recipe and says
        # what it will change, so there is no guess about what a press will do.
        self.settle_box = QWidget(self)
        settle = QVBoxLayout(self.settle_box)
        settle.setContentsMargins(0, 0, 0, 0)
        settle.setSpacing(4)

        self.repeat_box = QWidget(self.settle_box)
        repeat = QVBoxLayout(self.repeat_box)
        repeat.setContentsMargins(0, 0, 0, 0)
        repeat.setSpacing(2)
        self.settle_label = QLabel("", self.repeat_box)
        self.settle_label.setWordWrap(True)
        self.settle_label.setStyleSheet("color: #444;")
        repeat.addWidget(self.settle_label)
        repeat_buttons = QHBoxLayout()
        self.merge_button = QPushButton("Add the amounts into one row", self.repeat_box)
        self.merge_button.setToolTip(
            "Write one row for this material, with the two amounts added."
        )
        self.merge_button.clicked.connect(
            lambda: self.settle_duplicate(phone_import.MERGE_SUM)
        )
        self.keep_button = QPushButton("Keep the first row", self.repeat_box)
        self.keep_button.setToolTip(
            "Write the first row for this material and drop the rows after it."
        )
        self.keep_button.clicked.connect(
            lambda: self.settle_duplicate(phone_import.MERGE_FIRST)
        )
        repeat_buttons.addWidget(self.merge_button)
        repeat_buttons.addWidget(self.keep_button)
        repeat_buttons.addStretch(1)
        repeat.addLayout(repeat_buttons)
        settle.addWidget(self.repeat_box)

        self.total_box = QWidget(self.settle_box)
        total = QVBoxLayout(self.total_box)
        total.setContentsMargins(0, 0, 0, 0)
        total.setSpacing(2)
        self.settle_total_label = QLabel("", self.total_box)
        self.settle_total_label.setWordWrap(True)
        self.settle_total_label.setStyleSheet("color: #444;")
        total.addWidget(self.settle_total_label)
        # The same two words as the warning above the table, so the fix and
        # the number it changes read as one thing.
        total_buttons = QHBoxLayout()
        self.hundred_button = QPushButton("Make them add up to 100", self.total_box)
        self.hundred_button.setToolTip(
            "Scale every base row so the recipe reads 100 %, and keeps the "
            "share each row has now."
        )
        self.hundred_button.clicked.connect(
            lambda: self.settle_total(phone_import.TOTAL_HUNDRED)
        )
        self.leave_total_button = QPushButton("Leave them as they are", self.total_box)
        self.leave_total_button.setToolTip(
            "Write the amounts this file sent, with their own total."
        )
        self.leave_total_button.clicked.connect(
            lambda: self.settle_total(phone_import.TOTAL_KEPT)
        )
        total_buttons.addWidget(self.hundred_button)
        total_buttons.addWidget(self.leave_total_button)
        total_buttons.addStretch(1)
        total.addLayout(total_buttons)
        settle.addWidget(self.total_box)
        self.settle_box.setVisible(False)
        layout.addWidget(self.settle_box)

        # The same two fixes for every recipe at once, so a file with many
        # repeats or many short totals does not take a click per row. Each is
        # off while no recipe needs it.
        settle_all_row = QHBoxLayout()
        self.merge_all_button = QPushButton("Add all the amounts into one row", self)
        self.merge_all_button.setToolTip(
            "Settle every material that a recipe would write twice."
        )
        self.merge_all_button.setEnabled(False)
        self.merge_all_button.clicked.connect(self.settle_all_repeats)
        self.hundred_all_button = QPushButton("Make every total add up to 100", self)
        self.hundred_all_button.setToolTip(
            "Scale the base rows of every percent recipe that is off 100."
        )
        self.hundred_all_button.setEnabled(False)
        self.hundred_all_button.clicked.connect(self.settle_all_totals)
        settle_all_row.addWidget(self.merge_all_button)
        settle_all_row.addWidget(self.hundred_all_button)
        settle_all_row.addStretch(1)
        layout.addLayout(settle_all_row)

        # One press for the whole file, so a long list of recipes does not need
        # one click per row. They act on Bring in? only: the Replace? tick asks
        # a question for each row and is never answered in bulk.
        tick_row = QHBoxLayout()
        self.tick_all_button = QPushButton("Tick all", self)
        self.tick_all_button.setToolTip("Bring in every recipe in the file.")
        self.tick_all_button.setEnabled(False)
        self.tick_all_button.clicked.connect(lambda: self.set_all_included(True))
        self.tick_none_button = QPushButton("Tick none", self)
        self.tick_none_button.setToolTip(
            "Leave every recipe out. Nothing is written, and the file is kept."
        )
        self.tick_none_button.setEnabled(False)
        self.tick_none_button.clicked.connect(lambda: self.set_all_included(False))
        tick_row.addWidget(self.tick_all_button)
        tick_row.addWidget(self.tick_none_button)
        tick_row.addStretch(1)
        layout.addLayout(tick_row)

        self.table = QTableWidget(0, 6, self)
        # The long headings take two lines, so their columns can be narrow and
        # still show every word at the window's smallest size.
        self.table.setHorizontalHeaderLabels(
            [
                "Recipe",
                "What will\nhappen",
                "Not in your\nlibrary",
                "Replace?",
                "Bring in?",
                "Phone\nsaved",
            ]
        )
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        # A copy's line names the new recipe, so it can be longer than its
        # column. Let it wrap and let the row grow, rather than cut it short.
        self.table.setWordWrap(True)
        # Every column follows the window, at its smallest size and at any
        # wider one: the three that hold text share the room and wrap, the two
        # tick columns fit their own heading. No fixed width is set anywhere,
        # so a resize never clips the last column and never leaves a gap.
        header = self.table.horizontalHeader()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        # Two moves for the eye, while the model columns stay as they are, so
        # the code and its tests can keep one order: the whole-row answer comes
        # first, and the phone's save time sits beside the recipe's name.
        # moveSection counts the sections as they stand on screen now.
        self.table.horizontalHeader().moveSection(4, 0)
        self.table.horizontalHeader().moveSection(5, 2)
        # True while the table is being filled: setting an item's tick would
        # otherwise be read as the user ticking it.
        self._filling = False
        self.table.itemChanged.connect(self._on_item_changed)
        layout.addWidget(self.table, 1)

        # What the selected row would change in the note, tags or batch size.
        # A phone note can be older than one typed here, so it is shown before
        # the press, not after it.
        self.changes_label = QLabel(self)
        self.changes_label.setWordWrap(True)
        self.changes_label.setStyleSheet("color: #444;")
        self.table.itemSelectionChanged.connect(self._show_selected_changes)
        layout.addWidget(self.changes_label)

        # The rows and the batch weight the selected recipe would write. The
        # line above says which fields move; these are the amounts that go
        # into the mix, so the change can be read and not only described.
        self.rows_label = QLabel(self)
        self.rows_label.setWordWrap(True)
        self.rows_label.setStyleSheet("color: #444; margin-left: 12px;")

        # Every field and row an update would change, one line each. The line
        # above says which fields move; this names each amount, so the press
        # can be read before it is made. Hidden for a row that writes nothing.
        self.change_table = QTableWidget(0, 3, self)
        self.change_table.setHorizontalHeaderLabels(
            ["What", "Your copy", "From the phone"]
        )
        self.change_table.verticalHeader().setVisible(False)
        self.change_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.change_table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.Stretch
        )
        self.change_table.setWordWrap(True)
        # Small: a selected row's worth of changes, not a second library view.
        self.change_table.setMaximumHeight(150)
        self.change_table.setVisible(False)
        layout.addWidget(self.change_table)
        # The batch and totals line sits under the table, so the change table
        # lands right under the recipes, where the user looks for it.
        layout.addWidget(self.rows_label)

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
        # The list says "undone", but until now only Edit -> Undo bulk change
        # could do it. The file is already gone, so this is the way back from
        # the window that removed it. It acts on the newest line only.
        self.undo_button = QPushButton("Undo the newest import", self)
        self.undo_button.setEnabled(False)
        self.undo_button.setToolTip(
            "Put the library back as it was before the newest import that can "
            "still be undone. Press it again for the line before that. The "
            "copy an import kept stays."
        )
        self.undo_button.clicked.connect(self.undo_import)
        undo_row = QHBoxLayout()
        undo_row.addWidget(self.undo_button)
        # Why the button is off, when it is: a grey button with no reason reads
        # as a fault. Empty while the button can be pressed.
        self.undo_hint = QLabel("", self)
        self.undo_hint.setWordWrap(True)
        self.undo_hint.setStyleSheet("color: #666;")
        undo_row.addWidget(self.undo_hint, 1)
        layout.addLayout(undo_row)
        self._fill_history()

        buttons = QDialogButtonBox(self)
        self.import_button = buttons.addButton(
            "Bring these in", QDialogButtonBox.ButtonRole.AcceptRole
        )
        self.import_button.setEnabled(False)
        # A file kept for a conflict, an older copy or a missing material has
        # to be dealt with by hand; this is the way out without leaving the
        # window to find it. It asks first, and the library never changes.
        # ResetRole keeps it at the far left, away from Bring these in: the two
        # look alike and sit side by side otherwise, and one of them writes to
        # the library while the other never does.
        self.delete_button = buttons.addButton(
            "Delete the file", QDialogButtonBox.ButtonRole.ResetRole
        )
        self.delete_button.setEnabled(False)
        self.delete_button.setToolTip(
            "Remove the phone file. Nothing in your library changes."
        )
        close_button = buttons.addButton("Close", QDialogButtonBox.ButtonRole.RejectRole)
        self.import_button.clicked.connect(self.do_import)
        self.delete_button.clicked.connect(self.delete_phone_file)
        close_button.clicked.connect(self.reject)
        layout.addWidget(buttons)

    # -- reading ------------------------------------------------------

    def choose_file(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(
            self,
            "Choose the phone's recipe files",
            "",
            "Phone recipe file (*.json);;All files (*)",
        )
        if paths:
            # The user has chosen; a scan still running must not fill the
            # table over this choice when its answer comes back.
            self._file_choices += 1
            self.load_files([Path(path) for path in paths])

    def export_recipes(self) -> None:
        """Write every recipe to one file for the phone app.

        The file is the user's own, so it is written where they choose and no
        copy is kept in data/phone_imports: that folder holds the phone's
        files. Nothing in the library changes.
        """
        suggested = phone_import.default_downloads_dir() / phone_import.export_file_name()
        path, _ = QFileDialog.getSaveFileName(
            self,
            "Where should the phone file go?",
            str(suggested),
            "Phone recipe file (*.json);;All files (*)",
        )
        if not path:
            return
        try:
            summary = phone_import.write_export(self._conn, Path(path))
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Send my recipes to the phone", str(exc))
            return
        self.summary_label.setText(summary.message)

    def load_newest_when_shown(self, folder: Optional[Path] = None) -> None:
        """Fill in the newest phone file, but only after the window is up.

        The scan walks a few folders deep under Downloads. On a computer with
        a very large Downloads folder that can take seconds, and done before
        the window was shown it held the window back: it could not open until
        the scan had finished. Now the label says what is happening while the
        window opens, the scan runs on its own thread -- it reads nothing but
        the file system -- and the table fills in as soon as the scan ends.
        """
        self.path_label.setText("Looking in Downloads for a phone file\u2026")
        wanted = folder if folder is not None else phone_import.default_downloads_dir()
        # The thread leaves its one answer here; the timer below reads it on
        # the window's own thread, so the database is only touched there.
        answer: list[Optional[Path]] = []

        def scan() -> None:
            try:
                answer.append(phone_import.find_newest_export(wanted))
            except Exception:  # noqa: BLE001 - any failure means no file
                answer.append(None)

        thread = threading.Thread(target=scan, name="phone-newest-scan", daemon=True)
        thread.start()
        # The choices made so far; a choice made while the scan runs makes its
        # answer out of date.
        token = self._file_choices
        if self._scan_watch is not None:
            self._scan_watch.stop()
        self._scan_watch = QTimer(self)
        self._scan_watch.setInterval(50)
        self._scan_watch.timeout.connect(lambda: self._scan_ended(thread, answer, token))
        self._scan_watch.start()

    def _scan_ended(
        self, thread: threading.Thread, answer: list[Optional[Path]], token: int
    ) -> None:
        """Take the scan's answer, once it has one, on the window's own thread.

        A file the user chose while the scan was running is kept: the answer
        is dropped, so the table never changes under the choice. A scan that
        ends with no answer at all -- its thread died before it could leave
        one -- stops the timer and asks for a file, instead of leaving the
        window looking for one that will never come.
        """
        if thread.is_alive():
            return
        self._scan_watch.stop()
        if self._file_choices != token:
            return
        found = answer[0] if answer else None
        if found is None:
            self.path_label.setText(
                "No phone-recipes file in Downloads \u2014 choose the file."
            )
            return
        self.load_file(found)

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
        return self.load_files([path])

    def load_files(self, paths: list[Path]) -> bool:
        """Read one or more files and fill the table once for all of them.

        A refused file refuses the whole choice: the table is not left holding
        half of what the user asked for, and nothing is written either way.
        """
        exports: list[phone_import.PhoneExport] = []
        for path in paths:
            try:
                exports.append(phone_import.read_export(path))
            except ValueError as exc:
                QMessageBox.warning(self, "Import phone recipes", str(exc))
                return False
        if not exports:
            return False
        self._exports = exports
        self._saved_answers = phone_import.saved_matches(self._conn)
        self._matches = dict(self._saved_answers)
        self._plan_files()
        self.delete_button.setEnabled(True)
        self._show_paths()
        self._fill(self._rows)
        self._show_warnings()
        return True

    def _plan_files(self) -> None:
        """Plan every loaded file against the library, in the chosen order."""
        self._rows, self._row_files = [], []
        for index, export in enumerate(self._exports):
            for row in phone_import.plan_import(self._conn, export, self._matches):
                self._rows.append(row)
                self._row_files.append(index)
        self._put_settles_back()

    def _put_settles_back(self) -> None:
        """Settle what the user already settled, after a fresh plan."""
        self._put_settles_into(self._rows)

    def _put_settles_into(self, rows: list[phone_import.PlannedRow]) -> None:
        """Settle what the user already settled, in these rows.

        A fresh plan reads the file again and puts both repeated rows back,
        and its base rows add up to what the file sent. The choices are kept
        by recipe, so the recipe the press writes is the one the table showed,
        preview and total included. A total the user left alone needs no
        change here: the warning reads the same list and stays quiet.
        """
        for row in rows:
            recipe_id = str(row.recipe.phone_id)
            for (saved_id, material_id), mode in self._merges.items():
                if saved_id == recipe_id:
                    phone_import.merge_duplicate(row, material_id, mode)
            if self._totals.get(recipe_id) == phone_import.TOTAL_HUNDRED:
                phone_import.scale_to_hundred(self._conn, row)

    def _rows_of(self, index: int) -> list[phone_import.PlannedRow]:
        """The rows one loaded file planned, in table order."""
        return [
            row
            for row, file_index in zip(self._rows, self._row_files)
            if file_index == index
        ]

    def _show_paths(self) -> None:
        """Name the file, or the files, in the line above the table."""
        if not self._exports:
            self.path_label.setText("No file chosen.")
            return
        if len(self._exports) == 1:
            export = self._exports[0]
            name = export.path.name if export.path is not None else "a file"
            self.path_label.setText(
                f"{name} — made {export.made or 'on an unknown day'}"
            )
            return
        made = [export.made for export in self._exports if export.made]
        day = f"made {min(made)} to {max(made)}" if made else "made on unknown days"
        self.path_label.setText(f"{len(self._exports)} files — {day}")

    def refresh_library(self) -> None:
        """Read the library and the saved answers again, then plan again.

        A material can be added, renamed or deleted while this window is open.
        The lists in each row and the answers kept from earlier files were read
        when the file was, so a row could offer a material that has gone or
        miss one that has come. Read both again, then plan the file again; each
        row keeps its own ticks.
        """
        if not self._exports:
            return
        self._saved_answers = phone_import.saved_matches(self._conn)
        # Every answer made in this window was saved as it was made, and a
        # deleted material takes its answer with it, so the saved answers are
        # the whole truth for the names this library does not have.
        self._matches = dict(self._saved_answers)
        self._replan_rows()

    def changeEvent(self, event) -> None:
        """Check the file again when the window comes back to the front.

        The library can change while this window is open: a material added,
        renamed or deleted in another window. The rows and the saved answers
        were read from the library as it was then, so they are read again now.
        """
        super().changeEvent(event)
        if event.type() == QEvent.Type.ActivationChange and self.isActiveWindow():
            self.refresh_library()

    def delete_phone_file(self) -> None:
        """Delete the chosen phone files, after asking. The library is untouched.

        Each file is asked about with its own rows, so the count of recipes
        that would be lost belongs to it. A file the user says No to stays,
        and the rest are planned again without the ones that went.
        """
        if not self._exports:
            return
        deleted: list[str] = []
        keep: list[phone_import.PhoneExport] = []
        for index, export in enumerate(self._exports):
            path = export.path
            if path is None:
                keep.append(export)
                continue
            answer = QMessageBox.question(
                self,
                "Import phone recipes",
                phone_import.delete_question(path, self._rows_of(index)),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                keep.append(export)
                continue
            reason = phone_import.delete_source_reason(path)
            if reason:
                # The reason decides the sentence: a name that is not a phone
                # file is not the same as a file that has already gone.
                QMessageBox.warning(self, "Import phone recipes", reason)
                keep.append(export)
                continue
            deleted.append(path.name)
        if not deleted:
            return
        self._exports = keep
        if not self._exports:
            self._rows, self._row_files = [], []
            self.table.setRowCount(0)
            self._keep_table_room()
            # The material-list warning above the table belongs to the file
            # that has just gone, so it must not stay on screen.
            self._show_warnings()
            self.path_label.setText(f"{', '.join(deleted)} \u2014 deleted.")
            self.changes_label.setText("")
            self.changes_label.setVisible(False)
            self.rows_label.setText("")
            self.rows_label.setVisible(False)
            self._fill_change_table([])
            self.summary_label.setText(
                f"{', '.join(deleted)} was deleted. Nothing in your library changed."
            )
            self.import_button.setEnabled(False)
            self.delete_button.setEnabled(False)
            self.tick_all_button.setEnabled(False)
            self.tick_none_button.setEnabled(False)
            return
        # The files that stayed are planned again, so their rows stand alone.
        self._saved_answers = phone_import.saved_matches(self._conn)
        self._matches = dict(self._saved_answers)
        self._plan_files()
        self._show_paths()
        self._fill(self._rows)
        self._show_warnings()
        self.summary_label.setText(
            f"{', '.join(deleted)} was deleted. Nothing in your library changed."
        )

    def _warning_line(self, tooltip: str) -> QLabel:
        """One warning line above the table: wraps, and links a recipe's name."""
        label = QLabel("", self)
        label.setWordWrap(True)
        label.setStyleSheet("color: #8a5a00;")
        label.setVisible(False)
        label.setTextFormat(Qt.TextFormat.RichText)
        label.setToolTip(tooltip)
        label.linkActivated.connect(self.select_row_at)
        return label

    def _show_warning(self, label: QLabel, text: str) -> None:
        """Put one warning's words on its line, or hide the line."""
        label.setText(self._linked(text) if text else "")
        label.setVisible(bool(text))

    def _show_warnings(self) -> None:
        """Say what the file's names would do, before the press."""
        self._show_list_warning()
        self._show_drop_warning()
        self._show_duplicate_warning()
        self._show_total_warning()

    def _show_drop_warning(self) -> None:
        """Name each recipe whose update would remove a row from your copy."""
        if not self._exports:
            self._show_warning(self.drop_label, "")
            return
        self._show_warning(
            self.drop_label,
            phone_import.dropped_rows_text(self._conn, self._rows),
        )

    def _show_total_warning(self) -> None:
        """Warn when a percent recipe's base rows do not add up to 100."""
        if not self._exports:
            self.total_label.setText("")
            self.total_label.setVisible(False)
            return
        # A total the user has already settled is not named again: scaling it
        # makes it read 100, and a total left as it is was accepted.
        rows = [
            row
            for row in self._rows
            if str(row.recipe.phone_id) not in self._totals
        ]
        text = phone_import.total_warning(
            self._conn, rows, PERCENT_BALANCED_TOLERANCE
        )
        self._show_warning(self.total_label, text)

    def _show_duplicate_warning(self) -> None:
        """Name each recipe whose rows would write one material twice."""
        if not self._exports:
            # No file, no warning: the words belong to the file that is gone.
            self._show_warning(self.duplicate_label, "")
            return
        self._show_warning(
            self.duplicate_label,
            phone_import.duplicate_rows_text(self._conn, self._rows),
        )

    def _show_list_warning(self) -> None:
        """Say when the files' names may not be the names in this library."""
        if not self._exports:
            # No file, no warning: the words belong to the file that is gone.
            self.builtin_label.setText("")
            self.builtin_label.setVisible(False)
            return
        texts: list[str] = []
        for index, export in enumerate(self._exports):
            unmatched = [
                name for row in self._rows_of(index) for name in row.unmatched
            ]
            text = phone_import.list_warning(export, unmatched)
            if text:
                texts.append(text)
        text = "\n\n".join(texts)
        self.builtin_label.setText(text)
        self.builtin_label.setVisible(bool(text))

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
        # The button walks down the list: it stays on while any line can still
        # be taken back, not only the newest one.
        self.undo_button.setEnabled(phone_import.next_undo(self._conn) is not None)
        self.undo_hint.setText(phone_import.undo_reason(self._conn))
        self.history_label.setText(
            "Earlier imports" if entries else "Earlier imports: no phone file has come in yet."
        )

    def set_all_included(self, include: bool) -> None:
        """Tick or untick every row at once, for a file with many recipes.

        The tick is the same one the user sets on each row, so the plan, the
        summary and the press that follows cannot disagree with what is shown.
        """
        if not self._rows:
            return
        self._filling = True
        try:
            for index, row in enumerate(self._rows):
                row.include = include
                item = self.table.item(index, 4)
                if item is not None:
                    item.setCheckState(
                        Qt.CheckState.Checked if include else Qt.CheckState.Unchecked
                    )
                self.table.item(index, 1).setText(row.action_text)
        finally:
            self._filling = False
        # A left-out line is shorter than a brought-in one, so the rows can
        # shrink again.
        self.table.resizeRowsToContents()
        self._refresh()
        self._show_selected_changes()

    def undo_import(self) -> None:
        """Take back the newest import, then put the window in step with it."""
        result = phone_import.undo_newest_import(self._conn)
        QMessageBox.information(self, "Import phone recipes", result.message)
        if not result.done:
            self._fill_history()
            return
        # The work this window wrote is gone again, so the main window must
        # not keep the undo point that covered it.
        self.changed = False
        # The table's plan was made against the library as it was before this
        # undo, so read the files again. Their copies may have been deleted by
        # the import, and then there is nothing left to plan.
        paths = [
            export.path
            for export in self._exports
            if export.path is not None and export.path.is_file()
        ]
        if paths:
            self.load_files(paths)
        elif self._exports:
            self._exports, self._rows, self._row_files = [], [], []
            self.table.setRowCount(0)
            self._keep_table_room()
            self.path_label.setText("No file chosen.")
            self._show_warnings()
            self.changes_label.setText("")
            self.changes_label.setVisible(False)
            self.rows_label.setText("")
            self.rows_label.setVisible(False)
            self._fill_change_table([])
            self.summary_label.setText("")
            self.import_button.setEnabled(False)
            self.delete_button.setEnabled(False)
            self.tick_all_button.setEnabled(False)
            self.tick_none_button.setEnabled(False)
        self._fill_history()
        # The library changed, so the main window refreshes as it does after
        # an import.
        self.imported.emit(result.message)

    def _fill(self, rows: list[phone_import.PlannedRow]) -> None:
        self._filling = True
        try:
            self.table.setRowCount(len(rows))
            for index, row in enumerate(rows):
                # With several files, the recipe's own name is not enough: two
                # files can hold a recipe of the same name.
                recipe_cell = row.recipe.name
                if len(self._exports) > 1 and index < len(self._row_files):
                    export = self._exports[self._row_files[index]]
                    if export.path is not None:
                        recipe_cell += "\n" + export.path.name
                cells = [
                    (0, recipe_cell),
                    (1, row.action_text),
                    (2, ", ".join(sorted(set(row.unmatched)))),
                    # The phone's own time, so "older than the copy here" can be
                    # checked by eye instead of taken on trust.
                    (5, phone_import.saved_text(self._conn, row)),
                ]
                for column, text in cells:
                    self.table.setItem(index, column, QTableWidgetItem(text))
                # A name this library does not have is the user's to answer:
                # one small list per name, starting at "Leave it out". The
                # text above still names it, so the row says why it is skipped
                # even when the lists are not open.
                old_box = self.table.cellWidget(index, 2)
                saved_names = self._saved_names_for(row)
                if row.unmatched or saved_names:
                    self.table.item(index, 2).setToolTip(
                        "Pick one of your materials for a name your library does "
                        "not have, or leave the row out."
                    )
                    self.table.setCellWidget(
                        index, 2, self._match_box(index, row.unmatched, saved_names)
                    )
                else:
                    # Every name in this row is answered, so the cell must not
                    # keep an old list: a matched row would still look missing.
                    self.table.setCellWidget(index, 2, None)
                if old_box is not None:
                    # The list being answered is replaced while its own signal
                    # is still running, so Qt deletes it only after that signal
                    # returns. Until then the old lists would be drawn over the
                    # new cell, so hide them now.
                    old_box.hide()
                # A recipe that would overwrite work done here gets its own
                # tick, unticked. The safe answer is to keep this program's
                # copy, and one tick must never answer for another recipe.
                if row.action in (phone_import.CONFLICT, phone_import.OLD):
                    row.replace = False
                    tick = QTableWidgetItem("")
                    tick.setFlags(
                        Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled
                    )
                    tick.setCheckState(Qt.CheckState.Unchecked)
                    tick.setToolTip("Replace your copy with this recipe's rows")
                    self.table.setItem(index, 3, tick)
                else:
                    self.table.setItem(index, 3, QTableWidgetItem(""))
                # Every recipe starts ticked. Unticking one is how the user
                # says no to it before the press, instead of importing it and
                # deleting it afterwards.
                bring = QTableWidgetItem("")
                bring.setFlags(
                    Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled
                )
                bring.setCheckState(
                    Qt.CheckState.Checked if row.include else Qt.CheckState.Unchecked
                )
                bring.setToolTip("Untick to leave this recipe out")
                self.table.setItem(index, 4, bring)
        finally:
            self._filling = False
        self.table.resizeRowsToContents()
        # A row that holds the match lists needs the room for them; the table
        # sizes its rows from the text alone.
        for index, row in enumerate(rows):
            widget = self.table.cellWidget(index, 2)
            if widget is None:
                continue
            self.table.setRowHeight(
                index, max(self.table.rowHeight(index), widget.sizeHint().height())
            )
        self._refresh()
        self._show_selected_changes()

    def _saved_names_for(self, row: phone_import.PlannedRow) -> list[str]:
        """The row's phone names that an answer from an earlier file settles.

        A name the library now has is matched by its own name, not by a saved
        answer, so it is not listed here.
        """
        names: list[str] = []
        for item in row.recipe.items:
            name = str(item.get("name") or "").strip()
            if not name or name.lower() not in self._saved_answers:
                continue
            if models.get_material_by_name(self._conn, name) is None:
                names.append(name)
        return names

    def _match_box(
        self, index: int, names: list[str], saved_names: list[str] = ()
    ) -> QWidget:
        """The lists that let the user match one phone name to a material here."""
        box = QWidget(self.table)
        column = QVBoxLayout(box)
        column.setContentsMargins(2, 2, 2, 2)
        column.setSpacing(2)
        for name in sorted(set(names)):
            line = QHBoxLayout()
            line.setSpacing(4)
            label = QLabel(name, box)
            label.setToolTip("This name is not in your library.")
            combo = QComboBox(box)
            combo.setToolTip(
                f"Choose the material here for {name}, add it to your library, "
                "or leave the row out."
            )
            combo.addItem("Leave it out", None)
            for material in models.list_materials(self._conn):
                combo.addItem(material.name, material.id)
            # A name the library does not have is often a material the user
            # does have and has not added yet. Making it here keeps the file,
            # the plan and the ticks, instead of a trip to the materials list.
            combo.addItem("Add this material to your library\u2026", ADD_MATERIAL)
            chosen = self._matches.get(name.strip().lower())
            if chosen is not None:
                position = combo.findData(chosen)
                if position >= 0:
                    combo.setCurrentIndex(position)
            combo.currentIndexChanged.connect(
                lambda _index, key=name.strip().lower(), shown=name, widget=combo: self._pick_material(
                    key, widget, shown
                )
            )
            line.addWidget(label)
            line.addWidget(combo, 1)
            column.addLayout(line)
        # A name an earlier file answered says so and shows the pick, so the
        # row is not a silent decision: it can be changed or forgotten here.
        for name in sorted(set(saved_names)):
            name_box = QVBoxLayout()
            name_box.setSpacing(2)
            label = QLabel(f"{name} \u2014 saved answer", box)
            label.setWordWrap(True)
            label.setToolTip(
                "Answered in an earlier phone file. Change it, or forget it, here."
            )
            combo = QComboBox(box)
            combo.setToolTip(f"Change the material for {name}, or forget the answer.")
            for material in models.list_materials(self._conn):
                combo.addItem(material.name, material.id)
            combo.addItem("Add this material to your library\u2026", ADD_MATERIAL)
            combo.addItem("Forget this saved answer", FORGET)
            chosen = self._saved_answers.get(name.strip().lower())
            if chosen is not None:
                position = combo.findData(chosen)
                if position >= 0:
                    combo.setCurrentIndex(position)
            combo.currentIndexChanged.connect(
                lambda _index, key=name.strip().lower(), shown=name, widget=combo: self._pick_material(
                    key, widget, shown
                )
            )
            # The note and the pick take a line each: the cell is narrow, and
            # a row of both would cut the note short.
            name_box.addWidget(label)
            name_box.addWidget(combo)
            column.addLayout(name_box)
        return box

    def _pick_material(self, name: str, combo: QComboBox, display: str = "") -> None:
        """Remember the user's choice for one name, then plan the file again.

        The whole plan is rebuilt, so the row's action, the summary, the
        warning above the table and the delete question all follow the choice.
        The Bring in? ticks are carried across by position, because the plan is
        in file order.
        """
        material_id = combo.currentData()
        if material_id == FORGET:
            # The row goes back to a name to answer, and the next file asks
            # for it again.
            phone_import.forget_match(self._conn, name)
            self._saved_answers.pop(name, None)
            self._matches.pop(name, None)
            self._replan_rows()
            return
        if material_id == ADD_MATERIAL:
            # The key is lower case; the box is given the name as the file
            # writes it, which is what the user will read in the library.
            self._add_material_for(name, combo, display or name)
            return
        if material_id is None:
            self._matches.pop(name, None)
        else:
            self._matches[name] = int(material_id)
            # Remembered for the next file: the same unknown name comes back
            # with every export until the material is added.
            phone_import.remember_match(self._conn, name, int(material_id))
            # The answer is saved for the next file, so the row keeps a
            # saved-answer line for this pick too: it can be changed or
            # forgotten here, not only in the file that comes next.
            self._saved_answers[name] = int(material_id)
        self._replan_rows()

    def _add_material_for(self, name: str, combo: QComboBox, display: str) -> None:
        """Add the phone name to the library, then pick the new material.

        The window keeps the file and the plan, so the user does not have to
        close it, add the material elsewhere and choose the file again. A
        refused box changes nothing, and the row goes back to Leave it out.
        """
        dialog = AddMaterialDialog(
            MaterialsCache(self._conn), initial_name=display, parent=self
        )
        if not dialog.exec() or dialog.created_material is None:
            # The safe answer: the row stays out, as it was before.
            combo.blockSignals(True)
            combo.setCurrentIndex(0)
            combo.blockSignals(False)
            return
        self._matches[name] = dialog.created_material.id
        phone_import.remember_match(self._conn, name, dialog.created_material.id)
        # The answer is saved, so the row can say so when the new material
        # does not carry the phone's own name.
        self._saved_answers[name] = dialog.created_material.id
        # The material list in this library has a new entry, so the file is
        # read against it. The plan is made again, and the cell drops the list
        # once its last name is answered, so the row no longer looks missing.
        self.refresh_library()

    def _replan_rows(self) -> None:
        """Plan every file again after a choice, and keep the user's ticks."""
        if not self._exports:
            return
        wants = [row.include for row in self._rows]
        ticks = [row.replace for row in self._rows]
        self._plan_files()
        for index, row in enumerate(self._rows):
            if index < len(wants) and not wants[index]:
                row.include = False
        self._fill(self._rows)
        for index, row in enumerate(self._rows):
            if not (index < len(ticks) and ticks[index]):
                continue
            if row.action not in (phone_import.CONFLICT, phone_import.OLD):
                continue
            row.replace = True
            self._filling = True
            tick = self.table.item(index, 3)
            if tick is not None:
                tick.setCheckState(Qt.CheckState.Checked)
            self._filling = False
            self.table.item(index, 1).setText(row.action_text)
        self._refresh()
        self._show_warnings()

    def _on_item_changed(self, item: QTableWidgetItem) -> None:
        """Carry one row's tick into the plan, then re-read the table."""
        if self._filling or item.column() not in (3, 4):
            return
        index = item.row()
        if index < 0 or index >= len(self._rows):
            return
        row = self._rows[index]
        if item.column() == 4:
            # The whole recipe: no question, because nothing is written for it.
            row.include = item.checkState() == Qt.CheckState.Checked
            self.table.item(index, 1).setText(row.action_text)
            self.table.resizeRowsToContents()
            self._refresh()
            self._show_selected_changes()
            return
        if row.action not in (phone_import.CONFLICT, phone_import.OLD):
            return
        want = item.checkState() == Qt.CheckState.Checked
        if want and not self._confirm_replace(row):
            # The tick is the only way to overwrite work done here, so a
            # refused question leaves the safe answer: keep this program's
            # copy and write nothing for this recipe.
            self._filling = True
            item.setCheckState(Qt.CheckState.Unchecked)
            self._filling = False
            row.replace = False
            return
        row.replace = want
        self.table.item(index, 1).setText(row.action_text)
        # A tick decides whether the phone's rows are written, so the rows
        # under the table follow it at once.
        self._show_selected_changes()
        # The line is shorter after a tick, so the row can shrink again.
        self.table.resizeRowsToContents()
        self._refresh()

    def _confirm_replace(self, row: phone_import.PlannedRow) -> bool:
        """Show both notes before the phone's rows replace the copy here."""
        text = "Replace your copy with the phone's rows?"
        # Which rows move, before the press: the tick writes the phone's whole
        # list over the copy here, so the amounts must show first.
        rows_text = phone_import.rows_changed_text(self._conn, row)
        if rows_text:
            text += "\n\n" + rows_text
        if row.preview_text:
            text += "\n\n" + row.preview_text
        text += (
            "\n\nThe whole recipe is replaced. Edit -> Undo bulk change... can "
            "put your copy back."
        )
        answer = QMessageBox.question(
            self,
            "Import phone recipes",
            text,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return answer == QMessageBox.StandardButton.Yes

    def _select_first_repeat(self) -> None:
        """Choose the first recipe that still needs settling, and show it."""
        for index, row in enumerate(self._rows):
            if phone_import.duplicate_material(row) is not None:
                self._select_row(index)
                return

    def _select_row(self, index: int) -> bool:
        """Choose one row and show what it can settle. False when out of range."""
        if index < 0 or index >= len(self._rows):
            return False
        self.table.selectRow(index)
        item = self.table.item(index, 1)
        if item is not None:
            self.table.scrollToItem(item)
        self._show_selected_changes()
        return True

    def select_row_at(self, link: str) -> None:
        """Choose the row a warning's recipe name links to."""
        if not link.startswith(LINK_ROW):
            return
        try:
            index = int(link[len(LINK_ROW) :])
        except ValueError:
            return
        self._select_row(index)

    def _linked(self, text: str) -> str:
        """Turn each recipe name in a warning into a link to that row.

        The words stay as the core built them; only the name gains a link, so
        the sentence still reads the same and the name is the one thing that is
        clickable. The row number is good until the table is filled again, and
        every change that refills the table writes the warning again.
        """
        if not text:
            return ""
        html = escape(text).replace("\n", "<br>")
        for index, row in enumerate(self._rows):
            name = escape(row.new_name or row.recipe.name)
            quoted = f"&quot;{name}&quot;"
            if quoted in html:
                html = html.replace(
                    quoted,
                    f'<a href="{LINK_ROW}{index}" style="color:#8a5a00;">'
                    f"{quoted}</a>",
                )
        return html

    def settle_duplicate(self, mode: str) -> None:
        """Settle the selected recipe's first repeated material.

        The row keeps its action, so only the amounts, the rows preview, the
        total and the warning change; the table is not planned again, and the
        user's ticks stay exactly as they are.
        """
        selected = self.table.selectedItems()
        if not selected:
            return
        index = selected[0].row()
        if index < 0 or index >= len(self._rows):
            return
        row = self._rows[index]
        material_id = phone_import.duplicate_material(row)
        if material_id is None:
            return
        if not phone_import.merge_duplicate(row, material_id, mode):
            return
        self._merges[(str(row.recipe.phone_id), material_id)] = mode
        self._show_settled()

    def settle_total(self, mode: str) -> None:
        """Settle the selected recipe's percent total.

        The row keeps its action, so the amounts, the rows preview and the
        total change and the table is not planned again; the user's ticks stay
        exactly as they are.
        """
        selected = self.table.selectedItems()
        if not selected:
            return
        index = selected[0].row()
        if index < 0 or index >= len(self._rows):
            return
        row = self._rows[index]
        if mode == phone_import.TOTAL_HUNDRED:
            if not phone_import.scale_to_hundred(self._conn, row):
                return
        self._totals[str(row.recipe.phone_id)] = mode
        self._show_settled()

    def settle_all_repeats(self) -> None:
        """Add the amounts into one row for every repeat, in one press."""
        changed = False
        for row in self._rows:
            for material_id in phone_import.duplicate_materials(row):
                mode = phone_import.MERGE_SUM
                if phone_import.merge_duplicate(row, material_id, mode):
                    self._merges[(str(row.recipe.phone_id), material_id)] = mode
                    changed = True
        if changed:
            self._show_settled()

    def settle_all_totals(self) -> None:
        """Make every short total add up to 100, in one press."""
        changed = False
        for row in self._rows:
            recipe_id = str(row.recipe.phone_id)
            if recipe_id in self._totals:
                continue
            if phone_import.scale_to_hundred(self._conn, row):
                self._totals[recipe_id] = phone_import.TOTAL_HUNDRED
                changed = True
        if changed:
            self._show_settled()

    def _show_settled(self) -> None:
        """Put every row's line, the previews and the warnings in step."""
        for index, row in enumerate(self._rows):
            item = self.table.item(index, 1)
            if item is not None:
                item.setText(row.action_text)
        self.table.resizeRowsToContents()
        self._refresh()
        self._show_selected_changes()

    def _show_settle(self, index: Optional[int]) -> None:
        """Show the fixes the selected recipe can use, or hide them.

        A repeat and a short total can both sit in one recipe, so each gets
        its own line and its own pair of buttons.
        """
        row = None
        if index is not None and 0 <= index < len(self._rows):
            row = self._rows[index]
        repeat = self._show_repeat(row)
        total = self._show_total(row)
        self.settle_box.setVisible(repeat or total)

    def _short_total(
        self, row: phone_import.PlannedRow
    ) -> Optional[float]:
        """The base total of a recipe that is off 100 and not settled yet."""
        if str(row.recipe.phone_id) in self._totals:
            return None
        total = phone_import.base_total_percent(self._conn, row)
        if total is None or abs(total - 100.0) <= PERCENT_BALANCED_TOLERANCE:
            return None
        return total

    def _show_repeat(self, row: Optional[phone_import.PlannedRow]) -> bool:
        """Show the repeated-material fix when this row has a repeat."""
        material_id = (
            phone_import.duplicate_material(row) if row is not None else None
        )
        self.repeat_box.setVisible(material_id is not None)
        if material_id is None:
            self.settle_label.setText("")
            return False
        material = models.get_material(self._conn, material_id)
        name = material.name if material is not None else "this material"
        self.settle_label.setText(
            f"{name} is written twice. Add the amounts into one row, or keep "
            "the first row."
        )
        return True

    def _show_total(self, row: Optional[phone_import.PlannedRow]) -> bool:
        """Show the total fix when this row's base rows are off 100.

        A recipe whose total the user settled, by scaling it or by leaving it,
        is not offered again.
        """
        total = self._short_total(row) if row is not None else None
        self.total_box.setVisible(total is not None)
        if total is None:
            self.settle_total_label.setText("")
            return False
        self.settle_total_label.setText(
            f"The base rows add up to {total:g} %. Make them add up to 100, or "
            "leave them as they are."
        )
        return True

    def _show_selected_changes(self) -> None:
        """Put the selected row's carried changes and rows under the table."""
        selected = self.table.selectedItems()
        if not selected:
            self._set_pane_lines(
                "Choose a row above to see the name, cone, note, tags and batch "
                "size it would change."
                if self._rows
                else "",
                "",
            )
            self._fill_change_table([])
            self._show_settle(None)
            return
        index = selected[0].row()
        if index < 0 or index >= len(self._rows):
            self._set_pane_lines("", "")
            self._fill_change_table([])
            self._show_settle(None)
            return
        self._show_settle(index)
        row = self._rows[index]
        changes = phone_import.planned_changes(self._conn, row)
        text = row.preview_text
        if not text:
            text = "Nothing in this row's note, tags or batch size changes."
        # The rows and the weight the press would write. Empty for a recipe
        # that writes nothing, so a row already here is not shown as a change.
        # An update's table names each row that moves, so that row keeps only
        # what the table cannot say: the batch and the totals.
        self._set_pane_lines(
            text,
            phone_import.write_rows_text(self._conn, row, short=bool(changes)),
            # The change table names every field and row that moves, so the
            # sentence that would say the same again stays out while it shows.
            show_sentence=not changes,
        )
        self._fill_change_table(changes)
        # The pane may be taller than the window now. Use the room the screen
        # still gives before the form has to scroll.
        fit_dialog_with_visible_buttons(self)

    def _set_pane_lines(
        self, sentence: str, rows: str, show_sentence: bool = True
    ) -> None:
        """Set the two lines, and take out each one that has nothing to say.

        An empty label still holds a line's height, which would leave a band
        between the recipes table and the change table when only the table
        shows. Hiding it closes that band.
        """
        self.changes_label.setText(sentence)
        self.changes_label.setVisible(bool(sentence) and show_sentence)
        self.rows_label.setText(rows)
        self.rows_label.setVisible(bool(rows))

    def _fill_change_table(self, changes: list[tuple[str, str, str]]) -> None:
        """List every field and row the selected update would change."""
        self.change_table.setRowCount(0)
        for what, before, after in changes:
            line = self.change_table.rowCount()
            self.change_table.insertRow(line)
            for column, text in enumerate((what, before, after)):
                cell = QTableWidgetItem(text)
                cell.setToolTip(text)
                self.change_table.setItem(line, column, cell)
        if changes:
            self.change_table.resizeRowsToContents()
            # Tall enough for every line, up to the 150 px cap; past that the
            # table's own scroll bar takes over.
            header = self.change_table.horizontalHeader().height()
            lines = sum(
                self.change_table.rowHeight(index)
                for index in range(self.change_table.rowCount())
            )
            self.change_table.setFixedHeight(
                min(150, header + lines + 2 * self.change_table.frameWidth() + 2)
            )
        self.change_table.setVisible(bool(changes))

    def _keep_table_room(self) -> None:
        """Keep the recipes table tall enough to read its own rows.

        The total warning, its two fix buttons and the change table all take
        height in the same window. Without a floor, the recipes table shrinks
        to a sliver and its rows are cut off, so the table never goes below
        three rows.
        """
        standard = max(24, self.table.verticalHeader().defaultSectionSize())
        heights = [
            max(standard, self.table.rowHeight(index))
            for index in range(min(3, self.table.rowCount()))
        ]
        while len(heights) < 3:
            heights.append(standard)
        self.table.setMinimumHeight(
            self.table.horizontalHeader().height()
            + sum(heights)
            + 2 * self.table.frameWidth()
        )

    def _refresh(self) -> None:
        """Set the button and the summary line from what will really happen."""
        self._keep_table_room()
        # The warnings above the table follow every change: a tick or an
        # untick can decide that a recipe writes nothing, and a repeat must
        # not stay on screen for a recipe that no longer writes it.
        self._show_warnings()
        rows = self._rows
        # The two bulk fixes are offered only while a recipe needs one.
        self.merge_all_button.setEnabled(
            any(phone_import.duplicate_materials(row) for row in rows)
        )
        self.hundred_all_button.setEnabled(
            any(self._short_total(row) is not None for row in rows)
        )
        # The two bulk ticks do nothing with an empty table.
        self.tick_all_button.setEnabled(bool(rows))
        self.tick_none_button.setEnabled(bool(rows))
        # Only the recipes the user wants are counted: a left-out row asks
        # nothing of the user and blocks nothing.
        included = [row for row in rows if row.include]
        left_out = len(rows) - len(included)
        ready = sum(
            1
            for row in included
            if row.effective_action in (phone_import.ADD, phone_import.COPY, phone_import.UPDATE)
        )
        # Nothing to write is still worth pressing: the press records the phone
        # ids and removes the file, so a later changed export updates the
        # recipe instead of adding a copy. A file with a recipe that matched
        # nothing, or that would overwrite work done here, keeps its button off
        # until the user answers.
        settled = bool(included) and all(
            row.effective_action in (phone_import.SAME, phone_import.OLD)
            for row in included
        )
        conflicts = sum(
            1 for row in included if row.effective_action == phone_import.CONFLICT
        )
        older = sum(1 for row in included if row.effective_action == phone_import.OLD)
        self.import_button.setEnabled(bool(ready) or settled)
        # The same words for one file or several, so a summary made from the
        # rows alone never says "the file" over a table of two files.
        source = "the file" if len(self._exports) <= 1 else "the files"
        if not rows:
            self.summary_label.setText("This file holds no recipes.")
            return
        if not included:
            self.summary_label.setText(
                f"{len(rows)} recipe(s) in {source}, all left out by you. Tick "
                "Bring in? for the ones you want, and the files stay as they are."
            )
            return
        if ready:
            text = f"{len(rows)} recipe(s) in {source}. {ready} will be brought in."
        elif conflicts or older:
            text = (
                f"{len(rows)} recipe(s) in {source}. Nothing will be written for "
                f"{conflicts + older} of them: your copy changed here since the "
                "last import, or the phone's copy is older than yours. Tick the "
                "recipes to replace with the phone's rows."
            )
        else:
            target = "this file" if len(self._exports) <= 1 else "these files"
            ending = "remove it" if target == "this file" else "remove them"
            text = (
                f"{len(rows)} recipe(s) in {source}. Nothing to change. Press "
                f"Bring these in to record {target} and {ending}."
            )
        if left_out:
            text += f" {left_out} left out by you."
        self.summary_label.setText(text)

    # -- writing ------------------------------------------------------

    def do_import(self) -> None:
        """Bring in every loaded file, each with its own rows, in chosen order.

        The main window wraps the whole window in one undo point, so several
        files taken in here go back together. A file that fails says so and
        does not stop the ones after it; each file is its own transaction, so
        a failure leaves the files before it written and reported.
        """
        if not self._exports:
            return
        # A repeat that is not settled must not go in: the written recipe
        # keeps one of the two rows and drops the other without a word. Say
        # which recipe needs settling, and write nothing.
        refusal = phone_import.settle_refusal(self._conn, self._rows)
        if refusal:
            # Choose the recipe the sentence names first, so its two fixes are
            # on show when the message closes; there is nothing to hunt for.
            self._select_first_repeat()
            QMessageBox.information(self, "Import phone recipes", refusal)
            return
        messages: list[str] = []
        changed = False
        several = len(self._exports) > 1
        # The user's ticks follow their rows by position. A later file is
        # planned again after the files before it are written, so what a row
        # would do can change, but the file's own order cannot.
        wants: dict[int, list[tuple[bool, bool]]] = {}
        for file_index, row in zip(self._row_files, self._rows):
            wants.setdefault(file_index, []).append((row.include, row.replace))
        for index, export in enumerate(self._exports):
            # Two files can hold the same recipe. The first one writes it, so
            # the second must be planned against the library as it stands now:
            # planned at load time, it would add a copy of a recipe that is
            # already written.
            rows = phone_import.plan_import(self._conn, export, self._matches)
            for position, row in enumerate(rows):
                if position < len(wants.get(index, [])):
                    include, replace = wants[index][position]
                    row.include = include
                    row.replace = replace
            # A repeat settled in the window is settled in the rows the press
            # writes too, not only in the table that showed it.
            self._put_settles_into(rows)
            name = export.path.name if export.path is not None else "the file"
            try:
                summary = phone_import.apply_import(self._conn, export, rows)
            except Exception as exc:  # noqa: BLE001 - say why, change nothing
                QMessageBox.warning(
                    self,
                    "Import phone recipes",
                    f"Nothing was imported from {name}: {exc}",
                )
                continue
            changed = changed or summary.changed
            message = summary.message
            if several:
                message = f"{name}: {message}"
            if export.path is not None:
                if phone_import.may_delete_source(rows):
                    # Keep a copy before the original goes: the import can be
                    # wrong, and undo is not the only way back such a file.
                    copy = phone_import.keep_copy(self._conn, export.path)
                    # Linked to this import, so an undo can offer to remove it.
                    try:
                        phone_import.link_copy(self._conn, copy)
                    except sqlite3.Error as exc:
                        message += (
                            f" The file {export.path.name} was kept because its import "
                            f"record could not be updated ({exc})."
                        )
                    else:
                        if phone_import.delete_file(export.path):
                            message += (
                                f" The file {export.path.name} was removed, so an "
                                "old copy cannot come back."
                            )
                            if copy is not None:
                                message += (
                                    f" A copy is kept in {copy.parent.name}\\{copy.name}, "
                                    "in case the import was wrong."
                                )
                else:
                    reason = phone_import.kept_reason(rows)
                    if reason:
                        message += " " + reason
            messages.append(message)
        self.changed = changed
        self._fill_history()
        message = "\n\n".join(messages) if messages else "Nothing was imported."
        self.imported.emit(message)
        QMessageBox.information(self, "Import phone recipes", message)
        self.accept()

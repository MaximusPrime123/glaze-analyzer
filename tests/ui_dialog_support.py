"""
Shared plumbing for the window-driven dialog suites.

The line, triaxial and future blend-dialog suites all need the same things: the
house PASS/FAIL format, a recorder for QMessageBox, a subclass of the real
dialog whose blocking exec() still runs Qt's own event loop, and a sidebar
button lookup. Keep those here so the suites only contain their own fixtures
and assertions.

Import this after setting QT_QPA_PLATFORM (the suites do that at the top).
"""

from __future__ import annotations

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (
    QMessageBox as RealQMessageBox,
    QPushButton,
)


class Reporter:
    """The house check()/[PASS]/[FAIL]/summary format."""

    def __init__(self) -> None:
        self.passed: list[str] = []
        self.failures: list[str] = []

    def check(self, name: str, condition: bool, detail: str = "") -> bool:
        if condition:
            self.passed.append(name)
            print(f"[PASS] {name}")
            return True
        self.failures.append(name)
        print(f"[FAIL] {name}" + (f" -- {detail}" if detail else ""))
        return False

    def finish(self) -> int:
        print()
        print(f"{len(self.passed)} passed, {len(self.failures)} failed")
        for name in self.failures:
            print(f"  FAILED: {name}")
        return 0 if not self.failures else 1


class BoxRecorder:
    """Stands in for QMessageBox.question/information."""

    StandardButton = RealQMessageBox.StandardButton
    questions: list[tuple[str, str]] = []
    infos: list[tuple[str, str]] = []
    answers: list = []

    @classmethod
    def reset(cls, answers=None) -> None:
        cls.questions = []
        cls.infos = []
        cls.answers = list(answers or [])

    @classmethod
    def question(cls, _parent, title, text, *_args, **_kwargs):
        cls.questions.append((title, text))
        return cls.answers.pop(0) if cls.answers else cls.StandardButton.No

    @classmethod
    def information(cls, _parent, title, text, *_args, **_kwargs):
        cls.infos.append((title, text))
        return cls.StandardButton.Ok


class RecordedDialogMixin:
    """Mix in before a real QDialog to drive it from a test.

    The subclass must define its own `instances` list and `driver`, so each
    dialog family keeps an independent record of what was opened.
    """

    instances: list = []
    driver = None

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.saved_count = 0
        self.blendsSaved.connect(self._count_save)
        type(self).instances.append(self)

    def _count_save(self) -> None:
        self.saved_count += 1

    def exec(self) -> int:
        def drive() -> None:
            try:
                type(self).driver(self)
            finally:
                if self.isVisible():
                    self.reject()

        QTimer.singleShot(0, drive)
        return super().exec()


def table_state(table) -> dict:
    """Geometry and tooltip coverage of a preview table, for layout checks.

    The blend dialogs draw single-line rows that elide, so a layout check has
    to know that every row is one line tall, how many fit, and that each cell
    can still be read from its tooltip.
    """
    row_heights = [table.rowHeight(row) for row in range(table.rowCount())]
    # A column that holds a button instead of text has no item; count and
    # check only the cells that carry text.
    cells = [
        cell
        for cell in (
            table.item(row, column)
            for row in range(table.rowCount())
            for column in range(table.columnCount())
        )
        if cell is not None
    ]
    return {
        "points": table.rowCount(),
        "row_heights": sorted(set(row_heights)),
        "rows_fit": sum(row_heights) <= table.viewport().height(),
        "visible_rows": table.viewport().height() // max(min(row_heights, default=1), 1),
        "cells": len(cells),
        # Single-line rows can elide, so a cell whose tooltip isn't its text
        # would be hiding a value the user can't hover to read. Screens that
        # already carry a richer tooltip (a full caption) pass
        # "tooltips_present" instead.
        "tooltips": all(cell.toolTip() == cell.text() for cell in cells),
        # A cell with no text has nothing to reveal, so it needs no tooltip.
        "tooltips_present": all(not cell.text() or cell.toolTip() for cell in cells),
        "widths": [
            table.columnWidth(column) for column in range(table.columnCount())
        ],
        "scroll_max": table.verticalScrollBar().maximum(),
    }


def find_sidebar_button(window, text: str):
    return next(
        (
            candidate
            for candidate in window.findChildren(QPushButton)
            if candidate.text() == text
        ),
        None,
    )


def find_generate_button(dialog):
    return next(
        button
        for button in dialog.findChildren(QPushButton)
        if button.text().startswith("Generate")
    )


def run_dialog(button, dialog_cls, driver, answers=None):
    """Click the real sidebar button and return the dialog it opened."""
    BoxRecorder.reset(answers)
    dialog_cls.driver = driver
    before = len(dialog_cls.instances)
    button.click()
    if len(dialog_cls.instances) == before:
        return None
    return dialog_cls.instances[-1]

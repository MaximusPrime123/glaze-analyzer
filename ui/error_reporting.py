"""
The one place a failed UI write becomes a dialog.

Every save/delete handler keeps its own `except` clause -- only it knows which
errors it can sensibly handle (photo copies raise OSError, DB writes don't) --
and calls this instead of letting the error escape into the Qt event loop.

The title says what did not happen; the box body is the reason the exception
gave. `summary` is for the cases a title can't carry: which recipe, how much of
a batch was rolled back, what state the data is left in. If it would only
restate the title, leave it out.
"""

from __future__ import annotations

from PySide6.QtWidgets import QMessageBox, QWidget


def report_write_failure(
    parent: QWidget, title: str, exc: BaseException, *, summary: str | None = None
) -> None:
    reason = str(exc) or exc.__class__.__name__
    QMessageBox.critical(parent, title, f"{summary}\n\n{reason}" if summary else reason)

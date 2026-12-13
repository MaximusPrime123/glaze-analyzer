"""Keep a window inside the screen it opens on.

A laptop at 150% display scaling can have less room than a tall form asks
for. A window that opens at its natural size then hides its own buttons under
the screen edge, and the user cannot finish the task.

`ScreenFittingDialog` caps the size at the room the screen gives. If the form
still needs more height than that, the form goes inside a scroll area, so
every control stays reachable.
"""

from __future__ import annotations

from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QDialog, QFrame, QMainWindow, QScrollArea, QVBoxLayout, QWidget

MARGIN = 24
LEAST_WIDTH = 240
LEAST_HEIGHT = 240


def screen_room() -> tuple[int, int]:
    """The usable screen size, less a margin for the task bar and frame."""
    screen = QGuiApplication.primaryScreen()
    if screen is None:
        return 1000, 520
    room = screen.availableGeometry()
    return (
        max(room.width() - MARGIN, LEAST_WIDTH),
        max(room.height() - MARGIN, LEAST_HEIGHT),
    )


class ScreenFittingDialog(QDialog):
    """A dialog that never opens larger than the screen can show."""

    def showEvent(self, event) -> None:
        super().showEvent(event)
        fit_to_screen(self)


def fit_to_screen(dialog: QDialog) -> None:
    """Cap a dialog at the screen, and scroll the form when it is too tall."""
    room_width, room_height = screen_room()
    if not getattr(dialog, "_screen_fitted", False):
        dialog._screen_fitted = True
        if dialog.minimumSizeHint().height() > room_height:
            _wrap_in_scroll(dialog)
    width = min(dialog.width(), room_width)
    height = min(dialog.height(), room_height)
    if (width, height) != (dialog.width(), dialog.height()):
        dialog.resize(width, height)


def fit_window_to_screen(window: QMainWindow) -> None:
    """Cap a main window at the screen, and scroll its content when too tall.

    The tabs and the editor each keep a workable height, and together they
    ask for more than a 768-pixel screen gives. Left alone, the window keeps
    that height and its status bar sits under the task bar. Inside a scroll
    area the window can shrink, the content keeps its own height, and a bar
    reaches the rest, so the status bar stays on the screen.

    The title bar and the borders are not part of the size Qt reports, and
    they hang below the window's top edge. So they are measured and taken
    off the room as well: with only the content capped, the frame's bottom
    still landed under the task bar and cut the status bar.
    """
    room_width, room_height = screen_room()
    if not getattr(window, "_content_scrollable", False):
        window._content_scrollable = True
        if window.minimumSizeHint().height() > room_height:
            _scroll_central_widget(window)
    frame = window.frameGeometry()
    extra_width = max(0, frame.width() - window.width())
    extra_height = max(0, frame.height() - window.height())
    width = min(window.width(), room_width - extra_width)
    height = min(window.height(), room_height - extra_height)
    width = max(width, window.minimumWidth())
    height = max(height, window.minimumHeight())
    if (width, height) != (window.width(), window.height()):
        window.resize(width, height)


def _scroll_central_widget(window: QMainWindow) -> None:
    """Put the main window's content in a scroll area, so the window can shrink."""
    central = window.centralWidget()
    if central is None:
        return
    scroll = QScrollArea(window)
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.Shape.NoFrame)
    scroll.setWidget(central)
    window.setCentralWidget(scroll)


def _wrap_in_scroll(dialog: QDialog) -> None:
    """Move everything in the dialog into a scroll area, on the same layout.

    The dialog's own layout is kept and holds the scroll area, so no layout
    has to be re-parented. Moving a widget into the new layout re-parents it
    to the scroll content, which is what makes the dialog shrink.
    """
    layout = dialog.layout()
    if not isinstance(layout, QVBoxLayout):
        return
    content = QWidget(dialog)
    inner = QVBoxLayout(content)
    while layout.count():
        item = layout.takeAt(0)
        if item is None:
            break
        widget = item.widget()
        child = item.layout()
        if widget is not None:
            inner.addWidget(widget)
        elif child is not None:
            inner.addLayout(child)
        elif item.spacerItem() is not None:
            inner.addItem(item.spacerItem())
    scroll = QScrollArea(dialog)
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QScrollArea.Shape.NoFrame)
    scroll.setWidget(content)
    layout.addWidget(scroll)
    dialog.setMinimumSize(0, 0)

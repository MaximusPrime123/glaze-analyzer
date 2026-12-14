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
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFrame,
    QMainWindow,
    QScrollArea,
    QStyle,
    QVBoxLayout,
    QWidget,
)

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


def fit_dialog_with_visible_buttons(dialog: QDialog) -> None:
    """Scroll a dialog's form and keep its button row in view.

    A window can grow after it opens: the phone import window adds the two
    fix rows and the change table when a row is chosen. The grown form would
    push Bring these in and Close under the screen edge. The form goes in a
    scroll area, and the button row stays below it, outside the scroll, so
    the press is always in reach. The window also grows to the room the
    screen gives before the form scrolls, so the change table stays whole
    when there is room for it.
    """
    if not getattr(dialog, "_buttons_pinned", False):
        _pin_dialog_buttons(dialog)
    _grow_dialog_to_room(dialog)


def _pin_dialog_buttons(dialog: QDialog) -> None:
    """Put the form in a scroll area and leave the button row below it."""
    layout = dialog.layout()
    if not isinstance(layout, QVBoxLayout) or layout.count() < 2:
        return
    last = layout.itemAt(layout.count() - 1)
    buttons = last.widget() if last is not None else None
    if not isinstance(buttons, QDialogButtonBox):
        return
    count = layout.count()
    stretches = [layout.stretch(index) for index in range(count)]
    items = [layout.takeAt(0) for _ in range(count)]
    content = QWidget(dialog)
    inner = QVBoxLayout(content)
    inner.setContentsMargins(0, 0, 0, 0)
    inner.setSpacing(6)
    for index, item in enumerate(items[:-1]):
        if item is None:
            continue
        widget = item.widget()
        child = item.layout()
        if widget is not None:
            inner.addWidget(widget, stretches[index])
        elif child is not None:
            inner.addLayout(child, stretches[index])
    scroll = QScrollArea(dialog)
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.Shape.NoFrame)
    scroll.setWidget(content)
    layout.addWidget(scroll, 1)
    if items[-1] is not None:
        layout.addItem(items[-1])
    least_width = dialog.minimumWidth()
    dialog.setMinimumSize(0, 0)
    # The scroll bar takes a strip of width from the form. Give it back to the
    # smallest window, so a heading does not lose the last few pixels it needs.
    extent = dialog.style().pixelMetric(
        QStyle.PixelMetric.PM_ScrollBarExtent, None, dialog
    )
    # Never ask for more width than the room: on a screen narrower than the
    # form, the room wins, so the window does not hang off the edge.
    room_width, _room_height = screen_room()
    dialog.setMinimumWidth(min(least_width + extent, room_width))
    dialog._form_scroll = scroll
    dialog._buttons_pinned = True


def _grow_dialog_to_room(dialog: QDialog) -> None:
    """Grow the window to the room the screen gives, before its form scrolls.

    The frame hangs below the window's top edge, so its height is taken off
    the room as well; without that, the grown window's bottom would land under
    the task bar. Growth only: a window the user made smaller stays smaller.
    """
    if not dialog.isVisible():
        return
    scroll = getattr(dialog, "_form_scroll", None)
    if scroll is None or scroll.widget() is None:
        return
    frame = dialog.frameGeometry()
    spare = max(0, frame.height() - dialog.height())
    room_width, room_height = screen_room()
    # A scroll range means the form is cut. Take all the room the screen gives
    # before any of it has to scroll; a form that fits keeps its own height.
    if scroll.verticalScrollBar().maximum() > scroll.verticalScrollBar().minimum():
        height = room_height - spare
    else:
        height = min(dialog.height(), room_height - spare)
    width = min(dialog.width(), room_width)
    if (width, height) != (dialog.width(), dialog.height()):
        dialog.resize(width, height)


def fit_window_to_screen(window: QMainWindow) -> None:
    """Cap a main window at the screen, and scroll its content when too big.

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
        # A page wider than the screen cuts off as surely as a tall one, so
        # wrap for width too.
        hint = window.minimumSizeHint()
        if hint.height() > room_height or hint.width() > room_width:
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

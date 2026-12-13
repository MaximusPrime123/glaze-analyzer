"""In-app preview of a PDF the app has just written.

The bench sheet and the test report are PDF files, and once they have left
the app the only way to look at one is a separate viewer. This dialog shows
the pages before the user goes looking for the file.

A file with bookmarks -- the recipe book -- also gets an outline list beside
the pages, so a recipe can be reached without scrolling to it.

The PDF is loaded from bytes, not from the path: on Windows a loaded file
stays locked, and a preview must not stop the export from being replaced or
deleted.
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QModelIndex, QPointF, Qt
from PySide6.QtPdf import QPdfBookmarkModel, QPdfDocument
from PySide6.QtPdfWidgets import QPdfView
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)
from ui.screen_fit import ScreenFittingDialog


class PdfPreviewDialog(ScreenFittingDialog):
    """One scrollable PDF, fitted to the window, with its outline if it has one."""

    def __init__(self, pdf_bytes: bytes, title: str = "Print preview", parent=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(960, 760)
        self._document = QPdfDocument(self)
        self._buffer = QBuffer(self)
        self._buffer.setData(QByteArray(pdf_bytes))
        self._buffer.open(QIODevice.OpenModeFlag.ReadOnly)
        self._document.load(self._buffer)

        self.view = QPdfView(self)
        self.view.setDocument(self._document)
        self.view.setPageMode(QPdfView.PageMode.MultiPage)
        self.view.setZoomMode(QPdfView.ZoomMode.FitInView)

        self.outline_label = QLabel("Outline", self)
        self.outline = QListWidget(self)
        self.outline.setToolTip("Click an entry to jump to that page.")
        self.outline.itemClicked.connect(self._on_outline_clicked)
        self._bookmarks = QPdfBookmarkModel(self)
        self._bookmarks.setDocument(self._document)
        self._fill_outline()

        side = QVBoxLayout()
        side.setContentsMargins(0, 0, 0, 0)
        side.setSpacing(4)
        side.addWidget(self.outline_label)
        side.addWidget(self.outline, 1)
        self.sidebar = QWidget(self)
        self.sidebar.setLayout(side)
        self.sidebar.setFixedWidth(210)
        self.sidebar.setVisible(self.outline.count() > 0)

        pages = QHBoxLayout()
        pages.addWidget(self.sidebar)
        pages.addWidget(self.view, 1)

        self.page_label = QLabel(f"{self.page_count()} page(s)", self)
        close_button = QPushButton("Close", self)
        close_button.clicked.connect(self.close)

        footer = QHBoxLayout()
        footer.addWidget(self.page_label)
        footer.addStretch(1)
        footer.addWidget(close_button)

        layout = QVBoxLayout(self)
        layout.addLayout(pages, 1)
        layout.addLayout(footer)

    def page_count(self) -> int:
        return self._document.pageCount()

    def _fill_outline(self) -> None:
        """One row per bookmark. The app's own outlines are a flat list."""
        root = QModelIndex()
        for row in range(self._bookmarks.rowCount(root)):
            index = self._bookmarks.index(row, 0, root)
            title = self._bookmarks.data(index, QPdfBookmarkModel.Role.Title)
            item = QListWidgetItem(str(title or ""))
            item.setData(Qt.ItemDataRole.UserRole, self._bookmarks.data(index, QPdfBookmarkModel.Role.Page))
            self.outline.addItem(item)

    def _on_outline_clicked(self, item: QListWidgetItem) -> None:
        # The location is the top of the page, so the entry reads from its start.
        self.view.pageNavigator().jump(int(item.data(Qt.ItemDataRole.UserRole)), QPointF())


def show_preview(parent, path: str | Path, title: str = "Print preview"):
    """Open a preview of `path` beside `parent`; returns the dialog.

    The dialog is not modal: the user can keep looking at the file while the
    window it came from stays usable. The parent keeps a reference so Python
    does not collect the dialog on the way out of this function.
    """
    dialog = PdfPreviewDialog(Path(path).read_bytes(), title, parent)
    dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    keep = getattr(parent, "_pdf_previews", None)
    if keep is None:
        keep = []
        parent._pdf_previews = keep
    keep.append(dialog)
    dialog.destroyed.connect(lambda *_: keep.remove(dialog) if dialog in keep else None)
    dialog.show()
    return dialog

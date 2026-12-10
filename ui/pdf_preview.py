"""In-app preview of a PDF the app has just written.

The bench sheet and the test report are PDF files, and once they have left
the app the only way to look at one is a separate viewer. This dialog shows
the pages before the user goes looking for the file.

The PDF is loaded from bytes, not from the path: on Windows a loaded file
stays locked, and a preview must not stop the export from being replaced or
deleted.
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, Qt
from PySide6.QtPdf import QPdfDocument
from PySide6.QtPdfWidgets import QPdfView
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout


class PdfPreviewDialog(QDialog):
    """One scrollable PDF, fitted to the window."""

    def __init__(self, pdf_bytes: bytes, title: str = "Print preview", parent=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(900, 760)
        self._document = QPdfDocument(self)
        self._buffer = QBuffer(self)
        self._buffer.setData(QByteArray(pdf_bytes))
        self._buffer.open(QIODevice.OpenModeFlag.ReadOnly)
        self._document.load(self._buffer)

        self.view = QPdfView(self)
        self.view.setDocument(self._document)
        self.view.setPageMode(QPdfView.PageMode.MultiPage)
        self.view.setZoomMode(QPdfView.ZoomMode.FitInView)

        self.page_label = QLabel(f"{self.page_count()} page(s)", self)
        close_button = QPushButton("Close", self)
        close_button.clicked.connect(self.close)

        footer = QHBoxLayout()
        footer.addWidget(self.page_label)
        footer.addStretch(1)
        footer.addWidget(close_button)

        layout = QVBoxLayout(self)
        layout.addWidget(self.view, 1)
        layout.addLayout(footer)

    def page_count(self) -> int:
        return self._document.pageCount()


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

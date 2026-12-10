"""
PDF output for the HTML documents core.export builds.

The app already prints through a browser ("print to PDF" is one menu item
away), but a real File -> Export -> PDF should not make the user leave the
app. Qt ships a PDF writer, so the same self-contained HTML the bench sheet
uses can be rendered straight to a file with no new dependency.

QTextDocument's HTML support is a rich-text subset (no floats, limited
tables), which is why the documents in core/export.py are laid out with
tables and block elements rather than modern CSS. That subset is exactly what
prints reliably here.

The writer validates the result: Qt can report success while producing an
empty file (a printer that failed to open its output), and handing the user a
0-byte PDF that "saved" is worse than telling them it failed.
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QMarginsF, QSizeF
from PySide6.QtGui import QPageLayout, QPageSize, QTextDocument
from PySide6.QtPrintSupport import QPrinter

# Millimetre pairs for the paper sizes the app names.
A4_MM = (210.0, 297.0)
LETTER_MM = (215.9, 279.4)  # US Letter, 8.5 x 11 in


def html_to_pdf_available() -> bool:
    """True when this Qt build can write a PDF (it normally can)."""
    try:
        printer = QPrinter(QPrinter.PrinterMode.HighResolution)
        printer.setOutputFormat(QPrinter.OutputFormat.PdfFormat)
        return printer.isValid() or printer.outputFormat() == QPrinter.OutputFormat.PdfFormat
    except Exception:  # pragma: no cover - depends on the Qt build
        return False


def write_pdf(
    html_text: str,
    path: str | Path,
    page_size_mm: tuple[float, float] | None = None,
    margin_mm: float = 12.0,
) -> Path:
    """Render `html_text` to a PDF at `path`; returns the path.

    `page_size_mm` is (width, height) for a custom sheet -- a 4 x 3 inch
    bucket label, say -- and defaults to A4. Raises RuntimeError with a
    readable message when Qt's PDF writer is unavailable or the file comes
    out empty, so the caller can report a real failure instead of claiming a
    successful export.
    """
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)

    if not html_to_pdf_available():
        raise RuntimeError("This Qt build cannot write PDF files.")

    document = QTextDocument()
    document.setHtml(html_text)

    printer = QPrinter(QPrinter.PrinterMode.HighResolution)
    printer.setOutputFormat(QPrinter.OutputFormat.PdfFormat)
    printer.setOutputFileName(str(destination))
    if page_size_mm is not None:
        width_mm, height_mm = page_size_mm
        printer.setPageSize(
            QPageSize(QSizeF(width_mm, height_mm), QPageSize.Unit.Millimeter, "Custom", QPageSize.SizeMatchPolicy.ExactMatch)
        )
    else:
        printer.setPageSize(QPageSize(QPageSize.PageSizeId.A4))
    printer.setPageMargins(QMarginsF(margin_mm, margin_mm, margin_mm, margin_mm), QPageLayout.Unit.Millimeter)

    try:
        document.print_(printer)
    except Exception as exc:  # pragma: no cover - depends on the Qt build
        raise RuntimeError(f"Qt could not write the PDF: {exc}") from exc
    finally:
        # Flushes the output file on some Qt builds; dropping the reference
        # explicitly is what makes the check below reliable.
        del printer

    if not destination.exists() or destination.stat().st_size == 0:
        raise RuntimeError(
            "Qt reported no error but wrote an empty PDF. The file may be open "
            "in another program."
        )
    return destination

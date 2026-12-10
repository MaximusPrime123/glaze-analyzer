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

The PDF is written to a temporary file beside the destination and swapped in
only after Qt has finished and the file has content. A failed export then
leaves the earlier file as it was, instead of cutting it short or wiping it.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

from PySide6.QtCore import QMarginsF, QRectF, QSizeF, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QPageLayout,
    QPageSize,
    QPainter,
    QTextDocument,
    QTextTable,
)
from PySide6.QtPrintSupport import QPrinter

from core.pdf_outline import add_outline

# US Letter in millimetres: 8.5 x 11 in. Every page-sized PDF uses it.
LETTER_MM = (215.9, 279.4)

# Height of the footer band, in CSS pixels, kept off the bottom of each page.
FOOTER_PX = 18.0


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
    page_size_mm: tuple[float, float] = LETTER_MM,
    margin_mm: float = 12.0,
    landscape: bool = False,
    footer: str = "",
    title: str = "",
) -> Path:
    """Render `html_text` to a PDF at `path`; returns the path.

    `page_size_mm` is (width, height) for a custom sheet -- a 4 x 3 inch
    bucket label, say -- and defaults to US Letter. `footer` is drawn at the
    bottom right of every page as "<footer> · page n of N"; leave it empty
    for none (the bucket label has no room for one). The pages are painted by
    hand because QTextDocument::print_ cannot add a page number: it needs the
    total page count after the document is laid out, which only the manual
    loop below knows.

    Raises RuntimeError with a readable message when Qt's PDF writer is
    unavailable or the file comes out empty, so the caller can report a real
    failure instead of claiming a successful export.
    """
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)

    return write_pdf_pages(
        [html_text],
        destination,
        page_size_mm=page_size_mm,
        margin_mm=margin_mm,
        landscape=landscape,
        footers=[footer],
        title=title,
    )


def write_pdf_pages(
    documents: list[str],
    path: str | Path,
    page_size_mm: tuple[float, float] = LETTER_MM,
    margin_mm: float = 12.0,
    landscape: bool = False,
    footers: list[str] | None = None,
    title: str = "",
    bookmarks: list[tuple[str, int]] | None = None,
    warnings: list[str] | None = None,
) -> Path:
    """One PDF from several HTML documents, each starting on a new page.

    The recipe book uses this: the cover, the contents and every recipe's bench
    sheet are documents of their own. Page numbers run through the whole file
    ("page 3 of 12"),
    which is why the page count is taken after every document is laid out.
    `footers` gives one footer per document; a blank entry leaves that
    document's pages without one. `bookmarks` adds an outline entry per
    (title, page) pair, for the viewer's outline panel; pages are 1-based.
    A book with outline trouble still gets a usable file: the reason goes into
    `warnings` (when the caller passes a list) and the pages are kept.

    Qt writes a temporary file in the destination folder, and that file
    replaces `path` only when it holds a finished PDF. If anything fails, the
    temporary file is removed and `path` keeps whatever it held before.
    """
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    if not documents:
        raise ValueError("there is nothing to write")
    footer_list = list(footers or [""] * len(documents))
    if len(footer_list) != len(documents):
        raise ValueError("give one footer for each document, or none")

    if not html_to_pdf_available():
        raise RuntimeError("This Qt build cannot write PDF files.")

    printer = _configure_printer(page_size_mm, margin_mm, landscape)
    # The viewer's window title, and the PDF's own /Title and /Creator.
    printer.setDocName(title or destination.stem)
    printer.setCreator("Glaze Analyzer")

    scratch = _scratch_path(destination)
    try:
        try:
            printer.setOutputFileName(str(scratch))
            _paint_documents(documents, footer_list, printer)
        finally:
            # Flushes the output file on some Qt builds; dropping the reference
            # explicitly is what makes the check below reliable.
            del printer
    except Exception as exc:
        scratch.unlink(missing_ok=True)
        raise RuntimeError(f"Qt could not write the PDF: {exc}") from exc

    if not scratch.exists() or scratch.stat().st_size == 0:
        scratch.unlink(missing_ok=True)
        raise RuntimeError("Qt reported no error but wrote an empty PDF.")
    if bookmarks:
        _add_bookmarks(scratch, bookmarks, warnings)
    try:
        os.replace(scratch, destination)
    except OSError as exc:
        # Windows refuses the swap while another program holds the file open.
        scratch.unlink(missing_ok=True)
        raise RuntimeError(
            f"Could not replace {destination.name}; it may be open in another "
            f"program. ({exc})"
        ) from exc
    return destination


def document_page_counts(
    documents: list[str],
    page_size_mm: tuple[float, float] = LETTER_MM,
    margin_mm: float = 12.0,
    landscape: bool = False,
    footers: list[str] | None = None,
) -> list[int]:
    """How many pages each document takes, without writing a file.

    A contents page must print the page each recipe starts on, and that number
    is only known after the sheets are laid out. This measures them with the
    same page size, margins and footer band the writer uses, so the numbers
    agree with the pages it paints.
    """
    footer_list = list(footers or [""] * len(documents))
    if len(footer_list) != len(documents):
        raise ValueError("give one footer for each document, or none")
    printer = _configure_printer(page_size_mm, margin_mm, landscape)
    page_w, page_h = _text_area(printer)
    counts = [
        count
        for _document, count in _layout_documents(
            documents, any(footer_list), page_w, page_h
        )
    ]
    del printer
    return counts


def _configure_printer(
    page_size_mm: tuple[float, float],
    margin_mm: float,
    landscape: bool,
) -> QPrinter:
    """A PDF printer for this page and margin; nothing is written without a name."""
    printer = QPrinter(QPrinter.PrinterMode.HighResolution)
    printer.setOutputFormat(QPrinter.OutputFormat.PdfFormat)
    printer.setPageOrientation(
        QPageLayout.Orientation.Landscape if landscape else QPageLayout.Orientation.Portrait
    )
    width_mm, height_mm = page_size_mm
    printer.setPageSize(
        QPageSize(QSizeF(width_mm, height_mm), QPageSize.Unit.Millimeter, "Custom", QPageSize.SizeMatchPolicy.ExactMatch)
    )
    printer.setPageMargins(QMarginsF(margin_mm, margin_mm, margin_mm, margin_mm), QPageLayout.Unit.Millimeter)
    return printer


def _text_area(printer: QPrinter) -> tuple[float, float]:
    """The writable area in CSS pixels (96 dpi): the page minus its margins.

    The footer band is not taken off here; _layout_documents does that, because
    it knows whether any footer is drawn at all. This is the same area the
    painter reports as its viewport, so measuring and painting agree.
    """
    scale = printer.resolution() / 96.0
    rect = printer.pageLayout().paintRectPixels(printer.resolution())
    return rect.width() / scale, rect.height() / scale


def _layout_documents(
    documents: list[str],
    with_footer: bool,
    page_w: float,
    page_h: float,
) -> list[tuple[QTextDocument, int]]:
    """Lay each document out and count its pages, footer band excluded."""
    content_h = page_h - (FOOTER_PX if with_footer else 0.0)
    laid_out: list[tuple[QTextDocument, int]] = []
    for html_text in documents:
        document = QTextDocument()
        document.setHtml(html_text)
        document.setDocumentMargin(0)
        _repeat_table_headers(document)
        document.setPageSize(QSizeF(page_w, content_h))
        laid_out.append((document, max(1, document.pageCount())))
    return laid_out


def _add_bookmarks(
    scratch: Path,
    bookmarks: list[tuple[str, int]],
    warnings: list[str] | None,
) -> None:
    """Write the outline into `scratch`, or leave the PDF as Qt wrote it.

    A book without its outline is still a book: the pages, footers and
    contents are all there. So a failure here is recorded for the caller to
    warn about, not raised, and the file Qt wrote is put back.
    """
    original = scratch.read_bytes()
    try:
        patched = add_outline(original, bookmarks)
        scratch.write_bytes(patched)
    except (OSError, ValueError) as exc:
        if warnings is not None:
            warnings.append(str(exc) or type(exc).__name__)
        scratch.write_bytes(original)


def _scratch_path(destination: Path) -> Path:
    """An unused file name beside `destination`, on the same drive.

    The name is reserved here and closed again: Qt needs to open the file
    itself, and on Windows an open handle would block that. Keeping the file
    next to the destination makes the final `os.replace` a same-drive rename,
    which is atomic.
    """
    handle, name = tempfile.mkstemp(
        prefix=f".{destination.stem}.{os.getpid()}.",
        suffix=".part",
        dir=str(destination.parent),
    )
    os.close(handle)
    return Path(name)


def _paint_documents(
    documents: list[str], footers: list[str], printer: QPrinter
) -> None:
    """Lay each document out at 96 dpi and paint its pages onto the printer.

    Laying out in CSS pixels keeps the HTML's point sizes and the document
    defaults agreeing; the painter is then scaled to the printer's real
    resolution. Every document starts on a new page, and the footer knows the
    total count because every document is laid out before anything is drawn.
    """
    painter = QPainter(printer)
    if not painter.isActive():
        raise RuntimeError("Qt could not start painting the PDF.")
    scale = printer.resolution() / 96.0
    viewport = painter.viewport()
    page_w, page_h = _text_area(printer)
    content_h = page_h - (FOOTER_PX if any(footers) else 0.0)
    try:
        laid_out = _layout_documents(documents, any(footers), page_w, page_h)
        total = sum(count for _document, count in laid_out)
        number = 0
        for (document, count), footer in zip(laid_out, footers):
            for index in range(count):
                number += 1
                if number > 1:
                    printer.newPage()
                painter.save()
                painter.scale(scale, scale)
                # The step must equal the document's own page height, or every
                # page drifts by the footer band and the slices overlap.
                painter.translate(0, -index * content_h)
                painter.setClipRect(QRectF(0, index * content_h, page_w, content_h))
                document.drawContents(
                    painter, QRectF(0, index * content_h, page_w, content_h)
                )
                painter.restore()
                if footer:
                    _draw_footer(painter, viewport, footer, number, total, scale)
    finally:
        # Ends the painter even when a document fails, so the output file is
        # closed and the caller can delete it.
        painter.end()


def _repeat_table_headers(document: QTextDocument) -> None:
    """Run each table's first row again at the top of every page it spans.

    Qt's HTML importer reads <thead> but does not turn it into a header row,
    so a long table loses its column labels on page 2. Setting the table's
    header row count makes the layout repeat the first row itself.

    Only tables with more than one column and more than one row are touched.
    A one-column table is the tile photo, whose first row is the picture: if
    that table ever split, repeating it would print the photo twice.
    """
    frames = [document.rootFrame()]
    while frames:
        frame = frames.pop()
        for child in frame.childFrames():
            if isinstance(child, QTextTable):
                table_format = child.format()
                if (
                    child.rows() > 1
                    and child.columns() > 1
                    and table_format.headerRowCount() != 1
                ):
                    table_format.setHeaderRowCount(1)
                    child.setFormat(table_format)
            else:
                frames.append(child)


def _draw_footer(
    painter: QPainter,
    viewport,
    footer: str,
    number: int,
    total: int,
    scale: float,
) -> None:
    """One line at the bottom right: the name and "page n of N".

    Device pixels, no scale: a QFont point size already resolves against the
    printer's 1200 dpi, so scaling it again would double it.
    """
    painter.save()
    font = QFont("Segoe UI")
    font.setPointSizeF(8.0)
    painter.setFont(font)
    painter.setPen(QColor("#555555"))
    band = FOOTER_PX * scale
    painter.drawText(
        QRectF(0, viewport.height() - band, viewport.width(), band - 2 * scale),
        Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
        f"{footer}  \u00b7  page {number} of {total}",
    )
    painter.restore()

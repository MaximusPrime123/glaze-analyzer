"""Render USER_GUIDE.md to a printable A4 PDF with Qt's Markdown reader.

Usage:
    python tools/make_user_guide_pdf.py [output.pdf]

The output defaults to USER_GUIDE.pdf, next to USER_GUIDE.md. No extra
dependency is needed: the app already uses PySide6.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", "C:/Windows/Fonts")

from PySide6.QtCore import QRectF, QSizeF, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QPageSize,
    QPainter,
    QPdfWriter,
    QTextBlockFormat,
    QTextCharFormat,
    QTextCursor,
    QTextDocument,
)
from PySide6.QtWidgets import QApplication

ROOT = Path(__file__).resolve().parent.parent
SOURCE = ROOT / "USER_GUIDE.md"
TARGET = ROOT / "USER_GUIDE.pdf"
TITLE = "Ceramic Glaze Analyzer - User Guide"

DPI = 240
FONT = "Segoe UI"
BODY_POINT = 10
FOOTER_POINT = 8
HEADING_POINT = {1: 22, 2: 15}
PARAGRAPH_POINT = 5  # space above and below a paragraph, in points
FOOT_OF_PAGE = 0.75  # a Part heading may not start below this line of a page
FORCED_SECTION_BREAKS = {"32. Library archive"}  # section headings that start a page
SHORT_PAGE = 0.5  # a page less full than this needs no page break before it
MARGINS_MM = (18, 15, 18, 18)  # left, top, right, bottom


def px(mm: float) -> float:
    return mm / 25.4 * DPI


def style_blocks(doc: QTextDocument, part_breaks: set[int]) -> None:
    """Set heading sizes, tighten paragraphs, and break before chosen Parts."""
    block = doc.begin()
    in_contents = False
    while block.isValid():
        level = block.blockFormat().headingLevel()
        cursor = QTextCursor(block)
        if level == 2:
            in_contents = block.text().strip() == "Contents"
        elif level == 1:
            in_contents = False
        if level:
            cursor.movePosition(QTextCursor.MoveOperation.StartOfBlock)
            cursor.movePosition(
                QTextCursor.MoveOperation.EndOfBlock, QTextCursor.MoveMode.KeepAnchor
            )
            char_format = QTextCharFormat()
            char_format.setFontFamilies([FONT])
            char_format.setFontPointSize(HEADING_POINT.get(level, BODY_POINT))
            char_format.setFontWeight(QFont.Weight.Bold)
            cursor.mergeCharFormat(char_format)
        block_format = QTextBlockFormat(block.blockFormat())
        if (level == 1 and block.blockNumber() in part_breaks) or (
            level == 2 and block.text().strip() in FORCED_SECTION_BREAKS
        ):
            block_format.setPageBreakPolicy(
                QTextBlockFormat.PageBreakFlag.PageBreak_AlwaysBefore
            )
            cursor.setBlockFormat(block_format)
        elif not level:
            # Contents entries sit in one tight column, so their numbers line up.
            margin = 0 if in_contents and block.text()[:1].isdigit() else PARAGRAPH_POINT
            block_format.setTopMargin(margin)
            block_format.setBottomMargin(margin)
            cursor.setBlockFormat(block_format)
        block = block.next()


def build_document(
    writer: QPdfWriter, text: str, page: QSizeF, part_breaks: set[int]
) -> QTextDocument:
    doc = QTextDocument()
    # Lay the text out at the writer's dpi, not the 96 dpi a document uses
    # by default, or every glyph comes out the wrong size.
    doc.documentLayout().setPaintDevice(writer)
    doc.setDefaultFont(QFont(FONT, BODY_POINT))
    doc.setMarkdown(text, QTextDocument.MarkdownFeature.MarkdownDialectGitHub)
    style_blocks(doc, part_breaks)
    doc.setDocumentMargin(0)
    doc.setPageSize(page)
    doc.documentLayout().documentSize()  # finish the layout
    return doc


def part_positions(doc: QTextDocument, height: float) -> list[tuple[int, float, float]]:
    """For each Part: its block number, how far down its page it starts, and
    how much of that page is used before it (both as a fraction of a page)."""
    layout = doc.documentLayout()
    rows = []
    block = doc.begin()
    while block.isValid():
        if block.blockFormat().headingLevel() == 1 and block.blockNumber():
            start = layout.blockBoundingRect(block).top()
            previous = block.previous()
            while previous.isValid() and not previous.text().strip():
                previous = previous.previous()
            rect = layout.blockBoundingRect(previous)
            page_top = (rect.top() // height) * height
            rows.append(
                (
                    block.blockNumber(),
                    (start % height) / height,
                    (rect.bottom() - page_top) / height,
                )
            )
        block = block.next()
    return rows


def choose_breaks(writer: QPdfWriter, text: str, page: QSizeF, height: float) -> QTextDocument:
    """Put a Part on a fresh page when it would start at the foot of a page.

    A break is only added where the page before it is well filled, so no page
    is left with a line or two on it. A break moves every later Part down, so
    the layout is measured again until no Part needs one.
    """
    breaks: set[int] = set()
    while True:
        doc = build_document(writer, text, page, breaks)
        wanted = {
            number
            for number, start, filled in part_positions(doc, height)
            if number not in breaks and start > FOOT_OF_PAGE and filled >= SHORT_PAGE
        }
        if not wanted:
            return doc
        # One at a time: a break moves every later Part, so measure again.
        breaks.add(min(wanted))


def draw_footer(painter: QPainter, width: float, height: float, page: int, pages: int) -> None:
    painter.setFont(QFont(FONT, FOOTER_POINT))
    painter.setPen(QColor("#666666"))
    rect = QRectF(0, height + px(4), width, px(6))
    painter.drawText(rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop, TITLE)
    painter.drawText(
        rect,
        Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignTop,
        f"Page {page} of {pages}",
    )


def make_pdf(source: Path, target: Path) -> int:
    """Write the PDF. Return the number of pages."""
    QApplication.instance() or QApplication(sys.argv[:1])

    writer = QPdfWriter(str(target))
    writer.setPageSize(QPageSize(QPageSize.PageSizeId.A4))
    writer.setResolution(DPI)
    writer.setTitle(TITLE)
    writer.setCreator("tools/make_user_guide_pdf.py")

    left, top, right, bottom = (px(size) for size in MARGINS_MM)
    width = writer.width() - left - right
    height = writer.height() - top - bottom
    page = QSizeF(width, height)

    doc = choose_breaks(writer, source.read_text(encoding="utf-8"), page, height)
    pages = doc.pageCount()
    painter = QPainter(writer)
    try:
        painter.translate(left, top)
        for number in range(pages):
            if number:
                writer.newPage()
            painter.save()
            painter.translate(0, -number * height)
            painter.setClipRect(QRectF(0, number * height, width, height))
            doc.drawContents(painter)
            painter.restore()
            draw_footer(painter, width, height, number + 1, pages)
    finally:
        painter.end()

    return pages


def main(argv: list[str]) -> int:
    target = Path(argv[1]) if len(argv) > 1 else TARGET
    print(f"Wrote {target} ({make_pdf(SOURCE, target)} pages)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))

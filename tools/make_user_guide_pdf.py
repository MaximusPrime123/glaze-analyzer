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
MARGINS_MM = (18, 15, 18, 18)  # left, top, right, bottom


def px(mm: float) -> float:
    return mm / 25.4 * DPI


def style_headings(doc: QTextDocument) -> None:
    """Set heading sizes, and start each Part on a new page."""
    block = doc.begin()
    while block.isValid():
        level = block.blockFormat().headingLevel()
        if level:
            cursor = QTextCursor(block)
            cursor.movePosition(QTextCursor.MoveOperation.StartOfBlock)
            cursor.movePosition(
                QTextCursor.MoveOperation.EndOfBlock, QTextCursor.MoveMode.KeepAnchor
            )
            char_format = QTextCharFormat()
            char_format.setFontFamilies([FONT])
            char_format.setFontPointSize(HEADING_POINT.get(level, BODY_POINT))
            char_format.setFontWeight(QFont.Weight.Bold)
            cursor.mergeCharFormat(char_format)
            if level == 1 and block.blockNumber():
                block_format = QTextBlockFormat(block.blockFormat())
                block_format.setPageBreakPolicy(
                    QTextBlockFormat.PageBreakFlag.PageBreak_AlwaysBefore
                )
                cursor.setBlockFormat(block_format)
        block = block.next()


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

    doc = QTextDocument()
    # Lay the text out at the writer's dpi, not the 96 dpi a document uses
    # by default, or every glyph comes out the wrong size.
    doc.documentLayout().setPaintDevice(writer)
    doc.setDefaultFont(QFont(FONT, BODY_POINT))
    doc.setMarkdown(
        source.read_text(encoding="utf-8"),
        QTextDocument.MarkdownFeature.MarkdownDialectGitHub,
    )
    style_headings(doc)
    doc.setDocumentMargin(0)
    doc.setPageSize(QSizeF(width, height))
    pages = doc.pageCount()

    painter = QPainter(writer)
    try:
        painter.translate(left, top)
        for page in range(pages):
            if page:
                writer.newPage()
            painter.save()
            painter.translate(0, -page * height)
            painter.setClipRect(QRectF(0, page * height, width, height))
            doc.drawContents(painter)
            painter.restore()
            draw_footer(painter, width, height, page + 1, pages)
    finally:
        painter.end()

    return pages


def main(argv: list[str]) -> int:
    target = Path(argv[1]) if len(argv) > 1 else TARGET
    print(f"Wrote {target} ({make_pdf(SOURCE, target)} pages)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))

"""Render USER_GUIDE.md to a printable A4 PDF with Qt's Markdown reader.

Usage:
    python tools/make_user_guide_pdf.py [output.pdf]

The default output is USER_GUIDE.pdf next to USER_GUIDE.md. No extra
dependency is needed: PySide6 is already required by the app.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", "C:/Windows/Fonts")

from PySide6.QtCore import QMarginsF, QRectF, QSizeF, Qt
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
DEFAULT_TARGET = ROOT / "USER_GUIDE.pdf"

DPI = 240
BODY_FONT = "Segoe UI"
BODY_POINT = 10
HEADING_POINT = {1: 22, 2: 15, 3: 12}
MARGIN_MM = {"left": 18, "top": 15, "right": 18, "bottom": 18}


def mm_to_px(mm: float) -> float:
    return mm / 25.4 * DPI


def style_headings(doc: QTextDocument) -> None:
    """Set readable heading sizes and start each Part on a new page."""
    block = doc.begin()
    seen_text = False
    while block.isValid():
        level = block.blockFormat().headingLevel()
        if level:
            char_format = QTextCharFormat()
            char_format.setFontFamilies([BODY_FONT])
            char_format.setFontPointSize(HEADING_POINT.get(level, 11))
            char_format.setFontWeight(QFont.Weight.Bold)
            cursor = QTextCursor(block)
            cursor.movePosition(QTextCursor.MoveOperation.StartOfBlock)
            cursor.movePosition(
                QTextCursor.MoveOperation.EndOfBlock, QTextCursor.MoveMode.KeepAnchor
            )
            cursor.mergeCharFormat(char_format)
            if level == 1 and seen_text:
                block_format = QTextBlockFormat(block.blockFormat())
                block_format.setPageBreakPolicy(
                    QTextBlockFormat.PageBreakFlag.PageBreak_AlwaysBefore
                )
                cursor.setBlockFormat(block_format)
        if block.text().strip():
            seen_text = True
        block = block.next()


def draw_footer(painter: QPainter, page_w: float, page_h: float, number: int, total: int) -> None:
    font = QFont(BODY_FONT)
    font.setPixelSize(int(8 * DPI / 72))
    painter.setFont(font)
    painter.setPen(QColor("#666666"))
    metrics = painter.fontMetrics()
    top = page_h + mm_to_px(4)
    height = float(metrics.height())
    painter.drawText(
        QRectF(0, top, page_w / 2, height),
        int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop),
        "Ceramic Glaze Analyzer - User Guide",
    )
    painter.drawText(
        QRectF(page_w / 2, top, page_w / 2, height),
        int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignTop),
        f"Page {number} of {total}",
    )


def make_pdf(source: Path, target: Path) -> int:
    """Write the PDF and return the number of pages."""
    app = QApplication.instance() or QApplication(sys.argv[:1])

    writer = QPdfWriter(str(target))
    writer.setPageSize(QPageSize(QPageSize.PageSizeId.A4))
    writer.setResolution(DPI)
    writer.setTitle("Ceramic Glaze Analyzer - User Guide")
    writer.setCreator("tools/make_user_guide_pdf.py")

    left = mm_to_px(MARGIN_MM["left"])
    top = mm_to_px(MARGIN_MM["top"])
    page_w = writer.width() - left - mm_to_px(MARGIN_MM["right"])
    page_h = writer.height() - top - mm_to_px(MARGIN_MM["bottom"])

    total = 0
    painter = QPainter(writer)
    try:
        doc = QTextDocument()
        # Without this the document lays out its fonts at 96 dpi, not the
        # writer's resolution, and the text comes out the wrong size.
        doc.documentLayout().setPaintDevice(painter.device())
        doc.setDefaultFont(QFont(BODY_FONT, BODY_POINT))
        doc.setMarkdown(
            source.read_text(encoding="utf-8"),
            QTextDocument.MarkdownFeature.MarkdownDialectGitHub,
        )
        style_headings(doc)
        doc.setDocumentMargin(0)
        doc.setPageSize(QSizeF(page_w, page_h))

        total = doc.pageCount()
        painter.translate(left, top)
        for page in range(total):
            if page:
                writer.newPage()
            painter.save()
            painter.translate(0, -page * page_h)
            painter.setClipRect(QRectF(0, page * page_h, page_w, page_h))
            doc.drawContents(painter)
            painter.restore()
            draw_footer(painter, page_w, page_h, page + 1, total)
    finally:
        painter.end()

    del app
    return total


def main(argv: list[str]) -> int:
    target = Path(argv[1]) if len(argv) > 1 else DEFAULT_TARGET
    pages = make_pdf(SOURCE, target)
    print(f"Wrote {target} ({pages} pages)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))

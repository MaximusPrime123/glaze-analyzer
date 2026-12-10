"""
A shareable recipe card image.

One recipe, laid out as a picture: the result photo (when there is one), the
name, cone, batch, the weigh-out rows and the notes. Built with QPainter so
there is no new dependency and no browser involved -- the PNG can be posted,
texted or dropped into a handout.

The card is deliberately a fixed-width image rather than a widget: the caller
asks for a size, gets a QPixmap, and saves it wherever the user points. Every
user-typed string is drawn as plain text (never HTML), and long names, long
notes and a missing photo are handled instead of being allowed to overflow.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Iterable, Optional

from PySide6.QtCore import QRectF, QSize, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)

from core.export import PERCENT, amount_text, base_grams, total_grams
from core.layering import LAYER_ORDER_LABELS, layer_chemistry_text, layer_coats_text

CARD_BG = QColor("#f6f1e8")
CARD_INK = QColor("#24211d")
CARD_MUTED = QColor("#6f675d")
CARD_ACCENT = QColor("#7a5c3e")
CARD_RULE = QColor("#d8cdbb")
CARD_PHOTO_BG = QColor("#e7ddcd")

MARGIN = 64
PHOTO_RADIUS = 20


def _font(size: int, weight: QFont.Weight = QFont.Weight.Normal) -> QFont:
    font = QFont("Segoe UI")
    font.setPixelSize(max(int(size), 8))
    font.setWeight(weight)
    return font


def _wrap_lines(
    text: str,
    metrics: QFontMetrics,
    max_width: int,
    max_lines: int,
) -> list[str]:
    """Wrap `text` to `max_width`, with an ellipsis when it runs past the box.

    Long words are left whole (an ingredient name should not be chopped in the
    middle); a single word wider than the box is elided by Qt at draw time.
    """
    text = " ".join(str(text or "").split())
    if not text:
        return []
    words = text.split(" ")
    lines: list[str] = []
    current = ""
    index = 0
    while index < len(words):
        word = words[index]
        trial = f"{current} {word}".strip()
        if not current or metrics.horizontalAdvance(trial) <= max_width:
            current = trial
            index += 1
            continue
        lines.append(current)
        current = ""
        if len(lines) >= max_lines:
            break
    if current and len(lines) < max_lines:
        lines.append(current)
    if index < len(words):
        remaining = " ".join(words[index:])
        if lines and len(lines) >= max_lines:
            tail = f"{lines[-1]} {remaining}".strip()
            lines[-1] = metrics.elidedText(tail, Qt.TextElideMode.ElideRight, max_width)
        elif len(lines) < max_lines:
            lines.append(metrics.elidedText(remaining, Qt.TextElideMode.ElideRight, max_width))
    return lines[:max_lines]


def _draw_cover_pixmap(painter: QPainter, rect: QRectF, pixmap: QPixmap) -> None:
    """Fill `rect` with `pixmap`, cropping the overflow and rounding the corners."""
    path = QPainterPath()
    path.addRoundedRect(rect, PHOTO_RADIUS, PHOTO_RADIUS)
    painter.save()
    painter.setClipPath(path)
    scaled = pixmap.scaled(
        QSize(int(rect.width()), int(rect.height())),
        Qt.AspectRatioMode.KeepAspectRatioByExpanding,
        Qt.TransformationMode.SmoothTransformation,
    )
    x = rect.left() + (rect.width() - scaled.width()) / 2
    y = rect.top() + (rect.height() - scaled.height()) / 2
    painter.drawPixmap(int(x), int(y), scaled)
    painter.restore()


def _draw_placeholder(painter: QPainter, rect: QRectF, message: str) -> None:
    path = QPainterPath()
    path.addRoundedRect(rect, PHOTO_RADIUS, PHOTO_RADIUS)
    painter.save()
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(CARD_PHOTO_BG)
    painter.drawPath(path)
    painter.setPen(QPen(CARD_RULE, 2, Qt.PenStyle.DashLine))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawRoundedRect(rect.adjusted(1, 1, -1, -1), PHOTO_RADIUS, PHOTO_RADIUS)
    painter.setPen(CARD_MUTED)
    painter.setFont(_font(26, QFont.Weight.DemiBold))
    painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, message)
    painter.restore()


def _load_photo(photo_path: Optional[str]) -> Optional[QPixmap]:
    if not photo_path:
        return None
    try:
        could_be_file = Path(str(photo_path)).is_file()
    except (OSError, ValueError):
        return None
    if not could_be_file:
        return None
    pixmap = QPixmap(str(photo_path))
    return pixmap if not pixmap.isNull() else None


def _weigh_label(row) -> str:
    return f"{float(row.weight_g):,.0f} g"


def render_recipe_card(
    recipe,
    rows: Iterable,
    photo_path: Optional[str] = None,
    width: int = 1000,
    layer=None,
) -> QPixmap:
    """Draw one recipe card and return it as a QPixmap.

    `rows` are `core.export.BenchSheetRow` objects, already scaled to the
    recipe's batch. A missing, unreadable or broken photo path falls back to a
    labelled placeholder, so the card is never blank.

    `layer` is an optional core.layering.LayeredChemistry for the newest fired
    layered tile. It adds a block with both glazes, the coats, the order and the
    combined chemistry.
    """
    rows = list(rows or [])
    width = max(int(width), 480)
    margin = MARGIN if width >= 700 else 36

    photo_h = int(width * 0.44)
    table_h = 48 + max(len(rows), 1) * 36
    layer_h = 150 if layer is not None else 0
    notes_h = 150
    height = max(
        1400,
        int(margin * 2 + photo_h + 60 + 170 + 30 + table_h + 30 + layer_h + notes_h + 70),
    )

    pixmap = QPixmap(width, height)
    pixmap.fill(CARD_BG)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)

    content_w = width - margin * 2
    y = float(margin)

    # -- photo ------------------------------------------------------------
    photo_rect = QRectF(margin, y, content_w, photo_h)
    photo = _load_photo(photo_path)
    if photo is None:
        _draw_placeholder(painter, photo_rect, "No photo yet")
    else:
        _draw_cover_pixmap(painter, photo_rect, photo)
    y += photo_h + 44

    # -- name -------------------------------------------------------------
    name = str(getattr(recipe, "name", "") or "Untitled recipe").strip()
    name_font = _font(max(int(width * 0.040), 24), QFont.Weight.Bold)
    painter.setFont(name_font)
    name_metrics = QFontMetrics(name_font)
    name_lines = _wrap_lines(name, name_metrics, content_w, 2)
    line_h = name_metrics.height() + 4
    for line in name_lines:
        painter.setPen(CARD_INK)
        painter.drawText(
            QRectF(margin, y, content_w, line_h),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            name_metrics.elidedText(line, Qt.TextElideMode.ElideRight, content_w),
        )
        y += line_h
    y += 18

    # -- cone / batch / totals -------------------------------------------
    batch = getattr(recipe, "batch_weight", None)
    batch_unit = str(getattr(recipe, "batch_weight_unit", "g") or "g")
    if getattr(recipe, "amount_unit", PERCENT) == "grams":
        batch_text = f"{base_grams(rows):g} g (saved in grams)"
    elif batch:
        batch_text = f"{float(batch):g} {batch_unit}"
    else:
        batch_text = "not set"
    cone = str(getattr(recipe, "target_cone", "") or "").strip() or "not set"

    stat_w = content_w / 3
    stats = [
        ("CONE", cone),
        ("BATCH", batch_text),
        ("BASE / TOTAL", f"{base_grams(rows):,.0f} / {total_grams(rows):,.0f} g"),
    ]
    for index, (label, value) in enumerate(stats):
        x = margin + index * stat_w
        painter.setFont(_font(14, QFont.Weight.DemiBold))
        painter.setPen(CARD_ACCENT)
        painter.drawText(
            QRectF(x, y, stat_w - 8, 20),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            label,
        )
        value_font = _font(20, QFont.Weight.DemiBold)
        painter.setFont(value_font)
        value_metrics = QFontMetrics(value_font)
        painter.setPen(CARD_INK)
        painter.drawText(
            QRectF(x, y + 22, stat_w - 10, 28),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            value_metrics.elidedText(str(value), Qt.TextElideMode.ElideRight, int(stat_w - 10)),
        )
    y += 70

    # -- ingredients ------------------------------------------------------
    painter.setPen(QPen(CARD_RULE, 1))
    painter.drawLine(int(margin), int(y), int(width - margin), int(y))
    y += 14

    amount_right = margin + content_w * 0.70
    weigh_right = width - margin
    name_width = int(amount_right - margin - 24)

    painter.setFont(_font(13, QFont.Weight.DemiBold))
    painter.setPen(CARD_MUTED)
    painter.drawText(
        QRectF(margin, y, name_width, 22),
        Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
        "MATERIAL",
    )
    painter.drawText(
        QRectF(amount_right - 90, y, 90, 22),
        Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
        "AMOUNT",
    )
    painter.drawText(
        QRectF(weigh_right - 110, y, 110, 22),
        Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
        "WEIGH",
    )
    y += 26

    material_font = _font(19)
    material_metrics = QFontMetrics(material_font)
    amount_font = _font(19, QFont.Weight.DemiBold)
    row_h = 36
    if rows:
        for row in rows:
            painter.setFont(material_font)
            painter.setPen(CARD_ACCENT if getattr(row, "is_addition", False) else CARD_INK)
            prefix = "+ " if getattr(row, "is_addition", False) else ""
            label = f"{prefix}{getattr(row, 'material_name', 'Material')}"
            painter.drawText(
                QRectF(margin, y, name_width, row_h),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                material_metrics.elidedText(label, Qt.TextElideMode.ElideRight, name_width),
            )
            painter.setFont(amount_font)
            painter.setPen(CARD_INK)
            painter.drawText(
                QRectF(amount_right - 90, y, 90, row_h),
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                amount_text(row),
            )
            painter.drawText(
                QRectF(weigh_right - 110, y, 110, row_h),
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                _weigh_label(row),
            )
            painter.setPen(QPen(CARD_RULE, 1))
            painter.drawLine(int(margin), int(y + row_h), int(width - margin), int(y + row_h))
            y += row_h
    else:
        painter.setFont(_font(19))
        painter.setPen(CARD_MUTED)
        painter.drawText(
            QRectF(margin, y, content_w, row_h),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            "No materials in this recipe.",
        )
        y += row_h

    y += 28

    if layer is not None:
        # -- layered tile --------------------------------------------------
        painter.setPen(QPen(CARD_RULE, 1))
        painter.drawLine(int(margin), int(y), int(width - margin), int(y))
        y += 14
        painter.setFont(_font(14, QFont.Weight.DemiBold))
        painter.setPen(CARD_ACCENT)
        painter.drawText(
            QRectF(margin, y, content_w, 22),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            "LAYERED TILE",
        )
        y += 26

        pair_font = _font(19, QFont.Weight.DemiBold)
        painter.setFont(pair_font)
        painter.setPen(CARD_INK)
        pair_text = f"{layer.base_name} (base) + {layer.top_name} (top)"
        painter.drawText(
            QRectF(margin, y, content_w, 28),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            QFontMetrics(pair_font).elidedText(pair_text, Qt.TextElideMode.ElideRight, content_w),
        )
        y += 28

        detail_font = _font(16)
        detail_metrics = QFontMetrics(detail_font)
        painter.setFont(detail_font)
        painter.setPen(CARD_MUTED)
        detail = f"{layer_coats_text(layer)} · {LAYER_ORDER_LABELS[layer.order]}"
        painter.drawText(
            QRectF(margin, y, content_w, 24),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            detail_metrics.elidedText(detail, Qt.TextElideMode.ElideRight, content_w),
        )
        y += 24

        chem_font = _font(15)
        chem_metrics = QFontMetrics(chem_font)
        painter.setFont(chem_font)
        painter.setPen(CARD_INK)
        for line in _wrap_lines(layer_chemistry_text(layer.umf), chem_metrics, content_w, 3):
            painter.drawText(
                QRectF(margin, y, content_w, chem_metrics.height() + 4),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                chem_metrics.elidedText(line, Qt.TextElideMode.ElideRight, content_w),
            )
            y += chem_metrics.height() + 2
        y += 14

    # -- notes ------------------------------------------------------------
    painter.setFont(_font(14, QFont.Weight.DemiBold))
    painter.setPen(CARD_ACCENT)
    painter.drawText(
        QRectF(margin, y, content_w, 22),
        Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
        "NOTES",
    )
    y += 26

    notes = str(getattr(recipe, "notes", "") or "").strip()
    notes_font = _font(17)
    notes_metrics = QFontMetrics(notes_font)
    painter.setFont(notes_font)
    painter.setPen(CARD_MUTED if not notes else CARD_INK)
    footer_y = height - margin - 44
    available_lines = max(int((footer_y - y - 16) // (notes_metrics.height() + 4)), 1)
    if notes:
        draw_lines = _wrap_lines(notes.replace("\n", " "), notes_metrics, content_w, available_lines)
    else:
        draw_lines = ["No notes."]
    for line in draw_lines:
        painter.drawText(
            QRectF(margin, y, content_w, notes_metrics.height() + 4),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            notes_metrics.elidedText(line, Qt.TextElideMode.ElideRight, content_w),
        )
        y += notes_metrics.height() + 4

    # -- footer -----------------------------------------------------------
    painter.setPen(QPen(CARD_RULE, 1))
    painter.drawLine(int(margin), int(footer_y), int(width - margin), int(footer_y))
    painter.setFont(_font(14, QFont.Weight.DemiBold))
    painter.setPen(CARD_ACCENT)
    painter.drawText(
        QRectF(margin, footer_y + 10, content_w / 2, 24),
        Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
        "Glaze Analyzer",
    )
    painter.setFont(_font(13))
    painter.setPen(CARD_MUTED)
    painter.drawText(
        QRectF(margin + content_w / 2, footer_y + 10, content_w / 2, 24),
        Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
        date.today().strftime("%d %b %Y"),
    )

    painter.end()
    return pixmap


def save_recipe_card(pixmap: QPixmap, path: str | Path) -> Path:
    """Write `pixmap` to `path` as an image; returns the file actually written.

    A missing suffix becomes `.png`. A save that Qt reports as successful but
    leaves a zero-byte file is raised as an error, so the menu action can say
    what went wrong instead of claiming success.
    """
    destination = Path(path)
    if destination.suffix.lower() not in {".png", ".jpg", ".jpeg", ".webp", ".bmp"}:
        destination = destination.with_suffix(".png")
    destination.parent.mkdir(parents=True, exist_ok=True)
    if not pixmap.save(str(destination)):
        raise RuntimeError(f"Could not write the recipe card to {destination}.")
    if not destination.is_file() or destination.stat().st_size == 0:
        raise RuntimeError(
            "The recipe card image came out empty. The file may be open in another program."
        )
    return destination

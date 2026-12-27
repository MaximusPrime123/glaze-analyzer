"""
Fabbri & Fiori geochemical ternary chart widget for clay bodies.

Hand-painted with QPainter, like the durability triangle: the pure ternary
math lives in ui/fabbri_fiori_geometry.py and the regions/position in
core/chemistry/fabbri_fiori.py. The widget scales that unit triangle to its
own pixel size, shades the three reference regions, and marks where the
selected clay body lands.
"""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QWidget

from core.chemistry.fabbri_fiori import REGIONS, FabbriFioriPosition
from ui.fabbri_fiori_geometry import (
    TRIANGLE_HEIGHT,
    composition_to_xy,
    constant_al_line,
    constant_other_line,
    constant_silica_line,
    fabbri_to_xy,
    region_polygon,
)

MARGIN_LEFT = 42
MARGIN_RIGHT = 42
MARGIN_TOP = 28
MARGIN_BOTTOM = 36
LEGEND_ROW_HEIGHT = 16
LEGEND_ROWS = len(REGIONS)
LEGEND_HEIGHT = LEGEND_ROWS * LEGEND_ROW_HEIGHT + 8


class FabbriFioriWidget(QWidget):
    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._position: Optional[FabbriFioriPosition] = None
        self.setMinimumSize(300, 260)
        self.setAccessibleName("Fabbri and Fiori ternary diagram")
        self.setAccessibleDescription(
            "Clay body position on the Fabbri and Fiori SiO2, Al2O3 and other-oxides diagram."
        )

    def set_position(self, position: Optional[FabbriFioriPosition]) -> None:
        self._position = position
        self.update()

    def _region_fill(self, color: str) -> QColor:
        fill = QColor(color)
        fill.setAlpha(58)
        return fill

    def paintEvent(self, event) -> None:  # noqa: N802 (Qt override naming)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        w, h = self.width(), self.height()
        plot_h = max(h - LEGEND_HEIGHT, 1)
        avail_w = max(w - MARGIN_LEFT - MARGIN_RIGHT, 1)
        avail_h = max(plot_h - MARGIN_TOP - MARGIN_BOTTOM, 1)
        scale = min(avail_w, avail_h / TRIANGLE_HEIGHT)
        triangle_w = scale
        triangle_h = scale * TRIANGLE_HEIGHT
        origin_x = (w - triangle_w) / 2
        origin_y = MARGIN_TOP + (avail_h - triangle_h) / 2

        def to_widget(pt: tuple[float, float]) -> QPointF:
            x, y = pt
            return QPointF(origin_x + x * scale, origin_y + (TRIANGLE_HEIGHT - y) * scale)

        silica_corner = to_widget((0.0, 0.0))
        alumina_corner = to_widget((1.0, 0.0))
        other_corner = to_widget((0.5, TRIANGLE_HEIGHT))

        region_shapes = [
            (
                region,
                QPolygonF(
                    [
                        to_widget(pt)
                        for pt in region_polygon(
                            region.center_al2o3,
                            region.center_other,
                            region.radius_al2o3,
                            region.radius_other,
                        )
                    ]
                ),
                to_widget(composition_to_xy(region.center_al2o3, region.center_other)),
            )
            for region in REGIONS
        ]

        # Filled reference regions first, then the light grid over the fill.
        painter.setPen(Qt.PenStyle.NoPen)
        for region, polygon, _center in region_shapes:
            painter.setBrush(self._region_fill(region.color))
            painter.drawPolygon(polygon)

        painter.setPen(QPen(QColor("#e4e4e4"), 1))
        for pct in (10, 20, 30, 40):
            for line in (
                constant_al_line(pct),
                constant_other_line(pct),
                constant_silica_line(50 + pct),
            ):
                painter.drawLine(to_widget(line[0]), to_widget(line[1]))

        # Region outlines and their numbered badges.
        badge_font = QFont(self.font())
        badge_font.setPointSize(9)
        badge_font.setBold(True)
        painter.setFont(badge_font)
        for index, (region, polygon, center) in enumerate(region_shapes, start=1):
            color = QColor(region.color)
            painter.setPen(QPen(color, 1.4))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPolygon(polygon)
            painter.setPen(color.darker(125))
            painter.drawText(
                QRectF(center.x() - 10, center.y() - 9, 20, 18),
                Qt.AlignmentFlag.AlignCenter,
                str(index),
            )

        # Triangle border.
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor("#666666"), 1.4))
        painter.drawPolygon(QPolygonF([silica_corner, alumina_corner, other_corner]))

        # Corner labels.
        label_font = QFont(self.font())
        label_font.setPointSize(8)
        painter.setFont(label_font)
        painter.setPen(QColor("#333333"))
        painter.drawText(
            QRectF(other_corner.x() - 90, origin_y - 19, 180, 16),
            Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignBottom,
            "Other oxides 50%",
        )
        painter.drawText(
            QRectF(silica_corner.x() - 38, silica_corner.y() + 4, 100, 16),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop,
            "SiO\u2082 100%",
        )
        painter.drawText(
            QRectF(alumina_corner.x() - 62, alumina_corner.y() + 4, 100, 16),
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignTop,
            "Al\u2082O\u2083 50%",
        )

        # Clay body marker.
        pos = self._position
        if pos is not None and pos.in_triangle:
            point = to_widget(fabbri_to_xy(pos.sio2_pct, pos.al2o3_pct, pos.other_pct))
            painter.setPen(QPen(QColor("#ffffff"), 2.0))
            painter.setBrush(QColor("#111111"))
            painter.drawEllipse(point, 6.2, 6.2)
            painter.setPen(QPen(QColor("#ffffff"), 1.0))
            painter.setBrush(QColor("#f5c400"))
            painter.drawEllipse(point, 2.4, 2.4)
        elif pos is not None and pos.warnings:
            painter.setPen(QColor("#777777"))
            painter.drawText(
                QRectF(origin_x, origin_y + triangle_h / 2 - 10, triangle_w, 20),
                Qt.AlignmentFlag.AlignCenter,
                "Outside diagram",
            )

        # Legend under the triangle.
        painter.setFont(label_font)
        legend_top = h - LEGEND_HEIGHT + 4
        for index, region in enumerate(REGIONS, start=1):
            y = legend_top + (index - 1) * LEGEND_ROW_HEIGHT
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(region.color))
            painter.drawRect(QRectF(10, y + 2, 10, 10))
            painter.setPen(QColor("#333333"))
            painter.drawText(
                QRectF(26, y - 1, max(w - 34, 10), LEGEND_ROW_HEIGHT),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                f"{index}. {region.label}",
            )

        painter.end()

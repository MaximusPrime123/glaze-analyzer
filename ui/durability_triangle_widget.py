"""
Durability triangle chart widget (post-Phase-5): renders
core.chemistry.durability_triangle's Flux/Alumina/Silica ternary
position as an actual plotted point on a triangle, instead of only the
text summary (chemistry_formatting.format_triangle_summary(), still
shown as a caption below the chart by chemistry_panel.py). Hand-painted
with QPainter rather than pulling in a charting library -- a ternary
plot isn't a standard chart type in Qt's own QtCharts either, and this
is a small, fixed amount of drawing. The actual ternary math lives in
ui/durability_triangle_geometry.py (Qt-free, unit-tested separately);
this widget only scales that unit triangle to its own pixel size and
paints it.
"""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import Qt, QPointF, QRectF
from PySide6.QtGui import QPainter, QColor, QPen
from PySide6.QtWidgets import QWidget

from core.chemistry.durability_triangle import (
    TrianglePosition,
    HIGH_RISK_FLUX_PCT,
    HIGH_RISK_SILICA_PCT,
    MODERATE_RISK_FLUX_PCT,
    MODERATE_RISK_SILICA_PCT,
)
from ui.durability_triangle_geometry import (
    TRIANGLE_HEIGHT,
    ternary_to_xy,
    constant_flux_line,
    constant_silica_line,
)

RISK_COLORS = {"low": "#2e7d32", "moderate": "#b35900", "high": "#c62828"}
MARGIN = 34


class DurabilityTriangleWidget(QWidget):
    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._position: Optional[TrianglePosition] = None
        self.setMinimumSize(240, 230)

    def set_position(self, position: Optional[TrianglePosition]) -> None:
        self._position = position
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802 (Qt override naming)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        w, h = self.width(), self.height()
        avail_w = max(w - 2 * MARGIN, 1)
        avail_h = max(h - 2 * MARGIN, 1)
        # A single uniform scale for both axes keeps the triangle
        # equilateral -- whichever dimension is tighter constrains it.
        scale = min(avail_w, avail_h / TRIANGLE_HEIGHT)
        triangle_w = scale
        triangle_h = scale * TRIANGLE_HEIGHT
        origin_x = (w - triangle_w) / 2
        origin_y = (h - triangle_h) / 2

        def to_widget(pt: tuple[float, float]) -> QPointF:
            x, y = pt
            # unit y=0 (base) -> bottom of the drawn triangle; unit
            # y=TRIANGLE_HEIGHT (apex) -> top -- hence the flip here.
            return QPointF(origin_x + x * scale, origin_y + (TRIANGLE_HEIGHT - y) * scale)

        flux_corner = to_widget((0.0, 0.0))
        silica_corner = to_widget((1.0, 0.0))
        alumina_corner = to_widget((0.5, TRIANGLE_HEIGHT))

        painter.setPen(QPen(QColor("#888"), 1.4))
        painter.drawPolygon([flux_corner, silica_corner, alumina_corner])

        # Risk-threshold reference lines -- shows *why* a point falls
        # where it does relative to durability_triangle.py's own
        # thresholds, not just an unexplained colored dot.
        painter.setPen(QPen(QColor("#dddddd"), 1, Qt.PenStyle.DashLine))
        for flux_pct in (MODERATE_RISK_FLUX_PCT, HIGH_RISK_FLUX_PCT):
            p1, p2 = constant_flux_line(flux_pct)
            painter.drawLine(to_widget(p1), to_widget(p2))
        for silica_pct in (MODERATE_RISK_SILICA_PCT, HIGH_RISK_SILICA_PCT):
            p1, p2 = constant_silica_line(silica_pct)
            painter.drawLine(to_widget(p1), to_widget(p2))

        # Corner labels
        painter.setPen(QColor("#333"))
        label_h = 16
        painter.drawText(
            QRectF(flux_corner.x() - 45, flux_corner.y() + 4, 90, label_h),
            Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop,
            "Flux",
        )
        painter.drawText(
            QRectF(silica_corner.x() - 45, silica_corner.y() + 4, 90, label_h),
            Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop,
            "Silica",
        )
        painter.drawText(
            QRectF(alumina_corner.x() - 45, alumina_corner.y() - 4 - label_h, 90, label_h),
            Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignBottom,
            "Alumina",
        )

        pos = self._position
        has_data = pos is not None and (pos.flux_pct or pos.alumina_pct or pos.silica_pct)
        if has_data:
            point = to_widget(ternary_to_xy(pos.flux_pct, pos.alumina_pct, pos.silica_pct))
            color = QColor(RISK_COLORS.get(pos.risk_zone, "#333333"))
            painter.setPen(QPen(color.darker(150), 1.5))
            painter.setBrush(color)
            painter.drawEllipse(point, 6.0, 6.0)
        else:
            painter.setPen(QColor("#999"))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "No data")

        painter.end()

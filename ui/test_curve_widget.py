"""
One line chart of a measured value against cone.

The widget only paints: points, axis ranges and ticks come from
`core.curves`, so the maths is tested without a screen. A test recorded
without a readable cone never reaches here -- the dialog counts those.
"""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QWidget

from core.curves import Curve, axis_max, axis_ticks, cone_ticks

MARGIN_LEFT = 46
MARGIN_RIGHT = 12
MARGIN_TOP = 18
MARGIN_BOTTOM = 34
GRID_COLOR = "#e3e3e3"
AXIS_COLOR = "#999999"
TEXT_COLOR = "#444444"
EMPTY_TEXT = "Not recorded"

RIGHT = Qt.AlignmentFlag.AlignRight
CENTER = Qt.AlignmentFlag.AlignHCenter
VCENTER = Qt.AlignmentFlag.AlignVCenter
TOP = Qt.AlignmentFlag.AlignTop
BOTTOM = Qt.AlignmentFlag.AlignBottom


class TestCurveWidget(QWidget):
    def __init__(self, color: str, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._curve: Optional[Curve] = None
        self._color = QColor(color)
        self.setMinimumSize(240, 180)
        self.setAccessibleName("Test curve chart")

    def set_curve(self, curve: Optional[Curve]) -> None:
        self._curve = curve
        self.update()

    def curve(self) -> Optional[Curve]:
        return self._curve

    def has_points(self) -> bool:
        return bool(self._curve and self._curve.points)

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt's name
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(self.rect(), QColor("#ffffff"))

        font = QFont(painter.font())
        font.setPointSizeF(8.5)
        painter.setFont(font)

        left, right = MARGIN_LEFT, self.width() - MARGIN_RIGHT
        top, bottom = MARGIN_TOP, self.height() - MARGIN_BOTTOM
        if right <= left or bottom <= top:
            return

        if not self.has_points():
            painter.setPen(QColor("#888888"))
            painter.drawText(self.rect(), CENTER | VCENTER, EMPTY_TEXT)
            return

        points = self._curve.points
        maximum = axis_max(point.value for point in points)

        for tick in axis_ticks(maximum):
            y = bottom - (tick / maximum) * (bottom - top)
            painter.setPen(QPen(QColor(GRID_COLOR), 1))
            painter.drawLine(QPointF(left, y), QPointF(right, y))
            painter.setPen(QColor(TEXT_COLOR))
            painter.drawText(QRectF(0, y - 8, left - 6, 16), RIGHT | VCENTER, f"{tick:g}")

        painter.setPen(QPen(QColor(AXIS_COLOR), 1))
        painter.drawLine(QPointF(left, bottom), QPointF(right, bottom))

        ticks = cone_ticks(points)
        coldest, hottest = ticks[0][0], ticks[-1][0]

        def x_for(celsius: float) -> float:
            if hottest <= coldest:
                return (left + right) / 2.0
            return left + (celsius - coldest) / (hottest - coldest) * (right - left)

        for celsius, cone in ticks:
            x = x_for(celsius)
            painter.setPen(QPen(QColor(AXIS_COLOR), 1))
            painter.drawLine(QPointF(x, bottom), QPointF(x, bottom + 4))
            painter.setPen(QColor(TEXT_COLOR))
            painter.drawText(QRectF(x - 24, bottom + 5, 48, 14), CENTER | TOP, cone)
        painter.drawText(QRectF(left, bottom + 18, right - left, 14), CENTER | TOP, "cone")

        screen = [
            QPointF(x_for(point.celsius), bottom - (point.value / maximum) * (bottom - top))
            for point in points
        ]
        if len(screen) > 1:
            painter.setPen(QPen(self._color, 2))
            painter.drawPolyline(QPolygonF(screen))

        painter.setBrush(self._color)
        painter.setPen(QPen(QColor("#ffffff"), 1))
        for position in screen:
            painter.drawEllipse(position, 4.0, 4.0)

        # Values above the dots, but only while the chart is not crowded.
        # Each label is kept inside the plot: a point at the first or last
        # cone would otherwise print its value half outside the widget.
        if len(points) <= 8:
            painter.setPen(QColor("#222222"))
            for point, position in zip(points, screen):
                label_left = min(max(position.x() - 30.0, left), right - 60.0)
                label_top = max(position.y() - 20.0, 0.0)
                painter.drawText(
                    QRectF(label_left, label_top, 60, 14),
                    CENTER | BOTTOM,
                    f"{point.value:g}",
                )

"""
Boron chart widget: styled after the "UMF Boron Addition" chart from
Ceramic Materials Workshop (the user supplied a reference image) --
UMF Boron on the X axis, firing temperature on the Y axis increasing
upward, with cone 04/6/10 marked as bold reference lines (the only
three cones this app's boron rule of thumb is actually checkpointed
at -- see core/chemistry/boron_chart.py), and the current recipe's
actual B2O3 UMF plotted at its own estimated firing temperature.

IMPORTANT about the colored background: CMW's original chart shades by
real empirical melt-quality assessment across a grid of actual fired
test tiles -- data this app doesn't have access to. Reproducing that
exact gradient isn't possible here, so the background instead shades by
this app's own ALREADY-SOURCED number: how far a given (boron, temp)
point sits from Katz/CMW's target line at that temperature (`core.
chemistry.boron_chart.target_b2o3_umf`), on the same blue (under) ->
green (near target) -> red (over) idea the reference image uses. It's
an illustrative approximation of the same story, not a reproduction of
CMW's underlying test-tile data -- the target line itself is the only
sourced curve on this chart.

The target line is solid across the cone 04-10 range the rule of thumb
was actually checkpointed against, dashed outside it (this module's own
linear extrapolation, not a sourced value) -- same convention as the
Stull chart's Highest Gloss line and the durability triangle's
threshold lines.
"""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import Qt, QPointF, QRectF
from PySide6.QtGui import QPainter, QColor, QPen
from PySide6.QtWidgets import QWidget

from core.chemistry.boron_chart import (
    BoronChartPosition,
    DEFAULT_PLOT_BOUNDS,
    target_b2o3_umf,
    checkpoint_temp_range,
    anchor_cone_temps,
)

UNDER_TARGET_COLOR = "#c62828"   # noticeably below the rule's target -- may underfire
ON_TARGET_COLOR = "#2e7d32"      # within the rule's usual "nothing to flag" band
OVER_TARGET_COLOR = "#6a1b9a"    # well above the rule's target -- heavy boron

# Illustrative background gradient stops (offset-from-target -> color),
# purple/blue (underfired) through green (near target) to orange/red
# (glossy) -- same story as CMW's original heatmap, not the same data.
_GRADIENT_STOPS: list[tuple[float, str]] = [
    (0.00, "#241468"),
    (0.20, "#1565c0"),
    (0.40, "#26a69a"),
    (0.55, "#66bb6a"),
    (0.70, "#ffca28"),
    (0.85, "#fb8c00"),
    (1.00, "#c62828"),
]
GRADIENT_HALF_RANGE_UMF = 0.22  # offset magnitude (UMF) mapped to the gradient's full span

MARGIN_LEFT = 52
MARGIN_BOTTOM = 32
MARGIN_TOP = 20
MARGIN_RIGHT = 12
Y_TICK_STEP_C = 50.0
X_TICK_STEP = 0.1
REGION_GRID_COLS = 60
REGION_GRID_ROWS = 56


def _gradient_color(t: float) -> QColor:
    t = max(0.0, min(1.0, t))
    for (t0, c0), (t1, c1) in zip(_GRADIENT_STOPS, _GRADIENT_STOPS[1:]):
        if t0 <= t <= t1:
            frac = (t - t0) / (t1 - t0) if t1 > t0 else 0.0
            a, b = QColor(c0), QColor(c1)
            return QColor(
                round(a.red() + frac * (b.red() - a.red())),
                round(a.green() + frac * (b.green() - a.green())),
                round(a.blue() + frac * (b.blue() - a.blue())),
            )
    return QColor(_GRADIENT_STOPS[-1][1])


class BoronChartWidget(QWidget):
    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._position: Optional[BoronChartPosition] = None
        self.setMinimumSize(280, 260)

    def set_position(self, position: Optional[BoronChartPosition]) -> None:
        self._position = position
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802 (Qt override naming)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        pos = self._position
        bounds = (pos.plot_bounds if pos else None) or DEFAULT_PLOT_BOUNDS
        x_min, x_max = bounds["x_min"], bounds["x_max"]
        y_min, y_max = bounds["y_min"], bounds["y_max"]

        w, h = self.width(), self.height()
        plot_left, plot_right = MARGIN_LEFT, w - MARGIN_RIGHT
        plot_top, plot_bottom = MARGIN_TOP, h - MARGIN_BOTTOM
        plot_w = max(plot_right - plot_left, 1)
        plot_h = max(plot_bottom - plot_top, 1)

        def to_widget(boron: float, temp_c: float) -> QPointF:
            fx = (boron - x_min) / (x_max - x_min) if x_max > x_min else 0.5
            fy = (temp_c - y_min) / (y_max - y_min) if y_max > y_min else 0.5
            return QPointF(plot_left + fx * plot_w, plot_bottom - fy * plot_h)

        # Illustrative background: shaded by distance from the target
        # line at each cell's own temperature (see module docstring --
        # NOT a reproduction of CMW's empirical test-tile data).
        painter.setPen(Qt.PenStyle.NoPen)
        step_x = (x_max - x_min) / REGION_GRID_COLS
        step_y = (y_max - y_min) / REGION_GRID_ROWS
        for row in range(REGION_GRID_ROWS):
            temp_lo = y_min + row * step_y
            temp_hi = temp_lo + step_y
            temp_mid = (temp_lo + temp_hi) / 2
            target = target_b2o3_umf(temp_mid)
            for col in range(REGION_GRID_COLS):
                boron_lo = x_min + col * step_x
                boron_hi = boron_lo + step_x
                boron_mid = (boron_lo + boron_hi) / 2
                offset = boron_mid - target
                t = (offset + GRADIENT_HALF_RANGE_UMF) / (2 * GRADIENT_HALF_RANGE_UMF)
                color = _gradient_color(t)
                cell = QRectF(to_widget(boron_lo, temp_hi), to_widget(boron_hi, temp_lo))
                painter.fillRect(cell, color)

        # Axes
        painter.setPen(QPen(QColor("#222"), 1.2))
        painter.drawLine(QPointF(plot_left, plot_top), QPointF(plot_left, plot_bottom))
        painter.drawLine(QPointF(plot_left, plot_bottom), QPointF(plot_right, plot_bottom))

        # X ticks (UMF Boron)
        grid_pen = QPen(QColor(255, 255, 255, 130), 1)
        text_pen = QColor("#222")
        xt = (int(x_min / X_TICK_STEP)) * X_TICK_STEP
        while xt <= x_max + 1e-9:
            if xt >= x_min - 1e-9:
                p_top, p_bottom = to_widget(xt, y_max), to_widget(xt, y_min)
                painter.setPen(grid_pen)
                painter.drawLine(p_top, p_bottom)
                painter.setPen(text_pen)
                painter.drawText(
                    QRectF(p_bottom.x() - 20, plot_bottom + 2, 40, 16),
                    Qt.AlignmentFlag.AlignHCenter,
                    f"{xt:.1f}",
                )
            xt += X_TICK_STEP

        # Y ticks (plain degC gridlines)
        yt = (int(y_min / Y_TICK_STEP_C)) * Y_TICK_STEP_C
        while yt <= y_max + 1e-9:
            if yt >= y_min - 1e-9:
                p_left, p_right = to_widget(x_min, yt), to_widget(x_max, yt)
                painter.setPen(grid_pen)
                painter.drawLine(p_left, p_right)
                painter.setPen(text_pen)
                painter.drawText(
                    QRectF(2, p_left.y() - 8, MARGIN_LEFT - 6, 16),
                    Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                    f"{yt:.0f}°",
                )
            yt += Y_TICK_STEP_C

        # Cone reference lines -- only the three cones this rule of
        # thumb is actually checkpointed at (04/6/10), drawn bolder and
        # labeled with a cone-triangle glyph, matching the reference
        # chart's own "Δ10 / Δ6 / Δ04" markers.
        cone_pen = QPen(QColor("#111"), 1.6)
        painter.setPen(QColor("#111"))
        for cone_label, temp in anchor_cone_temps().items():
            if not (y_min <= temp <= y_max):
                continue
            p_left, p_right = to_widget(x_min, temp), to_widget(x_max, temp)
            painter.setPen(cone_pen)
            painter.drawLine(p_left, p_right)
            painter.setPen(QColor("#111"))
            painter.drawText(
                QRectF(2, p_left.y() - 16, MARGIN_LEFT - 6, 14),
                Qt.AlignmentFlag.AlignRight,
                f"▲{cone_label}",
            )

        # Axis labels
        painter.setPen(QColor("#222"))
        painter.drawText(QRectF(plot_left, h - 16, plot_w, 16), Qt.AlignmentFlag.AlignHCenter, "UMF Boron")
        painter.save()
        painter.translate(12, (plot_top + plot_bottom) / 2)
        painter.rotate(-90)
        painter.drawText(QRectF(-60, -10, 120, 20), Qt.AlignmentFlag.AlignCenter, "Temperature °C")
        painter.restore()

        # Target line: solid across the sourced cone 04-10 checkpoint
        # range, dashed outside it (this module's own linear
        # extrapolation, not a sourced value).
        lo_t, hi_t = checkpoint_temp_range()
        seg_start = max(y_min, lo_t)
        seg_end = min(y_max, hi_t)

        def line_points(t0: float, t1: float) -> tuple[QPointF, QPointF]:
            return to_widget(target_b2o3_umf(t0), t0), to_widget(target_b2o3_umf(t1), t1)

        if y_min < lo_t:
            painter.setPen(QPen(QColor("#111"), 1.8, Qt.PenStyle.DashLine))
            p1, p2 = line_points(y_min, min(lo_t, y_max))
            painter.drawLine(p1, p2)
        if seg_start < seg_end:
            painter.setPen(QPen(QColor("#111"), 2.4, Qt.PenStyle.SolidLine))
            p1, p2 = line_points(seg_start, seg_end)
            painter.drawLine(p1, p2)
        if y_max > hi_t:
            painter.setPen(QPen(QColor("#111"), 1.8, Qt.PenStyle.DashLine))
            p1, p2 = line_points(max(hi_t, y_min), y_max)
            painter.drawLine(p1, p2)

        # Plotted point
        has_data = pos is not None and pos.temp_c is not None and pos.target_b2o3_umf is not None
        if has_data:
            point = to_widget(pos.actual_b2o3_umf, pos.temp_c)
            diff = pos.actual_b2o3_umf - pos.target_b2o3_umf
            if diff < -0.05:
                color = QColor(UNDER_TARGET_COLOR)
            elif diff > 0.10:
                color = QColor(OVER_TARGET_COLOR)
            else:
                color = QColor(ON_TARGET_COLOR)
            painter.setPen(QPen(QColor("white"), 2))
            painter.setBrush(color)
            painter.drawEllipse(point, 6.5, 6.5)
        elif pos is None:
            backdrop = QRectF(w / 2 - 40, h / 2 - 12, 80, 24)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(255, 255, 255, 210))
            painter.drawRoundedRect(backdrop, 4, 4)
            painter.setPen(QColor("#555"))
            painter.drawText(backdrop, Qt.AlignmentFlag.AlignCenter, "No data")

        painter.end()

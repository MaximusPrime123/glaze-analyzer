"""
Stull chart widget (post-Phase-5; recolored/regioned in a follow-up
pass): renders core.chemistry.stull's SiO2/Al2O3 UMF position as an
actual plotted point on a chart, instead of only the text summary
(chemistry_formatting.format_stull_summary(), still shown as a caption
below the chart by chemistry_panel.py). Hand-painted with QPainter
rather than a charting library -- this is a small, fixed amount of
drawing, and the underlying data (coordinates, plot bounds, region
classification) already comes straight from core/chemistry/stull.py.

The colored background is a literal rasterization of
stull.classify_stull_region() over a grid spanning the plot -- every
pixel is shaded with the exact region a point placed there would be
classified into, so the chart can never visually disagree with what the
app tells you about an actual recipe. This replaces the earlier faint
per-cone reference rectangles entirely: the mature_glossy/satin/matte
coloring already shows which cone windows are matched, so separate
rectangles were redundant clutter once the regions themselves are
filled in. As with the rest of this module, region boundaries are this
app's own illustrative approximation, not a digitization of Stull's
original 1912 chart -- see core/chemistry/stull.py's docstring.
"""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import Qt, QPointF, QRectF
from PySide6.QtGui import QPainter, QColor, QPen
from PySide6.QtWidgets import QWidget

from core.chemistry.stull import (
    StullPosition,
    DEFAULT_PLOT_BOUNDS,
    classify_stull_region,
    highest_gloss_ratio,
)

REGION_COLORS = {
    "underfired": "#a1887f",
    "devitrification": "#c62828",
    "unfused": "#5d4037",
    "crazed": "#f9a825",
    "outside_mapped_range": "#bdbdbd",
    "mature_matte": "#8e24aa",
    "mature_satin": "#43a047",
    "mature_glossy": "#1e88e5",
}

REGION_LABELS = {
    "underfired": "Underfired",
    "devitrification": "Devitrification / dry",
    "unfused": "Unfused (too refractory)",
    "crazed": "Crazing risk",
    "outside_mapped_range": "Outside mapped range",
    "mature_matte": "Matte",
    "mature_satin": "Semi-matte / satin",
    "mature_glossy": "Glossy",
}
# Draw/legend order -- roughly low-fire-risk to high-fire-risk, with the
# three mature bands grouped together.
REGION_ORDER = [
    "underfired", "crazed", "mature_matte", "mature_satin", "mature_glossy",
    "devitrification", "unfused", "outside_mapped_range",
]

MARGIN_LEFT = 42
MARGIN_BOTTOM = 32
MARGIN_TOP = 12
MARGIN_RIGHT = 12
Y_TICK_STEP = 0.1
REGION_GRID_COLS = 70
REGION_GRID_ROWS = 56


def stull_legend_html() -> str:
    """Compact colored legend naming every Stull region."""
    return "&nbsp;&nbsp;".join(
        f'<span style="color:{REGION_COLORS[key]};">&#9632;</span> {REGION_LABELS[key]}'
        for key in REGION_ORDER
    )


class StullChartWidget(QWidget):
    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._position: Optional[StullPosition] = None
        self._limit_box: Optional[tuple[tuple[float, float], tuple[float, float]]] = None
        self.setMinimumSize(260, 230)

    def set_position(self, position: Optional[StullPosition]) -> None:
        self._position = position
        self.update()

    def set_limit_box(self, sio2_range=None, al2o3_range=None) -> None:
        """Shade the SiO2/Al2O3 rectangle a limit set defines, or clear it.

        The Stull chart's axes are exactly these two oxides, so a limit set
        that carries both ranges can be drawn here without inventing a second
        chart. Passing None for either range clears the box.
        """
        if sio2_range is None or al2o3_range is None:
            self.clear_limit_box()
            return
        sio2_lo, sio2_hi = sorted((float(sio2_range[0]), float(sio2_range[1])))
        al_lo, al_hi = sorted((float(al2o3_range[0]), float(al2o3_range[1])))
        self._limit_box = ((sio2_lo, sio2_hi), (al_lo, al_hi))
        self.update()

    def clear_limit_box(self) -> None:
        if self._limit_box is not None:
            self._limit_box = None
            self.update()

    @property
    def has_limit_box(self) -> bool:
        return self._limit_box is not None

    def limit_box(self):
        return self._limit_box

    def paintEvent(self, event) -> None:  # noqa: N802 (Qt override naming)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        bounds = (self._position.plot_bounds if self._position else None) or DEFAULT_PLOT_BOUNDS
        x_min, x_max = bounds["x_min"], bounds["x_max"]
        y_min, y_max = bounds["y_min"], bounds["y_max"]

        w, h = self.width(), self.height()
        plot_left, plot_right = MARGIN_LEFT, w - MARGIN_RIGHT
        plot_top, plot_bottom = MARGIN_TOP, h - MARGIN_BOTTOM
        plot_w = max(plot_right - plot_left, 1)
        plot_h = max(plot_bottom - plot_top, 1)

        def to_widget(sio2: float, al2o3: float) -> QPointF:
            fx = (sio2 - x_min) / (x_max - x_min) if x_max > x_min else 0.5
            fy = (al2o3 - y_min) / (y_max - y_min) if y_max > y_min else 0.5
            return QPointF(plot_left + fx * plot_w, plot_bottom - fy * plot_h)

        pos = self._position
        fire_range = (pos.fire_range_used if pos and pos.fire_range_used else "mid_range")

        # Colored region background -- a literal rasterization of
        # classify_stull_region() over the plot, so the chart can never
        # visually disagree with how an actual point would be classified.
        painter.setPen(Qt.PenStyle.NoPen)
        step_x = (x_max - x_min) / REGION_GRID_COLS
        step_y = (y_max - y_min) / REGION_GRID_ROWS
        for row in range(REGION_GRID_ROWS):
            al2o3_lo = y_min + row * step_y
            al2o3_hi = al2o3_lo + step_y
            al2o3_mid = (al2o3_lo + al2o3_hi) / 2
            for col in range(REGION_GRID_COLS):
                sio2_lo = x_min + col * step_x
                sio2_hi = sio2_lo + step_x
                sio2_mid = (sio2_lo + sio2_hi) / 2
                region, _ = classify_stull_region(sio2_mid, al2o3_mid, fire_range)
                color = QColor(REGION_COLORS.get(region, "#eeeeee"))
                cell = QRectF(to_widget(sio2_lo, al2o3_hi), to_widget(sio2_hi, al2o3_lo))
                painter.fillRect(cell, color)

        # Axes
        painter.setPen(QPen(QColor("#333"), 1.2))
        painter.drawLine(QPointF(plot_left, plot_top), QPointF(plot_left, plot_bottom))
        painter.drawLine(QPointF(plot_left, plot_bottom), QPointF(plot_right, plot_bottom))

        # X ticks/gridlines (whole SiO2 units) + Y ticks/gridlines (0.1 Al2O3 steps).
        # Translucent white so they read as subtle divisions over any region color.
        grid_pen = QPen(QColor(255, 255, 255, 130), 1)
        text_pen = QColor("#333")
        for xt in range(int(x_min), int(x_max) + 1):
            p_top, p_bottom = to_widget(xt, y_max), to_widget(xt, y_min)
            painter.setPen(grid_pen)
            painter.drawLine(p_top, p_bottom)
            painter.setPen(text_pen)
            painter.drawText(
                QRectF(p_bottom.x() - 15, plot_bottom + 2, 30, 16), Qt.AlignmentFlag.AlignHCenter, str(xt)
            )

        yt = 0.0
        while yt <= y_max + 1e-9:
            if yt >= y_min - 1e-9:
                p_left, p_right = to_widget(x_min, yt), to_widget(x_max, yt)
                painter.setPen(grid_pen)
                painter.drawLine(p_left, p_right)
                painter.setPen(text_pen)
                painter.drawText(
                    QRectF(plot_left - 38, p_left.y() - 8, 32, 16),
                    Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                    f"{yt:.1f}",
                )
            yt += Y_TICK_STEP

        # Axis labels
        painter.setPen(QColor("#333"))
        painter.drawText(QRectF(plot_left, h - 16, plot_w, 16), Qt.AlignmentFlag.AlignHCenter, "SiO2 (UMF)")
        painter.save()
        painter.translate(12, (plot_top + plot_bottom) / 2)
        painter.rotate(-90)
        painter.drawText(QRectF(-50, -10, 100, 20), Qt.AlignmentFlag.AlignCenter, "Al2O3 (UMF)")
        painter.restore()

        # Limit-formula box: the SiO2/Al2O3 rectangle from the selected limit
        # set. Drawn over the region fill but under the plotted point, so the
        # recipe's own position stays the most visible mark on the chart.
        if self._limit_box is not None:
            (sio2_lo, sio2_hi), (al_lo, al_hi) = self._limit_box
            box = QRectF(
                to_widget(sio2_lo, al_lo), to_widget(sio2_hi, al_hi)
            ).normalized().intersected(QRectF(plot_left, plot_top, plot_w, plot_h))
            if box.width() > 1 and box.height() > 1:
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.setPen(QPen(QColor("#111111"), 1.6, Qt.PenStyle.DashLine))
                painter.drawRect(box)
                caption = f"Limits: SiO2 {sio2_lo:g}\u2013{sio2_hi:g}  Al2O3 {al_lo:g}\u2013{al_hi:g}"
                # Keep the caption in the plot's top-left corner and give it the
                # room the text needs. Capping it to the box width elided the
                # Al2O3 half of the range on a narrow box.
                caption_width = min(
                    painter.fontMetrics().horizontalAdvance(caption) + 12,
                    plot_w - 8,
                )
                caption_rect = QRectF(plot_left + 4, plot_top + 4, caption_width, 18)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(255, 255, 255, 215))
                painter.drawRoundedRect(caption_rect, 3, 3)
                painter.setPen(QColor("#111111"))
                painter.drawText(
                    caption_rect.adjusted(5, 0, -3, 0),
                    Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                    caption,
                )
                painter.setBrush(Qt.BrushStyle.NoBrush)

        # "Highest Gloss" reference line -- the Si:Al ratio at which this
        # model's mature band reaches its glossiest tier (the boundary
        # between the semi-matte and glossy fills above), drawn as an
        # explicit named line since it's the one boundary ceramicists
        # specifically look for on a Stull-style chart.
        ratio = highest_gloss_ratio(fire_range)
        x_at_ymax = ratio * y_max
        if x_at_ymax <= x_max:
            gloss_end = (x_at_ymax, y_max)
        else:
            gloss_end = (x_max, x_max / ratio)
        painter.setPen(QPen(QColor("#212121"), 1.6, Qt.PenStyle.DashLine))
        painter.drawLine(to_widget(x_min, x_min / ratio if ratio else 0.0), to_widget(*gloss_end))
        label_pt = to_widget(*gloss_end)
        painter.setPen(QColor("#212121"))
        painter.drawText(
            QRectF(label_pt.x() - 100, label_pt.y() - 18, 98, 16),
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
            "Highest Gloss",
        )

        # Plotted point
        has_data = pos is not None and pos.region != "undefined" and (pos.x_sio2 or pos.y_al2o3)
        if has_data:
            point = to_widget(pos.x_sio2, pos.y_al2o3)
            color = QColor(REGION_COLORS.get(pos.region, "#333333"))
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

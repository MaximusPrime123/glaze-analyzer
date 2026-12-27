"""
Render the three hand-painted chemistry charts without a display: boron,
durability triangle and Stull.

Their position math has its own suites; what was never exercised is paintEvent
itself. Each widget is rendered at its minimum size and a larger size with no
position, a normal position and two edge positions. A blank widget, a marker
that never draws, or a paint path that raises on an edge value all fail here.

Run: python tests/verify_chart_widgets_render.py
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

# Must be set before PySide6 is imported, or Qt tries to reach a display.
os.environ["QT_QPA_PLATFORM"] = "offscreen"

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtWidgets import QApplication, QWidget

from core.chemistry.boron_chart import (
    DEFAULT_PLOT_BOUNDS as BORON_BOUNDS,
    BoronChartPosition,
    target_b2o3_umf,
)
from core.chemistry.durability_triangle import TrianglePosition
from core.chemistry.fabbri_fiori import FabbriFioriPosition
from core.chemistry.stull import (
    DEFAULT_PLOT_BOUNDS as STULL_BOUNDS,
    StullPosition,
)
from ui.boron_chart_widget import BoronChartWidget
from ui.durability_triangle_widget import DurabilityTriangleWidget
from ui.fabbri_fiori_widget import FabbriFioriWidget
from ui.stull_chart_widget import StullChartWidget

passed: list[str] = []
failures: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> bool:
    if condition:
        passed.append(name)
        print(f"[PASS] {name}")
        return True
    failures.append(name)
    print(f"[FAIL] {name}" + (f" -- {detail}" if detail else ""))
    return False


def distinct_colors(pixmap) -> int:
    image = pixmap.toImage()
    step = 4  # fine enough not to miss the triangle's thin outline
    return len(
        {
            image.pixel(x, y)
            for x in range(0, image.width(), step)
            for y in range(0, image.height(), step)
        }
    )


def differs(first, second) -> bool:
    a, b = first.toImage(), second.toImage()
    if (a.width(), a.height()) != (b.width(), b.height()):
        return True
    step = 2  # the plotted markers are ~13 px across
    return any(
        a.pixel(x, y) != b.pixel(x, y)
        for x in range(0, a.width(), step)
        for y in range(0, a.height(), step)
    )


def boron_position(x_fraction: float, y_fraction: float) -> BoronChartPosition:
    bounds = dict(BORON_BOUNDS)
    boron = bounds["x_min"] + x_fraction * (bounds["x_max"] - bounds["x_min"])
    temp = bounds["y_min"] + y_fraction * (bounds["y_max"] - bounds["y_min"])
    return BoronChartPosition(
        temp_c=temp,
        actual_b2o3_umf=boron,
        target_b2o3_umf=target_b2o3_umf(temp),
        plot_bounds=bounds,
    )


def stull_position(sio2: float, al2o3: float) -> StullPosition:
    return StullPosition(
        x_sio2=sio2,
        y_al2o3=al2o3,
        si_al_ratio=(sio2 / al2o3) if al2o3 else None,
        region="mature_glossy",
        fire_range_used="mid_range",
        plot_bounds=dict(STULL_BOUNDS),
    )


def main() -> int:
    app = QApplication.instance() or QApplication([])
    widgets: list[QWidget] = []

    def render(widget, position, width: int, height: int):
        widget.resize(width, height)
        widget.set_position(position)
        return widget.grab()

    def verify(
        name: str,
        widget,
        normal,
        edges,
        large: tuple[int, int],
    ) -> None:
        widgets.append(widget)
        minimum = (widget.minimumWidth(), widget.minimumHeight())

        empty_min = render(widget, None, *minimum)
        empty_min_colors = distinct_colors(empty_min)
        check(
            f"{name} renders an empty chart at its minimum size",
            empty_min.width() >= minimum[0]
            and empty_min.height() >= minimum[1]
            and empty_min_colors > 1,
            f"size={empty_min.width()}x{empty_min.height()} "
            f"colors={empty_min_colors}",
        )

        empty_large = render(widget, None, *large)
        empty_large_colors = distinct_colors(empty_large)
        check(
            f"{name} renders an empty chart at a larger size",
            empty_large.width() >= large[0]
            and empty_large.height() >= large[1]
            and empty_large_colors > 1
            and (empty_large.width(), empty_large.height())
            != (empty_min.width(), empty_min.height()),
            f"size={empty_large.width()}x{empty_large.height()} "
            f"colors={empty_large_colors}",
        )

        normal_min = render(widget, normal, *minimum)
        check(
            f"{name} draws a normal position at the minimum size",
            distinct_colors(normal_min) > 1 and differs(empty_min, normal_min),
            f"size={normal_min.width()}x{normal_min.height()}",
        )

        normal_large = render(widget, normal, *large)
        check(
            f"{name} draws a normal position at the larger size",
            distinct_colors(normal_large) > 1 and differs(empty_large, normal_large),
            f"size={normal_large.width()}x{normal_large.height()}",
        )

        edge_images = [render(widget, edge, *large) for edge in edges]
        edge_colors = [distinct_colors(image) for image in edge_images]
        check(
            f"{name} renders edge positions without blanking or crashing",
            all(count > 1 for count in edge_colors)
            and all(differs(empty_large, image) for image in edge_images),
            f"edge colors={edge_colors}",
        )

    try:
        verify(
            "boron chart",
            BoronChartWidget(),
            boron_position(0.5, 0.5),
            [boron_position(0.0, 0.0), boron_position(1.0, 1.0)],
            (640, 480),
        )
        verify(
            "durability triangle",
            DurabilityTriangleWidget(),
            TrianglePosition(
                flux_pct=30.0, alumina_pct=30.0, silica_pct=40.0, risk_zone="low"
            ),
            [
                TrianglePosition(
                    flux_pct=100.0,
                    alumina_pct=0.0,
                    silica_pct=0.0,
                    risk_zone="high",
                ),
                TrianglePosition(
                    flux_pct=0.0,
                    alumina_pct=100.0,
                    silica_pct=0.0,
                    risk_zone="moderate",
                ),
            ],
            (640, 480),
        )
        verify(
            "Stull chart",
            StullChartWidget(),
            stull_position(3.5, 0.4),
            [stull_position(0.0, 0.75), stull_position(7.0, 0.0)],
            (640, 480),
        )
        verify(
            "Fabbri and Fiori chart",
            FabbriFioriWidget(),
            FabbriFioriPosition(
                sio2_pct=58.0,
                al2o3_pct=26.0,
                other_pct=16.0,
                in_triangle=True,
            ),
            [
                FabbriFioriPosition(
                    sio2_pct=70.0,
                    al2o3_pct=22.0,
                    other_pct=8.0,
                    in_triangle=True,
                ),
                FabbriFioriPosition(
                    sio2_pct=45.0,
                    al2o3_pct=25.0,
                    other_pct=30.0,
                    in_triangle=False,
                    warnings=["outside"],
                ),
            ],
            (640, 480),
        )
    finally:
        for widget in widgets:
            widget.close()

    print()
    print(f"{len(passed)} passed, {len(failures)} failed")
    for name in failures:
        print(f"  FAILED: {name}")
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())

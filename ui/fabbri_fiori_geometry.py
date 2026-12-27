"""
Pure geometry for the Fabbri & Fiori clay classification chart. No Qt.

The published diagram is a truncated ternary triangle:
- bottom-left corner: 100% SiO2, 0% Al2O3, 0% other oxides
- bottom-right corner: 50% SiO2, 50% Al2O3, 0% other oxides
- top corner: 50% SiO2, 0% Al2O3, 50% other oxides

Unit coordinates: x in [0, 1], y in [0, TRIANGLE_HEIGHT], y=0 at the base.
Kept separate from the widget so the ternary math can be checked headlessly.
"""

from __future__ import annotations

import math

TRIANGLE_HEIGHT = math.sqrt(3) / 2


def fabbri_to_xy(sio2_pct: float, al2o3_pct: float, other_pct: float) -> tuple[float, float]:
    """Unit-triangle (x, y) for normalised SiO2/Al2O3/other percentages.

    Normalises defensively. A composition with less than 50% SiO2 falls
    outside the unit triangle (negative or out-of-range coordinates); the
    chart only plots points when position.in_triangle is true.
    """
    total = sio2_pct + al2o3_pct + other_pct
    if total <= 0:
        return (0.0, 0.0)
    al2o3 = al2o3_pct / total * 100.0
    other = other_pct / total * 100.0
    w1 = al2o3 / 50.0
    w2 = other / 50.0
    return (w1 + 0.5 * w2, w2 * TRIANGLE_HEIGHT)


def composition_to_xy(al2o3_pct: float, other_pct: float) -> tuple[float, float]:
    """Map a composition given as Al2O3/other oxides to unit-triangle (x, y)."""
    return fabbri_to_xy(100.0 - al2o3_pct - other_pct, al2o3_pct, other_pct)


def region_polygon(
    center_al2o3: float,
    center_other: float,
    radius_al2o3: float,
    radius_other: float,
    steps: int = 72,
) -> list[tuple[float, float]]:
    """Closed polygon for an ellipse in Al2O3/other composition space."""
    points = []
    for index in range(steps):
        angle = 2.0 * math.pi * index / steps
        al2o3 = center_al2o3 + radius_al2o3 * math.cos(angle)
        other = center_other + radius_other * math.sin(angle)
        points.append(composition_to_xy(al2o3, other))
    return points


def constant_al_line(al2o3_pct: float) -> tuple[tuple[float, float], tuple[float, float]]:
    """Endpoints of the line where Al2O3 is exactly al2o3_pct (0-50)."""
    w1 = al2o3_pct / 50.0
    w2_max = max(1.0 - w1, 0.0)
    return ((w1, 0.0), (w1 + 0.5 * w2_max, w2_max * TRIANGLE_HEIGHT))


def constant_other_line(other_pct: float) -> tuple[tuple[float, float], tuple[float, float]]:
    """Endpoints of the line where other oxides are exactly other_pct (0-50)."""
    w2 = other_pct / 50.0
    w1_max = max(1.0 - w2, 0.0)
    return ((0.5 * w2, w2 * TRIANGLE_HEIGHT), (w1_max + 0.5 * w2, w2 * TRIANGLE_HEIGHT))


def constant_silica_line(sio2_pct: float) -> tuple[tuple[float, float], tuple[float, float]]:
    """Endpoints of the line where SiO2 is exactly sio2_pct (50-100)."""
    remaining = max((100.0 - sio2_pct) / 50.0, 0.0)
    return ((remaining, 0.0), (0.5 * remaining, remaining * TRIANGLE_HEIGHT))

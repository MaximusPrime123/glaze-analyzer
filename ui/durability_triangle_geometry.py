"""
Pure ternary-plot geometry for the durability triangle chart (post-
Phase-5). No Qt -- converts Flux/Alumina/Silica percentages into 2D
coordinates on a unit equilateral triangle (Flux at bottom-left, Silica
at bottom-right, Alumina at the apex), so
ui/durability_triangle_widget.py only has to scale that unit triangle
to the widget's pixel size and paint, not work out the ternary math
itself. Kept separate and Qt-free specifically so this math -- easy to
get subtly wrong -- can be verified headlessly (see
tests/verify_chart_geometry.py).
"""

from __future__ import annotations

import math

# Height of a unit-base (base length 1) equilateral triangle.
TRIANGLE_HEIGHT = math.sqrt(3) / 2


def ternary_to_xy(flux_pct: float, alumina_pct: float, silica_pct: float) -> tuple[float, float]:
    """Unit-triangle (x, y) for the given percentages. Normalizes
    defensively (doesn't require them to sum to exactly 100). x is in
    [0, 1] (0 = Flux/Alumina edge, 1 = Silica corner's x); y is in
    [0, TRIANGLE_HEIGHT] (0 = the Flux-Silica base, TRIANGLE_HEIGHT =
    the Alumina apex)."""
    total = flux_pct + alumina_pct + silica_pct
    if total <= 0:
        return (0.5, TRIANGLE_HEIGHT / 3)  # centroid fallback -- shouldn't normally be hit
    alumina_frac = alumina_pct / total
    silica_frac = silica_pct / total
    x = silica_frac + 0.5 * alumina_frac
    y = alumina_frac * TRIANGLE_HEIGHT
    return (x, y)


def constant_flux_line(flux_pct: float) -> tuple[tuple[float, float], tuple[float, float]]:
    """Unit-triangle endpoints of the line where flux is exactly
    `flux_pct` (0-100) -- parallel to the Alumina-Silica edge, at
    "distance" flux_pct/100 from the Flux corner. Used to draw risk-
    threshold reference lines on the chart."""
    remaining = 1.0 - flux_pct / 100.0
    return ((remaining, 0.0), (0.5 * remaining, remaining * TRIANGLE_HEIGHT))


def constant_silica_line(silica_pct: float) -> tuple[tuple[float, float], tuple[float, float]]:
    """Unit-triangle endpoints of the line where silica is exactly
    `silica_pct` (0-100) -- parallel to the Flux-Alumina edge."""
    s = silica_pct / 100.0
    remaining = 1.0 - s
    return ((s, 0.0), (s + 0.5 * remaining, remaining * TRIANGLE_HEIGHT))

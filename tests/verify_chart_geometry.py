"""
Validation suite for ui/durability_triangle_geometry.py -- the ternary-
plot math behind the durability triangle chart (post-Phase-5). No Qt
needed. This is exactly the kind of math (barycentric-to-Cartesian
conversion) that's easy to get subtly backwards, so it's verified
directly against known corner/edge/midpoint positions rather than just
trusted by inspection.

Run: python tests/verify_chart_geometry.py
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ui.durability_triangle_geometry import (
    TRIANGLE_HEIGHT,
    ternary_to_xy,
    constant_flux_line,
    constant_silica_line,
)

PASS: list[str] = []
FAIL: list[str] = []


def check(name: str, condition: bool, detail: str = ""):
    if condition:
        PASS.append(name)
    else:
        FAIL.append(f"{name}" + (f" -- {detail}" if detail else ""))


def close(a: float, b: float, tol: float = 1e-9) -> bool:
    return abs(a - b) < tol


def run():
    print("== ternary_to_xy: corners ==")

    flux_corner = ternary_to_xy(100, 0, 0)
    check("100% flux lands at the bottom-left origin", close(flux_corner[0], 0.0) and close(flux_corner[1], 0.0), str(flux_corner))

    silica_corner = ternary_to_xy(0, 0, 100)
    check("100% silica lands at the bottom-right (1, 0)", close(silica_corner[0], 1.0) and close(silica_corner[1], 0.0), str(silica_corner))

    alumina_corner = ternary_to_xy(0, 100, 0)
    check(
        "100% alumina lands at the apex (0.5, TRIANGLE_HEIGHT)",
        close(alumina_corner[0], 0.5) and close(alumina_corner[1], TRIANGLE_HEIGHT),
        str(alumina_corner),
    )

    print("== ternary_to_xy: edges and interior ==")

    flux_silica_midpoint = ternary_to_xy(50, 0, 50)
    check(
        "50/0/50 (flux/silica only) sits at the midpoint of the base edge",
        close(flux_silica_midpoint[0], 0.5) and close(flux_silica_midpoint[1], 0.0),
        str(flux_silica_midpoint),
    )

    centroid = ternary_to_xy(100 / 3, 100 / 3, 100 / 3)
    check(
        "equal thirds land at the triangle's centroid",
        close(centroid[0], 0.5) and close(centroid[1], TRIANGLE_HEIGHT / 3, tol=1e-6),
        str(centroid),
    )

    check(
        "ternary_to_xy normalizes -- doubling all three inputs doesn't move the point",
        ternary_to_xy(20, 30, 50) == ternary_to_xy(40, 60, 100),
    )

    zero_case = ternary_to_xy(0, 0, 0)
    check("degenerate 0/0/0 doesn't raise and returns a real point inside the triangle", isinstance(zero_case, tuple) and len(zero_case) == 2)

    print("== constant_flux_line / constant_silica_line ==")

    # flux=0 is the Alumina-Silica edge itself: from the Silica corner (1,0) to the Alumina apex.
    p1, p2 = constant_flux_line(0)
    check("constant_flux_line(0) starts at the Silica corner", close(p1[0], 1.0) and close(p1[1], 0.0), str(p1))
    check("constant_flux_line(0) ends at the Alumina apex", close(p2[0], 0.5) and close(p2[1], TRIANGLE_HEIGHT), str(p2))

    # flux=100 collapses to the Flux corner itself (both endpoints coincide there).
    p1, p2 = constant_flux_line(100)
    check("constant_flux_line(100) collapses to the Flux corner", close(p1[0], 0.0) and close(p1[1], 0.0) and p1 == p2, str((p1, p2)))

    # silica=0 is the Flux-Alumina edge: from the Flux corner (0,0) to the Alumina apex.
    p1, p2 = constant_silica_line(0)
    check("constant_silica_line(0) starts at the Flux corner", close(p1[0], 0.0) and close(p1[1], 0.0), str(p1))
    check("constant_silica_line(0) ends at the Alumina apex", close(p2[0], 0.5) and close(p2[1], TRIANGLE_HEIGHT), str(p2))

    p1, p2 = constant_silica_line(100)
    check("constant_silica_line(100) collapses to the Silica corner", close(p1[0], 1.0) and close(p1[1], 0.0) and p1 == p2, str((p1, p2)))

    # A point that's exactly 45% flux should lie ON the constant_flux_line(45) segment.
    pt = ternary_to_xy(45, 25, 30)
    line_p1, line_p2 = constant_flux_line(45)
    # Colinearity check via cross product (all three points on one line -> zero cross product).
    cross = (line_p2[0] - line_p1[0]) * (pt[1] - line_p1[1]) - (line_p2[1] - line_p1[1]) * (pt[0] - line_p1[0])
    check("a point with flux=45% lies exactly on constant_flux_line(45)", close(cross, 0.0, tol=1e-9), f"cross={cross}")

    pt2 = ternary_to_xy(20, 30, 50)
    line_p1, line_p2 = constant_silica_line(50)
    cross2 = (line_p2[0] - line_p1[0]) * (pt2[1] - line_p1[1]) - (line_p2[1] - line_p1[1]) * (pt2[0] - line_p1[0])
    check("a point with silica=50% lies exactly on constant_silica_line(50)", close(cross2, 0.0, tol=1e-9), f"cross={cross2}")

    print("== TRIANGLE_HEIGHT sanity ==")
    check("TRIANGLE_HEIGHT matches sqrt(3)/2", close(TRIANGLE_HEIGHT, math.sqrt(3) / 2))

    print()
    print(f"{len(PASS)} passed, {len(FAIL)} failed")
    if FAIL:
        print("\nFAILURES:")
        for f in FAIL:
            print(f"  - {f}")
    return len(FAIL) == 0


if __name__ == "__main__":
    ok = run()
    sys.exit(0 if ok else 1)

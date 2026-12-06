"""
Validation suite for core/chemistry/boron_chart.py -- the Katz/Ceramic
Materials Workshop boron-target rule of thumb (target_b2o3_umf,
approx_temp_c_for_cone, boron_chart_position). Pure logic, no Qt, no
database.

Run: python tests/verify_boron_chart.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.chemistry.umf import UMFResult
from core.chemistry.cone import ConeRecommendation
from core.chemistry.boron_chart import (
    target_b2o3_umf,
    approx_temp_c_for_cone,
    boron_chart_position,
    REFERENCE_TEMP_C,
)
from core.chemistry import reference_data as ref

PASS: list[str] = []
FAIL: list[str] = []


def check(name: str, condition: bool, detail: str = ""):
    if condition:
        PASS.append(name)
    else:
        FAIL.append(f"{name}" + (f" -- {detail}" if detail else ""))


def close(a: float, b: float, tol: float) -> bool:
    return abs(a - b) < tol


def run():
    print("== target_b2o3_umf matches the three published checkpoints ==")
    # cone 10 (~1305 degC): ~0.0-0.05 UMF
    check(
        "cone 10 checkpoint (~1305 degC) -> ~0.0 UMF (clipped at 0, not negative)",
        close(target_b2o3_umf(1305.0), 0.0, 0.05),
        f"got {target_b2o3_umf(1305.0)}",
    )
    # cone 6 (~1222 degC): ~0.15 UMF
    check(
        "cone 6 checkpoint (~1222 degC) -> ~0.15 UMF",
        close(target_b2o3_umf(1222.0), 0.15, 0.02),
        f"got {target_b2o3_umf(1222.0)}",
    )
    # cone 04 (~1060 degC): ~0.45-0.50 UMF
    check(
        "cone 04 checkpoint (~1060 degC) -> ~0.45-0.50 UMF",
        0.45 - 0.02 <= target_b2o3_umf(1060.0) <= 0.50 + 0.02,
        f"got {target_b2o3_umf(1060.0)}",
    )
    check(
        "target_b2o3_umf never goes negative above the reference temp",
        target_b2o3_umf(REFERENCE_TEMP_C + 100) == 0.0,
    )
    check(
        "target_b2o3_umf increases as temperature drops",
        target_b2o3_umf(1200.0) < target_b2o3_umf(1100.0) < target_b2o3_umf(1000.0),
    )

    print("== approx_temp_c_for_cone ==")
    check("cone '04' returns its own checkpoint exactly", approx_temp_c_for_cone("04") == 1060.0)
    check("cone '6' returns its own checkpoint exactly", approx_temp_c_for_cone("6") == 1222.0)
    check("cone '10' returns its own checkpoint exactly", approx_temp_c_for_cone("10") == 1305.0)
    check("unknown cone label returns None", approx_temp_c_for_cone("99") is None)
    check("None cone label returns None", approx_temp_c_for_cone(None) is None)

    t_02 = approx_temp_c_for_cone("02")
    check(
        "cone '02' (between checkpoints 04 and 6) interpolates strictly between them",
        1060.0 < t_02 < 1222.0,
        f"got {t_02}",
    )
    t_9 = approx_temp_c_for_cone("9")
    check(
        "cone '9' (between checkpoints 6 and 10) interpolates strictly between them",
        1222.0 < t_9 < 1305.0,
        f"got {t_9}",
    )
    t_11 = approx_temp_c_for_cone("11")
    check(
        "cone '11' (past the highest checkpoint) extrapolates ABOVE cone 10's temperature",
        t_11 > 1305.0,
        f"got {t_11}",
    )
    check(
        "temperature is monotonically increasing along CONE_ORDER",
        all(
            approx_temp_c_for_cone(ref.CONE_ORDER[i]) < approx_temp_c_for_cone(ref.CONE_ORDER[i + 1])
            for i in range(len(ref.CONE_ORDER) - 1)
        ),
    )

    print("== boron_chart_position: on-target / under-target / over-target ==")
    cone6 = ConeRecommendation(closest_cone="6")

    on_target = UMFResult(r2o3={"B2O3": 0.15, "Al2O3": 0.35})
    pos = boron_chart_position(on_target, cone6)
    check("on-target recipe -> no under/over warning text", not any("noticeably below" in w or "well above" in w for w in pos.warnings))
    check("on-target recipe is not flagged as extrapolated (cone 6 is a checkpoint)", pos.extrapolated is False)

    under_target = UMFResult(r2o3={"B2O3": 0.02, "Al2O3": 0.35})
    pos = boron_chart_position(under_target, cone6)
    check(
        "recipe well under the cone-6 target gets the 'may need more boron' warning",
        any("noticeably below" in w for w in pos.warnings),
        str(pos.warnings),
    )

    over_target = UMFResult(r2o3={"B2O3": 0.40, "Al2O3": 0.35})
    pos = boron_chart_position(over_target, cone6)
    check(
        "recipe well over the cone-6 target gets the 'heavy boron' warning",
        any("well above" in w for w in pos.warnings),
        str(pos.warnings),
    )

    print("== boron_chart_position: plot bounds stretch for heavily-fluxed recipes ==")
    heavy = UMFResult(r2o3={"B2O3": 0.85, "Al2O3": 0.43})
    pos = boron_chart_position(heavy, ConeRecommendation(closest_cone="1"))
    check(
        "plot_bounds x_max stretches to fit an actual B2O3 UMF past the default 0.5 ceiling",
        pos.plot_bounds["x_max"] > 0.5,
        f"got {pos.plot_bounds['x_max']}",
    )
    check(
        "stretched x_max comfortably clears the actual point (not just barely)",
        pos.plot_bounds["x_max"] >= heavy.r2o3["B2O3"],
    )
    normal = UMFResult(r2o3={"B2O3": 0.15, "Al2O3": 0.35})
    pos = boron_chart_position(normal, cone6)
    check(
        "plot_bounds x_max stays at the default for a typical B2O3 UMF",
        pos.plot_bounds["x_max"] == 0.5,
        f"got {pos.plot_bounds['x_max']}",
    )

    print("== boron_chart_position: no-cone-estimate edge case ==")
    no_cone = ConeRecommendation(closest_cone=None)
    pos = boron_chart_position(UMFResult(r2o3={"B2O3": 0.10}), no_cone)
    check("no cone estimate -> temp_c is None", pos.temp_c is None)
    check("no cone estimate -> target_b2o3_umf stays None", pos.target_b2o3_umf is None)
    check(
        "no cone estimate -> explanatory warning present",
        any("Could not estimate" in w for w in pos.warnings),
    )

    print("== boron_chart_position: extrapolation flag beyond the checkpoint range ==")
    cone11 = ConeRecommendation(closest_cone="11")
    pos = boron_chart_position(UMFResult(r2o3={"B2O3": 0.02}), cone11)
    check("cone 11 (past the cone-10 checkpoint) is flagged as extrapolated", pos.extrapolated is True)
    check(
        "extrapolation warning text present for cone 11",
        any("extrapolat" in w.lower() for w in pos.warnings),
    )

    print("== source-attribution warning always present ==")
    check(
        "single-source rule-of-thumb caveat is always included when a target was computed",
        any("Katz" in w and "Ceramic Materials Workshop" in w for w in pos.warnings),
    )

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

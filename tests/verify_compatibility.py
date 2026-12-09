"""
Validation suite for core/chemistry/compatibility.py -- glaze/clay-body
COE crazing/shivering check. Pure logic, no Qt, no database.

Run: python tests/verify_compatibility.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.chemistry.compatibility import (
    check_glaze_body_compatibility,
    MODERATE_MISMATCH_THRESHOLD,
    HIGH_MISMATCH_THRESHOLD,
)

PASS: list[str] = []
FAIL: list[str] = []


def check(name: str, condition: bool, detail: str = ""):
    if condition:
        PASS.append(name)
    else:
        FAIL.append(f"{name}" + (f" -- {detail}" if detail else ""))


def run():
    print("== no body selected ==")
    r = check_glaze_body_compatibility(65.0, None)
    check("no body COE -> risk_zone is unknown", r.risk_zone == "unknown")
    check("no body COE -> direction is None", r.direction is None)
    check("no body COE -> diff is None", r.diff is None)
    check("no body COE -> explanatory warning present", any("No clay body" in w for w in r.warnings))

    print("== well matched (within moderate threshold) ==")
    r = check_glaze_body_compatibility(65.0, 65.0 + MODERATE_MISMATCH_THRESHOLD - 1)
    check("small mismatch -> risk_zone low", r.risk_zone == "low", r.risk_zone)
    check("small mismatch -> no direction set", r.direction is None)
    check("small mismatch -> no crazing/shivering warning text", not any("risk" in w.lower() and ("craz" in w.lower() or "shiver" in w.lower()) for w in r.warnings))

    print("== crazing direction (glaze COE higher than body) ==")
    r = check_glaze_body_compatibility(90.0, 60.0)  # diff = +30, past HIGH threshold
    check("large positive diff -> direction is crazing", r.direction == "crazing")
    check("large positive diff -> risk_zone high", r.risk_zone == "high", r.risk_zone)
    check("crazing warning mentions tension", any("tension" in w.lower() for w in r.warnings))

    r_moderate = check_glaze_body_compatibility(65.0, 65.0 - (MODERATE_MISMATCH_THRESHOLD + 1))
    check("moderate positive diff -> risk_zone moderate", r_moderate.risk_zone == "moderate", r_moderate.risk_zone)
    check("moderate positive diff -> still direction crazing", r_moderate.direction == "crazing")

    print("== shivering direction (glaze COE lower than body) ==")
    r = check_glaze_body_compatibility(50.0, 80.0)  # diff = -30, past HIGH threshold
    check("large negative diff -> direction is shivering", r.direction == "shivering")
    check("large negative diff -> risk_zone high", r.risk_zone == "high", r.risk_zone)
    check("shivering warning mentions compression", any("compression" in w.lower() for w in r.warnings))
    check("shivering warning mentions safety/flaking", any("flak" in w.lower() for w in r.warnings))

    print("== diff sign/magnitude correctness ==")
    r = check_glaze_body_compatibility(70.0, 55.0)
    check("diff = glaze_coe - body_coe", r.diff == 15.0, str(r.diff))

    print("== threshold boundary is inclusive on the 'low' side ==")
    r = check_glaze_body_compatibility(65.0, 65.0 - MODERATE_MISMATCH_THRESHOLD)
    check(
        "diff exactly at MODERATE_MISMATCH_THRESHOLD counts as low risk (<=, not <)",
        r.risk_zone == "low",
        r.risk_zone,
    )

    print("== source-caveat warning always present when a body is selected ==")
    r = check_glaze_body_compatibility(65.0, 65.0)
    check(
        "caveat about estimate-of-an-estimate always included",
        any("real fired test" in w for w in r.warnings),
    )

    print("== a measured glaze COE is not called an estimate ==")
    r = check_glaze_body_compatibility(90.0, 60.0, coe_is_estimate=False)
    check("the measured value still predicts crazing", r.risk_zone == "high" and r.direction == "crazing")
    check("the caveat still asks for a fired test", any("real fired test" in w for w in r.warnings))
    check(
        "the caveat does not call a measured value an estimate",
        not any("itself an estimate" in w for w in r.warnings),
        str(r.warnings),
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

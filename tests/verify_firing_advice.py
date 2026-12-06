#!/usr/bin/env python3
"""
Validation suite for core/chemistry/advice.py.

The module turns a firing test's recorded defects (plus the glaze/body COE
comparison, when one exists) into ranked suggestions. Everything here is
constructed in-line -- no database, no Qt -- because the module is pure.

Run: python tests/verify_firing_advice.py
Exits non-zero on any failed check.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.chemistry.advice import SEVERITIES, firing_advice
from core.chemistry.coe import COEResult
from core.chemistry.compatibility import check_glaze_body_compatibility

PASS: list[str] = []
FAIL: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> None:
    if condition:
        PASS.append(name)
    else:
        FAIL.append(f"{name}" + (f" -- {detail}" if detail else ""))


def run() -> bool:
    # ===================================================================
    # Crazing / shivering: the two COE-mismatch failures
    # ===================================================================
    print("== firing_advice: crazing / shivering ==")

    crazing_compat = check_glaze_body_compatibility(90.0, 78.0)  # diff +12, crazing risk
    crazing = firing_advice(["Crazing"], crazing_compat)
    first = crazing.suggestions[0]
    check("crazing with a positive COE difference is a high-severity suggestion", first.severity == "high", first.severity)
    check("crazing advice names lowering the glaze's expansion", "expansion" in first.title.lower(), first.title)
    check("crazing advice points at silica vs. flux balance", "silica" in first.detail.lower())
    check("crazing advice says the COE figure is an estimate", "estimate" in first.detail.lower())

    shivering_compat = check_glaze_body_compatibility(78.0, 90.0)  # diff -12
    shivering = firing_advice(["Shivering"], shivering_compat)
    shivering_first = shivering.suggestions[0]
    check("shivering with a negative COE difference is a high-severity suggestion", shivering_first.severity == "high")
    check("shivering advice names raising expansion", "raise the glaze's expansion" in shivering_first.title.lower(), shivering_first.title)
    check("shivering advice warns that flaking is a safety issue", "safety" in shivering_first.detail.lower())

    no_body = firing_advice(["Crazing"], None)
    check(
        "crazing without a body asks for the body",
        any("body" in s.title.lower() for s in no_body.suggestions),
        str([s.title for s in no_body.suggestions]),
    )
    check("crazing without a body makes no high-severity claim", all(s.severity != "high" for s in no_body.suggestions))

    unknown_body = check_glaze_body_compatibility(90.0, None)
    check(
        "crazing with a body whose COE is unknown also asks for the body",
        any("body" in s.title.lower() for s in firing_advice(["Crazing"], unknown_body).suggestions),
    )

    below_body_crazing = firing_advice(["Crazing"], check_glaze_body_compatibility(78.0, 90.0))
    check(
        "crazing that contradicts the estimate is not answered with a high-severity fix",
        all(s.severity != "high" for s in below_body_crazing.suggestions),
    )
    check(
        "crazing that contradicts the estimate blames the estimate/application",
        any("estimate" in s.detail.lower() or "application" in s.detail.lower() for s in below_body_crazing.suggestions),
    )

    # ===================================================================
    # Application/firing defects that are not COE mismatches
    # ===================================================================
    print("== firing_advice: pinholing / crawling / custom ==")

    pinholing = firing_advice(["Pinholing"], crazing_compat)
    check(
        "pinholing advice mentions the firing schedule",
        any("bisque" in s.detail.lower() or "hold" in s.detail.lower() for s in pinholing.suggestions),
    )
    check(
        "pinholing advice mentions application thickness or slip gravity",
        any("thinner" in s.detail.lower() or "specific gravity" in s.detail.lower() for s in pinholing.suggestions),
    )

    crawling = firing_advice(["Crawling"], crazing_compat)
    check("crawling advice mentions a thinner application", any("thinner" in s.detail.lower() for s in crawling.suggestions))
    check("crawling advice mentions a cleaner bisque", any("bisque" in s.detail.lower() for s in crawling.suggestions))

    custom = firing_advice(["Other: slight orange peel"], None)
    check(
        "an 'Other:' defect is carried through with its text",
        any("orange peel" in (s.title + s.detail).lower() for s in custom.suggestions),
    )
    check("an 'Other:' defect is not turned into a formulation change", all(s.severity != "high" for s in custom.suggestions))

    # ===================================================================
    # Contradictions and clean firings
    # ===================================================================
    print("== firing_advice: contradictions and clean firings ==")

    both = firing_advice(["Crazing", "Shivering"], crazing_compat)
    check(
        "crazing and shivering together are flagged as contradictory",
        any("both" in s.title.lower() for s in both.suggestions),
        str([s.title for s in both.suggestions]),
    )
    check("contradictory records get no confident formulation fix", all(s.severity != "high" for s in both.suggestions))

    clean_mismatch = firing_advice([], crazing_compat)
    check(
        "a clean tile with an estimated mismatch still surfaces the risk",
        any("fit risk" in s.title.lower() for s in clean_mismatch.suggestions),
        str([s.title for s in clean_mismatch.suggestions]),
    )
    check("a clean tile with an estimated mismatch is not high severity", all(s.severity != "high" for s in clean_mismatch.suggestions))

    clean_fit = firing_advice([], check_glaze_body_compatibility(90.0, 88.0))  # diff 2, low risk
    check(
        "a clean tile that fits its body gets exactly one info suggestion",
        len(clean_fit.suggestions) == 1 and clean_fit.suggestions[0].severity == "info",
        str([(s.title, s.severity) for s in clean_fit.suggestions]),
    )

    empty = firing_advice([], None)
    check("no defects and no body still yields advice", len(empty.suggestions) >= 1)
    check(
        "no defects and no body says a body is needed for a fit check",
        any("body" in s.title.lower() for s in empty.suggestions),
    )
    check("every result carries the starting-points caveat", any("starting points" in n.lower() for n in empty.notes))

    running = firing_advice(["Running"], None)
    check(
        "an unmatched defect is listed for a human instead of guessed at",
        any("human" in s.title.lower() for s in running.suggestions),
        str([s.title for s in running.suggestions]),
    )

    # ===================================================================
    # Ordering, shape, and the optional COEResult
    # ===================================================================
    print("== firing_advice: ordering and shape ==")

    mixed = firing_advice(["Crazing", "Pinholing", "Other: cut edge"], crazing_compat)
    severities = [s.severity for s in mixed.suggestions]
    rank = {"high": 0, "medium": 1, "info": 2}
    check("every suggestion uses one of the three severities", all(sev in SEVERITIES for sev in severities), str(severities))
    check(
        "suggestions are ordered high -> medium -> info",
        [rank[sev] for sev in severities] == sorted(rank[sev] for sev in severities),
        str(severities),
    )
    check("every suggestion has a non-empty title and detail", all(s.title.strip() and s.detail.strip() for s in mixed.suggestions))
    check("the crazing fix still ranks first in a mixed result", severities[0] == "high")
    check("the notes explain the estimate's limits", any("estimate" in n.lower() for n in mixed.notes))
    check(
        "a three-argument call with no COEResult still works",
        firing_advice(["Crazing"], crazing_compat, None).suggestions[0].severity == "high",
    )

    boron_coe = COEResult(
        coe_x10_6_per_c=6.5,
        coe_x10_7_per_c=65.0,
        warnings=["UMF B2O3 is 0.45 (flux=1 basis), a high-boron glaze."],
    )
    with_coe = firing_advice(["Crazing"], crazing_compat, boron_coe)
    check(
        "a high-boron COE caveat is repeated in the notes",
        any("boron" in n.lower() for n in with_coe.notes),
        str(with_coe.notes),
    )
    check("supplying a COEResult does not change the ranking", with_coe.suggestions[0].severity == "high")

    lithium_coe = COEResult(
        coe_x10_6_per_c=6.5,
        coe_x10_7_per_c=65.0,
        warnings=["UMF Li2O is 9.0% of flux, above the linear range."],
    )
    lithium_crazing = firing_advice(["Crazing"], check_glaze_body_compatibility(78.0, 90.0), lithium_coe)
    check(
        "a high-lithium caveat is mentioned when crazing contradicts the estimate",
        any("lithium" in s.detail.lower() for s in lithium_crazing.suggestions),
        str([s.detail for s in lithium_crazing.suggestions]),
    )

    print()
    print(f"{len(PASS)} passed, {len(FAIL)} failed")
    if FAIL:
        print("\nFAILURES:")
        for failure in FAIL:
            print(f"  - {failure}")
    return len(FAIL) == 0


if __name__ == "__main__":
    sys.exit(0 if run() else 1)

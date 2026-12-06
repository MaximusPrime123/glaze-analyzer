"""
Validation suite for core/chemistry/reference_data.py and the two places
that depend on its tables beyond the plain oxide path:

  - coe.py's colorant/opacifier note: the factors table treats every
    minor oxide as contributing 0 to expansion, and that simplification is
    only honest if the result says so when it matters.
  - umf.py's compound split: a data sheet that quotes zircon as ZrSiO4
    (rather than ZrO2 + SiO2) must still put its zirconium and silica into
    the UMF, not drop the whole analysis as one unknown "oxide".

Pure logic, no Qt, no database. Materials are built in-line so the oxide
analyses are exact and the expected numbers can be checked by hand.

Run: python tests/verify_reference_data.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.models import Material
from core.chemistry import reference_data as ref
from core.chemistry.umf import compute_umf
from core.chemistry.coe import estimate_coe

PASS: list[str] = []
FAIL: list[str] = []


def check(name: str, condition: bool, detail: str = ""):
    if condition:
        PASS.append(name)
    else:
        FAIL.append(f"{name}" + (f" -- {detail}" if detail else ""))


def approx(a: float, b: float, tol: float) -> bool:
    return abs(a - b) <= tol


def mat(material_id: int, name: str, analysis: dict[str, float]) -> Material:
    return Material(id=material_id, name=name, oxide_analysis=analysis)


# A simple cone-6-ish base, with exact analyses so UMF values are hand-checkable.
FELDSPAR = {"K2O": 10.0, "Na2O": 3.0, "Al2O3": 18.0, "SiO2": 69.0}
SILICA = {"SiO2": 100.0}
WHITING = {"CaO": 100.0}


def run():
    # ===================================================================
    # Molecular weights / compound definition
    # ===================================================================
    print("== zircon: molecular weights and the compound split table ==")

    zr_mw = ref.MOLECULAR_WEIGHTS["ZrO2"]
    si_mw = ref.MOLECULAR_WEIGHTS["SiO2"]
    zircon_mw = ref.MOLECULAR_WEIGHTS["ZrSiO4"]

    check(
        "ZrSiO4's molecular weight equals ZrO2 + SiO2",
        approx(zircon_mw, zr_mw + si_mw, 0.01),
        f"{zircon_mw} vs {zr_mw + si_mw}",
    )
    check(
        "ZrO2's molecular weight matches the standard atomic weights",
        approx(zr_mw, 123.22, 0.01),
        str(zr_mw),
    )

    fractions = ref.COMPOUND_OXIDE_COMPONENTS["ZrSiO4"]
    check(
        "the ZrSiO4 split fractions sum to 1.0",
        approx(sum(fractions.values()), 1.0, 1e-12),
        str(fractions),
    )
    check(
        "the split is by mass: ~67% ZrO2, ~33% SiO2",
        approx(fractions["ZrO2"], 0.6722, 5e-4) and approx(fractions["SiO2"], 0.3278, 5e-4),
        str(fractions),
    )

    # ===================================================================
    # Classification tables stay consistent with each other
    # ===================================================================
    print("== classification tables ==")

    check(
        "ZrSiO4 is not classified as an oxide",
        "ZrSiO4" not in ref.ALL_CLASSIFIED_OXIDES,
        "it is a compound; umf.py splits it first",
    )
    check(
        "every oxide class has a molecular weight",
        (ref.FLUX_OXIDES | ref.R2O3_OXIDES | ref.RO2_OXIDES | ref.MINOR_OXIDES)
        <= set(ref.MOLECULAR_WEIGHTS),
        str(sorted((ref.FLUX_OXIDES | ref.R2O3_OXIDES | ref.RO2_OXIDES | ref.MINOR_OXIDES) - set(ref.MOLECULAR_WEIGHTS))),
    )
    check(
        "the COE zero-contribution set is exactly the minor-oxide class",
        set(ref.COE_ZERO_CONTRIBUTION_OXIDES) == set(ref.MINOR_OXIDES),
        str(sorted(set(ref.MINOR_OXIDES) ^ set(ref.COE_ZERO_CONTRIBUTION_OXIDES))),
    )

    # ===================================================================
    # umf.py: a ZrSiO4 analysis behaves like its oxide split
    # ===================================================================
    print("== umf: zircon quoted as ZrSiO4 vs as its oxides ==")

    feldspar = mat(1, "Feldspar", FELDSPAR)
    as_compound = mat(2, "Zircon (quoted as ZrSiO4)", {"ZrSiO4": 100.0})
    as_oxides = mat(
        3,
        "Zircon (quoted as oxides)",
        {"ZrO2": fractions["ZrO2"] * 100.0, "SiO2": fractions["SiO2"] * 100.0},
    )

    compound_umf = compute_umf([(feldspar, 90.0), (as_compound, 10.0)])
    split_umf = compute_umf([(feldspar, 90.0), (as_oxides, 10.0)])

    check(
        "a ZrSiO4 analysis raises no unrecognized-oxide warning",
        not any("Unrecognized" in w for w in compound_umf.warnings),
        str(compound_umf.warnings),
    )
    check(
        "the compound form contributes real zirconium to RO2",
        compound_umf.ro2.get("ZrO2", 0.0) > 0,
        str(compound_umf.ro2),
    )
    check(
        "zircon as ZrSiO4 gives the same ZrO2 UMF as its oxide split",
        approx(compound_umf.ro2["ZrO2"], split_umf.ro2["ZrO2"], 1e-9),
        f"{compound_umf.ro2['ZrO2']} vs {split_umf.ro2['ZrO2']}",
    )
    check(
        "zircon as ZrSiO4 gives the same SiO2 UMF as its oxide split",
        approx(compound_umf.ro2["SiO2"], split_umf.ro2["SiO2"], 1e-9),
        f"{compound_umf.ro2['SiO2']} vs {split_umf.ro2['SiO2']}",
    )

    # A genuinely unknown key must still be reported, not silently kept.
    historic = mat(4, "Feldspar (old KNaO analysis)", {**FELDSPAR, "KNaO": 11.0})
    historic_umf = compute_umf(
        [(historic, 50.0), (mat(5, "Silica", SILICA), 25.0), (mat(6, "Whiting", WHITING), 25.0)]
    )
    check(
        "an unknown oxide key still warns and is left out",
        any("Unrecognized" in w and "KNaO" in w for w in historic_umf.warnings)
        and "KNaO" not in historic_umf.fired_oxide_wt_pct,
        str(historic_umf.warnings),
    )

    # ===================================================================
    # coe.py: the colorant/opacifier note
    # ===================================================================
    print("== coe: colorant/opacifier note ==")

    base_umf = compute_umf(
        [(mat(7, "Feldspar", FELDSPAR), 50.0), (mat(8, "Silica", SILICA), 25.0), (mat(9, "Whiting", WHITING), 25.0)]
    )
    base_coe = estimate_coe(base_umf)
    check(
        "a plain glaze gets no colorant/opacifier note",
        not any("colorant/opacifier" in w for w in base_coe.warnings),
        str(base_coe.warnings),
    )
    check(
        "a plain glaze still carries the standard estimate disclaimer",
        any("ESTIMATE" in w for w in base_coe.warnings),
        str(base_coe.warnings),
    )

    tin_umf = compute_umf(
        [
            (mat(10, "Feldspar", FELDSPAR), 45.0),
            (mat(11, "Silica", SILICA), 25.0),
            (mat(12, "Whiting", WHITING), 25.0),
            (mat(13, "Tin Oxide", {"SnO2": 100.0}), 5.0),
        ]
    )
    tin_coe = estimate_coe(tin_umf)
    check(
        "a 5% tin glaze is told the opacifier is left out of the COE",
        any("colorant/opacifier" in w for w in tin_coe.warnings),
        str(tin_coe.warnings),
    )
    check(
        "that note names the oxide and its as-fired share",
        any("SnO2 5.0%" in w for w in tin_coe.warnings),
        str(tin_coe.warnings),
    )

    trace_umf = compute_umf(
        [
            (mat(14, "Feldspar", FELDSPAR), 49.6),
            (mat(15, "Silica", SILICA), 25.0),
            (mat(16, "Whiting", WHITING), 25.0),
            (mat(17, "Cobalt Oxide", {"CoO": 100.0}), 0.4),
        ]
    )
    trace_coe = estimate_coe(trace_umf)
    check(
        "a trace colorant below the note threshold stays quiet",
        not any("colorant/opacifier" in w for w in trace_coe.warnings),
        str(trace_coe.warnings),
    )

    # ===================================================================
    # Report
    # ===================================================================
    print()
    print(f"{len(PASS)} passed, {len(FAIL)} failed")
    if FAIL:
        print("\nFAILURES:")
        for failure in FAIL:
            print(f"  - {failure}")
    return len(FAIL) == 0


if __name__ == "__main__":
    sys.exit(0 if run() else 1)

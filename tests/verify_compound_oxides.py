"""
Validation suite for core/chemistry/compound_oxides.py: the raw-material to
oxide/LOI conversions.

The numbers here are checked against the formula's own arithmetic (atomic
weights), not against the module's output, so a mistake in the module shows up
as a failure rather than being baked into the expectations. Getting these wrong
is not cosmetic: a compound entered as 100% of one oxide inflates that oxide
and drops the CO2/water that actually leaves in the kiln.

Run: python tests/verify_compound_oxides.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.chemistry.compound_oxides import (
    COMPOUNDS,
    analysis_from_compound,
    compound_names,
    parse_compound,
)

PASS: list[str] = []
FAIL: list[str] = []


def check(name: str, condition: bool, detail: str = ""):
    if condition:
        PASS.append(name)
    else:
        FAIL.append(name + (f" -- {detail}" if detail else ""))


def close(a: float, b: float, tol: float = 0.05) -> bool:
    return abs(a - b) <= tol


def run():
    print("== every compound is internally consistent ==")
    check("the table has the expected raw materials", len(COMPOUNDS) >= 16, str(len(COMPOUNDS)))
    for compound in COMPOUNDS:
        total = sum(compound.oxides.values()) + compound.loi
        check(f"{compound.name}: oxides + LOI sum to 100%", close(total, 100.0, 0.01), f"{total:.4f}")
        check(f"{compound.name}: has a formula recorded", bool(compound.formula.strip()))
        check(f"{compound.name}: no negative oxide", all(v > 0 for v in compound.oxides.values()))

    print("== known breakdowns ==")
    whiting = parse_compound("CaCO3")
    check("CaCO3 resolves to whiting", whiting is not None and whiting.name == "Whiting")
    check("whiting yields 56.03% CaO", whiting is not None and close(whiting.oxides["CaO"], 56.03), str(whiting.oxides if whiting else None))
    check("whiting's LOI is the CO2 (~43.97%)", whiting is not None and close(whiting.loi, 43.97, 0.1), str(whiting.loi if whiting else None))

    dolomite = parse_compound("CaMg(CO3)2")
    check("dolomite yields ~30.4% CaO", dolomite is not None and close(dolomite.oxides["CaO"], 30.41, 0.1))
    check("dolomite yields ~21.9% MgO", dolomite is not None and close(dolomite.oxides["MgO"], 21.86, 0.1))
    check("dolomite's LOI is ~47.7%", dolomite is not None and close(dolomite.loi, 47.73, 0.2))

    boric = parse_compound("H3BO3")
    check("boric acid yields ~56.3% B2O3", boric is not None and close(boric.oxides["B2O3"], 56.30, 0.2))

    zircon = parse_compound("ZrSiO4")
    check("zircon yields ~67.2% ZrO2", zircon is not None and close(zircon.oxides["ZrO2"], 67.22, 0.2))
    check("zircon yields ~32.8% SiO2", zircon is not None and close(zircon.oxides["SiO2"], 32.78, 0.2))

    kaolin = parse_compound("kaolin")
    check("kaolin yields ~39.5% Al2O3", kaolin is not None and close(kaolin.oxides["Al2O3"], 39.50, 0.2))
    check("kaolin yields ~46.5% SiO2", kaolin is not None and close(kaolin.oxides["SiO2"], 46.55, 0.2))
    check("kaolin's LOI is ~14.0%", kaolin is not None and close(kaolin.loi, 13.96, 0.2))

    talc = parse_compound("Talc")
    check("talc yields ~31.9% MgO", talc is not None and close(talc.oxides["MgO"], 31.88, 0.2))
    check("talc yields ~63.4% SiO2", talc is not None and close(talc.oxides["SiO2"], 63.37, 0.2))
    check("talc's LOI is ~4.8%", talc is not None and close(talc.loi, 4.75, 0.1))

    wollastonite = parse_compound("CaSiO3")
    check("wollastonite yields ~48.3% CaO", wollastonite is not None and close(wollastonite.oxides["CaO"], 48.28, 0.1))

    borax = parse_compound("Na2B4O7·10H2O")
    check("borax yields ~36.5% B2O3", borax is not None and close(borax.oxides["B2O3"], 36.51, 0.2))
    check("borax yields ~16.3% Na2O", borax is not None and close(borax.oxides["Na2O"], 16.25, 0.2))
    check("borax's LOI is its water (~47.2%)", borax is not None and close(borax.loi, 47.24, 0.2))

    zinc = parse_compound("ZnO")
    check("an oxide sold as itself has no LOI", zinc is not None and zinc.loi == 0.0 and close(zinc.oxides["ZnO"], 100.0, 0.001))

    print("== parsing ==")
    check("name matches case-insensitively", parse_compound("WHITING") is not None)
    check("formula matches case-insensitively", parse_compound("caco3") is not None)
    check("formula tolerates spaces", parse_compound("Na2B4O7 10H2O") is not None)
    check("formula tolerates unicode subscripts", parse_compound("CaCO₃") is not None)
    check("an unknown name returns None", parse_compound("unobtainium") is None)
    check("empty text returns None", parse_compound("   ") is None)
    check("compound_names stays in sync with COMPOUNDS", compound_names() == [c.name for c in COMPOUNDS])

    print("== scaling ==")
    oxides, loi = analysis_from_compound(whiting, 25.0)
    check("25% whiting gives 14.01% CaO", close(oxides["CaO"], 14.007, 0.01), str(oxides))
    check("25% whiting gives 10.99% LOI", close(loi, 10.993, 0.01), str(loi))
    check(
        "scaling is linear (100% is four times 25%)",
        close(analysis_from_compound(whiting, 100.0)[0]["CaO"], 4 * oxides["CaO"], 0.001),
    )
    zero_oxides, zero_loi = analysis_from_compound(whiting, 0.0)
    check("zero amount gives no oxides and no LOI", zero_oxides["CaO"] == 0.0 and zero_loi == 0.0)
    try:
        analysis_from_compound(whiting, -1.0)
        raised = False
    except ValueError:
        raised = True
    check("a negative amount is refused", raised)

    check("summary names the oxide and the LOI", "CaO" in whiting.summary() and "LOI" in whiting.summary())

    print()
    print(f"{len(PASS)} passed, {len(FAIL)} failed")
    if FAIL:
        print("\nFAILURES:")
        for failure in FAIL:
            print(f"  - {failure}")
    return len(FAIL) == 0


if __name__ == "__main__":
    sys.exit(0 if run() else 1)

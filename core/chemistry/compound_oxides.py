"""
Raw materials entered as compounds rather than oxides.

Supplier data sheets and potters' notebooks often quote a material the way it
is bought -- whiting as CaCO3, dolomite as the double carbonate, borax with its
water of crystallisation -- while this app's chemistry engine only understands
oxide weight percentages. Typing such a figure straight into the oxide table
would put the whole compound's mass against "CaO" and throw away the CO2 that
leaves in the kiln, which inflates the calcium and quietly unbalances every
analysis that uses it.

So each compound here carries the oxide breakdown it becomes after firing,
derived from its own formula and the same IUPAC atomic weights the rest of the
engine uses (core.chemistry.reference_data.MOLECULAR_WEIGHTS). The percentages
of a compound's `oxides` plus its `loi` sum to 100 by construction, and
analysis_from_compound() scales that breakdown to whatever weight the user is
entering.

Deliberately not here: materials sold under a name whose chemistry varies by
supplier (Gerstley borate, wood ash, frits). Those have no honest single
formula, and inventing one would be worse than asking for the analysis.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from core.chemistry.reference_data import MOLECULAR_WEIGHTS

# The parts of a raw material that leave as gas and never enter the glass.
# Carbonates release CO2; hydroxides and hydrated salts release water. Both are
# reported together as LOI. Standard IUPAC molecular weights.
VOLATILE_MOLECULAR_WEIGHTS: dict[str, float] = {
    "CO2": 44.009,
    "H2O": 18.015,
}


@dataclass(frozen=True)
class Compound:
    """A raw material and the oxides it yields after firing.

    `oxides` are weight percentages of the fired material (summing with `loi`
    to 100), not fractions of the raw compound. `loi` is the loss on ignition
    in the same percentage basis.
    """

    name: str
    formula: str
    oxides: dict[str, float] = field(default_factory=dict)
    loi: float = 0.0

    def summary(self) -> str:
        """One-line breakdown for a picker tooltip, e.g. 'CaO 56.0 / LOI 44.0'."""
        parts = [f"{oxide} {pct:.1f}" for oxide, pct in self.oxides.items()]
        if self.loi:
            parts.append(f"LOI {self.loi:.1f}")
        return " / ".join(parts)


def _from_counts(
    name: str,
    formula: str,
    oxide_counts: dict[str, int],
    volatiles: dict[str, int] | None = None,
) -> Compound:
    """Build a Compound from a formula's oxide and volatile counts.

    Working from counts rather than hand-written percentages means the mass
    fractions are always internally consistent (they are normalized at the
    end) and the arithmetic can be checked against the formula on the label.
    """
    masses = {
        oxide: count * MOLECULAR_WEIGHTS[oxide]
        for oxide, count in oxide_counts.items()
    }
    volatile_mass = sum(
        count * VOLATILE_MOLECULAR_WEIGHTS[species]
        for species, count in (volatiles or {}).items()
    )
    total = sum(masses.values()) + volatile_mass
    if total <= 0:
        raise ValueError(f"{name}: no mass in its formula")

    oxides = {oxide: mass / total * 100.0 for oxide, mass in masses.items()}
    loi = volatile_mass / total * 100.0
    return Compound(name=name, formula=formula, oxides=oxides, loi=loi)


COMPOUNDS: list[Compound] = [
    _from_counts("Whiting", "CaCO3", {"CaO": 1}, {"CO2": 1}),
    _from_counts("Magnesite", "MgCO3", {"MgO": 1}, {"CO2": 1}),
    _from_counts("Dolomite", "CaMg(CO3)2", {"CaO": 1, "MgO": 1}, {"CO2": 2}),
    _from_counts("Barium carbonate", "BaCO3", {"BaO": 1}, {"CO2": 1}),
    _from_counts("Strontium carbonate", "SrCO3", {"SrO": 1}, {"CO2": 1}),
    _from_counts("Lithium carbonate", "Li2CO3", {"Li2O": 1}, {"CO2": 1}),
    _from_counts("Soda ash", "Na2CO3", {"Na2O": 1}, {"CO2": 1}),
    _from_counts("Pearl ash", "K2CO3", {"K2O": 1}, {"CO2": 1}),
    _from_counts("Borax", "Na2B4O7\u00b710H2O", {"Na2O": 1, "B2O3": 2}, {"H2O": 10}),
    _from_counts("Boric acid", "H3BO3", {"B2O3": 1}, {"H2O": 3}),
    _from_counts("Zinc oxide", "ZnO", {"ZnO": 1}),
    _from_counts("Titanium dioxide", "TiO2", {"TiO2": 1}),
    _from_counts("Zircon", "ZrSiO4", {"ZrO2": 1, "SiO2": 1}),
    _from_counts("Kaolin", "Al2O3\u00b72SiO2\u00b72H2O", {"Al2O3": 1, "SiO2": 2}, {"H2O": 2}),
    _from_counts("Talc", "Mg3Si4O10(OH)2", {"MgO": 3, "SiO2": 4}, {"H2O": 1}),
    _from_counts("Wollastonite", "CaSiO3", {"CaO": 1, "SiO2": 1}),
]


def _normalize(text: str) -> str:
    """Fold a name or formula for matching: case, spaces, middots, subscripts.

    A user pastes "Na2B4O7·10H2O" or types "na2b4o7 10h2o"; both should find
    borax, so separators and case stop mattering. Subscript digits (from a data
    sheet) fold to plain digits.
    """
    folded = (text or "").strip().lower()
    for separator in ("\u00b7", "\u2022", "*", "\u2219"):
        folded = folded.replace(separator, "")
    for subscript, digit in zip("\u2080\u2081\u2082\u2083\u2084\u2085\u2086\u2087\u2088\u2089", "0123456789"):
        folded = folded.replace(subscript, digit)
    return "".join(folded.split())


def parse_compound(text: str) -> Compound | None:
    """The compound a name or formula refers to, or None.

    Matches the display name first, then the formula, both normalized. Nothing
    fuzzy: a wrong guess here would silently corrupt an analysis, which is
    exactly what this module exists to prevent.
    """
    needle = _normalize(text)
    if not needle:
        return None
    for compound in COMPOUNDS:
        if _normalize(compound.name) == needle:
            return compound
    for compound in COMPOUNDS:
        if _normalize(compound.formula) == needle:
            return compound
    return None


def analysis_from_compound(compound: Compound, weight_percent: float) -> tuple[dict[str, float], float]:
    """The oxide analysis and LOI of `weight_percent` of `compound`.

    Both scale linearly with the amount entered: 100% of whiting gives 56.03%
    CaO and 43.97% LOI; 25% of it gives a quarter of each. Raises ValueError
    for a negative amount; zero is allowed and returns empty oxides with 0 LOI
    (a row the caller can ignore).
    """
    if weight_percent < 0:
        raise ValueError("weight_percent must not be negative")
    scale = weight_percent / 100.0
    oxides = {oxide: pct * scale for oxide, pct in compound.oxides.items()}
    return oxides, compound.loi * scale


def compound_names() -> list[str]:
    """Display order for the picker."""
    return [compound.name for compound in COMPOUNDS]

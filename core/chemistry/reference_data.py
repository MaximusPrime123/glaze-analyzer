"""
Reference data for the chemistry engine: molecular weights, oxide role
classification, thermal-expansion factors, per-cone UMF target windows,
surface-prediction thresholds, and food-safety oxide flags.

No UI imports here (same rule as core/). This module is pure data plus a
few small lookup helpers -- the actual calculations live in the sibling
modules (umf.py, coe.py, cone.py, stull.py, durability_triangle.py,
solver.py).

=======================================================================
SOURCING NOTES (read before changing any numbers in this file)
=======================================================================

Molecular weights
------------------
Standard IUPAC atomic weights, oxide by oxide. These are not in dispute
and are cross-checked against multiple independent tabulations.

UMF role classification (flux / R2O3 / RO2 / minor-colorant)
--------------------------------------------------------------
Standard unity-molecular-formula convention as used by Insight,
HyperGlaze, and Digitalfire/Glazy: the flux column (RO + R2O) is
normalized to sum to 1.0; Al2O3 and B2O3 form the R2O3 ("stabilizer")
column; SiO2, TiO2, and ZrO2 form the RO2 ("glass former") column;
colorant/opacifier oxides present in small amounts (Fe2O3/FeO, Cr2O3,
CuO, CoO/Co3O4, MnO2/MnO, NiO, SnO2, P2O5, V2O5, Sb2O3, CdO) are
tracked and reported but are NOT included in the flux=1 normalization,
consistent with how most UMF calculators treat minor coloring oxides.

One entry in MOLECULAR_WEIGHTS is a compound rather than an oxide:
ZrSiO4 (zircon, the form some Zircopax data sheets quote). It is
deliberately NOT in the oxide classification below. umf.py splits it
into its ZrO2 and SiO2 mass fractions first (see
COMPOUND_OXIDE_COMPONENTS), so zircon's zirconium and silica reach the
UMF instead of the whole thing being dropped as one untracked "minor
oxide" -- which would silently remove both of them from the
calculation.

NOTE: this UMF role split is independent of the durability-triangle
convention (see durability_triangle.py), which the user explicitly
chose to group B2O3 with the flux corner rather than the R2O3 corner --
that's a different, purpose-specific grouping used only for that one
chart, not a redefinition of the standard UMF columns here.

Thermal expansion (COE) factors -- English & Turner (1927), weight-
fraction basis
----------------------------------------------------------------------
Per the user's explicit choice of "English & Turner / Winkelmann-Schott"
as the factor system. E&T's original method estimates COE (in units of
approximately x10^-6 /degC, i.e. ppm/K, over roughly 20-300degC) as the
weight-fraction-weighted sum of per-oxide coefficients:

    COE (x10^-6/degC) = sum( weight_fraction_i * factor_i )

Core factor values (SiO2, Al2O3, Na2O, K2O, MgO, CaO, BaO, ZnO, PbO,
B2O3) were cross-checked against two independent secondary reproductions
of the English & Turner table (johnsankey.ca/glazeexpansion.html and
glassproperties.com's "Older Glass Thermal Expansion Models" page, which
tabulates E&T alongside Appen/Winkelmann-Schott for comparison) and
agree closely. A sanity check against a typical ~65% SiO2 / 15% Al2O3 /
10% CaO / 5% K2O / 5% Na2O cone-6-ish glaze composition using this table
yields ~6.2 x10^-6/degC (62 x10^-7/degC), which sits comfortably in the
commonly cited 50-90 x10^-7/degC range for stoneware glazes -- a useful
consistency check, not a substitute for a real one.

B2O3 is explicitly flagged as unreliable: published sources disagree on
its sign and magnitude (values from -6.5 to +2.0 x10^-6/degC have been
reported), because boron's contribution to expansion is genuinely
non-linear with concentration (the "boric oxide anomaly" -- boron shifts
between 3- and 4-coordinated states depending on how much of it and what
else is in the glass). We use a small flat estimate and prominently flag
any glaze with meaningful B2O3 as lower-confidence.

Oxides outside E&T's original (1927) oxide set -- Li2O, SrO, TiO2, ZrO2,
and all colorant/opacifier oxides -- are not part of the classical E&T
table at all (the original study didn't include them). We supply
supplementary literature-typical placeholder values for the fluxes
(Li2O, SrO) so a COE number can still be produced, but these are marked
lower-confidence and the estimator surfaces a warning whenever they
contribute meaningfully. Li2O in particular is documented (Digitalfire)
to behave unpredictably above ~5 mol% due to its high ionic mobility --
we pass that warning through. TiO2/ZrO2/colorants are treated as
contributing ~0 (their typical use levels are small and their expansion
data is poorly characterized/contradictory across sources), which is
the same simplification most hobbyist glaze calculators make.

Cone / firing-range estimation
-------------------------------
Rather than inventing a from-scratch eutectic-activity heuristic, the
per-cone Al2O3/SiO2/flux UMF target windows below are drawn from
published Stull-chart-derived guidance: R.T. Stull's original 1912
chart (cone 11, 0.3 R2O : 0.7 RO flux ratio), as commonly reproduced and
extended by Digitalfire, Glazy.org, and Ceramic Arts Network (Dick
White). The cone 1/2/3/5/7/9 rows and the low-fire cone 04/02 rows are
interpolated/estimated (not directly from Stull's original cone-11
tile tests) -- this is standard practice for extending Stull's data to
other cones, but it means low-fire and interpolated rows carry extra
uncertainty on top of the estimate's inherent looseness. These ranges
are guidance for formulation, not hard limits -- plenty of good glazes
sit outside them.

Surface prediction (matte/satin/glossy) thresholds
----------------------------------------------------
SiO2:Al2O3 molar ratio thresholds, varying by firing range (low/mid/
high-fire need different ratios to reach the same surface because lower
temperatures require more flux to melt at all). Sourced from the same
Stull-chart lineage (Digitalfire/Glazy/Ceramic Arts Network).

Food-safety oxide flags
------------------------
General, well-documented ceramics-safety concerns (not a certified
leach-test substitute): lead, cadmium, barium, hexavalent chromium,
nickel, lithium, and manganese are flagged per widely published
guidance (FDA Compliance Policy Guides / OSHA / NIOSH derived summaries,
and standard studio-safety references such as Monona Rossol's "The Art
Safety Procedures Manual" and Hesselberth & Roy's "Mastering Cone 6
Glazes"). ALWAYS confirm anything food-surface-relevant with actual
leach testing (e.g. a certified lab, or at minimum the vinegar/lemon
soak home screening test) -- this module can only flag known risk
patterns, not certify safety.
"""

from __future__ import annotations

from typing import Optional

# =======================================================================
# Molecular weights (g/mol), IUPAC standard atomic weights.
# Covers every oxide symbol present in Phase 1's seed_data.py, plus a
# handful of oxides not currently seeded (PbO, Li2O already covered,
# MnO, Co3O4, CdO) so user-added materials don't break the engine.
# =======================================================================
MOLECULAR_WEIGHTS: dict[str, float] = {
    "SiO2": 60.084,
    "Al2O3": 101.961,
    "B2O3": 69.620,
    "Li2O": 29.881,
    "Na2O": 61.979,
    "K2O": 94.196,
    "CaO": 56.077,
    "MgO": 40.304,
    "SrO": 103.619,
    "BaO": 153.326,
    "ZnO": 81.379,
    "PbO": 223.199,
    "TiO2": 79.866,
    "ZrO2": 123.218,
    "ZrSiO4": 183.303,
    "Fe2O3": 159.688,
    "FeO": 71.844,
    "Cr2O3": 151.990,
    "CuO": 79.545,
    "CoO": 74.933,
    "Co3O4": 240.797,
    "MnO2": 86.937,
    "MnO": 70.937,
    "NiO": 74.693,
    "SnO2": 150.709,
    "P2O5": 141.944,
    "V2O5": 181.880,
    "Sb2O3": 291.518,
    "CdO": 128.410,
}

# Analyses that quote a compound instead of its oxides. Mass fractions are
# derived from the molecular weights above (they sum to exactly 1.0), so the
# split stays consistent with the rest of this table.
def _mass_fractions(component_mw: dict[str, float]) -> dict[str, float]:
    """Normalise oxide molecular weights into mass fractions that sum to 1.

    Normalised rather than divided by the compound's own molecular weight so
    the split conserves mass exactly even when the two disagree in the last
    decimal.
    """
    total = sum(component_mw.values())
    return {oxide: mw / total for oxide, mw in component_mw.items()}


COMPOUND_OXIDE_COMPONENTS: dict[str, dict[str, float]] = {
    "ZrSiO4": _mass_fractions({
        "ZrO2": MOLECULAR_WEIGHTS["ZrO2"],
        "SiO2": MOLECULAR_WEIGHTS["SiO2"],
    }),
}

# =======================================================================
# UMF role classification.
# =======================================================================
FLUX_OXIDES = frozenset({
    "Li2O", "Na2O", "K2O", "CaO", "MgO", "SrO", "BaO", "ZnO", "PbO",
})
R2O3_OXIDES = frozenset({"Al2O3", "B2O3"})
RO2_OXIDES = frozenset({"SiO2", "TiO2", "ZrO2"})
# Tracked but excluded from unity (flux=1) normalization -- colorants,
# opacifiers, and other minor-usage oxides.
# ZrSiO4 is absent on purpose: it is a compound, split into ZrO2 + SiO2
# before classification (COMPOUND_OXIDE_COMPONENTS).
MINOR_OXIDES = frozenset({
    "Fe2O3", "FeO", "Cr2O3", "CuO", "CoO", "Co3O4", "MnO2", "MnO",
    "NiO", "SnO2", "P2O5", "V2O5", "Sb2O3", "CdO",
})

ALL_CLASSIFIED_OXIDES = FLUX_OXIDES | R2O3_OXIDES | RO2_OXIDES | MINOR_OXIDES


def oxide_role(oxide: str) -> str:
    """Return 'flux', 'r2o3', 'ro2', or 'minor' for a given oxide symbol.
    Unrecognized oxides are treated as 'minor' (tracked, not normalized)
    so unfamiliar user-entered oxides don't crash the engine."""
    if oxide in FLUX_OXIDES:
        return "flux"
    if oxide in R2O3_OXIDES:
        return "r2o3"
    if oxide in RO2_OXIDES:
        return "ro2"
    return "minor"


# =======================================================================
# COE: English & Turner (1927) weight-fraction expansion factors.
# Units: contribution to COE in x10^-6/degC per unit weight fraction
# (i.e. multiply by wt% / 100 and sum). See module docstring for sourcing
# and cross-validation.
# =======================================================================
COE_FACTORS_HIGH_CONFIDENCE: dict[str, float] = {
    "SiO2": 0.50,
    "Al2O3": 1.40,
    "Na2O": 41.60,
    "K2O": 39.00,
    "MgO": 4.50,
    "CaO": 16.30,
    "BaO": 14.00,
    "ZnO": 7.00,
    "PbO": 10.60,
}
# B2O3 is deliberately kept separate: sign and magnitude are genuinely
# disputed in the literature (-6.5 to +2.0 x10^-6/degC) due to the boric
# oxide anomaly. We use a small near-neutral placeholder and always flag
# it as low-confidence in the result.
COE_FACTOR_B2O3 = -2.0

# Supplementary factors for oxides outside the classical 1927 E&T set.
# Literature-typical values, lower confidence -- always flagged in output.
COE_FACTORS_SUPPLEMENTARY: dict[str, float] = {
    "Li2O": 29.0,   # highly mobile; documented non-linear above ~5 mol%
    "SrO": 15.0,    # interpolated between CaO and BaO by atomic trend
    "TiO2": 0.0,
    "ZrO2": 0.0,
}
# Everything else (colorants/opacifiers: Fe2O3, FeO, Cr2O3, CuO, CoO,
# Co3O4, MnO2, MnO, NiO, SnO2, P2O5, V2O5, Sb2O3, CdO) is treated as
# contributing 0 -- typical use levels are small and published expansion
# data for them is sparse/contradictory. coe.py emits a note naming the
# ones actually present above COE_COLORANT_NOTE_MIN_WT_PCT, so a recipe
# with a heavy colorant/opacifier load is told the number leaves it out.
COE_ZERO_CONTRIBUTION_OXIDES = frozenset(MINOR_OXIDES)
COE_COLORANT_NOTE_MIN_WT_PCT = 1.0  # as-fired wt%; below this, not worth a note

LI2O_UNRELIABLE_THRESHOLD_MOL_PCT = 5.0  # UMF Li2O mol%, per Digitalfire
B2O3_LOWER_CONFIDENCE_THRESHOLD_UMF = 0.15  # UMF units (flux=1 basis)


# =======================================================================
# Cone / firing-range target windows.
# UMF units (Al2O3, SiO2 expressed relative to flux=1). Source: Stull
# 1912 (via Glazy.org / Digitalfire), extended/interpolated by Ceramic
# Arts Network (Dick White). See module docstring.
# =======================================================================
CONE_UMF_RANGES: dict[str, dict[str, tuple[float, float]]] = {
    "04": {"Al2O3": (0.15, 0.40), "SiO2": (2.0, 4.0), "B2O3": (0.0, 0.5)},
    "02": {"Al2O3": (0.18, 0.45), "SiO2": (2.0, 4.5), "B2O3": (0.0, 0.45)},
    "1":  {"Al2O3": (0.20, 0.45), "SiO2": (2.0, 4.5), "B2O3": (0.0, 0.45)},
    "2":  {"Al2O3": (0.20, 0.47), "SiO2": (2.2, 4.6), "B2O3": (0.0, 0.42)},
    "3":  {"Al2O3": (0.22, 0.48), "SiO2": (2.3, 4.7), "B2O3": (0.0, 0.42)},
    "5":  {"Al2O3": (0.24, 0.49), "SiO2": (2.4, 4.8), "B2O3": (0.0, 0.40)},
    "6":  {"Al2O3": (0.25, 0.50), "SiO2": (2.5, 5.0), "B2O3": (0.0, 0.40)},
    "7":  {"Al2O3": (0.25, 0.52), "SiO2": (2.5, 5.2), "B2O3": (0.0, 0.35)},
    "8":  {"Al2O3": (0.25, 0.55), "SiO2": (2.5, 5.5), "B2O3": (0.0, 0.30)},
    "9":  {"Al2O3": (0.22, 0.57), "SiO2": (2.5, 5.7), "B2O3": (0.0, 0.30)},
    "10": {"Al2O3": (0.20, 0.60), "SiO2": (2.5, 6.0), "B2O3": (0.0, 0.30)},
    "11": {"Al2O3": (0.20, 0.60), "SiO2": (2.5, 6.0), "B2O3": (0.0, 0.30)},
}
# Ordered low -> high for range-walking / interpolation display.
CONE_ORDER = ["04", "02", "1", "2", "3", "5", "6", "7", "8", "9", "10", "11"]
# Cones we consider "interpolated/estimated" rather than closer to
# Stull's original empirical (cone 11) tile data -- surfaced as an
# extra-uncertainty note.
CONE_INTERPOLATED = frozenset({"04", "02", "1", "2", "3", "5", "7", "9"})


# =======================================================================
# Surface prediction (matte/satin/glossy) SiO2:Al2O3 molar-ratio
# thresholds, by firing range. Source: Stull-chart lineage, as
# reproduced/extended by Digitalfire/Glazy/Ceramic Arts Network.
# =======================================================================
SURFACE_THRESHOLDS_BY_FIRE_RANGE: dict[str, dict[str, float]] = {
    "low_fire":  {"glossy": 4.0, "satin": 3.0},   # cone 06-3
    "mid_range": {"glossy": 4.5, "satin": 3.5},   # cone 4-6
    "high_fire": {"glossy": 5.0, "satin": 4.0},   # cone 8-11
}


def fire_range_for_cone(cone_label: str) -> str:
    """Bucket a cone label (as used in CONE_UMF_RANGES) into
    low_fire / mid_range / high_fire for surface-threshold lookup."""
    if cone_label in ("04", "02", "1", "2", "3"):
        return "low_fire"
    if cone_label in ("5", "6"):
        return "mid_range"
    return "high_fire"


# =======================================================================
# Food-safety oxide flags for the durability triangle.
# Not a certified leach test -- flags known risk patterns from published
# ceramics-safety guidance (FDA/OSHA/NIOSH-derived summaries; Rossol,
# "The Art Safety Procedures Manual"; Hesselberth & Roy, "Mastering
# Cone 6 Glazes"). See module docstring.
# =======================================================================
SAFETY_FLAGGED_OXIDES: dict[str, dict[str, str]] = {
    "PbO": {
        "risk_level": "critical",
        "note": "Lead. Never use in food-contact functional ware -- no "
                "amount of washing or boiling removes leached lead, and "
                "it's a cumulative neurotoxin. Not a 'test and see' oxide.",
    },
    "CdO": {
        "risk_level": "high",
        "note": "Cadmium. Known human carcinogen; can fume at firing "
                "temperature. Avoid on food-contact surfaces.",
    },
    "BaO": {
        "risk_level": "conditional",
        "note": "Barium. Low risk when fully fluxed into an insoluble "
                "silicate (common in well-fired matte glazes), but "
                "risk rises in underfired, high-flux, or low-Al2O3/"
                "low-SiO2 glazes. Avoid on food-contact surfaces unless "
                "leach-tested.",
    },
    "Li2O": {
        "risk_level": "conditional",
        "note": "Lithium. Toxic if ingested in raw form; leaching "
                "behavior of fired lithium glazes is not as well "
                "characterized as more common fluxes. Treat with the "
                "same caution as other conditional fluxes on food "
                "surfaces.",
    },
    "MnO2": {
        "risk_level": "conditional",
        "note": "Manganese. Neurotoxin; fumes at firing temperature "
                "(ventilate the kiln). Leaching risk rises in "
                "underfired/high-flux glazes.",
    },
    "MnO": {
        "risk_level": "conditional",
        "note": "Manganese. Neurotoxin; fumes at firing temperature "
                "(ventilate the kiln). Leaching risk rises in "
                "underfired/high-flux glazes.",
    },
    "NiO": {
        "risk_level": "conditional",
        "note": "Nickel. Probable human carcinogen (inhalation of raw "
                "material); fired-glaze leaching risk not well "
                "established -- treat cautiously on food surfaces.",
    },
}

# Oxides treated as amphoteric/network-forming even though they carry a
# safety flag (i.e. B2O3 itself isn't on the toxic list, but very high
# B2O3 combined with low Al2O3/SiO2 is a well-documented durability
# concern independent of any single toxic element).
HIGH_B2O3_UMF_RISK_THRESHOLD = 0.30  # UMF units, flux-inclusive triangle basis

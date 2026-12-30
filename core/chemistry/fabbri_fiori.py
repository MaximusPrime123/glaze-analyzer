"""
Fabbri & Fiori (1985) geochemical ternary position for clay bodies.

The diagram plots three groups that add up to 100% of the analysed oxides:
SiO2, Al2O3, and "other oxides" (Fe2O3 + TiO2 + MgO + CaO + Na2O + K2O and
any other minor oxides present in the analysis). The published diagram is a
truncated triangle: the bottom-left corner is 100% SiO2, the bottom-right is
50% Al2O3 (and 50% SiO2), and the top is 50% other oxides (and 50% SiO2).
Compositions with less than 50% SiO2 fall outside that triangle.

Reference regions (indicative fields, not sharp classification boundaries):
- Red stoneware (Italy) and white stoneware (Germany, England, France):
  ellipses redrawn from the fields shown in Fabbri & Fiori (1985), as
  reproduced by Nkalih Mefire et al. (2018), Clay Minerals 53, Fig. 9.
- Structural ceramic (Cambodia): field around the central Cambodian clays
  reported by Ngun et al. (2011), Applied Clay Science 53, 33-41
  (SiO2 51-57%, Al2O3 about 22%, Fe2O3 5-11%, with the remaining minor
  oxides), normalised to the three diagram components.

The fields overlap slightly and are meant as a guide to where a clay body
lands, not a certified ceramic classification.

No Qt imports: the chemistry and region tests use this module directly.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from core.chemistry.umf import UMFResult, compute_umf

WHITE_STONEWARE = "White stoneware (Germany, England, France)"
RED_STONEWARE = "Red stoneware (Italy)"
STRUCTURAL_CERAMIC = "Structural ceramic (Cambodia)"


@dataclass(frozen=True)
class Region:
    key: str
    label: str
    color: str
    center_al2o3: float
    center_other: float
    radius_al2o3: float
    radius_other: float

    def contains(self, al2o3_pct: float, other_pct: float) -> bool:
        dx = (al2o3_pct - self.center_al2o3) / self.radius_al2o3
        dy = (other_pct - self.center_other) / self.radius_other
        return dx * dx + dy * dy <= 1.0


# Composition axes are Al2O3 (%) and other oxides (%), both normalised with
# SiO2 to 100%. Each ellipse stays inside the truncated triangle.
REGIONS: tuple[Region, ...] = (
    Region(
        key="white",
        label=WHITE_STONEWARE,
        color="#3f6fb5",
        center_al2o3=26.0,
        center_other=7.0,
        radius_al2o3=11.0,
        radius_other=2.8,
    ),
    Region(
        key="red",
        label=RED_STONEWARE,
        color="#c0392b",
        center_al2o3=19.0,
        center_other=19.5,
        radius_al2o3=5.5,
        radius_other=4.8,
    ),
    Region(
        key="structural",
        label=STRUCTURAL_CERAMIC,
        color="#d68910",
        center_al2o3=24.5,
        center_other=16.0,
        radius_al2o3=4.2,
        radius_other=4.5,
    ),
)


@dataclass
class FabbriFioriPosition:
    sio2_pct: float = 0.0
    al2o3_pct: float = 0.0
    other_pct: float = 0.0
    in_triangle: bool = False
    regions: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    # The same as-fired oxide weight percentages the position was built from,
    # normalised to 100, so the advice module can read individual oxides
    # (Fe2O3, TiO2, fluxes) without recomputing the recipe.
    oxide_wt_pct: dict[str, float] = field(default_factory=dict)
    # Region keys ("white", "red", "structural") for the labels above.
    region_keys: list[str] = field(default_factory=list)


def regions_at(al2o3_pct: float, other_pct: float) -> list[str]:
    """Labels of the reference regions that contain this composition."""
    return [region.label for region in REGIONS if region.contains(al2o3_pct, other_pct)]


def region_keys_at(al2o3_pct: float, other_pct: float) -> list[str]:
    """Short keys of the reference regions that contain this composition."""
    return [region.key for region in REGIONS if region.contains(al2o3_pct, other_pct)]


def _unplaced(message: str) -> FabbriFioriPosition:
    return FabbriFioriPosition(warnings=[message])


def fabbri_fiori_position(umf: UMFResult) -> FabbriFioriPosition:
    """Place an analysed recipe on the Fabbri & Fiori diagram.

    Uses the as-fired oxide weight percentages already computed by
    compute_umf (LOI excluded, renormalised to 100), so a clay-body recipe
    uses the same oxide analysis that the rest of the program shows.
    """
    oxides = {oxide: float(value) for oxide, value in umf.fired_oxide_wt_pct.items() if value and value > 0}
    if not oxides:
        return _unplaced(
            "This recipe has no oxide analysis, so it cannot be placed on the Fabbri and Fiori diagram."
        )

    sio2 = oxides.get("SiO2", 0.0)
    al2o3 = oxides.get("Al2O3", 0.0)
    other = sum(value for oxide, value in oxides.items() if oxide not in ("SiO2", "Al2O3"))
    total = sio2 + al2o3 + other
    if total <= 0 or sio2 <= 0 or al2o3 <= 0:
        return _unplaced(
            "The recipe needs both SiO2 and Al2O3 in its material analyses to use this diagram."
        )

    pos = FabbriFioriPosition()
    pos.sio2_pct = sio2 / total * 100.0
    pos.al2o3_pct = al2o3 / total * 100.0
    pos.other_pct = other / total * 100.0
    pos.oxide_wt_pct = {oxide: value / total * 100.0 for oxide, value in oxides.items()}
    if pos.sio2_pct < 50.0 - 1e-6:
        # Keep the computed percentages and oxide breakdown: the clay body
        # advice and the trial preview still report them for a body outside
        # the triangle, and returning zeros would show a false 0.0% shift.
        pos.warnings.append(
            f"This recipe has {pos.sio2_pct:.1f}% SiO2. The Fabbri and Fiori triangle starts at 50% SiO2, "
            "so the clay body is outside the diagram."
        )
        return pos

    pos.in_triangle = True
    pos.regions = regions_at(pos.al2o3_pct, pos.other_pct)
    pos.region_keys = region_keys_at(pos.al2o3_pct, pos.other_pct)
    return pos


def fabbri_fiori_for_recipe(conn, recipe_id: Optional[int]) -> FabbriFioriPosition:
    """Convenience wrapper: load a saved recipe's materials and place it."""
    if recipe_id is None:
        return _unplaced("This clay body has no recipe yet.")
    from core.models import get_material, get_recipe  # local: avoid import cycles at module load

    recipe = get_recipe(conn, recipe_id)
    if recipe is None:
        return _unplaced("The recipe for this clay body was not found.")
    items = []
    for item in recipe.items:
        material = get_material(conn, item.material_id)
        if material is not None:
            items.append((material, item.amount))
    if not items:
        return _unplaced("This clay body's recipe has no materials, so it has no oxide analysis.")
    return fabbri_fiori_position(compute_umf(items))

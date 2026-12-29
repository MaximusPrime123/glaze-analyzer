"""
Pure validation logic for the "Add new material" form. No Qt imports --
fully unit-testable headlessly.

Per Phase 3's spec, anything created through this form is always saved
with verified=False (manual/unconfirmed entry) -- that's enforced in
add_material_dialog.py at save time (Material's dataclass default is
already False; this module never sets it True), not here.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from core.materials_audit import DEFAULT_TOLERANCE


@dataclass
class OxideEntry:
    oxide: str
    weight_pct: float


@dataclass
class ValidationResult:
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)  # non-blocking, e.g. "total looks low"

    @property
    def is_valid(self) -> bool:
        return not self.errors


# A material's oxide% + LOI% should land roughly around 100 for a raw
# mineral (frits/calcined materials run near-0 LOI, so their oxide%
# alone should be close to 100). This uses the same tolerance as the
# Materials Audit and the recipe/chemistry warnings. Informational only --
# some real entries (proprietary stains with no published breakdown) are
# legitimately far from 100, per Phase 1's seed_data.py precedent.
EXPECTED_TOTAL_LOW = 100.0 - DEFAULT_TOLERANCE
EXPECTED_TOTAL_HIGH = 100.0 + DEFAULT_TOLERANCE


def validate_new_material(
    name: str,
    category: str,
    oxide_entries: list[OxideEntry],
    loi: float | None,
    existing_names_lower: set[str],
) -> ValidationResult:
    """Validate a candidate new material before it's written to the DB.

    `existing_names_lower` should contain every existing material's name
    AND every alias, all lowercased -- the DB has a UNIQUE constraint on
    `name` only, but colliding with an existing alias would make the
    new material unfindable-by-that-alias/ambiguous, so we flag it too
    (as a warning, not a hard error, since the UNIQUE constraint is the
    real backstop and alias collisions are sometimes intentional, e.g.
    two suppliers' materials sharing a nickname).
    """
    result = ValidationResult()

    clean_name = name.strip()
    if not clean_name:
        result.errors.append("Name is required.")
    elif clean_name.lower() in existing_names_lower:
        result.errors.append(f'A material matching "{clean_name}" already exists.')

    if not category.strip():
        result.errors.append("Category is required.")

    seen_oxides: set[str] = set()
    oxide_total = 0.0
    for entry in oxide_entries:
        symbol = entry.oxide.strip()
        if not symbol:
            result.errors.append("Every oxide row needs an oxide symbol.")
            continue
        symbol_key = symbol.casefold()
        if symbol_key in seen_oxides:
            result.errors.append(f"Oxide {symbol} is entered more than once.")
        seen_oxides.add(symbol_key)
        if not (0.0 <= entry.weight_pct <= 100.0):
            result.errors.append(f"{symbol} weight%% must be between 0 and 100 (got {entry.weight_pct}).")
        else:
            oxide_total += entry.weight_pct

    if loi is not None and not (0.0 <= loi <= 100.0):
        result.errors.append(f"LOI must be between 0 and 100 (got {loi}).")

    if not oxide_entries:
        result.warnings.append(
            "No oxide analysis entered -- this material will be saved with an "
            "empty oxide breakdown (fine for e.g. a proprietary stain with no "
            "published analysis, but it won't contribute to UMF/COE/cone "
            "calculations until an analysis is added)."
        )
    elif result.is_valid:
        total_with_loi = oxide_total + (loi or 0.0)
        if not (EXPECTED_TOTAL_LOW <= total_with_loi <= EXPECTED_TOTAL_HIGH):
            result.warnings.append(
                f"Oxide%% + LOI totals {total_with_loi:.1f}%%, which is outside the "
                f"usual ~{EXPECTED_TOTAL_LOW:.0f}-{EXPECTED_TOTAL_HIGH:.0f}%% range for a raw "
                "material's published analysis. Double-check the numbers -- unless "
                "this is deliberately a partial/uncertain analysis."
            )

    return result

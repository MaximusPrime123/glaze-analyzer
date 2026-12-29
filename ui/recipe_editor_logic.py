"""
Pure logic for the recipe editor: row bookkeeping, totals, and turning
UI row state into the (Material, amount) pairs Phase 2's compute_umf()
expects. No Qt imports -- fully unit-testable.

`RowState` is the editor's plain-Python view of one material+amount row,
independent of however the Qt widget stores it internally.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from core.materials_audit import DEFAULT_TOLERANCE, analysis_total
from core.models import Material

PERCENT = "percent"
GRAMS = "grams"

# How close a percent-unit recipe's total needs to be to 100 to count as
# "balanced" in the UI's total-row hint. Purely cosmetic (compute_umf is
# scale-invariant and works fine at any total) -- this just tells the
# potter whether their recipe reads as a normal 100%-basis formulation.
PERCENT_BALANCED_TOLERANCE = 0.5


@dataclass
class RowState:
    material_id: Optional[int]
    material_name: str
    amount: float
    # True = colorant/addition, listed separately and added on top of the
    # base 100% (per-batch additions like colorants/stains/opacifiers are
    # conventionally specified as "X% on top", not folded into the base
    # recipe's own 100%). False = base glaze material.
    is_addition: bool = False


def base_total_amount(rows: list[RowState]) -> float:
    """Sum of the base-glaze-material rows only -- this is the number
    that should read ~100 for a normally-formulated recipe."""
    return sum(r.amount for r in rows if r.amount > 0 and not r.is_addition)


def addition_total_amount(rows: list[RowState]) -> float:
    """Sum of the colorant/addition rows only (excludes the base)."""
    return sum(r.amount for r in rows if r.amount > 0 and r.is_addition)


def total_amount(rows: list[RowState]) -> float:
    """Combined total across both sections -- base materials plus
    colorants/additions. Expected to exceed 100 whenever any addition
    rows are present, since additions are specified on top of the base
    100%, not carved out of it."""
    return sum(r.amount for r in rows if r.amount > 0)


def is_percent_total_balanced(total: float) -> bool:
    """Checks a total against the ~100 expectation -- call this with
    base_total_amount()'s result, not the combined total (which is
    supposed to exceed 100 once additions are present)."""
    return abs(total - 100.0) <= PERCENT_BALANCED_TOLERANCE


def row_weight_grams(amount: float, amount_unit: str, target_batch_weight_g: float) -> float:
    """Grams this row would need to weigh out for a `target_batch_weight_g`
    -gram batch. Only meaningful when `amount_unit` is percent -- a
    percentage IS already literally "grams per 100 g of target batch"
    once you pick a target weight, for BOTH base-glaze rows and colorant/
    addition rows (colorants are conventionally specified as a percent
    of the same base-100 reference, not of the grand combined total).
    For a recipe already entered in grams, the row's own amount already
    IS its weight, so `target_batch_weight_g` is ignored."""
    if amount_unit == GRAMS:
        return amount
    return amount / 100.0 * target_batch_weight_g


def build_umf_items(
    rows: list[RowState],
    materials_by_id: dict[int, Material],
) -> tuple[list[tuple[Material, float]], list[str]]:
    """Turn editor rows into (Material, amount) pairs for compute_umf(),
    skipping rows that aren't usable yet (no resolved material, or a
    non-positive amount) rather than failing outright -- the chemistry
    panel should update live as the recipe is being built, not just once
    it's "finished". Returns (items, skip_reasons)."""
    items: list[tuple[Material, float]] = []
    skipped: list[str] = []
    for i, row in enumerate(rows, start=1):
        label = row.material_name.strip() or f"Row {i}"
        if row.material_id is None:
            if row.material_name.strip():
                skipped.append(f'Row {i} ("{label}"): material not resolved yet -- excluded from chemistry.')
            continue
        material = materials_by_id.get(row.material_id)
        if material is None:
            skipped.append(f'Row {i} ("{label}"): material_id {row.material_id} not found -- excluded.')
            continue
        if row.amount <= 0:
            skipped.append(f'Row {i} ("{label}"): amount must be > 0 -- excluded from chemistry.')
            continue
        items.append((material, row.amount))
    return items, skipped


def _used_materials_from_items(items: list[tuple[Material, float]]) -> list[Material]:
    """Positive-amount materials, once each, in item order."""
    materials: list[Material] = []
    seen: set[int] = set()
    for material, amount in items:
        if material is None or amount <= 0 or material.id in seen:
            continue
        seen.add(material.id)
        materials.append(material)
    return materials


def _resolved_row_items(
    rows: list[RowState],
    materials_by_id: dict[int, Material],
) -> list[tuple[Material, float]]:
    items: list[tuple[Material, float]] = []
    for row in rows:
        if row.material_id is None or row.amount <= 0:
            continue
        material = materials_by_id.get(row.material_id)
        if material is not None:
            items.append((material, row.amount))
    return items


def unanalysed_materials_from_items(
    items: list[tuple[Material, float]],
) -> list[Material]:
    """Positive-amount materials with no oxide analysis, once each, in order."""
    return [
        material
        for material in _used_materials_from_items(items)
        if not material.oxide_analysis
    ]


def unanalysed_materials(
    rows: list[RowState],
    materials_by_id: dict[int, Material],
) -> list[Material]:
    """Used materials that have no oxide analysis on file, in row order."""
    return unanalysed_materials_from_items(
        _resolved_row_items(rows, materials_by_id)
    )


def missing_analysis_warning(names: list[str]) -> str:
    """One plain sentence for a recipe that leaves out unanalysed materials."""
    return (
        "No oxide analysis on file for: "
        + ", ".join(names)
        + ". The result leaves out these materials and is incomplete."
    )


def off_total_materials_from_items(
    items: list[tuple[Material, float]],
) -> list[tuple[Material, float]]:
    """Used materials whose oxides plus LOI miss 100% by more than tolerance."""
    entries: list[tuple[Material, float]] = []
    for material in _used_materials_from_items(items):
        if not material.oxide_analysis:
            continue
        total = analysis_total(material)
        if abs(total - 100.0) > DEFAULT_TOLERANCE:
            entries.append((material, total))
    return entries


def off_total_materials(
    rows: list[RowState],
    materials_by_id: dict[int, Material],
) -> list[tuple[Material, float]]:
    """Used row materials whose analysis total is not near 100%, in row order."""
    return off_total_materials_from_items(
        _resolved_row_items(rows, materials_by_id)
    )


def analysis_total_warning(entries: list[tuple[Material, float]]) -> str:
    """One plain sentence naming materials whose analysis total is off."""
    parts = [f"{material.name} ({total:g}%)" for material, total in entries]
    return (
        "Oxide percentages plus LOI do not add up to about 100% for: "
        + ", ".join(parts)
        + ". Check the analysis for a typo."
    )


def validate_rows_for_save(rows: list[RowState]) -> list[str]:
    """Checks specific to SAVING (stricter than build_umf_items, which
    is deliberately lenient for live preview). Phase 1's schema has a
    UNIQUE(recipe_id, material_id) constraint, so the same material
    can't legitimately occupy two rows -- catch that here with a clear
    message instead of letting one row silently overwrite the other via
    add_recipe_item's ON CONFLICT upsert."""
    errors: list[str] = []

    resolved = [r for r in rows if r.material_id is not None]
    if not resolved:
        errors.append("Add at least one recognized material before saving.")

    seen: dict[int, str] = {}
    for row in resolved:
        if row.material_id in seen:
            errors.append(
                f'"{row.material_name}" appears in more than one row -- '
                "combine them into a single row before saving (a recipe can "
                "only list a given material once)."
            )
        seen[row.material_id] = row.material_name

    for row in resolved:
        if row.amount <= 0:
            errors.append(f'"{row.material_name}": amount must be greater than 0.')

    unresolved_text_rows = [r for r in rows if r.material_id is None and r.material_name.strip()]
    if unresolved_text_rows:
        names = ", ".join(f'"{r.material_name.strip()}"' for r in unresolved_text_rows)
        errors.append(
            f"{len(unresolved_text_rows)} row(s) have text that doesn't match a "
            f"known material and haven't been added yet: {names}. Resolve or "
            "clear them before saving."
        )

    return errors


def rows_to_db_items(rows: list[RowState], amount_unit: str) -> list[tuple[int, float, str, bool]]:
    """(material_id, amount, amount_unit, is_addition) tuples for
    core.models.save_recipe() -- call only after
    validate_rows_for_save() returns no errors."""
    return [
        (row.material_id, row.amount, amount_unit, row.is_addition)
        for row in rows
        if row.material_id is not None and row.amount > 0
    ]

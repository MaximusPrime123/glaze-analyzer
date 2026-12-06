"""
Pure logic for Phase 4 (inventory & shopping list): cross-referencing a
recipe's material rows against on-hand inventory for a given batch size,
and turning any shortfall into a shopping list + rough cost estimate.
No Qt imports -- fully unit-testable (see tests/verify_phase4_logic.py),
same split as recipe_editor_logic.py.

Everything here is expressed in grams internally (`needed_g`/`on_hand_g`)
regardless of what unit the recipe or the inventory record uses --
ui/unit_conversion.py bridges the two. A material with an on-hand unit
this module doesn't recognize (typo, volume unit, "1 bag", etc.) isn't
guessed at: it's flagged as unconvertible (`sufficient is None`) so the
UI can say "can't tell, please check" instead of silently comparing
apples to oranges.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from core.models import Material, InventoryItem
from ui.recipe_editor_logic import RowState, PERCENT, GRAMS
from ui.unit_conversion import convert, normalize_unit

# Units the inventory screens offer. Kept here so the inventory screen and the
# receive dialog can't drift apart (the batch-size list is separate: a batch
# may be measured in units stock is never kept in).
COMMON_UNITS = ["lb", "kg", "g", "oz"]


@dataclass
class MaterialNeed:
    material_id: int
    material_name: str
    needed_g: float
    on_hand_g: Optional[float]  # None only when the inventory unit isn't convertible
    on_hand_display: str  # human-readable "quantity unit", or "none on hand"
    has_inventory_record: bool
    unit_convertible: bool
    sufficient: Optional[bool]  # None means "can't tell" (unconvertible unit)
    shortfall_g: Optional[float]  # None unless sufficient is False


def compute_batch_needs(
    rows: list[RowState],
    amount_unit: str,
    batch_size_grams: Optional[float],
    materials_by_id: dict[int, Material],
    inventory_by_material_id: dict[int, InventoryItem],
) -> tuple[list[MaterialNeed], list[str]]:
    """Resolve each usable row (resolved material, amount > 0 -- same
    filter as build_umf_items) into how many grams of it a batch needs,
    then cross-reference that against inventory. Returns (needs, notes)
    where `notes` explains why the list is empty/partial rather than
    failing outright, mirroring build_umf_items' (items, skipped) shape.

    For a percent-basis recipe, percentages are scaled off the BASE
    materials' total (colorants/additions ride on top, unscaled by each
    other), which is the same reference ui.recipe_editor_logic.
    row_weight_grams uses for the recipe editor's own "Weight (g)"
    column -- so the editor and the Inventory tab report identical grams
    for the same batch size. (verify_batch_scaling.py locks that in.)
    """
    resolved = [
        r for r in rows
        if r.material_id is not None and r.material_id in materials_by_id and r.amount > 0
    ]
    if not resolved:
        return [], ["Add at least one recognized material with an amount before computing inventory needs."]

    if amount_unit == GRAMS:
        needed_by_id = {r.material_id: r.amount for r in resolved}
    elif amount_unit == PERCENT:
        # Scale the BASE materials against the batch size -- never against
        # the combined base+colorant total. Colorants/additions are
        # specified as "X% on top of the base 100%", so they're a percent
        # of the base, not of the grand total; dividing by the combined
        # total would let 3% of colorant dilute every base row's grams and
        # report a smaller number than the recipe editor's own weight
        # column (see row_weight_grams in ui/recipe_editor_logic.py,
        # which scales colorant rows off that same base-100 reference).
        base_percent = sum(r.amount for r in resolved if not r.is_addition)
        if base_percent <= 0:
            # An all-additions recipe has no base to scale against. Fall
            # back to the conventional base-100 reference rather than
            # dividing by zero -- that also keeps it consistent with
            # row_weight_grams, which scales every percent row against 100.
            base_percent = 100.0
        if batch_size_grams is None or batch_size_grams <= 0:
            return [], ["Enter a batch size (in grams) to compute how much of each material you'll need."]
        needed_by_id = {
            r.material_id: (r.amount / base_percent) * batch_size_grams for r in resolved
        }
    else:
        raise ValueError(f"Unknown amount_unit: {amount_unit!r}")

    needs: list[MaterialNeed] = []
    for r in resolved:
        material = materials_by_id[r.material_id]
        needed_g = needed_by_id[r.material_id]
        inv = inventory_by_material_id.get(r.material_id)

        if inv is None:
            needs.append(
                MaterialNeed(
                    material_id=material.id,
                    material_name=material.name,
                    needed_g=needed_g,
                    on_hand_g=0.0,
                    on_hand_display="none on hand",
                    has_inventory_record=False,
                    unit_convertible=True,
                    sufficient=False,
                    shortfall_g=needed_g,
                )
            )
            continue

        on_hand_g = convert(inv.quantity, inv.unit, "g")
        if on_hand_g is None:
            needs.append(
                MaterialNeed(
                    material_id=material.id,
                    material_name=material.name,
                    needed_g=needed_g,
                    on_hand_g=None,
                    on_hand_display=f"{inv.quantity:g} {inv.unit} (unrecognized unit -- can't compare)",
                    has_inventory_record=True,
                    unit_convertible=False,
                    sufficient=None,
                    shortfall_g=None,
                )
            )
            continue

        sufficient = on_hand_g >= needed_g
        needs.append(
            MaterialNeed(
                material_id=material.id,
                material_name=material.name,
                needed_g=needed_g,
                on_hand_g=on_hand_g,
                on_hand_display=f"{inv.quantity:g} {inv.unit}",
                has_inventory_record=True,
                unit_convertible=True,
                sufficient=sufficient,
                shortfall_g=None if sufficient else (needed_g - on_hand_g),
            )
        )

    return needs, []


@dataclass
class Deduction:
    """One inventory row's new quantity after a batch is mixed."""

    material_id: int
    material_name: str
    new_quantity: float
    unit: str


def deduction_plan(needs: list[MaterialNeed], inventory_by_material_id: dict) -> tuple[list[Deduction], list[str]]:
    """What "subtract this batch from stock" would write.

    Returns (deductions, skipped_names). A material is skipped when it has no
    inventory record or its unit is one this app can't convert -- the same two
    cases the needs table already flags -- because guessing there would either
    invent stock or silently ignore it. Quantities never go below zero: you
    can't have used more than you had on paper.
    """
    deductions: list[Deduction] = []
    skipped: list[str] = []
    for need in needs:
        inv = inventory_by_material_id.get(need.material_id)
        if inv is None:
            skipped.append(need.material_name)
            continue
        on_hand_g = convert(inv.quantity, inv.unit, "g")
        if on_hand_g is None:
            skipped.append(need.material_name)
            continue
        remaining_g = max(0.0, on_hand_g - need.needed_g)
        new_quantity = convert(remaining_g, "g", inv.unit)
        if new_quantity is None:
            skipped.append(need.material_name)
            continue
        deductions.append(
            Deduction(
                material_id=need.material_id,
                material_name=need.material_name,
                new_quantity=round(new_quantity, 4),
                unit=inv.unit,
            )
        )
    return deductions, skipped


def receive_plan(current, added_quantity: float, added_unit: str) -> tuple[float, str]:
    """New (quantity, unit) after a shipment arrives, or ValueError.

    `current` is the existing InventoryItem (or None when the material isn't
    tracked yet). The shipment is converted INTO the unit the stock is kept in,
    so receiving 1 kg of something tracked in lb doesn't silently rewrite the
    unit -- the row keeps whatever unit the user chose. An unrecognised unit is
    refused rather than guessed, since a wrong conversion would corrupt stock.
    """
    if added_quantity < 0:
        raise ValueError("Received quantity must not be negative.")
    normalized = normalize_unit(added_unit)
    if normalized is None:
        raise ValueError(f"Unrecognized unit: {added_unit!r}")
    if current is None:
        return (round(added_quantity, 4), normalized)
    added_g = convert(added_quantity, normalized, "g")
    if added_g is None:
        raise ValueError(f"Can't convert {normalized} to grams.")
    added_in_stock_unit = convert(added_g, "g", current.unit)
    if added_in_stock_unit is None:
        raise ValueError(f"Can't convert {normalized} into the stock unit {current.unit!r}.")
    return (round(current.quantity + added_in_stock_unit, 4), current.unit)


def shopping_list_items(needs: list[MaterialNeed]) -> list[MaterialNeed]:
    """Materials with a definite shortfall (sufficient is False). Items
    where sufficient is None (unconvertible inventory unit) are
    deliberately excluded here -- the UI shows those separately as
    "needs manual check" rather than folding an unknown into a shopping
    list quantity."""
    return [n for n in needs if n.sufficient is False]


def needs_review_items(needs: list[MaterialNeed]) -> list[MaterialNeed]:
    """Materials on hand in a unit this module can't convert -- can't
    say whether there's enough, so surface them separately."""
    return [n for n in needs if n.sufficient is None]


@dataclass
class BatchCostEstimate:
    total_cost: Optional[float]  # None if no material in the batch has cost data
    priced_material_count: int
    unpriced_materials: list[str] = field(default_factory=list)
    unconvertible_cost_unit_materials: list[str] = field(default_factory=list)


def estimate_batch_cost(
    needs: list[MaterialNeed],
    materials_by_id: dict[int, Material],
) -> BatchCostEstimate:
    """Rough total cost for the batch, using each material's optional
    cost_per_unit/cost_unit (Phase 1 field, editable in the Phase 3 add-
    material dialog). Materials with no cost entered, or whose cost_unit
    isn't a weight unit this module recognizes, are excluded from the
    total and listed separately rather than silently skipped."""
    total = 0.0
    priced_count = 0
    unpriced: list[str] = []
    unconvertible: list[str] = []

    for need in needs:
        material = materials_by_id.get(need.material_id)
        if material is None or material.cost_per_unit is None:
            unpriced.append(need.material_name)
            continue
        needed_in_cost_unit = convert(need.needed_g, "g", material.cost_unit)
        if needed_in_cost_unit is None:
            unconvertible.append(need.material_name)
            continue
        total += needed_in_cost_unit * material.cost_per_unit
        priced_count += 1

    return BatchCostEstimate(
        total_cost=total if priced_count > 0 else None,
        priced_material_count=priced_count,
        unpriced_materials=unpriced,
        unconvertible_cost_unit_materials=unconvertible,
    )

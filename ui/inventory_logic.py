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
    supplier: str = ""  # the inventory row's preferred supplier, '' when unset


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

    # A recipe can list the same material on more than one row (an old import
    # or a hand-built mix). The stock it needs is the sum of those rows, and
    # it must appear once in the needs and the deduction: one row per material.
    order: list[int] = []
    amount_by_id: dict[int, float] = {}
    for r in resolved:
        if r.material_id not in amount_by_id:
            order.append(r.material_id)
            amount_by_id[r.material_id] = 0.0
        amount_by_id[r.material_id] += r.amount

    if amount_unit == GRAMS:
        needed_by_id = dict(amount_by_id)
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
            material_id: (amount / base_percent) * batch_size_grams
            for material_id, amount in amount_by_id.items()
        }
    else:
        raise ValueError(f"Unknown amount_unit: {amount_unit!r}")

    needs: list[MaterialNeed] = []
    for material_id in order:
        material = materials_by_id[material_id]
        needed_g = needed_by_id[material_id]
        inv = inventory_by_material_id.get(material_id)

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
                    supplier=inv.supplier_name or "",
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
                    supplier=inv.supplier_name or "",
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
class ScaledNeed:
    """One row's grams at a proposed batch size, still compared with stock."""

    material_id: int
    material_name: str
    needed_g: float
    on_hand_g: Optional[float]
    sufficient: Optional[bool]  # None = on-hand unit isn't convertible


@dataclass
class ScalePlan:
    """The batch that would use one material's remaining stock exactly.

    Percent recipes scale linearly, so the same factor applies to every row;
    `scaled` carries the resulting grams so the UI can show what each material
    would need before anything is applied. Nothing here is written -- the
    caller decides how to use the batch weight.
    """

    batch_weight_g: float
    factor: float
    limiting_material_id: int
    limiting_material_name: str
    available_g: float
    scaled: list[ScaledNeed] = field(default_factory=list)

    def batch_weight_in(self, unit: str) -> Optional[float]:
        """The new batch size expressed in another weight unit."""
        return convert(self.batch_weight_g, "g", unit)

    def shortfalls(self) -> list[ScaledNeed]:
        """Rows this batch would still be short of (other than the limit)."""
        return [row for row in self.scaled if row.sufficient is False]


def scale_to_stock(
    needs: list[MaterialNeed],
    material_id: int,
    available_grams: float,
    batch_weight_g: float,
    amount_unit: str = PERCENT,
) -> Optional[ScalePlan]:
    """The batch weight that consumes exactly `available_grams` of one material.

    Only defined for a percent recipe: its needs are proportional to batch
    size, so a single factor maps today's batch onto the one that uses up the
    chosen stock. A grams-basis recipe's amounts are absolute -- scaling the
    batch would not change how much of anything it needs -- so it is refused
    rather than returning a meaningless number. Also refuses zero/negative
    stock, a material that isn't in the recipe, and a non-positive batch or
    need (all of which would divide by zero or invent stock).
    """
    if amount_unit != PERCENT:
        return None
    if available_grams is None or available_grams <= 0:
        return None
    if batch_weight_g is None or batch_weight_g <= 0:
        return None
    target = next((need for need in needs if need.material_id == material_id), None)
    if target is None or target.needed_g <= 0:
        return None

    factor = available_grams / target.needed_g
    if factor <= 0:
        return None

    scaled: list[ScaledNeed] = []
    for need in needs:
        needed_g = need.needed_g * factor
        if need.on_hand_g is None:
            sufficient: Optional[bool] = None
        else:
            sufficient = need.on_hand_g >= needed_g
        scaled.append(
            ScaledNeed(
                material_id=need.material_id,
                material_name=need.material_name,
                needed_g=needed_g,
                on_hand_g=need.on_hand_g,
                sufficient=sufficient,
            )
        )

    return ScalePlan(
        batch_weight_g=batch_weight_g * factor,
        factor=factor,
        limiting_material_id=material_id,
        limiting_material_name=target.material_name,
        available_g=available_grams,
        scaled=scaled,
    )


def limiting_stock_plan(
    needs: list[MaterialNeed],
    inventory_by_material_id: dict,
    batch_weight_g: float,
    amount_unit: str = PERCENT,
) -> tuple[Optional[MaterialNeed], Optional[ScalePlan]]:
    """Which material would run out first at this batch, and the batch it allows.

    Returns (None, None) when nothing is limiting: every comparable material
    has enough on hand for the batch as it stands. A material with no
    inventory record counts as zero on hand (the same rule the needs table
    uses), so the plan for it is None -- you can't mix a batch from stock you
    don't have -- while the need itself is still returned so the UI can name
    the blocker. Materials whose on-hand unit can't be converted are skipped:
    an unknown quantity can't be called the limit.
    """
    if amount_unit != PERCENT or not batch_weight_g or batch_weight_g <= 0:
        return (None, None)

    candidates: list[tuple[float, str, MaterialNeed, float]] = []
    for need in needs:
        if not need.unit_convertible or need.needed_g <= 0:
            continue
        # The inventory snapshot is authoritative when given: it may be
        # newer than the needs (a stock edit since), and a material absent
        # from it has no record -- which this app treats as zero on hand,
        # the same rule compute_batch_needs uses.
        inv = inventory_by_material_id.get(need.material_id)
        if inv is None:
            on_hand_g = 0.0
        else:
            on_hand_g = convert(inv.quantity, inv.unit, "g")
            if on_hand_g is None:
                continue  # unknown unit: can't call it the limit
        ratio = on_hand_g / need.needed_g
        candidates.append((ratio, need.material_name.lower(), need, on_hand_g))
    if not candidates:
        return (None, None)

    ratio, _name, limiting, on_hand_g = min(
        candidates, key=lambda entry: (entry[0], entry[1])
    )
    if ratio >= 1.0:
        return (None, None)  # everything in the batch is covered

    plan = scale_to_stock(
        needs, limiting.material_id, on_hand_g, batch_weight_g, amount_unit
    )
    return (limiting, plan)


def plan_summary(plan: Optional[ScalePlan], display_unit: str = "g") -> str:
    """One line describing a scale plan, for the panel's status text."""
    if plan is None:
        return "No batch size can use up that stock exactly."
    converted = convert(plan.batch_weight_g, "g", display_unit)
    if converted is None:
        converted, display_unit = plan.batch_weight_g, "g"
    return (
        f"Using up your {plan.limiting_material_name} allows a batch of about "
        f"{converted:,.0f} {display_unit}."
    )


@dataclass
class BatchCostEstimate:
    total_cost: Optional[float]  # None if no material in the batch has cost data
    priced_material_count: int
    unpriced_materials: list[str] = field(default_factory=list)
    unconvertible_cost_unit_materials: list[str] = field(default_factory=list)


REASON_LABELS = {
    "opening": "Opening balance",
    "purchase": "Stock received",
    "mixed": "Batch mixed",
    "adjustment": "Adjustment",
    "correction": "Correction",
}


@dataclass
class HistoryRow:
    """One movement with the balance it left behind.

    `balance_after` is the sum of every movement in the fetched window up to
    and including this one, so the newest row's value is the ledger's answer
    for the current balance. It is None when the window was truncated: a
    running total started partway through a material's history would look
    authoritative while being wrong.
    """

    movement: object  # core.inventory_ledger.Movement (kept loose: pure helpers)
    balance_after: Optional[float]
    reason_label: str


def history_rows(movements: list, truncated: bool = False) -> list[HistoryRow]:
    """Turn newest-first movements into display rows with a running balance.

    `truncated` must be True when the caller asked for fewer movements than
    exist: the balances are then withheld rather than computed from a partial
    window (the dialog says so instead of showing a plausible wrong number).
    """
    ordered = list(reversed(movements))  # oldest first
    running = 0.0
    balance_by_id: dict[int, float] = {}
    for movement in ordered:
        running += movement.delta
        balance_by_id[movement.id] = round(running, 6)

    rows: list[HistoryRow] = []
    for movement in movements:  # back to newest first for display
        rows.append(
            HistoryRow(
                movement=movement,
                balance_after=None if truncated else balance_by_id.get(movement.id),
                reason_label=REASON_LABELS.get(movement.reason, movement.reason or "—"),
            )
        )
    return rows


def reconcile_lines(mismatches: list[tuple[int, float, float]], materials_by_id: dict) -> list[str]:
    """Readable lines for balances their movement history doesn't explain."""
    lines: list[str] = []
    for material_id, stored, ledger in mismatches:
        material = materials_by_id.get(material_id)
        name = material.name if material is not None else f"Material {material_id}"
        lines.append(
            f"{name}: on hand {stored:g}, but the recorded movements add up to {ledger:g}."
        )
    return lines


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

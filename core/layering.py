"""
Layered-glaze test tiles: two glazes on one fired tile.

A firing test already records the recipe that was fired (the base glaze).
Some tiles carry a second glaze on top of it. This module records that
pairing -- base, top, coat counts and which went on first -- and combines
the two formulations into one chemistry result.

How the combined chemistry works: each recipe is reduced to its own mass
fractions, then scaled by its share of the recorded coats (2 base coats +
1 top coat = two thirds base, one third top). The two material lists are
merged and passed through the normal UMF calculator, so the combined
result uses exactly the same engine as a single recipe.

The layer ORDER does not change the combined chemistry: the same two
glazes in the same proportions have the same bulk oxide composition
whichever one is underneath. Order is recorded because it changes how the
tile looks, and because a later result is hard to read without it.

No UI imports.
"""

from __future__ import annotations

import html
import sqlite3
from dataclasses import dataclass, field
from typing import Optional

from core.chemistry.umf import UMFResult, compute_umf
from core.models import Material, get_recipe, list_firing_tests, list_materials

BASE_FIRST = "base_first"
TOP_FIRST = "top_first"
LAYER_ORDERS = (BASE_FIRST, TOP_FIRST)
LAYER_ORDER_LABELS = {
    BASE_FIRST: "Base glaze first (top glaze over it)",
    TOP_FIRST: "Top glaze first (base glaze over it)",
}


def normalize_order(value: Optional[str]) -> str:
    """A stored order, or base-first when the value is missing or unknown."""
    return value if value in LAYER_ORDERS else BASE_FIRST


@dataclass(frozen=True)
class LayerShares:
    """How much of the fired glass each glaze contributes, as fractions."""

    base: float
    top: float
    notes: tuple[str, ...] = ()


def layer_shares(
    base_coats: Optional[int], top_coats: Optional[int]
) -> LayerShares:
    """Coat-weighted shares of the two layers.

    A missing coat count is not silently read as zero -- that would drop a
    whole layer from the chemistry. It is assumed to be one coat and the
    result says so, which keeps the estimate honest and visible.
    """
    base = max(0, int(base_coats or 0))
    top = max(0, int(top_coats or 0))
    if base == 0 and top == 0:
        return LayerShares(
            0.5,
            0.5,
            ("No coat counts recorded -- the combined chemistry assumes one coat of each glaze.",),
        )
    if base == 0:
        total = top + 1
        return LayerShares(
            1.0 / total,
            top / total,
            ("Base coat count not recorded -- assumed one coat.",),
        )
    if top == 0:
        total = base + 1
        return LayerShares(
            base / total,
            1.0 / total,
            ("Top coat count not recorded -- assumed one coat.",),
        )
    total = base + top
    return LayerShares(base / total, top / total)


@dataclass
class LayeredChemistry:
    """The two glazes on a tile, with their combined chemistry."""

    base_name: str
    top_name: str
    base_coats: int
    top_coats: int
    order: str
    shares: LayerShares
    umf: UMFResult
    notes: list[str] = field(default_factory=list)


def _mass_fractions(recipe) -> dict[int, float]:
    """Material id -> fraction of the recipe's own total weight."""
    total = sum(item.amount for item in recipe.items if item.amount > 0)
    if total <= 0:
        return {}
    fractions: dict[int, float] = {}
    for item in recipe.items:
        if item.amount <= 0:
            continue
        fractions[item.material_id] = fractions.get(item.material_id, 0.0) + (
            item.amount / total
        )
    return fractions


def compute_layered_chemistry(
    conn: sqlite3.Connection,
    base_recipe_id: int,
    top_recipe_id: Optional[int],
    base_coats: Optional[int] = None,
    top_coats: Optional[int] = None,
    order: Optional[str] = BASE_FIRST,
) -> LayeredChemistry:
    """Combine a base and a top recipe by their coat shares.

    Raises ValueError for a missing or identical top recipe, so a caller
    can show the reason instead of saving a tile that claims a layer it
    cannot compute.
    """
    if not top_recipe_id:
        raise ValueError("Choose a top glaze to record a layered tile.")
    if int(top_recipe_id) == int(base_recipe_id):
        raise ValueError("The top glaze must be a different recipe from the base glaze.")

    base = get_recipe(conn, base_recipe_id)
    if base is None:
        raise ValueError(f"Recipe {base_recipe_id} is not in the library.")
    top = get_recipe(conn, top_recipe_id)
    if top is None:
        raise ValueError(f"Recipe {top_recipe_id} is not in the library.")

    shares = layer_shares(base_coats, top_coats)
    materials_by_id = {material.id: material for material in list_materials(conn)}
    base_items = _mass_fractions(base)
    top_items = _mass_fractions(top)

    notes = list(shares.notes)
    if not base_items:
        notes.append(
            f'"{base.name}" has no materials -- only the top glaze is in the combined chemistry.'
        )
    if not top_items:
        notes.append(
            f'"{top.name}" has no materials -- only the base glaze is in the combined chemistry.'
        )

    combined: dict[int, float] = {}
    for material_id, fraction in base_items.items():
        combined[material_id] = combined.get(material_id, 0.0) + fraction * shares.base
    for material_id, fraction in top_items.items():
        combined[material_id] = combined.get(material_id, 0.0) + fraction * shares.top

    items: list[tuple[Material, float]] = []
    missing: list[int] = []
    for material_id, amount in combined.items():
        material = materials_by_id.get(material_id)
        if material is None:
            missing.append(material_id)
            continue
        items.append((material, amount))
    if missing:
        notes.append(
            f"Material id(s) {sorted(missing)} are missing from the library and were left out."
        )

    return LayeredChemistry(
        base_name=base.name,
        top_name=top.name,
        base_coats=max(0, int(base_coats or 0)),
        top_coats=max(0, int(top_coats or 0)),
        order=normalize_order(order),
        shares=shares,
        umf=compute_umf(items),
        notes=notes,
    )


def layer_coats_text(layered: LayeredChemistry) -> str:
    """The coat counts as "2 base / 1 top"; a missing count prints a dash."""
    base = layered.base_coats or "\u2014"
    top = layered.top_coats or "\u2014"
    return f"{base} base / {top} top"


def layer_chemistry_text(umf: UMFResult) -> str:
    """The combined UMF as one printable line: Si:Al first, then oxides."""
    parts: list[str] = []
    if umf.si_al_ratio is not None:
        parts.append(f"Si:Al {umf.si_al_ratio:.2f} : 1")
    for oxide, value in sorted(umf.all_oxides().items(), key=lambda kv: -kv[1]):
        parts.append(f"{oxide} {value:.3f}")
    return " \u00b7 ".join(parts) or "No combined UMF could be computed."


def layered_details(
    conn: sqlite3.Connection, recipe_id: int, firing_tests=None
) -> dict[int, LayeredChemistry]:
    """Combined chemistry for each layered firing, keyed by firing test id.

    Newest test first when the list comes straight from the database, so the
    first value is the most recent layered tile. A test whose top recipe has
    been deleted is skipped: there is no layer left to print.
    """
    tests = firing_tests if firing_tests is not None else list_firing_tests(conn, recipe_id)
    details: dict[int, LayeredChemistry] = {}
    for test in tests:
        if test.top_recipe_id is None:
            continue
        try:
            details[test.id] = compute_layered_chemistry(
                conn,
                recipe_id,
                test.top_recipe_id,
                test.base_coats,
                test.top_coats,
                test.layer_order,
            )
        except ValueError:
            continue
    return details


def describe_layers(layered: LayeredChemistry) -> str:
    """A short, plain description of the application order and coats.

    Used by the firing history and dialog; the exports use the separate
    coat/order fields so each one can have its own column.
    """

    def layer(name: str, coats: int) -> str:
        if coats <= 0:
            return f"{name} (coats not recorded)"
        return f"{name} ({coats} coat{'s' if coats != 1 else ''})"

    if layered.order == TOP_FIRST:
        first = layer(layered.top_name, layered.top_coats)
        second = layer(layered.base_name, layered.base_coats)
    else:
        first = layer(layered.base_name, layered.base_coats)
        second = layer(layered.top_name, layered.top_coats)
    return f"{first} first, then {second} over it"


def layered_summary_html(conn: sqlite3.Connection, base_recipe_id: int, firing_test) -> str:
    """One HTML line describing a firing's layered tile.

    Shared by the Firing History and Kiln Log details panes so a layered tile
    reads the same in both.
    """
    try:
        layered = compute_layered_chemistry(
            conn,
            base_recipe_id,
            firing_test.top_recipe_id,
            firing_test.base_coats,
            firing_test.top_coats,
            firing_test.layer_order,
        )
    except ValueError:
        return "<b>Layered tile</b> \u2014 the top glaze recipe is no longer in the library."

    summary = f"<b>Layered tile</b> \u2014 {html.escape(describe_layers(layered))}"
    if layered.umf.si_al_ratio is not None:
        summary += f" \u00b7 combined Si:Al {layered.umf.si_al_ratio:.2f} : 1"
    fluxes = sorted(layered.umf.flux.items(), key=lambda kv: -kv[1])[:3]
    if fluxes:
        summary += " \u00b7 fluxes " + ", ".join(
            f"{oxide} {value:.2f}" for oxide, value in fluxes
        )
    return summary + "."

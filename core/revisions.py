"""
Recipe revision snapshots: the shape stored in `recipe_revisions`, and the
human-readable diff between two of them.

No sqlite here -- core.models owns the table. This module is deliberately
pure so the diff can be tested without a database: the snapshot is a plain
dict (JSON in SQLite), and `diff_snapshots` only needs two of those.

A snapshot is denormalized on purpose: it carries material ids *and* the
names at save time, so a revision still reads correctly after a material is
renamed or a row is deleted. Old revisions are the record of what was
actually mixed and fired -- they must not change when the library does.
"""

from __future__ import annotations

from typing import Any, Optional

# Header fields a snapshot stores, in the order a diff reports them.
HEADER_FIELDS: tuple[tuple[str, str], ...] = (
    ("name", "name"),
    ("target_cone", "target cone"),
    ("amount_unit", "amount unit"),
    ("batch_weight", "batch weight"),
    ("batch_weight_unit", "batch weight unit"),
    ("tags", "tags"),
    ("notes", "notes"),
)

# How an amount is shown in a diff: "20%" or "150 g".
_UNIT_SUFFIX = {"percent": "%", "grams": " g"}


def format_amount(amount: float, amount_unit: str) -> str:
    suffix = _UNIT_SUFFIX.get(amount_unit, f" {amount_unit}")
    return f"{amount:g}{suffix}"


def snapshot_from_recipe(recipe) -> dict[str, Any]:
    """The dict stored for one saved state of `recipe`.

    Items are sorted by (section, material id) so two snapshots taken from the
    same formulation always serialize identically -- otherwise SQLite's row
    order would make every save look like a change.
    """
    items = [
        {
            "material_id": item.material_id,
            "material_name": item.material_name or f"Material {item.material_id}",
            "amount": item.amount,
            "amount_unit": item.amount_unit,
            "is_addition": bool(item.is_addition),
        }
        for item in recipe.items
    ]
    items.sort(key=lambda it: (it["is_addition"], it["material_id"]))
    return {
        "name": recipe.name,
        "target_cone": recipe.target_cone or "",
        "notes": recipe.notes or "",
        "amount_unit": recipe.amount_unit,
        "batch_weight": recipe.batch_weight,
        "batch_weight_unit": recipe.batch_weight_unit,
        "tags": getattr(recipe, "tags", "") or "",
        "items": items,
    }


def header_from_snapshot(snapshot: dict[str, Any]) -> dict[str, Any]:
    """The Recipe constructor fields a snapshot restores.

    Anything missing from an older snapshot falls back to the column's default
    rather than raising -- restoring must never be blocked by a field that
    didn't exist when that revision was saved.
    """
    return {
        "name": snapshot.get("name", ""),
        "target_cone": snapshot.get("target_cone") or None,
        "notes": snapshot.get("notes", ""),
        "amount_unit": snapshot.get("amount_unit", "percent"),
        "batch_weight": snapshot.get("batch_weight", 1000.0),
        "batch_weight_unit": snapshot.get("batch_weight_unit", "g"),
        "tags": snapshot.get("tags", ""),
    }


def _items_by_id(snapshot: dict[str, Any]) -> dict[int, dict[str, Any]]:
    return {item["material_id"]: item for item in snapshot.get("items", [])}


def _material_label(item: dict[str, Any], material_names: Optional[dict[int, str]]) -> str:
    if material_names:
        name = material_names.get(item["material_id"])
        if name:
            return name
    return item.get("material_name") or f"Material {item['material_id']}"


def diff_snapshots(
    old: dict[str, Any],
    new: dict[str, Any],
    material_names: Optional[dict[int, str]] = None,
) -> list[str]:
    """Human-readable differences between two saved states, oldest first.

    Returns one line per change, e.g. `+ EPK Kaolin 20%`,
    `- Silica 25%`, `EPK Kaolin: 20% -> 25%`, `batch weight: 1000 g -> 2000 g`.
    An empty list means the two saves hold the same formulation.
    """
    lines: list[str] = []

    for key, label in HEADER_FIELDS:
        old_value = old.get(key, "")
        new_value = new.get(key, "")
        if old_value == new_value:
            continue
        if key == "notes":
            # The full text can be long; the diff is a summary, not a copy.
            lines.append("notes changed")
        elif key == "batch_weight":
            unit_key = "batch_weight_unit"
            old_unit = old.get(unit_key, "")
            new_unit = new.get(unit_key, "")
            lines.append(
                f"batch weight: {old_value:g} {old_unit} -> {new_value:g} {new_unit}"
                if old_unit == new_unit
                else f"batch weight: {old_value:g} {old_unit} -> {new_value:g} {new_unit}"
            )
        else:
            lines.append(f"{label}: {old_value or '(none)'} -> {new_value or '(none)'}")

    old_items = _items_by_id(old)
    new_items = _items_by_id(new)
    unit = new.get("amount_unit") or old.get("amount_unit") or "percent"

    for material_id in sorted(set(old_items) | set(new_items)):
        before = old_items.get(material_id)
        after = new_items.get(material_id)
        if before is None:
            label = _material_label(after, material_names)
            lines.append(f"+ {label} {format_amount(after['amount'], after['amount_unit'])}")
        elif after is None:
            label = _material_label(before, material_names)
            lines.append(f"- {label} {format_amount(before['amount'], before['amount_unit'])}")
        else:
            label = _material_label(after, material_names)
            if before["amount"] != after["amount"]:
                lines.append(
                    f"{label}: {format_amount(before['amount'], before['amount_unit'])}"
                    f" -> {format_amount(after['amount'], after['amount_unit'])}"
                )
            if bool(before.get("is_addition")) != bool(after.get("is_addition")):
                where = "colorants" if after.get("is_addition") else "glaze materials"
                lines.append(f"{label}: moved to {where}")
    # `unit` is only used to keep the signature honest about what the amounts
    # mean; individual rows carry their own unit, which is what gets printed.
    del unit
    return lines

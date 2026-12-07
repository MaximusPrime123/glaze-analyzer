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

That promise only held for the formulation, not for the predicted result: the
chemistry was recomputed from the CURRENT material analyses every time a
revision was displayed, so correcting one analysis silently rewrote the
meaning of every firing ever logged. Snapshots now carry `materials` (the
analyses as they stood) and `chemistry` (the summary they produced), and
readers use those when present. Snapshots saved before this have neither;
`has_frozen_chemistry` is how a reader tells the difference, and the next
ordinary save backfills the newest one in place without inventing a new
revision.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, Optional

# The keys that are NOT part of the formulation itself. Comparing snapshots
# for "did this save change anything" must ignore them, or correcting a
# material analysis would look like an edit to every recipe that uses it.
FROZEN_KEYS: tuple[str, ...] = ("materials", "chemistry")

# Scalar header fields a diff reports, in display order. The batch size is not
# one of them: its weight and unit belong together on a single line, so
# _batch_line handles it separately (between the fields above and below).
_SIMPLE_FIELDS: tuple[tuple[str, str], ...] = (
    ("name", "name"),
    ("target_cone", "target cone"),
    ("amount_unit", "amount unit"),
    ("tags", "tags"),
)


def format_amount(amount: float, amount_unit: str) -> str:
    return f"{amount:g}%" if amount_unit == "percent" else f"{amount:g} g"


def _field_line(old: dict[str, Any], new: dict[str, Any], key: str, label: str) -> Optional[str]:
    before = old.get(key, "")
    after = new.get(key, "")
    if before == after:
        return None
    if key == "notes":
        # The full text can be long; the diff is a summary, not a copy.
        return "notes changed"
    return f"{label}: {before or '(none)'} -> {after or '(none)'}"


def _batch_line(old: dict[str, Any], new: dict[str, Any]) -> Optional[str]:
    """One line for the batch size, which only means anything with its unit."""
    before = (old.get("batch_weight") or 0.0, old.get("batch_weight_unit", ""))
    after = (new.get("batch_weight") or 0.0, new.get("batch_weight_unit", ""))
    if before == after:
        return None
    return f"batch weight: {before[0]:g} {before[1]} -> {after[0]:g} {after[1]}"


def snapshot_from_recipe(
    recipe,
    analyses: Optional[dict[int, dict[str, Any]]] = None,
) -> dict[str, Any]:
    """The dict stored for one saved state of `recipe`.

    Items are sorted by (section, material id) so two snapshots taken from the
    same formulation always serialize identically -- otherwise SQLite's row
    order would make every save look like a change.

    `analyses` maps material id -> {"name", "oxide_analysis", "loi"}. When
    given, the snapshot freezes those inputs and the chemistry summary they
    produce; when omitted (a caller that has no database at hand, or an old
    snapshot being read back) it stores the formulation alone, exactly as
    before.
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
    snapshot: dict[str, Any] = {
        "name": recipe.name,
        "target_cone": recipe.target_cone or "",
        "notes": recipe.notes or "",
        "amount_unit": recipe.amount_unit,
        "batch_weight": recipe.batch_weight,
        "batch_weight_unit": recipe.batch_weight_unit,
        "tags": recipe.tags or "",
        "items": items,
    }
    if analyses:
        frozen: dict[str, Any] = {}
        chemistry_items: list[tuple[Any, float]] = []
        for item in recipe.items:
            data = analyses.get(item.material_id)
            if data is None:
                continue
            oxide_analysis = data.get("oxide_analysis") or {}
            frozen[str(item.material_id)] = {
                "name": data.get("name") or item.material_name or f"Material {item.material_id}",
                "oxide_analysis": oxide_analysis,
                "loi": data.get("loi"),
            }
            chemistry_items.append((
                SimpleNamespace(
                    name=frozen[str(item.material_id)]["name"],
                    oxide_analysis=oxide_analysis,
                    loi=data.get("loi"),
                ),
                item.amount,
            ))
        if frozen:
            snapshot["materials"] = frozen
            # Imported here, not at module level: core.models imports this
            # module at load, and importing the core.chemistry package runs
            # its __init__, which imports core.models -- a module-level import
            # would close that loop while models is still half-built.
            from core.chemistry.summary import summarize_chemistry

            summary = summarize_chemistry(chemistry_items, recipe.target_cone or None)
            if summary:
                snapshot["chemistry"] = summary
    return snapshot


def formulation_of(snapshot: dict[str, Any]) -> dict[str, Any]:
    """A snapshot minus the frozen analyses and chemistry.

    Two snapshots with equal formulations are the same recipe revision even
    if they froze different analyses (because a material was corrected in
    between) -- that is what keeps an analysis fix from looking like an edit
    to every recipe using it.
    """
    return {key: value for key, value in snapshot.items() if key not in FROZEN_KEYS}


def has_frozen_chemistry(snapshot: dict[str, Any]) -> bool:
    """True when this snapshot carries the analyses/chemistry it was saved with."""
    return bool(snapshot.get("chemistry")) and bool(snapshot.get("materials"))


def frozen_materials(snapshot: dict[str, Any]) -> dict[int, SimpleNamespace]:
    """The snapshot's frozen materials, keyed by id, for recomputation.

    Empty for a snapshot saved before chemistry was frozen -- callers must
    say "computed from current analyses" in that case rather than presenting
    a recomputation as if it were the historical result.
    """
    return {
        int(material_id): SimpleNamespace(
            name=data.get("name", f"Material {material_id}"),
            oxide_analysis=data.get("oxide_analysis") or {},
            loi=data.get("loi"),
        )
        for material_id, data in (snapshot.get("materials") or {}).items()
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
    for key, label in _SIMPLE_FIELDS:
        line = _field_line(old, new, key, label)
        if line:
            lines.append(line)
    batch_line = _batch_line(old, new)
    if batch_line:
        lines.append(batch_line)
    notes_line = _field_line(old, new, "notes", "notes")
    if notes_line:
        lines.append(notes_line)

    old_items = _items_by_id(old)
    new_items = _items_by_id(new)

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
    return lines

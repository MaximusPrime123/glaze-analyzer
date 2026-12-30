"""
Merging duplicate materials.

The materials table enforces one row per name, but nothing stops the same
physical material arriving twice: "Frit 3134" typed in by hand while "Ferro
Frit 3134" already exists, or an alias that later became its own row. Two rows
for one material split its inventory, split its usage ranking, and (worse)
make a recipe's analysis depend on which spelling happened to be picked.

Merging is therefore explicit and reversible by policy, not by history:

* the *target* is the row that survives -- its name, category, verified flag
  and usage ranking are kept, so merging never quietly promotes an unverified
  row or resets a ranking;
* the source's name and aliases are appended to the target's aliases, so text
  that used to resolve to the source still resolves;
* recipes are re-pointed inside one transaction. If a recipe already used both
  rows, the target's row is kept and the source's row is dropped -- its amount
  is reported rather than silently added or silently forgotten;
* inventory is summed only when both rows use the same unit; otherwise the
  target's quantity is kept and the report says so instead of inventing a
  conversion the app cannot make;
* stock movements and saved phone-name matches follow the surviving row, so
  the stock ledger stays reconciled and phone names keep matching.

Everything runs inside a single transaction (core.models._transaction's
contract): a failure partway through leaves both materials exactly as they
were, never a half-merged library.
"""

from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass, field
from typing import Optional

from core.models import Material, get_material


@dataclass
class MergeReport:
    """What a merge did, or (from preview_merge) what it would do."""

    target_id: int
    target_name: str
    source_id: int
    source_name: str
    moved_recipe_ids: list[int] = field(default_factory=list)
    dropped_rows: list[tuple[int, float, str]] = field(default_factory=list)  # (recipe_id, amount, unit)
    aliases_added: list[str] = field(default_factory=list)
    inventory_note: str = ""
    adopted_analysis: bool = False

    @property
    def summary(self) -> str:
        parts = [f"{len(self.moved_recipe_ids)} recipe(s) now use {self.target_name}"]
        if self.dropped_rows:
            parts.append(
                f"{len(self.dropped_rows)} row(s) dropped because the recipe already used "
                f"{self.target_name}"
            )
        if self.aliases_added:
            parts.append("aliases added: " + ", ".join(self.aliases_added))
        if self.adopted_analysis:
            parts.append(f"{self.target_name} took {self.source_name}'s analysis (it had none)")
        if self.inventory_note:
            parts.append(self.inventory_note)
        return "; ".join(parts)


def _alias_list(material: Material) -> list[str]:
    return [alias.strip() for alias in material.aliases if alias and alias.strip()]


def _dedupe_aliases(existing: list[str], additions: list[str], name: str) -> list[str]:
    """Union with case-insensitive dedupe, dropping the target's own name."""
    result: list[str] = []
    seen = {name.strip().casefold()}
    for alias in [*existing, *additions]:
        clean = alias.strip()
        key = clean.casefold()
        if not clean or key in seen:
            continue
        seen.add(key)
        result.append(clean)
    return result


def _plan(conn: sqlite3.Connection, target: Material, source: Material) -> MergeReport:
    """Compute the merge without writing anything."""
    report = MergeReport(
        target_id=target.id,
        target_name=target.name,
        source_id=source.id,
        source_name=source.name,
    )
    report.aliases_added = _dedupe_aliases(
        [], [source.name, *_alias_list(source)], target.name
    )
    report.aliases_added = [
        alias for alias in report.aliases_added
        if alias.casefold() not in {existing.strip().casefold() for existing in _alias_list(target)}
    ]
    report.adopted_analysis = not target.oxide_analysis and bool(source.oxide_analysis)

    rows = conn.execute(
        "SELECT recipe_id, amount, amount_unit FROM recipe_items WHERE material_id = ?",
        (source.id,),
    ).fetchall()
    for row in rows:
        already = conn.execute(
            "SELECT 1 FROM recipe_items WHERE recipe_id = ? AND material_id = ?",
            (row["recipe_id"], target.id),
        ).fetchone()
        if already:
            report.dropped_rows.append((row["recipe_id"], row["amount"], row["amount_unit"]))
        else:
            report.moved_recipe_ids.append(row["recipe_id"])

    target_inventory = conn.execute(
        "SELECT quantity, unit FROM inventory WHERE material_id = ?", (target.id,)
    ).fetchone()
    source_inventory = conn.execute(
        "SELECT quantity, unit FROM inventory WHERE material_id = ?", (source.id,)
    ).fetchone()
    if source_inventory is not None:
        if target_inventory is None:
            report.inventory_note = (
                f"inventory moved over ({source_inventory['quantity']:g} "
                f"{source_inventory['unit']})"
            )
        elif str(target_inventory["unit"]).strip().casefold() == str(source_inventory["unit"]).strip().casefold():
            report.inventory_note = (
                f"inventory added together: {target_inventory['quantity']:g} + "
                f"{source_inventory['quantity']:g} {target_inventory['unit']}"
            )
        else:
            report.inventory_note = (
                f"inventory NOT combined -- units differ "
                f"({target_inventory['quantity']:g} {target_inventory['unit']} vs "
                f"{source_inventory['quantity']:g} {source_inventory['unit']}); kept the target's"
            )
    return report


def preview_merge(conn: sqlite3.Connection, target_id: int, source_id: int) -> MergeReport:
    """What merge_materials would do, for a confirmation dialog."""
    target, source = _load_pair(conn, target_id, source_id)
    return _plan(conn, target, source)


def _load_pair(conn: sqlite3.Connection, target_id: int, source_id: int) -> tuple[Material, Material]:
    if target_id == source_id:
        raise ValueError("Choose two different materials")
    target = get_material(conn, target_id)
    source = get_material(conn, source_id)
    if target is None or source is None:
        raise ValueError("One of those materials no longer exists")
    return target, source


def merge_materials(conn: sqlite3.Connection, target_id: int, source_id: int) -> MergeReport:
    """Fold `source_id` into `target_id`; see the module docstring for rules.

    Raises ValueError for the same id, a missing material, or a state the
    database would refuse (leaving everything untouched -- the whole merge is
    one transaction).
    """
    target, source = _load_pair(conn, target_id, source_id)
    report = _plan(conn, target, source)

    aliases = _dedupe_aliases(
        _alias_list(target), [source.name, *_alias_list(source)], target.name
    )
    # Keep the target's analysis and LOI together. Adopting the source's LOI
    # while keeping a different target analysis would make a mixed analysis.
    if target.oxide_analysis:
        analysis = dict(target.oxide_analysis)
        loi = target.loi
    else:
        analysis = dict(source.oxide_analysis)
        loi = target.loi if target.loi is not None else source.loi

    started_here = not conn.in_transaction
    try:
        if started_here:
            conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            "UPDATE materials SET aliases = ?, oxide_analysis = ?, loi = ?, updated_at = datetime('now') "
            "WHERE id = ?",
            (json.dumps(aliases), json.dumps(analysis), loi, target.id),
        )

        # Re-point every source row the target doesn't already have. The rows
        # to drop are deleted first so the UNIQUE(recipe_id, material_id)
        # constraint can never be tripped by the update below.
        for recipe_id, _amount, _unit in report.dropped_rows:
            conn.execute(
                "DELETE FROM recipe_items WHERE recipe_id = ? AND material_id = ?",
                (recipe_id, source.id),
            )
        conn.execute(
            "UPDATE recipe_items SET material_id = ? WHERE material_id = ?",
            (target.id, source.id),
        )

        target_inventory = conn.execute(
            "SELECT quantity, unit FROM inventory WHERE material_id = ?", (target.id,)
        ).fetchone()
        source_inventory = conn.execute(
            "SELECT quantity, unit FROM inventory WHERE material_id = ?", (source.id,)
        ).fetchone()
        if source_inventory is not None:
            if target_inventory is None:
                conn.execute(
                    "UPDATE inventory SET material_id = ?, updated_at = datetime('now') WHERE material_id = ?",
                    (target.id, source.id),
                )
                move_movements = True
            else:
                same_unit = str(target_inventory["unit"]).strip().casefold() == str(source_inventory["unit"]).strip().casefold()
                if same_unit:
                    conn.execute(
                        "UPDATE inventory SET quantity = quantity + ?, updated_at = datetime('now') "
                        "WHERE material_id = ?",
                        (source_inventory["quantity"], target.id),
                    )
                    move_movements = True
                else:
                    # The source balance is discarded because its unit cannot be
                    # combined with the target's. Its movements must go too, or
                    # they would explain a quantity that is not in the target.
                    move_movements = False
                    conn.execute(
                        "DELETE FROM inventory_movements WHERE material_id = ?",
                        (source.id,),
                    )
                conn.execute("DELETE FROM inventory WHERE material_id = ?", (source.id,))
            if move_movements:
                if target_inventory is None:
                    conn.execute(
                        "UPDATE inventory_movements SET material_id = ? WHERE material_id = ?",
                        (target.id, source.id),
                    )
                else:
                    # Write the target's own spelling of the unit onto the moved
                    # movements: the ledger compares units exactly, so "LB" rows
                    # beside a "lb" balance would not be counted.
                    conn.execute(
                        "UPDATE inventory_movements SET material_id = ?, unit = ? WHERE material_id = ?",
                        (target.id, target_inventory["unit"], source.id),
                    )
        else:
            # A stock row removed by hand can leave movements behind; drop
            # them explicitly so the delete below does not depend on the
            # foreign-key cascade being on.
            conn.execute(
                "DELETE FROM inventory_movements WHERE material_id = ?",
                (source.id,),
            )

        # Saved phone-name answers point at the material row. Keep them
        # working after the source row is removed.
        conn.execute(
            "UPDATE phone_name_matches SET material_id = ? WHERE material_id = ?",
            (target.id, source.id),
        )

        conn.execute("DELETE FROM materials WHERE id = ?", (source.id,))
        if started_here:
            conn.commit()
    except BaseException:
        if started_here:
            conn.rollback()
        raise
    return report


# -----------------------------------------------------------------------
# Finding candidates
# -----------------------------------------------------------------------

def _normalize_name(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", (text or "").strip().casefold())


def duplicate_candidates(conn: sqlite3.Connection) -> list[list[Material]]:
    """Groups of materials that look like the same thing, most likely first.

    Deliberately conservative -- a false positive here would invite someone to
    destroy a real material:

    * names that are equal after normalization ("Frit-3134" / "Frit 3134"),
    * one material's name appearing among another's aliases,
    * two materials sharing an exact alias.

    Materials already in the same group are not reported twice; groups are
    sorted by size then name.
    """
    materials = [
        Material.from_row(row) for row in conn.execute("SELECT * FROM materials ORDER BY name")
    ]
    parent = list(range(len(materials)))

    def find(index: int) -> int:
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    def union(first: int, second: int) -> None:
        root_a, root_b = find(first), find(second)
        if root_a != root_b:
            parent[root_b] = root_a

    name_index: dict[str, int] = {}
    alias_index: dict[str, int] = {}
    for index, material in enumerate(materials):
        key = _normalize_name(material.name)
        if key in name_index:
            union(name_index[key], index)
        elif key in alias_index:
            # An earlier material listed this one's name as one of its
            # aliases -- the other half of the alias-that-became-a-row case.
            union(alias_index[key], index)
        else:
            name_index[key] = index
        for alias in _alias_list(material):
            alias_key = _normalize_name(alias)
            if not alias_key:
                continue
            if alias_key in name_index:
                union(name_index[alias_key], index)
            if alias_key in alias_index:
                union(alias_index[alias_key], index)
            else:
                alias_index[alias_key] = index

    groups: dict[int, list[Material]] = {}
    for index, material in enumerate(materials):
        groups.setdefault(find(index), []).append(material)
    result = [group for group in groups.values() if len(group) > 1]
    result.sort(key=lambda group: (-len(group), group[0].name.casefold()))
    return result

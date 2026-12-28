"""
Find recipes by what they are chemically, not by their name.

The rest of the app computes a recipe's COE, cone estimate, Stull region and
durability zone; Ctrl+K could only find text. This module answers the questions
those numbers exist for -- "cone 6, COE 62-68, no barium, not a durability
risk" -- over the whole library.

Two deliberate behaviours:

- A recipe whose chemistry cannot be computed is never silently dropped. It is
  reported in `FilterReport.excluded` with a reason and counted separately, so
  "8 of 12 matched" can be read together with "2 could not be evaluated".
- Cheap conditions (cone and material presence) are checked first, so the
  chemistry engine only runs for recipes that pass them. An empty filter
  computes nothing at all. A cone or material condition still computes
  chemistry for the recipes that pass, because the matched rows carry their
  COE, Si:Al and durability zone for the dialog.

Pure Python over the connection -- no Qt, so the matching is testable.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any, Optional

from core.chemistry.cone_temps import CONE_ORDER, normalize_cone
from core.chemistry.summary import summarize_chemistry

ZONES: tuple[str, ...] = ("low", "moderate", "high")


@dataclass(frozen=True)
class RecipeFilter:
    """A conjunction: every condition given must hold.

    Cone bounds are inclusive and compared by cone order (cone 04 is cooler
    than cone 6), not alphabetically. `durability_zones` requires the recipe's
    zone to be one of the listed zones; an empty set means "any".
    """

    cone_min: Optional[str] = None
    cone_max: Optional[str] = None
    coe_min: Optional[float] = None
    coe_max: Optional[float] = None
    exclude_material_ids: frozenset[int] = frozenset()
    require_material_ids: frozenset[int] = frozenset()
    durability_zones: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        for label, value in (("cone_min", self.cone_min), ("cone_max", self.cone_max)):
            if value is not None and normalize_cone(value) is None:
                raise ValueError(f"{label} {value!r} is not a cone this app knows")
        if (
            self.cone_min is not None
            and self.cone_max is not None
            and self._cone_index(self.cone_min) > self._cone_index(self.cone_max)
        ):
            raise ValueError("cone_min is hotter than cone_max")
        if (
            self.coe_min is not None
            and self.coe_max is not None
            and self.coe_min > self.coe_max
        ):
            raise ValueError("coe_min is above coe_max")
        unknown = set(self.durability_zones) - set(ZONES)
        if unknown:
            raise ValueError(f"unknown durability zone(s): {sorted(unknown)}")

    @staticmethod
    def _cone_index(value: str) -> int:
        key = normalize_cone(value)
        assert key is not None  # validated in __post_init__
        return CONE_ORDER.index(key)

    @property
    def normalized_cone_min(self) -> Optional[str]:
        return normalize_cone(self.cone_min) if self.cone_min is not None else None

    @property
    def normalized_cone_max(self) -> Optional[str]:
        return normalize_cone(self.cone_max) if self.cone_max is not None else None

    @property
    def needs_chemistry(self) -> bool:
        return bool(
            self.coe_min is not None
            or self.coe_max is not None
            or self.durability_zones
        )

    def is_empty(self) -> bool:
        return not (
            self.cone_min is not None
            or self.cone_max is not None
            or self.needs_chemistry
            or self.exclude_material_ids
            or self.require_material_ids
        )


@dataclass
class RecipeFilterResult:
    """One recipe's outcome under a filter, with the values behind it."""

    recipe_id: int
    name: str
    target_cone: str
    matched: bool
    coe: Optional[float] = None
    si_al: Optional[float] = None
    stull_region: Optional[str] = None
    durability_zone: Optional[str] = None
    reasons: list[str] = field(default_factory=list)
    chemistry_computed: bool = False


@dataclass
class FilterReport:
    matches: list[RecipeFilterResult] = field(default_factory=list)
    excluded: list[RecipeFilterResult] = field(default_factory=list)

    @property
    def total(self) -> int:
        return len(self.matches) + len(self.excluded)

    @property
    def unevaluated(self) -> list[RecipeFilterResult]:
        """Recipes excluded because their chemistry could not be computed."""
        return [
            result
            for result in self.excluded
            if not result.chemistry_computed
            and any("chemistry" in reason for reason in result.reasons)
        ]

    def summary_line(self) -> str:
        text = f"{len(self.matches)} of {self.total} recipes match"
        if self.unevaluated:
            text += (
                f" \u2014 {len(self.unevaluated)} could not be evaluated "
                "(missing analyses)"
            )
        return text


def _load_items(conn: sqlite3.Connection) -> tuple[dict[int, list[SimpleNamespace]], dict[int, str]]:
    """(materials per recipe, material names).

    Every row is a real material with a positive amount, additions included --
    the same rule the chemistry panel applies (ui/recipe_editor_logic.py's
    build_umf_items), so a filtered COE is the COE the editor shows.
    """
    rows = conn.execute(
        """
        SELECT ri.recipe_id, ri.material_id, ri.amount,
               m.name, m.oxide_analysis, m.loi
        FROM recipe_items ri
        JOIN materials m ON m.id = ri.material_id
        WHERE ri.amount > 0
        ORDER BY ri.recipe_id, ri.material_id
        """
    ).fetchall()
    items: dict[int, list[SimpleNamespace]] = {}
    names: dict[int, str] = {}
    for row in rows:
        names[row["material_id"]] = row["name"]
        try:
            analysis = json.loads(row["oxide_analysis"] or "{}")
        except (TypeError, ValueError):
            analysis = {}
        items.setdefault(row["recipe_id"], []).append(
            SimpleNamespace(
                id=row["material_id"],
                name=row["name"],
                oxide_analysis=analysis,
                loi=row["loi"],
                amount=row["amount"],
            )
        )
    return items, names


def _materials_in(conn: sqlite3.Connection) -> dict[int, str]:
    return {
        row["id"]: row["name"]
        for row in conn.execute("SELECT id, name FROM materials").fetchall()
    }


def _cheap_reasons(
    filter_: RecipeFilter,
    recipe_id: int,
    target_cone: str,
    items: list[SimpleNamespace],
    names: dict[int, str],
) -> list[str]:
    """Failures that need no chemistry: materials first, then cone."""
    reasons: list[str] = []
    present = {item.id for item in items}
    for material_id in sorted(filter_.require_material_ids):
        if material_id not in present:
            reasons.append(f"missing {names.get(material_id, f'material {material_id}')}")
    for material_id in sorted(filter_.exclude_material_ids):
        if material_id in present:
            reasons.append(f"contains {names.get(material_id, f'material {material_id}')}")

    if filter_.cone_min is not None or filter_.cone_max is not None:
        cone_key = normalize_cone(target_cone)
        if cone_key is None:
            reasons.append(f"cone not recorded ({target_cone or 'blank'})")
        else:
            index = CONE_ORDER.index(cone_key)
            if filter_.cone_min is not None and index < filter_._cone_index(filter_.cone_min):
                reasons.append(f"cone {cone_key} below {filter_.normalized_cone_min}")
            if filter_.cone_max is not None and index > filter_._cone_index(filter_.cone_max):
                reasons.append(f"cone {cone_key} above {filter_.normalized_cone_max}")
    return reasons


def _chemistry_reasons(
    filter_: RecipeFilter, chemistry: dict[str, Any]
) -> list[str]:
    reasons: list[str] = []
    if filter_.coe_min is not None or filter_.coe_max is not None:
        coe = chemistry.get("coe_x10_7")
        if coe is None:
            reasons.append("chemistry unavailable (no COE estimate)")
        elif filter_.coe_min is not None and coe < filter_.coe_min:
            reasons.append(f"COE {coe:g} below {filter_.coe_min:g}")
        elif filter_.coe_max is not None and coe > filter_.coe_max:
            reasons.append(f"COE {coe:g} above {filter_.coe_max:g}")
    if filter_.durability_zones:
        zone = chemistry.get("durability_zone")
        if zone not in filter_.durability_zones:
            reasons.append(
                f"durability risk {zone or 'unknown'} not in "
                f"{', '.join(sorted(filter_.durability_zones))}"
            )
    return reasons


def filter_recipes(conn: sqlite3.Connection, filter_: RecipeFilter) -> FilterReport:
    """Every recipe, split into matches and explained exclusions."""
    recipes = conn.execute(
        "SELECT id, name, target_cone FROM recipes ORDER BY name COLLATE NOCASE"
    ).fetchall()
    items_by_recipe, _ = _load_items(conn)
    names = _materials_in(conn)

    if filter_.is_empty():
        # Nothing was asked, so nothing is computed. This is also what keeps
        # opening the dialog instant on a large library.
        return FilterReport(
            matches=[
                RecipeFilterResult(
                    recipe_id=row["id"],
                    name=row["name"],
                    target_cone=row["target_cone"] or "",
                    matched=True,
                )
                for row in recipes
            ]
        )

    report = FilterReport()
    for row in recipes:
        items = items_by_recipe.get(row["id"], [])
        reasons = _cheap_reasons(
            filter_, row["id"], row["target_cone"] or "", items, names
        )
        if reasons:
            report.excluded.append(
                RecipeFilterResult(
                    recipe_id=row["id"],
                    name=row["name"],
                    target_cone=row["target_cone"] or "",
                    matched=False,
                    reasons=reasons,
                )
            )
            continue

        chemistry: dict[str, Any] = {}
        if items:
            chemistry = summarize_chemistry(
                [(item, item.amount) for item in items], row["target_cone"] or None
            )
        if not chemistry:
            report.excluded.append(
                RecipeFilterResult(
                    recipe_id=row["id"],
                    name=row["name"],
                    target_cone=row["target_cone"] or "",
                    matched=False,
                    reasons=["chemistry unavailable (no analyses to compute from)"],
                )
            )
            continue

        chem_reasons = _chemistry_reasons(filter_, chemistry)
        result = RecipeFilterResult(
            recipe_id=row["id"],
            name=row["name"],
            target_cone=row["target_cone"] or "",
            matched=not chem_reasons,
            coe=chemistry.get("coe_x10_7"),
            si_al=chemistry.get("si_al"),
            stull_region=chemistry.get("stull_region"),
            durability_zone=chemistry.get("durability_zone"),
            reasons=chem_reasons,
            chemistry_computed=True,
        )
        (report.matches if result.matched else report.excluded).append(result)
    return report

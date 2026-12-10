"""
Shrinkage and absorption across cones, from recorded firing tests.

A fired test tile carries two numbers that only mean something beside the
cone it was fired to: linear shrinkage and water absorption. Plotted across
cones they show a body's maturing range -- absorption falling toward zero,
shrinkage flattening out -- which a column of numbers cannot.

Pure: no Qt, no database. `ui/test_curve_widget.py` paints these points and
`ui/test_curves_dialog.py` picks whose points to show.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from math import floor, log10
from typing import Iterable, Optional

from core.chemistry.cone_temps import CONE_TEMPERATURES, normalize_cone

SHRINKAGE = "shrinkage_percent"
ABSORPTION = "water_absorption_percent"
FIELD_LABELS = {SHRINKAGE: "Shrinkage %", ABSORPTION: "Absorption %"}

RECIPE = "recipe"
CLAY_BODY = "clay_body"
OWNER_LABELS = {RECIPE: "Recipe", CLAY_BODY: "Clay body"}


@dataclass(frozen=True)
class CurvePoint:
    """One measured test tile, placed at the cone it was fired to."""

    cone: str
    celsius: float
    value: float
    date_fired: str = ""
    firing_test_id: Optional[int] = None


@dataclass
class Curve:
    field: str
    points: list[CurvePoint] = field(default_factory=list)
    skipped_no_cone: int = 0


@dataclass
class OwnerCurves:
    """Curves for one recipe or one clay body."""

    kind: str  # RECIPE or CLAY_BODY
    owner_id: int
    label: str  # e.g. "Recipe: Celadon Base"
    curves: list[Curve]

    def curve(self, measurement: str) -> Optional[Curve]:
        return next((c for c in self.curves if c.field == measurement), None)


def curve_from_tests(tests: Iterable, measurement: str) -> Curve:
    """One measurement's points, coldest cone first.

    A test with no value is ignored. A test with a value but no cone the app
    can read is counted in `skipped_no_cone` instead of being placed at a
    guessed temperature -- the dialog says how many those were.
    """
    curve = Curve(field=measurement)
    for test in tests:
        value = getattr(test, measurement, None)
        if value is None:
            continue
        cone = normalize_cone(getattr(test, "cone_fired", None))
        if cone is None:
            curve.skipped_no_cone += 1
            continue
        curve.points.append(
            CurvePoint(
                cone=cone,
                celsius=CONE_TEMPERATURES[cone],
                value=float(value),
                date_fired=str(getattr(test, "date_fired", "") or ""),
                firing_test_id=getattr(test, "id", None),
            )
        )
    # By temperature, not by cone text: "04" must sort colder than "6".
    curve.points.sort(key=lambda point: (point.celsius, point.date_fired))
    return curve


def curves_from_tests(tests: Iterable) -> list[Curve]:
    """Both measurements for the same tests, in FIELD_LABELS order."""
    tests = list(tests)
    return [curve_from_tests(tests, measurement) for measurement in FIELD_LABELS]


def measured_test_count(curves: Iterable[Curve]) -> int:
    """How many tests fed these curves -- not how many dots they drew.

    One tile usually records both numbers, so adding the two point counts
    would say "2 tests" for a single tile. Every saved firing test has an id,
    and that id is what a point carries.
    """
    return len({point.firing_test_id for curve in curves for point in curve.points})


def owners_with_curves(entries: Iterable, body_names: Optional[dict] = None) -> list[OwnerCurves]:
    """Every recipe and clay body that has at least one measured point.

    `entries` are `core.models.KilnLogEntry` rows (a firing test plus its
    recipe name and id). Owner kinds are kept apart on purpose: a recipe's
    tests cover every body it was tried on, a body's tests cover every glaze,
    so mixing them into one series would draw two different things as one.
    """
    body_names = body_names or {}
    grouped: dict[tuple[str, int], list] = {}
    names: dict[tuple[str, int], str] = {}
    for entry in entries:
        test = entry.firing_test
        recipe_key = (RECIPE, entry.recipe_id)
        grouped.setdefault(recipe_key, []).append(test)
        names.setdefault(recipe_key, entry.recipe_name or f"Recipe {entry.recipe_id}")
        if test.clay_body_id is not None:
            body_key = (CLAY_BODY, test.clay_body_id)
            grouped.setdefault(body_key, []).append(test)
            names.setdefault(
                body_key, body_names.get(test.clay_body_id) or f"Clay body {test.clay_body_id}"
            )

    owners = []
    for key, tests in grouped.items():
        curves = curves_from_tests(tests)
        if not any(curve.points for curve in curves):
            continue
        kind, owner_id = key
        owners.append(
            OwnerCurves(
                kind=kind,
                owner_id=owner_id,
                label=f"{OWNER_LABELS[kind]}: {names[key]}",
                curves=curves,
            )
        )
    owners.sort(key=lambda owner: (owner.kind != RECIPE, owner.label.lower()))
    return owners


# -- plot scales -------------------------------------------------------------
# Kept here rather than in the widget so the axis maths can be tested without
# a screen: a chart whose top tick is wrong misleads more than no chart.


def axis_max(values: Iterable[float]) -> float:
    """A round upper bound for a percentage axis: 4.5 -> 5, 12 -> 20, 0 -> 1."""
    top = max(values, default=0.0)
    if top <= 0:
        return 1.0
    magnitude = 10 ** floor(log10(top))
    for step in (1, 2, 5):
        if top <= step * magnitude:
            return float(step * magnitude)
    return float(10 * magnitude)


def axis_ticks(maximum: float) -> list[float]:
    """Five even gridlines from 0 to `maximum`."""
    return [round(maximum * index / 4, 6) for index in range(5)]


def cone_ticks(points: Iterable[CurvePoint]) -> list[tuple[float, str]]:
    """One (celsius, cone) tick per cone present, coldest first."""
    ticks: dict[float, str] = {}
    for point in points:
        ticks.setdefault(point.celsius, point.cone)
    return sorted(ticks.items())

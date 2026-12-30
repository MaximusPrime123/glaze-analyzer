"""
Predicted fit versus recorded outcome.

The app has always estimated a glaze/body COE mismatch (core.chemistry.
compatibility) and separately recorded defects such as Crazing on a fired tile
(firing_tests.defects). Nothing joined the two, so the app never learned
whether its own warnings were right -- and those thresholds are explicitly
documented as ballpark figures.

This module does the join honestly:

- A prediction is taken from the revision that was *actually fired* when its
  snapshot froze the chemistry (`source="frozen"`). Only when there is no
  frozen chemistry does it recompute from today's material library, and then
  it says so (`source="current"`) -- a recomputation is never presented as
  the historical result.
- A recorded defect list can only *disagree* with a prediction when a fit
  defect (crazing or shivering) was actually recorded. An empty list means
  "nothing recorded", which is not evidence that nothing happened, so it
  never counts as a successful prediction (`unknown`).
- `agreement_summary` reports counts with a caveat and makes no statistical
  claim: samples are tiny, recording is voluntary, and absence of a note is
  not absence of a defect.

No UI imports; pure sqlite + dataclasses so the logic is testable on its own.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from typing import Optional

from core.chemistry.compatibility import check_glaze_body_compatibility
from core.chemistry.summary import summarize_chemistry
from core.models import (
    ClayBody,
    FiringTest,
    clay_body_coe_conversion_note,
    clay_body_coe_in_app_unit,
    get_clay_body,
    get_recipe,
    get_recipe_revision,
    list_all_firing_tests,
    list_firing_tests,
    list_materials,
)
from core.revisions import frozen_materials, has_frozen_chemistry
from core.test_records import (
    COE_UNIT,
    COE_UNITS_TEXT,
    latest_measured_coe,
    latest_measured_coe_unit_problem,
    measured_coe_conversion_note,
    measured_coe_in_app_unit,
)

# Defect names are free text (the dialog offers Crazing among checkboxes and
# an "Other" field for everything else, including Shivering), so matching is
# deliberately on the stem rather than the exact label.
CRAZING_STEM = "craz"
SHIVERING_STEM = "shiver"

AGREES = "agrees"
DISAGREES = "disagrees"
UNKNOWN = "unknown"

SOURCE_FROZEN = "frozen"
SOURCE_CURRENT = "current"
SOURCE_NONE = "none"

BASIS_ESTIMATED = "estimated"
BASIS_MEASURED = "measured"
BASIS_NONE = "none"

HISTORY_CAVEAT = (
    "This is your own firing history, not a statistical prediction: samples "
    "are small, defects are only counted when they were recorded, and the "
    "COE estimate itself is a heuristic."
)

STATUS_LABELS = {
    AGREES: "agrees",
    DISAGREES: "disagrees",
    UNKNOWN: "not comparable",
}

SOURCE_LABELS = {
    SOURCE_FROZEN: "the fired revision",
    SOURCE_CURRENT: "today's analyses",
    SOURCE_NONE: "no estimate",
}


@dataclass
class PredictedRisk:
    ok: bool
    coe: Optional[float] = None
    body_coe: Optional[float] = None
    zone: str = UNKNOWN  # low / moderate / high / unknown
    direction: Optional[str] = None  # crazing / shivering / None
    source: str = SOURCE_NONE
    body_name: Optional[str] = None
    estimated_coe: Optional[float] = None
    measured_coe: Optional[float] = None
    measured_date: str = ""
    measured_unit: str = ""
    measured_method: str = ""
    measured_conversion_note: str = ""
    body_conversion_note: str = ""
    coe_basis: str = BASIS_NONE
    warnings: list[str] = field(default_factory=list)


@dataclass
class FitHistoryRow:
    firing: FiringTest
    predicted: PredictedRisk
    recorded_direction: Optional[str]
    status: str


@dataclass
class AgreementSummary:
    totals: dict[str, int]
    by_zone: dict[str, dict[str, int]]
    caveat: str = HISTORY_CAVEAT

    @property
    def known(self) -> int:
        return self.totals.get(AGREES, 0) + self.totals.get(DISAGREES, 0)


def recorded_direction(defects: list[str]) -> Optional[str]:
    """'crazing' / 'shivering' from a defect list, or None if neither is noted.

    Crazing wins when both are present; the status is the same either way,
    and the caller shows the raw defect list beside it.
    """
    lowered = [str(defect).lower() for defect in defects or []]
    if any(CRAZING_STEM in defect for defect in lowered):
        return "crazing"
    if any(SHIVERING_STEM in defect for defect in lowered):
        return "shivering"
    return None


def _coe_from_snapshot(snapshot: dict, target_cone: Optional[str]) -> tuple[Optional[float], str]:
    """(COE, source) for a revision snapshot, preferring what it froze."""
    chemistry = snapshot.get("chemistry") or {}
    stored = chemistry.get("coe_x10_7")
    if isinstance(stored, (int, float)) and stored > 0:
        return float(stored), SOURCE_FROZEN
    frozen = frozen_materials(snapshot)
    if frozen:
        items = [
            (frozen[item["material_id"]], item["amount"])
            for item in snapshot.get("items", [])
            if item.get("material_id") in frozen and item.get("amount", 0) > 0
        ]
        summary = summarize_chemistry(items, target_cone or None)
        coe = summary.get("coe_x10_7")
        if isinstance(coe, (int, float)) and coe > 0:
            return float(coe), SOURCE_FROZEN
    return None, SOURCE_NONE


def estimated_coe_for_recipe(conn: sqlite3.Connection, recipe_id: int) -> Optional[float]:
    """The current-library COE estimate for a recipe, or None.

    Used as the fallback when no fired revision carries frozen chemistry, and
    as the value a physical test's measured COE is shown beside. It is
    deliberately the current estimate: the physical-tests dialog is about the
    recipe as it stands now.
    """
    recipe = get_recipe(conn, recipe_id)
    if recipe is None:
        return None
    materials = {material.id: material for material in list_materials(conn)}
    items = [
        (materials[item.material_id], item.amount)
        for item in recipe.items
        if item.material_id in materials and item.amount > 0
    ]
    summary = summarize_chemistry(items, recipe.target_cone)
    coe = summary.get("coe_x10_7")
    return float(coe) if isinstance(coe, (int, float)) and coe > 0 else None


def predicted_risk(conn: sqlite3.Connection, firing_test: FiringTest) -> PredictedRisk:
    """The COE fit risk the app predicted for the formulation this test fired.

    `source` says where the prediction came from: the fired revision's own
    frozen chemistry, or a recomputation from today's library (with a warning
    saying so), or nothing.
    """
    risk = PredictedRisk(ok=False)

    coe: Optional[float] = None
    source = SOURCE_NONE
    revision = None
    revision_note: Optional[str] = None
    if firing_test.recipe_revision_id is not None:
        revision = get_recipe_revision(conn, firing_test.recipe_revision_id)
        if revision is not None:
            if has_frozen_chemistry(revision.snapshot):
                coe, source = _coe_from_snapshot(
                    revision.snapshot, revision.snapshot.get("target_cone") or None
                )
                if coe is None:
                    revision_note = (
                        "This firing's revision has frozen chemistry, but it has no "
                        "usable COE estimate."
                    )
            else:
                revision_note = "This firing's revision predates frozen chemistry."
                coe, source = _coe_from_snapshot(
                    revision.snapshot, revision.snapshot.get("target_cone") or None
                )
                if coe is not None:
                    source = SOURCE_CURRENT
    if coe is None:
        coe = estimated_coe_for_recipe(conn, firing_test.recipe_id)
        if coe is not None:
            source = SOURCE_CURRENT
    if coe is not None:
        if source == SOURCE_CURRENT and revision_note is not None:
            risk.warnings.append(
                revision_note
                + " The prediction below is computed from today's material analyses, "
                "not from what the recipe read when it was fired."
            )
        elif source == SOURCE_CURRENT and revision is None:
            risk.warnings.append(
                "No recorded revision for this firing -- the prediction below is "
                "computed from today's material analyses."
            )
    elif revision_note is not None:
        risk.warnings.append(revision_note)
    risk.estimated_coe = coe
    measured = latest_measured_coe(conn, firing_test.recipe_id, firing_test.id)
    measured_value = (
        measured_coe_in_app_unit(measured) if measured is not None else None
    )
    used_coe = coe
    if measured is not None and measured_value is not None:
        risk.measured_coe = measured_value
        risk.measured_date = measured.date_tested
        risk.measured_unit = COE_UNIT
        risk.measured_method = measured.method
        risk.measured_conversion_note = measured_coe_conversion_note(measured)
        used_coe = risk.measured_coe
        risk.coe_basis = BASIS_MEASURED
        measured_text = f"{risk.measured_coe:g} {COE_UNIT}"
        if risk.measured_date:
            measured_text += f" from {risk.measured_date}"
        if coe is None:
            message = (
                f"This fit check uses the measured COE {measured_text} because "
                "the app has no chemistry estimate for this formulation."
            )
        else:
            message = (
                f"This fit check uses the measured COE {measured_text} instead "
                f"of the {coe:g} estimate."
            )
        if measured.firing_test_id is None:
            message += " The measurement is not linked to a firing."
        elif measured.firing_test_id != firing_test.id:
            message += " The measurement was recorded on a different firing."
        if risk.measured_conversion_note:
            message += " " + risk.measured_conversion_note
        risk.warnings.append(message)
    elif coe is not None:
        risk.coe_basis = BASIS_ESTIMATED
    else:
        risk.warnings.append(
            "No usable COE estimate for this formulation, so crazing/shivering "
            "risk cannot be predicted."
        )
    risk.coe = used_coe

    unit_problem = latest_measured_coe_unit_problem(
        conn, firing_test.recipe_id, firing_test.id, used_record=measured
    )
    if unit_problem is not None:
        shown = (
            f"'{unit_problem.unit}'"
            if str(unit_problem.unit or "").strip()
            else "a blank unit"
        )
        when = f" on {unit_problem.date_tested}" if unit_problem.date_tested else ""
        newer = "A newer measured COE" if measured is not None else "A measured COE"
        risk.warnings.append(
            f"{newer} recorded{when} uses {shown}, not {COE_UNITS_TEXT}, "
            "so it was not used in this fit check."
        )

    body: Optional[ClayBody] = None
    if firing_test.clay_body_id is not None:
        body = get_clay_body(conn, firing_test.clay_body_id)
    if body is None:
        risk.coe = used_coe
        risk.source = source
        risk.warnings.append(
            "No clay body recorded for this firing, so there is nothing to "
            "compare the glaze's expansion against."
        )
        return risk
    risk.body_name = body.name
    risk.body_conversion_note = clay_body_coe_conversion_note(body)
    body_coe = clay_body_coe_in_app_unit(body)
    if body_coe is None:
        risk.coe = used_coe
        risk.body_coe = None
        risk.source = source
        if body.coe is None:
            message = (
                f"Clay body '{body.name}' has no COE on file, so crazing/shivering "
                "risk cannot be predicted for this pair."
            )
        else:
            message = (
                f"Clay body '{body.name}' has a COE in a unit that fit checks cannot "
                "use, so crazing/shivering risk cannot be predicted for this pair."
            )
        risk.warnings.append(message)
        return risk
    if used_coe is None:
        risk.body_coe = body_coe
        risk.source = source
        return risk

    result = check_glaze_body_compatibility(
        used_coe,
        body_coe,
        coe_is_estimate=risk.coe_basis != BASIS_MEASURED,
    )
    risk.ok = True
    risk.coe = used_coe
    risk.body_coe = body_coe
    risk.zone = result.risk_zone
    risk.direction = result.direction
    risk.source = source
    risk.warnings.extend(result.warnings)
    return risk


def outcome_matches(risk: PredictedRisk, defects: list[str]) -> str:
    """'agrees', 'disagrees' or 'unknown' for one prediction against defects.

    Only a recorded crazing/shivering defect can disagree: an empty (or
    unrelated) defect list is treated as not comparable rather than as a
    confirmation.
    """
    if not risk.ok or risk.zone == UNKNOWN:
        return UNKNOWN
    recorded = recorded_direction(defects)
    if recorded is None:
        return UNKNOWN
    if risk.zone == "low":
        # A fit failure recorded where the estimate called the pair low risk.
        return DISAGREES
    return AGREES if recorded == risk.direction else DISAGREES


def fit_history(conn: sqlite3.Connection, recipe_id: int) -> list[FitHistoryRow]:
    rows: list[FitHistoryRow] = []
    for firing in list_firing_tests(conn, recipe_id):
        risk = predicted_risk(conn, firing)
        rows.append(
            FitHistoryRow(
                firing=firing,
                predicted=risk,
                recorded_direction=recorded_direction(firing.defects),
                status=outcome_matches(risk, firing.defects),
            )
        )
    return rows


def agreement_summary(
    conn: sqlite3.Connection, recipe_id: Optional[int] = None
) -> AgreementSummary:
    """Counts per prediction zone, across one recipe or the whole library.

    No rates, no confidence intervals: the honest output is the counts plus
    the caveat, so a single agreement on a pair never reads as validation.
    """
    firings = (
        list_firing_tests(conn, recipe_id)
        if recipe_id is not None
        else [entry.firing_test for entry in list_all_firing_tests(conn)]
    )
    totals = {AGREES: 0, DISAGREES: 0, UNKNOWN: 0}
    by_zone: dict[str, dict[str, int]] = {}
    for firing in firings:
        risk = predicted_risk(conn, firing)
        status = outcome_matches(risk, firing.defects)
        totals[status] += 1
        zone_counts = by_zone.setdefault(risk.zone, {AGREES: 0, DISAGREES: 0, UNKNOWN: 0})
        zone_counts[status] += 1
    return AgreementSummary(totals=totals, by_zone=by_zone)


def format_prediction(risk: PredictedRisk) -> str:
    if not risk.ok or risk.zone == UNKNOWN:
        return "unknown"
    if risk.zone == "low":
        return "low"
    return f"{risk.zone} · {risk.direction}" if risk.direction else risk.zone


def format_coe_used(risk: PredictedRisk) -> str:
    """A short label for the expansion value the fit check used."""
    if risk.coe_basis == BASIS_MEASURED and risk.measured_coe is not None:
        return f"measured {risk.measured_coe:g}"
    if risk.estimated_coe is not None:
        return f"estimated {risk.estimated_coe:g}"
    return "—"


def format_summary(summary: AgreementSummary) -> str:
    return (
        f"{summary.totals[AGREES]} agree · {summary.totals[DISAGREES]} disagree · "
        f"{summary.totals[UNKNOWN]} not comparable"
    )


def body_warnings(
    conn: sqlite3.Connection,
    recipe_id: int,
    clay_body_id: int,
    exclude_firing_id: Optional[int] = None,
) -> list[str]:
    """What this recipe has already done on this body, as warnings.

    Used before saving a new firing (or duplicating a recipe) to surface a
    combination that has failed before. Returns an empty list when nothing
    precedented, and always labels the evidence as the user's own history.
    """
    body = get_clay_body(conn, clay_body_id)
    body_name = body.name if body is not None else f"clay body {clay_body_id}"
    messages: list[str] = []
    crazing_dates: list[str] = []
    shivering_dates: list[str] = []
    unexpected_crazing = False
    for firing in list_firing_tests(conn, recipe_id):
        if exclude_firing_id is not None and firing.id == exclude_firing_id:
            continue
        if firing.clay_body_id != clay_body_id:
            continue
        recorded = recorded_direction(firing.defects)
        if recorded is None:
            continue
        risk = predicted_risk(conn, firing)
        when = firing.date_fired or "an undated firing"
        if recorded == "crazing":
            crazing_dates.append(when)
            if risk.ok and risk.zone == "low":
                unexpected_crazing = True
        else:
            shivering_dates.append(when)
    if crazing_dates:
        messages.append(
            f"This recipe has crazed on {body_name} before ({', '.join(crazing_dates)})."
            + (" It did so even though the COE comparison called the pair low risk."
               if unexpected_crazing else "")
        )
    if shivering_dates:
        messages.append(
            f"This recipe has shivered on {body_name} before "
            f"({', '.join(shivering_dates)}) -- flaking glaze at edges/rims is a "
            "safety concern on functional ware."
        )
    if messages:
        messages.append(HISTORY_CAVEAT)
    return messages


NO_BODY_WARNING = (
    "No clay body is recorded on this firing, so its fit cannot be checked "
    "against this recipe's past results on a body."
)


def firing_history_warnings(
    conn: sqlite3.Connection, firing_test: FiringTest
) -> list[str]:
    """`body_warnings` for the body recorded on this firing, excluding itself.

    Empty when no body is recorded: the firing dialog asks only about past
    failures before saving, not about the missing body.
    """
    if firing_test.clay_body_id is None:
        return []
    return body_warnings(
        conn,
        firing_test.recipe_id,
        firing_test.clay_body_id,
        exclude_firing_id=firing_test.id,
    )


def firing_warnings(conn: sqlite3.Connection, firing_test: FiringTest) -> list[str]:
    """Every fit warning for this firing.

    A firing saved without a body gets a note that its fit cannot be checked;
    with a body it gets the pairing's past failures.
    """
    if firing_test.clay_body_id is None:
        return [NO_BODY_WARNING]
    return firing_history_warnings(conn, firing_test)

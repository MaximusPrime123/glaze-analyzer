"""
Pure helpers for a kiln firing schedule: the ramp/hold steps a firing test
records, validation, and the one-line summary shown wherever a schedule is
read back.

No Qt here on purpose -- the schedule is plain data stored as JSON in
`firing_tests.schedule_json`, `firings.schedule_json` and
`kiln_schedules.steps_json`, and the rules (a ramp needs a positive rate, a
target and hold can't be negative) are worth testing without a widget.

This module is the single home for those rules. `ui/schedule_logic.py` is a
thin re-export kept for the widgets and suites that have imported it since the
firing history was added; core modules import this one directly, because core
must never import from ui.
"""

from __future__ import annotations

import math

RATE = "rate_c_per_hour"
TARGET = "target_c"
HOLD = "hold_min"


def _number(value) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def normalize_step(step: dict | None) -> dict | None:
    """One step as floats, or None when it has no usable rate/target.

    A missing hold means "no soak", not "invalid" -- plenty of schedules only
    record ramps. A missing rate or target is unusable: a step without them
    cannot be run or read back.
    """
    if not isinstance(step, dict):
        return None
    rate = _number(step.get(RATE))
    target = _number(step.get(TARGET))
    hold = _number(step.get(HOLD, 0))
    if (
        rate is None
        or target is None
        or not math.isfinite(rate)
        or not math.isfinite(target)
        or (hold is not None and not math.isfinite(hold))
    ):
        return None
    return {RATE: rate, TARGET: target, HOLD: 0.0 if hold is None else hold}


def normalize_schedule(steps) -> list[dict]:
    """Every usable step, in order; unusable entries are dropped."""
    return [
        normalized
        for normalized in (normalize_step(step) for step in (steps or []))
        if normalized is not None
    ]


def validate_schedule(steps) -> list[str]:
    """Plain-language problems, one per bad step; empty means it is usable.

    Kept identical to what the dialog refuses on, so a schedule that reads
    back correctly in the history was also accepted when it was entered.
    """
    errors: list[str] = []
    for index, step in enumerate(steps or [], start=1):
        normalized = normalize_step(step)
        if normalized is None:
            errors.append(f"Step {index}: enter a rate and a target temperature.")
            continue
        if normalized[RATE] <= 0:
            errors.append(f"Step {index}: the rate must be greater than 0 \u00b0C/h.")
        if normalized[TARGET] < 0:
            errors.append(f"Step {index}: the target temperature cannot be negative.")
        if normalized[HOLD] < 0:
            errors.append(f"Step {index}: the hold cannot be negative.")
    return errors


def step_summary(step: dict | None) -> str:
    normalized = normalize_step(step)
    if normalized is None:
        return ""
    text = f"{normalized[RATE]:g} \u00b0C/h to {normalized[TARGET]:g} \u00b0C"
    if normalized[HOLD] > 0:
        text += f", hold {normalized[HOLD]:g} min"
    return text


def schedule_summary(steps) -> str:
    """`120 °C/h to 600 °C, hold 20 min · 80 °C/h to 1225 °C, hold 10 min`."""
    parts = [step_summary(step) for step in (steps or [])]
    return " \u00b7 ".join(part for part in parts if part)

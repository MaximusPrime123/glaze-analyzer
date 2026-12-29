"""
Trust audit for the materials that feed the chemistry engine.

Every number this app produces -- UMF, COE, cone estimate, Stull position,
boron target, durability verdict -- is derived from the oxide analysis stored
against each material. The seed set is a starting point and user-added materials
are entered by hand, so some of those analyses are approximate, incomplete, or
simply absent. That is fine; what is not fine is not knowing which recipes are
resting on them.

This module reports exactly that, for materials that are actually in a saved
recipe (an unused material cannot distort anything, so auditing it would just
be noise). It does not try to correct anything: the fix is the user confirming
or replacing the analysis in the materials editor.

Codes and severity:
  - no_analysis  (high)   -- no oxide analysis at all, so the engine treats the
                            material as contributing nothing.
  - total_off    (high)   -- oxides + LOI is more than `tolerance` away from
                            100%, so something is missing or double-counted.
  - unverified   (medium) -- the data is user-entered/unconfirmed rather than
                            seeded or checked. Suppressed when there is no
                            analysis at all, since "nothing recorded" already
                            says everything this row would.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from typing import Optional

from core.models import Material, list_materials

# How far an analysis may be from 100% before it is worth flagging. Real
# published analyses routinely land within a point or two (unreported traces,
# rounding); several points usually means a missing oxide or a double-counted
# one.
DEFAULT_TOLERANCE = 3.0

SEVERITY_HIGH = "high"
SEVERITY_MEDIUM = "medium"
SEVERITY_LOW = "low"

_SEVERITY_RANK = {SEVERITY_HIGH: 0, SEVERITY_MEDIUM: 1, SEVERITY_LOW: 2}


@dataclass(frozen=True)
class AuditFinding:
    """One reason to distrust one material, and where it is used."""

    material_id: int
    material_name: str
    code: str
    severity: str
    detail: str
    recipe_names: list[str] = field(default_factory=list)

    @property
    def used_in(self) -> str:
        """Recipe names as one display string."""
        return ", ".join(self.recipe_names) if self.recipe_names else "—"


def analysis_total(material: Material) -> float:
    """Oxides + LOI as a percentage of the raw material."""
    return round(sum(material.oxide_analysis.values()) + (material.loi or 0.0), 2)


def format_analysis_total(material: Material) -> str:
    """Human-readable total, or an explicit statement that there isn't one."""
    if not material.oxide_analysis:
        return "no oxide analysis"
    total = analysis_total(material)
    loi = "LOI not recorded" if material.loi is None else f"LOI {material.loi:g}%"
    return f"{total:g}% (oxides + LOI; {loi})"


def off_total_value(
    material: Material, tolerance: float = DEFAULT_TOLERANCE
) -> Optional[float]:
    """The analysis total when it is more than `tolerance` from 100%, else None.

    A material with no oxides returns None -- the missing-analysis warning
    covers that case instead of calling it an off-total analysis.
    """
    if not material.oxide_analysis:
        return None
    total = analysis_total(material)
    return total if abs(total - 100.0) > tolerance else None


def _recipes_using_materials(conn: sqlite3.Connection) -> dict[int, list[str]]:
    """material_id -> sorted recipe names that use it in any section."""
    usage: dict[int, set[str]] = {}
    rows = conn.execute(
        """
        SELECT ri.material_id AS material_id, r.name AS recipe_name
        FROM recipe_items ri
        JOIN recipes r ON r.id = ri.recipe_id
        """
    ).fetchall()
    for row in rows:
        usage.setdefault(row["material_id"], set()).add(row["recipe_name"])
    return {material_id: sorted(names) for material_id, names in usage.items()}


def audit_materials(conn: sqlite3.Connection, tolerance: float = DEFAULT_TOLERANCE) -> list[AuditFinding]:
    """Findings for every in-use material whose analysis cannot be trusted.

    Unused materials are excluded on purpose. `tolerance` is in percentage
    points, so the default 3.0 flags an analysis totalling 96.9% or 103.1% but
    leaves a normal 99.4% alone.
    """
    usage = _recipes_using_materials(conn)
    findings: list[AuditFinding] = []

    for material in list_materials(conn):
        if material.id is None or material.id not in usage:
            continue
        names = usage[material.id]

        if not material.oxide_analysis:
            findings.append(
                AuditFinding(
                    material_id=material.id,
                    material_name=material.name,
                    code="no_analysis",
                    severity=SEVERITY_HIGH,
                    detail=(
                        "No oxide analysis recorded, so this material adds nothing to the "
                        "UMF/COE/cone numbers for the recipes that use it."
                    ),
                    recipe_names=names,
                )
            )
            continue  # "unverified" would only repeat what this row already says

        total = off_total_value(material, tolerance)
        if total is not None:
            deviation = abs(total - 100.0)
            direction = "low" if total < 100.0 else "high"
            findings.append(
                AuditFinding(
                    material_id=material.id,
                    material_name=material.name,
                    code="total_off",
                    severity=SEVERITY_HIGH,
                    detail=(
                        f"{format_analysis_total(material)} -- {deviation:.1f} points {direction}; "
                        "an oxide, a LOI value, or a duplicate entry is probably missing."
                    ),
                    recipe_names=names,
                )
            )

        if not material.verified:
            findings.append(
                AuditFinding(
                    material_id=material.id,
                    material_name=material.name,
                    code="unverified",
                    severity=SEVERITY_MEDIUM,
                    detail=(
                        "Marked unverified (manual entry or unconfirmed source). "
                        "Check it against a supplier data sheet if the recipe's numbers matter."
                    ),
                    recipe_names=names,
                )
            )

    findings.sort(key=lambda finding: (_SEVERITY_RANK.get(finding.severity, 9), finding.material_name.lower(), finding.code))
    return findings


def findings_for_material(findings: list[AuditFinding], material_id: int) -> list[AuditFinding]:
    """The rows belonging to one material -- used by the audit screen's editor."""
    return [finding for finding in findings if finding.material_id == material_id]


def summarise(findings: list[AuditFinding]) -> str:
    """A one-line count for an empty/non-empty state label."""
    if not findings:
        return "Every material used in a saved recipe has a usable analysis."
    high = sum(1 for finding in findings if finding.severity == SEVERITY_HIGH)
    medium = sum(1 for finding in findings if finding.severity == SEVERITY_MEDIUM)
    parts = []
    if high:
        parts.append(f"{high} high")
    if medium:
        parts.append(f"{medium} medium")
    return f"{len(findings)} finding(s): " + ", ".join(parts)

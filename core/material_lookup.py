"""
Find a material's published analysis by name, from data the app already has.

Typing an oxide analysis from a supplier sheet is slow and easy to get
wrong. Two sources can answer the question instead: the user's own library
(which holds the seeded reference materials, plus any corrections made to
them) and the bundled seed list (an analysis the user deleted from the
library is still known). Nothing here touches the network -- the app has no
search API integration -- and nothing here needs Qt, so the matching rules
can be tested on their own.

`find_analyses` returns matches best-first. A material with no analysis is
never offered: choosing it would fill in nothing.

`plan_analysis_fill` uses the same lookup for a bulk fill: it proposes an
analysis for each audited material when its name or alias is an exact match.
`apply_analysis_fill` writes the confirmed proposals. Both work offline.
"""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass
from typing import Sequence

from core.materials_audit import AuditFinding
from core.models import Material, get_material, update_material
from core.seed_data import SEED_MATERIALS

# Where a match came from. The dialog shows this so the user knows whether
# the numbers are theirs or the bundled starting point.
LIBRARY = "library"
REFERENCE = "reference"

# More than this and the list is a wall of near-misses rather than a choice.
MAX_MATCHES = 8

_NON_ALNUM = re.compile(r"[^a-z0-9]+")


@dataclass(frozen=True)
class AnalysisMatch:
    """One candidate analysis, ready to fill the Add Material form."""

    name: str
    aliases: tuple[str, ...]
    category: str
    oxide_analysis: dict[str, float]
    loi: float | None
    source_notes: str
    source: str
    material_id: int | None = None
    verified: bool = True

    @property
    def label(self) -> str:
        """The text the dialog lists, naming the source in plain words."""
        where = "your library" if self.source == LIBRARY else "reference list"
        return f"{self.name} ({where})"


# Plain labels for the audit findings that the bulk fill acts on.
FILL_REASON_LABELS = {
    "no_analysis": "No analysis",
    "total_off": "Total off 100%",
    "unverified": "Unverified",
}


@dataclass(frozen=True)
class FillProposal:
    """One audited material that an exact match can fill."""

    material_id: int
    material_name: str
    problem_codes: tuple[str, ...]
    match: AnalysisMatch
    current_analysis: dict[str, float]
    current_loi: float | None

    @property
    def problem_text(self) -> str:
        return ", ".join(
            FILL_REASON_LABELS.get(code, code) for code in self.problem_codes
        )


def normalize(text: str) -> str:
    """Lower-case a name and squash it to single spaces between letters.

    "Frit 3134", "frit-3134" and "  Frit   3134 " all become "frit 3134",
    so punctuation and spacing never stop an obvious match.
    """
    return _NON_ALNUM.sub(" ", text.lower()).strip()


def match_rank(query: str, candidate: str) -> int | None:
    """How well `candidate` answers `query`; lower is better, None is no match.

    The order runs from the most certain answer to the loosest: the same
    name, a name the typed text starts (`custer` -> `Custer Feldspar`), a
    name that starts the typed text (a pasted `Custer Feldspar cone 10`
    line), a name the typed text appears inside, and finally every typed
    word appearing somewhere in the name.
    """
    query_norm = normalize(query)
    candidate_norm = normalize(candidate)
    if not query_norm or not candidate_norm:
        return None
    if query_norm == candidate_norm:
        return 0
    if candidate_norm.startswith(query_norm):
        return 1
    if query_norm.startswith(candidate_norm):
        return 2
    if query_norm in candidate_norm:
        return 3
    words = query_norm.split()
    if words and all(word in candidate_norm.split() for word in words):
        return 4
    return None


def _best_rank(query: str, name: str, aliases: Sequence[str]) -> int | None:
    ranks = [match_rank(query, name)]
    ranks.extend(match_rank(query, alias) for alias in aliases)
    found = [rank for rank in ranks if rank is not None]
    return min(found) if found else None


def find_analyses(
    query: str,
    materials: Sequence[Material] | None = None,
    include_reference: bool = True,
) -> list[AnalysisMatch]:
    """Analyses that answer `query`, best match first (at most MAX_MATCHES).

    `materials` is the user's library, usually `MaterialsCache.materials`.
    The bundled reference list is consulted for names the library does not
    already hold an analysis for, so a user's corrected numbers win over the
    seed figures instead of both being offered.
    """
    if not normalize(query):
        return []

    matches: list[AnalysisMatch] = []
    seen: set[str] = set()
    library_names: set[str] = set()
    ranked: list[tuple[int, int, str, AnalysisMatch]] = []

    def consider(rank: int | None, match: AnalysisMatch) -> None:
        if rank is None:
            return
        key = normalize(match.name)
        if key in seen:
            return
        if not match.oxide_analysis:
            return
        seen.add(key)
        ranked.append((rank, len(match.name), match.name.lower(), match))

    for material in materials or ():
        if material.oxide_analysis:
            # A library material covers all the names it answers to, so the
            # reference entry for the same material is not offered again under
            # another spelling.
            library_names.add(normalize(material.name))
            library_names.update(
                normalize(alias) for alias in material.aliases if normalize(alias)
            )
        consider(
            _best_rank(query, material.name, material.aliases),
            AnalysisMatch(
                name=material.name,
                aliases=tuple(material.aliases),
                category=material.category,
                oxide_analysis=dict(material.oxide_analysis),
                loi=material.loi,
                source_notes=material.source_notes,
                source=LIBRARY,
                material_id=material.id,
                verified=bool(material.verified),
            ),
        )

    if include_reference:
        for entry in SEED_MATERIALS:
            entry_names = {normalize(entry["name"])} | {
                normalize(alias) for alias in entry["aliases"]
            }
            if entry_names & library_names:
                continue
            consider(
                _best_rank(query, entry["name"], entry["aliases"]),
                AnalysisMatch(
                    name=entry["name"],
                    aliases=tuple(entry["aliases"]),
                    category=entry["category"],
                    oxide_analysis=dict(entry["oxide_analysis"]),
                    loi=entry["loi"],
                    source_notes=entry["source_notes"],
                    source=REFERENCE,
                    verified=bool(entry.get("verified", True)),
                ),
            )

    ranked.sort(key=lambda item: item[:3])
    matches = [item[3] for item in ranked[:MAX_MATCHES]]
    return matches


def _exact_match(
    material: Material, sources: Sequence[Material]
) -> AnalysisMatch | None:
    """The first exact name or alias match for `material` in `sources`."""
    for query in (material.name, *material.aliases):
        key = normalize(query)
        if not key:
            continue
        for match in find_analyses(query, sources):
            if any(
                normalize(name) == key for name in (match.name, *match.aliases)
            ):
                return match
    return None


def plan_analysis_fill(
    materials: Sequence[Material],
    findings: Sequence[AuditFinding],
) -> tuple[list[FillProposal], list[str]]:
    """Propose fills for the audited materials, and name the ones with no match.

    Only an exact name or alias match is offered. A loose match is fine in
    the Add Material form, where the user picks one row, but a bulk fill must
    not quietly give several materials a near-miss analysis. No flagged
    material is used as a source, so an untrusted analysis cannot feed
    another fill or replace itself with the same numbers.
    """
    by_id = {material.id: material for material in materials if material.id is not None}
    order: list[int] = []
    codes_by_id: dict[int, list[str]] = {}
    for finding in findings:
        material_id = finding.material_id
        if material_id not in codes_by_id:
            order.append(material_id)
            codes_by_id[material_id] = []
        if finding.code not in codes_by_id[material_id]:
            codes_by_id[material_id].append(finding.code)

    sources = [material for material in materials if material.id not in set(order)]
    proposals: list[FillProposal] = []
    unmatched: list[str] = []
    for material_id in order:
        material = by_id.get(material_id)
        if material is None:
            continue
        match = _exact_match(material, sources)
        if match is None:
            unmatched.append(material.name)
            continue
        proposals.append(
            FillProposal(
                material_id=material_id,
                material_name=material.name,
                problem_codes=tuple(codes_by_id[material_id]),
                match=match,
                current_analysis=dict(material.oxide_analysis),
                current_loi=material.loi,
            )
        )
    return proposals, unmatched


def apply_analysis_fill(
    conn: sqlite3.Connection, proposals: Sequence[FillProposal]
) -> int:
    """Write each proposal's analysis, LOI and verified flag to its material.

    The name, aliases, category, cost and existing source notes are kept. The
    source notes are filled only when they are empty, like the material form.
    Returns the number of materials written.
    """
    updated = 0
    for proposal in proposals:
        material = get_material(conn, proposal.material_id)
        if material is None:
            continue
        match = proposal.match
        material.oxide_analysis = dict(match.oxide_analysis)
        material.loi = match.loi
        material.verified = match.verified
        if not material.source_notes.strip():
            material.source_notes = match.source_notes
        update_material(conn, material)
        updated += 1
    return updated

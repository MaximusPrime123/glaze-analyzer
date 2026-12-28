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
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Sequence

from core.models import Material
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

    @property
    def label(self) -> str:
        """The text the dialog lists, naming the source in plain words."""
        where = "your library" if self.source == LIBRARY else "reference list"
        return f"{self.name} ({where})"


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
                ),
            )

    ranked.sort(key=lambda item: item[:3])
    matches = [item[3] for item in ranked[:MAX_MATCHES]]
    return matches

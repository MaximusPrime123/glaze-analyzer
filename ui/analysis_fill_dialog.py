"""
Preview for the bulk analysis fill.

The Materials Audit screen proposes a known analysis for each material whose
own analysis is missing or untrusted, using an exact name or alias match from
the library or the bundled reference list. This window shows the current
analysis beside the proposed one before anything is written, and names the
flagged materials that have no exact match. Only the Fill analyses button
saves the proposals.
"""

from __future__ import annotations

from typing import Optional, Sequence

from PySide6.QtWidgets import (
    QDialogButtonBox,
    QLabel,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.material_import import OXIDE_SYMBOLS
from core.material_lookup import FillProposal
from ui.screen_fit import ScreenFittingDialog
from ui.table_cells import compact_table, tooltip_cells

COL_MATERIAL = 0
COL_PROBLEM = 1
COL_SOURCE = 2
COL_CURRENT = 3
COL_NEW = 4


def _analysis_text(oxides: dict[str, float], loi: Optional[float]) -> str:
    values = [
        f"{symbol} {oxides[symbol]:g}%"
        for symbol in OXIDE_SYMBOLS
        if symbol in oxides
    ]
    values += [
        f"{symbol} {oxides[symbol]:g}%"
        for symbol in sorted(set(oxides) - set(OXIDE_SYMBOLS))
    ]
    if loi is not None:
        values.append(f"LOI {loi:g}%")
    if not values:
        return "no analysis"
    total = sum(oxides.values()) + (loi or 0.0)
    return ", ".join(values) + f" (total {total:g}%)"


class AnalysisFillDialog(ScreenFittingDialog):
    """List proposed fills and ask before saving them."""

    def __init__(
        self,
        proposals: Sequence[FillProposal],
        unmatched: Sequence[str],
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self.proposals = list(proposals)
        self.unmatched = list(unmatched)
        self.setWindowTitle("Fill material analyses")
        self.resize(880, 420)

        intro = QLabel(
            "This preview shows each flagged material with an exact name or alias "
            "match in your library or the starter list. Nothing is saved until you "
            "choose Fill analyses.",
            self,
        )
        intro.setWordWrap(True)

        self.summary_label = QLabel(self)
        self.summary_label.setWordWrap(True)
        if self.proposals:
            summary = (
                f"{len(self.proposals)} material(s) can be filled from a known "
                "analysis."
            )
        else:
            summary = (
                "No flagged material has an exact match in your library or the "
                "starter list."
            )
        if self.unmatched:
            shown = ", ".join(self.unmatched[:6])
            if len(self.unmatched) > 6:
                shown += f" … and {len(self.unmatched) - 6} more"
            summary += (
                f" {len(self.unmatched)} material(s) have no exact match and will "
                f"stay unchanged: {shown}."
            )
        self.summary_label.setText(summary)

        self.table = QTableWidget(len(self.proposals), 5, self)
        self.table.setHorizontalHeaderLabels(
            ["Material", "Why flagged", "Fill from", "Current analysis", "New analysis"]
        )
        self.table.setAccessibleName("Proposed material analysis fills")
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.verticalHeader().setVisible(False)
        compact_table(
            self.table,
            fit_columns=(COL_PROBLEM,),
            stretch_columns=(COL_MATERIAL, COL_SOURCE, COL_CURRENT, COL_NEW),
        )
        for row, proposal in enumerate(self.proposals):
            match = proposal.match
            values = [
                proposal.material_name,
                proposal.problem_text,
                match.label,
                _analysis_text(proposal.current_analysis, proposal.current_loi),
                _analysis_text(match.oxide_analysis, match.loi),
            ]
            for column, text in enumerate(values):
                self.table.setItem(row, column, QTableWidgetItem(text))
        tooltip_cells(self.table)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            self,
        )
        self.fill_button = buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.fill_button.setText("Fill analyses")
        self.fill_button.setAccessibleName("Fill the proposed material analyses")
        self.fill_button.setEnabled(bool(self.proposals))
        cancel_button = buttons.button(QDialogButtonBox.StandardButton.Cancel)
        cancel_button.setAccessibleName("Cancel filling material analyses")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(intro)
        layout.addWidget(self.summary_label)
        layout.addWidget(self.table, 1)
        layout.addWidget(buttons)

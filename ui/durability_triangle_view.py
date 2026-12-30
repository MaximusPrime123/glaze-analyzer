"""Dedicated durability triangle view for the open recipe.

Uses the same core.chemistry.durability_triangle position and chart widget as
the Chemistry Summary tab. The larger view adds the recipe name, caption, risk
reasons, flagged oxides and the standard caveat.
"""

from __future__ import annotations

from html import escape
from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel, QPlainTextEdit, QVBoxLayout, QWidget

from core.chemistry.durability_triangle import TrianglePosition
from ui.chemistry_formatting import format_triangle_summary
from ui.durability_triangle_widget import DurabilityTriangleWidget


class DurabilityTriangleView(QWidget):
    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.heading = QLabel(self)
        self.heading.setTextFormat(Qt.TextFormat.RichText)
        self.heading.setAccessibleName("Durability triangle recipe")

        self.chart = DurabilityTriangleWidget(self)
        self.chart.setAccessibleName("Durability triangle chart")
        self.chart.setMinimumHeight(320)

        self.caption = QLabel(self)
        self.caption.setWordWrap(True)

        self.notes = QPlainTextEdit(self)
        self.notes.setReadOnly(True)
        self.notes.setMaximumHeight(160)
        self.notes.setAccessibleName("Durability triangle notes")

        layout = QVBoxLayout(self)
        layout.addWidget(self.heading)
        layout.addWidget(self.chart, 1)
        layout.addWidget(self.caption)
        layout.addWidget(self.notes)

        self.set_recipe(None, "")

    def set_recipe(
        self, position: Optional[TrianglePosition], recipe_name: str = ""
    ) -> None:
        name = recipe_name.strip() or "Untitled recipe"
        self.heading.setText(f"<b>Durability triangle</b> — {escape(name)}")
        self.chart.set_position(position)
        if position is None:
            self.caption.setText("No recipe chemistry yet.")
            self.caption.setStyleSheet("color: #666;")
            self.notes.setPlainText("")
            return
        self.caption.setText(format_triangle_summary(position))
        if position.risk_zone in ("moderate", "high"):
            self.caption.setStyleSheet("color: #c62828; font-weight: bold;")
        else:
            self.caption.setStyleSheet("color: #666;")
        lines = [f"• {reason}" for reason in position.risk_reasons]
        for flag in position.oxide_flags:
            lines.append(
                f"• [{flag.risk_level.upper()}] {flag.oxide} "
                f"({flag.umf_value:.2f} UMF): {flag.note}"
            )
        lines.extend(f"• {warning}" for warning in position.warnings)
        self.notes.setPlainText("\n\n".join(lines))

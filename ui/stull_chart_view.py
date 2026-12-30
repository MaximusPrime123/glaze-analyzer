"""Dedicated Stull chart view for the open recipe.

Uses the same core.chemistry.stull position and chart widget as the Chemistry
Summary tab. The larger view adds the recipe name, legend, caption and the
region notes so the chart can be read on its own.
"""

from __future__ import annotations

from html import escape
from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel, QPlainTextEdit, QVBoxLayout, QWidget

from core.chemistry.stull import StullPosition
from ui.chemistry_formatting import format_stull_summary
from ui.stull_chart_widget import StullChartWidget, stull_legend_html


class StullChartView(QWidget):
    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.heading = QLabel(self)
        self.heading.setTextFormat(Qt.TextFormat.RichText)
        self.heading.setAccessibleName("Stull chart recipe")

        self.chart = StullChartWidget(self)
        self.chart.setAccessibleName("Stull chart")
        self.chart.setMinimumHeight(320)

        self.legend = QLabel(self)
        self.legend.setTextFormat(Qt.TextFormat.RichText)
        self.legend.setWordWrap(True)
        self.legend.setText(stull_legend_html())
        self.legend.setStyleSheet("font-size: 11px; color: #444;")

        self.caption = QLabel(self)
        self.caption.setWordWrap(True)

        self.notes = QPlainTextEdit(self)
        self.notes.setReadOnly(True)
        self.notes.setMaximumHeight(130)
        self.notes.setAccessibleName("Stull chart notes")

        layout = QVBoxLayout(self)
        layout.addWidget(self.heading)
        layout.addWidget(self.chart, 1)
        layout.addWidget(self.legend)
        layout.addWidget(self.caption)
        layout.addWidget(self.notes)

        self.set_recipe(None, "")

    def set_recipe(
        self, position: Optional[StullPosition], recipe_name: str = ""
    ) -> None:
        name = recipe_name.strip() or "Untitled recipe"
        self.heading.setText(f"<b>Stull chart</b> — {escape(name)}")
        self.chart.set_position(position)
        if position is None:
            self.caption.setText("No recipe chemistry yet.")
            self.notes.setPlainText("")
            return
        self.caption.setText(format_stull_summary(position))
        self.notes.setPlainText(
            "\n\n".join(f"• {warning}" for warning in position.warnings)
        )

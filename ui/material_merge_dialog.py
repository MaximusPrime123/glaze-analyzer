"""
Merge two material rows that are really the same material.

The preview is the important part: after choosing the row to keep (target) and
the row to fold in (source), the dialog states exactly what will move -- how
many recipes are re-pointed, which rows are dropped because a recipe already
used both, whether inventories are summed or left alone, and which aliases are
added. Merging is destructive (the source row is deleted), so it never happens
off a single click without that preview and a confirmation.

The target keeps its name, verified flag and usage ranking; the source becomes
an alias. See core.material_merge for the full set of rules.
"""

from __future__ import annotations

import sqlite3
from typing import Optional

from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from core.material_merge import merge_materials, preview_merge
from ui.error_reporting import report_write_failure
from ui.materials_cache import MaterialsCache


class MaterialMergeDialog(QDialog):
    def __init__(
        self,
        cache: MaterialsCache,
        parent: Optional[QWidget] = None,
        preselect: Optional[tuple[str, str]] = None,
    ):
        super().__init__(parent)
        self._cache = cache
        self.merged = False
        self.last_report = None

        self.setWindowTitle("Merge duplicate materials")
        self.resize(620, 460)

        intro = QLabel(
            "Fold one material row into another. The row you keep keeps its name and "
            "verified flag; the other row's name and aliases become aliases of it.",
            self,
        )
        intro.setWordWrap(True)

        self.target_combo = QComboBox(self)
        self.source_combo = QComboBox(self)
        for combo in (self.target_combo, self.source_combo):
            for material in sorted(cache.materials, key=lambda m: m.name.casefold()):
                combo.addItem(material.name, material.id)
            combo.currentIndexChanged.connect(self._refresh_preview)

        form = QFormLayout()
        form.addRow("Keep this material", self.target_combo)
        form.addRow("Merge in this one", self.source_combo)

        self.preview = QPlainTextEdit(self)
        self.preview.setReadOnly(True)
        self.preview.setPlaceholderText("Choose two different materials to see what will happen.")

        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel, self)
        self.merge_btn = QPushButton("Merge…", self)
        self.merge_btn.setEnabled(False)
        self.merge_btn.clicked.connect(self._on_merge)
        self.buttons.addButton(self.merge_btn, QDialogButtonBox.ButtonRole.AcceptRole)
        self.buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(intro)
        layout.addLayout(form)
        layout.addWidget(QLabel("What this will do", self))
        layout.addWidget(self.preview, 1)
        layout.addWidget(self.buttons)

        if preselect is not None and len(preselect) == 2:
            # Opened from a row of the library check, so start on that pair.
            for combo, name in zip((self.target_combo, self.source_combo), preselect):
                index = combo.findText(name)
                if index >= 0:
                    combo.setCurrentIndex(index)

        self._refresh_preview()

    def _selected(self) -> tuple[Optional[int], Optional[int]]:
        return self.target_combo.currentData(), self.source_combo.currentData()

    def _refresh_preview(self) -> None:
        target_id, source_id = self._selected()
        if target_id is None or source_id is None or target_id == source_id:
            self.preview.setPlainText(
                "Choose two different materials. The one under \"Keep this material\" survives."
            )
            self.merge_btn.setEnabled(False)
            return
        try:
            report = preview_merge(self._cache.conn, target_id, source_id)
        except (ValueError, sqlite3.Error) as exc:
            self.preview.setPlainText(str(exc))
            self.merge_btn.setEnabled(False)
            return

        lines = [
            f"Recipes re-pointed to {report.target_name}: {len(report.moved_recipe_ids)}",
        ]
        if report.moved_recipe_ids:
            lines.append("  " + ", ".join(f"#{rid}" for rid in report.moved_recipe_ids[:15]))
        if report.dropped_rows:
            lines.append(
                f"Rows dropped (recipe already used {report.target_name}): {len(report.dropped_rows)}"
            )
            for recipe_id, amount, unit in report.dropped_rows[:10]:
                lines.append(f"  recipe #{recipe_id}: {amount:g} {unit}")
        if report.aliases_added:
            lines.append("Aliases added: " + ", ".join(report.aliases_added))
        if report.adopted_analysis:
            lines.append(f"{report.target_name} takes {report.source_name}'s oxide analysis (it had none).")
        if report.inventory_note:
            lines.append("Inventory: " + report.inventory_note)
        lines.append("")
        lines.append(f'"{report.source_name}" will be deleted after the merge.')
        self.preview.setPlainText("\n".join(lines))
        self.merge_btn.setEnabled(True)

    def _on_merge(self) -> None:
        target_id, source_id = self._selected()
        if target_id is None or source_id is None:
            return
        target_name = self.target_combo.currentText()
        source_name = self.source_combo.currentText()
        confirm = QMessageBox.question(
            self,
            "Merge materials",
            f'Merge "{source_name}" into "{target_name}"?\n\n'
            f'"{source_name}" will be deleted. Its recipes, stock and aliases move to '
            f'"{target_name}", and any row a recipe already had for "{target_name}" is kept.',
        )
        if confirm != QMessageBox.StandardButton.Yes:
            return
        try:
            report = merge_materials(self._cache.conn, target_id, source_id)
        except (ValueError, sqlite3.Error) as exc:
            report_write_failure(
                self,
                "Couldn't merge those materials",
                exc,
                summary="Nothing was changed.",
            )
            return
        self._cache.refresh()
        self.merged = True
        self.last_report = report
        QMessageBox.information(self, "Materials merged", report.summary)
        self.accept()

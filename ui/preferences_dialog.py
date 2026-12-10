"""
Preferences dialog: the handful of defaults that used to be hardcoded.

Deliberately small. It edits settings that have a visible effect and a safe
range -- default amount unit, backup retention and staleness, draft autosave
interval, and whether to reopen the last recipe -- and nothing that would need
a database to explain.

Values are written through `AppSettings`, so the clamping and the key names
live in one place. The dialog only shows what it read and writes what it shows.
"""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from core.backup import BACKUP_KEEP, BACKUP_STALE_DAYS
from ui.settings import (
    AMOUNT_UNITS,
    DEFAULT_DRAFT_AUTOSAVE_SECONDS,
    MAX_BACKUP_KEEP,
    MAX_DRAFT_SECONDS,
    MAX_STALE_DAYS,
    MIN_BACKUP_KEEP,
    MIN_DRAFT_SECONDS,
    MIN_STALE_DAYS,
    PAPER_SIZES,
    AppSettings,
)

_UNIT_LABELS = {"percent": "Percent (%)", "grams": "Grams (g)"}
_PAPER_LABELS = {"letter": "US Letter (8.5 x 11 in)", "a4": "A4 (210 x 297 mm)"}


class PreferencesDialog(QDialog):
    """Edit AppSettings; emits `saved` after OK writes them."""

    saved = Signal()

    def __init__(self, settings: Optional[AppSettings] = None, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setWindowTitle("Preferences")
        self._settings = settings or AppSettings()

        self.unit_combo = QComboBox(self)
        for unit in AMOUNT_UNITS:
            self.unit_combo.addItem(_UNIT_LABELS.get(unit, unit), unit)

        self.backup_keep_spin = QSpinBox(self)
        self.backup_keep_spin.setRange(MIN_BACKUP_KEEP, MAX_BACKUP_KEEP)
        self.backup_keep_spin.setSuffix(" copies")

        self.stale_days_spin = QSpinBox(self)
        self.stale_days_spin.setRange(MIN_STALE_DAYS, MAX_STALE_DAYS)
        self.stale_days_spin.setSuffix(" days")

        self.autosave_spin = QSpinBox(self)
        self.autosave_spin.setRange(MIN_DRAFT_SECONDS, MAX_DRAFT_SECONDS)
        self.autosave_spin.setSuffix(" s")

        self.paper_combo = QComboBox(self)
        for paper in PAPER_SIZES:
            self.paper_combo.addItem(_PAPER_LABELS.get(paper, paper), paper)

        self.remember_check = QCheckBox("Reopen the recipe that was open last time", self)

        form = QFormLayout()
        form.addRow("New recipes use", self.unit_combo)
        form.addRow("Keep this many backups", self.backup_keep_spin)
        form.addRow("Warn after", self.stale_days_spin)
        form.addRow("Autosave drafts every", self.autosave_spin)
        form.addRow("PDF paper size", self.paper_combo)
        form.addRow("", self.remember_check)

        note = QLabel(
            "Backups are written beside the database. Keeping more copies uses "
            "more disk; photos are included in every one.",
            self,
        )
        note.setWordWrap(True)
        note.setObjectName("preferencesNote")

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel
            | QDialogButtonBox.StandardButton.RestoreDefaults,
            self,
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        defaults_button = buttons.button(QDialogButtonBox.StandardButton.RestoreDefaults)
        if defaults_button is not None:
            defaults_button.clicked.connect(self._restore_defaults)

        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(note)
        layout.addStretch(1)
        layout.addWidget(buttons)

        self._load_values()
        self.saved.connect(self._settings.sync)

    # -- state ---------------------------------------------------------------
    def _load_values(self) -> None:
        self._settings.sync()
        index = self.unit_combo.findData(self._settings.default_amount_unit())
        self.unit_combo.setCurrentIndex(max(0, index))
        self.backup_keep_spin.setValue(self._settings.backup_keep())
        self.stale_days_spin.setValue(self._settings.backup_stale_days())
        self.autosave_spin.setValue(self._settings.draft_autosave_seconds())
        self.remember_check.setChecked(self._settings.remember_last_recipe())
        paper_index = self.paper_combo.findData(self._settings.pdf_paper())
        self.paper_combo.setCurrentIndex(max(0, paper_index))

    def _restore_defaults(self) -> None:
        """Put the widgets back to defaults; OK is still what writes them."""
        index = self.unit_combo.findData("percent")
        self.unit_combo.setCurrentIndex(max(0, index))
        self.backup_keep_spin.setValue(BACKUP_KEEP)
        self.stale_days_spin.setValue(BACKUP_STALE_DAYS)
        self.autosave_spin.setValue(DEFAULT_DRAFT_AUTOSAVE_SECONDS)
        self.remember_check.setChecked(True)
        self.paper_combo.setCurrentIndex(0)

    def accept(self) -> None:
        self._settings.set_default_amount_unit(self.unit_combo.currentData() or "percent")
        self._settings.set_backup_keep(self.backup_keep_spin.value())
        self._settings.set_backup_stale_days(self.stale_days_spin.value())
        self._settings.set_draft_autosave_seconds(self.autosave_spin.value())
        self._settings.set_remember_last_recipe(self.remember_check.isChecked())
        self._settings.set_pdf_paper(self.paper_combo.currentData() or "letter")
        super().accept()
        self.saved.emit()

    def reject(self) -> None:
        # Re-read on the way out so a cancelled dialog never leaves stale
        # widget values behind for the next time it is opened.
        self._load_values()
        super().reject()

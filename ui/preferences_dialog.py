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
    AppSettings,
)

_UNIT_LABELS = {"percent": "Percent (%)", "grams": "Grams (g)"}


def _field_label(text: str, field: QWidget) -> QLabel:
    """A visible label wired to its field, so a screen reader reads both."""
    label = QLabel(text)
    label.setBuddy(field)
    return label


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

        self.remember_check = QCheckBox("Reopen the recipe that was open last time", self)

        self.unit_combo.setAccessibleName("Default amount unit")
        self.unit_combo.setAccessibleDescription(
            "Applies to new recipes; a recipe that already has a unit keeps it."
        )
        self.backup_keep_spin.setAccessibleName("Backups to keep")
        self.backup_keep_spin.setAccessibleDescription(
            "Between one and the maximum shown; the oldest copy goes when the count is passed."
        )
        self.stale_days_spin.setAccessibleName("Warn after this many days")
        self.stale_days_spin.setAccessibleDescription(
            "The warning age for a backup, in days since the last one was written."
        )
        self.autosave_spin.setAccessibleName("Autosave drafts after this many seconds")
        self.autosave_spin.setAccessibleDescription(
            "Idle time before an unfinished recipe is saved as a draft."
        )
        self.remember_check.setAccessibleName("Reopen the last recipe")
        self.remember_check.setAccessibleDescription(
            "When ticked, the recipe that was open last time opens again at start-up."
        )

        form = QFormLayout()
        form.addRow(_field_label("New recipes use", self.unit_combo), self.unit_combo)
        form.addRow(_field_label("Keep this many backups", self.backup_keep_spin), self.backup_keep_spin)
        form.addRow(_field_label("Warn after", self.stale_days_spin), self.stale_days_spin)
        form.addRow(_field_label("Autosave drafts every", self.autosave_spin), self.autosave_spin)
        form.addRow(self.remember_check)

        note = QLabel(
            "Backups are written beside the database. Keeping more copies uses "
            "more disk; photos are included in every one.",
            self,
        )
        note.setWordWrap(True)
        note.setObjectName("preferencesNote")
        note.setAccessibleName("About backups")
        note.setAccessibleDescription("Where backups go and what each copy includes.")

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
            defaults_button.setAccessibleName("Restore the default settings")
            defaults_button.setAccessibleDescription(
                "Puts every control back to its default; Save is still needed to write them."
            )
            defaults_button.clicked.connect(self._restore_defaults)
        ok_button = buttons.button(QDialogButtonBox.StandardButton.Ok)
        if ok_button is not None:
            ok_button.setAccessibleName("Save the preferences")
        cancel_button = buttons.button(QDialogButtonBox.StandardButton.Cancel)
        if cancel_button is not None:
            cancel_button.setAccessibleName("Close without saving")
            cancel_button.setAccessibleDescription(
                "Leaves the saved settings as they were and closes the window."
            )

        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(note)
        layout.addStretch(1)
        layout.addWidget(buttons)

        # The reading order on screen is the tab order: down the form, then the
        # buttons. Set it by hand so a later layout change cannot scramble it.
        self.setTabOrder(self.unit_combo, self.backup_keep_spin)
        self.setTabOrder(self.backup_keep_spin, self.stale_days_spin)
        self.setTabOrder(self.stale_days_spin, self.autosave_spin)
        self.setTabOrder(self.autosave_spin, self.remember_check)
        self.setTabOrder(self.remember_check, buttons)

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

    def _restore_defaults(self) -> None:
        """Put the widgets back to defaults; OK is still what writes them."""
        index = self.unit_combo.findData("percent")
        self.unit_combo.setCurrentIndex(max(0, index))
        self.backup_keep_spin.setValue(BACKUP_KEEP)
        self.stale_days_spin.setValue(BACKUP_STALE_DAYS)
        self.autosave_spin.setValue(DEFAULT_DRAFT_AUTOSAVE_SECONDS)
        self.remember_check.setChecked(True)

    def accept(self) -> None:
        self._settings.set_default_amount_unit(self.unit_combo.currentData() or "percent")
        self._settings.set_backup_keep(self.backup_keep_spin.value())
        self._settings.set_backup_stale_days(self.stale_days_spin.value())
        self._settings.set_draft_autosave_seconds(self.autosave_spin.value())
        self._settings.set_remember_last_recipe(self.remember_check.isChecked())
        super().accept()
        self.saved.emit()

    def reject(self) -> None:
        # Re-read on the way out so a cancelled dialog never leaves stale
        # widget values behind for the next time it is opened.
        self._load_values()
        super().reject()

"""
Accessible names on the two screens the earlier pass left out.

The accessibility pass named the controls on the kiln log, the bench view and
most dialogs; Preferences and Stock history were the stated gap. Nothing
checked them afterwards, so this walks both and asks Qt for the name a screen
reader would announce -- the same value, with no display and no reader.

Scope: Preferences and the stock history dialog only. The main window's older
panels are covered by verify_accessible_names.py.

Run: python tests/verify_accessible_names_extra.py
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

# Must be set before PySide6 is imported, or Qt tries to reach a display.
os.environ["QT_QPA_PLATFORM"] = "offscreen"

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS.parent))
sys.path.insert(0, str(TESTS))

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QDialogButtonBox,
    QDoubleSpinBox,
    QLabel,
    QLineEdit,
    QListWidget,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QWidget,
)

import shiboken6

from core.inventory_ledger import record_movement, record_purchase
from core.models import list_materials, upsert_inventory
from support import seeded_conn
from ui.inventory_history_dialog import InventoryHistoryDialog
from ui.preferences_dialog import PreferencesDialog
from ui.settings import AppSettings

passed: list[str] = []
failures: list[str] = []

# The widget types a screen reader can land on. Buttons are checked by hand,
# because QDialogButtonBox builds its own and the names live on those.
INTERACTIVE = (
    QLineEdit,
    QSpinBox,
    QDoubleSpinBox,
    QComboBox,
    QPlainTextEdit,
    QTableWidget,
    QListWidget,
)


def check(name: str, condition: bool, detail: str = "") -> bool:
    if condition:
        passed.append(name)
        print(f"[PASS] {name}")
        return True
    failures.append(name)
    print(f"[FAIL] {name}" + (f" -- {detail}" if detail else ""))
    return False


def is_spin_internal(widget) -> bool:
    """QSpinBox keeps a QLineEdit of its own; that one has no name by design."""
    return isinstance(widget, QLineEdit) and isinstance(
        widget.parent(), (QSpinBox, QDoubleSpinBox)
    )


def unnamed_inputs(root: QWidget) -> list[str]:
    missing = []
    for widget in root.findChildren(QWidget):
        if not isinstance(widget, INTERACTIVE) or is_spin_internal(widget):
            continue
        if not (widget.accessibleName() or "").strip():
            missing.append(type(widget).__name__)
    return missing


def buddy_label(widget: QWidget) -> str:
    """The visible label that points at this field, if any."""
    for label in widget.parentWidget().findChildren(QLabel) if widget.parentWidget() else []:
        if label.buddy() is widget:
            return label.text()
    return ""


def focus_order(start: QWidget, known: list[QWidget]) -> list[QWidget]:
    """The known widgets in keyboard order, starting from `start`."""
    order: list[QWidget] = []
    widget = start
    for _ in range(200):
        if widget in known and widget not in order:
            order.append(widget)
        widget = widget.nextInFocusChain()
        if widget is start:
            break
    return order


def main() -> int:
    workdir = Path(tempfile.mkdtemp(prefix="glaze_accessible_extra_"))
    app = QApplication.instance() or QApplication([])

    print("== the preferences dialog ==")
    settings = AppSettings(QSettings(str(workdir / "prefs.ini"), QSettings.Format.IniFormat))
    preferences = PreferencesDialog(settings)
    try:
        fields = {
            "default unit": preferences.unit_combo,
            "backups to keep": preferences.backup_keep_spin,
            "backup warning age": preferences.stale_days_spin,
            "autosave interval": preferences.autosave_spin,
            "remember toggle": preferences.remember_check,
        }
        for label, widget in fields.items():
            check(
                f"the {label} control announces a name",
                bool((widget.accessibleName() or "").strip()),
                widget.accessibleName(),
            )
        check(
            "the remember toggle has its own description",
            bool((preferences.remember_check.accessibleDescription() or "").strip()),
            preferences.remember_check.accessibleDescription(),
        )
        check(
            "every preferences input announces a name",
            unnamed_inputs(preferences) == [],
            ", ".join(unnamed_inputs(preferences)),
        )
        note = preferences.findChild(QLabel, "preferencesNote")
        check(
            "the backups note announces a name",
            note is not None and bool((note.accessibleName() or "").strip()),
            "" if note is None else note.accessibleName(),
        )

        expected_order = [
            preferences.unit_combo,
            preferences.backup_keep_spin,
            preferences.stale_days_spin,
            preferences.autosave_spin,
            preferences.remember_check,
        ]
        check(
            "the tab order follows the form from top to bottom",
            focus_order(preferences.unit_combo, expected_order) == expected_order,
            str([w.accessibleName() for w in focus_order(preferences.unit_combo, expected_order)]),
        )
        # Read the label links.
        for label, widget in list(fields.items())[:4]:
            check(
                f"the {label} control has a visible label wired to it",
                bool(buddy_label(widget).strip()),
                "no buddy label",
            )

        named_buttons = [
            button
            for button in preferences.findChildren(QPushButton)
            if (button.accessibleName() or "").strip()
        ]
        check(
            "every preferences button announces a name",
            len(named_buttons) == len(preferences.findChildren(QPushButton)),
            f"{len(named_buttons)} named of {len(preferences.findChildren(QPushButton))}",
        )
        box = preferences.findChild(QDialogButtonBox)
        check(
            "the save button is named for what it writes",
            box is not None
            and box.button(QDialogButtonBox.StandardButton.Ok) is not None
            and box.button(QDialogButtonBox.StandardButton.Ok).accessibleName()
            == "Save the preferences",
            "" if box is None else "no button box",
        )
    finally:
        # Delete the C++ dialog now, while the QApplication is still alive.
        # deleteLater never runs without an event loop, and the dialog and its
        # child widgets sit in Python signal cycles, so the wrappers would be
        # collected after the QApplication is gone and crash on exit.
        shiboken6.delete(preferences)

    print()
    print("== the stock history dialog ==")
    conn = seeded_conn("accessible_extra")
    try:
        materials = {m.name: m for m in list_materials(conn)}
        custer = materials["Custer Feldspar"]
        record_purchase(conn, custer.id, 50.0, "lb", cost_per_unit=2.5, note="50 lb bag")
        record_movement(conn, custer.id, -12.5, "lb", "mixed", "Cone 6 batch")

        history = InventoryHistoryDialog(conn, custer.id, custer.name)
        check(
            "the movements table announces a name",
            bool((history.table.accessibleName() or "").strip()),
            history.table.accessibleName(),
        )
        check(
            "the movements table explains its columns",
            "newest first" in (history.table.accessibleDescription() or ""),
            history.table.accessibleDescription(),
        )
        check(
            "the balance summary announces a name",
            (history.summary_label.accessibleName() or "") == "Balance summary",
            history.summary_label.accessibleName(),
        )
        check(
            "the balance summary says a difference is stated in words",
            "stated in words" in (history.summary_label.accessibleDescription() or ""),
            history.summary_label.accessibleDescription(),
        )
        check(
            "the caption announces a name",
            bool((history.caption_label.accessibleName() or "").strip()),
            history.caption_label.accessibleName(),
        )
        check(
            "an explained balance keeps the plain wording",
            "explained by 2 recorded movements" in history.summary_label.text(),
            history.summary_label.text(),
        )
        box = history.findChild(QDialogButtonBox)
        close_button = (
            None if box is None else box.button(QDialogButtonBox.StandardButton.Close)
        )
        check(
            "the close button announces a name",
            close_button is not None
            and bool((close_button.accessibleName() or "").strip()),
            "" if close_button is None else close_button.accessibleName(),
        )
        shiboken6.delete(history)

        # A colour alone would hide the difference from a screen reader, so the
        # mismatched case has to say so in the text as well.
        upsert_inventory(conn, custer.id, 40.0, "lb", None)
        mismatch = InventoryHistoryDialog(conn, custer.id, custer.name)
        text = mismatch.summary_label.text()
        check(
            "a mismatched balance is called out in words",
            text.startswith("Needs a look:") and "no recorded reason" in text,
            text,
        )
        shiboken6.delete(mismatch)
    finally:
        conn.close()

    print()
    print(f"{len(passed)} passed, {len(failures)} failed")
    for name in failures:
        print(f"  FAILED: {name}")
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())

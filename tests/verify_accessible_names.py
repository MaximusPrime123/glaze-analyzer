"""
Accessible names on the screens that already carry them.

The accessibility pass named the controls on the kiln log, the bench view and
the newer dialogs; nothing checked that afterwards, so a control added later
could arrive unnamed and only a screen-reader user would notice. This walks
each of those widgets and asks Qt for the name it would announce, which is the
same value a screen reader reads -- no display and no reader needed.

Scope: the screens and dialogs the pass covered. The main window's older
panels (editor, inventory, chemistry, recipe log) were never named and are
not asserted here; that is a known gap, stated in the README.

Run: python tests/verify_accessible_names.py
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

# Must be set before PySide6 is imported, or Qt tries to reach a display.
os.environ["QT_QPA_PLATFORM"] = "offscreen"

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QDoubleSpinBox,
    QLineEdit,
    QListWidget,
    QPlainTextEdit,
    QSpinBox,
    QTableWidget,
    QWidget,
)

from core.database import init_db
from core.seed import seed_materials
from ui.backup_verify_dialog import BackupVerifyDialog
from ui.bench_mode_dialog import BenchModeDialog
from ui.chemistry_filter_dialog import ChemistryFilterDialog
from ui.defect_guide_dialog import DefectGuideDialog
from ui.fit_record_panel import FitRecordPanel
from ui.global_search_dialog import GlobalSearchDialog
from ui.kiln_log_screen import KilnLogScreen
from ui.photo_cleanup_dialog import PhotoCleanupDialog

passed: list[str] = []
failures: list[str] = []

# The widget types a screen reader can land on. Decorative labels are not
# included: a name on a heading is good practice, not something a control
# needs in order to be usable.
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


def main() -> int:
    workdir = Path(tempfile.mkdtemp(prefix="glaze_accessible_names_"))
    app = QApplication.instance() or QApplication([])
    db_path = workdir / "glaze_analyzer.db"
    conn = init_db(db_path)
    seed_materials(conn)

    # (label, factory, fewest controls this screen is expected to build)
    screens = [
        ("the kiln log", lambda: KilnLogScreen(conn), 4),
        ("the chemistry filter", lambda: ChemistryFilterDialog(conn), 3),
        ("the backup verifier", lambda: BackupVerifyDialog(conn, db_path), 3),
        ("the photo cleanup dialog", lambda: PhotoCleanupDialog(conn, data_dir_override=workdir), 1),
        ("the defect guide", lambda: DefectGuideDialog(), 2),
        ("the prediction-versus-outcome panel", lambda: FitRecordPanel(), 1),
        ("the global search", lambda: GlobalSearchDialog(conn), 2),
        ("the bench view", lambda: BenchModeDialog("Cone 6 Clear", "cone 6", [], "percent", 1000.0), 1),
    ]

    built = []
    try:
        for label, factory, minimum in screens:
            widget = factory()
            built.append(widget)
            controls = [
                child
                for child in widget.findChildren(QWidget)
                if isinstance(child, INTERACTIVE) and not is_spin_internal(child)
            ]
            check(
                f"{label} still builds its controls",
                len(controls) >= minimum,
                f"{len(controls)} found, expected at least {minimum}",
            )
            missing = unnamed_inputs(widget)
            check(
                f"{label}: every control announces a name",
                missing == [],
                f"{len(missing)} unnamed: {', '.join(missing[:6])}",
            )
    finally:
        for widget in built:
            widget.deleteLater()
        conn.close()

    print()
    print(f"{len(passed)} passed, {len(failures)} failed")
    for name in failures:
        print(f"  FAILED: {name}")
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())

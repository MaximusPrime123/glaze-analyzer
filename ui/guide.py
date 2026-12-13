"""Open the user guide, and say so when this copy has none."""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QMessageBox, QWidget

from core.user_guide import find_guide


def open_user_guide(parent: Optional[QWidget] = None) -> bool:
    """Open the guide with the system's own reader. True when it opened."""
    path = find_guide()
    if path is None:
        QMessageBox.information(
            parent,
            "User Guide",
            "The guide is not in this copy of the program.\n\n"
            "Look for USER_GUIDE.pdf beside the program, or USER_GUIDE.md "
            "in the source folder.",
        )
        return False
    if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
        QMessageBox.warning(parent, "User Guide", f"Could not open the guide:\n\n{path}")
        return False
    return True

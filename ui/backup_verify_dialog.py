"""
Backup verification: open a copy, check it, and rehearse the restore.

The dialog deliberately separates the two decisions. Verifying is free and
read-only. Restoring to a scratch folder writes nothing but that folder, which
is the rehearsal. Replacing the live library is the one irreversible step, so
it is confirmed and the dialog says what will happen first.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Callable, Optional

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from core.backup import list_backups, restore_backup
from core.backup_verify import BackupVerification, restore_preview, verify_backup
from ui.screen_fit import ScreenFittingDialog


class BackupVerifyDialog(ScreenFittingDialog):
    """Check backups and rehearse a restore without touching the live data."""

    # Emitted with the safety copy's path after a real restore.
    restored = Signal(str)

    def __init__(
        self,
        conn: sqlite3.Connection,
        db_path: Path | str,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Verify Backups")
        self.resize(640, 560)
        self._conn = conn
        self._db_path = Path(db_path)
        self._report: Optional[BackupVerification] = None
        # Called before the live database is replaced. The window uses it to
        # protect unsaved editor changes; tests can replace it directly.
        self.before_restore: Optional[Callable[[], bool]] = None

        # Injectable in tests, so no file dialog or modal box is needed.
        self.ask_directory: Callable[[QWidget, str], str] = (
            lambda parent, caption: QFileDialog.getExistingDirectory(parent, caption)
        )
        self.confirm: Callable[[str], bool] = self._ask_confirmation
        self.notify: Callable[[str, str], None] = lambda title, text: QMessageBox.information(
            self, title, text
        )
        self.notify_error: Callable[[str, str], None] = lambda title, text: QMessageBox.critical(
            self, title, text
        )

        layout = QVBoxLayout(self)
        intro = QLabel(
            "A backup you have never opened is a hope, not a backup. Verify "
            "checks the database and every photo against the checksums written "
            "when the copy was made; the preview restores it into a folder you "
            "choose, without touching this library."
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)

        self.backup_list = QListWidget(self)
        self.backup_list.setAccessibleName("Backups")
        self.backup_list.setAccessibleDescription(
            "Copies in the backups folder, newest first. The highlighted copy "
            "is the one Verify and Restore act on."
        )
        self.backup_list.currentRowChanged.connect(self._on_selection_changed)
        layout.addWidget(self.backup_list, 1)

        buttons = QHBoxLayout()
        self.verify_button = QPushButton("&Verify", self)
        self.verify_button.clicked.connect(self.verify_selected)
        self.verify_button.setAccessibleName("Verify the selected backup")
        self.verify_button.setDefault(True)
        buttons.addWidget(self.verify_button)

        self.preview_button = QPushButton("Restore to a &scratch folder…", self)
        self.preview_button.clicked.connect(self.preview_selected)
        self.preview_button.setEnabled(False)
        self.preview_button.setAccessibleName("Restore a copy into a scratch folder")
        buttons.addWidget(self.preview_button)

        self.restore_button = QPushButton("Restore &this backup…", self)
        self.restore_button.clicked.connect(self.restore_selected)
        self.restore_button.setEnabled(False)
        self.restore_button.setAccessibleName("Replace this library with the selected backup")
        buttons.addWidget(self.restore_button)
        buttons.addStretch(1)
        layout.addLayout(buttons)

        self.result_list = QListWidget(self)
        self.result_list.setAccessibleName("Verification results")
        self.result_list.setAccessibleDescription(
            "Each check, then problems and warnings, for the selected backup."
        )
        layout.addWidget(self.result_list, 1)

        self.summary_label = QLabel("Pick a backup, then Verify.", self)
        self.summary_label.setWordWrap(True)
        self.summary_label.setAccessibleName("Backup verification summary")
        layout.addWidget(self.summary_label)

        self.details = QPlainTextEdit(self)
        self.details.setReadOnly(True)
        self.details.setAccessibleName("Warnings and problems")
        self.details.setPlaceholderText("Warnings and problems appear here.")
        self.details.setMaximumHeight(110)
        layout.addWidget(self.details)

        close_row = QHBoxLayout()
        close_row.addStretch(1)
        close_button = QPushButton("Close", self)
        close_button.clicked.connect(self.accept)
        close_row.addWidget(close_button)
        layout.addLayout(close_row)

        self.setTabOrder(self.backup_list, self.verify_button)
        self.setTabOrder(self.verify_button, self.preview_button)
        self.setTabOrder(self.preview_button, self.restore_button)
        self.setTabOrder(self.restore_button, self.result_list)
        self.setTabOrder(self.result_list, self.details)

        self.refresh_backups()
        self.backup_list.setFocus()

    # -- state ---------------------------------------------------------
    def refresh_backups(self) -> None:
        self.backup_list.clear()
        for path in list_backups(self._db_path):
            item = QListWidgetItem(path.name)
            item.setData(0x0100, str(path))  # Qt.UserRole
            self.backup_list.addItem(item)
        if self.backup_list.count():
            self.backup_list.setCurrentRow(0)
        else:
            self.summary_label.setText(
                "No backups yet -- File → Back up database now creates one."
            )

    def selected_backup(self) -> Optional[Path]:
        item = self.backup_list.currentItem()
        if item is None:
            return None
        return Path(item.data(0x0100))

    def _on_selection_changed(self) -> None:
        has_selection = self.selected_backup() is not None
        self.preview_button.setEnabled(has_selection)
        self.restore_button.setEnabled(has_selection)
        self.result_list.clear()
        self.details.clear()
        self.summary_label.setText("Pick Verify to check this copy.")

    def _show_report(self, report: BackupVerification) -> None:
        self._report = report
        self.result_list.clear()
        for line in report.checks:
            self.result_list.addItem(f"✓ {line}")
        for problem in report.problems:
            self.result_list.addItem(f"✗ {problem}")
        for warning in report.warnings:
            self.result_list.addItem(f"! {warning}")
        self.summary_label.setText(report.summary())
        details = "\n".join(
            [f"• {problem}" for problem in report.problems]
            + [f"• {warning}" for warning in report.warnings]
        )
        self.details.setPlainText(details)
        self.preview_button.setEnabled(report.ok)
        self.restore_button.setEnabled(report.ok)

    # -- actions -------------------------------------------------------
    def verify_selected(self) -> None:
        path = self.selected_backup()
        if path is None:
            return
        self._show_report(verify_backup(path))

    def preview_selected(self) -> None:
        path = self.selected_backup()
        if path is None:
            return
        folder = self.ask_directory(self, "Choose a folder for the preview copy")
        if not folder:
            return
        try:
            target, report = restore_preview(path, folder)
        except (ValueError, OSError) as exc:
            self.notify_error("Preview failed", str(exc))
            self._show_report(verify_backup(path))
            return
        self._show_report(report)
        self.summary_label.setText(
            f"Preview restored to {target} -- the live library was not changed. "
            "Open that copy with the app to inspect it."
        )
        self.notify(
            "Preview ready",
            f"A verified copy is in:\n{target}\n\nYour live library was not touched.",
        )

    def restore_selected(self) -> None:
        path = self.selected_backup()
        if path is None:
            return
        report = verify_backup(path)
        self._show_report(report)
        if not report.ok:
            return
        if self.before_restore is not None and not self.before_restore():
            return
        if not self.confirm(
            f"Replace this library with {path.name}?\n\n"
            "The current database is copied into the backups folder first, so "
            "the restore itself can be undone."
        ):
            return
        try:
            safety = restore_backup(self._conn, self._db_path, path)
        except (ValueError, OSError, sqlite3.Error) as exc:
            self.notify_error("Restore failed", str(exc))
            return
        self.restored.emit(str(safety))
        self.notify(
            "Restored",
            f"The library was restored.\n\nA copy of what was here before is:\n{safety}",
        )

    def _ask_confirmation(self, message: str) -> bool:
        answer = QMessageBox.question(
            self,
            "Restore this backup?",
            message,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return answer == QMessageBox.StandardButton.Yes

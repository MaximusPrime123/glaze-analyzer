"""
Export or import a portable library archive (see core.library_archive).

Deliberately plain: two paths and two buttons, with the counts shown after each
run. An import tells you what it added and what it skipped before you close the
dialog, because "did that work?" is the only question a migration asks.
"""

from __future__ import annotations

import sqlite3
import zipfile
from pathlib import Path
from typing import Optional

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from core.library_archive import (
    ArchiveInfo,
    ExportResult,
    ImportResult,
    export_archive,
    import_archive,
    inspect_archive,
)


class ArchiveDialog(QDialog):
    """Export the library to a zip, or add a zip's contents to this one."""

    imported = Signal()

    def __init__(self, conn: sqlite3.Connection, db_path: Path | str, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setWindowTitle("Library archive")
        self.resize(680, 330)
        self._conn = conn
        self._db_path = Path(db_path)

        self.export_edit = QLineEdit(self)
        self.export_edit.setPlaceholderText("Somewhere to save, e.g. glaze-library.zip")
        self.export_edit.setAccessibleName("Archive export path")
        self.export_edit.setAccessibleDescription(
            "Where the zip archive will be written; Browse fills it in."
        )
        self.export_browse = QPushButton("Browse…", self)
        self.export_browse.clicked.connect(self._pick_export_path)
        self.export_browse.setAccessibleName("Browse for an export location")
        self.export_button = QPushButton("&Export", self)
        self.export_button.clicked.connect(self._on_export)
        self.export_button.setAccessibleName("Export the library archive")
        self.export_button.setDefault(True)

        export_box = QGroupBox("Export", self)
        export_row = QHBoxLayout(export_box)
        export_row.addWidget(self.export_edit, 1)
        export_row.addWidget(self.export_browse)
        export_row.addWidget(self.export_button)

        self.import_edit = QLineEdit(self)
        self.import_edit.setPlaceholderText("An archive made by this app")
        self.import_edit.setAccessibleName("Archive import path")
        self.import_edit.setAccessibleDescription(
            "An archive to inspect or add to this library; Browse fills it in."
        )
        self.import_browse = QPushButton("Browse…", self)
        self.import_browse.clicked.connect(self._pick_import_path)
        self.import_browse.setAccessibleName("Browse for an archive to import")
        self.import_button = QPushButton("&Import", self)
        self.import_button.clicked.connect(self._on_import)
        self.import_button.setAccessibleName("Import the archive into this library")
        self.inspect_button = QPushButton("&Inspect", self)
        self.inspect_button.clicked.connect(self._on_inspect)
        self.inspect_button.setAccessibleName("Inspect the archive without importing")

        import_box = QGroupBox("Import", self)
        import_row = QHBoxLayout(import_box)
        import_row.addWidget(self.import_edit, 1)
        import_row.addWidget(self.inspect_button)
        import_row.addWidget(self.import_browse)
        import_row.addWidget(self.import_button)

        self.summary_label = QLabel(self)
        self.summary_label.setWordWrap(True)
        self.summary_label.setAccessibleName("Archive operation result")
        self.summary_label.setAccessibleDescription(
            "Row and photo counts written or added by the last action."
        )

        form = QFormLayout()
        form.addRow(export_box)
        form.addRow(import_box)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, self)
        buttons.rejected.connect(self.reject)
        buttons.accepted.connect(self.accept)

        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(self.summary_label, 1)
        layout.addWidget(buttons)

        self.setTabOrder(self.export_edit, self.export_browse)
        self.setTabOrder(self.export_browse, self.export_button)
        self.setTabOrder(self.export_button, self.import_edit)
        self.setTabOrder(self.import_edit, self.inspect_button)
        self.setTabOrder(self.inspect_button, self.import_browse)
        self.setTabOrder(self.import_browse, self.import_button)
        self.export_edit.setFocus()

    # -- paths -------------------------------------------------------------

    def _pick_export_path(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Save library archive", "", "Zip archive (*.zip)")
        if path:
            self.export_edit.setText(path)

    def _pick_import_path(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Open library archive", "", "Zip archive (*.zip)")
        if path:
            self.import_edit.setText(path)

    # -- operations (also the test entry points) ---------------------------

    def export_to(self, path: Path | str) -> ExportResult:
        result = export_archive(self._conn, self._db_path, path)
        missing = len(result.missing_photos)
        self.summary_label.setText(
            f"Wrote {sum(result.row_counts.values())} rows and {result.photos_written} photo(s) "
            f"to {result.path}."
            + (f" {missing} referenced photo(s) were already missing and are listed in the archive." if missing else "")
        )
        return result

    def inspect_from(self, path: Path | str) -> ArchiveInfo:
        info = inspect_archive(path)
        counts = ", ".join(f"{name}: {count}" for name, count in sorted(info.row_counts.items()))
        self.summary_label.setText(
            f"Archive from {info.exported_at or 'an unknown date'} "
            f"(schema {info.schema_version}) — {counts}; {info.photo_count} photo(s)."
        )
        return info

    def import_from(self, path: Path | str) -> ImportResult:
        result = import_archive(self._conn, self._db_path, path)
        self.summary_label.setText(result.summary())
        if result.skipped_recipe_names:
            self.summary_label.setText(
                self.summary_label.text()
                + " Already present: "
                + ", ".join(result.skipped_recipe_names[:6])
                + (" …" if len(result.skipped_recipe_names) > 6 else "")
            )
        self.imported.emit()
        return result

    def _on_export(self) -> None:
        path = self.export_edit.text().strip()
        if not path:
            QMessageBox.information(self, "Choose a file", "Pick where to save the archive first.")
            return
        try:
            self.export_to(path)
        except (OSError, ValueError, sqlite3.Error) as exc:
            QMessageBox.critical(self, "Could not export", str(exc))

    def _on_inspect(self) -> None:
        path = self.import_edit.text().strip()
        if not path:
            QMessageBox.information(self, "Choose a file", "Pick an archive to inspect first.")
            return
        try:
            self.inspect_from(path)
        except (OSError, ValueError, zipfile.BadZipFile, sqlite3.Error) as exc:
            QMessageBox.critical(self, "Could not read the archive", str(exc))

    def _on_import(self) -> None:
        path = self.import_edit.text().strip()
        if not path:
            QMessageBox.information(self, "Choose a file", "Pick an archive to import first.")
            return
        try:
            info = inspect_archive(path)
        except (OSError, ValueError, zipfile.BadZipFile, sqlite3.Error) as exc:
            QMessageBox.critical(self, "Could not read the archive", str(exc))
            return
        answer = QMessageBox.question(
            self,
            "Import this archive?",
            f"Add {info.row_counts.get('recipes', 0)} recipe(s) and "
            f"{info.photo_count} photo(s) from this archive?\n\n"
            "Anything already in this library is skipped, not overwritten.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            self.import_from(path)
        except (OSError, ValueError, zipfile.BadZipFile, sqlite3.Error) as exc:
            QMessageBox.critical(self, "Could not import", str(exc))

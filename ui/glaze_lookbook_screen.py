"""
Glaze Lookbook tab: search glazes, see a thumbnail beside each name, and pick
one to see its recipe and saved photos.

The notes box under the photo always belongs to the photo on screen, including
firing-test captions and notes typed when a photo is uploaded. The upload
button copies a new photo into the recipe's folder and asks for an optional
note before saving it. Uploaded photos also have buttons to edit their note,
remove them after a confirmation, and use them as the recipe's main photo.
Edit recipe opens the selected glaze in the main recipe editor.
"""

from __future__ import annotations

import sqlite3
from typing import Optional

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QIcon, QImageReader, QPixmap
from PySide6.QtWidgets import (
    QFileDialog,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from core import recipe_files
from core.glaze_lookbook import (
    SOURCE_UPLOAD,
    GlazePhoto,
    add_photo,
    list_glazes,
    photo_entries_for_recipe,
    remove_uploaded_photo,
    set_uploaded_main_photo,
    set_uploaded_note,
)
from core.models import get_recipe, set_recipe_hero_photo
from core.photo_store import normalize_path
from ui.error_reporting import report_write_failure

PHOTO_FILE_FILTER = "Images (*.png *.jpg *.jpeg *.gif *.bmp *.webp);;All files (*)"
LIST_THUMBNAIL_SIZE = 56
PHOTO_THUMBNAIL_SIZE = 64


class GlazeLookbookScreen(QWidget):
    recipeOpenRequested = Signal(int)  # recipe_id
    heroPhotoChanged = Signal(int)  # recipe_id

    def __init__(self, conn, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._conn = conn
        self._recipe_id: Optional[int] = None
        self._photos: list[GlazePhoto] = []
        self._photo_index = -1
        self._current_pixmap: Optional[QPixmap] = None
        self._main_photo = ""

        # -- search and glaze list -----------------------------------------
        self.search_edit = QLineEdit(self)
        self.search_edit.setPlaceholderText(
            "Search glazes by name, cone, tag or material…"
        )
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.setAccessibleName("Search glazes")
        self.search_edit.textChanged.connect(self.refresh)
        self.search_edit.returnPressed.connect(self.refresh)

        self.find_btn = QPushButton("Find", self)
        self.find_btn.setAccessibleName("Find glazes")
        self.find_btn.clicked.connect(self.refresh)

        find_row = QHBoxLayout()
        find_row.addWidget(self.search_edit, stretch=1)
        find_row.addWidget(self.find_btn)

        self.count_label = QLabel(self)
        self.count_label.setStyleSheet("color: #666;")

        self.glaze_list = QListWidget(self)
        self.glaze_list.setIconSize(QSize(LIST_THUMBNAIL_SIZE, LIST_THUMBNAIL_SIZE))
        self.glaze_list.setSpacing(3)
        self.glaze_list.setMinimumHeight(120)
        self.glaze_list.setAccessibleName("Glazes")
        self.glaze_list.setAccessibleDescription(
            "Select a glaze to see its recipe and photos."
        )
        self.glaze_list.currentItemChanged.connect(self._on_glaze_selected)

        results_panel = QWidget(self)
        results_layout = QVBoxLayout(results_panel)
        results_layout.setContentsMargins(0, 0, 0, 0)
        results_layout.addLayout(find_row)
        results_layout.addWidget(self.count_label)
        results_layout.addWidget(self.glaze_list)

        # -- selected glaze: recipe, photo, note ---------------------------
        self.recipe_title = QLabel("Select a glaze", self)
        self.recipe_title.setWordWrap(True)
        self.recipe_title.setStyleSheet("font-size: 14px; font-weight: 600;")
        self.recipe_title.setAccessibleName("Selected glaze")

        self.edit_recipe_btn = QPushButton("Edit recipe", self)
        self.edit_recipe_btn.setAccessibleName("Edit recipe in the main editor")
        self.edit_recipe_btn.setToolTip("Open this glaze in the recipe editor")
        self.edit_recipe_btn.clicked.connect(self._on_edit_recipe)

        recipe_header_row = QHBoxLayout()
        recipe_header_row.addWidget(self.recipe_title, stretch=1)
        recipe_header_row.addWidget(self.edit_recipe_btn)

        self.recipe_meta = QLabel("", self)
        self.recipe_meta.setWordWrap(True)
        self.recipe_meta.setStyleSheet("color: #666;")

        self.recipe_box = QPlainTextEdit(self)
        self.recipe_box.setReadOnly(True)
        self.recipe_box.setFixedHeight(95)
        self.recipe_box.setPlaceholderText("Select a glaze to see its recipe.")
        self.recipe_box.setAccessibleName("Glaze recipe")
        self.recipe_box.setStyleSheet("background: #fafafa;")

        photos_heading = QLabel("<b>Photos</b>", self)

        self.photo_counter = QLabel("No photos", self)
        self.photo_counter.setStyleSheet("color: #666;")
        self.photo_counter.setAccessibleName("Photo position")

        self.main_photo_label = QLabel("", self)
        self.main_photo_label.setWordWrap(True)
        self.main_photo_label.setStyleSheet("color: #666;")
        self.main_photo_label.setAccessibleName("Main photo status")

        self.set_main_photo_btn = QPushButton("Use as main photo", self)
        self.set_main_photo_btn.setAccessibleName(
            "Use uploaded photo as the main recipe photo"
        )
        self.set_main_photo_btn.setToolTip(
            "Use this uploaded photo on recipe cards, lists and exports"
        )
        self.set_main_photo_btn.clicked.connect(self._on_set_main_photo)

        self.clear_main_photo_btn = QPushButton("Clear main photo", self)
        self.clear_main_photo_btn.setAccessibleName(
            "Clear the main recipe photo"
        )
        self.clear_main_photo_btn.setToolTip(
            "Remove the main photo setting; no photo file is deleted"
        )
        self.clear_main_photo_btn.clicked.connect(self._on_clear_main_photo)

        main_photo_row = QHBoxLayout()
        main_photo_row.addWidget(self.main_photo_label, stretch=1)
        main_photo_row.addWidget(self.set_main_photo_btn)
        main_photo_row.addWidget(self.clear_main_photo_btn)

        self.image_label = QLabel(self)
        self.image_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.image_label.setWordWrap(True)
        self.image_label.setMinimumHeight(180)
        self.image_label.setStyleSheet(
            "background: #ddd; border: 1px solid #bbb; color: #666;"
        )
        self.image_label.setAccessibleName("Glaze photo")
        self.image_label.setText("Select a glaze to see its photos.")

        note_heading = QLabel("<b>Photo note</b>", self)
        self.note_box = QPlainTextEdit(self)
        self.note_box.setReadOnly(True)
        self.note_box.setFixedHeight(60)
        self.note_box.setAccessibleName("Photo note")
        self.note_box.setStyleSheet("background: #fafafa;")

        self.edit_note_btn = QPushButton("Edit note…", self)
        self.edit_note_btn.setAccessibleName("Edit photo note")
        self.edit_note_btn.setToolTip(
            "Change the note on this uploaded photo"
        )
        self.edit_note_btn.clicked.connect(self._on_edit_note)

        self.remove_photo_btn = QPushButton("Remove photo…", self)
        self.remove_photo_btn.setAccessibleName("Remove uploaded photo")
        self.remove_photo_btn.setToolTip(
            "Delete this uploaded photo after you confirm"
        )
        self.remove_photo_btn.clicked.connect(self._on_remove_photo)

        note_header_row = QHBoxLayout()
        note_header_row.addWidget(note_heading)
        note_header_row.addStretch(1)
        note_header_row.addWidget(self.edit_note_btn)
        note_header_row.addWidget(self.remove_photo_btn)

        self.photo_list = QListWidget(self)
        self.photo_list.setViewMode(QListWidget.ViewMode.IconMode)
        self.photo_list.setFlow(QListWidget.Flow.LeftToRight)
        self.photo_list.setWrapping(False)
        self.photo_list.setIconSize(QSize(PHOTO_THUMBNAIL_SIZE, PHOTO_THUMBNAIL_SIZE))
        self.photo_list.setFixedHeight(85)
        self.photo_list.setAccessibleName("Photos for the selected glaze")
        self.photo_list.setAccessibleDescription(
            "Select a photo to see it larger and read its note."
        )
        self.photo_list.currentRowChanged.connect(self._on_photo_row_changed)

        self.prev_btn = QPushButton("◀ Previous", self)
        self.prev_btn.setAccessibleName("Previous photo")
        self.prev_btn.clicked.connect(self._on_prev)

        self.next_btn = QPushButton("Next ▶", self)
        self.next_btn.setAccessibleName("Next photo")
        self.next_btn.clicked.connect(self._on_next)

        self.upload_btn = QPushButton("Upload photo…", self)
        self.upload_btn.setAccessibleName("Upload a photo for this glaze")
        self.upload_btn.setToolTip(
            "Add a photo to this glaze and type a note to go with it"
        )
        self.upload_btn.clicked.connect(self._on_upload_photo)

        photos_header_row = QHBoxLayout()
        photos_header_row.addWidget(photos_heading)
        photos_header_row.addStretch(1)
        photos_header_row.addWidget(self.prev_btn)
        photos_header_row.addWidget(self.next_btn)
        photos_header_row.addWidget(self.upload_btn)

        detail_panel = QWidget(self)
        detail_layout = QVBoxLayout(detail_panel)
        detail_layout.setContentsMargins(0, 0, 0, 0)
        detail_layout.addLayout(recipe_header_row)
        detail_layout.addWidget(self.recipe_meta)
        detail_layout.addWidget(self.recipe_box)
        detail_layout.addLayout(photos_header_row)
        detail_layout.addWidget(self.photo_counter)
        detail_layout.addLayout(main_photo_row)
        detail_layout.addWidget(self.image_label, stretch=1)
        detail_layout.addLayout(note_header_row)
        detail_layout.addWidget(self.note_box)
        detail_layout.addWidget(self.photo_list)
        detail_layout.addStretch(1)

        self.detail_scroll = QScrollArea(self)
        self.detail_scroll.setWidgetResizable(True)
        self.detail_scroll.setWidget(detail_panel)

        splitter = QSplitter(Qt.Orientation.Vertical, self)
        splitter.addWidget(results_panel)
        splitter.addWidget(self.detail_scroll)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([190, 430])

        layout = QVBoxLayout(self)
        layout.addWidget(splitter)

        self._clear_details()
        self.refresh()

    # -- public API ------------------------------------------------------

    def refresh(self, *_args) -> None:
        """Reload the glaze list and keep the selected glaze and photo."""
        selected_id = self._recipe_id
        selected_photo = (
            self._photos[self._photo_index].path
            if 0 <= self._photo_index < len(self._photos)
            else ""
        )
        entries = list_glazes(self._conn, self.search_edit.text())

        self.glaze_list.blockSignals(True)
        self.glaze_list.clear()
        selected_item: Optional[QListWidgetItem] = None
        for entry in entries:
            meta = []
            if entry.target_cone:
                meta.append(entry.target_cone)
            meta.append(f"{entry.photo_count} photo{'s' if entry.photo_count != 1 else ''}")
            item = QListWidgetItem(f"{entry.name}\n{' · '.join(meta)}")
            item.setData(Qt.ItemDataRole.UserRole, entry.recipe_id)
            item.setToolTip(f"{entry.name} — {entry.photo_count} photo(s)")
            icon = self._icon_for(entry.thumbnail_path, LIST_THUMBNAIL_SIZE)
            if icon is not None:
                item.setIcon(icon)
            self.glaze_list.addItem(item)
            if entry.recipe_id == selected_id:
                selected_item = item
        if selected_item is not None:
            self.glaze_list.setCurrentItem(selected_item)
        else:
            self.glaze_list.setCurrentRow(-1)
        self.glaze_list.blockSignals(False)

        if not entries:
            self.count_label.setText(
                "No glazes match this search."
                if self.search_edit.text().strip()
                else "No glazes saved yet."
            )
        else:
            self.count_label.setText(
                f"{len(entries)} glaze{'s' if len(entries) != 1 else ''}"
            )

        if selected_item is not None and selected_id is not None:
            self._show_recipe(selected_id)
            if selected_photo:
                self._select_photo_by_path(selected_photo)
        elif selected_id is not None:
            self._clear_details()

    # -- list selection ---------------------------------------------------

    def _on_glaze_selected(self, current, _previous=None) -> None:
        if current is None:
            self._clear_details()
            return
        recipe_id = current.data(Qt.ItemDataRole.UserRole)
        if recipe_id is None:
            self._clear_details()
            return
        self._show_recipe(int(recipe_id))

    def _show_recipe(self, recipe_id: int) -> None:
        recipe = get_recipe(self._conn, recipe_id)
        if recipe is None:
            self._clear_details()
            return
        self._recipe_id = recipe_id
        self._main_photo = normalize_path(recipe.hero_photo)
        self.upload_btn.setEnabled(True)
        self.edit_recipe_btn.setEnabled(True)
        self.recipe_title.setText(recipe.name)

        meta = []
        if recipe.target_cone:
            meta.append(recipe.target_cone)
        if recipe.tags:
            meta.append(recipe.tags)
        self.recipe_meta.setText(" · ".join(meta))

        lines: list[str] = []
        for item in recipe.items:
            prefix = "+ " if item.is_addition else ""
            unit = "%" if item.amount_unit == "percent" else " g"
            lines.append(
                f"{prefix}{item.material_name or 'Material'}: {item.amount:g}{unit}"
            )
        if not lines:
            lines.append("No materials saved for this recipe yet.")
        if recipe.notes.strip():
            lines.extend(["", "Recipe notes:", recipe.notes.strip()])
        self.recipe_box.setPlainText("\n".join(lines))

        self._photos = photo_entries_for_recipe(self._conn, recipe_id)
        self.photo_list.blockSignals(True)
        self.photo_list.clear()
        for index, photo in enumerate(self._photos):
            label = f"Photo {index + 1}"
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, photo.path)
            item.setToolTip(photo.note or label)
            icon = self._icon_for(photo.path, PHOTO_THUMBNAIL_SIZE)
            if icon is not None:
                item.setIcon(icon)
            self.photo_list.addItem(item)
        self.photo_list.blockSignals(False)

        if self._photos:
            self._show_photo(0)
        else:
            self._show_photo(-1)

    def _clear_details(self) -> None:
        self._recipe_id = None
        self._main_photo = ""
        self._photos = []
        self._photo_index = -1
        self._current_pixmap = None
        self.upload_btn.setEnabled(False)
        self.edit_recipe_btn.setEnabled(False)
        self.recipe_title.setText("Select a glaze")
        self.recipe_meta.setText("")
        self.recipe_box.clear()
        self.photo_list.blockSignals(True)
        self.photo_list.clear()
        self.photo_list.blockSignals(False)
        self.photo_counter.setText("No photos")
        self.image_label.setPixmap(QPixmap())
        self.image_label.setText("Select a glaze to see its photos.")
        self.note_box.clear()
        self.prev_btn.setEnabled(False)
        self.next_btn.setEnabled(False)
        self.edit_note_btn.setEnabled(False)
        self.remove_photo_btn.setEnabled(False)
        self._update_main_photo_controls()

    # -- photos and notes -------------------------------------------------

    def _icon_for(self, photo_path: str, size: int) -> Optional[QIcon]:
        if not photo_path:
            return None
        abs_path = recipe_files.resolve_photo_path(self._conn, photo_path)
        if not abs_path.is_file():
            return None
        pixmap = QPixmap(str(abs_path))
        if pixmap.isNull():
            return None
        scaled = pixmap.scaled(
            QSize(size, size),
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        return QIcon(scaled)

    def _show_photo(self, index: int) -> None:
        if index < 0 or index >= len(self._photos):
            self._photo_index = -1
            self._current_pixmap = None
            self.photo_counter.setText("No photos")
            self.image_label.setPixmap(QPixmap())
            self.image_label.setText(
                "Select a glaze to see its photos."
                if self._recipe_id is None
                else "No photos saved for this glaze yet. Use Upload photo to add one."
            )
            self.note_box.setPlainText(
                "" if self._recipe_id is None else "No photo to show a note for."
            )
            self.prev_btn.setEnabled(False)
            self.next_btn.setEnabled(False)
            self.edit_note_btn.setEnabled(False)
            self.remove_photo_btn.setEnabled(False)
            self.photo_list.blockSignals(True)
            self.photo_list.setCurrentRow(-1)
            self.photo_list.blockSignals(False)
            self._update_main_photo_controls()
            return

        self._photo_index = index
        photo = self._photos[index]
        self.photo_counter.setText(f"Photo {index + 1} of {len(self._photos)}")
        self.note_box.setPlainText(photo.note.strip() or "No note for this photo.")

        abs_path = recipe_files.resolve_photo_path(self._conn, photo.path)
        pixmap = QPixmap(str(abs_path))
        self._current_pixmap = pixmap if not pixmap.isNull() else None
        if self._current_pixmap is None:
            self.image_label.setPixmap(QPixmap())
            self.image_label.setText("Could not load this photo.")
        else:
            self.image_label.setText("")
            self._rescale_and_show()

        many = len(self._photos) > 1
        self.prev_btn.setEnabled(many)
        self.next_btn.setEnabled(many)
        editable = photo.source == SOURCE_UPLOAD and photo.row_id is not None
        self.edit_note_btn.setEnabled(editable)
        self.remove_photo_btn.setEnabled(editable)
        self._update_main_photo_controls()
        if self.photo_list.currentRow() != index:
            self.photo_list.blockSignals(True)
            self.photo_list.setCurrentRow(index)
            self.photo_list.blockSignals(False)

    def _rescale_and_show(self) -> None:
        if self._current_pixmap is None:
            return
        size = self.image_label.size()
        if size.width() <= 1 or size.height() <= 1:
            return
        scaled = self._current_pixmap.scaled(
            size,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        self.image_label.setPixmap(scaled)

    def resizeEvent(self, event) -> None:  # noqa: N802 (Qt override naming)
        super().resizeEvent(event)
        self._rescale_and_show()

    def _on_photo_row_changed(self, row: int) -> None:
        if 0 <= row < len(self._photos):
            self._show_photo(row)

    def _on_prev(self) -> None:
        if len(self._photos) > 1:
            self._show_photo((self._photo_index - 1) % len(self._photos))

    def _on_next(self) -> None:
        if len(self._photos) > 1:
            self._show_photo((self._photo_index + 1) % len(self._photos))

    def _select_photo_by_path(self, photo_path: str) -> None:
        for index, photo in enumerate(self._photos):
            if photo.path == photo_path:
                self._show_photo(index)
                return

    # -- upload -----------------------------------------------------------

    def _ask_photo_note(self) -> tuple[str, bool]:
        """Ask for the photo's note; OK with an empty box still uploads."""
        return QInputDialog.getMultiLineText(
            self,
            "Photo note",
            "Add a note for this photo (optional):",
            "",
        )

    def _on_upload_photo(self) -> None:
        if self._recipe_id is None:
            return
        path, _selected_filter = QFileDialog.getOpenFileName(
            self, "Upload photo", "", PHOTO_FILE_FILTER
        )
        if not path:
            return
        if not QImageReader(path).canRead():
            report_write_failure(
                self,
                "Couldn't upload the photo",
                ValueError("The selected file is not a readable image."),
            )
            return
        note, accepted = self._ask_photo_note()
        if not accepted:
            return
        try:
            stored = add_photo(self._conn, self._recipe_id, path, note)
        except (OSError, ValueError, sqlite3.Error) as exc:
            report_write_failure(self, "Couldn't upload the photo", exc)
            return
        self.refresh()
        self._select_photo_by_path(stored.path)

    def _update_main_photo_controls(self) -> None:
        photo = (
            self._photos[self._photo_index]
            if 0 <= self._photo_index < len(self._photos)
            else None
        )
        is_main = photo is not None and photo.path == self._main_photo
        if self._recipe_id is None:
            self.main_photo_label.setText("")
        elif self._main_photo:
            self.main_photo_label.setText(
                "This photo is the main photo."
                if is_main
                else "Another photo is the main photo."
            )
        else:
            self.main_photo_label.setText("No main photo.")
        uploaded = (
            photo is not None
            and photo.source == SOURCE_UPLOAD
            and photo.row_id is not None
            and recipe_files.resolve_photo_path(self._conn, photo.path).is_file()
        )
        self.set_main_photo_btn.setEnabled(uploaded and not is_main)
        self.clear_main_photo_btn.setEnabled(
            self._recipe_id is not None and bool(self._main_photo)
        )

    def _on_set_main_photo(self) -> None:
        photo = self._selected_uploaded_photo()
        if photo is None or self._recipe_id is None:
            return
        try:
            updated = set_uploaded_main_photo(self._conn, self._recipe_id, photo.path)
        except sqlite3.Error as exc:
            report_write_failure(self, "Couldn't set the main photo", exc)
            return
        if not updated:
            report_write_failure(
                self,
                "Couldn't set the main photo",
                ValueError("The photo file could not be found."),
            )
            return
        self.refresh()
        self.heroPhotoChanged.emit(self._recipe_id)

    def _on_clear_main_photo(self) -> None:
        if self._recipe_id is None or not self._main_photo:
            return
        try:
            set_recipe_hero_photo(self._conn, self._recipe_id, "")
        except sqlite3.Error as exc:
            report_write_failure(self, "Couldn't clear the main photo", exc)
            return
        self.refresh()
        self.heroPhotoChanged.emit(self._recipe_id)

    def _on_edit_recipe(self) -> None:
        if self._recipe_id is not None:
            self.recipeOpenRequested.emit(self._recipe_id)

    def _selected_uploaded_photo(self) -> Optional[GlazePhoto]:
        if self._recipe_id is None or not (0 <= self._photo_index < len(self._photos)):
            return None
        photo = self._photos[self._photo_index]
        if photo.source != SOURCE_UPLOAD or photo.row_id is None:
            return None
        return photo

    def _on_edit_note(self) -> None:
        photo = self._selected_uploaded_photo()
        if photo is None or self._recipe_id is None:
            return
        note, accepted = QInputDialog.getMultiLineText(
            self, "Edit photo note", "Photo note:", photo.note
        )
        if not accepted:
            return
        try:
            updated = set_uploaded_note(
                self._conn, self._recipe_id, photo.path, note
            )
        except sqlite3.Error as exc:
            report_write_failure(self, "Couldn't save the photo note", exc)
            return
        if not updated:
            return
        self.refresh()

    def _on_remove_photo(self) -> None:
        photo = self._selected_uploaded_photo()
        if photo is None or self._recipe_id is None:
            return
        photos_before = list(self._photos)
        removed_index = self._photo_index
        was_main = photo.path == self._main_photo
        message = "Remove this uploaded photo?\n\n"
        if was_main:
            message += (
                "This is the recipe's main photo. Removing it clears the main "
                "photo.\n\n"
            )
        message += (
            "The photo file will be deleted, unless another record still uses "
            "it. This cannot be undone."
        )
        answer = QMessageBox.question(
            self,
            "Remove uploaded photo",
            message,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            result = remove_uploaded_photo(self._conn, self._recipe_id, photo.path)
        except (OSError, sqlite3.Error) as exc:
            report_write_failure(self, "Couldn't remove the photo", exc)
            return
        if not result.removed:
            return
        self.refresh()
        if not result.kept_in_use:
            neighbor_path = ""
            if removed_index + 1 < len(photos_before):
                neighbor_path = photos_before[removed_index + 1].path
            elif removed_index > 0:
                neighbor_path = photos_before[removed_index - 1].path
            if neighbor_path:
                self._select_photo_by_path(neighbor_path)
        if was_main:
            self.heroPhotoChanged.emit(self._recipe_id)
        if result.kept_in_use:
            QMessageBox.information(
                self,
                "Photo removed",
                "The photo was removed from this glaze, but its file stays "
                "because another record still uses it.",
            )
        elif not result.file_deleted:
            QMessageBox.warning(
                self,
                "Photo removed",
                "The photo was removed from this glaze, but its file could "
                "not be deleted.",
            )

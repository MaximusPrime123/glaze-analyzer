"""
Photo gallery for the Firing History tab (post-Phase-5): browses every
photo attached to any firing test of the currently loaded recipe, all
in one place, with in-app Previous/Next navigation -- rather than
having to open each firing test's own edit dialog and view its photos
one at a time via the OS's external image viewer (still how a single
photo gets opened from inside the edit dialog itself; this is the
"look at this glaze's whole photo history" view instead).

Photos are gathered across ALL of the recipe's firing tests, ordered to
match list_firing_tests()'s own most-recent-first order, each captioned
with which firing it came from so a photo's context isn't lost once
it's pulled out of its individual firing-test record.
"""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton

from core.models import list_firing_tests
from core import recipe_files


class PhotoGallery(QWidget):
    # The user chose the currently shown photo as the recipe's representative
    # photo. The panel owns the database write; the gallery only asks.
    heroPhotoRequested = Signal(str)

    def __init__(self, conn, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._conn = conn
        self._recipe_id: Optional[int] = None
        self._photos: list[tuple[str, str]] = []  # (caption, relative_path), most-recent-firing-first
        self._hero_path = ""
        self._index = 0
        self._current_pixmap: Optional[QPixmap] = None  # cached so resizing doesn't re-read the file

        self.image_label = QLabel(self)
        self.image_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.image_label.setMinimumHeight(220)
        self.image_label.setStyleSheet("background: #ddd; border: 1px solid #bbb; color: #666;")

        self.caption_label = QLabel(self)
        self.caption_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.caption_label.setStyleSheet("color: #666;")

        self.prev_btn = QPushButton("◀ Previous", self)
        self.prev_btn.clicked.connect(self._on_prev)
        self.next_btn = QPushButton("Next ▶", self)
        self.next_btn.clicked.connect(self._on_next)

        self.hero_btn = QPushButton("Use as recipe photo", self)
        self.hero_btn.setToolTip(
            "Show this photo beside the recipe in lists -- the tile that best "
            "represents how the glaze actually came out"
        )
        self.hero_btn.clicked.connect(self._on_use_as_hero)

        nav_row = QHBoxLayout()
        nav_row.addStretch(1)
        nav_row.addWidget(self.prev_btn)
        nav_row.addWidget(self.next_btn)
        nav_row.addWidget(self.hero_btn)
        nav_row.addStretch(1)

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("<b>Photos</b>", self))
        layout.addWidget(self.image_label, stretch=1)
        layout.addWidget(self.caption_label)
        layout.addLayout(nav_row)

        self._refresh_display()

    # -- public API ------------------------------------------------------

    def set_recipe(self, recipe_id: Optional[int]) -> None:
        self._recipe_id = recipe_id
        self.refresh()

    def refresh(self) -> None:
        """Call whenever firing tests (and therefore their photos) might
        have changed -- FiringHistoryPanel calls this from its own
        refresh(), so add/edit/delete of a firing test keeps the gallery
        in sync automatically."""
        self._photos = []
        if self._recipe_id is not None:
            for ft in list_firing_tests(self._conn, self._recipe_id):
                label_bits = [ft.date_fired or "undated"]
                if ft.surface_result:
                    label_bits.append(ft.surface_result)
                caption = " — ".join(label_bits)
                for photo_path in ft.photo_paths:
                    self._photos.append((caption, photo_path))
        self._hero_path = ""
        if self._recipe_id is not None:
            row = self._conn.execute(
                "SELECT hero_photo FROM recipes WHERE id = ?", (self._recipe_id,)
            ).fetchone()
            self._hero_path = row["hero_photo"] if row else ""
        self._index = min(self._index, max(len(self._photos) - 1, 0))
        self._load_current_pixmap()
        self._refresh_display()

    # -- internal -----------------------------------------------------------

    def _load_current_pixmap(self) -> None:
        if not self._photos:
            self._current_pixmap = None
            return
        _, rel_path = self._photos[self._index]
        abs_path = recipe_files.resolve_photo_path(self._conn, rel_path)
        pixmap = QPixmap(str(abs_path))
        self._current_pixmap = pixmap if not pixmap.isNull() else None

    def _refresh_display(self) -> None:
        has_photos = bool(self._photos)
        self.prev_btn.setEnabled(has_photos)
        self.next_btn.setEnabled(has_photos)
        self.hero_btn.setEnabled(has_photos)

        if not has_photos:
            self.image_label.setPixmap(QPixmap())
            self.image_label.setText(
                "No photos attached to any firing test yet." if self._recipe_id is not None else ""
            )
            self.caption_label.setText("")
            return

        caption, _ = self._photos[self._index]
        if self._current_pixmap is None:
            self.image_label.setPixmap(QPixmap())
            self.image_label.setText("Could not load this image.")
        else:
            self.image_label.setText("")
            self._rescale_and_show()
        suffix = " · recipe photo" if self._photos[self._index][1] == self._hero_path else ""
        self.caption_label.setText(
            f"Photo {self._index + 1} of {len(self._photos)} — {caption}{suffix}"
        )

    def _rescale_and_show(self) -> None:
        if self._current_pixmap is None:
            return
        scaled = self._current_pixmap.scaled(
            self.image_label.size(),
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        self.image_label.setPixmap(scaled)

    def resizeEvent(self, event) -> None:  # noqa: N802 (Qt override naming)
        super().resizeEvent(event)
        self._rescale_and_show()

    def _on_use_as_hero(self) -> None:
        if self._photos:
            self.heroPhotoRequested.emit(self._photos[self._index][1])

    def _on_prev(self) -> None:
        if self._photos:
            self._index = (self._index - 1) % len(self._photos)
            self._load_current_pixmap()
            self._refresh_display()

    def _on_next(self) -> None:
        if self._photos:
            self._index = (self._index + 1) % len(self._photos)
            self._load_current_pixmap()
            self._refresh_display()

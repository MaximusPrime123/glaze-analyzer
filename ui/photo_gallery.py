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

A photo's own caption and its place in its firing test's photo list are
edited here too, so the tile that shows the defect is the one that carries
the note about it -- see core.firing_photos.
"""

from __future__ import annotations

import sqlite3
from typing import Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
)

from core.models import list_firing_tests
from core import recipe_files
from core.firing_photos import move_photo, photo_entries, set_photo_caption
from ui.error_reporting import report_write_failure


class PhotoGallery(QWidget):
    # The user chose the currently shown photo as the recipe's representative
    # photo. The panel owns the database write; the gallery only asks.
    heroPhotoRequested = Signal(str)

    def __init__(self, conn, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._conn = conn
        self._recipe_id: Optional[int] = None
        self._photos: list[tuple[str, str]] = []  # (firing caption, relative_path), most-recent-firing-first
        # Which firing test each photo belongs to, and its place in that
        # test's own list -- the caption and the order are per firing test.
        self._photo_tests: list[tuple[int, int]] = []
        self._photo_captions: list[str] = []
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
        self.caption_label.setWordWrap(True)

        self.caption_edit = QLineEdit(self)
        self.caption_edit.setPlaceholderText("What this photo shows (optional)")
        self.caption_edit.setAccessibleName("Photo caption")
        self.save_caption_btn = QPushButton("Save caption", self)
        self.save_caption_btn.setAccessibleName("Save photo caption")
        self.save_caption_btn.clicked.connect(self._on_save_caption)

        self.prev_btn = QPushButton("◀ Previous", self)
        self.prev_btn.clicked.connect(self._on_prev)
        self.next_btn = QPushButton("Next ▶")
        self.next_btn.clicked.connect(self._on_next)

        self.move_up_btn = QPushButton("Move earlier", self)
        self.move_up_btn.setAccessibleName("Move photo earlier")
        self.move_up_btn.setToolTip(
            "Put this photo before the one before it in this firing test"
        )
        self.move_up_btn.clicked.connect(lambda: self._on_move(-1))
        self.move_down_btn = QPushButton("Move later", self)
        self.move_down_btn.setAccessibleName("Move photo later")
        self.move_down_btn.setToolTip(
            "Put this photo after the one after it in this firing test"
        )
        self.move_down_btn.clicked.connect(lambda: self._on_move(1))

        self.hero_btn = QPushButton("Use as recipe photo", self)
        self.hero_btn.setToolTip(
            "Show this photo beside the recipe in lists -- the tile that best "
            "represents how the glaze actually came out"
        )
        self.hero_btn.clicked.connect(self._on_use_as_hero)

        caption_row = QHBoxLayout()
        caption_row.addWidget(self.caption_edit, stretch=1)
        caption_row.addWidget(self.save_caption_btn)

        nav_row = QHBoxLayout()
        nav_row.addStretch(1)
        nav_row.addWidget(self.prev_btn)
        nav_row.addWidget(self.next_btn)
        nav_row.addWidget(self.move_up_btn)
        nav_row.addWidget(self.move_down_btn)
        nav_row.addWidget(self.hero_btn)
        nav_row.addStretch(1)

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("<b>Photos</b>", self))
        layout.addWidget(self.image_label, stretch=1)
        layout.addWidget(self.caption_label)
        layout.addLayout(caption_row)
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
        self._photo_tests = []
        self._photo_captions = []
        if self._recipe_id is not None:
            for ft in list_firing_tests(self._conn, self._recipe_id):
                label_bits = [ft.date_fired or "undated"]
                if ft.surface_result:
                    label_bits.append(ft.surface_result)
                caption = " — ".join(label_bits)
                for position, (photo_path, photo_caption) in enumerate(photo_entries(ft)):
                    self._photos.append((caption, photo_path))
                    self._photo_tests.append((int(ft.id), position))
                    self._photo_captions.append(photo_caption)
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
        self.caption_edit.setEnabled(has_photos)
        self.save_caption_btn.setEnabled(has_photos)
        self.move_up_btn.setEnabled(False)
        self.move_down_btn.setEnabled(False)

        if not has_photos:
            self.image_label.setPixmap(QPixmap())
            self.image_label.setText(
                "No photos attached to any firing test yet." if self._recipe_id is not None else ""
            )
            self.caption_label.setText("")
            if self.caption_edit.text():
                self.caption_edit.clear()
            return

        caption, _ = self._photos[self._index]
        if self._current_pixmap is None:
            self.image_label.setPixmap(QPixmap())
            self.image_label.setText("Could not load this image.")
        else:
            self.image_label.setText("")
            self._rescale_and_show()
        suffix = " · recipe photo" if self._photos[self._index][1] == self._hero_path else ""
        own_caption = self._photo_captions[self._index]
        line = f"Photo {self._index + 1} of {len(self._photos)} — {caption}{suffix}"
        if own_caption:
            line += f'  "{own_caption}"'
        self.caption_label.setText(line)
        if self.caption_edit.text() != own_caption:
            self.caption_edit.setText(own_caption)
        # The ends are the ends of this firing test's own photos, not of the
        # whole gallery: a photo cannot be moved into another firing.
        first, last = self._test_span(self._index)
        self.move_up_btn.setEnabled(self._index > first)
        self.move_down_btn.setEnabled(self._index < last)

    def _test_span(self, index: int) -> tuple[int, int]:
        """The first and last flat index of the firing test that owns `index`."""
        test_id = self._photo_tests[index][0]
        first = index
        while first > 0 and self._photo_tests[first - 1][0] == test_id:
            first -= 1
        last = index
        while last + 1 < len(self._photo_tests) and self._photo_tests[last + 1][0] == test_id:
            last += 1
        return first, last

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

    def _on_save_caption(self) -> None:
        if not self._photos:
            return
        test_id, _ = self._photo_tests[self._index]
        rel_path = self._photos[self._index][1]
        try:
            stored = set_photo_caption(self._conn, test_id, rel_path, self.caption_edit.text())
        except sqlite3.Error as exc:
            report_write_failure(self, "Couldn't save the caption", exc)
            return
        if not stored:
            return
        self.refresh()

    def _on_move(self, delta: int) -> None:
        if not self._photos:
            return
        test_id, _ = self._photo_tests[self._index]
        rel_path = self._photos[self._index][1]
        try:
            moved = move_photo(self._conn, test_id, rel_path, delta)
        except sqlite3.Error as exc:
            report_write_failure(self, "Couldn't move the photo", exc)
            return
        if not moved:
            return
        # The moved photo stays in place on screen, so the index follows it.
        self._index += delta
        self.refresh()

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

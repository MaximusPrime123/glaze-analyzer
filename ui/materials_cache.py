"""
Single in-memory, refreshable cache of the materials table, shared by
every MaterialSearchField in an open recipe editor so they all see the
same list (and the same order: usage-count descending, per Phase 3's
"most-used first" requirement) without each hitting the DB independently
on every keystroke.

Call .refresh() after anything that changes the materials table --
adding a new material, or incrementing a usage counter on selection --
so every listening field picks up the change immediately.
"""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QObject, Signal

from core.models import Material, list_materials


class MaterialsCache(QObject):
    changed = Signal()

    def __init__(self, conn, parent=None):
        super().__init__(parent)
        self.conn = conn
        self.materials: list[Material] = []
        self.refresh()

    def refresh(self) -> None:
        self.materials = list_materials(self.conn, order_by_usage=True)
        self.changed.emit()

    def by_id(self, material_id: int) -> Optional[Material]:
        for m in self.materials:
            if m.id == material_id:
                return m
        return None

    def as_dict(self) -> dict[int, Material]:
        return {m.id: m for m in self.materials}

"""A row of buttons for the materials in a recipe with no oxide analysis.

Each button opens the material editor for one material, so the analysis can
be added without searching the library first. The bar is rebuilt whenever the
recipe or the material library changes.
"""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QPushButton, QVBoxLayout, QWidget

from core.models import Material
from ui.add_material_dialog import AddMaterialDialog


class MissingAnalysisBar(QWidget):
    materialEdited = Signal()

    def __init__(self, cache=None, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._cache = cache
        # One button per row: long material names stay readable in the
        # narrow editor and Chemistry panes.
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(4)
        self.buttons: list[QPushButton] = []
        self.setVisible(False)

    def set_materials(self, materials: list[Material]) -> None:
        for button in self.buttons:
            self._layout.removeWidget(button)
            button.setParent(None)
            button.deleteLater()
        self.buttons.clear()

        seen: set[int] = set()
        for material in materials:
            if material is None or material.oxide_analysis or material.id in seen:
                continue
            seen.add(material.id)
            button = QPushButton(f"Add analysis for {material.name}", self)
            button.setAccessibleName(f"Add oxide analysis for {material.name}")
            button.setToolTip(
                f"Open the material editor for {material.name} and add its oxide analysis"
            )
            button.clicked.connect(
                lambda _checked=False, material_id=material.id: self._open_editor(material_id)
            )
            self._layout.addWidget(button)
            self.buttons.append(button)
        self.setVisible(bool(self.buttons))

    def _open_editor(self, material_id: int) -> None:
        if self._cache is None:
            return
        material = self._cache.by_id(material_id)
        if material is None:
            return
        dialog = AddMaterialDialog(self._cache, existing_material=material, parent=self)
        dialog.exec()
        if dialog.created_material is not None:
            self.materialEdited.emit()

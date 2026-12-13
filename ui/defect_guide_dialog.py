"""
The defect playbook dialog: pick a recorded defect, read what usually causes
it and what to check, and jump to the control that applies.

The guidance is plain data from core.defect_guide. This dialog only displays
it and emits requests -- it never opens the firing dialog or the schedule
editor itself, because a guide opened from the Kiln Log and one opened from
the firing history need different parents and pick up different state.
"""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from core.defect_guide import (
    ALL_DEFECTS,
    CAVEAT,
    CONTROL_LABELS,
    DefectGuide,
    guide_for,
)
from ui.screen_fit import ScreenFittingDialog


class DefectGuideDialog(ScreenFittingDialog):
    """Browse the playbook; ask to open a related control."""

    scheduleRequested = Signal()
    chemistryRequested = Signal()
    firingDialogRequested = Signal()

    def __init__(
        self,
        defects: Optional[list[str]] = None,
        selected: str = "",
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self.setWindowTitle("Defect guide")
        self.resize(760, 520)

        names = list(defects) if defects else list(ALL_DEFECTS)
        # Keep an unrecognized custom defect in the list: the potter recorded
        # it, and "no entry for this" is more honest than hiding it.
        if selected and selected not in names:
            names.insert(0, selected)

        self.defect_list = QListWidget(self)
        self.defect_list.setFixedWidth(190)
        self.defect_list.setAccessibleName("Recorded defects")
        self.defect_list.setAccessibleDescription(
            "The defects on this firing. Choosing one shows its playbook entry."
        )
        for name in names:
            item = QListWidgetItem(name, self.defect_list)
            item.setData(Qt.ItemDataRole.UserRole, name)
        self.defect_list.currentItemChanged.connect(self._on_selection_changed)

        self.title_label = QLabel(self)
        self.title_label.setStyleSheet("font-size: 16px; font-weight: 600;")
        self.title_label.setAccessibleName("Selected defect")
        self.summary_label = QLabel(self)
        self.summary_label.setWordWrap(True)
        self.summary_label.setAccessibleName("What this defect is")

        self.causes_label = QLabel("Likely causes, most common first", self)
        self.causes_label.setStyleSheet("font-weight: 600; margin-top: 6px;")
        self.causes_list = QListWidget(self)
        self.causes_list.setWordWrap(True)
        self.causes_list.setSelectionMode(QListWidget.SelectionMode.NoSelection)
        self.causes_list.setMinimumHeight(120)
        self.causes_list.setAccessibleName("Likely causes, most common first")
        self.causes_list.setAccessibleDescription(
            "Read in order; the first few are the usual answer. Not a diagnosis."
        )

        self.check_title = QLabel("Check this next", self)
        self.check_title.setStyleSheet("font-weight: 600; margin-top: 6px;")
        self.check_label = QLabel(self)
        self.check_label.setWordWrap(True)
        self.check_label.setAccessibleName("Check this next")

        self.controls_label = QLabel("Relevant controls", self)
        self.controls_label.setStyleSheet("font-weight: 600; margin-top: 6px;")
        self.controls_row = QHBoxLayout()
        self.controls_row.addStretch(1)
        self.control_buttons: dict[str, QPushButton] = {}

        self.sources_label = QLabel(self)
        self.sources_label.setWordWrap(True)
        self.sources_label.setStyleSheet("color: #666; font-size: 11px;")

        self.caveat_label = QLabel(CAVEAT, self)
        self.caveat_label.setWordWrap(True)
        self.caveat_label.setStyleSheet("color: #666; font-size: 11px;")

        detail = QVBoxLayout()
        detail.addWidget(self.title_label)
        detail.addWidget(self.summary_label)
        detail.addWidget(self.causes_label)
        detail.addWidget(self.causes_list)
        detail.addWidget(self.check_title)
        detail.addWidget(self.check_label)
        detail.addWidget(self.controls_label)
        detail.addLayout(self.controls_row)
        detail.addStretch(1)
        detail.addWidget(self.sources_label)
        detail.addWidget(self.caveat_label)

        body = QHBoxLayout()
        body.addWidget(self.defect_list)
        body.addLayout(detail, 1)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, self)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addLayout(body, 1)
        layout.addWidget(buttons)

        # Browsing the list is the whole job; Enter on the default Close is the
        # only safe dialog-level default here (the control buttons do things
        # the guide cannot do for the caller).
        close_button = buttons.button(QDialogButtonBox.StandardButton.Close)
        if close_button is not None:
            close_button.setDefault(True)
        self.setTabOrder(self.defect_list, self.causes_list)
        self.defect_list.setFocus()

        self._guides: dict[str, Optional[DefectGuide]] = {
            name: guide_for(name) for name in names
        }
        if selected:
            self.select_defect(selected)
        elif names:
            self.defect_list.setCurrentRow(0)

    # -- selection -------------------------------------------------------
    def select_defect(self, name: str) -> None:
        for row in range(self.defect_list.count()):
            item = self.defect_list.item(row)
            if item.text().lower() == (name or "").strip().lower():
                self.defect_list.setCurrentRow(row)
                return
        self._show_guide(name, guide_for(name))

    def _on_selection_changed(self, current: Optional[QListWidgetItem], _previous) -> None:
        if current is None:
            return
        name = current.data(Qt.ItemDataRole.UserRole) or current.text()
        self._show_guide(name, self._guides.get(name) or guide_for(name))

    def _show_guide(self, name: str, guide: Optional[DefectGuide]) -> None:
        self.current_defect = name
        self.current_guide = guide
        self.title_label.setText(name)

        for button in self.control_buttons.values():
            self.controls_row.removeWidget(button)
            button.deleteLater()
        self.control_buttons.clear()

        if guide is None:
            self.summary_label.setText(
                "No playbook entry for this defect yet. Check the schedule "
                "soak, the glaze/body fit, and the applied thickness, and note "
                "which change made a difference."
            )
            self.causes_label.setVisible(False)
            self.causes_list.setVisible(False)
            self.check_title.setVisible(False)
            self.check_label.setVisible(False)
            self.controls_label.setVisible(False)
            self.sources_label.setText("")
            return

        self.summary_label.setText(guide.summary)
        self.causes_label.setVisible(True)
        self.causes_list.setVisible(True)
        self.causes_list.clear()
        for cause in guide.causes:
            self.causes_list.addItem(cause)
        self.check_title.setVisible(True)
        self.check_label.setText(guide.check)
        self.controls_label.setVisible(True)
        for key in guide.controls:
            label = CONTROL_LABELS.get(key, key)
            button = QPushButton(label, self)
            button.setObjectName(f"control_{key}")
            button.clicked.connect(self._control_handler(key))
            self.control_buttons[key] = button
            self.controls_row.addWidget(button)
        self.sources_label.setText(" · ".join(guide.sources))

    def _control_handler(self, key: str):
        if key == "schedule":
            return self.scheduleRequested.emit
        if key in ("coe", "body", "chemistry"):
            return self.chemistryRequested.emit
        return self.firingDialogRequested.emit

"""
"Add new material" dialog (Phase 3 spec item 3): manual entry of name,
category, oxide analysis, LOI, cost, and source notes. New materials are
always saved with verified=False (Phase 1's Material dataclass already
defaults to that; this dialog never overrides it for a new entry) --
manual/unconfirmed entry, per spec.

Also doubles as the "Edit material" dialog (post-Phase-4): pass an
`existing_material` to pre-fill every field from it and save via
update_material() instead of add_material() on accept. The one field
that behaves differently in edit mode is `verified` -- a brand new
manual entry is always unverified per spec above, but editing an
existing (possibly already-verified, e.g. seeded) material shouldn't
silently downgrade it, so edit mode shows a checkbox instead of forcing
it False.

Web-search prefill (the spec's stretch goal) is intentionally NOT built
here. That feature would need the DESKTOP APP ITSELF to make a live web
request and parse the result at the moment the user clicks the button --
this Claude session's web-search tool only exists inside this cloud
agent conversation, it isn't something a standalone PySide6 app can call
at runtime. Building it for real would mean adding a search API
integration (API key, ceramics-reference scraping/parsing, or an LLM API
call) to the app itself, which is a materially different and riskier
feature than the rest of this phase. Manual entry below is the complete,
solid path for now, per the brief's "if this isn't feasible yet, skip
it" instruction.
"""

from __future__ import annotations

import sqlite3
from typing import Optional

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (
    QDialog,
    QVBoxLayout,
    QHBoxLayout,
    QFormLayout,
    QLineEdit,
    QComboBox,
    QDoubleSpinBox,
    QCheckBox,
    QTextEdit,
    QTableWidget,
    QHeaderView,
    QPushButton,
    QLabel,
    QDialogButtonBox,
    QWidget,
)

from core.material_lookup import AnalysisMatch, find_analyses
from core.models import Material, add_material, update_material
from ui.error_reporting import report_write_failure
from core.chemistry import reference_data as ref
from core.chemistry.compound_oxides import COMPOUNDS, analysis_from_compound, parse_compound
from ui.material_form_logic import validate_new_material, OxideEntry
from ui.materials_cache import MaterialsCache
from ui.screen_fit import ScreenFittingDialog

COMMON_CATEGORIES = [
    "feldspar", "silica", "clay", "flux", "frit", "colorant",
    "opacifier", "stain", "other",
]


class _WrappedNote(QLabel):
    """A grey note that keeps all of its wrapped text inside a form row.

    QFormLayout sizes a row from the widget's size hint, and a word-wrapped
    QLabel asks for one line there: the rest was cut off and ran into the
    heading below. This label asks for the height its text needs at the width
    it is given, and asks again when its text or its width changes.
    """

    def needed_height(self) -> int:
        width = self.width()
        needed = self.heightForWidth(width) if width > 0 else -1
        return needed if needed > 0 else self.fontMetrics().lineSpacing()

    def sizeHint(self) -> QSize:
        hint = super().sizeHint()
        return QSize(hint.width(), max(hint.height(), self.needed_height()))

    def minimumSizeHint(self) -> QSize:
        return self.sizeHint()

    def _fit_height(self) -> None:
        self.setMinimumHeight(self.needed_height())

    def setText(self, text: str) -> None:
        super().setText(text)
        self._fit_height()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._fit_height()


class AddMaterialDialog(ScreenFittingDialog):
    def __init__(
        self,
        cache: MaterialsCache,
        initial_name: str = "",
        existing_material: Optional[Material] = None,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self._cache = cache
        self._existing_material = existing_material
        self.created_material: Optional[Material] = None

        self.setWindowTitle("Edit Material" if existing_material else "Add New Material")
        # The lookup rows add height; the screen fitter still caps the window
        # and scrolls the form when the screen has less room.
        self.resize(480, 620 if existing_material else 580)

        self.name_edit = QLineEdit(existing_material.name if existing_material else initial_name, self)
        self.category_combo = QComboBox(self)
        self.category_combo.setEditable(True)
        categories = sorted(set(COMMON_CATEGORIES) | {m.category for m in cache.materials})
        self.category_combo.addItems(categories)
        self.category_combo.setCurrentText(existing_material.category if existing_material else "other")
        self.aliases_edit = QLineEdit(self)
        self.aliases_edit.setPlaceholderText("comma-separated, e.g. \"Frit 3134, F-3134\"")
        if existing_material:
            self.aliases_edit.setText(", ".join(existing_material.aliases))

        # -- find a known analysis -----------------------------------------
        # A supplier's data sheet is the usual place an analysis comes from,
        # but many materials already have one in the library or in the
        # bundled reference list. Looking the name up saves retyping six
        # oxide numbers and the LOI, which is where typos get in.
        self._lookup_matches: list[AnalysisMatch] = []
        self.lookup_edit = QLineEdit(self)
        self.lookup_edit.setPlaceholderText("material name, e.g. Whiting")
        self.lookup_edit.setClearButtonEnabled(True)
        self.lookup_edit.returnPressed.connect(self._on_lookup)
        self.lookup_button = QPushButton("Find", self)
        self.lookup_button.setToolTip(
            "Look for a saved or reference analysis with this name"
        )
        self.lookup_button.clicked.connect(self._on_lookup)
        self.lookup_combo = QComboBox(self)
        self.lookup_combo.setEnabled(False)
        self.lookup_use_button = QPushButton("Use this analysis", self)
        self.lookup_use_button.setEnabled(False)
        self.lookup_use_button.setToolTip(
            "Fill the oxide analysis, LOI and category from the chosen match"
        )
        self.lookup_use_button.clicked.connect(self._on_use_lookup)
        self.lookup_status = _WrappedNote(
            "Type a name to fill the analysis from your library or the reference list.", self
        )
        self.lookup_status.setStyleSheet("color: #666;")
        self.lookup_status.setWordWrap(True)

        lookup_find_row = QHBoxLayout()
        lookup_find_row.addWidget(self.lookup_edit, 1)
        lookup_find_row.addWidget(self.lookup_button)

        lookup_choice_row = QHBoxLayout()
        lookup_choice_row.addWidget(self.lookup_combo, 1)
        lookup_choice_row.addWidget(self.lookup_use_button)

        lookup_box = QWidget(self)
        lookup_layout = QVBoxLayout(lookup_box)
        lookup_layout.setContentsMargins(0, 0, 0, 0)
        lookup_layout.addLayout(lookup_find_row)
        lookup_layout.addLayout(lookup_choice_row)
        lookup_layout.addWidget(self.lookup_status)

        form = QFormLayout()
        form.addRow("Name *", self.name_edit)
        form.addRow("Category *", self.category_combo)
        form.addRow("Aliases", self.aliases_edit)
        form.addRow("Find analysis", lookup_box)

        # -- oxide analysis table -----------------------------------------
        # 3 columns (Oxide, Weight %, remove button) rather than relying
        # on QTableWidget row *selection* to know which row to delete --
        # every cell here holds an embedded widget (combo/spinbox), and
        # clicking into those doesn't reliably update currentRow() the
        # way clicking a plain cell would. A per-row button sidesteps
        # that ambiguity entirely (same pattern as recipe_editor.py's
        # material rows).
        self.oxide_table = QTableWidget(0, 3, self)
        self.oxide_table.setHorizontalHeaderLabels(["Oxide", "Weight %", ""])
        self.oxide_table.horizontalHeader().setStretchLastSection(False)
        self.oxide_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.oxide_table.setColumnWidth(2, 32)
        self.oxide_table.verticalHeader().setVisible(False)

        add_oxide_btn = QPushButton("+ Add oxide row", self)
        add_oxide_btn.clicked.connect(lambda: self._add_oxide_row())

        oxide_buttons = QHBoxLayout()
        oxide_buttons.addWidget(add_oxide_btn)
        oxide_buttons.addStretch(1)

        # -- raw material -> oxide helper -----------------------------------
        # Data sheets often quote a material as bought (CaCO3, dolomite,
        # borax decahydrate). Converting here keeps the CO2/water in LOI
        # instead of letting it inflate an oxide, which is the single most
        # common way a hand-entered analysis goes wrong.
        self.compound_combo = QComboBox(self)
        for compound in COMPOUNDS:
            self.compound_combo.addItem(compound.name, compound.name)
            index = self.compound_combo.count() - 1
            self.compound_combo.setItemData(
                index, f"{compound.formula}\n{compound.summary()}", Qt.ToolTipRole
            )
        self.compound_amount_spin = QDoubleSpinBox(self)
        self.compound_amount_spin.setRange(0.0, 100.0)
        self.compound_amount_spin.setDecimals(2)
        self.compound_amount_spin.setValue(100.0)
        self.compound_amount_spin.setSuffix(" %")
        self.compound_amount_spin.setToolTip(
            "How much of this raw material is in the material being entered; "
            "its oxides and LOI are added proportionally"
        )
        add_compound_btn = QPushButton("Add to analysis", self)
        add_compound_btn.setToolTip("Convert this raw material into oxides and LOI and add them below")
        add_compound_btn.clicked.connect(self._on_add_compound)

        compound_row = QHBoxLayout()
        compound_row.addWidget(QLabel("Raw material:", self))
        compound_row.addWidget(self.compound_combo, 1)
        compound_row.addWidget(self.compound_amount_spin)
        compound_row.addWidget(add_compound_btn)

        compound_hint = QLabel(
            "Adding from a raw material (whiting, dolomite, borax…) converts it to "
            "its fired oxides and adds the carbonate/hydrate loss to LOI.",
            self,
        )
        compound_hint.setStyleSheet("color: #666; font-style: italic;")
        compound_hint.setWordWrap(True)

        self.loi_enabled = QCheckBox("LOI known:", self)
        self.loi_enabled.setChecked(existing_material.loi is not None if existing_material else True)
        self.loi_spin = QDoubleSpinBox(self)
        self.loi_spin.setRange(0.0, 100.0)
        self.loi_spin.setSuffix(" %")
        if existing_material and existing_material.loi is not None:
            self.loi_spin.setValue(existing_material.loi)
        self.loi_spin.setEnabled(self.loi_enabled.isChecked())
        self.loi_enabled.toggled.connect(self.loi_spin.setEnabled)

        loi_row = QHBoxLayout()
        loi_row.addWidget(self.loi_enabled)
        loi_row.addWidget(self.loi_spin)
        loi_row.addStretch(1)

        self.total_label = QLabel(self)
        self.total_label.setStyleSheet("color: #666;")

        has_cost = existing_material is not None and existing_material.cost_per_unit is not None
        self.cost_enabled = QCheckBox("Cost known:", self)
        self.cost_enabled.setChecked(has_cost)
        self.cost_spin = QDoubleSpinBox(self)
        self.cost_spin.setRange(0.0, 100000.0)
        self.cost_spin.setDecimals(2)
        self.cost_spin.setEnabled(has_cost)
        if has_cost:
            self.cost_spin.setValue(existing_material.cost_per_unit)
        self.cost_unit_edit = QLineEdit(existing_material.cost_unit if existing_material else "lb", self)
        self.cost_unit_edit.setEnabled(has_cost)
        self.cost_unit_edit.setFixedWidth(60)
        self.cost_enabled.toggled.connect(self.cost_spin.setEnabled)
        self.cost_enabled.toggled.connect(self.cost_unit_edit.setEnabled)

        cost_row = QHBoxLayout()
        cost_row.addWidget(self.cost_enabled)
        cost_row.addWidget(self.cost_spin)
        cost_row.addWidget(QLabel("per", self))
        cost_row.addWidget(self.cost_unit_edit)
        cost_row.addStretch(1)

        self.source_notes_edit = QTextEdit(self)
        self.source_notes_edit.setPlaceholderText(
            "Where this analysis came from (supplier data sheet, published reference, etc.)"
        )
        self.source_notes_edit.setFixedHeight(60)
        if existing_material:
            self.source_notes_edit.setPlainText(existing_material.source_notes)

        self.error_label = QLabel(self)
        self.error_label.setStyleSheet("color: #c62828;")
        self.error_label.setWordWrap(True)
        self.error_label.setVisible(False)

        self.warning_label = QLabel(self)
        self.warning_label.setStyleSheet("color: #b35900;")
        self.warning_label.setWordWrap(True)
        self.warning_label.setVisible(False)

        # Warnings are shown while the form is being filled in, so they are
        # read before OK saves the material and closes the dialog. Saving is
        # still not blocked: warnings never stop the write.
        self.name_edit.textChanged.connect(self._update_total_label)
        self.loi_spin.valueChanged.connect(self._update_total_label)
        self.loi_enabled.toggled.connect(self._update_total_label)

        # New manual entries are always unverified, per Phase 3 spec --
        # no user control over that. Editing an existing material is
        # different: silently downgrading an already-verified (e.g.
        # seeded) material just because someone fixed a typo would be
        # surprising, so edit mode exposes the flag as a checkbox
        # instead of a fixed note.
        self.verified_checkbox: Optional[QCheckBox] = None
        if existing_material:
            self.verified_checkbox = QCheckBox(
                "Verified (known-good data, e.g. from a published reference)", self
            )
            self.verified_checkbox.setChecked(existing_material.verified)
            unverified_note = None
        else:
            unverified_note = QLabel(
                "This material will be saved as UNVERIFIED (manual entry) -- "
                "same status as any user-added material in Phase 1.", self
            )
            unverified_note.setStyleSheet("color: #666; font-style: italic;")
            unverified_note.setWordWrap(True)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, self)
        if existing_material:
            buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Save changes")
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(QLabel("Oxide analysis (weight %)", self))
        layout.addLayout(compound_row)
        layout.addWidget(compound_hint)
        layout.addWidget(self.oxide_table)
        layout.addLayout(oxide_buttons)
        layout.addLayout(loi_row)
        layout.addWidget(self.total_label)
        layout.addLayout(cost_row)
        layout.addWidget(QLabel("Source notes", self))
        layout.addWidget(self.source_notes_edit)
        if self.verified_checkbox is not None:
            layout.addWidget(self.verified_checkbox)
        else:
            layout.addWidget(unverified_note)
        layout.addWidget(self.error_label)
        layout.addWidget(self.warning_label)
        layout.addWidget(buttons)

        if existing_material and existing_material.oxide_analysis:
            for oxide, weight_pct in existing_material.oxide_analysis.items():
                self._add_oxide_row(oxide, weight_pct)
        else:
            self._add_oxide_row()  # start with one empty row for convenience
        self._update_total_label()

    # -- find a known analysis ---------------------------------------------

    def _on_lookup(self) -> None:
        """List the saved and reference analyses that answer the typed name."""
        query = self.lookup_edit.text().strip()
        self._lookup_matches = []
        self.lookup_combo.clear()
        self.lookup_combo.setEnabled(False)
        self.lookup_use_button.setEnabled(False)

        if not query:
            self.lookup_status.setText("Type a material name first, then choose Find.")
            return

        matches = find_analyses(query, self._cache.materials)
        if not matches:
            # Say it plainly, and leave every field as it was: a name the
            # app does not know must not empty the form the user is filling.
            self.lookup_status.setText(
                f'No saved or reference analysis matches "{query}". Nothing was '
                "changed -- type the numbers below, or add the oxides one row at a time."
            )
            return

        self._lookup_matches = matches
        for match in matches:
            self.lookup_combo.addItem(match.label)
        self.lookup_combo.setCurrentIndex(0)
        self.lookup_combo.setEnabled(True)
        self.lookup_use_button.setEnabled(True)
        plural = "match" if len(matches) == 1 else "matches"
        self.lookup_status.setText(
            f"Found {len(matches)} {plural}. Pick one, then choose Use this analysis."
        )

    def _on_use_lookup(self) -> None:
        """Fill the form from the chosen match."""
        index = self.lookup_combo.currentIndex()
        if not (0 <= index < len(self._lookup_matches)):
            return
        match = self._lookup_matches[index]
        self._apply_match(match)
        where = "your library" if match.source == "library" else "the reference list"
        self.lookup_status.setText(
            f"Filled the analysis from {match.name} in {where}. Check the numbers "
            "against your supplier's sheet before saving."
        )

    def _apply_match(self, match: AnalysisMatch) -> None:
        """Put a match's analysis into the form, replacing the oxide rows."""
        # Only empty text fields are filled: the name and aliases the user
        # typed are their own material's identity, and overwriting them
        # would make two library entries of the same name.
        if not self.name_edit.text().strip():
            self.name_edit.setText(match.name)
        if not self.aliases_edit.text().strip():
            self.aliases_edit.setText(", ".join(match.aliases))
        self.category_combo.setCurrentText(match.category)

        self.oxide_table.setRowCount(0)
        for oxide, weight_pct in match.oxide_analysis.items():
            self._add_oxide_row(oxide, weight_pct)
        if self.oxide_table.rowCount() == 0:
            self._add_oxide_row()

        if match.loi is None:
            self.loi_enabled.setChecked(False)
        else:
            self.loi_enabled.setChecked(True)
            self.loi_spin.setValue(match.loi)

        if not self.source_notes_edit.toPlainText().strip():
            self.source_notes_edit.setPlainText(match.source_notes)
        self._update_total_label()

    # -- raw material helper -----------------------------------------------

    def _find_oxide_row(self, oxide: str) -> Optional[int]:
        """The row already holding `oxide`, if any (case-insensitive)."""
        for row in range(self.oxide_table.rowCount()):
            widget = self.oxide_table.cellWidget(row, 0)
            if widget is not None and widget.currentText().strip().lower() == oxide.lower():
                return row
        return None

    def _first_blank_row(self) -> Optional[int]:
        """An empty oxide row left over from the form's initial state, if any."""
        for row in range(self.oxide_table.rowCount()):
            widget = self.oxide_table.cellWidget(row, 0)
            if widget is not None and not widget.currentText().strip():
                return row
        return None

    def _on_add_compound(self) -> None:
        """Merge the selected raw material's fired analysis into the table."""
        name = self.compound_combo.currentData() or self.compound_combo.currentText()
        compound = parse_compound(name)
        if compound is None:  # the combo is data-driven; unreachable in practice
            return
        try:
            oxides, loi = analysis_from_compound(compound, self.compound_amount_spin.value())
        except ValueError:
            return

        for oxide, pct in oxides.items():
            row = self._find_oxide_row(oxide)
            if row is None:
                row = self._first_blank_row()
            if row is None:
                self._add_oxide_row(oxide, pct)
                continue
            oxide_widget = self.oxide_table.cellWidget(row, 0)
            weight_widget = self.oxide_table.cellWidget(row, 1)
            if oxide_widget is not None and not oxide_widget.currentText().strip():
                oxide_widget.setCurrentText(oxide)
            if weight_widget is not None:
                weight_widget.setValue(min(100.0, weight_widget.value() + pct))

        if loi > 0:
            self.loi_enabled.setChecked(True)
            self.loi_spin.setValue(min(100.0, self.loi_spin.value() + loi))
        self._update_total_label()

    # -- oxide table helpers -----------------------------------------------

    def _add_oxide_row(self, oxide: str = "", weight_pct: float = 0.0) -> None:
        row = self.oxide_table.rowCount()
        self.oxide_table.insertRow(row)

        oxide_combo = QComboBox(self.oxide_table)
        oxide_combo.setEditable(True)
        oxide_combo.addItems(sorted(ref.MOLECULAR_WEIGHTS.keys()))
        if oxide:
            oxide_combo.setCurrentText(oxide)
        else:
            oxide_combo.setCurrentIndex(-1)
        self.oxide_table.setCellWidget(row, 0, oxide_combo)

        oxide_combo.currentTextChanged.connect(self._update_total_label)

        weight_spin = QDoubleSpinBox(self.oxide_table)
        weight_spin.setRange(0.0, 100.0)
        weight_spin.setDecimals(2)
        weight_spin.setValue(weight_pct)
        weight_spin.valueChanged.connect(self._update_total_label)
        self.oxide_table.setCellWidget(row, 1, weight_spin)

        remove_btn = QPushButton("✕", self.oxide_table)
        remove_btn.setFixedWidth(28)
        remove_btn.clicked.connect(lambda checked=False, btn=remove_btn: self._remove_oxide_row(btn))
        self.oxide_table.setCellWidget(row, 2, remove_btn)

    def _remove_oxide_row(self, button: QPushButton) -> None:
        for row in range(self.oxide_table.rowCount()):
            if self.oxide_table.cellWidget(row, 2) is button:
                self.oxide_table.removeRow(row)
                self._update_total_label()
                return

    def _oxide_entries(self) -> list[OxideEntry]:
        entries = []
        for row in range(self.oxide_table.rowCount()):
            oxide_widget = self.oxide_table.cellWidget(row, 0)
            weight_widget = self.oxide_table.cellWidget(row, 1)
            oxide = oxide_widget.currentText().strip() if oxide_widget else ""
            weight = weight_widget.value() if weight_widget else 0.0
            if oxide:  # blank rows (never filled in) are just ignored, not errors
                entries.append(OxideEntry(oxide=oxide, weight_pct=weight))
        return entries

    def _other_material_names_lower(self) -> set[str]:
        other_materials = [
            m for m in self._cache.materials
            if self._existing_material is None or m.id != self._existing_material.id
        ]
        return {m.name.lower() for m in other_materials} | {
            a.lower() for m in other_materials for a in m.aliases
        }

    def _update_total_label(self) -> None:
        entries = self._oxide_entries()
        total = sum(e.weight_pct for e in entries)
        loi = self.loi_spin.value() if self.loi_enabled.isChecked() else 0.0
        self.total_label.setText(f"Oxide total: {total:.1f}%  +  LOI: {loi:.1f}%  =  {total + loi:.1f}%")
        self._refresh_warnings(entries, loi if self.loi_enabled.isChecked() else None)

    def _refresh_warnings(self, entries: list[OxideEntry], loi: Optional[float]) -> None:
        """Show the form's non-blocking warnings while the user is editing."""
        if not self.name_edit.text().strip() and not entries:
            self.warning_label.setVisible(False)
            return
        result = validate_new_material(
            name=self.name_edit.text().strip(),
            category=self.category_combo.currentText().strip(),
            oxide_entries=entries,
            loi=loi,
            existing_names_lower=self._other_material_names_lower(),
        )
        if result.errors or not result.warnings:
            self.warning_label.setVisible(False)
            return
        self.warning_label.setText("\n".join(f"• {w}" for w in result.warnings))
        self.warning_label.setVisible(True)

    # -- save ----------------------------------------------------------------

    def _on_accept(self) -> None:
        self._update_total_label()
        name = self.name_edit.text().strip()
        category = self.category_combo.currentText().strip()
        aliases = [a.strip() for a in self.aliases_edit.text().split(",") if a.strip()]
        oxide_entries = self._oxide_entries()
        loi = self.loi_spin.value() if self.loi_enabled.isChecked() else None

        # Exclude the material being edited from its own duplicate-name
        # check -- otherwise saving an edit without renaming it (or
        # renaming it to one of its own existing aliases) would falsely
        # flag it as colliding with itself.
        result = validate_new_material(
            name=name,
            category=category,
            oxide_entries=oxide_entries,
            loi=loi,
            existing_names_lower=self._other_material_names_lower(),
        )

        if not result.is_valid:
            self.error_label.setText("\n".join(f"• {e}" for e in result.errors))
            self.error_label.setVisible(True)
            self.warning_label.setVisible(False)
            return

        if result.warnings:
            self.warning_label.setText("\n".join(f"• {w}" for w in result.warnings))
            self.warning_label.setVisible(True)
        self.error_label.setVisible(False)

        material = Material(
            id=self._existing_material.id if self._existing_material else None,
            name=name,
            aliases=aliases,
            category=category,
            oxide_analysis={e.oxide: e.weight_pct for e in oxide_entries},
            loi=loi,
            cost_per_unit=self.cost_spin.value() if self.cost_enabled.isChecked() else None,
            cost_unit=self.cost_unit_edit.text().strip() or "lb",
            # usage_count isn't shown/editable in this form -- carry the
            # existing value forward on an edit so saving doesn't reset
            # a material's "most-used first" ranking back to zero.
            usage_count=self._existing_material.usage_count if self._existing_material else 0,
            source_notes=self.source_notes_edit.toPlainText().strip(),
            verified=(
                self.verified_checkbox.isChecked()
                if self.verified_checkbox is not None
                else False  # always False for a brand new manual entry, per Phase 3 spec
            ),
        )

        try:
            if self._existing_material:
                update_material(self._cache.conn, material)
                saved_id = material.id
            else:
                saved_id = add_material(self._cache.conn, material)
        except (ValueError, sqlite3.Error) as exc:
            # Same handling as every other write path: a message box, with the
            # dialog and everything typed into it left open. The inline label
            # above stays for the form's own validation messages.
            report_write_failure(self, "Couldn't save material", exc)
            return

        self._cache.refresh()
        self.created_material = self._cache.by_id(saved_id)
        self.accept()

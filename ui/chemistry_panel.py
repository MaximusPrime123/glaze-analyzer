"""
Chemistry output panel (Phase 3 spec item 4; restructured post-Phase-5):
shows Phase 2's UMF table for whatever's currently in the recipe editor,
with Si:Al ratio / COE / cone estimate / Stull chart / durability
triangle / boron chart and the estimate warnings pulled out into a
second, nested row of tabs ("Summary", "Boron Chart", "Warnings") above
it. They used to sit inline on the same page as the UMF table, which
left the UMF table -- the most information-dense part -- competing for
space with two big text blocks below it. Splitting them out gives the
UMF table the room, while Summary/Boron Chart/Warnings are still one
click away, not lost. The Summary tab plots the Stull chart and
durability triangle as actual charts (ui/stull_chart_widget.py, ui/
durability_triangle_widget.py); the Boron Chart tab plots the current
recipe's B2O3 UMF against Katz/Ceramic Materials Workshop's target line
(ui/boron_chart_widget.py) -- each chart keeps its numeric summary as a
caption underneath.

Every number here is exactly what core.chemistry produces -- this
module does not add its own chemistry logic, only display formatting
(via ui/chemistry_formatting.py), plotting, and layout.

Also takes an optional `conn` (added alongside clay body tracking):
the Summary tab's "Compare to clay body" picker needs to query the
clay_bodies table directly (core.chemistry.compatibility does the
actual crazing/shivering comparison, this panel only wires it to a
combo box + a color-coded label). `conn=None` still works -- the picker
just stays empty -- so existing callers/tests that construct a
ChemistryPanel without a database aren't required to change.
"""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QComboBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QFormLayout,
    QTabWidget,
)

from core.models import Material, clay_body_coe_in_app_unit, list_clay_bodies
from core.chemistry import (
    compute_umf,
    estimate_coe,
    recommend_cone,
    stull_chart_position,
    durability_triangle_position,
    boron_chart_position,
    check_glaze_body_compatibility,
)
from ui.table_cells import compact_table, tooltip_cells
from ui.recipe_editor_logic import (
    analysis_total_warning,
    missing_analysis_warning,
    off_total_materials_from_items,
    unanalysed_materials_from_items,
)
from ui.materials_cache import MaterialsCache
from ui.missing_analysis_bar import MissingAnalysisBar
from ui.chemistry_formatting import (
    NO_MATERIALS_MESSAGE,
    UMF_UNDEFINED_MESSAGE,
    format_umf_rows,
    format_si_al_ratio,
    format_coe_summary,
    format_cone_summary,
    format_stull_summary,
    format_triangle_summary,
    format_boron_summary,
    format_compatibility_summary,
    collect_all_warnings,
)
from ui.stull_chart_widget import StullChartWidget, stull_legend_html
from ui.durability_triangle_widget import DurabilityTriangleWidget
from ui.boron_chart_widget import BoronChartWidget
from ui.limits_dialog import LimitsDialog
from ui.settings import AppSettings
from core.chemistry.limits import (
    evaluate_limits,
    ensure_builtin_limit_sets,
    list_limit_sets,
    summarize_checks,
)

NO_WARNINGS_MESSAGE = "No warnings for this recipe."
LIMIT_SETTING_KEY = "limits/selected_set_id"


class ChemistryPanel(QWidget):
    chemistryChanged = Signal()

    def __init__(self, conn=None, parent: Optional[QWidget] = None, settings=None, cache=None):
        super().__init__(parent)
        self._conn = conn
        self._cache = cache if cache is not None else (MaterialsCache(conn, self) if conn is not None else None)
        if self._cache is not None:
            self._cache.changed.connect(self._on_materials_cache_changed)
        self._current_items: list[tuple[Material, float]] = []
        self._current_coe = None  # COEResult, set in update_from_items -- needed to recompute compatibility on demand
        self._current_compat = None  # CompatibilityResult, kept in sync by _update_compatibility()
        self._current_umf = None  # UMFResult, kept so the limits row can re-check on a set change
        self._current_stull = None  # StullPosition for the chart views
        self._current_triangle = None  # TrianglePosition for the chart views
        self._limit_sets = []
        self._settings = settings

        self.placeholder_label = QLabel(NO_MATERIALS_MESSAGE, self)
        self.placeholder_label.setStyleSheet("color: #666; font-style: italic;")
        self.missing_analysis_label = QLabel(self)
        self.missing_analysis_label.setAccessibleName("Missing oxide analysis warning")
        self.missing_analysis_label.setWordWrap(True)
        self.missing_analysis_label.setStyleSheet("color: #b35900;")
        self.missing_analysis_label.setVisible(False)
        self.missing_analysis_bar = MissingAnalysisBar(self._cache, self)
        self.missing_analysis_bar.materialEdited.connect(self._on_material_edited)
        self.total_warning_label = QLabel(self)
        self.total_warning_label.setAccessibleName("Oxide total warning")
        self.total_warning_label.setWordWrap(True)
        self.total_warning_label.setStyleSheet("color: #b35900;")
        self.total_warning_label.setVisible(False)

        # -- second row of tabs: Summary | Warnings --------------------------------
        self.detail_tabs = QTabWidget(self)

        summary_tab = QWidget(self)
        self.si_al_label = QLabel(self)
        self.coe_label = QLabel(self)
        self.cone_label = QLabel(self)
        self.cone_label.setWordWrap(True)
        self.clay_body_combo = QComboBox(self)
        self.clay_body_combo.setAccessibleName("Compare to clay body")
        self.clay_body_combo.currentIndexChanged.connect(self._on_clay_body_changed)
        self.compatibility_label = QLabel(self)
        self.compatibility_label.setWordWrap(True)
        summary_form = QFormLayout()
        summary_form.addRow("Si:Al ratio", self.si_al_label)
        summary_form.addRow("COE (estimate)", self.coe_label)
        summary_form.addRow("Cone (estimate)", self.cone_label)
        summary_form.addRow("Compare to clay body", self.clay_body_combo)
        summary_form.addRow("Compatibility", self.compatibility_label)

        # Glaze limits: a saved set of low/high oxide ranges. The combo stays
        # useful with no recipe loaded (the dialog still manages sets); the
        # status line is what says why nothing is being checked.
        self.limits_combo = QComboBox(self)
        self.limits_combo.setAccessibleName("Glaze limit set")
        self.limits_combo.setAccessibleDescription(
            "A named set of low/high oxide ranges to check this recipe against."
        )
        self.limits_combo.currentIndexChanged.connect(self._on_limit_set_changed)
        self.limits_button = QPushButton("Limits\u2026", self)
        self.limits_button.setAccessibleName("Manage glaze limit sets")
        self.limits_button.clicked.connect(self._open_limits_dialog)
        limits_row = QWidget(self)
        limits_layout = QHBoxLayout(limits_row)
        limits_layout.setContentsMargins(0, 0, 0, 0)
        limits_layout.addWidget(self.limits_combo, 1)
        limits_layout.addWidget(self.limits_button)
        self.limits_status = QLabel(self)
        self.limits_status.setWordWrap(True)
        self.limits_status.setStyleSheet("color: #666;")
        summary_form.addRow("Glaze limits", limits_row)
        summary_form.addRow("Limit check", self.limits_status)

        self.stull_chart = StullChartWidget(self)
        self.stull_chart.setAccessibleName("Stull chart")
        self.stull_legend = QLabel(self)
        self.stull_legend.setTextFormat(Qt.TextFormat.RichText)
        self.stull_legend.setWordWrap(True)
        self.stull_legend.setText(stull_legend_html())
        self.stull_legend.setStyleSheet("font-size: 11px; color: #444;")
        self.stull_caption = QLabel(self)
        self.stull_caption.setWordWrap(True)
        self.stull_caption.setStyleSheet("color: #666;")

        self.triangle_chart = DurabilityTriangleWidget(self)
        self.triangle_chart.setAccessibleName("Durability triangle chart")
        self.triangle_caption = QLabel(self)
        self.triangle_caption.setWordWrap(True)

        summary_layout = QVBoxLayout(summary_tab)
        summary_layout.addLayout(summary_form)
        summary_layout.addWidget(QLabel("<b>Stull chart</b>", self))
        summary_layout.addWidget(self.stull_chart)
        summary_layout.addWidget(self.stull_legend)
        summary_layout.addWidget(self.stull_caption)
        summary_layout.addWidget(QLabel("<b>Durability triangle</b>", self))
        summary_layout.addWidget(self.triangle_chart)
        summary_layout.addWidget(self.triangle_caption)

        boron_tab = QWidget(self)
        boron_intro = QLabel(
            "Rule of thumb (Matthew Katz / Ceramic Materials Workshop): "
            "roughly 0.1 UMF B2O3 per 50°C below a natural cone 10 melt. "
            "The background color shades by distance from that target "
            "line, not CMW's own fired-test-tile data (which this app "
            "doesn't have) -- an illustration of the same idea, not a "
            "reproduction. Single-source estimate -- see the Warnings tab "
            "for the full caveat.",
            self,
        )
        boron_intro.setWordWrap(True)
        boron_intro.setStyleSheet("color: #666; font-size: 11px;")
        self.boron_chart = BoronChartWidget(self)
        self.boron_chart.setAccessibleName("Boron chart")
        self.boron_caption = QLabel(self)
        self.boron_caption.setWordWrap(True)
        self.boron_caption.setStyleSheet("color: #666;")
        boron_layout = QVBoxLayout(boron_tab)
        boron_layout.addWidget(QLabel("<b>UMF Boron Addition</b>", self))
        boron_layout.addWidget(boron_intro)
        boron_layout.addWidget(self.boron_chart)
        boron_layout.addWidget(self.boron_caption)
        boron_layout.addStretch(1)

        warnings_tab = QWidget(self)
        self.warnings_text = QTextEdit(self)
        self.warnings_text.setAccessibleName("Estimate warnings")
        self.warnings_text.setReadOnly(True)
        self.warnings_text.setStyleSheet("color: #8a5a00;")
        warnings_layout = QVBoxLayout(warnings_tab)
        warnings_layout.addWidget(self.warnings_text)

        self.detail_tabs.addTab(summary_tab, "Summary")
        self.detail_tabs.addTab(boron_tab, "Boron Chart")
        self.detail_tabs.addTab(warnings_tab, "Warnings")

        # -- UMF table -- the main content, now with the room the tabs above used to take
        self.umf_table = QTableWidget(0, 3, self)
        self.umf_table.setAccessibleName("UMF oxide table")
        self.umf_table.setHorizontalHeaderLabels(["Group", "Oxide", "UMF"])
        # Group and oxide names share the width; the UMF number fits its text.
        compact_table(self.umf_table, fit_columns=(2,), stretch_columns=(0, 1))
        self.umf_table.verticalHeader().setVisible(False)

        layout = QVBoxLayout(self)
        layout.addWidget(self.placeholder_label)
        layout.addWidget(self.missing_analysis_label)
        layout.addWidget(self.missing_analysis_bar)
        layout.addWidget(self.total_warning_label)
        layout.addWidget(self.detail_tabs)
        layout.addWidget(QLabel("<b>UMF (flux-normalized to 1.0)</b>", self))
        layout.addWidget(self.umf_table, stretch=1)

        self.refresh_clay_bodies()
        self._load_limit_sets()
        self._set_empty_state(NO_MATERIALS_MESSAGE)

    # -- state for other views ---------------------------------------------

    @property
    def current_coe(self):
        """COEResult for the loaded recipe, or None when nothing is computed.

        Exposed so the Firing History tab can explain a recorded defect using
        the same numbers this panel shows, instead of recomputing them.
        """
        return self._current_coe

    @property
    def current_compatibility(self):
        """CompatibilityResult for the loaded recipe and picked body, or None."""
        return self._current_compat

    @property
    def current_stull(self):
        """StullPosition for the loaded recipe, or None when no UMF is available."""
        return self._current_stull

    @property
    def current_triangle(self):
        """TrianglePosition for the loaded recipe, or None when no UMF is available."""
        return self._current_triangle

    # -- clay body compatibility -----------------------------------------------

    def refresh_clay_bodies(self) -> None:
        """Reloads the clay-body picker from the database, keeping the
        current selection if that body still exists. Called once at
        construction and again whenever the Clay Bodies tab changes
        (main_window.py wires that up) -- this panel has no cache of its
        own, clay bodies are a short, rarely-changing list."""
        previous_id = self.clay_body_combo.currentData()
        self.clay_body_combo.blockSignals(True)
        self.clay_body_combo.clear()
        self.clay_body_combo.addItem("(none selected)", None)
        if self._conn is not None:
            for cb in list_clay_bodies(self._conn):
                body_coe = clay_body_coe_in_app_unit(cb)
                self.clay_body_combo.addItem(
                    f"{cb.name} ({body_coe:g})" if body_coe is not None else f"{cb.name} (COE unknown)",
                    cb.id,
                )
        restore_index = self.clay_body_combo.findData(previous_id)
        self.clay_body_combo.setCurrentIndex(restore_index if restore_index >= 0 else 0)
        self.clay_body_combo.blockSignals(False)
        self._update_compatibility()

    def _on_clay_body_changed(self) -> None:
        self._update_compatibility()

    def _update_compatibility(self) -> None:
        body_id = self.clay_body_combo.currentData()
        body_coe = None
        if body_id is not None and self._conn is not None:
            body = next((cb for cb in list_clay_bodies(self._conn) if cb.id == body_id), None)
            body_coe = clay_body_coe_in_app_unit(body) if body else None
        if self._current_coe is None:
            self._current_compat = None
            self.compatibility_label.setText("—")
            self.compatibility_label.setStyleSheet("color: #666;")
            return
        result = check_glaze_body_compatibility(self._current_coe.coe_x10_7_per_c, body_coe)
        self._current_compat = result
        self.compatibility_label.setText(format_compatibility_summary(result))
        if result.risk_zone == "high":
            self.compatibility_label.setStyleSheet("color: #c62828; font-weight: bold;")
        elif result.risk_zone == "moderate":
            self.compatibility_label.setStyleSheet("color: #b35900; font-weight: bold;")
        elif result.risk_zone == "low":
            self.compatibility_label.setStyleSheet("color: #2e7d32;")
        else:
            self.compatibility_label.setStyleSheet("color: #666;")

    # -- glaze limits ----------------------------------------------------------

    def _app_settings(self) -> AppSettings:
        if self._settings is None:
            self._settings = AppSettings()
        return self._settings

    def _load_limit_sets(self) -> None:
        """Reload the combo, keeping the saved choice when it still exists."""
        previous = self.limits_combo.currentData()
        self.limits_combo.blockSignals(True)
        self.limits_combo.clear()
        self._limit_sets = []
        if self._conn is not None:
            try:
                ensure_builtin_limit_sets(self._conn)
                self._limit_sets = list_limit_sets(self._conn)
            except Exception:
                # A read-only or older database must not make the chemistry
                # panel unusable; the limits row just stays empty.
                self._limit_sets = []
        if self._limit_sets:
            self.limits_combo.addItem("(no limit set)", None)
            for limit_set in self._limit_sets:
                self.limits_combo.addItem(limit_set.display_label, limit_set.id)
            wanted = previous
            if wanted is None:
                try:
                    wanted = int(self._app_settings().settings.value(LIMIT_SETTING_KEY, 0))
                except (TypeError, ValueError):
                    wanted = 0
            index = self.limits_combo.findData(wanted)
            if index < 0 and self._limit_sets:
                # First run: default to the first built-in (or the first set).
                index = 1
            self.limits_combo.setCurrentIndex(max(index, 0))
        else:
            self.limits_combo.addItem("(no limit sets)", None)
        self.limits_combo.setEnabled(bool(self._limit_sets))
        self.limits_combo.blockSignals(False)
        self._update_limits()

    def refresh_limits(self) -> None:
        """Reload the saved sets (after the limits dialog changed them)."""
        self._load_limit_sets()

    def _on_limit_set_changed(self) -> None:
        if self.limits_combo.currentData() is not None:
            try:
                self._app_settings().settings.setValue(
                    LIMIT_SETTING_KEY, int(self.limits_combo.currentData())
                )
            except (TypeError, ValueError):
                pass
        self._update_limits()

    def _update_limits(self) -> None:
        if not hasattr(self, "limits_status"):
            return
        if self._current_umf is None:
            self.limits_status.setText("\u2014")
            self.limits_status.setStyleSheet("color: #666;")
            self.stull_chart.clear_limit_box()
            return
        set_id = self.limits_combo.currentData()
        limit_set = next((item for item in self._limit_sets if item.id == set_id), None)
        if limit_set is None:
            self.limits_status.setText("No limit set selected.")
            self.limits_status.setStyleSheet("color: #666;")
            self.stull_chart.clear_limit_box()
            return
        checks = evaluate_limits(limit_set.ranges, self._current_umf)
        self.limits_status.setText(summarize_checks(checks))
        if any(check.status in ("low", "high") for check in checks):
            self.limits_status.setStyleSheet("color: #b35900; font-weight: bold;")
        elif checks and all(check.status == "in" for check in checks):
            self.limits_status.setStyleSheet("color: #2e7d32;")
        else:
            self.limits_status.setStyleSheet("color: #666;")
        sio2 = limit_set.ranges.get("SiO2")
        al2o3 = limit_set.ranges.get("Al2O3")
        if sio2 is not None and al2o3 is not None:
            self.stull_chart.set_limit_box(
                (sio2.min, sio2.max), (al2o3.min, al2o3.max)
            )
        else:
            self.stull_chart.clear_limit_box()

    def _open_limits_dialog(self) -> None:
        if self._conn is None:
            return
        dialog = LimitsDialog(
            self._conn,
            umf=self._current_umf,
            recipe_label="Current recipe",
            parent=self,
        )
        dialog.exec()
        self._load_limit_sets()

    def _set_empty_state(self, message: str) -> None:
        self.placeholder_label.setText(message)
        self.placeholder_label.setVisible(True)
        self.umf_table.setRowCount(0)
        self.umf_table.setVisible(False)
        self.detail_tabs.setVisible(False)
        self.si_al_label.setText("—")
        self.coe_label.setText("—")
        self.cone_label.setText("—")
        self.stull_caption.setText("—")
        self.triangle_caption.setText("—")
        self.boron_caption.setText("—")
        self._current_coe = None
        self._current_umf = None
        self._current_stull = None
        self._current_triangle = None
        self._update_compatibility()
        self._update_limits()
        self.stull_chart.set_position(None)
        self.triangle_chart.set_position(None)
        self.boron_chart.set_position(None)
        self.warnings_text.setPlainText("")
        self._show_missing_analysis([])
        self._show_total_warning([])
        self.chemistryChanged.emit()

    def _show_missing_analysis(self, materials: list[Material]) -> None:
        names = [m.name for m in materials]
        if names:
            self.missing_analysis_label.setText(missing_analysis_warning(names))
        self.missing_analysis_label.setVisible(bool(names))
        self.missing_analysis_bar.set_materials(materials)

    def _show_total_warning(self, entries: list[tuple[Material, float]]) -> None:
        if entries:
            self.total_warning_label.setText(analysis_total_warning(entries))
        self.total_warning_label.setVisible(bool(entries))

    def _on_material_edited(self) -> None:
        """An analysis was saved from this panel; recompute the page."""
        self._refresh_current_items(force=True)

    def _on_materials_cache_changed(self) -> None:
        """The library changed elsewhere; refresh only when an analysis did."""
        self._refresh_current_items(force=False)

    def _refresh_current_items(self, force: bool) -> None:
        if not self._current_items or self._cache is None:
            return
        by_id = self._cache.as_dict()
        changed = force
        items: list[tuple[Material, float]] = []
        for material, amount in self._current_items:
            fresh = by_id.get(material.id, material)
            if (
                fresh.name != material.name
                or fresh.oxide_analysis != material.oxide_analysis
                or fresh.loi != material.loi
            ):
                changed = True
            items.append((fresh, amount))
        if changed:
            self.update_from_items(items)

    def update_from_items(self, items: list[tuple[Material, float]]) -> None:
        self._current_items = list(items)
        if not items:
            self._set_empty_state(NO_MATERIALS_MESSAGE)
            return

        missing_materials = unanalysed_materials_from_items(items)
        missing = [m.name for m in missing_materials]
        self._show_missing_analysis(missing_materials)
        missing_note = missing_analysis_warning(missing) if missing else ""
        off_total = off_total_materials_from_items(items)
        self._show_total_warning(off_total)
        total_note = analysis_total_warning(off_total) if off_total else ""

        umf = compute_umf(items)
        if not umf.flux and not umf.r2o3 and not umf.ro2:
            self._set_empty_state(UMF_UNDEFINED_MESSAGE)
            self._show_missing_analysis(missing_materials)
            self._show_total_warning(off_total)
            notes = (
                ([missing_note] if missing_note else [])
                + ([total_note] if total_note else [])
                + list(umf.warnings)
            )
            self.warnings_text.setPlainText(
                "\n".join(f"• {w}" for w in notes) or NO_WARNINGS_MESSAGE
            )
            # Still worth showing if there's a warning explaining *why*
            # UMF came back undefined, even though the Summary tab
            # itself has nothing but placeholders in this state.
            self.detail_tabs.setVisible(
                bool(umf.warnings) or bool(missing) or bool(off_total)
            )
            return

        self.placeholder_label.setVisible(False)
        self.umf_table.setVisible(True)
        self.detail_tabs.setVisible(True)

        self._current_umf = umf
        self._update_limits()

        rows = format_umf_rows(umf)
        self.umf_table.setRowCount(len(rows))
        for i, (group, oxide, value) in enumerate(rows):
            self.umf_table.setItem(i, 0, QTableWidgetItem(group))
            self.umf_table.setItem(i, 1, QTableWidgetItem(oxide))
            self.umf_table.setItem(i, 2, QTableWidgetItem(value))
        self.umf_table.resizeRowsToContents()
        tooltip_cells(self.umf_table)

        coe = estimate_coe(umf)
        cone = recommend_cone(umf)
        stull = stull_chart_position(umf, target_cone=cone.closest_cone)
        tri = durability_triangle_position(umf)
        boron = boron_chart_position(umf, cone)

        self.si_al_label.setText(format_si_al_ratio(umf))
        self.coe_label.setText(format_coe_summary(coe))
        self.cone_label.setText(format_cone_summary(cone))

        self._current_coe = coe
        self._update_compatibility()

        self._current_stull = stull
        self._current_triangle = tri
        self.stull_chart.set_position(stull)
        self.stull_caption.setText(format_stull_summary(stull))

        self.triangle_chart.set_position(tri)
        triangle_text = format_triangle_summary(tri)
        if tri.risk_zone in ("moderate", "high"):
            self.triangle_caption.setStyleSheet("color: #c62828; font-weight: bold;")
        else:
            self.triangle_caption.setStyleSheet("color: #666;")
        self.triangle_caption.setText(triangle_text)

        self.boron_chart.set_position(boron)
        self.boron_caption.setText(format_boron_summary(boron))

        all_warnings = collect_all_warnings(umf, coe, cone, stull, tri, boron, self._current_compat)
        if total_note:
            all_warnings.insert(0, total_note)
        if missing_note:
            all_warnings.insert(0, missing_note)
        # Durability oxide flags (lead, barium, etc.) aren't in `warnings`
        # (they're structured data on tri.oxide_flags) -- surface them
        # here too since they're exactly the kind of thing that shouldn't
        # be easy to miss.
        for flag in tri.oxide_flags:
            all_warnings.append(f"[{flag.risk_level.upper()}] {flag.oxide}: {flag.note}")
        self.warnings_text.setPlainText(
            "\n\n".join(f"• {w}" for w in all_warnings) or NO_WARNINGS_MESSAGE
        )
        self.chemistryChanged.emit()

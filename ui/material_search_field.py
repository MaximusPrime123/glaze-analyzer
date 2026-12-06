"""
Searchable material field (Phase 3 spec item 2/3):
  - Focusing an empty field shows every material, most-used first.
  - Typing filters that dropdown live, matching name OR alias --
    substring match anywhere in the string, not just a prefix (so
    typing "oxide" finds every material with "oxide" anywhere in its
    name or an alias).
  - Clicking a result fills the field and bumps that material's
    usage_count (drives future "most-used first" ordering).
  - Typing text that doesn't match anything known shows a
    "Material not found in database" flag with an "Add new material"
    action.

Built on QCompleter, not a hand-rolled popup. An earlier version used a
hand-rolled QLineEdit + owned Qt::Popup QListWidget specifically to get
"match on name OR any alias, but only ever display the name" -- but
across three separate fix attempts, that popup's window-activation
handshake with line_edit kept corrupting real keyboard typing on actual
Windows in ways this project's sandbox couldn't reproduce to verify
against (each fix addressed a real, confirmed mechanism, and each still
left the underlying bug reported as unresolved). Rather than keep
guessing at increasingly obscure focus-timing patches, this now uses
QCompleter -- Qt's own purpose-built, cross-platform-tested widget for
exactly this interaction, used throughout Qt itself, which does not
have this problem because its popup <-> line-edit focus handling is not
something this project has to get right from scratch.

The original "name vs. alias" concern is solved by feeding the
completer's model BOTH each material's name and every alias as
independently matchable/pickable strings (e.g. both "Custer Feldspar"
and "Custer Spar" appear and either can be typed/clicked), each mapped
back to its Material via `_display_to_material_id`. Picking either one
always normalizes the field to the material's canonical name (see
select_material()) -- consistent with the rest of the app, which only
ever stores/displays the canonical name, never an alias.
"""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import Qt, Signal, QEvent, QStringListModel
from PySide6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QLineEdit,
    QLabel,
    QPushButton,
    QCompleter,
)

from core.models import Material
from ui.search_logic import find_exact_match
from ui.materials_cache import MaterialsCache


class MaterialSearchField(QWidget):
    # Fired only when the resolved material actually changes (id
    # differs from whatever this field last resolved to) -- fires on
    # both a dropdown pick and on committing exact-typed text (focus
    # out / Enter), which is when usage_count is bumped.
    materialResolved = Signal(int)
    # Fired when the field is cleared back to empty.
    materialCleared = Signal()
    # Fired whenever the current text is non-empty but unresolved
    # (drives the "not found" flag); empty string means resolved/empty.
    unknownTextChanged = Signal(str)
    # User clicked "Add new material" -- carries the typed text as a
    # suggested starting name for the add-material dialog.
    addMaterialRequested = Signal(str)

    def __init__(self, cache: MaterialsCache, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._cache = cache
        self._resolved_id: Optional[int] = None  # always in sync with the current text's match, if any
        self._last_committed_id: Optional[int] = None  # id already usage-bumped/emitted for the current text
        self._display_to_material_id: dict[str, int] = {}  # every matchable string (name + aliases) -> material id

        self.line_edit = QLineEdit(self)
        self.line_edit.setPlaceholderText("Search materials…")
        self.line_edit.installEventFilter(self)  # only to trigger the empty-field "browse everything" popup

        self.status_label = QLabel(self)
        self.status_label.setVisible(False)

        self.add_button = QPushButton("Add new material…", self)
        self.add_button.setVisible(False)
        self.add_button.clicked.connect(self._on_add_clicked)

        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self.line_edit)

        status_row = QHBoxLayout()
        status_row.setContentsMargins(0, 0, 0, 0)
        status_row.addWidget(self.status_label)
        status_row.addWidget(self.add_button)
        status_row.addStretch(1)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)
        layout.addLayout(row)
        layout.addLayout(status_row)

        self._completer_model = QStringListModel(self)
        self.completer = QCompleter(self._completer_model, self)
        self.completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        # MatchContains, not the default MatchStartsWith -- "type oxide,
        # get every oxide" was explicitly requested, not just names that
        # happen to start with "oxide".
        self.completer.setFilterMode(Qt.MatchFlag.MatchContains)
        self.completer.setCompletionMode(QCompleter.CompletionMode.PopupCompletion)
        # Preserve the model's own order (usage_count desc, name asc --
        # see _rebuild_completer_model) instead of QCompleter re-sorting
        # matches itself.
        self.completer.setModelSorting(QCompleter.ModelSorting.UnsortedModel)
        self.completer.activated.connect(self._on_completer_activated)
        self.line_edit.setCompleter(self.completer)
        # See eventFilter's docstring below (POPUP_Y_GAP handling) --
        # this is how the popup's own repositioning gets corrected to
        # leave a gap above it.
        self.completer.popup().installEventFilter(self)

        self.line_edit.textEdited.connect(self._on_text_edited)
        self.line_edit.editingFinished.connect(self._on_editing_finished)

        self._cache.changed.connect(self._on_cache_changed)
        self._rebuild_completer_model()

    # -- public API ------------------------------------------------------

    def set_material(self, material: Optional[Material]) -> None:
        """Programmatically set the field (e.g. loading a saved recipe).
        Does NOT bump usage_count and does NOT emit materialResolved --
        that signal is reserved for interactive selection, so re-opening
        a saved recipe doesn't inflate usage counters just from viewing
        it. Also pre-marks it as "already committed" so simply clicking
        into and back out of the field afterward (which fires Qt's
        editingFinished even with no actual edits) doesn't retroactively
        bump usage either."""
        self._last_committed_id = material.id if material else None
        self.line_edit.setText(material.name if material else "")
        self._refresh_status(self.line_edit.text())

    def current_material_id(self) -> Optional[int]:
        return self._resolved_id

    def current_text(self) -> str:
        return self.line_edit.text()

    def refresh_status(self) -> None:
        """Re-check whether the current text now resolves to a known
        material -- e.g. call this on every open field after a new
        material was added elsewhere, in case its text now matches."""
        self._refresh_status(self.line_edit.text())

    # -- internal ----------------------------------------------------------

    def _rebuild_completer_model(self) -> None:
        """Every material's name plus every alias, each independently
        matchable and pickable, in the cache's existing usage-sorted
        order. A name/alias that collides with one already added (rare)
        keeps whichever material claimed it first -- same effective
        behavior as find_exact_match() scanning in list order."""
        display_to_id: dict[str, int] = {}
        strings: list[str] = []
        for m in self._cache.materials:
            for candidate in [m.name, *m.aliases]:
                candidate = candidate.strip()
                if candidate and candidate not in display_to_id:
                    display_to_id[candidate] = m.id
                    strings.append(candidate)
        self._display_to_material_id = display_to_id
        self._completer_model.setStringList(strings)

    def _on_cache_changed(self) -> None:
        self._rebuild_completer_model()
        # A newly-added material might now resolve text that previously
        # didn't match anything -- re-check.
        self._refresh_status(self.line_edit.text())

    # Small gap left between line_edit's bottom edge and the completer
    # popup below it. Purely cosmetic breathing room, not tied to any
    # font metric.
    POPUP_Y_GAP = 4

    def _reposition_popup_below_line_edit(self) -> None:
        popup = self.completer.popup()
        target = self.line_edit.mapToGlobal(self.line_edit.rect().bottomLeft())
        target.setY(target.y() + self.POPUP_Y_GAP)
        # Guard against infinite recursion: this runs from a Move/Resize
        # eventFilter on the popup itself, and .move() below fires
        # another Move event -- only act when the position is actually
        # wrong, so the second call is a no-op and the recursion stops
        # there instead of looping forever.
        if popup.pos() != target:
            popup.move(target)

    def eventFilter(self, obj, event) -> bool:  # noqa: N802 (Qt override naming)
        if obj is self.completer.popup() and event.type() == QEvent.Type.Show and self._resolved_id is not None:
            # QCompleter's own popup show is deferred -- it can land a
            # keystroke after the text already resolves -- so hiding from
            # _on_text_edited alone gets overwritten. Cancelling it here, as
            # it opens and before it is mapped, is what actually keeps the
            # just-typed name from appearing under the field a second time.
            # Any later keystroke that leaves the text unresolved goes
            # through _on_text_edited's complete() path and opens normally.
            self.completer.popup().hide()
            return True
        if obj is self.completer.popup() and event.type() in (QEvent.Type.Move, QEvent.Type.Resize):
            # Calling complete() with a shifted anchor rect was tried
            # first and didn't stick: QCompleter repositions/resizes its
            # popup *again*, asynchronously, after that call returns
            # (confirmed directly -- the popup's position right after
            # complete() differed from its position once everything
            # settled), to fit the popup to its actual row count. That
            # follow-up adjustment fires real Move/Resize events on the
            # popup itself, which is what this reacts to -- correcting
            # the position back to the gapped target as the *last* word
            # regardless of how many times or when Qt's own internal
            # logic repositions it first.
            self._reposition_popup_below_line_edit()
        # QCompleter only auto-shows its popup in response to text
        # changing -- focusing an empty field with the mouse doesn't
        # trigger it on its own, so "browse everything" needs an
        # explicit nudge here.
        if obj is self.line_edit and event.type() == QEvent.Type.FocusIn and not self.line_edit.text().strip():
            self.completer.complete()
        return super().eventFilter(obj, event)

    def _on_text_edited(self, text: str) -> None:
        # Any keystroke invalidates whatever was previously committed
        # for this field -- editingFinished (below) will re-commit if
        # the new text turns out to be an exact match again.
        self._last_committed_id = None
        self._refresh_status(text)
        # QCompleter pops its list open on every keystroke, and once the
        # text is already a complete material name that list is just the
        # field's own text drawn again directly underneath it -- which
        # reads as the material appearing twice. So it stays closed from
        # the moment the text resolves; QCompleter re-opens it by itself
        # on any later keystroke that leaves the text unresolved.
        if self._resolved_id is not None:
            self.completer.popup().hide()

    def _on_editing_finished(self) -> None:
        # Commit if the current text is now an exact match (typed in
        # full rather than picked from the dropdown).
        text = self.line_edit.text()
        match = find_exact_match(self._cache.materials, text)
        if match is not None:
            self._commit(match, bump_usage=True)

    def _on_completer_activated(self, text: str) -> None:
        material_id = self._display_to_material_id.get(text)
        if material_id is None:
            return
        material = self._cache.by_id(material_id)
        if material is None:
            return
        self.select_material(material)

    def select_material(self, material: Material) -> None:
        """Programmatically select a material exactly as if the user had
        picked it from the dropdown -- fills the text, commits it, and
        bumps usage_count. Used both by the completer's activated signal
        and by external callers (e.g. after creating a brand new
        material via the "Add new material" dialog, so it's immediately
        applied to the row that triggered it)."""
        self.line_edit.setText(material.name)
        self._commit(material, bump_usage=True)

    def _commit(self, material: Material, bump_usage: bool) -> None:
        """Mark `material` as the field's deliberately-selected value.
        Bumps usage_count and emits materialResolved exactly once per
        distinct selection -- guarded against re-firing on a no-op
        focus-out (see _last_committed_id's docs above)."""
        self._refresh_status(material.name)  # updates self._resolved_id too
        changed = material.id != self._last_committed_id
        if changed:
            self._last_committed_id = material.id
            if bump_usage:
                from core.models import increment_usage

                increment_usage(self._cache.conn, material.id)
                self._cache.refresh()  # picks up the new usage_count/order
            self.materialResolved.emit(material.id)

    def _refresh_status(self, text: str) -> None:
        """Updates the visible status (checkmark/warning) AND
        self._resolved_id to match the current text. Does NOT touch
        usage_count or _last_committed_id -- that's _commit()'s job,
        called only from deliberate selection actions (a dropdown pick
        or finishing typing an exact match), not from every keystroke."""
        text = text.strip()
        if not text:
            self._resolved_id = None
            self.status_label.setVisible(False)
            self.add_button.setVisible(False)
            self.materialCleared.emit()
            self.unknownTextChanged.emit("")
            return

        match = find_exact_match(self._cache.materials, text)
        if match is not None:
            self._resolved_id = match.id
            if text.casefold() == match.name.casefold():
                # The field already reads exactly this name -- echoing it on a
                # second line right underneath showed the same material twice.
                # Nothing to confirm here, so the row stays one line tall.
                self.status_label.setVisible(False)
            else:
                # An alias (or different capitalisation) was typed: say which
                # material it actually resolved to, which is new information.
                self.status_label.setText("✓ " + match.name)
                self.status_label.setStyleSheet("color: #2e7d32;")
                self.status_label.setVisible(True)
            self.add_button.setVisible(False)
            self.unknownTextChanged.emit("")
        else:
            self._resolved_id = None
            self.status_label.setText("⚠ Material not found in database")
            self.status_label.setStyleSheet("color: #b35900;")
            self.status_label.setVisible(True)
            self.add_button.setVisible(True)
            self.unknownTextChanged.emit(text)

    def _on_add_clicked(self) -> None:
        self.addMaterialRequested.emit(self.line_edit.text().strip())

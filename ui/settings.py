"""
Persisted preferences and session state.

Before this, every launch started cold: window size, the selected tab, the
recipe you were working on, the default amount unit, and the backup retention
were hardcoded or reset. This module is the single place those values live, so
the preferences dialog, the main window and the startup/close paths all agree
on key names, defaults and validation.

`AppSettings` wraps a `QSettings` rather than touching the global one, which
is what lets tests run against a throwaway `.ini` file instead of the user's
real registry entry. Production code calls `AppSettings()` with no argument
and gets the app's own scope.

Values are validated on the way IN and on the way OUT. A hand-edited or
corrupted settings file can hold anything; a backup retention of 0 (which
would delete the copy just made) or an unknown unit must not reach callers
just because it was written once.

Defaults that mirror a core constant are imported from it, so changing
`BACKUP_KEEP` cannot leave the preferences dialog showing a stale default.
"""

from __future__ import annotations

import math
from typing import Optional

from PySide6.QtCore import QByteArray, QSettings

from core.backup import BACKUP_KEEP, BACKUP_STALE_DAYS
from core.specific_gravity import DEFAULT_DRY_MATERIAL_SG, DEFAULT_TARGET_SG

# Matches the QApplication names set in main.py; QSettings needs an
# organization to have a stable scope on Windows and macOS.
ORGANIZATION = "Glaze Analyzer"
APPLICATION = "Ceramic Glaze Analyzer"

# The default draft debounce in ui/recipe_editor.py (DRAFT_DEBOUNCE_MS = 2000).
# Duplicated as a number rather than imported so this module stays free of the
# editor's heavy widget imports; the two are asserted equal in the suite.
DEFAULT_DRAFT_AUTOSAVE_SECONDS = 2

AMOUNT_UNITS: tuple[str, ...] = ("percent", "grams")

# Every key this module owns, so reset() can clear exactly our scope and
# nothing else that might share the settings file.
KEY_GEOMETRY = "window/geometry"
KEY_WINDOW_STATE = "window/state"
KEY_LAST_RECIPE = "session/last_recipe_id"
KEY_LAST_TAB = "session/last_tab"
KEY_REMEMBER_LAST_RECIPE = "session/remember_last_recipe"
KEY_COMPARISON_RECIPES = "session/comparison_recipe_ids"
KEY_COMPARISON_CLAY_BODIES = "session/comparison_clay_body_ids"
KEY_DEFAULT_UNIT = "editor/default_amount_unit"
KEY_BACKUP_KEEP = "backup/keep"
KEY_BACKUP_STALE_DAYS = "backup/stale_days"
KEY_DRAFT_AUTOSAVE = "editor/draft_autosave_seconds"
KEY_BUCKET_TARGET_SG = "buckets/target_sg"
KEY_BUCKET_DRY_MATERIAL_SG = "buckets/dry_material_sg"

OWNED_KEYS: tuple[str, ...] = (
    KEY_GEOMETRY,
    KEY_WINDOW_STATE,
    KEY_LAST_RECIPE,
    KEY_LAST_TAB,
    KEY_REMEMBER_LAST_RECIPE,
    KEY_COMPARISON_RECIPES,
    KEY_COMPARISON_CLAY_BODIES,
    KEY_DEFAULT_UNIT,
    KEY_BACKUP_KEEP,
    KEY_BACKUP_STALE_DAYS,
    KEY_DRAFT_AUTOSAVE,
    KEY_BUCKET_TARGET_SG,
    KEY_BUCKET_DRY_MATERIAL_SG,
)

# Bounds are generous but real: a retention of 0 would delete the copy that
# was just taken, and a 10-year staleness window would never remind anyone.
MIN_BACKUP_KEEP = 1
MAX_BACKUP_KEEP = 50
MIN_STALE_DAYS = 1
MAX_STALE_DAYS = 365
MIN_DRAFT_SECONDS = 1
MAX_DRAFT_SECONDS = 60
# The Compare Recipes page shows three entries side by side at most.
MAX_COMPARISON_IDS = 3
# The bucket window's top-up spin boxes use these same bounds.
MIN_TARGET_SG = 1.01
MAX_TARGET_SG = 3.0
MIN_DRY_MATERIAL_SG = 1.5
MAX_DRY_MATERIAL_SG = 4.0


def _clamped_int(value, default: int, low: int, high: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return max(low, min(high, number))


def _clamped_float(value, default: float, low: float, high: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(number):
        return default
    return max(low, min(high, number))


def _parse_id_list(value, limit: int = MAX_COMPARISON_IDS) -> list[int]:
    """Read saved ids, keeping positive whole numbers only.

    The saved string is comma-separated. A hand-edited file can hold words,
    negative numbers or repeats, so those are dropped. The list keeps its
    order and stops at the Compare Recipes page's limit.
    """
    if value is None:
        return []
    if isinstance(value, str):
        parts = value.split(",")
    elif isinstance(value, (list, tuple)):
        parts = value
    else:
        return []
    ids: list[int] = []
    for part in parts:
        try:
            number = int(str(part).strip())
        except (TypeError, ValueError):
            continue
        if number <= 0 or number in ids:
            continue
        ids.append(number)
        if len(ids) >= limit:
            break
    return ids


def _as_bytes(value) -> Optional[bytes]:
    """Normalize whatever QSettings hands back into bytes (or None).

    The registry backend, the ini backend and a fresh default all produce
    slightly different Python-side types for the same stored QByteArray; the
    rest of the module should not have to care.
    """
    if value is None or value == "":
        return None
    if isinstance(value, QByteArray):
        data = bytes(value)
    elif isinstance(value, (bytes, bytearray)):
        data = bytes(value)
    else:
        return None
    return data or None


class AppSettings:
    """Typed access to the app's settings, over an injectable QSettings."""

    def __init__(self, settings: Optional[QSettings] = None):
        self._settings = settings if settings is not None else QSettings(ORGANIZATION, APPLICATION)

    # -- raw plumbing --------------------------------------------------------
    @property
    def settings(self) -> QSettings:
        return self._settings

    def sync(self) -> None:
        self._settings.sync()

    def reset(self) -> None:
        """Drop every value this module owns, restoring all defaults."""
        for key in OWNED_KEYS:
            self._settings.remove(key)
        self._settings.sync()

    # -- window geometry -----------------------------------------------------
    def geometry(self) -> Optional[bytes]:
        return _as_bytes(self._settings.value(KEY_GEOMETRY))

    def set_geometry(self, data) -> None:
        payload = _as_bytes(data)
        if payload is None:
            self._settings.remove(KEY_GEOMETRY)
        else:
            self._settings.setValue(KEY_GEOMETRY, QByteArray(payload))

    def window_state(self) -> Optional[bytes]:
        return _as_bytes(self._settings.value(KEY_WINDOW_STATE))

    def set_window_state(self, data) -> None:
        payload = _as_bytes(data)
        if payload is None:
            self._settings.remove(KEY_WINDOW_STATE)
        else:
            self._settings.setValue(KEY_WINDOW_STATE, QByteArray(payload))

    # -- last session --------------------------------------------------------
    def last_recipe_id(self) -> Optional[int]:
        """The recipe open when the app closed, or None (0/blank = none)."""
        raw = self._settings.value(KEY_LAST_RECIPE, 0)
        try:
            value = int(raw)
        except (TypeError, ValueError):
            return None
        return value if value > 0 else None

    def set_last_recipe_id(self, recipe_id: Optional[int]) -> None:
        if recipe_id is None or int(recipe_id) <= 0:
            self._settings.remove(KEY_LAST_RECIPE)
        else:
            self._settings.setValue(KEY_LAST_RECIPE, int(recipe_id))

    def last_tab(self) -> int:
        return _clamped_int(self._settings.value(KEY_LAST_TAB, 0), 0, 0, 99)

    def set_last_tab(self, index: int) -> None:
        self._settings.setValue(KEY_LAST_TAB, max(0, int(index)))

    def remember_last_recipe(self) -> bool:
        raw = self._settings.value(KEY_REMEMBER_LAST_RECIPE, True)
        if isinstance(raw, str):
            return raw.strip().lower() not in ("false", "0", "no", "")
        return bool(raw)

    def set_remember_last_recipe(self, remember: bool) -> None:
        self._settings.setValue(KEY_REMEMBER_LAST_RECIPE, bool(remember))

    # -- compare recipes ticks -----------------------------------------------
    def _write_ids(self, key: str, ids) -> None:
        cleaned = _parse_id_list(ids)
        if cleaned:
            self._settings.setValue(key, ",".join(str(item) for item in cleaned))
        else:
            self._settings.remove(key)

    def comparison_recipe_ids(self) -> list[int]:
        """The recipes ticked on the Compare Recipes page, in saved order."""
        return _parse_id_list(self._settings.value(KEY_COMPARISON_RECIPES))

    def set_comparison_recipe_ids(self, ids) -> None:
        self._write_ids(KEY_COMPARISON_RECIPES, ids)

    def comparison_clay_body_ids(self) -> list[int]:
        """The clay bodies ticked on the Compare Recipes page, in saved order."""
        return _parse_id_list(self._settings.value(KEY_COMPARISON_CLAY_BODIES))

    def set_comparison_clay_body_ids(self, ids) -> None:
        self._write_ids(KEY_COMPARISON_CLAY_BODIES, ids)

    # -- editor defaults -----------------------------------------------------
    def default_amount_unit(self) -> str:
        raw = str(self._settings.value(KEY_DEFAULT_UNIT, "percent")).strip().lower()
        return raw if raw in AMOUNT_UNITS else "percent"

    def set_default_amount_unit(self, unit: str) -> None:
        clean = str(unit).strip().lower()
        self._settings.setValue(
            KEY_DEFAULT_UNIT, clean if clean in AMOUNT_UNITS else "percent"
        )

    def recent_default_units(self) -> list[str]:
        """The units the preferences dialog offers, current value first."""
        current = self.default_amount_unit()
        return [current] + [unit for unit in AMOUNT_UNITS if unit != current]

    def draft_autosave_seconds(self) -> int:
        return _clamped_int(
            self._settings.value(KEY_DRAFT_AUTOSAVE, DEFAULT_DRAFT_AUTOSAVE_SECONDS),
            DEFAULT_DRAFT_AUTOSAVE_SECONDS,
            MIN_DRAFT_SECONDS,
            MAX_DRAFT_SECONDS,
        )

    def set_draft_autosave_seconds(self, seconds: int) -> None:
        self._settings.setValue(
            KEY_DRAFT_AUTOSAVE,
            _clamped_int(seconds, DEFAULT_DRAFT_AUTOSAVE_SECONDS, MIN_DRAFT_SECONDS, MAX_DRAFT_SECONDS),
        )

    def draft_autosave_ms(self) -> int:
        return self.draft_autosave_seconds() * 1000

    # -- bucket top-up values ------------------------------------------------
    def bucket_target_sg(self) -> float:
        """The target SG last saved in the bucket window."""
        return _clamped_float(
            self._settings.value(KEY_BUCKET_TARGET_SG, DEFAULT_TARGET_SG),
            DEFAULT_TARGET_SG,
            MIN_TARGET_SG,
            MAX_TARGET_SG,
        )

    def set_bucket_target_sg(self, target_sg: float) -> None:
        self._settings.setValue(
            KEY_BUCKET_TARGET_SG,
            _clamped_float(target_sg, DEFAULT_TARGET_SG, MIN_TARGET_SG, MAX_TARGET_SG),
        )

    def bucket_dry_material_sg(self) -> float:
        """The dry-material SG last saved in the bucket window."""
        return _clamped_float(
            self._settings.value(KEY_BUCKET_DRY_MATERIAL_SG, DEFAULT_DRY_MATERIAL_SG),
            DEFAULT_DRY_MATERIAL_SG,
            MIN_DRY_MATERIAL_SG,
            MAX_DRY_MATERIAL_SG,
        )

    def set_bucket_dry_material_sg(self, dry_material_sg: float) -> None:
        self._settings.setValue(
            KEY_BUCKET_DRY_MATERIAL_SG,
            _clamped_float(
                dry_material_sg,
                DEFAULT_DRY_MATERIAL_SG,
                MIN_DRY_MATERIAL_SG,
                MAX_DRY_MATERIAL_SG,
            ),
        )

    # -- backups -------------------------------------------------------------
    def backup_keep(self) -> int:
        return _clamped_int(
            self._settings.value(KEY_BACKUP_KEEP, BACKUP_KEEP),
            BACKUP_KEEP,
            MIN_BACKUP_KEEP,
            MAX_BACKUP_KEEP,
        )

    def set_backup_keep(self, count: int) -> None:
        self._settings.setValue(
            KEY_BACKUP_KEEP,
            _clamped_int(count, BACKUP_KEEP, MIN_BACKUP_KEEP, MAX_BACKUP_KEEP),
        )

    def backup_stale_days(self) -> int:
        return _clamped_int(
            self._settings.value(KEY_BACKUP_STALE_DAYS, BACKUP_STALE_DAYS),
            BACKUP_STALE_DAYS,
            MIN_STALE_DAYS,
            MAX_STALE_DAYS,
        )

    def set_backup_stale_days(self, days: int) -> None:
        self._settings.setValue(
            KEY_BACKUP_STALE_DAYS,
            _clamped_int(days, BACKUP_STALE_DAYS, MIN_STALE_DAYS, MAX_STALE_DAYS),
        )


def save_window(window, settings: Optional[AppSettings] = None) -> None:
    """Store a window's geometry and, when it has one, its dock/toolbar state.

    `saveState` only exists on QMainWindow (and dock widgets), so a plain
    widget still round-trips its geometry instead of raising.
    """
    settings = settings or AppSettings()
    settings.set_geometry(window.saveGeometry())
    save_state = getattr(window, "saveState", None)
    if callable(save_state):
        settings.set_window_state(save_state())
    settings.sync()


def restore_window(window, settings: Optional[AppSettings] = None) -> bool:
    """Apply saved geometry, returning False when there is nothing to apply.

    A no-op (rather than a resize to a default) when the app has never been
    closed cleanly: the window's own construction-time size is a better guess
    than anything this module could invent.
    """
    settings = settings or AppSettings()
    restored = False
    geometry = settings.geometry()
    if geometry:
        restored = bool(window.restoreGeometry(QByteArray(geometry)))
    state = settings.window_state()
    restore_state = getattr(window, "restoreState", None)
    if state and callable(restore_state):
        restore_state(QByteArray(state))
    return restored

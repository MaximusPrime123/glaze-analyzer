"""
Persisted settings: defaults, validation, round trips, window geometry and the
preferences dialog.

Why this suite exists: nothing persisted before this -- window size, tab,
last recipe and defaults reset every launch, and the backup retention was a
constant. The values now live in QSettings, which is also easy to corrupt by
hand, so the clamping is part of the contract rather than defensive noise.
Every test uses its own `.ini` file through the injected QSettings; the user's
real registry entry is never read or written.
"""

from __future__ import annotations

import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QWidget

from core.backup import BACKUP_KEEP, BACKUP_STALE_DAYS
from core.specific_gravity import DEFAULT_DRY_MATERIAL_SG, DEFAULT_TARGET_SG
from ui.preferences_dialog import PreferencesDialog
from ui.recipe_editor import DRAFT_DEBOUNCE_MS
from ui.settings import (
    DEFAULT_DRAFT_AUTOSAVE_SECONDS,
    AppSettings,
    restore_window,
    save_window,
)

failures: list[str] = []
passed: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> bool:
    if condition:
        passed.append(name)
        print(f"[PASS] {name}")
        return True
    failures.append(name)
    print(f"[FAIL] {name}" + (f" -- {detail}" if detail else ""))
    return False


app = QApplication.instance() or QApplication([])
tmp = tempfile.mkdtemp(prefix="glaze_settings_")
try:
    settings_path = Path(tmp) / "prefs.ini"
    other_path = Path(tmp) / "other.ini"

    def fresh_settings() -> QSettings:
        return QSettings(str(settings_path), QSettings.Format.IniFormat)

    print("== defaults come from the modules that own them ==")
    settings = AppSettings(fresh_settings())
    check(
        "backup keep defaults to the core constant",
        settings.backup_keep() == BACKUP_KEEP,
        f"{settings.backup_keep()} vs {BACKUP_KEEP}",
    )
    check(
        "stale days defaults to the core constant",
        settings.backup_stale_days() == BACKUP_STALE_DAYS,
        f"{settings.backup_stale_days()} vs {BACKUP_STALE_DAYS}",
    )
    check(
        "draft autosave defaults to the editor's debounce",
        settings.draft_autosave_seconds() * 1000 == DRAFT_DEBOUNCE_MS,
        f"{settings.draft_autosave_seconds() * 1000} vs {DRAFT_DEBOUNCE_MS}",
    )
    check("the default amount unit is percent", settings.default_amount_unit() == "percent", settings.default_amount_unit())
    check("reopening the last recipe is on by default", settings.remember_last_recipe() is True, "")
    check("there is no last recipe yet", settings.last_recipe_id() is None, str(settings.last_recipe_id()))
    check("the first tab is the default tab", settings.last_tab() == 0, str(settings.last_tab()))
    check("there is no saved geometry yet", settings.geometry() is None, str(settings.geometry()))
    check("no compare recipes are remembered yet", settings.comparison_recipe_ids() == [], str(settings.comparison_recipe_ids()))
    check("no compare clay bodies are remembered yet", settings.comparison_clay_body_ids() == [], str(settings.comparison_clay_body_ids()))
    check(
        "the bucket top-up SG values default to the top-up model",
        settings.bucket_target_sg() == DEFAULT_TARGET_SG
        and settings.bucket_dry_material_sg() == DEFAULT_DRY_MATERIAL_SG,
        f"{settings.bucket_target_sg()}, {settings.bucket_dry_material_sg()}",
    )

    print("== values round-trip through the settings file ==")
    settings.set_last_recipe_id(42)
    settings.set_last_tab(3)
    settings.set_default_amount_unit("grams")
    settings.set_backup_keep(9)
    settings.set_backup_stale_days(14)
    settings.set_draft_autosave_seconds(5)
    settings.set_remember_last_recipe(False)
    settings.set_bucket_target_sg(1.50)
    settings.set_bucket_dry_material_sg(2.0)
    settings.set_comparison_recipe_ids([42, 7, 3])
    settings.set_comparison_clay_body_ids([9, 4])
    settings.sync()

    reopened = AppSettings(fresh_settings())
    check("the last recipe survives a reopen", reopened.last_recipe_id() == 42, str(reopened.last_recipe_id()))
    check("the tab survives a reopen", reopened.last_tab() == 3, str(reopened.last_tab()))
    check("the unit survives a reopen", reopened.default_amount_unit() == "grams", reopened.default_amount_unit())
    check("backup retention survives a reopen", reopened.backup_keep() == 9, str(reopened.backup_keep()))
    check("staleness survives a reopen", reopened.backup_stale_days() == 14, str(reopened.backup_stale_days()))
    check("the autosave interval survives a reopen", reopened.draft_autosave_seconds() == 5, str(reopened.draft_autosave_seconds()))
    check("the remember toggle survives a reopen", reopened.remember_last_recipe() is False, "")
    check(
        "the bucket top-up SG values survive a reopen",
        reopened.bucket_target_sg() == 1.5 and reopened.bucket_dry_material_sg() == 2.0,
        f"{reopened.bucket_target_sg()}, {reopened.bucket_dry_material_sg()}",
    )
    check("the ticked compare recipes survive a reopen", reopened.comparison_recipe_ids() == [42, 7, 3], str(reopened.comparison_recipe_ids()))
    check("the ticked compare clay bodies survive a reopen", reopened.comparison_clay_body_ids() == [9, 4], str(reopened.comparison_clay_body_ids()))
    check(
        "the current unit is offered first",
        reopened.recent_default_units()[0] == "grams" and set(reopened.recent_default_units()) == {"percent", "grams"},
        str(reopened.recent_default_units()),
    )

    print("== nonsense in the file is clamped, not obeyed ==")
    reopened.settings.setValue("backup/keep", 0)
    check("zero retention becomes the minimum, never zero", reopened.backup_keep() == 1, str(reopened.backup_keep()))
    reopened.settings.setValue("backup/keep", 9999)
    check("an absurd retention is capped", reopened.backup_keep() == 50, str(reopened.backup_keep()))
    reopened.settings.setValue("backup/keep", "not a number")
    check("a non-number falls back to the default", reopened.backup_keep() == BACKUP_KEEP, str(reopened.backup_keep()))
    reopened.settings.setValue("backup/stale_days", -4)
    check("negative staleness becomes the minimum", reopened.backup_stale_days() == 1, str(reopened.backup_stale_days()))
    reopened.settings.setValue("editor/default_amount_unit", "ounces")
    check("an unknown unit falls back to percent", reopened.default_amount_unit() == "percent", reopened.default_amount_unit())
    reopened.settings.setValue("editor/draft_autosave_seconds", 0)
    check("a zero autosave interval is refused", reopened.draft_autosave_seconds() == 1, str(reopened.draft_autosave_seconds()))
    reopened.settings.setValue("editor/draft_autosave_seconds", 100000)
    check("an absurd autosave interval is capped", reopened.draft_autosave_seconds() == 60, str(reopened.draft_autosave_seconds()))
    reopened.settings.setValue("session/last_recipe_id", "abc")
    check("a garbled last-recipe id reads as none", reopened.last_recipe_id() is None, str(reopened.last_recipe_id()))
    reopened.settings.setValue("session/last_recipe_id", -3)
    check("a negative recipe id reads as none", reopened.last_recipe_id() is None, str(reopened.last_recipe_id()))
    reopened.settings.setValue("session/last_tab", -2)
    check("a negative tab index reads as the first tab", reopened.last_tab() == 0, str(reopened.last_tab()))
    reopened.settings.setValue("buckets/target_sg", 9)
    check("an unreachable bucket target SG is capped", reopened.bucket_target_sg() == 3.0, str(reopened.bucket_target_sg()))
    reopened.settings.setValue("buckets/target_sg", "not a number")
    check(
        "a non-number bucket target SG falls back to the default",
        reopened.bucket_target_sg() == DEFAULT_TARGET_SG,
        str(reopened.bucket_target_sg()),
    )
    reopened.settings.setValue("buckets/target_sg", "nan")
    check(
        "a NaN bucket target SG falls back to the default",
        reopened.bucket_target_sg() == DEFAULT_TARGET_SG,
        str(reopened.bucket_target_sg()),
    )
    reopened.settings.setValue("buckets/dry_material_sg", 0)
    check(
        "a tiny dry-material SG is raised to the minimum",
        reopened.bucket_dry_material_sg() == 1.5,
        str(reopened.bucket_dry_material_sg()),
    )
    reopened.settings.setValue("buckets/dry_material_sg", 99)
    check(
        "an absurd dry-material SG is capped",
        reopened.bucket_dry_material_sg() == 4.0,
        str(reopened.bucket_dry_material_sg()),
    )
    reopened.settings.setValue("session/remember_last_recipe", "false")
    check("a string 'false' reads as off", reopened.remember_last_recipe() is False, "")
    reopened.settings.setValue("session/remember_last_recipe", "true")
    check("a string 'true' reads as on", reopened.remember_last_recipe() is True, "")
    reopened.settings.setValue("session/comparison_recipe_ids", "abc, 5, -2, 5, 7, 9, 11")
    check(
        "a garbled compare list keeps only three good ids",
        reopened.comparison_recipe_ids() == [5, 7, 9],
        str(reopened.comparison_recipe_ids()),
    )
    reopened.settings.setValue("session/comparison_clay_body_ids", "4, bad, 0, 4")
    check(
        "a garbled clay body list keeps only its good id",
        reopened.comparison_clay_body_ids() == [4],
        str(reopened.comparison_clay_body_ids()),
    )
    reopened.set_comparison_recipe_ids([4, -1, "x", 4, 5, 6, 7])
    check(
        "the compare setter drops bad ids, repeats and extras",
        reopened.comparison_recipe_ids() == [4, 5, 6],
        str(reopened.comparison_recipe_ids()),
    )
    reopened.set_default_amount_unit("kg")
    check("a setter refuses an unknown unit too", reopened.default_amount_unit() == "percent", reopened.default_amount_unit())

    print("== window geometry is saved and restored ==")
    window = QWidget()
    window.resize(640, 480)
    save_window(window, reopened)
    check(
        "saving a window stores geometry",
        reopened.geometry() is not None,
        str(reopened.geometry()),
    )
    restored_window = QWidget()
    restored_window.resize(200, 200)
    applied = restore_window(restored_window, reopened)
    check("restoring reports that it applied something", applied is True, "")
    check(
        "the restored window has the saved size",
        (restored_window.width(), restored_window.height()) == (640, 480),
        f"{restored_window.width()}x{restored_window.height()}",
    )
    blank = AppSettings(QSettings(str(Path(tmp) / "blank.ini"), QSettings.Format.IniFormat))
    untouched = QWidget()
    untouched.resize(321, 123)
    check("restoring with no saved geometry is a no-op", restore_window(untouched, blank) is False, "")
    check(
        "an unsaved window keeps its own size",
        (untouched.width(), untouched.height()) == (321, 123),
        f"{untouched.width()}x{untouched.height()}",
    )

    print("== reset restores every default ==")
    reopened.reset()
    check("reset clears the last recipe", reopened.last_recipe_id() is None, "")
    check("reset restores the unit", reopened.default_amount_unit() == "percent", reopened.default_amount_unit())
    check("reset restores retention", reopened.backup_keep() == BACKUP_KEEP, str(reopened.backup_keep()))
    check("reset restores staleness", reopened.backup_stale_days() == BACKUP_STALE_DAYS, str(reopened.backup_stale_days()))
    check("reset restores the autosave interval", reopened.draft_autosave_seconds() == DEFAULT_DRAFT_AUTOSAVE_SECONDS, "")
    check("reset restores the remember toggle", reopened.remember_last_recipe() is True, "")
    check(
        "reset restores the bucket top-up SG values",
        reopened.bucket_target_sg() == DEFAULT_TARGET_SG
        and reopened.bucket_dry_material_sg() == DEFAULT_DRY_MATERIAL_SG,
        f"{reopened.bucket_target_sg()}, {reopened.bucket_dry_material_sg()}",
    )
    check("reset clears the compare recipes", reopened.comparison_recipe_ids() == [], str(reopened.comparison_recipe_ids()))
    check("reset clears the compare clay bodies", reopened.comparison_clay_body_ids() == [], str(reopened.comparison_clay_body_ids()))
    check("reset drops the geometry", reopened.geometry() is None, "")

    print("== the preferences dialog edits and saves ==")
    dialog = PreferencesDialog(reopened)
    saved_count = {"n": 0}
    dialog.saved.connect(lambda: saved_count.__setitem__("n", saved_count["n"] + 1))
    check("the dialog shows the current unit", dialog.unit_combo.currentData() == "percent", str(dialog.unit_combo.currentData()))
    dialog.unit_combo.setCurrentIndex(dialog.unit_combo.findData("grams"))
    dialog.backup_keep_spin.setValue(12)
    dialog.stale_days_spin.setValue(21)
    dialog.autosave_spin.setValue(7)
    dialog.remember_check.setChecked(False)
    dialog.accept()
    check("accepting emits saved once", saved_count["n"] == 1, str(saved_count["n"]))
    check("the dialog saved the unit", reopened.default_amount_unit() == "grams", reopened.default_amount_unit())
    check("the dialog saved retention", reopened.backup_keep() == 12, str(reopened.backup_keep()))
    check("the dialog saved staleness", reopened.backup_stale_days() == 21, str(reopened.backup_stale_days()))
    check("the dialog saved the autosave interval", reopened.draft_autosave_seconds() == 7, str(reopened.draft_autosave_seconds()))
    check("the dialog saved the remember toggle", reopened.remember_last_recipe() is False, "")

    reopened_again = PreferencesDialog(reopened)
    check(
        "reopening the dialog shows what was saved",
        reopened_again.backup_keep_spin.value() == 12
        and reopened_again.unit_combo.currentData() == "grams"
        and reopened_again.remember_check.isChecked() is False,
        f"{reopened_again.backup_keep_spin.value()}, {reopened_again.unit_combo.currentData()}",
    )
    reopened_again._restore_defaults()
    check("Restore defaults puts the widgets back", reopened_again.backup_keep_spin.value() == BACKUP_KEEP, str(reopened_again.backup_keep_spin.value()))
    check("Restore defaults restores the unit widget", reopened_again.unit_combo.currentData() == "percent", "")
    reopened_again.reject()
    check("cancelling does not write", reopened.backup_keep() == 12, str(reopened.backup_keep()))

    print("== the suite wrote only its own settings file ==")
    other = QSettings(str(other_path), QSettings.Format.IniFormat)
    check("no values leaked into another settings file", other.allKeys() == [], str(other.allKeys()))
finally:
    shutil.rmtree(tmp, ignore_errors=True)

total = len(passed) + len(failures)
print(f"\n{len(passed)} passed, {len(failures)} failed")
if failures:
    print("FAILURES:")
    for name in failures:
        print(f"  - {name}")
sys.exit(1 if failures else 0)

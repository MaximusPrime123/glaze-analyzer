"""
Backup verification: a copy is checked against its manifest, and a restore can
be rehearsed into a scratch folder before anything live is touched.

Why this suite exists: backups are the only protection the studio records
have, and nothing ever opened one. A truncated copy, a lost photo folder or
the wrong file all looked like a backup until it was too late.
"""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtWidgets import QApplication

from core.backup import (
    create_backup,
    export_backup,
    file_sha256,
    list_backups,
    manifest_for_backup,
    photo_folder_for_backup,
    restore_backup,
)
from core.backup_verify import restore_preview, verify_backup
from core.database import init_db, schema_version
from core.models import (
    Material,
    Recipe,
    add_material,
    get_material_by_name,
    list_materials,
    save_recipe,
)
from core.seed import seed_materials
from ui.backup_verify_dialog import BackupVerifyDialog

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


def _copy_backup(source: Path, destination_dir: Path) -> Path:
    """Copy a backup (.db, .files, manifest) somewhere else to tamper with it."""
    destination_dir.mkdir(parents=True, exist_ok=True)
    target = destination_dir / source.name
    shutil.copy2(source, target)
    if photo_folder_for_backup(source).is_dir():
        shutil.copytree(photo_folder_for_backup(source), photo_folder_for_backup(target))
    if manifest_for_backup(source).is_file():
        shutil.copy2(manifest_for_backup(source), manifest_for_backup(target))
    return target


def _count(conn: sqlite3.Connection, table: str) -> int:
    return int(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])


workdir = Path(tempfile.mkdtemp(prefix="glaze_backup_verify_"))
data_dir = workdir / "data"
data_dir.mkdir()
db_path = data_dir / "glaze_analyzer.db"
conn = init_db(db_path)
seed_materials(conn)

photo_dir = data_dir / "recipe_files" / "1"
photo_dir.mkdir(parents=True)
photo_file = photo_dir / "tile.jpg"
photo_file.write_bytes(b"\xff\xd8\xff\xe0fake jpeg bytes for hashing")

material = [m for m in list_materials(conn) if m.oxide_analysis][0]
recipe_id = save_recipe(
    conn,
    Recipe(
        id=None,
        name="Verified glaze",
        target_cone="6",
        notes="",
        amount_unit="percent",
        batch_weight=1000.0,
        batch_weight_unit="g",
        tags="",
    ),
    [(material.id, 100.0, "percent", False)],
)
conn.execute(
    "INSERT INTO firing_tests (recipe_id, date_fired, defects, photo_paths) VALUES (?, '2026-11-01', '[]', ?)",
    (recipe_id, json.dumps(["recipe_files/1/tile.jpg", "recipe_files/1/ghost.jpg"])),
)
conn.commit()

print("== a new backup states what it holds ==")
first = create_backup(conn, db_path, keep=8)
check("the backup exists", first.is_file(), str(first))
manifest_path = manifest_for_backup(first)
check("a manifest is written beside it", manifest_path.is_file(), str(manifest_path))
manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
check(
    "the manifest records the schema version",
    manifest.get("schema_version") == schema_version(conn),
    f"{manifest.get('schema_version')} vs {schema_version(conn)}",
)
check(
    "the manifest records the database hash",
    manifest["database"]["sha256"] == file_sha256(first),
    str(manifest["database"]),
)
check(
    "the manifest lists the photo with its own hash",
    "1/tile.jpg" in (manifest.get("photos", {}).get("files") or {}),
    str(list((manifest.get("photos") or {}).get("files") or {})),
)

print("== verification reports what it checked ==")
report = verify_backup(first)
check("a complete copy verifies", report.ok, str(report.problems))
check("the manifest is seen", report.manifest_present, "")
check("the schema version is read", report.schema_version == schema_version(conn), str(report.schema_version))
check("the database hash is checked", any("SHA-256" in line for line in report.checks), str(report.checks))
check("the photo is counted", report.photo_count == 1, str(report.photo_count))
check(
    "a photo the database references but the copy lacks is a warning, not a failure",
    report.ok and any("references are not in this backup" in w for w in report.warnings),
    str(report.warnings),
)

print("== the off-machine copy carries its manifest too ==")
exported = export_backup(conn, workdir / "exported" / "library.db")
check("the exported copy has a manifest", manifest_for_backup(exported).is_file(), "")
exported_report = verify_backup(exported)
check("the exported copy verifies", exported_report.ok, str(exported_report.problems))
check(
    "the exported copy carries the photo",
    (photo_folder_for_backup(exported) / "1" / "tile.jpg").is_file(),
    "",
)

print("== the preview restores into a scratch folder only ==")
live_hash_before = file_sha256(db_path)
live_photo_before = photo_file.read_bytes()
preview_dir = workdir / "previews"
preview_db, preview_report = restore_preview(first, preview_dir)
check("the preview is written under the chosen folder", preview_dir in preview_db.parents, str(preview_db))
check("the preview verifies", preview_report.ok, str(preview_report.problems))
check("the preview carries the photo", (photo_folder_for_backup(preview_db) / "1" / "tile.jpg").is_file(), "")
check("the live database was not touched", file_sha256(db_path) == live_hash_before, "")
check("the live photo was not touched", photo_file.read_bytes() == live_photo_before, "")

print("== a backup without a manifest still verifies, with a caveat ==")
legacy = create_backup(conn, db_path, keep=8)
manifest_for_backup(legacy).unlink()
legacy_report = verify_backup(legacy)
check("the old copy still verifies", legacy_report.ok, str(legacy_report.problems))
check("it is not claimed to have a manifest", not legacy_report.manifest_present, "")
check(
    "the caveat says checksums were unavailable",
    any("No manifest" in line for line in legacy_report.checks)
    and any("predates manifests" in warning for warning in legacy_report.warnings),
    str(legacy_report.checks) + str(legacy_report.warnings),
)
safety = restore_backup(conn, db_path, legacy)
check("an old copy can still be restored", safety.is_file(), str(safety))

print("== tampering and missing photos are caught ==")
missing_dir = workdir / "missing"
missing_copy = _copy_backup(first, missing_dir)
listed = json.loads(manifest_for_backup(missing_copy).read_text(encoding="utf-8"))["photos"]["files"]
for relative in listed:
    (photo_folder_for_backup(missing_copy) / relative).unlink()
missing_report = verify_backup(missing_copy)
check("a missing photo fails verification", not missing_report.ok, str(missing_report.problems))
check(
    "the problem names the missing file",
    any("missing" in problem.lower() for problem in missing_report.problems),
    str(missing_report.problems),
)
before_count = _count(conn, "materials")
try:
    restore_backup(conn, db_path, missing_copy)
    check("restoring a copy with a missing photo is refused", False, "no error")
except ValueError:
    check("restoring a copy with a missing photo is refused", True)
check("a refused restore leaves the library alone", _count(conn, "materials") == before_count, "")

tampered_dir = workdir / "tampered"
tampered = _copy_backup(first, tampered_dir)
tamper_conn = sqlite3.connect(tampered)
tamper_conn.execute(
    "INSERT INTO materials (name, oxide_analysis) VALUES ('Tampered material', '{}')"
)
tamper_conn.commit()
tamper_conn.close()
tampered_report = verify_backup(tampered)
check("a changed database fails verification", not tampered_report.ok, str(tampered_report.problems))
check(
    "the hash mismatch is what is reported",
    any("SHA-256" in problem for problem in tampered_report.problems),
    str(tampered_report.problems),
)
try:
    restore_backup(conn, db_path, tampered)
    check("restoring a changed copy is refused by default", False, "no error")
except ValueError:
    check("restoring a changed copy is refused by default", True)
try:
    restore_preview(tampered, workdir / "bad_preview")
    check("previewing a changed copy raises", False, "no error")
except ValueError:
    check("previewing a changed copy raises", True)

extra = photo_folder_for_backup(first) / "1" / "extra.jpg"
extra.write_bytes(b"not in the manifest")
extra_report = verify_backup(first)
check("an unlisted extra photo does not fail the copy", extra_report.ok, str(extra_report.problems))
check(
    "it is reported as a warning instead",
    any("not listed" in warning for warning in extra_report.warnings),
    str(extra_report.warnings),
)
extra.unlink()

print("== the dialog verifies, rehearses and restores ==")
app = QApplication.instance() or QApplication([])
dialog = BackupVerifyDialog(conn, db_path)
try:
    check("the dialog lists the backups", dialog.backup_list.count() > 0, str(dialog.backup_list.count()))
    target_row = None
    for row in range(dialog.backup_list.count()):
        if dialog.backup_list.item(row).text() == legacy.name:
            target_row = row
            break
    check("the chosen backup is in the list", target_row is not None, legacy.name)
    dialog.backup_list.setCurrentRow(target_row or 0)

    notes: list[tuple[str, str]] = []
    dialog.notify = lambda title, text: notes.append((title, text))
    dialog.notify_error = lambda title, text: notes.append((title, text))
    dialog.verify_selected()
    check("verifying fills the results", dialog.result_list.count() > 0, str(dialog.result_list.count()))
    check("the summary says it is usable", dialog.summary_label.text().startswith("Usable"), dialog.summary_label.text())

    live_before_dialog_preview = file_sha256(db_path)
    preview_choice = workdir / "dialog_preview"
    dialog.ask_directory = lambda parent, caption: str(preview_choice)
    dialog.preview_selected()
    check("the dialog's preview notifies the user", any(title == "Preview ready" for title, _ in notes), str(notes))
    previews = list(preview_choice.iterdir()) if preview_choice.is_dir() else []
    check("the dialog's preview exists on disk", bool(previews), str(preview_choice))
    check(
        "the live library was still not touched by the preview",
        file_sha256(db_path) == live_before_dialog_preview,
        "",
    )

    add_material(
        conn,
        Material(id=None, name="Marker added after the backup", oxide_analysis={"SiO2": 50.0}),
    )
    check("the marker exists before restoring", get_material_by_name(conn, "Marker added after the backup") is not None, "")
    restored: list[str] = []
    dialog.restored.connect(lambda path: restored.append(path))

    # An unsaved-changes guard that refuses must stop the restore before the
    # confirmation question or any database change.
    guard_calls: list[int] = []
    confirm_calls: list[int] = []
    dialog.before_restore = lambda: (guard_calls.append(1), False)[1]
    dialog.confirm = lambda message: (confirm_calls.append(1), True)[1]
    dialog.restore_selected()
    check("the pre-restore guard is asked", len(guard_calls) == 1, str(guard_calls))
    check("a refused guard stops the restore before confirmation", confirm_calls == [], str(confirm_calls))
    check("a refused guard emits no restored signal", restored == [], str(restored))
    check(
        "a refused guard leaves the library alone",
        get_material_by_name(conn, "Marker added after the backup") is not None,
        "",
    )

    dialog.before_restore = lambda: True
    dialog.confirm = lambda message: True
    dialog.restore_selected()
    check("the restore is reported", bool(restored), str(restored))
    check(
        "the marker is gone after restoring",
        get_material_by_name(conn, "Marker added after the backup") is None,
        "",
    )
    check("a safety copy of the replaced database exists", bool(restored) and Path(restored[0]).is_file(), str(restored))
finally:
    dialog.deleteLater()
    app.processEvents()

print("== pruning takes the manifest with it ==")
for _ in range(3):
    create_backup(conn, db_path, keep=1)
remaining = list_backups(db_path)
check("only the newest copy is kept", len(remaining) == 1, str([p.name for p in remaining]))
manifest_files = list((db_path.parent / "backups").glob("*.manifest.json"))
check("only its manifest is kept", len(manifest_files) == 1, str([p.name for p in manifest_files]))

print("== copies made in the same second keep the newest ==")
first_of_pair = create_backup(conn, db_path, keep=5)
second_of_pair = create_backup(conn, db_path, keep=5)
newest = list_backups(db_path)[0]
check(
    "the copy made second is listed first",
    newest == second_of_pair,
    f"newest={newest.name} second={second_of_pair.name} first={first_of_pair.name}",
)
check(
    "and the newest copy is the one with a manifest",
    manifest_for_backup(newest).is_file(),
    str([p.name for p in (db_path.parent / "backups").iterdir()]),
)

print("== forcing past the checksum is possible, and only that ==")
force_copy = _copy_backup(remaining[0], workdir / "force")
force_conn = sqlite3.connect(force_copy)
force_conn.execute(
    "INSERT INTO materials (name, oxide_analysis) VALUES ('Forced material', '{}')"
)
force_conn.commit()
force_conn.close()
restore_backup(conn, db_path, force_copy, force=True)
check(
    "force restores a changed copy when asked",
    get_material_by_name(conn, "Forced material") is not None,
    "",
)

try:
    broken = workdir / "broken.db"
    broken.write_bytes(b"not a sqlite database at all")
    verify_backup(broken)
    check("a non-database is reported", not verify_backup(broken).ok, "")
except Exception as exc:  # noqa: BLE001 - the point is that it does not crash the caller
    check("a non-database is reported without crashing", False, str(exc))

conn.close()
shutil.rmtree(workdir, ignore_errors=True)

total = len(passed) + len(failures)
print(f"\n{len(passed)} passed, {len(failures)} failed")
if failures:
    print("FAILURES:")
    for name in failures:
        print(f"  - {name}")
sys.exit(1 if failures else 0)

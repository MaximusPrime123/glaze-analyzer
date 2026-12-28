"""
Verify a backup before trusting it, and rehearse restoring it somewhere safe.

A backup is the only protection the studio records have, and until now nothing
ever opened one: a copy could be truncated, have lost its photo folder, or
simply be the wrong file, and it still looked like a backup. Every copy now
carries a manifest (see core.backup.write_manifest) with the database's and
each photo's SHA-256, and this module checks a copy against it.

Two deliberate judgements:

- A backup taken before manifests existed is NOT treated as broken. It is
  checked for database integrity and the tables the app needs, and reported as
  "unverified (no manifest)" -- refusing to restore someone's only older
  backup because the format predates the check would be worse than the risk.
- A photo the database references but the copy lacks is a WARNING, not a
  failure. The backup can be a faithful copy of a library that already had a
  missing photo; the app reports those references separately on startup.

Restore itself stays in core.backup; this module only reads.
"""

from __future__ import annotations

import json
import shutil
import sqlite3
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from core.backup import (
    MANIFEST_FORMAT,
    REQUIRED_TABLES,
    file_sha256,
    inspect_backup,
    manifest_for_backup,
    photo_folder_for_backup,
)
from core.recipe_files import RECIPE_FILES_SUBDIR


@dataclass
class BackupVerification:
    path: Path
    manifest_present: bool = False
    checks: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    schema_version: int | None = None
    photo_count: int = 0
    photo_bytes: int = 0

    @property
    def ok(self) -> bool:
        return not self.problems

    def summary(self) -> str:
        if not self.ok:
            return f"{len(self.problems)} problem(s) -- this copy should not be restored."
        if self.warnings:
            return f"Usable, with {len(self.warnings)} warning(s)."
        return "Usable."


def _referenced_photo_paths(conn: sqlite3.Connection) -> list[str]:
    """Photo paths the database points at, as stored (relative to the data dir)."""
    paths: list[str] = []
    try:
        rows = conn.execute("SELECT photo_paths FROM firing_tests").fetchall()
    except sqlite3.DatabaseError:
        rows = []
    for row in rows:
        try:
            entries = json.loads(row["photo_paths"] or "[]")
        except (TypeError, ValueError):
            continue
        if not isinstance(entries, list):
            continue
        for path in entries:
            if isinstance(path, str) and path:
                paths.append(path)
    try:
        hero_rows = conn.execute(
            "SELECT hero_photo FROM recipes WHERE hero_photo != ''"
        ).fetchall()
    except sqlite3.DatabaseError:
        hero_rows = []
    paths.extend(row["hero_photo"] for row in hero_rows if row["hero_photo"])
    try:
        uploaded_rows = conn.execute(
            "SELECT photo_path FROM recipe_photos WHERE photo_path != ''"
        ).fetchall()
    except sqlite3.DatabaseError:
        uploaded_rows = []
    paths.extend(row["photo_path"] for row in uploaded_rows if row["photo_path"])
    return paths


def _backup_relative_photo(path: str) -> str:
    """`recipe_files/1/x.jpg` as it sits inside a backup's `.files` folder: `1/x.jpg`."""
    prefix = RECIPE_FILES_SUBDIR + "/"
    normalized = path.replace("\\", "/")
    if normalized.startswith(prefix):
        return normalized[len(prefix):]
    return normalized


def _actual_photo_files(folder: Path) -> dict[str, int]:
    files: dict[str, int] = {}
    if folder.is_dir():
        for file in folder.rglob("*"):
            if file.is_file():
                files[file.relative_to(folder).as_posix()] = file.stat().st_size
    return files


def verify_backup(path: Path | str) -> BackupVerification:
    """Check a backup copy; never modifies it, never touches the live data."""
    backup = Path(path)
    report = BackupVerification(path=backup)
    if not backup.is_file():
        report.problems.append("The backup file does not exist.")
        return report

    problems = inspect_backup(backup)
    if problems:
        # Stop here: nothing below can be read from a file that is not even a
        # usable database, and reporting its "photos" would be noise.
        report.problems.extend(problems)
        report.checks.append("Database opens: no")
        return report
    report.checks.append("Database opens: yes")
    report.checks.append("PRAGMA integrity_check: ok")

    connected = sqlite3.connect(backup)
    connected.row_factory = sqlite3.Row
    referenced_photos: list[str] = []
    try:
        try:
            report.schema_version = int(
                connected.execute("PRAGMA user_version").fetchone()[0]
            )
            report.checks.append(f"Schema version: {report.schema_version}")
        except sqlite3.DatabaseError:
            report.checks.append("Schema version: unreadable")
        tables = {
            row[0]
            for row in connected.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        missing = REQUIRED_TABLES - tables
        if missing:
            report.problems.append("Missing tables: " + ", ".join(sorted(missing)))
        else:
            report.checks.append("Required tables present")
        referenced_photos = _referenced_photo_paths(connected)
    finally:
        connected.close()

    photos_folder = photo_folder_for_backup(backup)
    actual = _actual_photo_files(photos_folder)
    report.photo_count = len(actual)
    report.photo_bytes = sum(actual.values())

    manifest_path = manifest_for_backup(backup)
    manifest = None
    if manifest_path.is_file():
        try:
            loaded = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            report.problems.append(f"Manifest is unreadable: {exc}")
        else:
            if not isinstance(loaded, dict):
                report.problems.append(
                    "Manifest is unreadable: expected a JSON object."
                )
            else:
                manifest = loaded
                report.manifest_present = True
                report.checks.append(
                    f"Manifest present (format {manifest.get('format', '?')})"
                )
    if manifest is None:
        if not report.problems:
            report.checks.append("No manifest -- checksums and photo inventory unverified")
            report.warnings.append(
                "This backup predates manifests, so its checksums and photo "
                "inventory could not be checked. The database itself was "
                "verified."
            )
    else:
        if manifest.get("format") != MANIFEST_FORMAT:
            report.warnings.append(
                f"Manifest format {manifest.get('format')!r} is not the "
                f"format this app writes ({MANIFEST_FORMAT}); checked what it "
                "does describe."
            )
        database = manifest.get("database")
        if not isinstance(database, dict):
            database = {}
        expected_size = database.get("size")
        expected_hash = database.get("sha256")
        actual_size = backup.stat().st_size
        if expected_size is not None and expected_size != actual_size:
            report.problems.append(
                f"Database size is {actual_size} bytes, manifest says {expected_size}"
            )
        if expected_hash:
            if file_sha256(backup) == expected_hash:
                report.checks.append("Database SHA-256 matches the manifest")
            else:
                report.problems.append(
                    "Database SHA-256 does not match the manifest -- this copy "
                    "has changed since it was written."
                )
        else:
            report.warnings.append("Manifest has no database hash.")

        photos_section = manifest.get("photos")
        listed = photos_section.get("files") if isinstance(photos_section, dict) else {}
        if not isinstance(listed, dict):
            listed = {}
        if listed:
            missing_photos = [
                relative for relative in listed if relative not in actual
            ]
            if missing_photos:
                report.problems.append(
                    "Photos listed in the manifest are missing: "
                    + ", ".join(missing_photos[:5])
                    + (" …" if len(missing_photos) > 5 else "")
                )
            mismatched = [
                relative
                for relative, entry in listed.items()
                if relative in actual
                and isinstance(entry, dict)
                and entry.get("sha256")
                and file_sha256(photos_folder / relative) != entry["sha256"]
            ]
            if mismatched:
                report.problems.append(
                    "Photo contents do not match the manifest: "
                    + ", ".join(mismatched[:5])
                    + (" …" if len(mismatched) > 5 else "")
                )
            if not missing_photos and not mismatched:
                report.checks.append(
                    f"{len(listed)} photo file(s) match the manifest"
                )
        extra = sorted(set(actual) - set(listed))
        if extra:
            report.warnings.append(
                "Photo file(s) not listed in the manifest: "
                + ", ".join(extra[:5])
                + (" …" if len(extra) > 5 else "")
            )

    if referenced_photos:
        absent = [
            path
            for path in referenced_photos
            if _backup_relative_photo(path) not in actual
        ]
        if absent:
            report.warnings.append(
                f"{len(absent)} photo(s) the database references are not in "
                "this backup -- restoring it will leave those references "
                "missing."
            )
        else:
            report.checks.append(
                f"All {len(referenced_photos)} photo(s) the database references are present"
            )
    return report


def restore_preview(path: Path | str, scratch_dir: Path | str) -> tuple[Path, BackupVerification]:
    """Copy a backup into `scratch_dir` and verify the copy there.

    The live database and photo folder are only read. Returns the preview
    database's path and its verification; raises ValueError when the copy does
    not verify, so a caller never gets a \"preview\" that isn't trustworthy.
    """
    source = Path(path)
    scratch_root = Path(scratch_dir)
    scratch_root.mkdir(parents=True, exist_ok=True)
    target_dir = Path(
        tempfile.mkdtemp(prefix=f"preview-{source.stem}-", dir=scratch_root)
    )
    target = target_dir / source.name
    try:
        shutil.copy2(source, target)
        photos = photo_folder_for_backup(source)
        if photos.is_dir():
            shutil.copytree(photos, photo_folder_for_backup(target), dirs_exist_ok=True)
        manifest = manifest_for_backup(source)
        if manifest.is_file():
            shutil.copy2(manifest, manifest_for_backup(target))

        report = verify_backup(target)
        if not report.ok:
            raise ValueError(
                "The preview copy did not verify: " + "; ".join(report.problems)
            )
    except BaseException:
        shutil.rmtree(target_dir, ignore_errors=True)
        raise
    return target, report

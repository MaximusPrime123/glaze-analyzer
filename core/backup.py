"""
Backup, restore and integrity checking for the app's SQLite database.

This is the only protection the user's studio records have: the project is not
a git repository, and everything lives in a single file that the app rewrites
in place.

Copies are taken with sqlite3's online backup API rather than a file copy. The
API produces a consistent snapshot without needing an exclusive lock, and
restore runs it in reverse -- writing the backup's pages INTO the live
connection. That matters twice over: every widget shares that one connection,
so nothing has to be closed or rebuilt, and on Windows the database file can't
be replaced at all while it is open.

A copy is written to a `.part` file first and renamed only once it is
complete, so a crash mid-copy cannot leave a half-written file that later
looks like a real backup.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import sqlite3
from datetime import datetime
from pathlib import Path

from core.recipe_files import RECIPE_FILES_SUBDIR, data_dir

# How many timestamped copies to keep. Small on purpose: these are "undo the
# last mistake" copies, not an archive.
BACKUP_KEEP = 5

# After this many days without a backup, the window says so at startup. The
# copies live in the same folder as the database, so "there is a backup" and
# "the disk died" are not mutually exclusive -- the reminder is about the age
# of the copy, and the separate "copy a backup elsewhere" action is the answer
# to the folder problem.
BACKUP_STALE_DAYS = 7

_PREFIX = "glaze_analyzer-"
_SUFFIX = ".db"

# Beside every copy: sizes and SHA-256 hashes of the database and each photo,
# so a backup can be checked rather than merely hoped to be complete. The
# format number lets a future change say what it is instead of being guessed
# from the keys.
MANIFEST_SUFFIX = ".manifest.json"
MANIFEST_FORMAT = 1

# A usable backup must at least carry the tables the app reads; this is what
# catches "restored the wrong .db from another program".
REQUIRED_TABLES = frozenset({"materials", "recipes", "recipe_items"})


def backup_folder(db_path: Path | str) -> Path:
    """The backups folder that belongs to a database file."""
    db_path = Path(db_path)
    return db_path.parent / "backups"


def list_backups(db_path: Path | str) -> list[Path]:
    """Existing copies, newest first (by creation time)."""
    folder = backup_folder(db_path)
    if not folder.is_dir():
        return []
    # Newest first by creation time. Names cannot be trusted for this: pruning
    # can delete a copy, and a later backup then reuses its counter, so a newly
    # written file can carry a LOWER name than one already there. Sorting by
    # name made pruning keep the older copy and delete the new one's manifest.
    def _created(path: Path) -> tuple[int, str]:
        try:
            return (path.stat().st_mtime_ns, path.name)
        except OSError:
            return (0, path.name)

    return sorted(folder.glob(f"{_PREFIX}*{_SUFFIX}"), key=_created, reverse=True)


def photo_folder_for_backup(backup_path: Path | str) -> Path:
    """Where the firing-test photos that belong to a backup live.

    Beside the `.db`, named after it: `glaze_analyzer-20260820-101010.files/`.
    Keeping photos out of the database file is a deliberate Phase 5 choice, so
    a backup that copied only the `.db` left every photo reference dangling
    after a restore -- the recipes came back, their pictures did not.
    """
    path = Path(backup_path)
    return path.with_name(path.stem + ".files")


def manifest_for_backup(backup_path: Path | str) -> Path:
    """The manifest that belongs to a backup: `<name>.manifest.json`.

    A backup made before manifests existed has none; verification reports
    that honestly instead of failing the copy.
    """
    path = Path(backup_path)
    return path.with_name(path.stem + MANIFEST_SUFFIX)


def file_sha256(path: Path | str) -> str:
    """SHA-256 of a file, read in chunks so a large database isn't slurped."""
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _photo_manifest_entries(folder: Path) -> dict[str, dict]:
    """Every file under `folder`, keyed by path relative to the `.files` root."""
    entries: dict[str, dict] = {}
    if not folder.is_dir():
        return entries
    for file in sorted(folder.rglob("*")):
        if file.is_file():
            entries[file.relative_to(folder).as_posix()] = {
                "size": file.stat().st_size,
                "sha256": file_sha256(file),
            }
    return entries


def write_manifest(backup_path: Path | str, conn: sqlite3.Connection | None = None) -> Path:
    """Write (or rewrite) the manifest describing an existing backup.

    `conn` supplies the schema version; without it the version is read from
    the backup file itself, so the manifest always states what the copy holds
    rather than what the app happens to be running.
    """
    target = Path(backup_path)
    if conn is not None:
        schema_version = int(conn.execute("PRAGMA user_version").fetchone()[0])
    else:
        copy = sqlite3.connect(target)
        try:
            schema_version = int(copy.execute("PRAGMA user_version").fetchone()[0])
        finally:
            copy.close()

    photos = _photo_manifest_entries(photo_folder_for_backup(target))
    manifest = {
        "format": MANIFEST_FORMAT,
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "schema_version": schema_version,
        "database": {
            "name": target.name,
            "size": target.stat().st_size,
            "sha256": file_sha256(target),
        },
        "photos": {
            "count": len(photos),
            "total_size": sum(entry["size"] for entry in photos.values()),
            "files": photos,
        },
    }
    path = manifest_for_backup(target)
    partial = Path(str(path) + ".part")
    try:
        partial.write_text(json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8")
        partial.replace(path)
    except BaseException:
        partial.unlink(missing_ok=True)
        raise
    return path


def _copy_photo_tree(source: Path, target: Path) -> Path:
    """Replace `target` with a copy of `source`, using a `.part` directory.

    Same reasoning as the database snapshot: a crash mid-copy must not leave
    a half-populated folder that looks like a complete photo backup. The
    partial tree is built first, then swapped in.
    """
    partial = Path(str(target) + ".part")
    shutil.rmtree(partial, ignore_errors=True)
    shutil.copytree(source, partial, dirs_exist_ok=True)
    if target.exists():
        shutil.rmtree(target)
    partial.replace(target)
    return target


def _write_snapshot(conn: sqlite3.Connection, target: Path) -> Path:
    """Write a consistent copy of `conn` to `target`, via `.part` then rename.

    Shared by the rotating backups and the off-machine copy, so neither can
    leave a half-written file that later looks like a real backup.
    """
    partial = Path(str(target) + ".part")
    try:
        dest = sqlite3.connect(partial)
        try:
            conn.backup(dest)
        finally:
            dest.close()
        partial.replace(target)
    except BaseException:
        partial.unlink(missing_ok=True)
        raise
    return target


def create_backup(
    conn: sqlite3.Connection,
    db_path: Path | str,
    keep: int = BACKUP_KEEP,
    protect: Path | str | None = None,
) -> Path:
    """Write a consistent copy of `conn`'s database into the backups folder.

    Returns the copy's path; prunes older copies beyond `keep`. `protect` names
    a copy that pruning must never delete -- see restore_backup().
    """
    if keep < 1:
        raise ValueError("keep must be at least 1")
    folder = backup_folder(db_path)
    folder.mkdir(parents=True, exist_ok=True)

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    # The counter is always present and zero-padded: it keeps the names
    # readable and ordered within a normal second (a bare "-2" suffix sorts
    # below the base name). Ordering of copies is by creation time, though --
    # a counter can be reused after its copy is pruned.
    counter = 1
    target = folder / f"{_PREFIX}{stamp}-{counter:03d}{_SUFFIX}"
    while target.exists():  # two backups in the same second
        counter += 1
        target = folder / f"{_PREFIX}{stamp}-{counter:03d}{_SUFFIX}"

    try:
        # Photos first: if copying them fails there is no point writing a `.db`
        # that would advertise a complete backup it cannot honour.
        photos = Path(db_path).parent / RECIPE_FILES_SUBDIR
        if photos.is_dir():
            _copy_photo_tree(photos, photo_folder_for_backup(target))

        _write_snapshot(conn, target)
        # Last, and only once the copy exists: a manifest written before the
        # snapshot could describe a file that never finished being written.
        write_manifest(target, conn)
    except BaseException:
        # Do not leave a partial copy that list_backups() would offer as a
        # real backup.
        target.unlink(missing_ok=True)
        Path(str(target) + ".part").unlink(missing_ok=True)
        manifest_for_backup(target).unlink(missing_ok=True)
        shutil.rmtree(photo_folder_for_backup(target), ignore_errors=True)
        raise

    prune_backups(db_path, keep=keep, protect=protect)
    return target


def prune_backups(
    db_path: Path | str,
    keep: int = BACKUP_KEEP,
    protect: Path | str | None = None,
) -> list[Path]:
    """Delete all but the newest `keep` copies; returns what was removed.

    A `protect`ed copy is never deleted and does not count towards `keep`.
    """
    if keep < 1:
        raise ValueError("keep must be at least 1")
    protected = Path(protect).resolve() if protect is not None else None
    expired = [path for path in list_backups(db_path) if protected is None or path.resolve() != protected]
    removed = expired[keep:]
    for path in removed:
        path.unlink(missing_ok=True)
        # Its photo folder and manifest go with it; otherwise deleted backups
        # would leave ever-growing orphaned copies behind, and a manifest with
        # no backup reads like a backup whose database went missing.
        shutil.rmtree(photo_folder_for_backup(path), ignore_errors=True)
        manifest_for_backup(path).unlink(missing_ok=True)
    return removed


def export_backup(conn: sqlite3.Connection, destination: Path | str) -> Path:
    """Write a consistent copy of `conn`'s database to `destination`.

    For getting a backup off this machine (a USB stick, a synced folder). Uses
    the same online-backup API and `.part`-then-rename dance as create_backup,
    so a failure mid-write can never leave a file that looks like a good copy.

    The recipe photo folder is copied next to it (`<name>.files/`) as well --
    a copy that restored the database but not the photos would not be the
    safety net it looks like.
    """
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    photos = data_dir(conn) / RECIPE_FILES_SUBDIR
    if photos.is_dir():
        _copy_photo_tree(photos, photo_folder_for_backup(destination))
    else:
        # The destination may be a path used by an earlier export. With no
        # live photo folder now, an old .files folder beside it would be
        # listed in the new manifest and come back on restore.
        shutil.rmtree(photo_folder_for_backup(destination), ignore_errors=True)
    _write_snapshot(conn, destination)
    write_manifest(destination, conn)
    return destination


def latest_backup_age_days(db_path: Path | str, now: datetime | None = None) -> float | None:
    """Age of the newest backup in days, or None when there isn't one.

    Uses the file's mtime rather than the timestamp in its name: a copy made by
    hand or renamed still counts as a backup. Negative ages (a clock that went
    backwards, a future-dated file) clamp to 0.
    """
    copies = list_backups(db_path)
    if not copies:
        return None
    newest = copies[0]
    try:
        made_at = datetime.fromtimestamp(newest.stat().st_mtime)
    except OSError:
        return None
    reference = now or datetime.now()
    return max(0.0, (reference - made_at).total_seconds() / 86400.0)


def stale_backup_note(
    db_path: Path | str,
    max_age_days: float = BACKUP_STALE_DAYS,
    now: datetime | None = None,
) -> str | None:
    """A one-line warning when the newest backup is missing or old, else None."""
    age = latest_backup_age_days(db_path, now=now)
    if age is None:
        return "No database backup yet -- File -> Back up database now."
    if age >= max_age_days:
        return f"Last database backup was {age:.0f} days ago -- File -> Back up database now."
    return None


def integrity_problems(conn: sqlite3.Connection) -> list[str]:
    """`PRAGMA integrity_check` as a list -- empty means the file is sound."""
    rows = conn.execute("PRAGMA integrity_check").fetchall()
    return [row[0] for row in rows if row[0] != "ok"]


def inspect_backup(path: Path | str) -> list[str]:
    """Why `path` is unusable as a backup (empty list = it is usable).

    Deliberately read-only, and it runs BEFORE anything touches the live
    database, so a wrong pick can be rejected instead of overwriting data.
    """
    candidate_path = Path(path)
    if not candidate_path.is_file():
        return ["The backup file does not exist."]
    try:
        candidate = sqlite3.connect(candidate_path)
    except sqlite3.Error as exc:  # pragma: no cover - connect is lazy in practice
        return [str(exc)]
    try:
        tables = {row[0] for row in candidate.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        problems = integrity_problems(candidate)
    except sqlite3.DatabaseError as exc:
        return [str(exc)]
    finally:
        candidate.close()

    missing = REQUIRED_TABLES - tables
    if missing:
        problems.append("missing tables: " + ", ".join(sorted(missing)))
    return problems


def restore_backup(
    conn: sqlite3.Connection,
    db_path: Path | str,
    backup_path: Path | str,
    keep: int = BACKUP_KEEP,
    verify: bool = True,
    force: bool = False,
) -> Path:
    """Replace the live database's contents with `backup_path`.

    The current contents are copied into the backups folder first and that
    copy's path is returned, so a wrong restore is itself undoable. Raises
    ValueError for a file that isn't a usable backup -- checked before
    anything is written.

    With `verify` (the default) a copy whose manifest hashes do not match is
    refused: silently restoring a damaged copy is worse than not restoring.
    `force` overrides only that verdict, never the "is this even a database"
    check.
    """
    # backup() refuses to run inside a transaction, and a restore discards
    # pending work anyway.
    if conn.in_transaction:
        conn.rollback()

    problems = inspect_backup(backup_path)
    if problems:
        raise ValueError("; ".join(problems))

    from core.database import SCHEMA_VERSION, _migrate_schema

    probe = sqlite3.connect(Path(backup_path))
    try:
        backup_version = int(probe.execute("PRAGMA user_version").fetchone()[0])
    finally:
        probe.close()
    if backup_version > SCHEMA_VERSION:
        raise ValueError(
            f"This backup uses schema {backup_version}, newer than this app "
            f"supports ({SCHEMA_VERSION}). Update the app before you restore it."
        )

    if verify:
        # Imported here: core.backup_verify imports this module for the
        # manifest/photo helpers, so a module-level import would cycle.
        from core.backup_verify import verify_backup

        report = verify_backup(backup_path)
        if not report.ok and not force:
            raise ValueError("; ".join(report.problems))

    # The copy being restored is protected from pruning: taking the safety
    # copy of an OLD backup would otherwise delete the file, and connecting to
    # a now-missing path creates an empty database -- which would then be
    # restored over the live one.
    safety = create_backup(conn, db_path, keep=keep, protect=backup_path)

    source = sqlite3.connect(Path(backup_path))
    try:
        source.backup(conn)
    finally:
        source.close()
    # An older backup carries an older schema. Bring the live connection up
    # to date now, or the widgets still using it would meet missing columns.
    _migrate_schema(conn)

    # The photo folder that belongs to this backup replaces the live one, so
    # the restored rows' photo paths point at the files they were saved with.
    # A backup taken before photos were included has no `.files` folder; in
    # that case the current photos are left alone (better than deleting them).
    backup_photos = photo_folder_for_backup(backup_path)
    if backup_photos.is_dir():
        _copy_photo_tree(backup_photos, Path(db_path).parent / RECIPE_FILES_SUBDIR)
    return safety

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

import sqlite3
from datetime import datetime
from pathlib import Path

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

# A usable backup must at least carry the tables the app reads; this is what
# catches "restored the wrong .db from another program".
REQUIRED_TABLES = frozenset({"materials", "recipes", "recipe_items"})


def backup_folder(db_path: Path | str) -> Path:
    """The backups folder that belongs to a database file."""
    db_path = Path(db_path)
    return db_path.parent / "backups"


def list_backups(db_path: Path | str) -> list[Path]:
    """Existing copies, newest first (names sort chronologically)."""
    folder = backup_folder(db_path)
    if not folder.is_dir():
        return []
    return sorted(folder.glob(f"{_PREFIX}*{_SUFFIX}"), reverse=True)


def _write_snapshot(conn: sqlite3.Connection, target: Path) -> Path:
    """Write a consistent copy of `conn` to `target`, via `.part` then rename.

    Shared by the rotating backups and the off-machine copy, so neither can
    leave a half-written file that later looks like a real backup.
    """
    partial = Path(str(target) + ".part")
    dest = sqlite3.connect(partial)
    try:
        conn.backup(dest)
    finally:
        dest.close()
    partial.replace(target)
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
    target = folder / f"{_PREFIX}{stamp}{_SUFFIX}"
    counter = 1
    while target.exists():  # two backups in the same second
        counter += 1
        target = folder / f"{_PREFIX}{stamp}-{counter}{_SUFFIX}"

    _write_snapshot(conn, target)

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
    return removed


def export_backup(conn: sqlite3.Connection, destination: Path | str) -> Path:
    """Write a consistent copy of `conn`'s database to `destination`.

    For getting a backup off this machine (a USB stick, a synced folder). Uses
    the same online-backup API and `.part`-then-rename dance as create_backup,
    so a failure mid-write can never leave a file that looks like a good copy.
    """
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    return _write_snapshot(conn, destination)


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
    try:
        candidate = sqlite3.connect(Path(path))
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
) -> Path:
    """Replace the live database's contents with `backup_path`.

    The current contents are copied into the backups folder first and that
    copy's path is returned, so a wrong restore is itself undoable. Raises
    ValueError for a file that isn't a usable backup -- checked before
    anything is written.
    """
    # backup() refuses to run inside a transaction, and a restore discards
    # pending work anyway.
    if conn.in_transaction:
        conn.rollback()

    problems = inspect_backup(backup_path)
    if problems:
        raise ValueError("; ".join(problems))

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
    return safety

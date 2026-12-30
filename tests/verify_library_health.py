"""
Check my library: six existing checks, asked at once, listed in one window.

Why this suite exists: the audit, the duplicate finder, the backup age, the
orphan photo scan, the low-stock query and the starter-alias plan each already
had a home of their own. This command is only worth having if it really asks all
six, names the right item for each, and tells you where the fix lives. The
module is checked against a library with one planted problem per check, then
against a clean one, and the window is built once to prove the rows reach the
table and the heading counts them.
"""

from __future__ import annotations

import os
import shutil
import sqlite3
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", "C:/Windows/Fonts")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from core.backup import create_backup, list_backups
from core.database import get_connection, init_db
from core.library_health import (
    CHECK_TITLES,
    DUPLICATE_MATERIALS,
    LOW_STOCK,
    MATERIALS_AUDIT,
    STALE_BACKUP,
    STARTER_ALIASES,
    UNUSED_PHOTOS,
    check_library,
    summarise,
)
from core.models import Material, Recipe, add_material, get_material_by_name, save_recipe
from core.seed import seed_materials
from ui.library_check_dialog import COL_DETAIL, LibraryCheckDialog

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


def row_needs(table, row: int) -> int:
    """The height this row's text needs at the column widths it has now."""
    metrics = table.fontMetrics()
    tallest = metrics.height()
    for column in range(table.columnCount()):
        item = table.item(row, column)
        if item is None or not item.text():
            continue
        width = max(table.columnWidth(column) - 12, 1)
        wrapped = metrics.boundingRect(
            0, 0, width, 10_000, Qt.TextFlag.TextWordWrap, item.text()
        )
        tallest = max(tallest, wrapped.height())
    return tallest


def detail_for(checks, key: str) -> str:
    """Every row's item and detail for one check, plus its fix, as one string."""
    for entry in checks:
        if entry.key == key:
            return " | ".join(
                f"{row.item}: {row.detail} :: {entry.fix}" for row in entry.rows
            )
    return ""


workdir = Path(tempfile.mkdtemp(prefix="glaze_library_health_"))
try:
    print("== a library with one problem in each of the six checks ==")
    db_path = workdir / "glaze_analyzer.db"
    conn = init_db(db_path)
    seed_materials(conn)

    # 1. Materials audit: an analysis 20 points short, used in a saved recipe.
    weak_id = add_material(
        conn,
        Material(
            id=None,
            name="Planted weak clay",
            oxide_analysis={"SiO2": 80.0},
            verified=True,
        ),
    )
    save_recipe(
        conn,
        Recipe(id=None, name="Weak clay test", target_cone="cone 6", amount_unit="percent"),
        [(weak_id, 100.0, "percent", False)],
    )

    # 2. Duplicate materials: two names that read the same once punctuation goes.
    add_material(
        conn, Material(id=None, name="Planted Frit 3134", oxide_analysis={"SiO2": 100.0})
    )
    add_material(
        conn, Material(id=None, name="Planted Frit-3134", oxide_analysis={"SiO2": 100.0})
    )

    # 3. Stale backup: a fresh library with no backup yet.

    # 4. Unused photo: a file in the photo folder that nothing references.
    orphan = workdir / "recipe_files" / "1" / "orphan.jpg"
    orphan.parent.mkdir(parents=True, exist_ok=True)
    orphan.write_bytes(b"nobody points here")

    # 5. Low stock: on hand below the reorder point.
    kaolin = get_material_by_name(conn, "EPK Kaolin")
    conn.execute(
        "INSERT INTO inventory (material_id, quantity, unit, reorder_threshold) VALUES (?, 1.0, 'lb', 5.0)",
        (kaolin.id,),
    )

    # 6. Starter aliases: a starter row that lost the names the app ships with.
    conn.execute("UPDATE materials SET aliases = '[]' WHERE name = 'Silica'")
    conn.commit()

    checks = check_library(conn, db_path, now=datetime(2026, 12, 13, 12, 0))
    check("all six checks run", len(checks) == 6, str([entry.key for entry in checks]))
    check(
        "they come in a fixed order",
        [entry.key for entry in checks]
        == [MATERIALS_AUDIT, DUPLICATE_MATERIALS, STALE_BACKUP, UNUSED_PHOTOS, LOW_STOCK, STARTER_ALIASES],
        str([entry.key for entry in checks]),
    )
    check(
        "every check has a title",
        all(entry.title == CHECK_TITLES[entry.key] for entry in checks),
        str([entry.title for entry in checks]),
    )

    audit_text = detail_for(checks, MATERIALS_AUDIT)
    check("the audit names the weak material", "Planted weak clay" in audit_text, audit_text)
    check("the audit names the recipe it affects", "Weak clay test" in audit_text, audit_text)
    check("the audit row says where to fix it", "Materials Audit" in audit_text, audit_text)

    duplicate_text = detail_for(checks, DUPLICATE_MATERIALS)
    check(
        "the duplicate check names both rows",
        "Planted Frit 3134" in duplicate_text and "Planted Frit-3134" in duplicate_text,
        duplicate_text,
    )
    check(
        "the duplicate row points at the merge command",
        "Merge duplicate materials" in duplicate_text,
        duplicate_text,
    )

    backup_text = detail_for(checks, STALE_BACKUP)
    check("the backup check reports no backup yet", "No database backup" in backup_text, backup_text)
    check("the backup row points at the backup command", "Back up database now" in backup_text, backup_text)

    photo_text = detail_for(checks, UNUSED_PHOTOS)
    check("the photo check names the unreferenced file", "orphan.jpg" in photo_text, photo_text)
    check("the photo row points at cleanup", "Photo cleanup" in photo_text, photo_text)

    stock_text = detail_for(checks, LOW_STOCK)
    check("the stock check names the low material", "EPK Kaolin" in stock_text, stock_text)
    check(
        "the stock row shows both amounts",
        "1 lb on hand" in stock_text and "reorder at 5 lb" in stock_text,
        stock_text,
    )

    alias_text = detail_for(checks, STARTER_ALIASES)
    check("the alias check names the material", "Silica:" in alias_text, alias_text)
    check(
        "the alias row lists a starter name it lacks",
        "Silica 400 mesh" in alias_text,
        alias_text,
    )

    summary = summarise(checks)
    check("the summary counts all six checks", "of 6 checks" in summary, summary)
    check(
        "the summary counts one problem in each",
        all(f"{CHECK_TITLES[key]} (1)" in summary for key in CHECK_TITLES),
        summary,
    )

    print("== the checks only read ==")
    rows_before = conn.execute("SELECT COUNT(*) FROM materials").fetchone()[0]
    photos_before = sorted(path.name for path in orphan.parent.iterdir())
    check_library(conn, db_path, now=datetime(2026, 12, 13, 12, 0))
    check(
        "a second run adds no material",
        conn.execute("SELECT COUNT(*) FROM materials").fetchone()[0] == rows_before,
        str(rows_before),
    )
    check(
        "a second run deletes no photo",
        sorted(path.name for path in orphan.parent.iterdir()) == photos_before,
        str(photos_before),
    )
    check(
        "a second run makes no backup",
        not (workdir / "backups").is_dir()
        and not list(workdir.glob("backups*")),
        str(list(workdir.glob("backups*"))),
    )
    conn.close()

    print("== a clean library says so ==")
    clean_dir = workdir / "clean"
    clean_dir.mkdir()
    clean_db = clean_dir / "glaze_analyzer.db"
    clean = init_db(clean_db)
    create_backup(clean, clean_db)
    clean_checks = check_library(clean, clean_db)
    check(
        "clean means all six are clear",
        all(entry.clear for entry in clean_checks),
        str([(entry.key, entry.count) for entry in clean_checks]),
    )
    clean_summary = summarise(clean_checks)
    check(
        "the clean summary says nothing needs a fix",
        "Nothing" in clean_summary and "6 checks" in clean_summary,
        clean_summary,
    )
    short_age = check_library(clean, clean_db, max_age_days=0)
    check(
        "the user's warn-after age reaches the backup check",
        not [entry for entry in short_age if entry.key == STALE_BACKUP][0].clear,
        str([(entry.key, entry.count) for entry in short_age]),
    )
    clean.close()

    print("== the window shows the same list ==")
    app = QApplication.instance() or QApplication([])
    # The same library as above, so the rows hold long text that must wrap.
    window_conn = get_connection(db_path)
    dialog = LibraryCheckDialog(window_conn, db_path, now=datetime(2026, 12, 13, 12, 0))
    dialog.show()
    app.processEvents()
    room = app.primaryScreen().availableGeometry()
    check(
        "the window opens no bigger than the screen",
        dialog.width() <= room.width() and dialog.height() <= room.height(),
        f"window {dialog.width()}x{dialog.height()}, screen {room.width()}x{room.height()}",
    )
    dialog.resize(dialog.minimumWidth(), 480)
    for _ in range(3):
        app.processEvents()
    check(
        "its smallest width still leaves the reason column 200 px",
        dialog.table.columnWidth(COL_DETAIL) >= 200,
        f"smallest width {dialog.minimumWidth()}, reason column "
        f"{dialog.table.columnWidth(COL_DETAIL)}",
    )
    try:
        problems = sum(entry.count for entry in dialog.checks)
        check("the window ran all six checks", len(dialog.checks) == 6, str(len(dialog.checks)))
        check(
            "the table has one row per problem",
            dialog.table.rowCount() == problems and problems > 0,
            f"{dialog.table.rowCount()} rows, {problems} problems",
        )
        check(
            "the heading carries the summary",
            dialog.summary_label.text() == summarise(dialog.checks),
            dialog.summary_label.text(),
        )
        columns = {
            dialog.table.horizontalHeaderItem(index).text()
            for index in range(dialog.table.columnCount())
        }
        check(
            "the table says where each fix is",
            "Where to fix it" in columns and "What is wrong" in columns,
            str(columns),
        )
        fix_cells = [
            dialog.table.item(row, 3).text()
            for row in range(dialog.table.rowCount())
            if dialog.table.item(row, 3) is not None
        ]
        check(
            "every row names the place that can fix it",
            fix_cells and all(cell.strip() for cell in fix_cells),
            str(fix_cells),
        )
        check(
            "the re-check button is there",
            dialog.recheck_button.text().replace("&", "") == "Re-check",
            dialog.recheck_button.text(),
        )
        # A row taller than its text pushed the last row out of view, and a
        # row shorter than its text cut the reason off. Both only showed up
        # in a picture of the real window, so measure them here.
        for width in (1000, 900):
            dialog.resize(width, 520)
            for _ in range(3):
                app.processEvents()
            heights = [dialog.table.rowHeight(row) for row in range(dialog.table.rowCount())]
            needs = [row_needs(dialog.table, row) for row in range(dialog.table.rowCount())]
            check(
                f"at {width} px every row is tall enough for its text",
                all(height >= need for height, need in zip(heights, needs)),
                f"heights {heights} vs needed {needs}",
            )
            check(
                f"at {width} px no row is much taller than its text",
                all(height <= need + 12 for height, need in zip(heights, needs)),
                f"heights {heights} vs needed {needs}",
            )
            # Narrower than this the reason column was squeezed to 32 px and
            # every row grew to fill it.
            check(
                f"at {width} px the reason column keeps its room",
                dialog.table.columnWidth(COL_DETAIL) >= 200,
                f"width {dialog.table.columnWidth(COL_DETAIL)}",
            )

        dialog.refresh()
        check(
            "re-checking keeps the same count",
            dialog.table.rowCount() == problems,
            f"{dialog.table.rowCount()} rows, {problems} problems",
        )

        print("== a row asks for the place that fixes it ==")
        for key in (
            MATERIALS_AUDIT,
            DUPLICATE_MATERIALS,
            STALE_BACKUP,
            UNUSED_PHOTOS,
            LOW_STOCK,
            STARTER_ALIASES,
        ):
            row = dialog._row_checks.index(key)
            dialog.requested = None
            dialog._on_row_double_clicked(row, 0)
            check(
                f"a {CHECK_TITLES[key]} row asks for its fix",
                dialog.requested is not None and dialog.requested[0] == key,
                str(dialog.requested),
            )

        audit_row = dialog._row_checks.index(MATERIALS_AUDIT)
        dialog.requested = None
        dialog._on_row_double_clicked(audit_row, 0)
        check(
            "the audit row carries the material name",
            dialog.requested == (MATERIALS_AUDIT, "Planted weak clay"),
            str(dialog.requested),
        )

        dialog.requested = None
        backup_row = dialog._row_checks.index(STALE_BACKUP)
        dialog._on_row_double_clicked(backup_row, 0)
        check(
            "the backup row asks for the backup command",
            dialog.requested == (STALE_BACKUP, "Database backup"),
            str(dialog.requested),
        )

        from unittest.mock import patch

        with patch("ui.library_check_dialog.open_user_guide") as opened:
            dialog.guide_button.click()
        check("the check window has a Guide button", opened.called, "the guide did not open")
    finally:
        dialog.close()
        window_conn.close()

    print("== a clear library shows the empty state ==")
    clear_dir = workdir / "clear"
    clear_dir.mkdir()
    clear_db = clear_dir / "clear.db"
    clear_conn = init_db(clear_db)
    create_backup(clear_conn, clear_db)
    clear_dialog = LibraryCheckDialog(clear_conn, clear_db)
    try:
        check(
            "the clear window says nothing to fix",
            "Nothing to fix." in clear_dialog.table.item(0, 0).text(),
            clear_dialog.table.item(0, 0).text(),
        )
        check(
            "the clear window still says all six ran",
            "All 6 checks are clear" in clear_dialog.summary_label.text(),
            clear_dialog.summary_label.text(),
        )
        clear_dialog._on_row_double_clicked(0, 0)
        check(
            "the empty row asks for nothing",
            clear_dialog.requested is None,
            str(clear_dialog.requested),
        )

        print("== the window uses the user's Warn after days ==")
        latest_backup = list_backups(clear_db)[0]
        two_days_ago = time.time() - 2 * 86400
        os.utime(latest_backup, (two_days_ago, two_days_ago))
        short_dialog = LibraryCheckDialog(clear_conn, clear_db, backup_stale_days=1)
        wide_dialog = LibraryCheckDialog(clear_conn, clear_db, backup_stale_days=14)
        try:
            short_backup = next(
                entry for entry in short_dialog.checks if entry.key == STALE_BACKUP
            )
            wide_backup = next(
                entry for entry in wide_dialog.checks if entry.key == STALE_BACKUP
            )
            check(
                "a backup older than Warn after days shows as stale",
                not short_backup.clear,
                str(short_backup.rows),
            )
            short_checks = [
                short_dialog.table.item(row, 0).text()
                for row in range(short_dialog.table.rowCount())
            ]
            check(
                "the stale backup row appears in the window",
                "Database backup" in short_checks,
                str(short_checks),
            )
            check(
                "the same backup is clear when Warn after is longer",
                wide_backup.clear,
                str(wide_backup.rows),
            )
        finally:
            short_dialog.close()
            wide_dialog.close()
    finally:
        clear_dialog.close()
        clear_conn.close()
finally:
    shutil.rmtree(workdir, ignore_errors=True)

total = len(passed) + len(failures)
print(f"\n{len(passed)} passed, {len(failures)} failed")
if failures:
    print("FAILURES:")
    for name in failures:
        print(f"  - {name}")
sys.exit(1 if failures else 0)

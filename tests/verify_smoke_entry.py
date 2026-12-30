"""
The `--smoke-test` entry point: the real window starts against a throwaway
database, with no display and without touching the live library.

Why this suite exists: this is the only check that runs the app the way the
packaged exe does (through main.py, with no test scaffolding), and it is what
`build.ps1 -Smoke` and `tools/release_check.ps1` rely on. It also guards the
promise that a smoke run can never read or write data/glaze_analyzer.db.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.database import DEFAULT_DB_PATH, SCHEMA_VERSION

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


def _db_mtime() -> int | None:
    try:
        return DEFAULT_DB_PATH.stat().st_mtime_ns
    except OSError:
        return None


def _run(*args: str) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env["QT_QPA_PLATFORM"] = "offscreen"
    env["PYTHONIOENCODING"] = "utf-8"
    return subprocess.run(
        [sys.executable, str(ROOT / "main.py"), *args],
        cwd=str(ROOT),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=180,
    )


print("== the smoke run starts the real app headlessly ==")
live_before = _db_mtime()
report_path = Path(tempfile.mkdtemp(prefix="glaze_smoke_test_")) / "report.json"
result = _run("--smoke-test", "--smoke-report", str(report_path))

check("the smoke run exits 0", result.returncode == 0, f"{result.returncode}\n{result.stderr[-1500:]}")
check(
    "it prints a machine-readable marker",
    "SMOKE OK" in result.stdout,
    result.stdout[-800:] + result.stderr[-800:],
)
check(
    "the marker names the current schema version",
    f"schema={SCHEMA_VERSION}" in result.stdout,
    result.stdout[-400:],
)
check("it reports a nonzero tab count", "tabs=0" not in result.stdout, result.stdout[-200:])
check("it writes the JSON report the build script reads", report_path.exists(), str(report_path))

payload: dict = {}
if report_path.exists():
    try:
        payload = json.loads(report_path.read_text(encoding="utf-8"))
    except ValueError as exc:
        payload = {}
        check("the report is valid JSON", False, str(exc))
    else:
        check("the report is valid JSON", True)

check("the report says the run succeeded", payload.get("ok") is True, str(payload.get("error")))
check(
    "the report's schema matches the code",
    payload.get("schema") == SCHEMA_VERSION,
    str(payload.get("schema")),
)
check(
    "the report checked the newest tables",
    set(payload.get("tables_checked") or []) >= {"firings", "inventory_movements", "undo_journal"},
    str(payload.get("tables_checked")),
)
check(
    "the report checked the expected tabs",
    set(payload.get("tabs_checked") or []) >= {"Kiln Log", "Variants", "Materials Audit"},
    str(payload.get("tabs_checked")),
)
check(
    "the report says the dialogs were opened",
    set(payload.get("dialogs_checked") or [])
    >= {"Add Material", "Preferences", "Stock history"},
    str(payload.get("dialogs_checked")),
)
check("the marker names the dialog count", "dialogs=3" in result.stdout, result.stdout[-400:])
check(
    "the report says a recipe was saved",
    payload.get("recipe_saved") == "Smoke test recipe",
    str(payload.get("recipe_saved")),
)
check(
    "the report says the tabs were opened",
    set(payload.get("tabs_opened") or [])
    >= {"Inventory", "Chemistry", "Materials database"},
    str(payload.get("tabs_opened")),
)
check(
    "the marker names the saved recipe and the opened tabs",
    "recipe=ok" in result.stdout and "views=3" in result.stdout,
    result.stdout[-400:],
)
bundled = payload.get("bundled_import") or {}
check(
    "the report says the bundled material list was previewed and imported",
    bundled.get("rows", 0) >= 30
    and bundled.get("name_mapped") is True
    and bundled.get("material_added") == "Alberta Slip"
    and bundled.get("stock_filled") is True
    and bundled.get("stock_amount") == "10 lb"
    and bundled.get("undo_point") is True,
    str(bundled),
)
check("the marker names the bundled import", "bundled=ok" in result.stdout, result.stdout[-400:])
xls = payload.get("xls_import") or {}
check(
    "the report says the .xls file was previewed and imported",
    xls.get("file") == "materials_excel.xls"
    and xls.get("rows") == 3
    and xls.get("name_mapped") is True
    and xls.get("material_added") == "Test Frit"
    and xls.get("sio2") == 52.3
    and str(xls.get("summary", "")).startswith("Created 1 material(s)")
    and xls.get("undo_point") is True,
    str(xls),
)
check(
    "the marker names the .xls import and COE conversion",
    "xls=ok" in result.stdout and "coe=ok" in result.stdout,
    result.stdout[-400:],
)
coe = payload.get("measured_coe") or {}
check(
    "the report says the ppm/°C measured COE was converted",
    coe.get("entered") == "50 ppm/°C"
    and coe.get("stored_value") == 50.0
    and coe.get("stored_unit") == "ppm/°C"
    and coe.get("converted_value") == 500.0
    and coe.get("converted_unit") == "×10⁻⁷/°C"
    and "converted from 50 ppm/°C to 500 ×10⁻⁷/°C"
    in str(coe.get("conversion_note", "")),
    str(coe),
)
body = payload.get("clay_body_coe") or {}
check(
    "the report says the ppm/°C clay body COE was converted",
    body.get("name") == "Smoke PPM Body"
    and body.get("entered") == "50 ppm/°C"
    and body.get("stored_value") == 50.0
    and body.get("stored_unit") == "ppm/°C"
    and body.get("converted_value") == 500.0
    and body.get("converted_unit") == "×10⁻⁷/°C"
    and "converted from 50 ppm/°C to 500 ×10⁻⁷/°C"
    in str(body.get("conversion_note", "")),
    str(body),
)
check(
    "the marker names the clay body COE conversion",
    "body=ok" in result.stdout,
    result.stdout[-400:],
)

print("== it never touches the live library ==")
smoke_db = payload.get("database")
check(
    "the smoke database is a throwaway file in the temp folder",
    bool(smoke_db)
    and Path(smoke_db).resolve() != DEFAULT_DB_PATH.resolve()
    and str(Path(smoke_db).resolve()).lower().startswith(str(Path(tempfile.gettempdir()).resolve()).lower()),
    str(smoke_db),
)
check(
    "the smoke database was cleaned up afterwards",
    bool(smoke_db) and not Path(smoke_db).exists(),
    str(smoke_db),
)
check(
    "the live database was not modified",
    _db_mtime() == live_before,
    f"{_db_mtime()} vs {live_before}",
)

print("== the report is optional ==")
plain = _run("--smoke-test")
check("a run without --smoke-report still succeeds", plain.returncode == 0, plain.stderr[-800:])
check(
    "it still prints the marker with the new results",
    "SMOKE OK" in plain.stdout
    and "bundled=ok" in plain.stdout
    and "xls=ok" in plain.stdout
    and "coe=ok" in plain.stdout
    and "body=ok" in plain.stdout,
    plain.stdout[-400:],
)

print("== the app icon ==")
import main as app_entry  # noqa: E402 - the entry point, imported for its icon path

icon = app_entry._icon_path()
check("the app icon is in the source tree", icon.is_file(), str(icon))
if icon.is_file():
    icon_bytes = icon.read_bytes()
    icon_count = int.from_bytes(icon_bytes[4:6], "little") if len(icon_bytes) > 6 else 0
    icon_sizes = [icon_bytes[6 + 16 * index] or 256 for index in range(icon_count)]
    check("the icon carries several sizes", icon_count >= 5, str(icon_sizes))
    check("the icon carries a 256 px picture", 256 in icon_sizes, str(icon_sizes))

total = len(passed) + len(failures)
print(f"\n{len(passed)} passed, {len(failures)} failed")
if failures:
    print("FAILURES:")
    for name in failures:
        print(f"  - {name}")
sys.exit(1 if failures else 0)

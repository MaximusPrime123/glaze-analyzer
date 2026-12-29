"""
The stock ledger: every balance change has a recorded reason, and the balance
still agrees with its history.

Why this suite exists: `inventory.quantity` was one mutable number, so a batch
deduction, a purchase and a typo were indistinguishable, and "why is my frit
count wrong?" had no answer. Movements are append-only; the balance stays the
single value the rest of the app reads.
"""

from __future__ import annotations

import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from support import seeded_conn

from core.database import get_connection, init_db
from core.inventory_ledger import (
    inventory_history,
    ledger_balance,
    reconcile,
    record_movement,
    record_purchase,
    record_stock_edit,
)
from core.models import get_material, list_materials, set_inventory_quantities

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


def _balance(conn, material_id: int) -> float:
    return conn.execute(
        "SELECT quantity FROM inventory WHERE material_id = ?", (material_id,)
    ).fetchone()["quantity"]


print("== a purchase creates a balance and a reason ==")
conn = seeded_conn("inventory_ledger")
try:
    material = [m for m in list_materials(conn) if m.oxide_analysis][0]
    record_purchase(conn, material.id, 50.0, "lb", cost_per_unit=2.5, note="50 lb bag")
    check("the balance is the purchase", _balance(conn, material.id) == 50.0, str(_balance(conn, material.id)))
    history = inventory_history(conn, material.id)
    check("the movement is recorded as a purchase", history[0].reason == "purchase", history[0].reason)
    check("the movement carries the note", history[0].note == "50 lb bag", history[0].note)
    check(
        "the price paid becomes the material's current cost",
        get_material(conn, material.id).cost_per_unit == 2.5,
        str(get_material(conn, material.id).cost_per_unit),
    )
    check("the ledger total agrees with the balance", ledger_balance(conn, material.id) == 50.0, "")
    check("reconcile finds nothing to explain", reconcile(conn) == [], str(reconcile(conn)))

    print("== a batch deduction names itself ==")
    record_movement(conn, material.id, -12.5, "lb", "mixed", "Cone 6 batch, 2 kg")
    check("stock falls by the batch", _balance(conn, material.id) == 37.5, str(_balance(conn, material.id)))
    history = inventory_history(conn, material.id)
    check("the newest movement is the batch", history[0].reason == "mixed", history[0].reason)
    check("both movements are kept, newest first", len(history) == 2, str(len(history)))
    check("the ledger still agrees", reconcile(conn) == [], str(reconcile(conn)))

    print("== absolute stock edits leave a delta behind ==")
    set_inventory_quantities(conn, [(material.id, 30.0, "lb")], reason="mixed", note="Batch 2")
    check("the new quantity is applied", _balance(conn, material.id) == 30.0, str(_balance(conn, material.id)))
    history = inventory_history(conn, material.id)
    check("the edit records one movement", len(history) == 3, str(len(history)))
    check("the movement is the delta, not the new total", history[0].delta == -7.5, str(history[0].delta))
    check("the edit keeps its reason", history[0].reason == "mixed", history[0].reason)
    check("the ledger agrees after an absolute edit", reconcile(conn) == [], str(reconcile(conn)))

    print("== a unit change starts a new ledger epoch ==")
    unit_delta = record_stock_edit(
        conn, material.id, 5.0, "kg", reason="correction", note="switch to kg"
    )
    unit_history = inventory_history(conn, material.id)
    check(
        "a unit change sets the new balance and logs a reset in the new unit",
        unit_delta == 5.0
        and _balance(conn, material.id) == 5.0
        and unit_history[0].unit == "kg"
        and unit_history[0].delta == 5.0
        and "Unit changed from lb to kg" in unit_history[0].note,
        f"delta={unit_delta} history={unit_history[0]}",
    )
    check(
        "a unit change reconciles instead of staying unexplained",
        ledger_balance(conn, material.id) == 5.0 and reconcile(conn) == [],
        f"ledger={ledger_balance(conn, material.id)} mismatches={reconcile(conn)}",
    )
    record_stock_edit(conn, material.id, 4.0, "kg", reason="adjustment", note="after kg")
    check(
        "later edits in the new unit still reconcile",
        _balance(conn, material.id) == 4.0 and reconcile(conn) == [],
        f"balance={_balance(conn, material.id)} mismatches={reconcile(conn)}",
    )

    print("== misuse is refused rather than guessed ==")
    try:
        record_movement(conn, material.id, 1.0, "lb", "adjustment")
        check("a different unit is refused", False, "no error")
    except ValueError:
        check("a different unit is refused", True)
    try:
        record_movement(conn, material.id, -1000000.0, "kg", "mixed")
        check("a deduction larger than the balance is refused", False, "no error")
    except sqlite3.IntegrityError:
        check("a deduction larger than the balance is refused", True)
    check("a refused deduction changes nothing", _balance(conn, material.id) == 4.0, str(_balance(conn, material.id)))
    check(
        "a refused deduction records no movement",
        len(inventory_history(conn, material.id)) == 5,
        str(len(inventory_history(conn, material.id))),
    )
    check("an untracked material has no ledger total", ledger_balance(conn, 999999) is None, "")

    print("== a failed write rolls the whole ledger change back ==")
    conn.execute(
        "CREATE TRIGGER fail_cost_update BEFORE UPDATE OF cost_per_unit ON materials "
        "BEGIN SELECT RAISE(ABORT, 'cost write failed'); END"
    )
    conn.commit()
    try:
        record_purchase(conn, material.id, 10.0, "kg", cost_per_unit=3.0)
        check("a purchase whose cost update fails raises", False, "no error")
    except sqlite3.IntegrityError:
        check("a purchase whose cost update fails raises", True)
    check(
        "the failed purchase leaves the balance alone",
        _balance(conn, material.id) == 4.0,
        str(_balance(conn, material.id)),
    )
    check(
        "the failed purchase leaves no movement behind",
        len(inventory_history(conn, material.id)) == 5,
        str(len(inventory_history(conn, material.id))),
    )
    check(
        "the failed purchase leaves the old cost alone",
        get_material(conn, material.id).cost_per_unit == 2.5,
        str(get_material(conn, material.id).cost_per_unit),
    )
    conn.execute("DROP TRIGGER fail_cost_update")
    conn.commit()

    conn.execute(
        "CREATE TRIGGER fail_movement_insert BEFORE INSERT ON inventory_movements "
        "BEGIN SELECT RAISE(ABORT, 'movement write failed'); END"
    )
    conn.commit()
    try:
        record_stock_edit(conn, material.id, 99.0, "kg", reason="adjustment", note="rollback check")
        check("a stock edit whose movement fails raises", False, "no error")
    except sqlite3.IntegrityError:
        check("a stock edit whose movement fails raises", True)
    check(
        "the failed stock edit leaves the balance alone",
        _balance(conn, material.id) == 4.0,
        str(_balance(conn, material.id)),
    )
    check(
        "the failed stock edit leaves no movement behind",
        len(inventory_history(conn, material.id)) == 5,
        str(len(inventory_history(conn, material.id))),
    )
    conn.execute("DROP TRIGGER fail_movement_insert")
    conn.commit()
    edit_delta = record_stock_edit(conn, material.id, 45.0, "kg", reason="adjustment", note="after rollback")
    check("a stock edit still works after a failed one", edit_delta == 41.0, str(edit_delta))
    check(
        "the successful edit keeps the ledger reconciled",
        _balance(conn, material.id) == 45.0 and reconcile(conn) == [],
        f"balance={_balance(conn, material.id)} mismatches={reconcile(conn)}",
    )
finally:
    conn.close()

print("== a pre-ledger balance is carried in as an opening movement ==")
tmp = tempfile.mkdtemp(prefix="glaze_ledger_backfill_")
try:
    db_path = Path(tmp) / "legacy.db"
    legacy = init_db(db_path)
    legacy.execute(
        "INSERT INTO materials (name, oxide_analysis) VALUES ('Legacy frit', '{\"SiO2\": 55.0}') "
    )
    material_id = legacy.execute("SELECT id FROM materials ORDER BY id LIMIT 1").fetchone()["id"]
    legacy.execute(
        "INSERT INTO inventory (material_id, quantity, unit) VALUES (?, ?, 'lb')",
        (material_id, 8.0),
    )
    legacy.execute("PRAGMA user_version = 2")
    legacy.commit()
    legacy.close()

    migrated = get_connection(db_path)
    history = inventory_history(migrated, material_id)
    check("the old balance got an opening movement", len(history) == 1, str(len(history)))
    check("it is labelled opening", history and history[0].reason == "opening", history[0].reason if history else "")
    check("it explains the stored balance", history and history[0].delta == 8.0, str(history[0].delta) if history else "")
    check("the migrated ledger reconciles", reconcile(migrated) == [], str(reconcile(migrated)))
    migrated.close()

    reopened = get_connection(db_path)
    check(
        "reopening does not duplicate the opening movement",
        len(inventory_history(reopened, material_id)) == 1,
        str(len(inventory_history(reopened, material_id))),
    )
    reopened.close()
finally:
    shutil.rmtree(tmp, ignore_errors=True)

total = len(passed) + len(failures)
print(f"\n{len(passed)} passed, {len(failures)} failed")
if failures:
    print("FAILURES:")
    for name in failures:
        print(f"  - {name}")
sys.exit(1 if failures else 0)

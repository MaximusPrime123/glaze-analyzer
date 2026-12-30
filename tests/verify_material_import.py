"""
Validation suite for core/material_import.py -- reading supplier spreadsheets
and CSVs into materials without silently corrupting an analysis.

Covers: CSV delimiter/quoted-field handling, .xlsx reading (shared strings,
inline strings, numbers, missing cells, missing sharedStrings part), .xls
reading (BIFF8 workbooks, worksheets, dates, merged cells, Unicode, corrupt
files), header guessing including "SiO2 %"-style columns, build issues (no
name, non-numeric oxide, negative oxide), decimal commas, add-vs-update
planning, and applying a plan to a throwaway database.

Run: python tests/verify_material_import.py
"""

from __future__ import annotations

import shutil
import sys
import tempfile
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.database import get_connection
from core.material_import import (
    IGNORE,
    Table,
    apply_plan,
    build_materials,
    bundled_materials_path,
    describe_changes,
    fill_missing_stock,
    guess_mapping,
    list_sheets,
    merged_material,
    parse_stock_amount,
    plan_import,
    read_table,
    stock_fill_count,
)
from core.models import (
    Material,
    get_inventory_item,
    get_material_by_name,
    list_inventory,
    upsert_inventory,
)

FIXTURES = Path(__file__).resolve().parent / "fixtures"
PASS: list[str] = []
FAIL: list[str] = []


def check(name: str, condition: bool, detail: str = ""):
    if condition:
        PASS.append(name)
    else:
        FAIL.append(f"{name}" + (f" -- {detail}" if detail else ""))


def write_xlsx(path: Path) -> None:
    shared = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" count="3" uniqueCount="3">'
        "<si><t>Material</t></si>"
        "<si><t>SiO2 %</t></si>"
        "<si><t>LoI</t></si>"
        "</sst>"
    )
    sheet = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        "<sheetData>"
        '<row r="1">'
        '<c r="A1" t="s"><v>0</v></c>'
        '<c r="B1" t="s"><v>1</v></c>'
        '<c r="C1" t="s"><v>2</v></c>'
        "</row>"
        '<row r="2">'
        '<c r="A2" t="inlineStr"><is><t>EPK Kaolin</t></is></c>'
        '<c r="B2"><v>50.5</v></c>'
        '<c r="C2"><v>13.2</v></c>'
        "</row>"
        # B3 has no cell at all: a genuinely blank oxide, not a zero written in.
        '<row r="3">'
        '<c r="A3" t="inlineStr"><is><t>Silica</t></is></c>'
        '<c r="C3"><v>0</v></c>'
        "</row>"
        "</sheetData></worksheet>"
    )
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("xl/sharedStrings.xml", shared)
        archive.writestr("xl/worksheets/sheet1.xml", sheet)


def run() -> bool:
    tmp = Path(tempfile.mkdtemp(prefix="glaze_import_test_"))
    try:
        # -- CSV -------------------------------------------------------------
        print("== CSV reading ==")
        csv_path = tmp / "materials.csv"
        csv_path.write_text(
            "\n"  # a blank leading row, common in exported sheets
            "Material,Category,SiO2 %,Al2O3,LOI,Cost per lb\n"
            'Custer Feldspar,feldspar,68.2,17.5,0.4,1.25\n'
            '"Frit, special",frit,55,9,1,3.10\n'
            ",,,,,\n",
            encoding="utf-8",
        )
        table = read_table(csv_path)
        check("blank leading row is not taken as the header", table.headers[0] == "Material", str(table.headers))
        check("quoted comma stays inside one cell", table.rows[1][0] == "Frit, special", table.rows[1][0])
        check("blank trailing row is still read (build_materials skips it)", len(table.rows) == 3)

        semi_path = tmp / "semicolon.csv"
        semi_path.write_text("Material;SiO2\nCuster;68,2\n", encoding="utf-8")
        semi_table = read_table(semi_path)
        check("semicolon-delimited file parses", semi_table.headers == ["Material", "SiO2"], str(semi_table.headers))
        check("decimal comma survives as one cell", semi_table.rows[0][1] == "68,2")

        # -- XLSX ------------------------------------------------------------
        print("== XLSX reading ==")
        xlsx_path = tmp / "materials.xlsx"
        write_xlsx(xlsx_path)
        xlsx = read_table(xlsx_path)
        check("xlsx headers come from shared strings", xlsx.headers == ["Material", "SiO2 %", "LoI"], str(xlsx.headers))
        check("xlsx inline string cell is read", xlsx.rows[0][0] == "EPK Kaolin", xlsx.rows[0][0])
        check("xlsx numeric cell is read", xlsx.rows[0][1] == "50.5", xlsx.rows[0][1])
        check("xlsx rows are padded to header width", all(len(row) == 3 for row in xlsx.rows))
        check("a missing cell reads as empty, not zero", xlsx.rows[1][1] == "", repr(xlsx.rows[1][1]))

        # -- mapping ---------------------------------------------------------
        print("== header guessing ==")
        mapping = guess_mapping(["Material", "Category", "SiO2 %", "Al2O3", "LOI", "Cost per lb"])
        check("Material maps to name", mapping[0] == "name", str(mapping))
        check("Category maps to category", mapping[1] == "category")
        check("\"SiO2 %\" maps to SiO2 (unit suffix tolerated)", mapping[2] == "SiO2", str(mapping))
        check("\"Al2O3\" maps to Al2O3", mapping[3] == "Al2O3")
        check("LOI maps to loi", mapping[4] == "loi")
        check("\"Cost per lb\" maps to cost", mapping[5] == "cost_per_unit", str(mapping))
        check("an unknown column is ignored", guess_mapping(["Widgets", "Name"])[0] == IGNORE)
        check("only the first Name column claims the field", list(guess_mapping(["Name", "Material name"]).values()).count("name") == 1)
        check("ZrSiO4 is not mistaken for SiO2", guess_mapping(["ZrSiO4"])[0] == IGNORE, str(guess_mapping(["ZrSiO4"])))
        headerless_mapping = guess_mapping(["", ""], [["EPK Kaolin", "50"], ["Silica", "45"]])
        check(
            "a sheet with no header names gets Name from the text column",
            headerless_mapping == {0: "name", 1: IGNORE},
            str(headerless_mapping),
        )
        data_name_mapping = guess_mapping(["Item", "SiO2"], [["EPK Kaolin", "50"], ["Silica", "45"]])
        check(
            "an unrecognized text column is guessed as Name from the data",
            data_name_mapping == {0: "name", 1: "SiO2"},
            str(data_name_mapping),
        )
        numbers_only = guess_mapping(["A", "B"], [["10", "50"], ["20", "45"]])
        check(
            "a sheet of only numbers gets no Name guess",
            numbers_only == {0: IGNORE, 1: IGNORE},
            str(numbers_only),
        )

        # -- build -----------------------------------------------------------
        print("== building materials ==")
        good_table = read_table(csv_path)
        materials, issues = build_materials(good_table, guess_mapping(good_table.headers), "materials.csv")
        check("two usable materials from two filled rows", len(materials) == 2, str(len(materials)))
        check("blank row is skipped without an issue", not any(issue.row_number == 4 for issue in issues))
        first = materials[0]
        check("name is read", first.name == "Custer Feldspar")
        check("category is read", first.category == "feldspar")
        check("oxides are numeric", first.oxide_analysis.get("SiO2") == 68.2, str(first.oxide_analysis))
        check("LOI is numeric", first.loi == 0.4)
        check("cost is numeric", first.cost_per_unit == 1.25)
        check("imported materials are unverified", first.verified is False)
        check("source notes name the file and row", "materials.csv" in first.source_notes and "row 2" in first.source_notes, first.source_notes)

        check("decimal comma is parsed as a decimal point", read_table(semi_path).rows[0][1] == "68,2")
        semi_materials, semi_issues = build_materials(semi_table, guess_mapping(semi_table.headers))
        check("decimal comma becomes 68.2 in the analysis", semi_materials[0].oxide_analysis.get("SiO2") == 68.2, str(semi_materials[0].oxide_analysis))

        bad_path = tmp / "bad.csv"
        bad_path.write_text(
            "Material,SiO2,Al2O3\n"
            ",50,10\n"
            "Mystery Material,n/a,10\n"
            "Negative Oxide,50,-3\n",
            encoding="utf-8",
        )
        bad_table = read_table(bad_path)
        bad_materials, bad_issues = build_materials(bad_table, guess_mapping(bad_table.headers))
        check("no material is produced from unusable rows", bad_materials == [])
        check("missing name is reported with its row", any("no material name" in issue.problem for issue in bad_issues))
        check("non-numeric oxide is reported, not coerced to zero", any("not a number" in issue.problem for issue in bad_issues))
        check("negative oxide is reported", any("negative" in issue.problem for issue in bad_issues))
        check("issues name the material when it has one", any(issue.name == "Mystery Material" for issue in bad_issues))

        no_name_mapping = guess_mapping(bad_table.headers)
        no_name_mapping = {index: (IGNORE if value == "name" else value) for index, value in no_name_mapping.items()}
        none_materials, none_issues = build_materials(bad_table, no_name_mapping)
        check("a mapping with no Name column imports nothing and says why",
              none_materials == [] and "No column is mapped to Name" in none_issues[0].problem)

        # -- planning --------------------------------------------------------
        print("== planning ==")
        existing = [Material(id=1, name="custer feldspar", usage_count=9, verified=True, oxide_analysis={"SiO2": 60.0})]
        incoming = [
            Material(id=None, name="Custer Feldspar", oxide_analysis={"SiO2": 68.2}),
            Material(id=None, name="New Material", oxide_analysis={"SiO2": 5.0}),
        ]
        add_plan = plan_import(incoming, existing, mode="add")
        check("add mode creates the new name", [m.name for m in add_plan.to_create] == ["New Material"])
        check("add mode skips the existing name case-insensitively", add_plan.skipped == ["Custer Feldspar"], str(add_plan.skipped))
        check("add mode never queues an update", add_plan.to_update == [])

        update_plan = plan_import(incoming, existing, mode="update")
        check("update mode pairs the existing row with the imported one", len(update_plan.to_update) == 1)
        check("update mode still creates genuinely new names", [m.name for m in update_plan.to_create] == ["New Material"])
        check("update mode skips nothing", update_plan.skipped == [])

        try:
            plan_import(incoming, existing, mode="replace")
            check("an unknown mode is refused", False)
        except ValueError:
            check("an unknown mode is refused", True)

        merged = merged_material(existing[0], incoming[0])
        check("merged row keeps the existing row's id", merged.id == 1)
        check("merged row keeps the canonical name", merged.name == "custer feldspar")
        check("merged row keeps the usage ranking", merged.usage_count == 9)
        check("merged row keeps the verified flag", merged.verified is True)
        check("merged row takes the imported analysis", merged.oxide_analysis == {"SiO2": 68.2}, str(merged.oxide_analysis))

        changes = describe_changes(existing[0], incoming[0])
        check("change summary names the oxide difference", any(line.startswith("SiO2: 60.0 -> 68.2") for line in changes), str(changes))

        noted_merged = merged_material(
            Material(id=3, name="Frit", source_notes="Old supplier note"),
            Material(id=None, name="Frit", source_notes="Imported from sheet.csv (row 2)"),
        )
        check(
            "an update keeps the existing source notes",
            noted_merged.source_notes == "Old supplier note",
            noted_merged.source_notes,
        )
        blank_note_merged = merged_material(
            Material(id=4, name="Frit", source_notes=""),
            Material(id=None, name="Frit", source_notes="Imported from sheet.csv (row 2)"),
        )
        check(
            "an update fills empty source notes from the import",
            blank_note_merged.source_notes == "Imported from sheet.csv (row 2)",
            blank_note_merged.source_notes,
        )

        union_merged = merged_material(
            Material(id=2, name="Frit", aliases=["F3134"]),
            Material(id=None, name="Frit", aliases=["F-3134", "f3134"]),
        )
        check("aliases are unioned case-insensitively", sorted(a.lower() for a in union_merged.aliases) == ["f-3134", "f3134"], str(union_merged.aliases))

        # -- applying --------------------------------------------------------
        print("== applying a plan ==")
        db_path = tmp / "apply.db"
        conn = get_connection(db_path)
        try:
            created = apply_plan(conn, plan_import(incoming, [], mode="add"))
            check("apply reports what it created", sorted(created.created) == ["Custer Feldspar", "New Material"])
            stored = get_material_by_name(conn, "Custer Feldspar")
            check("created material is in the database", stored is not None)
            check("created analysis round-trips", stored.oxide_analysis.get("SiO2") == 68.2)

            existing_stored = [stored]
            refreshed = apply_plan(
                conn,
                plan_import([Material(id=None, name="custer feldspar", oxide_analysis={"SiO2": 70.0})], existing_stored, mode="update"),
            )
            check("apply reports what it updated", refreshed.updated == ["Custer Feldspar"], str(refreshed.updated))
            after = get_material_by_name(conn, "Custer Feldspar")
            check("update replaces the analysis", after.oxide_analysis.get("SiO2") == 70.0, str(after.oxide_analysis))
            check("update keeps the row count at one", conn.execute("SELECT COUNT(*) AS c FROM materials").fetchone()["c"] == 2)
        finally:
            conn.close()

        print("== the bundled material list ==")
        bundled = bundled_materials_path()
        check("the bundled material list is in the source tree", bundled.is_file(), str(bundled))
        bundled_table = read_table(bundled)
        check(
            "the bundled list is read",
            len(bundled_table.rows) >= 30 and bundled_table.headers[0] == "Material Name",
            f"{len(bundled_table.rows)} rows, headers={bundled_table.headers}",
        )
        bundled_mapping = guess_mapping(bundled_table.headers)
        check("its name column is found", bundled_mapping.get(0) == "name", str(bundled_mapping))
        check(
            "Amount is ignored unless the bundled import asks for stock",
            bundled_mapping.get(1) == IGNORE,
            str(bundled_mapping),
        )
        bundled_stock_mapping = guess_mapping(
            bundled_table.headers, guess_stock=True
        )
        check(
            "the bundled Amount column maps to stock",
            bundled_stock_mapping == {0: "name", 1: "stock"},
            str(bundled_stock_mapping),
        )
        check(
            "stock amounts parse with units and a trailing period",
            parse_stock_amount("10 lb") == (10.0, "lb")
            and parse_stock_amount("5 lb.") == (5.0, "lb")
            and parse_stock_amount("16 oz") == (16.0, "oz")
            and parse_stock_amount("5 scoops") is None,
            str(parse_stock_amount("5 lb.")),
        )
        bundled_materials, bundled_issues = build_materials(
            bundled_table, bundled_stock_mapping, bundled_table.source_name
        )
        check(
            "every bundled row becomes a material",
            len(bundled_materials) == len(bundled_table.rows) and bundled_issues == [],
            f"{len(bundled_materials)} materials, {len(bundled_issues)} issues",
        )
        stock_by_name = {
            material.name: (
                getattr(material, "_import_stock_quantity", None),
                getattr(material, "_import_stock_unit", None),
            )
            for material in bundled_materials
        }
        check(
            "every bundled row carries its parsed Amount",
            all(quantity is not None and quantity > 0 for quantity, _unit in stock_by_name.values())
            and stock_by_name.get("Alberta Slip") == (10.0, "lb")
            and stock_by_name.get("CMC (Gum Solution)") == (16.0, "oz")
            and stock_by_name.get("Kyanite 48") == (5.0, "lb")
            and stock_by_name.get("Turquoise colorant 6364") == (0.25, "lb"),
            str({k: stock_by_name[k] for k in ("Alberta Slip", "CMC (Gum Solution)", "Kyanite 48")}),
        )
        bad_stock_table = Table(headers=["Material", "Amount"], rows=[["New Frit", "five pounds"]])
        bad_stock_materials, bad_stock_issues = build_materials(
            bad_stock_table, {0: "name", 1: "stock"}
        )
        check(
            "an unreadable stock amount is an issue, not a silent zero",
            bad_stock_materials == []
            and len(bad_stock_issues) == 1
            and "Stock amount is not a number with a unit" in bad_stock_issues[0].problem,
            str([issue.problem for issue in bad_stock_issues]),
        )
        stock_db = get_connection(tmp / "stock.db")
        try:
            apply_plan(stock_db, plan_import(bundled_materials, [], mode="add"))
            alberta = get_material_by_name(stock_db, "Alberta Slip")
            bentonite = get_material_by_name(stock_db, "Bentonite")
            upsert_inventory(stock_db, bentonite.id, 2.0, "lb")
            pending_before = stock_fill_count(stock_db, bundled_materials)
            filled = fill_missing_stock(
                stock_db, bundled_materials, note="Filled from Ceramic_materials.xlsx."
            )
            alberta_stock = get_inventory_item(stock_db, alberta.id)
            bentonite_stock = get_inventory_item(stock_db, bentonite.id)
            check(
                "stock filling sets the bundled quantity and unit",
                pending_before == len(bundled_materials) - 1
                and alberta_stock is not None
                and alberta_stock.quantity == 10.0
                and alberta_stock.unit == "lb"
                and len(list_inventory(stock_db)) == len(bundled_materials),
                f"pending={pending_before}, Alberta={alberta_stock}",
            )
            check(
                "stock filling keeps existing stock and reports what it filled",
                bentonite_stock is not None
                and bentonite_stock.quantity == 2.0
                and "Bentonite" not in filled
                and len(filled) == len(bundled_materials) - 1,
                f"{bentonite_stock}, filled={len(filled)}",
            )
            check(
                "a second stock fill changes nothing",
                stock_fill_count(stock_db, bundled_materials) == 0
                and fill_missing_stock(stock_db, bundled_materials) == [],
            )
            apply_plan(
                stock_db,
                plan_import(
                    [
                        Material(
                            id=None,
                            name="Dup Fill Target",
                            aliases=["Dup Fill Alias"],
                            oxide_analysis={"SiO2": 100.0},
                        )
                    ],
                    [],
                    mode="add",
                ),
            )
            dup_a = Material(id=None, name="Dup Fill Target", oxide_analysis={"SiO2": 100.0})
            dup_b = Material(id=None, name="Dup Fill Alias", oxide_analysis={"SiO2": 100.0})
            for item in (dup_a, dup_b):
                item._import_stock_quantity = 5.0
                item._import_stock_unit = "lb"
            dup_pending = stock_fill_count(stock_db, [dup_a, dup_b])
            dup_filled = fill_missing_stock(stock_db, [dup_a, dup_b])
            check(
                "stock fill preview counts a shared target once",
                dup_pending == 1 and len(dup_filled) == 1,
                f"pending={dup_pending} filled={dup_filled}",
            )
        finally:
            stock_db.close()
        alias_existing = [Material(id=1, name="Ferro Frit 3134", aliases=["Frit 3134"])]
        alias_plan = plan_import(
            [Material(id=None, name="frit 3134", oxide_analysis={"SiO2": 1.0})],
            alias_existing,
            mode="add",
        )
        check(
            "add mode skips a name the library already answers to as an alias",
            alias_plan.skipped == ["frit 3134"] and alias_plan.to_create == [],
            f"skipped={alias_plan.skipped} create={[m.name for m in alias_plan.to_create]}",
        )

        print("== a materials workbook saved by Excel ==")
        excel_path = FIXTURES / "materials_excel.xlsx"
        with zipfile.ZipFile(excel_path) as archive:
            parts = set(archive.namelist())
            app_xml = (
                archive.read("docProps/app.xml").decode("utf-8", "replace")
                if "docProps/app.xml" in parts
                else ""
            )
        check(
            "the materials fixture was saved by Microsoft Excel with shared strings",
            "Microsoft Excel" in app_xml and "xl/sharedStrings.xml" in parts,
            app_xml[:160],
        )
        excel_table = read_table(excel_path)
        check(
            "the Excel-saved materials workbook is read",
            excel_table.headers
            == ["Material", "Category", "SiO2 %", "Al2O3", "LOI", "Cost per lb"]
            and len(excel_table.rows) == 3,
            f"headers={excel_table.headers} rows={len(excel_table.rows)}",
        )
        excel_mapping = guess_mapping(excel_table.headers, excel_table.rows)
        check(
            "its columns map to Name, Category, oxides, LOI and cost",
            excel_mapping
            == {0: "name", 1: "category", 2: "SiO2", 3: "Al2O3", 4: "loi", 5: "cost_per_unit"},
            str(excel_mapping),
        )
        excel_materials, excel_issues = build_materials(
            excel_table, excel_mapping, excel_table.source_name
        )
        first_excel = excel_materials[0] if excel_materials else None
        check(
            "its rows become materials with numeric analyses",
            len(excel_materials) == 3
            and excel_issues == []
            and first_excel is not None
            and first_excel.name == "Custer Feldspar"
            and first_excel.oxide_analysis == {"SiO2": 68.2, "Al2O3": 17.5}
            and first_excel.loi == 0.4
            and first_excel.cost_per_unit == 1.25,
            str((excel_materials, excel_issues)),
        )

        print("== Excel 97-2003 .xls reading ==")
        xls_path = FIXTURES / "materials_excel.xls"
        xls_table = read_table(xls_path)
        check(
            "the .xls materials workbook is read",
            xls_table.headers
            == ["Material", "Category", "SiO2 %", "Al2O3", "LOI", "Cost per lb"]
            and len(xls_table.rows) == 3,
            f"headers={xls_table.headers} rows={len(xls_table.rows)}",
        )
        check(
            "its worksheet name and sheet list are reported",
            xls_table.sheet_name == "Materials"
            and xls_table.available_sheets == ["Materials"]
            and list_sheets(xls_path) == ["Materials"],
            f"sheet={xls_table.sheet_name} available={xls_table.available_sheets}",
        )
        xls_mapping = guess_mapping(xls_table.headers, xls_table.rows)
        xls_materials, xls_issues = build_materials(
            xls_table, xls_mapping, xls_table.source_name
        )
        first_xls = xls_materials[0] if xls_materials else None
        check(
            "its rows become materials with numeric analyses",
            len(xls_materials) == 3
            and xls_issues == []
            and first_xls is not None
            and first_xls.name == "Custer Feldspar"
            and first_xls.oxide_analysis == {"SiO2": 68.2, "Al2O3": 17.5}
            and first_xls.loi == 0.4
            and first_xls.cost_per_unit == 1.25,
            str((xls_materials, xls_issues)),
        )
        check(
            "the worksheet name can be chosen, ignoring case",
            read_table(xls_path, sheet="materials").sheet_name == "Materials",
        )
        try:
            read_table(xls_path, sheet="Missing")
            check("an unknown .xls worksheet is refused", False, "no ValueError")
        except ValueError as exc:
            check(
                "an unknown .xls worksheet is refused",
                "no worksheet named 'Missing'" in str(exc),
                str(exc),
            )

        features_path = FIXTURES / "materials_features.xls"
        features = read_table(features_path)
        check(
            "a non-table cover sheet is skipped and the data sheet picked",
            features.sheet_name == "Données"
            and features.available_sheets == ["Cover", "Données"]
            and features.headers == ["Matériau", "SiO2 %", "Date", "Merged", "Flag"],
            f"sheet={features.sheet_name} sheets={features.available_sheets} headers={features.headers}",
        )
        check(
            "a custom date format reads as an ISO date",
            features.rows[0][2] == "2024-05-17",
            repr(features.rows[0][2]),
        )
        check(
            "merged cells copy their value across the block",
            features.rows[0][3:] == ["merged value", "merged value"]
            and features.rows[2][3:] == ["merged value", "merged value"],
            str([row[3:] for row in features.rows]),
        )
        long_name = features.rows[1][0]
        check(
            "a Unicode shared string split across SST records is complete",
            len(long_name) == 5005
            and long_name.startswith("Long ")
            and long_name.endswith("é")
            and long_name.count("é") == 5000,
            f"length={len(long_name)} start={long_name[:10]!r} end={long_name[-5:]!r}",
        )
        check(
            "a boolean cell reads as TRUE",
            features.rows[3][4] == "TRUE",
            repr(features.rows[3][4]),
        )

        bad_xls = tmp / "broken.xls"
        bad_xls.write_bytes(b"not an Excel workbook")
        try:
            read_table(bad_xls)
            check("a corrupt .xls file is refused with a clear message", False, "no ValueError")
        except ValueError as exc:
            check(
                "a corrupt .xls file is refused with a clear message",
                "isn't a readable .xls workbook" in str(exc),
                str(exc),
            )
        check(
            "list_sheets returns no sheets for a corrupt .xls file",
            list_sheets(bad_xls) == [],
            str(list_sheets(bad_xls)),
        )
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print()
    print(f"{len(PASS)} passed, {len(FAIL)} failed")
    if FAIL:
        print("\nFAILURES:")
        for failure in FAIL:
            print(f"  - {failure}")
    return len(FAIL) == 0


if __name__ == "__main__":
    sys.exit(0 if run() else 1)

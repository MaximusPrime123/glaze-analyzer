"""
Export module validation suite (core/export.py).

Covers the pure half of the bench-sheet feature: turning stored amounts into
grams to weigh, and rendering that as CSV text and as a self-contained HTML
document. The Qt side (File -> Export recipe sheet...) is covered by
tests/verify_ui_write_handlers.py; nothing here needs a database.

Run: python tests/verify_export.py
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.buckets import Bucket
from core.chemistry.umf import compute_umf
from core.export import (
    ComparisonChart,
    ComparisonTable,
    bench_sheet_html,
    bench_sheet_rows,
    base_grams,
    comparison_sheet_html,
    recipe_csv,
    total_grams,
)
from core.layering import TOP_FIRST, LayeredChemistry, layer_shares
from core.print_html import pad_cells
from core.models import FiringTest, Material, Recipe, RecipeItem
from core.specific_gravity import (
    DEFAULT_DRY_MATERIAL_SG,
    DEFAULT_TARGET_SG,
    water_to_add_for_target_sg,
)

PASS: list[str] = []
FAIL: list[str] = []


def check(name: str, condition: bool, detail: str = ""):
    if condition:
        PASS.append(name)
    else:
        FAIL.append(f"{name}" + (f" -- {detail}" if detail else ""))


def make_material(id_, name: str) -> Material:
    return Material(id=id_, name=name)


def make_item(
    material_id: int,
    amount: float,
    unit: str = "percent",
    addition: bool = False,
    material_name: str | None = None,
) -> RecipeItem:
    return RecipeItem(
        id=None,
        recipe_id=1,
        material_id=material_id,
        amount=amount,
        amount_unit=unit,
        is_addition=addition,
        material_name=material_name,
    )


def make_recipe(
    items: list[RecipeItem],
    name: str = "Cone 6 Clear",
    cone: str | None = "cone 6",
    notes: str = "",
    unit: str = "percent",
    batch: float = 1000.0,
    batch_unit: str = "g",
) -> Recipe:
    return Recipe(
        id=1,
        name=name,
        target_cone=cone,
        notes=notes,
        items=items,
        amount_unit=unit,
        batch_weight=batch,
        batch_weight_unit=batch_unit,
    )


def run() -> bool:
    materials = {
        1: make_material(1, "Custer Feldspar"),
        2: make_material(2, "EPK Kaolin"),
        3: make_material(3, "Silica"),
        4: make_material(4, "Cobalt Oxide"),
    }

    # ===================================================================
    # bench_sheet_rows: amounts -> grams
    # ===================================================================
    print("== bench_sheet_rows ==")

    percent_recipe = make_recipe(
        [
            make_item(1, 40.0),
            make_item(2, 20.0),
            make_item(3, 40.0),
            make_item(4, 2.0, addition=True),
        ],
        notes="Base clear",
        batch=2000.0,
    )
    rows = bench_sheet_rows(percent_recipe, materials, 2000.0)
    by_name = {row.material_name: row for row in rows}

    check("percent row weight is its percentage of the batch", by_name["Custer Feldspar"].weight_g == 800.0)
    check("a 2% addition on a 2000 g batch weighs 40 g", by_name["Cobalt Oxide"].weight_g == 40.0)
    check("additions are flagged", by_name["Cobalt Oxide"].is_addition is True)
    check("base materials are not flagged as additions", by_name["EPK Kaolin"].is_addition is False)
    check("additions sort after the base materials", rows[-1].material_name == "Cobalt Oxide")
    check("base materials sort heaviest first", [r.material_name for r in rows[:3]] == ["Custer Feldspar", "Silica", "EPK Kaolin"])
    check("base_grams sums only the base materials", base_grams(rows) == 2000.0, str(base_grams(rows)))
    check("total_grams includes the additions", total_grams(rows) == 2040.0)

    grams_recipe = make_recipe(
        [make_item(1, 500.0, unit="grams"), make_item(2, 250.0, unit="grams")],
        unit="grams",
        batch=None,
    )
    grams_rows = bench_sheet_rows(grams_recipe, materials, None)
    check(
        "a grams recipe weighs exactly its stored amounts",
        [row.weight_g for row in grams_rows] == [500.0, 250.0],
        str([row.weight_g for row in grams_rows]),
    )
    check("a grams recipe with no batch size does not divide by zero", total_grams(grams_rows) == 750.0)

    zero_batch_rows = bench_sheet_rows(percent_recipe, materials, 0.0)
    check(
        "a percent recipe with a zero batch weighs zero, not an error",
        all(row.weight_g == 0.0 for row in zero_batch_rows),
    )

    unknown_material_item = make_item(99, 10.0, material_name="Mystery Frit")
    unnamed_item = make_item(98, 5.0)
    fallback_rows = bench_sheet_rows(make_recipe([unknown_material_item, unnamed_item]), materials, 1000.0)
    fallback_by_name = {row.material_name: row for row in fallback_rows}
    check("an unknown material falls back to the item's stored name", "Mystery Frit" in fallback_by_name)
    check("an item with no name at all is labelled by its id", "Material 98" in fallback_by_name)

    # ===================================================================
    # recipe_csv
    # ===================================================================
    print("== recipe_csv ==")

    csv_text = recipe_csv(rows)
    csv_lines = [line for line in csv_text.splitlines() if line]
    check(
        "the CSV header is stable",
        csv_lines[0] == "material,amount,amount_unit,weight_g,addition",
        csv_lines[0],
    )
    check("the CSV has a row per material", len(csv_lines) == 1 + len(rows) + 1)
    check("the CSV ends with the batch total", csv_lines[-1] == "total_g,2040", csv_lines[-1])
    check("an addition is marked in the CSV", any(line.endswith(",1") for line in csv_lines))
    check(
        "the CSV carries the grams to weigh",
        "Custer Feldspar,40,percent,800,0" in csv_lines,
        str([line for line in csv_lines if line.startswith("Custer")]),
    )

    comma_recipe = make_recipe([make_item(5, 50.0, material_name="Frit, leadless")])
    comma_csv = recipe_csv(bench_sheet_rows(comma_recipe, {}, 1000.0))
    check("a material name with a comma is quoted, not split", '"Frit, leadless",50,percent,500,0' in comma_csv)

    # ===================================================================
    # bench_sheet_html
    # ===================================================================
    print("== bench_sheet_html ==")

    firings = [
        FiringTest(
            id=1,
            recipe_id=1,
            date_fired="2026-03-01",
            cone_fired="6",
            surface_result="Glossy",
            defects=["Crazing"],
            clay_body_id=7,
            application="Dip",
            coats=2,
        )
    ]
    doc = bench_sheet_html(
        make_recipe(
            [make_item(1, 40.0), make_item(2, 60.0)],
            name="Clear <b>Base</b>",
            notes="Don't add <script>alert('x')</script>",
            batch=2000.0,
        ),
        rows,
        firings,
        {7: "B-Mix 5"},
    )
    check("the document is a complete HTML page", doc.startswith("<!DOCTYPE html>") and doc.rstrip().endswith("</html>"))
    check("the recipe name appears (escaped)", "Clear &lt;b&gt;Base&lt;/b&gt;" in doc)
    check("a note containing markup is escaped, not rendered", "<script>" not in doc and "&lt;script&gt;" in doc)
    check("the sheet shows the grams to weigh", "800.00 g" in doc)
    check("the sheet shows the batch as entered", "2000 g" in doc)
    check("the firing history names the clay body", "B-Mix 5" in doc)
    check("the firing history shows the defects", "Crazing" in doc)
    check("the firing history shows how it was applied", "Dip (2 coats)" in doc)

    sheet_water = water_to_add_for_target_sg(
        total_grams(rows), DEFAULT_TARGET_SG, DEFAULT_DRY_MATERIAL_SG
    )
    check(
        "the sheet lists water to add after the dry materials",
        "Water to add" in doc
        and sheet_water is not None
        and f"{sheet_water:,.1f} g" in doc
        and doc.index("Water to add") > doc.index("Custer Feldspar"),
        str(sheet_water),
    )
    check(
        "the water estimate names the SG and dry-material SG it uses",
        "default target SG 1.45" in doc and "dry-material SG of 2.5" in doc,
    )
    bucket_rows = bench_sheet_rows(percent_recipe, materials, 2000.0)
    bucket_doc = bench_sheet_html(
        percent_recipe, bucket_rows, bucket=Bucket(specific_gravity=1.42)
    )
    bucket_water = water_to_add_for_target_sg(
        total_grams(bucket_rows), 1.42, DEFAULT_DRY_MATERIAL_SG
    )
    check(
        "a bucket's recorded SG sets the sheet's water estimate",
        bucket_water is not None
        and f"{bucket_water:,.1f} g" in bucket_doc
        and "recorded SG 1.42" in bucket_doc,
        str(bucket_water),
    )
    dry_recipe = make_recipe([make_item(1, 40.0), make_item(2, 60.0)], batch=2000.0)
    dry_recipe.dry_material_sg = 2.0
    dry_doc = bench_sheet_html(dry_recipe, rows)
    dry_water = water_to_add_for_target_sg(total_grams(rows), DEFAULT_TARGET_SG, 2.0)
    check(
        "a recipe's saved dry-material SG sets the sheet's water estimate",
        dry_water is not None
        and f"{dry_water:,.1f} g" in dry_doc
        and f"{sheet_water:,.1f} g" not in dry_doc,
        f"{dry_water} vs {sheet_water}",
    )
    check(
        "the sheet names the recipe's dry-material SG when it is saved",
        "this recipe's dry-material SG of 2" in dry_doc and "average dry-material SG" not in dry_doc,
    )
    target_bucket = Bucket(specific_gravity=1.42, target_sg=1.50)
    target_doc = bench_sheet_html(percent_recipe, bucket_rows, bucket=target_bucket)
    target_water = water_to_add_for_target_sg(
        total_grams(bucket_rows), 1.50, DEFAULT_DRY_MATERIAL_SG
    )
    check(
        "a bucket's target SG sets the sheet's water estimate before its measured SG",
        target_water is not None
        and f"{target_water:,.1f} g" in target_doc
        and f"{bucket_water:,.1f} g" not in target_doc,
        f"{target_water} vs {bucket_water}",
    )
    check(
        "the sheet note names the bucket's target SG",
        "target SG 1.5" in target_doc,
    )
    check(
        "a recipe with no materials gets no water row",
        "Water to add" not in bench_sheet_html(percent_recipe, []),
    )
    limit_doc = bench_sheet_html(
        dry_recipe, bucket_rows, bucket=Bucket(specific_gravity=1.42, target_sg=2.0)
    )
    check(
        "a target SG at or above the recipe's dry-material SG shows the limit note",
        "Water to add" not in limit_doc
        and "Target SG must be below the dry-material SG 2." in limit_doc,
        "limit note missing" if "Target SG must be below the dry-material SG 2." not in limit_doc else "ok",
    )

    no_firings_doc = bench_sheet_html(percent_recipe, rows)
    check("a recipe with no firings says so", "No test firings logged yet." in no_firings_doc)

    clear_material = Material(
        id=10,
        name="Clear Base",
        oxide_analysis={"SiO2": 71.4, "Al2O3": 15.8, "K2O": 8.7, "Na2O": 3.0, "CaO": 0.3},
    )
    layered = LayeredChemistry(
        base_name="Clear Base",
        top_name="Iron <b>Tenmoku</b>",
        base_coats=2,
        top_coats=1,
        order=TOP_FIRST,
        shares=layer_shares(2, 1),
        umf=compute_umf([(clear_material, 100.0)]),
    )
    layered_doc = bench_sheet_html(
        make_recipe([make_item(1, 40.0), make_item(2, 60.0)], name="Clear Base", batch=2000.0),
        rows,
        firings,
        {7: "B-Mix 5"},
        {1: layered},
    )
    check("a layered firing gets its own section", "Layered tiles" in layered_doc)
    check(
        "the section names both glazes, escaped",
        "Clear Base" in layered_doc and "Iron &lt;b&gt;Tenmoku&lt;/b&gt;" in layered_doc,
    )
    check("it prints the coats", "2 base / 1 top" in layered_doc)
    check(
        "it prints the application order",
        "Top glaze first (base glaze over it)" in layered_doc,
    )
    check(
        "it prints the combined chemistry",
        "Si:Al" in layered_doc and "SiO2" in layered_doc,
    )
    check(
        "the chemistry prints below the table, not in a column",
        "<td colspan" not in layered_doc
        and layered_doc.index("Combined chemistry") > layered_doc.rindex("</table>"),
    )
    check(
        "the tables do not collapse their cell borders",
        "border-collapse:" not in layered_doc and "border-spacing: 0" in layered_doc,
    )
    check(
        "each cell ends with a no-break space for column spacing",
        "</td>" not in layered_doc.replace("&nbsp;</td>", "") and "&nbsp;</th>" in layered_doc,
    )
    check(
        "the sheet uses no rem sizes, which Qt ignores",
        not re.search(r"\d(?:\.\d+)?rem\b", layered_doc),
    )
    check(
        "the cell-spacing helper pads every cell",
        pad_cells("<td>a</td><th>b</th>") == "<td>a&nbsp;</td><th>b&nbsp;</th>",
    )
    from core.chemistry.summary import summary_line

    line = summary_line(
        {"si_al": 8.551, "coe_x10_7": 62.5, "durability_zone": "Durable"}
    )
    check(
        "the chemistry line names Si:Al, COE and durability",
        "Si:Al 8.55 : 1" in line and "COE 62.5" in line and "Durable" in line,
        line,
    )
    check("an empty chemistry summary gives no line", summary_line({}) == "")
    with_chem = bench_sheet_html(
        make_recipe([make_item(1, 100.0)]), rows, chemistry="Si:Al 8.55 : 1"
    )
    check(
        "the bench sheet prints a chemistry line when given",
        "class='chemistry'" in with_chem and "Si:Al 8.55" in with_chem,
    )
    check(
        "the bench sheet has no chemistry line without one",
        "class='chemistry'" not in doc,
    )
    with_photo = bench_sheet_html(
        make_recipe([make_item(1, 100.0)]), rows, photo_path="C:/photos/tile.png"
    )
    check(
        "the bench sheet shows a tile photo when given",
        "<img" in with_photo and "width='200'" in with_photo and "tile.png" in with_photo,
    )
    check(
        "the tile photo has a caption row of its own",
        "<table class='photo'" in with_photo and "photo-label" in with_photo,
    )
    check("the bench sheet has no photo block without one", "class='photo'" not in doc)

    from core.export import recipe_book_contents_html, recipe_book_cover_html

    cover = recipe_book_cover_html("Studio book", 2, generated="2026-12-10")
    check(
        "the book cover names its title, count and date",
        "Studio book" in cover and "2 recipes" in cover and "2026-12-10" in cover,
    )
    check(
        "the book cover does not list the recipes",
        "<li" not in cover and "<ol" not in cover,
    )
    check(
        "a book of one recipe says recipe, not recipes",
        "1 recipe \u00b7" in recipe_book_cover_html("Book", 1, generated="2026-12-10"),
    )
    check(
        "the book cover escapes its title",
        "&lt;Unsafe&gt;" in recipe_book_cover_html("<Unsafe>", 3),
    )
    contents = recipe_book_contents_html([("Celadon", 3), ("Shino", 5)])
    check(
        "the book contents lists each recipe with its page",
        "Celadon" in contents and "Shino" in contents
        and ">3" in contents and ">5" in contents,
    )
    check(
        "the book contents escapes recipe names",
        "&lt;Unsafe&gt;" in recipe_book_contents_html([("<Unsafe>", 4)]),
    )
    check(
        "an empty contents page says so",
        "No recipes." in recipe_book_contents_html([]),
    )
    check("a sheet without layer details has no layered section", "Layered tiles" not in doc)

    empty_doc = bench_sheet_html(make_recipe([]), [])
    check("an empty recipe still renders a usable sheet", "No materials in this recipe." in empty_doc)

    # A body wider than the Letter text area clips at the right edge. The
    # writer paints inside 12 mm margins, so the area is 215.9 - 24 mm.
    from core.test_report import physical_test_report_html

    def body_width_pt(page: str) -> float:
        match = re.search(r"max-width:\s*([\d.]+)pt", page)
        return float(match.group(1)) if match else 0.0

    letter_text_area_pt = (215.9 - 24) * 72 / 25.4
    for label, page in (
        ("bench sheet", doc),
        ("test report", physical_test_report_html(make_recipe([make_item(1, 100.0)]), [])),
    ):
        width = body_width_pt(page)
        check(
            f"the {label} body width fits inside a Letter text area",
            0 < width <= letter_text_area_pt,
            f"{width:.1f}pt vs {letter_text_area_pt:.1f}pt",
        )

    # ===================================================================
    # comparison_sheet_html charts
    # ===================================================================
    print("== comparison_sheet_html charts ==")

    tables = [
        ComparisonTable(
            title="Glaze materials",
            columns=["Clear A", "Clear B"],
            rows=[("Silica", "40 % = 400 g", "50 % = 500 g")],
        )
    ]
    plain_sheet = comparison_sheet_html(tables, subtitle="2 recipes")
    check(
        "a sheet without charts embeds no picture and adds no chart section",
        "<img" not in plain_sheet and "Stull chart" not in plain_sheet
        and "class='charts'" not in plain_sheet,
    )
    charts = [
        ComparisonChart(
            title="Stull chart",
            columns=["Clear <b>A</b>", "Clear B"],
            images=[
                ("data:image/png;base64,AAAA", "SiO2 3.50 <x>"),
                ("data:image/png;base64,BBBB", "No data"),
            ],
        )
    ]
    chart_sheet = comparison_sheet_html(tables, subtitle="2 recipes", charts=charts)
    check(
        "a chart section has its own heading and chart table",
        "<h2>Stull chart</h2>" in chart_sheet and "<table class='charts'>" in chart_sheet,
    )
    check(
        "the chart columns use the recipe names, escaped",
        "Clear &lt;b&gt;A&lt;/b&gt;" in chart_sheet and "<b>A</b>" not in chart_sheet,
    )
    check(
        "each chart image is embedded in the page",
        chart_sheet.count("<img") == 2
        and "data:image/png;base64,AAAA" in chart_sheet
        and "data:image/png;base64,BBBB" in chart_sheet,
    )
    check(
        "each image has a print size that fits its column",
        chart_sheet.count("width='240' height='220'") == 2,
        str(chart_sheet.count("width='240' height='220'")),
    )
    check(
        "the chart caption is escaped like the rest of the sheet",
        "SiO2 3.50 &lt;x&gt;" in chart_sheet and "<x>" not in chart_sheet,
    )
    check(
        "the sheet styles the chart captions",
        ".caption" in chart_sheet and "class='caption'" in chart_sheet,
    )
    empty_chart = ComparisonChart(title="Stull chart", columns=[], images=[])
    check(
        "a chart with no pictures adds no section",
        "Stull chart" not in comparison_sheet_html(tables, charts=[empty_chart]),
    )

    # ===================================================================
    # Report
    # ===================================================================
    print()
    print(f"{len(PASS)} passed, {len(FAIL)} failed")
    if FAIL:
        print("\nFAILURES:")
        for failure in FAIL:
            print(f"  - {failure}")
    return len(FAIL) == 0


if __name__ == "__main__":
    sys.exit(0 if run() else 1)

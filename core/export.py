"""
Recipe export: a printable bench sheet (HTML) and a plain CSV of the weights.

Pure functions over the dataclasses in core.models -- no Qt, no file I/O and
no database access, so both the desktop app and any future REST front end can
use them. The caller does the writing (and asks the user where to put it) and
is responsible for converting the recipe's batch weight to grams before
calling bench_sheet_rows().

Why HTML rather than a PDF: every desktop has a browser, "print to PDF" is one
menu item away in it, and generating HTML needs no new dependency. The document
is self-contained (inline CSS, no external resources), so saving it and
opening it later -- or emailing it to a studio mate -- shows the same thing.
"""

from __future__ import annotations

import csv
import html
import io
from dataclasses import dataclass
from datetime import date
from typing import Optional

from core.buckets import bucket_sheet_label
from core.layering import LAYER_ORDER_LABELS, layer_chemistry_text, layer_coats_text
from core.print_html import pad_cells
from core.specific_gravity import (
    DEFAULT_DRY_MATERIAL_SG,
    DEFAULT_TARGET_SG,
    target_sg_limit_note,
    water_to_add_for_target_sg,
)

# Amount units are the same two the schema allows (recipe_items.amount_unit).
PERCENT = "percent"
GRAMS = "grams"


@dataclass(frozen=True)
class BenchSheetRow:
    """One material line as it appears on the bench sheet."""

    material_name: str
    amount: float  # as stored: percent for a percent recipe, grams for a grams one
    amount_unit: str  # 'percent' or 'grams'
    weight_g: float  # grams to weigh out for this batch
    is_addition: bool


def _row_unit(item, recipe) -> str:
    """The unit the item's amount is stored under.

    Rows carry their own unit (the schema allows a mixed recipe even though
    the editor normalizes), and a row with no unit falls back to the recipe's.
    """
    unit = getattr(item, "amount_unit", None) or getattr(recipe, "amount_unit", None)
    return unit if unit in (PERCENT, GRAMS) else PERCENT


def bench_sheet_rows(recipe, materials_by_id: dict, batch_weight_g: Optional[float]) -> list[BenchSheetRow]:
    """Weigh-out rows for `recipe`, in the order they read on a bench sheet.

    A percent row's weight is `amount%` of `batch_weight_g`; a grams row's
    weight is its stored amount (batch size is just the recipe total there).
    Additions are computed by the same rule as base materials -- they are
    still part of what gets weighed -- but sorted last and flagged, because
    they go in on top of the base glaze.

    `materials_by_id` maps material id -> Material for display names; an
    unknown id falls back to the item's own material_name, then to the id.
    """
    batch = float(batch_weight_g or 0.0)
    rows: list[BenchSheetRow] = []
    for item in recipe.items:
        material = (materials_by_id or {}).get(item.material_id)
        name = (
            getattr(material, "name", None)
            or getattr(item, "material_name", None)
            or f"Material {item.material_id}"
        )
        unit = _row_unit(item, recipe)
        if unit == GRAMS:
            weight_g = float(item.amount)
        else:
            weight_g = (float(item.amount) / 100.0) * batch
        rows.append(
            BenchSheetRow(
                material_name=name,
                amount=float(item.amount),
                amount_unit=unit,
                weight_g=round(weight_g, 2),
                is_addition=bool(getattr(item, "is_addition", False)),
            )
        )
    # Base materials first (heaviest first, the way a bench sheet is mixed),
    # additions last where they are easy to spot.
    rows.sort(key=lambda row: (row.is_addition, -row.weight_g, row.material_name.lower()))
    return rows


def base_grams(rows: list[BenchSheetRow]) -> float:
    """Total grams of the base glaze, excluding additions."""
    return round(sum(row.weight_g for row in rows if not row.is_addition), 2)


def total_grams(rows: list[BenchSheetRow]) -> float:
    """Total grams including additions."""
    return round(sum(row.weight_g for row in rows), 2)


def _firing_cell(value) -> str:
    return html.escape(str(value)) if value not in (None, "") else "—"


def bench_sheet_html(
    recipe,
    rows: list[BenchSheetRow],
    firing_tests: Optional[list] = None,
    clay_body_names: Optional[dict] = None,
    layer_details: Optional[dict] = None,
    chemistry: str = "",
    photo_path: Optional[str] = None,
    bucket=None,
    hazards=None,
) -> str:
    """A complete, print-friendly HTML bench sheet for `recipe`.

    Prints the recipe's own fields (name, cone, batch as entered), every
    material with its stored amount and the grams to weigh, the notes, and the
    test-firing history. When the recipe has dry materials it adds a Water to
    add row, estimated for the bucket's target SG when set, otherwise its
    recorded SG, otherwise DEFAULT_TARGET_SG, at the recipe's saved
    dry-material SG when set (otherwise DEFAULT_DRY_MATERIAL_SG). When the
    target SG is at or above the dry-material SG it prints a limit note
    instead of the row. Every
    user-supplied string is escaped, so a note or material name containing
    markup is shown as text rather than rendered.

    `layer_details` maps a firing test id to a core.layering.LayeredChemistry,
    so a fired layered tile prints its two glazes, coats, order and combined
    chemistry beside the rest of the recipe. `chemistry` is one     already-formatted line (core.chemistry.summary.summary_line). The caller builds
    both; this module stays free of database access. `photo_path` is one
    already-resolved image file for the fired tile, shown below the firings.

    `bucket` is the recipe's newest core.buckets.Bucket, when there is one.
    Its specific gravity and amount left print in the header block, so the
    sheet carries the same numbers as the bucket it was mixed for. A missing
    value prints nothing rather than a zero.

    `hazards` is a list of core.hazards.FlaggedMaterial. Each one prints in a
    Safety table with its care line, and the table says the flags come from
    names, not from an SDS.
    """
    firing_tests = firing_tests or []
    clay_body_names = clay_body_names or {}
    layer_details = layer_details or {}
    tags = str(recipe.tags or "").strip()

    name = html.escape(str(recipe.name or "Untitled recipe"))
    cone = html.escape(str(recipe.target_cone)) if recipe.target_cone else "—"
    batch_as_entered = f"{float(recipe.batch_weight):g} {html.escape(str(recipe.batch_weight_unit or 'g'))}"
    if getattr(recipe, "amount_unit", PERCENT) == GRAMS:
        batch_as_entered += " (recipe saved in grams)"

    material_rows = []
    for row in rows:
        unit_label = f"{row.amount:g} %" if row.amount_unit == PERCENT else f"{row.amount:g} g"
        material_rows.append(
            "<tr>"
            f"<td>{html.escape(row.material_name)}"
            + (" <span class='tag'>addition</span>" if row.is_addition else "")
            + "</td>"
            f"<td class='num'>{unit_label}</td>"
            f"<td class='num'>{row.weight_g:,.2f} g</td>"
            "</tr>"
        )
    bucket_sg = getattr(bucket, "specific_gravity", None)
    bucket_target_sg = getattr(bucket, "target_sg", None)
    if bucket_target_sg is not None:
        target_sg = float(bucket_target_sg)
        sg_source = "this bucket's target SG"
    elif bucket_sg is not None:
        target_sg = float(bucket_sg)
        sg_source = "this bucket's SG"
    else:
        target_sg = DEFAULT_TARGET_SG
        sg_source = "the default target SG"
    recipe_dry_sg = getattr(recipe, "dry_material_sg", None)
    dry_material_sg = (
        float(recipe_dry_sg) if recipe_dry_sg is not None else DEFAULT_DRY_MATERIAL_SG
    )
    dry_batch_g = total_grams(rows)
    water_g = water_to_add_for_target_sg(dry_batch_g, target_sg, dry_material_sg)
    if water_g is not None:
        material_rows.append(
            "<tr>"
            "<td>Water to add</td>"
            "<td class='num'>—</td>"
            f"<td class='num'>{water_g:,.1f} g</td>"
            "</tr>"
        )
    if not material_rows:
        material_rows.append("<tr><td colspan='3' class='empty'>No materials in this recipe.</td></tr>")
    water_note = ""
    if water_g is not None:
        if recipe_dry_sg is not None:
            dry_source = f"this recipe's dry-material SG of {dry_material_sg:g}"
        else:
            dry_source = f"an average dry-material SG of {dry_material_sg:g}"
        water_note = (
            f"<p class='chem'>Water to add is an estimate for {sg_source} {target_sg:g}, "
            f"at {dry_source}. "
            "Confirm with a weighed sample once mixed.</p>"
        )
    elif dry_batch_g > 0:
        limit_note = target_sg_limit_note(target_sg, dry_material_sg)
        if limit_note is not None:
            water_note = f"<p class='chem'>{limit_note}</p>"

    firing_rows = []
    for test in firing_tests:
        body = clay_body_names.get(getattr(test, "clay_body_id", None)) or "—"
        defects = ", ".join(getattr(test, "defects", []) or []) or "—"
        applied = getattr(test, "application", "") or ""
        coats = getattr(test, "coats", None)
        if coats:
            applied = f"{applied} ({coats} coats)".strip()
        firing_rows.append(
            "<tr>"
            f"<td>{_firing_cell(getattr(test, 'date_fired', None))}</td>"
            f"<td>{_firing_cell(getattr(test, 'cone_fired', None))}</td>"
            f"<td>{_firing_cell(body)}</td>"
            f"<td>{_firing_cell(getattr(test, 'surface_result', None))}</td>"
            f"<td>{_firing_cell(applied)}</td>"
            f"<td>{_firing_cell(defects)}</td>"
            "</tr>"
        )
    if not firing_rows:
        firing_rows.append("<tr><td colspan='6' class='empty'>No test firings logged yet.</td></tr>")

    layer_rows = []
    layer_chemistry = []
    for test in firing_tests:
        layered = layer_details.get(getattr(test, "id", None))
        if layered is None:
            continue
        layer_rows.append(
            "<tr>"
            f"<td>{_firing_cell(getattr(test, 'date_fired', None))}</td>"
            f"<td>{html.escape(layered.base_name)}</td>"
            f"<td>{html.escape(layered.top_name)}</td>"
            f"<td>{html.escape(layer_coats_text(layered))}</td>"
            f"<td>{html.escape(LAYER_ORDER_LABELS[layered.order])}</td>"
            "</tr>"
        )
        # Below the table, not in a column: six columns left the chemistry
        # too narrow to read, and a paragraph keeps the tile row short.
        layer_chemistry.append(
            "<p class='chem'><b>Combined chemistry \u00b7 "
            f"{_firing_cell(getattr(test, 'date_fired', None))}</b><br>"
            f"{html.escape(layer_chemistry_text(layered.umf))}</p>"
        )
    layered_section = ""
    if layer_rows:
        layered_section = f"""
<h2>Layered tiles</h2>
<table>
  <thead><tr><th>Date</th><th>Base glaze</th><th>Top glaze</th><th>Coats</th><th>Order</th></tr></thead>
  <tbody>
    {''.join(layer_rows)}
  </tbody>
</table>
{''.join(layer_chemistry)}
"""

    bucket_rows = ""
    if bucket is not None:
        # Name the bucket first: a glaze can have several, and a sheet that
        # does not say which one it came from cannot be matched to a bucket.
        bucket_rows += (
            "\n  <tr><td>Bucket</td>"
            f"<td><b>{html.escape(bucket_sheet_label(bucket))}</b></td></tr>"
        )
        if bucket.specific_gravity is not None:
            bucket_rows += (
                f"\n  <tr><td>Bucket SG</td>"
                f"<td><b>{float(bucket.specific_gravity):.2f}</b></td></tr>"
            )
        if bucket.grams_left is not None:
            bucket_rows += (
                f"\n  <tr><td>Left in bucket</td>"
                f"<td><b>{float(bucket.grams_left):,.0f} g</b></td></tr>"
            )

    hazard_rows = []
    for flag in hazards or []:
        hazard_rows.append(
            "<tr>"
            f"<td>{html.escape(flag.material_name)}</td>"
            f"<td>{html.escape(flag.hazard.label)}</td>"
            f"<td>{html.escape(flag.hazard.care)}</td>"
            "</tr>"
        )
    hazard_section = ""
    if hazard_rows:
        hazard_section = f"""
<h2>Safety</h2>
<table>
  <thead><tr><th>Material</th><th>Hazard</th><th>Care</th></tr></thead>
  <tbody>
    {''.join(hazard_rows)}
  </tbody>
</table>
<p class='chem'>Flags come from material names, not from a safety data sheet. Check the SDS for each material.</p>
"""

    notes = html.escape(str(recipe.notes or "")) or "—"
    tags_line = f"<div class='tags'>Tags: {html.escape(tags)}</div>" if tags else ""
    chemistry_line = (
        f"<div class='chemistry'>{html.escape(chemistry)}</div>" if chemistry else ""
    )
    photo_block = (
        "<table class='photo'><tr><td>"
        f"<img src='file:///{html.escape(photo_path)}' width='200'></td></tr>"
        "<tr><td class='photo-label'>Fired tile</td></tr></table>"
        if photo_path
        else ""
    )

    page = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>{name} — bench sheet</title>
<style>
  /* Sizes and spacing in pt, not rem: Qt's HTML subset ignores rem, which
     is why the PDF's table cells used to touch. No border-collapse either:
     Qt lays collapsed cells out with no padding, so the columns run together. */
  /* 540pt, not 552: a Letter page with 12 mm margins has a 543.9pt text
     area, and a wider body clips at the right edge. */
  body {{ font-family: Georgia, "Times New Roman", serif; color: #222; margin: 24pt auto; max-width: 540pt; }}
  h1 {{ font-size: 19pt; margin: 0 0 3pt; }}
  h2 {{ font-size: 11pt; text-transform: uppercase; letter-spacing: .08em; margin: 18pt 0 5pt; color: #555; }}
  table {{ width: 100%; border-spacing: 0; }}
  th, td {{ text-align: left; padding: 3pt 5pt; border-bottom: 1px solid #ddd; font-size: 10.5pt; }}
  th {{ border-bottom: 2px solid #888; font-size: 8.5pt; text-transform: uppercase; letter-spacing: .05em; }}
  td.num {{ text-align: right; white-space: nowrap; }}
  .meta td {{ border: none; padding: 1.5pt 6pt 1.5pt 0; }}
  .tag {{ background: #eee; border-radius: 6pt; padding: 0 4pt; font-size: 8pt; text-transform: uppercase; }}
  .tags {{ color: #555; font-size: 10pt; }}
  .empty {{ color: #777; font-style: italic; }}
  p.chem {{ color: #333; font-size: 10pt; margin: 6pt 0 0; }}
  .chemistry {{ color: #333; font-size: 10pt; margin: 6pt 0 0; }}
  .photo {{ margin: 8pt 0 0; border-spacing: 0; }}
  .photo td {{ padding: 0; border: none; }}
  .photo-label {{ color: #555; font-size: 10pt; padding-top: 10pt; }}
  .photo img {{ width: 200px; }}
  pre.notes {{ white-space: pre-wrap; font-family: inherit; margin: 0; }}
  /* Qt ignores @media print; these rules apply when a browser prints. */
  @media print {{ body {{ margin: 0; max-width: none; }} h2 {{ page-break-after: avoid; }} }}
</style>
</head>
<body>
<h1>{name}</h1>
<table class="meta">
  <tr><td>Target cone</td><td><b>{cone}</b></td></tr>
  <tr><td>Batch</td><td><b>{batch_as_entered}</b></td></tr>
  <tr><td>Base glaze</td><td><b>{base_grams(rows):,.2f} g</b></td></tr>
  <tr><td>Total incl. additions</td><td><b>{total_grams(rows):,.2f} g</b></td></tr>{bucket_rows}
</table>
{tags_line}
{chemistry_line}
<h2>Materials</h2>
<table>
  <thead><tr><th>Material</th><th>Amount</th><th>Weigh</th></tr></thead>
  <tbody>
    {''.join(material_rows)}
  </tbody>
</table>
{water_note}
{hazard_section}
<h2>Notes</h2>
<pre class="notes">{notes}</pre>
<h2>Test firings</h2>
<table>
  <thead><tr><th>Date</th><th>Cone</th><th>Body</th><th>Surface</th><th>Applied</th><th>Defects</th></tr></thead>
  <tbody>
    {''.join(firing_rows)}
  </tbody>
</table>
{photo_block}
{layered_section}
</body>
</html>
"""
    return pad_cells(page)


def amount_text(row: BenchSheetRow) -> str:
    """One row's amount with its own unit: `40%` or `500 g`."""
    if row.amount_unit == GRAMS:
        return f"{row.amount:g} g"
    return f"{row.amount:g}%"


def recipe_as_text(recipe, rows: list[BenchSheetRow]) -> str:
    """A plain-text recipe that can be pasted into other glaze software.

    The amounts are the ones the recipe stores (percent, or grams for a
    grams-basis recipe), not the scaled weigh-out -- pasting those into
    another calculator would change the recipe. Additions are prefixed with
    `+` and sit after the base, matching how they are written by hand. No
    markup and no HTML: this is meant to survive a copy and paste.
    """
    name = str(getattr(recipe, "name", "") or "Untitled recipe").strip()
    cone = str(getattr(recipe, "target_cone", "") or "").strip()
    notes = str(getattr(recipe, "notes", "") or "").strip()
    batch = getattr(recipe, "batch_weight", None)
    batch_unit = str(getattr(recipe, "batch_weight_unit", "g") or "g")
    saved_in_grams = getattr(recipe, "amount_unit", PERCENT) == GRAMS

    lines = [name]
    if cone:
        lines.append(f"Cone: {cone}")
    if saved_in_grams:
        lines.append(
            f"Batch: {base_grams(rows):g} g (recipe saved in grams)"
        )
    elif batch:
        lines.append(
            f"Batch: {float(batch):g} {batch_unit} "
            f"(base {base_grams(rows):,.0f} g, total {total_grams(rows):,.0f} g)"
        )
    else:
        lines.append(
            f"Base {base_grams(rows):,.0f} g, total {total_grams(rows):,.0f} g"
        )

    lines.append("")
    base = [row for row in rows if not row.is_addition]
    additions = [row for row in rows if row.is_addition]
    if not base and not additions:
        lines.append("No materials in this recipe.")
    lines.extend(f"{row.material_name}  {amount_text(row)}" for row in base)
    if additions:
        lines.append("")
        lines.extend(f"+ {row.material_name}  {amount_text(row)}" for row in additions)

    if notes:
        lines.extend(["", "Notes:", notes])
    return "\n".join(lines) + "\n"


def recipe_csv(rows: list[BenchSheetRow]) -> str:
    """The weigh-out rows as CSV text.

    Shape: a header row (`material,amount,amount_unit,weight_g,addition`),
    one row per material, a blank line, then `total_g,<grams>`. Amounts are as
    stored (percent or grams) and `weight_g` is what to weigh for the batch;
    `addition` is 1/0. Quoting is handled by the csv module, so names and
    notes containing commas or quotes survive a round trip.
    """
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(["material", "amount", "amount_unit", "weight_g", "addition"])
    for row in rows:
        writer.writerow(
            [
                row.material_name,
                f"{row.amount:g}",
                row.amount_unit,
                f"{row.weight_g:g}",
                "1" if row.is_addition else "0",
            ]
        )
    writer.writerow([])
    writer.writerow(["total_g", f"{total_grams(rows):g}"])
    return buffer.getvalue()


# ---------------------------------------------------------------------
# Bucket labels and shopping lists.
#
# Same rules as the bench sheet: pure text in, pure text out, every
# user-supplied string escaped, and self-contained HTML that prints without
# external resources. The PDF writer (ui/pdf_export.py) renders these.
# ---------------------------------------------------------------------


@dataclass(frozen=True)
class ComparisonTable:
    """One table on a comparison sheet: a label column, then one column for
    each thing being compared."""

    title: str
    columns: list[str]
    rows: list[tuple[str, ...]]  # (label, one cell per column)


@dataclass(frozen=True)
class ComparisonChart:
    """One chart section on a comparison sheet: one picture per column,
    under the column's heading, with a caption below the picture.

    `images` holds one (source, caption) pair per column. A source is a data
    URI, so the sheet stays one self-contained file with no image folder to
    carry with it.
    """

    title: str
    columns: list[str]
    images: list[tuple[str, str]]


def comparison_sheet_html(
    tables: list[ComparisonTable],
    subtitle: str = "",
    generated: Optional[str] = None,
    charts: Optional[list[ComparisonChart]] = None,
) -> str:
    """A printable sheet of side-by-side tables, one section each.

    The caller builds the tables from what the Compare Recipes page is
    showing, so the sheet says the same thing as the screen. Every
    user-supplied string is escaped, and the document is self-contained (no
    external resources), so it prints from a browser or turns into a PDF with
    the same writer the other exports use.

    `charts` adds picture sections after the tables, each picture embedded in
    the page, so a handout carries the chart position beside the numbers.
    """
    sections = []
    for table in tables:
        if not table.rows:
            continue
        head = "".join(f"<th>{html.escape(str(name))}</th>" for name in table.columns)
        body = "".join(
            "<tr>"
            f"<td class='label'>{html.escape(str(row[0]))}</td>"
            + "".join(f"<td>{html.escape(str(cell))}</td>" for cell in row[1:])
            + "</tr>"
            for row in table.rows
        )
        sections.append(
            f"<h2>{html.escape(table.title)}</h2>"
            f"<table><thead><tr><th class='label'></th>{head}</tr></thead>"
            f"<tbody>{body}</tbody></table>"
        )
    for chart in charts or []:
        if not chart.images:
            continue
        head = "".join(
            f"<th>{html.escape(str(name))}</th>"
            for name, _ in zip(chart.columns, chart.images)
        )
        cells = "".join(
            "<td class='chart'>"
            f"<img src='{html.escape(str(source))}' width='240' height='220'>"
            f"<div class='caption'>{html.escape(str(caption))}</div>"
            "</td>"
            for source, caption in chart.images
        )
        sections.append(
            f"<h2>{html.escape(chart.title)}</h2>"
            f"<table class='charts'><thead><tr>{head}</tr></thead>"
            f"<tbody><tr>{cells}</tr></tbody></table>"
        )

    meta = " \u00b7 ".join(
        part for part in (html.escape(subtitle), html.escape(generated or date.today().isoformat())) if part
    )
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Glaze comparison</title>
<style>
  /* pt sizes, no border-collapse: Qt's HTML subset has no rem and no room
     for collapsed cells, same as the bench sheet. */
  body {{ font-family: Georgia, "Times New Roman", serif; color: #222; margin: 0 auto; max-width: 700pt; }}
  h1 {{ font-size: 17pt; margin: 0 0 2pt; }}
  h2 {{ font-size: 9.5pt; text-transform: uppercase; letter-spacing: .08em; margin: 9pt 0 3pt; color: #555; }}
  table {{ width: 100%; border-spacing: 0; }}
  th, td {{ text-align: left; vertical-align: top; padding: 2pt 5pt; border-bottom: 1px solid #ddd; font-size: 9pt; }}
  th {{ border-bottom: 2px solid #888; font-size: 8pt; text-transform: uppercase; letter-spacing: .05em; }}
  td.label, th.label {{ width: 20%; color: #444; }}
  .charts td.chart {{ text-align: center; vertical-align: top; padding: 3pt 5pt; border-bottom: none; }}
  .caption {{ color: #444; font-size: 8pt; margin-top: 2pt; }}
  .meta {{ color: #555; font-size: 9pt; margin: 0 0 4pt; }}
  .note {{ color: #666; font-size: 8pt; margin: 8pt 0 0; }}
</style>
</head>
<body>
<h1>Glaze comparison</h1>
<p class="meta">{meta}</p>
{''.join(sections)}
<p class="note">Glaze COE figures are estimates, and the crazing or shivering risks are a heads-up, not a certification. Confirm with a fired test.</p>
</body>
</html>"""


def _grams(value: float | None) -> str:
    return "\u2014" if value is None else f"{value:,.0f} g"


def recipe_book_cover_html(
    title: str,
    count: int,
    generated: Optional[str] = None,
) -> str:
    """The title page of a recipe book: title, recipe count and date.

    It does not list the recipes; the contents page that follows does that,
    with the page each one starts on. Each recipe's bench sheet is a separate
    document, and the PDF writer starts each one on a fresh page, so no
    page-break CSS is involved.
    """
    noun = "recipe" if count == 1 else "recipes"
    return f"""<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<title>{html.escape(title)}</title>
<style>
  body {{ font-family: Georgia, "Times New Roman", serif; color: #111; margin: 0; }}
  h1 {{ font-size: 26pt; margin: 0 0 6pt; }}
  .meta {{ font-size: 11pt; color: #444; margin: 0; }}
</style>
</head>
<body>
<h1>{html.escape(title)}</h1>
<p class="meta">{count} {noun} \u00b7 {html.escape(generated or date.today().isoformat())}</p>
</body>
</html>"""


def recipe_book_contents_html(
    entries,
    title: str = "Contents",
) -> str:
    """The contents page: every recipe with the page it starts on.

    `entries` is a list of (name, page) pairs. The pages are 1-based and come
    from the caller, because a book's page numbers are only known after each
    bench sheet has been laid out: most are one page, but a long one can take
    two, and the contents page itself takes room too.
    """
    rows = "".join(
        f"<tr><td class='name'>{html.escape(str(name))}</td>"
        f"<td class='page'>{int(page)}</td></tr>"
        for name, page in entries
    )
    if not rows:
        rows = "<tr><td colspan='2' class='empty'>No recipes.</td></tr>"
    page_html = f"""<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<title>{html.escape(title)}</title>
<style>
  body {{ font-family: Georgia, "Times New Roman", serif; color: #111; margin: 0; }}
  h1 {{ font-size: 20pt; margin: 0 0 10pt; }}
  table {{ width: 100%; border-spacing: 0; }}
  td {{ padding: 3pt 2pt; border-bottom: 1px solid #ddd; font-size: 11.5pt; }}
  td.page {{ width: 12%; text-align: right; white-space: nowrap; color: #444; }}
  .empty {{ color: #777; font-style: italic; }}
</style>
</head>
<body>
<h1>{html.escape(title)}</h1>
<table>
  <tbody>{rows}</tbody>
</table>
</body>
</html>"""
    return page_html


def bucket_label_html(
    recipe,
    rows: list[BenchSheetRow],
    mixed_on: str = "",
    specific_gravity: float | None = None,
    grams_left: float | None = None,
) -> str:
    """A small label for the bucket a glaze is stored in.

    Studios label buckets by hand; this is the same information a potter
    writes on masking tape -- what it is, what cone, how much, when it was
    mixed, its specific gravity and how much is left -- laid out to print at
    about 4 x 3 inches and taped on. `mixed_on`, `specific_gravity` and
    `grams_left` come from the bucket record the caller chose; a value that
    was never recorded prints a dash, never a zero.
    """
    name = html.escape(str(getattr(recipe, "name", "") or "Untitled glaze"))
    cone = html.escape(str(getattr(recipe, "target_cone", "") or "cone not set"))
    batch = getattr(recipe, "batch_weight", None)
    batch_unit = html.escape(str(getattr(recipe, "batch_weight_unit", "g") or "g"))
    batch_text = f"{float(batch):g} {batch_unit}" if batch else "batch not set"
    mixed = html.escape(str(mixed_on or "")) or "\u2014"
    sg = "\u2014" if specific_gravity is None else f"{float(specific_gravity):.2f}"
    left = f"{float(grams_left):,.0f} g" if grams_left is not None else "\u2014"
    additions = [row for row in rows if row.is_addition]
    additions_text = (
        ", ".join(f"{html.escape(row.material_name)} {amount_text(row)}" for row in additions)
        if additions
        else "none"
    )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>{name} \u2014 bucket label</title>
<style>
  @page {{ size: 4in 3in; margin: 0.18in; }}
  body {{ font-family: "Segoe UI", Arial, sans-serif; color: #111; margin: 0; }}
  .name {{ font-size: 21pt; font-weight: 700; line-height: 1.05; margin: 0 0 .08in; word-wrap: break-word; }}
  .cone {{ font-size: 12.5pt; font-weight: 700; margin: 0 0 .06in; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 9pt; }}
  td {{ padding: .02in 0; vertical-align: top; }}
  td.k {{ color: #555; width: 34%; padding-right: .06in; }}
  .adds {{ font-size: 8pt; color: #333; margin-top: .06in; }}
  .foot {{ font-size: 7pt; color: #666; margin-top: .05in; }}
</style>
</head>
<body>
  <div class="name">{name}</div>
  <div class="cone">{cone}</div>
  <table>
    <tr><td class="k">Batch</td><td><b>{batch_text}</b></td></tr>
    <tr><td class="k">Mixed</td><td>{mixed}</td></tr>
    <tr><td class="k">SG</td><td><b>{sg}</b></td></tr>
    <tr><td class="k">Left</td><td><b>{left}</b></td></tr>
    <tr><td class="k">Base / total</td><td>{base_grams(rows):,.0f} g / {total_grams(rows):,.0f} g</td></tr>
  </table>
  <div class="adds">Additions: {additions_text}</div>
  <div class="foot">Glaze Analyzer \u2014 label; confirm cones with a fired test.</div>
</body>
</html>
"""


def _shortfall_g(entry):
    """The amount to buy, under either name the callers use.

    The panel's MaterialNeed calls it `shortfall_g`; older callers and the
    tests pass `short_g`. Reading only one of them printed "buy amount
    unknown" for every real shopping list.
    """
    value = getattr(entry, "short_g", None)
    return value if value is not None else getattr(entry, "shortfall_g", None)


def _shopping_cells(entry) -> tuple[str, str, str, str, str]:
    """(escaped name, needed, on hand, to buy, supplier) for one row.

    A row with no preferred supplier prints an em dash: the column is there
    to say who to order from, so a blank would read as an omission.
    """
    on_hand = getattr(entry, "on_hand_g", None)
    short = _shortfall_g(entry)
    supplier = html.escape(str(getattr(entry, "supplier", "") or "")) or "\u2014"
    return (
        html.escape(str(getattr(entry, "material_name", "") or "Material")),
        _grams(getattr(entry, "needed_g", None)),
        "unknown" if on_hand is None else _grams(on_hand),
        _grams(short),
        supplier,
    )


def shopping_list_html(
    entries,
    title: str = "Shopping list",
    note: str = "",
) -> str:
    """A printable shopping list from shortfall entries.

    Entries are duck-typed (material_name, needed_g, on_hand_g, shortfall_g or
    short_g, supplier), so the panel's MaterialNeed rows can be passed straight
    through; `on_hand_g` of None prints "unknown" rather than a made-up zero.
    """
    rows = list(entries)
    body = []
    for entry in rows:
        name, needed, on_hand, short, supplier = _shopping_cells(entry)
        body.append(
            "<tr>"
            f"<td>{name}</td><td class='num'>{needed}</td>"
            f"<td class='num'>{on_hand}</td><td class='num'>{short}</td>"
            f"<td>{supplier}</td>"
            "</tr>"
        )
    if not body:
        body.append("<tr><td colspan='5' class='empty'>Nothing to buy.</td></tr>")
    total = sum(float(_shortfall_g(entry) or 0) for entry in rows)
    total_line = f"{len(rows)} material(s) \u00b7 {total:,.0f} g to buy" if rows else ""
    note_html = f"<p class='note'>{html.escape(note)}</p>" if note else ""

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>{html.escape(title)}</title>
<style>
  body {{ font-family: "Segoe UI", Arial, sans-serif; color: #222; margin: 1.5rem auto; max-width: 42rem; }}
  h1 {{ font-size: 1.4rem; margin: 0 0 .2rem; }}
  .note {{ color: #555; font-size: .9rem; margin: .2rem 0 1rem; }}
  table {{ width: 100%; border-collapse: collapse; }}
  th, td {{ text-align: left; padding: .32rem .4rem; border-bottom: 1px solid #ddd; font-size: .95rem; }}
  th {{ border-bottom: 2px solid #888; text-transform: uppercase; font-size: .78rem; letter-spacing: .05em; }}
  td.num {{ text-align: right; white-space: nowrap; }}
  .total {{ margin-top: .8rem; font-weight: 700; }}
  .empty {{ color: #777; font-style: italic; }}
  @media print {{ body {{ margin: 0; }} }}
</style>
</head>
<body>
<h1>{html.escape(title)}</h1>
{note_html}
<table>
  <thead><tr><th>Material</th><th>Needed</th><th>On hand</th><th>To buy</th><th>From</th></tr></thead>
  <tbody>{''.join(body)}</tbody>
</table>
<div class="total">{total_line}</div>
</body>
</html>
"""


def shopping_list_text(entries) -> str:
    """The same list as plain text, for pasting into a message or a note."""
    rows = list(entries)
    if not rows:
        return "Shopping list: nothing to buy.\n"
    lines = ["Shopping list"]
    total = 0.0
    for entry in rows:
        name = str(getattr(entry, "material_name", "") or "Material")
        needed = getattr(entry, "needed_g", None)
        on_hand = getattr(entry, "on_hand_g", None)
        short = _shortfall_g(entry)
        total += float(short or 0)
        needed_text = "needed amount unknown" if needed is None else f"{needed:,.0f} g needed"
        on_hand_text = "on hand unknown" if on_hand is None else f"{on_hand:,.0f} g on hand"
        short_text = "buy amount unknown" if short is None else f"{short:,.0f} g to buy"
        supplier = str(getattr(entry, "supplier", "") or "")
        from_text = f", from {supplier}" if supplier else ""
        lines.append(f"- {name}: {needed_text}, {on_hand_text}, {short_text}{from_text}")
    lines.append(f"{len(rows)} material(s), {total:,.0f} g to buy")
    return "\n".join(lines) + "\n"

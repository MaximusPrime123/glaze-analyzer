"""
Printable physical test report for one recipe.

The Physical Tests dialog is where records are entered, but sharing a test
result should not mean opening the database. This module builds the same kind
of self-contained HTML page the bench sheet uses: escaped text, inline CSS and
a table that QTextDocument can render to PDF.

No Qt and no database access here. The caller supplies the recipe, its test
records and the firing labels, so the report is a pure function that can be
checked without a display.
"""

from __future__ import annotations

import html
from datetime import date
from typing import Optional

from core.print_html import pad_cells
from core.test_records import (
    COE_UNIT,
    coe_unit_factor,
    measured_coe_in_app_unit,
    summarize_records,
    test_type_label,
)


def _text(value: object, empty: str = "—") -> str:
    """Escape a user value, or return `empty` when it is blank."""
    text = str(value or "").strip()
    return html.escape(text) if text else empty


def _value_text(record) -> str:
    if record.value is None:
        return "—"
    unit = str(record.unit or "").strip()
    text = f"{record.value:g} {unit}".strip()
    factor = coe_unit_factor(record.unit)
    converted = measured_coe_in_app_unit(record)
    if converted is not None and factor not in (None, 1.0):
        text += f" (converted to {converted:g} {COE_UNIT})"
    return html.escape(text)


def physical_test_report_html(
    recipe,
    records: list,
    firing_labels: Optional[dict[int, str]] = None,
) -> str:
    """A complete, print-friendly report for one recipe's physical tests.

    `records` are core.test_records.TestRecord objects, newest first.
    `firing_labels` maps a firing-test id to the label shown in the dialog.
    Every user-supplied string is escaped.
    """
    firing_labels = firing_labels or {}
    generated_on = date.today().isoformat()

    name = _text(recipe.name, "Untitled recipe")
    cone = _text(recipe.target_cone)
    summary_text = html.escape(summarize_records(records).text())

    rows = []
    for record in records:
        firing = "—"
        if record.firing_test_id is not None:
            firing = _text(firing_labels.get(record.firing_test_id))
        result = _text(record.result.capitalize() if record.result else "")
        value = _value_text(record)
        if value != "—":
            result = f"{result} \u00b7 {value}"
        rows.append(
            "<tr>"
            f"<td class='date'>{_text(record.date_tested)}</td>"
            f"<td>{html.escape(test_type_label(record.test_type))}</td>"
            f"<td>{result}</td>"
            f"<td>{_text(record.method)}</td>"
            f"<td>{firing}</td>"
            f"<td>{_text(record.notes)}</td>"
            "</tr>"
        )
    if not rows:
        rows.append(
            "<tr><td colspan='6' class='empty'>No physical tests recorded yet.</td></tr>"
        )

    page = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>{name} — physical test report</title>
<style>
  /* pt sizes and no border-collapse: Qt's HTML subset ignores rem and drops
     cell padding from collapsed tables, which jams the PDF's columns. */
  /* 540pt, not 552: a Letter page with 12 mm margins has a 543.9pt text
     area, and a wider body clips at the right edge. */
  body {{ font-family: Georgia, "Times New Roman", serif; color: #222; margin: 24pt auto; max-width: 540pt; }}
  h1 {{ font-size: 19pt; margin: 0 0 3pt; }}
  h2 {{ font-size: 11pt; text-transform: uppercase; letter-spacing: .08em; margin: 18pt 0 5pt; color: #555; }}
  table {{ width: 100%; border-spacing: 0; }}
  th, td {{ text-align: left; padding: 3pt 4pt; border-bottom: 1px solid #ddd; font-size: 9.5pt; vertical-align: top; }}
  th {{ border-bottom: 2px solid #888; font-size: 8pt; text-transform: uppercase; letter-spacing: .05em; }}
  td.num {{ text-align: right; white-space: nowrap; }}
  td.date {{ white-space: nowrap; }}
  .meta td {{ border: none; padding: 1.5pt 6pt 1.5pt 0; }}
  .empty {{ color: #777; font-style: italic; }}
  .note {{ color: #555; font-size: 9.5pt; margin-top: 18pt; }}
  /* Qt ignores @media print; these rules apply when a browser prints. */
  @media print {{ body {{ margin: 0; max-width: none; }} h2 {{ page-break-after: avoid; }} tr {{ page-break-inside: avoid; }} }}
</style>
</head>
<body>
<h1>{name}</h1>
<table class="meta">
  <tr><td>Target cone</td><td><b>{cone}</b></td></tr>
  <tr><td>Report generated</td><td><b>{generated_on}</b></td></tr>
  <tr><td>Summary</td><td><b>{summary_text}</b></td></tr>
</table>
<h2>Physical tests</h2>
<table width="100%">
  <thead><tr><th width="11%">Date</th><th width="14%">Test</th><th width="14%">Result</th><th width="23%">Method</th><th width="20%">Firing</th><th width="18%">Notes</th></tr></thead>
  <tbody>
    {''.join(rows)}
  </tbody>
</table>
<p class="note">These are user-entered records. They are not a certification and do not replace a laboratory test.</p>
</body>
</html>
"""
    return pad_cells(page)

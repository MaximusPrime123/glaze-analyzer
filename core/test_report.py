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

from core.test_records import summarize_records, test_type_label


def _text(value: object, empty: str = "—") -> str:
    """Escape a user value, or return `empty` when it is blank."""
    text = str(value or "").strip()
    return html.escape(text) if text else empty


def _value_text(record) -> str:
    if record.value is None:
        return "—"
    unit = str(record.unit or "").strip()
    return html.escape(f"{record.value:g} {unit}".strip())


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
        rows.append(
            "<tr>"
            f"<td>{_text(record.date_tested)}</td>"
            f"<td>{html.escape(test_type_label(record.test_type))}</td>"
            f"<td>{_text(record.result.capitalize() if record.result else '')}</td>"
            f"<td class='num'>{_value_text(record)}</td>"
            f"<td>{_text(record.method)}</td>"
            f"<td>{firing}</td>"
            f"<td>{_text(record.notes)}</td>"
            "</tr>"
        )
    if not rows:
        rows.append(
            "<tr><td colspan='7' class='empty'>No physical tests recorded yet.</td></tr>"
        )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>{name} — physical test report</title>
<style>
  body {{ font-family: Georgia, "Times New Roman", serif; color: #222; margin: 2rem auto; max-width: 48rem; }}
  h1 {{ font-size: 1.6rem; margin: 0 0 .25rem; }}
  h2 {{ font-size: 1rem; text-transform: uppercase; letter-spacing: .08em; margin: 1.6rem 0 .4rem; color: #555; }}
  table {{ width: 100%; border-collapse: collapse; }}
  th, td {{ text-align: left; padding: .3rem .35rem; border-bottom: 1px solid #ddd; font-size: .9rem; vertical-align: top; }}
  th {{ border-bottom: 2px solid #888; font-size: .75rem; text-transform: uppercase; letter-spacing: .05em; }}
  td.num {{ text-align: right; white-space: nowrap; }}
  .meta td {{ border: none; padding: .1rem .4rem .1rem 0; }}
  .empty {{ color: #777; font-style: italic; }}
  .note {{ color: #555; font-size: .85rem; margin-top: 1.6rem; }}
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
<table>
  <thead><tr><th>Date</th><th>Test</th><th>Result</th><th>Value</th><th>Method</th><th>Firing</th><th>Notes</th></tr></thead>
  <tbody>
    {''.join(rows)}
  </tbody>
</table>
<p class="note">These are user-entered records. They are not a certification and do not replace a laboratory test.</p>
</body>
</html>
"""

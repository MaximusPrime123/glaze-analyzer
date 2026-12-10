"""
One fix shared by the HTML pages that are also rendered by Qt's PDF writer.

Qt's QTextDocument sizes table columns from the text alone, so a cell's text
runs into the next column even when the page's CSS sets padding. Ending each
cell with a no-break space widens its content and keeps the columns apart in
the PDF; in a browser the extra space is invisible.
"""

from __future__ import annotations


def pad_cells(page: str) -> str:
    """End every table cell in `page` with a no-break space.

    Qt ignores `rem` sizes and drops cell padding from collapsed tables too;
    see the CSS in core.export and core.test_report, which avoids both.
    """
    return page.replace("</td>", "&nbsp;</td>").replace("</th>", "&nbsp;</th>")

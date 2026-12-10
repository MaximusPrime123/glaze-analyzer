"""
Finding the user guide.

The guide is a Markdown file beside the source (USER_GUIDE.md), but a packaged
copy ships it as a PDF beside the exe (see build.ps1), because the machine
that runs the exe may have nothing that shows Markdown. Either way the file
sits in a known place, and `find_guide` names it without opening it.
"""

from __future__ import annotations

import sys
from pathlib import Path

MARKDOWN = "USER_GUIDE.md"
PDF = "USER_GUIDE.pdf"


def find_guide(
    frozen: bool | None = None,
    executable: Path | str | None = None,
    source_root: Path | str | None = None,
) -> Path | None:
    """The guide that belongs to this copy of the program, or None.

    Packaged: the PDF beside the exe. From source: the Markdown in the project
    folder. None means the file is missing, so Help can say so rather than try
    to open a path that is not there. The three arguments exist so a test can
    check both cases on any machine; leave them out in the app.
    """
    if frozen is None:
        frozen = bool(getattr(sys, "frozen", False))
    if frozen:
        folder = Path(executable or sys.executable).resolve().parent
        path = folder / PDF
    else:
        folder = Path(source_root or Path(__file__).resolve().parent.parent)
        path = folder.resolve() / MARKDOWN
    return path if path.is_file() else None

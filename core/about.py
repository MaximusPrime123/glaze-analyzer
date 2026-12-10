"""
The text of the About box: the app name, its version and where the data lives.

Built here without Qt, so a test can read the same text the window shows. The
folder is passed in, because the window knows which database it has open.
"""

from __future__ import annotations

from pathlib import Path

from core import __version__
from core.database import DEFAULT_DB_PATH

APP_NAME = "Ceramic Glaze Analyzer"


def about_text(data_folder: Path | str | None = None) -> str:
    """Three facts about this copy: its name, its version and its data folder."""
    folder = Path(data_folder) if data_folder is not None else DEFAULT_DB_PATH.parent
    return (
        f"{APP_NAME}\n"
        f"Version {__version__}\n"
        "\n"
        "Your data is kept in:\n"
        f"{folder}"
    )

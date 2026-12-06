#!/usr/bin/env python3
"""
Ceramic Glaze Analyzer -- desktop app entry point (Phase 3).

Run: python main.py

Requires PySide6 (see requirements.txt: `pip install -r requirements.txt`).
Uses the same data/glaze_analyzer.db that init_db.py creates/seeds --
run `python init_db.py` first if you haven't already.
"""

from __future__ import annotations

import sys
from pathlib import Path

# So `python main.py` works regardless of the current working directory.
sys.path.insert(0, str(Path(__file__).resolve().parent))

from core.database import DEFAULT_DB_PATH


def main() -> int:
    if not DEFAULT_DB_PATH.exists():
        print(
            f"No database found at {DEFAULT_DB_PATH}.\n"
            "Run `python init_db.py` first to create and seed it."
        )
        return 1

    from PySide6.QtWidgets import QApplication
    from ui.main_window import MainWindow

    app = QApplication(sys.argv)
    app.setApplicationName("Ceramic Glaze Analyzer")
    window = MainWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())

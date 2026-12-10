"""
The About box under Help: the app name, the version and the data folder.

Why this suite exists: About is the one place a user can see which version
they run and where their recipes are stored. A wrong folder there sends
someone to the wrong place when they want to back their work up, and the
packaged copy keeps its data beside the exe rather than in the project.

The menu entry is triggered with the message box replaced by a recorder, so
the test proves what the window would show without opening a window.

Run: python tests/verify_about.py
"""

from __future__ import annotations

import os
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", "C:/Windows/Fonts")

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QMenu

import ui.main_window as main_window_module
from core import __version__
from core.about import APP_NAME, about_text
from core.database import DEFAULT_DB_PATH, init_db
from core.seed import seed_materials
from ui.main_window import MainWindow
from ui.settings import AppSettings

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


class Messages:
    """Stands in for QMessageBox: records the boxes instead of showing them."""

    def __init__(self) -> None:
        self.shown: list[tuple[str, str]] = []

    def about(self, _parent, title: str, text: str) -> None:
        self.shown.append((title, text))


@contextmanager
def swapped(**attributes):
    """Use these values in ui.main_window for the block, then put them back."""
    saved = {name: getattr(main_window_module, name) for name in attributes}
    for name, value in attributes.items():
        setattr(main_window_module, name, value)
    try:
        yield
    finally:
        for name, value in saved.items():
            setattr(main_window_module, name, value)


def help_action(window: MainWindow, label: str):
    """The entry with this label under Help, as the menu bar really holds it."""
    for menu in window.findChildren(QMenu):
        if menu.title().replace("&", "") == "Help":
            for action in menu.actions():
                if action.text().replace("&", "") == label:
                    return action
    return None


def main() -> int:
    print("== the text ==")
    text = about_text()
    check("it names the app", APP_NAME in text, text)
    check("it gives the version", f"Version {__version__}" in text, text)
    check(
        "it gives the real data folder",
        str(DEFAULT_DB_PATH.parent) in text,
        text,
    )
    check(
        "the version reads as numbers",
        __version__.count(".") >= 1 and all(part.isdigit() for part in __version__.split(".")),
        __version__,
    )
    elsewhere = about_text(Path("D:/somewhere else/data"))
    check("a given folder is the one it names", "D:\\somewhere else\\data" in elsewhere, elsewhere)
    check("a given folder replaces the real one", str(DEFAULT_DB_PATH.parent) not in elsewhere)

    print("== the Help menu ==")
    QApplication.instance() or QApplication([])
    workdir = Path(tempfile.mkdtemp(prefix="glaze_about_"))
    db_path = workdir / "glaze_analyzer.db"
    conn = init_db(db_path)
    seed_materials(conn)
    conn.close()
    window = MainWindow(
        db_path,
        settings=AppSettings(
            QSettings(str(workdir / "settings.ini"), QSettings.Format.IniFormat)
        ),
    )
    action = help_action(window, "About")
    check("the window has Help → About", action is not None)
    if action is not None:
        box = Messages()
        with swapped(QMessageBox=box):
            action.trigger()
        check("triggering it shows one box", len(box.shown) == 1, str(box.shown))
        if box.shown:
            title, shown = box.shown[0]
            check("the title names the app", APP_NAME in title, title)
            check("the box names the app", APP_NAME in shown, shown)
            check(
                "the box names the version",
                f"Version {__version__}" in shown,
                shown,
            )
            check(
                "the box names the open database's folder",
                str(workdir) in shown,
                shown,
            )
    window.close()

    print()
    if failures:
        print(f"{len(passed)} passed, {len(failures)} failed")
        for name in failures:
            print(f"  FAILED: {name}")
        return 1
    print(f"{len(passed)} passed, 0 failed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

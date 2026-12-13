"""
Finding the user guide, and the Help menu entry that opens it.

Why this suite exists: *Help → User Guide* opens a different file in each
shape of the program -- the PDF beside the exe in a packaged copy, the
Markdown beside main.py when running from source. A wrong path here is a
menu entry that does nothing, and the packaged case cannot be seen from the
source tree at all, so it is checked against a scratch folder.

The menu itself is triggered with the file opener and the message box
replaced by recorders, so the test proves which file the entry opens without
opening anything or showing a window.

Run: python tests/verify_user_guide.py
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

from PySide6.QtCore import QSettings, QUrl
from PySide6.QtWidgets import QApplication, QMenu

import ui.main_window as main_window_module
from core.database import init_db
from core.seed import seed_materials
from core.user_guide import MARKDOWN, PDF, find_guide
import ui.guide as guide_module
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


class Opener:
    """Stands in for QDesktopServices: records the files it is asked to open."""

    def __init__(self) -> None:
        self.files: list[str] = []

    def openUrl(self, url: QUrl) -> bool:
        self.files.append(url.toLocalFile())
        return True


class Messages:
    """Stands in for QMessageBox: records the boxes instead of showing them."""

    def __init__(self) -> None:
        self.shown: list[tuple[str, str]] = []

    def information(self, _parent, title: str, text: str) -> None:
        self.shown.append((title, text))

    def warning(self, _parent, title: str, text: str) -> None:
        self.shown.append((title, text))


@contextmanager
def swapped(**attributes):
    """Use these values in ui.guide for the block, then put them back."""
    saved = {name: getattr(guide_module, name) for name in attributes}
    for name, value in attributes.items():
        setattr(guide_module, name, value)
    try:
        yield
    finally:
        for name, value in saved.items():
            setattr(guide_module, name, value)


def help_action(window: MainWindow):
    """The User Guide entry under Help, as the menu bar really holds it."""
    for menu in window.findChildren(QMenu):
        if menu.title().replace("&", "") == "Help":
            for action in menu.actions():
                if action.text().replace("&", "") == "User Guide":
                    return action
    return None


def main() -> int:
    print("== from source ==")

    found = find_guide()
    check("the source copy finds the guide", found is not None, str(found))
    check("the source copy opens the Markdown", found == ROOT / MARKDOWN, str(found))
    check("the file beside main.py is the one found", found is not None and found.parent == ROOT)
    check("it is a file, not a folder", found is not None and found.is_file())

    with tempfile.TemporaryDirectory() as scratch:
        scratch = Path(scratch)
        print("== a source folder with no guide ==")
        check("an empty folder finds nothing", find_guide(frozen=False, source_root=scratch) is None)

        (scratch / MARKDOWN).write_text("# Guide\n", encoding="utf-8")
        check(
            "a Markdown file in the folder is found",
            find_guide(frozen=False, source_root=scratch) == scratch / MARKDOWN,
        )
        (scratch / PDF).write_bytes(b"%PDF-1.4\n")
        check(
            "from source the Markdown still wins over the PDF",
            find_guide(frozen=False, source_root=scratch) == scratch / MARKDOWN,
        )

    with tempfile.TemporaryDirectory() as scratch:
        scratch = Path(scratch)
        exe = scratch / "GlazeAnalyzer.exe"
        exe.write_bytes(b"")
        print("== packaged, beside the exe ==")
        check("a package with no PDF finds nothing", find_guide(frozen=True, executable=exe) is None)

        (scratch / PDF).write_bytes(b"%PDF-1.4\n")
        check(
            "the PDF beside the exe is found",
            find_guide(frozen=True, executable=exe) == scratch / PDF,
        )
        (scratch / MARKDOWN).unlink(missing_ok=True)
        (scratch / MARKDOWN).write_text("# Guide\n", encoding="utf-8")
        (scratch / PDF).unlink()
        check(
            "a package with only Markdown offers nothing",
            find_guide(frozen=True, executable=exe) is None,
        )
        (scratch / "data").mkdir()
        (scratch / "data" / PDF).write_bytes(b"%PDF-1.4\n")
        check(
            "the guide in a subfolder is not mistaken for the one beside the exe",
            find_guide(frozen=True, executable=exe) is None,
        )

    print("== the Help menu opens the guide ==")
    QApplication.instance() or QApplication([])
    workdir = Path(tempfile.mkdtemp(prefix="glaze_guide_ui_"))
    db_path = workdir / "glaze_analyzer.db"
    conn = init_db(db_path)
    seed_materials(conn)
    conn.close()
    # Injected settings, so closing the window writes to a temp ini.
    window = MainWindow(
        db_path,
        settings=AppSettings(
            QSettings(str(workdir / "settings.ini"), QSettings.Format.IniFormat)
        ),
    )
    action = help_action(window)
    check("the window has Help → User Guide", action is not None)
    if action is not None:
        check(
            "the entry carries the F1 shortcut",
            action.shortcut().toString() == "F1",
            action.shortcut().toString(),
        )
        guide = workdir / "USER_GUIDE.md"
        guide.write_text("# Guide\n", encoding="utf-8")
        opener = Opener()
        box = Messages()
        with swapped(find_guide=lambda: guide, QDesktopServices=opener, QMessageBox=box):
            action.trigger()
        check(
            "the entry opens the guide it found",
            [Path(name) for name in opener.files] == [guide],
            str(opener.files),
        )
        check("a guide that is there needs no message", box.shown == [], str(box.shown))

        opener = Opener()
        box = Messages()
        with swapped(find_guide=lambda: None, QDesktopServices=opener, QMessageBox=box):
            action.trigger()
        check("a missing guide opens nothing", opener.files == [], str(opener.files))
        check("a missing guide shows one message", len(box.shown) == 1, str(box.shown))
        check(
            "the message says which files to look for",
            bool(box.shown) and PDF in box.shown[0][1] and MARKDOWN in box.shown[0][1],
            str(box.shown),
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

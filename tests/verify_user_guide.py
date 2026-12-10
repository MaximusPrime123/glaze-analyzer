"""
Finding the user guide.

Why this suite exists: *Help → User Guide* opens a different file in each
shape of the program -- the PDF beside the exe in a packaged copy, the
Markdown beside main.py when running from source. A wrong path here is a
menu entry that does nothing, and the packaged case cannot be seen from the
source tree at all, so it is checked against a scratch folder.

Run: python tests/verify_user_guide.py
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.user_guide import MARKDOWN, PDF, find_guide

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

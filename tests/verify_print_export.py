"""
Printable-output validation suite: bucket labels, shopping lists and PDF.

Covers the HTML/text built in core/export.py for the two new documents, and
the Qt PDF writer in ui/pdf_export.py. The PDF check is a real one -- it
writes a file and looks for the `%PDF` header -- because "the call returned
without raising" has never been evidence that a document was produced.

Run: python tests/verify_print_export.py
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from core.export import (
    BenchSheetRow,
    bench_sheet_html,
    bench_sheet_rows,
    bucket_label_html,
    shopping_list_html,
    shopping_list_text,
)
from core.models import Material, Recipe, RecipeItem

PASS: list[str] = []
FAIL: list[str] = []


def check(name: str, condition: bool, detail: str = ""):
    if condition:
        PASS.append(name)
    else:
        FAIL.append(f"{name}" + (f" -- {detail}" if detail else ""))


def material(id_: int, name: str) -> Material:
    return Material(id=id_, name=name)


def recipe_with(items: list[RecipeItem], name: str = "Cone 6 Clear", cone: str = "cone 6") -> Recipe:
    return Recipe(
        id=1,
        name=name,
        target_cone=cone,
        amount_unit="percent",
        batch_weight=2000.0,
        batch_weight_unit="g",
        items=items,
    )


def item(material_id: int, amount: float, addition: bool = False, name: str = "") -> RecipeItem:
    return RecipeItem(
        id=None,
        recipe_id=1,
        material_id=material_id,
        amount=amount,
        amount_unit="percent",
        is_addition=addition,
        material_name=name or None,
    )


def make_rows() -> list[BenchSheetRow]:
    return [
        BenchSheetRow("Custer Feldspar", 40.0, "percent", 800.0, False),
        BenchSheetRow("Silica", 30.0, "percent", 600.0, False),
        BenchSheetRow("Whiting", 30.0, "percent", 600.0, False),
        BenchSheetRow("Cobalt Oxide", 2.0, "percent", 40.0, True),
    ]


def sample_entries():
    return [
        SimpleNamespace(
            material_name="Custer Feldspar", needed_g=800.0, on_hand_g=500.0, short_g=300.0
        ),
        SimpleNamespace(material_name="Silica", needed_g=600.0, on_hand_g=None, short_g=600.0),
    ]


def run_html_checks() -> None:
    print("== bucket label ==")
    recipe = recipe_with(
        [item(1, 40), item(2, 30), item(3, 30), item(4, 2, addition=True)],
        name="Cone 6 Clear",
    )
    rows = make_rows()
    label = bucket_label_html(
        recipe, rows, mixed_on="2026-12-06", specific_gravity=1.45, grams_left=1250
    )
    check("label carries the recipe name", "Cone 6 Clear" in label)
    check("label carries the cone", "cone 6" in label)
    check("label carries the batch as entered", "2000 g" in label)
    check("label carries the mix date", "2026-12-06" in label)
    check("label carries the specific gravity", '<td class="k">SG</td><td><b>1.45' in label)
    check("label carries the amount left", '<td class="k">Left</td><td><b>1,250 g' in label)
    check("label names the additions", "Cobalt Oxide 2%" in label)
    check("label is sized for a 4x3 sheet", "size: 4in 3in" in label)
    check("label shows base and total grams", "2,000 g" in label and "2,040 g" in label)
    check("label is self-contained HTML", label.startswith("<!DOCTYPE html>") and "<style>" in label)

    print("== bucket label escaping ==")
    nasty = recipe_with([item(1, 100)], name='<script>alert("x")</script>', cone="<b>6</b>")
    nasty_label = bucket_label_html(nasty, [BenchSheetRow("<img src=x>", 100.0, "percent", 100.0, False)])
    check("label escapes the recipe name", "<script>" not in nasty_label)
    check("label escapes the cone", "<b>6</b>" not in nasty_label)
    check("label escapes material names", "<img src=x>" not in nasty_label)

    print("== bucket label without additions or a mix date ==")
    plain = bucket_label_html(recipe_with([item(1, 100)]), [BenchSheetRow("Silica", 100.0, "percent", 1000.0, False)])
    check("no additions reads 'none'", "Additions: none" in plain)
    check("missing mix date shows a dash", "\u2014" in plain)
    check("missing SG shows a dash", '<td class="k">SG</td><td><b>\u2014' in plain)
    check("missing amount left shows a dash", '<td class="k">Left</td><td><b>\u2014' in plain)

    print("== shopping list HTML ==")
    entries = sample_entries()
    listing = shopping_list_html(entries, title="Shopping for Cone 6 Clear", note="Batch 2000 g")
    check("shopping list carries the title", "Shopping for Cone 6 Clear" in listing)
    check("shopping list carries the note", "Batch 2000 g" in listing)
    check("shopping list shows each material", "Custer Feldspar" in listing and "Silica" in listing)
    check("shopping list shows the needed amount", "800 g" in listing)
    check("shopping list shows the on-hand amount", "500 g" in listing)
    check("shopping list shows the shortfall", "300 g" in listing)
    check("unknown on-hand is named, not guessed", "unknown" in listing)
    check("shopping list totals the shortfall", "2 material(s)" in listing and "900 g to buy" in listing)
    bad_name = shopping_list_html(
        [SimpleNamespace(material_name="<bad>", needed_g=1.0, on_hand_g=0.0, short_g=1.0)]
    )
    check("shopping list escapes markup", "&lt;bad&gt;" in bad_name and "<bad>" not in bad_name)
    empty = shopping_list_html([])
    check("an empty shopping list says so", "Nothing to buy." in empty)

    print("== shopping list text ==")
    text = shopping_list_text(entries)
    check("text has a heading", text.startswith("Shopping list"))
    check("text names the first material", "Custer Feldspar" in text)
    check("text reads as a sentence", "800 g needed, 500 g on hand, 300 g to buy" in text)
    check("text marks unknown on-hand", "on hand unknown" in text)
    check("text totals", "2 material(s), 900 g to buy" in text)
    check("empty text is explicit", "nothing to buy" in shopping_list_text([]).lower())


def run_pdf_checks() -> None:
    print("== PDF output ==")
    try:
        from PySide6.QtWidgets import QApplication

        from ui.pdf_export import html_to_pdf_available, write_pdf
    except Exception as exc:  # pragma: no cover - Qt missing in a bare environment
        check("Qt PDF writer imports", False, str(exc))
        return

    app = QApplication.instance() or QApplication([])  # noqa: F841 - keeps Qt alive
    check("Qt reports a PDF writer", html_to_pdf_available())

    recipe = recipe_with([item(1, 40), item(2, 30), item(3, 30)])
    rows = bench_sheet_rows(recipe, {}, 2000.0)
    html_text = bench_sheet_html(recipe, rows)

    with tempfile.TemporaryDirectory() as tmp:
        target = Path(tmp) / "bench sheet.pdf"
        try:
            write_pdf(html_text, target)
        except RuntimeError as exc:
            check("bench sheet writes a PDF", False, str(exc))
            return
        check("bench sheet PDF exists", target.is_file())
        payload = target.read_bytes()
        check("bench sheet PDF has a %PDF header", payload.startswith(b"%PDF"))
        check("bench sheet PDF is not empty", len(payload) > 1000, f"{len(payload)} bytes")

        from support import pdf_page_count, pdf_page_size

        footer_target = Path(tmp) / "bench sheet footer.pdf"
        write_pdf(html_text, footer_target, footer="Celadon Base")
        check(
            "a footer leaves a short bench sheet on one page",
            pdf_page_count(footer_target.read_bytes()) == 1,
            str(pdf_page_count(footer_target.read_bytes())),
        )
        check(
            "a one-page bench sheet keeps its Letter size with a footer",
            pdf_page_size(footer_target.read_bytes()) == (612.0, 792.0),
            str(pdf_page_size(footer_target.read_bytes())),
        )

        from ui.pdf_preview import PdfPreviewDialog

        preview = PdfPreviewDialog(footer_target.read_bytes(), "Preview")
        check("the preview dialog loads the PDF", preview.page_count() == 1, str(preview.page_count()))
        check("the preview dialog counts its pages", "1 page" in preview.page_label.text(), preview.page_label.text())
        preview.close()

        from PySide6.QtGui import QTextDocument, QTextTable

        from ui.pdf_export import _repeat_table_headers, write_pdf_pages

        table_doc = QTextDocument()
        table_doc.setHtml(
            "<table><thead><tr><th>Name</th><th>Note</th></tr></thead>"
            "<tbody><tr><td>one</td><td>two</td></tr></tbody></table>"
        )
        _repeat_table_headers(table_doc)
        table = next(
            frame
            for frame in table_doc.rootFrame().childFrames()
            if isinstance(frame, QTextTable)
        )
        check(
            "a table header is set to repeat on later pages",
            table.format().headerRowCount() == 1,
            str(table.format().headerRowCount()),
        )

        photo_doc = QTextDocument()
        photo_doc.setHtml(
            "<table><tr><td>image</td></tr><tr><td>caption</td></tr></table>"
        )
        _repeat_table_headers(photo_doc)
        photo_table = next(
            frame
            for frame in photo_doc.rootFrame().childFrames()
            if isinstance(frame, QTextTable)
        )
        check(
            "a one-column table gets no repeating row",
            photo_table.format().headerRowCount() == 0,
            str(photo_table.format().headerRowCount()),
        )

        two = write_pdf_pages(
            ["<html><body><h1>One</h1></body></html>",
             "<html><body><h1>Two</h1></body></html>"],
            Path(tmp) / "two.pdf",
            footers=["", "Book"],
            title="Two documents",
        )
        check(
            "two documents become two pages",
            pdf_page_count(two.read_bytes()) == 2,
            str(pdf_page_count(two.read_bytes())),
        )
        check(
            "the PDF carries its title",
            b"Two documents" in two.read_bytes(),
        )
        check(
            "the PDF carries the app as creator",
            b"Glaze Analyzer" in two.read_bytes(),
        )

        width, height = pdf_page_size(payload)
        check(
            "the default PDF page is US Letter",
            round(width) == 612 and round(height) == 792,
            f"{width:g} x {height:g} pt",
        )

        label_target = Path(tmp) / "label.pdf"
        write_pdf(
            bucket_label_html(recipe, rows, mixed_on="2026-12-06", specific_gravity=1.4),
            label_target,
            page_size_mm=(101.6, 76.2),  # 4 x 3 inches
            margin_mm=4.0,
        )
        check("bucket label writes a PDF", label_target.is_file())
        check("bucket label PDF has a %PDF header", label_target.read_bytes().startswith(b"%PDF"))

        print("== PDF failure reporting ==")
        # A directory where the PDF should go: the finished file cannot be
        # swapped in, so the writer must report a real failure.
        blocked = Path(tmp) / "not-a-file"
        blocked.mkdir()
        try:
            write_pdf("<p>hello</p>", blocked)
        except RuntimeError as exc:
            check("a failed PDF says why", bool(str(exc).strip()))
        except Exception as exc:
            check("PDF failures are RuntimeError", False, type(exc).__name__)
        else:
            check("PDF failure was reported", False, "no error raised for an unwritable path")

        print("== PDF writes are swapped in ==")
        leftovers = [p for p in Path(tmp).rglob("*") if p.name.endswith(".part")]
        check("a failed write leaves no temporary file", not leftovers, str(leftovers))

        rewrite = Path(tmp) / "rewrite.pdf"
        write_pdf("<html><body><h1>x</h1></body></html>", rewrite, title="First version")
        write_pdf("<html><body><h1>x</h1></body></html>", rewrite, title="Second version")
        check(
            "a second write replaces the earlier file",
            b"Second version" in rewrite.read_bytes()
            and b"First version" not in rewrite.read_bytes(),
        )
        check(
            "a good write leaves no temporary file",
            not [p for p in Path(tmp).rglob("*") if p.name.endswith(".part")],
        )

        import ui.pdf_export as pdf_export

        keep = Path(tmp) / "keep.pdf"
        write_pdf(html_text, keep, footer="Celadon Base")
        before = keep.read_bytes()
        original_paint = pdf_export._paint_documents

        def fail(*_args, **_kwargs):
            raise RuntimeError("paint failed")

        pdf_export._paint_documents = fail
        try:
            try:
                write_pdf("<p>hello</p>", keep)
            except RuntimeError:
                check("a failed write raises RuntimeError", True)
            else:
                check("a failed write raises RuntimeError", False, "no error raised")
        finally:
            pdf_export._paint_documents = original_paint
        broken = Path(tmp) / "broken.pdf"
        original_layout = pdf_export._layout_documents

        def fail_layout(*_args, **_kwargs):
            raise ValueError("layout failed")

        pdf_export._layout_documents = fail_layout
        try:
            try:
                write_pdf("<p>hello</p>", broken)
            except RuntimeError:
                raised = True
            else:
                raised = False
        finally:
            pdf_export._layout_documents = original_layout
        check(
            "a failure after the printer starts still cleans up its file",
            raised
            and not broken.exists()
            and not [p for p in Path(tmp).rglob("*") if p.name.endswith(".part")],
        )

        check("a failed write keeps the earlier PDF whole", keep.read_bytes() == before)
        check(
            "a failed write leaves no temporary file beside the old PDF",
            not [p for p in Path(tmp).rglob("*") if p.name.endswith(".part")],
        )

        print("== page counting for a contents page ==")
        from ui.pdf_export import document_page_counts

        short = "<html><body><h1>Short</h1></body></html>"
        long_body = "".join(f"<p>Line {n} of a long sheet.</p>" for n in range(240))
        long_doc = f"<html><body><h1>Long</h1>{long_body}</body></html>"
        counted = document_page_counts([short, short, long_doc], footers=["A", "B", "C"])
        check("a short document counts as one page", counted[:2] == [1, 1], str(counted))
        check("a long document counts as more than one page", counted[2] > 1, str(counted))

        counted_book = Path(tmp) / "counted book.pdf"
        write_pdf_pages([short, short, long_doc], counted_book, footers=["A", "B", "C"])
        painted = pdf_page_count(counted_book.read_bytes())
        check(
            "the counted pages match the pages the PDF really has",
            sum(counted) == painted,
            f"counted {sum(counted)}, painted {painted}",
        )

        print("== bookmarks ==")
        from support import pdf_outline_entries

        marked = Path(tmp) / "marked.pdf"
        write_pdf_pages(
            [short, short, short],
            marked,
            footers=["", "", ""],
            bookmarks=[("First sheet", 1), ("Second \u2014 \"odd\" & \u00fc", 3)],
        )
        marked_bytes = marked.read_bytes()
        check(
            "bookmarks do not change the page count",
            pdf_page_count(marked_bytes) == 3,
            str(pdf_page_count(marked_bytes)),
        )
        entries = pdf_outline_entries(marked_bytes)
        check(
            "each bookmark is a named entry",
            [title for title, _page in entries]
            == ["First sheet", 'Second \u2014 "odd" & \u00fc'],
            repr(entries),
        )
        check(
            "a bookmark points at its page",
            [page for _title, page in entries] == [1, 3],
            repr(entries),
        )
        check(
            "a PDF written without bookmarks has no outline",
            pdf_outline_entries(counted_book.read_bytes()) == [],
        )

        book_preview = PdfPreviewDialog(marked_bytes, "Book preview")
        listed = [
            book_preview.outline.item(row).text()
            for row in range(book_preview.outline.count())
        ]
        check(
            "the preview lists the file's bookmarks",
            listed == ["First sheet", 'Second \u2014 "odd" & \u00fc'],
            repr(listed),
        )
        check(
            "the preview shows the outline when the file has bookmarks",
            not book_preview.sidebar.isHidden(),
        )
        check(
            "the preview labels the list",
            book_preview.outline_label.text() == "Outline"
            and "jump" in book_preview.outline.toolTip(),
            book_preview.outline.toolTip(),
        )
        book_preview.show()
        app.processEvents()
        book_preview.outline.itemClicked.emit(book_preview.outline.item(1))
        app.processEvents()
        check(
            "clicking an outline entry jumps to its page",
            book_preview.view.pageNavigator().currentPage() == 2,
            str(book_preview.view.pageNavigator().currentPage()),
        )
        book_preview.close()

        plain_preview = PdfPreviewDialog(counted_book.read_bytes(), "Plain preview")
        check(
            "the preview hides the outline when the file has none",
            plain_preview.outline.count() == 0 and plain_preview.sidebar.isHidden(),
        )
        plain_preview.show()
        app.processEvents()
        check(
            "a preview without bookmarks gives the pages the full width",
            plain_preview.view.geometry().x() < 20
            and plain_preview.view.width() > plain_preview.width() - 40,
            f"view at x={plain_preview.view.geometry().x()} "
            f"width={plain_preview.view.width()} of {plain_preview.width()}",
        )
        plain_preview.close()

        refused = Path(tmp) / "refused.pdf"
        bad_warnings: list[str] = []
        write_pdf_pages([short], refused, bookmarks=[("Missing", 9)], warnings=bad_warnings)
        check(
            "a page the PDF lacks is a warning, not a failure",
            len(bad_warnings) == 1 and "9" in bad_warnings[0],
            repr(bad_warnings),
        )
        check(
            "a bad bookmark still leaves a readable book",
            pdf_page_count(refused.read_bytes()) == 1
            and pdf_outline_entries(refused.read_bytes()) == [],
        )
        check(
            "a bad bookmark leaves no temporary file",
            not [p for p in Path(tmp).rglob("*") if p.name.endswith(".part")],
        )

        original_outline = pdf_export.add_outline

        def fail_outline(*_args, **_kwargs):
            raise ValueError("outline not supported")

        pdf_export.add_outline = fail_outline
        try:
            warned = Path(tmp) / "warned.pdf"
            notes: list[str] = []
            write_pdf_pages(
                [short, short], warned, bookmarks=[("A", 1)], warnings=notes
            )
        finally:
            pdf_export.add_outline = original_outline
        check(
            "an outline that cannot be added keeps the book and warns",
            pdf_page_count(warned.read_bytes()) == 2
            and notes == ["outline not supported"],
            f"pages={pdf_page_count(warned.read_bytes())} notes={notes}",
        )


def main() -> int:
    run_html_checks()
    run_pdf_checks()
    print()
    for failure in FAIL:
        print(f"[FAIL] {failure}")
    print(f"{len(PASS)} passed, {len(FAIL)} failed")
    return 0 if not FAIL else 1


if __name__ == "__main__":
    sys.exit(main())

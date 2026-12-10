"""
Shareable recipe output: the plain-text recipe and the recipe card image.

Run with the offscreen Qt platform:
    QT_QPA_PLATFORM=offscreen python tests/verify_recipe_card.py

The database is a throwaway seeded copy. Every image is rendered for real and
checked for actual pixels -- a pixmap that exists but is one flat colour is not
a card.
"""

from __future__ import annotations

import os
import sys
import tempfile
from dataclasses import replace
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtCore import QRect
from PySide6.QtGui import QColor, QImage, QPainter, QPixmap
from PySide6.QtWidgets import QApplication

from support import seeded_conn

from core.export import (
    bench_sheet_rows,
    base_grams,
    recipe_as_text,
    total_grams,
)
from core.layering import TOP_FIRST, compute_layered_chemistry
from core.models import Recipe, RecipeItem, add_recipe, get_recipe, list_materials
from ui.recipe_card import render_recipe_card, save_recipe_card

passed: list[str] = []
failed: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> bool:
    if condition:
        passed.append(name)
        print(f"[PASS] {name}")
        return True
    failed.append(name)
    print(f"[FAIL] {name}" + (f" -- {detail}" if detail else ""))
    return False


def distinct_colours(pixmap: QPixmap, step: int = 17) -> set[int]:
    """A sample of the card's colours; one flat fill gives a set of size 1."""
    image = pixmap.toImage()
    colours: set[int] = set()
    for x in range(0, image.width(), step):
        for y in range(0, image.height(), step):
            colours.add(image.pixel(x, y))
    return colours


def make_photo(path: Path) -> Path:
    image = QImage(400, 300, QImage.Format.Format_RGB32)
    image.fill(QColor("#c94f2e"))
    painter = QPainter(image)
    painter.fillRect(QRect(0, 0, 400, 90), QColor("#f2c14e"))
    painter.end()
    image.save(str(path))
    return path


def main() -> int:
    app = QApplication.instance() or QApplication([])  # noqa: F841 - keeps Qt alive
    conn = seeded_conn("recipe_card")
    materials = list_materials(conn)
    materials_by_id = {material.id: material for material in materials}
    chosen = materials[:4]

    recipe = Recipe(
        id=None,
        name="Card Test Glaze",
        target_cone="cone 6",
        notes="A test note for the card.",
        amount_unit="percent",
        batch_weight=1000.0,
        batch_weight_unit="g",
        items=[
            RecipeItem(None, 0, chosen[0].id, 40.0),
            RecipeItem(None, 0, chosen[1].id, 30.0),
            RecipeItem(None, 0, chosen[2].id, 30.0),
            RecipeItem(None, 0, chosen[3].id, 2.0, is_addition=True),
        ],
    )
    recipe.id = add_recipe(conn, recipe)
    recipe = get_recipe(conn, recipe.id)
    rows = bench_sheet_rows(recipe, materials_by_id, recipe.batch_weight)

    top_recipe = Recipe(
        id=None,
        name="Iron Top",
        target_cone="cone 6",
        amount_unit="percent",
        batch_weight=1000.0,
        batch_weight_unit="g",
        items=[
            RecipeItem(None, 0, chosen[1].id, 60.0),
            RecipeItem(None, 0, chosen[2].id, 40.0),
        ],
    )
    top_recipe.id = add_recipe(conn, top_recipe)
    layer = compute_layered_chemistry(conn, recipe.id, top_recipe.id, 2, 1, TOP_FIRST)

    # ===================================================================
    # Plain-text recipe
    # ===================================================================
    print("== plain-text recipe ==")
    text = recipe_as_text(recipe, rows)

    check("text starts with the recipe name", text.startswith("Card Test Glaze"), text.splitlines()[0])
    check("text carries the target cone", "Cone: cone 6" in text)
    check("text carries the batch", "Batch: 1000 g" in text)
    check("text has one line per material", len([line for line in text.splitlines() if line.strip()]) >= len(rows) + 3)
    check(
        "a base row reads as name plus stored percent",
        f"{chosen[0].name}  40%" in text,
        text,
    )
    check("an addition is prefixed with '+'", f"+ {chosen[3].name}  2%" in text)
    check(
        "additions come after every base row",
        text.index(f"+ {chosen[3].name}") > max(text.index(f"{m.name}  ") for m in chosen[:3]),
    )
    check("the notes are included", "Notes:" in text and "A test note for the card." in text)
    check("the export is plain text, not HTML", "<html" not in text.lower() and "&lt;" not in text)

    grams_recipe = Recipe(
        id=None,
        name="Grams Glaze",
        target_cone="cone 10",
        amount_unit="grams",
        batch_weight=750.0,
        items=[
            RecipeItem(None, 0, chosen[0].id, 500.0, amount_unit="grams"),
            RecipeItem(None, 0, chosen[1].id, 250.0, amount_unit="grams"),
        ],
    )
    grams_rows = bench_sheet_rows(grams_recipe, materials_by_id, None)
    grams_text = recipe_as_text(grams_recipe, grams_rows)
    check("a grams recipe keeps its grams", f"{chosen[0].name}  500 g" in grams_text, grams_text)
    check("a grams recipe says it is saved in grams", "saved in grams" in grams_text)

    empty_text = recipe_as_text(Recipe(id=None, name="", items=[]), [])
    check("an untitled recipe still has a name", empty_text.startswith("Untitled recipe"), empty_text)
    check("an empty recipe says so", "No materials in this recipe." in empty_text)

    # ===================================================================
    # Recipe card image
    # ===================================================================
    print("== recipe card image ==")
    card = render_recipe_card(recipe, rows)
    check("the card is a real pixmap", not card.isNull())
    check("the card uses the requested width", card.width() == 1000, str(card.width()))
    check("the card has room for its content", card.height() >= 1400, str(card.height()))
    check("the card is not a flat fill", len(distinct_colours(card)) > 5, str(len(distinct_colours(card))))
    check(
        "base and total grams are the real ones",
        base_grams(rows) == 1000.0 and total_grams(rows) == 1020.0,
        f"{base_grams(rows)} / {total_grams(rows)}",
    )
    layered_card = render_recipe_card(recipe, rows, layer=layer)
    check("a layered card renders", not layered_card.isNull())
    check(
        "a layered card makes room for the block",
        layered_card.height() > card.height(),
        f"{layered_card.height()} vs {card.height()}",
    )
    check("a layered card keeps the requested width", layered_card.width() == card.width())
    check("a layered card is not blank", len(distinct_colours(layered_card)) > 5)

    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        saved = save_recipe_card(card, tmp_path / "card")
        check("a card with no suffix is saved as PNG", saved.suffix == ".png", str(saved))
        check("the saved card exists", saved.is_file())
        check("the saved card is not empty", saved.stat().st_size > 1000, f"{saved.stat().st_size} bytes")
        reloaded = QPixmap(str(saved))
        check("the saved card reloads as an image", not reloaded.isNull())
        check(
            "the reloaded card keeps its size",
            (reloaded.width(), reloaded.height()) == (card.width(), card.height()),
            f"{reloaded.width()}x{reloaded.height()}",
        )

        photo_path = make_photo(tmp_path / "hero.png")
        with_photo = render_recipe_card(recipe, rows, photo_path=str(photo_path))
        check("a card with a photo renders", not with_photo.isNull())
        check(
            "the photo is drawn in the photo area",
            with_photo.toImage().pixelColor(500, 120) != card.toImage().pixelColor(500, 120),
        )
        check(
            "a photo card is not a flat fill",
            len(distinct_colours(with_photo)) > 5,
        )

        missing = render_recipe_card(recipe, rows, photo_path=str(tmp_path / "missing.png"))
        check("a missing photo falls back to the placeholder", not missing.isNull())
        check(
            "a missing photo does not change the card size",
            (missing.width(), missing.height()) == (card.width(), card.height()),
        )

        broken_path = tmp_path / "broken.png"
        broken_path.write_bytes(b"this is not a PNG")
        broken = render_recipe_card(recipe, rows, photo_path=str(broken_path))
        check("a broken photo file does not crash the card", not broken.isNull())
        check("a broken photo still has content", len(distinct_colours(broken)) > 5)

        grams_card = render_recipe_card(grams_recipe, grams_rows)
        check("a grams recipe renders a card", not grams_card.isNull())
        check("a grams card is not blank", len(distinct_colours(grams_card)) > 5)

        long_recipe = replace(
            recipe,
            name="A very long glaze name " * 12,
            notes="A long note that must wrap instead of running off the card. " * 40,
        )
        long_card = render_recipe_card(long_recipe, rows)
        check("a very long name and note still render", not long_card.isNull())
        check("a long card is not blank", len(distinct_colours(long_card)) > 5)
        check("a long card keeps the requested width", long_card.width() == 1000)

        empty_card = render_recipe_card(Recipe(id=None, name="", items=[]), [])
        check("an empty recipe renders a card", not empty_card.isNull())
        check("an empty card is not blank", len(distinct_colours(empty_card)) > 3)

    print()
    print(f"{len(passed)} passed, {len(failed)} failed")
    if failed:
        print("\nFAILURES:")
        for failure in failed:
            print(f"  - {failure}")
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())

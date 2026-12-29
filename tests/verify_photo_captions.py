"""
Photo captions and order: every firing photo can carry a short caption, and the
photos can be moved earlier or later inside their own firing test.

Why this suite exists: photo_paths already fixes the order photos are listed
in, but the list was the only thing stored -- so reordering had to rewrite the
list, and a caption had nowhere to live at all. Captions are now keyed by path
(schema 16), which is what keeps a caption on its own photo when the list is
reordered or one photo is removed.

Run: python tests/verify_photo_captions.py
"""

from __future__ import annotations

import os
import sys
import types
from pathlib import Path

# Must be set before PySide6 is imported.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parent.parent
TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(TESTS))

from PySide6.QtWidgets import QApplication

from core.firing_photos import (
    MAX_CAPTION_LENGTH,
    clean_caption,
    forget_photo_caption,
    move_photo,
    photo_entries,
    photo_label,
    set_photo_caption,
)
from core.models import (
    FiringTest,
    Recipe,
    add_firing_test,
    get_firing_test,
    list_materials,
    save_recipe,
    update_firing_test,
)
from core.recipe_files import data_dir
from support import seeded_conn
from ui.firing_test_dialog import FiringTestDialog
from ui.photo_gallery import PhotoGallery

import ui.firing_test_dialog as firing_test_dialog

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


app = QApplication.instance() or QApplication([])
conn = seeded_conn("photo_captions")

materials = [m for m in list_materials(conn) if m.oxide_analysis][:2]
recipe_id = save_recipe(
    conn,
    Recipe(
        id=None,
        name="Caption test",
        target_cone="6",
        notes="",
        amount_unit="percent",
        batch_weight=1000.0,
        batch_weight_unit="g",
        tags="",
    ),
    [(m.id, 50.0, "percent", False) for m in materials],
)

folder = data_dir(conn) / "recipe_files" / str(recipe_id)
folder.mkdir(parents=True, exist_ok=True)
(folder / "a.jpg").write_bytes(b"first")
(folder / "b.jpg").write_bytes(b"second")
first_path = f"recipe_files/{recipe_id}/a.jpg"
second_path = f"recipe_files/{recipe_id}/b.jpg"

test_id = add_firing_test(
    conn,
    FiringTest(
        id=None,
        recipe_id=recipe_id,
        date_fired="2026-05-01",
        surface_result="Glossy",
        photo_paths=[first_path, second_path],
    ),
)

print("== a new firing test has uncaptioned photos in the order added ==")
stored = get_firing_test(conn, test_id)
check("the caption map starts empty", stored.photo_captions == {}, str(stored.photo_captions))
check(
    "the photos keep the order they were added in",
    stored.photo_paths == [first_path, second_path],
    str(stored.photo_paths),
)
check(
    "every photo reads as uncaptioned",
    photo_entries(stored) == [(first_path, ""), (second_path, "")],
    str(photo_entries(stored)),
)

print("== captions are cleaned and stored by path ==")
check("surrounding spaces go", clean_caption("  rim  ") == "rim")
check("a line break becomes one space", clean_caption("rim\noff white") == "rim off white")
check("runs of spaces collapse", clean_caption("a    b") == "a b")
check(
    "a long caption is cut to the limit",
    len(clean_caption("x" * (MAX_CAPTION_LENGTH + 40))) == MAX_CAPTION_LENGTH,
)
check("an empty caption stays empty", clean_caption("   ") == "")

check("a caption on a photo of the test is stored", set_photo_caption(conn, test_id, first_path, " rim "))
reloaded = get_firing_test(conn, test_id)
check("the caption is stored under its photo's path", reloaded.photo_captions == {first_path: "rim"}, str(reloaded.photo_captions))
check(
    "the photo reads with its caption",
    photo_entries(reloaded)[0] == (first_path, "rim"),
    str(photo_entries(reloaded)[0]),
)
check(
    "the other photo stays uncaptioned",
    photo_entries(reloaded)[1] == (second_path, ""),
    str(photo_entries(reloaded)[1]),
)
check(
    "a list row shows the file name then the caption",
    photo_label(first_path, "rim") == "a.jpg -- rim",
    photo_label(first_path, "rim"),
)
check("an uncaptioned list row is just the file name", photo_label(first_path, "") == "a.jpg")

check(
    "a path the test does not hold is refused",
    set_photo_caption(conn, test_id, f"recipe_files/{recipe_id}/missing.jpg", "wrong") is False,
)
check(
    "the refused caption changed nothing",
    get_firing_test(conn, test_id).photo_captions == {first_path: "rim"},
    str(get_firing_test(conn, test_id).photo_captions),
)

check("an empty caption clears the photo's", set_photo_caption(conn, test_id, first_path, ""))
check("the cleared caption is gone", get_firing_test(conn, test_id).photo_captions == {})

print("== a move changes only the order, never the captions ==")
set_photo_caption(conn, test_id, first_path, "rim")
set_photo_caption(conn, test_id, second_path, "foot")
check("moving the second photo up succeeds", move_photo(conn, test_id, second_path, -1))
reloaded = get_firing_test(conn, test_id)
check(
    "the moved photo is now first",
    reloaded.photo_paths == [second_path, first_path],
    str(reloaded.photo_paths),
)
check(
    "each caption stayed on its own photo",
    photo_entries(reloaded) == [(second_path, "foot"), (first_path, "rim")],
    str(photo_entries(reloaded)),
)
check("the first photo cannot move earlier", move_photo(conn, test_id, second_path, -1) is False)
check(
    "the refused move left the order alone",
    get_firing_test(conn, test_id).photo_paths == [second_path, first_path],
)
check("the last photo cannot move later", move_photo(conn, test_id, first_path, 1) is False)
check(
    "the bottom refusal also left the order alone",
    get_firing_test(conn, test_id).photo_paths == [second_path, first_path],
)
check("an unknown photo cannot be moved", move_photo(conn, test_id, "nope.jpg", 1) is False)
check("a zero move is a no-op", move_photo(conn, test_id, first_path, 0) is False)

print("== a removed photo forgets its caption ==")
forget_photo_caption(conn, test_id, first_path)
check(
    "the removed photo's caption is dropped",
    get_firing_test(conn, test_id).photo_captions == {second_path: "foot"},
    str(get_firing_test(conn, test_id).photo_captions),
)
forget_photo_caption(conn, test_id, "never-there.jpg")
check(
    "forgetting an unknown photo changes nothing",
    get_firing_test(conn, test_id).photo_captions == {second_path: "foot"},
)

print("== an ordinary save carries the captions ==")
save_copy = get_firing_test(conn, test_id)
save_copy.photo_captions = {second_path: "foot", first_path: "rim edge"}
save_copy.photo_paths = [first_path, second_path]
update_firing_test(conn, save_copy)
reloaded = get_firing_test(conn, test_id)
check(
    "the saved captions are stored",
    reloaded.photo_captions == {second_path: "foot", first_path: "rim edge"},
    str(reloaded.photo_captions),
)
check(
    "the saved order is stored",
    reloaded.photo_paths == [first_path, second_path],
    str(reloaded.photo_paths),
)

print("== the gallery shows and edits the current photo ==")
gallery = PhotoGallery(conn)
gallery.set_recipe(recipe_id)
check("the gallery found both photos", len(gallery._photos) == 2, str(len(gallery._photos)))
check(
    "the footer names the photo's caption",
    "rim edge" in gallery.caption_label.text(),
    gallery.caption_label.text(),
)
check(
    "the caption box is filled with the current caption",
    gallery.caption_edit.text() == "rim edge",
    gallery.caption_edit.text(),
)
check("a move earlier is off at the first photo", gallery.move_up_btn.isEnabled() is False)
check("a move later is offered at the first photo", gallery.move_down_btn.isEnabled() is True)

gallery.caption_edit.setText("crazing at the rim")
gallery.save_caption_btn.click()
check(
    "saving the caption box stores it on the current photo",
    get_firing_test(conn, test_id).photo_captions.get(first_path) == "crazing at the rim",
    str(get_firing_test(conn, test_id).photo_captions),
)

gallery.move_down_btn.click()
check(
    "moving later reorders the stored photos",
    get_firing_test(conn, test_id).photo_paths == [second_path, first_path],
    str(get_firing_test(conn, test_id).photo_paths),
)
check(
    "the same photo stays on screen after the move",
    gallery._photos[gallery._index][1] == first_path,
    str(gallery._photos[gallery._index]),
)
check("a move later is off at the last photo", gallery.move_down_btn.isEnabled() is False)
check("a move earlier is offered at the last photo", gallery.move_up_btn.isEnabled() is True)
check(
    "the moved photo kept its own caption",
    "crazing at the rim" in gallery.caption_label.text(),
    gallery.caption_label.text(),
)

gallery.set_recipe(None)
check("clearing the recipe empties the gallery", gallery._photos == [])
check("the caption box is disabled with no photos", gallery.caption_edit.isEnabled() is False)

print("== the firing-test dialog lists, captions and reorders ==")
dialog = FiringTestDialog(conn, recipe_id, existing_test=get_firing_test(conn, test_id))
check("the dialog lists both photos", dialog.photo_list.count() == 2, str(dialog.photo_list.count()))
check(
    "the dialog row shows the stored caption",
    "crazing at the rim" in dialog.photo_list.item(1).text(),
    dialog.photo_list.item(1).text(),
)
dialog.photo_list.setCurrentRow(0)
firing_test_dialog.QInputDialog = types.SimpleNamespace(
    getText=lambda *_a, **_k: ("foot edge", True)
)
dialog._on_edit_caption()
check(
    "the typed caption is staged on the photo",
    dialog._photo_captions.get(second_path) == "foot edge",
    str(dialog._photo_captions),
)
check(
    "the dialog row picks up the new caption",
    "foot edge" in dialog.photo_list.item(0).text(),
    dialog.photo_list.item(0).text(),
)
dialog._on_move_photo(1)
check(
    "the dialog can move a photo later",
    dialog._photo_paths == [first_path, second_path],
    str(dialog._photo_paths),
)
dialog._on_move_photo(1)
check(
    "a move past the end changes nothing",
    dialog._photo_paths == [first_path, second_path],
    str(dialog._photo_paths),
)
dialog._on_accept()
saved_row = get_firing_test(conn, test_id)
check(
    "saving the dialog stores the staged caption",
    saved_row.photo_captions.get(second_path) == "foot edge",
    str(saved_row.photo_captions),
)
check(
    "saving the dialog stores the staged order",
    saved_row.photo_paths == [first_path, second_path],
    str(saved_row.photo_paths),
)

print("== removing a photo waits for Save, and Cancel cleans up a new copy ==")
staged_dialog = FiringTestDialog(conn, recipe_id, existing_test=get_firing_test(conn, test_id))
staged_dialog.photo_list.setCurrentRow(0)
staged_dialog._on_remove_photo()
check(
    "removing a photo from the list keeps the file and stored row for now",
    (folder / "a.jpg").is_file()
    and staged_dialog._photo_paths == [second_path]
    and get_firing_test(conn, test_id).photo_paths == [first_path, second_path],
    f"paths={staged_dialog._photo_paths}",
)
staged_dialog.reject()
check(
    "cancelling keeps the stored photos and files",
    (folder / "a.jpg").is_file()
    and get_firing_test(conn, test_id).photo_paths == [first_path, second_path],
    str(get_firing_test(conn, test_id).photo_paths),
)
another_dialog = FiringTestDialog(conn, recipe_id, existing_test=get_firing_test(conn, test_id))
(folder / "new.jpg").write_bytes(b"new copy")
new_path = f"recipe_files/{recipe_id}/new.jpg"
another_dialog._photo_paths.append(new_path)
another_dialog._added_photo_paths.append(new_path)
another_dialog.reject()
check("cancelling removes a newly copied photo file", not (folder / "new.jpg").exists())

print()
print(f"{len(passed)} passed, {len(failures)} failed")
for name in failures:
    print(f"  FAILED: {name}")
sys.exit(0 if not failures else 1)

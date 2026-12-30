"""
Bring the recipes made on the phone into the library
(File -> Import phone recipes...).

The phone app writes one small JSON file (see the phone app's core/export.js):

    {"format": "glaze-phone-recipes", "version": 1, "made": "2026-12-10",
     "materials": "database",
     "recipes": [{"id": "...", "name": "Floating Blue", "cone": "cone 6",
                  "unit": "percent", "notes": "Fired well", "tags": "blue",
                  "batchWeight": 2000, "batchWeightUnit": "g",
                  "items": [{"name": "Silica", "amount": 25,
                             "isAddition": false}]}]}

It holds material names and amounts only, so every row is matched by name
against the library here. Reading and planning are pure -- no Qt -- so the
whole plan can be tested headlessly (tests/verify_phone_import.py).

Three rules keep a second import from making copies:

* a phone id that came in before updates its recipe, unless the phone saved it
  no later than the copy that came in before -- then the file is an older
  copy and it is left alone ("old");
* a recipe the phone copied out of this library (its id is "desktop-<id>",
  saved again as "desktop-desktop-<id>") updates that recipe the first time
  it comes back, instead of being added as a copy;
* a recipe with the same name and the same rows, or rows already in the
  library, is left alone ("same") -- unless its note, tags or batch size
  changed, which still comes in as an update, because the phone has no other
  way to send those fields;
* a phone recipe whose desktop copy was edited here after the last import is
  left alone too ("conflict"), because the phone's save time cannot know about
  that edit; a note, tag or batch size typed here counts as an edit; the
  window can offer to replace the copy, and does not by default;
* a recipe with the same name but different rows is added as "Name (phone)".

A row whose material is not in the library is refused and named, never guessed.
After a good import the dialog removes the file, so an old copy cannot come
back by accident (see may_delete_source).
"""

from __future__ import annotations

import base64
import binascii
import json
import math
import re
import shutil
import sqlite3
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Optional

from core import models, recipe_files

FORMAT = "glaze-phone-recipes"
VERSION = 1

# The batch units the desktop offers. A phone file that says anything else
# leaves the copy here at its own unit rather than guessing.
BATCH_UNITS = ("g", "kg", "lb", "oz")

# The keys the phone export adds after the rows. The desktop reads these names
# and the phone's core/export.js writes them; the contract check in
# tests/verify_phone_import.py compares the two so a rename on one side cannot
# break an import in silence.
CARRIED_KEYS = (
    "notes",
    "tags",
    "batchWeight",
    "batchWeightUnit",
)

# A recipe the phone copied out of this library keeps this program's id in its
# own id: the phone names it "desktop-<id>" when it reads the database, and
# saving it prefixes that again ("desktop-desktop-<id>"). One or more prefixes,
# then a number, is a recipe that started here.
_ORIGIN_ID = re.compile(r"^(?:desktop-)+(\d+)$")

ADD = "add"
COPY = "copy"
UPDATE = "update"
SAME = "same"
SKIP = "skip"
OLD = "old"
CONFLICT = "conflict"
# The user's own answer for a whole recipe: not this one. It is not the same
# as a skip, which means the file's material names could not be matched.
LEAVE = "leave"

# What each action means, in the words the dialog shows.
ACTION_TEXT = {
    ADD: "Add as a new recipe",
    COPY: "Add as a copy, because a recipe with this name is already different",
    UPDATE: "Update the recipe this phone recipe came in as before",
    SAME: "Already in your library, the same rows — nothing to do",
    SKIP: "Skip — no row matched a material in your library",
    OLD: "Older than the copy in your library — kept as it is",
    CONFLICT: "Your copy changed here since the last import — kept as it is",
    LEAVE: "Left out by you — not brought in",
}


@dataclass
class PhoneFiring:
    """One firing result and its photo, as the phone wrote it."""

    phone_id: str
    date: str = ""
    cone: str = ""
    atmosphere: str = ""
    surface: str = ""
    defects: list[str] = field(default_factory=list)
    notes: str = ""
    photo_name: str = ""
    photo_data: str = ""  # base64, with no data: prefix


@dataclass
class PhoneRecipe:
    """One recipe as the phone wrote it."""

    phone_id: str
    name: str
    cone: str = ""
    # "grams" or "percent"; None when the file does not say (an older app).
    # Without this, a 300 g recipe comes back as 300 %.
    unit: Optional[str] = None
    items: list[dict] = field(default_factory=list)  # name, amount, is_addition
    saved_at: int = 0  # when the phone last saved it, in ms; 0 = not in the file
    # A note, tag or batch size changed on the phone. None means the file does
    # not say (an older app), so the copy here keeps its own; "" means the
    # phone cleared it.
    notes: Optional[str] = None
    tags: Optional[str] = None
    batch_weight: Optional[float] = None
    batch_weight_unit: Optional[str] = None
    firings: list[PhoneFiring] = field(default_factory=list)


@dataclass
class PhoneExport:
    """The whole file."""

    recipes: list[PhoneRecipe] = field(default_factory=list)
    made: str = ""
    materials: str = ""
    path: Optional[Path] = None


@dataclass
class PlannedRow:
    """What will happen to one phone recipe."""

    recipe: PhoneRecipe
    action: str
    recipe_id: Optional[int] = None
    new_name: str = ""
    unmatched: list[str] = field(default_factory=list)
    # The recipe's rows already matched to this library, as
    # (material id, amount, is an addition). A name the user matched by hand
    # is in here too, so the write and the preview never look a name up again.
    items: list[tuple[int, float, bool]] = field(default_factory=list)
    # The same rows as `items`, each with the phone's own name: (phone name,
    # material id, amount, is an addition). `items` alone cannot say which
    # name wrote what, and the duplicate warning needs to name both.
    item_sources: list[tuple[str, int, float, bool]] = field(default_factory=list)
    note: str = ""
    # Set by the window when the user ticks "use the phone's rows" for a
    # recipe whose desktop copy changed since the last import.
    replace: bool = False
    # The whole recipe is ticked "Bring in?" in the window. Unticking it is
    # the user's answer for a recipe they do not want, and nothing is written
    # for it -- not even its phone id, so a later file can bring it in as new.
    include: bool = True
    # (label, value here, value from the phone) for each note, tag or batch
    # field this file would change. Filled for an update or a conflict only.
    changes: list[tuple[str, str, str]] = field(default_factory=list)

    @property
    def effective_action(self) -> str:
        """What will really happen: a ticked conflict or older copy is an update.

        An older copy means the phone's clock is behind, not that the work is
        worse. The tick is the user's answer to that, and the only way to take
        it in; without the tick the copy here stays and the file stays too.
        """
        if not self.include:
            return LEAVE
        if self.action in (CONFLICT, OLD) and self.replace:
            return UPDATE
        return self.action

    @property
    def action_text(self) -> str:
        text = ACTION_TEXT.get(self.effective_action, self.effective_action)
        if self.effective_action == COPY:
            text = f'{text}: "{self.new_name}"'
        return text

    @property
    def preview_text(self) -> str:
        """The note, tags and batch this row would change, in one sentence.

        Empty for a row that writes nothing. The window shows it when the user
        selects a row, so a note typed on an older phone cannot overwrite a
        note typed here unseen.
        """
        if not self.changes:
            if self.effective_action == UPDATE:
                return "The rows change. The note, tags and batch size stay as they are."
            return ""
        parts = [
            f"{label}: \u201c{before or '(empty)'}\u201d \u2192 \u201c{after or '(empty)'}\u201d"
            for label, before, after in self.changes
        ]
        return "Your copy \u2192 the phone: " + "; ".join(parts) + "."


@dataclass
class ImportSummary:
    """What the import did, for the status bar and the dialog."""

    added: int = 0
    copied: int = 0
    updated: int = 0
    same: int = 0
    skipped: int = 0
    older: int = 0
    conflicts: int = 0
    # Recipes the user unticked in the window. Not a skip: the file's names
    # matched, the user simply does not want that recipe.
    left_out: int = 0
    # How many updated recipes had each carried field changed by this import.
    # The name and cone an update wrote over the copy here (schema 13).
    name_changed: int = 0
    cone_changed: int = 0
    notes_changed: int = 0
    tags_changed: int = 0
    batch_changed: int = 0
    # Firing results brought in with this file, and ones already here.
    firings_added: int = 0
    firings_existing: int = 0
    unmatched: list[str] = field(default_factory=list)

    @property
    def fields_changed(self) -> list[str]:
        """The fields at least one updated recipe changed."""
        names = []
        if self.name_changed:
            names.append("name")
        if self.cone_changed:
            names.append("cone")
        if self.notes_changed:
            names.append("note")
        if self.tags_changed:
            names.append("tags")
        if self.batch_changed:
            names.append("batch size")
        return names

    @property
    def message(self) -> str:
        parts = []
        if self.added:
            parts.append(f"{self.added} added")
        if self.copied:
            parts.append(f"{self.copied} added as copies")
        if self.updated:
            parts.append(f"{self.updated} updated")
        if self.same:
            parts.append(f"{self.same} already in your library")
        if self.skipped:
            parts.append(f"{self.skipped} skipped")
        if self.older:
            parts.append(f"{self.older} older copy kept as it is")
        if self.conflicts:
            parts.append(
                f"{self.conflicts} kept because your copy changed here since "
                "the last import"
            )
        if self.left_out:
            parts.append(f"{self.left_out} left out by you")
        text = "Phone recipes: " + (", ".join(parts) if parts else "nothing to do") + "."
        fields = _field_phrase(self.fields_changed)
        if fields:
            # A sentence of its own, so it starts with a capital letter. The
            # history line puts the same words after a dash, where they stay
            # lower case.
            text += " " + fields[:1].upper() + fields[1:] + "."
        firing_parts = _firing_parts(self.firings_added, self.firings_existing)
        if firing_parts:
            text += " Firing results: " + ", ".join(firing_parts) + "."
        if self.unmatched:
            names = sorted(set(self.unmatched))
            text += " Not in your library: " + ", ".join(names) + "."
        return text

    @property
    def changed(self) -> bool:
        return bool(self.added or self.copied or self.updated or self.firings_added)


# ---------------------------------------------------------------------
# Reading the file
# ---------------------------------------------------------------------

def _clean_item(item: object) -> Optional[dict]:
    if not isinstance(item, dict):
        return None
    name = str(item.get("name") or "").strip()
    try:
        amount = float(item.get("amount") or 0)
    except (TypeError, ValueError):
        return None
    if not name or not math.isfinite(amount) or amount <= 0:
        return None
    return {
        "name": name,
        "amount": amount,
        "is_addition": bool(item.get("isAddition")),
    }


def _saved_at(value: object) -> int:
    """The phone's save time in ms, or 0 when the file does not say."""
    try:
        return max(0, int(value or 0))
    except (OverflowError, TypeError, ValueError):
        return 0


def _unit(value: object) -> Optional[str]:
    """The file's unit for its amounts; None when it does not say or is not known."""
    text = str(value or "").strip().lower()
    return text if text in ("grams", "percent") else None


def _text_field(entry: dict, key: str) -> Optional[str]:
    """A text field that may be absent. Absent is None, not an empty string.

    The difference matters: a missing key is an older phone app, so the copy
    here keeps its note; an empty value is the phone saying it cleared it.
    """
    if key not in entry:
        return None
    return str(entry.get(key) or "").strip()


def _weight(value: object) -> Optional[float]:
    """The batch weight. None when it is absent, not a number, or not above zero."""
    if value is None or value == "":
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) and number > 0 else None


def _batch_unit(value: object) -> Optional[str]:
    """The batch unit, when it is one this program offers."""
    text = str(value or "").strip().lower()
    return text if text in BATCH_UNITS else None


def _clean_firing(raw: object) -> Optional[PhoneFiring]:
    """One firing record from the phone. Records without an id are dropped so
    a second import cannot make a duplicate."""
    if not isinstance(raw, dict):
        return None
    phone_firing_id = str(raw.get("id") or "").strip()
    if not phone_firing_id:
        return None
    defects_raw = raw.get("defects")
    if isinstance(defects_raw, list):
        parts = defects_raw
    else:
        parts = re.split(r"[,\r\n]+", str(defects_raw or ""))
    defects: list[str] = []
    seen: set[str] = set()
    for part in parts:
        text = str(part or "").strip()
        key = text.lower()
        if text and key not in seen:
            seen.add(key)
            defects.append(text)
    photo_name = ""
    photo_data = ""
    photo = raw.get("photo")
    if isinstance(photo, dict):
        photo_name = str(photo.get("name") or "").strip()
        data = str(photo.get("data") or "").strip()
        if data.startswith("data:") and "," in data:
            data = data.split(",", 1)[1]
        photo_data = re.sub(r"\s+", "", data)
    return PhoneFiring(
        phone_id=phone_firing_id,
        date=str(raw.get("date") or "").strip(),
        cone=str(raw.get("cone") or "").strip(),
        atmosphere=str(raw.get("atmosphere") or "").strip(),
        surface=str(raw.get("surface") or "").strip(),
        defects=defects,
        notes=str(raw.get("notes") or "").strip(),
        photo_name=photo_name,
        photo_data=photo_data,
    )


def parse_export(text: str, path: Optional[Path] = None) -> PhoneExport:
    """Read the file's text. Raises ValueError with a sentence the user can act on."""
    try:
        data = json.loads((text or "").lstrip("\ufeff"))
    except ValueError as exc:
        raise ValueError(
            "This file is not readable. Choose the file the phone app made, "
            "phone-recipes-YYYY-MM-DD.json."
        ) from exc
    if not isinstance(data, dict) or data.get("format") != FORMAT:
        raise ValueError(
            "This is not a phone recipe file: it has no "
            f'"{FORMAT}" mark.'
        )
    try:
        version = int(data.get("version") or 0)
    except (TypeError, ValueError):
        version = 0
    if version > VERSION:
        raise ValueError(
            "This file was made by a newer phone app than this program. "
            "Update the desktop program first."
        )

    raw_recipes = data.get("recipes")
    if raw_recipes is None:
        raw_recipes = []
    if not isinstance(raw_recipes, list):
        raise ValueError(
            "This file is not readable. Choose the file the phone app made, "
            "phone-recipes-YYYY-MM-DD.json."
        )
    recipes: list[PhoneRecipe] = []
    for entry in raw_recipes:
        if not isinstance(entry, dict):
            continue
        raw_items = entry.get("items")
        if not isinstance(raw_items, list):
            raw_items = []
        items = [item for item in (_clean_item(raw) for raw in raw_items) if item]
        raw_firings = entry.get("firings")
        firings = [
            firing
            for firing in (
                _clean_firing(raw) for raw in (raw_firings if isinstance(raw_firings, list) else [])
            )
            if firing
        ]
        recipes.append(
            PhoneRecipe(
                phone_id=str(entry.get("id") or "").strip() or f"unnamed-{len(recipes)}",
                name=str(entry.get("name") or "").strip() or "Untitled",
                cone=str(entry.get("cone") or "").strip(),
                unit=_unit(entry.get("unit")),
                items=items,
                saved_at=_saved_at(entry.get("savedAt")),
                notes=_text_field(entry, "notes"),
                tags=_text_field(entry, "tags"),
                batch_weight=_weight(entry.get("batchWeight")),
                batch_weight_unit=_batch_unit(entry.get("batchWeightUnit")),
                firings=firings,
            )
        )
    return PhoneExport(
        recipes=recipes,
        made=str(data.get("made") or ""),
        materials=str(data.get("materials") or ""),
        path=path,
    )


def default_downloads_dir() -> Path:
    """Where the phone's file lands on this computer."""
    return Path.home() / "Downloads"


def _is_export_name(name: str) -> bool:
    lowered = name.lower()
    return lowered.startswith("phone-recipes-") and lowered.endswith(".json")


def find_newest_export(folder: Path | str, depth: int = 3) -> Optional[Path]:
    """The newest phone-recipes-*.json in a folder or its subfolders.

    Safari can save the file into a subfolder of Downloads (an iPhone uses
    "Mobile Devices"), so the top level alone is not enough. `depth` counts
    levels: 3 means the folder itself and the two levels of subfolders under
    it, which covers that case and keeps the search bounded on a Downloads
    folder with a lot in it. Returns None when there is nothing to find.
    """
    root = Path(folder)
    newest: Optional[Path] = None
    newest_time = 0.0
    level_folders = [(root, 1)]
    while level_folders:
        current, level = level_folders.pop()
        try:
            entries = list(current.iterdir())
        except OSError:
            continue
        for entry in entries:
            try:
                if entry.is_dir():
                    if level < depth:
                        level_folders.append((entry, level + 1))
                    continue
                if not entry.is_file() or not _is_export_name(entry.name):
                    continue
                modified = entry.stat().st_mtime
            except OSError:
                continue
            if modified >= newest_time:
                newest, newest_time = entry, modified
    return newest


def read_export(path: Path | str) -> PhoneExport:
    """Read a phone file from disk. Raises ValueError for a file it cannot use."""
    path = Path(path)
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise ValueError(f"Could not read {path.name}: {exc}") from exc
    # utf-8-sig accepts a byte-order mark, which Windows tools sometimes add.
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError(
            f"Could not read {path.name}: it is not UTF-8 text. "
            "Choose the file the phone app made, phone-recipes-YYYY-MM-DD.json."
        ) from exc
    return parse_export(text, path)


# ---------------------------------------------------------------------
# Writing the file (desktop -> phone)
# ---------------------------------------------------------------------

# The name the window suggests. It is deliberately not phone-recipes-*.json:
# find_newest_export looks for those names in Downloads, and a file written
# here must never be offered back as a phone file to import.
EXPORT_PREFIX = "desktop-recipes-"


def export_file_name(day: Optional[date] = None) -> str:
    """The name the window suggests: desktop-recipes-YYYY-MM-DD.json."""
    return f"{EXPORT_PREFIX}{(day or date.today()).isoformat()}.json"


def phone_id(recipe_id: int) -> str:
    """The id an exported recipe carries, so its return can find it again.

    The import already reads "desktop-<id>" as a recipe copied out of this
    library (see _ORIGIN_ID), so both directions share one rule instead of
    inventing a second marker.
    """
    return f"desktop-{int(recipe_id)}"


@dataclass
class ExportSummary:
    """What an export wrote, for the window's message."""

    recipes: int = 0
    rows: int = 0
    # Recipes with nothing to send (every row was zero) and rows left out
    # because their amount was not above zero. Counted, so a short file does
    # not look like a fault.
    no_rows: int = 0
    empty_rows: int = 0
    path: Optional[Path] = None

    @property
    def message(self) -> str:
        name = self.path.name if self.path is not None else "the phone file"
        recipe_noun = "recipe" if self.recipes == 1 else "recipes"
        row_noun = "row" if self.rows == 1 else "rows"
        text = (
            f"Sent {self.recipes} {recipe_noun} ({self.rows} {row_noun}) to "
            f"{name}. Choose it in the phone app under Recipes from the desktop. "
            "Your library does not change."
        )
        if self.no_rows:
            text += (
                f" {_count(self.no_rows, 'recipe')} had no row with an amount, "
                "so nothing was sent for it."
            )
        if self.empty_rows:
            text += f" Also left out {_count(self.empty_rows, 'row')} with an amount of zero."
        return text


def _material_name(conn: sqlite3.Connection, material_id: int) -> str:
    """A row's material name. The id is named only when the row has no name."""
    material = models.get_material(conn, material_id)
    return material.name if material is not None else f"material {material_id}"


def build_export(
    conn: sqlite3.Connection, recipe_ids: Optional[list[int]] = None
) -> tuple[dict, ExportSummary]:
    """The file's body and what it holds. Writes nothing.

    Every row is written under the material's name in this library, because a
    name is how the import matches a row again, and the file says "database",
    so the import knows the names came from here. A row whose amount is not
    above zero is left out (the import would drop it too), and a recipe with no
    row left is left out of the file, because it would come back as a recipe
    with no material. There is no savedAt: only the phone's own clock can say
    which of two phone copies is older, and a desktop time there would make an
    old file look new.
    """
    if recipe_ids is None:
        chosen = [
            recipe for recipe in models.list_recipes(conn) if recipe.id is not None
        ]
        # list_recipes leaves the rows out, so each recipe is read in full.
        chosen = [models.get_recipe(conn, recipe.id) for recipe in chosen]
    else:
        chosen = [models.get_recipe(conn, int(recipe_id)) for recipe_id in recipe_ids]

    summary = ExportSummary()
    entries: list[dict] = []
    for recipe in chosen:
        if recipe is None or recipe.id is None:
            continue
        items: list[dict] = []
        for item in recipe.items:
            amount = float(item.amount or 0)
            if amount <= 0:
                summary.empty_rows += 1
                continue
            items.append(
                {
                    "name": item.material_name
                    or _material_name(conn, item.material_id),
                    "amount": amount,
                    "isAddition": bool(item.is_addition),
                }
            )
        if not items:
            summary.no_rows += 1
            continue
        entry = {
            "id": phone_id(recipe.id),
            "name": recipe.name,
            "cone": recipe.target_cone or "",
            "unit": recipe.amount_unit or "percent",
            "notes": recipe.notes or "",
            "tags": recipe.tags or "",
            "batchWeightUnit": recipe.batch_weight_unit or "g",
            "items": items,
        }
        # A batch of zero means "not set". Leaving the key out keeps the phone
        # on its own default instead of telling it the batch is nothing.
        if float(recipe.batch_weight or 0) > 0:
            entry["batchWeight"] = float(recipe.batch_weight)
        entries.append(entry)
        summary.recipes += 1
        summary.rows += len(items)

    body = {
        "format": FORMAT,
        "version": VERSION,
        "made": date.today().isoformat(),
        # This program's own names, so the import's "built-in list" warning
        # stays quiet when the file comes back.
        "materials": DATABASE_LIST,
        "recipes": entries,
    }
    return body, summary


def write_export(
    conn: sqlite3.Connection,
    path: Path | str,
    recipe_ids: Optional[list[int]] = None,
) -> ExportSummary:
    """Write every recipe (or the chosen ones) to one JSON file for the phone.

    Raises ValueError with a sentence the user can act on when there is nothing
    to send, or when the file cannot be written. On success each written recipe
    is recorded against its "desktop-<id>" in `phone_imports`, the same table
    the import already keeps: when the file comes back, an edit made here after
    the export is then a conflict instead of being overwritten unseen. That is
    also why no copy of the file is kept in data/phone_imports -- that folder
    holds the phone's files, and this one is the user's own to keep.
    """
    path = Path(path)
    body, summary = build_export(conn, recipe_ids)
    if not body["recipes"]:
        raise ValueError(
            "No recipe in your library has a row to send to the phone yet."
        )
    text = json.dumps(body, indent=2, ensure_ascii=False) + "\n"
    try:
        path.write_text(text, encoding="utf-8")
    except OSError as exc:
        raise ValueError(f"Could not write {path.name}: {exc}") from exc
    summary.path = path
    # One transaction for the whole record, so a failure leaves no recipe
    # claiming it was sent.
    with models._transaction(conn):
        for entry in body["recipes"]:
            export_id = str(entry["id"])
            recipe = models.get_recipe(conn, int(export_id.split("-", 1)[1]))
            if recipe is not None:
                _remember(
                    conn,
                    export_id,
                    int(recipe.id),
                    0,
                    _signature_of(recipe),
                )
    return summary


# ---------------------------------------------------------------------
# Which material list the phone used
# ---------------------------------------------------------------------

DATABASE_LIST = "database"
BUILT_IN_LIST = "builtin"


def library_source(export: PhoneExport) -> str:
    """Which material list the file was made with.

    "database" means the phone was given this program's database, so its names
    should be here. "builtin" means it used the phone's own starting list (the
    materials this program ships with), whose names may since have changed
    here. "unknown" is an older file that does not say.
    """
    value = (export.materials or "").strip().lower()
    if value in (DATABASE_LIST, BUILT_IN_LIST):
        return value
    return "unknown"


def used_built_in_list(export: PhoneExport) -> bool:
    """True when the file may carry names this library no longer has."""
    return library_source(export) == BUILT_IN_LIST


def list_warning(export: PhoneExport, missing=()) -> str:
    """The sentence the window shows about the file's material list.

    Empty when the file came from this database: its names are this library's,
    so a row that does not match means a real gap, not a different list. A file
    made with the built-in list, or an older one that does not say, can carry
    names this library does not have, so it says so before the press.
    """
    source = library_source(export)
    if source == DATABASE_LIST:
        return ""
    names = sorted({str(name).strip() for name in missing if str(name).strip()})
    if source == BUILT_IN_LIST:
        text = (
            "This file was made with the phone's built-in material list, not "
            "your library. A row whose name is not in your library here is left "
            "out of its recipe"
        )
    else:
        text = (
            "This file does not say which material list it used, so its names may "
            "not be the names in your library. A row whose name is not in your "
            "library here is left out of its recipe"
        )
    if names:
        return text + ": " + ", ".join(names) + "."
    return text + "; every row in it matched a material here."


# ---------------------------------------------------------------------
# Planning
# ---------------------------------------------------------------------

def _material_ids_by_name(conn: sqlite3.Connection) -> dict[str, int]:
    """Every material name and alias, lower-cased, for matching a row."""
    table: dict[str, int] = {}
    rows = conn.execute("SELECT id, name, aliases FROM materials").fetchall()
    for row in rows:
        table[str(row["name"]).strip().lower()] = row["id"]
    for row in rows:
        try:
            aliases = json.loads(row["aliases"] or "[]")
        except (TypeError, ValueError):
            continue
        for alias in aliases:
            key = str(alias).strip().lower()
            if key:
                table.setdefault(key, row["id"])
    return table


def _matched_signature(matched: list[tuple[int, float, str, bool]]) -> list[tuple[int, float, bool]]:
    """What the written recipe's rows will be: material, amount, addition."""
    return sorted(
        (material_id, round(float(amount), 4), bool(addition))
        for material_id, amount, _unit, addition in matched
    )


def _existing_signature(recipe: models.Recipe) -> list[tuple[int, float, bool]]:
    return sorted(
        (item.material_id, round(float(item.amount), 4), bool(item.is_addition))
        for item in recipe.items
    )


def _unique_copy_name(conn: sqlite3.Connection, name: str) -> str:
    taken = {str(row["name"]).strip().lower() for row in conn.execute("SELECT name FROM recipes")}
    candidate = f"{name} (phone)"
    if candidate.lower() not in taken:
        return candidate
    number = 2
    while f"{candidate} {number}".lower() in taken:
        number += 1
    return f"{candidate} {number}"


def _signature_parts(recipe: models.Recipe) -> dict:
    """The desktop copy, field by field, for comparing.

    A time cannot do this job: the import and a hand edit can land in the same
    second, and the recipe's timestamp is not part of the dataclass. Comparing
    what the recipe holds is exact and needs no clock. The note, tags and batch
    are in it too: without them a note typed here after the last import looks
    unchanged, so an older note from the phone would replace it unseen.
    """
    return {
        "name": recipe.name,
        "cone": recipe.target_cone or "",
        "rows": [list(row) for row in _existing_signature(recipe)],
        "notes": recipe.notes or "",
        "tags": recipe.tags or "",
        "batch": [
            float(recipe.batch_weight or 0),
            recipe.batch_weight_unit or "g",
        ],
    }


def _signature_of(recipe: models.Recipe) -> str:
    """The desktop copy as one string, stored beside the phone's id."""
    return json.dumps(_signature_parts(recipe), sort_keys=True)


def _stored_signature(conn: sqlite3.Connection, phone_id: str) -> str:
    """The desktop copy as it was when the phone last wrote it, '' if unknown."""
    if not phone_id:
        return ""
    row = conn.execute(
        "SELECT desktop_signature FROM phone_imports WHERE phone_id = ?", (phone_id,)
    ).fetchone()
    return str(row["desktop_signature"] or "") if row is not None else ""


def _changed_here(
    conn: sqlite3.Connection,
    phone_id: str,
    here: models.Recipe,
    recipe: PhoneRecipe,
) -> bool:
    """True when a field this file would write changed here since the import.

    Only fields the file carries are watched. An older file that sends no note
    cannot overwrite the note here, so a note typed here is no reason to hold
    that file back. A record made before the note, tags and batch were in it
    says nothing about those fields; it guards the name, cone and rows, and the
    next import records the whole recipe.
    """
    stored = _stored_signature(conn, phone_id)
    if not stored or stored == _signature_of(here):
        return False
    try:
        old = json.loads(stored)
    except (TypeError, ValueError):
        return True
    if isinstance(old, list):
        old = {"name": old[0], "cone": old[1], "rows": old[2]}
    if not isinstance(old, dict):
        return True
    now = _signature_parts(here)
    watched = ["name", "cone", "rows"]
    if recipe.notes is not None:
        watched.append("notes")
    if recipe.tags is not None:
        watched.append("tags")
    if recipe.batch_weight is not None or recipe.batch_weight_unit is not None:
        watched.append("batch")
    return any(key in old and old[key] != now[key] for key in watched)


def _time_text(saved_at: int) -> str:
    """A phone save time in ms as 'YYYY-MM-DD HH:MM'; '' when there is none."""
    if not saved_at:
        return ""
    try:
        return datetime.fromtimestamp(saved_at / 1000).strftime("%Y-%m-%d %H:%M")
    except (OverflowError, OSError, ValueError):
        return ""


def saved_text(conn: sqlite3.Connection, row: PlannedRow) -> str:
    """When the phone saved this recipe, for the row's own column.

    A row kept because the phone's copy is older also names the time of the
    copy here, so the two times can be read side by side. The comparison is
    `recipe.saved_at <= stored` in the plan, and one word alone cannot show
    it: the user has to see both times to decide.
    """
    phone = _time_text(row.recipe.saved_at) or "no time in the file"
    if row.action != OLD:
        return phone
    here = _time_text(_stored_saved_at(conn, row.recipe.phone_id))
    if not here:
        return f"{phone} \u2014 here: no time recorded"
    return f"{phone} \u2014 here: {here}"


def _stored_saved_at(conn: sqlite3.Connection, phone_id: str) -> int:
    """The save time of the copy that came in before, 0 when unknown."""
    if not phone_id:
        return 0
    row = conn.execute(
        "SELECT saved_at FROM phone_imports WHERE phone_id = ?", (phone_id,)
    ).fetchone()
    return int(row["saved_at"] or 0) if row is not None else 0


def _origin_recipe_id(conn: sqlite3.Connection, phone_id: str) -> Optional[int]:
    """The recipe here that the phone copied, from its own id; None if none.

    Only a plain "desktop-...-<number>" id counts, and only when that recipe
    still exists: a phone recipe made on the phone itself has a different id
    and must never be tied to a recipe here by a guess.
    """
    match = _ORIGIN_ID.match((phone_id or "").strip().lower())
    if match is None:
        return None
    recipe_id = int(match.group(1))
    return recipe_id if models.get_recipe(conn, recipe_id) else None


def _previous_recipe_id(conn: sqlite3.Connection, phone_id: str) -> Optional[int]:
    if not phone_id:
        return None
    row = conn.execute(
        "SELECT recipe_id FROM phone_imports WHERE phone_id = ?", (phone_id,)
    ).fetchone()
    if row is None:
        return None
    return row["recipe_id"] if models.get_recipe(conn, row["recipe_id"]) else None


def remember_match(conn: sqlite3.Connection, name: str, material_id: int) -> None:
    """Keep the user's answer for one phone name, for the next file.

    The name is stored in lower case, which is how a file's names are
    compared, so `Frostite` and `frostite` share one answer. A blank name or
    no material is not an answer, so nothing is written for it.
    """
    key = str(name or "").strip().lower()
    if not key or not material_id:
        return
    conn.execute(
        "INSERT INTO phone_name_matches (name_lower, material_id) VALUES (?, ?) "
        "ON CONFLICT(name_lower) DO UPDATE SET material_id = excluded.material_id, "
        "made_at = datetime('now')",
        (key, int(material_id)),
    )
    conn.commit()


def forget_match(conn: sqlite3.Connection, name: str) -> None:
    """Drop the saved answer for one phone name, so the next file asks again."""
    key = str(name or "").strip().lower()
    if not key:
        return
    conn.execute("DELETE FROM phone_name_matches WHERE name_lower = ?", (key,))
    conn.commit()


def saved_matches(conn: sqlite3.Connection) -> dict[str, int]:
    """The phone names answered before: lower-case name to a material here.

    A name whose material has gone is left out by the join, so a file is never
    answered with something the library no longer holds.
    """
    rows = conn.execute(
        "SELECT matches.name_lower, matches.material_id "
        "FROM phone_name_matches AS matches "
        "JOIN materials ON materials.id = matches.material_id"
    ).fetchall()
    return {str(row["name_lower"]): int(row["material_id"]) for row in rows}


def plan_import(
    conn: sqlite3.Connection,
    export: PhoneExport,
    matches: Optional[dict[str, int]] = None,
) -> list[PlannedRow]:
    """Say what each recipe in the file will do. Writes nothing.

    `matches` is what the window offers when a name is not in the library: a
    phone name mapped to a material here, by the user's choice. The library's
    own names come first, so a match only fills a gap, and a name no one chose
    is still refused and named.
    """
    materials = _material_ids_by_name(conn)
    chosen = {
        str(name).strip().lower(): int(material_id)
        for name, material_id in (matches or {}).items()
    }
    rows: list[PlannedRow] = []
    for recipe in export.recipes:
        matched: list[tuple[int, float, str, bool]] = []
        unmatched: list[str] = []
        resolved: list[tuple[int, float, bool]] = []
        sources: list[tuple[str, int, float, bool]] = []
        for item in recipe.items:
            key = item["name"].strip().lower()
            material_id = materials.get(key)
            if material_id is None:
                material_id = chosen.get(key)
            if material_id is None:
                unmatched.append(item["name"])
                continue
            matched.append((material_id, item["amount"], "percent", item["is_addition"]))
            resolved.append((material_id, item["amount"], item["is_addition"]))
            sources.append(
                (item["name"], material_id, item["amount"], item["is_addition"])
            )

        row = PlannedRow(
            recipe=recipe,
            action=ADD,
            new_name=recipe.name,
            unmatched=unmatched,
            items=resolved,
            item_sources=sources,
        )
        if not matched:
            row.action = SKIP
            row.note = "No row matched a material in your library."
            rows.append(row)
            continue

        previous = _previous_recipe_id(conn, recipe.phone_id)
        if previous is None:
            # The first time a recipe the phone copied out of this library comes
            # back, there is no link yet; its own id says where it started, so
            # update that recipe instead of adding "Name (phone)".
            previous = _origin_recipe_id(conn, recipe.phone_id)
        if previous is not None:
            stored = _stored_saved_at(conn, recipe.phone_id)
            older = bool(recipe.saved_at and stored and recipe.saved_at <= stored)
            row.recipe_id = previous
            here = models.get_recipe(conn, previous)
            changes = carried_changes(here, recipe) if here is not None else []
            if older:
                row.action = OLD
                row.changes = identity_changes(here, recipe) + changes
            elif (
                here is not None
                and _existing_signature(here) == _matched_signature(matched)
                # A file that says grams for a percent copy is a change, even
                # with the same numbers: 300 g is not 300 %.
                and (recipe.unit is None or (here.amount_unit or "percent") == recipe.unit)
                and not changes
            ):
                # The rows did not change, and neither did the note, tags or
                # batch. Write nothing: a save would bump the recipe and could
                # add a history entry for an edit nobody made. A newer save
                # time on its own is not a reason to write.
                row.action = SAME
            elif here is not None and _changed_here(
                conn, recipe.phone_id, here, recipe
            ):
                # The phone is newer going by its own clock, but this recipe
                # was also edited here after the last import -- in its rows,
                # name, cone, note, tags or batch size. The phone's time says
                # nothing about that edit, so do not overwrite it unseen.
                row.action = CONFLICT
                row.changes = identity_changes(here, recipe) + changes
            else:
                # The rows or a carried field changed, and nothing here was
                # edited since the last import, so the phone's copy is safe to
                # write. The preview names the carried fields first.
                row.action = UPDATE
                row.changes = identity_changes(here, recipe) + changes
            rows.append(row)
            continue

        other = conn.execute(
            "SELECT id FROM recipes WHERE lower(name) = ? ORDER BY id LIMIT 1",
            (recipe.name.lower(),),
        ).fetchone()
        existing = models.get_recipe(conn, other["id"]) if other is not None else None
        if existing is not None:
            changes = carried_changes(existing, recipe)
            if _existing_signature(existing) == _matched_signature(matched):
                if changes:
                    # The same rows, and no record of this phone id: a first
                    # file, or one after a database backup was restored. The
                    # phone has no other way to send the note, tags and batch,
                    # so they come in as an update, not as a silent "same".
                    row.action = UPDATE
                    row.recipe_id = existing.id
                    row.changes = identity_changes(existing, recipe) + changes
                else:
                    row.action = SAME
                    row.recipe_id = existing.id
            else:
                row.action = COPY
                row.new_name = _unique_copy_name(conn, recipe.name)
        rows.append(row)
    return rows


# ---------------------------------------------------------------------
# Applying
# ---------------------------------------------------------------------

def _remember(
    conn: sqlite3.Connection,
    phone_id: str,
    recipe_id: int,
    saved_at: int = 0,
    signature: str = "",
) -> None:
    if not phone_id:
        return
    conn.execute(
        "INSERT INTO phone_imports (phone_id, recipe_id, saved_at, desktop_signature) "
        "VALUES (?, ?, ?, ?) "
        "ON CONFLICT(phone_id) DO UPDATE SET recipe_id = excluded.recipe_id, "
        "saved_at = max(phone_imports.saved_at, excluded.saved_at), "
        "desktop_signature = CASE WHEN excluded.desktop_signature = '' "
        "    THEN phone_imports.desktop_signature ELSE excluded.desktop_signature END, "
        "imported_at = datetime('now')",
        (phone_id, recipe_id, int(saved_at or 0), signature or ""),
    )


def apply_import(
    conn: sqlite3.Connection,
    export: PhoneExport,
    rows: Optional[list[PlannedRow]] = None,
) -> ImportSummary:
    """Write the planned recipes. Returns what it did."""
    if rows is None:
        rows = plan_import(conn, export)
    summary = ImportSummary()

    # One transaction for the whole file. Without it each recipe committed on
    # its own, so a failure on the third left the first two in the library
    # while the window said "Nothing was imported". A rollback now makes that
    # sentence true, and the file is still there to try again. Photos written
    # before a later failure are removed too, so a rollback leaves no files.
    stored_photos: list[str] = []
    try:
        with models._transaction(conn):
            _write_rows(conn, export, rows, summary, stored_photos)
    except BaseException:
        for relative in reversed(stored_photos):
            recipe_files.delete_photo(conn, relative)
        raise
    return summary


def _write_rows(
    conn: sqlite3.Connection,
    export: PhoneExport,
    rows: list[PlannedRow],
    summary: ImportSummary,
    stored_photos: Optional[list[str]] = None,
) -> None:
    """Write the planned rows inside the caller's transaction."""
    for row in rows:
        summary.unmatched.extend(row.unmatched)
        action = row.effective_action
        if action == LEAVE:
            # Nothing is written and the phone id is not recorded: the user
            # said no to this recipe, so a later file can still bring it in
            # as a new recipe rather than "updating" something never written.
            summary.left_out += 1
            continue
        if action in (SAME, SKIP, OLD, CONFLICT):
            if action in (SAME, OLD) and row.recipe_id is not None:
                here = models.get_recipe(conn, row.recipe_id)
                _remember(
                    conn,
                    row.recipe.phone_id,
                    row.recipe_id,
                    row.recipe.saved_at,
                    _signature_of(here) if here is not None else "",
                )
                if action == SAME:
                    # A recipe that did not change can still carry new firing
                    # results and photos from the phone.
                    _write_firings(
                        conn, row.recipe_id, row.recipe, summary, stored_photos
                    )
            if action == OLD:
                summary.older += 1
            elif action == SAME:
                summary.same += 1
            elif action == CONFLICT:
                summary.conflicts += 1
            else:
                summary.skipped += 1
            continue

        # The phone now carries notes, tags and the batch size too, but an
        # older file does not: a field the file lacks keeps the copy's own, so
        # an update never clears something the phone had no way to send.
        here = models.get_recipe(conn, row.recipe_id) if action == UPDATE else None

        # A file that does not say keeps the copy's unit (an older file cannot
        # mean to change it); a new recipe is a percent recipe unless it says.
        if row.recipe.unit is not None:
            unit = row.recipe.unit
        elif here is not None:
            unit = here.amount_unit or "percent"
        else:
            unit = "percent"

        # The rows were resolved when the plan was made, so a material the
        # user picked by hand is written exactly as it was shown.
        items = [
            (material_id, amount, unit, is_addition)
            for material_id, amount, is_addition in row.items
        ]
        recipe = models.Recipe(
            id=row.recipe_id if action == UPDATE else None,
            name=row.new_name or row.recipe.name,
            # An empty cone means the file does not say -- an older phone app,
            # or a recipe saved on the phone with no cone. An update then keeps
            # the cone the copy here has, like a field the file leaves out.
            target_cone=row.recipe.cone
            or (here.target_cone if here is not None else None),
            amount_unit=unit,
            notes=_kept(row.recipe.notes, here.notes if here is not None else ""),
            tags=_kept(row.recipe.tags, here.tags if here is not None else ""),
            batch_weight=_kept_weight(
                row.recipe.batch_weight,
                here.batch_weight if here is not None else None,
            ),
            batch_weight_unit=_kept_batch_unit(
                row.recipe.batch_weight_unit,
                here.batch_weight_unit if here is not None else None,
            ),
        )
        # The non-committing writer: the import owns the transaction, and a
        # save that committed here would end it early.
        recipe_id = models._write_recipe(conn, recipe, items)
        written = models.get_recipe(conn, recipe_id)
        if action == UPDATE and here is not None and written is not None:
            # The history says which fields really moved, not just that a
            # recipe was updated.
            if written.name != here.name:
                summary.name_changed += 1
            if (written.target_cone or "") != (here.target_cone or ""):
                summary.cone_changed += 1
            if written.notes != here.notes:
                summary.notes_changed += 1
            if written.tags != here.tags:
                summary.tags_changed += 1
            if (written.batch_weight, written.batch_weight_unit) != (
                here.batch_weight,
                here.batch_weight_unit,
            ):
                summary.batch_changed += 1
        _remember(
            conn,
            row.recipe.phone_id,
            recipe_id,
            row.recipe.saved_at,
            _signature_of(written) if written is not None else "",
        )
        _write_firings(conn, recipe_id, row.recipe, summary, stored_photos)
        if action == UPDATE:
            summary.updated += 1
        elif action == COPY:
            summary.copied += 1
        else:
            summary.added += 1

    record_import(conn, export, summary)


def _photo_bytes(firing: PhoneFiring) -> bytes:
    """The photo's bytes. Bad base64 gives b'' so the firing still imports."""
    data = (firing.photo_data or "").strip()
    if not data:
        return b""
    try:
        return base64.b64decode(data, validate=True)
    except (ValueError, binascii.Error, TypeError):
        return b""


def _write_firings(
    conn: sqlite3.Connection,
    recipe_id: int,
    recipe: PhoneRecipe,
    summary: ImportSummary,
    stored_photos: Optional[list[str]] = None,
) -> None:
    """Write this recipe's new firing results inside the caller's transaction.

    A phone firing id already in phone_firings is left alone, so importing the
    same file twice never adds a second firing test or photo.
    """
    for firing in recipe.firings:
        existing = conn.execute(
            "SELECT firing_test_id FROM phone_firings WHERE phone_id = ?",
            (firing.phone_id,),
        ).fetchone()
        if existing is not None:
            summary.firings_existing += 1
            continue
        photo_paths: list[str] = []
        data = _photo_bytes(firing)
        if data:
            stored_relative = recipe_files.store_photo_bytes(
                conn,
                recipe_id,
                firing.photo_name or "firing-photo.jpg",
                data,
            )
            photo_paths.append(stored_relative)
            if stored_photos is not None:
                stored_photos.append(stored_relative)
        firing_test = models.FiringTest(
            id=None,
            recipe_id=recipe_id,
            date_fired=firing.date or None,
            cone_fired=firing.cone or None,
            atmosphere=firing.atmosphere,
            surface_result=firing.surface,
            defects=list(firing.defects),
            notes=firing.notes,
            photo_paths=photo_paths,
            recipe_revision_id=models.latest_recipe_revision_id(conn, recipe_id),
        )
        firing_test_id = models._insert_firing_test(conn, firing_test)
        conn.execute(
            "INSERT INTO phone_firings (phone_id, firing_test_id, recipe_id) "
            "VALUES (?, ?, ?)",
            (firing.phone_id, firing_test_id, recipe_id),
        )
        summary.firings_added += 1


def _amount_label(amount: float, unit: str) -> str:
    """'35 %' or '35 g', in the words the recipe editor uses."""
    suffix = "g" if (unit or "percent") == "grams" else "%"
    return f"{float(amount):g} {suffix}"


def _without_section(text: str) -> str:
    """An amount alone, without the '(addition)' mark the table also shows."""
    return text.replace(" (addition)", "")


def row_changes(
    conn: sqlite3.Connection, row: PlannedRow
) -> list[tuple[str, str, str, str]]:
    """The material rows an update would replace, as (kind, name, here, phone).

    The phone's list replaces the whole mix, so a material it leaves out is
    "removed", one it brings is "added", a new amount is "moved", and a row
    that only changes its addition mark is "addition" or "plain". A file that
    changes the unit changes what every amount means, even when the numbers
    are the same, so every row then counts as moved. Rows are compared by
    material, not by position, so a recipe whose rows only moved is not
    reported as a change. The window's table and the sentence in the replace
    question both read this one list, so they cannot name different rows.
    Empty when there is no copy here to compare with.
    """
    if row.recipe_id is None:
        return []
    here = models.get_recipe(conn, row.recipe_id)
    if here is None:
        return []
    unit = here.amount_unit or "percent"
    # An older file sends no unit; the copy here keeps its own.
    new_unit = row.recipe.unit or unit
    before = {item.material_id: item for item in here.items}
    changes: list[tuple[str, str, str, str]] = []
    for material_id, item_amount, item_is_addition in row.items:
        material = models.get_material(conn, material_id)
        name = material.name if material is not None else f"material {material_id}"
        after = _amount_and_section(item_amount, new_unit, item_is_addition)
        # Take the copy's row out as it is used. A file that sends the same
        # material twice then shows its second line as not in the mix, not
        # the copy's amount a second time.
        old = before.pop(material_id, None)
        if old is None:
            changes.append(("added", name, "not in the mix", after))
            continue
        was = _amount_and_section(old.amount, unit, old.is_addition)
        if new_unit != unit or round(float(old.amount), 4) != round(
            float(item_amount), 4
        ):
            changes.append(("moved", name, was, after))
        elif bool(old.is_addition) != bool(item_is_addition):
            changes.append((
                "addition" if item_is_addition else "plain",
                name,
                was,
                after,
            ))
    for material_id, old in before.items():
        name = old.material_name or f"material {material_id}"
        changes.append((
            "removed",
            name,
            _amount_and_section(old.amount, unit, old.is_addition),
            "removed",
        ))
    return changes


def rows_changed_text(conn: sqlite3.Connection, row: PlannedRow) -> str:
    """The rows a replace would change, in one sentence. '' when none.

    The rows come from `row_changes`, the same comparison the window's change
    table shows, so the sentence and the table cannot name different rows. A
    file that changes the unit says that first, because it changes what every
    amount means. Empty for a row that does not write over a copy here.
    """
    if row.recipe_id is None:
        return ""
    here = models.get_recipe(conn, row.recipe_id)
    if here is None:
        return ""
    unit = here.amount_unit or "percent"
    new_unit = row.recipe.unit or unit
    changes = row_changes(conn, row)
    if not changes:
        return ""
    parts: list[str] = []
    for kind, name, old, new in changes:
        if kind == "moved":
            parts.append(f"{name} {old} \u2192 {new}")
        elif kind == "added":
            parts.append(f"{name} {_without_section(new)} (added)")
        elif kind == "removed":
            parts.append(f"{name} {_without_section(old)} (removed)")
        else:
            word = (
                "marked as an addition" if kind == "addition"
                else "no longer an addition"
            )
            parts.append(f"{name} {new} ({word})")
    lead = "Rows: "
    if new_unit != unit:
        lead += (
            f"the unit changes from {unit} to {new_unit}, so every amount means "
            "something new: "
        )
    return lead + "; ".join(parts) + "."


def _unit_word(unit: str) -> str:
    """'%' or 'g', for a line that names the unit itself."""
    return "g" if (unit or "percent") == "grams" else "%"


def _amount_and_section(amount: float, unit: str, is_addition: bool) -> str:
    """'35 %', or '2 % (addition)' for a colorant."""
    text = _amount_label(amount, unit)
    return text + " (addition)" if is_addition else text


def planned_changes(
    conn: sqlite3.Connection, row: PlannedRow
) -> list[tuple[str, str, str]]:
    """Every field and row an update would change, as (what, here, phone).

    The window shows this under the table, so an update can be read before it
    is pressed. The fields come from the plan (`row.changes`), and the rows
    come from `row_changes`, the same comparison the replace question's
    sentence uses, so the table and the sentence cannot disagree. A unit
    change makes every amount mean something new, so it is named first and
    each row is shown as replaced. Empty unless the press would update a
    recipe already here, or the row is held back -- a conflict or an older
    copy -- because its own tick would turn it into one: the user can then
    read the rows before answering the question.
    """
    if row.effective_action not in (UPDATE, CONFLICT, OLD) or row.recipe_id is None:
        return []
    here = models.get_recipe(conn, row.recipe_id)
    if here is None:
        return []
    changes: list[tuple[str, str, str]] = list(row.changes)
    unit = here.amount_unit or "percent"
    # An older file sends no unit; the copy here keeps its own.
    new_unit = row.recipe.unit or unit
    if new_unit != unit:
        changes.append(("Amount unit", _unit_word(unit), _unit_word(new_unit)))
    changes.extend(
        (name, old, new) for _kind, name, old, new in row_changes(conn, row)
    )
    return changes


def _write_unit(row: PlannedRow, here: Optional[models.Recipe]) -> str:
    """The unit the write would use for this recipe's rows.

    The file's own unit when it says one; an older file keeps the copy's unit,
    and a new recipe is a percent recipe. The write and the previews both ask
    here, so they cannot disagree.
    """
    if row.recipe.unit is not None:
        return row.recipe.unit
    if here is not None:
        return here.amount_unit or "percent"
    return "percent"


def base_total_percent(
    conn: sqlite3.Connection, row: PlannedRow
) -> Optional[float]:
    """The base rows' total for a percent recipe this press would write.

    None when the press writes nothing for the recipe, or when it is a grams
    recipe: its amounts are weights, so there is no 100 for them to add up to.
    Addition rows are left out, as they are in the editor: a colorant is added
    on top of the base, not taken out of it.
    """
    action = row.effective_action
    if action not in (ADD, COPY, UPDATE):
        return None
    here = models.get_recipe(conn, row.recipe_id) if action == UPDATE else None
    if _write_unit(row, here) == "grams":
        return None
    return sum(
        float(amount)
        for _material_id, amount, is_addition in row.items
        if not is_addition and float(amount) > 0
    )


def total_warning(
    conn: sqlite3.Connection, rows: list[PlannedRow], tolerance: float
) -> str:
    """Name each percent recipe whose base rows do not add up to 100.

    The tolerance is the editor's own, so the import and the editor agree on
    what counts as balanced. Empty when every recipe that would be written
    reads as a normal 100 % formulation, or when none of them is percent.
    """
    lines: list[str] = []
    for row in rows:
        total = base_total_percent(conn, row)
        if total is None or abs(total - 100.0) <= tolerance:
            continue
        name = row.new_name or row.recipe.name
        lines.append(f'"{name}": {total:g} %.')
    if not lines:
        return ""
    return (
        "The base rows of a percent recipe do not add up to 100 %. Check the "
        "amounts before you press Bring these in:\n" + "\n".join(lines)
    )


# What a percent recipe's short total can become: the base rows scaled so they
# read 100, or the amounts left exactly as the file sent them.
TOTAL_HUNDRED = "hundred"
TOTAL_KEPT = "kept"


def scale_to_hundred(conn: sqlite3.Connection, row: PlannedRow) -> bool:
    """Scale a percent recipe's base rows so they add up to 100 %. True when
    it changed something.

    Each base row keeps its share of the total, rounded to a tenth of a
    percent; the largest row takes the last tenth, so the rows read exactly
    100 and the editor's own check passes on the first read. An addition keeps
    its amount: it is added on top of the base, so scaling it would change the
    share the recipe asks for. A grams recipe has no 100 to add up to, and a
    recipe that writes nothing is left alone, so both return False.
    """
    total = base_total_percent(conn, row)
    if total is None or total <= 0 or abs(total - 100.0) <= 1e-9:
        return False
    base = [
        (index, float(amount))
        for index, (_material_id, amount, addition) in enumerate(row.items)
        if not addition and float(amount) > 0
    ]
    factor = 100.0 / total
    scaled = {index: round(amount * factor, 1) for index, amount in base}
    gap = round(100.0 - sum(scaled.values()), 1)
    if gap:
        largest = max(base, key=lambda pair: pair[1])[0]
        scaled[largest] = round(scaled[largest] + gap, 1)
    # Only the amount moves; the names and the addition flags stay as they are,
    # and both lists keep their order, so the row positions do not change.
    for index, amount in scaled.items():
        name, material_id, _old, addition = row.item_sources[index]
        row.item_sources[index] = (name, material_id, amount, addition)
        item_material_id, _old_item, item_addition = row.items[index]
        row.items[index] = (item_material_id, amount, item_addition)
    return True


# What a repeated material in one recipe can become: one row with the
# amounts added, or the first row alone.
MERGE_SUM = "sum"
MERGE_FIRST = "first"


def duplicate_materials(row: PlannedRow) -> list[int]:
    """The materials this recipe would write more than once, in file order.

    Empty for a row that writes nothing: a copy already here, a recipe left
    out, an unticked conflict, or a row with no matched material.
    """
    if row.effective_action not in (ADD, COPY, UPDATE):
        return []
    counts: dict[int, int] = {}
    order: list[int] = []
    for _name, material_id, _amount, _addition in row.item_sources:
        if material_id not in counts:
            order.append(material_id)
        counts[material_id] = counts.get(material_id, 0) + 1
    return [material_id for material_id in order if counts[material_id] > 1]


def duplicate_material(row: PlannedRow) -> Optional[int]:
    """The first material this recipe would write twice, or None."""
    found = duplicate_materials(row)
    return found[0] if found else None


def merge_duplicate(row: PlannedRow, material_id: int, mode: str) -> bool:
    """Settle one material the recipe would write twice. True when it changed.

    `MERGE_SUM` writes one row with the amounts added, marked as an addition
    only when every one of them was; `MERGE_FIRST` keeps the first row as the
    file writes it and drops the rest. The row keeps the first position, so
    the order of the other rows does not move. The write, the rows preview
    and the total all read these rows, so they cannot disagree.
    """
    if mode not in (MERGE_SUM, MERGE_FIRST):
        raise ValueError(f"Unknown merge mode: {mode}")
    uses = [
        (amount, addition)
        for _name, mid, amount, addition in row.item_sources
        if mid == material_id
    ]
    if len(uses) < 2:
        return False
    sources: list[tuple[str, int, float, bool]] = []
    items: list[tuple[int, float, bool]] = []
    settled = False
    for name, mid, amount, addition in row.item_sources:
        if mid != material_id:
            sources.append((name, mid, amount, addition))
            items.append((mid, amount, addition))
            continue
        if settled:
            continue
        settled = True
        if mode == MERGE_SUM:
            total = sum(float(value) for value, _flag in uses)
            add = all(bool(flag) for _value, flag in uses)
            sources.append((name, mid, float(total), add))
            items.append((mid, float(total), add))
        else:
            sources.append((name, mid, amount, addition))
            items.append((mid, amount, addition))
    row.item_sources, row.items = sources, items
    return True


def settle_refusal(conn: sqlite3.Connection, rows: list[PlannedRow]) -> str:
    """What stops the press while a recipe still writes a material twice.

    Empty when every recipe that would be written has one row per material, or
    when none would be written. The press must not go ahead on a repeat: the
    written recipe keeps one of the two rows and loses the rest without a
    word, so the window says which recipe needs settling first.
    """
    names = [
        row.new_name or row.recipe.name
        for row in rows
        if row.effective_action in (ADD, COPY, UPDATE)
        and duplicate_materials(row)
    ]
    if not names:
        return ""
    if len(names) == 1:
        who = f'"{names[0]}" would still write a material twice'
        then = "Select it in the table and settle it above before you press again."
    else:
        who = " and ".join(f'"{name}"' for name in names) + (
            " would still write a material twice"
        )
        then = (
            "Select each one in the table and settle it above before you press "
            "again."
        )
    return f"Nothing was brought in. {who}. {then}"


def duplicate_rows_text(
    conn: sqlite3.Connection, rows: list[PlannedRow]
) -> str:
    """Name each recipe whose rows would write one material twice.

    Two phone names in one file can settle on the same material: the file can
    send a name twice, or a name the user matched by hand can be a material
    the recipe already writes under its own name. The written recipe would
    then hold that material twice, and nothing else would say so. Empty when
    no recipe that would be written has a repeat. A recipe left out or held
    back writes nothing, so it is not named.
    """
    lines: list[str] = []
    for row in rows:
        if row.effective_action not in (ADD, COPY, UPDATE):
            continue
        here = (
            models.get_recipe(conn, row.recipe_id)
            if row.effective_action == UPDATE
            else None
        )
        unit = _write_unit(row, here)
        by_material: dict[int, list[tuple[str, float]]] = {}
        for phone_name, material_id, amount, _addition in row.item_sources:
            by_material.setdefault(material_id, []).append(
                (str(phone_name), float(amount))
            )
        for material_id, uses in by_material.items():
            if len(uses) < 2:
                continue
            material = models.get_material(conn, material_id)
            material_name = (
                material.name if material is not None else f"material {material_id}"
            )
            parts = [
                f'{material_name} {_amount_label(amount, unit)} (from "{name}")'
                for name, amount in uses
            ]
            recipe_name = row.new_name or row.recipe.name
            lines.append(f'"{recipe_name}": ' + " and ".join(parts) + ".")
    if not lines:
        return ""
    return (
        "A material would be written twice in one recipe. Check these rows "
        "before you press Bring these in:\n" + "\n".join(lines)
    )


def dropped_rows_text(
    conn: sqlite3.Connection, rows: list[PlannedRow]
) -> str:
    """Name each recipe whose update would remove a row from the copy here.

    An update replaces the whole mix, so a material the phone's recipe leaves
    out goes with it. Only an update writes now: a row the user left out, a
    conflict and an older copy write nothing until they are ticked, and their
    own question comes first. Empty when no update drops a row.
    """
    lines: list[str] = []
    for row in rows:
        if row.effective_action != UPDATE:
            continue
        dropped = [
            f"{name} {old}"
            for kind, name, old, _new in row_changes(conn, row)
            if kind == "removed"
        ]
        if not dropped:
            continue
        if len(dropped) == 1:
            listed = dropped[0]
        else:
            listed = ", ".join(dropped[:-1]) + " and " + dropped[-1]
        recipe_name = row.new_name or row.recipe.name
        lines.append(f'"{recipe_name}": {listed}.')
    if not lines:
        return ""
    return (
        "The phone's rows leave out material rows in your copy. Pressing "
        "Bring these in would remove them:\n" + "\n".join(lines)
    )


def write_rows_text(
    conn: sqlite3.Connection, row: PlannedRow, short: bool = False
) -> str:
    """The rows and the batch weight this import would write, line by line.

    Empty when the press writes nothing for this recipe: a copy already here,
    a row with no matched material, a recipe the user left out, or a conflict
    that is not ticked. A percent recipe names the batch, because an amount
    means nothing without it; a grams recipe's amounts are the weights, so it
    has no batch to name. The values are worked out the same way the write
    works them out, so the lines and the recipe cannot disagree. With `short`,
    only the batch and the totals are named: the window uses that for an
    update, whose change table already names every row that moves.
    """
    action = row.effective_action
    if action not in (ADD, COPY, UPDATE):
        return ""
    here = models.get_recipe(conn, row.recipe_id) if action == UPDATE else None
    unit = _write_unit(row, here)
    weight: Optional[float] = None
    batch_unit = ""
    if unit != "grams":
        weight = _kept_weight(
            row.recipe.batch_weight, here.batch_weight if here is not None else None
        )
        batch_unit = _kept_batch_unit(
            row.recipe.batch_weight_unit,
            here.batch_weight_unit if here is not None else None,
        )
    totals = ""
    if unit == "percent":
        # The same number the editor checks: the base rows should read 100.
        base = sum(
            float(amount)
            for _material_id, amount, is_addition in row.items
            if not is_addition and float(amount) > 0
        )
        additions = sum(
            float(amount)
            for _material_id, amount, is_addition in row.items
            if is_addition and float(amount) > 0
        )
        totals = f"The base rows add up to {base:g} %."
        if additions:
            totals += f" The additions add {additions:g} % more."
    if short:
        if weight is None:
            return totals
        head = f"At a batch of {float(weight):g} {batch_unit}."
        return f"{head} {totals}" if totals else head
    lines: list[str] = []
    for material_id, amount, is_addition in row.items:
        material = models.get_material(conn, material_id)
        name = material.name if material is not None else f"material {material_id}"
        line = f"{name} {_amount_label(amount, unit)}"
        if is_addition:
            line += " (addition)"
        lines.append(line)
    if not lines:
        return ""
    count = len(lines)
    noun = "row" if count == 1 else "rows"
    if weight is None:
        lead = f"Would write {count} {noun}, by weight:"
    else:
        lead = (
            f"Would write {count} {noun} at a batch of "
            f"{float(weight):g} {batch_unit}:"
        )
    text = lead + "\n" + "\n".join(lines)
    if totals:
        text += "\n" + totals
    return text


def _kept(from_file: Optional[str], here: str) -> str:
    """The file's text when it has one to say; otherwise what the copy here has."""
    return here if from_file is None else from_file


def _kept_weight(from_file: Optional[float], here: Optional[float]) -> float:
    """The file's batch weight when it has one to say; otherwise the copy's.

    A new recipe has no copy here, so it falls back to 1000 g. An older file
    has no weight to send, so an update keeps the weight the editor shows.
    """
    if from_file is not None:
        return from_file
    return here if here is not None else 1000.0


def _kept_batch_unit(from_file: Optional[str], here: Optional[str]) -> str:
    """The file's batch unit when it has one to say; otherwise the copy's."""
    if from_file is not None:
        return from_file
    return here or "g"


def identity_changes(
    here: Optional[models.Recipe], recipe: PhoneRecipe
) -> list[tuple[str, str, str]]:
    """The name and cone an update would write over the copy here.

    Kept apart from carried_changes, which decides whether a file is the same
    recipe: a phone that only renamed its copy still leaves the copy here
    alone. When an update does run, though, it writes the phone's name and
    cone, so both are named before the press. An empty cone means the file
    does not say, and an update keeps the cone here, so it is not a change.
    """
    if here is None:
        return []
    changes: list[tuple[str, str, str]] = []
    if recipe.name and recipe.name != here.name:
        changes.append(("Name", here.name, recipe.name))
    if recipe.cone and recipe.cone != (here.target_cone or ""):
        changes.append(("Cone", here.target_cone or "", recipe.cone))
    return changes


def carried_changes(
    here: Optional[models.Recipe], recipe: PhoneRecipe
) -> list[tuple[str, str, str]]:
    """The note, tags and batch this file changes, as (label, now, phone).

    Only fields the file says are compared: an older file has no note to
    send, so it shows no change. Tags compare in their stored form so a phone
    that writes "blue, matte" is not shown as a change when the copy here
    already says "blue,matte".
    """
    if here is None:
        return []
    changes: list[tuple[str, str, str]] = []
    if recipe.notes is not None and recipe.notes != (here.notes or ""):
        changes.append(("Note", here.notes or "", recipe.notes))
    if recipe.tags is not None:
        new_tags = models.normalize_tags(recipe.tags)
        if new_tags != (here.tags or ""):
            changes.append(("Tags", here.tags or "", new_tags))
    if recipe.batch_weight is not None or recipe.batch_weight_unit is not None:
        before = f"{float(here.batch_weight or 0):g} {here.batch_weight_unit or 'g'}"
        weight = here.batch_weight if recipe.batch_weight is None else recipe.batch_weight
        unit = recipe.batch_weight_unit or here.batch_weight_unit or "g"
        after = f"{float(weight or 0):g} {unit}"
        if after != before:
            changes.append(("Batch weight", before, after))
    return changes


def _field_phrase(names: list[str]) -> str:
    """'note and tags changed', or '' when no carried field moved."""
    if not names:
        return ""
    if len(names) == 1:
        joined = names[0]
    else:
        joined = ", ".join(names[:-1]) + " and " + names[-1]
    return joined + " changed"


def _firing_parts(added: int = 0, existing: int = 0) -> list[str]:
    parts = []
    if added:
        parts.append(f"{added} firing result" + ("" if added == 1 else "s") + " added")
    if existing:
        parts.append(
            f"{existing} firing result" + ("" if existing == 1 else "s") + " already here"
        )
    return parts


def change_text(
    added: int = 0,
    copied: int = 0,
    updated: int = 0,
    same: int = 0,
    skipped: int = 0,
    older: int = 0,
    conflicts: int = 0,
    left_out: int = 0,
    firings_added: int = 0,
    firings_existing: int = 0,
) -> str:
    """What an import changed, in the words the window shows."""
    parts = []
    if added:
        parts.append(f"{added} added")
    if copied:
        parts.append(f"{copied} added as copies")
    if updated:
        parts.append(f"{updated} updated")
    if same:
        parts.append(f"{same} already in your library")
    if skipped:
        parts.append(f"{skipped} skipped")
    if older:
        parts.append(f"{older} older copy kept as it is")
    if conflicts:
        parts.append(f"{conflicts} kept because your copy changed here")
    if left_out:
        # The file held more recipes than it brought in, and the line says
        # why, so a short import does not read as a fault.
        parts.append(f"{left_out} left out by you")
    parts.extend(_firing_parts(firings_added, firings_existing))
    return ", ".join(parts) if parts else "nothing to do"


def record_import(
    conn: sqlite3.Connection, export: PhoneExport, summary: ImportSummary
) -> None:
    """Keep one line of history: which file came in and what it changed."""
    conn.execute(
        "INSERT INTO phone_import_runs (file_name, made, added, copied, updated, "
        "same, skipped, older, conflicts, left_out, unmatched, name_changed, "
        "cone_changed, notes_changed, tags_changed, batch_changed, "
        "firings_added, firings_existing) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            export.path.name if export.path is not None else "",
            export.made,
            summary.added,
            summary.copied,
            summary.updated,
            summary.same,
            summary.skipped,
            summary.older,
            summary.conflicts,
            summary.left_out,
            json.dumps(sorted(set(summary.unmatched))),
            summary.name_changed,
            summary.cone_changed,
            summary.notes_changed,
            summary.tags_changed,
            summary.batch_changed,
            summary.firings_added,
            summary.firings_existing,
        ),
    )


def link_run_to_point(conn: sqlite3.Connection, point_id: int) -> None:
    """Stamp the newest history line with the undo point that covers it.

    Called by the window once an import is in, so an undo can find the line
    again. A file that wrote nothing gets no point, and its line is never
    marked undone, because nothing was taken back.
    """
    conn.execute(
        "UPDATE phone_import_runs SET undo_point = ? "
        "WHERE id = (SELECT max(id) FROM phone_import_runs)",
        (int(point_id),),
    )
    conn.commit()


def newest_run_id(conn: sqlite3.Connection) -> int:
    """The id of the newest history line, or 0 when there is none.

    The window notes this before an import, so every line the import adds can
    be found again afterwards, however many files it kept.
    """
    row = conn.execute("SELECT max(id) AS id FROM phone_import_runs").fetchone()
    return int(row["id"] or 0) if row is not None else 0


def link_runs_since(
    conn: sqlite3.Connection, point_id: int, after_id: int
) -> int:
    """Stamp every history line newer than `after_id` with one undo point.

    Several files can come in as one undoable change: each writes its own
    line, and one press of Undo restores the point they all share, so all the
    lines say undone together. A line that already has a point keeps it.
    Returns how many lines were stamped.
    """
    # A line that never had a point holds 0, not NULL, so both mean "free".
    cur = conn.execute(
        "UPDATE phone_import_runs SET undo_point = ? "
        "WHERE id > ? AND (undo_point IS NULL OR undo_point = 0)",
        (int(point_id), int(after_id)),
    )
    conn.commit()
    return int(cur.rowcount or 0)


def link_copy(conn: sqlite3.Connection, path: Optional[Path]) -> None:
    """Remember which copy the newest history line left in the folder.

    The copy is written after the import is recorded, so it is linked here
    rather than in `record_import`. A file that was not copied leaves the
    column empty, and an undo then has nothing to offer to remove.
    """
    if path is None:
        return
    conn.execute(
        "UPDATE phone_import_runs SET copy_path = ? "
        "WHERE id = (SELECT max(id) FROM phone_import_runs)",
        (str(Path(path)),),
    )
    conn.commit()


def copies_for_point(conn: sqlite3.Connection, point_id: int) -> list[Path]:
    """The copies the imports for an undo point left behind, newest first.

    Only files that are still in this database's copy folder count: a row that
    names somewhere else must never lead an undo to delete it.
    """
    folder = copy_folder(conn)
    if folder is None:
        return []
    try:
        folder = folder.resolve()
    except OSError:
        return []
    rows = conn.execute(
        "SELECT copy_path FROM phone_import_runs "
        "WHERE undo_point = ? AND copy_path <> '' ORDER BY id DESC",
        (int(point_id),),
    ).fetchall()
    copies = []
    for row in rows:
        try:
            path = Path(str(row["copy_path"])).resolve()
        except (IndexError, KeyError, OSError, TypeError):
            continue
        if path.parent == folder and path.is_file():
            copies.append(path)
    return copies


def remove_copies(conn: sqlite3.Connection, point_id: int) -> list[Path]:
    """Delete the copies an undo point left behind. Returns the files removed."""
    removed = [path for path in copies_for_point(conn, point_id) if delete_file(path)]
    if removed:
        conn.execute(
            "UPDATE phone_import_runs SET copy_path = '' "
            "WHERE undo_point = ? AND copy_path <> ''",
            (int(point_id),),
        )
        conn.commit()
    return removed


def remove_copy(conn: sqlite3.Connection, path: Path | str) -> bool:
    """Delete one kept copy. False when it is not a file in the copy folder.

    The window only offers copies it listed, but the path is still checked:
    this deletes a file, and a wrong one cannot be put back.
    """
    folder = copy_folder(conn)
    if folder is None:
        return False
    try:
        folder = folder.resolve()
        target = Path(path).resolve()
    except OSError:
        return False
    if target.parent != folder or not target.is_file():
        return False
    return delete_file(target)


def mark_runs_undone(conn: sqlite3.Connection, point_id: int) -> int:
    """Mark the history lines an undo has taken back. Returns how many changed."""
    cursor = conn.execute(
        "UPDATE phone_import_runs SET undone_at = datetime('now') "
        "WHERE undo_point = ? AND undone_at = ''",
        (int(point_id),),
    )
    return int(cursor.rowcount or 0)


@dataclass
class UndoResult:
    """Whether the newest import was taken back, and the line to show."""

    done: bool
    message: str


def _run_entry(conn: sqlite3.Connection, row) -> dict:
    """One history line, with whether an undo can still take it back."""
    try:
        point = int(row["undo_point"] or 0)
        undone = bool(str(row["undone_at"] or ""))
    except (IndexError, KeyError, TypeError):
        point, undone = 0, False
    kept = False
    if point:
        kept = (
            conn.execute(
                "SELECT 1 FROM undo_journal WHERE id = ?", (point,)
            ).fetchone()
            is not None
        )
    return {
        "id": int(row["id"]),
        "file_name": str(row["file_name"] or "a file"),
        "undo_point": point,
        "undone": undone,
        "undoable": bool(point) and not undone and kept,
    }


def newest_import(conn: sqlite3.Connection) -> Optional[dict]:
    """The newest history line, and whether an undo can still take it back.

    A line cannot be undone when it has already been undone, when it wrote
    nothing (so it got no undo point), or when its point has been pruned from
    the journal.
    """
    row = conn.execute(
        "SELECT id, file_name, undo_point, undone_at FROM phone_import_runs "
        "ORDER BY id DESC LIMIT 1"
    ).fetchone()
    return None if row is None else _run_entry(conn, row)


def next_undo(conn: sqlite3.Connection) -> Optional[dict]:
    """The newest history line that can still be undone.

    The button works down the list: once the newest line is undone, the one
    before it is the next the window can take back. A line that wrote nothing,
    or whose point the journal has dropped, is passed over.
    """
    rows = conn.execute(
        "SELECT id, file_name, undo_point, undone_at FROM phone_import_runs "
        "ORDER BY id DESC"
    ).fetchall()
    for row in rows:
        entry = _run_entry(conn, row)
        if entry["undoable"]:
            return entry
    return None


def undo_reason(conn: sqlite3.Connection) -> str:
    """Why the window's Undo button is off, or "" when it can be pressed.

    A grey button with no reason reads as a fault, so the window says which of
    the three cases it is: nothing has come in, every line was undone already,
    or the newest line has no usable point.
    """
    # Local import: undo_journal imports this module inside a function.
    from core.undo_journal import KEEP_POINTS

    if next_undo(conn) is not None:
        return ""
    newest = newest_import(conn)
    if newest is None:
        return "No import has come in yet, so there is nothing to undo."
    if newest["undone"]:
        return (
            "Every import in this list was undone already, so there is nothing "
            "to take back."
        )
    if not newest["undo_point"]:
        return (
            "The newest import wrote nothing to your library, so there is "
            "nothing to take back."
        )
    return (
        f"Only the newest {KEEP_POINTS} changes can be undone. The imports in "
        "this list are older than that."
    )


def _name_list(names: list[str]) -> str:
    """'a', 'a and b', or 'a, b and c': the files in one sentence."""
    if len(names) <= 1:
        return names[0] if names else ""
    return ", ".join(names[:-1]) + " and " + names[-1]


def undo_newest_import(conn: sqlite3.Connection) -> UndoResult:
    """Put the library back as it was before the newest line that can be undone.

    The phone file has already gone, so this is the way back from inside the
    import window. One press takes one line, newest first: press again and the
    line before it goes too. The copy an import kept is left alone, because it
    is the only other record of that file. A line that cannot be undone says
    why instead of doing nothing in silence.
    """
    # Local import: undo_journal imports this module inside a function, and a
    # module-level import here would close that loop.
    from core.undo_journal import KEEP_POINTS, restore_point

    target = next_undo(conn)
    if target is None:
        newest = newest_import(conn)
        if newest is None:
            return UndoResult(
                False, "No phone file has come in yet, so there is nothing to undo."
            )
        name = newest["file_name"]
        if newest["undone"]:
            return UndoResult(
                False,
                f"{name} was undone already, and no other line in the list can "
                "be undone.",
            )
        return UndoResult(
            False,
            f"{name} cannot be undone. It wrote nothing to your library, or its "
            f"undo is no longer kept (only the last {KEEP_POINTS} changes are).",
        )
    name = target["file_name"]
    point = target["undo_point"]
    try:
        restore_point(conn, point)
    except (ValueError, sqlite3.Error) as exc:
        return UndoResult(False, f"{name} could not be undone: {exc}")
    # Several files taken in together share one point, so one press takes them
    # all back. The message names every file the press took, not only the
    # newest one, or it would claim less than it did.
    taken = [
        str(row["file_name"] or "a file")
        for row in conn.execute(
            "SELECT file_name FROM phone_import_runs "
            "WHERE undo_point = ? ORDER BY id",
            (point,),
        ).fetchall()
    ] or [name]
    if len(taken) == 1:
        return UndoResult(
            True,
            f"{taken[0]} was undone. Your library is back as it was before "
            "that import.",
        )
    return UndoResult(
        True,
        f"{_name_list(taken)} were undone. Your library is back as it was "
        "before those imports.",
    )


def history_entries(conn: sqlite3.Connection, limit: int = 5) -> list[dict]:
    """The last few imports, newest first, ready to show in the window."""
    entries: list[dict] = []
    for row in conn.execute(
        "SELECT * FROM phone_import_runs ORDER BY id DESC LIMIT ?", (max(0, int(limit)),)
    ).fetchall():
        try:
            unmatched = json.loads(row["unmatched"] or "[]")
        except (TypeError, ValueError):
            unmatched = []
        text = change_text(
            added=row["added"],
            copied=row["copied"],
            updated=row["updated"],
            same=row["same"],
            skipped=row["skipped"],
            older=row["older"],
            conflicts=row["conflicts"],
            left_out=row["left_out"],
            firings_added=row["firings_added"],
            firings_existing=row["firings_existing"],
        )
        fields = []
        if row["name_changed"]:
            fields.append("name")
        if row["cone_changed"]:
            fields.append("cone")
        if row["notes_changed"]:
            fields.append("note")
        if row["tags_changed"]:
            fields.append("tags")
        if row["batch_changed"]:
            fields.append("batch size")
        field_text = _field_phrase(fields)
        if field_text:
            text += " \u2014 " + field_text
        if unmatched:
            text += " \u2014 not in your library: " + ", ".join(str(n) for n in unmatched)
        try:
            undone = bool(str(row["undone_at"] or ""))
        except (IndexError, KeyError, TypeError):
            undone = False
        if undone:
            # The work is gone from the library; say so instead of leaving a
            # line that claims recipes which are no longer there.
            text += " \u2014 undone"
        entries.append(
            {
                "file_name": str(row["file_name"] or "a file"),
                "made": str(row["made"] or ""),
                "imported_at": str(row["imported_at"] or ""),
                "what_changed": text,
                "undone": undone,
                "fields_changed": fields,
            }
        )
    return entries


def may_delete_source(rows: list[PlannedRow]) -> bool:
    """True when every recipe in the file was dealt with, so the file can go.

    A skipped recipe (no row matched) keeps the file: the user may want to fix
    the material and try the same file again. A conflict or an older copy keeps
    it too: nothing from that row was read in, and a phone with a slow clock
    can lose work when its file is thrown away. Ticking Replace? settles either
    one, and then the file can go. A recipe left out with Bring in? is the
    user's own answer, so it does not keep the file -- unless every recipe is
    left out, and then the file is the only copy and stays.
    """
    if not rows:
        return False
    actions = [row.effective_action for row in rows]
    if all(action == LEAVE for action in actions):
        # Every recipe was left out: the file is the only copy of it, so it
        # stays and the user can change their mind.
        return False
    return all(action not in (SKIP, CONFLICT, OLD) for action in actions)


COPY_FOLDER = "phone_imports"
# How many kept copies the window leaves alone when it clears the old ones.
KEEP_COPIES = 5


def database_folder(conn: sqlite3.Connection) -> Optional[Path]:
    """The folder that holds the open database, asked of SQLite itself."""
    try:
        rows = conn.execute("PRAGMA database_list").fetchall()
    except sqlite3.Error:
        return None
    for row in rows:
        try:
            path = str(row["file"] or "")
        except (IndexError, KeyError, TypeError):
            # A connection built elsewhere may return plain tuples.
            path = str(row[2] or "") if len(row) > 2 else ""
        if path:
            return Path(path).parent
    return None


def keep_copy(conn: sqlite3.Connection, source: Path | str) -> Optional[Path]:
    """Copy a phone file beside the database before the original is removed.

    A good import deletes the file, so a wrong import had no way back except
    undo. The copy goes into `phone_imports` next to the database and can be
    chosen by hand for a second try. A name that is taken gets a number
    ("phone-recipes-2026-12-10 (2).json") so an earlier copy is never lost.

    Returns the copy's path, or None when there is nowhere to put it (an
    in-memory database) or the copy cannot be written. A failed copy must not
    fail the import, which has already been written.
    """
    source = Path(source)
    folder = database_folder(conn)
    if folder is None:
        return None
    target_folder = folder / COPY_FOLDER
    try:
        target_folder.mkdir(parents=True, exist_ok=True)
        target = target_folder / source.name
        number = 2
        while target.exists():
            target = target_folder / f"{source.stem} ({number}){source.suffix}"
            number += 1
        shutil.copy2(source, target)
    except OSError:
        return None
    return target


def copy_folder(conn: sqlite3.Connection) -> Optional[Path]:
    """The folder that holds the kept copies, or None without a database file."""
    folder = database_folder(conn)
    return None if folder is None else folder / COPY_FOLDER


def _modified(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


def saved_copies(conn: sqlite3.Connection) -> list[Path]:
    """The copies kept from phone files, newest first. Empty when there is none."""
    folder = copy_folder(conn)
    if folder is None:
        return []
    try:
        files = [
            path
            for path in folder.iterdir()
            if path.is_file() and path.suffix.lower() == ".json"
        ]
    except OSError:
        return []
    return sorted(files, key=_modified, reverse=True)


def prune_copies(conn: sqlite3.Connection, keep: int = KEEP_COPIES) -> list[Path]:
    """Delete all but the newest `keep` copies. Returns the paths that went.

    The newest are kept, because they belong to the most recent imports. A file
    that cannot be removed is left where it is, and the rest still go.
    """
    keep = max(0, int(keep))
    removed: list[Path] = []
    for path in saved_copies(conn)[keep:]:
        try:
            path.unlink()
        except OSError:
            continue
        removed.append(path)
    return removed


def _count(count: int, word: str) -> str:
    return f"{count} {word}" if count == 1 else f"{count} {word}s"


def kept_reason(rows: list[PlannedRow]) -> str:
    """Why the file stays, in the words the window shows. Empty when it can go.

    Three things keep it: a recipe still in conflict (the copy changed here and
    its Replace? tick is off), a recipe whose phone copy is older than the copy
    here (its tick is off too), and a recipe with no row that matched a
    material. They are different problems and are named as such; the conflict
    used to be reported as a material that was not found.
    """
    actions = [row.effective_action for row in rows]
    conflicts = actions.count(CONFLICT)
    older = actions.count(OLD)
    skipped = actions.count(SKIP)
    if rows and all(action in (LEAVE, SAME) for action in actions) and LEAVE in actions:
        return (
            "The file was kept: you left every recipe out, so nothing was "
            "brought in. Tick Bring in? for the ones you want."
        )
    if not conflicts and not older and not skipped:
        return ""
    if conflicts or older:
        reasons = []
        if conflicts:
            reasons.append(f"{_count(conflicts, 'recipe')} still in conflict")
        if older:
            reasons.append(f"{_count(older, 'recipe')} older than the copy here")
        text = "The file was kept: " + " and ".join(reasons)
        if skipped:
            text += (
                ", and "
                f"{_count(skipped, 'recipe')} could not be matched to your materials."
            )
            return text
        return text + ". Tick Replace? to use the phone's rows, or press Delete the file."
    return (
        f"The file was kept: {_count(skipped, 'recipe')} could not be matched to "
        "your materials."
    )


def delete_file(path: Path | str) -> bool:
    """Remove the phone file after a good import. False when it cannot be removed."""
    try:
        Path(path).unlink()
        return True
    except OSError:
        return False


def delete_question(path: Path | str, rows: list[PlannedRow]) -> str:
    """The sentence the window asks before it removes a phone file.

    Only the recipes the delete would really throw away are counted: one that
    is already in the library loses nothing, so it is not reported as work
    that would be gone. A file where nothing would be lost says so.
    """
    name = Path(path).name
    if not rows:
        return (
            f"Delete {name}? It holds no recipes, and nothing in your library "
            "changes."
        )
    lost = sum(1 for row in rows if row.effective_action != SAME)
    if not lost:
        return (
            f"Delete {name}? Every recipe in it is already in your library, and "
            "nothing in your library changes."
        )
    return (
        f"Delete {name}? {_count(lost, 'recipe')} in it will not be brought "
        "in, and nothing in your library changes."
    )


def delete_source_reason(path: Path | str) -> str:
    """Delete a phone file the user chose to drop. '' when it went.

    A file can be kept after an import (a conflict, an older copy, a material
    that is missing) and then has to be dealt with by hand. The window's
    Delete the file button calls this, and the name is checked first: this
    removes a file, and a wrong one cannot be put back. Returns the sentence
    that says why a file stayed, so the window never blames the wrong cause.
    """
    target = Path(path)
    if not _is_export_name(target.name):
        return f"{target.name} is not a phone recipe file, so it was not deleted."
    if not target.is_file():
        return f"{target.name} is not there any more, so there was nothing to delete."
    if delete_file(target):
        return ""
    return (
        f"{target.name} could not be deleted. It may be open in another program."
    )


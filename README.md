# Ceramic Glaze Analyzer — Phase 1 + Phase 2 + Phase 3 + Phase 4 + Phase 5

Phase 1: **core data model & materials database**. Phase 2: **chemistry
engine** (UMF, COE, cone estimate, Stull chart data, durability triangle,
formulation solver). Phase 3: **desktop UI** (PySide6) — recipe entry,
searchable material autocomplete, add-new-material flow, and a live
chemistry readout. Phase 4: **inventory & shopping list** — an on-hand
materials screen, a live recipe-vs-inventory cross-reference for a given
batch size, a derived shopping list, and an optional cost estimate.
Phase 5 (**final phase**): **recipe log / history** — structured
test-firing records (one recipe can have many), a searchable/filterable
log of every saved recipe, and opening a logged recipe shows its
formulation, chemistry, inventory status, and firing history together.
All built on Phases 1 & 2 without those layers ever importing from the UI.

New to the program? Read **[USER_GUIDE.md](USER_GUIDE.md)**. It is written for
someone who has never seen the tool: a first-recipe walkthrough, then one
chapter per tab and menu.

## What's here

This is the original Phase 1–5 module map. Later features add more modules under
`core/` and `ui/` (for example `core/clay_body_tests.py`,
`core/chemistry/clay_body_advice.py`, the chart widgets and their suites); the
sections below describe them. `tools/` holds the release check, coverage,
wiring audit, guide builder and seed-material helper.

```
glaze_analyzer/
  core/
    __init__.py
    database.py             # SQLite schema + connection setup + migrations (Phase 1, extended every phase since)
    models.py                # dataclasses + CRUD repository functions (Phase 1, extended every phase since)
    recipe_files.py           # per-recipe on-disk folder for firing-test and Lookbook photos (Phase 5)
    clay_body_tests.py        # clay body test log: add, edit, delete, sorted list and firing-range summary
    glaze_lookbook.py        # glaze search and filters, firing details, combined photo list, upload, edit, remove and main photo
    phone_import.py           # the phone app's recipe file -> planned recipes (schema 8)
    seed_data.py                # 89 common studio materials with oxide analyses (Phase 1)
    seed.py                      # idempotent seeding logic (Phase 1)
    chemistry/                # Phase 2 — pure calculation engine, built on core.models
      __init__.py
      reference_data.py        # molecular weights, oxide roles, COE factors, cone/surface/safety tables (all sourced/cited)
      umf.py                    # UMF calculator + Si:Al ratio
      coe.py                    # thermal expansion ESTIMATE (English & Turner)
      cone.py                   # firing-range ESTIMATE
      stull.py                     # Stull chart plotting data + region estimate
      fabbri_fiori.py              # clay body SiO2/Al2O3/other-oxide plot and guide fields
      clay_body_advice.py          # clay body analysis, glaze fit advice and trial changes
      durability_triangle.py        # Flux:Alumina:Silica safety/durability data
      solver.py                      # formulation solver + substitution suggester
  ui/                        # Phase 3 — PySide6 desktop UI, built on core/ (never the reverse)
    __init__.py
    search_logic.py            # material name/alias filtering + exact-match — pure, no Qt
    material_form_logic.py      # add-material validation — pure, no Qt
    chemistry_formatting.py      # formats Phase 2 results for display — pure, no Qt
    recipe_editor_logic.py        # row/total/save-validation bookkeeping — pure, no Qt
    materials_cache.py             # shared, refreshable materials list (Qt: QObject)
    material_search_field.py        # searchable material combo box (Qt widget)
    add_material_dialog.py           # "Add new material" form (Qt dialog)
    recipe_editor.py                  # recipe metadata + material/amount rows (Qt widget)
    chemistry_panel.py                 # live UMF/COE/cone/Stull/triangle readout (Qt widget)
    unit_conversion.py                   # g/kg/lb/oz weight conversion -- pure, no Qt (Phase 4)
    inventory_logic.py                    # batch needs/shopping-list/cost-estimate math -- pure, no Qt (Phase 4)
    inventory_screen.py                    # on-hand materials view/add/edit dialog (Qt, Phase 4)
    inventory_panel.py                      # recipe <-> inventory cross-reference + shopping list (Qt, Phase 4)
    materials_browser.py                     # full searchable materials database + add flow (Qt, post-Phase-4)
    clay_bodies_screen.py                     # clay bodies, Fabbri & Fiori diagram, advice, test log and fit preview (Qt)
    clay_body_dialog.py                       # add/edit clay body, including its linked recipe (Qt)
    clay_body_test_dialog.py                  # add/edit one clay body test-bar reading (Qt)
    firing_test_dialog.py                     # add/edit one test-firing record, incl. photos (Qt, Phase 5)
    firing_history_panel.py                    # firing-test history for the loaded recipe (Qt, Phase 5)
    photo_gallery.py                             # cross-firing-test photo viewer w/ prev/next (Qt, post-Phase-5)
    glaze_lookbook_screen.py                      # searchable/filterable glaze list with firing details, thumbnails, photos, upload, edit, remove, main photo and open in editor (Qt)
    recipe_log_logic.py                         # search/filter logic for the Recipe Log -- pure, no Qt (Phase 5)
    recipe_log_screen.py                         # searchable/filterable log of every saved recipe (Qt, Phase 5)
    main_window.py                                # ties it all together + owns the DB connection (Qt)
  tests/
    verify_phase1.py   # smoke-test suite for the Phase 1 model (extended every phase since -- schema/repository layer)
    verify_phase2.py    # validation suite for the chemistry engine
    verify_phase3_logic.py  # validation suite for the UI's non-Qt logic modules
    verify_phase4_logic.py  # validation suite for unit_conversion.py + inventory_logic.py
    verify_phase5_logic.py  # validation suite for recipe_log_logic.py
    verify_phone_import.py    # the phone app's recipe file: read, plan, import
    verify_phone_import_dialog.py  # the import window: table, button, press
    verify_glaze_lookbook.py    # glaze search/filters, firing details, photo thumbs, notes, upload, edit, remove and main photo
  tools/                # release check, coverage, wiring audit, guide PDF builder, seed-material helper
  main.py              # Phase 3 desktop app entry point: `python main.py`
  init_db.py           # CLI: creates + seeds data/glaze_analyzer.db
  requirements.txt
  README.md
  USER_GUIDE.md / USER_GUIDE.pdf
```

`core/` (including `core/chemistry/`) has **zero UI imports** (no PyQt,
PySide, or Tkinter) — verified by `grep -rn "pyqt\|pyside\|tkinter" core/`
turning up nothing but this note. That's intentional: it's the boundary
that lets a later mobile front end reuse this exact engine. `ui/` is the
only package that imports PySide6, and only `ui/` imports from `core/` —
never the other way around.

## Data model

- **materials** — name, aliases, category, oxide analysis (stored as a
  JSON dict of oxide → weight %, e.g. `{"SiO2": 71.4, "Al2O3": 15.8, ...}`
  rather than fixed columns, so new oxides don't require a schema
  migration), LOI, optional cost, usage counter (for Phase 3
  autocomplete), source notes, and a `verified` flag (seed data vs.
  user-added/unconfirmed).
- **recipes** — name, target cone, notes, created date, and a set of
  **recipe_items** (material + amount as either % or grams, plus
  `is_addition` marking a colorant/addition on top of the base 100% --
  Phase 4). Test-firing results are *not* fields on the recipe itself
  (see **firing_tests** below).
- **inventory** — on-hand quantity, unit, and an optional reorder
  threshold per material, used for low-stock flags.
- **firing_tests** (Phase 5) — one row per test-firing of a recipe
  (one-to-many, since a recipe can be fired and evaluated more than
  once): date fired, cone actually reached, kiln atmosphere, surface
  result, a list of defect tags, notes, and photo paths. Photos
  themselves live on disk in a per-recipe folder (see
  `core/recipe_files.py`), never as a BLOB in the database.

## Seed data

`core/seed_data.py` ships 89 materials covering feldspars, silica
sources, kaolins/ball clays/fireclays, carbonate and borate fluxes,
common Ferro frits, alumina sources, colorant oxides/carbonates,
opacifiers, a handful of commercial stains, and a few notably variable
materials (Gerstley Borate, wood ash).

**These analyses are approximate**, drawn from commonly published
figures (Digitalfire-style typical analyses and standard references).
Real materials vary by supplier, mine, and batch — Gerstley Borate and
ball clays especially. A few entries reflect that explicitly: proprietary
stains have no oxide breakdown (manufacturer-only data) and are marked
`verified=False`; wood ash and volcanic ash are marked unverified since
they're inherently source-dependent. Treat this seed set as a solid
starting point, not a certificate of analysis — especially for anything
food-safety-relevant.

### Adding new seed materials to an old database

The app does not add new seed rows to a database that already exists, so a
library made before a seed change keeps the materials it started with.
`tools/add_seed_materials.py` does that one step, and nothing else:

```bash
python tools/add_seed_materials.py            # show what is missing, write nothing
python tools/add_seed_materials.py --apply    # add them, after a backup copy
```

The same step is in the app, with no command line: **Tools → Add missing starter
materials…**. It shows the names first and makes a backup copy before it adds
them.

The preview opens the file read-only, so looking at a library cannot change it,
and nothing is written until you pass `--apply`. It adds a seed material only
when none of its names is already in the library. That works both ways: a
material you renamed (keeping the old name as an alias) is not added twice, and
neither is one your library already has under a seed alias, such as
"Kyanite 48" for "Kyanite". It never updates a row that is already there, so an
analysis you edited stays as you typed it. `--db PATH` points it at another
database file.

## Running it

```bash
pip install -r requirements.txt        # Phase 3 adds PySide6 (Phase 2 needs numpy+scipy)
python init_db.py                      # creates + seeds data/glaze_analyzer.db
python tests/verify_phase1.py          # Phase 1 smoke-test suite
python tests/verify_phase2.py          # Phase 2 chemistry-engine validation suite
python tests/verify_phase3_logic.py    # Phase 3's non-Qt logic validation suite
python tests/verify_phase4_logic.py    # Phase 4's non-Qt logic validation suite
python tests/verify_phase5_logic.py    # Phase 5's non-Qt logic validation suite
python tests/verify_atomic_saves.py    # recipe-write atomicity suite
python tests/verify_ui_write_handlers.py  # UI failure dialogs + debounce (offscreen)
python tests/verify_material_field.py  # material field: no duplicate name, dropdown (offscreen)
python tests/verify_backup_restore.py  # backup copies, rotation, restore, refusals
python tests/verify_revisions.py     # recipe revisions, tags, duplication
python tests/verify_export.py        # bench sheet (HTML) and CSV export
python tests/verify_firing_advice.py # recorded defects -> ranked suggestions
python tests/verify_reference_data.py # chemistry reference-data checks
python tests/verify_recipe_import.py # paste-in recipe import (text -> rows)
python main.py                         # launches the desktop app
.\build.ps1                            # optional: standalone dist\ copy
.\build.ps1 -Smoke                     # build, then smoke-test the packaged exe
```

Every suite is standalone and exits non-zero on failure, so all of them can
be run at once with:

```bash
for f in tests/verify_*.py; do python "$f" || break; done
```

`python run_all_tests.py` does the same thing with a per-suite summary, a
total check count, and a warning if `data/glaze_analyzer.db` changed during
the run (no suite may touch it).

`init_db.py` and the seeding step are both idempotent — safe to run
repeatedly without creating duplicate materials.

### Building a standalone copy (optional)

To use the app on a computer without Python installed, build a
self-contained Windows folder -- the source tree is not changed and you keep
editing it and running `python main.py` as usual:

```powershell
python -m pip install --user pyinstaller   # once
.\build.ps1
.\build.ps1 -Smoke                          # also start the packaged exe on a temp database
```

That writes `dist\GlazeAnalyzer\GlazeAnalyzer.exe` (+ `_internal\`), with
PySide6, numpy and scipy bundled. On the first build it copies the current
`data\` folder beside the exe so the packaged app opens with the real recipes.
After that, a rebuild moves the packaged app's own `data\` folder aside and
puts it back after PyInstaller finishes, so its database and photos are kept.
The packaged copy keeps its own database (a snapshot, not a second live app);
`build\` and `dist\` are git-ignored, so rebuilding is always safe. Both are
skipped by version control, and deleting them loses nothing but the build
itself. Each build also refreshes a **Glaze Analyzer** shortcut on the desktop,
aimed at the new exe, and a **Glaze Analyzer User Guide** shortcut for the
rebuilt `USER_GUIDE.pdf` beside the exe. It builds the PDF from `USER_GUIDE.md`
straight into the package, so the source tree is not changed. `-Smoke` runs the
packaged exe's schema, tab, recipe save and dialog check (Add Material,
Preferences and stock history) against a throwaway database;
`tools\release_check.ps1` runs every suite first, then that build and smoke
check.

The exe and the app window both carry the icon in `assets/icon.ico`: a cream
bowl with celadon glaze running down it, drawn at 16 to 256 px. That one file
is also what Explorer and the desktop shortcut show. The six pictures it was
chosen from are in `assets/icon_candidates/`.

### A note on how Phase 3 was verified

This build session ran in a cloud sandbox with no network access to
install PySide6 (both pip and apt were blocked), so **the GUI itself
could not be run or screenshotted from here** — only statically
reviewed (every file syntax-checked with `py_compile`, plus a careful
manual read-through that caught and fixed a few real bugs: a usage-
counter double-increment risk, a table row-removal button that
wouldn't have reliably found its row, and a couple of Qt "current vs.
selected" signal-timing edge cases).

To compensate, as much of Phase 3's actual logic as possible was
factored out into plain-Python modules with zero Qt imports (see the
`*_logic.py` / `*_formatting.py` files above) specifically so it could
be verified for real, headlessly, in this sandbox —
`tests/verify_phase3_logic.py` covers material search/filtering,
add-material validation, chemistry-result formatting, and recipe-row
bookkeeping (52 checks, all passing). The Qt widget files themselves
are comparatively thin wiring on top of that tested logic, but they
still need a real run on your machine to fully confirm — please try it
out and let me know if anything misbehaves (a specific error message
or what you clicked when it happened is the fastest way for me to fix
it without being able to reproduce it here).

**Update, post-Phase-4:** that real run surfaced a genuine crash this
static review couldn't have caught — focusing any material search field
(e.g. clicking into the first row of a new recipe) crashed the app
immediately with a stack overflow. Root cause: `material_search_field.py`
shows its results dropdown as a `Qt::Popup` window, and showing that
popup was itself triggering a `FocusOut` on the search field, which the
field's own event filter reacted to by hiding the popup, which handed
focus back and fired a `FocusIn`, which showed the popup again —
unbounded recursion. Fixed with a reentrancy guard around the
show/hide logic (`ui/material_search_field.py`'s `eventFilter`), plus
`WA_ShowWithoutActivating` on the popup itself. Verified with a headless
PySide6 run driving real focus/type/click/remove-row interactions
end-to-end (not just `py_compile`), since PySide6 turned out to be
available after all in the session that found this.

## Verification

`tests/verify_phase1.py` runs against a temporary throwaway database
(never touches your real data) and checks: seeding + re-seeding
behavior, name/alias lookup, category filtering, the verified/unverified
distinction, usage-count tracking, full recipe create/read/update/delete
round-tripping (including the 100%-total case, in-place amount updates,
and `is_addition` for colorants), inventory add/update/low-stock
detection, and (Phase 5) firing-test CRUD, the Recipe Log's aggregate
view, per-recipe photo storage, and that deleting a recipe cascades its
firing tests and removes its whole file folder. All 108 checks currently
pass.

`tests/verify_phase2.py` checks the chemistry engine against: hand-
computable sanity cases (single-material UMF, mass-balance, scale
invariance), a set of well-known reference glazes (Cone 6 Clear, Shino,
Magnesia Matte, Celadon, Tenmoku — all built from Phase 1's existing
seed materials) for chemically sensible/internally-consistent results,
a solver round-trip test (recovering a known recipe's weight percentages
from its own target UMF), solver behavior when a target oxide has no
available source, and the substitution suggester. All 44 checks
currently pass.

`tests/verify_phase3_logic.py` checks the UI's non-Qt logic: material
search filtering/exact-matching (name and alias, case-insensitive),
add-material form validation (duplicate names, out-of-range weights,
the informational-not-blocking oxide-total warning), chemistry-result
formatting, and recipe-editor row bookkeeping (totals, save validation,
catching a material used in two rows). All 52 checks currently pass.

`tests/verify_phase4_logic.py` checks the inventory/shopping-list math:
weight-unit conversion (g/kg/lb/oz, including round-tripping and
rejecting unrecognized units), batch-needs calculation for both
percent-basis (scaled against an entered batch size) and grams-basis
(absolute amounts) recipes, the on-hand-vs-needed sufficiency call
(including the "no inventory record = zero on hand" and "unrecognized
inventory unit = can't tell" cases), shopping-list derivation, and the
cost estimate's per-material unit conversion and its handling of
unpriced/unconvertible materials, and the batch-deduction plan. All 49 checks
currently pass.

`tests/verify_phase5_logic.py` checks the Recipe Log's search/filter
logic: cone matching against both a recipe's target and every cone it
was actually fired at, result-tag matching against both surface results
and defects across a recipe's firing history, search/cone/material/tag
filters combining with AND semantics, the distinct-value helpers that
populate the filter dropdowns, and picking the most recent firing test
out of an already-sorted history. All 32 checks currently pass.

This session's sandbox has PySide6 installed and no blocking network
restrictions, so unlike Phase 3, Phase 4's Qt widgets were **actually
run and visually verified** (not just statically reviewed) — driven
headlessly via `QT_QPA_PLATFORM=offscreen` (with `QT_QPA_FONTDIR`
pointed at Windows' font directory, needed for legible text under that
platform plugin) with screenshots captured at each step: an empty
inventory dialog, adding/editing/removing rows, a percent-basis recipe
cross-referenced against partial stock (correct shortfalls and a
shopping list), the same recipe re-checked on a grams basis, an
unrecognized inventory unit correctly falling back to "can't compare"
instead of a wrong answer, and the cost estimate correctly excluding
unpriced materials by name. See "A note on how Phase 3 was verified"
above for why that wasn't possible for the earlier phase.

## Phase 2 — Chemistry engine

Everything in `core/chemistry/` operates on `core.models.Material` /
`Recipe` / `RecipeItem` objects (or plain weight-percent lists for
quick testing) and returns dataclasses carrying both the numbers and a
`warnings` list — every estimate-producing function surfaces its own
caveats rather than presenting a bare number. See each module's
docstring for full sourcing notes; short version:

- **UMF** (`umf.py`): standard flux-normalized (unity=1) formula —
  Li2O/Na2O/K2O/CaO/MgO/SrO/BaO/ZnO/PbO as flux, Al2O3+B2O3 as R2O3,
  SiO2+TiO2+ZrO2 as RO2, colorant/opacifier oxides tracked separately.
  Plus the Si:Al molar ratio.
- **COE** (`coe.py`): *estimate only, not a substitute for a
  dilatometer reading.* English & Turner (1927) weight-fraction
  factors, cross-checked against two independent published
  reproductions. B2O3 and Li2O are flagged low-confidence (the "boric
  oxide anomaly" and lithium's documented non-linearity above ~5 mol%
  are real, disputed-in-the-literature effects, not implementation
  gaps).
- **Cone estimate** (`cone.py`): *a starting estimate, not a
  guarantee.* Matches UMF against Stull-1912-derived per-cone
  Al2O3/SiO2/B2O3 windows (Digitalfire/Glazy/Ceramic Arts Network
  extensions). Reports both a narrow "best estimate" (closest-centered
  cone(s)) and a wider honest "compatible" range, since the published
  windows are intentionally generous guidance zones that often overlap
  many cones.
- **Stull chart data** (`stull.py`): SiO2/Al2O3 UMF coordinates plus an
  approximate region classification (underfired-immature / devitrification-
  dry-risk / mature-matte / mature-satin / mature-glossy /
  outside-mapped-range). Chart *rendering* is a later UI-phase concern —
  this produces the coordinates and labels only.
- **Durability triangle** (`durability_triangle.py`): Flux : Alumina :
  Silica convention (as selected) — B2O3 grouped with flux for this
  chart specifically. Flags a risk zone from flux/silica/alumina
  proportions plus specific known-risk oxides (Pb, Cd, Ba, Li, Mn, Ni).
  *Not a certified food-safety test* — leach-test anything food-contact.
- **Solver** (`solver.py`): given a target UMF and an available-materials
  pool (e.g. Phase 1 inventory), solves for weight percentages (≥0,
  sum=100) via SciPy SLSQP against the real forward UMF model (multiple
  restarts against local minima), reports a 0–100 fit score, and flags
  oxides the pool simply can't supply. Also includes a substitution
  suggester (cosine similarity over oxide-analysis vectors).

## Phase 3 — Desktop UI

Run with `python main.py` (needs `data/glaze_analyzer.db` to already
exist — run `init_db.py` first). Three panes: a recipe list sidebar,
the recipe editor (name/target cone/notes/unit + material rows), and a
live chemistry readout that recomputes on every change.

- **Material search field** (`material_search_field.py`): focusing an
  empty field shows every material sorted by usage count (most-used
  first, per `core.models.list_materials(order_by_usage=True)`);
  typing filters that list live against name OR alias; clicking a
  result (or typing a full exact name and tabbing/clicking away) fills
  the field and bumps `usage_count` — but only once per genuine
  selection, not on every focus-in/out, and not when a saved recipe is
  merely loaded/viewed. A field whose text is already a material's exact
  name shows nothing underneath it, and the completion dropdown closes
  as soon as the text resolves — so the material is never drawn twice,
  once in the field and once again under it. Typing an *alias* is the
  one case that still adds a line: "✓ " plus the canonical name it
  resolved to, which is information the field itself doesn't show.
- **Unknown material handling**: text that doesn't match anything shows
  "⚠ Material not found in database" with an "Add new material…"
  button. That opens `add_material_dialog.py` — manual entry of name,
  category, aliases, an oxide-analysis table, LOI, and cost, always
  saved with `verified=False` per the Phase 1 schema. On save, the new
  material is immediately applied to the row that triggered it (and any
  other open row that happened to have the same not-yet-added text).
  The web-search-prefill **stretch goal is not built** — it needs an
  external search service, and the app stays offline. The add and edit
  material forms say this beside **Find analysis**: the search covers only
  the library and the bundled reference list, not the internet. Manual
  entry is the complete path, per the brief's fallback instruction.
- **Chemistry panel** (`chemistry_panel.py`): recomputes from Phase 2 on
  every recipe change and shows the full UMF table, Si:Al ratio, COE
  estimate, and cone recommendation, plus every warning Phase 2
  attaches to those results (COE/cone estimate caveats, food-safety
  oxide flags, etc.) in one place so they're hard to miss. Stull chart
  and durability-triangle data are shown as text/numbers (coordinates,
  percentages, region/risk labels) rather than a rendered chart —
  Phase 2 already computes the underlying data; actually plotting it on
  an axes figure is left for a later UI pass, per the brief's "your
  call" on sequencing.
- **Phase 1 addition**: `core/models.py` gained the ability to edit and
  re-save an existing recipe, because Phase 1 only ever had `add_recipe`
  (insert) — there was no way to save an existing recipe's fields or item
  list, which Phase 3's editor needs. That is now one call,
  `save_recipe(conn, recipe, items)`, which writes the recipe's own fields
  and its full item list inside a single transaction. The earlier split
  into `update_recipe()` + `set_recipe_items()` committed each step on its
  own, so a failure between them could rename a recipe while leaving the
  old formulation attached. Covered by `verify_phase1.py` and
  `verify_atomic_saves.py`.

## Phase 4 — Inventory & Shopping List

Built entirely on Phase 1's existing `inventory` table and repository
functions (`upsert_inventory` / `list_inventory` / `get_inventory_item` /
`list_low_stock` / `remove_inventory_item`) — no schema changes. Two new
Qt surfaces, both built on two new pure logic modules:

- **Inventory screen** (`inventory_screen.py`, opened via the "Inventory…"
  button in the sidebar): a non-modal dialog listing on-hand materials —
  quantity, unit, and an optional reorder threshold. Existing rows save
  immediately on edit (no separate save step/draft state to lose). New
  materials are added via the same searchable `MaterialSearchField`
  combo box Phase 3 built for recipe rows, including its "not found →
  add new material" flow; adding a material already tracked is blocked
  with a message pointing at the existing row instead of creating a
  duplicate.
- **Recipe ↔ inventory cross-reference** (`inventory_panel.py`, a tab
  next to the Chemistry panel, live-updating on every recipe edit): for
  a percent-basis recipe, enter a batch size (any of g/kg/lb/oz) and it
  scales each row's percentage into grams needed; a grams-basis recipe's
  amounts are already absolute, so the batch-size input is disabled and
  needed amounts are the row values directly. Each material shows
  needed vs. on-hand (inventory quantity converted to grams for a real
  comparison) and a clear ✓/⚠/? status. A material with no inventory
  record at all is treated as zero on hand (fully short), not silently
  skipped. A material whose on-hand unit isn't one of g/kg/lb/oz is
  flagged as "can't compare" rather than guessed at.
- **Shopping list**: derived directly from the cross-reference — every
  material with a definite shortfall, with the quantity (in grams)
  needed to make up the difference. The "can't compare" (unrecognized
  unit) cases are listed separately rather than folded into a shopping
  quantity that might be wrong.
- **Cost estimate** (optional per the brief, included): if a material's
  Phase 1 `cost_per_unit`/`cost_unit` is set, the needed amount is
  converted into that material's own cost unit and priced; the panel
  totals whatever's priceable and names anything excluded (no cost
  entered, or a cost unit this app can't convert) rather than silently
  omitting it from the total with no explanation.
- `unit_conversion.py` is the one new piece of shared infrastructure:
  nothing before Phase 4 needed to compare two numbers that could
  legitimately be in different units (recipe amounts, inventory
  quantities, and cost units were previously just labels attached to a
  number). It covers g/kg/lb/oz only — anything else is reported as
  unconvertible rather than guessed at, consistent with this codebase's
  existing preference for an honest "can't tell" over a wrong answer.

## Post-Phase-4: dropdown cap bug + Materials Database tab

A second real bug turned up once actual usage was possible: the recipe
editor's material search field showed every material sorted by
`(usage_count DESC, name ASC)` when you focused it empty to browse, but
`ui/search_logic.py`'s `visible_results()` silently truncated that list
to its top 50 (`MAX_DROPDOWN_RESULTS`). With ~87 seed materials that
happened not to bite; once the database grew past 50 (see the inventory
import above), everything alphabetically past roughly "I" — Nepheline
Syenite, Silica, Whiting, Zinc Oxide, 45 others — silently disappeared
from the empty-query dropdown despite being right there in the
database. Typed searches were unaffected (a real query rarely matches
>50 materials), which is why this hid for as long as it did. Fixed by
raising the cap to 2000 — a true safety net rather than a UX limit,
since the popup already scrolls.

That gap also motivated a **Materials Database tab** (`materials_browser.py`,
third tab alongside Chemistry and Inventory & Shopping List) — a full,
searchable, unfiltered view of every material in the database (not
scoped to the current recipe or to inventory), with:

- **Add** — an "Add material…" button wired to the same
  `AddMaterialDialog` Phase 3 built, so new materials no longer have to
  be added inline via a recipe row's "not found" flow.
- **Edit** — an Edit button per row reuses that same dialog in a second
  mode (`existing_material=...`): every field pre-fills from the current
  record and saves via `update_material()` instead of `add_material()`.
  Two things behave deliberately differently in edit mode: (1) a
  material's `usage_count` (drives "most-used first" ordering) isn't
  shown in the form at all, but is explicitly carried forward on save so
  editing a material never resets its ranking back to zero; (2) new
  manual entries are always saved unverified per the original Phase 3
  spec, but editing shows the `verified` flag as a checkbox instead of
  silently forcing it off — fixing a typo in an already-verified seeded
  material shouldn't downgrade its status.
- **Delete** — checks for saved-recipe usage *before* attempting the
  delete (`recipe_items.material_id` is `ON DELETE RESTRICT` precisely
  so a recipe can't silently lose an ingredient) and names which
  recipes are in the way, rather than surfacing a raw foreign-key error.
  A material only referenced by inventory (`ON DELETE CASCADE` there)
  can be deleted freely; the confirmation prompt says so, since that
  inventory row goes with it.
- Edit/Delete sit immediately next to the Name column (not at the far
  right) specifically so they stay reachable without horizontal
  scrolling even when the panel is narrow — the purely informational
  columns (Category, Verified, Oxide analysis, Cost) are what scroll
  instead.

## Post-Phase-4: recipe editor search + layout fixes

Two more real issues turned up from actual use:

- **The material search field's typing was unreliable** — this took
  several rounds to actually resolve, worth recording honestly:
  1. The original crash fix (an infinite popup show/hide recursion,
     documented further up) started reacting to `line_edit`'s own
     `FocusOut` by hiding the just-shown popup, which broke typing
     entirely (only the first character ever landed).
  2. Switching that to `QApplication.focusChanged`-based hiding, plus a
     deferred `deselect()` via `QTimer.singleShot`, fixed the crash and
     passed every test written against it (including a paced-typing
     test with real 150ms pauses) -- but real-world use still lost text
     on any natural pause between keystrokes, just less often.
  3. Root cause: the hand-rolled `Qt::Popup` dropdown's window-
     activation handshake with `line_edit` on real Windows was
     fundamentally fighting Qt's own focus model in a way this
     project's headless sandbox couldn't reproduce to verify fixes
     against -- confirmed directly, since the same `QTest` paced-typing
     script passed identically whether or not step 2's fix was even
     applied.

  Rather than keep patching a hand-rolled mechanism this sandbox can't
  validate against real timing, `material_search_field.py` was rewritten
  on top of **`QCompleter`** -- Qt's own purpose-built, cross-platform-
  tested widget for exactly this interaction, used throughout Qt itself.
  It doesn't have this problem because its popup/focus handling isn't
  something this project has to get right from scratch. This also
  directly delivered what was asked for along the way: `setFilterMode(Qt.MatchFlag.MatchContains)`
  means typing "oxide" finds every material with "oxide" anywhere in its
  name or an alias (previously prefix-only via the hand-rolled version's
  own substring logic, which was correct but moot given the typing bug).
  The one design change: since `QCompleter` matches against a single
  flat string list, the completer's model now contains each material's
  name **and every alias** as independently matchable/pickable entries
  (e.g. both "Custer Feldspar" and "Custer Spar" appear); picking either
  one still normalizes the field to the canonical name, unchanged from
  before. Usage-based "most-used first" ordering is preserved by feeding
  the model in that order and setting `setModelSorting(UnsortedModel)`
  so the completer doesn't re-sort it. `ui/search_logic.py`'s
  `visible_results()`/`MAX_DROPDOWN_RESULTS` (the capped-dropdown helper
  the hand-rolled popup needed) were removed as dead code — `filter_materials()`
  and `find_exact_match()` are still used and still fully tested.

  Verified end-to-end against the real running app: the exact reported
  paced-typing scenario (real 150ms pauses, character by character) now
  keeps every character and never loses a selection; typing "oxide"
  returns every material containing it; searching by an alias resolves
  to the right material and normalizes the field to its canonical name;
  and usage-based ordering still holds (a just-selected material moved
  to the front of the empty-field "browse everything" list). All 827
  automated checks pass (52 of them in the Phase 3 suite).

  One follow-up after the `QCompleter` switch: its default popup
  placement sat close enough above `line_edit` to overlap the text being
  typed. Two things made this fiddlier than expected -- worth recording
  since it's a good example of why direct verification beat guessing
  here. First attempt was passing a shifted anchor `QRect` to
  `complete()`; direct testing showed QCompleter accepts that
  positioning initially but then repositions/resizes the popup again,
  asynchronously, to fit its actual row count -- so the one-time anchor
  call didn't stick. Fixed by installing an event filter on
  `completer.popup()` itself that reacts to its own `Move`/`Resize`
  events and corrects the position back to a fixed gap below
  `line_edit`'s real bottom edge every time (guarded against infinite
  recursion: it only calls `.move()` when the position is actually
  wrong, so the follow-up correction it triggers is a no-op). Verified
  directly against the real embedded app (not just a standalone widget,
  which showed a same-looking but actually-different position-tracking
  quirk that turned out to be a red herring in an early verification
  pass): a consistent 4px gap in the focus/browse-all case, while
  typing, and across multiple rows.
- **A recipe with several material rows could run out of visible room**,
  with nothing to scroll to reach the rest or the Save button. Three
  changes together: the recipe name/target cone/amount unit/notes form
  spacing was tightened (`recipe_editor.py`); the material-rows table
  got a `setMinimumHeight(180)` floor so it can't get squeezed down to
  an unusably small sliver; and the whole recipe editor pane is now
  wrapped in a `QScrollArea` in `main_window.py` (the same pattern
  `chem_scroll`/`inventory_scroll` already used) as a safety net for
  when even that floor doesn't fit. In practice the material table's own
  internal scrollbar ends up doing most of the work — confirmed with 22
  rows in a shrunk window, every row stays reachable via the table's own
  scrollbar.

## Post-Phase-4: two-section recipe editor (base + colorants)

The recipe editor's single material table is now two: a larger **Glaze
Materials** table (expected to total ~100%) and a smaller **Colorants**
table below it for colorants/stains/opacifiers, added on top of the base
-- conventional ceramics practice specifies these as "+X%" additions
rather than folding them into the base recipe's own 100%. The colorants
section's own total label is deliberately the *combined* total (base +
colorants), so it reads e.g. "Colorants: 3.0% — Recipe total (with
base): 103.0%" rather than just "3.0%" on its own, per what was asked
for.

- **Persistence**: `recipe_items` gained an `is_addition` column
  (`core/database.py`) -- 1 = colorant/addition, 0 = base material.
  Existing databases (yours included) are migrated automatically and
  losslessly the next time the app opens one (`_migrate_schema()` in
  `core/database.py`, idempotent -- checks for the column before adding
  it, does nothing on a database that already has it). Verified directly
  against a copy of the real database: materials, inventory, and the
  migration itself all came through intact.
- **Which table a row lives in *is* the record of its section** -- there
  was no separate "is this a colorant" flag to manage on top of that;
  `RowState.is_addition` (`recipe_editor_logic.py`) is set once, when
  building the combined row list from each table, not stored per-row in
  the UI itself.
- **Chemistry and inventory are unaffected by the split**: both already
  operate on the full combined row list regardless of section
  (`build_umf_items()`, the inventory cross-reference), and colorants
  genuinely do contribute real oxides to a glaze's chemistry (e.g.
  cobalt oxide contributes CoO) -- excluding them from UMF would have
  been wrong. Verified directly: a saved recipe with Cobalt Oxide and
  Red Iron Oxide colorants shows CoO and Fe2O3 in the chemistry panel's
  UMF table under "Minor/colorant" alongside the base materials' oxides.
- Verified end-to-end against the real running app: building a 100%
  base + colorants recipe, saving it, and reloading it splits rows back
  into the correct table based on `is_addition`; both total labels
  compute correctly (100.0% base, colorants + combined total in the
  second section); and all 827 automated checks still pass (52 in the
  Phase 3 suite and 64 in Phase 1, covering the new split-total
  functions and the `is_addition` round-trip through
  `rows_to_db_items`/`add_recipe_item`/`save_recipe`).

## Phase 5 — Recipe Log / History (final phase)

- **Test-firing metadata** (`firing_test_dialog.py`): date fired, cone
  actually reached, kiln atmosphere (free-text combo with Oxidation/
  Reduction/Neutral/Wood/Salt-Soda presets), surface result (free-text
  combo with Glossy/Satin/Matte presets), defect checkboxes (Crazing/
  Crawling/Pinholing/Running, plus a free-text "Other"), notes, and
  optional photo attachments. This isn't fields on the recipe itself --
  a recipe can be fired and evaluated more than once (different kiln,
  different load, a reformulation attempt), so **firing_tests** is a
  proper one-to-many table (`core/database.py`, `core/models.py`'s
  `FiringTest` + `add_firing_test`/`list_firing_tests`/
  `update_firing_test`/`delete_firing_test`). Existing databases pick up
  the new table automatically (`_migrate_schema()` now re-runs the full
  schema script, which is safe since every statement is `IF NOT
  EXISTS` -- verified against a copy of the real database).
- **Photos are file-path references, never BLOBs**, per the brief. Where
  they live was an explicit choice: each recipe gets its own on-disk
  folder (`core/recipe_files.py`, e.g. `data/recipe_files/<recipe_id>/`),
  so a photo attached to any of that recipe's firing tests lands in one
  place, and deleting the recipe deletes that whole folder in one step
  -- no separate photo-cleanup bookkeeping needed. Filenames are
  de-duplicated (not overwritten) if the same name is attached twice.
  Stored paths are relative to the database's own directory (portable if
  the data folder is moved) and resolved via `PRAGMA database_list`, not
  a hardcoded path, specifically so tests running against a throwaway
  database never touch real files.
- **Firing History tab** (`firing_history_panel.py`): every test-firing
  logged for whichever recipe is currently loaded, with add/edit/delete.
  A recipe has to be saved (have a real id) before it can have firing
  tests attached -- shown as a plain-language placeholder rather than a
  disabled-with-no-explanation button.
- **Recipe Log tab** (`recipe_log_screen.py` + `recipe_log_logic.py`,
  the latter pure/no-Qt and fully unit-tested): every saved recipe,
  searchable by name and filterable by cone, material used, result
  tag, physical test type, and physical test result. "Filterable by cone"
  matches a recipe's target cone *or* any cone
  it was actually fired at (they can differ); "result tags" covers both
  surface results and defect tags across a recipe's firing history.
  Opening a row (double-click or the Open button) loads that recipe into
  the main editor through the exact same path as clicking it in the
  sidebar (`main_window.open_recipe_by_id()`), so the Chemistry,
  Inventory & Shopping List, and Firing History tabs all immediately
  reflect it too -- "see everything together" per the brief. This tab
  supplements rather than replaces the plain sidebar list.
- **A real, pre-existing bug found and fixed along the way**: on
  startup, Qt's `QListWidget` was silently auto-selecting and loading
  the first recipe in the sidebar, but only once the window was actually
  shown -- deferred past the code that was trying to prevent exactly
  that. Invisible through Phase 4 because every earlier verification ran
  against an empty database with nothing to auto-select. Since the
  recipe list is already ordered most-recently-created-first, "whichever
  recipe was first" was actually always the most recent one -- rather
  than fight Qt's timing to force a blank start, `main_window.py` now
  does this on purpose: the app reopens to whatever recipe you were last
  working on, deterministically, confirmed by checking `current_recipe_id`
  immediately after construction rather than after a show()/event-loop
  pass. If you'd prefer it to always start blank instead, easy to flip.
- Verified end-to-end against the real running app, not just reviewed:
  saved a recipe, added two firing tests (including a photo attachment)
  through the real dialog, confirmed the history shows most-recent-first,
  confirmed Recipe Log's cone/material/result-tag filters and search all
  narrow correctly and its "last fired" columns match the latest firing
  test, confirmed opening a recipe from the log loads it into the editor,
  and confirmed deleting a recipe removes its firing tests (via `ON
  DELETE CASCADE`) and its entire photo folder. All 880 automated checks
  pass (22 in `verify_phase5_logic.py`; `verify_phase1.py` covers the
  firing-test/recipe-log/recipe-files layer on top of that).

### Post-Phase-5: photo gallery across a recipe's whole firing history

Multiple photos per firing test already worked (`photo_paths` was
always a list), but viewing them didn't: "View" opened one photo at a
time in the OS's external image viewer, scoped to whichever single
firing test's edit dialog happened to be open, with no way to see every
photo a glaze has accumulated across all its firings in one place.
Added `ui/photo_gallery.py` -- an in-app viewer, embedded in the Firing
History tab below the firing-tests table, that aggregates every photo
across *all* of the current recipe's firing tests (most-recent-firing-
first, matching the table above it) with Previous/Next navigation and a
caption naming which firing each photo is from. Stays in sync with
add/edit/delete automatically (it refreshes from `FiringHistoryPanel`'s
own `refresh()`, which already runs after every one of those). The
per-firing "View" button in the edit dialog is unchanged -- still useful
for a quick look at one photo without leaving that dialog.

Verified against the real running app with actual decodable images (not
placeholder bytes): three real JPEGs/PNGs across two firing tests
aggregate correctly, Previous/Next both wrap around at the ends, the
caption and image update together, and deleting a firing test correctly
drops just its photos from the gallery's count.

### Post-Phase-5: Chemistry tab restructure + Stull/durability charts

The Chemistry tab used to put the UMF table, the Si:Al/COE/cone summary,
and the full warnings text all on one page, with the summary and
warnings competing with the UMF table -- the most information-dense
part -- for vertical space. Pulled the summary and warnings out into a
second, nested row of tabs (`ChemistryPanel.detail_tabs`: "Summary" and
"Warnings") that sits above the UMF table, which now gets `stretch=1`
and visibly more room.

The Summary tab also stopped being text-only: it now plots the Stull
chart and durability triangle as actual charts, not just their
coordinate/percentage captions (which stay, underneath each chart, from
the existing `chemistry_formatting.format_stull_summary()` /
`format_triangle_summary()`). This was one of the two stretch goals
flagged as skipped back in Phase 3 -- no new dependency was pulled in for
it; both are hand-painted with `QPainter`:

- `ui/stull_chart_widget.py` plots the recipe's SiO2/Al2O3 UMF position
  against light reference rectangles for every published per-cone
  window (`core.chemistry.reference_data.CONE_UMF_RANGES`), so it's
  visible *why* a point lands in a given maturity region, not just that
  it does. The plotted point is colored by `stull.StullPosition.region`.
- `ui/durability_triangle_widget.py` plots the recipe's Flux/Alumina/
  Silica ternary position on an equilateral triangle, with dashed
  reference lines at `durability_triangle.py`'s own moderate/high-risk
  flux and silica thresholds, colored by `TrianglePosition.risk_zone`
  (green/orange/red).
- `ui/durability_triangle_geometry.py` holds the (Qt-free) barycentric-
  to-Cartesian math for the ternary plot, verified independently in
  `tests/verify_chart_geometry.py` (16 checks: triangle corners, edges,
  centroid, normalization invariance, the degenerate 0/0/0 case, and
  colinearity of sample points against their own threshold lines) since
  that kind of math is easy to get subtly backwards and is not something
  a screenshot alone would catch.

Both chart widgets show a plain "No data" state when there's nothing to
plot (no recipe, or UMF undefined), matching the existing empty-state
handling elsewhere in the panel.

Verified against the real running app, not just reviewed: built two
real recipes (a balanced cone 6-ish base and a deliberately high-flux
one), confirmed the nested Summary/Warnings tabs render and the UMF
table has visibly more room, confirmed both charts plot a real point
with the right region/risk color for each recipe (including the
durability triangle's point and caption switching from green/"Low risk"
to orange/"Moderate risk" between the two), and confirmed the Warnings
tab still surfaces every caveat. All 880 automated checks pass (16
in `tests/verify_chart_geometry.py`; no existing test or other module
depended on the `ChemistryPanel` attributes this restructure removed).

### Post-Phase-5: Stull chart colored regions + Highest Gloss line

The first version of the Stull chart plotted only a single point against
faint per-cone reference rectangles. Repainted it as a fully colored
region map instead, plus a named "Highest Gloss" reference line, per
request. Two things worth knowing about how this was built:

- **The colored background is a literal rasterization of the same
  classifier a plotted point is scored against**
  (`core.chemistry.stull.classify_stull_region()`, factored out of
  `stull_chart_position()` so both share one implementation). The
  widget (`ui/stull_chart_widget.py`) evaluates that function on a grid
  spanning the plot and fills each cell with its region's color, so the
  chart can never visually disagree with what the app tells you about
  an actual recipe -- there's no second, hand-drawn approximation of
  the boundaries to drift out of sync.
- **Two new named regions were added** beyond the original
  underfired/devitrification/matte/satin/glossy/outside-mapped set:
  "unfused" (SiO2 *and* Al2O3 UMF both beyond the highest published
  cone-11 window at once -- too refractory to melt regardless of
  firing) and "crazed" (promoted from an existing low-Al2O3 warning
  into its own filled zone -- thin, weak glass network outside the
  devitrification corner). "Highest Gloss" is drawn as a dashed line at
  the Si:Al ratio where this model's mature band reaches its glossiest
  tier (`stull.highest_gloss_ratio()`), the same threshold already used
  for the glossy/satin split, just exposed as a line instead of only a
  cutoff. A compact color-swatch legend sits under the chart
  (`ChemistryPanel.stull_legend`) naming all eight regions.
- **A real classification bug found and fixed before shipping this**:
  the first "unfused" definition triggered on SiO2 *or* Al2O3 alone
  exceeding the cone-11 window. Al2O3 alone running high is completely
  normal for matte glazes (mattes are typically higher-Al2O3 than
  glossy glazes at the same cone) -- so this OR-based rule
  misclassified a real, well-known "Magnesia Matte" reference recipe
  (already used elsewhere in this test suite) as "too refractory to
  ever melt," which is simply false. Changed to require SiO2 *and*
  Al2O3 both excessive at once, confirmed against that exact recipe's
  real computed UMF, and locked in as a permanent regression test
  (`tests/verify_stull_regions.py`) so it can't silently come back.
  Separately, that same investigation surfaced a pre-existing property
  of `reference_data.py`'s published per-cone windows (unrelated to
  this change, not touched here): no point inside any of them produces
  a Si:Al ratio low enough to actually reach the "matte" classification
  -- the windows apparently model glossier "quality glaze" targets more
  tightly than true mattes. `mature_matte` stays a defined, colored,
  legend-listed region for correctness, but is rare-to-unreachable with
  today's window data; a real matte recipe still gets an honest (if
  less specific) `outside_mapped_range` rather than a wrong label.

New: `tests/verify_stull_regions.py` (20 checks -- one representative
point per region, the matte-recipe regression case above, priority-
order/mutual-exclusivity checks, and confirmation the new thresholds
are derived from `CONE_UMF_RANGES`/`SURFACE_THRESHOLDS_BY_FIRE_RANGE`
rather than separately invented). Verified against the real running
app: built a cone 6 clear (lands in the glossy/blue zone, right where
expected relative to the Highest Gloss line) and a battery of synthetic
positions covering every reachable region, confirmed the legend renders
and matches the fill colors, and confirmed the "No data" state stays
legible over the colored background. All 880 automated checks pass.

### Post-Phase-5: Boron Chart tab (Katz / Ceramic Materials Workshop)

Added a third nested tab, "Boron Chart," between Summary and Warnings,
plotting a rule of thumb popularized by Matthew Katz (Ceramic Materials
Workshop): roughly 0.1 UMF B2O3 should be added for every 50°C drop in
firing temperature below a natural cone-10 melt (~1300°C), since
lower-fire glazes need proportionally more of a strong, low-temperature
flux like boron to reach a full glass melt. New `core/chemistry/
boron_chart.py` implements it as a straight line
(`target_b2o3_umf = max(0, (1300 - temp_c) / 500)`) that passes almost
exactly through the three checkpoints given (cone 10 → ~0.0, cone 6 →
~0.15, cone 04 → ~0.45-0.50); `ui/boron_chart_widget.py` plots it
against the current recipe's actual B2O3 UMF at its own estimated
firing temperature (reusing `recommend_cone()`'s existing
`closest_cone` estimate -- the same one the Summary tab's "Cone
(estimate)" row already shows, so the boron chart never disagrees with
it about which cone this recipe is aimed at).

Two things worth flagging about how this was scoped:

- **Single-source estimate, said so everywhere.** Unlike most of this
  engine's reference numbers (cross-checked against multiple
  tabulations -- see `reference_data.py`'s sourcing notes), this rule
  of thumb comes from one source relayed by the user, at only three
  checkpoints. It's labeled that way in the tab's own intro text, in
  the caption, and in a warning appended every time a target is
  computed -- never presented as equivalent-confidence to the rest of
  the chemistry engine's output.
- **Firing temperatures for cones other than 04/6/10 are not
  separately sourced.** They're linearly interpolated between exactly
  those three checkpoints, positioned by this engine's own cone
  ordering, and extrapolated past cone 10 (or before cone 04) using the
  nearest segment's slope -- clearly marked with a dashed line segment
  (vs. solid across the sourced cone 04-10 span) and an "extrapolated"
  warning/caption tag when a recipe's estimate lands out there.

**A real display bug found during verification**: a heavily-fluxed test
recipe (50% Gerstley Borate) came out to 0.85 UMF B2O3 -- comfortably
past the chart's default 0.6 UMF ceiling -- and its point silently drew
off the top of the canvas, invisible. Fixed by having
`boron_chart_position()` stretch `plot_bounds.y_max` to comfortably fit
the actual point whenever it exceeds the default range, confirmed with
a dedicated regression test (`plot_bounds y_max stretches to fit an
actual B2O3 UMF past the default 0.6 ceiling`) so a real ceramicist's
own recipe can't quietly repeat it.

New: `tests/verify_boron_chart.py` (27 checks -- the three checkpoints
against the formula, interpolation/extrapolation correctness and
monotonicity along the cone order, on/under/over-target warning
thresholds, the no-cone-estimate edge case, the plot-bounds-stretch
regression above, and confirmation the source-attribution caveat is
always present). Verified against the real running app: a cone 6 clear
plots on-target and green, the Gerstley-heavy recipe plots correctly
now that the bounds fix is in (dashed extrapolated line segment visible
at the low-temperature end, purple over-target point), and the Warnings
tab correctly mixes the boron caveats in with everything else. All 261
automated checks pass.

### Post-Phase-5: Boron Chart restyled after the CMW reference image

The user supplied the actual "UMF Boron Addition" reference image from
Ceramic Materials Workshop and asked for the chart to match it. Redid
`ui/boron_chart_widget.py` to match its layout: UMF Boron on the X
axis (0.0-0.5, auto-stretching for heavily-fluxed recipes past that),
firing temperature on the Y axis increasing upward, and cone 04/6/10
drawn as bold reference lines with a triangle ("▲") glyph -- the same
three cones this rule of thumb is actually checkpointed at (new
`core.chemistry.boron_chart.checkpoint_temp_range()` /
`anchor_cone_temps()` helpers, so the widget never hardcodes those
numbers itself). `DEFAULT_PLOT_BOUNDS` and the auto-stretch logic moved
from the Y axis to the X axis to match (a Gerstley-heavy recipe's 0.85
UMF now stretches the X axis instead of the Y axis).

One thing intentionally NOT reproduced: CMW's original chart shades its
background by real empirical melt-quality assessment across a grid of
actual fired test tiles -- data this app has no access to. Copying
their exact gradient wasn't possible, so the background instead shades
by this app's own already-sourced number: how far a given (boron, temp)
point sits from the target line at that temperature, on the same blue
(under) → green (near target) → red (over) idea their chart uses. It
reads similarly at a glance but is explicitly labeled in the tab's own
intro text as an illustration of the same idea, not a reproduction of
CMW's data -- the target line itself remains the only sourced curve on
the chart.

Verified against the real running app with three scenarios: a cone 6
clear (plots in the red/over-target zone near the cone 10 line, matches
its actual chemistry), a Gerstley-Borate-heavy recipe (X axis stretches
to fit 0.85 UMF, plots correctly in the red zone), and a zero-boron
feldspathic recipe (plots green, right on the target line near the top
-- exactly the "doesn't need boron at high fire" case the rule of
thumb itself calls normal). All 880 automated checks still pass
(`tests/verify_boron_chart.py` updated for the axis swap, no logic
changes needed beyond that).

### Post-Phase-5: five studio-workflow features (batch weight, SG, clay bodies, comparison, line blends)

Asked "what am I missing that other people use to improve/diagnose a
glaze," suggested five concrete gaps against what dedicated glaze
software (Insight, HyperGlaze, Glazy) and common studio practice cover
that this app didn't have yet, and built all five on request:

**Batch weight scaling** (`ui/recipe_editor_logic.row_weight_grams`,
wired into `ui/recipe_editor.py`). A "Batch weight" field (any of g/kg/
lb/oz, via the existing `ui/unit_conversion.py`) plus a new read-only
"Weight (g)" column on both the base and colorant tables, converting
each row's percentage into actual grams to weigh out -- closing the gap
between "the recipe is on screen as percentages" and "I need to weigh
this out on a bench scale." Colorant percentages scale off the same
base-100 reference the recipe already uses (matching how they're
specified), not the combined total. Only meaningful in Percent mode --
disabled in Grams mode, where each row's amount already IS its weight.

**Specific gravity calculator** (`core/specific_gravity.py`, `ui/
specific_gravity_dialog.py`, opened via a new button next to the batch-
weight field). Two independent modes: "Measure SG" (weight ÷ volume of
a weighed slurry sample -- exact, no assumptions) and "Water for target
SG" (predicts water to add to a dry batch weight, which does require
assuming an average specific gravity for the dry materials -- a single
2.5 approximation across common glaze materials, clearly flagged as a
starting prediction to confirm with an actual weighed sample, not a
per-material computed value this app doesn't have the data for).

**Clay body COE tracking + crazing/shivering check**
(`core.chemistry.compatibility`, new `clay_bodies` table + CRUD, `ui/
clay_body_dialog.py` + `ui/clay_bodies_screen.py` as a new "Clay
Bodies" tab, a "Compare to clay body" picker added to the Chemistry
tab's Summary). Unlike the Stull/boron-chart rules of thumb, the
underlying physics here (glaze COE higher than the body -> tension ->
crazing; lower -> compression -> shivering) is standard, non-
controversial ceramics knowledge -- flagged as low/moderate/high risk
by how far apart the two COE numbers are, both directions with their
own explanatory warning text, still caveated that this compares two
single numbers (the glaze's own COE is itself an estimate) and isn't a
substitute for a real fired test.

**Side-by-side recipe comparison** (`ui/recipe_comparison_logic.py`,
new "Compare Recipes" tab). The tab lists every saved recipe with an
empty tick box. Tick two or three and see Si:Al/COE/cone/Stull region/
durability risk/boron-vs-target side by side, one column per recipe,
plus each recipe's Stull chart and durability triangle. A fourth tick
is refused and the hint says to untick one first; the charts sit in
their own scroll rows because three are wider than the tab. Deliberately
computes every snapshot through the exact
same `core.chemistry` functions and `ui.chemistry_formatting` format_*
functions the Chemistry tab itself uses, rather than a second
implementation of the same math that could quietly drift out of sync.

**Line blends** (`core/blends.py`, new "Line Blend…" button next to
the recipe sidebar). Pick two saved recipes and a step count, preview
the generated series' chemistry, then save all of them as new recipes
in one click -- the standard glaze-testing technique of firing a ratio
series between two recipes to find a sweet spot. A material present in
both parent recipes blends as a weighted sum; a material unique to one
parent scales down proportionally rather than disappearing outright
below 100%; base and colorant rows blend independently of each other.
Lineage is recorded as plain text in each generated recipe's notes
(e.g. `Line blend: 75% "Cone 6 Clear" + 25% "Gerstley Heavy".`) rather
than a new schema column, since this app has no other recipe-lineage
concept to fit into yet. Only Percent-unit recipes can be blended --
blocked with a clear message otherwise, since a ratio blend isn't a
coherent operation on a fixed-batch-weight (Grams) recipe.

New: `tests/verify_specific_gravity.py` (20 checks, including an exact
algebraic round-trip: the predicted water amount, mixed back in,
reproduces the target SG to floating-point precision),
`tests/verify_compatibility.py` (22 checks -- crazing/shivering
direction and threshold correctness), `tests/verify_recipe_comparison.py`
(18 checks) with `tests/verify_recipe_comparison_ui.py` (96 checks) for
the tick list, the two- and three-recipe tables, the clay body comparison
(cone range, COE and notes side by side) and the refused fourth tick, `tests/verify_blends.py` (22 checks, including a collision
case where the same material is a base ingredient in one parent recipe
and a colorant in the other, confirmed to merge into one row rather
than violate the one-row-per-material database constraint), plus new
`row_weight_grams` checks in `verify_phase3_logic.py` and new
`ClayBody` CRUD checks in `verify_phase1.py`. Verified against the real
running app for all five: batch weight/weight-column math, both SG
calculator modes, clay body compatibility flagging correctly across a
well-matched and a badly-mismatched body, a full side-by-side
comparison between two chemically-distinct recipes with both charts
rendering, and a complete 5-step line blend generated, previewed, saved,
and spot-checked item-by-item against hand-calculated expected amounts.
All 880 automated checks pass.

### Post-Phase-5: batch-size fix — Inventory tab vs. the recipe editor

The recipe editor's "Weight (g)" column and the Inventory & Shopping
List tab's "Needed" column both answer "how many grams of this material
does a <batch size> batch need?", but they disagreed whenever a recipe
had colorant additions: 100% base + 3% cobalt at a 1000 g batch showed
**1000 g** of a pure base ingredient in the editor's weight column and
**970.9 g** in the Inventory tab. Cause: `ui/inventory_logic.
compute_batch_needs` normalized percentages against the recipe's
*combined* base+colorant total, so every colorant diluted every base
row -- contradicting the convention recorded above (and implemented by
`row_weight_grams`), that colorants scale off the same base-100
reference the recipe already uses. Fixed by scaling against the
**base-only** total, with a base-100 fallback for an all-colorants
recipe instead of dividing by zero.

Exact agreement between the two panels is now guaranteed for any recipe
whose base sums to 100 -- i.e. every validated recipe. An unbalanced
base (97%, say) still reads differently in the two places, by design:
the Inventory tab maps the base's own percentages onto the requested
batch weight (base rows total exactly the batch size, colorants scaling
by that same factor so the recipe's proportions are preserved exactly),
while the editor's column scales each percent row against a fixed 100.

New `tests/verify_batch_scaling.py` (52 checks) asserts the agreement
across several batch sizes (including a 10 lb one), a no-colorant
recipe, a decimals-rounded base, an all-colorants recipe, and
grams-basis recipes, and pins the unbalanced-base behavior so it can't
change silently. It exists because each side was already individually
well covered (`verify_phase3_logic.py`, `verify_phase4_logic.py`) --
which is exactly how the disagreement survived both.

### Post-Phase-5: unsaved-changes guard, database write guards, test isolation

Three data-safety gaps closed together. None of them changes how the app
looks when everything is going right:

- **Unsaved edits are no longer discarded silently.** Clicking another
  recipe, pressing "New recipe", or closing the window with edits in the
  editor used to throw them away with no warning at all -- the write paths
  had been made atomic, but this loss happened without any write.
  `RecipeEditor.is_modified()` compares the editor against a snapshot taken
  at load/save (so typing something and undoing it reads as unmodified, and
  focusing a row is not an edit), and `MainWindow` asks Save / Don't save /
  Cancel before replacing the editor. Choosing Save only counts if the save
  actually went through: a validation refusal aborts the switch instead of
  dropping the edits the user just chose to keep. Cancel also puts the
  sidebar selection back, so the clicked row never looks open while the
  previous recipe is still on screen.
- **The database refuses impossible numbers itself.** `recipe_items.amount`
  must be greater than 0 and `inventory.quantity` must not be negative.
  These are `BEFORE INSERT`/`BEFORE UPDATE` triggers rather than `CHECK`
  constraints because SQLite can't add a CHECK to a table that already
  exists without rebuilding it; triggers install identically on old and new
  databases and leave already-stored rows untouched. The editor has always
  rejected those values, so this is a backstop for anything that bypasses
  the UI (an importer, a script) rather than a change to normal saving.
- **Three suites stopped opening the live database.** `verify_phase2.py`,
  `verify_phase3_logic.py` and `verify_recipe_comparison.py` called
  `get_connection()` with no path, which resolves to the app's real
  `data/glaze_analyzer.db`: opening it runs the schema/migration script
  against the user's own file, and the assertions depended on whatever
  materials that file happened to contain. They now call `seeded_conn()`
  from a shared `tests/support.py`, which builds a throwaway seeded
  database and removes it on exit; running the whole suite leaves the live
  file untouched, checked by comparing its mtime before and after.

New checks: 8 in `verify_phase1.py` (zero and negative amounts refused on
insert and on update, the stored value surviving a refused update, negative
inventory refused, zero inventory allowed, and the guards re-installed when
an existing database is reopened) and 16 in `verify_ui_write_handlers.py`
(a loaded recipe counts as unmodified, editing marks it modified, Cancel
keeps the recipe and the text, Don't save loads the clicked one, an
untouched recipe prompts nothing, Save writes and then switches, a refused
save aborts the switch, and New and close honour all three answers). All
602 automated checks pass.

### Post-Phase-5: database backups, restore, and a startup integrity check

The studio's records live in one file (`data/glaze_analyzer.db`) that the app
rewrites in place, in a folder that isn't a git repository -- so a bad edit, a
corrupted file or an accidental delete had no undo beyond one hand-made copy.

- **File → Back up database now** (Ctrl+B) writes a consistent snapshot into
  `data/backups/` as `glaze_analyzer-YYYYMMDD-HHMMSS.db`, keeps the newest
  five and deletes older ones. Copies go through sqlite3's online backup API
  rather than a file copy, so they stay consistent while the app is running;
  each is written to a `.part` file and renamed only once complete, so a crash
  mid-copy can't leave a truncated file that later looks like a real backup.
- **File → Restore from backup…** picks a copy, asks to confirm, and replaces
  the database's contents. It saves what is currently there first, so a wrong
  restore is itself undoable (the status message names that safety copy). The
  chosen file is validated -- integrity check plus the app's own tables --
  *before* anything is written, so picking a random `.db` is refused with a
  clear message instead of wiping the library. The copy being restored is also
  protected from pruning during that restore: restoring an old backup while
  newer ones exist would otherwise delete it before use, and opening a missing
  path creates an empty database, which would then be restored over the real
  one.
- **Startup integrity check**: `PRAGMA integrity_check` runs when the window
  opens. A healthy file says nothing; a damaged one warns immediately, pointing
  at the restore action, instead of surfacing later as a failed save.

Restore replays the backup's pages INTO the live connection, so no widget has
to be rebuilt or re-wired: the materials cache refreshes, the sidebar and every
list reload, and the editor is cleared (it may have been showing a recipe that
no longer exists). New `tests/verify_backup_restore.py` (26 checks) covers copy
content, timestamped names including two copies in one second, rotation,
restoring over newer data, restoring an old copy without pruning deleting it,
the safety copy, and the refusal paths; the offscreen UI suite adds 9 checks
for the menu actions, including that a restore refreshes the clay-bodies list.
All 880 automated checks pass.

### Post-Phase-5: batch sizes, firing-test bodies, and subtracting a batch

Three gaps from the ranked next-steps list, all in the daily loop of "mix this
glaze, test it, top up the stock":

- **A recipe remembers its batch size and unit.** `recipes` gained
  `amount_unit`, `batch_weight` and `batch_weight_unit`, and the editor loads
  and saves them, so reopening a 2000 g batch no longer recomputes every
  weight, the inventory verdict and the cost against a default 1000 g. The
  Inventory tab follows the loaded recipe's batch size too
  (`InventoryPanel.adopt_batch_weight`), while staying editable for "what if I
  mix more". A batch-size edit marks the editor modified, so the
  unsaved-changes guard covers it.
- **A firing test records what it was tested on.** New `clay_body_id`
  (`ON DELETE SET NULL`, so deleting a body never deletes test history),
  `application` (dip/pour/spray/brush, free text), `coats` and
  `specific_gravity` columns -- all optional, all shown in one "Body / applied"
  column in the firing history. NULL means "not recorded" rather than a
  guessed default.
- **"Subtract this batch from inventory".** The needs table has a button that
  deducts each material's grams from on-hand stock: the math is a pure
  `deduction_plan()` in `ui/inventory_logic.py` (floors at zero, skips
  materials with no inventory record or an unconvertible unit, and names the
  ones it skipped), and the write goes through
  `core.models.set_inventory_quantities` in one transaction, so a refused
  write leaves every quantity untouched. It keeps each row's own unit and
  reorder threshold, announces the change so an open Inventory screen reloads,
  and reports failures through the shared failure dialog. It also re-reads the
  editor's rows right before planning, because the panel is normally fed on a
  debounce -- clicking straight after an edit would otherwise deduct the
  amounts from before it.

Existing databases upgrade in place: `_add_missing_columns` adds the columns
with defaults that keep every old row valid (percent / 1000 g for recipes; no
body and nothing recorded for firing tests), covered by a check that opens a
database built with the old schema. New checks: 14 in `verify_phase1.py`,
7 in `verify_phase4_logic.py` (`deduction_plan`), and 14 in
`verify_ui_write_handlers.py` (the batch size survives save and reload, the
firing dialog stores the body/application/coats/SG, and the subtract button
reduces stock, announces it and explains when there is nothing to subtract,
even when clicked inside the debounce window right after an edit).
All 880 automated checks pass.

### Post-Phase-5: export, advice, revisions, tags, receiving, and the rest

The eight-item pass over the "what next" list. The themes are getting the data
out of the app, keeping the history of it, and protecting it.

- **Printable bench sheet and CSV export** (`core/export.py`, File → Export
  recipe sheet…). One self-contained HTML document per recipe with inline print
  CSS -- cone, batch as entered plus total grams, every material's weigh-out,
  tags, notes and the firing history -- or the same rows as CSV. Percent
  recipes scale to the batch, grams recipes use the typed amounts, additions
  are marked, and every user-typed string is HTML-escaped.
- **Firing results become advice** (`core/chemistry/advice.py`). Selecting a
  firing test in the Firing History tab shows ranked suggestions: crazing with
  a glaze COE above the body's points at lowering expansion, shivering at
  raising it, pinholing at bisque/hold/thinner application, crawling at
  application and bisque; a missing clay body is the first thing to record.
  Contradictory defects flag a data-entry problem instead of inventing a fix,
  and every result says these are starting points to test, not guarantees.
- **Recipe revisions with diffs and restore** (`recipe_revisions`,
  `core/revisions.py`, File → Recipe history…). A save that actually changes
  the formulation appends a JSON snapshot inside the same transaction, so the
  history can never disagree with the recipe. The dialog lists versions
  newest-first, shows what changed in each (amounts, added/removed materials,
  unit, batch, tags, notes) and restores one. Restoring is a normal save, so it
  appears in the history and can itself be undone; deleting a recipe deletes
  its revisions (`ON DELETE CASCADE`).
- **Search, tags and duplicate** (`recipes.tags`, sidebar). The filter box
  matches names and tags as you type; tags are a free-text editor field,
  normalized to lower-case comma-separated labels; Duplicate copies the recipe
  and nothing else (no firing history or photos) under a collision-free
  "(copy)" name.
- **Reference-data sweep** (`core/chemistry/`). The COE colorant note the
  reference table promised is now emitted when an as-fired analysis contains at
  least 1.0 wt% of a zero-contribution oxide, and `ZrSiO4` is no longer treated
  as an unnamed minor oxide: it is split into its ZrO2/SiO2 mass fractions, so
  an analysis that quotes zircon as a compound gives the same UMF as the
  ZrO2+SiO2 form instead of silently dropping both.
- **Stock receiving** (Inventory → Receive stock…, `receive_plan`). Adds a
  delivery to on-hand stock, converting into the row's own unit and keeping its
  reorder threshold; an unrecognized unit is refused rather than guessed. A
  startup status line also names how many materials are at or below their
  reorder threshold.
- **Backups off the machine** (File → Copy latest backup to…, plus a stale
  reminder). Writes a consistent copy wherever you point it (USB stick, synced
  folder) with the same `.part`-then-rename safety as the rotating backups; the
  status bar says when the newest backup is missing or older than seven days.
- **Version control and one test command** (`.gitignore`, `run_all_tests.py`).
  The project is a local git repository with `data/` (database, backups, photo
  folders) ignored, dependencies pinned to the versions in use, and a runner
  that executes every suite, totals the checks and warns if the live database's
  mtime changed during the run.

New suites: `verify_export.py` (29 checks), `verify_firing_advice.py` (36),
`verify_reference_data.py` (17) and `verify_revisions.py` (38). Existing suites
grew: 2 in `verify_phase1.py` (tags round-trip and the tags migration), 7 in
`verify_phase4_logic.py` (`receive_plan`), 8 in `verify_backup_restore.py`
(exported copies, backup age, the staleness note) and 18 in
`verify_ui_write_handlers.py` (tags and the sidebar filter, duplicate, both
export formats, the history dialog's diff and restore, the off-machine copy,
receiving stock, and the firing advice). All 880 automated checks pass across
24 suites.

### Post-Phase-5: paste-in recipe import

Entering a recipe copied from a book, a workshop handout or glazy.org used to
mean retyping it one row at a time. **File → Import recipe from text…**
(Ctrl+I) opens a paste box: `core.recipe_import` reads the text into rows
(name + amount, or `25 Silica`, weights in g/kg/lb/oz, and a leading `+` or a
"Colorants" heading for additions), `ui.search_logic.best_match` guesses the
material for each name ("Custer" → Custer Feldspar), and the dialog previews
every row with an editable material field, amount and Base/Colorant/Skip
choice. Nothing is written until the recipe is saved: the import fills a
**new** recipe, takes the name and cone it found in the paste ("Cone 6
Clear", "Cone 6 reduction"), and leaves the open recipe untouched beyond the
usual unsaved-changes prompt. Unmatched rows are flagged rather than guessed,
and can be created inline with the same "Add new material…" flow the editor
uses.

The parser is pure (`core/recipe_import.py`), so it is covered headlessly by
`tests/verify_recipe_import.py` (53 checks). The dialog itself was exercised
offscreen (paste → preview → editor rows), not visually inspected.

### Post-Phase-5: the eighteen-item follow-up pass

Eighteen gaps from the ranked next-steps list, built in three groups: the
firing loop, the materials data, and the studio workflow.

**The firing loop.** A firing test can now record **which saved revision was
actually fired** (`recipe_revision_id`, pointing at `recipe_revisions`), so
the Firing History tab can show *what changed since this firing* -- a diff of
that revision against the newest one, by material name. An unlinked firing
offers a "link to current version" action instead of pretending. Firing tests
also carry a **kiln schedule** (ramp/hold steps in a small editor), **linear
shrinkage %** and **water absorption %** (blank = not measured, 0 = measured
zero; never conflated), and the photo gallery can mark one photo as the
recipe's **hero** (`recipes.hero_photo`), shown as a thumbnail in the sidebar.
A new **Kiln Log** tab lists every firing across every recipe, newest first,
with text and cone filters and the same notes/schedule detail -- the answer to
"what was in that load?" without opening recipes one at a time.

**The materials data, which everything else trusts.** `core/materials_audit.py`
reports materials used in saved recipes whose analysis is missing, marked
unverified, or whose oxides + LOI miss 100 by more than a tolerance; the new
**Materials Audit** tab lists them with the recipes that depend on them and
jumps straight into the editor. **Fill analyses…** fills those flagged
materials from exact name or alias matches in the library or the bundled
reference list, through the same lookup code (`core/material_lookup.py`). It
shows a preview first (current analysis beside the proposed one), skips
flagged materials as sources, works offline, and records one undo point. The add-material form gained **raw-material
entry**: pick a compound (whiting, dolomite, borax, boric acid, zircon, talc,
wollastonite and ten more), enter a percentage, and `core/chemistry/
compound_oxides.py` converts it to oxides + LOI from molar masses -- the most
common way a hand-entered analysis goes wrong. Materials can also be **imported
from CSV, XLSX or XLS** with a column-mapping preview (`core/material_import.py`
reads all three with the standard library -- `.xls` through `core/xls_reader.py`
for Excel 97-2003 BIFF8 workbooks -- including the bundled
`Ceramic_materials.xlsx`), and **Tools -> Import the bundled material list...**
opens that bundled file in the same preview (optional; nothing is added until
Import is pressed, and the change can be undone). The bundled import maps its
Amount column to stock and fills stock where no stock is tracked; existing
stock is kept. A workbook with more than
one worksheet shows a Worksheet picker, and a sheet whose headers name no
Name column gets its first mostly-text column guessed as Name from the data.
Before Import is pressed, a preview line shows how many materials would be
created, updated and skipped for the current mapping and mode. Lines below it
list the names in each group, so the exact materials are visible before Import.
Rows that cannot be read are always flagged. For rows that will be created or
updated, each row shows its parsed oxide values, oxide count and total
(oxides plus LOI), rows with no oxide analysis are flagged, and analyses whose
oxides plus LOI miss 100% are flagged in the same list before anything is
written. When an update row keeps old values from the existing material, a
separate "Kept from existing" line shows which values are kept. With the
leave-out option off, a row with no analysis is still imported, and the bundled
list's Amount column still fills stock where no stock is tracked. Update mode
lists the old and new values for each updated material, plus the off-total and
no-analysis warnings and names, in its confirmation box. A large update set
caps both the values list and the warning list and says how many entries are
hidden.

The import preview has a default-off **Leave out rows with analysis warnings**
checkbox. When ticked, rows with no oxide analysis or an off-total analysis are
left out before Import. The preview counts them and lists them under **Will
leave out:** with their warnings. The summary reports **Left out N row(s) with
analysis warnings.** The option is hidden for the bundled material list, so
bundled stock-only rows are not affected. It is disabled after a successful
Import. Loading another file after a successful Import keeps the completed
summary so the undo point is not discarded, and re-enables the option. A
worksheet read failure puts the picker back on the sheet still shown.

After Import, the summary groups each unreadable spreadsheet row on one line
with all of its problems, and repeats the no-analysis and off-total warnings
for the materials it wrote. The preview also says when skipped rows were not
checked for analysis warnings. The summary scrolls inside a capped box when it
has many lines, and buttons under the warnings open the material editor for
each warned material. After a save, the summary warnings and buttons update.
Add mode also skips a name the library already answers to as an alias.
Materials are **merged** when the same material was entered twice: recipe rows
re-point, aliases combine, inventory is summed only when the units match, all
in one transaction (`core/material_merge.py`). The import suites also read
workbooks saved by Microsoft Excel (`tests/fixtures/materials_excel.xlsx` and
`recipes_excel.xlsx`), so the .xlsx reader is tested on Excel's own shared
strings and styles, plus Excel 97-2003 `.xls` fixtures (`materials_excel.xls`,
`recipes_excel.xls` and `materials_features.xls`). A material with no oxide
analysis triggers a visible warning on the recipe editor and the Chemistry
page, and the Chemistry warning list names it, so an incomplete result is not
mistaken
for a complete one. Each warning has a button for each unanalysed material
that opens the material editor for it. A second warning names any used material
whose oxides plus LOI do not add up to about 100%, so a typo in an analysis is
visible; the Chemistry Warnings tab repeats it. Saving the analysis clears the
warnings, and both pages refresh when the material library changes.

**Editing without fear.** The recipe editor now has **undo/redo** over its
whole state -- header fields, both tables, unit and batch weight -- as
debounced snapshots (`ui/editor_history.py`), exposed on an Edit menu that
reflects availability. It also **autosaves a draft** on a short debounce and
offers it back at the next start if the app closed without saving; drafts are
written atomically and deleted on load/save. This sits on top of the existing
unsaved-changes guard, which still covers navigation.

**Lineage and testing.** Line and triaxial blends now record their source as
`recipes.parent_recipe_id`, and a new **Variants** tab shows a recipe's whole
family with the same chemistry snapshot the Compare Recipes screen uses, plus
each member's latest firing. Setting a parent refuses a choice that would
create a cycle. Sidebar entries also mark recipes that have **never been
fired**.

**Studio workflow.** **Bench mode** (Tools) is a large-type weigh-out view:
one row per material, tap/Space to tick, running "3 of 7 weighed · 412 / 830 g"
progress. **Substitute a material…** previews a 1:1 swap's chemistry through
the real engine (COE, cone, Si:Al, Stull region, durability risk) before it
touches the recipe. The Inventory tab can **scale the batch to use up stock**
("I have 620 g of frit left") and names the *limiting* material for the
current batch. A **tag manager** renames, merges, deletes and bulk-applies
tags. **Ctrl+K** searches recipes, materials, firing notes, tags, physical
test records and clay bodies. Bench sheets can be written as **PDF** as well as HTML/CSV, the
shopping list exports as a printable page or text, and a **4x3 in bucket
label** prints the recipe name, cone, batch, date mixed and target SG. A
**cone/temperature** utility uses a documented Orton reference table (cones are
heat work, and the dialog says so).

**Underneath.** The database now carries a real `PRAGMA user_version` (2) and
the migrations are applied in numbered, idempotent steps; a database created
by any earlier version is upgraded in place with its rows unchanged. **Backups
now include the firing-test photos** -- a `.files` folder beside each `.db`,
pruned together, restored together, and copied by "copy latest backup to…" --
and the status bar names photo files that are referenced but missing. The app
also takes an automatic backup on exit when the newest one is missing or stale.

New suites (18): `verify_main_window_wiring` (the tabs/menus/signals above),
`verify_kiln_log`, `verify_firing_extras`, `verify_variants`,
`verify_editor_history`, `verify_bench_mode`, `verify_substitution`,
`verify_scale_to_stock`, `verify_materials_audit`, `verify_compound_oxides`,
`verify_material_import`, `verify_material_merge`, `verify_tag_manager`,
`verify_global_search`, `verify_print_export`, `verify_photo_backup`,
`verify_cone_temps` and `verify_schema_version`. **All 2587 automated checks
pass across 67 suites** (`python run_all_tests.py`). The dialogs were driven
offscreen in their suites; they were not visually inspected, and the
standalone build was not rebuilt in this pass (it is now, by the follow-up
work below).

### The follow-up pass: prediction, provenance and release discipline

Thirteen items from the ranked follow-up list, in three groups: making the
record trustworthy, making bulk work reversible, and making the studio tools
part of the data.

**The record can no longer change under you.** A revision now freezes the
material analyses it used and the chemistry they produced (`snapshot["chemistry"]`:
COE, Si:Al, Stull region/surface, durability zone), computed by
`core.chemistry.summary`. Correcting a supplier analysis no longer rewrites
what an old firing was predicted to do, and the save path upgrades a
pre-freeze revision in place instead of inventing an edit. Revisions from
before the change still read correctly and are labelled as recomputed from
the current library.

**A kiln load is now a thing.** `firings` holds one load with a shared
date/cone/atmosphere/kiln/schedule, and any number of firing tests point at
it (`firing_tests.firing_id`). Tests made before this stay standalone rather
than being guessed into groups -- two loads on the same day at the same cone
are real. The Kiln Log and Firing History show a Load column and filter, the
firing dialog can attach a test to a load or create one, and **Repeat last
firing** prefills a new test from the last one (load, cone, atmosphere, body,
application, coats, SG, schedule -- not the old revision link).

**Backups are verified, not hoped for.** Every copy now carries a manifest
(format version, schema version, database size and SHA-256, per-photo
SHA-256), exports include it, pruning deletes it, and restore refuses a copy
whose hashes do not match unless forced. *File → Verify backups…* runs
`PRAGMA integrity_check` plus the manifest, reports missing/unlisted photos,
and
can **restore into a scratch folder** you can open before committing;
old manifest-less backups still verify, labelled "unverified". Copies made
within the same second now keep their creation order (by modification time,
with a zero-padded counter in the name), so pruning cannot keep an older copy
and delete the newer one's manifest.

**Predictions are checked against outcomes.** `core/fit_record.py` joins each
firing's fired revision (frozen COE) and clay body (COE) with the defects the
firing recorded: `predicted_risk`, `outcome_matches`, per-recipe agreement
counts with an explicit small-sample caveat, and `body_warnings` /
`firing_warnings` for "this recipe on this body has crazed before" -- or, for
a firing saved without a body, a note that its fit cannot be checked. *Tools →
Prediction vs outcome…* shows the per-recipe history. A revision with no
frozen chemistry is recomputed only with an explicit "computed from current
analyses" label. The same check now runs inside the firing dialog, before the
row is written: saving a recipe on a body it has crazed or shivered on before
asks "Save this firing anyway?" with the earlier dates named and Cancel as the
default, while editing that firing does not warn about itself.

**Bulk work can be undone.** `undo_journal` takes a full copy of the user's
tables before an operation; *Edit → Undo bulk change…* lists the last five
and restores one. Restoring upserts by id rather than clearing the library, so
surviving recipes keep their revision history, and it drops the points newer
than the one restored (replaying those would undo work silently). Material
merge runs inside `run_bulk_operation`, and so does each press of Import in the
material import dialog; each press gets its own undo point named with the
imported file, a cancelled merge discards its point, and a press that writes
nothing records none. The wrapper rolls back automatically if the write raises.
The tag manager's add, remove, rename and delete use the same wrapper, so a
bulk tag mistake is undone from the same list instead of being restored from a
backup; a write that changes nothing (re-applying a tag that is already there)
discards its point rather than offering a no-op undo.

**Stock has a history.** `inventory_movements` is append-only (opening,
purchase, mixed, adjustment, correction) and `inventory.quantity` stays the
balance. The Inventory tab gains *Add stock…* (recording the price actually
paid, which becomes the cost the batch estimate uses) and *Stock history…*
(running balance per movement), and batch deductions record themselves as
`mixed` with the recipe name. Edits from the Inventory screen and Receive
stock are logged too. A balance its history cannot explain raises a visible
warning with a details view instead of being trusted; a pre-ledger database
gets one `opening` movement per existing balance.

**Finding recipes by chemistry.** `core/recipe_filter.py` filters on inclusive
cone window, COE range, required/excluded materials and durability zone,
reusing the same chemistry summary as the frozen revisions and stating why a
recipe was excluded or could not be evaluated. *Tools → Filter recipes by
chemistry…* (also reachable from Ctrl+K) opens the results and jumps to a
recipe.

**Preferences and the last session.** `AppSettings` (QSettings) owns window
geometry/state, last recipe and tab, default amount unit, backup retention and
staleness, and the draft autosave interval, with clamping on read and write.
The window restores geometry, tab and (optionally) the last recipe, and writes
the backup settings through to the backup and auto-backup calls.

**Photo and archive housekeeping.** *Tools → Photo cleanup…* finds
unreferenced files and byte-identical duplicates, reports sizes, and deletes
only orphans under `recipe_files/` (refusing anything outside it or a
symlink). *Tools → Library archive…* exports the whole library as one zip --
versioned JSON for every user table plus the referenced photos -- and imports
it with id de-duplication (materials by name, firings by date/cone/atmosphere/
kiln, recipes skipped if present, ids remapped inside frozen snapshots).

**A defect playbook.** `core/defect_guide.py` holds one entry per recorded
defect (Crazing, Crawling, Pinholing, Running): what it looks like, causes
ordered by how often they are the answer, one concrete check, the controls
that matter, and named sources. It is explicitly a checklist, not a
diagnosis; *Tools → Defect guide…* shows it and routes to the schedule,
chemistry or firing dialog.

**The packaged app is now testable.** `python main.py --smoke-test` starts
offscreen against a temp database, asserts schema version and the new tables,
builds the real window, saves a recipe, opens the Inventory, Chemistry and
Materials Database tabs, the Add Material, Preferences and stock history
dialogs, imports the bundled `Ceramic_materials.xlsx` through its Tools menu
action (checking the preview, the added material and the undo point), imports
a small `.xls` file through *Tools → Import materials from a file…* (checking
the preview, mapping, added material and undo point), saves a measured COE
entered as 50 ppm/°C through Add Test Record and a clay body COE entered as
50 ppm/°C through Add Clay Body (checking each conversion note and that the
converted value is 500 ×10⁻⁷/°C), and prints
`SMOKE OK schema=21 tabs=17 dialogs=3 recipe=ok views=3 bundled=ok xls=ok coe=ok body=ok`.
`build.ps1 -Smoke` builds and runs the frozen exe against that check, and
`tools/release_check.ps1` runs the whole suite first, refuses to build if any
suite is red, then builds and smoke-tests. The packaged build was run this
way (the previous `dist/` predated both feature passes).

**Accessibility pass.** The screens added in the last two passes got
accessible names/descriptions on custom widgets and tables, mnemonics, tab
order and default/escape behaviour, without layout or behaviour changes. This
was checked offscreen (names present, a focused widget after `show()`), not
with a real screen reader; the two dialogs created after that pass
(Preferences, Stock history) and the main window's original panels (editor,
inventory, chemistry, recipe log, materials browser) were named in later
passes. `verify_accessible_names` and `verify_accessible_names_extra` assert
those names, and fail on a control added to them without a name.

New suites (14): `verify_revision_chemistry`, `verify_undo_journal`,
`verify_undo_ui`, `verify_inventory_ledger`, `verify_inventory_ui`,
`verify_firings`, `verify_backup_verify`, `verify_photo_store`,
`verify_library_archive`, `verify_fit_record`, `verify_recipe_filter`,
`verify_defect_guide`, `verify_settings`, `verify_smoke_entry`.
**All 2587 automated checks pass across 67 suites**, and the packaged app
passes its own smoke test.

### The safety pass: failure paths, durable notes and two measuring tools

Two new suites go after the paths an ordinary run never touches.
`verify_window_recovery` opens the window on a deliberately damaged database
(one page header overwritten, so `PRAGMA integrity_check` reports it) and proves
the warning names the problem and the restore path, then that the window still
reads its recipes; closes a window with no backup and gets exactly one usable
copy, closes again and gets none, and makes the copy fail to prove closing is
never blocked by it; and writes through the window's own connection after a
restore, with a second connection confirming the write reached the file.
`verify_accessible_names` walks the screens the accessibility pass covered and
asks Qt for the name each control announces, so a control added later cannot
arrive unnamed.

The status bar's standing notes -- backup age, missing photos, low stock -- now
live in the bar's permanent corner instead of the shared message line. A restore
names the safety copy in the message while the notes stay visible beside it, and
any later operation message ("Materials merged.") leaves them alone; before this,
whichever handler spoke last won. The label is capped at 700 px and can shrink,
so a long list of warnings cannot crowd the message off the bar; the tooltip
holds the full text. `_refresh_notes` lost its `extra` argument with them,
because the message is no longer where they go.

`run_all_tests.py` gained `--quick` (the seven suites that between them catch most
mistakes, in seconds rather than a couple of minutes), `--jobs N`, per-suite
timings, and a check that README.md's "All N automated checks across M suites"
sentence still describes the run it just finished -- that sentence is edited by
hand, which makes it the easiest claim in the project to leave stale.
`tools/coverage.py` measures line coverage of `ui/` and `core/` with the standard
library's `trace` module (no new dependency), listing every module -- including
ones no selected suite imported, at 0.0% -- and `tools/wiring_audit.py` lists
every `connect()` in `ui/` that no test names, so the next feature's wiring sweep
starts from a list instead of from memory.

The first `--all` coverage run found the specific gravity calculator at 10.3%:
the editor had its button, but no suite pressed it, so only the class body ran.
`verify_specific_gravity_ui` opens it from `window.editor`'s "SG Calculator..."
button and drives both tabs -- weight/volume readings, the batch-weight prefill
in percent, grams and pounds, target-SG and dry-material-SG changes, and the
zero-dry-weight "not achievable" case -- while `verify_specific_gravity` keeps
the formulas.

The same coverage pass drove the two import dialogs from their own menu
actions. `verify_import_recipe_ui` pastes recipes through File -> Import recipe
from text, matches an unmatched row by hand and through "Add new material",
skips, duplicates and zeroes rows, answers the leave-rows-out question, and
checks the new recipe in the editor in percent, grams and mixed-unit pastes.
`verify_material_import_ui` browses CSVs through Tools -> Import materials from
a file, corrects a guessed mapping before importing, exercises add and update
modes (including declining an update), reloads a second file, and covers
unreadable files, unreadable rows and a failed write that leaves no undo point.

`verify_materials_browser_ui` opens the Materials Database tab and works it the
way the tab is used: its Add button opens a blank material dialog, a row's Edit
button opens that material, and the row's delete button covers both outcomes --
a material used by a saved recipe is refused with the recipe named, while one
tracked in inventory asks first and takes its inventory row with it. A declined
delete leaves the material and its row in place, and a failed delete reports
the database's message without losing the material.

`verify_phase2` also covers UMF's refusal guards: zero or negative total
weight, recipes left with no recognized oxides, a classified oxide missing its
molecular weight, `umf()`'s bucket fallback, and `umf_from_recipe`'s mixed-unit
and missing-material errors.

`verify_archive_ui` drives Tools -> Library archive through its empty paths,
browse-filled paths, a real export and an unwritable target, an invalid archive
through both Inspect and Import, a declined import, a first import that adds
seven recipes while naming the one already present, and a second import whose
eight skipped names truncate in the summary.

`verify_chart_widgets_render` renders the boron, durability triangle and Stull
widgets offscreen at minimum and larger sizes with no position, a normal
position and two edge positions, checking each chart is never blank and that a
plotted position changes the image.

`verify_line_blend_ui` opens the Line Blend dialog from the sidebar, refuses
empty, same-recipe and gram-unit selections, checks the endpoint toggle's 5/3
step preview (compact single-line rows, every cell tooltipped so an elided
estimate stays readable), the tallest 11-step series fitting with both buttons at
the default size and scrolling without clipping once the dialog is squeezed,
declines and confirms a save, and covers a failed
batch, a lineage-only failure, a deleted selection, repeat-save blocking,
Escape/window close, a stale cache, and preserving the sidebar filter and open
recipe.

`verify_triaxial_ui` opens the Triaxial Blend dialog from the sidebar, refuses
duplicate, empty and gram-unit picks, checks the 4-row/10-test grid and row
count changes, surfaces an impossible batch setting, verifies the 8-row/36-test
layout (compact single-line rows with the estimate columns sharing the width
and every cell tooltipped, so most of the default 10-point grid fits at 680x760
and only the 36-point grid scrolls), long names, extreme batch settings and
keyboard activation, and covers
declined, successful, failed and lineage-only grid saves plus the same cancel
and stale-selection paths.

### The six-feature pass: limits, target solving, schedules, tests, projects, sharing

The comparison against Glazy, Insight-Live, HyperGlaze and GlazeMaster named six
gaps. All six are now built, on the existing engine rather than beside it:

- **Glaze limits** (`core/chemistry/limits.py`, `ui/limits_dialog.py`). Named
  low/high UMF ranges, stored in `limit_sets`, checked against the loaded
  recipe as low / in / high / missing. One sourced built-in set ships
  ("Cushing 5-6 Glossy", with its Glazy/Val Cushing citation); built-ins are
  read-only and Duplicate makes an editable copy. The Chemistry tab's Summary
  row shows the selected set and how many oxides are in range, and the Stull
  chart draws that set's SiO2/Al2O3 box as a dashed rectangle. The choice is
  remembered in AppSettings.
- **Solve from a target UMF** (`ui/target_solver_dialog.py`). The solver in
  `core/chemistry/solver.py` was already tested but had no screen. Enter a
  target formula, choose the whole library or only materials in stock, solve,
  and see the fit score, unreachable oxides and warnings. The result saves as
  a normal percent-basis recipe in one transaction.
- **Saved kiln schedules** (`core/schedule_steps.py`, `core/schedules.py`,
  `ui/schedule_library_dialog.py`). The ramp/hold rules moved out of the UI
  into a pure module (the old `ui/schedule_logic.py` re-exports them, so every
  existing import still works). Named programs live in `kiln_schedules` and
  can be created, edited, duplicated or deleted. Both firing dialogs gained a
  "Saved schedule" picker: choosing a name changes nothing until Apply, so a
  half-made selection cannot overwrite the steps being edited.
- **Physical test records** (`core/test_records.py`,
  `ui/test_records_dialog.py`). Acid leaching, thermal shock, dishwasher,
  cutlery marking, freeze/thaw, a measured COE and free-form tests, stored in
  `test_records` per recipe and optionally linked to one firing test. They are
  deliberately user-entered records, not predictions; a measured COE is kept
  as a number and unit, not presented as the engine's estimate. *Save
  report…* writes a print-ready PDF or self-contained HTML page with the
  recipe, every record, its method and the linked firing.
- **Projects** (`core/projects.py`, `ui/projects_dialog.py`). Named groups in
  `projects`, with recipes pointing at one through `recipes.project_id`. The
  dialog assigns and unfiles recipes with a searchable checklist; deleting a
  project leaves its recipes in place and unfiled. The sidebar has an
  All recipes / Unfiled / project filter beside the text search.
- **Sharing output** (`core/export.py`'s `recipe_as_text`,
  `ui/recipe_card.py`). File → Export recipe card… writes a PNG with the hero
  photo, name, cone, batch and weigh-out table; File → Export recipe as
  text… writes plain `Material  amount` lines (additions prefixed `+`) that
  can be pasted into Glazy, Insight or HyperGlaze. Both use the same
  `bench_sheet_rows` the printable sheet uses, so their numbers cannot drift
  from it.

The library archive and its manifest now carry projects, limit sets, saved
schedules and physical test records too, with `project_id` remapped like every
other foreign key. Schema version is 5.

A physical test record with a measured COE now takes priority over the
estimated COE in the fit check. The Predicted vs recorded fit table gains a
"COE used" column: it says "measured 62.5" or "estimated 60" and keeps both
values, the date and the method in the tooltip. The fit check's warning names
both values, and the firing-history warning uses the measured value when it
decides whether a recorded failure was unexpected. The Physical Tests dialog
shows the latest measured COE beside the current estimate. A
measurement linked to the firing is preferred; an older or unlinked one is
still used, with a note that says where it came from. A measured COE can use
×10⁻⁷/°C, the app's unit, ppm/°C (×10⁻⁶/°C) or ×10⁻⁶ in/in/°F. A ppm/°C
reading is converted (×10) and a ×10⁻⁶ in/in/°F reading is converted (×18) to
×10⁻⁷/°C for the fit check, the Physical Tests summary and report, and the fit
table tooltip; each place notes that it was converted and why. A record
with an unsupported unit is refused when it is saved, and a record from an
older database or an imported archive with an unsupported unit is ignored by
the fit check, which names the rejected unit and the accepted units.

New suites: `verify_limits` (54 checks), `verify_target_solver_ui` (31),
`verify_schedule_library` (38), `verify_test_records` (76), `verify_projects`
(54) and `verify_recipe_card` (37). `verify_library_archive` grew by 6 checks
for the new archive tables, `verify_archive_ui` by 1 for the new schema number,
and `verify_main_window_wiring` by 18 for the new menu actions and the project
filter.

Physical test records are now easier to find and share. Ctrl+K has a
**Physical tests** section; opening a hit loads its recipe and selects the
record in the Physical Tests dialog. The Recipe Log adds **Test** and **Test
result** filters. The new report builder lives in `core/test_report.py`, so it
is pure and testable without Qt. `verify_global_search` grew to 66 checks,
`verify_phase5_logic` to 32, `verify_phase1` to 90, and
`verify_main_window_wiring` to 201. All 3089 automated checks pass across 74
suites.

### Layered-glaze tiles

A firing test can now record a second glaze on the same tile. The firing's own
recipe is the base glaze; pick a **top glaze** from the recipe library, enter
**base coats** and **top coats**, and choose which went on first. A normal
single-glaze test is unchanged: leave the top glaze empty and the extra fields
stay disabled.

The **combined chemistry** is coat-weighted: 2 base coats + 1 top coat means
two thirds base and one third top. `core/layering.py` reduces each recipe to
its own mass fractions, merges the two material lists and runs the normal UMF
engine, so the combined result comes from the same code as a single recipe.
The firing dialog shows the combined UMF live. The Firing History details show
the combined Si:Al and the strongest fluxes, and the history row names the top
glaze. The order is stored because it changes how the tile looks, not its bulk
chemistry.

A missing coat count is assumed to be one coat, and the result says so rather
than dropping a whole layer. The top glaze cannot be the base recipe itself.
Older databases get the four new `firing_tests` columns with safe defaults
(single glaze, base-first).

**Where it shows.** The Kiln Log names the top glaze and coats in its
**Body / layers** cell, and its details pane uses the same layered summary as
the Firing History (order, coats, combined Si:Al and strongest fluxes). The
Kiln Log search finds a firing by its top glaze too, and Ctrl+K does as well:
a firing that used the glaze as a layer is listed with `over <glaze>` in its
detail. The library archive keeps the top glaze, coat counts and layer order,
and the top glaze link is remapped to the imported recipe.

**Exports.** The bench sheet gains a **Layered tiles** table when the recipe
has a layered firing: date, base glaze, top glaze, coats, order and the
combined UMF. The recipe card adds a **Layered tile** block for the newest
layered firing, with the same fields. Both use the same combined chemistry as
the firing dialog, so the numbers cannot drift apart. Every page-sized PDF
uses US Letter paper, 8.5 by 11 in; the physical test report prints
landscape. A bench sheet also carries the
recipe's Si:Al, COE and durability line, its newest tile photo and a footer
with the recipe name and "page n of N"; the PDF's title and creator are set.
File → Export recipe book… writes every saved recipe as one PDF: a cover page with the
book's title, recipe count and date, a contents page that lists each recipe
with the page it starts on, then one
bench sheet per recipe, with page numbers running through the file. The
contents page numbers are measured from the laid-out sheets, so a sheet that
runs to two pages still starts where the contents says it does. The book also
carries PDF bookmarks for the cover, the contents and every recipe, on the same
pages the contents shows,
so the viewer's outline panel jumps straight to a recipe. Qt cannot write an
outline, so `core/pdf_outline.py` adds one to the finished file as a standard
PDF update. If that update cannot be applied, the book is still saved and the
status bar says the bookmarks were skipped.
Each exported PDF opens in a preview window (`ui/pdf_preview.py`) so the user
can look at it without hunting for the file. A file with bookmarks also gets a
list of them beside the pages under an **Outline** heading, and a click jumps
to that page; a file without bookmarks shows the pages alone. A PDF is written to a temporary
file and swapped in only when it is complete, so a failed export leaves the
earlier file as it was. A table that runs onto a second
page repeats its column headings at the top of that page. In the PDF the chemistry prints
below the table, one block
per tile; as a sixth column it wrapped into a tall stack. The sheet uses pt
sizes, no `border-collapse` and a trailing no-break space in each cell,
because Qt ignores `rem`, drops cell padding when borders collapse, and sizes
columns from the text alone.

New suite: `verify_layering` (38 checks).

### Glaze buckets

A recipe says what a glaze is; a bucket says what is actually in the studio.
The new **Glaze Buckets** tab has one row per mixed batch: its recipe, mix
date, batch weight, specific gravity and amount left (`core/buckets.py`,
`ui/buckets_screen.py`, `ui/bucket_dialog.py`). A bucket points at a recipe
through `buckets.recipe_id`; deleting the recipe deletes its buckets, because
a bucket whose glaze is gone cannot be weighed or topped up.

The dialog treats a blank number as "not recorded", and the table shows it as
an em dash, so an unmeasured specific gravity cannot be read as 1.00. Values
that cannot be true -- a negative amount, more left than was mixed, an SG
outside 0.5-3.0, a date that is not a date -- are refused on the form with a
message, and nothing is saved. The table also shows how much of the batch is
left as a percentage when both weights are known. Every field can be edited
later, since a bucket is often entered from the label on the side. A bucket
whose estimate SG (its target SG, else its recorded SG, else 1.45) is at or
above its recipe's dry-material SG (the saved value, otherwise 2.5) marks
its row "cannot reach target: target SG must be below the dry-material SG X"
beside the recipe name (`bucket_cannot_reach_note`), so an impossible target
shows before the next print or bench run. The Recipe cell wraps the note over
lines, and the short columns keep only the width their text needs, so the
whole note, SG and amount left show together.

The tab follows the recipe list: a save, delete, duplicate, blend or restore
refreshes it with the other library views. Schema version is 6; an older
database gains the empty table when it opens.

**On the printed pages.** *File → Print bucket label…* and the bench sheet
take the specific gravity and the amount left from the recipe's newest bucket
record (`latest_bucket`), so a label and the tab cannot disagree. The label's
SG row is now labelled "SG", not "Target SG", because the number is what the
bucket recorded. The date typed for the label is saved on the bucket too.
A missing value prints a dash on the label and is left out of the bench
sheet's header, never printed as a zero. With no bucket record both pages
behave as before, and the status bar says why. A bench sheet also uses it in
the recipe book and both PDF exports, since they share one page builder.

**Choosing the bucket.** A glaze can be in more than one bucket at once. When
it is, *Print bucket label…* and the bench-sheet export ask which bucket the
page is for (`_choose_bucket`), listing each one by mix date, batch, target or
recorded SG and amount left (`bucket_choice_label`). A bucket's target SG
leads when set because it sets the Water to add estimate, and a bucket with
no SG says that 1.45 is used. A bucket whose estimate SG is at or above the
recipe's dry-material SG (its saved value, otherwise the 2.5 average) gets a
"cannot reach target" note on its line. When the recipe has no saved
dry-material SG, the picker question says that the choices use an average
dry-material SG of 2.5. One record is used without asking;
cancelling the picker prints nothing. The sheet's header names the bucket it
used ("mixed 2026-11-01 · 500 g batch") above its SG and amount-left rows, so
two sheets for one recipe can be told apart. The recipe book still uses each
recipe's newest bucket: one page per recipe cannot stop and ask per page.

New suite: `verify_buckets` (37 checks); `verify_print_export` and
`verify_main_window_wiring` grew for the label, sheet and picker checks. All
3135 automated checks pass across 75 suites.

### Test curves

*Tools → Test curves…* plots the shrinkage and absorption already recorded on
firing tests against the cone each tile was fired to (`core/curves.py`,
`ui/test_curve_widget.py`, `ui/test_curves_dialog.py`). The dialog lists every
recipe and every clay body that has at least one measured value; a recipe and
a body are separate series because they answer different questions -- a
recipe's own tests cover every body it was tried on, a body's tests cover
every glaze fired on it. Opening the dialog from a recipe selects that recipe.

Points sit at the published Orton temperature for their cone, so cone 04
prints colder than cone 6 and the axis is real heat work, not alphabetical
order. Two tests at the same cone both stay: the gap between them is
information. A zero absorption is a real point and is plotted. A test with a
value but a cone the app cannot read is never placed at a guessed
temperature; the line under the charts says how many measured tests are shown
and how many were left out for that reason, and one tile's two measurements
count as one test.

The vertical axis rounds up to a 1/2/5 x 10^n top with four gridlines, so a
1.4% curve and a 9.5% curve each fill their own chart; that maths lives in
`core/curves.py` and is tested without a screen. The chart draws a line
between points in cone order with the value above each dot, and prints "Not
recorded" when a measurement has never been entered for that owner.

New suite: `verify_test_curves` (38 checks). All 3173 automated checks pass across
76 suites.

### Hazard flags

Four material families now carry a warning wherever a glaze is weighed
(`core/hazards.py`): silica, lead, barium and cobalt. Names are matched as
whole words, so `Silica`, `Quartz`, `Flint`, `Cristobalite` and `Tridymite`
all flag silica; `Lead`, `Litharge`, `Galena` and `Massicot` flag lead;
`Barium ...` and `Cobalt ...` flag the other two. Whole words matter: the
silicate in `Lead Bisilicate` is not free silica, so that material flags lead
only. A name saying `lead-free`, `lead free`, `no lead` or `non-lead` raises
nothing, because a frit that advertises the absence of lead must not train
people to ignore the line.

Each hazard carries one short care line. *Tools → Bench mode…* shows them in
an amber block under the weigh-out table -- the screen is for standing at the
scale, so the warning belongs there -- and only when a material with an
amount is flagged. The printed bench sheet gains a **Safety** table before
the notes: material, hazard, care. Both say the flags come from names, not
from a safety data sheet, and the sheet prints that line under the table.
This is a prompt, not an SDS: a material missing from the four lists is not
thereby safe, and the SDS is still the authority.

New suite: `verify_hazards` (37 checks). `verify_bench_mode`'s "no database"
check now reads the module's imports from its syntax tree instead of
searching the source text, so a pure helper may be imported and a docstring
mentioning `core.models` cannot trip it. All 3210 automated checks pass across
77 suites.

### Suppliers and the buy list

Reorder thresholds were already stored and editable; nothing answered "what
should I order?". Schema 7 adds a `suppliers` table and an
`inventory.supplier_id` link (`core/suppliers.py`, `core/reorder.py`).

*Tools → Inventory…* gains a **Supplier** column: one combo per row, saved as
soon as it changes. **Suppliers…** opens a small editor that adds, renames and
deletes shops; deleting one never touches stock -- the row keeps its quantity
and loses only the link (ON DELETE SET NULL). **Buy list…** lists every row at
or below its reorder point with on hand, reorder point, the amount that brings
it back to that point, and the supplier. Its line counts the rows that have no
supplier set, so a gap is named rather than hidden.

The shopping list now says who to order from: the printed page has a **From**
column and the text export ends each line with ", from <supplier>". A row with
no supplier prints a dash, not a blank.

That work exposed a real bug: the shopping list read `short_g` while the panel
passes `shortfall_g`, so every exported list said "buy amount unknown" and
"0 g to buy" for real entries. `core/export.py` now reads either name, and the
new suite checks the panel's own rows rather than hand-built stand-ins.

Suppliers are local to this database, like buckets: the library archive does
not carry them. New suite: `verify_suppliers` (48 checks).
All 3258 automated checks pass across 78 suites.

### Glazy import and export

Glazy (glazy.org) is the public recipe database. A recipe page can export
YAML or GlazeChem text, and Glazy can build a recipe from pasted text. Both
directions now work (`core/glazy.py`).

**Import.** *File → Import recipe from text…* reads all three shapes:

* Glazy YAML (`Ingredients:` with `Name`, `Percentage` and `Additional`).
  Materials and analyses in the same file are skipped; only `Type: Recipe`
  objects with ingredients become recipes.
* GlazeChem text (`component =` / `amount =` pairs, `name =`, `range =` for
  the cone). A component that starts with `+` is an addition.
* Pasted text, as before.

The dialog has a new **Open a file…** button, so a saved export goes straight
into the preview. A YAML file can hold many recipes; the preview shows the
first and the summary says how many more are in the file, because a recipe
import fills one new recipe at a time.

**Export.** *File → Export for Glazy…* writes the text Glazy's import box
expects: `Recipe: <name>`, `Cone <n>`, then one material per line with its
stored amount, and `+` before each addition. The name is marked `Recipe:` so a
name that ends in a number ("Leach 4321") is not read back as a material row.
No batch line and no notes: Glazy reads every line as a material. The older
*Export recipe as text…* is unchanged and still carries the batch and notes.

A round trip is checked in the suite: exported text is parsed again and must
give the same name, cone, amounts and additions.

New suite: `verify_glazy` (60 checks).

### The Help menu

*Help → User Guide* opens the guide (`core/user_guide.py`): the PDF beside
the exe in a packaged copy, the Markdown in the project folder when running
from source. A copy without the file says so instead of opening nothing.

*Help → About* (`core/about.py`) names the app and its version, and says which
folder holds the data. It names the open database's folder, so a packaged copy
points at the one beside the exe.

New suites: `verify_user_guide` (18 checks), which triggers the menu entry
with the file opener swapped for a recorder, and `verify_about` (12 checks),
which does the same with the message box.
### Recipes from the phone

The phone app can export the recipes made on it as one small JSON file
(`phone-recipes-YYYY-MM-DD.json`): names, cone, unit, amounts and additions,
no chemistry. *File → Import phone recipes…* reads it (`core/phone_import.py`),
shows what will happen to each recipe, and writes nothing until **Bring these
in** is pressed.

Three rules keep a second import from making copies: a phone id that came in
before updates its recipe (schema 8 adds `phone_imports` for that), a recipe
with the same name and the same rows is left alone unless its note, tags or
batch size changed, and a recipe with the same name but different rows is
added as "Name (phone)". Rows are matched to
materials by name, then by alias; a material the library does not have is
refused and named in the summary, never invented. A recipe the phone copied
out of this library carries this program's id in its own (`desktop-<id>`,
saved again as `desktop-desktop-<id>`), so its first changed send updates that
recipe instead of adding a copy; the link is then remembered as for any other
phone recipe.

Each recipe carries its unit (`grams` or `percent`), so a fixed-gram recipe
kept on the phone comes back a gram recipe instead of the same numbers read as
percentages -- 300 g no longer becomes 300 %. A file from an older phone app
says nothing; then the copy here keeps the unit it already has, and a new
recipe is a percent recipe. A file that names a different unit from the copy
is an update, not "the same", even when the numbers match.

A recipe also carries its **notes**, **tags** and **batch weight** (with its
unit), so a note or a tag list typed on the phone is written here instead of
coming back blank. The phone's top card edits all three and the export sends
them. A key the file does not have means "an older phone app wrote this", so
the copy here keeps its own note, tags and batch; an empty value means the
phone cleared it; a batch weight that is not a number, or a unit this program
does not offer (`g`, `kg`, `lb`, `oz`), is ignored and the copy here keeps its
own.

A recipe can also carry **firing results** from the phone, each with a date,
cone fired, atmosphere, surface result, defects, notes and an optional photo.
The desktop writes each new one as a firing test on the recipe and stores its
photo in the recipe's own folder (`recipe_files.store_photo_bytes`). Schema
18 adds `phone_firings` to remember which phone firing result became which
firing test, so importing the same file again adds no duplicate firing or
photo; the import summary and history report how many firing results were
added or already here. New firing results also come in when the recipe rows
are unchanged (`same`), so firing records added on the phone after the recipe
was last saved are not lost. A photo with bad base64 data is left out, but the
firing result still comes in.

Before a good import removes the file, a copy is written into
`data/phone_imports` next to the database (a name that is taken gets a `(2)`
suffix), and the message after the import names it. **Choose the phone files…**
brings that copy in again if the import was wrong. A copy that cannot be
written does not fail the import, and an in-memory database has nowhere to put
one.

The folder grows by one file per import, so **File → Phone import copies…**
lists what is in it (name, size, date, newest first), **Bring this one in…**
opens the import window on the copy you picked (no file picker), **Delete this
copy** removes just the selected file after asking, and **Delete all but the
newest 5** clears the rest; the library itself does not change.
`remove_copy(conn, path)` checks that the file is inside this database's copy
folder before it deletes anything. The window closes with `Accepted` and hands the path back in `chosen`,
so the main window starts the import the same way `_on_import_phone_recipes`
does, with one undo point. `prune_copies(conn, keep=5)` in
`core/phone_import.py` does the removing, so it can be tested without a window.

The file is removed after a good import, so it cannot be brought in a second
time by accident; a file with a recipe that could not be matched is kept, so
the material can be fixed and the same file tried again. A file with a recipe
still in conflict, or one whose phone copy is older, is kept as well, and the
message after the import names which reason kept it (`kept_reason`), so an
unticked row is never reported as a material that was not found. The window's
**Delete the file** button finishes that loop: it asks once, calls
`delete_source_reason` (which refuses anything not named
`phone-recipes-*.json`), and leaves the library alone. It sits at the far left of the button row, away from
**Bring these in**, so the button that never writes to the library is not read
as part of the import action. With no file read it is off, and the method
behind it does nothing if it is called anyway. When a file stays, the warning
gives its own reason: `delete_source_reason` says the name is not a phone file,
that the file is not there, or that it may be open in another program, so a
name that was refused is never reported as a file that moved. The question
itself says how many recipes in the file would be lost (`delete_question`),
counting only those the delete really throws away: a recipe already in the
library is left out, and a file where nothing would be lost says so. The
material-list warning above the table is cleared once the file goes.

The history says an import was undone, but the file is already gone, so the
window had no way back from its own work. **Undo the newest import**, under
the list, is that way: `newest_import` says whether the newest line can still
be taken back (not undone, has a point, and the point is still in the
journal), and `undo_newest_import` restores that point and says what happened.
It leaves the copy the import kept, because that copy is the other record of
a deleted file. `next_undo` picks the newest line that can still be taken
back, so the button works down the list: after one undo the line before it is
the next. `undo_reason` fills the grey line beside the button, so a button that
cannot be pressed says why instead of looking broken. The undo journal now
snapshots `phone_imports` with the library: an undo that put a recipe back but
left the phone's own record alone made the next import of the same file report
an older copy, because that record still held the import's save time and
signature.
The dialog clears its `changed` flag after an undo, so the main window does
not keep the undo point for work that is no longer there, and it re-reads the
file it had loaded so the table matches the restored library.

Each phone
recipe carries the time the phone last saved it, and a file that is not newer
than the copy in the library is skipped as an older copy -- an old file cannot
write over newer work by itself. That row gets its own **Replace?** tick,
unticked: ticking it takes the phone's copy anyway, which is the way back when
the phone's clock is behind, and only then can the file go. A phone recipe
whose rows match the copy that came in
before is skipped as the same, even when its name or cone changed on the phone,
so an unchanged recipe never adds a history entry. Its note, tags, batch weight
and batch unit are a different matter: the phone has no other way to send
those, so a carried change updates the recipe even when the rows match, and the
preview names each field first. A changed row still updates the recipe and
records one entry.

A file whose recipes are all here still has its button: pressing it writes
nothing, records each phone id and removes the file, so a later changed export
updates that recipe instead of adding "Name (phone)". Only a file with a
recipe that matched nothing keeps its button off, so it can be tried again.

The phone's save time cannot know about an edit made in this program after the
last import, so each import also records what the desktop copy looked like
(`phone_imports.desktop_signature`): its name, cone, rows, note, tags and batch
size. A newer phone file whose recipe differs from that record in a field it
carries is shown as "Your copy changed here since the last import — kept as it
is", and nothing is written: the file is kept, and that recipe gets its own
tick in the **Replace?** column, unticked. A field the file does not carry is
not compared, so a note typed here does not hold back an older file that sends
no note. A record made before the carried fields were in it holds the name,
cone and rows only; the next import of that recipe records the whole of it. Tick only the recipes whose
phone rows you want; every other row keeps the copy made here, so one tick
never answers for another recipe. The file stays until no recipe in it is left
in conflict.

An update writes the recipe's name, cone and rows, and also its note, tags,
batch weight and batch unit. The file may leave a field out: an older phone app
sends no note, so the copy here keeps its own. An empty value is different: it
is the phone saying that field was cleared. `carried_changes` compares the two
sides and the window shows the result when a row is selected, for example
`Note: “typed here” → “from phone”`, so a stale phone note cannot overwrite a
newer one unseen. `identity_changes` does the same for the name and cone the
update would write (`Name: “Floating Blue” → “Floating Blue 6”`); it is kept
apart from `carried_changes`, so a file that only renamed its copy is still the
same recipe and leaves the copy here alone. Tags compare in their stored form: the phone now cleans them
with the same rule as the desktop (`normalize_tags`), so `blue, matte` is not
shown as a change when the copy here already says `blue,matte`.

Ticking a recipe in the **Replace?** column asks once, and the question names
the rows that differ (`Silica 30 % → 35 %`, `EPK Kaolin 5 % (added)`, `Cobalt
Oxide 1 % (removed)`) and both notes; No leaves the tick off. The whole recipe
is replaced either way;
*Edit → Undo bulk change…* puts the copy back, including its note, tags and
batch size.

`write_rows_text` names the rows and the batch weight a recipe would write,
under the line that names the changed fields: `Would write 2 rows at a batch
of 500 g:`, then `Silica 25 %` and `Cobalt Oxide 1 % (addition)`. It works the
values out with `_kept_weight` and `_kept_batch_unit`, the same calls the write
uses, so the lines and the recipe cannot disagree, and a hand-matched name is
named by the material here. A grams recipe has no batch to name, so it says
`by weight` and shows `25 g`. A recipe that writes nothing -- already here,
left out by you, or kept as it is -- has no lines, so the space stays empty.
With `short`, the call names only the batch and the totals (`At a batch of
1000 g. The base rows add up to 30 %. The additions add 1 % more.`): an update
uses that, because its change table already names every row that moves, so
the pane does not say the same rows twice. That line sits under the change
table, so the table lands right under the recipes, and `_keep_table_room`
gives the recipes table a floor of three rows: the total warning, its fix
buttons and the change table all take height in one window, and without the
floor the table shrank to a sliver with its row cut off.

On a short screen the press must stay in reach too. The window grows after
it opens: a chosen row adds the two fix rows and the change table, and that
grown form once pushed Bring these in and Close under the screen edge.
`fit_dialog_with_visible_buttons` puts the form in a scroll area and keeps
the button row below it, outside the scroll, so the press is always on the
window. When the form does not fit, the window first takes all the room the
screen still gives -- the frame taken off the room -- so the change table is
less often cut off; only then does the form scroll. Growth only, so a window
the user made smaller stays smaller. It also adds the scroll bar's width back
to the smallest window, so a column heading keeps the pixels it needs.
`PhoneImportDialog.showEvent` and `_show_selected_changes` call it, because a
chosen row makes the form taller. `tests/verify_screen_fit.py` shows both fix
rows and the change table at 150% scale, then checks that the window fits the
screen, that the form scrolls, that the button row is outside the scroll,
that both buttons sit wholly inside the window, and that a taller room makes
the window grow into it without passing it.

Two names in one file can settle on one material: the file can send a name
twice, or a user's pick can be a material the recipe already writes under its
own name. The written recipe would then hold that material twice.
`duplicate_rows_text` names each recipe that would be written that way, with
every row and the phone name it came from (`Silica 25 % (from "Silica")`), and
`PlannedRow.item_sources` keeps the phone name beside each resolved row for
it. The warning sits above the table, follows every tick and untick, and does
not block the press.

An update replaces the whole mix, so a material the phone's recipe leaves out
goes with it. `dropped_rows_text` names each recipe whose update would drop a
row, with its amount (`"Loose Glaze": Silica 20 % and Cobalt Oxide 1 %
(addition).`), and the window's `drop_label` shows it above the table before
the press. It answers for an update only: a row left out by the user, a
conflict and an older copy write nothing until they are ticked, and their own
question comes first. Unticking the recipe takes the warning away.

A repeat can also be settled without leaving the window. `duplicate_material`
and `duplicate_materials` name the material a recipe would write twice, and
`merge_duplicate` has two answers: `MERGE_SUM` writes one row with the amounts
added and marks it an addition only when every row was one, and `MERGE_FIRST`
keeps the first row and drops the rest. The row keeps the first position, so
the other rows do not move. The window records the choice by phone recipe id
and material in `_merges` and puts it back on every fresh plan, including the
plan `do_import` makes just before it writes, so the recipe the press writes
is the recipe the table showed. The chosen row's fixes sit under the warning,
naming the material; they show only while the selected row has a repeat.

Both warnings are rich text, and `_linked` wraps each recipe's name in a link
back to its row, so `select_row_at` can choose it with one click. The words
stay those the core built; only the name is clickable. The row number is good
until the table is filled again, and every change that refills the table
writes the warning again, so the link and the row cannot drift apart.

`settle_refusal` stops the press while a ticked recipe still writes a material
twice, and names every recipe that needs settling. Without it the press went
ahead and `_replace_recipe_items` kept one of the two rows and dropped the
rest without a word. The window shows that sentence and writes nothing; the
file stays where it is, so the user can settle the recipe and press again.
Before the message, `_select_first_repeat` chooses the first recipe that needs
settling, so the two fixes are on show when the message closes.

A percent recipe's base rows should add up to 100. The editor checks this with
`is_percent_total_balanced` and `PERCENT_BALANCED_TOLERANCE`; the import now
asks the same question through `base_total_percent` and `total_warning`, with
the editor's own tolerance passed in, so the window and the editor agree on
what counts as balanced. A recipe that would be written with base rows off
100 gets a warning above the table naming each recipe and its total
(`"Loose Glaze": 97 %`). Addition rows are left out, as in the editor: a
colorant adds on top. `write_rows_text` ends a percent preview with the total,
as in `The base rows add up to 97 %. The additions add 2 % more.`, so the
number is visible without opening the warning.

Before an update is pressed, the window lists what it would change, and the
sentence in the **Replace?** question names the same rows. Both read
`row_changes`, one comparison of the phone's rows against the copy here, so
the table and the sentence cannot name different rows: a material the file
leaves out is `removed`, its new one is `added`, a new amount is `moved`, and
a row that only changes its addition mark says so. Each row of the copy here
is compared once, so a file that sends the same material twice shows its
second line as `not in the mix`, not the copy's amount a second time.
`planned_changes` adds the fields from `row.changes` and the unit line to
that list, and
`rows_changed_text` words the same entries as a sentence. It also answers for
a held-back row -- a conflict or an older copy -- which its own tick would
turn into an update, so the user reads the rows before the replace question;
the press still writes nothing while the tick is off, and the pane keeps only
the table, since the rows line has nothing to write yet.

The warning alone left the user nowhere to go, so the selected row offers the
same kind of fix as a repeated material. `scale_to_hundred` gives every base
row its share of the total, rounded to a tenth of a percent, and the largest
row takes the last tenth, so the rows read exactly 100 and the editor's check
passes on the first read. An addition keeps its amount: it is added on top of
the base, not taken out of it. A grams recipe and a recipe that writes nothing
are left alone. `TOTAL_HUNDRED` and `TOTAL_KEPT` are kept per phone recipe in
`_totals`, so a fresh plan puts the scaled rows back, and the window leaves a
settled recipe out of `total_warning`'s rows. The window shows `Make them add
up to 100` and `Leave them as they are` under the table, beside the repeat
fixes; a recipe can need both.

`settle_all_repeats` and `settle_all_totals` make the same two fixes for every
recipe at once, so a file with many repeats or many short totals does not take
a click per row. They write the same `_merges` and `_totals` entries the single
buttons write, so the press cannot tell which way the user settled a recipe.
Each bulk button is off while no recipe needs it, and one `_show_settled` puts
every row's line, the previews and the warnings in step afterwards. That same
call runs `_show_selected_changes`, so a fix's new amounts reach the change
table at once: the numbers beside the button and the numbers in the table are
never read from two different plans.

The whole import is one undo point: *Edit → Undo bulk change…* lists "Phone
import" and puts the library back in one step, and an import that wrote nothing
discards its point instead of offering an undo that would do nothing.

It is also one database transaction. `apply_import` opens the transaction and
writes each recipe with the non-committing `models._write_recipe`, so a failure
part way rolls the whole file back: no recipe, no history line, no phone id,
and the file is still there to try again. Before that, each recipe committed on
its own, and a failure on the third left the first two written while the window
said "Nothing was imported".

Opening the window loads the newest `phone-recipes-*.json` in Downloads by
itself: the folder, plus the two levels of subfolders under it, which covers
the "Mobile Devices" folder an iPhone saves into. **Choose the phone files…**
still opens the picker for any other file, and nothing is written until
**Bring these in** is pressed.

The picker takes more than one file. `load_files` reads each file and
`_plan_files` runs `plan_import` for it, so `_rows` holds every file's recipes
in the order the user chose, and `_row_files` says which file each row came
from; the recipe cell names its file when more than one is loaded. One press
applies each file with its own rows: its own transaction, its own history
line, its own copy and its own removal, and the message names each file. Each
file is planned again just before it is written, so a recipe that two files
hold is updated by the second one instead of added twice: planned at load
time, it would have added a copy. The user's ticks follow their rows by
position. A file that fails says so and does not stop the ones after it. The main window
notes `newest_run_id` before the window opens and stamps every new line with
`link_runs_since`, so `restore_point` takes the whole set back in one step and
`mark_runs_undone` marks every line together. The window's own Undo names
every file that shares the point (`_name_list`), not only the newest one.

The file says which material list made it. When that is the phone's built-in
list rather than this program's database, the window says so above the table,
before the press: the built-in names are the ones this program ships with, so a
row whose name is not in the library here is left out of its recipe, and the
warning names those rows -- unless the user answers for the name (see below). An older phone file that does not say which list it
used warns as well, in its own words, because its names may be just as far from
this library's.

**Tick all** and **Tick none**, above the table, set that Bring in? tick on
every row at once, so a file with thirty recipes does not need thirty clicks;
they never touch Replace?, whose tick asks a question for one recipe.
`set_all_included` writes the same `row.include` a single click writes, then
calls `_refresh`, so the summary and the press cannot disagree with the table.
They are off until a file with recipes is shown.

Each row also has a **Bring in?** tick, on by default, moved to the first
column by `moveSection` while the model order stays as it is. Unticking it
sets `PlannedRow.include` and `effective_action` becomes `LEAVE`: nothing is
written for that recipe and its phone id is not recorded, so a later file
brings it in as new rather than as an update of something never written. The
summary and the message count it as "left out by you", and so does the
history line: `phone_import_runs.left_out` (schema 14) is read back by
`change_text`, so a file that brought in fewer recipes than it held says why
rather than looking like a fault. The table's columns follow the window
instead of a fixed budget for one width: the three text columns stretch and
wrap, the two tick columns size to their own heading, and the window's
smallest width is 560, where every heading is whole and no column runs past
the end. The two long headings are written on two lines so they fit there.
`may_delete_source`
treats a left-out row as the user's own answer, so the file can still go --
unless every recipe is left out, and then `kept_reason` says the file stays
because it is the only copy.

That refusal is the user's to answer. The **Not in your library** column holds
one list per name the file sends and the library does not have: the name, then
a list of this library's materials starting at **Leave it out**. `plan_import`
takes the choices as `matches` (phone name, lower case, to a material id) and
fills only a gap, so a name the library does have keeps its own material. The
rows are resolved once, into `PlannedRow.items`, and the write and the preview
read them from there, so what the window showed is what is written. A pick
rebuilds the plan, carries the **Replace?** ticks across by position, and
refreshes the summary, the warning and the delete question. A row whose names
are all answered by the library loses its lists, so it no longer looks
missing, and a row with names left to answer keeps theirs. A name answered by
hand keeps a saved-answer line in this window too: the answer was saved as it
was made (`remember_match`), so the pick can be changed here with the same
list, or forgotten with `FORGET`, without loading another file. The old lists are hidden first: a list
is replaced while its own signal is still running, so Qt deletes it later, and
until then it would be drawn over the new cell.

The last item of every list is **Add this material to your library...**, under
the sentinel `ADD_MATERIAL`: a name the library does not have is often a
material the user owns and has not added yet. Picking it opens
`AddMaterialDialog` with the phone's own name filled in; on save,
`_add_material_for` records the new id in `matches`, puts it in that row's list
and plans again, so the file, the plan and the ticks survive a trip that used
to mean closing the window. A cancelled box adds nothing, and the list goes
back to **Leave it out**.

The answer is kept for the next file in `phone_name_matches` (schema 15):
`remember_match` stores the name in lower case with the material id, and
`saved_matches` reads them back joined to `materials`, so a deleted material
takes its answers with it. `load_file` starts the window's `matches` from that
map, so a name answered in one file needs no click in the next.

A saved answer is not hidden: `_saved_names_for` finds the row's names that one
settles, and `_match_box` shows them on a line of their own, `Name — saved
answer`, with the pick below it. The list holds this library's materials plus
`Add this material to your library...` and `Forget this saved answer`
(`FORGET`): a change calls `remember_match` again, and a forget calls
`forget_match`, drops the answer from the window and plans again, so the name
is one to answer and the next file asks for it too.

A material can be added, renamed or deleted while the window is open, and the
rows would then offer one that has gone or miss one that has come.
`refresh_library` reads `saved_matches` and the library again, then plans the
file again; each row keeps its own ticks. The window calls it when it comes
back to the front, and after it adds a material from a row.

Each row also shows the time the phone saved that recipe, in the **Phone
saved** column: `phone_import.saved_text` writes it as `YYYY-MM-DD HH:MM`, or
`no time in the file` when an older phone app did not send one. A row kept as
older names both times, `2025-12-10 15:53 — here: 2025-12-11 19:40`, because
the plan compares `recipe.saved_at` with `_stored_saved_at` and one word alone
cannot show that. The column is model 5 and sits second on screen, after the
name; `moveSection` counts the sections as they stand, so the two moves are
`moveSection(4, 0)` then `moveSection(5, 2)`.

Every press that brings a file in adds one line to a short history
(`phone_import_runs`, schema 13): the file's name, the day the phone made it and
what it changed ("1 added", "2 updated", "1 already in your library", and any
row it could not match). The line also names the fields that moved ("name, cone
and note changed"), from the `name_changed`, `cone_changed`, `notes_changed`,
`tags_changed` and `batch_changed` counts; the two new counts arrived in schema
13, and an older database gains them when it opens. The same sentence follows
the import message ("1 updated. Name and cone changed."). The window shows the last five. A good import removes
the file, so the line and the copy in `data/phone_imports` are what is left
of it; undoing the import does not remove the line. Undo marks it instead:
`mark_runs_undone` (called from `restore_point`) sets `undone_at`, and the line
ends **— undone**. An older database gains those columns (`undo_point`,
`undone_at`) when it opens.

An undo also asks once whether to remove the copy the import kept. The import
links its copy in `copy_path`, and `copies_for_point` / `remove_copies` only
touch files inside this database's own copy folder, so a row that names
somewhere else cannot make an undo delete it. Say No and the copy stays.

A run against the user's real file (one recipe, 8 rows, one of them a CMC row
only their library has) planned "already in your library, the same rows —
nothing to do" and wrote nothing.

New suites: `verify_phone_import` (480 checks) and
`verify_phone_import_dialog` (400 checks).

The starter aliases also reach a library that already has the rows.
**Tools → Add starter aliases to existing materials…** (or
`python tools/add_seed_materials.py --aliases --apply`) writes only the alias
lists, so "Silica 400 mesh" finds Silica in an older library whose analyses are
left exactly as they are. A starter that two rows answer to is skipped, for
**Merge duplicate materials…** to settle, and a backup copy comes first. The
same core function serves the menu and the script.
The main window also fits a short screen. The tabs and the editor ask
for more height than a 768-pixel screen gives, so their content now goes
in a scroll area and the window stops at the screen edge. The status bar
stays visible instead of hiding under the task bar. The same wrap covers
a screen too narrow for the tab pages (the Compare Recipes tab and the
wide log tables set a large minimum width): the window caps at the room
and the bars reach the rest.

The six follow-ups from that pass are in. **Send my recipes to the phone...**
inside the phone import window writes the `glaze-phone-recipes` file the
phone app reads under **Recipes from the desktop** (`build_export` /
`write_export` in `core/phone_import.py`), records each recipe it sends in
`phone_imports` through `_remember`, and so reports a recipe changed here after
an export as a conflict instead of overwriting it.
**Find analysis** on the add and edit material forms matches a
typed name against this library and the starter list (`core/material_lookup.py`)
and fills the oxide rows, the LOI and the category. The form says it does not
search the internet. **File -> Recipe history...**
now compares two saves side by side: `compare_snapshots` returns one row per
field with the older and the newer value, and the old one-line diff is built
from the same rows so the two cannot disagree. A firing photo takes a caption
and moves earlier or later inside its own test (schema 16,
`firing_tests.photo_captions`, keyed by photo path so a caption follows its
photo). **Import a table...** reads a recipe out of a CSV, XLSX or XLS sheet,
reusing `core.material_import.read_table`: a table without a header row is read
from row 1 and its columns are guessed from the numbers and text, a merged
title becomes the recipe name, date cells show as dates, and a workbook with
more than one worksheet picks the first sheet with a table (a worksheet picker
switches sheets). The user can still re-pick the material and amount columns.
The accessibility pass now also covers
**Preferences**, the stock history window, the main window's older panels
(recipe editor, inventory, chemistry, recipe log, materials browser) and its
recipe sidebar (list and search box).
**Export…** on the Compare Recipes page writes every table on show -- glaze
materials, the prediction and last firing, the clay bodies and the glaze fit --
to a PDF or a self-contained HTML page, through
`core.export.comparison_sheet_html` and `ui.pdf_export.write_pdf`. The sheet is
built from the widgets on screen, so a cell says on paper what it says on the
page, and the glaze fit cells carry both COE numbers from their tooltips.
A **Batch weight (g)** field, 1000 g at the start, scales each percent material
for the sheet: a cell reads "40 % = 400 g" and the subtitle names the batch.
The screen still shows the typed amount, and a recipe entered in grams keeps
its own weight. The sheet also carries a Stull chart and a durability triangle
for each ticked recipe after the tables: `ui.recipe_comparison_screen` paints
the same chart widgets offscreen, embeds each as a PNG data URI through a new
`ComparisonChart` entry in `core.export.comparison_sheet_html`, and gives each
picture the recipe name above it and its caption below.
**Compare Recipes remembers its ticks between visits.** `AppSettings` stores the
ticked recipe and clay body ids under `session/comparison_recipe_ids` and
`session/comparison_clay_body_ids`. Each tick is saved at once, and the page
restores the boxes that still exist when it opens, so the same comparison is
back after the app closes. A deleted recipe or clay body is dropped from the
saved list. Each tick list and table on the page also carries a clear
accessible name, such as "Recipes to tick for comparison", "Clay bodies to
tick for comparison" and "Glaze fit on each clay body", so a screen reader can
tell recipes and clay bodies apart.
**Glaze Lookbook adds a searchable photo page.** `ui.glaze_lookbook_screen.py`
lists every saved glaze with a **Find** search over name, target cone, tags,
material names, project name and firing results: date fired, cone fired,
atmosphere, surface, defects and firing notes. A glaze with a photo shows a
thumbnail beside its name, using its hero photo first and then its first saved
photo. Selecting a glaze shows its recipe and all its photos: Lookbook uploads,
firing-test photos and the hero photo, without duplicates. The **Photo note**
box under the photo changes with each photo selected from the strip or the
Previous/Next buttons. Firing photos use their caption; uploaded photos use the
note typed during upload.
Below the search are filters for **Surface**, **Defect**, **Fired** date range
and **Project** (all, Unfiled or one project). Surface, defect and date filters
must match one firing of the glaze, so two different firings cannot satisfy
them together. **Clear filters** clears the search and every filter. The
surface, defect and project choices refresh when firings or projects change.
Firing date boxes accept YYYY-MM-DD and apply on Enter or when the box loses
focus. Each filter control has an accessible name.
Each glaze row shows the firing that matched under its name: date fired,
surface result and defects, plus a count when more than one firing matched.
Without a firing filter or firing search word, it shows the latest firing. A
glaze with no firing says **No firings recorded**. The detail view shows the
matching firing or firings, or the latest firing, with date fired, cone fired,
atmosphere, surface result, defects and notes.
**Upload photo…** asks for the file and then for an optional note, copies the
photo into the recipe's folder and stores the row in `recipe_photos` (schema
17). A file that is not a readable image is refused before anything is copied.
Uploaded photos count as referenced for cleanup, backups and library archives,
and each new control has an accessible name. **Edit note…** changes an uploaded
photo's note, and **Remove photo…** deletes an uploaded photo and its file after
a confirmation; the file stays when another record still points at it. Those
two buttons are off for firing photos. **Use as main photo** sets an uploaded
photo as the recipe's main photo for recipe cards, lists and exports; **Clear
main photo** removes that setting without deleting a file. Only uploaded photos
with a file can be chosen, and removing the main upload clears the main photo.
**Edit recipe** opens the selected glaze in the main recipe
editor and clears a sidebar search or project filter that hides it. The new tab
sits after Variants so earlier saved tab positions do not move.

### Clay body links, analysis, fit preview, and test log

The **Clay Bodies** tab now builds on the chemistry in `core/chemistry/`:

- **Recipe link and Fabbri & Fiori diagram.** A clay body can link one saved
  recipe (`ui/clay_body_dialog.py`, `core/chemistry/fabbri_fiori.py`). The tab
  plots the recipe's SiO2, Al2O3 and remaining oxides on a ternary diagram
  (`ui/fabbri_fiori_widget.py`), names the matching field (white stoneware, red
  stoneware, structural ceramic), and reports when the mix falls outside the
  diagram.
- **Clay body analysis and advice** (`core/chemistry/clay_body_advice.py`).
  For a placed body the tab explains vitrification, fired colour, structural
  stability, strength, firing window and atmosphere. It adds cone 6 and cone 10
  directions to shift the oxide balance, and whiteness advice when the body is
  in the white stoneware field.
- **Glaze fit and trial preview.** Pick a saved glaze to compare estimated COE
  and see crazing or shivering risk, using the body COE you entered or one
  estimated from its linked recipe. The advice names a suggested change, and
  its **Try in preview** button fills the trial preview. A trial can **Add**,
  **Remove** or **Swap** (equal weight) a material in the clay body recipe or
  the glaze recipe. It shows the new COE gap and risk; for a body trial it also
  shows the SiO2, Al2O3 and other-oxide shares, Fabbri & Fiori field and
  estimated firing range before and after. A preview never changes or saves a
  recipe.
- **Clay body test log** (`core/clay_body_tests.py`, schema 20). One row per
  fired test bar records its cone, water absorption, fired shrinkage, density
  and strength (any field may be blank). Rows are sorted from coolest to
  hottest cone. When the body has a linked recipe, a summary compares each test
  cone with the estimated firing range. Tests can be added, edited in place
  (keeping the row id and re-sorting), and deleted after a **Yes/No**
  confirmation. The log is included in library archives and undo snapshots.
  `tests/verify_clay_body_advice.py` covers the advice, preview and test log.

### Fresh-eyes review pass

Every module was read again and the confirmed bugs were fixed. Bad numbers
(NaN, infinite or negative amounts, targets and measurements) no longer turn a
UMF, a solver result, a schedule, a bucket, a test record or a cone into a
false value. The high-boron advice no longer fires on a trace of B2O3. A tag
rename that changes nothing no longer touches the recipe. Material, recipe,
Glazy and phone readers accept a BOM, non-UTF-8 CSV text and thousand
separators such as `1,250`. A second archive recipe that shares a name is
imported instead of dropped. A backup no longer keeps a stale `.files` photo
folder from an earlier copy. Merging materials whose stock units differ only
by case now reconciles the ledger. `Cobalt-Free Stain` is no longer flagged as
a cobalt hazard. Choosing **Don't save** on close drops the recovery draft, so
the next start does not offer back the discarded edits. **Check my library**
uses the user's **Warn after** days, like the status bar. A stock unit change
logs a reset movement in the new unit. A recipe that lists one material on
two rows shows one summed need in Inventory and the shopping list. The import
dialog preview, the inventory add field, the tag manager and the projects list
clear stale status text correctly. New checks cover the `Cobalt-Free Stain`
name, the warn-after age and a negative SG sample weight. The Projects window
now asks before it discards unsaved edits, a recipe card export reports the
file it wrote, the editor shows saved tags in their stored form, and a recipe
deleted outside the window empties the editor. The target solver now offers the
combined KNaO flux target and checks the combined K2O + Na2O value. The Stull
chart and durability triangle now also open as full-size **Stull Chart** and
**Durability Triangle** tabs that follow the open recipe. Checks now cover
the Projects window's close, Close button, Escape and modal close guard. The
Materials Audit tab gains **Fill analyses…**: it offers exact name or alias
matches from the library and starter list for missing or untrusted analyses,
shows a preview, and saves only when confirmed. It works offline, marks the
filled analysis with its source's verified flag, and adds one undo point.
The preview now shows the current analysis beside the new one, and a flagged
material is never used as a source for another fill. The clay body COE field
now accepts ppm/°C (×10⁻⁶/°C) and ×10⁻⁶ in/in/°F as well as ×10⁻⁷/°C: the row
keeps the entered value and unit, every fit check uses the converted value
(×10 for ppm/°C, ×18 for ×10⁻⁶ in/in/°F), and the table, fit advice, trial
preview, recipe comparison and firing fit panel show a conversion note. A measured glaze COE also accepts ×10⁻⁶ in/in/°F. A clay body row saved before
this change has no unit and reads as ×10⁻⁷/°C (schema 21). **From volume…**
now sits next to the batch weight in the recipe editor: enter a finished glaze
volume in US pints, quarts, gallons or mL and a target SG, and it sets the
batch weight in grams so the Weight (g) column shows how much of each material
to weigh out. It uses the same model as the Specific Gravity window, shows the
dry weight and water to add before you accept, and is off in Grams mode. The
printed bench sheet and bench mode now show **Water to add** after the dry
materials, estimated with the same model (the bucket's target SG when set,
otherwise its recorded SG, otherwise 1.45, and the recipe's saved dry-material
SG when set, otherwise the average 2.5). The recipe editor has a **Dry material SG** field (blank uses the
average 2.5) so a recipe with no bucket can set its own value; saving stores it
on the recipe. Duplicating a recipe copies its dry-material SG to the new
recipe. Bench mode asks which bucket to use when the recipe has several buckets with a
target or recorded SG, shows the chosen bucket's mix date, batch and the SG
value with its source (target SG or recorded SG) in the window when that
bucket's SG sets the estimate, and, when no bucket has an SG, skips the
question and uses 1.45. The New/Edit Bucket
window now gives top-up help as you type: when a measured SG and an amount
left are entered, it says how much dry material to add if the SG is below the
target SG, or how much water if the SG is above, using the same dry-material
SG model and the same "confirm with a weighed sample" note. The target SG
(starts at 1.45) and the dry-material SG (starts at 2.5) can be set on the
form; a target SG at or above the dry-material SG shows a note instead of a
top-up, and the bench sheet and bench mode show the same limit note instead
of the Water to add row. When a top-up is offered, **Record top-up** adds the added weight to
the amount left, sets the SG to the target, and appends a dated line with the
amount added to the notes; **Save changes** stores it. Each bucket stores its
own target SG (schema 22), and each recipe stores its own dry-material SG
(schema 23). The last target SG is saved in settings as the starting value
for a new bucket. When a bucket saved before the column existed has no target
SG of its own, the window starts at its recorded SG, or 1.45 when no SG is
recorded. Saving it without changing the target SG keeps it without a target
SG of its own, so the bench sheet and bench mode keep using its recorded SG,
or 1.45 when no SG is recorded; changing the target SG saves it as the
bucket's target. The window says when an old bucket has no target SG and uses
its recorded SG as the estimate target. Editing the measured SG on such a
bucket moves that target and the note follows it.

All 5968 automated checks pass across 97 suites.

## Not built yet / known limitations

The web-search material-analysis prefill is not built: it needs an
external search service, and the app stays offline. The add and edit
material forms say this beside **Find analysis** (their search covers the
library and the starter list only). The other stretch goal from the same
phase, Stull chart and durability triangle rendering, was added
post-Phase-5 (see above). Editing or
deleting an existing material's chemistry data has an edit flow
(Materials Database tab); editing/deleting a *firing test* or a *clay body test* does too.

The eighteen-item pass above removed most of the remaining list. What is
still deliberately missing: the reader opens one worksheet per import
(automatically the first with a table, otherwise from a picker) and does not
pick several at once; `.xls` support covers Excel 97-2003 (BIFF8) and refuses
Excel 95 or earlier BIFF5/7 files, encrypted workbooks and non-worksheet
sheets; a recipe
table needs two columns, and an unusual layout is fixed by picking the material
and amount columns rather than by mapping every column; desktop-to-
phone export writes a file the user sends themselves, because there is no
direct transfer between the two machines; a firing photo's caption and order
belong to the firing test that holds it, while Lookbook uploads carry their own
note. The seeded material list
(`core/seed_data.py`) remains the chemistry engine's baseline; the bundled
`Ceramic_materials.xlsx` is kept as reference and is not imported
automatically. It travels inside the packaged app and can be opened in the
import dialog from Tools when wanted.

The firing-time fit warning covers the body recorded on the test; a
firing saved without a body cannot be checked against the pairing's history,
and the firing dialog and fit panel say so.
The unified archive deliberately leaves out
`inventory_movements` and `undo_journal` (both are local working history), the
`buckets` table (a bucket is a local stock record, and its amounts change
every session), the `suppliers` table and its inventory link (a supplier list
is local to one studio's buying habits) and orphan photos. And the accessibility pass now covers Preferences,
the stock history window, the main window's older panels (recipe editor,
inventory, chemistry, recipe log, materials browser) and the recipe sidebar's
list and search box.

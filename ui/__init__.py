"""
Phase 3 desktop UI (PySide6), built on top of the Phase 1 data model
(core.models) and Phase 2 chemistry engine (core.chemistry).

Architecture rule: this package may import from `core`, but nothing in
`core` may ever import from `ui` -- the engine stays reusable behind a
future mobile front end regardless of what this desktop UI looks like.

Most of the actual logic in this package is deliberately kept in plain
Python modules with NO PySide6 imports (search_logic.py,
material_form_logic.py, chemistry_formatting.py, recipe_editor_logic.py)
so it's fully unit-testable without a Qt installation or a display --
see tests/verify_phase3_logic.py. The Qt widget modules
(materials_cache.py, material_search_field.py, add_material_dialog.py,
recipe_editor.py, chemistry_panel.py, main_window.py) are thin wiring
layers on top of that tested logic.
"""

__version__ = "0.1.0"

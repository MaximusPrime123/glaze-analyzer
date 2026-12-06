"""
Core engine for the Ceramic Glaze Analyzer.

This package contains NO UI dependencies (no PyQt/PySide/Tkinter imports).
It is meant to be reusable behind a desktop UI, a REST API, or a future
mobile front end. Phase 1 provides the data model: materials database,
recipes, and inventory. Later phases (chemistry engine, solver, etc.)
will add modules here without touching the UI layer.
"""

__version__ = "0.1.0"

# -*- mode: python ; coding: utf-8 -*-
#
# PyInstaller build spec for the Ceramic Glaze Analyzer.
#
# This file only describes how to *copy* the app into a standalone folder --
# it changes nothing about how the app is developed. Keep editing main.py,
# core/ and ui/ and running `python main.py` as usual; run the build whenever
# you want a copy that works on a machine without Python installed.
#
# Build:  python -m PyInstaller --noconfirm --clean GlazeAnalyzer.spec
#   or:  .\build.ps1
#
# Output: dist\GlazeAnalyzer\GlazeAnalyzer.exe (+ _internal\)
#
# The frozen app keeps its database beside the exe: core.database's
# DEFAULT_DB_PATH resolves against sys.executable when running frozen, so data
# lives in dist\GlazeAnalyzer\data\ -- outside _internal\, which PyInstaller
# replaces on every rebuild. build.ps1 seeds that folder from the current
# data\ on the first build and preserves it afterwards.

from pathlib import Path

ROOT = Path(SPECPATH)

analysis = Analysis(
    ["main.py"],
    pathex=[str(ROOT)],
    binaries=[],
    # The window icon is read from assets/ at run time, so it travels inside
    # the build; the same file is passed to EXE below, which stamps it on the
    # exe itself (that is the icon Explorer and the desktop shortcut show).
    # Ceramic_materials.xlsx is the optional one-click material list in Tools;
    # the small .xls fixture lets the packaged smoke test exercise .xls import.
    datas=[
        ("assets/icon.ico", "assets"),
        ("Ceramic_materials.xlsx", "."),
        ("tests/fixtures/materials_excel.xls", "smoke"),
    ],
    # QtPrintSupport is imported by ui/pdf_export.py; naming it explicitly
    # keeps PDF export working if that import ever moves behind a lazy path
    # that PyInstaller's static analysis cannot see. Everything else is found
    # through normal imports, including the chemistry summary's function-local
    # imports (modulegraph analyses function bodies).
    hiddenimports=["PySide6.QtPrintSupport"],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    # The verification scripts are not imported by the app; leave them (and
    # the unrelated GUIs/libs the standard library drags in) out of the build.
    # Keep the standard library itself intact: numpy's testing shim imports
    # unittest, so excluding it crashes scipy on the first import.
    excludes=["tests", "pytest", "matplotlib", "pandas"],
    noarchive=False,
    optimize=0,
)

pyz = PYZ(analysis.pure)

exe = EXE(
    pyz,
    analysis.scripts,
    [],
    exclude_binaries=True,
    name="GlazeAnalyzer",
    icon=str(ROOT / "assets" / "icon.ico"),
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,  # GUI app: no console window, like the .bat launcher
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

coll = COLLECT(
    exe,
    analysis.binaries,
    analysis.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="GlazeAnalyzer",
)

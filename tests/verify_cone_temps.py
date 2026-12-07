"""
Cone <-> temperature reference: parsing, ordering and the small utility dialog.

Cones are heat work, not temperature, so the table is a published reference --
the checks here are about the parsing (a leading zero is meaningful: cone 04 is
not cone 4), the ordering, and the anchors this app already uses elsewhere.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.chemistry.cone_temps import (
    CONE_ORDER,
    CONE_TEMPERATURES,
    celsius_to_fahrenheit,
    cone_to_celsius,
    fahrenheit_to_celsius,
    format_cone_temp,
    nearest_cone,
    normalize_cone,
)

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
    print("== parsing ==")
    check("plain number", normalize_cone("6") == "6")
    check("word 'cone'", normalize_cone("cone 6") == "6")
    check("lowering leading zero is significant", normalize_cone("04") == "04")
    check("cone 4 is not cone 04", normalize_cone("cone 4") == "4")
    check("three-digit low cone", normalize_cone("010") == "010")
    check("extra zeros collapse to one", normalize_cone("004") == "04")
    check("free text with a suffix", normalize_cone("Cone 10 reduction") == "10")
    check("shorthand C/6", normalize_cone("C/6") == "6")
    check("unknown cone is refused", normalize_cone("cone 37") is None)
    check("empty text is refused", normalize_cone("") is None)
    check("None is refused", normalize_cone(None) is None)
    check("text with no number is refused", normalize_cone("hot") is None)

    print("== the table ==")
    check("every ordered cone has a temperature", set(CONE_ORDER) == set(CONE_TEMPERATURES))
    temperatures = [CONE_TEMPERATURES[c] for c in CONE_ORDER]
    check("temperatures rise along the cone order", temperatures == sorted(temperatures))
    check("cone 04 anchor", CONE_TEMPERATURES["04"] == 1063, str(CONE_TEMPERATURES["04"]))
    check("cone 6 anchor", CONE_TEMPERATURES["6"] == 1225, str(CONE_TEMPERATURES["6"]))
    check("cone 10 anchor", CONE_TEMPERATURES["10"] == 1300, str(CONE_TEMPERATURES["10"]))
    check("cone 022 is the coolest", min(temperatures) == CONE_TEMPERATURES["022"])
    check("cone 14 is the hottest", max(temperatures) == CONE_TEMPERATURES["14"])

    print("== conversions ==")
    check("cone to celsius", cone_to_celsius("cone 6") == 1225)
    check("unknown cone has no temperature", cone_to_celsius("cone 37") is None)
    check("fahrenheit round-trip", abs(fahrenheit_to_celsius(celsius_to_fahrenheit(1000)) - 1000) < 1e-9)
    check("nearest cone to its own temperature", nearest_cone(1225) == "6")
    check("nearest cone between two", nearest_cone(1064) in ("04", "05"))
    check("nearest cone at the top end", nearest_cone(1400) == "14")
    check("no temperature, no cone", nearest_cone(None) is None)

    print("== formatting ==")
    summary = format_cone_temp("cone 6")
    check("summary names the cone", "Cone 6" in summary, summary)
    check("summary has both scales", "°C" in summary and "°F" in summary, summary)
    check("unknown cone says so", "not recognized" in format_cone_temp("cone 37").lower())

    print("== the dialog ==")
    from PySide6.QtWidgets import QApplication

    from ui.cone_converter_dialog import ConeConverterDialog

    app = QApplication.instance() or QApplication([])
    dialog = ConeConverterDialog("cone 6")
    check("dialog fills from the cone text", "Cone 6" in dialog.cone_result.text(), dialog.cone_result.text())
    check(
        "dialog's temperature side follows the cone",
        abs(dialog.temp_spin.value() - 1225) < 0.5,
        str(dialog.temp_spin.value()),
    )
    dialog.cone_edit.setText("04")
    check("dialog updates on cone change", "Cone 04" in dialog.cone_result.text())
    dialog.temp_spin.setValue(1300)
    check("dialog names the nearest cone for a temperature", "cone 10" in dialog.temp_result.text())
    check("dialog keeps the temperature result in both scales", "°F" in dialog.temp_result.text())
    dialog.close()

    print(f"\n{len(passed)} passed, {len(failures)} failed")
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())

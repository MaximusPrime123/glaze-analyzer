"""
Cone <-> temperature conversion, for the little utility dialog and for
anything that wants to show "cone 6" and a number side by side.

A cone is a measure of *heat work*, not temperature: the same cone number
bends at a different temperature depending on how fast the kiln climbed and
how long it soaked. The numbers below are the widely published Orton
self-supporting figures for a 108 degF/hr climb, rounded to the nearest
degree, and are offered as a reference -- never as a substitute for the cones
in the kiln. The three anchors this app already uses elsewhere (cone 04, 6 and
10, see core.chemistry.boron_chart) are kept consistent with this table.

Only the cone numbers this app's range actually uses are listed: 022 (the
lowest common enamel/luster cone) through 14. Anything outside that range is
reported as unknown rather than extrapolated, because the curve is not linear
at either end.
"""

from __future__ import annotations

import math
import re

# Ordered from coolest to hottest. The leading-zero cones (022..01) are the
# low-fire series and must stay distinct from 1..14.
CONE_ORDER: tuple[str, ...] = (
    "022", "021", "020", "019", "018", "017", "016", "015", "014",
    "013", "012", "011", "010", "09", "08", "07", "06", "05", "04",
    "03", "02", "01", "1", "2", "3", "4", "5", "6", "7", "8", "9",
    "10", "11", "12", "13", "14",
)

# Degrees Celsius, Orton self-supporting cones at 108 degF/hr.
CONE_TEMPERATURES: dict[str, float] = {
    "022": 586, "021": 600, "020": 635, "019": 683, "018": 717,
    "017": 747, "016": 792, "015": 804, "014": 830, "013": 852,
    "012": 866, "011": 894, "010": 900, "09": 923, "08": 955,
    "07": 984, "06": 999, "05": 1046, "04": 1063, "03": 1101,
    "02": 1120, "01": 1154, "1": 1160, "2": 1165, "3": 1170,
    "4": 1186, "5": 1201, "6": 1225, "7": 1240, "8": 1255,
    "9": 1275, "10": 1300, "11": 1315, "12": 1326, "13": 1345,
    "14": 1390,
}

# The first number in a cone string. Allows "cone 6", "6", "06", "010",
# "cone 10 reduction", "C/6" and the unicode degree sign in "cone 04".
# A minus sign, a decimal part like "10.5", or a fourth digit means the
# text is not a cone number rather than a number to round or take a part of.
_CONE_RE = re.compile(r"(?i)(?<![\d.\-])(0?\d{1,2})(?!\d)(?!\.\d)")


def normalize_cone(text: str | None) -> str | None:
    """Turn free text into a key of CONE_TEMPERATURES, or None.

    A leading zero is significant (cone 04 is not cone 4), so only the extra
    zeros are removed: "004" -> "04", "010" -> "010", "6" -> "6". Text with no
    number, or a number outside the table, returns None.
    """
    if not text:
        return None
    match = _CONE_RE.search(str(text))
    if not match:
        return None
    digits = match.group(1)
    if digits.startswith("0"):
        digits = "0" + digits.lstrip("0")
        if digits == "0":
            return None
    return digits if digits in CONE_TEMPERATURES else None


def cone_to_celsius(text: str | None) -> float | None:
    """Approximate temperature for a cone string, or None when unrecognized."""
    key = normalize_cone(text)
    return CONE_TEMPERATURES[key] if key else None


def celsius_to_fahrenheit(celsius: float) -> float:
    return celsius * 9.0 / 5.0 + 32.0


def fahrenheit_to_celsius(fahrenheit: float) -> float:
    return (fahrenheit - 32.0) * 5.0 / 9.0


def nearest_cone(celsius: float | None) -> str | None:
    """The cone whose published temperature is closest to `celsius`."""
    if celsius is None or not math.isfinite(celsius):
        return None
    return min(CONE_TEMPERATURES, key=lambda cone: abs(CONE_TEMPERATURES[cone] - celsius))


def format_cone_temp(text: str | None) -> str:
    """A one-line 'Cone 6 ~ 1225 degC (2237 degF)' summary, or a plain refusal."""
    key = normalize_cone(text)
    if key is None:
        return "Cone not recognized"
    celsius = CONE_TEMPERATURES[key]
    return (
        f"Cone {key} is about {celsius:.0f} \u00b0C "
        f"({celsius_to_fahrenheit(celsius):.0f} \u00b0F) at 108 \u00b0F/hr"
    )


def format_temperature(celsius: float) -> str:
    """Both scales for a temperature the user typed or measured."""
    return f"{celsius:.0f} \u00b0C ({celsius_to_fahrenheit(celsius):.0f} \u00b0F)"

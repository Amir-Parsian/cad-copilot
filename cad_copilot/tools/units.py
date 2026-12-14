"""Units: reading lengths written with a unit, inch formatting, and exact text for FreeCAD Quantities.

FreeCAD and every tool work in millimetres.

- Input: the registry uses :func:`parse_quantity` so a number argument may also be written with a
  unit ("0.25 in" becomes 6.35; also '1/4 in', '1 1/4"', '6 mm', '2.5 cm'); the hole tool and the
  drawings use :func:`fmt_inch` to print inch dimensions the ASME Y14.5 way (".201", "1.031").
- Output: FreeCAD's ``Quantity.UserString`` (and ``str()`` of a Quantity on some versions) follows the
  user's unit schema and decimals preferences: 3.175 mm reads back as "3.18 mm", or "0.12 in" with an
  imperial schema. Values reported to the model must be the real ones, so :func:`quantity_text` and
  :func:`exact_number` write them in FreeCAD's internal units (mm, mm^2, mm^3, deg, kg, s) or a fixed
  SI unit for derived quantities (N, MPa, kg/m^3, ...), with up to ten significant digits and no
  trailing zeros.

Standard library only, no FreeCAD (a Quantity is only read through its attributes).
"""

from __future__ import annotations

import math
import re
from typing import Any, Optional, Tuple

MM_PER_INCH = 25.4

# unit -> millimetres
LENGTH_UNITS = {
    "mm": 1.0, "millimeter": 1.0, "millimeters": 1.0, "millimetre": 1.0, "millimetres": 1.0,
    "cm": 10.0, "m": 1000.0, "um": 0.001, "µm": 0.001, "micron": 0.001, "microns": 0.001,
    "in": MM_PER_INCH, "inch": MM_PER_INCH, "inches": MM_PER_INCH, '"': MM_PER_INCH, "''": MM_PER_INCH,
    "ft": 304.8, "foot": 304.8, "feet": 304.8, "'": 304.8,
    "thou": 0.0254, "mil": 0.0254, "mils": 0.0254,
}
ANGLE_UNITS = {"deg": 1.0, "degree": 1.0, "degrees": 1.0, "°": 1.0}

_NUMBER = r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?"
# 1/4, 1 1/4, 1-1/4 (mixed numbers), or a decimal number
_VALUE = re.compile(r"^(?:(?P<whole>\d+)[\s-]+)?(?P<num>\d+)\s*/\s*(?P<den>\d+)$|^(?P<dec>%s)$" % _NUMBER)
_SPLIT = re.compile(r"^(?P<value>.*?)\s*(?P<unit>[a-zA-Zµ°\"']*)$")


def parse_number(text: str) -> Tuple[float, bool]:
    """'0.25' -> (0.25, False); '1/4', '1 1/4', '1-1/4' -> (value, True: it was a fraction)."""
    s = str(text).strip()
    m = _VALUE.match(s)
    if not m:
        raise ValueError("not a number: %r" % text)
    if m.group("dec") is not None:
        return float(m.group("dec")), False
    den = int(m.group("den"))
    if den == 0:
        raise ValueError("division by zero in %r" % text)
    whole = int(m.group("whole") or 0)
    return whole + int(m.group("num")) / float(den), True


def split_unit(text: str) -> Tuple[str, str]:
    """'0.25 in' -> ('0.25', 'in'); '1/4"' -> ('1/4', '"'); '6' -> ('6', '')."""
    s = str(text).strip()
    m = _SPLIT.match(s)
    if not m:  # pragma: no cover - the pattern matches every string
        return s, ""
    return m.group("value").strip(), m.group("unit").strip().lower()


def parse_quantity(text: str) -> Tuple[float, Optional[str]]:
    """A number with an optional unit: (value, kind).

    Lengths come back in millimetres with kind 'length', angles in degrees with kind 'angle', plain
    numbers with kind None. A bare fraction ('1/4') is refused: in a millimetre field it is almost
    always meant as inches, so the unit must be written ('1/4 in').
    """
    value_text, unit = split_unit(text)
    if not value_text:
        raise ValueError("no number in %r" % text)
    value, fraction = parse_number(value_text)
    if not unit:
        if fraction:
            raise ValueError("%r has no unit; write '%s in' for inches or a decimal number of millimetres"
                             % (str(text).strip(), value_text))
        return value, None
    if unit in LENGTH_UNITS:
        return value * LENGTH_UNITS[unit], "length"
    if unit in ANGLE_UNITS:
        return value * ANGLE_UNITS[unit], "angle"
    if unit in ("rad", "radian", "radians"):
        return math.degrees(value), "angle"
    raise ValueError("unknown unit %r in %r; use mm, cm, m, in or ft" % (unit, str(text).strip()))


def parse_length(text, default_unit: str = "mm") -> float:
    """A length in millimetres from a number (in ``default_unit``) or a string with a unit."""
    if isinstance(text, (int, float)) and not isinstance(text, bool):
        return float(text) * LENGTH_UNITS[default_unit]
    value_text, unit = split_unit(str(text))
    if not unit:
        value, _fraction = parse_number(value_text)
        return value * LENGTH_UNITS[default_unit]
    value, kind = parse_quantity(text)
    if kind != "length":
        raise ValueError("%r is not a length" % str(text).strip())
    return value


def to_inch(mm: float) -> float:
    return float(mm) / MM_PER_INCH


def fmt_inch(inches: float, places: int = 3) -> str:
    """Decimal inches the ASME Y14.5 way: no leading zero below 1, trailing zeros to ``places``:
    0.201 -> '.201', 0.5 (places 2) -> '.50', 1.03125 -> '1.031'."""
    text = "%.*f" % (places, float(inches))
    if text.startswith("0."):
        text = text[1:]
    elif text.startswith("-0."):
        text = "-" + text[2:]
    return text


def fmt_inch_auto(inches: float, places: int = 2, max_places: int = 3) -> str:
    """Like :func:`fmt_inch` with ``places``, or more places (up to ``max_places``) when the value needs them
    (.375 stays .375; .38 stays .38; .5 is .50)."""
    p = places
    while p < max_places and abs(round(inches, p) - inches) > 0.5 * 10 ** -(max_places + 1):
        p += 1
    return fmt_inch(inches, p)


# ---- exact text for numbers and FreeCAD Quantities (what tools report to the model) ----

SIGNIFICANT_DIGITS = 10

# Unit.Type -> unit the value is reported in (a unit string FreeCAD's getValueAs accepts).
# Types not listed are reported in internal units, with the unit FreeCAD prints for them.
REPORT_UNITS = {
    "Length": "mm",
    "Distance": "mm",
    "Area": "mm^2",
    "Volume": "mm^3",
    "Angle": "deg",
    "Mass": "kg",
    "TimeSpan": "s",
    "Density": "kg/m^3",
    "Force": "N",
    "Pressure": "MPa",
    "Stress": "MPa",
    "YoungsModulus": "MPa",
    "ShearModulus": "MPa",
    "UltimateTensileStrength": "MPa",
    "YieldStrength": "MPa",
    "CompressiveStrength": "MPa",
    "Velocity": "mm/s",
    "Acceleration": "mm/s^2",
    "Frequency": "Hz",
    "Temperature": "K",
    "Power": "W",
    "Work": "J",
    "Moment": "N*m",
}

_UNIT_TEXT = re.compile(r"Unit:\s*(.*?)\s*\(")


def exact_number(x: Any) -> str:
    """``x`` with up to ten significant digits and no trailing zeros: 3.175 -> "3.175", 25.0 -> "25"."""
    x = float(x)
    if not math.isfinite(x):
        return str(x)
    text = "%.*g" % (SIGNIFICANT_DIGITS, x)
    return "0" if text == "-0" else text


def _unit_text(unit: Any) -> str:
    """The unit FreeCAD prints for ``unit`` ("mm*kg/s^2"), without its signature and type."""
    text = str(unit)
    m = _UNIT_TEXT.match(text)
    return (m.group(1) if m else text).strip()


def quantity_text(q: Any) -> str:
    """A FreeCAD Quantity as exact text in fixed units ("3.175 mm", "45 deg", "7850 kg/m^3"),
    whatever the user's unit schema and decimals preferences are."""
    try:
        value = float(q.Value)
    except Exception:
        return str(q)
    unit = getattr(q, "Unit", None)
    utype = str(getattr(unit, "Type", "") or "")
    target = REPORT_UNITS.get(utype)
    if target:
        if target in ("mm", "mm^2", "mm^3", "deg", "kg", "s"):  # FreeCAD's internal units: no conversion
            return "%s %s" % (exact_number(value), target)
        try:
            return "%s %s" % (exact_number(float(q.getValueAs(target))), target)
        except Exception:
            pass
    text = _unit_text(unit) if unit is not None else ""
    return "%s %s" % (exact_number(value), text) if text else exact_number(value)

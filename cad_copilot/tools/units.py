"""Exact, schema-independent text for numbers and FreeCAD Quantities.

FreeCAD's ``Quantity.UserString`` (and ``str()`` of a Quantity on some versions) follows the user's
unit schema and decimals preferences: 3.175 mm reads back as "3.18 mm", or "0.12 in" with an
imperial schema. Values reported to the model must be the real ones, so they are written here in
FreeCAD's internal units (mm, mm^2, mm^3, deg, kg, s) or a fixed SI unit for derived quantities
(N, MPa, kg/m^3, ...), with up to ten significant digits and no trailing zeros.
"""

from __future__ import annotations

import math
import re
from typing import Any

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

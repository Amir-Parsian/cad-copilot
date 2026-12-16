"""Property values typed as text: "12", "12 mm", "0.5 in", "30 deg", "Yes", "(1, 2, 3) mm", "+Z",
"(10, 0, 5) mm, 30° about +Z", "=Params.thickness".

The Properties panel and the ``set_property`` tool take every value as text, so one parser serves
the page, the copilot and MCP clients alike. It is plain Python (no FreeCAD) and returns numbers in
the model's units, millimetres and degrees; :mod:`property_edit` applies them to FreeCAD objects.
The text the page puts in an editor (:func:`edit_text`) parses back to the same value.
"""

from __future__ import annotations

import json
import math
import re
from typing import Any, Dict, List, Optional, Tuple

#: millimetres per unit
LENGTH_UNITS = {
    "nm": 1e-6, "um": 1e-3, "µm": 1e-3, "μm": 1e-3, "mm": 1.0, "cm": 10.0, "dm": 100.0, "m": 1000.0,
    "km": 1e6, "in": 25.4, "inch": 25.4, "inches": 25.4, '"': 25.4, "ft": 304.8, "foot": 304.8,
    "feet": 304.8, "'": 304.8, "thou": 0.0254, "mil": 0.0254, "mils": 0.0254, "yd": 914.4,
}
#: degrees per unit
ANGLE_UNITS = {
    "deg": 1.0, "°": 1.0, "degree": 1.0, "degrees": 1.0, "rad": 180.0 / math.pi, "radian": 180.0 / math.pi,
    "radians": 180.0 / math.pi, "gon": 0.9, "grad": 0.9, "turn": 360.0, "turns": 360.0,
}
UNIT_KINDS = {"length": LENGTH_UNITS, "angle": ANGLE_UNITS}
TRUE_WORDS = {"true", "yes", "on", "1", "y", "checked"}
FALSE_WORDS = {"false", "no", "off", "0", "n", "unchecked"}
MAX_TEXT = 1000

_NUMBER = r"[-+]?(?:\d+(?:[.,]\d*)?|[.,]\d+)(?:[eE][-+]?\d+)?"
_SCALAR = re.compile(r"^\s*(%s)\s*([^\d\s.,+-][^\s]*)?\s*$" % _NUMBER)
_AXES = {"x": (1.0, 0.0, 0.0), "y": (0.0, 1.0, 0.0), "z": (0.0, 0.0, 1.0)}


class BadValue(ValueError):
    """A value that does not fit the property; the message says what was expected."""


def _number(text: str) -> float:
    t = text.strip()
    if t.count(",") == 1 and "." not in t:  # a decimal comma: "2,5"
        t = t.replace(",", ".")
    try:
        x = float(t)
    except ValueError:
        raise BadValue("%r is not a number" % text)
    if not math.isfinite(x):
        raise BadValue("%r is not a finite number" % text)
    return x


def parse_number(text: Any) -> float:
    """A plain number ("2.5", "2,5", "1e3")."""
    if isinstance(text, bool):
        raise BadValue("expected a number, got %r" % text)
    if isinstance(text, (int, float)):
        return _number(repr(float(text)))
    return _number(str(text))


def parse_quantity(text: Any, kind: str = "length") -> float:
    """A length in mm or an angle in degrees from "12", "12 mm", "0.5 in", "30 deg", "30°", "1.2 rad".

    A number without a unit is in mm (lengths) or degrees (angles), as everywhere in the model."""
    if isinstance(text, (int, float)) and not isinstance(text, bool):
        return parse_number(text)
    s = str(text).strip()
    if not s:
        raise BadValue("enter a value")
    units = UNIT_KINDS[kind]
    m = _SCALAR.match(s)
    if not m:
        raise BadValue("%r is not a %s (write it like %s)" % (s, kind, _EXAMPLES[kind]))
    value = _number(m.group(1))
    unit = (m.group(2) or "").strip()
    if not unit:
        return value
    factor = units.get(unit) if unit in units else units.get(unit.lower())
    if factor is None:
        other = [k for k, table in UNIT_KINDS.items() if k != kind and (unit in table or unit.lower() in table)]
        if other:
            raise BadValue("%r is %s %s, but this property is %s %s" % (s, _article(other[0]), other[0], _article(kind), kind))
        raise BadValue("unknown unit %r for %s %s (use %s)" % (unit, _article(kind), kind, _UNIT_HINT[kind]))
    return value * factor


_EXAMPLES = {"length": '"12", "12 mm" or "0.5 in"', "angle": '"30", "30 deg" or "0.5 rad"'}
_UNIT_HINT = {"length": "mm, cm, m, in or ft", "angle": "deg or rad"}


def _article(word: str) -> str:
    return "an" if word[:1] in "aeiou" else "a"


def parse_bool(text: Any) -> bool:
    if isinstance(text, bool):
        return text
    s = str(text).strip().lower()
    if s in TRUE_WORDS:
        return True
    if s in FALSE_WORDS:
        return False
    raise BadValue("expected yes or no (true or false), got %r" % text)


def parse_integer(text: Any) -> int:
    x = parse_number(text)
    if not float(x).is_integer():
        raise BadValue("expected a whole number, got %r" % text)
    return int(x)


def parse_percent(text: Any) -> int:
    s = str(text).strip()
    if s.endswith("%"):
        s = s[:-1]
    x = parse_integer(s)
    if not 0 <= x <= 100:
        raise BadValue("expected a percentage from 0 to 100, got %r" % text)
    return x


def _split_components(body: str) -> List[str]:
    parts = [p for p in re.split(r"\s*[,;]\s*|\s+(?=[-+]?[\d.])", body.strip()) if p != ""]
    return parts


def parse_direction(text: Any) -> Tuple[float, float, float]:
    """A direction: "+Z", "-x", "(0, 0, 1)", "[0, 1, 0]" (not normalised; must not be zero)."""
    s = str(text).strip()
    m = re.match(r"^([-+]?)\s*([xyzXYZ])$", s)
    if m:
        sign = -1.0 if m.group(1) == "-" else 1.0
        return tuple(sign * c for c in _AXES[m.group(2).lower()])  # type: ignore[return-value]
    v = parse_vector(s, kind="number")
    if sum(c * c for c in v) < 1e-24:
        raise BadValue("a direction must not be zero")
    return v


def parse_vector(text: Any, kind: str = "length") -> Tuple[float, float, float]:
    """Three values: "(1, 2, 3)", "(1, 2, 3) mm", "[1, 2, 3]", "1 2 3", "(1 mm, 0.5 in, 0)"."""
    if isinstance(text, (list, tuple)):
        items = list(text)
    else:
        s = str(text).strip()
        if s.startswith("[") or s.startswith("{"):
            try:
                parsed = json.loads(s)
            except ValueError:
                parsed = None
            if isinstance(parsed, dict):
                parsed = [parsed.get(k, 0) for k in ("x", "y", "z")]
            if isinstance(parsed, list):
                return parse_vector(parsed, kind)
        unit = ""
        m = re.match(r"^\(?\s*(.*?)\s*\)\s*([^\d\s()]+)?\s*$", s) if "(" in s else None
        if m:
            s, unit = m.group(1), (m.group(2) or "").strip()
        items = _split_components(s)
        if unit:
            items = [str(p) + " " + unit if not re.search(r"[^\d\s.,eE+-]", str(p)) else p for p in items]
    if len(items) != 3:
        raise BadValue("expected three values like (1, 2, 3), got %r" % (text,))
    if kind == "number":
        return tuple(parse_number(p) for p in items)  # type: ignore[return-value]
    return tuple(parse_quantity(p, kind) for p in items)  # type: ignore[return-value]


def parse_placement(text: Any) -> Dict[str, Any]:
    """A placement as the Properties panel writes it: "(10, 0, 5) mm" or "(10, 0, 5) mm, 30° about +Z"
    (also "... 30 deg about (0, 0, 1)"), or JSON {"position": [x, y, z], "rotation_axis": [...],
    "rotation_angle": deg}. Returns {"position", "axis", "angle"}; no rotation is angle 0 about +Z."""
    s = str(text).strip()
    if s.startswith("{"):
        try:
            d = json.loads(s)
        except ValueError:
            raise BadValue("the placement is not valid JSON")
        if not isinstance(d, dict):
            raise BadValue('expected {"position": [x, y, z], "rotation_axis": [x, y, z], "rotation_angle": deg}')
        pos = parse_vector(d.get("position") or [0, 0, 0])
        axis = parse_direction(json.dumps(d.get("rotation_axis") or d.get("axis") or [0, 0, 1]))
        angle = parse_quantity(d.get("rotation_angle", d.get("angle", 0)) or 0, "angle")
        return {"position": pos, "axis": axis, "angle": angle}
    if "(" not in s:
        return {"position": parse_vector(s), "axis": (0.0, 0.0, 1.0), "angle": 0.0}
    m = re.match(r"^(?P<pos>.*?\))\s*(?P<unit>[^\d\s(),]+)?\s*(?:[,;]\s*(?P<rot>.+))?$", s)
    if not m:
        raise BadValue('write a placement like "(10, 0, 5) mm" or "(10, 0, 5) mm, 30° about +Z"')
    pos = parse_vector(m.group("pos") + (" " + m.group("unit") if m.group("unit") else ""))
    angle, axis = 0.0, (0.0, 0.0, 1.0)
    rot = (m.group("rot") or "").strip()
    if rot and rot.lower() not in ("none", "no rotation"):
        r = re.match(r"^(?P<angle>.+?)\s+(?:about|around)\s+(?P<axis>.+)$", rot, re.IGNORECASE)
        if not r:
            raise BadValue('write the rotation like "30° about +Z" or "30 deg about (0, 0, 1)"')
        angle = parse_quantity(r.group("angle"), "angle")
        axis = parse_direction(r.group("axis"))
    return {"position": pos, "axis": axis, "angle": angle}


def expression_of(text: Any) -> Optional[str]:
    """The expression in "=Params.thickness" (None when the text is a plain value)."""
    s = str(text).strip()
    if not s.startswith("="):
        return None
    expr = s[1:].strip()
    if not expr:
        raise BadValue("write an expression after '=', for example =Params.thickness * 2")
    if len(expr) > MAX_TEXT or "\n" in expr or "\r" in expr:
        raise BadValue("an expression is one line of at most %d characters" % MAX_TEXT)
    return expr


# ----------------------------------------------------------------------
# property types -> kinds of editor, and the text an editor starts with
# ----------------------------------------------------------------------

_KINDS = {
    "length": ("Length", "Distance", "LengthConstraint"),
    "angle": ("Angle", "AngleConstraint"),
    "quantity": ("Quantity", "QuantityConstraint", "Area", "Volume", "Mass", "Speed", "Acceleration", "Force",
                 "Pressure", "Frequency", "Stiffness", "Density", "Temperature", "Time", "Power", "Work"),
    "number": ("Float", "FloatConstraint", "Precision"),
    "integer": ("Integer", "IntegerConstraint"),
    "percent": ("Percent",),
    "bool": ("Bool",),
    "enum": ("Enumeration",),
    "text": ("String", "Font"),
    "vector": ("Vector", "VectorDistance", "Position", "Move"),
    "direction": ("Direction",),
    "placement": ("Placement",),
}
_KIND_OF = {"App::Property" + t: k for k, types in _KINDS.items() for t in types}


def edit_kind(ptype: str) -> Optional[str]:
    """The editor for a FreeCAD property type, or None when the panel cannot edit it (links, shapes, ...)."""
    return _KIND_OF.get(ptype)


def fmt(x: float) -> str:
    """A number that reads back exactly enough: up to 12 significant digits, no trailing zeros, no -0."""
    x = float(x)
    if abs(x) < 1e-12:
        return "0"
    text = "%.12g" % x
    if "e" in text:
        mant, exp = text.split("e")
        if "." in mant:
            mant = mant.rstrip("0").rstrip(".")
        return "%se%d" % (mant, int(exp))
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text


def direction_text(v: Tuple[float, float, float]) -> str:
    n = math.sqrt(sum(c * c for c in v)) or 1.0
    c = [x / n for x in v]
    for i, axis in enumerate("XYZ"):
        if abs(abs(c[i]) - 1.0) < 1e-9:
            return ("+" if c[i] > 0 else "-") + axis
    return "(%s)" % ", ".join(fmt(x) for x in v)


def vector_text(v: Tuple[float, float, float], unit: str = "mm") -> str:
    return "(%s)%s" % (", ".join(fmt(x) for x in v), " " + unit if unit else "")


def placement_text(position: Tuple[float, float, float], axis: Tuple[float, float, float], angle_deg: float) -> str:
    text = vector_text(position)
    if abs(angle_deg) < 1e-12:
        return text
    return "%s, %s° about %s" % (text, fmt(angle_deg), direction_text(axis))


def parse(kind: str, text: Any) -> Any:
    """Parse ``text`` for an editor ``kind`` (see :func:`edit_kind`); ``quantity`` and ``enum`` are
    checked where the property is known, so they come back as stripped text."""
    if kind == "length":
        return parse_quantity(text, "length")
    if kind == "angle":
        return parse_quantity(text, "angle")
    if kind == "number":
        return parse_number(text)
    if kind == "integer":
        return parse_integer(text)
    if kind == "percent":
        return parse_percent(text)
    if kind == "bool":
        return parse_bool(text)
    if kind == "vector":
        return parse_vector(text)
    if kind == "direction":
        return parse_direction(text)
    if kind == "placement":
        return parse_placement(text)
    s = str(text)
    if kind == "text":
        if len(s) > MAX_TEXT:
            raise BadValue("the text is longer than %d characters" % MAX_TEXT)
        return s
    s = s.strip()
    if not s:
        raise BadValue("enter a value")
    return s

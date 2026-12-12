"""Setting one property of a FreeCAD object from text, as the Properties panel and ``set_property`` do.

A property is named by a path: ``Length``, ``Label``, ``Placement``, ``Placement.Base.x``,
``Placement.Rotation.Angle``, ``AttachmentOffset.Base.z``, a vector's ``Offset.x``, or a sketch
dimension ``Constraints.width`` (by its name) or ``Constraints[5]`` (by its index, from 0). The value is
text that :mod:`values` parses with units ("12", "0.5 in", "30 deg", "Yes", "(1, 2, 3) mm"); text that
starts with "=" binds the property to an expression instead, and a plain value removes an expression
that drove the property, as typing a number does in FreeCAD's property view.

Properties FreeCAD shows as read-only stay read-only: a feature's placement inside a Body, a Pad's
second length while it has one side, a reference dimension. The message says why and what to change.

:func:`edit_info` tells the page which editor a property gets and the text it starts with; it only
reads attributes, so it works on the duck-typed objects of the unit tests too.
"""

from __future__ import annotations

import math
import re
from typing import Any, Dict, List, Optional, Tuple

from . import values as V
from .registry import ToolError

# types nobody sets from text: shapes, data blocks, Python proxies
NOT_SETTABLE = (
    "Part::PropertyPartShape", "Mesh::PropertyMeshKernel", "Points::PropertyPointKernel",
    "Part::PropertyGeometryList", "Sketcher::PropertyConstraintList", "App::PropertyPythonObject",
    "App::PropertyExpressionEngine", "Part::PropertyShapeHistory", "Spreadsheet::PropertySheet",
)
NOT_SETTABLE_NAMES = ("ExpressionEngine", "Proxy", "Shape", "_Body", "Group", "Origin")
DIMENSIONAL = ("Distance", "DistanceX", "DistanceY", "Radius", "Diameter", "Angle")
CONSTRAINT_LABELS = {
    "Distance": "Distance", "DistanceX": "Horizontal distance", "DistanceY": "Vertical distance",
    "Radius": "Radius", "Diameter": "Diameter", "Angle": "Angle",
}
_CONSTRAINT_PATH = re.compile(r"^\.?Constraints(?:\.(?P<name>[A-Za-z_][\w]*)|\[(?P<index>\d+)\])$")
_PLACEMENT_SUBS = {
    "base": ("vector", None), "base.x": ("length", 0), "base.y": ("length", 1), "base.z": ("length", 2),
    "rotation.angle": ("angle", None), "rotation.axis": ("direction", None),
    "position": ("vector", None), "angle": ("angle", None), "axis": ("direction", None),
}
_VECTOR_SUBS = {"x": 0, "y": 1, "z": 2}


# ----------------------------------------------------------------------
# reading: which editor a property gets
# ----------------------------------------------------------------------

def _mode(obj: Any, prop: str) -> List[str]:
    out: List[str] = []
    try:
        out.extend(str(m) for m in (obj.getEditorMode(prop) or []))
    except Exception:
        pass
    try:
        out.extend(str(m) for m in (obj.getPropertyStatus(prop) or []) if isinstance(m, str))
    except Exception:
        pass
    return out


def is_read_only(obj: Any, prop: str) -> bool:
    mode = _mode(obj, prop)
    return "ReadOnly" in mode or "Immutable" in mode


def enum_options(obj: Any, prop: str) -> List[str]:
    """The choices of an enumeration, without the obsolete ones FreeCAD keeps for old files ("?TwoLengths")."""
    try:
        return [str(o) for o in (obj.getEnumerationsOfProperty(prop) or []) if not str(o).startswith("?")]
    except Exception:
        return []


def _xyz(v: Any) -> Tuple[float, float, float]:
    if isinstance(v, (list, tuple)):
        return float(v[0]), float(v[1]), float(v[2])
    return float(v.x), float(v.y), float(v.z)


def quantity_text(q: Any, kind: str) -> str:
    value = float(getattr(q, "Value", q))
    if kind == "length":
        return "%s mm" % V.fmt(value)
    if kind == "angle":
        return "%s°" % V.fmt(value)
    try:
        _text, factor, unit = q.getUserPreferred()
        return ("%s %s" % (V.fmt(value / float(factor)), unit)).strip()
    except Exception:
        return V.fmt(value)


def value_text(kind: str, value: Any) -> str:
    """The text an editor of ``kind`` starts with; it parses back to ``value``."""
    if kind in ("length", "angle", "quantity"):
        return quantity_text(value, kind)
    if kind == "number":
        return V.fmt(float(value))
    if kind in ("integer",):
        return str(int(value))
    if kind == "percent":
        return "%d %%" % int(value)
    if kind == "bool":
        return "Yes" if value else "No"
    if kind == "vector":
        return V.vector_text(_xyz(value))
    if kind == "direction":
        return V.direction_text(_xyz(value))
    if kind == "placement":
        rot = value.Rotation
        return V.placement_text(_xyz(value.Base), _xyz(rot.Axis), math.degrees(float(rot.Angle)))
    return "" if value is None else str(value)


def edit_info(obj: Any, prop: str, ptype: str, value: Any) -> Optional[Dict[str, Any]]:
    """{"kind", "value", "options"?} for the Properties panel's editor, or None (read-only or a type
    the panel does not edit, such as links: those change with their own commands)."""
    kind = V.edit_kind(ptype)
    if kind is None or prop in NOT_SETTABLE_NAMES or is_read_only(obj, prop):
        return None
    try:
        info: Dict[str, Any] = {"kind": kind, "value": value_text(kind, value)}
    except Exception:
        return None
    if kind == "enum":
        info["options"] = enum_options(obj, prop)
        if not info["options"]:
            return None
    return info


def constraint_rows(sketch: Any) -> List[Dict[str, Any]]:
    """The sketch's dimensions: [{index, name, path, label, kind, value (mm or deg), driving}]."""
    out = []
    for i, c in enumerate(list(getattr(sketch, "Constraints", None) or [])):
        ctype = str(getattr(c, "Type", ""))
        if ctype not in DIMENSIONAL:
            continue
        name = str(getattr(c, "Name", "") or "")
        kind = "angle" if ctype == "Angle" else "length"
        raw = float(getattr(c, "Value", 0.0))
        value = math.degrees(raw) if kind == "angle" else raw
        out.append({
            "index": i, "name": name, "path": "Constraints.%s" % name if name else "Constraints[%d]" % i,
            "label": CONSTRAINT_LABELS.get(ctype, ctype), "type": ctype, "kind": kind, "value": value,
            "driving": bool(getattr(c, "Driving", True)),
        })
    return out


# ----------------------------------------------------------------------
# paths
# ----------------------------------------------------------------------

def _norm(path: str) -> str:
    return path.strip().lstrip(".")


def resolve(obj: Any, path: str) -> Tuple[str, str]:
    """(property, sub-path) for a path such as "length", "Placement.Base.x" or "Constraints[3]"."""
    p = _norm(path)
    if not p:
        raise ToolError("name the property to set")
    if p.lower() == "description":
        p = "Label2"
    props = list(getattr(obj, "PropertiesList", None) or [])
    head, sep, sub = p.partition(".")
    if "[" in head:
        head, bracket = head.split("[", 1)
        sub = "[" + bracket + (sep + sub if sep else "")
    if head not in props:
        close = [x for x in props if x.lower() == head.lower()]
        if not close:
            shown = [x for x in props if x not in NOT_SETTABLE_NAMES][:60]
            raise ToolError("%s has no property %r. Properties: %s" % (obj.Name, head, ", ".join(shown)))
        head = close[0]
    return head, sub


def _constraint(sketch: Any, sub: str) -> Tuple[int, Any]:
    m = _CONSTRAINT_PATH.match("Constraints" + (sub if sub.startswith("[") or not sub else "." + sub))
    if not m:
        raise ToolError("name a sketch dimension as Constraints.<name> or Constraints[<index>] (from 0)")
    cons = list(sketch.Constraints)
    if m.group("index") is not None:
        i = int(m.group("index"))
        if i >= len(cons):
            raise ToolError("%s has no constraint %d (it has %d, numbered from 0)" % (sketch.Label, i, len(cons)))
    else:
        names = [str(getattr(c, "Name", "") or "") for c in cons]
        if m.group("name") not in names:
            named = [n for n in names if n]
            raise ToolError("%s has no constraint named %r%s" % (
                sketch.Label, m.group("name"), " (named ones: %s)" % ", ".join(named) if named else ""))
        i = names.index(m.group("name"))
    c = cons[i]
    if c.Type not in DIMENSIONAL:
        raise ToolError("constraint %d of %s is %s, which has no value" % (i, sketch.Label, c.Type))
    return i, c


def _constraint_paths(i: int, c: Any) -> List[str]:
    out = ["Constraints[%d]" % i]
    if getattr(c, "Name", ""):
        out.append("Constraints.%s" % c.Name)
    return out


def expressions(obj: Any) -> List[Tuple[str, str]]:
    try:
        return [(str(p), str(e)) for p, e in (getattr(obj, "ExpressionEngine", None) or [])]
    except Exception:
        return []


def expression_for(obj: Any, paths: List[str]) -> Optional[str]:
    wanted = {_norm(p) for p in paths}
    for p, e in expressions(obj):
        if _norm(p) in wanted:
            return e
    return None


def _clear_expressions(obj: Any, paths: List[str]) -> List[str]:
    """Remove the expressions on these paths, below them (Placement.Base.x under Placement) and above them."""
    cleared = []
    wanted = [_norm(p) for p in paths]
    for stored, _expr in expressions(obj):
        n = _norm(stored)
        hit = any(n == w or n.startswith(w + ".") or n.startswith(w + "[") or w.startswith(n + ".") for w in wanted)
        if hit:
            obj.setExpression(stored, None)
            cleared.append(n)
    return cleared


# ----------------------------------------------------------------------
# writing
# ----------------------------------------------------------------------

def read_only_reason(obj: Any, prop: str) -> str:
    if not is_read_only(obj, prop):
        return ""
    t = str(getattr(obj, "TypeId", ""))
    if prop == "Placement" and t.startswith("PartDesign::") and t != "PartDesign::Body":
        return "a feature's placement follows its Body: move the Body, or change the sketch's attachment"
    if prop == "Placement" and str(getattr(obj, "MapMode", "Deactivated")) != "Deactivated":
        return ("%s is attached (map mode %s): change Attachment Offset instead, or re-attach it with "
                "reattach_sketch" % (obj.Label, obj.MapMode))
    return "FreeCAD does not use it with the object's current settings (it shows it greyed out)"


def check_settable(obj: Any, prop: str) -> str:
    """The property's type; ToolError if it cannot be set at all."""
    try:
        ptype = str(obj.getTypeIdOfProperty(prop))
    except Exception:
        ptype = ""
    if prop in NOT_SETTABLE_NAMES or ptype in NOT_SETTABLE:
        raise ToolError("%s.%s (%s) cannot be set as a value" % (obj.Name, prop, ptype or "data"))
    reason = read_only_reason(obj, prop)
    if reason:
        raise ToolError("%s of %s is read-only: %s" % (prop, obj.Label, reason))
    return ptype


def set_property(ctx: Any, obj: Any, path: str, text: Any, legacy: Any = None) -> Dict[str, Any]:
    """Set ``obj``'s property at ``path`` from ``text`` (or bind it to "=expression").

    ``legacy(ptype, text)`` converts types this module has no editor for (links, colours, lists), as
    set_property always did. Returns {"object", "property", "value"?, "expression"?, "cleared_expressions"?}."""
    App = ctx.App
    prop, sub = resolve(obj, path)
    out: Dict[str, Any] = {"object": obj.Name, "property": prop + ("." + sub if sub and not sub.startswith("[") else sub)}
    try:
        expr = V.expression_of(text)
    except V.BadValue as exc:
        raise ToolError(str(exc))

    if prop == "Constraints" and str(getattr(obj, "TypeId", "")).startswith("Sketcher::"):
        i, c = _constraint(obj, sub)
        paths = _constraint_paths(i, c)
        out["property"] = paths[-1]
        if not getattr(c, "Driving", True):
            raise ToolError("constraint %s of %s is a reference dimension, which is read-only (it measures; "
                            "make it driving with edit_sketch to set it)" % (paths[-1], obj.Label))
        if expr is not None:
            _bind(obj, paths[-1], expr)
            out["expression"] = expr
            return out
        kind = "angle" if c.Type == "Angle" else "length"
        value = _parse(kind, text)
        if c.Type in ("Radius", "Diameter") and value <= 0:
            raise ToolError("a %s must be greater than 0" % c.Type.lower())
        cleared = _clear_expressions(obj, paths)
        unit = "deg" if kind == "angle" else "mm"
        try:
            obj.setDatum(i, App.Units.Quantity("%s %s" % (repr(float(value)), unit)))
        except Exception as exc:
            raise ToolError("the sketch cannot be solved with %s = %s %s: %s" % (paths[-1], V.fmt(value), unit, exc))
        out["value"] = "%s %s" % (V.fmt(value), "°" if kind == "angle" else "mm")
        if cleared:
            out["cleared_expressions"] = cleared
        return out

    ptype = check_settable(obj, prop)
    full = prop + ("." + sub if sub else "")
    if expr is not None:
        if prop in ("Label", "Label2"):
            raise ToolError("a label cannot be an expression")
        _bind(obj, full, expr)
        out["expression"] = expr
        return out

    if prop in ("Label", "Label2"):
        new = str(text).strip()
        if prop == "Label" and not new:
            raise ToolError("a name cannot be empty")
        if len(new) > 200:
            raise ToolError("a name is at most 200 characters")
        setattr(obj, prop, new)
        out["value"] = str(getattr(obj, prop))
        return out

    kind = V.edit_kind(ptype)
    if sub:
        value = _set_sub(App, obj, prop, ptype, sub, text)
    elif kind is None:
        if legacy is None:
            raise ToolError("%s.%s (%s) cannot be set from text" % (obj.Name, prop, ptype))
        value = legacy(ptype, str(text))
        cleared = _clear_expressions(obj, [prop])
        _assign(obj, prop, value, ptype, text)
        out["value"] = _shown(obj, prop)
        if cleared:
            out["cleared_expressions"] = cleared
        return out
    else:
        value = _convert(App, obj, prop, ptype, kind, text)
    cleared = _clear_expressions(obj, [full])
    _assign(obj, prop, value, ptype, text)
    out["value"] = _shown(obj, prop)
    if cleared:
        out["cleared_expressions"] = cleared
    return out


def _parse(kind: str, text: Any) -> Any:
    try:
        return V.parse(kind, text)
    except V.BadValue as exc:
        raise ToolError(str(exc))


def _bind(obj: Any, path: str, expr: str) -> None:
    try:
        obj.setExpression(path, expr)
    except Exception as exc:
        raise ToolError("invalid expression %r for %s.%s: %s" % (expr, obj.Name, path, exc))


def _convert(App: Any, obj: Any, prop: str, ptype: str, kind: str, text: Any) -> Any:
    if kind == "quantity":
        return _quantity(App, obj, prop, text)
    if kind == "enum":
        options = enum_options(obj, prop)
        s = str(text).strip()
        everything = []
        try:
            everything = [str(o) for o in obj.getEnumerationsOfProperty(prop)]
        except Exception:
            pass
        for o in everything:
            if o == s or o.lower() == s.lower() or o.lstrip("?").lower() == s.lower():
                return o
        raise ToolError("%s must be one of %s, not %r" % (prop, ", ".join(options), s))
    value = _parse(kind, text)
    if kind in ("length",) and ptype in ("App::PropertyLength", "App::PropertyLengthConstraint") and value < 0:
        raise ToolError("%s is a length, which cannot be negative" % prop)
    if kind == "vector":
        return App.Vector(*value)
    if kind == "direction":
        return App.Vector(*value)
    if kind == "placement":
        return App.Placement(App.Vector(*value["position"]), App.Rotation(App.Vector(*value["axis"]), value["angle"]))
    return value


def _quantity(App: Any, obj: Any, prop: str, text: Any) -> Any:
    s = str(text).strip()
    current = getattr(obj, prop)
    try:
        return float(V.parse_number(s))  # in the property's own unit
    except V.BadValue:
        pass
    try:
        q = App.Units.Quantity(s)
    except Exception as exc:
        raise ToolError("%r is not a quantity: %s" % (s, exc))
    want = getattr(getattr(current, "Unit", None), "Type", "")
    got = getattr(q.Unit, "Type", "")
    if want and got != want:
        raise ToolError("%s is %s %s, but %r is %s" % (prop, V._article(want.lower()), want.lower(), s,
                                                         ("%s %s" % (V._article(got.lower()), got.lower())) if got else "a plain number"))
    return q


def _set_sub(App: Any, obj: Any, prop: str, ptype: str, sub: str, text: Any) -> Any:
    """A changed copy of a placement or vector property with one part set."""
    current = getattr(obj, prop)
    s = sub.lower()
    if ptype == "App::PropertyPlacement":
        if s not in _PLACEMENT_SUBS:
            raise ToolError("a placement's parts are Base, Base.x, Base.y, Base.z, Rotation.Angle and Rotation.Axis")
        kind, index = _PLACEMENT_SUBS[s]
        value = _parse(kind, text)
        pl = App.Placement(current)
        if s in ("base", "position"):
            pl.Base = App.Vector(*value)
        elif index is not None:
            base = pl.Base
            parts = [base.x, base.y, base.z]
            parts[index] = value
            pl.Base = App.Vector(*parts)
        elif s in ("rotation.angle", "angle"):
            axis = pl.Rotation.Axis
            pl.Rotation = App.Rotation(axis, value)
        else:
            angle = math.degrees(pl.Rotation.Angle)
            pl.Rotation = App.Rotation(App.Vector(*value), angle)
        return pl
    if V.edit_kind(ptype) in ("vector", "direction") and s in _VECTOR_SUBS:
        value = _parse("length", text)
        parts = list(_xyz(current))
        parts[_VECTOR_SUBS[s]] = value
        return App.Vector(*parts)
    raise ToolError("%s.%s is not a part of %s that can be set" % (prop, sub, obj.Label))


def _assign(obj: Any, prop: str, value: Any, ptype: str, text: Any) -> None:
    try:
        setattr(obj, prop, value)
    except Exception as exc:
        raise ToolError("could not set %s.%s to %r: %s" % (obj.Name, prop, str(text)[:200], exc))
    if ptype in ("App::PropertyIntegerConstraint", "App::PropertyFloatConstraint") and isinstance(value, (int, float)):
        now = getattr(obj, prop)
        if abs(float(now) - float(value)) > 1e-9:
            raise ToolError("%s must stay within its limits; FreeCAD would make %s %s" % (prop, V.fmt(value), V.fmt(now)))


def _shown(obj: Any, prop: str) -> str:
    try:
        ptype = str(obj.getTypeIdOfProperty(prop))
    except Exception:
        ptype = ""
    kind = V.edit_kind(ptype)
    value = getattr(obj, prop)
    if kind is not None:
        try:
            return value_text(kind, value)
        except Exception:
            pass
    if hasattr(value, "Name") and hasattr(value, "TypeId"):
        return str(value.Name)
    return str(value)[:300]

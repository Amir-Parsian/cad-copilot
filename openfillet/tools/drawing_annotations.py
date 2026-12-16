"""Drawing annotations without FreeCAD: tolerances on dimensions, centre marks and centre lines,
bolt circles, detail-view outlines, item balloons, the parts list and general notes.

Everything is drawn onto a :class:`drawing_sheet.Canvas` in sheet millimetres (Y up) on its own DXF
layer, so the SVG, PDF and DXF writers produce the same sheet. :mod:`drawing_pages` finds the
geometry (with FreeCAD) and calls these functions; the formatting rules live here so they can be
unit-tested.

Standards followed: ISO 129-1 and ISO 14405-1 (tolerance indication), ISO 286 (fits, tables in
:mod:`standards`), ISO 128-2/-3 (line types: centre lines are thin long-dashed dotted, extending a
short distance beyond the feature), ISO 6433 (item references: balloons with leaders ending in a dot),
ISO 7573 (parts list above the title block, header at the bottom, items numbered upwards).
"""

from __future__ import annotations

import math
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

from . import drawing_sheet as sheet
from . import standards
from .drawing_sheet import Canvas, Label, Point, Rect

# ----------------------------------------------------------------------
# tolerances
# ----------------------------------------------------------------------

TOLERANCE_KINDS = ("symmetric", "deviation", "limits", "fit", "basic", "none")
MAX_DECIMALS = 4


def _dec(v: float) -> int:
    """Decimals needed to write ``v`` (at most MAX_DECIMALS)."""
    text = ("%." + str(MAX_DECIMALS) + "f") % abs(v)
    text = text.rstrip("0")
    return len(text.split(".")[1]) if "." in text else 0


def _fmt(v: float, decimals: int, sign: bool = False) -> str:
    if abs(v) < 0.5 * 10 ** -MAX_DECIMALS:
        return "0"  # ISO 129-1: a zero deviation is written without a sign
    text = ("%." + str(decimals) + "f") % v
    return ("+" + text) if sign and v > 0 else text


def format_deviations(upper: float, lower: float) -> Tuple[str, str]:
    """('+0.2', '-0.1'), ('+0.015', '0'): signed, both with the same number of decimals (ISO 129-1)."""
    d = max(_dec(upper), _dec(lower), 1)
    return _fmt(upper, d, True), _fmt(lower, d, True)


def normalize_tolerance(spec: Optional[Dict[str, Any]], nominal: Optional[float] = None,
                        angular: bool = False) -> Optional[Dict[str, Any]]:
    """Check a tolerance from a tool call and bring it into canonical form (None removes it).

    Forms: {kind: symmetric, value: 0.1}; {kind: deviation | limits, upper: 0.2, lower: -0.1} (deviations
    from the nominal size, limits are shown as the limit sizes); {kind: fit, fit: 'H7', deviations: true}
    (ISO 286, the deviations are computed for ``nominal``); {kind: basic} (theoretically exact, framed).
    Raises ValueError with a message for the model.
    """
    if not spec:
        return None
    kind = str(spec.get("kind") or "").strip().lower()
    if not kind:
        if spec.get("fit"):
            kind = "fit"
        elif spec.get("value") is not None:
            kind = "symmetric"
        elif spec.get("upper") is not None or spec.get("lower") is not None:
            kind = "deviation"
    if kind not in TOLERANCE_KINDS:
        raise ValueError("tolerance kind must be one of %s" % ", ".join(TOLERANCE_KINDS))
    if kind == "none":
        return None
    if kind == "basic":
        return {"kind": "basic"}

    def number(key: str, default: Optional[float] = None) -> float:
        v = spec.get(key, default)
        if v is None:
            raise ValueError("a %s tolerance needs '%s'" % (kind, key))
        try:
            v = float(v)
        except (TypeError, ValueError):
            raise ValueError("tolerance '%s' must be a number, got %r" % (key, spec.get(key)))
        if not math.isfinite(v) or abs(v) > 1000:
            raise ValueError("tolerance '%s' is out of range: %r" % (key, v))
        return v

    if kind == "symmetric":
        v = abs(number("value"))
        if v <= 0:
            raise ValueError("a symmetric tolerance needs a value above 0, e.g. 0.1 for ±0.1")
        return {"kind": "symmetric", "value": v}
    if kind in ("deviation", "limits"):
        upper, lower = number("upper", 0.0), number("lower", 0.0)
        if upper < lower:
            raise ValueError("the upper deviation (%g) must not be below the lower one (%g)" % (upper, lower))
        if upper == lower:
            raise ValueError("upper and lower deviation are equal; give two different values, e.g. upper 0.2, "
                             "lower 0")
        return {"kind": kind, "upper": upper, "lower": lower}
    # fit
    if angular:
        raise ValueError("ISO 286 fits apply to sizes, not to angles")
    fit = str(spec.get("fit") or "").strip()
    letters, grade = standards.parse_fit(fit)
    fit = "%s%d" % (letters, grade)
    out: Dict[str, Any] = {"kind": "fit", "fit": fit, "deviations": bool(spec.get("deviations", True))}
    if nominal is not None:
        upper, lower = standards.fit_deviations(nominal, fit)
        out.update(upper=upper, lower=lower)
    return out


_DIAMETER_RE = re.compile(r"(Ø\s*\d+(?:\.\d+)?)")


LIMITS_SCALE = 0.85  # limits of size are the dimension itself: written nearly full size


def tolerance_label(text: str, nominal: float, spec: Optional[Dict[str, Any]], arbitrary: bool = False,
                    unit: str = "") -> Any:
    """The dimension text with its tolerance: a str without one, else a :class:`drawing_sheet.Label`.

    ``text`` is the dimension's text as drawn without tolerance ('Ø10', 'R5', '80', or an arbitrary
    text such as a hole callout), ``nominal`` its measured value. ``unit`` is appended to deviations
    of angles ('°').
    """
    if not spec:
        return text
    kind = spec["kind"]
    if kind == "basic":
        return Label(text, framed=True, plain="[%s]" % text)
    if kind == "symmetric":
        d = max(_dec(spec["value"]), 1)
        return Label("%s ±%s%s" % (text, _fmt(spec["value"], d), unit))
    if kind == "deviation":
        up, lo = format_deviations(spec["upper"], spec["lower"])
        return Label(text, up + (unit if up != "0" else ""), lo + (unit if lo != "0" else ""))
    if kind == "limits":
        prefix = ""
        m = re.match(r"^(\D*?)(-?\d+(?:\.\d+)?)(.*)$", text)
        suffix = ""
        if m and not arbitrary:
            prefix, suffix = m.group(1), m.group(3)
        hi, lo = nominal + spec["upper"], nominal + spec["lower"]
        d = max(_dec(hi), _dec(lo))
        label = Label(prefix.rstrip(), _fmt(hi, d) + suffix, _fmt(lo, d) + suffix,
                      plain="%s%s/%s" % (prefix, _fmt(hi, d) + suffix, _fmt(lo, d) + suffix), scale=LIMITS_SCALE)
        return label
    # fit: the class follows the size; with deviations, they follow in brackets
    fit = spec["fit"]
    main = text
    if arbitrary and _DIAMETER_RE.search(text):
        main = _DIAMETER_RE.sub(lambda mm: mm.group(1) + " " + fit, text, count=1)
    else:
        main = "%s %s" % (text, fit)
    if spec.get("deviations", True) and "upper" in spec and not arbitrary:
        up, lo = format_deviations(spec["upper"], spec["lower"])
        return Label(main, up, lo, brackets=True)
    return Label(main)


def describe_tolerance(spec: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """The tolerance as tool results show it."""
    if not spec:
        return None
    out = dict(spec)
    for k in ("upper", "lower", "value"):
        if k in out:
            out[k] = round(out[k], 6)
    return out


def general_tolerance_note(text: str, size: float) -> Optional[str]:
    """For an ISO 2768 class: the general tolerance of a size, e.g. '±0.3 (ISO 2768-m)'."""
    parsed = standards.parse_general_tolerance(text)
    if not parsed:
        return None
    dev = standards.general_tolerance(size, parsed[0])
    if dev is None:
        return None
    return "±%s (%s)" % (sheet.fmt_num(dev, 3), text.strip())


# ----------------------------------------------------------------------
# centre marks, centre lines, bolt circles
# ----------------------------------------------------------------------

CENTRE_OVERHANG = 2.5  # ISO 128-2: centre lines extend a short distance (2-3 mm) beyond the feature
SMALL_CIRCLE = 2.0  # below this radius (sheet mm) centre marks are thin continuous lines (ISO 128-2)


def _chain_from(canvas: Canvas, c: Point, d: Point, length: float, dash: Optional[Sequence[float]]) -> None:
    """A chain line from ``c`` along ``d``, so that two such halves cross at a long dash."""
    canvas.line(c[0], c[1], c[0] + d[0] * length, c[1] + d[1] * length, sheet.THIN, dash)


def draw_centre_mark(canvas: Canvas, c: Point, r: float, angle: float = 0.0) -> None:
    """Two centre lines crossing at ``c`` and extending CENTRE_OVERHANG beyond a circle of radius ``r``
    (sheet mm); ``angle`` turns the cross (radial marks on a bolt circle)."""
    length = r + CENTRE_OVERHANG
    dash = None if r < SMALL_CIRCLE else sheet.CHAIN_DASH
    a = math.radians(angle)
    for d in ((math.cos(a), math.sin(a)), (-math.sin(a), math.cos(a))):
        _chain_from(canvas, c, d, length, dash)
        _chain_from(canvas, c, (-d[0], -d[1]), length, dash)


def draw_centre_line(canvas: Canvas, p1: Point, p2: Point, overhang: float = CENTRE_OVERHANG) -> None:
    """A centre line (axis) from p1 to p2, extended by ``overhang`` at both ends, drawn from its middle
    outwards so the pattern is symmetric."""
    d = (p2[0] - p1[0], p2[1] - p1[1])
    n = math.hypot(*d)
    if n < 1e-9:
        return
    u = (d[0] / n, d[1] / n)
    mid = ((p1[0] + p2[0]) / 2.0, (p1[1] + p2[1]) / 2.0)
    half = n / 2.0 + overhang
    _chain_from(canvas, mid, u, half, sheet.CHAIN_DASH)
    _chain_from(canvas, mid, (-u[0], -u[1]), half, sheet.CHAIN_DASH)


def draw_bolt_circle(canvas: Canvas, c: Point, radius: float, holes: Sequence[Tuple[Point, float]]) -> None:
    """Pitch circle through hole centres (thin chain line) with a radial centre line through each hole."""
    canvas.circle(c[0], c[1], radius, sheet.THIN, sheet.CHAIN_DASH)
    for (hx, hy), hr in holes:
        a = math.degrees(math.atan2(hy - c[1], hx - c[0]))
        u = (math.cos(math.radians(a)), math.sin(math.radians(a)))
        length = hr + CENTRE_OVERHANG
        dash = None if hr < SMALL_CIRCLE else sheet.CHAIN_DASH
        _chain_from(canvas, (hx, hy), u, length, dash)
        _chain_from(canvas, (hx, hy), (-u[0], -u[1]), length, dash)


def find_bolt_circles(circles: Sequence[Tuple[Point, float]], centres: Sequence[Point] = (),
                      tol: float = 1e-3) -> List[Dict[str, Any]]:
    """Groups of equal holes evenly spaced on a circle: {center, radius, members: [index]}.

    ``circles`` are (centre, radius) of the holes seen end-on; ``centres`` are centres of other round
    features. A group needs three or more holes at equal angles; four holes also need a round feature
    at the pattern's centre (four corner holes of a square plate are not a bolt circle).
    """
    by_radius: List[Tuple[float, List[int]]] = []
    for i, (_c, r) in enumerate(circles):
        for rr, members in by_radius:
            if abs(rr - r) <= tol * max(1.0, r):
                members.append(i)
                break
        else:
            by_radius.append((r, [i]))
    out = []
    for r, members in by_radius:
        pts = []
        for i in members:  # concentric duplicates (a counterbore's two circles) count once
            p = circles[i][0]
            if not any(math.hypot(p[0] - q[0], p[1] - q[1]) < tol for _, q in pts):
                pts.append((i, p))
        n = len(pts)
        if n < 3:
            continue
        cx = sum(p[0] for _, p in pts) / n
        cy = sum(p[1] for _, p in pts) / n
        radii = [math.hypot(p[0] - cx, p[1] - cy) for _, p in pts]
        pitch = sum(radii) / n
        if pitch <= r or any(abs(x - pitch) > max(tol, 1e-4 * pitch) for x in radii):
            continue
        angles = sorted(math.atan2(p[1] - cy, p[0] - cx) for _, p in pts)
        steps = [angles[k + 1] - angles[k] for k in range(n - 1)] + [angles[0] + 2 * math.pi - angles[-1]]
        if any(abs(st - 2 * math.pi / n) > 1e-3 for st in steps):
            continue
        hub = any(math.hypot(q[0] - cx, q[1] - cy) < max(tol, 1e-4 * pitch) for q in centres)
        if n == 4 and not hub:
            continue
        out.append({"center": (cx, cy), "radius": pitch, "members": [i for i, _ in pts], "hub": hub})
    return out


# ----------------------------------------------------------------------
# detail views
# ----------------------------------------------------------------------

LETTER_SIZE = 5.0


def draw_detail_outline(canvas: Canvas, c: Point, r: float, letter: str) -> None:
    """The circle around a detail on its parent view (thin continuous line, ISO 128-3) and its letter."""
    canvas.circle(c[0], c[1], r, sheet.THIN)
    a = math.radians(45.0)
    tip = (c[0] + r * math.cos(a), c[1] + r * math.sin(a))
    knee = (tip[0] + 2.5, tip[1] + 2.5)
    canvas.line(tip[0], tip[1], knee[0], knee[1], sheet.THIN)
    canvas.text(knee[0] + 0.8, knee[1] - 0.3, letter, LETTER_SIZE)


def detail_caption(letter: str, scale: float) -> str:
    return "DETAIL %s (%s)" % (letter, sheet.format_scale(scale))


# ----------------------------------------------------------------------
# balloons (item references)
# ----------------------------------------------------------------------

BALLOON_RADIUS = 4.0
BALLOON_TEXT = 3.5
BALLOON_GAP = 9.5  # from the view outline to the balloon centre
BALLOON_STEP = 2 * BALLOON_RADIUS + 1.5


def draw_balloon(canvas: Canvas, tip: Point, center: Point, text: str, radius: float = BALLOON_RADIUS) -> None:
    """An item reference: number in a circle, leader to the part ending in a dot (ISO 6433)."""
    canvas.circle(center[0], center[1], radius, sheet.THIN)
    d = (tip[0] - center[0], tip[1] - center[1])
    n = math.hypot(*d)
    if n > radius + 0.5:
        u = (d[0] / n, d[1] / n)
        canvas.line(center[0] + u[0] * radius, center[1] + u[1] * radius, tip[0], tip[1], sheet.THIN)
    canvas.circle(tip[0], tip[1], 0.5, sheet.THIN, fill=True)
    canvas.text(center[0], center[1] - 0.36 * BALLOON_TEXT, text, BALLOON_TEXT, "middle", max_width=1.7 * radius)


def place_balloons(anchors: Sequence[Tuple[str, Point]], bounds: Tuple[float, float, float, float],
                   gap: float = BALLOON_GAP, step: float = BALLOON_STEP) -> Dict[str, Point]:
    """Balloon centres for anchor points (relative to a view's centre, sheet mm): in a column left or
    right of the view's ``bounds`` (x0, x1, y0, y1), on the side nearer to each anchor, in the anchors'
    vertical order so leaders do not cross, at least ``step`` apart."""
    x0, x1, y0, y1 = bounds
    mid = (x0 + x1) / 2.0
    out: Dict[str, Point] = {}
    for side in ("left", "right"):
        group = [(key, p) for key, p in anchors if (p[0] < mid) == (side == "left")]
        group.sort(key=lambda it: -it[1][1])
        ys: List[float] = []
        for _key, p in group:
            y = p[1] if not ys else min(p[1], ys[-1] - step)
            ys.append(y)
        if ys and ys[-1] < y0:  # pushed below the view: move the column up (balloons may rise above it)
            ys = [y + (y0 - ys[-1]) for y in ys]
        x = x0 - gap if side == "left" else x1 + gap
        for (key, _p), y in zip(group, ys):
            out[key] = (x, y)
    return out


# ----------------------------------------------------------------------
# parts list (ISO 7573) and notes
# ----------------------------------------------------------------------

PARTS_COLUMNS = (("item", "Item", 13.0), ("label", "Part", 63.0), ("quantity", "Qty", 13.0),
                 ("material", "Material", 55.0), ("mass", "Mass (kg)", 36.0))
PARTS_ROW = 6.5
PARTS_TEXT = 2.5
NOTES_TEXT = 2.5
NOTES_LINE = 4.2
NOTES_HEADING = 3.5
BLOCK_GAP = 4.0


def parts_list_cells(row: Dict[str, Any]) -> Dict[str, str]:
    """The cells of a bill-of-materials row (assembly_tools.bom_rows) as the parts list shows them."""
    mass = row.get("mass_g")
    return {"item": str(row.get("item", "")), "label": str(row.get("label", "")),
            "quantity": str(row.get("quantity", "")), "material": str(row.get("material", "") or ""),
            "mass": sheet.fmt_num(mass / 1000.0, 3) if isinstance(mass, (int, float)) else ""}


def parts_list_height(rows: Sequence[Any]) -> float:
    return (len(rows) + 1) * PARTS_ROW if rows else 0.0


def draw_parts_list(canvas: Canvas, rect: Rect, rows: Sequence[Dict[str, str]]) -> None:
    """Parts list on top of the title block: the header row at the bottom, item 1 above it (ISO 7573).
    ``rows`` are cells as :func:`parts_list_cells` makes them."""
    if not rows:
        return
    canvas.rect(rect, 0.5)
    x = rect.x0
    edges = [x]
    for _key, _title, w in PARTS_COLUMNS:
        x += w * rect.w / sheet.TB_WIDTH
        edges.append(x)
    for e in edges[1:-1]:
        canvas.line(e, rect.y0, e, rect.y1, sheet.THIN)
    lines = [{k: t for k, t, _w in PARTS_COLUMNS}] + list(rows)
    for k, cells in enumerate(lines):
        y0 = rect.y0 + k * PARTS_ROW
        if k:
            canvas.line(rect.x0, y0, rect.x1, y0, 0.5 if k == 1 else sheet.THIN)
        base = y0 + (PARTS_ROW - 0.72 * PARTS_TEXT) / 2.0
        for i, (key, _title, _w) in enumerate(PARTS_COLUMNS):
            a, b = edges[i], edges[i + 1]
            text = cells.get(key, "")
            if key in ("item", "quantity") or k == 0:
                canvas.text((a + b) / 2.0, base, text, PARTS_TEXT, "middle", max_width=b - a - 2.0)
            elif key == "mass":
                canvas.text(b - 1.5, base, text, PARTS_TEXT, "end", max_width=b - a - 3.0)
            else:
                canvas.text(a + 1.5, base, text, PARTS_TEXT, max_width=b - a - 3.0)


def notes_lines(notes: Sequence[str], width: float) -> List[str]:
    """Numbered notes wrapped to ``width`` (sheet mm); continuation lines are indented."""
    out: List[str] = []
    numbered = len(notes) > 1
    for i, note in enumerate(notes, start=1):
        prefix = "%d. " % i if numbered else ""
        indent = " " * (len(prefix) + 1) if prefix else ""
        words = str(note).split()
        line = prefix
        for w in words:
            candidate = line + w if not line or line.endswith(" ") else line + " " + w
            if sheet.text_width(candidate, NOTES_TEXT) > width and line.strip():
                out.append(line)
                line = indent + w
            else:
                line = candidate
        if line.strip():
            out.append(line)
    return out


def notes_height(notes: Sequence[str], width: float = sheet.TB_WIDTH) -> float:
    if not notes:
        return 0.0
    return 2.0 + NOTES_HEADING + 2.5 + len(notes_lines(notes, width - 3.0)) * NOTES_LINE


def draw_notes(canvas: Canvas, rect: Rect, notes: Sequence[str]) -> None:
    """General notes: a heading and the numbered notes, top-down from the top of ``rect``."""
    if not notes:
        return
    y = rect.y1 - 1.0 - NOTES_HEADING
    canvas.text(rect.x0 + 1.5, y, "NOTES", NOTES_HEADING)
    y -= 2.0
    for line in notes_lines(notes, rect.w - 3.0):
        y -= NOTES_LINE
        canvas.text(rect.x0 + 1.5, y + 0.9, line, NOTES_TEXT)


def reserved_blocks(width: float, height: float, parts_rows: Sequence[Any] = (),
                    notes: Sequence[str] = ()) -> Dict[str, Rect]:
    """Areas above the title block: the parts list directly on it, the notes above that."""
    tb = sheet.title_block_rect(width, height)
    out: Dict[str, Rect] = {}
    top = tb.y1
    h = parts_list_height(parts_rows)
    if h:
        out["parts_list"] = Rect(tb.x0, top, tb.x1, top + h)
        top += h
    nh = notes_height(notes, tb.w)
    if nh:
        out["notes"] = Rect(tb.x0, top + BLOCK_GAP, tb.x1, top + BLOCK_GAP + nh)
    return out

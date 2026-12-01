"""SVG reading and writing (standard library only).

The writer draws each layer as an Inkscape layer (``<g inkscape:groupmode="layer">``) of unfilled
paths in millimetres: the ``width``/``height`` are in mm and one user unit is one millimetre. Lines
and arcs are exact (``L`` and ``A`` path commands), splines up to degree 3 become exact Bezier
segments. The y axis is flipped so the drawing appears the right way up.

The reader understands ``path`` (all commands), ``line``, ``polyline``, ``polygon``, ``rect`` (with
rounded corners), ``circle``, ``ellipse`` and ``use``, nested ``transform`` attributes and the
document's ``width``/``height``/``viewBox`` units. The bottom-left corner of the page becomes the
origin, with y pointing up. Inkscape layers (or top-level groups) become layers.
"""

from __future__ import annotations

import math
import re
import xml.etree.ElementTree as ET
from typing import Dict, List, Optional, Sequence, Tuple

from .geometry import (
    TAU,
    Affine,
    Arc,
    Circle,
    Drawing,
    Ellipse,
    Entity,
    Line,
    Spline,
    bbox,
    bezier,
    bezier_segments,
    chain,
    dist,
    ellipse_axes,
    ellipse_point,
    end_point,
    fit_arcs,
    is_finite,
    make_ellipse,
    sample,
    start_point,
    transform,
)

SVG_NS = "http://www.w3.org/2000/svg"
INKSCAPE_NS = "http://www.inkscape.org/namespaces/inkscape"
XLINK_NS = "http://www.w3.org/1999/xlink"
PX_PER_MM = 96.0 / 25.4  # CSS pixels
MAX_ENTITIES = 200000
MAX_STEPS = 1000000  # elements walked, counting each <use> expansion

# length units in CSS pixels (user units)
_UNITS = {"": 1.0, "px": 1.0, "mm": PX_PER_MM, "cm": 10.0 * PX_PER_MM, "q": 0.25 * PX_PER_MM, "in": 96.0,
          "pt": 96.0 / 72.0, "pc": 16.0}
_NUMBER = re.compile(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")
_LENGTH = re.compile(r"^\s*([-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)\s*([a-zA-Z%]*)\s*$")
_TRANSFORM = re.compile(r"(matrix|translate|scale|rotate|skewX|skewY)\s*\(([^)]*)\)")
_NOT_RENDERED = {"defs", "clipPath", "mask", "pattern", "marker", "symbol", "linearGradient", "radialGradient",
                 "filter", "style", "script", "title", "desc", "metadata", "namedview", "font", "font-face"}
_SKIPPED = {"text": "text", "textPath": "text", "tspan": "text", "image": "image", "foreignObject": "foreignObject"}


class SvgError(ValueError):
    """The file cannot be read as an SVG drawing."""


# ----------------------------------------------------------------------
# writing
# ----------------------------------------------------------------------

def _num(v: float) -> str:
    s = ("%.6f" % v).rstrip("0").rstrip(".")
    return "0" if s in ("", "-0") else s


def _esc(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def _pt(p: Tuple[float, float]) -> str:
    return "%s %s" % (_num(p[0]), _num(-p[1]))


def _segment(e: Entity, forward: bool, tolerance: float) -> str:
    """Path commands drawing ``e`` from its start (or end, if not ``forward``), without the move."""
    if isinstance(e, Line):
        return "L " + _pt(e.end if forward else e.start)
    if isinstance(e, Arc):
        r = _num(e.radius)
        large = 1 if e.end_angle - e.start_angle > math.pi else 0
        # counter-clockwise (y up) is clockwise on the flipped page: sweep-flag 0
        return "A %s %s 0 %d %d %s" % (r, r, large, 0 if forward else 1, _pt(end_point(e) if forward else start_point(e)))
    if isinstance(e, Ellipse):
        major, minor, shift = ellipse_axes(e)
        rx, ry = math.hypot(*major), math.hypot(*minor)
        rot = -math.degrees(math.atan2(major[1], major[0]))
        parts = []
        # split into pieces under 180 degrees so the large-arc flag is never ambiguous
        n = max(1, int(math.ceil((e.t1 - e.t0) / (math.pi * 0.99))))
        ts = [e.t0 + (e.t1 - e.t0) * i / n for i in range(n + 1)]
        if not forward:
            ts.reverse()
        for t in ts[1:]:
            parts.append("A %s %s %s 0 %d %s" % (_num(rx), _num(ry), _num(rot), 0 if forward else 1,
                                                _pt(ellipse_point(e, t))))
        return " ".join(parts)
    if isinstance(e, Spline) and e.weights is None and e.degree <= 3:
        segs = bezier_segments(e)
        if not forward:
            segs = [list(reversed(s)) for s in reversed(segs)]
        cmd = {1: "L", 2: "Q", 3: "C"}[e.degree]
        return " ".join("%s %s" % (cmd, " ".join(_pt(p) for p in s[1:])) for s in segs)
    # higher-degree or rational splines: arcs within the tolerance, each drawn from the current point
    pieces = fit_arcs(sample(e, tolerance * 0.25), tolerance, e.layer)
    cur = start_point(e) if forward else end_point(e)
    out = []
    for p in (pieces if forward else reversed(pieces)):
        fwd = dist(start_point(p), cur) <= dist(end_point(p), cur)
        out.append(_segment(p, fwd, tolerance))
        cur = end_point(p) if fwd else start_point(p)
    return " ".join(out)


def write_svg(entities: Sequence[Entity], layers: Optional[Dict[str, Dict[str, object]]] = None,
              tolerance: float = 0.01, comment: str = "", stroke_width: float = 0.1) -> str:
    """SVG text for ``entities`` in millimetres.

    ``layers`` maps layer names to ``{"color": "#rrggbb", "dashed": bool}``; connected curves on a
    layer are joined into one path. The page is the drawing's bounding box.
    """
    box = bbox(entities) or (0.0, 0.0, 0.0, 0.0)
    x0, y0, x1, y1 = box
    w, h = max(x1 - x0, 1e-3), max(y1 - y0, 1e-3)
    out = [
        '<?xml version="1.0" encoding="UTF-8" standalone="no"?>\n',
        '<svg xmlns="%s" xmlns:inkscape="%s" version="1.1" width="%smm" height="%smm" viewBox="%s %s %s %s">\n'
        % (SVG_NS, INKSCAPE_NS, _num(w), _num(h), _num(x0), _num(-y0 - h), _num(w), _num(h)),
    ]
    if comment:
        out.append("<!-- %s -->\n" % comment.replace("--", "- -"))
    order: List[str] = list((layers or {}).keys())
    for e in entities:
        if e.layer not in order:
            order.append(e.layer)
    for name in order:
        items = [e for e in entities if e.layer == name]
        if not items:
            continue
        props = (layers or {}).get(name, {})
        color = str(props.get("color", "#000000"))
        dash = ' stroke-dasharray="%s %s"' % (_num(stroke_width * 20), _num(stroke_width * 10)) if props.get("dashed") else ""
        out.append('<g id="%s" inkscape:groupmode="layer" inkscape:label="%s" fill="none" stroke="%s" '
                   'stroke-width="%s" stroke-linecap="round" stroke-linejoin="round"%s>\n'
                   % (_esc(_xml_id(name)), _esc(name), _esc(color), _num(stroke_width), dash))
        for segs, closed in chain(items, 1e-6):
            first, forward = segs[0]
            if len(segs) == 1 and isinstance(first, Circle):
                out.append('<circle cx="%s" cy="%s" r="%s"/>\n'
                           % (_num(first.center[0]), _num(-first.center[1]), _num(first.radius)))
                continue
            start = start_point(first) if forward else end_point(first)
            d = ["M " + _pt(start)]
            for e, fwd in segs:
                d.append(_segment(e, fwd, tolerance))
            if closed:
                d.append("Z")
            out.append('<path d="%s"/>\n' % " ".join(d))
        out.append("</g>\n")
    out.append("</svg>\n")
    return "".join(out)


def _xml_id(name: str) -> str:
    s = re.sub(r"[^A-Za-z0-9_.-]", "_", name) or "layer"
    return s if re.match(r"[A-Za-z_]", s) else "_" + s


# ----------------------------------------------------------------------
# reading
# ----------------------------------------------------------------------

def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _style(el: ET.Element) -> Dict[str, str]:
    out = {}
    for part in (el.get("style") or "").split(";"):
        if ":" in part:
            k, v = part.split(":", 1)
            out[k.strip()] = v.strip()
    return out


def _hidden(el: ET.Element) -> bool:
    return el.get("display", "").strip() == "none" or _style(el).get("display") == "none"


def _length(value: Optional[str], default: float = 0.0) -> float:
    """A length in user units (CSS px); percentages are not supported and give ``default``."""
    if value is None:
        return default
    m = _LENGTH.match(value)
    if not m:
        return default
    unit = m.group(2).lower()
    if unit not in _UNITS:
        return default
    return float(m.group(1)) * _UNITS[unit]


def _numbers(text: str) -> List[float]:
    return [float(x) for x in _NUMBER.findall(text or "")]


def parse_transform(text: Optional[str]) -> Affine:
    m = Affine()
    for name, args in _TRANSFORM.findall(text or ""):
        v = _numbers(args)
        if name == "matrix" and len(v) == 6:
            t = Affine(*v)
        elif name == "translate" and v:
            t = Affine.translate(v[0], v[1] if len(v) > 1 else 0.0)
        elif name == "scale" and v:
            t = Affine.scale(v[0], v[1] if len(v) > 1 else v[0])
        elif name == "rotate" and v:
            t = Affine.rotate(v[0], v[1], v[2]) if len(v) >= 3 else Affine.rotate(v[0])
        elif name == "skewX" and v:
            t = Affine.skew_x(v[0])
        elif name == "skewY" and v:
            t = Affine.skew_y(v[0])
        else:
            continue
        m = m @ t
    return m


class _PathData:
    """Tokens of a path's ``d`` attribute."""

    def __init__(self, d: str) -> None:
        self.d, self.i, self.n = d, 0, len(d)

    def _skip(self) -> None:
        while self.i < self.n and (self.d[self.i].isspace() or self.d[self.i] == ","):
            self.i += 1

    def command(self) -> Optional[str]:
        self._skip()
        if self.i < self.n and self.d[self.i].isalpha():
            self.i += 1
            return self.d[self.i - 1]
        return None

    def has_number(self) -> bool:
        self._skip()
        return self.i < self.n and (self.d[self.i].isdigit() or self.d[self.i] in "+-.")

    def number(self) -> float:
        self._skip()
        m = _NUMBER.match(self.d, self.i)
        if not m:
            raise SvgError("bad path data near %r" % self.d[self.i:self.i + 20])
        self.i = m.end()
        return float(m.group(0))

    def flag(self) -> bool:
        self._skip()
        if self.i < self.n and self.d[self.i] in "01":
            self.i += 1
            return self.d[self.i - 1] == "1"
        raise SvgError("bad arc flag in path data near %r" % self.d[self.i:self.i + 20])


def svg_arc(p1: Tuple[float, float], p2: Tuple[float, float], rx: float, ry: float, phi_deg: float, large: bool,
            sweep: bool) -> Optional[Entity]:
    """An SVG elliptical arc (endpoint parameterisation, SVG 1.1 appendix F.6) in SVG coordinates."""
    if p1 == p2:
        return None
    rx, ry = abs(rx), abs(ry)
    if rx * rx == 0 or ry * ry == 0:  # zero (or so small that the formulas underflow): a straight line
        return Line(p1, p2)
    phi = math.radians(phi_deg % 360.0)
    cp, sp = math.cos(phi), math.sin(phi)
    dx, dy = (p1[0] - p2[0]) / 2.0, (p1[1] - p2[1]) / 2.0
    x1, y1 = cp * dx + sp * dy, -sp * dx + cp * dy
    lam = (x1 * x1) / (rx * rx) + (y1 * y1) / (ry * ry)
    if lam > 1:
        rx, ry = rx * math.sqrt(lam), ry * math.sqrt(lam)
    num = rx * rx * ry * ry - rx * rx * y1 * y1 - ry * ry * x1 * x1
    den = rx * rx * y1 * y1 + ry * ry * x1 * x1
    coef = math.sqrt(max(0.0, num / den)) if den > 0 else 0.0
    if large == sweep:
        coef = -coef
    cx1, cy1 = coef * rx * y1 / ry, -coef * ry * x1 / rx
    cx = cp * cx1 - sp * cy1 + (p1[0] + p2[0]) / 2.0
    cy = sp * cx1 + cp * cy1 + (p1[1] + p2[1]) / 2.0
    t1 = math.atan2((y1 - cy1) / ry, (x1 - cx1) / rx)
    t2 = math.atan2((-y1 - cy1) / ry, (-x1 - cx1) / rx)
    dt = (t2 - t1) % TAU
    if not sweep:
        dt -= TAU
    u = (rx * cp, rx * sp)
    v = (-ry * sp, ry * cp)
    if dt < 0:  # walk the other way: reverse v so the parameter increases
        v = (-v[0], -v[1])
        t1, dt = -t1, -dt
    return make_ellipse((cx, cy), u, v, t1, t1 + dt)


def parse_path(d: str) -> Tuple[List[Entity], bool]:
    """Entities of a path's ``d`` attribute (SVG coordinates); the flag is False if parsing stopped early."""
    out: List[Entity] = []
    pd = _PathData(d or "")
    cur = (0.0, 0.0)
    start = (0.0, 0.0)
    last_ctrl: Optional[Tuple[float, float]] = None
    last_cmd = ""
    cmd = None
    complete = True
    try:
        while True:
            c = pd.command()
            if c is None:
                if cmd is None or not pd.has_number():
                    if pd.i < pd.n:
                        complete = False
                    break
                c = cmd  # repeated arguments
            elif c in "Zz":
                if cur != start:
                    out.append(Line(cur, start))
                cur = start
                cmd, last_cmd, last_ctrl = None, "Z", None
                continue
            rel = c.islower()
            C = c.upper()

            def pt() -> Tuple[float, float]:
                x, y = pd.number(), pd.number()
                return (cur[0] + x, cur[1] + y) if rel else (x, y)

            if C == "M":
                cur = start = pt()
                cmd = "l" if rel else "L"  # further pairs are line-tos
                last_cmd, last_ctrl = "M", None
                continue
            if C == "L":
                p = pt()
                if p != cur:
                    out.append(Line(cur, p))
                cur, last_ctrl = p, None
            elif C in "HV":
                v = pd.number()
                if C == "H":
                    p = (cur[0] + v if rel else v, cur[1])
                else:
                    p = (cur[0], cur[1] + v if rel else v)
                if p != cur:
                    out.append(Line(cur, p))
                cur, last_ctrl = p, None
            elif C in "CS":
                if C == "C":
                    c1 = pt()
                else:
                    c1 = (2 * cur[0] - last_ctrl[0], 2 * cur[1] - last_ctrl[1]) if last_cmd in "CS" and last_ctrl else cur
                c2, p = pt(), pt()
                out.append(bezier([cur, c1, c2, p]))
                cur, last_ctrl = p, c2
            elif C in "QT":
                if C == "Q":
                    c1 = pt()
                else:
                    c1 = (2 * cur[0] - last_ctrl[0], 2 * cur[1] - last_ctrl[1]) if last_cmd in "QT" and last_ctrl else cur
                p = pt()
                out.append(bezier([cur, c1, p]))
                cur, last_ctrl = p, c1
            elif C == "A":
                rx, ry, phi = pd.number(), pd.number(), pd.number()
                large, sweep = pd.flag(), pd.flag()
                p = pt()
                e = svg_arc(cur, p, rx, ry, phi, large, sweep)
                if e is not None:
                    out.append(e)
                cur, last_ctrl = p, None
            else:
                complete = False
                break
            cmd, last_cmd = c, C
    except SvgError:
        complete = False
    return out, complete


def _points_attr(text: Optional[str]) -> List[Tuple[float, float]]:
    v = _numbers(text or "")
    return [(v[i], v[i + 1]) for i in range(0, len(v) - 1, 2)]


def _rect(el: ET.Element) -> List[Entity]:
    x, y = _length(el.get("x")), _length(el.get("y"))
    w, h = _length(el.get("width")), _length(el.get("height"))
    if w <= 0 or h <= 0:
        return []
    rx_attr, ry_attr = el.get("rx"), el.get("ry")
    rx = _length(rx_attr) if rx_attr is not None else None
    ry = _length(ry_attr) if ry_attr is not None else None
    if rx is None:
        rx = ry
    if ry is None:
        ry = rx
    rx, ry = min(max(rx or 0.0, 0.0), w / 2.0), min(max(ry or 0.0, 0.0), h / 2.0)
    if rx <= 0 or ry <= 0:
        pts = [(x, y), (x + w, y), (x + w, y + h), (x, y + h), (x, y)]
        return [Line(a, b) for a, b in zip(pts, pts[1:])]
    out: List[Entity] = []
    # corners in SVG coordinates (y down); arcs run from one straight side to the next
    corners = [((x + w - rx, y + ry), -math.pi / 2), ((x + w - rx, y + h - ry), 0.0),
               ((x + rx, y + h - ry), math.pi / 2), ((x + rx, y + ry), math.pi)]
    for i, (c, a) in enumerate(corners):
        out.append(make_ellipse(c, (rx, 0.0), (0.0, ry), a, a + math.pi / 2))
        nxt_c, nxt_a = corners[(i + 1) % 4]
        p = (c[0] + rx * math.cos(a + math.pi / 2), c[1] + ry * math.sin(a + math.pi / 2))
        q = (nxt_c[0] + rx * math.cos(nxt_a), nxt_c[1] + ry * math.sin(nxt_a))
        if p != q:
            out.append(Line(p, q))
    return [e for e in out if e is not None]


class _Reader:
    def __init__(self, root: ET.Element, drawing: Drawing) -> None:
        self.d = drawing
        self.ids = {el.get("id"): el for el in root.iter() if el.get("id")}
        self.raw: List[Tuple[Entity, Affine, str]] = []
        self.incomplete = 0
        self.steps = 0
        self.open: set = set()  # elements being walked (a <use> of one of them would never end)

    def walk(self, el: ET.Element, m: Affine, layer: str, depth: int = 0, top: bool = False) -> None:
        self.steps += 1
        if self.steps > MAX_STEPS or len(self.raw) >= MAX_ENTITIES:
            return
        self.open.add(id(el))
        try:
            self._walk(el, m, layer, depth, top)
        finally:
            self.open.discard(id(el))

    def _walk(self, el: ET.Element, m: Affine, layer: str, depth: int, top: bool) -> None:
        tag = _local(el.tag)
        if tag in _NOT_RENDERED or _hidden(el) or depth > 64:
            return
        if tag in _SKIPPED:
            self.d.skip(_SKIPPED[tag])
            return
        m = m @ parse_transform(el.get("transform"))
        if tag in ("g", "a", "switch"):
            if el.get("{%s}groupmode" % INKSCAPE_NS) == "layer":
                layer = el.get("{%s}label" % INKSCAPE_NS) or el.get("id") or layer
            elif top and tag == "g" and (el.get("{%s}label" % INKSCAPE_NS) or el.get("id")):
                layer = el.get("{%s}label" % INKSCAPE_NS) or el.get("id") or layer
            for child in el:
                self.walk(child, m, layer, depth + 1)
            return
        if tag == "use":
            ref = el.get("{%s}href" % XLINK_NS) or el.get("href") or ""
            target = self.ids.get(ref[1:]) if ref.startswith("#") else None
            if target is None:
                self.d.skip("use without a target")
                return
            if id(target) in self.open:
                self.d.skip("use that refers to itself")
                return
            m = m @ Affine.translate(_length(el.get("x")), _length(el.get("y")))
            if _local(target.tag) == "symbol":
                for child in target:
                    self.walk(child, m, layer, depth + 1)
            else:
                self.walk(target, m, layer, depth + 1)
            return
        items: List[Entity] = []
        if tag == "path":
            items, complete = parse_path(el.get("d") or "")
            if not complete:
                self.incomplete += 1
        elif tag == "line":
            p1 = (_length(el.get("x1")), _length(el.get("y1")))
            p2 = (_length(el.get("x2")), _length(el.get("y2")))
            if p1 != p2:
                items = [Line(p1, p2)]
        elif tag in ("polyline", "polygon"):
            pts = _points_attr(el.get("points"))
            if tag == "polygon" and len(pts) > 2:
                pts.append(pts[0])
            items = [Line(a, b) for a, b in zip(pts, pts[1:]) if a != b]
        elif tag == "rect":
            items = _rect(el)
        elif tag == "circle":
            r = _length(el.get("r"))
            if r > 0:
                items = [Circle((_length(el.get("cx")), _length(el.get("cy"))), r)]
        elif tag == "ellipse":
            rx, ry = _length(el.get("rx")), _length(el.get("ry"))
            if rx > 0 and ry > 0:
                e = make_ellipse((_length(el.get("cx")), _length(el.get("cy"))), (rx, 0.0), (0.0, ry))
                items = [e] if e is not None else []
        elif tag == "svg" and depth > 0:
            for child in el:
                self.walk(child, m, layer, depth + 1)
            return
        for e in items:
            if len(self.raw) >= MAX_ENTITIES:
                return
            self.raw.append((e, m, layer))


_ENTITY = re.compile(rb"<!ENTITY\s+([^\s%\"']+)\s+(\"[^\"&%]{0,2048}\"|'[^'&%]{0,2048}')\s*>")


def _defuse(data: bytes) -> None:
    """Refuse entity declarations that could expand without bound or read other files.

    Plain text entities, like the namespace entities Adobe Illustrator declares, are fine.
    """
    declared = len(re.findall(rb"<!ENTITY", data, re.IGNORECASE))
    if declared and declared != len(_ENTITY.findall(data)):
        raise SvgError("the SVG declares nested, parameter or external entities, which are not supported")


def read_svg(data: bytes) -> Drawing:
    """Read an SVG file into a :class:`Drawing` in millimetres (page bottom-left at the origin, y up)."""
    _defuse(data)
    try:
        root = ET.fromstring(data)
    except (ET.ParseError, LookupError, ValueError) as exc:  # LookupError: unknown encoding
        raise SvgError("not a valid SVG file: %s" % exc)
    if _local(root.tag) != "svg":
        raise SvgError("not an SVG file: the root element is <%s>" % _local(root.tag))
    drawing = Drawing()
    view = _numbers(root.get("viewBox") or "")
    width_attr, height_attr = root.get("width"), root.get("height")

    def to_mm(attr: Optional[str]) -> Optional[float]:
        if attr is None or attr.strip().endswith("%"):
            return None
        m = _LENGTH.match(attr)
        if not m or m.group(2).lower() not in _UNITS:
            return None
        return _length(attr) / PX_PER_MM

    w_mm, h_mm = to_mm(width_attr), to_mm(height_attr)
    explicit = _physical(width_attr) or _physical(height_attr)
    # Adobe Illustrator's "px" is a point (1/72 in), not a CSS pixel (1/96 in)
    illustrator = not explicit and b"Adobe Illustrator" in data[:4096]
    if illustrator:
        w_mm, h_mm = (None if v is None else v * 96.0 / 72.0 for v in (w_mm, h_mm))
    if len(view) == 4 and view[2] > 0 and view[3] > 0:
        vx, vy, vw, vh = view
        if w_mm and h_mm:
            sx, sy = w_mm / vw, h_mm / vh
            s = min(sx, sy)
            ox = (w_mm - vw * s) / 2.0
            oy = (h_mm - vh * s) / 2.0
        elif w_mm:
            s, ox, oy = w_mm / vw, 0.0, 0.0
        elif h_mm:
            s, ox, oy = h_mm / vh, 0.0, 0.0
        else:
            s, ox, oy = 1.0 / PX_PER_MM, 0.0, 0.0
            explicit = False
        if illustrator and not (w_mm or h_mm):
            s = 25.4 / 72.0
        page = Affine(s, 0, 0, -s, ox - s * vx, s * (vy + vh) + oy)
    else:
        s = 25.4 / 72.0 if illustrator else 1.0 / PX_PER_MM
        height_px = _length(height_attr) if h_mm else None
        page = Affine(s, 0, 0, -s, 0.0, s * height_px if height_px else 0.0)
    drawing.scale = s
    if explicit:
        drawing.unit = "%s mm per user unit (from the SVG's width, height and viewBox)" % _fmt(s)
    elif illustrator:
        drawing.unit = ("pt (1/72 in, 0.3528 mm): Adobe Illustrator's px; the SVG does not give its size in "
                        "physical units")
        drawing.unit_from_file = False
    else:
        drawing.unit = "px at 96 dpi (CSS pixels, 0.2646 mm); the SVG does not give its size in physical units"
        drawing.unit_from_file = False

    reader = _Reader(root, drawing)
    for child in root:
        reader.walk(child, Affine(), "0", 1, top=True)
    for e, m, layer in reader.raw:
        t = transform(e, page @ m)
        if t is None:
            continue
        if not is_finite(t):
            drawing.skip("curve with invalid numbers")
            continue
        t.layer = layer
        drawing.entities.append(t)
    if not (len(view) == 4 or h_mm):
        box = bbox(drawing.entities)
        if box is not None:  # no page height: put the drawing's bottom edge on the x axis
            drawing.entities = [x for x in (transform(e, Affine.translate(0.0, -box[1])) for e in drawing.entities)
                                if x is not None]
    if reader.incomplete:
        drawing.notes.append("%d path(s) had invalid data; only their first part was read" % reader.incomplete)
    if len(reader.raw) >= MAX_ENTITIES:
        drawing.notes.append("the drawing has more than %d curves; the rest were left out" % MAX_ENTITIES)
    elif reader.steps > MAX_STEPS:
        drawing.notes.append("the drawing's <use> references expand to more than %d elements; the rest were left "
                             "out" % MAX_STEPS)
    for e in drawing.entities:
        drawing.layers[e.layer] = drawing.layers.get(e.layer, 0) + 1
    return drawing


def _physical(attr: Optional[str]) -> bool:
    """True for a length in a physical unit (mm, in, pt, ...), not px, unitless or a percentage."""
    m = _LENGTH.match(attr or "")
    return bool(m) and m.group(2).lower() in _UNITS and m.group(2).lower() not in ("", "px")


def _fmt(v: float) -> str:
    return "%.6g" % v


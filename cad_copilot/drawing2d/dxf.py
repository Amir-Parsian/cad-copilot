"""DXF reading and writing (ASCII DXF, standard library only).

The writer produces DXF R12 (AC1009), which laser, waterjet, plasma and router software reads most
reliably: true LINE, ARC and CIRCLE entities in millimetres (``$INSUNITS = 4``) on named layers.
R12 has no ellipse or spline entities, so those are written as polylines.

The reader understands the curve entities found in 2D drawings (LINE, ARC, CIRCLE, ELLIPSE,
LWPOLYLINE and POLYLINE with bulges, SPLINE) and block references (INSERT, including nested blocks,
scaling, rotation, mirroring and MINSERT arrays). Text, dimensions, hatches and 3D entities are
counted and skipped. Units come from ``$INSUNITS``.
"""

from __future__ import annotations

import math
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from .geometry import (
    TAU,
    Affine,
    Arc,
    Circle,
    Drawing,
    Entity,
    Line,
    arc_from_bulge,
    bbox,
    bezier,
    clamp_spline,
    is_closed,
    is_finite,
    make_arc,
    make_ellipse,
    sample,
    transform,
)

# $INSUNITS code -> (unit name, millimetres per unit)
INSUNITS: Dict[int, Tuple[str, float]] = {
    1: ("inch", 25.4),
    2: ("foot", 304.8),
    3: ("mile", 1609344.0),
    4: ("mm", 1.0),
    5: ("cm", 10.0),
    6: ("m", 1000.0),
    7: ("km", 1e6),
    8: ("microinch", 25.4e-6),
    9: ("mil", 0.0254),
    10: ("yard", 914.4),
    11: ("angstrom", 1e-7),
    12: ("nanometre", 1e-6),
    13: ("micron", 1e-3),
    14: ("decimetre", 100.0),
    15: ("decametre", 1e4),
    16: ("hectometre", 1e5),
    17: ("gigametre", 1e12),
    21: ("US survey foot", 1200.0 / 3937.0 * 1000.0),
}

MAX_ENTITIES = 200000
MAX_WORK = 1000000  # entities and block copies visited, so empty or text-only blocks are bounded too
_MAX_BLOCK_DEPTH = 16
_TEXT_TYPES = {"TEXT", "MTEXT", "ATTDEF", "ATTRIB"}

Tags = List[Tuple[int, str]]


class DxfError(ValueError):
    """The file cannot be read as a DXF drawing."""


# ----------------------------------------------------------------------
# writing
# ----------------------------------------------------------------------

def _num(v: float) -> str:
    s = ("%.9f" % v).rstrip("0").rstrip(".")
    return "0" if s in ("", "-0") else s


def dxf_type(e: Entity) -> str:
    """The R12 entity :func:`write_dxf` writes for ``e``."""
    if isinstance(e, Line):
        return "LINE"
    if isinstance(e, Arc):
        return "ARC"
    if isinstance(e, Circle):
        return "CIRCLE"
    return "POLYLINE"


def write_dxf(entities: Sequence[Entity], layers: Optional[Dict[str, Dict[str, object]]] = None,
              tolerance: float = 0.01, comment: str = "") -> str:
    """DXF R12 text for ``entities`` (coordinates in millimetres).

    ``layers`` maps layer names to ``{"color": ACI color number, "linetype": "CONTINUOUS" or
    "DASHED"}``; layers used by entities but not listed get color 7. Ellipses and splines are
    written as polylines that deviate at most ``tolerance`` from the curve.
    """
    table: Dict[str, Dict[str, object]] = {"0": {"color": 7, "linetype": "CONTINUOUS"}}
    for name, props in (layers or {}).items():
        table[name] = {"color": int(props.get("color", 7)), "linetype": str(props.get("linetype", "CONTINUOUS"))}
    for e in entities:
        table.setdefault(e.layer, {"color": 7, "linetype": "CONTINUOUS"})
    out: List[str] = []

    def tag(code: int, value: object) -> None:
        out.append("%3d\n%s\n" % (code, value))

    def point(x: float, y: float, base: int = 10) -> None:
        tag(base, _num(x))
        tag(base + 10, _num(y))
        tag(base + 20, "0")

    if comment:
        for line in comment.splitlines():
            tag(999, line)
    box = bbox(entities) or (0.0, 0.0, 0.0, 0.0)
    tag(0, "SECTION")
    tag(2, "HEADER")
    tag(9, "$ACADVER")
    tag(1, "AC1009")
    tag(9, "$INSBASE")
    point(0.0, 0.0)
    tag(9, "$EXTMIN")
    point(box[0], box[1])
    tag(9, "$EXTMAX")
    point(box[2], box[3])
    tag(9, "$INSUNITS")
    tag(70, 4)
    tag(9, "$MEASUREMENT")
    tag(70, 1)
    tag(0, "ENDSEC")

    linetypes = {"CONTINUOUS"} | {str(p["linetype"]) for p in table.values()}
    tag(0, "SECTION")
    tag(2, "TABLES")
    tag(0, "TABLE")
    tag(2, "LTYPE")
    tag(70, len(linetypes))
    tag(0, "LTYPE")
    tag(2, "CONTINUOUS")
    tag(70, 0)
    tag(3, "Solid line")
    tag(72, 65)
    tag(73, 0)
    tag(40, "0.0")
    if "DASHED" in linetypes:
        tag(0, "LTYPE")
        tag(2, "DASHED")
        tag(70, 0)
        tag(3, "Dashed __ __ __")
        tag(72, 65)
        tag(73, 2)
        tag(40, "3.0")
        tag(49, "2.0")
        tag(49, "-1.0")
    tag(0, "ENDTAB")
    tag(0, "TABLE")
    tag(2, "LAYER")
    tag(70, len(table))
    for name, props in table.items():
        tag(0, "LAYER")
        tag(2, name)
        tag(70, 0)
        tag(62, props["color"])
        tag(6, props["linetype"])
    tag(0, "ENDTAB")
    tag(0, "ENDSEC")

    tag(0, "SECTION")
    tag(2, "ENTITIES")
    for e in entities:
        if isinstance(e, Line):
            tag(0, "LINE")
            tag(8, e.layer)
            point(*e.start)
            point(*e.end, base=11)
        elif isinstance(e, Circle):
            tag(0, "CIRCLE")
            tag(8, e.layer)
            point(*e.center)
            tag(40, _num(e.radius))
        elif isinstance(e, Arc):
            tag(0, "ARC")
            tag(8, e.layer)
            point(*e.center)
            tag(40, _num(e.radius))
            tag(50, _num(math.degrees(e.start_angle) % 360.0))
            tag(51, _num(math.degrees(e.end_angle) % 360.0))
        else:
            pts = sample(e, tolerance)
            closed = is_closed(e)
            if closed and len(pts) > 2:
                pts = pts[:-1]
            tag(0, "POLYLINE")
            tag(8, e.layer)
            tag(66, 1)
            point(0.0, 0.0)
            tag(70, 1 if closed else 0)
            for x, y in pts:
                tag(0, "VERTEX")
                tag(8, e.layer)
                point(x, y)
            tag(0, "SEQEND")
            tag(8, e.layer)
    tag(0, "ENDSEC")
    tag(0, "EOF")
    return "".join(out)


# ----------------------------------------------------------------------
# reading: tags, sections, records
# ----------------------------------------------------------------------

def _decode(data: bytes) -> str:
    if data.startswith(b"AutoCAD Binary DXF"):
        raise DxfError("binary DXF files are not supported; save the drawing as ASCII DXF")
    if data.startswith(b"\xef\xbb\xbf"):
        data = data[3:]
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


def _tags(text: str) -> Tags:
    lines = text.splitlines()
    tags: Tags = []
    for i in range(0, len(lines) - 1, 2):
        raw = lines[i].strip()
        try:
            code = int(raw)
        except ValueError:
            if not raw and not any(s.strip() for s in lines[i:]):
                break  # trailing blank lines
            raise DxfError("not an ASCII DXF file: line %d should be a group code, found %r" % (i + 1, raw[:40]))
        tags.append((code, lines[i + 1].strip()))
    return tags


def _sections(tags: Tags) -> Dict[str, Tags]:
    out: Dict[str, Tags] = {}
    i, n = 0, len(tags)
    while i < n:
        code, value = tags[i]
        if code == 0 and value == "SECTION":
            name = tags[i + 1][1].upper() if i + 1 < n and tags[i + 1][0] == 2 else ""
            j = i + 2
            while j < n and not (tags[j][0] == 0 and tags[j][1] == "ENDSEC"):
                j += 1
            out.setdefault(name, []).extend(tags[i + 2:j])
            i = j + 1
        elif code == 0 and value == "EOF":
            break
        else:
            i += 1
    return out


def _records(tags: Tags) -> List[Tuple[str, Tags]]:
    out: List[Tuple[str, Tags]] = []
    for code, value in tags:
        if code == 0:
            out.append((value.upper(), []))
        elif out:
            out[-1][1].append((code, value))
    return out


def _get(tags: Tags, code: int, default: Optional[str] = None) -> Optional[str]:
    for c, v in tags:
        if c == code:
            return v
    return default


def _f(tags: Tags, code: int, default: float = 0.0) -> float:
    v = _get(tags, code)
    if v is None:
        return default
    try:
        return float(v)
    except ValueError:
        return default


def _i(tags: Tags, code: int, default: int = 0) -> int:
    try:
        return int(_f(tags, code, float(default)))
    except (OverflowError, ValueError):  # inf or nan
        return default


def _all(tags: Tags, code: int) -> List[float]:
    out = []
    for c, v in tags:
        if c == code:
            try:
                out.append(float(v))
            except ValueError:
                pass
    return out


def _points(tags: Tags, xcode: int) -> List[Tuple[float, float]]:
    """Repeated x/y pairs (codes xcode and xcode + 10) in order."""
    out: List[List[float]] = []
    for c, v in tags:
        try:
            val = float(v)
        except ValueError:
            continue
        if c == xcode:
            out.append([val, 0.0])
        elif c == xcode + 10 and out:
            out[-1][1] = val
    return [(x, y) for x, y in out]


def _decode_unicode(name: str) -> str:
    """DXF R2007+ writes non-ASCII characters as \\U+XXXX."""
    if "\\U+" not in name:
        return name
    out, i = [], 0
    while i < len(name):
        if name.startswith("\\U+", i) and i + 7 <= len(name):
            try:
                out.append(chr(int(name[i + 3:i + 7], 16)))
                i += 7
                continue
            except ValueError:
                pass
        out.append(name[i])
        i += 1
    return "".join(out)


# ----------------------------------------------------------------------
# reading: entities
# ----------------------------------------------------------------------

class _Reader:
    def __init__(self, drawing: Drawing, blocks: Dict[str, Tuple[Tuple[float, float], int, List[Tuple[str, Tags]]]]):
        self.d = drawing
        self.blocks = blocks
        self.count = 0
        self.truncated = False
        self.work = 0
        self.too_complex = False
        self.expanding: List[str] = []  # blocks being expanded (a block that inserts itself never ends)

    def spend(self) -> bool:
        """Count one unit of work; False (and stop) once the limit is reached."""
        self.work += 1
        if self.work > MAX_WORK:
            self.too_complex = self.truncated = True
        return not self.truncated

    def emit(self, e: Optional[Entity], m: Affine, layer: str) -> None:
        if e is None:
            return
        if self.count >= MAX_ENTITIES:
            self.truncated = True
            return
        e.layer = layer
        t = e if m.is_identity() else transform(e, m)
        if t is None:
            return
        if not is_finite(t):
            self.d.skip("curve with invalid numbers")
            return
        self.d.entities.append(t)
        self.count += 1

    def run(self, records: List[Tuple[str, Tags]], m: Affine, parent_layer: Optional[str], depth: int) -> None:
        i, n = 0, len(records)
        while i < n and self.spend():
            kind, tags = records[i]
            i += 1
            if kind == "POLYLINE":
                vertices = []
                while i < n and records[i][0] == "VERTEX":
                    vertices.append(records[i][1])
                    i += 1
                if i < n and records[i][0] == "SEQEND":
                    i += 1
                self.entity(kind, tags, m, parent_layer, depth, vertices)
                continue
            if kind == "INSERT" and _i(tags, 66) == 1:
                while i < n and records[i][0] == "ATTRIB":
                    i += 1
                if i < n and records[i][0] == "SEQEND":
                    i += 1
            if kind in ("SEQEND", "VERTEX", "ATTRIB"):
                continue
            self.entity(kind, tags, m, parent_layer, depth, None)

    def entity(self, kind: str, tags: Tags, m: Affine, parent_layer: Optional[str], depth: int,
               vertices: Optional[List[Tags]]) -> None:
        if self.truncated:
            return
        if _i(tags, 67) == 1:
            self.d.skip("paper space")
            return
        layer = _decode_unicode(_get(tags, 8, "0") or "0")
        if parent_layer is not None and layer == "0":
            layer = parent_layer  # entities on layer 0 in a block take the block reference's layer
        nz = _f(tags, 230, 1.0)
        nx, ny = _f(tags, 210, 0.0), _f(tags, 220, 0.0)
        flat = abs(nx) < 1e-9 and abs(ny) < 1e-9
        if not flat and kind not in ("LINE", "SPLINE", "POINT"):
            self.d.skip("%s not parallel to the XY plane" % kind)
            return
        ocs = m @ Affine(-1.0, 0.0, 0.0, 1.0) if nz < 0 else m  # extrusion (0, 0, -1): x is mirrored

        if kind == "LINE":
            p1, p2 = (_f(tags, 10), _f(tags, 20)), (_f(tags, 11), _f(tags, 21))
            if p1 != p2:
                self.emit(Line(p1, p2), m, layer)
        elif kind == "CIRCLE":
            r = _f(tags, 40)
            if r > 0:
                self.emit(Circle((_f(tags, 10), _f(tags, 20)), r), ocs, layer)
        elif kind == "ARC":
            self.emit(make_arc((_f(tags, 10), _f(tags, 20)), _f(tags, 40), math.radians(_f(tags, 50)),
                               math.radians(_f(tags, 51))), ocs, layer)
        elif kind == "ELLIPSE":
            c = (_f(tags, 10), _f(tags, 20))
            major = (_f(tags, 11), _f(tags, 21))
            ratio = _f(tags, 40, 1.0)
            t0, t1 = _f(tags, 41, 0.0), _f(tags, 42, TAU)
            while t1 <= t0:
                t1 += TAU
            minor_dir = (major[1], -major[0]) if nz < 0 else (-major[1], major[0])
            self.emit(make_ellipse(c, major, (minor_dir[0] * ratio, minor_dir[1] * ratio), t0, t1), m, layer)
        elif kind == "LWPOLYLINE":
            verts: List[List[float]] = []
            for c, v in tags:
                try:
                    val = float(v)
                except ValueError:
                    continue
                if c == 10:
                    verts.append([val, 0.0, 0.0])
                elif c == 20 and verts:
                    verts[-1][1] = val
                elif c == 42 and verts:
                    verts[-1][2] = val
            self.polyline([(x, y, b) for x, y, b in verts], bool(_i(tags, 70) & 1), ocs, layer)
        elif kind == "POLYLINE":
            flags = _i(tags, 70)
            if flags & (16 | 64):
                self.d.skip("POLYLINE mesh")
                return
            verts3 = []
            for vt in vertices or []:
                vflags = _i(vt, 70)
                if vflags & 16:  # spline frame control point, not on the curve
                    continue
                verts3.append((_f(vt, 10), _f(vt, 20), _f(vt, 42)))
            self.polyline(verts3, bool(flags & 1), m if flags & 8 else ocs, layer)
        elif kind == "SPLINE":
            for e in self.spline(tags):
                self.emit(e, m, layer)
        elif kind == "INSERT":
            self.insert(tags, ocs, layer, depth)
        elif kind in _TEXT_TYPES:
            self.d.skip("text (%s)" % kind)
        elif kind in ("POINT",):
            self.d.skip("POINT")
        elif kind in ("VIEWPORT",):
            pass
        else:
            self.d.skip(kind)

    def polyline(self, verts: Sequence[Tuple[float, float, float]], closed: bool, m: Affine, layer: str) -> None:
        pts = list(verts)
        if closed and len(pts) > 1:
            pts.append((pts[0][0], pts[0][1], 0.0))
        for (x1, y1, b), (x2, y2, _) in zip(pts, pts[1:]):
            self.emit(arc_from_bulge((x1, y1), (x2, y2), b), m, layer)

    def spline(self, tags: Tags) -> List[Entity]:
        degree = _i(tags, 71, 3)
        knots = _all(tags, 40)
        weights = _all(tags, 41)
        poles = _points(tags, 10)
        fit = _points(tags, 11)
        flags = _i(tags, 70)
        if degree < 1:
            self.d.skip("SPLINE with degree %d" % degree)
            return []
        if len(poles) > degree:
            n = len(poles)
            if weights and len(weights) != n:
                weights = []
            if len(knots) != n + degree + 1 and flags & 2:  # periodic without repeated poles
                poles = poles + poles[:degree]
                weights = weights + weights[:degree] if weights else []
                n = len(poles)
                knots = [float(k) for k in range(n + degree + 1)]
            if len(knots) != n + degree + 1:
                self.d.skip("SPLINE with an invalid knot vector")
                return []
            try:
                s = clamp_spline(degree, poles, knots, weights or None)
            except (ValueError, ZeroDivisionError):
                self.d.skip("SPLINE with an invalid knot vector")
                return []
            if degree == 1 and s.weights is None:
                return [Line(a, b) for a, b in zip(s.poles, s.poles[1:]) if a != b]
            return [s]
        if len(fit) >= 2:
            if flags & 1 and fit[0] != fit[-1]:
                fit = fit + [fit[0]]
            return _through(fit)
        self.d.skip("SPLINE without control points")
        return []

    def insert(self, tags: Tags, m: Affine, layer: str, depth: int) -> None:
        name = _decode_unicode(_get(tags, 2, "") or "")
        block = self.blocks.get(name.upper())
        if block is None:
            self.d.skip("INSERT of a missing block")
            return
        base, flags, records = block
        if flags & 4:
            self.d.skip("external reference")
            return
        if depth >= _MAX_BLOCK_DEPTH:
            self.d.skip("blocks nested too deeply")
            return
        if name.upper() in self.expanding:
            self.d.skip("block that contains itself")
            return
        ins = (_f(tags, 10), _f(tags, 20))
        sx, sy = _f(tags, 41, 1.0), _f(tags, 42, 1.0)
        rot = _f(tags, 50)
        cols, rows = max(1, _i(tags, 70, 1)), max(1, _i(tags, 71, 1))
        dx, dy = _f(tags, 44), _f(tags, 45)
        if sx == 0 or sy == 0 or not records:
            return
        place = m @ Affine.translate(*ins) @ Affine.rotate(rot)
        local = Affine.scale(sx, sy) @ Affine.translate(-base[0], -base[1])
        self.expanding.append(name.upper())
        try:
            for r in range(rows):
                for c in range(cols):
                    if not self.spend():
                        return
                    self.run(records, place @ Affine.translate(c * dx, r * dy) @ local, layer, depth + 1)
        finally:
            self.expanding.pop()


def _through(points: Sequence[Tuple[float, float]]) -> List[Entity]:
    """A smooth curve through ``points`` (Catmull-Rom as cubic Bezier segments)."""
    pts = list(points)
    closed = len(pts) > 2 and pts[0] == pts[-1]
    out: List[Entity] = []
    n = len(pts)
    for i in range(n - 1):
        p0 = pts[i - 1] if i > 0 else (pts[-2] if closed else pts[0])
        p1, p2 = pts[i], pts[i + 1]
        p3 = pts[i + 2] if i + 2 < n else (pts[1] if closed else pts[-1])
        c1 = (p1[0] + (p2[0] - p0[0]) / 6.0, p1[1] + (p2[1] - p0[1]) / 6.0)
        c2 = (p2[0] - (p3[0] - p1[0]) / 6.0, p2[1] - (p3[1] - p1[1]) / 6.0)
        if p1 != p2:
            out.append(bezier([p1, c1, c2, p2]))
    return out


def read_dxf(data: bytes) -> Drawing:
    """Read an ASCII DXF file into a :class:`Drawing` in millimetres."""
    text = _decode(data)
    sections = _sections(_tags(text))
    if "ENTITIES" not in sections:
        raise DxfError("the file has no ENTITIES section, so it is not a DXF drawing")
    drawing = Drawing()

    header: Dict[str, Tags] = {}
    var = None
    for code, value in sections.get("HEADER", []):
        if code == 9:
            var = value.upper()
            header[var] = []
        elif var is not None:
            header[var].append((code, value))
    try:
        insunits = int(float(_get(header.get("$INSUNITS", []), 70, "0") or 0))
    except ValueError:
        insunits = 0
    if insunits in INSUNITS:
        name, scale = INSUNITS[insunits]
        drawing.unit = "%s ($INSUNITS = %d)" % (name, insunits)
        drawing.scale = scale
    else:
        drawing.unit = "mm (the file does not say which unit it uses, so millimetres were assumed)"
        drawing.unit_from_file = False

    for kind, tags in _records(sections.get("TABLES", [])):
        if kind == "LAYER":
            name = _decode_unicode(_get(tags, 2, "") or "")
            if name and (_i(tags, 70) & 1 or _i(tags, 62, 7) < 0):
                drawing.hidden_layers.append(name)

    blocks: Dict[str, Tuple[Tuple[float, float], int, List[Tuple[str, Tags]]]] = {}
    current: Optional[List[Tuple[str, Tags]]] = None
    for kind, tags in _records(sections.get("BLOCKS", [])):
        if kind == "BLOCK":
            name = _decode_unicode(_get(tags, 2, "") or "").upper()
            current = []
            blocks[name] = ((_f(tags, 10), _f(tags, 20)), _i(tags, 70), current)
        elif kind == "ENDBLK":
            current = None
        elif current is not None:
            current.append((kind, tags))

    reader = _Reader(drawing, blocks)
    reader.run(_records(sections["ENTITIES"]), Affine(), None, 0)
    if reader.too_complex:
        drawing.notes.append("the drawing's block references expand to too many copies; the rest were left out")
    elif reader.truncated:
        drawing.notes.append("the drawing has more than %d curves; the rest were left out" % MAX_ENTITIES)
    if drawing.scale != 1.0:
        s = Affine.scale(drawing.scale)
        drawing.entities = [t for t in (transform(e, s) for e in drawing.entities) if t is not None and is_finite(t)]
    for e in drawing.entities:
        drawing.layers[e.layer] = drawing.layers.get(e.layer, 0) + 1
    return drawing


def dxf_counts(entities: Iterable[Entity]) -> Dict[str, int]:
    """Entity types :func:`write_dxf` writes, e.g. {"LINE": 4, "CIRCLE": 2}."""
    out: Dict[str, int] = {}
    for e in entities:
        k = dxf_type(e)
        out[k] = out.get(k, 0) + 1
    return out

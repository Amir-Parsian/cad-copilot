"""Plane geometry for 2D drawings: entities, transforms, splines and contour analysis.

Standard library only, so it runs in FreeCAD's bundled Python and in unit tests without FreeCAD.
Lengths are in the drawing's units (millimetres once a file has been read), angles are in radians,
arcs run counter-clockwise and the y axis points up.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from typing import Callable, Dict, List, Optional, Sequence, Tuple, Union

Point = Tuple[float, float]
TAU = 2.0 * math.pi
_ANGLE_EPS = 1e-12


# ----------------------------------------------------------------------
# entities
# ----------------------------------------------------------------------

@dataclass
class Line:
    start: Point
    end: Point
    layer: str = "0"


@dataclass
class Arc:
    """Circular arc running counter-clockwise from ``start_angle`` to ``end_angle``.

    ``start_angle`` is in [0, 2 pi) and ``start_angle < end_angle < start_angle + 2 pi``.
    """

    center: Point
    radius: float
    start_angle: float
    end_angle: float
    layer: str = "0"


@dataclass
class Circle:
    center: Point
    radius: float
    layer: str = "0"


@dataclass
class Ellipse:
    """Elliptical arc ``P(t) = center + u cos t + v sin t`` for ``t0 <= t <= t1`` (counter-clockwise).

    ``u`` and ``v`` are conjugate semi-diameters with ``cross(u, v) > 0``; they are perpendicular
    when they are the ellipse's axes. A full ellipse has ``t1 - t0 == 2 pi``.
    """

    center: Point
    u: Point
    v: Point
    t0: float = 0.0
    t1: float = TAU
    layer: str = "0"


@dataclass
class Spline:
    """Clamped, non-periodic B-spline: ``len(knots) == len(poles) + degree + 1``.

    ``weights`` is None for a non-rational spline. A Bezier curve is a spline with knots
    ``[0] * (degree + 1) + [1] * (degree + 1)``.
    """

    degree: int
    poles: List[Point]
    knots: List[float]
    weights: Optional[List[float]] = None
    layer: str = "0"


Entity = Union[Line, Arc, Circle, Ellipse, Spline]


@dataclass
class Drawing:
    """A drawing read from a file, converted to millimetres (y up)."""

    entities: List[Entity] = field(default_factory=list)
    layers: Dict[str, int] = field(default_factory=dict)  # layer -> number of curves on it
    hidden_layers: List[str] = field(default_factory=list)  # switched off or frozen in the file
    unit: str = "mm"  # what one drawing unit was taken to be, for the user
    scale: float = 1.0  # millimetres per drawing unit (already applied to ``entities``)
    unit_from_file: bool = True  # False when the file did not say and ``unit`` is an assumption
    skipped: Dict[str, int] = field(default_factory=dict)  # left out, e.g. {"TEXT": 3}
    notes: List[str] = field(default_factory=list)

    def skip(self, kind: str, n: int = 1) -> None:
        self.skipped[kind] = self.skipped.get(kind, 0) + n


# ----------------------------------------------------------------------
# small vector helpers
# ----------------------------------------------------------------------

def _sub(a: Point, b: Point) -> Point:
    return (a[0] - b[0], a[1] - b[1])


def _add(a: Point, b: Point) -> Point:
    return (a[0] + b[0], a[1] + b[1])


def _mul(a: Point, s: float) -> Point:
    return (a[0] * s, a[1] * s)


def _dot(a: Point, b: Point) -> float:
    return a[0] * b[0] + a[1] * b[1]


def _cross(a: Point, b: Point) -> float:
    return a[0] * b[1] - a[1] * b[0]


def _norm(a: Point) -> float:
    return math.hypot(a[0], a[1])


def dist(a: Point, b: Point) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


def _polar(center: Point, r: float, angle: float) -> Point:
    return (center[0] + r * math.cos(angle), center[1] + r * math.sin(angle))


def _angle(center: Point, p: Point) -> float:
    return math.atan2(p[1] - center[1], p[0] - center[0])


def _ccw_between(a: float, m: float, b: float) -> bool:
    """True if angle ``m`` lies on the counter-clockwise sweep from ``a`` to ``b``."""
    return (m - a) % TAU < (b - a) % TAU


def _seg_dist(p: Point, a: Point, b: Point) -> float:
    """Distance from ``p`` to the segment ``a``-``b``."""
    d = _sub(b, a)
    ll = _dot(d, d)
    if ll <= 0.0:
        return dist(p, a)
    t = max(0.0, min(1.0, _dot(_sub(p, a), d) / ll))
    return dist(p, (a[0] + d[0] * t, a[1] + d[1] * t))


# ----------------------------------------------------------------------
# affine transforms
# ----------------------------------------------------------------------

class Affine:
    """``x' = a x + c y + e``, ``y' = b x + d y + f`` (the order SVG's ``matrix()`` uses)."""

    __slots__ = ("a", "b", "c", "d", "e", "f")

    def __init__(self, a: float = 1.0, b: float = 0.0, c: float = 0.0, d: float = 1.0, e: float = 0.0,
                 f: float = 0.0) -> None:
        self.a, self.b, self.c, self.d, self.e, self.f = float(a), float(b), float(c), float(d), float(e), float(f)

    @classmethod
    def translate(cls, tx: float, ty: float = 0.0) -> "Affine":
        return cls(1, 0, 0, 1, tx, ty)

    @classmethod
    def scale(cls, sx: float, sy: Optional[float] = None) -> "Affine":
        return cls(sx, 0, 0, sx if sy is None else sy)

    @classmethod
    def rotate(cls, degrees: float, cx: float = 0.0, cy: float = 0.0) -> "Affine":
        a = math.radians(degrees)
        rot = cls(math.cos(a), math.sin(a), -math.sin(a), math.cos(a))
        if cx or cy:
            return cls.translate(cx, cy) @ rot @ cls.translate(-cx, -cy)
        return rot

    @classmethod
    def skew_x(cls, degrees: float) -> "Affine":
        return cls(1, 0, math.tan(math.radians(degrees)), 1)

    @classmethod
    def skew_y(cls, degrees: float) -> "Affine":
        return cls(1, math.tan(math.radians(degrees)), 0, 1)

    def __matmul__(self, o: "Affine") -> "Affine":
        """``self @ o`` applies ``o`` first, then ``self``."""
        return Affine(
            self.a * o.a + self.c * o.b, self.b * o.a + self.d * o.b,
            self.a * o.c + self.c * o.d, self.b * o.c + self.d * o.d,
            self.a * o.e + self.c * o.f + self.e, self.b * o.e + self.d * o.f + self.f,
        )

    def apply(self, p: Point) -> Point:
        return (self.a * p[0] + self.c * p[1] + self.e, self.b * p[0] + self.d * p[1] + self.f)

    def linear(self, v: Point) -> Point:
        return (self.a * v[0] + self.c * v[1], self.b * v[0] + self.d * v[1])

    @property
    def det(self) -> float:
        return self.a * self.d - self.b * self.c

    def is_identity(self) -> bool:
        return (self.a, self.b, self.c, self.d, self.e, self.f) == (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)

    def __repr__(self) -> str:
        return "Affine(%g, %g, %g, %g, %g, %g)" % (self.a, self.b, self.c, self.d, self.e, self.f)


def transform(e: Entity, m: Affine) -> Optional[Entity]:
    """``e`` mapped by ``m``. Circles and arcs become ellipses under non-uniform scaling or shear.

    Returns None if the entity collapses (a zero scale).
    """
    if isinstance(e, Line):
        return Line(m.apply(e.start), m.apply(e.end), e.layer)
    if isinstance(e, Circle):
        r = e.radius
        return make_ellipse(m.apply(e.center), m.linear((r, 0.0)), m.linear((0.0, r)), 0.0, TAU, e.layer)
    if isinstance(e, Arc):
        r = e.radius
        return make_ellipse(m.apply(e.center), m.linear((r, 0.0)), m.linear((0.0, r)), e.start_angle, e.end_angle,
                            e.layer)
    if isinstance(e, Ellipse):
        return make_ellipse(m.apply(e.center), m.linear(e.u), m.linear(e.v), e.t0, e.t1, e.layer)
    if isinstance(e, Spline):
        return replace(e, poles=[m.apply(p) for p in e.poles])
    raise TypeError("not a drawing entity: %r" % (e,))


def transform_all(entities: Sequence[Entity], m: Affine) -> List[Entity]:
    out = []
    for e in entities:
        t = transform(e, m)
        if t is not None:
            out.append(t)
    return out


# ----------------------------------------------------------------------
# constructors that normalise their input
# ----------------------------------------------------------------------

def make_arc(center: Point, radius: float, start: float, end: float, layer: str = "0") -> Optional[Entity]:
    """Arc counter-clockwise from ``start`` to ``end`` (radians).

    A whole turn (``end - start`` a non-zero multiple of 2 pi) gives a :class:`Circle`; equal angles
    give None, like DXF readers treat them.
    """
    if not radius > 0 or abs(end - start) < _ANGLE_EPS:
        return None
    sweep = math.fmod(end - start, TAU)
    if sweep < 0:
        sweep += TAU
    if sweep < _ANGLE_EPS or sweep > TAU - _ANGLE_EPS:
        return Circle(center, radius, layer)
    start = start % TAU
    return Arc(center, radius, start, start + sweep, layer)


def make_ellipse(center: Point, u: Point, v: Point, t0: float = 0.0, t1: float = TAU,
                 layer: str = "0") -> Optional[Entity]:
    """Elliptical arc from conjugate semi-diameters, normalised to run counter-clockwise.

    Circular input gives a :class:`Circle` or :class:`Arc`; a flat (degenerate) ellipse gives None.
    """
    if t1 < t0:
        t0, t1 = t1, t0
    if t1 - t0 < _ANGLE_EPS:
        return None
    full = t1 - t0 > TAU - 1e-9
    size = max(_norm(u), _norm(v))
    det = _cross(u, v)
    if size <= 0 or abs(det) <= 1e-12 * size * size:
        return None
    if det < 0:  # clockwise: walk the same points with v reversed
        v = (-v[0], -v[1])
        t0, t1 = -t1, -t0
    lu, lv = _norm(u), _norm(v)
    if abs(lu - lv) <= 1e-9 * size and abs(_dot(u, v)) <= 1e-9 * size * size:
        r = 0.5 * (lu + lv)
        if full:
            return Circle(center, r, layer)
        a = math.atan2(u[1], u[0])
        return make_arc(center, r, a + t0, a + t1, layer)
    shift = math.floor(t0 / TAU) * TAU  # t0 in [0, 2 pi)
    t0, t1 = t0 - shift, t1 - shift
    if full:
        t1 = t0 + TAU
    return Ellipse(center, u, v, t0, t1, layer)


def ellipse_axes(e: Ellipse) -> Tuple[Point, Point, float]:
    """``(major, minor, shift)``: perpendicular semi-axes with ``|major| >= |minor|`` and the parameter
    shift, so that ``P(t) = center + major cos(t - shift) + minor sin(t - shift)``."""
    u, v = e.u, e.v
    shift = 0.5 * math.atan2(2.0 * _dot(u, v), _dot(u, u) - _dot(v, v))
    c, s = math.cos(shift), math.sin(shift)
    major = (u[0] * c + v[0] * s, u[1] * c + v[1] * s)
    minor = (-u[0] * s + v[0] * c, -u[1] * s + v[1] * c)
    return major, minor, shift


def arc_from_bulge(p1: Point, p2: Point, bulge: float, layer: str = "0") -> Optional[Entity]:
    """The segment of a DXF polyline from ``p1`` to ``p2`` with ``bulge`` (tan of a quarter of the
    included angle; positive is counter-clockwise)."""
    chord = dist(p1, p2)
    if chord < 1e-12:
        return None
    if abs(bulge) < 1e-12:
        return Line(p1, p2, layer)
    r = chord * (1.0 + bulge * bulge) / (4.0 * bulge)  # signed
    a = _angle(p1, p2) + math.pi / 2.0 - 2.0 * math.atan(bulge)
    c = _polar(p1, r, a)
    if bulge > 0:
        return make_arc(c, abs(r), _angle(c, p1), _angle(c, p2), layer)
    return make_arc(c, abs(r), _angle(c, p2), _angle(c, p1), layer)


def arc_through(p1: Point, pm: Point, p2: Point, layer: str = "0", center: Optional[Point] = None,
                radius: Optional[float] = None) -> Optional[Entity]:
    """Arc from ``p1`` through ``pm`` to ``p2`` (a Line if the points are collinear).

    With ``center`` and ``radius`` given (a curve already known to be circular), only the sweep is
    taken from the points.
    """
    if center is None:
        d = 2.0 * _cross(_sub(pm, p1), _sub(p2, p1))
        scale = max(dist(p1, pm), dist(pm, p2), dist(p1, p2))
        if scale <= 0:
            return None
        if abs(d) <= 1e-12 * scale * scale:
            return Line(p1, p2, layer) if dist(p1, p2) > 0 else None
        b, c2 = _sub(pm, p1), _sub(p2, p1)
        bb, cc = _dot(b, b), _dot(c2, c2)
        ux = (c2[1] * bb - b[1] * cc) / d
        uy = (b[0] * cc - c2[0] * bb) / d
        center = (p1[0] + ux, p1[1] + uy)
        radius = math.hypot(ux, uy)
    elif radius is None:
        radius = dist(center, p1)
    a1, am, a2 = _angle(center, p1), _angle(center, pm), _angle(center, p2)
    if _ccw_between(a1, am, a2):
        return make_arc(center, radius, a1, a2, layer)
    return make_arc(center, radius, a2, a1, layer)


def bezier(points: Sequence[Point], layer: str = "0") -> Spline:
    """A Bezier curve (2 to 4 control points) as a spline."""
    d = len(points) - 1
    return Spline(d, [tuple(p) for p in points], [0.0] * (d + 1) + [1.0] * (d + 1), None, layer)


# ----------------------------------------------------------------------
# splines
# ----------------------------------------------------------------------

def _span(knots: Sequence[float], p: int, n: int, t: float) -> int:
    """Index k with knots[k] <= t < knots[k+1] inside the curve's domain (n = number of poles)."""
    if t >= knots[n]:
        k = n - 1
        while k > p and knots[k] >= knots[k + 1]:
            k -= 1
        return k
    lo, hi = p, n - 1
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if knots[mid] <= t:
            lo = mid
        else:
            hi = mid - 1
    return lo


def _homogeneous(s: Spline) -> List[Tuple[float, float, float]]:
    w = s.weights or [1.0] * len(s.poles)
    return [(p[0] * wi, p[1] * wi, wi) for p, wi in zip(s.poles, w)]


def _from_homogeneous(h: Sequence[Tuple[float, float, float]]) -> Tuple[List[Point], Optional[List[float]]]:
    poles = [(x / w, y / w) for x, y, w in h]
    weights = [w for _, _, w in h]
    if all(abs(w - 1.0) < 1e-12 for w in weights):
        return poles, None
    return poles, weights


def spline_domain(s: Spline) -> Tuple[float, float]:
    return s.knots[s.degree], s.knots[len(s.poles)]


def spline_point(s: Spline, t: float) -> Point:
    """De Boor evaluation (rational splines in homogeneous coordinates)."""
    p, n, U = s.degree, len(s.poles), s.knots
    t = min(max(t, U[p]), U[n])
    k = _span(U, p, n, t)
    h = _homogeneous(s)
    d = [list(h[j + k - p]) for j in range(p + 1)]
    for r in range(1, p + 1):
        for j in range(p, r - 1, -1):
            lo, hi = U[j + k - p], U[j + 1 + k - r]
            alpha = 0.0 if hi == lo else (t - lo) / (hi - lo)
            d[j] = [(1.0 - alpha) * a + alpha * b for a, b in zip(d[j - 1], d[j])]
    x, y, w = d[p]
    return (x / w, y / w)


def _insert_knot(p: int, h: List[Tuple[float, float, float]], U: List[float], t: float):
    k = len(U) - 2
    while k > 0 and U[k] > t:
        k -= 1
    while k < len(U) - 2 and U[k + 1] <= t:
        k += 1
    s = sum(1 for u in U[:k + 1] if u == t)  # multiplicity t already has
    out = []
    for i in range(len(h) + 1):
        if i <= k - p:
            out.append(h[i])
        elif i <= k - s:
            den = U[i + p] - U[i]
            a = 0.0 if den == 0 else (t - U[i]) / den
            out.append(tuple((1.0 - a) * x + a * y for x, y in zip(h[i - 1], h[i])))
        else:
            out.append(h[i - 1])
    return out, U[:k + 1] + [t] + U[k + 1:]


def _multiplicity(U: Sequence[float], t: float, eps: float) -> int:
    return sum(1 for u in U if abs(u - t) <= eps)


def clamp_spline(degree: int, poles: Sequence[Point], knots: Sequence[float], weights: Optional[Sequence[float]] = None,
                 layer: str = "0") -> Spline:
    """A clamped spline for the same curve as an unclamped (for example uniform) knot vector."""
    p, n = degree, len(poles)
    if len(knots) != n + p + 1:
        raise ValueError("a degree %d spline with %d poles needs %d knots, got %d" % (p, n, n + p + 1, len(knots)))
    U = [float(k) for k in knots]
    s = Spline(p, [tuple(q) for q in poles], U, list(weights) if weights else None, layer)
    a, b = U[p], U[n]
    eps = 1e-12 * max(1.0, abs(a), abs(b))
    h = _homogeneous(s)
    while _multiplicity(U, a, eps) < p + 1:
        h, U = _insert_knot(p, h, U, a)
    first = next(i for i, u in enumerate(U) if abs(u - a) <= eps)
    h, U = h[first:], U[first:]
    while _multiplicity(U, b, eps) < p + 1:
        h, U = _insert_knot(p, h, U, b)
    last = max(i for i, u in enumerate(U) if abs(u - b) <= eps)
    U = U[:last + 1]
    h = h[:len(U) - p - 1]
    poles2, w2 = _from_homogeneous(h)
    return Spline(p, poles2, U, w2, layer)


def bezier_segments(s: Spline) -> List[List[Point]]:
    """Split a non-rational clamped spline into Bezier segments (lists of degree + 1 control points)."""
    p = s.degree
    h = _homogeneous(s)
    U = list(s.knots)
    a, b = spline_domain(s)
    eps = 1e-12 * max(1.0, abs(a), abs(b))
    interior = []
    for u in U[p + 1:len(U) - p - 1]:
        if a + eps < u < b - eps and (not interior or abs(u - interior[-1]) > eps):
            interior.append(u)
    for u in interior:
        while _multiplicity(U, u, eps) < p:
            h, U = _insert_knot(p, h, U, u)
    poles = [(x / w, y / w) for x, y, w in h]
    return [poles[i:i + p + 1] for i in range(0, len(poles) - p, p)]


# ----------------------------------------------------------------------
# points on entities
# ----------------------------------------------------------------------

def start_point(e: Entity) -> Point:
    if isinstance(e, Line):
        return e.start
    if isinstance(e, Arc):
        return _polar(e.center, e.radius, e.start_angle)
    if isinstance(e, Circle):
        return (e.center[0] + e.radius, e.center[1])
    if isinstance(e, Ellipse):
        return ellipse_point(e, e.t0)
    return spline_point(e, spline_domain(e)[0])


def end_point(e: Entity) -> Point:
    if isinstance(e, Line):
        return e.end
    if isinstance(e, Arc):
        return _polar(e.center, e.radius, e.end_angle)
    if isinstance(e, Circle):
        return start_point(e)
    if isinstance(e, Ellipse):
        return ellipse_point(e, e.t1)
    return spline_point(e, spline_domain(e)[1])


def mid_point(e: Entity) -> Point:
    if isinstance(e, Line):
        return ((e.start[0] + e.end[0]) / 2.0, (e.start[1] + e.end[1]) / 2.0)
    if isinstance(e, Arc):
        return _polar(e.center, e.radius, (e.start_angle + e.end_angle) / 2.0)
    if isinstance(e, Circle):
        return (e.center[0] - e.radius, e.center[1])
    if isinstance(e, Ellipse):
        return ellipse_point(e, (e.t0 + e.t1) / 2.0)
    a, b = spline_domain(e)
    return spline_point(e, (a + b) / 2.0)


def ellipse_point(e: Ellipse, t: float) -> Point:
    c, s = math.cos(t), math.sin(t)
    return (e.center[0] + e.u[0] * c + e.v[0] * s, e.center[1] + e.u[1] * c + e.v[1] * s)


def is_closed(e: Entity, tol: float = 1e-9) -> bool:
    """True for entities that are a closed loop on their own."""
    if isinstance(e, Circle):
        return True
    if isinstance(e, Ellipse):
        return e.t1 - e.t0 > TAU - 1e-9
    if isinstance(e, Spline):
        return dist(start_point(e), end_point(e)) <= tol
    return False


_HUGE = 1e15  # mm: larger coordinates (a million km) only come from damaged files


def is_finite(e: Entity) -> bool:
    """False if any coordinate or parameter is infinite, not a number or absurdly large (damaged files)."""
    if isinstance(e, Line):
        vals = [*e.start, *e.end]
    elif isinstance(e, Arc):
        vals = [*e.center, e.radius, e.start_angle, e.end_angle]
    elif isinstance(e, Circle):
        vals = [*e.center, e.radius]
    elif isinstance(e, Ellipse):
        vals = [*e.center, *e.u, *e.v, e.t0, e.t1]
    else:
        vals = [c for p in e.poles for c in p] + list(e.knots) + list(e.weights or [])
    return all(math.isfinite(v) and abs(v) < _HUGE for v in vals)


def kind(e: Entity) -> str:
    return {Line: "line", Arc: "arc", Circle: "circle", Ellipse: "ellipse", Spline: "spline"}[type(e)]


def counts(entities: Sequence[Entity]) -> Dict[str, int]:
    out: Dict[str, int] = {}
    for e in entities:
        k = kind(e) + "s"
        out[k] = out.get(k, 0) + 1
    return out


# ----------------------------------------------------------------------
# sampling and bounding boxes
# ----------------------------------------------------------------------

MAX_SAMPLES = 100000  # points per arc or ellipse, whatever the tolerance


def _angle_step(radius: float, tol: float, sweep: float) -> float:
    if radius <= tol:
        return math.pi / 2.0
    x = tol / radius
    step = 2.0 * math.acos(1.0 - x) if x > 1e-8 else 2.0 * math.sqrt(2.0 * x)
    return min(math.pi / 4.0, max(step, sweep / MAX_SAMPLES))


def _adaptive(f: Callable[[float], Point], t0: float, t1: float, tol: float, out: List[Point], depth: int = 0) -> None:
    p0, p1 = f(t0), f(t1)
    tm = 0.5 * (t0 + t1)
    pm = f(tm)
    q1 = f(0.5 * (t0 + tm))
    q3 = f(0.5 * (tm + t1))
    if depth < 16 and max(_seg_dist(pm, p0, p1), _seg_dist(q1, p0, p1), _seg_dist(q3, p0, p1)) > tol:
        _adaptive(f, t0, tm, tol, out, depth + 1)
        _adaptive(f, tm, t1, tol, out, depth + 1)
    else:
        out.append(p1)


def sample(e: Entity, tol: float) -> List[Point]:
    """Points along ``e`` such that the polyline through them deviates at most about ``tol``."""
    tol = max(tol, 1e-9)
    if isinstance(e, Line):
        return [e.start, e.end]
    if isinstance(e, (Arc, Circle)):
        a0, a1 = (e.start_angle, e.end_angle) if isinstance(e, Arc) else (0.0, TAU)
        n = max(2 if isinstance(e, Arc) else 8,
                min(MAX_SAMPLES, int(math.ceil((a1 - a0) / _angle_step(e.radius, tol, a1 - a0)))))
        pts = [_polar(e.center, e.radius, a0 + (a1 - a0) * i / n) for i in range(n + 1)]
        if isinstance(e, Circle):
            pts[-1] = pts[0]
        return pts
    if isinstance(e, Ellipse):
        r = max(_norm(e.u), _norm(e.v))
        n = max(8, min(MAX_SAMPLES, int(math.ceil((e.t1 - e.t0) / _angle_step(r, tol * 0.5, e.t1 - e.t0)))))
        pts = [ellipse_point(e, e.t0 + (e.t1 - e.t0) * i / n) for i in range(n + 1)]
        if is_closed(e):
            pts[-1] = pts[0]
        return pts
    # spline: adaptive subdivision of every knot span
    p, n, U = e.degree, len(e.poles), e.knots
    pts = [spline_point(e, U[p])]
    for i in range(p, n):
        if U[i + 1] > U[i]:
            for j in range(4):
                a = U[i] + (U[i + 1] - U[i]) * j / 4.0
                b = U[i] + (U[i + 1] - U[i]) * (j + 1) / 4.0
                _adaptive(lambda t: spline_point(e, t), a, b, tol, pts)
    return pts


def bbox(entities: Sequence[Entity]) -> Optional[Tuple[float, float, float, float]]:
    """(xmin, ymin, xmax, ymax), or None for no entities."""
    xs: List[float] = []
    ys: List[float] = []

    def add(p: Point) -> None:
        xs.append(p[0])
        ys.append(p[1])

    for e in entities:
        if isinstance(e, Line):
            add(e.start)
            add(e.end)
        elif isinstance(e, Circle):
            add((e.center[0] - e.radius, e.center[1] - e.radius))
            add((e.center[0] + e.radius, e.center[1] + e.radius))
        elif isinstance(e, Arc):
            add(start_point(e))
            add(end_point(e))
            for k in range(4):
                a = k * math.pi / 2.0
                if _ccw_between(e.start_angle, a, e.end_angle):
                    add(_polar(e.center, e.radius, a))
        elif isinstance(e, Ellipse):
            add(ellipse_point(e, e.t0))
            add(ellipse_point(e, e.t1))
            for base in (math.atan2(e.v[0], e.u[0]), math.atan2(e.v[1], e.u[1])):
                # stationary points of x(t) and y(t): base + k pi, for every k inside [t0, t1]
                for k in range(int(math.floor((e.t0 - base) / math.pi)), int(math.ceil((e.t1 - base) / math.pi)) + 1):
                    t = base + k * math.pi
                    if e.t0 < t < e.t1:
                        add(ellipse_point(e, t))
        else:
            px = [q[0] for q in e.poles]
            py = [q[1] for q in e.poles]
            span = math.hypot(max(px) - min(px), max(py) - min(py)) or 1.0
            for q in sample(e, span * 1e-5):
                add(q)
    if not xs:
        return None
    return (min(xs), min(ys), max(xs), max(ys))


# ----------------------------------------------------------------------
# arcs from points
# ----------------------------------------------------------------------

def _fit_run(points: Sequence[Point], i: int, j: int, tol: float, layer: str) -> Optional[Entity]:
    a, b = points[i], points[j]
    if all(_seg_dist(points[k], a, b) <= tol for k in range(i + 1, j)):
        return Line(a, b, layer) if dist(a, b) > 0 else None
    if j - i < 2:
        return None
    arc = arc_through(a, points[(i + j) // 2], b, layer)
    if not isinstance(arc, Arc) or arc.radius > 1e7:
        return None
    for k in range(i + 1, j):
        q = points[k]
        if abs(dist(q, arc.center) - arc.radius) > tol or not _ccw_between(
                arc.start_angle - 1e-9, _angle(arc.center, q), arc.end_angle + 1e-9):
            return None
    return arc


def fit_arcs(points: Sequence[Point], tol: float, layer: str = "0") -> List[Entity]:
    """Lines and arcs through a polyline sampled densely from a smooth curve, within ``tol``.

    Consecutive pieces share their end points exactly, so the result stays connected.
    """
    pts = [tuple(p) for p in points]
    cleaned = [pts[0]] if pts else []
    for p in pts[1:]:
        if dist(p, cleaned[-1]) > 1e-12:
            cleaned.append(p)
    pts = cleaned
    out: List[Entity] = []
    i, n = 0, len(pts)
    while i < n - 1:
        good, good_e = i + 1, _fit_run(pts, i, i + 1, tol, layer)
        bad = None
        step = 2
        while True:
            j = min(i + step, n - 1)
            if j <= good:
                break
            e = _fit_run(pts, i, j, tol, layer)
            if e is None:
                bad = j
                break
            good, good_e = j, e
            if j == n - 1:
                break
            step *= 2
        if bad is not None:
            while bad - good > 1:
                mid = (good + bad) // 2
                e = _fit_run(pts, i, mid, tol, layer)
                if e is None:
                    bad = mid
                else:
                    good, good_e = mid, e
        if good_e is not None:
            out.append(good_e)
        i = good
    return out


# ----------------------------------------------------------------------
# joining end points and analysing contours
# ----------------------------------------------------------------------

class Clusters:
    """End points merged when they lie within ``tol`` of the first point of a cluster."""

    def __init__(self, tol: float) -> None:
        self.tol = max(tol, 1e-12)
        self.points: List[Point] = []
        self._grid: Dict[Tuple[int, int], List[int]] = {}

    def _cell(self, v: float) -> int:
        q = v / self.tol
        return int(math.floor(q)) if abs(q) < 1e18 else int(math.copysign(1e18, q))

    def add(self, p: Point) -> int:
        cx, cy = self._cell(p[0]), self._cell(p[1])
        best, best_d = -1, self.tol
        for gx in (cx - 1, cx, cx + 1):
            for gy in (cy - 1, cy, cy + 1):
                for idx in self._grid.get((gx, gy), ()):
                    d = dist(self.points[idx], p)
                    if d <= best_d:
                        best, best_d = idx, d
        if best >= 0:
            return best
        self.points.append(p)
        self._grid.setdefault((cx, cy), []).append(len(self.points) - 1)
        return len(self.points) - 1


# Entities whose end points are hardest to move win when end points are joined.
_PRIORITY = {Ellipse: 0, Arc: 1, Spline: 2, Line: 3, Circle: 4}


def _graph(entities: Sequence[Entity], tol: float):
    """(clusters, {entity index: (start cluster, end cluster)}) for the open entities."""
    clusters = Clusters(tol)
    ends: Dict[int, Tuple[int, int]] = {}
    order = sorted(range(len(entities)), key=lambda i: _PRIORITY[type(entities[i])])
    for i in order:
        e = entities[i]
        if is_closed(e, tol):
            continue
        ends[i] = (clusters.add(start_point(e)), clusters.add(end_point(e)))
    return clusters, ends


def snap_endpoints(entities: Sequence[Entity], tol: float) -> List[Entity]:
    """Close gaps up to ``tol`` between end points so that they coincide exactly.

    Lines and spline ends are moved, arcs are refitted through the joined end points and their
    middle; curves that shrink to nothing are dropped.
    """
    clusters, ends = _graph(entities, tol)
    out: List[Entity] = []
    for i, e in enumerate(entities):
        if i not in ends:
            if isinstance(e, Spline) and e.poles[-1] != e.poles[0]:  # closed within tol: close it exactly
                e = replace(e, poles=list(e.poles[:-1]) + [e.poles[0]])
            out.append(e)
            continue
        s, t = (clusters.points[c] for c in ends[i])
        if s == start_point(e) and t == end_point(e):
            out.append(e)
            continue
        if isinstance(e, Line):
            if s != t:
                out.append(Line(s, t, e.layer))
        elif isinstance(e, Arc):
            if s != t:
                a = arc_through(s, mid_point(e), t, e.layer)
                if a is not None:
                    out.append(a)
            elif e.end_angle - e.start_angle > math.pi:
                out.append(Circle(e.center, e.radius, e.layer))
        elif isinstance(e, Spline):
            poles = list(e.poles)
            poles[0], poles[-1] = s, t
            out.append(replace(e, poles=poles))
        else:
            out.append(e)
    return out


def _key(e: Entity, digits: int) -> tuple:
    def rp(p: Point) -> Tuple[float, float]:
        return (round(p[0], digits) + 0.0, round(p[1], digits) + 0.0)

    if isinstance(e, Circle):
        return ("c", rp(e.center), round(e.radius, digits))
    a, b = sorted([rp(start_point(e)), rp(end_point(e))])
    if isinstance(e, Ellipse):
        major, minor, _ = ellipse_axes(e)
        angle = round(math.atan2(major[1], major[0]) % math.pi, digits)
        shape = (rp(e.center), round(math.hypot(*major), digits), round(math.hypot(*minor), digits), angle)
        return ("e",) + shape + ((None,) if is_closed(e) else (a, b, rp(mid_point(e))))
    if isinstance(e, Spline):
        poles = [rp(p) for p in e.poles]
        return ("s", e.degree, min(tuple(poles), tuple(reversed(poles))))
    return (kind(e), a, b, rp(mid_point(e)))


def dedupe(entities: Sequence[Entity], digits: int = 6, against: Sequence[Entity] = ()) -> List[Entity]:
    """Drop entities that repeat an earlier one, or one in ``against`` (same geometry, any direction
    or layer)."""
    seen = {_key(e, digits) for e in against}
    out = []
    for e in entities:
        key = _key(e, digits)
        if key not in seen:
            seen.add(key)
            out.append(e)
    return out


def drop_tiny(entities: Sequence[Entity], tol: float) -> List[Entity]:
    """Remove curves shorter than ``tol`` (zero-length lines, degenerate arcs)."""
    out = []
    for e in entities:
        if isinstance(e, Circle):
            if e.radius > tol:
                out.append(e)
        elif is_closed(e, tol) or dist(start_point(e), end_point(e)) > tol or dist(start_point(e), mid_point(e)) > tol:
            out.append(e)
    return out


def analyze(entities: Sequence[Entity], tol: float, gap_limit: float, max_gaps: int = 10) -> Dict[str, object]:
    """Closed and open contours, open ends, nearby gaps and branch points (more than two curves meet)."""
    clusters, ends = _graph(entities, tol)
    closed = sum(1 for i, e in enumerate(entities) if i not in ends)
    parent = list(range(len(clusters.points)))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    degree = [0] * len(clusters.points)
    for a, b in ends.values():
        degree[a] += 1
        degree[b] += 1
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[ra] = rb
    comps: Dict[int, List[int]] = {}
    for c in range(len(clusters.points)):
        if degree[c]:
            comps.setdefault(find(c), []).append(c)
    open_count = branched = 0
    for members in comps.values():
        degs = [degree[c] for c in members]
        if max(degs) >= 3:
            branched += 1
        elif min(degs) == 1:
            open_count += 1
        else:
            closed += 1
    open_ends = [clusters.points[c] for c in range(len(clusters.points)) if degree[c] == 1]
    branch_points = [clusters.points[c] for c in range(len(clusters.points)) if degree[c] >= 3]
    gaps = []
    used = set()
    candidates = open_ends[:500]
    pairs = []
    for i, p in enumerate(candidates):
        best, best_d = -1, None
        for j, q in enumerate(candidates):
            if i != j:
                d = dist(p, q)
                if best_d is None or d < best_d:
                    best, best_d = j, d
        if best >= 0 and best_d is not None and best_d <= gap_limit:
            pairs.append((best_d, min(i, best), max(i, best)))
    for d, i, j in sorted(pairs):
        if i in used or j in used:
            continue
        used.update((i, j))
        gaps.append((candidates[i], candidates[j], d))
    return {
        "closed": closed,
        "open": open_count,
        "branched": branched,
        "open_ends": open_ends,
        "gaps": gaps[:max_gaps],
        "branch_points": branch_points,
    }


def chain(entities: Sequence[Entity], tol: float) -> List[Tuple[List[Tuple[Entity, bool]], bool]]:
    """Group entities into connected runs for drawing as paths.

    Returns ``[(segments, closed)]`` where each segment is ``(entity, forward)``; ``forward`` is
    False when the entity is walked from its end to its start.
    """
    clusters, ends = _graph(entities, tol)
    out: List[Tuple[List[Tuple[Entity, bool]], bool]] = []
    for i, e in enumerate(entities):
        if i not in ends:
            out.append(([(e, True)], True))
    at: Dict[int, List[int]] = {}
    for i in sorted(ends):
        a, b = ends[i]
        at.setdefault(a, []).append(i)
        if b != a:
            at.setdefault(b, []).append(i)
    used = set()

    def walk(c: int) -> None:
        start = c
        segs: List[Tuple[Entity, bool]] = []
        while True:
            nxt = next((i for i in at.get(c, ()) if i not in used), None)
            if nxt is None:
                break
            used.add(nxt)
            a, b = ends[nxt]
            forward = a == c
            segs.append((entities[nxt], forward))
            c = b if forward else a
        if segs:
            out.append((segs, c == start))

    degree = {c: len(v) for c, v in at.items()}
    for c in sorted(at, key=lambda c: (degree[c] == 2, c)):
        while any(i not in used for i in at[c]):
            walk(c)
    return out


def circle_summary(entities: Sequence[Entity], digits: int = 3, limit: int = 10) -> List[Dict[str, float]]:
    """Full circles grouped by diameter, most frequent first."""
    groups: Dict[float, int] = {}
    for e in entities:
        if isinstance(e, Circle):
            d = round(2.0 * e.radius, digits)
            groups[d] = groups.get(d, 0) + 1
    items = sorted(groups.items(), key=lambda kv: (-kv[1], kv[0]))
    return [{"diameter": d, "count": n} for d, n in items[:limit]]

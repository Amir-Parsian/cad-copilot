"""Time budget of the drawing tools and the lookups that keep big drawings fast (no FreeCAD needed)."""

import math

import pytest

from cad_copilot.tools.drawing_budget import DEFAULT_TIME_BUDGET, DrawingBudget, iso_estimate
from cad_copilot.tools.drawing_geometry import ViewGeom, edge_info
from cad_copilot.tools.drawing_pages import _update


class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


def test_budget_counts_down_and_reports_what_was_skipped():
    clock = Clock()
    b = DrawingBudget(10, clock=clock)
    assert b.elapsed() == 0 and b.remaining() == 10 and not b.exceeded()
    clock.t += 4
    assert b.remaining() == pytest.approx(6)
    assert b.allows(6) and not b.allows(6.5)
    out = b.report({"page": "Page"})
    assert out == {"page": "Page"}  # nothing skipped: nothing added
    b.skip("iso view")
    b.skip("iso view")
    clock.t += 7
    assert b.exceeded() and not b.allows(0)
    out = b.report({"page": "Page"})
    assert out["skipped"] == ["iso view"] and out["time_budget_s"] == 10 and out["elapsed_s"] == 11


@pytest.mark.parametrize("seconds", [None, 0, -1])
def test_budget_without_limit(seconds):
    clock = Clock()
    b = DrawingBudget(seconds, clock=clock)
    clock.t += 1e6
    assert b.seconds is None and not b.exceeded() and b.allows(1e9) and math.isinf(b.remaining())


def test_default_budget_is_finite():
    assert 0 < DEFAULT_TIME_BUDGET < 600
    assert DrawingBudget().seconds == DEFAULT_TIME_BUDGET


def test_iso_estimate_grows_with_the_model():
    assert iso_estimate(2.0, 300) == 2.0  # small models: about the orthographic views' time
    assert iso_estimate(2.0, 3000) == pytest.approx(6.0)
    assert iso_estimate(2.0, 3000) < iso_estimate(2.0, 6000)
    assert iso_estimate(-1.0, 5000) == 0.0


# ---------------------------------------------------------------------------
# a fake TechDraw view, for ViewGeom's circle and vertex lookups

class P:
    def __init__(self, x, y, z=0.0):
        self.x, self.y, self.z = x, y, z


class V:
    def __init__(self, x, y):
        self.Point = P(x, y)


class Circle:
    def __init__(self, cx, cy, r):
        self.Location, self.Radius = P(cx, cy), r


class Line:
    pass


class Edge:
    def __init__(self, curve, vertexes, closed=False):
        self.Curve, self.Vertexes, self.closed = curve, vertexes, closed
        self.Length = 1.0

    def isClosed(self):
        return self.closed

    def discretize(self, Deflection=0.01):
        if isinstance(self.Curve, Circle):
            c, r = self.Curve.Location, self.Curve.Radius
            return [P(c.x + r * math.cos(a * math.pi / 8), c.y + r * math.sin(a * math.pi / 8)) for a in range(17)]
        return [v.Point for v in self.Vertexes]


def circle(cx, cy, r):
    return Edge(Circle(cx, cy, r), [V(cx + r, cy)], closed=True)


def line(x1, y1, x2, y2):
    return Edge(Line(), [V(x1, y1), V(x2, y2)])


class View:
    Label = "Top"

    def __init__(self, edges, n_visible, vertices):
        self.edges, self.n_visible, self.vertices = edges, n_visible, vertices

    def getEdgeByIndex(self, i):
        return self.edges[i]

    def getVertexByIndex(self, i):
        return self.vertices[i]

    def getVisibleEdges(self):
        return self.edges[: self.n_visible]


def scan_circle(geom, center, radius, tol=0.02):
    """The straightforward search (every edge, in order) that the indexed lookup must agree with."""
    best = None
    for i, e in enumerate(geom.edges):
        info = edge_info(e)
        if info["kind"] != "circle" or abs(info["radius"] - radius) > tol:
            continue
        if math.hypot(info["center"][0] - center[0], info["center"][1] - center[1]) > tol:
            continue
        if geom.visible(i):
            return i
        best = i if best is None else best
    return best


def scan_vertex(geom, p, tol=0.02):
    return next((i for i, q in enumerate(geom.vertices) if abs(q[0] - p[0]) <= tol and abs(q[1] - p[1]) <= tol),
                None)


def test_circle_and_vertex_lookup_match_a_full_scan():
    pts = [(-50.0 + 10 * i, -50.0 + 10 * j) for i in range(11) for j in range(11)]
    visible = [line(-55, -55, 55, -55), line(55, -55, 55, 55)] + [circle(x, y, 3.0) for x, y in pts[::2]]
    # hidden edges come last: the far side of every hole, and a smaller hidden circle on some
    hidden = [circle(x, y, 3.0) for x, y in pts] + [circle(x + 0.01, y, 1.5) for x, y in pts[::5]]
    vertices = [V(x + 3.0, y) for x, y in pts] + [V(x, y) for x, y in pts] + [V(-55, -55), V(55, -55)]
    geom = ViewGeom(View(visible + hidden, len(visible), vertices))
    probes = pts + [(x + 0.015, y - 0.015) for x, y in pts[::3]] + [(x + 0.05, y) for x, y in pts[::7]] + [(5, 5)]
    for p in probes:
        for r in (3.0, 3.01, 1.5, 2.0):
            assert geom.find_circle(p, r) == scan_circle(geom, p, r), (p, r)
        assert geom.find_vertex(p) == scan_vertex(geom, p), p
        assert geom.find_vertex(p, tol=0.5) == scan_vertex(geom, p, tol=0.5), p
    assert geom.visible(geom.find_circle(pts[0], 3.0))  # a visible circle wins over a hidden one
    assert not geom.visible(geom.find_circle(pts[1], 3.0))  # only hidden there


class Obj:
    Name = "View"

    def __init__(self):
        self.X, self.ScaleType, self.sets = 10.0, "Page", []

    def __setattr__(self, name, value):
        if hasattr(self, "sets") and name != "sets":
            self.sets.append(name)
        object.__setattr__(self, name, value)


def test_layout_sets_only_what_changes():
    o = Obj()
    changes = {}
    _update(o, "X", 10.0, changes=changes)
    _update(o, "X", 10.0005, 1e-3, changes)  # a move below the tolerance is not worth a new projection
    _update(o, "ScaleType", "Page", changes=changes)
    assert o.sets == [] and changes == {}
    _update(o, "X", 12.0, 1e-3, changes)
    _update(o, "ScaleType", "Custom", changes=changes)
    assert o.sets == ["X", "ScaleType"] and o.X == 12.0 and changes == {"View": {"X", "ScaleType"}}

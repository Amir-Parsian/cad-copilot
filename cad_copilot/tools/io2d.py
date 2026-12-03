"""2D drawings in FreeCAD: DXF and SVG files into sketches, and profiles out to DXF and SVG.

The file formats live in :mod:`cad_copilot.drawing2d` (standard library only). This module converts
between their entities and FreeCAD geometry:

* :func:`import_drawing` builds a sketch (or a plain wire shape) on a base plane from a DXF or SVG
  file. End points closer than :data:`JOIN_TOLERANCE` are joined exactly and get coincident
  constraints, so closed outlines extrude straight away.
* :func:`export_profile` takes a planar face, a section or a projection of an object, maps it into a
  2D frame "seen from outside" and writes DXF or SVG for cutting.

FreeCAD is imported lazily; everything runs headless.
"""

from __future__ import annotations

import math
import os
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

from ..drawing2d import geometry as g2
from ..drawing2d import read_drawing
from ..drawing2d.dxf import dxf_counts, write_dxf
from ..drawing2d.svg import write_svg
from .fc import FreeCADContext, center_of, r
from .inspect_tools import resolve_reference
from .registry import ToolError
from .sketch_tools import place_on_plane, plane_placement

JOIN_TOLERANCE = 0.01  # mm: end points this close are joined when a drawing is imported
MAX_SKETCH_CURVES = 5000  # bigger drawings become a plain shape unless a sketch is asked for
MAX_CONSTRAINED_CURVES = 1000  # coincident constraints only up to this many curves (solver speed)
HIDDEN_LAYER = "HIDDEN"
_LAYER_NAME = re.compile(r"^[A-Za-z0-9_$-]{1,31}$")


# ----------------------------------------------------------------------
# import
# ----------------------------------------------------------------------

def _knot_lists(flat: Sequence[float]) -> Tuple[List[float], List[int]]:
    knots: List[float] = []
    mults: List[int] = []
    for k in flat:
        if knots and abs(k - knots[-1]) <= 1e-12 * max(1.0, abs(k)):
            mults[-1] += 1
        else:
            knots.append(float(k))
            mults.append(1)
    return knots, mults


def part_geometry(ctx: FreeCADContext, e: g2.Entity):
    """A Part geometry in the XY plane for a drawing entity (what Sketcher.addGeometry takes)."""
    import Part  # type: ignore

    V = ctx.App.Vector

    def P(p: Tuple[float, float]):
        return V(float(p[0]), float(p[1]), 0.0)

    if isinstance(e, g2.Line):
        return Part.LineSegment(P(e.start), P(e.end))
    if isinstance(e, g2.Circle):
        return Part.Circle(P(e.center), V(0, 0, 1), e.radius)
    if isinstance(e, g2.Arc):
        return Part.ArcOfCircle(Part.Circle(P(e.center), V(0, 0, 1), e.radius), e.start_angle, e.end_angle)
    if isinstance(e, g2.Ellipse):
        major, minor, shift = g2.ellipse_axes(e)
        c = e.center
        ell = Part.Ellipse(P((c[0] + major[0], c[1] + major[1])), P((c[0] + minor[0], c[1] + minor[1])), P(c))
        if g2.is_closed(e):
            return ell
        return Part.ArcOfEllipse(ell, e.t0 - shift, e.t1 - shift)
    knots, mults = _knot_lists(e.knots)
    bs = Part.BSplineCurve()
    if e.weights:
        bs.buildFromPolesMultsKnots([P(p) for p in e.poles], mults, knots, False, e.degree, list(e.weights))
    else:
        bs.buildFromPolesMultsKnots([P(p) for p in e.poles], mults, knots, False, e.degree)
    return bs


def _coincidences(entities: Sequence[g2.Entity], tol: float) -> List[Tuple[int, int, int, int]]:
    """(geometry, point, geometry, point) pairs of joined end points; point 1 is the start, 2 the end."""
    clusters = g2.Clusters(tol)
    members: Dict[int, List[Tuple[int, int]]] = {}
    for i, e in enumerate(entities):
        if g2.is_closed(e):
            continue
        for pos, p in ((1, g2.start_point(e)), (2, g2.end_point(e))):
            members.setdefault(clusters.add(p), []).append((i, pos))
    out = []
    for group in members.values():
        first = group[0]
        for other in group[1:]:
            if other[0] != first[0]:
                out.append((first[0], first[1], other[0], other[1]))
    return out


def _selected(drawing: g2.Drawing, layers: Optional[Sequence[str]]) -> Tuple[List[g2.Entity], List[str]]:
    """The entities to import and notes about layers left out."""
    notes = []
    if layers:
        by_lower = {name.lower(): name for name in drawing.layers}
        missing = [name for name in layers if name.lower() not in by_lower]
        if missing:
            have = ", ".join("%s (%d)" % kv for kv in drawing.layers.items()) or "none with curves"
            raise ToolError("the drawing has no layer %s. Its layers: %s" % (", ".join(map(repr, missing)), have))
        wanted = {by_lower[name.lower()] for name in layers}
        return [e for e in drawing.entities if e.layer in wanted], notes
    hidden = [name for name in drawing.hidden_layers if drawing.layers.get(name)]
    if hidden:
        notes.append("layers switched off or frozen in the file were left out: %s (name them in 'layers' to "
                     "import them)" % ", ".join(hidden))
    return [e for e in drawing.entities if e.layer not in set(hidden)], notes


def import_drawing(ctx: FreeCADContext, path: str, as_sketch: Optional[bool] = None, plane: str = "XY",
                   layers: Optional[Sequence[str]] = None, scale: Optional[float] = None,
                   label: Optional[str] = None, body: Optional[str] = None) -> Dict[str, Any]:
    """Import a DXF or SVG file as a sketch (or a wire shape) on a base plane of the active document."""
    import Part  # type: ignore
    import Sketcher  # type: ignore

    name = os.path.basename(path)
    fmt = os.path.splitext(path)[1].lower().lstrip(".").upper()
    try:
        drawing = read_drawing(path)
    except ValueError as exc:
        raise ToolError("could not read %s: %s" % (name, exc))
    entities, notes = _selected(drawing, layers)
    unit = drawing.unit
    mm_per_unit = drawing.scale
    if scale:
        entities = g2.transform_all(entities, g2.Affine.scale(float(scale) / drawing.scale))
        unit = "%g mm per drawing unit (given as scale)" % float(scale)
        mm_per_unit = float(scale)
    entities = g2.drop_tiny(g2.dedupe(entities), 1e-6)
    if not entities:
        what = ", ".join("%d %s" % (n, k) for k, n in drawing.skipped.items())
        raise ToolError("%s has no lines or curves to import%s" % (name, " (it only has %s)" % what if what else ""))
    entities = g2.snap_endpoints(entities, JOIN_TOLERANCE)
    box = g2.bbox(entities)
    diag = math.hypot(box[2] - box[0], box[3] - box[1])
    info = g2.analyze(entities, JOIN_TOLERANCE, max(1.0, 0.02 * diag))

    if as_sketch is None:
        as_sketch = len(entities) <= MAX_SKETCH_CURVES
        if not as_sketch:
            notes.append("%d curves are too many for a sketch, so they were imported as a shape; import "
                         "selected layers with as_sketch=true for a sketch" % len(entities))
    doc = ctx.active_doc(create=True)
    body_obj = None
    if body and body.lower() != "none":
        if not as_sketch:
            raise ToolError("'body' only applies to sketches; leave it out or set as_sketch=true")
        body_obj = ctx.get(body)
        if body_obj.TypeId != "PartDesign::Body":
            raise ToolError("%s is not a PartDesign Body" % body_obj.Name)
    geos = [part_geometry(ctx, e) for e in entities]
    stem = os.path.splitext(name)[0]
    if as_sketch:
        if body_obj is not None:
            obj = body_obj.newObject("Sketcher::SketchObject", "Sketch")
        else:
            obj = doc.addObject("Sketcher::SketchObject", "Sketch")
        place_on_plane(ctx, obj, plane, 0.0, body_obj)
        obj.addGeometry(geos, False)
        if len(geos) <= MAX_CONSTRAINED_CURVES:
            pairs = _coincidences(entities, 1e-6)
            if pairs:
                obj.addConstraint([Sketcher.Constraint("Coincident", a, pa, b, pb) for a, pa, b, pb in pairs])
                if obj.solve() != 0:
                    obj.Constraints = []
                    notes.append("the sketch solver rejected the coincident constraints, so the sketch has none")
        else:
            notes.append("no coincident constraints were added (more than %d curves)" % MAX_CONSTRAINED_CURVES)
    else:
        edges = [geo.toShape() for geo in geos]
        sort = getattr(Part, "sortEdges", None) or getattr(Part, "__sortEdges__")
        wires = [Part.Wire(group) for group in sort(edges)]
        obj = doc.addObject("Part::Feature", "Drawing")
        obj.Shape = Part.Compound(wires)
        obj.Placement = plane_placement(ctx, plane)
    obj.Label = label or stem
    doc.recompute()

    warnings: List[str] = []
    if info["open"]:
        warnings.append("%d open contour(s): they cannot be extruded or pocketed until closed%s." % (
            info["open"], "; the gaps listed can be closed with edit_sketch (add a line between their end points)"
            if info["gaps"] and as_sketch else ""))
    if info["branched"]:
        p = info["branch_points"][0]
        warnings.append("%d place(s) where three or more curves meet (overlapping or crossing lines), e.g. at "
                        "[%s, %s]; such profiles may not extrude" % (len(info["branch_points"]), r(p[0]), r(p[1])))
    if not drawing.unit_from_file and not scale:
        warnings.append("The file does not say which unit it uses; it was read as %s, so the drawing is %s x %s "
                        "mm. If that size is wrong, import it again with 'scale' (mm per drawing unit, e.g. 25.4 "
                        "for inches)." % (drawing.unit.split(";")[0].split(" (the file")[0], r(box[2] - box[0], 3),
                                          r(box[3] - box[1], 3)))
    result: Dict[str, Any] = {
        "imported": path,
        "format": fmt,
        "objects": [ctx.describe(obj)],
        "count": 1,
        "created_as": "sketch" if as_sketch else "shape",
        "plane": plane,
        "unit": unit,
        "mm_per_drawing_unit": r(mm_per_unit, 9),
        "bbox_min": [r(box[0]), r(box[1])],
        "bbox_max": [r(box[2]), r(box[3])],
        "size": [r(box[2] - box[0]), r(box[3] - box[1])],
        "curves": g2.counts(entities),
        "contours": {"closed": info["closed"], "open": info["open"]},
        "layers": dict(drawing.layers),
    }
    if info["branched"]:
        result["contours"]["branched"] = info["branched"]
    if info["gaps"]:
        result["gaps"] = [{"from": [r(a[0]), r(a[1])], "to": [r(b[0]), r(b[1])], "size": r(d)}
                          for a, b, d in info["gaps"]]
    if layers:
        result["layers_imported"] = sorted({e.layer for e in entities})
    if drawing.skipped:
        result["skipped"] = dict(drawing.skipped)
    notes = drawing.notes + notes
    if notes:
        result["notes"] = notes
    if warnings:
        result["warnings"] = warnings
    return result


# ----------------------------------------------------------------------
# export
# ----------------------------------------------------------------------

class Frame:
    """A drawing plane: 2D coordinates are the offsets from ``origin`` along ``x`` and ``y``."""

    def __init__(self, origin, x, y, z) -> None:
        self.origin, self.x, self.y, self.z = origin, x, y, z

    def to2d(self, p) -> Tuple[float, float]:
        d = p.sub(self.origin)
        return (d.dot(self.x), d.dot(self.y))

    def vec2d(self, v) -> Tuple[float, float]:
        return (v.dot(self.x), v.dot(self.y))

    def describe(self) -> Dict[str, Any]:
        return {"x_axis": _rv(self.x), "y_axis": _rv(self.y), "toward_viewer": _rv(self.z)}


def _rv(v) -> List[float]:
    return [r(v.x), r(v.y), r(v.z)]


def view_frame(ctx: FreeCADContext, toward_viewer) -> Frame:
    """The frame of a view whose ``toward_viewer`` axis points at the viewer: y is up (global Z),
    or global +Y / -Y for views from above / below, and x is to the viewer's right."""
    V = ctx.App.Vector
    z = V(toward_viewer)
    if z.Length < 1e-12:
        raise ToolError("the direction must not be [0, 0, 0]")
    z.normalize()
    if abs(z.z) > 0.9999:
        y = V(0, 1 if z.z > 0 else -1, 0)
    else:
        y = V(0, 0, 1).sub(V(z).multiply(z.z))
        y.normalize()
    x = y.cross(z)
    x.normalize()
    return Frame(V(0, 0, 0), x, y, z)


def _flat_spline(ctx: FreeCADContext, curve, u0: float, u1: float, frame: Frame, layer: str) -> Optional[g2.Spline]:
    bs = curve.toBSpline(u0, u1)
    if bs.isPeriodic():
        bs.setNotPeriodic()
    flat: List[float] = []
    for k, m in zip(bs.getKnots(), bs.getMultiplicities()):
        flat += [float(k)] * int(m)
    poles = [frame.to2d(p) for p in bs.getPoles()]
    if len(flat) != len(poles) + bs.Degree + 1:
        return None
    weights = list(bs.getWeights()) if bs.isRational() else None
    return g2.Spline(bs.Degree, poles, flat, weights, layer)


def edge_entities(ctx: FreeCADContext, edges: Sequence[Any], frame: Frame, tol: float, approximate: bool,
                  layer: str) -> Tuple[List[g2.Entity], int]:
    """Drawing entities for FreeCAD edges lying in ``frame``'s plane, and how many curves were
    approximated with lines and arcs."""
    out: List[g2.Entity] = []
    approximated = 0
    for edge in edges:
        try:
            curve = edge.Curve
        except Exception:  # pragma: no cover - degenerate edges
            continue
        kind = type(curve).__name__
        u0, u1 = edge.FirstParameter, edge.LastParameter
        in_plane = True
        axis = getattr(curve, "Axis", None)
        if kind in ("Circle", "Ellipse") and axis is not None:
            in_plane = abs(abs(axis.dot(frame.z)) - 1.0) < 1e-6
        if kind in ("Line", "LineSegment"):
            a, b = frame.to2d(edge.valueAt(u0)), frame.to2d(edge.valueAt(u1))
            if g2.dist(a, b) > 1e-9:
                out.append(g2.Line(a, b, layer))
            continue
        if kind == "Circle" and in_plane:
            c = frame.to2d(center_of(curve))
            if u1 - u0 >= 2 * math.pi - 1e-9:
                out.append(g2.Circle(c, curve.Radius, layer))
            else:
                e = g2.arc_through(frame.to2d(edge.valueAt(u0)), frame.to2d(edge.valueAt((u0 + u1) / 2.0)),
                                   frame.to2d(edge.valueAt(u1)), layer, center=c, radius=curve.Radius)
                if e is not None:
                    out.append(e)
            continue
        if not approximate and kind == "Ellipse" and in_plane:
            Vec = ctx.App.Vector
            u = frame.vec2d(Vec(curve.XAxis).multiply(curve.MajorRadius))
            v = frame.vec2d(Vec(curve.YAxis).multiply(curve.MinorRadius))
            e = g2.make_ellipse(frame.to2d(center_of(curve)), u, v, u0, u1, layer)
            if e is not None:
                out.append(e)
                continue
        if not approximate and kind in ("BSplineCurve", "BezierCurve"):
            try:
                s = _flat_spline(ctx, curve, u0, u1, frame, layer)
            except Exception:
                s = None
            if s is not None:
                out.append(s)
                continue
        pts = edge.discretize(Deflection=max(tol * 0.2, 1e-5))
        if len(pts) < 9:
            pts = edge.discretize(Number=9)
        out.extend(g2.fit_arcs([frame.to2d(p) for p in pts], tol, layer))
        approximated += 1
    return out, approximated


def _planar_face_frame(ctx: FreeCADContext, face, what: str) -> Frame:
    if face.findPlane() is None:
        raise ToolError("%s is not planar; use mode 'projection' or 'section' for curved faces" % what)
    u0, u1, v0, v1 = face.ParameterRange
    return view_frame(ctx, face.normalAt((u0 + u1) / 2.0, (v0 + v1) / 2.0))


def _face_mode(ctx: FreeCADContext, obj, shape, sub: Optional[str]) -> Tuple[List[Any], Frame]:
    App = ctx.App
    if sub:
        if not sub.startswith("Face"):
            raise ToolError("mode 'face' needs a face, not %s; give source as 'Object:FaceN'" % sub)
        return list(shape.Edges), _planar_face_frame(ctx, shape, "%s:%s" % (obj.Name, sub))
    if obj.TypeId.startswith("Sketcher::"):
        pl = obj.Placement
        rot = pl.Rotation
        frame = Frame(pl.Base, rot.multVec(App.Vector(1, 0, 0)), rot.multVec(App.Vector(0, 1, 0)),
                      rot.multVec(App.Vector(0, 0, 1)))
        return list(shape.Edges), frame
    if not shape.Solids and len(shape.Faces) == 1:
        return list(shape.Edges), _planar_face_frame(ctx, shape.Faces[0], obj.Name)
    if not shape.Faces and shape.Edges:
        plane = shape.findPlane()
        if plane is None:
            raise ToolError("%s is not flat; use mode 'projection'" % obj.Name)
        return list(shape.Edges), view_frame(ctx, plane.Axis)
    raise ToolError("mode 'face' needs a planar face: give source as 'Object:FaceN' (find it with get_topology, "
                    "e.g. kind='faces', at='max_z'), or use mode 'projection' or 'section'")


def _is_flat(obj, shape, sub: Optional[str]) -> bool:
    if sub:
        return sub.startswith("Face")
    if obj.TypeId.startswith("Sketcher::"):
        return True
    return not shape.Solids and (len(shape.Faces) == 1 or (not shape.Faces and bool(shape.Edges)))


def export_profile(ctx: FreeCADContext, path: str, a: Dict[str, Any]) -> Dict[str, Any]:
    """Write ``a["source"]`` as a 2D DXF or SVG profile (the arguments of the export_2d tool)."""
    App = ctx.App
    V = App.Vector
    ext = os.path.splitext(path)[1].lower()
    layer = a.get("layer") or "CUT"
    if not _LAYER_NAME.match(layer) or layer.upper() == HIDDEN_LAYER:
        raise ToolError("layer must be 1-31 letters, digits, '_', '-' or '$' (and not HIDDEN), got %r" % layer)
    tol = float(a.get("tolerance") or 0.01)
    approximate = a.get("approximate_splines", True)
    obj, shape, sub = resolve_reference(ctx, a["source"])
    if shape.isNull():
        raise ToolError("%s has an empty shape" % obj.Name)
    mode = a.get("mode") or ("face" if _is_flat(obj, shape, sub) else "projection")
    hidden_edges: List[Any] = []
    if mode == "face":
        edges, frame = _face_mode(ctx, obj, shape, sub)
        view = frame
    elif mode == "section":
        normal = V(*(a.get("normal") or (0.0, 0.0, 1.0)))
        frame = view = view_frame(ctx, normal)
        n = frame.z
        origin = V(*a["origin"]) if a.get("origin") else shape.BoundBox.Center
        d = n.dot(origin)
        wires = shape.slice(n, d)
        edges = [e for w in wires for e in w.Edges]
        if not edges:
            bb = shape.BoundBox
            corners = [V(x, y, z) for x in (bb.XMin, bb.XMax) for y in (bb.YMin, bb.YMax) for z in (bb.ZMin, bb.ZMax)]
            span = [c.dot(n) for c in corners]
            raise ToolError("the section plane does not cut %s: along the normal %s it lies at %s, the object spans "
                            "%s to %s. Move 'origin'." % (obj.Name, _rv(n), r(d), r(min(span)), r(max(span))))
    elif mode == "projection":
        try:
            import TechDraw  # type: ignore
        except ImportError:
            raise ToolError("projection needs FreeCAD's TechDraw module, which is not available")
        view = view_frame(ctx, V(*(a.get("direction") or (0.0, 0.0, 1.0))))
        x, y, z = view.x, view.y, view.z
        to_global = App.Placement(App.Matrix(x.x, y.x, z.x, 0, x.y, y.y, z.y, 0, x.z, y.z, z.z, 0, 0, 0, 0, 1))
        moved = shape.copy()
        moved.Placement = to_global.inverse().multiply(moved.Placement)
        res = TechDraw.projectEx(moved, V(0, 0, 1))

        def pick(indices: Sequence[int]) -> List[Any]:
            return [e for i in indices if i < len(res) and not res[i].isNull() for e in res[i].Edges]

        edges = pick((0, 1, 3))  # visible sharp, smooth and outline edges
        if a.get("hidden_lines"):
            hidden_edges = pick((5, 6, 8))  # the same, hidden
        frame = Frame(V(0, 0, 0), V(1, 0, 0), V(0, 1, 0), V(0, 0, 1))  # projectEx already gives view coordinates
    else:
        raise ToolError("unknown mode %r; use face, section or projection" % mode)

    entities, approximated = edge_entities(ctx, edges, frame, tol, approximate, layer)
    hidden, approx_hidden = edge_entities(ctx, hidden_edges, frame, tol, approximate, HIDDEN_LAYER)
    approximated += approx_hidden
    entities = g2.drop_tiny(g2.dedupe(entities), 1e-6)
    hidden = g2.drop_tiny(g2.dedupe(hidden, against=entities), 1e-6)  # e.g. back edges behind visible ones
    if not entities:
        raise ToolError("nothing to export: %s gives no edges in mode %r" % (a["source"], mode))
    box = g2.bbox(entities + hidden)
    if a.get("move_to_origin", True):
        shift = g2.Affine.translate(-box[0], -box[1])
        entities, hidden = g2.transform_all(entities, shift), g2.transform_all(hidden, shift)
    final = entities + hidden
    comment = "CAD Copilot export_2d: %s of %s, millimetres" % (mode, a["source"])
    folder = os.path.dirname(path)
    if folder and not os.path.isdir(folder):
        os.makedirs(folder, exist_ok=True)
    if ext == ".dxf":
        styles = {layer: {"color": 7}, HIDDEN_LAYER: {"color": 8, "linetype": "DASHED"}}
        text = write_dxf(final, {k: v for k, v in styles.items() if k == layer or hidden}, tol, comment)
        encoding = "cp1252"
        written: Dict[str, int] = dxf_counts(final)
        fmt = "DXF R12 (AC1009), millimetres ($INSUNITS = 4)"
    else:
        text = write_svg(final, {layer: {"color": "#000000"}, HIDDEN_LAYER: {"color": "#808080", "dashed": True}},
                         tol, comment)
        encoding = "utf-8"
        written = g2.counts(final)
        fmt = "SVG, millimetres (1 user unit = 1 mm)"
    with open(path, "w", encoding=encoding, errors="replace", newline="\n") as fh:
        fh.write(text)

    out_box = g2.bbox(final)
    diag = math.hypot(out_box[2] - out_box[0], out_box[3] - out_box[1])
    info = g2.analyze(entities, 1e-4, max(0.5, 0.01 * diag))
    result: Dict[str, Any] = {
        "exported": path,
        "format": fmt,
        "mode": mode,
        "source": a["source"],
        "bytes": os.path.getsize(path),
        "size": [r(out_box[2] - out_box[0]), r(out_box[3] - out_box[1])],
        "origin": "bounding-box minimum at (0, 0)" if a.get("move_to_origin", True) else "plane coordinates",
        "view": view.describe(),
        "entities": written,
        "layers": [layer] + ([HIDDEN_LAYER] if hidden else []),
        "contours": {"closed": info["closed"], "open": info["open"]},
    }
    circles = g2.circle_summary(entities)
    if circles:
        result["circles"] = circles
    if approximated:
        result["approximated_curves"] = "%d curve(s) written as arcs and lines within %g mm" % (approximated, tol)
    warnings = []
    if info["open"] and mode != "projection":
        warnings.append("%d open contour(s); cutting software may not be able to close them" % info["open"])
    if info["branched"] and mode == "face":
        warnings.append("%d place(s) where three or more curves meet" % len(info["branch_points"]))
    if warnings:
        result["warnings"] = warnings
    return result

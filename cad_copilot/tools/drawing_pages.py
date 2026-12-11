"""Drawing pages: the settings CAD Copilot keeps on a page, view layout, dimension placement and
automatic dimensioning (overall sizes, hole callouts and positions), and the built-in renderer that
draws a page for the SVG / PDF writer when FreeCAD's GUI is not available.
"""

from __future__ import annotations

import datetime
import json
import math
import os
import tempfile
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple

from . import drawing_sheet as sheet
from .drawing_budget import DrawingBudget
from .drawing_geometry import (
    ISO_AXES, ORTHO, P2, Projector, ViewGeom, add_string_property, apply_metadata, as_float, as_vec, axis_name,
    cross, dim_text, dimension_geometry, dimension_refs, dot, edge_info, edge_points, find_holes, group_holes,
    hole_metadata, kept_piece, normalized, projected_bounds, pump_events, qtcore, scaled, set_enum, settle,
    source_shape, view_axes, view_origin, view_scale,
)
from .fc import FreeCADContext
from .materials import object_material
from .registry import ToolError


ROLE_PRIORITY = ["front", "top", "right", "left", "bottom", "back"]
META_PROP = "CopilotDrawing"
ROLE_PROP = "CopilotRole"
PLACE_PROP = "CopilotPlace"


# dimension placement, in sheet mm
FIRST_ROW = 10.0  # outline to the first dimension line


ROW_STEP = 7.0  # between stacked dimension lines
TOP_FIRST = 8.0  # outline to the first callout
MIN_MARGIN = 6.0
SECTION_MARGIN = 12.0  # below a section view, for its caption


def drawing_summary(page: Any) -> str:
    """'A3 sheet, 1:2, 5 views, 12 dimensions' for a TechDraw page."""
    views = dims = 0
    for v in getattr(page, "Views", []) or []:
        if v.TypeId == "TechDraw::DrawProjGroup":
            views += len(getattr(v, "Views", []) or [])
        elif v.TypeId.startswith("TechDraw::DrawViewDimension"):
            dims += 1
        else:
            views += 1
    parts = []
    try:
        texts = dict(page.Template.EditableTexts)
        if texts.get("sheet_size"):
            parts.append("%s sheet" % texts["sheet_size"])
        if texts.get("scale"):
            parts.append(texts["scale"])
    except Exception:
        pass
    parts.append("%d views, %d dimensions" % (views, dims))
    return ", ".join(parts)


def pages_in(ctx: FreeCADContext) -> List[Any]:
    return [o for o in ctx.active_doc().Objects if o.TypeId == "TechDraw::DrawPage"]


def get_page(ctx: FreeCADContext, ref: Optional[str]):
    if ref:
        obj = ctx.get(ref)
        if obj.TypeId != "TechDraw::DrawPage":
            page = next((p for p in getattr(obj, "InList", []) if p.TypeId == "TechDraw::DrawPage"), None)
            if page is None:
                raise ToolError("%s is not a drawing page" % obj.Name)
            return page
        return obj
    pages = pages_in(ctx)
    if not pages:
        raise ToolError("the document has no drawing yet; create one with create_drawing")
    if len(pages) > 1:
        raise ToolError("the document has several drawings (%s); pass 'page'"
                        % ", ".join("%s (%s)" % (p.Name, p.Label) for p in pages))
    return pages[0]


def part_views(page: Any) -> List[Any]:
    """Every projected view on the page (projection group items, single views, sections)."""
    out = []
    for v in page.Views:
        if v.TypeId == "TechDraw::DrawProjGroup":
            out.extend(v.Views)
        elif v.isDerivedFrom("TechDraw::DrawViewPart"):
            out.append(v)
    return out


def page_dimensions(page: Any) -> List[Any]:
    return [v for v in page.Views if v.isDerivedFrom("TechDraw::DrawViewDimension")]


def projection_group(page: Any):
    return next((v for v in page.Views if v.TypeId == "TechDraw::DrawProjGroup"), None)


def role_of(view: Any) -> str:
    if view.TypeId == "TechDraw::DrawViewSection":
        return "section"
    try:
        d = normalized(as_vec(view.Direction))
    except ToolError:
        return "view"
    for role, (_, direction, _x) in ORTHO.items():
        if dot(d, direction) > 1 - 1e-6:
            return role
    return "iso"


def load_meta(page: Any) -> Dict[str, Any]:
    meta: Dict[str, Any] = {}
    text = getattr(page, META_PROP, "")
    if text:
        try:
            meta = json.loads(text)
        except ValueError:
            meta = {}
    tpl = page.Template
    w, h = (as_float(tpl.Width), as_float(tpl.Height)) if tpl is not None else sheet.sheet_size("A3")
    meta.setdefault("width", w)
    meta.setdefault("height", h)
    if "projection" not in meta:
        meta["projection"] = "third_angle" if "third" in str(getattr(page, "ProjectionType", "")).lower() \
            else "first_angle"
    meta.setdefault("scale_mode", "fixed")
    meta.setdefault("scale", as_float(page.Scale))
    meta.setdefault("margins", {})
    roles = meta.setdefault("views", {})
    for v in part_views(page):
        roles.setdefault(v.Name, role_of(v))
    for name in list(roles):
        if page.Document.getObject(name) is None:
            roles.pop(name)
            meta["margins"].pop(name, None)
    return meta


def save_meta(page: Any, meta: Dict[str, Any]) -> None:
    add_string_property(page, META_PROP, json.dumps(meta, sort_keys=True), "Drawing settings used by CAD Copilot")


def find_view(page: Any, ref: str, meta: Optional[Dict[str, Any]] = None):
    """A view on the page by name, label or role (front, top, iso, section ...)."""
    views = part_views(page)
    roles = (meta or load_meta(page))["views"]
    low = (ref or "").strip().lower()
    for v in views:
        if v.Name == ref:
            return v
    for v in views:
        if v.Label.lower() == low or v.Name.lower() == low:
            return v
    matches = [v for v in views if roles.get(v.Name) == low]
    if len(matches) == 1:
        return matches[0]
    listing = ", ".join("%s (%s, %s)" % (v.Name, v.Label, roles.get(v.Name, "?")) for v in views)
    raise ToolError("no view %r on %s. Views: %s" % (ref, page.Label, listing or "none"))


def template_file(ctx: FreeCADContext, width: float, height: float, projection: str) -> str:
    try:
        base = ctx.App.getUserCachePath()
    except Exception:
        base = ""
    folder = os.path.join(base or tempfile.gettempdir(), "cad_copilot_templates")
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, "sheet_%gx%g_%s.svg" % (width, height, projection))
    text = sheet.template_svg(width, height, projection)
    try:
        with open(path, "r", encoding="utf-8") as fh:
            current = fh.read()
    except OSError:
        current = ""
    if current != text:
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
    return path


def model_size(ctx: FreeCADContext, shape: Any, role: str) -> P2:
    axes = view_axes(*ISO_AXES) if role == "iso" else view_axes(ORTHO[role][1], ORTHO[role][2])
    x0, x1, y0, y1 = projected_bounds(ctx, shape, axes)
    return (x1 - x0, y1 - y0)


def _update(obj: Any, prop: str, value: Any, tol: float = 0.0, changes: Optional[Dict[str, set]] = None) -> None:
    """Set a property only if it changes (by more than ``tol``): setting one, even to its current value,
    makes TechDraw project the view again on the next recompute, which is slow for big models.
    ``changes`` collects the names of the properties set, by object name."""
    current = getattr(obj, prop, None)
    if isinstance(value, (int, float)) and current is not None:
        try:
            if abs(as_float(current) - float(value)) <= tol:
                return
        except (TypeError, ValueError, AttributeError):
            pass
    elif current == value:
        return
    setattr(obj, prop, value)
    if changes is not None:
        changes.setdefault(obj.Name, set()).add(prop)


POSITION_TOL = 1e-3  # sheet mm: moving a view by less is not worth projecting it again


def relayout(ctx: FreeCADContext, page: Any, meta: Dict[str, Any], sizes: Optional[Dict[str, P2]] = None,
             strict: bool = False, reserve: Optional[Dict[str, P2]] = None) -> Dict[str, Any]:
    """Choose the scale (if 'auto') and place every view, honouring each view's margins.

    ``sizes`` gives the model-mm size of views (by name) that are not projected yet. ``reserve`` gives
    the size of free views (by name) that are not on the page yet but get room in the layout.
    """
    views = part_views(page)
    if not meta.get("layout"):  # a page made by hand: leave its views where the user put them
        s = view_scale(views[0]) if views else 1.0
        return {"scale": s, "fits": True, "positions": {}, "boxes": {}, "needed": (0.0, 0.0), "previous_scale": s}
    roles = meta["views"]
    grp = projection_group(page)
    group_names = {v.Name for v in (grp.Views if grp is not None else [])}
    sizes = dict(sizes or {})
    for v in views:
        if v.Name not in sizes:
            sizes[v.Name] = ViewGeom(v).size
    group: Dict[str, P2] = {}
    extras: List[Tuple[str, float, float]] = []
    margins: Dict[str, Sequence[float]] = {}
    by_role: Dict[str, Any] = {}
    for v in views:
        role = roles.get(v.Name, "view")
        if v.Name in group_names and role in ORTHO:
            group[role] = sizes[v.Name]
            by_role[role] = v
            if v.Name in meta["margins"]:
                margins[role] = meta["margins"][v.Name]
        else:
            extras.append((v.Name, sizes[v.Name][0], sizes[v.Name][1]))
            if v.Name in meta["margins"]:
                margins[v.Name] = meta["margins"][v.Name]
            elif role == "section":
                margins[v.Name] = (sheet.DEFAULT_MARGIN, sheet.DEFAULT_MARGIN, SECTION_MARGIN, sheet.DEFAULT_MARGIN)
    for name, size in (reserve or {}).items():
        extras.append((name, size[0], size[1]))
        if name in meta["margins"]:
            margins[name] = meta["margins"][name]
    fixed = meta.get("scale_mode") != "auto"
    current = view_scale(views[0]) if views else 1.0
    scale = meta.get("scale") if fixed else None
    res = sheet.layout_views(meta["width"], meta["height"], group, extras, margins, meta["projection"],
                             scale=scale, max_scale=meta.get("max_scale"))
    if not res["fits"] and strict:
        need = res["needed"]
        raise ToolError("the views do not fit on the %s sheet at %s (they need about %d x %d mm). Use scale "
                        "'auto', a smaller scale or a larger sheet." % (meta.get("sheet", ""),
                                                                       sheet.format_scale(res["scale"]),
                                                                       need[0], need[1]))
    s = res["scale"]
    pos = res["positions"]
    objs = views + ([grp] if grp is not None else [])
    clean = [o for o in objs if "Touched" not in (getattr(o, "State", None) or ["Touched"])]
    changes: Dict[str, set] = {}
    if grp is not None:
        _update(grp, "ScaleType", "Custom", changes=changes)
        _update(grp, "Scale", s, changes=changes)
        front = pos.get("front", (0.0, 0.0))
        _update(grp, "X", front[0], POSITION_TOL, changes)
        _update(grp, "Y", front[1], POSITION_TOL, changes)
        for role, v in by_role.items():
            _update(v, "X", pos[role][0] - front[0], POSITION_TOL, changes)
            _update(v, "Y", pos[role][1] - front[1], POSITION_TOL, changes)
    for v in views:
        if v.Name in pos:
            _update(v, "ScaleType", "Custom", changes=changes)
            _update(v, "Scale", s, changes=changes)
            _update(v, "X", pos[v.Name][0], POSITION_TOL, changes)
            _update(v, "Y", pos[v.Name][1], POSITION_TOL, changes)
    _update(page, "Scale", s)  # last: views that still follow the page's scale would be projected again
    # A view that was up to date and has only moved keeps its projection, which does not depend on the
    # position: projecting it again is what makes big drawings slow. (A new group scale rescales its views.)
    rescaled = grp is not None and bool(changes.get(grp.Name, set()) - {"X", "Y"})
    for o in clean:
        if not rescaled and changes.get(o.Name) and changes[o.Name] <= {"X", "Y"}:
            o.purgeTouched()
    tpl = page.Template
    if tpl is not None and "scale" in dict(tpl.EditableTexts):
        texts = dict(tpl.EditableTexts)
        texts["scale"] = sheet.format_scale(s)
        tpl.EditableTexts = texts
    meta["scale"] = s
    if meta.get("scale_mode") == "auto":
        meta["max_scale"] = s  # later layouts may shrink the drawing, never enlarge it
    res["previous_scale"] = current
    return res


def arrange(ctx: FreeCADContext, page: Any, meta: Dict[str, Any],
            sizes: Optional[Dict[str, P2]] = None) -> Dict[str, Any]:
    """Reserve room for the managed dimensions, lay the views out again and place the dimensions."""
    settle(ctx, part_views(page))
    geoms = {v.Name: ViewGeom(v) for v in part_views(page)}
    sizes = dict({name: g.size for name, g in geoms.items()}, **(sizes or {}))
    managed: Dict[str, List[Tuple[Any, str, Dict[str, Any]]]] = {}
    for d in page_dimensions(page):
        place = getattr(d, PLACE_PROP, "")
        view, refs = dimension_refs(d)
        if not place or view is None or view.Name not in geoms:
            continue
        try:
            pts = dimension_geometry(geoms[view.Name], refs, d.Type)
        except ToolError:
            continue
        managed.setdefault(view.Name, []).append((d, place, pts))

    def plan(s: float) -> Dict[str, Dict[str, Any]]:
        out = {}
        for name, items in managed.items():
            gx0, gx1, gy0, gy1 = geoms[name].bounds
            bottom = sorted([it for it in items if it[1] == "bottom"], key=lambda it: it[2]["value"])
            left = sorted([it for it in items if it[1] == "left"], key=lambda it: it[2]["value"])
            top = sorted([it for it in items if it[1] == "top"], key=lambda it: it[2].get("center", (0, 0))[0])
            positions = {}
            for k, (d, _, pts) in enumerate(bottom):
                line = gy0 * s - (FIRST_ROW + k * ROW_STEP)
                positions[d.Name] = ((pts["p1"][0] + pts["p2"][0]) / 2.0 * s, line + sheet.LABEL_TO_LINE)
            for k, (d, _, pts) in enumerate(left):
                line = gx0 * s - (FIRST_ROW + k * ROW_STEP)
                positions[d.Name] = (line - sheet.LABEL_TO_LINE, (pts["p1"][1] + pts["p2"][1]) / 2.0 * s)
            over_left = over_right = 0.0
            for k, (d, _, pts) in enumerate(top):
                cx = pts["center"][0] * s
                tw = sheet.text_width(dim_text(d, pts["value"]))
                right = pts["center"][0] >= (gx0 + gx1) / 2.0
                x = cx + 4.0 + tw / 2.0 if right else cx - 4.0 - tw / 2.0
                positions[d.Name] = (x, gy1 * s + TOP_FIRST + k * ROW_STEP)
                over_right = max(over_right, x + tw / 2.0 - gx1 * s)
                over_left = max(over_left, gx0 * s - (x - tw / 2.0))
            def rows(n: int, first: float, extra: float) -> float:  # room for n stacked dimensions
                return max(MIN_MARGIN, first + (n - 1) * ROW_STEP + extra) if n else MIN_MARGIN

            margins = [
                rows(len(left), FIRST_ROW, sheet.LABEL_TO_LINE + 2.5),
                max(MIN_MARGIN, over_right + 2.0),
                rows(len(bottom), FIRST_ROW, 2.5),
                rows(len(top), TOP_FIRST, 3.0),
            ]
            margins[0] = max(margins[0], over_left + 2.0)
            out[name] = {"positions": positions, "margins": margins}
        return out

    res: Dict[str, Any] = {}
    s = view_scale(part_views(page)[0]) if part_views(page) else 1.0
    start = s
    for _ in range(4):
        planned = plan(s)
        for name, p in planned.items():
            meta["margins"][name] = [round(m, 3) for m in p["margins"]]
        res = relayout(ctx, page, meta, sizes)
        if abs(res["scale"] - s) < 1e-12:
            break
        s = res["scale"]
    for name, p in plan(res.get("scale", s)).items():
        for d in managed[name]:
            x, y = p["positions"][d[0].Name]
            d[0].X, d[0].Y = x, y
    res["previous_scale"] = start
    return res


def add_dimension(ctx: FreeCADContext, page: Any, view: Any, dtype: str, refs: Sequence[str],
                  text: Optional[str] = None, role: str = "", place: str = "") -> Any:
    doc = ctx.active_doc()
    d = doc.addObject("TechDraw::DrawViewDimension", "Dimension")
    d.Type = dtype
    set_enum(d, "MeasureType", "Projected")
    d.References2D = [(view, r) for r in refs]
    page.addView(d)
    if text:
        d.Arbitrary = True
        d.FormatSpec = text
    if role:
        add_string_property(d, ROLE_PROP, role, "What CAD Copilot dimensioned")
    if place:
        add_string_property(d, PLACE_PROP, place, "Side of the view where CAD Copilot keeps this dimension")
    return d


def describe_dimension(d: Any, geoms: Optional[Dict[str, ViewGeom]] = None) -> Dict[str, Any]:
    view, refs = dimension_refs(d)
    out: Dict[str, Any] = {"name": d.Name, "type": d.Type, "view": view.Name if view is not None else None,
                           "references": refs}
    value = None
    try:
        value = float(d.getRawValue())
    except Exception:
        pass
    if (value is None or value == 0.0) and view is not None:
        try:
            geom = (geoms or {}).get(view.Name) or ViewGeom(view)
            value = dimension_geometry(geom, refs, d.Type)["value"]
        except Exception:
            pass
    if value is not None:
        out["value"] = round(value, 4)
        out["text"] = dim_text(d, value)
    role = getattr(d, ROLE_PROP, "")
    if role:
        out["role"] = role
    return out


def _extreme_vertices(geom: ViewGeom, axis: int, tol: float = 2e-3) -> Optional[Tuple[int, int]]:
    """Vertices at the view's minimum and maximum along x (axis 0) or y (axis 1)."""
    lo, hi = geom.bounds[axis * 2], geom.bounds[axis * 2 + 1]
    other = 1 - axis
    lows = [i for i, p in enumerate(geom.vertices) if abs(p[axis] - lo) < tol]
    highs = [i for i, p in enumerate(geom.vertices) if abs(p[axis] - hi) < tol]
    if not lows or not highs:
        return None
    return (min(lows, key=lambda i: geom.vertices[i][other]), min(highs, key=lambda i: geom.vertices[i][other]))


def _overall_circle(geom: ViewGeom, axis: int) -> Optional[int]:
    """A circle whose diameter is the view's whole extent along ``axis`` (round parts)."""
    lo, hi = geom.bounds[axis * 2], geom.bounds[axis * 2 + 1]
    for i, e in enumerate(geom.edges):
        info = edge_info(e)
        if info["kind"] == "circle" and abs(info["center"][axis] - info["radius"] - lo) < 2e-3 and \
                abs(info["center"][axis] + info["radius"] - hi) < 2e-3 and geom.visible(i):
            return i
    return None


MAX_POSITIONS = 12  # hole positions dimensioned one by one per group and direction; more would bury the view


def plan_auto(ctx: FreeCADContext, page: Any, meta: Dict[str, Any], views: List[Any], overall: bool,
              holes: bool, budget: Optional[DrawingBudget] = None
              ) -> Tuple[List[Dict[str, Any]], List[str], List[Dict[str, Any]]]:
    """Dimensions to add: overall sizes and hole callouts / positions. Returns (planned, notes, hole groups).

    Hole groups are left out (and recorded in ``budget``) once the time budget is used up."""
    roles = meta["views"]
    notes: List[str] = []
    planned: List[Dict[str, Any]] = []
    ortho = sorted([v for v in views if roles.get(v.Name) in ORTHO],
                   key=lambda v: ROLE_PRIORITY.index(roles[v.Name]))
    if not ortho:
        raise ToolError("the drawing has no orthographic view to dimension (front, top, right ...)")
    objs = list(ortho[0].Source)
    shape = source_shape(ctx, objs)
    geoms = {v.Name: ViewGeom(v) for v in ortho}
    projectors = {v.Name: Projector(ctx, v, geoms[v.Name], shape) for v in ortho}
    model_axes = {"X": (1.0, 0.0, 0.0), "Y": (0.0, 1.0, 0.0), "Z": (0.0, 0.0, 1.0)}

    if overall:
        bb = shape.BoundBox
        lengths = {"X": bb.XLength, "Y": bb.YLength, "Z": bb.ZLength}
        for name, axis in model_axes.items():
            if lengths[name] < 1e-6:
                continue
            done = False
            for v in ortho:
                pr = projectors[v.Name]
                d2 = pr.direction(axis)
                if abs(abs(d2[0]) - 1) < 1e-6:
                    sheet_axis = 0
                elif abs(abs(d2[1]) - 1) < 1e-6:
                    sheet_axis = 1
                else:
                    continue
                geom = geoms[v.Name]
                ends = _extreme_vertices(geom, sheet_axis)
                if ends is not None:
                    planned.append({"view": v, "type": "DistanceX" if sheet_axis == 0 else "DistanceY",
                                    "refs": ["Vertex%d" % ends[0], "Vertex%d" % ends[1]],
                                    "role": "overall:%s" % name, "place": "bottom" if sheet_axis == 0 else "left"})
                    done = True
                    break
                circle = _overall_circle(geom, sheet_axis)
                if circle is not None:
                    planned.append({"view": v, "type": "Diameter", "refs": ["Edge%d" % circle],
                                    "role": "overall:%s" % name, "place": "top"})
                    done = True
                    break
            if not done:
                notes.append("overall %s size (%s mm) not dimensioned: no view shows it between two vertices"
                             % (name, sheet.fmt_num(lengths[name])))

    groups: List[Dict[str, Any]] = []
    if holes:
        found = []
        for solid in (shape.Solids or [shape]):
            found.extend(find_holes(solid))
        apply_metadata(found, hole_metadata(ctx, objs))
        groups = group_holes(found)
        for g in groups:
            g["status"] = "not dimensioned"
            if budget is not None and budget.exceeded():
                budget.skip("%s: not dimensioned, the time_budget is used up" % g["callout"])
                continue
            target = None
            for v in ortho:
                if not projectors[v.Name].along(g["axis"]):
                    continue
                geom, pr = geoms[v.Name], projectors[v.Name]
                circles = []
                for h in g["members"]:
                    c2 = pr(h["point"])
                    idx = geom.find_circle(c2, h["diameter"] / 2.0)
                    circles.append((h, c2, idx))
                if all(idx is not None for _, _, idx in circles):
                    visible = sum(1 for _, _, idx in circles if geom.visible(idx))
                    if target is None or visible > target[2]:
                        target = (v, circles, visible)
            if target is None:
                notes.append("%s: no view looks along the hole axis (%s); add a view in that direction"
                             % (g["callout"], axis_name(g["axis"])))
                continue
            v, circles, _ = target
            geom = geoms[v.Name]
            g["view"] = v.Name
            # the callout points at the member nearest the top right corner
            h, c2, idx = max(circles, key=lambda it: it[1][0] + it[1][1])
            planned.append({"view": v, "type": "Diameter", "refs": ["Edge%d" % idx], "text": g["callout"],
                            "role": "holes:%s" % g["key"], "place": "top"})
            # positions of the hole centres from the lower left datum, one dimension per distinct x / y
            for axis, dtype, place, label in ((0, "DistanceX", "bottom", "x"), (1, "DistanceY", "left", "y")):
                datum = _extreme_vertices(geom, axis)
                if datum is None:
                    notes.append("%s: hole %s positions not dimensioned (no vertex on the %s edge of %s)"
                                 % (g["callout"], label, "left" if axis == 0 else "bottom", v.Label))
                    continue
                datum_i = datum[0]
                base = geom.vertices[datum_i][axis]
                seen: List[float] = []
                distinct = {round(p2[axis], 3) for _h, p2, _i in circles if abs(p2[axis] - base) >= 1e-3}
                if len(distinct) > MAX_POSITIONS:
                    notes.append("%s: the %d hole %s positions are not dimensioned one by one (more than %d); "
                                 "dimension the pattern's pitch explicitly"
                                 % (g["callout"], len(distinct), label, MAX_POSITIONS))
                    continue
                for h_, p2, _idx in circles:
                    coord = p2[axis]
                    if abs(coord - base) < 1e-3 or any(abs(coord - s) < 1e-3 for s in seen):
                        continue
                    seen.append(coord)
                    vi = geom.find_vertex(p2)
                    if vi is None:
                        notes.append("%s: no centre point for a hole in %s, so its position is not dimensioned"
                                     % (g["callout"], v.Label))
                        continue
                    planned.append({"view": v, "type": dtype, "refs": ["Vertex%d" % datum_i, "Vertex%d" % vi],
                                    "role": "holepos:%s:%s:%s" % (v.Name, label, sheet.fmt_num(coord - base, 3)),
                                    "place": place})
            g["status"] = "dimensioned"
    return planned, notes, groups


def _draw_edge(canvas: sheet.Canvas, e: Any, ox: float, oy: float, s: float, width: float,
               dash: Optional[Sequence[float]]) -> None:
    info = edge_info(e)
    if info["kind"] == "line":
        (x1, y1), (x2, y2) = info["start"], info["end"]
        canvas.line(ox + s * x1, oy + s * y1, ox + s * x2, oy + s * y2, width, dash)
    elif info["kind"] == "circle":
        cx, cy = info["center"]
        canvas.circle(ox + s * cx, oy + s * cy, s * info["radius"], width, dash)
    elif info["kind"] == "arc":
        cx, cy = info["center"]
        p0, pm, p1 = (e.valueAt(t) for t in (e.FirstParameter, (e.FirstParameter + e.LastParameter) / 2.0,
                                               e.LastParameter))
        a0 = math.degrees(math.atan2(p0.y - cy, p0.x - cx))
        am = math.degrees(math.atan2(pm.y - cy, pm.x - cx))
        a1 = math.degrees(math.atan2(p1.y - cy, p1.x - cx))
        ccw = (a1 - a0) % 360.0
        sweep = ccw if (am - a0) % 360.0 < ccw else -((a0 - a1) % 360.0)
        canvas.arc(ox + s * cx, oy + s * cy, s * info["radius"], a0, sweep, width, dash)
    else:
        pts = [(ox + s * p[0], oy + s * p[1]) for p in edge_points(e)]
        canvas.polyline(pts, width, dash)


def render_page(ctx: FreeCADContext, page: Any) -> sheet.Canvas:
    """Draw a TechDraw page (template, views, sections, dimensions) for the built-in SVG / PDF writer."""
    meta = load_meta(page)
    canvas = sheet.Canvas(meta["width"], meta["height"])
    fields = dict(page.Template.EditableTexts) if page.Template is not None else {}
    sheet.draw_sheet(canvas, fields, meta["projection"])
    views = part_views(page)
    geoms = {v.Name: ViewGeom(v) for v in views}
    for v in views:
        if not getattr(v, "Visibility", True):
            continue
        g = geoms[v.Name]
        ox, oy = view_origin(v)
        s = view_scale(v)
        for i, e in enumerate(g.edges):
            if g.visible(i):
                _draw_edge(canvas, e, ox, oy, s, sheet.THICK, None)
            else:
                _draw_edge(canvas, e, ox, oy, s, sheet.THIN, sheet.HIDDEN_DASH)
        # centre marks on holes and round edges seen end-on
        for i, e in enumerate(g.edges[: g.n_visible]):
            info = edge_info(e)
            if info["kind"] == "circle":
                cx, cy, rr = ox + s * info["center"][0], oy + s * info["center"][1], s * info["radius"] + 2.0
                canvas.line(cx - rr, cy, cx + rr, cy, sheet.THIN, sheet.CHAIN_DASH)
                canvas.line(cx, cy - rr, cx, cy + rr, sheet.THIN, sheet.CHAIN_DASH)
        if v.TypeId == "TechDraw::DrawViewSection":
            _draw_section(ctx, canvas, v, g, geoms)
    for d in page_dimensions(page):
        try:
            _draw_dimension(canvas, d, geoms)
        except Exception:
            continue  # a dimension we cannot interpret is left out rather than failing the export
    return canvas


def _draw_dimension(canvas: sheet.Canvas, d: Any, geoms: Dict[str, ViewGeom]) -> None:
    view, refs = dimension_refs(d)
    if view is None or view.Name not in geoms or not getattr(d, "Visibility", True):
        return
    pts = dimension_geometry(geoms[view.Name], refs, d.Type)
    ox, oy = view_origin(view)
    s = view_scale(view)
    label = (ox + as_float(d.X), oy + as_float(d.Y))
    text = dim_text(d, pts["value"])

    def page_pt(p: P2) -> P2:
        return (ox + s * p[0], oy + s * p[1])

    if d.Type in ("Radius", "Diameter"):
        kind = "leader" if getattr(d, "Arbitrary", False) else d.Type.lower()
        sheet.draw_radial_dimension(canvas, page_pt(pts["center"]), s * pts["radius"], label, text, kind)
    elif d.Type == "Angle":
        sheet.draw_angle_dimension(canvas, page_pt(pts["vertex"]), pts["d1"], pts["d2"], label, text)
    else:
        kind = {"DistanceX": "x", "DistanceY": "y"}.get(d.Type, "aligned")
        sheet.draw_linear_dimension(canvas, page_pt(pts["p1"]), page_pt(pts["p2"]), label, text, kind)


def _draw_section(ctx: FreeCADContext, canvas: sheet.Canvas, sec: Any, geom: ViewGeom,
                  geoms: Dict[str, ViewGeom]) -> None:
    """Hatching on the cut face, the caption and the cutting line on the base view."""
    normal = normalized(as_vec(sec.SectionNormal))
    origin = as_vec(sec.SectionOrigin)
    symbol = str(getattr(sec, "SectionSymbol", "") or "A")
    ox, oy = view_origin(sec)
    s = view_scale(sec)
    try:
        shape = source_shape(ctx, list(sec.Source))
        kept = kept_piece(ctx, shape, origin, normal)
        pr = Projector(ctx, sec, geom, kept)
        polys = []
        for wire in shape.slice(ctx.App.Vector(*normal), dot(normal, origin)):
            pts = [pr(as_vec(p)) for p in wire.discretize(Deflection=0.01)]
            polys.append([(ox + s * x, oy + s * y) for x, y in pts])
        sheet.hatch(canvas, polys)
    except Exception:
        pass
    gx0, gx1, gy0, _gy1 = geom.bounds
    canvas.text(ox + s * (gx0 + gx1) / 2.0, oy + s * gy0 - 8.0, "SECTION %s-%s" % (symbol, symbol), 5.0, "middle")
    base = sec.BaseView
    if base is None or base.Name not in geoms:
        return
    bgeom = geoms[base.Name]
    try:
        bshape = source_shape(ctx, list(base.Source))
        bpr = Projector(ctx, base, bgeom, bshape)
    except Exception:
        return
    bx, by = view_origin(base)
    bs = view_scale(base)
    o2 = bpr(origin)
    t3 = cross(normal, bpr.axes[2])
    t2 = bpr.direction(t3)
    n = math.hypot(*t2)
    if n < 1e-9:
        return
    t2 = (t2[0] / n, t2[1] / n)
    x0, x1, y0, y1 = bgeom.bounds
    reach = max(x1 - x0, y1 - y0) * 2.0 + 10.0
    ts = []
    for k in range(2):  # clip the infinite trace to the view's bounding box
        if abs(t2[k]) > 1e-12:
            lo, hi = (x0, x1) if k == 0 else (y0, y1)
            ts.extend(sorted(((lo - o2[k]) / t2[k], (hi - o2[k]) / t2[k])))
    t_lo = max([t for t in ts[0::2]] or [-reach])
    t_hi = min([t for t in ts[1::2]] or [reach])
    ext = 5.0 / bs
    a = (bx + bs * (o2[0] + t2[0] * (t_lo - ext)), by + bs * (o2[1] + t2[1] * (t_lo - ext)))
    b = (bx + bs * (o2[0] + t2[0] * (t_hi + ext)), by + bs * (o2[1] + t2[1] * (t_hi + ext)))
    view_dir = bpr.direction(scaled(normal, -1.0))
    sheet.draw_section_line(canvas, a, b, view_dir, symbol)


def gui_export(ctx: FreeCADContext, page: Any, path: str, fmt: str) -> None:
    """Export through TechDrawGui.

    The page's window must be open first (exporting a page that was never shown crashes FreeCAD 26).
    Opening it also switches to the TechDraw workbench, so the user's workbench and active window
    (usually the 3D view, which capture_view needs) are restored afterwards.
    """
    import TechDrawGui  # type: ignore

    QtCore = qtcore()
    Gui = ctx.Gui
    area = previous = workbench = None
    try:
        workbench = Gui.activeWorkbench().name()
    except Exception:
        pass
    try:
        from PySide import QtWidgets  # type: ignore

        area = Gui.getMainWindow().findChild(QtWidgets.QMdiArea)
        previous = area.activeSubWindow() if area is not None else None
    except Exception:
        area = None
    try:
        page.ViewObject.doubleClicked()
        deadline = time.time() + 0.5
        while time.time() < deadline:
            pump_events(QtCore)
            time.sleep(0.02)
        if fmt == ".pdf":
            TechDrawGui.exportPageAsPdf(page, path)
        else:
            TechDrawGui.exportPageAsSvg(page, path)
    finally:
        try:
            if workbench and Gui.activeWorkbench().name() != workbench:
                Gui.activateWorkbench(workbench)
        except Exception:
            pass
        if area is not None and previous is not None:
            try:
                area.setActiveSubWindow(previous)
            except Exception:
                pass


def title_defaults(ctx: FreeCADContext, objs: Sequence[Any]) -> Dict[str, str]:
    App = ctx.App
    author = ""
    try:
        author = App.ParamGet("User parameter:BaseApp/Preferences/Document").GetString("prefAuthor", "")
    except Exception:
        pass
    doc = ctx.active_doc()
    title = objs[0].Label if len(objs) == 1 else (doc.Label or "Assembly")
    return {"title": title, "author": author, "drawing_number": "", "material": material_of(objs), "revision": "",
            "date": datetime.date.today().isoformat()}


def material_of(objs: Sequence[Any]) -> str:
    """The material assigned to the objects (see materials.object_material), joined if they differ."""
    names: List[str] = []
    for o in objs:
        try:
            assigned = object_material(o)
        except Exception:
            assigned = None
        if assigned is not None and assigned.name and assigned.name not in names:
            names.append(assigned.name)
    return ", ".join(names)


def default_projection(ctx: FreeCADContext) -> str:
    try:
        grp = ctx.App.ParamGet("User parameter:BaseApp/Preferences/Mod/TechDraw/General")
        return "third_angle" if grp.GetInt("ProjectionAngle", 0) == 1 else "first_angle"
    except Exception:
        return "first_angle"


def describe_view(v: Any, meta: Dict[str, Any], geom: Optional[ViewGeom] = None) -> Dict[str, Any]:
    geom = geom or ViewGeom(v)
    s = view_scale(v)
    x, y = view_origin(v)
    w, h = geom.size
    return {"name": v.Name, "label": v.Label, "role": meta["views"].get(v.Name, role_of(v)),
            "center": [round(x, 1), round(y, 1)], "size_on_sheet": [round(w * s, 1), round(h * s, 1)],
            "edges": len(geom.edges), "hidden_edges": len(geom.edges) - geom.n_visible}


def layout_problems(page: Any, meta: Dict[str, Any]) -> List[str]:
    """Views whose outlines overlap each other, the title block or the frame."""
    boxes = []
    for v in part_views(page):
        g = ViewGeom(v)
        s = view_scale(v)
        ox, oy = view_origin(v)
        x0, x1, y0, y1 = g.bounds
        boxes.append((v.Label, sheet.Rect(ox + s * x0, oy + s * y0, ox + s * x1, oy + s * y1)))
    out = []
    frame = sheet.frame_rect(meta["width"], meta["height"])
    tb = sheet.title_block_rect(meta["width"], meta["height"])
    for i, (name, r) in enumerate(boxes):
        if not r.inside(frame):
            out.append("%s extends past the frame" % name)
        if r.overlaps(tb):
            out.append("%s overlaps the title block" % name)
        for other, r2 in boxes[i + 1:]:
            if r.overlaps(r2):
                out.append("%s overlaps %s" % (name, other))
    return out


def page_summary(ctx: FreeCADContext, page: Any, meta: Dict[str, Any]) -> Dict[str, Any]:
    views = part_views(page)
    geoms = {v.Name: ViewGeom(v) for v in views}
    out = {
        "page": page.Name,
        "label": page.Label,
        "sheet": "%s %s" % (meta.get("sheet", ""), meta.get("orientation", "")),
        "scale": sheet.format_scale(meta.get("scale") or (view_scale(views[0]) if views else 1.0)),
        "projection": meta["projection"].replace("_", " "),
        "views": [describe_view(v, meta, geoms[v.Name]) for v in views],
        "dimensions": len(page_dimensions(page)),
    }
    problems = layout_problems(page, meta)
    out["fits"] = not problems
    if problems:
        out["layout_problems"] = problems
    return out

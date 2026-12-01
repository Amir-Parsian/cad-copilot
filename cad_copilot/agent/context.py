"""Compact snapshot of the FreeCAD state, prepended to each user message."""

from __future__ import annotations

from typing import Any, List

from ..tools.drawing_pages import drawing_summary
from ..tools.materials import object_material

_HELPER_TYPES = {"App::Origin", "App::Line", "App::Plane", "App::Point", "App::LocalCoordinateSystem"}


def freecad_version(App: Any) -> str:
    try:
        v = App.Version()
        return ".".join(str(x) for x in v[:3])
    except Exception:
        return ""


def _fmt_size(size: List[float]) -> str:
    return " x ".join("%g" % s for s in size)


def _material_name(obj: Any) -> str:
    try:
        assigned = object_material(obj)
    except Exception:
        return ""
    return assigned.name if assigned is not None else ""


def document_context(ctx: Any, max_objects: int = 40) -> str:
    """Build the <freecad_context> block. Runs on the GUI thread."""
    App = ctx.App
    lines = ["<freecad_context>"]
    lines.append("FreeCAD %s, GUI %s" % (freecad_version(App) or "?", "available" if ctx.gui_available else "not available (headless)"))
    doc = App.ActiveDocument
    if doc is None:
        lines.append("No document is open (modifying tools create one automatically).")
        lines.append("</freecad_context>")
        return "\n".join(lines)

    objs = [o for o in doc.Objects if o.TypeId not in _HELPER_TYPES]
    lines.append(
        'Active document: "%s" (%s), %d objects' % (doc.Label, doc.FileName or "not saved yet", len(objs))
    )
    others = [d for d in App.listDocuments() if d != doc.Name]
    if others:
        lines.append("Other open documents: %s" % ", ".join(others))
    try:
        body = ctx.active_body()
    except Exception:
        body = None
    if body is not None:
        tip = getattr(body, "Tip", None)
        lines.append("Active body: %s (tip: %s)" % (body.Name, tip.Name if tip is not None else "none"))

    # Top-level objects only: children of Bodies are summarised by their Body, and drawing views,
    # dimensions and templates by their drawing page.
    top = []
    for o in objs:
        if o.TypeId.startswith("TechDraw::") and o.TypeId != "TechDraw::DrawPage":
            continue
        try:
            parent = o.getParentGeoFeatureGroup()
        except Exception:
            parent = None
        if parent is None or o.TypeId == "PartDesign::Body":
            top.append(o)
    if top:
        lines.append("Objects:")
        for o in top[:max_objects]:
            desc = '- %s "%s" [%s]' % (o.Name, o.Label, o.TypeId)
            shape = getattr(o, "Shape", None)
            try:
                if shape is not None and not shape.isNull() and not o.TypeId.startswith("Sketcher::"):
                    bb = shape.BoundBox
                    desc += " size %s mm" % _fmt_size([round(bb.XLength, 3), round(bb.YLength, 3), round(bb.ZLength, 3)])
            except Exception:
                pass
            material = _material_name(o)
            if material:
                desc += " [%s]" % material
            if not getattr(o, "Visibility", True):
                desc += " (hidden)"
            st = getattr(o, "State", []) or []
            if "Invalid" in st or "Error" in st:
                desc += " (ERROR)"
            if o.TypeId == "TechDraw::DrawPage":
                desc += " drawing: %s" % drawing_summary(o)
            if o.TypeId == "PartDesign::Body":
                feats = [f.Name for f in getattr(o, "Group", []) if f.TypeId not in _HELPER_TYPES]
                if feats:
                    desc += " features: " + ", ".join(feats[:25]) + (" ..." if len(feats) > 25 else "")
            lines.append(desc)
        if len(top) > max_objects:
            lines.append("- ... %d more (use get_document_info)" % (len(top) - max_objects))

    if ctx.Gui is not None:
        try:
            sel = []
            for s in ctx.Gui.Selection.getSelectionEx():
                subs = ", ".join(s.SubElementNames) if s.SubElementNames else ""
                sel.append(s.ObjectName + (": " + subs if subs else ""))
            if sel:
                lines.append("User selection: " + "; ".join(sel))
        except Exception:
            pass
    lines.append("</freecad_context>")
    return "\n".join(lines)

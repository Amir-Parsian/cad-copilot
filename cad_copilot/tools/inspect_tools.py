"""Measurement and geometry checks."""

from __future__ import annotations

import math
from typing import Any, Dict

from .document_tools import describe_element
from .fc import FreeCADContext, r, rv
from .material_tools import sig
from .materials import mass_g, object_material
from .mesh_tools import is_mesh, mesh_report
from .registry import ToolError, ToolRegistry, boolean, string


def resolve_reference(ctx: FreeCADContext, ref: str):
    """'Box' -> (obj, shape); 'Box:Face3' or 'Box.Face3' -> (obj, sub-shape)."""
    obj_name, sub = ref, None
    for sep in (":", "."):
        if sep in ref:
            head, tail = ref.rsplit(sep, 1)
            if tail[:4].lower() in ("face", "edge", "vert"):
                obj_name, sub = head, tail
                break
    obj = ctx.get_shape_obj(obj_name)
    shape = ctx.shape_of(obj)
    if sub is None:
        return obj, shape, None
    norm = sub[0].upper() + sub[1:]
    try:
        return obj, shape.getElement(norm), norm
    except Exception:
        raise ToolError("%s has no element %s" % (obj.Name, sub))


def _mesh_reference(ctx: FreeCADContext, ref: str):
    """The mesh object ``ref`` names ('Scan', or 'Scan:Face1' which meshes do not have), or None."""
    name = ref
    for sep in (":", "."):
        if sep in ref:
            head, tail = ref.rsplit(sep, 1)
            if tail[:4].lower() in ("face", "edge", "vert"):
                name = head
                break
    try:
        obj = ctx.get(name)
    except ToolError:
        return None
    if not is_mesh(obj):
        return None
    if name != ref:
        raise ToolError("%s is a mesh: it has triangles, no faces, edges or vertices. Measure the whole mesh, or "
                        "convert it with mesh_to_solid" % obj.Name)
    return obj


def _mesh_mass(out: Dict[str, Any], obj) -> None:
    assigned = object_material(obj)
    if assigned is not None and out.get("volume"):
        out["material"] = assigned.name
        out["mass_g"] = sig(mass_g(out["volume"], assigned.density))


def _direction(shape):
    """Normal of a planar face or direction of a straight edge (or None)."""
    t = type(shape).__name__
    if t == "Face" and type(shape.Surface).__name__ == "Plane":
        u, v = shape.Surface.parameter(shape.CenterOfMass)
        return shape.normalAt(u, v)
    if t == "Edge" and type(shape.Curve).__name__ == "Line":
        vs = shape.Vertexes
        d = vs[-1].Point.sub(vs[0].Point)
        if d.Length > 0:
            d.normalize()
            return d
    return None


def register(reg: ToolRegistry) -> None:
    @reg.tool(
        "measure",
        """
        Measure geometry. With one reference: size, volume, area, center of mass, length or radius
        (and mass_g when the object has a material; mass_properties gives full mass and inertia).
        For a mesh (imported STL, OBJ, 3MF, PLY): triangles, bounding box, area, volume, and whether
        it is closed, manifold, consistently oriented and free of self-intersections.
        With two references: minimum distance (with the closest points) and, for planar faces or
        straight edges, the angle between them. References are object names or 'Object:Face3' /
        'Object:Edge5' / 'Object:Vertex2' sub-elements.
        """,
        {
            "a": string("First reference, e.g. 'Pad' or 'Pad:Face3'."),
            "b": string("Optional second reference."),
        },
        required=["a"],
        category="inspect",
    )
    def measure(ctx: FreeCADContext, args: Dict[str, Any]):
        mesh_a = _mesh_reference(ctx, args["a"])
        if mesh_a is not None:
            if args.get("b"):
                raise ToolError("%s is a mesh: measure gives its size, volume and defects on its own. For distances, "
                                "convert it with mesh_to_solid first" % mesh_a.Name)
            out_m: Dict[str, Any] = {"object": mesh_a.Name}
            out_m.update(mesh_report(mesh_a.Mesh))
            _mesh_mass(out_m, mesh_a)
            return out_m
        if args.get("b") and _mesh_reference(ctx, args["b"]) is not None:
            raise ToolError("%s is a mesh; convert it with mesh_to_solid to measure distances to it" % args["b"])
        obj_a, sh_a, sub_a = resolve_reference(ctx, args["a"])
        if not args.get("b"):
            if sub_a:
                return {"reference": args["a"], **describe_element(ctx, sh_a, sub_a)}
            out: Dict[str, Any] = {"object": obj_a.Name}
            out.update(ctx.shape_summary(sh_a))
            if sh_a.Solids:
                try:
                    total = sum(s.Volume for s in sh_a.Solids)
                    cx = sum(s.Volume * s.CenterOfMass.x for s in sh_a.Solids) / total
                    cy = sum(s.Volume * s.CenterOfMass.y for s in sh_a.Solids) / total
                    cz = sum(s.Volume * s.CenterOfMass.z for s in sh_a.Solids) / total
                    out["center_of_mass"] = [r(cx), r(cy), r(cz)]
                except Exception:
                    pass
                assigned = object_material(obj_a)
                if assigned is not None:
                    out["material"] = assigned.name
                    out["mass_g"] = sig(mass_g(sum(abs(s.Volume) for s in sh_a.Solids), assigned.density))
            return out
        obj_b, sh_b, sub_b = resolve_reference(ctx, args["b"])
        dist, pairs, _info = sh_a.distToShape(sh_b)
        out = {"a": args["a"], "b": args["b"], "min_distance": r(dist)}
        if pairs:
            out["closest_points"] = [rv(pairs[0][0]), rv(pairs[0][1])]
        da, db = _direction(sh_a), _direction(sh_b)
        if da is not None and db is not None:
            cosang = max(-1.0, min(1.0, da.dot(db)))
            ang = math.degrees(math.acos(cosang))
            out["angle_deg"] = r(ang)
            out["angle_between_lines_deg"] = r(min(ang, 180 - ang))
        return out

    @reg.tool(
        "check_geometry",
        """
        Validate an object's shape: B-rep validity, number of solids, closed shells and any errors
        FreeCAD reports. Use after complex operations or before export. For a mesh: closed,
        manifold, orientation, self-intersections and open edges (repair_mesh fixes them).
        """,
        {
            "object": string("Object name or label."),
            "strict": boolean("Run the full (slower) BOP check.", default=False),
        },
        required=["object"],
        category="inspect",
    )
    def check_geometry(ctx: FreeCADContext, args: Dict[str, Any]):
        mesh_obj = _mesh_reference(ctx, args["object"])
        if mesh_obj is not None:
            rep = mesh_report(mesh_obj.Mesh)
            res: Dict[str, Any] = {"object": mesh_obj.Name}
            res.update(rep)
            res["errors"] = rep["problems"] or None
            res["ok"] = not rep["problems"]
            if rep["problems"]:
                res["hint"] = "repair_mesh fixes these; mesh_to_solid then converts the mesh to an editable solid"
            return res
        obj = ctx.get_shape_obj(args["object"])
        sh = obj.Shape
        out: Dict[str, Any] = {"object": obj.Name}
        out.update(ctx.shape_summary(sh))
        out["shells"] = len(sh.Shells)
        out["closed_shells"] = sum(1 for s in sh.Shells if s.isClosed())
        errors, warnings = [], []
        if sh.isNull():
            errors.append("shape is null")
        else:
            try:
                sh.check(bool(args["strict"]))
            except Exception as exc:
                errors.append(str(exc).strip()[:2000])
        if not sh.Solids:
            warnings.append("no solids (surface or wire geometry only)")
        if len(sh.Solids) > 1:
            warnings.append("%d separate solids - fuse them if a single part is intended" % len(sh.Solids))
        if out["shells"] and out["closed_shells"] < out["shells"]:
            warnings.append("%d open shell(s)" % (out["shells"] - out["closed_shells"]))
        status = ctx.status_message(obj)
        if status:
            errors.append("feature status: " + status)
        out["errors"] = errors or None
        out["warnings"] = warnings or None
        out["ok"] = not errors
        return out

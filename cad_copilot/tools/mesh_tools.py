"""Mesh objects (STL, OBJ, 3MF, PLY imports): measure, repair, convert to a solid, and edit.

An imported mesh is a ``Mesh::Feature``: triangles only, no faces or edges a CAD tool can use. This
module gives the copilot (and the page's ribbon) what 3D-print files need:

* :func:`mesh_report` - triangles, bounding box, area, volume, and whether the mesh is closed,
  manifold, consistently oriented and free of self-intersections (used by ``measure``,
  ``check_geometry``, ``get_object_details`` and the properties panel);
* ``repair_mesh`` - merge duplicate points and triangles, drop degenerate ones, remove non-manifold
  parts, fix self-intersections, fill holes and orient the normals outwards;
* ``mesh_to_solid`` - a Part solid from a closed mesh: sewn, made a solid and refined (coplanar
  triangles merged into planar faces), checked to be a valid closed solid of the mesh's volume,
  so that holes, fillets and booleans work on it;
* ``edit_mesh`` - mesh-level scale, boolean and decimation, for files where conversion is
  impractical (organic shapes with many curved triangles).

The pure helpers (signed volume, mass properties of a triangle mesh, open edges) take plain
lists, so they are unit-tested without FreeCAD; FreeCAD is imported only inside functions.
"""

from __future__ import annotations

from typing import Any, Dict, List, Sequence, Tuple

from .fc import FreeCADContext, r
from .registry import ToolError, ToolRegistry, array, boolean, enum, integer, num, string

# facets: above these the slow checks are skipped (and said so) or the conversion refused
SELF_INTERSECTION_LIMIT = 400000
PYTHON_LOOP_LIMIT = 2000000
CONVERT_LIMIT = 20000  # sewing and refining take about a second per 1000 triangles at this size
FACETED_NOTE_FACES = 30  # a converted solid with more faces than this gets a note about faceted curved areas
VOLUME_TOLERANCE = 0.005  # relative: a converted solid's volume must match the mesh's within this

Point = Sequence[float]
Facet = Sequence[int]


def is_mesh(obj: Any) -> bool:
    return str(getattr(obj, "TypeId", "")).startswith("Mesh::") and getattr(obj, "Mesh", None) is not None


# --------------------------------------------------------------------------
# pure geometry on (points, facets) - no FreeCAD
# --------------------------------------------------------------------------

def _xyz(p: Any) -> Tuple[float, float, float]:
    try:
        return float(p.x), float(p.y), float(p.z)
    except AttributeError:
        return float(p[0]), float(p[1]), float(p[2])


def signed_volume(points: Sequence[Any], facets: Sequence[Facet]) -> float:
    """Volume enclosed by the triangles (divergence theorem): positive when the normals point out."""
    pts = [_xyz(p) for p in points]
    v = 0.0
    for a, b, c in facets:
        ax, ay, az = pts[a]
        bx, by, bz = pts[b]
        cx, cy, cz = pts[c]
        v += ax * (by * cz - bz * cy) - ay * (bx * cz - bz * cx) + az * (bx * cy - by * cx)
    return v / 6.0


def open_edges(facets: Sequence[Facet]) -> Tuple[int, int]:
    """(boundary edges used by one triangle, non-manifold edges used by more than two)."""
    count: Dict[Tuple[int, int], int] = {}
    for a, b, c in facets:
        for u, w in ((a, b), (b, c), (c, a)):
            key = (u, w) if u < w else (w, u)
            count[key] = count.get(key, 0) + 1
    boundary = sum(1 for n in count.values() if n == 1)
    nonmanifold = sum(1 for n in count.values() if n > 2)
    return boundary, nonmanifold


def mesh_mass_properties(points: Sequence[Any], facets: Sequence[Facet], density_kg_m3: float
                         ) -> Tuple[float, float, List[float], List[List[float]]]:
    """(volume mm^3, mass kg, centre of mass mm, inertia tensor kg*mm^2 about the centre of mass) of the solid
    a closed triangle mesh encloses, from signed tetrahedra to the origin (inward normals are handled:
    the volume's sign is taken out)."""
    pts = [_xyz(p) for p in points]
    vol = 0.0
    cx = cy = cz = 0.0
    # second moments sum(x x^T dV) over the solid
    xx = yy = zz = xy = yz = zx = 0.0
    for ia, ib, ic in facets:
        a, b, c = pts[ia], pts[ib], pts[ic]
        det = (a[0] * (b[1] * c[2] - b[2] * c[1]) - a[1] * (b[0] * c[2] - b[2] * c[0])
               + a[2] * (b[0] * c[1] - b[1] * c[0]))
        v = det / 6.0
        vol += v
        cx += v * (a[0] + b[0] + c[0]) / 4.0
        cy += v * (a[1] + b[1] + c[1]) / 4.0
        cz += v * (a[2] + b[2] + c[2]) / 4.0
        # integral of x_i x_j over a tetrahedron with one vertex at the origin:
        # det/120 * (sum over vertices p_i q_j + (sum p_i)(sum q_j))
        s = [a[k] + b[k] + c[k] for k in range(3)]

        def m(i: int, j: int) -> float:
            return det / 120.0 * (a[i] * a[j] + b[i] * b[j] + c[i] * c[j] + s[i] * s[j])

        xx += m(0, 0)
        yy += m(1, 1)
        zz += m(2, 2)
        xy += m(0, 1)
        yz += m(1, 2)
        zx += m(2, 0)
    if abs(vol) < 1e-12:
        raise ValueError("the mesh encloses no volume")
    sign = 1.0 if vol > 0 else -1.0
    vol *= sign
    xx, yy, zz, xy, yz, zx = (sign * x for x in (xx, yy, zz, xy, yz, zx))
    com = [sign * cx / vol, sign * cy / vol, sign * cz / vol]
    # move the second moments to the centre of mass
    xx -= vol * com[0] * com[0]
    yy -= vol * com[1] * com[1]
    zz -= vol * com[2] * com[2]
    xy -= vol * com[0] * com[1]
    yz -= vol * com[1] * com[2]
    zx -= vol * com[2] * com[0]
    rho = density_kg_m3 * 1e-9  # kg/mm^3
    inertia = [[rho * (yy + zz), -rho * xy, -rho * zx],
               [-rho * xy, rho * (xx + zz), -rho * yz],
               [-rho * zx, -rho * yz, rho * (xx + yy)]]
    return vol, vol * rho, com, inertia


# --------------------------------------------------------------------------
# reports
# --------------------------------------------------------------------------

def _call(fn: Any, *args: Any) -> Any:
    try:
        return fn(*args)
    except Exception:
        return None


def mesh_report(mesh: Any, deep: bool = True) -> Dict[str, Any]:
    """What a mesh is like: size, area, volume, and the defects that matter for printing and conversion.

    ``deep`` also runs the slower checks (self-intersections, orientation of the volume, open edges)
    on meshes up to SELF_INTERSECTION_LIMIT triangles.
    """
    n = int(mesh.CountFacets)
    out: Dict[str, Any] = {"kind": "mesh", "triangles": n, "points": int(mesh.CountPoints)}
    bb = mesh.BoundBox
    if n:
        out["bbox_min"] = [r(bb.XMin), r(bb.YMin), r(bb.ZMin)]
        out["bbox_max"] = [r(bb.XMax), r(bb.YMax), r(bb.ZMax)]
        out["size"] = [r(bb.XLength), r(bb.YLength), r(bb.ZLength)]
    out["area"] = r(float(mesh.Area), 3)
    closed = bool(_call(mesh.isSolid))
    out["closed"] = closed
    nonmanifold = bool(_call(mesh.hasNonManifolds))
    out["manifold"] = not nonmanifold
    bad_orient = _call(mesh.countNonUniformOrientedFacets)
    out["consistent_normals"] = not bad_orient
    if bad_orient:
        out["flipped_triangles"] = int(bad_orient)
    comps = _call(mesh.countComponents)
    if comps is not None:
        out["components"] = int(comps)
    problems: List[str] = []
    skipped: List[str] = []
    points = facets = None
    if deep and n <= PYTHON_LOOP_LIMIT:
        try:
            points, facets = mesh.Topology
        except Exception:
            points = facets = None
    if closed:
        volume = abs(float(mesh.Volume))
        if points is not None:
            signed = signed_volume(points, facets)
            volume = abs(signed)
            if signed < 0 and not bad_orient:
                out["normals_inward"] = True
                problems.append("the normals point inwards (repair_mesh fix_normals turns them out)")
        out["volume"] = r(volume, 3)
        try:
            c = mesh.CenterOfGravity
            out["center_of_mass"] = [r(c.x), r(c.y), r(c.z)]
        except Exception:
            pass
    else:
        if facets is not None:
            boundary, _nm = open_edges(facets)
            out["open_edges"] = boundary
        problems.append("the mesh is not closed (%s): it has holes, so it encloses no volume"
                        % ("%d open edges" % out["open_edges"] if out.get("open_edges") else "open edges"))
    if nonmanifold:
        problems.append("non-manifold edges or points (three or more triangles share an edge)")
    if bad_orient:
        problems.append("%d triangles face the wrong way" % int(bad_orient))
    if deep and n <= SELF_INTERSECTION_LIMIT:
        si = _call(mesh.hasSelfIntersections)
        if si is not None:
            out["self_intersecting"] = bool(si)
            if si:
                problems.append("the mesh intersects itself")
    elif n:
        skipped.append("self-intersection test (over %d triangles)" % SELF_INTERSECTION_LIMIT)
    if _call(mesh.hasInvalidPoints):
        problems.append("points with invalid coordinates")
    if comps and comps > 1:
        out["note"] = "%d separate pieces" % comps
    out["watertight"] = closed and not nonmanifold
    out["problems"] = problems
    if skipped:
        out["not_checked"] = skipped
    return out


def mesh_summary(obj: Any) -> Dict[str, Any]:
    """Quick facts for object descriptions (no slow checks)."""
    m = obj.Mesh
    out: Dict[str, Any] = {"triangles": int(m.CountFacets)}
    if m.CountFacets:
        bb = m.BoundBox
        out["size"] = [r(bb.XLength), r(bb.YLength), r(bb.ZLength)]
    closed = bool(_call(m.isSolid))
    out["closed"] = closed
    if closed:
        out["volume"] = r(abs(float(m.Volume)), 3)
    out["area"] = r(float(m.Area), 3)
    return out


def get_mesh_obj(ctx: FreeCADContext, ref: str) -> Any:
    obj = ctx.get(ref)
    if not is_mesh(obj):
        raise ToolError("%s is not a mesh (it is a %s); this works on imported STL, OBJ, 3MF or PLY meshes"
                        % (obj.Name, obj.TypeId))
    return obj


def _counts(mesh: Any) -> Dict[str, int]:
    return {"triangles": int(mesh.CountFacets), "points": int(mesh.CountPoints)}


# --------------------------------------------------------------------------
# repair
# --------------------------------------------------------------------------

REPAIR_STEPS = ["remove_duplicates", "remove_degenerate", "remove_non_manifolds", "fix_self_intersections",
                "fill_holes", "fix_normals"]


def repair(mesh: Any, steps: Sequence[str], max_hole_edges: int = 1000,
           remove_components_below: int = 0) -> List[Dict[str, Any]]:
    """Repair ``mesh`` in place; returns what each step changed."""
    log: List[Dict[str, Any]] = []

    def step(name: str, fn: Any) -> None:
        before = _counts(mesh)
        try:
            fn()
        except Exception as exc:
            log.append({"step": name, "error": str(exc)[:200]})
            return
        after = _counts(mesh)
        entry: Dict[str, Any] = {"step": name}
        dt = after["triangles"] - before["triangles"]
        dp = after["points"] - before["points"]
        if dt:
            entry["triangles"] = dt
        if dp:
            entry["points"] = dp
        log.append(entry)

    if "remove_duplicates" in steps:
        step("remove_duplicates", lambda: (mesh.removeDuplicatedPoints(), mesh.removeDuplicatedFacets()))
    if "remove_degenerate" in steps:
        step("remove_degenerate", lambda: (mesh.fixDegenerations(0.0), mesh.fixIndices()))
    if remove_components_below > 0:
        step("remove_small_components", lambda: mesh.removeComponents(int(remove_components_below)))
    if "remove_non_manifolds" in steps:
        step("remove_non_manifolds", lambda: (mesh.removeNonManifolds(), mesh.removeNonManifoldPoints()))
    if "fix_self_intersections" in steps:
        step("fix_self_intersections", lambda: mesh.fixSelfIntersections())
    if "fill_holes" in steps:
        step("fill_holes", lambda: mesh.fillupHoles(int(max_hole_edges), 0, 0.0))
    if "fix_normals" in steps:
        def normals() -> None:
            mesh.harmonizeNormals()
            if mesh.isSolid() and mesh.CountFacets <= PYTHON_LOOP_LIMIT:
                points, facets = mesh.Topology
                if signed_volume(points, facets) < 0:
                    mesh.flipNormals()
        step("fix_normals", normals)
    return log


# --------------------------------------------------------------------------
# conversion
# --------------------------------------------------------------------------

def solid_from_mesh(mesh: Any, tolerance: float = 0.05, refine: bool = True,
                    max_triangles: int = CONVERT_LIMIT) -> Tuple[Any, Dict[str, Any]]:
    """A valid closed Part solid from a watertight mesh, and facts about the conversion.

    Raises ToolError with what is wrong when the mesh is not watertight or the result is no valid solid.
    """
    import Part  # type: ignore

    n = int(mesh.CountFacets)
    if n == 0:
        raise ToolError("the mesh is empty")
    if n > max_triangles:
        raise ToolError("the mesh has %d triangles; converting more than %d into B-rep faces takes minutes and "
                        "makes a heavy model. Reduce it first with edit_mesh operation=decimate, keep it as a mesh "
                        "(edit_mesh scales and combines meshes), or raise max_triangles" % (n, max_triangles))
    problems = []
    if not mesh.isSolid():
        problems.append("it is not closed (it has holes)")
    if mesh.hasNonManifolds():
        problems.append("it has non-manifold edges")
    if mesh.countNonUniformOrientedFacets():
        problems.append("%d triangles face the wrong way" % mesh.countNonUniformOrientedFacets())
    if problems:
        raise ToolError("the mesh is not watertight: %s. Run repair_mesh first (it fills holes, removes "
                        "non-manifold parts and orients the triangles), then convert again" % "; ".join(problems))
    shape = Part.Shape()
    shape.makeShapeFromMesh(mesh.Topology, float(tolerance), True)
    shells = shape.Shells if shape.ShapeType != "Shell" else [shape]
    if not shells:
        try:
            shells = [Part.Shell(shape.Faces)]
        except Exception as exc:
            raise ToolError("the triangles could not be sewn into a closed shell (%s); try a larger tolerance "
                            "or repair_mesh" % exc)
    solids = []
    for sh in shells:
        if not sh.isClosed():
            raise ToolError("the triangles sew into an open shell (tolerance %s mm); try repair_mesh or a larger "
                            "tolerance" % r(tolerance, 4))
        solid = Part.Solid(sh)
        if solid.Volume < 0:
            solid.reverse()
        solids.append(solid)
    result = solids[0] if len(solids) == 1 else Part.makeCompound(solids)
    info: Dict[str, Any] = {"triangles": n, "faces_before_refine": len(result.Faces)}
    if refine:
        try:
            refined = result.removeSplitter()
            if refined.isValid() and refined.Solids:
                result = refined
        except Exception:
            info["note"] = "refining failed; the solid keeps one face per triangle"
    info.update({"faces": len(result.Faces), "solids": len(result.Solids)})
    if not result.isValid():
        try:
            fixed = result.copy()
            fixed.fix(1e-7, 1e-7, 1e-7)
            if fixed.isValid():
                result = fixed
        except Exception:
            pass
    if not result.isValid() or not result.Solids:
        raise ToolError("the converted shape is not a valid solid; repair_mesh (with fix_self_intersections) "
                        "may help")
    for s in result.Solids:
        if not all(sh.isClosed() for sh in s.Shells):
            raise ToolError("the converted solid is not closed; repair_mesh may help")
    mesh_volume = abs(float(mesh.Volume))
    if mesh_volume > 0 and abs(result.Volume - mesh_volume) > VOLUME_TOLERANCE * mesh_volume:
        raise ToolError("the converted solid's volume (%s mm^3) differs from the mesh's (%s mm^3); the mesh may "
                        "intersect itself: run repair_mesh with fix_self_intersections"
                        % (r(result.Volume, 3), r(mesh_volume, 3)))
    info["volume"] = r(result.Volume, 3)
    info["valid"] = True
    return result, info


# --------------------------------------------------------------------------
# tools
# --------------------------------------------------------------------------

def _mesh_from_object(ctx: FreeCADContext, obj: Any, deflection: float = 0.05) -> Any:
    """The object's mesh in document coordinates: a mesh's own, or a solid tessellated."""
    import Mesh  # type: ignore

    if is_mesh(obj):
        return obj.Mesh.copy()
    from .fc import document_shape

    shape = getattr(obj, "Shape", None)
    if shape is None or not shape.Solids:
        raise ToolError("%s is neither a mesh nor a solid" % obj.Name)
    import MeshPart  # type: ignore

    import math

    return Mesh.Mesh(MeshPart.meshFromShape(Shape=document_shape(obj), LinearDeflection=float(deflection),
                                            AngularDeflection=math.radians(10), Relative=False))


def register(reg: ToolRegistry) -> None:
    @reg.tool(
        "repair_mesh",
        """
        Repair an imported mesh (STL, OBJ, 3MF, PLY) in place: merge duplicate points and triangles,
        remove degenerate triangles and non-manifold parts, fix self-intersections, fill holes and
        turn the normals consistently outwards. Reports what each step changed and the mesh's state
        before and after (closed, manifold, self-intersections, volume). Use it before mesh_to_solid
        or 3D printing when measure or check_geometry reports problems.
        """,
        {
            "object": string("The mesh object."),
            "steps": array(enum("A repair step.", REPAIR_STEPS), "Steps to run (default: all), in this order: "
                           + ", ".join(REPAIR_STEPS) + "."),
            "max_hole_edges": integer("fill_holes: largest hole to fill, in boundary edges (default 1000).",
                                      default=1000, minimum=3),
            "remove_components_below": integer("Also delete loose pieces with fewer triangles than this (default 0: "
                                               "keep all).", default=0, minimum=0),
        },
        required=["object"],
        mutates=True,
        category="modify",
    )
    def repair_mesh(ctx: FreeCADContext, a: Dict[str, Any]):
        obj = get_mesh_obj(ctx, a["object"])
        mesh = obj.Mesh.copy()
        before = mesh_report(mesh)
        steps = a.get("steps") or list(REPAIR_STEPS)
        log = repair(mesh, steps, a["max_hole_edges"], a["remove_components_below"])
        after = mesh_report(mesh)
        obj.Mesh = mesh
        out: Dict[str, Any] = {"object": obj.Name, "steps": log, "before": _brief(before), "after": _brief(after)}
        if after["problems"]:
            out["remaining_problems"] = after["problems"]
        else:
            out["ok"] = True
        if after.get("watertight"):
            out["next"] = "the mesh is watertight: mesh_to_solid can convert it"
        return out

    @reg.tool(
        "mesh_to_solid",
        """
        Convert a watertight mesh (imported STL, OBJ, 3MF, PLY) into a Part solid that CAD tools can
        edit: the triangles are sewn into a shell, made a solid and refined, so coplanar triangles
        merge into planar faces (a box from an STL becomes 6 faces; curved areas stay faceted). The
        result is checked to be a valid closed solid with the mesh's volume; then hole, fillet,
        chamfer, boolean, set_material and mass_properties work on it, and it exports to STEP. A mesh
        that is not watertight gives an error naming the defects (run repair_mesh first). The mesh is
        hidden, not deleted.
        """,
        {
            "object": string("The mesh object."),
            "refine": boolean("Merge coplanar triangles into faces (default true).", default=True),
            "tolerance": num("Sewing tolerance in mm (default 0.05).", default=0.05, minimum=1e-6),
            "max_triangles": integer("Refuse larger meshes (default %d; about a second per 1000 triangles)."
                                     % CONVERT_LIMIT, default=CONVERT_LIMIT, minimum=1),
            "label": string("Label of the new solid (default: the mesh's label)."),
        },
        required=["object"],
        mutates=True,
        category="modify",
    )
    def mesh_to_solid(ctx: FreeCADContext, a: Dict[str, Any]):
        obj = get_mesh_obj(ctx, a["object"])
        mesh = obj.Mesh.copy()
        solid, info = solid_from_mesh(mesh, a["tolerance"], a["refine"], a["max_triangles"])
        doc = ctx.active_doc()
        feat = doc.addObject("Part::Feature", "Solid")
        feat.Shape = solid  # already in document coordinates
        feat.Label = a.get("label") or obj.Label
        _copy_material(obj, feat)
        ctx.hide(obj)
        out: Dict[str, Any] = {"created": ctx.later(feat), "from": obj.Name}
        out.update(info)
        if info["faces"] > FACETED_NOTE_FACES:
            out["note"] = ("the solid has %d faces: flat areas merged into single faces, but curved areas keep the "
                           "mesh's flat facets. Holes and booleans work on them; fillets along facets may fail"
                           % info["faces"])
        return out

    @reg.tool(
        "edit_mesh",
        """
        Edit a mesh directly, for 3D-print files where converting to a solid is impractical:
        - scale: by 'factor' (25.4 turns an STL saved in inches into mm; 0.03937 the other way), or
          per axis with 'factors' [x, y, z], about the mesh's bounding-box centre or the origin;
        - boolean: union, difference or intersection with another mesh or solid ('tool'; a solid is
          tessellated first). The result is a new mesh; both inputs are hidden. Both must be closed;
        - decimate: reduce the triangle count by 'reduction' (0.5 halves it) within 'tolerance' mm.
        Reports the triangle count, size and volume afterwards.
        """,
        {
            "object": string("The mesh object."),
            "operation": enum("What to do.", ["scale", "boolean", "decimate"]),
            "factor": num("scale: uniform scale factor.", minimum=1e-9),
            "factors": array({"type": "number"}, "scale: factors per axis [x, y, z].", minItems=3, maxItems=3),
            "about": enum("scale: fixed point, the bounding-box centre (default) or the origin.",
                          ["center", "origin"], default="center"),
            "tool": string("boolean: the other mesh or solid."),
            "boolean": enum("boolean: union, difference (object minus tool) or intersection.",
                            ["union", "difference", "intersection"]),
            "reduction": num("decimate: fraction of triangles to remove, 0..1 (default 0.5).", default=0.5,
                             minimum=0, maximum=0.99),
            "tolerance": num("decimate: largest deviation in mm (default 0.1).", default=0.1, minimum=0),
            "label": string("boolean: label of the new mesh."),
        },
        required=["object", "operation"],
        mutates=True,
        category="modify",
    )
    def edit_mesh(ctx: FreeCADContext, a: Dict[str, Any]):
        obj = get_mesh_obj(ctx, a["object"])
        op = a["operation"]
        if op == "scale":
            return _scale(ctx, obj, a)
        if op == "boolean":
            return _boolean(ctx, obj, a)
        mesh = obj.Mesh.copy()
        before = int(mesh.CountFacets)
        try:
            mesh.decimate(float(a["tolerance"]), float(a["reduction"]))
        except Exception as exc:
            raise ToolError("decimation failed: %s" % exc)
        obj.Mesh = mesh
        out = {"object": obj.Name, "operation": "decimate", "triangles_before": before}
        out.update(_brief(mesh_report(mesh, deep=False)))
        return out


def _scale(ctx: FreeCADContext, obj: Any, a: Dict[str, Any]) -> Dict[str, Any]:
    import Mesh  # type: ignore

    if a.get("factors"):
        fx, fy, fz = (float(x) for x in a["factors"])
    elif a.get("factor"):
        fx = fy = fz = float(a["factor"])
    else:
        raise ToolError("scale needs 'factor' or 'factors'")
    if min(fx, fy, fz) <= 0:
        raise ToolError("scale factors must be positive")
    src = obj.Mesh
    bb = src.BoundBox
    if a["about"] == "origin":
        c = (0.0, 0.0, 0.0)
    else:
        c = ((bb.XMin + bb.XMax) / 2, (bb.YMin + bb.YMax) / 2, (bb.ZMin + bb.ZMax) / 2)
    V = ctx.App.Vector
    points, facets = src.Topology  # document coordinates
    pts = [V(c[0] + (p.x - c[0]) * fx, c[1] + (p.y - c[1]) * fy, c[2] + (p.z - c[2]) * fz) for p in points]
    mesh = Mesh.Mesh()
    mesh.addFacets([[pts[i], pts[j], pts[k]] for i, j, k in facets])
    mesh.removeDuplicatedPoints()
    obj.Mesh = mesh  # its own placement becomes the identity: the points are in document coordinates
    out: Dict[str, Any] = {"object": obj.Name, "operation": "scale", "factors": [r(fx), r(fy), r(fz)],
                           "about": [r(x) for x in c]}
    out.update(_brief(mesh_report(mesh, deep=False)))
    return out


def _boolean(ctx: FreeCADContext, obj: Any, a: Dict[str, Any]) -> Dict[str, Any]:
    """Mesh boolean. FreeCAD's own mesh booleans often leave open or non-manifold results, so meshes up to
    CONVERT_LIMIT triangles are combined as solids (exact) and tessellated again; larger ones use the mesh
    boolean, and a result that is not closed is refused."""
    if not a.get("tool") or not a.get("boolean"):
        raise ToolError("boolean needs 'tool' and 'boolean' (union, difference or intersection)")
    tool_obj = ctx.get(a["tool"])
    if tool_obj is obj:
        raise ToolError("the tool must be another object")
    m1 = obj.Mesh.copy()
    m2 = _mesh_from_object(ctx, tool_obj)
    for name, m in ((obj.Name, m1), (tool_obj.Name, m2)):
        if not m.isSolid():
            raise ToolError("%s is not a closed mesh; mesh booleans need closed meshes (repair_mesh fills holes)"
                            % name)
    op = a["boolean"]
    method = "solid"
    if int(m1.CountFacets) <= CONVERT_LIMIT and (is_mesh(tool_obj) is False or int(m2.CountFacets) <= CONVERT_LIMIT):
        result = _solid_boolean(ctx, m1, tool_obj, m2, op)
    else:
        method = "mesh"
        try:
            result = {"union": m1.unite, "difference": m1.difference, "intersection": m1.intersect}[op](m2)
        except Exception as exc:
            raise ToolError("the mesh %s failed: %s" % (op, exc))
        if result is not None and int(result.CountFacets) and (not result.isSolid() or result.hasNonManifolds()):
            raise ToolError("FreeCAD's mesh %s gave an open or non-manifold mesh. Reduce the meshes below %d "
                            "triangles (edit_mesh decimate) so they can be combined as solids, or convert them "
                            "with mesh_to_solid" % (op, CONVERT_LIMIT))
    if result is None or int(result.CountFacets) == 0:
        raise ToolError("the mesh %s is empty (do the meshes overlap?)" % op)
    doc = ctx.active_doc()
    feat = doc.addObject("Mesh::Feature", "MeshBoolean")
    feat.Mesh = result
    feat.Label = a.get("label") or "%s %s %s" % (obj.Label, {"union": "+", "difference": "-",
                                                             "intersection": "∩"}[op], tool_obj.Label)
    ctx.hide(obj, tool_obj)
    out: Dict[str, Any] = {"created": ctx.later(feat, detail=False), "operation": op, "method": method}
    out.update(_brief(mesh_report(result)))
    return out


def _solid_boolean(ctx: FreeCADContext, m1: Any, tool_obj: Any, m2: Any, op: str) -> Any:
    import math

    import Mesh  # type: ignore
    import MeshPart  # type: ignore

    from .fc import document_shape

    s1, _info = solid_from_mesh(m1, refine=False)
    if is_mesh(tool_obj):
        s2, _info2 = solid_from_mesh(m2, refine=False)
    else:
        s2 = document_shape(tool_obj)
    try:
        shape = {"union": s1.fuse, "difference": s1.cut, "intersection": s1.common}[op](s2)
        shape = shape.removeSplitter()
    except Exception as exc:
        raise ToolError("the %s failed: %s" % (op, exc))
    if not shape.Solids:
        return None
    return Mesh.Mesh(MeshPart.meshFromShape(Shape=shape, LinearDeflection=0.01, AngularDeflection=math.radians(5),
                                            Relative=False))


def _brief(rep: Dict[str, Any]) -> Dict[str, Any]:
    keys = ("triangles", "size", "volume", "area", "closed", "manifold", "self_intersecting", "open_edges",
            "watertight", "problems")
    return {k: rep[k] for k in keys if k in rep}


def _copy_material(src: Any, dst: Any) -> None:
    from . import materials as mat

    try:
        own = mat.own_material(src)
        if own is None:
            return
        try:
            res = mat.resolve(own.name, None)
        except Exception:
            res = None
        if res is None or abs(res.density - own.density) > 1e-6 * own.density:
            res = mat.custom_material(own.density, own.name)
        mat.assign_material(dst, res)
    except Exception:  # the material is a convenience
        pass

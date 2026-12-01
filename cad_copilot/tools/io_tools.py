"""Import / export tools."""

from __future__ import annotations

import math
import os
from typing import Any, Dict, List

from .fc import FreeCADContext, global_placement, in_container
from .registry import ToolError, ToolRegistry, array, boolean, num, string

MESH_FORMATS = {".stl", ".obj", ".ply", ".off", ".amf", ".3mf", ".smf"}
CAD_FORMATS = {".step", ".stp", ".iges", ".igs", ".brep", ".brp"}
GENERIC_STEP_LABEL = "Open CASCADE STEP translator"
# Containers and links: exported with their structure (STEP) or as one placed compound (other formats).
GROUP_TYPES = ("App::Part", "Assembly::AssemblyObject", "App::Link", "App::LinkGroup")


def resolve_path(ctx: FreeCADContext, path: str) -> str:
    """Absolute path for a tool's ``path`` argument.

    Relative paths are relative to the document's folder (or home). When the
    context has a ``file_root`` (the web app's project folder), paths are relative
    to it and may not leave it.
    """
    root = getattr(ctx, "file_root", None)
    if root:
        return resolve_in_root(root, path)
    path = os.path.expanduser(os.path.expandvars(path.strip()))
    if not os.path.isabs(path):
        doc = ctx.App.ActiveDocument
        base = os.path.dirname(doc.FileName) if doc is not None and doc.FileName else os.path.expanduser("~")
        path = os.path.join(base, path)
    return os.path.normpath(path)


def resolve_in_root(root: str, path: str) -> str:
    """``path`` inside ``root``; raises ToolError for paths that would leave it."""
    rel = path.strip().replace("\\", "/")
    root_real = os.path.realpath(root)
    if os.path.isabs(rel) or rel.startswith("~") or (len(rel) > 1 and rel[1] == ":"):
        # Accept an absolute path only if it already points into the project folder.
        candidate = os.path.realpath(os.path.expanduser(rel))
        if not _inside(root_real, candidate):
            raise ToolError("only files in the project folder are accessible; use a relative path such as 'part.step'")
        return candidate
    candidate = os.path.realpath(os.path.join(root_real, rel))
    if not _inside(root_real, candidate) or candidate == root_real:
        raise ToolError("only files in the project folder are accessible; use a relative path such as 'part.step'")
    return candidate


def _inside(root: str, path: str) -> bool:
    try:
        return os.path.commonpath([root, path]) == root
    except ValueError:  # different drives on Windows
        return False


def exportable_objects(ctx: FreeCADContext, mesh_format: bool = False) -> List[Any]:
    """The visible top-level objects that make up the model.

    Solids first; if there are none, visible shapes with faces (surface models).
    Mesh objects are included when exporting to a mesh format. Assemblies, App::Part
    containers and links count as one object each; the parts inside them are not listed.
    """
    doc = ctx.active_doc()
    top = [
        o for o in doc.Objects
        if getattr(o, "Visibility", True)
        and (not o.TypeId.startswith(("Sketcher::", "App::")) or o.TypeId in GROUP_TYPES)
        and (ctx.body_of(o) is None or o.TypeId == "PartDesign::Body")
        and not in_container(o)
    ]

    def shape(o):
        try:
            s = export_shape(o)
        except Exception:
            return None
        return s if s is not None and not s.isNull() else None

    objs = [o for o in top if shape(o) is not None and shape(o).Solids]
    if not objs:
        objs = [o for o in top if shape(o) is not None and shape(o).Faces]
    if mesh_format:
        objs += [o for o in top if o.TypeId.startswith("Mesh::") and getattr(o, "Mesh", None) is not None]
    return objs


def export_objects(ctx: FreeCADContext, objs: List[Any], path: str, linear_deflection: float = 0.05,
                   angular_deflection: float = 5.0) -> int:
    """Write ``objs`` to ``path``; the format follows the extension. Returns the file size."""
    ext = os.path.splitext(path)[1].lower()
    if ext not in MESH_FORMATS | CAD_FORMATS:
        raise ToolError("unsupported extension %r; use one of %s" % (ext, ", ".join(sorted(MESH_FORMATS | CAD_FORMATS))))
    if not objs:
        raise ToolError("nothing to export: the model has no visible solids")
    meshes = [o for o in objs if o.TypeId.startswith("Mesh::")]
    if meshes and ext in CAD_FORMATS:
        raise ToolError("%s %s a mesh; meshes can only be exported to mesh formats (STL, OBJ, 3MF, PLY)"
                        % (", ".join(o.Name for o in meshes), "is" if len(meshes) == 1 else "are"))
    folder = os.path.dirname(path)
    if folder and not os.path.isdir(folder):
        os.makedirs(folder, exist_ok=True)
    if ext in (".step", ".stp", ".iges", ".igs"):
        try:
            import Import  # type: ignore

            _export_structured(ctx, Import.export, objs, path)
        except Exception:
            import Part  # type: ignore

            Part.export(objs, path)
    elif ext in (".brep", ".brp"):
        import Part  # type: ignore

        shapes = [export_shape(o) for o in objs]
        (shapes[0] if len(shapes) == 1 else Part.makeCompound(shapes)).exportBrep(path)
    else:
        import MeshPart  # type: ignore

        mesh = None
        for o in objs:
            if o.TypeId.startswith("Mesh::"):
                m = o.Mesh.copy()  # already in global coordinates
            else:
                if o.TypeId in GROUP_TYPES:
                    shape = export_shape(o)  # its parts, placed
                else:
                    shape = o.Shape.copy()
                    try:
                        shape.Placement = global_placement(o)
                    except Exception:
                        pass
                m = MeshPart.meshFromShape(
                    Shape=shape,
                    LinearDeflection=float(linear_deflection),
                    AngularDeflection=math.radians(float(angular_deflection)),
                    Relative=False,
                )
            if mesh is None:
                mesh = m
            else:
                mesh.addMesh(m)
        mesh.write(path)
    return os.path.getsize(path) if os.path.exists(path) else 0


def export_shape(obj):
    """The shape an object contributes to an export, in document coordinates (for a top-level object).
    Containers and links give a compound of their visible parts, each in place."""
    if obj.TypeId in GROUP_TYPES:
        import Part  # type: ignore

        return Part.getShape(obj)
    return getattr(obj, "Shape", None)


def _export_structured(ctx: FreeCADContext, write, objs: List[Any], path: str) -> None:
    """STEP/IGES export that keeps assemblies' structure (Import.export writes the hierarchy, with
    shared parts as instances).

    STEP readers ignore the placement of a top-level product, so an assembly that was moved as a
    whole would come back at the origin. Such containers are exported inside a temporary App::Part
    that carries the placement; the temporary objects are removed again.
    """
    doc = ctx.active_doc()
    moved = [o for o in objs if o.TypeId in GROUP_TYPES and o.TypeId != "App::Link"
             and not o.Placement.isIdentity()]
    if not moved or getattr(doc, "HasPendingTransaction", False):
        write(objs, path)
        return
    temp: List[str] = []
    doc.openTransaction("Copilot: export")
    try:
        out = []
        for o in objs:
            if o not in moved:
                out.append(o)
                continue
            wrapper = doc.addObject("App::Part", "CopilotExport")
            temp.append(wrapper.Name)
            wrapper.Label = o.Label
            link = wrapper.newObject("App::Link", "CopilotExportLink")
            temp.append(link.Name)
            link.LinkedObject = o
            link.Placement = o.Placement
            out.append(wrapper)
        write(out, path)
    finally:
        doc.abortTransaction()
        for name in reversed(temp):  # if the document keeps no undo information
            if doc.getObject(name) is not None:
                doc.removeObject(name)


def import_path(ctx: FreeCADContext, path: str) -> Dict[str, Any]:
    """Import a CAD, mesh or FreeCAD file into the active document (created if needed)."""
    if not os.path.exists(path):
        raise ToolError("file not found: %s" % path)
    doc = ctx.active_doc(create=True)
    before = {o.Name for o in doc.Objects}
    ext = os.path.splitext(path)[1].lower()
    if ext in CAD_FORMATS:
        try:
            import Import  # type: ignore

            Import.insert(path, doc.Name)
        except Exception:
            import Part  # type: ignore

            Part.insert(path, doc.Name)
    elif ext in MESH_FORMATS:
        import Mesh  # type: ignore

        Mesh.insert(path, doc.Name)
    elif ext == ".fcstd":
        doc.mergeProject(path)
    else:
        raise ToolError("unsupported file type %r" % ext)
    doc.recompute()
    new = [o for o in doc.Objects if o.Name not in before]
    if ext == ".fcstd" and ctx.Gui is None:
        # Without the GUI FreeCAD drops the colours saved in the file; keep them for the web viewer.
        from ..scene.appearance import apply_fcstd_appearance

        try:
            apply_fcstd_appearance(path, new)
        except Exception:  # colours are nice to have
            pass
    stem = os.path.splitext(os.path.basename(path))[0]
    for o in new:
        # STEP files written by OpenCascade-based tools (FreeCAD itself, CadQuery, ...) carry no part
        # name, so FreeCAD labels them "Open CASCADE STEP translator 7.8 1": use the file name instead.
        if o.Label.startswith(GENERIC_STEP_LABEL):
            o.Label = stem
    return {"imported": path, "objects": [ctx.describe(o) for o in new[:50]], "count": len(new)}


def register(reg: ToolRegistry) -> None:
    @reg.tool(
        "export_file",
        """
        Export objects to a file. The format follows the extension: STEP (.step/.stp), IGES, BREP for
        CAD exchange; STL, OBJ, 3MF, PLY, OFF for meshes / 3D printing. Without 'objects' all visible
        solids are exported. Relative paths are relative to the document's folder (or home).
        """,
        {
            "path": string("Target file path, e.g. ~/parts/bracket.step"),
            "objects": array({"type": "string"}, "Objects to export (default: all visible solids)."),
            "overwrite": boolean("Replace an existing file.", default=False),
            "linear_deflection": num("Mesh formats: max deviation from the true surface in mm (default 0.05).",
                                     default=0.05, minimum=0.0001),
            "angular_deflection": num("Mesh formats: max angle between facets in degrees (default 5).", default=5.0,
                                      minimum=0.1),
        },
        required=["path"],
        category="io",
    )
    def export_file(ctx: FreeCADContext, a: Dict[str, Any]):
        path = resolve_path(ctx, a["path"])
        ext = os.path.splitext(path)[1].lower()
        if ext not in MESH_FORMATS | CAD_FORMATS:
            raise ToolError("unsupported extension %r; use one of %s" % (ext, ", ".join(sorted(MESH_FORMATS | CAD_FORMATS))))
        if os.path.exists(path) and not a["overwrite"]:
            raise ToolError("%s already exists; set overwrite=true to replace it" % path)
        if a.get("objects"):
            objs = [ctx.get_shape_obj(n) for n in a["objects"]]
        else:
            objs = exportable_objects(ctx, mesh_format=ext in MESH_FORMATS)
            if not objs:
                raise ToolError("nothing to export: no visible solids; pass 'objects'")
        size = export_objects(ctx, objs, path, a["linear_deflection"], a["angular_deflection"])
        return {"exported": path, "objects": [o.Name for o in objs], "bytes": size}

    @reg.tool(
        "import_file",
        "Import a CAD or mesh file (STEP, IGES, BREP, STL, OBJ, PLY, or another FreeCAD .FCStd) into the active document.",
        {"path": string("File path.")},
        required=["path"],
        mutates=True,
        category="io",
    )
    def import_file(ctx: FreeCADContext, a: Dict[str, Any]):
        return import_path(ctx, resolve_path(ctx, a["path"]))

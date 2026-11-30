"""Import / export tools."""

from __future__ import annotations

import math
import os
from typing import Any, Dict, List

from .fc import FreeCADContext
from .registry import ToolError, ToolRegistry, array, boolean, num, string

MESH_FORMATS = {".stl", ".obj", ".ply", ".off", ".amf", ".3mf", ".smf"}
CAD_FORMATS = {".step", ".stp", ".iges", ".igs", ".brep", ".brp"}


def resolve_path(ctx: FreeCADContext, path: str) -> str:
    path = os.path.expanduser(os.path.expandvars(path.strip()))
    if not os.path.isabs(path):
        doc = ctx.App.ActiveDocument
        base = os.path.dirname(doc.FileName) if doc is not None and doc.FileName else os.path.expanduser("~")
        path = os.path.join(base, path)
    return os.path.normpath(path)


def _export_objects(ctx: FreeCADContext, names: List[str]):
    doc = ctx.active_doc()
    if names:
        return [ctx.get_shape_obj(n) for n in names]
    objs = [
        o for o in doc.Objects
        if getattr(o, "Visibility", True) and hasattr(o, "Shape") and not o.TypeId.startswith(("Sketcher::", "App::"))
        and o.Shape.Solids and (ctx.body_of(o) is None or o.TypeId == "PartDesign::Body")
    ]
    if not objs:
        raise ToolError("nothing to export: no visible solids; pass 'objects'")
    return objs


def register(reg: ToolRegistry) -> None:
    @reg.tool(
        "export_file",
        """
        Export objects to a file. The format follows the extension: STEP (.step/.stp), IGES, BREP for
        CAD exchange; STL, OBJ, 3MF, PLY, OFF, AMF for meshes / 3D printing. Without 'objects' all visible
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
        folder = os.path.dirname(path)
        if folder and not os.path.isdir(folder):
            os.makedirs(folder, exist_ok=True)
        objs = _export_objects(ctx, a.get("objects") or [])
        if ext in (".step", ".stp", ".iges", ".igs"):
            try:
                import Import  # type: ignore

                Import.export(objs, path)
            except Exception:
                import Part  # type: ignore

                Part.export(objs, path)
        elif ext in (".brep", ".brp"):
            import Part  # type: ignore

            shapes = [o.Shape for o in objs]
            (shapes[0] if len(shapes) == 1 else Part.makeCompound(shapes)).exportBrep(path)
        else:
            import MeshPart  # type: ignore

            mesh = None
            for o in objs:
                shape = o.Shape.copy()
                if hasattr(o, "getGlobalPlacement"):
                    try:
                        shape.Placement = o.getGlobalPlacement()
                    except Exception:
                        pass
                m = MeshPart.meshFromShape(
                    Shape=shape,
                    LinearDeflection=float(a["linear_deflection"]),
                    AngularDeflection=math.radians(float(a["angular_deflection"])),
                    Relative=False,
                )
                if mesh is None:
                    mesh = m
                else:
                    mesh.addMesh(m)
            mesh.write(path)
        size = os.path.getsize(path) if os.path.exists(path) else 0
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
        path = resolve_path(ctx, a["path"])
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
        return {"imported": path, "objects": [ctx.describe(o) for o in new[:50]], "count": len(new)}

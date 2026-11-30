"""Escape hatch: run FreeCAD Python, and look up the FreeCAD Python API."""

from __future__ import annotations

import ast
import contextlib
import importlib
import inspect
import io
import math
import traceback
from typing import Any, Dict

from .fc import FreeCADContext
from .registry import ToolError, ToolRegistry, string

API_MODULES = (
    "FreeCAD",
    "FreeCADGui",
    "Part",
    "PartDesign",
    "Sketcher",
    "Draft",
    "Mesh",
    "MeshPart",
    "Import",
    "Spreadsheet",
    "TechDraw",
    "Arch",
    "BOPTools",
)


def _namespace(ctx: FreeCADContext) -> Dict[str, Any]:
    if ctx.python_namespace is None:
        ns: Dict[str, Any] = {"__name__": "__copilot__", "math": math}
        ns["App"] = ns["FreeCAD"] = ctx.App
        ns["Vector"], ns["Placement"], ns["Rotation"] = ctx.App.Vector, ctx.App.Placement, ctx.App.Rotation
        if ctx.Gui is not None:
            ns["Gui"] = ns["FreeCADGui"] = ctx.Gui
        for mod in ("Part", "Sketcher"):
            try:
                ns[mod] = importlib.import_module(mod)
            except Exception:
                pass
        ctx.python_namespace = ns
    ns = ctx.python_namespace
    ns["doc"] = ctx.App.ActiveDocument
    return ns


def run_code(ctx: FreeCADContext, code: str) -> Dict[str, Any]:
    ns = _namespace(ctx)
    doc = ctx.App.ActiveDocument
    before = {o.Name for o in doc.Objects} if doc is not None else set()
    out = io.StringIO()
    result_repr = None
    try:
        tree = ast.parse(code, "<copilot>", "exec")
    except SyntaxError as exc:
        raise ToolError("syntax error: %s (line %s)" % (exc.msg, exc.lineno))
    last_expr = None
    if tree.body and isinstance(tree.body[-1], ast.Expr):
        last_expr = ast.Expression(tree.body.pop().value)
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            exec(compile(tree, "<copilot>", "exec"), ns)
            if last_expr is not None:
                value = eval(compile(last_expr, "<copilot>", "eval"), ns)
                if value is not None:
                    result_repr = repr(value)
    except ToolError:
        raise
    except Exception as exc:
        tb = traceback.format_exc(limit=8)
        printed = out.getvalue()
        raise ToolError(
            "%s: %s\n%s%s" % (type(exc).__name__, exc, ("output before the error:\n" + printed[-4000:] + "\n") if printed else "", tb)
        )
    res: Dict[str, Any] = {}
    printed = out.getvalue()
    if printed:
        res["output"] = printed[-12000:]
    if result_repr is not None:
        res["result"] = result_repr[:4000]
    doc = ctx.App.ActiveDocument
    if doc is not None:
        doc.recompute()
        new = [o for o in doc.Objects if o.Name not in before]
        if new:
            res["new_objects"] = [ctx.describe(o) for o in new[:30]]
    return res or {"ok": True}


def register(reg: ToolRegistry) -> None:
    @reg.tool(
        "run_python",
        """
        Execute Python inside FreeCAD for anything the other tools cannot do. Pre-imported: App/FreeCAD,
        Gui (when available), Part, Sketcher, Vector, Placement, Rotation, math, and doc (the active
        document). Variables persist between calls in this chat. The value of a final expression is
        returned, as is printed output. Changes run in one undo step and are rolled back on error.
        Prefer the dedicated tools when they fit; keep code short and focused.
        """,
        {
            "code": string("Python source code."),
            "description": string("One sentence describing what the code does (shown to the user)."),
        },
        required=["code"],
        mutates=True,
        risky=True,
        category="python",
    )
    def run_python(ctx: FreeCADContext, a: Dict[str, Any]):
        return run_code(ctx, a["code"])

    @reg.tool(
        "inspect_api",
        """
        Look up FreeCAD Python API documentation without running code: pass a dotted path such as
        'Part.makeBox', 'Part.Shape.makeFillet', 'Sketcher.Constraint' or 'doc.Box.Shape' to get its
        type, signature, docstring and members.
        """,
        {"path": string("Dotted path starting with a FreeCAD module or 'doc'.")},
        required=["path"],
        category="python",
    )
    def inspect_api(ctx: FreeCADContext, a: Dict[str, Any]):
        parts = [p for p in a["path"].strip().split(".") if p]
        if not parts:
            raise ToolError("empty path")
        head = parts[0]
        if head == "App":
            head = "FreeCAD"
        if head == "Gui":
            head = "FreeCADGui"
        if head == "doc":
            obj: Any = ctx.active_doc()
        elif head in API_MODULES:
            try:
                obj = importlib.import_module(head)
            except Exception as exc:
                raise ToolError("cannot import %s: %s" % (head, exc))
        else:
            raise ToolError("path must start with one of: doc, App, Gui, %s" % ", ".join(API_MODULES))
        for i, name in enumerate(parts[1:], start=1):
            if name.startswith("__"):
                raise ToolError("private attributes are not available")
            nxt = getattr(obj, name, None)
            if nxt is None and hasattr(obj, "getObject"):
                nxt = obj.getObject(name) or (obj.getObjectsByLabel(name) or [None])[0]
            if nxt is None:
                raise ToolError("%s has no attribute %r" % (".".join(parts[:i]), name))
            obj = nxt
        info: Dict[str, Any] = {"path": a["path"], "type": type(obj).__name__}
        try:
            info["signature"] = str(inspect.signature(obj))
        except Exception:
            pass
        doc = inspect.getdoc(obj) or ""
        if doc:
            info["doc"] = doc[:3000]
        members = [m for m in dir(obj) if not m.startswith("_")]
        if members:
            info["members"] = members[:300]
        if not callable(obj) and not inspect.ismodule(obj) and not inspect.isclass(obj):
            text = repr(obj)
            info["value"] = text[:1000]
        return info

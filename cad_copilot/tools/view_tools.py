"""3D view tools (need the FreeCAD GUI)."""

from __future__ import annotations

import base64
import os
import tempfile
from typing import Any, Dict

from ..llm.types import ImageBlock
from .fc import FreeCADContext
from .registry import ToolError, ToolOutput, ToolRegistry, boolean, enum, integer

_VIEWS = {
    "iso": "viewIsometric",
    "front": "viewFront",
    "back": "viewRear",
    "top": "viewTop",
    "bottom": "viewBottom",
    "left": "viewLeft",
    "right": "viewRight",
}


def _view(ctx: FreeCADContext):
    gdoc = ctx.Gui.ActiveDocument if ctx.Gui is not None else None
    if gdoc is None:
        raise ToolError("no 3D view is open")
    view = gdoc.ActiveView
    if not hasattr(view, "saveImage"):
        raise ToolError("the active view is not a 3D view")
    return view


def capture(ctx: FreeCADContext, view_name: str = "current", fit: bool = False, width: int = 1024, height: int = 768,
            restore: bool = True, background: str = "Current") -> ImageBlock:
    """Render the active 3D view to a PNG image block."""
    view = _view(ctx)
    camera = None
    if restore and (view_name != "current" or fit):
        try:
            camera = view.getCamera()
        except Exception:
            camera = None
    try:
        if view_name != "current":
            getattr(view, _VIEWS[view_name])()
        if fit:
            view.fitAll()
        fd, path = tempfile.mkstemp(suffix=".png", prefix="copilot_view_")
        os.close(fd)
        try:
            view.saveImage(path, int(width), int(height), background)
            with open(path, "rb") as fh:
                data = base64.b64encode(fh.read()).decode("ascii")
        finally:
            try:
                os.remove(path)
            except OSError:
                pass
    finally:
        if camera is not None:
            try:
                view.setCamera(camera)
            except Exception:
                pass
    return ImageBlock(data, "image/png")


def register(reg: ToolRegistry) -> None:
    @reg.tool(
        "capture_view",
        """
        Take a screenshot of the 3D view so you can visually check the model (requires a vision-capable
        model). Choose a standard view and whether to fit everything; the user's own camera is
        restored afterwards unless keep_view is true.
        """,
        {
            "view": enum("Camera direction.", ["current"] + list(_VIEWS), default="iso"),
            "fit": boolean("Fit all objects in the view (default true).", default=True),
            "width": integer("Image width in pixels (default 1024).", default=1024, minimum=256, maximum=1920),
            "height": integer("Image height in pixels (default 768).", default=768, minimum=256, maximum=1920),
            "keep_view": boolean("Leave the camera at the captured view.", default=False),
            "white_background": boolean("Render on a white background.", default=False),
        },
        requires_gui=True,
        category="view",
    )
    def capture_view(ctx: FreeCADContext, a: Dict[str, Any]):
        img = capture(ctx, a["view"], a["fit"], a["width"], a["height"], restore=not a["keep_view"],
                      background="White" if a["white_background"] else "Current")
        return ToolOutput({"captured": a["view"], "size": [a["width"], a["height"]]}, [img])

    @reg.tool(
        "set_view",
        "Change the user's 3D view: standard direction and/or fit all objects.",
        {
            "view": enum("Camera direction.", list(_VIEWS)),
            "fit": boolean("Fit all objects (default true).", default=True),
        },
        requires_gui=True,
        category="view",
    )
    def set_view(ctx: FreeCADContext, a: Dict[str, Any]):
        view = _view(ctx)
        if a.get("view"):
            getattr(view, _VIEWS[a["view"]])()
        if a["fit"]:
            view.fitAll()
        return {"view": a.get("view") or "unchanged", "fit": a["fit"]}

"""2D drawings: DXF and SVG reading and writing, and the plane geometry behind them.

Standard library only; nothing here imports FreeCAD. ``cad_copilot.tools.io2d`` converts between
these entities and FreeCAD sketches and shapes.
"""

from .geometry import Arc, Circle, Drawing, Ellipse, Entity, Line, Spline

DRAWING_FORMATS = {".dxf", ".svg"}


def read_drawing(path: str) -> Drawing:
    """Read a DXF or SVG file (chosen by extension). Raises ValueError for unreadable files."""
    import os

    ext = os.path.splitext(path)[1].lower()
    with open(path, "rb") as fh:
        data = fh.read()
    if ext == ".dxf":
        from .dxf import read_dxf

        return read_dxf(data)
    if ext == ".svg":
        from .svg import read_svg

        return read_svg(data)
    raise ValueError("not a 2D drawing format: %r" % ext)


__all__ = ["Arc", "Circle", "DRAWING_FORMATS", "Drawing", "Ellipse", "Entity", "Line", "Spline", "read_drawing"]

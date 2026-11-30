"""Qt binding shim.

Inside FreeCAD always use FreeCAD's own ``PySide`` package, which maps to the
binding FreeCAD was built with (PySide2/Qt5 or PySide6/Qt6). Outside FreeCAD
fall back to PySide6, then PySide2.
"""

try:  # FreeCAD's shim
    from PySide import QtCore, QtGui  # type: ignore

    try:
        from PySide import QtWidgets  # type: ignore
    except ImportError:  # very old FreeCAD shims merge widgets into QtGui
        QtWidgets = QtGui
except ImportError:  # pragma: no cover - outside FreeCAD
    try:
        from PySide6 import QtCore, QtGui, QtWidgets  # type: ignore
    except ImportError:
        from PySide2 import QtCore, QtGui, QtWidgets  # type: ignore

Signal = QtCore.Signal
Slot = QtCore.Slot
QAction = getattr(QtGui, "QAction", None) or getattr(QtWidgets, "QAction")


def exec_dialog(dialog) -> int:
    fn = getattr(dialog, "exec", None) or getattr(dialog, "exec_")
    return fn()


def mix(c1, c2, t: float):
    """Blend two QColors: t=0 -> c1, t=1 -> c2. Returns '#rrggbb'."""
    r = int(c1.red() + (c2.red() - c1.red()) * t)
    g = int(c1.green() + (c2.green() - c1.green()) * t)
    b = int(c1.blue() + (c2.blue() - c1.blue()) * t)
    return "#%02x%02x%02x" % (r, g, b)


__all__ = ["QtCore", "QtGui", "QtWidgets", "Signal", "Slot", "QAction", "exec_dialog", "mix"]

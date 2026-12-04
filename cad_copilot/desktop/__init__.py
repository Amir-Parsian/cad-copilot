"""The desktop app: CAD Copilot in its own window, with FreeCAD as the engine in the background.

``cad-copilot`` (or ``cad-copilot app``) runs in any Python 3.8+. It finds a
FreeCAD installation (:mod:`.freecad`), starts it without its GUI as a hidden
engine process that serves the app's interface on a private local address
(:mod:`.engine`), and shows that interface in a window of its own
(:mod:`.window`). :mod:`.launcher` ties them together.

Nothing here imports FreeCAD or Qt: FreeCAD only ever runs in the engine process.
"""

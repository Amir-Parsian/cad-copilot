"""The model as triangles: what the web viewer draws and what ``capture_view`` renders without a GUI.

* :mod:`.model` holds the data (:class:`Scene`, :class:`SceneObject`) and its JSON form for the browser.
* :mod:`.tessellate` builds a scene from the FreeCAD document (FreeCAD is imported lazily).
* :mod:`.appearance` decides object colours, also when FreeCAD runs without its GUI.
* :mod:`.raster` and :mod:`.png` turn a scene into a PNG image with the standard library only.
"""

from .model import Scene, SceneObject

__all__ = ["Scene", "SceneObject"]

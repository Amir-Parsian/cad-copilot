import math

import FreeCAD as App
import Part

doc = App.ActiveDocument

V = App.Vector
t = math.tan(math.radians(17))
half_top, depth = 4.85, 11.0
half_bottom = half_top - depth * t
# half cross-section in the XZ plane (x = radius), revolved about Z
pts = [(10, -10), (20, -10), (20, 0), (40, 0), (40, 8 - half_top), (29, 8 - half_bottom), (29, 8 + half_bottom),
       (40, 8 + half_top), (40, 16), (10, 16), (10, -10)]
face = Part.Face(Part.makePolygon([V(x, 0, z) for x, z in pts]))
pulley = face.revolve(V(0, 0, 0), V(0, 0, 1), 360)
pulley = Part.Solid(Part.Shell(pulley.Faces)) if pulley.ShapeType != "Solid" else pulley
pulley = pulley.cut(Part.makeBox(4.8, 6, 26, V(8, -3, -10)))  # keyway: floor at x = 22.8 - 10
doc.addObject("Part::Feature", "Pulley").Shape = pulley.removeSplitter()

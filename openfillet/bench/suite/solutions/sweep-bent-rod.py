import math

import FreeCAD as App
import Part

doc = App.ActiveDocument

V = App.Vector
path = Part.Wire([
    Part.LineSegment(V(0, 0, 0), V(0, 0, 50)).toShape(),
    Part.Arc(V(0, 0, 50), V(20 - 20 * math.cos(math.radians(45)), 0, 50 + 20 * math.sin(math.radians(45))),
             V(20, 0, 70)).toShape(),
    Part.LineSegment(V(20, 0, 70), V(60, 0, 70)).toShape(),
])
circle = Part.Wire(Part.makeCircle(5, V(0, 0, 0), V(0, 0, 1)))
doc.addObject("Part::Feature", "Rod").Shape = path.makePipeShell([circle], True, True)

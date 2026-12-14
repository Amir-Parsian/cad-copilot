import math

import FreeCAD as App
import Part

doc = App.ActiveDocument

V = App.Vector
flange = Part.makeCylinder(40, 8).cut(Part.makeCylinder(10, 8))
for i in range(6):
    a = math.radians(60 * i)
    flange = flange.cut(Part.makeCylinder(3, 8, V(30 * math.cos(a), 30 * math.sin(a), 0)))
doc.addObject("Part::Feature", "Flange").Shape = flange.removeSplitter()

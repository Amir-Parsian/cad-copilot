import math

import FreeCAD as App
import Part

doc = App.ActiveDocument

V = App.Vector
r = 10 / math.cos(math.radians(30))  # circumradius for 20 mm across flats
corners = [V(r * math.cos(math.radians(a)), r * math.sin(math.radians(a)), 0) for a in range(0, 361, 60)]
doc.addObject("Part::Feature", "Hex").Shape = Part.Face(Part.makePolygon(corners)).extrude(V(0, 0, 15))

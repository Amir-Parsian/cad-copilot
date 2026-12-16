import math

import FreeCAD as App
import Part

doc = App.ActiveDocument

V = App.Vector
# cross-section in the XZ plane: horizontal flange, quarter bend (inside r 3, outside r 5 about x = z = 5), vertical flange
outer_arc = Part.Arc(V(5, 0, 0), V(5 - 5 * math.cos(math.pi / 4), 0, 5 - 5 * math.sin(math.pi / 4)), V(0, 0, 5))
inner_arc = Part.Arc(V(2, 0, 5), V(5 - 3 * math.cos(math.pi / 4), 0, 5 - 3 * math.sin(math.pi / 4)), V(5, 0, 2))
edges = [Part.LineSegment(V(5, 0, 0), V(40, 0, 0)), Part.LineSegment(V(40, 0, 0), V(40, 0, 2)),
         Part.LineSegment(V(40, 0, 2), V(5, 0, 2)), inner_arc, Part.LineSegment(V(2, 0, 5), V(2, 0, 30)),
         Part.LineSegment(V(2, 0, 30), V(0, 0, 30)), Part.LineSegment(V(0, 0, 30), V(0, 0, 5)), outer_arc]
section = Part.Face(Part.Wire(Part.__sortEdges__([e.toShape() for e in edges])))
bracket = section.extrude(V(0, 50, 0))
for y in (15, 35):
    bracket = bracket.cut(Part.makeCylinder(2.5, 2, V(25, y, 0)))
bracket = bracket.cut(Part.makeCylinder(3, 2, V(0, 25, 20), V(1, 0, 0)))
doc.addObject("Part::Feature", "Bracket").Shape = bracket.removeSplitter()
